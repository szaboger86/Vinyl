"""Színképelemző a vizualizációhoz.

Az ffmpeg (MIDI-nél a FluidSynth) háttérszálban nyers hangmintává bontja a lejátszott számot, és a lejátszási
pozíció körüli részből gyors Fourier-transzformációval (FFT) oszlopmagasságokat számol.
Mivel a pozíció alapján dolgozik, tekerésnél és szünetnél is szinkronban marad.
Ugyanebből a pufferből adja az élő hullámalakot (oszcilloszkóp) és a teljes szám
burkológörbéjét (hullámforma) is.
"""

import subprocess
import threading

import numpy as np

from library import midi_synth

SAMPLE_RATE = 44100
BLOCK = 1024                  # a hullámforma-áttekintés blokkmérete (~23 ms)
WINDOW = 4096                 # ennyi mintából számol egy képkockát (~93 ms)
MAX_DECODE_SECONDS = 900      # ennyit bont ki egyszerre (memória: ~80 MB)
MIN_FREQ, MAX_FREQ = 35.0, 16000.0
DB_FLOOR, DB_RANGE = -78.0, 62.0   # ennyi dB-től ennyi dB tartományig skálázunk

_HANN = np.hanning(WINDOW).astype(np.float32)
# a teljes kivezérlésű szinusz csúcsa a Hann-ablakos FFT-ben ennyi
_NORM = WINDOW / 4.0


class SpectrumAnalyzer:
    # a kijelzéshez (a vizualizáció így numpy nélkül is átszámolhatja az erősítést)
    db_range, min_freq, max_freq = DB_RANGE, MIN_FREQ, MAX_FREQ

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._buf = bytearray()
        self._start = 0.0        # a pufferben lévő első minta ideje (mp)
        self._proc: subprocess.Popen | None = None
        self._done = True
        self._path: str | None = None
        self._gen = 0            # új betöltésnél nő; a régi szál ebből látja, hogy le kell állnia
        self.available = True
        self._env_min: list = []   # blokkonkénti minimum/maximum a hullámformához
        self._env_max: list = []
        self._env_len = 0
        self._carry = b""
        self._ov_sig = None
        self._ov_cache = None

    # ---------- betöltés ----------
    def clear(self) -> None:
        """Nincs mit mutatni, amíg új szám nem töltődik be."""
        self._stop_decoder()
        with self._lock:
            self._path, self._buf, self._start, self._done = None, bytearray(), 0.0, True
            self._env_min, self._env_max, self._env_len = [], [], 0
            self._carry, self._ov_sig, self._ov_cache = b"", None, None

    def load(self, path: str, start: float = 0.0) -> None:
        self._stop_decoder()
        with self._lock:
            self._gen += 1
            gen = self._gen
            self._buf = bytearray()
            self._start = max(start, 0.0)
            self._done = False
            self._path = path
            self._env_min, self._env_max, self._env_len = [], [], 0
            self._carry, self._ov_sig, self._ov_cache = b"", None, None
        decode = self._decode_midi if midi_synth.is_uri(path) else self._decode
        threading.Thread(target=decode, args=(path, self._start, gen), daemon=True).start()

    def _decode(self, path: str, start: float, gen: int) -> None:
        cmd = ["ffmpeg", "-v", "quiet", "-nostdin", "-ss", f"{start:.3f}", "-i", path,
               "-vn", "-ac", "1", "-ar", str(SAMPLE_RATE), "-t", str(MAX_DECODE_SECONDS),
               "-f", "s16le", "-"]
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        except OSError:  # nincs ffmpeg
            self.available = False
            with self._lock:
                if gen == self._gen:
                    self._done = True
            return
        with self._lock:
            if gen != self._gen:
                proc.kill()
                return
            self._proc = proc
        try:
            while True:
                chunk = proc.stdout.read(65536)
                if not chunk:
                    break
                with self._lock:
                    if gen != self._gen:
                        return
                    self._buf += chunk
                    self._push_env(chunk)
        finally:
            proc.kill()
            proc.wait()
            with self._lock:
                if gen == self._gen:
                    self._done = True

    def _decode_midi(self, uri: str, start: float, gen: int) -> None:
        """MIDI: a lejátszástól független szintetizátor, a valós időnél jóval gyorsabban."""
        stream = None
        try:
            stream = midi_synth.open_uri(uri, SAMPLE_RATE)
            if start:
                stream.skip_to(start)
            for _ in range(MAX_DECODE_SECONDS * 4):
                stereo = np.frombuffer(stream.render(SAMPLE_RATE // 4), dtype=np.int16)
                if not len(stereo):
                    break
                chunk = stereo.reshape(-1, 2).mean(axis=1).astype(np.int16).tobytes()
                with self._lock:
                    if gen != self._gen:
                        return
                    self._buf += chunk
                    self._push_env(chunk)
        except ValueError:
            pass  # a lejátszó úgyis jelzi, hogy a fájl hibás
        finally:
            if stream:
                stream.close()
            with self._lock:
                if gen == self._gen:
                    self._done = True

    def _push_env(self, chunk: bytes) -> None:
        """(zár alatt hívandó) a beérkezett mintákból blokkonkénti min/max a hullámformához."""
        data = self._carry + chunk
        usable = len(data) // (2 * BLOCK) * (2 * BLOCK)
        if usable:
            arr = np.frombuffer(data[:usable], dtype=np.int16).reshape(-1, BLOCK)
            self._env_min.append(arr.min(axis=1))
            self._env_max.append(arr.max(axis=1))
            self._env_len += arr.shape[0]
        self._carry = data[usable:]

    def _stop_decoder(self) -> None:
        with self._lock:
            self._gen += 1
            proc, self._proc = self._proc, None
        if proc:
            proc.kill()

    def shutdown(self) -> None:
        self._stop_decoder()

    # ---------- képkocka ----------
    def _window(self, pos: float, count: int) -> np.ndarray | None:
        """A pos időpont körüli `count` db minta, vagy None, ha az még nincs meg."""
        with self._lock:
            if self._path is None:
                return None
            avail = len(self._buf) // 2 / SAMPLE_RATE
            end_known = self._start + avail
            need_restart = pos < self._start - 0.05 or (self._done and pos > end_known + 0.2 and
                                                        avail >= MAX_DECODE_SECONDS - 1) \
                or (not self._done and pos > end_known + 2)
            path = self._path
        if need_restart:
            self.load(path, max(pos - 0.5, 0.0))
            return None
        a = int((pos - self._start) * SAMPLE_RATE) - count // 2
        with self._lock:
            n = len(self._buf) // 2
            if a < 0 or a + count > n:
                if a < 0 and self._start == 0.0 and n >= count:  # a szám legeleje
                    a = 0
                else:
                    return None
            raw = bytes(self._buf[a * 2:(a + count) * 2])
        return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0

    def wave(self, pos: float, n: int = 1024) -> np.ndarray | None:
        """Élő hullámalak (oszcilloszkóp): n minta, felfutó nullátmenettől indítva, hogy álljon a kép."""
        x = self._window(pos, n * 2)
        if x is None:
            return None
        crossings = np.nonzero((x[: n - 1] < 0) & (x[1:n] >= 0))[0]
        start = int(crossings[0]) if len(crossings) else 0
        return x[start:start + n]

    def overview(self, bins: int, duration: float):
        """A teljes szám burkológörbéje `bins` oszlopra: (minimumok, maximumok, kész oszlopok száma),
        -1..1 közé normálva. A még ki nem bontott rész „nem kész”. None, ha nincs adat."""
        if bins <= 0 or duration <= 0:
            return None
        with self._lock:
            if self._path is None or not self._env_len:
                return None
            sig = (bins, self._env_len, round(duration, 1), self._start)
            if sig == self._ov_sig:
                return self._ov_cache
            mins = np.concatenate(self._env_min)
            maxs = np.concatenate(self._env_max)
            start = self._start
        total_blocks = duration * SAMPLE_RATE / BLOCK
        offset = start * SAMPLE_RATE / BLOCK
        edges = np.clip((np.linspace(0, total_blocks, bins + 1) - offset).astype(int), 0, len(mins))
        valid = edges[:-1] < len(mins)
        idx = edges[:-1][valid]
        ready = int(valid.sum())
        if not ready:
            return None
        hi = np.maximum.reduceat(maxs, idx).astype(np.float32)
        lo = np.minimum.reduceat(mins, idx).astype(np.float32)
        peak = max(float(hi.max()), float(-lo.min()), 3000.0)  # a halk számnál se nagyítsa a zajt
        result = (lo / peak, hi / peak, ready)
        with self._lock:
            self._ov_sig, self._ov_cache = sig, result
        return result

    def frame(self, pos: float, n_bars: int) -> np.ndarray | None:
        """Oszlopmagasságok 0..1 között (bal: mély, jobb: magas), vagy None, ha nincs adat."""
        x = self._window(pos, WINDOW)
        if x is None or n_bars <= 0:
            return None
        spec = np.abs(np.fft.rfft(x * _HANN)) / _NORM
        db = 20.0 * np.log10(spec + 1e-9)
        freqs = np.fft.rfftfreq(WINDOW, 1.0 / SAMPLE_RATE)
        # a magas hangok természetesen halkabbak: kicsit emeljük, hogy az oszlopok kiegyenlítettek legyenek
        db += 3.0 * np.log2(np.maximum(freqs, 20.0) / 700.0)

        # oszlop-középfrekvenciák logaritmikus skálán; több bin átlaga a sűrű magas oldalon
        edges = np.geomspace(MIN_FREQ, MAX_FREQ, n_bars + 1)
        centres = np.sqrt(edges[:-1] * edges[1:])
        out = np.empty(n_bars, dtype=np.float32)
        for i in range(n_bars):
            lo, hi = np.searchsorted(freqs, [edges[i], edges[i + 1]])
            if hi > lo:
                out[i] = db[lo:hi].max()
            else:  # keskeny sáv a mély oldalon: interpoláció a két szomszédos binből
                out[i] = np.interp(centres[i], freqs, db)
        return np.clip((out - DB_FLOOR) / DB_RANGE, 0.0, 1.0)

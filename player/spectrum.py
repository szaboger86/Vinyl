"""Színképelemző a vizualizációhoz.

Az ffmpeg háttérszálban nyers hangmintává bontja a lejátszott számot, és a lejátszási
pozíció körüli részből gyors Fourier-transzformációval (FFT) oszlopmagasságokat számol.
Mivel a pozíció alapján dolgozik, tekerésnél és szünetnél is szinkronban marad.
"""

import subprocess
import threading

import numpy as np

SAMPLE_RATE = 44100
WINDOW = 4096                 # ennyi mintából számol egy képkockát (~93 ms)
MAX_DECODE_SECONDS = 900      # ennyit bont ki egyszerre (memória: ~80 MB)
MIN_FREQ, MAX_FREQ = 35.0, 16000.0
DB_FLOOR, DB_RANGE = -78.0, 62.0   # ennyi dB-től ennyi dB tartományig skálázunk

_HANN = np.hanning(WINDOW).astype(np.float32)
# a teljes kivezérlésű szinusz csúcsa a Hann-ablakos FFT-ben ennyi
_NORM = WINDOW / 4.0


class SpectrumAnalyzer:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._buf = bytearray()
        self._start = 0.0        # a pufferben lévő első minta ideje (mp)
        self._proc: subprocess.Popen | None = None
        self._done = True
        self._path: str | None = None
        self._gen = 0            # új betöltésnél nő; a régi szál ebből látja, hogy le kell állnia
        self.available = True

    # ---------- betöltés ----------
    def load(self, path: str, start: float = 0.0) -> None:
        self._stop_decoder()
        with self._lock:
            self._gen += 1
            gen = self._gen
            self._buf = bytearray()
            self._start = max(start, 0.0)
            self._done = False
            self._path = path
        threading.Thread(target=self._decode, args=(path, self._start, gen), daemon=True).start()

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
        finally:
            proc.kill()
            proc.wait()
            with self._lock:
                if gen == self._gen:
                    self._done = True

    def _stop_decoder(self) -> None:
        with self._lock:
            self._gen += 1
            proc, self._proc = self._proc, None
        if proc:
            proc.kill()

    def shutdown(self) -> None:
        self._stop_decoder()

    # ---------- képkocka ----------
    def _samples(self, pos: float) -> np.ndarray | None:
        """A pos időpont körüli WINDOW db minta, vagy None, ha az még nincs meg."""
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
        centre = int((pos - self._start) * SAMPLE_RATE)
        a = centre - WINDOW // 2
        with self._lock:
            n = len(self._buf) // 2
            if a < 0 or a + WINDOW > n:
                if a < 0 and self._start == 0.0 and n >= WINDOW:  # a szám legeleje
                    a = 0
                else:
                    return None
            raw = bytes(self._buf[a * 2:(a + WINDOW) * 2])
        return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0

    def frame(self, pos: float, n_bars: int) -> np.ndarray | None:
        """Oszlopmagasságok 0..1 között (bal: mély, jobb: magas), vagy None, ha nincs adat."""
        x = self._samples(pos)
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

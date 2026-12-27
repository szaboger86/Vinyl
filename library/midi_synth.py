"""Élő MIDI-hang: a FluidSynth lejátszás közben állítja elő, fájl nélkül.

Az mpv a MIDI-t nem ismeri, ezért saját adatfolyamot kap (SCHEME://…, lásd Player): egy WAV-fejlécet,
utána pedig azt a hangot, amit a FluidSynth épp akkor számol ki. Így a tekerés, az equalizer, a hangerő
és az ALSA/soundbar-kimenet ugyanaz, mint más számoknál. A vizualizáció ugyanebből kap hangot, egy
második, a lejátszástól független példányból (player/spectrum.py).

Az URI minden adatot tartalmaz (fájl, hangszerkészlet, erősítés), ezért kimenetváltáskor újra megnyitható.
"""

from __future__ import annotations

import ctypes as C
import itertools
import os
import struct
import threading
from bisect import bisect_right
from pathlib import Path
from urllib.parse import parse_qs, urlencode

from library import midi

SCHEME = "vinyl-midi"
RATE = midi.SAMPLE_RATE
TAIL = 2.0            # mp: ennyi ideig csenghet le a dal vége
HEADER = 44           # a WAV-fejléc mérete
FRAME = 4             # bájt: 16 bites sztereó
MAX_FRAMES = 4096     # egy olvasás legfeljebb ennyi (~85 ms), hogy a megszakítás gyors legyen
_DONE = 3             # FLUID_PLAYER_DONE
_SILENCE = 8          # ez alatti csúcs már csend

_lib = None
_serial = itertools.count(1)


def _load_lib():
    """A libfluidsynth, a használt függvények típusaival; None, ha nincs telepítve."""
    global _lib
    if _lib is not None:
        return _lib
    try:
        lib = C.CDLL("libfluidsynth.so.3")
        ptr, num, text = C.c_void_p, C.c_int, C.c_char_p
        for name, result, args in (
            ("new_fluid_settings", ptr, []), ("delete_fluid_settings", None, [ptr]),
            ("fluid_settings_setnum", num, [ptr, text, C.c_double]),
            ("fluid_settings_setint", num, [ptr, text, num]),
            ("fluid_settings_setstr", num, [ptr, text, text]),
            ("new_fluid_synth", ptr, [ptr]), ("delete_fluid_synth", None, [ptr]),
            ("fluid_synth_sfload", num, [ptr, text, num]), ("fluid_synth_system_reset", num, [ptr]),
            ("fluid_synth_write_s16", num, [ptr, num, ptr, num, num, ptr, num, num]),
            ("new_fluid_player", ptr, [ptr]), ("delete_fluid_player", None, [ptr]),
            ("fluid_player_add_mem", num, [ptr, text, C.c_size_t]), ("fluid_player_play", num, [ptr]),
            ("fluid_player_stop", num, [ptr]), ("fluid_player_seek", num, [ptr, num]),
            ("fluid_player_get_status", num, [ptr]),
            ("fluid_set_log_function", ptr, [num, ptr, ptr]),
        ):
            func = getattr(lib, name)
            func.restype, func.argtypes = result, args
    except (OSError, AttributeError):
        return None
    for level in range(5):  # a hibákat mi jelezzük; a .dls-re írt „Not a SoundFont file” félrevezető
        lib.fluid_set_log_function(level, None, None)
    _lib = lib
    return lib


_playing: dict[int, str] = {}  # a lejátszó nyitott folyamai: azonosító → fájl


def playing() -> str:
    """A MIDI-fájl, amit a Vinyl most játszik (szünetben is); üres, ha nem MIDI szól."""
    return next(reversed(list(_playing.values())), "")


def available() -> bool:
    return _load_lib() is not None


class _Synth:
    """Egy szintetizátor betöltött hangszerkészlettel."""

    def __init__(self, font: str, gain: float, rate: int) -> None:
        lib = _load_lib()
        if lib is None:
            raise midi.MidiError("A MIDI lejátszásához a FluidSynth kell: "
                                 "sudo apt install fluidsynth fluid-soundfont-gm")
        self.lib = lib
        self.settings = lib.new_fluid_settings()
        lib.fluid_settings_setnum(self.settings, b"synth.sample-rate", rate)
        lib.fluid_settings_setnum(self.settings, b"synth.gain", gain)
        lib.fluid_settings_setint(self.settings, b"synth.lock-memory", 0)
        # az időt a kiszámolt minták adják, nem az óra: különben nem lehetne előre dolgozni
        lib.fluid_settings_setstr(self.settings, b"player.timing-source", b"sample")
        self.ptr = lib.new_fluid_synth(self.settings)
        for path in midi.soundfont_files(Path(font)):
            if lib.fluid_synth_sfload(self.ptr, os.fsencode(path), 1) < 0:
                self.close()
                raise midi.MidiError(f"A hangszerkészlet nem tölthető be: {path.name}")

    def close(self) -> None:
        if self.ptr:
            self.lib.delete_fluid_synth(self.ptr)
            self.lib.delete_fluid_settings(self.settings)
            self.ptr = None


# ---------- a készlet memóriában tartása ----------
# A FluidSynth az azonos készletet a folyamaton belül megosztja: amíg egy példány él, a következő
# betöltés gyors (a MuseScore készleténél 1,2 mp helyett 0,08).
_warm: tuple[str, _Synth] | None = None
_warm_lock = threading.Lock()


def _warm_up(font: str) -> None:
    global _warm
    with _warm_lock:
        if _warm and _warm[0] == font:
            return
        synth = _Synth(font, 1.0, RATE)
        old, _warm = _warm, (font, synth)
        if old:
            old[1].close()


def release() -> None:
    """A memóriában tartott készlet elengedése (már nem MIDI szól)."""
    global _warm
    with _warm_lock:
        old, _warm = _warm, None
        if old:
            old[1].close()


# ---------- az URI ----------
def is_uri(path: str) -> bool:
    return path.startswith(SCHEME + "://")


def _uri(path: str, font: str, gain: float) -> str:
    # n: minden megnyitásnak külön neve legyen, mert a python-mpv név szerint tartja nyilván őket
    return f"{SCHEME}://?" + urlencode({"path": path, "font": font, "gain": f"{gain:.2f}", "n": next(_serial)},
                                       errors="surrogateescape")


def _parse_uri(uri: str) -> tuple[str, str, float]:
    query = parse_qs(uri.partition("?")[2], errors="surrogateescape")
    return query["path"][0], query["font"][0], float(query["gain"][0])


def reopen(uri: str) -> str:
    """Ugyanaz a hang új néven, az újratöltéshez; más útvonalat nem változtat."""
    return _uri(*_parse_uri(uri)) if is_uri(uri) else uri


def prepare(path: str, soundfont: str = "", gain: float = midi.DEFAULT_GAIN) -> str:
    """Ellenőrzi a fájlt, betölti a készletet, és megadja a lejátszható URI-t. MidiError, ha nem megy.
    Lassú lemeznél vagy nagy készletnél eltarthat, ezért háttérszálból való."""
    if not available():
        raise midi.MidiError("A MIDI lejátszásához a FluidSynth kell: "
                             "sudo apt install fluidsynth fluid-soundfont-gm")
    font = midi.resolve_soundfont(soundfont)
    if font is None:
        raise midi.MidiError("Nincs telepített hangkészlet: sudo apt install fluid-soundfont-gm")
    if not midi.parse(path).tempo_map:
        raise midi.MidiError("Az SMPTE-időzítésű MIDI nem játszható le.")
    _warm_up(str(font))
    return _uri(path, str(font), min(midi.MAX_GAIN, max(midi.MIN_GAIN, gain)))


# ---------- a hang ----------
class MidiStream:
    """Egy MIDI élő hangja. Az mpv-nek tekerhető WAV-fájlnak látszik (read / seek / size / close)."""

    def __init__(self, path: str, font: str, gain: float, rate: int = RATE) -> None:
        info = midi.parse(path)
        self._data, self._ppq, self._tempo_map = midi.midi_data(path), info.ppq, info.tempo_map
        self._rate = rate
        self.frames = int((info.duration + TAIL) * rate)
        self.size = HEADER + self.frames * FRAME
        self._pos = 0        # a következő olvasás helye (bájt)
        self._at = 0         # ennyi képkockánál tart a szintetizátor
        self._player = None
        self._synth = _Synth(font, gain, rate)
        self._start(0)

    def _tick(self, seconds: float) -> int:
        """Hányadik ticknél tart a dal ennyi mp után (tempóváltásokkal)."""
        i = bisect_right(self._tempo_map, seconds, key=lambda entry: entry[1]) - 1
        tick, since, tempo = self._tempo_map[max(i, 0)]
        return tick + int((seconds - since) * 1e6 / tempo * self._ppq)

    def _start(self, frame: int) -> None:
        """A dal a megadott képkockától. Mindig új lejátszóval: a végigért vagy épp ugró nem tekerhető."""
        lib, synth = self._synth.lib, self._synth.ptr
        self._drop_player()
        lib.fluid_synth_system_reset(synth)
        self._player = lib.new_fluid_player(synth)
        lib.fluid_player_add_mem(self._player, self._data, len(self._data))
        lib.fluid_player_play(self._player)
        if frame:
            self._write(64)  # az első blokk tölti be a dalt; tekerni csak utána lehet
            if lib.fluid_player_seek(self._player, self._tick(frame / self._rate)) != 0:
                lib.fluid_player_stop(self._player)  # a dal vége után vagyunk: csak a lecsengés jön
                lib.fluid_synth_system_reset(synth)
        self._at = frame

    def _drop_player(self) -> None:
        if self._player:
            self._synth.lib.fluid_player_stop(self._player)
            self._synth.lib.delete_fluid_player(self._player)
            self._player = None

    def _write(self, count: int):
        buf = (C.c_int16 * (2 * count))()
        self._synth.lib.fluid_synth_write_s16(self._synth.ptr, count, buf, 0, 2, buf, 1, 2)
        return buf

    def render(self, count: int) -> bytes:
        """A következő legfeljebb `count` képkocka (16 bites sztereó); üres, ha vége a dalnak."""
        count = min(count, self.frames - self._at)
        if count <= 0 or not self._synth.ptr:
            return b""
        buf = self._write(count)
        self._at += count
        if self._synth.lib.fluid_player_get_status(self._player) == _DONE and max(buf) < _SILENCE > -min(buf):
            return b""  # lecsengett: ne kelljen kivárni a teljes ráhagyást
        return bytes(buf)

    def skip_to(self, seconds: float) -> None:
        self._start(int(seconds * self._rate))

    # ---------- az mpv felé ----------
    def _header(self) -> bytes:
        size = self.size - HEADER
        return (b"RIFF" + struct.pack("<I", 36 + size) + b"WAVEfmt "
                + struct.pack("<IHHIIHH", 16, 1, 2, self._rate, self._rate * FRAME, FRAME, 16)
                + b"data" + struct.pack("<I", size))

    def track_playing(self, path: str) -> None:
        _playing[id(self)] = path

    def seek(self, pos: int) -> int:
        self._pos = pos  # a szintetizátor csak a következő olvasásnál ugrik
        return pos

    def read(self, size: int) -> bytes:
        if self._pos < HEADER:
            data = self._header()[self._pos:self._pos + size]
        else:
            frame, offset = divmod(self._pos - HEADER, FRAME)
            if frame >= self.frames:
                return b""
            if frame != self._at:
                self._start(frame)
            count = min(max((size + offset) // FRAME, 1), MAX_FRAMES)
            data = self.render(count)[offset:offset + size]
        self._pos += len(data)
        return data

    def close(self) -> None:
        _playing.pop(id(self), None)
        self._drop_player()
        self._synth.close()


def open_uri(uri: str, rate: int = RATE) -> MidiStream:
    """ValueError-t ad, ha nem nyitható meg: ebből tudja az mpv, hogy a fájl hibás."""
    try:
        return MidiStream(*_parse_uri(uri), rate)
    except (midi.MidiError, OSError, KeyError) as exc:
        raise ValueError(str(exc)) from exc


def open_playback(uri: str) -> MidiStream:
    """A lejátszó (mpv) folyama; a vizualizációé nem számít használatnak, az az open_uri."""
    stream = open_uri(uri)
    stream.track_playing(_parse_uri(uri)[0])
    return stream

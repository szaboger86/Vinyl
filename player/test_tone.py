"""Próbadallam a Fade In / Fade Out kipróbálásához (Beállítások → Audió → Effektek → Kipróbálás).

Egyenletes hangerejű, lágy hangszínű arpeggio (C – Am – F – G), így a felerősödés és az elhalkulás
jól hallható: a dallam maga nem halkul és nem erősödik. A hossza a beállított idők összege és egy
néhány másodperces középső rész; a kész WAV a gyorsítótárba kerül.
"""

import wave
from pathlib import Path

import numpy as np

import app_paths

RATE = 48000
STEADY = 4.0       # mp: a teljes hangerejű középső rész
MIN_LENGTH = 6.0   # mp
NOTE = 0.25        # mp: egy arpeggio-hang hossza
LEVEL = 0.32       # a csúcs a teljes skálához képest

# akkordonként egy ütem (8 hang = 2 mp); MIDI-hangmagasságok
CHORDS = ((60, 64, 67, 72), (57, 60, 64, 69), (53, 57, 60, 65), (55, 59, 62, 67))


def _freq(note: int) -> float:
    return 440.0 * 2 ** ((note - 69) / 12)


def _tone(note: int, seconds: float) -> np.ndarray:
    """Egy hang néhány felhanggal és rövid be-/kifutással (ne pattogjon a hangok határán)."""
    t = np.arange(int(seconds * RATE)) / RATE
    f = _freq(note)
    wave_ = np.sin(2 * np.pi * f * t) + 0.35 * np.sin(4 * np.pi * f * t) + 0.12 * np.sin(6 * np.pi * f * t)
    env = np.minimum(1.0, np.minimum(t / 0.01, (seconds - t) / 0.03))
    return wave_ * env


def _pad(notes: tuple, seconds: float) -> np.ndarray:
    """Halk, kitartott akkord az arpeggio alatt."""
    t = np.arange(int(seconds * RATE)) / RATE
    out = sum(np.sin(2 * np.pi * _freq(n - 12) * t) for n in notes[:3])
    env = np.minimum(1.0, np.minimum(t / 0.05, (seconds - t) / 0.05))
    return out * env / 3


def length_for(fade_in: float, fade_out: float) -> float:
    return max(MIN_LENGTH, round((fade_in + fade_out + STEADY) * 2) / 2)


def build(seconds: float) -> np.ndarray:
    """Sztereó lebegőpontos minták, pontosan `seconds` hosszan."""
    bar = 8 * NOTE
    bars = []
    for chord in CHORDS:
        pattern = chord + chord[::-1][:4]
        melody = np.concatenate([_tone(n, NOTE) for n in pattern])
        bars.append(melody + 0.6 * _pad(chord, bar))
    loop = np.concatenate(bars)
    total = int(seconds * RATE)
    mono = np.tile(loop, total // len(loop) + 1)[:total]
    mono = mono / np.max(np.abs(mono)) * LEVEL
    # a vége rövid kifutást kap, hogy elhalkulás nélkül se kattanjon
    tail = min(len(mono), int(0.02 * RATE))
    mono[-tail:] *= np.linspace(1.0, 0.0, tail)
    # enyhe térhatás: a jobb csatorna pár ezredmásodperccel késik
    delay = int(0.004 * RATE)
    right = np.concatenate([np.zeros(delay), mono[:-delay]])
    return np.stack([mono, right], axis=1)


def fade_test_file(fade_in: float, fade_out: float) -> str:
    """A próbadallam WAV-ja (gyorsítótárból, ha már elkészült). OSError, ha nem írható."""
    seconds = length_for(fade_in, fade_out)
    folder = app_paths.CACHE_DIR / "proba"
    path = folder / f"fade-proba-{seconds:g}s.wav"
    if path.is_file():
        return str(path)
    folder.mkdir(parents=True, exist_ok=True)
    pcm = (build(seconds) * 32767).astype("<i2")
    part = path.with_suffix(".part")
    with wave.open(str(part), "wb") as out:
        out.setnchannels(2)
        out.setsampwidth(2)
        out.setframerate(RATE)
        out.writeframes(pcm.tobytes())
    Path(part).replace(path)
    return str(path)

"""Duplikátumok a lejátszási listában: azonos előadó + cím + album."""

import os
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

LOSSLESS = {"FLAC", "WAV", "WV", "APE", "AIFF", "AIF"}
# ennél nagyobb hosszeltérésnél lehet, hogy két külön felvétel (pl. „Intro” a CD1-en és a CD2-n)
SAME_LENGTH = 5.0


@dataclass(eq=False)
class Copy:
    track: dict           # a lejátszási lista eleme (maga az objektum, nem másolat)
    fmt: str
    size: int | None      # None: a fájl nincs meg
    sounding: bool        # épp ez szól: nem vehető ki
    keep: bool = True

    @property
    def duration(self) -> float:
        return self.track.get("duration") or 0


def _key(track: dict) -> tuple[str, ...]:
    """Kis- és nagybetű, valamint a szóközök száma nem számít; az ékezet igen (kor ≠ kör)."""
    return tuple(" ".join(unicodedata.normalize("NFC", track.get(k) or "").casefold().split())
                 for k in ("artist", "title", "album"))


def _size(path: str) -> int | None:
    try:
        return os.stat(path).st_size
    except OSError:
        return None


def _quality(c: Copy) -> tuple:
    rate = (c.size or 0) / c.duration if c.duration else 0
    return c.sounding, c.size is not None, c.fmt in LOSSLESS, rate


def find(queue: list[dict], sounding: dict | None = None) -> list[list[Copy]]:
    """A többször szereplő számok csoportjai. Előre bejelölve (keep) a szóló, ennek híján a legjobb
    minőségű példány, és ami a hossza alapján más felvétel lehet."""
    groups = defaultdict(list)
    for t in queue:
        groups[_key(t)].append(t)
    out = []
    for tracks in groups.values():
        if len(tracks) < 2:
            continue
        copies = [Copy(t, Path(t["path"]).suffix.lstrip(".").upper(), _size(t["path"]), t is sounding)
                  for t in tracks]
        best = max(copies, key=_quality)  # egyformáknál az első
        for c in copies:
            c.keep = c is best or bool(c.duration and best.duration
                                       and abs(c.duration - best.duration) > SAME_LENGTH)
        out.append(copies)
    return out


def trashable(removed: list[dict], remaining: list[dict]) -> list[str]:
    """A kivett számok közül a Lomtárba tehető fájlok: ami megvan, és a listán maradó számok
    egyike sem ugyanaz a fájl (kétszer felvett szám, vagy más útvonalon elért ugyanaz a fájl)."""
    used = {os.path.realpath(t["path"]) for t in remaining}
    out = {}
    for t in removed:
        real = os.path.realpath(t["path"])
        if real not in used and os.path.isfile(real):
            out.setdefault(real, t["path"])
    return list(out.values())

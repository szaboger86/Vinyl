"""Zenék tárolása: kézzel vezetett nyilvántartás arról, melyik előadó zenéi hol vannak.

Saját adat (nem a zenetár cache-e), ezért külön JSON-fájlban van: <DATA_DIR>/tarolas.json.
Előadónként egy bejegyzés, mezőnként tárolva – új oszlophoz elég a FIELDS-be felvenni:

    {"version": 1, "artists": {"ABBA": {"location": "/D-Linkshare/Volume_1"}}}

A program semmit nem mozgat a lemezen: ez csak nyilvántartás. Ha egy előadó kikerül a
zenetárból, a felületen nem látszik, de a beírt adata megmarad (visszakerüléskor előjön).
"""

import json
import os
from pathlib import Path

from app_log import LOG
from app_paths import DATA_DIR

STORAGE_PATH = DATA_DIR / "tarolas.json"
VERSION = 1

# a szerkeszthető mezők: (kulcs, oszlopcím) – a felület ebből építi az oszlopokat
FIELDS: tuple[tuple[str, str], ...] = (
    ("location", "Tárolás helye"),
)


class StorageRegistry:
    def __init__(self, path: Path | str = STORAGE_PATH) -> None:
        self.path = Path(path)
        self.artists: dict[str, dict[str, str]] = {}
        self._load()

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, ValueError) as exc:
            LOG.warning("A tárolási nyilvántartás nem olvasható (%s): %s", self.path, exc)
            return
        artists = data.get("artists") if isinstance(data, dict) else None
        if not isinstance(artists, dict):
            return
        for name, fields in artists.items():
            if isinstance(fields, dict):
                # ismeretlen (későbbi változatból való) mezőket is megtartunk
                self.artists[str(name)] = {str(k): str(v) for k, v in fields.items() if v}

    def save(self) -> None:
        """Atomikus mentés: előbb ideiglenes fájlba, aztán csere – így nem sérülhet félbe."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        data = {"version": VERSION, "artists": dict(sorted(self.artists.items()))}
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)

    def get(self, artist: str, field: str) -> str:
        return self.artists.get(artist, {}).get(field, "")

    def set(self, artists: list[str], field: str, value: str) -> None:
        """Egy mező beállítása egy vagy több előadónál; üres érték = törlés."""
        value = value.strip()
        for artist in artists:
            fields = self.artists.setdefault(artist, {})
            if value:
                fields[field] = value
            else:
                fields.pop(field, None)
            if not fields:
                del self.artists[artist]
        self.save()

    def values(self, field: str) -> list[str]:
        """Az eddig beírt különböző értékek (pl. a helyek felajánlásához), ábécé szerint."""
        return sorted({f[field] for f in self.artists.values() if f.get(field)}, key=str.casefold)

"""Beszerzési lista: milyen előadót / albumot szeretnénk még beszerezni.

Saját adat (nem a zenetár cache-e), ezért külön JSON-fájlban van: <DATA_DIR>/wishlist.json.
Egy tétel: {"id", "artist", "album", "added", "done"} – a dátumok ISO alakban (ÉÉÉÉ-HH-NN),
a "done" üres, amíg a tétel nincs kipipálva.
"""

import json
import os
from datetime import date
from pathlib import Path

from app_log import LOG
from app_paths import DATA_DIR

WISHLIST_PATH = DATA_DIR / "wishlist.json"


def today() -> str:
    return date.today().isoformat()


class Wishlist:
    def __init__(self, path: Path | str = WISHLIST_PATH) -> None:
        self.path = Path(path)
        self.items: list[dict] = []
        self._load()

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, ValueError) as exc:
            LOG.warning("A beszerzési lista nem olvasható (%s): %s", self.path, exc)
            return
        self.items = [
            {"id": int(it.get("id", i + 1)), "artist": str(it.get("artist", "")),
             "album": str(it.get("album", "")), "added": str(it.get("added", "")),
             "done": str(it.get("done") or "")}
            for i, it in enumerate(data if isinstance(data, list) else [])
        ]

    def save(self) -> None:
        """Atomikus mentés: előbb ideiglenes fájlba, aztán csere – így nem sérülhet félbe."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.items, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)

    def get(self, item_id: int) -> dict | None:
        return next((it for it in self.items if it["id"] == item_id), None)

    def add(self, artist: str, album: str) -> dict:
        new_id = max((it["id"] for it in self.items), default=0) + 1
        item = {"id": new_id, "artist": artist.strip(), "album": album.strip(),
                "added": today(), "done": ""}
        self.items.append(item)
        self.save()
        return item

    def update(self, item_id: int, **fields) -> None:
        item = self.get(item_id)
        if item is None:
            return
        item.update({k: v for k, v in fields.items() if k in ("artist", "album")})
        self.save()

    def set_done(self, item_id: int, done: bool) -> None:
        item = self.get(item_id)
        if item is None:
            return
        item["done"] = today() if done else ""
        self.save()

    def remove(self, item_ids: list[int]) -> None:
        ids = set(item_ids)
        self.items = [it for it in self.items if it["id"] not in ids]
        self.save()

    def pending(self) -> list[dict]:
        """Beszerzendők, a felvétel sorrendjében."""
        return [it for it in self.items if not it["done"]]

    def completed(self) -> list[dict]:
        """Beszerzettek, a legutóbb kipipált legfelül."""
        return sorted((it for it in self.items if it["done"]),
                      key=lambda it: (it["done"], it["id"]), reverse=True)

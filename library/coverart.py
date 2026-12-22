"""Albumborítók az internetről: MusicBrainz (melyik kiadás) + Cover Art Archive (a kép).

A MusicBrainz-keresés a kiadásokat (release) adja vissza; a Cover Art Archive ugyanazzal az
azonosítóval tárolja a borítót, kicsinyített (250/500/1200 px-es, JPEG) változatokban is.
Mindkettő ingyenes, kulcs nem kell; a MusicBrainz kéréskorlátját a webinfo modul tartja.

A kép <albummappa>/cover.jpg néven kerül a lemezre (a library.covers ezt találja meg elsőként);
a régi cover.jpg ilyenkor a Lomtárba kerül.

Minden letöltő függvény blokkoló: háttérszálból kell hívni.
"""

import os
import re
import time
import urllib.error
import urllib.request

from PySide6.QtCore import QBuffer, QByteArray, QFile, QIODevice
from PySide6.QtGui import QImage

from library import webinfo
from library.covers import IMAGE_EXTENSIONS
from library.db import fold

CAA_ROOT = "https://coverartarchive.org"
CAA = f"{CAA_ROOT}/release"
AUTO_MAX_TRIES = 4  # automatikus keresésnél legfeljebb ennyi képet próbálunk albumonként
COVER_NAME = "cover.jpg"
SEARCH_LIMIT = 15  # ennyi kiadást kérünk a MusicBrainztől
MAX_CANDIDATES = 12  # ennyi különböző borítót mutatunk legfeljebb
AUTO_MIN_SCORE = 95  # automatikus mentéshez a MusicBrainz-pontszám alsó határa
FULL_SIZES = ("1200", "500")  # a mentett kép: a legnagyobb elérhető kicsinyített változat
THUMB_SIZE = "250"
JPEG_QUALITY = 92
CAA_TIMEOUT = 30  # mp; az archive.org képenként akár 5–10 mp-ig is tölt
CAA_RETRIES = 1  # lassú / 5xx válasz után még ennyiszer próbálja
MB_RETRIES = 5  # a MusicBrainz gyakran túlterhelt (503): türelmesebben, mint az Infó panel


def _get_bytes(url: str, retries: int = CAA_RETRIES) -> bytes | None:
    """GET; 404 (nincs ilyen kép) -> None, hálózati hiba -> webinfo.Offline.
    A Cover Art Archive (archive.org) néha nagyon lassú vagy 5xx-et ad: ilyenkor újrapróbálja."""
    req = urllib.request.Request(url, headers={"User-Agent": webinfo.USER_AGENT})
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=CAA_TIMEOUT) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            if exc.code in (400, 404):
                return None
            if exc.code < 500 or attempt == retries:
                raise webinfo.Offline(f"{exc.code} {url}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            if attempt == retries:
                raise webinfo.Offline(f"{exc} {url}") from exc
        time.sleep(2 * (attempt + 1))
    return None


def _norm(text: str) -> str:
    """Összehasonlításhoz: kisbetű, ékezet és írásjelek nélkül."""
    return " ".join(re.sub(r"[^\w]+", " ", fold(text or "")).split())


_YEAR = r"(?:19|20)\d{2}"
# elöl: „(1984) X”, „[1984] - X” vagy „1984 - X” – elválasztó nélkül („1984 (For …)”) nem
_LEADING_YEAR = re.compile(rf"^(?:[(\[]{_YEAR}[)\]]\s*(?:[-–—._:]\s*)?|{_YEAR}\s*[-–—._:]\s*)")
_TRAILING_YEAR = re.compile(rf"\s*(?:[-–—]\s*{_YEAR}|[(\[]{_YEAR}[)\]])\s*$")
_QUALITY = re.compile(r"\s*[(\[][^)\]]*\b(?:flac|mp3|aac|ogg|wav|dts|kbps|\d+\s*bit|24[-/]\d+|"
                      r"vbr|cbr|lossless|web|cd\s*rip|vinyl\s*rip)\b[^)\]]*[)\]]", re.IGNORECASE)


def search_title(artist: str, album: str) -> str:
    """Az albumnév kereséshez: a mappanévből származó kiegészítések nélkül.

    „1984 - Bál az Operában” -> „Bál az Operában”; „KFT - 1984 - X” -> „X”;
    „X (1984)”, „X [FLAC]” -> „X”. Ha semmi nem maradna (pl. az „1984” című album), marad."""
    title = album.strip()
    if artist and title.casefold().startswith(artist.casefold()):
        rest = title[len(artist):].lstrip()
        if rest[:1] in "-–—:":
            title = rest[1:].strip()
    for _ in range(2):  # „(1984) X [FLAC]”: több kiegészítés is lehet egymás után
        title = _QUALITY.sub("", title)
        title = _TRAILING_YEAR.sub("", title)
        stripped = _LEADING_YEAR.sub("", title)
        if stripped.strip():
            title = stripped
    title = title.strip(" -–—_.")
    return title or album.strip()


def search(artist: str, album: str) -> list[dict]:
    """A MusicBrainz kiadásai az albumra, a legjobb egyezés elöl. Az albumnevet a search_title
    tisztítja meg (évszám, formátumjelzés stb. nélkül).

    Elem: {mbid, rgid, title, artist, date, country, format, score}. Hálózati hiba: webinfo.Offline."""
    album = search_title(artist, album)
    query = f"release:{webinfo._quote(album)}"
    if artist:
        query += f" AND artist:{webinfo._quote(artist)}"
    found = []
    for rel in webinfo._mb("release", MB_RETRIES, query=query, limit=SEARCH_LIMIT).get("releases", []):
        credit = "".join(c.get("name", "") + c.get("joinphrase", "")
                         for c in rel.get("artist-credit", []))
        formats = sorted({m.get("format", "") for m in rel.get("media", []) if m.get("format")})
        found.append({"mbid": rel["id"], "rgid": rel.get("release-group", {}).get("id", ""),
                      "title": rel.get("title", ""), "artist": credit,
                      "date": rel.get("date", ""), "country": rel.get("country", ""),
                      "format": ", ".join(formats), "score": int(rel.get("score", 0))})
    return found


def thumbnail(mbid: str) -> bytes | None:
    """A kiadás elülső borítója kicsiben (250 px), vagy None, ha nincs."""
    return _get_bytes(f"{CAA}/{mbid}/front-{THUMB_SIZE}")


def full_image(mbid: str, kind: str = "release") -> bytes | None:
    """Az elülső borító mentéshez (1200, ha nincs, 500 px), vagy None.
    kind: "release" (egy kiadás) vagy "release-group" (az album jellemző borítója)."""
    for size in FULL_SIZES:
        data = _get_bytes(f"{CAA_ROOT}/{kind}/{mbid}/front-{size}")
        if data:
            return data
    return None


def is_confident(cand: dict, artist: str, album: str) -> bool:
    """Elég biztos-e a találat ahhoz, hogy kérdés nélkül elmentsük (automatikus keresés)."""
    if cand["score"] < AUTO_MIN_SCORE or _norm(cand["title"]) != _norm(search_title(artist, album)):
        return False
    return not artist or _norm(artist) in _norm(cand["artist"])


def auto_cover(artist: str, album: str) -> bytes | None:
    """Automatikus keresés: az első biztos találat borítója, vagy None (nincs találat).
    Hálózati hiba: webinfo.Offline (ilyenkor az albumot nem szabad megjelölni).

    Előbb az album („release group”) jellemző borítóját kéri – albumonként egy kép, a
    Cover Art Archive lassú –, és csak ha az nincs, az egyes kiadásokét."""
    sure = [c for c in search(artist, album) if is_confident(c, artist, album)]
    tries = [(rg, "release-group") for rg in dict.fromkeys(c["rgid"] for c in sure if c["rgid"])]
    tries += [(c["mbid"], "release") for c in sure]
    for mbid, kind in tries[:AUTO_MAX_TRIES]:
        data = full_image(mbid, kind)
        if data:
            return data
    return None


def _to_jpeg(data: bytes) -> bytes | None:
    """Bármilyen kép JPEG-ként (a JPEG változatlanul marad, nem tömörítjük újra)."""
    if data[:3] == b"\xff\xd8\xff":
        return data
    img = QImage.fromData(data)
    if img.isNull():
        return None
    buf = QBuffer()
    buf.open(QIODevice.WriteOnly)
    if not img.save(buf, "JPG", JPEG_QUALITY):
        return None
    return bytes(QByteArray(buf.data()))


def save_cover(directory: str, data: bytes) -> str:
    """A kép mentése <mappa>/cover.jpg néven. A meglévő „cover” nevű képek (cover.jpg,
    Cover.JPG, cover.png …) a Lomtárba kerülnek, hogy ne versenyezzenek az újjal.
    Visszaad: a mentett fájl útja. Hiba: OSError (érthető üzenettel)."""
    jpeg = _to_jpeg(data)
    if jpeg is None:
        raise OSError("a fájl nem olvasható képként")
    target = os.path.join(directory, COVER_NAME)
    tmp = os.path.join(directory, ".cover.jpg.part")
    with open(tmp, "wb") as f:
        f.write(jpeg)
    for old in _cover_files(directory):
        if not QFile.moveToTrash(old):
            os.remove(tmp)
            raise OSError(f"a régi {os.path.basename(old)} nem helyezhető a Lomtárba")
    os.replace(tmp, target)
    return target


def _cover_files(directory: str) -> list[str]:
    """A mappa „cover” nevű képfájljai (kis-nagybetűtől függetlenül)."""
    try:
        entries = list(os.scandir(directory))
    except OSError:
        return []
    return [e.path for e in entries if e.is_file()
            and os.path.splitext(e.name)[0].lower() == "cover"
            and os.path.splitext(e.name)[1].lower() in IMAGE_EXTENSIONS]

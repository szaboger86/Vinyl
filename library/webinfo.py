"""Zenei információk az internetről: MusicBrainz (azonosítás, adatok) + Wikipédia (leírás).

A MusicBrainz találja meg pontosan az előadót / albumot / számot (így nem egy névrokon
cikke jön), és a hozzá tartozó Wikidata-elemen át a Wikipédia-cikket – előbb magyarul,
ha nincs, angolul. Mindkét szolgáltatás ingyenes, kulcs nem kell hozzá.

A válaszok gyorsítótárba kerülnek (<CACHE_DIR>/webinfo/), így egy előadót csak egyszer
kérdezünk le; a „nincs találat” is tárolódik, de hamarabb lejár. A MusicBrainz szabálya
szerint másodpercenként legfeljebb egy kérést küldünk.

Minden függvény blokkoló (urllib): háttérszálból kell hívni (lásd ui/info_panel.py).
"""

import hashlib
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from app_log import LOG
from app_paths import CACHE_DIR
from app_version import APP_NAME, APP_VERSION

CACHE = CACHE_DIR / "webinfo"
USER_AGENT = f"{APP_NAME}/{APP_VERSION} (personal music player)"
MB_API = "https://musicbrainz.org/ws/2"
WIKI_LANGS = ("hu", "en")
TIMEOUT = 10
FOUND_TTL = 90 * 86400  # talált adat: 90 napig jó
MISSING_TTL = 7 * 86400  # „nincs találat”: egy hét múlva újra megpróbáljuk
MIN_SCORE = 90  # a MusicBrainz-keresés pontszáma (0–100), ami alatt nem fogadjuk el

_mb_lock = threading.Lock()
_mb_last = 0.0


class Offline(Exception):
    """Nincs hálózat vagy a szolgáltatás nem válaszol – ilyenkor nem gyorsítótárazunk."""


# ---------- HTTP ----------
def _get_json(url: str, retries: int = 3) -> dict:
    """GET + JSON. A 503-at (a MusicBrainz „túlterhelt”, kéréskorlát) a Retry-After szerint
    néhányszor újrapróbálja; tartós hibánál Offline."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT,
                                               "Accept": "application/json"})
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                return json.load(resp)
        except urllib.error.HTTPError as exc:
            if exc.code in (400, 404):
                return {}
            if exc.code in (429, 503) and attempt < retries:
                try:
                    wait = float(exc.headers.get("Retry-After", 1))
                except ValueError:
                    wait = 1.0
                time.sleep(min(max(wait, 1.0), 5.0) * (attempt + 1))
                continue
            raise Offline(f"{exc.code} {url}") from exc
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            raise Offline(f"{exc} {url}") from exc
    raise Offline(url)


def _mb(path: str, _retries: int = 3, **params) -> dict:
    """MusicBrainz-kérés, legfeljebb másodpercenként egy. _retries: túlterheltség (503)
    esetén ennyiszer próbálja újra."""
    global _mb_last
    params["fmt"] = "json"
    url = f"{MB_API}/{path}?{urllib.parse.urlencode(params)}"
    with _mb_lock:
        wait = _mb_last + 1.05 - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        try:
            return _get_json(url, _retries)
        finally:
            _mb_last = time.monotonic()


def _quote(text: str) -> str:
    """Lucene-kifejezés a MusicBrainz-kereséshez: idézőjelbe, a különleges jelek kiszűrve."""
    return '"' + text.replace("\\", " ").replace('"', " ") + '"'


# ---------- gyorsítótár ----------
def _cache_file(key: str):
    return CACHE / (hashlib.sha1(key.encode("utf-8")).hexdigest() + ".json")


def _cached(key: str, fetch):
    """A kulcshoz tartozó adat a gyorsítótárból, vagy letöltve (fetch()) és eltárolva."""
    path = _cache_file(key)
    try:
        entry = json.loads(path.read_text(encoding="utf-8"))
        ttl = FOUND_TTL if entry.get("data") else MISSING_TTL
        if time.time() - entry.get("time", 0) < ttl:
            return entry.get("data")
    except (OSError, ValueError):
        pass
    data = fetch()  # Offline: továbbmegy, nem tárolunk
    try:
        CACHE.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"time": time.time(), "key": key, "data": data},
                                  ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)
    except OSError as exc:
        LOG.debug("Webinfó gyorsítótár nem írható: %s", exc)
    return data


# ---------- Wikipédia ----------
def _wiki_title_from_wikidata(qid: str) -> tuple[str, str] | None:
    """(nyelv, cikkcím) a Wikidata-elem hivatkozásaiból, a WIKI_LANGS sorrendjében."""
    sites = "|".join(f"{lang}wiki" for lang in WIKI_LANGS)
    data = _get_json("https://www.wikidata.org/w/api.php?" + urllib.parse.urlencode(
        {"action": "wbgetentities", "ids": qid, "props": "sitelinks", "sitefilter": sites,
         "format": "json"}))
    links = data.get("entities", {}).get(qid, {}).get("sitelinks", {})
    for lang in WIKI_LANGS:
        if f"{lang}wiki" in links:
            return lang, links[f"{lang}wiki"]["title"]
    return None


def _wiki_summary(lang: str, title: str) -> dict | None:
    data = _get_json(f"https://{lang}.wikipedia.org/api/rest_v1/page/summary/"
                     + urllib.parse.quote(title.replace(" ", "_"), safe=""))
    if not data.get("extract") or data.get("type") == "disambiguation":
        return None
    return {"lang": lang, "title": data.get("title", title), "text": data["extract"],
            "url": data.get("content_urls", {}).get("desktop", {}).get("page", "")}


def _wiki_for(entity: str, mbid: str) -> dict | None:
    """A MusicBrainz-elemhez kapcsolt Wikipédia-cikk összefoglalója (Wikidatán át)."""
    data = _mb(f"{entity}/{mbid}", inc="url-rels")
    wiki_links = {}
    for rel in data.get("relations", []):
        url = rel.get("url", {}).get("resource", "")
        if rel.get("type") == "wikidata":
            found = _wiki_title_from_wikidata(url.rstrip("/").rsplit("/", 1)[-1])
            if found:
                return _wiki_summary(*found)
        elif rel.get("type") == "wikipedia" and ".wikipedia.org/wiki/" in url:
            lang = url.split("//", 1)[1].split(".", 1)[0]
            wiki_links[lang] = urllib.parse.unquote(url.rsplit("/wiki/", 1)[1])
    for lang in WIKI_LANGS:  # régebbi elemeknél közvetlen Wikipédia-hivatkozás van
        if lang in wiki_links:
            return _wiki_summary(lang, wiki_links[lang])
    return None


# ---------- előadó, album, szám ----------
def _best(items: list[dict], name: str, key: str = "name") -> dict | None:
    """A legjobb találat: pontos (kisbetűtől független) névegyezés, különben a legmagasabb pontszám."""
    good = [it for it in items if int(it.get("score", 0)) >= MIN_SCORE]
    exact = [it for it in good if (it.get(key) or "").casefold() == name.casefold()]
    return (exact or good or [None])[0]


def artist_info(name: str) -> dict | None:
    """Előadó: {mbid, name, type, country, area, begin, end, disambiguation, wiki}."""
    def fetch():
        found = _best(_mb("artist", query=f"artist:{_quote(name)}", limit=5)
                      .get("artists", []), name)
        if not found:
            return None
        span = found.get("life-span", {})
        return {"mbid": found["id"], "name": found.get("name", name),
                "type": found.get("type", ""), "country": found.get("country", ""),
                "area": found.get("area", {}).get("name", ""),
                "begin": span.get("begin", ""), "end": span.get("end", ""),
                "ended": bool(span.get("ended")),
                "disambiguation": found.get("disambiguation", ""),
                "wiki": _wiki_for("artist", found["id"])}
    return _cached(f"artist:{name.casefold()}", fetch)


def album_info(artist_mbid: str, album: str) -> dict | None:
    """Album (MusicBrainz „release group”): {mbid, title, type, date, wiki}."""
    def fetch():
        found = _best(_mb("release-group", query=f"releasegroup:{_quote(album)} AND arid:{artist_mbid}",
                          limit=5).get("release-groups", []), album, "title")
        if not found:
            return None
        return {"mbid": found["id"], "title": found.get("title", album),
                "type": found.get("primary-type", ""), "date": found.get("first-release-date", ""),
                "wiki": _wiki_for("release-group", found["id"])}
    return _cached(f"album:{artist_mbid}:{album.casefold()}", fetch)


def track_info(artist_mbid: str, title: str) -> dict | None:
    """Szám: {mbid, title, date, wiki} – a Wikipédia-cikket a hozzá tartozó műből (work) keresi."""
    def fetch():
        found = _best(_mb("recording", query=f"recording:{_quote(title)} AND arid:{artist_mbid}",
                          limit=5).get("recordings", []), title, "title")
        if not found:
            return None
        rec = _mb(f"recording/{found['id']}", inc="work-rels")
        wiki = None
        for rel in rec.get("relations", []):
            work = rel.get("work")
            if rel.get("type") == "performance" and work:
                wiki = _wiki_for("work", work["id"])
                break
        return {"mbid": found["id"], "title": found.get("title", title),
                "date": found.get("first-release-date", ""), "wiki": wiki}
    return _cached(f"track:{artist_mbid}:{title.casefold()}", fetch)

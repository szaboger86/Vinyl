"""Rádióállomások: a beépített lista, és az adás által küldött „most szól” szöveg tisztítása."""

import re
import unicodedata
from dataclasses import dataclass


@dataclass(eq=False)
class Station:
    name: str
    genre: str
    group: str            # a bal oldali Műfajok alatti csoport
    country: str          # „HU” vagy más országkód
    codec: str
    bitrate: int          # kbit/s
    url: str
    talk: bool = False    # hírek, beszélgetés
    favorite: bool = False
    own: bool = False     # a felhasználó által felvett stream
    id: int = 0           # saját streamnél az adatbázisbeli szám
    now: str = ""         # „előadó – cím”; csak hallgatás közben ismert

    @property
    def key(self) -> str:
        """Állandó azonosító a mentett adatokhoz (a beépített állomás címe később változhat)."""
        return f"own:{self.id}" if self.own else f"builtin:{self.name}"

    @property
    def quality(self) -> str:
        rate = f"{self.bitrate} kbit/s" if self.bitrate else ""
        return f"{rate} {self.codec}".strip() or "ismeretlen"

    @property
    def hd(self) -> bool:
        return self.codec == "FLAC" or self.bitrate >= 256


GROUPS = ("Pop", "Rock", "Jazz", "Klasszikus", "Elektronikus", "Chillout", "Népzene", "Vegyes", "Hírek")


def builtin_stations() -> list[Station]:
    """A címeket, a kodeket és a bitrátát valódi csatlakozással ellenőriztük (2026. december)."""
    return [
        Station("Kossuth Rádió", "hírek / beszélgetős", "Hírek", "HU", "MP3", 192,
                "https://icast.connectmedia.hu/4736/mr1.mp3", talk=True),
        Station("Petőfi Rádió", "pop", "Pop", "HU", "MP3", 192,
                "https://mr-stream.connectmedia.hu/4738/mr2.mp3"),
        Station("Bartók Rádió", "klasszikus", "Klasszikus", "HU", "MP3", 320,
                "https://mr-stream.connectmedia.hu/4742/mr3hq.mp3"),
        Station("Dankó Rádió", "népzene / nóta", "Népzene", "HU", "AAC", 96,
                "https://mr-stream.connectmedia.hu/4747/mr7.aac"),
        Station("Rádió 1", "dance / pop", "Pop", "HU", "MP3", 128,
                "https://icast.connectmedia.hu/5201/live.mp3"),
        Station("Retro Rádió", "retro / pop", "Pop", "HU", "MP3", 128,
                "https://icast.connectmedia.hu/5001/live.mp3"),
        Station("Rock FM 103.9", "rock", "Rock", "HU", "MP3", 320,
                "https://icast.connectmedia.hu/5301/live.mp3"),
        Station("Jazzy Rádió", "jazz", "Jazz", "HU", "MP3", 128,
                "https://radio.musorok.org/listen/jazzy/jazzy.mp3"),
        Station("Klasszik Rádió 92.1", "klasszikus", "Klasszikus", "HU", "MP3", 192,
                "https://www.klasszikradio.hu/klasszik.mp3"),
        Station("Tilos Rádió", "közösségi rádió", "Vegyes", "HU", "MP3", 256,
                "https://stream.tilos.hu/tilos"),
        Station("Klubrádió", "közélet / beszélgetős", "Hírek", "HU", "MP3", 192,
                "https://a7.asurahosting.com:8160/radio.mp3", talk=True),
        Station("InfoRádió", "hírek", "Hírek", "HU", "MP3", 96,
                "https://stream.infostart.hu/stream", talk=True),
        Station("Radio Swiss Jazz", "jazz", "Jazz", "CH", "MP3", 128,
                "http://stream.srg-ssr.ch/m/rsj/mp3_128"),
        Station("SomaFM: Groove Salad", "ambient / chillout", "Chillout", "US", "MP3", 256,
                "https://ice2.somafm.com/groovesalad-256-mp3"),
        Station("Radio Paradise", "vegyes / rock", "Vegyes", "US", "FLAC", 900,
                "https://stream.radioparadise.com/flac"),
    ]


def text_of(raw: str | bytes | None) -> str:
    """Az adás szövegmezője; ami nem UTF-8, azt a régebbi magyar kiszolgálók Latin-2-ben küldik."""
    if isinstance(raw, bytes):
        raw = raw.decode("iso8859_2", "replace")
    return " ".join((raw or "").split())


def clean_title(raw: str | bytes | None) -> str:
    """Az adás `icy-title` mezőjéből „előadó – cím”, vagy üres, ha nem számcím van benne.

    Több állomás csak a saját nevét vagy szlogenjét küldi (pl. a közmédia), más a szolgáltatója
    reklámját: számcímnek azt tekintjük, amiben van „előadó - cím” elválasztás."""
    text = text_of(raw)
    artist, dash, title = text.partition(" - ")
    if (not dash or not artist.strip() or not title.strip() or "azuracast" in text.lower()
            or re.fullmatch(r"(https?://|www\.)\S+|[\w-]+\.(hu|com|net|org|fm|ch)", title.strip().lower())):
        return ""
    return f"{artist.strip()} – {title.strip()}"


def _words(text: str) -> set[str]:
    plain = unicodedata.normalize("NFKD", text.lower()).encode("ascii", "ignore").decode()
    return set(re.findall(r"[a-z0-9.]+", plain))


def is_slogan(title: str, station: str) -> bool:
    """Igaz, ha az „előadó” valójában az állomás neve („90.9 Jazzy rádió – Együtt vagyunk”)."""
    name = _words(station)
    return bool(name) and name <= _words(title.partition(" – ")[0])

"""Rádióállomások. Egyelőre csak próbaadatok a felület kialakításához: egyik sem szól.

A nevek ismerős állomások, de a bitráta, a műsor és a „most szól” kitalált mintaszöveg.
"""

from dataclasses import dataclass


@dataclass
class Station:
    name: str
    genre: str
    group: str            # a bal oldali Műfajok alatti csoport
    country: str          # „HU” vagy más országkód
    codec: str
    bitrate: int          # kbit/s
    program: str = ""
    now: str = ""         # „előadó – cím”, ahogy az adás küldi (nem minden állomás küld ilyet)
    talk: bool = False    # hírek, beszélgetés
    favorite: bool = False
    own: bool = False     # a felhasználó által felvett stream

    @property
    def quality(self) -> str:
        return f"{self.bitrate} kbit/s {self.codec}"

    @property
    def hd(self) -> bool:
        return self.codec == "FLAC" or self.bitrate >= 256


GROUPS = ("Pop", "Rock", "Jazz", "Klasszikus", "Elektronikus", "Chillout", "Népzene", "Hírek")


def demo_stations() -> list[Station]:
    return [
        Station("Kossuth Rádió", "hírek / beszélgetős", "Hírek", "HU", "AAC", 128,
                "Déli Krónika", "", talk=True, favorite=True),
        Station("Petőfi Rádió", "pop", "Pop", "HU", "MP3", 192,
                "Kívánságműsor", "Halott Pénz – Amikor feladnád", favorite=True),
        Station("Bartók Rádió", "klasszikus", "Klasszikus", "HU", "FLAC", 900,
                "Hangversenyek közvetítése", "Mozart – g-moll szimfónia", favorite=True),
        Station("Dankó Rádió", "népzene / nóta", "Népzene", "HU", "MP3", 128, "Nótacsokor"),
        Station("Rádió 1", "dance / pop", "Elektronikus", "HU", "MP3", 192, "Reggeli show"),
        Station("Retro Rádió", "retro / pop", "Pop", "HU", "MP3", 192, "", "ABBA – Dancing Queen"),
        Station("Jazzy Rádió", "jazz", "Jazz", "HU", "AAC", 192,
                "Jazz délután", "Miles Davis – So What", favorite=True),
        Station("Klasszik Rádió 92.1", "klasszikus", "Klasszikus", "HU", "MP3", 192,
                "", "Liszt Ferenc – II. magyar rapszódia"),
        Station("Rock FM", "rock", "Rock", "HU", "MP3", 320, "", "Deep Purple – Highway Star"),
        Station("BBC Radio 3", "klasszikus", "Klasszikus", "GB", "AAC", 320, "Afternoon Concert"),
        Station("SomaFM: Groove Salad", "ambient / chillout", "Chillout", "US", "MP3", 256,
                "", "Zero 7 – In the Waiting Line"),
        Station("Saját próba stream", "vegyes", "", "", "OGG", 160, own=True),
    ]

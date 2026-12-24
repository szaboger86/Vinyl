<p align="center">
  <img src="docs/kepek/ikon.png" alt="Vinyl ikon: bakelitlemez" width="96">
</p>

<h1 align="center">Vinyl</h1>

<p align="center">
  Zenelejátszó és zenetár-kezelő Linuxra, magyar felülettel, online rádióval.
</p>

![A Vinyl főablaka sötét témával: előadók, albumok, lejátszási lista és vizualizáció](docs/kepek/fokepernyo-sotet.png)

A Vinyl egy saját fejlesztésű asztali zenelejátszó, elsősorban Debian és KDE Plasma alá.
A saját zenefájljaidat rendezi áttekinthető zenetárba, a lejátszást az mpv végzi.
A projekt aktív fejlesztés alatt áll.

> **Megjegyzés az AI-közreműködésről:** A kód nagy része AI (Claude) segítségével
> készült, emberi tervezés, irányítás és folyamatos ellenőrzés mellett. A
> funkcionalitásért és a projekt irányáért a szerző felel.

## Mit tud?

| Terület | Mit kínál |
|---|---|
| **Zenetár** | Előadó, album és mappa szerinti nézet, gyors, ékezetektől független keresés |
| **Lejátszás** | Lejátszási lista mentése és betöltése (M3U, PLS), duplikátumok eltávolítása |
| **Online rádió** | Beépített állomások, saját streamek, kedvencek, a hallott számok előzményei |
| **Hangzás** | 12 sávos equalizer, választható hangkimenet, „Miért nem szól?” hibakereső |
| **Vizualizáció** | Oszlopok, spektrum, hullámforma, oszcilloszkóp és Winamp-szerű látvány |
| **Borítók és infó** | Albumborítók letöltése, leírás az előadóról és az albumról az internetről |
| **Rendszerezés** | MP3-tagszerkesztő, borítókezelő, beszerzési lista, zenék tárolásának nyilvántartása |
| **Asztal** | Tálcaikon, értesítések, vezérlés a KDE Médialejátszóból és a médiagombokkal (MPRIS) |
| **Megjelenés** | Sötét és világos téma |

**Ismert formátumok:** FLAC, MP3, OGG, Opus, M4A/MP4, AAC, WAV, WavPack, APE, WMA, AIFF, MKA, MPC

<details markdown="1">
<summary><b>Így néz ki világos témával</b></summary>

![A Vinyl főablaka világos témával](docs/kepek/fokepernyo-vilagos.png)

</details>

A képeken látható előadók, albumok és borítók kitaláltak.

## Telepítés

```bash
git clone https://github.com/szaboger86/Vinyl.git
cd Vinyl
```

### Debian csomagból

```bash
bash packaging/deb/build_deb.sh
sudo apt install ./packaging/deb/dist/vinyl*.deb
```

A csomagkészítéshez a gépen kell lennie a PySide6-nak
(`sudo apt install python3-pyside6.qtwidgets`). A program a rendszer csomagjaira épül, ezért
olyan kiadás kell hozzá, amelynek a tárolójában megvannak (például Debian 13).

### Futtatás forrásból

Python 3.11 vagy újabb, a `python3-venv` és a `libmpv2` csomag kell hozzá.

```bash
sudo apt install python3-venv libmpv2
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python main.py
```

A vizualizációhoz az `ffmpeg` csomag is szükséges.

## Első lépések

1. **Fájl → Mappa hozzáadása a tárhoz…** (`Ctrl+O`): válaszd ki a zenéket tartalmazó mappát.
2. A program beolvassa a számokat, a fájljaid közben a helyükön maradnak.
3. Kattints duplán egy számra, és már szól is.

| Billentyű | Művelet |
|---|---|
| `Ctrl+O` | Mappa hozzáadása a tárhoz |
| `F5` | Könyvtár frissítése |
| `Ctrl+F` | Keresés |
| `Ctrl+B` | Beszerzési lista |
| `Ctrl+,` | Beállítások |
| `Ctrl+Q` | Kilépés |

## Fejlesztőknek

<details markdown="1">
<summary><b>A projekt szerkezete</b></summary>

```text
Vinyl/
├── main.py           indítás
├── app_version.py    név, verzió, csatorna (ágonként eltér)
├── app_paths.py      hol tárolja a program az adatait
├── library/          zenetár, címkék, borítók, rádió, lejátszólisták
├── player/           lejátszás (mpv), hangkimenet, színképelemzés
├── ui/               a felület
├── tests/            automatikus tesztek
└── packaging/deb/    a .deb csomag készítése
```

</details>

<details markdown="1">
<summary><b>Hol vannak az adatok?</b></summary>

A `<név>` a stabil változatnál `vinyl`, a fejlesztőinél `vinyl-dev`, így a kettő nem nyúl
egymás adataihoz.

| Mi | Hely |
|---|---|
| Zenetár, rádió, listák | `~/.local/share/<név>/` |
| Beállítások | `~/.config/<név>/settings.conf` |
| Gyorsítótár | `~/.cache/<név>/` |
| Napló | `~/.local/state/<név>/` |

</details>

<details markdown="1">
<summary><b>Tesztek</b></summary>

Soundbar és hang nélkül futnak, a saját beállításokhoz és a zenetárhoz nem nyúlnak:

```bash
.venv/bin/python -m unittest
```

Ugyanez a programból: **Eszközök → Önellenőrzés** (a telepített változatban is).

</details>

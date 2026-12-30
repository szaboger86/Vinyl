"""MIDI és RMI: a fájl adatainak kiolvasása és a hangkészletek. A hangot a library/midi_synth.py adja.

Az RMI egy RIFF-burok a MIDI körül („RIFF … RMID data …”, mellette INFO-mezők: cím, szerző …);
a FluidSynth nem ismeri, ezért csak a „data” részt kapja meg.

A hangkészletek (SoundFont) kezelése a Retro-Game-Launcher midi_service.py-jából való: a szokásos
mappák, az .sf2/.sf3/.dls formátum, és a kiegészítő (önmagában nem szóló) készletek.
"""

from __future__ import annotations

import os
import struct
from dataclasses import dataclass, field
from pathlib import Path

MIDI_EXTENSIONS = {".mid", ".midi", ".rmi", ".kar"}

# ---------- hangkészletek ----------
SOUNDFONT = Path("/usr/share/sounds/sf2/FluidR3_GM.sf2")  # alapértelmezés (fluid-soundfont-gm)
SOUNDFONT_DIRS = (
    Path("/usr/share/sounds/sf2"),
    Path("/usr/share/sounds/sf3"),
    Path("/usr/share/soundfonts"),
    Path.home() / ".local" / "share" / "soundfonts",
)
# a .dls a Windows „Microsoft GS Wavetable SW Synth” hangkészletének formátuma (gm.dls): a
# Debian FluidSynth-je (libinstpatch-csel) közvetlenül betölti
SOUNDFONT_SUFFIXES = {".sf2", ".sf3", ".dls"}
# kiegészítő hangkészletek: önmagukban nincs bennük alap hangszer, az alapkészlettel együtt kell
# betölteni (a fluid-soundfont-gs csak a GS-bővítés a FluidR3_GM-hez)
ADDON_SOUNDFONTS = {"fluidr3_gs": "FluidR3_GM"}
SOUNDFONT_NAMES = {
    "fluidr3_gm.sf2": "FluidR3 General MIDI (alapértelmezett)",
    "timgm6mb.sf2": "TimGM6mb (kicsi, könnyű)",
    "opl-3_fm_128m.sf2": "Sound Blaster FM / OPL3 (retró)",
    "gm.dls": "Microsoft GS Wavetable (gm.dls)",
    "default-gm.sf2": "Rendszer alapértelmezett (default-GM)",
}
DEFAULT_GAIN = 1.0  # a FluidSynth alapértéke (0,2) túl halk
MIN_GAIN, MAX_GAIN = 0.1, 2.0
SAMPLE_RATE = 48000


def is_midi(path: str) -> bool:
    return Path(path).suffix.lower() in MIDI_EXTENSIONS


def is_addon_soundfont(path: Path) -> bool:
    return path.stem.lower() in ADDON_SOUNDFONTS


def soundfont_files(path: Path) -> list[Path]:
    """A betöltendő fájlok: kiegészítőnél előbb az alapkészlet (a később betöltött élvez elsőbbséget)."""
    base = ADDON_SOUNDFONTS.get(path.stem.lower())
    if base:
        for suffix in (".sf2", ".sf3"):
            candidate = path.with_name(base + suffix)
            if candidate.is_file():
                return [candidate, path]
    return [path]


def available_soundfonts() -> list[Path]:
    """A telepített hangkészletek (a hivatkozások, pl. default-GM, egyszer szerepelnek)."""
    found: dict[str, Path] = {}
    for folder in SOUNDFONT_DIRS:
        try:
            entries = sorted(folder.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            continue
        for path in entries:
            if path.suffix.lower() in SOUNDFONT_SUFFIXES and path.is_file() and not is_addon_soundfont(path):
                real = os.path.realpath(path)
                found.setdefault(real, Path(real))
    return list(found.values())


def soundfont_label(path: Path) -> str:
    return SOUNDFONT_NAMES.get(path.name.lower(), path.stem)


def resolve_soundfont(chosen: str) -> Path | None:
    """A választott hangkészlet; ha nincs vagy eltűnt, az alapértelmezett (vagy bármelyik telepített)."""
    if chosen and Path(chosen).is_file():
        return Path(chosen)
    if SOUNDFONT.is_file():
        return SOUNDFONT
    fonts = available_soundfonts()
    return fonts[0] if fonts else None


# ---------- az RMI-burok ----------
def _riff_chunks(data: bytes, start: int, end: int):
    pos = start
    while pos + 8 <= end:
        cid, size = data[pos:pos + 4], struct.unpack("<I", data[pos + 4:pos + 8])[0]
        yield cid, data[pos + 8:pos + 8 + size]
        pos += 8 + size + (size & 1)


def split_rmi(data: bytes) -> tuple[bytes, dict[str, str], bool]:
    """(MIDI-adat, INFO-mezők, van-e beágyazott DLS-hangkészlet). Nem RMI-nél (adat, {}, False)."""
    if data[:4] != b"RIFF" or data[8:12] != b"RMID":
        return data, {}, False
    midi, info, dls = b"", {}, False
    for cid, body in _riff_chunks(data, 12, len(data)):
        if cid == b"data":
            midi = body
        elif cid == b"LIST" and body[:4] == b"INFO":
            for key, value in _riff_chunks(body, 4, len(body)):
                info[key.decode("ascii", "replace")] = _text(value.rstrip(b"\0"))
        elif cid == b"LIST" and body[:4] == b"DLS ":
            dls = True
        elif cid == b"RIFF" and body[:4] == b"DLS ":
            dls = True
    return midi, info, dls


RMI_INFO_LABELS = {
    "INAM": "Cím", "IART": "Előadó", "ICOP": "Szerzői jog", "ICMT": "Megjegyzés",
    "ICRD": "Dátum", "IGNR": "Műfaj", "ISFT": "Készítő program", "ISBJ": "Tárgy",
    "IENG": "Készítette", "IKEY": "Kulcsszavak", "ITCH": "Digitalizálta", "ISRC": "Forrás",
}


# ---------- a MIDI elemzése ----------
GM_PROGRAMS = (
    "Acoustic Grand Piano", "Bright Acoustic Piano", "Electric Grand Piano", "Honky-tonk Piano",
    "Electric Piano 1", "Electric Piano 2", "Harpsichord", "Clavinet", "Celesta", "Glockenspiel",
    "Music Box", "Vibraphone", "Marimba", "Xylophone", "Tubular Bells", "Dulcimer", "Drawbar Organ",
    "Percussive Organ", "Rock Organ", "Church Organ", "Reed Organ", "Accordion", "Harmonica",
    "Tango Accordion", "Acoustic Guitar (nylon)", "Acoustic Guitar (steel)", "Electric Guitar (jazz)",
    "Electric Guitar (clean)", "Electric Guitar (muted)", "Overdriven Guitar", "Distortion Guitar",
    "Guitar Harmonics", "Acoustic Bass", "Electric Bass (finger)", "Electric Bass (pick)",
    "Fretless Bass", "Slap Bass 1", "Slap Bass 2", "Synth Bass 1", "Synth Bass 2", "Violin", "Viola",
    "Cello", "Contrabass", "Tremolo Strings", "Pizzicato Strings", "Orchestral Harp", "Timpani",
    "String Ensemble 1", "String Ensemble 2", "Synth Strings 1", "Synth Strings 2", "Choir Aahs",
    "Voice Oohs", "Synth Voice", "Orchestra Hit", "Trumpet", "Trombone", "Tuba", "Muted Trumpet",
    "French Horn", "Brass Section", "Synth Brass 1", "Synth Brass 2", "Soprano Sax", "Alto Sax",
    "Tenor Sax", "Baritone Sax", "Oboe", "English Horn", "Bassoon", "Clarinet", "Piccolo", "Flute",
    "Recorder", "Pan Flute", "Blown Bottle", "Shakuhachi", "Whistle", "Ocarina", "Lead 1 (square)",
    "Lead 2 (sawtooth)", "Lead 3 (calliope)", "Lead 4 (chiff)", "Lead 5 (charang)", "Lead 6 (voice)",
    "Lead 7 (fifths)", "Lead 8 (bass + lead)", "Pad 1 (new age)", "Pad 2 (warm)", "Pad 3 (polysynth)",
    "Pad 4 (choir)", "Pad 5 (bowed)", "Pad 6 (metallic)", "Pad 7 (halo)", "Pad 8 (sweep)",
    "FX 1 (rain)", "FX 2 (soundtrack)", "FX 3 (crystal)", "FX 4 (atmosphere)", "FX 5 (brightness)",
    "FX 6 (goblins)", "FX 7 (echoes)", "FX 8 (sci-fi)", "Sitar", "Banjo", "Shamisen", "Koto",
    "Kalimba", "Bagpipe", "Fiddle", "Shanai", "Tinkle Bell", "Agogo", "Steel Drums", "Woodblock",
    "Taiko Drum", "Melodic Tom", "Synth Drum", "Reverse Cymbal", "Guitar Fret Noise", "Breath Noise",
    "Seashore", "Bird Tweet", "Telephone Ring", "Helicopter", "Applause", "Gunshot",
)
DRUM_CHANNEL = 9  # a 10. csatorna a General MIDI-ben az ütősöké
_KEYS_MAJOR = ("Cesz", "Gesz", "Desz", "Asz", "Esz", "B", "F", "C", "G", "D", "A", "E", "H", "Fisz", "Cisz")
_KEYS_MINOR = ("asz", "esz", "b", "f", "c", "g", "d", "a", "e", "h", "fisz", "cisz", "gisz", "disz", "aisz")


def _text(raw: bytes) -> str:
    for enc in ("utf-8", "cp1250"):
        try:
            return raw.decode(enc).strip()
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", "replace").strip()


class MidiError(Exception):
    pass


@dataclass
class MidiInfo:
    kind: str = "MIDI"                  # MIDI · RMI
    format: int = 0                     # 0: egy sáv · 1: több, egyszerre szóló sáv · 2: önálló minták
    tracks: int = 0
    division: str = ""                  # pl. „480 tick / negyed”
    duration: float = 0.0               # mp
    ppq: int = 0                        # tick / negyed (SMPTE-időzítésnél 0)
    # tempószakaszok: (kezdő tick, kezdete mp-ben, mikroszekundum / negyed); SMPTE-nél üres
    tempo_map: list[tuple[int, float, int]] = field(default_factory=list)
    tempos: list[float] = field(default_factory=list)  # BPM, előfordulási sorrendben (egyedi)
    time_signatures: list[str] = field(default_factory=list)
    keys: list[str] = field(default_factory=list)
    track_names: list[str] = field(default_factory=list)
    instruments: dict[int, list[str]] = field(default_factory=dict)  # csatorna (1–16) → hangszerek
    notes: int = 0
    channels: list[int] = field(default_factory=list)  # használt csatornák (1–16)
    copyright: list[str] = field(default_factory=list)
    texts: list[str] = field(default_factory=list)
    lyrics: int = 0                     # dalszöveg-események száma (karaoke)
    markers: list[str] = field(default_factory=list)
    sysex: int = 0
    standard: str = ""                  # GM / GS / XG, ha a fájl bejelenti
    rmi_info: dict[str, str] = field(default_factory=dict)
    rmi_dls: bool = False

    @property
    def title(self) -> str:
        return self.rmi_info.get("INAM", "")

    @property
    def artist(self) -> str:
        return self.rmi_info.get("IART", "")


def _vlq(data: bytes, pos: int) -> tuple[int, int]:
    value = 0
    for _ in range(4):
        if pos >= len(data):
            raise MidiError("csonka adat")
        b = data[pos]
        pos += 1
        value = (value << 7) | (b & 0x7F)
        if not b & 0x80:
            break
    return value, pos


def _uniq(items: list) -> list:
    return list(dict.fromkeys(items))


def parse(path: str) -> MidiInfo:
    """A MIDI vagy RMI fájl adatai. MidiError, ha nem olvasható."""
    try:
        raw = Path(path).read_bytes()
    except OSError as exc:
        raise MidiError(str(exc)) from exc
    data, rmi_info, dls = split_rmi(raw)
    info = MidiInfo(kind="RMI" if raw[:4] == b"RIFF" else "MIDI", rmi_info=rmi_info, rmi_dls=dls)
    if data[:4] != b"MThd" or len(data) < 14:
        raise MidiError("nem MIDI-fájl")
    hlen = struct.unpack(">I", data[4:8])[0]
    info.format, ntracks, division = struct.unpack(">HHH", data[8:14])
    smpte = bool(division & 0x8000)
    if smpte:
        fps = 256 - (division >> 8)
        info.division = f"SMPTE {fps} kép/mp, {division & 0xFF} tick/kép"
        ticks_per_sec = fps * (division & 0xFF)
    else:
        info.division = f"{division} tick / negyed"
        ticks_per_sec = 0
        if not division:
            raise MidiError("hibás időzítés")
    pos = 8 + hlen
    tempo_events: list[tuple[int, int]] = []  # (tick, mikroszekundum / negyed)
    end_tick = 0
    channels: set[int] = set()
    programs: dict[int, list[str]] = {}
    track_ends: list[int] = []
    while pos + 8 <= len(data) and len(track_ends) < ntracks:
        cid, size = data[pos:pos + 4], struct.unpack(">I", data[pos + 4:pos + 8])[0]
        body = data[pos + 8:pos + 8 + size]
        pos += 8 + size
        if cid != b"MTrk":
            continue
        tick, p, status, name = 0, 0, 0, ""
        while p < len(body):
            delta, p = _vlq(body, p)
            tick += delta
            if p >= len(body):
                break
            b = body[p]
            if b == 0xFF:  # meta-esemény
                mtype = body[p + 1] if p + 1 < len(body) else 0
                length, p = _vlq(body, p + 2)
                payload = body[p:p + length]
                p += length
                if mtype == 0x51 and length == 3:
                    tempo_events.append((tick, int.from_bytes(payload, "big")))
                elif mtype == 0x58 and length >= 2:
                    info.time_signatures.append(f"{payload[0]}/{2 ** payload[1]}")
                elif mtype == 0x59 and length >= 2:
                    sf = payload[0] - 256 if payload[0] > 127 else payload[0]
                    if -7 <= sf <= 7:
                        info.keys.append(f"{_KEYS_MINOR[sf + 7]}-moll" if payload[1] else f"{_KEYS_MAJOR[sf + 7]}-dúr")
                elif mtype == 0x03 and not name:
                    name = _text(payload)
                elif mtype == 0x02:
                    info.copyright.append(_text(payload))
                elif mtype == 0x01:
                    info.texts.append(_text(payload))
                elif mtype == 0x05:
                    info.lyrics += 1
                elif mtype == 0x06:
                    info.markers.append(_text(payload))
                elif mtype == 0x2F:
                    break
                continue
            if b in (0xF0, 0xF7):  # rendszerüzenet (sysex)
                length, p = _vlq(body, p + 1)
                msg = body[p:p + length]
                p += length
                info.sysex += 1
                if msg.startswith(b"\x7e\x7f\x09\x01"):
                    info.standard = info.standard or "GM"
                elif len(msg) > 4 and msg[0] == 0x41 and msg[2] == 0x42:
                    info.standard = "GS"
                elif len(msg) > 3 and msg[0] == 0x43 and msg[2] == 0x4C:
                    info.standard = "XG"
                continue
            if b & 0x80:
                status = b
                p += 1
            elif not status:
                raise MidiError("hibás eseménysor")
            kind, ch = status & 0xF0, status & 0x0F
            nbytes = 1 if kind in (0xC0, 0xD0) else 2
            args = body[p:p + nbytes]
            p += nbytes
            if kind == 0x90 and len(args) == 2 and args[1] > 0:
                info.notes += 1
                channels.add(ch)
            elif kind == 0xC0 and args:
                label = "Ütősök (dobkészlet)" if ch == DRUM_CHANNEL else GM_PROGRAMS[args[0] & 0x7F]
                programs.setdefault(ch, [])
                if label not in programs[ch]:
                    programs[ch].append(label)
        track_ends.append(tick)
        if name:
            info.track_names.append(name)
    info.tracks = len(track_ends)
    if not track_ends:
        raise MidiError("nincs benne sáv")
    end_tick = max(track_ends) if info.format != 2 else sum(track_ends)
    for ch in channels:  # programváltás nélkül a 0. hangszer (zongora), a 10. csatornán dob
        programs.setdefault(ch, ["Ütősök (dobkészlet)" if ch == DRUM_CHANNEL else GM_PROGRAMS[0]])
    info.channels = sorted(c + 1 for c in channels)
    info.instruments = {c + 1: programs[c] for c in sorted(programs)}
    # a hossz a tempótérkép szerint
    if smpte:
        info.duration = end_tick / ticks_per_sec if ticks_per_sec else 0.0
    else:
        info.ppq = division
        tempo, last_tick, seconds = 500000, 0, 0.0
        info.tempo_map.append((0, 0.0, tempo))
        for t, us in sorted(tempo_events):
            if t > end_tick:
                break
            seconds += (t - last_tick) * tempo / 1e6 / division
            tempo, last_tick = us, t
            info.tempo_map.append((t, seconds, us))
        seconds += (end_tick - last_tick) * tempo / 1e6 / division
        info.duration = seconds
    info.tempos = _uniq([round(60e6 / us, 1) for _t, us in sorted(tempo_events)]) or [120.0]
    info.time_signatures = _uniq(info.time_signatures)
    info.keys = _uniq(info.keys)
    return info


def midi_data(path: str) -> bytes:
    """A lejátszható MIDI-adat (RMI-nél a burokból kivéve)."""
    raw = Path(path).read_bytes()
    return split_rmi(raw)[0]

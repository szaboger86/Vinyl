"""Médiainfó: minden, ami egy zenefájlból kiderül, szakaszokra bontva (az Eszközök → Médiainfó ablakhoz).

Források: az ffprobe (tároló, hangsávok: kodek, profil, bitráta, mintavétel, bitmélység,
csatornakiosztás, nyelv), a mutagen (címkék; MP3-nál a CBR/VBR mód és a LAME-kódoló adatai,
FLAC-nál az MD5 és a kódoló), MIDI/RMI-nél a saját elemző (library/midi.py).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from library import midi

Rows = list[tuple[str, str]]


@dataclass
class Section:
    title: str
    rows: Rows = field(default_factory=list)


def _num(value: float, digits: int = 1) -> str:
    text = f"{value:.{digits}f}".rstrip("0").rstrip(".") if digits else f"{value:.0f}"
    return text.replace(".", ",")


def fmt_size(size: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size} B" if unit == "B" else f"{_num(size, 1)} {unit}"
        size /= 1024
    return ""


def fmt_duration(seconds: float) -> str:
    seconds = float(seconds or 0)
    h, rest = divmod(int(seconds), 3600)
    m, s = divmod(rest, 60)
    ms = int(round((seconds - int(seconds)) * 1000))
    return (f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}") + f",{ms:03d}"


def fmt_bitrate(bps) -> str:
    try:
        bps = float(bps)
    except (TypeError, ValueError):
        return ""
    return f"{_num(bps / 1000, 0 if bps >= 100000 else 1)} kbps" if bps > 0 else ""


def fmt_rate(hz) -> str:
    try:
        return f"{_num(float(hz) / 1000, 3)} kHz"
    except (TypeError, ValueError):
        return ""


CHANNELS = {1: "1 (mono)", 2: "2 (sztereó)", 3: "3", 4: "4", 6: "6 (5.1)", 8: "8 (7.1)"}


def _ffprobe(path: str) -> dict:
    if not shutil.which("ffprobe"):
        return {}
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format",
                              "-show_streams", "-show_chapters", path],
                             capture_output=True, text=True, timeout=30, check=False).stdout
        return json.loads(out or "{}")
    except (OSError, subprocess.SubprocessError, ValueError):
        return {}


def _file_section(path: str, fmt_name: str = "", duration: float = 0.0, bitrate=None) -> Section:
    p = Path(path)
    sec = Section("Fájl", [("Név", p.name), ("Mappa", str(p.parent))])
    try:
        st = p.stat()
        grouped = f"{st.st_size:,}".replace(",", " ")
        sec.rows.append(("Méret", f"{fmt_size(st.st_size)} ({grouped} bájt)"))
        sec.rows.append(("Módosítva", time.strftime("%Y. %m. %d. %H:%M", time.localtime(st.st_mtime))))
    except OSError:
        pass
    if fmt_name:
        sec.rows.append(("Formátum", fmt_name))
    if duration:
        sec.rows.append(("Hossz", fmt_duration(duration)))
    if bitrate:
        sec.rows.append(("Teljes bitráta", fmt_bitrate(bitrate)))
    return sec


def _stream_section(n: int, total: int, st: dict, file_bitrate) -> Section:
    tags = {k.lower(): v for k, v in (st.get("tags") or {}).items()}
    title = f"Hangsáv {n}" if total > 1 else "Hang"
    if tags.get("title"):
        title += f" – {tags['title']}"
    rows: Rows = []
    codec = st.get("codec_long_name") or st.get("codec_name", "")
    rows.append(("Kodek", f"{codec} ({st.get('codec_name', '')})" if st.get("codec_name") and codec != st.get("codec_name") else codec))
    if st.get("profile"):
        rows.append(("Profil", st["profile"]))
    bitrate = st.get("bit_rate") or tags.get("bps") or (file_bitrate if total == 1 else None)
    if fmt_bitrate(bitrate):
        rows.append(("Bitráta", fmt_bitrate(bitrate)))
    if st.get("sample_rate"):
        rows.append(("Mintavétel", fmt_rate(st["sample_rate"])))
    bits = st.get("bits_per_raw_sample") or st.get("bits_per_sample")
    if bits and str(bits) != "0":
        rows.append(("Bitmélység", f"{bits} bit"))
    if st.get("sample_fmt"):
        rows.append(("Mintaformátum", st["sample_fmt"]))
    ch = st.get("channels")
    if ch:
        rows.append(("Csatornák", CHANNELS.get(ch, str(ch))))
    if st.get("channel_layout"):
        rows.append(("Csatornakiosztás", st["channel_layout"]))
    if tags.get("language") and tags["language"] != "und":
        rows.append(("Nyelv", tags["language"]))
    disp = st.get("disposition") or {}
    if total > 1:
        rows.append(("Alapértelmezett", "igen" if disp.get("default") else "nem"))
    if st.get("duration"):
        rows.append(("Hossz", fmt_duration(float(st["duration"]))))
    return Section(title, rows)


# a címkék magyar felirata: ID3-keretek és Vorbis/Matroska-kulcsok
TAG_LABELS = {
    "TIT2": "Cím", "TPE1": "Előadó", "TPE2": "Albumelőadó", "TALB": "Album", "TCON": "Műfaj",
    "TDRC": "Év", "TYER": "Év", "TRCK": "Sorszám", "TPOS": "Lemez", "TCOM": "Szerző",
    "COMM": "Megjegyzés", "TENC": "Kódolta", "TSSE": "Kódoló program", "TCOP": "Szerzői jog",
    "TPUB": "Kiadó", "TBPM": "Tempó (BPM)", "USLT": "Dalszöveg", "TLEN": "Hossz (ms)",
    "title": "Cím", "artist": "Előadó", "albumartist": "Albumelőadó", "album artist": "Albumelőadó",
    "album": "Album", "genre": "Műfaj", "date": "Év", "date_recorded": "Év", "year": "Év",
    "tracknumber": "Sorszám", "discnumber": "Lemez", "composer": "Szerző", "comment": "Megjegyzés",
    "description": "Leírás", "copyright": "Szerzői jog", "publisher": "Kiadó", "encoder": "Kódoló",
    "replaygain_track_gain": "ReplayGain (szám)", "replaygain_album_gain": "ReplayGain (album)",
    "replaygain_track_peak": "ReplayGain-csúcs (szám)", "replaygain_album_peak": "ReplayGain-csúcs (album)",
}


def tag_label(key: str) -> str:
    """„Cím (TIT2)” – a nyers kulcs mellett a magyar név, ha ismert."""
    base = key.split(":")[0]
    label = TAG_LABELS.get(base) or TAG_LABELS.get(key.casefold()) or TAG_LABELS.get(base.casefold())
    extra = key[len(base) + 1:].strip(":") if ":" in key else ""
    if base in ("TXXX", "COMM") and extra:
        label = (label + ", " if label else "") + extra
    return f"{label} ({base})" if label and label.casefold() != key.casefold() else (label or key)


def _mutagen_details(path: str) -> tuple[Rows, Rows, int]:
    """(kódolási részletek, címkék, beágyazott képek száma)."""
    try:
        import mutagen
        f = mutagen.File(path)
    except Exception:
        return [], [], 0
    if f is None:
        return [], [], 0
    info, details = f.info, []
    cls = type(info).__name__
    if cls == "MPEGInfo":
        details.append(("MPEG", f"MPEG-{_num(info.version, 1)} Layer {info.layer}"))
        mode = {0: "nincs jelölve (valószínűleg CBR)", 1: "CBR (állandó)", 2: "VBR (változó)",
                3: "ABR (átlagos)"}
        bm = getattr(info, "bitrate_mode", None)
        if bm is not None:
            details.append(("Bitráta-mód", mode.get(int(bm), str(bm))))
        cm = {0: "sztereó", 1: "joint stereo", 2: "kettős csatorna", 3: "mono"}.get(getattr(info, "mode", -1))
        if cm:
            details.append(("Csatornamód", cm))
        if getattr(info, "encoder_info", ""):
            details.append(("Kódoló", info.encoder_info))
        if getattr(info, "encoder_settings", ""):
            details.append(("Kódoló beállítása", info.encoder_settings))
        if getattr(info, "track_gain", None) is not None:
            details.append(("LAME ReplayGain (szám)", f"{_num(info.track_gain, 1)} dB"))
        tags = getattr(f, "tags", None)
        if tags is not None and getattr(tags, "version", None):
            details.append(("ID3", "v" + ".".join(map(str, tags.version[:2]))))
    elif cls == "StreamInfo" and hasattr(info, "md5_signature"):  # FLAC
        if info.md5_signature:
            details.append(("MD5 (hangadat)", f"{info.md5_signature:032x}"))
        if getattr(info, "total_samples", 0):
            details.append(("Minták száma", f"{info.total_samples:,}".replace(",", " ")))
        vendor = getattr(getattr(f, "tags", None), "vendor", "")
        if vendor:
            details.append(("Kódoló", vendor))
        details.append(("Blokkméret", f"{info.min_blocksize}–{info.max_blocksize}"))
    pictures = len(getattr(f, "pictures", []) or [])
    tag_rows: Rows = []
    tags = getattr(f, "tags", None)
    if tags is not None:
        try:
            items = list(tags.items())
        except Exception:
            items = []
        for key, value in items:
            k = str(key)
            if k.startswith(("APIC", "covr", "METADATA_BLOCK_PICTURE")):
                pictures += 1
                continue
            text = "; ".join(map(str, value)) if isinstance(value, list) else str(value)
            if hasattr(value, "text"):
                text = "; ".join(map(str, value.text))
            text = text.replace("\0", " ").strip()
            if text and len(text) < 2000:
                tag_rows.append((tag_label(k), text))
    return details, sorted(tag_rows, key=lambda r: r[0].casefold()), pictures


def _midi_sections(path: str, soundfont: str) -> list[Section]:
    try:
        info = midi.parse(path)
    except midi.MidiError as exc:
        return [_file_section(path), Section("MIDI", [("Hiba", f"nem olvasható: {exc}")])]
    kind = "RMI (RIFF MIDI)" if info.kind == "RMI" else "Standard MIDI File"
    sections = [_file_section(path, kind, info.duration)]
    typ = {0: "0 – egyetlen sáv", 1: "1 – több, egyszerre szóló sáv", 2: "2 – önálló minták"}
    rows: Rows = [("MIDI-típus", typ.get(info.format, str(info.format))), ("Sávok", str(info.tracks)),
                  ("Időfelbontás", info.division)]
    if info.standard:
        rows.append(("Szabvány", info.standard))
    tempos = info.tempos
    tempo = f"{_num(tempos[0])} BPM" if len(tempos) == 1 else \
        f"{_num(min(tempos))}–{_num(max(tempos))} BPM ({len(tempos)} tempóváltás)"
    rows.append(("Tempó", tempo))
    if info.time_signatures:
        rows.append(("Ütemmutató", ", ".join(info.time_signatures[:6])))
    if info.keys:
        rows.append(("Hangnem", ", ".join(info.keys[:4])))
    rows.append(("Hangjegyek", f"{info.notes:,}".replace(",", " ")))
    rows.append(("Használt csatornák", ", ".join(map(str, info.channels)) or "–"))
    if info.lyrics:
        rows.append(("Dalszöveg (karaoke)", f"{info.lyrics} esemény"))
    if info.sysex:
        rows.append(("Rendszerüzenetek (SysEx)", str(info.sysex)))
    sections.append(Section("MIDI", rows))
    if info.instruments:
        sections.append(Section("Hangszerek (General MIDI)",
                                [(f"{ch}. csatorna", ", ".join(names)) for ch, names in info.instruments.items()]))
    if info.track_names:
        sections.append(Section("Sávnevek", [(f"{i}.", n) for i, n in enumerate(info.track_names, 1)]))
    texts: Rows = [("Szerzői jog", c) for c in info.copyright]
    texts += [("Szöveg", t) for t in info.texts[:20]]
    texts += [("Jelölő", m) for m in info.markers[:20]]
    if texts:
        sections.append(Section("Szövegek a fájlban", texts))
    if info.rmi_info or info.rmi_dls:
        rows = [(midi.RMI_INFO_LABELS.get(k, k), v.replace("\r\n", " · ").replace("\n", " · "))
                for k, v in info.rmi_info.items()]
        if info.rmi_dls:
            rows.append(("Beágyazott hangkészlet", "igen (DLS) – a lejátszás a választott hangkészlettel szól"))
        sections.append(Section("RMI-adatok (RIFF INFO)", rows))
    font = midi.resolve_soundfont(soundfont)
    sections.append(Section("Lejátszás", [
        ("Hangkészlet", f"{midi.soundfont_label(font)} ({font})" if font else "nincs telepítve"),
        ("Hogyan", f"a FluidSynth élőben szólaltatja meg ({_num(midi.SAMPLE_RATE / 1000, 0)} kHz, sztereó), "
                   "azt játssza a Vinyl"),
    ]))
    return sections


def describe(path: str, soundfont: str = "") -> list[Section]:
    """A fájl összes kiolvasható adata szakaszokra bontva. Blokkol (ffprobe): háttérszálból hívandó."""
    if midi.is_midi(path):
        return _midi_sections(path, soundfont)
    probe = _ffprobe(path)
    fmt = probe.get("format") or {}
    streams = probe.get("streams") or []
    audio = [s for s in streams if s.get("codec_type") == "audio"]
    covers = [s for s in streams if (s.get("disposition") or {}).get("attached_pic")]
    duration = float(fmt.get("duration") or 0)
    fmt_name = fmt.get("format_long_name") or fmt.get("format_name") or Path(path).suffix.lstrip(".").upper()
    sections = [_file_section(path, fmt_name, duration, fmt.get("bit_rate"))]
    if not probe:
        sections[0].rows.append(("Megjegyzés", "az ffprobe nem érhető el vagy nem olvasta a fájlt"))
    for i, st in enumerate(audio, 1):
        sections.append(_stream_section(i, len(audio), st, fmt.get("bit_rate")))
    details, tag_rows, pictures = _mutagen_details(path)
    if details:
        sections.append(Section("Kódolás részletei", details))
    chapters = probe.get("chapters") or []
    if chapters:
        sections.append(Section("Fejezetek", [(fmt_duration(float(c.get("start_time", 0))),
                                               (c.get("tags") or {}).get("title") or f"{i}. fejezet")
                                              for i, c in enumerate(chapters[:50], 1)]))
    container_tags = [(tag_label(k), str(v)) for k, v in (fmt.get("tags") or {}).items()]
    if not tag_rows and container_tags:
        tag_rows = sorted(container_tags, key=lambda r: r[0].casefold())
    if tag_rows:
        sections.append(Section("Címkék", tag_rows))
    if covers or pictures:
        rows = [(f"{i}. kép", f"{c.get('codec_name', '').upper()} {c.get('width', '?')}×{c.get('height', '?')}")
                for i, c in enumerate(covers, 1)]
        sections.append(Section("Beágyazott borító", rows or [("Képek", str(pictures))]))
    return sections


def as_text(path: str, sections: list[Section]) -> str:
    """A leírás egyszerű szövegként (a „Másolás” gombhoz)."""
    lines = [os.path.basename(path), ""]
    for sec in sections:
        lines.append(sec.title)
        width = max((len(k) for k, _v in sec.rows), default=0)
        lines += [f"  {k.ljust(width)}  {v}" for k, v in sec.rows]
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"

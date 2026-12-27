"""Ki használ most MIDI-t, és fut-e a háttérben MIDI-szolgáltatás (FluidSynth)? Indítani is tudja.

A Vinyl maga szólaltatja meg a MIDI-fájlokat (library/midi_synth.py), ehhez nem kell futó szolgáltatás.
Háttérben futó FluidSynth másnak kell (pl. a Retro-Game-Launcher régi játékainak); futás közben
foglalhatja a hangkimenetet.

Honnan tudjuk:
- a futó példányok: /proc/<pid>/cmdline
- ki küld nekik MIDI-t: az ALSA-szekvenszer kapcsolatai (/proc/asound/seq/clients)
- van-e hangkimenetük: pactl (PipeWire / PulseAudio)
"""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from library import midi, midi_synth

SERVICE = "fluidsynth.service"
LAUNCHER = "Retro-Game-Launcher"
PROC = Path("/proc")
SEQ_CLIENTS = PROC / "asound" / "seq" / "clients"
_CLIENT = re.compile(r'^Client\s+(\d+) : "(.*)" \[')
# az ALSA MIDI saját és a hangrendszer kliensei: nem programok, amelyek MIDI-t használnak
_SYSTEM_CLIENT = re.compile(r"^(System|Midi Through|PipeWire-|Client-\d+$|aconnect$)")
_FLUID_PID = re.compile(r"FLUID Synth \((\d+)\)")


@dataclass
class Synth:
    """Egy futó FluidSynth."""
    pid: int
    origin: str                          # ki indította
    users: list[str] = field(default_factory=list)  # a hozzá kapcsolódó programok (ALSA MIDI)
    audio: bool | None = None            # szól-e a PipeWire/PulseAudio-n; None: nem ellenőrizhető


@dataclass
class Status:
    installed: bool = False              # a Vinyl eléri a FluidSynth-et (libfluidsynth)
    soundfont: bool = False              # van legalább egy hangszerkészlet
    synths: list[Synth] = field(default_factory=list)
    masked: bool = False                 # a rendszer szolgáltatása le van tiltva
    playing: str = ""                    # a MIDI-fájl, amit a Vinyl most játszik
    others: list[str] = field(default_factory=list)  # MIDI-t használó, de a szolgáltatáshoz nem kötött programok
    game: bool = False                   # a Retro-Game-Launcherből indított játék még fut


def _run(*cmd: str) -> str:
    if not shutil.which(cmd[0]):
        return ""
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=5, check=False).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def _parse_clients(text: str) -> tuple[dict[int, str], dict[int, list[int]]]:
    """Az ALSA-szekvenszer kliensei: (szám → név, szám → kiktől kap MIDI-t)."""
    names: dict[int, str] = {}
    sources: dict[int, list[int]] = {}
    current = -1
    for line in text.splitlines():
        m = _CLIENT.match(line)
        if m:
            current = int(m[1])
            names[current] = m[2]
        elif line.strip().startswith("Connected From:"):
            sources.setdefault(current, []).extend(int(i) for i in re.findall(r"(\d+):\d+", line))
    return names, sources


def _program(name: str) -> str:
    return f"Wine-os program, pl. játék ({name})" if name.upper().startswith("WINE") else name


def parse_connections(text: str) -> tuple[dict[int, list[str]], list[str]]:
    """(FluidSynth-példány pid → a hozzá kapcsolódó programok, a máshová kapcsolódó MIDI-programok)."""
    names, sources = _parse_clients(text)
    result, linked = {}, set()
    for client, name in names.items():
        m = _FLUID_PID.search(name)
        if m:  # a 0. a rendszer (időzítő, bejelentések), nem felhasználó
            ids = [i for i in sources.get(client, []) if i != 0]
            linked.update(ids)
            result[int(m[1])] = list(dict.fromkeys(_program(names.get(i, f"{i}. ALSA-kliens")) for i in ids))
    others = [_program(name) for client, name in names.items()
              if client not in linked and not _FLUID_PID.search(name) and not _SYSTEM_CLIENT.match(name)]
    return result, list(dict.fromkeys(others))


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _origin(pid: int) -> str:
    """Ki indította: a rendszer szolgáltatása, a Retro-Game-Launcher, vagy a szülőfolyamat neve."""
    if SERVICE in _read(PROC / str(pid) / "cgroup"):
        return "a rendszer szolgáltatása"
    try:  # a launcher és a Vinyl a saját naplófájljába irányítja a kimenetét
        log = os.readlink(PROC / str(pid) / "fd" / "1").lower()
        if "retro" in log:
            return LAUNCHER
        if "/vinyl" in log:
            return "Vinyl"
    except OSError:
        pass
    m = re.search(r"^PPid:\s+(\d+)", _read(PROC / str(pid) / "status"), re.M)
    parent = _read(PROC / m[1] / "comm").strip() if m else ""
    return parent if parent and parent != "systemd" else "ismeretlen program (már kilépett)"


def _running() -> list[int]:
    """A háttérben futó FluidSynth-ek; a fájlba alakítók (-F) nem szolgáltatások."""
    pids = []
    for proc in PROC.glob("[0-9]*"):
        args = _read(proc / "cmdline").split("\0")
        if os.path.basename(args[0]) == "fluidsynth" and "-F" not in args:
            pids.append(int(proc.name))
    return sorted(pids)


def _game_running() -> bool:
    """A launcher minden MIDI-s játék mellé figyelőt indít (midi_reset.py), ami a játék végéig fut."""
    return any("midi_reset.py" in (args := _read(p)) and "--wait-pid" in args for p in PROC.glob("[0-9]*/cmdline"))


def _audio_pids() -> set[int] | None:
    """A hangkimenettel rendelkező folyamatok; None, ha nem kérdezhető le."""
    out = _run("pactl", "-f", "json", "list", "sink-inputs")
    if not out.strip():
        return None
    try:
        streams = json.loads(out)
        return {int((s.get("properties") or {}).get("application.process.id") or 0) for s in streams}
    except (ValueError, TypeError, AttributeError):
        return None


def collect() -> Status:
    """A pillanatnyi állapot. Külső parancsokat is hív, ezért háttérszálból való."""
    status = Status(installed=midi_synth.available(),
                    soundfont=midi.resolve_soundfont("") is not None)
    status.playing = os.path.basename(midi_synth.playing())
    users, status.others = parse_connections(_read(SEQ_CLIENTS))
    pids = _running()
    if pids:
        audio, status.game = _audio_pids(), _game_running()
        status.synths = [Synth(pid, _origin(pid), users.get(pid, []),
                               None if audio is None else pid in audio) for pid in pids]
    else:
        status.masked = _masked()
    return status


def _masked() -> bool:
    return _run("systemctl", "--user", "is-enabled", SERVICE).strip().startswith("masked")


def describe(status: Status) -> list[tuple[str, str]]:
    """Az állapot soronként: (szint, szöveg); a szint: ok | off | warn."""
    lines = []
    ready = status.installed and status.soundfont
    if not status.installed:
        lines.append(("warn", "A Vinyl nem tud MIDI-t játszani: hiányzik a FluidSynth. "
                              "Telepítés: sudo apt install fluidsynth fluid-soundfont-gm"))
    elif not status.soundfont:
        lines.append(("warn", "A Vinyl nem tud MIDI-t játszani: nincs hangszerkészlet. "
                              "Telepítés: sudo apt install fluid-soundfont-gm"))
    if not status.synths:
        lines.append(("off", "A MIDI-szolgáltatás nem fut" + (" (le van tiltva)." if status.masked else ".")
                      + (" Ettől a Vinyl még tud lejátszani MIDI-fájlt." if ready else "")))
    for s in status.synths:
        lines.append(("ok", f"A MIDI-szolgáltatás fut. Indította: {s.origin} (folyamat: {s.pid})."))
        if s.users:
            lines.append(("ok", "A szolgáltatást használja: " + ", ".join(s.users) + "."))
        elif s.origin == LAUNCHER and status.game:
            lines.append(("ok", "A Retro-Game-Launcherből indított játékhoz fut; a játék most nem küld MIDI-t."))
        elif s.origin == LAUNCHER:
            lines.append(("warn", "A Retro-Game-Launchernél futva maradt: már nem fut hozzá játék, és semmi sem "
                                  "használja. Foglalhatja a hangkimenetet."))
        else:
            lines.append(("off", "A szolgáltatást most semmi sem használja."))
        if s.audio is False:
            lines.append(("warn", "Nem a Linux hangrendszerén (PipeWire) szól: vagy nincs hangkimenete, "
                                  "vagy közvetlenül foglalja a hangeszközt."))
    if status.playing:
        lines.append(("ok", f"A Vinyl most MIDI-t játszik: {status.playing} (a saját, beépített "
                            "FluidSynth-ével, nem a szolgáltatással)."))
    if status.others:
        lines.append(("warn", "MIDI-t használna, de nem kapcsolódik a szolgáltatáshoz: "
                              + ", ".join(status.others) + "."))
    if not (status.playing or status.others or any(s.users for s in status.synths) or status.game):
        lines.append(("off", "Most egyetlen program sem használ MIDI-t."))
    return lines


# ---------- indítás, újraindítás ----------
# ugyanazok a tesztelt értékek, mint a Retro-Game-Launcherben (512-es puffernél szaggatott)
AUDIO_ARGS = ("-a", "pulseaudio", "-z", "1024", "-c", "4")
_child: subprocess.Popen | None = None


def _terminate(pids: list[int]) -> None:
    """A FluidSynth a sima leállító jelzésre gyakran nem reagál, ezért kell a kényszerítés."""
    for sig in (signal.SIGTERM, signal.SIGKILL):
        for pid in set(pids) & set(_running()):
            try:
                os.kill(pid, sig)
            except OSError:
                pass  # közben kilépett, vagy másik felhasználóé
        for _ in range(15):
            if not set(pids) & set(_running()):
                return
            time.sleep(0.1)
    raise midi.MidiError("A futó FluidSynth nem állítható le.")


def _start_own(soundfont: str, gain: float) -> None:
    """Saját háttérpéldány, ha a rendszer szolgáltatása le van tiltva. A Vinyl bezárása után is fut."""
    global _child
    from app_paths import LOG_DIR
    binary, font = shutil.which("fluidsynth"), midi.resolve_soundfont(soundfont)
    if not binary or font is None:
        raise midi.MidiError("Hiányzik a FluidSynth vagy a hangszerkészlet. "
                             "Telepítés: sudo apt install fluidsynth fluid-soundfont-gm")
    log = LOG_DIR / "fluidsynth.log"
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        with open(log, "w", encoding="utf-8") as out:
            _child = subprocess.Popen(
                [binary, *AUDIO_ARGS, "-m", "alsa_seq", "-r", str(midi.SAMPLE_RATE), "-R", "0", "-C", "0",
                 "-g", f"{gain:.1f}", "-s", "-i", *map(str, midi.soundfont_files(font))],
                stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, start_new_session=True)
    except OSError as exc:
        raise midi.MidiError(f"A FluidSynth nem indult el: {exc}") from exc
    for _ in range(50):  # kész, ha megjelent az ALSA MIDI-portja (nagy készletnél 1–2 mp)
        if _child.poll() is not None:
            break
        if _child.pid in parse_connections(_read(SEQ_CLIENTS))[0]:
            return
        time.sleep(0.1)
    if _child.poll() is not None:
        raise midi.MidiError(f"A FluidSynth elindult, de rögtön kilépett. Részletek: {log}")


def restart(soundfont: str = "", gain: float = midi.DEFAULT_GAIN) -> None:
    """Elindítja a szolgáltatást; ha már fut, újraindítja. A letiltást nem oldja fel: olyankor saját
    példányt indít. Blokkol, ezért háttérszálból való. Hiba esetén MidiError."""
    masked = _masked()
    unit = not masked and bool(_run("systemctl", "--user", "cat", SERVICE).strip())
    if unit:
        _run("systemctl", "--user", "stop", SERVICE)  # hogy a systemd ne hibának lássa a leállást
    _terminate(_running())
    if not unit:
        _start_own(soundfont, gain)
        return
    try:
        res = subprocess.run(["systemctl", "--user", "restart", SERVICE], capture_output=True, text=True,
                             timeout=30, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        raise midi.MidiError(f"A MIDI-szolgáltatás nem indult el: {exc}") from exc
    if res.returncode != 0:
        raise midi.MidiError(f"A MIDI-szolgáltatás nem indult el: {res.stderr.strip()}")

"""HDMI-hangeszközök: a csatlakoztatott készülék neve és az általa fogadott hangformátumok.

A Linux a HDMI-n kapott ELD-adatokat (a készülék „névjegyét”) a /proc/asound/card*/eld#*
fájlokban teszi közzé. Ebből tudjuk, hogy például a soundbar fogad-e AC3-at vagy DTS-t.
"""

import json
import re
import shutil
import subprocess
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QTimer, Signal

# ELD kódolásnév → mpv passthrough-kodeknév (a hosszabb név előbb: az „E-AC-3”-ban az „AC-3” is benne van)
_ELD_CODECS = {"E-AC-3": "eac3", "AC-3": "ac3", "MLP": "truehd", "DTS-HD": "dts-hd", "DTS": "dts"}


def hdmi_sinks() -> list[dict]:
    """A csatlakoztatott HDMI-készülékek: {'name': 'Citation MB', 'codecs': {'ac3', …},
    'pcm_channels': 8}. A név azonos azzal, ami az mpv ALSA-eszközlistájában is szerepel."""
    sinks = []
    for eld in sorted(Path("/proc/asound").glob("card*/eld#*")):
        try:
            text = eld.read_text(errors="replace")
        except OSError:
            continue
        fields = dict(re.findall(r"^(\S+)\s+(.*)$", text, re.MULTILINE))
        if fields.get("monitor_present") != "1" or fields.get("eld_valid") != "1":
            continue
        name = fields.get("monitor_name", "").strip()
        if not name:
            continue
        codecs, pcm = set(), 2
        for key, value in fields.items():
            m = re.match(r"sad(\d+)_coding_type$", key)
            if not m:
                continue
            channels = int(fields.get(f"sad{m.group(1)}_channels", "2") or 2)
            if "LPCM" in value:
                pcm = max(pcm, channels)
                continue
            for eld_name, codec in _ELD_CODECS.items():
                if eld_name in value:
                    codecs.add(codec)
                    break
        sinks.append({"name": name, "codecs": codecs, "pcm_channels": pcm})
    return sinks


def alsa_device_for(name: str, devices: list[dict]) -> str | None:
    """Az mpv ALSA-eszköze (pl. 'alsa/hdmi:CARD=Generic,DEV=2') a HDMI-készülék neve alapján.

    Név szerint keresünk, mert a DEV-sorszám újradugáskor / portcserénél elcsúszhat."""
    for dev in devices:
        if dev.get("name", "").startswith("alsa/hdmi:") and \
                f", {name}/" in (dev.get("description") or ""):
            return dev["name"]
    return None


def hw_paths(device: str, devices: list[dict]) -> set[str]:
    """Az mpv ALSA-eszközéhez (pl. alsa/hdmi:CARD=Generic,DEV=2) tartozó hardvereszközök („hw:Generic,8”).

    Az mpv HDMI-sorszáma nem azonos az ALSA hw-sorszámmal, ezért a leírás alapján (a
    csatlakoztatott készülék neve) keressük meg a megfelelő plughw-eszközt."""
    m = re.match(r"alsa/\w+:CARD=([^,]+),DEV=(\d+)", device or "")
    if not m:
        return set()
    card, hw = m.group(1), {int(m.group(2))}
    desc = next((d.get("description") or "" for d in devices if d.get("name") == device), "")
    if device.startswith("alsa/hdmi:") and desc:
        prefix = desc.split("/")[0] + "/"
        found = {int(n.group(1)) for d in devices
                 if (n := re.match(rf"alsa/plughw:CARD={re.escape(card)},DEV=(\d+)$", d.get("name", "")))
                 and (d.get("description") or "").startswith(prefix)}
        hw = found or hw
    return {f"hw:{card},{n}" for n in hw}


def pipewire_hdmi_name(devices: list[dict], node: str = "") -> str | None:
    """Melyik HDMI-készülékre szól a PipeWire (vagy PulseAudio): az ELD szerinti név, különben None.

    devices: az mpv eszközlistája. node: a kimenet neve; üresen az alapértelmezett. A kimenet felirata átnevezhető, ezért nem azt
    nézzük, hanem az ALSA-eszközét („hw:Generic,8”): az mpv listájában ennek a leírásában
    („HD-Audio Generic, Citation MB/…”) a készülék saját neve áll."""
    pactl = shutil.which("pactl")
    if not pactl:
        return None

    def run(*args: str) -> str:
        return subprocess.run([pactl, *args], capture_output=True, text=True, errors="replace",
                              timeout=2, check=False).stdout
    try:
        node = node or run("get-default-sink").strip()
        sinks = json.loads(run("--format=json", "list", "sinks"))
        path = next((s["properties"].get("api.alsa.path", "") for s in sinks if s["name"] == node), "")
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        return None
    m = re.fullmatch(r"hw:([^,/]+),(\d+)", path)
    if not m:
        return None
    hw = f"alsa/plughw:CARD={m[1]},DEV={m[2]}"
    desc = next((d.get("description") or "" for d in devices if d.get("name") == hw), "")
    return next((s["name"] for s in hdmi_sinks() if f", {s['name']}/" in desc), None)


class SinkWatcher(QObject):
    """Jelez, ha a rendszerben másik hangkimenet lett az alapértelmezett, vagy HDMI-t dugtak be / ki."""

    changed = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._proc: QProcess | None = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(400)
        self._timer.timeout.connect(self.changed)

    def set_active(self, on: bool) -> None:
        if on and self._proc is None and shutil.which("pactl"):
            env = QProcessEnvironment.systemEnvironment()
            env.insert("LC_ALL", "C")  # az események szövege ne legyen lefordítva
            self._proc = QProcess(self)
            self._proc.setProcessEnvironment(env)
            self._proc.readyReadStandardOutput.connect(self._read)
            self._proc.start("pactl", ["subscribe"])
        elif not on and self._proc is not None:
            proc, self._proc = self._proc, None
            self._timer.stop()
            proc.readyReadStandardOutput.disconnect(self._read)
            proc.kill()
            proc.waitForFinished(500)
            proc.deleteLater()

    def _read(self) -> None:
        if self._proc and re.search(rb"on (server|card)\b", bytes(self._proc.readAllStandardOutput())):
            self._timer.start()

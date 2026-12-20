"""HDMI-hangeszközök: a csatlakoztatott készülék neve és az általa fogadott hangformátumok.

A Linux a HDMI-n kapott ELD-adatokat (a készülék „névjegyét”) a /proc/asound/card*/eld#*
fájlokban teszi közzé. Ebből tudjuk, hogy például a soundbar fogad-e AC3-at vagy DTS-t.
"""

import re
from pathlib import Path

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

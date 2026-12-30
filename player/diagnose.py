"""„Miért nem szól?”: a hang teljes útjának összeszedése és kiértékelése.

`system_snapshot()` a rendszert kérdezi le (PipeWire-kimenetek és -programok, a HDMI-eszközöket
fogó folyamatok); lassabb, ezért háttérszálból hívandó. `analyze()` tiszta függvény: a lejátszó, a
soundbar és a rendszer adataiból mondja meg, mi az ok, mi halkít és mennyit.
"""

import json
import math
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from player.hdmi import hdmi_sinks, hw_paths

QUIET_DB = -40.0      # ennél nagyobb összes halkításnál a hang gyakorlatilag nem hallatszik
HUSHED_DB = -30.0     # ennél nagyobbnál már halk: megmutatjuk, mi mennyit halkít
CUT_DB = -6.0         # a „halk” tanácsban ennél nagyobb halkítások szerepelnek
EQ_HEADROOM_DB = 3.0  # az EQ előerősítője ennyivel több a legerősebb sávnál: fölöslegesen halkít
MASKED_DB = 10.0      # ennyivel halkabb Vinylt egy másik, épp szóló program már elnyom
SOUNDBAR_QUIET = 2    # %: a soundbar ennél nem hangosabb = gyanúsan halk
MINUS_INF = float("-inf")

_INTERPRETERS = re.compile(r"^(python[\d.]*|node|java|perl|ruby|bash|sh|electron[\d.]*)$")
_GENERIC_SCRIPTS = {"main", "__main__", "app", "index", "run", "start", "cli"}
_SOUND_SERVERS = {"pipewire", "pipewire-pulse", "wireplumber", "pulseaudio"}


# ---------- folyamatok valódi neve ----------
def process_name(pid: int) -> str:
    """A program felismerhető neve. Értelmezőnél (python, node …) a futtatott programé, és ha annak
    a fájlja semmitmondó (main.py), a mappájáé: /usr/share/pystudio-mini/main.py → pystudio-mini."""
    if pid == os.getpid():
        return "Vinyl"
    proc = Path(f"/proc/{pid}")
    try:
        args = [a for a in (proc / "cmdline").read_bytes().decode(errors="replace").split("\0") if a]
        exe = Path(os.readlink(proc / "exe").removesuffix(" (deleted)")).name
    except OSError:  # megszűnt, vagy másik felhasználóé
        return ""
    if _INTERPRETERS.match(exe):
        script = next((a for a in args[1:] if not a.startswith("-")), "")
        if script:
            path = Path(script)
            if path.stem in _GENERIC_SCRIPTS:
                try:
                    path = Path(os.readlink(proc / "cwd")) / path
                except OSError:
                    pass
                return path.parent.name or path.stem
            return path.stem
    return exe


def _display_name(props: dict) -> str:
    """Egy PipeWire-kliens neve. A bejelentett név lehet félrevezető (az Electron-programok
    „Chromium”-nak, a Vinyl „mpv”-nek mondja magát), ezért a folyamat valódi neve az első."""
    # a pactl JSON-kimenete az ékezetes szövegek helyére „(null)”-t ír
    claimed = next((str(props[k]).strip() for k in ("application.name", "node.name")
                    if props.get(k) not in (None, "", "(null)")), "")
    try:
        real = process_name(int(props.get("application.process.id") or 0))
    except (TypeError, ValueError):
        real = ""
    real = str(props.get("pipewire.access.portal.app_id") or "") or real
    if not real or real == "Vinyl":
        return real or claimed or "ismeretlen program"
    if not claimed or claimed.lower() in real.lower() or real.lower() in claimed.lower():
        return claimed or real
    return f"{real} (a hangrendszerben „{claimed}”)"


# ---------- a rendszer állapota ----------
def _pactl(*args: str) -> str:
    return subprocess.run(["pactl", *args], capture_output=True, text=True, errors="replace",
                          timeout=2, check=False).stdout


def _volume(entry: dict) -> tuple[int, float]:
    """(százalék, dB) – a hangrendszer köbös hangerőskálája szerint."""
    values = [c.get("value", 65536) for c in (entry.get("volume") or {}).values()]
    level = max(values) / 65536 if values else 1.0
    return round(level * 100), percent_db(level * 100)


def _links() -> dict[int, set[int]]:
    """A PipeWire kapcsolatai: csomópont → ahová a hangja megy. Üres, ha nem kérdezhető le."""
    try:
        text = subprocess.run(["pw-dump"], capture_output=True, text=True, errors="replace",
                              timeout=2, check=False).stdout
        out: dict[int, set[int]] = {}
        for obj in json.loads(text):
            if str(obj.get("type", "")).endswith(":Link") and obj.get("info"):
                out.setdefault(obj["info"]["output-node-id"], set()).add(obj["info"]["input-node-id"])
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        return {}
    return out


def _reachable(links: dict[int, set[int]], node: int) -> set[int]:
    """Minden csomópont, ahová a hang eljut (pl. program → Easy Effects → szűrők → HDMI)."""
    seen: set[int] = set()
    todo = [node]
    while todo:
        new = links.get(todo.pop(), set()) - seen
        seen |= new
        todo += new
    return seen


def _held_pcms(asound: Path) -> list[dict]:
    """A HDMI-kimenetek és a megnyitójuk: [{hw, pid, app}]; szabad eszköznél pid = 0."""
    out = []
    for info in sorted(asound.glob("card*/pcm*p/info")):
        try:
            text = info.read_text(errors="replace")
            if not re.search(r"^id: .*HDMI", text, re.MULTILINE):
                continue
            card = (info.parents[1] / "id").read_text().strip()
            status = (info.parent / "sub0" / "status").read_text(errors="replace")
        except OSError:
            continue
        dev = re.search(r"^device: (\d+)", text, re.MULTILINE)
        owner = re.search(r"^owner_pid\s*:\s*(\d+)", status, re.MULTILINE)
        pid = _process_of_thread(int(owner[1])) if owner else 0
        out.append({"hw": f"hw:{card},{dev[1] if dev else 0}", "pid": pid,
                    "app": (process_name(pid) or "ismeretlen program") if owner else ""})
    return out


def _process_of_thread(tid: int) -> int:
    """Az ALSA a megnyitó szálat írja ki, nekünk a hozzá tartozó folyamat kell."""
    try:
        m = re.search(r"^Tgid:\s*(\d+)", Path(f"/proc/{tid}/status").read_text(), re.MULTILINE)
    except OSError:
        return tid
    return int(m[1]) if m else tid


def system_snapshot(devices: list[dict]) -> dict:
    """devices: az mpv eszközlistája (ebből derül ki, melyik ALSA-eszköz melyik készülék)."""
    snap = {"server": False, "default": "", "sinks": [], "streams": [],
            "hdmi": hdmi_sinks(), "pcms": _held_pcms(Path("/proc/asound"))}
    names = [s["name"] for s in snap["hdmi"]]

    def device_name(hw: str) -> str:
        m = re.fullmatch(r"hw:([^,]+),(\d+)", hw)
        want = f"alsa/plughw:CARD={m[1]},DEV={m[2]}" if m else ""
        desc = next((d.get("description") or "" for d in devices if d.get("name") == want), "")
        return next((n for n in names if f", {n}/" in desc), "")

    for pcm in snap["pcms"]:
        pcm["name"] = device_name(pcm["hw"])
    if not shutil.which("pactl"):
        return snap
    try:
        sinks = json.loads(_pactl("--format=json", "list", "sinks"))
        streams = json.loads(_pactl("--format=json", "list", "sink-inputs"))
        clients = {str(c.get("index")): c.get("properties") or {}
                   for c in json.loads(_pactl("--format=json", "list", "clients"))}
        snap["default"] = _pactl("get-default-sink").strip()
    except (OSError, subprocess.SubprocessError, ValueError):
        return snap
    snap["server"] = True
    # a kimenetek felirata az mpv-től: a pactl JSON-ja az ékezetes neveket „(null)”-ra cseréli
    labels = {d.get("name", "").partition("/")[2]: d.get("description") for d in devices
              if d.get("name", "").startswith(("pipewire/", "pulse/"))}
    links = _links()
    nodes = {_node_id(s): s.get("index") for s in sinks if (s.get("properties") or {}).get("api.alsa.path")}
    fallback = next((s.get("index") for s in sinks if s.get("name") == snap["default"]
                     and s.get("index") in nodes.values()), None)

    def real_outputs(entry: dict, sink: int) -> list[int]:
        """A valódi kimenetek, amelyeken végül megszólal: ha a `sink` csak egy szűrőé (Easy Effects),
        a kapcsolatokat követjük; ha azok nem ismertek, az alapértelmezettet feltételezzük."""
        if sink in nodes.values():
            return [sink]
        found = [i for n, i in nodes.items() if n in _reachable(links, _node_id(entry))]
        return found or ([fallback] if not links and fallback is not None else [])

    for s in sinks:
        hw = (s.get("properties") or {}).get("api.alsa.path", "")
        pct, db = _volume(s)
        snap["sinks"].append({"index": s.get("index"), "name": s.get("name", ""), "hw": hw,
                              "label": device_name(hw) or labels.get(s.get("name")) or s.get("name", ""),
                              "outs": real_outputs(s, s.get("index")),
                              "running": s.get("state") == "RUNNING",
                              "muted": bool(s.get("mute")), "pct": pct, "db": db})
    for s in streams:
        props = {**clients.get(str(s.get("client")), {}), **(s.get("properties") or {})}
        pct, db = _volume(s)
        app = _display_name(props)
        snap["streams"].append({"app": app, "own": str(props.get("application.process.id")) == str(os.getpid()),
                                "sink": s.get("sink"), "outs": real_outputs(s, s.get("sink")), "corked": bool(s.get("corked")),
                                "muted": bool(s.get("mute")), "pct": pct, "db": db})
    return snap


def _node_id(entry: dict) -> int:
    try:
        return int((entry.get("properties") or {}).get("object.id", -1))
    except (TypeError, ValueError):
        return -1


def output_blocker(device: str, devices: list[dict]) -> str:
    """Melyik másik program foglalja a közvetlen (ALSA) kimenetet; üres, ha egyik sem, vagy nem tudni."""
    paths, system = hw_paths(device, devices), system_snapshot(devices)
    for pcm in system["pcms"]:
        if pcm["hw"] not in paths or not pcm["app"] or pcm["pid"] == os.getpid():
            continue
        if pcm["app"] not in _SOUND_SERVERS:
            return pcm["app"]
        sinks = {s["index"] for s in system["sinks"] if s["hw"] == pcm["hw"]}
        apps = [s["app"] for s in system["streams"]
                if sinks & set(s["outs"]) and not s["corked"] and not s["own"]]
        return ", ".join(dict.fromkeys(apps))
    return ""


# ---------- kiértékelés ----------
@dataclass
class Report:
    kind: str = "ok"                # ok · warn · bad
    headline: str = ""
    advice: str = ""
    notes: list[str] = field(default_factory=list)
    gains: list[tuple[str, str, float | None]] = field(default_factory=list)  # (mi, állás, dB)
    total_db: float | None = None   # None: nem értelmezhető
    output: list[tuple[str, str]] = field(default_factory=list)
    holders: list[tuple[str, str]] = field(default_factory=list)


def percent_db(percent: float) -> float:
    return 60 * math.log10(percent / 100) if percent > 0 else MINUS_INF


def format_db(db: float | None) -> str:
    if db is None:
        return ""
    if db == MINUS_INF:
        return "néma"
    return f"{0.0 if abs(db) < 0.05 else db:+.1f} dB".replace(".", ",").replace("-", "−").replace("+0,0", "0")


def _route(player: dict, system: dict) -> tuple[dict | None, list[dict]]:
    """A Vinyl saját hangfolyama, és a kimenetek, amelyeken a hangrendszerben átmegy (Easy Effectsnél
    kettő: előbb a szűrőé, utána a valódi)."""
    sinks = {s["index"]: s for s in system["sinks"]}
    default = next((s for s in system["sinks"] if s["name"] == system["default"]), None)
    stream = next((s for s in system["streams"] if s["own"]), None)
    wanted = (player.get("device") or "").partition("/")[2]
    first = (sinks.get(stream["sink"]) if stream
             else next((s for s in system["sinks"] if s["name"] == wanted), default))
    if not first:
        return stream, []
    outs = (stream or first)["outs"]
    return stream, [first] + [sinks[i] for i in outs if i in sinks and i != first["index"]]


def _what_goes_out(player: dict) -> str:
    fmt = player.get("format") or ""
    if not fmt:
        return "semmi"
    if fmt.startswith("spdif-"):
        codec = {"ac3": "Dolby Digital (AC3)", "eac3": "Dolby Digital Plus (E-AC3)", "dts": "DTS",
                 "dts-hd": "DTS-HD", "truehd": "Dolby TrueHD"}.get(fmt[6:], fmt[6:].upper())
        return codec + (", a fájlból változatlanul" if player["kind"] == "raw" else ", a Vinyl kódolja")
    parts = ["PCM (tömörítetlen)"]
    if player.get("channels"):
        parts.append(f"{player['channels']} csatorna")
    if player.get("rate"):
        parts.append(f"{player['rate'] / 1000:g} kHz".replace(".", ","))
    return " · ".join(parts)


def analyze(player: dict | None, bar: dict, system: dict, devices: list[dict]) -> Report:
    """player: Player.diagnostic_info() + `direct_name`, `fallback`; bar: {connected, level, muted}."""
    r = Report()
    if player is None:
        r.kind, r.headline = "bad", "A lejátszó motor nem indult el."
        r.advice = "Hiányzik a python-mpv vagy a libmpv2 csomag."
        return r
    direct = player["backend"] == "alsa"
    raw = player["kind"] == "raw"
    stream, route = (None, []) if direct else _route(player, system)
    own_hw = hw_paths(player["device"], devices) if direct else {s["hw"] for s in route if s["hw"]}
    problems: list[tuple[str, str, str]] = []  # (súly, mi a baj, teendő), a legfontosabb elöl

    # --- ki fogja a HDMI-kimeneteket ---
    blocker = ""
    for pcm in system["pcms"]:
        ours = pcm["hw"] in own_hw
        if not (pcm["name"] or pcm["app"] or ours):
            continue  # üres csatlakozó
        label = pcm["name"] or pcm["hw"]
        if not pcm["app"]:
            r.holders.append((label, "szabad, most senki sem használja"))
            continue
        text, idle_server = pcm["app"], False
        if pcm["app"] in _SOUND_SERVERS:
            sink = next((s for s in system["sinks"] if s["hw"] == pcm["hw"]), None)
            apps = [s["app"] for s in system["streams"]
                    if sink and sink["index"] in s["outs"] and not s["corked"]]
            who = ", ".join(dict.fromkeys(apps))
            running = sink is None or sink["running"]
            idle_server = not who and not running  # nem akadály: a Vinyl indításkor elengedteti vele
            text = "a Linux hangrendszere, " + (
                f"ezen át: {who}" if who else "és épp használja, de nem látszik, melyik programnak"
                if running else "most nem szól rajta semmi (pár másodperc múlva elengedi)")
        r.holders.append((label, text))
        if direct and ours and pcm["pid"] != os.getpid() and not idle_server:
            blocker = text

    # --- állapot ---
    stopped = player["idle"]
    if stopped and player["retrying"]:
        problems.append(("bad", "A hangkimenet nem nyílik meg, a Vinyl újra próbálkozik.", ""))
    elif stopped and player["error"]:
        problems.append(("bad", player["error"], player["error_file"]))
    elif stopped:
        problems.append(("warn", "Most nem megy lejátszás.", "Indíts el egy számot (▶)."))
    elif player["safety_pause"]:
        problems.append(("warn", "Biztonsági szünet: a hang nyersen menne a soundbarra.",
                         "Állítsd be a hangerőt a távirányítóval, majd folytasd (▶)."))
    elif player["paused"]:
        problems.append(("warn", "A lejátszás szünetel.", "Folytasd a ▶ gombbal."))
    if direct and player["direct_name"] and player["direct_name"] not in [s["name"] for s in system["hdmi"]]:
        problems.append(("bad", f"A(z) {player['direct_name']} nincs csatlakoztatva, vagy ki van kapcsolva.",
                         "Kapcsold be, és ellenőrizd a HDMI-kábelt."))
    if blocker:
        problems.insert(0, ("bad", f"A HDMI-kimenetet más fogja: {blocker}.",
                            "Állítsd le ott a hangot, vagy válts a Vinylben a Linux hangrendszerére."))
    elif not stopped and not player["ao"] and not player["paused"]:
        problems.append(("bad", "Megy a lejátszás, de a hangkimenet nincs megnyitva.",
                         "Válaszd ki újra a kimenetet az állapotsorban."))

    # --- mi halkít és mennyit ---
    total = 0.0

    fixes: dict[str, str] = {}  # halkítás → mit lehet tenni ellene (a „halk” tanácshoz)

    def gain(label: str, state: str, db: float | None, muted: bool = False, fix: str = "",
             quiet_fix: str = "") -> None:
        nonlocal total
        db = MINUS_INF if muted else db
        fixes[label] = quiet_fix or fix
        r.gains.append((label, "némítva" if muted else state, db))
        total += db or 0.0
        if db == MINUS_INF:
            problems.append(("bad", f"{label}: {'némítva van' if muted else 'nullán áll'}.", fix))

    if raw:
        r.notes.append("A hang változatlanul megy ki, ezért a Vinyl csúszkája, az EQ és a kiegyenlítés "
                       "most nem hat rá: csak a soundbar hangereje számít.")
    else:
        if player["external"]:
            if player["trim"] < 1 or player["trim_muted"]:
                gain("Vinyl csúszka (a soundbar hangerejéhez képest)", f"{player['trim'] * 100:.0f}%",
                     percent_db(player["trim"] * 100), player["trim_muted"], "Told feljebb a csúszkát.")
        else:
            gain("Vinyl csúszka", f"{player['volume']}%", percent_db(player["volume"]), player["muted"],
                 "Kattints a hangszóró ikonra." if player["muted"] else "Told feljebb a csúszkát.")
            if player["cap"] < 100:
                gain("Hangerőkorlát (Beállítások)", f"{player['cap']}%", percent_db(player["cap"]),
                     quiet_fix="Emeld: Beállítások → Lejátszás → Hangerőkorlát.")
        if player["system_db"] is not None:
            gain("A soundbar hangereje a Linuxban", f"{player['system_pct']}%", player["system_db"],
                 fix="Hangosítsd fel vagy oldd fel a némítást a rendszer hangerő-beállításában.",
                 quiet_fix="Hangosítsd fel a rendszer hangerő-beállításában, vagy kapcsold ki: "
                           "Beállítások → Audió → Rendszerhangerő követése (a program ezt is "
                           "ráteszi a csúszkára).")
        if player["norm"] in ("track", "album"):
            gain("ReplayGain", "szám szerint" if player["norm"] == "track" else "album szerint", player["rg_db"])
        elif player["norm"] == "auto":
            r.gains.append(("Automatikus kiegyenlítés", "menet közben változik", None))
        if player["eq_db"] is not None:
            eq_max = player.get("eq_max")
            enough = -eq_max if eq_max is not None else None
            gain("Equalizer előerősítő", "bekapcsolva", player["eq_db"],
                 quiet_fix=f"Equalizer: az előerősítőt elég kb. {format_db(enough)}-re állítani."
                 if enough is not None else "Equalizer: csökkentsd az előerősítő halkítását.")
            # a torzítás ellen a legerősebb sávnyi halkítás elég; ami ezen túl van, csak halkít
            if enough is not None and player["eq_db"] < enough - EQ_HEADROOM_DB:
                r.notes.append(f"Az equalizer előerősítője {format_db(player['eq_db'])}, de a legerősebb "
                               f"sáv csak {format_db(eq_max)}: a torzítás ellen kb. {format_db(enough)} "
                               "is elég, a többi csak halkít.")
    fix = "Állítsd be a rendszer hangerő-beállításában."
    if stream:
        gain("A Vinyl hangereje a Linuxban", f"{stream['pct']}%", stream["db"], stream["muted"], fix)
    # amit a közös kimenet halkít, az mindenkit egyformán: a többi programhoz ez előtti szint mérhető
    louder = [s["app"] for s in system["streams"]
              if stream and not s["own"] and not s["corked"] and not s["muted"]
              and set(s["outs"]) & set(stream["outs"]) and s["db"] - total >= MASKED_DB]
    masked_by = ", ".join(dict.fromkeys(louder))
    own_db = total
    for s in route:
        gain(f"{s['label']} hangereje a Linuxban", f"{s['pct']}%", s["db"], s["muted"], fix)
    r.total_db = total if r.gains else None
    if bar["connected"]:
        muted, level = bar["muted"], bar["level"]
        r.gains.append(("A soundbar saját hangereje", "némítva" if muted else f"{level}%",
                        MINUS_INF if muted or not level else None))
        if muted or level <= SOUNDBAR_QUIET:
            problems.append(("bad" if muted or not level else "warn",
                             "A soundbar némítva van." if muted
                             else f"A soundbar hangereje nagyon alacsony ({level}%).",
                             "Állíts rajta a távirányítóval."))
    if masked_by and own_db > MINUS_INF and not player["paused"]:
        problems.append(("warn", f"A Vinyl szól, de közben ez elnyomhatja: {masked_by}.",
                         f"A Vinyl {format_db(own_db)} halkítással megy ki, a másik program szinte teljes "
                         "hangerővel. Állítsd le a másikat, vagy told feljebb a Vinyl csúszkáját."))
    if MINUS_INF < total <= HUSHED_DB:
        # minden számottevő halkítás, a legnagyobbal kezdve: gyakran több is összeadódik
        cuts = sorted((g for g in r.gains if g[2] is not None and MINUS_INF < g[2] <= CUT_DB),
                      key=lambda g: g[2])
        lines = [f"• {label} ({state}): {format_db(db)}" + (f" – {fixes[label]}" if fixes.get(label) else "")
                 for label, state, db in cuts]
        head = "Nagyon halk" if total <= QUIET_DB else "Halk"
        problems.append(("warn", f"{head}: a halkítások összesen {format_db(total)}.",
                         "Ezek adódnak össze:\n" + "\n".join(lines) if lines else ""))

    # --- rossz helyen szól? (pl. „Automatikus” kimenet → laptophangszóró, a soundbar néma) ---
    hdmi_hw = {p["hw"] for p in system["pcms"]}
    if not direct and route and route[-1]["hw"] and route[-1]["hw"] not in hdmi_hw and system["hdmi"]:
        names = ", ".join(h["name"] for h in system["hdmi"])
        problems.append(("warn", f"A hang itt szól: {route[-1]['label']} – nem ezen: {names}.",
                         "Válaszd ki a kimenetet: Beállítások → Audió → Eszköz, vagy állítsd be "
                         "alapértelmezettnek a rendszer hangbeállításában."))

    # --- mi megy ki és hová ---
    r.output.append(("Kimenő hang", _what_goes_out(player)))
    if direct:
        target = player["direct_name"] or next(
            (d.get("description") or "" for d in devices if d.get("name") == player["device"]), "")
        r.output.append(("Hová", f"{target or player['device']}, közvetlenül"))
    else:
        r.output.append(("Hová", " → ".join(s["label"] for s in route) or "az alapértelmezett kimenetre"))
        r.output.append(("Hogyan", "a Linux hangrendszerén át"))
    if player["codec"]:
        r.output.append(("A fájl hangja", re.sub(r"^PCM_\w+", "PCM", player["codec"])))

    if player["fallback"]:
        r.notes.append("A beállított kimenet nem nyílt meg, ezért ideiglenesen a Linux hangrendszere szól.")
    if player["bitstream_off"]:
        r.notes.append("A kimenet nem fogadta a Dolby/DTS bitstreamet, ezért PCM megy ki helyette.")
    if direct and player["multi"] and (player["channels"] or 0) > 2 and not player["format"].startswith("spdif-"):
        problems.append(("warn", "Többcsatornás PCM megy ki, ez USB-C–HDMI átalakítón át néma maradhat.",
                         "Kapcsold ki a többcsatornás PCM-et: Beállítások → Audió."))

    if problems:
        order = {"bad": 0, "warn": 1}
        # a megállított lejátszás a legegyszerűbb magyarázat, de a tényleges hiba fontosabb
        problems.sort(key=lambda p: order[p[0]])
        r.kind, r.headline, r.advice = problems[0]
        r.notes[:0] = [" ".join(x for x in p[1:] if x) for p in problems[1:]]
    else:
        r.headline = "A Vinyl oldalán minden rendben: a hang kimegy, és semmi sem némítja."
        r.advice = ("Ha mégsem hallod, nézd meg, hogy a soundbar be van-e kapcsolva, és a jó bemeneten áll-e. "
                    "Az is lehet, hogy a szám éppen egy csendes résznél tart.")
    return r

"""Claude-os hibakereső: gombnyomásra végignézi a hangrendszert, megnevezi az okot, és jóváhagyás
után kijavítja (ui/troubleshoot_window.py).

Menet:
1. `collect()` összegyűjti a Vinyl tudását: a „Miért nem szól?” elemzését, a hangbeállításokat,
   a napló végét és néhány rendszerparancs kimenetét. Ez a szöveg megy a Claude-nak (a felhasználó
   megnézheti).
2. `diagnose()`: `claude -p` a gépen lévő Claude Code-dal (az előfizetés keretéből). Magától CSAK
   olvasó parancsokat futtathat (READ_ONLY_BASH, READ_ONLY_PATHS); minden mást a Claude Code
   „dontAsk” módja megtagad. A válasz JSON (SCHEMA): ok, magyarázat, javítási lépések.
3. A felhasználó jóváhagyja („Javítsam?”), és a Vinyl `run_steps()`-pel PONTOSAN azokat a
   parancsokat futtatja, amelyeket megmutatott; ami rendszergazdai jogot kér, azt pkexec-kel
   (a rendszer jelszókérője). A Vinyl saját beállításait közvetlenül írja át (SETTING_PREFIXES).
4. `verify()`: ugyanabban a Claude-munkamenetben visszaküldi az eredményt; a Claude ellenőrzi,
   és ha még kell, új lépéseket javasol (legfeljebb MAX_ROUNDS kör).

Minden kör a naplómappába kerül (hibakereso/*.json).
"""

import json
import os
import platform
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

import app_log
from app_version import APP_NAME

CLAUDE_TIMEOUT = 600   # mp: egy vizsgálat / ellenőrzés
STEP_TIMEOUT = 180     # mp: egy javítási lépés
MAX_ROUNDS = 3         # javítás → ellenőrzés körök
LOG_TAIL = 150         # a napló utolsó ennyi sora megy el
FACT_TIMEOUT = 5       # mp: egy rendszerparancs az adatgyűjtésben

# a Vinyl beállításai közül ezeket írhatja át a javítás
SETTING_PREFIXES = ("audio/", "volume/", "normalize/", "effects/", "midi/", "viz/")

# amit a Claude a vizsgálat közben magától futtathat (csak olvasnak)
READ_ONLY_BASH = (
    "pactl info", "pactl list *", "pactl get-default-sink", "pactl get-default-source",
    "pactl get-sink-volume *", "pactl get-sink-mute *",
    "wpctl status", "wpctl status *", "wpctl inspect *", "wpctl get-volume *",
    "pw-dump", "pw-cli ls *", "pw-cli info *",
    "aplay -l", "aplay -L", "arecord -l",
    "amixer scontents", "amixer -c * scontents", "amixer sget *", "amixer -c * sget *",
    "amixer -c * contents", "amixer contents",
    "cat /proc/asound/*", "ls /proc/asound*", "ls /dev/snd*", "ls -l /dev/snd*",
    "fuser -v /dev/snd/*", "lsof /dev/snd/*",
    "systemctl --user status *", "systemctl --user is-active *", "systemctl --user is-enabled *",
    "systemctl --user list-units *", "journalctl --user *", "journalctl -b *",
    "dpkg -l *", "dpkg -s *", "apt-cache policy *", "which *", "command -v *",
    "groups", "id", "uname -a", "lspci *", "lsusb", "lsmod", "cat /etc/os-release",
    "ps -e*", "ps aux*", "pgrep *", "pidof *", "mpv --version", "fluidsynth --version",
    "gio mount -l", "ip -br addr", "env", "printenv *", "loginctl *",
)
READ_ONLY_PATHS = (
    "//proc/asound/**", "//etc/pipewire/**", "//usr/share/pipewire/**", "//etc/wireplumber/**",
    "//usr/share/wireplumber/**", "//etc/modprobe.d/**", "//etc/asound.conf", "//etc/pulse/**",
    "//usr/share/alsa/**", "~/.config/pipewire/**", "~/.config/wireplumber/**", "~/.asoundrc",
    "~/.config/pulse/**", "~/.config/vinyl/**", "~/.config/vinyl-dev/**",
    "~/.local/state/vinyl/**", "~/.local/state/vinyl-dev/**", "~/.config/easyeffects/**",
    "//var/log/apt/history.log",
)

# a gyűjtött adatokba tett rendszerparancsok (ha telepítve vannak)
FACT_COMMANDS = (
    ("pactl", "info"), ("pactl", "list", "short", "sinks"), ("pactl", "list", "short", "sink-inputs"),
    ("wpctl", "status"), ("aplay", "-l"),
    ("systemctl", "--user", "is-active", "pipewire", "pipewire-pulse", "wireplumber"),
)

SCHEMA = {
    "type": "object",
    "properties": {
        "status": {"type": "string", "enum": ["ok", "problem", "unknown"],
                   "description": "ok: nincs hiba · problem: megvan az ok · unknown: nem derült ki"},
        "cause": {"type": "string", "description": "Az ok egy-két mondatban, közérthetően, magyarul"},
        "details": {"type": "string", "description": "Részletesebb magyarázat: mit talált, miből"},
        "fix_summary": {"type": "string",
                        "description": "Mit csinálna a javítás, egy-két mondatban (üres, ha nincs mit)"},
        "risk": {"type": "string", "enum": ["alacsony", "közepes", "magas"]},
        "steps": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "Mit csinál ez a lépés, magyarul"},
                    "command": {"type": "string", "description": "Egy bash-parancs (sudo nélkül)"},
                    "root": {"type": "boolean", "description": "Rendszergazdai jog kell-e hozzá"},
                    "undo": {"type": "string", "description": "Hogyan vonható vissza (parancs vagy leírás)"},
                },
                "required": ["title", "command", "root", "undo"],
                "additionalProperties": False,
            },
        },
        "vinyl_settings": {
            "type": "array",
            "description": "A Vinyl beállításainak módosítása (csak audio/, volume/, normalize/, "
                           "effects/, midi/, viz/ kulcsok)",
            "items": {
                "type": "object",
                "properties": {"key": {"type": "string"}, "value": {"type": "string"},
                               "title": {"type": "string"}},
                "required": ["key", "value", "title"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["status", "cause", "details", "fix_summary", "risk", "steps", "vinyl_settings"],
    "additionalProperties": False,
}

SYSTEM_PROMPT = f"""Te a(z) {APP_NAME} zenelejátszó (Linux, PySide6 + mpv) beépített hibakeresője vagy.
A felhasználó egy gombot nyomott meg, mert a hanggal gond van. Nem csevegsz: végignézed a gépet,
megtalálod az okot, és javítási tervet adsz, amelyet a felhasználó egyetlen „Javítsam?” kérdésre
hagy jóvá. Mindig magyarul írj, közérthetően (a felhasználó nem rendszergazda).

Amit kapsz: a Vinyl saját elemzését („Miért nem szól?”), a hangbeállításait, a napló végét és
néhány rendszerparancs kimenetét. A vizsgálathoz magad is futtathatsz olvasó parancsokat (pactl,
wpctl, aplay, amixer olvasás, /proc/asound, systemctl --user status, journalctl…), és olvashatod a
hangrendszer beállítófájljait. Módosító parancsot NE próbálj futtatni: azt a rendszer megtagadja,
és a javítást a Vinyl végzi el a jóváhagyás után.

A Vinylről:
- Kimenet: „auto” (az mpv választ, ma PipeWire), PipeWire/PulseAudio, vagy ALSA közvetlenül egy
  eszközre (pl. a soundbar HDMI-kimenetére). ALSA-módban egyszerre csak egy program szólhat azon az
  eszközön; a Vinyl ilyenkor a hangerőkorlátot is alkalmazza (volume/max).
- Passthrough (nyers AC3/DTS bitstream), AC3-kódolás, többcsatornás PCM, EQ, hangerő-kiegyenlítés
  (normalize/), Fade In/Out (effects/), MIDI (FluidSynth, midi/).
- A beállításai QSettings-kulcsok (pl. audio/backend, audio/device, volume/max). Ha a Vinyl saját
  beállítása a hibás, azt a vinyl_settings mezőben javasold, ne parancsként.

A javítási terv szabályai:
- A legkisebb beavatkozás, amely megoldja a gondot. Ne telepíts, ne törölj és ne írj át fájlt, ha
  egy beállítás vagy egy szolgáltatás újraindítása elég.
- Minden lépés egyetlen, önállóan futtatható bash-parancs, sudo NÉLKÜL; ha rendszergazdai jog kell,
  root=true (a Vinyl pkexec-kel futtatja). Interaktív parancs nem lehet (apt-hoz: -y).
- Felhasználói fájl módosítása előtt készíts mentést (pl. cp x x.vinyl-mentes), és az undo-ban írd
  meg, hogyan áll vissza.
- Ha nincs hiba: status=ok, üres steps. Ha nem derült ki: status=unknown, és a details-ben írd le,
  mit érdemes megnézni.
- A cause legyen rövid és konkrét (pl. „A hang a laptop hangszórójára megy, nem a soundbarra.”).
"""


@dataclass
class Plan:
    status: str = "unknown"
    cause: str = ""
    details: str = ""
    fix_summary: str = ""
    risk: str = "alacsony"
    steps: list[dict] = field(default_factory=list)
    vinyl_settings: list[dict] = field(default_factory=list)
    session_id: str = ""
    rejected_settings: list[dict] = field(default_factory=list)  # nem engedett kulcsok

    @property
    def has_fix(self) -> bool:
        return bool(self.steps or self.vinyl_settings)

    @property
    def needs_root(self) -> bool:
        return any(s.get("root") for s in self.steps)


class TroubleshootError(Exception):
    pass


# ---------- adatgyűjtés ----------
def _run_fact(args: tuple[str, ...]) -> str:
    if not shutil.which(args[0]):
        return "(nincs telepítve)"
    try:
        res = subprocess.run(args, capture_output=True, text=True, timeout=FACT_TIMEOUT,
                             stdin=subprocess.DEVNULL, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        return f"(nem futott le: {exc})"
    out = (res.stdout + res.stderr).strip()
    return out[:6000] or f"(üres, kilépési kód: {res.returncode})"


def _log_tail(lines: int = LOG_TAIL) -> str:
    try:
        with open(app_log.LOG_FILE, encoding="utf-8", errors="replace") as f:
            return "".join(f.readlines()[-lines:]).strip()
    except OSError:
        return "(a napló nem olvasható)"


def report_text(report) -> str:
    """A „Miért nem szól?” elemzése (player/diagnose.Report) szövegként."""
    lines = [f"Ítélet ({report.kind}): {report.headline}"]
    if report.advice:
        lines.append(f"Tanács: {report.advice}")
    lines += [f"Megjegyzés: {n}" for n in report.notes]
    for label, state, db in report.gains:
        lines.append(f"Halkítás – {label}: {state}" + (f" ({db:+.1f} dB)" if db is not None else ""))
    if report.total_db is not None:
        lines.append(f"Összes halkítás: {report.total_db:+.1f} dB")
    lines += [f"Kimenet – {a}: {b}" for a, b in report.output]
    lines += [f"HDMI-t használja – {a}: {b}" for a, b in report.holders]
    return "\n".join(lines)


def settings_text(settings) -> str:
    keys = sorted(k for k in settings.allKeys() if k.startswith(SETTING_PREFIXES))
    return "\n".join(f"{k} = {settings.value(k)}" for k in keys) or "(nincs eltérés az alapértelmezettől)"


def collect(settings, sound_report: str, problem: str = "") -> str:
    """A Claude-nak küldött szöveg. Háttérszálból hívható (a sound_report a főszálon készül)."""
    parts = [
        f"# A felhasználó leírása\n{problem.strip() or '(nem írt semmit: nézd végig a hangot általában)'}",
        f"# Rendszer\n{platform.platform()} · {APP_NAME} ({app_log.APP_ID}) · "
        f"felhasználó: {os.environ.get('USER', '?')}",
        f"# A Vinyl elemzése („Miért nem szól?”)\n{sound_report.strip() or '(nem érhető el)'}",
        f"# A Vinyl hangbeállításai\n{settings_text(settings)}",
    ]
    for args in FACT_COMMANDS:
        parts.append(f"# $ {' '.join(args)}\n{_run_fact(args)}")
    parts.append(f"# A Vinyl naplójának vége ({app_log.LOG_FILE})\n{_log_tail()}")
    return "\n\n".join(parts)


# ---------- a Claude meghívása ----------
def workdir() -> Path:
    """Semleges munkamappa: egy projekt CLAUDE.md-je ne kerüljön a kérdésbe."""
    folder = app_log.LOG_DIR / "hibakereso"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def claude_args(command: str, resume: str = "") -> list[str]:
    args = [command, "-p", "--output-format", "json", "--json-schema", json.dumps(SCHEMA),
            "--tools", "Bash,Read,Grep,Glob", "--permission-mode", "dontAsk",
            # csak a saját (helyi) beállítások: a felhasználó általános engedélylistája ne bővítse
            "--setting-sources", "local", "--strict-mcp-config",
            "--append-system-prompt", SYSTEM_PROMPT, "--effort", "medium",
            "--allowedTools",
            *(f"Bash({c})" for c in READ_ONLY_BASH),
            *(f"Read({p})" for p in READ_ONLY_PATHS),
            *(f"Grep({p})" for p in READ_ONLY_PATHS),
            *(f"Glob({p})" for p in READ_ONLY_PATHS)]
    if resume:
        args += ["--resume", resume]
    return args


def parse_result(raw: str) -> Plan:
    """A `claude -p --output-format json` kimenetéből a terv. TroubleshootError, ha nem értelmes."""
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise TroubleshootError("A Claude Code nem adott értelmezhető választ.") from exc
    if not isinstance(data, dict):
        raise TroubleshootError("A Claude Code nem adott értelmezhető választ.")
    if data.get("is_error") or data.get("subtype") not in (None, "success"):
        detail = str(data.get("result") or data.get("subtype") or "")
        raise TroubleshootError(f"A Claude Code hibát jelzett: {detail[:300]}")
    out = data.get("structured_output")
    if not isinstance(out, dict):
        try:
            out = json.loads(data.get("result") or "")
        except ValueError as exc:
            raise TroubleshootError("A válasz nem a várt formában jött.") from exc
    plan = Plan(session_id=str(data.get("session_id") or ""))
    plan.status = out.get("status") if out.get("status") in ("ok", "problem", "unknown") else "unknown"
    for name in ("cause", "details", "fix_summary"):
        setattr(plan, name, str(out.get(name) or ""))
    plan.risk = out.get("risk") if out.get("risk") in ("alacsony", "közepes", "magas") else "közepes"
    for step in out.get("steps") or []:
        if isinstance(step, dict) and str(step.get("command") or "").strip():
            plan.steps.append({"title": str(step.get("title") or ""),
                               "command": str(step["command"]).strip(),
                               "root": bool(step.get("root")), "undo": str(step.get("undo") or "")})
    for item in out.get("vinyl_settings") or []:
        if not isinstance(item, dict) or not item.get("key"):
            continue
        entry = {"key": str(item["key"]), "value": str(item.get("value", "")),
                 "title": str(item.get("title") or "")}
        (plan.vinyl_settings if entry["key"].startswith(SETTING_PREFIXES)
         else plan.rejected_settings).append(entry)
    return plan


class Cancelled(TroubleshootError):
    pass


class Job:
    """Egy futó Claude-hívás; a főszálról `cancel()`-lel leállítható."""

    def __init__(self) -> None:
        self.proc: subprocess.Popen | None = None
        self.cancelled = False

    def cancel(self) -> None:
        self.cancelled = True
        if self.proc is not None and self.proc.poll() is None:
            self.proc.kill()


def _call(command: str, prompt: str, resume: str = "", job: Job | None = None) -> Plan:
    job = job or Job()
    try:
        job.proc = subprocess.Popen(claude_args(command, resume), stdin=subprocess.PIPE,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                    cwd=workdir())
        out, err = job.proc.communicate(prompt, timeout=CLAUDE_TIMEOUT)
    except subprocess.TimeoutExpired as exc:
        job.proc.kill()
        raise TroubleshootError(f"A Claude {CLAUDE_TIMEOUT // 60} percen belül nem végzett.") from exc
    except OSError as exc:
        raise TroubleshootError(f"A Claude Code nem indult el: {exc}") from exc
    if job.cancelled:
        raise Cancelled("Megszakítva.")
    if not out.strip():
        detail = err.strip().splitlines()[-1:] or [""]
        raise TroubleshootError("A Claude Code nem adott választ. Gyakori ok: nincs bejelentkezve, vagy "
                                f"elfogyott az előfizetés kerete. {detail[0]}".strip())
    return parse_result(out)


def diagnose(command: str, facts: str, job: Job | None = None) -> Plan:
    """Vizsgálat (blokkol, akár percekig; háttérszálból hívd)."""
    return _call(command, "Nézd végig a hangrendszert az alábbi adatok alapján, és add meg az okot "
                          "és a javítási tervet.\n\n" + facts, job=job)


def verify(command: str, session_id: str, results: list[dict], job: Job | None = None) -> Plan:
    """A javítás után: ugyanabban a munkamenetben ellenőrizteti az eredményt."""
    lines = []
    for r in results:
        lines.append(f"- {r['title']}\n  $ {r['command']}\n  kilépési kód: {r['code']}\n"
                     f"  kimenet: {r['output'][-1500:] or '(üres)'}")
    prompt = ("A felhasználó jóváhagyta, és a Vinyl lefuttatta a javítást. Az eredmény:\n\n"
              + "\n".join(lines) + "\n\nEllenőrizd olvasó parancsokkal, hogy megoldódott-e. Ha igen: "
              "status=ok, és a cause-ban írd le röviden, mi lett a megoldás. Ha nem: status=problem, és "
              "adj új (vagy javított) tervet; a már sikeresen lefutott lépéseket ne ismételd.")
    return _call(command, prompt, resume=session_id, job=job)


# ---------- a javítás végrehajtása ----------
def run_steps(steps: list[dict], on_step=None) -> list[dict]:
    """A jóváhagyott lépések sorban; az egymást követő rootos lépések egy pkexec-hívásba kerülnek
    (egy jelszókérés). Az első sikertelen lépésnél megáll. Blokkol (háttérszálból hívd)."""
    results: list[dict] = []
    i = 0
    while i < len(steps):
        group = [steps[i]]
        if steps[i].get("root"):
            while i + len(group) < len(steps) and steps[i + len(group)].get("root"):
                group.append(steps[i + len(group)])
        if on_step:
            on_step(i, group)
        if group[0].get("root"):
            ok = _run_root_group(group, results)
        else:
            ok = _run_user(group[0], results)
        if not ok:
            break
        i += len(group)
    return results


def _run_user(step: dict, results: list[dict]) -> bool:
    code, out = _shell(["bash", "-c", step["command"]])
    results.append({**step, "code": code, "output": out})
    return code == 0


def _run_root_group(group: list[dict], results: list[dict]) -> bool:
    """Egy pkexec, benne a lépések egymás után; lépésenként jelölt kimenettel."""
    if not shutil.which("pkexec"):
        results.append({**group[0], "code": 127, "output": "A pkexec nem található (policykit-1 csomag)."})
        return False
    script = ["set -o pipefail"]
    for n, step in enumerate(group):
        script.append(f"echo '@@VINYL-STEP {n}'")
        script.append(f"( {step['command']} ) 2>&1")
        script.append(f"rc=$?; echo \"@@VINYL-RC {n} $rc\"; [ $rc -eq 0 ] || exit $rc")
    code, out = _shell(["pkexec", "bash", "-c", "\n".join(script)])
    outputs: dict[int, list[str]] = {}
    codes: dict[int, int] = {}
    current = None
    for line in out.splitlines():
        if line.startswith("@@VINYL-STEP "):
            current = int(line.split()[1])
            outputs[current] = []
        elif line.startswith("@@VINYL-RC "):
            _tag, n, rc = line.split()
            codes[int(n)] = int(rc)
        elif current is not None:
            outputs[current].append(line)
    if not outputs:  # a jelszókérést elutasították, vagy a pkexec nem indult
        msg = out.strip() or "A rendszergazdai jogot nem kaptuk meg (elutasított jelszókérés)."
        results.append({**group[0], "code": code or 126, "output": msg})
        return False
    for n, step in enumerate(group):
        if n not in outputs:
            break
        results.append({**step, "code": codes.get(n, code), "output": "\n".join(outputs[n]).strip()})
    return code == 0


def _shell(args: list[str]) -> tuple[int, str]:
    try:
        res = subprocess.run(args, capture_output=True, text=True, timeout=STEP_TIMEOUT,
                             stdin=subprocess.DEVNULL, check=False)
    except subprocess.TimeoutExpired:
        return 124, f"Időtúllépés ({STEP_TIMEOUT} mp)."
    except OSError as exc:
        return 127, str(exc)
    return res.returncode, (res.stdout + res.stderr).strip()


def apply_settings(settings, items: list[dict]) -> list[dict]:
    """A Vinyl saját beállításainak átírása (csak a SETTING_PREFIXES alatt). Eredmény-sorok."""
    results = []
    for item in items:
        key = item["key"]
        if not key.startswith(SETTING_PREFIXES):
            continue
        old = settings.value(key)
        settings.setValue(key, item["value"])
        results.append({"title": item.get("title") or f"Beállítás: {key}",
                        "command": f"{key} = {item['value']} (előtte: {old})", "root": False,
                        "undo": f"{key} = {old}", "code": 0, "output": ""})
    return results


# ---------- napló ----------
def save_log(entry: dict) -> Path:
    path = workdir() / time.strftime("%Y%m%d-%H%M%S.json")
    try:
        path.write_text(json.dumps(entry, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass
    return path


"""Claude-fiók: a gépen lévő Claude Code állapota (a PyStudio Mini mintájára).

A Vinyl nem kezel saját belépést és nem tárol kulcsot: a `claude` parancs a saját
bejelentkezését használja (~/.claude), a Claude-előfizetés keretéből. Itt csak lekérdezzük.

    claude auth status   → JSON: loggedIn, authMethod, subscriptionType, email …
    claude auth login    → böngészőt nyit (ui/claude_setup.py)
    claude auth logout   → csak a Claude Code-ból jelentkezik ki, ezen a gépen

Telepítés: a hivatalos telepítő (INSTALL_COMMAND), sudo nélkül, a ~/.local/bin/claude helyre.
"""

import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

INSTALL_URL = "https://claude.ai/install.sh"
INSTALL_COMMAND = f"curl -fsSL {INSTALL_URL} | bash"

SUBSCRIPTIONS = {"pro": "Pro", "max": "Max", "team": "Team", "enterprise": "Enterprise", "free": "Free"}
AUTH_METHODS = {
    "claude.ai": "Claude-előfizetés",
    "console": "Anthropic Console (API, használat szerinti díj)",
    "api_key": "API-kulcs",
    "apiKey": "API-kulcs",
}


def claude_command() -> str | None:
    """A Claude Code parancs (PATH, vagy a hivatalos telepítő helye: ~/.local/bin/claude)."""
    found = shutil.which("claude")
    if found:
        return found
    local = Path.home() / ".local" / "bin" / "claude"
    return str(local) if local.is_file() else None


@dataclass
class Status:
    command: str | None = None  # a claude parancs útja (None: nincs telepítve)
    version: str = ""
    logged_in: bool = False
    unknown: bool = False       # régi / szokatlan Claude Code: az állapot nem derült ki
    method: str = ""
    subscription: str = ""
    email: str = ""

    @property
    def installed(self) -> bool:
        return self.command is not None

    @property
    def ready(self) -> bool:
        """Használható-e (ismeretlen állapotnál nem tiltunk le semmit)."""
        return self.installed and (self.logged_in or self.unknown)

    def summary(self) -> str:
        if not self.installed:
            return "A Claude Code nincs telepítve ezen a gépen."
        if self.unknown:
            return "A bejelentkezés állapota nem derült ki (régebbi Claude Code?)."
        if not self.logged_in:
            return "A Claude Code telepítve van, de nincs bejelentkezve."
        plan = SUBSCRIPTIONS.get(self.subscription.lower(), self.subscription)
        detail = f"{plan} előfizetés" if plan else AUTH_METHODS.get(self.method, self.method)
        return f"✓ Bejelentkezve – {detail}" + (f" ({self.email})" if self.email else "")


def _run(args: list[str], timeout: float = 8) -> tuple[int, str]:
    try:
        result = subprocess.run(args, capture_output=True, timeout=timeout, check=False,
                                stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return -1, ""
    return result.returncode, result.stdout.decode("utf-8", "replace")


def check() -> Status:
    """Friss lekérdezés (~0,1–0,5 mp; háttérszálból is hívható)."""
    status = Status(command=claude_command())
    if not status.installed:
        return status
    code, out = _run([status.command, "--version"], timeout=5)
    if code == 0:
        status.version = out.strip().split(" ")[0]
    _code, out = _run([status.command, "auth", "status"])
    try:
        data = json.loads(out)
    except ValueError:
        data = None
    if isinstance(data, dict) and "loggedIn" in data:
        status.logged_in = bool(data.get("loggedIn"))
        status.method = str(data.get("authMethod") or "")
        status.subscription = str(data.get("subscriptionType") or data.get("planTier") or "")
        status.email = str(data.get("email") or "")
    else:
        status.unknown = True
    return status


def logout(command: str) -> None:
    _run([command, "auth", "logout"], timeout=15)

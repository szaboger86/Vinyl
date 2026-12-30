"""A NAS (D-Link DNS-320L) zenéinek elérése SMB-n át, GVfs-csatolással.

A megosztást a `gio mount` csatolja fel felhasználói szinten (root, fstab nélkül); a gvfs-fuse
helyi útvonalként mutatja (/run/user/<uid>/gvfs/smb-share:server=…,share=…), így a lejátszó,
a tagolvasó és az ffprobe ugyanúgy olvassa, mint a helyi fájlokat. A program a NAS-on semmit
nem módosít.

A NAS mDNS-neve néha „d-linkshare-2.local”-ra változik (névütközés), ezért az utoljára
működő IP-címet megjegyezzük, és ha a név nem érhető el, azzal próbálkozunk.
"""

import os
import shutil
import socket
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from library.scanner import AUDIO_EXTENSIONS, read_tags

DEFAULT_HOST = "d-linkshare.local"
DEFAULT_SHARE = "Volume_1"
DEFAULT_ROOT = "Multimédia1/Audió"  # ennél feljebb nem lehet lépni
# alfülek: (felirat, almappa a gyökérhez képest; None = a gyökér, a többi fül mappái nélkül)
DEFAULT_TABS = (("Zene", None), ("DTS 6 ch", "DTS 6 ch (MKA)"), ("Mesejátékok", "Mesejátékok"))
# a jól működő beállítás, példaként a beállításoknál (hogy később se egy almappát válasszunk)
EXAMPLE_LOCATION = f"smb://{DEFAULT_HOST}/{DEFAULT_SHARE}/{DEFAULT_ROOT}"
MOUNT_TIMEOUT = 25    # másodperc: ennyi ideig várunk a `gio mount`-ra
FUSE_WAIT = 5         # másodperc: a csatolás után ennyit várunk, hogy a FUSE-útvonal megjelenjen
MAX_FOLDER_FILES = 400  # almappákból összegyűjtött számok felső határa (ha a mappában nincs saját)


def gvfs_dir() -> Path:
    return Path(f"/run/user/{os.getuid()}/gvfs")


def is_nas_path(path: str) -> bool:
    """A GVfs-en át csatolt (hálózati) fájl-e – ezeket a program nem módosítja."""
    return str(path).startswith(str(gvfs_dir()) + "/")


def _share_dir(host: str, share: str) -> Path | None:
    """A csatolt megosztás helyi útvonala, ha már csatolva van (a gvfs a nevet kisbetűsíti)."""
    base = gvfs_dir()
    want = f"smb-share:server={host},share={share}".casefold()
    try:
        for entry in base.iterdir():
            if entry.name.casefold() == want and entry.is_dir():
                return entry
    except OSError:
        pass
    return None


@dataclass
class MountResult:
    path: str = ""   # a gyökérmappa helyi útvonala; üres, ha nem sikerült
    error: str = ""  # felhasználónak szóló hibaüzenet
    ip: str = ""     # a NAS IP-címe (amivel legközelebb próbálkozhatunk)


def _gio_mount(host: str, share: str) -> str:
    """Csatolás; hibaüzenet, vagy "" ha sikerült (vagy már csatolva volt)."""
    try:
        out = subprocess.run(["gio", "mount", "-a", f"smb://{host}/{share}/"],
                             capture_output=True, text=True, timeout=MOUNT_TIMEOUT,
                             stdin=subprocess.DEVNULL, check=False)
    except subprocess.TimeoutExpired:
        return "nem válaszolt időben"
    except OSError as exc:
        return str(exc)
    err = (out.stderr or out.stdout).strip()
    if out.returncode == 0 or "already mounted" in err.casefold() or "már csatolva" in err.casefold():
        return ""
    return err or f"hibakód: {out.returncode}"


def mount(host: str, share: str, root: str, last_ip: str = "") -> MountResult:
    """Felcsatolja a megosztást, és visszaadja a gyökérmappa helyi útvonalát. Blokkol:
    háttérszálból hívandó."""
    if not shutil.which("gio"):
        return MountResult(error="Hiányzik a „gio” parancs (GVfs). Telepítés: sudo apt install gvfs-backends")
    if not gvfs_dir().is_dir():
        return MountResult(error="A gvfs-fuse nem fut, így a NAS fájljai nem érhetők el helyi útvonalon.\n"
                                 "Telepítés: sudo apt install gvfs-fuse, majd ki- és bejelentkezés.")
    errors = []
    candidates = [host] + ([last_ip] if last_ip and last_ip != host else [])
    for name in candidates:
        share_dir = _share_dir(name, share)
        if share_dir is None:
            err = _gio_mount(name, share)
            if err:
                errors.append(f"{name}: {err}")
                continue
            end = time.monotonic() + FUSE_WAIT
            while share_dir is None and time.monotonic() < end:
                time.sleep(0.1)
                share_dir = _share_dir(name, share)
            if share_dir is None:
                errors.append(f"{name}: csatolva, de nem jelent meg helyi útvonalon (gvfs-fuse?)")
                continue
        path = share_dir / root
        if not path.is_dir():
            return MountResult(error=f"A NAS-on nincs ilyen mappa: {share}/{root}")
        try:
            ip = socket.gethostbyname(name)
        except OSError:
            ip = last_ip
        return MountResult(path=str(path), ip=ip)
    return MountResult(error="A NAS nem érhető el.\n" + "\n".join(errors))


def missing_tab_folders(root: str, tabs=DEFAULT_TABS) -> list[str]:
    """Az alfülek mappái közül azok, amelyek nincsenek meg a kiválasztott zenemappában."""
    return [sub for _label, sub in tabs if sub and not os.path.isdir(os.path.join(root, sub))]


def is_audio(name: str) -> bool:
    return not name.startswith(("._", ".")) and Path(name).suffix.lower() in AUDIO_EXTENSIONS


def _sort_key(name: str) -> str:
    return name.casefold()


def list_dir(path: str) -> tuple[list[str], list[str]]:
    """Egy mappa almappái és zenefájljai (teljes útvonallal, név szerint rendezve)."""
    dirs, files = [], []
    try:
        with os.scandir(path) as it:
            for e in it:
                if e.name.startswith("."):
                    continue
                try:
                    if e.is_dir():
                        dirs.append(e.path)
                    elif is_audio(e.name):
                        files.append(e.path)
                except OSError:
                    continue
    except OSError:
        pass
    key = lambda p: _sort_key(os.path.basename(p))  # noqa: E731
    return sorted(dirs, key=key), sorted(files, key=key)


def folder_files(path: str, deep: bool = True) -> tuple[list[str], bool]:
    """A mappa zenefájljai; ha nincs saját és deep, az almappáiké (legfeljebb MAX_FOLDER_FILES).
    A második érték igaz, ha almappákból gyűjtöttük."""
    _dirs, files = list_dir(path)
    if files or not deep:
        return files, False
    found: list[str] = []
    for dirpath, dirnames, names in os.walk(path):
        dirnames[:] = sorted((d for d in dirnames if not d.startswith(".")), key=_sort_key)
        found.extend(os.path.join(dirpath, n) for n in sorted(names, key=_sort_key) if is_audio(n))
        if len(found) >= MAX_FOLDER_FILES:
            return found[:MAX_FOLDER_FILES], True
    return found, True


class MountWorker(QThread):
    """A csatolás háttérszálon (a `gio mount` akár fél percig is eltarthat)."""

    done = Signal(object)  # MountResult

    def __init__(self, host: str, share: str, root: str, last_ip: str) -> None:
        super().__init__()
        self._args = (host, share, root, last_ip)

    def run(self) -> None:
        self.done.emit(mount(*self._args))


class TagWorker(QThread):
    """Egy mappa számainak címkéi háttérszálon, csomagokban (a hálózaton lassabb az olvasás)."""

    batch = Signal(int, object)  # generáció, {útvonal: címkék}
    BATCH = 6

    def __init__(self, generation: int, paths: list[str], root: str) -> None:
        super().__init__()
        self.generation = generation
        self._paths = paths
        self._root = root
        self._stop = False

    def stop(self) -> None:
        self._stop = True

    def run(self) -> None:
        chunk: dict[str, dict] = {}
        for path in self._paths:
            if self._stop:
                return
            chunk[path] = read_tags(Path(path), self._root)
            if len(chunk) >= self.BATCH:
                self.batch.emit(self.generation, chunk)
                chunk = {}
        if chunk and not self._stop:
            self.batch.emit(self.generation, chunk)


class Call(QThread):
    """Tetszőleges blokkoló függvény háttérszálon; az eredményt a done jel hozza."""

    done = Signal(object)

    def __init__(self, fn, *args) -> None:
        super().__init__()
        self._fn, self._args = fn, args

    def run(self) -> None:
        self.done.emit(self._fn(*self._args))


# ---------- felderítés, tallózás ----------
@dataclass
class Device:
    name: str  # pl. „D-LinkShare”
    host: str  # mDNS-név, pl. „d-linkshare.local”
    ip: str


def _run(cmd: list[str], timeout: float) -> str:
    """Parancs kimenete; hiba vagy időtúllépés esetén ""."""
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                              stdin=subprocess.DEVNULL, check=False).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def discover_devices(timeout: float = 6) -> list[Device]:
    """SMB-megosztást hirdető eszközök a helyi hálózaton (avahi / mDNS)."""
    if not shutil.which("avahi-browse"):
        return []
    found: dict[str, Device] = {}
    for line in _run(["avahi-browse", "-rtp", "_smb._tcp"], timeout).splitlines():
        # =;wlp2s0;IPv4;D-LinkShare;Microsoft Windows Network;local;D-LinkShare.local;192.168.1.241;445;
        parts = line.split(";")
        if len(parts) < 9 or parts[0] != "=" or parts[2] != "IPv4":
            continue
        host = parts[6].casefold()
        found.setdefault(host, Device(parts[3].replace("\\032", " "), host, parts[7]))
    return sorted(found.values(), key=lambda d: d.name.casefold())


def list_shares(host: str) -> list[str]:
    """Az eszköz lemezmegosztásai (belépés nélkül); a rejtett ($) és a lomtár-megosztások nélkül."""
    if not shutil.which("smbclient"):
        return []
    shares = []
    for line in _run(["smbclient", "-L", f"//{host}", "-N", "-g"], 20).splitlines():
        kind, _sep, rest = line.partition("|")
        name = rest.split("|")[0]
        if kind == "Disk" and name and not name.endswith("$") and not name.startswith("Recycle Bin"):
            shares.append(name)
    return shares


# ---------- ellenőrzés és javítás ----------
# a NAS eléréséhez szükséges csomagok: (csomag, mire kell)
REQUIRED_PACKAGES = (
    ("gvfs-backends", "SMB-csatolás (gio mount)"),
    ("gvfs-fuse", "a csatolt megosztás helyi útvonalon"),
    ("smbclient", "a megosztások listázása"),
    ("avahi-utils", "az eszközök felderítése"),
)
UFW = "/usr/sbin/ufw"


@dataclass
class Check:
    title: str
    ok: bool
    detail: str = ""
    fix: str = ""  # mivel javítható: "packages", "ufw" vagy "" (kézzel)


def missing_packages() -> list[str]:
    missing = []
    for pkg, _why in REQUIRED_PACKAGES:
        status = _run(["dpkg-query", "-W", "-f=${Status}", pkg], 10)
        if "install ok installed" not in status:
            missing.append(pkg)
    return missing


def ufw_active() -> bool:
    """Be van-e kapcsolva az ufw tűzfal (a beállításfájlja rendszergazda nélkül is olvasható)."""
    try:
        text = Path("/etc/ufw/ufw.conf").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return any(line.strip().replace(" ", "") == "ENABLED=yes" for line in text.splitlines())


def local_subnet() -> str:
    """A helyi hálózat címtartománya (pl. 192.168.1.0/24) a tűzfalszabályhoz; "" ha nem derül ki."""
    for line in _run(["ip", "-4", "route"], 5).splitlines():
        parts = line.split()
        if "proto" in parts and "kernel" in parts and "/" in parts[0]:
            return parts[0]
    return ""


def _port_open(host: str, port: int = 445, timeout: float = 3) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def run_checks(host: str, share: str, root: str, last_ip: str = "") -> list[Check]:
    """Végignézi, hogy a rendszer eléri-e a NAS-t. Blokkol: háttérszálból hívandó."""
    checks = []
    missing = missing_packages()
    checks.append(Check("Szükséges csomagok", not missing,
                        "mind telepítve" if not missing else "hiányzik: " + ", ".join(missing),
                        "packages" if missing else ""))
    fuse = gvfs_dir().is_dir()
    checks.append(Check("Helyi útvonal (gvfs-fuse)", fuse, "fut" if fuse else
                        "nem fut – telepítés után ki- és bejelentkezés kell"))
    devices = discover_devices()
    names = ", ".join(f"{d.name} ({d.ip})" for d in devices) or "egy eszköz sem"
    seen = any(d.host == host.casefold() or d.ip == host for d in devices)
    blocked = ufw_active() and not devices
    checks.append(Check("Felderítés a hálózaton", seen if host else bool(devices),
                        f"látható: {names}" + (" – az ufw tűzfal blokkolhatja" if blocked else ""),
                        "ufw" if blocked else ""))
    if not host:
        checks.append(Check("Beállított eszköz", False, "még nincs kiválasztva: Tallózás…"))
        return checks
    target = host if _port_open(host) else (last_ip if last_ip and _port_open(last_ip) else "")
    checks.append(Check("Elérhetőség (SMB, 445-ös port)", bool(target),
                        f"válaszol: {target}" if target else f"{host} nem válaszol"))
    if not target or not fuse:
        return checks
    result = mount(host, share, root, last_ip)
    checks.append(Check("Csatolás és zenemappa", bool(result.path),
                        f"smb://{host}/{share}/{root}" if result.path else result.error))
    return checks


def fix_script(checks: list[Check]) -> str:
    """A javítható hibák parancsai egy rendszergazdaként (pkexec) futtatható szkriptben."""
    lines = []
    missing = missing_packages() if any(c.fix == "packages" for c in checks) else []
    if missing:
        lines.append("apt-get install -y " + " ".join(missing))
    if any(c.fix == "ufw" for c in checks):
        subnet = local_subnet()
        if subnet:  # csak a helyi hálózatról: felderítés (mDNS) és a Samba válaszai
            lines.append(f"{UFW} allow from {subnet} to any port 5353 proto udp comment 'Vinyl: mDNS'")
            lines.append(f"{UFW} allow from {subnet} to any app Samba comment 'Vinyl: Samba'")
    return "\n".join(lines)


def run_fix(script: str) -> tuple[bool, str]:
    """A javító szkript futtatása rendszergazdaként (a pkexec jelszót kér)."""
    if not shutil.which("pkexec"):
        return False, "Hiányzik a pkexec; a parancsokat kézzel, sudo-val kell lefuttatni."
    try:
        out = subprocess.run(["pkexec", "sh", "-e", "-c", script], capture_output=True, text=True,
                             timeout=900, stdin=subprocess.DEVNULL, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)
    if out.returncode in (126, 127) and not out.stdout:
        return False, "A rendszergazdai jóváhagyás elmaradt."
    return out.returncode == 0, (out.stderr or out.stdout).strip()[-1500:]

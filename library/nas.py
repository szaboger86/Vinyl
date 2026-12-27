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

"""A soundbar saját hangereje Google Caston át: kiolvasás, követés (távirányító) és állítás.

„Közvetlenül a soundbarra” módban a nyers bitstreamre (pl. AC3) a program hangereje nem hat, a többi
hangra viszont igen, ezért a kettő szintje nagyon eltérne. Ha a soundbar a hálózaton is elérhető,
a csúszka magát a soundbart állítja, a program pedig nem halkít külön. Csak a Python alapkönyvtára
kell hozzá: a készüléket mDNS-sel keressük meg, az üzenetek kis protobuf-keretbe csomagolt JSON-ok.
"""

import json
import logging
import re
import select
import socket
import ssl
import struct
import threading
import time
from collections.abc import Callable

from PySide6.QtCore import QObject, QThread, QTimer, Signal

LOG = logging.getLogger("vinyl.soundbar")

SERVICE = "_googlecast._tcp.local"
NS = "urn:x-cast:com.google.cast."
SEND_INTERVAL = 0.1     # mp: csúszkahúzáskor legfeljebb ilyen sűrűn küldünk
PING_INTERVAL = 5.0
SILENCE_LIMIT = 15.0    # ennyi mp némaság után a kapcsolat halottnak számít
RETRY_WAIT = 10.0       # sikertelen keresés / kapcsolódás után ennyit vár
LOST_LIMIT = 30_000     # ms: ennyi kiesés után veszi vissza a program a hangerőt
CONFIRM_LIMIT = 1500    # ms: ennyit várunk, hogy a soundbar visszaigazolja a halkítást
ECHO_TIME = 0.8         # mp: saját állítás után eddig nem írja felül a csúszkát a visszajelzés


# ---------- mDNS: a készülék megkeresése ----------
def _read_name(data: bytes, pos: int) -> tuple[str, int]:
    labels, end, jumps = [], None, 0
    while True:
        n = data[pos]
        if n & 0xC0 == 0xC0:  # mutató egy korábbi névre
            end = pos + 2 if end is None else end
            pos = struct.unpack_from(">H", data, pos)[0] & 0x3FFF
            jumps += 1
            if jumps > 20:
                raise ValueError("hibás DNS-név")
            continue
        pos += 1
        if n == 0:
            return ".".join(labels), pos if end is None else end
        labels.append(data[pos:pos + n].decode("utf-8", "replace"))
        pos += n


def parse_mdns(data: bytes, source_ip: str) -> dict | None:
    """Egy mDNS-válaszból: {'host', 'port', 'fn' (név), 'md' (típus), 'id'}, vagy None."""
    try:
        qd, an, ns, ar = struct.unpack_from(">4H", data, 4)
        pos = 12
        for _ in range(qd):
            pos = _read_name(data, pos)[1] + 4
        port, txt = None, {}
        for _ in range(an + ns + ar):
            name, pos = _read_name(data, pos)
            kind, _cls, _ttl, size = struct.unpack_from(">HHIH", data, pos)
            pos += 10
            if name.endswith(SERVICE):
                if kind == 33:  # SRV
                    port = struct.unpack_from(">H", data, pos + 4)[0]
                elif kind == 16:  # TXT
                    p = pos
                    while p < pos + size:
                        n = data[p]
                        key, _, value = data[p + 1:p + 1 + n].decode("utf-8", "replace").partition("=")
                        txt[key] = value
                        p += 1 + n
            pos += size
    except (IndexError, struct.error, ValueError):
        return None
    if not port:
        return None
    return {"host": source_ip, "port": port, "fn": txt.get("fn", ""), "md": txt.get("md", ""),
            "id": txt.get("id", "")}


def discover(stopped: Callable[[], bool], seconds: float = 2.0) -> list[dict]:
    """A helyi hálózat Cast-készülékei."""
    query = struct.pack(">6H", 0, 0, 1, 0, 0, 0)
    query += b"".join(bytes([len(p)]) + p.encode() for p in SERVICE.split(".")) + b"\0"
    query += struct.pack(">2H", 12, 1)  # PTR
    found = {}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        # a szabványos porton (az avahi mellett) figyelünk: más portra a tűzfal nem enged választ
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        sock.bind(("", 5353))
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                        struct.pack("=4sI", socket.inet_aton("224.0.0.251"), socket.INADDR_ANY))
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
        sock.settimeout(0.25)
        end, resend = time.monotonic() + seconds, 0.0
        while time.monotonic() < end and not stopped():
            if time.monotonic() >= resend:
                sock.sendto(query, ("224.0.0.251", 5353))
                resend = time.monotonic() + 0.7
            try:
                data, (ip, _port) = sock.recvfrom(9000)
            except TimeoutError:
                continue
            device = parse_mdns(data, ip)
            if device:
                # egy készülék több címen is válaszolhat (kábel és Wi-Fi): az azonosítója közös
                found[device["id"] or ip, device["port"]] = device
    return list(found.values())


def pick_device(name: str, devices: list[dict]) -> dict | None:
    """A HDMI-név (pl. „Citation MB”) alapján a hozzá tartozó Cast-készülék.

    A két név nem azonos („HK Citation MultiBeam 1100”), ezért a hosszabb szavakat keressük. Ha több
    készülék is illik rá, egyiket sem: ne egy másik szoba hangszóróját állítsuk."""
    words = [w for w in re.findall(r"\w+", name.casefold()) if len(w) >= 4]
    if not words:
        return None
    hits = [d for d in devices if "group" not in d["md"].casefold()
            and all(w in f"{d['fn']} {d['md']}".casefold() for w in words)]
    if len(hits) > 1:
        LOG.warning("Több készülék is illik erre: %s (%s), egyiket sem állítom", name,
                    ", ".join(d["fn"] for d in hits))
    return hits[0] if len(hits) == 1 else None


# ---------- Cast-üzenetek ----------
def _varint(n: int) -> bytes:
    out = b""
    while True:
        n, b = n >> 7, n & 127
        out += bytes([b | (128 if n else 0)])
        if not n:
            return out


def encode(namespace: str, payload: dict) -> bytes:
    def field(i: int, text: str) -> bytes:
        raw = text.encode()
        return _varint(i << 3 | 2) + _varint(len(raw)) + raw
    body = (b"\x08\x00" + field(2, "sender-0") + field(3, "receiver-0") + field(4, NS + namespace)
            + b"\x28\x00" + field(6, json.dumps(payload)))
    return struct.pack(">I", len(body)) + body


def decode(body: bytes) -> dict:
    """Az üzenet JSON-tartalma (a 6-os mező); üres, ha nincs benne."""
    def varint(pos: int) -> tuple[int, int]:
        value = shift = 0
        while True:
            b = body[pos]
            pos += 1
            value |= (b & 127) << shift
            shift += 7
            if not b & 128:
                return value, pos
    pos = 0
    try:
        while pos < len(body):
            key, pos = varint(pos)
            if key & 7 == 0:
                _v, pos = varint(pos)
            elif key & 7 == 2:
                n, pos = varint(pos)
                if key >> 3 == 6:
                    data = json.loads(body[pos:pos + n])
                    return data if isinstance(data, dict) else {}
                pos += n
            else:
                break
    except (IndexError, ValueError):
        pass
    return {}


class CastLink(QThread):
    """Háttérszál: megkeresi a soundbart, tartja a kapcsolatot, és továbbítja a hangerőt."""

    status = Signal(int, bool)  # hangerő %, némítva
    lost = Signal()

    def __init__(self, name: str) -> None:
        super().__init__()
        self._name = name
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._wanted: dict = {}
        self._wake_r, self._wake_w = socket.socketpair()
        self._wake_w.setblocking(False)

    def stop(self) -> None:
        self._stop.set()
        self._wake()

    def request(self, **volume) -> None:
        """level (0..1) és/vagy muted; csak a legutolsó érték megy ki."""
        with self._lock:
            self._wanted.update(volume)
        self._wake()

    def _wake(self) -> None:
        try:
            self._wake_w.send(b"x")
        except OSError:
            pass  # tele van: úgyis ébred

    def run(self) -> None:
        reported = False
        while not self._stop.is_set():
            linked = False
            try:
                device = pick_device(self._name, discover(self._stop.is_set))
                if device:
                    LOG.info("Soundbar a hálózaton: %s (%s)", device["fn"], device["host"])
                    linked, reported = True, False
                    self._talk(device)
                elif not reported:
                    LOG.info("A soundbar (%s) nem látszik a hálózaton, a program hangereje marad", self._name)
                    reported = True
            except (OSError, ValueError, KeyError, TypeError) as exc:
                LOG.warning("Soundbar-kapcsolat: %s", exc)
            if linked and not self._stop.is_set():
                self.lost.emit()
            self._stop.wait(1.0 if linked else RETRY_WAIT)

    def _talk(self, device: dict) -> None:
        # a Cast-készülékek saját aláírású tanúsítványt használnak, ezért nem ellenőrizhető
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        with self._lock:
            self._wanted.clear()  # régi kérés ne menjen ki újracsatlakozáskor
        with socket.create_connection((device["host"], device["port"]), 4) as raw, \
                ctx.wrap_socket(raw) as sock:
            sock.sendall(encode("tp.connection", {"type": "CONNECT"}))
            sock.sendall(encode("receiver", {"type": "GET_STATUS", "requestId": 1}))
            rid, buf = 1, b""
            heard = pinged = time.monotonic()
            sent = 0.0
            while not self._stop.is_set():
                now = time.monotonic()
                if now - heard > SILENCE_LIMIT:
                    raise OSError("a soundbar nem válaszol")
                if now - pinged > PING_INTERVAL:
                    sock.sendall(encode("tp.heartbeat", {"type": "PING"}))
                    pinged = now
                wait = 1.0
                with self._lock:
                    if self._wanted:
                        wait = SEND_INTERVAL - (now - sent)
                    wanted = dict(self._wanted) if wait <= 0 else {}
                    if wanted:
                        self._wanted.clear()
                for key, value in wanted.items():  # külön üzenet: a szint és a némítás nem keverhető
                    rid += 1
                    sock.sendall(encode("receiver", {"type": "SET_VOLUME", "requestId": rid,
                                                     "volume": {key: value}}))
                    sent = now
                if wanted:
                    continue
                if not sock.pending():
                    ready = select.select([sock, self._wake_r], [], [], max(wait, 0.01))[0]
                    if self._wake_r in ready:
                        self._wake_r.recv(4096)
                    if sock not in ready:
                        continue
                chunk = sock.recv(65536)
                if not chunk:
                    raise OSError("a soundbar bontotta a kapcsolatot")
                heard = time.monotonic()
                buf += chunk
                while len(buf) >= 4 and len(buf) >= 4 + (size := struct.unpack(">I", buf[:4])[0]):
                    message, buf = decode(buf[4:4 + size]), buf[4 + size:]
                    if message.get("type") == "PING":
                        sock.sendall(encode("tp.heartbeat", {"type": "PONG"}))
                    elif message.get("type") == "RECEIVER_STATUS":
                        volume = message.get("status", {}).get("volume", {})
                        if "level" in volume:
                            self.status.emit(round(volume["level"] * 100), bool(volume.get("muted")))


class SoundbarVolume(QObject):
    """A csúszka és a soundbar összekötése, és az átállás a program saját hangerejéről.

    `linked`: van kapcsolat, a csúszka a soundbart állítja. `player.external_volume`: a program már
    nem halkít. Ez utóbbi csak akkor kapcsol be, ha a soundbar előbb visszaigazolta a biztonságos
    szintet, különben a halkítás megszűnése hirtelen hangos hangot adna."""

    changed = Signal()
    message = Signal(str)
    remote_changed = Signal(int, bool)  # nem a program állította (távirányító, telefon): %, némítva

    def __init__(self, player, settings, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._player, self._settings = player, settings
        self._link: CastLink | None = None
        self._old_links: list[CastLink] = []
        self._name = ""
        self.linked = False
        self.level, self.muted, self.limit = 0, False, 100
        self._real = (0, False)      # a soundbar legutóbbi visszajelzése
        self._echo_until = 0.0
        self._pending: tuple[int, bool, Callable[[], None]] | None = None  # (cél, némítva, utána)
        self._confirm = self._timer(CONFIRM_LIMIT, self._not_confirmed)
        self._lost_timer = self._timer(LOST_LIMIT, self._give_up)
        self._echo_timer = self._timer(int(ECHO_TIME * 1000) + 100, self._show_real)

    def _timer(self, ms: int, slot) -> QTimer:
        t = QTimer(self)
        t.setSingleShot(True)
        t.setInterval(ms)
        t.timeout.connect(slot)
        return t

    # ---------- be- és kikapcsolás ----------
    def configure(self, name: str, limit: int) -> None:
        """name: a soundbar HDMI-neve, vagy üres, ha nem kell követni."""
        self.limit = max(5, min(int(limit), 100))
        if name != self._name:
            self.shutdown()
            self._name = name
            if name:
                self._link = CastLink(name)
                self._link.status.connect(self._on_status)
                self._link.lost.connect(self._on_lost)
                self._link.start()
        self.changed.emit()

    def shutdown(self, wait: bool = False) -> None:
        link, self._link = self._link, None
        self._name = ""
        self._confirm.stop()
        self._lost_timer.stop()
        self._echo_timer.stop()
        if link:
            link.status.disconnect(self._on_status)
            link.lost.disconnect(self._on_lost)
            link.stop()
            self._old_links.append(link)  # a QThread nem törölhető, amíg fut
        self._old_links = [x for x in self._old_links if not x.isFinished()]
        if wait:
            for x in self._old_links:
                x.wait(6000)
        self.linked = False
        self._player.set_external_volume(False)
        self._run_pending()

    # ---------- a csúszka és a némítás ----------
    def set_level(self, percent: int) -> None:
        if not self.linked or not self._link:
            return
        self.level = max(0, min(percent, self.limit))
        self._echo_until = time.monotonic() + ECHO_TIME
        self._echo_timer.start()
        self._link.request(level=self.level / 100)
        self._remember()

    def set_muted(self, muted: bool) -> None:
        if self.linked and self._link:
            self.muted = muted
            self._echo_until = time.monotonic() + ECHO_TIME
            self._echo_timer.start()
            self._link.request(muted=muted)

    def _remember(self) -> None:
        if self._player.external_volume:
            self._settings.setValue("audio/soundbar_level", self.level)

    # ---------- visszajelzés a soundbartól ----------
    def _on_status(self, level: int, muted: bool) -> None:
        first = not self.linked
        remote = (not first and not self._pending and (level, muted) != self._real
                  and time.monotonic() >= self._echo_until)
        self._real = (level, muted)
        self.linked = True
        self._lost_timer.stop()
        if first or time.monotonic() >= self._echo_until:
            self._show_real()
        if self._pending and level <= self._pending[0] + 1 and muted >= self._pending[1]:
            self._activate()
        elif first and self._player.is_playing:
            self.prepare(lambda: None)  # menet közben lett elérhető
        if remote:
            self.remote_changed.emit(level, muted)

    def _show_real(self) -> None:
        if not self.linked:
            return
        self.level, self.muted = self._real
        self._remember()
        self.changed.emit()

    def _on_lost(self) -> None:
        LOG.info("A soundbar hálózati kapcsolata megszakadt")
        self.linked = False
        self._lost_timer.start()  # rövid kiesésnél a hangerő nem ugrál
        self.changed.emit()

    def _give_up(self) -> None:
        self._player.set_external_volume(False)
        self.changed.emit()

    # ---------- átállás ----------
    def prepare(self, then: Callable[[], None]) -> None:
        """Lejátszás előtt: ha a soundbar elérhető, biztonságos szintre veszi, és csak utána hívja `then`-t."""
        if not self.linked or not self._link or self._player.external_volume:
            then()
            return
        target, muted = self._safe_level(), self._player.muted
        self._pending = (target, muted, then)
        if self._real[0] <= target and self._real[1] >= muted:
            self._activate()
            return
        LOG.info("Átállás a soundbar hangerejére: %d%% → %d%%", self._real[0], target)
        if self._real[0] > target:
            self._link.request(level=target / 100)
            self.message.emit(f"A soundbar hangereje {self._real[0]}%-ról {target}%-ra állítva, "
                              "mert a program már nem halkít külön.")
        if muted:
            self._link.request(muted=True)
        self._confirm.start()

    def _safe_level(self) -> int:
        """A legutóbb ebben a módban használt szint; először a program eddigi halkítása átszámolva."""
        level = min(self._real[0], self.limit)
        known = self._settings.value("audio/soundbar_level", -1, type=int)
        if known >= 0:
            return level if level <= known + 2 else known
        return round(level * self._player.software_level())

    def _activate(self) -> None:
        self._confirm.stop()
        LOG.info("A hangerőt mostantól a soundbar szabályozza (%d%%)", self._real[0])
        self._player.set_external_volume(True)
        self._echo_until = 0.0
        self._show_real()
        self._run_pending()

    def _not_confirmed(self) -> None:
        LOG.warning("A soundbar nem igazolta vissza a hangerőt, a program hangereje marad")
        self._run_pending()

    def _run_pending(self) -> None:
        pending, self._pending = self._pending, None
        if pending:
            pending[2]()

"""A soundbar saját hangereje Google Caston át: kiolvasás és követés (távirányító).

„Közvetlenül a soundbarra” módban a csúszka a soundbar hangerejéhez igazodik: annál feljebb nem megy,
lefelé pedig a program halkít (lásd SoundbarVolume). Csak a Python alapkönyvtára kell hozzá: a készüléket mDNS-sel keressük meg, az üzenetek kis protobuf-keretbe csomagolt JSON-ok.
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
PING_INTERVAL = 5.0
SILENCE_LIMIT = 15.0    # ennyi mp némaság után a kapcsolat halottnak számít
RETRY_WAIT, RETRY_MAX = 10.0, 120.0  # sikertelen keresés után ennyit vár, egyre ritkábban próbálja
LOST_LIMIT = 30_000     # ms: ennyi kiesés után veszi vissza a program a hangerőt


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
    """Háttérszál: megkeresi a soundbart, tartja a kapcsolatot, és jelzi a hangerejét."""

    status = Signal(int, bool)  # hangerő %, némítva
    lost = Signal()

    def __init__(self, name: str) -> None:
        super().__init__()
        self._name = name
        self._stop = threading.Event()
        self._wake_r, self._wake_w = socket.socketpair()
        self._wake_w.setblocking(False)

    def stop(self) -> None:
        self._stop.set()
        self._wake()

    def _wake(self) -> None:
        try:
            self._wake_w.send(b"x")
        except OSError:
            pass  # tele van: úgyis ébred

    def run(self) -> None:
        reported, wait = False, RETRY_WAIT
        while not self._stop.is_set():
            linked = False
            try:
                device = pick_device(self._name, discover(self._stop.is_set))
                if device:
                    LOG.info("Soundbar a hálózaton: %s (%s)", device["fn"], device["host"])
                    linked, reported = True, False
                    self._talk(device)
                elif not reported:
                    LOG.info("A soundbar (%s) nem látszik a hálózaton", self._name)
                    reported = True
            except (OSError, ValueError, KeyError, TypeError) as exc:
                LOG.warning("Soundbar-kapcsolat: %s", exc)
            if linked and not self._stop.is_set():
                self.lost.emit()
            if linked:
                wait = RETRY_WAIT
            self._stop.wait(1.0 if linked else wait)
            if not linked:
                wait = min(wait * 2, RETRY_MAX)

    def _talk(self, device: dict) -> None:
        # a Cast-készülékek saját aláírású tanúsítványt használnak, ezért nem ellenőrizhető
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        with socket.create_connection((device["host"], device["port"]), 4) as raw, \
                ctx.wrap_socket(raw) as sock:
            sock.sendall(encode("tp.connection", {"type": "CONNECT"}))
            sock.sendall(encode("receiver", {"type": "GET_STATUS", "requestId": 1}))
            buf = b""
            heard = pinged = time.monotonic()
            while not self._stop.is_set():
                now = time.monotonic()
                if now - heard > SILENCE_LIMIT:
                    raise OSError("a soundbar nem válaszol")
                if now - pinged > PING_INTERVAL:
                    sock.sendall(encode("tp.heartbeat", {"type": "PING"}))
                    pinged = now
                if not sock.pending():
                    ready = select.select([sock, self._wake_r], [], [], 1.0)[0]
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
    """A csúszka és a soundbar összekötése „közvetlenül a soundbarra” módban.

    A soundbar (HK Citation MultiBeam 1100) a hálózati hangerő-parancsot visszaigazolja, de HDMI-hang
    közben nem hajtja végre. Ezért nem küldünk neki semmit, csak figyeljük: a hangerejét a
    távirányító állítja, a program pedig ehhez képest halkít (`trim`), még a kiküldés előtt.
    A csúszka értéke = a soundbar hangereje × trim, vagyis legfeljebb a soundbar hangerejéig ér.
    A fájl nyers bitstreamjére (pl. Atmos) a trim sem hat: ott a csúszka csak visszajelez.

    `connected`: van kapcsolat, a hangerő ismert. `linked`: a csúszka a soundbar szintjéhez igazodik; ez
    csak közvetlen módban van így, PipeWire-kimenetnél csak figyelünk. `player.external_volume`: a
    program saját hangereje helyett a trim érvényes."""

    changed = Signal()
    message = Signal(str)
    remote_changed = Signal(int, bool)  # távirányító, telefon: a soundbar hangereje %, némítva

    def __init__(self, player, settings, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._player, self._settings = player, settings
        self._link: CastLink | None = None
        self._old_links: list[CastLink] = []
        self._name = ""
        self.connected = False
        self._control = False
        self.level, self.muted = 0, False
        self._real = (0, False)      # a soundbar legutóbbi visszajelzése
        self._trim, self._trim_muted = 1.0, False
        self._raw = False
        self._lost_timer = QTimer(self)
        self._lost_timer.setSingleShot(True)
        self._lost_timer.setInterval(LOST_LIMIT)
        self._lost_timer.timeout.connect(self._give_up)
        player.output_changed.connect(self._on_output)

    # ---------- be- és kikapcsolás ----------
    @property
    def linked(self) -> bool:
        return self.connected and self._control

    @property
    def real(self) -> tuple[int, bool]:
        """A soundbar saját, legutóbb visszajelzett hangereje: (%, némítva) – a trim nélkül."""
        return self._real

    @property
    def controllable(self) -> bool:
        return self.linked and self._player.output_kind != "raw"

    def configure(self, name: str, control: bool = True) -> None:
        """name: a soundbar HDMI-neve, vagy üres, ha nem kell követni. control: a csúszka igazodik-e hozzá."""
        turned_on = control and not self._control
        self._control = control
        if not control:  # a program saját hangereje érvényes
            self._player.set_external_volume(False)
            self._set_trim(1.0)
        if name != self._name:
            self.shutdown()
            self._name = name
            if name:
                self._link = CastLink(name)
                self._link.status.connect(self._on_status)
                self._link.lost.connect(self._on_lost)
                self._link.start()
        if turned_on and self.linked and not self._player.is_idle:
            self.prepare(lambda: None)
        self.changed.emit()

    def shutdown(self, wait: bool = False) -> None:
        link, self._link = self._link, None
        self._name = ""
        self._lost_timer.stop()
        if link:
            link.status.disconnect(self._on_status)
            link.lost.disconnect(self._on_lost)
            link.stop()
            self._old_links.append(link)  # a QThread nem törölhető, amíg fut
        self._old_links = [x for x in self._old_links if not x.isFinished()]
        if wait:
            for x in self._old_links:
                x.wait(6000)
        self.connected = False
        self._player.set_external_volume(False)
        self._set_trim(1.0)

    # ---------- a csúszka és a némítás ----------
    def _set_trim(self, trim: float, muted: bool = False) -> None:
        self._trim, self._trim_muted = trim, muted
        self._player.set_trim(trim, muted)

    def set_level(self, percent: int) -> None:
        if not self.controllable:
            return
        real = self._real[0]
        self._set_trim(max(0, min(percent, real)) / real if real else 1.0, self._trim_muted)
        self._show()

    def set_muted(self, muted: bool) -> None:
        if not self.controllable:
            return
        self._set_trim(self._trim, muted)
        if self._real[1] and not muted:
            self.message.emit("A soundbar maga van némítva: a távirányítóval oldd fel.")
        self._show()

    def _show(self) -> None:
        """A csúszkán látszó érték; nyers bitstreamnél a trim nem hat, ott a soundbar valódi szintje."""
        if not self.connected:
            return
        real, muted = self._real
        if self._raw:
            self.level, self.muted = real, muted
        else:
            self.level, self.muted = round(real * self._trim), muted or self._trim_muted
            if self._player.external_volume:
                self._settings.setValue("audio/soundbar_level", self.level)
        self.changed.emit()

    def _on_output(self) -> None:
        raw = self._player.output_kind == "raw"
        if raw != self._raw:
            self._raw = raw
            self._show()

    # ---------- visszajelzés a soundbartól ----------
    def _on_status(self, level: int, muted: bool) -> None:
        first = not self.connected
        remote = not first and (level, muted) != self._real
        self._real = (level, muted)
        self.connected = True
        self._lost_timer.stop()
        if first and self._control and not self._player.is_idle:
            self.prepare(lambda: None)  # menet közben lett elérhető
        self._show()
        if remote:
            self.remote_changed.emit(level, muted)

    def _on_lost(self) -> None:
        LOG.info("A soundbar hálózati kapcsolata megszakadt")
        self.connected = False
        self._lost_timer.start()  # rövid kiesésnél a hangerő nem ugrál
        self.changed.emit()

    def _give_up(self) -> None:
        self._player.set_external_volume(False)
        self._set_trim(1.0)
        self.changed.emit()

    # ---------- átállás ----------
    def prepare(self, then: Callable[[], None]) -> None:
        """Lejátszás előtt: ha a soundbar elérhető, a csúszka hozzá igazodik, biztonságos szintről indulva."""
        if self.linked and not self._player.external_volume:
            real, target = self._real[0], self._safe_level()
            # előbb a halkítás, csak utána szűnik meg a program saját hangereje: ne legyen hangugrás
            self._set_trim(min(1.0, target / real) if real else 1.0, self._player.muted)
            LOG.info("A csúszka a soundbar hangerejéhez igazodik (soundbar: %d%%, csúszka: %d%%)", real, target)
            self._player.set_external_volume(True)
            self._show()
        then()

    def _safe_level(self) -> int:
        """A legutóbb ebben a módban használt szint; először a program eddigi halkítása átszámolva."""
        level = self._real[0]
        known = self._settings.value("audio/soundbar_level", -1, type=int)
        if known >= 0:
            return level if level <= known + 2 else known
        return round(level * self._player.software_level())

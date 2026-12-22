# Audió-állapotgép és tesztmátrix – jegyzet

*Mentve: 2026-12-21. Forrás: beszélgetés a Geminivel, alatta Claude megjegyzései. *

> **Figyelem:** a Gemini a Beállítások képernyőképei alapján dolgozott, a forráskódot nem látta.
> Mielőtt bármit átveszünk, a `player/` és `ui/` meglévő audió-kódjából kell kiindulni.

---

## 1. Gemini felvetései (kockázati pontok)

- **Passthrough és formátum-egyeztetés:** az AC3/E-AC3/DTS/DTS-HD/TrueHD kapcsolók mellett a soundbar/TV EDID-je
  és a szünet alatti kimenetváltás kattanást, néma indulást vagy PCM-re visszaesést okozhat.
- **Hangerő-szinkron és limitálás:** az EBU R128 / LUFS-kiegyenlítés, a hangerőkorlát és a rendszerhangerő követése
  hatnak egymásra. Ez főleg bitstream módban számít, ahol a szoftveres/PipeWire gain már nem érvényesül.
- **Állapot-visszaállítás:** hibás fájl, nem támogatott hangsáv vagy debug módban futó mpv (`vinyl-dev`) után
  a UI-nak tisztán kell visszaállnia: ne maradjon félig átváltott sink, és ne maradjon némítva.
- **Javaslat:** külön réteg naplózza a ténylegesen kiválasztott kimenetet és a fallback okát.

## 2. Gemini állapotgép-vázlata (változtatás nélkül)

```python
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Optional


class AudioState(Enum):
    IDLE = auto()
    PROBING_SINK = auto()
    PCM_ACTIVE = auto()
    PASSTHROUGH_ACTIVE = auto()
    SWITCHING_OUTPUT = auto()
    DEGRADED_FALLBACK = auto()
    ERROR_RECOVERY = auto()


class AudioEvent(Enum):
    PLAY_REQUESTED = auto()
    SINK_READY = auto()
    CODEC_SUPPORTED = auto()
    CODEC_UNSUPPORTED = auto()
    OUTPUT_SWITCH_REQUESTED = auto()
    SWITCH_SUCCEEDED = auto()
    SWITCH_FAILED = auto()
    STREAM_ERROR = auto()
    STOP_REQUESTED = auto()


@dataclass
class AudioConfig:
    backend: str = "auto"                  # pl. auto / pipewire / alsa
    sink: str = "auto"
    passthrough_enabled: bool = False
    allowed_codecs: tuple[str, ...] = ("AC3", "E-AC3", "DTS", "DTS-HD", "TrueHD")
    lufs_mode: str = "auto_ebu_r128"
    target_lufs: float = -18.0
    volume_limit_pct: int = 80
    pause_on_output_switch: bool = True
    follow_system_vol_ac3: bool = False


@dataclass
class AudioRuntime:
    state: AudioState = AudioState.IDLE
    active_sink: Optional[str] = None
    active_codec: str = "PCM"
    lufs_applied: bool = False
    gain_locked_by_passthrough: bool = False
    last_fallback_reason: Optional[str] = None
    history: list[str] = field(default_factory=list)


class AudioStateMachine:
    def __init__(self, cfg: AudioConfig) -> None:
        self.cfg = cfg
        self.rt = AudioRuntime()

    def transition(self, event: AudioEvent, detail: str = "") -> AudioState:
        prev = self.rt.state

        if event == AudioEvent.PLAY_REQUESTED:
            self.rt.state = AudioState.PROBING_SINK
        elif event == AudioEvent.CODEC_SUPPORTED and self.cfg.passthrough_enabled:
            self.rt.state = AudioState.PASSTHROUGH_ACTIVE
            self.rt.active_codec = detail or "BITSTREAM"
            self.rt.gain_locked_by_passthrough = True
            self.rt.lufs_applied = False
        elif event == AudioEvent.CODEC_UNSUPPORTED:
            self.rt.state = AudioState.DEGRADED_FALLBACK
            self.rt.active_codec = "PCM"
            self.rt.gain_locked_by_passthrough = False
            self.rt.lufs_applied = self.cfg.lufs_mode != "off"
            self.rt.last_fallback_reason = detail or "codec_not_supported_by_sink"
        elif event == AudioEvent.OUTPUT_SWITCH_REQUESTED:
            self.rt.state = AudioState.SWITCHING_OUTPUT
        elif event == AudioEvent.SWITCH_SUCCEEDED:
            self.rt.active_sink = detail or self.rt.active_sink
            self.rt.state = (
                AudioState.PASSTHROUGH_ACTIVE
                if self.cfg.passthrough_enabled and self.rt.active_codec != "PCM"
                else AudioState.PCM_ACTIVE
            )
        elif event in (AudioEvent.SWITCH_FAILED, AudioEvent.STREAM_ERROR):
            self.rt.state = AudioState.ERROR_RECOVERY
            self.rt.last_fallback_reason = detail or event.name.lower()
        elif event == AudioEvent.STOP_REQUESTED:
            self.rt.state = AudioState.IDLE

        self.rt.history.append(f"{prev.name} --({event.name})--> {self.rt.state.name} [{detail}]")
        return self.rt.state
```

## 3. Gemini tesztmátrixa

| ID | Bemenet / beállítás | Kiváltó | Elvárt állapot | Elvárt audió-viselkedés | Mit ellenőriz |
|----|---------------------|----------|----------------|-------------------------|---------------|
| T1 | FLAC/MP3 + LUFS = -18, limit = 80%, passthrough = KI | Lejátszás indítása | `PCM_ACTIVE` | `lufs_applied=True`, szoftveres/backend limit aktív | Nincs clipping, nem marad néma |
| T2 | AC3/DTS + passthrough = BE (HDMI/soundbar) | Lejátszás indítása | `PASSTHROUGH_ACTIVE` | `gain_locked=True`, `lufs_applied=False` | A LUFS és a bitstream nem ütközik |
| T3 | TrueHD + passthrough = BE, de a sink csak AC3-at tud | Codec-egyeztetés | `DEGRADED_FALLBACK` | Fallback PCM-re vagy engedélyezett codecre, naplózva | Indokolt fallback, nincs néma hang |
| T4 | Aktív passthrough + `pause_on_output_switch` = BE | Kimenetváltás (HDMI → fejhallgató) | `SWITCHING_OUTPUT` → `PCM_ACTIVE` | Szünetben vált, `gain_locked=False` | Nincs kattanás/recsegés, a hangerő visszaáll |
| T5 | AC3 + `follow_system_vol_ac3` = BE | Rendszerhangerő 0%-ra, majd 100%-ra | `PASSTHROUGH_ACTIVE` | Dokumentált viselkedés (vagy tiltott/figyelmeztetett) | A némítás nem ragad be váltás után |
| T6 | Hibás/csonka fájl, debug naplózással | Lejátszás → következő szám | `ERROR_RECOVERY` → `PCM_ACTIVE` | Tiszta mpv-reset, `last_fallback_reason` kitöltve | Nem marad félig átváltott sinken |

**Ellenőrzőlista `vinyl-dev` futtatáshoz:**
- Invariáns: `PASSTHROUGH_ACTIVE` mellett soha nem lehet `lufs_applied=True`.
- Visszaállás: minden `ERROR_RECOVERY` után egy sima PCM tesztfájlnak 1 másodpercen belül meg kell szólalnia.
- Napló: a `history` utolsó 5 átmenete kerüljön bele a hibariportba.
- Ötlet: pytest + mock-mpv tesztfuttató, hogy ne kelljen kézzel végigkattintani a soundbaron.

---

## 4. Claude megjegyzései

**Ami jó:**
- Hasznos az egyetlen helyen naplózott „tényleges kimenet + codec + fallback ok” rekord.
- A tesztmátrix jól lefedi a kockázatos eseteket (passthrough és LUFS együtt, kimenetváltás passthrough közben, helyreállás hiba után).

**Hibák a vázlatban:**
1. `CODEC_SUPPORTED` kikapcsolt passthrough mellett nem vált állapotot. A lejátszás bennragad `PROBING_SINK`-ben,
   `PCM_ACTIVE` nem jön létre, így a T1 elbukna.
2. `SWITCH_SUCCEEDED` után az `active_codec` a régi marad, ezért a gép visszamegy `PASSTHROUGH_ACTIVE`-ba.
   A T4 viszont fejhallgatóra váltáskor `PCM_ACTIVE`-ot vár. A vázlat a saját tesztjén is elbukna.
3. `ERROR_RECOVERY` állapotból nincs kifelé vezető átmenet (a T6 `PCM_ACTIVE`-ot vár utána).
4. A `SINK_READY` esemény definiálva van, de a gép nem kezeli.
5. Nincs átmenet-validálás: bármely esemény bármely állapotból elfogadott (pl. `SWITCH_SUCCEEDED` `IDLE`-ből).

**Javasolt irány holnapra:**
1. Átnézni, hol van most a Vinylben az mpv-vezérlés, a hangerő/LUFS, a passthrough és a kimenetválasztás
   (`player/`, `ui/`, Beállítások), és hogyan naplóz most az `app_log.py`.
2. Először csak a megfigyelhetőséget bevezetni: egy „tényleges audió-állapot” rekord (sink, codec, LUFS aktív-e,
   gain zárolva-e, fallback ok) és ennek naplózása minden váltáskor.
3. A tesztmátrixból azokat az eseteket tesztelni pytest + mock-mpv segítségével, amelyek a valós kódra illenek.
4. Teljes állapotgépet csak akkor bevezetni, ha a meglévő kód tényleg szétszórtan kezeli az állapotot.

---

## 5. Állapot (2026-12-22)

- **Megfigyelhetőség – kész:** `Player.audio_state()`; minden változáskor egy „Hangállapot: …” sor a naplóban
  (forrás, PCM / Dolby / nyers bitstream, kimenet, ki szabályozza a hangerőt, kiegyenlítés, és ha tartalék
  kimenet szól, az oka). A „Miért nem szól?” panel ugyanezt mutatja, a halkítás részleteivel.
- **Tesztek – kész:** T1–T6 és a foglalt kimenet esetei a `tests/` mappában, utánzott mpv-vel.
  Futtatás: `.venv/bin/python -m unittest`. A programlogikát ellenőrzik; a kattanást, a recsegést és a
  soundbar viselkedését nem, azt füllel kell.
- **Teljes állapotgép – nincs:** a tesztek megvannak hozzá, ha a `player/engine.py` jelzői (`_resume`, `_hold`,
  `_bitstream_off` …) újabb hibát okoznak, érdemes elővenni.

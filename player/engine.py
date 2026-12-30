"""Lejátszó motor: az mpv (python-mpv) beburkolva Qt-jelekkel.

Az mpv a saját szálán hív vissza; a Qt-jelek ezt biztonságosan átviszik a főszálra.
"""

import json
import locale
import logging
import math
import shutil
import subprocess
import threading
import time

from PySide6.QtCore import QObject, QProcess, QTimer, Signal

import app_log
from library import midi, midi_synth
from library.radio import clean_title
from player.hdmi import hw_paths

LOG = logging.getLogger("vinyl.player")

try:
    import mpv
    MPV_ERROR = ""
except (ImportError, OSError) as exc:  # nincs python-mpv vagy libmpv
    mpv = None
    MPV_ERROR = str(exc)


# a hangszínszabályzó sávjainak középfrekvenciái (Hz)
EQ_BANDS = (31, 62, 125, 250, 500, 1000, 2000, 4000, 6000, 8000, 12000, 16000)
# a korábbi, 10 sávos változat sávjai (a mentett beállítások átvételéhez)
OLD_EQ_BANDS = (31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000)

# Dolby Digital (AC3) valós idejű kódolás: a 3+ csatornás hangot AC3-má alakítja, a stereo PCM marad
AC3_ENCODER = "lavcac3enc=bitrate=640"
# ennyi hangkimenet-hiba ennyi másodpercen belül = a bitstream kimenet nem működik (hibakör)
AO_FAIL_LIMIT, AO_FAIL_WINDOW = 5, 5.0
# kimenetváltás után a megnyitás újrapróbálása: a PipeWire a használaton kívüli eszközt csak
# kb. 5 mp tétlenség után engedi el, addig az ALSA „foglalt” hibát ad
SWITCH_RETRIES = {"alsa": 10, "default": 2}
SWITCH_RETRY_DELAY = 1000  # ms
STATE_LOG_DELAY = 300  # ms: ennyi nyugalom után kerül a naplóba az új hangállapot (váltáskor több lépésben változik)
MIDI_BUSY_DELAY = 400  # ms: ennél rövidebb MIDI-előkészítést nem írunk ki
SWITCH_WATCH = 2000  # ms: ennyi idő után kell megnyílnia az új kimenetnek, különben újrapróbáljuk

# élő adás: megszakadás után ennyi mp múlva próbál újra csatlakozni, összesen kb. 2 percig
LIVE_DELAYS = (1, 2, 5, 10, 20, 30, 30, 30)
LIVE_FIRST_TRIES = 2     # ha még egyszer sem szólt, ennyi ismétlés után feladja (rossz cím)
LIVE_STABLE = 20.0       # mp: ennyi zavartalan adás után a próbák száma elölről indul
NETWORK_TIMEOUT = 15     # mp: ennyi néma csend után számít megszakadtnak a kapcsolat


class Player(QObject):
    position_changed = Signal(float)   # mp
    duration_changed = Signal(float)   # mp
    playing_changed = Signal(bool)     # True = szól, False = szünet/megállt
    seeked = Signal(float)             # tekerés ide (mp)
    track_ended = Signal()             # a szám magától végigért
    preview_finished = Signal()        # a próbahang (Effektek → Kipróbálás) véget ért vagy leállt
    _preview_eof = Signal()            # az mpv szálából: a próbahang végigért
    failed = Signal(str, bool)         # nem sikerült lejátszani: üzenet, a fájl hibás-e (nem a kimenet)
    output_changed = Signal()          # az audio kimenet (ao, formátum) megváltozott
    bitstream_failed = Signal(str)     # a passthrough / AC3 kimenet nem nyílt meg: PCM-re váltott
    _ao_failing = Signal()             # belső: az mpv szálából a főszálra
    _switch_failed = Signal()          # belső: a kimenet megnyitása elbukott (mpv szál → főszál)
    output_status = Signal(str)        # állapotüzenet kimenetváltás közben (újrapróbálás)
    output_failed = Signal()           # az új kimenet a próbák után sem nyílt meg
    tracks_changed = Signal()          # a betöltött fájl hangsávjai (vagy a kiválasztott) változtak
    safety_pause = Signal(str)         # biztonsági szünet (bitstream módba váltás): üzenet
    stream_state = Signal(str)         # élő adás: connecting | playing | reconnecting
    stream_title = Signal(str)         # élő adás: „előadó – cím”, vagy üres, ha nem ismert
    stream_failed = Signal(str)        # az élő adás nem érhető el, a próbálkozás véget ért: üzenet
    _stream_lost = Signal(int)         # belső: megszakadt az adás (mpv szál → főszál), az indítás sorszáma
    _rg_loaded = Signal(float)         # belső: az új szám ReplayGain-erősítése (mpv szál → főszál)
    _midi_ready = Signal(int, str, str, str)  # belső: MIDI előkészítve (sorszám, forrás, URI, hiba)
    midi_loaded = Signal(str)          # elindult egy MIDI élő hangja (a vizualizáció ebből dolgozik): URI
    midi_switch_failed = Signal(str)   # szóló MIDI-nél a hangszerkészlet-váltás nem sikerült: üzenet

    def __init__(self) -> None:
        super().__init__()
        if mpv is None:
            raise RuntimeError(MPV_ERROR)
        # ezeknek az mpv létrehozása előtt kell létezniük: az mpv szála azonnal hívja a figyelőket
        self._closed = False  # leállítás után minden lekérdezés biztonságos alapértéket ad
        self.volume = 100
        self._live = False         # élő adás (internetes rádió) megy, vagy épp újracsatlakozik
        self._live_gen = 0         # minden indításnál nő: a régi adás késve érkező hibája ne számítson
        self._midi_gen = 0         # minden indításnál nő: a régi MIDI késve elkészülő hangja ne induljon el
        self._midi_opts = ("", midi.DEFAULT_GAIN)  # hangkészlet, hangerő (Beállítások → Audió → MIDI)
        self._midi_path = ""       # a szóló (vagy készülő) MIDI; üres, ha más szól
        self._midi_uri = ""        # az élő hangja (midi_synth); üres, amíg az első változat készül
        self._midi_waiting = False
        self._midi_busy = QTimer(self)  # csak a hosszabb előkészítést (nagy készlet) írjuk ki
        self._midi_busy.setSingleShot(True)
        self._midi_busy.setInterval(MIDI_BUSY_DELAY)
        self._midi_busy.timeout.connect(lambda: self.output_status.emit("MIDI előkészítése…"))
        self._live_attempts = 0
        self._live_loaded_at = 0.0  # mikor kapcsolódott utoljára (0: még egyszer sem)
        self._live_title = ""
        self._live_timer = QTimer(self)
        self._live_timer.setSingleShot(True)
        self._live_timer.timeout.connect(self._reconnect)
        self._stream_lost.connect(self._on_stream_lost)
        self._out_args: tuple[str, str, str, bool, bool] | None = None  # a legutóbb beállított kimenet
        self._ac3 = False         # Dolby Digital (AC3) kódolás bekapcsolva
        self._multi_wanted = False  # a többcsatornás hang tömörítetlen PCM-ként menjen (csak ALSA)
        self._multi = False       # ez most érvényben van
        self._output = ("auto", "auto", "", False)  # a kért kimenet (a visszaváltáshoz)
        self._bitstream_off = False  # a bitstream hibakörbe futott: ideiglenesen PCM
        self._ao_errors: list[float] = []
        # az mpv megköveteli a „C” számformátumot (a Qt átállítja)
        locale.setlocale(locale.LC_NUMERIC, "C")
        self._mpv = mpv.MPV(
            vid="no", input_default_bindings=False, input_vo_keyboard=False,
            osc=False, ytdl=False, network_timeout=NETWORK_TIMEOUT,
            log_handler=self._mpv_log, loglevel=app_log.mpv_level(),
        )
        self._mpv.register_stream_protocol(midi_synth.SCHEME, midi_synth.open_playback)
        app_log.set_mpv_level_hook(self._set_mpv_loglevel)
        self._ao_failing.connect(self._on_ao_failing)
        self._switch_failed.connect(self._schedule_retry)
        self._rg_loaded.connect(self._set_rg_gain)
        self._midi_ready.connect(self._on_midi_ready)
        self._resume: tuple[str, float] | None = None  # kimenetváltás közbeni szám: (fájl, pozíció)
        self._resume_sent = False    # az új kimenethez a szám újratöltése már elindult
        self._fallback_reason = ""   # miért nem a beállított kimenet szól (a hívó adja meg)
        self._logged_state = ""
        self._state_timer = QTimer(self)
        self._state_timer.setSingleShot(True)
        self._state_timer.setInterval(STATE_LOG_DELAY)
        self._state_timer.timeout.connect(self._log_state)
        self.output_changed.connect(self._state_timer.start)  # az mpv szálából a főszálra
        self._file_loaded = False    # az utoljára indított fájl betöltődött (lassú lemeznél ez idő)
        self._watch_timer = QTimer(self)
        self._watch_timer.setSingleShot(True)
        self._watch_timer.setInterval(SWITCH_WATCH)
        self._watch_timer.timeout.connect(self._check_output_opened)
        self._retries_left = 0
        self._failed_resume: tuple[str, float] | None = None
        self._retry_pending = False
        self._path = ""              # az utoljára indított fájl
        self._last_error = ("", "")  # az utolsó indítás hibája: (üzenet, fájl)
        self._muted = False
        self.external_volume = False  # a soundbar szintje a felső határ (közvetlen mód)
        self._trim, self._trim_muted = 1.0, False  # … és ehhez képest ennyit halkít a program (set_trim)
        self._chain_stale = False    # menet közben átírt érték (hangerő, EQ): az `af` még a régit tartalmazza
        self._eq_in_chain = False    # az EQ szűrői benne vannak az mpv aktuális láncában
        self._eq_state: tuple[list[float], float] | None = None  # (sávok dB, előerősítő dB)
        self._fade = (0.0, 0.0)      # Fade In / Fade Out hossza mp-ben (0: nincs)
        self._fade_dur: float | None = None  # az aktuális szám hossza, ha a Fade Out már a láncban van
        self._fade_in_chain = ""     # az mpv aktuális láncában lévő fade szűrő (üres: nincs)
        self._preview: dict | None = None  # próbahang szól: amit utána vissza kell állítani
        self._norm = ("off", -18.0, 0.0)  # hangerő-kiegyenlítés: (mód, cél LUFS, ReplayGain előerősítés dB)
        self._rg_gain = 1.0          # az aktuális szám ReplayGain-erősítése (csak AC3 módban kell)
        self._next_aid: int | None = None  # a következő fájlnál erre a hangsávra váltson (egyszeri)
        self._track_pref = "auto"   # többsávos fájlnál: auto | multi (legtöbb csatorna) | stereo (legkevesebb)
        self._cap = 100              # hangerőkorlát: a csúszka 100%-a ennyi %-nak felel meg
        self._safe_switch = True     # passthrough módba váltáskor szünet
        self._hold = False           # a szám szünetben töltődik, amíg ki nem derül, nyers bitstream-e
        self._raw_announced = False  # az aktuális nyers bitstream miatt már volt biztonsági szünet
        self._follow_system = True   # AC3 módban a rendszer (PipeWire-sink) hangerejének követése
        self._sys_gain = 1.0         # a követett sink lineáris erősítése (1.0 = nincs / nem követjük)
        self._sys_pct: int | None = None
        self._sys_index: int | None = None
        self._sub: QProcess | None = None
        self._sys_timer = QTimer(self)
        self._sys_timer.setSingleShot(True)
        self._sys_timer.setInterval(80)
        self._sys_timer.timeout.connect(self._refresh_system_volume)
        try:
            LOG.info("mpv %s · ffmpeg %s", self._mpv.mpv_version, self._mpv.ffmpeg_version)
        except Exception:
            LOG.info("mpv elindult")
        self._mpv.observe_property("time-pos", self._on_pos)
        self._mpv.observe_property("duration", self._on_duration)
        self._mpv.observe_property("metadata", self._on_metadata)
        self._mpv.observe_property("pause", self._on_pause)
        self._mpv.observe_property("idle-active", self._on_pause)
        self._mpv.observe_property("current-ao", self._on_output)
        self._mpv.observe_property("audio-out-params", self._on_output)
        self._mpv.observe_property("audio-params", self._on_output)
        self._mpv.event_callback("end-file")(self._on_end)
        self._mpv.event_callback("file-loaded")(self._on_loaded)
        self._preview_eof.connect(self._finish_preview)

    # ---------- visszahívások (az mpv szálából) ----------
    def _on_pos(self, _name, value) -> None:
        if value is not None and not self._live and self._preview is None:
            self.position_changed.emit(float(value))

    def _on_duration(self, _name, value) -> None:
        if value is not None and not self._live and self._preview is None:  # élő adásnál ez csak a puffer hossza
            self.duration_changed.emit(float(value))

    def _on_metadata(self, _name, value) -> None:
        if self._closed or not self._live:
            return
        title = clean_title((value or {}).get("icy-title"))
        if title != self._live_title:
            self._live_title = title
            self.stream_title.emit(title)

    def _on_pause(self, _name, _value) -> None:
        if not self._closed and not self._hold:  # a betöltés alatti átmeneti szünet nem számít
            self.playing_changed.emit(self.is_playing)

    def _on_output(self, name, value) -> None:
        if not self._closed:
            LOG.debug("Kimenet változott: %s = %s", name, value)
            # csak az újratöltés utáni megnyitás számít: a beállítások átírása közben az mpv egy
            # pillanatra más eszközt is megnyithat
            if (name == "current-ao" and value and self._resume and self._resume_sent
                    and self._mpv.current_ao):
                LOG.info("Az új kimenet megnyílt: %s", value)
                self._resume = None
                self.output_status.emit("")
            self.output_changed.emit()

    def _mpv_log(self, level: str, component: str, message: str) -> None:
        """Az mpv üzenetei: a naplóba, és közben a hangkimenet hibaköreinek figyelése."""
        app_log.mpv_log_handler(level, component, message)
        if (component.startswith("ao") and level in ("error", "warn")
                and "Stream in error state" in message):
            now = time.monotonic()
            self._ao_errors = [t for t in self._ao_errors if now - t < AO_FAIL_WINDOW] + [now]
            if len(self._ao_errors) == AO_FAIL_LIMIT:
                self._ao_failing.emit()

    def _on_ao_failing(self) -> None:
        """A kimenet újra és újra hibára fut. Ha bitstream ment, PCM-re vált (amíg a kimenetet
        újra be nem állítják); különben csak naplóz – az mpv maga próbálkozik tovább."""
        self._ao_errors.clear()
        backend, device, spdif, ac3 = self._output
        if self._closed or self._bitstream_off or not (spdif or ac3):
            LOG.error("A hangkimenet nem nyitható meg (ao=%s, eszköz=%s)", backend, device)
            return
        self._bitstream_off = True
        what = "Dolby Digital (AC3)" if ac3 else "Passthrough"
        LOG.warning("%s: a kimenet nem fogadja a bitstreamet (ao=%s, eszköz=%s), "
                    "átváltás PCM-re", what, backend, device)
        self._apply_output()
        self.bitstream_failed.emit(
            f"{what}: ez a kimenet nem fogadja a bitstreamet, PCM-ként szól tovább. "
            "(ALSA hangrendszerrel és a HDMI-eszközzel válaszd ki.)")

    def _set_mpv_loglevel(self, level: str) -> None:
        if not self._closed:
            try:
                self._mpv.set_loglevel(level)
            except Exception as exc:
                LOG.warning("Az mpv naplószintje nem állítható (%s): %s", level, exc)

    def _on_loaded(self, _event) -> None:
        """A fájl betöltődött: ReplayGain az AC3 módhoz, majd mit talált benne az mpv."""
        if self._closed:
            return
        self._file_loaded = True
        if self._fade[1] and not self._live:
            self._fade_dur = self._current_duration()
            if self._fade_spec() != self._fade_in_chain:
                self._apply_filters()  # az elhalkulás kezdete a szám hosszából számolható
        if self._live:
            self._live_loaded_at = time.monotonic()
            self.stream_state.emit("playing")
        self._pick_preferred_track()
        self._raw_check()
        self._rg_loaded.emit(self._compute_rg())
        self.tracks_changed.emit()
        if not LOG.isEnabledFor(logging.INFO):
            return
        try:
            m = self._mpv
            LOG.info("Betöltve: %s · formátum: %s · hossz: %s mp", m.path, m.file_format, m.duration)
            for t in m.track_list or []:
                if t.get("type") == "audio":
                    LOG.info("  hangsáv #%s: %s · %s csat. · %s Hz%s%s", t.get("id"),
                             t.get("codec"), t.get("demux-channel-count"),
                             t.get("demux-samplerate"),
                             f" · {t['lang']}" if t.get("lang") else "",
                             " · KIVÁLASZTVA" if t.get("selected") else "")
            LOG.info("  kimenet: ao=%s · eszköz=%s · passthrough=%r · szűrők=%s · hangkodek: %s",
                     m.current_ao, m.audio_device, m.audio_spdif, m.af or "nincs",
                     m.audio_codec_name)
        except Exception as exc:  # a naplózás sosem akaszthatja meg a lejátszást
            LOG.debug("A fájl adatai nem olvashatók le: %s", exc)

    def _on_end(self, event) -> None:
        info = event.as_dict()
        reason = info.get("reason", b"")
        if self._live and (reason == b"eof" or (
                reason == b"error" and b"audio output" not in (info.get("file_error") or b""))):
            # az élő adásnak nincs vége: ha mégis véget ér, megszakadt a kapcsolat
            LOG.warning("Megszakadt az adás: %s", info)
            self._resume = None
            if self._hold:
                self._hold = False
                self._mpv.pause = False
            self._stream_lost.emit(self._live_gen)
            return
        if self._preview is not None:
            if reason in (b"eof", b"error"):
                self._preview_eof.emit()
            return
        if reason == b"eof":
            LOG.info("A szám végigért")
            self.track_ended.emit()
        elif reason == b"error":
            # ha a kimenet nem nyílt meg, a fájl jó: a következő szám sem szólalna meg
            bad_file = b"audio output" not in (info.get("file_error") or b"")
            if bad_file:
                self._resume = None  # nincs mit újrapróbálni
            if self._hold and not self._resume:  # be sem töltődött: a szünet ne ragadjon be
                self._hold = False
                self._mpv.pause = False
            if self._resume:
                LOG.warning("A kimenet nem nyílt meg (próbák hátra: %d)", self._retries_left)
                self._switch_failed.emit()  # nem hiba még: újrapróbáljuk
                return
            LOG.error("A fájl nem játszható le: %s", info)
            text = "A fájl nem játszható le." if bad_file else "A hangkimenet nem nyitható meg."
            self._last_error = (text, self._path)
            self.failed.emit(text, bad_file)
        else:
            LOG.debug("A lejátszás véget ért: %s", reason)

    # ---------- vezérlés ----------
    @property
    def is_playing(self) -> bool:
        if self._closed:
            return False
        return not self._mpv.idle_active and not self._mpv.pause

    def position(self) -> float | None:
        """A jelenlegi lejátszási pozíció másodpercben (azonnal, nem a jelből)."""
        if self._closed:
            return None
        try:
            value = self._mpv.time_pos
        except Exception:
            return None
        return float(value) if value is not None else None

    def duration(self) -> float:
        """A szám hossza másodpercben (0, ha még nem ismert, vagy élő adás szól)."""
        if self._closed or self._live:
            return 0.0
        try:
            value = self._mpv.duration
        except Exception:
            return 0.0
        return float(value) if value else 0.0

    @property
    def is_idle(self) -> bool:
        return self._closed or bool(self._mpv.idle_active)

    @property
    def is_live(self) -> bool:
        """Élő adás szól, vagy épp (újra)csatlakozik."""
        return self._live

    @property
    def is_paused(self) -> bool:
        return not self._closed and not self._mpv.idle_active and bool(self._mpv.pause)

    def play(self, path: str) -> None:
        if self._closed:
            return
        self._drop_preview()
        self._end_live()
        self._end_midi()
        if midi.is_midi(path):
            self._midi_path = path
            self._prepare_midi()
            return
        midi_synth.release()
        self._load(path)

    # ---------- MIDI: a FluidSynth élőben adja a hangot az mpv-nek (library/midi_synth.py) ----------
    def set_midi(self, soundfont: str, gain: float) -> None:
        """A MIDI hangkészlete és hangereje. A most szóló MIDI is átvált: a régi hang szól, amíg az új
        készlet betöltődik, és ugyanonnan folytatódik."""
        opts = (soundfont or "", float(gain))
        if opts == self._midi_opts:
            return
        self._midi_opts = opts
        if not self._closed and self._midi_path and not (self._midi_uri and self._mpv.idle_active):
            self._midi_gen += 1  # a régi készlettel készülő hang már nem kell
            self._prepare_midi()

    def _end_midi(self) -> None:
        self._midi_gen += 1
        self._midi_path = self._midi_uri = ""
        self._midi_busy_done()

    def _midi_busy_done(self) -> None:
        shown = self._midi_waiting and not self._midi_busy.isActive()
        self._midi_waiting = False
        self._midi_busy.stop()
        if shown:
            self.output_status.emit("")

    def _prepare_midi(self) -> None:
        """A készlet betöltése háttérszálon: a nagy készlet 1–2 mp, addig se akadjon a felület."""
        gen, path, opts = self._midi_gen, self._midi_path, self._midi_opts
        LOG.info("MIDI előkészítése: %s (%s)", path, opts[0] or "alapértelmezett készlet")
        self._midi_waiting = True
        self._midi_busy.start()

        def work() -> None:
            try:
                uri, err = midi_synth.prepare(path, *opts), ""
            except midi.MidiError as exc:
                uri, err = "", str(exc)
            try:
                self._midi_ready.emit(gen, path, uri, err)
            except RuntimeError:
                pass  # közben kilépett a program

        threading.Thread(target=work, daemon=True).start()

    def _on_midi_ready(self, gen: int, path: str, uri: str, err: str) -> None:
        if self._closed or gen != self._midi_gen:
            return  # közben másik szám indult, vagy megállították
        self._midi_busy_done()
        if self._midi_uri:
            self._switch_midi(uri, err)
            return
        if err:
            LOG.error("A MIDI nem játszható le (%s): %s", path, err)
            self._path, self._last_error = path, (err, path)
            self.failed.emit(err, True)
            return
        self._midi_uri = uri
        self._load(uri)
        self._path = path  # hibaüzenetben a fájl neve kell, nem az URI
        self.midi_loaded.emit(uri)

    def _switch_midi(self, uri: str, err: str) -> None:
        """Szóló MIDI másik hangszerkészlettel: ugyanonnan folytatja, a szünet is megmarad."""
        if err:
            LOG.error("A hangszerkészlet-váltás nem sikerült: %s", err)
            self.midi_switch_failed.emit(err)
            return
        if self._mpv.idle_active and not self._resume:
            return  # közben véget ért a szám
        pos = self._resume[1] if self._resume else self.position() or 0.0
        self._midi_uri = uri
        self._resume, self._resume_sent = (uri, pos), False
        self._retries_left = SWITCH_RETRIES.get(self._output[0], SWITCH_RETRIES["default"])
        self._load_resume()
        self._watch_output()
        self.midi_loaded.emit(uri)

    def play_stream(self, url: str) -> None:
        """Élő adás indítása. Ha megszakad, magától újracsatlakozik (LIVE_DELAYS)."""
        if self._closed:
            return
        self._drop_preview()
        self._end_live()
        self._end_midi()
        midi_synth.release()
        self._live, self._live_attempts, self._live_loaded_at = True, 0, 0.0
        self.stream_state.emit("connecting")
        self._load(url)

    def _end_live(self) -> None:
        self._live_gen += 1
        self._live, self._live_title = False, ""
        self._live_timer.stop()

    def _on_stream_lost(self, gen: int) -> None:
        if self._closed or not self._live or gen != self._live_gen or self._live_timer.isActive():
            return
        if self._live_loaded_at and time.monotonic() - self._live_loaded_at > LIVE_STABLE:
            self._live_attempts = 0
        limit = len(LIVE_DELAYS) if self._live_loaded_at else LIVE_FIRST_TRIES
        if self._live_attempts >= limit:
            text = "Az adás nem érhető el."
            LOG.error("%s (%s)", text, self._path)
            self._last_error = (text, self._path)
            self._end_live()
            self.stream_failed.emit(text)
            return
        delay = LIVE_DELAYS[self._live_attempts]
        self._live_attempts += 1
        LOG.info("Újracsatlakozás %s mp múlva (%d/%d)", delay, self._live_attempts, limit)
        self.stream_state.emit("reconnecting")
        self._live_timer.start(int(delay * 1000))

    def _reconnect(self) -> None:
        if not self._closed and self._live:
            self._load(self._path)

    def _load(self, path: str) -> None:
        LOG.info("Lejátszás: %s", path)
        self._path, self._last_error = path, ("", "")
        # új szám: a függőben lévő újrapróbálás érvénytelen. Az indítást ugyanúgy felügyeljük, mint a
        # kimenetváltást, mert foglalt eszköznél az mpv akár egy percig némán áll
        self._resume, self._resume_sent, self._file_loaded = (path, 0.0), True, False
        self._failed_resume = None
        self._retries_left = SWITCH_RETRIES.get(self._output[0], SWITCH_RETRIES["default"])
        self._hold = self._raw_possible()
        self._mpv.pause = self._hold
        self._fade_dur = None  # az előző szám elhalkulása nem érvényes; a hossz betöltéskor derül ki
        if self._fade_spec() != self._fade_in_chain:
            self._chain_stale = True
        self._refresh_chain()
        self._mpv.play(path)
        self._watch_output()

    def toggle_pause(self) -> None:
        if not self._closed and not self._mpv.idle_active:
            self._mpv.pause = not self._mpv.pause

    def stop(self) -> None:
        if not self._closed:
            self._drop_preview()
            self._end_live()
            self._end_midi()
            midi_synth.release()
            self._resume = None
            self._mpv.stop()

    def seek(self, seconds: float) -> None:
        if not self._closed and not self._mpv.idle_active:
            self._mpv.seek(seconds, reference="absolute")
            self.seeked.emit(seconds)

    # ---------- nyers bitstream: biztonsági szünet ----------
    # Ha a szám kodekje szerepel a passthrough-listában (pl. AC3), változatlanul megy a soundbarra,
    # AC3-kódolás mellett is: ilyenkor a program hangereje, az EQ és a kiegyenlítés sem hat rá.
    # Ez csak a betöltés után derül ki, ezért addig szünetben tartjuk, hogy ne szólaljon meg.
    def _raw_possible(self) -> bool:
        """Előfordulhat-e, hogy egy szám nyersen megy ki, és kell-e miatta biztonsági szünet."""
        return bool(self._safe_switch and not (self.external_volume and self._trim >= 1)
                    and not self._bitstream_off
                    and self._output[0] == "alsa" and self._out_args and self._out_args[2])

    def _is_raw_codec(self, codec: str) -> bool:
        spdif = self._out_args[2].split(",") if self._out_args else []
        return codec in spdif or (codec == "dts" and "dts-hd" in spdif)

    def _raw_check(self) -> None:
        """A fájl betöltődött (vagy sávot váltott): nyers bitstreamnél szünet marad, különben indul.

        Egymást követő nyers számoknál csak az elsőnél áll meg."""
        held, self._hold = self._hold, False
        track = next((t for t in self.audio_tracks() if t["selected"]), None)
        raw = bool(track and self._raw_possible() and self._is_raw_codec(track["codec"]))
        stop = raw and not self._raw_announced
        self._raw_announced = raw
        if stop:
            self._mpv.pause = True
            LOG.info("Biztonsági szünet: nyers bitstream (%s)", track["codec"])
            self.playing_changed.emit(False)
            self.safety_pause.emit(
                f"{track['codec'].upper()} nyersen megy a soundbarra: a program hangereje nem hat rá. "
                "Állítsd be a hangerőt a soundbaron, majd folytasd (▶).")
        elif held:
            self._mpv.pause = False

    def set_volume(self, percent: int) -> None:
        self.volume = percent
        if not self._closed:
            self._sync_mpv_volume()
            self._push_volume()

    @property
    def _own_volume(self) -> bool:
        """A hangerőt (csúszka, rendszerhangerő, ReplayGain) a lánc `@vol` szűrője végzi, nem az mpv."""
        return self._multi or (self._ac3 and not self._bitstream_off)

    def _sync_mpv_volume(self) -> None:
        """Az mpv saját hangereje és ReplayGain-je csak akkor hat, ha a `@vol` nem: együtt kétszer
        halkítanának (AC3 módban a stereo PCM-et is)."""
        own, mode = self._own_volume, self._norm[0]
        self._mpv.volume = 100 if own else self._effective_percent()
        self._mpv.replaygain = mode if mode in ("track", "album") and not own else "no"

    def set_muted(self, muted: bool) -> None:
        self._muted = muted
        if not self._closed:
            self._mpv.mute = muted and not self.external_volume
            self._push_volume()

    @property
    def muted(self) -> bool:
        return self._muted

    def set_external_volume(self, on: bool) -> None:
        """A soundbar szintje a felső határ: a program saját hangereje, korlátja, némítása és a
        követett rendszerhangerő helyett a `set_trim` halkítása hat (a kiegyenlítés és az EQ marad)."""
        if on == self.external_volume or self._closed:
            return
        LOG.info("Hangerő: %s", "a soundbar szintjéhez igazodik" if on else "a program szabályozza")
        self.external_volume = on
        self._update_system_follow()
        self.set_muted(self._muted)
        self.set_volume(self.volume)
        self.output_changed.emit()

    def set_trim(self, level: float, muted: bool = False) -> None:
        """Halkítás a soundbar hangerejéhez képest (csúszkaállásként, 0..1), mert a soundbar a
        hálózatról nem állítható. Csak `external_volume` mellett hat."""
        level = max(0.0, min(level, 1.0))
        if (level, muted) != (self._trim, self._trim_muted):
            self._trim, self._trim_muted = level, muted
            self.set_volume(self.volume)

    @property
    def output_kind(self) -> str:
        """Mi megy most a kimenetre: pcm · encoded (mi kódoljuk AC3-má) · raw (a fájl nyers
        bitstreamje) · üres, ha semmi."""
        if self._closed:
            return ""
        try:
            out = str((self._mpv.audio_out_params or {}).get("format") or "")
            source = str((self._mpv.audio_params or {}).get("format") or "")
        except Exception:
            return ""
        if not out.startswith("spdif-"):
            return "pcm" if out else ""
        return "raw" if source.startswith("spdif-") else "encoded"

    def software_level(self) -> float:
        """A program mostani halkítása csúszkaállásként (0..1): csúszka × korlát × rendszerhangerő."""
        return self._effective_percent() / 100 * min(self._sys_gain, 1.0) ** (1 / 3)

    def _volume_gain(self) -> float:
        """A csúszka értéke lineáris erősítésként (köbös görbe, mint az mpv saját hangerejénél)."""
        if self._muted and not self.external_volume:
            return 0.0
        rg = self._rg_gain if self._own_volume else 1.0
        return (max(self._effective_percent(), 0) / 100) ** 3 * self._sys_gain * rg

    @property
    def _cap_active(self) -> bool:
        """A hangerőkorlát csak a közvetlen (ALSA) kimeneten hat: a Linux hangrendszerén át a
        rendszer hangereje szabályoz. Ha az ALSA helyett csak ideiglenesen (tartalékként) szól a
        hangrendszer, a korlát marad, hogy a váltástól ne legyen hirtelen hangos."""
        return self._output[0] == "alsa" or bool(self._fallback_reason)

    @property
    def cap(self) -> int:
        """A most érvényes hangerőkorlát (100, ha nem hat)."""
        return self._cap if self._cap_active else 100

    def _effective_percent(self) -> float:
        """A csúszka értéke a hangerőkorláttal: 100%-nál is legfeljebb a korlát szerinti szint."""
        if self.external_volume:
            return 0.0 if self._trim_muted else 100.0 * self._trim
        return self.volume * self.cap / 100

    # ---------- a rendszerhangerő követése (AC3 mód) ----------
    # A bitstream megkerüli a PipeWire-t, ezért a sink hangereje rá nem hatna. AC3 módban a
    # program maga alkalmazza (mint a Windows-on a Xonar Dolby Digital Live), és követi a változást.
    def set_follow_system_volume(self, on: bool) -> None:
        self._follow_system = on
        self._update_system_follow()

    def _update_system_follow(self) -> None:
        backend, device = self._output[0], self._output[1]
        active = (self._follow_system and not self.external_volume and self._own_volume
                  and backend == "alsa" and shutil.which("pactl") is not None)
        sink = self._sink_for_alsa(device) if active else None
        self._sys_index = sink["index"] if sink else None
        if sink is None:
            self._stop_follow()
            return
        LOG.info("Rendszerhangerő követése: %s (%d%%)", sink["name"], sink["pct"])
        self._set_system_gain(sink)
        if self._sub is None:
            self._sub = QProcess(self)
            self._sub.readyReadStandardOutput.connect(self._on_sub_output)
            self._sub.start("pactl", ["subscribe"])

    def _stop_follow(self) -> None:
        if self._sub is not None:
            self._sub.readyReadStandardOutput.disconnect()
            self._sub.kill()
            self._sub = None
        had = self._sys_gain != 1.0
        self._sys_gain, self._sys_pct = 1.0, None
        if had:
            self._push_volume()

    def _on_sub_output(self) -> None:
        if self._sub is None:
            return
        data = bytes(self._sub.readAllStandardOutput()).decode(errors="replace")
        if f"sink #{self._sys_index}" in data:
            self._sys_timer.start()  # sűrű események (csúszkahúzás): összevonva frissítünk

    def _refresh_system_volume(self) -> None:
        sink = self._sink_for_alsa(self._output[1]) if self._sub is not None else None
        if sink:
            self._set_system_gain(sink)

    def _set_system_gain(self, sink: dict) -> None:
        self._sys_pct = sink["pct"]
        gain = 0.0 if sink["mute"] else sink["gain"]
        if abs(gain - self._sys_gain) > 1e-6:
            LOG.debug("A rendszerhangerő változott: %d%%%s", sink["pct"], " (némítva)" if sink["mute"] else "")
            self._sys_gain = gain
            self._push_volume()
            self.output_changed.emit()

    def _sink_for_alsa(self, device: str) -> dict | None:
        """Az ALSA-eszközhöz (pl. alsa/hdmi:CARD=Generic,DEV=2) tartozó PipeWire-sink hangereje."""
        paths = hw_paths(device, self.audio_devices())
        if not paths:
            return None
        try:
            out = subprocess.run(["pactl", "--format=json", "list", "sinks"], capture_output=True,
                                 text=True, timeout=2, check=False).stdout
            for sink in json.loads(out):
                if sink.get("properties", {}).get("api.alsa.path") in paths:
                    values = [c.get("value", 65536) for c in sink.get("volume", {}).values()]
                    level = (max(values) / 65536) if values else 1.0
                    return {"name": sink["name"], "index": sink["index"], "mute": bool(sink.get("mute")),
                            "gain": level ** 3, "pct": round(level * 100)}
        except (OSError, subprocess.SubprocessError, ValueError, KeyError) as exc:
            LOG.debug("A rendszerhangerő nem olvasható le: %s", exc)
        return None

    def _push_volume(self) -> None:
        """Közvetlen (AC3 / többcsatornás PCM) módban a hangerő a lánc `@vol` szűrőjén át érvényesül (futás közben, újraépítés nélkül)."""
        if not self._own_volume:
            return
        try:
            self._mpv.command("af-command", "vol", "volume", f"{self._volume_gain():.5f}", "volume@v")
            self._chain_stale = True
        except Exception:
            LOG.debug("A @vol szűrő nem érhető el, a lánc újraépítése")
            self._apply_filters()  # a szűrő még nincs a láncban (pl. nem szól semmi): újraépítés

    # ---------- hangsávok (pl. MKA: DTS 5.1 és FLAC 2.0 egy fájlban) ----------
    def audio_tracks(self) -> list[dict]:
        """A betöltött fájl hangsávjai: {id, codec, channels, layout, rate, lang, title, selected}."""
        if self._closed:
            return []
        try:
            tracks = self._mpv.track_list or []
        except Exception:
            return []
        layouts = {1: "1.0", 2: "2.0", 3: "2.1", 4: "4.0", 5: "5.0", 6: "5.1", 7: "6.1", 8: "7.1"}
        out = []
        for t in tracks:
            if t.get("type") != "audio":
                continue
            ch = t.get("demux-channel-count") or 0
            out.append({"id": t.get("id"), "codec": str(t.get("codec") or "?"), "channels": ch,
                        "layout": layouts.get(ch, f"{ch} csat." if ch else ""),
                        "rate": t.get("demux-samplerate"), "lang": t.get("lang") or "",
                        "title": t.get("title") or "", "selected": bool(t.get("selected"))})
        return out

    def set_audio_track(self, track_id: int) -> None:
        """Hangsáv váltása lejátszás közben (az mpv újraépíti a dekódert és a kimenetet)."""
        if self._closed:
            return
        LOG.info("Hangsáv váltása: #%s", track_id)
        try:
            if self._raw_possible() and not self._mpv.pause:
                self._hold = True  # a váltás alatt szünet, hogy nyers sáv ne szólaljon meg azonnal
                self._mpv.pause = True
            self._refresh_chain()
            self._mpv.aid = track_id
            self._raw_check()
        except Exception as exc:
            LOG.warning("A hangsáv nem váltható (#%s): %s", track_id, exc)
            if self._hold:
                self._hold = False
                self._mpv.pause = False
            return
        self.tracks_changed.emit()

    def set_track_preference(self, pref: str) -> None:
        """Melyik hangsávot válassza többsávos fájlnál: auto | multi | stereo (a következő fájltól)."""
        self._track_pref = pref if pref in ("auto", "multi", "stereo") else "auto"

    def set_next_track(self, track_id: int | None) -> None:
        """A következőként betöltött fájlnál erre a hangsávra váltson (egyszer), a beállítás helyett."""
        self._next_aid = track_id

    def _pick_preferred_track(self) -> None:
        if self._next_aid is not None:
            aid, self._next_aid = self._next_aid, None
            if any(t["id"] == aid for t in self.audio_tracks()):
                LOG.info("Kért hangsáv: #%s", aid)
                try:
                    self._mpv.aid = aid
                except Exception as exc:
                    LOG.warning("A kért hangsáv nem választható: %s", exc)
                return
        if self._track_pref == "auto":
            return
        tracks = [t for t in self.audio_tracks() if t["channels"]]
        if len(tracks) < 2:
            return
        want = (max if self._track_pref == "multi" else min)(tracks, key=lambda t: t["channels"])
        current = next((t for t in tracks if t["selected"]), None)
        if current and current["id"] != want["id"] and current["channels"] != want["channels"]:
            LOG.info("Előnyben részesített hangsáv (%s): #%s %s %s", self._track_pref, want["id"],
                     want["codec"], want["layout"])
            try:
                self._mpv.aid = want["id"]
            except Exception as exc:
                LOG.warning("Az előnyben részesített hangsáv nem választható: %s", exc)

    # ---------- Fade In / Fade Out ----------
    def set_fade(self, fade_in: float, fade_out: float) -> None:
        """A szám eleje felerősödik, a vége elhalkul (mp, 0: nincs). A most szóló számra is hat:
        a felerősítés csak az elején számít, az elhalkulás a végén."""
        fade = (max(0.0, float(fade_in)), max(0.0, float(fade_out)))
        if fade == self._fade:
            return
        self._fade = fade
        LOG.info("Fade In: %.1f mp · Fade Out: %.1f mp", *fade)
        if self._closed:
            return
        if self._file_loaded and not self._live:
            self._fade_dur = self._current_duration() if fade[1] else None
            self._apply_filters()
        else:
            self._chain_stale = True

    # ---------- próbahang: a fade kipróbálása a mentés előtti értékekkel ----------
    @property
    def previewing(self) -> bool:
        return self._preview is not None

    def start_preview(self, path: str, fade_in: float, fade_out: float) -> None:
        """A próbahang a megadott fade-del szól; utána a korábbi szám ugyanonnan folytatódik
        (ha szünetelt, szünetben marad), rádiónál az adás indul újra."""
        if self._closed:
            return
        if self._preview is None:
            back = {"fade": self._fade, "path": "", "pos": 0.0, "paused": bool(self._mpv.pause), "live": ""}
            if self._live:
                back["live"] = self._path
            elif not self._mpv.idle_active and self._path:
                back["path"] = self._path
                back["pos"] = float(self._mpv.time_pos or 0.0)
            self._preview = back
            LOG.info("Fade próbahang: %s (vissza: %s)", path, back["live"] or back["path"] or "semmi")
        self._end_live()
        self._fade = (max(0.0, float(fade_in)), max(0.0, float(fade_out)))
        self._load(path)

    def stop_preview(self) -> None:
        if self._preview is not None:
            self._finish_preview()

    def _drop_preview(self) -> None:
        """Közben másik lejátszás indult: nincs mit visszaállítani, csak a beállított fade."""
        if self._preview is not None:
            self._fade = self._preview["fade"]
            self._preview = None
            self.preview_finished.emit()

    def _finish_preview(self) -> None:
        back, self._preview = self._preview, None
        if back is None or self._closed:
            return
        self._fade = back["fade"]
        self._fade_dur = None
        if back["live"]:
            self.play_stream(back["live"])
        elif back["path"]:
            self._path = back["path"]
            self._mpv.pause = back["paused"]
            self._resume = (back["path"], back["pos"])
            self._chain_stale = True
            self._load_resume()
        else:
            self._mpv.stop()
        self.preview_finished.emit()

    def _current_duration(self) -> float | None:
        try:
            dur = float(self._mpv.duration or 0)
        except (TypeError, ValueError, AttributeError):
            return None
        return dur if dur > 0 else None

    def _fade_spec(self) -> str:
        """`afade` szűrők a szám idejéhez kötve: tekerés után is a szám elején/végén hatnak. Nyers
        bitstreamnél az mpv magától kihagyja őket (a passthrough nem sérül). Élő adásnál nincs."""
        fade_in, fade_out = self._fade
        if self._live or not (fade_in or fade_out):
            return ""
        dur = self._fade_dur if fade_out else None
        if dur and fade_in + fade_out > dur:  # rövid szám: arányosan rövidebb felerősítés/elhalkulás
            ratio = dur / (fade_in + fade_out)
            fade_in, fade_out = fade_in * ratio, fade_out * ratio
        parts = []
        if fade_in:
            parts.append(f"afade@fin=t=in:st=0:d={fade_in:.3f}:curve=qsin")
        if fade_out and dur:
            parts.append(f"afade@fout=t=out:st={dur - fade_out:.3f}:d={fade_out:.3f}:curve=qsin")
        return f"@fade:lavfi=[{','.join(parts)}]" if parts else ""

    # ---------- hangerő-kiegyenlítés és biztonság ----------
    def set_normalization(self, mode: str, target: float = -18.0, rg_preamp: float = 0.0) -> None:
        """mode: off | track | album (ReplayGain) | auto (menet közbeni hangosságnormalizálás)."""
        self._norm = (mode, float(target), float(rg_preamp))
        LOG.info("Hangerő-kiegyenlítés: %s (cél: %.0f LUFS, ReplayGain előerősítés: %+.1f dB)",
                 mode, target, rg_preamp)
        if self._closed:
            return
        self._sync_mpv_volume()
        for name, value in (("replaygain_preamp", float(rg_preamp)), ("replaygain_clip", False)):
            try:
                setattr(self._mpv, name, value)
            except Exception as exc:
                LOG.warning("Az mpv nem fogadta el: %s = %r (%s)", name, value, exc)
        self._set_rg_gain(self._compute_rg())
        self._apply_filters()

    def set_max_volume(self, percent: int) -> None:
        """Hangerőkorlát (10–100): a csúszka legnagyobb állásán is csak ekkora a tényleges hangerő
        (csak ALSA-kimeneten, lásd `_cap_active`)."""
        self._cap = max(10, min(int(percent), 100))
        self.set_volume(self.volume)

    def set_safe_switch(self, on: bool) -> None:
        self._safe_switch = on

    def _compute_rg(self) -> float:
        """A kiválasztott hangsáv ReplayGain-erősítése lineárisan (a csúcs szerint vágásvédve).
        Az mpv saját ReplayGain-je a bitstreamre nem hat, ezért AC3 módban mi alkalmazzuk."""
        mode, _target, preamp = self._norm
        if mode not in ("track", "album") or self._closed:
            return 1.0
        try:
            track = next((t for t in self._mpv.track_list
                          if t.get("type") == "audio" and t.get("selected")), None)
        except Exception:
            return 1.0
        if not track:
            return 1.0
        gain = track.get(f"replaygain-{mode}-gain")
        peak = track.get(f"replaygain-{mode}-peak")
        if gain is None:  # albumnál hiányzó album-adat: a szám adata
            gain, peak = track.get("replaygain-track-gain"), track.get("replaygain-track-peak")
        if gain is None:
            return 1.0
        lin = 10 ** ((gain + preamp) / 20)
        return min(lin, 1 / peak) if peak else lin

    def _set_rg_gain(self, gain: float) -> None:
        if abs(gain - self._rg_gain) > 1e-6:
            LOG.debug("ReplayGain-erősítés: %.3f", gain)
            self._rg_gain = gain
            self._push_volume()

    def set_equalizer(self, gains: list[float] | None, preamp: float = 0.0) -> None:
        """Hangszínszabályzó: sávonkénti erősítés dB-ben (None = kikapcsolva).

        A lánc egyszer épül fel (minden sáv külön elnevezett lavfi-szűrő), utána a csúszka csak a
        megváltozott sávok erősítését írja át futás közben (`af-command`): így nincs kihagyás.
        Újraépítés csak be- és kikapcsoláskor kell.
        """
        if self._closed:
            return
        LOG.debug("Equalizer: %s (előerősítő: %s dB)", "ki" if gains is None else gains, preamp)
        old = self._eq_state
        new = (list(gains), float(preamp)) if gains is not None else None
        self._eq_state = new
        if old is not None and new is not None and self._eq_in_chain:
            try:
                self._eq_update(old, new)
                return
            except Exception as exc:  # pl. még nincs a láncban: újraépítés
                LOG.debug("Az EQ-sáv nem módosítható futás közben (%s), a lánc újraépítése", exc)
        self._apply_filters()

    def _eq_update(self, old, new) -> None:
        """Csak a megváltozott sávok / előerősítő átírása a futó láncban."""
        self._chain_stale = True
        for i, (o, n) in enumerate(zip(old[0], new[0])):
            if o != n:
                self._mpv.command("af-command", "eq", "g", f"{n:.2f}", f"equalizer@b{i}")
        if old[1] != new[1]:
            self._mpv.command("af-command", "eq", "volume", f"{10 ** (new[1] / 20):.6f}", "volume@pre")

    def _eq_spec(self) -> str:
        """Az EQ szűrőlánca; mindig mind a 12 sáv benne van (0 dB-esek is), hogy később átírhatók legyenek."""
        if self._eq_state is None:
            return ""
        gains, pre = self._eq_state
        parts = [f"volume@pre={10 ** (pre / 20):.6f}"]
        parts += [f"equalizer@b{i}=f={freq}:width_type=o:w=1:g={g:.2f}"
                  for i, (freq, g) in enumerate(zip(EQ_BANDS, gains))]
        return f"@eq:lavfi=[{','.join(parts)}]"

    def _refresh_chain(self) -> None:
        """Új szám vagy hangsáv előtt: az mpv az `af` értékéből építi újra a láncot, ezért a menet
        közben átírt hangerőt és EQ-t előbb beleírjuk – különben a régi, akár jóval hangosabb szólna."""
        if self._chain_stale:
            self._apply_filters()

    def _apply_filters(self) -> None:
        """Az mpv `af` szűrőlánca: equalizer, utána (ha be van kapcsolva) AC3-kódoló.

        A kódoló a végén áll, így az equalizer AC3 módban is érvényesül."""
        ac3 = self._ac3 and not self._bitstream_off
        # AC3 módban a hangerőt a kódoló előtt egy szűrő végzi (a kész bitstreamet már nem lehet
        # skálázni); a @vol címke miatt csúszkamozgatáskor nem kell újraépíteni a láncot
        vol = f"@vol:lavfi=[volume@v={self._volume_gain():.5f}]" if self._own_volume else ""
        mode, target, _pre = self._norm
        # menet közbeni hangosságnormalizálás (EBU R128); a loudnorm 192 kHz-et kér, ezért vissza 48-ra
        norm = (f"lavfi=[loudnorm=I={target:g}:LRA=11:TP=-1.5,aresample=48000]"
                if mode == "auto" else "")
        eq = self._eq_spec()
        self._eq_in_chain = bool(eq)
        fade = self._fade_spec()
        self._fade_in_chain = fade
        # az EQ a normalizálás után fut: különben a loudnorm visszaemelné az előerősítő halkítását;
        # a fade is utána, hogy a loudnorm ne emelje vissza az elhalkulást
        chain = ",".join(f for f in (norm, eq, fade, vol, AC3_ENCODER if ac3 else "") if f)
        self._chain_stale = False
        try:
            self._mpv.af = chain
        except Exception as exc:  # a szűrő hibája ne állítsa meg a lejátszást
            LOG.warning("A hangszűrők nem állíthatók be (%r): %s", chain, exc)

    # ---------- audio kimenet ----------
    def audio_devices(self) -> list[dict]:
        """Az mpv által ismert kimeneti eszközök: {'name': 'pipewire/…', 'description': '…'}."""
        if self._closed:
            return []
        try:
            return [dict(d) for d in self._mpv.audio_device_list]
        except Exception:
            return []

    def set_audio_output(self, backend: str = "auto", device: str = "auto", spdif: str = "",
                         ac3: bool = False, multi: bool = False, reason: str = "") -> None:
        """Kimenet: backend (auto/pipewire/pulse/alsa), eszköz (mpv-név), passthrough-kodekek,
        és Dolby Digital (AC3) kódolás a többcsatornás hanghoz.

        Passthrough és AC3 együtt is mehet: a felsorolt kodekek (pl. AC3, E-AC3) változatlanul
        mennek át, a többi 3+ csatornás hang (DTS, többcsatornás PCM/FLAC) AC3-má kódolva.
        multi: a többcsatornás hang tömörítetlen 5.1 / 7.1 PCM-ként megy (csak ALSA); ilyenkor nincs
        AC3-kódolás, és a csatornakiosztást kifejezetten kérjük, mert az mpv magától stereóra keverne.
        reason: ha ez csak tartalék kimenet, miért kell (a naplóba).
        Lejátszás közben is érvényes; az mpv újraindítja a hangkimenetet.
        """
        if self._closed:
            return
        LOG.info("Audio kimenet beállítása: hangrendszer=%s · eszköz=%s · passthrough=%r · AC3=%s · "
                 "többcsatornás PCM=%s", backend, device, spdif, "be" if ac3 else "ki", "be" if multi else "ki")
        self._output = (backend, device or "auto", spdif, ac3)
        self._multi_wanted = multi
        self._fallback_reason = reason
        self._bitstream_off = False  # új beállítás: újra megpróbálja
        self._ao_errors.clear()
        self._apply_output()
        self.set_volume(self.volume)  # a hangerőkorlát a kimenet fajtájától függ

    def _apply_output(self) -> None:
        backend, device, spdif, ac3 = self._output
        if self._bitstream_off:
            spdif, ac3 = "", False
        multi = self._multi_wanted and backend == "alsa"
        ac3 = ac3 and not multi
        was_own = self._own_volume
        self._ac3, self._multi = ac3, multi
        args = (backend, device or "auto", spdif, ac3, multi)
        changed = self._out_args is not None and args != self._out_args
        self._out_args = args
        # a szóló szám helyét még az átállítás ELŐTT megjegyezzük: ha az új kimenet nem nyílik
        # meg, az mpv azonnal hibával zárja a számot, és innen folytatjuk az újrapróbálásnál
        reload = changed and self._remember_position(backend)
        # a két hangerő átadásánál előbb az új halkít, csak utána szűnik meg a régi
        if was_own and not self._own_volume:
            self._sync_mpv_volume()
            self._apply_filters()
        else:
            self._apply_filters()
            self._sync_mpv_volume()
        target = [("ao", "" if backend == "auto" else backend), ("audio_device", device)]
        if backend == "alsa":  # előbb az eszköz: különben az ALSA alapértelmezett kimenete is megnyílna
            target.reverse()
        for name, value in (("audio_channels", "7.1,5.1,stereo" if multi else "auto-safe"),
                            *target, ("audio_spdif", spdif)):
            try:
                setattr(self._mpv, name, value)
            except Exception as exc:
                LOG.warning("Az mpv nem fogadta el: %s = %r (%s)", name, value, exc)
        try:
            if reload:
                # a dekódert (PCM / passthrough) az mpv csak fájlmegnyitáskor választja ki, ezért
                # kimenetváltás után a számot ugyanarról a pontról újratöltjük
                self._raw_announced = False  # másik kimenet: a nyers bitstream előtt újra szünet kell
                self._load_resume()
                self._watch_output()
                if (self._safe_switch and not (self.external_volume and self._trim >= 1) and spdif and not ac3
                        and backend == "alsa"):
                    # nyers bitstream (passthrough): a hangerőt csak a soundbar szabályozza, ezért
                    # szünet, hogy előbb le lehessen venni a hangerőt
                    self._hold = False
                    self._mpv.pause = True
                    self.playing_changed.emit(False)
                    LOG.info("Biztonsági szünet: bitstream (passthrough) kimenetre váltás")
                    self.safety_pause.emit("Passthrough: a lejátszás szünetel. Állítsd be a "
                                           "hangerőt a soundbaron, majd folytasd (▶).")
            else:
                self._mpv.command("ao-reload")  # egy korábbi sikertelen megnyitás után is újrapróbálja
        except Exception as exc:
            LOG.warning("A kimenet újranyitása nem sikerült: %s", exc)
        self._update_system_follow()

    def _remember_position(self, backend: str) -> bool:
        """Szóló szám esetén eltárolja (fájl, pozíció)-t az újratöltéshez. Igaz, ha van mit újratölteni."""
        try:
            if self._mpv.idle_active:
                return False
            path, pos = self._mpv.path, self._mpv.time_pos
        except Exception:
            return False
        if not path:
            return False
        if self._live:  # élő adásban nincs hová visszatekerni
            pos = 0.0
        LOG.info("Kimenetváltás: a szám újratöltése a(z) %.1f. másodpercnél", pos or 0.0)
        self._resume, self._resume_sent = (path, pos or 0.0), False
        self._retries_left = SWITCH_RETRIES.get(backend, SWITCH_RETRIES["default"])
        return True

    def reload_if_playing(self, paths: set[str]) -> bool:
        """Ha a szóló fájl a megadottak között van, újratölti ugyanarról a pozícióról. Címkeírás
        után kell: az ID3-blokk méretének változása eltolja a hangadatot, és a megnyitott fájlt
        olvasó mpv „Header missing” hibával elakadna."""
        try:
            if self._closed or self._live or self._mpv.idle_active or self._mpv.path not in paths:
                return False
        except Exception:
            return False
        if not self._remember_position(self._output[0]):
            return False
        self._load_resume()
        self._watch_output()
        return True

    def _load_resume(self) -> None:
        if self._closed or not self._resume:
            return
        path, pos = self._resume
        options = f"start={pos:.3f}" if pos else ""
        self._refresh_chain()
        if self._raw_possible() and not self._mpv.pause:
            self._hold = True
            self._mpv.pause = True
        self._resume_sent, self._file_loaded = True, False
        self._mpv.command("loadfile", midi_synth.reopen(path), "replace", -1, options)

    def _schedule_retry(self) -> None:
        """(főszál) A kimenet megnyitása elbukott: rövid várakozás után újra, ha van még próba."""
        if self._closed or not self._resume or self._retry_pending:
            return
        if self._retries_left <= 0:
            LOG.error("Az új kimenet a próbák után sem nyílt meg")
            self._failed_resume, self._resume = self._resume, None
            self.output_status.emit("")
            self.output_failed.emit()
            return
        self._retries_left -= 1
        total = SWITCH_RETRIES.get(self._output[0], SWITCH_RETRIES["default"])
        self.output_status.emit(
            f"A kimenet foglalt vagy nem érhető el, újrapróbálom ({total - self._retries_left}/{total})…")
        self._retry_pending = True
        if self._output[0] == "alsa":
            self._release_idle_sinks()  # ne kelljen kivárni a PipeWire tétlenségi időzítőjét
        QTimer.singleShot(SWITCH_RETRY_DELAY, self._retry_open)

    @staticmethod
    def _release_idle_sinks() -> None:
        """A PipeWire/PulseAudio tétlen (IDLE) kimeneteit azonnal felfüggeszti, így az ALSA megkapja
        az eszközt. Futó (RUNNING) kimenethez nem nyúl; ha nincs `pactl`, nem csinál semmit."""
        pactl = shutil.which("pactl")
        if not pactl:
            return
        try:
            out = subprocess.run([pactl, "list", "short", "sinks"], capture_output=True,
                                 text=True, timeout=2, check=False).stdout
            for line in out.splitlines():
                cols = line.split("\t")
                if len(cols) >= 5 and cols[4] == "IDLE":
                    subprocess.run([pactl, "suspend-sink", cols[1], "1"], timeout=2, check=False,
                                   capture_output=True)
                    LOG.info("Tétlen kimenet felfüggesztve az ALSA-hoz: %s", cols[1])
        except (OSError, subprocess.SubprocessError) as exc:
            LOG.debug("A tétlen kimenetek felfüggesztése nem sikerült: %s", exc)

    def _watch_output(self) -> None:
        """Felügyelet: az mpv foglalt eszköznél néha hiba nélkül „beragad” (PCM-re visszaesik, de
        nem nyitja újra a kimenetet), ezért hibajel nélkül is újrapróbáljuk, ha nem nyílt meg."""
        self._watch_timer.start()

    def _check_output_opened(self) -> None:
        if self._closed or not self._resume or self._retry_pending:
            return
        try:
            opened = bool(self._mpv.current_ao)
        except Exception:
            opened = False
        if opened:
            LOG.info("Az új kimenet megnyílt: %s", self._mpv.current_ao)
            self._resume = None
            self.output_status.emit("")
        elif not self._file_loaded:
            self._watch_output()  # a fájl még töltődik (pl. felpörgő lemez): a kimenet nem hibás
        else:
            LOG.warning("Az új kimenet %d mp után sem nyílt meg, újrapróbálás", SWITCH_WATCH // 1000)
            self._schedule_retry()

    def resume_after_failure(self) -> None:
        """Sikertelen kimenetváltás után (a kimenet már visszaállítva) folytatja a számot onnan, ahol tartott."""
        if self._closed or not self._failed_resume:
            return
        path, pos = self._failed_resume
        self._failed_resume = None
        LOG.info("Folytatás a(z) %.1f. másodperctől a visszaállított kimeneten", pos)
        self._hold = self._raw_possible()
        self._mpv.pause = self._hold
        self._refresh_chain()
        self._mpv.command("loadfile", midi_synth.reopen(path), "replace", -1, f"start={pos:.3f}" if pos else "")

    def retry_failed_output(self) -> None:
        """Sikertelen kimenetváltás után újra megpróbálja ugyanazt a kimenetet (pl. bekapcsolt soundbar),
        a teljes próbasorozattal, onnan folytatva a számot, ahol tartott."""
        if self._closed or not self._failed_resume:
            return
        self._resume, self._failed_resume = self._failed_resume, None
        self._retries_left = SWITCH_RETRIES.get(self._output[0], SWITCH_RETRIES["default"])
        LOG.info("A kimenet újrapróbálása kérésre")
        try:
            self._mpv.pause = False
            self._load_resume()
            self._watch_output()
        except Exception as exc:
            LOG.warning("Az újrapróbálás nem indult el: %s", exc)

    def _retry_open(self) -> None:
        self._retry_pending = False
        if self._closed or not self._resume:
            return
        try:
            self._load_resume()  # a fájl újratöltése a kimenetet is újranyitja
            self._watch_output()
        except Exception as exc:
            LOG.warning("Az újrapróbálás nem sikerült: %s", exc)

    def gain_info(self) -> dict:
        """A ténylegesen alkalmazott erősítés dB-ben, részekre bontva (a vizualizáció kijelzőjéhez).

        volume_db: csúszka és hangerőkorlát · rg_db: ReplayGain · system_db: a követett
        rendszerhangerő (csak AC3 módban, különben None) · total_db: ezek összege (None = némítva)."""
        def db(g: float) -> float:
            return 20 * math.log10(g) if g > 0 else float("-inf")
        vol_db = db((max(self._effective_percent(), 0) / 100) ** 3)
        rg_db = db(self._rg_gain) if self._norm[0] in ("track", "album") else 0.0
        system_db = db(self._sys_gain) if self._sub is not None else None
        eq_pre = self._eq_state[1] if self._eq_state else 0.0
        muted = self._muted and not self.external_volume
        total = (None if muted or vol_db == float("-inf")
                 else vol_db + rg_db + (system_db or 0.0) + eq_pre)
        # az Equalizer sávjai a spektrum kijelzéséhez: [(középfrekvencia Hz, erősítés dB)]
        eq_bands = list(zip(EQ_BANDS, self._eq_state[0])) if self._eq_state else []
        return {"total_db": total, "volume_db": vol_db, "rg_db": rg_db, "system_db": system_db,
                "eq_preamp_db": eq_pre, "eq_bands": eq_bands,
                "system_pct": self._sys_pct, "muted": muted, "norm": self._norm[0],
                "target": self._norm[1]}

    def diagnostic_info(self) -> dict:
        """Minden, ami a „Miért nem szól?” panelhez kell a lejátszóról (player/diagnose.py)."""
        gains, out = self.gain_info(), self.output_info()
        track = next((t for t in self.audio_tracks() if t["selected"]), None)
        paused = not self._closed and bool(self._mpv.pause)
        return {
            "idle": self.is_idle, "paused": paused, "retrying": self._resume is not None,
            "safety_pause": paused and self._raw_announced and (self.position() or 0) < 1,
            "error": self._last_error[0], "error_file": self._last_error[1],
            "backend": self._output[0], "device": self._output[1], "ao": out["ao"],
            "format": out["format"] or "", "rate": out["rate"], "channels": out["channels"],
            "kind": self.output_kind, "bitstream_off": self._bitstream_off, "multi": self._multi,
            "codec": f"{track['codec'].upper()} {track['layout']}".strip() if track else "",
            "volume": self.volume, "cap": self.cap, "muted": self._muted,
            "external": self.external_volume, "trim": self._trim, "trim_muted": self._trim_muted,
            "system_db": gains["system_db"], "system_pct": gains["system_pct"],
            "norm": gains["norm"], "rg_db": gains["rg_db"],
            "eq_db": gains["eq_preamp_db"] if self._eq_state else None,
            # a legerősebb EQ-sáv (legalább 0): ennyi előerősítő-halkítás kell a torzítás ellen
            "eq_max": max([0.0, *self._eq_state[0]]) if self._eq_state else None,
        }

    def audio_state(self) -> dict:
        """Mi szól most ténylegesen: kimenet, hang fajtája, ki szabályozza a hangerőt, hat-e a
        kiegyenlítés, és ha nem a beállított út szól, miért."""
        info, kind = self.output_info(), self.output_kind
        track = next((t for t in self.audio_tracks() if t["selected"]), None)
        reasons = [self._fallback_reason] if self._fallback_reason else []
        if self._bitstream_off:
            reasons.append("a kimenet nem fogadta a bitstreamet, PCM megy helyette")
        return {
            "ao": info["ao"], "device": info["device"], "kind": kind, "format": info["format"] or "",
            "rate": info["rate"], "channels": info["channels"],
            "source": f"{track['codec'].upper()} {track['layout']}".strip() if track else "",
            # a nyers bitstreamre sem a program hangereje, sem a kiegyenlítés nem hat
            "volume": "zárolva" if kind == "raw" else "soundbar" if self.external_volume else "program",
            "norm": self._norm[0] if kind != "raw" else "off",
            "reason": "; ".join(reasons),
        }

    def _log_state(self) -> None:
        """A tényleges hangállapot egy sorban a naplóba, valahányszor megváltozik."""
        if self._closed:
            return
        s = self.audio_state()
        if not s["ao"]:
            return  # még nem nyílt meg, vagy két szám között vagyunk
        kind = {"pcm": "PCM", "encoded": "Dolby Digital (a program kódolja)",
                "raw": f"nyers bitstream ({s['format'].removeprefix('spdif-')})"}.get(s["kind"], "nincs hang")
        text = (f"{s['source'] or '?'} → {kind} · {s['rate']} Hz · {s['channels']} csat. · kimenet: {s['ao']} "
                f"({s['device']}) · hangerő: {s['volume']} · kiegyenlítés: {s['norm']}")
        if s["reason"]:
            text += f" · TARTALÉK: {s['reason']}"
        if text != self._logged_state:
            self._logged_state = text
            LOG.log(logging.WARNING if s["reason"] else logging.INFO, "Hangállapot: %s", text)

    def output_info(self) -> dict:
        """A tényleges kimenet: ao, eszköz, mintavétel, csatornák, formátum (ami még nem ismert: None)."""
        info = {"system_volume": self._sys_pct, "volume_control": True, "ao": None, "device": None, "rate": None, "channels": None, "format": None,
                "spdif": "", "ac3": self._ac3, "bitstream_off": self._bitstream_off,
                "raw_bitstream": False}
        if self._closed:
            return info
        try:
            info["ao"] = self._mpv.current_ao
            info["device"] = self._mpv.audio_device
            info["spdif"] = self._mpv.audio_spdif or ""
            params = self._mpv.audio_out_params or {}
            info["rate"] = params.get("samplerate")
            info["channels"] = params.get("channel-count")
            info["format"] = params.get("format")
            source = (self._mpv.audio_params or {}).get("format") or ""  # a szűrők előtti hang
            info["raw_bitstream"] = source.startswith("spdif-")
        except Exception:
            pass
        # nyers bitstreamnél (a fájl hangja változatlanul megy ki) a hangerő nem állítható; ha mi
        # kódoljuk AC3-má, a kódoló előtti @vol szűrő végzi
        info["volume_control"] = not info["raw_bitstream"]
        return info

    def shutdown(self) -> None:
        if self._closed:
            return
        LOG.info("A lejátszó leáll")
        self._stop_follow()
        self._watch_timer.stop()
        self._live_timer.stop()
        self._state_timer.stop()
        self._closed = True  # innentől semmi sem nyúl az mpv-hez
        self._mpv.terminate()

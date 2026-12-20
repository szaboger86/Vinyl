"""Lejátszó motor: az mpv (python-mpv) beburkolva Qt-jelekkel.

Az mpv a saját szálán hív vissza; a Qt-jelek ezt biztonságosan átviszik a főszálra.
"""

import locale
import logging
import time

from PySide6.QtCore import QObject, Signal

import app_log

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


class Player(QObject):
    position_changed = Signal(float)   # mp
    duration_changed = Signal(float)   # mp
    playing_changed = Signal(bool)     # True = szól, False = szünet/megállt
    track_ended = Signal()             # a szám magától végigért
    failed = Signal(str)               # nem sikerült lejátszani
    output_changed = Signal()          # az audio kimenet (ao, formátum) megváltozott
    bitstream_failed = Signal(str)     # a passthrough / AC3 kimenet nem nyílt meg: PCM-re váltott
    _ao_failing = Signal()             # belső: az mpv szálából a főszálra

    def __init__(self) -> None:
        super().__init__()
        if mpv is None:
            raise RuntimeError(MPV_ERROR)
        # ezeknek az mpv létrehozása előtt kell létezniük: az mpv szála azonnal hívja a figyelőket
        self._closed = False  # leállítás után minden lekérdezés biztonságos alapértéket ad
        self.volume = 100
        self._eq_chain = ""      # az equalizer lavfi-szűrője (üres = nincs)
        self._ac3 = False         # Dolby Digital (AC3) kódolás bekapcsolva
        self._output = ("auto", "auto", "", False)  # a kért kimenet (a visszaváltáshoz)
        self._bitstream_off = False  # a bitstream hibakörbe futott: ideiglenesen PCM
        self._ao_errors: list[float] = []
        # az mpv megköveteli a „C” számformátumot (a Qt átállítja)
        locale.setlocale(locale.LC_NUMERIC, "C")
        self._mpv = mpv.MPV(
            vid="no", input_default_bindings=False, input_vo_keyboard=False,
            osc=False, ytdl=False,
            log_handler=self._mpv_log, loglevel=app_log.mpv_level(),
        )
        app_log.set_mpv_level_hook(self._set_mpv_loglevel)
        self._ao_failing.connect(self._on_ao_failing)
        try:
            LOG.info("mpv %s · ffmpeg %s", self._mpv.mpv_version, self._mpv.ffmpeg_version)
        except Exception:
            LOG.info("mpv elindult")
        self._mpv.observe_property("time-pos", self._on_pos)
        self._mpv.observe_property("duration", self._on_duration)
        self._mpv.observe_property("pause", self._on_pause)
        self._mpv.observe_property("idle-active", self._on_pause)
        self._mpv.observe_property("current-ao", self._on_output)
        self._mpv.observe_property("audio-out-params", self._on_output)
        self._mpv.event_callback("end-file")(self._on_end)
        self._mpv.event_callback("file-loaded")(self._on_loaded)

    # ---------- visszahívások (az mpv szálából) ----------
    def _on_pos(self, _name, value) -> None:
        if value is not None:
            self.position_changed.emit(float(value))

    def _on_duration(self, _name, value) -> None:
        if value is not None:
            self.duration_changed.emit(float(value))

    def _on_pause(self, _name, _value) -> None:
        if not self._closed:
            self.playing_changed.emit(self.is_playing)

    def _on_output(self, name, value) -> None:
        if not self._closed:
            LOG.debug("Kimenet változott: %s = %s", name, value)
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
        """A fájl betöltődött: mit talált benne az mpv, és milyen kimenetre megy."""
        if self._closed or not LOG.isEnabledFor(logging.INFO):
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
        if reason == b"eof":
            LOG.info("A szám végigért")
            self.track_ended.emit()
        elif reason == b"error":
            LOG.error("A fájl nem játszható le: %s", info)
            self.failed.emit("A fájl nem játszható le.")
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
        """A szám hossza másodpercben (0, ha még nem ismert)."""
        if self._closed:
            return 0.0
        try:
            value = self._mpv.duration
        except Exception:
            return 0.0
        return float(value) if value else 0.0

    @property
    def is_idle(self) -> bool:
        return self._closed or bool(self._mpv.idle_active)

    def play(self, path: str) -> None:
        if self._closed:
            return
        LOG.info("Lejátszás: %s", path)
        self._mpv.pause = False
        self._mpv.play(path)

    def toggle_pause(self) -> None:
        if not self._closed and not self._mpv.idle_active:
            self._mpv.pause = not self._mpv.pause

    def stop(self) -> None:
        if not self._closed:
            self._mpv.stop()

    def seek(self, seconds: float) -> None:
        if not self._closed and not self._mpv.idle_active:
            self._mpv.seek(seconds, reference="absolute")

    def set_volume(self, percent: int) -> None:
        self.volume = percent
        if not self._closed:
            self._mpv.volume = percent

    def set_muted(self, muted: bool) -> None:
        if not self._closed:
            self._mpv.mute = muted

    def set_equalizer(self, gains: list[float] | None, preamp: float = 0.0) -> None:
        """Hangszínszabályzó: sávonkénti erősítés dB-ben (None = kikapcsolva).

        Az mpv `af` szűrőláncába (lavfi) kerül; lejátszás közben is azonnal érvényesül.
        """
        if self._closed:
            return
        LOG.debug("Equalizer: %s (előerősítő: %s dB)", "ki" if gains is None else gains, preamp)
        if gains is None:
            chain = ""
        else:
            parts = [f"volume={preamp:.1f}dB"] if preamp else []
            parts += [
                f"equalizer=f={freq}:width_type=o:w=1:g={gain:.1f}"
                for freq, gain in zip(EQ_BANDS, gains) if gain
            ]
            chain = f"lavfi=[{','.join(parts)}]" if parts else ""
        self._eq_chain = chain
        self._apply_filters()

    def _apply_filters(self) -> None:
        """Az mpv `af` szűrőlánca: equalizer, utána (ha be van kapcsolva) AC3-kódoló.

        A kódoló a végén áll, így az equalizer AC3 módban is érvényesül."""
        ac3 = self._ac3 and not self._bitstream_off
        chain = ",".join(f for f in (self._eq_chain, AC3_ENCODER if ac3 else "") if f)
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
                         ac3: bool = False) -> None:
        """Kimenet: backend (auto/pipewire/pulse/alsa), eszköz (mpv-név), passthrough-kodekek,
        és Dolby Digital (AC3) kódolás a többcsatornás hanghoz.

        Passthrough és AC3 együtt is mehet: a felsorolt kodekek (pl. AC3, E-AC3) változatlanul
        mennek át, a többi 3+ csatornás hang (DTS, többcsatornás PCM/FLAC) AC3-má kódolva.
        Lejátszás közben is érvényes; az mpv újraindítja a hangkimenetet.
        """
        if self._closed:
            return
        LOG.info("Audio kimenet beállítása: hangrendszer=%s · eszköz=%s · passthrough=%r · AC3=%s",
                 backend, device, spdif, "be" if ac3 else "ki")
        self._output = (backend, device or "auto", spdif, ac3)
        self._bitstream_off = False  # új beállítás: újra megpróbálja
        self._ao_errors.clear()
        self._apply_output()

    def _apply_output(self) -> None:
        backend, device, spdif, ac3 = self._output
        if self._bitstream_off:
            spdif, ac3 = "", False
        if ac3 and "ac3" not in spdif.split(","):  # a kódolt AC3-nak át kell mennie
            spdif = ",".join(c for c in (spdif, "ac3") if c)
        self._ac3 = ac3
        self._apply_filters()
        for name, value in (("ao", "" if backend == "auto" else backend),
                            ("audio_device", device),
                            ("audio_spdif", spdif)):
            try:
                setattr(self._mpv, name, value)
            except Exception as exc:
                LOG.warning("Az mpv nem fogadta el: %s = %r (%s)", name, value, exc)
        try:
            self._mpv.command("ao-reload")  # egy korábbi sikertelen megnyitás után is újrapróbálja
        except Exception:
            pass

    def output_info(self) -> dict:
        """A tényleges kimenet: ao, eszköz, mintavétel, csatornák, formátum (ami még nem ismert: None)."""
        info = {"ao": None, "device": None, "rate": None, "channels": None, "format": None,
                "spdif": "", "ac3": self._ac3, "bitstream_off": self._bitstream_off}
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
        except Exception:
            pass
        return info

    def shutdown(self) -> None:
        if self._closed:
            return
        LOG.info("A lejátszó leáll")
        self._closed = True  # innentől semmi sem nyúl az mpv-hez
        self._mpv.terminate()

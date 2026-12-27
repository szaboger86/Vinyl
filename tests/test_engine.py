"""A hangállapot-tesztmátrix (docs/notes/audio-allapotgep.md, T1–T6) és a foglalt kimenet esetei."""

from unittest import mock

from player import engine
from tests.base import AudioTestCase, spin, wait_until
from tests.fake_mpv import HDMI


class MatrixTest(AudioTestCase):
    def test_t1_pcm_with_normalization_and_limit(self) -> None:
        """PCM kiegyenlítéssel és hangerőkorláttal"""
        p, m = self.make_player()
        p.set_volume(50)
        p.set_max_volume(80)
        p.set_normalization("auto", -18)
        p.set_audio_output("pipewire", "pipewire/fejhallgato")
        self.start(p, "stereo.flac")
        state = p.audio_state()
        self.assertEqual((state["kind"], state["norm"], state["volume"]), ("pcm", "auto", "program"))
        self.assertIn("loudnorm=I=-18", m.af)
        # a Linux hangrendszerén át a korlát nem hat: ott a rendszer hangereje szabályoz
        self.assertAlmostEqual(m.volume, 50)
        self.assertEqual(p.diagnostic_info()["cap"], 100)
        self.assertFalse(m.mute)
        self.assertTrue(p.is_playing)

    def test_t1_limit_only_on_alsa(self) -> None:
        """Hangerőkorlát csak ALSA-kimeneten (és ALSA helyetti tartalék kimeneten)"""
        p, m = self.make_player()
        p.set_volume(50)
        p.set_max_volume(80)
        p.set_audio_output("alsa", HDMI)
        self.start(p, "stereo.flac")
        self.assertAlmostEqual(m.volume, 40)
        self.assertEqual(p.diagnostic_info()["cap"], 80)
        p.set_audio_output("pipewire", "auto", reason="az ALSA-eszköz foglalt")
        self.assertAlmostEqual(m.volume, 40, msg="tartalék kimenetnél se legyen hirtelen hangos")
        p.set_audio_output("pipewire", "auto")
        self.assertAlmostEqual(m.volume, 50)

    def test_t2_raw_bitstream_pauses_and_locks_volume(self) -> None:
        """Nyers bitstream: biztonsági szünet, zárolt hangerő"""
        p, m = self.make_player()
        p.set_normalization("auto", -18)
        p.set_audio_output("alsa", HDMI, "ac3")
        self.start(p, "film.ac3")
        state = p.audio_state()
        self.assertEqual((state["kind"], state["volume"], state["norm"]), ("raw", "zárolva", "off"))
        self.assertTrue(m.pause, "a nyers bitstream előtt szünetnek kell lennie")
        self.assertIn("safety_pause", self.names())
        p.toggle_pause()
        self.assertTrue(p.is_playing)

    def test_t2_dts_is_encoded_with_working_volume(self) -> None:
        """DTS Dolby Digitalként, működő csúszkával"""
        p, m = self.make_player()
        p.set_normalization("auto", -18)
        p.set_volume(50)
        p.set_audio_output("alsa", HDMI, "", ac3=True)
        self.start(p, "koncert.dts")
        self.assertEqual(p.audio_state()["kind"], "encoded")
        self.assertTrue(p.is_playing)
        order = [m.af.index(x) for x in ("loudnorm", "@vol", "lavcac3enc")]
        self.assertEqual(order, sorted(order), "a hangerőnek a kódoló előtt kell hatnia")
        self.assertEqual(m.volume, 100, "az mpv saját hangereje másodszor is halkítana")
        self.assertAlmostEqual(m.vol_gain, 0.5 ** 3, places=4)
        p.set_volume(20)
        self.assertAlmostEqual(m.vol_gain, 0.2 ** 3, places=4)

    def test_t3_codec_unknown_to_sink_is_encoded(self) -> None:
        """Nem támogatott formátum Dolby Digitalként megy"""
        p, _m = self.make_player()
        p.set_audio_output("alsa", HDMI, "ac3", ac3=True)
        self.start(p, "atmos.thd")
        self.assertEqual(p.audio_state()["kind"], "encoded")

    def test_t3_rejected_bitstream_falls_back_to_pcm_with_reason(self) -> None:
        """Elutasított bitstream: PCM, az ok naplózva"""
        p, _m = self.make_player()
        p.set_audio_output("pipewire", "auto", "", ac3=True)
        self.start(p, "koncert.dts")
        with self.assertLogs("vinyl.player", "WARNING") as logs:
            for _ in range(engine.AO_FAIL_LIMIT):
                p._mpv_log("error", "ao/pipewire", "Stream in error state, trying to reload...")
            self.assertTrue(wait_until(lambda: p.output_kind == "pcm"))
            spin(40)
        self.assertIn("bitstream_failed", self.names())
        self.assertIn("nem fogadta a bitstreamet", p.audio_state()["reason"])
        self.assertTrue(any("Hangállapot" in x and "TARTALÉK" in x for x in logs.output))

    def test_t4_switch_from_raw_to_headphones(self) -> None:
        """Váltás soundbarról fejhallgatóra hangugrás nélkül"""
        p, m = self.make_player()
        p.set_volume(30)
        p.set_audio_output("alsa", HDMI, "ac3")
        self.start(p, "film.ac3")
        p.toggle_pause()
        m.time_pos = 42.0
        m.opened.clear()
        p.set_audio_output("pipewire", "pipewire/fejhallgato")
        self.assertTrue(wait_until(lambda: m.current_ao == "pipewire" and m.loads[-1][1] == 42.0))
        state = p.audio_state()
        self.assertEqual((state["kind"], state["volume"]), ("pcm", "program"))
        self.assertTrue(p.is_playing)
        self.assertEqual({volume for _ao, _dev, volume, _af in m.opened}, {30},
                         "a fejhallgató egy pillanatra sem szólhat a beállítottnál hangosabban")

    def test_t5_system_volume_zero_does_not_stick(self) -> None:
        """A 0%-os rendszerhangerő nem ragad be"""
        p, m = self.make_player()
        sink = {"name": "hdmi", "index": 1, "mute": False, "gain": 1.0, "pct": 100}
        with mock.patch.object(engine.shutil, "which", lambda _n: "pactl"), \
                mock.patch.object(engine, "QProcess"), \
                mock.patch.object(engine.Player, "_sink_for_alsa", lambda _s, _d: dict(sink)):
            p.set_audio_output("alsa", HDMI, "", ac3=True)
            self.start(p, "koncert.dts")
            self.assertAlmostEqual(m.vol_gain, 1.0)
            for gain, mute, expected in ((0.0, False, 0.0), (1.0, False, 1.0), (1.0, True, 0.0), (1.0, False, 1.0)):
                sink.update(gain=gain, mute=mute, pct=round(gain * 100))
                p._refresh_system_volume()
                self.assertAlmostEqual(m.vol_gain, expected)
            sink.update(gain=0.0, pct=0)
            p._refresh_system_volume()
            p.set_audio_output("pipewire", "auto")  # a 0% a váltás után nem maradhat érvényben
            self.assertTrue(wait_until(lambda: m.current_ao == "pipewire"))
            self.assertEqual((m.volume, m.mute, p.gain_info()["system_db"]), (100, False, None))

    def test_t6_bad_file_then_good_one(self) -> None:
        """Hibás fájl után a jó megszólal"""
        p, m = self.make_player()
        p.play("serult.flac")
        self.assertTrue(wait_until(lambda: self.log))
        self.assertEqual(self.log, [("failed", "A fájl nem játszható le.", True)])
        spin(150)
        self.assertEqual(len(m.loads), 1, "hibás fájlt nem szabad újrapróbálni")
        self.start(p, "stereo.flac")
        self.assertTrue(p.is_playing)
        self.assertEqual(p.diagnostic_info()["error"], "")

    def test_t6_bad_file_in_bitstream_mode_does_not_stay_paused(self) -> None:
        """Hibás fájl után nem marad szünetben"""
        p, m = self.make_player()
        p.set_audio_output("alsa", HDMI, "ac3")
        p.play("serult.ac3")
        self.assertTrue(wait_until(lambda: self.log))
        self.assertFalse(m.pause)


class BusyOutputTest(AudioTestCase):
    def test_start_on_busy_output_recovers_when_released(self) -> None:
        """Foglalt kimenet: felszabadulás után elindul"""
        for hang in (False, True):
            with self.subTest(hang=hang):
                p, m = self.make_player()
                p.set_audio_output("alsa", HDMI)
                m.hang = hang
                m.busy.add(HDMI)
                p.play("stereo.flac")
                self.assertTrue(wait_until(lambda: "output_status" in self.names()), "nincs visszajelzés")
                m.busy.clear()
                self.assertTrue(wait_until(lambda: m.current_ao == "alsa"))
                self.assertTrue(p.is_playing)
                self.assertNotIn("failed", self.names())
                self.assertTrue(wait_until(lambda: self.log[-1] == ("output_status", "")))

    def test_start_on_busy_output_gives_up_and_can_continue_elsewhere(self) -> None:
        """Foglalt kimenet: folytatás a tartalék kimeneten"""
        p, m = self.make_player()
        p.set_audio_output("alsa", HDMI)
        m.busy.add(HDMI)
        p.play("stereo.flac")
        self.assertTrue(wait_until(lambda: "output_failed" in self.names()))
        self.assertNotIn("failed", self.names(), "foglalt kimenetnél nem a fájl a hibás")
        p.set_audio_output("auto", "auto", reason="a beállított kimenet nem nyílt meg")
        p.resume_after_failure()
        self.assertTrue(wait_until(lambda: m.current_ao == "pipewire"))
        self.assertEqual(p.audio_state()["reason"], "a beállított kimenet nem nyílt meg")

    def test_switch_never_opens_default_alsa_device(self) -> None:
        """Váltáskor nem nyílik meg rossz ALSA-kimenet"""
        p, m = self.make_player()
        p.set_audio_output("pipewire", "auto")
        self.start(p, "stereo.flac")
        m.busy.add(HDMI)
        p.set_audio_output("alsa", HDMI)
        self.assertTrue(wait_until(lambda: "output_failed" in self.names()))
        self.assertNotIn(("alsa", "auto"), [o[:2] for o in m.opened])

    def test_slow_disk_is_not_a_failed_output(self) -> None:
        """A lassú lemez nem kimenethiba"""
        p, m = self.make_player()
        m.load_delay = 200  # több, mint a megnyitásra adott idő
        self.start(p, "stereo.flac")
        self.assertEqual(len(m.loads), 1)
        self.assertNotIn("output_failed", self.names())

    def test_stop_cancels_retry(self) -> None:
        """A leállítás megszakítja az újrapróbálást"""
        p, m = self.make_player()
        p.set_audio_output("alsa", HDMI)
        m.busy.add(HDMI)
        p.play("stereo.flac")
        self.assertTrue(wait_until(lambda: "output_status" in self.names()))
        p.stop()
        count = len(m.loads)
        spin(200)
        self.assertEqual(len(m.loads), count)


class StateLogTest(AudioTestCase):
    def test_logged_once_per_change(self) -> None:
        """Hangállapot a naplóban, változásonként egyszer"""
        p, m = self.make_player()
        with self.assertLogs("vinyl.player", "INFO") as logs:
            self.start(p, "stereo.flac")
            spin(40)
            m.end_of_file()
            self.start(p, "masik.mp3")
            spin(40)
            m.end_of_file()
            self.start(p, "masik.mp3")
            spin(40)
        lines = [x for x in logs.output if "Hangállapot" in x]
        self.assertEqual(len(lines), 2)
        self.assertIn("FLAC 2.0 → PCM · 48000 Hz · 2 csat.", lines[0])
        self.assertIn("hangerő: program", lines[0])

"""Az mpv utánzata: annyit tud, amennyit a player/engine.py használ belőle.

A valódi mpv megfigyelt viselkedését követi: a fájl betöltése késve történik, a kimenet a fájl
után nyílik meg, foglalt eszköznél vagy hibával zár, vagy némán áll (`hang`), és az `ao` /
`audio_device` átírása szóló számnál azonnal újranyitja a kimenetet.
"""

from PySide6.QtCore import QTimer

DEVICES = [
    {"name": "auto", "description": "Autoselect device"},
    {"name": "pipewire/fejhallgato", "description": "Fejhallgató"},
    {"name": "alsa/hdmi:CARD=Generic,DEV=2", "description": "HD-Audio Generic, Citation MB/HDMI Audio Output"},
    {"name": "alsa/plughw:CARD=Generic,DEV=8", "description": "HD-Audio Generic, Citation MB/Hardware device"},
]
HDMI = "alsa/hdmi:CARD=Generic,DEV=2"


class _Event:
    def __init__(self, **data) -> None:
        self._data = data

    def as_dict(self) -> dict:
        return self._data


class FakeMPV:
    # fájlnév → (kodek, csatornák); ami nincs benne, az hibás fájl
    files = {"stereo.flac": ("flac", 2), "masik.mp3": ("mp3", 2), "film.ac3": ("ac3", 6),
             "koncert.dts": ("dts", 6), "atmos.thd": ("truehd", 8),
             "http://adas": ("mp3", 2), "http://masik": ("mp3", 2)}

    def __init__(self, **_options) -> None:
        self.__dict__.update(
            _observers={}, _events={}, _start=0.0, _load_id=0,
            busy=set(),        # foglalt eszközök nevei
            hang=False,        # foglalt eszköznél hiba nélkül áll
            load_delay=0,      # ms: lassú lemez
            loads=[],          # minden betöltés: (fájl, kezdőpont)
            opened=[],         # minden megnyitott kimenet: (ao, eszköz, hangerő, af)
            vol_gain=None,     # a futó lánc @vol szűrőjének értéke
            mpv_version="utánzat", ffmpeg_version="utánzat", idle_active=True, pause=False,
            path=None, file_format=None, time_pos=None, duration=None, metadata=None, track_list=[], aid=1,
            current_ao=None, ao="", audio_device="auto", audio_spdif="", audio_channels="auto-safe",
            audio_out_params=None, audio_params=None, audio_codec_name=None, audio_bitrate=None, af="", volume=100,
            mute=False, replaygain="no", audio_device_list=DEVICES)

    # ---------- a python-mpv felülete ----------
    def __setattr__(self, name, value) -> None:
        self.__dict__[name] = value
        if name in ("ao", "audio_device") and self.track_list and self.current_ao:
            self._close_output()
            self._open_output()
        elif name == "af" and "@vol:" in value:
            self.__dict__["vol_gain"] = float(value.split("volume@v=")[1].split("]")[0])
        self._notify(name)

    def observe_property(self, name, callback) -> None:
        self._observers.setdefault(name.replace("-", "_"), []).append((name, callback))

    def event_callback(self, name):
        return lambda callback: self._events.setdefault(name, []).append(callback)

    def set_loglevel(self, _level) -> None: ...

    def register_stream_protocol(self, _scheme, _open) -> None: ...

    def terminate(self) -> None:
        self.__dict__["_load_id"] += 1

    def play(self, path) -> None:
        self._load(path, 0.0)

    def stop(self) -> None:
        self._finish(b"stop")

    def seek(self, seconds, reference="absolute") -> None:
        self.time_pos = seconds

    def command(self, name, *args) -> None:
        if name == "loadfile":
            options = args[3] if len(args) > 3 else ""
            self._load(args[0], float(options.removeprefix("start=") or 0))
        elif name == "af-command":
            if f"@{args[0]}:" not in self.af or not self.current_ao:
                raise RuntimeError("nincs ilyen szűrő a futó láncban")
            if args[0] == "vol":
                self.__dict__["vol_gain"] = float(args[2])

    # ---------- a lejátszás utánzata ----------
    def _notify(self, name) -> None:
        for original, callback in self._observers.get(name, []):
            callback(original, getattr(self, name))

    def _fire(self, name, **data) -> None:
        for callback in self._events.get(name, []):
            callback(_Event(**data))

    def _load(self, path, start) -> None:
        if not self.idle_active:
            self._fire("end-file", reason=b"stop")
        self.loads.append((path, start))
        self.__dict__.update(track_list=[], path=path, _start=start, _load_id=self._load_id + 1)
        self._close_output()
        self.idle_active = False
        load_id = self._load_id
        QTimer.singleShot(self.load_delay, lambda: self._loaded(load_id))

    def _loaded(self, load_id) -> None:
        if load_id != self._load_id:
            return  # közben mást töltöttek be
        if self.path not in self.files:
            self._finish(b"error", b"unrecognized file format")
            return
        codec, channels = self.files[self.path]
        self.__dict__["track_list"] = [{"type": "audio", "id": 1, "codec": codec, "selected": True,
                                        "demux-channel-count": channels, "demux-samplerate": 48000}]
        self.time_pos, self.duration = self._start, 200.0
        self._fire("file-loaded")
        self._open_output()

    def _open_output(self) -> None:
        if self.audio_device in self.busy:
            if not self.hang:
                self._finish(b"error", b"audio output initialization failed")
            return
        codec, channels = self.files[self.path]
        self.audio_codec_name, self.audio_bitrate = codec, 191_500
        source = out = "floatp"
        if codec in self.audio_spdif.split(","):
            source = out = f"spdif-{codec}"
        elif "lavcac3enc" in self.af and channels > 2:
            out = "spdif-ac3"
        self.opened.append((self.ao, self.audio_device, self.volume, self.af))
        self.audio_params = {"format": source}
        self.audio_out_params = {"format": out, "samplerate": 48000,
                                 "channel-count": 2 if out.startswith("spdif") else channels}
        self.current_ao = self.ao or "pipewire"

    def _close_output(self) -> None:
        if self.current_ao:
            self.current_ao = self.audio_out_params = self.audio_params = None

    def _finish(self, reason, error=None) -> None:
        self.__dict__.update(track_list=[], _load_id=self._load_id + 1)
        self._close_output()
        self.idle_active = True
        self._fire("end-file", reason=reason, **({"file_error": error} if error else {}))

    def end_of_file(self) -> None:
        self._finish(b"eof")

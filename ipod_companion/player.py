"""Listening to the songs on the iPod, on the computer's speakers.

A song needs 0.1 to 0.5 MB per second and even an old iPod reads several, so this
is no strain on it, also while something is copied.
"""
import os
import random

from gi.repository import GLib, GObject, Gtk, Pango

try:
    import gi
    gi.require_version("Gst", "1.0")
    from gi.repository import Gst
    Gst.init(None)
except (ImportError, ValueError):
    Gst = None

AUDIO_ONLY = 0x02 | 0x10    # playbin's flags: sound and its own volume, but no window for covers
REPEAT = ("no", "all", "one")


def clock(seconds):
    minutes, seconds = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"


class Player(GObject.Object):
    __gsignals__ = {
        "changed": (GObject.SignalFlags.RUN_FIRST, None, ()),       # another song, playing or paused
        "failed": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
    }

    def __init__(self):
        super().__init__()
        self.root = ""
        self.queue = []         # songs, in the order they are played
        self.index = -1
        self.playing = False
        self.shuffle = False
        self.repeat = "no"
        self._unshuffled = []
        self._bin = None

    @property
    def available(self):
        return Gst is not None and Gst.ElementFactory.find("playbin") is not None

    @property
    def song(self):
        return self.queue[self.index] if 0 <= self.index < len(self.queue) else None

    def _playbin(self):
        if not self._bin:
            self._bin = Gst.ElementFactory.make("playbin", None)
            self._bin.set_property("flags", AUDIO_ONLY)
            bus = self._bin.get_bus()
            bus.add_signal_watch()
            bus.connect("message::eos", lambda *_: self._ended())
            bus.connect("message::error", self._on_error)
        return self._bin

    # ---- what is played

    def play(self, root, songs, start=0):
        """Play some songs, beginning with one of them."""
        self.root = root
        self._unshuffled = list(songs)
        self.queue = list(songs)
        self.index = start
        if self.shuffle:
            self._mix()
        self._start()

    def _mix(self):
        """Everything after the current song in any order"""
        current = self.song
        rest = [s for i, s in enumerate(self.queue) if i != self.index]
        random.shuffle(rest)
        self.queue, self.index = ([current] if current else []) + rest, 0 if current else -1

    def set_shuffle(self, shuffle):
        self.shuffle = shuffle
        if shuffle:
            self._mix()
        elif self.song:
            current = self.song
            self.queue = list(self._unshuffled)
            self.index = next((i for i, s in enumerate(self.queue) if s is current), 0)

    def _start(self):
        if not self.song:
            self.stop()
            return
        playbin = self._playbin()
        playbin.set_state(Gst.State.NULL)
        playbin.set_property("uri", GLib.filename_to_uri(os.path.join(self.root, self.song.path), None))
        playbin.set_state(Gst.State.PLAYING)
        self.playing = True
        self.emit("changed")

    def toggle(self):
        if self.song:
            self.playing = not self.playing
            self._bin.set_state(Gst.State.PLAYING if self.playing else Gst.State.PAUSED)
            self.emit("changed")

    def next(self):
        if self.index + 1 < len(self.queue):
            self.index += 1
        elif self.repeat == "all":
            self.index = 0
        else:
            self.stop()
            return
        self._start()

    def previous(self):
        if self.position() > 3 or (self.index <= 0 and self.repeat != "all"):
            self.seek(0)
            return
        self.index = (self.index - 1) % len(self.queue)
        self._start()

    def _ended(self):
        if self.repeat == "one":
            self._start()
        else:
            self.next()

    def _on_error(self, _bus, message):
        error, _details = message.parse_error()
        title = self.song.title if self.song else ""
        self.stop()
        self.emit("failed", f"“{title}” can’t be played: {error.message}")

    def stop(self):
        """Also lets go of the file, so that the iPod can be ejected."""
        if self._bin:
            self._bin.set_state(Gst.State.NULL)
            self._bin.get_state(Gst.SECOND)
        self.queue, self._unshuffled, self.index, self.playing = [], [], -1, False
        self.emit("changed")

    def forget(self, paths):
        """These songs are about to be deleted or moved."""
        paths = {p.lower() for p in paths}
        if self.song and self.song.path.lower() in paths:
            self.stop()
            return
        current = self.song
        self._unshuffled = [s for s in self._unshuffled if s.path.lower() not in paths]
        self.queue = [s for s in self.queue if s.path.lower() not in paths]
        self.index = next((i for i, s in enumerate(self.queue) if s is current), -1)

    # ---- where it is

    def position(self):
        known, value = self._bin.query_position(Gst.Format.TIME) if self._bin and self.song else (False, 0)
        return value / Gst.SECOND if known else 0

    def duration(self):
        known, value = self._bin.query_duration(Gst.Format.TIME) if self._bin and self.song else (False, 0)
        return value / Gst.SECOND if known and value > 0 else (self.song.seconds if self.song else 0)

    def seek(self, seconds):
        if self.song:
            self._bin.seek_simple(Gst.Format.TIME, Gst.SeekFlags.FLUSH | Gst.SeekFlags.KEY_UNIT, int(seconds * Gst.SECOND))

    def set_volume(self, volume):
        if self.available:
            self._playbin().set_property("volume", volume ** 3)  # so that the slider feels even


def _button(icon, tooltip, callback, classes=("flat", "circular")):
    button = Gtk.Button(icon_name=icon, tooltip_text=tooltip, valign=Gtk.Align.CENTER, css_classes=list(classes))
    button.connect("clicked", lambda *_: callback())
    return button


class PlayerBar(Gtk.Revealer):
    """The controls, at the bottom of the window while there is something to play."""

    def __init__(self, player):
        super().__init__(transition_type=Gtk.RevealerTransitionType.SLIDE_UP)
        self.player = player
        self._timer = 0
        self._seeking = False
        box = Gtk.Box(spacing=6, css_classes=["player"])
        self.set_child(box)
        box.append(_button("media-skip-backward-symbolic", "Previous Song", player.previous))
        self.toggle = _button("media-playback-pause-symbolic", "Pause", player.toggle, ("circular", "suggested-action"))
        box.append(self.toggle)
        box.append(_button("media-skip-forward-symbolic", "Next Song", player.next))

        middle = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, valign=Gtk.Align.CENTER, margin_start=6)
        self.title = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END, css_classes=["caption-heading"], margin_start=6)
        middle.append(self.title)
        line = Gtk.Box()
        self.at = Gtk.Label(css_classes=["caption", "numeric", "dim-label"], margin_start=6, width_chars=4, xalign=0)
        line.append(self.at)
        self.scale = Gtk.Scale(hexpand=True, draw_value=False, adjustment=Gtk.Adjustment(upper=1, step_increment=5,
                                                                                          page_increment=30))
        self.scale.update_property([Gtk.AccessibleProperty.LABEL], ["Position"])
        self.scale.connect("change-value", self._on_seek)
        line.append(self.scale)
        self.length = Gtk.Label(css_classes=["caption", "numeric", "dim-label"], width_chars=4, xalign=1)
        line.append(self.length)
        middle.append(line)
        box.append(middle)

        self.shuffle = Gtk.ToggleButton(icon_name="media-playlist-shuffle-symbolic", tooltip_text="Shuffle",
                                        valign=Gtk.Align.CENTER, css_classes=["flat", "circular"])
        self.shuffle.connect("toggled", lambda b: player.set_shuffle(b.get_active()))
        box.append(self.shuffle)
        self.repeat = Gtk.Button(valign=Gtk.Align.CENTER, css_classes=["flat", "circular"])
        self.repeat.connect("clicked", lambda *_: self._set_repeat(REPEAT[(REPEAT.index(player.repeat) + 1) % 3]))
        box.append(self.repeat)
        self._set_repeat("no")
        self.volume = Gtk.VolumeButton(value=1, valign=Gtk.Align.CENTER, css_classes=["flat", "circular"])
        self.volume.connect("value-changed", lambda _b, value: player.set_volume(value))
        box.append(self.volume)
        box.append(_button("window-close-symbolic", "Stop", player.stop))

        player.connect("changed", self._on_changed)

    def set_narrow(self, narrow):
        for widget in (self.shuffle, self.repeat, self.volume):
            widget.set_visible(not narrow)

    def _set_repeat(self, repeat):
        self.player.repeat = repeat
        icon, text = {"no": ("media-playlist-consecutive-symbolic", "Repeat: Off"),
                      "all": ("media-playlist-repeat-symbolic", "Repeat: All"),
                      "one": ("media-playlist-repeat-song-symbolic", "Repeat: This Song")}[repeat]
        self.repeat.set_icon_name(icon)
        self.repeat.set_tooltip_text(text)

    def _on_changed(self, player):
        song = player.song
        self.set_reveal_child(bool(song))
        if song:
            self.title.set_label(f"{song.title} — {song.artist}" if song.artist else song.title)
            self.toggle.set_icon_name("media-playback-pause-symbolic" if player.playing else "media-playback-start-symbolic")
            self.toggle.set_tooltip_text("Pause" if player.playing else "Play")
            self._tick()
        if song and player.playing and not self._timer:
            self._timer = GLib.timeout_add(500, self._tick)
        elif not (song and player.playing) and self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0

    def _tick(self):
        position, duration = self.player.position(), max(self.player.duration(), 1)
        self.scale.get_adjustment().set_upper(duration)
        self.scale.set_value(position)
        self.at.set_label(clock(position))
        self.length.set_label(clock(duration))
        return True

    def _on_seek(self, _scale, _scroll, value):
        self.player.seek(max(0, min(value, self.player.duration() - 0.5)))
        self.at.set_label(clock(value))
        return False

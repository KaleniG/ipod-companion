from gi.repository import Adw, Gdk, GLib, GObject, Gtk, Pango

GAP = 2           # between the parts of the bar
SLIVER = 3        # the least a part gets, so a small one can still be seen
LABELED = 0.15    # parts smaller than this have no room for their size


def number(n):
    return f"{n:n}"  # grouped like in the user's language, as GLib does with sizes


def plural(n, one, many):
    return f"{number(n)} {one if n == 1 else many}"


class BusyBar(Gtk.Revealer):
    """Work on the iPod, at the bottom of any page."""

    def __init__(self, cancel):
        super().__init__(transition_type=Gtk.RevealerTransitionType.SLIDE_UP)
        box = Gtk.Box(spacing=12, css_classes=["busy-bar"])
        self.set_child(box)
        middle = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, hexpand=True, valign=Gtk.Align.CENTER)
        text = Gtk.Box(spacing=8)
        self._title = Gtk.Label(css_classes=["caption-heading"], xalign=0)
        text.append(self._title)
        self._note = Gtk.Label(css_classes=["caption", "dim-label"], ellipsize=Pango.EllipsizeMode.MIDDLE, hexpand=True, xalign=1)
        text.append(self._note)
        middle.append(text)
        self._bar = Gtk.ProgressBar()
        middle.append(self._bar)
        box.append(middle)
        self._cancel = Gtk.Button(label="Cancel", valign=Gtk.Align.CENTER)

        def clicked(button):
            button.set_sensitive(False)
            cancel()
        self._cancel.connect("clicked", clicked)
        box.append(self._cancel)

    def start(self, title):
        self._title.set_label(title)
        self._cancel.set_sensitive(True)
        self.update(0, "")
        self.set_reveal_child(True)

    def update(self, share, note=""):
        self._bar.set_fraction(min(1, share))
        self._note.set_label(note)

    def stop(self):
        self.set_reveal_child(False)


def drop_card(title, subtitle, buttons):
    """Where things can be dropped. buttons: (label, tooltip or None, callback, css classes)"""
    card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, css_classes=["drop-card"], valign=Gtk.Align.CENTER)
    card.append(Gtk.Image(icon_name="folder-download-symbolic", pixel_size=32, css_classes=["dim-label"],
                          margin_bottom=4))
    card.append(Gtk.Label(label=title, css_classes=["title-4"]))
    card.append(Gtk.Label(label=subtitle, css_classes=["dim-label"], wrap=True, justify=Gtk.Justification.CENTER))
    row = Adw.WrapBox(child_spacing=8, line_spacing=8, halign=Gtk.Align.CENTER, align=0.5, margin_top=8)
    for label, tooltip, callback, classes in buttons:
        button = Gtk.Button(label=label, tooltip_text=tooltip, css_classes=classes)
        button.connect("clicked", lambda *_, run=callback: run())
        row.append(button)
    card.append(row)
    return card


def listing(text):
    """A long text in a dialog"""
    label = Gtk.Label(label=text, xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, selectable=True, focusable=False)
    return Gtk.ScrolledWindow(child=label, propagate_natural_height=True, max_content_height=320,
                              hscrollbar_policy=Gtk.PolicyType.NEVER)


class BusyCard(Gtk.Box):
    """Shown instead of the drop card while something is written to the iPod."""

    def __init__(self, cancel=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12, css_classes=["drop-card", "busy"],
                         valign=Gtk.Align.CENTER)
        self._title = Gtk.Label(css_classes=["title-4"], wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                                justify=Gtk.Justification.CENTER)
        self.append(self._title)
        self._bar = Gtk.ProgressBar(halign=Gtk.Align.CENTER, width_request=260)
        self.append(self._bar)
        self._note = Gtk.Label(css_classes=["dim-label", "numeric"], ellipsize=Pango.EllipsizeMode.MIDDLE)
        self.append(self._note)
        self._cancel = Gtk.Button(label="Cancel", halign=Gtk.Align.CENTER, visible=bool(cancel))
        if cancel:
            def clicked(button):
                button.set_sensitive(False)
                cancel()
            self._cancel.connect("clicked", clicked)
        self.append(self._cancel)

    def start(self, title):
        self._title.set_label(title)
        self._cancel.set_sensitive(True)
        self.update(0)

    def update(self, share, note="Keep your iPod connected"):
        self._bar.set_fraction(min(1, share))
        self._note.set_label(note)


class StorageBar(Gtk.Widget):
    """One bar for the whole disk, split by kind of content. The empty end is free space."""

    __gsignals__ = {"hovered": (GObject.SignalFlags.RUN_FIRST, None, (str,))}

    def __init__(self):
        super().__init__(css_classes=["storage-bar"], overflow=Gtk.Overflow.HIDDEN,
                         accessible_role=Gtk.AccessibleRole.IMG)
        self.parts = []  # (key, bytes, widget)
        self.connect("destroy", lambda *_: self._clear())

    def _clear(self):
        for _, _, widget in self.parts:
            widget.unparent()
        self.parts = []

    def set_parts(self, parts):
        """parts: (key, title, bytes) from left to right"""
        self._clear()
        total = sum(size for _, _, size in parts) or 1
        described = []
        for key, title, size in parts:
            if size <= 0:
                continue
            text = f"{title}: {GLib.format_size(size)} ({percent(size / total)})"
            described.append(text)
            box = Gtk.Box(css_classes=["storage-part", key], tooltip_text=text, overflow=Gtk.Overflow.HIDDEN)
            if size / total >= LABELED:
                box.append(Gtk.Label(label=GLib.format_size(size), ellipsize=Pango.EllipsizeMode.END,
                                     css_classes=["caption-heading", "numeric"]))
            motion = Gtk.EventControllerMotion()
            motion.connect("enter", lambda *_a, k=key: self.emit("hovered", k))
            motion.connect("leave", lambda *_: self.emit("hovered", ""))
            box.add_controller(motion)
            box.set_parent(self)
            self.parts.append((key, size, box))
        self.update_property([Gtk.AccessibleProperty.LABEL], ["Storage: " + ", ".join(described)])
        self.queue_resize()

    def highlight(self, key):
        for part, _, widget in self.parts:
            if key and part != key:
                widget.add_css_class("faded")
            else:
                widget.remove_css_class("faded")

    def do_get_request_mode(self):
        return Gtk.SizeRequestMode.CONSTANT_SIZE

    def do_measure(self, orientation, _for_size):
        for _, _, widget in self.parts:  # GTK wants every child measured before it is placed
            widget.measure(orientation, -1)
        return (28, 28, -1, -1) if orientation == Gtk.Orientation.VERTICAL else (120, 480, -1, -1)

    def do_size_allocate(self, width, height, _baseline):
        if not self.parts:
            return
        room = width - GAP * (len(self.parts) - 1)
        total = sum(size for _, size, _ in self.parts)
        widths = [max(SLIVER, int(room * size / total)) for _, size, _ in self.parts]
        widest = widths.index(max(widths))
        widths[widest] += room - sum(widths)
        x = 0
        for (_, _, widget), part in zip(self.parts, widths):
            area = Gdk.Rectangle()
            area.x, area.y, area.width, area.height = x, 0, part, height
            widget.size_allocate(area, -1)
            x += part + GAP


def percent(share):
    if share <= 0:
        return "0%"
    return "under 1%" if share < 0.01 else f"{share:.0%}"


class Tile(Gtk.Box):
    """A number and what it counts."""

    def __init__(self, value, caption):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, css_classes=["card", "tile"], hexpand=True)
        self.append(Gtk.Label(label=value, css_classes=["title-2", "numeric"]))
        self.append(Gtk.Label(label=caption, css_classes=["caption", "dim-label"]))


class IpodPicture(Gtk.Box):
    """A small iPod: the screen shows how full it is."""

    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12, css_classes=["ipod"],
                         halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER,
                         accessible_role=Gtk.AccessibleRole.PRESENTATION)
        screen = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["ipod-screen"])
        screen.append(Gtk.Image(icon_name="audio-x-generic-symbolic", pixel_size=30, vexpand=True))
        self.level = Gtk.ProgressBar()
        screen.append(self.level)
        self.append(screen)

        wheel = Gtk.CenterBox(orientation=Gtk.Orientation.VERTICAL, css_classes=["ipod-wheel"],
                              halign=Gtk.Align.CENTER)
        wheel.set_start_widget(Gtk.Label(label="MENU"))
        middle = Gtk.CenterBox()
        middle.set_start_widget(self._mark("media-skip-backward-symbolic"))
        middle.set_center_widget(Gtk.Box(css_classes=["ipod-button"], halign=Gtk.Align.CENTER,
                                         valign=Gtk.Align.CENTER))
        middle.set_end_widget(self._mark("media-skip-forward-symbolic"))
        wheel.set_center_widget(middle)
        wheel.set_end_widget(self._mark("media-playback-start-symbolic"))
        self.append(wheel)

    @staticmethod
    def _mark(icon):
        return Gtk.Image(icon_name=icon, pixel_size=9)

    def set_level(self, share):
        self.level.set_fraction(share)


class Ranking(Gtk.Grid):
    """Names with a bar for how much each has."""

    def __init__(self, rows, unit):
        super().__init__(row_spacing=10, column_spacing=12, css_classes=["ranking"])
        most = max((n for _, n in rows), default=1)
        for i, (name, n) in enumerate(rows):
            self.attach(Gtk.Label(label=name, xalign=0, ellipsize=Pango.EllipsizeMode.END, width_chars=16,
                                  max_width_chars=22, tooltip_text=name), 0, i, 1, 1)
            bar = Gtk.ProgressBar(fraction=n / most, hexpand=True, valign=Gtk.Align.CENTER,
                                  accessible_role=Gtk.AccessibleRole.PRESENTATION)
            self.attach(bar, 1, i, 1, 1)
            self.attach(Gtk.Label(label=number(n), xalign=1, tooltip_text=f"{number(n)} {unit}",
                                  css_classes=["numeric", "dim-label"]), 2, i, 1, 1)


def chips(names):
    box = Adw.WrapBox(child_spacing=8, line_spacing=8)
    for name in names:
        box.append(Gtk.Label(label=name, css_classes=["chip"]))
    return box

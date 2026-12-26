"""The equalizer: a curve, ten sliders and presets."""
import math

from gi.repository import Adw, Gtk

from . import equalizer, music, options
from .options import BANDS, OPTIONS

TOP = 24    # dB


def hertz(frequency):
    return f"{frequency / 1000:g} kHz" if frequency >= 1000 else f"{frequency} Hz"


class Curve(Gtk.DrawingArea):
    """What the bands do together, from 20 Hz to 20 kHz"""

    def __init__(self, window):
        super().__init__(content_height=150, hexpand=True, accessible_role=Gtk.AccessibleRole.IMG)
        self.update_property([Gtk.AccessibleProperty.LABEL], ["The curve of the equalizer"])
        self.window = window
        self.model = window.model
        self.set_draw_func(self._draw)

    def _draw(self, _area, cr, width, height, *_):
        color = self.get_color()
        accent = self.window.probe.get_color()  # also when it is set in a style sheet
        points = [20 * 1000 ** (i / 160) for i in range(161)]
        levels = equalizer.curve([self.model.get(band) for band in BANDS], points)
        top = max(15, *map(abs, levels))
        on = self.model.get("eq enabled") == "on"

        def y(level):
            return height / 2 - level / top * (height / 2 - 4)

        def x(frequency):
            return math.log(frequency / 20, 1000) * width
        cr.set_line_width(1)
        cr.set_source_rgba(color.red, color.green, color.blue, 0.12)
        for level in (-12, 0, 12):
            cr.move_to(0, round(y(level)) + 0.5)
            cr.line_to(width, round(y(level)) + 0.5)
        for frequency in (100, 1000, 10000):
            cr.move_to(round(x(frequency)) + 0.5, 0)
            cr.line_to(round(x(frequency)) + 0.5, height)
        cr.stroke()
        for frequency, level in zip(points, levels):
            cr.line_to(x(frequency), y(level))
        path = cr.copy_path()
        cr.line_to(width, y(0))
        cr.line_to(0, y(0))
        cr.set_source_rgba(accent.red, accent.green, accent.blue, 0.18 if on else 0.06)
        cr.fill()
        cr.append_path(path)
        cr.set_line_width(2)
        cr.set_source_rgba(accent.red, accent.green, accent.blue, 1 if on else 0.4)
        cr.stroke()


def groups(window, rows):
    """What the page consists of. rows: makes the usual rows and follows changes"""
    first = Adw.PreferencesGroup()
    first.add(rows.row(OPTIONS["eq enabled"]))
    first.add(_presets(window, rows))

    sound = Adw.PreferencesGroup()
    card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["card", "equalizer"], spacing=6)
    curve = Curve(window)
    rows.on_sync(curve.queue_draw)
    card.append(curve)
    sliders = Gtk.Box(homogeneous=True)
    card.append(sliders)
    for i, key in enumerate(BANDS):
        sliders.append(_slider(rows, key, i))
    sound.add(card)

    more = Adw.PreferencesGroup()
    more.add(rows.row(OPTIONS["eq precut"]))
    details = Adw.ExpanderRow(title="Frequencies and Widths", subtitle="A higher Q makes a band narrower")
    for i, key in enumerate(BANDS):
        details.add_row(_details(rows, key, i))
    more.add(details)
    return [first, sound, more]


def _slider(rows, key, index):
    model, option = rows.model, OPTIONS[key]
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    level = Gtk.Label(css_classes=["caption", "numeric"])
    box.append(level)
    scale = Gtk.Scale(orientation=Gtk.Orientation.VERTICAL, inverted=True, draw_value=False, height_request=170,
                      halign=Gtk.Align.CENTER, adjustment=Gtk.Adjustment(lower=-TOP, upper=TOP, step_increment=0.5, page_increment=3))
    box.append(scale)
    name = Gtk.Label(css_classes=["caption", "dim-label"])
    box.append(name)

    def changed(*_):
        frequency, q, _gain = equalizer.band(model.get(key))
        rows.set(option, equalizer.write_band(frequency, q, round(scale.get_value() * 2) * 5))
    scale.connect("value-changed", changed)

    def sync():
        frequency, _q, gain = equalizer.band(model.get(key))
        scale.set_value(gain / 10)
        level.set_label(f"{gain / 10:+g}" if gain else "0")
        name.set_label(hertz(frequency).replace(" Hz", "").replace(" kHz", "k"))
        scale.set_tooltip_text(f"{hertz(frequency)}: {gain / 10:+g} dB")
        scale.update_property([Gtk.AccessibleProperty.LABEL], [f"Band {index + 1}, {hertz(frequency)}"])
    rows.on_sync(sync)
    return box


def _details(rows, key, index):
    model, option = rows.model, OPTIONS[key]
    row = Adw.ActionRow(title="Low Shelf" if index == 0 else "High Shelf" if index == 9 else f"Band {index + 1}")
    frequency = Gtk.SpinButton(adjustment=Gtk.Adjustment(lower=equalizer.LOWEST, upper=equalizer.HIGHEST, step_increment=10,
                                                         page_increment=100), valign=Gtk.Align.CENTER, tooltip_text="Frequency in Hz")
    q = Gtk.SpinButton(adjustment=Gtk.Adjustment(lower=0.1, upper=6.4, step_increment=0.1, page_increment=1), digits=1,
                       valign=Gtk.Align.CENTER, tooltip_text="Q")

    def changed(*_):
        rows.set(option, equalizer.write_band(frequency.get_value(), q.get_value() * 10, equalizer.band(model.get(key))[2]))
    for widget, unit in ((frequency, "Hz"), (q, "Q")):
        row.add_suffix(widget)
        row.add_suffix(Gtk.Label(label=unit, css_classes=["dim-label"]))
        widget.connect("value-changed", changed)

    def sync():
        values = equalizer.band(model.get(key))
        frequency.set_value(values[0])
        q.set_value(values[1] / 10)
    rows.on_sync(sync)
    return row


def _presets(window, rows):
    model = window.model
    row = Adw.ComboRow(title="Preset")
    delete = Gtk.Button(icon_name="user-trash-symbolic", tooltip_text="Delete This Preset", valign=Gtk.Align.CENTER,
                        css_classes=["flat", "circular"])
    save = Gtk.Button(icon_name="document-save-symbolic", tooltip_text="Save as a Preset…", valign=Gtk.Align.CENTER,
                      css_classes=["flat", "circular"])
    row.add_suffix(delete)
    row.add_suffix(save)
    presets = []        # (name, settings, whether it is on the iPod)
    filling = [False]

    def fill():
        presets[:] = [("Your Own", None, False)]
        presets.extend((name, equalizer.built_in(name), False) for name in equalizer.BUILT_IN)
        presets.extend((name, settings, True) for name, settings in window.presets.items())
        filling[0] = True
        row.set_model(Gtk.StringList.new([name for name, *_ in presets]))
        filling[0] = False
        sync()

    def sync():
        now = {key: model.get(key) for key in equalizer.KEYS}
        found = next((i for i, (_, settings, own) in reversed(list(enumerate(presets))) if settings == now), 0)
        filling[0] = True
        row.set_selected(found)
        filling[0] = False
        delete.set_visible(bool(presets) and presets[found][2])
        save.set_visible(found == 0)

    def selected(*_):
        position = row.get_selected()
        if not filling[0] and 0 < position < len(presets):
            model.update(presets[position][1])
    row.connect("notify::selected", selected)

    def remove(*_):
        name, _settings, own = presets[row.get_selected()]
        if own and window.can_write():
            root = window.found.root
            window.presets.pop(name, None)
            window.write(None, lambda: equalizer.delete(root, name), "The preset wasn’t deleted", marked=True)
            fill()
    delete.connect("clicked", remove)

    def ask(*_):
        entry = Adw.EntryRow(title="Name")
        group = Adw.PreferencesGroup()
        group.add(entry)
        dialog = Adw.AlertDialog(heading="Save as a Preset", extra_child=group,
                                 body="Rockbox shows it too: Settings → Sound → Equalizer → Browse EQ Presets")
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("save", "Save")
        dialog.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_response_enabled("save", False)
        dialog.set_default_response("save")
        dialog.set_close_response("cancel")
        names = {name.lower() for name in ("Your Own", *equalizer.BUILT_IN)}

        def clean():
            return music.shorten(music.clean(entry.get_text()), 60)
        entry.connect("changed", lambda *_: dialog.set_response_enabled("save", bool(clean()) and clean().lower() not in names))

        def answered(_dialog, response):
            if response != "save" or not window.can_write():
                return
            root, name, settings = window.found.root, clean(), {key: model.get(key) for key in equalizer.KEYS}
            window.presets = {k: v for k, v in window.presets.items() if k.lower() != name.lower()} | {name: settings}
            window.write(None, lambda: equalizer.save(root, name, settings), "The preset wasn’t saved", marked=True)
            fill()
        dialog.connect("response", answered)
        dialog.set_focus(entry)
        window.present_alert(dialog)
    save.connect("clicked", ask)
    rows.on_sync(sync)
    fill()
    return row


assert set(BANDS) <= set(options.OPTIONS)

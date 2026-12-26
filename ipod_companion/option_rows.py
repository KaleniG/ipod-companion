"""Rows for Rockbox's settings, and what was changed but isn't on the iPod yet."""
import os

from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk

from . import options
from .options import (CHOICE, COLOR, FILE, FLAGS, FOLDER, FOLDERS, NUMBER, OPTIONS, ORDER, QUICK, SWITCH)

NAME, SHORTCUTS = "name", "shortcuts"       # kept in files of their own


class Model(GObject.Object):
    """The settings on the iPod, and the changes that wait for Apply."""

    __gsignals__ = {"changed": (GObject.SignalFlags.RUN_FIRST, None, ())}

    def __init__(self):
        super().__init__()
        self.saved = {}
        self.pending = {}
        self.files = {}         # (folder, ending) -> names

    def load(self, saved, files, keep):
        """keep: it is the same iPod as before, so what is waiting stays"""
        self.saved, self.files = saved, files
        self.pending = {k: v for k, v in self.pending.items() if keep and v != saved.get(k)}
        self.emit("changed")

    def get(self, key):
        key = key.lower()
        return self.pending.get(key, self.saved.get(key))

    def set(self, key, value):
        self.update({key: value})

    def update(self, values):
        before = dict(self.pending)
        for key, value in values.items():
            key = key.lower()
            if value == self.saved.get(key):
                self.pending.pop(key, None)
            else:
                self.pending[key] = value
        if self.pending != before:
            self.emit("changed")

    def discard(self, keys=None):
        self.pending = {k: v for k, v in self.pending.items() if keys and k not in keys}
        self.emit("changed")

    @property
    def count(self):
        """How many settings were changed. The equalizer's bands are one thing for the user"""
        bands = [key for key in self.pending if key.startswith("eq ")]
        return len(self.pending) - max(0, len(bands) - 1)

    def lines(self):
        """(what to write to config.cfg, what to remove from it, because Rockbox does that by itself)"""
        new, forget = {}, []
        for key, value in self.pending.items():
            option = OPTIONS.get(key)
            if option and value == option.default:
                forget.append(option.key)
            elif option:
                new[option.key] = value
        return new, forget


class Rows:
    """Makes rows for one page. release() when the page is gone."""

    def __init__(self, window):
        self.window = window
        self.model = window.model
        self._syncs = []
        self._filling = False
        self._handler = self.model.connect("changed", lambda *_: self.sync())

    def release(self):
        if self._handler:
            self.model.disconnect(self._handler)
            self._handler = 0

    def sync(self):
        self._filling = True
        for sync in self._syncs:
            sync()
        self._filling = False

    def on_sync(self, sync):
        self._syncs.append(sync)
        self._filling = True
        sync()
        self._filling = False

    def set(self, option, value):
        if self._filling or value == self.model.get(option.key):
            return
        if options.fits(option.key, value):
            self.model.set(option.key, value)
        else:
            self.window.toast("That is too long for Rockbox")
            self.sync()

    # ---- groups

    def groups(self, page):
        """The groups of a page. What few people need is at the end, closed."""
        result, advanced = [], Adw.ExpanderRow(title="Advanced", subtitle="Settings that rarely need a change")
        count = 0
        for title, group_options in page.groups:
            group = Adw.PreferencesGroup(title=title)
            usual = [o for o in group_options if not o.advanced]
            for option in usual:
                group.add(self.row(option))
            if usual:
                result.append(group)
            for option in group_options:
                if option.advanced:
                    advanced.add_row(self.row(option))
                    count += 1
        if count:
            group = Adw.PreferencesGroup()
            group.add(advanced)
            result.append(group)
        return result

    def row(self, option):
        make = {SWITCH: self._switch, CHOICE: self._choice, NUMBER: self._number, FLAGS: self._flags, COLOR: self._color,
                FILE: self._file if option.ending else self._text, FOLDER: self._folder, FOLDERS: self._text, ORDER: self._order,
                QUICK: self._quick}[option.kind]
        row = make(option)
        note = " ".join(x for x in (option.note, option.warning and f"Careful: {option.warning}") if x)
        if note and option.kind not in (FOLDER, FOLDERS) and hasattr(row, "set_subtitle"):
            row.set_subtitle(GLib.markup_escape_text(note))
        if option.warning:
            row.add_prefix(Gtk.Image(icon_name="dialog-warning-symbolic", css_classes=["warning"]))
        self._add_reset(row, option)
        return row

    def _add_reset(self, row, option):
        reset = Gtk.Button(icon_name="edit-undo-symbolic", valign=Gtk.Align.CENTER, css_classes=["flat", "circular"])
        reset.connect("clicked", lambda *_: self.model.set(option.key, option.default))
        reset.set_tooltip_text(f"Back to Rockbox’s own: {option.show(option.default)}" if option.kind not in (ORDER, QUICK, FLAGS)
                               else "Back to Rockbox’s own")
        row.add_suffix(reset)

        def sync():
            reset.set_visible(self.model.get(option.key) != option.default)
            (row.add_css_class if option.key.lower() in self.model.pending else row.remove_css_class)("changed-option")
        self.on_sync(sync)

    # ---- one of each kind

    def _switch(self, option):
        row = Adw.SwitchRow(title=option.title)
        row.connect("notify::active", lambda *_: self.set(option, "on" if row.get_active() else "off"))
        self.on_sync(lambda: row.set_active(self.model.get(option.key) == "on"))
        return row

    def _combo(self, option, pairs, find=lambda value: value):
        """pairs: (value, label). find: what a value is compared by"""
        row = Adw.ComboRow(title=option.title, model=Gtk.StringList.new([label for _, label in pairs]))
        if len(pairs) > 14:
            row.set_expression(Gtk.PropertyExpression.new(Gtk.StringObject, None, "string"))
            row.set_enable_search(True)
            row.set_search_match_mode(Gtk.StringFilterMatchMode.SUBSTRING)
        places = {find(value): i for i, (value, _) in reversed(list(enumerate(pairs)))}

        def changed(*_):
            position = row.get_selected()
            if position < len(pairs) and find(pairs[position][0]) != find(self.model.get(option.key)):
                self.set(option, pairs[position][0])
        row.connect("notify::selected", changed)
        self.on_sync(lambda: row.set_selected(places.get(find(self.model.get(option.key)), Gtk.INVALID_LIST_POSITION)))
        return row

    def _choice(self, option):
        return self._combo(option, option.values)

    def _quick(self, option):
        return self._combo(option, options.quick_choices(), str.lower)

    def _file(self, option):
        def name(value):
            value = value.rsplit("/", 1)[-1].lower()
            return value.removesuffix(option.ending) or "-"
        own = "None" if option.default == "-" else "English" if option.key == "lang" else f"{option.show(option.default)} (Rockbox’s own)"
        pairs = [(option.default, own)]
        folder = f"/.rockbox/{option.folder}/" if option.folder else "/.rockbox/"
        for file in self.model.files.get((option.folder, option.ending), []):
            stem = file[:-len(option.ending)]
            if stem.lower() != name(option.default) and not (option.key == "lang" and stem.lower() == "english"):
                pairs.append((folder + file, stem.replace("-", " (", 1).title() + ")" * ("-" in stem) if option.key == "lang" else stem))
        if option.key != "lang" and option.default != "-":
            pairs.append(("-", "None"))
        return self._combo(option, pairs, name)

    def _number(self, option):
        scale, step = option.scale, option.step
        row = Adw.SpinRow(title=option.title, digits=0 if scale == 1 else 1, adjustment=Gtk.Adjustment(
            lower=option.low / scale, upper=option.high / scale, step_increment=step / scale, page_increment=step * 10 / scale))
        if option.unit:
            row.add_suffix(Gtk.Label(label=option.unit, css_classes=["dim-label"]))

        def changed(*_):
            steps = round((row.get_value() * scale - option.low) / step)
            self.set(option, str(int(min(option.low + steps * step, option.high))))
        row.connect("notify::value", changed)
        self.on_sync(lambda: row.set_value(int(self.model.get(option.key)) / scale))
        return row

    def _flags(self, option):
        row = Adw.ExpanderRow(title=option.title)
        known = sum(int(bit) for bit, _ in option.values)
        ticks = []

        def changed(*_):
            rest = int(self.model.get(option.key)) & ~known
            self.set(option, str(rest | sum(bit for bit, tick in ticks if tick.get_active())))
        for bit, label in option.values:
            tick = Adw.SwitchRow(title=label)
            tick.connect("notify::active", changed)
            row.add_row(tick)
            ticks.append((int(bit), tick))

        def sync():
            value = int(self.model.get(option.key))
            for bit, tick in ticks:
                tick.set_active(bool(value & bit))
        self.on_sync(sync)
        return row

    def _color(self, option):
        row = Adw.ActionRow(title=option.title)
        button = Gtk.ColorDialogButton(dialog=Gtk.ColorDialog(title=option.title, with_alpha=False), valign=Gtk.Align.CENTER)
        row.add_suffix(button)
        row.set_activatable_widget(button)

        def changed(*_):
            rgba = button.get_rgba()
            self.set(option, "".join(f"{round(c * 255):02x}" for c in (rgba.red, rgba.green, rgba.blue)))
        button.connect("notify::rgba", changed)

        def sync():
            rgba = Gdk.RGBA()
            rgba.parse("#" + self.model.get(option.key))
            button.set_rgba(rgba)
        self.on_sync(sync)
        return row

    def _text(self, option):
        row = Adw.EntryRow(title=option.title + (" (separated by colons)" if option.kind == FOLDERS else ""), show_apply_button=True)
        row.connect("apply", lambda *_: self.set(option, " ".join(row.get_text().split()) or option.default))
        self.on_sync(lambda: row.set_text(self.model.get(option.key)))
        return row

    def _folder(self, option):
        row = Adw.ActionRow(title=option.title, use_markup=False)
        button = Gtk.Button(label="Choose…", valign=Gtk.Align.CENTER)
        button.connect("clicked", lambda *_: choose_folder(self.window, option.title, lambda path: self.set(option, path)))
        row.add_suffix(button)
        self.on_sync(lambda: row.set_subtitle("\n".join(x for x in (self.model.get(option.key), option.note, option.warning) if x)))
        return row

    def _order(self, option):
        row = Adw.ExpanderRow(title=option.title)
        titles = dict(options.MAIN_MENU)
        inner = []

        def write(entries):
            self.model.set(option.key, options.write_main_menu(entries))

        def move(entries, old, new):
            entries.insert(new, entries.pop(old))
            write(entries)

        def sync():
            for child in inner:
                row.remove(child)
            inner.clear()
            entries = options.main_menu(self.model.get(option.key))
            shown = sum(on for _, on in entries)
            for i, (name, on) in enumerate(entries):
                child = Adw.ActionRow(title=titles[name])
                if on:
                    for icon, tooltip, to in (("go-up-symbolic", "Move Up", i - 1), ("go-down-symbolic", "Move Down", i + 1)):
                        button = Gtk.Button(icon_name=icon, tooltip_text=tooltip, valign=Gtk.Align.CENTER,
                                            css_classes=["flat", "circular"], sensitive=0 <= to < shown)
                        button.connect("clicked", lambda *_, i=i, to=to: move(list(entries), i, to))
                        child.add_suffix(button)
                switch = Gtk.Switch(active=on, valign=Gtk.Align.CENTER, sensitive=name != "settings")
                switch.connect("notify::active", lambda s, _, i=i, name=name: write(
                    [e if j != i else (name, s.get_active()) for j, e in enumerate(entries)]))
                child.add_suffix(switch)
                row.add_row(child)
                inner.append(child)
        self.on_sync(sync)
        return row


def choose_folder(window, title, done):
    """A folder on the iPod, as Rockbox writes it: /Music/Eve"""
    root = window.found.root
    dialog = Gtk.FileDialog(title=title, initial_folder=Gio.File.new_for_path(root))

    def chosen(_dialog, result):
        try:
            path = dialog.select_folder_finish(result).get_path()
        except GLib.Error:
            return  # closed
        inside = os.path.relpath(path, root) if path else ".."
        if inside.startswith(".."):
            window.toast("Choose a folder on your iPod")
        else:
            done("/" + ("" if inside == "." else inside))
    dialog.select_folder(window, None, chosen)

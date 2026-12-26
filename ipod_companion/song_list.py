"""Lists of songs: searching, sorting and picking some."""
import datetime

from gi.repository import Adw, Gio, GObject, Gtk, Pango

from .library import ELSEWHERE, SYNCED, TEMP, UPLOADED, same
from .player import DialogPlayer, ListenButton, clock
from .query import Fields, parse
from .widgets import plural

KINDS = {SYNCED: "Synced", ELSEWHERE: "Other computer", UPLOADED: "Uploaded", TEMP: "Temporary"}


class Item(GObject.Object):
    """A song in a list"""

    def __init__(self, song):
        super().__init__()
        self.song = song
        when = datetime.datetime.fromtimestamp(song.added)
        self.added = when.strftime("%x")
        self.fields = Fields(song.title, song.artist, song.album, song.seconds, song.added,
                             KINDS[song.kind] + (" synced" if song.kind == ELSEWHERE else ""), song.format)
        self.order = {"title": same(song.title), "artist": (same(song.artist), same(song.album), song.path.lower()),
                      "album": (same(song.album), song.path.lower()), "duration": song.seconds, "added": song.added,
                      "type": song.format, "kind": KINDS[song.kind]}


def sorter(name):
    def compare(one, other, _data):
        a, b = one.order[name], other.order[name]
        return (a > b) - (a < b)
    return Gtk.CustomSorter.new(compare, None)


def total(songs):
    """"12 songs · 48 min\""""
    minutes = int(sum(s.seconds for s in songs)) // 60
    length = f"{minutes // 60} h {minutes % 60} min" if minutes >= 60 else f"{minutes} min"
    return f"{plural(len(songs), 'song', 'songs')} · {length}"


def tick_box(list_item, selection):
    """A check box that shows and changes whether a row is selected."""
    box = Gtk.CheckButton(valign=Gtk.Align.CENTER, focusable=False)
    box.update_property([Gtk.AccessibleProperty.LABEL], ["Select"])

    def toggled(_box):
        position = list_item.get_position()
        if position != Gtk.INVALID_LIST_POSITION and box.get_active() != selection.is_selected(position):
            (selection.select_item(position, False) if box.get_active() else selection.unselect_item(position))
    box.connect("toggled", toggled)
    list_item.connect("notify::selected", lambda *_: box.set_active(list_item.get_selected()))
    return box


def chosen(selection):
    """The selected songs, in the order of the list"""
    bits = selection.get_selection()
    return [selection.get_item(bits.get_nth(i)).song for i in range(bits.get_size())]


class FilterButton(Gtk.MenuButton):
    """What can be searched for, to pick instead of typing"""

    FILTERS = (("Title", 'title:"', '"'), ("Artist", 'artist:"', '"'), ("Album", 'album:"', '"'), ("Length", 'duration:"', '"'),
               ("Date Added", 'date:"', '"'), ("Type", "type:", ""), ("Kind", "kind:", ""))

    def __init__(self, entry):
        super().__init__(icon_name="dialog-question-symbolic", tooltip_text="Search in One Field")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, margin_top=6, margin_bottom=6, margin_start=6, margin_end=6)
        popover = Gtk.Popover(child=box)
        self.set_popover(popover)
        for label, before, after in self.FILTERS:
            row = Gtk.Box(spacing=24)
            row.append(Gtk.Label(label=label, xalign=0, hexpand=True))
            row.append(Gtk.Label(label=before + ("…" if after else "") + after, css_classes=["dim-label", "monospace", "caption"]))
            button = Gtk.Button(child=row, css_classes=["flat"])
            button.connect("clicked", lambda *_, b=before, a=after: (popover.popdown(), self._insert(entry, b, a)))
            box.append(button)
        box.append(Gtk.Label(label="duration:&gt;4:00   duration:3:00..3:30\ndate:2026-07   date:&gt;2025\n-type:mp3   “several words”",
                             use_markup=True, xalign=0, css_classes=["dim-label", "caption", "monospace"], margin_top=8,
                             margin_start=10, margin_end=10, margin_bottom=4))

    @staticmethod
    def _insert(entry, before, after):
        text = entry.get_text().rstrip()
        start = f"{text} {before}" if text else before
        entry.set_text(start + after)
        entry.grab_focus()
        entry.set_position(len(start))


class PickerDialog(Adw.Dialog):
    """Pick songs out of all that are on the iPod."""

    def __init__(self, window, title, done):
        super().__init__(title=title, content_width=560, content_height=640)
        view = Adw.ToolbarView()
        self.set_child(view)
        header = Adw.HeaderBar(show_end_title_buttons=False, show_start_title_buttons=False)
        view.add_top_bar(header)
        cancel = Gtk.Button(label="Cancel")
        cancel.connect("clicked", lambda *_: self.close())
        header.pack_start(cancel)
        self.add_button = Gtk.Button(label="Add", css_classes=["suggested-action"], sensitive=False)
        header.pack_end(self.add_button)
        line = Gtk.Box(spacing=6, margin_start=12, margin_end=12, margin_bottom=6)
        search = Gtk.SearchEntry(placeholder_text="Search songs", hexpand=True)
        line.append(search)
        line.append(FilterButton(search))
        view.add_top_bar(line)
        controls = DialogPlayer(window)
        view.add_bottom_bar(controls)
        listeners = []

        store = Gio.ListStore.new(Item)
        store.splice(0, 0, sorted(map(Item, window.songs), key=lambda i: i.order["artist"]))
        picked = {}
        wanted = [parse("")]
        filtering = Gtk.CustomFilter.new(lambda item, _: wanted[0](item.fields), None)
        selection = Gtk.NoSelection(model=Gtk.FilterListModel(model=store, filter=filtering))
        factory = Gtk.SignalListItemFactory()

        def setup(_factory, row):
            box = Gtk.Box(spacing=12, margin_top=6, margin_bottom=6)
            row.tick = Gtk.CheckButton(valign=Gtk.Align.CENTER, can_target=False, focusable=False)
            box.append(row.tick)
            text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
            row.name = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END)
            row.about = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END, css_classes=["caption", "dim-label"])
            text.append(row.name)
            text.append(row.about)
            box.append(text)
            row.time = Gtk.Label(css_classes=["numeric", "dim-label"])
            box.append(row.time)
            row.listen = ListenButton(window, classes=("flat", "circular"))
            listeners.append(row.listen)
            box.append(row.listen)
            row.set_child(box)

        def bind(_factory, row):
            song = row.get_item().song
            row.name.set_label(song.title)
            row.about.set_label(" · ".join(x for x in (song.artist, song.album) if x))
            row.time.set_label(clock(song.seconds))
            row.tick.set_active(song.path in picked)
            row.listen.song = song
            row.listen.sync()
            rows[row.get_position()] = row

        def unbind(_factory, row):
            rows.pop(row.get_position(), None)

        def activate(_view, position):
            song = selection.get_item(position).song
            if picked.pop(song.path, None) is None:
                picked[song.path] = song
            if position in rows:
                rows[position].tick.set_active(song.path in picked)
            self.add_button.set_sensitive(bool(picked))
            self.add_button.set_label(f"Add {len(picked)}" if picked else "Add")

        rows = {}
        factory.connect("setup", setup)
        factory.connect("bind", bind)
        factory.connect("unbind", unbind)
        listing = Gtk.ListView(model=selection, factory=factory, single_click_activate=True, css_classes=["navigation-sidebar"])
        listing.connect("activate", activate)
        view.set_content(Gtk.ScrolledWindow(child=listing, vexpand=True))

        def search_changed(_entry):
            wanted[0] = parse(search.get_text())
            filtering.changed(Gtk.FilterChange.DIFFERENT)
        search.connect("search-changed", search_changed)

        def add(*_):
            self.close()
            done(list(picked.values()))
        self.add_button.connect("clicked", add)
        self.set_focus(search)

        def closed(*_):
            controls.release()
            for button in listeners:
                button.release()
            window.end_preview()
        self.connect("closed", closed)

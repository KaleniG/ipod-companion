import os
import threading

from gi.repository import Adw, Gio, GLib, Gtk, Pango

from . import music
from .themes_page import DATA, explain
from .widgets import BusyCard, drop_card, plural

SETTINGS = os.path.join(DATA, "music.json")
COVERS = ((320, "320 pixels"), (500, "500 pixels"), (0, "Keep their size"))


class MusicPage(Adw.Bin):
    """Adding music, and how it is prepared. Everything that touches files happens in a thread."""

    def __init__(self, window):
        super().__init__()
        self.window = window
        self.found = None
        self.options = music.Options.load(SETTINGS)
        self._cancelled = threading.Event()
        self._setting_up = False

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24,
                      margin_top=18, margin_bottom=36, margin_start=12, margin_end=12)
        self.set_child(Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER,
                                          child=Adw.Clamp(maximum_size=720, child=box)))
        self.top = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, vhomogeneous=True)
        self.top.add_named(drop_card("Drop Music Here", "Songs, albums, whole folders or zip files", (
            ("Choose Folders…", None, self._choose_folders, []),
            ("Choose Files…", None, self._choose_files, ["flat"]))), "drop")
        self.busy_card = BusyCard(self._cancel)
        self.top.add_named(self.busy_card, "busy")
        box.append(self.top)

        self.how = Adw.PreferencesGroup(title="How It Is Added", description="Your own files are never changed")
        box.append(self.how)
        folders = Adw.ComboRow(title="Folders", model=Gtk.StringList.new(["By artist and album", "As I drop them"]),
                               selected=0 if self.options.by_tags else 1)
        folders.connect("notify::selected", lambda row, _: self._set("by_tags", row.get_selected() == 0))
        self.how.add(folders)
        sizes = [size for size, _ in COVERS]
        covers = Adw.ComboRow(title="Covers", subtitle="The iPod’s screen is 320 pixels wide",
                              model=Gtk.StringList.new([text for _, text in COVERS]),
                              selected=sizes.index(self.options.cover_size) if self.options.cover_size in sizes else 0)
        covers.connect("notify::selected", lambda row, _: self._set("cover_size", sizes[row.get_selected()]))
        self.how.add(covers)
        for name, title, subtitle in (
            ("smaller", "Shrink High-Resolution Songs",
             "FLAC and ALAC above CD quality become 16 bit and at most 48 kHz. They take less space and battery"),
            ("replace", "Replace Songs That Are Already There", "Otherwise they are skipped"),
        ):
            row = Adw.SwitchRow(title=title, subtitle=subtitle, active=getattr(self.options, name))
            row.connect("notify::active", lambda row, _, key=name: self._set(key, row.get_active()))
            self.how.add(row)

        self.library = Adw.PreferencesGroup(title="Rockbox’s Music Library")
        self.update_row = Adw.SwitchRow(title="Find New Songs by Itself")
        self.update_row.connect("notify::active", self._on_update_row)
        self.library.add(self.update_row)
        box.append(self.library)

    def _set(self, name, value):
        setattr(self.options, name, value)
        try:
            self.options.save(SETTINGS)
        except OSError as e:
            self.window.toast(f"Your choice wasn’t saved: {explain(e)}")

    # ---- the iPod

    def set_ipod(self, report):
        self.found = report.found if report else None
        if not report:
            self._cancelled.set()  # nothing to copy to
            return
        self.top.set_sensitive(not self.found.readonly)
        self.library.set_sensitive(not self.found.readonly and not self.window.busy)
        self._show_update_row(music.updates_itself(self.found.root))

    def _show_update_row(self, active):
        self._setting_up = True
        self.update_row.set_active(active)
        self._setting_up = False
        self.update_row.set_subtitle(
            "After you add songs and unplug your iPod, it asks to reboot. Press Select, the middle button" if active else
            "Without it, choose Settings → General Settings → Database → Update Now after adding songs")

    def _on_update_row(self, row, _):
        if self._setting_up or not self.found:
            return
        wanted, root, running = row.get_active(), self.found.root, self.found.usb.rockbox_mode
        self._work(None, lambda: music.set_updates_itself(root, wanted, running), lambda _: None)

    # ---- changing

    def _work(self, title, task, done):
        """Run task() in a thread, then done(result). Problems are shown."""
        self._cancelled.clear()
        if title:
            self.busy_card.start(title)
            self.top.set_visible_child_name("busy")
        self.how.set_sensitive(False)
        self.library.set_sensitive(False)
        self.window.set_busy(True)

        def work():
            try:
                result, error = task(), None
            except Exception as e:
                result, error = None, explain(e)
            GLib.idle_add(finish, result, error)

        def finish(result, error):
            self.top.set_visible_child_name("drop")
            self.how.set_sensitive(True)
            self.library.set_sensitive(True)
            self.window.set_busy(False)
            if self.found:
                self._show_update_row(music.updates_itself(self.found.root))
                self.window.refresh_quietly()
            if error:
                self.window.toast(error)
            else:
                done(result)

        threading.Thread(target=work, daemon=True).start()

    def _cancel(self):
        self._cancelled.set()

    def add(self, paths):
        if self.window.busy:
            self.window.toast("Wait until your iPod is done")
            return
        root, running, options = self.found.root, self.found.usb.rockbox_mode, music.Options(**vars(self.options))
        shown = [-1.0, ""]

        def progress(share, name):
            if share - shown[0] >= 0.002 or name != shown[1]:
                shown[:] = share, name
                GLib.idle_add(self.busy_card.update, share, os.path.splitext(name)[0])

        name = os.path.basename(paths[0].rstrip("/"))
        self._work(f"Adding {name}…" if len(paths) == 1 else "Adding Music…",
                   lambda: music.add(root, paths, options, progress, self._cancelled.is_set, running), self._report)

    def _report(self, result):
        count = len(result.added) + len(result.replaced)
        parts = []
        if result.added:
            parts.append(f"Added {plural(len(result.added), 'song', 'songs')}")
        if result.replaced:
            parts.append(f"Replaced {plural(len(result.replaced), 'song', 'songs')}")
        if result.present:
            there = plural(len(result.present), "song was", "songs were")
            parts.append(f"{len(result.present)} {'was' if len(result.present) == 1 else 'were'} already there"
                         if parts else f"{there} already on your iPod")
        if result.cancelled:
            parts.insert(0, "Stopped") if parts else parts.append("Nothing was added")
        if parts:
            text = ", ".join(p if i == 0 else p[0].lower() + p[1:] for i, p in enumerate(parts))
            if result.added and self.found:
                self.window.toast(text, "Undo", lambda: self._undo(result), timeout=10)
            else:
                self.window.toast(text)
        elif not result.problems:
            self.window.toast("There is no music or theme in it")
        if len(result.problems) == 1 and not count:
            name, why = result.problems[0]
            self.window.toast(f"“{name}” wasn’t added: {why}", timeout=8)
        elif result.problems:
            text = Gtk.Label(label="\n".join(f"{name}: {why}" for name, why in result.problems), xalign=0, wrap=True,
                             wrap_mode=Pango.WrapMode.WORD_CHAR, selectable=True, focusable=False)
            dialog = Adw.AlertDialog(
                heading="Not Everything Was Added",
                extra_child=Gtk.ScrolledWindow(child=text, propagate_natural_height=True, max_content_height=320,
                                               hscrollbar_policy=Gtk.PolicyType.NEVER))
            dialog.add_response("close", "Close")
            dialog.present(self.window)

    def _undo(self, result):
        if self.window.busy or not self.found:
            self.window.toast("Wait until your iPod is done" if self.found else "Your iPod isn’t connected")
            return
        root = self.found.root
        self._work("Removing Them Again…", lambda: music.undo(root, result),
                   lambda _: self.window.toast(f"Removed {plural(len(result.added), 'song', 'songs')}"))

    # ---- choosing

    def _choose_folders(self):
        self._choose(Gtk.FileDialog(title="Add Folders"), "select_multiple_folders")

    def _choose_files(self):
        kinds = Gtk.FileFilter(name="Music")
        for extension in sorted(music.PLAYABLE | {"zip"}):
            kinds.add_suffix(extension)
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(kinds)
        self._choose(Gtk.FileDialog(title="Add Songs", filters=filters), "open_multiple")

    def _choose(self, dialog, method):
        folder = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_MUSIC)
        if folder:
            dialog.set_initial_folder(Gio.File.new_for_path(folder))

        def chosen(_dialog, result):
            try:
                files = getattr(dialog, method + "_finish")(result)
            except GLib.Error:
                return  # closed
            paths = [f.get_path() for f in files if f.get_path()]
            if paths and self.found:
                self.add(paths)
        getattr(dialog, method)(self.window, None, chosen)

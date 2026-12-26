import os
import time

from gi.repository import Adw, Gio, GLib, Gtk

from . import computer, library, music
from .themes_page import DATA, explain
from .widgets import BusyCard, drop_card, listing, plural

OLD_SETTINGS = os.path.join(DATA, "music.json")  # of version 0.3
COVERS = ((320, "320 pixels"), (500, "500 pixels"), (0, "Keep their size"))


class UploadPage(Adw.Bin):
    """Bringing music to the iPod: what is dropped here, and folders that are synced.

    Everything that touches the iPod or many files happens in a thread.
    """

    def __init__(self, window):
        super().__init__()
        self.window = window
        self.found = None
        self.setup = computer.Setup()
        self._missing = set()           # sync folders that weren't there the last time
        self._filling = False           # the rows, not the user, are changing
        self._folder_rows = []

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24,
                      margin_top=18, margin_bottom=36, margin_start=12, margin_end=12)
        self.set_child(Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER,
                                          child=Adw.Clamp(maximum_size=720, child=box)))
        self.top = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, vhomogeneous=True)
        self.top.add_named(drop_card("Drop Music Here", "Songs, albums, whole folders or zip files", (
            ("Choose Folders…", None, self.choose_folders, []),
            ("Choose Files…", None, self.choose_files, ["flat"]))), "drop")
        self.busy_card = BusyCard(window.cancelled.set)
        self.top.add_named(self.busy_card, "busy")
        self.card = _Card(self)
        box.append(self.top)

        self.settings = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24)
        box.append(self.settings)
        sync = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.settings.append(sync)
        self.folders = Adw.PreferencesGroup(title="Sync Folders")
        add = Gtk.Button(valign=Gtk.Align.CENTER, css_classes=["flat"],
                         child=Adw.ButtonContent(icon_name="list-add-symbolic", label="Add Folder"))
        add.connect("clicked", lambda *_: self._choose(Gtk.FileDialog(title="Add Sync Folders"), "select_multiple_folders",
                                                       self._add_folders))
        self.folders.set_header_suffix(add)
        sync.append(self.folders)
        self.syncing = Adw.PreferencesGroup()
        self.sync_row = Adw.ActionRow()
        self.sync_button = Gtk.Button(label="Sync Now", valign=Gtk.Align.CENTER, css_classes=["suggested-action"])
        self.sync_button.connect("clicked", lambda *_: self.sync())
        self.sync_row.add_suffix(self.sync_button)
        self.syncing.add(self.sync_row)
        self.auto_row = Adw.SwitchRow(title="Sync When Connected", subtitle="As soon as the app has read your iPod")
        self.auto_row.connect("notify::active", lambda row, _: self._set_auto(row.get_active()))
        self.syncing.add(self.auto_row)
        self.left_out_row = Adw.ActionRow(subtitle="A sync doesn’t bring them back", activatable=True)
        self.left_out_row.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
        self.left_out_row.connect("activated", lambda *_: self._show_left_out())
        self.syncing.add(self.left_out_row)
        sync.append(self.syncing)

        how = Adw.PreferencesGroup(title="On This Computer",
                                   description="For synced and dropped music. Another computer has its own choices")
        self.settings.append(how)
        self.covers_row = Adw.ComboRow(title="Covers", subtitle="The iPod’s screen is 320 pixels wide",
                                       model=Gtk.StringList.new([text for _, text in COVERS]))
        self.covers_row.connect("notify::selected",
                                lambda row, _: self._set("cover_size", COVERS[row.get_selected()][0]))
        how.add(self.covers_row)
        self.option_rows = {}
        for name, title, subtitle in (
            ("smaller", "Shrink High-Resolution Songs",
             "FLAC and ALAC above CD quality become 16 bit and at most 48 kHz. They take less space and battery"),
            ("replace", "Replace Songs That Are Already There",
             "When syncing, the ones that changed here since then, or were made with other choices"),
        ):
            row = Adw.SwitchRow(title=title, subtitle=subtitle)
            row.connect("notify::active", lambda row, _, key=name: self._set(key, row.get_active()))
            how.add(row)
            self.option_rows[name] = row

        rockbox = Adw.PreferencesGroup(title="On Your iPod", description="Rockbox’s own setting, the same on every computer")
        self.settings.append(rockbox)
        self.update_row = Adw.SwitchRow(title="Find New Songs by Itself")
        self.update_row.connect("notify::active", self._on_update_row)
        rockbox.add(self.update_row)

    # ---- the iPod

    def read(self, found):
        """What this page needs from an iPod. Runs in a thread."""
        return (computer.load(found.root, found.usb.serial, DATA, music.Options.load(OLD_SETTINGS)),
                music.updates_itself(found.root))

    def set_ipod(self, report):
        before, self.found = self.found, report.found if report else None
        if not report:
            return
        setup, updates_itself = report.extra["upload"]
        self.allow()
        self._show_update_row(updates_itself)
        if before and (before.root, before.usb.path) == (self.found.root, self.found.usb.path):
            return  # read again; what is shown here is newer
        self.setup = setup
        self._missing = set()
        self._show_setup()
        if not self.window.writable:
            return
        if setup.restored:
            self.window.toast("Your iPod still had this computer’s choices")
        if setup.restored or not setup.copied:
            self._save()
        if setup.auto and setup.folders:
            self.window.when_ready(lambda: self.sync(auto=True))

    def allow(self):
        self.top.set_sensitive(self.window.writable)
        self.settings.set_sensitive(self.window.writable and not self.window.busy)

    def _show_setup(self):
        self._filling = True
        options = self.setup.options
        sizes = [size for size, _ in COVERS]
        self.covers_row.set_selected(sizes.index(options.cover_size) if options.cover_size in sizes else 0)
        for name, row in self.option_rows.items():
            row.set_active(getattr(options, name))
        self.auto_row.set_active(self.setup.auto)
        self._filling = False
        self._show_folders()

    def _show_folders(self):
        for row in self._folder_rows:
            self.folders.remove(row)
        self._folder_rows = []
        for folder in self.setup.folders:
            row = Adw.ActionRow(title=os.path.basename(folder) or folder, use_markup=False,
                                subtitle="Not there or without music. Its songs stay on your iPod"
                                if folder in self._missing else short(folder))
            row.add_prefix(Gtk.Image(icon_name="dialog-warning-symbolic" if folder in self._missing
                                     else "folder-music-symbolic"))
            remove = Gtk.Button(icon_name="list-remove-symbolic", valign=Gtk.Align.CENTER, css_classes=["flat", "circular"],
                                tooltip_text=f"Stop syncing {os.path.basename(folder)}")
            remove.connect("clicked", lambda *_, f=folder: self._remove_folder(f))
            row.add_suffix(remove)
            self.folders.add(row)
            self._folder_rows.append(row)
        self.folders.set_description("All the music in them goes to your iPod" if self.setup.folders else
                                     "Add a folder, and all the music in it goes to your iPod")
        self.syncing.set_visible(bool(self.setup.folders))
        left_out = len(self.window.choices.left_out)
        self.left_out_row.set_visible(left_out > 0)
        self.left_out_row.set_title(plural(left_out, "Deleted Song", "Deleted Songs"))
        songs = len({entry[2].lower() for entry in self.setup.songs.values()})
        self.sync_row.set_title(plural(songs, "Synced Song", "Synced Songs") if self.setup.synced else "Not Synced Yet")
        when = GLib.DateTime.new_from_unix_local(int(self.setup.synced))
        self.sync_row.set_subtitle("Last on " + when.format("%-d %B, %H:%M") if self.setup.synced else "")

    def _show_update_row(self, active):
        self._filling = True
        self.update_row.set_active(active)
        self._filling = False
        self.update_row.set_subtitle(
            "After you add songs and unplug your iPod, it asks to reboot. Press Select, the middle button" if active else
            "Without it, choose Settings → General Settings → Database → Update Now after adding songs")

    # ---- the choices

    def _save(self):
        """On this computer at once, and on the iPod in a thread."""
        try:
            self.setup.save(DATA)
        except OSError as e:
            self.window.toast(f"Your choice wasn’t saved: {explain(e)}")
        if self.window.writable:
            root, copy = self.found.root, self.setup.copy_for_ipod()
            self.window.write("setup", lambda: computer.save_copy(root, copy), "Your choices weren’t saved on your iPod")

    def _set(self, name, value):
        if not self._filling:
            setattr(self.setup.options, name, value)
            self._save()

    def _set_auto(self, value):
        if not self._filling:
            self.setup.auto = value
            self._save()

    def _on_update_row(self, row, _):
        if self._filling or not self.found:
            return
        wanted, root, running = row.get_active(), self.found.root, self.found.usb.rockbox_mode
        self._work(None, lambda _: music.set_updates_itself(root, wanted, running), lambda _: self._show_update_row(wanted))

    def _add_folders(self, paths):
        root = os.path.realpath(self.found.root)
        for path in paths:
            path = os.path.abspath(path)
            if (os.path.realpath(path) + "/").startswith(root + "/"):
                self.window.toast("That folder is on your iPod")
            elif path in self.setup.folders:
                self.window.toast(f"{os.path.basename(path)} is synced already")
            else:
                self.setup.folders.append(path)
        self._show_folders()
        self._save()

    def _remove_folder(self, folder):
        before = list(self.setup.folders), dict(self.setup.songs)
        setup = self.setup
        setup.forget_folder(folder)
        self._show_folders()
        self.window.show_songs()
        self._save()

        def undo():
            if self.setup is setup and self.found and not self.window.busy:
                setup.folders, setup.songs = before
                self._show_folders()
                self.window.show_songs()
                self._save()
        self.window.toast(f"{os.path.basename(folder)} isn’t synced any more. Its songs stay on your iPod", "Undo", undo)

    # ---- changing the iPod

    def _work(self, title, task, done, first=None):
        self.window.work(title, task, done, card=self.card, first=first)

    def add(self, paths, temporary=False):
        """temporary: only to try them, so they are kept apart from the other songs"""
        window = self.window
        if not window.can_write():
            return
        root, running, options = self.found.root, self.found.usb.rockbox_mode, music.Options(**vars(self.setup.options))
        setup, songs, choices = self.setup, list(window.songs), window.choices.copy()

        def task(progress):
            result = music.add(root, paths, options, progress, window.cancelled.is_set, running, window.gone.is_set, songs,
                               choices, temporary)
            if not result.lost:
                library.remember(root, setup.ipod, result.tags)
            return result

        def done(result):
            if result.brought_back:
                window.choices.bring_back(result.brought_back)
                window.save_choices()
            # songs from a sync folder belong to it, however they got there
            synced = {path: entry for path, entry in result.entries.items() if setup.holds(path)} if not temporary else {}
            if synced:
                setup.songs.update(synced)
                self._show_folders()
                self._save()
            self._report(result, setup)

        name = os.path.basename(paths[0].rstrip("/"))
        window.work(f"Adding {name}…" if len(paths) == 1 else "Adding Music…", task, done, None if temporary else self.card)

    def sync(self, auto=False):
        window = self.window
        if window.busy or not self.found or not self.setup.folders or (auto and not self.setup.auto):
            return
        root, running, options = self.found.root, self.found.usb.rockbox_mode, music.Options(**vars(self.setup.options))
        setup, folders, entries = self.setup, list(self.setup.folders), dict(self.setup.songs)
        songs, choices = list(window.songs), window.choices.copy()

        def task(progress):
            result = music.sync_folders(root, folders, entries, options, progress, window.cancelled.is_set, running,
                                        computer.synced_by_others(root, setup.ipod), window.gone.is_set, songs, choices)
            if not result.lost:
                library.remember(root, setup.ipod, result.tags)
            return result

        def first():  # something is copied
            if auto and window.pages.get_visible_child_name() == "overview":
                window.pages.set_visible_child(self)

        def done(result):
            setup.songs = result.entries
            if not result.cancelled and not result.lost:
                setup.synced = int(time.time())
            if self.setup is setup:
                self._missing = set(result.missing)
                self._show_folders()
                self._save()
            else:
                setup.save(DATA)
            self._report_sync(result)
            if result.gone and self.found:
                self._ask_about_gone(result.gone)
        self._work("Syncing…", task, done, first)

    # ---- songs that are deleted or merged elsewhere in the app

    def forget_songs(self, paths):
        """Songs were deleted from the iPod. paths: in lowercase"""
        self.setup.songs = {path: entry for path, entry in self.setup.songs.items() if entry[2].lower() not in paths}
        self._show_folders()
        self._save()

    def song_merged(self, gone, stays, there):
        """One song gave way to another, which is now at the last path."""
        for entry in self.setup.songs.values():
            if entry[2].lower() == gone.lower():
                entry[2:] = [there, -1, music.MERGED]
            elif entry[2].lower() == stays.lower():
                entry[2] = there
        self._show_folders()
        self._save()

    def _show_left_out(self):
        window, left_out = self.window, sorted(self.window.choices.left_out, key=lambda s: (s[1].casefold(), s[0].casefold()))
        dialog = Adw.PreferencesDialog(title="Deleted Songs", search_enabled=False)
        page = Adw.PreferencesPage()
        dialog.add(page)
        group = Adw.PreferencesGroup(description="You deleted these from your iPod, so a sync leaves them out")
        page.add(group)

        def bring_back(songs):
            if window.can_write():
                window.choices.bring_back(songs)
                window.save_choices()
                self._show_folders()
                return True
            return False
        every = Gtk.Button(label="Allow All", css_classes=["flat"], valign=Gtk.Align.CENTER)
        every.connect("clicked", lambda *_: bring_back(left_out) and dialog.close())
        group.set_header_suffix(every)
        for song in left_out:
            row = Adw.ActionRow(title=song[0], subtitle=" · ".join(x for x in song[1:3] if x), use_markup=False)
            button = Gtk.Button(label="Allow Again", valign=Gtk.Align.CENTER, css_classes=["flat"])
            button.connect("clicked", lambda *_, s=song, r=row: bring_back([s]) and group.remove(r))
            row.add_suffix(button)
            group.add(row)
        dialog.present(window)

    def _ask_about_gone(self, gone):
        setup = self.setup
        songs = sorted(set(gone.values()), key=str.casefold)
        count = plural(len(songs), "Song", "Songs")
        names = "\n".join(os.path.splitext(s)[0].removeprefix("Music/").replace("/", " · ") for s in songs)
        dialog = Adw.AlertDialog(
            heading=f"Remove {count} From Your iPod?", extra_child=listing(names),
            body="They were synced, but aren’t in your sync folders any more. If you keep them, they count as "
                 "uploaded by hand.")
        dialog.add_response("later", "Decide Later")
        dialog.add_response("keep", "Keep")
        dialog.add_response("remove", "Remove")
        dialog.set_response_appearance("remove", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_close_response("later")

        def forget():
            for path in gone:
                setup.songs.pop(path, None)
            if self.setup is setup:
                self._show_folders()
                self._save()

        def chosen(_dialog, response):
            if response == "later" or self.setup is not setup or not self.found:
                return
            if response == "keep":
                forget()
                return
            root, running = self.found.root, self.found.usb.rockbox_mode

            def done(_):
                forget()
                self.window.toast(f"Removed {plural(len(songs), 'song', 'songs')}")
            self.window.when_ready(lambda: self._work("Removing Songs…", lambda progress: music.remove(root, songs, running, progress), done))
        dialog.connect("response", chosen)
        dialog.present(self.window)

    # ---- telling what happened

    def _report(self, result, setup):
        text = summary(result)
        if text and result.added and self.found:
            self.window.toast(text, "Undo", lambda: self._undo(result, setup), timeout=10)
        elif text:
            self.window.toast(text)
        elif not result.problems:
            self.window.toast("There is no music or theme in it")
        if len(result.problems) == 1 and not result.added and not result.replaced:
            name, why = result.problems[0]
            self.window.toast(f"“{name}” wasn’t added: {why}", timeout=8)
        elif result.problems:
            self._show_problems(result)

    def _report_sync(self, result):
        text = summary(result)
        if result.problems:
            # the same ones come back every time, so they don't get in the way
            failed = plural(len(result.problems), "problem", "problems")
            self.window.toast(f"{text}, {failed}" if text else failed.capitalize(), "Details",
                              lambda: self._show_problems(result), timeout=10)
        else:
            self.window.toast(text or "Your iPod is up to date")

    def _show_problems(self, result):
        dialog = Adw.AlertDialog(heading="Not Everything Was Added",
                                 extra_child=listing("\n".join(f"{name}: {why}" for name, why in result.problems)))
        dialog.add_response("close", "Close")
        dialog.present(self.window)

    def _undo(self, result, setup):
        if self.window.busy or not self.found or self.setup is not setup:
            self.window.toast("Wait until your iPod is done" if self.window.busy else "Your iPod isn’t connected")
            return
        root = self.found.root

        def done(_):
            added = set(result.added)
            setup.songs = {path: entry for path, entry in setup.songs.items() if entry[2] not in added}
            self._show_folders()
            self._save()
            self.window.toast(f"Removed {plural(len(result.added), 'song', 'songs')}")
        self._work("Removing Them Again…", lambda _: music.undo(root, result), done)

    # ---- choosing

    def choose_folders(self, temporary=False):
        self._choose(Gtk.FileDialog(title="Add Folders"), "select_multiple_folders", lambda paths: self.add(paths, temporary))

    def choose_files(self, temporary=False):
        kinds = Gtk.FileFilter(name="Music")
        for extension in sorted(music.PLAYABLE | {"zip"}):
            kinds.add_suffix(extension)
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(kinds)
        self._choose(Gtk.FileDialog(title="Add Songs", filters=filters), "open_multiple", lambda paths: self.add(paths, temporary))

    def _choose(self, dialog, method, use):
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
                use(paths)
        getattr(dialog, method)(self.window, None, chosen)


def short(path):
    home = os.path.expanduser("~")
    return "~" + path[len(home):] if path.startswith(home + "/") else path


def summary(result):
    """What was done, in one line. Empty if there is nothing to say."""
    parts = []
    if result.added:
        parts.append(f"Added {plural(len(result.added), 'song', 'songs')}")
    if result.replaced:
        parts.append(f"Replaced {plural(len(result.replaced), 'song', 'songs')}")
    if result.present:
        count = len(result.present)
        parts.append(f"{count} {'was' if count == 1 else 'were'} already there" if parts else
                     f"{plural(count, 'song was', 'songs were')} already on your iPod")
    if result.promoted:
        parts.append(f"{plural(len(result.promoted), 'temporary song is', 'temporary songs are')} permanent now")
    if result.outdated:
        parts.append(f"{plural(len(result.outdated), 'changed song', 'changed songs')} not replaced")
    if result.missing:
        parts.append(f"{plural(len(result.missing), 'folder', 'folders')} not found or empty")
    if result.cancelled:
        parts = ["Stopped", *parts] if parts else ["Nothing was added"]
    return ", ".join(p if i == 0 else p[0].lower() + p[1:] for i, p in enumerate(parts))


class _Card:
    """Shows work on this page instead of the place to drop files."""

    def __init__(self, page):
        self.page = page
        self.update = page.busy_card.update

    def start(self, title):
        self.page.busy_card.start(title)
        self.page.top.set_visible_child_name("busy")

    def stop(self):
        self.page.top.set_visible_child_name("drop")

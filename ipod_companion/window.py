import contextlib
import os
import threading
import traceback

from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango

from . import APP_ID, choices, computer, device, disk, equalizer, library, music, options, playlists, rockbox, shortcuts
from .disk import writing
from .models import feature_names
from .option_rows import NAME, SHORTCUTS, Model
from .player import DialogPlayer, Player, PlayerBar
from .playlists_page import PlaylistsPage
from .report import gather
from .settings_page import SettingsPage
from .songs_page import SongsPage
from .storage import ART, MEDIA, MUSIC, ORDER, OTHER, SYSTEM, THEMES, TITLES
from .themes import change_settings, current_settings, write_file
from .themes_page import DATA, ThemesPage, explain
from .upload_page import UploadPage
from .widgets import BusyBar, IpodPicture, Ranking, StorageBar, Tile, chips, number, percent, plural

POLL = 2             # seconds; only while waiting for something GIO doesn't announce
PATIENCE = 40        # how long an iPod may take to show its disk (Rockbox needs about 15 seconds)
AUTOMOUNT = 8        # how long GNOME may take to open it before offering to
# Rockbox 4.0 doesn't tell the card to finish saving when it is ejected
SETTLE = 30

FILE_SYSTEMS = {"vfat": "FAT32", "msdos": "FAT", "exfat": "exFAT", "hfsplus": "HFS+", "hfs": "HFS"}


class Window(Adw.ApplicationWindow):
    def __init__(self, app, monitor, demo=None):
        super().__init__(application=app, title="iPod Companion", default_width=1080, default_height=820,
                         width_request=360, height_request=300)
        self.monitor = monitor
        self.demo = demo            # stands in for a connected iPod, for development
        self.found = None
        self.report = None
        self._job = 0               # the current read; older ones are thrown away
        self._waited = 0
        self._mounted_by_us = False
        self._poll = 0
        self._ejecting = False
        self._ejected = False
        self._settle = 0
        self._settle_timer = 0
        self.busy = False           # a page is changing files
        self.interrupted = False    # it was pulled out while the app wrote to it
        self._repairing = False
        self._repaired = False      # just now
        self._wanted = []           # to do once the iPod is ready: (page or None, function)
        self._readers = []          # threads
        self._write_lock = threading.Lock()
        self._writes = {}           # name -> number of the newest one
        self.cancelled = threading.Event()  # the work that is being done
        self.gone = threading.Event()       # the iPod was pulled out since it started
        # what is on the iPod, for all pages
        self.songs, self.playlists, self.choices = [], [], choices.Choices()
        self._elsewhere = lambda path: False
        self.model = Model()        # Rockbox's settings
        self.presets = {}           # of the equalizer
        self.player = Player()
        self.preview = Player()     # for listening to one song in a dialog
        self._resume = False        # the player was paused for that
        self.new_theme = None       # chosen, but Rockbox has to restart to show it

        self.toasts = Adw.ToastOverlay()
        self.set_content(self.toasts)
        view = Adw.ToolbarView()
        self.toasts.set_child(view)

        header = Adw.HeaderBar()
        self.title = Adw.WindowTitle(title="iPod Companion")
        self.pages = Adw.ViewStack()
        self.switcher = Adw.ViewSwitcher(stack=self.pages, policy=Adw.ViewSwitcherPolicy.WIDE)
        self.header = header
        header.set_title_widget(self.title)
        self.files_button = Gtk.Button(icon_name="folder-open-symbolic", tooltip_text="Open in Files",
                                       action_name="win.files")
        header.pack_start(self.files_button)
        menu = Gio.Menu()
        menu.append("Read Again", "win.refresh")
        menu.append("Copies of Removed Themes", "win.copies")
        about = Gio.Menu()
        about.append("Keyboard Shortcuts", "app.shortcuts")
        about.append("About iPod Companion", "app.about")
        menu.append_section(None, about)
        header.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu, primary=True,
                                       tooltip_text="Main Menu"))
        self.eject_button = Gtk.Button(icon_name="media-eject-symbolic", tooltip_text="Eject",
                                       action_name="win.eject")
        header.pack_end(self.eject_button)
        view.add_top_bar(header)
        self.banner = Adw.Banner()
        view.add_top_bar(self.banner)

        self.probe = Gtk.Box(css_classes=["accent-probe"])
        view.add_bottom_bar(self.probe)
        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, vexpand=True)
        self.status = Adw.StatusPage()
        self.stack.add_named(self.status, "status")
        self.overview = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.pages.add_titled_with_icon(self.overview, "overview", "Overview", APP_ID + "-symbolic")
        self.upload = UploadPage(self)
        self.upload_tab = self.pages.add_titled_with_icon(self.upload, "upload", "Upload", "document-send-symbolic")
        self.songs_page = SongsPage(self)
        self.songs_tab = self.pages.add_titled_with_icon(self.songs_page, "music", "Music", "audio-x-generic-symbolic")
        self.playlists_page = PlaylistsPage(self)
        self.playlists_tab = self.pages.add_titled_with_icon(self.playlists_page, "playlists", "Playlists",
                                                             "view-list-symbolic")
        self.themes = ThemesPage(self)
        self.themes_tab = self.pages.add_titled_with_icon(self.themes, "themes", "Themes",
                                                          "applications-graphics-symbolic")
        self.settings_page = SettingsPage(self)
        self.settings_tab = self.pages.add_titled_with_icon(self.settings_page, "settings", "Settings", "emblem-system-symbolic")
        self.pages.connect("notify::visible-child", self._on_page)
        self.stack.add_named(self.pages, "overview")

        self.changes_bar = self._make_changes_bar()
        view.add_bottom_bar(self.changes_bar)
        self.model.connect("changed", lambda *_: self._show_changes())
        self.busy_bar = BusyBar(self.cancelled.set)
        view.add_bottom_bar(self.busy_bar)
        self.player_bar = PlayerBar(self.player, set_volume=self._set_volume)
        view.add_bottom_bar(self.player_bar)
        for player in (self.player, self.preview):
            player.connect("failed", lambda _player, text: self.toast(text))

        # on a narrow window the tabs are at the bottom
        self.bottom_switcher = Adw.ViewSwitcherBar(stack=self.pages)
        view.add_bottom_bar(self.bottom_switcher)
        narrow = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 860sp"))
        narrow.connect("apply", lambda *_: self._sync_tabs(True))
        narrow.connect("unapply", lambda *_: self._sync_tabs(False))
        self._narrow = False
        self.add_breakpoint(narrow)

        # music and themes can be dropped anywhere
        self.drop_text = Adw.StatusPage(icon_name="folder-download-symbolic", css_classes=["drop-hint"])
        self.drop_hint = Gtk.Revealer(transition_type=Gtk.RevealerTransitionType.CROSSFADE, can_target=False,
                                      child=self.drop_text)
        overlay = Gtk.Overlay(child=self.stack)
        overlay.add_overlay(self.drop_hint)
        view.set_content(overlay)
        drop = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        drop.connect("accept", lambda _target, drop: self._takes_files() and drop.get_formats().contain_gtype(Gdk.FileList))
        drop.connect("enter", self._on_drag)
        drop.connect("leave", lambda *_: self.drop_hint.set_reveal_child(False))
        drop.connect("drop", self._on_drop)
        self.add_controller(drop)

        for name, callback in (("refresh", self._refresh), ("files", self._open_files),
                               ("eject", self._eject), ("mount", self._mount), ("repair", self._repair), ("copies", self._open_copies)):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", callback)
            self.add_action(action)

        action = Gio.SimpleAction.new("page", GLib.VariantType.new("s"))
        action.connect("activate", lambda _action, name: self._go_to(name.get_string()))
        self.add_action(action)

        style = Adw.StyleManager.get_default()
        self._handlers = [(style, style.connect("notify::dark", self._sync_style)),
                          (style, style.connect("notify::accent-color", self._sync_style))]
        self._sync_style(style)
        for signal in ("mount-added", "mount-removed", "volume-added", "volume-removed",
                       "drive-connected", "drive-disconnected"):
            self._handlers.append((monitor, monitor.connect(signal, lambda *_: self.sync())))
        self.connect("close-request", self._on_close)
        self.sync()

    def holds_back(self):
        """Whether something would be lost by closing the app now"""
        return self.busy or bool(self.model.pending and self.writable)

    def _on_close(self, *_):
        if self.busy:
            self.toast("Wait until your iPod is done")
            return True
        if self.model.pending and self.writable:
            self._ask_about_changes(self.close)
            return True
        for source, handler in self._handlers:
            source.disconnect(handler)
        self._handlers = []
        self._stop_waiting()
        self._stop_settling()
        self._job += 1
        self.stop_playing()
        return False

    def _sync_style(self, style, *_):
        # with a blue accent the music is blue, so the covers get another color. Asked
        # from the style sheet, because an accent can also be set there.
        accent = self.probe.get_color()
        for name, wanted in (("dark", style.get_dark()), ("cool-accent", accent.blue > accent.red)):
            (self.add_css_class if wanted else self.remove_css_class)(name)

    # ---- the tabs

    def _sync_tabs(self, narrow=None):
        if narrow is not None:
            self._narrow = narrow
            self.songs_page.set_narrow(narrow)
            self.player_bar.set_narrow(narrow)
        tabs = self.stack.get_visible_child_name() == "overview" and self.themes_tab.get_visible()
        self.header.set_title_widget(self.switcher if tabs and not self._narrow else self.title)
        self.bottom_switcher.set_reveal(tabs and self._narrow)

    def _go_to(self, name):
        if self.stack.get_visible_child_name() == "overview" and (name == "overview" or self.themes_tab.get_visible()):
            self.pages.set_visible_child_name(name)

    def _on_page(self, *_):
        if self.pages.get_visible_child() is self.themes:
            self.themes.show()

    def _takes_files(self):
        return bool(self.stack.get_visible_child_name() == "overview" and self.themes_tab.get_visible()
                    and self.report and self.writable)

    @property
    def writable(self):
        return bool(self.found and not self.found.readonly and not self.interrupted)

    def can_write(self):
        """Whether something can be changed on the iPod now. Tells the user if not."""
        if self.writable and not self.busy:
            return True
        self.toast("Your iPod isn’t connected" if not self.found else "Wait until your iPod is done" if self.busy else
                   "Your iPod needs a repair first")
        return False

    def _on_drag(self, *_):
        trying = self.pages.get_visible_child() is self.songs_page
        self.drop_text.set_title("Drop to Try These Songs" if trying else "Drop to Add to Your iPod")
        self.drop_text.set_description("They stay apart from your other music until you keep them" if trying else None)
        self.drop_hint.set_reveal_child(True)
        return Gdk.DragAction.COPY

    def _on_drop(self, _target, files, *_):
        self.drop_hint.set_reveal_child(False)
        paths = [f.get_path() for f in files.get_files()]
        if not all(paths):
            self.toast("Download it first, then drop the file")
        return self.add([p for p in paths if p])

    def add(self, paths):
        """Add dropped files: music or themes, whichever they are."""
        if not paths:
            return False
        if self.busy:
            self.toast("Wait until your iPod is done")
            return False
        here = self.pages.get_visible_child()

        def work():  # looking into large folders and zips takes a moment
            kinds = [music.kind(p) for p in paths]
            GLib.idle_add(sorted_out, kinds)

        def sorted_out(kinds):
            # what is neither goes to the page being looked at, which explains it
            neither = "theme" if here is self.themes else "music"
            for page, kind in ((self.songs_page if here is self.songs_page else self.upload, "music"), (self.themes, "theme")):
                found = [p for p, k in zip(paths, kinds) if (k or neither) == kind]
                if found:
                    self.when_ready(lambda page=page, found=found: page.add(found), page)

        threading.Thread(target=work, daemon=True).start()
        return True

    def when_ready(self, run, page=None):
        """Do something once an iPod is connected and read, and nothing else is being done. page: to show for it"""
        self._wanted.append((page, run))
        self._do_wanted()

    def _do_wanted(self):
        while self._wanted and not self.busy and not self.interrupted and self.stack.get_visible_child_name() == "overview":
            page, run = self._wanted.pop(0)
            if self._takes_files():
                if page:
                    self.pages.set_visible_child(page)
                run()

    def set_busy(self, busy):
        if busy and not self.busy:
            self.toasts.dismiss_all()  # their buttons are about how it was before
        self.busy = busy
        for name in ("refresh", "eject"):
            self.lookup_action(name).set_enabled(not busy and bool(self.report))
        self._allow()
        self._show_changes()
        if not busy and self._wanted:
            GLib.idle_add(self._do_wanted)

    def _allow(self):
        for page in (self.upload, self.songs_page, self.playlists_page, self.settings_page):
            page.allow()

    # ---- changing the iPod

    def work(self, title, task, done, card=None, first=None):
        """Run task(progress) in a thread, then done(result). Problems are shown.

        title: None if there is nothing to wait for. card: shows how far it is, by default a bar below the page.
        first: called as soon as there is progress. The task should look at self.cancelled and self.gone.
        """
        card = card or self.busy_bar
        self.cancelled.clear()
        self.gone.clear()
        if title:
            card.start(title)
        self.set_busy(True)
        shown = [-1.0, ""]

        def progress(share, name=""):
            if shown[0] < 0 and first:
                GLib.idle_add(first)
            if share - shown[0] >= 0.002 or name != shown[1]:
                shown[:] = share, name
                GLib.idle_add(card.update, share, os.path.splitext(name)[0])

        def work():
            try:
                result, error = task(progress), None
            except Exception as e:
                result, error = None, explain(e)
            GLib.idle_add(finish, result, error)

        def finish(result, error):
            card.stop()
            self.set_busy(False)
            if error:
                self.toast(error)
            else:
                done(result)
            if self.found:
                self.refresh_quietly()

        threading.Thread(target=work, daemon=True).start()

    def write(self, name, task, problem, marked=False):
        """Write something small in a thread. name: if there are more with this name, only the newest one is written.
        marked: mark the iPod as being written to, for a task that doesn't do it"""
        root = self.found.root
        count = self._writes[name] = self._writes.get(name, 0) + 1

        def work():
            with self._write_lock:
                if name and count != self._writes[name]:
                    return
                try:
                    if music.connected(root):
                        with writing(root) if marked else contextlib.nullcontext():
                            task()
                except OSError as e:
                    if music.connected(root):
                        GLib.idle_add(self.toast, f"{problem}: {explain(e)}")
        self.start_reading(work, writes=True)

    def save_choices(self):
        if self.writable:
            root, data = self.found.root, self.choices.dump()
            self.write("choices", lambda: choices.save(root, data), "Your answers weren’t saved")

    # ---- Rockbox's settings

    def _make_changes_bar(self):
        box = Gtk.Box(spacing=12, css_classes=["busy-bar"])
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, valign=Gtk.Align.CENTER)
        self.changes_label = Gtk.Label(xalign=0, css_classes=["heading"])
        text.append(self.changes_label)
        text.append(Gtk.Label(label="Rockbox uses them after a restart, which it offers when you unplug the iPod", xalign=0,
                              css_classes=["caption", "dim-label"], ellipsize=Pango.EllipsizeMode.END))
        box.append(text)
        discard = Gtk.Button(label="Discard", valign=Gtk.Align.CENTER)
        discard.connect("clicked", lambda *_: self.model.discard())
        box.append(discard)
        apply = Gtk.Button(label="Apply", valign=Gtk.Align.CENTER, css_classes=["suggested-action"])
        apply.connect("clicked", lambda *_: self.apply_settings())
        box.append(apply)
        return Gtk.Revealer(child=box, transition_type=Gtk.RevealerTransitionType.SLIDE_UP)

    def _show_changes(self):
        count = self.model.count
        if count:
            self.changes_label.set_label(plural(count, "changed setting", "changed settings"))
        self.changes_bar.set_reveal_child(count > 0 and not self.busy)

    def apply_settings(self, then=None):
        """Write the changes. then: something to do when they are on the iPod"""
        if not self.model.pending or not self.can_write():
            return
        root, running = self.found.root, self.found.usb.rockbox_mode
        new, forget = self.model.lines()
        name, entries = self.model.pending.get(NAME), self.model.pending.get(SHORTCUTS)

        def task(_progress):
            with writing(root):
                if name is not None:
                    write_file(os.path.join(root, rockbox.NAME), (name or "Rockbox!").encode() + b"\n")
                if entries is not None:
                    shortcuts.write(root, entries)
                change_settings(root, new, forget, running and bool(new or forget or entries is not None))

        def done(_):
            only_name = set(self.model.pending) == {NAME}
            self.model.saved.update(self.model.pending)
            self.model.discard()
            self.toast("Saved" if only_name or not running else
                       "Saved. When you unplug your iPod it asks to reboot. Press Select, the middle button", timeout=8)
            if then:
                GLib.idle_add(then)
        self.work("Saving Settings…", task, done)

    def _ask_about_changes(self, then):
        """Before the iPod is ejected or the app is closed"""
        dialog = Adw.AlertDialog(heading="Apply Your Changes?",
                                 body=f"{plural(self.model.count, 'setting', 'settings')} of Rockbox "
                                      f"{'was' if self.model.count == 1 else 'were'} changed, but not saved on your iPod.")
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("discard", "Discard")
        dialog.add_response("apply", "Apply")
        dialog.set_response_appearance("discard", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_response_appearance("apply", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("apply")
        dialog.set_close_response("cancel")

        def answered(_dialog, response):
            if response == "discard":
                self.model.discard()
                GLib.idle_add(then)
            elif response == "apply":
                self.apply_settings(then)
        dialog.connect("response", answered)
        self.present_alert(dialog)

    def show_look(self):
        """How Rockbox looks belongs to the theme, so it is in that tab."""
        self.pages.set_visible_child(self.themes)
        self.themes.open_look()

    # ---- playing

    def play(self, songs, start=0, context=""):
        if not self.player.available:
            self.toast("The parts for playing music aren’t installed")
        elif self.found:
            self.player.play(self.found.root, songs, start, context)

    def listen(self, song):
        """Play or pause a single song in a dialog. What was playing waits until the dialog is closed."""
        if self.preview.song and self.preview.song.path == song.path:
            self.preview.toggle()
        elif self.found and self.preview.available:
            if self.player.playing:
                self.player.toggle()
                self._resume = True
            self.preview.play(self.found.root, [song])

    def end_preview(self):
        self.preview.stop()
        if self._resume and self.player.song and not self.player.playing:
            self.player.toggle()
        self._resume = False

    def stop_playing(self):
        self._resume = False
        self.preview.stop()
        self.player.stop()

    def forget_playing(self, paths=None):
        """Songs are about to be deleted or moved. paths: None for all"""
        if paths is None:
            self.stop_playing()
        else:
            self.preview.stop()
            self.player.forget(paths)

    def _set_volume(self, volume):
        self.player.set_volume(volume)
        self.preview.set_volume(volume)

    # ---- dialogs. They cover the controls of the player, so they have their own

    def page_dialog(self, title, page):
        dialog = Adw.Dialog(title=title, content_width=640, content_height=560)
        view = Adw.ToolbarView(content=page)
        view.add_top_bar(Adw.HeaderBar())
        controls = DialogPlayer(self)
        view.add_bottom_bar(controls)
        dialog.set_child(view)
        dialog.connect("closed", lambda *_: controls.release())
        return dialog

    def present_alert(self, dialog):
        controls = DialogPlayer(self, simple=True)
        child = dialog.get_extra_child()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        dialog.set_extra_child(box)
        if child:
            box.append(child)
        box.append(controls)
        # without a song to control it would only be a gap
        box.set_visible(bool(child or self.player.song))
        dialog.connect("closed", lambda *_: controls.release())
        dialog.present(self)

    # ---- which iPod, and what state it is in

    def sync(self):
        found = self.demo or device.find()
        if found and found.root:
            self._stop_waiting()
            self._stop_settling()
            self._ejected = False
            if not self.found or (found.root, found.usb.path) != (self.found.root, self.found.usb.path):
                self.found, self.report = found, None
                self._read()
            return
        self.found = self.report = None
        self._job += 1
        self.themes.set_ipod(None)
        self.upload.set_ipod(None)
        self.interrupted = False
        self.cancelled.set()  # nothing to write to
        self.gone.set()
        self.stop_playing()
        self.songs, self.playlists = [], []
        if self.model.pending and not self._repairing:
            self.toast("Your changes to Rockbox’s settings weren’t applied")
        self.model.discard()
        self.settings_page.leave()
        if found and self._repairing:
            self._show_busy("Repairing Your iPod…", "Keep it connected. This can take a few minutes.")
            return
        if found:
            if self._ejected or self._ejecting:
                self._show_ejected()
            elif self._waited < AUTOMOUNT:
                self._show_connecting()
            elif not self._mounted_by_us and automount_wanted():
                self._mount()  # GNOME missed it, which happens after an iPod was pulled out
            else:
                self._show_status("drive-harddisk-usb-symbolic", "Your iPod Isn’t Open",
                                  "Open it to see what’s on it.", ("Open iPod", "win.mount"))
            self._wait()
        elif device.is_plugged_in():
            if self._ejected or self._ejecting:
                self._show_ejected()
            elif self._waited < PATIENCE:
                self._show_connecting()
            else:
                self._show_status("drive-harddisk-usb-symbolic", "No Disk on Your iPod",
                                  "It is connected, but it doesn’t show its disk. Unplug it and connect it again.")
            self._wait()
        else:
            self._stop_waiting()
            self._stop_settling()
            self._ejected = False
            self.new_theme = None
            self._show_status(APP_ID + "-symbolic", "No iPod Connected",
                              "Connect your iPod with its USB cable.")

    def _wait(self):
        if not self._poll:
            self._poll = GLib.timeout_add_seconds(POLL, self._on_poll)

    def _stop_waiting(self):
        self._waited = 0
        self._mounted_by_us = False
        if self._poll:
            GLib.source_remove(self._poll)
            self._poll = 0

    def _on_poll(self):
        self._waited += POLL
        self.sync()
        return bool(self._poll)

    # ---- pages

    def _show_status(self, icon, title, description="", button=None):
        self._set_actions(False)
        self.banner.set_revealed(False)
        self.status.set_paintable(None)
        self.status.set_icon_name(icon)
        self.status.set_title(title)
        self.status.set_description(description)
        self.status.set_child(Gtk.Button(label=button[0], action_name=button[1], halign=Gtk.Align.CENTER,
                                         css_classes=["pill", "suggested-action"]) if button else None)
        self.lookup_action("mount").set_enabled(bool(button))
        self.stack.set_visible_child_name("status")
        self._sync_tabs()

    def _show_busy(self, title, description=""):
        self._show_status(None, title, description)
        self.status.set_paintable(Adw.SpinnerPaintable(widget=self.status))

    def _show_connecting(self):
        self._show_busy("Connecting to Your iPod…", "This can take a few seconds.")

    def _show_ejected(self):
        if self._settle > 0:
            self._show_busy("Finishing Up…", f"Keep your iPod connected for {self._settle} more "
                                             f"second{'' if self._settle == 1 else 's'}.")
        else:
            self._show_status("object-select-symbolic", "You Can Unplug Your iPod",
                              "It asks to reboot then. Press Select, the middle button, to see "
                              f"{GLib.markup_escape_text(self.new_theme)}." if self.new_theme else "")

    def _set_actions(self, enabled):
        for name in ("refresh", "files", "eject"):
            self.lookup_action(name).set_enabled(enabled)
        self.files_button.set_visible(enabled)
        self.eject_button.set_visible(enabled)

    # ---- reading

    def _read(self):
        self._job += 1
        job, found, repaired = self._job, self.found, self._repaired
        self._repaired = False
        if not self.report:
            self._show_busy("Reading Your iPod…")
        self.lookup_action("refresh").set_enabled(False)

        def work():
            try:
                report, error = gather(found, lambda: job != self._job), None
                if report and repaired:
                    disk.repaired(found.root)
                if report and report.rockbox:
                    report.extra["interrupted"] = disk.interrupted(found.root)
                    report.extra["upload"] = self.upload.read(found)
                    ipod = report.extra["upload"].ipod
                    report.extra["songs"] = library.read(found.root, report.usage.songs, ipod, lambda: job != self._job)
                    with self._write_lock:  # not while one is being changed
                        report.extra["playlists"] = playlists.read(found.root, [s.path for s in report.extra["songs"]])
                    report.extra["settings"] = read_settings(found.root)
                    report.extra["choices"] = choices.Choices.load(found.root)
                    report.extra["elsewhere"] = computer.synced_by_others(found.root, ipod)
            except Exception as e:  # an odd file must not leave the window waiting forever
                report, error = None, getattr(e, "strerror", None) or str(e) or type(e).__name__
                if not isinstance(e, OSError):
                    traceback.print_exc()
            GLib.idle_add(done, report, error)

        def done(report, error):
            if job != self._job:
                return
            if report:
                self.report = report
                self._show_report(report)
            else:
                self._show_status("dialog-warning-symbolic", "Your iPod Can’t Be Read",
                                  GLib.markup_escape_text(error or ""), None)
                self.lookup_action("refresh").set_enabled(True)

        self.start_reading(work)

    def start_reading(self, work, writes=False):
        """Run work in a thread. While one runs, the iPod is in use and can't be ejected.

        writes: also finish it when the app is closed
        """
        thread = threading.Thread(target=work, daemon=not writes)
        self._readers = [t for t in self._readers if t.is_alive()] + [thread]
        thread.start()

    def refresh_quietly(self):
        """The sizes changed; read them again without leaving the current page."""
        if self.found and self.report:
            found = self.demo or device.find()
            if found and found.root == self.found.root:
                self.found = found  # it can have become read-only
            self._read()

    def _refresh(self, *_):
        if self.pages.get_visible_child() is self.themes:
            self.themes.reload()
        found = self.demo or device.find()
        if self.found and found and found.root == self.found.root:
            self.found = found
            self._read()

    def _show_report(self, r):
        position = self.overview.get_vadjustment().get_value()
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=30,
                       margin_top=18, margin_bottom=36, margin_start=12, margin_end=12)
        page.append(self._hero(r))
        page.append(self._storage(r))
        for section in (self._music(r), self._features(r), self._about_ipod(r)):
            if section:
                page.append(section)
        self.overview.set_child(Adw.Clamp(maximum_size=720, child=page))
        GLib.idle_add(lambda: self.overview.get_vadjustment().set_value(position))

        self._sync_style(Adw.StyleManager.get_default())
        self._set_actions(True)
        self.set_busy(self.busy)
        self.interrupted = r.extra.get("interrupted", False)
        for tab in (self.upload_tab, self.songs_tab, self.playlists_tab, self.themes_tab, self.settings_tab):
            tab.set_visible(bool(r.rockbox))
        if r.rockbox:
            new = not self.upload.found
            if new:
                self.choices = r.extra["choices"]  # after that, what is known here is newer
            self.themes.set_ipod(r)
            self.upload.set_ipod(r)
            self.songs, self.playlists, self._elsewhere = (r.extra[n] for n in ("songs", "playlists", "elsewhere"))
            self.show_songs()
            self.playlists_page.show_playlists()
            saved, files, self.presets = r.extra["settings"]
            self.model.load(saved, files, keep=not new)
            self.settings_page.show_settings()
            if self.writable:
                self.when_ready(self.songs_page.ask_similar)
            self._on_page()
        else:
            self.pages.set_visible_child_name("overview")
        repair = self.interrupted or r.found.readonly
        self.banner.set_button_label("Repair…" if repair and not self.demo else None)
        self.banner.set_action_name("win.repair" if repair else None)
        if self.interrupted:
            self.banner.set_title("Your iPod was unplugged while it was written to. Repair it before you go on")
        elif r.found.readonly:
            self.banner.set_title("Your iPod can only be read. Its file system may need a repair")
        elif r.found.usb.may_stall:
            self.banner.set_title("Copying to and from Rockbox may stall: transfers aren’t limited to "
                                  f"{device.SAFE_REQUEST_KB} KB")
        self.banner.set_revealed(repair or r.found.usb.may_stall)
        self.stack.set_visible_child_name("overview")
        self._sync_tabs()
        self._do_wanted()

    def show_songs(self):
        """The songs, or what is known about them, changed."""
        synced = {entry[2].lower() for entry in self.upload.setup.songs.values()}
        library.set_kinds(self.songs, synced, self._elsewhere)
        self.songs_page.show_songs()

    def _hero(self, r):
        used = r.usage.total - r.usage.free
        box = Adw.WrapBox(child_spacing=30, line_spacing=18, align=0.5, margin_top=6, vexpand=False)
        picture = IpodPicture()
        picture.set_level(used / r.usage.total if r.usage.total else 0)
        box.append(picture)

        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, valign=Gtk.Align.CENTER)
        text.append(Gtk.Label(label=r.name, xalign=0, wrap=True, css_classes=["title-1"]))
        details = ", ".join(x for x in (r.model.generation, r.model.year) if x)
        text.append(Gtk.Label(label=f"{r.model.name} · {details}" if details else r.model.name, xalign=0, wrap=True,
                              css_classes=["dim-label"]))
        badges = Gtk.Box(spacing=6, margin_top=4)
        if r.rockbox:
            badges.append(Gtk.Label(label=f"Rockbox {r.rockbox.version}", css_classes=["badge"]))
        if not r.found.usb.rockbox_mode:
            badges.append(Gtk.Label(label="Apple Disk Mode", css_classes=["badge"]))
        text.append(badges)
        text.append(Gtk.Label(label=f"{GLib.format_size(r.usage.free)} free", xalign=0, margin_top=10,
                              css_classes=["title-2", "numeric"]))
        text.append(Gtk.Label(label=f"of {GLib.format_size(r.usage.total)}", xalign=0, css_classes=["dim-label"]))
        box.append(text)
        return box

    def _storage(self, r):
        usage = r.usage
        songs = sum(n for _, n, _ in usage.formats)
        notes = {
            MUSIC: plural(songs, "song", "songs"),
            ART: plural(usage.files[ART], "cover", "covers"),
            MEDIA: plural(usage.files[MEDIA], "file", "files"),
            THEMES: "What Rockbox can look like",
            SYSTEM: "Rockbox and iPod software" if r.rockbox else "iPod software",
            OTHER: plural(usage.files[OTHER], "file", "files"),
        }
        group = Adw.PreferencesGroup(title="Storage")
        bar = StorageBar()
        bar.set_parts([(kind, TITLES[kind], usage.sizes[kind]) for kind in ORDER] + [("free", "Free Space", usage.free)])
        rows = {}

        def point(key):
            bar.highlight(key)
            for kind, row in rows.items():
                (row.add_css_class if kind == key else row.remove_css_class)("pointed")

        holder = Gtk.Box(css_classes=["storage-box"])
        bar.set_hexpand(True)
        holder.append(bar)
        group.add(Adw.PreferencesRow(child=holder, activatable=False, focusable=False))
        for kind in (*ORDER, "free"):
            size = usage.free if kind == "free" else usage.sizes[kind]
            if not size:
                continue
            row = Adw.ActionRow(title=TITLES.get(kind, "Free Space"), subtitle=notes.get(kind, ""))
            row.add_prefix(Gtk.Box(css_classes=["swatch", kind], valign=Gtk.Align.CENTER))
            row.add_suffix(Gtk.Label(label=percent(size / usage.total), css_classes=["dim-label", "numeric"]))
            row.add_suffix(Gtk.Label(label=GLib.format_size(size), css_classes=["numeric"], width_chars=9, xalign=1))
            motion = Gtk.EventControllerMotion()
            motion.connect("enter", lambda *_a, k=kind: point(k))
            motion.connect("leave", lambda *_: point(""))
            row.add_controller(motion)
            rows[kind] = row
            group.add(row)
        bar.connect("hovered", lambda _bar, key: point(key))
        return group

    def _music(self, r):
        songs = sum(n for _, n, _ in r.usage.formats)
        if not songs:
            return None
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        group = Adw.PreferencesGroup(title="Music")
        box.append(group)
        tiles = [(number(songs), "Songs")]
        if r.library:
            hours, minutes = r.library.seconds // 3600, r.library.seconds // 60 % 60
            tiles += [(number(r.library.albums), "Albums"), (number(r.library.artists), "Artists"),
                      (f"{number(hours)} h {minutes} min" if hours else f"{minutes} min", "Playing Time")]
            flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True, column_spacing=12,
                               row_spacing=12, min_children_per_line=2, max_children_per_line=4)
            for value, caption in tiles:
                flow.append(Gtk.FlowBoxChild(child=Tile(value, caption), focusable=False, css_classes=["plain"]))
            group.add(flow)

        details = Adw.PreferencesGroup()
        if r.last_song:
            title, artist = r.last_song
            row = Adw.ActionRow(title="Last Played", subtitle=f"{title} — {artist}" if artist else title,
                                use_markup=False, css_classes=["property"])
            row.add_prefix(Gtk.Image(icon_name="media-playback-start-symbolic"))
            details.add(row)
        for name, count, size in r.usage.formats:
            row = Adw.ActionRow(title=name, subtitle=plural(count, "song", "songs"))
            row.add_prefix(Gtk.Image(icon_name="audio-x-generic-symbolic"))
            row.add_suffix(Gtk.Label(label=GLib.format_size(size), css_classes=["numeric"]))
            details.add(row)
        box.append(details)

        if r.library and len(r.library.top_artists) > 1:
            artists = Adw.PreferencesGroup(title="Artists with the Most Songs", margin_top=18)
            artists.add(Adw.PreferencesRow(child=Ranking(r.library.top_artists, "songs"),
                                           activatable=False, focusable=False))
            box.append(artists)
        return box

    def _features(self, r):
        names = feature_names(r.rockbox.features) if r.rockbox else []
        if not names:
            return None
        group = Adw.PreferencesGroup(title="Features")
        group.add(chips(names))
        return group

    def _about_ipod(self, r):
        usb = r.found.usb
        group = Adw.PreferencesGroup(title="About This iPod")
        library = ""
        if r.library:
            missing = sum(n for _, n, _ in r.usage.formats) - r.library.songs
            library = ("Up to date" if missing == 0 else
                       "Out of date. On the iPod, choose Settings → General Settings → Database → Update Now.")
        facts = [
            ("Display", r.model.display),
            ("Audio Chip", r.model.audio),
            ("Memory", f"{r.rockbox.memory_mb} MB" if r.rockbox and r.rockbox.memory_mb else ""),
            ("Storage", " · ".join(x for x in (
                "iFlash adapter with a memory card" if "iflash" in usb.disk_model.lower() else usb.disk_model,
                GLib.format_size(usb.disk_size) if usb.disk_size else "") if x)),
            ("File System", FILE_SYSTEMS.get(r.found.file_system, r.found.file_system)),
            ("Rockbox Theme", r.rockbox.theme if r.rockbox else ""),
            ("Rockbox Music Library", library),
            ("Connection", "USB 2.0" + (f", transfers limited to {usb.request_kb} KB so Rockbox doesn’t stall"
                                        if usb.rockbox_mode and not usb.may_stall else "")
             if usb.speed >= 480 else "USB 1.1, slow: try another port or cable" if usb.speed else ""),
            ("Serial Number", usb.serial),
        ]
        for title, value in facts:
            if value:
                group.add(Adw.ActionRow(title=title, subtitle=value, use_markup=False, subtitle_selectable=True,
                                        css_classes=["property"]))
        return group

    # ---- actions

    def toast(self, text, button=None, action=None, timeout=5):
        toast = Adw.Toast(title=text, use_markup=False, timeout=timeout)
        if button:
            toast.set_button_label(button)
            toast.connect("button-clicked", lambda *_: action())
        self.toasts.add_toast(toast)

    def _open_files(self, *_):
        if self.found:
            Gtk.FileLauncher(file=Gio.File.new_for_path(self.found.root)).launch(self, None, None)

    def _open_copies(self, *_):
        if os.path.isdir(DATA):
            Gtk.FileLauncher(file=Gio.File.new_for_path(DATA)).launch(self, None, None)
        else:
            self.toast("You haven’t removed any themes yet")

    def _mount(self, *_):
        """Open the iPod like GNOME does, through UDisks."""
        found = device.find()
        if not found or found.root:
            self.sync()
            return
        self._mounted_by_us = True
        self._waited = 0
        self._show_connecting()

        def done(error):
            if error:
                self._waited = AUTOMOUNT  # back to the button
                self.toast(error)
            self.sync()
        self._udisks(found.partition, "Mount", done)

    def _udisks(self, partition, method, done):
        """Ask UDisks for something, then done(error or None)."""
        def finish(bus, result):
            try:
                answer = bus.call_finish(result).unpack()
            except GLib.Error as e:
                Gio.dbus_error_strip_remote_error(e)
                done(e.message)
            else:
                done("Not everything could be repaired" if answer == (False,) else None)

        try:
            bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
        except GLib.Error as e:
            done(e.message)
            return
        bus.call("org.freedesktop.UDisks2",
                 "/org/freedesktop/UDisks2/block_devices/" + os.path.basename(partition),
                 "org.freedesktop.UDisks2.Filesystem", method, GLib.Variant("(a{sv})", ({},)), None,
                 Gio.DBusCallFlags.ALLOW_INTERACTIVE_AUTHORIZATION, GLib.MAXINT, None, finish)

    def _repair(self, *_):
        """Close the iPod's disk, repair its file system and open it again."""
        if not self.found or self.demo or self.busy or self._repairing:
            return
        partition = self.found.partition
        self._repairing = True
        self._job += 1
        self.stop_playing()
        self.themes.stop_reading()

        def unmounted(error):
            if error:
                self._repairing = False
                self.toast(error)
                self._read()
                return
            self.sync()
            self._udisks(partition, "Repair", repaired)

        def repaired(error):
            self._repaired = not error
            if error:
                self.toast(error)
            self._udisks(partition, "Mount", mounted)

        def mounted(_error):
            self._repairing = False
            self._waited = 0
            if self._repaired:
                self.toast("Your iPod is repaired")
            self.sync()
        self._when_idle(lambda: self._udisks(partition, "Unmount", unmounted))

    def _when_idle(self, run):
        """Do something once nothing reads the iPod any more."""
        def check():
            if any(t.is_alive() for t in self._readers):
                return True
            run()
            return False
        if check():
            GLib.timeout_add(50, check)

    def _eject(self, *_):
        if not self.found or self.demo or self.busy:
            return
        if self.model.pending and self.writable:
            self._ask_about_changes(lambda: self.lookup_action("eject").activate(None))
            return
        mount = next((m for m in self.monitor.get_mounts()
                      if m.get_root().get_path() == self.found.root), None)
        if not mount:
            self.toast("Eject it from Files")
            return
        # stop reading, or the iPod stays in use
        self._job += 1
        self.stop_playing()
        self.themes.stop_reading()
        self._settle = SETTLE if self.found.usb.rockbox_mode else 0
        self._ejecting = True
        self.lookup_action("eject").set_enabled(False)
        self._when_idle(lambda: self._eject_now(mount))

    def _eject_now(self, mount):
        operation = Gtk.MountOperation(parent=self)
        if mount.can_eject():
            mount.eject_with_operation(Gio.MountUnmountFlags.NONE, operation, None, self._on_ejected, True)
        else:
            mount.unmount_with_operation(Gio.MountUnmountFlags.NONE, operation, None, self._on_ejected, False)

    def _on_ejected(self, mount, result, ejected):
        self._ejecting = False
        try:
            (mount.eject_with_operation_finish if ejected else mount.unmount_with_operation_finish)(result)
        except GLib.Error as e:
            self.lookup_action("eject").set_enabled(True)
            self.lookup_action("refresh").set_enabled(True)
            if not e.matches(Gio.io_error_quark(), Gio.IOErrorEnum.FAILED_HANDLED):
                self.toast(e.message)
            return
        self._ejected = True
        if self._settle and not self._settle_timer:
            self._settle_timer = GLib.timeout_add_seconds(1, self._on_settle)
        self.sync()

    def _on_settle(self):
        self._settle -= 1
        if self._ejected:
            self._show_ejected()
        if self._settle > 0 and self._ejected:
            return True
        self._settle_timer = 0
        return False

    def _stop_settling(self):
        self._settle = 0
        if self._settle_timer:
            GLib.source_remove(self._settle_timer)
            self._settle_timer = 0


def read_settings(root):
    """What the settings page needs: (settings, files that can be chosen, equalizer presets). Runs in a thread."""
    saved = options.read(current_settings(root))
    saved[NAME] = rockbox.ipod_name(root)
    saved[SHORTCUTS] = shortcuts.read(root)
    files = {}
    for option in options.OPTIONS.values():
        if option.kind == options.FILE and option.ending and (option.folder, option.ending) not in files:
            try:
                names = os.listdir(os.path.join(root, ".rockbox", option.folder))
            except OSError:
                names = []
            files[option.folder, option.ending] = sorted(
                (n for n in names if n.lower().endswith(option.ending) and not n.startswith(".")), key=str.casefold)
    return saved, files, equalizer.saved(root)


def automount_wanted():
    """Whether GNOME is set to open disks when they are connected."""
    schema = "org.gnome.desktop.media-handling"
    source = Gio.SettingsSchemaSource.get_default()
    return bool(source and source.lookup(schema, True)) and Gio.Settings.new(schema).get_boolean("automount")


def load_css():
    from importlib import resources
    provider = Gtk.CssProvider()
    provider.load_from_string(resources.files(__package__).joinpath("style.css").read_text(encoding="utf-8"))
    Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), provider,
                                              Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

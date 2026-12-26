from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk, Pango

from . import music, playlists
from .playlists import Playlist
from .player import clock
from .song_list import Item, PickerDialog, total
from .widgets import plural


class PlaylistsPage(Adw.Bin):
    """Making, changing and deleting playlists. Every change is written at once."""

    def __init__(self, window):
        super().__init__()
        self.window = window
        self.current = None         # the one being edited
        self._rows = []             # (check box, playlist)
        self._filling = False
        self.pages = Adw.NavigationView()
        self.set_child(self.pages)

        # all of them
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.stack = Gtk.Stack(vexpand=True)
        box.append(self.stack)
        inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, margin_top=18, margin_bottom=36, margin_start=12, margin_end=12)
        self.holder = inner
        self.group = None
        self.stack.add_named(Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER,
                                                child=Adw.Clamp(maximum_size=720, child=inner)), "lists")
        new = Gtk.Button(label="New Playlist…", halign=Gtk.Align.CENTER, css_classes=["pill", "suggested-action"])
        new.connect("clicked", lambda *_: self._ask_name())
        self.new_button = new
        self.stack.add_named(Adw.StatusPage(icon_name="view-list-symbolic", title="No Playlists",
                                            description="Make one from the songs on your iPod.", child=new), "nothing")
        self.actions = Gtk.ActionBar(revealed=False)
        self.count = Gtk.Label(css_classes=["dim-label"], margin_start=6)
        self.actions.pack_start(self.count)
        self.delete_button = Gtk.Button(child=Adw.ButtonContent(icon_name="user-trash-symbolic", label="Delete"),
                                        css_classes=["destructive-action"])
        self.delete_button.connect("clicked", lambda *_: self.delete([p for t, p in self._rows if t.get_active()]))
        self.actions.pack_end(self.delete_button)
        box.append(self.actions)
        self.pages.add(Adw.NavigationPage(child=box, title="Playlists", tag="lists"))
        self._make_editor()

    def _make_editor(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        bar = Gtk.Box(spacing=6, margin_top=12, margin_bottom=6, margin_start=12, margin_end=12)
        box.append(bar)
        back = Gtk.Button(icon_name="go-previous-symbolic", tooltip_text="All Playlists", css_classes=["flat"],
                          valign=Gtk.Align.CENTER)
        back.connect("clicked", lambda *_: self.pages.pop())
        bar.append(back)
        self.name = Gtk.EditableLabel(hexpand=True, valign=Gtk.Align.CENTER, css_classes=["title-3"], tooltip_text="Rename")
        self.name.connect("notify::editing", self._on_renamed)
        bar.append(self.name)
        play = Gtk.Button(icon_name="media-playback-start-symbolic", tooltip_text="Play", valign=Gtk.Align.CENTER,
                          css_classes=["flat"])
        play.connect("clicked", lambda *_: self._play(self.current))
        bar.append(play)
        self.add_button = Gtk.Button(child=Adw.ButtonContent(icon_name="list-add-symbolic", label="Add Songs"),
                                     valign=Gtk.Align.CENTER)
        self.add_button.connect("clicked", lambda *_: self._pick_songs())
        bar.append(self.add_button)
        self.about = Gtk.Label(xalign=0, css_classes=["dim-label", "numeric"], margin_start=18, margin_end=12, margin_bottom=6,
                               wrap=True)
        box.append(self.about)

        self.songs = Gio.ListStore.new(Item)
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self._setup_row)
        factory.connect("bind", self._bind_row)
        self.list = Gtk.ListView(model=Gtk.SingleSelection(model=self.songs, autoselect=False, can_unselect=True),
                                 factory=factory, css_classes=["navigation-sidebar"])
        self.list.connect("activate", lambda _v, position: self._play(self.current, position))
        self.songs_stack = Gtk.Stack(vexpand=True)
        self.songs_stack.add_named(Gtk.ScrolledWindow(child=self.list), "songs")
        self.songs_stack.add_named(Adw.StatusPage(icon_name="folder-music-symbolic", title="No Songs Yet",
                                                  description="Add some of the songs on your iPod."), "nothing")
        box.append(self.songs_stack)
        self.editor = Adw.NavigationPage(child=box, title="Playlist", tag="editor")
        self.pages.add(self.editor)
        self.pages.connect("popped", lambda *_: self._closed())

    # ---- all playlists

    def show_playlists(self):
        self._fill()
        if self.current:
            # the same one, as it is now
            now = next((p for p in self.window.playlists if p.file.lower() == self.current.file.lower()), None)
            if now:
                self._open(now)
            else:
                self.pages.pop_to_tag("lists")
        self.allow()

    def _fill(self):
        if self.group:
            self.holder.remove(self.group)
        self._rows = []
        self.group = Adw.PreferencesGroup(title="Playlists", description="Kept in Rockbox’s own format, so they are in its "
                                                                         "Playlists menu too")
        buttons = Gtk.Box(spacing=6, valign=Gtk.Align.CENTER)
        new = Gtk.Button(css_classes=["flat"], child=Adw.ButtonContent(icon_name="list-add-symbolic", label="New"))
        new.connect("clicked", lambda *_: self._ask_name())
        buttons.append(new)
        every = Gtk.Button(css_classes=["flat"], label="Delete All")
        every.connect("clicked", lambda *_: self.delete([p for p in self.window.playlists if not p.automatic], everything=True))
        every.set_visible(any(not p.automatic for p in self.window.playlists))
        buttons.append(every)
        self.group.set_header_suffix(buttons)
        songs = self._songs()
        for playlist in self.window.playlists:
            text = total([songs[p.lower()] for p in playlist.songs if p.lower() in songs])
            if playlist.missing:
                text += f" · {playlist.missing} not on your iPod"
            if playlist.automatic:
                text += " · Made by the app from your temporary songs"
            row = Adw.ActionRow(title=playlist.name, subtitle=text, use_markup=False, activatable=not playlist.automatic)
            tick = Gtk.CheckButton(valign=Gtk.Align.CENTER, sensitive=not playlist.automatic)
            tick.update_property([Gtk.AccessibleProperty.LABEL], [f"Select {playlist.name}"])
            tick.connect("toggled", lambda *_: self._on_ticked())
            row.add_prefix(tick)
            play = Gtk.Button(icon_name="media-playback-start-symbolic", valign=Gtk.Align.CENTER, css_classes=["flat", "circular"],
                              tooltip_text=f"Play {playlist.name}", sensitive=bool(playlist.songs))
            play.connect("clicked", lambda *_, p=playlist: self._play(p))
            row.add_suffix(play)
            if not playlist.automatic:
                remove = Gtk.Button(icon_name="user-trash-symbolic", valign=Gtk.Align.CENTER, css_classes=["flat", "circular"],
                                    tooltip_text=f"Delete {playlist.name}")
                remove.connect("clicked", lambda *_, p=playlist: self.delete([p]))
                row.add_suffix(remove)
                row.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
                row.connect("activated", lambda *_, p=playlist: self._open(p, show=True))
                self._rows.append((tick, playlist))
            self.group.add(row)
        self.holder.append(self.group)
        self.stack.set_visible_child_name("lists" if self.window.playlists else "nothing")
        self._on_ticked()

    def _on_ticked(self):
        count = sum(t.get_active() for t, _ in self._rows)
        self.count.set_label(f"{count} selected")
        self.actions.set_revealed(count > 0)

    def allow(self):
        writable = self.window.writable and not self.window.busy
        if self.group:
            self.group.get_header_suffix().set_sensitive(writable)
        for widget in (self.new_button, self.delete_button, self.add_button, self.name):
            widget.set_sensitive(writable)
        self.list.set_sensitive(writable)

    def _songs(self):
        return {s.path.lower(): s for s in self.window.songs}

    def _play(self, playlist, start=0):
        songs = self._songs()
        found = [songs[p.lower()] for p in playlist.songs if p.lower() in songs]
        if found:
            self.window.play(found, start, f"Playlist: {playlist.name}")

    # ---- making and deleting

    def name_problem(self, name, current=None):
        """Why a playlist can't have this name, or "" """
        clean = music.shorten(music.clean(name), music.LONGEST_NAME)
        if not clean:
            return "It needs a name"
        if clean.lower() == playlists.TEMPORARY_NAME.lower():
            return "The app uses this name for your temporary songs"
        if any(p.name.lower() == clean.lower() for p in self.window.playlists if p is not current):
            return "There is a playlist with this name"
        return ""

    def create(self, name):
        """A new, empty playlist. It is written with its first songs, or by store_playlist()."""
        clean = music.shorten(music.clean(name), music.LONGEST_NAME)
        playlist = Playlist(clean, "")
        self.window.playlists.append(playlist)
        self.window.playlists.sort(key=lambda p: p.name.casefold())
        return playlist

    def _ask_name(self):
        entry = Adw.EntryRow(title="Name")
        group = Adw.PreferencesGroup()
        group.add(entry)
        dialog = Adw.AlertDialog(heading="New Playlist", extra_child=group)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("create", "Create")
        dialog.set_response_appearance("create", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_response_enabled("create", False)
        dialog.set_default_response("create")
        dialog.set_close_response("cancel")

        def changed(*_):
            problem = self.name_problem(entry.get_text())
            dialog.set_response_enabled("create", not problem)
            dialog.set_body(problem if entry.get_text().strip() else "")

        def chosen(_dialog, response):
            if response == "create" and not self.name_problem(entry.get_text()) and self.window.can_write():
                playlist = self.create(entry.get_text())
                self.store_playlist(playlist, [])
                self._open(playlist, show=True)
        entry.connect("changed", changed)
        entry.connect("entry-activated", lambda *_: dialog.get_response_enabled("create") and
                      (chosen(dialog, "create"), dialog.force_close()))
        dialog.connect("response", chosen)
        dialog.set_focus(entry)
        self.window.present_alert(dialog)

    def delete(self, chosen, everything=False):
        if not chosen or not self.window.can_write():
            return
        heading = ("Delete All Playlists?" if everything else f"Delete “{chosen[0].name}”?" if len(chosen) == 1 else
                   f"Delete {plural(len(chosen), 'Playlist', 'Playlists')}?")
        dialog = Adw.AlertDialog(heading=heading, body="The songs in them stay on your iPod." if len(chosen) > 1 else
                                 "The songs in it stay on your iPod.")
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("delete", "Delete")
        dialog.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_close_response("cancel")

        def answered(_dialog, response):
            if response != "delete" or not self.window.can_write():
                return
            root, files = self.window.found.root, [p.file for p in chosen if p.file]
            self.window.playlists = [p for p in self.window.playlists if p not in chosen]
            if self.current in chosen:
                self.current = None
                self.pages.pop_to_tag("lists")
            self._fill()
            self.window.write(None, lambda: playlists.delete(root, files), "The playlists weren’t deleted")
            self.window.toast(f"Deleted {chosen[0].name if len(chosen) == 1 else plural(len(chosen), 'playlist', 'playlists')}")
        dialog.connect("response", answered)
        self.window.present_alert(dialog)

    # ---- changing one

    def store_playlist(self, playlist, songs, name=None):
        """Give a playlist these songs (paths), and perhaps another name."""
        root, old = self.window.found.root, playlist.file
        playlist.name = name or playlist.name
        playlist.songs, playlist.missing = list(songs), 0
        playlist.file = playlists.file_for(root, playlist.name)
        written, paths = playlist.name, list(songs)
        self.window.write(None, lambda: playlists.save(root, written, paths, old or None), f"{written} wasn’t saved")
        self._fill()
        if playlist is self.current:
            self._show_about()

    def _open(self, playlist, show=False):
        self.current = playlist
        self._filling = True
        self.name.set_text(playlist.name)
        self._filling = False
        songs = self._songs()
        items = [Item(songs[p.lower()]) for p in playlist.songs if p.lower() in songs]
        self.songs.splice(0, self.songs.get_n_items(), items)
        self._show_about()
        if show:
            self.pages.push(self.editor)

    def _closed(self):
        if self.pages.get_visible_page() is not self.editor:
            self.current = None

    def _show_about(self):
        songs = [item.song for item in self.songs]
        text = total(songs)
        if self.current.missing:
            text += f". {plural(self.current.missing, 'song isn’t', 'songs aren’t')} on your iPod and will be left out " \
                    "when you change something"
        self.about.set_label(text)
        self.songs_stack.set_visible_child_name("songs" if songs else "nothing")

    def _save_current(self):
        self.store_playlist(self.current, [item.song.path for item in self.songs])

    def _on_renamed(self, *_):
        if self.name.get_editing() or self._filling or not self.current:
            return
        name = music.shorten(music.clean(self.name.get_text()), music.LONGEST_NAME)
        if name == self.current.name:
            return
        problem = self.name_problem(name, self.current)
        if problem or not self.window.can_write():
            self.window.toast(problem or "Wait until your iPod is done")
            self.name.set_text(self.current.name)
            return
        self.store_playlist(self.current, self.current.songs, name)
        self.name.set_text(name)

    def _pick_songs(self):
        def picked(songs):
            if self.current and self.window.can_write():
                there = {item.song.path for item in self.songs}
                self.songs.splice(self.songs.get_n_items(), 0, [Item(s) for s in songs if s.path not in there])
                self._save_current()
        PickerDialog(self.window, f"Add to {self.current.name}", picked).present(self.window)

    def _setup_row(self, _factory, row):
        box = Gtk.Box(spacing=12, margin_top=4, margin_bottom=4)
        box.append(Gtk.Image(icon_name="list-drag-handle-symbolic", css_classes=["dim-label"]))
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, valign=Gtk.Align.CENTER)
        row.title = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END)
        row.about = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END, css_classes=["caption", "dim-label"])
        text.append(row.title)
        text.append(row.about)
        box.append(text)
        row.time = Gtk.Label(css_classes=["numeric", "dim-label"])
        box.append(row.time)
        for icon, tooltip, action in (
            ("go-up-symbolic", "Move Up", lambda: self._move(row.get_position(), row.get_position() - 1)),
            ("go-down-symbolic", "Move Down", lambda: self._move(row.get_position(), row.get_position() + 1)),
            ("list-remove-symbolic", "Remove From Playlist", lambda: self._remove(row.get_position())),
        ):
            button = Gtk.Button(icon_name=icon, tooltip_text=tooltip, valign=Gtk.Align.CENTER, css_classes=["flat", "circular"])
            button.connect("clicked", lambda *_, run=action: run())
            box.append(button)
        row.set_child(box)

        source = Gtk.DragSource(actions=Gdk.DragAction.MOVE)
        source.connect("prepare", lambda *_: Gdk.ContentProvider.new_for_value(row.get_position()))
        source.connect("drag-begin", lambda s, _drag: s.set_icon(Gtk.WidgetPaintable(widget=box), 0, 0))
        box.add_controller(source)
        target = Gtk.DropTarget.new(GObject.TYPE_INT, Gdk.DragAction.MOVE)
        target.connect("drop", lambda _t, value, _x, _y: self._move(value, row.get_position()))
        box.add_controller(target)

    def _bind_row(self, _factory, row):
        song = row.get_item().song
        row.title.set_label(song.title)
        row.about.set_label(" · ".join(x for x in (song.artist, song.album) if x))
        row.time.set_label(clock(song.seconds))

    def _move(self, old, new):
        if not self.window.can_write() or old == new or not (0 <= old < len(self.songs) and 0 <= new < len(self.songs)):
            return False
        item = self.songs.get_item(old)
        self.songs.remove(old)
        self.songs.insert(new, item)
        self._save_current()
        GLib.idle_add(self.list.scroll_to, new, Gtk.ListScrollFlags.FOCUS, None)
        return True

    def _remove(self, position):
        if self.window.can_write():
            self.songs.remove(position)
            self._save_current()

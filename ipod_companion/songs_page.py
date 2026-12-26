from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango

from . import library, music
from .library import ELSEWHERE, SYNCED, TEMP, UPLOADED
from .similar_dialog import SimilarDialog
from .song_list import KINDS, FilterButton, Item, chosen, sorter, tick_box, total
from .player import DialogPlayer, clock
from .query import parse
from .widgets import listing, number, plural

SHOWN = (("All Songs", None), ("Synced", (SYNCED, ELSEWHERE)), ("Uploaded", (UPLOADED,)), ("Temporary", (TEMP,)))


class SongsPage(Adw.Bin):
    """Every song on the iPod: finding, playing, deleting, trying and tidying them."""

    def __init__(self, window):
        super().__init__()
        self.window = window
        self._wanted = parse("")
        self._cells = {}        # list row -> its title cell, to mark the song that is playing
        self._asking = False
        self._filling = False

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.set_child(box)
        self.waiting = Adw.Banner(button_label="Decide")
        self.waiting.connect("button-clicked", lambda *_: self.show_choices())
        box.append(self.waiting)

        bar = Gtk.Box(spacing=6, margin_top=12, margin_bottom=6, margin_start=12, margin_end=12)
        box.append(bar)
        self.search = Gtk.SearchEntry(hexpand=True, placeholder_text="Search, or use title:, artist:, duration:…")
        self.search.connect("search-changed", self._on_search)
        bar.append(self.search)
        bar.append(FilterButton(self.search))
        self.kinds = Gtk.DropDown(model=Gtk.StringList.new([name for name, _ in SHOWN]), tooltip_text="Which songs to show")
        self.kinds.connect("notify::selected", lambda *_: self._filter_changed())
        bar.append(self.kinds)
        try_menu = Gio.Menu()
        try_menu.append("Choose Folders…", "songs.try-folders")
        try_menu.append("Choose Files…", "songs.try-files")
        self.try_button = Gtk.MenuButton(menu_model=try_menu, tooltip_text="Add temporary songs, apart from the others",
                                         child=Adw.ButtonContent(icon_name="list-add-symbolic", label="Try Songs"))
        bar.append(self.try_button)
        more = Gio.Menu()
        more.append("Play All", "songs.play-all")
        more.append("Similar Songs…", "songs.similar")
        end = Gio.Menu()
        end.append("Delete All Music and Playlists…", "songs.delete-all")
        more.append_section(None, end)
        bar.append(Gtk.MenuButton(icon_name="view-more-symbolic", menu_model=more, tooltip_text="More", css_classes=["flat"]))

        self.store = Gio.ListStore.new(Item)
        self.filter = Gtk.CustomFilter.new(self._matches, None)
        self.view = Gtk.ColumnView(css_classes=["songs"], hexpand=True, vexpand=True, show_row_separators=False)
        found = Gtk.FilterListModel(model=self.store, filter=self.filter)
        self.selection = Gtk.MultiSelection(model=Gtk.SortListModel(model=found, sorter=self.view.get_sorter()))
        self.selection.connect("selection-changed", lambda *_: self._on_selection())
        self.selection.connect("items-changed", lambda *_: self._on_selection())
        self.view.set_model(self.selection)
        self.view.connect("activate", lambda _view, position: self._play_from(position))
        self._make_columns()
        self.stack = Gtk.Stack(vexpand=True)
        table = Gtk.Overlay(child=Gtk.ScrolledWindow(child=self.view, vexpand=True))
        # in the header of the first column, which can't have a widget of its own
        self.every = Gtk.CheckButton(halign=Gtk.Align.START, valign=Gtk.Align.START, css_classes=["select-all"],
                                     tooltip_text="Select All")
        self.every.connect("toggled", self._on_every)
        table.add_overlay(self.every)
        self.stack.add_named(table, "songs")
        self.nothing = Adw.StatusPage(icon_name="folder-music-symbolic")
        self.stack.add_named(self.nothing, "nothing")
        box.append(self.stack)

        self.actions = Gtk.ActionBar()
        self.count = Gtk.Label(css_classes=["dim-label", "numeric"], ellipsize=Pango.EllipsizeMode.END, margin_start=6)
        self.actions.pack_start(self.count)
        self.buttons = []
        for label, icon, callback, classes in (
            ("Delete", "user-trash-symbolic", lambda: self.delete(chosen(self.selection)), ["destructive-action"]),
            ("Add to Playlist", "list-add-symbolic", lambda: self.add_to_playlists(chosen(self.selection)), []),
            ("Keep", "object-select-symbolic", lambda: self.keep(chosen(self.selection)), []),
        ):
            button = Gtk.Button(child=Adw.ButtonContent(icon_name=icon, label=label), css_classes=classes, opacity=0)
            button.connect("clicked", lambda *_, run=callback: run())
            self.actions.pack_end(button)
            self.buttons.append(button)
        self.buttons[2].set_tooltip_text("Make the temporary ones permanent")
        box.append(self.actions)

        group = Gio.SimpleActionGroup()
        for name, callback in (("try-folders", lambda: window.upload.choose_folders(temporary=True)),
                               ("try-files", lambda: window.upload.choose_files(temporary=True)),
                               ("play-all", lambda: self._play_from(0)), ("similar", self.show_choices),
                               ("delete-all", self._ask_delete_all)):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", lambda *_, run=callback: run())
            group.add_action(action)
        for name, callback in (("play", lambda song: self._play_song(song)), ("playlist", lambda song: self.add_to_playlists([song])),
                               ("keep", lambda song: self.keep([song])), ("delete", lambda song: self.delete([song]))):
            action = Gio.SimpleAction.new("one-" + name, GLib.VariantType.new("s"))
            action.connect("activate", lambda _a, path, run=callback: self._with_song(path.get_string(), run))
            group.add_action(action)
        self.group = group
        self.insert_action_group("songs", group)

        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._on_key)
        self.view.add_controller(keys)
        window.player.connect("changed", lambda *_: self._mark_playing())

    # ---- the list

    def _make_columns(self):
        def column(title, name, width, make, bind, expand=False):
            factory = Gtk.SignalListItemFactory()
            factory.connect("setup", lambda _f, row: row.set_child(make(row)))
            factory.connect("bind", lambda _f, row: bind(row, row.get_item()))
            result = Gtk.ColumnViewColumn(title=title, factory=factory, expand=expand, resizable=bool(name))
            if width:
                result.set_fixed_width(width)
            if name:
                result.set_sorter(sorter(name))
                result.set_id(name)
            self.view.append_column(result)
            return result, factory

        def label(classes=(), **options):
            return lambda _row: Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END, css_classes=list(classes), **options)

        def title(row):
            box = Gtk.Box(spacing=6)
            box.append(Gtk.Image(icon_name="media-playback-start-symbolic", css_classes=["accent"], visible=False))
            box.append(Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END))
            return box

        def bind_title(row, item):
            box = row.get_child()
            box.get_last_child().set_label(item.song.title)
            box.set_tooltip_text(item.song.path)
            self._cells[row] = box
            box.get_first_child().set_visible(self._is_playing(item.song))

        def menu(row):
            button = Gtk.MenuButton(icon_name="view-more-symbolic", css_classes=["flat", "circular"], valign=Gtk.Align.CENTER,
                                    tooltip_text="More")
            button.set_create_popup_func(lambda b: b.set_menu_model(self._menu_for(row.get_item().song)))
            return button

        column("", "", 44, lambda row: tick_box(row, self.selection), lambda *_: None)
        self.title_column, factory = column("Title", "title", 0, title, bind_title, expand=True)
        factory.connect("unbind", lambda _f, row: self._cells.pop(row, None))
        column("Artist", "artist", 0, label(), lambda row, i: row.get_child().set_label(i.song.artist), expand=True)
        self.wide = [column("Album", "album", 0, label(), lambda row, i: row.get_child().set_label(i.song.album), expand=True)[0]]
        column("Length", "duration", 72, label(["numeric", "dim-label"]),
               lambda row, i: row.get_child().set_label(clock(i.song.seconds)))
        for heading, name, width, text in (("Type", "type", 64, lambda i: i.song.format),
                                           ("Added", "added", 104, lambda i: i.added),
                                           ("Kind", "kind", 120, lambda i: KINDS[i.song.kind])):
            self.wide.append(column(heading, name, width, label(["numeric", "dim-label"]),
                                    lambda row, i, text=text: row.get_child().set_label(text(i)))[0])
        column("", "", 48, menu, lambda *_: None)
        self.view.sort_by_column(next(c for c in self.view.get_columns() if c.get_id() == "artist"), Gtk.SortType.ASCENDING)
        self.view.get_sorter().connect("changed", lambda *_: self._to_top())

    def set_narrow(self, narrow):
        for column in self.wide:
            column.set_visible(not narrow)
        self.try_button.get_child().set_label("" if narrow else "Try Songs")

    def _menu_for(self, song):
        menu = Gio.Menu()
        for label, action in (("Play", "play"), ("Add to Playlist…", "playlist"),
                              *([("Keep", "keep")] if song.kind == TEMP else []), ("Delete…", "delete")):
            item = Gio.MenuItem.new(label, None)
            item.set_action_and_target_value("songs.one-" + action, GLib.Variant("s", song.path))
            menu.append_item(item)
        return menu

    def _with_song(self, path, run):
        song = next((s for s in self.window.songs if s.path == path), None)
        if song:
            run(song)

    def _on_key(self, _keys, key, _code, state):
        if key == Gdk.KEY_Delete:
            self.delete(chosen(self.selection))
            return True
        if key == Gdk.KEY_f and state & Gdk.ModifierType.CONTROL_MASK:
            self.search.grab_focus()
            return True
        return False

    def show_songs(self):
        """The songs were read, or something about them changed."""
        if [vars(item.song) for item in self.store] != [vars(song) for song in self.window.songs] or not len(self.store):
            self._refill()
        waiting = len(self._pairs("postponed"))
        self.waiting.set_title(f"{plural(waiting, 'pair', 'pairs')} of similar songs to decide about")
        self.waiting.set_revealed(bool(waiting) and self.window.writable)
        self.allow()
        self._on_selection()

    def _refill(self):
        selected = {s.path for s in chosen(self.selection)}
        scroll = self.view.get_vadjustment()
        position = scroll.get_value()
        # copies, because what is known about a song can change
        self.store.splice(0, self.store.get_n_items(), [Item(library.Song(**vars(s))) for s in self.window.songs])
        for i in range(self.selection.get_n_items()) if selected else ():
            if self.selection.get_item(i).song.path in selected:
                self.selection.select_item(i, False)
        GLib.idle_add(lambda: scroll.set_value(position))

    def allow(self):
        writable = self.window.writable and not self.window.busy
        self.try_button.set_sensitive(writable)
        self._allow_buttons()
        for name in ("delete-all", "one-playlist", "one-keep", "one-delete"):
            self.group.lookup_action(name).set_enabled(writable)

    def _allow_buttons(self):
        for button in self.buttons:
            button.set_sensitive(button.get_opacity() == 1 and self.window.writable and not self.window.busy)

    def _matches(self, item, _data):
        kinds = SHOWN[self.kinds.get_selected()][1]
        return (not kinds or item.song.kind in kinds) and self._wanted(item.fields)

    def _on_search(self, _entry):
        self._wanted = parse(self.search.get_text())
        self._filter_changed()

    def _filter_changed(self):
        self.filter.changed(Gtk.FilterChange.DIFFERENT)
        self._on_selection()
        self._to_top()

    def _to_top(self):
        def go():
            if self.selection.get_n_items():
                self.view.scroll_to(0, None, Gtk.ListScrollFlags.NONE, None)
            self.view.get_vadjustment().set_value(0)
        go()
        GLib.idle_add(go)  # the list moves along with the row that had the focus

    def _on_every(self, box):
        if not self._filling:
            self.selection.select_all() if box.get_active() else self.selection.unselect_all()

    def _on_selection(self):
        songs = chosen(self.selection)
        shown = self.selection.get_n_items()
        self._filling = True
        self.every.set_active(bool(songs) and len(songs) == shown)
        self.every.set_inconsistent(0 < len(songs) < shown)
        self._filling = False
        delete, playlist, keep = self.buttons
        for button, shown_now in ((delete, bool(songs)), (playlist, bool(songs)), (keep, any(s.kind == TEMP for s in songs))):
            # not hidden, or the bar would grow with the first click of a double click and move the song away
            button.set_opacity(1 if shown_now else 0)
        self._allow_buttons()
        self.count.set_label(f"{number(len(songs))} selected" if songs else
                             total([self.selection.get_item(i).song for i in range(shown)]) if shown else "")
        if not shown:
            trying = SHOWN[self.kinds.get_selected()][1] == (TEMP,) and not self.search.get_text().strip()
            title, text = (("No Temporary Songs", "Drop music here to try it, apart from your other songs. Keep what you like and "
                            "delete the rest.") if trying else
                           ("No Songs", "Add some in the Upload tab.") if not self.window.songs else
                           ("Nothing Found", "Try another search."))
            self.nothing.set_title(title)
            self.nothing.set_description(text)
        self.stack.set_visible_child_name("songs" if shown else "nothing")

    # ---- playing

    def _is_playing(self, song):
        playing = self.window.player.song
        return bool(playing and playing.path == song.path)

    def _mark_playing(self):
        for row, box in self._cells.items():
            if row.get_item():
                box.get_first_child().set_visible(self._is_playing(row.get_item().song))

    def _play_from(self, position):
        songs = [self.selection.get_item(i).song for i in range(self.selection.get_n_items())]
        if songs:
            shown = SHOWN[self.kinds.get_selected()][0]
            self.window.play(songs, position, f"Search: {self.search.get_text().strip()}" if self.search.get_text().strip() else shown)

    def _play_song(self, song):
        for position in range(self.selection.get_n_items()):
            if self.selection.get_item(position).song.path == song.path:
                self._play_from(position)

    # ---- deleting

    def delete(self, songs):
        if not songs or not self.window.can_write():
            return
        synced = [s for s in songs if s.kind in (SYNCED, ELSEWHERE)]
        text = "The files on your computer stay."
        if synced:
            text += (" A sync won’t bring " + ("it" if len(songs) == 1 else "them" if len(synced) == len(songs) else "the synced ones")
                     + " back, unless you choose so in the Upload tab.")
        name = f"“{songs[0].title}”" if len(songs) == 1 else plural(len(songs), "Song", "Songs")
        dialog = Adw.AlertDialog(heading=f"Delete {name} From Your iPod?", body=text)
        if len(songs) > 1:
            dialog.set_extra_child(listing("\n".join(f"{s.artist} · {s.title}" if s.artist else s.title for s in songs[:200])
                                           + (f"\nand {number(len(songs) - 200)} more" if len(songs) > 200 else "")))
        self._confirm(dialog, "Delete", lambda: self._delete(songs, synced))

    def _confirm(self, dialog, label, run):
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("go", label)
        dialog.set_response_appearance("go", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_close_response("cancel")
        dialog.connect("response", lambda _d, response: response == "go" and self.window.can_write() and run())
        self.window.present_alert(dialog)

    def _delete(self, songs, leave_out, everything=False):
        window = self.window
        root, running = window.found.root, window.found.usb.rockbox_mode
        paths = [s.path for s in songs]
        window.forget_playing(None if everything else paths)
        remove = music.wipe if everything else music.remove

        def done(deleted):
            deleted = {p.lower() for p in deleted}
            window.choices.leave_out([s.id for s in leave_out if s.path.lower() in deleted])
            window.save_choices()
            window.upload.forget_songs(deleted)
            window.toast(f"Deleted {plural(len(deleted), 'song', 'songs')}")
        window.work("Deleting Songs…", lambda progress: remove(root, paths, running, progress, window.cancelled.is_set), done)

    def _ask_delete_all(self):
        window = self.window
        if not window.can_write():
            return
        songs, lists = window.songs, len(window.playlists)
        synced = [s for s in songs if s.kind in (SYNCED, ELSEWHERE)]
        dialog = Adw.AlertDialog(
            heading="Delete All Music and Playlists?",
            body=f"This deletes {plural(len(songs), 'song', 'songs')} and {plural(lists, 'playlist', 'playlists')} from your iPod. "
                 "Songs that are only on the iPod are lost. Themes, settings and other files stay.")
        back = Adw.SwitchRow(title="Synced Songs May Come Back", active=True, subtitle="With the next sync")
        if synced:
            group = Adw.PreferencesGroup()
            group.add(back)
            dialog.set_extra_child(group)
        self._confirm(dialog, "Delete All", lambda: self._delete(songs, [] if back.get_active() else synced, everything=True))

    # ---- temporary songs

    def add(self, paths):
        """What is dropped on this page is only to be tried."""
        self.window.upload.add(paths, temporary=True)

    def keep(self, songs):
        window = self.window
        songs = [s for s in songs if s.kind == TEMP]
        if not songs or not window.can_write():
            return
        root, running, known = window.found.root, window.found.usb.rockbox_mode, list(window.songs)
        paths = [s.path for s in songs]
        window.forget_playing(paths)
        window.work("Keeping Songs…", lambda _progress: music.keep(root, paths, known, running),
                    lambda moved: window.toast(f"Kept {plural(len(moved), 'song', 'songs')}"))

    # ---- playlists

    def add_to_playlists(self, songs):
        window = self.window
        if not songs or not window.can_write():
            return
        dialog = Adw.Dialog(title="Add to Playlists", content_width=420)
        view = Adw.ToolbarView()
        dialog.set_child(view)
        header = Adw.HeaderBar(show_end_title_buttons=False, show_start_title_buttons=False)
        cancel = Gtk.Button(label="Cancel")
        cancel.connect("clicked", lambda *_: dialog.close())
        header.pack_start(cancel)
        add = Gtk.Button(label="Add", css_classes=["suggested-action"], sensitive=False)
        header.pack_end(add)
        view.add_top_bar(header)
        controls = DialogPlayer(window)
        view.add_bottom_bar(controls)
        dialog.connect("closed", lambda *_: controls.release())
        page = Adw.PreferencesPage()
        view.set_content(page)
        new_group = Adw.PreferencesGroup(description=f"“{songs[0].title}”" if len(songs) == 1 else plural(len(songs), "song", "songs"))
        new = Adw.EntryRow(title="New Playlist")
        new_group.add(new)
        page.add(new_group)
        rows = []
        group = Adw.PreferencesGroup()
        for playlist in window.playlists:
            if playlist.automatic:
                continue
            tick = Gtk.CheckButton(valign=Gtk.Align.CENTER)
            row = Adw.ActionRow(title=playlist.name, use_markup=False, subtitle=plural(len(playlist.songs), "song", "songs"),
                                activatable_widget=tick)
            row.add_prefix(tick)
            group.add(row)
            rows.append((tick, playlist))
        if rows:
            page.add(group)

        def check(*_):
            problem = window.playlists_page.name_problem(new.get_text()) if new.get_text().strip() else ""
            (new.add_css_class if problem else new.remove_css_class)("error")
            new.set_tooltip_text(problem or None)
            add.set_sensitive(not problem and (bool(new.get_text().strip()) or any(t.get_active() for t, _ in rows)))
        new.connect("changed", check)
        for tick, _ in rows:
            tick.connect("toggled", check)

        def go(*_):
            if not add.get_sensitive():
                return
            dialog.close()
            chosen_lists = [p for t, p in rows if t.get_active()]
            if new.get_text().strip():
                chosen_lists.append(window.playlists_page.create(new.get_text()))
            added = 0
            for playlist in chosen_lists:
                there = {p.lower() for p in playlist.songs}
                fresh = [s.path for s in songs if s.path.lower() not in there]
                added += len(fresh)
                window.playlists_page.store_playlist(playlist, playlist.songs + fresh)
            names = chosen_lists[0].name if len(chosen_lists) == 1 else plural(len(chosen_lists), "playlist", "playlists")
            window.toast(f"Added to {names}" if added else f"Already in {names}")
        add.connect("clicked", go)
        new.connect("entry-activated", go)
        dialog.present(window)

    # ---- similar songs

    def _pairs(self, state):
        choices = self.window.choices
        return [(a, b) for a, b in library.similar(self.window.songs) if choices.about(a.id, b.id) == state]

    def ask_similar(self):
        """Ask about pairs nothing was decided about yet."""
        if not self._asking and not self.window.busy and self.window.writable:
            other = self.window.get_visible_dialog()
            if other:  # one thing at a time
                other.connect("closed", lambda *_: GLib.idle_add(self.ask_similar))
                return
            pairs = self._pairs("")
            if pairs:
                self._ask(pairs)

    def _ask(self, pairs):
        self._asking = True
        SimilarDialog(self.window, pairs, self._decided).present(self.window)

    def _decided(self, merges, apart, later):
        window = self.window
        self._asking = False
        if not window.can_write():
            return  # asked again the next time
        for one, other in apart:
            window.choices.keep_both(one.id, other.id)
        for one, other in later:
            window.choices.postpone(one.id, other.id)
        if not merges:
            window.save_choices()
            self.show_songs()
            return
        root, running, known = window.found.root, window.found.usb.rockbox_mode, list(window.songs)
        window.forget_playing([song.path for pair in merges for song in pair])

        def merge(progress):
            results, now = [], {}
            for i, (gone, stays) in enumerate(merges):
                progress(i / len(merges), stays.title)
                old, new = now.get(gone.path, gone.path), now.get(stays.path, stays.path)
                there = music.merge(root, old, new, known, running)
                now[stays.path] = there
                results.append((gone, stays, old, new, there))
            return results

        def done(results):
            for gone, stays, old, new, there in results:
                window.choices.merge(gone.id, stays.id)
                window.upload.song_merged(old, new, there)
            window.save_choices()
            window.toast(f"Merged {plural(len(results), 'pair', 'pairs')} of songs")
        window.work("Merging Songs…", merge, done)

    def show_choices(self):
        """Everything that was postponed or decided about similar songs."""
        window, choices = self.window, self.window.choices
        page = Adw.PreferencesPage()
        dialog = window.page_dialog("Similar Songs", page)
        waiting = self._pairs("postponed") + self._pairs("")

        def name(song):
            return f"{song[1]} · {song[0]}" if song[1] else song[0]

        group = Adw.PreferencesGroup(title="To Decide", description="" if waiting else "Nothing is waiting for you")
        page.add(group)

        def ask(pairs):
            dialog.close()
            if window.can_write():
                GLib.idle_add(self._ask, pairs)
        if len(waiting) > 1:
            every = Gtk.Button(label="Decide All", valign=Gtk.Align.CENTER, css_classes=["flat"])
            every.connect("clicked", lambda *_: ask(waiting))
            group.set_header_suffix(every)
        for pair in waiting:
            row = Adw.ActionRow(title=name(pair[0].id), subtitle=name(pair[1].id), use_markup=False, activatable=True)
            row.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
            row.connect("activated", lambda *_, p=pair: ask([p]))
            group.add(row)

        def decided(title, description, pairs, label, forget):
            if not pairs:
                return
            group = Adw.PreferencesGroup(title=title, description=description)
            page.add(group)
            for pair in list(pairs):
                row = Adw.ActionRow(title=name(pair[0]), subtitle=name(pair[1]), use_markup=False)
                button = Gtk.Button(label=label, valign=Gtk.Align.CENTER, css_classes=["flat"])

                def clicked(_button, pair=pair, row=row):
                    if window.can_write():
                        forget(pair)
                        window.save_choices()
                        group.remove(row)
                        self.show_songs()
                button.connect("clicked", clicked)
                row.add_suffix(button)
                group.add(row)
        decided("Kept as Two Songs", "You can be asked again", choices.apart, "Ask Again",
                lambda pair: (choices.forget(*pair), choices.postpone(*pair)))
        decided("Merged", "The first one isn’t copied again while the second one is on your iPod", choices.merged, "Allow Again",
                lambda pair: choices.merged.remove(pair))
        dialog.present(window)

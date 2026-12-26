from gi.repository import Adw, Gio, GLib, Gtk

from . import equalizer_page, options, query, shortcuts
from .option_rows import NAME, SHORTCUTS, Rows, choose_folder
from .options import CHOICE, NUMBER, OPTIONS, PAGES, SWITCH
from .shortcuts import KINDS, Shortcut
from .song_list import PickerDialog
from .widgets import plural


def scrolled(groups):
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24, margin_top=12, margin_bottom=36, margin_start=12, margin_end=12)
    for group in groups:
        box.append(group)
    return Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True, child=Adw.Clamp(maximum_size=720, child=box))


def sub_page(navigation, title, tag, content, end=None):
    """A page to go back from, inside a tab"""
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    bar = Gtk.CenterBox(margin_top=6, margin_bottom=6, margin_start=12, margin_end=12)
    back = Gtk.Button(icon_name="go-previous-symbolic", tooltip_text="Back", css_classes=["flat"])
    back.connect("clicked", lambda *_: navigation.pop())
    bar.set_start_widget(back)
    bar.set_center_widget(Gtk.Label(label=title, css_classes=["title-4"]))
    bar.set_end_widget(end)
    box.append(bar)
    box.append(content)
    return Adw.NavigationPage(child=box, title=title, tag=tag)


class SettingsPage(Adw.Bin):
    """Rockbox's own settings. Changes wait for Apply, because Rockbox has to restart for them."""

    def __init__(self, window):
        super().__init__()
        self.window = window
        self.model = window.model
        self._rows = None           # of the page that is open
        self._found = None          # of the search
        self.navigation = Adw.NavigationView()
        self.set_child(self.navigation)
        self.navigation.connect("popped", lambda *_: self._close())

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.search = Gtk.SearchEntry(placeholder_text="Search all settings", hexpand=True)
        self.search.connect("search-changed", lambda *_: self._search())
        box.append(Adw.Clamp(maximum_size=720, child=self.search, margin_top=12, margin_bottom=6, margin_start=12, margin_end=12))
        self.stack = Gtk.Stack(vexpand=True)
        box.append(self.stack)

        own = Adw.PreferencesGroup(title="Your iPod")
        self.name = Adw.EntryRow(title="Name", show_apply_button=True)
        self.name.connect("apply", lambda *_: self.model.set(NAME, " ".join(self.name.get_text().split())[:60]))
        self.name.set_tooltip_text("The name this app shows")
        own.add(self.name)
        self.shortcuts_row = self._link("Shortcuts", "Rockbox’s Shortcuts menu: folders, playlists, songs and settings",
                                        "starred-symbolic", self._open_shortcuts)
        own.add(self.shortcuts_row)
        pages = Adw.PreferencesGroup(title="Rockbox")
        for page in PAGES:
            pages.add(self._link(page.title, page.about, page.icon, lambda page=page: self.open(page)))
        look = Adw.PreferencesGroup()
        look.add(self._link(options.LOOK_PAGE.title, "Font, colors, bars and icons, in the Themes tab", options.LOOK_PAGE.icon,
                            window.show_look))
        end = Adw.PreferencesGroup()
        reset = Gtk.Button(label="Reset All Settings…", halign=Gtk.Align.CENTER, css_classes=["pill", "destructive-action"])
        reset.connect("clicked", lambda *_: self._ask_reset())
        end.add(reset)
        self.stack.add_named(scrolled((own, pages, look, end)), "pages")
        self.results = Adw.Bin()
        self.stack.add_named(self.results, "results")
        self.stack.add_named(Adw.StatusPage(icon_name="system-search-symbolic", title="Nothing Found"), "nothing")
        self.navigation.add(Adw.NavigationPage(child=box, title="Settings", tag="settings"))
        self.model.connect("changed", lambda *_: self._sync())

    @staticmethod
    def _link(title, about, icon, run):
        row = Adw.ActionRow(title=title, subtitle=about, activatable=True)
        row.add_prefix(Gtk.Image(icon_name=icon))
        row.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
        row.connect("activated", lambda *_: run())
        return row

    def _sync(self):
        if self.name.get_text() != (self.model.get(NAME) or ""):
            self.name.set_text(self.model.get(NAME) or "")

    def allow(self):
        self.navigation.set_sensitive(self.window.writable and not self.window.busy)

    def show_settings(self):
        """Another iPod, or its files were read again"""
        self._sync()
        self._search()
        self.allow()

    # ---- pages

    def open(self, page):
        rows = Rows(self.window)
        groups = equalizer_page.groups(self.window, rows) if page.id == "equalizer" else rows.groups(page)
        self._push(rows, sub_page(self.navigation, page.title, page.id, scrolled(groups)))

    def _push(self, rows, page):
        self._close()
        self._rows = rows
        self.navigation.push(page)

    def _close(self):
        if self._rows:
            self._rows.release()
        self._rows = None

    def leave(self):
        """The iPod is gone."""
        self.navigation.pop_to_tag("settings")
        self._close()

    def _search(self):
        if self._found:
            self._found.release()
            self._found = None
        words = query.fold(self.search.get_text()).split()
        if not words or not self.model.saved:
            self.results.set_child(None)
            self.stack.set_visible_child_name("pages")
            return
        self._found = Rows(self.window)
        groups, count = [], 0
        for page in (*PAGES, options.LOOK_PAGE):
            group = Adw.PreferencesGroup(title=page.title)
            for option in page.options:
                text = query.fold(" ".join((option.title, option.note, option.key, page.title, *(label for _, label in option.values))))
                if option.kind != options.BAND and count < 60 and all(word in text for word in words):
                    group.add(self._found.row(option))
                    count += 1
                    if group not in groups:
                        groups.append(group)
        self.results.set_child(scrolled(groups))
        self.stack.set_visible_child_name("results" if count else "nothing")

    def _ask_reset(self):
        dialog = Adw.AlertDialog(heading="Reset All Settings?", body="All of Rockbox’s settings go back to its own, except how it looks. "
                                 "Nothing happens before you press Apply, so you can still discard it.")
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("reset", "Reset")
        dialog.set_response_appearance("reset", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_close_response("cancel")

        def answered(_dialog, response):
            if response == "reset":
                self.model.update({option.key: option.default for page in PAGES for option in page.options})
        dialog.connect("response", answered)
        self.window.present_alert(dialog)

    # ---- shortcuts

    def _open_shortcuts(self):
        rows = Rows(self.window)
        menu = Gio.Menu()
        for section in ((("Folder…", "folder"), ("Playlist…", "playlist"), ("Songs…", "songs"), ("Setting…", "setting")),
                        (("Sleep Timer", "sleep"), ("Switch Off", "shutdown"), ("Restart", "reboot"), ("Line", "separator"))):
            part = Gio.Menu()
            for label, action in section:
                part.append(label, "shortcut." + action)
            menu.append_section(None, part)
        add = Gtk.MenuButton(menu_model=menu, child=Adw.ButtonContent(icon_name="list-add-symbolic", label="Add"))
        actions = Gio.SimpleActionGroup()
        for name, run in (("folder", self._add_folder), ("playlist", self._add_playlist), ("songs", self._add_songs),
                          ("setting", self._add_setting), ("sleep", lambda: self._add(Shortcut("time", "sleep"))),
                          ("shutdown", lambda: self._add(Shortcut("shutdown", name="Switch Off"))),
                          ("reboot", lambda: self._add(Shortcut("reboot", name="Restart"))),
                          ("separator", lambda: self._add(Shortcut("separator")))):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", lambda *_, run=run: run())
            actions.add_action(action)
        add.insert_action_group("shortcut", actions)
        holder = Adw.Bin()
        rows.on_sync(lambda: holder.set_child(self._shortcut_list()))
        self._push(rows, sub_page(self.navigation, "Shortcuts", "shortcuts", scrolled((holder,)), add))

    def _shortcut_list(self):
        entries = list(self.model.get(SHORTCUTS) or [])
        if not entries:
            return Adw.StatusPage(icon_name="starred-symbolic", title="No Shortcuts",
                                  description="Add what you use most. It is in Rockbox’s main menu under Shortcuts.")
        group = Adw.PreferencesGroup(description="In Rockbox’s main menu under Shortcuts")

        def change(new):
            self.model.set(SHORTCUTS, new)

        def move(i, to):
            new = list(entries)
            new.insert(to, new.pop(i))
            change(new)
        for i, entry in enumerate(entries):
            title = entry.title() if entry.type != "setting" or entry.name else self._setting_title(entry.data)
            row = Adw.ActionRow(title="———" if entry.type == "separator" and not entry.name else title, use_markup=False,
                                subtitle=" · ".join(x for x in (KINDS.get(entry.type, entry.type), entry.data) if x))
            for icon, tooltip, run, possible in (
                ("document-edit-symbolic", "Rename", lambda i=i: self._rename(entries, i), True),
                ("go-up-symbolic", "Move Up", lambda i=i: move(i, i - 1), i > 0),
                ("go-down-symbolic", "Move Down", lambda i=i: move(i, i + 1), i + 1 < len(entries)),
                ("list-remove-symbolic", "Remove", lambda i=i: change(entries[:i] + entries[i + 1:]), True),
            ):
                button = Gtk.Button(icon_name=icon, tooltip_text=tooltip, valign=Gtk.Align.CENTER, css_classes=["flat", "circular"],
                                    sensitive=possible)
                # later, because the button is replaced by it
                button.connect("clicked", lambda *_, run=run: GLib.idle_add(run))
                row.add_suffix(button)
            group.add(row)
        return group

    @staticmethod
    def _setting_title(key):
        option = OPTIONS.get(key.lower())
        return option.title if option else key

    def _add(self, *new):
        self.model.set(SHORTCUTS, [*(self.model.get(SHORTCUTS) or []), *new])

    def _add_folder(self):
        choose_folder(self.window, "Shortcut to a Folder", lambda path: self._add(
            Shortcut("browse", path.rstrip("/") + "/", path.rstrip("/").rsplit("/", 1)[-1] or "Files")))

    def _add_songs(self):
        PickerDialog(self.window, "Shortcuts to Songs", lambda songs: self._add(
            *(Shortcut("file", "/" + s.path, self._short(s.title)) for s in songs))).present(self.window)

    def _add_playlist(self):
        self._pick("Shortcut to a Playlist", [(p.name, plural(len(p.songs), "song", "songs"), Shortcut("file", "/" + p.file, self._short(p.name)))
                                              for p in self.window.playlists], "Make one in the Playlists tab first")

    def _add_setting(self):
        self._pick("Shortcut to a Setting", [(o.title, page.title, Shortcut("setting", o.key, self._short(o.title)))
                                             for page in PAGES for o in page.options if o.kind in (SWITCH, CHOICE, NUMBER)], "")

    @staticmethod
    def _short(name):
        return name.encode()[:shortcuts.LONGEST_NAME].decode("utf-8", "ignore")

    def _pick(self, title, entries, nothing):
        if not entries:
            self.window.toast(nothing)
            return
        group = Adw.PreferencesGroup()
        search = Gtk.SearchEntry(margin_bottom=12)
        box = Adw.PreferencesPage()
        top = Adw.PreferencesGroup()
        top.add(search)
        if len(entries) > 8:
            box.add(top)
        box.add(group)
        dialog = self.window.page_dialog(title, box)
        found = []
        for name, about, shortcut in entries:
            row = Adw.ActionRow(title=name, subtitle=about, use_markup=False, activatable=True)
            row.connect("activated", lambda *_, s=shortcut: (dialog.close(), self._add(s)))
            group.add(row)
            found.append((query.fold(f"{name} {about}"), row))
        search.connect("search-changed", lambda *_: [row.set_visible(all(w in text for w in query.fold(search.get_text()).split()))
                                                     for text, row in found])
        dialog.present(self.window)

    def _rename(self, entries, index):
        entry = Adw.EntryRow(title="Name", text=entries[index].name)
        group = Adw.PreferencesGroup()
        group.add(entry)
        dialog = Adw.AlertDialog(heading="Rename the Shortcut", extra_child=group)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("rename", "Rename")
        dialog.set_response_appearance("rename", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("rename")
        dialog.set_close_response("cancel")

        def answered(_dialog, response):
            if response == "rename":
                new = Shortcut(**vars(entries[index]))
                new.name = self._short(" ".join(entry.get_text().split()))
                self.model.set(SHORTCUTS, [*entries[:index], new, *entries[index + 1:]])
        dialog.connect("response", answered)
        dialog.set_focus(entry)
        self.window.present_alert(dialog)

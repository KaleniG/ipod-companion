import datetime
import errno
import os
import threading
import traceback

from gi.repository import Adw, Gdk, Gio, GLib, Graphene, Gsk, Gtk, Pango

from . import preview, themes
from .disk import writing
from .option_rows import Rows
from .options import LOOK_PAGE
from .settings_page import scrolled, sub_page
from .widgets import BusyCard, drop_card, plural

DATA = os.path.join(GLib.get_user_data_dir(), "ipod-companion")
SITE = "https://themes.rockbox.org/index.php?target="
KINDS = (("Pictures and Layouts", ("wps", "backdrops", "themes")), ("Icons", ("icons",)), ("Fonts", ("fonts",)))
WORTH_CLEANING = 1024 * 1024  # bytes


class ScreenPicture(Gtk.Widget):
    """An iPod's screen, as wide as there is room. It keeps its shape while the picture isn't there yet."""

    def __init__(self, size, description):
        super().__init__(css_classes=["theme-picture"], accessible_role=Gtk.AccessibleRole.IMG)
        self.size = size
        self.texture = None
        self.update_property([Gtk.AccessibleProperty.LABEL], [description])

    def set_texture(self, texture):
        self.texture = texture
        self.queue_draw()

    def do_get_request_mode(self):
        return Gtk.SizeRequestMode.HEIGHT_FOR_WIDTH

    def do_measure(self, orientation, for_size):
        if orientation == Gtk.Orientation.HORIZONTAL:
            return 200, 260, -1, -1
        height = round((for_size if for_size > 0 else 260) * self.size[1] / self.size[0])
        return height - 4, height, -1, -1  # cards in a row can be a pixel wider than others

    def do_snapshot(self, snapshot):
        if self.texture:
            area = Graphene.Rect().init(0, 0, self.get_width(), self.get_height())
            snapshot.append_scaled_texture(self.texture, Gsk.ScalingFilter.TRILINEAR, area)


class ThemeCard(Gtk.Box):
    def __init__(self, page, theme):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, css_classes=["card", "theme-card"],
                         overflow=Gtk.Overflow.HIDDEN)
        self.theme = theme
        self.picture = ScreenPicture(page.screen, f"The menu in {theme.name}")
        overlay = Gtk.Overlay(child=self.picture)
        if theme.current:
            overlay.add_overlay(Gtk.Label(label="In Use", css_classes=["badge", "solid"], halign=Gtk.Align.END,
                                          valign=Gtk.Align.START, margin_top=8, margin_end=8))
        self.append(overlay)

        row = Gtk.Box(spacing=6, margin_top=8, margin_bottom=8, margin_start=12, margin_end=8)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, valign=Gtk.Align.CENTER)
        text.append(Gtk.Label(label=theme.name, xalign=0, ellipsize=Pango.EllipsizeMode.END, max_width_chars=10,
                              css_classes=["heading"], tooltip_text=theme.name))
        text.append(Gtk.Label(label="Part of Rockbox" if theme.stock else GLib.format_size(theme.own_size), xalign=0,
                              css_classes=["caption", "dim-label", "numeric"]))
        row.append(text)
        if theme.missing:
            row.append(Gtk.Image(icon_name="dialog-warning-symbolic", css_classes=["warning"],
                                 tooltip_text="Not on your iPod: " + ", ".join(theme.missing)))
        if not theme.current:
            if not theme.stock:
                remove = Gtk.Button(icon_name="user-trash-symbolic", tooltip_text=f"Remove {theme.name}",
                                    valign=Gtk.Align.CENTER, css_classes=["flat", "circular"])
                remove.connect("clicked", lambda *_: page.remove(theme))
                row.append(remove)
            use = Gtk.Button(label="Use", valign=Gtk.Align.CENTER, tooltip_text=f"Use {theme.name}")
            use.connect("clicked", lambda *_: page.use(theme))
            row.append(use)
        self.append(row)


class ThemesPage(Adw.Bin):
    """The themes on the iPod. Everything that touches its files happens in a thread."""

    def __init__(self, window):
        super().__init__()
        self.window = window
        self.found = None
        self.screen = (320, 240)
        self.target = ""
        self.collection = None
        self.busy = False          # writing to the iPod
        self._job = 0              # the current reading; older ones are thrown away
        self._previews = {}        # what a picture was made from -> the picture
        self._stale = True

        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        self.navigation = Adw.NavigationView()
        self.navigation.add(Adw.NavigationPage(child=self.stack, title="Themes", tag="themes"))
        self.navigation.connect("popped", lambda *_: self._close_look())
        self.set_child(self.navigation)
        self._look = None
        waiting = Adw.StatusPage(title="Reading Your Themes…")
        waiting.set_paintable(Adw.SpinnerPaintable(widget=waiting))
        self.stack.add_named(waiting, "waiting")
        self.error = Adw.StatusPage(icon_name="dialog-warning-symbolic", title="Your Themes Can’t Be Read")
        self.stack.add_named(self.error, "error")

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24,
                      margin_top=18, margin_bottom=36, margin_start=12, margin_end=12)
        self.scroller = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, child=Gtk.Viewport(
            vscroll_policy=Gtk.ScrollablePolicy.NATURAL,
            child=Adw.Clamp(maximum_size=960, tightening_threshold=720, child=box)))
        self.stack.add_named(self.scroller, "themes")

        self.top = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, vhomogeneous=True)
        box.append(self.top)
        self.top.add_named(drop_card("Drop Themes Here", "Zip files or folders, as many as you like", (
            ("Choose Files…", None, self._choose_files, []),
            ("Find Themes", "Open the Rockbox theme site", self._find_themes, ["flat"]))), "drop")
        self.busy_card = BusyCard()
        self.top.add_named(self.busy_card, "busy")

        self.group = Adw.PreferencesGroup(title="On Your iPod")
        self.flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True, column_spacing=12,
                                row_spacing=12, min_children_per_line=1, max_children_per_line=3)
        self.group.add(self.flow)
        box.append(self.group)

        self.tuning = Adw.PreferencesGroup()
        tune = Adw.ActionRow(title="Fine-Tune the Look", subtitle="Font, colors, bars and icons. Choosing a theme sets most of them",
                             activatable=True)
        tune.add_prefix(Gtk.Image(icon_name="applications-graphics-symbolic"))
        tune.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
        tune.connect("activated", lambda *_: self.open_look())
        self.tuning.add(tune)
        box.append(self.tuning)

        self.leftovers = Adw.PreferencesGroup()
        self.leftover_row = Adw.ActionRow(title="Files No Theme Uses")
        self.leftover_row.add_prefix(Gtk.Image(icon_name="user-trash-full-symbolic"))
        clean = Gtk.Button(label="Clean Up…", valign=Gtk.Align.CENTER)
        clean.connect("clicked", lambda *_: self._ask_clean_up())
        self.leftover_row.add_suffix(clean)
        self.leftovers.add(self.leftover_row)
        box.append(self.leftovers)

    def open_look(self):
        if self._look or not self.found or not self.window.model.saved:
            return
        self._look = Rows(self.window)
        page = sub_page(self.navigation, LOOK_PAGE.title, "look", scrolled(self._look.groups(LOOK_PAGE)))
        page.set_sensitive(self.window.writable)
        self.navigation.push(page)

    def _close_look(self):
        if self._look:
            self._look.release()
        self._look = None

    # ---- reading

    def set_ipod(self, report):
        """Show the themes of this iPod, or none."""
        if not report:
            self._job += 1
            self.navigation.pop_to_tag("themes")
            self.found = self.collection = None
            self._previews = {}
            self._stale = True
            self.stack.set_visible_child_name("waiting")
            return
        same = self.found and self.found.root == report.found.root and self.found.usb.path == report.found.usb.path
        self.found = report.found
        self.screen = report.model.screen or (320, 240)
        self.target = report.rockbox.target
        self._stale = self._stale or not same

    def stop_reading(self):
        self._job += 1
        self._stale = True

    def show(self):
        """The page is being looked at: read the themes if that hasn't happened yet."""
        if self.found and self._stale and not self.busy:
            self.reload()

    def reload(self):
        self._stale = False
        self._job += 1
        job, root = self._job, self.found.root
        if not self.collection:
            self.stack.set_visible_child_name("waiting")

        def work():
            try:
                collection, error = themes.collect(root), None
            except Exception as e:
                collection, error = None, explain(e)
            GLib.idle_add(self._show, job, collection, error)
            if not collection:
                return
            for theme in collection.themes:
                if job != self._job:
                    return
                key = self._key(collection, theme)
                picture = self._previews.get(key) or preview.render(root, theme, collection.files, self.screen)
                GLib.idle_add(self._show_preview, job, theme.name, key, picture)

        self.window.start_reading(work)

    def _key(self, collection, theme):
        return (theme.name, tuple(sorted(theme.settings.items())),
                tuple(sorted((f, collection.files[f][1]) for f in theme.files)))

    def _show(self, job, collection, error):
        if job != self._job:
            return
        if not collection:
            self.error.set_description(GLib.markup_escape_text(error))
            self.stack.set_visible_child_name("error")
            self._stale = True
            return
        self.collection = collection
        self.flow.remove_all()
        self.cards = {}
        for theme in sorted(collection.themes, key=lambda t: not t.current):  # the one in use first
            card = self.cards[theme.name] = ThemeCard(self, theme)
            self.flow.append(Gtk.FlowBoxChild(child=card, focusable=False, css_classes=["plain"]))
        self.group.set_visible(bool(collection.themes))
        count = len(collection.themes)
        self.group.set_description(plural(count, "theme", "themes"))
        unused = sum(collection.size(files) for files in collection.unused.values())
        files = sum(len(files) for files in collection.unused.values())
        self.leftovers.set_visible(unused >= WORTH_CLEANING)
        self.leftover_row.set_subtitle(f"{GLib.format_size(unused)} in {plural(files, 'file', 'files')}, "
                                       "left over from themes that are gone")
        self.stack.set_visible_child_name("themes")

    def _show_preview(self, job, name, key, picture):
        if job != self._job:
            return
        if isinstance(picture, tuple):
            width, height, pixels = picture
            picture = Gdk.MemoryTexture.new(width, height, Gdk.MemoryFormat.R8G8B8, GLib.Bytes.new(pixels), width * 3)
        if picture:
            self._previews[key] = picture
            if name in self.cards:
                self.cards[name].picture.set_texture(picture)

    # ---- changing

    def _work(self, title, task, done):
        """Run task(collection, progress) in a thread, then done(result). Problems are shown."""
        if self.window.busy or not self.collection:
            return
        self.busy = True
        self._job += 1  # no pictures meanwhile, the iPod does one thing at a time
        self.busy_card.start(title)
        self.top.set_visible_child_name("busy")
        self.group.set_sensitive(False)
        self.tuning.set_sensitive(False)
        self.leftovers.set_sensitive(False)
        self.window.set_busy(True)
        shown, root = [0.0], self.found.root

        def progress(share):
            if share - shown[0] >= 0.01 or share >= 1:
                shown[0] = share
                GLib.idle_add(self.busy_card.update, share)

        def work():
            try:
                # read again, because the page can still show how it was before the last change
                with writing(root):
                    result, error = task(themes.collect(root), progress), None
            except Exception as e:
                result, error = None, explain(e)
            GLib.idle_add(finish, result, error)

        def finish(result, error):
            self.busy = False
            self.top.set_visible_child_name("drop")
            self.group.set_sensitive(True)
            self.tuning.set_sensitive(True)
            self.leftovers.set_sensitive(True)
            self.window.set_busy(False)
            if self.found:
                self.reload()
                self.window.refresh_quietly()
            if error:
                self.window.toast(error)
            else:
                done(result)

        threading.Thread(target=work, daemon=True).start()

    def add(self, paths, undo=False):
        """Add dropped files. undo: they are themes that were just removed."""
        if self.window.busy:
            self.window.toast("Wait until your iPod is done")
            return
        if not self.collection:  # dropped before the themes were read
            self._add_later(paths)
            return
        screen = self.screen

        def task(collection, progress):
            known = {t.name.lower() for t in collection.themes}
            added, problems, files = [], [], 0
            for i, path in enumerate(paths):
                try:
                    if os.path.realpath(path).startswith(os.path.realpath(collection.root) + os.sep):
                        raise themes.ThemeError("it is already on your iPod")
                    package = themes.open_package(path, screen)
                    themes.install(collection, package, lambda share, at=i: progress((at + share) / len(paths)))
                    added += [name for name in package.themes if name not in added]
                    files += len(package.files)
                    if i + 1 < len(paths):
                        collection = themes.collect(collection.root)
                except (themes.ThemeError, OSError) as e:
                    problems.append((os.path.basename(path.rstrip("/")), explain(e)))
                    if isinstance(e, OSError) and not os.path.isdir(os.path.join(collection.root, ".rockbox")):
                        break  # the iPod is gone
            return added, problems, known, files

        def done(result):
            added, problems, known, files = result
            if len(added) == 1:
                verb = "Put back" if undo else "Updated" if added[0].lower() in known else "Added"
                self.window.toast(f"{verb} {added[0]}", "Use", lambda: self._use_named(added[0]))
            elif added:
                self.window.toast(f"Added {plural(len(added), 'theme', 'themes')}")
            elif files:  # a copy of cleaned up files
                self.window.toast(f"Put back {plural(files, 'file', 'files')}")
            if len(problems) == 1 and not added:
                self.window.toast(f"“{problems[0][0]}” wasn’t added: {problems[0][1]}")
            elif problems:
                dialog = Adw.AlertDialog(heading="Not Everything Could Be Added",
                                         body="\n".join(f"{name}: {why}" for name, why in problems))
                dialog.add_response("close", "Close")
                self.window.present_alert(dialog)

        names = plural(len(paths), "theme", "themes") if len(paths) > 1 else os.path.basename(paths[0].rstrip("/"))
        self._work(f"Adding {names}…", task, done)

    def _add_later(self, paths):
        def wait():
            if self.collection:
                self.add(paths)
            elif self.found and self.stack.get_visible_child_name() == "waiting":
                return True
            return False
        self.show()
        GLib.timeout_add(200, wait)

    def _use_named(self, name):
        def wait():  # the list may still be loading after the theme was added
            theme = self.collection and self.collection.theme(name)
            if theme and not self.window.busy:
                self.use(theme)
            return False
        GLib.timeout_add(300, wait)

    def use(self, theme):
        running = self.found.usb.rockbox_mode

        def done(_):
            self.window.new_theme = theme.name if running else None
            self.window.model.discard({option.key.lower() for option in LOOK_PAGE.options})
            self.window.toast(f"When you unplug your iPod it asks to reboot. Press Select to see {theme.name}."
                              if running else f"Rockbox starts with {theme.name}", timeout=8)
        self._work(f"Setting Up {theme.name}…",
                   lambda collection, _: themes.choose(collection, collection.get(theme.name), running), done)

    def remove(self, theme):
        copy = os.path.join(DATA, "removed-themes", theme.name.replace("/", "_") + ".zip")
        self._work(f"Removing {theme.name}…",
                   lambda collection, _: themes.remove(collection, collection.get(theme.name), copy),
                   lambda _: self.window.toast(f"Removed {theme.name}", "Undo", lambda: self.add([copy], undo=True)))

    def _ask_clean_up(self):
        collection = self.collection
        rows = Adw.PreferencesGroup()
        choices = []
        for title, folders in KINDS:
            folders = [f for f in folders if collection.unused.get(f)]
            if not folders:
                continue
            size = sum(collection.size(collection.unused[f]) for f in folders)
            row = Adw.SwitchRow(title=title, subtitle=GLib.format_size(size), active=True)
            rows.add(row)
            choices.append((row, folders))
        keep = Adw.SwitchRow(title="Keep a Copy on This Computer", active=True,
                             subtitle="A zip file you can drop here to get everything back")
        options = Adw.PreferencesGroup()
        options.add(keep)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.append(rows)
        box.append(options)

        dialog = Adw.AlertDialog(heading="Clean Up Unused Files?", extra_child=box,
                                 body="None of your themes uses these. Fonts that come with Rockbox stay, "
                                      "but fonts you picked by hand for later would go.")
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("clean", "Clean Up")
        dialog.set_response_appearance("clean", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_close_response("cancel")
        for row, _ in choices:
            row.connect("notify::active", lambda *_: dialog.set_response_enabled(
                "clean", any(r.get_active() for r, _ in choices)))

        def chosen(_dialog, response):
            if response != "clean":
                return
            folders = [f for row, names in choices if row.get_active() for f in names]
            copy = None
            if keep.get_active():
                copy = os.path.join(DATA, f"unused-files-{datetime.datetime.now():%Y-%m-%d-%H%M}.zip")
            self._work("Cleaning Up…",
                       lambda collection, progress: themes.clean_up(collection, folders, copy, progress),
                       lambda size: self.window.toast(f"Freed {GLib.format_size(size)}"))
        dialog.connect("response", chosen)
        self.window.present_alert(dialog)

    def _find_themes(self):
        Gtk.UriLauncher(uri=SITE + self.target).launch(self.window, None, None)

    def _choose_files(self):
        archives = Gtk.FileFilter(name="Themes")
        for pattern in ("zip", "tar", "tar.gz", "tgz", "tar.xz", "tar.bz2"):
            archives.add_suffix(pattern)
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(archives)
        dialog = Gtk.FileDialog(title="Add Themes", filters=filters)
        downloads = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_DOWNLOAD)
        if downloads:
            dialog.set_initial_folder(Gio.File.new_for_path(downloads))

        def chosen(_dialog, result):
            try:
                files = dialog.open_multiple_finish(result)
            except GLib.Error:
                return  # closed
            self.add([f.get_path() for f in files if f.get_path()])
        dialog.open_multiple(self.window, None, chosen)


def explain(error):
    if isinstance(error, themes.ThemeError):
        return str(error)
    if isinstance(error, OSError):
        if error.errno in (errno.EIO, errno.ENODEV, errno.ENXIO):
            return "The connection to your iPod was lost"
        return error.strerror or str(error)
    traceback.print_exception(error)
    return str(error) or type(error).__name__

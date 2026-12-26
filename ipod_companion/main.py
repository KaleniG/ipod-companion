import locale
import os
import sys

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402

from . import APP_ID, __version__, device  # noqa: E402
from .window import Window, load_css  # noqa: E402

SHORTCUTS = [
    ("Read Again", "F5 <Control>r"),
    ("Open in Files", "<Control>o"),
    ("Eject", "<Control>e"),
    ("Overview", "<Alt>1"),
    ("Upload", "<Alt>2"),
    ("Music", "<Alt>3"),
    ("Playlists", "<Alt>4"),
    ("Themes", "<Alt>5"),
    ("Settings", "<Alt>6"),
    ("Keyboard Shortcuts", "<Control>question"),
    ("Close Window", "<Control>w"),
    ("Quit", "<Control>q"),
]


class Application(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self.add_main_option("connected", 0, GLib.OptionFlags.NONE, GLib.OptionArg.NONE,
                             "Open only if an iPod is connected", None)
        self.add_main_option(GLib.OPTION_REMAINING, 0, GLib.OptionFlags.NONE, GLib.OptionArg.FILENAME_ARRAY,
                             "Music and themes to add to the iPod", "[FILE…]")
        self.monitor = None

    def do_startup(self):
        Adw.Application.do_startup(self)
        GLib.set_application_name("iPod Companion")
        load_css()
        self.monitor = Gio.VolumeMonitor.get()
        # with the window already open, a newly connected iPod brings it to the front
        self.monitor.connect("mount-added", self._on_mount_added)
        for name, callback, accels in (
            ("about", self._about, []),
            ("shortcuts", self._shortcuts, ["<Control>question"]),
            ("quit", self._quit, ["<Control>q"]),
        ):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", callback)
            self.add_action(action)
            if accels:
                self.set_accels_for_action(f"app.{name}", accels)
        self.set_accels_for_action("win.refresh", ["F5", "<Control>r"])
        self.set_accels_for_action("win.files", ["<Control>o"])
        self.set_accels_for_action("win.eject", ["<Control>e"])
        self.set_accels_for_action("win.page::overview", ["<Alt>1"])
        self.set_accels_for_action("win.page::upload", ["<Alt>2"])
        self.set_accels_for_action("win.page::music", ["<Alt>3"])
        self.set_accels_for_action("win.page::playlists", ["<Alt>4"])
        self.set_accels_for_action("win.page::themes", ["<Alt>5"])
        self.set_accels_for_action("win.page::settings", ["<Alt>6"])
        self.set_accels_for_action("window.close", ["<Control>w"])

    def do_command_line(self, command_line):
        options = command_line.get_options_dict().end().unpack()
        if "connected" in options and not device.is_plugged_in():
            return 0
        self.activate()
        paths = [bytes(p).rstrip(b"\0") for p in options.get(GLib.OPTION_REMAINING, [])]
        if paths:
            here = os.fsencode(command_line.get_cwd() or "/")
            self.get_active_window().add([os.fsdecode(os.path.join(here, p)) for p in paths])
        return 0

    def do_activate(self):
        window = self.get_active_window() or Window(self, self.monitor, demo())
        window.present()

    def _on_mount_added(self, _monitor, mount):
        window = self.get_active_window()
        path = mount.get_root().get_path()
        found = device.find()
        if window and found and path and found.root == path:
            window.present()

    def _shortcuts(self, *_):
        dialog = Adw.ShortcutsDialog()
        section = Adw.ShortcutsSection(title="General")
        for title, accelerator in SHORTCUTS:
            section.add(Adw.ShortcutsItem(title=title, accelerator=accelerator))
        dialog.add(section)
        dialog.present(self.get_active_window())

    def _quit(self, *_):
        window = self.get_active_window()
        if window and window.holds_back():
            window.close()  # which tells or asks why
        else:
            self.quit()  # also when a dialog is open, which close() would only close

    def _about(self, *_):
        Adw.AboutDialog(
            application_name="iPod Companion",
            application_icon=APP_ID,
            version=__version__,
            developer_name="KaleniG",
            developers=["KaleniG"],
            website="https://github.com/KaleniG/ipod-companion",
            comments="See what’s on your iPod as soon as you connect it, add music and manage its Rockbox themes.\n"
                     "Not made or endorsed by Apple or the Rockbox project.",
            license_type=Gtk.License.MIT_X11,
        ).present(self.get_active_window())


def demo():
    """IPOD_COMPANION_ROOT=/some/copy/of/an/iPod shows that folder as if it were connected."""
    root = os.environ.get("IPOD_COMPANION_ROOT")
    if not root:
        return None
    usb = device.UsbDevice(path=root, product_id="1209", maker="Rockbox.org", serial="000000000000", speed=480,
                           disk_model="iFlash-Platform iPod Ada", disk_size=128 * 10**9, sector_size=2048, request_kb=64)
    return device.Found(usb, "", root.rstrip("/"), "vfat")


def main():
    try:
        locale.setlocale(locale.LC_ALL, "")
    except locale.Error:
        pass  # a language that isn't installed
    return Application().run(sys.argv)


if __name__ == "__main__":
    sys.exit(main())

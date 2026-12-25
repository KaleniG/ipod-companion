# The whole way from plugging in an iPod to the window, in a virtual machine
# with GNOME and an emulated iPod (a USB disk with an iPod's IDs):
#
#   nix build -L --impure --expr 'import ./tests/connect.nix { pkgs = import <nixpkgs> { }; }'
#
# Not part of `nix flake check`, because it needs KVM and a full GNOME.
{ pkgs }:

let
  appId = "io.github.kalenig.IpodCompanion";
  # attach [MAKER] [VENDOR]: plug it in, as Rockbox shows it unless told otherwise
  attach = pkgs.writeShellScript "attach" ''
    set -e
    ${pkgs.kmod}/bin/modprobe dummy_hcd
    ${pkgs.kmod}/bin/modprobe g_mass_storage file=/var/ipod.img removable=1 idVendor=''${2:-0x05ac} \
      idProduct=0x1209 iManufacturer=''${1:-Rockbox.org} iProduct=iPod iSerialNumber=0001
  '';
  # an iPod that is already connected when the machine starts
  atBoot.systemd.services.ipod-at-boot = {
    wantedBy = [ "multi-user.target" ];
    before = [ "display-manager.service" ];
    unitConfig.ConditionPathExists = "/var/ipod-at-boot";
    serviceConfig = {
      Type = "oneshot";
      ExecStart = attach;
    };
  };
in
pkgs.testers.runNixOSTest {
  name = "ipod-companion-connect";

  nodes.machine = {
    imports = [ ../nix/module.nix atBoot ];
    programs.ipod-companion.enable = true;

    users.users.alice = {
      isNormalUser = true;
      password = "alice";
      uid = 1000;
    };
    services.displayManager.gdm.enable = true;
    services.desktopManager.gnome.enable = true;
    services.displayManager.autoLogin = {
      enable = true;
      user = "alice";
    };
    environment.gnome.excludePackages = [ pkgs.gnome-tour ];
    services.gnome.gnome-initial-setup.enable = false;
    virtualisation.memorySize = 3072;
    virtualisation.cores = 4;

    # the same machine, stopping at the login screen
    specialisation.login-screen.configuration.services.displayManager.autoLogin.enable = pkgs.lib.mkForce false;
  };

  testScript = ''
    def user(command):
        return f"su - alice -c 'XDG_RUNTIME_DIR=/run/user/1000 DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus {command}'"

    OPEN = user("gdbus call --session --dest org.freedesktop.DBus --object-path / --method org.freedesktop.DBus.NameHasOwner ${appId}") + " | grep -q true"
    MOUNTED = "grep -q ' /run/media/alice/IPOD ' /proc/mounts"

    def action(name):
        machine.succeed(user("gdbus call --session --dest ${appId} --object-path /io/github/kalenig/IpodCompanion/window/1 "
                             f"--method org.gtk.Actions.Activate {name} [] {{}}"))

    def shown():
        """The page with the iPod's data is there: only then can it be ejected."""
        machine.wait_until_succeeds(user("gdbus call --session --dest ${appId} --object-path /io/github/kalenig/IpodCompanion/window/1 "
                                         "--method org.gtk.Actions.Describe eject") + " | grep -q '((true'", timeout=60)
        machine.sleep(2)

    def not_shown():
        machine.wait_until_fails(user("gdbus call --session --dest ${appId} --object-path /io/github/kalenig/IpodCompanion/window/1 "
                                      "--method org.gtk.Actions.Describe eject") + " | grep -q '((true'", timeout=30)

    def unplug():
        machine.succeed("modprobe -r g_mass_storage")

    def desktop():
        machine.wait_until_succeeds("systemctl --user -M alice@ is-active graphical-session.target", timeout=180)
        machine.wait_until_succeeds("pgrep -u alice gnome-shell", timeout=60)
        machine.sleep(12)

    machine.wait_for_unit("multi-user.target")
    machine.succeed(
        "truncate -s 400M /var/ipod.img",
        "printf 'start=2048, size=40960, type=0\nstart=43008, type=b\n' | sfdisk /var/ipod.img",
        "losetup -P /dev/loop7 /var/ipod.img && mkfs.vfat -F 32 -n IPOD /dev/loop7p2",
        "mkdir -p /tmp/i && mount /dev/loop7p2 /tmp/i",
        "mkdir -p /tmp/i/.rockbox/wps /tmp/i/Music/Band/Album /tmp/i/Photos /tmp/i/iPod_Control/iTunes /tmp/i/Notes",
        "printf 'Target: ipodvideo\nMemory: 64\nVersion: 4.0\nFeatures: albumart:rtc:lcd_color\n' > /tmp/i/.rockbox/rockbox-info.txt",
        "for i in 1 2 3; do head -c 40000000 /dev/zero > /tmp/i/Music/Band/Album/$i.flac; done",
        "head -c 9000000 /dev/zero > /tmp/i/Music/Band/Album/4.mp3; head -c 8000000 /dev/zero > /tmp/i/Music/Band/Album/cover.jpg",
        "head -c 50000000 /dev/zero > /tmp/i/Photos/film.mp4; head -c 20000000 /dev/zero > /tmp/i/.rockbox/wps/a.bmp",
        "head -c 9000000 /dev/zero > /tmp/i/Notes/big.txt",
        "umount /tmp/i && losetup -d /dev/loop7",
    )
    desktop()

    with subtest("Without an iPod nothing opens"):
        machine.fail(OPEN)
        machine.succeed("systemctl --user -M alice@ show -P ActiveState ipod-companion.service | grep -qx inactive")

    with subtest("Connecting one opens the app"):
        machine.succeed("${attach}")
        machine.wait_until_succeeds(OPEN, timeout=60)
        machine.wait_until_succeeds(MOUNTED, timeout=60)
        machine.succeed("test -L /dev/ipod")
        shown()
        machine.screenshot("1-connected")

    with subtest("Ejecting it"):
        action("eject")
        machine.wait_until_fails(MOUNTED, timeout=30)
        machine.sleep(3)
        machine.screenshot("2-ejected")
        machine.sleep(32)
        machine.screenshot("3-unplug")
        unplug()
        machine.sleep(5)
        machine.screenshot("4-disconnected")

    with subtest("Connecting it again with the window still open"):
        machine.succeed("${attach}")
        shown()
        machine.screenshot("5-again")

    with subtest("A file still in use keeps it from being ejected"):
        machine.succeed("systemd-run -u holder --uid=alice --working-directory=/run/media/alice/IPOD/Music sleep 3600")
        action("eject")
        machine.sleep(6)
        machine.screenshot("6-in-use")
        machine.succeed(MOUNTED, "systemctl stop holder")
        machine.sleep(3)
        machine.send_key("esc")
        machine.sleep(2)
        machine.succeed(OPEN)

    with subtest("Unplugging it without ejecting"):
        unplug()
        not_shown()
        machine.sleep(2)
        machine.screenshot("7-pulled-out")
        machine.succeed(OPEN)

    with subtest("Unplugging it while it is being read"):
        for _ in range(4):
            machine.succeed("${attach}")
            machine.wait_until_succeeds(MOUNTED, timeout=60)
            unplug()
            machine.sleep(3)
        not_shown()
        machine.succeed(OPEN)
        machine.succeed("${attach}")
        shown()

    with subtest("Apple's disk mode"):
        unplug()
        not_shown()
        machine.succeed("${attach} Apple")
        shown()
        machine.screenshot("8-apple")
        action("eject")
        machine.wait_until_fails(MOUNTED, timeout=30)
        machine.sleep(3)
        machine.screenshot("9-apple-ejected")  # without the wait
        unplug()
        machine.sleep(3)

    with subtest("Not opened by GNOME"):
        machine.succeed(user("gsettings set org.gnome.desktop.media-handling automount false"))
        machine.succeed("${attach}")
        machine.sleep(16)
        machine.fail(MOUNTED)
        machine.screenshot("10-not-open")
        action("mount")
        shown()
        machine.succeed(MOUNTED)
        machine.succeed(user("gsettings reset org.gnome.desktop.media-handling automount"))

    with subtest("Connecting it again after closing the window"):
        machine.succeed(user("gapplication action ${appId} quit"))
        machine.wait_until_fails(OPEN, timeout=30)
        unplug()
        machine.sleep(3)
        machine.fail(OPEN)
        machine.succeed("${attach}")
        machine.wait_until_succeeds(OPEN, timeout=60)
        shown()

    with subtest("Another USB disk is left alone"):
        machine.succeed(user("gapplication action ${appId} quit"))
        machine.wait_until_fails(OPEN, timeout=30)
        unplug()
        machine.sleep(3)
        machine.succeed("${attach} SanDisk 0x0781")
        machine.wait_until_succeeds(MOUNTED, timeout=60)
        machine.sleep(5)
        machine.fail(OPEN, "test -L /dev/ipod")
        unplug()

    def errors():
        machine.fail("journalctl -b --no-pager | grep -A20 -E 'Traceback|(ipod-companion|python).*(CRITICAL|core dump)' >&2")

    errors()

    with subtest("Connected before logging in"):
        machine.succeed("touch /var/ipod-at-boot && sync")
        machine.shutdown()
        machine.start()
        machine.wait_until_succeeds("test -L /dev/ipod", timeout=180)
        desktop()
        machine.wait_until_succeeds(OPEN, timeout=60)
        shown()
        machine.screenshot("11-at-login")
        errors()

    with subtest("Not on the login screen"):
        machine.succeed("/run/current-system/specialisation/login-screen/bin/switch-to-configuration boot || true")
        machine.succeed("/run/current-system/specialisation/login-screen/bin/switch-to-configuration test")
        machine.succeed("systemctl stop display-manager; loginctl terminate-user alice || true")
        machine.sleep(3)
        machine.succeed("systemctl start display-manager")
        machine.wait_until_succeeds("pgrep -f gnome-shell", timeout=90)
        machine.sleep(20)
        machine.succeed("test -L /dev/ipod")
        machine.screenshot("12-login-screen")
        print(machine.execute("loginctl list-sessions; journalctl -b --no-pager | grep -i 'ipod companion' | tail")[1])
        machine.fail("pgrep -f ipod-companion")
  '';
}

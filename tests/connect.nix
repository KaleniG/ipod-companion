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
  # Adding, choosing, removing and cleaning up themes on a real FAT32 disk
  themes = pkgs.writeText "themes.py" ''
    import os, sys
    sys.path.insert(0, "${../.}")
    from ipod_companion import themes

    root = "/run/media/alice/IPOD"
    step = sys.argv[1]
    collection = themes.collect(root)
    if step == "change":
        assert collection.theme("Blue").missing == [], collection.themes
        themes.choose(collection, collection.theme("Blue"), running=True)
        collection = themes.collect(root)
        assert collection.theme("Blue").current
        assert collection.unused == {"wps": {"wps/gone.wps", "wps/gone/a.bmp"}}, collection.unused
        themes.clean_up(collection, ["wps"], "/tmp/unused.zip")
        themes.install(themes.collect(root), themes.open_package("/tmp/unused.zip.theme.zip", (320, 240)))
        collection = themes.collect(root)
        themes.remove(collection, collection.theme("Red"), "/tmp/removed/Red.zip")
    elif step == "interrupted":
        # the theme that was being copied isn't there, and what it left can be cleaned up
        assert [t.name for t in collection.themes] == ["Blue"], collection.themes
        themes.clean_up(collection, list(collection.unused))
        collection = themes.collect(root)
        assert collection.unused == {} and collection.theme("Blue").missing == [], collection
    else:  # after connecting it again
        assert [(t.name, t.current, t.missing) for t in collection.themes] == [("Blue", True, [])], collection.themes
        assert collection.unused == {}, collection.unused
        settings = themes.parse(open(root + "/.rockbox/config.cfg").read())
        assert settings["volume"] == "-30" and settings["wps"] == "/.rockbox/WPS/blue.wps", settings
        assert os.path.getsize(root + "/.rockbox/rockbox.ipod") == 5 and os.path.getmtime(root + "/.rockbox/rockbox.ipod") > 1.7e9
        assert not [f for _, _, names in os.walk(root) for f in names if f.endswith(".part")]
    print("themes ok:", step)
  '';
  # what was added in the app, on a real FAT32 disk
  music = pkgs.writeText "music.py" ''
    import os, sys
    sys.path.insert(0, "${../.}")
    from ipod_companion import music

    root = "/run/media/alice/IPOD"
    found = sorted(os.path.relpath(os.path.join(d, f), root + "/Music")
                   for d, _, names in os.walk(root + "/Music") for f in names if not d.endswith("Band/Album"))
    wanted = ["Band/È_É/cover.jpg", "Band/È_É/What (2).flac", "Band/È_É/What.flac", "Unknown Artist/loose/tape.wav"]
    assert found == sorted(wanted), found
    if sys.argv[1] == "added":
        assert music.updates_itself(root) is False
        music.set_updates_itself(root, True, running=True)
    assert music.updates_itself(root)
    for path in wanted:
        if path.endswith(".flac"):
            data, neat = music._embedded(music.read_tags(root + "/Music/" + path)[1])
            assert neat and music.make_cover(data, 320) is data
    assert not os.path.exists(root + "/" + music.PART)
    print("music ok:", sys.argv[1])
  '';
  makeMusic = pkgs.writeShellScript "make-music" ''
    set -e
    PATH=${pkgs.lib.makeBinPath [ pkgs.ffmpeg-headless pkgs.coreutils ]}
    mkdir -p /tmp/music /tmp/loose /tmp/long /tmp/sync; cd /tmp
    ffmpeg -v error -y -f lavfi -i color=red:s=900x900 -frames:v 1 cover.png
    song() { ffmpeg -v error -y -f lavfi -i "sine=f=$3:d=3" -i cover.png -map 0 -map 1 -c:v copy -disposition:v attached_pic \
      -metadata title="$2" -metadata artist=Band -metadata album="È/É" "music/$1.flac"; }
    song 1 One 440; song 2 Two 550
    for i in 1 2; do ffmpeg -v error -y -i music/$i.flac -map 0 -c copy -metadata artist=Sync -metadata album=Me sync/$i.flac; done
    song 1 What 440; song 2 "What?" 880
    ffmpeg -v error -y -f lavfi -i sine=d=2 loose/tape.wav
    ffmpeg -v error -y -f lavfi -i sine=d=600 long/long.wav
    chmod -R a+rX music loose long sync
  '';
  # sync folders, as if they were chosen in the app
  sync = pkgs.writeText "sync.py" ''
    import glob, json, os, sys
    root, step = "/run/media/alice/IPOD", sys.argv[1]
    [path] = glob.glob(os.path.expanduser("~/.local/share/ipod-companion/ipods/*.json"))
    saved = json.load(open(path))
    [copy] = glob.glob(root + "/.ipod-companion/computers/*.bin")
    assert open(root + "/.ipod-companion/id").read().strip() == saved["ipod"]
    assert b"folders" not in open(copy, "rb").read()
    there = sorted(os.listdir(root + "/Music/Sync/Me")) if os.path.isdir(root + "/Music/Sync/Me") else []
    if step == "choose":
        saved["folders"], saved["auto"] = ["/tmp/sync"], True
        json.dump(saved, open(path, "w"))
    elif step == "synced":
        assert saved["folders"] == ["/tmp/sync"] and len(saved["songs"]) == 2, saved
        assert there == ["One.flac", "Two.flac", "cover.jpg"], there
        os.unlink(path)  # the iPod still has it
    print("sync ok:", step)
  '';
  # temporary songs, merging and playlists on a real FAT32 disk
  tidy = pkgs.writeText "tidy.py" ''
    import os, sys
    sys.path.insert(0, "${../.}")
    from ipod_companion import library, music, playlists, storage
    from ipod_companion.choices import Choices, save

    root, ipod = "/run/media/alice/IPOD", "0" * 32
    def songs():
        return library.read(root, storage.measure(root).songs, ipod)
    def lists():
        return {p.name: p.songs for p in playlists.read(root, [s.path for s in songs()])}

    result = music.add(root, ["/tmp/sync"], music.Options(), songs=songs(), temporary=True)
    assert result.added == ["Temporary/Sync/Me/One.flac", "Temporary/Sync/Me/Two.flac"], result
    assert lists() == {"Temporary Songs": result.added}, lists()
    file = playlists.save(root, "Mix", result.added[::-1])
    file = playlists.save(root, "MIX", result.added[::-1], file)
    assert sorted(os.listdir(root + "/Playlists")) == ["MIX.m3u8", "Temporary Songs.m3u8"], os.listdir(root + "/Playlists")
    moved = music.keep(root, result.added[:1], songs())
    assert moved == {"Temporary/Sync/Me/One.flac": "Music/Sync/Me/One.flac"}, moved
    assert music.merge(root, "Music/Sync/Me/One.flac", "Temporary/Sync/Me/Two.flac", songs()) == "Music/Sync/Me/Two.flac"
    assert lists() == {"MIX": ["Music/Sync/Me/Two.flac"]}, lists()
    choices = Choices()
    choices.keep_both(["È", "A", "", 1], ["È (Live)", "A", "", 2])
    save(root, choices.dump())
    assert Choices.load(root) == choices
    music.remove(root, ["Music/Sync/Me/Two.flac"])
    playlists.delete(root, ["Playlists/MIX.m3u8"])
    assert not os.path.exists(root + "/Music/Sync") and not os.path.exists(root + "/Temporary") and lists() == {}
    assert not os.path.exists(root + "/.ipod-companion/writing")
    os.unlink(root + "/.ipod-companion/choices.json")
    print("tidy ok")
  '';
  pythonForMusic = pkgs.python3.withPackages (p: [ p.mutagen p.pillow ]);
  makeTheme = pkgs.writeShellScript "make-theme" ''
    # make-theme NAME [MEGABYTES]: /tmp/NAME.zip
    set -e
    d=$(mktemp -d); mkdir -p $d/.rockbox/themes $d/.rockbox/wps/$1 $d/.rockbox/fonts
    # another case than the files have, which is the same file on the iPod
    printf 'wps: /.rockbox/WPS/%s.wps\r\nfont: /.rockbox/fonts/12-%s.fnt\r\n' ''${1,,} $1 > $d/.rockbox/themes/$1.cfg
    echo "%xl(a,a.bmp)" > $d/.rockbox/wps/$1.wps
    head -c ''${2:-0}000001 /dev/urandom > $d/.rockbox/wps/$1/a.bmp
    echo font > $d/.rockbox/fonts/12-$1.fnt
    (cd $d && ${pkgs.zip}/bin/zip -qr0 /tmp/$1.zip .rockbox); chmod a+r /tmp/$1.zip
  '';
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

    def repair(picture):
        """After it was pulled out while the app wrote to it"""
        machine.screenshot(picture)
        machine.succeed("test -e /run/media/alice/IPOD/.ipod-companion/writing")
        machine.succeed("grep ' /run/media/alice/IPOD ' /proc/mounts | grep -q ' rw,'")  # nothing upset the disk since
        action("repair")
        machine.wait_until_fails(MOUNTED, timeout=30)
        machine.wait_until_succeeds(MOUNTED, timeout=60)
        shown()
        machine.fail("test -e /run/media/alice/IPOD/.ipod-companion/writing")
        machine.succeed("grep ' /run/media/alice/IPOD ' /proc/mounts | grep -q ' rw,'")

    machine.wait_for_unit("multi-user.target")
    machine.succeed(
        "truncate -s 400M /var/ipod.img",
        "printf 'start=2048, size=40960, type=0\nstart=43008, type=b\n' | sfdisk /var/ipod.img",
        "losetup -P /dev/loop7 /var/ipod.img && mkfs.vfat -F 32 -n IPOD /dev/loop7p2; udevadm settle; sleep 1; udevadm settle",
        "mkdir -p /tmp/i && mount /dev/loop7p2 /tmp/i",
        "mkdir -p /tmp/i/.rockbox/wps /tmp/i/Music/Band/Album /tmp/i/Photos /tmp/i/iPod_Control/iTunes /tmp/i/Notes",
        "printf 'Target: ipodvideo\nMemory: 64\nVersion: 4.0\nFeatures: albumart:rtc:lcd_color\n' > /tmp/i/.rockbox/rockbox-info.txt",
        "for i in 1 2 3; do head -c 40000000 /dev/zero > /tmp/i/Music/Band/Album/$i.flac; done",
        "head -c 9000000 /dev/zero > /tmp/i/Music/Band/Album/4.mp3; head -c 8000000 /dev/zero > /tmp/i/Music/Band/Album/cover.jpg",
        "head -c 50000000 /dev/zero > /tmp/i/Photos/film.mp4; head -c 20000000 /dev/zero > /tmp/i/.rockbox/wps/a.bmp",
        "head -c 9000000 /dev/zero > /tmp/i/Notes/big.txt",
        "printf 'volume: -30\r\nwps: /.rockbox/wps/gone2.wps\r\n' > /tmp/i/.rockbox/config.cfg; echo boot > /tmp/i/.rockbox/rockbox.ipod",
        "rm /tmp/i/.rockbox/wps/a.bmp; mkdir /tmp/i/.rockbox/wps/Gone; echo x > /tmp/i/.rockbox/wps/Gone.wps; head -c 20000000 /dev/zero > /tmp/i/.rockbox/wps/Gone/a.bmp",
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
        machine.wait_until_fails(MOUNTED, timeout=30)  # GNOME ejects it once the file is closed
        machine.sleep(4)  # the eject itself comes after closing it, and would hit the next one
        unplug()
        machine.sleep(3)
        machine.succeed(OPEN, "${attach}")
        shown()

    with subtest("Adding themes"):
        machine.succeed("${makeTheme} Blue 1; ${makeTheme} Red 3; ${makeTheme} Green; cp /tmp/Green.zip /tmp/unused.zip.theme.zip")
        machine.succeed(user("ipod-companion /tmp/Blue.zip /tmp/Red.zip"))
        machine.wait_until_succeeds("test -e /run/media/alice/IPOD/.rockbox/themes/Red.cfg", timeout=60)
        shown()
        machine.sleep(4)
        machine.screenshot("6b-themes")
        machine.succeed(user("${pkgs.python3}/bin/python3 -B ${themes} change"))
        machine.succeed("${makeTheme} Green && test -e /tmp/unused.zip && test -e /tmp/removed/Red.zip")
        machine.succeed("rm /run/media/alice/IPOD/.rockbox/themes/Green.cfg /run/media/alice/IPOD/.rockbox/fonts/12-Green.fnt; rm -r /run/media/alice/IPOD/.rockbox/wps/Green*")
        action("refresh")
        shown()
        action("eject")
        machine.wait_until_fails(MOUNTED, timeout=30)
        machine.sleep(4)  # the eject itself comes after closing it, and would hit the next one
        unplug()
        machine.sleep(3)
        machine.succeed("${attach}")
        shown()
        machine.succeed(user("${pkgs.python3}/bin/python3 -B ${themes} check"))

    with subtest("Unplugging it while a theme is copied"):
        machine.succeed("${makeTheme} Big 90")
        machine.succeed(user("ipod-companion /tmp/Big.zip"))
        machine.wait_until_succeeds("test -e /run/media/alice/IPOD/.rockbox/wps/Big", timeout=60)
        unplug()
        not_shown()
        machine.sleep(3)
        machine.screenshot("6c-pulled-out")
        machine.succeed("${attach}")
        shown()
        repair("6c2-interrupted")
        machine.succeed(user("${pkgs.python3}/bin/python3 -B ${themes} interrupted"))
        machine.succeed(user("${pkgs.python3}/bin/python3 -B ${themes} check"))

    with subtest("Adding music"):
        machine.succeed("${makeMusic}")
        machine.succeed(user("ipod-companion /tmp/music /tmp/loose"))
        machine.wait_until_succeeds("test -e '/run/media/alice/IPOD/Music/Unknown Artist/loose/tape.wav'", timeout=60)
        shown()
        machine.sleep(3)
        machine.screenshot("6d-music")
        machine.succeed(user("${pythonForMusic}/bin/python3 -B ${music} added"))
        machine.succeed(user("ipod-companion /tmp/loose /tmp/music"))  # nothing new
        machine.sleep(3)
        shown()
        machine.screenshot("6e-music-again")

    with subtest("Temporary songs, merging and playlists"):
        machine.succeed(user("${pythonForMusic}/bin/python3 -B ${tidy}"))
        action("refresh")
        shown()
        machine.screenshot("6e1-similar")  # it asks about "What" and "What?"

    with subtest("Syncing a folder when it is connected"):
        def reconnect():
            machine.succeed(user("gapplication action ${appId} quit"))
            machine.wait_until_fails(OPEN, timeout=30)
            machine.succeed("umount /run/media/alice/IPOD; sleep 1")
            unplug()
            machine.sleep(3)
            machine.succeed("${attach}")
            shown()

        machine.succeed(user("${pythonForMusic}/bin/python3 ${sync} choose"))
        reconnect()
        machine.wait_until_succeeds("test -e /run/media/alice/IPOD/Music/Sync/Me/Two.flac", timeout=60)
        shown()
        machine.sleep(2)
        machine.screenshot("6e2-synced")
        machine.succeed(user("${pythonForMusic}/bin/python3 ${sync} synced"))
        reconnect()
        machine.sleep(3)
        machine.screenshot("6e3-restored")
        machine.succeed(user("${pythonForMusic}/bin/python3 ${sync} synced"))
        machine.succeed("rm -r /run/media/alice/IPOD/Music/Sync")

    with subtest("Unplugging it while a song is copied"):
        machine.succeed(user("ipod-companion /tmp/long"))
        machine.wait_until_succeeds("test -e /run/media/alice/IPOD/.rockbox/ipod-companion.part", timeout=60)
        unplug()
        not_shown()
        machine.sleep(3)
        machine.screenshot("6f-pulled-out")
        machine.succeed("${attach}")
        shown()
        machine.succeed(user("ipod-companion /tmp/loose"))
        machine.sleep(2)
        machine.fail("test -e /run/media/alice/IPOD/Music/Sync")  # nothing is written yet, not even by the sync
        repair("6g-interrupted")
        machine.wait_until_succeeds("test -e /run/media/alice/IPOD/Music/Sync/Me/Two.flac", timeout=60)
        machine.fail("test -e /run/media/alice/IPOD/.rockbox/ipod-companion.part")
        shown()
        machine.screenshot("6h-repaired")
        machine.succeed("grep ' /run/media/alice/IPOD ' /proc/mounts | grep -q ' rw,'")
        machine.succeed("rm -r /run/media/alice/IPOD/Music/Sync")
        machine.succeed(user("${pythonForMusic}/bin/python3 -B ${music} cleaned"))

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
        machine.wait_until_succeeds("test -b /dev/sda2", timeout=30)
        machine.sleep(15)  # GNOME opens it, or misses it after one was pulled out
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

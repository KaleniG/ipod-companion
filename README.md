# iPod Companion

A GTK4 + libadwaita app for GNOME that opens when you connect an iPod and
shows what is on it. Works with iPods running [Rockbox](https://www.rockbox.org)
or Apple's own software.

## Features

- **Opens by itself** when an iPod is connected, and after login when one
  already is. Nothing waits in the background for it
- **Storage by kind of content**: music, album art, photos and videos, themes,
  system files and free space, in one bar and a list
- **Music**: songs, albums, artists, playing time, file formats, the artists
  with the most songs and the last song you played
- **About your iPod**: model and generation, display, audio chip, memory, flash
  adapter, file system, Rockbox version, theme and features
- **Eject**, with a countdown in Rockbox mode: version 4.0 doesn't tell the
  memory card to finish saving, so the app says when it is safe to unplug
- **Warnings** when the iPod can only be read, when Rockbox's music library is
  out of date, or when copying may stall (see below)
- Follows your accent color, light and dark style

The app only reads from your iPod. It never changes anything on it.

## How it works

    iPod's disk appears ──► udev ──► your systemd ──► ipod-companion (the window)

The song totals come from Rockbox's own database, so they are there at once.
Without it (Apple's software, or a database that was never built) only the
number of songs is shown. Sizes are the space files really take up.

## Install (NixOS flake)

```nix
# flake.nix
inputs.ipod-companion = {
  url = "github:KaleniG/ipod-companion";
  inputs.nixpkgs.follows = "nixpkgs";
};

# a NixOS module
{ inputs, ... }: {
  imports = [ inputs.ipod-companion.nixosModules.default ];
  programs.ipod-companion = {
    enable = true;
    # openOnConnect = true;      # default
  };
}
```

## If copying stalls in Rockbox mode

Rockbox 4.0 on an iPod Video with a flash adapter stops answering when Linux
reads more than 64 KB at a time. This udev rule keeps requests below that:

```nix
services.udev.extraRules = ''
  ACTION!="remove", SUBSYSTEM=="block", ENV{DEVTYPE}=="disk", ATTRS{idVendor}=="05ac", ATTRS{manufacturer}=="Rockbox.org", ATTR{queue/max_sectors_kb}="64"
'';
```

## Development

```sh
nix build            # the package, with the tests of everything that reads the iPod
nix develop          # a shell with the dependencies

# any folder as if it were a connected iPod
IPOD_COMPANION_ROOT=~/ipod-copy nix run

# plugging in, ejecting and pulling out an emulated iPod, in a virtual machine with GNOME
nix build -L --impure --expr 'import ./tests/connect.nix { pkgs = import <nixpkgs> { }; }'
```

Not made or endorsed by Apple or the Rockbox project.

## License

MIT

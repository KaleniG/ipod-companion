# iPod Companion

A GTK4 + libadwaita app for GNOME that opens when you connect an iPod, shows
what is on it, adds music and manages its Rockbox themes. Works with iPods running [Rockbox](https://www.rockbox.org)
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
- **Adding music**: drop songs, albums, whole folders or zip files on the
  window. Covers become ones Rockbox can show, names ones the iPod can store, and
  songs that are already there are skipped (more below)
- **Themes**: drop zip files or folders on the window to add them, see what
  each theme looks like, choose one, and remove the ones you don't want. It can
  also clean up what removed themes left behind (more below)
- **Eject**, with a countdown in Rockbox mode: version 4.0 doesn't tell the
  memory card to finish saving, so the app says when it is safe to unplug
- **Warnings** when the iPod can only be read, when Rockbox's music library is
  out of date, or when copying may stall (see below)
- Follows your accent color, light and dark style

The app only reads from your iPod, except for what you do in the Music and Themes tabs.

## How it works

    iPod's disk appears ──► udev ──► your systemd ──► ipod-companion (the window)

The song totals come from Rockbox's own database, so they are there at once.
Without it (Apple's software, or a database that was never built) only the
number of songs is shown. Sizes are the space files really take up.

## Adding music

Grown out of [ipod-sc](https://github.com/KaleniG/ipod-sc). Every song is prepared
on the computer, one at a time, and then copied. Your own files are never changed.

- **Folders**: `Music/Artist/Album/01 Title.flac`, from the tags, or the folders as
  you dropped them. Two songs never overwrite each other: the second becomes `Title (2)`
- **Names**: without the characters FAT32 can't store, and short enough for Rockbox
  (260 bytes for a whole path)
- **Covers**: Rockbox only shows baseline JPEG, so PNG and progressive ones are
  converted. They go into the song (FLAC, M4A, MP3) and next to it as `cover.jpg`. A
  picture in the song's folder is used when the song has none
- **Sound**: copied as it is, unless you turn on *Shrink High-Resolution Songs*, which
  turns FLAC and ALAC above CD quality into 16 bit and at most 48 kHz
- **Already there**: a song with the same title, artist, album and length, wherever it
  is on the iPod. They are found through Rockbox's database, so that is quick
- **Finding new songs by itself**: Rockbox's own setting, which looks for changes when
  it starts. The app makes it offer a restart after you added songs
- An interrupted copy never leaves half a song in your music

FLAC, M4A, MP3, Ogg Vorbis and Opus are prepared like this. The other kinds Rockbox
plays (WAV, AIFF, WavPack, APE, Musepack, WMA and more) are copied as they are.

## Themes

- **Add**: drop one or more themes anywhere on the window, or run
  `ipod-companion theme.zip`. Zip and tar files and folders work, also ones from
  GitHub with an extra folder around them, or with versions for several screens.
  Only theme files are copied (skins, pictures, fonts, icons, colors), never
  programs or settings
- **Pictures**: the app draws Rockbox's main menu from the theme's own files, with
  a small version of Rockbox's skin engine (`ipod_companion/preview.py`). Unusual
  themes can look a little different on the iPod
- **Use**: writes the theme to Rockbox's settings. In its USB mode Rockbox only
  reads those when it restarts, so the app makes it offer that: when you unplug
  the iPod it says "Boot changed. Reboot now?". Press Select
- **Remove**: also removes the theme's pictures and fonts, unless another theme
  uses them. You can undo it, and a copy stays in
  `~/.local/share/ipod-companion/removed-themes`
- **Clean up**: finds skins, pictures, icons and fonts that no theme uses, for
  example from themes whose `.cfg` file was deleted by hand. Rockbox's own files
  and its font package are kept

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

# iPod Companion

A GTK4 + libadwaita app for GNOME that opens when you connect an iPod, shows
what is on it, adds, plays and tidies music, and manages playlists and Rockbox themes. Works with iPods running [Rockbox](https://www.rockbox.org)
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
- **Uploading music**: drop songs, albums, whole folders or zip files on the
  window, or choose folders to keep in sync. Covers become ones Rockbox can show, names ones the iPod can store, and
  songs that are already there are skipped (more below)
- **Your songs**: search, sort and play everything on the iPod, delete songs one by
  one, many or all at once, and try new ones apart from the rest (more below)
- **Similar songs**: asks whether two alike songs should become one, and remembers it
- **Playlists**: make, change and delete them. Rockbox shows them in its own menu
- **Rockbox's settings**: about 190 of them, with search, an equalizer and shortcuts, set
  comfortably on the computer (more below)
- **Themes**: drop zip files or folders on the window to add them, see what
  each theme looks like, choose one, and remove the ones you don't want. It can
  also clean up what removed themes left behind (more below)
- **Eject**, with a countdown in Rockbox mode: version 4.0 doesn't tell the
  memory card to finish saving, so the app says when it is safe to unplug
- **Warnings** when the iPod can only be read, when Rockbox's music library is
  out of date, or when copying may stall (see below)
- Follows your accent color, light and dark style

The app only reads from your iPod, except for what you do in the other
tabs, and a small folder with its settings (`.ipod-companion`).

## How it works

    iPod's disk appears ──► udev ──► your systemd ──► ipod-companion (the window)

The song totals come from Rockbox's own database, so they are there at once.
Without it (Apple's software, or a database that was never built) only the
number of songs is shown. Sizes are the space files really take up.

## Uploading music

Grown out of [ipod-sc](https://github.com/KaleniG/ipod-sc). Every song is prepared
on the computer, one at a time, and then copied. Your own files are never changed.

- **Folders**: `Music/Artist/Album/01 Title.flac`, always from the tags.
  Without tags it is `Unknown Artist` and the folder the song was in. Two songs never overwrite each other: the second becomes `Title (2)`
- **Names**: without the characters FAT32 can't store, and short enough for Rockbox
  (260 bytes for a whole path)
- **Covers**: Rockbox only shows baseline JPEG, so PNG and progressive ones are
  converted. They go into the song (FLAC, M4A, MP3) and next to it as `cover.jpg`. A
  picture in the song's folder is used when the song has none
- **Sound**: copied as it is, unless you turn on *Shrink High-Resolution Songs*, which
  turns FLAC and ALAC above CD quality into 16 bit and at most 48 kHz
- **Already there**: a song with the same title, artist, album and length, wherever it
  is on the iPod. They are found through Rockbox's database, so that is quick
- **Finding new songs by itself**: Rockbox's own setting, in Settings → Library and Files. It looks
  for changes when it starts, so the app makes it offer a restart after you added songs
- An interrupted copy never leaves half a song in your music. If the cable was pulled while
  copying, the disk itself can be damaged, so the app offers to repair it before it writes more

### Sync folders

All the music in a sync folder goes to the iPod when you press *Sync Now*, or by itself
with *Sync When Connected*. Hidden folders are left out.

- Songs that are gone from the folders are only removed from the iPod after the app
  asked you. If a folder is missing, empty or can't be read, its songs stay
- Songs you uploaded by hand don't take part, unless the same song is in a sync folder
- A song another computer syncs too is never offered for removal
- Songs that changed on the computer are updated if *Replace Songs That Are Already
  There* is on. The same goes for songs made with other choices for covers or shrinking
- Songs you delete in the Music tab stay away. *Deleted Songs* in the Upload tab lets them
  come back. Songs deleted in another way, for example with Files, come back by themselves
- If you stop syncing a folder, its songs stay on the iPod

### Where the choices are kept

Each computer has its own sync folders, cover size and other choices for each iPod:

- on the computer in `~/.local/share/ipod-companion/ipods`, as readable JSON
- on the iPod in `.ipod-companion/computers`, encrypted (AES-256-GCM). The key is made
  from `/etc/machine-id` and your user, and never saved. If the computer loses its copy,
  the app takes it back from the iPod. After a reinstall there is a new machine ID, so
  that copy can't be read any more

Next to each encrypted file is a list of keyed hashes of the songs that computer syncs, so
another one can tell that a song is still needed. *Find New Songs by Itself* is Rockbox's
own setting, in the Settings tab, so it is the same on every computer.

### Formats

FLAC, M4A, MP3, Ogg Vorbis and Opus are prepared like this. The other kinds Rockbox
plays (WAV, AIFF, WavPack, APE, Musepack, WMA and more) are copied as they are.

## Music

- **Search** looks at everything, or in one field with `title:` `artist:` `album:` `duration:`
  `date:` `type:` `kind:`, like in a search engine:

  | Search | Finds |
  |---|---|
  | `title:"hello" artist:adele` | both have to match; quotes keep words together |
  | `duration:"3:07"` `duration:3` | exactly that long; anything from 3:00 to 3:59 |
  | `duration:>4:00` `duration:3:00..3:30` | longer than; between. Also `<` `>=` `<=` |
  | `date:2026-07` `date:>2025` `date:16/07/2026` | added in that month; after that year; on that day |
  | `type:flac -kind:synced` | FLAC files, without the synced ones |

  Capitals and accents make no difference, and a quote inside quotes is written `\"`
- **Temporary songs**: drop music on this tab, or use *Try Songs*. It goes to a folder of
  its own, `Temporary`, with a playlist *Temporary Songs*. Songs you already have are skipped. *Keep*
  moves a song to the others, and so does uploading or syncing it
- **Deleting** never touches the files on your computer. *Delete All Music and Playlists* leaves
  themes, settings and other files alone
- **Playing** happens on the computer. A song needs far less than the iPod can deliver. The
  controls fit what is played: a single song has no next one. Dialogs have their own, and listening to
  a song in one pauses the music until the dialog is closed

### Similar songs

After an upload or a sync, and for songs that were there before, the app looks for the same title
by the same artist, also when it is written differently (`A & B`, `A feat. B`) or is another
version (live, acoustic, instrumental, remastered). For each pair you can keep one, keep both or
decide later. The one you keep takes the place of the other in playlists, and the other isn't copied
again. *Similar Songs* in the menu lists what is waiting and what you decided. The answers are on
the iPod, in `.ipod-companion/choices.json`, so other computers know them too.

## Playlists

They are `.m3u8` files in Rockbox's playlist folder (`/Playlists`), made of songs that are on the
iPod. Moving, merging or deleting songs in the app keeps them right. Older `.m3u` files are
shown too and become `.m3u8` when you change them.

## Settings

Everything Rockbox 4.0 keeps in `config.cfg` for an iPod Video, except recording, radio, level
meters and voice. *USB Mode* is left out too, because with *Charge Only* the iPod doesn't show up
on computers. How it looks (font, colors, icons) is in the Themes tab, because a theme sets it.

- Changes are collected until you press **Apply**. Rockbox reads them when it restarts, so
  it asks to reboot when you unplug the iPod. If you don't, and change a setting on the iPod, Rockbox
  writes its old ones again
- An arrow next to a setting takes it back to Rockbox's own value. Settings the app doesn't know stay
  as they are
- **Equalizer**: presets of your own are saved in `.rockbox/eqs`, where Rockbox finds them too
- **Shortcuts**: Rockbox's Shortcuts menu (`.rockbox/shortcuts.txt`)
- **Name**: what this app calls the iPod (`.rockbox/playername.txt`)

`ipod_companion/options.py` describes the settings. The tests compare it with
`tests/rockbox-4.0.json`, which was taken from Rockbox's source.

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

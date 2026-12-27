# Screenmark

![Screenmark: draw on your screen and highlight your cursor](docs/images/social-preview-1-hero.png)

Screen annotation and cursor presentation tools for Linux Mint and other X11 desktops:
draw over any window, highlight or spotlight the cursor, and zoom around it while you
present, teach or record. Written in Python with PyQt6 and python-xlib.

## Install

### AppImage

Download `Screenmark-x86_64_v<version>.AppImage` from the [latest release](https://github.com/Poukame/screenmark/releases/latest), then:

```bash
chmod +x Screenmark-x86_64_v*.AppImage
./Screenmark-x86_64_v*.AppImage
```

### Flatpak

```bash
flatpak install --user https://poukame.github.io/screenmark/screenmark.flatpakref
```

Screenmark comes from its own signed repository, and Flatpak checks the signature of each version it installs.
The KDE runtime it needs comes from [Flathub](https://flathub.org), which Flatpak offers to add if you don't have it.

### First steps

Screenmark lives in the system tray. Left-click the tray icon to annotate, or right-click it for the menu.
Turn on *Settings → General → Start Screenmark when you log in* for autostart.

### Updates

Screenmark looks for a new version when it starts and once a day, and tells you when there is one.
Click *Update* in *Settings → About*, then restart when it suits you. You can turn the automatic check off there.

Version 1.0.3 and earlier can't update themselves: quit the old version (tray icon → *Quit*), then download the latest AppImage by hand one last time.

If you switch between the AppImage and the Flatpak, turn off *Start Screenmark when you log in* in the old one and remove it, or both will start and compete for the shortcuts. Settings are not carried over.

## Features

![Annotation tools: arrows, shapes, text and highlighter over any app](docs/images/social-preview-2-annotate.png)

![Cursor tools: highlight, spotlight and zoom](docs/images/social-preview-3-cursor.png)

| Feature | Details |
|---|---|
| Annotate screen (with or without controls) | Free hand, highlighter, arrow, rectangle, circle, text. Floating controls bar |
| Favorite colors, random colors, line weight | 5 favorite colors (keys 1–5), `[` `]`, Alt+1–9 |
| Drawing modifiers | Shift: straight lines, squares, circles, 45° arrows · Alt: fill · Ctrl: opposite of the auto-erase setting for that stroke |
| Select and delete items | Right-click an item to delete it |
| Auto erase with delay, keep session | Yes (Settings → Annotate) |
| Whiteboard | `W` |
| Use your apps while annotating | Hold `²` (the key left of `1`): clicks and scrolling go to the apps below, to change slides for example. Release it to draw again. The key can be changed in Settings → Annotate |
| Save / copy screenshot | `Ctrl+S` (to ~/Pictures/Screenmark) / `Ctrl+C` |
| Annotation tool indicator, shortcut overlay | Yes, plus `?` for the overlay |
| Highlight cursor | Circle, squircle or rhombus; color, opacity, size, solid/dashed border, glow |
| Click animation, show only on click, hide when idle | Ripple or pulse |
| Spotlight | Circle or squircle, size, darkness |
| Zoom cursor | Live lens (circle or squircle), level, size, border, dim background |
| Full screen zoom | Uses Cinnamon's/GNOME's built-in magnifier, with a fallback when that isn't available |
| Size / zoom shortcuts while active | `[` `]` size, `-` `=` zoom level (grabbed only while a mode is on) |
| Global shortcuts (editable) | Ctrl+Alt+A annotate · Ctrl+Alt+Shift+A without controls · Ctrl+Alt+H highlight · Ctrl+Alt+S spotlight · Ctrl+Alt+Z zoom · Ctrl+Alt+F full screen zoom |

Command line (it also controls a running instance, so you can bind these in Cinnamon's Keyboard settings):

```bash
Screenmark-x86_64_v<version>.AppImage annotate|annotate-no-controls|highlight|spotlight|zoom|full-screen-zoom|clear|settings|quit
```

With the Flatpak, start the command with `flatpak run io.github.poukame.Screenmark` instead.

Settings are stored in `~/.config/screenmark/settings.json`, or in
`~/.var/app/io.github.poukame.Screenmark/config/screenmark/settings.json` for the Flatpak.

## Limitations

- Wayland. Screenmark needs an X11 session; Linux Mint Cinnamon uses X11 by default.
- The zoom lens builds its image from the application windows under the cursor, so Cinnamon's own panel shows up dark inside the lens.

## Development

```bash
python3 -m venv .venv && .venv/bin/pip install PyQt6 python-xlib
.venv/bin/python -m screenmark
./build-appimage.sh          # -> dist/Screenmark-x86_64_v<version>.AppImage and its .sha256
./build-flatpak.sh           # -> build/flatpak-repo, not signed: for local tests
```

### Releasing

1. Set the version and date in `pyproject.toml`, `screenmark/__init__.py`, `screenmark/CHANGELOG.md` and `packaging/flatpak/io.github.poukame.Screenmark.metainfo.xml`.
2. Build both: `./build-appimage.sh` and `GPG_KEY=<key ID> ./build-flatpak.sh`.
3. Publish the Flatpak with `GPG_KEY=<key ID> ./publish-flatpak.sh` (it asks before pushing), and check that it installs.
4. Create the GitHub release `v<version>`, not a draft or pre-release, with the AppImage and its `.sha256`, and the notes under exactly `## What's new`.

The app announces the GitHub release as soon as it exists, so the Flatpak must already be there, and the AppImage refuses to update without the `.sha256`.

## License

Screenmark is free software, released under the [GNU General Public License v3.0 or later](LICENSE).
The AppImage bundles PyQt6 (GPL-3.0), Qt 6 (LGPL-3.0) and python-xlib (LGPL-2.1+).

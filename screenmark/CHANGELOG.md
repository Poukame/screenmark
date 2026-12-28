## 1.1.0 (2026-12-28)

- **Update from the app.** Screenmark tells you when a new version is out, never while you are annotating, using the spotlight or zooming. Click *Update* in Settings → About, then restart when it suits you. It looks for a new version when it starts and once a day; you can turn that off in the same tab.
- **New About tab.** Settings → About shows your version, what changed in it and whether a newer one is available.
- **Also available as a Flatpak.** See the [README](https://github.com/Poukame/screenmark#install) for how to install it.
- If you have 1.0.3 or earlier, quit it (tray icon → Quit), then download this version by hand one last time. After that, updates happen in the app.

## 1.0.3 (2026-12-14)

- **Hold a key to use your apps while annotating.** Hold `²` (the key left of `1`) and your clicks and scrolling go to the app under your annotations, to change slides for example. Release it and you are back on the tool you were using, with your drawings untouched. Apps receive plain clicks: the key never reaches them. Change the key (or turn it off) in Settings → Annotate → *Hold to use your apps*.
- The one-way interactive mode (`I` key and ☝ button) is gone: holding the key replaces it.

## 1.0.2 (2026-12-10)

- **The annotation tool bar remembers where you put it.** Drag the bar somewhere (for example onto a secondary screen, so it stays out of your screen recording) and it reopens there next time, even after quitting and relaunching Screenmark. If that spot is no longer on a connected screen, the bar goes back to the top centre of the screen under the cursor.

## 1.0.1 (2026-12-03)

- **On-screen messages are now off by default.** Tool names, line weight and screenshot notices no longer pop up at the bottom of the screen, so they stay out of your screen recordings. Turn them back on in Settings → General → "Show on-screen messages".
- **Line weight applies live.** Changing the line weight in Settings now takes effect right away, without restarting the app.
- **Clearer auto-erase label.** Holding Ctrl while drawing does the opposite of the auto-erase setting for that stroke; the setting now says so.

## 1.0.0 (2026-12-03)

First release of Screenmark: draw on your screen and highlight your cursor on Linux (X11).

### Features
- **Annotate**: free hand, highlighter, arrow, rectangle, circle and text over any window, with a floating controls bar
- 5 favorite colors, adjustable line weight, undo/redo, auto-erase, whiteboard mode
- **Interactive mode**: click through to your apps without closing the annotations
- Save or copy an annotated screenshot
- **Cursor highlight** with click animations (ripple or pulse)
- **Spotlight**: dims everything except the area around the cursor
- **Zoom**: a live lens around the cursor, or full-screen zoom using Cinnamon's/GNOME's built-in magnifier
- Editable global shortcuts, a tray menu and command-line control

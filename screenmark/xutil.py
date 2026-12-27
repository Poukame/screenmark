"""X11 helpers: global hotkeys, pointer state, input shapes, window compositing
and the Cinnamon/GNOME full-screen magnifier."""
import os
import select
import shutil
import subprocess
import threading
import time

from PyQt6.QtCore import QObject, QRect, pyqtSignal
from PyQt6.QtGui import QImage, QPainter, QColor
from Xlib import X, XK, display as xdisplay, error as xerror
from Xlib.ext import shape

from . import runtime

# ---------------------------------------------------------------- key parsing

_MODS = {
    "ctrl": X.ControlMask, "control": X.ControlMask,
    "shift": X.ShiftMask,
    "alt": X.Mod1Mask,
    "meta": X.Mod4Mask, "super": X.Mod4Mask, "win": X.Mod4Mask,
}
_KEYNAMES = {
    "[": "bracketleft", "]": "bracketright", "-": "minus", "=": "equal", "+": "plus",
    ",": "comma", ".": "period", "/": "slash", "\\": "backslash", ";": "semicolon",
    "'": "apostrophe", "`": "grave", "space": "space", "esc": "Escape", "escape": "Escape",
    "return": "Return", "enter": "Return", "tab": "Tab", "backspace": "BackSpace",
    "del": "Delete", "delete": "Delete", "ins": "Insert", "insert": "Insert",
    "home": "Home", "end": "End", "pgup": "Prior", "pgdown": "Next",
    "up": "Up", "down": "Down", "left": "Left", "right": "Right", "print": "Print",
}
_RELEVANT = X.ControlMask | X.ShiftMask | X.Mod1Mask | X.Mod4Mask
# Lock (Caps) and Mod2 (NumLock) variants that must be grabbed as well.
_IGNORED_VARIANTS = (0, X.LockMask, X.Mod2Mask, X.LockMask | X.Mod2Mask)


def parse_sequence(seq):
    """'Ctrl+Alt+A' -> (modmask, keysym) or None."""
    if not seq:
        return None
    seq = seq.split(",")[0].strip()       # only the first chord of a QKeySequence
    parts = seq.split("+")
    # handle a literal '+' key ("Ctrl++")
    if seq.endswith("++"):
        parts = seq[:-2].split("+") + ["+"]
    mods, key = 0, None
    for part in parts:
        p = part.strip()
        if not p:
            continue
        if p.lower() in _MODS:
            mods |= _MODS[p.lower()]
        else:
            key = p
    if key is None:
        return None
    name = _KEYNAMES.get(key.lower(), key)
    if len(name) == 1:
        name = name.lower()
    keysym = XK.string_to_keysym(name)
    if keysym == 0:
        keysym = XK.string_to_keysym(key)
    if keysym == 0:
        return None
    return mods, keysym


class HotkeyManager(QObject):
    """Grabs global keys on the X root window in a background thread."""
    activated = pyqtSignal(str)
    grab_failed = pyqtSignal(str, str)     # name, sequence

    def __init__(self):
        super().__init__()
        self._lock = threading.Lock()
        self._wanted = {}          # name -> sequence
        self._dirty = True
        self._released = []        # events to set once the current bindings are in place
        self._stop = False
        self._thread = threading.Thread(target=self._run, name="hotkeys", daemon=True)
        self._thread.start()

    def set_bindings(self, bindings):
        with self._lock:
            self._wanted = dict(bindings)
            self._dirty = True

    def release(self, timeout=1.0):
        """Ungrab every shortcut and wait for the X server to have done it.

        False if the thread is gone or does not answer within `timeout` seconds. The shortcuts
        can be bound again afterwards with set_bindings().
        """
        if not self._thread.is_alive():
            return False
        done = threading.Event()
        with self._lock:
            self._wanted = {}
            self._dirty = True
            self._released.append(done)
        return done.wait(timeout)

    def stop(self):
        self._stop = True

    def _run(self):
        disp = xdisplay.Display()
        root = disp.screen().root
        grabbed = {}               # (keycode, mods) -> name
        while not self._stop:
            with self._lock:
                dirty, wanted = self._dirty, dict(self._wanted)
                released, self._released = self._released, []
                self._dirty = False
            if dirty:
                for (code, mods) in list(grabbed):
                    for extra in _IGNORED_VARIANTS:
                        root.ungrab_key(code, mods | extra)
                grabbed.clear()
                disp.sync()
                for name, seq in wanted.items():
                    parsed = parse_sequence(seq)
                    if not parsed:
                        continue
                    mods, keysym = parsed
                    code = disp.keysym_to_keycode(keysym)
                    if not code:
                        self.grab_failed.emit(name, seq)
                        continue
                    catcher = xerror.CatchError(xerror.BadAccess)
                    for extra in _IGNORED_VARIANTS:
                        root.grab_key(code, mods | extra, True, X.GrabModeAsync, X.GrabModeAsync,
                                      onerror=catcher)
                    disp.sync()
                    if catcher.get_error():
                        self.grab_failed.emit(name, seq)
                        for extra in _IGNORED_VARIANTS:
                            root.ungrab_key(code, mods | extra)
                        continue
                    grabbed[(code, mods)] = name
                disp.sync()
                for done in released:
                    done.set()
            ready, _, _ = select.select([disp.fileno()], [], [], 0.1)
            while disp.pending_events():
                ev = disp.next_event()
                if ev.type == X.KeyPress:
                    name = grabbed.get((ev.detail, ev.state & _RELEVANT))
                    if name:
                        self.activated.emit(name)
        disp.close()


# ------------------------------------------------------------ pointer & shape

class XState:
    """Main-thread X connection used for pointer queries and window shaping."""

    def __init__(self):
        self.disp = xdisplay.Display()
        self.root = self.disp.screen().root
        self._has_composite = self.disp.has_extension("Composite")
        if self._has_composite:
            from Xlib.ext import composite  # noqa: F401  (registers methods)
        self._tree_cache = (0.0, [])

    def pointer(self):
        """Return (x, y, buttons_down: bool)."""
        q = self.root.query_pointer()
        down = bool(q.mask & (X.Button1Mask | X.Button2Mask | X.Button3Mask))
        return q.root_x, q.root_y, down

    def key_down(self, keycode):
        """True while the key with this X keycode is physically held down."""
        keymap = self.disp.query_keymap()
        return bool(keymap[keycode // 8] & (1 << (keycode % 8)))

    def set_click_through(self, wid, click_through):
        win = self.disp.create_resource_object("window", int(wid))
        if click_through:
            win.shape_rectangles(shape.SO.Set, shape.SK.Input, X.Unsorted, 0, 0, [])
        else:
            win.shape_mask(shape.SO.Set, shape.SK.Input, 0, 0, X.NONE)
        self.disp.flush()

    # -- compositing of the windows below our overlays (used by the zoom lens)
    def _toplevels(self):
        now = time.monotonic()
        stamp, cached = self._tree_cache
        if now - stamp < 0.3:
            return cached
        result = []
        try:
            for w in self.root.query_tree().children:
                try:
                    attrs = w.get_attributes()
                    if attrs.map_state != X.IsViewable or attrs.win_class == X.InputOnly:
                        continue
                    g = w.get_geometry()
                    result.append((w, g.x, g.y, g.width + 2 * g.border_width,
                                   g.height + 2 * g.border_width, g.depth))
                except xerror.XError:
                    continue
        except xerror.XError:
            pass
        self._tree_cache = (now, result)
        return result

    def capture_below(self, rect, exclude_ids):
        """Compose the screen content inside rect (QRect, root coords) from the
        individual windows, skipping our own overlay windows."""
        if not self._has_composite:
            return None
        img = QImage(rect.width(), rect.height(), QImage.Format.Format_RGB32)
        img.fill(QColor(0, 0, 0))
        p = QPainter(img)
        for w, x, y, wd, ht, depth in self._toplevels():
            if w.id in exclude_ids:
                continue
            inter = rect.intersected(QRect(x, y, wd, ht))
            if inter.isEmpty():
                continue
            pix = None
            try:
                pix = w.composite_name_window_pixmap()
                raw = pix.get_image(inter.x() - x, inter.y() - y, inter.width(), inter.height(),
                                    X.ZPixmap, 0xFFFFFFFF)
            except xerror.XError:
                continue
            finally:
                if pix is not None:
                    try:
                        pix.free()
                    except xerror.XError:
                        pass
            data = raw.data
            if len(data) < inter.width() * inter.height() * 4:
                continue
            fmt = QImage.Format.Format_ARGB32_Premultiplied if depth == 32 else QImage.Format.Format_RGB32
            part = QImage(data, inter.width(), inter.height(), inter.width() * 4, fmt)
            p.drawImage(inter.x() - rect.x(), inter.y() - rect.y(), part)
        p.end()
        return img


# ------------------------------------------------------- desktop magnifier

class DesktopMagnifier:
    """Full-screen zoom through Cinnamon's (or GNOME's) built-in magnifier."""
    SCHEMAS = [
        ("org.cinnamon.desktop.a11y.applications", "org.cinnamon.desktop.a11y.magnifier"),
        ("org.gnome.desktop.a11y.applications", "org.gnome.desktop.a11y.magnifier"),
    ]

    def __init__(self):
        self.app_schema = self.mag_schema = None
        if not shutil.which("gsettings"):
            return
        try:
            out = subprocess.run(["gsettings", "list-schemas"], capture_output=True, text=True,
                                 timeout=3).stdout.split()
        except (OSError, subprocess.SubprocessError):
            return
        schemas = self.SCHEMAS
        if runtime.kind() == "flatpak":
            # The sandbox has the schemas of both desktops; only those of the running one work.
            desktop = os.environ.get("XDG_CURRENT_DESKTOP", "")
            cinnamon, gnome = schemas
            schemas = [cinnamon] if "Cinnamon" in desktop else [gnome] if "GNOME" in desktop else []
        for app_schema, mag_schema in schemas:
            if app_schema in out and mag_schema in out:
                self.app_schema, self.mag_schema = app_schema, mag_schema
                break
        self._saved_factor = None

    @property
    def available(self):
        return self.app_schema is not None

    def _gs(self, *args):
        try:
            subprocess.run(["gsettings", *args], capture_output=True, timeout=3)
        except (OSError, subprocess.SubprocessError):
            pass   # as when it fails; an exception in a slot would abort the app

    def enable(self, factor):
        if not self.available:
            return False
        self._gs("set", self.mag_schema, "mag-factor", str(float(factor)))
        self._gs("set", self.mag_schema, "mouse-tracking", "proportional")
        self._gs("set", self.app_schema, "screen-magnifier-enabled", "true")
        return True

    def set_factor(self, factor):
        if self.available:
            self._gs("set", self.mag_schema, "mag-factor", str(float(factor)))

    def disable(self):
        if self.available:
            self._gs("set", self.app_schema, "screen-magnifier-enabled", "false")

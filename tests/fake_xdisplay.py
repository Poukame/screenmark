"""A stand-in for the X display of the hotkey thread, so that its loop runs without a server."""
import os
import threading
import time
from types import SimpleNamespace


class FakeDisplay:
    def __init__(self, log):
        self.log = log                  # "grab", "ungrab" and "sync", in the order they happen
        self.held = set()               # (keycode, modifiers) currently grabbed
        self.open = threading.Event()   # clear it to make the next sync hang
        self.open.set()
        self.syncing = threading.Event()    # set while a sync hangs
        self._read, self._write = os.pipe()

    def screen(self):
        return SimpleNamespace(root=self)

    def grab_key(self, code, modifiers, *args, **kwargs):
        self.held.add((code, modifiers))
        self.log.append("grab")

    def ungrab_key(self, code, modifiers):
        self.held.discard((code, modifiers))
        self.log.append("ungrab")

    def keysym_to_keycode(self, keysym):
        return keysym & 0xFF

    def sync(self):
        if not self.open.is_set():
            self.syncing.set()
            self.open.wait()
            self.syncing.clear()
        time.sleep(0.01)    # a round trip: whoever does not wait for it gets there first
        self.log.append("sync")

    def fileno(self):
        return self._read

    def pending_events(self):
        return 0

    def close(self):
        os.close(self._read)
        os.close(self._write)


def wait_for(condition, timeout=2.0):
    end = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.005)


def wait_until_bound(display):
    """Until the thread is done binding: the last grab, its error check and the final sync."""
    wait_for(lambda: display.log[-3:] == ["grab", "sync", "sync"])


def start_hotkeys(monkeypatch, log):
    """A real HotkeyManager on a fake display, and that display; stop it with stop_hotkeys()."""
    from screenmark import xutil

    display = FakeDisplay(log)
    monkeypatch.setattr(xutil.xdisplay, "Display", lambda: display)
    return xutil.HotkeyManager(), display


def stop_hotkeys(hotkeys, display):
    display.open.set()
    hotkeys.stop()
    hotkeys._thread.join(2)

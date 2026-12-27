import threading
import time

import pytest

from fake_xdisplay import start_hotkeys, stop_hotkeys, wait_until_bound

BINDINGS = {"annotate": "Ctrl+Alt+A"}
VARIANTS = 4    # each shortcut is also grabbed with Caps Lock and Num Lock


@pytest.fixture
def running(monkeypatch):
    log = []
    hotkeys, display = start_hotkeys(monkeypatch, log)
    hotkeys.set_bindings(BINDINGS)
    wait_until_bound(display)
    yield hotkeys, display
    stop_hotkeys(hotkeys, display)


def test_release_returns_once_ungrabbed_and_synced(running):
    hotkeys, display = running
    before = len(display.log)
    assert hotkeys.release() is True
    done = display.log[before:]
    assert not display.held
    assert done.count("ungrab") == VARIANTS
    assert done[-1] == "sync"


def test_release_is_not_answered_by_an_earlier_update(running):
    hotkeys, display = running
    display.open.clear()
    hotkeys.set_bindings({"clear": "Ctrl+Alt+C"})
    assert display.syncing.wait(2)          # the thread is busy with that update
    threading.Timer(0.05, display.open.set).start()
    assert hotkeys.release() is True
    assert not display.held


def test_release_gives_up_on_a_stuck_thread(running):
    hotkeys, display = running
    display.open.clear()
    start = time.monotonic()
    assert hotkeys.release(timeout=0.2) is False
    assert time.monotonic() - start < 1.0


def test_release_on_a_dead_thread(running):
    hotkeys, display = running
    stop_hotkeys(hotkeys, display)
    start = time.monotonic()
    assert hotkeys.release(timeout=5) is False
    assert time.monotonic() - start < 1.0


def test_bindings_work_again_after_a_release(running):
    hotkeys, display = running
    assert hotkeys.release() is True
    hotkeys.set_bindings(BINDINGS)
    wait_until_bound(display)
    assert len(display.held) == VARIANTS
    assert hotkeys.release() is True
    assert not display.held

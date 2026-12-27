from types import SimpleNamespace

import pytest
from PyQt6.QtCore import QObject, QTimer, pyqtSignal
from PyQt6.QtWidgets import QSystemTrayIcon

from fake_xdisplay import start_hotkeys, stop_hotkeys, wait_until_bound
from screenmark import app as app_module
from screenmark import settings as settings_module
from screenmark.app import SERVER_NAME, Controller, UpdateNotifier
from screenmark.settings import Settings
from screenmark.updater import State, Updater
from test_updater import FakeInstaller

TITLE = "Screenmark 1.1.0 is available"
TEXT = "Open Settings → About to update."
RESTART_FAILED = "Could not restart. Quit Screenmark and open it again."


class FakeTray:
    def __init__(self):
        self.messages = []
        self.available = True

    def isSystemTrayAvailable(self):
        return self.available

    def showMessage(self, title, text, *rest):
        self.messages.append((title, text))


@pytest.fixture(autouse=True)
def config(tmp_path, monkeypatch):
    monkeypatch.setattr(settings_module, "CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(settings_module, "CONFIG_FILE", str(tmp_path / "settings.json"))


def make_notifier(annotating=False, **kwargs):
    state = SimpleNamespace(annotating=annotating)
    tray = FakeTray()
    notifier = UpdateNotifier(Settings(), tray, lambda: state.annotating, **kwargs)
    return notifier, tray, state


# ------------------------------------------------------------- notification
def test_notifies_once_per_version(qapp):
    notifier, tray, _ = make_notifier()
    notifier.found("1.1.0")
    notifier.found("1.1.0")
    assert tray.messages == [(TITLE, TEXT)]
    assert Settings()["notified_version"] == "1.1.0"
    notifier.found("1.2.0")
    assert len(tray.messages) == 2


def test_older_version_is_not_announced_again(qapp):
    notifier, tray, _ = make_notifier()
    notifier.found("1.2.0")
    notifier.found("1.1.0")     # 1.2.0 was withdrawn
    assert len(tray.messages) == 1


def test_held_while_annotating(qapp):
    notifier, tray, state = make_notifier(annotating=True)
    notifier.found("1.1.0")
    assert tray.messages == []
    assert Settings()["notified_version"] == ""
    state.annotating = False
    notifier.presentation_ended()
    notifier.presentation_ended()
    assert tray.messages == [(TITLE, TEXT)]
    assert Settings()["notified_version"] == "1.1.0"


def test_held_message_dropped_when_no_longer_pending(qapp):
    notifier, tray, state = make_notifier(annotating=True, is_pending=lambda version: False)
    notifier.found("1.1.0")
    state.annotating = False
    notifier.presentation_ended()
    assert tray.messages == []
    assert Settings()["notified_version"] == ""


def test_without_a_tray_nothing_is_shown_nor_recorded(qapp):
    notifier, tray, _ = make_notifier()
    tray.available = False
    notifier.found("1.1.0")
    assert tray.messages == []
    assert not notifier.shown_last
    assert Settings()["notified_version"] == ""
    tray.available = True
    notifier.found("1.1.0")     # a later check
    assert tray.messages == [(TITLE, TEXT)]


def test_held_again_if_still_presenting(qapp):
    notifier, tray, state = make_notifier(annotating=True)
    notifier.found("1.1.0")
    notifier.presentation_ended()       # one mode closed, another still on
    assert tray.messages == []
    state.annotating = False
    notifier.presentation_ended()
    assert tray.messages == [(TITLE, TEXT)]


def test_unwritable_settings_do_not_raise(qapp, monkeypatch):
    def fail(self):
        raise OSError("read-only")

    notifier, tray, _ = make_notifier()
    monkeypatch.setattr(Settings, "save", fail)
    notifier.found("1.1.0")
    notifier.found("1.1.0")
    assert len(tray.messages) == 1


@pytest.mark.parametrize("release_version, state, pending", [
    ("1.1.0", State.AVAILABLE, True),
    ("1.1.0", State.INSTALL_FAILED, True),
    ("1.1.0", State.READY, False),
    ("1.2.0", State.AVAILABLE, False),
    (None, State.CURRENT, False),
])
def test_update_pending(release_version, state, pending):
    release = release_version and SimpleNamespace(version=release_version)
    fake = SimpleNamespace(updater=SimpleNamespace(release=release, state=state))
    assert Controller._update_pending(fake, "1.1.0") is pending


@pytest.mark.parametrize("shown_last, opened", [(True, [True]), (False, [])])
def test_only_the_update_message_opens_about(shown_last, opened):
    calls = []
    fake = SimpleNamespace(notifier=SimpleNamespace(shown_last=shown_last),
                           show_about=lambda: calls.append(True))
    Controller._message_clicked(fake)
    assert calls == opened


def test_shortcut_warning_takes_over_the_click(qapp):
    notifier, tray, _ = make_notifier()
    notifier.found("1.1.0")
    assert notifier.shown_last
    Controller._grab_failed(SimpleNamespace(tray=tray, notifier=notifier), "annotate", "Ctrl+A")
    assert not notifier.shown_last


def test_show_about_selects_the_tab():
    calls = []
    fake = SimpleNamespace(show_settings=lambda: calls.append("settings"))
    fake.settings_dialog = SimpleNamespace(show_about=lambda: calls.append("about"))
    Controller.show_about(fake)
    assert calls == ["settings", "about"]


# ------------------------------------------------------------------ restart
def restart_fake(monkeypatch, started):
    calls = []

    def start_detached(program, arguments):
        calls.append(("start", [program, *arguments]))
        return started, 1 if started else -1    # PyQt6 returns (ok, pid)

    monkeypatch.setattr(app_module.QProcess, "startDetached", start_detached)
    monkeypatch.setattr(app_module.runtime, "restart_command", lambda: ["screenmark", "--new"])
    fake = SimpleNamespace(
        server=SimpleNamespace(close=lambda: calls.append("close"),
                               listen=lambda name: calls.append(("listen", name))),
        hotkeys=SimpleNamespace(release=lambda: calls.append("release") or True),
        toast=SimpleNamespace(show_message=lambda text, *a, **k: calls.append(("toast", text, k))),
        _rebind=lambda: calls.append("rebind"),
        quit=lambda: calls.append("quit"),
    )
    return fake, calls


START = ("start", ["screenmark", "--new"])


def test_restart_order(qapp, monkeypatch):
    fake, calls = restart_fake(monkeypatch, started=True)
    fake.hotkeys, display = start_hotkeys(monkeypatch, calls)
    try:
        fake.hotkeys.set_bindings({"annotate": "Ctrl+Alt+A"})
        wait_until_bound(display)
        calls.clear()
        Controller.restart(fake)
        # The server is closed, then every shortcut is released and synced, then comes the start.
        assert calls == ["close", *["ungrab"] * 4, "sync", "sync", START, "quit"]
    finally:
        stop_hotkeys(fake.hotkeys, display)


def test_restart_goes_ahead_without_a_release(qapp, monkeypatch):
    fake, calls = restart_fake(monkeypatch, started=True)
    fake.hotkeys = SimpleNamespace(release=lambda: False)
    Controller.restart(fake)
    assert calls == ["close", START, "quit"]


def test_restart_that_cannot_start(qapp, monkeypatch):
    fake, calls = restart_fake(monkeypatch, started=False)
    Controller.restart(fake)
    assert calls == ["close", "release", START, ("listen", SERVER_NAME), "rebind",
                     ("toast", RESTART_FAILED, {"force": True})]


def test_restart_without_a_server(qapp, monkeypatch):
    fake, calls = restart_fake(monkeypatch, started=False)
    fake.server = None
    Controller.restart(fake)
    assert "quit" not in calls and "rebind" in calls


# ------------------------------------------------------------------- wiring
class Stub(QObject):
    """Stands in for the parts that need an X server, and for the updater (no network)."""
    closed = pyqtSignal()
    message = pyqtSignal(str)
    global_shortcut = pyqtSignal(str)
    activated = pyqtSignal(str)
    grab_failed = pyqtSignal(str, str)
    changed = pyqtSignal()
    update_found = pyqtSignal(str)

    highlight = spotlight = zoom = active = started = visible = cancelled = False
    state = State.AVAILABLE
    release = SimpleNamespace(version="1.1.0")

    def __init__(self, *args):
        super().__init__()

    def isVisible(self):
        return self.visible

    def set_global_shortcuts(self, shortcuts):
        pass

    def set_bindings(self, bindings):
        pass

    def set_modes(self, highlight=None, spotlight=None, zoom=None):
        for name, on in (("highlight", highlight), ("spotlight", spotlight), ("zoom", zoom)):
            if on is not None:
                setattr(self, name, on)

    def show_message(self, *args, **kwargs):
        pass

    def cancel(self):
        self.cancelled = True

    def clear(self):
        pass

    def settings_changed(self):
        pass

    def start(self):
        self.started = True


@pytest.fixture
def wired(qapp, monkeypatch):
    """A controller around stubs; the tray messages it shows and the times About was opened."""
    for name in ("XState", "DesktopMagnifier", "Toast", "CursorOverlay", "AnnotateOverlay",
                 "HotkeyManager", "Updater"):
        monkeypatch.setattr(app_module, name, Stub)
    shown, opened = [], []
    monkeypatch.setattr(QSystemTrayIcon, "showMessage", lambda self, *a: shown.append(a[0]))
    monkeypatch.setattr(Controller, "show_about", lambda self: opened.append(True))
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", staticmethod(lambda: True))
    controller = Controller(qapp)
    yield controller, shown, opened
    controller.tray.hide()
    controller.tray.deleteLater()


def test_controller_wiring(wired):
    controller, shown, opened = wired
    assert controller.updater.started
    assert controller.server is None
    controller.updater.update_found.emit("1.1.0")
    assert shown == [TITLE]
    controller.tray.messageClicked.emit()
    assert opened == [True]
    next(a for a in controller.menu.actions() if a.text() == "About Screenmark").trigger()
    assert opened == [True, True]
    controller.annotate.visible = True
    controller.updater.release = SimpleNamespace(version="1.2.0")
    controller.updater.update_found.emit("1.2.0")
    assert len(shown) == 1
    controller.annotate.visible = False
    controller.annotate.closed.emit()
    assert shown[1] == "Screenmark 1.2.0 is available"


@pytest.mark.parametrize("toggle", ["toggle_spotlight", "toggle_zoom"])
@pytest.mark.parametrize("full_screen", [False, True])
def test_held_while_a_cursor_mode_is_on(wired, toggle, full_screen):
    controller, shown, _ = wired
    controller.s.set("zoom_full_screen", full_screen)
    getattr(controller, toggle)(True)
    controller.updater.update_found.emit("1.1.0")
    assert shown == []
    getattr(controller, toggle)(False)
    assert shown == [TITLE]


def test_highlight_does_not_hold(wired):
    controller, shown, _ = wired
    controller.toggle_highlight(True)
    controller.updater.update_found.emit("1.1.0")
    assert shown == [TITLE]


def test_shown_once_every_mode_is_off(wired):
    controller, shown, _ = wired
    controller.annotate.visible = True
    controller.toggle_spotlight(True)
    controller.updater.update_found.emit("1.1.0")
    controller.annotate.visible = False
    controller.annotate.closed.emit()
    assert shown == []
    controller.annotate.visible = True
    controller.toggle_spotlight(False)
    assert shown == []
    controller.annotate.visible = False
    controller.annotate.closed.emit()
    assert shown == [TITLE]


def test_switching_from_spotlight_to_zoom_keeps_holding(wired):
    controller, shown, _ = wired
    controller.toggle_spotlight(True)
    controller.updater.update_found.emit("1.1.0")
    controller.toggle_zoom(True)
    assert shown == []


def test_session_end_cancels_the_download(wired, qapp):
    controller, _, _ = wired
    QTimer.singleShot(0, qapp.quit)     # as the session manager does, without Controller.quit
    qapp.exec()
    assert controller.updater.cancelled


@pytest.mark.parametrize("state, cancelled, after", [
    (State.DOWNLOADING, 1, State.AVAILABLE), (State.READY, 0, State.READY),
])
def test_quit_cancels_a_running_download(qapp, state, cancelled, after):
    calls = []
    installer = FakeInstaller()
    updater = Updater(Settings(), installer)
    updater.state = state
    nothing = lambda: None
    fake = SimpleNamespace(
        updater=updater, app=SimpleNamespace(quit=nothing), tray=SimpleNamespace(hide=nothing),
        hotkeys=SimpleNamespace(stop=nothing), cursor=SimpleNamespace(shutdown=nothing),
        annotate=SimpleNamespace(releaseKeyboard=nothing))
    Controller.quit(fake)
    assert (installer.cancelled, updater.state) == (cancelled, after)


@pytest.mark.parametrize("key", ["last_update_check", "notified_version", "check_updates"])
def test_update_settings_refresh_nothing(key):
    Controller._settings_changed(SimpleNamespace(), key)    # it has no overlay to refresh

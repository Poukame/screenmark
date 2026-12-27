import os
import shutil
import subprocess
import sys
import threading
from types import SimpleNamespace

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QPalette
from PyQt6.QtWidgets import QCheckBox, QMessageBox

from portals import BackgroundPortal, spin, wait
from screenmark import app, runtime, xutil
from screenmark.installers import AppImageInstaller, FlatpakInstaller
from screenmark.settings import Settings
from screenmark.settings_dialog import SettingsDialog
from screenmark.updater import Updater

APP_ID = "io.github.poukame.Screenmark"
APPIMAGE = "/home/me/My Apps/Screenmark.AppImage"


@pytest.fixture(autouse=True)
def source(monkeypatch):
    monkeypatch.delenv("FLATPAK_ID", raising=False)
    monkeypatch.delenv("APPIMAGE", raising=False)


@pytest.fixture
def appimage(monkeypatch):
    monkeypatch.setenv("APPIMAGE", APPIMAGE)


@pytest.fixture
def flatpak(monkeypatch):
    monkeypatch.setenv("FLATPAK_ID", APP_ID)
    monkeypatch.setenv("XDG_RUNTIME_DIR", "/run/user/7")


def test_from_source():
    assert runtime.kind() == "source"
    assert runtime.desktop_id() == "screenmark"
    assert runtime.server_name() == f"screenmark-{os.getuid()}"
    assert runtime.restart_command() == [sys.executable, "-m", "screenmark"]
    assert runtime.make_installer() is None


def test_appimage(appimage, qapp):
    assert runtime.kind() == "appimage"
    assert runtime.desktop_id() == "screenmark"
    assert runtime.server_name() == f"screenmark-{os.getuid()}"
    assert runtime.restart_command() == [APPIMAGE]
    assert isinstance(runtime.make_installer(), AppImageInstaller)


def test_flatpak(flatpak, qapp):
    assert runtime.kind() == "flatpak"
    assert runtime.desktop_id() == APP_ID
    assert runtime.server_name() == f"/run/user/7/app/{APP_ID}/screenmark.sock"
    assert runtime.restart_command() == ["flatpak-spawn", "--latest-version", "screenmark"]
    assert isinstance(runtime.make_installer(), FlatpakInstaller)


def test_flatpak_wins_over_appimage(appimage, flatpak):
    assert runtime.kind() == "flatpak"


# ---- the Background portal

@pytest.fixture
def background(portal_bus):
    portal = BackgroundPortal(portal_bus)
    yield portal
    portal.close()


def ask(background, on=True):
    """Request autostart; the call the portal received and the answers given to `done`."""
    answers = []
    runtime.request_autostart(on, answers.append)
    wait(lambda: background.calls)
    return background.calls[-1], answers


@pytest.mark.parametrize("on", [True, False])
def test_request_autostart(background, on):
    call, answers = ask(background, on)
    options = dict(call[1])
    assert options.pop("handle_token")
    assert options == {"autostart": on, "commandline": ["screenmark"],
                       "reason": "Start Screenmark when you log in"}
    assert options["autostart"] is on
    # The answer comes before the call returns: the race the predicted path is there for.
    background.respond(call, 0, {"background": True, "autostart": on})
    background.reply(call[2], background.request_path(call))
    wait(lambda: answers)
    spin(50)
    assert answers == [on]


@pytest.mark.skipif(not shutil.which("dbus-monitor"), reason="dbus-monitor is not installed")
def test_types_on_the_wire(background):
    # The portal ignores options of another type, and Python cannot tell "as" from "av".
    monitor = subprocess.Popen(
        ["dbus-monitor", "--address", os.environ["DBUS_SESSION_BUS_ADDRESS"],
         "member='RequestBackground'"], stdout=subprocess.PIPE, text=True)
    deadline = threading.Timer(5, monitor.kill)     # which ends its output, and the reading
    deadline.start()

    def read_until(text):
        lines = []
        for line in monitor.stdout:
            lines.append(line)
            if text in line:
                return "".join(lines)
        pytest.fail(f"dbus-monitor stopped, or 5 seconds passed, without showing {text!r}")

    try:
        read_until("NameLost")      # from there on it is monitoring
        ask(background)
        output = read_until("Start Screenmark")
    finally:
        deadline.cancel()
        monitor.kill()
        monitor.wait()
        monitor.stdout.close()
    text = " ".join(output.split())
    assert 'string "autostart" variant boolean true' in text
    assert 'string "commandline" variant array [ string "screenmark" ]' in text


@pytest.mark.parametrize("on", [True, False])
@pytest.mark.parametrize("values", [
    (1, {}), (1, {"autostart": False}), (2, {"autostart": True}), (0, {}), (0,), (),
    (0, "text"), ("0", {"autostart": True}), (0, {"autostart": "yes"}),
])
def test_failed_request_changes_nothing(background, values, on):
    call, answers = ask(background, on)
    background.respond(call, *values)
    wait(lambda: answers)
    assert answers == [not on]


@pytest.mark.parametrize("on", [True, False])
def test_desktop_decides_otherwise(background, on):
    call, answers = ask(background, on)
    background.respond(call, 0, {"autostart": not on})
    wait(lambda: answers)
    assert answers == [not on]


@pytest.mark.parametrize("on", [True, False])
def test_portal_error(background, on):
    call, answers = ask(background, on)
    background.refuse(call[2], "org.freedesktop.DBus.Error.Failed", "Broken")
    background.respond(call, 0, {"autostart": on})
    wait(lambda: answers)
    spin(50)
    assert answers == [not on]


@pytest.mark.parametrize("on", [True, False])
def test_no_portal(portal_bus, on):
    answers = []
    runtime.request_autostart(on, answers.append)
    wait(lambda: answers)
    assert answers == [not on]


# ---- the "Start Screenmark when you log in" box

class Requests(list):
    """Replaces the portal: records (on, done) for each request."""

    def __call__(self, on, done):
        self.append((on, done))


@pytest.fixture
def requests(monkeypatch):
    requests = Requests()
    monkeypatch.setattr(runtime, "request_autostart", requests)
    return requests


@pytest.fixture
def controller(qapp, tmp_path, monkeypatch):
    """The settings side of the controller: the rest of it needs an X server."""
    monkeypatch.setattr(app, "AUTOSTART", str(tmp_path / "autostart" / "screenmark.desktop"))
    controller = app.Controller.__new__(app.Controller)
    controller.s = Settings()
    controller.s.restore_defaults()
    controller.settings_dialog = None
    controller.updater = Updater(controller.s)
    return controller


@pytest.fixture
def dialog(controller, monkeypatch):
    monkeypatch.setattr(QMessageBox, "question",
                        lambda *args: QMessageBox.StandardButton.Yes)
    controller.settings_dialog = SettingsDialog(controller.s, controller)
    return controller.settings_dialog


def test_autostart_granted(flatpak, requests, controller, dialog):
    dialog.login.setChecked(True)
    [(on, done)] = requests
    assert on is True
    assert not controller.autostart_enabled()        # not before the desktop agrees
    done(True)
    assert controller.autostart_enabled()
    assert dialog.login.isChecked()
    assert not os.path.exists(app.AUTOSTART)
    assert len(requests) == 1


def test_autostart_refused_unticks_the_box_without_a_new_request(flatpak, requests, controller,
                                                                 dialog):
    dialog.login.setChecked(True)
    requests[0][1](False)
    assert not dialog.login.isChecked()
    assert not controller.autostart_enabled()
    assert len(requests) == 1


def test_autostart_refused_at_once(flatpak, controller, dialog, monkeypatch):
    monkeypatch.setattr(runtime, "request_autostart", lambda on, done: done(False))
    dialog.login.setChecked(True)
    assert not dialog.login.isChecked()


def test_answer_after_the_dialog_was_closed(flatpak, requests, controller, dialog):
    dialog.login.setChecked(True)
    controller.settings_dialog = None
    requests[0][1](True)
    assert controller.autostart_enabled()


def test_answer_when_settings_cannot_be_saved(flatpak, requests, controller, dialog, monkeypatch):
    def full(*args):
        raise OSError(28, "No space left on device")
    dialog.login.setChecked(True)
    monkeypatch.setattr(controller.s, "save", full)
    requests[0][1](True)
    assert dialog.login.isChecked()


def test_restore_defaults_turns_autostart_off_in_the_flatpak(flatpak, requests, controller, dialog):
    controller.s.set("start_at_login", True)
    dialog.show_autostart(True)
    dialog._restore()
    assert [on for on, _ in requests] == [False]
    assert not controller.autostart_enabled()


def test_turning_off_failed_ticks_the_box_again(flatpak, requests, controller, dialog):
    controller.s.set("start_at_login", True)
    dialog.show_autostart(True)
    dialog.login.setChecked(False)
    requests[0][1](True)
    assert dialog.login.isChecked()
    assert controller.autostart_enabled()
    assert len(requests) == 1


@pytest.mark.parametrize("at_once", [True, False])
def test_restore_defaults_keeps_the_setting_when_turning_off_failed(
        flatpak, requests, controller, dialog, monkeypatch, at_once):
    if at_once:
        monkeypatch.setattr(runtime, "request_autostart", lambda on, done: done(True))
    controller.s.set("start_at_login", True)
    dialog.show_autostart(True)
    dialog._restore()
    if not at_once:
        requests[0][1](True)
    assert controller.autostart_enabled()
    assert Settings()["start_at_login"] is True      # saved too


def test_restore_defaults_asks_nothing_when_autostart_is_off(flatpak, requests, dialog):
    dialog._restore()
    assert requests == []


def test_autostart_outside_the_flatpak(appimage, requests, controller, dialog):
    dialog.login.setChecked(True)
    with open(app.AUTOSTART, encoding="utf-8") as file:
        assert f"\nExec='{APPIMAGE}'\n" in file.read()
    assert controller.autostart_enabled()
    assert controller.s["start_at_login"] is True
    dialog._restore()
    assert controller.autostart_enabled()            # as before: only the settings are reset
    dialog.login.setChecked(False)
    assert not os.path.exists(app.AUTOSTART)
    assert requests == []


def test_exec_line_from_source():
    assert app.Controller._exec_line() == f"{sys.executable} -m screenmark"


# ---- the desktop's magnifier

CINNAMON, GNOME = xutil.DesktopMagnifier.SCHEMAS


@pytest.fixture
def schemas(monkeypatch):
    """Every magnifier schema is installed, as in the sandbox."""
    names = "\n".join(CINNAMON + GNOME)
    monkeypatch.setattr(xutil.shutil, "which", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(xutil.subprocess, "run",
                        lambda *args, **kwargs: subprocess.CompletedProcess(args, 0, names, ""))


@pytest.mark.parametrize("desktop, expected", [
    ("X-Cinnamon", CINNAMON), ("ubuntu:GNOME", GNOME), ("KDE", (None, None)), (None, (None, None)),
])
def test_magnifier_in_the_flatpak(flatpak, schemas, monkeypatch, desktop, expected):
    if desktop is None:
        monkeypatch.delenv("XDG_CURRENT_DESKTOP", raising=False)
    else:
        monkeypatch.setenv("XDG_CURRENT_DESKTOP", desktop)
    magnifier = xutil.DesktopMagnifier()
    assert (magnifier.app_schema, magnifier.mag_schema) == expected
    assert magnifier.available is (expected != (None, None))


def test_magnifier_outside_the_flatpak(schemas, monkeypatch):
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "KDE")
    assert xutil.DesktopMagnifier().app_schema == CINNAMON[0]


@pytest.fixture
def restore_style(qapp):
    yield
    qapp.setStyle("fusion")


def outline(window, text):
    """Lightness of the outline of a check box in these colours."""
    palette = QPalette()
    for role, color in ((QPalette.ColorRole.Window, window), (QPalette.ColorRole.Base, window),
                        (QPalette.ColorRole.WindowText, text), (QPalette.ColorRole.Text, text)):
        palette.setColor(role, QColor(color))
    box = QCheckBox()
    box.setPalette(palette)
    image = box.grab().toImage()
    return image.pixelColor(0, image.height() // 2).lightness()


LIGHT = ("#fbfbfb", "#303030")
DARK = ("#2f2f2f", "#dadada")


def test_check_boxes_stay_visible_in_a_dark_theme(flatpak, qapp, restore_style):
    # Offscreen, the desktop prefers nothing, so Fusion darkens the outlines.
    light, dark = outline(*LIGHT), outline(*DARK)
    assert dark < 47
    runtime.fix_style(qapp)
    assert outline(*LIGHT) == light
    assert outline(*DARK) > 47 + 25


def test_check_boxes_stay_visible_in_a_light_theme_when_the_desktop_prefers_dark(
        flatpak, qapp, restore_style, monkeypatch):
    light, dark = outline(*LIGHT), outline(*DARK)
    hints = SimpleNamespace(colorScheme=lambda: Qt.ColorScheme.Dark)
    monkeypatch.setattr(runtime, "QGuiApplication", SimpleNamespace(styleHints=lambda: hints))
    runtime.fix_style(qapp)
    # Fusion itself still sees no preference: only the correction shows. It has to cancel the
    # extra lightening that a real dark preference brings.
    assert outline(*LIGHT) == pytest.approx(light * 1.1 / 2.4, abs=2)
    assert outline(*DARK) == dark


def test_the_style_is_only_changed_in_the_flatpak(appimage, qapp):
    style = qapp.style()
    runtime.fix_style(qapp)
    assert qapp.style() is style

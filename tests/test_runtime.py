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
    for name in ("FLATPAK_ID", "APPIMAGE", "APPDIR"):
        monkeypatch.delenv(name, raising=False)


def put_package(monkeypatch, path):
    """Run as if the screenmark package had been imported from `path`."""
    monkeypatch.setattr(runtime, "PACKAGE", str(path))


@pytest.fixture
def appimage(monkeypatch, tmp_path):
    """Packaged as an AppImage: its runtime's variables, and the package inside its folder."""
    appdir = tmp_path / "mount"
    monkeypatch.setenv("APPIMAGE", APPIMAGE)
    monkeypatch.setenv("APPDIR", str(appdir))
    put_package(monkeypatch, appdir / "opt/python3.12/lib/python3.12/site-packages/screenmark")
    return appdir


@pytest.fixture
def flatpak(monkeypatch):
    """Packaged as a Flatpak."""
    monkeypatch.setenv("FLATPAK_ID", APP_ID)
    monkeypatch.setenv("XDG_RUNTIME_DIR", "/run/user/7")
    put_package(monkeypatch, "/app/lib/python3.13/site-packages/screenmark")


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


def assert_source():
    assert runtime.kind() == "source"
    assert runtime.desktop_id() == "screenmark"
    assert runtime.server_name() == f"screenmark-{os.getuid()}"
    assert runtime.restart_command() == [sys.executable, "-m", "screenmark"]
    assert runtime.make_installer() is None
    assert app.Controller._exec_line() == f"{sys.executable} -m screenmark"


@pytest.mark.parametrize("appdir", [None, "", "/tmp/.mount_Editor"])
def test_variables_of_the_appimage_that_started_the_terminal(monkeypatch, qapp, appdir):
    monkeypatch.setenv("APPIMAGE", "/home/me/Editor.AppImage")
    if appdir is not None:
        monkeypatch.setenv("APPDIR", appdir)
    assert_source()


def test_variables_of_the_flatpak_that_started_the_terminal(monkeypatch, qapp):
    monkeypatch.setenv("FLATPAK_ID", "com.example.Editor")
    assert_source()


def test_folders_are_compared_by_whole_names(monkeypatch, qapp, tmp_path):
    monkeypatch.setenv("APPIMAGE", APPIMAGE)
    monkeypatch.setenv("APPDIR", str(tmp_path / "mount"))
    put_package(monkeypatch, tmp_path / "mount-2" / "screenmark")
    assert_source()
    monkeypatch.setenv("FLATPAK_ID", APP_ID)
    put_package(monkeypatch, "/application/screenmark")
    assert_source()


def test_appimage_folder_reached_through_a_link(monkeypatch, tmp_path):
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "real")
    monkeypatch.setenv("APPIMAGE", APPIMAGE)
    monkeypatch.setenv("APPDIR", str(tmp_path / "link"))
    put_package(monkeypatch, tmp_path / "real" / "screenmark")
    assert runtime.kind() == "appimage"


def test_appimage_started_from_a_flatpak_terminal(appimage, monkeypatch):
    monkeypatch.setenv("FLATPAK_ID", "com.example.Editor")
    assert runtime.kind() == "appimage"
    assert runtime.desktop_id() == "screenmark"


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


# ---- the autostart entry of an older AppImage

ENTRY = ("[Desktop Entry]\nType=Application\nName=Screenmark\n"
         "Exec=/home/me/Screenmark-x86_64_v1.0.3.AppImage\nIcon=screenmark\n"
         "X-GNOME-Autostart-enabled=false\nX-GNOME-Autostart-Delay=5\n")
RIGHT = ENTRY.replace("Exec=/home/me/Screenmark-x86_64_v1.0.3.AppImage", f"Exec='{APPIMAGE}'")


@pytest.fixture
def entry(tmp_path, monkeypatch):
    path = tmp_path / "autostart" / "screenmark.desktop"
    monkeypatch.setattr(app, "AUTOSTART", str(path))
    return path


def write(path, data):
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(data.encode() if isinstance(data, str) else data)


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_old_autostart_entry_is_pointed_at_this_appimage(appimage, entry, newline):
    write(entry, ENTRY.replace("\n", newline))
    entry.chmod(0o600)
    app.update_autostart()
    assert entry.read_bytes() == RIGHT.replace("\n", newline).encode()
    assert entry.stat().st_mode & 0o777 == 0o600
    assert os.listdir(entry.parent) == [entry.name]


def test_linked_autostart_entry_stays_a_link(appimage, entry, tmp_path):
    write(tmp_path / "dotfiles.desktop", ENTRY)
    entry.parent.mkdir()
    entry.symlink_to(tmp_path / "dotfiles.desktop")
    app.update_autostart()
    assert entry.is_symlink()
    assert (tmp_path / "dotfiles.desktop").read_text() == RIGHT


def test_absent_autostart_entry_is_not_created(appimage, entry):
    app.update_autostart()
    assert not entry.parent.exists()


@pytest.mark.parametrize("content", [
    RIGHT.encode(), b"[Desktop Entry]\nName=Screenmark\n", b"\xff\xfe\nExec=old\n",
])
def test_autostart_entry_left_alone(appimage, entry, content):
    write(entry, content)
    before = entry.stat()
    app.update_autostart()
    assert entry.read_bytes() == content
    assert (entry.stat().st_ino, entry.stat().st_mtime_ns) == (before.st_ino, before.st_mtime_ns)


def test_autostart_entry_that_cannot_be_written(appimage, entry, monkeypatch):
    def full(*args):
        raise OSError(28, "No space left on device")
    write(entry, ENTRY)
    monkeypatch.setattr(app.os, "replace", full)
    app.update_autostart()
    assert entry.read_text() == ENTRY
    assert os.listdir(entry.parent) == [entry.name]


def test_autostart_entry_that_cannot_be_read(appimage, entry):
    entry.mkdir(parents=True)
    app.update_autostart()


@pytest.mark.parametrize("packaging", ["source", "flatpak"])
def test_other_packagings_never_touch_the_entry(request, entry, packaging):
    if packaging == "flatpak":
        request.getfixturevalue("flatpak")
    write(entry, ENTRY)
    app.update_autostart()
    assert entry.read_text() == ENTRY


@pytest.fixture
def start(qapp, monkeypatch):
    """Run main() with everything around it replaced; `running` is whether a copy already runs."""
    def start(argv, running=False):
        nothing = lambda *args, **kwargs: None
        fake = SimpleNamespace(exec=lambda: 0, setApplicationName=nothing, setWindowIcon=nothing,
                               setDesktopFileName=nothing, setQuitOnLastWindowClosed=nothing)
        socket = SimpleNamespace(connectToServer=nothing, waitForConnected=lambda ms: running,
                                 write=nothing, waitForBytesWritten=nothing,
                                 disconnectFromServer=nothing)
        server = SimpleNamespace(listen=nothing, newConnection=SimpleNamespace(connect=nothing))
        make_server = lambda: server
        make_server.removeServer = nothing
        monkeypatch.setattr(app, "QApplication", lambda argv: fake)
        monkeypatch.setattr(app, "QLocalSocket", lambda: socket)
        monkeypatch.setattr(app, "QLocalServer", make_server)
        controller = lambda qapp: SimpleNamespace(quit=nothing, run_command=nothing)
        controller._exec_line = app.Controller._exec_line
        monkeypatch.setattr(app, "Controller", controller)
        monkeypatch.setattr(app, "QSystemTrayIcon",
                            SimpleNamespace(isSystemTrayAvailable=lambda: True))
        monkeypatch.setattr(app, "app_icon", nothing)
        monkeypatch.setattr(app.signal, "signal", nothing)
        monkeypatch.setattr(app.runtime, "fix_style", nothing)
        return app.main(["screenmark", *argv])
    return start


@pytest.mark.parametrize("argv, running, rewritten", [
    ([], False, True), (["annotate"], False, True), ([], True, False),
    (["annotate"], True, False), (["--version"], False, False), (["--help"], False, False),
])
def test_only_a_real_start_updates_the_entry(appimage, entry, start, argv, running, rewritten):
    write(entry, ENTRY)
    assert start(argv, running) == 0
    assert entry.read_text() == (RIGHT if rewritten else ENTRY)


# ---- a magnifier that does not answer

def test_magnifier_survives_a_gsettings_timeout(schemas, monkeypatch):
    magnifier = xutil.DesktopMagnifier()

    def hang(args, **kwargs):
        raise subprocess.TimeoutExpired(args, 3)
    monkeypatch.setattr(xutil.subprocess, "run", hang)
    magnifier.enable(2)
    magnifier.set_factor(3)
    magnifier.disable()

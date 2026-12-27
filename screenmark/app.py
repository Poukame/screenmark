"""Application controller: tray icon, global shortcuts, single instance."""
import os
import re
import shlex
import shutil
import signal
import sys
from typing import Callable

from PyQt6.QtCore import QProcess, QTimer
from PyQt6.QtGui import QAction
from PyQt6.QtNetwork import QLocalServer, QLocalSocket
from PyQt6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from . import __version__, runtime
from .annotate import AnnotateOverlay
from .cursor_overlay import CursorOverlay
from .icon import app_icon
from .release_notes import is_newer
from .settings import Settings
from .settings_dialog import SettingsDialog
from .toast import Toast
from .updater import State, Updater
from .xutil import DesktopMagnifier, HotkeyManager, XState

COMMANDS = ["annotate", "annotate-no-controls", "highlight", "spotlight", "zoom",
            "full-screen-zoom", "clear", "settings", "quit"]
SERVER_NAME = runtime.server_name()
AUTOSTART = os.path.join(os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config")),
                         "autostart", "screenmark.desktop")
TEMP_KEYS = {"size_down": "[", "size_up": "]", "zoom_out": "-", "zoom_in": "="}


class UpdateNotifier:
    """Announce each new version once in the tray, but never over a presentation."""

    def __init__(self, settings, tray, is_presenting: Callable[[], bool],
                 is_pending: Callable[[str], bool] = lambda version: True):
        self.shown_last = False      # whether the last tray message was about an update
        self._settings = settings
        self._tray = tray
        self._is_presenting = is_presenting
        self._is_pending = is_pending    # whether a held message is still worth showing
        self._held = None

    def found(self, version):
        notified = self._settings["notified_version"]
        if version == notified or is_newer(notified, version):
            return
        if self._is_presenting():
            self._held = version
        else:
            self._show(version)

    def presentation_ended(self):
        """Show the held message, unless something of the presentation is still on."""
        if not self._held or self._is_presenting():
            return
        version, self._held = self._held, None
        if self._is_pending(version):
            self._show(version)

    def _show(self, version):
        self._held = None
        if not self._tray.isSystemTrayAvailable():
            return      # not recorded: a later check finds the version again
        self._tray.showMessage(f"Screenmark {version} is available", "Open Settings → About to update.")
        self.shown_last = True
        try:
            self._settings.set("notified_version", version)
        except OSError:
            pass   # an exception in a slot aborts the app; the version is still remembered until it quits


def update_autostart():
    """Point an autostart entry at this AppImage.

    Up to 1.0.3 the entry holds the file name of the version that wrote it.
    """
    if runtime.kind() != "appimage":
        return
    path = os.path.realpath(AUTOSTART)      # a link stays a link
    part = path + ".tmp"
    try:
        with open(path, encoding="utf-8", newline="") as fh:
            entry = fh.read()
        command = Controller._exec_line()
        new = re.sub(r"(?m)^Exec=[^\r\n]*", lambda match: "Exec=" + command, entry, count=1)
        if new == entry:
            return
        with open(part, "w", encoding="utf-8", newline="") as fh:
            fh.write(new)
        shutil.copymode(path, part)
        os.replace(part, path)
    except (OSError, UnicodeError):     # not worth stopping the start for
        try:
            os.remove(part)
        except OSError:
            pass


class Controller:
    def __init__(self, app):
        self.app = app
        self.s = Settings()
        self.x = XState()
        self.magnifier = DesktopMagnifier()
        self.toast = Toast(self.s)
        self.cursor = CursorOverlay(self.s, self.x, self.magnifier)
        self.annotate = AnnotateOverlay(self.s, self.x)
        self.annotate.closed.connect(self._update_menu)
        self.annotate.message.connect(lambda m: self.toast.show_message(m))
        self.annotate.global_shortcut.connect(self.on_hotkey)
        self.settings_dialog = None
        self.server: QLocalServer | None = None     # set by main()
        self.updater = Updater(self.s, runtime.make_installer())

        self.hotkeys = HotkeyManager()
        self.hotkeys.activated.connect(self.on_hotkey)
        self.hotkeys.grab_failed.connect(self._grab_failed)
        self.s.changed.connect(self._settings_changed)

        self._build_tray()
        self.notifier = UpdateNotifier(self.s, self.tray, self._presenting, self._update_pending)
        self.updater.update_found.connect(self.notifier.found)
        self.annotate.closed.connect(self.notifier.presentation_ended)
        app.aboutToQuit.connect(self.updater.cancel)    # the session manager skips quit()
        self.tray.messageClicked.connect(self._message_clicked)
        self._rebind()
        self.annotate.set_global_shortcuts(self.s["shortcuts"])
        if self.s["highlight_at_login"]:
            self.toggle_highlight(True)
        self.updater.start()

    # ---------------------------------------------------------------- tray
    def _build_tray(self):
        self.tray = QSystemTrayIcon(app_icon(), self.app)
        self.tray.setToolTip("Screenmark")
        menu = QMenu()
        self.act_annotate = QAction("Annotate Screen", menu)
        self.act_annotate.triggered.connect(lambda: self.toggle_annotate(True))
        self.act_annotate_nc = QAction("Annotate Without Controls", menu)
        self.act_annotate_nc.triggered.connect(lambda: self.toggle_annotate(False))
        self.act_highlight = QAction("Highlight Cursor", menu, checkable=True)
        self.act_highlight.triggered.connect(lambda v: self.toggle_highlight(v))
        self.act_spotlight = QAction("Spotlight Cursor", menu, checkable=True)
        self.act_spotlight.triggered.connect(lambda v: self.toggle_spotlight(v))
        self.act_zoom = QAction("Zoom Cursor", menu, checkable=True)
        self.act_zoom.triggered.connect(lambda v: self.toggle_zoom(v))
        self.act_fullzoom = QAction("Full Screen Zoom", menu, checkable=True)
        self.act_fullzoom.triggered.connect(lambda v: self.s.set("zoom_full_screen", v))
        act_clear = QAction("Clear Annotations", menu)
        act_clear.triggered.connect(self.annotate.clear)
        act_settings = QAction("Settings…", menu)
        act_settings.triggered.connect(self.show_settings)
        act_about = QAction("About Screenmark", menu)
        act_about.triggered.connect(self.show_about)
        act_quit = QAction("Quit", menu)
        act_quit.triggered.connect(self.quit)
        for a in (self.act_annotate, self.act_annotate_nc):
            menu.addAction(a)
        menu.addSeparator()
        for a in (self.act_highlight, self.act_spotlight, self.act_zoom, self.act_fullzoom):
            menu.addAction(a)
        menu.addSeparator()
        for a in (act_clear, act_settings, act_about):
            menu.addAction(a)
        menu.addSeparator()
        menu.addAction(act_quit)
        self.menu = menu
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._tray_activated)
        self.tray.show()
        self._update_menu()

    def _tray_activated(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.toggle_annotate(self.s["annotate_show_controls"])

    def _update_pending(self, version):
        """Whether `version` is still offered and not installed yet."""
        release = self.updater.release
        return release is not None and release.version == version and self.updater.state != State.READY

    def _presenting(self):
        """Whether a message would show up over a presentation. Highlight alone does not count:
        some keep it on all day. Full screen zoom is part of the zoom mode."""
        return self.annotate.isVisible() or self.cursor.spotlight or self.cursor.zoom

    def _message_clicked(self):
        if self.notifier.shown_last:
            self.show_about()

    def _update_menu(self):
        sc = self.s["shortcuts"]

        def label(text, name):
            return f"{text}\t{sc[name]}" if sc.get(name) else text
        annotating = self.annotate.isVisible()
        self.act_annotate.setText(label("Stop Annotating" if annotating else "Annotate Screen", "annotate"))
        self.act_annotate_nc.setText(label("Annotate Without Controls", "annotate_no_controls"))
        self.act_annotate_nc.setEnabled(not annotating)
        self.act_highlight.setText(label("Highlight Cursor", "highlight"))
        self.act_spotlight.setText(label("Spotlight Cursor", "spotlight"))
        self.act_zoom.setText(label("Zoom Cursor", "zoom"))
        self.act_fullzoom.setText(label("Full Screen Zoom", "toggle_full_screen_zoom"))
        self.act_highlight.setChecked(self.cursor.highlight)
        self.act_spotlight.setChecked(self.cursor.spotlight)
        self.act_zoom.setChecked(self.cursor.zoom)
        self.act_fullzoom.setChecked(bool(self.s["zoom_full_screen"]))
        active = annotating or self.cursor.active
        self.tray.setIcon(app_icon(active))

    # ------------------------------------------------------------- actions
    def toggle_annotate(self, controls=True):
        if self.annotate.isVisible():
            self.annotate.request_close()
        else:
            self.annotate.open(controls and self.s["annotate_show_controls"])
        self._update_menu()

    def toggle_highlight(self, on=None):
        on = (not self.cursor.highlight) if on is None else on
        self.cursor.set_modes(highlight=on)
        self.toast.show_message("Cursor highlight on" if on else "Cursor highlight off")
        self._after_cursor_change()

    def toggle_spotlight(self, on=None):
        on = (not self.cursor.spotlight) if on is None else on
        self.cursor.set_modes(spotlight=on, zoom=False if on else None)
        self.toast.show_message("Spotlight on" if on else "Spotlight off")
        self._after_cursor_change()

    def toggle_zoom(self, on=None):
        on = (not self.cursor.zoom) if on is None else on
        self.cursor.set_modes(zoom=on, spotlight=False if on else None)
        self.toast.show_message(f"Zoom {self.s['zoom_level']:.1f}×" if on else "Zoom off")
        self._after_cursor_change()

    def _after_cursor_change(self):
        self._rebind()
        self._update_menu()
        self.notifier.presentation_ended()

    def _resize_active(self, delta):
        if self.cursor.zoom and not self.s["zoom_full_screen"]:
            key, lo, hi, step = "zoom_size", 100, 1000, 40
        elif self.cursor.spotlight:
            key, lo, hi, step = "spotlight_size", 60, 1000, 40
        elif self.cursor.highlight:
            key, lo, hi, step = "highlight_size", 20, 300, 10
        else:
            return
        self.s.set(key, max(lo, min(hi, self.s[key] + delta * step)))

    def _zoom_level(self, delta):
        if not self.cursor.zoom:
            return
        lvl = max(1.25, min(8.0, round(self.s["zoom_level"] + delta * 0.25, 2)))
        self.s.set("zoom_level", lvl)
        self.toast.show_message(f"Zoom {lvl:.2f}×", 800)

    def on_hotkey(self, name):
        if name == "annotate":
            self.toggle_annotate(True)
        elif name == "annotate_no_controls":
            self.toggle_annotate(False)
        elif name == "highlight":
            self.toggle_highlight()
        elif name == "spotlight":
            self.toggle_spotlight()
        elif name == "zoom":
            self.toggle_zoom()
        elif name == "clear_annotations":
            self.annotate.clear()
        elif name == "toggle_full_screen_zoom":
            self.s.set("zoom_full_screen", not self.s["zoom_full_screen"])
            if not self.cursor.zoom:
                self.toggle_zoom(True)
        elif name == "size_up":
            self._resize_active(1)
        elif name == "size_down":
            self._resize_active(-1)
        elif name == "zoom_in":
            self._zoom_level(1)
        elif name == "zoom_out":
            self._zoom_level(-1)

    def run_command(self, cmd):
        mapping = {
            "annotate": lambda: self.toggle_annotate(True),
            "annotate-no-controls": lambda: self.toggle_annotate(False),
            "highlight": self.toggle_highlight,
            "spotlight": self.toggle_spotlight,
            "zoom": self.toggle_zoom,
            "full-screen-zoom": lambda: self.on_hotkey("toggle_full_screen_zoom"),
            "clear": self.annotate.clear,
            "settings": self.show_settings,
            "quit": self.quit,
        }
        fn = mapping.get(cmd)
        if fn:
            fn()

    # ------------------------------------------------------------- settings
    def _rebind(self):
        bindings = {k: v for k, v in self.s["shortcuts"].items() if v}
        if self.cursor.active:
            bindings.update(TEMP_KEYS)
        self.hotkeys.set_bindings(bindings)

    def _grab_failed(self, name, seq):
        if name in TEMP_KEYS:
            return
        self.notifier.shown_last = False
        self.tray.showMessage("Screenmark",
                              f"Could not register the shortcut {seq}: it is used by another program. "
                              "Choose another one in Settings → Shortcuts.",
                              QSystemTrayIcon.MessageIcon.Warning, 6000)

    def _settings_changed(self, key):
        if key in ("check_updates", "last_update_check", "notified_version"):
            return      # nothing on screen depends on them, and refreshing may run gsettings
        if key in ("shortcuts", "*"):
            self._rebind()
            self.annotate.set_global_shortcuts(self.s["shortcuts"])
        self.cursor.settings_changed()
        self.annotate.settings_changed()
        self._update_menu()

    def show_settings(self):
        if self.settings_dialog is None:
            self.settings_dialog = SettingsDialog(self.s, self)
            self.settings_dialog.setWindowIcon(app_icon())
            self.settings_dialog.finished.connect(self._settings_closed)
        self.settings_dialog.show()
        self.settings_dialog.raise_()
        self.settings_dialog.activateWindow()

    def _settings_closed(self):
        self.settings_dialog.deleteLater()
        self.settings_dialog = None

    def show_about(self):
        self.show_settings()
        self.settings_dialog.show_about()

    # -- autostart
    @staticmethod
    def _exec_line():
        return shlex.join(runtime.restart_command())

    def autostart_enabled(self):
        if runtime.kind() == "flatpak":     # the sandbox cannot see the desktop's autostart folder
            return bool(self.s["start_at_login"])
        return os.path.exists(AUTOSTART)

    def set_autostart(self, on):
        if runtime.kind() == "flatpak":
            runtime.request_autostart(on, self._autostart_answered)
            return
        if on:
            os.makedirs(os.path.dirname(AUTOSTART), exist_ok=True)
            with open(AUTOSTART, "w", encoding="utf-8") as fh:
                fh.write("[Desktop Entry]\nType=Application\nName=Screenmark\n"
                         f"Exec={self._exec_line()}\nIcon=screenmark\nX-GNOME-Autostart-enabled=true\n"
                         "Comment=Screen annotation and cursor highlighting\n")
        elif os.path.exists(AUTOSTART):
            os.remove(AUTOSTART)
        self.s.set("start_at_login", on)

    def _autostart_answered(self, on):
        """Save and show what the desktop decided, in the Flatpak."""
        try:
            self.s.set("start_at_login", on)
        except OSError:
            pass   # an exception in a slot aborts the app; the setting still holds until it quits
        if self.settings_dialog:
            self.settings_dialog.show_autostart(on)

    def restart(self):
        # First let go of the socket and the shortcuts, which the new copy will want.
        if self.server:
            self.server.close()
        self.hotkeys.release()    # not stop(): a stopped HotkeyManager cannot start again
        command = runtime.restart_command()
        started, _pid = QProcess.startDetached(command[0], command[1:])
        if started:
            self.quit()
            return
        if self.server:
            self.server.listen(SERVER_NAME)
        self._rebind()
        self.toast.show_message("Could not restart. Quit Screenmark and open it again.", 5000, force=True)

    def quit(self):
        self.updater.cancel()       # or the partial download would stay in the user's folder
        self.hotkeys.stop()
        self.cursor.shutdown()
        self.annotate.releaseKeyboard()
        self.tray.hide()
        self.app.quit()


def main(argv=None):
    argv = list(sys.argv if argv is None else argv)
    cmd = argv[1].lstrip("-") if len(argv) > 1 else ""
    if cmd in ("h", "help"):
        print("usage: screenmark [" + "|".join(COMMANDS) + "]")
        return 0
    if cmd in ("v", "version"):
        print(__version__)
        return 0
    if cmd and cmd not in COMMANDS:
        print(f"unknown command: {cmd}\nusage: screenmark [" + "|".join(COMMANDS) + "]", file=sys.stderr)
        return 2
    if os.environ.get("XDG_SESSION_TYPE") == "wayland" or not os.environ.get("DISPLAY"):
        print("Screenmark needs an X11 session (DISPLAY is not set or the session is Wayland).",
              file=sys.stderr)
    os.environ.setdefault("QT_QPA_PLATFORM", "xcb")

    app = QApplication(argv)
    app.setApplicationName("Screenmark")
    app.setDesktopFileName(runtime.desktop_id())
    app.setQuitOnLastWindowClosed(False)
    app.setWindowIcon(app_icon())
    runtime.fix_style(app)

    # single instance: forward the command to the running copy
    sock = QLocalSocket()
    sock.connectToServer(SERVER_NAME)
    if sock.waitForConnected(300):
        sock.write((cmd or "settings").encode())
        sock.waitForBytesWritten(500)
        sock.disconnectFromServer()
        return 0

    update_autostart()
    QLocalServer.removeServer(SERVER_NAME)
    server = QLocalServer()
    server.listen(SERVER_NAME)
    ctl = Controller(app)
    ctl.server = server

    def on_conn():
        conn = server.nextPendingConnection()
        if conn is None:
            return

        def read():
            ctl.run_command(bytes(conn.readAll()).decode(errors="ignore").strip())
        conn.readyRead.connect(read)
    server.newConnection.connect(on_conn)

    if not QSystemTrayIcon.isSystemTrayAvailable():
        ctl.toast.show_message("No system tray found: use the global shortcuts or `screenmark settings`.", 5000, force=True)
    if cmd:
        QTimer.singleShot(300, lambda: ctl.run_command(cmd))

    # Ctrl+C / SIGTERM: quit cleanly so the desktop magnifier is restored
    signal.signal(signal.SIGINT, lambda *_: ctl.quit())
    signal.signal(signal.SIGTERM, lambda *_: ctl.quit())
    keepalive = QTimer()
    keepalive.timeout.connect(lambda: None)
    keepalive.start(300)
    return app.exec()

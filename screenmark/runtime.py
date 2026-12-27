# Screenmark: screen annotation and cursor tools for X11.
# Copyright (C) 2026 Poukame
# SPDX-License-Identifier: GPL-3.0-or-later
"""How the app is packaged (Flatpak, AppImage or source), and what that changes."""
from __future__ import annotations

import os
import sys
import uuid
from typing import Callable

from PyQt6.QtCore import QCoreApplication, QMetaType, QObject, Qt, pyqtSlot
from PyQt6.QtDBus import QDBusArgument, QDBusConnection, QDBusMessage
from PyQt6.QtGui import QGuiApplication
from PyQt6.QtWidgets import QApplication, QProxyStyle, QStyle, QStyleOptionButton

from .installers import AppImageInstaller, FlatpakInstaller, call_portal, is_error

DESKTOP_PORTAL = "org.freedesktop.portal.Desktop"
DESKTOP_PATH = "/org/freedesktop/portal/desktop"
PACKAGE = os.path.dirname(__file__)


def _is_under(folder: str) -> bool:
    """Whether this package is installed somewhere inside `folder`."""
    folder = os.path.realpath(folder)
    return os.path.commonpath([os.path.realpath(PACKAGE), folder]) == folder


def kind() -> str:
    # Programs started by an AppImage or a Flatpak, a terminal for one, inherit its variables:
    # they only count if this copy of the app really comes from the package they describe.
    if os.environ.get("FLATPAK_ID") and _is_under("/app"):
        return "flatpak"
    appdir = os.environ.get("APPDIR")
    if os.environ.get("APPIMAGE") and appdir and _is_under(appdir):
        return "appimage"
    return "source"


def desktop_id() -> str:
    """Name of the app's .desktop file, without the extension."""
    return os.environ["FLATPAK_ID"] if kind() == "flatpak" else "screenmark"


def server_name() -> str:
    """Local socket of the running copy."""
    if kind() == "flatpak":
        # /tmp is private to each instance of a Flatpak; this folder is shared by all of them.
        folder = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
        return os.path.join(folder, "app", desktop_id(), "screenmark.sock")
    return f"screenmark-{os.getuid()}"


def restart_command() -> list[str]:
    """Command that starts the installed version, which may be newer than the running one."""
    if kind() == "flatpak":
        return ["flatpak-spawn", "--latest-version", "screenmark"]
    if kind() == "appimage":
        return [os.environ["APPIMAGE"]]
    return [sys.executable, "-m", "screenmark"]


def make_installer() -> QObject | None:
    """The installer for this packaging; None from source, which cannot update itself."""
    if kind() == "flatpak":
        return FlatpakInstaller()
    if kind() == "appimage":
        return AppImageInstaller(os.environ["APPIMAGE"])
    return None


class _CheckBoxStyle(QProxyStyle):
    """Fusion, with check box outlines that suit the palette.

    Fusion makes them light or dark according to the desktop's colour scheme preference. In the
    Flatpak it comes from the portal and may contradict the palette, which comes from the GTK
    theme: Mint can prefer dark with a light theme, and the outlines all but disappear.
    """

    def __init__(self):
        super().__init__("fusion")

    def drawPrimitive(self, element, option, painter, widget=None):
        if element == QStyle.PrimitiveElement.PE_IndicatorCheckBox:
            window = option.palette.window().color()
            dark = window.lightness() < option.palette.windowText().color().lightness()
            prefers_dark = QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark
            if dark != prefers_dark:
                # Fusion draws the outline from the window colour, 2.4 times lighter if dark is
                # preferred and 1.1 times if not. Change that colour by the ratio of the two.
                option = QStyleOptionButton(option)
                option.palette.setColor(option.palette.ColorRole.Window,
                                        window.lighter(218) if dark else window.darker(218))
        super().drawPrimitive(element, option, painter, widget)


def fix_style(app: QApplication):
    """Keep check boxes visible in the Flatpak, whatever the desktop's colour settings."""
    if kind() == "flatpak" and app.style().objectName() == "fusion":
        app.setStyle(_CheckBoxStyle())


class _BackgroundRequest(QObject):
    """One request to the Background portal; it deletes itself once answered."""

    def __init__(self, on: bool, done: Callable[[bool], None]):
        super().__init__(QCoreApplication.instance())
        self._on = on
        self._done = done
        bus = QDBusConnection.sessionBus()
        token = "screenmark_" + uuid.uuid4().hex
        sender = bus.baseService().removeprefix(":").replace(".", "_")
        # Listen first, on the path the token leads to: the answer may come before the reply.
        bus.connect("", f"{DESKTOP_PATH}/request/{sender}/{token}",
                    "org.freedesktop.portal.Request", "Response", self._on_response)
        command = QDBusArgument()       # a plain list would be sent as "av", which is ignored
        command.add(["screenmark"], QMetaType.Type.QStringList.value)
        options = {"handle_token": token, "autostart": on, "commandline": command,
                   "reason": "Start Screenmark when you log in"}
        call_portal(self, DESKTOP_PORTAL, DESKTOP_PATH, "org.freedesktop.portal.Background",
                    "RequestBackground", ["", options],
                    lambda reply: is_error(reply) and self._finish(not on))

    @pyqtSlot(QDBusMessage)
    def _on_response(self, message):
        arguments = message.arguments()
        code, results = arguments if len(arguments) == 2 else (None, None)
        enabled = results.get("autostart") if code == 0 and isinstance(results, dict) else None
        # Without a valid answer nothing has changed.
        self._finish(enabled if isinstance(enabled, bool) else not self._on)

    def _finish(self, enabled):
        done, self._done = self._done, None
        if done:
            self.deleteLater()
            done(enabled)


def request_autostart(on: bool, done: Callable[[bool], None]):
    """Ask the desktop to start the Flatpak at login, or to stop doing so.

    `done` receives whether it will be started. A request that fails changes nothing, so it is
    then the opposite of `on`.
    """
    _BackgroundRequest(on, done)

# Screenmark: screen annotation and cursor tools for X11.
# Copyright (C) 2026 Poukame
# SPDX-License-Identifier: GPL-3.0-or-later
"""Install a newer release, in the way that matches how the app is packaged.

See screenmark.updater for the signals and methods an installer offers.
"""
from __future__ import annotations

import errno
import hashlib
import os
import stat
import uuid

from PyQt6.QtCore import QObject, pyqtSignal, pyqtSlot
from PyQt6.QtDBus import (QDBusConnection, QDBusMessage, QDBusPendingCall, QDBusPendingCallWatcher,
                          QDBusPendingReply, QDBusServiceWatcher)
from PyQt6.QtNetwork import QNetworkAccessManager, QNetworkReply

from .updater import Release, new_request

TIMEOUT_MS = 30_000             # without receiving anything, however long the whole download is
BUFFER_SIZE = 1024 * 1024       # how much of the download Qt may hold before it is written

NO_APPIMAGE = "This release has no AppImage to install."
MOVED = "Screenmark was moved. Start it again, then update."
DOWNLOAD_FAILED = "The download failed. Check your connection and try again."
DAMAGED = "The download was damaged. Try again."
NOT_IN_REPOSITORY = "The update is not in the Flatpak repository yet. Try again later."
NEW_PERMISSIONS = ("This version needs new permissions. "
                   "Run: flatpak update io.github.poukame.Screenmark")
NOT_ALLOWED = ("Flatpak does not allow Screenmark to update itself. "
               "Run: flatpak update io.github.poukame.Screenmark")
INTERRUPTED = "The update was interrupted. Try again."
UPDATE_FAILED = "The update failed. Try again later."
NO_BUS = "Screenmark is not connected to the session bus."

FLATPAK_PORTAL = "org.freedesktop.portal.Flatpak"
FLATPAK_PATH = "/org/freedesktop/portal/Flatpak"
UPDATE_MONITOR = "org.freedesktop.portal.Flatpak.UpdateMonitor"
RUNNING, EMPTY, DONE, FAILED = range(4)     # "status" of the monitor's Progress signal
NOT_SUPPORTED = "org.freedesktop.DBus.Error.NotSupported"
ACCESS_DENIED = "org.freedesktop.DBus.Error.AccessDenied"    # refused once: Flatpak never asks again
UPDATED_MARKER = "/app/.updated"    # Flatpak creates it once a newer version is installed
NO_TIMEOUT = 0x7FFFFFFF         # what D-Bus takes as no limit, instead of 25 seconds


class _Download:
    """One run of the AppImage installer, from start() to its end or its cancellation."""

    def __init__(self, release: Release, path: str):
        self.release = release
        self.target = os.path.realpath(path)
        folder, name = os.path.split(self.target)
        self.folder = folder
        self.part = os.path.join(folder, f".{name}.part")
        self.file = None            # the part file, once this run has created it
        self.reply = None
        self.expected = ""          # SHA-256 published with the release
        self.digest = hashlib.sha256()
        self.size = 0
        self.percent = 0


class AppImageInstaller(QObject):
    """Replace the AppImage at `path` with the one of a release, once it is checked."""

    progress = pyqtSignal(int)
    finished = pyqtSignal()
    failed = pyqtSignal(str)

    def __init__(self, path: str):
        super().__init__()
        self._path = path
        self._network = QNetworkAccessManager(self)
        self._run: _Download | None = None   # callbacks of any other run are ignored

    def start(self, release: Release):
        self.cancel()
        if not (release.asset_url and release.asset_name and release.asset_size and release.sha_url):
            self.failed.emit(NO_APPIMAGE)
            return
        if not os.path.isfile(self._path):
            self.failed.emit(MOVED)
            return
        run = self._run = _Download(release, self._path)
        run.reply = self._network.get(new_request(release.sha_url, TIMEOUT_MS))
        run.reply.finished.connect(lambda: self._on_checksum(run))

    def cancel(self):
        run, self._run = self._run, None
        if run:
            self._discard(run)

    def _on_checksum(self, run):
        reply = run.reply
        reply.deleteLater()
        if run is not self._run:
            return
        if reply.error() != QNetworkReply.NetworkError.NoError:
            self._fail(DOWNLOAD_FAILED)
            return
        fields = bytes(reply.readAll()).split()          # "<hex>  <name>"
        run.expected = fields[0].decode("ascii", "replace").lower() if fields else ""
        if len(run.expected) != 2 * run.digest.digest_size:
            self._fail(DAMAGED)
            return
        try:
            # Removed rather than overwritten: a leftover may be read-only, or a link elsewhere.
            if os.path.lexists(run.part):
                os.unlink(run.part)
            run.file = open(run.part, "xb")
        except OSError as error:
            self._fail(self._describe(run, error))
            return
        run.reply = self._network.get(new_request(run.release.asset_url, TIMEOUT_MS))
        run.reply.setReadBufferSize(BUFFER_SIZE)
        run.reply.metaDataChanged.connect(lambda reply=run.reply: self._limit_buffer(reply))
        run.reply.readyRead.connect(lambda: self._on_data(run))
        run.reply.finished.connect(lambda: self._on_downloaded(run))

    @staticmethod
    def _limit_buffer(reply):
        # Qt forgets the limit when it follows a redirect, as GitHub downloads do, and ignores
        # a size it believes is already set: hence the change to 0 first.
        reply.setReadBufferSize(0)
        reply.setReadBufferSize(BUFFER_SIZE)

    def _on_data(self, run):
        if run is not self._run:
            return
        chunk = bytes(run.reply.readAll())
        try:
            run.file.write(chunk)
        except OSError as error:
            self._fail(self._describe(run, error))
            return
        run.digest.update(chunk)
        run.size += len(chunk)
        percent = min(100, run.size * 100 // run.release.asset_size)
        if percent != run.percent:
            run.percent = percent
            self.progress.emit(percent)

    def _on_downloaded(self, run):
        run.reply.deleteLater()
        if run is not self._run:
            return
        if run.reply.error() != QNetworkReply.NetworkError.NoError:
            self._fail(DOWNLOAD_FAILED)
            return
        self._on_data(run)          # whatever is still buffered
        if run is not self._run:    # it could not be written, or a progress slot cancelled
            return
        if run.size != run.release.asset_size or run.digest.hexdigest() != run.expected:
            self._fail(DAMAGED)
            return
        if not os.path.isfile(self._path):
            self._fail(MOVED)
            return
        try:
            run.file.flush()
            os.fsync(run.file.fileno())
            run.file.close()
            os.chmod(run.part, stat.S_IMODE(os.stat(run.target).st_mode))
            os.replace(run.part, run.target)
        except OSError as error:
            self._fail(self._describe(run, error))
            return
        self._run = None
        self.finished.emit()

    def _fail(self, reason):
        self.cancel()
        self.failed.emit(reason)

    @staticmethod
    def _describe(run, error):
        if isinstance(error, PermissionError) or error.errno == errno.EROFS:
            return f"Screenmark can't write to {run.folder}."
        return f"The update could not be saved: {error.strerror or error}."

    @staticmethod
    def _discard(run):
        """Stop a run that is no longer current and remove what it wrote."""
        if run.reply:
            run.reply.abort()       # emits finished at once, which the run check ignores
        if run.file:
            # Each on its own: on a full disk closing fails too, and the file must still go.
            for step in (run.file.close, lambda: os.unlink(run.part)):
                try:
                    step()
                except OSError:
                    pass


def call_portal(parent: QObject, service, path, interface, method, arguments, on_reply, timeout=-1):
    """Call a D-Bus method without blocking and give the reply, or the error, to `on_reply`.

    `on_reply` receives a QDBusMessage, never before this function returns, and not at all if
    `parent` is deleted first.
    """
    bus = QDBusConnection.sessionBus()
    if bus.isConnected():
        message = QDBusMessage.createMethodCall(service, path, interface, method)
        message.setArguments(arguments)
        call = bus.asyncCall(message, timeout)
    else:                       # Qt would never report the end of the call
        call = QDBusPendingCall.fromCompletedCall(
            QDBusMessage.createError("org.freedesktop.DBus.Error.Disconnected", NO_BUS))
    watcher = QDBusPendingCallWatcher(call, parent)

    def finished():
        watcher.deleteLater()
        on_reply(QDBusPendingReply(watcher).reply())
    watcher.finished.connect(finished)


def is_error(reply: QDBusMessage) -> bool:
    return reply.type() == QDBusMessage.MessageType.ErrorMessage


class _PortalUpdate(QObject):
    """One run of the Flatpak installer, which receives the signals of its own update monitor."""

    def __init__(self, installer):
        super().__init__(installer)
        self.installer = installer
        self.monitor = ""           # object path, once the portal has given it
        watcher = QDBusServiceWatcher(FLATPAK_PORTAL, QDBusConnection.sessionBus(),
                                      QDBusServiceWatcher.WatchModeFlag.WatchForOwnerChange, self)
        watcher.serviceOwnerChanged.connect(self.on_owner_changed)

    @pyqtSlot(QDBusMessage)
    def on_signal(self, message):
        self.installer._on_signal(self, message)

    def on_owner_changed(self, _service, old, _new):
        if old:                     # not when the portal is only starting
            self.installer._on_portal_gone(self)


class FlatpakInstaller(QObject):
    """Ask Flatpak, through its portal, to update the app from the repository it came from."""

    progress = pyqtSignal(int)
    finished = pyqtSignal()
    failed = pyqtSignal(str)

    def __init__(self, updated_marker=UPDATED_MARKER):
        super().__init__()
        self._updated_marker = updated_marker
        self._run: _PortalUpdate | None = None   # callbacks of any other run are ignored

    def start(self, release: Release):
        self.cancel()
        run = self._run = _PortalUpdate(self)
        # The portal's own tokens can repeat, and with them the path that tells runs apart.
        options = {"handle_token": "screenmark_" + uuid.uuid4().hex}
        call_portal(self, FLATPAK_PORTAL, FLATPAK_PATH, FLATPAK_PORTAL, "CreateUpdateMonitor",
                    [options], lambda reply: self._on_monitor(run, reply))

    def cancel(self):
        run, self._run = self._run, None
        if run:
            if run.monitor:
                self._close(run.monitor)
            run.deleteLater()       # which also ends its subscription

    def _on_monitor(self, run, reply):
        if is_error(reply):
            self._on_error(run, reply)
            return
        arguments = reply.arguments()
        path = arguments[0] if arguments else None
        valid = isinstance(path, str) and path.startswith("/")
        if run is not self._run:
            if valid:
                self._close(path)
            return
        if not valid or not QDBusConnection.sessionBus().connect(
                "", path, UPDATE_MONITOR, "Progress", run.on_signal):
            self._fail(UPDATE_FAILED)
            return
        run.monitor = path
        # The first update may ask the user for permission: wait as long as they need.
        call_portal(self, FLATPAK_PORTAL, path, UPDATE_MONITOR, "Update", ["", {}],
                    lambda reply: is_error(reply) and self._on_error(run, reply),
                    timeout=NO_TIMEOUT)

    def _on_error(self, run, reply):
        if run is self._run:
            self.on_progress({"status": FAILED, "error": reply.errorName(),
                              "error_message": reply.errorMessage()})

    def _on_signal(self, run, message):
        if run is self._run:
            arguments = message.arguments()
            self.on_progress(arguments[0] if arguments else None)

    def _on_portal_gone(self, run):
        if run is self._run:
            self._fail(INTERRUPTED)

    def on_progress(self, info: dict):
        """Handle the content of a Progress signal, which may be anything."""
        if not isinstance(info, dict):
            info = {}
        status, error, reason = (info.get(key) for key in ("status", "error", "error_message"))
        if status == RUNNING:
            self._on_running(info)
        elif status == DONE or (status == EMPTY and os.path.exists(self._updated_marker)):
            # Empty with the marker: something else, like the update manager, installed it first.
            self.cancel()           # nothing left to cancel: this only releases the monitor
            self.finished.emit()
        elif status == EMPTY:
            self._fail(NOT_IN_REPOSITORY)
        elif status == FAILED and error == NOT_SUPPORTED:
            self._fail(NEW_PERMISSIONS)
        elif status == FAILED and error == ACCESS_DENIED:
            self._fail(NOT_ALLOWED)
        else:
            self._fail(reason if reason and isinstance(reason, str) else UPDATE_FAILED)

    def _on_running(self, info):
        # Flatpak leaves these out while it has no operation to count.
        count, position, percent = (info.get(key, 0) for key in ("n_ops", "op", "progress"))
        if not all(isinstance(value, int) for value in (count, position, percent)):
            self._fail(UPDATE_FAILED)
        elif count > 0:
            total = (position * 100 + percent) // count
            self.progress.emit(max(0, min(100, total)))

    def _fail(self, reason):
        self.cancel()
        self.failed.emit(reason)

    def _close(self, monitor):
        call_portal(self, FLATPAK_PORTAL, monitor, UPDATE_MONITOR, "Close", [], lambda reply: None)

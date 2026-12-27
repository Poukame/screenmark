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

from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtNetwork import QNetworkAccessManager, QNetworkReply

from .updater import Release, new_request

TIMEOUT_MS = 30_000             # without receiving anything, however long the whole download is
BUFFER_SIZE = 1024 * 1024       # how much of the download Qt may hold before it is written

NO_APPIMAGE = "This release has no AppImage to install."
MOVED = "Screenmark was moved. Start it again, then update."
DOWNLOAD_FAILED = "The download failed. Check your connection and try again."
DAMAGED = "The download was damaged. Try again."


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

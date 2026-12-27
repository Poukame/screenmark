# Screenmark: screen annotation and cursor tools for X11.
# Copyright (C) 2026 Poukame
# SPDX-License-Identifier: GPL-3.0-or-later
"""Check GitHub for a newer release and hold the update state.

Installing is left to an installer that depends on how the app is packaged: a QObject with the
signals progress(int), finished() and failed(str), and the methods start(release) and cancel().
"""
from __future__ import annotations

import fnmatch
import json
import time
from dataclasses import dataclass

from PyQt6.QtCore import QObject, QTimer, QUrl, pyqtSignal
from PyQt6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest

from . import __version__
from .release_notes import is_newer, whats_new

API_URL = "https://api.github.com/repos/Poukame/screenmark/releases/latest"
APPIMAGE_PATTERN = "Screenmark-x86_64_v*.AppImage"
TIMEOUT_MS = 15_000
CHECK_INTERVAL = 24 * 3600      # seconds of wall-clock time between automatic checks
TIMER_MS = 3600 * 1000          # how often to see whether a check is due


@dataclass
class Release:
    version: str
    notes: str
    page_url: str
    asset_url: str
    asset_name: str
    asset_size: int
    sha_url: str


class State:
    IDLE = "idle"
    CHECKING = "checking"
    CURRENT = "current"
    AVAILABLE = "available"
    DOWNLOADING = "downloading"
    READY = "ready"
    CHECK_FAILED = "check_failed"
    INSTALL_FAILED = "install_failed"


def _field(info: dict, key: str, kind: type, default):
    """info[key], or `default` if there is none; raises if it is of another type."""
    value = info.get(key, default)
    if type(value) is not kind:
        raise TypeError(f"{key} is not of type {kind.__name__}")
    return value


def parse_release(data: bytes) -> Release:
    """The release described by the API's answer; raises if the answer is not one.

    Types are checked here: a wrong one would abort the app later, in a slot.
    """
    info = json.loads(data)
    tag = info["tag_name"]
    assets = {_field(asset, "name", str, ""): asset for asset in info.get("assets") or []}
    name = next((n for n in assets if fnmatch.fnmatchcase(n, APPIMAGE_PATTERN)), "")
    appimage, checksum = assets.get(name, {}), assets.get(name + ".sha256", {})
    return Release(
        version=tag.removeprefix("v"),
        notes=whats_new(info.get("body") or ""),     # null when the release has none
        page_url=_field(info, "html_url", str, ""),
        asset_url=_field(appimage, "browser_download_url", str, ""),
        asset_name=name,
        asset_size=_field(appimage, "size", int, 0),
        sha_url=_field(checksum, "browser_download_url", str, ""),
    )


def new_request(url: str, timeout: int) -> QNetworkRequest:
    """A request that says nothing about the user; `timeout` limits inactivity, in ms."""
    request = QNetworkRequest(QUrl(url))
    request.setRawHeader(b"User-Agent", b"Screenmark")
    request.setRawHeader(b"Accept-Language", b"en")   # Qt would send the user's languages
    request.setTransferTimeout(timeout)
    # Neither keep nor send cookies: they would follow the user from one request to the next.
    manual = QNetworkRequest.LoadControl.Manual
    request.setAttribute(QNetworkRequest.Attribute.CookieLoadControlAttribute, manual)
    request.setAttribute(QNetworkRequest.Attribute.CookieSaveControlAttribute, manual)
    return request


class Updater(QObject):
    changed = pyqtSignal()           # state, release, progress or error
    update_found = pyqtSignal(str)   # version

    def __init__(self, settings, installer=None, api_url=API_URL, current=__version__):
        super().__init__()
        self.settings = settings
        self.current = current
        self.state = State.IDLE
        self.release: Release | None = None
        self.progress = 0
        self.error = ""
        self._api_url = api_url
        self._retrying = False      # whether to install once the running check ends
        self._network = QNetworkAccessManager(self)
        self._timer = QTimer(self)
        self._timer.setInterval(TIMER_MS)
        self._timer.timeout.connect(self.check_if_due)
        self._installer = installer
        if installer:
            installer.progress.connect(self._on_progress)
            installer.finished.connect(self._on_installed)
            installer.failed.connect(self._on_install_failed)

    def start(self):
        if self.settings["check_updates"]:
            self.check()
        self._timer.start()

    def check_if_due(self):
        # Wall-clock time, so that time asleep counts. A date in the future is a wrong clock.
        age = time.time() - self.settings["last_update_check"]
        if self.settings["check_updates"] and not 0 <= age < CHECK_INTERVAL:
            self.check()

    def check(self):
        if self.state in (State.CHECKING, State.DOWNLOADING, State.READY):
            return
        self.error = ""
        self._set_state(State.CHECKING)
        reply = self._network.get(new_request(self._api_url, TIMEOUT_MS))
        reply.finished.connect(lambda: self._on_checked(reply))

    def install(self):
        if not self._installer or self.state not in (State.AVAILABLE, State.INSTALL_FAILED):
            return
        if self.state == State.AVAILABLE:
            self._download()
            return
        # The failure may come from what is known of the release, whose files can be replaced
        # on GitHub: ask again, or trying again could fail for ever.
        self._retrying = True
        self.check()

    def cancel(self):
        self._retrying = False
        if self.state != State.DOWNLOADING:
            return
        self._set_state(State.AVAILABLE)   # first, so what cancelling emits is ignored
        self._installer.cancel()

    def _download(self):
        self.error = ""
        self.progress = 0
        self._set_state(State.DOWNLOADING)
        self._installer.start(self.release)

    def _set_state(self, state):
        self.state = state
        self.changed.emit()

    def _on_checked(self, reply):
        reply.deleteLater()
        retrying, self._retrying = self._retrying, False
        try:
            if reply.error() != QNetworkReply.NetworkError.NoError:
                raise OSError(reply.errorString())
            release = parse_release(bytes(reply.readAll()))
            newer = is_newer(release.version, self.current)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            if retrying:
                self._download()    # the installer then gives a real reason if it fails
                return
            # A network drop must not hide an update that is already known.
            self._set_state(State.AVAILABLE if self.release else State.CHECK_FAILED)
            return
        try:
            self.settings.set("last_update_check", int(time.time()))
        except OSError:
            pass   # an exception in a slot aborts the app; losing the date only means an earlier check
        self.release = release if newer else None
        if not newer:
            self._set_state(State.CURRENT)
        elif retrying:
            self._download()        # nothing to announce: the user asked for this update
        else:
            self._set_state(State.AVAILABLE)
            self.update_found.emit(release.version)

    def _on_progress(self, percent):
        if self.state == State.DOWNLOADING:
            self.progress = percent
            self.changed.emit()

    def _on_installed(self):
        if self.state == State.DOWNLOADING:
            self._set_state(State.READY)

    def _on_install_failed(self, reason):
        if self.state == State.DOWNLOADING:
            self.error = reason
            self._set_state(State.INSTALL_FAILED)

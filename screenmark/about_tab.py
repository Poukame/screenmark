# Screenmark: screen annotation and cursor tools for X11.
# Copyright (C) 2026 Poukame
# SPDX-License-Identifier: GPL-3.0-or-later
"""The About tab of the Settings window: version, updates and release notes."""
from __future__ import annotations

from typing import Callable

from PyQt6.QtCore import Qt, QUrl, pyqtSlot
from PyQt6.QtGui import QDesktopServices, QImage
from PyQt6.QtWidgets import (QCheckBox, QHBoxLayout, QLabel, QProgressBar, QPushButton,
                             QSizePolicy, QTextBrowser, QVBoxLayout, QWidget)

from . import runtime
from .icon import app_icon
from .release_notes import installed_notes
from .updater import State, Updater

CHANGELOG_URL = "https://github.com/Poukame/screenmark/releases"
NOTES_HEIGHT = 200
# The states in which the notes are those of the newer release.
RELEASE_STATES = (State.AVAILABLE, State.DOWNLOADING, State.READY, State.INSTALL_FAILED)


def open_web_url(url: QUrl):
    """Open a link in the browser. Release notes come from the network: only web links."""
    if url.scheme() in ("http", "https"):
        QDesktopServices.openUrl(url)


class NotesBrowser(QTextBrowser):
    """Shows release notes without loading anything they refer to."""

    def __init__(self):
        super().__init__()
        self.setOpenLinks(False)
        self.document().setIndentWidth(20)      # the default wastes a fifth of the width
        self.anchorClicked.connect(open_web_url)
        self._blank = QImage(1, 1, QImage.Format.Format_ARGB32)
        self._blank.fill(Qt.GlobalColor.transparent)

    def loadResource(self, kind, url):
        # Never nothing: Qt would then try to read the image from the disk itself.
        return self._blank


class SingleClickButton(QPushButton):
    """Ignores the second click of a double click: by then the button may do something else."""

    def mouseDoubleClickEvent(self, event):
        pass


class AboutTab(QWidget):
    def __init__(self, settings, updater: Updater, restart: Callable[[], None]):
        super().__init__()
        self.s = settings
        self.updater = updater
        self.restart = restart
        try:
            self._installed = installed_notes(updater.current)
        except (OSError, ValueError):
            self._installed = ("", "")
        self._shown_notes = None
        lay = QVBoxLayout(self)
        lay.addLayout(self._header())
        lay.addSpacing(12)

        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        # A long path in an error must not widen the window.
        self.status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(self.status)
        row = QHBoxLayout()
        self.button = SingleClickButton()
        self.button.setAutoDefault(False)   # Enter pressed elsewhere must not install anything
        self.button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.button.clicked.connect(self._on_button)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setTextVisible(False)      # the status says the percentage
        self.bar.setAccessibleName("Download progress")
        for widget, stretch in ((self.button, 0), (self.bar, 1)):
            policy = widget.sizePolicy()
            policy.setRetainSizeWhenHidden(True)    # nothing moves from one state to the next
            widget.setSizePolicy(policy)
            row.addWidget(widget, stretch)
        row.addStretch()
        lay.addLayout(row)

        check = QCheckBox("Check for updates automatically")
        check.setChecked(bool(self.s["check_updates"]))
        check.toggled.connect(self._set_check_updates)
        lay.addWidget(check)
        lay.addSpacing(12)

        self.notes_title = QLabel()
        self.notes_title.setTextFormat(Qt.TextFormat.PlainText)
        font = self.notes_title.font()
        font.setBold(True)
        self.notes_title.setFont(font)
        lay.addWidget(self.notes_title)
        self.notes = NotesBrowser()
        self.notes.setFixedHeight(NOTES_HEIGHT)
        lay.addWidget(self.notes)
        link = QLabel(f'<a href="{CHANGELOG_URL}">Full changelog on GitHub</a>')
        link.setOpenExternalLinks(True)
        link.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        lay.addWidget(link)
        lay.addStretch(1)       # all the spare height goes here

        updater.changed.connect(self._refresh)
        self._refresh()

    def _header(self):
        header = QHBoxLayout()
        header.setSpacing(16)
        icon = QLabel()
        icon.setPixmap(app_icon().pixmap(64, 64))
        header.addWidget(icon, 0, Qt.AlignmentFlag.AlignTop)
        text = QVBoxLayout()
        text.setSpacing(2)      # not the wider spacing inherited from the header
        self.title = QLabel(f"Screenmark {self.updater.current}")
        font = self.title.font()
        font.setBold(True)
        font.setPointSizeF(font.pointSizeF() * 1.4)
        self.title.setFont(font)
        text.addWidget(self.title)
        text.addWidget(QLabel("Annotate the screen, highlight, spotlight and zoom the cursor."))
        text.addWidget(QLabel("Free software, GNU GPL v3 or later"))
        text.addStretch()
        header.addLayout(text, 1)
        return header

    # A real slot: Qt then drops the connection when this widget is destroyed.
    @pyqtSlot()
    def _refresh(self):
        state, release = self.updater.state, self.updater.release
        version = release.version if release else ""
        text, button, name = {
            State.IDLE: ("Updates have not been checked yet.", "Check now", "Check now"),
            State.CHECKING: ("Checking for updates…", "", ""),
            State.CURRENT: ("Screenmark is up to date.", "Check now", "Check now"),
            State.AVAILABLE: (f"Version {version} is available.", "Update",
                              f"Update to version {version}"),
            State.DOWNLOADING: (f"Downloading {version}… {self.updater.progress}%", "Cancel",
                                "Cancel download"),
            State.READY: (f"{version} is installed. Restart to use it.", "Restart now",
                          "Restart now"),
            State.CHECK_FAILED: ("Could not check for updates.", "Try again",
                                 "Try again to check for updates"),
            State.INSTALL_FAILED: (self.updater.error, "Try again", "Try again to update"),
        }[state]
        if state == State.AVAILABLE and runtime.kind() == "source":
            button = name = "Open download page"
        self.status.setText(text)
        self.button.setText(button)
        self.button.setAccessibleName(name)
        self.button.setVisible(bool(button))
        self.bar.setValue(self.updater.progress)
        self.bar.setVisible(state == State.DOWNLOADING)
        self._show_notes(release if state in RELEASE_STATES else None)

    def _show_notes(self, release):
        if release:
            title, notes = f"What's new in {release.version}", release.notes
        else:
            date, notes = self._installed
            title = f"What's new in {self.updater.current}" + (f" ({date})" if date else "")
        if (title, notes) == self._shown_notes:
            return      # setting them again would scroll back to the top at each percent
        self._shown_notes = (title, notes)
        self.notes_title.setText(title)
        self.notes.setAccessibleName(title)
        self.notes.setMarkdown(notes)

    @pyqtSlot()
    def _on_button(self):
        state = self.updater.state
        if state == State.DOWNLOADING:
            self.updater.cancel()
        elif state == State.READY:
            self.restart()
        elif state == State.AVAILABLE and runtime.kind() == "source":
            open_web_url(QUrl(self.updater.release.page_url))
        elif state in (State.AVAILABLE, State.INSTALL_FAILED):
            self.updater.install()
        else:
            self.updater.check()

    def _set_check_updates(self, on):
        try:
            self.s.set("check_updates", on)
        except OSError:
            pass   # an exception in a slot aborts the app; the setting still holds until it quits

import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from PyQt6.QtCore import QCoreApplication, QEvent, QObject, Qt, QUrl, pyqtSignal
from PyQt6.QtGui import QColor, QImage
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QCheckBox, QLabel

from screenmark import about_tab, release_notes, runtime
from screenmark.about_tab import AboutTab
from screenmark.settings import Settings
from screenmark.settings_dialog import SettingsDialog
from screenmark.updater import Release, State, Updater

PAGE = "https://github.com/Poukame/screenmark/releases/tag/v1.1.0"
CHANGELOG = """## 1.0.3 (2026-12-14)

- Installed notes.
"""


class FakeInstaller(QObject):
    progress = pyqtSignal(int)
    finished = pyqtSignal()
    failed = pyqtSignal(str)

    def start(self, release):
        pass

    def cancel(self):
        pass


def release(notes="- Newer notes."):
    return Release("1.1.0", notes, PAGE, "", "", 0, "")


@pytest.fixture(autouse=True)
def changelog(tmp_path, monkeypatch):
    path = tmp_path / "CHANGELOG.md"
    path.write_text(CHANGELOG, encoding="utf-8")
    monkeypatch.setattr(release_notes, "CHANGELOG", str(path))
    monkeypatch.setattr(runtime, "kind", lambda: "appimage")
    return path


@pytest.fixture
def opened(monkeypatch):
    urls = []
    monkeypatch.setattr(about_tab.QDesktopServices, "openUrl", lambda url: urls.append(url.toString()))
    return urls


@pytest.fixture
def settings(qapp):
    settings = Settings()
    settings.restore_defaults()
    return settings


@pytest.fixture
def updater(settings):
    return Updater(settings, FakeInstaller(), current="1.0.3")


def put(updater, state, notes="- Newer notes."):
    """Bring the updater to `state`, as the tab would see it."""
    updater.state = state
    known = state in (State.AVAILABLE, State.DOWNLOADING, State.READY, State.INSTALL_FAILED)
    updater.release = release(notes) if known else None
    updater.progress = 40 if state == State.DOWNLOADING else 0
    updater.error = "Screenmark can't write to /opt." if state == State.INSTALL_FAILED else ""
    updater.changed.emit()


@pytest.mark.parametrize("state, text, button, version", [
    (State.IDLE, "Updates have not been checked yet.", "Check now", "1.0.3"),
    (State.CHECKING, "Checking for updates…", None, "1.0.3"),
    (State.CURRENT, "Screenmark is up to date.", "Check now", "1.0.3"),
    (State.AVAILABLE, "Version 1.1.0 is available.", "Update", "1.1.0"),
    (State.DOWNLOADING, "Downloading 1.1.0… 40%", "Cancel", "1.1.0"),
    (State.READY, "1.1.0 is installed. Restart to use it.", "Restart now", "1.1.0"),
    (State.CHECK_FAILED, "Could not check for updates.", "Try again", "1.0.3"),
    (State.INSTALL_FAILED, "Screenmark can't write to /opt.", "Try again", "1.1.0"),
])
def test_each_state(settings, updater, state, text, button, version):
    put(updater, state)
    tab = AboutTab(settings, updater, lambda: None)
    assert tab.status.text() == text
    assert tab.button.isHidden() == (button is None)
    if button:
        assert tab.button.text() == button
        assert tab.button.accessibleName()
    assert tab.bar.isHidden() == (state != State.DOWNLOADING)
    assert tab.bar.accessibleName() == "Download progress"
    if version == "1.0.3":
        assert tab.notes_title.text() == "What's new in 1.0.3 (2026-12-14)"
        assert "Installed notes." in tab.notes.toPlainText()
    else:
        assert tab.notes_title.text() == "What's new in 1.1.0"
        assert "Newer notes." in tab.notes.toPlainText()


@pytest.mark.parametrize("state, action", [
    (State.IDLE, "check"), (State.CURRENT, "check"), (State.CHECK_FAILED, "check"),
    (State.AVAILABLE, "install"), (State.INSTALL_FAILED, "install"),
    (State.DOWNLOADING, "cancel"), (State.READY, "restart"),
])
def test_button_actions(settings, updater, monkeypatch, state, action):
    calls = []
    for name in ("check", "install", "cancel"):
        monkeypatch.setattr(updater, name, lambda name=name: calls.append(name))
    tab = AboutTab(settings, updater, lambda: calls.append("restart"))
    put(updater, state)
    tab.button.click()
    assert calls == [action]


def test_double_click_on_update_does_not_cancel(settings, updater):
    tab = AboutTab(settings, updater, lambda: None)
    put(updater, State.AVAILABLE)
    tab.show()
    window, button = tab.windowHandle(), Qt.MouseButton.LeftButton
    centre = tab.button.mapTo(tab, tab.button.rect().center())
    # Sent to the window, for Qt to make the same events of them as with a real mouse.
    QTest.mouseDClick(window, button, pos=centre)
    QCoreApplication.processEvents()
    assert updater.state == State.DOWNLOADING       # "Cancel" has taken the place of "Update"
    QTest.mouseClick(window, button, pos=centre)
    QCoreApplication.processEvents()
    assert updater.state == State.AVAILABLE


def test_source_copy_opens_page(settings, updater, opened, monkeypatch):
    monkeypatch.setattr(runtime, "kind", lambda: "source")
    put(updater, State.AVAILABLE)
    tab = AboutTab(settings, updater, lambda: None)
    assert tab.button.text() == "Open download page"
    tab.button.click()
    assert opened == [PAGE]
    put(updater, State.CURRENT)
    assert tab.button.text() == "Check now"


def test_header_shows_the_running_version(settings, updater):
    tab = AboutTab(settings, updater, lambda: None)
    assert tab.title.text() == "Screenmark 1.0.3"


def test_check_box_follows_the_setting(settings, updater):
    settings.set("check_updates", False)
    tab = AboutTab(settings, updater, lambda: None)
    box = tab.findChild(QCheckBox)
    assert box.text() == "Check for updates automatically"
    assert not box.isChecked()
    box.setChecked(True)
    assert settings["check_updates"] is True


@pytest.mark.parametrize("content", ["## 0.9.0 (2026-01-01)\n\n- Old.\n", None])
def test_without_installed_notes(settings, updater, changelog, content):
    changelog.unlink() if content is None else changelog.write_text(content, encoding="utf-8")
    tab = AboutTab(settings, updater, lambda: None)
    assert tab.notes_title.text() == "What's new in 1.0.3"
    assert tab.notes.toPlainText() == ""


def test_progress_does_not_scroll_the_notes_back(settings, updater):
    tab = AboutTab(settings, updater, lambda: None)
    put(updater, State.DOWNLOADING, "\n\n".join(f"Line {i}" for i in range(80)))
    tab.resize(500, 500)
    tab.grab()
    bar = tab.notes.verticalScrollBar()
    bar.setValue(bar.maximum())
    assert bar.value() > 0
    updater._on_progress(50)
    assert tab.status.text() == "Downloading 1.1.0… 50%"
    assert bar.value() == bar.maximum()


def test_only_web_links_open(settings, updater, opened):
    tab = AboutTab(settings, updater, lambda: None)
    for url in ("file:///etc/passwd", "javascript:alert(1)", "docs/x.md", "mailto:a@b.c",
                "http://example.org/", "https://example.org/"):
        tab.notes.anchorClicked.emit(QUrl(url))
    assert opened == ["http://example.org/", "https://example.org/"]
    assert not tab.notes.openLinks()


def test_release_notes_cannot_load_remote_content(settings, updater, tmp_path):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append(self.path)
            self.send_error(404)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    red = QImage(80, 80, QImage.Format.Format_RGB32)
    red.fill(QColor("#ff0000"))
    path = tmp_path / "red.png"
    assert red.save(str(path))
    url = f"http://127.0.0.1:{server.server_port}"
    notes = (f"![x]({url}/a.png)\n\n<img src=\"{url}/b.png\">\n\n![y]({path})\n\n"
             f"![z](file://{path})\n\nEnd.")
    try:
        tab = AboutTab(settings, updater, lambda: None)
        put(updater, State.AVAILABLE, notes)
        tab.resize(500, 600)
        image = tab.notes.grab().toImage()
        QCoreApplication.processEvents()
    finally:
        server.shutdown()
        server.server_close()
    assert requests == []
    assert not any(image.pixelColor(x, y) == QColor("#ff0000")
                   for x in range(image.width()) for y in range(image.height()))


class Controller:
    def __init__(self, updater):
        self.updater = updater

    def restart(self):
        pass

    def autostart_enabled(self):
        return False

    def set_autostart(self, on):
        pass


def test_reopened_during_download(settings, updater):
    controller = Controller(updater)
    dialog = SettingsDialog(settings, controller)
    put(updater, State.DOWNLOADING)
    dialog.show()
    dialog.close()
    dialog.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    updater._on_progress(60)        # reaches no deleted widget
    again = SettingsDialog(settings, controller)
    again.show_about()
    assert again.tabs.currentWidget() is again.about
    assert again.about.status.text() == "Downloading 1.1.0… 60%"
    assert again.about.bar.value() == 60


def test_long_texts_do_not_grow_the_window(settings, updater):
    dialog = SettingsDialog(settings, Controller(updater))
    dialog.show()
    size = dialog.size()
    hint = dialog.sizeHint()
    put(updater, State.INSTALL_FAILED, "word " * 3000 + "\n\n" + "x" * 500)
    updater.error = "Screenmark can't write to /home/" + "folder" * 60 + "."
    updater.changed.emit()
    dialog.show_about()
    QCoreApplication.processEvents()
    assert dialog.sizeHint() == hint
    assert dialog.size() == size
    assert dialog.about.status.wordWrap()
    assert dialog.about.status.textFormat() == Qt.TextFormat.PlainText
    dialog.close()


def test_changelog_link_opens_the_releases(settings, updater):
    tab = AboutTab(settings, updater, lambda: None)
    [link] = [label.text() for label in tab.findChildren(QLabel)
              if "Full changelog on GitHub" in label.text()]
    assert re.findall(r'href="([^"]*)"', link) == ["https://github.com/Poukame/screenmark/releases"]

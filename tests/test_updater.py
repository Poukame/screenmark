import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from PyQt6.QtCore import QEventLoop, QObject, QTimer, pyqtSignal

from screenmark.settings import Settings
from screenmark.updater import State, Updater


class Api(ThreadingHTTPServer):
    """Stands in for the GitHub API: serves `body` with `status` and records request headers."""

    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server_port}/latest"
        self.requests = []
        self.cookies = False             # whether every answer sets a cookie
        self.serve(release("1.1.0"))

    def serve(self, body, status=200):
        self.status = status
        self.body = body if isinstance(body, str) else json.dumps(body)


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.server.requests.append(dict(self.headers))
        self.send_response(self.server.status)
        if self.server.cookies:
            self.send_header("Set-Cookie", "visitor=42; Path=/")
        self.end_headers()
        self.wfile.write(self.server.body.encode())

    def log_message(self, *args):
        pass


class FakeInstaller(QObject):
    progress = pyqtSignal(int)
    finished = pyqtSignal()
    failed = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self.started = []
        self.cancelled = 0

    def start(self, release):
        self.started.append(release)

    def cancel(self):
        self.cancelled += 1


def release(version, assets=()):
    return {
        "tag_name": f"v{version}",
        "body": "## What's new\n\n- **A.** B\n\n## Install\n\nx",
        "html_url": f"https://example.invalid/v{version}",
        "assets": list(assets),
    }


def asset(name, size=10):
    return {"name": name, "size": size, "browser_download_url": f"https://example.invalid/{name}"}


@pytest.fixture
def api():
    server = Api()
    thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.server_close()
    thread.join()


@pytest.fixture
def settings(qapp):
    settings = Settings()
    settings.restore_defaults()
    return settings


@pytest.fixture
def updater(settings, api):
    return Updater(settings, FakeInstaller(), api_url=api.url, current="1.0.3")


def spin(milliseconds, until=None):
    loop = QEventLoop()
    if until:
        until.connect(loop.quit)
    QTimer.singleShot(milliseconds, loop.quit)
    loop.exec()
    if until:
        until.disconnect(loop.quit)


def wait(updater):
    """Let the running check end."""
    if updater.state == State.CHECKING:
        spin(5000, until=updater.changed)
    assert updater.state != State.CHECKING


def check(updater):
    updater.check()
    assert updater.state == State.CHECKING
    wait(updater)


def test_newer_release_is_available(updater):
    found = []
    updater.update_found.connect(found.append)
    check(updater)
    assert updater.state == State.AVAILABLE
    assert updater.release.version == "1.1.0"
    assert updater.release.notes == "- **A.** B"
    assert updater.release.page_url == "https://example.invalid/v1.1.0"
    assert found == ["1.1.0"]
    assert updater.current == "1.0.3"


def test_appimage_and_checksum_assets_are_picked(updater, api):
    name = "Screenmark-x86_64_v1.1.0.AppImage"
    api.serve(release("1.1.0", [asset("notes.txt"), asset(name + ".sha256", 99), asset(name, 123)]))
    check(updater)
    found = updater.release
    assert (found.asset_name, found.asset_size) == (name, 123)
    assert found.asset_url == f"https://example.invalid/{name}"
    assert found.sha_url == f"https://example.invalid/{name}.sha256"


def test_missing_assets_are_left_empty(updater):
    check(updater)
    found = updater.release
    assert (found.asset_url, found.asset_name, found.asset_size, found.sha_url) == ("", "", 0, "")


@pytest.mark.parametrize("tag", ["v1.0.3", "v1.0.2", "nightly", "v1.1.0-rc1"])
def test_nothing_newer_is_current(updater, api, tag):
    api.serve({**release("1.1.0"), "tag_name": tag})
    found = []
    updater.update_found.connect(found.append)
    check(updater)
    assert updater.state == State.CURRENT
    assert updater.release is None
    assert found == []


@pytest.mark.parametrize("body, status", [
    (release("1.1.0"), 403),
    ("not json", 200),
    ("[]", 200),
    ("{}", 200),
    ({"tag_name": None}, 200),
    ({**release("1.1.0"), "assets": ["junk"]}, 200),
])
def test_http_error_and_bad_json_fail(updater, api, settings, body, status):
    api.serve(body, status)
    check(updater)
    assert updater.state == State.CHECK_FAILED
    assert settings["last_update_check"] == 0


def test_unreachable_server_fails(settings):
    updater = Updater(settings, api_url="http://127.0.0.1:1/latest")
    check(updater)
    assert updater.state == State.CHECK_FAILED


def test_successful_check_is_dated(updater, settings):
    before = int(time.time())
    check(updater)
    assert before <= settings["last_update_check"] <= time.time()


def test_request_says_nothing_about_the_user(updater, api):
    api.cookies = True
    check(updater)
    check(updater)
    assert len(api.requests) == 2
    for headers in api.requests:
        assert headers["User-Agent"] == "Screenmark"
        assert headers["Accept-Language"] == "en"  # Qt would otherwise send the system's languages
        assert "Cookie" not in headers


def test_check_ignored_while_checking(updater, api):
    updater.check()
    updater.check()
    wait(updater)
    spin(100)
    assert len(api.requests) == 1


@pytest.mark.parametrize("state", [State.DOWNLOADING, State.READY])
def test_check_ignored_while_downloading_or_ready(updater, api, state):
    check(updater)
    updater.install()
    if state == State.READY:
        updater._installer.finished.emit()
    updater.check()
    spin(100)
    assert updater.state == state
    assert len(api.requests) == 1


@pytest.mark.parametrize("age, due", [(86401, True), (3600, False), (-3600, True)])
def test_due_after_a_day_of_wall_clock(updater, api, settings, age, due):
    settings.set("last_update_check", int(time.time()) - age)
    updater.check_if_due()
    wait(updater)
    assert len(api.requests) == due


def test_automatic_check_can_be_off(updater, api, settings):
    settings.set("check_updates", False)
    updater.check_if_due()
    updater.start()
    spin(100)
    assert updater.state == State.IDLE
    assert api.requests == []
    check(updater)
    assert len(api.requests) == 1


def test_start_checks_at_once_then_hourly(updater, api, settings):
    settings.set("last_update_check", int(time.time()))
    updater.start()
    wait(updater)
    assert len(api.requests) == 1
    assert updater._timer.isActive() and updater._timer.interval() == 3600 * 1000


def test_install_relays_installer(updater):
    check(updater)
    installer = updater._installer
    updater.install()
    assert installer.started == [updater.release]
    assert updater.state == State.DOWNLOADING
    installer.progress.emit(40)
    assert (updater.state, updater.progress) == (State.DOWNLOADING, 40)
    installer.failed.emit("x")
    assert (updater.state, updater.error) == (State.INSTALL_FAILED, "x")

    updater.install()  # "Try again"
    assert (updater.state, updater.progress, updater.error) == (State.DOWNLOADING, 0, "")
    updater.cancel()
    assert updater.state == State.AVAILABLE
    assert installer.cancelled == 1
    installer.failed.emit("cancelled")  # a late answer from the cancelled download
    assert (updater.state, updater.error) == (State.AVAILABLE, "")

    updater.install()
    installer.finished.emit()
    assert updater.state == State.READY


def test_new_check_clears_the_error(updater):
    check(updater)
    updater.install()
    updater._installer.failed.emit("x")
    updater.check()
    assert updater.error == ""
    wait(updater)


def test_install_without_installer_does_nothing(settings, api):
    updater = Updater(settings, api_url=api.url, current="1.0.3")
    check(updater)
    updater.install()
    updater.cancel()
    assert updater.state == State.AVAILABLE


def test_install_and_cancel_need_something_to_act_on(updater):
    updater.install()
    updater.cancel()
    assert updater.state == State.IDLE
    assert updater._installer.started == [] and updater._installer.cancelled == 0


def test_failed_check_keeps_a_known_update(updater, api, settings):
    found = []
    updater.update_found.connect(found.append)
    check(updater)
    settings.set("last_update_check", 1)  # so that a rewrite would show
    api.serve("not json")
    check(updater)
    assert updater.state == State.AVAILABLE
    assert updater.release.version == "1.1.0"
    assert settings["last_update_check"] == 1
    assert found == ["1.1.0"]


def test_failed_check_after_a_failed_install_offers_the_update_again(updater, api):
    check(updater)
    updater.install()
    updater._installer.failed.emit("x")
    api.serve("", 403)
    check(updater)
    assert (updater.state, updater.error) == (State.AVAILABLE, "")
    assert updater.release.version == "1.1.0"


@pytest.mark.parametrize("version, state, found", [
    ("1.1.0", State.AVAILABLE, ["1.1.0"]),
    ("1.0.3", State.CURRENT, []),
])
def test_unwritable_settings_do_not_stop_a_check(updater, api, settings, monkeypatch, version, state, found):
    def disk_full():
        raise OSError("disk full")

    monkeypatch.setattr(settings, "save", disk_full)
    api.serve(release(version))
    seen = []
    updater.update_found.connect(seen.append)
    check(updater)
    assert updater.state == state
    assert (updater.release is not None) == bool(found)
    assert seen == found

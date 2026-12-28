import builtins
import errno
import hashlib
import os
import stat
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from PyQt6.QtCore import QEventLoop, QTimer

from screenmark import installers
from screenmark.installers import AppImageInstaller
from screenmark.updater import Release

OLD = b"old version"
NEW = bytes(range(256)) * 4096          # 1 MiB, so that it arrives in several pieces
NAME = "Screenmark-x86_64_v1.1.0.AppImage"
DAMAGED = "The download was damaged. Try again."
MOVED = "Screenmark was moved. Start it again, then update."
NO_APPIMAGE = "This release has no AppImage to install."
NETWORK = "The download failed. Check your connection and try again."


class Server(ThreadingHTTPServer):
    """Serves the AppImage and its checksum and records what was asked."""

    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server_port}/"
        self.files = {NAME: NEW, NAME + ".sha256": checksum(NEW)}
        self.requests = []               # (file name, headers)
        self.stalls = 0                  # how many AppImage downloads stop halfway
        self.pieces = 1                  # the AppImage is sent in this many pieces...
        self.pause = 0.0                 # ...this far apart
        self.redirected = set()          # files reached through a 302, as on GitHub
        self.cookies = False             # whether every answer sets a cookie
        self.unstall = threading.Event()


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        server, name = self.server, self.path.lstrip("/")
        server.requests.append((name, dict(self.headers)))
        if name in server.redirected:
            self.send_response(302)
            self.send_header("Location", "/moved/" + name)
            self.send_header("Content-Length", "0")
            self.end_cookie_headers()
            return
        name = name.removeprefix("moved/")
        body = server.files.get(name)
        self.send_response(404 if body is None else 200)
        self.send_header("Content-Length", str(len(body or b"")))
        self.end_cookie_headers()
        if body is None:
            return
        try:
            if name == NAME and server.stalls:
                server.stalls -= 1
                self.wfile.write(body[:len(body) // 2])
                server.unstall.wait(10)
                return
            step = -(-len(body) // server.pieces)
            for start in range(0, len(body), step):
                time.sleep(server.pause)
                self.wfile.write(body[start:start + step])
        except OSError:
            pass   # the installer hung up

    def end_cookie_headers(self):
        if self.server.cookies:
            self.send_header("Set-Cookie", "visitor=42; Path=/")
        self.end_headers()

    def log_message(self, *args):
        pass


def checksum(data):
    return f"{hashlib.sha256(data).hexdigest()}  {NAME}\n".encode()


@pytest.fixture
def server():
    server = Server()
    thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    yield server
    server.unstall.set()
    server.shutdown()
    server.server_close()
    thread.join()


@pytest.fixture
def app(tmp_path):
    folder = tmp_path / "apps"
    folder.mkdir()
    path = folder / "Screenmark.AppImage"
    path.write_bytes(OLD)
    path.chmod(0o755)
    return path


def release(server, **changes):
    fields = dict(version="1.1.0", notes="", page_url="", asset_url=server.url + NAME,
                  asset_name=NAME, asset_size=len(NEW), sha_url=server.url + NAME + ".sha256")
    return Release(**{**fields, **changes})


class Run:
    """An installer for `path` and everything it has emitted."""

    def __init__(self, path):
        self.installer = AppImageInstaller(str(path))
        self.progress = []
        self.ends = []                   # "finished", or the reason it failed
        self.installer.progress.connect(self.progress.append)
        self.installer.finished.connect(lambda: self.ends.append("finished"))
        self.installer.failed.connect(self.ends.append)

    def wait(self, condition=None):
        condition = condition or (lambda: self.ends)
        deadline = time.monotonic() + 5
        while not condition():
            assert time.monotonic() < deadline, "timed out"
            spin(5)

    def install(self, release):
        self.installer.start(release)
        self.wait()
        return self.ends


def spin(milliseconds):
    loop = QEventLoop()
    QTimer.singleShot(milliseconds, loop.quit)
    loop.exec()


def part(app):
    return app.parent / f".{app.name}.part"


def untouched(app):
    return app.read_bytes() == OLD and os.listdir(app.parent) == [app.name]


def test_replaces_file_in_place(qapp, server, app):
    run = Run(app)
    assert run.install(release(server)) == ["finished"]
    assert app.read_bytes() == NEW
    assert stat.S_IMODE(app.stat().st_mode) == 0o755
    assert os.listdir(app.parent) == [app.name]


def test_progress_is_emitted_only_when_it_changes(qapp, server, app):
    server.pieces = 400                  # several pieces per percent
    run = Run(app)
    assert run.install(release(server)) == ["finished"]
    assert run.progress == sorted(set(run.progress))
    assert run.progress[-1] == 100


def test_requests_say_nothing_about_the_user(qapp, server, app):
    server.cookies = True
    server.redirected = {NAME, NAME + ".sha256"}
    run = Run(app)
    assert run.install(release(server)) == ["finished"]
    run.ends.clear()
    assert run.install(release(server)) == ["finished"]
    assert len(server.requests) == 8     # twice: checksum and AppImage, each redirected
    for _, headers in server.requests:
        assert headers["User-Agent"] == "Screenmark"
        assert headers["Accept-Language"] == "en"
        assert "Cookie" not in headers


def test_redirected_download_is_read_in_bounded_pieces(qapp, server, app, monkeypatch):
    data = os.urandom(8 * installers.BUFFER_SIZE)
    server.files = {NAME: data, NAME + ".sha256": checksum(data)}
    server.redirected = {NAME}
    pieces = []

    class Recording:
        def __init__(self, path, mode):
            self.file = builtins.open(path, mode)

        def write(self, chunk):
            pieces.append(len(chunk))
            return self.file.write(chunk)

        def __getattr__(self, name):
            return getattr(self.file, name)

    monkeypatch.setattr(installers, "open", Recording, raising=False)
    for _ in range(5):      # on a busy computer, Qt can receive much before it learns the limit
        pieces.clear()
        assert Run(app).install(release(server, asset_size=len(data))) == ["finished"]
        assert app.read_bytes() == data
        if max(pieces) <= 2 * installers.BUFFER_SIZE:
            return
    assert False, f"pieces of up to {max(pieces)} bytes"


def test_symlink_is_followed(qapp, server, app, tmp_path):
    link = tmp_path / "link.AppImage"
    link.symlink_to(app)
    assert Run(link).install(release(server)) == ["finished"]
    assert link.is_symlink()
    assert app.read_bytes() == NEW
    assert os.listdir(app.parent) == [app.name]


def test_leftover_part_file_is_overwritten(qapp, server, app, tmp_path):
    other = tmp_path / "other"
    other.write_bytes(b"not ours")
    part(app).symlink_to(other)          # writing through it would damage another file
    assert Run(app).install(release(server)) == ["finished"]
    assert app.read_bytes() == NEW
    assert other.read_bytes() == b"not ours"
    assert os.listdir(app.parent) == [app.name]


@pytest.mark.parametrize("served", [checksum(b"something else"), b"", b"<html>oops</html>"])
def test_bad_checksum_keeps_old_file(qapp, server, app, served):
    server.files[NAME + ".sha256"] = served
    assert Run(app).install(release(server)) == [DAMAGED]
    assert untouched(app)


@pytest.mark.parametrize("difference", [-1, 1])
def test_wrong_size_keeps_old_file(qapp, server, app, difference):
    assert Run(app).install(release(server, asset_size=len(NEW) + difference)) == [DAMAGED]
    assert untouched(app)


@pytest.mark.parametrize("field, empty", [
    ("asset_url", ""), ("asset_name", ""), ("asset_size", 0), ("sha_url", ""),
])
def test_missing_asset_or_checksum(qapp, server, app, field, empty):
    assert Run(app).install(release(server, **{field: empty})) == [NO_APPIMAGE]
    assert server.requests == []
    assert untouched(app)


@pytest.mark.parametrize("missing", [NAME, NAME + ".sha256"])
def test_http_error_keeps_old_file(qapp, server, app, missing):
    del server.files[missing]
    assert Run(app).install(release(server)) == [NETWORK]
    assert untouched(app)


def test_stalled_download_fails(qapp, server, app, monkeypatch):
    monkeypatch.setattr(installers, "TIMEOUT_MS", 300)
    server.stalls = 1
    assert Run(app).install(release(server)) == [NETWORK]
    assert untouched(app)


def test_timeout_does_not_limit_the_whole_download(qapp, server, app, monkeypatch):
    monkeypatch.setattr(installers, "TIMEOUT_MS", 300)
    server.pieces, server.pause = 8, 0.08    # 0.64 s in all
    assert Run(app).install(release(server)) == ["finished"]
    assert app.read_bytes() == NEW


def test_read_only_folder(qapp, server, app):
    app.parent.chmod(0o555)
    try:
        ends = Run(app).install(release(server))
    finally:
        app.parent.chmod(0o755)
    assert ends == [f"Screenmark can't write to {app.parent}."]
    assert untouched(app)


@pytest.mark.parametrize("method", ["write", "flush"])
def test_write_error_keeps_old_file(qapp, server, app, monkeypatch, method):
    def disk_full(*args):
        raise OSError(errno.ENOSPC, "No space left on device")

    class FullDisk:
        def __init__(self, path, mode):
            self.file = builtins.open(path, mode)

        def __getattr__(self, name):
            return disk_full if name == method else getattr(self.file, name)

    monkeypatch.setattr(installers, "open", FullDisk, raising=False)
    ends = Run(app).install(release(server))
    assert len(ends) == 1 and "No space left" in ends[0]
    assert untouched(app)


def test_moved_while_running(qapp, server, app):
    moved = app.parent / "moved.AppImage"
    app.rename(moved)
    assert Run(app).install(release(server)) == [MOVED]
    assert server.requests == []
    assert os.listdir(app.parent) == [moved.name]


def test_moved_during_the_download(qapp, server, app):
    server.pieces, server.pause = 4, 0.05
    moved = app.parent / "moved.AppImage"
    run = Run(app)
    run.installer.start(release(server))
    run.wait(lambda: run.progress)
    app.rename(moved)
    run.wait()
    assert run.ends == [MOVED]
    assert os.listdir(app.parent) == [moved.name]
    assert moved.read_bytes() == OLD


def test_cancel_removes_part_file(qapp, server, app):
    server.stalls = 1
    run = Run(app)
    run.installer.start(release(server))
    run.wait(lambda: run.progress)
    assert part(app).exists()
    run.installer.cancel()
    seen = list(run.progress)
    assert untouched(app)
    server.unstall.set()
    spin(100)
    assert (run.progress, run.ends) == (seen, [])
    assert untouched(app)


def test_cancel_from_a_progress_slot(qapp, server, app):
    run = Run(app)
    run.installer.progress.connect(run.installer.cancel)
    run.installer.start(release(server))
    run.wait(lambda: run.progress)
    spin(100)
    assert len(run.progress) == 1 and run.ends == []
    assert untouched(app)


@pytest.mark.parametrize("cancel_when", ["at once", "mid-download"])
def test_start_again_after_cancel(qapp, server, app, cancel_when):
    server.stalls = cancel_when == "mid-download"
    run = Run(app)
    run.installer.start(release(server))
    if cancel_when == "mid-download":
        run.wait(lambda: run.progress)
    run.installer.cancel()
    run.progress.clear()
    assert run.install(release(server)) == ["finished"]
    server.unstall.set()
    spin(100)
    assert run.ends == ["finished"]
    assert run.progress == sorted(set(run.progress))
    assert app.read_bytes() == NEW
    assert os.listdir(app.parent) == [app.name]

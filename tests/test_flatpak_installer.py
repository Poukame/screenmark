import pytest
from PyQt6.QtDBus import QDBusConnection

from portals import FLATPAK, FlatpakPortal, spin, wait
from screenmark import installers
from screenmark.installers import FlatpakInstaller
from screenmark.updater import Release

RELEASE = Release("1.1.0", "", "", "", "", 0, "")
NOT_THERE_YET = "The update is not in the Flatpak repository yet. Try again later."
NEW_PERMISSIONS = ("This version needs new permissions. "
                   "Run: flatpak update io.github.poukame.Screenmark")
NOT_ALLOWED = ("Flatpak does not allow Screenmark to update itself. "
               "Run: flatpak update io.github.poukame.Screenmark")
INTERRUPTED = "The update was interrupted. Try again."
FAILED = "The update failed. Try again later."
NOT_SUPPORTED = "org.freedesktop.DBus.Error.NotSupported"
ACCESS_DENIED = "org.freedesktop.DBus.Error.AccessDenied"
OTHER_ERROR = "org.freedesktop.DBus.Error.Failed"
ONE, TWO = "/monitor/one", "/monitor/two"


class Run:
    """An installer and everything it has emitted."""

    def __init__(self, marker):
        self.installer = FlatpakInstaller(updated_marker=str(marker))
        self.events = []
        self.installer.progress.connect(self.events.append)
        self.installer.finished.connect(lambda: self.events.append("finished"))
        self.installer.failed.connect(lambda reason: self.events.append(("failed", reason)))


@pytest.fixture
def marker(tmp_path):
    """The file Flatpak creates once a newer version is installed; absent by default."""
    return tmp_path / ".updated"


@pytest.fixture
def run(qapp, marker):
    return Run(marker)


@pytest.fixture
def portal(portal_bus):
    portal = FlatpakPortal(portal_bus)
    yield portal
    portal.close()


def begin(run, portal, path):
    """Start an update and take it to the point where the portal is installing."""
    created, updated = len(portal.named("Create")), len(portal.named("Update"))
    run.installer.start(RELEASE)
    wait(lambda: len(portal.named("Create")) > created)
    portal.give_monitor(portal.named("Create")[-1][2], path)
    wait(lambda: len(portal.named("Update")) > updated)
    return portal.named("Update")[-1][2]


# ---- what the portal reports

@pytest.mark.parametrize("info, percent", [
    ({"n_ops": 2, "op": 1, "progress": 50, "status": 0}, 75),
    ({"n_ops": 1, "op": 0, "progress": 0, "status": 0}, 0),
    ({"n_ops": 3, "op": 2, "progress": 99, "status": 0}, 99),
    ({"n_ops": 1, "op": 1, "progress": 100, "status": 0}, 100),   # never above 100
])
def test_progress_covers_all_operations(run, info, percent):
    run.installer.on_progress(info)
    assert run.events == [percent]


@pytest.mark.parametrize("info", [{"status": 0}, {"status": 0, "n_ops": 0, "op": 0, "progress": 0}])
def test_running_without_operations_is_not_a_failure(run, info):
    # Flatpak leaves the counts out as long as it has no operation to count.
    run.installer.on_progress(info)
    assert run.events == []


@pytest.mark.parametrize("info, event", [
    ({"status": 2}, "finished"),
    ({"status": 1}, ("failed", NOT_THERE_YET)),
    ({"status": 3, "error": NOT_SUPPORTED, "error_message": "x"}, ("failed", NEW_PERMISSIONS)),
    ({"status": 3, "error": ACCESS_DENIED, "error_message": "Application update not allowed"},
     ("failed", NOT_ALLOWED)),
    ({"status": 3, "error": OTHER_ERROR, "error_message": "No space left"},
     ("failed", "No space left")),
])
def test_end(run, info, event):
    run.installer.on_progress(info)
    assert run.events == [event]


def test_already_updated_by_something_else(run, marker):
    marker.touch()
    run.installer.on_progress({"status": 1})
    assert run.events == ["finished"]


def test_marker_path_in_the_sandbox(qapp):
    assert FlatpakInstaller()._updated_marker == "/app/.updated"


@pytest.mark.parametrize("info", [
    {}, None, "text", {"status": "2"}, {"status": None}, {"status": 9}, {"status": [0]},
    {"status": 3}, {"status": 3, "error_message": ""}, {"status": 3, "error": 5, "error_message": 7},
    {"status": 0, "n_ops": "2", "op": 1, "progress": 50},
    {"status": 0, "n_ops": 2, "op": None, "progress": 50},
])
def test_unusable_report_is_a_failure(run, info):
    run.installer.on_progress(info)
    assert run.events == [("failed", FAILED)]


# ---- the conversation with the portal

def test_update(run, portal):
    update = begin(run, portal, ONE)
    portal.reply(update)
    portal.progress(ONE, {"n_ops": 2, "op": 1, "progress": 50, "status": 0})
    portal.progress(ONE, {"n_ops": 2, "op": 1, "progress": 99, "status": 2})
    wait(lambda: "finished" in run.events)
    assert run.events == [75, "finished"]
    wait(lambda: portal.named("Close"))
    assert [call[2].path() for call in portal.named("Close")] == [ONE]


def test_update_refused_by_the_user(run, portal):
    # The portal answers the call, then reports the refusal in a signal, now or from memory.
    portal.reply(begin(run, portal, ONE))
    portal.progress(ONE, {"status": 3, "error": ACCESS_DENIED,
                          "error_message": "Application update not allowed"})
    wait(lambda: run.events)
    assert run.events == [("failed", NOT_ALLOWED)]


def test_first_update_may_wait_for_the_user(run, portal, monkeypatch):
    timeouts = {}
    call = installers.call_portal

    def record(parent, *args, **kwargs):
        timeouts[args[3]] = kwargs.get("timeout")
        call(parent, *args, **kwargs)
    monkeypatch.setattr(installers, "call_portal", record)
    begin(run, portal, ONE)
    assert timeouts["Update"] == 0x7FFFFFFF   # D-Bus for "no limit"


@pytest.mark.parametrize("name, reason", [(NOT_SUPPORTED, NEW_PERMISSIONS), (ACCESS_DENIED, NOT_ALLOWED),
                                          (OTHER_ERROR, "Broken")])
def test_error_replies(run, portal, name, reason):
    run.installer.start(RELEASE)
    wait(lambda: portal.named("Create"))
    portal.refuse(portal.named("Create")[0][2], name, "Broken")
    wait(lambda: run.events)
    portal.refuse(begin(run, portal, ONE), name, "Broken")
    wait(lambda: len(run.events) == 2)
    assert run.events == [("failed", reason)] * 2


@pytest.mark.parametrize("values", [(), (5,), ("",), ("not a path",), ({"a": 1},)])
def test_unusable_monitor(run, portal, values):
    run.installer.start(RELEASE)
    wait(lambda: portal.named("Create"))
    portal.reply(portal.named("Create")[0][2], *values)
    wait(lambda: run.events)
    assert run.events == [("failed", FAILED)]


@pytest.mark.parametrize("values", [(), ("text",), (5, 6), ({},)])
def test_unusable_signal(run, portal, values):
    begin(run, portal, ONE)
    portal.progress(ONE, *values)
    wait(lambda: run.events)
    assert run.events == [("failed", FAILED)]


def test_no_portal(run, portal_bus):
    run.installer.start(RELEASE)
    wait(lambda: run.events)
    assert run.events[0][0] == "failed"
    assert len(run.events) == 1


def test_no_bus(run, monkeypatch):
    monkeypatch.setattr(installers.QDBusConnection, "sessionBus", lambda: QDBusConnection("none"))
    run.installer.start(RELEASE)
    wait(lambda: run.events)
    assert run.events == [("failed", "Screenmark is not connected to the session bus.")]


# ---- the portal goes away

@pytest.mark.parametrize("answered", [True, False])
def test_portal_leaves_during_the_update(run, portal, portal_bus, answered):
    update = begin(run, portal, ONE)
    if answered:
        portal.reply(update)
    portal_bus.unregisterService(FLATPAK)
    wait(lambda: run.events)
    spin(50)
    assert run.events == [("failed", INTERRUPTED)]


def test_portal_leaves_before_giving_a_monitor(run, portal, portal_bus):
    run.installer.start(RELEASE)
    wait(lambda: portal.named("Create"))
    portal_bus.unregisterService(FLATPAK)
    wait(lambda: run.events)
    assert run.events == [("failed", INTERRUPTED)]


def test_portal_starting_is_not_an_interruption(run, portal):
    begin(run, portal, ONE)
    run.installer._run.on_owner_changed(FLATPAK, "", ":1.99")
    spin(50)
    assert run.events == []


def test_portal_replaced_by_a_new_process(run, portal):
    begin(run, portal, ONE)
    run.installer._run.on_owner_changed(FLATPAK, ":1.98", ":1.99")
    spin(50)
    assert run.events == [("failed", INTERRUPTED)]


@pytest.mark.parametrize("info, event", [
    (None, None), ({"status": 2}, "finished"),
    ({"status": 3, "error_message": "Broken"}, ("failed", "Broken")),
])
def test_portal_leaving_after_the_end_is_silent(run, portal, portal_bus, info, event):
    begin(run, portal, ONE)
    if info:
        portal.progress(ONE, info)
        wait(lambda: run.events)
    else:
        run.installer.cancel()
    portal_bus.unregisterService(FLATPAK)
    spin(50)
    assert run.events == ([event] if event else [])


# ---- cancelling

def test_cancel_closes_the_monitor_and_silences_the_run(run, portal):
    update = begin(run, portal, ONE)
    run.installer.cancel()
    portal.progress(ONE, {"status": 2})
    portal.refuse(update, OTHER_ERROR, "Broken")
    wait(lambda: portal.named("Close"))
    spin(50)
    assert portal.named("Close")[0][2].path() == ONE
    assert run.events == []


def test_monitor_of_a_cancelled_run_is_closed_when_it_arrives(run, portal):
    run.installer.start(RELEASE)
    wait(lambda: portal.named("Create"))
    run.installer.cancel()
    portal.give_monitor(portal.named("Create")[0][2], ONE)
    wait(lambda: portal.named("Close"))
    assert portal.named("Close")[0][2].path() == ONE
    assert portal.named("Update") == []
    assert run.events == []


def test_replies_out_of_order_after_a_restart(run, portal):
    run.installer.start(RELEASE)
    run.installer.cancel()
    run.installer.start(RELEASE)
    wait(lambda: len(portal.named("Create")) == 2)
    first, second = portal.named("Create")
    assert first[1]["handle_token"] != second[1]["handle_token"]   # so their paths differ too
    portal.give_monitor(second[2], TWO)
    portal.give_monitor(first[2], ONE)
    wait(lambda: portal.named("Update") and portal.named("Close"))
    portal.progress(ONE, {"status": 3, "error_message": "Old run"})
    portal.progress(TWO, {"status": 2})
    wait(lambda: run.events)
    spin(50)
    assert [call[2].path() for call in portal.named("Update")] == [TWO]
    assert run.events == ["finished"]


def test_signals_of_the_previous_run_do_not_reach_the_next(run, portal):
    old = begin(run, portal, ONE)
    run.installer.cancel()
    begin(run, portal, TWO)
    portal.progress(ONE, {"status": 2})
    portal.refuse(old, OTHER_ERROR, "Broken")
    portal.progress(TWO, {"n_ops": 1, "op": 0, "progress": 10, "status": 0})
    wait(lambda: run.events)
    spin(50)
    assert run.events == [10]


def test_cancel_from_a_progress_slot(run, portal):
    run.installer.progress.connect(lambda _percent: run.installer.cancel())
    begin(run, portal, ONE)
    portal.progress(ONE, {"n_ops": 1, "op": 0, "progress": 10, "status": 0})
    portal.progress(ONE, {"status": 2})
    wait(lambda: portal.named("Close"))
    spin(50)
    assert run.events == [10]

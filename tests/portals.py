"""Stand-ins for the desktop portals, on the private bus of conftest.py."""
import time

from PyQt6.QtCore import QEventLoop, QObject, QTimer, pyqtClassInfo, pyqtSlot
from PyQt6.QtDBus import QDBusConnection, QDBusMessage, QDBusObjectPath

FLATPAK = "org.freedesktop.portal.Flatpak"
FLATPAK_PATH = "/org/freedesktop/portal/Flatpak"
MONITOR = "org.freedesktop.portal.Flatpak.UpdateMonitor"
DESKTOP = "org.freedesktop.portal.Desktop"
DESKTOP_PATH = "/org/freedesktop/portal/desktop"
REQUEST = "org.freedesktop.portal.Request"


class Portal(QObject):
    """Records the calls it receives; the test answers each of them when it wants."""

    def __init__(self, bus, service):
        super().__init__()
        self.bus, self.service = bus, service
        self.paths = []
        assert bus.registerService(service)
        self.calls = []                  # (method, options, message)

    def close(self):
        for path in self.paths:
            self.bus.unregisterObject(path)
        self.bus.unregisterService(self.service)

    def export(self, path, interface, target):
        assert self.bus.registerObject(path, interface, target,
                                       QDBusConnection.RegisterOption.ExportAllSlots)
        self.paths.append(path)

    def record(self, method, options, message):
        message.setDelayedReply(True)
        # A copy, since Qt's own message is gone once the slot returns.
        self.calls.append((method, options, QDBusMessage(message)))

    def named(self, method):
        return [call for call in self.calls if call[0] == method]

    def reply(self, message, *values):
        self.bus.send(message.createReply(list(values)))

    def refuse(self, message, name, text):
        self.bus.send(message.createErrorReply(name, text))

    def emit(self, path, interface, name, *values):
        signal = QDBusMessage.createSignal(path, interface, name)
        signal.setArguments(list(values))
        self.bus.send(signal)


@pyqtClassInfo("D-Bus Interface", FLATPAK)
class FlatpakPortal(Portal):
    def __init__(self, bus):
        super().__init__(bus, FLATPAK)
        self.monitors = []               # kept alive: the bus does not own them
        self.export(FLATPAK_PATH, FLATPAK, self)

    @pyqtSlot("QVariantMap", QDBusMessage)
    def CreateUpdateMonitor(self, options, message):
        self.record("Create", options, message)

    def give_monitor(self, message, path):
        monitor = Monitor(self)
        self.monitors.append(monitor)
        self.export(path, MONITOR, monitor)
        self.reply(message, QDBusObjectPath(path))

    def progress(self, path, *values):
        self.emit(path, MONITOR, "Progress", *values)


@pyqtClassInfo("D-Bus Interface", MONITOR)
class Monitor(QObject):
    def __init__(self, portal):
        super().__init__()
        self.portal = portal

    @pyqtSlot(str, "QVariantMap", QDBusMessage)
    def Update(self, window, options, message):
        self.portal.record("Update", options, message)

    @pyqtSlot(QDBusMessage)
    def Close(self, message):
        self.portal.record("Close", {}, message)


@pyqtClassInfo("D-Bus Interface", "org.freedesktop.portal.Background")
class BackgroundPortal(Portal):
    def __init__(self, bus):
        super().__init__(bus, DESKTOP)
        self.export(DESKTOP_PATH, "org.freedesktop.portal.Background", self)

    @pyqtSlot(str, "QVariantMap", QDBusMessage)
    def RequestBackground(self, window, options, message):
        self.record("RequestBackground", options, message)

    def request_path(self, call):
        _, options, message = call
        sender = message.service().removeprefix(":").replace(".", "_")
        return f"{DESKTOP_PATH}/request/{sender}/{options['handle_token']}"

    def respond(self, call, *values):
        self.emit(self.request_path(call), REQUEST, "Response", *values)


def spin(milliseconds):
    loop = QEventLoop()
    QTimer.singleShot(milliseconds, loop.quit)
    loop.exec()


def wait(condition):
    deadline = time.monotonic() + 5
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        spin(5)

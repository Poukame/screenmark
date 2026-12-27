"""Shared test setup: no window on screen, no access to the real settings or session bus."""
import atexit
import os
import shutil
import subprocess
import tempfile

import pytest

# Set before any screenmark import: screenmark.settings reads XDG_CONFIG_HOME at import time.
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["XDG_CONFIG_HOME"] = tempfile.mkdtemp(prefix="screenmark-tests-")
atexit.register(shutil.rmtree, os.environ["XDG_CONFIG_HOME"], ignore_errors=True)
# A private bus, started by the `bus_running` fixture. Without it there is no bus at all.
BUS_DIR = tempfile.mkdtemp(prefix="screenmark-bus-")
BUS_ADDRESS = f"unix:path={BUS_DIR}/bus"
os.environ["DBUS_SESSION_BUS_ADDRESS"] = BUS_ADDRESS
atexit.register(shutil.rmtree, BUS_DIR, ignore_errors=True)

# No service folders, so the real portals can never be started on it.
BUS_CONFIG = f"""<busconfig>
  <type>session</type>
  <listen>{BUS_ADDRESS}</listen>
  <policy context="default">
    <allow send_destination="*" eavesdrop="true"/>
    <allow eavesdrop="true"/>
    <allow own="*"/>
  </policy>
</busconfig>"""


@pytest.fixture(scope="session")
def bus_running():
    """Whether the private bus could be started; before Qt, which connects only once."""
    if not shutil.which("dbus-daemon"):
        yield False
        return
    config = os.path.join(BUS_DIR, "bus.conf")
    with open(config, "w", encoding="utf-8") as file:
        file.write(BUS_CONFIG)
    daemon = subprocess.Popen(["dbus-daemon", f"--config-file={config}", "--nofork",
                               "--print-address"], stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL)
    daemon.stdout.readline()        # printed once it is listening
    yield True
    daemon.terminate()
    daemon.wait()
    daemon.stdout.close()


@pytest.fixture(scope="session")
def qapp(bus_running):
    from PyQt6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


@pytest.fixture(scope="session")
def portal_bus(qapp, bus_running):
    """A second connection to the private bus, for stand-ins for the portals."""
    if not bus_running:
        pytest.skip("dbus-daemon is not installed")
    from PyQt6.QtDBus import QDBusConnection

    bus = QDBusConnection.connectToBus(BUS_ADDRESS, "portals")
    assert bus.isConnected()
    return bus

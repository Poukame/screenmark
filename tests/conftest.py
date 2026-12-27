"""Shared test setup: no window on screen, no access to the real settings."""
import atexit
import os
import shutil
import tempfile

import pytest

# Set before any screenmark import: screenmark.settings reads XDG_CONFIG_HOME at import time.
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["XDG_CONFIG_HOME"] = tempfile.mkdtemp(prefix="screenmark-tests-")
atexit.register(shutil.rmtree, os.environ["XDG_CONFIG_HOME"], ignore_errors=True)


@pytest.fixture(scope="session")
def qapp():
    from PyQt6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])

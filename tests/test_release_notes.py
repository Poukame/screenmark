from screenmark.release_notes import installed_notes, is_newer, parse_version, whats_new


def test_versions():
    assert parse_version("v1.0.3") == (1, 0, 3)
    assert parse_version("nightly") is None
    assert parse_version("v1.1.0-rc1") is None
    assert is_newer("v1.0.10", "1.0.9")
    assert not is_newer("v1.0.3", "1.0.3")
    assert not is_newer("nightly", "1.0.3")


def test_whats_new_keeps_only_that_section():
    body = "## What's new\r\n\r\n- **A.** B\r\n\r\n## Install\r\n\r\nDownload"
    assert whats_new(body) == "- **A.** B"


def test_whats_new_without_heading_drops_install():
    assert whats_new("Fixes\n\n## Install\n\nx") == "Fixes"
    assert whats_new("") == ""


def test_installed_notes():
    date, notes = installed_notes("1.0.3")
    assert date == "2026-12-14" and "Hold a key" in notes and "1.0.2" not in notes
    assert installed_notes("9.9.9") == ("", "")

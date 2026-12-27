# Screenmark: screen annotation and cursor tools for X11.
# Copyright (C) 2026 Poukame
# SPDX-License-Identifier: GPL-3.0-or-later
"""Parse versions, the shipped changelog and GitHub release bodies."""
from __future__ import annotations

import os
import re

CHANGELOG = os.path.join(os.path.dirname(__file__), "CHANGELOG.md")


def parse_version(text: str) -> tuple[int, ...] | None:
    """(1, 0, 3) for "1.0.3" or "v1.0.3"; None for anything else, pre-releases included."""
    match = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", text)
    return tuple(map(int, match.groups())) if match else None


def is_newer(candidate: str, current: str) -> bool:
    new, old = parse_version(candidate), parse_version(current)
    return new is not None and old is not None and new > old


def whats_new(body: str) -> str:
    """The "What's new" part of a release body; without that heading, all that precedes "Install"."""
    body = body.replace("\r\n", "\n")
    parts = re.split(r"(?m)^## What's new[ \t]*$", body, maxsplit=1)
    if len(parts) == 2:
        section = re.split(r"(?m)^## ", parts[1])[0]
    else:
        section = re.split(r"(?m)^## Install[ \t]*$", body)[0]
    return section.strip()


def installed_notes(version: str) -> tuple[str, str]:
    """(date, markdown) of a version in the shipped changelog, both empty if it is not there."""
    with open(CHANGELOG, encoding="utf-8") as f:
        changelog = f.read()
    match = re.search(rf"(?ms)^## {re.escape(version)} \(([^)]*)\)$(.*?)(?=^## |\Z)", changelog)
    return (match[1], match[2].strip()) if match else ("", "")

"""Persistent settings stored as JSON in ~/.config/screenmark/settings.json."""
import copy
import json
import os

from PyQt6.QtCore import QObject, pyqtSignal

CONFIG_DIR = os.path.join(os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config")), "screenmark")
CONFIG_FILE = os.path.join(CONFIG_DIR, "settings.json")

DEFAULTS = {
    # General
    "start_at_login": False,
    "highlight_at_login": False,
    "show_tray_icon": True,
    "show_messages": False,                  # on-screen messages (tool name, line weight…)
    "screenshot_dir": os.path.join(os.path.expanduser("~/Pictures"), "Screenmark"),
    "check_updates": True,
    "last_update_check": 0,                  # time of the last successful check, epoch seconds
    "notified_version": "",                  # newest version a notification was shown for

    # Annotate
    "annotate_line_weight": 4,
    "annotate_color": "#ff3b30",
    "annotate_fav_colors": ["#ff3b30", "#ffcc00", "#34c759", "#0a84ff", "#ffffff"],
    "annotate_random_colors": False,
    "annotate_auto_erase": False,
    "annotate_auto_erase_delay": 2,          # seconds, 0 = immediately
    "annotate_save_session": False,
    "annotate_tool_indicator": True,
    "annotate_show_controls": True,
    "annotate_whiteboard_color": "#ffffff",
    "annotate_text_font": "Sans Serif",
    "annotate_text_size": 28,
    "annotate_text_placeholder": True,
    "annotate_bar_pos": None,                # [x, y] desktop coords of the tool bar, None = top centre
    "annotate_passthrough_key": "²",         # hold to click through to apps; Qt key text, "" = off

    # Cursor highlight
    "highlight_shape": "circle",             # circle | squircle | rhombus
    "highlight_color": "#ffcc00",
    "highlight_opacity": 0.35,
    "highlight_size": 60,
    "highlight_border": "solid",             # none | solid | dashed
    "highlight_border_color": "#ffcc00",
    "highlight_glow": False,
    "highlight_click_animation": "ripple",   # none | ripple | pulse
    "highlight_click_color": "#ff3b30",
    "highlight_only_on_click": False,
    "highlight_off_when_inactive": False,

    # Spotlight
    "spotlight_shape": "circle",             # circle | squircle
    "spotlight_size": 220,
    "spotlight_opacity": 0.65,

    # Zoom
    "zoom_level": 2.0,
    "zoom_size": 320,
    "zoom_shape": "circle",                  # circle | squircle
    "zoom_border_color": "#ffffff",
    "zoom_dim_background": False,
    "zoom_full_screen": False,

    # Global shortcuts (Qt key-sequence text). Empty string = disabled.
    "shortcuts": {
        "annotate": "Ctrl+Alt+A",
        "annotate_no_controls": "Ctrl+Alt+Shift+A",
        "highlight": "Ctrl+Alt+H",
        "spotlight": "Ctrl+Alt+S",
        "zoom": "Ctrl+Alt+Z",
        "clear_annotations": "",
        "toggle_full_screen_zoom": "Ctrl+Alt+F",
    },
}

SHORTCUT_LABELS = {
    "annotate": "Annotate screen (start/stop)",
    "annotate_no_controls": "Annotate without controls",
    "highlight": "Highlight cursor",
    "spotlight": "Spotlight cursor",
    "zoom": "Zoom cursor",
    "clear_annotations": "Clear annotations",
    "toggle_full_screen_zoom": "Toggle full screen zoom",
}


class Settings(QObject):
    changed = pyqtSignal(str)   # key that changed ("*" = everything)

    def __init__(self):
        super().__init__()
        self._data = copy.deepcopy(DEFAULTS)
        self.load()

    def load(self):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as fh:
                stored = json.load(fh)
        except (OSError, ValueError):
            return
        for key, value in stored.items():
            if key == "shortcuts" and isinstance(value, dict):
                self._data["shortcuts"].update({k: v for k, v in value.items() if k in DEFAULTS["shortcuts"]})
            elif key in DEFAULTS:
                self._data[key] = value

    def save(self):
        os.makedirs(CONFIG_DIR, exist_ok=True)
        tmp = CONFIG_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(self._data, fh, indent=2)
        os.replace(tmp, CONFIG_FILE)

    def __getitem__(self, key):
        return self._data[key]

    def get(self, key, default=None):
        return self._data.get(key, default)

    def set(self, key, value):
        if self._data.get(key) == value:
            return
        self._data[key] = value
        self.save()
        self.changed.emit(key)

    def set_shortcut(self, name, seq):
        if self._data["shortcuts"].get(name) == seq:
            return
        self._data["shortcuts"][name] = seq
        self.save()
        self.changed.emit("shortcuts")

    def restore_defaults(self):
        self._data = copy.deepcopy(DEFAULTS)
        self.save()
        self.changed.emit("*")

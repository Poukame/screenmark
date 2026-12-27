"""Settings window."""
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QFont, QKeySequence
from PyQt6.QtWidgets import (QCheckBox, QColorDialog, QComboBox, QDialog, QDialogButtonBox,
                             QDoubleSpinBox, QFileDialog, QFontComboBox, QFormLayout, QHBoxLayout,
                             QKeySequenceEdit, QLabel, QMessageBox, QPushButton, QSlider, QSpinBox,
                             QTabWidget, QVBoxLayout, QWidget)

from . import runtime
from .about_tab import AboutTab
from .annotate import passthrough_key_problem
from .settings import SHORTCUT_LABELS


class ColorButton(QPushButton):
    def __init__(self, settings, key, index=None):
        super().__init__()
        self.s, self.key, self.index = settings, key, index
        self.setFixedSize(46, 24)
        self.clicked.connect(self.pick)
        self.refresh()

    def value(self):
        v = self.s[self.key]
        return v[self.index] if self.index is not None else v

    def refresh(self):
        self.setStyleSheet(f"background: {self.value()}; border: 1px solid #888; border-radius: 4px;")

    def pick(self):
        c = QColorDialog.getColor(QColor(self.value()), self, "Choose color")
        if not c.isValid():
            return
        if self.index is not None:
            lst = list(self.s[self.key])
            lst[self.index] = c.name()
            self.s.set(self.key, lst)
        else:
            self.s.set(self.key, c.name())
        self.refresh()


class SettingsDialog(QDialog):
    def __init__(self, settings, controller):
        super().__init__()
        self.s = settings
        self.c = controller
        self.setWindowTitle("Screenmark Settings")
        self.setMinimumWidth(560)
        lay = QVBoxLayout(self)
        self.tabs = tabs = QTabWidget()
        tabs.addTab(self._general(), "General")
        tabs.addTab(self._annotate(), "Annotate")
        tabs.addTab(self._cursor(), "Highlight, Spotlight && Zoom")
        tabs.addTab(self._shortcuts(), "Shortcuts")
        self.about = AboutTab(settings, controller.updater, controller.restart)
        tabs.addTab(self.about, "About")
        lay.addWidget(tabs)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        restore = buttons.addButton("Restore Defaults", QDialogButtonBox.ButtonRole.ResetRole)
        restore.clicked.connect(self._restore)
        buttons.rejected.connect(self.close)
        lay.addWidget(buttons)

    # helpers ------------------------------------------------------------
    def _check(self, key, text):
        cb = QCheckBox(text)
        cb.setChecked(bool(self.s[key]))
        cb.toggled.connect(lambda v: self.s.set(key, v))
        return cb

    def _combo(self, key, options):
        cb = QComboBox()
        for value, label in options:
            cb.addItem(label, value)
        idx = cb.findData(self.s[key])
        cb.setCurrentIndex(max(0, idx))
        cb.currentIndexChanged.connect(lambda _i: self.s.set(key, cb.currentData()))
        return cb

    def _spin(self, key, lo, hi, suffix=""):
        sp = QSpinBox()
        sp.setRange(lo, hi)
        sp.setSuffix(suffix)
        sp.setValue(int(self.s[key]))
        sp.valueChanged.connect(lambda v: self.s.set(key, v))
        return sp

    def _percent(self, key):
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        sl = QSlider(Qt.Orientation.Horizontal)
        sl.setRange(5, 100)
        sl.setValue(int(round(self.s[key] * 100)))
        lbl = QLabel(f"{sl.value()}%")
        lbl.setMinimumWidth(40)

        def changed(v):
            lbl.setText(f"{v}%")
            self.s.set(key, v / 100.0)
        sl.valueChanged.connect(changed)
        h.addWidget(sl)
        h.addWidget(lbl)
        return row

    def show_about(self):
        self.tabs.setCurrentWidget(self.about)

    # tabs ----------------------------------------------------------------
    def _general(self):
        w = QWidget()
        f = QFormLayout(w)
        self.login = QCheckBox("Start Screenmark when you log in")
        self.login.setChecked(self.c.autostart_enabled())
        self.login.toggled.connect(self.c.set_autostart)
        f.addRow(self.login)
        f.addRow(self._check("highlight_at_login", "Highlight the cursor when the app starts"))
        f.addRow(self._check("show_messages", "Show on-screen messages (tool name, line weight, screenshot saved…)"))
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        self.dir_label = QLabel(self.s["screenshot_dir"])
        self.dir_label.setWordWrap(True)
        btn = QPushButton("Choose…")
        btn.clicked.connect(self._choose_dir)
        h.addWidget(self.dir_label, 1)
        h.addWidget(btn)
        f.addRow("Screenshot folder:", row)
        info = QLabel("Screenmark runs from the system tray. Use the tray menu or the global "
                      "shortcuts to annotate, highlight, spotlight and zoom.")
        info.setWordWrap(True)
        f.addRow(info)
        return w

    def show_autostart(self, on):
        """Show what the desktop decided, without asking it again."""
        self.login.blockSignals(True)
        self.login.setChecked(on)
        self.login.blockSignals(False)

    def _choose_dir(self):
        d = QFileDialog.getExistingDirectory(self, "Screenshot folder", self.s["screenshot_dir"])
        if d:
            self.s.set("screenshot_dir", d)
            self.dir_label.setText(d)

    def _annotate(self):
        w = QWidget()
        f = QFormLayout(w)
        favs = QWidget()
        h = QHBoxLayout(favs)
        h.setContentsMargins(0, 0, 0, 0)
        for i in range(5):
            h.addWidget(ColorButton(self.s, "annotate_fav_colors", i))
        h.addStretch()
        f.addRow("Favorite colors (1–5):", favs)
        f.addRow(self._check("annotate_random_colors", "Random colors for each stroke"))
        f.addRow("Line weight:", self._spin("annotate_line_weight", 1, 30, " px"))
        f.addRow(self._check("annotate_auto_erase", "Auto erase strokes (hold Ctrl while drawing to do the opposite for that stroke)"))
        delay = QDoubleSpinBox()
        delay.setRange(0, 30)
        delay.setSingleStep(0.5)
        delay.setSuffix(" s")
        delay.setValue(float(self.s["annotate_auto_erase_delay"]))
        delay.valueChanged.connect(lambda v: self.s.set("annotate_auto_erase_delay", v))
        f.addRow("Auto erase after:", delay)
        f.addRow(self._check("annotate_save_session", "Keep annotations between sessions"))
        f.addRow(self._check("annotate_show_controls", "Show the controls bar when annotating"))
        f.addRow(self._check("annotate_tool_indicator", "Show the selected tool next to the cursor"))
        f.addRow("Whiteboard color:", ColorButton(self.s, "annotate_whiteboard_color"))
        font = QFontComboBox()
        font.setCurrentFont(QFont(self.s["annotate_text_font"]))
        font.currentFontChanged.connect(lambda fnt: self.s.set("annotate_text_font", fnt.family()))
        f.addRow("Text font:", font)
        f.addRow("Text size:", self._spin("annotate_text_size", 8, 160, " px"))
        f.addRow(self._check("annotate_text_placeholder", "Show a placeholder in empty text boxes"))
        f.addRow("Hold to use your apps:", self._passthrough_key())
        return w

    def _passthrough_key(self):
        """Key to hold while annotating to click through to the apps below."""
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        edit = QKeySequenceEdit(QKeySequence(self.s["annotate_passthrough_key"]))
        edit.setMaximumSequenceLength(1)
        edit.setToolTip("While you hold this key, clicks and scrolling go to the apps under the "
                        "annotations (to change slides, for example). Release it to draw again.")

        def finished():
            seq = edit.keySequence().toString()
            problem = passthrough_key_problem(seq)
            if problem:
                QMessageBox.warning(self, "Hold key", problem)
                edit.setKeySequence(QKeySequence(self.s["annotate_passthrough_key"]))
                return
            self.s.set("annotate_passthrough_key", seq)

        edit.editingFinished.connect(finished)
        clear = QPushButton("Clear")
        clear.clicked.connect(lambda: (edit.clear(), self.s.set("annotate_passthrough_key", "")))
        h.addWidget(edit, 1)
        h.addWidget(clear)
        return row

    def _cursor(self):
        w = QWidget()
        f = QFormLayout(w)
        f.addRow(QLabel("<b>Highlight</b>"))
        f.addRow("Shape:", self._combo("highlight_shape", [("circle", "Circle"), ("squircle", "Squircle"),
                                                           ("rhombus", "Rhombus")]))
        f.addRow("Size:", self._spin("highlight_size", 20, 300, " px"))
        f.addRow("Color:", ColorButton(self.s, "highlight_color"))
        f.addRow("Opacity:", self._percent("highlight_opacity"))
        f.addRow("Border:", self._combo("highlight_border", [("none", "None"), ("solid", "Solid"),
                                                             ("dashed", "Dashed")]))
        f.addRow("Border color:", ColorButton(self.s, "highlight_border_color"))
        f.addRow(self._check("highlight_glow", "Glow effect"))
        f.addRow("Click animation:", self._combo("highlight_click_animation",
                                                 [("none", "None"), ("ripple", "Ripple"), ("pulse", "Pulse")]))
        f.addRow("Click color:", ColorButton(self.s, "highlight_click_color"))
        f.addRow(self._check("highlight_only_on_click", "Show only on click"))
        f.addRow(self._check("highlight_off_when_inactive", "Hide when the mouse stops moving"))
        f.addRow(QLabel("<b>Spotlight</b>"))
        f.addRow("Shape:", self._combo("spotlight_shape", [("circle", "Circle"), ("squircle", "Squircle")]))
        f.addRow("Size:", self._spin("spotlight_size", 60, 1000, " px"))
        f.addRow("Background darkness:", self._percent("spotlight_opacity"))
        f.addRow(QLabel("<b>Zoom</b>"))
        lvl = QDoubleSpinBox()
        lvl.setRange(1.25, 8)
        lvl.setSingleStep(0.25)
        lvl.setSuffix("×")
        lvl.setValue(float(self.s["zoom_level"]))
        lvl.valueChanged.connect(lambda v: self.s.set("zoom_level", v))
        f.addRow("Zoom level:", lvl)
        f.addRow("Lens size:", self._spin("zoom_size", 100, 1000, " px"))
        f.addRow("Lens shape:", self._combo("zoom_shape", [("circle", "Circle"), ("squircle", "Squircle")]))
        f.addRow("Border color:", ColorButton(self.s, "zoom_border_color"))
        f.addRow(self._check("zoom_dim_background", "Dim the rest of the screen"))
        f.addRow(self._check("zoom_full_screen", "Full screen zoom instead of a lens"))
        note = QLabel("While highlight, spotlight or zoom is on: [ and ] change the size, "
                      "- and = change the zoom level.")
        note.setWordWrap(True)
        f.addRow(note)
        return w

    def _shortcuts(self):
        w = QWidget()
        f = QFormLayout(w)
        for name, label in SHORTCUT_LABELS.items():
            row = QWidget()
            h = QHBoxLayout(row)
            h.setContentsMargins(0, 0, 0, 0)
            edit = QKeySequenceEdit(QKeySequence(self.s["shortcuts"].get(name, "")))
            edit.setMaximumSequenceLength(1)
            edit.editingFinished.connect(
                lambda n=name, e=edit: self.s.set_shortcut(n, e.keySequence().toString()))
            clear = QPushButton("Clear")
            clear.clicked.connect(lambda _c=False, n=name, e=edit: (e.clear(), self.s.set_shortcut(n, "")))
            h.addWidget(edit, 1)
            h.addWidget(clear)
            f.addRow(label + ":", row)
        note = QLabel("Shortcuts are grabbed globally on X11. If a shortcut is already used by "
                      "Cinnamon or another app, Screenmark will tell you it could not register it.")
        note.setWordWrap(True)
        f.addRow(note)
        return w

    def _restore(self):
        if QMessageBox.question(self, "Restore Defaults",
                                "Reset all settings and shortcuts to their defaults?") \
                == QMessageBox.StandardButton.Yes:
            self.s.restore_defaults()
            if runtime.kind() == "flatpak":
                # The desktop must be asked too. After the reset, since a refusal sets it back.
                self.login.setChecked(False)
            self.close()

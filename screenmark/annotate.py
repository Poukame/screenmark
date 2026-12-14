"""Full-desktop annotation overlay: draw over any app or window."""
import math
import os
import random
import time

from PyQt6.QtCore import QLineF, QPoint, QPointF, QRect, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (QColor, QCursor, QFont, QFontMetricsF, QGuiApplication, QKeySequence,
                         QPainter, QPainterPath, QPainterPathStroker, QPen, QPolygonF)
from PyQt6.QtWidgets import QApplication, QHBoxLayout, QLabel, QToolButton, QWidget

from .cursor_overlay import virtual_geometry

TOOLS = [
    # id, label, key, glyph
    ("pen", "Free hand", "F", "✎"),
    ("highlighter", "Highlighter", "H", "▍"),
    ("arrow", "Arrow", "A", "➚"),
    ("rect", "Rectangle", "R", "▭"),
    ("ellipse", "Circle", "C", "◯"),
    ("text", "Text", "T", "T"),
]
TOOL_BY_KEY = {getattr(Qt.Key, "Key_" + key): tid for tid, _l, key, _g in TOOLS}
TOOL_NAMES = {tid: label for tid, label, _k, _g in TOOLS}
TOOL_GLYPH = {tid: g for tid, _l, _k, g in TOOLS}
WEIGHT_BY_DIGIT = [1, 2, 3, 4, 6, 8, 11, 15, 20]
MIN_WEIGHT, MAX_WEIGHT = 1, 30
FADE_S = 0.5

# Keys the overlay already uses: they can't be the hold-to-click-through key.
_RESERVED_KEYS = set(TOOL_BY_KEY) | {getattr(Qt.Key, f"Key_{d}") for d in range(10)} | {
    Qt.Key.Key_BracketLeft, Qt.Key.Key_BracketRight, Qt.Key.Key_Delete, Qt.Key.Key_Backspace,
    Qt.Key.Key_E, Qt.Key.Key_W, Qt.Key.Key_Tab, Qt.Key.Key_Escape, Qt.Key.Key_Question,
    Qt.Key.Key_Slash, Qt.Key.Key_F1, Qt.Key.Key_Return, Qt.Key.Key_Enter}
_MODIFIER_KEYS = {Qt.Key.Key_Control, Qt.Key.Key_Shift, Qt.Key.Key_Alt, Qt.Key.Key_Meta,
                  Qt.Key.Key_Super_L, Qt.Key.Key_Super_R, Qt.Key.Key_AltGr, Qt.Key.Key_Hyper_L,
                  Qt.Key.Key_Hyper_R, Qt.Key.Key_CapsLock, Qt.Key.Key_NumLock}


def _key_value(k):
    return int(getattr(k, "value", k))


def passthrough_key(seq):
    """Qt key code (int) of the hold-to-click-through key text, or None when unset."""
    ks = QKeySequence(seq or "")
    if ks.isEmpty():
        return None
    return _key_value(ks[0].key())


def passthrough_key_problem(seq):
    """Why this key text can't be the hold-to-click-through key, or None when it is fine."""
    ks = QKeySequence(seq or "")
    if ks.isEmpty():
        return None
    combo = ks[0]
    if combo.keyboardModifiers() != Qt.KeyboardModifier.NoModifier or ks.count() > 1:
        return ("Pick a single key, without Ctrl, Alt, Shift or Super: apps would receive "
                "your clicks as Ctrl+click, Alt+click…")
    key = _key_value(combo.key())
    if key in {_key_value(k) for k in _MODIFIER_KEYS}:
        return "Pick a normal key: apps would receive modifier keys along with your clicks."
    if key in {_key_value(k) for k in _RESERVED_KEYS}:
        return f"{ks.toString()} is already an annotation shortcut. Pick another key."
    return None

HELP_LINES = [
    ("F / H / A / R / C / T", "Free hand / Highlighter / Arrow / Rectangle / Circle / Text"),
    ("1 – 5", "Favorite colors"),
    ("[  /  ]", "Thinner / thicker lines"),
    ("Alt + 1 – 9", "Set line weight (1 = thin, 9 = thick)"),
    ("Shift (drawing)", "Straight lines, squares, circles, 45° arrows"),
    ("Alt (drawing)", "Fill rectangles and circles"),
    ("Ctrl (drawing)", "Opposite of the auto-erase setting for this stroke"),
    ("Right-click", "Delete the item under the cursor"),
    ("Ctrl+Z / Ctrl+Shift+Z", "Undo / Redo"),
    ("Delete or E", "Clear all"),
    ("W", "Whiteboard"),
    (None, "Hold to click through to your apps"),       # key filled in from the settings
    ("Ctrl+S / Ctrl+C", "Save screenshot / Copy screenshot"),
    ("Tab", "Show / hide controls"),
    ("? or F1", "Show / hide this help"),
    ("Esc", "Stop annotating (or finish text)"),
]


class Item:
    def __init__(self, kind, color, width, filled=False, auto_erase=False):
        self.kind = kind
        self.color = QColor(color)
        self.width = width
        self.filled = filled
        self.auto_erase = auto_erase
        self.points = []
        self.text = ""
        self.font = None
        self.done_time = None
        self.opacity = 1.0

    # geometry ---------------------------------------------------------
    def path(self):
        path = QPainterPath()
        pts = self.points
        if not pts:
            return path
        if self.kind in ("pen", "highlighter"):
            path.moveTo(pts[0])
            if len(pts) == 1:
                path.lineTo(pts[0] + QPointF(0.01, 0))
            elif len(pts) == 2:
                path.lineTo(pts[1])
            else:
                for i in range(1, len(pts) - 1):
                    mid = (pts[i] + pts[i + 1]) / 2
                    path.quadTo(pts[i], mid)
                path.lineTo(pts[-1])
        elif self.kind == "arrow" and len(pts) >= 2:
            a, b = pts[0], pts[-1]
            path.moveTo(a)
            path.lineTo(b)
        elif self.kind == "rect" and len(pts) >= 2:
            path.addRect(QRectF(pts[0], pts[-1]).normalized())
        elif self.kind == "ellipse" and len(pts) >= 2:
            path.addEllipse(QRectF(pts[0], pts[-1]).normalized())
        return path

    def arrow_head(self):
        a, b = self.points[0], self.points[-1]
        line = QLineF(a, b)
        if line.length() < 1:
            return None
        head = max(14.0, self.width * 4.0)
        ang = math.radians(line.angle())
        spread = math.radians(28)
        p1 = b + QPointF(-head * math.cos(ang - spread), head * math.sin(ang - spread))
        p2 = b + QPointF(-head * math.cos(ang + spread), head * math.sin(ang + spread))
        return QPolygonF([b, p1, p2])

    def text_rect(self):
        fm = QFontMetricsF(self.font)
        lines = (self.text or " ").split("\n")
        w = max(fm.horizontalAdvance(line) for line in lines) + 8
        h = fm.lineSpacing() * len(lines) + 4
        return QRectF(self.points[0], self.points[0] + QPointF(max(w, 20), h))

    def bounds(self):
        if self.kind == "text":
            return self.text_rect().adjusted(-4, -4, 4, 4)
        pad = self.pen_width() + (max(14.0, self.width * 4.0) if self.kind == "arrow" else 0) + 4
        return self.path().boundingRect().adjusted(-pad, -pad, pad, pad)

    def pen_width(self):
        return self.width * 4 if self.kind == "highlighter" else self.width

    def hit(self, pt):
        if self.kind == "text":
            return self.text_rect().contains(pt)
        path = self.path()
        if self.filled and path.contains(pt):
            return True
        stroker = QPainterPathStroker()
        stroker.setWidth(max(10, self.pen_width() + 6))
        return stroker.createStroke(path).contains(pt)

    # painting ---------------------------------------------------------
    def paint(self, p, placeholder=False):
        p.save()
        p.setOpacity(self.opacity)
        if self.kind == "text":
            p.setFont(self.font)
            if not self.text and placeholder:
                p.setPen(QColor(self.color.red(), self.color.green(), self.color.blue(), 120))
                p.drawText(self.text_rect().adjusted(4, 2, 200, 0), Qt.AlignmentFlag.AlignLeft, "Type something…")
            else:
                p.setPen(self.color)
                p.drawText(self.text_rect().adjusted(4, 2, 0, 0), Qt.AlignmentFlag.AlignLeft, self.text)
            p.restore()
            return
        color = QColor(self.color)
        if self.kind == "highlighter":
            color.setAlpha(110)
        pen = QPen(color, self.pen_width(), Qt.PenStyle.SolidLine,
                   Qt.PenCapStyle.FlatCap if self.kind == "highlighter" else Qt.PenCapStyle.RoundCap,
                   Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        if self.filled and self.kind in ("rect", "ellipse"):
            fill = QColor(self.color)
            fill.setAlpha(80)
            p.setBrush(fill)
        else:
            p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(self.path())
        if self.kind == "arrow" and len(self.points) >= 2:
            head = self.arrow_head()
            if head is not None:
                p.setBrush(color)
                p.setPen(QPen(color, max(1.0, self.width / 2), Qt.PenStyle.SolidLine,
                              Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
                p.drawPolygon(head)
        p.restore()


class ControlsBar(QWidget):
    """Floating tool bar inside the annotate overlay."""

    def __init__(self, overlay):
        super().__init__(overlay)
        self.overlay = overlay
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setObjectName("bar")
        self.setStyleSheet("""
            #bar { background: rgba(28,28,32,235); border-radius: 12px; }
            QToolButton { color: white; background: transparent; border: none; border-radius: 7px;
                          font-size: 17px; min-width: 32px; min-height: 32px; }
            QToolButton:hover { background: rgba(255,255,255,30); }
            QToolButton:checked { background: rgba(255,255,255,60); }
            QLabel { color: #bbb; font-size: 13px; padding: 0 4px; }
        """)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 6, 8, 6)
        lay.setSpacing(3)
        self.grip = QLabel("⠿")
        self.grip.setCursor(Qt.CursorShape.SizeAllCursor)
        lay.addWidget(self.grip)
        self.tool_buttons = {}
        for tid, label, key, glyph in TOOLS:
            b = self._button(glyph, f"{label} ({key})", lambda _c=False, t=tid: overlay.set_tool(t), True)
            self.tool_buttons[tid] = b
            lay.addWidget(b)
        lay.addSpacing(6)
        self.color_buttons = []
        for i in range(5):
            b = self._button("", f"Favorite color {i + 1} ({i + 1})", lambda _c=False, n=i: overlay.set_fav_color(n), True)
            self.color_buttons.append(b)
            lay.addWidget(b)
        lay.addSpacing(6)
        lay.addWidget(self._button("−", "Thinner ([)", lambda: overlay.change_weight(-1)))
        self.weight_label = QLabel("4")
        lay.addWidget(self.weight_label)
        lay.addWidget(self._button("+", "Thicker (])", lambda: overlay.change_weight(1)))
        lay.addSpacing(6)
        lay.addWidget(self._button("↶", "Undo (Ctrl+Z)", overlay.undo))
        lay.addWidget(self._button("↷", "Redo (Ctrl+Shift+Z)", overlay.redo))
        lay.addWidget(self._button("⌫", "Clear all (Delete)", overlay.clear))
        self.wb_button = self._button("▢", "Whiteboard (W)", overlay.toggle_whiteboard, True)
        lay.addWidget(self.wb_button)
        lay.addWidget(self._button("⎙", "Save screenshot (Ctrl+S)", lambda: overlay.screenshot(False)))
        lay.addWidget(self._button("⧉", "Copy screenshot (Ctrl+C)", lambda: overlay.screenshot(True)))
        lay.addWidget(self._button("?", "Shortcuts (?)", overlay.toggle_help))
        lay.addWidget(self._button("✕", "Stop annotating (Esc)", overlay.request_close))
        self._drag = None

    def _button(self, text, tip, slot, checkable=False):
        b = QToolButton(self)
        b.setText(text)
        b.setToolTip(tip)
        b.setCheckable(checkable)
        b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        b.clicked.connect(slot)
        return b

    def refresh(self):
        ov = self.overlay
        for tid, b in self.tool_buttons.items():
            b.setChecked(tid == ov.tool)
        favs = ov.s["annotate_fav_colors"]
        for i, b in enumerate(self.color_buttons):
            c = favs[i] if i < len(favs) else "#ffffff"
            sel = QColor(c) == ov.color
            b.setChecked(sel)
            b.setStyleSheet(
                f"QToolButton {{ background: {c}; border-radius: 11px; min-width: 22px; max-width: 22px;"
                f" min-height: 22px; max-height: 22px; margin: 5px;"
                f" border: {'3px solid white' if sel else '1px solid rgba(255,255,255,90)'}; }}")
        self.weight_label.setText(str(ov.weight))
        self.wb_button.setChecked(ov.whiteboard)
        self.adjustSize()

    def mousePressEvent(self, e):
        if self.grip.geometry().contains(e.position().toPoint()):
            self._drag = e.globalPosition().toPoint() - self.pos()

    def mouseMoveEvent(self, e):
        if self._drag is not None:
            self.move(e.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, _e):
        if self._drag is not None:
            # remember where the bar was left, in desktop coordinates
            p = self.overlay.geometry().topLeft() + self.pos()
            self.overlay.s.set("annotate_bar_pos", [p.x(), p.y()])
        self._drag = None


class AnnotateOverlay(QWidget):
    closed = pyqtSignal()
    global_shortcut = pyqtSignal(str)
    message = pyqtSignal(str)

    def __init__(self, settings, xstate):
        super().__init__(None, Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.X11BypassWindowManagerHint
                         | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.s = settings
        self.x = xstate
        self.items = []
        self.undo_stack = []
        self.redo_stack = []
        self.current = None
        self.editing = None          # text item being typed
        self.tool = "pen"
        self.color = QColor(settings["annotate_color"])
        self.weight = int(settings["annotate_line_weight"])
        self.whiteboard = False
        self.interactive = False
        self.show_help = False
        self.capturing = False
        self.mouse = QPointF(-100, -100)
        self.drag_start = None
        self.global_matchers = {}
        self.bar = ControlsBar(self)
        self.fade_timer = QTimer(self)
        self.fade_timer.setInterval(30)
        self.fade_timer.timeout.connect(self._fade_tick)
        self.fade_timer.start()
        # while the hold key is down: watch it on the X server in case its release is missed
        self.hold_keycode = 0
        self.hold_timer = QTimer(self)
        self.hold_timer.setInterval(80)
        self.hold_timer.timeout.connect(self._hold_tick)
        self.s.changed.connect(self._on_setting_changed)

    def _on_setting_changed(self, key):
        # line weight is also edited from the settings dialog: follow it live
        if key in ("annotate_line_weight", "*"):
            self.weight = max(MIN_WEIGHT, min(MAX_WEIGHT, int(self.s["annotate_line_weight"])))
            self.bar.refresh()
            self.update()

    # ---------------------------------------------------------- lifecycle
    def set_global_shortcuts(self, shortcuts):
        self.global_matchers = {}
        for name, seq in shortcuts.items():
            if seq:
                ks = QKeySequence(seq)
                if not ks.isEmpty():
                    self.global_matchers[ks.toString()] = name

    def open(self, controls=True):
        self.setGeometry(virtual_geometry())
        self.tool = self.tool or "pen"
        self.interactive = False
        self.bar.setVisible(controls and True)
        self.bar.refresh()
        self._place_bar()
        self.show()
        self.raise_()
        self._apply_cursor()
        QTimer.singleShot(0, self._take_focus)
        QTimer.singleShot(150, self._take_focus)

    def _place_bar(self):
        """Put the bar where it was last left, or top centre of the cursor's screen
        when there is no saved spot or it is no longer on a connected screen."""
        origin = self.geometry().topLeft()
        size = self.bar.sizeHint()
        saved = self.s["annotate_bar_pos"]
        if (isinstance(saved, (list, tuple)) and len(saved) == 2
                and all(isinstance(v, int) for v in saved)):
            rect = QRect(saved[0], saved[1], size.width(), size.height())
            screen = QGuiApplication.screenAt(rect.center())
            # the grip (top-left corner) must be on that same screen to stay draggable
            if screen is not None and screen.geometry().contains(rect.topLeft() + QPoint(12, 12)):
                g = screen.geometry()
                x = max(g.left(), min(rect.x(), g.right() + 1 - size.width()))
                y = max(g.top(), min(rect.y(), g.bottom() + 1 - size.height()))
                self.bar.move(x - origin.x(), y - origin.y())
                return
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        g = screen.geometry().translated(-origin)
        self.bar.move(g.x() + (g.width() - size.width()) // 2, g.y() + 14)

    def _take_focus(self):
        if not self.isVisible() or self.interactive:
            return
        self.raise_()
        self.activateWindow()
        self.setFocus()
        self.grabKeyboard()

    def request_close(self):
        self.finish_text()
        self.releaseKeyboard()
        self.hold_timer.stop()
        if self.interactive:
            self.x.set_click_through(self.winId(), False)
            self.interactive = False
        self.hide()
        if not self.s["annotate_save_session"]:
            self.items, self.undo_stack, self.redo_stack = [], [], []
        self.whiteboard = False
        self.show_help = False
        self.s.set("annotate_line_weight", self.weight)
        self.s.set("annotate_color", self.color.name())
        self.closed.emit()

    def set_interactive(self, on, keycode=0):
        """Let clicks through to the apps below while the hold key is down.
        The keyboard stays grabbed, so apps get plain clicks and never see the key."""
        if on == self.interactive:
            return
        self.finish_text()
        self.interactive = on
        self.x.set_click_through(self.winId(), on)
        if on:
            self.hold_keycode = keycode
            if keycode:
                self.hold_timer.start()
        else:
            self.hold_timer.stop()
            self.hold_keycode = 0
            self.raise_()
            self._take_focus()
        self.update()

    def _hold_tick(self):
        if not self.interactive:
            self.hold_timer.stop()
            return
        if not self.x.key_down(self.hold_keycode):
            self.set_interactive(False)
        else:
            self.raise_()    # a clicked app window may have been raised above the overlay

    def settings_changed(self):
        self.bar.refresh()
        self.update()

    # ---------------------------------------------------------- actions
    def set_tool(self, tool):
        self.finish_text()
        self.tool = tool
        self.bar.refresh()
        self._apply_cursor()
        self.update(self._indicator_rect())

    def set_fav_color(self, n):
        favs = self.s["annotate_fav_colors"]
        if n < len(favs):
            self.color = QColor(favs[n])
            if self.editing:
                self.editing.color = QColor(self.color)
            self.bar.refresh()
            self.update()

    def change_weight(self, delta):
        new = max(MIN_WEIGHT, min(MAX_WEIGHT, self.weight + delta))
        if new == self.weight:
            self.message.emit("Maximum line weight reached." if delta > 0 else "Minimum line weight reached.")
            return
        self.weight = new
        self.bar.refresh()
        self.message.emit(f"Line weight {self.weight}")

    def set_weight(self, w):
        self.weight = max(MIN_WEIGHT, min(MAX_WEIGHT, w))
        self.bar.refresh()
        self.message.emit(f"Line weight set to {self.weight}")

    def _snapshot(self):
        self.undo_stack.append(list(self.items))
        if len(self.undo_stack) > 200:
            self.undo_stack.pop(0)
        self.redo_stack.clear()

    def undo(self):
        self.finish_text()
        if self.undo_stack:
            self.redo_stack.append(list(self.items))
            self.items = self.undo_stack.pop()
            self.update()

    def redo(self):
        if self.redo_stack:
            self.undo_stack.append(list(self.items))
            self.items = self.redo_stack.pop()
            self.update()

    def clear(self):
        self.finish_text()
        if self.items:
            self._snapshot()
            self.items = []
            self.update()

    def toggle_whiteboard(self):
        self.whiteboard = not self.whiteboard
        self.bar.refresh()
        self.update()

    def toggle_help(self):
        self.show_help = not self.show_help
        self.update()

    def toggle_controls(self):
        self.bar.setVisible(not self.bar.isVisible())

    def screenshot(self, to_clipboard):
        self.finish_text()
        bar_visible = self.bar.isVisible()
        self.bar.hide()
        self.capturing = True
        self.update()

        def grab():
            screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
            g = screen.geometry()
            pix = screen.grabWindow(0, g.x() - screen.geometry().x(), g.y() - screen.geometry().y(),
                                    g.width(), g.height())
            self.capturing = False
            self.bar.setVisible(bar_visible)
            self.update()
            if to_clipboard:
                QApplication.clipboard().setPixmap(pix)
                self.message.emit("Screenshot copied to the clipboard")
                return
            folder = self.s["screenshot_dir"]
            try:
                os.makedirs(folder, exist_ok=True)
                path = os.path.join(folder, time.strftime("Screenmark %Y-%m-%d at %H.%M.%S.png"))
                if not pix.save(path, "PNG"):
                    raise OSError("could not write PNG")
                self.message.emit(f"Screenshot saved to {path}")
            except OSError as exc:
                self.message.emit(f"Could not save screenshot: {exc}")

        QTimer.singleShot(120, grab)

    # ---------------------------------------------------------- text
    def finish_text(self):
        item = self.editing
        if item is None:
            return
        self.editing = None
        if item.text.strip():
            item.done_time = time.monotonic()
        elif item in self.items:
            self.items.remove(item)
            if self.undo_stack:
                self.undo_stack.pop()
        self.update()

    def _start_text(self, pos):
        self.finish_text()
        item = Item("text", self.color, self.weight, auto_erase=False)
        item.points = [pos]
        item.font = QFont(self.s["annotate_text_font"])
        item.font.setPixelSize(int(self.s["annotate_text_size"]))
        self._snapshot()
        self.items.append(item)
        self.editing = item
        self.update()

    # ---------------------------------------------------------- events
    def _apply_cursor(self):
        self.setCursor(Qt.CursorShape.IBeamCursor if self.tool == "text" else Qt.CursorShape.CrossCursor)

    def _new_color(self):
        if self.s["annotate_random_colors"]:
            return QColor.fromHsv(random.randint(0, 359), 220, 255)
        return QColor(self.color)

    def mousePressEvent(self, e):
        pos = e.position()
        if e.button() == Qt.MouseButton.RightButton:
            for item in reversed(self.items):
                if item.hit(pos):
                    self._snapshot()
                    self.items.remove(item)
                    self.update()
                    break
            return
        if e.button() != Qt.MouseButton.LeftButton:
            return
        if self.tool == "text":
            self._start_text(pos)
            return
        self.finish_text()
        mods = e.modifiers()
        auto = bool(self.s["annotate_auto_erase"])
        if mods & Qt.KeyboardModifier.ControlModifier:
            auto = not auto
        item = Item(self.tool, self._new_color(), self.weight,
                    filled=bool(mods & Qt.KeyboardModifier.AltModifier), auto_erase=auto)
        item.points = [pos]
        self.current = item
        self.drag_start = pos
        self.update(item.bounds().toAlignedRect())

    def mouseMoveEvent(self, e):
        pos = e.position()
        old_ind = self._indicator_rect()
        self.mouse = pos
        item = self.current
        if item is not None:
            old = item.bounds()
            shift = bool(e.modifiers() & Qt.KeyboardModifier.ShiftModifier)
            if item.kind in ("pen", "highlighter"):
                if shift:
                    item.points = [item.points[0], pos]
                    item._straight = True
                elif getattr(item, "_straight", False):
                    item.points = [item.points[0], pos]
                else:
                    last = item.points[-1]
                    if (pos - last).manhattanLength() >= 1.5:
                        item.points.append(pos)
            else:
                end = pos
                start = item.points[0]
                if shift:
                    d = pos - start
                    if item.kind == "arrow":
                        ang = math.atan2(d.y(), d.x())
                        snap = round(ang / (math.pi / 4)) * (math.pi / 4)
                        length = math.hypot(d.x(), d.y())
                        end = start + QPointF(length * math.cos(snap), length * math.sin(snap))
                    else:
                        side = max(abs(d.x()), abs(d.y()))
                        end = start + QPointF(math.copysign(side, d.x() or 1), math.copysign(side, d.y() or 1))
                item.points = [start, end]
            self.update(old.united(item.bounds()).toAlignedRect())
        self.update(old_ind.united(self._indicator_rect()))

    def mouseReleaseEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton or self.current is None:
            return
        item = self.current
        self.current = None
        if item.kind in ("arrow", "rect", "ellipse") and len(item.points) < 2:
            self.update()
            return
        item.done_time = time.monotonic()
        self._snapshot()
        self.items.append(item)
        self.update(item.bounds().toAlignedRect())

    def leaveEvent(self, _e):
        old = self._indicator_rect()
        self.mouse = QPointF(-100, -100)
        self.update(old)

    def _is_hold_key(self, e):
        hold = passthrough_key(self.s["annotate_passthrough_key"])
        return hold is not None and _key_value(e.key()) == hold

    def keyReleaseEvent(self, e):
        if self._is_hold_key(e) and not e.isAutoRepeat():
            self.set_interactive(False)

    def keyPressEvent(self, e):
        if self._is_hold_key(e):
            # ignore auto-repeat, and don't cut a stroke in half
            if not e.isAutoRepeat() and self.current is None:
                self.set_interactive(True, e.nativeScanCode())
            return
        if self.interactive:
            # held key + another key: only the global shortcuts still count
            seq = QKeySequence(e.keyCombination()).toString()
            if seq in self.global_matchers:
                self.global_shortcut.emit(self.global_matchers[seq])
            return
        key = e.key()
        mods = e.modifiers()
        ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
        shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)
        alt = bool(mods & Qt.KeyboardModifier.AltModifier)

        # global shortcuts still work while we hold the keyboard grab
        seq = QKeySequence(e.keyCombination()).toString()
        if seq in self.global_matchers:
            self.global_shortcut.emit(self.global_matchers[seq])
            return

        if self.editing is not None:
            item = self.editing
            if key == Qt.Key.Key_Escape:
                self.finish_text()
            elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                if shift:
                    item.text += "\n"
                else:
                    self.finish_text()
            elif key == Qt.Key.Key_Backspace:
                item.text = item.text[:-1]
            elif ctrl and key == Qt.Key.Key_V:
                item.text += QApplication.clipboard().text()
            elif e.text() and e.text().isprintable() and not ctrl:
                item.text += e.text()
            self.update()
            return

        if key == Qt.Key.Key_Escape:
            if self.show_help:
                self.show_help = False
                self.update()
            else:
                self.request_close()
        elif ctrl and key == Qt.Key.Key_Z:
            self.redo() if shift else self.undo()
        elif ctrl and key == Qt.Key.Key_Y:
            self.redo()
        elif ctrl and key == Qt.Key.Key_S:
            self.screenshot(False)
        elif ctrl and key == Qt.Key.Key_C:
            self.screenshot(True)
        elif ctrl:
            return
        elif alt and Qt.Key.Key_1 <= key <= Qt.Key.Key_9:
            self.set_weight(WEIGHT_BY_DIGIT[key - Qt.Key.Key_1])
        elif key in TOOL_BY_KEY and not alt:
            tid = TOOL_BY_KEY[key]
            if tid == "highlighter" and self.tool == "highlighter":
                tid = "pen"
            self.set_tool(tid)
            self.message.emit(f"{TOOL_NAMES[tid]}")
        elif Qt.Key.Key_1 <= key <= Qt.Key.Key_5:
            self.set_fav_color(key - Qt.Key.Key_1)
        elif key == Qt.Key.Key_BracketLeft:
            self.change_weight(-1)
        elif key == Qt.Key.Key_BracketRight:
            self.change_weight(1)
        elif key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace, Qt.Key.Key_E):
            self.clear()
        elif key == Qt.Key.Key_W:
            self.toggle_whiteboard()
        elif key == Qt.Key.Key_Tab:
            self.toggle_controls()
        elif key in (Qt.Key.Key_Question, Qt.Key.Key_F1) or (key == Qt.Key.Key_Slash and shift):
            self.toggle_help()

    # ---------------------------------------------------------- fading
    def _fade_tick(self):
        if not self.isVisible():
            return
        now = time.monotonic()
        delay = float(self.s["annotate_auto_erase_delay"])
        dirty = QRectF()
        keep = []
        for item in self.items:
            if item.auto_erase and item.done_time is not None and item is not self.editing:
                elapsed = now - item.done_time - delay
                if elapsed > 0:
                    item.opacity = max(0.0, 1.0 - elapsed / FADE_S)
                    dirty = dirty.united(item.bounds())
                    if item.opacity <= 0:
                        continue
            keep.append(item)
        if len(keep) != len(self.items):
            self.items = keep
        if not dirty.isEmpty():
            self.update(dirty.toAlignedRect())

    # ---------------------------------------------------------- painting
    def _indicator_rect(self):
        return QRect(int(self.mouse.x()) + 8, int(self.mouse.y()) + 8, 34, 34)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        if self.whiteboard:
            p.fillRect(e.rect(), QColor(self.s["annotate_whiteboard_color"]))
        elif self.interactive:
            p.fillRect(e.rect(), Qt.GlobalColor.transparent)
        else:
            # an almost invisible veil so the window receives mouse input everywhere
            p.fillRect(e.rect(), QColor(0, 0, 0, 1))
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        clip = QRectF(e.rect())
        for item in self.items:
            if item.bounds().intersects(clip):
                item.paint(p, placeholder=item is self.editing and self.s["annotate_text_placeholder"])
        if self.current is not None:
            self.current.paint(p)
        if self.editing is not None and not self.capturing:
            r = self.editing.text_rect()
            caret_x = r.x() + 4 + QFontMetricsF(self.editing.font).horizontalAdvance(
                self.editing.text.split("\n")[-1])
            lines = self.editing.text.count("\n")
            ls = QFontMetricsF(self.editing.font).lineSpacing()
            p.setPen(QPen(self.editing.color, 2))
            p.drawLine(QPointF(caret_x, r.y() + 2 + lines * ls), QPointF(caret_x, r.y() + 2 + (lines + 1) * ls))
        if (self.s["annotate_tool_indicator"] and not self.capturing and not self.interactive
                and self.current is None and not self.bar.geometry().contains(self.mouse.toPoint())):
            self._paint_indicator(p)
        if self.show_help and not self.capturing:
            self._paint_help(p)
        p.end()

    def _paint_indicator(self, p):
        r = QRectF(self._indicator_rect()).adjusted(4, 4, -4, -4)
        p.setPen(QPen(QColor(255, 255, 255, 220), 1.5))
        p.setBrush(QColor(20, 20, 24, 200))
        p.drawEllipse(r)
        p.setPen(self.color)
        f = p.font()
        f.setPixelSize(15)
        f.setBold(True)
        p.setFont(f)
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, TOOL_GLYPH[self.tool])

    def _paint_help(self, p):
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        g = QRectF(screen.geometry().translated(-self.geometry().topLeft()))
        f = QFont()
        f.setPixelSize(15)
        fm = QFontMetricsF(f)
        lh = fm.lineSpacing() + 8
        hold = QKeySequence(self.s["annotate_passthrough_key"] or "").toString()
        lines = [((f"{hold} (hold)" if k is None else k), d) for k, d in HELP_LINES
                 if k is not None or hold]
        kw = max(fm.horizontalAdvance(k) for k, _ in lines) + 30
        dw = max(fm.horizontalAdvance(d) for _, d in lines)
        w, h = kw + dw + 60, lh * len(lines) + 70
        box = QRectF(g.center().x() - w / 2, g.center().y() - h / 2, w, h)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(20, 20, 24, 235))
        p.drawRoundedRect(box, 16, 16)
        title = QFont(f)
        title.setPixelSize(19)
        title.setBold(True)
        p.setFont(title)
        p.setPen(QColor(255, 255, 255))
        p.drawText(QRectF(box.x(), box.y() + 14, w, 30), Qt.AlignmentFlag.AlignCenter, "Annotate shortcuts")
        p.setFont(f)
        y = box.y() + 56
        for k, d in lines:
            p.setPen(QColor(255, 214, 10))
            p.drawText(QPointF(box.x() + 30, y + fm.ascent()), k)
            p.setPen(QColor(235, 235, 235))
            p.drawText(QPointF(box.x() + 30 + kw, y + fm.ascent()), d)
            y += lh

"""Click-through full-desktop overlay that draws the cursor highlight, the
spotlight, the zoom lens and click animations."""
import math
import time

from PyQt6.QtCore import QPointF, QRect, QRectF, Qt, QTimer
from PyQt6.QtGui import (QBrush, QColor, QGuiApplication, QPainter, QPainterPath, QPen,
                         QRadialGradient)
from PyQt6.QtWidgets import QWidget

FRAME_MS = 16
INACTIVE_HIDE_S = 1.5
CLICK_ANIM_S = 0.45


def virtual_geometry():
    rect = QRect()
    for screen in QGuiApplication.screens():
        rect = rect.united(screen.geometry())
    return rect


def shape_path(shape, center, size):
    r = size / 2.0
    rect = QRectF(center.x() - r, center.y() - r, size, size)
    path = QPainterPath()
    if shape == "squircle":
        path.addRoundedRect(rect, size * 0.28, size * 0.28)
    elif shape == "rhombus":
        path.moveTo(center.x(), center.y() - r)
        path.lineTo(center.x() + r, center.y())
        path.lineTo(center.x(), center.y() + r)
        path.lineTo(center.x() - r, center.y())
        path.closeSubpath()
    elif shape == "rect":
        path.addRect(rect)
    else:
        path.addEllipse(rect)
    return path


def with_alpha(color_str, alpha):
    c = QColor(color_str)
    c.setAlphaF(max(0.0, min(1.0, alpha)))
    return c


class CursorOverlay(QWidget):
    def __init__(self, settings, xstate, magnifier):
        super().__init__(None, Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.X11BypassWindowManagerHint
                         | Qt.WindowType.WindowTransparentForInput
                         | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.s = settings
        self.x = xstate
        self.magnifier = magnifier
        self.highlight = False
        self.spotlight = False
        self.zoom = False
        self._mag_active = False
        self.pos = QPointF(-1000, -1000)
        self.down = False
        self.last_move = time.monotonic()
        self.clicks = []            # (QPointF, start_time)
        self.zoom_image = None
        self._lens_target = None
        self.exclude_ids = set()
        self.timer = QTimer(self)
        self.timer.setInterval(FRAME_MS)
        self.timer.timeout.connect(self._tick)
        self._prev_dirty = QRect()

    # ------------------------------------------------------------- state
    @property
    def active(self):
        return self.highlight or self.spotlight or self.zoom

    def set_modes(self, highlight=None, spotlight=None, zoom=None):
        if highlight is not None:
            self.highlight = highlight
        if spotlight is not None:
            self.spotlight = spotlight
        if zoom is not None:
            self.zoom = zoom
        self._sync_magnifier()
        if self.active and not self.isVisible():
            self.setGeometry(virtual_geometry())
            self.show()
            self.exclude_ids.add(int(self.winId()))
            self.timer.start()
        elif not self.active and self.isVisible():
            self.timer.stop()
            self.hide()
        self.update()

    def _sync_magnifier(self):
        want = self.zoom and self.s["zoom_full_screen"] and self.magnifier.available
        if want and not self._mag_active:
            self._mag_active = self.magnifier.enable(self.s["zoom_level"])
        elif want and self._mag_active:
            self.magnifier.set_factor(self.s["zoom_level"])
        elif not want and self._mag_active:
            self.magnifier.disable()
            self._mag_active = False

    def settings_changed(self):
        self._sync_magnifier()
        if self.isVisible():
            self.setGeometry(virtual_geometry())
        self.update()

    def shutdown(self):
        if self._mag_active:
            self.magnifier.disable()
            self._mag_active = False

    # ------------------------------------------------------------- loop
    def _tick(self):
        x, y, down = self.x.pointer()
        origin = self.geometry().topLeft()
        new_pos = QPointF(x - origin.x(), y - origin.y())
        now = time.monotonic()
        moved = new_pos != self.pos
        if moved:
            self.last_move = now
        if down and not self.down:
            self.clicks.append((new_pos, now))
            self.last_move = now
        self.down = down
        self.pos = new_pos
        self.clicks = [(p, t) for p, t in self.clicks if now - t < CLICK_ANIM_S]

        if self.zoom and not self._mag_active:
            self._capture_zoom(x, y)

        full = self.spotlight or (self.zoom and (self.s["zoom_dim_background"] or self._fullscreen_lens()))
        if full:
            self.update()
            return
        dirty = self._dirty_rect()
        if moved or self.clicks or self.zoom or dirty != self._prev_dirty or self.s["highlight_off_when_inactive"]:
            self.update(dirty.united(self._prev_dirty))
        self._prev_dirty = dirty

    def _fullscreen_lens(self):
        return self.zoom and self.s["zoom_full_screen"] and not self._mag_active

    def _dirty_rect(self):
        size = max(self.s["highlight_size"] * 2.2 if (self.highlight or self.clicks) else 0,
                   self.s["zoom_size"] + 20 if self.zoom else 0, 10)
        h = int(size / 2) + 20
        return QRect(int(self.pos.x()) - h, int(self.pos.y()) - h, 2 * h, 2 * h)

    def _capture_zoom(self, x, y):
        level = max(1.0, float(self.s["zoom_level"]))
        if self._fullscreen_lens():
            screen = QGuiApplication.screenAt(self.geometry().topLeft() + self.pos.toPoint()) \
                or QGuiApplication.primaryScreen()
            g = screen.geometry()
            w, h = int(g.width() / level), int(g.height() / level)
            # proportional tracking: the pointer's relative position is kept
            fx = (x - g.x()) / max(1, g.width())
            fy = (y - g.y()) / max(1, g.height())
            sx = int(g.x() + fx * (g.width() - w))
            sy = int(g.y() + fy * (g.height() - h))
            src = QRect(sx, sy, w, h)
            self._lens_target = g.translated(-self.geometry().topLeft())
        else:
            size = self.s["zoom_size"]
            src_size = max(4, int(size / level))
            src = QRect(int(x - src_size / 2), int(y - src_size / 2), src_size, src_size)
            self._lens_target = None
        self.zoom_image = self.x.capture_below(src, self.exclude_ids)

    # ------------------------------------------------------------- paint
    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        p.fillRect(self.rect(), Qt.GlobalColor.transparent)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        if self.spotlight:
            self._paint_spotlight(p)
        if self.zoom and not self._mag_active:
            self._paint_zoom(p)
        if self.highlight:
            self._paint_highlight(p)
        self._paint_clicks(p)
        p.end()

    def _paint_spotlight(self, p):
        full = QPainterPath()
        full.addRect(QRectF(self.rect()))
        shape = "squircle" if self.s["spotlight_shape"] == "squircle" else "circle"
        hole = shape_path(shape, self.pos, self.s["spotlight_size"])
        p.fillPath(full.subtracted(hole), QColor(0, 0, 0, int(255 * self.s["spotlight_opacity"])))

    def _paint_zoom(self, p):
        img = self.zoom_image
        if self._fullscreen_lens():
            if img is not None and self._lens_target is not None:
                p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
                p.drawImage(QRectF(self._lens_target), img)
            return
        size = self.s["zoom_size"]
        if self.s["zoom_dim_background"]:
            full = QPainterPath()
            full.addRect(QRectF(self.rect()))
            p.fillPath(full.subtracted(shape_path(self.s["zoom_shape"], self.pos, size)),
                       QColor(0, 0, 0, 140))
        path = shape_path(self.s["zoom_shape"], self.pos, size)
        if img is not None:
            p.save()
            p.setClipPath(path)
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            p.drawImage(path.boundingRect(), img)
            p.restore()
        pen = QPen(QColor(self.s["zoom_border_color"]), 3)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)

    def _paint_highlight(self, p):
        s = self.s
        now = time.monotonic()
        if s["highlight_only_on_click"]:
            return                                   # only click halos are drawn
        alpha = 1.0
        if s["highlight_off_when_inactive"] and not self.down:
            idle = now - self.last_move
            if idle > INACTIVE_HIDE_S:
                alpha = max(0.0, 1.0 - (idle - INACTIVE_HIDE_S) / 0.4)
        if alpha <= 0:
            return
        size = s["highlight_size"] * (0.82 if self.down else 1.0)
        path = shape_path(s["highlight_shape"], self.pos, size)
        color = s["highlight_click_color"] if self.down and s["highlight_click_animation"] != "none" \
            else s["highlight_color"]
        if s["highlight_glow"]:
            grad = QRadialGradient(self.pos, size * 0.9)
            grad.setColorAt(0.45, with_alpha(color, 0.45 * alpha))
            grad.setColorAt(1.0, with_alpha(color, 0.0))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(grad))
            p.drawEllipse(self.pos, size * 0.9, size * 0.9)
        p.setBrush(with_alpha(color, s["highlight_opacity"] * alpha))
        if s["highlight_border"] == "none":
            p.setPen(Qt.PenStyle.NoPen)
        else:
            pen = QPen(with_alpha(s["highlight_border_color"] if not self.down else color, 0.95 * alpha), 2.5)
            if s["highlight_border"] == "dashed":
                pen.setStyle(Qt.PenStyle.DashLine)
            p.setPen(pen)
        p.drawPath(path)

    def _paint_clicks(self, p):
        s = self.s
        anim = s["highlight_click_animation"]
        if not self.highlight or (anim == "none" and not s["highlight_only_on_click"]):
            return
        if s["highlight_only_on_click"] and anim == "none":
            anim = "pulse"
        now = time.monotonic()
        base = s["highlight_size"]
        for pos, t in self.clicks:
            k = min(1.0, (now - t) / CLICK_ANIM_S)
            ease = 1 - (1 - k) ** 3
            fade = 1.0 - k
            if anim == "ripple":
                r = base * (0.5 + 0.9 * ease)
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(with_alpha(s["highlight_click_color"], fade), 3))
                p.drawPath(shape_path(s["highlight_shape"], pos, r * 2 / 2))
                p.setPen(QPen(with_alpha(s["highlight_click_color"], fade * 0.5), 2))
                p.drawPath(shape_path(s["highlight_shape"], pos, r * 1.4))
            else:  # pulse halo
                r = base * (0.6 + 0.6 * math.sin(ease * math.pi / 2))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(with_alpha(s["highlight_click_color"], 0.5 * fade))
                p.drawPath(shape_path(s["highlight_shape"], pos, r))

"""Programmatically drawn application / tray icon."""
from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap


def draw_icon(size=256, active=False):
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    s = size / 256.0
    grad = QLinearGradient(0, 0, size, size)
    grad.setColorAt(0, QColor("#ff9f0a") if not active else QColor("#34c759"))
    grad.setColorAt(1, QColor("#ff375f") if not active else QColor("#0a84ff"))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(grad)
    p.drawRoundedRect(QRectF(12 * s, 12 * s, 232 * s, 232 * s), 56 * s, 56 * s)
    # a presentation screen
    p.setPen(QPen(QColor(255, 255, 255), 14 * s, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                  Qt.PenJoinStyle.RoundJoin))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRoundedRect(QRectF(52 * s, 62 * s, 152 * s, 104 * s), 12 * s, 12 * s)
    p.drawLine(QPointF(128 * s, 166 * s), QPointF(128 * s, 200 * s))
    p.drawLine(QPointF(96 * s, 200 * s), QPointF(160 * s, 200 * s))
    # a hand-drawn stroke on it
    path = QPainterPath(QPointF(76 * s, 140 * s))
    path.cubicTo(QPointF(100 * s, 90 * s), QPointF(120 * s, 150 * s), QPointF(140 * s, 112 * s))
    path.cubicTo(QPointF(150 * s, 94 * s), QPointF(168 * s, 96 * s), QPointF(180 * s, 90 * s))
    p.setPen(QPen(QColor(255, 255, 255), 10 * s, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.drawPath(path)
    p.end()
    return pm


def app_icon(active=False):
    icon = QIcon()
    for sz in (16, 22, 24, 32, 48, 64, 128, 256):
        icon.addPixmap(draw_icon(sz, active))
    return icon

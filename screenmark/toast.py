"""Small transient on-screen message."""
from PyQt6.QtCore import QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QPainter
from PyQt6.QtWidgets import QWidget


class Toast(QWidget):
    def __init__(self, settings=None):
        super().__init__(None, Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.X11BypassWindowManagerHint
                         | Qt.WindowType.WindowTransparentForInput
                         | Qt.WindowType.ToolTip)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.s = settings
        self.text = ""
        self.font_ = QFont()
        self.font_.setPointSize(13)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.hide)

    def show_message(self, text, ms=1600, force=False):
        """Show a message; skipped when on-screen messages are off, unless `force`."""
        if not force and self.s is not None and not self.s.get("show_messages", False):
            return
        self.text = text
        fm = QFontMetrics(self.font_)
        w = fm.horizontalAdvance(text) + 48
        h = fm.height() + 26
        screen = QGuiApplication.screenAt(self.cursor().pos()) or QGuiApplication.primaryScreen()
        g = screen.geometry()
        self.setGeometry(g.x() + (g.width() - w) // 2, g.y() + g.height() - h - 90, w, h)
        self.show()
        self.raise_()
        self.update()
        self.timer.start(ms)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(20, 20, 24, 225))
        p.drawRoundedRect(QRectF(self.rect()), self.height() / 2, self.height() / 2)
        p.setPen(QColor(255, 255, 255))
        p.setFont(self.font_)
        p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.text)
        p.end()

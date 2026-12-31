"""The notch at the top of the screen, Jarvis' own pointer, and the tray icon."""

from __future__ import annotations

import ctypes
import math
import sys
import threading
import time
from collections.abc import Callable

from PySide6.QtCore import QEasingCurve, QPointF, QPropertyAnimation, QRect, QRectF, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import (
    QAction, QColor, QGuiApplication, QIcon, QKeyEvent, QMouseEvent, QPainter, QPainterPath, QPaintEvent, QPen, QPixmap,
)
from PySide6.QtWidgets import (
    QApplication, QHBoxLayout, QLabel, QLineEdit, QMenu, QPushButton, QSystemTrayIcon, QVBoxLayout, QWidget,
)

INK = "#0a0b0d"
COLORS = {"listening": "#4cc2ff", "working": "#ffb547", "asking": "#ff7a70", "done": "#6fd08c", "idle": "#5b626e"}
EAR = 9  # the inward curves where the notch meets the top edge
COMPACT_WIDTH, COMPACT_HEIGHT = 150, 30
OPEN_WIDTH = 540
STYLE = """
QLabel { color: #f2f4f8; font: 11pt 'Segoe UI'; }
QLabel#heard { color: #8d95a3; font-size: 10pt; }
QLineEdit { color: #f2f4f8; background: #1a1d23; border: 1px solid #30353f; border-radius: 8px; padding: 7px 10px;
            font: 11pt 'Segoe UI'; selection-background-color: #2f6fa3; }
QLineEdit:focus { border-color: #4cc2ff; }
QPushButton { color: #f2f4f8; background: #20242c; border: 1px solid #3a404b; border-radius: 8px;
              padding: 6px 18px; font: 10pt 'Segoe UI'; }
QPushButton:hover { background: #2c313b; }
QPushButton:focus { border-color: #4cc2ff; }
"""


def _no_activate(widget: QWidget, on: bool) -> None:
    """Clicking a window that has this does not take focus from the user's app."""
    if sys.platform != "win32" or QGuiApplication.platformName() != "windows":
        return
    user32 = ctypes.windll.user32
    hwnd, style = int(widget.winId()), -20
    current = user32.GetWindowLongW(hwnd, style)
    user32.SetWindowLongW(hwnd, style, current | 0x08000000 if on else current & ~0x08000000)


class Bar(QWidget):
    """Lives at the top centre of the screen. Small when idle, wider when it has something to say."""

    submitted = Signal(str)
    answered = Signal(bool)
    typing = Signal()
    clicked = Signal()

    def __init__(self) -> None:
        super().__init__(
            None,
            Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint,
        )
        self.setWindowTitle("Jarvis")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setStyleSheet(STYLE)
        self.setToolTip('Say "Hey Jarvis", or click here')

        self.message = QLabel()
        self.message.setWordWrap(True)
        self.message.setTextFormat(Qt.TextFormat.PlainText)
        self.heard = QLabel(objectName="heard")
        self.heard.setWordWrap(True)
        self.heard.setTextFormat(Qt.TextFormat.PlainText)
        self.entry = QLineEdit(placeholderText="Say it, or type it and press Enter")
        self.entry.setAccessibleName("Tell Jarvis what to do")
        self.entry.returnPressed.connect(self._submit)
        self.entry.textEdited.connect(lambda _: self.typing.emit())
        self.yes, self.no = QPushButton("Yes"), QPushButton("No")
        self.yes.clicked.connect(lambda: self.answered.emit(True))
        self.no.clicked.connect(lambda: self.answered.emit(False))

        top = QHBoxLayout()
        top.setSpacing(12)
        top.addSpacing(38)  # the wave is painted here
        top.addWidget(self.message, 1)
        top.addWidget(self.no)
        top.addWidget(self.yes)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(EAR + 18, 12, EAR + 18, 16)
        layout.setSpacing(8)
        layout.addWidget(self.heard)
        layout.addLayout(top)
        layout.addWidget(self.entry)

        self.state = "idle"
        self._open = False
        self._level = 0.0
        self._started = time.monotonic()
        self._covered = False
        self._tick = QTimer(self, interval=33)
        self._tick.timeout.connect(self.update)
        self._close = QTimer(self, singleShot=True)
        self._close.timeout.connect(self.collapse)
        self._grow = QPropertyAnimation(self, b"geometry", self)
        self._grow.setDuration(190)
        self._grow.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._show_content(False)
        self.setGeometry(self._compact_rect())

    # What the rest of Jarvis calls

    def start(self) -> None:
        self.show()
        _no_activate(self, True)

    def show_listening(self, with_entry: bool) -> None:
        self.heard.clear()
        self._present("listening", "Listening", entry=with_entry)

    def show_working(self, message: str) -> None:
        self._present("working", message)

    def show_heard(self, text: str) -> None:
        self.heard.setText(text)

    def show_question(self, question: str) -> None:
        self._present("asking", question, question=True)

    def show_reply(self, reply: str) -> None:
        self._present("done", reply)
        # Long enough to read: about 15 characters a second, at least 2 seconds.
        self._close.start(max(2000, min(20000, len(reply) * 65)))

    def set_level(self, rms: float) -> None:
        """How loud the microphone is, for the wave while listening."""
        target = min(1.0, max(0.0, (math.log10(max(rms, 1.0)) - 2.3) / 1.3))
        self._level = max(target, self._level * 0.6)

    def make_room(self, covered: bool) -> None:
        """Step aside while a full-screen app such as a video is in front."""
        self._covered = covered
        if not self._open:
            self.setVisible(not covered)

    def collapse(self) -> None:
        self._close.stop()
        self.state = "idle"
        self._tick.stop()
        self._open = False
        self._show_content(False)
        self.entry.clearFocus()
        _no_activate(self, True)
        self._animate(self._compact_rect())
        if self._covered:
            self.hide()

    # Drawing

    def paintEvent(self, _: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = float(self.width()), float(self.height())
        radius = min(16.0, h / 2)
        shape = QPainterPath()
        shape.moveTo(0, 0)
        shape.lineTo(w, 0)
        shape.quadTo(w - EAR, 0, w - EAR, EAR)
        shape.lineTo(w - EAR, h - radius)
        shape.quadTo(w - EAR, h, w - EAR - radius, h)
        shape.lineTo(EAR + radius, h)
        shape.quadTo(EAR, h, EAR, h - radius)
        shape.lineTo(EAR, EAR)
        shape.quadTo(EAR, 0, 0, 0)
        painter.fillPath(shape, QColor(INK))
        if self._open:
            centre = QPointF(EAR + 18 + 12, self.message.geometry().center().y() + 1)
        else:
            centre = QPointF(w / 2, h / 2 - 1)
        self._paint_wave(painter, centre)

    def _paint_wave(self, painter: QPainter, centre: QPointF) -> None:
        t = time.monotonic() - self._started
        if self.state == "listening":
            self._level *= 0.92
            values = [0.15 + self._level * (0.55 + 0.45 * math.sin(t * 9 + i * 1.7)) for i in range(5)]
        elif self.state == "working":
            values = [0.25 + 0.75 * max(0.0, math.sin(t * 6 - i * 0.8)) for i in range(5)]
        else:
            values = [0.25, 0.4, 0.55, 0.4, 0.25]
        pen = QPen(QColor(COLORS[self.state]), 3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        for i, value in enumerate(values):
            x = centre.x() + (i - 2) * 6
            half = 1.5 + min(1.0, value) * 6.5
            painter.drawLine(QPointF(x, centre.y() - half), QPointF(x, centre.y() + half))

    # Input

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and not self._open:
            self.clicked.emit()
        super().mousePressEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.collapse()
        else:
            super().keyPressEvent(event)

    def _submit(self) -> None:
        if text := self.entry.text().strip():
            self.entry.clear()
            self.submitted.emit(text)

    # Layout

    def _screen(self) -> QRect:
        return (QGuiApplication.primaryScreen() or QGuiApplication.screens()[0]).geometry()

    def _compact_rect(self) -> QRect:
        area = self._screen()
        return QRect(area.center().x() - COMPACT_WIDTH // 2, area.top(), COMPACT_WIDTH, COMPACT_HEIGHT)

    def _show_content(self, on: bool, *, entry: bool = False, question: bool = False) -> None:
        self.message.setVisible(on)
        self.heard.setVisible(on and bool(self.heard.text()))
        self.entry.setVisible(on and entry)
        self.yes.setVisible(on and question)
        self.no.setVisible(on and question)

    def _present(self, state: str, message: str, *, entry: bool = False, question: bool = False) -> None:
        self._close.stop()
        self.state = state
        self._open = True
        self.message.setText(message)
        self._show_content(True, entry=entry, question=question)
        if state in ("listening", "working"):
            self._tick.start()
        else:
            self._tick.stop()
        # Taking focus would send the next keystrokes here instead of to the user's app.
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, not entry)
        self.layout().activate()
        height = self.layout().totalHeightForWidth(OPEN_WIDTH)
        area = self._screen()
        self._animate(QRect(area.center().x() - OPEN_WIDTH // 2, area.top(), OPEN_WIDTH, height))
        self.show()
        self.raise_()
        _no_activate(self, not entry)
        if entry:
            self.activateWindow()
            self.entry.setFocus()
        self.update()

    def _animate(self, target: QRect) -> None:
        self._grow.stop()
        if not self.isVisible():
            self.setGeometry(target)
            return
        self._grow.setStartValue(self.geometry())
        self._grow.setEndValue(target)
        self._grow.start()


class Pointer(QWidget):
    """Jarvis' own pointer. It glides to what Jarvis is about to use, so the
    user can watch, while their own mouse stays where they left it."""

    TIP = 22  # where the arrow's tip sits inside the window, in logical pixels
    SIZE = 64

    def __init__(self, start: Callable[[], tuple[int, int]]) -> None:
        super().__init__(
            None,
            Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowTransparentForInput | Qt.WindowType.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setFixedSize(self.SIZE, self.SIZE)
        self._start = start
        self._at = QPointF()
        self._ring = 0.0
        self._move = QVariantAnimation(self)
        self._move.setEasingCurve(QEasingCurve.Type.InOutCubic)
        self._move.valueChanged.connect(self._place)
        self._move.finished.connect(self._land)
        self._kind = ""
        self._pulse = QVariantAnimation(self, startValue=0.0, endValue=1.0, duration=380)
        self._pulse.valueChanged.connect(self._grow_ring)
        self._rest = QTimer(self, singleShot=True, interval=1600)
        self._rest.timeout.connect(self.hide)
        self._arrived: threading.Event | None = None

    def glide(self, x: int, y: int, kind: str, arrived: threading.Event) -> None:
        """Move to (x, y) in physical screen pixels, then set `arrived`."""
        self._rest.stop()
        if self._arrived:
            self._arrived.set()
        self._arrived = arrived
        if not self.isVisible():
            self._at = QPointF(*self._start())
            self._place(self._at)
            self.show()
        target = QPointF(x, y)
        distance = math.dist((self._at.x(), self._at.y()), (x, y))
        self._move.stop()
        self._move.setStartValue(self._at)
        self._move.setEndValue(target)
        self._move.setDuration(int(min(520, max(200, 160 + distance / 4))))
        self._kind = kind
        self._move.start()

    def _land(self) -> None:
        if self._kind == "click":
            self._pulse.start()
        if self._arrived:
            self._arrived.set()
            self._arrived = None
        self._rest.start()

    def _place(self, at: QPointF) -> None:
        self._at = at
        ratio = self.devicePixelRatioF()
        x, y = round(at.x() - self.TIP * ratio), round(at.y() - self.TIP * ratio)
        if sys.platform == "win32" and QGuiApplication.platformName() == "windows":
            # Physical pixels, so the tip lands exactly where Windows will click.
            ctypes.windll.user32.SetWindowPos(int(self.winId()), 0, x, y, 0, 0, 0x0001 | 0x0004 | 0x0010)
        else:
            self.move(round(x / ratio), round(y / ratio))

    def _grow_ring(self, value: float) -> None:
        self._ring = value
        self.update()

    def paintEvent(self, _: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        tip = QPointF(self.TIP, self.TIP)
        if 0 < self._ring < 1:
            color = QColor(COLORS["listening"])
            color.setAlphaF(0.6 * (1 - self._ring))
            painter.setPen(QPen(color, 2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            r = 6 + 14 * self._ring
            painter.drawEllipse(tip, r, r)
        arrow = QPainterPath()
        arrow.moveTo(tip)
        for dx, dy in ((0, 21), (5.5, 16), (9.5, 25), (13, 23.5), (9, 14.5), (16, 14.5)):
            arrow.lineTo(tip.x() + dx, tip.y() + dy)
        arrow.closeSubpath()
        painter.setPen(QPen(QColor("#ffffff"), 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.setBrush(QColor(COLORS["listening"]))
        painter.drawPath(arrow)


def icon(color: str = COLORS["listening"]) -> QIcon:
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(INK))
    painter.drawRoundedRect(QRectF(2, 10, 60, 44), 14, 14)
    painter.setPen(QPen(QColor(color), 6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    for i, half in enumerate((6, 11, 15, 11, 6)):
        x = 16 + i * 8
        painter.drawLine(x, 32 - half, x, 32 + half)
    painter.end()
    return QIcon(pixmap)


class Tray(QSystemTrayIcon):
    def __init__(
        self,
        on_talk: Callable[[], None],
        on_wake_word: Callable[[bool], None],
        on_autostart: Callable[[bool], None],
        autostart: bool,
        on_log: Callable[[], None],
    ) -> None:
        super().__init__(icon())
        self._menu = QMenu()
        self._add("Talk or type (Ctrl+Alt+J)", on_talk)
        self._menu.addSeparator()
        self.wake_word = self._add_switch('Listen for "Hey Jarvis"', on_wake_word, True)
        self._add_switch("Start with Windows", on_autostart, autostart)
        self._add("Open the activity log", on_log)
        self._menu.addSeparator()
        self._add("Quit", QApplication.quit)
        self.setContextMenu(self._menu)
        self.setToolTip("Jarvis is starting")
        self.activated.connect(lambda why: on_talk() if why == self.ActivationReason.Trigger else None)

    def _add(self, text: str, action: Callable[[], object]) -> QAction:
        item = self._menu.addAction(text)
        item.triggered.connect(lambda _=False: action())
        return item

    def _add_switch(self, text: str, action: Callable[[bool], None], on: bool) -> QAction:
        item = self._menu.addAction(text)
        item.setCheckable(True)
        item.setChecked(on)
        item.toggled.connect(action)
        return item

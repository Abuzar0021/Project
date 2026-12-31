"""The small bar at the bottom of the screen, and the tray icon."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QGuiApplication, QIcon, QKeyEvent, QPainter, QPaintEvent, QPixmap
from PySide6.QtWidgets import (
    QApplication, QHBoxLayout, QLabel, QLineEdit, QMenu, QPushButton, QSystemTrayIcon, QVBoxLayout, QWidget,
)

WIDTH = 560
COLORS = {"listening": "#4cc2ff", "working": "#ffb547", "asking": "#ff7a70", "done": "#6fd08c", "idle": "#8b93a1"}
STYLE = """
QLabel { color: #f2f4f8; font: 11pt 'Segoe UI'; }
QLabel#heard { color: #a9b1bf; font-size: 10pt; }
QLineEdit { color: #f2f4f8; background: #2a2f39; border: 1px solid #454c59; border-radius: 6px; padding: 7px 10px;
            font: 11pt 'Segoe UI'; selection-background-color: #2f6fa3; }
QLineEdit:focus { border-color: #4cc2ff; }
QPushButton { color: #f2f4f8; background: #363c48; border: 1px solid #545c6b; border-radius: 6px;
              padding: 6px 18px; font: 10pt 'Segoe UI'; }
QPushButton:hover { background: #444b59; }
QPushButton:focus { border-color: #4cc2ff; }
"""


class Dot(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setFixedSize(12, 12)
        self._color = COLORS["idle"]

    def set_state(self, state: str) -> None:
        self._color = COLORS[state]
        self.update()

    def paintEvent(self, _: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(self._color))
        painter.drawEllipse(1, 1, 10, 10)


class Bar(QWidget):
    submitted = Signal(str)
    answered = Signal(bool)
    typing = Signal()

    def __init__(self) -> None:
        super().__init__(
            None,
            Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint,
        )
        self.setWindowTitle("Jarvis")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setStyleSheet(STYLE)
        self.setFixedWidth(WIDTH)

        self.dot = Dot()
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
        top.addWidget(self.dot, 0, Qt.AlignmentFlag.AlignVCenter)
        top.addWidget(self.message, 1)
        top.addWidget(self.no)
        top.addWidget(self.yes)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.setSpacing(8)
        layout.addWidget(self.heard)
        layout.addLayout(top)
        layout.addWidget(self.entry)

        self._hide = QTimer(self, singleShot=True)
        self._hide.timeout.connect(self.hide)

    def paintEvent(self, _: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QColor("#3b424e"))
        painter.setBrush(QColor("#1d2129"))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 12, 12)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.hide()
        else:
            super().keyPressEvent(event)

    def _submit(self) -> None:
        if text := self.entry.text().strip():
            self.entry.clear()
            self.submitted.emit(text)

    def _present(self, state: str, message: str, *, entry: bool = False, question: bool = False) -> None:
        self._hide.stop()
        self.dot.set_state(state)
        self.message.setText(message)
        self.heard.setVisible(bool(self.heard.text()))
        self.entry.setVisible(entry)
        self.yes.setVisible(question)
        self.no.setVisible(question)
        # Taking focus would send the next keystrokes here instead of to the user's app.
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, not entry)
        self.layout().activate()
        self.setFixedHeight(self.layout().totalHeightForWidth(WIDTH))
        area = (QGuiApplication.screenAt(self.cursor().pos()) or QGuiApplication.primaryScreen()).availableGeometry()
        self.move(area.center().x() - WIDTH // 2, area.bottom() - self.height() - 28)
        self.show()
        self.raise_()
        if entry:
            self.activateWindow()
            self.entry.setFocus()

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
        self._hide.start(max(2000, min(20000, len(reply) * 65)))


def icon(color: str = COLORS["listening"]) -> QIcon:
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#1d2129"))
    painter.drawEllipse(2, 2, 60, 60)
    painter.setBrush(QColor(color))
    painter.drawEllipse(20, 20, 24, 24)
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

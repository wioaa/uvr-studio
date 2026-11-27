"""输入区：空状态下是拖拽框，选中文件后变成音频信息卡。"""

from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import QObject, QRunnable, QThreadPool, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..core import audio as audio_utils
from ..core.models import ModelInfo
from .theme import COLORS
from .waveform import WaveformWidget


class _Sig(QObject):
    done = pyqtSignal(object)


class _LoadJob(QRunnable):
    def __init__(self, path: str, sig: _Sig):
        super().__init__()
        self.path = path
        self.sig = sig

    def run(self) -> None:
        try:
            self.sig.done.emit(audio_utils.load_info(self.path))
        except Exception:
            self.sig.done.emit(None)


class DropZone(QFrame):
    """虚线拖拽区。"""

    file_dropped = pyqtSignal(str)
    browse_requested = pyqtSignal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("DropZone")
        self.setAcceptDrops(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(168)
        self._hover = False
        self._apply_style()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(6)
        layout.addStretch(1)

        icon = QLabel("⬇")
        icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon.setStyleSheet(f"font-size: 30px; color: {COLORS['accent']};")
        layout.addWidget(icon)

        title = QLabel("拖入音频文件")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setStyleSheet("font-size: 15px; font-weight: 600;")
        layout.addWidget(title)

        hint = QLabel("或点击此处选择文件   ·   wav / flac / mp3 / m4a / ogg")
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hint.setObjectName("Faint")
        layout.addWidget(hint)
        layout.addStretch(1)

    def _apply_style(self) -> None:
        color = COLORS["accent"] if self._hover else COLORS["border_hi"]
        bg = "#1a2030" if self._hover else COLORS["bg_alt"]
        self.setStyleSheet(
            f"QFrame#DropZone {{ background: {bg}; border: 2px dashed {color}; border-radius: 12px; }}"
        )

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hover = True
        self._apply_style()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover = False
        self._apply_style()
        super().leaveEvent(event)

    def dragEnterEvent(self, event) -> None:  # noqa: N802
        if event.mimeData().hasUrls():
            urls = event.mimeData().urls()
            if any(audio_utils.is_audio_file(u.toLocalFile()) for u in urls):
                event.acceptProposedAction()
                self._hover = True
                self._apply_style()
                return
        event.ignore()

    def dragLeaveEvent(self, event) -> None:  # noqa: N802
        self._hover = False
        self._apply_style()

    def dropEvent(self, event) -> None:  # noqa: N802
        self._hover = False
        self._apply_style()
        for url in event.mimeData().urls():
            path = url.toLocalFile()
            if audio_utils.is_audio_file(path):
                self.file_dropped.emit(path)
                event.acceptProposedAction()
                return
        event.ignore()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.browse_requested.emit()


class InputPanel(QStackedWidget):
    """空状态 ↔ 已载入状态。"""

    file_dropped = pyqtSignal(str)
    browse_requested = pyqtSignal()
    play_requested = pyqtSignal()
    clear_requested = pyqtSignal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._path: str | None = None
        self._sig = _Sig(self)
        self._sig.done.connect(self._on_info)

        self.drop = DropZone()
        self.drop.file_dropped.connect(self.file_dropped)
        self.drop.browse_requested.connect(self.browse_requested)

        self.clip = self._build_clip()
        self.addWidget(self.drop)
        self.addWidget(self.clip)

    def _build_clip(self) -> QWidget:
        box = QFrame()
        box.setObjectName("Panel")
        layout = QVBoxLayout(box)
        layout.setContentsMargins(14, 12, 14, 14)
        layout.setSpacing(9)

        head = QHBoxLayout()
        head.setSpacing(8)
        self.name_label = QLabel("")
        self.name_label.setStyleSheet("font-size: 14px; font-weight: 600;")
        self.name_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        head.addWidget(self.name_label, 1)

        self.meta_label = QLabel("")
        self.meta_label.setObjectName("Faint")
        head.addWidget(self.meta_label)

        self.play_btn = QPushButton("▶")
        self.play_btn.setObjectName("IconBtn")
        self.play_btn.clicked.connect(self.play_requested)
        head.addWidget(self.play_btn)

        change = QPushButton("换文件")
        change.setObjectName("Tiny")
        change.clicked.connect(self.browse_requested)
        head.addWidget(change)
        layout.addLayout(head)

        self.wave = WaveformWidget(height=72)
        self.wave.set_clickable(False)
        layout.addWidget(self.wave)
        return box

    # -- 载入 ---------------------------------------------------------------
    def load(self, path: str) -> None:
        self._path = path
        self.clip.setVisible(True)
        self.setCurrentIndex(1)
        self.name_label.setText(Path(path).name)
        self.meta_label.setText("读取中…")
        self.wave.set_waveform(None, 0.0, COLORS["accent"])
        self.wave.set_placeholder("读取波形…")
        QThreadPool.globalInstance().start(_LoadJob(path, self._sig))

    def _on_info(self, info) -> None:  # noqa: ANN001
        if info is None:
            self.meta_label.setText("读取失败")
            self.wave.set_placeholder("无法解析该文件")
            return
        size_mb = Path(info.path).stat().st_size / 1024 / 1024
        self.meta_label.setText(
            f"{audio_utils.format_time(info.duration)}  ·  {Path(info.path).suffix.lstrip('.').upper()}  ·  {size_mb:.1f} MB"
        )
        self.wave.set_waveform(info.peaks, info.duration, COLORS["accent"])

    def reset(self) -> None:
        self._path = None
        self.setCurrentIndex(0)

    @property
    def path(self) -> str | None:
        return self._path

    def set_playing(self, playing: bool) -> None:
        self.play_btn.setText("⏸" if playing else "▶")

    def set_position(self, seconds: float) -> None:
        self.wave.set_position(seconds)

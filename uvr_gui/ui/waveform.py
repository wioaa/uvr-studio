"""波形绘制控件：包络柱 + 播放头 + 点击定位。"""

from __future__ import annotations

import numpy as np
from PyQt6.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import QSizePolicy, QWidget

from .theme import COLORS


class WaveformWidget(QWidget):
    seek_requested = pyqtSignal(float)  # 秒

    def __init__(self, parent: QWidget | None = None, height: int = 74):
        super().__init__(parent)
        self._peaks: np.ndarray | None = None
        self._duration = 0.0
        self._position = 0.0
        self._color = QColor(COLORS["accent"])
        self._placeholder = "拖入音频文件"
        self._clickable = True
        self.setMinimumHeight(height)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    # -- 数据 ---------------------------------------------------------------
    def set_waveform(self, peaks: np.ndarray | None, duration: float, color: str | None = None) -> None:
        self._peaks = peaks
        self._duration = max(0.0, duration)
        if color:
            self._color = QColor(color)
        self.update()

    def set_position(self, seconds: float) -> None:
        if abs(seconds - self._position) < 0.008:
            return
        self._position = max(0.0, seconds)
        self.update()

    def set_placeholder(self, text: str) -> None:
        self._placeholder = text
        self.update()

    def set_clickable(self, on: bool) -> None:
        self._clickable = on
        self.setCursor(Qt.CursorShape.PointingHandCursor if on else Qt.CursorShape.ArrowCursor)

    # -- 交互 ---------------------------------------------------------------
    def _ratio_at(self, x: float) -> float:
        pad = 8
        w = max(1, self.width() - pad * 2)
        return min(1.0, max(0.0, (x - pad) / w))

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if self._clickable and self._duration > 0:
            self.seek_requested.emit(self._ratio_at(event.position().x()) * self._duration)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._clickable and self._duration > 0 and event.buttons() & Qt.MouseButton.LeftButton:
            self.seek_requested.emit(self._ratio_at(event.position().x()) * self._duration)

    # -- 绘制 ---------------------------------------------------------------
    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(COLORS["bg_alt"]))
        painter.drawRoundedRect(rect, 8, 8)

        if self._peaks is None or len(self._peaks) == 0:
            painter.setPen(QPen(QColor(COLORS["text_faint"])))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self._placeholder)
            return

        pad_x, pad_y = 8.0, 7.0
        width = max(1.0, rect.width() - pad_x * 2)
        height = max(1.0, rect.height() - pad_y * 2)
        center_y = rect.center().y()
        half = height / 2.0
        columns = int(width)

        # 把桶按像素列聚合，避免逐桶画几千根线
        idx = np.linspace(0, len(self._peaks), columns + 1).astype(np.int64)
        mins = np.minimum.reduceat(self._peaks[:, 0], np.clip(idx[:-1], 0, len(self._peaks) - 1))
        maxs = np.maximum.reduceat(self._peaks[:, 1], np.clip(idx[:-1], 0, len(self._peaks) - 1))

        played_x = pad_x + (self._position / self._duration) * width if self._duration else 0.0

        dim = QColor(self._color)
        dim.setAlpha(105)
        bright = QColor(self._color)

        # 未播放：暗色
        painter.setPen(QPen(dim, 1))
        for i in range(columns):
            x = pad_x + i
            if x >= played_x:
                self._draw_bar(painter, x, mins[i], maxs[i], center_y, half)

        # 已播放：高亮
        painter.save()
        painter.setClipRect(QRectF(rect.left(), rect.top(), max(0.0, played_x - rect.left()), rect.height()))
        painter.setPen(QPen(bright, 1))
        for i in range(columns):
            x = pad_x + i
            if x <= played_x:
                self._draw_bar(painter, x, mins[i], maxs[i], center_y, half)
        painter.restore()

        # 播放头
        if self._position > 0 or self._duration > 0:
            painter.setPen(QPen(QColor("#ffffff"), 1.2))
            painter.drawLine(QPointF(played_x, rect.top() + 4), QPointF(played_x, rect.bottom() - 4))

    @staticmethod
    def _draw_bar(painter: QPainter, x: float, lo: float, hi: float, center: float, half: float) -> None:
        top = center - max(0.6, min(1.0, hi) * half)
        bottom = center - max(-1.0, min(1.0, lo)) * half
        if bottom - top < 1.2:  # 静音段也留一条细线，视觉不断开
            bottom = top + 1.2
        path = QPainterPath()
        path.moveTo(x, top)
        path.lineTo(x, bottom)
        painter.drawPath(path)

"""分轨卡片：音轨名 + 波形 + 试听 + 导出。"""

from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import QObject, QRunnable, QThreadPool, Qt, pyqtSignal
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from ..core import audio as audio_utils
from .theme import STEM_COLORS
from .waveform import WaveformWidget

STEM_LABELS = {
    "vocals": "人声",
    "instrumental": "伴奏",
    "inst": "伴奏",
    "other": "其他",
    "drums": "鼓",
    "bass": "贝斯",
    "guitar": "吉他",
    "piano": "钢琴",
    "dry": "去混响",
    "noreverb": "无混响",
    "reverb": "混响",
    "no dry": "含混响",
    "kick": "底鼓",
    "snare": "军鼓",
    "toms": "通鼓",
    "hh": "踩镲",
    "ride": "叮叮镲",
    "crash": "吊镲",
    "male": "男声",
    "female": "女声",
    "crowd": "人潮",
    "no drum-bass": "无鼓贝斯",
    "drum-bass": "鼓与贝斯",
    "aspiration": "气声",
    "bleed": "串音",
}

_KIND_HINT = {"vocals": "人声", "instrumental": "伴奏", "inst": "伴奏"}

# 音轨排序：人声、伴奏最先，其余按常见程度
STEM_ORDER = {
    "vocals": 0, "vocal": 0,
    "instrumental": 1, "inst": 1,
    "karaoke": 1,
    "other": 2,
    "drums": 3, "bass": 4, "guitar": 5, "piano": 5,
}

# 固定配色：人声用主色，伴奏用绿色，其余按类型
STEM_COLOR_MAP = {
    "vocals": "#4d8dff",
    "vocal": "#4d8dff",
    "instrumental": "#31d0a0",
    "inst": "#31d0a0",
    "karaoke": "#31d0a0",
    "other": "#f0b429",
    "drums": "#f0564a",
    "bass": "#a06cff",
    "guitar": "#00c2d1",
    "piano": "#00c2d1",
}


def sort_stems(stems: list[str]) -> list[str]:
    """人声/伴奏排前面，未知音轨保持原顺序。"""
    return sorted(stems, key=lambda s: (STEM_ORDER.get(s.lower(), 99), stems.index(s)))


def color_for(stem: str, index: int) -> str:
    return STEM_COLOR_MAP.get(stem.lower(), STEM_COLORS[index % len(STEM_COLORS)])


class _WaveSignals(QObject):
    done = pyqtSignal(str, object, float)


class _WaveJob(QRunnable):
    def __init__(self, path: str, signals: _WaveSignals):
        super().__init__()
        self.path = path
        self.signals = signals

    def run(self) -> None:
        try:
            info = audio_utils.load_info(self.path)
            self.signals.done.emit(self.path, info.peaks, info.duration)
        except Exception:
            self.signals.done.emit(self.path, None, 0.0)


class StemCard(QFrame):
    play_requested = pyqtSignal(str)
    export_requested = pyqtSignal(str, str)

    def __init__(self, stem: str, path: Path, index: int, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("Card")
        self.stem = stem
        self.path = str(path)
        self.duration = 0.0

        color = color_for(stem, index)

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 8, 12, 9)
        root.setSpacing(6)

        head = QHBoxLayout()
        head.setSpacing(8)

        self.dot = QLabel("●")
        self.dot.setStyleSheet(f"color: {color}; font-size: 13px;")
        head.addWidget(self.dot)

        title = QLabel(STEM_LABELS.get(stem.lower(), stem.title()))
        title.setStyleSheet("font-weight: 600; font-size: 13px;")
        head.addWidget(title)

        self.sub = QLabel(stem)
        self.sub.setObjectName("Faint")
        head.addWidget(self.sub)

        head.addStretch(1)

        self.time_label = QLabel("--:--")
        self.time_label.setObjectName("Faint")
        head.addWidget(self.time_label)

        self.play_btn = QPushButton("▶")
        self.play_btn.setObjectName("IconBtn")
        self.play_btn.setToolTip("试听这一轨")
        self.play_btn.clicked.connect(lambda: self.play_requested.emit(self.path))
        head.addWidget(self.play_btn)

        self.export_btn = QPushButton("导出")
        self.export_btn.setObjectName("Tiny")
        self.export_btn.clicked.connect(lambda: self.export_requested.emit(self.path, self.stem))
        head.addWidget(self.export_btn)

        root.addLayout(head)

        self.wave = WaveformWidget(height=50)
        self.wave.set_placeholder("加载波形…")
        self.wave.set_waveform(None, 0.0, color)
        self.wave.seek_requested.connect(lambda _: None)  # 由主窗口接管
        root.addWidget(self.wave)

        self._signals = _WaveSignals(self)
        self._signals.done.connect(self._on_wave_ready)
        QThreadPool.globalInstance().start(_WaveJob(self.path, self._signals))

    def _on_wave_ready(self, path: str, peaks, duration: float) -> None:
        if path != self.path:
            return
        self.duration = duration
        self.wave.set_waveform(peaks, duration)
        self.wave.set_placeholder("无波形数据")
        self.time_label.setText(audio_utils.format_time(duration))

    def set_playing(self, playing: bool, active: bool) -> None:
        if active:
            self.play_btn.setText("⏸" if playing else "▶")
        else:
            self.play_btn.setText("▶")

    def set_position(self, seconds: float) -> None:
        self.wave.set_position(seconds)
        if self.duration:
            self.time_label.setText(
                f"{audio_utils.format_time(seconds)} / {audio_utils.format_time(self.duration)}"
            )

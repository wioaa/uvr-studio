"""音频试听播放器。

基于 sounddevice 的 OutputStream，回调线程里直接读 numpy 缓冲，
不经过 Qt，靠 QTimer 在主线程轮询播放位置。
"""

from __future__ import annotations

import threading

import numpy as np
from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from ..core import audio as audio_utils


class Player(QObject):
    position_changed = pyqtSignal(float)  # 秒
    state_changed = pyqtSignal(bool)  # True = 正在播放
    finished = pyqtSignal()

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._buffer: np.ndarray | None = None
        self._sr = 44100
        self._pos = 0
        self._lock = threading.Lock()
        self._stream = None
        self._playing = False
        self._source: str | None = None

        self._timer = QTimer(self)
        self._timer.setInterval(40)
        self._timer.timeout.connect(self._tick)

    # -- 属性 ---------------------------------------------------------------
    @property
    def duration(self) -> float:
        if self._buffer is None:
            return 0.0
        return len(self._buffer) / self._sr

    @property
    def is_playing(self) -> bool:
        return self._playing

    @property
    def source(self) -> str | None:
        return self._source

    def position(self) -> float:
        with self._lock:
            return self._pos / self._sr if self._sr else 0.0

    # -- 加载 ---------------------------------------------------------------
    def load(self, path: str) -> bool:
        """载入音频文件，保持原采样率以免变调。"""
        try:
            data, sr = audio_utils.decode(path, sample_rate=None, mono=False)
        except Exception:
            return False
        self.stop()
        with self._lock:
            self._buffer = np.ascontiguousarray(data, dtype=np.float32)
            self._sr = sr
            self._pos = 0
        self._source = path
        self.position_changed.emit(0.0)
        return True

    # -- 控制 ---------------------------------------------------------------
    def play(self, start: float | None = None) -> None:
        if self._buffer is None:
            return
        if start is not None:
            self.seek(start)
        if self._playing:
            return
        if self._pos >= len(self._buffer) - 1:
            self._pos = 0
        import sounddevice as sd

        try:
            if self._stream is None:
                self._stream = sd.OutputStream(
                    samplerate=self._sr,
                    channels=self._buffer.shape[1],
                    dtype="float32",
                    callback=self._callback,
                    latency="low",
                )
            self._stream.start()
        except Exception:
            self._stream = None
            return
        self._playing = True
        self._timer.start()
        self.state_changed.emit(True)

    def pause(self) -> None:
        if not self._playing:
            return
        self._playing = False
        self._timer.stop()
        try:
            if self._stream is not None:
                self._stream.stop()
        except Exception:
            pass
        self.state_changed.emit(False)

    def stop(self) -> None:
        was = self._playing
        self._playing = False
        self._timer.stop()
        try:
            if self._stream is not None:
                self._stream.stop()
                self._stream.close()
        except Exception:
            pass
        self._stream = None
        if was:
            self.state_changed.emit(False)

    def toggle(self) -> None:
        self.pause() if self._playing else self.play()

    def seek(self, seconds: float) -> None:
        if self._buffer is None:
            return
        frame = int(max(0.0, min(seconds, self.duration)) * self._sr)
        with self._lock:
            self._pos = frame
        self.position_changed.emit(self.position())

    def close(self) -> None:
        self.stop()
        with self._lock:
            self._buffer = None
            self._pos = 0

    # -- 内部 ---------------------------------------------------------------
    def _callback(self, outdata, frames, time_info, status) -> None:  # noqa: ANN001
        with self._lock:
            if self._buffer is None or not self._playing:
                outdata[:] = 0
                return
            end = self._pos + frames
            chunk = self._buffer[self._pos:end]
            n = len(chunk)
            if n:
                outdata[:n] = chunk
            if n < frames:
                outdata[n:] = 0
                self._pos = len(self._buffer)
            else:
                self._pos = end

    def _tick(self) -> None:
        if self._buffer is None:
            return
        pos = self.position()
        self.position_changed.emit(pos)
        if self._pos >= len(self._buffer):
            self.pause()
            self.finished.emit()

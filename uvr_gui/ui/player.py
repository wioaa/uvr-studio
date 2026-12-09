"""音频试听播放器。

基于 sounddevice 的 OutputStream，回调线程里直接读 numpy 缓冲，
不经过 Qt，靠 QTimer 在主线程轮询播放位置。

播放路径上的三处开销都挪走了：
  * 解码放到后台线程，点播放不再卡住界面；
  * 解过的音频按 (路径, mtime, 大小) 缓存，来回切轨不用反复读盘；
  * OutputStream 复用，同一采样率/声道数时不再每次重开音频设备。
"""

from __future__ import annotations

import os
import threading
from collections import OrderedDict

import numpy as np
from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from ..core import audio as audio_utils

# 缓存条数与总字节上限：多轨结果来回试听时够用，又不会把内存堆到失控。
_CACHE_LIMIT = 3
_CACHE_BYTES = 512 * 1024 * 1024


class Player(QObject):
    position_changed = pyqtSignal(float)  # 秒
    state_changed = pyqtSignal(bool)  # True = 正在播放
    finished = pyqtSignal()
    loading_changed = pyqtSignal(bool)  # True = 后台正在解码
    load_failed = pyqtSignal(str)  # 解码失败原因（给日志用）

    _loaded = pyqtSignal(int, str, object)  # generation, path, (key, 缓冲, 采样率)
    _failed = pyqtSignal(int, str, str)

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._buffer: np.ndarray | None = None
        self._sr = 44100
        self._pos = 0
        self._lock = threading.Lock()
        self._stream = None
        self._stream_sr = 0
        self._stream_ch = 0
        self._playing = False
        self._source: str | None = None

        self._cache: OrderedDict[tuple, tuple[np.ndarray, int]] = OrderedDict()
        self._generation = 0
        self._loading_path: str | None = None
        self._pending_play = False
        self._pending_seek: float | None = None

        self._loaded.connect(self._on_loaded)
        self._failed.connect(self._on_failed)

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
    def is_loading(self) -> bool:
        return self._loading_path is not None

    @property
    def source(self) -> str | None:
        return self._source

    def position(self) -> float:
        with self._lock:
            return self._pos / self._sr if self._sr else 0.0

    # -- 加载 ---------------------------------------------------------------
    def load(self, path: str) -> bool:
        """同步载入（保留给不关心卡顿的调用方）；界面用 load_async。"""
        try:
            data, sr = audio_utils.decode(path, sample_rate=None, mono=False)
        except Exception:
            return False
        self._cache_put(self._cache_key(path), data, sr)
        self._install(path, data, sr)
        return True

    def load_async(self, path: str) -> bool:
        """载入音频：命中缓存立即就绪，否则后台解码，界面不阻塞。"""
        path = str(path)
        if self._source == path and self._buffer is not None:
            return True

        key = self._cache_key(path)
        hit = self._cache_get(key)
        if hit is not None:
            self._generation += 1  # 作废还在跑的旧解码
            self._set_loading(None)
            self._pending_play = False
            self._pending_seek = None
            self._install(path, hit[0], hit[1])
            return True

        # 换轨时先把旧轨静音，别让上一首在解码期间继续响
        self._halt()
        self._generation += 1
        generation = self._generation
        self._pending_play = False
        self._pending_seek = None
        self._set_loading(path)
        threading.Thread(
            target=self._decode_worker,
            args=(path, key, generation),
            name="uvr-audio-decode",
            daemon=True,
        ).start()
        return True

    def _decode_worker(self, path: str, key: tuple, generation: int) -> None:
        try:
            data, sr = audio_utils.decode(path, sample_rate=None, mono=False)
        except Exception as exc:
            if generation == self._generation:
                try:
                    self._failed.emit(generation, path, str(exc))
                except RuntimeError:
                    pass  # 窗口已经关了
            return
        if generation != self._generation:
            return
        try:
            self._loaded.emit(generation, path, (key, data, sr))
        except RuntimeError:
            pass

    def _on_loaded(self, generation: int, path: str, payload: object) -> None:
        if generation != self._generation:
            return
        key, data, sr = payload  # type: ignore[misc]
        self._cache_put(key, data, sr)
        self._set_loading(None)
        pending_seek, pending_play = self._pending_seek, self._pending_play
        self._pending_seek, self._pending_play = None, False
        self._install(path, data, sr)
        if pending_seek is not None:
            self._seek_now(pending_seek)
        if pending_play:
            self.play()

    def _on_failed(self, generation: int, path: str, message: str) -> None:
        if generation != self._generation:
            return
        self._set_loading(None)
        self._pending_play = False
        self.load_failed.emit(f"{os.path.basename(path)}: {message}")

    def _install(self, path: str, data: np.ndarray, sr: int) -> None:
        self._halt()
        with self._lock:
            self._buffer = np.ascontiguousarray(data, dtype=np.float32)
            self._sr = int(sr)
            self._pos = 0
        self._source = path
        self.position_changed.emit(0.0)

    def _set_loading(self, path: str | None) -> None:
        if (path is None) == (self._loading_path is None):
            self._loading_path = path
            return
        self._loading_path = path
        self.loading_changed.emit(path is not None)

    # -- 控制 ---------------------------------------------------------------
    def play(self, start: float | None = None) -> None:
        if self._loading_path is not None:
            # 还在后台解码：记下意图，解码完自动接着播。
            # 注意此时 _buffer 可能还是上一轨的，绝不能先播旧轨。
            self._pending_play = True
            if start is not None:
                self._pending_seek = float(start)
            return
        if self._buffer is None:
            return
        if start is not None:
            self.seek(start)
        if self._playing:
            return
        if self._pos >= len(self._buffer) - 1:
            self._pos = 0
        if not self._ensure_stream(self._sr, self._buffer.shape[1]):
            return
        try:
            self._stream.start()
        except Exception:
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
        """停止播放但保留音频设备，下次播放省掉重开 OutputStream 的几十毫秒。"""
        self._halt()

    def toggle(self) -> None:
        self.pause() if self._playing else self.play()

    def seek(self, seconds: float) -> None:
        if self._buffer is None:
            if self._loading_path is not None:
                self._pending_seek = float(seconds)
            return
        self._seek_now(seconds)

    def _seek_now(self, seconds: float) -> None:
        if self._buffer is None:
            return
        frame = int(max(0.0, min(seconds, self.duration)) * self._sr)
        with self._lock:
            self._pos = frame
        self.position_changed.emit(self.position())

    def close(self) -> None:
        # 只靠 generation 作废旧解码。界面载入新文件时会先 close 再 load_async，
        # 若另设 _closing 标志，close 之后播放会永久失效。
        self._set_loading(None)
        self._pending_play = False
        self._pending_seek = None
        self._generation += 1
        self._halt()
        self._close_stream()
        with self._lock:
            self._buffer = None
            self._pos = 0
        self._cache.clear()

    # -- 内部 ---------------------------------------------------------------
    def _halt(self) -> None:
        was = self._playing
        self._playing = False
        self._timer.stop()
        try:
            if self._stream is not None:
                self._stream.stop()
        except Exception:
            pass
        if was:
            self.state_changed.emit(False)

    def _ensure_stream(self, sr: int, channels: int) -> bool:
        if (
            self._stream is not None
            and self._stream_sr == sr
            and self._stream_ch == channels
        ):
            return True
        self._close_stream()
        import sounddevice as sd

        try:
            self._stream = sd.OutputStream(
                samplerate=sr,
                channels=channels,
                dtype="float32",
                callback=self._callback,
                latency="low",
            )
        except Exception:
            self._stream = None
            return False
        self._stream_sr, self._stream_ch = sr, channels
        return True

    def _close_stream(self) -> None:
        try:
            if self._stream is not None:
                self._stream.stop()
                self._stream.close()
        except Exception:
            pass
        self._stream = None
        self._stream_sr = self._stream_ch = 0

    @staticmethod
    def _cache_key(path: str) -> tuple:
        p = str(path)
        try:
            st = os.stat(p)
            return p, st.st_mtime_ns, st.st_size
        except OSError:
            return p, 0, 0

    def _cache_get(self, key: tuple) -> tuple[np.ndarray, int] | None:
        hit = self._cache.get(key)
        if hit is None:
            return None
        self._cache.move_to_end(key)
        return hit

    def _cache_put(self, key: tuple, data: np.ndarray, sr: int) -> None:
        if key[1] == 0:  # stat 失败，缓存也没意义
            return
        self._cache[key] = (data, sr)
        self._cache.move_to_end(key)
        while len(self._cache) > _CACHE_LIMIT:
            self._cache.popitem(last=False)
        while self._cache_bytes() > _CACHE_BYTES and len(self._cache) > 1:
            self._cache.popitem(last=False)

    def _cache_bytes(self) -> int:
        return sum(int(buf.nbytes) for buf, _ in self._cache.values())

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



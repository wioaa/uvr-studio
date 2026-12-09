"""播放器回归测试（无界面）：后台解码、缓存命中、close 之后还能继续播。

这两条对应实测踩过的坑：
1) 界面载入新文件会先 player.close() 再 load_async —— close 之后播放不能失效；
2) 来回切轨必须命中缓存，否则每次点播放都要重新解码、还要卡一下界面。
"""

from __future__ import annotations

import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np  # noqa: E402
import pytest  # noqa: E402
import soundfile as sf  # noqa: E402

from PyQt6.QtWidgets import QApplication  # noqa: E402

from uvr_gui.ui.player import Player  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _wait(pred, timeout: float = 15.0) -> bool:
    app = QApplication.instance()
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        if pred():
            return True
        time.sleep(0.01)
    app.processEvents()
    return pred()


def _wav(tmp_path, name: str = "tone.wav", seconds: float = 1.0):
    sr = 44100
    t = np.arange(int(sr * seconds)) / sr
    data = np.stack([0.4 * np.sin(2 * np.pi * 220 * t)] * 2, axis=1).astype(np.float32)
    path = tmp_path / name
    sf.write(str(path), data, sr)
    return path, data


def test_playback_survives_close_then_load(app, tmp_path):
    path, _ = _wav(tmp_path)
    player = Player()
    player.close()  # 界面换文件时会先 close
    assert player.load_async(str(path))
    assert _wait(lambda: not player.is_loading)
    assert player.source == str(path)
    assert player.duration == pytest.approx(1.0, abs=0.01)


def test_switch_back_to_cached_track_is_instant(app, tmp_path):
    a, _ = _wav(tmp_path, "a.wav")
    b, _ = _wav(tmp_path, "b.wav")
    player = Player()
    assert player.load_async(str(a))
    assert _wait(lambda: not player.is_loading)
    assert player.load_async(str(b))
    assert _wait(lambda: not player.is_loading)

    started = time.perf_counter()
    assert player.load_async(str(a))
    assert time.perf_counter() - started < 0.05, "缓存命中不该再解码"
    assert player.source == str(a)


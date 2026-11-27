"""音频解码、波形峰值、试听播放。

只用 ffmpeg + numpy + sounddevice，不依赖 librosa 之类的重库。
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .bootstrap import ffmpeg_path

AUDIO_EXTS = {".wav", ".mp3", ".flac", ".m4a", ".aac", ".ogg", ".opus", ".wma", ".aiff", ".aif"}


@dataclass
class AudioInfo:
    path: Path
    duration: float
    sample_rate: int
    channels: int
    peaks: np.ndarray | None = None  # shape (buckets, 2) -> min/max
    rms: np.ndarray | None = None


def is_audio_file(path: str | Path) -> bool:
    return Path(path).suffix.lower() in AUDIO_EXTS


def _ffmpeg() -> str:
    exe = ffmpeg_path()
    if not exe:
        raise RuntimeError("找不到 ffmpeg，无法解码音频。请把 ffmpeg 加入 PATH 或安装 imageio-ffmpeg。")
    return exe


def probe_duration(path: str | Path) -> float:
    """用 ffmpeg -i 的输出解析时长，不自带 ffprobe 也能用。"""
    try:
        out = subprocess.run(
            [_ffmpeg(), "-hide_banner", "-i", str(path)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="ignore",
        )
        text = out.stderr or ""
        for line in text.splitlines():
            if "Duration:" in line:
                stamp = line.split("Duration:")[1].split(",")[0].strip()
                h, m, s = stamp.split(":")
                return int(h) * 3600 + int(m) * 60 + float(s)
    except Exception:
        pass
    return 0.0


def decode(path: str | Path, sample_rate: int | None = None, mono: bool = False) -> tuple[np.ndarray, int]:
    """解码成 float32 数组，形状 (frames, channels)。

    走 ffmpeg 管道，任何它能读的格式都支持（m4a/opus/wma 都行）。
    sample_rate 传 None 时保持文件原始采样率（播放时必须这样，否则会变调）。
    """
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"文件不存在：{path}")

    channels = 1 if mono else 2
    cmd = [
        _ffmpeg(), "-v", "error", "-nostdin",
        "-i", str(path),
        "-vn",
        "-f", "f32le", "-acodec", "pcm_f32le",
        "-ac", str(channels),
    ]
    if sample_rate:
        cmd += ["-ar", str(sample_rate)]
    cmd.append("-")

    proc = subprocess.run(cmd, capture_output=True)
    if proc.returncode != 0:
        msg = (proc.stderr or b"").decode("utf-8", "ignore").strip().splitlines()
        raise RuntimeError(f"解码失败：{msg[-1] if msg else '未知错误'}")
    data = np.frombuffer(proc.stdout, dtype=np.float32)
    if data.size == 0:
        raise RuntimeError("解码结果为空，文件可能损坏或没有音频流。")

    actual_sr = sample_rate or _probe_sample_rate(path) or 44100
    return data.reshape(-1, channels), actual_sr


# libsndfile（soundfile 的后端）读不了的常见压缩格式。
# audio-separator 内部用 soundfile / librosa 打开输入，遇到这些会抛
# LibsndfileError: Format not recognised，必须在送进模型前先用 ffmpeg 转码。
_UNREADABLE_EXTS = {".m4a", ".aac", ".wma", ".opus", ".mp4", ".m4v", ".mov", ".webm", ".3gp"}


def needs_transcode(path: str | Path) -> bool:
    """判断输入是否需要先转成 WAV 才能交给分离引擎。

    先看扩展名（这些格式 libsndfile 一律不认），再用 soundfile 实际探测一下，
    这样扩展名写着 .wav 但实际编码不被支持的文件也能兜住。
    """
    p = Path(path)
    if p.suffix.lower() in _UNREADABLE_EXTS:
        return True
    try:
        import soundfile as sf

        sf.info(str(p))
        return False
    except Exception:
        return True


# 上游解码器报「这个格式我读不了」时的常见说法。
# 靠它判断「是格式问题，不是模型/内存/参数问题」，从而决定要不要兜底转码。
_FORMAT_ERROR_HINTS = (
    "format not recognised",
    "format not recognized",
    "unknown format",
    "unsupported format",
    "no backend",             # audioread.exceptions.NoBackendError
    "no audio backend",       # audioread 实际文案：No audio backend is available.
    "could not be opened",
    "invalid data found",
    "error opening",          # soundfile: Error opening '...': ...
)


def is_format_error(exc: BaseException) -> bool:
    """异常是不是「格式解不了」。用于决定要不要退回 ffmpeg 转码重试。"""
    text = f"{exc.__class__.__name__}: {exc}".lower()
    return any(hint in text for hint in _FORMAT_ERROR_HINTS)


def transcode_to_wav(src: str | Path, dest: str | Path) -> Path:
    """用 ffmpeg 把任意可解码的音频转成 16-bit PCM WAV，保持原始采样率。"""
    src, dest = Path(src), Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        _ffmpeg(), "-y", "-v", "error", "-nostdin",
        "-i", str(src), "-vn", "-map", "0:a:0",
        "-c:a", "pcm_s16le", str(dest),
    ]
    proc = subprocess.run(cmd, capture_output=True)
    if proc.returncode != 0 or not dest.exists():
        msg = (proc.stderr or b"").decode("utf-8", "ignore").strip().splitlines()
        raise RuntimeError(f"转码 WAV 失败：{msg[-1] if msg else '未知错误'}")
    return dest


def _probe_sample_rate(path: str | Path) -> int | None:
    try:
        out = subprocess.run(
            [_ffmpeg(), "-hide_banner", "-i", str(path)],
            capture_output=True, text=True, encoding="utf-8", errors="ignore",
        )
        for line in (out.stderr or "").splitlines():
            if "Audio:" in line and "Hz" in line:
                frag = line.split("Hz")[0].split(",")[-1].strip()
                return int(frag)
    except Exception:
        pass
    return None


def compute_peaks(samples: np.ndarray, buckets: int = 1400) -> tuple[np.ndarray, np.ndarray]:
    """把波形压成 min/max 包络，画图时只需要几千个点。"""
    if samples.ndim > 1:
        samples = samples.mean(axis=1)
    if samples.size == 0:
        return np.zeros((0, 2), dtype=np.float32), np.zeros((0,), dtype=np.float32)

    buckets = max(1, min(buckets, samples.size))
    edges = np.linspace(0, samples.size, buckets + 1, dtype=np.int64)
    peaks = np.zeros((buckets, 2), dtype=np.float32)
    rms = np.zeros((buckets,), dtype=np.float32)
    for i in range(buckets):
        seg = samples[edges[i]: edges[i + 1]]
        if seg.size == 0:
            continue
        peaks[i, 0] = seg.min()
        peaks[i, 1] = seg.max()
        rms[i] = float(np.sqrt(np.mean(seg * seg)))
    return peaks, rms


def load_info(path: str | Path, buckets: int = 1400) -> AudioInfo:
    """读时长 + 波形包络，用于界面预览。"""
    duration = probe_duration(path)
    try:
        mono, sr = decode(path, sample_rate=16000, mono=True)
        peaks, rms = compute_peaks(mono[:, 0], buckets)
        if duration <= 0:
            duration = len(mono) / sr
        return AudioInfo(Path(path), duration, sr, 1, peaks, rms)
    except Exception:
        return AudioInfo(Path(path), duration, 0, 0, None, None)


def write_audio(path: str | Path, samples: np.ndarray, sample_rate: int, bitrate: str | None = None) -> Path:
    """写音频文件；靠扩展名决定编码，非 wav 交给 ffmpeg。"""
    import soundfile as sf

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    ext = path.suffix.lower()

    if ext in {".wav", ".flac", ".ogg", ".aiff", ".aif"}:
        sf.write(str(path), samples, sample_rate, subtype="PCM_16" if ext == ".wav" else None)
        return path

    # mp3 / m4a 等：先落临时 wav，再转码
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        tmp_wav = Path(tmp) / "src.wav"
        sf.write(str(tmp_wav), samples, sample_rate, subtype="FLOAT")
        cmd = [_ffmpeg(), "-y", "-v", "error", "-i", str(tmp_wav)]
        if ext == ".mp3":
            cmd += ["-codec:a", "libmp3lame", "-b:a", bitrate or "320k"]
        elif ext in {".m4a", ".aac"}:
            cmd += ["-codec:a", "aac", "-b:a", bitrate or "256k"]
        cmd.append(str(path))
        proc = subprocess.run(cmd, capture_output=True)
        if proc.returncode != 0:
            raise RuntimeError((proc.stderr or b"").decode("utf-8", "ignore").strip()[-300:])
    return path


def format_time(seconds: float) -> str:
    if seconds < 0 or not seconds:
        seconds = 0
    m, s = divmod(int(round(seconds)), 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"

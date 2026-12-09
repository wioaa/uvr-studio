"""音频解码、波形峰值、试听播放。

只用 ffmpeg + numpy + sounddevice，不依赖 librosa 之类的重库。

解码优先走 libsndfile（soundfile）：wav/flac/mp3/ogg/aiff 都能直接读，
不用起 ffmpeg 进程 —— 播放时每次点一下都拉一次 ffmpeg 既慢又会闪控制台窗口。
读不了的容器（m4a/aac/wma/opus）才回退到 ffmpeg。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np

from . import proc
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


def _soundfile():
    try:
        import soundfile as sf

        return sf
    except Exception:
        return None


def _soundfile_info(path: str | Path):
    """libsndfile 能直接打开的格式返回 (duration, sr, channels)，否则 None。"""
    sf = _soundfile()
    if sf is None:
        return None
    try:
        info = sf.info(str(path))
        if info.frames <= 0 or info.samplerate <= 0:
            return None
        return info.frames / info.samplerate, int(info.samplerate), int(info.channels)
    except Exception:
        return None


def _parse_ffmpeg_probe(text: str) -> tuple[float, int, int]:
    duration, sr, channels = 0.0, 0, 0
    for line in (text or "").splitlines():
        if "Duration:" in line and not duration:
            stamp = line.split("Duration:")[1].split(",")[0].strip()
            try:
                h, m, s = stamp.split(":")
                duration = int(h) * 3600 + int(m) * 60 + float(s)
            except Exception:
                pass
        elif "Audio:" in line and not sr:
            head = line.split("Audio:")[1]
            for part in head.split(","):
                frag = part.strip()
                if frag.endswith("Hz") and frag[:-2].strip().isdigit():
                    sr = int(frag[:-2].strip())
                    break
            low = head.lower()
            if "mono" in low:
                channels = 1
            elif "stereo" in low:
                channels = 2
    return duration, sr, channels


def probe_media(path: str | Path) -> tuple[float, int, int]:
    """读时长 / 采样率 / 声道数。能走 libsndfile 就不起进程。"""
    fast = _soundfile_info(path)
    if fast:
        return fast
    try:
        out = proc.run(
            [_ffmpeg(), "-hide_banner", "-i", str(path)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="ignore",
        )
        return _parse_ffmpeg_probe(out.stderr or "")
    except Exception:
        return 0.0, 0, 0


def probe_duration(path: str | Path) -> float:
    """解析音频时长。"""
    return probe_media(path)[0]


def _read_with_soundfile(
    path: str | Path, sample_rate: int | None, mono: bool
) -> tuple[np.ndarray, int] | None:
    """用 libsndfile 直接读；不适用时返回 None，交给 ffmpeg。"""
    sf = _soundfile()
    if sf is None:
        return None
    try:
        info = sf.info(str(path))
    except Exception:
        return None
    # 多声道要按 ffmpeg 的规则下混，干脆交给 ffmpeg，避免左右声道权重写错
    if int(info.channels) not in (1, 2):
        return None
    # soundfile 不做重采样；需要改采样率时仍走 ffmpeg
    if sample_rate and int(sample_rate) != int(info.samplerate):
        return None
    try:
        data, sr = sf.read(str(path), dtype="float32", always_2d=True)
    except Exception:
        return None
    if data.size == 0:
        return None
    if mono:
        data = data.mean(axis=1, keepdims=True)
    elif data.shape[1] == 1:
        data = np.repeat(data, 2, axis=1)
    return np.ascontiguousarray(data, dtype=np.float32), int(sr)


def decode(path: str | Path, sample_rate: int | None = None, mono: bool = False) -> tuple[np.ndarray, int]:
    """解码成 float32 数组，形状 (frames, channels)。

    优先 libsndfile（毫秒级、无子进程），m4a/opus/wma 等再走 ffmpeg 管道。
    sample_rate 传 None 时保持文件原始采样率（播放时必须这样，否则会变调）。
    """
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"文件不存在：{path}")

    fast = _read_with_soundfile(path, sample_rate, mono)
    if fast is not None:
        return fast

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

    out = proc.run(cmd, capture_output=True)
    if out.returncode != 0:
        msg = (out.stderr or b"").decode("utf-8", "ignore").strip().splitlines()
        raise RuntimeError(f"解码失败：{msg[-1] if msg else '未知错误'}")
    data = np.frombuffer(out.stdout, dtype=np.float32)
    if data.size == 0:
        raise RuntimeError("解码结果为空，文件可能损坏或没有音频流。")

    actual_sr = sample_rate or probe_media(path)[1] or 44100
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
    out = proc.run(cmd, capture_output=True)
    if out.returncode != 0 or not dest.exists():
        msg = (out.stderr or b"").decode("utf-8", "ignore").strip().splitlines()
        raise RuntimeError(f"转码 WAV 失败：{msg[-1] if msg else '未知错误'}")
    return dest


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


def _peaks_from_soundfile(
    path: str | Path, buckets: int
) -> tuple[float, int, np.ndarray, np.ndarray] | None:
    """流式读文件算包络：内存占用与文件长度无关，也不用起 ffmpeg。"""
    sf = _soundfile()
    if sf is None:
        return None
    try:
        info = sf.info(str(path))
    except Exception:
        return None
    frames = int(info.frames)
    sr = int(info.samplerate)
    if frames <= 0 or sr <= 0:
        return None
    duration = frames / sr
    buckets = max(1, min(buckets, frames))
    bucket_size = max(1, -(-frames // buckets))  # ceil，保证桶数不超过 buckets
    # 一次读若干个完整桶（blocksize 必须是桶宽的整数倍，否则桶边界会错位）。
    # 用 ~4M 样本封顶，几小时的播客也不会一次读进上百 MB。
    block_buckets = max(1, min(64, 4_194_304 // bucket_size))
    step = bucket_size * block_buckets

    peaks_parts: list[np.ndarray] = []
    rms_parts: list[np.ndarray] = []
    try:
        for block in sf.blocks(
            str(path), blocksize=step, dtype="float32", always_2d=True, overlap=0
        ):
            mono = block.mean(axis=1)
            rem = (-mono.size) % bucket_size
            if rem:
                mono = np.pad(mono, (0, rem))
            grid = mono.reshape(-1, bucket_size)
            peaks_parts.append(np.stack([grid.min(axis=1), grid.max(axis=1)], axis=1))
            rms_parts.append(np.sqrt(np.mean(grid * grid, axis=1)))
    except Exception:
        return None
    if not peaks_parts:
        return None
    peaks = np.concatenate(peaks_parts, axis=0).astype(np.float32)
    rms = np.concatenate(rms_parts).astype(np.float32)
    return duration, sr, peaks, rms


def load_info(path: str | Path, buckets: int = 1400) -> AudioInfo:
    """读时长 + 波形包络，用于界面预览。"""
    path = Path(path)
    fast = _peaks_from_soundfile(path, buckets)
    if fast is not None:
        duration, sr, peaks, rms = fast
        return AudioInfo(path, duration, sr, 1, peaks, rms)

    # m4a / opus / wma 等：一次探测拿元信息，再交给 ffmpeg 解码
    duration, _sr, _ch = probe_media(path)
    try:
        mono, sr = decode(path, sample_rate=16000, mono=True)
        peaks, rms = compute_peaks(mono[:, 0], buckets)
        if duration <= 0:
            duration = len(mono) / sr
        return AudioInfo(path, duration, sr, 1, peaks, rms)
    except Exception:
        return AudioInfo(path, duration, 0, 0, None, None)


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
        out = proc.run(cmd, capture_output=True)
        if out.returncode != 0:
            raise RuntimeError((out.stderr or b"").decode("utf-8", "ignore").strip()[-300:])
    return path


def format_time(seconds: float) -> str:
    if seconds < 0 or not seconds:
        seconds = 0
    m, s = divmod(int(round(seconds)), 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"

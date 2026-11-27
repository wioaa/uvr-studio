"""分离引擎：把 audio-separator 包成一个带真实进度回调的服务对象。

两个关键点：

1. audio-separator 本身不提供进度接口，但底层各架构都用 tqdm。
   这里在分离期间把 tqdm 换成子类，从 n/total 推真实百分比。
   Demucs 额外走 apply_model 的 set_progress_bar 回调，粒度更准。

2. 推理是 C 扩展，无法强行打断。取消做成协作式：推理中途只置标志，
   拿到结果后不再写文件、直接丢弃，界面显示「正在取消」。
"""

from __future__ import annotations

import logging
import os
import shutil
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .audio import AUDIO_EXTS, is_format_error, needs_transcode, transcode_to_wav
from .bootstrap import MODELS_DIR, OUTPUTS_DIR, ensure_ffmpeg, ffmpeg_path
from .downloads import install_download_mirrors
from .models import ModelInfo

ProgressCb = Callable[[float, str], None]
LogCb = Callable[[str, str], None]
CancelCb = Callable[[], bool]

# 进度分段：准备 / 载入模型 / 推理 / 写盘
P_PREPARE = 0.03
P_LOAD = 0.10
P_INFER_END = 0.92


def mdxc_overlap(fraction: float) -> int:
    """把界面上 0~1 的重叠比例，换算成 audio-separator 的 MDXC 份数。

    上游 mdxc_separator.demix 里写的是 `step = chunk_size // self.overlap`，
    注释也说明了 "MDXC overlap is the number of overlapping prediction windows"
    —— 它是**窗口份数**，不是 MDX / Demucs 那种 0~1 的比例。
    默认 None 时会回退到模型 yaml 里的 inference.num_overlap（bs_roformer 是 4）。

    直接传 0.25 会得到 step = 4 * chunk_size > chunk_size，
    `_roformer_chunk_starts` 第一行校验就抛
    ValueError: step must be greater than 0 and less than or equal to chunk_size
    —— 所有 Roformer 模型（含推荐列表第一位的 bs_roformer）全线不可用；
    MDX23C 走 else 分支时则是 hop_size > chunk_size，不报错但跳过大半音频。

    这里按 step = chunk_size * (1 - overlap) 反解份数，取整返回。
    于是滑块语义与 MDX / Demucs 对齐：0.75 → 4 份（= 官方推荐），
    0.5 → 2 份，0.9 → 10 份（更密更慢）。
    """
    f = max(0.0, min(0.9, float(fraction)))
    return max(1, round(1.0 / (1.0 - f)))

_DEVNULL = open(os.devnull, "w", encoding="utf-8")

_installed = False
_hook_error: str | None = None
_state: dict = {"progress": None, "span": (P_LOAD, P_INFER_END), "stage": "", "last": 0.0}


# --------------------------------------------------------------------------- #
# 进度钩子
# --------------------------------------------------------------------------- #
def _emit(fraction: float, stage: str | None = None) -> None:
    cb = _state.get("progress")
    if not cb:
        return
    lo, hi = _state["span"]
    pct = lo + (hi - lo) * max(0.0, min(1.0, fraction))
    # demucs 同时走 tqdm 和 set_progress_bar 两条路，取最大值保证进度不回退
    if pct <= _state.get("last", 0.0):
        return
    _state["last"] = pct
    try:
        cb(pct, stage or _state.get("stage", ""))
    except Exception:
        pass


def _install_progress_hooks() -> None:
    """把 tqdm 与 demucs 的进度回调接到引擎上。只需装一次。"""
    global _installed, _hook_error
    if _installed:
        return
    try:
        import tqdm as tqdm_mod
        real_tqdm = tqdm_mod.tqdm

        class HookedTqdm(real_tqdm):  # type: ignore[misc, valid-type]
            """静默版的 tqdm：不往控制台刷，但把进度报给引擎。"""

            def __init__(self, *args, **kwargs):
                kwargs.setdefault("file", _DEVNULL)
                kwargs.setdefault("leave", False)
                kwargs.setdefault("mininterval", 0.2)
                super().__init__(*args, **kwargs)
                self._uvr_hook = "tqdm"

            def update(self, n=1):  # noqa: D102
                result = super().update(n)
                try:
                    total = self.total or 0
                    if total:
                        _emit(min(1.0, self.n / total))
                except Exception:
                    pass
                return result

        # 各架构是 `from tqdm import tqdm`，要改各自模块命名空间里的名字
        from audio_separator.separator.architectures import (
            demucs_separator,
            mdx_separator,
            mdxc_separator,
            vr_separator,
        )

        for mod in (mdx_separator, mdxc_separator, vr_separator):
            mod.tqdm = HookedTqdm

        # demucs/apply.py 是 `import tqdm` 后调 tqdm.tqdm(...)
        tqdm_mod.tqdm = HookedTqdm

        # demucs 的 set_progress_bar 更精确：它已经算上了 bag/shift 的倍数
        orig_apply = demucs_separator.apply_model

        def patched_apply(*args, **kwargs):
            if kwargs.get("set_progress_bar") is None:

                def _cb(base, delta):
                    _emit(min(1.0, base + delta))

                kwargs["set_progress_bar"] = _cb
            return orig_apply(*args, **kwargs)

        patched_apply._uvr_patched = True  # type: ignore[attr-defined]
        demucs_separator.apply_model = patched_apply

        _installed = True
    except Exception as exc:
        # 钩子装不上不影响分离，只是没有细粒度进度。
        # 但要留下原因 —— 打包版缺 hiddenimport 时就是这里静默失败的，
        # 表现是进度条卡在 10% 一直不动，排查时没有任何线索。
        _hook_error = f"{exc.__class__.__name__}: {exc}"
        _installed = True


def progress_hooks_ok() -> tuple[bool, str | None]:
    """细粒度进度是否可用，供诊断/日志使用。"""
    _install_progress_hooks()
    return _hook_error is None, _hook_error


def _reset_demucs_counter() -> None:
    try:
        from audio_separator.separator.uvr_lib_v5.demucs import apply as demucs_apply

        demucs_apply.progress_bar_num = 0
    except Exception:
        pass


# --------------------------------------------------------------------------- #
# 日志桥接
# --------------------------------------------------------------------------- #
# audio-separator 会打一堆逐文件写入的琐碎日志，界面上没必要展示
_NOISY_PREFIXES = (
    "Writing output with",
    "Using pydub for writing",
    "Clearing input audio file paths",
    "Audio duration is",
    "Input audio subtype",
    "Detected input bit depth",
    "Processing file:",
    "Starting separation process for",
)


class _LogBridge(logging.Handler):
    def __init__(self, cb: LogCb | None):
        super().__init__(level=logging.INFO)
        self.cb = cb

    def emit(self, record: logging.LogRecord) -> None:
        if not self.cb:
            return
        try:
            message = record.getMessage()
            if message.startswith(_NOISY_PREFIXES):
                return
            self.cb(record.levelname, message)
        except Exception:
            pass


# --------------------------------------------------------------------------- #
# 数据模型
# --------------------------------------------------------------------------- #
@dataclass
class RunParams:
    models: list[ModelInfo]
    output_format: str = "WAV"
    # Demucs
    demucs_segment: str | int = "Default"
    demucs_shifts: int = 1
    demucs_overlap: float = 0.25
    demucs_segments_enabled: bool = True
    # MDX-Net
    mdx_segment_size: int = 256
    mdx_overlap: float = 0.25
    mdx_hop_length: int = 1024
    mdx_batch_size: int = 1
    mdx_denoise: bool = False
    # MDX23C / Roformer
    mdxc_segment_size: int = 256
    mdxc_override_segment: bool = False
    mdxc_batch_size: int = 1
    mdxc_overlap: float = 0.75  # 0.75 = 模型自带的 num_overlap 4 份
    mdxc_pitch_shift: int = 0
    # VR
    vr_aggression: int = 5
    vr_window_size: int = 512
    vr_batch_size: int = 1
    vr_tta: bool = False
    vr_post_process: bool = False
    vr_post_threshold: float = 0.2
    vr_high_end: bool = False
    # 集成
    ensemble_algorithm: str = "avg_wave"
    sample_rate: int = 44100
    normalization: float = 0.9


@dataclass
class RunResult:
    outputs: list[Path] = field(default_factory=list)
    stems: dict[str, Path] = field(default_factory=dict)
    elapsed: float = 0.0
    cancelled: bool = False
    model_label: str = ""


class Cancelled(Exception):
    """协作式取消。"""


# --------------------------------------------------------------------------- #
# 引擎
# --------------------------------------------------------------------------- #
class Engine:
    def __init__(
        self,
        model_dir: Path | str = MODELS_DIR,
        output_dir: Path | str = OUTPUTS_DIR,
        log_cb: LogCb | None = None,
    ):
        self.model_dir = Path(model_dir)
        self.output_dir = Path(output_dir)
        self.log_cb = log_cb
        self.model_dir.mkdir(parents=True, exist_ok=True)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self._last_log: list[str] = []

    # -- 内部 ---------------------------------------------------------------
    def _log(self, level: str, msg: str) -> None:
        self._last_log.append(f"[{level}] {msg}")
        if self.log_cb:
            try:
                self.log_cb(level, msg)
            except Exception:
                pass

    def _build_separator(self, params: RunParams, out_dir: Path | None = None):
        from audio_separator.separator import Separator

        kwargs = dict(
            model_file_dir=str(self.model_dir),
            output_dir=str(out_dir or self.output_dir),
            output_format=params.output_format.upper(),
            sample_rate=params.sample_rate,
            normalization_threshold=params.normalization,
            log_level=logging.INFO,
            demucs_params={
                "segment_size": params.demucs_segment,
                "shifts": params.demucs_shifts,
                "overlap": params.demucs_overlap,
                "segments_enabled": params.demucs_segments_enabled,
            },
            mdx_params={
                "hop_length": params.mdx_hop_length,
                "segment_size": params.mdx_segment_size,
                "overlap": params.mdx_overlap,
                "batch_size": params.mdx_batch_size,
                "enable_denoise": params.mdx_denoise,
            },
            mdxc_params={
                "segment_size": params.mdxc_segment_size,
                "override_model_segment_size": params.mdxc_override_segment,
                "batch_size": params.mdxc_batch_size,
                # 注意：不能直传，见 mdxc_overlap() 的说明
                "overlap": mdxc_overlap(params.mdxc_overlap),
                "pitch_shift": params.mdxc_pitch_shift,
            },
            vr_params={
                "batch_size": params.vr_batch_size,
                "window_size": params.vr_window_size,
                "aggression": params.vr_aggression,
                "enable_tta": params.vr_tta,
                "enable_post_process": params.vr_post_process,
                "post_process_threshold": params.vr_post_threshold,
                "high_end_process": params.vr_high_end,
            },
        )
        if len(params.models) > 1:
            kwargs["ensemble_algorithm"] = params.ensemble_algorithm

        sep = Separator(**kwargs)
        # 每次运行都会新建 Engine，旧的 handler 必须摘掉，否则日志会重复输出
        logger = logging.getLogger("audio_separator")
        for handler in list(logger.handlers):
            if isinstance(handler, _LogBridge):
                logger.removeHandler(handler)
        logger.addHandler(_LogBridge(self.log_cb))
        return sep

    @staticmethod
    def _stem_of(path: Path, model: ModelInfo) -> str:
        """从输出文件名推断它属于哪条音轨。"""
        low = path.name.lower()
        for stem in sorted(model.stems, key=len, reverse=True):
            if stem and stem.lower() in low:
                return stem
        for guess in ("vocals", "instrumental", "other", "drums", "bass", "inst"):
            if guess in low:
                return guess
        return path.stem

    # -- 对外 ---------------------------------------------------------------
    def run(
        self,
        input_path: str | Path,
        params: RunParams,
        progress: ProgressCb | None = None,
        cancel: CancelCb | None = None,
    ) -> RunResult:
        if not params.models:
            raise ValueError("没有选择模型")

        ensure_ffmpeg()
        _install_progress_hooks()
        _hooks_ok, _hooks_err = progress_hooks_ok()
        if not _hooks_ok:
            self._log("WARN", f"细粒度进度装不上（{_hooks_err}），进度条只在阶段切换时更新")
        install_download_mirrors()

        input_path = Path(input_path)
        started = time.time()
        result = RunResult(model_label=params.models[0].short)

        _state["progress"] = progress
        _state["stage"] = "准备中"
        _state["last"] = 0.0
        if progress:
            progress(0.01, "准备中")

        # 每次运行单独一个输出目录，方便对比不同模型的结果
        tag = input_path.stem[:40]
        model_tag = "_".join(m.short for m in params.models) if len(params.models) <= 2 else "ensemble"
        safe = "".join(c for c in f"{tag}_{model_tag}" if c not in r'\/:*?"<>|').strip()
        out_dir = self.output_dir / safe
        out_dir.mkdir(parents=True, exist_ok=True)
        # 记下旧结果：本次成功写出后才清理，这样中途取消不会把上一次的成果删掉
        old_files = {p for p in out_dir.iterdir() if p.is_file()}

        if progress:
            progress(P_PREPARE, "载入模型")

        _state["stage"] = "载入模型"
        _state["span"] = (P_PREPARE, P_LOAD)
        _reset_demucs_counter()

        sep = self._build_separator(params, out_dir)
        try:
            if len(params.models) == 1:
                sep.load_model(params.models[0].filename)
            else:
                sep.load_model([m.filename for m in params.models])
        except Exception as exc:
            self._log("ERROR", f"模型加载失败：{exc}")
            raise

        if cancel and cancel():
            raise Cancelled()

        if progress:
            progress(P_LOAD, "分离中")

        _state["stage"] = "分离中"
        _state["span"] = (P_LOAD, P_INFER_END)
        _reset_demucs_counter()

        # audio-separator 内部用 soundfile / librosa 打开输入，M4A/AAC/WMA/OPUS
        # 这些格式 libsndfile 一律 "Format not recognised"。先用内置 ffmpeg
        # 转成临时 WAV 再送进模型；输出目录名仍用原始文件名，用户看不出差别。
        #
        # 两道保险：① 送进模型前按扩展名 + soundfile 探测预判；
        # ② 万一预判漏了（上游报格式错），catch 住再强制转码重试一次。
        # 只靠 ① 的话，任何探测器认错的情况都会直接把这个格式判死。
        decode_dir: Path | None = None
        work_path = input_path

        def _decode_to_temp_wav() -> None:
            """把输入转成临时 WAV，并让 work_path 指向它。失败时还原状态。"""
            nonlocal decode_dir, work_path
            decode_dir = Path(tempfile.mkdtemp(prefix="uvr_decode_"))
            work_path = decode_dir / f"{input_path.stem}.wav"
            if progress:
                progress(P_LOAD, "转码为 WAV")
            try:
                transcode_to_wav(input_path, work_path)
            except Exception:
                shutil.rmtree(decode_dir, ignore_errors=True)
                decode_dir, work_path = None, input_path
                raise

        if needs_transcode(input_path):
            try:
                _decode_to_temp_wav()
            except Exception as exc:
                self._log("ERROR", f"输入转码失败：{exc}")
                if not ffmpeg_path():
                    self._log(
                        "ERROR",
                        "内置 ffmpeg 找不到，这类格式必须先转成 WAV 才能分离；"
                        "安装包可能不完整，请重新解压或改用 WAV/FLAC。",
                    )
                raise
            self._log("INFO", f"输入 {input_path.suffix} 需转码，已转成临时 WAV")

        outputs: list[Path] = []
        try:
            try:
                raw = sep.separate(str(work_path))
            except Exception as exc:
                if work_path == input_path and is_format_error(exc):
                    # 预判说「能读」，上游实际读不了：退回 ffmpeg 转码再试一次，
                    # 不因为一次误判就让用户放弃这个文件。
                    self._log("WARN", f"引擎无法直接解码（{exc}），改用 ffmpeg 转码后重试")
                    _decode_to_temp_wav()
                    self._log("INFO", f"输入 {input_path.suffix} 需转码，已转成临时 WAV")
                    raw = sep.separate(str(work_path))
                else:
                    raise
        except Exception as exc:
            self._log("ERROR", f"分离失败：{exc}")
            if is_format_error(exc):
                self._log(
                    "ERROR",
                    "这个音频格式解不开：ffmpeg 转码后仍然失败。"
                    "请先转成 WAV 或 FLAC 再试，或确认文件没有损坏。",
                )
            raise
        finally:
            _state["progress"] = None
            if decode_dir is not None:
                shutil.rmtree(decode_dir, ignore_errors=True)

        if cancel and cancel():
            result.cancelled = True
            result.elapsed = time.time() - started
            self._log("WARN", "已取消，本次结果丢弃")
            return result

        _state["progress"] = progress
        _state["stage"] = "写入文件"
        _state["span"] = (P_INFER_END, 1.0)
        if progress:
            progress(P_INFER_END, "写入文件")

        # separate() 的返回值有时是相对 cwd 的文件名、有时是空列表，不可靠。
        # 输出的 output_dir 已经指向本次运行目录，直接扫目录拿结果。
        #
        # 「哪些是这次产出的」不能靠「路径不在运行前的快照里」判断：同名文件被
        # 覆盖写时路径没变，会被当成旧文件漏掉，表现就是「明明 4 轨只显示 3 轨」。
        # 改成看修改时间。以 "." 开头的是上游 pydub 的写盘临时文件
        # （.xxx_(Vocals)_htdemucs.wav.ab12cd.wav），不能算成一条音轨。
        def _scan(only_new: bool) -> list[Path]:
            found: list[Path] = []
            for p in out_dir.iterdir():
                if not p.is_file() or p.suffix.lower() not in AUDIO_EXTS:
                    continue
                if p.name.startswith("."):
                    continue
                if only_new:
                    try:
                        if p.stat().st_mtime < started - 1:
                            continue
                    except OSError:
                        continue
                found.append(p)
            return sorted(found)

        # 上一轮写盘中断会留下点开头的半成品，删掉，免得越积越多
        for junk in out_dir.iterdir():
            if junk.is_file() and junk.name.startswith(".") and junk.suffix.lower() == ".wav":
                try:
                    junk.unlink()
                except OSError:
                    pass

        raw_paths = _scan(only_new=True)
        if not raw_paths:
            # 模型可能直接覆盖了同名文件，这时旧文件就是新结果
            raw_paths = _scan(only_new=False)
        if not raw_paths:
            self._log("WARN", "分离结束但没有找到输出文件")

        for src in raw_paths:
            if not src.exists():
                continue
            stem = self._stem_of(src, params.models[0])
            dest = out_dir / f"{stem}{Path(src).suffix}"
            try:
                if src.resolve() != dest.resolve():
                    shutil.move(str(src), str(dest))
            except Exception:
                dest = src
            outputs.append(dest)
            result.stems[stem] = dest

        # 本次没再产出的旧音轨（换了模型导致轨数变化时）才删掉
        keep = {p.resolve() for p in outputs}
        for old in old_files:
            if old.suffix.lower() in AUDIO_EXTS and old.resolve() not in keep:
                try:
                    old.unlink()
                except OSError:
                    pass

        result.outputs = list(dict.fromkeys(outputs))  # 去重并保序
        result.elapsed = time.time() - started

        if progress:
            progress(1.0, "完成")
        self._log("INFO", f"完成，用时 {result.elapsed:.1f}s，输出 {len(outputs)} 个文件")
        return result

    def cached_models(self) -> list[str]:
        return sorted(p.name for p in self.model_dir.glob("*") if p.is_file())

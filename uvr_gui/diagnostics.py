"""自检：确认打包后的运行时环境是否完整。

给两个用途：
  1. 打包验证 —— 免开界面就能确认 ffmpeg / 模型清单 / torch / Qt 都在
  2. 用户排障 —— 出问题时跑一次，把 logs/selftest.txt 发过来

命令行：
    UVR Studio.exe --selftest            结果写到 logs/selftest.txt
    UVR Studio.exe --selftest --shot     额外截一张界面图（验证渲染）
"""

from __future__ import annotations

import sys
import traceback
from pathlib import Path


def _line(ok: bool, name: str, detail: str = "") -> str:
    mark = "[ OK ]" if ok else "[FAIL]"
    return f"{mark} {name}" + (f"  {detail}" if detail else "")


def _warn(name: str, detail: str = "") -> str:
    """参考项：不通过不代表程序有问题，也不计入失败数。"""
    return f"[WARN] {name}" + (f"  {detail}" if detail else "")


def collect(runtime: dict) -> list[str]:
    """逐项检查，任何一项失败都不中断后续检查。"""
    out: list[str] = []
    out.append(f"frozen      : {runtime.get('frozen')}")
    out.append(f"app_dir     : {runtime.get('project_root')}")
    out.append(f"executable  : {sys.executable}")
    out.append(f"python      : {sys.version.split()[0]}")
    out.append("")

    # ffmpeg
    ff = runtime.get("ffmpeg")
    out.append(_line(bool(ff), "ffmpeg", str(ff or "未找到")))

    # pydub 写盘：audio-separator 输出分轨就靠它，是打包后最容易崩的一环。
    # 只报 returncode 看不出原因，所以失败时把 converter 与命令一起写出来。
    try:
        from .core.bootstrap import LOG_DIR

        from pydub import AudioSegment

        seg = AudioSegment.silent(duration=200, frame_rate=44100)
        probe = LOG_DIR / "selftest_pydub.wav"
        seg.export(str(probe), format="wav")
        size = probe.stat().st_size
        probe.unlink(missing_ok=True)
        out.append(_line(size > 44, "pydub 写盘", f"{size}B · converter={AudioSegment.converter}"))
    except Exception as exc:
        detail = str(exc).replace("\n", " ")[:300]
        out.append(_line(False, "pydub 写盘", f"{exc.__class__.__name__}: {detail}"))

    # 模型清单
    try:
        from .core.models import load_models, SNAPSHOT, CACHE

        models = load_models()
        out.append(
            _line(bool(models), "模型清单",
                  f"{len(models)} 个 · snapshot={SNAPSHOT.exists()} cache={CACHE.exists()}")
        )
        if models:
            archs: dict[str, int] = {}
            for m in models:
                archs[m.arch] = archs.get(m.arch, 0) + 1
            out.append("       分布: " + ", ".join(f"{k}={v}" for k, v in archs.items()))
    except Exception as exc:
        out.append(_line(False, "模型清单", f"{exc.__class__.__name__}: {exc}"))

    # torch
    try:
        import torch

        out.append(_line(True, "torch", f"{torch.__version__} cuda={torch.cuda.is_available()}"))
        if torch.cuda.is_available():
            out.append(f"       设备: {torch.cuda.get_device_name(0)}")
    except Exception as exc:
        out.append(_line(False, "torch", f"{exc.__class__.__name__}: {exc}"))

    # GPU 状态与 CUDA 运行时（按需下载的那套）
    try:
        from .core import gpu

        info = gpu.describe()
        g = info["gpu"]
        if g.get("present"):
            out.append(_line(bool(g.get("ok")), "显卡",
                             f"{g.get('name')} {g.get('memory_mb')}MB 驱动{g.get('driver')} "
                             f"→ {g.get('series') or '-'}"))
            if not g.get("ok"):
                out.append(f"       {g.get('reason')}")
        else:
            # 没显卡是正常情况，不算失败项
            out.append(f"[ -- ] 显卡  {g.get('reason', '未检测到')}（CPU 模式，不影响使用）")

        out.append(f"       CUDA运行时: 已装={info['installed']} 版本={info['version'] or '-'} "
                   f"体积={info['size_mb']:.0f}MB 后端={info['backend']}")
        if runtime.get("gpu"):
            out.append(f"       启动激活: {runtime['gpu'].get('backend')} —— {runtime['gpu'].get('reason')}")
    except Exception as exc:
        out.append(_line(False, "GPU 状态", f"{exc.__class__.__name__}: {exc}"))

    # audio-separator + 四个架构模块（动态导入，最容易在打包后丢）
    try:
        from audio_separator.separator import Separator  # noqa: F401

        out.append(_line(True, "audio_separator"))
    except Exception as exc:
        out.append(_line(False, "audio_separator", f"{exc.__class__.__name__}: {exc}"))

    for mod in ("demucs_separator", "mdx_separator", "mdxc_separator", "vr_separator"):
        name = f"audio_separator.separator.architectures.{mod}"
        try:
            __import__(name)
            out.append(_line(True, f"架构模块 {mod}"))
        except Exception as exc:
            out.append(_line(False, f"架构模块 {mod}", f"{exc.__class__.__name__}: {exc}"))

    # Qt
    try:
        from PyQt6.QtCore import QT_VERSION_STR

        from PyQt6.QtWidgets import QApplication  # noqa: F401
        from PyQt6.QtGui import QFontDatabase

        out.append(_line(True, "PyQt6", f"Qt {QT_VERSION_STR}"))
        fams = QFontDatabase.families()
        cjk = [f for f in fams if any(k in f for k in ("YaHei", "SimHei", "Noto", "Hei"))]
        out.append(_line(bool(cjk), "中文字体", f"{len(fams)} 个字体, 候选: {cjk[:3]}"))
    except Exception as exc:
        out.append(_line(False, "PyQt6", f"{exc.__class__.__name__}: {exc}"))

    # 播放后端
    try:
        import sounddevice as sd

        out.append(_line(True, "sounddevice", f"{len(sd.query_devices())} 个设备"))
    except Exception as exc:
        out.append(_line(False, "sounddevice", f"{exc.__class__.__name__}: {exc}"))

    # 下载链路：ssl 证书、镜像补丁、实际连通性
    try:
        import certifi

        pem = Path(certifi.where())
        out.append(_line(pem.exists(), "certifi", f"{pem} ({pem.stat().st_size if pem.exists() else 0} B)"))
    except Exception as exc:
        out.append(_line(False, "certifi", f"{exc.__class__.__name__}: {exc}"))

    try:
        from .core.downloads import install_download_mirrors

        out.append(_line(install_download_mirrors(), "镜像补丁"))
    except Exception as exc:
        out.append(_line(False, "镜像补丁", f"{exc.__class__.__name__}: {exc}"))

    # 网络只作参考：镜像站时通时不通，下载时本来就会自动换源，
    # 这里判 FAIL 会让用户误以为程序坏了。
    for name, url in (
        ("网络 ghproxy", "https://ghproxy.net/https://github.com/TRvlvr/model_repo/releases/download/all_public_uvr_models/htdemucs.yaml"),
        ("网络 fbaipublic", "https://dl.fbaipublicfiles.com/demucs/hybrid_transformer/955717e8-8726e21a.th"),
    ):
        try:
            import urllib.request

            req = urllib.request.Request(url, method="HEAD",
                                         headers={"User-Agent": "uvr-studio-selftest"})
            with urllib.request.urlopen(req, timeout=20) as resp:
                out.append(_line(True, name, f"HTTP {resp.status}"))
        except Exception as exc:
            out.append(_warn(name, f"{exc.__class__.__name__}，下载时会自动换源"))

    return out


def separate_test(audio: str, model_file: str = "htdemucs.yaml") -> int:
    """用打包后的环境真跑一次分离 —— 验证 torch / 模型下载 / 推理 / 输出全链路。"""
    import time

    from .core.bootstrap import LOG_DIR
    from .core.engine import Engine, RunParams
    from .core.models import load_models

    logs: list[str] = []
    report: list[str] = []

    def flush(ok: bool) -> None:
        """GUI 模式下 print 是废的，结果一律落盘，否则失败了什么都看不到。"""
        text = "\n".join(report + ["", "---- 日志 ----"] + logs)
        print(text)
        try:
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            (LOG_DIR / "separate-test.txt").write_text(text, encoding="utf-8")
        except Exception:
            pass

    def on_log(level: str, msg: str) -> None:
        logs.append(f"{level}: {msg}")
        print(f"  {level} {msg}")

    def on_progress(pct: float, stage: str) -> None:
        if int(pct * 100) % 10 == 0:
            print(f"  {pct * 100:5.1f}% {stage}")

    try:
        models = load_models()
        target = next((m for m in models if m.filename == model_file), None)
        if target is None:
            report.append(f"找不到模型 {model_file}（清单里共 {len(models)} 个）")
            flush(False)
            return 1

        report.append(f"音频：{audio}")
        report.append(f"模型：{target.title}")
        report.append(f"模型目录：{target.is_downloaded}")

        t0 = time.time()
        engine = Engine(log_cb=on_log)
        result = engine.run(audio, RunParams(models=[target], demucs_shifts=1),
                            progress=on_progress)
        elapsed = time.time() - t0

        report.append(f"用时：{elapsed:.1f} 秒")
        report.append(f"输出 {len(result.stems)} 轨：")
        for stem, path in result.stems.items():
            size = path.stat().st_size / 1024 / 1024 if path.exists() else 0
            report.append(f"  {stem:10} {size:6.2f} MB  {path.name}")
        flush(bool(result.stems))
        return 0 if result.stems else 1

    except Exception:
        report.append("分离异常：")
        report.append(traceback.format_exc())
        flush(False)
        return 1


def run(runtime: dict, shot: str | None = None) -> int:
    """跑自检；给了 shot 路径就再截一张界面图。"""
    from .core.bootstrap import LOG_DIR

    # QFontDatabase 之类需要 QApplication 实例，先建一个（不显示窗口）
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication(sys.argv)

    lines: list[str] = []
    try:
        lines = collect(runtime)
    except Exception:
        lines = ["自检本身崩了：", traceback.format_exc()]

    failed = sum(1 for x in lines if x.startswith("[FAIL]"))
    lines.append("")
    lines.append(f"结论：{'全部通过' if failed == 0 else f'{failed} 项失败'}")

    text = "\n".join(lines)
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        (LOG_DIR / "selftest.txt").write_text(text, encoding="utf-8")
    except Exception:
        pass
    print(text)

    if shot:
        return _screenshot(app, shot)
    return 0 if failed == 0 else 2


def _screenshot(app, path: str) -> int:
    """启动完整界面，几秒后截图退出 —— 用来验证打包版的渲染是否正常。"""
    from PyQt6.QtCore import QTimer

    from .ui.main_window import MainWindow

    win = MainWindow()
    win.resize(1400, 900)
    win.show()

    target = Path(path)

    def grab() -> None:
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            ok = win.grab().save(str(target))
            print(f"截图{'成功' if ok else '失败'}: {target}")
        except Exception:
            print(traceback.format_exc())
        app.quit()

    # 留时间给设备探测 / 模型清单的后台线程跑完
    QTimer.singleShot(6000, grab)
    return app.exec()

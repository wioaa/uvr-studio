"""运行时引导：定位项目路径、准备 ffmpeg。

必须在导入 audio_separator 之前调用 prepare_runtime()，
否则 Separator 构造时会因为找不到 ffmpeg 而抛 FileNotFoundError。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

# uvr_gui/core/bootstrap.py -> uvr_gui -> 项目根
PROJECT_ROOT = Path(__file__).resolve().parents[2]

# 打包后 __file__ 落在 PyInstaller 的临时/内部目录里，不能用来定位用户数据，
# 否则模型下到临时目录、输出文件退出即丢。所以这里全部走 app_dir() / resource_dir()。
FROZEN = bool(getattr(sys, "frozen", False))


def app_dir() -> Path:
    """用户数据根目录：打包后是 exe 所在目录，源码运行时是项目根。

    models / outputs / logs / .cache 都放这里，卸载时用户自己带来的模型不会丢。
    """
    if FROZEN:
        return Path(sys.executable).resolve().parent
    return PROJECT_ROOT


def resource_dir() -> Path:
    """只读资源根目录（内置 models.json 等）。

    onefile/onedir 打包后资源在 sys._MEIPASS（onedir 下是 _internal），
    源码运行时就是项目根。
    """
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass)
    return PROJECT_ROOT


BIN_DIR = app_dir() / "bin"
MODELS_DIR = app_dir() / "models"
OUTPUTS_DIR = app_dir() / "outputs"
LOG_DIR = app_dir() / "logs"
ASSETS_DIR = resource_dir() / "uvr_gui" / "assets"

_FFMPEG_PATH: str | None = None


def _probe(exe: str) -> bool:
    try:
        subprocess.run(
            [exe, "-version"],
            capture_output=True,
            check=True,
            timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return True
    except Exception:
        return False


def _prepend_path(folder: Path) -> None:
    current = os.environ.get("PATH", "")
    if str(folder) not in current.split(os.pathsep):
        os.environ["PATH"] = str(folder) + os.pathsep + current


def ensure_ffmpeg() -> str | None:
    """保证 PATH 里有可用的 ffmpeg。

    优先级：
      1. 程序目录下的 bin/ffmpeg.exe（打包后的正式位置 / 源码里的自备二进制）
      2. 只读资源里的 bin/ffmpeg.exe（onefile 解包出来的）
      3. 系统 PATH 里已有的 ffmpeg

    自带排第一不是洁癖：pydub 是按 PATH 找 ffmpeg 的，如果系统里还有一个
    版本不同或残缺的 ffmpeg，就会出现「读能读、写出来崩」这种极难定位的
    问题。同一个二进制读和写，才谈得上行为一致。
    """
    global _FFMPEG_PATH

    if _FFMPEG_PATH and Path(_FFMPEG_PATH).exists():
        return _FFMPEG_PATH

    name = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"

    for folder in (BIN_DIR, resource_dir() / "bin"):
        candidate = folder / name
        if candidate.exists() and _probe(str(candidate)):
            _prepend_path(folder)
            _FFMPEG_PATH = str(candidate)
            return str(candidate)

    exe = shutil.which("ffmpeg")
    if exe and _probe(exe):
        _prepend_path(Path(exe).parent)
        _FFMPEG_PATH = exe
        return exe

    # 都没有，从 imageio-ffmpeg 取（源码运行时常见）
    target = BIN_DIR / name
    try:
        BIN_DIR.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            import imageio_ffmpeg

            src = Path(imageio_ffmpeg.get_ffmpeg_exe())
            if not src.exists():
                return None
            try:
                os.link(src, target)  # 同卷硬链接，不额外占空间
            except OSError:
                shutil.copy2(src, target)
        if target.exists() and _probe(str(target)):
            _prepend_path(BIN_DIR)
            _FFMPEG_PATH = str(target)
            return str(target)
    except Exception:
        return None
    return None


def prepare_runtime() -> dict:
    """准备运行环境，返回一份自检信息供界面展示。"""
    for d in (MODELS_DIR, OUTPUTS_DIR, LOG_DIR):
        d.mkdir(parents=True, exist_ok=True)

    ffmpeg = ensure_ffmpeg()
    _harden_pydub(ffmpeg)
    icon = ASSETS_DIR / ("app.ico" if os.name == "nt" else "app.png")
    splash = ASSETS_DIR / "splash.png"
    return {
        "project_root": str(app_dir()),
        "frozen": FROZEN,
        "ffmpeg": ffmpeg,
        "icon": str(icon) if icon.exists() else None,
        "splash": str(splash) if splash.exists() else None,
    }


class _SubprocessShim:
    """只给 pydub 用的 subprocess 替身：Windows 下统一加 CREATE_NO_WINDOW。"""

    PIPE = subprocess.PIPE
    STDOUT = subprocess.STDOUT
    DEVNULL = subprocess.DEVNULL

    @staticmethod
    def Popen(cmd, **kwargs):  # noqa: ANN001, ANN003
        if os.name == "nt":
            kwargs.setdefault("creationflags", 0x08000000)  # CREATE_NO_WINDOW
        return subprocess.Popen(cmd, **kwargs)


def _harden_pydub(ffmpeg: str | None) -> None:
    """把 pydub 的 ffmpeg 固定成绝对路径，并让它的子进程不弹控制台。

    audio-separator 写分轨文件走 pydub：`AudioSegment.export()` → 系统命令
    `ffmpeg`。这里有两个只在打包版才暴露的坑：
      ① converter 是按 PATH 解析的字符串，可能落到另一个版本的 ffmpeg 上；
      ② 打包出来的是无控制台进程（runw），子进程的控制台处理方式和源码运行不同。
    两个坑的症状都是「音频读得进、分轨写不出来」，只回一个 returncode。
    """
    if not ffmpeg:
        return
    try:
        import pydub.audio_segment as pas
        from pydub import AudioSegment

        AudioSegment.converter = ffmpeg
        if not getattr(pas, "_uvr_hardened", False):
            # 换掉 audio_segment 里对 subprocess 模块的引用，而不是改
            # subprocess.Popen 本身 —— 那是全局对象，改了会影响整个进程。
            pas.subprocess = _SubprocessShim  # type: ignore[assignment]
            pas._uvr_hardened = True
    except Exception:
        pass


def ffmpeg_path() -> str | None:
    return _FFMPEG_PATH or ensure_ffmpeg()

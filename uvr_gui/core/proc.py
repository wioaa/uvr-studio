"""启动子进程时的 Windows 细节：从无控制台的 GUI 进程里别再弹出黑框。

PyInstaller 的 windowed 版（console=False）没有控制台，任何 `subprocess` 拉起的
命令行程序（ffmpeg、cmd、python 子进程……）都会**新建一个控制台窗口**闪一下。
源码运行时因为父进程本身有控制台，看不出这个问题 —— 这是只有打包版才暴露的坑。

本项目所有自己调 ffmpeg 的地方都走 `run()/popen()`，参数统一；第三方库
（pydub）另有 bootstrap 里的 shim 兜底，不去改全局的 ``subprocess.Popen``。
"""

from __future__ import annotations

import subprocess
import sys

IS_WINDOWS = sys.platform == "win32"

# 直接写数值，免得 import ctypes/win32 常量
_CREATE_NO_WINDOW = 0x08000000
_CREATE_NEW_CONSOLE = 0x00000010
_STARTF_USESHOWWINDOW = 0x00000001
_SW_HIDE = 0


def startupinfo():  # noqa: ANN201
    """隐藏窗口的 STARTUPINFO；非 Windows 返回 None。"""
    if not IS_WINDOWS:
        return None
    info = subprocess.STARTUPINFO()
    info.dwFlags |= _STARTF_USESHOWWINDOW
    info.wShowWindow = _SW_HIDE
    return info


def popen_kwargs() -> dict:
    """给 Popen/run 用的「不弹窗」参数；调用方已显式指定的不覆盖。"""
    if not IS_WINDOWS:
        return {}
    return {"creationflags": _CREATE_NO_WINDOW, "startupinfo": startupinfo()}


def _apply(kwargs: dict) -> dict:
    for key, value in popen_kwargs().items():
        if key == "creationflags":
            flags = int(kwargs.get(key) or 0)
            # 调用方明确要新控制台时尊重它（正常音频路径不会出现）
            if flags & _CREATE_NEW_CONSOLE:
                continue
            kwargs[key] = flags | _CREATE_NO_WINDOW
        else:
            kwargs.setdefault(key, value)
    return kwargs


def run(cmd, **kwargs):  # noqa: ANN001, ANN003, ANN201
    return subprocess.run(cmd, **_apply(kwargs))


def popen(cmd, **kwargs):  # noqa: ANN001, ANN003, ANN201
    return subprocess.Popen(cmd, **_apply(kwargs))


def check_output(cmd, **kwargs):  # noqa: ANN001, ANN003, ANN201
    return subprocess.check_output(cmd, **_apply(kwargs))

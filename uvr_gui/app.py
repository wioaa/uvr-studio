"""程序入口。

启动顺序有讲究，别随手调整：

    1. prepare_runtime()  —— ffmpeg 与 pydub 必须在任何音频库之前就位
    2. gpu.activate()     —— CUDA 版 torch 必须在 `import torch` 之前插进 sys.path
    3. PyQt / 主窗口      —— 尽量晚，让启动画面多覆盖一会儿空窗

启动开销的大头不在 Python 代码里：PyInstaller 的 bootloader 要把 python313.dll、
Qt6*.dll、几百个 .pyd 从磁盘读进来，机械盘冷启动时光这一段就十几秒。
能在 Python 侧做的两件事都做了：
  * 启动路径上不导入 torch / audio_separator（见 main_window 的两个注释）
  * PyQt 一就绪就挂启动画面，把「建窗口」那 1~2 秒也盖住
并把真实耗时写进 logs/boot.log，出问题时有据可查。
"""

from __future__ import annotations

import sys
import time

_START = time.time()


# --------------------------------------------------------------------------- #
# 启动耗时
# --------------------------------------------------------------------------- #
def _process_age() -> float:
    """进程从被创建到现在活了多少秒（含 bootloader 与杀软扫描），失败返回 -1。

    Python 侧拿不到进程创建之前的耗时，但这恰恰是用户感受到的「卡」——
    双击到窗口出现之间的那一段黑屏。用 GetProcessTimes 反推进程诞生时刻。
    """
    if sys.platform != "win32":
        return -1.0
    try:
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        # 必须显式声明：默认 restype 是 c_int，64 位下 GetCurrentProcess 的伪句柄
        # 会被截断成 -1，GetProcessTimes 直接返回 False（踩过，表现为恒为 -1s）。
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        k32.GetProcessTimes.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(wintypes.FILETIME),
            ctypes.POINTER(wintypes.FILETIME),
            ctypes.POINTER(wintypes.FILETIME),
            ctypes.POINTER(wintypes.FILETIME),
        ]
        k32.GetProcessTimes.restype = wintypes.BOOL

        created = wintypes.FILETIME()
        exited = wintypes.FILETIME()
        kernel = wintypes.FILETIME()
        user = wintypes.FILETIME()
        if not k32.GetProcessTimes(
            k32.GetCurrentProcess(),
            ctypes.byref(created),
            ctypes.byref(exited),
            ctypes.byref(kernel),
            ctypes.byref(user),
        ):
            return -1.0
        ticks = (created.dwHighDateTime << 32) | created.dwLowDateTime
        # FILETIME：1601-01-01 起的 100ns 计数
        return time.time() - (ticks / 1e7 - 11644473600)
    except Exception:
        return -1.0


def _mark_boot() -> None:
    """把「双击 → 窗口可见」的真实耗时追加到 logs/boot.log。

    只留最近 200 行：用户说「启动慢」时先看这行数字，而不是靠猜。
    """
    age = _process_age()
    try:
        from .core.bootstrap import LOG_DIR

        LOG_DIR.mkdir(parents=True, exist_ok=True)
        path = LOG_DIR / "boot.log"
        if path.exists() and path.stat().st_size > 64 * 1024:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[-200:]
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        with path.open("a", encoding="utf-8") as f:
            frozen = "打包版" if getattr(sys, "frozen", False) else "源码"
            f.write(
                f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {frozen}  "
                f"窗口可见 {age:.2f}s  Python 侧 {time.time() - _START:.2f}s\n"
            )
    except Exception:
        pass


# --------------------------------------------------------------------------- #
# 主流程
# --------------------------------------------------------------------------- #
def main() -> int:
    # 必须在导入任何音频相关模块之前准备好 ffmpeg
    from .core.bootstrap import prepare_runtime

    runtime = prepare_runtime()

    # 也是在这里切到 CUDA 版的 torch：audio-separator 一被导入就会 import torch，
    # 之后再改 sys.path 已经来不及了。
    from .core import gpu

    runtime["gpu"] = gpu.activate()

    # 诊断模式：不进主界面，只检查环境（打包验证 / 用户排障用）
    if "--selftest" in sys.argv:
        from . import diagnostics

        shot = None
        if "--shot" in sys.argv:
            i = sys.argv.index("--shot")
            shot = sys.argv[i + 1] if len(sys.argv) > i + 1 else "shot.png"
        return diagnostics.run(runtime, shot)

    # 分离链路测试：直接用命令行跑一次真实分离（验证打包版的推理是否正常）
    if "--separate-test" in sys.argv:
        from . import diagnostics

        i = sys.argv.index("--separate-test")
        audio = sys.argv[i + 1] if len(sys.argv) > i + 1 else ""
        if not audio or not __import__("pathlib").Path(audio).exists():
            return 1
        # 可选：指定模型，方便验证 Roformer / MDX 等非默认架构
        model = "htdemucs.yaml"
        if "--model" in sys.argv:
            j = sys.argv.index("--model")
            model = sys.argv[j + 1] if len(sys.argv) > j + 1 else model
        return diagnostics.separate_test(audio, model)

    from PyQt6.QtCore import Qt
    from PyQt6.QtGui import QColor, QIcon, QPixmap
    from PyQt6.QtWidgets import QApplication, QSplashScreen

    from .ui.main_window import MainWindow

    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    app.setApplicationName("UVR Studio")
    app.setApplicationDisplayName("UVR Studio")

    icon_path = runtime.get("icon")
    if icon_path:
        app.setWindowIcon(QIcon(icon_path))

    # 启动画面：这是最早能出画面的位置（再往前就只有 bootloader 的黑屏了）。
    # 建主窗口要 1~2 秒，机械盘上更久；光看一个空桌面会以为没点开。
    splash = None
    art = runtime.get("splash")
    if art:
        pix = QPixmap(art)
        if not pix.isNull():
            splash = QSplashScreen(pix, Qt.WindowType.WindowStaysOnTopHint)
            splash.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
            splash.show()
            splash.showMessage(
                "  正在准备界面…",
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom,
                QColor("#8b94a7"),
            )
            # 建窗口是同步的，不主动让 Qt 画一帧的话画面要等到最后才出来
            app.processEvents()

    window = MainWindow()
    window.show()

    _mark_boot()
    if splash is not None:
        # finish() 会等主窗口真正显示出来再关掉启动画面，避免中间闪桌面
        splash.finish(window)

    return app.exec()


if __name__ == "__main__":
    sys.exit(main())


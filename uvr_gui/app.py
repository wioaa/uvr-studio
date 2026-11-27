"""程序入口。"""

from __future__ import annotations

import sys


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
    from PyQt6.QtGui import QIcon
    from PyQt6.QtWidgets import QApplication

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

    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())

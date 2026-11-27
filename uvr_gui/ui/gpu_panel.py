"""GPU 加速状态卡：显示当前后端，按需下载 CUDA 运行时。

CUDA 版 torch 有 2GB，不适合塞进安装包，所以做成这里的一个按钮 ——
点一下才开始下载，装完重启生效。
"""

from __future__ import annotations

import threading

from PyQt6.QtCore import QObject, QThread, pyqtSignal, pyqtSlot
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..core import gpu
from .theme import COLORS


class InstallWorker(QObject):
    """后台下载 + 解压。2GB 的活不能放主线程。"""

    progress = pyqtSignal(str, int, int)
    finished = pyqtSignal(dict)
    failed = pyqtSignal(str)

    def __init__(self, packages: list[dict] | None = None) -> None:
        super().__init__()
        self.packages = packages
        self.cancel_event = threading.Event()

    @pyqtSlot()
    def run(self) -> None:
        try:
            result = gpu.install(
                progress=lambda stage, done, total: self.progress.emit(stage, done, total),
                packages=self.packages,
            )
            self.finished.emit(result)
        except Exception as exc:
            self.failed.emit(f"{type(exc).__name__}: {exc}")


class GpuPanel(QFrame):
    """一行状态 + 一个按钮，需要时才展开进度条。"""

    changed = pyqtSignal()
    log = pyqtSignal(str, str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Panel")
        self._thread: QThread | None = None
        self._worker: InstallWorker | None = None
        self._busy = False

        root = QVBoxLayout(self)
        root.setContentsMargins(11, 9, 11, 10)
        root.setSpacing(7)

        top = QHBoxLayout()
        top.setSpacing(7)

        self.dot = QLabel("\u25cf")
        self.dot.setStyleSheet(f"color: {COLORS['text_faint']}; font-size: 11px;")
        top.addWidget(self.dot)

        self.title = QLabel("检测中…")
        self.title.setStyleSheet(f"color: {COLORS['text']}; font-size: 13px;")
        top.addWidget(self.title)
        top.addStretch(1)

        self.btn = QPushButton("启用")
        self.btn.setObjectName("Tiny")
        self.btn.clicked.connect(self._on_action)
        top.addWidget(self.btn)
        root.addLayout(top)

        self.hint = QLabel("")
        self.hint.setObjectName("Faint")
        self.hint.setWordWrap(True)
        root.addWidget(self.hint)

        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setValue(0)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(4)
        self.bar.setVisible(False)
        root.addWidget(self.bar)

        self.refresh()

    # -- 状态 ---------------------------------------------------------------
    def refresh(self) -> None:
        info = gpu.describe()
        g = info["gpu"]

        self.bar.setVisible(False)
        self.btn.setEnabled(True)

        if not g.get("present"):
            self.dot.setStyleSheet(f"color: {COLORS['text_faint']}; font-size: 11px;")
            self.title.setText("CPU")
            self.hint.setText("未检测到 NVIDIA 显卡，分离会使用 CPU（较慢）")
            self.btn.setVisible(False)
            return

        name = g.get("name", "NVIDIA GPU")
        if not g.get("ok"):
            self.dot.setStyleSheet(f"color: {COLORS['amber']}; font-size: 11px;")
            self.title.setText("CPU · 驱动过旧")
            self.hint.setText(g.get("reason", ""))
            self.btn.setVisible(False)
            return

        self.btn.setVisible(True)

        if info["installed"]:
            backend = info["backend"]
            if backend == "cuda":
                self.dot.setStyleSheet(f"color: {COLORS['green']}; font-size: 11px;")
                self.title.setText(f"GPU 加速 · {name}")
                self.hint.setText(
                    f"CUDA 运行时 {info['version']} · {info['size_mb'] / 1024:.1f} GB"
                )
            else:
                self.dot.setStyleSheet(f"color: {COLORS['amber']}; font-size: 11px;")
                self.title.setText("CPU · 已装加速，重启生效")
                self.hint.setText("CUDA 运行时已就位，下次启动程序时自动启用")
            self.btn.setText("卸载")
        elif not info["enabled"]:
            self.dot.setStyleSheet(f"color: {COLORS['text_faint']}; font-size: 11px;")
            self.title.setText("CPU")
            self.hint.setText(f"检测到 {name}，但加速已在设置里关闭")
        else:
            self.dot.setStyleSheet(f"color: {COLORS['amber']}; font-size: 11px;")
            self.title.setText("CPU · 可启用加速")
            self.hint.setText(
                f"检测到 {name}，下载约 1.9 GB 的 CUDA 运行时即可加速。\n"
                "走国内镜像，装完重启程序生效"
            )
            self.btn.setText("启用加速")

    # -- 操作 ---------------------------------------------------------------
    def _on_action(self) -> None:
        if self._busy:
            return
        if gpu.runtime_installed():
            self._uninstall()
        else:
            self._install()

    def _install(self) -> None:
        ans = QMessageBox.question(
            self,
            "下载 CUDA 运行时",
            "将下载 PyTorch 的 CUDA 版本（约 1.9 GB，走国内镜像）。\n\n"
            "下载期间可以继续用 CPU 分离，但关闭程序会中断下载。\n"
            "确定现在开始？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return

        # 先在主线程解析出具体包，失败能立刻反馈，不用等线程起来
        try:
            self.log.emit("INFO", "正在查询 CUDA 运行时版本…")
            packages = gpu.resolve_packages()
        except Exception as exc:
            QMessageBox.warning(self, "查询失败", f"{exc}")
            self.log.emit("ERROR", f"查询 CUDA 运行时失败：{exc}")
            return

        desc = " / ".join(f"{p['package']} {p['version']}" for p in packages)
        self.log.emit("INFO", f"开始下载 {desc}")

        self._busy = True
        self.btn.setEnabled(False)
        self.btn.setText("下载中…")
        self.bar.setValue(0)
        self.bar.setVisible(True)
        self.title.setText("准备中…")

        self._thread = QThread()
        self._worker = InstallWorker(packages)  # 必须存引用，否则被 GC
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.progress.connect(self._on_progress)
        self._worker.finished.connect(self._on_installed)
        self._worker.failed.connect(self._on_failed)
        self._worker.finished.connect(self._thread.quit)
        self._worker.failed.connect(self._thread.quit)
        self._thread.start()

    def _on_progress(self, stage: str, done: int, total: int) -> None:
        self.title.setText(stage)
        if total > 0:
            self.bar.setValue(min(1000, int(done * 1000 / total)))
            mb = f"{done / 1048576:.0f} / {total / 1048576:.0f} MB"
            if stage.startswith("下载"):
                self.hint.setText(mb)
            else:
                self.hint.setText(f"{done} / {total} 个文件")
        else:
            self.bar.setValue(0)

    def _on_installed(self, result: dict) -> None:
        self._busy = False
        self.bar.setVisible(False)
        versions = " / ".join(f"{k} {v}" for k, v in result.get("versions", {}).items())
        self.log.emit("INFO", f"CUDA 运行时安装完成：{versions}（{result.get('size_mb', 0):.0f} MB）")
        self.refresh()
        self.changed.emit()
        QMessageBox.information(
            self,
            "安装完成",
            f"{versions} 已就位。\n\n重启程序后会自动使用 GPU 加速。",
        )

    def _on_failed(self, message: str) -> None:
        self._busy = False
        self.bar.setVisible(False)
        self.log.emit("ERROR", f"CUDA 运行时安装失败：{message}")
        self.refresh()
        QMessageBox.warning(
            self,
            "安装失败",
            f"{message}\n\n已下载的部分会保留，重试时不会重新下载。",
        )

    def _uninstall(self) -> None:
        ans = QMessageBox.question(
            self,
            "卸载 CUDA 运行时",
            "会删除已下载的 CUDA 版 PyTorch，释放约 6 GB 空间。\n"
            "重启后回到 CPU 模式。确定？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        if not gpu.uninstall():
            QMessageBox.information(self, "无法卸载", "加速正在使用中，请关闭程序后手动删除 runtime 目录。")
            return
        self.log.emit("INFO", "CUDA 运行时已删除")
        self.refresh()
        self.changed.emit()

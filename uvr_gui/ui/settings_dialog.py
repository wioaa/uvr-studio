"""设置对话框：下载源（模型源头 + 镜像源）。

两个下拉各带一个自定义档位。改完点「保存」立刻生效 —— 下载逻辑每次都会重新读配置，
不用重启。顺手给了个「测试连通性」：拿一个真实模型文件只拉 2KB，
这样自定义地址填错能当场看出来，而不是等下次分离时才卡在下载上。
"""

from __future__ import annotations

from PyQt6.QtCore import QObject, QThread, Qt, pyqtSignal, pyqtSlot
from PyQt6.QtWidgets import (
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..core import sources
from .theme import COLORS, build_qss


def _probe_label(url: str) -> str:
    """HF 镜像的两个仓库同域名，光写域名会看成重复项，带上仓库属主区分。"""
    host = sources.host_of(url) or url[:30]
    if "/resolve/main/" in url:
        segments = url.split("/resolve/main/")[0].rstrip("/").split("/")
        if len(segments) >= 2 and segments[-2]:
            return f"{host}/{segments[-2]}"
    return host


class _ProbeWorker(QObject):
    done = pyqtSignal(object)

    def __init__(self, cfg: sources.Sources):
        super().__init__()
        self.cfg = cfg

    @pyqtSlot()
    def run(self) -> None:
        from ..core.downloads import probe_sources

        try:
            self.done.emit(probe_sources(self.cfg))
        except Exception as exc:  # 探测本身不该把界面搞崩
            self.done.emit([("", False, str(exc))])


class SettingsDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("设置")
        self.setObjectName("Root")  # 复用主窗口的底色，否则对话框是系统白底
        self.setFixedWidth(680)
        self.setStyleSheet(build_qss())

        self._probe_thread: QThread | None = None
        self._probe_worker: _ProbeWorker | None = None

        cfg = sources.current()
        self._build_ui(cfg)

    # -- 构建 ---------------------------------------------------------------
    def _build_ui(self, cfg: sources.Sources) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(22, 18, 22, 18)
        outer.setSpacing(12)

        title = QLabel("设置")
        title.setObjectName("Title")
        outer.addWidget(title)

        section = QLabel("下载源")
        section.setObjectName("SectionTitle")
        outer.addWidget(section)

        intro = QLabel(
            "UVR 的模型权重放在 GitHub Releases，国内直连常被重置。"
            "这里决定「先去哪儿拿」（模型源头）和「不通时走哪条加速通道」（镜像源）。"
            "首次使用某个模型时才会下载，改完对下一次下载立刻生效。"
        )
        intro.setWordWrap(True)
        intro.setObjectName("Muted")
        outer.addWidget(intro)

        card = QFrame()
        card.setObjectName("Card")
        inner = QVBoxLayout(card)
        inner.setContentsMargins(14, 12, 14, 12)
        inner.setSpacing(8)

        self.origin_box, self.origin_sample, self.origin_edit = self._source_row(
            inner, "模型源头", sources.ORIGIN_OPTIONS, cfg.origin, cfg.origin_custom
        )
        line = QFrame()
        line.setFrameShape(QFrame.Shape.HLine)
        line.setStyleSheet(f"color: {COLORS['border']};")
        inner.addWidget(line)
        self.mirror_box, self.mirror_sample, self.mirror_edit = self._source_row(
            inner, "镜像源", sources.MIRROR_OPTIONS, cfg.mirror, cfg.mirror_custom
        )

        outer.addWidget(card)

        hint = QLabel(sources.CUSTOM_HINT)
        hint.setWordWrap(True)
        hint.setObjectName("Faint")
        outer.addWidget(hint)

        self.result = QPlainTextEdit()
        self.result.setObjectName("Log")
        self.result.setReadOnly(True)
        self.result.setFixedHeight(104)
        self.result.setVisible(False)
        outer.addWidget(self.result)

        self.note = QLabel("")
        self.note.setObjectName("Faint")
        self.note.setWordWrap(True)
        outer.addWidget(self.note)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.test_btn = QPushButton("测试连通性")
        self.test_btn.setObjectName("Ghost")
        self.test_btn.clicked.connect(self._test)
        row.addWidget(self.test_btn)
        row.addStretch(1)

        reset = QPushButton("恢复默认")
        reset.setObjectName("Ghost")
        reset.clicked.connect(self._reset)
        row.addWidget(reset)

        cancel = QPushButton("取消")
        cancel.clicked.connect(self.reject)
        row.addWidget(cancel)

        save = QPushButton("保存")
        save.setObjectName("Primary")
        save.clicked.connect(self._save)
        row.addWidget(save)
        outer.addLayout(row)

    def _source_row(
        self,
        layout: QVBoxLayout,
        title: str,
        options: tuple[sources.Option, ...],
        key: str,
        custom: str,
    ):
        head = QHBoxLayout()
        head.setSpacing(10)
        label = QLabel(title)
        label.setFixedWidth(76)
        head.addWidget(label)

        box = QComboBox()
        for opt in options:
            box.addItem(opt.name, opt.key)
            box.setItemData(box.count() - 1, opt.detail, Qt.ItemDataRole.ToolTipRole)
        index = max(0, [o.key for o in options].index(key) if key in [o.key for o in options] else 0)
        box.setCurrentIndex(index)
        box.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        head.addWidget(box, 1)
        layout.addLayout(head)

        sample = QLabel("")
        sample.setObjectName("Faint")
        sample.setWordWrap(True)
        sample.setContentsMargins(86, 0, 0, 0)
        sample.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        sample.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(sample)

        edit = QLineEdit(custom)
        edit.setPlaceholderText("https://…  留空则只用预置档位")
        edit_row = QHBoxLayout()
        edit_row.setContentsMargins(0, 0, 0, 0)
        edit_row.addSpacing(86)  # 和上面的下拉框左对齐
        edit_row.addWidget(edit, 1)
        layout.addLayout(edit_row)

        def sync() -> None:
            opt = next((o for o in options if o.key == box.currentData()), options[0])
            sample.setText(opt.sample or opt.detail)
            is_custom = opt.key == "custom"
            edit.setVisible(is_custom)

        box.currentIndexChanged.connect(lambda _i: sync())
        sync()
        return box, sample, edit

    # -- 交互 ---------------------------------------------------------------
    def _pending(self) -> sources.Sources:
        return sources.Sources(
            origin=str(self.origin_box.currentData() or "auto"),
            origin_custom=self.origin_edit.text().strip(),
            mirror=str(self.mirror_box.currentData() or "auto"),
            mirror_custom=self.mirror_edit.text().strip(),
        )

    def _validate(self, cfg: sources.Sources) -> str:
        if cfg.origin == "custom" and not cfg.origin_custom:
            return "选了「模型源头 · 自定义」但没填地址。"
        if cfg.mirror == "custom" and not cfg.mirror_custom:
            return "选了「镜像源 · 自定义」但没填地址。"
        for label, value in (
            ("模型源头", cfg.origin_custom),
            ("镜像源", cfg.mirror_custom),
        ):
            if value and not value.startswith(("http://", "https://")):
                return f"{label}的自定义地址要以 http:// 或 https:// 开头。"
        return ""

    def _reset(self) -> None:
        default = sources.Sources()
        for box, key in (
            (self.origin_box, default.origin),
            (self.mirror_box, default.mirror),
        ):
            i = box.findData(key)
            if i >= 0:
                box.setCurrentIndex(i)
        self.origin_edit.setText("")
        self.mirror_edit.setText("")
        self.note.setText("已恢复默认值，点「保存」生效。")

    def _test(self) -> None:
        cfg = self._pending()
        problem = self._validate(cfg)
        if problem:
            self.note.setText(problem)
            return
        if self._probe_thread is not None:
            return
        self.test_btn.setEnabled(False)
        self.test_btn.setText("测试中…")
        self.result.setVisible(True)
        self.result.setPlainText("正在用 2KB 样本试探各条地址…")

        self._probe_thread = QThread()
        self._probe_worker = _ProbeWorker(cfg)  # 必须存住，否则会被 GC
        worker = self._probe_worker
        worker.moveToThread(self._probe_thread)
        self._probe_thread.started.connect(worker.run)
        worker.done.connect(self._on_probe_done)
        worker.done.connect(self._probe_thread.quit)
        # 线程对象要活到 finished 之后再放手，提前丢掉会被 Qt 判成
        # 「Destroyed while thread is still running」直接 abort
        self._probe_thread.finished.connect(self._probe_thread.deleteLater)
        self._probe_thread.finished.connect(self._release_probe)
        self._probe_thread.start()

    def _release_probe(self) -> None:
        self._probe_thread = None
        self._probe_worker = None

    def _on_probe_done(self, rows) -> None:  # noqa: ANN001
        self.test_btn.setEnabled(True)
        self.test_btn.setText("测试连通性")

        lines: list[str] = []
        for url, ok, detail in rows:
            mark = "✓" if ok else "✗"
            lines.append(f"{mark}  {_probe_label(url):<24}  {detail}")
            if not ok:
                lines.append(f"      {url}")
        good = sum(1 for _u, ok, _d in rows if ok)
        lines.append("")
        lines.append(f"{good}/{len(rows)} 条可用" + ("，可以直接保存。" if good else "，换一档或检查网络。"))
        self.result.setPlainText("\n".join(lines))
        self.note.setText("测试只验证「能不能拉下来」，速度要等真正下载才看得出来。")

    def _save(self) -> None:
        cfg = self._pending()
        problem = self._validate(cfg)
        if problem:
            self.note.setText(problem)
            return
        if not sources.save(cfg):
            self.note.setText("设置没能写入 .cache/settings.json（目录只读？），这次只对当前窗口生效。")
            return
        self.accept()

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._probe_thread is not None:
            self._probe_thread.quit()
            self._probe_thread.wait(800)
            self._probe_thread = None
        super().closeEvent(event)


def open_settings(parent: QWidget | None = None) -> tuple[bool, sources.Sources]:
    """打开设置，返回 (是否保存, 当前配置)。"""
    dialog = SettingsDialog(parent)
    ok = dialog.exec() == QDialog.DialogCode.Accepted
    return ok, sources.current()

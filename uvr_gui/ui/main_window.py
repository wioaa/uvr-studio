"""主窗口。"""

from __future__ import annotations

import shutil
import threading
import time
from pathlib import Path

from PyQt6.QtCore import QObject, QThread, QTimer, Qt, pyqtSignal, pyqtSlot
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from ..core import audio as audio_utils
from ..core import presets as preset_defs
from ..core import sources as source_config
from ..core.bootstrap import LOG_DIR, OUTPUTS_DIR
from ..core.downloads import reset_host_cache
from ..core.engine import Cancelled, Engine, RunParams
from ..core.models import ModelInfo, load_models, refresh_models
from .input_panel import InputPanel
from .gpu_panel import GpuPanel
from .model_picker import ModelPicker
from .params_panel import ParamsPanel
from .player import Player
from .preset_bar import PresetBar
from .stem_card import StemCard, sort_stems
from .theme import COLORS, build_qss

FORMATS = [("WAV  无损", "WAV"), ("FLAC  无损压缩", "FLAC"), ("MP3  320k", "MP3"), ("M4A  256k", "M4A")]
SAMPLE_RATES = [44100, 48000, 32000, 22050, 16000]


# --------------------------------------------------------------------------- #
# 后台任务
# --------------------------------------------------------------------------- #
class SeparationWorker(QObject):
    progress = pyqtSignal(float, str)
    log = pyqtSignal(str, str)
    done = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, input_path: str, params: RunParams, cancel_event: threading.Event):
        super().__init__()
        self.input_path = input_path
        self.params = params
        self.cancel_event = cancel_event

    @pyqtSlot()
    def run(self) -> None:
        engine = Engine(log_cb=lambda lv, msg: self.log.emit(lv, msg))
        try:
            result = engine.run(
                self.input_path,
                self.params,
                progress=lambda p, s: self.progress.emit(p, s),
                cancel=self.cancel_event.is_set,
            )
            self.done.emit(result)
        except Cancelled:
            self.done.emit(None)
        except Exception as exc:  # 交给界面显示
            self.failed.emit(f"{exc.__class__.__name__}: {exc}")


class ModelRefreshWorker(QObject):
    finished = pyqtSignal(list)

    @pyqtSlot()
    def run(self) -> None:
        try:
            self.finished.emit(refresh_models(log=lambda *_: None))
        except Exception:
            self.finished.emit(load_models())


class DeviceProbeWorker(QObject):
    """精确设备探测：会 import torch，**只在用户主动要求时**才用。

    这个导入在机械盘冷启动时要 10 秒以上，还顺带把内存抬到 2GB。
    启动路径上绝不能用它 —— 见 `_probe_device_async` 的说明。
    """

    finished = pyqtSignal(str)

    @pyqtSlot()
    def run(self) -> None:
        try:
            import torch

            if torch.cuda.is_available():
                self.finished.emit(f"CUDA · {torch.cuda.get_device_name(0)}")
                return
        except Exception:
            pass
        self.finished.emit("CPU")


# --------------------------------------------------------------------------- #
# 运行时信息（用于把“你到底跑的是哪一版”写清楚）
# --------------------------------------------------------------------------- #
def runtime_banner() -> str:
    """一行话说清：打包版还是源码、exe 在哪、ffmpeg 有没有。"""
    import sys

    if getattr(sys, "frozen", False):
        where = f"打包版 · {sys.executable}"
    else:
        where = f"源码运行 · {Path(__file__).resolve().parents[2]}"
    ff = audio_utils.ffmpeg_path()
    return f"{where} · ffmpeg {'可用' if ff else '缺失'}"


def _rotate_log(limit_mb: float = 2.0) -> None:
    """app.log 超过上限就滚一份，避免长期使用把盘塞满。"""
    log = LOG_DIR / "app.log"
    try:
        if log.exists() and log.stat().st_size > limit_mb * 1024 * 1024:
            backup = LOG_DIR / "app.log.1"
            backup.unlink(missing_ok=True)
            log.rename(backup)
    except Exception:
        pass


# --------------------------------------------------------------------------- #
# 主窗口
# --------------------------------------------------------------------------- #
class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        # 版本号写在标题栏：用户截图报错时能一眼看出他跑的是哪一版，
        # 省掉“到底是不是旧进程”的来回猜测。
        self.setWindowTitle(f"UVR Studio  ·  人声分离  ·  v{__version__}")
        self.setMinimumSize(1200, 800)
        self.setStyleSheet(build_qss())

        self._models: list[ModelInfo] = load_models()
        self._selected: list[ModelInfo] = []
        self._cards: list[StemCard] = []
        self._thread: QThread | None = None
        self._worker: SeparationWorker | None = None
        self._cancel_event = threading.Event()
        self._active_path: str | None = None
        self._result = None
        self._busy = False
        self._applying_preset = False
        self._refreshing = False
        self._refresh_thread: QThread | None = None
        self._refresh_worker: ModelRefreshWorker | None = None

        # 有些架构（尤其 Roformer）一段推理就要几十秒，中间没有任何进度回调，
        # 光看进度条会以为卡死。用这个计时器在“静默”时把进度条切成滚动、显示已用时。
        self._run_started = 0.0
        self._last_progress_at = 0.0
        self._last_stage = ""
        self._tick_timer = QTimer(self)
        self._tick_timer.setInterval(1000)
        self._tick_timer.timeout.connect(self._on_tick)

        self.player = Player(self)
        self.player.position_changed.connect(self._on_position)
        self.player.state_changed.connect(self._on_play_state)
        self.player.loading_changed.connect(self._on_loading)
        self.player.load_failed.connect(self._on_load_failed)

        self._build_ui()
        self._bind_shortcuts()
        self._set_ready(False)
        _rotate_log()
        self._log("INFO", f"UVR Studio v{__version__} · {runtime_banner()}")
        self._log("INFO", f"下载源 · {source_config.current().describe()}")
        # 开局就落到默认组合（人声+伴奏 · 均衡），省得用户对着两行空转；
        # 不展开参数面板，默认值不需要占用右栏高度
        self._on_preset_changed(expand_params=False)
        self._probe_device_async()

        # 这里**故意不联网刷新模型清单**。
        # refresh_models() 要构造 audio-separator 的 Separator，连带 import torch /
        # scipy / librosa —— 实测 4 秒起步，机械盘冷启动时几十秒，期间狂读 800MB 目录、
        # 长时间占着 GIL，窗口虽然已经画出来了，但点哪儿都卡。
        # 内置快照（169 个模型）与本地缓存足够开局用，刷新交给「↻」按钮手动触发。

        if not self._models:
            self._log("WARN", "没有找到模型清单，请检查网络或重启程序")

    # -- 构建 ---------------------------------------------------------------
    def _build_ui(self) -> None:
        root = QWidget()
        root.setObjectName("Root")
        self.setCentralWidget(root)

        outer = QVBoxLayout(root)
        outer.setContentsMargins(16, 12, 16, 14)
        outer.setSpacing(12)
        outer.addLayout(self._build_header())

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)
        splitter.addWidget(self._build_left())
        splitter.addWidget(self._build_right())
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 0)
        splitter.setSizes([700, 420])
        outer.addWidget(splitter, 1)

        outer.addWidget(self._build_log())

    def _build_header(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(10)

        dot = QLabel("●")
        dot.setStyleSheet(f"color: {COLORS['accent']}; font-size: 16px;")
        row.addWidget(dot)

        title = QLabel("UVR Studio")
        title.setObjectName("Title")
        row.addWidget(title)

        sub = QLabel("Demucs / MDX / Roformer 人声分离")
        sub.setObjectName("Faint")
        row.addWidget(sub)
        row.addStretch(1)

        self.device_label = QLabel("检测中…")
        self.device_label.setObjectName("Faint")
        self.device_label.setMinimumWidth(150)
        self.device_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(self.device_label)

        settings_btn = QPushButton("⚙  设置")
        settings_btn.setObjectName("Tiny")
        settings_btn.setToolTip("下载源：模型源头与镜像源")
        settings_btn.clicked.connect(self._open_settings)
        row.addWidget(settings_btn)

        open_out = QPushButton("打开输出目录")
        open_out.setObjectName("Tiny")
        open_out.clicked.connect(self._open_output_dir)
        row.addWidget(open_out)

        ver = QLabel(f"v{__version__}")
        ver.setObjectName("Faint")
        row.addWidget(ver)
        return row

    def _build_left(self) -> QWidget:
        left = QWidget()
        layout = QVBoxLayout(left)
        layout.setContentsMargins(0, 0, 4, 0)
        layout.setSpacing(8)

        layout.addWidget(self._section("音源"))
        self.input_panel = InputPanel()
        self.input_panel.file_dropped.connect(self._load_file)
        self.input_panel.browse_requested.connect(self._pick_file)
        self.input_panel.play_requested.connect(self._toggle_source_play)
        layout.addWidget(self.input_panel)

        header = QHBoxLayout()
        header.addWidget(self._section("分轨结果"))
        header.addStretch(1)
        self.stems_hint = QLabel("")
        self.stems_hint.setObjectName("Faint")
        header.addWidget(self.stems_hint)
        layout.addLayout(header)

        self.stem_scroll = QScrollArea()
        self.stem_scroll.setWidgetResizable(True)
        self.stem_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        holder = QWidget()
        self.stem_layout = QVBoxLayout(holder)
        self.stem_layout.setContentsMargins(0, 0, 6, 0)
        self.stem_layout.setSpacing(8)

        self.stem_placeholder = QFrame()
        self.stem_placeholder.setObjectName("Card")
        ph = QVBoxLayout(self.stem_placeholder)
        ph.setContentsMargins(20, 40, 20, 40)
        ph.setSpacing(8)
        ph.addStretch(1)
        glyph = QLabel("♫")
        glyph.setAlignment(Qt.AlignmentFlag.AlignCenter)
        glyph.setStyleSheet(f"font-size: 34px; color: {COLORS['border_hi']};")
        ph.addWidget(glyph)
        ph_title = QLabel("还没有分离结果")
        ph_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ph_title.setStyleSheet("font-size: 14px; font-weight: 600;")
        ph.addWidget(ph_title)
        ph_hint = QLabel("载入音频 → 选择模型 → 点右下角「开始分离」")
        ph_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ph_hint.setObjectName("Faint")
        ph.addWidget(ph_hint)
        ph.addStretch(1)
        self.stem_layout.addWidget(self.stem_placeholder, 1)
        self.stem_scroll.setWidget(holder)
        layout.addWidget(self.stem_scroll, 1)
        return left

    def _build_right(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName("Panel")
        panel.setMinimumWidth(400)
        panel.setMaximumWidth(480)

        outer = QVBoxLayout(panel)
        outer.setContentsMargins(14, 12, 14, 14)
        outer.setSpacing(9)

        # 上半部分可滚动：模型 + 参数 + 输出
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 4, 0)
        layout.setSpacing(8)

        layout.addWidget(self._section("分轨与风格"))
        self.preset_bar = PresetBar()
        self.preset_bar.changed.connect(self._on_preset_changed)
        layout.addWidget(self.preset_bar)

        # 模型列表可折叠：分轨栏已经替你定好模型了，
        # 这里变成「想自己换一个」时才展开的进阶入口。
        model_row = QHBoxLayout()
        model_row.setSpacing(6)
        self.model_toggle = QPushButton("分离模型   ▾")
        self.model_toggle.setObjectName("Ghost")
        self.model_toggle.setCheckable(True)
        self.model_toggle.clicked.connect(self._toggle_models)
        model_row.addWidget(self.model_toggle, 1)

        # 清单刷新改成手动：上次自动刷的代价是启动后几十秒抢 GIL，
        # 界面能点但一直在卡。要新模型就点这里，代价明确、可预期。
        self.refresh_btn = QPushButton("↻")
        self.refresh_btn.setObjectName("Tiny")
        self.refresh_btn.setFixedWidth(32)
        self.refresh_btn.setToolTip("联网刷新模型清单（要导入推理库，约十几秒）")
        self.refresh_btn.clicked.connect(self._refresh_models_async)
        model_row.addWidget(self.refresh_btn)

        layout.addLayout(model_row)

        self.model_box = QWidget()
        model_layout = QVBoxLayout(self.model_box)
        model_layout.setContentsMargins(0, 0, 0, 0)
        model_layout.setSpacing(8)

        self.picker = ModelPicker(self._models)
        self.picker.setFixedHeight(240)
        self.picker.selection_changed.connect(self._on_model_selection)
        model_layout.addWidget(self.picker)

        self.model_note = QLabel("选择模型后可开始分离")
        self.model_note.setObjectName("Faint")
        self.model_note.setWordWrap(True)
        model_layout.addWidget(self.model_note)

        self.model_box.setVisible(False)
        layout.addWidget(self.model_box)

        # 参数区可折叠：多数时候用默认值就够了
        self.params_toggle = QPushButton("参数设置   ▾")
        self.params_toggle.setObjectName("Ghost")
        self.params_toggle.setCheckable(True)
        self.params_toggle.clicked.connect(self._toggle_params)
        layout.addWidget(self.params_toggle)

        self.params = ParamsPanel()
        self.params.setVisible(False)
        layout.addWidget(self.params)

        layout.addWidget(self._section("输出"))
        fmt_row = QHBoxLayout()
        fmt_row.setSpacing(8)
        self.format_box = QComboBox()
        for label, value in FORMATS:
            self.format_box.addItem(label, value)
        self.format_box.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        fmt_row.addWidget(self.format_box, 1)

        self.sample_box = QComboBox()
        for sr in SAMPLE_RATES:
            self.sample_box.addItem(f"{sr / 1000:g} kHz", sr)
        self.sample_box.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        fmt_row.addWidget(self.sample_box, 1)
        layout.addLayout(fmt_row)

        self.out_hint = QLabel(f"输出到 {OUTPUTS_DIR.name}\\<曲名_模型>")
        self.out_hint.setObjectName("Faint")
        layout.addWidget(self.out_hint)

        layout.addWidget(self._section("加速"))
        self.gpu_panel = GpuPanel()
        self.gpu_panel.log.connect(self._log)
        self.gpu_panel.changed.connect(self._probe_device_async)
        layout.addWidget(self.gpu_panel)

        layout.addStretch(1)

        scroll.setWidget(content)
        self._right_scroll = scroll
        outer.addWidget(scroll, 1)

        # 底部固定：进度与主操作
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.setValue(0)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(6)
        self.progress.setVisible(False)
        outer.addWidget(self.progress)

        self.status = QLabel("")
        self.status.setObjectName("Faint")
        outer.addWidget(self.status)

        self.start_btn = QPushButton("开始分离")
        self.start_btn.setObjectName("Primary")
        self.start_btn.clicked.connect(self._start)
        outer.addWidget(self.start_btn)

        self.cancel_btn = QPushButton("取消")
        self.cancel_btn.setObjectName("Ghost")
        self.cancel_btn.setVisible(False)
        self.cancel_btn.clicked.connect(self._cancel)
        outer.addWidget(self.cancel_btn)

        return panel

    def _toggle_params(self, checked: bool) -> None:
        self.params.setVisible(checked)
        self.params_toggle.setText("参数设置   ▴" if checked else "参数设置   ▾")
        if checked:
            # 展开后把参数区滚进视野，避免用户以为没反应
            QTimer.singleShot(30, lambda: self._right_scroll.ensureWidgetVisible(self.params, 0, 10))

    def _toggle_models(self, checked: bool) -> None:
        self.model_box.setVisible(checked)
        self._update_model_toggle(checked)
        if checked:
            QTimer.singleShot(30, lambda: self._right_scroll.ensureWidgetVisible(self.model_box, 0, 10))

    def _update_model_toggle(self, expanded: bool | None = None) -> None:
        """折叠标题带上当前模型名，收起也知道在用哪个。"""
        if expanded is None:
            expanded = self.model_box.isVisible()
        arrow = "▴" if expanded else "▾"
        current = self._selected[0].title if self._selected else "未选择"
        self.model_toggle.setText(f"分离模型   {current}   {arrow}")

    def _build_log(self) -> QWidget:
        box = QFrame()
        box.setObjectName("Panel")
        layout = QVBoxLayout(box)
        layout.setContentsMargins(12, 8, 12, 10)
        layout.setSpacing(4)

        head = QHBoxLayout()
        head.addWidget(self._section("运行日志"))
        head.addStretch(1)
        toggle = QPushButton("收起")
        toggle.setObjectName("Tiny")
        toggle.clicked.connect(lambda: self._toggle_log(toggle))
        head.addWidget(toggle)
        layout.addLayout(head)

        self.log_view = QTextEdit()
        self.log_view.setObjectName("Log")
        self.log_view.setReadOnly(True)
        self.log_view.setFixedHeight(96)
        layout.addWidget(self.log_view)
        self._log_box = box
        return box

    def _section(self, text: str) -> QLabel:
        label = QLabel(text.upper())
        label.setObjectName("SectionTitle")
        return label

    def _bind_shortcuts(self) -> None:
        QShortcut(QKeySequence.StandardKey.Open, self, self._pick_file)
        QShortcut(QKeySequence("Ctrl+Return"), self, self._start)
        QShortcut(QKeySequence("Space"), self, self._toggle_source_play)

    # -- 文件 ---------------------------------------------------------------
    def _pick_file(self) -> None:
        patterns = " ".join(f"*{e}" for e in sorted(audio_utils.AUDIO_EXTS))
        path, _ = QFileDialog.getOpenFileName(self, "选择音频文件", "", f"音频文件 ({patterns});;所有文件 (*)")
        if path:
            self._load_file(path)

    def _load_file(self, path: str) -> None:
        if self._busy:
            return
        if not Path(path).exists():
            self._log("ERROR", f"文件不存在：{path}")
            return
        self._active_path = path
        self.input_panel.load(path)
        self.player.close()
        self._clear_stems()
        self._result = None
        self._set_ready(bool(self._selected))
        self._log("INFO", f"已载入 {Path(path).name}")

    # -- 模型 ---------------------------------------------------------------
    # -- 预设 ---------------------------------------------------------------
    def _on_preset_changed(self, expand_params: bool = True) -> None:
        """分轨栏或风格栏变了：重新组合参数并落到模型和控件上。"""
        mode_key, style_key = self.preset_bar.state()
        mode = preset_defs.stem_mode(mode_key)
        if mode is None:
            return
        params = preset_defs.compose(mode_key, style_key)
        style = preset_defs.get_style(style_key)

        self._applying_preset = True
        try:
            found = self.picker.select_filenames([mode.model])
            unknown = self.params.apply_values(params)
        finally:
            self._applying_preset = False

        if expand_params and not self.params_toggle.isChecked():
            self.params_toggle.setChecked(True)
            self.params.setVisible(True)
            self.params_toggle.setText("参数设置   ▴")
        # 说明卡比参数面板更该留在视野里：参数是给想微调的人往下翻的，
        # 一进来就滚到参数区会把刚点的那张说明顶出去。
        QTimer.singleShot(30, lambda: self._right_scroll.ensureWidgetVisible(self.preset_bar, 0, 0))

        model = next((m for m in self._models if m.filename == mode.model), None)
        if not found or model is None:
            self._log("WARN", f"「{mode.name}」要用的模型不在清单里：{mode.model}")
            return
        if unknown:
            self._log("WARN", f"组合出来的参数没对上控件：{', '.join(unknown)}")
        label = mode.name if style is None else f"{mode.name} · {style.name}"
        self._log("INFO", f"已套用「{label}」· {mode.model_label}")
        if not model.is_downloaded:
            self._log("WARN", f"{mode.model_label} 还没下载，开始分离时会自动下载")

    def _on_model_selection(self, models: list[ModelInfo]) -> None:
        self._selected = models
        self.params.sync_with_models(models)
        if not self._applying_preset:
            # 用户自己换的模型，分轨/风格的选择就不作数了，
            # 否则界面写着「4 轨·人声优先」实际跑的是别的模型。
            # 只有「选中的正好就是当前分轨该用的模型」时才保留高亮 ——
            # 列表刷新（异步拉新清单会重建 picker）也会走到这里，
            # 那种场景不该把用户刚选好的组合清掉。
            mode = self.preset_bar.current_mode()
            picked = [m.filename for m in models]
            if mode is None or picked != [mode.model]:
                self.preset_bar.clear_active()
        self._update_model_toggle()
        if not models:
            self.model_note.setText("选择模型后可开始分离")
        elif len(models) == 1:
            m = models[0]
            tip = f"{m.title}"
            if not m.is_downloaded:
                tip += "   ·   首次使用需下载"
            self.model_note.setText(tip)
        else:
            names = " + ".join(m.short for m in models)
            self.model_note.setText(f"集成模式：{names}（逐模型分离后合并）")
        self._set_ready(bool(self._active_path) and bool(models) and not self._busy)

    def _refresh_models_async(self) -> None:
        """手动刷新模型清单。只在用户点「↻」时调用，启动路径不再自动跑。"""
        if getattr(self, "_refreshing", False):
            return
        self._refreshing = True
        if hasattr(self, "refresh_btn"):
            self.refresh_btn.setEnabled(False)
            self.refresh_btn.setText("…")
        self._log("INFO", "正在联网刷新模型清单（首次要导入推理库，约十几秒）")

        self._refresh_thread = QThread()
        self._refresh_worker = ModelRefreshWorker()  # 必须存住，否则会被 GC 掉
        worker = self._refresh_worker
        worker.moveToThread(self._refresh_thread)
        self._refresh_thread.started.connect(worker.run)
        worker.finished.connect(self._on_models_refreshed)
        worker.finished.connect(self._refresh_thread.quit)
        self._refresh_thread.finished.connect(self._on_refresh_done)
        self._refresh_thread.start()

    def _on_refresh_done(self) -> None:
        """线程真正退出后再清引用。

        在 worker.finished 里直接 `self._refresh_thread = None` 会抛
        "QThread: Destroyed while thread is still running"，Qt 直接 abort 进程，
        表现为「点一下刷新，程序没了」。必须等 finished 信号。
        """
        self._refreshing = False
        if hasattr(self, "refresh_btn"):
            self.refresh_btn.setEnabled(True)
            self.refresh_btn.setText("↻")
        thread = getattr(self, "_refresh_thread", None)
        self._refresh_thread = None
        self._refresh_worker = None
        if thread is not None:
            thread.deleteLater()

    def _on_models_refreshed(self, models: list[ModelInfo]) -> None:
        if not models:
            self._log("WARN", "清单刷新没拿到数据，继续用本地缓存")
            return
        self._log("INFO", f"模型清单已更新：{len(models)} 个")
        current = {m.filename for m in self._selected}
        self._models = models
        # 重建 picker，尽量保留原来的选择
        new_picker = ModelPicker(models)
        new_picker.selection_changed.connect(self._on_model_selection)
        new_picker.setFixedHeight(240)
        parent_layout = self.picker.parentWidget().layout()
        index = parent_layout.indexOf(self.picker)
        parent_layout.removeWidget(self.picker)
        self.picker.deleteLater()
        parent_layout.insertWidget(index, new_picker)
        self.picker = new_picker
        if current:
            # 恢复选择属于程序行为，不该触发「用户手动换模型」那套清理
            self._applying_preset = True
            try:
                self._reselect(current)
            finally:
                self._applying_preset = False

    def _reselect(self, filenames: set[str]) -> None:
        for i in range(self.picker.list.count()):
            item = self.picker.list.item(i)
            model = item.data(Qt.ItemDataRole.UserRole + 1)
            if isinstance(model, ModelInfo) and model.filename in filenames:
                item.setSelected(True)

    def _probe_device_async(self) -> None:
        """更新设备名，**不导入 torch**。

        以前这里起线程 `import torch` 再读 cuda.is_available()。代价是：冷启动
        6~10 秒（机械盘读 torch_cpu.dll 298MB 加几百个 .pyd）、内存顶到 2GB，
        而且这段时间窗口刚出来，用户第一下点击正好撞在导入上 —— 就是「点了两下
        感觉卡」的直接来源。
        `quick_backend_text()` 靠 nvidia-smi + runtime 目录判断，结论和 torch
        一致，耗时毫秒级。真要看推理时的设备，分离日志里会打。
        """
        try:
            from ..core import gpu as gpu_mod

            self._on_device(gpu_mod.quick_backend_text())
        except Exception:
            self._on_device("CPU")

    def _on_device(self, text: str) -> None:
        self.device_label.setText(text)
        if text == "CPU":
            self.device_label.setToolTip("当前 torch 是 CPU 版，长音频会比较慢")

    # -- 分离 ---------------------------------------------------------------
    def _start(self) -> None:
        if self._busy or not self._active_path or not self._selected:
            return
        params = self.params.build_params(
            self._selected,
            output_format=self.format_box.currentData(),
            sample_rate=int(self.sample_box.currentData()),
            normalization=0.9,
        )
        self._cancel_event.clear()
        self._busy = True
        self._set_busy(True)
        self._clear_stems()
        self._log("INFO", f"开始分离：{' + '.join(m.short for m in self._selected)}")

        self._thread = QThread()
        self._worker = SeparationWorker(self._active_path, params, self._cancel_event)
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.progress.connect(self._on_progress)
        self._worker.log.connect(self._log)
        self._worker.done.connect(self._on_done)
        self._worker.failed.connect(self._on_failed)
        self._worker.done.connect(self._thread.quit)
        self._worker.failed.connect(self._thread.quit)
        self._thread.finished.connect(self._thread.deleteLater)
        self._thread.start()

    def _cancel(self) -> None:
        if not self._busy:
            return
        self._cancel_event.set()
        self.status.setText("正在取消，等待当前推理结束…")
        self.cancel_btn.setEnabled(False)

    def _on_progress(self, value: float, stage: str) -> None:
        self._last_progress_at = time.time()
        self._last_stage = stage
        if self.progress.maximum() == 0:  # 之前是滚动模式，切回确定模式
            self.progress.setRange(0, 1000)
        self.progress.setValue(int(max(0.0, min(1.0, value)) * 1000))
        self.status.setText(f"{stage}  {value * 100:.0f}%")

    def _on_tick(self) -> None:
        """分离期间每秒刷一次“已用时”，防止进度条停住时被当成卡死。"""
        if not self._busy:
            self._tick_timer.stop()
            return
        elapsed = time.time() - self._run_started
        idle = time.time() - self._last_progress_at
        if idle < 3:
            return
        # 真实进度停住超过 3 秒：进度条切成滚动条，至少让人看得出进程还活着
        if self.progress.maximum() != 0:
            self.progress.setRange(0, 0)
        stage = self._last_stage or "处理中"
        hint = "，首段推理较慢，请稍候" if stage == "分离中" else ""
        self.status.setText(f"{stage} · 已用 {elapsed:.0f} 秒{hint}")

    def _on_done(self, result) -> None:  # noqa: ANN001
        self._busy = False
        self._set_busy(False)
        if result is None or getattr(result, "cancelled", False):
            self._log("WARN", "已取消")
            self.status.setText("已取消")
            self.progress.setVisible(False)
            return
        self._result = result
        self._render_stems(result)
        self.status.setText(f"完成 · {result.elapsed:.1f} 秒 · {len(result.outputs)} 个音轨")
        self.progress.setVisible(False)
        self._log("INFO", "分离完成")

    def _on_failed(self, message: str) -> None:
        self._busy = False
        self._set_busy(False)
        self.progress.setVisible(False)
        self.status.setText("分离失败")
        self._log("ERROR", message)
        # 失败对话框里带上版本与运行位置：用户截图就够了，不用再问“你跑的是哪个 exe”。
        QMessageBox.warning(
            self,
            "分离失败",
            f"{message}\n\n"
            f"版本 v{__version__}\n{runtime_banner()}\n"
            f"详情见运行日志：{LOG_DIR / 'app.log'}",
        )

    # -- 结果 ---------------------------------------------------------------
    def _render_stems(self, result) -> None:  # noqa: ANN001
        self._clear_stems()
        self.stem_placeholder.setVisible(False)
        self.stems_hint.setText(f"{len(result.stems)} 轨  ·  {result.elapsed:.1f}s")
        for i, stem in enumerate(sort_stems(list(result.stems.keys()))):
            path = result.stems[stem]
            card = StemCard(stem, path, i)
            card.play_requested.connect(self._play_stem)
            card.export_requested.connect(self._export_stem)
            card.wave.seek_requested.connect(lambda sec, c=card: self._seek_card(c, sec))
            self.stem_layout.insertWidget(self.stem_layout.count() - 1, card)
            card.show()  # 插入已有布局的容器不会自动显示，需要显式调用
            self._cards.append(card)
        self.stems_hint.setText(f"{len(self._cards)} 轨  ·  {result.elapsed:.1f}s")

    def _clear_stems(self) -> None:
        for card in self._cards:
            self.stem_layout.removeWidget(card)
            card.deleteLater()
        self._cards.clear()
        self.stem_placeholder.setVisible(True)
        self.stems_hint.setText("")
        self.player.stop()

    def _play_stem(self, path: str) -> None:
        if self.player.source == path and self.player.is_playing:
            self.player.pause()
            return
        if self.player.source != path:
            if not self.player.load_async(path):
                self._log("ERROR", f"无法播放 {Path(path).name}")
                return
            self._active_path = path
        self.player.play()
        for card in self._cards:
            card.set_playing(self.player.is_playing, card.path == path)

    def _seek_card(self, card: StemCard, seconds: float) -> None:
        if self.player.source != card.path:
            if not self.player.load_async(card.path):
                return
            self._active_path = card.path
        self.player.seek(seconds)
        for c in self._cards:
            c.set_playing(False, c.path != card.path)

    def _toggle_source_play(self) -> None:
        if self._cards:
            # 有结果时优先播放第一轨
            self._play_stem(self._cards[0].path)
            return
        if not self._active_path:
            return
        if self.player.source != self._active_path:
            if not self.player.load_async(self._active_path):
                return
        self.player.toggle()

    def _on_loading(self, loading: bool) -> None:
        if loading:
            self.status.setText("读取音频…")
        elif self.status.text() == "读取音频…":
            self.status.setText("")

    def _on_load_failed(self, message: str) -> None:
        self.status.setText("")
        self._log("ERROR", f"无法播放：{message}")

    def _on_position(self, seconds: float) -> None:
        for card in self._cards:
            if card.path == self.player.source:
                card.set_position(seconds)
            else:
                card.wave.set_position(0.0)
        if self.player.source == self._active_path and not self._cards:
            self.input_panel.set_position(seconds)

    def _on_play_state(self, playing: bool) -> None:
        if self._cards:
            for card in self._cards:
                card.set_playing(playing, card.path == self.player.source)
        else:
            self.input_panel.set_playing(playing)
            if not playing:
                self.input_panel.set_position(0.0)

    def _export_stem(self, path: str, stem: str) -> None:
        src = Path(path)
        default_name = f"{Path(self._active_path or 'audio').stem}_{stem}{src.suffix}"
        filters = f"音频 (*{src.suffix});;所有文件 (*)"
        target, _ = QFileDialog.getSaveFileName(self, "导出音轨", default_name, filters)
        if not target:
            return
        try:
            shutil.copy2(src, target)
            self._log("INFO", f"已导出 {Path(target).name}")
            self.status.setText(f"已导出 {Path(target).name}")
        except Exception as exc:
            QMessageBox.warning(self, "导出失败", str(exc))

    # -- 状态 ---------------------------------------------------------------
    def _set_ready(self, ready: bool) -> None:
        self.start_btn.setEnabled(ready and not self._busy)

    def _set_busy(self, busy: bool) -> None:
        self.start_btn.setVisible(not busy)
        self.start_btn.setEnabled(not busy)
        self.cancel_btn.setVisible(busy)
        self.cancel_btn.setEnabled(busy)
        self.progress.setVisible(busy)
        if busy:
            self.progress.setRange(0, 1000)
            self.progress.setValue(0)
            self.status.setText("准备中…")
            self._run_started = time.time()
            self._last_progress_at = self._run_started
            self._last_stage = "准备中"
            self._tick_timer.start()
        else:
            self._tick_timer.stop()
            self.progress.setRange(0, 1000)
            self._set_ready(bool(self._active_path) and bool(self._selected))

    def _toggle_log(self, button: QPushButton) -> None:
        visible = self.log_view.isVisible()
        self.log_view.setVisible(not visible)
        button.setText("收起" if not visible else "展开")

    def _log(self, level: str, message: str) -> None:
        color = {
            "ERROR": COLORS["red"],
            "WARN": COLORS["amber"],
            "DEBUG": COLORS["text_faint"],
        }.get(level, COLORS["text_dim"])
        safe = (
            message.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        )
        self.log_view.append(f'<span style="color:{color}">{safe}</span>')
        bar = self.log_view.verticalScrollBar()
        bar.setValue(bar.maximum())

        # 同时落盘。用户报错时只看得到最后一句话，而“有没有转码”“跑的是哪一版”
        # 这些判断依据全在日志里；不落盘就只能靠猜。
        try:
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            with (LOG_DIR / "app.log").open("a", encoding="utf-8") as fh:
                fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {level:<5} {message}\n")
        except Exception:
            pass

    def _open_settings(self) -> None:
        from .settings_dialog import open_settings

        saved, cfg = open_settings(self)
        if not saved:
            return
        # 换了源头或镜像，之前记下的「这条道不通」就作废，否则新设置要重启才生效
        reset_host_cache()
        self._log("INFO", f"下载源已更新 · {cfg.describe()}")

    def _open_output_dir(self) -> None:
        import os
        import subprocess

        OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
        if os.name == "nt":
            subprocess.run(["explorer", str(OUTPUTS_DIR)], check=False)
        else:
            subprocess.run(["open", str(OUTPUTS_DIR)], check=False)

    def closeEvent(self, event) -> None:  # noqa: N802
        self._cancel_event.set()
        self.player.close()
        if self._thread and self._thread.isRunning():
            self._thread.quit()
            self._thread.wait(1500)
        super().closeEvent(event)

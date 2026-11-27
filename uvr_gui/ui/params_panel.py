"""参数面板：按模型架构切换不同参数组。"""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QLabel,
    QSizePolicy,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..core.engine import RunParams
from ..core.models import ModelInfo

ENSEMBLE_ALGOS = [
    ("平均（波形）", "avg_wave"),
    ("平均（频谱）", "avg_fft"),
    ("中位数（波形）", "median_wave"),
    ("取最大（频谱）", "max_fft"),
    ("取最小（频谱）", "min_fft"),
]


def _spin(lo: int, hi: int, val: int, step: int = 1, suffix: str = "") -> QSpinBox:
    box = QSpinBox()
    box.setRange(lo, hi)
    box.setValue(val)
    box.setSingleStep(step)
    if suffix:
        box.setSuffix(suffix)
    box.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    return box


def _dspin(lo: float, hi: float, val: float, step: float = 0.05) -> QDoubleSpinBox:
    box = QDoubleSpinBox()
    box.setRange(lo, hi)
    box.setValue(val)
    box.setSingleStep(step)
    box.setDecimals(2)
    box.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    return box


def _combo(options: list[tuple[str, object]], current: object = None) -> QComboBox:
    box = QComboBox()
    for label, value in options:
        box.addItem(label, value)
    if current is not None:
        for i in range(box.count()):
            if box.itemData(i) == current:
                box.setCurrentIndex(i)
                break
    box.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    return box


def _form() -> QFormLayout:
    layout = QFormLayout()
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(8)
    layout.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
    layout.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
    return layout


class ParamsPanel(QWidget):
    changed = pyqtSignal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(10)

        self.stack = QStackedWidget()
        self.stack.addWidget(self._build_demucs())
        self.stack.addWidget(self._build_mdx())
        self.stack.addWidget(self._build_mdxc())
        self.stack.addWidget(self._build_vr())
        root.addWidget(self.stack)

        # 集成设置（选中多个模型时才显示）
        self.ensemble_box = self._build_ensemble()
        self.ensemble_box.setVisible(False)
        root.addWidget(self.ensemble_box)

        root.addStretch(1)

    # -- 各架构页面 ---------------------------------------------------------
    def _build_demucs(self) -> QWidget:
        page = QWidget()
        form = _form()

        self.dm_segment = _combo(
            [("自动（推荐）", "Default"), ("32 秒", 32), ("40 秒", 40), ("48 秒", 48),
             ("60 秒", 60), ("72 秒", 72), ("80 秒", 80)],
            "Default",
        )
        self.dm_shifts = _spin(0, 20, 1)
        self.dm_overlap = _dspin(0.0, 0.95, 0.25)
        self.dm_segments = QCheckBox("启用分段处理（长音频必需）")
        self.dm_segments.setChecked(True)

        form.addRow("分段长度", self.dm_segment)
        form.addRow("Shifts 次数", self.dm_shifts)
        form.addRow("Overlap 重叠", self.dm_overlap)
        form.addRow("", self.dm_segments)
        page.setLayout(form)

        tip = QLabel("Shifts 越高越干净但成倍变慢；Overlap 0.25 是官方默认，>0.5 收益很小。")
        tip.setObjectName("Faint")
        tip.setWordWrap(True)
        page.layout().addRow("", tip)

        for w in (self.dm_segment, self.dm_shifts, self.dm_overlap):
            w.currentIndexChanged.connect(self.changed) if isinstance(w, QComboBox) else w.valueChanged.connect(self.changed)
        return page

    def _build_mdx(self) -> QWidget:
        page = QWidget()
        form = _form()
        self.mdx_segment = _combo(
            [("64", 64), ("128", 128), ("256（默认）", 256), ("512", 512), ("1024", 1024)], 256
        )
        self.mdx_overlap = _dspin(0.0, 0.95, 0.25)
        self.mdx_hop = _combo([("1024（默认）", 1024), ("512", 512), ("2048", 2048)], 1024)
        self.mdx_batch = _spin(1, 16, 1)
        self.mdx_denoise = QCheckBox("启用去噪")
        form.addRow("分段长度", self.mdx_segment)
        form.addRow("Overlap 重叠", self.mdx_overlap)
        form.addRow("Hop 长度", self.mdx_hop)
        form.addRow("批大小", self.mdx_batch)
        form.addRow("", self.mdx_denoise)
        page.setLayout(form)
        return page

    def _build_mdxc(self) -> QWidget:
        page = QWidget()
        form = _form()
        self.mdxc_segment = _spin(32, 2048, 256, 32, " 帧")
        self.mdxc_override = QCheckBox("强制覆盖分段长度")
        self.mdxc_batch = _spin(1, 16, 1)
        self.mdxc_overlap = _dspin(0.0, 0.95, 0.75)
        self.mdxc_overlap.setToolTip(
            "0.75 = 模型自带的 4 份重叠（官方推荐值）。\n"
            "调高更密、质量略好但成倍变慢；调低到 0.5 约等于 2 份。"
        )
        self.mdxc_pitch = _spin(-12, 12, 0, 1, " 半音")
        form.addRow("分段长度", self.mdxc_segment)
        form.addRow("", self.mdxc_override)
        form.addRow("批大小", self.mdxc_batch)
        form.addRow("Overlap 重叠", self.mdxc_overlap)
        form.addRow("变调", self.mdxc_pitch)
        page.setLayout(form)
        return page

    def _build_vr(self) -> QWidget:
        page = QWidget()
        form = _form()
        self.vr_aggr = _spin(0, 20, 5)
        self.vr_window = _combo([("320", 320), ("512（默认）", 512), ("1024", 1024)], 512)
        self.vr_batch = _spin(1, 32, 1)
        self.vr_tta = QCheckBox("TTA 增强（约 2 倍耗时）")
        self.vr_post = QCheckBox("后处理：清理残留人声")
        self.vr_threshold = _dspin(0.0, 1.0, 0.2)
        self.vr_highend = QCheckBox("高频补偿")
        form.addRow("Aggression 强度", self.vr_aggr)
        form.addRow("窗口大小", self.vr_window)
        form.addRow("批大小", self.vr_batch)
        form.addRow("", self.vr_tta)
        form.addRow("", self.vr_post)
        form.addRow("后处理阈值", self.vr_threshold)
        form.addRow("", self.vr_highend)
        page.setLayout(form)
        return page

    def _build_ensemble(self) -> QFrame:
        box = QFrame()
        box.setObjectName("Card")
        outer = QVBoxLayout(box)
        outer.setContentsMargins(12, 10, 12, 10)
        outer.setSpacing(6)
        title = QLabel("多模型集成")
        title.setObjectName("SectionTitle")
        outer.addWidget(title)
        self.ens_algo = _combo(ENSEMBLE_ALGOS, "avg_wave")
        outer.addWidget(self.ens_algo)
        hint = QLabel("已选多个模型时会先各自分离，再按此算法合并。耗时与模型数成正比。")
        hint.setObjectName("Faint")
        hint.setWordWrap(True)
        outer.addWidget(hint)
        self.ens_algo.currentIndexChanged.connect(self.changed)
        return box

    # -- 对外 ---------------------------------------------------------------
    def _control_map(self) -> dict[str, QWidget]:
        """RunParams 字段名 → 控件。加参数时这里也要跟着加，否则预设套不上。"""
        return {
            "demucs_segment": self.dm_segment,
            "demucs_shifts": self.dm_shifts,
            "demucs_overlap": self.dm_overlap,
            "demucs_segments_enabled": self.dm_segments,
            "mdx_segment_size": self.mdx_segment,
            "mdx_overlap": self.mdx_overlap,
            "mdx_hop_length": self.mdx_hop,
            "mdx_batch_size": self.mdx_batch,
            "mdx_denoise": self.mdx_denoise,
            "mdxc_segment_size": self.mdxc_segment,
            "mdxc_override_segment": self.mdxc_override,
            "mdxc_batch_size": self.mdxc_batch,
            "mdxc_overlap": self.mdxc_overlap,
            "mdxc_pitch_shift": self.mdxc_pitch,
            "vr_aggression": self.vr_aggr,
            "vr_window_size": self.vr_window,
            "vr_batch_size": self.vr_batch,
            "vr_tta": self.vr_tta,
            "vr_post_process": self.vr_post,
            "vr_post_threshold": self.vr_threshold,
            "vr_high_end": self.vr_highend,
            "ensemble_algorithm": self.ens_algo,
        }

    def apply_values(self, values: dict[str, object]) -> list[str]:
        """把预设里的参数刷到控件上。返回没认出来的键（便于排查拼写错误）。"""
        controls = self._control_map()
        unknown: list[str] = []
        for name, value in values.items():
            widget = controls.get(name)
            if widget is None:
                unknown.append(name)
                continue
            if isinstance(widget, QComboBox):
                for i in range(widget.count()):
                    if widget.itemData(i) == value:
                        widget.setCurrentIndex(i)
                        break
                else:
                    unknown.append(name)
            elif isinstance(widget, QCheckBox):
                widget.setChecked(bool(value))
            elif isinstance(widget, (QSpinBox, QDoubleSpinBox)):
                widget.setValue(float(value) if isinstance(widget, QDoubleSpinBox) else int(value))
            else:
                unknown.append(name)
        self.changed.emit()
        return unknown

    def sync_with_models(self, models: list[ModelInfo]) -> None:
        """按当前选中的模型切换参数页。"""
        if len(models) > 1:
            self.ensemble_box.setVisible(True)
            # 多模型时按第一个模型的架构显示，但混合架构其实不推荐
            page = {"Demucs": 0, "MDX": 1, "MDXC": 2, "VR": 3}.get(models[0].arch, 0)
        else:
            self.ensemble_box.setVisible(False)
            page = {"Demucs": 0, "MDX": 1, "MDXC": 2, "VR": 3}.get(
                models[0].arch if models else "Demucs", 0
            )
        self.stack.setCurrentIndex(page)

    def build_params(self, models: list[ModelInfo], output_format: str, sample_rate: int,
                     normalization: float, output_dir_ignored: str | None = None) -> RunParams:
        params = RunParams(models=models, output_format=output_format,
                           sample_rate=sample_rate, normalization=normalization)
        if any(m.arch == "Demucs" or m.arch == "MDXC" for m in models) or True:
            params.demucs_segment = self.dm_segment.currentData()
            params.demucs_shifts = self.dm_shifts.value()
            params.demucs_overlap = round(self.dm_overlap.value(), 2)
            params.demucs_segments_enabled = self.dm_segments.isChecked()

        params.mdx_segment_size = int(self.mdx_segment.currentData())
        params.mdx_overlap = round(self.mdx_overlap.value(), 2)
        params.mdx_hop_length = int(self.mdx_hop.currentData())
        params.mdx_batch_size = self.mdx_batch.value()
        params.mdx_denoise = self.mdx_denoise.isChecked()

        params.mdxc_segment_size = self.mdxc_segment.value()
        params.mdxc_override_segment = self.mdxc_override.isChecked()
        params.mdxc_batch_size = self.mdxc_batch.value()
        params.mdxc_overlap = round(self.mdxc_overlap.value(), 2)
        params.mdxc_pitch_shift = self.mdxc_pitch.value()

        params.vr_aggression = self.vr_aggr.value()
        params.vr_window_size = int(self.vr_window.currentData())
        params.vr_batch_size = self.vr_batch.value()
        params.vr_tta = self.vr_tta.isChecked()
        params.vr_post_process = self.vr_post.isChecked()
        params.vr_post_threshold = round(self.vr_threshold.value(), 2)
        params.vr_high_end = self.vr_highend.isChecked()

        params.ensemble_algorithm = self.ens_algo.currentData() or "avg_wave"
        return params

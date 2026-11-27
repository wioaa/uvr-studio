"""模型选择器：搜索 + 按架构分组 + 可多选（多选即多模型集成）。"""

from __future__ import annotations

from PyQt6.QtCore import QRectF, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPainter, QPen
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QStyle,
    QStyledItemDelegate,
    QVBoxLayout,
    QWidget,
)

from ..core.models import ModelInfo, recommended
from .theme import COLORS

ROLE_KIND = Qt.ItemDataRole.UserRole
ROLE_MODEL = Qt.ItemDataRole.UserRole + 1

KIND_HEADER = 0
KIND_MODEL = 1

ARCH_DOT = {
    "Demucs": "#4d8dff",
    "MDX": "#31d0a0",
    "MDXC": "#a06cff",
    "VR": "#f0b429",
}


class ModelDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index) -> QSize:  # noqa: N802, ANN001
        kind = index.data(ROLE_KIND)
        return QSize(0, 26 if kind == KIND_HEADER else 44)

    def paint(self, painter: QPainter, option, index) -> None:  # noqa: N802, ANN001
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(option.rect).adjusted(3, 1, -3, -1)
        kind = index.data(ROLE_KIND)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)

        if kind == KIND_HEADER:
            painter.setPen(QPen(QColor(COLORS["text_faint"])))
            f = QFont(painter.font())
            f.setPointSizeF(f.pointSizeF() - 0.5)
            f.setBold(True)
            painter.setFont(f)
            painter.drawText(rect.adjusted(8, 4, 0, 0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                             index.data(Qt.ItemDataRole.DisplayRole) or "")
            painter.restore()
            return

        model: ModelInfo | None = index.data(ROLE_MODEL)
        if model is None:
            painter.restore()
            return

        if selected:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(COLORS["accent_dim"]))
            painter.drawRoundedRect(rect, 7, 7)
        elif hovered:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(COLORS["panel_hi"]))
            painter.drawRoundedRect(rect, 7, 7)

        # 架构色点
        dot = QColor(ARCH_DOT.get(model.arch, COLORS["text_faint"]))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(dot)
        painter.drawEllipse(QRectF(rect.left() + 9, rect.center().y() - 3, 6, 6))

        # 名称
        painter.setPen(QPen(QColor("#ffffff" if selected else COLORS["text"])))
        f = QFont(painter.font())
        f.setBold(selected)
        painter.setFont(f)
        name_rect = rect.adjusted(24, 6, -70, -22)
        painter.drawText(name_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                         model.short)

        # 副标题：架构 + 音轨
        painter.setFont(QFont(painter.font().family(), painter.font().pointSize() - 1))
        painter.setPen(QPen(QColor(COLORS["text_dim"])))
        sub = model.arch if model.arch != "MDXC" else "Roformer"
        if model.stems:
            sub += "  ·  " + "/".join(model.stems[:3])
        painter.drawText(rect.adjusted(24, 22, -70, -4), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, sub)

        # 右侧 SDR
        if model.sdr:
            primary = model.primary_stem or next(iter(model.sdr), None)
            value = model.sdr.get(primary, model.best_sdr) if primary else model.best_sdr
            painter.setPen(QPen(QColor(COLORS["green"] if selected else COLORS["text_dim"])))
            f2 = QFont(painter.font())
            f2.setPointSizeF(max(7.5, f2.pointSizeF()))
            painter.setFont(f2)
            painter.drawText(rect.adjusted(0, 0, -12, 0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                             f"{value:.1f}")
        painter.restore()


class ModelPicker(QWidget):
    selection_changed = pyqtSignal(list)  # list[ModelInfo]

    def __init__(self, models: list[ModelInfo], parent: QWidget | None = None):
        super().__init__(parent)
        self._models = models
        self._selected: list[ModelInfo] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)

        head = QHBoxLayout()
        head.setSpacing(8)
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索模型  例：roformer / karaoke / htdemucs")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._rebuild)
        head.addWidget(self.search, 1)
        self.count = QLabel("")
        self.count.setObjectName("Faint")
        head.addWidget(self.count)
        root.addLayout(head)

        self.list = QListWidget()
        self.list.setItemDelegate(ModelDelegate(self.list))
        self.list.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        self.list.setUniformItemSizes(False)
        self.list.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.list.itemSelectionChanged.connect(self._on_selection)
        root.addWidget(self.list, 1)

        self._rebuild()

    # -- 内部 ---------------------------------------------------------------
    def _add_header(self, text: str) -> None:
        item = QListWidgetItem(text)
        item.setData(ROLE_KIND, KIND_HEADER)
        item.setFlags(Qt.ItemFlag.NoItemFlags)
        self.list.addItem(item)

    def _add_model(self, model: ModelInfo) -> None:
        item = QListWidgetItem()
        item.setData(ROLE_KIND, KIND_MODEL)
        item.setData(ROLE_MODEL, model)
        item.setToolTip(f"{model.title}\n文件：{model.filename}")
        self.list.addItem(item)
        if model in self._selected:
            item.setSelected(True)

    def _rebuild(self) -> None:
        query = self.search.text().strip().lower()
        self.list.blockSignals(True)
        self.list.clear()

        if query:
            matched = [
                m for m in self._models
                if query in m.short.lower() or query in m.filename.lower()
                or query in m.title.lower() or query in m.arch.lower()
            ]
            self._add_header(f"搜索结果  {len(matched)}")
            for m in matched:
                self._add_model(m)
            self.count.setText(f"{len(matched)} 个")
        else:
            rec = recommended(self._models)
            if rec:
                self._add_header("推荐")
                for m in rec:
                    self._add_model(m)
            groups: dict[str, list[ModelInfo]] = {}
            for m in self._models:
                if m in rec:
                    continue
                groups.setdefault(m.arch, []).append(m)
            label = {"Demucs": "Demucs v4", "MDX": "MDX-Net", "MDXC": "Roformer / MDX23C", "VR": "VR Arch"}
            for arch in ("Demucs", "MDX", "MDXC", "VR"):
                if arch not in groups:
                    continue
                self._add_header(f"{label.get(arch, arch)}  {len(groups[arch])}")
                for m in groups[arch]:
                    self._add_model(m)
            self.count.setText(f"{len(self._models)} 个")

        self.list.blockSignals(False)
        self._on_selection()

    def _on_selection(self) -> None:
        picked: list[ModelInfo] = []
        for item in self.list.selectedItems():
            m = item.data(ROLE_MODEL)
            if isinstance(m, ModelInfo) and m not in picked:
                picked.append(m)
        if picked == self._selected:
            return
        self._selected = picked
        self.selection_changed.emit(picked)

    # -- 对外 ---------------------------------------------------------------
    def selected(self) -> list[ModelInfo]:
        return list(self._selected)

    def select_first(self) -> None:
        for i in range(self.list.count()):
            item = self.list.item(i)
            if item.data(ROLE_KIND) == KIND_MODEL:
                item.setSelected(True)
                self.list.scrollToItem(item)
                return

    def select_filenames(self, filenames: list[str]) -> bool:
        """按文件名选中模型（预设用）。返回是否全部找到。

        搜索框里还留着关键字时，目标模型可能压根不在列表里，
        所以先清空搜索再选，否则会出现「点了预设却没反应」。
        """
        wanted = set(filenames)
        if self.search.text():
            self.search.blockSignals(True)
            self.search.clear()
            self.search.blockSignals(False)
            self._rebuild()

        found: set[str] = set()
        target_item = None
        self.list.blockSignals(True)
        self.list.clearSelection()  # 预设是单选场景，不能叠在上一次的多选上
        for i in range(self.list.count()):
            item = self.list.item(i)
            model = item.data(ROLE_MODEL)
            if isinstance(model, ModelInfo) and model.filename in wanted:
                item.setSelected(True)
                found.add(model.filename)
                target_item = item
        self.list.blockSignals(False)
        if target_item is not None:
            self.list.scrollToItem(target_item)
        self._on_selection()
        return found == wanted

"""预设栏：上面一行「要什么分轨」，下面一行「按什么取向优化」。

交互约定：
  * 两行都是单选：分轨决定模型（2 轨 Roformer / 4·6 轨 Demucs），风格只调参数；
  * 任何一格变化都重新组合参数并刷新说明卡，不存在「点了没反应」；
  * 用户手动换模型时两行高亮一起取消，避免界面写着 A 实际跑 B；
  * 说明卡永远写清「这套数值为什么这么配」，不让人回去翻文档。
"""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QFrame,
    QGridLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..core.presets import (
    DEFAULT_MODE,
    DEFAULT_STYLE,
    STYLES,
    STEM_MODES,
    Style,
    StemMode,
    compose,
    describe_params,
    get_style,
    stem_mode,
)
from .theme import COLORS

COLS = 3


class PresetBar(QWidget):
    changed = pyqtSignal()  # 状态变了，调用方用 state() 取

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._mode_buttons: dict[str, QPushButton] = {}
        self._style_buttons: dict[str, QPushButton] = {}
        self._mode: str | None = DEFAULT_MODE
        self._style: str | None = DEFAULT_STYLE

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)

        root.addWidget(self._caption("要什么分轨"))
        self.mode_grid = self._build_grid(
            STEM_MODES, self._mode_buttons, self._on_mode
        )
        root.addLayout(self.mode_grid)

        root.addWidget(self._caption("按什么取向优化"))
        self.style_grid = self._build_grid(
            STYLES, self._style_buttons, self._on_style
        )
        root.addLayout(self.style_grid)

        root.addSpacing(2)
        self.explain = self._build_explain()
        root.addWidget(self.explain)

        self.set_state(DEFAULT_MODE, DEFAULT_STYLE)

    # -- 构建 ---------------------------------------------------------------
    @staticmethod
    def _caption(text: str) -> QLabel:
        label = QLabel(text)
        label.setStyleSheet(f"color: {COLORS['text_faint']}; font-size: 11px;")
        return label

    def _build_grid(self, items, store: dict[str, QPushButton], handler) -> QGridLayout:
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(6)
        for i, item in enumerate(items):
            btn = QPushButton(item.name)
            btn.setObjectName("Preset")
            btn.setCheckable(True)
            btn.setToolTip(self._tooltip(item))
            btn.clicked.connect(lambda _=False, k=item.key: handler(k))
            grid.addWidget(btn, i // COLS, i % COLS)
            store[item.key] = btn
        for c in range(COLS):
            grid.setColumnStretch(c, 1)
        return grid

    @staticmethod
    def _tooltip(item) -> str:
        if isinstance(item, StemMode):
            return f"{item.name}\n{item.scene}\n模型：{item.model_label}"
        return f"{item.name}\n{item.scene}"

    def _build_explain(self) -> QFrame:
        box = QFrame()
        box.setObjectName("Card")
        layout = QVBoxLayout(box)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(6)

        self.ex_name = QLabel("")
        self.ex_name.setWordWrap(True)
        self.ex_name.setStyleSheet(
            f"color: {COLORS['accent_hi']}; font-weight: 600; font-size: 13px;"
        )
        layout.addWidget(self.ex_name)

        self.ex_values = QLabel("")
        self.ex_values.setWordWrap(True)
        self.ex_values.setStyleSheet(
            f"color: {COLORS['text']}; font-size: 12px; "
            f"background: {COLORS['panel_hi']}; border-radius: 5px; padding: 5px 8px;"
        )
        layout.addWidget(self.ex_values)

        self.ex_scene = QLabel("")
        self.ex_scene.setObjectName("Faint")
        self.ex_scene.setWordWrap(True)
        layout.addWidget(self.ex_scene)

        # 逐条解释默认收起：五条要点摊开会把下面的模型列表挤成一条缝，
        # 想看的人点一下就有，不想看的人不占地方。
        self.detail_toggle = QPushButton("为什么这么配   ▾")
        self.detail_toggle.setObjectName("Ghost")
        self.detail_toggle.setCheckable(True)
        self.detail_toggle.clicked.connect(self._toggle_detail)
        layout.addWidget(self.detail_toggle, 0, Qt.AlignmentFlag.AlignLeft)

        self.ex_detail = QLabel("")
        self.ex_detail.setWordWrap(True)
        self.ex_detail.setTextFormat(Qt.TextFormat.RichText)
        self.ex_detail.setStyleSheet("font-size: 12px;")
        self.ex_detail.setVisible(False)
        layout.addWidget(self.ex_detail)

        self.ex_cost = QLabel("")
        self.ex_cost.setWordWrap(True)
        self.ex_cost.setStyleSheet(f"color: {COLORS['amber']}; font-size: 12px;")
        layout.addWidget(self.ex_cost)

        return box

    def _toggle_detail(self, checked: bool) -> None:
        self.ex_detail.setVisible(checked)
        self.detail_toggle.setText("为什么这么配   ▴" if checked else "为什么这么配   ▾")

    # -- 刷新 ---------------------------------------------------------------
    def _refresh_card(self) -> None:
        mode = stem_mode(self._mode)
        style = get_style(self._style)

        if mode is None:
            self.ex_name.setText("手动模式")
            self.ex_values.setVisible(False)
            self.ex_scene.setText(
                "你手动挑了模型，分轨和取向的选择已清空；点上面任意一格可以回到推荐配置。"
            )
            self.ex_detail.setText("")
            self.ex_cost.setText("")
            return

        title = mode.name if style is None else f"{mode.name} · {style.name}"
        self.ex_name.setText(f"{title}    {mode.model_label}")
        self.ex_values.setVisible(True)
        self.ex_values.setText(describe_params(compose(self._mode, self._style)))

        scene = mode.scene if style is None else f"{mode.scene}；{style.scene}"
        self.ex_scene.setText(f"适合：{scene}")

        bullets = list(mode.detail)
        if style is not None:
            bullets += list(style.notes.get(mode.arch, ()))
        self.ex_detail.setText(
            "<br>".join(
                f"<span style='color:{COLORS['accent']}'>·</span> {line}" for line in bullets
            )
        )

        cost = mode.cost if style is None else f"{mode.cost}｜本取向 {style.cost}"
        self.ex_cost.setText(f"耗时：{cost}")

    def _sync_buttons(self) -> None:
        for key, btn in self._mode_buttons.items():
            btn.setChecked(key == self._mode)
        for key, btn in self._style_buttons.items():
            btn.setChecked(key == self._style)

    # -- 交互 ---------------------------------------------------------------
    def _on_mode(self, key: str) -> None:
        if self._mode == key:
            return
        self._mode = key
        self._sync_buttons()
        self._refresh_card()
        self.changed.emit()

    def _on_style(self, key: str) -> None:
        if self._style == key and self._mode is not None:
            return
        self._style = key
        if self._mode is None:
            # 手动模式后只想改取向：分轨回落到默认档，否则无从组合
            self._mode = DEFAULT_MODE
        self._sync_buttons()
        self._refresh_card()
        self.changed.emit()

    # -- 对外 ---------------------------------------------------------------
    def state(self) -> tuple[str | None, str | None]:
        return self._mode, self._style

    def set_state(self, mode_key: str | None, style_key: str | None) -> None:
        """程序设置状态（初始化 / 回显），不发 changed 信号。"""
        self._mode = mode_key if stem_mode(mode_key) else None
        self._style = style_key if get_style(style_key) else None
        self._sync_buttons()
        self._refresh_card()

    def clear_active(self) -> None:
        """用户手动换了模型：两行高亮一起取消，说明卡切到手动模式。"""
        if self._mode is None and self._style is None:
            return
        self._mode = None
        self._style = None
        self._sync_buttons()
        self._refresh_card()

    def current_mode(self) -> StemMode | None:
        return stem_mode(self._mode)

    def current_style(self) -> Style | None:
        return get_style(self._style)

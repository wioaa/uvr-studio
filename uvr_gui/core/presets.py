"""分轨方式 × 风格取向：两个维度拼出一套参数。

为什么不再用「一条预设包办一切」（v1.2.0 起改）：
  * **分轨栏决定要什么**，模型也就跟着定了 —— 2 轨（人声+伴奏）走 Roformer，
    4/6 轨走 Demucs，这是模型能力决定的，不该让用户在一个大列表里自己猜；
  * **风格栏只调参数、不换模型** —— 同一个模型在不同音乐取向下最优参数不同，
    但没必要为每个取向各存一份模型，更没必要把两者绑死成 9 个组合按钮；
  * 两栏自由组合，用户不用在「最像的那个」按钮里挑。

关于参数空间的实话（别硬凑风格名）：
  * Demucs 实际只有 shifts(0/1/2) × overlap(0.25/0.5) 这**六个有效组合**，
    所以这里正好定义六种取向、数值互不重复；再多「风格」也只能是同一个数字换名字。
  * Roformer(MDXC) 的 overlap 换算成窗口份数后只有 0.5/0.75/0.9 三档（2/4/10 份），
    六种取向会落到这三档上，说明里如实写出，不假装有更细的粒度。

params 的键直接就是 RunParams 的字段名，套用时 setattr 即可。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class StemMode:
    """分轨方式：决定输出几条轨，也决定了用哪个模型。"""

    key: str
    name: str  # 按钮上的字
    model: str  # 模型文件名（要能在 models.json 里找到）
    model_label: str  # 模型显示名，写进说明
    arch: str  # Demucs / MDXC —— 风格参数按架构取
    stems: tuple[str, ...]
    scene: str  # 这套分轨适合拿来干什么
    base: dict[str, object]  # 与风格无关的基础参数
    detail: tuple[str, ...]
    cost: str


@dataclass(frozen=True)
class Style:
    """风格取向：只改参数，不改模型。"""

    key: str
    name: str
    scene: str
    params: dict[str, dict[str, object]]  # 架构 → 该取向下的参数
    notes: dict[str, tuple[str, ...]]  # 架构 → 参数解释
    cost: str  # 相对均衡档的耗时倍数


STEM_MODES: tuple[StemMode, ...] = (
    StemMode(
        key="2track",
        name="人声 + 伴奏",
        model="model_bs_roformer_ep_317_sdr_12.9755.ckpt",
        model_label="BS-Roformer-Viperx-1297",
        arch="MDXC",
        stems=("vocals", "instrumental"),
        scene="翻唱、二创、短视频配音、做伴奏：只要人声和伴奏两条",
        base={
            "mdxc_segment_size": 256,
            "mdxc_override_segment": False,
            "mdxc_batch_size": 1,
            "mdxc_overlap": 0.75,
            "mdxc_pitch_shift": 0,
        },
        detail=(
            "两轨任务里人声最干净的一档（列表显示 SDR 11.8），明显好过 Demucs 的人声轨",
            "分段保持模型自带的 dim_t 801（界面显示 256 帧），不勾「强制覆盖」",
            "变调 0：流行唱法的咽音、气声都在中高频，一变调先糊这些",
        ),
        cost="GPU 约为音频时长的 1/10；CPU 极慢（8 秒片段就要 100 秒），务必先装 GPU 运行时",
    ),
    StemMode(
        key="4track",
        name="4 轨",
        model="htdemucs_ft.yaml",
        model_label="htdemucs_ft",
        arch="Demucs",
        stems=("vocals", "drums", "bass", "other"),
        scene="混音参考、扒鼓点、取采样：人声 / 鼓 / 贝斯 / 其他",
        base={
            "demucs_segment": "Default",
            "demucs_shifts": 1,
            "demucs_overlap": 0.25,
            "demucs_segments_enabled": True,
        },
        detail=(
            "微调版四轨（列表 SDR 10.8），比基础 htdemucs 稳，是四轨的默认选择",
            "分段交给模型自动决定，长音频会自动切段再拼回来",
        ),
        cost="3 分钟的歌 GPU 约 15~25 秒，CPU 1~2 分钟；风格里的倍数在此基础上乘",
    ),
    StemMode(
        key="6track",
        name="6 轨",
        model="htdemucs_6s.yaml",
        model_label="htdemucs_6s",
        arch="Demucs",
        stems=("vocals", "drums", "bass", "other", "guitar", "piano"),
        scene="需要单独拎出吉他或钢琴时（其余四轨照常给）",
        base={
            "demucs_segment": "Default",
            "demucs_shifts": 1,
            "demucs_overlap": 0.25,
            "demucs_segments_enabled": True,
        },
        detail=(
            "六轨会额外拆吉他 / 钢琴，但这两条质量一般，听感上常和「其他」糊在一起",
            "四轨能解决就别上六轨：同一份素材，六轨更慢、人声还不如 ft",
        ),
        cost="比四轨慢约 20%，GPU 3 分钟歌约 20~30 秒",
    ),
)

STYLES: tuple[Style, ...] = (
    Style(
        key="balance",
        name="均衡",
        scene="不清楚素材情况时的默认档，速度和质量各让一步",
        params={
            "Demucs": {"demucs_shifts": 1, "demucs_overlap": 0.25},
            "MDXC": {"mdxc_overlap": 0.75},
        },
        notes={
            "Demucs": (
                "Shifts 1 = 官方默认：跑一遍，不做多遍平均",
                "Overlap 0.25 = 官方默认，窗口边界的接缝已经够干净",
            ),
            "MDXC": (
                "重叠 0.75 = 模型自带的 4 份窗口，官方推荐值",
                "再往上加收益很小、耗时线性涨",
            ),
        },
        cost="基准（1×）",
    ),
    Style(
        key="vocal",
        name="人声优先",
        scene="卡拉 OK、翻唱垫音、直播：宁可慢也要把人声抠干净",
        params={
            "Demucs": {"demucs_shifts": 2, "demucs_overlap": 0.5},
            "MDXC": {"mdxc_overlap": 0.9},
        },
        notes={
            "Demucs": (
                "Shifts 2：两遍取平均，专门压掉人声轨上的毛刺和残留",
                "Overlap 0.5：边界处多算一遍，减少换段时的「漏字」",
            ),
            "MDXC": (
                "重叠 0.9 ≈ 10 份窗口，比默认密一倍多，气息和尾音更少丢",
                "代价是 Roformer 本来就慢，这里还会再拖长到约 2.5 倍",
            ),
        },
        cost="Demucs 约 2 倍，Roformer 约 2.5 倍",
    ),
    Style(
        key="transient",
        name="瞬态优先",
        scene="鼓组、打击乐、需要保住 attack 的编曲",
        params={
            "Demucs": {"demucs_shifts": 2, "demucs_overlap": 0.25},
            "MDXC": {"mdxc_overlap": 0.75},
        },
        notes={
            "Demucs": (
                "Shifts 2 保住鼓点的起音，别让多遍平均把 attack 抹圆",
                "Overlap 保持 0.25：瞬态不缺边界信息，加密度只是变慢",
            ),
            "MDXC": (
                "重叠维持 0.75（4 份）—— Roformer 上瞬态主要靠模型本身，参数帮不上太多",
            ),
        },
        cost="Demucs 约 2 倍，Roformer 1×",
    ),
    Style(
        key="sustain",
        name="长音优先",
        scene="808、贝斯线、弦乐铺底：怕的是长音在分段边界被切断",
        params={
            "Demucs": {"demucs_shifts": 1, "demucs_overlap": 0.5},
            "MDXC": {"mdxc_overlap": 0.9},
        },
        notes={
            "Demucs": (
                "Overlap 0.5：长音跨窗口时多算一遍，拼接处不容易出现断口",
                "Shifts 保持 1 —— 长音靠窗口密度解决，多跑平均帮不上忙",
            ),
            "MDXC": (
                "重叠 0.9 ≈ 10 份，把低频尾巴接得更顺",
                "注意它和人声优先在 Roformer 上是同一档，因为份数只有这三档可用",
            ),
        },
        cost="Demucs 约 1.3 倍，Roformer 约 2.5 倍",
    ),
    Style(
        key="fidelity",
        name="保真优先",
        scene="古典、原声、现场录音：宁可留一点残留，也不要被平均磨平动态",
        params={
            "Demucs": {"demucs_shifts": 0, "demucs_overlap": 0.5},
            "MDXC": {"mdxc_overlap": 0.75},
        },
        notes={
            "Demucs": (
                "Shifts 0：不做多遍平均，动态起伏和混响尾巴保留得最完整",
                "用 Overlap 0.5 换边界质量，代价远小于开 shifts",
            ),
            "MDXC": (
                "重叠维持 0.75 —— Roformer 本来就不做 shifts 平均，动态不受影响",
            ),
        },
        cost="Demucs 约 1.3 倍，Roformer 1×",
    ),
    Style(
        key="fast",
        name="极速预览",
        scene="先听个大概、批量过素材：质量够判断就行",
        params={
            "Demucs": {"demucs_shifts": 0, "demucs_overlap": 0.25},
            "MDXC": {"mdxc_overlap": 0.5},
        },
        notes={
            "Demucs": (
                "Shifts 0 + Overlap 0.25：全是省时间的那一档",
                "分离会带明显毛刺和残留，别拿它出成品",
            ),
            "MDXC": (
                "重叠 0.5 ≈ 2 份窗口，比默认少一半计算",
                "边界会有轻微接缝，预览够用",
            ),
        },
        cost="约均衡档的 5~6 折",
    ),
)

# 说明卡和按钮都从这里取；改默认值只改这一处
DEFAULT_MODE = "2track"
DEFAULT_STYLE = "balance"

_BY_MODE = {m.key: m for m in STEM_MODES}
_BY_STYLE = {s.key: s for s in STYLES}


# --------------------------------------------------------------------------- #
# 组合
# --------------------------------------------------------------------------- #
def stem_mode(key: str | None) -> StemMode | None:
    return _BY_MODE.get(key or "")


def get_style(key: str | None) -> Style | None:
    return _BY_STYLE.get(key or "")


def compose(mode_key: str | None, style_key: str | None) -> dict[str, object]:
    """把「分轨方式 + 风格」拼成一套 RunParams 字段值。

    分轨方式提供基础参数（分段、批大小这些和取向无关的），
    风格按**该模型的架构**覆盖它关心的那几个键。
    """
    mode = stem_mode(mode_key)
    if mode is None:
        return {}
    params = dict(mode.base)
    style = get_style(style_key)
    if style is not None:
        params.update(style.params.get(mode.arch, {}))
    return params


def mode_for_model(filename: str) -> StemMode | None:
    """按模型反查分轨方式，用于界面回显（用户手动换模型后对齐）。"""
    return next((m for m in STEM_MODES if m.model == filename), None)


# --------------------------------------------------------------------------- #
# 参数速览
# --------------------------------------------------------------------------- #
PARAM_LABELS = {
    "demucs_segment": "分段长度",
    "demucs_shifts": "Shifts",
    "demucs_overlap": "重叠",
    "demucs_segments_enabled": "分段处理",
    "mdx_segment_size": "分段",
    "mdx_overlap": "重叠",
    "mdx_hop_length": "Hop",
    "mdx_batch_size": "批大小",
    "mdx_denoise": "去噪",
    "mdxc_segment_size": "分段",
    "mdxc_override_segment": "强制分段",
    "mdxc_batch_size": "批大小",
    "mdxc_overlap": "重叠",
    "mdxc_pitch_shift": "变调",
    "vr_aggression": "强度",
    "vr_window_size": "窗口",
    "vr_batch_size": "批大小",
    "vr_tta": "TTA",
    "vr_post_process": "后处理",
    "vr_post_threshold": "后处理阈值",
    "vr_high_end": "高频补偿",
    "ensemble_algorithm": "集成算法",
}


def describe_params(params: dict[str, object]) -> str:
    """把参数渲染成一行人话，挂在说明卡上让用户一眼看到数值。"""
    parts: list[str] = []
    for name, value in params.items():
        label = PARAM_LABELS.get(name, name)
        if isinstance(value, bool):
            value = "开" if value else "关"
        parts.append(f"{label} {value}")
    return " · ".join(parts)

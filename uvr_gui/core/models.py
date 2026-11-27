"""模型清单：把 audio-separator 的模型元数据整理成界面友好的结构。

清单来源有两个：
  1. 联网刷新（audio-separator 自带的 get_simplified_model_list）
  2. 内置快照 uvr_gui/assets/models.json —— 断网时也能正常选模型

内置快照只是兜底，不用手动维护：程序会定期尝试联网覆盖本地缓存。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from .bootstrap import ASSETS_DIR, MODELS_DIR, app_dir

SNAPSHOT = ASSETS_DIR / "models.json"
CACHE = app_dir() / ".cache" / "models_cache.json"

# 架构归一化：把 audio-separator 的 Type 字段翻成人话
ARCH_LABEL = {
    "Demucs": "Demucs v4",
    "MDX": "MDX-Net",
    "MDXC": "MDX23C / Roformer",
    "VR": "VR Arch",
}
ARCH_ORDER = ["Demucs", "MDX", "MDXC", "VR"]

# 各架构在参数面板里对应的参数组
ARCH_PARAM_GROUP = {
    "Demucs": "demucs",
    "MDX": "mdx",
    "MDXC": "mdxc",
    "VR": "vr",
}

_STEM_RE = re.compile(r"^(?P<name>[^*(]+?)\s*\((?P<sdr>[\d.]+)\)\s*$")


@dataclass(frozen=True)
class ModelInfo:
    filename: str
    title: str  # 完整显示名，如 "Demucs v4: htdemucs_ft"
    arch: str
    family: str  # 系列前缀，如 "VR Arch Single Model v5"
    short: str  # 冒号后的短名
    stems: tuple[str, ...] = ()
    primary_stem: str | None = None
    sdr: dict[str, float] = field(default_factory=dict)

    @property
    def best_sdr(self) -> float:
        return max(self.sdr.values()) if self.sdr else 0.0

    @property
    def is_downloaded(self) -> bool:
        return (MODELS_DIR / self.filename).exists()

    @property
    def param_group(self) -> str:
        return ARCH_PARAM_GROUP.get(self.arch, "demucs")

    @property
    def label(self) -> str:
        """下拉框里显示的文字：短名 + 主要音轨 + SDR。"""
        badge = ""
        if self.sdr:
            primary = self.primary_stem or next(iter(self.sdr), None)
            if primary and primary in self.sdr:
                badge = f"  ·  {primary} SDR {self.sdr[primary]:.1f}"
            elif self.best_sdr:
                badge = f"  ·  SDR {self.best_sdr:.1f}"
        return f"{self.short}{badge}"


def _parse_stems(raw: list[str]) -> tuple[tuple[str, ...], str | None, dict[str, float]]:
    """把 ['vocals* (10.8)', 'drums (10.0)'] 解析成干净的音轨名 + SDR。"""
    stems: list[str] = []
    sdr: dict[str, float] = {}
    primary: str | None = None
    for item in raw:
        item = item.strip()
        if not item or item == "Unknown":
            continue
        starred = "*" in item
        text = item.replace("*", "").strip()
        m = _STEM_RE.match(text)
        if m:
            name = m.group("name").strip()
            try:
                sdr[name] = float(m.group("sdr"))
            except ValueError:
                pass
        else:
            name = text
        if name and name not in stems:
            stems.append(name)
        if starred and primary is None:
            primary = name
    if primary is None and stems:
        primary = stems[0]
    return tuple(stems), primary, sdr


def _normalize_arch(name: str, typ: str) -> str:
    low = name.lower()
    if typ == "MDXC" and "roformer" in low:
        return "MDXC"
    return typ if typ in ARCH_LABEL else "MDX"


def _build(raw: dict) -> list[ModelInfo]:
    out: list[ModelInfo] = []
    for filename, meta in raw.items():
        if not isinstance(meta, dict):
            continue
        title = str(meta.get("Name", filename))
        typ = str(meta.get("Type", ""))
        if ":" in title:
            family, short = title.split(":", 1)
            family, short = family.strip(), short.strip()
        else:
            family, short = typ or "Model", title
        stems, primary, sdr = _parse_stems(list(meta.get("Stems") or []))
        if isinstance(meta.get("SDR"), dict) and not sdr:
            sdr = {k: float(v) for k, v in meta["SDR"].items() if isinstance(v, (int, float))}
        out.append(
            ModelInfo(
                filename=filename,
                title=title,
                arch=_normalize_arch(title, typ),
                family=family,
                short=short,
                stems=stems,
                primary_stem=primary,
                sdr=sdr,
            )
        )
    out.sort(key=lambda m: (ARCH_ORDER.index(m.arch) if m.arch in ARCH_ORDER else 9,
                            -m.best_sdr, m.short.lower()))
    return out


def load_models() -> list[ModelInfo]:
    """加载模型清单：本地缓存 > 内置快照。"""
    for path in (CACHE, SNAPSHOT):
        try:
            if path.exists():
                raw = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(raw, dict) and raw:
                    return _build(raw)
        except Exception:
            continue
    return []


def refresh_models(log=print) -> list[ModelInfo]:
    """联网刷新清单；失败时安静地回退到本地缓存。"""
    from .bootstrap import ensure_ffmpeg

    ensure_ffmpeg()  # audio-separator 构造时会直接调用 ffmpeg，必须先备好
    try:
        import logging

        from audio_separator.separator import Separator

        sep = Separator(model_file_dir=str(MODELS_DIR), log_level=logging.ERROR)
        raw = sep.get_simplified_model_list()
        if isinstance(raw, dict) and raw:
            CACHE.parent.mkdir(parents=True, exist_ok=True)
            CACHE.write_text(json.dumps(raw, ensure_ascii=False, indent=1), encoding="utf-8")
            log(f"模型清单已更新：{len(raw)} 个模型")
            return _build(raw)
    except Exception as exc:  # 断网 / 接口变更都不该影响使用
        log(f"清单刷新失败，使用本地缓存（{exc.__class__.__name__}）")
    return load_models()


def group_by_arch(models: list[ModelInfo]) -> dict[str, list[ModelInfo]]:
    groups: dict[str, list[ModelInfo]] = {}
    for m in models:
        groups.setdefault(m.arch, []).append(m)
    return groups


def recommended(models: list[ModelInfo], limit: int = 8) -> list[ModelInfo]:
    """挑一批高 SDR 且分工明确的模型，放进「推荐」分组。"""
    prefer_files = [
        "model_bs_roformer_ep_317_sdr_12.9755.ckpt",  # 人声分离第一梯队
        "htdemucs_ft.yaml",  # Demucs 微调版，四轨最稳
        "UVR-MDX-NET-Inst_HQ_3.onnx",
        "Kim_Vocal_2.onnx",
        "UVR-MDX-NET-Voc_FT.onnx",
        "5_HP-Karaoke-UVR.pth",
    ]
    by_file = {m.filename: m for m in models}
    picked = [by_file[f] for f in prefer_files if f in by_file]
    if len(picked) < limit:
        rest = [m for m in models if m not in picked and m.best_sdr > 0]
        rest.sort(key=lambda m: -m.best_sdr)
        picked.extend(rest[: limit - len(picked)])
    return picked[:limit]

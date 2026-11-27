"""下载源偏好：模型源头 + 镜像源。

两个维度是分开的，别混为一谈：

* **模型源头（origin）** —— 原始文件从哪个站点拿。UVR 的权重挂在 GitHub Releases，
  同一批文件名在 HuggingFace 上也有副本，所以可以指定「先去 HF 拿」。
* **镜像源（mirror）** —— 原地址不通时借哪条加速通道。

每一维都是「几档预置链接 + 一个自定义档位」。自定义的写法有两种，按结尾区分：

* 以 ``/`` 结尾 → **前缀代理**，会把完整原地址拼在后面（ghproxy 这种）
* 其它        → **仓库基址**，只拼文件名（hf-mirror 这种）
* 也可以显式写 ``{url}`` / ``{name}`` 占位符，优先级最高

配置落盘在 ``.cache/settings.json`` 的 ``download`` 段，和 GPU 开关共用同一个文件
（见 ``gpu.save_settings``），所以别在这里另起一个配置文件。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from pathlib import Path
from urllib.parse import urlparse

from .bootstrap import app_dir

SETTINGS_KEY = "download"

HF_HOST = "https://huggingface.co"
HF_MIRROR_HOST = "https://hf-mirror.com"

# 把 UVR 全量模型文件平铺在根目录的两个 HF 仓库，文件名与 GitHub Releases 一致
HF_REPOS = (
    "lainlives/audio-separator-models",
    "Eddycrack864/audio-separator-models",
)

# GitHub 加速代理（路径前缀式转发），按实测顺序
GITHUB_PROXIES = (
    "https://ghproxy.net/",
    "https://gh-proxy.com/",
    "https://ghfast.top/",
)

_PROXY_PREFIX = {
    "ghproxy": "https://ghproxy.net/",
    "gh-proxy": "https://gh-proxy.com/",
    "ghfast": "https://ghfast.top/",
}

GITHUB_HOSTS = {"github.com", "objects.githubusercontent.com", "raw.githubusercontent.com"}

# 这些域名国内通常能直连，不需要绕镜像
DIRECT_HOSTS = {
    "dl.fbaipublicfiles.com",
    "hf-mirror.com",
    "mirrors.aliyun.com",
    "mirror.sjtu.edu.cn",
}


@dataclass(frozen=True)
class Option:
    """下拉框里的一档。sample 只用于界面上「这一档长什么样」的提示。"""

    key: str
    name: str
    detail: str
    sample: str = ""


ORIGIN_OPTIONS = (
    Option(
        "auto",
        "自动（原地址优先）",
        "先直连原地址，不通再交给镜像源",
    ),
    Option(
        "github",
        "GitHub Releases",
        "https://github.com/… 官方源，国内常被重置",
        "https://github.com/TRvlvr/model_repo/releases/download/all_public_uvr_models/<文件名>",
    ),
    Option(
        "hf",
        "HuggingFace 官方",
        "https://huggingface.co/… 与 GitHub 文件同名，国内多数网络需要代理",
        f"{HF_HOST}/{HF_REPOS[0]}/resolve/main/<文件名>",
    ),
    Option("custom", "自定义…", "自己填仓库基址或前缀，见下方写法说明"),
)

MIRROR_OPTIONS = (
    Option(
        "auto",
        "自动（多源回退）",
        "hf-mirror → ghproxy → gh-proxy → ghfast，逐个试",
    ),
    Option(
        "hf-mirror",
        "hf-mirror.com",
        "HuggingFace 国内镜像，同域名副本，速度最快时不走代理",
        f"{HF_MIRROR_HOST}/{HF_REPOS[0]}/resolve/main/<文件名>",
    ),
    Option(
        "ghproxy",
        "ghproxy.net",
        "GitHub 加速代理，路径前缀式转发",
        "https://ghproxy.net/https://github.com/…",
    ),
    Option(
        "gh-proxy",
        "gh-proxy.com",
        "同上的备用代理，个别时段 ghproxy 挂了它还能用",
        "https://gh-proxy.com/https://github.com/…",
    ),
    Option("direct", "不走镜像（只直连）", "只试原始地址，失败就报错"),
    Option("custom", "自定义…", "自己填，见下方写法说明"),
)

CUSTOM_HINT = (
    "自定义写法：以 / 结尾当作前缀代理（拼完整原地址），例如 "
    "https://ghproxy.net/ ；否则当作仓库基址（只拼文件名），例如 "
    "https://hf-mirror.com/lainlives/audio-separator-models/resolve/main 。"
    "也可以写 {url} 或 {name} 占位符。"
)


@dataclass
class Sources:
    origin: str = "auto"
    origin_custom: str = ""
    mirror: str = "auto"
    mirror_custom: str = ""

    def custom_for(self, kind: str) -> str:
        return self.origin_custom if kind == "origin" else self.mirror_custom

    def describe(self) -> str:
        """一行人类可读摘要，写进运行日志用。"""
        origin = _option_name(ORIGIN_OPTIONS, self.origin)
        if self.origin == "custom" and self.origin_custom:
            origin = f"自定义 {self.origin_custom}"
        mirror = _option_name(MIRROR_OPTIONS, self.mirror)
        if self.mirror == "custom" and self.mirror_custom:
            mirror = f"自定义 {self.mirror_custom}"
        return f"模型源头：{origin} · 镜像源：{mirror}"


def _option_name(options: tuple[Option, ...], key: str) -> str:
    for opt in options:
        if opt.key == key:
            return opt.name
    return key


# --------------------------------------------------------------------------- #
# 读写
# --------------------------------------------------------------------------- #
def _settings_file() -> Path:
    return app_dir() / ".cache" / "settings.json"


def load() -> Sources:
    try:
        raw = json.loads(_settings_file().read_text(encoding="utf-8"))
    except Exception:
        return Sources()
    block = raw.get(SETTINGS_KEY) if isinstance(raw, dict) else None
    if not isinstance(block, dict):
        return Sources()
    known = {f for f in Sources().__dataclass_fields__}
    cleaned = {k: v for k, v in block.items() if k in known and isinstance(v, str)}
    return replace(Sources(), **cleaned)


def save(sources: Sources) -> bool:
    """只覆盖 download 段，GPU 开关等其它设置原样保留。返回是否真的写进磁盘。"""
    path = _settings_file()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            raw = {}
        if not isinstance(raw, dict):
            raw = {}
        raw[SETTINGS_KEY] = {
            "origin": sources.origin,
            "origin_custom": sources.origin_custom,
            "mirror": sources.mirror,
            "mirror_custom": sources.mirror_custom,
        }
        path.write_text(json.dumps(raw, ensure_ascii=False, indent=1), encoding="utf-8")
        return True
    except Exception:
        # 目录只读之类：界面必须知道没存上，不能假装成功
        return False


def current() -> Sources:
    return load()


def reset() -> bool:
    return save(Sources())


# --------------------------------------------------------------------------- #
# 候选地址
# --------------------------------------------------------------------------- #
def host_of(url: str) -> str:
    try:
        return (urlparse(url).hostname or "").lower()
    except Exception:
        return ""


def is_github(url: str) -> bool:
    return host_of(url) in GITHUB_HOSTS


def filename_of(url: str) -> str:
    return url.split("?")[0].split("#")[0].rstrip("/").rsplit("/", 1)[-1]


def _apply_custom(template: str, url: str) -> str:
    tpl = (template or "").strip()
    if not tpl:
        return ""
    name = filename_of(url)
    try:
        if "{url}" in tpl or "{name}" in tpl:
            return tpl.format(url=url, name=name)
    except Exception:
        pass
    if tpl.endswith("/"):
        return tpl + url
    return f"{tpl.rstrip('/')}/{name}"


def _hf_url(host: str, repo: str, name: str) -> str:
    return f"{host}/{repo}/resolve/main/{name}"


def preferred_origin(url: str, cfg: Sources | None = None) -> list[str]:
    """用户指定「先去 HF 拿」时，HF 地址排在原地址前面。"""
    cfg = cfg or current()
    name = filename_of(url)
    if not is_github(url) or not name:
        return []
    if cfg.origin == "hf":
        return [_hf_url(HF_HOST, HF_REPOS[0], name)]
    if cfg.origin == "custom":
        got = _apply_custom(cfg.origin_custom, url)
        return [got] if got else []
    return []


def mirror_urls(url: str, cfg: Sources | None = None) -> list[str]:
    """镜像源给出的加速地址；直连档位返回空列表。"""
    cfg = cfg or current()
    name = filename_of(url)
    if not is_github(url) or not name:
        return []
    if cfg.mirror == "direct":
        return []
    if cfg.mirror == "hf-mirror":
        return [_hf_url(HF_MIRROR_HOST, repo, name) for repo in HF_REPOS]
    if cfg.mirror in _PROXY_PREFIX:
        return [_PROXY_PREFIX[cfg.mirror] + url]
    if cfg.mirror == "custom":
        got = _apply_custom(cfg.mirror_custom, url)
        return [got] if got else []
    # auto：实测顺序，HF 镜像最快，代理兜底
    out = [_hf_url(HF_MIRROR_HOST, repo, name) for repo in HF_REPOS]
    out.extend(prefix + url for prefix in GITHUB_PROXIES)
    return out


def candidates(url: str, cfg: Sources | None = None) -> list[str]:
    """完整候选链：指定源头 → 原地址 → 镜像，去重保序。"""
    cfg = cfg or current()
    chain = list(preferred_origin(url, cfg))
    chain.append(url)
    if host_of(url) not in DIRECT_HOSTS:
        chain.extend(mirror_urls(url, cfg))
    seen: set[str] = set()
    out: list[str] = []
    for item in chain:
        if item and item not in seen:
            seen.add(item)
            out.append(item)
    return out

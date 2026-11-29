"""GPU 加速：按需下载 CUDA 版的 PyTorch 运行时。

CPU 版 torch 跑 demucs，20 秒音频要 11 秒；换成 CUDA 版在 3060 上约 1 秒。
但 CUDA 版体积太大（Windows 的 wheel 就 2GB），不适合塞进安装包，
所以做成「用的时候再下载」：

    runtime/torch-cuda/
        torch/                          CUDA 版 torch
        torchvision/                    同版本 CUDA 版 torchvision（MDX 模型要用）
        torch-2.14.1+cu130.dist-info/

这个目录会被插到 sys.path 最前面，于是 `import torch` 拿到的是 CUDA 版，
audio-separator 的 `torch.cuda.is_available()` 自动为真，无需改它的代码。

**版本必须对齐**：torchvision 的 C++ 扩展是按 torch 版本编译的，只换 torch 不换
torchvision 会报 `operator torchvision::nms does not exist`，39 个 MDX 模型全废。
所以这里按当前装好的 torch/torchvision 版本去索引里找同版本的 CUDA 包。

必须在导入 torch 之前调用 activate()。唯一的激活点是 app.py 启动时。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

from .bootstrap import app_dir

# CUDA 版本线按显卡驱动从新到旧排。两条线都能找到 2.14.1，版本对得上。
# CUDA 13.0 需要驱动 >= 580；CUDA 12.6 需要 >= 525。
SERIES_BY_DRIVER = ((580, "cu130"), (525, "cu126"))

# 带标准 simple index 的源，用来查文件名和 sha256
INDEX_SOURCES = (
    "https://download.pytorch.org/whl/{series}",
    "https://mirror.sjtu.edu.cn/pytorch-wheels/{series}",
)

# 下载用：国内镜像优先（阿里云同步了整套 pytorch-wheels，实测 8~9 MB/s）
DOWNLOAD_HOSTS = (
    "https://mirrors.aliyun.com/pytorch-wheels/{series}",
    "https://mirror.sjtu.edu.cn/pytorch-wheels/{series}",
    "https://download.pytorch.org/whl/{series}",
)

# 需要一起装的包。torchvision 只有 6MB，但缺了 MDX 系模型全挂。
PACKAGES = ("torch", "torchvision")

RUNTIME_DIR = app_dir() / "runtime" / "torch-cuda"
DOWNLOAD_DIR = app_dir() / "runtime" / "_download"
STATE_FILE = app_dir() / "runtime" / "state.json"


# --------------------------------------------------------------------------- #
# 显卡探测（不依赖 torch —— CPU 版 torch 根本看不到显卡）
# --------------------------------------------------------------------------- #
def _nvidia_smi() -> str | None:
    exe = shutil.which("nvidia-smi")
    if not exe:
        for cand in (
            r"C:\Program Files\NVIDIA Corporation\NVSMI\nvidia-smi.exe",
            r"C:\Windows\System32\nvidia-smi.exe",
        ):
            if os.path.exists(cand):
                exe = cand
                break
    if not exe:
        return None
    try:
        out = subprocess.run(
            [exe, "--query-gpu=name,memory.total,driver_version",
             "--format=csv,noheader"],
            capture_output=True, text=True, timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return out.stdout.strip() if out.returncode == 0 else None
    except Exception:
        return None


def probe_gpu() -> dict:
    """返回 {present, name, memory_mb, driver, ok, series, reason}。"""
    raw = _nvidia_smi()
    if not raw:
        return {"present": False, "ok": False, "series": "",
                "reason": "没有检测到 NVIDIA 显卡（或驱动未安装）"}

    parts = [p.strip() for p in raw.splitlines()[0].split(",")]
    name = parts[0] if parts else "NVIDIA GPU"
    mem = driver = 0
    for p in parts[1:]:
        m = re.match(r"^(\d+)", p)
        if not m:
            continue
        if "MiB" in p:
            mem = int(m.group(1))
        else:
            driver = int(m.group(1))

    series = ""
    for need, s in SERIES_BY_DRIVER:
        if driver >= need:
            series = s
            break

    if not series:
        oldest = SERIES_BY_DRIVER[-1][0]
        return {"present": True, "name": name, "memory_mb": mem, "driver": driver,
                "ok": False, "series": "",
                "reason": f"驱动 {driver} 太旧，CUDA 加速需要 {oldest} 以上，请先更新显卡驱动"}

    return {"present": True, "name": name, "memory_mb": mem, "driver": driver,
            "ok": True, "series": series, "reason": ""}


# --------------------------------------------------------------------------- #
# 运行时状态
# --------------------------------------------------------------------------- #
def runtime_installed() -> bool:
    """CUDA 版 torch 是否已就位（只看目录，不 import）。"""
    return (RUNTIME_DIR / "torch" / "__init__.py").exists()


def runtime_version() -> str:
    for p in RUNTIME_DIR.glob("torch-*.dist-info"):
        m = re.match(r"torch-(.+)\.dist-info", p.name)
        if m:
            return m.group(1)
    return ""


# 体积缓存。算一次要遍历上万个文件，机械盘上是十几秒级的随机寻道，
# 而它只为了在界面上显示「已装 2895MB」——绝对不该每次启动都重算。
SIZE_CACHE = app_dir() / "runtime" / "size_cache.json"


def _runtime_stamp() -> str:
    """运行时目录的变更指纹：顶层子项数 + 最新 mtime。

    只看顶层、不递归 —— 递归 stat 正是要省掉的那笔开销。
    安装/卸载都会增删顶层子目录或刷新其 mtime，指纹必然变化。
    """
    try:
        entries = list(os.scandir(RUNTIME_DIR))
    except OSError:
        return "absent"
    newest = max((e.stat().st_mtime_ns for e in entries), default=0)
    return f"{len(entries)}:{newest}"


def runtime_size_mb() -> float:
    if not RUNTIME_DIR.exists():
        return 0.0

    stamp = _runtime_stamp()
    try:
        cached = json.loads(SIZE_CACHE.read_text(encoding="utf-8"))
        if cached.get("stamp") == stamp:
            return float(cached["mb"])
    except Exception:
        pass

    total = 0
    for root, _dirs, files in os.walk(RUNTIME_DIR):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    mb = total / 1048576

    try:
        SIZE_CACHE.parent.mkdir(parents=True, exist_ok=True)
        SIZE_CACHE.write_text(
            json.dumps({"stamp": stamp, "mb": mb}), encoding="utf-8"
        )
    except Exception:
        pass
    return mb


def active_backend() -> str:
    """当前实际会用到的后端：cuda / cpu。

    torch 还没导入时靠「有没有装 runtime」推测，够界面提前给个反馈。
    """
    loaded = sys.modules.get("torch")
    if loaded is not None:
        try:
            return "cuda" if loaded.cuda.is_available() else "cpu"
        except Exception:
            return "cpu"
    if not gpu_enabled():
        return "cpu"
    return "cuda" if runtime_installed() else "cpu"


def quick_backend_text() -> str:
    """秒级给出的设备描述，不导入 torch（CUDA 版 torch 导入要好几秒）。"""
    if not gpu_enabled():
        return "CPU（加速已关闭）"
    info = probe_gpu()
    if not info.get("present"):
        return "CPU"
    if not info.get("ok"):
        return "CPU · 驱动过旧"
    if runtime_installed():
        return f"CUDA · {info.get('name', 'NVIDIA GPU')}"
    return "CPU"


# --------------------------------------------------------------------------- #
# 激活
# --------------------------------------------------------------------------- #
def _settings_file() -> Path:
    return app_dir() / ".cache" / "settings.json"


def load_settings() -> dict:
    try:
        return json.loads(_settings_file().read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_settings(data: dict) -> None:
    path = _settings_file()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        merged = load_settings()
        merged.update(data)
        path.write_text(json.dumps(merged, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception:
        pass


def gpu_enabled() -> bool:
    """用户是否允许使用 GPU（默认允许；没装 runtime 时自然退回 CPU）。"""
    return load_settings().get("gpu", "auto") != "off"


def activate() -> dict:
    """在导入 torch 之前调用，返回激活结果供启动日志展示。

    三种情况：
      - 用户关掉了 GPU → 屏蔽显卡，强制 CPU
      - runtime 已装 → 优先加载它
      - 没装 → 什么都不做，用内置的 CPU 版
    """
    if not gpu_enabled():
        os.environ["CUDA_VISIBLE_DEVICES"] = ""  # 最干净的强制 CPU 手段
        return {"backend": "cpu", "reason": "设置里已关闭 GPU 加速"}

    if not runtime_installed():
        return {"backend": "cpu", "reason": "未安装 CUDA 运行时"}

    if "torch" in sys.modules:
        return {"backend": active_backend(), "reason": "torch 已加载，无法切换"}

    # Windows 上必须先放行 DLL 搜索目录，否则 import 时找不到 cudnn/cublas
    if hasattr(os, "add_dll_directory"):
        for d in (RUNTIME_DIR / "torch" / "lib", RUNTIME_DIR / "torch" / "bin"):
            if d.exists():
                try:
                    os.add_dll_directory(str(d))
                except OSError:
                    pass

    sys.path.insert(0, str(RUNTIME_DIR))
    return {"backend": "cuda", "reason": f"已加载 CUDA 运行时 {runtime_version()}"}


def deactivate() -> None:
    p = str(RUNTIME_DIR)
    if p in sys.path:
        sys.path.remove(p)


# --------------------------------------------------------------------------- #
# 解析：找到和当前环境版本对齐的 CUDA 包
# --------------------------------------------------------------------------- #
def _py_tag() -> str:
    return f"cp{sys.version_info.major}{sys.version_info.minor}"


def _installed_versions() -> dict:
    """读当前装好的 torch / torchvision 版本号（不含 +cpu 后缀）。"""
    import importlib.metadata as md

    out = {}
    for pkg in PACKAGES:
        try:
            out[pkg] = md.version(pkg).split("+")[0]
        except Exception:
            out[pkg] = ""
    return out


def _vk(v: str) -> tuple:
    nums = re.findall(r"\d+", v.split("+")[0])
    return tuple(int(x) for x in nums[:4])


def resolve_packages(series: str | None = None) -> list[dict]:
    """在索引里找出 torch / torchvision 的 CUDA wheel。

    优先对齐当前安装的版本（torchvision 的 C++ 扩展对 torch 版本很敏感），
    找不到就退而取该 CUDA 线的最新版，并在返回里标出 mismatch。

    返回 [{package, version, name, size, sha256, urls, exact}]
    """
    import requests

    series = series or (probe_gpu().get("series") or SERIES_BY_DRIVER[0][1])
    tag = _py_tag()
    want = _installed_versions()
    found: dict[str, dict] = {}
    errors: list[str] = []

    for pkg in PACKAGES:
        candidates: list[tuple[tuple, dict]] = []
        for src in INDEX_SOURCES:
            url = src.format(series=series) + f"/{pkg}/"
            try:
                resp = requests.get(url, timeout=(10, 40))
                if resp.status_code != 200:
                    errors.append(f"{pkg}@{_host_of(url)}: HTTP {resp.status_code}")
                    continue
            except Exception as exc:
                errors.append(f"{pkg}@{_host_of(url)}: {type(exc).__name__}")
                continue

            pattern = re.compile(
                r'href="([^"]*' + re.escape(pkg) + r'-(\d[\w.]*?)(?:%2B|\+)'
                + re.escape(series) + "-" + tag + "-" + tag
                + r'-(?:win_amd64|win32)\.whl)(?:#sha256=([0-9a-f]{64}))?"'
            )
            for m in pattern.finditer(resp.text):
                href, version, sha = m.group(1), m.group(2), m.group(3)
                fname = href.rsplit("/", 1)[-1]
                candidates.append((_vk(version), {
                    "package": pkg,
                    "version": version,
                    "series": series,
                    "name": fname.replace("%2B", "+"),
                    "encoded_name": fname,
                    "sha256": sha or "",
                    "exact": version == want.get(pkg),
                    "urls": _download_urls(series, fname, href),
                }))
            if candidates:
                break  # 拿到一份完整列表就够了

        if not candidates:
            continue
        # 精确匹配优先，否则取最新
        exact = [c for c in candidates if c[1]["exact"]]
        if exact:
            found[pkg] = max(exact, key=lambda c: c[0])[1]
        else:
            best = max(candidates, key=lambda c: c[0])[1]
            best["exact"] = False
            found[pkg] = best

    if "torch" not in found:
        raise RuntimeError(
            f"在镜像里没找到适配 Python {_py_tag()} 的 CUDA 版 torch。\n"
            + "\n".join("  " + e for e in errors[:6])
        )

    return [found[p] for p in PACKAGES if p in found]


def _host_of(url: str) -> str:
    from urllib.parse import urlparse

    return urlparse(url).hostname or url[:30]


def _download_urls(series: str, encoded_name: str, official_href: str) -> list[str]:
    """候选下载地址：国内镜像在前，官方在后。

    文件名在 pytorch-wheels 的各个镜像里完全一致，直接换域名即可。
    """
    out = [h.format(series=series) + "/" + encoded_name for h in DOWNLOAD_HOSTS]
    href = official_href.split("#")[0]
    if href.startswith("http") and href not in out:
        out.append(href)
    return out


def total_download_bytes(packages: list[dict] | None = None) -> int:
    """估算需要下载的字节数（给界面显示进度用）。"""
    import requests

    total = 0
    for p in packages or resolve_packages():
        if p.get("size"):
            total += p["size"]
            continue
        for url in p["urls"]:
            try:
                head = requests.head(url, timeout=(8, 20), allow_redirects=True)
                if head.status_code == 200:
                    p["size"] = int(head.headers.get("content-length") or 0)
                    break
            except Exception:
                continue
        total += p.get("size", 0)
    return total


# --------------------------------------------------------------------------- #
# 安装
# --------------------------------------------------------------------------- #
def install(progress=None, packages: list[dict] | None = None) -> dict:
    """下载并解压 CUDA 运行时。

    progress(stage, done, total) 用于界面进度。失败抛异常，
    已下载的 .whl 会保留，重试时不会重下。
    """
    from .downloads import fetch_from

    pkgs = packages or resolve_packages()
    total_bytes = sum(p.get("size") or 0 for p in pkgs)

    def report(stage: str, done: int, total: int) -> None:
        if progress:
            try:
                progress(stage, done, total)
            except Exception:
                pass

    DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
    done_bytes = 0

    for pkg in pkgs:
        whl = DOWNLOAD_DIR / pkg["name"]
        size = pkg.get("size") or 0
        label = f"下载 {pkg['package']} {pkg['version']}"

        if whl.exists() and (not size or whl.stat().st_size == size):
            done_bytes += whl.stat().st_size  # 上次已下好
            continue

        base = done_bytes

        def on_chunk(d: int, t: int, base=base, label=label) -> None:
            report(label, base + d, total_bytes)

        fetch_from(pkg["urls"], whl, progress=on_chunk)
        done_bytes += whl.stat().st_size

        if pkg.get("sha256") and _sha256(whl) != pkg["sha256"]:
            whl.unlink(missing_ok=True)
            raise RuntimeError(f"{pkg['package']} 校验失败（sha256 不匹配），请重试")

    report("解压", 0, len(pkgs))
    for i, pkg in enumerate(pkgs, 1):
        _extract(DOWNLOAD_DIR / pkg["name"], lambda s, d, t: report("解压", i - 1, len(pkgs)))
        report("解压", i, len(pkgs))

    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(
        json.dumps({
            "series": pkgs[0].get("series", "") if pkgs else "",
            "versions": {p["package"]: p["version"] for p in pkgs},
            "installed_at": _now(),
        }, ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
    # 装好就清掉 whl，省 2GB 磁盘
    shutil.rmtree(DOWNLOAD_DIR, ignore_errors=True)
    return {"versions": {p["package"]: p["version"] for p in pkgs},
            "size_mb": runtime_size_mb()}


def _sha256(path: Path) -> str:
    import hashlib

    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(4 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _extract(whl: Path, report) -> None:
    """把 wheel 全部解压进 RUNTIME_DIR。

    不做「只挑几个包」的过滤：torchvision 在 Windows 上的 DLL 放在
    torchvision.libs/，torch 的在 torch/lib/，任何白名单都可能漏掉，
    漏一个就是 `import torch` 直接失败。多解几个纯 Python 依赖只多几十 MB，
    反正这个目录在 sys.path 最前面，版本更旧也不影响。
    """
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(whl) as zf:
        members = zf.infolist()
        total = len(members)
        for i, item in enumerate(members, 1):
            zf.extract(item, RUNTIME_DIR)
            if i % 300 == 0 or i == total:
                report("解压", i, total)

    if not (RUNTIME_DIR / "torch" / "__init__.py").exists():
        raise RuntimeError("解压出来的内容不对，没找到 torch 包")


def uninstall() -> bool:
    """删掉 CUDA 运行时，腾出 5GB 空间。"""
    if "torch" in sys.modules and runtime_installed():
        return False  # 正用着，删了会崩；重启程序后再删
    shutil.rmtree(RUNTIME_DIR, ignore_errors=True)
    shutil.rmtree(DOWNLOAD_DIR, ignore_errors=True)
    STATE_FILE.unlink(missing_ok=True)
    return True


def _now() -> str:
    import datetime

    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M")


def describe() -> dict:
    """给界面用的一站式状态。"""
    gpu = probe_gpu()
    return {
        "gpu": gpu,
        "installed": runtime_installed(),
        "version": runtime_version(),
        "size_mb": round(runtime_size_mb(), 1),
        "enabled": gpu_enabled(),
        "backend": active_backend(),
    }

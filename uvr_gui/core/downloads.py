"""下载加速：模型权重的多源回退。

UVR 的模型几乎都托管在 GitHub Releases，国内直连经常被重置。可选的两类加速：

1. **HuggingFace 镜像**（默认优先）
   `lainlives/audio-separator-models` 把 UVR 的 300 多个模型文件平铺在根目录，
   文件名和 GitHub Releases 完全一致，所以只要替换域名即可。

2. **GitHub 加速代理**（兜底）
   路径前缀式转发，对 HF 镜像里没有的文件（如 Demucs 官方的 fbaipublicfiles 权重）有效。

具体先用哪个、自定义到哪，由 ``core/sources.py`` 的偏好决定 —— 用户在
「设置 → 下载源」里能改，这里只管按候选链逐个试。

另有两处关键优化：

* **失败的域名会被记住**。169 个模型逐个下载时，如果每个都先等一次超时，
  光是等待就要几十分钟。原地址失败一次就不再直连；镜像连续失败两次，
  本次会话内跳过（换个设置或重启即恢复）。
* **下载到 .part 再改名**，中途断开不会留下一个看着像“已下载”的残缺文件。
"""

from __future__ import annotations

import os
import time
from pathlib import Path

from . import sources

# 首包探测超时：够快够用，避免卡在每首歌几十秒
PROBE_TIMEOUT = 8
# 单块读取超时
READ_TIMEOUT = 60

# 同一域名连续失败这么多次就跳过（本次会话内）
DEAD_AFTER = 2

# 界面上「测试连通性」用的样本：随便一个真实存在的模型文件，只拉 2KB
PROBE_FILE = "UVR-MDX-NET-Inst_HQ_3.onnx"
PROBE_URL = (
    "https://github.com/TRvlvr/model_repo/releases/download/all_public_uvr_models/"
    + PROBE_FILE
)

_dead_hosts: set[str] = set()
_host_failures: dict[str, int] = {}
_installed = False


# --------------------------------------------------------------------------- #
# 候选地址
# --------------------------------------------------------------------------- #
def _host(url: str) -> str:
    return sources.host_of(url)


def _filename_of(url: str) -> str:
    return sources.filename_of(url)


def mirror_candidates(url: str, cfg: sources.Sources | None = None) -> list[str]:
    """给出一个 URL 的候选下载地址，按优先级排序。

    原地址永远在第一位（能直连就最快），除非用户在「模型源头」里指定了别的站点；
    GitHub 的地址额外追加镜像与加速代理。
    """
    return sources.candidates(url, cfg)


# --------------------------------------------------------------------------- #
# 通用下载
# --------------------------------------------------------------------------- #
def fetch(
    url: str,
    dest: str | Path,
    *,
    progress: "callable | None" = None,
    timeout_first: int = PROBE_TIMEOUT,
) -> int:
    """把 url 下载到 dest，失败自动切换镜像。返回写入字节数。"""
    return fetch_from(mirror_candidates(url), dest, progress=progress,
                      timeout_first=timeout_first, origin=url)


def fetch_from(
    candidates: list[str],
    dest: str | Path,
    *,
    progress: "callable | None" = None,
    timeout_first: int = PROBE_TIMEOUT,
    origin: str | None = None,
) -> int:
    """按给定顺序尝试候选地址，第一个成功即返回。返回写入字节数。

    progress(done, total) 每次收到数据时回调，total 可能为 0（服务器没给长度）。
    """
    import requests

    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    origin = origin or (candidates[0] if candidates else "")

    errors: list[str] = []
    for candidate in candidates:
        host = _host(candidate)
        # 直连已被证明不通的域名，不再浪费时间
        if candidate == origin and host in _dead_hosts:
            continue
        # 镜像连续失败多次，本次会话内也不再试
        if candidate != origin and _is_dead(host):
            continue
        try:
            written = _download(requests, candidate, tmp, dest, progress, timeout_first)
            _note_success(host)
            return written
        except Exception as exc:
            errors.append(f"{_short(candidate)}: {type(exc).__name__} {exc}")
            _cleanup(tmp)
            _note_failure(host)
            # 原地址失败 → 记下这个域名，后续同域名的文件直接走镜像
            if candidate == origin and sources.is_github(candidate):
                _dead_hosts.add(host)
    if not errors:
        raise RuntimeError(
            "没有可尝试的下载地址：候选都被标记为不可用了。"
            "换个下载源或重启程序即可重试。"
        )
    hint = (
        "\n提示：可在「设置 → 下载源」里换一个镜像，或填自定义地址（支持 {url}/{name} 占位符）。"
    )
    raise RuntimeError("全部下载源都失败：\n  " + "\n  ".join(errors) + hint)


def _download(requests, url, tmp: Path, dest: Path, progress, timeout_first) -> int:
    with requests.get(
        url, stream=True, timeout=(timeout_first, READ_TIMEOUT), allow_redirects=True
    ) as resp:
        if resp.status_code != 200:
            raise RuntimeError(f"HTTP {resp.status_code}")

        total = int(resp.headers.get("content-length") or 0)
        done = 0
        with open(tmp, "wb") as f:
            for chunk in resp.iter_content(chunk_size=1 << 20):
                if not chunk:
                    continue
                f.write(chunk)
                done += len(chunk)
                if progress:
                    try:
                        progress(done, total)
                    except Exception:
                        pass

    # 只在「下得不够」时判失败。服务器若返回 gzip，content-length 是压缩后大小，
    # 而 iter_content 给的是解压后的数据，done 反而会大于 total。
    if total and done < total:
        raise RuntimeError(f"文件不完整（{done}/{total} 字节）")

    # 下载到 .part 再改名：中途失败不会留下一个看着像“已下载”的残缺文件
    os.replace(tmp, dest)
    return done


def probe(url: str, timeout: int = PROBE_TIMEOUT) -> tuple[bool, str]:
    """只拉前 2KB 判断这条地址通不通，返回 (是否可用, 说明)。"""
    import requests

    started = time.time()
    try:
        with requests.get(
            url,
            stream=True,
            timeout=(timeout, timeout),
            headers={"Range": "bytes=0-2047"},
            allow_redirects=True,
        ) as resp:
            if resp.status_code not in (200, 206):
                return False, f"HTTP {resp.status_code}"
            chunk = next(resp.iter_content(chunk_size=2048), b"")
            elapsed = (time.time() - started) * 1000
            if not chunk:
                return False, "响应为空"
            return True, f"{elapsed:.0f} ms"
    except Exception as exc:
        return False, type(exc).__name__


def probe_sources(cfg: sources.Sources | None = None, timeout: int = PROBE_TIMEOUT):
    """把样本文件在当前设置下的候选链跑一遍，返回 [(地址, 是否可用, 说明)]。"""
    return [
        (url, *probe(url, timeout)) for url in mirror_candidates(PROBE_URL, cfg)
    ]


def _cleanup(path: Path) -> None:
    try:
        if path.exists():
            path.unlink()
    except OSError:
        pass


def _short(url: str) -> str:
    return _host(url) or url[:40]


def _note_failure(host: str) -> None:
    if host:
        _host_failures[host] = _host_failures.get(host, 0) + 1


def _note_success(host: str) -> None:
    _host_failures.pop(host, None)


def _is_dead(host: str) -> bool:
    return _host_failures.get(host, 0) >= DEAD_AFTER


# --------------------------------------------------------------------------- #
# 给 audio-separator 打补丁
# --------------------------------------------------------------------------- #
def install_download_mirrors() -> bool:
    """替换 Separator 的下载实现，加上镜像回退。返回是否安装成功。"""
    global _installed
    if _installed:
        return True
    try:
        from audio_separator.separator import Separator

        def patched(self, url, output_path):
            if os.path.isfile(output_path) and os.path.getsize(output_path) > 1024:
                return
            _cleanup(Path(str(output_path) + ".part"))
            try:
                self.logger.info(f"下载 {_filename_of(url) or url}")
                fetch(url, output_path, progress=_log_progress(self.logger))
                self.logger.info("下载完成")
            except Exception:
                _cleanup(Path(str(output_path) + ".part"))
                _cleanup(Path(output_path))
                raise

        Separator.download_file_if_not_exists = patched
        _installed = True
        return True
    except Exception:
        return False


def _log_progress(logger):
    """把下载进度写进日志，每 10% 一条，避免刷屏。"""
    state = {"last": -1, "t0": 0.0}

    def cb(done: int, total: int) -> None:
        if not total:
            return
        pct = min(100, done * 100 // total)  # gzip 会让 done 超过 total
        if pct // 10 == state["last"] // 10:
            return
        state["last"] = pct
        now = time.time()
        speed = ""
        if state["t0"] and now > state["t0"]:
            speed = f" · {done / 1024 / 1024 / (now - state['t0']):.1f} MB/s"
        elif not state["t0"]:
            state["t0"] = now
        logger.info(f"  {pct}%  {done / 1048576:.0f}/{total / 1048576:.0f} MB{speed}")

    return cb


def reset_host_cache() -> None:
    """清掉「这条道不通」的记忆（用户换了设置或换了网络后应该重试）。"""
    _dead_hosts.clear()
    _host_failures.clear()


def dead_hosts() -> set[str]:
    return set(_dead_hosts)

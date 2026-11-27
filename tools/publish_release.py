#!/usr/bin/env python
"""把当前版本发到 GitHub Release：建 tag、写说明、传产物。

用法：
    python tools/publish_release.py --notes docs/release-notes/v1.2.1B.md
    python tools/publish_release.py --tag v1.2.1C --notes ... --asset dist/xxx.zip

默认从 `uvr_gui.__version__` 取标签（`1.2.1B` → `v1.2.1B`），
默认上传 `dist/installer/*-setup.exe` 与 `dist/UVR-Studio-*.zip`。

认证走 Windows 凭证管理器里的 `git:https://github.com`（就是 git push 用的那个
Token），只在内存里读，不打印、不落盘。没有该凭证时给 `--token` 或设 `GITHUB_TOKEN`。

产物名**不能带空格**：GitHub 会把空格自动换成点，README 里的链接就对不上了。
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO = "wioaa/uvr-studio"


# --------------------------------------------------------------------------- #
# 凭证
# --------------------------------------------------------------------------- #
class _Cred(ctypes.Structure):
    _fields_ = [
        ("Flags", ctypes.c_uint32),
        ("Type", ctypes.c_uint32),
        ("TargetName", ctypes.c_wchar_p),
        ("Comment", ctypes.c_wchar_p),
        ("LastWritten", ctypes.c_uint64),
        ("CredentialBlobSize", ctypes.c_uint32),
        ("CredentialBlob", ctypes.POINTER(ctypes.c_byte)),
        ("Persist", ctypes.c_uint32),
        ("AttributeCount", ctypes.c_uint32),
        ("Attributes", ctypes.c_void_p),
        ("TargetAlias", ctypes.c_wchar_p),
        ("UserName", ctypes.c_wchar_p),
    ]


def read_credential(target: str = "git:https://github.com") -> str:
    """从 Windows 凭证管理器直读 token。

    `git credential fill` 在这台机器上不可用：GCM 拉不起 PortableGit 的 sh.exe。
    """
    if os.name != "nt":
        raise RuntimeError("只支持 Windows 凭证管理器；请改用 --token 或 GITHUB_TOKEN")
    api = ctypes.windll.advapi32
    ptr = ctypes.POINTER(_Cred)()
    if not api.CredReadW(target, 1, 0, ctypes.byref(ptr)):
        raise RuntimeError(f"凭证管理器里没有 {target}")
    try:
        raw = ctypes.string_at(ptr.contents.CredentialBlob, ptr.contents.CredentialBlobSize)
    finally:
        api.CredFree(ptr)
    return raw.decode("utf-16-le").strip("\x00").strip()


# --------------------------------------------------------------------------- #
# API
# --------------------------------------------------------------------------- #
def _request(url: str, token: str, method: str = "GET", payload: dict | None = None):
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "uvr-studio-release",
    }
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            body = resp.read()
            return resp.status, (json.loads(body) if body else {})
    except urllib.error.HTTPError as exc:
        body = exc.read()
        try:
            return exc.code, json.loads(body)
        except Exception:
            return exc.code, {"raw": body[:300].decode("utf-8", "replace")}


def upload_asset(token: str, upload_url: str, path: Path, verbose: bool = True) -> dict:
    size = path.stat().st_size
    url = upload_url.split("{")[0] + "?name=" + urllib.parse.quote(path.name)
    started = time.time()
    sent = {"n": 0, "mark": 0.0}

    def body():
        with path.open("rb") as fh:
            while True:
                chunk = fh.read(1024 * 1024)
                if not chunk:
                    break
                sent["n"] += len(chunk)
                now = time.time()
                if verbose and now - sent["mark"] > 5:
                    sent["mark"] = now
                    mb = sent["n"] / 1048576
                    pct = sent["n"] * 100 / size
                    speed = mb / max(now - started, 0.01)
                    print(f"    {pct:5.1f}%  {mb:6.1f}/{size/1048576:.1f} MB  {speed:.1f} MB/s",
                          flush=True)
                yield chunk

    req = urllib.request.Request(
        url,
        data=body(),
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "Content-Type": "application/octet-stream",
            "Content-Length": str(size),
            "User-Agent": "uvr-studio-release",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=1800) as resp:
        return json.loads(resp.read() or b"{}")


# --------------------------------------------------------------------------- #
# 主流程
# --------------------------------------------------------------------------- #
def default_assets() -> list[Path]:
    found: list[Path] = []
    found += sorted((ROOT / "dist/installer").glob("*-setup.exe"))
    found += sorted((ROOT / "dist").glob("UVR-Studio-*.zip"))
    return found


def main() -> int:
    ap = argparse.ArgumentParser(description="发布 GitHub Release")
    ap.add_argument("--tag", help="默认 v<__version__>")
    ap.add_argument("--name", help="Release 标题，默认 `UVR Studio <tag>`")
    ap.add_argument("--notes", help="Release 说明的 markdown 文件")
    ap.add_argument("--asset", action="append", help="要上传的文件，可重复；默认扫 dist")
    ap.add_argument("--token", help="GitHub Token；默认读 Windows 凭证或 GITHUB_TOKEN")
    ap.add_argument("--draft", action="store_true", help="建为草稿")
    ap.add_argument("--commit", default="main", help="tag 指向哪个分支，默认 main")
    args = ap.parse_args()

    sys.path.insert(0, str(ROOT))
    from uvr_gui import __version__

    tag = args.tag or f"v{__version__}"
    name = args.name or f"UVR Studio {tag}"
    body = ""
    if args.notes:
        body = Path(args.notes).read_text(encoding="utf-8")

    assets = [Path(p) for p in args.asset] if args.asset else default_assets()
    for p in assets:
        if " " in p.name:
            print(f"产物名不能带空格（GitHub 会换成点）：{p.name}")
            return 2

    token = args.token or os.environ.get("GITHUB_TOKEN") or read_credential()

    code, rel = _request(f"https://api.github.com/repos/{REPO}/releases/tags/{tag}", token)
    if code == 404:
        print(f"创建 Release {tag}")
        code, rel = _request(
            f"https://api.github.com/repos/{REPO}/releases",
            token,
            "POST",
            {
                "tag_name": tag,
                "target_commitish": args.commit,
                "name": name,
                "body": body,
                "draft": args.draft,
                "prerelease": False,
            },
        )
        if code not in (200, 201):
            print("  失败:", code, rel)
            return 1
    elif code == 200:
        print(f"Release 已存在，只补产物：{rel.get('html_url')}")
        if body:
            _request(f"https://api.github.com/repos/{REPO}/releases/{rel['id']}", token,
                     "PATCH", {"body": body})
    else:
        print("取 Release 失败:", code, rel)
        return 1

    print("  ", rel.get("html_url"))
    upload_url = rel["upload_url"]
    existing = {a["name"] for a in (rel.get("assets") or [])}

    failed = 0
    for path in assets:
        if not path.exists():
            print(f"跳过（不存在）: {path}")
            continue
        if path.name in existing:
            print(f"已存在，跳过: {path.name}")
            continue
        print(f"上传 {path.name}（{path.stat().st_size/1048576:.1f} MB）")
        try:
            got = upload_asset(token, upload_url, path)
            print(f"    ok  {got.get('name')}")
        except Exception as exc:  # noqa: BLE001
            print("    失败:", type(exc).__name__, str(exc)[:200])
            failed += 1

    print("\n=== 结果 ===")
    _, rel = _request(f"https://api.github.com/repos/{REPO}/releases/tags/{tag}", token)
    print(rel.get("html_url"))
    for a in rel.get("assets") or []:
        print(f"  {a['name']}  {a['size']/1048576:.1f} MB")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

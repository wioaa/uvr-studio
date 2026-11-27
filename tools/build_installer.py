#!/usr/bin/env python
"""用 Inno Setup 打安装包。

用法：
    python tools/build_installer.py            # 标准压缩
    python tools/build_installer.py --fast     # lzma2/normal，编译快一半
    python tools/build_installer.py --skip-licenses   # 复用上次收集的许可证

前置：先跑 `python tools/build.py` 产出 dist/UVR Studio，且本机装有 Inno Setup 6。
产物：dist/installer/UVR-Studio-<版本>-setup.exe
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ISS = ROOT / "installer" / "uvr_studio.iss"
DIST_APP = ROOT / "dist" / "UVR Studio"
OUT_DIR = ROOT / "dist" / "installer"
COLLECT = ROOT / "tools" / "collect_licenses.py"

ISCC_CANDIDATES = (
    Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Inno Setup 6" / "ISCC.exe",
    Path(r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"),
    Path(r"C:\Program Files\Inno Setup 6\ISCC.exe"),
)


def read_version() -> str:
    text = (ROOT / "uvr_gui" / "__init__.py").read_text(encoding="utf-8")
    m = re.search(r'__version__\s*=\s*"([^"]+)"', text)
    if not m:
        raise SystemExit("读不到 uvr_gui/__init__.py 里的 __version__")
    return m.group(1)


def numeric_version(version: str) -> str:
    """1.2.1B -> 1.2.1.0。Inno 的 VersionInfo 只认数字段。"""
    digits = re.findall(r"\d+", version)
    while len(digits) < 4:
        digits.append("0")
    return ".".join(digits[:4])


def find_iscc() -> Path:
    for path in ISCC_CANDIDATES:
        if path.is_file():
            return path
    on_path = shutil.which("ISCC") or shutil.which("iscc")
    if on_path:
        return Path(on_path)
    raise SystemExit(
        "找不到 ISCC.exe。装一个 Inno Setup 6：\n"
        "    winget install --id JRSoftware.InnoSetup -e --scope user\n"
        "或从 https://jrsoftware.org/isdl.php 下载。"
    )


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fast", action="store_true", help="lzma2/normal，编译更快、体积略大")
    ap.add_argument("--skip-licenses", action="store_true", help="跳过许可证收集")
    args = ap.parse_args()

    version = read_version()
    numeric = numeric_version(version)
    print(f"版本：{version}（VersionInfo {numeric}）")

    exe = DIST_APP / "UVR Studio.exe"
    if not exe.is_file():
        raise SystemExit(f"没有找到 {exe}\n先跑：python tools/build.py")
    print(f"程序目录：{DIST_APP}")

    if not args.skip_licenses:
        print("收集第三方许可证…")
        rc = subprocess.call([sys.executable, str(COLLECT)])
        if rc != 0:
            raise SystemExit(f"许可证收集失败（exit {rc}）")
    elif not (ROOT / "installer" / "licenses").is_dir():
        raise SystemExit("没有 installer/licenses，去掉 --skip-licenses 先跑一次")

    iscc = find_iscc()
    print(f"ISCC：{iscc}")

    defines = [f"/DAppVersion={version}", f"/DAppVersionNumeric={numeric}"]
    if args.fast:
        defines.append("/DCompression=lzma2/normal")
    cmd = [str(iscc), *defines, str(ISS)]

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    started = time.time()
    print("编译安装包…（几 GB 的 lzma2 压缩，慢是正常的）")
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    output = (proc.stdout or "") + (proc.stderr or "")

    if proc.returncode != 0:
        print(output[-4000:])
        raise SystemExit(f"ISCC 失败（exit {proc.returncode}）")

    # ISCC 成功时只吐几行，挑出关键信息
    for line in output.splitlines():
        if "Successful" in line or "Output" in line or "Compressed" in line:
            print("  " + line.strip())

    target = OUT_DIR / f"UVR-Studio-{version}-setup.exe"
    if not target.is_file():
        matches = sorted(OUT_DIR.glob("*.exe"), key=lambda p: p.stat().st_mtime)
        if not matches:
            raise SystemExit("编译成功但没找到产物")
        target = matches[-1]

    size_mb = target.stat().st_size / 1024 / 1024
    print(f"\n完成，用时 {time.time() - started:.0f} 秒")
    print(f"产物：{target}（{size_mb:.1f} MB）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

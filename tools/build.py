#!/usr/bin/env python
"""一键打包 UVR Studio。

用法：
    python tools/build.py              # 完整打包
    python tools/build.py --keep       # 复用上次的 build 缓存（只重跑 COLLECT）
    python tools/build.py --zip        # 打包后额外压成 zip 方便分发
    python tools/build.py --no-verify  # 跳过打包后的自检

产物：dist/UVR Studio/UVR Studio.exe

要点：PyInstaller 先输出到 .build_dist/，再把 exe / _internal / README
搬进 dist/UVR Studio。models / outputs / runtime / logs / .cache 原地保留 ——
直接让 PyInstaller 写 dist 会把用户的 CUDA 运行时（2.9GB）删掉。
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT / "uvr_studio.spec"
DIST = ROOT / "dist"
APP_NAME = "UVR Studio"

# PyInstaller 的产物先落这里，再整体搬进 dist。
# 不能让 PyInstaller 直接写 dist：COLLECT 阶段它会 rmtree 掉整个输出目录，
# 把 models / runtime 这些用户资产一起带走（2.9GB 的 CUDA 运行时删一次要重装一次）。
STAGE = ROOT / ".build_dist"

# 打包时不能碰的目录：都是运行时才产生、且重新获取成本很高的东西
USER_DATA = ("models", "outputs", "runtime", "logs", ".cache")


def _put_aside(path: Path) -> Path | None:
    """删不掉的文件就改名让位。

    Windows 上被进程映射着的 exe 无法删除、也无法覆盖（sharing violation），
    但**可以重命名** —— 靠这个就能在不重启的情况下换新版本。
    """
    stamp = int(time.time())
    aside_dir = ROOT / ".tmp" / "stale"
    aside_dir.mkdir(parents=True, exist_ok=True)
    for i in range(20):
        aside = aside_dir / f"{path.name}.{stamp}.{i}"
        try:
            path.rename(aside)
            return aside
        except OSError:
            continue
    return None


def _drop(path: Path) -> bool:
    """尽力删掉一个路径，返回是否已经腾空。"""
    if not path.exists():
        return True
    try:
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink()
        return True
    except OSError:
        pass
    aside = _put_aside(path)
    if aside is not None:
        print(f"      被占用的 {path.name} 已移到 {aside.relative_to(ROOT)}")
        return True
    return False


def sync_to_dist(stage_app: Path) -> Path:
    """把暂存目录里的生成物搬进 dist，用户数据一个不碰。

    同盘 rename 是秒级的，比 copytree 900MB 快一个数量级；
    跨盘或权限问题才退回复制。
    """
    target = DIST / APP_NAME
    target.mkdir(parents=True, exist_ok=True)

    for child in sorted(stage_app.iterdir()):
        if child.name in USER_DATA:
            continue
        dest = target / child.name
        if not _drop(dest):
            raise OSError(f"无法腾出 {dest}")
        try:
            child.rename(dest)
        except OSError:
            if child.is_dir():
                shutil.copytree(child, dest)
            else:
                shutil.copy2(child, dest)
    return target


def make_zip(target_app: Path) -> Path:
    """压成 zip，跳过 models / outputs / runtime 等运行时目录。

    文件名带版本号且不含空格：GitHub Release 会把产物名里的空格替换成点，
    上传后 `UVR Studio.zip` 会变成 `UVR.Studio.zip`，README 的链接就对不上了。
    """
    import zipfile

    from uvr_gui import __version__

    archive = DIST / f"UVR-Studio-{__version__}.zip"
    for stale in DIST.glob("UVR*Studio*.zip"):
        if stale != archive:
            _drop(stale)
    if archive.exists():
        _drop(archive)

    n = 0
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for root, dirs, files in os.walk(target_app):
            rel_root = Path(root).relative_to(target_app)
            if rel_root == Path("."):
                dirs[:] = [d for d in dirs if d not in USER_DATA]
            for name in files:
                full = Path(root) / name
                z.write(full, Path(APP_NAME) / rel_root / name)
                n += 1
    print(f"      {archive} ({human(archive.stat().st_size)}, {n} 个文件)")
    return archive


def human(size: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024:
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


def dir_size(path: Path) -> int:
    total = 0
    for r, _d, files in os.walk(path):
        for f in files:
            try:
                total += (Path(r) / f).stat().st_size
            except OSError:
                pass
    return total


def ensure_ffmpeg() -> Path:
    """确保 bin/ffmpeg.exe 存在 —— 它会被打进安装包。"""
    name = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    target = ROOT / "bin" / name
    if target.exists():
        return target

    print("      bin/ffmpeg.exe 不存在，从 imageio-ffmpeg 取…")
    import imageio_ffmpeg

    src = Path(imageio_ffmpeg.get_ffmpeg_exe())
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(src, target)  # 硬链接，不额外占空间
    except OSError:
        shutil.copy2(src, target)
    print(f"      已就绪：{target} ({human(target.stat().st_size)})")
    return target


def ensure_icon() -> Path:
    ico = ROOT / "uvr_gui" / "assets" / "app.ico"
    if not ico.exists():
        print("[2/5] 图标缺失，重新生成…")
        subprocess.run([sys.executable, str(ROOT / "tools" / "make_icon.py")], check=True)
    return ico


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep", action="store_true", help="保留上次的 build / dist（默认清掉）")
    ap.add_argument("--zip", action="store_true", help="打包后压缩成 zip")
    ap.add_argument("--no-verify", action="store_true", help="跳过打包后的自检")
    args = ap.parse_args()

    try:
        import PyInstaller  # noqa: F401
    except ImportError:
        print("缺少 PyInstaller，请先运行：python -m pip install pyinstaller")
        return 1

    print("[1/5] 检查 ffmpeg 和图标…")
    ensure_ffmpeg()
    ensure_icon()
    print(f"      ffmpeg: {ROOT / 'bin' / 'ffmpeg.exe'}")

    if args.keep:
        print("[2/5] 保留上次产物（加 --keep 时不清）")
    else:
        print("[2/5] 清理 build…")
        shutil.rmtree(ROOT / "build", ignore_errors=True)

    print("[3/5] 开始打包（约 4 分钟）…")
    t0 = time.time()
    cmd = [sys.executable, "-m", "PyInstaller", str(SPEC), "--noconfirm",
           "--distpath", str(STAGE), "--workpath", str(ROOT / "build")]
    proc = subprocess.run(cmd, cwd=str(ROOT))
    if proc.returncode != 0:
        print(f"\n打包失败，退出码 {proc.returncode}")
        return proc.returncode

    stage_app = STAGE / APP_NAME
    stage_exe = stage_app / f"{APP_NAME}.exe"
    if not stage_exe.exists():
        print(f"\n打包结束但没找到 {stage_exe}")
        return 1

    # 附一份使用说明，方便直接发给别人
    readme = ROOT / "README.md"
    if readme.exists():
        shutil.copy2(readme, stage_app / "README.md")

    out_dir = sync_to_dist(stage_app)
    exe = out_dir / f"{APP_NAME}.exe"
    if not exe.exists():
        print(f"\n同步后没找到 {exe}")
        return 1

    ok = True
    if not args.no_verify:
        print("[4/5] 自检…")
        ok = verify(exe)
        print("      " + ("通过" if ok else "失败 —— 见上面失败的检查项"))
    else:
        print("[4/5] 跳过自检")

    size = dir_size(out_dir)
    print(f"\n[5/5] 完成，用时 {time.time() - t0:.0f} 秒")
    print(f"      产物：{exe}")
    print(f"      体积：{human(size)}")

    if args.zip:
        print("\n压缩中（900MB 左右，要几分钟）…")
        make_zip(out_dir)

    return 0 if ok else 2


def verify(exe: Path) -> bool:
    """跑一次内置自检，直接看结果报告，而不是猜进程状态。"""
    import subprocess as sp

    report = exe.parent / "logs" / "selftest.txt"
    try:
        report.unlink()
    except OSError:
        pass

    try:
        sp.run([str(exe), "--selftest"], cwd=str(exe.parent),
               capture_output=True, timeout=180)
    except sp.TimeoutExpired:
        print("      自检超时（180 秒）")
        return False

    if not report.exists():
        print("      自检没有产出报告，程序可能启动就崩了")
        return False

    text = report.read_text(encoding="utf-8", errors="replace")
    fails = [ln for ln in text.splitlines() if ln.startswith("[FAIL]")]
    for ln in text.splitlines():
        if ln.startswith(("[FAIL]", "结论")):
            print("      " + ln)
    return not fails


if __name__ == "__main__":
    sys.exit(main())

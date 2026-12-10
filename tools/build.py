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

# 打包完自动同步一份到这里，日常从这儿双击。默认开，`--no-deploy` 可跳过。
# 这台的 F: 是机械盘，程序装这儿正好也是「冷启动慢」的复现场景。
DEPLOY = Path("F:/UVR Studio")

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


def _copy_file(src: Path, dst: Path, strict: bool = False) -> str:
    """搬一个文件，返回 'skip' / 'move' / 'copy'。

    strict=True 用于顶层文件（exe / README）：**必须比 mtime**。
    只按体积判断会漏掉「改了代码但压缩后体积恰好不变」的情况，
    结果是部署目录留着上一版 exe —— 这个项目已经因为「跑的是旧二进制」
    排查过两次，不能再让打包脚本自己制造这种问题。
    """
    if dst.exists():
        try:
            if dst.stat().st_size == src.stat().st_size:
                # PyInstaller 每次打包都会刷新 mtime，但 _internal 里绝大多数
                # .pyd/.dll 内容没变。内部文件按体积跳过，能把同步从
                # 分钟级压到十几秒；顶层文件另算。
                if not strict or src.stat().st_mtime <= dst.stat().st_mtime:
                    return "skip"
        except OSError:
            pass
        _drop(dst)
    try:
        src.rename(dst)  # 同盘：秒级
        return "move"
    except OSError:
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        return "copy"


def _merge_tree(src_dir: Path, dst_dir: Path, stats: dict[str, int]) -> None:
    """把 src_dir 合并进 dst_dir：补齐新文件、覆盖变化文件、删掉多余残留。"""
    dst_dir.mkdir(parents=True, exist_ok=True)
    names = set()
    for child in src_dir.iterdir():
        names.add(child.name)
        dest = dst_dir / child.name
        if child.is_dir():
            _merge_tree(child, dest, stats)
        else:
            stats[_copy_file(child, dest)] += 1

    # 删掉目标里有、来源里没有的（旧版本残留的 .pyd 可能让 import 拿到错版本）
    for stale in dst_dir.iterdir():
        if stale.name in names:
            continue
        if stale.is_dir():
            if _drop(stale):
                stats["pruned"] += 1
        elif _drop(stale):
            stats["pruned"] += 1


def sync_into(stage_app: Path, target: Path) -> Path:
    """把暂存目录里的生成物搬进 target，用户数据一个不碰。

    target 与暂存目录同盘时走 rename（秒级）；跨盘退化成增量复制 ——
    只写体积变化的文件，不整包重写。顶层文件（exe / README）额外比 mtime，
    源码改动后即使体积没变也一定会覆盖。
    """
    stats = {"skip": 0, "move": 0, "copy": 0, "pruned": 0}
    target.mkdir(parents=True, exist_ok=True)

    for child in sorted(stage_app.iterdir()):
        if child.name in USER_DATA:
            continue
        dest = target / child.name
        if child.is_dir():
            _merge_tree(child, dest, stats)
        else:
            # 顶层是 exe / README，必须比 mtime（见 _copy_file 的说明）；
            # 返回值也不能丢，否则「写入了 exe」会被报成「已是最新」。
            stats[_copy_file(child, dest, strict=True)] += 1

    if stats["move"] or stats["copy"] or stats["pruned"]:
        print(
            f"      {target}：写入 {stats['move'] + stats['copy']} 项"
            f"（复用 {stats['skip']}，清理 {stats['pruned']}）"
        )
    else:
        print(f"      {target}：已是最新（复用 {stats['skip']} 项）")
    return target


def sync_to_dist(stage_app: Path) -> Path:
    return sync_into(stage_app, DIST / APP_NAME)


def bundle_licenses(app_dir: Path) -> None:
    """把 GPL-3.0 全文与第三方许可证放进分发目录。

    zip 是「解压即用」的分发形态，同样受 GPL 第 4–6 条的约束：随二进制分发的
    许可文本不能只存在于安装包里。安装包由 uvr_studio.iss 负责，这里补上
    dist 目录（zip 的源目录）。
    """
    src = ROOT / "LICENSE"
    if src.exists():
        shutil.copy2(src, app_dir / "LICENSE.txt")
    lic_dir = ROOT / "installer" / "licenses"
    if lic_dir.is_dir():
        dst = app_dir / "licenses"
        if dst.exists():
            _drop(dst)
        shutil.copytree(lic_dir, dst)



def make_zip(target_app: Path) -> Path:
    """压成 zip，跳过 models / outputs / runtime 等运行时目录。

    文件名带版本号且不含空格：GitHub Release 会把产物名里的空格替换成点，
    上传后 `UVR Studio.zip` 会变成 `UVR.Studio.zip`，README 的链接就对不上了。
    """
    import zipfile

    # 不 import uvr_gui：脚本以 `python tools/build.py` 运行时 sys.path[0] 是
    # tools/，包不在路径上（之前这里直接 ModuleNotFoundError，打完成品才炸）。
    import re

    text = (ROOT / "uvr_gui" / "__init__.py").read_text(encoding="utf-8")
    version = re.search(r'__version__\s*=\s*"([^"]+)"', text).group(1)

    archive = DIST / f"UVR-Studio-{version}.zip"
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
    # 输出被管道接走时（`| tail`、日志重定向）Python 会切成块缓冲，
    # 于是整包那几分钟里一个字都不显示 —— 看起来就是卡死。
    # 显式改成行缓冲，进度才能实时看到。
    try:
        sys.stdout.reconfigure(line_buffering=True)
        sys.stderr.reconfigure(line_buffering=True)
    except Exception:
        pass

    ap = argparse.ArgumentParser()
    ap.add_argument("--keep", action="store_true", help="保留上次的 build / dist（默认清掉）")
    ap.add_argument("--zip", action="store_true", help="打包后压缩成 zip")
    ap.add_argument("--no-verify", action="store_true", help="跳过打包后的自检")
    ap.add_argument("--no-deploy", action="store_true", help=f"不同步到 {DEPLOY}")
    ap.add_argument("--deploy-to", default=None, help="改同步目标目录（默认 F 盘）")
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
    bundle_licenses(out_dir)
    exe = out_dir / f"{APP_NAME}.exe"
    if not exe.exists():
        print(f"\n同步后没找到 {exe}")
        return 1

    # 同步到部署目录（默认 F 盘）。放在自检之前：自检要启动 exe，
    # 而启动一个全新 exe 是整条流程里最慢的一步（杀软首扫），
    # 只跑一次就够了 —— 而且应该跑在用户真正双击的那份上。
    ok = True
    final_exe = exe
    deploy_dir = Path(args.deploy_to) if args.deploy_to else DEPLOY
    if not args.no_deploy:
        print(f"\n[4/5] 同步到 {deploy_dir} …", flush=True)
        if not deploy_dir.drive:
            print("      跳过：目标不是绝对路径")
        elif not Path(deploy_dir.drive + "\\").exists():
            print(f"      跳过：{deploy_dir.drive} 不存在（盘没插？）")
        else:
            try:
                # 从 dist 出发而不是 stage：stage 里的文件已经在上面 rename 走了
                deployed = sync_into(out_dir, deploy_dir)
                final_exe = deployed / f"{APP_NAME}.exe"
                print(f"      完成：{final_exe}")
            except Exception as exc:
                ok = False
                print(f"      同步失败：{exc.__class__.__name__}: {exc}")
                print("      提示：程序可能正在运行，关掉后重跑，或加 --no-deploy")
    else:
        print("[4/5] 跳过同步（--no-deploy）")

    if not args.no_verify:
        print(f"\n[5/5] 自检（{final_exe.parent.name}）…", flush=True)
        t_verify = time.time()
        ok = verify(final_exe) and ok
        verify_secs = time.time() - t_verify
        print("      " + ("通过" if ok else "失败 —— 见上面失败的检查项"))
        # 正常 40~90 秒。明显超出说明有杀软在压这个新 exe：
        # 进程 CPU 为 0、一行代码都没跑，纯粹等放行。不去动杀软的话，
        # 用户每次双击也要吃下同样的等待 —— 这里直接点明。
        if verify_secs > 150:
            print()
            print(f"      注意：这次自检用了 {verify_secs:.0f} 秒，明显偏慢。")
            print("      大概率是杀软把新生成的 exe 压在首次运行扫描里。")
            print(f"      把 {final_exe.parent} 加进杀软白名单（Kaspersky：")
            print("      设置 → 安全设置 → 威胁与排除 → 管理排除项），")
            print("      之后双击启动会从几十秒降到 2 秒左右。")
    else:
        print("\n[5/5] 跳过自检")

    size = dir_size(out_dir)
    print(f"\n完成，用时 {time.time() - t0:.0f} 秒")
    print(f"      产物：{final_exe}")
    print(f"      体积：{human(size)}")

    if args.zip:
        print("\n压缩中（900MB 左右，要几分钟）…", flush=True)
        make_zip(out_dir)

    return 0 if ok else 2


def verify(exe: Path, timeout: float = 300.0) -> bool:
    """跑一次内置自检，直接看结果报告，而不是猜进程状态。

    这里**不能**用 `sp.run(capture_output=True)` 干等：自检本身要导入 torch 与
    分离引擎，正常也要 40~90 秒；如果 exe 是刚打出来的新文件（未签名、57MB），
    杀软还要先做一次「首次运行扫描」，期间进程 CPU 为 0、一行代码都没执行。
    干等的话界面完全没动静，看起来就是卡死。
    所以改成轮询 + 每 5 秒打一个点，慢也慢得看得见。
    """
    import subprocess as sp

    report = exe.parent / "logs" / "selftest.txt"
    try:
        report.unlink()
    except OSError:
        pass

    print("      启动自检（要导入 torch 与分离引擎，通常 40~90 秒）", flush=True)
    t0 = time.time()
    proc = sp.Popen(
        [str(exe), "--selftest"],
        cwd=str(exe.parent),
        stdout=sp.DEVNULL,
        stderr=sp.DEVNULL,
    )
    last_tick = 0.0
    while proc.poll() is None:
        elapsed = time.time() - t0
        if elapsed > timeout:
            proc.kill()
            print(f"\n      自检超时（{timeout:.0f} 秒），进程已结束", flush=True)
            print("      多半是杀软把新 exe 拦住了。把程序目录加进杀软白名单后重试，", flush=True)
            print("      或加 --no-verify 跳过自检先拿到产物。", flush=True)
            return False
        if elapsed - last_tick >= 5:
            last_tick = elapsed
            print(f"        …已等 {elapsed:.0f}s", flush=True)
        time.sleep(0.25)
    print(f"      进程退出，耗时 {time.time() - t0:.0f}s", flush=True)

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

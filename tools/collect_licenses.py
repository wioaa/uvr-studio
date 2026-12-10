#!/usr/bin/env python
"""收集第三方许可证文本到 installer/licenses/。

GPL-3.0 分发二进制时，必须同时提供各组件的许可证。这个脚本从当前
site-packages 里找每个组件的 LICENSE / COPYING，按组件建子目录，
再生成一份 THIRD-PARTY.md 汇总表。

每发一版都跑一次（build_installer.py 会自动调用），
清单变了就跟着变，不会出现「文档说随附、实际没带」的情况。
"""

from __future__ import annotations

import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "installer" / "licenses"

# 组件名 -> 展示名。名字用 distribution 名（pip 里的名字）。
COMPONENTS: list[tuple[str, str, str]] = [
    ("PyQt6", "PyQt6", "GPL-3.0 / Riverbank 商业许可"),
    ("PyQt6-Qt6", "Qt 6 (PyQt6-Qt6)", "GPL-3.0 / LGPL-3.0"),
    ("PyQt6-sip", "sip (PyQt6-sip)", "BSD-2-Clause / GPL-3.0"),
    ("torch", "PyTorch", "BSD-3-Clause"),
    ("torchvision", "torchvision", "BSD-3-Clause"),
    ("onnxruntime", "ONNX Runtime", "MIT"),
    ("audio-separator", "audio-separator", "MIT"),
    ("librosa", "librosa", "ISC"),
    ("numpy", "NumPy", "BSD-3-Clause"),
    ("scipy", "SciPy", "BSD-3-Clause"),
    ("numba", "Numba", "BSD-2-Clause"),
    ("llvmlite", "llvmlite", "BSD-2-Clause"),
    ("soundfile", "soundfile", "BSD-3-Clause"),
    ("soxr", "soxr", "LGPL-2.1"),
    ("pydub", "pydub", "MIT"),
    ("resampy", "resampy", "ISC"),
    ("imageio-ffmpeg", "imageio-ffmpeg", "BSD-2-Clause"),
]

# 二进制形式上没有可读许可证文件的，单独写 NOTICE
EXTRA_NOTICES = {
    "FFmpeg": """FFmpeg
======

本安装包随附的 ffmpeg.exe 来自 gyan.dev 的 essentials 构建（static）。

  ffmpeg version 7.1-essentials_build-www.gyan.dev
  configuration: --enable-gpl --enable-version3 --enable-static ...

由于使用了 --enable-gpl 与 --enable-version3，该二进制按 GNU GPL v3 分发。
许可证全文见安装目录的 LICENSE.txt，或 https://www.gnu.org/licenses/gpl-3.0.txt

源码下载：https://ffmpeg.org/download.html
构建信息来源：https://www.gyan.dev/ffmpeg/builds/
对应源代码（FFmpeg 7.1）：https://ffmpeg.org/releases/

如需自行从源码构建，请使用上述 configuration 参数。
""",
    "libsndfile": """libsndfile
==========

soundfile 通过 _soundfile_data 目录附带 libsndfile 动态库，
按 LGPL-2.1 分发。许可证全文见同目录的 COPYING 文件。

源码：https://github.com/libsndfile/libsndfile
""",
    "Demucs": """Demucs
======

Demucs 由 audio-separator 以内嵌代码方式携带（uvr_lib_v5/demucs），
没有独立 distribution，因此许可证全文在此给出。

MIT License

Copyright (c) Meta Platforms, Inc. and affiliates.

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
""",
    "Python": """Python
======

本程序使用 PyInstaller 打包，内含 Python 3.13 运行时。
Python 按 PSF License 分发。许可证全文见：
https://docs.python.org/3/license.html
""",
}


def _license_files(dist_name: str) -> list[Path]:
    """找出某个 distribution 自带的许可证文件。找不到就返回空列表。"""
    try:
        import importlib.metadata as md

        dist = md.distribution(dist_name)
    except Exception:
        return []

    roots: list[Path] = []
    try:
        roots.append(Path(dist._path))  # dist-info 目录
    except Exception:
        pass

    found: list[Path] = []
    for base in roots:
        if not base.is_dir():
            continue
        for p in base.rglob("*"):
            if p.is_file() and p.name.upper().startswith(("LICENSE", "COPYING", "NOTICE")):
                found.append(p)

    # 有些项目把 LICENSE 放在包目录里而不是 dist-info（onnxruntime 就是这样）
    try:
        import importlib

        module = importlib.import_module(dist_name.replace("-", "_"))
        pkg_dir = Path(module.__file__).parent  # type: ignore[arg-type]
        for pattern in ("LICENSE*", "COPYING*", "ThirdPartyNotices*"):
            for p in pkg_dir.glob(pattern):
                if p.is_file() and p not in found:
                    found.append(p)
    except Exception:
        pass

    return found


def _sndfile_copying() -> list[Path]:
    """libsndfile 的 COPYING 在 _soundfile_data 里，不在 dist-info 下。"""
    try:
        import _soundfile_data  # type: ignore[import-not-found]

        base = Path(_soundfile_data.__file__).parent
    except Exception:
        return []
    return [p for p in base.glob("COPYING*") if p.is_file()]


def main() -> int:
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)

    rows: list[str] = [
        "# 第三方组件与许可证",
        "",
        "本目录由 `tools/collect_licenses.py` 自动生成，随安装包一起分发。",
        "各组件的许可证优先于本项目自身的许可条款。",
        "",
        "| 组件 | 许可证 | 许可证文本 |",
        "| --- | --- | --- |",
    ]
    missing: list[str] = []

    for dist_name, title, license_name in COMPONENTS:
        files = _license_files(dist_name)
        if dist_name == "soundfile":
            files += _sndfile_copying()
        if not files:
            missing.append(dist_name)
            continue
        dest_dir = OUT / dist_name
        dest_dir.mkdir(parents=True, exist_ok=True)
        names: list[str] = []
        for src in files:
            target = dest_dir / src.name
            if target.exists():
                target = dest_dir / f"{src.parent.name}-{src.name}"
            shutil.copy2(src, target)
            names.append(target.name)
        # torch 这类包里带几十个第三方许可证，全列出来表格就没法看了
        if len(names) > 3:
            listed = ", ".join(names[:3]) + f" 等 {len(names)} 个文件"
        else:
            listed = ", ".join(names)
        rows.append(f"| {title} | {license_name} | `{dist_name}/` {listed} |")

    for name, text in EXTRA_NOTICES.items():
        dest_dir = OUT / name
        dest_dir.mkdir(parents=True, exist_ok=True)
        (dest_dir / "NOTICE.txt").write_text(text, encoding="utf-8")
        # libsndfile 的 LGPL 全文在 _soundfile_data 里，单独拷进它自己的目录，
        # 否则 NOTICE 里那句「全文见同目录的 COPYING」指向一个不存在的文件。
        if name == "libsndfile":
            for src in _sndfile_copying():
                shutil.copy2(src, dest_dir / src.name)
        rows.append(f"| {name} | 见 NOTICE | `{name}/NOTICE.txt` |")

    # 项目自身的 GPL-3.0 全文放最外层，安装后是 {app}\licenses\GPL-3.0.txt
    project_license = ROOT / "LICENSE"
    if project_license.exists():
        shutil.copy2(project_license, OUT / "GPL-3.0.txt")
        rows.insert(4, "本项目（UVR Studio）以 GPL-3.0 发布，全文见 `GPL-3.0.txt`。")
        rows.append("| UVR Studio（本项目） | GPL-3.0 | `GPL-3.0.txt` |")

    if missing:
        rows += ["", "## 未找到许可证文本的组件", ""]
        rows += [f"- {name}（已安装但 dist-info 里没有 LICENSE 文件）" for name in missing]

    (OUT / "THIRD-PARTY.md").write_text("\n".join(rows) + "\n", encoding="utf-8")

    total = sum(p.stat().st_size for p in OUT.rglob("*") if p.is_file())
    print(f"licenses: {len(list(OUT.rglob('*')))} 项, {total / 1024:.0f} KB -> {OUT}")
    if missing:
        print("未找到许可证:", ", ".join(missing))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

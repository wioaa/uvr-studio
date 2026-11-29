# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置 —— UVR Studio（onedir 模式）。

为什么用 onedir 而不是 onefile：
  torch 单个就 500MB，onefile 每次启动都要把整包解压到临时目录，
  启动要几十秒。onedir 直接跑，启动 2~3 秒。

打包：python tools/build.py   或   pyinstaller uvr_studio.spec --noconfirm
"""

from pathlib import Path

from PyInstaller.utils.hooks import (
    collect_data_files,
    collect_submodules,
    copy_metadata,
    get_package_paths,
)

ROOT = Path(SPECPATH).resolve()

# --------------------------------------------------------------------------- #
# audio_separator 的架构模块是在运行时用 importlib 拼名字导入的
# （separator.py: importlib.import_module(f"...architectures.{module_name}")），
# 静态分析看不见，必须手动列进来，否则分离时直接 ImportError。
# --------------------------------------------------------------------------- #
hiddenimports = [
    "audio_separator.separator.architectures.demucs_separator",
    "audio_separator.separator.architectures.mdx_separator",
    "audio_separator.separator.architectures.mdxc_separator",
    "audio_separator.separator.architectures.vr_separator",
    # 诊断模块是函数内延迟导入的，显式列一下更保险
    "uvr_gui.diagnostics",
]
# uvr_lib_v5 里的子模块也大量靠字符串拼接 / 条件导入，一并收进来最保险
hiddenimports += collect_submodules("audio_separator.separator.uvr_lib_v5")
hiddenimports += collect_submodules("audio_separator.separator.roformer")

# --------------------------------------------------------------------------- #
# torchvision 的 C++ 扩展必须手动收 —— PyInstaller 的 hook 只拿到 .py，
# 缺了 _C_stable.pyd / image_stable.pyd 会在运行时报
# "RuntimeError: operator torchvision::nms does not exist"，
# 而 onnx2torch（MDX 模型依赖）无条件 import torchvision，会连锁拖垮 39 个 MDX 模型。
# --------------------------------------------------------------------------- #
binaries = []
_tv_dir = Path(get_package_paths("torchvision")[1])
for pattern in ("*.pyd", "*.dll"):
    for f in sorted(_tv_dir.glob(pattern)):
        binaries.append((str(f), "torchvision"))

# --------------------------------------------------------------------------- #
# 数据文件
# --------------------------------------------------------------------------- #
datas = collect_data_files("audio_separator")  # VR 的 modelparams json、yaml 等
# 包里没有 .dist-info 就查不到版本：Separator.__init__ 会调
# metadata.distribution("audio-separator").version，拿到 None 直接 AttributeError。
datas += copy_metadata("audio-separator")
datas += copy_metadata("onnxruntime")
datas += [
    # 离线模型清单（169 个模型），断网时靠它
    (str(ROOT / "uvr_gui" / "assets" / "models.json"), "uvr_gui/assets"),
    (str(ROOT / "uvr_gui" / "assets" / "app.ico"), "uvr_gui/assets"),
    (str(ROOT / "uvr_gui" / "assets" / "app.png"), "uvr_gui/assets"),
    # 启动画面（app.py 里 QSplashScreen 加载）
    (str(ROOT / "uvr_gui" / "assets" / "splash.png"), "uvr_gui/assets"),
    # ffmpeg：audio-separator 构造时硬检查 PATH，不内置就启动即崩
    (str(ROOT / "bin" / "ffmpeg.exe"), "bin"),
]

# --------------------------------------------------------------------------- #
# 排除：这些不是运行必需，且体积可观
# --------------------------------------------------------------------------- #
excludes = [
    "tkinter",
    "matplotlib",
    "pandas",
    "pytest",
    "_pytest",
    "IPython",
    "jupyter",
    "notebook",
    "PyQt5",
    "PySide2",
    "PySide6",
    # 未安装 / 用不到的可选后端，排除以防被 hook 顺进来。
    # 注意：torchvision 不能排 —— onnx2torch 的 node_converters 无条件 import 它，
    # 排掉会导致 39 个 MDX 模型全部 ImportError（踩过）。
    "torchaudio",
    # imageio_ffmpeg 自带一份 84MB 的 ffmpeg，已经内置了 bin/ffmpeg.exe，
    # 再打一份纯属浪费。bootstrap 里对它的 import 有 try 兜底，排掉不会崩。
    "imageio_ffmpeg",
]

a = Analysis(
    [str(ROOT / "run.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="UVR Studio",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,  # 无控制台窗口
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(ROOT / "uvr_gui" / "assets" / "app.ico"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="UVR Studio",
)

# 打包笔记

只记录「为什么这么做」和「踩过什么坑」，命令本身在 `tools/build.py` 里。

## 构建流程

```bash
python tools/build.py          # 打 .build_dist/ → 同步进 dist/UVR Studio/
python tools/build.py --zip    # 额外压成 dist/UVR Studio.zip（不含用户数据）
```

配置在 `uvr_studio.spec`，产物是 **onedir**（文件夹），不是 onefile。光 torch 就 371MB，
onefile 每次启动都要把整包解压到临时目录，冷启动几十秒；onedir 直接跑。

## 为什么先打到 `.build_dist/`

`dist/UVR Studio/` 里 `models` `outputs` `runtime` `logs` `.cache` 是**用户资产**，
其中 CUDA 运行时就有 2.9GB。而 PyInstaller 的 COLLECT 阶段会 `rmtree` 整个输出目录 ——
`--noconfirm` 也拦不住。所以：

1. `--distpath .build_dist` 打到暂存目录，随便它清
2. `sync_to_dist()` 把 exe / `_internal` / README **rename** 进 `dist/`（同盘秒级）
3. 删不掉的旧文件用 `_put_aside()` 改名到 `.tmp/stale/`

第 3 步是因为 Windows 下被进程映射的 exe / DLL **删不掉、覆盖不了，但可以重命名**。
判别「假活进程」：`ThreadCount=0` + `WorkingSet≈0.06MB` + `ExecutablePath` 为空
= 已经终止但句柄没放，`taskkill /F` 会报「拒绝访问」，不用等它，改名让位即可。

## 体积分布（`_internal` 内）

| 组件 | 体积 | 说明 |
| --- | --- | --- |
| torch | 371 MB | 推理后端，CPU 版 |
| llvmlite | 115 MB | numba 的 LLVM，librosa 重采样要用 |
| ffmpeg | 84 MB | 音视频解码，内置静态版 |
| scipy | 72 MB | 音频处理依赖 |
| PyQt6 | 70 MB | 界面 |
| onnxruntime | 38 MB | MDX 模型推理 |
| numpy | 21 MB | |
| 其他 | ~120 MB | 剩余依赖 |
| **合计** | **891 MB** | zip 后约 325MB |

## 踩过的坑

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| 打包后模型下到临时目录、输出丢失 | 路径常量按 `__file__` 求值，打包后指向 `_MEIPASS` | 拆成 `app_dir()`（用户数据，exe 同级）和 `resource_dir()`（只读资源） |
| 分离时报 `ImportError: architectures.xxx` | 架构模块是 `importlib.import_module` 拼字符串导入的，静态分析看不见 | spec 里手动写进 `hiddenimports`（4 个 `architectures.*`） |
| 39 个 MDX 模型全废 | `onnx2torch` 无条件 `import torchvision`，被 spec 误排除 | **不要**把 torchvision 放进 `excludes` |
| `operator torchvision::nms does not exist` | hook 只收了 torchvision 的 `.py`，`_C_stable.pyd` / `image_stable.pyd` 没进包 | spec 里手动 glob 收 `.pyd` + `.dll` |
| 建 Separator 时 `'NoneType' object has no attribute 'version'` | 包里没有 `.dist-info`，`metadata.distribution("audio-separator")` 返回 None | `copy_metadata("audio-separator")` |
| 包体多出 84MB | `imageio_ffmpeg` 自带一份 ffmpeg，与内置的 `bin/ffmpeg.exe` 重复 | 排除 `imageio_ffmpeg`（`bootstrap.py` 对该 import 有 try 兜底） |
| 打包版界面正常但分离报错 | 漏了 `llvmlite`（librosa → numba → LLVM，VR 模型 resample 依赖） | 不能排除 llvmlite |

## 打包后的验证

GUI 程序没有可用的 stdout，`print` 不进控制台，所以验证全靠命令行参数：

```bash
"UVR Studio.exe" --selftest                  # 环境自检，结果写 logs/selftest.txt
"UVR Studio.exe" --selftest --shot out.png   # 自检 + 截一张界面图，验证渲染
"UVR Studio.exe" --separate-test test.wav    # 真跑一次分离，验证推理链路
"UVR Studio.exe" --separate-test test.wav --model model_bs_roformer_ep_317_sdr_12.9755.ckpt
```

`--separate-test` 一定要跑，因为「界面能显示波形」和「引擎能读这个文件」是两条完全不同的
解码链路，只有真跑一次才能确认。

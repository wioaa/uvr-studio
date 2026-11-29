# UVR Studio

> [!WARNING]
> **这是一个 vibecoding 项目：代码没有、也无法由「维护者」审查。**
>
> 这个仓库从第一行到最后一行都是在 AI 辅助下逐轮生成和迭代的，没有人类工程师逐行审阅过，
> 也没有走过 code review、全量测试或安全审计。它能跑通、能出结果，实测数据都写在下面，
> 但**不能保证没有隐藏缺陷**，请不要把它当成可以依赖的软件基座。
>
> 具体来说：
>
> - **没有代码级 review。** 维护者能做的只是「跑起来、看结果对不对」，看不懂或没看过的实现细节一定存在。
> - **测试只覆盖纯逻辑。** 单元测试不碰 torch 推理，真实分离效果只能靠耳朵判断。
> - **Issue 会被看到，但不承诺修复时限。** 涉及推理链路的疑难问题，维护者未必有能力定位。
> - **自行修改、二次分发、用于生产流程前，请自己审一遍代码。** 出问题的责任在使用者。

Windows 桌面版人声分离工具（PyQt6）。后端是 [audio-separator](https://github.com/nomadkaraoke/python-audio-separator)，
内置 UVR 官方模型库 **169 个模型** —— Demucs v4 / MDX-Net / MDX23C / Roformer / VR Arch 全部可加载，
支持真实的推理进度、分轨试听、单轨导出和多模型集成。

![主界面](docs/main.png)

## 目录

- [它解决什么问题](#它解决什么问题)
- [功能](#功能)
- [安装](#安装)
- [使用](#使用)
- [分轨 × 风格](#分轨--风格两个维度)
- [下载源设置](#下载源设置你在国内最可能需要改的地方)
- [GPU 加速](#gpu-加速)
- [打包成 exe](#打包成-exe)
- [已知限制](#已知限制)- [项目结构](#项目结构)
- [致谢与许可](#致谢与许可)

## 它解决什么问题

UVR（Ultimate Vocal Remover）效果很好，但它的官方界面是 Tkinter 写的，模型管理、参数说明、
分轨试听都很原始。而直接调 `audio-separator` 又得自己处理 ffmpeg、模型下载、进度反馈、格式兼容。

这个项目把这些琐事包起来，做成一个**能双击就用的桌面程序**：

- 拖入音频 → 选「要什么分轨」+「按什么取向优化」→ 点开始 → 试听、导出。
- 模型按需下载，走国内镜像，不用挂梯子。
- 有 N 卡的话点一下就能装 CUDA 版 torch，长音频提速 5 倍左右。

## 功能

| 能力 | 说明 |
| --- | --- |
| 169 个 UVR 模型 | Demucs / MDX-Net / MDX23C / Roformer / VR Arch，含 SDR 参考值，可搜索、可多选集成 |
| 分轨 × 风格二维预设 | 3 种分轨方式 × 6 种优化取向，共 18 组，每组都写清具体参数和适用场景 |
| 真实推理进度 | 替换各架构的 tqdm 与 demucs 回调，进度条不是假的动画；静默超过 3 秒会切成滚动条并显示已用时间 |
| 分轨试听 | 每轨独立波形、点击定位、A/B 对比 |
| 单轨导出 | 任意一轨单独导出，不用整目录拷 |
| 多模型集成 | 多选模型时逐个分离再合并，耗时与模型数成正比 |
| 格式兼容 | wav / flac / mp3 / m4a / aac / ogg / opus / wma / mp4 等，libsndfile 读不了的在内部自动转临时 WAV |
| 下载源可换 | 模型源头与镜像源两档都能改，带自定义地址和一键连通性测试 |
| GPU 按需启用 | 不把 2GB 的 CUDA torch 塞进安装包，运行时下载到 `runtime/`，不污染系统环境 |

## 安装

### 方式一：安装包（推荐）

到 [Releases](../../releases/latest) 下载 `UVR-Studio-<版本>-setup.exe`（约 225MB），双击安装。

- 默认装到 `%LOCALAPPDATA%\Programs\UVR Studio`（当前用户目录，**不是** Program Files）。
  这是刻意的：程序把模型、分离结果、GPU 运行时放在自己目录下，装进 Program Files
  普通用户就写不进去，模型和 CUDA 运行时都会下载失败。
- 向导里会显示最终用户许可协议（跟随系统语言，中文 / English）。它是**信息页**，
  只有「下一步」，不需要点击同意即可继续 —— 本软件是 GPL-3.0 程序，接收副本
  本身不要求接受许可（GPL-3.0 第 9 条）。
- **卸载不会删** `models` / `outputs` / `runtime`，重装可直接复用；确认不要了再手动删目录。
- 支持 Windows 10/11 x64，不需要装 Python、不需要装 ffmpeg。

### 方式二：免安装 zip

到 [Releases](../../releases/latest) 下载 `UVR-Studio-<版本>.zip`（约 325MB），解压后双击 `UVR Studio.exe`。

> Releases 里还没有产物时，可以先用方式三跑源码，或者自己打一个：
> `python tools/build.py --zip`（见[打包成 exe](#打包成-exe)）。

- **必须整个文件夹一起用**，`_internal/` 少了任何东西都起不来。
- 解压后约 900MB，压缩包约 325MB，体积主要来自 torch、ffmpeg、Qt。
- 首次使用某个模型时才下载权重（`htdemucs` 约 80MB，Roformer 约 600MB），所以包体里不含模型。

### 方式三：源码运行

需要 Python 3.10+，Windows 上实测 3.13 可用。

```bash
git clone <本仓库地址>
cd uvr-studio
pip install -r requirements.txt
python run.py
```

或者双击 `启动.bat`。

首次启动会自动做三件事：建 `models/` `outputs/` `logs/`，把 `imageio-ffmpeg` 自带的 ffmpeg
硬链接到 `bin/ffmpeg.exe`（不额外占磁盘），加载内置的模型清单快照。

## 使用

1. 把音频拖进左上角的方框（或点它选文件）。
2. 右侧选**要什么分轨**（人声+伴奏 / 4 轨 / 6 轨），再选**按什么取向优化**（默认「均衡」）。
3. 想微调就展开「参数设置」；想换模型就展开「分离模型」。
4. 点「开始分离」。第一次用某个模型会先下载权重，日志里能看到进度和速度。
5. 分离完成后在左侧试听，逐轨导出。

## 分轨 × 风格（两个维度）

右侧那两行按钮是**独立的两维**，可以任意组合：分轨决定用哪个模型，风格只调参数、不换模型。

| 分轨 | 模型 | 输出 |
| --- | --- | --- |
| 人声 + 伴奏 | BS-Roformer-Viperx-1297 | 人声 / 伴奏 |
| 4 轨 | htdemucs_ft | 人声 / 鼓 / 贝斯 / 其他 |
| 6 轨 | htdemucs_6s | 再加吉他 / 钢琴 |

| 取向 | Demucs | Roformer | 什么时候用 |
| --- | --- | --- | --- |
| 均衡 | Shifts 1 · 重叠 0.25 | 重叠 0.75 | 不清楚素材时的默认档 |
| 人声优先 | Shifts 2 · 重叠 0.5 | 重叠 0.9 | 卡拉 OK、翻唱垫音 |
| 瞬态优先 | Shifts 2 · 重叠 0.25 | 重叠 0.75 | 鼓组、打击乐，保住起音 |
| 长音优先 | Shifts 1 · 重叠 0.5 | 重叠 0.9 | 808、贝斯线、弦乐铺底 |
| 保真优先 | Shifts 0 · 重叠 0.5 | 重叠 0.75 | 古典、现场，少做平均保动态 |
| 极速预览 | Shifts 0 · 重叠 0.25 | 重叠 0.5 | 批量过素材，够判断就行 |

关于粒度的一句实话：Demucs 实际只有 shifts × overlap 这六个有效组合，所以取向正好六种、
数值互不重复；再多风格名在 Demucs 上只能是同一个数字换个说法。Roformer 的 overlap 换算成
窗口份数后也只有 2 / 4 / 10 三档，说明卡里如实写了这一点，没有编造档位。

参数定义在 `uvr_gui/core/presets.py`，加一档只需在对应元组里补一条 —— 测试会校验模型文件存在、
声明的架构与模型实际架构一致、参数名都是 `RunParams` 的合法字段。

## 下载源设置（你在国内最可能需要改的地方）

UVR 的模型权重挂在 GitHub Releases，国内直连经常被重置。右上角 **⚙ 设置** 里有两个维度：

![设置](docs/settings.png)

**模型源头** —— 原始文件从哪个站点拿：

| 档位 | 说明 |
| --- | --- |
| 自动（原地址优先） | 先直连 GitHub，不通再交给镜像 |
| GitHub Releases | 强制用官方源，适合挂了代理的环境 |
| HuggingFace 官方 | 同一批文件名在 HF 上也有副本，优先从 `huggingface.co` 取 |
| 自定义… | 自己填仓库基址或前缀 |

**镜像源** —— 原地址不通时走哪条通道：

| 档位 | 说明 |
| --- | --- |
| 自动（多源回退） | `hf-mirror` → `ghproxy` → `gh-proxy` → `ghfast` 逐个试 |
| hf-mirror.com | HuggingFace 国内镜像，同域名副本 |
| ghproxy.net | GitHub 加速代理，路径前缀式转发 |
| gh-proxy.com | 同上的备用代理 |
| 不走镜像 | 只直连，失败就报错 |
| 自定义… | 自己填，支持 `{url}` / `{name}` 占位符 |

自定义地址有两种写法，按结尾区分：

- 以 `/` 结尾 → **前缀代理**，拼上完整原地址，例如 `https://ghproxy.net/`
- 其它 → **仓库基址**，只拼文件名，例如 `https://hf-mirror.com/lainlives/audio-separator-models/resolve/main`
- 也可以显式写 `{url}` / `{name}` 占位符

改完点「保存」立刻生效，不用重启。旁边的**测试连通性**会拿一个真实模型文件只拉 2KB，
逐条告诉你哪个地址能通、耗时多少 —— 自定义地址填错当场就能看出来。

两个工程细节：直连失败的域名会被记住，169 个模型不会每个都白等一次超时；镜像连续失败两次后
本次会话内跳过，换个设置或重启即恢复。

## GPU 加速

CUDA 版 PyTorch 光 wheel 就 2GB，所以没打进安装包，做成按需下载：

1. 右侧面板底部「加速」卡片，点「启用加速」
2. 程序按驱动挑 CUDA 版本线（≥580 用 13.0，≥525 用 12.6）
3. 从阿里云 / 上海交大镜像下载约 1.9GB，实测 8~11 MB/s
4. 重启程序生效；想换回 CPU 就点「卸载」，或直接删 `runtime/torch-cuda/`

**实测**（RTX 3060 + htdemucs，同一首歌）：

| 音频长度 | CPU | GPU | 加速 |
| --- | --- | --- | --- |
| 20 秒 | 17 秒 | 15 秒 | 基本无感 |
| 1 分钟 | 33 秒 | 12 秒 | 2.7× |
| 3 分钟 | 85 秒 | 16 秒 | **5.2×** |

模型加载和 CUDA 初始化有约 8 秒固定开销，所以短片段几乎看不出差别，越长收益越大。
纯推理部分约 10 倍，整首歌整体 5 倍上下。

两个坑：**版本必须对齐**，torchvision 的 C++ 扩展按 torch 版本编译，只换 torch 会报
`operator torchvision::nms does not exist`，39 个 MDX 模型全废；**MDX 系不会变快**，
那 39 个模型走 CPU 版 onnxruntime，日志里会有 `CUDAExecutionProvider not available`。

## 打包成 exe

```bash
pip install pyinstaller
python tools/build.py              # 产物在 dist/UVR Studio/，并同步一份到 F:\UVR Studio
python tools/build.py --no-deploy  # 只出 dist，不同步
python tools/build.py --deploy-to "D:\Apps\UVR Studio"   # 换个同步目标
python tools/build.py --zip        # 额外压成 zip（不含用户数据）

python tools/build_installer.py    # 打安装包（需 Inno Setup 6，产物在 dist/installer/）
python tools/build_installer.py --fast   # 换 lzma2/normal，编译快一半
```

同步是增量的：目标里体积没变的文件直接跳过，只写变化的，并清理旧版残留，
`models` / `outputs` / `runtime` / `logs` / `.cache` 五个用户目录一个不碰。
所以重打包到机械盘也只是几秒到几十秒的事。

产物是 **onedir** 而非 onefile：光 torch 就 371MB，onefile 每次启动都要解压整包。
`tools/build.py` 会先打到 `.build_dist/` 再同步进 `dist/`，因为 PyInstaller 的 COLLECT 阶段
会清空输出目录 —— 直接往里打会把用户的模型、CUDA 运行时一起删掉。

打包后验证（GUI 程序没有 stdout，只能靠命令行参数）：

```bash
"UVR Studio.exe" --selftest                  # 自检，结果写 logs/selftest.txt
"UVR Studio.exe" --selftest --shot out.png   # 自检 + 截一张界面图
"UVR Studio.exe" --separate-test test.wav    # 真跑一次分离，验证推理链路
```

踩过的坑都记在 `docs/PACKAGING.md`，最要命的三条：架构模块是字符串拼出来的，要手写
`hiddenimports`；**不能**排除 torchvision（`onnx2torch` 无条件 import，排掉 39 个 MDX 全废）；
`copy_metadata("audio-separator")` 不能漏，否则建 `Separator` 时 `metadata.distribution` 返回 None。

完整的发版清单（版本号、安装包、许可证、Release 上传）见 [docs/RELEASE.md](docs/RELEASE.md)。

## 启动速度

启动路径上不导入 torch，也不在开窗时联网刷新模型清单 —— 这两件事都不参与「把窗口画出来」，
却各要几秒到几十秒，期间界面能看但点哪儿都卡。设备名靠 `nvidia-smi` 判断，
模型清单用手动的 `↻` 刷新，内置快照够开局用。实测（打包版，机械盘）窗口出现 **1.8 秒**。

启动耗时会追加到程序目录的 `logs/boot.log`：

```
2026-11-29 22:54:12  打包版  窗口可见 2.77s  Python 侧 2.30s
```

两个数字的**差值**是 Python 开始执行之前的耗时。如果它很大（十几秒、几十秒），
而程序本身没变慢，那基本可以确定是杀毒软件在按「首次运行」扫描这个新的、未签名的 exe：
现象是进程已创建但 CPU 为 0、内存只有几 MB、一行代码都没执行。把程序目录加进杀软白名单
即可（Kaspersky：设置 → 安全设置 → 威胁与排除 → 管理排除项）。同一份 exe 被放行之后，
再次启动就是上面那个 1.8 秒。

## 已知限制

- **只有 Windows 打包版**，源码理论上能在 macOS / Linux 跑，但没有验证过，也没有处理平台差异。
- **取消不是即时的**：推理跑在 C 扩展里没法打断，点取消后要等当前阶段结束才会丢弃结果。
- **MDX 系模型用不上 GPU**，见上面。
- **6 轨的吉他/钢琴质量一般**，Demucs 6s 本身就这个水平，不是本项目的锅。
- **没有做多进程并发**，一次只跑一个任务。
- 界面只有中文。

## 项目结构

```
uvr_gui/
├── app.py                 # 入口：准备运行时 → 激活 GPU → 开窗
├── core/
│   ├── bootstrap.py       # 路径与 ffmpeg 准备（app_dir / resource_dir 分开）
│   ├── engine.py          # 分离引擎、进度钩子、格式转换兜底
│   ├── models.py          # 模型清单（联网刷新 + 内置快照兜底）
│   ├── presets.py         # 分轨 × 风格的参数组合
│   ├── sources.py         # 下载源偏好（模型源头 / 镜像源）
│   ├── downloads.py       # 多源回退下载
│   ├── gpu.py             # CUDA torch 的按需安装与激活
│   └── audio.py           # 解码、波形、转码、写文件
└── ui/
    ├── main_window.py     # 主窗口
    ├── preset_bar.py      # 分轨与风格两行按钮
    ├── model_picker.py    # 模型搜索列表
    ├── params_panel.py    # 参数面板
    ├── settings_dialog.py # 设置（下载源）
    ├── gpu_panel.py       # 加速卡片
    ├── stem_card.py       # 分轨卡片
    ├── waveform.py        # 波形控件
    ├── input_panel.py     # 拖拽区
    ├── player.py          # 试听播放器
    └── theme.py           # 配色与 QSS

tools/
├── build.py               # 打包 + 同步部署目录
├── build_installer.py     # 打 Inno Setup 安装包
├── publish_release.py     # 建 tag 并上传 Release 产物
├── make_splash.py         # 生成启动画面（assets/splash.png）
├── fix_eula_encoding.py   # EULA 转 BOM+CRLF 并做约束自检
└── collect_licenses.py    # 收集第三方许可证
```

测试只有一个入口：

```bash
python tools/testflow.py     # 51 个用例，约 3 秒
```

只读 `summary` 一行和 `failures[].next`。三种结论：`PASS` / `FAIL` / `INVALID`（跑的过程中
被监视的文件有变动，成败都不作数，重跑即可）。测试不碰 torch、不联网，覆盖参数组合、模型清单
一致性、格式兼容性、下载候选链与失效记忆。

## 致谢与许可

- [audio-separator](https://github.com/nomadkaraoke/python-audio-separator) —— 后端；它是 UVR 模型的 Python 封装，本项目的绝大部分重活都在这里
- [Ultimate Vocal Remover](https://github.com/Anjok07/ultimatevocalremovergui) —— 模型与训练
- [Demucs](https://github.com/facebookresearch/demucs) / [MDX-Net](https://github.com/kuai6/MDX-Net) / [BS-Roformer](https://github.com/viperx-ai) —— 各架构原作者
- [hf-mirror.com](https://hf-mirror.com)、ghproxy 等镜像服务 —— 让国内下载变成可能

代码以 [GNU General Public License v3.0](LICENSE) 发布。模型权重不随仓库或安装包分发，
各自遵循原作者的许可。

为什么是 GPL-3.0：程序用了 PyQt6 的免费版（GPL v3 / 商业双授权），随包分发的 ffmpeg
也是 GPL 构建。按 GPL 的要求，分发二进制时必须同样以 GPL 兼容的方式提供源码，
标成 MIT 会造成许可证冲突，所以整体统一到 GPL-3.0。

第三方组件的许可证随安装包提供（安装后是 `licenses/` 目录，仓库里对应
`installer/licenses/`，由 `tools/collect_licenses.py` 自动收集）。主要组件：
PyQt6（GPL-3.0）、FFmpeg（GPL）、PyTorch（BSD-3）、audio-separator（MIT）、
Demucs（MIT）、ONNX Runtime（MIT）、librosa（ISC）。

最终用户许可协议：[installer/EULA.zh_CN.txt](installer/EULA.zh_CN.txt)（正式文本）/
[installer/EULA.en.txt](installer/EULA.en.txt)（译文，以中文版为准）。

它**不是许可合同**，是 GPL-3.0 的补充声明：说明 GPL-3.0 如何适用于本软件，并就
GPL-3.0 未涉及、且其第 7 条允许分发者声明的事项（免责、责任限制、商标、模型文件与
生成内容的权利归属）作出说明。因此安装时**不需要同意**——GPL-3.0 第 9 条本身就不
要求接收副本时接受许可。**与 GPL-3.0 冲突时，一律以 GPL-3.0 为准。**

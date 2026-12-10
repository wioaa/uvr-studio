# 发版流程

每个版本都按这份清单走。步骤是有顺序的，跳步通常意味着某个产物的版本号或
许可证跟代码对不上。

## 0. 版本号

规则：三段 + 字母，`1.2.1` → `1.2.1A` → `1.2.1B`。同一补丁号内的小改只加字母，
出现不兼容或较大改动才进位到 `1.2.2`。

只改一处：`uvr_gui/__init__.py` 的 `__version__`。界面标题、失败对话框、
安装包文件名、VersionInfo 全部从它读，不要在别处写死。

> `1.2.1B` 不是合法的 PEP 440 版本号。真要发到 pip 时，`pyproject.toml`
> 里的 `version` 只写三段，字母单独放一个字段。

## 1. 改完先跑测试

```bash
python tools/testflow.py        # 必须 PASS；INVALID 就重跑，别解释原因
```

## 2. 打包程序本体

```bash
python tools/build.py --zip
```

产物：

- `dist/UVR Studio/` —— onedir，约 900MB（exe + `_internal`）
- `dist/UVR-Studio-<版本>.zip` —— 约 325MB，不含 models / outputs / runtime / logs / .cache

zip 与安装包一样要能独立满足 GPL-3.0 的随附义务，所以 `build.py` 会把
`LICENSE.txt` 和 `licenses/` 一并放进 `dist/UVR Studio/`（`tools/collect_licenses.py`
先把第三方文本收进 `installer/licenses/`）。缺这两样就别发。

文件名带版本号、**不含空格**：GitHub Release 会把产物名里的空格自动换成点
（`UVR Studio.zip` → `UVR.Studio.zip`），README 里写的名字就对不上了。
上传时如果脚本自己拼名字，也要照这个规则来；传错了只能删掉重传，改名不算数。

打包脚本会保留 `dist/UVR Studio/` 里的用户资产。**不要**为了「干净」去删这个目录，
里面可能有 2.9GB 的 CUDA 运行时。

## 3. 打安装包

需要 Inno Setup 6（`winget install --id JRSoftware.InnoSetup -e --scope user`）。

```bash
python tools/build_installer.py          # lzma2/max，约 5-8 分钟
python tools/build_installer.py --fast   # lzma2/normal，约 2 分钟，体积大一点
```

产物：`dist/installer/UVR-Studio-<版本>-setup.exe`（约 230MB）

这一步会自动跑 `tools/collect_licenses.py`，把第三方许可证收进
`installer/licenses/` 并打进安装包。**不要跳过**：GPL-3.0 分发二进制时
必须随附这些文本。

## 4. 验证（必做，三条）

```bash
# 1) 打包版能不能起来、ffmpeg 与 pydub 写盘是否正常
"dist/UVR Studio/UVR Studio.exe" --selftest
#    看 logs/selftest.txt：ffmpeg / pydub 写盘 / torch 三行都得是 [ OK ]

# 2) 真跑一次分离（用中文名的 m4a 最保险，能同时验证转码路径）
"dist/UVR Studio/UVR Studio.exe" --separate-test "测试.m4a"
#    看 logs/separate-test.txt：输出轨数对得上，没有异常堆栈

# 3) 安装包能不能装、装完能不能跑
.\dist\installer\UVR-Studio-<版本>-setup.exe /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /LANG=chinesesimp /DIR=D:\tmp\uvrtest
D:\tmp\uvrtest\UVR Studio.exe --selftest
```

> 静默安装必须带 `/LANG=`，否则会停在「选择安装语言」对话框上等输入。
> 交互式安装不用管，用户自己会选。

装完检查这几样在不在：

- `UVR Studio.exe`、`_internal\`、`bin\ffmpeg.exe`（在 `_internal\bin` 下）
- `licenses\THIRD-PARTY.md` 和 `licenses\GPL-3.0.txt`
- `LICENSE.txt`
- 开始菜单与桌面快捷方式（桌面默认不勾选）

## 5. 提交与打 tag

```bash
git add -A
git commit -m "release: v<版本>"
git tag v<版本>
git push origin main --tags
```

推送遇到 `CRYPT_E_NO_REVOCATION_CHECK` 时，**当次命令**加 `GIT_SSL_NO_VERIFY=1`，
不要写进 git config。

## 6. 发 Release

上传两个产物：

- `UVR-Studio-<版本>-setup.exe`（推荐给普通用户）
- `UVR-Studio-<版本>.zip`（免安装）

Release 说明里写清楚：这个版本改了什么、有没有破坏性变更、已知问题。

## 7. EULA 与许可证

EULA 在 `installer/EULA.zh_CN.txt`（正式文本）与 `installer/EULA.en.txt`（译文）。
中文版为准，改一份必须同步另一份。

### 性质：它是补充声明，不是许可合同

本软件以 GPL-3.0 发布，**许可完全来自 GPL-3.0**。EULA 只做三件事：说明 GPL-3.0
如何适用、就 GPL-3.0 授权分发者声明的事项表态、履行中国法对格式条款的提示义务。

改它时守住四条线，破任何一条都会与 GPL-3.0 冲突：

1. **不能设同意门槛**。GPL-3.0 第 9 条：接收或运行副本不要求接受许可。
   `uvr_studio.iss` 因此用 `InfoBeforeFile`，**不要改回 `LicenseFile`** ——
   后者会生成"我接受 / 我不接受"页，不接受就装不下去。
2. **只能写 GPL-3.0 第 7 条 (a)–(f) 允许的条款**（免责、责任限制、署名、
   禁止虚假来源、宣传使用、商标）。超出范围属于"进一步限制"，接收者可以直接删掉。
3. **不能声称本文件终止许可**。终止与恢复只适用 GPL-3.0 第 8 条，含 30 日纠正期。
4. **不能对下游接收者加义务**。你的下游只受 GPL-3.0 约束（第 10 条）。

### 事实与法条

- 引用法条前先核实原文。目前用到的只有三条：《中华人民共和国民法典》
  第四百九十六条（格式条款的提示说明义务）、第四百九十七条（格式条款无效）、
  第五百零六条（人身损害、故意或重大过失造成财产损失的免责条款无效）。
- 不要臆测第三方组件的许可。组件表以 `installer/licenses/THIRD-PARTY.md` 为准，
  那是 `collect_licenses.py` 从实际安装包元数据读出来的。
- 不确定的一律写【待核实】，不要编。许可方主体与书面通知地址目前即为待核实状态。

### 版本与格式

- **条款实质变化时**在文件末尾版本表加一行（版本号 + 日期 + 适用范围）；
  只改错别字不动版本号。
- 两个文件必须是 **UTF-8 with BOM + CRLF**，否则安装向导里中文乱码。
  改完跑 `python tools/fix_eula_encoding.py`，`build_installer.py` 不会替你转。
- 第三方组件清单变了（加依赖、换组件），重跑 `python tools/collect_licenses.py`，
  并同步更新 EULA 第四节与 README 的「致谢与许可」。

## 附：文件清单

| 文件 | 作用 |
| --- | --- |
| `installer/uvr_studio.iss` | Inno Setup 脚本（安装行为都在这） |
| `installer/lang/ChineseSimplified.isl` | 简体中文界面（Inno 官方不带，随仓库提供） |
| `installer/EULA.zh_CN.txt` / `.en.txt` | 最终用户许可协议，安装向导显示 |
| `installer/licenses/` | 自动收集的第三方许可证，**不进版本库** |
| `tools/build_installer.py` | 调 ISCC 编译安装包 |
| `tools/collect_licenses.py` | 收集第三方许可证 |

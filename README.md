# 史师傅厨房 · DocuLab 厦门大学专用版

**4.1.0-XMU.1** · 基于 [DocuLab v4.1.0](https://github.com/devinshi-sudo/DocuLab/releases/tag/v4.1.0) 改编

[Mac 源码](./史师傅厨房-厦大专用版-Mac) · [Windows 源码](./史师傅厨房-厦大专用版-Windows) · [本地 OCR 配置](#本地-ocr-配置) · [厦门大学云盘](https://box.xmu.edu.cn/share/0e357d2a618febc58136a39318)

原版由 Devin Shi 开发，厦大专用版由 [DaDa-032](https://github.com/DaDa-032) 改编与维护。

## 从 Python 源码启动

下载并解压 `xmu` 分支，打开含有 `README.md` 和 `model.py` 的项目根目录。按操作系统进入下表中的源码目录，在该目录打开终端，使用 Python 3.11 或更高版本运行启动命令。请保留目录内的 `core` 和 `web` 文件夹。

| 系统 | 源码目录 | 启动命令 |
| --- | --- | --- |
| macOS | [史师傅厨房-厦大专用版-Mac](./史师傅厨房-厦大专用版-Mac) | `python3 -B DocuLab.py` |
| Windows | [史师傅厨房-厦大专用版-Windows](./史师傅厨房-厦大专用版-Windows) | `py -3 -B -X utf8 DocuLab.py` |

浏览器会自动打开工作台，默认地址为 `http://127.0.0.1:18765`。首次启动时选择 OCR 引擎和翻译与研读模型。退出时回到终端按 Ctrl+C。

本分支仅提供 Python 版源码和说明，未附带安装包、模型权重或推理环境。使用远程服务可直接启动。要在本机识别文字，请先阅读[本地 OCR 配置](#本地-ocr-配置)。

## 本次更新

- **项目书库**支持从 Zotero、EndNote、RIS 和 BibTeX 导入题录，可选复制关联的本地 PDF。
- **论文写作**支持跨项目引用、章节快照与版本比较、引文核对表和 Chicago 18th 引注。论文可以独立于项目保存。
- **严格离线模式**会暂停南强智枢等远程请求。已就绪的 MiniCPM 可继续在本机识别。Windows 缺少组件时，请先在联网环境准备好组件，或使用离线包。
- **数据备份**新增每日数据库快照、手动恢复、加密备份与无密钥 JSON 导出。迁移扫描件时仍需选择完整 ZIP 备份。

## 一、软件下载

### [点击进入厦门大学云盘下载安装包](https://box.xmu.edu.cn/share/0e357d2a618febc58136a39318)

> 下载须登录厦门大学账号。云盘安装包与 GitHub 源码分开更新，下载前请核对云盘标注的版本。

| 操作系统 | 安装包 | 适用设备 |
| --- | --- | --- |
| macOS | App.zip | Apple Silicon（M 系列芯片），macOS 14 及以上 |
| Windows | Setup.exe | Windows x64 |

- 安装包内置 Python 运行环境及 MiniCPM-OCR 1.0 模型。
- 无须自行安装 Python 或单独下载模型权重。
- Windows 首次使用本地 OCR 时，可能需要联网安装推理组件。
- 详细操作方法请参阅[厦大专用版使用说明](./史师傅厨房_厦大专用版_使用说明.html)，下载后用浏览器打开。

**请使用上方厦门大学云盘中的安装包。GitHub 右侧 Releases 提供的是原版软件。**

---

## 二、版本介绍

史师傅厨房（DocuLab）是由 Devin Shi 开发的一款面向历史学、文献学及其他人文社会科学研究者的本地化 AI 史料研读平台，支持文献识别、翻译、批注、术语管理、项目书库、Obsidian 知识同步和论文写作。

经原作者授权，DaDa-032 在 DocuLab v4.1.0 的基础上进行了适配与改造，方便厦门大学师生利用学校提供的大模型服务开展教学与科研工作。

厦大专用版保留原版的主要功能，并增加以下功能。

### 1. 接入厦门大学大模型服务

支持绑定厦门大学个人 API Key，调用学校提供的大语言模型，完成文献翻译、史料研读及其他辅助研究工作。

### 2. 集成本地 OCR 模型

云盘安装包内置 OpenBMB 发布的 MiniCPM-OCR 1.0 模型。从源码运行时，可单独下载模型进行本机文字识别。

使用本地 OCR 时，无须将待识别的文献图像上传至第三方 OCR 服务。

### 3. 首次启动配置向导

首次启动时，选择 OCR 引擎和翻译与研读模型。可以立即绑定厦门大学 API Key，也可以选择「暂不绑定」，先用 MiniCPM 离线识别。

完成配置后，软件会保存相关设置，后续启动无须重复配置。

### 4. 独立的数据存储

厦大专用版与原版使用不同的数据目录及服务端口，可以在同一台计算机上安装和运行。

| 项目 | 原版 | 厦大专用版 |
| --- | --- | --- |
| 默认数据目录 | DocuLab_Data | DocuLab_XMU_Data |
| 默认服务端口 | 8765 | 18765 |
| 软件更新 | 原项目 Releases | 厦门大学云盘 |

---

## 三、安装与使用

### 已经安装过厦大版

升级前请点击左下角的备份按钮，选择包含扫描件的完整备份。新版沿用厦大版的书库、密钥和模型设置。

从 **4.0.0-XMU.1** 使用增量包升级时，完成备份后，在「平台设置 → 常规与升级」里点「导入升级包 (.zip)」，选择对应系统的厦大版增量 ZIP。自动重启后检查左侧版本号。请勿导入原版、另一系统或整个源码仓库的 ZIP。

使用完整安装包时，请先退出旧程序。

- **Mac** 用户解压新版 App ZIP，替换原来的厦大版应用。
- **Windows** 用户先将 `%LOCALAPPDATA%\Programs\DocuLab-XMU` 改名备份，再运行新版 Setup.exe。使用便携版时，请解压到新目录。

### macOS

1. 下载 Mac 版 ZIP 压缩包。
2. 解压后，将「史师傅厨房-厦大专用版.app」拖入「应用程序」文件夹。
3. 双击应用程序启动。

目前 Mac 版尚未经过 Apple 开发者签名和公证。如果系统阻止打开，请在确认下载来源可靠后，按照以下步骤操作：

1. 打开「系统设置」。
2. 进入「隐私与安全性」。
3. 找到有关该应用程序被阻止的提示。
4. 点击「仍要打开」，根据系统提示完成确认。

[Apple 官方操作说明](https://support.apple.com/zh-cn/guide/mac-help/mh40616/mac)

### Windows

1. 下载 Windows 版 Setup.exe 安装程序。
2. 双击运行安装程序，按照提示完成安装。
3. 启动软件，完成首次配置。
4. 首次使用 MiniCPM-OCR 时，请保持网络连接，等待推理组件安装完成。

---

## 四、厦门大学 API Key 申请与配置

厦门大学师生可通过学校提供的大模型服务平台申请个人 API Key。

- [厦门大学南强智枢](https://token.xmu.edu.cn)
- [厦门大学图书馆相关配置说明](https://library.xmu.edu.cn/info/6591/16079745.htm)

申请完成后，在软件首次启动时绑定个人 API Key，并选择需要使用的模型。

如遇平台访问问题，请尝试使用校园网或学校 VPN。

> 请妥善保管个人 API Key，不要将密钥、个人配置文件或数据库备份分享给他人。模型的开放范围及使用额度以学校公布的信息为准。

---

## 五、源码部署与测试

### 本地 OCR 配置

使用厦门大学云盘完整安装包的用户无需重复下载模型。以下操作适用于 Python 源码版。下载模型和配置推理环境时，请从项目根目录（含 [model.py](./model.py)）开始。

仅使用远程服务可跳过模型下载。选择 OpenBMB 发布的 **MiniCPM-OCR-1.0 原始 BF16 版**，权重约 2.4 GiB。DSpark 辅助模型和 GGUF 量化文件不能替代该权重。请查阅模型仓库中的许可与说明。

- [ModelScope 国内下载](https://modelscope.cn/models/OpenBMB/MiniCPM-OCR-1.0) · 在文件列表下载下列八项，放在同一文件夹中。
- [Hugging Face 文件列表](https://huggingface.co/openbmb/MiniCPM-OCR-1.0/tree/main) · 也可使用下方脚本自动下载并比对本次发行文件的 SHA-256。

- `chat_template.jinja`
- `config.json`
- `generation_config.json`
- `model.safetensors`
- `preprocessor_config.json`
- `processor_config.json`
- `tokenizer.json`
- `tokenizer_config.json`

自动下载时，在项目根目录按系统执行以下命令。下载工具需要 Python 3.11 或更高版本。

**Mac**（终端）

```bash
python3 -m venv .fetch
.fetch/bin/python -m pip install huggingface_hub
.fetch/bin/python model.py --download ./MiniCPM-OCR-1.0
```

**Windows**（PowerShell）

```powershell
py -3 -m venv .fetch
.\.fetch\Scripts\python.exe -m pip install huggingface_hub
.\.fetch\Scripts\python.exe model.py --download .\MiniCPM-OCR-1.0
```

手动下载也可校验。把文件放进根目录下的 MiniCPM-OCR-1.0 文件夹，在 Mac 执行 `python3 model.py MiniCPM-OCR-1.0`，Windows 执行 `py -3 model.py MiniCPM-OCR-1.0`。八项均为 OK 即与发行版匹配。MISSING 表示缺文件，DIFF 表示内容不同，请检查下载是否完整及仓库版本。脚本读取上游当前文件，若上游更新，请按 [model-sha256.json](./model-sha256.json) 核对历史版本。

### 配置推理环境

请在项目根目录重新打开终端，按所用平台配置。

#### macOS 14 及以上，Apple 芯片

`史师傅厨房-厦大专用版-Mac` 为 Mac 目录。如果从网页下载的脚本没有执行权限，可进入该目录执行 `chmod +x 启动_厦大专用版.command`。仅运行工作台可进入该目录执行 `python3 -B DocuLab.py`。本地 OCR 建议使用 Python 3.13，发行时的依赖版本见 [mac-packages.json](./mac-packages.json)。无内置 runtime 时，使用下列环境变量指向已校验的模型目录及解释器。

```bash
python3.13 -m venv .ocr
.ocr/bin/python -m pip install torch==2.15.0 torchvision==0.29.2 transformers==5.27.1 pillow==13.0.0 numpy==2.5.5
export DOCULAB_MINICPM_MODEL="$PWD/MiniCPM-OCR-1.0"
export DOCULAB_MINICPM_PYTHON="$PWD/.ocr/bin/python"
cd "史师傅厨房-厦大专用版-Mac"
"$DOCULAB_MINICPM_PYTHON" -B DocuLab.py
```

使用环境变量时，请保持 Mac 目录内无 runtime 和 models/MiniCPM-OCR-1.0 目录。若使用内置环境，模型与 runtime 必须同时就位。

#### Windows x64

在 `史师傅厨房-厦大专用版-Windows` 内执行 `py -3 -X utf8 DocuLab.py` 可启动工作台。使用本地 OCR 时需补齐以下目录，单独运行系统 Python 无法替代内置推理解释器。

1. 把校验后的 MiniCPM-OCR-1.0 文件夹复制到 Windows 目录下的 models 中，确认路径为 `models/MiniCPM-OCR-1.0/model.safetensors`，中间不要多套一层目录。
2. 从 [Python 官方 Windows 下载页](https://www.python.org/downloads/windows/) 取 Python 3.14 的 Windows embeddable package (64-bit)，在 Windows 目录下解压为 runtime，确认存在 `runtime/python.exe`。把项目根目录的 [python314._pth](./python314._pth) 复制到 runtime 中替换同名文件。
3. 在 Windows 目录用已安装 pip 的系统 Python 执行 `py -3 -m pip install --target runtime/pip_lib pip==26.0.1`。也可直接复用相同版本完整安装包的 runtime 和 models 两个目录。
4. 双击启动批处理。首次选用 MiniCPM 时按界面提示联网准备推理组件，具体依赖见 [core/windows_runtime.py](./史师傅厨房-厦大专用版-Windows/core/windows_runtime.py)。

### 运行测试

进入对应的 Mac 或 Windows 源码目录，运行 `python3 -B -m unittest discover -s tests -p "test_doculab_core.py"`、`python3 -B -m unittest discover -s tests -p "test_xmu.py"` 和 `node tests/welcome.js`。Windows 可将 `python3` 换成 `py -3`。在 Windows 备齐模型和 runtime 后，运行 `py -3 -B -m unittest discover -s tests` 可额外检查内置解释器。真实 OCR 测试还需要对应设备和推理依赖。

请勿公开个人密钥、配置文件、文献库或数据库备份。

---

## 六、数据安全与版本更新

- 使用本地 OCR 时，文字识别在本机完成。
- 使用在线翻译、在线 OCR、研读助手或论文 AI 润色时，相关文献内容可能发送至所选择的模型服务商。
- 涉及未公开档案、受限资料及个人隐私的文献，请根据资料使用规定选择适当的处理方式。
- 升级软件前，建议备份个人研究数据。
- 厦大专用版独立维护，请勿使用原版升级包直接覆盖本版本。

---

## 七、许可与致谢

本版本遵循原项目的 [GNU AGPL-3.0 开源许可证](./LICENSE)。

感谢 Devin Shi 开发并开放 DocuLab 源代码，以及对厦大专用版改造与发布的支持。

感谢 OpenBMB 团队发布 MiniCPM-OCR 模型。

- [DocuLab 原项目](https://github.com/devinshi-sudo/DocuLab)
- [MiniCPM-OCR 原项目](https://github.com/OpenBMB/MiniCPM-OCR)

本版本由个人基于开源项目改编，供厦门大学师生教学与科研使用。

---

原版开发：Devin Shi  
厦大专用版改造与维护：DaDa-032

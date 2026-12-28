# 史师傅厨房 · 厦门大学专用版源码

原作 [DocuLab v4.0.0](https://github.com/devinshi-sudo/DocuLab/releases/tag/v4.0.0) · Devin Shi

厦大版改编 · DaDa-032 · 2026-12-27 同步更新。许可见 [LICENSE](LICENSE)。

本次同步到 **4.0.0-XMU.1**，对应[原版提交 dfbc2d3](https://github.com/devinshi-sudo/DocuLab/commit/dfbc2d3ce87a150312036813332bb9b2c51eeeef)。新增「论文写作」，可从项目内的史料仓库引用批注和笔记，核验引文，插入三线表、图片，并导出带脚注的 Word 文稿。同步纳入 v3.9.1 至 v3.9.4 的文件夹整理、全文检索、引注格式、批量恢复和本地服务安全更新。

## 从 Python 源码快速启动

下载并解压 `xmu` 分支后，进入 `DocuLab-XMU-4.0.0-source`。以下命令分别从这个目录执行。请使用 Python 3.11 或更高版本，保留平台目录中的 `core` 和 `web`。

**Mac 终端**

```bash
cd "史师傅厨房-厦大专用版-Mac"
python3 -B DocuLab.py
```

**Windows PowerShell**

```powershell
cd "史师傅厨房-厦大专用版-Windows"
py -3 -B -X utf8 DocuLab.py
```

浏览器会自动打开工作台，默认地址为 `http://127.0.0.1:18765`。首次启动时选择 OCR 引擎和翻译与研读模型。退出时回到终端按 Ctrl+C。新版沿用厦大版的书库和配置，升级前请备份数据库和扫描件。

**这里仅提供 Python 版源码及说明。** 运行工作台和使用远程模型无需下载本地权重。如需本机 MiniCPM-OCR，请按下文准备模型和推理环境。目录中的 HTML 说明书也介绍了云盘完整安装包的用法，源码运行请以本页为准。

## 1. 获取本地 OCR 模型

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

在 `DocuLab-XMU-4.0.0-source` 目录执行，下载工具需要 Python 3.11 或更高版本。建议使用单独的虚拟环境。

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

手动下载也可校验。把文件放进根目录下的 MiniCPM-OCR-1.0 文件夹，在 Mac 执行 `python3 model.py MiniCPM-OCR-1.0`，Windows 执行 `py -3 model.py MiniCPM-OCR-1.0`。八项均为 OK 即与发行版匹配。MISSING 表示缺文件，DIFF 表示内容不同，请检查下载是否完整及仓库版本。脚本读取上游当前文件，若上游更新，请按 model-sha256.json 核对历史版本。

## 2. 从源码运行

从 GitHub 获取整个分支后，请先进入 `DocuLab-XMU-4.0.0-source`，下文称为源码根目录。Mac 和 Windows 各有独立的 core、web、tests 和启动脚本，只需准备所用平台。

### macOS 14 及以上，Apple 芯片

`史师傅厨房-厦大专用版-Mac` 为 Mac 目录。如果从网页下载的脚本没有执行权限，可进入该目录执行 `chmod +x 启动_厦大专用版.command`。仅运行工作台可进入该目录执行 `python3 -B DocuLab.py`。本地 OCR 建议使用 Python 3.13，发行时的依赖版本见 mac-packages.json。无内置 runtime 时，使用下列环境变量指向已校验的模型目录及解释器。

```bash
python3.13 -m venv .ocr
.ocr/bin/python -m pip install torch==2.15.0 torchvision==0.29.2 transformers==5.27.1 pillow==13.0.0 numpy==2.5.5
export DOCULAB_MINICPM_MODEL="$PWD/MiniCPM-OCR-1.0"
export DOCULAB_MINICPM_PYTHON="$PWD/.ocr/bin/python"
cd "史师傅厨房-厦大专用版-Mac"
"$DOCULAB_MINICPM_PYTHON" -B DocuLab.py
```

使用环境变量时，请保持 Mac 目录内无 runtime 和 models/MiniCPM-OCR-1.0 目录。若使用内置环境，模型与 runtime 必须同时就位。

### Windows x64

在 `史师傅厨房-厦大专用版-Windows` 内执行 `py -3 -X utf8 DocuLab.py` 可启动工作台。使用本地 OCR 时需补齐以下目录，单独运行系统 Python 无法替代内置推理解释器。

1. 把校验后的 MiniCPM-OCR-1.0 文件夹复制到 Windows 目录下的 models 中，确认路径为 `models/MiniCPM-OCR-1.0/model.safetensors`，中间不要多套一层目录。
2. 从 [Python 官方 Windows 下载页](https://www.python.org/downloads/windows/) 取 Python 3.14 的 Windows embeddable package (64-bit)，在 Windows 目录下解压为 runtime，确认存在 `runtime/python.exe`。把本源码根目录的 python314._pth 复制到 runtime 中替换同名文件。
3. 在 Windows 目录用已安装 pip 的系统 Python 执行 `py -3 -m pip install --target runtime/pip_lib pip==26.0.1`。也可直接复用相同版本完整安装包的 runtime 和 models 两个目录。
4. 双击启动批处理。首次选用 MiniCPM 时按界面提示联网准备推理组件，具体依赖见 core/windows_runtime.py。

## 3. 测试

在对应平台目录运行 `python3 -B -m unittest discover -s tests -p "test_doculab_core.py"`、`python3 -B -m unittest discover -s tests -p "test_xmu.py"` 和 `node tests/welcome.js`。Windows 可将 `python3` 换成 `py -3`。在 Windows 备齐模型和 runtime 后，运行 `py -3 -B -m unittest discover -s tests` 可额外检查内置解释器。真实 OCR 测试还需要对应设备和推理依赖。

请勿公开个人密钥、配置文件、文献库或数据库备份。

# 史师傅厨房 · 厦门大学专用版源码

原作 [DocuLab v4.0.0](https://github.com/devinshi-sudo/DocuLab/releases/tag/v4.0.0) · Devin Shi

厦大版改编 · DaDa-032 · 2026-12-27 同步更新。许可见 [LICENSE](LICENSE)。

本次同步到 **4.0.0-XMU.1**，对应[原版提交 dfbc2d3](https://github.com/devinshi-sudo/DocuLab/commit/dfbc2d3ce87a150312036813332bb9b2c51eeeef)。新增「论文写作」，可从项目内的史料仓库引用批注和笔记，核验引文，插入三线表、图片，并导出带脚注的 Word 文稿。同步纳入 v3.9.1 至 v3.9.4 的文件夹整理、全文检索、引注格式、批量恢复和本地服务安全更新。

升级前请选择完整备份并退出旧程序。Mac 用户解压新版 App ZIP，替换旧应用。Windows 用户如果已经安装，请先把 `%LOCALAPPDATA%\Programs\DocuLab-XMU` 改名备份，再运行新版 Setup.exe。新版沿用厦大版的数据目录和个人配置。

本版增加厦大 API 接入、首次启动配置和本地 OCR，文献及设置与原版分开保存。**源码包不含模型、Python 运行环境、推理依赖或安装程序。** 两个平台子目录内的说明描述完整发行包，使用源码请先读本页。

只需使用软件的师生请[登录厦大网盘下载完整安装包](https://box.xmu.edu.cn/share/0e357d2a618febc58136a39318)，无需重复下载模型。Mac 选 App ZIP，Windows 选 Setup.exe。Windows 首次使用本地 OCR 可能需要联网安装组件。使用学校服务请自行申请密钥，切勿将密钥写入代码或分享给他人。

## 1. 获取本地 OCR 模型

仅使用远程服务可跳过模型下载。选择 OpenBMB 发布的 **MiniCPM-OCR-1.0 原始 BF16 版**，权重约 2.4 GiB。DSpark 辅助模型和 GGUF 量化文件不能替代该权重。请查阅模型仓库中的许可与说明。

- [ModelScope 国内下载](https://modelscope.cn/models/OpenBMB/MiniCPM-OCR-1.0) · 在文件列表下载下列八项，放在同一文件夹中。构建 Mac 完整包另取 README.md 和 README_zh.md。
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

## 3. 构建与测试

- Mac 完整包需 Apple Silicon、Conda Python 3.13 基础环境及其包缓存、包含上列依赖的虚拟环境和 Xcode 命令行工具。在干净的 Mac 源码目录用该环境运行 `python build/prepare_minicpm_mac.py ../MiniCPM-OCR-1.0`，再运行 `bash build/stage_xmu.sh`。返回源码根目录，创建空的 安装包 目录，在其中新建 SHA256.txt 并写入一个空行（可用 `echo > 安装包/SHA256.txt`） 后运行 `bash packaging/mac_zip.sh`。脚本会生成并解压验证 App ZIP，需充足磁盘空间。签名为临时签名，未经 Apple 公证。
- Windows 完整包的打包脚本在 Mac 上执行。先按上文补齐 Windows 目录中的 runtime 和 models，使用 Python 3.11+ 在该目录运行 `python3 -B build_windows.py --stage` 生成 release.json 和分享包。返回根目录，确认 安装包 目录存在，运行 `python3 packaging/win.py`，需要支持 Windows x64 目标的 clang。打包前清理模型下载缓存和无关文件。目录 packaging 含安装器源码，解压时请保留。
- 分别进入平台目录执行 `python3 -B -m unittest discover -s tests` 和 `node tests/welcome.js`。Windows 可将 python3 换成 py -3。Windows 的 test_interpreter 需要完整 runtime 和模型。真实 OCR 测试还需要对应设备和依赖。
- 不要把运行生成的用户数据、密钥、个人配置或数据库备份放入分享包。

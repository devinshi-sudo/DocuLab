# 史师傅厨房 · DocuLab 厦门大学专用版

**AI 史料研读工作台 · XMU Edition**

基于 [DocuLab v3.9.0](https://github.com/devinshi-sudo/DocuLab/releases/tag/v3.9.0) 改编

原版开发：Devin Shi  
厦大专用版改造与维护：[DaDa-032](https://github.com/DaDa-032)

---

## 一、软件下载

### [点击进入厦门大学云盘下载安装包](https://box.xmu.edu.cn/share/0e357d2a618febc58136a39318)

> 下载须登录厦门大学账号。请根据自己的操作系统选择相应的安装包。

| 操作系统 | 安装包 | 适用设备 |
| --- | --- | --- |
| macOS | App.zip | Apple Silicon（M 系列芯片），macOS 14 及以上 |
| Windows | Setup.exe | Windows x64 |

- 安装包内置 Python 运行环境及 MiniCPM-OCR 1.0 模型。
- 无须自行安装 Python 或单独下载模型权重。
- Windows 首次使用本地 OCR 时，可能需要联网安装推理组件。
- 详细操作方法请参阅随软件提供的使用说明。

**请使用上方厦门大学云盘中的安装包。GitHub 右侧 Releases 提供的是原版软件。**

---

## 二、版本介绍

史师傅厨房（DocuLab）是由 Devin Shi 开发的一款面向历史学、文献学及其他人文社会科学研究者的本地化 AI 史料研读平台，支持文献识别、翻译、批注、术语管理、项目书库及 Obsidian 知识同步等功能。

经原作者授权，DaDa-032 在 DocuLab v3.9.0 的基础上进行了适配与改造，方便厦门大学师生利用学校提供的大模型服务开展教学与科研工作。

厦大专用版保留原版的主要功能，并增加以下功能。

### 1. 接入厦门大学大模型服务

支持绑定厦门大学个人 API Key，调用学校提供的大语言模型，完成文献翻译、史料研读及其他辅助研究工作。

### 2. 集成本地 OCR 模型

内置由 OpenBMB 发布的 MiniCPM-OCR 1.0 模型，支持在本机进行文字识别。

使用本地 OCR 时，无须将待识别的文献图像上传至第三方 OCR 服务。

### 3. 首次启动配置向导

首次启动时，可以根据个人需要完成以下设置：

- 绑定厦门大学 API Key；
- 选择 OCR 引擎；
- 选择文献翻译模型；
- 选择研读助手模型。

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

## 五、源代码与模型下载

### [查看厦大专用版完整应用源码](https://github.com/devinshi-sudo/DocuLab/tree/xmu/DocuLab-XMU-3.9.0-source)

厦大专用版的应用源码、打包脚本及相关技术说明均存放于上述目录中。

**公开源码不包含模型权重、Python 运行环境及第三方推理依赖。**

从源码部署软件的用户，如需使用本地 OCR 功能，请自行下载 MiniCPM-OCR 1.0 原始模型。

| 下载渠道 | 模型地址 |
| --- | --- |
| ModelScope 魔搭社区 | [OpenBMB/MiniCPM-OCR-1.0](https://modelscope.cn/models/OpenBMB/MiniCPM-OCR-1.0) |
| Hugging Face | [openbmb/MiniCPM-OCR-1.0](https://huggingface.co/openbmb/MiniCPM-OCR-1.0) |

模型权重约为 2.4 GiB。请下载原始 BF16 版本。

详细的模型下载、文件校验、运行环境配置及软件打包方法，请参阅：

- [源码部署与模型配置说明](./DocuLab-XMU-3.9.0-source/README.md)
- [模型下载与校验脚本](./DocuLab-XMU-3.9.0-source/model.py)

直接使用厦门大学云盘安装包的用户无须重复下载模型。

---

## 六、数据安全与版本更新

- 使用本地 OCR 时，文字识别在本机完成。
- 使用在线翻译、在线 OCR 或研读助手时，相关文献内容可能发送至所选择的模型服务商。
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

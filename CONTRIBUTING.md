# 参与贡献 · Contributing to DocuLab（史师傅厨房）

感谢你对 **DocuLab（史师傅厨房）** 的关注！欢迎所有研究者、开发者、高校团队参与 Bug 反馈、功能改进、多语种适配与文档完善。

---

## 一、项目核心原则（提交代码前请先了解）

1. **零第三方 Python 依赖**：核心运行环境严格限定在 **Python 3.8+ 标准库 + SQLite + 离线前端静态资源**，禁止向核心服务端引入需要 `pip install` 的第三方库（`PyInstaller` 仅用于打包阶段）。
2. **数据安全优先**：所有数据库结构变更必须通过 `core/storage.py` 中的无损 `ALTER TABLE` 迁移完成，确保老版本 `DocuLab_Data` 自动平滑升级且绝不丢失用户已有文献、笔记与批注。
3. **三层研读架构**：围绕「文献研读层 / 项目记忆层 / 知识同步层」演进，保持工具克制与学术严谨性。
4. **界面与代码规范**：
   - 不在 `.nav-rail`、`.topbar`、`.workbench-toolbar` 上直接添加 `backdrop-filter` 或 `overflow-x: auto`。
   - 前端禁止引入内联 `<script>` 或内联 `onclick=` 事件（保持与严格 CSP `script-src 'self'` 兼容）。
   - 所有对外文件名、数据目录与发布附件均采用规范英文/通用命名，不包含旧版历史遗留代号。
   - 若涉及版本号变更，须同步更新 `core/server.py`（`APP_VERSION`、`RELEASE_DATE`）、`web/index.html`（静态缓存版本与 `#aboutReleaseDateText`）及 `README.md` / `使用说明_README.md`。

---

## 二、本地开发环境启动与验证

```bash
# 1. 克隆仓库
git clone https://github.com/devinshi-sudo/DocuLab.git
cd DocuLab

# 2. 直接启动本地开发服务（无需安装任何第三方 Python 包）
python3 start.py
```

提交 Pull Request 前，请务必在本地跑通以下全部校验（与 GitHub Actions CI 完全一致）：

```bash
# Python 语法编译校验
python3 -m compileall -q core build tests

# 前端 JS 语法与 CSS 括号配平校验
node --check web/app.js
python3 -c 'from pathlib import Path; s = Path("web/styles.css").read_text(encoding="utf-8"); assert s.count("{") == s.count("}")'

# 运行标准库 unittest 自动化回归测试
python3 -m unittest discover -s tests -v
```

---

## 三、提交 Issue 与 Pull Request 指南

- **提交 Bug 报告**：请使用 Issue 中的 Bug 模板，写明 DocuLab 版本号、操作系统（macOS Apple Silicon / Intel / Windows）、复现步骤与截图。**请勿在 Issue 或日志中粘贴你的 API Key 或私密文献原件。**
- **提交功能建议**：请说明具体的研究工作流痛点与预期交互，尽量保持单次 PR 聚焦于单一明确目标。
- **补充测试**：修改后端逻辑（如引文格式、SQLite 存储、HTTP 接口、Obsidian 导出、安全边界）时，请在 `tests/test_doculab_core.py` 中补充对应的 `unittest` 用例。

---

## 四、开源协议与高校/机构定制版说明（AGPL-3.0）

DocuLab 采用 **GNU Affero General Public License v3.0（AGPL-3.0）** 开源协议：

- **个人与学术使用**：完全免费开源，欢迎自由使用、学习与贡献代码。
- **二次开发与高校专用版**：非常欢迎各高校、科研机构基于 DocuLab 适配校内大模型服务或本地 OCR 引擎（参考 [厦门大学专用版 XMU Edition](https://github.com/devinshi-sudo/DocuLab/tree/xmu) 的合作模式）。公开发布修改版时，请遵守 AGPL-3.0 协议保留原作者署名并开放对应修改源码，也欢迎通过 Issue 联系原作者在 README 中收录展示。
- **特殊授权与机构合作**：如机构或企业因内网部署、闭源集成等场景需要 AGPL-3.0 之外的商业/机构双授权，请通过 GitHub Issue 或仓库主页联系方式与原作者沟通。

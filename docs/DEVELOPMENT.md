# DocuLab 开发者架构与本地 API 参考

本文档面向希望阅读源码、二次开发或适配高校专用版的开发者，简要说明 DocuLab 的目录边界、数据模型、安全策略与本地 REST API。

---

## 一、目录与模块边界

```text
DocuLab/
├── start.py                     # 跨平台启动入口（本地服务启动、浏览器唤醒、--server-daemon 后台常驻模式）
├── core/
│   ├── server.py                # 零依赖本地 HTTP 服务（ThreadingHTTPServer）、安全头、静态资源缓存与 REST API 路由
│   ├── storage.py               # SQLite 持久化层（WAL 模式、PRAGMA quick_check、无损迁移、五重防丢快照、API Key 脱敏）
│   ├── llm_client.py            # 多模型统一适配器（OpenAI 兼容 / Gemini / Claude / Ollama / MinerU / PaddleOCR）
│   ├── citation_formatter.py    # 联网查书目（Crossref / Open Library）与严格 Chicago 17th / 《历史研究》自动语种格式化
│   ├── obsidian_exporter.py     # Markdown / Obsidian 双向链接与富文本批注无损导出
│   └── updater.py               # 版本检查、本地目录选择器与跨平台原生工具
├── web/
│   ├── index.html               # 单页应用入口（零内联脚本，严格兼容 CSP）
│   ├── app.js                   # 前端交互逻辑（PDF.js 浏览、富文本批注层、拖拽分类、引文引擎镜像）
│   ├── styles.css               # 4 套护眼主题与布局样式
│   └── vendor/                  # 离线 PDF.js 运行时与 Worker
├── tests/
│   └── test_doculab_core.py     # 标准库 unittest 回归测试套件（安全、WAL、分类、引文、导出）
├── build/                       # macOS (.dmg) 与 Windows (Setup.exe) 打包脚本与规范
└── .github/workflows/
    ├── ci.yml                   # Push / PR 自动语法校验与 unittest 测试
    └── release.yml              # Tag 触发：先跑测试门禁，再并行构建 4 端安装包并生成草稿 Release
```

---

## 二、本地 SQLite 数据模型与并发策略

数据默认存储于用户目录下的 `DocuLab_Data/doculab.db`（支持通过 `DOCULAB_DATA_DIR` 环境变量或在设置中自定义目录）：

- **并发与安全**：每次打开连接自动启用 `PRAGMA foreign_keys = ON`、`PRAGMA journal_mode = WAL`、`PRAGMA synchronous = NORMAL`、`PRAGMA busy_timeout = 15000`；POSIX 系统下自动将数据库文件权限收紧为 `0600`。
- **完整性校验**：启动及创建自动快照前执行 `PRAGMA quick_check`，校验未通过时不覆盖健康备份。
- **核心数据表**：
  - `projects`：研究项目元数据、领域记忆（`domain_memory`）、术语表（`glossary_json`）、自定义分类列表（`custom_folders_json`）。
  - `documents`：文献元数据、原文/译文分页结构（`segments_json`）、实体（`entities_json`）、书目信息（`bib_json`）、逻辑分类归属（`custom_folder`，`__ROOT__` 表示从导入文件夹显式移回根目录，不改动 `filename` 与 `file_relpath`）。
  - `text_annotations`：独立文本批注表（记录 `segment_id`、`field`、字符偏移与上下文锚点、加粗/高亮/文字色/批注内容）。
  - `providers` & `settings`：模型服务商配置与平台设置。

---

## 三、本地安全边界

- **监听地址**：默认仅绑定 `127.0.0.1`（不向局域网暴露）。
- **Host / Origin 防护**：`DocuLabHandler._check_local_request()` 拒绝非 `127.0.0.1` / `localhost` / `::1` 的 `Host` 头（防 DNS Rebinding），并拦截外部 `Origin` / `Referer` 发起的所有写操作（`POST` / `PUT` / `DELETE`）。
- **CSP 与安全响应头**：所有响应均下发 `Content-Security-Policy`（`script-src 'self'`）、`X-Content-Type-Options: nosniff`、`X-Frame-Options: DENY`、`Referrer-Policy: same-origin`。
- **API Key 脱敏**：`/api/providers` 仅向前端返回掩码与 `has_api_key`，真实密钥仅在后端运行时按需从 SQLite 读取。

---

## 四、核心本地 REST API 概览

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/api/health` | 返回服务状态、版本号、`release_date`、`db_integrity_ok` |
| `GET` / `POST` | `/api/providers` | 获取（脱敏）或保存模型服务商配置 |
| `POST` | `/api/providers/test` | 测试模型连接（自动在后端还原已保存的真实 API Key） |
| `GET` / `POST` | `/api/projects` | 列出或新建研究项目 |
| `POST` / `PUT` | `/api/projects/<pid>/folders` | 新建持久化空分类 / 重命名分类 |
| `POST` | `/api/projects/<pid>/folders/dissolve` | 安全解散分类（文献移回根目录，不删除文献） |
| `GET` | `/api/projects/<pid>/bibliography?style=auto\|chicago\|lishi` | 按自动语种、Chicago 17th 或《历史研究》导出项目参考文献表 |
| `GET` / `POST` | `/api/documents` | 获取项目文献列表 / 导入文献 |
| `GET` / `PUT` / `DELETE` | `/api/documents/<doc_id>` | 读取单篇文献全文、更新内容或 `custom_folder`、删除文献 |
| `GET` / `POST` | `/api/documents/<doc_id>/annotations` | 读取或创建划词加粗/高亮/批注 |
| `POST` | `/api/obsidian/preview` & `/api/obsidian/sync` | 预览或同步单篇文献至 Obsidian Vault |

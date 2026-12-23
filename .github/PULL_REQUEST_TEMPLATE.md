## 改动说明
简要说明本次 PR 解决的问题或新增的能力：

## 自查清单
- [ ] 未向核心运行时引入任何第三方 Python 依赖（保持纯标准库）
- [ ] 已通过 `python3 -m compileall -q core build tests`
- [ ] 已通过 `node --check web/app.js` 与 `web/styles.css` 括号配平检查
- [ ] 已通过 `python3 -m unittest discover -s tests -v`（如有新逻辑已补充对应测试用例）
- [ ] 前端未新增内联 `<script>` 或 `onclick=`（兼容严格 CSP）
- [ ] 未包含硬编码的 API Key、个人数据或临时测试文件
- [ ] 若涉及版本升级，已同步更新 `core/server.py`、`web/index.html` 与 `README.md` 的 `Release Date`

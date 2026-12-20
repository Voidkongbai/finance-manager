# AGENTS.md

本项目为「账与本」私有财务管理系统（Vue 3 + TypeScript + Vite 前端，FastAPI + SQLite Schema v11 后端，内置服务端 AI 财务助手与 iPhone 快捷指令识图记账）。

## Git 提交规范

- **提交信息一律使用中文**：`git commit` 的标题与正文内容全部用中文填写（可采用 `类型(范围): 中文说明` 格式，如 `feat(agent): 优化输入框自动增高` 或 `docs: 更新通用部署说明`）。
- **提交前核对变更范围**：确认 `.env`、数据库（`*.sqlite*` / `.demo/` / `data/`）、凭据、构建产物与本地运维文档（`LOCAL_OPS.md` / `*.local.md`）均未被暂存。
- **公开文档保持通用**：`README.md` 面向外部使用者编写；针对单台机器的运维配置（如 `launchctl`、个人隧道）写入被 Git 忽略的 `LOCAL_OPS.md`。
- **可追溯回退**：撤销已提交改动优先使用 `git revert`，仅在用户明确要求时推送到远端。

## 开发与架构约定

- **精确金额与领域服务层**：金额对外使用十进制字符串、内部使用整数分运算。HTTP 接口与 AI Agent 工具对账本、账户、分类、流水、周期账单和实物资产的写操作统一通过后端领域服务层执行，并写入 `audit_events` 审计日志。
- **严格 CSP 与前端实现**：全站执行 `script-src 'self'; style-src 'self'; connect-src 'self'`。样式统一写在 `frontend/src/styles.css` 中，保持零内联 `style` 与零 `v-html`；Agent 回复渲染复用 `MarkdownBlocks.vue`。
- **响应式与构建联动**：修改前端时同时兼顾桌面端与移动端，优先保证移动端（`402 × 874` 逻辑视口）显示正常。Vite 构建直接输出至 `backend/src/finance_manager/static/`（不纳入 Git），修改前端后需重新构建以使后端静态站点生效。
- **LLM 凭据仅由 `.env` 托管**：模型接口地址、API Key 与代理配置均由本地 `.env`（或进程环境变量）提供；网页端只展示脱敏状态与模型切换，不提供 URL/Key 编辑入口，也不向数据库写入密钥。测试 `test_agent.py` 需保持 `ENV_FILE` 隔离，避免读取本地真实 `.env`。

## 变更验收门禁

完成修改后，按变更范围运行对应检查直至全部通过：

```bash
# 前端：格式检查、TypeScript 校验、构建静态产物、单测
npm --prefix frontend run format:check && npm --prefix frontend run build && npm --prefix frontend run test

# 后端：核心单元、集成、安全与 Agent 测试
PYTHONPATH=backend/src .venv/bin/pytest backend/tests -q -k "not real_http and not runtime_openapi"
```

## 参考文档索引（按需阅读）

- 调整业务口径或页面交互 → `docs/UI.md`
- 调整 HTTP 协议、认证会话、CSRF 或 SSRF 边界 → `docs/API.md`、`docs/SECURITY.md`
- 调整 Excel 导入导出或只读令牌 API → `docs/EXCEL.md`、`docs/READ_API_V1.md`
- 数据库备份恢复与容器运维 → `docs/OPERATIONS.md`；涉及本机常驻服务重启时，若根目录存在本地文件 `LOCAL_OPS.md`，先查阅其中的启动与验活步骤。

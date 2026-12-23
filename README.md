# 账与本 · 本地财务管理系统

基于 **Vue 3 + TypeScript + Vite** 前端与 **FastAPI + SQLite（Schema v13）** 后端构建的个人/家庭私有财务管理系统。支持独立账号隔离、私有多账本、跨账本共享资金账户、精确整数分记账、周期账单、实物资产管理、Excel 导入导出，以及内置的**服务端 AI 财务助手（Agent）**与 **iPhone 快捷指令一键识图记账**。

界面全面适配桌面端与移动端，采用无内联脚本与无内联样式的严格 CSP 安全基线，全部数据与模型凭据均保存在本地。

---

## 核心功能

### 1. 账本、账户与精确流水
- **独立用户与多账本**：每用户仅可访问自己名下的账本；一账一种币种（支持 `CNY/USD/EUR/GBP/HKD/SGD/AUD/CAD/CHF/NZD`），不隐式换汇。
- **跨账本共享资金账户**：同币种账户在多账本间共享开户余额与流水变动，同时提供「跨账本全局余额」与「单账本净额」双口径。
- **五类流水与审计**：支持收入、支出、转账、信用卡还款、关联原流水部分/全额退款，支持修改（乐观锁校验）与作废，全链路写入 `audit_events` 审计日志。
- **精确金额口径**：所有金额以十进制字符串传输、内部以整数分存储（拒绝浮点误差）；开户余额不计入收入，转账与还款不计入消费，退款按发生日冲减原分类。

### 2. 统计分析、周期账单与实物资产
- **收支统计与日历**：提供账本概览、按日/月/分类收支趋势图、跨账本同币种合并统计及记账日历视图。
- **周期账单**：支持按日/周/月/年自定义周期计划，单月多期排期展示与逐期实扣确认落账。
- **实物资产（CNY）**：记录持有物件、分类、购入价与数量、历史二手估值，自动计算持有天数、加权日均成本与折旧率，支持 JSON 备份合并导入导出。
- **Excel 往返**：支持模板与示例下载、先 dry-run 预览校验后整批原子导入，以及完整账本导出。

### 3. 内置 AI 财务助手（Agent）
- **本地 `.env` 统一托管模型凭据**：`LLM_BASE_URL`、`LLM_API_KEY`、`LLM_MODEL`、`LLM_API_FORMAT` 与代理设置均由本地 `.env`（或环境变量）管理，**网页端不提供修改接口地址和 API Key 的入口，也不向数据库持久化任何 API Key**；修改 `.env` 后可直接生效，前端仅展示脱敏尾号（如 `sk-••••uRew`）并支持拉取模型列表、切换模型与测试连接。自动兼容 **OpenAI 兼容接口**（DeepSeek、千问、OpenRouter、本地 Ollama 等）与 **Anthropic `/v1/messages`**。
- **14 个财务与联网领域 Tools**：
  - 查账与分析：`get_workspace_context`（账本/账户/分类词典与余额）、`search_transactions`（含备注与金额区间检索）、`analyze_finances`（整数分精确统计与环比上期涨跌幅）、`inspect_recurring_and_assets`（周期账单与实物资产）。
  - 记账与管理：`record_transactions`（单/批量录入）、`reconcile_account_balance`（**一键对账补差**，输入实际余额自动算差额对齐账面）、`modify_or_void_transaction`、`manage_taxonomy`、`manage_recurring_bill`、`manage_physical_asset`。
  - 联网查商品与消费决策：`web_search`、`web_fetch`（默认接入 Exa 托管 MCP，**免 API Key 即开即用**，可查商品参考价、什么值得买历史好价、口碑评测并结合账本余额给预算建议；支持在 `.env` 中通过 `WEB_SEARCH_ENABLED=0` 关闭或配置可选 `EXA_API_KEY` 提额）。
  - 技能与记忆：`load_skill`、`manage_memory`。
- **8 大内置专业 Skills + 自定义 Skill**：
  - 内置 `quick-bookkeeping`（极简口语速记与同音错别字账户容错）、`image-bookkeeping`（支付截图/小票识图记账）、`shopping-advisor`（商品查价与结合预算的消费决策顾问）、`balance-reconciliation`（对账补差）、`financial-analysis`（多维收支诊断）、`batch-bill-import`（多行账单文本批量解析）、`recurring-steward`（周期订阅管家）、`asset-valuation`（实物资产折旧评估），按需渐进加载，并支持在网页端新增或编辑自定义 Skill。
- **单会话可配置上下文压缩与长期记忆**：
  - 每用户维护全局唯一持久会话，支持自定义自动压缩阈值（默认 `200k`，范围 `16k – 1000k`，内置 `64k/100k/128k/200k/400k` 快捷预设），超阈值自动将早期对话浓缩为 `<session_summary>` 并保留最近 6 轮原文，同时支持手动压缩与清空。
  - 长期记账偏好与账户/分类映射独立存于 `agent_memories`，跨压缩永久保留。
- **Prompt 前缀缓存优化**：System Prompt 采用静态优先排布，动态时间戳、当前选中账本与写操作模式注入每轮用户消息末尾发送给模型（前端聊天气泡不展示元数据标签），切换账本或跨天不破坏历史 KV Cache 前缀；Anthropic 协议同时附加 `cache_control: ephemeral` 断点。
- **分级写操作安全确认**：默认 `smart` 模式（高置信度单笔常规记账直接落库并渲染带「一键撤销」的流水卡片；批量记账、对账补差、修改/作废旧账等先出预览卡片，确认后再提交事务），可切换 `confirm_all` 或 `auto_all`。
- **双形态交互**：提供独立 `/agent` 页面与桌面端侧边伴随抽屉，写操作完成后自动同步刷新当前页面的余额与流水。

---

## 快速开始

### 方式一：Docker 一键部署（推荐）

只需安装 **Docker** 与 **Docker Compose**，克隆仓库后即可直接构建并启动完整前后端服务：

```bash
git clone https://github.com/Voidkongbai/finance-manager.git
cd finance-manager
docker compose up -d --build
```

> 若不想在本地编译前端，也可在 `.env` 中设置 `IMAGE_NAME=ghcr.io/voidkongbai/finance-manager:latest`，然后直接执行 `docker compose pull && docker compose up -d` 使用 GitHub Actions 预构建的多架构镜像（支持 `linux/amd64` 与 `linux/arm64`）。

首次启动后，交互式创建登录账号（密码 12–128 位，终端隐藏输入）：

```bash
docker compose exec -it api finance-admin user-create admin
```

随后打开 **http://127.0.0.1:8000/** 登录使用。

#### 反向代理与 HTTPS 部署说明

如需通过自有域名提供 HTTPS 访问：

1. 在 `.env` 中启用生产模式并设置精确访问源：
   ```env
   APP_MODE=production
   APP_ORIGIN=https://finance.example.com
   ```
2. 使用 **Nginx** 或 **Caddy** 终止 HTTPS，并将流量反向代理至 `http://127.0.0.1:8000`，确保透传原始 `Host` 请求头（例如 Nginx 中设置 `proxy_set_header Host $host;`）。

#### 容器日常运维命令

```bash
# 查看健康状态与日志
docker compose ps
docker compose logs -f api

# 在线一致性备份（保存到持久化卷 finance_backups）
docker compose exec api finance-admin backup /app/backups/backup-$(date +%Y%m%d).sqlite3

# 离线恢复（先停止应用，再恢复并重启）
docker compose stop api
docker compose run --rm --no-deps api finance-admin restore /app/backups/backup-20261214.sqlite3 --confirm-stopped
docker compose up -d
```

> 数据持久化：容器以只读根文件系统与非 root 用户（`10001:10001`）运行，数据保存在独立持久化卷中：`finance_data`（SQLite 主库 `/app/data`）、`finance_backups`（备份文件 `/app/backups`）、`finance_runtime`（运行时目录 `/app/runtime`）。

---

### 方式二：本机源码运行

环境要求：**Python 3.13**、**Node.js 22.12+**、**npm**。

```bash
git clone https://github.com/Voidkongbai/finance-manager.git
cd finance-manager
./scripts/setup.sh
./scripts/manage.sh init
./scripts/manage.sh user-create admin
./scripts/dev.sh
```

- `user-create` 会在终端隐藏输入 12–128 位密码，不将密码写入命令历史或配置文件。
- 启动后访问 **http://127.0.0.1:8000/** 登录使用。
- 需要前端热更新开发时运行 `./scripts/dev.sh --hot`，访问 **http://127.0.0.1:5173/static/**（Vite 会将 `/api` 代理至后端 `8000` 端口）。

#### 独立演示库体验

可使用仓库配套的演示库 `.demo/demo.sqlite3`（账号 `demo`，随机密码保存在本机 `0600` 权限的 `.demo/credentials.json`），不会影响正式库 `data/finance.sqlite3`：

```bash
./scripts/dev.sh --demo
```

停机后清空或重建演示库（详参 [docs/DEMO.md](docs/DEMO.md)）：

```bash
./scripts/manage.sh demo clear --confirm-stopped
./scripts/manage.sh demo rebuild --confirm-stopped
```

---

## 配置 AI 财务助手（`.env`）

不配置 LLM 凭据时，所有记账、统计、周期账单与实物资产功能均可正常使用。如需启用内置 AI 财务助手，在项目根目录创建 `.env` 文件即可：

```bash
cp .env.example .env
chmod 600 .env
```

按你的模型供应商填写以下关键配置：

```env
LLM_BASE_URL=https://api.deepseek.com/v1
LLM_API_KEY=你的_API_Key
LLM_MODEL=deepseek-chat
LLM_API_FORMAT=auto
```

- **本机源码运行**：服务端会实时读取项目根目录的 `.env`，保存后在网页端打开「AI 助手 → 设置」点击「刷新 .env」即可生效，无需重启服务。
- **Docker 运行**：修改 `.env` 后执行 `docker compose up -d` 重新载入环境变量。
- **连接本机模型（如 Ollama / 本地网关）**：在 `.env` 中额外设置 `ALLOW_LOCAL_LLM=1`（默认拦截回环与私网地址以防 SSRF）。

---

## 安全架构说明

项目定位于**私有本地财务系统**：账本数据与 LLM API Key 全部留在本地，通过独立的账号密码认证与严格的前后端校验保障访问安全。

- **认证与会话**：密码使用 `argon2-cffi`（Argon2id，64 MiB、3 passes）；无公开注册入口，账号仅由离线终端创建；登录签发 72 小时 `HttpOnly + SameSite=Strict` 会话 Cookie（HTTPS 下自动启用 `Secure` 与 `__Host-` 前缀），数据库仅存 SHA-256 摘要；所有写操作校验会话绑定 `X-CSRF-Token`、精确 `Origin` 与 `Host`；登录具备数据库持久限流。
- **前端内容安全**：全站执行严格 CSP（`script-src 'self'; style-src 'self'; connect-src 'self'`），前端使用自研 AST 块级 Markdown 渲染组件，**零 `v-html`、零内联样式**。
- **LLM 凭据本地托管**：
  1. API Key、Base URL 与代理设置完全收口到本地 `.env` 文件（`.gitignore` 与 `.dockerignore` 严格排除），网页端无 URL/Key 编辑入口，数据库不保存 API Key；
  2. 接口响应仅返回脱敏尾号（如 `sk-••••uRew`），`localStorage` 零密钥；
  3. 服务端内置 SSRF 防护与重定向拦截（默认强制 `https://`、拦截私网/回环/云元数据 IP、`follow_redirects=False`、异常信息自动脱敏）。
- **只读 API v1**：支持离线按账本签发与吊销 256 位只读令牌，详参 [docs/READ_API_V1.md](docs/READ_API_V1.md)。

---

## 环境变量配置（`.env`）

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `LLM_BASE_URL` | *(空)* | AI 助手上游接口地址（如 `https://api.deepseek.com/v1`） |
| `LLM_API_KEY` | *(空)* | AI 助手 API Key（仅本地 `.env` 读取，绝不入库或回显明文） |
| `LLM_MODEL` | *(空)* | 默认模型名称（如 `deepseek-chat`），网页端可在同供应商下切换 |
| `LLM_REASONING_EFFORT` | *(空)* | 默认思考强度（留空由模型自行决定）：`none` / `low` / `medium` / `high`，网页端可按需切换 |
| `LLM_API_FORMAT` | `auto` | 接口协议：`auto`（自动识别）/ `openai` / `anthropic` |
| `LLM_USE_PROXY` | `0` | 设为 `1` 时经 `AGENT_PROXY_URL` 访问海外模型供应商 |
| `AGENT_PROXY_URL` | `http://127.0.0.1:7897` | 开启 `LLM_USE_PROXY=1` 时使用的代理地址（亦可读取 `HTTPS_PROXY`） |
| `ALLOW_LOCAL_LLM` | `0` | 设为 `1` 时允许 Agent 连接本机回环地址（如本地 Ollama） |
| `WEB_SEARCH_ENABLED` | `1` | 是否开启 Agent 联网查商品工具（`web_search` / `web_fetch`），设为 `0` 关闭 |
| `EXA_API_KEY` | *(空)* | 可选：Exa API Key，留空时免 Key 使用托管 MCP，填写可提升速率额度 |
| `WEB_SEARCH_USE_PROXY` | `auto` | 联网搜索代理策略：`auto`（自动直连/代理回退）/ `1`（强制代理）/ `0`（强制直连） |
| `APP_MODE` | `development` | `development` 或 `production`（生产模式要求 `APP_ORIGIN` 为 HTTPS） |
| `APP_ORIGIN` | `http://127.0.0.1:8000` | 唯一可信站点来源，用于精确校验 `Host` 与 `Origin` |
| `DATABASE_PATH` | `data/finance.sqlite3` | SQLite 数据库路径；结构升级前自动生成 `pre-migrate-*.sqlite3` 备份 |

---

## 项目目录

| 目录 | 说明 |
| --- | --- |
| `backend/` | FastAPI 后端、精确锁文件（`requirements.lock` / `requirements-test.lock`）、财务业务内核、Agent 运行时与内置 `agent_skills/*.md`、后端测试 |
| `frontend/` | Vue 3 + TypeScript + Vite 前端工程，按 `views / components / composables / api / types / utils` 拆分；构建产物输出至 `backend/src/finance_manager/static/` |
| `scripts/` | 本地安装（`setup.sh`）、开发启动（`dev.sh`）、离线运维（`manage.sh`）、测试与打包脚本 |
| `docs/` | [界面与业务口径](docs/UI.md)、[API 协议](docs/API.md)、[安全说明](docs/SECURITY.md)、[运维与备份恢复](docs/OPERATIONS.md)、[Excel 格式](docs/EXCEL.md)、[只读 API](docs/READ_API_V1.md) |
| `Dockerfile`、`docker-compose.yml`、`.env.example` | 根目录一键 Docker 构建与 Compose 部署配置（多阶段构建、只读根文件系统、数据卷分离） |
| `.github/workflows/docker.yml` | GitHub Actions 自动构建、容器健康检查与多架构镜像（`amd64/arm64`）推送至 GHCR |
| `deploy/` | 强制 HTTPS 生产模式容器模板 |
| `data/`、`backups/`、`runtime/`、`.demo/` | 本机数据库、备份、运行时数据与演示库，全部由 `.gitignore` 排除，不进入 Git |

---

## 测试与维护

```bash
# 运行后端测试（单元 + 集成 + 安全 + Agent）
PYTHONPATH=backend/src .venv/bin/pytest backend/tests -q

# 运行前端格式化检查、TypeScript 类型检查、构建与 Vitest 单测
npm --prefix frontend run format:check
npm --prefix frontend run build
npm --prefix frontend run test

# 在线一致性备份与离线恢复（恢复前需先停止服务）
./scripts/manage.sh backup backups/manual-backup.sqlite3
./scripts/manage.sh restore backups/manual-backup.sqlite3 --confirm-stopped
```

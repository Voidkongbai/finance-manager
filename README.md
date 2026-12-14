# 账与本 · 本地财务管理系统

基于 **Vue 3 + TypeScript + Vite** 前端与 **FastAPI + SQLite（Schema v10）** 后端构建的个人/家庭本地财务管理系统。支持独立账号隔离、私有多账本、跨账本共享资金账户、精确整数分记账、周期账单、实物资产管理、Excel 导入导出，以及内置的**服务端 AI 财务助手（Agent）**。

界面全面适配桌面端与移动端（已针对 iPhone 17 `402 × 874` 视口做专项排版与触控优化），采用无内联脚本/样式的严格 CSP 安全基线。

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
- **本地 `.env` 统一托管 LLM 供应商**：所有 `LLM_BASE_URL`、`LLM_API_KEY`、`LLM_MODEL`、`LLM_API_FORMAT` 与代理配置均由本地 `.env`（或进程环境变量）管理，**网页端不提供修改接口地址和 API Key 的入口，也不向数据库持久化任何 API Key**；本机运行时修改 `.env` 立即生效，前端仅展示脱敏尾号（如 `sk-••••uRew`）并支持一键拉取模型、切换当前模型与测试连接。服务端自动适配 **OpenAI 兼容接口**（DeepSeek、千问、OpenRouter、中转站等）与 **Anthropic `/v1/messages`**。
- **12 个财务领域 Tools**：
  - 查账与分析：`get_workspace_context`（账本/账户/分类词典与余额）、`search_transactions`（含备注与金额区间检索）、`analyze_finances`（整数分精确统计与环比上期涨跌幅）、`inspect_recurring_and_assets`（周期账单与实物资产）。
  - 记账与管理：`record_transactions`（单/批量录入）、`reconcile_account_balance`（**一键对账补差**，输入实际余额自动算差额对齐账面）、`modify_or_void_transaction`、`manage_taxonomy`、`manage_recurring_bill`、`manage_physical_asset`。
  - 技能与记忆：`load_skill`、`manage_memory`。
- **6 大内置财务 Skills + 自定义 Skill**：
  - 内置 `quick-bookkeeping`（极简口语速记与同音错别字账户容错）、`balance-reconciliation`（对账补差）、`financial-analysis`（多维收支诊断）、`batch-bill-import`（多行账单文本批量解析）、`recurring-steward`（周期订阅管家）、`asset-valuation`（实物资产折旧评估），按需渐进加载，并支持在前端新增/编辑自定义 Skill。
- **单会话可配置上下文压缩与长期记忆**：
  - 每用户维护全局唯一持久会话，支持自由配置自动压缩阈值（默认 `200k`，可选范围 `16k – 1000k`，内置 `64k/100k/128k/200k/400k` 快捷预设），超阈值自动将早期对话浓缩为 `<session_summary>` 并保留最近 6 轮原文，同时支持手动压缩与清空。
  - 长期记账偏好与账户/分类映射独立存于 `agent_memories`，跨压缩永久保留。
- **Prompt 前缀缓存优化**：System Prompt 采用静态优先排布，动态北京时间时间戳、当前前端选中账本与写操作模式固化在每轮 `user` 消息末尾发送给模型（前端聊天气泡不展示元数据标签），切换账本或跨天不破坏历史 KV Cache 前缀；Anthropic 协议同时附加 `cache_control: ephemeral` 断点。
- **分级写操作安全确认**：默认 `smart` 模式（高置信度单笔常规记账直接落库并渲染带「一键撤销」的流水卡片；批量记账、对账补差、修改/作废旧账等先出预览卡片，点击「确认执行」才提交事务），可切换 `confirm_all` 或 `auto_all`。
- **双形态交互**：独立 `/agent` 页面（桌面侧边栏 + 移动端顶栏 `✦ 助手` 与「我的」入口）+ 桌面端伴随侧边抽屉，写操作完成后自动刷新当前页面的余额与流水。

---

## 快速开始

### 方式一：Docker 一键部署（推荐）

只需安装 **Docker** 与 **Docker Compose**，clone 后即可直接构建并启动完整前后端服务：

```bash
git clone https://github.com/Voidkongbai/finance-manager.git
cd finance-manager
docker compose up -d --build
```

首次启动后，交互式创建登录账号（密码 12–128 位，隐藏输入）：

```bash
docker compose exec -it api finance-admin user-create admin
```

随后打开 **http://127.0.0.1:8000/** 即可登录使用。

#### 线上 VPS 部署（内置独立 Cloudflare Tunnel，免开公网端口）

推荐使用独立的 Cloudflare Tunnel 与宿主机其他服务完全解耦，无需在云防火墙额外放行 `8000` 端口：

1. 在 [Cloudflare Zero Trust](https://one.dash.cloudflare.com/) → **Networks** → **Tunnels** 新建一个 Tunnel（`Cloudflared`），复制 **Tunnel Token**，并在 **Public Hostname** 添加路由：
   - **Public Hostname**：`finance.你的域名`（与下方 `APP_ORIGIN` 严格一致）
   - **Service URL**：`http://api:8000`
2. 在 VPS 上拉取代码并配置 `.env`：
   ```bash
   git clone https://github.com/Voidkongbai/finance-manager.git
   cd finance-manager
   cp .env.example .env && chmod 600 .env
   ```
   编辑 `.env`（轻量 2C1G 服务器建议直接使用 GHCR 预构建镜像，免本地编译前端）：
   ```env
   APP_MODE=production
   APP_ORIGIN=https://finance.你的域名
   COMPOSE_PROFILES=tunnel
   CF_TUNNEL_TOKEN=你的_Tunnel_Token
   IMAGE_NAME=ghcr.io/voidkongbai/finance-manager:latest
   ```
3. 拉取镜像并启动（`api` 与独立 `cloudflared` 容器自动联动，等待 `api` 健康后建立隧道）：
   ```bash
   docker compose pull
   docker compose up -d
   docker compose exec -it api finance-admin user-create admin
   ```
4. 若你改用宿主机 **Nginx / Caddy** 终止 HTTPS（不启用 `tunnel` profile），只需保持 `COMPOSE_PROFILES` 注释，把 HTTPS 反代至 `http://127.0.0.1:8000` 并透传 `Host` 头（如 Nginx 设置 `proxy_set_header Host $host;`）。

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

> 数据持久化：容器采用只读根文件系统 + 非 root 用户（`10001:10001`）运行，数据分别保存在三个独立卷中：`finance_data`（SQLite 主库 `/app/data`）、`finance_backups`（备份 `/app/backups`）、`finance_runtime`（AI API Key 独立 `0600` 加密主密钥 `/app/runtime/.agent_master.key`）。

---

### 方式二：本机源码开发运行

环境要求：**Python 3.13**、**Node.js 22.12+**、**npm**。

```bash
git clone https://github.com/Voidkongbai/finance-manager.git
cd finance-manager
./scripts/setup.sh
./scripts/manage.sh init
./scripts/manage.sh user-create void
./scripts/dev.sh
```

- `user-create` 会在终端隐藏输入 12–128 位密码，不将密码写入命令、聊天或配置文件。
- 启动后访问 **http://127.0.0.1:8000/** 登录使用。
- 需要前端热更新开发时运行 `./scripts/dev.sh --hot`，访问 **http://127.0.0.1:5173/static/**（Vite 将 `/api` 同源代理至后端 `8000`）。

### 独立演示库体验

可使用仓库配套的演示库 `.demo/demo.sqlite3`（账号 `demo`，随机密码仅保存在本机 `0600` 权限的 `.demo/credentials.json`），不会影响正式库 `data/finance.sqlite3`：

```bash
./scripts/dev.sh --demo
```

停机后清空或重建演示库（详参 [docs/DEMO.md](docs/DEMO.md)）：

```bash
./scripts/manage.sh demo clear --confirm-stopped
./scripts/manage.sh demo rebuild --confirm-stopped
```

---

## 安全架构与定位说明

项目定位于**纯本地私有财务系统**：数据与 LLM API Key 全部留在本地机器上，通过第一层账号密码登录 + CSRF/Origin/Host 校验防止经由 Cloudflare Tunnel 暴露公网时被他人滥用。

- **认证与会话**：密码使用 `argon2-cffi`（Argon2id，64 MiB、3 passes）；无公开注册入口，账号仅由离线终端创建；登录签发 72 小时 `HttpOnly + SameSite=Strict` 会话 Cookie（HTTPS 自动启用 `Secure` 与 `__Host-` 前缀），数据库仅存 SHA-256 摘要；所有写操作校验会话绑定 `X-CSRF-Token`、精确 `Origin` 与 `Host`；登录具备数据库持久限流。
- **前端内容安全**：全站执行严格 CSP（`script-src 'self'; style-src 'self'; connect-src 'self'`），前端使用自研 AST 块级 Markdown 渲染组件，**零 `v-html`、零内联样式**。
- **LLM 凭据本地零暴露**：
  1. API Key、Base URL 与代理设置完全收口到本地 `.env` 文件（`.gitignore` / `.dockerignore` 严格排除），前端页面移除所有 URL 与 Key 编辑入口，数据库零密钥存储；
  2. 接口响应仅返回脱敏尾号（如 `sk-••••uRew`），`localStorage` 零密钥；
  3. 服务端保留 SSRF 防护与重定向拦截（默认强制 `https://`、拦截私网/回环/云元数据 IP、`follow_redirects=False`、异常信息自动脱敏）。
- **只读 API v1**：支持离线按账本签发与吊销 256 位只读令牌，详参 [docs/READ_API_V1.md](docs/READ_API_V1.md)。

---

## 环境变量配置（`.env`）

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `LLM_BASE_URL` | *(空)* | AI 助手上游接口地址（如 `https://api.deepseek.com/v1`） |
| `LLM_API_KEY` | *(空)* | AI 助手 API Key（仅本地 `.env` 读取，绝不入库或回显明文） |
| `LLM_MODEL` | *(空)* | 默认模型名称（如 `deepseek-chat`），网页端可在同供应商下切换 |
| `LLM_API_FORMAT` | `auto` | 接口协议：`auto`（自动识别）/ `openai` / `anthropic` |
| `LLM_USE_PROXY` | `0` | 设为 `1` 时经 `AGENT_PROXY_URL` 访问海外模型供应商 |
| `AGENT_PROXY_URL` | `http://127.0.0.1:7897` | 开启 `LLM_USE_PROXY=1` 时使用的代理地址（亦可读取 `HTTPS_PROXY`） |
| `ALLOW_LOCAL_LLM` | `0` | 设为 `1` 时允许 Agent 连接本机回环地址（如本地 Ollama） |
| `APP_MODE` | `development` | `development` 或 `production`（生产/Tunnel 要求 `APP_ORIGIN` 为 HTTPS） |
| `APP_ORIGIN` | `http://127.0.0.1:8000` | 唯一可信站点来源，用于精确校验 `Host` 与 `Origin` |
| `DATABASE_PATH` | `data/finance.sqlite3` | SQLite 数据库路径；升级前自动生成 `pre-migrate-*.sqlite3` 备份 |

---

## 项目目录

| 目录 | 说明 |
| --- | --- |
| `backend/` | FastAPI 后端、精确锁文件（`requirements.lock` / `requirements-test.lock`）、财务业务内核、Agent 运行时与内置 `agent_skills/*.md`、后端测试 |
| `frontend/` | Vue 3 + TypeScript + Vite 前端工程，按 `views / components / composables / api / types / utils` 拆分；构建产物输出至 `backend/src/finance_manager/static/` |
| `scripts/` | 本地安装（`setup.sh`）、开发启动（`dev.sh`）、离线运维（`manage.sh`）、测试与打包脚本 |
| `docs/` | [界面与业务口径](docs/UI.md)、[API 协议](docs/API.md)、[安全说明](docs/SECURITY.md)、[运维与备份恢复](docs/OPERATIONS.md)、[Excel 格式](docs/EXCEL.md)、[只读 API](docs/READ_API_V1.md) |
| `Dockerfile`、`docker-compose.yml`、`.env.example` | 根目录一键 Docker 构建与 Compose 部署配置（多阶段构建前端+后端、只读根文件系统、三卷分离） |
| `.github/workflows/docker.yml` | GitHub Actions 自动构建、容器健康检查与多架构镜像（`amd64/arm64`）推送至 GHCR |
| `deploy/` | 强制 HTTPS 生产模式容器模板 |
| `data/`、`backups/`、`runtime/`、`.demo/` | 本机数据库、备份、运行密钥与演示资料，全部由 `.gitignore` 排除，不进入 Git |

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

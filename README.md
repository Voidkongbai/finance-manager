# 财务管理系统 · 本地 Web UI

为 Void 构建的本地财务管理系统：FastAPI + SQLite + 原生中文 Web UI。支持多账本、多资金账户、五种流水、分类/月份/日期范围统计、Excel 预览后整批导入与导出。页面由 FastAPI 同源托管，无 CDN、Node 构建或前端安装步骤。未连接金融账户。

## 快速启动

**当前只做本地开发，等待 Void 明确要求后再部署 Docker。** 开发要求 Python **3.13**；所有金额使用整数分，HTTP 与 Excel 均用十进制字符串，不使用浮点计算。下面的账目、名称和金额都是合成示例。

```bash
cd /Users/void/Documents/Project/finance-manager
python3.13 -m venv .venv
.venv/bin/python -m pip install -r requirements-test.lock
.venv/bin/python -m uvicorn finance_manager.api:app --host 127.0.0.1 --port 8000 --workers 1
```

本机若已有 uv，可用 `uv venv --python python3.13 .venv`、`uv pip install --python .venv/bin/python -r requirements-test.lock`。终端访问境外依赖源时按系统代理前置以下环境；zsh 必须给带星号的参数加引号，变量只在本条命令生效：

```bash
env https_proxy=http://127.0.0.1:7897 http_proxy=http://127.0.0.1:7897 'no_proxy=localhost,127.0.0.1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,*.local' .venv/bin/python -m pip install -r requirements-test.lock
```

打开 **`http://127.0.0.1:8000/`** 使用中文界面；`/docs` 保留交互 API 文档。默认开发模式、数据库 `data/finance.sqlite3`，**开发模式空 Token 只适用于本机回环监听**。本项目没有替 Void 启动常驻服务。

| 环境变量 | 默认值 | 含义 |
| --- | --- | --- |
| `DATABASE_PATH` | `data/finance.sqlite3` | SQLite 路径，可用绝对路径 |
| `APP_MODE` | `development` | `production` 必须设置 Token；容器已固定为 production |
| `API_TOKEN` | 空 | 至少 32 个 ASCII 字符，不能有首尾空白；业务接口用 Bearer 认证 |

`/health`、接口文档和 OpenAPI 描述公开，但不返回财务记录或令牌。业务接口均受配置的 Token 保护。不要将 Token 放入 URL 或版本库。

## 未来 Docker 交付配置（当前不运行）

以下命令留作未来部署参考，只有 Void 明确要求后再执行。本次 Web UI 开发未构建或运行 Docker；历史仅后端版本的容器验证见 `docs/VALIDATION.md`，不能视为当前 UI 版本的镜像验证。

```bash
cp .env.example .env
# 用安全编辑器填入本地随机生成的 API_TOKEN，例如 secrets.token_urlsafe(32) 的结果。
chmod 600 .env
docker compose config --quiet
docker compose build
docker compose up -d
docker compose ps
curl --fail http://127.0.0.1:8000/health
```

`.env.example` 不含秘密，空 Token 会导致 Compose 校验失败；短 Token 会导致应用启动失败。生产依赖锁定在 `requirements.lock`，测试依赖锁定在 `requirements-test.lock`。镜像仅复制业务代码和生产锁文件，排除了数据库、备份、测试、样例与 `.env`。基础镜像为 `python:3.13-slim`，尚未锁镜像摘要；正式发布可在完成服务器构建验证后锁定摘要。

容器以 UID/GID **10001** 非 root 运行，单 worker；根文件系统只读，`/tmp` 为受限临时盘。SQLite 持久化在 `finance_data` 命名卷，备份在独立 `finance_backups` 卷。容器内部监听 `0.0.0.0:8000`，宿主端口只发布至 `127.0.0.1:8000`，健康检查访问 `/health`。不要使用 `docker compose down -v`，它会删除数据卷。

未来服务器部署：复制项目、设置 `.env`、构建启动；将 Caddy/Nginx 等 HTTPS 反向代理配置到宿主 `127.0.0.1:8000`，只公开 443，保持 API Token；设置请求体上限约 6 MiB、合理请求速率与超时。当前不提供多用户登录、分账本授权、TLS 证书或公网自动部署。一个 Token 可以访问所有账本，**账本隔离是业务引用隔离，不是用户权限隔离**。不要将不同权限的用户共用此实例。

## 功能与规则

- 每个账本一个币种；支持 CNY/USD/EUR/GBP/HKD/SGD/AUD/CAD/CHF/NZD，两位小数，不做汇率换算。
- 账户类型 `cash/bank/credit/other`。资产为正，信用卡欠款为负；允许透支与信用卡正余额，暂不做授信额度控制。
- 开户余额只进入余额基线，不计收入。余额 = 开户余额 + 有效转入 − 有效转出；不保存可变余额字段。开户余额是整段账目历史的基线，没有开户日；`as_of` 只限制流水日期。
- `income` 收入、`expense` 支出、`transfer` 转账、`repayment` 信用卡还款、`refund` 退款。转账和还款作为单条双向流水原子入库，排除收支统计；还款目标必须是信用卡。手续费另录一条有分类的支出。
- 退款必须关联同账本原始支出，不能早于原支出日期；有效退款总额不能超过原支出。可以退回同账本另一账户，分类自动沿用原支出。按**退款发生日**冲减消费，不改写原消费月份。
- `income` 收入；`gross_expense` 原支出；`refunds` 退款；`net_expense = gross_expense - refunds`；`net_income = income - gross_expense + refunds`。某月份只有历史消费退款时，净支出可为负。转账还款不在这组统计里。
- 金额输入是字符串，例如 `"12.30"`；流水金额必须正且不超过 `999999999999.99`。拒绝零、负、超过两位小数、数值类型、NaN/Infinity、科学计数法。开户余额可为零或负。汇总使用 Python 整数，输出始终两位小数字符串。
- 记账日期严格为 `YYYY-MM-DD`，起止日均包含，不含时分秒；不进行时区转换。审计时间是 UTC ISO 8601。
- 账户、分类和流水有账本内唯一 `external_key`（1–80 位，字母/数字开头，后续允许 `_.:-`）。相同键且规范化内容相同则跳过，内容不同返回 409；流水 UUID 稳定。HTTP 金额 `10` 与 `10.00` 等价。
- 不提供静默修改/删除流水：先作废，后用新外部键重录；保留创建、作废、Excel 导入审计。原支出还有有效退款时禁止作废，须先作废退款。同原因重复作废安全，不可改原作废原因。原键重试不会复活已作废流水。
- 本阶段账户及分类创建后不提供修改/删除接口；开账余额有误应在新账本重新导入或走后续受审计的调整功能。

## 页面使用

1. 新建账本，选择币种，再添加资金账户和收入/支出分类。空账本不会自动生成样例。
2. 在“流水记账”选择类型、日期、金额及中文账户/分类；支出行可直接发起退款。流水作废需原因和勾选确认。
3. 在“财务概览”查看全部流水余额，并按日期范围查看收入、净支出、净收入及月份/分类统计。
4. 在“导入与导出”下载模板、示例或账本；选择 .xlsx 后先预览，再明确确认提交。
5. 若服务设置 API_TOKEN，展开“访问设置”输入密钥。密钥仅在内存使用，刷新或关闭页面即丢失，不写入 URL 或浏览器存储。

[详细界面说明与当前限制](docs/UI.md) · [桌面预览](docs/screenshots/ui-desktop.png) · [窄屏预览](docs/screenshots/ui-narrow.png)

## API 与资料

- [UI 使用及验收](docs/UI.md) / [本次 UI 验证](docs/UI_VALIDATION.md) / [主管独立复核](docs/UI_REVIEW.md)
- [API 使用示例](docs/API.md)
- [Excel 格式、导入规则与限制](docs/EXCEL.md)
- [备份、升级与恢复](docs/OPERATIONS.md)
- `docs/openapi.json`：本次生成的接口描述；运行时 `/openapi.json` 是当前代码的描述。
- `docs/schema.sql`：v1 初始化模式的可读副本，实际迁移入口在 `finance_manager/db.py`。
- `examples/template.xlsx`、`examples/example.xlsx`：空模板与可跑通的合成示例。
- `finance_manager/models.py`：输入及金额；`service.py`：业务；`db.py`：存储/事务；`excel.py`：交换；`api.py`：HTTP/页面托管；`static/`：HTML/CSS/JS；`admin.py`：备份恢复。

## 验证与当前边界

```bash
.venv/bin/python -m pytest --junitxml=ui-test-results.xml
```

本次原 66 项后端回归保留，并新增 3 项页面路由/资源与认证隔离/异目录运行检查，实际共 **69 项通过**。安装包内的根页面与 JS/CSS 已通过独立 wheel 的真实 HTTP 启停验证；浏览器已实际验证五种流水、退款作废、筛选分页、Excel 往返、网络重试、切换账本隔离和窄屏布局。结果与限制见 [本次 UI 验证](docs/UI_VALIDATION.md)，测试报告为 `ui-test-results.xml`。全部使用专属临时合成库，未污染默认 `data/finance.sqlite3`。

[历史后端验证](docs/VALIDATION.md)与 `docker-review-results.json` 保留了财务主管此前的后端和 Docker ARM64 验收证据；本次 UI 版本未运行 Docker，也未部署服务器。

适合单实例、小规模使用；SQLite 开启外键、WAL、10 秒 busy_timeout、索引，写事务采用 BEGIN IMMEDIATE；读统计使用一致性快照。不要多副本共享 SQLite，不放在网络文件系统。尚无多用户权限、外币换汇、账单厂商适配、定期任务、预算、附件管理或完整会计凭证。Excel 是业务数据交换，不是数据库审计历史的替代备份。批次最大 5 MiB / 10000 条业务记录，预览也短暂占写锁；全量统计及导出适合当前少量用户规模。

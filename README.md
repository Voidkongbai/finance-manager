# 账与本 · 本地财务管理系统 0.2

Vue 3 + TypeScript + Vite 前端，FastAPI + SQLite 后端。支持独立账号密码登录、私有多账本、多资金账户、精确金额、收支统计、Excel 先预览后整批导入及导出。

**当前只在本地开发；等待 Void 明确要求后再运行 Docker 或部署服务器。** 没有默认密码、公开注册或金融账户接入。旧 API_TOKEN 已停用，不能绕过账号与账本授权。

## 首次使用

环境：Python 3.13、Node 22.12+（本次使用 Node 26）、npm。项目根目录：

```bash
cd /Users/void/Documents/Project/finance-manager
./scripts/setup.sh
./scripts/manage.sh init
./scripts/manage.sh user-create void
./scripts/dev.sh
```

创建账号时在终端两次隐藏输入12–128字符密码，不把密码写进命令、聊天或配置。随后打开 **http://127.0.0.1:8000/** 登录。每个用户只能看到自己的账本；其他使用者分别执行 `user-create 用户名`。普通账号没有账号管理或他人账本权限。

`setup.sh` 安装精确锁定依赖并构建前端，境外依赖请求使用本机系统代理127.0.0.1:7897，环境仅作用于本条命令。若换机器，请按实际系统代理调整脚本。`dev.sh` 默认构建前端并由FastAPI同源托管，不依赖常驻Vite。已有数据仍保留原 `data/finance.sqlite3` 路径，程序升级前会安全备份。

需前端热更新时运行 `./scripts/dev.sh --hot`，访问 **http://127.0.0.1:5173/static/**。Vite代理 `/api` 至后端8000，保留Host，后端可信来源精确设为5173，不放宽生产保护。已实际验证代理下的Cookie登录、CSRF写入和跨源拒绝。

## 可以直接体验的独立演示

已实际生成 **`.demo/demo.sqlite3`**，账号名 **`demo`**。随机密码只在本机 **`.demo/credentials.json`**，目录权限0700、秘密文件0600，不在本文、版本库或交付包。请在本机安全查看此文件后登录，不要把内容发到聊天。

```bash
./scripts/dev.sh --demo
```

仍访问 http://127.0.0.1:8000/，这是演示库，默认正式库不变。两个合成 CNY 账本的全局账户净额为 **69,760.00**，家庭日常及学习项目的单账本口径分别为 **64,120.00** 和 **5,640.00**；含三个账户类型、开户余额、三个月份、收支/转账/还款/部分退款和作废示例。

停止演示服务后，可用一条命令清空或重建：

```bash
./scripts/manage.sh demo clear --confirm-stopped
./scripts/manage.sh demo rebuild --confirm-stopped
```

二者仅操作当前项目固定、有库内外匹配标记的 `.demo/demo.sqlite3`，先做一致性备份，再清空或重建。演示账号保留，但密码随机轮换至本机私密文件、旧会话撤销。无路径参数，拒绝未标记库/符号链接；首次 `demo init` 拒绝覆盖现有内容。本次只在另一个临时副本验证了清空/重建，给Void的演示库保持完整。详情见 [演示说明](docs/DEMO.md)。

## 目录

| 目录 | 内容 |
| --- | --- |
| `frontend/` | Vue工程、精确npm锁；src下按views/components/api/composables/types拆分 |
| `backend/` | Python工程、精确依赖锁、src/finance_manager、财务及安全测试 |
| `docs/` | 使用/API/安全/迁移/验收；原需求在specs，历史文档和截图保留 |
| `scripts/` | 本地安装、启动、用户管理、验证、打包 |
| `deploy/` | 未来多阶段Docker及Compose配置，本次未执行 |
| `artifacts/` | reports合成验证证据、logs临时日志、releases发行包及历史归档 |
| `runtime/`、`data/`、`backups/`、`.demo/` | 本机运行、保全、备份和演示资料，全部排除Git/交付包 |

构建资源由Vite写入 `backend/src/finance_manager/static/`，属于可再生输出，不跟踪Git；wheel和源码发行包会包含它。前端源码没有塞入单个App.vue，页面和安全状态各自有明确模块。

## 使用和保护

账本选择/创建、资金账户、收支分类、五种流水、退款和作废、分页筛选、日期/月/分类统计、Excel模板/示例/预览提交均在中文界面操作。金额一律十进制**字符串**，内部整数分；开户余额不算收入，转账还款不算消费，退款按发生日冲减原分类。每账本单币种，暂不换汇。

- [界面与业务口径](docs/UI.md) / [Excel格式](docs/EXCEL.md)
- [安全、配置与官方依据](docs/SECURITY.md) / [API协议](docs/API.md)
- [迁移、离线用户管理与恢复](docs/OPERATIONS.md)
- [0.2 历史验收](docs/AUTH_VALIDATION.md) / [主管独立复核](docs/INDEPENDENT_REVIEW.md) / [目录与Git开发记录](docs/DEVELOPMENT.md)

每次成功登录签发 72 小时会话，刷新页面和普通请求不续期。会话 Cookie 使用 HttpOnly、SameSite=Strict，生产必须HTTPS/Secure；所有写入还需会话绑定CSRF和可信Origin。登录有数据库持久限流。退出、改密、重设及禁用撤销会话；改密需验证旧密码。API财务和认证响应no-store，不在URL/浏览器存储放认证秘密。没有邮件找回、第三方登录、2FA或账本分享。

旧v1数据库迁移至v2前用SQLite backup API保全。原无归属账本不可被首位访客接管，需离线 `unclaimed-ledgers`、`claim-ledger 账本ID 用户名` 明确分配。恢复备份不会复活旧会话。

## 实际验证与Git

```bash
./scripts/test.sh
```

2026-11-17 的 0.2 统一验收通过 **81项后端测试**（保留原69项并改为真实合成账号登录）、**9项前端测试**、TypeScript检查、Vue构建；真实浏览器已验证登录/刷新/改密/退出、A/B用户隔离、记账/退款/还款/转账/作废、Excel往返及网络重试；Vite代理和独立wheel也通过实际HTTP验证。报告见 `artifacts/reports/auth/`。本次没有执行Docker命令或远程部署，历史仅后端容器证据不代表当前版本。

本地Git已建立，包含进行中真实快照和分阶段提交，无远程、无推送。日常用 `git status`、`git diff`、`git log --oneline`；最终提交见仓库最新验收提交。Git保存代码，不保存财务数据库、密码、会话或备份。

默认 `data/finance.sqlite3` 在检查时已是v2，另有v1迁移备份，两者账本/账户/交易均为0；已额外做一致性保全，未删除或掩盖。当前证据不足以确定触发迁移的调用来源，不能声称默认库从未变更。详见验收记录；此后所有测试均用专属临时库。

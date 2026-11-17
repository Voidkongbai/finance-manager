# 备份、升级与恢复

## 本地备份

```bash
.venv/bin/python -m finance_manager.admin --database data/finance.sqlite3 init
.venv/bin/python -m finance_manager.admin --database data/finance.sqlite3 backup backups/before-upgrade.sqlite3
```

备份使用 SQLite backup API，包含 WAL 中已提交的事务，随后做 integrity_check；目标文件已存在时拒绝覆盖。备份文件仅拥有者读写。不要对运行中的数据库仅复制 `.sqlite3` 主文件，这可能遗漏 WAL 内容。

## Docker 备份与升级

```bash
# 日期/版本自行替换为唯一备份名，禁止覆盖旧备份。
docker compose exec api python -m finance_manager.admin backup /app/backups/before-upgrade.sqlite3
docker compose cp api:/app/backups/before-upgrade.sqlite3 ./backups/before-upgrade.sqlite3
# 记录旧镜像 ID，并保留可回滚标签；不要把其输出或 .env 发到公开渠道。
docker compose images
# 更换代码/锁文件，之后重建与滚动替换当前单实例。
docker compose build
docker compose up -d
curl --fail http://127.0.0.1:8000/health
```

备份卷不是离机备份；应按自己的制度把已验证文件加密复制到独立存储，本项目没有创建定时任务。第一次使用命名卷会继承镜像内目录的 UID/GID 10001；复用已有目录时管理员需确认权限。SQLite 应使用本地可靠磁盘，不使用网络共享目录或多副本。

## 离线恢复

**必须先停止所有使用目标数据库的进程**。恢复会在替换前对当前数据库创建 `pre-restore-*.sqlite3` 安全备份，并验证源文件的完整性、外键和模式版本；保留可返回当前状态的路径。`--confirm-stopped` 是管理员对停机状态的确认，程序无法替代停机协调。

本地：停止 uvicorn 后运行：

```bash
.venv/bin/python -m finance_manager.admin --database data/finance.sqlite3 restore backups/before-upgrade.sqlite3 --confirm-stopped
```

Docker：

```bash
docker compose stop api
# 确保 /app/backups 中已有所需备份；此临时容器不启动 API。
docker compose run --rm --no-deps api python -m finance_manager.admin restore /app/backups/before-upgrade.sqlite3 --confirm-stopped
docker compose up -d
curl --fail http://127.0.0.1:8000/health
```

恢复失败时不要删卷。离线恢复先验证备份，再保留目标安全备份，用同目录临时文件验证并原子替换数据库；仅在确认停机后删除旧 WAL/SHM。若需要版本回滚，先使用匹配备份模式版本的旧镜像标签/代码，再离线恢复该版本备份；恢复命令拒绝不同版本。不要用旧程序直接打开新模式数据库。

## 模式版本与迁移边界

`PRAGMA user_version=1`；初始化创建 v1 表及索引，DDL 与版本号在同一事务。对已有非空 v0 数据库初始化前，先生成同目录 `pre-migrate-*.sqlite3` 在线一致性备份；失败时 DDL 回滚。遇到比程序新的版本则拒绝启动。

当前只有 v1 的初始化迁移，没有尚不存在的未来迁移逻辑。以后每次迁移需添加明确的 N→N+1 步骤，变更前先在线备份，保留对应旧镜像并增加迁移测试。本阶段不支持把未知第三方 SQLite 模式自动转换成财务账本；请使用 Excel 交换。

## 配置与安全

正式容器必须设置至少 32 位的随机 API_TOKEN，更新 Token 需重启；`.env` 不进入镜像。生产故障日志不应包含 Token 或账单正文。每个请求独立连接，写事务等待最多 10 秒，暂不可用返回 503，可使用同键安全重试。应用用户对卷有写权限但无 root 权限；宿主机、卷及备份管理员仍有权读取全部账目，数据库未做磁盘加密。

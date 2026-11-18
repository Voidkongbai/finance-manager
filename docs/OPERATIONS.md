# 用户、迁移、备份与恢复（0.2）

所有命令在项目根执行，先完成 `scripts/setup.sh`。程序只使用DATABASE_PATH指定的库，默认沿用原data/finance.sqlite3；演示需显式`dev.sh --demo`。

## 首次账号与离线管理

```bash
./scripts/manage.sh init
./scripts/manage.sh user-create void
./scripts/manage.sh user-list
./scripts/manage.sh user-reset void
./scripts/manage.sh user-disable void
./scripts/manage.sh user-enable void
```

创建/重设密码只接受交互终端getpass隐藏输入，两次确认；没有密码参数、管道密码或默认密码。不替Void创建真实账号，本次只有独立库中的合成测试用户与授权演示用户。所有网页用户权限相同，各自只拥有自己的账本；离线工具不是公开管理API。

## 数据库迁移

数据库有user_version及schema_migrations轨迹。启动/`init`发现旧v1时，在相同目录先用SQLite backup API生成`pre-migrate-*.sqlite3`，再在单一事务内添加用户、会话、限流、归属、审计操作者等结构；失败DDL回滚，拒绝高于当前版本的模式。金融记录、UUID、外部键、金额、状态和旧审计不重算，旧操作者保持NULL。

v2 升级至 v3 时，同样先做完整备份，再添加分类图标和周期账单表。已有分类默认使用通用图标。

v3 升级至 v4 时，启动或运行 `init` 会先用 SQLite backup API 在数据库同目录生成 `pre-migrate-*.sqlite3`。旧计划默认每月一次，沿用首期扣款日。确认关系按原计划扣款日期迁移，保留流水 ID、有效与作废历史、审计和分类图标。整次模式升级在一个事务内完成。需恢复至 v3 时，停服务后用匹配 v3 的代码和迁移前备份恢复到独立副本，再检查数据。

v4 升级至 v5 时，沿用同目录预迁移备份和单一事务，新增只读令牌及其授权账本关系，迁移后默认无令牌。需回退时，停止服务，用匹配 v4 的代码和迁移前备份先恢复到独立副本并核验。令牌的签发与吊销见 [支出只读 API v1](READ_API_V1.md)。

旧账本无归属，迁移后不可被网页用户读取，也不会让首位访客接管。明确查看并分配：

```bash
./scripts/manage.sh unclaimed-ledgers
./scripts/manage.sh claim-ledger 旧账本ID 指定用户名
```

仅可分配尚无归属账本给已有启用用户，不隐式转移已有归属。新建网页账本自动归登录者。

## 一致性备份

```bash
./scripts/manage.sh backup backups/before-upgrade.sqlite3
```

SQLite backup API包含已提交WAL，随后integrity_check，拒绝覆盖已有目标，文件0600。不对运行库仅复制主文件。备份含财务、权限及密码哈希，须按敏感资料保管，离机备份由Void自行安排，本项目没有建立自动任务。

## 离线恢复

先停止所有使用目标库的服务，再执行：

```bash
./scripts/manage.sh restore backups/before-upgrade.sqlite3 --confirm-stopped
```

先验证完整性、外键和当前模式的表结构，保留当前库的pre-restore安全备份；临时库验证、提交并关闭连接、检查点后原子替换，不丢弃未合并的WAL。恢复主动删除全部会话、登录挑战和只读令牌及其授权，防止复活备份时尚有效、后来已撤销的凭据。用户、密码哈希、归属和财务以备份时状态为准，恢复后必须重新登录；若备份比重设密码早，管理员应按安全需要再次重设密码。

当前恢复命令拒绝不匹配模式版本。v1迁移前备份如需回滚，应离线使用匹配v1的旧代码及SQLite backup API恢复到副本，避免让旧程序直接打开新库；不要把未认证的旧版本暴露到服务器。代码回退不等于数据库回退。

## 默认库保全事实

本次检查发现 `data/finance.sqlite3` 已为v2，mtime为2026-11-17 22:14中国时间；同目录已有22:13:58的v1迁移前备份。两者账本、账户、交易均为0，v2用户也为0。已额外保全至`runtime/safety/`并记录只读观测元数据，没有删除原文件或覆盖用户资料。现有日志和剩余进程不足以确认该次迁移的调用来源，不能声称默认库从未变更。后续验证均指向项目内专属临时库，Git和交付包均排除此保全目录。

## 未来容器

配置移至deploy/，包含Vue构建及单服务同源静态资源、非root、SQLite/备份独立卷、健康检查。只在Void明确说部署后使用，本次没有执行Docker。生产APP_ORIGIN必须HTTPS；首次用户仍通过容器离线管理命令交互建立，不在镜像或环境变量中设置默认账号密码。详细部署需在目标平台重新实际验证。

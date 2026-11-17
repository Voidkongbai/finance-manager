# 历史后端交付验证记录

> 0.1历史证据，当前账号+Vue版本见[统一验收](AUTH_VALIDATION.md)。原根目录结果文件现移至`artifacts/reports/history/`，历史命令保留当时路径，不作为当前执行步骤。


> 本文保留初版后端及财务主管独立验收证据。当前 Web UI 的本地验证见 [UI_VALIDATION.md](UI_VALIDATION.md)；以下 Docker 结果属于加入 UI 之前的后端版本，本次 UI 未重新构建或运行 Docker。

验证日期：2026-11-17（中国时间）。执行环境：macOS arm64，Python 3.13.16。所有记录均为合成样例，未连接金融账户，未导入真实账单，未部署外网，未留下常驻服务或定期任务。

## 自动化测试：通过

实际命令：

```bash
.venv/bin/python -m pytest --junitxml=test-results.xml
```

最终结果：**66 passed, 1 warning in 1.47s**；退出码 0。原始 JUnit 结果见项目根 `test-results.xml`。测试临时文件通过 pytest 的 `--basetemp=.test-tmp` 限定在项目目录。

覆盖：

- 整数分精度与大金额；拒绝浮点、零/负流水、三位小数、非有限值、科学计数法、过大金额、非法日期和空引用。
- 开户余额与收入分离；信用卡负余额；转账/还款余额守恒、目标账户校验及排除收支统计。
- 账本间账户/分类/交易引用隔离，数据库复合外键隔离。
- 单笔/累计退款限额、全额退款、并发退款串行校验、退款分类/日期、退款撤销恢复额度。
- 原支出有有效退款时拒绝作废，按顺序作废后余额及统计复原；重复作废和交易幂等重试不复活历史。
- 含首尾日期的范围统计、退款发生月归类、分类、净收支、截至日余额、分页与过滤。
- Excel 空模板/合成示例，预览回滚、实际提交、重复跳过、新账本业务往返、作废历史与退款乱序引用。
- Excel 同键异内容回滚此前创建的数据，错误包含工作表和物理行号；公式/危险文本、数字金额、错币种、缺引用、错误状态及损坏文件等拒绝。
- XLSX 文件/展开体积/行数/总请求体限制，导出文件不超过往返限制；导出字符串防公式执行。
- 文件哈希与行号来源审计，非法 XML/控制字符拒绝。
- 生产认证、空/短 Token 启动失败、不回显验证输入。
- SQLite WAL/外键/busy_timeout/版本、备份恢复、恢复前安全备份、初始化前备份、拒绝未来模式、坏备份拒绝、CLI 实际调用。

唯一警告：Starlette 1.10 的测试客户端提示未来以 httpx2 替代 httpx。当前锁定依赖下 66 项测试成功；本项目测试暂仍用 httpx，生产运行不依赖 httpx。

## 安装包及真实 HTTP：通过

实际构建 `uv build --out-dir dist`，生成：

- `dist/finance_manager-0.1.0-py3-none-any.whl`
- `dist/finance_manager-0.1.0.tar.gz`

创建独立 `.verify-venv`，以 `requirements.lock` + wheel 离线安装，仅含生产依赖；`uv pip check --python .verify-venv/bin/python` 返回全部 18 个已安装包兼容。

实际执行：

```bash
.venv/bin/python scripts/smoke_http.py
```

该脚本在项目内临时目录，以 `python -I` 从独立环境加载已安装 wheel，生产模式、临时随机令牌，真实监听 `127.0.0.1` 的系统分配端口，使用标准库 HTTP 客户端验证：

| 检查 | 实际结果 |
| --- | --- |
| GET /health | 200 |
| 无 Token GET /api/ledgers | 401 |
| 带 Token POST /api/ledgers | 201，返回 CNY 合成账本 |
| 结束清理 | 临时进程停止，退出码 -15，临时数据库已清理 |

原始摘要在 `smoke-validation.json`；脚本结束必终止临时进程。这里的 -15 是脚本发送 SIGTERM 的结果，不代表容器运行测试。

## 财务主管独立复核：通过

实际复跑 `.venv/bin/python -m pytest --junitxml=review-test-results.xml`：**66 passed, 1 warning in 1.48s**，退出码 0。另独立执行 `.venv/bin/python scripts/smoke_http.py`，健康请求 200、无认证 401、认证创建账本 201，临时服务正常结束且未残留。

人工复核业务层、输入校验、SQLite 模式和事务、Excel 交换、认证、备份恢复及容器配置；转账/还款排除收支，退款按发生日冲减原分类，账户净额与收支统计口径一致。

## 历史仅后端版本 Docker：构建及容器验收通过

主管复核时 Docker 服务已可用，实际构建成功（退出码 0）：

```bash
env https_proxy=http://127.0.0.1:7897 http_proxy=http://127.0.0.1:7897 'no_proxy=localhost,127.0.0.1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,*.local' docker build --tag finance-manager:review .
```

镜像：`sha256:1c0143ac27a1675e4818a9e9debe31a9ca17fce89ff47d3ea727a6d9ab3720b7`，平台 **linux/arm64**，已另标记 `finance-manager:0.1.0`。构建解析的基础镜像索引为 `python:3.13-slim@sha256:e48f59cdba69a3cbd9ed2cf0f348d90d45a8d350d98134cf1070bc106ee9ed90`；Dockerfile 的基础镜像标签仍可变。

实际逐阶段执行以下命令，均退出码 0；脚本不轮询服务就绪，尚未就绪时可在确认服务状态后重试当前验证阶段。仅使用独立的 `finance-manager-review` Compose 项目、临时端口和专属合成测试卷，测试凭据不可用于正式部署：

```bash
.venv/bin/python scripts/verify_docker.py start
.venv/bin/python scripts/verify_docker.py exercise
.venv/bin/python scripts/verify_docker.py restart
.venv/bin/python scripts/verify_docker.py verify-restart
.venv/bin/python scripts/verify_docker.py restore
.venv/bin/python scripts/verify_docker.py verify-restore
.venv/bin/python scripts/verify_docker.py cleanup
```

| 验收项 | 实际结果 |
| --- | --- |
| Compose 配置与生产模式启动 | 通过，HTTP 健康请求 200 |
| 无 Token 拒绝 / 有 Token 业务操作 | 通过，401 / 成功 |
| 运行身份与根文件系统 | UID/GID 10001，根目录只读 |
| Excel 预览不落库、提交、重复跳过 | 通过 |
| Excel 导出再导入新账本 | 通过，两个账本净余额均 1260.00 |
| 收支口径 | 净支出 40.00，还款不计支出 |
| 强制重建容器后的命名卷持久化 | 通过，原 3 本账及 1260.00 余额保留 |
| 容器在线一致性备份与离线恢复 | 通过，恢复后回到备份时的 2 本账，余额一致 |
| 清理 | 本次临时容器、网络及数据/备份卷已删除，镜像保留 |

摘要见根目录 `docker-review-results.json`。未实际部署远程服务器，未验证 Linux AMD64 平台；服务器部署时应按目标架构重新构建，并配置 HTTPS 反向代理。

## 初版验收时的限制

- 单管理员、一个 Token 可访问所有账本；没有用户间权限隔离。
- 当时未提供 Web UI（现已另行实现，见本次 UI 验证）；仍不提供银行/支付厂商账单格式适配、换汇、资产市价、多副本、定时自动化或外网部署。
- 开户余额没有开户日，是全时间范围的余额基线；不允许经普通 API 静默修改。
- Excel 要求金额/日期等所有单元格为文本；最多 5 MiB/10000 条，危险前缀文本受限。Excel 往返保留业务内容和作废原因，内部 UUID、创建/作废时刻及原审计历史不复用；完整恢复依赖 SQLite 备份。
- 只有模式 v1 的初始化与版本检查，无尚未定义的未来升级迁移。
- SQLite 与备份未加密；依赖宿主权限与管理员安全保管。基础镜像尚未锁摘要；服务器上线前仍需在目标环境完成构建、验证及 HTTPS 反向代理配置。

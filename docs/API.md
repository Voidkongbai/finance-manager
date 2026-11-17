# API 使用示例

交互文档：`/docs`。全部业务路由以 `/api` 开头，若设置 API_TOKEN 则发送 `Authorization: Bearer <token>`。以下示例在无 Token 的本地开发模式使用，示例数据均为合成数据。

## 创建及记账

```bash
curl -sS -X POST http://127.0.0.1:8000/api/ledgers \
  -H 'Content-Type: application/json' -d '{"name":"家庭账本","currency":"CNY"}'
```

将返回的账本 `id` 替换下方 `LEDGER`，账户 `id` 替换 `BANK`、分类 `id` 替换 `FOOD`。`external_key` 是稳定的导入/幂等键；引用字段使用 API 返回的内部 UUID。

```bash
curl -sS -X POST http://127.0.0.1:8000/api/ledgers/LEDGER/accounts \
  -H 'Content-Type: application/json' \
  -d '{"external_key":"bank","name":"银行卡","type":"bank","opening_balance":"1000.00"}'
curl -sS -X POST http://127.0.0.1:8000/api/ledgers/LEDGER/categories \
  -H 'Content-Type: application/json' \
  -d '{"external_key":"food","name":"餐饮","kind":"expense"}'
curl -sS -X POST http://127.0.0.1:8000/api/ledgers/LEDGER/transactions \
  -H 'Content-Type: application/json' \
  -d '{"external_key":"lunch-20260110","kind":"expense","date":"2026-01-10","amount":"20.30","source_account_id":"BANK","category_id":"FOOD","memo":"示例午餐"}'
```

账户、分类、流水创建返回 `{"created":true,"item":{...}}`；相同内容重试 `created:false`。账本创建直接返回账本对象（201），账本创建本身未提供幂等键。

| kind | 必填引用字段 | 不允许字段 |
| --- | --- | --- |
| income | destination_account_id、收入 category_id | source_account_id、refund_of_id |
| expense | source_account_id、支出 category_id | destination_account_id、refund_of_id |
| transfer | source_account_id、destination_account_id，且不同 | category_id、refund_of_id |
| repayment | source_account_id、信用卡 destination_account_id，且不同 | category_id、refund_of_id |
| refund | destination_account_id、原始支出 refund_of_id | source_account_id；category_id 可省略，填写则须与原支出相同 |

未使用的引用字段请省略或传 `null`。账户、分类、原支出必须属于 URL 中的账本。退款的金额为正数，服务自动决定其收支方向。

作废后重录：

```bash
curl -sS -X POST http://127.0.0.1:8000/api/ledgers/LEDGER/transactions/TX_ID/void \
  -H 'Content-Type: application/json' -d '{"reason":"金额录错，将用新外部键重录"}'
```

## 查询及统计

| 方法/路由（以下省略 `/api/ledgers/{ledger_id}`） | 用途 |
| --- | --- |
| GET /accounts、/categories | 账户/分类清单 |
| GET /transactions | 默认有效流水；支持 start_date、end_date、kind、account_id、category_id、status=active/void/all、limit=1..200、offset≥0 |
| GET /transactions/{id} | 单条完整流水 |
| GET /balances?as_of=2026-01-31 | 截至指定日的账户余额及净余额；不传 as_of 则含所有有效流水（包括未来日期） |
| GET /statistics?start_date=2026-01-01&end_date=2026-01-31 | 收支总计、月份和分类汇总；未传范围则全部 |
| GET /audit?limit=50&offset=0 | 不可通过 API 修改的审计记录，含 UTC 时间 |
| GET /excel/template?example=true | 合成示例；省略 example 则下载空模板 |
| GET /excel/export | 含账户、分类、全部有效/作废流水的 XLSX |
| POST /excel/import?dry_run=true | multipart 文件预览；显式 false 才提交 |

## Excel 操作

```bash
curl --fail -o template.xlsx http://127.0.0.1:8000/api/ledgers/LEDGER/excel/template
curl --fail -F 'file=@examples/example.xlsx' 'http://127.0.0.1:8000/api/ledgers/LEDGER/excel/import?dry_run=true'
curl --fail -F 'file=@examples/example.xlsx' 'http://127.0.0.1:8000/api/ledgers/LEDGER/excel/import?dry_run=false'
curl --fail -o export.xlsx http://127.0.0.1:8000/api/ledgers/LEDGER/excel/export
```

启用认证时，在上述每条命令增加从本地安全环境读取的认证头，不要在共享终端记录中直接写入实际 Token。

## 错误

- 401：需要有效 Bearer Token。
- 404：账本不存在。
- 409：同键异内容、累计退款超额、原支出尚有有效退款或作废状态冲突。
- 413：请求体、文件大小、展开体积或行数超限。
- 422：字段、引用、金额、日期、币种、公式等不合法。流水引用不属于账本也返回 422。
- 503：数据库不可用/写锁等待超时，可稍后用同一幂等键重试。

Excel 错误示例：`{"detail":"Excel 导入失败，未写入任何数据","issues":[{"sheet":"流水","row":4,"message":"amount: ..."}]}`。行号是 Excel 物理行号，表头为第 1 行。单元格结构错误最多返回 100 条；业务依赖错误返回首个失败行，全批回滚，包括审计。验证错误不回显完整输入。生产环境还应由反向代理处理限流及访问日志。

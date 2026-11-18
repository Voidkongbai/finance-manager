# 支出只读 API v1

程序通过 `Authorization: Bearer <令牌>` 调用三个 GET 端点，使用部署配置中的站点地址。回环开发环境可用 HTTP，其余环境使用 HTTPS。每个请求都重新验证令牌和账本授权。响应为 JSON，财务响应带有 `Cache-Control: no-store`。运行时契约位于 `/openapi.json`，仓库中的 [openapi.json](openapi.json) 与其同步。

| 路径 | 返回 |
| --- | --- |
| `GET /api/v1/ledgers` | `ledgers` 数组，每本含 `id`、`name`、`currency`，按 ID 升序。 |
| `GET /api/v1/spending/summary` | 实际纳入的 `ledgers`、规范化的 `filters`、按币种升序的 `groups`。 |
| `GET /api/v1/spending/entries` | 同样的 `ledgers` 和 `filters`，以及 `items`、`total`、`limit`、`offset`、`next_offset`。 |

## 日期、账本与分类筛选

汇总和明细使用相同的筛选。两端均包含当天。日期为账本记录的日历日，格式 `YYYY-MM-DD`，无时区换算。

| 查询参数 | 定义 |
| --- | --- |
| `start_date`、`end_date` | 必填。起始日须早于或等于结束日。 |
| `ledger_id` | 选填，重复传参可选多本，如 `ledger_id=A&ledger_id=B`。重复 ID 去重。省略时使用令牌授权且当前仍归属其用户的全部账本。 |
| `category_name` | 选填，1–100 字符。按原始分类名称精确匹配，区分大小写。请求使用 URL 编码。 |
| `limit`、`offset` | 仅明细接受。默认 50、0。每页 1–200 条，偏移量为 0 至 9223372036854775807。 |

`filters` 含 `start_date`、`end_date`、`category_name`，省略分类时其值为 `null`。账本授权与查询结果以每次请求读取的同一数据库快照为准。

## 金额与对账

- 令牌权限限于签发时指定的账本。全局资金账户及余额接口使用网页登录会话授权。
- 只计有效支出和有效退款，排除收入、转账、还款、作废记录及账户开户余额。退款继承原支出分类，计入退款自身发生日。原支出可位于本次查询区间外。
- 金额均为固定两位小数的十进制字符串。客户端使用 Decimal 或整数分计算。币种各自统计。
- 每个币种组包含 `currency`、`ledger_ids`、`total`、`months`、`categories`。三个层级均含 `gross_expense`（原支出合计）、`refunds`（退款合计）、`net_expense`（原支出减退款）。退款超过区间内支出时，净支出为负数。
- `months` 按 `month`（`YYYY-MM`）升序。每个币种内同名分类合并，`categories` 按分类 `name` 升序。明细逐条能追溯到各账本的原分类 ID。

例如，查询一月末发生的消费在二月的退款，响应可包含以下币种组。

```json
{
  "currency": "CNY",
  "ledger_ids": ["ledger-a"],
  "total": {"gross_expense": "0.00", "refunds": "5.25", "net_expense": "-5.25"},
  "months": [{"month": "2026-02", "gross_expense": "0.00", "refunds": "5.25", "net_expense": "-5.25"}],
  "categories": [{"name": "餐饮", "gross_expense": "0.00", "refunds": "5.25", "net_expense": "-5.25"}]
}
```

明细每条含流水 ID、账本 ID、记账日、类型、账本币种、金额和分类。例如下列退款。支出的 `refund_of_id` 为 `null`。如需核对区间外的原支出，可扩大日期范围后按 ID 匹配。金额对两种类型均为正，计算净支出时减去退款。

```json
{
  "id": "refund-b",
  "ledger_id": "ledger-a",
  "date": "2026-02-01",
  "kind": "refund",
  "category_id": "category-a",
  "category_name": "餐饮",
  "amount": "5.25",
  "currency": "CNY",
  "refund_of_id": "expense-a"
}
```

明细按日期降序、账本 ID 升序、流水 ID 升序排列。`total` 表示当前范围内总条数。下一页沿用相同筛选和 `limit`，把 `next_offset` 传为 `offset`，直到 `next_offset` 为 `null`。每次调用独立读取当前快照。跨请求期间若发生补记、作废或授权变更，偏移分页及汇总/明细可能看到不同的数据，严格对账时应在数据稳定后重新从第一页查询。

## 无记录与返回错误

- 一个已纳入的币种在筛选范围内无记录时，其总额均为 `"0.00"`，月份及分类为 `[]`。明细返回 `total: 0`、`items: []`、`next_offset: null`。当页越界时明细也可为空，此时 `total` 仍反映实际匹配条数。
- 当前授权账本集合为空时，`ledgers` 与 `groups` 均为空。这表示令牌没有可读账本。零值只说明所选账本上没有匹配的已入账记录，现实中的未记账费用和其他账本均属于未知。
- `401` 表示令牌缺失、无效、过期或已失效。`403` 表示配置的 Host 或来源校验失败。`404` 表示指定账本中至少有一本不存在或未获授权，整次请求拒绝，客户端无法据此枚举账本。
- `422` 表示查询参数或范围不合法，`detail` 可以是字符串或含 `loc`、`message` 的列表。`503` 表示数据库暂不可用。客户端应把错误当作查询失败处理。

## 本地签发、使用及吊销

令牌默认未签发。管理员指定现有有效用户名和至少一本归属于该用户的账本。签发后新增的账本须重新显式授权。有效期默认 24 小时，可通过 `--hours` 设置为 1–720 小时。管理命令从 `--output` 指定路径新建权限为 `0600` 的文件，路径应在版本库之外，stdout 仅返回令牌 ID、授权账本 ID 和 Unix 秒级到期时间。数据库保存令牌摘要；禁用账户、改密或重置密码会使已签发令牌永久失效。

```bash
./scripts/manage.sh --database /path/to/ledger.sqlite3 read-token-issue ledger-user \
  --ledger-id ledger-a --ledger-id ledger-b --hours 24 --output /private/path/spending-token
./scripts/manage.sh --database /path/to/ledger.sqlite3 read-token-list ledger-user
./scripts/manage.sh --database /path/to/ledger.sqlite3 read-token-revoke TOKEN_ID
```

`read-token-list` 返回令牌 ID、授权账本 ID、到期和吊销时间及当前状态。吊销对后续请求即时生效。恢复备份后须重新签发所需的令牌。签发、迁移和恢复的操作细节见 [运维文档](OPERATIONS.md)。

以下示例从文件读取令牌，经标准输入将认证头交给 curl，令牌不会出现在 curl 参数中。保持测试终端的命令跟踪关闭。

```bash
token_file=/private/path/spending-token
base=http://127.0.0.1:8000
read_headers() {
  printf 'Authorization: Bearer %s\n' "$(cat "$token_file")"
}
read_headers | curl --silent --show-error --fail-with-body --header @- "$base/api/v1/ledgers"
read_headers | curl --silent --show-error --fail-with-body --header @- --get \
  --data-urlencode 'start_date=2026-02-01' --data-urlencode 'end_date=2026-02-28' \
  --data-urlencode 'ledger_id=ledger-a' "$base/api/v1/spending/summary"
read_headers | curl --silent --show-error --fail-with-body --header @- --get \
  --data-urlencode 'start_date=2026-02-01' --data-urlencode 'end_date=2026-02-28' \
  --data-urlencode 'category_name=餐饮' --data-urlencode 'limit=50' "$base/api/v1/spending/entries"
```

网页登录仍使用 Cookie 会话和 CSRF。v1 令牌只授予以上三个读取操作。带 v1 令牌访问旧版财务或网页登录接口会返回 `401`，包括同时带有有效 Cookie 的请求。

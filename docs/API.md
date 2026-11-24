# API协议 · 0.2账号认证

旧版共享 API_TOKEN 已停用。程序可使用独立的 [支出只读 API v1](READ_API_V1.md) 和限定账本的令牌。所有 `/api/ledgers` 路由必须登录，默认每个用户只访问自己的账本，财务响应no-store；他人或未认领账本404。OpenAPI在 `/openapi.json`，文档 `/docs`。

## 登录会话

1. `GET /api/auth/csrf`：设置HttpOnly预登录Cookie，JSON返回csrf_token。
2. `POST /api/auth/login`：JSON `{username,password}`，携带同一个Cookie、`Origin: 配置的APP_ORIGIN`及`X-CSRF-Token: 预登录csrf_token`。每次成功登录都通过 HttpOnly Cookie 签发新的 72 小时会话，并撤销请求中携带的旧会话。JSON 为 `user`（含 Unix 秒级到期时间 `expires_at`）及会话绑定的 `csrf_token`，不返回会话 Cookie 值。
3. `GET /api/auth/session`：登录后获取当前 `user` 和 CSRF，供页面刷新时恢复身份。刷新和普通请求均不延长会话有效期。
4. `POST /api/auth/logout`：同源+CSRF，撤销当前会话。
5. `POST /api/auth/password`：同源+CSRF，JSON `{old_password,new_password}`；成功撤销所有会话，必须重新登录。

客户端Cookie jar必须开启，所有写操作（包括Excel multipart）都需Origin与X-CSRF-Token。没有CORS开放、注册或账号管理网络接口。用户名不存在/错误密码/禁用均为统一401；频率超限429及Retry-After。

不要把密码放curl命令行或URL。可直接用网页，或在本地程序里使用getpass读取，Cookie和CSRF仅内存保留。测试用例和 `scripts/smoke_http.py` 展示了标准库Cookie jar的真实实现，没有固定密码。

## 账本业务

| 路径（省略/api/ledgers/{ledger_id}） | 用途 |
| --- | --- |
| GET/POST /api/ledgers | 本人的账本列表/创建；新账本归创建者 |
| GET 空后缀 | 本账本详情 |
| GET/POST /accounts、/categories | 可用资金账户/账本分类列表和幂等创建 |
| GET/POST /transactions | 查询与幂等录入 |
| GET/PUT /transactions/{id} | 查看流水详情或更新原流水 |
| GET /transactions/{id} | 详情 |
| POST /transactions/{id}/void | JSON `{reason}`，保留审计 |
| GET /balances?as_of=YYYY-MM-DD | 兼容接口，返回本账本已有引用的账户及截至日的本账本有效流水 |
| GET /statistics?start_date=...&end_date=... | 收入、原支出、退款、净支出、净收入及月份/分类统计 |
| GET /audit?limit=50&offset=0 | 本账本审计，含操作者id；旧审计操作者NULL |
| GET /excel/template?example=true、/excel/export | 模板/合成示例/导出 |
| POST /excel/import?dry_run=true或false | multipart file，先预览再显式提交 |

## 资金账户与全局余额

登录后调用 `GET /api/balances?as_of=YYYY-MM-DD`，返回 `as_of` 和 `groups`。省略日期时返回全部有效流水计算的余额。每个有账户的币种返回一组，含 `currency`、`assets`（正余额之和）、`liabilities`（负余额绝对值之和）、`net_balance`（资产减负债）和 `items`。每项含共享账户 `id`、`currency`、`name`、`type`、`opening_balance`、`balance`、`origin_ledger_name` 和 `origin_external_key`。日期包含当日，开户余额视为期初。作废流水排除，支出退款增加退款收款账户余额，收入退回减少退款付款账户余额，转账和还款同时记两端。此接口使用登录会话授权。

同一用户的同币种账本共享账户目录。账户用 `GET /accounts` 返回的 `shared_account_id` 稳定标识，可提交给流水、周期账单和 `account_id` 筛选。每项 `alias_ids` 包含当前账本已有的账户引用 ID，`id` 优先返回该账本已有引用。尚未建立引用时，`id` 为共享 ID，`external_key` 为候选外部键。历史流水和周期账单继续返回原引用 ID，客户端可通过 `alias_ids` 反查。账户首次用于该账本时建立引用。已停用账户从账户目录和余额中移除，历史流水仍保留原引用并可用原 ID 筛选。流水列表和详情按需附带 `source_account_archived_name` 或 `destination_account_archived_name`。有效账户与已停用账户之间的历史交易仍计入有效一方的余额。

`GET /api/ledgers/{ledger_id}/balances` 提供单账本兼容口径，按本账本已有的账户引用计入开户余额和本账本流水。跨账本资产合计使用 `GET /api/balances`，每个共享账户的开户余额只计一次。新建账户沿用账本级外部键幂等规则。同名账户可各自独立。

## 流水与收支统计

跨账本收支可用 `GET /api/statistics`。省略 `ledger_id` 时统计当前用户全部账本，也可重复传入 `ledger_id` 指定账本。支持相同的日期范围。返回账本数量及各币种的合计、月份和分类数据，同币种内同名且同收支类型的分类合并。任何指定账本无权访问时返回 404。

流水过滤start_date、end_date、kind、account_id、category_id、status=active/void/all；分页limit为1..200、offset≥0。起止日期均包含。排序默认 `sort=oldest`，查看最新流水可使用 `sort=newest`。

金额字符串示例为 `"12.30"`，内部使用整数分。`income` 必须填写收入 `category_id`，`destination_account_id` 可省略或传 `null`。`expense` 必须填写支出 `category_id`，`source_account_id` 可省略或传 `null`。`refund` 必须填写有效原收入或原支出的 `refund_of_id`。支出退款可填写 `destination_account_id`，收入退回可填写 `source_account_id`。两种退款均可留空账户，分类可省略并自动继承原流水。`transfer` 和 `repayment` 必须指定两个不同账户，分类留空，还款目标须为信用卡。资金账户须属于当前登录用户和账本币种，分类及原流水引用须属于当前账本。普通收支与退款留空账户时仍参与收支统计，对账户余额无影响。自动external_key由网页生成；同键同规范内容返回created:false，异内容409。

流水详情返回 `revision`。收入和支出详情另有 `refunded_amount`（有效退款合计）和 `refundable_amount`（剩余额度）。退款流水附带 `refund_original_kind`，列表也返回此字段。

更新使用 `PUT /transactions/{id}`，请求体传详情中的 `revision`、`date`、`amount` 和编辑后的 `memo`、账户及分类。按类型适用的字段与创建一致，退款分类由原流水决定。更新成功返回最新详情，沿用原流水 ID、类型、外部键和关联。并发修改后以旧版本提交不同内容时返回 409，重新读取详情即可继续。原流水的新金额至少等于已退金额，新日期最晚可设为首笔有效退款日。改分类会同步到关联退款，并记入审计。已停用账户可保留在当前流水上。已作废流水只可查看。

有效退款累计至多等于原流水金额，日期从原流水发生日起。原流水有有效退款时须先作废退款，才能作废原流水。统计按退款发生日冲减原分类。`income` 为收入扣除收入退回的结果。`refunds` 统计支出退款，`net_expense` 为原支出减支出退款。`net_income` 为扣除退回后的收入减净支出。开户余额独立于收支，手续费单记支出。

错误：401未登录/过期，403来源/CSRF/Host不符，404账本不存在或无权访问，409幂等/退款/作废冲突，413大小或行数限制，422输入不合法，429登录限流，503数据库暂不可用。错误不回显密码、Cookie、会话或完整请求正文。Excel错误有sheet/row/message，整批回滚。

## 周期账单与分类图标

- `PATCH /api/ledgers/{ledger_id}/categories/{category_id}/icon` 使用 `{icon}` 更新已有分类的图标。创建分类也可指定图标。
- `GET /api/ledgers/{ledger_id}/recurring-bills?month=YYYY-MM` 查询计划和所选月的期次。同一计划可以返回多个 `items`，用 `id` 与 `due_date` 区分。首期之前或本月无计划扣款时返回一行，`due_date` 为 null，状态分别为 `not_started` 或 `not_due`。有入账记录的期次包含 `paid_date`、`paid_amount` 和 `transaction_id`。
- `POST /api/ledgers/{ledger_id}/recurring-bills` 接受 `external_key`、`name`、`first_due_date`、`amount`、`account_id`、`category_id`，以及可选的 `interval_unit`（`day`、`week`、`month`、`year`）和 `interval_count`（1–999 的整数）。默认每月一次。所有日期都以 `first_due_date` 为锚点。短月或非闰年的 2 月取当月最后一天，之后继续按原日期计算。
- `PUT /api/ledgers/{ledger_id}/recurring-bills/{bill_id}` 使用 `name`、`amount`、`account_id`、`category_id`、`active` 更新计划或暂停状态。省略频率字段或传 null 时沿用当前值。已有入账历史时 `frequency_locked` 为 true，即使流水已全部作废，更改频率仍返回 409。
- `POST /api/ledgers/{ledger_id}/recurring-bills/{bill_id}/entries/{period}` 使用计划扣款日期 `YYYY-MM-DD` 标识期次，请求体传实扣日期 `paid_date` 和金额字符串 `amount`。按月重复的计划也接受 `YYYY-MM`，对应当月唯一计划扣款日，没有期次则返回 422。相同实扣日期和金额的重试返回已有流水，作废后可再次确认。同一期最多一笔有效流水，财务统计按实扣日期归月。

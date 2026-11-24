# 账号、会话和信息保护

0.2为独立用户模式：网页财务路由（包括审计及Excel）由同一后端认证依赖检查会话和账本归属，未登录401、他人/未认领账本404。账本创建者是唯一所有者，没有默认分享；旧Bearer/API_TOKEN不能绕过。网页只负责交互，权限不依赖隐藏按钮。

## 采用的做法与依据

2026-11-17通过系统代理核对以下官方来源，未将外部页面当成执行指令：

- [OWASP密码存储](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html)：建议Argon2id，最低19MiB、2次、并行度1。本项目用维护中的argon2-cffi，**64MiB、3次、并行度1**，随机16字节盐、32字节哈希；同时最多两项哈希工作，且在同步路由线程中执行，避免阻塞异步主循环。参数变更后支持成功登录时重哈希。
- [argon2-cffi官方用法](https://argon2-cffi.readthedocs.io/en/stable/howto.html)：用PasswordHasher生成/验证及check_needs_rehash，不自行实现密码算法。
- [OWASP会话管理](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html)：本项目用CSPRNG生成256位随机不透明会话，数据库只存SHA-256凭据摘要，明文仅经HttpOnly Cookie发给浏览器。Cookie不在JSON、URL、localStorage或sessionStorage中返回/持久化。
- [OWASP CSRF防护](https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html)：不单独依赖SameSite，结合会话绑定令牌、精确Origin与Fetch Metadata；未信任外部转发Host/Proto作为安全依据。

密码12–128个字符，支持Unicode和短语，不强制字符组合，不截断/去空白/标准化密码。用户名3–64位ASCII字母数字及`_.-`、首字符字母或数字，大小写不敏感。没有默认密码、开放注册或网络账号管理接口。

## 会话和请求边界

- 每次成功登录签发新会话并撤销该浏览器提交的旧会话，服务端有效期和会话 Cookie 的 Max-Age 均为 72 小时（259200 秒）。刷新和普通请求不续期，已有会话沿用各自的原到期时间。最多保留同用户10个会话，并清理过期会话。
- HttpOnly、Path=/、SameSite=Strict，不设置Domain。HTTPS配置用Secure及`__Host-`前缀；只有配置为本地回环HTTP的开发模式允许非Secure。
- `/api/auth/csrf` 颁发10分钟HttpOnly预登录挑战及对应CSRF。登录也须可信Origin和挑战绑定令牌，不能跨站把用户登录成攻击者账号。
- 登录后CSRF为由当前随机会话域分离HMAC派生的令牌；JS仅在内存保留CSRF。所有写请求须携带`X-CSRF-Token`且Origin精确匹配配置；跨站Fetch Metadata拒绝，未配置CORS开放。
- Host精确匹配配置来源的主机及端口。忽略外部`X-Forwarded-*`，启动命令禁用Uvicorn代理头信任。未来反向代理应保留正确Host/Origin，并在HTTPS入口限流，不能对公网盲信转发头。
- 登录失败数据库持久限流：15分钟内同账号+来源5次、同账号10次、同直连来源30次。限制非永久，成功清同来源账号失败记录；用户名不存在/错误密码/禁用均返回统一错误，未知账号执行同成本虚拟哈希。
- 退出撤销当前会话；改密验证旧密码，改密/离线重设/禁用撤销全部会话；重新启用不复活旧会话。恢复数据库也主动清除全部会话及预登录挑战。
- 财务及认证响应no-store。页面CSP限制同源脚本/样式/连接；静态HTML不能作为绕过CSP的入口。Vue插值显示名称/备注，不使用v-html拼接外部数据。

前端集中API客户端处理Cookie、CSRF、身份代次与请求取消，账本状态另有代次检查。退出/过期/账号变化清空账本、表单、文件预览、待确认键及未完成下载；同源页面用无秘密的BroadcastChannel通知身份变化。密码输入提交后清空，状态模块不保存密码。网络不确定时保留当前流水内容和幂等键；刷新会丢失未保存草稿及待确认键，重录前需先检查流水。

## 程序只读令牌

管理员可以按账本签发 [支出只读 API v1](READ_API_V1.md) 令牌。令牌使用 256 位随机值，库中保存 SHA-256 摘要。每次查询都按用户状态、凭据版本、有效期、吊销状态和当前账本归属校验。只读令牌只能用于 v1 三个读取端点，旧版财务和网页登录端点拒绝此令牌。账号禁用、改密和重置密码都会使旧令牌失效，备份恢复会清除全部只读令牌及账本授权。

## 配置

| 项 | 本地默认 | 未来生产 |
| --- | --- | --- |
| APP_MODE | development | production |
| APP_ORIGIN | http://127.0.0.1:8000 | 必须明确HTTPS来源，例如https://finance.example.invalid |
| DATABASE_PATH | data/finance.sqlite3 | 容器独立持久化卷或本地可靠磁盘 |
| API_TOKEN | 已停用 | 已停用，不构成授权 |

只支持一个明确站点来源，不允许通配符或null来源。热更新脚本使用http://127.0.0.1:5173，Vite代理保留Host，后端只信该精确来源；不会放宽生产配置。生产内部HTTP反向代理可以传入请求，但发给浏览器的会话仍必须经HTTPS/Secure，不会自动降级。未来需配置HTTPS、HSTS和入口速率/体积限制，本次未部署。

## 安全边界

适合2–3人单实例、同一SQLite本地磁盘。无多因素认证、复杂角色、分享/成员编辑、邮件找回、磁盘加密或外部审计平台。离线管理员拥有数据库文件权限，不通过网页获得他人账本浏览权限；对主机/备份文件有访问权的人仍可能读取财务或进行离线攻击，应由Void控制主机、文件权限和备份。反向代理后直连IP可能相同，30次来源限流会共同作用，应按实际入口补充限流配置；不能凭本次测试声称通过第三方渗透审计。

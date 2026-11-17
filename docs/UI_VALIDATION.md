# 简单中文 Web UI · 本地验收

> 0.1历史证据，当前账号+Vue版本见[统一验收](AUTH_VALIDATION.md)。原根目录结果文件现移至`artifacts/reports/history/`，历史命令保留当时路径，不作为当前执行步骤。


日期：2026-11-17，中国时间。现有项目 `/Users/void/Documents/Project/finance-manager`，Python 3.13.16。按 Void 新要求，本次**只在本地开发，未运行任何 Docker 命令，未部署服务器**。`docs/VALIDATION.md` 与 `docker-review-results.json` 保留此前仅后端版本的验收，本记录不将其视为当前 UI 的 Docker 证据。

## 代码及界面

- 新增 `finance_manager/static/index.html`、`app.css`、`app.js`；原生 HTML/CSS/JS，无 Node 构建，无外部 CDN。
- FastAPI `/` 同源托管页面，`/static/` 提供资源，`/docs`、业务 API 保留；财务业务层和 SQLite 模式未更改。
- 覆盖账本/账户/分类、概览及范围统计、五种流水、筛选分页与作废、Excel 下载/预览/提交。
- 内存访问密钥、自动幂等键、请求代次与取消、外部文本安全插入、同源内容策略；更换文件/账本使旧预览失效。
- `pyproject.toml` 的 package-data、`MANIFEST.in`、交付清单和未来 Docker 资源筛选规则包含静态文件；没有构建或启动 Docker。

## 自动回归：69 项通过

实际命令：

```bash
.venv/bin/python -m pytest --junitxml=ui-test-results.xml
node --check finance_manager/static/app.js
node --check scripts/ui_browser_checks.js
```

最终实际结果：**69 passed, 1 warning in 1.50s**，退出码 0；原 66 项后端测试全部保留。新增 3 项分别验证页面及资源/安全策略、公开页面不能绕过业务 Token、异工作目录启动仍能找到资源。警告仍是 Starlette 测试客户端对 httpx 的弃用提示，不影响当前通过结果。

报告：根目录 `ui-test-results.xml`。Node 仅用于本次语法检查，不是运行/安装系统的依赖。

## wheel/sdist 及真实 HTTP：通过

使用带系统代理环境的 `uv build --out-dir dist` 实际生成 wheel 和 sdist。随后对两种发行包中的 HTML/CSS/JS 逐字节与当前源码比对，三份资源均存在且一致。

实际将新 wheel 离线重新安装到独立 `.verify-venv`，执行：

```bash
.venv/bin/python scripts/smoke_http.py > ui-smoke-validation.json
```

脚本使用 `python -I` 从已安装 wheel 加载，工作目录为项目内临时目录，生产模式和仅在运行中使用的随机测试 Token。健康检查 200；无认证业务请求 401；认证创建合成账本 201；`/`、`/static/app.js`、`/static/app.css` 均返回 200 且有实际内容。临时进程结束，原始记录在 `ui-smoke-validation.json`。旧 `smoke-validation.json` 未覆盖。

## 挂载浏览器：核心路径通过

仅使用独立 `.ui-review/browser.sqlite3` 合成库，临时服务监听 `127.0.0.1:18742`；没有往默认数据库写入示例。使用真实页面控件和原 API，辅助脚本为 `scripts/ui_browser_checks.js`，汇总证据为 `ui-browser-results.json`。

| 路径 | 实际检查 |
| --- | --- |
| 首次使用 | 空状态，新建中文账本，创建银行卡/现金/信用卡及收支分类，开户净额 800.00 |
| 记账 | 收入500.00、支出50.00、还款100.00、退款10.00、转账25.00；净额1260.00、净支出40.00 |
| 筛选统计 | 类型筛选、起止日均包含、退款当天净支出-10.00；还款转账不计消费 |
| 网络重试 | 真实服务保存0.10后，受控丢弃首次响应；输入保留，重试键相同，只扣一次 |
| 作废 | 输入原因和勾选确认；作废恢复余额，有有效退款的原支出返回可读409错误 |
| Excel | 导出业务数据，导入新账本；预览不落库，换文件失效，重新预览并显式提交，余额/统计一致 |
| Excel错误 | 非法金额显示“流水·第4行”；未通过时不能提交，服务返回422 |
| 异步与XSS | 延迟旧账本账户响应后切换账本，旧数据未覆盖；名称中的img/onerror按文字显示 |
| 分页 | 21笔经UI录入的合成流水，首页20条、次页1条，前后导航正确 |
| 客户端认证 | 受控fetch假密钥门禁验证401、密码输入框清空、不进URL/浏览器存储、下载带Bearer |
| 下载 | 取得真实XLSX Blob并核对模板/示例/导出文件名；无密钥模式另实际点击下载按钮 |

认证浏览器验收使用明确的假密钥门禁，不声称在浏览器连接了真实账户；真实生产 Token 行为由后端回归与独立安装包 HTTP 验证。认证下载测试拦截保存点击以避免写入宿主下载目录，未核验宿主机保存对话框或最终保存路径。

桌面视口 1280×720：无整页横向溢出；窄屏采用同一原始 HTML/CSS/JS 在浏览器的 **390px 实际子视口**中加载，五个页面的 document scrollWidth 均为390，表单为单列，流水表只在内部滚动。没有物理手机、Safari/Android 触控验收。页面性能资源来源仅本地服务，页面源码不引用 CDN。

截图（仅含合成数据，无密钥）：

- `docs/screenshots/ui-desktop.png`：桌面完整概览。
- `docs/screenshots/ui-narrow.png`：390×700 窄视口顶端预览。

浏览器验收结束后向本次 PID 42951 发送 SIGTERM，原进程实际退出码143并输出应用关闭完成；随后确认该进程不存在、18742端口不再服务。独立安装包验证的临时进程也已停止。

## 保留限制

无多用户权限、离线能力、未保存草稿或待确认幂等键的刷新持久化。访问密钥刷新即丢失；网络未确认的流水刷新后应先查看是否已保存，再重新录入。账户/分类暂不支持修改删除，退款上限由服务端原子校验，前端不计算剩余额度。

本次没有 Docker/远程服务器验收，只有历史后端记录；未来部署前仍需测试当前 UI 镜像、目标平台与 HTTPS 配置。详细使用边界见 `docs/UI.md`。

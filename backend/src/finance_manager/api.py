"""HTTP 边界：认证、验证、事务和资源限制；无可变全局数据库连接。"""
from contextlib import asynccontextmanager
from datetime import date
import hashlib
import base64
import re
import os
from pathlib import Path
import sqlite3
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, File, HTTPException, Path as PathParam, Query, UploadFile, Request, Header
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.openapi.docs import get_swagger_ui_html
from starlette.concurrency import run_in_threadpool
from starlette.middleware.gzip import GZipMiddleware
from . import security
from .request_security import RequestSecurityMiddleware


class CachedStaticFiles(StaticFiles):
    """为带内容哈希的前端构建产物提供强缓存，其余静态图标/清单提供适度缓存。"""

    async def get_response(self, path: str, scope):
        response = await super().get_response(path, scope)
        if response.status_code in (200, 304):
            norm = path.lstrip("/")
            if norm.startswith("assets/"):
                response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
            elif norm == "sw.js":
                response.headers["Cache-Control"] = "no-cache"
            elif not norm.lower().endswith(".html"):
                response.headers["Cache-Control"] = "public, max-age=86400"
            response.headers.setdefault("X-Content-Type-Options", "nosniff")
        return response


class SelectiveGZipMiddleware:
    """对文本/JSON/静态资源开启 GZip；跳过 SSE 流与已压缩二进制端点以避免缓冲或冗余压缩。"""

    def __init__(self, app, minimum_size: int = 512, compresslevel: int = 6):
        self.app = app
        self.gzip = GZipMiddleware(app, minimum_size=minimum_size, compresslevel=compresslevel)

    @staticmethod
    def _should_skip(path: str) -> bool:
        if path == "/api/agent/chat":
            return True
        if "/images/" in path and path.startswith("/api/agent/messages/"):
            return True
        if path.endswith(("/excel/export", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".ico", ".xlsx")):
            return True
        return False

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or self._should_skip(scope.get("path", "")):
            return await self.app(scope, receive, send)
        return await self.gzip(scope, receive, send)

from . import accounts as funding_accounts
from . import agent_api, agent_runtime, asset_api, db, excel, read_api, recurring, service, shortcut_api
from .limits import BodyLimitMiddleware
from .models import (
    AccountIn, CategoryIconIn, CategoryIn, DomainError, GlobalBalances, LedgerIn, RecurringBillCreated,
    RecurringBillIn, RecurringBillOut, RecurringBillUpdate, RecurringEntryIn, RecurringMonth,
    TransactionIn, TransactionUpdate, VoidIn,
)


def create_app(database_path=None, mode=None, public_origin=None):
    path = database_path or os.environ.get("DATABASE_PATH", "data/finance.sqlite3")
    app_mode = mode or os.environ.get("APP_MODE", "development")

    configured_origin = public_origin or os.environ.get("APP_ORIGIN", "" if app_mode == "production" else "http://127.0.0.1:8000")
    config = security.Config.make(app_mode, configured_origin)

    @asynccontextmanager
    async def lifespan(app):
        db.initialize(path)
        yield

    async def authorize(request: Request, csrf_header: Annotated[str | None, Header(alias="X-CSRF-Token", description="写操作必需的会话绑定CSRF，GET可留空")] = None):
        user = await run_in_threadpool(security.authenticate, path, request, config)
        ledger_id = request.path_params.get('ledger_id')
        if ledger_id:
            def check_owner():
                with db.reading(path) as c:
                    if not c.execute('SELECT 1 FROM ledgers WHERE id=? AND owner_user_id=?', (ledger_id, user['id'])).fetchone():
                        raise HTTPException(404, '账本不存在或无权访问')
            await run_in_threadpool(check_owner)
        request.state.user = user
        actor = db.audit_actor.set(user['id'])
        try:
            yield user
        finally:
            db.audit_actor.reset(actor)

    app = FastAPI(title="Void 财务管理 API", version="0.2.0", lifespan=lifespan, docs_url=None, redoc_url=None,
                  description="独立用户、私有账本；金额为十进制字符串；日期为无时区记账日。")
    app.add_middleware(SelectiveGZipMiddleware)
    app.add_middleware(BodyLimitMiddleware)
    app.add_middleware(RequestSecurityMiddleware, config=config)
    auth = [Depends(authorize)]
    static_path = Path(__file__).resolve().parent / "static"
    app.mount("/static", CachedStaticFiles(directory=static_path), name="static")

    @app.get("/", include_in_schema=False)
    def web_ui():
        return FileResponse(static_path / "index.html", headers={
            "Cache-Control": "no-store",
            "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; base-uri 'none'; object-src 'none'; frame-ancestors 'none'; form-action 'self'",
            "Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff",
        })

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon_ico():
        icon = static_path / "favicon-32x32.png"
        if icon.is_file():
            return FileResponse(icon, media_type="image/png", headers={"Cache-Control": "public, max-age=86400"})
        return Response(status_code=204)

    @app.get("/sw.js", include_in_schema=False)
    def service_worker():
        sw = static_path / "sw.js"
        if sw.is_file():
            return FileResponse(
                sw,
                media_type="application/javascript; charset=utf-8",
                headers={
                    "Cache-Control": "no-cache",
                    "Service-Worker-Allowed": "/",
                    "X-Content-Type-Options": "nosniff",
                },
            )
        return Response(status_code=404)


    @app.get('/docs', include_in_schema=False)
    def api_docs():
        response = get_swagger_ui_html(openapi_url='/openapi.json', title='账与本 API 文档',
            swagger_js_url='/static/apidocs/swagger-ui-bundle.js', swagger_css_url='/static/apidocs/swagger-ui.css',
            swagger_favicon_url='/static/favicon.svg', swagger_ui_parameters={'validatorUrl':None,'persistAuthorization':False})
        scripts = re.findall(r'<script>(.*?)</script>', response.body.decode(), flags=re.S)
        hashes = ' '.join("'sha256-"+base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()+"'" for script in scripts)
        response.headers['Content-Security-Policy'] = "default-src 'self'; script-src 'self' "+hashes+"; style-src 'self'; img-src 'self' data:; connect-src 'self'; base-uri 'none'; object-src 'none'; frame-ancestors 'none'"
        response.headers['Cache-Control'] = 'no-store'
        return response

    @app.get('/api/auth/csrf', tags=['登录'])
    def login_challenge(response: Response):
        token = security.challenge(path)
        security.set_cookie(response, config, config.challenge_cookie, token, security.CHALLENGE_SECONDS)
        return {'csrf_token': security.csrf(token, 'login')}

    @app.post('/api/auth/login', tags=['登录'])
    def login(request: Request, response: Response, data: security.LoginIn, csrf_header: Annotated[str | None, Header(alias="X-CSRF-Token", description="从预登录csrf接口取得")] = None):
        token, user = security.login(path, request, config, data)
        security.set_cookie(response, config, config.cookie, token, security.SESSION_SECONDS)
        security.delete_cookie(response, config, config.challenge_cookie)
        return {'user': user, 'csrf_token': security.csrf(token)}

    @app.get('/api/auth/session', dependencies=auth, tags=['登录'])
    def session(request: Request):
        return {'user': request.state.user, 'csrf_token': security.csrf(request.cookies[config.cookie])}

    @app.get('/api/bootstrap', dependencies=auth, tags=['登录'])
    def bootstrap(
        request: Request,
        ledger_id: str | None = None,
        include_stats: bool = True,
        include_agent: bool = False,
        agent_since_id: int | None = Query(None, ge=1),
        agent_compaction_count: int | None = Query(None, ge=0),
    ):
        """单次往返聚合启动数据（会话、账本、账户、分类、余额及可选统计/AI 会话），消除冷启动瀑布。"""
        user = request.state.user
        user_id = user['id']
        with db.reading(path) as c:
            user_ledgers = [
                dict(r)
                for r in c.execute(
                    "SELECT * FROM ledgers WHERE owner_user_id=? ORDER BY created_at,id",
                    (user_id,),
                )
            ]
            valid_ids = {b["id"] for b in user_ledgers}
            active_id = ledger_id if (ledger_id and ledger_id in valid_ids) else (user_ledgers[0]["id"] if user_ledgers else "")
            if active_id:
                ledger_accounts = funding_accounts.list_for_ledger(c, active_id)
                ledger_categories = [
                    dict(r)
                    for r in c.execute("SELECT * FROM categories WHERE ledger_id=? ORDER BY external_key", (active_id,))
                ]
                balances_data = funding_accounts.balance_groups(c, user_id, None)
                stats_data = service.statistics(c, active_id, None, None) if include_stats else None
            else:
                ledger_accounts = []
                ledger_categories = []
                balances_data = None
                stats_data = None

        agent_config = None
        agent_session = None
        if include_agent:
            agent_config = agent_api.get_public_config(path, user_id)
            if agent_since_id is not None:
                agent_session = agent_runtime.get_session_delta(
                    path,
                    user_id,
                    user["username"],
                    agent_since_id,
                    known_compaction_count=agent_compaction_count,
                    active_ledger_id=active_id or None,
                    limit=30,
                )
            else:
                agent_session = agent_runtime.get_session_view(
                    path,
                    user_id,
                    user["username"],
                    active_id or None,
                    limit=30,
                )

        return {
            "user": user,
            "csrf_token": security.csrf(request.cookies[config.cookie]),
            "ledgers": user_ledgers,
            "active_ledger_id": active_id,
            "accounts": ledger_accounts,
            "categories": ledger_categories,
            "global_balances": balances_data,
            "stats": stats_data,
            "agent_config": agent_config,
            "agent_session": agent_session,
        }

    @app.post('/api/auth/logout', dependencies=auth, tags=['登录'])
    def logout(request: Request, response: Response):
        with db.transaction(path) as c:
            c.execute('DELETE FROM auth_sessions WHERE token_hash=?', (security.digest(request.cookies[config.cookie]),))
            security.event(c, request.state.user['id'], 'logout')
        security.delete_cookie(response, config, config.cookie)
        return {'ok': True}

    @app.post('/api/auth/password', dependencies=auth, tags=['登录'])
    def password(request: Request, response: Response, data: security.PasswordIn):
        try:
            security.change_password(path, request.state.user, data)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        security.delete_cookie(response, config, config.cookie)
        return {'ok': True, 'message': '密码已修改，所有会话已退出，请重新登录'}

    @app.exception_handler(DomainError)
    async def domain_error(request, exc):
        body = {"detail": exc.message}
        if isinstance(exc, excel.ExcelError):
            body["issues"] = exc.issues
        return JSONResponse(body, status_code=exc.status)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, exc):
        # 不回显输入，以免错误响应泄漏凭据或整份账单。
        return JSONResponse({"detail": [{"loc": list(e["loc"]), "message": e["msg"]} for e in exc.errors()]}, status_code=422)

    @app.exception_handler(sqlite3.OperationalError)
    async def database_error(request, exc):
        return JSONResponse({"detail": "数据库暂不可用，请稍后重试或检查服务日志"}, status_code=503)

    @app.get("/health", tags=["运行状态"])
    def health():
        with db.reading(path) as c:
            c.execute("SELECT 1 FROM ledgers LIMIT 1").fetchone()
        return {"status": "ok", "schema_version": db.SCHEMA_VERSION}

    @app.get("/api/ledgers", dependencies=auth, tags=["账本"])
    def ledgers(request: Request):
        with db.reading(path) as c:
            return [dict(r) for r in c.execute("SELECT * FROM ledgers WHERE owner_user_id=? ORDER BY created_at,id", (request.state.user["id"],))]

    @app.post("/api/ledgers", dependencies=auth, status_code=201, tags=["账本"])
    def add_ledger(data: LedgerIn, request: Request):
        with db.transaction(path) as c:
            return service.create_ledger(c, data, request.state.user["id"])

    @app.get("/api/ledgers/{ledger_id}", dependencies=auth, tags=["账本"])
    def get_ledger(ledger_id: str):
        with db.reading(path) as c:
            return service.ledger(c, ledger_id)

    @app.get("/api/ledgers/{ledger_id}/accounts", dependencies=auth, tags=["资金账户"],
             description="返回当前用户可在该币种账本使用的活跃资金账户。")
    def accounts(ledger_id: str):
        with db.reading(path) as c:
            service.ledger(c, ledger_id)
            return funding_accounts.list_for_ledger(c, ledger_id)

    @app.post("/api/ledgers/{ledger_id}/accounts", dependencies=auth, tags=["资金账户"])
    def add_account(ledger_id: str, data: AccountIn):
        with db.transaction(path) as c:
            item, created = service.create_account(c, ledger_id, data)
            return {"created": created, "item": item}

    @app.get("/api/ledgers/{ledger_id}/categories", dependencies=auth, tags=["分类"])
    def categories(ledger_id: str):
        with db.reading(path) as c:
            service.ledger(c, ledger_id)
            return [dict(r) for r in c.execute("SELECT * FROM categories WHERE ledger_id=? ORDER BY external_key", (ledger_id,))]

    @app.post("/api/ledgers/{ledger_id}/categories", dependencies=auth, tags=["分类"])
    def add_category(ledger_id: str, data: CategoryIn):
        with db.transaction(path) as c:
            item, created = service.create_category(c, ledger_id, data)
            return {"created": created, "item": item}

    @app.patch("/api/ledgers/{ledger_id}/categories/{category_id}/icon", dependencies=auth, tags=["分类"])
    def category_icon(ledger_id: str, category_id: str, data: CategoryIconIn):
        with db.transaction(path) as connection:
            return service.update_category_icon(connection, ledger_id, category_id, data.icon)

    @app.get(
        "/api/ledgers/{ledger_id}/recurring-bills", dependencies=auth, tags=["周期账单"],
        description="同一计划在单月内可有多个期次。该月无期次时返回一条 due_date 为空的计划行。",
    )
    def recurring_bills(ledger_id: str, month: str = Query(pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$")) -> RecurringMonth:
        with db.reading(path) as connection:
            return recurring.list_month(connection, ledger_id, month)

    @app.post("/api/ledgers/{ledger_id}/recurring-bills", dependencies=auth, tags=["周期账单"])
    def add_recurring_bill(ledger_id: str, data: RecurringBillIn) -> RecurringBillCreated:
        with db.transaction(path) as connection:
            item, created = recurring.create(connection, ledger_id, data)
            return {"created": created, "item": item}

    @app.put(
        "/api/ledgers/{ledger_id}/recurring-bills/{bill_id}", dependencies=auth, tags=["周期账单"],
        description="省略频率字段或传 null 时沿用当前值。已有入账历史时更改频率返回 409。",
    )
    def update_recurring_bill(ledger_id: str, bill_id: str, data: RecurringBillUpdate) -> RecurringBillOut:
        with db.transaction(path) as connection:
            return recurring.update(connection, ledger_id, bill_id, data)

    @app.post("/api/ledgers/{ledger_id}/recurring-bills/{bill_id}/entries/{period}", dependencies=auth, tags=["周期账单"])
    def confirm_recurring_bill(
        ledger_id: str, bill_id: str, data: RecurringEntryIn,
        period: Annotated[str, PathParam(description="计划扣款日期 YYYY-MM-DD。按月重复的计划也接受 YYYY-MM。")],
    ):
        with db.transaction(path) as connection:
            item, created = recurring.confirm(connection, ledger_id, bill_id, period, data)
            return {"created": created, "item": item}

    def range_valid(start_date, end_date):
        if start_date and end_date and start_date > end_date:
            raise DomainError("开始日期不可晚于结束日期")
        return str(start_date) if start_date else None, str(end_date) if end_date else None

    @app.get("/api/ledgers/{ledger_id}/transactions", dependencies=auth, tags=["流水"])
    def transactions(ledger_id: str, start_date: date | None = None, end_date: date | None = None,
                     kind: Literal["income", "expense", "transfer", "repayment", "refund"] | None = None,
                     account_id: str | None = None, category_id: str | None = None,
                     status: Literal["active", "void", "all"] = "active",
                     sort: Literal["oldest", "newest"] = "oldest",
                     limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0, le=2**63 - 1)):
        start, end = range_valid(start_date, end_date)
        with db.reading(path) as c:
            return service.list_transactions(c, ledger_id, start_date=start, end_date=end, kind=kind,
                                             account_id=account_id, category_id=category_id, status=status, limit=limit, offset=offset, sort=sort)

    @app.post("/api/ledgers/{ledger_id}/transactions", dependencies=auth, tags=["流水"])
    def add_transaction(ledger_id: str, data: TransactionIn):
        with db.transaction(path) as c:
            item, created = service.create_transaction(c, ledger_id, data)
            return {"created": created, "item": item}

    @app.get("/api/ledgers/{ledger_id}/transactions/{transaction_id}", dependencies=auth, tags=["流水"])
    def get_transaction(ledger_id: str, transaction_id: str):
        with db.reading(path) as c:
            service.ledger(c, ledger_id)
            return service.transaction_detail(c, ledger_id, service.scoped(c, "transactions", ledger_id, transaction_id))

    @app.put("/api/ledgers/{ledger_id}/transactions/{transaction_id}", dependencies=auth, tags=["流水"])
    def update_transaction(ledger_id: str, transaction_id: str, data: TransactionUpdate):
        with db.transaction(path) as c:
            return service.update_transaction(c, ledger_id, transaction_id, data)

    @app.post("/api/ledgers/{ledger_id}/transactions/{transaction_id}/void", dependencies=auth, tags=["流水"])
    def void(ledger_id: str, transaction_id: str, data: VoidIn):
        with db.transaction(path) as c:
            return service.void_transaction(c, ledger_id, transaction_id, data.reason)

    @app.get("/api/ledgers/{ledger_id}/balances", dependencies=auth, tags=["统计"])
    def balances(ledger_id: str, as_of: date | None = None):
        with db.reading(path) as c:
            return service.balances(c, ledger_id, str(as_of) if as_of else None)

    @app.get("/api/balances", dependencies=auth, tags=["统计"], response_model=GlobalBalances)
    def global_balances(
        request: Request, as_of: Annotated[date | None, Query(description="含当日的记账日期上限")] = None,
    ):
        """按币种返回登录用户的所有资金账户与余额，每个共享账户只计一次开户余额。"""
        with db.reading(path) as c:
            return funding_accounts.balance_groups(c, request.state.user["id"], str(as_of) if as_of else None)

    @app.get("/api/statistics", dependencies=auth, tags=["统计"])
    def combined_statistics(request: Request, ledger_id: Annotated[list[str] | None, Query()] = None,
                            start_date: date | None = None, end_date: date | None = None):
        start, end = range_valid(start_date, end_date)
        with db.reading(path) as connection:
            return service.combined_statistics(
                connection, request.state.user["id"], ledger_id, start, end
            )

    @app.get("/api/ledgers/{ledger_id}/statistics", dependencies=auth, tags=["统计"])
    def statistics(ledger_id: str, start_date: date | None = None, end_date: date | None = None):
        start, end = range_valid(start_date, end_date)
        with db.reading(path) as c:
            return service.statistics(c, ledger_id, start, end)

    @app.get("/api/ledgers/{ledger_id}/audit", dependencies=auth, tags=["审计"])
    def audit(ledger_id: str, limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0, le=2**63 - 1)):
        with db.reading(path) as c:
            service.ledger(c, ledger_id)
            total = c.execute("SELECT COUNT(*) FROM audit_events WHERE ledger_id=?", (ledger_id,)).fetchone()[0]
            return {"total": total, "items": [dict(r) for r in c.execute("SELECT * FROM audit_events WHERE ledger_id=? ORDER BY id LIMIT ? OFFSET ?", (ledger_id, limit, offset))]}

    @app.get("/api/ledgers/{ledger_id}/excel/template", dependencies=auth, tags=["Excel"])
    def template(ledger_id: str, example: bool = False):
        with db.reading(path) as c:
            book = service.ledger(c, ledger_id)
        return xlsx(excel.template(book["currency"], example), "example.xlsx" if example else "template.xlsx")

    @app.get("/api/ledgers/{ledger_id}/excel/export", dependencies=auth, tags=["Excel"])
    def export(ledger_id: str):
        with db.reading(path) as c:
            return xlsx(excel.export_workbook(c, ledger_id), "ledger.xlsx")

    @app.post("/api/ledgers/{ledger_id}/excel/import", dependencies=auth, tags=["Excel"])
    def import_file(ledger_id: str, file: UploadFile = File(...), dry_run: bool = True):
        # 同步路由在线程池处理；限制实际读取量，避免依赖 Content-Length。
        try:
            if not file.filename or not file.filename.lower().endswith(".xlsx"):
                raise DomainError("仅支持 .xlsx 文件")
            content = file.file.read(excel.MAX_BYTES + 1)
            parsed = excel.parse_workbook(content)
            with db.transaction(path, rollback=dry_run) as c:
                counts = excel.import_workbook(c, ledger_id, parsed, hashlib.sha256(content).hexdigest())
            return {"dry_run": dry_run, "committed": not dry_run, "counts": counts}
        finally:
            file.file.close()

    app.include_router(read_api.router(path))
    app.include_router(asset_api.router(path, authorize))
    app.include_router(agent_api.router(path, authorize))
    app.include_router(shortcut_api.management_router(path, authorize))
    app.include_router(shortcut_api.shortcut_router(path))
    return app


def xlsx(content, filename):
    return Response(content, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


app = create_app()

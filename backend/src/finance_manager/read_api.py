"""独立于网页会话的 v1 JSON 查询入口。"""
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from . import db, read_access, service
from .models import DomainError, iso_date

DateOnly = Annotated[str, Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$",
                               json_schema_extra={"format": "date"}), AfterValidator(iso_date)]
Amount = Annotated[str, Field(pattern=r"^-?[0-9]+\.[0-9]{2}$")]


class ScopeQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start_date: DateOnly = Field(description="起始记账日，包含当天")
    end_date: DateOnly = Field(description="截止记账日，包含当天")
    ledger_id: list[Annotated[str, Field(min_length=1, max_length=80)]] | None = Field(
        default=None, description="可重复传入。省略时使用令牌的全部授权账本"
    )
    category_name: str | None = Field(default=None, min_length=1, max_length=100,
                                     description="按分类名精确匹配，区分大小写")


class EntriesQuery(ScopeQuery):
    limit: int = Field(default=50, ge=1, le=200)
    offset: int = Field(default=0, ge=0, le=2**63 - 1)


class LedgerItem(BaseModel):
    id: str
    name: str
    currency: str


class LedgerDirectory(BaseModel):
    ledgers: list[LedgerItem]


class SpendingFilter(BaseModel):
    start_date: DateOnly
    end_date: DateOnly
    category_name: str | None


class ScopedSpending(LedgerDirectory):
    filters: SpendingFilter


class SpendingTotal(BaseModel):
    gross_expense: Amount
    refunds: Amount
    net_expense: Amount


class SpendingMonth(SpendingTotal):
    month: str


class SpendingCategory(SpendingTotal):
    name: str


class CurrencySummary(BaseModel):
    currency: str
    ledger_ids: list[str]
    total: SpendingTotal
    months: list[SpendingMonth]
    categories: list[SpendingCategory]


class SpendingSummary(ScopedSpending):
    groups: list[CurrencySummary]


class SpendingEntry(BaseModel):
    id: str
    ledger_id: str
    date: DateOnly
    kind: Literal["expense", "refund"]
    category_id: str
    category_name: str
    amount: Amount
    currency: str
    refund_of_id: str | None


class SpendingEntries(ScopedSpending):
    total: int
    limit: int
    offset: int
    next_offset: int | None
    items: list[SpendingEntry]


class ReadError(BaseModel):
    detail: str


class ValidationIssue(BaseModel):
    loc: list[str | int]
    message: str


class InvalidQuery(BaseModel):
    detail: str | list[ValidationIssue]


bearer = HTTPBearer(
    auto_error=False, scheme_name="SpendingReadBearer",
    description="管理员本地签发的账本限定只读令牌。无需网页 Cookie 或 CSRF。",
)
Credential = Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]


def _authorized(c, request, credentials):
    token = credentials.credentials if credentials and len(request.headers.getlist("authorization")) == 1 else None
    return read_access.authorized_ledgers(c, token)


def _scope(c, request, credentials, query):
    allowed = _authorized(c, request, credentials)
    if query.start_date > query.end_date:
        raise DomainError("开始日期不可晚于结束日期")
    return service.select_books(allowed, query.ledger_id)


def _filters(query):
    return {"start_date": query.start_date, "end_date": query.end_date, "category_name": query.category_name}


def router(path):
    api = APIRouter(prefix=read_access.API_PREFIX, tags=["只读查询 v1"], responses={
        401: {"model": ReadError, "description": "只读令牌缺失、无效或失效",
              "headers": {"WWW-Authenticate": {"schema": {"type": "string", "enum": ["Bearer"]}}}},
        403: {"model": ReadError, "description": "Host 或来源不允许"},
        503: {"model": ReadError, "description": "数据库暂不可用"},
    })
    query_errors = {
        404: {"model": ReadError, "description": "请求包含不存在或未授权的账本"},
        422: {"model": InvalidQuery, "description": "查询参数或日期范围无效"},
    }

    @api.get("/ledgers", summary="列出令牌授权的账本", operation_id="list_readable_ledgers_v1")
    def ledgers(request: Request, credentials: Credential) -> LedgerDirectory:
        with db.reading(path) as c:
            return {"ledgers": [dict(book) for book in _authorized(c, request, credentials)]}

    @api.get("/spending/summary", summary="汇总授权账本的支出", operation_id="read_spending_summary_v1",
             responses=query_errors,
             description="按币种汇总总额、月份和同名分类。退款按自身记账日归属。")
    def summary(request: Request, credentials: Credential, query: Annotated[ScopeQuery, Query()]) -> SpendingSummary:
        with db.reading(path) as c:
            books = _scope(c, request, credentials, query)
            filters = _filters(query)
            return {"ledgers": [dict(book) for book in books], "filters": filters,
                    "groups": service.spending_summary(c, books, **filters)}

    @api.get("/spending/entries", summary="分页查阅授权账本的支出及退款", operation_id="list_spending_entries_v1",
             responses=query_errors,
             description="按记账日降序，再按账本 ID 和流水 ID 升序。使用 next_offset 继续翻页。")
    def entries(request: Request, credentials: Credential, query: Annotated[EntriesQuery, Query()]) -> SpendingEntries:
        with db.reading(path) as c:
            books = _scope(c, request, credentials, query)
            filters = _filters(query)
            return {"ledgers": [dict(book) for book in books], "filters": filters,
                    **service.spending_entries(c, books, **filters, limit=query.limit, offset=query.offset)}

    return api

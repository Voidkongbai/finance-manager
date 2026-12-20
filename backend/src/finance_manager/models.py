"""所有金额均为字符串；拒绝浮点、隐式舍入与不明确的日期。"""
import re
from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

MAX_CENTS = 99_999_999_999_999
CURRENCIES = {"CNY", "USD", "EUR", "GBP", "HKD", "SGD", "AUD", "CAD", "CHF", "NZD"}


class DomainError(Exception):
    def __init__(self, message: str, status: int = 422):
        self.message, self.status = message, status
        super().__init__(message)


def money(value: str, *, signed: bool = False, zero: bool = False) -> int:
    pattern = r"-?(0|[1-9][0-9]{0,11})(\.[0-9]{1,2})?" if signed else r"(0|[1-9][0-9]{0,11})(\.[0-9]{1,2})?"
    if not isinstance(value, str) or not re.fullmatch(pattern, value):
        raise ValueError("金额须为十进制字符串，最多两位小数及十二位整数")
    negative = value.startswith("-")
    parts = value.lstrip("-").split(".")
    cents = int(parts[0]) * 100 + int((parts[1] if len(parts) == 2 else "").ljust(2, "0"))
    if cents > MAX_CENTS or (cents == 0 and not zero):
        raise ValueError("金额须大于零且不超过 999999999999.99")
    return -cents if negative else cents


def display(cents: int) -> str:
    return f"{'-' if cents < 0 else ''}{abs(cents) // 100}.{abs(cents) % 100:02d}"


def safe_text(value: str) -> str:
    if any(not (c == "\n" or 0x20 <= ord(c) <= 0xD7FF or 0xE000 <= ord(c) <= 0xFFFD or 0x10000 <= ord(c) <= 0x10FFFF)
           or 0x7F <= ord(c) <= 0x9F for c in value):
        raise ValueError("文本不可包含控制字符或非法 XML 字符")
    if value.lstrip().startswith(("=", "+", "-", "@")):
        raise ValueError("文本不可用 =、+、-、@ 开头（Excel 安全限制）")
    return value


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class LedgerIn(Input):
    name: str = Field(min_length=1, max_length=100)
    currency: str = "CNY"

    _text = field_validator("name")(safe_text)

    @field_validator("currency")
    @classmethod
    def currency_allowed(cls, value):
        if value not in CURRENCIES:
            raise ValueError("仅支持 CNY/USD/EUR/GBP/HKD/SGD/AUD/CAD/CHF/NZD 两位小数币种")
        return value


class AssetBalance(BaseModel):
    id: str
    currency: str
    name: str
    type: Literal["cash", "bank", "credit", "other"]
    opening_balance: str
    balance: str
    origin_ledger_name: str
    origin_external_key: str


class AssetBalanceGroup(BaseModel):
    currency: str
    assets: str
    liabilities: str
    net_balance: str
    items: list[AssetBalance]


class GlobalBalances(BaseModel):
    as_of: date | None
    groups: list[AssetBalanceGroup]


class Keyed(Input):
    external_key: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}$")


class AccountIn(Keyed):
    name: str = Field(min_length=1, max_length=100)
    type: Literal["cash", "bank", "credit", "other"] = "bank"
    opening_balance: str = "0.00"
    _text = field_validator("name")(safe_text)

    @field_validator("opening_balance")
    @classmethod
    def opening_valid(cls, value):
        return display(money(value, signed=True, zero=True))


CategoryIcon = Literal[
    "tag",
    "food", "takeout", "breakfast", "lunch", "noodles", "rice", "hotpot", "bbq", "fastfood",
    "coffee", "drinks", "bakery", "dessert", "snacks", "fruit", "groceries", "condiment", "alcohol",
    "transport", "bus", "metro", "train", "flight", "taxi", "bike",
    "car", "fuel", "ev_charge", "parking", "toll", "travel", "hotel", "map",
    "home", "rent", "utilities", "water", "electric", "gas", "internet", "phone",
    "household", "furniture", "kitchen", "repairs", "cleaning", "express", "plant",
    "shopping", "cart", "clothing", "shoes", "bag", "jewelry", "glasses", "watch",
    "umbrella", "stationery", "toy", "secondhand",
    "technology", "desktop", "keyboard", "headphones", "camera", "tv",
    "charger", "storage", "speaker", "printer",
    "health", "hospital", "dental", "skincare", "bath", "beauty", "haircut",
    "fitness", "running", "sports", "camping",
    "love", "couple", "family", "baby", "pet", "gift", "red_packet", "flower", "party", "charity",
    "learning", "book", "course", "exam", "research", "software", "ai", "subscription",
    "entertainment", "gaming", "music", "karaoke", "tickets", "art",
    "salary", "bonus", "allowance", "reimbursement", "freelance", "investment",
    "dividend", "interest", "cashback", "refund", "insurance", "tax", "fine", "transfer", "balance",
]


class CategoryIconIn(Input):
    icon: CategoryIcon


class CategoryIn(Keyed):
    name: str = Field(min_length=1, max_length=100)
    kind: Literal["income", "expense"]
    icon: CategoryIcon | None = None
    _text = field_validator("name")(safe_text)


def iso_date(value: str) -> str:
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError("日期须为 YYYY-MM-DD")
    date.fromisoformat(value)
    return value


def iso_time(value: str | None) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("时间须为 HH:MM（24小时制）")
    cleaned = value.strip()
    if not cleaned:
        return None
    match = re.fullmatch(r"([01][0-9]|2[0-3]):([0-5][0-9])(?::([0-5][0-9]))?", cleaned)
    if not match:
        raise ValueError("时间须为 HH:MM（24小时制）")
    return f"{match.group(1)}:{match.group(2)}"


def positive_amount(value: str) -> str:
    return display(money(value))


class TransactionFields(Input):
    date: str
    occurred_time: str | None = Field(
        default=None,
        description="可选交易时间 HH:MM（24小时制；传入 HH:MM:SS 时自动精确到分钟）。",
    )
    amount: str
    source_account_id: str | None = Field(
        default=None, min_length=1, max_length=80, description="支出及收入退回可省略或传 null，转账和还款必填。",
    )
    destination_account_id: str | None = Field(
        default=None, min_length=1, max_length=80, description="收入及支出退款可省略或传 null，转账和还款必填。",
    )
    category_id: str | None = Field(default=None, min_length=1, max_length=80)
    memo: str = Field(default="", max_length=1000)
    _text = field_validator("memo")(safe_text)

    _amount = field_validator("amount")(positive_amount)
    _date = field_validator("date")(iso_date)
    _time = field_validator("occurred_time")(iso_time)


class TransactionIn(TransactionFields, Keyed):
    kind: Literal["income", "expense", "transfer", "repayment", "refund"]
    refund_of_id: str | None = Field(default=None, min_length=1, max_length=80)


class TransactionUpdate(TransactionFields):
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")


class RecurringBillDetails(Input):
    name: str = Field(min_length=1, max_length=100)
    amount: str
    account_id: str = Field(min_length=1, max_length=80)
    category_id: str = Field(min_length=1, max_length=80)
    _name = field_validator("name")(safe_text)
    _amount = field_validator("amount")(positive_amount)


RecurringIntervalUnit = Literal["day", "week", "month", "year"]
RecurringIntervalCount = Annotated[int, Field(ge=1, le=999)]


class RecurringBillIn(RecurringBillDetails, Keyed):
    first_due_date: str
    interval_unit: RecurringIntervalUnit = "month"
    interval_count: RecurringIntervalCount = 1
    _date = field_validator("first_due_date")(iso_date)


class RecurringBillUpdate(RecurringBillDetails):
    active: bool
    interval_unit: RecurringIntervalUnit | None = None
    interval_count: RecurringIntervalCount | None = None


class RecurringBillOut(RecurringBillIn):
    id: str
    ledger_id: str
    active: bool


class RecurringBillCreated(BaseModel):
    created: bool
    item: RecurringBillOut


class RecurringOccurrence(RecurringBillOut):
    frequency_locked: bool
    due_date: str | None
    status: Literal["paid", "pending", "paused", "void", "not_started", "not_due"]
    paid_date: str | None
    paid_amount: str | None
    transaction_id: str | None


class RecurringMonth(BaseModel):
    month: str
    items: list[RecurringOccurrence]


class RecurringEntryIn(Input):
    paid_date: str
    amount: str
    _date = field_validator("paid_date")(iso_date)
    _amount = field_validator("amount")(positive_amount)


class VoidIn(Input):
    reason: str = Field(min_length=1, max_length=500)
    _text = field_validator("reason")(safe_text)

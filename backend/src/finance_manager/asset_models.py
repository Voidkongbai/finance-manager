"""API types for the user-owned CNY inventory."""
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints, field_validator, model_validator

from .models import CategoryIcon, Input, MAX_CENTS, display, iso_date, money

AssetId = Annotated[str, StringConstraints(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]*$")]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Tag = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
Amount = Annotated[str, StringConstraints(pattern=r"^(0|[1-9][0-9]{0,11})(\.[0-9]{1,2})?$")]
Status = Literal["holding", "archived", "disposed"]


def amount(value: str) -> str:
    return display(money(value, zero=True))


class AssetFields(Input):
    name: Name
    category_id: AssetId = "other"
    location: str = Field("", max_length=200)
    emoji: str = Field("", max_length=16)
    unit_price: Amount
    quantity: int = Field(1, ge=1, le=1_000_000)
    purchase_date: str | None = None
    tags: list[Tag] = Field(default_factory=list, max_length=30)
    note: str = Field("", max_length=2000)

    _price = field_validator("unit_price")(amount)

    @field_validator("purchase_date")
    @classmethod
    def valid_purchase(cls, value):
        return iso_date(value) if value is not None else None

    @model_validator(mode="after")
    def check_cost(self):
        if money(self.unit_price, zero=True) * self.quantity > MAX_CENTS:
            raise ValueError("购入总成本不能超过 CNY 999999999999.99")
        return self


class AssetCreate(AssetFields):
    id: AssetId


class AssetUpdate(AssetFields):
    revision: int = Field(ge=1)


class AssetStatus(Input):
    revision: int = Field(ge=1)
    status: Status


class ValuationCreate(Input):
    id: AssetId
    date: str
    amount: Amount
    note: str = Field("", max_length=2000)

    _date = field_validator("date")(iso_date)
    _amount = field_validator("amount")(amount)


class AssetCategoryFields(Input):
    name: Name
    icon: CategoryIcon = "tag"


class AssetCategory(AssetCategoryFields):
    id: AssetId


class Valuation(ValuationCreate):
    created_at: str


class Depreciation(BaseModel):
    amount: str
    percent: str | None
    days: int
    daily_loss: str | None


class AssetItem(AssetFields):
    id: AssetId
    purchase_date: str
    status: Status
    status_date: str | None
    revision: int
    created_at: str
    updated_at: str
    cost: str
    holding_days: int
    daily_cost: str
    latest_valuation: Valuation | None
    depreciation: Depreciation | None


class AssetEvent(BaseModel):
    id: int
    action: str
    detail: dict
    created_at: str


class AssetDetail(AssetItem):
    valuations: list[Valuation]
    history: list[AssetEvent]


class CategorySummary(BaseModel):
    category_id: AssetId
    records: int
    quantity: int
    cost: str
    appraised_value: str | None
    unappraised: int


class AssetSummary(BaseModel):
    records: int
    quantity: int
    cost: str
    appraised_value: str | None
    unappraised: int
    daily_sum: str
    daily_weighted: str
    by_category: list[CategorySummary]


class AssetInventory(BaseModel):
    currency: Literal["CNY"] = "CNY"
    as_of: str
    categories: list[AssetCategory]
    items: list[AssetItem]
    summary: AssetSummary


class ImportResult(BaseModel):
    added_items: int
    skipped_items: int
    added_categories: int
    skipped_images: int

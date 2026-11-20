"""Session-authenticated API for personal physical assets."""
from fastapi import APIRouter, Depends, File, Request, UploadFile
from fastapi.responses import JSONResponse

from . import asset_backup, assets, db
from .asset_models import (
    AssetCategory, AssetCategoryFields, AssetCreate, AssetDetail, AssetId, AssetInventory,
    AssetStatus, AssetUpdate, ImportResult, ValuationCreate,
)


def router(path, authorize):
    api = APIRouter(prefix="/api/assets", tags=["实物资产"], dependencies=[Depends(authorize)])

    @api.get("")
    def physical_assets(request: Request) -> AssetInventory:
        """返回当前用户的物件与持有中的实物汇总，币种为 CNY。"""
        with db.reading(path) as c:
            return assets.inventory(c, request.state.user["id"], assets.today())

    @api.post("/items", status_code=201)
    def add_asset(request: Request, data: AssetCreate) -> AssetDetail:
        owner, day = request.state.user["id"], assets.today()
        with db.transaction(path) as c:
            row = assets.create_item(c, owner, data, day)
            return assets.detail(c, owner, row, day)

    @api.get("/items/{key}")
    def asset_detail(request: Request, key: AssetId) -> AssetDetail:
        owner = request.state.user["id"]
        with db.reading(path) as c:
            return assets.detail(c, owner, assets.item(c, owner, key), assets.today())

    @api.put("/items/{key}")
    def edit_asset(request: Request, key: AssetId, data: AssetUpdate) -> AssetDetail:
        owner, day = request.state.user["id"], assets.today()
        with db.transaction(path) as c:
            row = assets.update_item(c, owner, key, data, day)
            return assets.detail(c, owner, row, day)

    @api.put("/items/{key}/status")
    def change_asset_status(request: Request, key: AssetId, data: AssetStatus) -> AssetDetail:
        owner, day = request.state.user["id"], assets.today()
        with db.transaction(path) as c:
            row = assets.change_status(c, owner, key, data, day)
            return assets.detail(c, owner, row, day)

    @api.post("/items/{key}/valuations", status_code=201)
    def add_asset_valuation(request: Request, key: AssetId, data: ValuationCreate) -> AssetDetail:
        owner, day = request.state.user["id"], assets.today()
        with db.transaction(path) as c:
            row = assets.add_valuation(c, owner, key, data, day)
            return assets.detail(c, owner, row, day)

    @api.post("/categories", status_code=201)
    def add_asset_category(request: Request, data: AssetCategory) -> AssetCategory:
        with db.transaction(path) as c:
            return assets.add_category(c, request.state.user["id"], data)

    @api.put("/categories/{key}")
    def edit_asset_category(request: Request, key: AssetId, data: AssetCategoryFields) -> AssetCategory:
        with db.transaction(path) as c:
            return assets.update_category(c, request.state.user["id"], key, data)

    @api.delete("/categories/{key}")
    def delete_asset_category(request: Request, key: AssetId) -> dict[str, bool]:
        with db.transaction(path) as c:
            assets.remove_category(c, request.state.user["id"], key)
            return {"ok": True}

    @api.get("/backup/export", response_class=JSONResponse)
    def export_asset_backup(request: Request):
        """下载与物件簿基础字段兼容的实物资产 JSON。"""
        with db.reading(path) as c:
            data = asset_backup.export(c, request.state.user["id"])
        return JSONResponse(data, headers={"Content-Disposition": 'attachment; filename="physical-assets.json"'})

    @api.post("/backup/import")
    def import_asset_backup(request: Request, file: UploadFile = File(...)) -> ImportResult:
        """合并本账号的实物资产备份。同 ID 物件保留本机版本，异常时整份回滚。"""
        try:
            parsed = asset_backup.parse(file.file.read(asset_backup.MAX_BYTES + 1))
        finally:
            file.file.close()
        with db.transaction(path) as c:
            return asset_backup.merge(c, request.state.user["id"], parsed, assets.today())

    return api

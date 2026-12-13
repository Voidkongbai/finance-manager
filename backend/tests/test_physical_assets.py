"""End-to-end regression coverage for personal physical assets."""
import json
import secrets
import sqlite3
from contextlib import closing

from fastapi.testclient import TestClient

from finance_manager import assets, db, security
from finance_manager.api import create_app
from conftest import post, sign_in, tx

ROOT = "/api/assets"
ORIGIN = "http://localhost:8000"


def create(path):
    return TestClient(create_app(path, mode="development", public_origin=ORIGIN), base_url=ORIGIN)


def import_backup(client, backup):
    return client.post(ROOT + "/backup/import", files={
        "file": ("inventory.json", json.dumps(backup, ensure_ascii=False), "application/json"),
    })


def test_inventory_cost_valuation_status_and_user_isolation(client, book, monkeypatch):
    monkeypatch.setattr(assets, "today", lambda: "2026-01-31")
    assert tx(client, book).status_code == 200
    balance = client.get("/api/balances").json()
    stats = client.get("/api/statistics").json()
    assert client.post(ROOT + "/items", json={}, headers={"X-CSRF-Token": "invalid"}).status_code == 403

    camera = {"id": "camera", "name": "合成相机", "category_id": "digital", "unit_price": "30.00",
              "quantity": 2, "purchase_date": "2026-01-01", "tags": ["镜头"]}
    created = post(client, ROOT + "/items", camera)
    assert created["cost"] == "60.00" and created["holding_days"] == 30 and created["daily_cost"] == "2.00"
    assert created["latest_valuation"] is None
    assert post(client, ROOT + "/items", camera)["revision"] == created["revision"]
    zero = post(client, ROOT + "/items", {"id": "zero", "name": "合成赠品", "unit_price": "0"})
    assert zero["purchase_date"] == "2026-01-31" and zero["holding_days"] == 1 and zero["daily_cost"] == "0.00"
    zero_value = post(client, ROOT + "/items/zero/valuations", {"id": "value", "date": "2026-01-31", "amount": "5"})
    assert zero_value["depreciation"] == {"amount": "-5.00", "percent": None, "days": 0, "daily_loss": None}
    assert client.get(ROOT).json()["summary"]["daily_weighted"] == "2.95"

    route = ROOT + "/items/camera"
    value = {"id": "recent", "date": "2026-01-21", "amount": "40.00"}
    post(client, route + "/valuations", value)
    valued = post(client, route + "/valuations", {"id": "older", "date": "2026-01-11", "amount": "75.00"})
    assert valued["latest_valuation"]["id"] == "recent" and len(valued["valuations"]) == 2
    assert valued["depreciation"] == {"amount": "20.00", "percent": "33.33", "days": 20, "daily_loss": "1.00"}
    assert len(post(client, route + "/valuations", value)["valuations"]) == 2

    fields = {k: v for k, v in camera.items() if k != "id"} | {"name": "改名相机", "unit_price": "15.00"}
    assert client.put(route, json=fields | {"revision": 1}).status_code == 409
    edited = client.put(route, json=fields | {"revision": valued["revision"]})
    assert edited.status_code == 200 and edited.json()["daily_cost"] == "1.00"
    assert edited.json()["depreciation"]["daily_loss"] == "-0.50"
    disposed = client.put(route + "/status", json={"revision": edited.json()["revision"], "status": "disposed"}).json()
    assert disposed["status_date"] == "2026-01-31"
    monkeypatch.setattr(assets, "today", lambda: "2026-02-10")
    assert client.get(route).json()["holding_days"] == 30
    assert client.get(ROOT).json()["summary"]["records"] == 1
    assert disposed["history"][0]["detail"] == {"before": "holding", "after": "disposed", "date": "2026-01-31", "status_date": "2026-01-31"}
    assert client.get("/api/balances").json() == balance and client.get("/api/statistics").json() == stats

    password = secrets.token_urlsafe(24)
    security.create_user(client.database_path, "second-owner", password)
    with create(client.database_path) as second:
        assert second.get(ROOT).status_code == 401
        sign_in(second, "second-owner", password)
        assert second.get(ROOT).json()["items"] == []
        assert second.get(route).status_code == 404
        assert second.put(route, json=fields | {"revision": disposed["revision"]}).status_code == 404
        post(second, ROOT + "/items", camera | {"name": "另一账号的物件"})
        assert second.get(route).json()["name"] == "另一账号的物件"
        assert client.get(route).json()["name"] == "改名相机"
        assert second.get(ROOT + "/backup/export").json()["items"][0]["valuations"] == []


def test_backup_roundtrip_category_deletion_and_atomic_import(client, monkeypatch):
    monkeypatch.setattr(assets, "today", lambda: "2026-01-31")
    legacy = {"version": 2, "categories": [{"id": "custom", "name": "自定义"}], "items": [
        {"id": "one", "category": "custom", "name": "合成设备", "price": 12.31, "quantity": 2,
         "purchaseDate": "2026-01-21", "imageAssetId": "unavailable"},
    ]}
    first = import_backup(client, legacy)
    assert first.status_code == 200 and first.json() == {
        "added_items": 1, "added_categories": 1, "skipped_items": 0, "skipped_images": 1,
    }
    assert import_backup(client, legacy).json()["skipped_items"] == 1
    assert client.get(ROOT + "/items/one").json()["daily_cost"] == "2.46"
    invalid = {"categories": [{"id": "transient", "name": "临时"}], "items": [
        {"id": "new", "name": "不会保留", "price": 10},
        {"id": "invalid", "name": "金额精度超限", "price": 0.001},
    ]}
    assert import_backup(client, invalid).status_code == 422
    assert client.get(ROOT + "/items/new").status_code == 404
    assert "transient" not in {category["id"] for category in client.get(ROOT).json()["categories"]}
    assert client.delete(ROOT + "/categories/other").status_code == 422
    assert client.delete(ROOT + "/categories/custom").status_code == 200
    assert client.get(ROOT + "/items/one").json()["category_id"] == "other"
    assert client.put(ROOT + "/categories/digital", json={"name": "摄影电子", "icon": "phone"}).status_code == 200
    value = post(client, ROOT + "/items/one/valuations", {"id": "v", "date": "2026-01-22", "amount": "12"})
    assert client.put(ROOT + "/items/one/status", json={"revision": value["revision"], "status": "archived"}).status_code == 200
    snapshot = client.get(ROOT + "/backup/export").json()

    password = secrets.token_urlsafe(24)
    security.create_user(client.database_path, "restore-owner", password)
    with create(client.database_path) as second:
        sign_in(second, "restore-owner", password)
        restored = import_backup(second, snapshot)
        assert restored.status_code == 200 and restored.json()["added_items"] == 1
        copy = second.get(ROOT + "/backup/export").json()
        assert copy["items"] == snapshot["items"] and copy["categories"] == snapshot["categories"]


def test_v7_upgrade_keeps_original_session_history_and_balances(tmp_path, monkeypatch):
    path = str(tmp_path / "legacy.sqlite3")
    with monkeypatch.context() as legacy:
        legacy.setattr(db, "SCHEMA_VERSION", 7)
        legacy.setattr(db, "MIGRATIONS", db.MIGRATIONS[:7])
        with create(path) as old:
            password = secrets.token_urlsafe(24)
            security.create_user(path, "legacy-owner", password)
            sign_in(old, "legacy-owner", password)
            ledger = post(old, "/api/ledgers", {"name": "历史账本"})
            root = f"/api/ledgers/{ledger['id']}"
            account = post(old, root + "/accounts", {
                "external_key": "history", "name": "历史资金", "opening_balance": "20.00",
            })["item"]
            category = post(old, root + "/categories", {
                "external_key": "history", "name": "历史支出", "kind": "expense",
            })["item"]
            assert tx(old, {"root": root, "bank": account["id"], "expense": category["id"]}).status_code == 200
            paths = ["/api/auth/session", "/api/ledgers", "/api/balances", "/api/statistics",
                     root + "/transactions", root + "/audit"]
            before = {url: old.get(url).json() for url in paths}
            cookies = old.cookies
    with create(path) as upgraded:
        upgraded.cookies.update(cookies)
        assert upgraded.get("/health").json()["schema_version"] == db.SCHEMA_VERSION
        assert {url: upgraded.get(url).json() for url in before} == before
        assert upgraded.get(ROOT).json()["items"] == []
    backup, = tmp_path.glob("pre-migrate-*.sqlite3")
    with closing(sqlite3.connect(backup)) as saved, db.reading(path) as upgraded:
        assert saved.execute("PRAGMA user_version").fetchone()[0] == 7
        assert upgraded.execute("PRAGMA foreign_key_check").fetchall() == []
        for table in ("ledgers", "users", "auth_sessions", "accounts", "account_links",
                      "shared_accounts", "categories", "transactions", "audit_events"):
            assert saved.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall() == [
                tuple(row) for row in upgraded.execute(f"SELECT * FROM {table} ORDER BY rowid")
            ]

from contextlib import closing
import json
import secrets
import subprocess
import sys

import pytest

from conftest import post, sign_in, tx
from finance_manager import account_migration, accounts, admin, db, excel, read_access, security, service
from finance_manager.models import AccountIn, DomainError, LedgerIn


def _book(client, name, currency="CNY"):
    return "/api/ledgers/" + post(client, "/api/ledgers", {"name": name, "currency": currency})["id"]


def _items(client, **params):
    response = client.get("/api/balances", params=params)
    assert response.status_code == 200
    return response.json()["groups"]


def test_shared_balance_flows_filter_recurring_and_permissions(client, book, tmp_path):
    root = _book(client, "第二本")
    second = {**book, "root": root}
    second["expense"] = post(client, root + "/categories", {"external_key": "food", "name": "餐饮", "kind": "expense"})["item"]["id"]
    starting_ids = {item["shared_account_id"] for item in client.get(root + "/accounts").json()}
    assert starting_ids == {book["bank"], book["cash"], book["card"]}
    extra = post(client, root + "/accounts", {"external_key": "other", "name": "另一账户", "type": "other"})["item"]
    assert extra["shared_account_id"] in {item["shared_account_id"] for item in client.get(book["root"] + "/accounts").json()}

    assert tx(client, book, "expense-a", amount="50").status_code == 200
    expense = tx(client, second, "expense-b", amount="20", source_account_id=book["card"]).json()["item"]
    assert expense["source_account_id"] != book["card"]
    assert not tx(client, second, "expense-b", amount="20", source_account_id=book["card"]).json()["created"]
    assert client.get(root + "/transactions", params={"account_id": book["card"]}).json()["total"] == 1
    assert client.get(root + "/transactions", params={"account_id": expense["source_account_id"]}).json()["total"] == 1
    assert client.get(book["root"] + "/transactions", params={"account_id": book["card"]}).json()["total"] == 0
    assert tx(client, second, "repay", "repayment", "100", date="2026-01-11").status_code == 200
    assert tx(client, second, "transfer", "transfer", "60", date="2026-01-11").status_code == 200
    assert tx(client, second, "self", "transfer", "1", source_account_id=book["card"],
              destination_account_id=expense["source_account_id"]).status_code == 422
    assert tx(client, second, "refund", "refund", "5", refund_of_id=expense["id"], date="2026-01-12").status_code == 200
    voided = tx(client, second, "voided", amount="8").json()["item"]
    post(client, root + f'/transactions/{voided["id"]}/void', {"reason": "合成作废"})
    assert tx(client, book, "future", amount="40", date="2027-01-10").status_code == 200

    group, = _items(client, as_of="2026-01-12")
    assert group["currency"] == "CNY"
    assert (group["assets"], group["liabilities"], group["net_balance"]) == ("855.00", "120.00", "735.00")
    balances = {row["id"]: row["balance"] for row in group["items"]}
    assert balances == {book["bank"]: "790.00", book["card"]: "-120.00", book["cash"]: "65.00", extra["id"]: "0.00"}
    assert _items(client, as_of="2026-01-09")[0]["net_balance"] == "800.00"
    assert _items(client)[0]["net_balance"] == "695.00"
    assert client.get(root + "/statistics").json()["total"]["net_expense"] == "15.00"
    assert client.get(book["root"] + "/statistics").json()["total"]["net_expense"] == "90.00"

    bill = post(client, root + "/recurring-bills", {
        "external_key": "bill", "name": "合成计划", "first_due_date": "2026-02-15",
        "amount": "4.00", "account_id": book["bank"], "category_id": second["expense"],
    })
    bill_id = bill["item"]["id"]
    assert post(client, root + f"/recurring-bills/{bill_id}/entries/2026-02-15", {
        "paid_date": "2026-02-15", "amount": "4.00",
    })["created"]
    assert _items(client)[0]["net_balance"] == "691.00"

    usd = _book(client, "美元账本", "USD")
    assert client.get(usd + "/accounts").json() == []
    assert tx(client, {**book, "root": usd}, "cross-currency").status_code == 422
    post(client, usd + "/accounts", {"external_key": "bank", "name": "银行", "opening_balance": "20.00"})
    assert [(row["currency"], row["net_balance"]) for row in _items(client)] == [("CNY", "691.00"), ("USD", "20.00")]

    token_path = tmp_path / "read-token"
    read_access.issue(client.database_path, "fixture-user", [book["ledger"]["id"]], 1, str(token_path))
    bearer = {"Authorization": f"Bearer {token_path.read_text().strip()}"}
    client.cookies.clear()
    summary = client.get("/api/v1/spending/summary", headers=bearer, params={
        "start_date": "2026-01-01", "end_date": "2026-01-31",
    })
    assert summary.status_code == 200
    assert summary.json()["groups"][0]["total"]["net_expense"] == "50.00"
    assert client.get("/api/balances", headers=bearer).status_code == 401
    assert client.get(book["root"] + "/accounts", headers=bearer).status_code == 401

    password = secrets.token_urlsafe(24)
    security.create_user(client.database_path, "second-user", password)
    sign_in(client, "second-user", password)
    assert _items(client) == []
    own = _book(client, "独立账本")
    assert client.get(own + "/accounts").json() == []
    assert client.get(root + "/accounts").status_code == 404
    assert tx(client, {**book, "root": own}, "cross-owner").status_code == 422


@pytest.mark.parametrize("version", [1, 2, 3, 4, 5])
def test_schema_migration_preserves_unclaimed_account(version, tmp_path):
    path = str(tmp_path / "legacy.db")
    with closing(db.connect(path)) as c:
        c.executescript("".join(db.MIGRATIONS[:version]))
        c.execute("INSERT INTO ledgers(id,name,currency,created_at) VALUES('legacy','历史账本','CNY','2026-01-01')")
        c.execute("INSERT INTO accounts VALUES('old','legacy','old-key','未指定账户','other',125)")
    db.initialize(path)
    backup, = tmp_path.glob("pre-migrate-*.sqlite3")
    with db.reading(str(backup)) as c:
        assert c.execute("PRAGMA user_version").fetchone()[0] == version
    owner = security.create_user(path, "new-owner", secrets.token_urlsafe(24))
    with db.reading(path) as c:
        assert c.execute("PRAGMA foreign_key_check").fetchall() == []
        assert accounts.balance_groups(c, owner, None)["groups"] == []
        assert accounts.list_for_ledger(c, "legacy")[0]["id"] == "old"
    security.claim_ledger(path, "legacy", "new-owner")
    with db.reading(path) as c:
        assert accounts.balance_groups(c, owner, None)["groups"][0]["net_balance"] == "1.25"
        assert accounts.list_for_ledger(c, "legacy")[0]["external_key"] == "old-key"


def test_explicit_merge_preview_backup_legacy_replay_and_conflicts(client, book, tmp_path):
    path = client.database_path
    second = _book(client, "合成账本二")
    third = _book(client, "合成美元账本", "USD")
    base = book["root"]
    scope = "fixture-user"

    def add(root, key, name, kind="bank", opening="0"):
        return post(client, root + "/accounts", {
            "external_key": key, "name": name, "type": kind, "opening_balance": opening,
        })["item"]["id"]

    # All records are treated as independent, even when every label matches.
    a = add(base, "a", "合成待核实")
    b = add(second, "b", "合成待核实")
    usd = add(third, "usd", "合成待核实")
    same_book = add(base, "collision", "合成待核实")
    different_type = add(second, "cash-alias", "银行", "cash")
    nonzero = add(second, "cash-different", "现金", "cash", "1")
    category = post(client, second + "/categories", {"external_key": "food", "name": "餐饮", "kind": "expense"})["item"]["id"]
    original = tx(client, {**book, "root": second, "expense": category, "bank": b}, "before-merge").json()["item"]
    for ids in ([a, usd], [a, same_book], [book["bank"], different_type], [book["cash"], nonzero], [a, "missing"]):
        with pytest.raises(ValueError):
            account_migration.merge(path, scope, [ids])
    with db.reading(path) as c:
        inventory = account_migration.plan(c, scope)
        assert any(group["reason"] == "含同一本账本的多个引用" for group in inventory["kept_groups"])
    mapping = tmp_path / "mapping.json"
    mapping.write_text(json.dumps([[a, b]]))

    def command(*args):
        result = subprocess.run([sys.executable, "-m", "finance_manager.admin", "--database", path, *args],
                                capture_output=True, text=True, check=True)
        return json.loads(result.stdout)

    before = _items(client)
    assert command("shared-accounts-merge", scope, str(mapping), "--dry-run") == {
        "dry_run": True, "groups": [[a, b]], "backup": None,
    }
    assert _items(client) == before
    result = command("shared-accounts-merge", scope, str(mapping))
    assert result["groups"] == [[a, b]]
    with db.reading(result["backup"]) as c:
        assert accounts.balance_groups(c, client.user_id, None)["groups"] == before
    assert not command("shared-accounts-merge", scope, str(mapping))["groups"]
    assert client.get(second + "/transactions", params={"account_id": a}).json()["items"] == [original]
    assert client.get(second + "/transactions", params={"account_id": b}).json()["items"] == [original]
    replay = tx(client, {**book, "root": second, "expense": category, "bank": a}, "before-merge").json()
    assert replay == {"item": original, "created": False}
    maybe = {item["id"]: item for item in _items(client)[0]["items"]}
    assert maybe[a]["balance"] == "-10.00"
    assert b not in maybe
    assert same_book in maybe
    with db.reading(path) as c:
        assert c.execute("PRAGMA foreign_key_check").fetchall() == []
        assert c.execute("SELECT COUNT(*) FROM audit_events WHERE action='account.merge.offline'").fetchone()[0] == 2
    rollback_copy = str(tmp_path / "rollback-copy.sqlite3")
    admin.restore(rollback_copy, result["backup"])
    with db.reading(rollback_copy) as c:
        assert accounts.balance_groups(c, client.user_id, None)["groups"] == before


def test_excel_shared_identity_preserved_in_fresh_database_and_conflicts(client, book, tmp_path):
    root = _book(client, "合成来源第二本")
    category = post(client, root + "/categories", {"external_key": "food", "name": "餐饮", "kind": "expense"})["item"]["id"]
    assert tx(client, {**book, "root": root, "expense": category}, "second-book", amount="12").status_code == 200
    workbooks = [excel.parse_workbook(client.get(source + "/excel/export").content) for source in (root, book["root"])]
    path = str(tmp_path / "target.sqlite3")
    db.initialize(path)
    owner = security.create_user(path, "target-user", secrets.token_urlsafe(24))
    with db.transaction(path) as c:
        roots = [service.create_ledger(c, LedgerIn(name=f"导入账本 {i}"), owner)["id"] for i in range(2)]
        for ledger_id, workbook in zip(roots, workbooks):
            assert excel.import_workbook(c, ledger_id, workbook)["accounts"]["inserted"] > 0
            assert excel.import_workbook(c, ledger_id, workbook)["accounts"]["inserted"] == 0
        group, = accounts.balance_groups(c, owner, None)["groups"]
        assert group["net_balance"] == "788.00"
        assert len(group["items"]) == 3
        conflict = service.create_ledger(c, LedgerIn(name="独立同名账户"), owner)["id"]
        service.create_account(c, conflict, AccountIn(external_key="bank", name="银行", opening_balance="1000"))
        with pytest.raises(DomainError, match="Excel 导入失败"):
            excel.import_workbook(c, conflict, workbooks[1])
        assert len(accounts.balance_groups(c, owner, None)["groups"][0]["items"]) == 4


def test_v5_two_books_merge_six_confirmed_groups_preserves_3187_rows(tmp_path):
    path = str(tmp_path / "two-books.sqlite3")
    with closing(db.connect(path)) as c:
        c.executescript("".join(db.MIGRATIONS[:5]))
    owner = security.create_user(path, "legacy-owner", secrets.token_urlsafe(24))
    sizes = {"book-a": 2971, "book-b": 216}
    with db.transaction(path) as c:
        for ledger_id, size in sizes.items():
            c.execute("INSERT INTO ledgers VALUES(?,?,'CNY','2026-01-01',?)", (ledger_id, ledger_id, owner))
            for index in range(8):
                account_id = f"{ledger_id}-{index}"
                name = f"合成同名账户 {index}" if index < 6 else "未指定账户" if index == 6 else f"{ledger_id} 独立账户"
                c.execute("INSERT INTO accounts VALUES(?,?,?,?,'bank',0)", (account_id, ledger_id, account_id + "-key", name))
            c.execute("INSERT INTO categories VALUES(?,?,'food','合成分类','expense','tag')", (ledger_id, ledger_id))
            c.executemany("""
                INSERT INTO transactions(id,ledger_id,external_key,kind,date,amount_cents,
                    source_account_id,category_id,fingerprint,created_at)
                VALUES(?,?,?,'expense','2026-01-01',100,?,?,'v5-fixture','2026-01-01')
            """, [(f"{ledger_id}-tx-{i}", ledger_id, str(i), f"{ledger_id}-0", ledger_id) for i in range(size)])
    db.initialize(path)
    with db.reading(path) as c:
        inventory = account_migration.plan(c, "legacy-owner")
        assert len(inventory["accounts"]) == 16
        assert len(inventory["candidate_groups"]) == 6
        assert any(group["reason"] == "账本占位须单独保留" for group in inventory["kept_groups"])
    mappings = [[f"book-a-{i}", f"book-b-{i}"] for i in range(6)]
    result = account_migration.merge(path, "legacy-owner", mappings)
    assert result["groups"] == mappings
    with db.reading(path) as c:
        assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert c.execute("PRAGMA foreign_key_check").fetchall() == []
        group, = accounts.balance_groups(c, owner, None)["groups"]
        assert len(group["items"]) == 10
        assert group["net_balance"] == "-3187.00"
        for ledger_id, size in sizes.items():
            assert service.list_transactions(c, ledger_id, account_id="book-a-0")["total"] == size
            assert c.execute("SELECT COUNT(*) FROM accounts WHERE ledger_id=?", (ledger_id,)).fetchone()[0] == 8

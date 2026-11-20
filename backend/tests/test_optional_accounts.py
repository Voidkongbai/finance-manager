from contextlib import closing
import json
import secrets
import subprocess
import sys

import pytest

from conftest import post, tx
from finance_manager import account_migration, accounts, admin, db, excel, read_access, security, service
from finance_manager.models import LedgerIn


def test_unassigned_transactions_have_statistics_and_no_account_movements(client, book, tmp_path):
    root = book["root"]
    balances = client.get("/api/balances").json()
    base = {"date": "2026-01-10", "amount": "10.00"}
    expense = post(client, root + "/transactions", {
        **base, "external_key": "no-account", "kind": "expense", "category_id": book["expense"],
    })["item"]
    income = tx(client, book, "income", "income", "20", destination_account_id=None).json()["item"]
    refund = tx(client, book, "refund", "refund", "4", refund_of_id=expense["id"],
                destination_account_id=None).json()["item"]
    assert all(row["source_account_id"] is None and row["destination_account_id"] is None
               for row in (expense, income, refund))
    assert refund["category_id"] == expense["category_id"]
    assert client.get("/api/balances").json() == balances
    assert client.get(root + "/statistics").json()["total"] == {
        "income": "20.00", "gross_expense": "10.00", "refunds": "4.00",
        "net_expense": "6.00", "net_income": "14.00",
    }
    assert not tx(client, book, "no-account", source_account_id=None).json()["created"]
    for kind in ("transfer", "repayment"):
        assert tx(client, book, kind, kind, destination_account_id=None).status_code == 422
        assert tx(client, book, kind, kind, source_account_id=None).status_code == 422
    assert tx(client, book, "missing-class", source_account_id=None, category_id=None).status_code == 422
    assert tx(client, book, "wrong-side", source_account_id=None, destination_account_id=book["cash"]).status_code == 422
    assert tx(client, book, "missing-original", "refund", destination_account_id=None).status_code == 422
    assert tx(client, book, "over", "refund", "6.01", refund_of_id=expense["id"],
              destination_account_id=None).status_code == 409

    token_path = tmp_path / "restricted-token"
    read_access.issue(client.database_path, "fixture-user", [book["ledger"]["id"]], 1, str(token_path))
    result = client.get("/api/v1/spending/summary", headers={"Authorization": f"Bearer {token_path.read_text().strip()}"},
                        params={"start_date": "2026-01-01", "end_date": "2026-01-31"})
    assert result.json()["groups"][0]["total"] == {"gross_expense": "10.00", "refunds": "4.00", "net_expense": "6.00"}


def test_archive_cli_history_permissions_and_excel_roundtrip(client, book, tmp_path):
    path, root = client.database_path, book["root"]
    archived = post(client, root + "/accounts", {"external_key": "gold", "name": "合成黄金"})["item"]["id"]
    blocked = post(client, root + "/accounts", {"external_key": "plan", "name": "合成扣款"})["item"]["id"]
    second = post(client, "/api/ledgers", {"name": "第二本"})["id"]
    second_root = f"/api/ledgers/{second}"
    second_book = {**book, "root": second_root}
    transfer = tx(client, second_book, "transfer", "transfer", "50", destination_account_id=archived).json()["item"]
    expense = tx(client, book, "expense", source_account_id=archived).json()["item"]
    refund = tx(client, book, "refund", "refund", "2", refund_of_id=expense["id"],
                destination_account_id=archived).json()["item"]
    unassigned = tx(client, book, "unassigned", source_account_id=None).json()["item"]
    bill = {
        "external_key": "bill", "name": "测试扣款", "first_due_date": "2026-01-10",
        "amount": "10.00", "account_id": blocked, "category_id": book["expense"],
    }
    post(client, root + "/recurring-bills", bill)
    before = client.get("/api/balances").json()["groups"][0]
    before_stats = client.get("/api/statistics").json()
    legacy_export = excel.parse_workbook(client.get(root + "/excel/export").content)
    backup = tmp_path / "before-archive.sqlite3"

    def command(*args):
        return subprocess.run(
            [sys.executable, "-m", "finance_manager.admin", "--database", path, "shared-accounts-archive",
             *args], capture_output=True, text=True,
        )

    selection = ("fixture-user", "--account-id", archived)
    dry_run = json.loads(command(*selection, "--dry-run").stdout)
    assert dry_run["backup"] is None
    assert dry_run["accounts"][0]["transactions_by_kind"] == {"expense": 1, "refund": 1, "transfer": 1}
    assert dry_run["accounts"][0]["recurring_bills"] == 0
    assert client.get("/api/balances").json()["groups"][0] == before
    security.create_user(path, "other-owner", secrets.token_urlsafe(24))
    assert command("other-owner", "--account-id", archived).returncode != 0
    assert command(*selection, "--account-id", blocked, "--backup", str(backup)).returncode != 0
    assert not backup.exists()
    expected = json.loads(command(*selection, "--backup", str(backup)).stdout)
    assert expected["backup"] == str(backup)
    assert expected["accounts"][0]["archived_at"]
    repeated = json.loads(command(*selection, "--backup", str(backup)).stdout)
    assert repeated == {**expected, "backup": None}
    admin.validate(str(backup))
    with db.reading(str(backup)) as c:
        assert accounts.balance_groups(c, client.user_id, None)["groups"] == [before]
    with db.reading(path) as c:
        assert c.execute("PRAGMA foreign_key_check").fetchall() == []
        assert c.execute("SELECT COUNT(*) FROM audit_events WHERE action='account.archive.offline'").fetchone()[0] == 2

    for url in (root, second_root):
        assert archived not in {item["shared_account_id"] for item in client.get(url + "/accounts").json()}
        assert archived not in {item["shared_account_id"] for item in client.get(url + "/balances").json()["items"]}
    after = client.get("/api/balances").json()["groups"][0]
    assert after["items"] == [item for item in before["items"] if item["id"] != archived]
    assert (before["net_balance"], after["net_balance"]) == ("792.00", "750.00")
    assert client.get("/api/statistics").json() == before_stats
    detail = client.get(second_root + "/transactions/" + transfer["id"]).json()
    assert len(detail["revision"]) == 64
    list_item = {key: value for key, value in detail.items() if key != "revision"}
    assert list_item == {**transfer, "destination_account_archived_name": "合成黄金"}
    assert client.get(second_root + "/transactions", params={"account_id": archived}).json()["items"] == [list_item]
    amended = client.put(second_root + "/transactions/" + transfer["id"], json={
        **{field: detail[field] for field in ("revision", "date", "amount",
                                             "source_account_id", "destination_account_id")},
        "memo": "共享账户历史更正",
    })
    assert amended.status_code == 200, amended.text
    assert amended.json()["destination_account_id"] == detail["destination_account_id"]
    assert amended.json()["destination_account_archived_name"] == "合成黄金"
    assert tx(client, second_book, "new", "transfer", destination_account_id=transfer["destination_account_id"]).status_code == 422
    assert tx(client, book, "new", source_account_id=archived).status_code == 422
    assert tx(client, book, "new", "refund", "1", refund_of_id=expense["id"],
              destination_account_id=archived).status_code == 422
    assert not tx(client, book, "expense", source_account_id=archived).json()["created"]
    assert client.post(root + "/recurring-bills", json={**bill, "external_key": "bad", "account_id": archived}).status_code == 422
    assert client.post(root + "/recurring-bills", json={**bill, "external_key": "blank", "account_id": None}).status_code == 422
    assert post(client, root + "/recurring-bills", {**bill, "external_key": "good", "account_id": book["cash"]})["created"]

    workbooks = [excel.parse_workbook(client.get(url + "/excel/export").content) for url in (root, second_root)]
    assert all(workbook["账本"][0][1]["format_version"] == "3" for workbook in workbooks)
    with db.transaction(path, rollback=True) as c:
        assert excel.import_workbook(c, book["ledger"]["id"], legacy_export)["transactions"]["skipped"] == 3
    restore_path = str(tmp_path / "excel-new.sqlite3")
    db.initialize(restore_path)
    restore_owner = security.create_user(restore_path, "restore-owner", secrets.token_urlsafe(24))
    for index, workbook in enumerate(workbooks, 1):
        with db.transaction(restore_path) as c:
            target = service.create_ledger(c, LedgerIn(name=f"往返 {index}"), restore_owner)["id"]
            assert excel.import_workbook(c, target, workbook)["transactions"]["inserted"] == len(workbook["流水"])
            assert excel.import_workbook(c, target, workbook)["transactions"]["skipped"] == len(workbook["流水"])
            copied = {item["external_key"]: item for item in service.list_transactions(c, target)["items"]}
            if index == 1:
                assert copied["unassigned"]["source_account_id"] == unassigned["source_account_id"]
                assert copied["refund"]["refund_of_id"] == copied["expense"]["id"]
                assert copied["refund"]["destination_account_archived_name"] == "合成黄金"
                assert copied["refund"]["id"] != refund["id"]
            else:
                assert copied["transfer"]["destination_account_archived_name"] == "合成黄金"
        with db.transaction(restore_path, rollback=True) as c, pytest.raises(excel.ExcelError):
            number, row = workbook["流水"][0]
            appended = {**workbook, "流水": [(number, {**row, "external_key": "not-a-replay"})]}
            excel.import_workbook(c, target, appended)
    with db.reading(restore_path) as c:
        group, = accounts.balance_groups(c, restore_owner, None)["groups"]
        assert {item["name"]: item["balance"] for item in group["items"]} == {
            item["name"]: item["balance"] for item in after["items"]
        }


def test_v6_migration_and_archive_preserve_all_3403_original_rows(tmp_path):
    path = str(tmp_path / "v6.sqlite3")
    with closing(db.connect(path)) as c:
        c.executescript("".join(db.MIGRATIONS[:6]))
    owner = security.create_user(path, "legacy-owner", secrets.token_urlsafe(24))
    with db.transaction(path) as c:
        c.execute("INSERT INTO ledgers VALUES('book','合成账本','CNY','2026-01-01',?)", (owner,))
        for label in ("gold", "fund", "placeholder", "bank"):
            c.execute("INSERT INTO accounts VALUES(?,'book',?,?,'bank',0)", (label, label, label))
            c.execute("""
                INSERT INTO shared_accounts(id,origin_ledger_id,export_key,name,type,opening_cents)
                VALUES(?,'book',lower(hex(randomblob(16))),?,'bank',0)
            """, (label, label))
            c.execute("INSERT INTO account_links VALUES(?,?)", (label, label))
        c.execute("INSERT INTO categories VALUES('expense','book','expense','合成支出','expense','tag')")
        c.execute("INSERT INTO categories VALUES('income','book','income','合成收入','income','tag')")
        rows = []
        for count, kind, src, dst, category in (
            (31, "transfer", "bank", "gold", None), (1, "transfer", "fund", "bank", None),
            (1, "expense", "fund", None, "expense"), (6, "expense", "placeholder", None, "expense"),
            (3, "income", None, "placeholder", "income"), (3361, "expense", "bank", None, "expense"),
        ):
            rows.extend((kind, src, dst, category) for _ in range(count))
        c.executemany("""
            INSERT INTO transactions(id,external_key,ledger_id,kind,date,amount_cents,
                source_account_id,destination_account_id,category_id,fingerprint,created_at)
            VALUES(?,?,'book',?,'2026-01-01',100,?,?,?,'v6-fixture','2026-01-01')
        """, [(str(index), str(index), *row) for index, row in enumerate(rows)])

    db.initialize(path)
    migration_backup, = tmp_path.glob("pre-migrate-*.sqlite3")
    with db.reading(str(migration_backup)) as c:
        assert c.execute("PRAGMA user_version").fetchone()[0] == 6
        original_rows = c.execute("SELECT * FROM transactions ORDER BY id").fetchall()
        assert len(original_rows) == 3403
    summary = account_migration.archive(path, "legacy-owner", ["gold", "fund", "placeholder"])
    assert [item["transactions"] for item in summary["accounts"]] == [31, 2, 9]
    with db.reading(path) as c:
        assert c.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
        assert c.execute("SELECT 1 FROM schema_migrations WHERE version=7").fetchone() is not None
        assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert c.execute("PRAGMA foreign_key_check").fetchall() == []
        assert c.execute("SELECT * FROM transactions ORDER BY id").fetchall() == original_rows
        assert [row["id"] for row in accounts.list_for_ledger(c, "book")] == ["bank"]
        assert service.list_transactions(c, "book", account_id="gold")["total"] == 31
        assert service.statistics(c, "book")["total"]["net_expense"] == "3368.00"
    with db.reading(summary["backup"]) as before, db.reading(path) as after:
        old_group, = accounts.balance_groups(before, owner, None)["groups"]
        new_group, = accounts.balance_groups(after, owner, None)["groups"]
        assert new_group["items"] == [item for item in old_group["items"] if item["id"] == "bank"]

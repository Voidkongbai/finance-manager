from concurrent.futures import ThreadPoolExecutor
import json

import pytest

from conftest import post, sign_in, tx
from finance_manager import read_access, security
from test_excel import upload


def detail(client, book, row):
    response = client.get(book["root"] + "/transactions/" + row["id"])
    assert response.status_code == 200, response.text
    return response.json()


def edit(client, book, current, **changes):
    fields = ("date", "amount", "memo", "source_account_id", "destination_account_id",
              "category_id", "revision")
    payload = {field: current.get(field) for field in fields}
    return client.put(book["root"] + "/transactions/" + current["id"], json={**payload, **changes})


def refund(client, book, row, key, amount, date="2026-02-01", **accounts):
    return tx(client, book, key, "refund", amount, date=date,
              refund_of_id=row["id"], **{"destination_account_id": None, **accounts})


@pytest.mark.parametrize("kind", ["expense", "income"])
def test_edit_refund_by_occurrence_date_category_and_balance(client, book, tmp_path, kind):
    path = book["root"]
    original = tx(client, book, "original", kind, "100", date="2026-01-30").json()["item"]
    reference = detail(client, book, original)
    side = "source_account_id" if kind == "income" else "destination_account_id"
    original_side = "destination_account_id" if kind == "income" else "source_account_id"
    response = edit(client, book, reference, amount="120.00", date="2026-01-31",
                    memo="改后流水", **{original_side: book["cash"]})
    assert response.status_code == 200, response.text
    revised = response.json()
    assert (revised["id"], revised["kind"], revised["external_key"], revised[original_side]) == (
        original["id"], kind, "original", book["cash"],
    )
    assert revised["refundable_amount"] == "120.00"
    assert edit(client, book, reference, amount="99.00").status_code == 409
    assert edit(client, book, reference, amount="120.00", date="2026-01-31", memo="改后流水",
                **{original_side: book["cash"]}).json()["revision"] == revised["revision"]

    assert refund(client, book, original, "wrong-side", "20", **{original_side: book["bank"]}).status_code == 422
    assert refund(client, book, original, "early", "20", "2026-01-30").status_code == 422
    paid = refund(client, book, original, "partial", "35.25", **{side: book["bank"]}).json()["item"]
    assert paid[side] == book["bank"] and paid[original_side] is None
    assert paid["refund_original_kind"] == kind
    assert refund(client, book, original, "partial", "35.25", **{side: book["bank"]}).json()["created"] is False
    assert refund(client, book, paid, "nested", "1").status_code == 422
    assert edit(client, book, revised, amount="35.24").status_code == 409
    assert edit(client, book, revised, date="2026-02-02").status_code == 409
    assert edit(client, book, detail(client, book, paid), date="2026-01-29").status_code == 422
    other_root = "/api/ledgers/" + post(client, "/api/ledgers", {"name": "第二账本"})["id"]
    assert refund(client, {**book, "root": other_root}, original, "wrong-book", "1").status_code == 422
    assert edit(client, {**book, "root": other_root}, revised, memo="越过账本").status_code == 422

    category = post(client, path + "/categories", {
        "external_key": "second", "name": "更正分类", "kind": kind,
    })["item"]["id"]
    assert edit(client, book, revised, category_id=category).status_code == 200
    assert detail(client, book, paid)["category_id"] == category
    assert refund(client, book, original, "partial", "35.25", **{side: book["bank"]}).json()["created"] is False
    assert edit(client, book, detail(client, book, paid), amount="34.00").status_code == 200
    assert refund(client, book, original, "over", "86.01").status_code == 409
    final = refund(client, book, original, "final", "86.00").json()["item"]
    assert final["source_account_id"] is final["destination_account_id"] is None
    assert detail(client, book, original)["refunded_amount"] == "120.00"
    assert detail(client, book, original)["refundable_amount"] == "0.00"
    assert client.post(f"{path}/transactions/{original['id']}/void", json={"reason": "更正"}).status_code == 409

    period = "?start_date=2026-02-01&end_date=2026-02-28"
    stats = client.get(path + "/statistics" + period).json()
    field = "income" if kind == "income" else "net_expense"
    assert stats["total"][field] == stats["months"][0][field] == stats["categories"][0][field] == "-120.00"
    assert stats["categories"][0]["category_id"] == category
    combined = client.get("/api/statistics" + period).json()["groups"][0]
    assert combined["total"][field] == "-120.00"
    assert stats["total"]["refunds"] == ("0.00" if kind == "income" else "120.00")
    balances = {row["id"]: row["balance"] for row in client.get("/api/balances").json()["groups"][0]["items"]}
    assert balances[book["bank"]] == ("966.00" if kind == "income" else "1034.00")
    assert balances[book["cash"]] == ("120.00" if kind == "income" else "-120.00")
    january = {row["id"]: row["balance"] for row in
               client.get("/api/balances?as_of=2026-01-31").json()["groups"][0]["items"]}
    assert january[book["bank"]] == "1000.00" and january[book["cash"]] == balances[book["cash"]]

    token_path = tmp_path / "read-token"
    read_access.issue(client.database_path, "fixture-user", [book["ledger"]["id"]], 1, token_path)
    headers = {"Authorization": "Bearer " + token_path.read_text().strip()}
    token_path.unlink()
    entries = client.get("/api/v1/spending/entries" + period, headers=headers)
    assert entries.status_code == 200, entries.text
    assert {row["id"] for row in entries.json()["items"]} == ({paid["id"], final["id"]} if kind == "expense" else set())
    read_summary = client.get("/api/v1/spending/summary" + period, headers=headers)
    assert read_summary.status_code == 200, read_summary.text
    assert read_summary.json()["groups"][0]["total"] == {
        "gross_expense": "0.00",
        "refunds": "120.00" if kind == "expense" else "0.00",
        "net_expense": "-120.00" if kind == "expense" else "0.00",
    }
    assert client.put(f"{path}/transactions/{original['id']}", json={}, headers=headers).status_code == 401

    assert post(client, f"{path}/transactions/{final['id']}/void", {"reason": "撤销退款"})
    assert detail(client, book, original)["refundable_amount"] == "86.00"
    assert edit(client, book, detail(client, book, final), memo="已作废").status_code == 409
    assert edit(client, book, detail(client, book, original), amount="60.00", date="2026-02-01").status_code == 200
    events = client.get(path + "/audit").json()["items"]
    assert sum(event["action"] == "transaction.update" and event["entity_id"] == original["id"] for event in events) == 3
    assert any(event["action"] == "transaction.refund_category" and event["entity_id"] == paid["id"] for event in events)
    creation = next(event for event in events if event["action"] == "transaction.create" and event["entity_id"] == paid["id"])
    assert json.loads(creation["detail"])["refund_of_id"] == original["id"]

    exported = client.get(path + "/excel/export").content
    assert upload(client, path, exported, False).json()["counts"]["transactions"] == {"inserted": 0, "skipped": 3}
    assert upload(client, other_root, exported, False).json()["counts"]["transactions"]["inserted"] == 3
    rows = {row["external_key"]: row for row in client.get(other_root + "/transactions?status=all").json()["items"]}
    assert rows["partial"]["refund_of_id"] == rows["original"]["id"]
    assert rows["partial"]["refund_original_kind"] == kind
    assert rows["final"]["status"] == "void" and rows["final"]["amount"] == "86.00"
    assert client.get(other_root + "/statistics").json()["total"] == client.get(path + "/statistics").json()["total"]


def test_income_refunds_serialize_and_edits_respect_owner(client, book):
    original = tx(client, book, "no-account", "income", "100", destination_account_id=None).json()["item"]
    with ThreadPoolExecutor(2) as pool:
        outcomes = list(pool.map(lambda key: refund(client, book, original, key, "60").status_code,
                                 ("first", "second")))
    assert sorted(outcomes) == [200, 409]
    info = detail(client, book, original)
    assert info["refundable_amount"] == "40.00"
    security.create_user(client.database_path, "other-user", client.test_password)
    sign_in(client, "other-user", client.test_password)
    assert edit(client, book, info, amount="200.00").status_code == 404
    assert refund(client, book, original, "wrong-owner", "1").status_code == 404


def test_repayment_and_recurring_edits(client, book):
    repayment = detail(client, book, tx(client, book, "repay", "repayment").json()["item"])
    assert edit(client, book, repayment, destination_account_id=book["bank"]).status_code == 422
    assert edit(client, book, repayment, destination_account_id=book["cash"]).status_code == 422
    assert edit(client, book, repayment, source_account_id=book["cash"]).status_code == 200
    root = book["root"] + "/recurring-bills"
    bill = post(client, root, {
        "external_key": "recurring", "name": "合成计划", "first_due_date": "2026-01-10",
        "account_id": book["bank"], "category_id": book["expense"], "amount": "10",
    })["item"]
    confirmation = f"{root}/{bill['id']}/entries/2026-01-10"
    created = post(client, confirmation, {"paid_date": "2026-01-10", "amount": "10"})["item"]
    amended = edit(client, book, detail(client, book, created), amount="11", date="2026-01-11").json()
    repeat = post(client, confirmation, {"paid_date": "2026-01-11", "amount": "11"})
    assert repeat["created"] is False and repeat["item"]["id"] == amended["id"] == created["id"]

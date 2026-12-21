"""iPhone 快捷指令联动测试：令牌生命周期、权限边界、极速识图入账、待确认分流、防重与 10 分钟撤销。"""
from __future__ import annotations

import base64
import json
import secrets

from fastapi.testclient import TestClient
import pytest

from finance_manager import agent_llm, db, read_access, security
from finance_manager.api import create_app


PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="
)
# 另一张不同 SHA-256 的有效 PNG（1x1 白色）
PNG_1X1_ALT = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


@pytest.fixture(autouse=True)
def _isolate_env(tmp_path, monkeypatch):
    monkeypatch.setenv("ENV_FILE", str(tmp_path / "isolated.env"))
    for key in (
        "LLM_BASE_URL",
        "LLM_API_KEY",
        "LLM_MODEL",
        "SHORTCUT_LLM_MODEL",
        "LLM_API_FORMAT",
        "LLM_USE_PROXY",
        "ALLOW_LOCAL_LLM",
    ):
        monkeypatch.delenv(key, raising=False)


def _setup(tmp_path, name="shortcut.sqlite3"):
    path = str(tmp_path / name)
    app = create_app(database_path=path)
    client = TestClient(app, base_url="http://127.0.0.1:8000")
    return path, client


def _sign_in(client: TestClient, username: str, password: str) -> str:
    pre = client.get("/api/auth/csrf").json()["csrf_token"]
    res = client.post(
        "/api/auth/login",
        json={"username": username, "password": password},
        headers={"Origin": "http://127.0.0.1:8000", "X-CSRF-Token": pre},
    )
    assert res.status_code == 200, res.text
    return res.json()["csrf_token"]


def _web_headers(csrf: str) -> dict[str, str]:
    return {"Origin": "http://127.0.0.1:8000", "X-CSRF-Token": csrf}


def _seed(path: str, client: TestClient, username: str = "shortcut_user"):
    password = secrets.token_urlsafe(24)
    uid = security.create_user(path, username, password)
    csrf = _sign_in(client, username, password)
    h = _web_headers(csrf)
    ledger = client.post("/api/ledgers", json={"name": "日常", "currency": "CNY"}, headers=h).json()
    lid = ledger["id"]
    acc = client.post(
        f"/api/ledgers/{lid}/accounts",
        json={"external_key": "lqt", "name": "零钱通", "type": "bank", "opening_balance": "500.00"},
        headers=h,
    ).json()["item"]
    cat = client.post(
        f"/api/ledgers/{lid}/categories",
        json={"external_key": "food", "name": "餐饮日常", "kind": "expense", "icon": "fruit"},
        headers=h,
    ).json()["item"]
    return {"user_id": uid, "password": password, "headers": h, "ledger": ledger, "account": acc, "category": cat}


def test_shortcut_token_lifecycle_and_strict_scope_isolation(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.setenv("LLM_API_KEY", "sk-shortcut-scope-1234")
    monkeypatch.setenv("LLM_MODEL", "gpt-4o-mini")
    path, client = _setup(tmp_path, "shortcut_scope.sqlite3")

    with client:
        data = _seed(path, client, "scope_owner")
        h = data["headers"]
        lid = data["ledger"]["id"]

        # 创建令牌：明文仅在创建响应返回，列表绝不回显明文
        created = client.post(
            "/api/auth/shortcut-tokens",
            json={"name": "我的 iPhone 17", "default_ledger_id": lid},
            headers=h,
        )
        assert created.status_code == 201, created.text
        body = created.json()
        token = body["token"]
        assert token.startswith("fm_shortcut_v1_")
        assert body["default_ledger_name"] == "日常"

        listed = client.get("/api/auth/shortcut-tokens")
        assert listed.status_code == 200
        assert token not in listed.text
        assert listed.json()["items"][0]["id"] == body["id"]
        assert listed.json()["items"][0]["active"] is True

        # 使用匿名客户端（无 Cookie/CSRF）凭 Bearer 令牌访问 /api/shortcut/ping
        anon = TestClient(client.app, base_url="http://127.0.0.1:8000")
        bearer_h = {"Authorization": f"Bearer {token}"}
        ping = anon.get("/api/shortcut/ping", headers=bearer_h)
        assert ping.status_code == 200, ping.text
        assert ping.json()["ok"] is True
        assert ping.json()["default_ledger"]["id"] == lid
        assert ping.json()["llm_ready"] is True

        # 权限隔离：快捷指令令牌严禁访问其他 /api/* 或 /api/v1/* 接口
        assert anon.get("/api/ledgers", headers=bearer_h).status_code == 401
        assert anon.get("/api/v1/ledgers", headers=bearer_h).status_code == 401

        # 反向隔离：只读令牌严禁访问 /api/shortcut/*
        read_tok_file = tmp_path / "read.tok"
        read_access.issue(path, "scope_owner", [lid], 24, str(read_tok_file))
        read_tok = read_tok_file.read_text(encoding="ascii").strip()
        assert anon.get("/api/shortcut/ping", headers={"Authorization": f"Bearer {read_tok}"}).status_code == 401

        # 吊销令牌后立即失效
        rev = client.delete(f"/api/auth/shortcut-tokens/{body['id']}", headers=h)
        assert rev.status_code == 200
        assert anon.get("/api/shortcut/ping", headers=bearer_h).status_code == 401


def test_shortcut_bookkeep_direct_dedupe_undo_and_pending_confirm(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.setenv("LLM_API_KEY", "sk-shortcut-flow-1234")
    monkeypatch.setenv("LLM_MODEL", "gpt-4o")
    monkeypatch.setenv("SHORTCUT_LLM_MODEL", "gpt-4o-mini")
    path, client = _setup(tmp_path, "shortcut_flow.sqlite3")

    with client:
        data = _seed(path, client, "flow_owner")
        h = data["headers"]
        lid = data["ledger"]["id"]
        acc_id = data["account"]["id"]
        cat_id = data["category"]["id"]

        tok_res = client.post(
            "/api/auth/shortcut-tokens",
            json={"name": "iPhone 主力机", "default_ledger_id": lid},
            headers=h,
        ).json()
        token = tok_res["token"]
        anon = TestClient(client.app, base_url="http://127.0.0.1:8000")
        bh = {"Authorization": f"Bearer {token}"}

        llm_calls: list[dict] = []
        next_reply = {"json": {}}

        async def fake_complete(**kwargs):
            llm_calls.append(kwargs)
            return {"text": json.dumps(next_reply["json"], ensure_ascii=False), "usage": {"total_tokens": 500}}

        monkeypatch.setattr(agent_llm, "complete_text", fake_complete)

        # 1. 单笔高置信度截图 -> 直接入账，不污染 AI 助手对话历史，且优先采用 SHORTCUT_LLM_MODEL
        next_reply["json"] = {
            "is_bill": True,
            "confidence": "high",
            "reason": "",
            "ledger_id": lid,
            "items": [
                {
                    "kind": "expense",
                    "date": "2026-12-20",
                    "amount": "18.50",
                    "source_account_id": acc_id,
                    "destination_account_id": None,
                    "category_id": cat_id,
                    "memo": "瑞幸咖啡 生椰拿铁",
                }
            ],
        }
        r1 = anon.post(
            "/api/shortcut/bookkeep",
            files={"image": ("bill1.png", PNG_1X1, "image/png")},
            headers=bh,
        )
        assert r1.status_code == 200, r1.text
        b1 = r1.json()
        assert b1["ok"] is True
        assert b1["status"] == "recorded"
        assert b1["duplicate_skipped"] is False
        assert "18.50" in b1["summary"]
        assert "零钱通" in b1["detail"]
        assert llm_calls[0]["model"] == "gpt-4o-mini"
        tx_id = b1["transactions"][0]["transaction_id"]

        # 流水已落库 + 审计日志含 actor_user_id + AI 助手界面同步展示已入账卡片
        txs = client.get(f"/api/ledgers/{lid}/transactions").json()["items"]
        assert len(txs) == 1 and txs[0]["id"] == tx_id
        with db.reading(path) as c:
            aud = c.execute("SELECT actor_user_id FROM audit_events WHERE entity_id=?", (tx_id,)).fetchone()
            assert aud["actor_user_id"] == data["user_id"]
        sess_msgs = client.get("/api/agent/session").json()["messages"]
        assert len(sess_msgs) == 1
        assert sess_msgs[0]["cards"][0]["type"] == "transaction_recorded"
        assert sess_msgs[0]["cards"][0]["transaction_id"] == tx_id
        assert sess_msgs[0]["cards"][0]["status"] == "active"

        # 2. 5 分钟内重复上传同一张截图 -> 自动跳过，不再次调用 LLM，也不重复记账
        r_dup = anon.post(
            "/api/shortcut/bookkeep",
            files={"image": ("bill1.png", PNG_1X1, "image/png")},
            headers=bh,
        )
        assert r_dup.status_code == 200
        assert r_dup.json()["duplicate_skipped"] is True
        assert len(llm_calls) == 1
        assert len(client.get(f"/api/ledgers/{lid}/transactions").json()["items"]) == 1

        # 3. 10 分钟内通过快捷指令撤销该笔流水，AI 助手界面的卡片状态同步变为 void
        r_undo = anon.post("/api/shortcut/undo", json={"transaction_id": tx_id}, headers=bh)
        assert r_undo.status_code == 200, r_undo.text
        assert r_undo.json()["status"] == "voided"
        assert len(client.get(f"/api/ledgers/{lid}/transactions").json()["items"]) == 0
        sess_after_undo = client.get("/api/agent/session").json()["messages"]
        assert sess_after_undo[0]["cards"][0]["status"] == "void"

        # 4. 多笔账单截图 -> 自动生成待确认卡片并推送到网页 AI 助手会话，待用户确认后落库
        next_reply["json"] = {
            "is_bill": True,
            "confidence": "high",
            "reason": "",
            "ledger_id": lid,
            "items": [
                {
                    "kind": "expense",
                    "date": "2026-12-20",
                    "amount": "12.00",
                    "source_account_id": acc_id,
                    "destination_account_id": None,
                    "category_id": cat_id,
                    "memo": "早餐",
                },
                {
                    "kind": "expense",
                    "date": "2026-12-20",
                    "amount": "28.00",
                    "source_account_id": acc_id,
                    "destination_account_id": None,
                    "category_id": cat_id,
                    "memo": "午餐",
                },
            ],
        }
        r_multi = anon.post(
            "/api/shortcut/bookkeep",
            files={"image": ("bill_multi.png", PNG_1X1_ALT, "image/png")},
            headers=bh,
        )
        assert r_multi.status_code == 200, r_multi.text
        bm = r_multi.json()
        assert bm["ok"] is True
        assert bm["status"] == "need_confirm"
        action_id = bm["action_id"]
        assert len(client.get(f"/api/ledgers/{lid}/transactions").json()["items"]) == 0

        # 网页 AI 助手会话中已出现待确认卡片，点击确认后 2 笔全部入账
        sess = client.get("/api/agent/session").json()
        assert len(sess["messages"]) == 2
        assert sess["messages"][-1]["cards"][0]["action_id"] == action_id
        # 连续 assistant 记录在 Anthropic 协议下自动规整为以 user 开头且不出现连续 assistant
        anth_msgs = agent_llm._to_anthropic_messages([
            {"role": "assistant", "content": "快捷指令已记账 1"},
            {"role": "assistant", "content": "快捷指令已记账 2"},
            {"role": "user", "content": "帮我看下今天花了多少"},
        ])
        assert [m["role"] for m in anth_msgs] == ["user", "assistant", "user"]
        conf = client.post(f"/api/agent/actions/{action_id}/confirm", headers=h)
        assert conf.status_code == 200
        assert len(client.get(f"/api/ledgers/{lid}/transactions").json()["items"]) == 2

        # 5. 非账单图片返回友好提示；非法非图片字节被 400 拒绝
        next_reply["json"] = {"is_bill": False, "confidence": "low", "reason": "这是一张风景照", "items": []}
        r_not_bill = anon.post(
            "/api/shortcut/bookkeep",
            files={"image": ("photo.png", PNG_1X1, "image/png")},
            data={"note": "试试这张"},
            headers=bh,
        )
        assert r_not_bill.status_code == 200
        assert r_not_bill.json()["ok"] is False
        assert r_not_bill.json()["status"] == "not_a_bill"

        r_bad_file = anon.post(
            "/api/shortcut/bookkeep",
            files={"image": ("evil.png", b"<svg onload=alert(1)>", "image/png")},
            headers=bh,
        )
        assert r_bad_file.status_code == 422


def test_shortcut_recent_habits_and_cross_ledger_duplicate_detection(tmp_path, monkeypatch):
    """快捷指令应注入近期历史流水作为习惯参考，并能检测跨同币种账本的疑似重复流水。"""
    monkeypatch.setenv("LLM_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.setenv("LLM_API_KEY", "sk-shortcut-habit-1234")
    monkeypatch.setenv("LLM_MODEL", "gpt-4o-mini")
    path, client = _setup(tmp_path, "shortcut_habit.sqlite3")

    with client:
        data = _seed(path, client, "habit_owner")
        h = data["headers"]
        lid1 = data["ledger"]["id"]
        acc1_id = data["account"]["id"]
        cat1_id = data["category"]["id"]

        # 新建第二本同币种账本「恋爱」并创建分类
        ledger2 = client.post("/api/ledgers", json={"name": "恋爱", "currency": "CNY"}, headers=h).json()
        lid2 = ledger2["id"]
        cat2_id = client.post(
            f"/api/ledgers/{lid2}/categories",
            json={"external_key": "date_food", "name": "约会餐饮", "kind": "expense", "icon": "fruit"},
            headers=h,
        ).json()["item"]["id"]
        # 读取第二本账本共享到的「零钱通」账户 ID
        acc2_list = client.get(f"/api/ledgers/{lid2}/accounts").json()
        acc2_id = next(a["id"] for a in acc2_list if a["name"] == "零钱通")

        # 先在「日常」记一笔 2026-12-20 支出 36.00 零钱通（瑞幸咖啡）
        tx_res = client.post(
            f"/api/ledgers/{lid1}/transactions",
            json={
                "external_key": "seed-1",
                "kind": "expense",
                "date": "2026-12-20",
                "amount": "36.00",
                "source_account_id": acc1_id,
                "category_id": cat1_id,
                "memo": "瑞幸咖啡 拿铁",
            },
            headers=h,
        )
        assert tx_res.status_code == 200, tx_res.text

        token = client.post(
            "/api/auth/shortcut-tokens",
            json={"name": "iPhone", "default_ledger_id": lid2},
            headers=h,
        ).json()["token"]
        anon = TestClient(client.app, base_url="http://127.0.0.1:8000")
        bh = {"Authorization": f"Bearer {token}"}

        captured_prompts: list[str] = []

        async def fake_complete(**kwargs):
            captured_prompts.append(kwargs["messages"][0]["content"])
            return {
                "text": json.dumps(
                    {
                        "is_bill": True,
                        "confidence": "high",
                        "reason": "",
                        "ledger_id": lid2,
                        "items": [
                            {
                                "kind": "expense",
                                "date": "2026-12-20",
                                "amount": "36.00",
                                "source_account_id": acc2_id,
                                "destination_account_id": None,
                                "category_id": cat2_id,
                                "memo": "瑞幸咖啡",
                            }
                        ],
                    },
                    ensure_ascii=False,
                ),
                "usage": {"total_tokens": 500},
            }

        monkeypatch.setattr(agent_llm, "complete_text", fake_complete)

        resp = anon.post(
            "/api/shortcut/bookkeep",
            files={"image": ("dup_cross.png", PNG_1X1, "image/png")},
            headers=bh,
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()

        # 1. 近期真实记账样本已注入到模型提示词中
        assert "用户近期真实记账样本" in captured_prompts[0]
        assert "瑞幸咖啡 拿铁" in captured_prompts[0]
        assert "餐饮日常" in captured_prompts[0]

        # 2. 检测到「日常」账本已有同日同金额同账户流水 -> 自动降级为待确认卡片，不直接入账
        assert body["ok"] is True
        assert body["status"] == "need_confirm"
        assert body["duplicate_warning"] is True
        assert "日常" in body["detail"]
        assert len(client.get(f"/api/ledgers/{lid2}/transactions").json()["items"]) == 0


def test_minute_level_occurred_time_distinguishes_same_day_same_amount(tmp_path, monkeypatch):
    """同日同金额同账户：不同分钟（如 09:15 与 18:20 洗衣服 1.19）正常分别入账；±1 分钟内准确拦截疑似重复。"""
    monkeypatch.setenv("LLM_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.setenv("LLM_API_KEY", "sk-shortcut-minute-1234")
    monkeypatch.setenv("LLM_MODEL", "gpt-4o-mini")
    path, client = _setup(tmp_path, "shortcut_minute.sqlite3")

    with client:
        data = _seed(path, client, "minute_owner")
        h = data["headers"]
        lid = data["ledger"]["id"]
        acc_id = data["account"]["id"]
        cat_id = data["category"]["id"]

        # 1. HTTP 接口写入带秒时间 09:15:42 -> 自动精确到分钟 09:15
        seed_tx = client.post(
            f"/api/ledgers/{lid}/transactions",
            json={
                "external_key": "laundry-am",
                "kind": "expense",
                "date": "2026-12-20",
                "occurred_time": "09:15:42",
                "amount": "1.19",
                "source_account_id": acc_id,
                "category_id": cat_id,
                "memo": "洗衣",
            },
            headers=h,
        )
        assert seed_tx.status_code == 200, seed_tx.text
        assert seed_tx.json()["item"]["occurred_time"] == "09:15"

        token = client.post(
            "/api/auth/shortcut-tokens",
            json={"name": "iPhone", "default_ledger_id": lid},
            headers=h,
        ).json()["token"]
        anon = TestClient(client.app, base_url="http://127.0.0.1:8000")
        bh = {"Authorization": f"Bearer {token}"}

        next_time = {"value": "18:20:09"}

        async def fake_complete(**kwargs):
            return {
                "text": json.dumps(
                    {
                        "is_bill": True,
                        "confidence": "high",
                        "reason": "",
                        "ledger_id": lid,
                        "items": [
                            {
                                "kind": "expense",
                                "date": "2026-12-20",
                                "occurred_time": next_time["value"],
                                "amount": "1.19",
                                "source_account_id": acc_id,
                                "destination_account_id": None,
                                "category_id": cat_id,
                                "memo": "洗衣",
                            }
                        ],
                    },
                    ensure_ascii=False,
                ),
                "usage": {"total_tokens": 450},
            }

        monkeypatch.setattr(agent_llm, "complete_text", fake_complete)

        # 2. 同日 18:20 再洗一次 1.19 -> 时间相差远超 1 分钟，不误报重复，直接入账
        r_pm = anon.post(
            "/api/shortcut/bookkeep",
            files={"image": ("laundry_pm.png", PNG_1X1, "image/png")},
            headers=bh,
        )
        assert r_pm.status_code == 200, r_pm.text
        b_pm = r_pm.json()
        assert b_pm["status"] == "recorded"
        assert b_pm["duplicate_warning"] is False
        assert b_pm["transactions"][0]["occurred_time"] == "18:20"
        assert "18:20" in b_pm["detail"]

        # 3. 同一笔 18:20 的另一张截图（时间显示 18:21，±1 分钟内）-> 准确识别疑似重复，进入待确认卡片
        next_time["value"] = "18:21"
        r_dup = anon.post(
            "/api/shortcut/bookkeep",
            files={"image": ("laundry_pm_dup.png", PNG_1X1_ALT, "image/png")},
            headers=bh,
        )
        assert r_dup.status_code == 200, r_dup.text
        b_dup = r_dup.json()
        assert b_dup["status"] == "need_confirm"
        assert b_dup["duplicate_warning"] is True

        # 4. 流水列表按 newest 排序时 18:20 排在 09:15 前面
        listed = client.get(f"/api/ledgers/{lid}/transactions?sort=newest").json()["items"]
        assert [it["occurred_time"] for it in listed] == ["18:20", "09:15"]


def test_shortcut_reads_skills_and_reconciles_balances_scheme_a(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.setenv("LLM_API_KEY", "sk-shortcut-reconcile-1234")
    monkeypatch.setenv("LLM_MODEL", "gpt-4o-mini")
    path, client = _setup(tmp_path, "shortcut_reconcile.sqlite3")

    with client:
        data = _seed(path, client, "reconcile_owner")
        h = data["headers"]
        lid = data["ledger"]["id"]
        lqt_id = data["account"]["id"]  # 零钱通，开户余额 500.00

        # 补充收入分类、余额宝、招行储蓄卡与花呗信用卡
        inc_cat = client.post(
            f"/api/ledgers/{lid}/categories",
            json={"external_key": "adj_in", "name": "补差收入", "kind": "income", "icon": "tag"},
            headers=h,
        ).json()["item"]
        assert inc_cat["id"]
        yeb = client.post(
            f"/api/ledgers/{lid}/accounts",
            json={"external_key": "yeb", "name": "余额宝", "type": "bank", "opening_balance": "1000.00"},
            headers=h,
        ).json()["item"]
        cmb = client.post(
            f"/api/ledgers/{lid}/accounts",
            json={"external_key": "cmb", "name": "招行储蓄卡", "type": "bank", "opening_balance": "2000.00"},
            headers=h,
        ).json()["item"]
        huabei = client.post(
            f"/api/ledgers/{lid}/accounts",
            json={"external_key": "hb", "name": "花呗", "type": "credit", "opening_balance": "-100.00"},
            headers=h,
        ).json()["item"]

        # 新建一个启用自定义 Skill 和一个禁用自定义 Skill
        sk1 = client.post(
            "/api/agent/skills",
            json={
                "name": "wallet-alias",
                "description": "个人钱包映射习惯",
                "instructions": "截图看到招行尾号6688一律对应招行储蓄卡。",
                "enabled": True,
            },
            headers=h,
        )
        assert sk1.status_code == 201, sk1.text
        sk2 = client.post(
            "/api/agent/skills",
            json={
                "name": "disabled-rule",
                "description": "已停用规则",
                "instructions": "THIS_DISABLED_RULE_MUST_NOT_APPEAR",
                "enabled": False,
            },
            headers=h,
        )
        assert sk2.status_code == 201, sk2.text

        tok = client.post(
            "/api/auth/shortcut-tokens",
            json={"name": "iPhone 对账", "default_ledger_id": lid},
            headers=h,
        ).json()["token"]
        anon = TestClient(client.app, base_url="http://127.0.0.1:8000")
        bh = {"Authorization": f"Bearer {tok}"}

        prompts_seen: list[dict[str, str]] = []
        next_reply = {"json": {}}

        async def fake_complete(**kwargs):
            prompts_seen.append({
                "system_prompt": kwargs["system_prompt"],
                "user_text": kwargs["messages"][0]["content"],
            })
            return {"text": json.dumps(next_reply["json"], ensure_ascii=False), "usage": {"total_tokens": 500}}

        monkeypatch.setattr(agent_llm, "complete_text", fake_complete)

        # 生成多张不同 SHA-256 的合法 PNG 避开 5 分钟同图去重
        def _png_variant(tag: bytes) -> bytes:
            return PNG_1X1 + tag

        # 1. 一图多账户且差额均 <= 500 -> 自动直落对齐，并验证同时注入了对账 Skill 与启用的自定义 Skill
        next_reply["json"] = {
            "intent": "reconcile",
            "is_bill": True,
            "confidence": "high",
            "reason": "",
            "ledger_id": lid,
            "items": [],
            "reconciliations": [
                {"account_id": lqt_id, "actual_balance": "512.50", "scope": "global", "memo": "微信钱包对齐"},
                {"account_id": yeb["id"], "actual_balance": "980.00", "scope": "global", "memo": "余额宝对齐"},
            ],
        }
        r1 = anon.post(
            "/api/shortcut/bookkeep",
            files={"image": ("wallet.png", _png_variant(b"v1"), "image/png")},
            headers=bh,
        )
        assert r1.status_code == 200, r1.text
        b1 = r1.json()
        assert b1["ok"] is True
        assert b1["status"] == "reconciled"
        assert b1["intent"] == "reconcile"
        assert len(b1["transactions"]) == 2
        assert "已对齐 2 个账户余额" in b1["summary"]

        # 确认注入了 image-bookkeeping、balance-reconciliation 和启用的自定义 Skill，且不含禁用 Skill
        sp = prompts_seen[0]["system_prompt"]
        assert "微信钱包" in sp
        assert "招行尾号6688" in sp
        assert "THIS_DISABLED_RULE_MUST_NOT_APPEAR" not in sp
        assert "500.00" in prompts_seen[0]["user_text"]

        # 确认余额已精确对齐，且网页 AI 助手会话同步展示 2 张补差已入账卡片
        bals = {
            it["name"]: it["balance"]
            for it in client.get("/api/balances").json()["groups"][0]["items"]
        }
        assert bals["零钱通"] == "512.50"
        assert bals["余额宝"] == "980.00"
        rec_msgs = client.get("/api/agent/session").json()["messages"]
        assert len(rec_msgs) == 1
        assert len(rec_msgs[0]["cards"]) == 2
        assert all(c["type"] == "transaction_recorded" for c in rec_msgs[0]["cards"])

        # 2. 账面与实际完全一致 -> 返回已核对一致，不产生新流水
        next_reply["json"] = {
            "intent": "reconcile",
            "is_bill": True,
            "confidence": "high",
            "reason": "",
            "ledger_id": lid,
            "items": [],
            "reconciliations": [
                {"account_id": lqt_id, "actual_balance": "512.50", "scope": "global"},
            ],
        }
        r2 = anon.post(
            "/api/shortcut/bookkeep",
            files={"image": ("same.png", _png_variant(b"v2"), "image/png")},
            headers=bh,
        )
        assert r2.status_code == 200
        b2 = r2.json()
        assert b2["status"] == "reconciled"
        assert "已核对一致" in b2["summary"]
        assert b2["transactions"] == []

        # 3. 单账户小额补差直落后，支持 10 分钟内 /api/shortcut/undo 撤销
        next_reply["json"] = {
            "intent": "reconcile",
            "is_bill": True,
            "confidence": "high",
            "reason": "",
            "ledger_id": lid,
            "items": [],
            "reconciliations": [
                {"account_id": lqt_id, "actual_balance": "520.00", "scope": "global"},
            ],
        }
        r3 = anon.post(
            "/api/shortcut/bookkeep",
            files={"image": ("small.png", _png_variant(b"v3"), "image/png")},
            headers=bh,
        )
        assert r3.status_code == 200
        b3 = r3.json()
        assert b3["status"] == "reconciled"
        assert "补收入 ¥7.50" in b3["summary"]
        adj_tx_id = b3["transactions"][0]["transaction_id"]
        undo_res = anon.post("/api/shortcut/undo", json={"transaction_id": adj_tx_id}, headers=bh)
        assert undo_res.status_code == 200, undo_res.text
        assert undo_res.json()["status"] == "voided"

        # 4. 方案 A 大额保护（差额 +800.00 > 500.00）-> 生成待确认卡片推送至网页 AI 助手，确认后才落库
        next_reply["json"] = {
            "intent": "reconcile",
            "is_bill": True,
            "confidence": "high",
            "reason": "",
            "ledger_id": lid,
            "items": [],
            "reconciliations": [
                {"account_id": cmb["id"], "actual_balance": "2800.00", "scope": "global"},
            ],
        }
        r4 = anon.post(
            "/api/shortcut/bookkeep",
            files={"image": ("big_bank.png", _png_variant(b"v4"), "image/png")},
            headers=bh,
        )
        assert r4.status_code == 200, r4.text
        b4 = r4.json()
        assert b4["status"] == "need_confirm"
        assert b4["action_id"]
        assert "500.00" in b4["detail"]

        # 确认前招行余额仍是 2000.00，AI 助手会话末尾出现该待确认卡片
        bals_before = {
            it["name"]: it["balance"]
            for it in client.get("/api/balances").json()["groups"][0]["items"]
        }
        assert bals_before["招行储蓄卡"] == "2000.00"
        msgs = client.get("/api/agent/session").json()["messages"]
        assert msgs[-1]["cards"][0]["action_id"] == b4["action_id"]

        # 在网页端确认后余额对齐为 2800.00
        conf = client.post(f"/api/agent/actions/{b4['action_id']}/confirm", headers=h)
        assert conf.status_code == 200, conf.text
        bals_after = {
            it["name"]: it["balance"]
            for it in client.get("/api/balances").json()["groups"][0]["items"]
        }
        assert bals_after["招行储蓄卡"] == "2800.00"

        # 5. 信用卡正余额防呆（花呗账面 -100.00，被误识别为 +200.00，哪怕差额 <= 500 也强制转待确认）
        next_reply["json"] = {
            "intent": "reconcile",
            "is_bill": True,
            "confidence": "high",
            "reason": "",
            "ledger_id": lid,
            "items": [],
            "reconciliations": [
                {"account_id": huabei["id"], "actual_balance": "200.00", "scope": "global"},
            ],
        }
        r5 = anon.post(
            "/api/shortcut/bookkeep",
            files={"image": ("huabei_pos.png", _png_variant(b"v5"), "image/png")},
            headers=bh,
        )
        assert r5.status_code == 200, r5.text
        b5 = r5.json()
        assert b5["status"] == "need_confirm"
        assert "正余额" in b5["detail"]




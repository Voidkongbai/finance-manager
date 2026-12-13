"""AI 财务 Agent 完整测试：加密防泄密、SSRF 拦截、12 Tools、对账补差、分级确认与 >200k 压缩。"""
from __future__ import annotations

import json
import secrets

from fastapi.testclient import TestClient
import pytest

from finance_manager import admin, agent_crypto, agent_llm, agent_runtime, agent_tools, db, security
from finance_manager.api import create_app


def _make_client(tmp_path, name="agent.sqlite3"):
    path = str(tmp_path / name)
    app = create_app(database_path=path)
    return path, TestClient(app, base_url="http://127.0.0.1:8000")


def _sign_in(client: TestClient, username: str, password: str) -> str:
    pre = client.get("/api/auth/csrf").json()["csrf_token"]
    res = client.post(
        "/api/auth/login",
        json={"username": username, "password": password},
        headers={"Origin": "http://127.0.0.1:8000", "X-CSRF-Token": pre},
    )
    assert res.status_code == 200, res.text
    return res.json()["csrf_token"]


def _headers(csrf: str) -> dict[str, str]:
    return {"Origin": "http://127.0.0.1:8000", "X-CSRF-Token": csrf}


def _seed_user_ledger(path: str, client: TestClient, username: str = "void_agent"):
    password = secrets.token_urlsafe(24)
    uid = security.create_user(path, username, password)
    csrf = _sign_in(client, username, password)
    h = _headers(csrf)
    ledger = client.post("/api/ledgers", json={"name": "日常账本", "currency": "CNY"}, headers=h).json()
    lid = ledger["id"]
    acc = client.post(
        f"/api/ledgers/{lid}/accounts",
        json={"external_key": "lqt", "name": "零钱通", "type": "bank", "opening_balance": "100.00"},
        headers=h,
    ).json()["item"]
    exp_cat = client.post(
        f"/api/ledgers/{lid}/categories",
        json={"external_key": "fruit", "name": "餐饮水果", "kind": "expense", "icon": "fruit"},
        headers=h,
    ).json()["item"]
    inc_cat = client.post(
        f"/api/ledgers/{lid}/categories",
        json={"external_key": "adj_in", "name": "补差收入", "kind": "income", "icon": "other" if False else "tag"},
        headers=h,
    ).json()["item"]
    return {"user_id": uid, "password": password, "csrf": csrf, "headers": h, "ledger": ledger, "account": acc, "exp_cat": exp_cat, "inc_cat": inc_cat}


def test_api_key_encryption_domain_binding_ssrf_and_lifecycle(tmp_path, monkeypatch):
    path, client = _make_client(tmp_path)
    with client:
        data = _seed_user_ledger(path, client)
        h = data["headers"]

        # 1. SSRF 与非 HTTPS 地址全部被拦截
        for bad_url in (
            "http://api.openai.com/v1",
            "http://127.0.0.1:8080/v1",
            "https://127.0.0.1/v1",
            "https://169.254.169.254/latest/meta-data",
            "https://192.168.1.10/v1",
            "https://localhost/v1",
        ):
            r = client.put(
                "/api/agent/config",
                json={"base_url": bad_url, "api_format": "auto", "model": "m", "api_key": "sk-test123456"},
                headers=h,
            )
            assert r.status_code == 422, f"{bad_url} should be blocked, got {r.status_code}: {r.text}"

        # 2. 保存合法配置，数据库内绝不存明文且查询仅回显掩码
        secret_key = "sk-live-supersecret9876"
        saved = client.put(
            "/api/agent/config",
            json={
                "base_url": "https://api.deepseek.com/v1",
                "api_format": "auto",
                "model": "deepseek-chat",
                "api_key": secret_key,
                "use_proxy": True,
                "write_mode": "smart",
            },
            headers=h,
        )
        assert saved.status_code == 200, saved.text
        pub = saved.json()
        assert pub["configured"] is True
        assert pub["has_key"] is True
        assert pub["key_hint"] == "sk-••••9876"
        assert secret_key not in saved.text

        with db.reading(path) as c:
            row = c.execute("SELECT * FROM agent_configs WHERE user_id=?", (data["user_id"],)).fetchone()
            assert row["key_nonce"] is not None and row["key_ciphertext"] is not None
            assert secret_key.encode() not in bytes(row["key_ciphertext"])
            # AAD 绑定 user_id：其他用户无法解出该密文
            with pytest.raises(Exception):
                agent_crypto.decrypt_secret(path, "another-user-id", row["key_nonce"], row["key_ciphertext"])

        # 3. 更换域名而不重新提交 API Key 必须被拒绝（防改 URL 偷 Key）
        exfil = client.put(
            "/api/agent/config",
            json={
                "base_url": "https://evil.example.com/v1",
                "api_format": "auto",
                "model": "deepseek-chat",
                "use_proxy": True,
                "write_mode": "smart",
            },
            headers=h,
        )
        assert exfil.status_code == 422
        assert "重新填写 API Key" in exfil.json()["detail"]

        # 模型拉取同样禁止跨域名复用旧 Key
        exfil_models = client.post(
            "/api/agent/config/models",
            json={"base_url": "https://evil.example.com/v1"},
            headers=h,
        )
        assert exfil_models.status_code == 422

        # 4. 允许本地 LLM 环境变量开关放行本机回环
        monkeypatch.setenv("ALLOW_LOCAL_LLM", "1")
        url, _ = agent_crypto.validate_provider_url("http://127.0.0.1:11434/v1")
        assert url == "http://127.0.0.1:11434/v1"

        # 5. 备份恢复与离线重置密码联动清除已存加密密钥
        backup_file = str(tmp_path / "snap.sqlite3")
        db.backup(path, backup_file)
        security.reset_password(path, "void_agent", secrets.token_urlsafe(24))
        with db.reading(path) as c:
            row = c.execute("SELECT key_ciphertext, key_hint FROM agent_configs WHERE user_id=?", (data["user_id"],)).fetchone()
            assert row["key_ciphertext"] is None and row["key_hint"] == ""

    # 恢复备份也清除恢复库里的密文
    admin.restore(path, backup_file)
    with db.reading(path) as c:
        row = c.execute("SELECT key_ciphertext, key_hint FROM agent_configs WHERE user_id=?", (data["user_id"],)).fetchone()
        assert row["key_ciphertext"] is None and row["key_hint"] == ""


def test_tools_smart_mode_reconciliation_analysis_and_isolation(tmp_path):
    path, client = _make_client(tmp_path)
    with client:
        u1 = _seed_user_ledger(path, client, "owner_one")
        lid = u1["ledger"]["id"]
        acc_id = u1["account"]["id"]
        exp_cat_id = u1["exp_cat"]["id"]

        # 创建第二个用户，验证越权拦截
        u2_id = security.create_user(path, "owner_two", secrets.token_urlsafe(24))
        res_err, _, _ = agent_tools.dispatch_tool(
            path, u2_id, "smart", "search_transactions", {"ledger_id": lid}
        )
        assert "无权访问" in res_err["error"]

        # 1. smart 模式单笔流水直接入账并产出 transaction_recorded 卡片
        rec_res, rec_cards, mutated = agent_tools.dispatch_tool(
            path,
            u1["user_id"],
            "smart",
            "record_transactions",
            {
                "ledger_id": lid,
                "items": [
                    {
                        "kind": "expense",
                        "date": "2026-12-10",
                        "amount": "30.25",
                        "source_account_id": acc_id,
                        "category_id": exp_cat_id,
                        "memo": "超市水果",
                    }
                ],
            },
        )
        assert mutated is True
        assert rec_res["status"] == "executed"
        assert len(rec_cards) == 1 and rec_cards[0]["type"] == "transaction_recorded"

        # 2. smart 模式批量（2 笔）进入待确认预览卡，确认前不落库，确认后落库
        batch_res, batch_cards, batch_mut = agent_tools.dispatch_tool(
            path,
            u1["user_id"],
            "smart",
            "record_transactions",
            {
                "ledger_id": lid,
                "items": [
                    {"kind": "expense", "date": "2026-11-15", "amount": "20.00", "source_account_id": acc_id, "category_id": exp_cat_id, "memo": "上月奶茶"},
                    {"kind": "expense", "date": "2026-12-11", "amount": "10.00", "source_account_id": acc_id, "category_id": exp_cat_id, "memo": "早餐"},
                ],
            },
        )
        assert batch_mut is False
        assert batch_res["status"] == "pending_confirmation"
        action_id = batch_cards[0]["action_id"]

        # 确认执行
        conf = client.post(f"/api/agent/actions/{action_id}/confirm", headers=u1["headers"])
        assert conf.status_code == 200, conf.text
        assert conf.json()["status"] == "executed"
        # 幂等重复确认不重复记账
        conf2 = client.post(f"/api/agent/actions/{action_id}/confirm", headers=u1["headers"])
        assert conf2.status_code == 200 and conf2.json()["already_executed"] is True

        # 3. 精确整数分统计与环比分析（12月 40.25 vs 11月 20.00 -> +20.25 / +101.2% or +101.3%）
        ana, _, _ = agent_tools.dispatch_tool(
            path,
            u1["user_id"],
            "smart",
            "analyze_finances",
            {
                "scope": "ledger",
                "ledger_id": lid,
                "start_date": "2026-12-01",
                "end_date": "2026-12-31",
                "compare_previous_period": True,
            },
        )
        assert ana["total"]["net_expense"] == "40.25"
        assert ana["previous_period"]["total"]["net_expense"] == "20.00"
        assert ana["previous_period"]["delta"]["net_expense"] == "20.25"

        # 4. 对账补差：当前余额 100.00 - 30.25 - 20.00 - 10.00 = 39.75，目标对齐到 50.00 -> 补收入 +10.25
        recon_res, recon_cards, recon_mut = agent_tools.dispatch_tool(
            path,
            u1["user_id"],
            "smart",
            "reconcile_account_balance",
            {"ledger_id": lid, "account_id": acc_id, "actual_balance": "50.00", "date": "2026-12-12"},
        )
        assert recon_mut is False
        assert recon_res["book_balance"] == "39.75"
        assert recon_res["diff"] == "10.25"
        assert recon_res["adjustment_kind"] == "income"
        r_conf = client.post(f"/api/agent/actions/{recon_cards[0]['action_id']}/confirm", headers=u1["headers"])
        assert r_conf.status_code == 200

        # 再次对账 50.00 -> already_balanced
        recon_zero, _, _ = agent_tools.dispatch_tool(
            path,
            u1["user_id"],
            "smart",
            "reconcile_account_balance",
            {"ledger_id": lid, "account_id": acc_id, "actual_balance": "50.00", "date": "2026-12-12"},
        )
        assert recon_zero["already_balanced"] is True

        # 5. 备注/分类关键词搜索
        srch_memo, _, _ = agent_tools.dispatch_tool(
            path, u1["user_id"], "smart", "search_transactions", {"ledger_id": lid, "keyword": "超市"}
        )
        assert srch_memo["total_matched"] == 1 and srch_memo["items"][0]["amount"] == "30.25"
        srch_cat, _, _ = agent_tools.dispatch_tool(
            path, u1["user_id"], "smart", "search_transactions", {"ledger_id": lid, "keyword": "水果"}
        )
        assert srch_cat["total_matched"] == 3


def test_chat_sse_tool_loop_memories_skills_and_200k_compaction(tmp_path, monkeypatch):
    path, client = _make_client(tmp_path)
    with client:
        u1 = _seed_user_ledger(path, client, "chat_owner")
        h = u1["headers"]
        lid = u1["ledger"]["id"]
        acc_id = u1["account"]["id"]
        exp_cat_id = u1["exp_cat"]["id"]

        # 保存模型配置
        r = client.put(
            "/api/agent/config",
            json={
                "base_url": "https://api.openai.com/v1",
                "api_format": "openai",
                "model": "gpt-4.1-mini",
                "api_key": "sk-mock-key-123456",
                "use_proxy": False,
                "write_mode": "smart",
            },
            headers=h,
        )
        assert r.status_code == 200

        # 验证内置 Skills + 自定义 Skill CRUD + 长期记忆 CRUD
        skills_res = client.get("/api/agent/skills").json()["items"]
        assert len(skills_res) >= 6
        assert any(s["name"] == "quick-bookkeeping" and s["builtin"] for s in skills_res)

        dup_builtin = client.post(
            "/api/agent/skills",
            json={"name": "quick-bookkeeping", "description": "dup", "instructions": "x"},
            headers=h,
        )
        assert dup_builtin.status_code == 409

        created_skill = client.post(
            "/api/agent/skills",
            json={"name": "coffee-rule", "description": "咖啡专项归类", "instructions": "所有咖啡一律归入餐饮水果"},
            headers=h,
        )
        assert created_skill.status_code == 201
        loaded, _, _ = agent_tools.dispatch_tool(path, u1["user_id"], "smart", "load_skill", {"skill_name": "coffee-rule"})
        assert "咖啡" in loaded["instructions"]

        mem = client.post(
            "/api/agent/memories",
            json={"category": "mapping", "content": "零钱痛指代零钱通"},
            headers=h,
        )
        assert mem.status_code == 201

        # Mock 流式 LLM：第 1 步调用 record_transactions，第 2 步回复确认结果
        call_step = {"n": 0}

        async def fake_stream(**kwargs):
            call_step["n"] += 1
            if call_step["n"] == 1:
                assert "零钱痛指代零钱通" in kwargs["system_prompt"]
                yield {
                    "type": "done",
                    "text": "",
                    "tool_calls": [
                        {
                            "id": "call_1",
                            "name": "record_transactions",
                            "arguments": {
                                "ledger_id": lid,
                                "items": [
                                    {
                                        "kind": "expense",
                                        "date": "2026-12-12",
                                        "amount": "3.00",
                                        "source_account_id": acc_id,
                                        "category_id": exp_cat_id,
                                        "memo": "水果",
                                    }
                                ],
                            },
                        }
                    ],
                    "usage": {"prompt_tokens": 1200, "completion_tokens": 80, "total_tokens": 1280},
                    "finish_reason": "tool_calls",
                }
            else:
                yield {"type": "text_delta", "text": "已为你记入 **3.00 元** 水果支出。"}
                yield {
                    "type": "done",
                    "text": "已为你记入 **3.00 元** 水果支出。",
                    "tool_calls": [],
                    "usage": {"prompt_tokens": 1500, "completion_tokens": 30, "total_tokens": 1530},
                    "finish_reason": "stop",
                }

        async def fake_complete(**kwargs):
            return {"text": "## 历史摘要\n- 之前记录了零钱通水果 3.00 元。", "usage": {"total_tokens": 120}}

        monkeypatch.setattr(agent_llm, "stream_completion", fake_stream)
        monkeypatch.setattr(agent_llm, "complete_text", fake_complete)

        resp = client.post(
            "/api/agent/chat",
            json={"message": "零钱痛水果3元", "active_ledger_id": lid},
            headers=h,
        )
        assert resp.status_code == 200
        events = [
            json.loads(line[5:].strip())
            for line in resp.text.splitlines()
            if line.startswith("data:")
        ]
        assert any(e["type"] == "tool_end" and e["mutated"] is True for e in events)
        done_evt = next(e for e in events if e["type"] == "done")
        assert done_evt["mutated"] is True
        assert done_evt["message"]["cards"][0]["amount"] == "3.00"

        # 写入多轮历史并模拟超过 200k tokens，验证自动压缩触发且保留长期记忆
        with db.transaction(path) as c:
            for idx in range(8):
                c.execute(
                    "INSERT INTO agent_messages(user_id,role,content,token_estimate,compacted,created_at) VALUES(?,?,?,?,0,?)",
                    (u1["user_id"], "user", f"历史提问 {idx}", 200, db.now()),
                )
                c.execute(
                    "INSERT INTO agent_messages(user_id,role,content,token_estimate,compacted,created_at) VALUES(?,?,?,?,0,?)",
                    (u1["user_id"], "assistant", f"历史回复 {idx}", 200, db.now()),
                )
            c.execute(
                "UPDATE agent_sessions SET last_prompt_tokens=205000 WHERE user_id=?",
                (u1["user_id"],),
            )

        call_step["n"] = 10  # 直接走文本回复分支
        resp2 = client.post(
            "/api/agent/chat",
            json={"message": "继续帮我看看", "active_ledger_id": lid},
            headers=h,
        )
        assert resp2.status_code == 200
        events2 = [
            json.loads(line[5:].strip())
            for line in resp2.text.splitlines()
            if line.startswith("data:")
        ]
        assert any(e["type"] == "compacted" and e["compaction_count"] == 1 for e in events2)

        sess = client.get("/api/agent/session").json()
        assert sess["compaction_count"] == 1
        assert "历史摘要" in sess["summary"]
        assert sess["context_tokens"] < agent_runtime.CONTEXT_LIMIT_TOKENS
        # 长期记忆丝毫不受 200k 压缩影响
        mems = client.get("/api/agent/memories").json()["items"]
        assert any(m["content"] == "零钱痛指代零钱通" for m in mems)


def test_prompt_cache_prefix_stability_across_ledger_switch(tmp_path, monkeypatch):
    path, client = _make_client(tmp_path)
    with client:
        u1 = _seed_user_ledger(path, client, "cache_owner")
        h = u1["headers"]
        lid1 = u1["ledger"]["id"]
        lid2 = client.post("/api/ledgers", json={"name": "学习账本", "currency": "CNY"}, headers=h).json()["id"]

        client.put(
            "/api/agent/config",
            json={
                "base_url": "https://api.openai.com/v1",
                "api_format": "openai",
                "model": "gpt-4.1-mini",
                "api_key": "sk-mock-cache-123456",
                "write_mode": "smart",
            },
            headers=h,
        )

        captured: list[dict] = []

        async def capture_stream(**kwargs):
            captured.append({"system": kwargs["system_prompt"], "messages": kwargs["messages"]})
            yield {"type": "text_delta", "text": "收到。"}
            yield {
                "type": "done",
                "text": "收到。",
                "tool_calls": [],
                "usage": {"prompt_tokens": 800, "completion_tokens": 10, "total_tokens": 810},
                "finish_reason": "stop",
            }

        monkeypatch.setattr(agent_llm, "stream_completion", capture_stream)

        assert client.post("/api/agent/chat", json={"message": "第一句", "active_ledger_id": lid1}, headers=h).status_code == 200
        assert client.post("/api/agent/chat", json={"message": "第二句", "active_ledger_id": lid2}, headers=h).status_code == 200

        assert len(captured) == 2
        # 切换账本后 System Prompt 逐字一致，保证 KV Cache 前缀命中
        assert captured[0]["system"] == captured[1]["system"]
        assert "日常账本" not in captured[0]["system"] and "学习账本" not in captured[1]["system"]

        # 第 1 轮用户消息在后续轮次中保持原快照不可变，第 2 轮末尾注入新账本与时间戳
        m1_in_turn1 = captured[0]["messages"][0]["content"]
        m1_in_turn2 = captured[1]["messages"][0]["content"]
        m2_in_turn2 = captured[1]["messages"][2]["content"]
        assert m1_in_turn1 == m1_in_turn2
        assert "<runtime_context>" in m1_in_turn1 and "日常账本" in m1_in_turn1 and "当前时间（北京时间 UTC+8）" in m1_in_turn1
        assert "<runtime_context>" in m2_in_turn2 and "学习账本" in m2_in_turn2

        # 前端会话历史中不暴露 <runtime_context> 原始标签
        timeline = client.get("/api/agent/session").json()["messages"]
        user_texts = [m["content"] for m in timeline if m["role"] == "user"]
        assert user_texts == ["第一句", "第二句"]


def test_custom_context_limit_triggers_auto_compaction(tmp_path, monkeypatch):
    path, client = _make_client(tmp_path)
    with client:
        u1 = _seed_user_ledger(path, client, "limit_owner")
        h = u1["headers"]
        lid = u1["ledger"]["id"]

        res = client.put(
            "/api/agent/config",
            json={
                "base_url": "https://api.openai.com/v1",
                "api_format": "openai",
                "model": "deepseek-chat",
                "api_key": "sk-custom-limit-1234",
                "write_mode": "smart",
                "context_limit": 64000,
            },
            headers=h,
        )
        assert res.status_code == 200
        assert res.json()["context_limit"] == 64000
        assert client.get("/api/agent/session").json()["context_limit"] == 64000

        with db.transaction(path) as c:
            for idx in range(7):
                c.execute(
                    "INSERT INTO agent_messages(user_id,role,content,token_estimate,compacted,created_at) VALUES(?,?,?,?,0,?)",
                    (u1["user_id"], "user", f"对话 {idx}", 100, db.now()),
                )
                c.execute(
                    "INSERT INTO agent_messages(user_id,role,content,token_estimate,compacted,created_at) VALUES(?,?,?,?,0,?)",
                    (u1["user_id"], "assistant", f"回复 {idx}", 100, db.now()),
                )
            c.execute("UPDATE agent_sessions SET last_prompt_tokens=65000 WHERE user_id=?", (u1["user_id"],))

        async def fake_stream(**kwargs):
            yield {"type": "text_delta", "text": "已处理"}
            yield {"type": "done", "text": "已处理", "tool_calls": [], "usage": {"total_tokens": 5000}, "finish_reason": "stop"}

        async def fake_complete(**kwargs):
            return {"text": "自定义 64k 阈值触发的摘要", "usage": {"total_tokens": 100}}

        monkeypatch.setattr(agent_llm, "stream_completion", fake_stream)
        monkeypatch.setattr(agent_llm, "complete_text", fake_complete)

        resp = client.post("/api/agent/chat", json={"message": "测试自定义阈值", "active_ledger_id": lid}, headers=h)
        assert resp.status_code == 200
        events = [json.loads(line[5:].strip()) for line in resp.text.splitlines() if line.startswith("data:")]
        assert any(e["type"] == "compacted" and e["context_limit"] == 64000 for e in events)

"""AI 财务 Agent 完整测试：加密防泄密、SSRF 拦截、12 Tools、对账补差、分级确认与 >200k 压缩。"""
from __future__ import annotations

import json
import secrets

from fastapi.testclient import TestClient
import pytest

from finance_manager import agent_crypto, agent_llm, agent_runtime, agent_tools, agent_web, db, security
from finance_manager.api import create_app


@pytest.fixture(autouse=True)
def _isolate_env(tmp_path, monkeypatch):
    monkeypatch.setenv("ENV_FILE", str(tmp_path / "isolated.env"))
    for key in (
        "LLM_BASE_URL",
        "LLM_API_KEY",
        "LLM_MODEL",
        "LLM_REASONING_EFFORT",
        "LLM_API_FORMAT",
        "LLM_USE_PROXY",
        "ALLOW_LOCAL_LLM",
        "AGENT_PROXY_URL",
        "WEB_SEARCH_ENABLED",
        "EXA_API_KEY",
        "WEB_SEARCH_MCP_URL",
        "WEB_SEARCH_USE_PROXY",
    ):
        monkeypatch.delenv(key, raising=False)


def _write_env(tmp_path, lines: list[str]) -> None:
    (tmp_path / "isolated.env").write_text("\n".join(lines) + "\n", encoding="utf-8")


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


def test_env_only_llm_config_ssrf_and_no_web_key_input(tmp_path, monkeypatch):
    path, client = _make_client(tmp_path)
    with client:
        data = _seed_user_ledger(path, client)
        h = data["headers"]

        # 1. 未配置 .env 时返回待配置状态
        init_cfg = client.get("/api/agent/config")
        assert init_cfg.status_code == 200
        assert init_cfg.json()["configured"] is False
        assert init_cfg.json()["env_ready"] is False

        # 2. 网页端不允许传入 base_url 或 api_key，已移除 Key 删除入口
        reject_url = client.put(
            "/api/agent/config",
            json={"base_url": "https://evil.example.com/v1", "api_key": "sk-evil", "model": "m", "write_mode": "smart"},
            headers=h,
        )
        assert reject_url.status_code == 422
        assert client.delete("/api/agent/config/key", headers=h).status_code in (404, 405)

        # 3. .env 中配置 SSRF 或非 HTTPS 地址会被自动拦截并暴露可读错误
        for bad_url in (
            "http://api.openai.com/v1",
            "http://127.0.0.1:8080/v1",
            "https://127.0.0.1/v1",
            "https://169.254.169.254/latest/meta-data",
            "https://192.168.1.10/v1",
            "https://localhost/v1",
        ):
            _write_env(tmp_path, [f"LLM_BASE_URL={bad_url}", "LLM_API_KEY=sk-test123456", "LLM_MODEL=m"])
            res = client.get("/api/agent/config")
            assert res.status_code == 200
            body = res.json()
            assert body["env_ready"] is False, f"{bad_url} should be blocked"
            assert body["config_error"], f"{bad_url} should report config_error"

        # 4. 本地 .env 填写合法供应商后实时生效（无需重启），且仅回显脱敏尾号、绝不入库
        secret_key = "sk-live-supersecret9876"
        _write_env(
            tmp_path,
            [
                "# 本地 LLM 配置",
                'LLM_BASE_URL="https://api.deepseek.com/v1"',
                f"LLM_API_KEY={secret_key}  # 行尾注释",
                "LLM_MODEL=deepseek-chat",
                "LLM_API_FORMAT=openai",
                "LLM_USE_PROXY=1",
            ],
        )
        cfg_res = client.get("/api/agent/config")
        assert cfg_res.status_code == 200
        pub = cfg_res.json()
        assert pub["configured"] is True
        assert pub["env_ready"] is True
        assert pub["base_url"] == "https://api.deepseek.com/v1"
        assert pub["model"] == "deepseek-chat"
        assert pub["default_model"] == "deepseek-chat"
        assert pub["has_key"] is True
        assert pub["key_hint"] == "sk-••••9876"
        assert pub["use_proxy"] is True
        assert secret_key not in cfg_res.text

        # 网页仅可保存模型覆盖、写模式与压缩阈值，数据库不留密钥与 URL
        saved = client.put(
            "/api/agent/config",
            json={"model": "deepseek-reasoner", "write_mode": "confirm_all", "context_limit": 128000},
            headers=h,
        )
        assert saved.status_code == 200
        assert saved.json()["model"] == "deepseek-reasoner"
        assert saved.json()["write_mode"] == "confirm_all"
        assert saved.json()["context_limit"] == 128000
        assert secret_key not in saved.text

        with db.reading(path) as c:
            row = c.execute("SELECT * FROM agent_configs WHERE user_id=?", (data["user_id"],)).fetchone()
            assert row["base_url"] == ""
            assert row["key_nonce"] is None and row["key_ciphertext"] is None and row["key_hint"] == ""

        # 5. 允许本地 LLM 开关在 .env 中生效并放行本机回环
        _write_env(
            tmp_path,
            [
                "ALLOW_LOCAL_LLM=1",
                "LLM_BASE_URL=http://127.0.0.1:11434/v1",
                "LLM_API_KEY=ollama-local",
                "LLM_MODEL=qwen3",
            ],
        )
        local_cfg = client.get("/api/agent/config").json()
        assert local_cfg["env_ready"] is True
        assert local_cfg["base_url"] == "http://127.0.0.1:11434/v1"

        # 6. 进程环境变量优先于 .env 文件
        monkeypatch.setenv("LLM_MODEL", "env-priority-model")
        # 清空模型覆盖以跟随默认
        cleared = client.put(
            "/api/agent/config",
            json={"model": "", "write_mode": "smart", "context_limit": 200000},
            headers=h,
        )
        assert cleared.status_code == 200
        assert cleared.json()["model"] == "env-priority-model"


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

        # 在 .env 配置模型供应商，网页仅调整运行策略
        _write_env(
            tmp_path,
            [
                "LLM_BASE_URL=https://api.openai.com/v1",
                "LLM_API_FORMAT=openai",
                "LLM_MODEL=gpt-4.1-mini",
                "LLM_API_KEY=sk-mock-key-123456",
            ],
        )
        r = client.put(
            "/api/agent/config",
            json={"model": "gpt-4.1-mini", "write_mode": "smart", "context_limit": 200000},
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

        _write_env(
            tmp_path,
            [
                "LLM_BASE_URL=https://api.openai.com/v1",
                "LLM_API_FORMAT=openai",
                "LLM_MODEL=gpt-4.1-mini",
                "LLM_API_KEY=sk-mock-cache-123456",
            ],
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

        _write_env(
            tmp_path,
            [
                "LLM_BASE_URL=https://api.openai.com/v1",
                "LLM_API_FORMAT=openai",
                "LLM_MODEL=deepseek-chat",
                "LLM_API_KEY=sk-custom-limit-1234",
            ],
        )
        res = client.put(
            "/api/agent/config",
            json={
                "model": "deepseek-chat",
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


def test_agent_empty_reply_errors_and_retry_reuses_user_message(tmp_path, monkeypatch):
    """上游返回空响应或 SSE 流内错误时必须报错不落库，且 retry_last=True 复用上一条用户消息。"""
    monkeypatch.setenv("LLM_BASE_URL", "https://api.deepseek.com/v1")
    monkeypatch.setenv("LLM_API_KEY", "sk-test-empty-retry-1234")
    monkeypatch.setenv("LLM_MODEL", "deepseek-chat")
    monkeypatch.setenv("LLM_API_FORMAT", "openai")
    path, client = _make_client(tmp_path, name="agent_empty_retry.db")

    with client:
        seeded = _seed_user_ledger(path, client)
        h = seeded["headers"]
        lid = seeded["ledger"]["id"]

        # 1. 上游返回空正文且无工具调用 -> 必须发 error 事件且绝不保存“已完成处理。”
        async def fake_empty_stream(**kwargs):
            yield {
                "type": "done",
                "text": "",
                "tool_calls": [],
                "usage": {"prompt_tokens": 100, "completion_tokens": 0, "total_tokens": 100},
                "finish_reason": "stop",
                "saw_reasoning": False,
            }

        monkeypatch.setattr(agent_llm, "stream_completion", fake_empty_stream)
        resp1 = client.post("/api/agent/chat", json={"message": "我现在还有多少钱", "active_ledger_id": lid}, headers=h)
        assert resp1.status_code == 200
        events1 = [json.loads(line[5:].strip()) for line in resp1.text.splitlines() if line.startswith("data:")]
        assert any(e["type"] == "error" and "未返回任何内容" in e["message"] for e in events1)
        assert not any(e["type"] == "done" for e in events1)

        sess_after_err = client.get("/api/agent/session").json()
        assert len(sess_after_err["messages"]) == 1
        assert sess_after_err["messages"][0]["role"] == "user"
        assert sess_after_err["messages"][0]["content"] == "我现在还有多少钱"

        # 2. 点击重新发送（retry_last=True）-> 复用上一条用户消息，不重复插入，且正常拿到回复
        async def fake_ok_stream(**kwargs):
            yield {"type": "text_delta", "text": "你当前总余额为 39.75 元。"}
            yield {
                "type": "done",
                "text": "你当前总余额为 39.75 元。",
                "tool_calls": [],
                "usage": {"prompt_tokens": 120, "completion_tokens": 20, "total_tokens": 140},
                "finish_reason": "stop",
                "saw_reasoning": False,
            }

        monkeypatch.setattr(agent_llm, "stream_completion", fake_ok_stream)
        resp2 = client.post(
            "/api/agent/chat",
            json={"message": "我现在还有多少钱", "active_ledger_id": lid, "retry_last": True},
            headers=h,
        )
        assert resp2.status_code == 200
        events2 = [json.loads(line[5:].strip()) for line in resp2.text.splitlines() if line.startswith("data:")]
        assert any(e["type"] == "done" and "39.75" in e["message"]["content"] for e in events2)

        sess_after_retry = client.get("/api/agent/session").json()
        assert [m["role"] for m in sess_after_retry["messages"]] == ["user", "assistant"]
        assert sess_after_retry["messages"][0]["id"] == sess_after_err["messages"][0]["id"]


def test_openai_sse_inline_error_raises_domain_error(monkeypatch):
    """OpenAI 200 SSE 流内夹带 error JSON 时必须抛出 DomainError，不得静默吞错。"""
    import asyncio
    from finance_manager.models import DomainError

    class _FakeResp:
        status_code = 200
        headers = {"content-type": "text/event-stream"}

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def aiter_lines(self):
            yield 'data: {"error":{"code":4011,"message":"rate limit exceeded for sk-secret-key"}}'

    class _FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        def stream(self, *args, **kwargs):
            return _FakeResp()

    monkeypatch.setattr(agent_llm, "_http_client", lambda use_proxy: _FakeClient())
    monkeypatch.setattr(agent_crypto, "validate_provider_url", lambda url, use_proxy=False: (url, "1.1.1.1"))

    async def _collect():
        out = []
        async for evt in agent_llm.stream_completion(
            base_url="https://api.example.com/v1",
            api_key="sk-secret-key",
            model="demo-model",
            system_prompt="sys",
            messages=[{"role": "user", "content": "hi"}],
            api_format="openai",
        ):
            out.append(evt)
        return out

    with pytest.raises(DomainError) as exc_info:
        asyncio.run(_collect())
    assert "4011" in exc_info.value.message
    assert "rate limit exceeded" in exc_info.value.message
    assert "sk-secret-key" not in exc_info.value.message


def test_agent_tool_card_preserved_on_step2_error_and_retry_resumes_from_tool(tmp_path, monkeypatch):
    """记账工具成功出卡后第 2 步模型报错：流水与卡片必须保留，刷新可见，retry_last=True 从 tool 续跑且卡片不消失。"""
    from finance_manager.models import DomainError

    monkeypatch.setenv("LLM_BASE_URL", "https://api.deepseek.com/v1")
    monkeypatch.setenv("LLM_API_KEY", "sk-test-tool-resume-1234")
    monkeypatch.setenv("LLM_MODEL", "deepseek-chat")
    monkeypatch.setenv("LLM_API_FORMAT", "openai")
    path, client = _make_client(tmp_path, name="agent_tool_resume.db")

    with client:
        seeded = _seed_user_ledger(path, client)
        h = seeded["headers"]
        lid = seeded["ledger"]["id"]
        acc_id = seeded["account"]["id"]
        exp_cat_id = seeded["exp_cat"]["id"]

        step_counter = {"n": 0}
        seen_tail_roles: list[str] = []

        async def fake_stream(**kwargs):
            step_counter["n"] += 1
            seen_tail_roles.append(kwargs["messages"][-1]["role"])
            if step_counter["n"] == 1:
                # 第 1 步：调用 record_transactions 成功落库并生成卡片
                yield {
                    "type": "done",
                    "text": "",
                    "tool_calls": [
                        {
                            "id": "call_rec_1",
                            "name": "record_transactions",
                            "arguments": {
                                "ledger_id": lid,
                                "items": [
                                    {
                                        "kind": "expense",
                                        "date": "2026-12-20",
                                        "amount": "15.50",
                                        "source_account_id": acc_id,
                                        "category_id": exp_cat_id,
                                        "memo": "午饭",
                                    }
                                ],
                            },
                        }
                    ],
                    "usage": {"prompt_tokens": 200, "completion_tokens": 40, "total_tokens": 240},
                    "finish_reason": "tool_calls",
                    "saw_reasoning": False,
                }
            elif step_counter["n"] == 2:
                # 第 2 步：模型总结时触发限流错误
                raise DomainError("模型服务限流（HTTP 429）", 502)
            else:
                # 第 3 步（用户点重新发送续跑）：直接接着 tool 结果完成总结，不重复记账
                yield {"type": "text_delta", "text": "已为你记好 15.50 元午饭支出。"}
                yield {
                    "type": "done",
                    "text": "已为你记好 15.50 元午饭支出。",
                    "tool_calls": [],
                    "usage": {"prompt_tokens": 260, "completion_tokens": 20, "total_tokens": 280},
                    "finish_reason": "stop",
                    "saw_reasoning": False,
                }

        monkeypatch.setattr(agent_llm, "stream_completion", fake_stream)

        # 首次发送：第 1 步出卡，第 2 步报错
        resp1 = client.post("/api/agent/chat", json={"message": "零钱通午饭15.5", "active_ledger_id": lid}, headers=h)
        assert resp1.status_code == 200
        events1 = [json.loads(line[5:].strip()) for line in resp1.text.splitlines() if line.startswith("data:")]
        assert any(e["type"] == "tool_end" and e["cards"][0]["amount"] == "15.50" for e in events1)
        assert any(e["type"] == "error" and "429" in e["message"] for e in events1)

        # 刷新会话视图：未收尾的 tool 卡片必须完整保留并带 error 提示，且账本已有 1 笔流水
        sess_mid = client.get("/api/agent/session").json()
        assert [m["role"] for m in sess_mid["messages"]] == ["user", "assistant"]
        assert sess_mid["messages"][1]["cards"][0]["type"] == "transaction_recorded"
        assert sess_mid["messages"][1]["cards"][0]["amount"] == "15.50"
        assert sess_mid["messages"][1].get("error")
        txs_mid = client.get(f"/api/ledgers/{lid}/transactions").json()["items"]
        assert len(txs_mid) == 1

        # 点重新发送（retry_last=True）：直接从末尾 tool 续跑，不重复插用户消息，且保留原卡片
        resp2 = client.post(
            "/api/agent/chat",
            json={"message": "零钱通午饭15.5", "active_ledger_id": lid, "retry_last": True},
            headers=h,
        )
        assert resp2.status_code == 200
        events2 = [json.loads(line[5:].strip()) for line in resp2.text.splitlines() if line.startswith("data:")]
        done2 = next(e for e in events2 if e["type"] == "done")
        assert "15.50" in done2["message"]["content"]
        assert len(done2["message"]["cards"]) == 1
        assert done2["message"]["cards"][0]["amount"] == "15.50"
        assert seen_tail_roles == ["user", "tool", "tool"]

        # 续跑完成后的最终会话与账本：只有 1 条 user、1 条 assistant（含卡片）、1 笔流水
        sess_final = client.get("/api/agent/session").json()
        assert [m["role"] for m in sess_final["messages"]] == ["user", "assistant"]
        assert sess_final["messages"][1]["cards"][0]["amount"] == "15.50"
        assert not sess_final["messages"][1].get("error")
        txs_final = client.get(f"/api/ledgers/{lid}/transactions").json()["items"]
        assert len(txs_final) == 1


def test_agent_image_upload_multimodal_skill_and_retry(tmp_path, monkeypatch):
    """支持纯图上传记账、OpenAI/Anthropic 多模态协议转换、重试保图、非法图片拦截与 image-bookkeeping Skill。"""
    import base64
    from finance_manager.models import DomainError

    monkeypatch.setenv("LLM_BASE_URL", "https://api.deepseek.com/v1")
    monkeypatch.setenv("LLM_API_KEY", "sk-test-image-bookkeeping-1234")
    monkeypatch.setenv("LLM_MODEL", "gpt-4o-mini")
    monkeypatch.setenv("LLM_API_FORMAT", "openai")
    path, client = _make_client(tmp_path, name="agent_images.db")

    # 1x1 透明 PNG
    png_bytes = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="
    )
    png_b64 = base64.b64encode(png_bytes).decode("ascii")

    # 校验 OpenAI 与 Anthropic 多模态消息序列化格式
    sample_msgs = [
        {
            "role": "user",
            "content": "帮我记账",
            "images": [{"media_type": "image/png", "data": png_b64, "name": "bill.png"}],
        }
    ]
    oa_msgs = agent_llm._to_openai_messages("sys", sample_msgs)
    assert isinstance(oa_msgs[1]["content"], list)
    assert oa_msgs[1]["content"][0] == {"type": "text", "text": "帮我记账"}
    assert oa_msgs[1]["content"][1]["type"] == "image_url"
    assert oa_msgs[1]["content"][1]["image_url"]["url"] == f"data:image/png;base64,{png_b64}"

    anth_msgs = agent_llm._to_anthropic_messages(sample_msgs)
    assert anth_msgs[0]["content"][0]["type"] == "image"
    assert anth_msgs[0]["content"][0]["source"] == {
        "type": "base64",
        "media_type": "image/png",
        "data": png_b64,
    }
    assert anth_msgs[0]["content"][-1] == {"type": "text", "text": "帮我记账"}

    with client:
        seeded = _seed_user_ledger(path, client, "vision_owner")
        h = seeded["headers"]
        lid = seeded["ledger"]["id"]

        # 1. 内置 image-bookkeeping Skill 可见且可加载，包含账户与支出类型关键词规则
        skills = client.get("/api/agent/skills").json()["items"]
        assert any(s["name"] == "image-bookkeeping" and s["builtin"] for s in skills)
        loaded_skill, _, _ = agent_tools.dispatch_tool(
            path, seeded["user_id"], "smart", "load_skill", {"skill_name": "image-bookkeeping"}
        )
        assert "账户关键词" in loaded_skill["instructions"]
        assert "支出与收入类型关键词" in loaded_skill["instructions"]

        # 2. 伪造非图片字节流必须被拒绝
        fake_b64 = base64.b64encode(b"<svg onload=alert(1)>").decode("ascii")
        bad_resp = client.post(
            "/api/agent/chat",
            json={
                "message": "记账",
                "images": [{"media_type": "image/png", "data": fake_b64, "name": "evil.png"}],
                "active_ledger_id": lid,
            },
            headers=h,
        )
        assert bad_resp.status_code == 200
        bad_events = [json.loads(line[5:].strip()) for line in bad_resp.text.splitlines() if line.startswith("data:")]
        assert any(e["type"] == "error" and "不是有效" in e["message"] for e in bad_events)

        # 3. 仅传图片不写文字：首次上游失败，重试时必须保留已存图片且不重复插用户消息
        calls: list[list[dict]] = []

        async def fake_vision_stream(**kwargs):
            calls.append(kwargs["messages"])
            if len(calls) == 1:
                raise DomainError("模型限流，请稍后重试", 502)
            yield {"type": "text_delta", "text": "已识别支付截图。"}
            yield {
                "type": "done",
                "text": "已识别支付截图。",
                "tool_calls": [],
                "usage": {"prompt_tokens": 1350, "completion_tokens": 20, "total_tokens": 1370},
                "finish_reason": "stop",
                "saw_reasoning": False,
            }

        monkeypatch.setattr(agent_llm, "stream_completion", fake_vision_stream)

        r1 = client.post(
            "/api/agent/chat",
            json={
                "message": "",
                "images": [{"media_type": "image/png", "data": png_b64, "name": "wechat.png"}],
                "active_ledger_id": lid,
            },
            headers=h,
        )
        assert r1.status_code == 200
        ev1 = [json.loads(line[5:].strip()) for line in r1.text.splitlines() if line.startswith("data:")]
        assert any(e["type"] == "error" for e in ev1)
        assert len(calls[0][0]["images"]) == 1

        # 刷新会话可见已上传图片元数据与独立 URL（不再内联 Base64）
        sess1 = client.get("/api/agent/session").json()
        assert len(sess1["messages"]) == 1
        assert sess1["messages"][0]["role"] == "user"
        assert len(sess1["messages"][0]["images"]) == 1
        img_meta = sess1["messages"][0]["images"][0]
        assert img_meta["media_type"] == "image/png"
        assert img_meta["name"] == "wechat.png"
        assert "data" not in img_meta
        img_url = img_meta["url"]
        assert img_url == f"/api/agent/messages/{sess1['messages'][0]['id']}/images/0"

        # 独立图片端点返回原始 PNG 且仅允许浏览器私有永久缓存（禁止 CDN 缓存）
        img_resp = client.get(img_url)
        assert img_resp.status_code == 200
        assert img_resp.headers["content-type"] == "image/png"
        assert img_resp.headers["cache-control"] == "private, max-age=31536000, immutable"
        assert img_resp.headers["x-content-type-options"] == "nosniff"
        assert img_resp.content == base64.b64decode(png_b64)

        # 越界索引返回 404 且严格 no-store
        bad_idx = client.get(f"/api/agent/messages/{sess1['messages'][0]['id']}/images/9")
        assert bad_idx.status_code == 404
        assert bad_idx.headers["cache-control"] == "no-store"

        # 其他用户无法访问该图片
        other_pw = secrets.token_urlsafe(18)
        security.create_user(path, "img_other", other_pw)
        with TestClient(
            create_app(database_path=path),
            base_url="http://127.0.0.1:8000",
        ) as other_client:
            # 未登录 401 且 no-store
            unauth = other_client.get(img_url)
            assert unauth.status_code == 401
            assert unauth.headers["cache-control"] == "no-store"
            _sign_in(other_client, "img_other", other_pw)
            forbidden = other_client.get(img_url)
            assert forbidden.status_code == 404
            assert forbidden.headers["cache-control"] == "no-store"

        # 重试时不传 images，后端自动复用已保存图片
        r2 = client.post(
            "/api/agent/chat",
            json={"message": "", "images": [], "active_ledger_id": lid, "retry_last": True},
            headers=h,
        )
        assert r2.status_code == 200
        ev2 = [json.loads(line[5:].strip()) for line in r2.text.splitlines() if line.startswith("data:")]
        assert any(e["type"] == "done" and "已识别支付截图" in e["message"]["content"] for e in ev2)
        assert len(calls[1][0]["images"]) == 1

        sess2 = client.get("/api/agent/session").json()
        assert [m["role"] for m in sess2["messages"]] == ["user", "assistant"]
        assert len(sess2["messages"][0]["images"]) == 1


def test_web_search_and_fetch_tools_ssrf_and_env_toggle(tmp_path, monkeypatch):
    import httpx

    path, client = _make_client(tmp_path, "web_search.sqlite3")
    with client:
        data = _seed_user_ledger(path, client, "web_user")
        uid = data["user_id"]

        # 1. 内置 shopping-advisor Skill 可加载，默认启用 Exa 免 Key 联网工具
        skill_res, _, _ = agent_tools.dispatch_tool(
            path, uid, "smart", "load_skill", {"skill_name": "shopping-advisor"}
        )
        assert skill_res["name"] == "shopping-advisor"
        assert "web_search" in skill_res["instructions"]

        cfg0 = client.get("/api/agent/config").json()
        assert cfg0["web_search_enabled"] is True
        assert cfg0["web_search_provider"] == "Exa MCP"
        assert cfg0["web_search_has_key"] is False
        assert cfg0["web_search_key_hint"] == ""
        active_names = {t["function"]["name"] for t in agent_tools.active_tool_schemas()}
        assert {"web_search", "web_fetch"} <= active_names

        # 2. Mock Exa MCP SSE 响应，验证 web_search 与 web_fetch 解析及代理回退
        recorded_calls: list[dict] = []

        class _FakeResponse:
            def __init__(self, status_code: int, text: str, content_type: str = "text/event-stream"):
                self.status_code = status_code
                self.text = text
                self.headers = {"content-type": content_type}

            def json(self):
                return json.loads(self.text)

        class _FakeClient:
            def __init__(self, *, proxy=None, **kwargs):
                self.proxy = proxy

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def post(self, url, headers=None, json=None):
                recorded_calls.append({"url": url, "proxy": self.proxy, "body": json})
                # 首次模拟代理不可达，验证 auto 模式自动回退直连
                if self.proxy and len(recorded_calls) == 1:
                    raise httpx.ProxyError("proxy offline")
                tool = json["params"]["name"]
                if tool == "web_search_exa":
                    payload = {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "result": {
                            "content": [
                                {
                                    "type": "text",
                                    "text": (
                                        "Title: 芙丽芳丝净润洗面霜 100g 京东好价\n"
                                        "URL: https://www.smzdm.com/p/187650728/\n"
                                        "Published: 2026-12-11T01:10:00.000Z\n"
                                        "Highlights:\n京东活动实付约 72 元。\n"
                                    ),
                                }
                            ]
                        },
                    }
                    return _FakeResponse(200, f"event: message\ndata: {__import__('json').dumps(payload, ensure_ascii=False)}\n\n")
                payload = {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "result": {
                        "content": [
                            {"type": "text", "text": "# 商品详情\n参考价 72 元，氨基酸配方温和清洁。"}
                        ]
                    },
                }
                return _FakeResponse(200, __import__("json").dumps(payload, ensure_ascii=False), "application/json")

        monkeypatch.setattr(agent_web.httpx, "Client", _FakeClient)
        _write_env(tmp_path, ["AGENT_PROXY_URL=http://127.0.0.1:7897"])

        search_res, cards, mutated = agent_tools.dispatch_tool(
            path,
            uid,
            "smart",
            "web_search",
            {"query": "芙丽芳丝 洗面奶 100g 价格", "num_results": 3},
        )
        assert cards == [] and mutated is False
        assert search_res["provider"] == "Exa MCP"
        assert search_res["result_count"] == 1
        assert search_res["sources"][0]["url"] == "https://www.smzdm.com/p/187650728/"
        assert "72 元" in search_res["content"]
        # 代理失败后已自动回退直连
        assert recorded_calls[0]["proxy"] == "http://127.0.0.1:7897"
        assert recorded_calls[1]["proxy"] is None

        fetch_res, _, _ = agent_tools.dispatch_tool(
            path,
            uid,
            "smart",
            "web_fetch",
            {"urls": ["https://www.smzdm.com/p/187650728/?from=test#top"]},
        )
        assert fetch_res["urls"] == ["https://www.smzdm.com/p/187650728/?from=test"]
        assert "氨基酸配方" in fetch_res["content"]

        # 3. web_fetch 严格拦截内网/回环/云元数据地址（即使开启 ALLOW_LOCAL_LLM=1 也绝不放行）
        _write_env(tmp_path, ["ALLOW_LOCAL_LLM=1"])
        for bad_url in (
            "http://127.0.0.1:8000/health",
            "http://localhost:8000/api/auth/me",
            "http://169.254.169.254/latest/meta-data",
            "https://192.168.1.1/admin",
            "https://nas.local/secret",
            "ftp://example.com/file",
        ):
            err_res, _, _ = agent_tools.dispatch_tool(path, uid, "smart", "web_fetch", {"urls": [bad_url]})
            assert "error" in err_res, f"{bad_url} should be blocked"

        # 4. 配置可选 EXA_API_KEY：仅暴露脱敏提示，请求 URL 带 Key，且 429 报错脱敏不泄密
        secret_exa = "exa-secret-key-xyz9988"
        _write_env(tmp_path, [f"EXA_API_KEY={secret_exa}", "WEB_SEARCH_USE_PROXY=0"])
        cfg1_resp = client.get("/api/agent/config")
        assert secret_exa not in cfg1_resp.text
        cfg1 = cfg1_resp.json()
        assert cfg1["web_search_has_key"] is True
        assert cfg1["web_search_key_hint"] == "exa••••9988"

        recorded_calls.clear()
        res_with_key, _, _ = agent_tools.dispatch_tool(
            path, uid, "smart", "web_search", {"query": "蓝牙耳机 推荐"}
        )
        assert "error" not in res_with_key
        assert f"exaApiKey={secret_exa}" in recorded_calls[0]["url"]

        class _RateLimitClient(_FakeClient):
            def post(self, url, headers=None, json=None):
                return _FakeResponse(429, f"rate limited for {secret_exa}")

        monkeypatch.setattr(agent_web.httpx, "Client", _RateLimitClient)
        rl_res, _, _ = agent_tools.dispatch_tool(path, uid, "smart", "web_search", {"query": "洗衣液"})
        assert "error" in rl_res
        assert "频率限制" in rl_res["error"]
        assert secret_exa not in rl_res["error"]

        # 5. WEB_SEARCH_ENABLED=0 时隐藏工具并阻止调用
        _write_env(tmp_path, ["WEB_SEARCH_ENABLED=0"])
        cfg_off = client.get("/api/agent/config").json()
        assert cfg_off["web_search_enabled"] is False
        off_names = {t["function"]["name"] for t in agent_tools.active_tool_schemas()}
        assert "web_search" not in off_names and "web_fetch" not in off_names
        disabled_res, _, _ = agent_tools.dispatch_tool(path, uid, "smart", "web_search", {"query": "测试"})
        assert "关闭" in disabled_res["error"]


def test_agent_auto_fills_minute_time_for_today_and_reconcile(tmp_path):
    import re
    from finance_manager import assets

    path, client = _make_client(tmp_path, "minute_time.sqlite3")
    with client:
        u1 = _seed_user_ledger(path, client, "time_owner")
        lid = u1["ledger"]["id"]
        acc_id = u1["account"]["id"]
        cat_id = u1["exp_cat"]["id"]
        today = assets.today()

        # 1. 记录今日流水未传 occurred_time -> 自动精确到当前北京时间分钟 HH:MM
        r_today, cards_today, _ = agent_tools.dispatch_tool(
            path,
            u1["user_id"],
            "smart",
            "record_transactions",
            {
                "ledger_id": lid,
                "items": [
                    {
                        "kind": "expense",
                        "date": today,
                        "amount": "9.90",
                        "source_account_id": acc_id,
                        "category_id": cat_id,
                        "memo": "咖啡",
                    }
                ],
            },
        )
        assert r_today["status"] == "executed"
        t_val = r_today["transactions"][0]["occurred_time"]
        assert t_val and re.fullmatch(r"\d{2}:\d{2}", t_val)
        assert cards_today[0]["occurred_time"] == t_val

        # 2. 传入 H:MM:SS 自动截断并补零为 HH:MM
        r_sec, _, _ = agent_tools.dispatch_tool(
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
                        "occurred_time": "9:05:44",
                        "amount": "5.00",
                        "source_account_id": acc_id,
                        "category_id": cat_id,
                        "memo": "早餐",
                    }
                ],
            },
        )
        assert r_sec["transactions"][0]["occurred_time"] == "09:05"

        # 3. 补记历史日期且未提供具体时刻 -> 不臆造当前时间
        r_hist, _, _ = agent_tools.dispatch_tool(
            path,
            u1["user_id"],
            "smart",
            "record_transactions",
            {
                "ledger_id": lid,
                "items": [
                    {
                        "kind": "expense",
                        "date": "2026-12-01",
                        "amount": "20.00",
                        "source_account_id": acc_id,
                        "category_id": cat_id,
                        "memo": "补记旧账",
                    }
                ],
            },
        )
        assert r_hist["transactions"][0]["occurred_time"] is None

        # 4. 当日对账补差 -> 同样自动精确到分钟 HH:MM
        r_rec, cards_rec, _ = agent_tools.dispatch_tool(
            path,
            u1["user_id"],
            "auto_all",
            "reconcile_account_balance",
            {
                "ledger_id": lid,
                "account_id": acc_id,
                "actual_balance": "100.00",
                "scope": "global",
            },
        )
        assert r_rec["status"] == "executed"
        rec_time = r_rec["transaction"]["occurred_time"]
        assert rec_time and re.fullmatch(r"\d{2}:\d{2}", rec_time)
        assert cards_rec[0]["occurred_time"] == rec_time


def test_agent_session_pagination_static_cache_and_gzip(tmp_path):
    """验证会话分页不腰斩工具链、静态资源强缓存头与选择性 GZip。"""
    from pathlib import Path

    path, client = _make_client(tmp_path, name="phase1_cache.db")
    with client:
        data = _seed_user_ledger(path, client, "cache_user")
        uid = data["user_id"]

        # 写入 8 轮对话（含 tool_calls + tool + assistant），共 16 个可见气泡
        with db.transaction(path) as c:
            ts = db.now()
            for idx in range(1, 9):
                c.execute(
                    "INSERT INTO agent_messages(user_id,role,content,token_estimate,compacted,created_at) VALUES(?,?,?,?,0,?)",
                    (uid, "user", f"第 {idx} 轮问题 " + ("内容" * 20), 20, ts),
                )
                c.execute(
                    "INSERT INTO agent_messages(user_id,role,content,tool_calls_json,token_estimate,compacted,created_at) VALUES(?,?,?,?,?,0,?)",
                    (
                        uid,
                        "assistant",
                        "",
                        json.dumps([{"id": f"call_{idx}", "name": "search_transactions", "arguments": "{}"}]),
                        10,
                        ts,
                    ),
                )
                c.execute(
                    "INSERT INTO agent_messages(user_id,role,content,tool_call_id,tool_name,token_estimate,compacted,created_at) VALUES(?,?,?,?,?,?,0,?)",
                    (uid, "tool", json.dumps({"items": []}), f"call_{idx}", "search_transactions", 10, ts),
                )
                c.execute(
                    "INSERT INTO agent_messages(user_id,role,content,token_estimate,compacted,created_at) VALUES(?,?,?,?,0,?)",
                    (uid, "assistant", f"第 {idx} 轮回复 " + ("详细说明" * 25), 30, ts),
                )

        # 1. 首屏分页 limit=6 -> 最近 6 个气泡（第 6、7、8 轮）且每条 assistant 完整带 tool_steps
        p1_resp = client.get("/api/agent/session?limit=6", headers={"Accept-Encoding": "gzip"})
        assert p1_resp.status_code == 200
        assert p1_resp.headers["cache-control"] == "no-store"
        assert p1_resp.headers.get("content-encoding") == "gzip"
        p1 = p1_resp.json()
        assert len(p1["messages"]) == 6
        assert p1["has_more"] is True
        assert isinstance(p1["next_before_id"], int)
        assert p1["messages"][0]["content"].startswith("第 6 轮问题")
        assert p1["messages"][1]["tool_steps"][0]["name"] == "search_transactions"

        # 2. 向上翻页直到起点：所有 16 条消息完整拼接，无重复无遗漏，且工具链不腰斩
        collected = list(p1["messages"])
        cursor = p1["next_before_id"]
        has_more = p1["has_more"]
        while has_more:
            page = client.get(f"/api/agent/session?limit=6&before_id={cursor}").json()
            collected = page["messages"] + collected
            has_more = page["has_more"]
            cursor = page["next_before_id"]

        assert len(collected) == 16
        assert len({m["id"] for m in collected}) == 16
        assert collected[0]["content"].startswith("第 1 轮问题")
        assert collected[-1]["content"].startswith("第 8 轮回复")
        assistants = [m for m in collected if m["role"] == "assistant"]
        assert len(assistants) == 8
        assert all(len(m["tool_steps"]) == 1 for m in assistants)

        # 3. 静态资源缓存头：带哈希 assets 永久强缓存，图标 1 天缓存
        static_dir = Path(db.__file__).resolve().parent / "static"
        if (static_dir / "favicon.svg").is_file():
            fav = client.get("/static/favicon.svg")
            assert fav.status_code == 200
            assert fav.headers["cache-control"] == "public, max-age=86400"
            assert fav.headers["x-content-type-options"] == "nosniff"
        assets_dir = static_dir / "assets"
        if assets_dir.is_dir():
            asset_files = sorted(p.name for p in assets_dir.iterdir() if p.is_file() and p.suffix in (".js", ".css"))
            if asset_files:
                asset = client.get(f"/static/assets/{asset_files[0]}")
                assert asset.status_code == 200
                assert asset.headers["cache-control"] == "public, max-age=31536000, immutable"
        if (static_dir / "sw.js").is_file():
            sw = client.get("/sw.js")
            assert sw.status_code == 200
            assert "javascript" in sw.headers["content-type"]
            assert sw.headers["cache-control"] == "no-cache"
            assert sw.headers["service-worker-allowed"] == "/"
            assert sw.headers["x-content-type-options"] == "nosniff"
            assert "pathname.startsWith('/api/')" in sw.text
            sw_static = client.get("/static/sw.js")
            assert sw_static.status_code == 200
            assert sw_static.headers["cache-control"] == "no-cache"


def test_bootstrap_and_agent_session_delta_sync(tmp_path):
    """验证 /api/bootstrap 单次聚合启动、安全缓存头及 AI 会话增量同步与自动回退全量。"""
    path, client = _make_client(tmp_path, name="phase2_bootstrap.db")
    with client:
        # 未登录访问 bootstrap 必须返回 401 且 no-store
        unauth = client.get("/api/bootstrap")
        assert unauth.status_code == 401
        assert unauth.headers["cache-control"] == "no-store"

        seeded = _seed_user_ledger(path, client, "boot_user")
        uid = seeded["user_id"]
        lid = seeded["ledger"]["id"]
        h = seeded["headers"]
        acc_id = seeded["account"]["id"]
        cat_id = seeded["exp_cat"]["id"]

        # 记录一笔流水用于测试卡片撤销同步
        tx_res = client.post(
            f"/api/ledgers/{lid}/transactions",
            json={
                "external_key": "boot-tx-1",
                "kind": "expense",
                "date": "2026-12-22",
                "amount": "18.50",
                "source_account_id": acc_id,
                "category_id": cat_id,
                "memo": "午饭",
            },
            headers=h,
        )
        assert tx_res.status_code == 200
        tx_id = tx_res.json()["item"]["id"]

        # 写入初始 AI 消息（含已入账卡片）
        with db.transaction(path) as c:
            ts = db.now()
            c.execute(
                "INSERT INTO agent_messages(user_id,role,content,token_estimate,compacted,created_at) VALUES(?,?,?,?,0,?)",
                (uid, "user", "零钱通午饭18.5元", 10, ts),
            )
            cur = c.execute(
                "INSERT INTO agent_messages(user_id,role,content,cards_json,token_estimate,compacted,created_at) VALUES(?,?,?,?,?,0,?)",
                (
                    uid,
                    "assistant",
                    "已记录午饭支出。",
                    json.dumps(
                        [
                            {
                                "type": "transaction_recorded",
                                "ledger_id": lid,
                                "ledger_name": "日常账本",
                                "currency": "CNY",
                                "transaction_id": tx_id,
                                "kind": "expense",
                                "kind_label": "支出",
                                "date": "2026-12-22",
                                "amount": "18.50",
                                "category_name": "餐饮",
                                "account_text": "零钱通",
                                "memo": "午饭",
                                "status": "active",
                            }
                        ]
                    ),
                    20,
                    ts,
                ),
            )
            first_assistant_id = int(cur.lastrowid)

        # 1. 普通首页 bootstrap（含 stats，不含 agent），严格 no-store
        boot_home = client.get("/api/bootstrap")
        assert boot_home.status_code == 200
        assert boot_home.headers["cache-control"] == "no-store"
        bh = boot_home.json()
        assert bh["user"]["username"] == "boot_user"
        assert bh["csrf_token"]
        assert bh["active_ledger_id"] == lid
        assert len(bh["ledgers"]) == 1
        assert len(bh["accounts"]) >= 1
        assert bh["global_balances"] is not None
        assert bh["stats"] is not None
        assert bh["agent_config"] is None
        assert bh["agent_session"] is None

        # 2. 直接进入 /agent 的 bootstrap：不含 stats，一次性带回 agent_config 与 agent_session
        boot_agent = client.get("/api/bootstrap?include_stats=0&include_agent=1").json()
        assert boot_agent["stats"] is None
        assert boot_agent["agent_config"] is not None
        assert boot_agent["agent_session"]["mode"] == "full"
        assert len(boot_agent["agent_session"]["messages"]) == 2
        assert boot_agent["agent_session"]["messages"][1]["id"] == first_assistant_id

        # 3. 无新消息时增量拉取：mode=delta, messages=[]
        delta0 = client.get(
            f"/api/agent/session?since_id={first_assistant_id}&known_compaction_count=0"
        ).json()
        assert delta0["mode"] == "delta"
        assert delta0["messages"] == []
        assert tx_id not in delta0["card_statuses"]["voided_tx_ids"]

        # 4. 外部作废该笔流水 + 快捷指令追加一条新回复，再走 bootstrap 增量拉取
        void_res = client.post(
            f"/api/ledgers/{lid}/transactions/{tx_id}/void",
            json={"reason": "测试作废"},
            headers=h,
        )
        assert void_res.status_code == 200
        with db.transaction(path) as c:
            c.execute(
                "INSERT INTO agent_messages(user_id,role,content,token_estimate,compacted,created_at) VALUES(?,?,?,?,0,?)",
                (uid, "assistant", "快捷指令新增一条记账卡片。", 12, db.now()),
            )

        boot_delta = client.get(
            f"/api/bootstrap?include_stats=0&include_agent=1&agent_since_id={first_assistant_id}&agent_compaction_count=0"
        ).json()
        sess_delta = boot_delta["agent_session"]
        assert sess_delta["mode"] == "delta"
        assert len(sess_delta["messages"]) == 1
        assert "快捷指令新增" in sess_delta["messages"][0]["content"]
        assert tx_id in sess_delta["card_statuses"]["voided_tx_ids"]

        # 5. known_compaction_count 不一致或 session 被 reset 后自动回退 mode=full
        fallback_compact = client.get(
            f"/api/agent/session?since_id={first_assistant_id}&known_compaction_count=99"
        ).json()
        assert fallback_compact["mode"] == "full"
        assert len(fallback_compact["messages"]) == 3

        assert client.post("/api/agent/session/reset", headers=h).status_code == 200
        fallback_reset = client.get(
            f"/api/agent/session?since_id={first_assistant_id}&known_compaction_count=0"
        ).json()
        assert fallback_reset["mode"] == "full"
        assert fallback_reset["messages"] == []


def test_reasoning_effort_env_default_and_user_override(tmp_path):
    path, client = _make_client(tmp_path)
    with client:
        data = _seed_user_ledger(path, client, "effort_user")
        h = data["headers"]
        _write_env(
            tmp_path,
            [
                "LLM_BASE_URL=https://api.deepseek.com/v1",
                "LLM_API_KEY=sk-effort-12345678",
                "LLM_MODEL=deepseek-reasoner",
                "LLM_REASONING_EFFORT=low",
            ],
        )

        # 1. 默认走 .env 配置
        cfg0 = client.get("/api/agent/config").json()
        assert cfg0["reasoning_effort"] == "low"
        assert cfg0["default_reasoning_effort"] == "low"
        assert cfg0["reasoning_effort_override"] == ""

        # 2. 用户手动覆盖为 high
        cfg1 = client.put(
            "/api/agent/config",
            json={"model": "", "write_mode": "smart", "context_limit": 200000, "reasoning_effort": "high"},
            headers=h,
        )
        assert cfg1.status_code == 200
        j1 = cfg1.json()
        assert j1["reasoning_effort"] == "high"
        assert j1["reasoning_effort_override"] == "high"
        assert j1["default_reasoning_effort"] == "low"

        # 3. 省略 reasoning_effort 字段时保留既有覆盖值
        cfg2 = client.put(
            "/api/agent/config",
            json={"model": "", "write_mode": "confirm_all", "context_limit": 128000},
            headers=h,
        )
        assert cfg2.status_code == 200
        assert cfg2.json()["reasoning_effort"] == "high"
        assert cfg2.json()["reasoning_effort_override"] == "high"

        # 4. 清空覆盖后重新跟随 .env，且实时响应 .env 变动
        cfg3 = client.put(
            "/api/agent/config",
            json={"model": "", "write_mode": "smart", "context_limit": 200000, "reasoning_effort": ""},
            headers=h,
        )
        assert cfg3.status_code == 200
        assert cfg3.json()["reasoning_effort"] == "low"
        assert cfg3.json()["reasoning_effort_override"] == ""

        _write_env(
            tmp_path,
            [
                "LLM_BASE_URL=https://api.deepseek.com/v1",
                "LLM_API_KEY=sk-effort-12345678",
                "LLM_MODEL=deepseek-reasoner",
                "LLM_REASONING_EFFORT=medium",
            ],
        )
        cfg4 = client.get("/api/agent/config").json()
        assert cfg4["reasoning_effort"] == "medium"
        assert cfg4["default_reasoning_effort"] == "medium"

        # 5. 非法强度被 422 拒绝
        bad = client.put(
            "/api/agent/config",
            json={"model": "", "write_mode": "smart", "context_limit": 200000, "reasoning_effort": "ultra"},
            headers=h,
        )
        assert bad.status_code == 422


def test_agent_loop_passes_reasoning_effort_and_keeps_reasoning_in_memory_only(tmp_path, monkeypatch):
    path, client = _make_client(tmp_path)
    with client:
        data = _seed_user_ledger(path, client, "loop_reason_user")
        h = data["headers"]
        lid = data["ledger"]["id"]
        _write_env(
            tmp_path,
            [
                "LLM_BASE_URL=https://api.deepseek.com/v1",
                "LLM_API_KEY=sk-loop-12345678",
                "LLM_MODEL=deepseek-reasoner",
                "LLM_REASONING_EFFORT=low",
            ],
        )

        captured_calls: list[dict] = []

        async def _fake_stream_completion(**kwargs):
            # 深拷贝当前传入的 messages 快照，验证每步循环是否带上本轮思考内容
            captured_calls.append({
                "reasoning_effort": kwargs.get("reasoning_effort"),
                "messages": json.loads(json.dumps(kwargs["messages"], ensure_ascii=False)),
            })
            step = len(captured_calls)
            if step == 1:
                yield {
                    "type": "done",
                    "text": "",
                    "tool_calls": [{"id": "call_step1", "name": "get_workspace_context", "arguments": {}}],
                    "usage": {"prompt_tokens": 100, "completion_tokens": 30, "total_tokens": 130},
                    "finish_reason": "tool_calls",
                    "saw_reasoning": True,
                    "reasoning_content": "【秘密思考1】先查账本和账户结构",
                    "reasoning_details": None,
                    "thinking_blocks": [
                        {"type": "thinking", "thinking": "【秘密思考1】先查账本和账户结构", "signature": "sig-step-1"}
                    ],
                }
            elif step == 2:
                yield {
                    "type": "done",
                    "text": "",
                    "tool_calls": [{"id": "call_step2", "name": "search_transactions", "arguments": {"ledger_id": lid}}],
                    "usage": {"prompt_tokens": 200, "completion_tokens": 40, "total_tokens": 240},
                    "finish_reason": "tool_calls",
                    "saw_reasoning": True,
                    "reasoning_content": "【秘密思考2】再查一下近期流水",
                    "reasoning_details": None,
                    "thinking_blocks": [
                        {"type": "thinking", "thinking": "【秘密思考2】再查一下近期流水", "signature": "sig-step-2"}
                    ],
                }
            elif step == 3:
                yield {"type": "text_delta", "text": "已查完账本，当前暂无异常支出。"}
                yield {
                    "type": "done",
                    "text": "已查完账本，当前暂无异常支出。",
                    "tool_calls": [],
                    "usage": {"prompt_tokens": 300, "completion_tokens": 50, "total_tokens": 350},
                    "finish_reason": "stop",
                    "saw_reasoning": True,
                    "reasoning_content": "【秘密思考3】汇总结果给用户",
                    "reasoning_details": None,
                    "thinking_blocks": [],
                }
            else:
                yield {"type": "text_delta", "text": "第二轮回复完成。"}
                yield {
                    "type": "done",
                    "text": "第二轮回复完成。",
                    "tool_calls": [],
                    "usage": {"prompt_tokens": 350, "completion_tokens": 20, "total_tokens": 370},
                    "finish_reason": "stop",
                    "saw_reasoning": False,
                    "reasoning_content": "",
                    "reasoning_details": None,
                    "thinking_blocks": [],
                }

        monkeypatch.setattr(agent_llm, "stream_completion", _fake_stream_completion)

        # 第一轮对话：触发 3 次 LLM 调用（2 次工具 + 1 次最终回复）
        res1 = client.post(
            "/api/agent/chat",
            json={"message": "帮我看下账本和流水", "active_ledger_id": lid},
            headers=h,
        )
        assert res1.status_code == 200
        assert "已查完账本" in res1.text
        assert len(captured_calls) == 3
        assert all(c["reasoning_effort"] == "low" for c in captured_calls)

        # 第 2 步循环必须带上第 1 步助手消息的思考内容与 thinking_blocks
        step2_assts = [m for m in captured_calls[1]["messages"] if m["role"] == "assistant"]
        assert len(step2_assts) == 1
        assert step2_assts[0]["reasoning_content"] == "【秘密思考1】先查账本和账户结构"
        assert step2_assts[0]["thinking_blocks"][0]["signature"] == "sig-step-1"

        # 第 3 步循环必须同时带上第 1 步与第 2 步的思考内容
        step3_assts = [m for m in captured_calls[2]["messages"] if m["role"] == "assistant"]
        assert len(step3_assts) == 2
        assert step3_assts[0]["reasoning_content"] == "【秘密思考1】先查账本和账户结构"
        assert step3_assts[1]["reasoning_content"] == "【秘密思考2】再查一下近期流水"
        assert step3_assts[1]["thinking_blocks"][0]["signature"] == "sig-step-2"

        # 数据库中绝不保存任何思考内容或签名
        with db.reading(path) as c:
            rows = [dict(r) for r in c.execute("SELECT * FROM agent_messages WHERE user_id=?", (data["user_id"],))]
        dumped_db = json.dumps(rows, ensure_ascii=False)
        assert "秘密思考1" not in dumped_db
        assert "秘密思考2" not in dumped_db
        assert "秘密思考3" not in dumped_db
        assert "sig-step-1" not in dumped_db
        assert "sig-step-2" not in dumped_db

        # 第二轮新提问：不再携带第一轮的思考内容
        res2 = client.post(
            "/api/agent/chat",
            json={"message": "谢谢，再确认一下", "active_ledger_id": lid},
            headers=h,
        )
        assert res2.status_code == 200
        assert len(captured_calls) == 4
        turn2_assts = [m for m in captured_calls[3]["messages"] if m["role"] == "assistant"]
        assert all("reasoning_content" not in m and "thinking_blocks" not in m for m in turn2_assts)


def test_llm_reasoning_effort_openai_and_anthropic_wire_and_fallback(monkeypatch):
    import asyncio
    import httpx

    # 1. OpenAI 协议：透传 reasoning_effort + 解析流式 reasoning_content + 回填助手消息 + 400 降级回退
    sent_openai_bodies: list[dict] = []

    def _openai_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        sent_openai_bodies.append(body)
        if len(sent_openai_bodies) == 1:
            return httpx.Response(
                400,
                json={"error": {"message": "temperature is not supported with reasoning_effort"}},
            )
        sse = (
            'data: {"choices":[{"delta":{"reasoning_content":"先算一下"}}]}\n\n'
            'data: {"choices":[{"delta":{"reasoning_content":"余额。","content":"好的"}}]}\n\n'
            'data: {"choices":[{"delta":{},"finish_reason":"stop"}],"usage":{"prompt_tokens":10,"completion_tokens":5,"total_tokens":15}}\n\n'
            "data: [DONE]\n\n"
        )
        return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})

    monkeypatch.setattr(
        agent_llm,
        "_http_client",
        lambda use_proxy: httpx.AsyncClient(transport=httpx.MockTransport(_openai_handler)),
    )
    monkeypatch.setattr(
        agent_crypto,
        "validate_provider_url",
        lambda url, **kw: (url.rstrip("/"), url.rstrip("/")),
    )

    async def _run_openai():
        events = []
        async for evt in agent_llm.stream_completion(
            base_url="https://api.example.com/v1",
            api_key="sk-test-1234",
            model="deepseek-reasoner",
            system_prompt="sys",
            messages=[
                {"role": "user", "content": "查账"},
                {
                    "role": "assistant",
                    "content": "",
                    "reasoning_content": "上一步思考",
                    "tool_calls": [{"id": "c1", "name": "t1", "arguments": {}}],
                },
                {"role": "tool", "tool_call_id": "c1", "content": "{}"},
            ],
            api_format="openai",
            reasoning_effort="low",
        ):
            events.append(evt)
        return events

    oa_events = asyncio.run(_run_openai())
    assert len(sent_openai_bodies) == 2
    assert sent_openai_bodies[0]["reasoning_effort"] == "low"
    assert "temperature" in sent_openai_bodies[0]
    assert sent_openai_bodies[1]["reasoning_effort"] == "low"
    assert "temperature" not in sent_openai_bodies[1]
    assert sent_openai_bodies[1]["messages"][2]["reasoning_content"] == "上一步思考"
    oa_done = [e for e in oa_events if e["type"] == "done"][0]
    assert oa_done["reasoning_content"] == "先算一下余额。"
    assert oa_done["text"] == "好的"

    # 1b. 非推理 OpenAI 模型拒绝 reasoning_effort 时自动回退
    fallback_bodies: list[dict] = []

    def _openai_reject_effort(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        fallback_bodies.append(body)
        if "reasoning_effort" in body:
            return httpx.Response(400, json={"error": {"message": "Unsupported parameter: reasoning_effort"}})
        sse = 'data: {"choices":[{"delta":{"content":"普通回答"},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n'
        return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})

    monkeypatch.setattr(
        agent_llm,
        "_http_client",
        lambda use_proxy: httpx.AsyncClient(transport=httpx.MockTransport(_openai_reject_effort)),
    )
    res_fb = asyncio.run(
        agent_llm.complete_text(
            base_url="https://api.example.com/v1",
            api_key="sk-test-1234",
            model="gpt-4o-mini",
            system_prompt="sys",
            messages=[{"role": "user", "content": "hi"}],
            api_format="openai",
            reasoning_effort="low",
        )
    )
    assert len(fallback_bodies) == 2
    assert fallback_bodies[0]["reasoning_effort"] == "low"
    assert "reasoning_effort" not in fallback_bodies[1]
    assert res_fb["text"] == "普通回答"

    # 2. Anthropic 协议：优先 adaptive + output_config.effort，400 回退到 budget_tokens，解析 thinking + signature 并原样回传
    sent_anth_bodies: list[dict] = []

    def _anth_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        sent_anth_bodies.append(body)
        if len(sent_anth_bodies) == 1:
            return httpx.Response(
                400,
                json={"error": {"message": "output_config: Extra inputs are not permitted"}},
            )
        sse = (
            'data: {"type":"message_start","message":{"usage":{"input_tokens":12}}}\n\n'
            'data: {"type":"content_block_start","index":0,"content_block":{"type":"thinking","thinking":""}}\n\n'
            'data: {"type":"content_block_delta","index":0,"delta":{"type":"thinking_delta","thinking":"深度分析中"}}\n\n'
            'data: {"type":"content_block_delta","index":0,"delta":{"type":"signature_delta","signature":"enc-sig-xyz"}}\n\n'
            'data: {"type":"content_block_start","index":1,"content_block":{"type":"text","text":""}}\n\n'
            'data: {"type":"content_block_delta","index":1,"delta":{"type":"text_delta","text":"结论如下"}}\n\n'
            'data: {"type":"message_delta","delta":{"stop_reason":"end_turn"},"usage":{"output_tokens":9}}\n\n'
        )
        return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})

    monkeypatch.setattr(
        agent_llm,
        "_http_client",
        lambda use_proxy: httpx.AsyncClient(transport=httpx.MockTransport(_anth_handler)),
    )

    async def _run_anth():
        events = []
        async for evt in agent_llm.stream_completion(
            base_url="https://api.anthropic.com/v1",
            api_key="sk-ant-test",
            model="claude-sonnet-4-5",
            system_prompt="sys",
            messages=[
                {"role": "user", "content": "分析"},
                {
                    "role": "assistant",
                    "content": "",
                    "thinking_blocks": [{"type": "thinking", "thinking": "前置思考", "signature": "prev-sig"}],
                    "tool_calls": [{"id": "tu_1", "name": "t1", "arguments": {}}],
                },
                {"role": "tool", "tool_call_id": "tu_1", "content": "{}"},
            ],
            api_format="anthropic",
            reasoning_effort="high",
        ):
            events.append(evt)
        return events

    anth_events = asyncio.run(_run_anth())
    assert len(sent_anth_bodies) == 2
    assert sent_anth_bodies[0]["thinking"] == {"type": "adaptive"}
    assert sent_anth_bodies[0]["output_config"] == {"effort": "high"}
    assert "temperature" not in sent_anth_bodies[0]
    assert sent_anth_bodies[1]["thinking"] == {"type": "enabled", "budget_tokens": 8192}
    assert "output_config" not in sent_anth_bodies[1]
    # 历史 assistant 消息首位必须保留 thinking_blocks 且包含原签名
    asst_blocks = sent_anth_bodies[1]["messages"][1]["content"]
    assert asst_blocks[0] == {"type": "thinking", "thinking": "前置思考", "signature": "prev-sig"}
    assert asst_blocks[1]["type"] == "tool_use"
    anth_done = [e for e in anth_events if e["type"] == "done"][0]
    assert anth_done["thinking_blocks"] == [
        {"type": "thinking", "thinking": "深度分析中", "signature": "enc-sig-xyz"}
    ]
    assert anth_done["text"] == "结论如下"

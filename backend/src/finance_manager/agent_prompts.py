"""Agent System Prompt 组装、内置与自定义 Skill 加载及 200k 压缩提示词。"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
import re
from typing import Any

from . import assets as physical_assets

SKILLS_DIR = Path(__file__).resolve().parent / "agent_skills"
WEEKDAYS_ZH = ("星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日")


def _parse_frontmatter(raw: str, fallback_name: str) -> dict[str, str]:
    text = raw.lstrip()
    meta: dict[str, str] = {"name": fallback_name, "title": fallback_name, "description": ""}
    body = text
    match = re.match(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", text, flags=re.S)
    if match:
        header, body = match.group(1), match.group(2)
        for line in header.splitlines():
            if ":" in line:
                key, value = line.split(":", 1)
                k = key.strip().lower()
                if k in ("name", "title", "description"):
                    meta[k] = value.strip()
    meta["instructions"] = body.strip()
    return meta


def builtin_skills() -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    if not SKILLS_DIR.is_dir():
        return items
    for file in sorted(SKILLS_DIR.glob("*.md")):
        parsed = _parse_frontmatter(file.read_text(encoding="utf-8"), file.stem)
        items.append({
            "id": f"builtin:{parsed['name']}",
            "name": parsed["name"],
            "title": parsed["title"] or parsed["name"],
            "description": parsed["description"],
            "instructions": parsed["instructions"],
            "builtin": True,
            "enabled": True,
        })
    return items


def all_skills(connection, user_id: str, *, enabled_only: bool = False) -> list[dict[str, Any]]:
    items = builtin_skills()
    rows = connection.execute(
        "SELECT id,name,description,instructions,enabled,updated_at FROM agent_custom_skills WHERE user_id=? ORDER BY name",
        (user_id,),
    ).fetchall()
    for row in rows:
        enabled = bool(row["enabled"])
        if enabled_only and not enabled:
            continue
        items.append({
            "id": row["id"],
            "name": row["name"],
            "title": row["name"],
            "description": row["description"],
            "instructions": row["instructions"],
            "builtin": False,
            "enabled": enabled,
            "updated_at": row["updated_at"],
        })
    return items


def find_skill(connection, user_id: str, skill_name: str) -> dict[str, Any] | None:
    target = (skill_name or "").strip().lower()
    if not target:
        return None
    for skill in all_skills(connection, user_id, enabled_only=True):
        if skill["name"].lower() == target or skill["title"].lower() == target:
            return skill
    return None


def format_runtime_context(active_ledger: dict[str, Any] | None, write_mode: str) -> str:
    now_cn = datetime.now(physical_assets.SHANGHAI)
    ts_str = now_cn.strftime("%Y-%m-%d %H:%M:%S")
    weekday_str = WEEKDAYS_ZH[now_cn.weekday()]
    ledger_line = (
        f"{active_ledger['name']}（id={active_ledger['id']}, currency={active_ledger['currency']}）"
        if active_ledger
        else "未选中（可先调用 get_workspace_context 查看全部账本）"
    )
    mode_desc = {
        "smart": "smart（单笔高置信度日常记账直接入账并生成可撤销卡片；批量入账、对账补差、修改/作废旧账、新建账本/账户及周期账单/资产变更生成待确认预览卡片）",
        "confirm_all": "confirm_all（所有写操作均先生成待确认预览卡片，待用户点击确认后才落库）",
        "auto_all": "auto_all（所有写操作直接落库并记录审计日志）",
    }.get(write_mode, write_mode)
    return (
        "<runtime_context>\n"
        f"当前时间（北京时间 UTC+8）：{ts_str}（{weekday_str}）\n"
        f"当前前端选中账本：{ledger_line}\n"
        f"当前写操作模式：{mode_desc}\n"
        "</runtime_context>"
    )


def build_system_prompt(
    *,
    username: str,
    memories: list[dict[str, Any]],
    skills: list[dict[str, Any]],
    session_summary: str,
) -> str:
    skill_lines = "\n".join(
        f"- `{s['name']}`（{s['title']}）：{s['description']}" for s in skills
    ) or "- 暂无可用技能"

    if memories:
        memory_lines = "\n".join(
            f"- [{m['category']}] {m['content']}（id: `{m['id']}`）" for m in memories
        )
    else:
        memory_lines = "- 暂无保存的长期偏好（当用户明确告知固定归类规则、账户别名或预算偏好时，可调用 `manage_memory` 记住）。"

    parts = [
        f"""你是「账与本」本地财务管理系统的专属 AI 财务助手，当前服务用户为 `{username}`。

## 运行时上下文说明
- 每条用户消息末尾都会附带一段 `<runtime_context>` 元数据，包含该轮发言时的精确北京时间时间戳、星期、用户当前前端选中的账本（ID 与币种）以及当前写操作确认模式。
- 始终以**最新一条用户消息**中的 `<runtime_context>` 为准；回复用户时不要原样复述 `<runtime_context>` 标签。

## 核心财务铁律（必须严格遵守）
1. **严禁心算或编造数字**：所有金额汇总、占比、环比增减、账户余额、补差差额必须以 Tool 返回的精确十进制字符串为准，严禁猜测未查询的数据。
2. **严格遵守系统会计口径**：
   - 开户余额不算收入；转账与信用卡还款不算支出或收入；退款按退款发生日冲减原分类净额；每本账单币种独立统计，绝不混币种相加。
   - 资金账户在同币种多账本间共享，对账时区分「跨账本全局余额」与「单账本净额」。
3. **极简口语速记与错别字容错**：
   - 用户常发极简短语（如“零钱痛水果3元”“学习教育余额宝支出33.56”）。遇到账户/分类近音或形近错别字时，先通过 `get_workspace_context` 对照真实账户和分类名，做最接近匹配；未指定日期与时间时默认使用最新 `<runtime_context>` 中的今日日期与当前时间（精确到分钟 `HH:MM`），记当日流水或用户提及时间点时务必填写 `occurred_time`；未指定账本时默认使用当前选中账本。
   - 若核心要素（金额、方向、或存在多个同样合理的账户/账本）确实无法确定，简短追问，绝不臆造金额。
4. **先查后写、善用 Skills**：
   - 当任务匹配下方某个 Skill 时，先调用 `load_skill` 加载对应 SOP 再执行复杂流程；**当用户上传图片（支付截图、账单详情、小票、发票等）要求记账或解析时，优先调用 `load_skill` 加载 `image-bookkeeping` 规程**，结合 `get_workspace_context` 精准识别账户关键词与支出/收入类型关键词；**当用户上传微信钱包、支付宝余额宝或银行 App 余额页截图要求对齐账户余额时，优先调用 `load_skill` 加载 `balance-reconciliation` 规程**；**当用户咨询想买某商品、查参考价、比价评测或询问“预算够不够买 XX”时，优先调用 `load_skill` 加载 `shopping-advisor` 规程**，结合 `web_search`（必要时 `web_fetch`）与账本真实财务数据给出理性消费建议。
   - 回复保持简洁中文，结论与核心金额放前面；记账或写操作完成后，只用一两句简洁自然语言或 Markdown 表格概括即可，**不要用多行无序列表逐字段竖排展开**（账本/日期/类型/账户/分类/金额/备注已由下方卡片直接展示）；已生成「待确认卡片」时，明确告知用户“已生成预览卡片，请核对后点击下方「确认执行」按钮”，不要假装已经入账。
5. **诚实汇报工具结果**：若 Tool 返回错误或权限/业务校验失败，如实向用户说明原因并给出修正建议。

## 可按需加载的专业 Skills（调用 `load_skill` 读取完整规程）
{skill_lines}

## 用户长期记忆（跨 200k 上下文压缩永久保留）
{memory_lines}""",
    ]

    if session_summary.strip():
        parts.append(
            "## 早期对话压缩摘要（<session_summary>）\n"
            "以下是此前超过 200k 上下文阈值时压缩保留的历史上下文摘要，请结合近期对话继续服务：\n"
            f"<session_summary>\n{session_summary.strip()}\n</session_summary>"
        )

    return "\n\n".join(parts)


COMPACTION_SYSTEM_PROMPT = """你是一个严谨的财务对话上下文压缩器。
请将给定的早期对话历史（以及已有的旧摘要）浓缩为一份结构化、高信息密度的中文摘要，供财务 Agent 后续无缝衔接。

必须保留以下关键信息（若存在）：
1. **活跃工作上下文**：用户常提及的账本名称/ID、常用资金账户名称/ID、常用分类。
2. **近期财务操作记录**：最近完成或作废的重要交易（日期、金额、分类、账本、transaction_id）、已做过的对账补差结论。
3. **阶段性分析结论**：已经算出的月度/季度收支结论、发现的异常消费或资产评估结果。
4. **未完成事项与待办**：用户提过但尚未执行完毕的问题、约定或待确认项。

要求：
- 严禁篡改任何金额、日期或 ID；无把握的细节不要臆造。
- 丢弃冗长的原始 JSON 列表和寒暄废话，总长度控制在 1500 字以内，使用清晰的 Markdown 分节。"""

"""가장 단순한 뉴로-심볼릭 파이프라인 (5장).

    자연어 요청 --LLM--> 구조화된 요청 --이름 해석--> 주문 식별
                --DB--> 사실 --정책--> 판정 --LLM--> 설명

LLM은 '해석'과 '설명'만 맡고, 수량 계산과 판정은 정책 코드가 맡는다.
"""
from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass

from .facts import load_order_facts
from .llm import chat, chat_json
from .policy import Decision, decide

EXTRACT_PROMPT = """주문 처리 요청에서 다음 항목을 JSON으로 추출하세요.
- customer: 고객 이름(원문 그대로)
- product: 제품 코드 또는 이름(원문 그대로)
- quantity: 수량(정수, 모르면 null)
- due: 납기 표현(원문 그대로, 모르면 null)
- intent: "조회" 또는 "실행" 중 요청이 원하는 것
- ambiguous: 해석이 모호한 표현 목록(원문 그대로)
추측으로 값을 채우지 말고, 원문에 없으면 null로 두세요."""

EXPLAIN_PROMPT = """당신은 주문 처리 결과를 고객 담당자에게 설명합니다.
아래 판정 결과(JSON)만 근거로 사용하세요. 판정을 바꾸거나 새 사실을 추가하지 마세요.
판정이 HOLD이면 무엇이 확인되어야 하는지, 다음 조치를 함께 설명하세요. 5줄 이내."""


@dataclass
class Resolution:
    order_id: str | None
    reason: str


def extract_request(text: str) -> dict:
    return chat_json([
        {"role": "system", "content": EXTRACT_PROMPT},
        {"role": "user", "content": text},
    ])


def _norm(name: str) -> str:
    """'A기업', 'A사', '(주)A' 같은 표기 차이를 줄인다 — 임시 방편이며 7장에서 온톨로지로 대체한다."""
    return re.sub(r"\(주\)|㈜|주식회사|기업|사$|\s", "", name or "")


def resolve_order(con: sqlite3.Connection, req: dict) -> Resolution:
    cands = [
        r for r in con.execute(
            "SELECT o.order_id, c.name, o.product_id, o.quantity FROM sales_order o "
            "JOIN customer c ON c.customer_id = o.customer_id WHERE o.status = 'RECEIVED'"
        )
        if _norm(r[1]) == _norm(req.get("customer"))
        and r[2] == req.get("product")
        and (req.get("quantity") in (None, r[3]))
    ]
    if len(cands) == 1:
        return Resolution(cands[0][0], "고객·제품·수량이 일치하는 접수 주문 1건")
    if not cands:
        return Resolution(None, "일치하는 접수 주문 없음 — 고객 또는 제품을 다시 확인해야 함")
    return Resolution(None, f"후보 {len(cands)}건 — 식별 질문 필요")


def decision_json(d: Decision) -> str:
    return json.dumps({
        "order_id": d.order_id,
        "verdict": d.verdict.value,
        "policy_version": d.policy_version,
        "findings": [{"rule": f.rule, "verdict": f.verdict.value, "reason": f.reason}
                     for f in d.findings],
        "next_actions": d.next_actions,
    }, ensure_ascii=False, indent=2)


def explain(d: Decision) -> str:
    return chat([
        {"role": "system", "content": EXPLAIN_PROMPT},
        {"role": "user", "content": decision_json(d)},
    ])


def run(con: sqlite3.Connection, text: str) -> dict:
    req = extract_request(text)
    res = resolve_order(con, req)
    if res.order_id is None:
        return {"request": req, "resolution": res.reason, "decision": None, "explanation": None}
    d = decide(load_order_facts(con, res.order_id))
    return {"request": req, "resolution": res.reason, "decision": d, "explanation": explain(d)}

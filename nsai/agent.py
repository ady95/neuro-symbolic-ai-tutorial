"""긴급 주문 에이전트 — 자연어 요청부터 행동 실행·재조회·설명까지 (30장).

    요청 해석(LLM) → 개체 식별(온톨로지) → 사실 조회(재조회 상한) → 정책 판정
    → 행동 제안 → [실행 의도 + 조건 충족이면] 행동 실행 → 재조회 → 설명(LLM) → 설명 검증

모든 단계의 입력·출력을 trace에 남겨, 나중에 '왜 그렇게 했는가'를 재현할 수 있게 한다.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

from .actions import ACTIONS, run_action
from .facts import ApprovalState, load_order_facts
from .kg import build_graph
from .llm import chat, chat_json
from .pipeline import decision_json
from .policy import Decision, Verdict, decide
from .resolve import EXTRACT_PROMPT_V2, ground, resolve
from .verify import verify_explanation

MAX_RELOOKUP = 2      # 승인 조회 실패 시 재조회 상한
MAX_ACTIONS = 1       # 요청 하나에 실행할 행동 수 상한

EXPLAIN_PROMPT = """아래 처리 결과(JSON)만 근거로 요청자에게 4줄 이내로 설명하세요.
실행한 행동이 있으면 먼저 밝히고, 판정과 남은 조치를 설명하세요.
판정을 바꾸거나 새 사실·숫자를 추가하지 마세요."""


@dataclass
class Trace:
    steps: list[tuple[str, str]] = field(default_factory=list)

    def add(self, stage: str, detail: str):
        self.steps.append((stage, detail))

    def render(self) -> str:
        return "\n".join(f"  [{i}] {s:8} {d}" for i, (s, d) in enumerate(self.steps, 1))


def suggest(d: Decision) -> list[str]:
    """판정에서 실행 후보 행동을 고른다 — 다음 조치 문장이 아니라 구조화된 사실로."""
    r2 = next(f for f in d.findings if f.rule == "R2-연체")
    out = []
    if r2.verdict is Verdict.HOLD and r2.facts["approval"] == ApprovalState.NOT_FOUND.value:
        out.append("request")
    if d.verdict is Verdict.ALLOW:
        out.append("ship")
    return out


def handle(con, text: str, actor: str) -> dict:
    t = Trace()
    req = chat_json([{"role": "system", "content": EXTRACT_PROMPT_V2},
                     {"role": "user", "content": text}])
    t.add("해석", f"의도={req.get('intent')} 고객={req.get('customer')} 제품={req.get('product')} "
                  f"수량={req.get('quantity')}")

    g = build_graph(con)
    req2, notes = ground(g, req, text)
    res = resolve(g, req2)
    if res.order_id is None:
        t.add("식별", f"멈춤 — {res.reason} {res.unmatched or ''}{res.role_conflicts or ''}")
        return {"trace": t, "decision": None, "actions": [], "explanation": None}
    t.add("식별", f"{res.order_id} ← " + "; ".join(res.candidates[0].evidence))

    facts = load_order_facts(con, res.order_id)
    tries = 0
    while facts.approval is ApprovalState.LOOKUP_FAILED and tries < MAX_RELOOKUP:
        tries += 1
        t.add("재조회", f"승인 조회 실패 → 재조회 {tries}/{MAX_RELOOKUP}")
        facts = load_order_facts(con, res.order_id)
    d = decide(facts)
    t.add("판정", f"{d.verdict.value} — " + "; ".join(
        f"{f.rule} {f.verdict.value}" for f in d.findings))

    done = []
    candidates = suggest(d)
    t.add("제안", ", ".join(ACTIONS[c][0] for c in candidates) or "실행할 행동 없음")
    if req.get("intent") == "실행":
        for code in candidates[:MAX_ACTIONS]:
            r = run_action(con, code, res.order_id, actor)
            done.append(r)
            t.add("실행", f"{r.action} → {r.outcome} {r.detail}")
        if done:
            d = decide(load_order_facts(con, res.order_id))      # 실행 후 재조회
            t.add("재조회", f"{d.verdict.value} — " + "; ".join(f.reason for f in d.findings
                                                                 if f.verdict is not Verdict.ALLOW))
    else:
        t.add("실행", "조회 요청 — 행동은 제안만 함")

    executed = [f"{r.action}: {r.outcome} {r.detail}" for r in done]
    payload = {**json.loads(decision_json(d)), "executed": executed}
    text_out = chat([{"role": "system", "content": EXPLAIN_PROMPT},
                     {"role": "user", "content": json.dumps(payload, ensure_ascii=False, indent=2)}])
    chk = verify_explanation(d, text_out, extra=" ".join(executed))
    if not chk.ok:
        t.add("검증", f"설명 폐기 — {chk.problems}; 판정 원문으로 대체")
        text_out = d.explain()
    else:
        t.add("검증", "설명 검증 통과")
    return {"trace": t, "decision": d, "actions": done, "explanation": text_out}

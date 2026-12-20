"""에이전트 단계의 입출력 계약과 실패 반환 방식 (26장).

    해석 → 식별 → 조회 → 판정 → 실행 → 설명

각 단계는 StageResult 하나를 돌려준다. 상태는 네 가지뿐이다.
    OK        다음 단계로 진행
    ASK       사용자가 정보를 더 주면 풀린다 — 질문을 돌려주고 멈춤
    STOP      이 요청은 처리하지 않는다 (범위 밖·해석 불가·주문 없음) — 이유를 돌려주고 멈춤
    DEGRADED  끝까지 진행하지만 일부를 못 했거나 대체 경로를 탔다 — 행동은 실행하지 않음

반복은 단계 안에서만, 상한(Limits) 안에서만 한다. 단계 사이를 되돌아가지 않는다.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable

from .actions import ACTIONS, ActionResult, run_action
from .facts import ApprovalState, OrderFacts, load_order_facts
from .kg import build_graph
from .llm import chat, chat_json
from .pipeline import decision_json
from .policy import Decision, Verdict, decide
from .resolve import clarifying_question, ground, resolve
from .verify import verify_explanation

STAGES = ("해석", "식별", "조회", "판정", "실행", "설명")

EXTRACT_PROMPT_V3 = """주문 처리 요청에서 다음 항목을 JSON으로 추출하세요.
- customer: 주문한 고객 이름(원문 그대로)
- ship_to: 배송처·사업장 이름(원문 그대로)
- product: 제품 코드 또는 이름(원문 그대로)
- quantity: 수량(정수, 모르면 null)
- due: 납기 표현(원문 그대로, 모르면 null)
- intent: "조회"(가능 여부·상태 확인), "실행"(승인 요청·출고 같은 처리), "기타"(주문 처리와 무관) 중 하나
- ambiguous: 해석이 모호한 표현 목록(원문 그대로)
추측으로 값을 채우지 말고, 원문에 없으면 null로 두세요."""

EXPLAIN_PROMPT = """아래 처리 결과(JSON)만 근거로 요청자에게 4줄 이내로 설명하세요.
실행한 행동이 있으면 먼저 밝히고, 판정과 남은 조치를 설명하세요.
판정을 바꾸거나 새 사실·숫자를 추가하지 마세요."""


class Status(str, Enum):
    OK = "OK"
    ASK = "ASK"
    STOP = "STOP"
    DEGRADED = "DEGRADED"


@dataclass(frozen=True)
class Limits:
    parse_attempts: int = 2     # 해석: 계약 위반 시 1회 재시도
    lookup_attempts: int = 3    # 조회: 일시 장애(LOOKUP_FAILED) 시 2회 재조회
    max_actions: int = 1        # 실행: 요청 하나에 행동 하나
    max_llm_calls: int = 3      # 해석 2 + 설명 1


@dataclass
class StageResult:
    stage: str
    status: Status
    reason: str = ""
    attempts: int = 1
    data: dict = field(default_factory=dict)


@dataclass
class AgentRun:
    stages: list[StageResult]
    decision: Decision | None = None
    actions: list[ActionResult] = field(default_factory=list)
    message: str = ""
    llm_calls: int = 0

    @property
    def status(self) -> Status:
        """멈춘 단계의 상태, 끝까지 갔으면 DEGRADED가 하나라도 있는지로 정한다."""
        last = self.stages[-1].status
        if last in (Status.ASK, Status.STOP):
            return last
        return Status.DEGRADED if any(s.status is Status.DEGRADED for s in self.stages) else Status.OK

    def render(self) -> str:
        return "\n".join(f"  {s.stage:4} {s.status.value:8} "
                         f"{'(' + str(s.attempts) + '회) ' if s.attempts > 1 else ''}{s.reason}"
                         for s in self.stages)


# ---- 계약 검사 ----------------------------------------------------------------

INTENTS = ("조회", "실행", "기타")


def check_request(req) -> list[str]:
    """해석 단계 출력이 계약을 지키는가. 위반 목록을 돌려준다 (빈 목록 = 통과)."""
    if not isinstance(req, dict):
        return ["JSON 객체가 아님"]
    problems = []
    if req.get("intent") not in INTENTS:
        problems.append(f"intent가 {INTENTS} 중 하나가 아님: {req.get('intent')!r}")
    q = req.get("quantity")
    if q is not None and (isinstance(q, bool) or not isinstance(q, int)):
        problems.append(f"quantity가 정수가 아님: {q!r}")
    for k in ("customer", "ship_to", "product"):
        if req.get(k) is not None and not isinstance(req[k], str):
            problems.append(f"{k}가 문자열이 아님: {req[k]!r}")
    return problems


# ---- 기본 부품 (테스트·반례에서는 바꿔 끼운다) ----------------------------------

def llm_interpret(text: str) -> dict:
    return chat_json([{"role": "system", "content": EXTRACT_PROMPT_V3},
                      {"role": "user", "content": text}])


def llm_explain(d: Decision, executed: list[str]) -> str:
    payload = {**json.loads(decision_json(d)), "executed": executed}
    return chat([{"role": "system", "content": EXPLAIN_PROMPT},
                 {"role": "user", "content": json.dumps(payload, ensure_ascii=False, indent=2)}])


def engine_explain(d: Decision, executed: list[str]) -> str:
    """LLM을 쓰지 않는 설명 — 판정 원문. 설명 실패 시의 대체 경로."""
    head = [f"실행: {e}" for e in executed]
    return "\n".join(head + [d.explain()])


def suggest(d: Decision) -> list[str]:
    """판정의 구조화된 사실에서 실행 후보를 고른다 (30장과 같은 규칙)."""
    r2 = next(f for f in d.findings if f.rule == "R2-연체")
    out = []
    if r2.verdict is Verdict.HOLD and r2.facts["approval"] == ApprovalState.NOT_FOUND.value:
        out.append("request")
    if d.verdict is Verdict.ALLOW:
        out.append("ship")
    return out


# ---- 실행기 -------------------------------------------------------------------

def run_staged(con, text: str, actor: str, *,
               interpret: Callable[[str], dict] = llm_interpret,
               load: Callable[..., OrderFacts] = load_order_facts,
               explain: Callable[[Decision, list[str]], str] = llm_explain,
               limits: Limits = Limits()) -> AgentRun:
    """단계는 예외를 밖으로 던지지 않는다 — 예상하지 못한 오류는 그 단계의 STOP이 된다."""
    run = AgentRun([])
    try:
        _run(run, con, text, actor, interpret, load, explain, limits)
    except Exception as e:
        stage = STAGES[len(run.stages)] if len(run.stages) < len(STAGES) else STAGES[-1]
        run.stages.append(StageResult(stage, Status.STOP, f"예상하지 못한 오류 {type(e).__name__}: {e}"))
        run.message = f"{stage} 단계에서 시스템 오류가 나 처리를 멈췄습니다. 담당자에게 전달했습니다."
    return run


def _run(run: AgentRun, con, text, actor, interpret, load, explain, limits) -> None:
    S = run.stages

    # 1. 해석 — 계약을 지킨 JSON이 나올 때까지 상한 안에서 재시도
    req, problems = None, []
    for attempt in range(1, limits.parse_attempts + 1):
        run.llm_calls += interpret is llm_interpret
        try:
            req = interpret(text)
            problems = check_request(req)
        except (ValueError, json.JSONDecodeError) as e:   # JSON이 아닌 응답
            req, problems = None, [f"JSON 파싱 실패: {type(e).__name__}"]
        if not problems:
            break
    if problems:
        S.append(StageResult("해석", Status.STOP, "해석 실패 — " + "; ".join(problems), attempt))
        run.message = "요청을 해석하지 못했습니다. 고객·제품·수량을 넣어 다시 요청해 주세요."
        return
    if req["intent"] == "기타":
        S.append(StageResult("해석", Status.STOP, "주문 처리 범위 밖 요청", attempt, req))
        run.message = "이 에이전트는 주문 출고 판단과 승인 요청만 처리합니다."
        return
    S.append(StageResult("해석", Status.OK, f"의도={req['intent']} 고객={req.get('customer')} "
                         f"제품={req.get('product')} 수량={req.get('quantity')}", attempt, req))

    # 2. 식별 — 모르면 묻는다. 추측으로 주문을 고르지 않는다
    g = build_graph(con)
    req2, _ = ground(g, req, text)
    res = resolve(g, req2)
    if res.order_id is None:
        if res.unmatched:
            q = f"{', '.join(repr(u) for u in res.unmatched)}은(는) 등록된 이름이 아닙니다. 정확한 고객·제품명을 알려 주세요."
        elif res.role_conflicts:
            q = "; ".join(res.role_conflicts) + " — 어느 고객의 주문인지 알려 주세요."
        elif len(res.candidates) > 1:
            q = clarifying_question(g, res)
        elif "주문자" in res.reason:
            q = "어느 고객(또는 배송처)의 주문인지 알려 주세요."
        else:
            q = "조건에 맞는 접수 주문이 없습니다. 주문 번호나 수량을 확인해 주세요."
        S.append(StageResult("식별", Status.ASK, res.reason, data={"question": q}))
        run.message = q
        return
    order_id = res.order_id
    S.append(StageResult("식별", Status.OK, f"{order_id} ← " + "; ".join(res.candidates[0].evidence)))

    # 3. 조회 — 일시 장애만 재시도. '없음'·'충돌'은 다시 읽어도 같으므로 재시도하지 않는다
    try:
        for attempt in range(1, limits.lookup_attempts + 1):
            facts = load(con, order_id)
            if facts.approval is not ApprovalState.LOOKUP_FAILED:
                break
    except KeyError as e:
        S.append(StageResult("조회", Status.STOP, f"주문 조회 실패 — {e}"))
        run.message = f"주문 {order_id}을(를) 조회하지 못했습니다."
        return
    if facts.approval is ApprovalState.LOOKUP_FAILED:
        S.append(StageResult("조회", Status.DEGRADED,
                             f"승인 조회 {attempt}회 모두 실패 — 승인 상태 모름으로 진행", attempt))
    else:
        S.append(StageResult("조회", Status.OK, f"승인 상태 {facts.approval.value}", attempt))

    # 4. 판정 — 정책 엔진은 모르는 값을 보류로 바꿔 판정하므로 항상 결과가 있다
    d = decide(facts)
    run.decision = d
    S.append(StageResult("판정", Status.OK, f"{d.verdict.value} — " + "; ".join(
        f"{f.rule} {f.verdict.value}" for f in d.findings)))

    # 5. 실행 — 실행 의도 + 앞 단계가 모두 OK일 때만
    candidates = suggest(d)
    labels = ", ".join(ACTIONS[c][0] for c in candidates) or "없음"
    if req["intent"] != "실행":
        S.append(StageResult("실행", Status.OK, f"조회 요청 — 제안만 함 (후보: {labels})"))
    elif any(s.status is not Status.OK for s in S):
        S.append(StageResult("실행", Status.DEGRADED, f"사실이 불완전해 실행하지 않음 (후보: {labels})"))
    elif not candidates:
        S.append(StageResult("실행", Status.DEGRADED, "실행 요청이지만 판정상 실행할 행동 없음"))
    else:
        for code in candidates[:limits.max_actions]:
            run.actions.append(run_action(con, code, order_id, actor))
        r = run.actions[-1]
        ok = r.outcome == "DONE"
        S.append(StageResult("실행", Status.OK if ok else Status.DEGRADED,
                             f"{r.action} → {r.outcome} {r.detail}"))
        if ok:                                   # 실행 후 재조회
            d = decide(load(con, order_id))
            run.decision = d

    # 6. 설명 — LLM 설명은 검증을 통과해야 쓴다. 실패하면 판정 원문
    executed = [f"{r.action}: {r.outcome} {r.detail}" for r in run.actions]
    text_out, why = None, ""
    if explain is llm_explain and run.llm_calls >= limits.max_llm_calls:
        why = "LLM 호출 상한 도달"
    else:
        run.llm_calls += explain is llm_explain
        try:
            text_out = explain(d, executed)
        except Exception as e:                   # 설명 실패는 판정을 막지 않는다
            why = f"설명 생성 실패 {type(e).__name__}"
    if text_out is not None and explain is not engine_explain:   # 판정 원문은 검증 대상이 아니다
        chk = verify_explanation(d, text_out, extra=" ".join(executed))
        if not chk.ok:
            why, text_out = f"설명 검증 실패 {chk.problems}", None
    if text_out is None:
        S.append(StageResult("설명", Status.DEGRADED, why + " — 판정 원문으로 대체"))
        text_out = engine_explain(d, executed)
    else:
        S.append(StageResult("설명", Status.OK, "검증 통과" if explain is not engine_explain else "판정 원문"))
    run.message = text_out

"""출고 정책 판정 — 같은 사실이 들어오면 항상 같은 결론과 근거를 낸다.

판정은 세 가지다.
    ALLOW  출고 가능
    HOLD   보류 (부족·미확인 — 무엇을 하면 풀리는지 next_actions에 적는다)
    REJECT 거절 (명시적 거절, 품질 불합격, 예외 대상이 아닌 연체)

규칙 버전을 결과에 남겨, 정책이 바뀐 뒤에도 당시 판단을 재현할 수 있게 한다.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from .facts import ApprovalState, OrderFacts

POLICY_VERSION = "shipment-policy/2026-12-01"
OVERDUE_LIMIT_DAYS = 90          # 이 일수 이상 연체면 별도 승인 필요
EXCEPTION_GRADE = "VIP"          # 연체 예외 승인을 요청할 수 있는 등급
EXCEPTION_APPROVER = "영업본부장"


class Verdict(str, Enum):
    ALLOW = "ALLOW"
    HOLD = "HOLD"
    REJECT = "REJECT"


@dataclass
class Finding:
    rule: str          # 규칙 ID
    verdict: Verdict   # 이 규칙 하나만 보았을 때의 판정
    reason: str        # 사람이 읽는 근거
    facts: dict        # 근거로 쓴 사실 값


@dataclass
class Decision:
    order_id: str
    verdict: Verdict
    findings: list[Finding] = field(default_factory=list)
    next_actions: list[str] = field(default_factory=list)
    policy_version: str = POLICY_VERSION

    def explain(self) -> str:
        lines = [f"[{self.verdict.value}] 주문 {self.order_id} ({self.policy_version})"]
        for f in self.findings:
            lines.append(f"  - {f.rule} {f.verdict.value}: {f.reason}")
        for a in self.next_actions:
            lines.append(f"  > 다음 조치: {a}")
        return "\n".join(lines)


def available_to_ship(f: OrderFacts) -> int:
    """즉시 출고에 쓸 수 있는 재고 = 물리 재고 - 다른 주문 할당 - 안전 재고."""
    return max(0, f.on_hand - f.allocated_to_others - f.safety_stock)


def check_stock(f: OrderFacts) -> Finding:
    avail = available_to_ship(f)
    facts = {"on_hand": f.on_hand, "allocated_to_others": f.allocated_to_others,
             "safety_stock": f.safety_stock, "available": avail, "quantity": f.quantity}
    if avail >= f.quantity:
        return Finding("R1-재고", Verdict.ALLOW, f"가용 {avail}개 ≥ 주문 {f.quantity}개", facts)
    short = f.quantity - avail
    if f.split_allowed:
        reason = f"가용 {avail}개, {short}개 부족 — 분할 출고 가능"
    else:
        reason = f"가용 {avail}개, {short}개 부족 — 분할 출고 불가"
    return Finding("R1-재고", Verdict.HOLD, reason, {**facts, "shortage": short})


def check_overdue(f: OrderFacts, limit: int = OVERDUE_LIMIT_DAYS) -> Finding:
    facts = {"overdue_days": f.overdue_days, "grade": f.customer_grade,
             "approval": f.approval.value}
    if f.overdue_days is None:   # 기록이 없다 ≠ 연체가 없다 (14장)
        return Finding("R2-연체", Verdict.HOLD, "연체 정보 없음 — 연체 여부 미확인", facts)
    if f.overdue_days < limit:
        return Finding("R2-연체", Verdict.ALLOW,
                       f"연체 {f.overdue_days}일 < {limit}일", facts)
    head = f"연체 {f.overdue_days}일 ≥ {limit}일"
    if f.approval is ApprovalState.APPROVED:
        return Finding("R2-연체", Verdict.ALLOW, f"{head}, 예외 승인 완료", facts)
    if f.approval is ApprovalState.REJECTED:
        return Finding("R2-연체", Verdict.REJECT, f"{head}, 예외 승인 거절됨", facts)
    if f.customer_grade != EXCEPTION_GRADE:
        return Finding("R2-연체", Verdict.REJECT,
                       f"{head}, {f.customer_grade} 등급은 예외 승인 대상 아님", facts)
    state = {
        ApprovalState.NOT_FOUND: "승인 기록 없음",
        ApprovalState.REQUESTED: "승인 요청 후 대기 중",
        ApprovalState.LOOKUP_FAILED: "승인 조회 실패 — 승인 여부 미확인",
        ApprovalState.CONFLICT: "승인·거절 기록 충돌 — 승인 여부 판단 불가",
    }[f.approval]
    return Finding("R2-연체", Verdict.HOLD, f"{head}, {state}", facts)


def check_quality(f: OrderFacts) -> Finding:
    facts = {"stock_quality": f.stock_quality}
    if f.stock_quality == "PASSED":
        return Finding("R3-품질", Verdict.ALLOW, "출고 대상 재고 품질 검사 합격", facts)
    if f.stock_quality == "FAILED":
        return Finding("R3-품질", Verdict.REJECT, "출고 대상 재고 품질 검사 불합격", facts)
    return Finding("R3-품질", Verdict.HOLD, "출고 대상 재고 품질 검사 결과 미확인", facts)


def next_actions_for(f: OrderFacts, findings: list[Finding]) -> list[str]:
    acts = []
    by_rule = {x.rule: x for x in findings}
    stock, overdue, quality = by_rule["R1-재고"], by_rule["R2-연체"], by_rule["R3-품질"]
    if stock.verdict is Verdict.HOLD:
        acts.append(f"추가 생산 {stock.facts['shortage']}개의 설비·시간·품질 검사 일정 확인")
    if overdue.verdict is Verdict.HOLD:
        if f.overdue_days is None:
            acts.append("여신 담당에게 연체 기록 확인 요청 — 확인 전에는 승인 요청을 만들지 않음")
        elif f.approval is ApprovalState.LOOKUP_FAILED:
            acts.append("승인 기록 재조회 — 기록 없음이 확인될 때까지 승인 요청을 만들지 않음")
        elif f.approval is ApprovalState.NOT_FOUND:
            acts.append(f"{EXCEPTION_APPROVER}에게 연체 예외 승인 요청 생성 (권한 확인 후)")
        elif f.approval is ApprovalState.REQUESTED:
            acts.append("기존 승인 요청 결과 대기 (중복 요청 금지)")
        elif f.approval is ApprovalState.CONFLICT:
            acts.append("승인 담당 부서에 기록 정정 요청 — 새 승인 요청은 만들지 않음")
    if quality.verdict is Verdict.HOLD:
        acts.append("품질 검사 결과 조회")
    return acts


def decide(f: OrderFacts, limit: int = OVERDUE_LIMIT_DAYS, version: str = POLICY_VERSION) -> Decision:
    """limit·version: 다른 정책 버전으로 판정할 때 쓴다 (38장). 기본값은 현행 정책."""
    findings = [check_stock(f), check_overdue(f, limit), check_quality(f)]
    verdicts = {x.verdict for x in findings}
    if Verdict.REJECT in verdicts:
        verdict = Verdict.REJECT
    elif Verdict.HOLD in verdicts:
        verdict = Verdict.HOLD
    else:
        verdict = Verdict.ALLOW
    actions = [] if verdict is Verdict.REJECT else next_actions_for(f, findings)
    return Decision(f.order_id, verdict, findings, actions, version)

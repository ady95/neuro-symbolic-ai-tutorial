"""LLM이 쓴 설명을 판정 결과와 대조한다 (24·25장).

설명은 LLM이 쓰지만, 설명 속 수량·판정·정책 버전은 판정 결과에 있는 값이어야 한다.
이 검사는 '없는 숫자'와 '다른 판정어'는 잡지만, 있는 숫자를 엉뚱한 항목에 붙인
오류는 잡지 못한다 — 그 한계도 결과에 그대로 드러나게 한다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .policy import Decision, Verdict

# 주문 전체의 판정을 나타내는 표현. 규칙 하나의 통과를 말하는 '허용'은 넣지 않는다
# (첫 버전에서 "연체 조건은 허용 판정"을 최종 판정으로 오인했다 — 25장)
VERDICT_WORDS = {
    Verdict.ALLOW: ("출고 가능합니다", "출고할 수 있습니다", "출고 허용"),
    Verdict.HOLD: ("보류",),
    Verdict.REJECT: ("거절", "출고 불가 판정"),
}
_NUM = re.compile(r"\d[\d,]*")
_POLICY = re.compile(r"shipment-policy/\d{4}-\d{2}-\d{2}")


@dataclass
class Check:
    ok: bool
    problems: list[str] = field(default_factory=list)


def allowed_numbers(d: Decision) -> set[int]:
    nums: set[int] = set()
    for f in d.findings:
        for v in f.facts.values():
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                nums.add(int(v))
        nums.update(int(n.replace(",", "")) for n in _NUM.findall(f.reason))
    for a in d.next_actions:
        nums.update(int(n.replace(",", "")) for n in _NUM.findall(a))
    nums.update(int(n) for n in re.findall(r"\d+", d.order_id))
    nums.update(int(n) for n in re.findall(r"\d+", d.policy_version))
    return nums


def verify_explanation(d: Decision, text: str, extra: str = "") -> Check:
    """extra: 판정 외에 설명에 써도 되는 사실(실행한 행동 결과 등)의 원문."""
    problems = []
    body = _POLICY.sub("", text)
    allowed = allowed_numbers(d) | {int(n.replace(",", "")) for n in _NUM.findall(extra)}
    unknown = sorted({int(n.replace(",", "")) for n in _NUM.findall(body)} - allowed)
    if unknown:
        problems.append(f"판정 결과에 없는 숫자: {unknown}")
    for v, words in VERDICT_WORDS.items():
        if v is not d.verdict and any(w in text for w in words):
            problems.append(f"판정({d.verdict.value})과 다른 판정어 사용: {v.value}")
    for cited in _POLICY.findall(text):
        if cited != d.policy_version:
            problems.append(f"다른 정책 버전 인용: {cited}")
    return Check(not problems, problems)


# ---------------------------------------------------------------- 24장: 구조화 대조
# 단어 검사는 '없는 숫자'만 잡는다. 숫자가 어느 항목에 붙었는지, 미확인 조건을 다른
# 상태로 바꿔 말했는지, 보류 사유를 다른 규칙으로 바꿨는지는 설명을 다시 구조화해야 보인다.
CLAIM_PROMPT = """아래 설명문이 주장하는 내용만 JSON으로 옮기세요. 설명문에 없는 값은 null로 두고 추측하지 마세요.
{"verdict": "출고 가능"|"보류"|"거절"|null,
 "available": 출고 가능(가용) 수량 정수|null, "shortage": 부족 수량 정수|null,
 "order_qty": 주문 수량 정수|null, "overdue_days": 연체일 정수|null,
 "approval": "기록 없음"|"요청됨"|"대기 중"|"승인됨"|"거절됨"|null,
 "quality": "합격"|"불합격"|null,
 "hold_reasons": 출고를 막는 이유로 든 항목 목록, 각 항목은 "재고"|"연체"|"품질"|"기타"}"""

_VERDICT_KO = {Verdict.ALLOW: "출고 가능", Verdict.HOLD: "보류", Verdict.REJECT: "거절"}
_APPROVAL_KO = {"NOT_FOUND": "기록 없음", "REQUESTED": "요청됨", "APPROVED": "승인됨", "REJECTED": "거절됨"}
_RULE_REASON = {"R1-재고": "재고", "R2-연체": "연체", "R3-품질": "품질"}


def expected_claims(d: Decision) -> dict:
    """판정 결과에서 설명이 지켜야 할 값을 뽑는다."""
    f = {k: v for x in d.findings for k, v in x.facts.items()}
    approval = f.get("approval")
    return {
        "verdict": _VERDICT_KO[d.verdict],
        "available": f.get("available"), "shortage": f.get("shortage"),
        "order_qty": f.get("quantity"), "overdue_days": f.get("overdue_days"),
        "approval": _APPROVAL_KO.get(getattr(approval, "value", approval)),
        "quality": {"PASSED": "합격", "FAILED": "불합격"}.get(f.get("stock_quality")),
        "hold_reasons": sorted(_RULE_REASON[x.rule] for x in d.findings
                               if x.verdict is not Verdict.ALLOW and x.rule in _RULE_REASON),
    }


def check_claims(d: Decision, claims: dict, required: tuple[str, ...] = ("verdict",)) -> Check:
    """설명에서 뽑은 주장을 판정 결과와 항목별로 대조한다.

    말하지 않은 항목(null)은 틀린 것이 아니다. 다만 required에 있으면 누락으로 본다.
    """
    want = expected_claims(d)
    problems = []
    for key, exp in want.items():
        got = claims.get(key)
        if key == "hold_reasons":
            got = sorted(set(got or []))
            extra = sorted(set(got) - set(exp))
            if extra:
                problems.append(f"막지 않은 항목을 보류 사유로 듦: {extra}")
            if key in required and set(exp) - set(got):
                problems.append(f"보류 사유 누락: {sorted(set(exp) - set(got))}")
            continue
        if got is None:
            if key in required:
                problems.append(f"{key} 누락")
            continue
        if got != exp:
            problems.append(f"{key}: 설명 {got} ≠ 판정 {exp}")
    return Check(not problems, problems)

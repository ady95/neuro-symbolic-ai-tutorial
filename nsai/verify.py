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

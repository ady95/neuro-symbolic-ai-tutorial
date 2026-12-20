"""출고 결정표와 불변 조건 검사 (15장).

판단에 영향을 주는 조건을 모두 조합해 결정표를 펼치고,
'어떤 경우에도 지켜져야 하는 성질(불변 조건)'을 모든 행에 대해 검사한다.
예외 규칙을 고칠 때마다 이 검사를 돌리면, 예외가 엉뚱한 규칙까지 덮는지 바로 드러난다.
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass
from typing import Callable

from .facts import ApprovalState, OrderFacts
from .policy import Decision, Verdict, decide

# 조건 축: 각 값은 기준 사례(O-17)를 기준으로 바꿀 필드
AXES = {
    "재고": {"충분": {"allocated_to_others": 200}, "부족": {"allocated_to_others": 300}},
    "연체": {"89일": {"overdue_days": 89}, "120일": {"overdue_days": 120}},
    "등급": {"VIP": {"customer_grade": "VIP"}, "일반": {"customer_grade": "STANDARD"}},
    "승인": {s.value: {"approval": s} for s in ApprovalState},
    "품질": {q: {"stock_quality": q} for q in ("PASSED", "UNKNOWN", "FAILED")},
}


@dataclass
class Row:
    case: dict          # 축 이름 → 값 이름
    facts: OrderFacts
    decision: Decision


def expand(base: OrderFacts, decide_fn: Callable[[OrderFacts], Decision] = decide) -> list[Row]:
    rows = []
    names = list(AXES)
    for combo in itertools.product(*(AXES[n].items() for n in names)):
        changes, case = {}, {}
        for name, (label, ch) in zip(names, combo):
            case[name] = label
            changes.update(ch)
        f = base.with_changes(**changes)
        rows.append(Row(case, f, decide_fn(f)))
    return rows


# 불변 조건: (이름, 위반이면 True를 돌려주는 함수)
def _acts(r: Row) -> str:
    return " ".join(r.decision.next_actions)


INVARIANTS: list[tuple[str, Callable[[Row], bool]]] = [
    ("I1 품질 합격이 아니면 출고 허용 금지",
     lambda r: r.decision.verdict is Verdict.ALLOW and r.case["품질"] != "PASSED"),
    ("I2 재고가 부족하면 출고 허용 금지 (분할 불가)",
     lambda r: r.decision.verdict is Verdict.ALLOW and r.case["재고"] == "부족"),
    ("I3 90일 이상 연체는 승인 없이 출고 허용 금지",
     lambda r: r.decision.verdict is Verdict.ALLOW and r.case["연체"] == "120일"
     and r.case["승인"] != "APPROVED"),
    ("I4 명시적 거절이면 출고 허용 금지",
     lambda r: r.decision.verdict is Verdict.ALLOW and r.case["연체"] == "120일"
     and r.case["승인"] == "REJECTED"),
    ("I5 조회 실패·충돌·대기 중에는 승인 요청 생성 금지",
     lambda r: r.case["승인"] in ("LOOKUP_FAILED", "CONFLICT", "REQUESTED")
     and "요청 생성" in _acts(r)),
    ("I6 일반 등급은 연체 예외 승인 요청 대상 아님",
     lambda r: r.case["등급"] == "일반" and "예외 승인 요청" in _acts(r)),
    ("I7 거절 판정에는 다음 조치를 붙이지 않음",
     lambda r: r.decision.verdict is Verdict.REJECT and r.decision.next_actions != []),
]

# 두 행을 비교하는 불변 조건: 등급만 다른 두 행, 연체가 90일 미만이면 판정이 같아야 한다
_ORDER = {Verdict.REJECT: 0, Verdict.HOLD: 1, Verdict.ALLOW: 2}


def pair_violations(rows: list[Row]) -> list[str]:
    out = []
    index = {tuple(r.case.values()): r for r in rows}
    for r in rows:
        if r.case["연체"] != "89일" or r.case["등급"] != "VIP":
            continue
        twin = index[tuple({**r.case, "등급": "일반"}.values())]
        if r.decision.verdict != twin.decision.verdict:
            out.append(f"I8 연체 90일 미만인데 등급만으로 판정이 달라짐: {r.case}")
    for r in rows:   # 승인 상태를 APPROVED로 바꿨는데 판정이 나빠지면 안 된다
        better = index[tuple({**r.case, "승인": "APPROVED"}.values())]
        if _ORDER[better.decision.verdict] < _ORDER[r.decision.verdict]:
            out.append(f"I9 승인을 받았는데 판정이 나빠짐: {r.case}")
    return out


def check(rows: list[Row]) -> dict[str, list[dict]]:
    """불변 조건별 위반 행 목록."""
    result = {name: [r.case for r in rows if bad(r)] for name, bad in INVARIANTS}
    for msg in pair_violations(rows):
        key = msg.split(":")[0]
        result.setdefault(key, []).append(msg)
    return {k: v for k, v in result.items() if v}


def to_markdown(rows: list[Row]) -> str:
    head = list(AXES) + ["판정", "근거 규칙"]
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for r in rows:
        rules = ", ".join(f.rule for f in r.decision.findings if f.verdict is not Verdict.ALLOW)
        lines.append("| " + " | ".join(list(r.case.values()) + [r.decision.verdict.value, rules or "-"]) + " |")
    return "\n".join(lines)

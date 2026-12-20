"""2장 실습: '급한 VIP 주문은 먼저 처리한다'를 규칙으로 옮기고, 빠진 조건을 찾아 간다.

    python ch02/expert_rules.py
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from nsai.facts import ApprovalState, OrderFacts, connect, load_order_facts  # noqa: E402
from nsai.policy import decide  # noqa: E402


def cases(base: OrderFacts) -> dict[str, OrderFacts]:
    """기준 사례 O-17에서 조건을 바꾼 주문 다섯 건 (모두 긴급 주문)."""
    return {
        "K1 기준 사례 O-17": base,
        "K2 VIP·연체 없음·재고 충분": base.with_changes(overdue_days=0, allocated_to_others=200),
        "K3 일반 등급·연체 120일": base.with_changes(customer_grade="STANDARD"),
        "K4 VIP·연체 없음·재고 부족": base.with_changes(overdue_days=0),
        "K5 VIP·승인 완료·재고 충분": base.with_changes(approval=ApprovalState.APPROVED,
                                                allocated_to_others=200),
    }


def available(f: OrderFacts) -> int:
    return f.on_hand - f.allocated_to_others - f.safety_stock


# 규칙: (이름, 조건, 결론). 결론은 ALLOW(먼저 출고) / HOLD / REJECT
RULES_V1 = [
    ("VIP 긴급 우선", lambda f: f.customer_grade == "VIP", "ALLOW"),
    ("기본", lambda f: True, "HOLD"),
]
# 물류팀 인터뷰: "VIP라도 재고가 없으면 못 내보내요. 할당분이랑 안전 재고는 빼야 하고요."
RULES_V2 = [
    ("가용 재고 부족", lambda f: available(f) < f.quantity and not f.split_allowed, "HOLD"),
] + RULES_V1
# 여신팀 인터뷰: "연체 90일 넘으면 승인 없이는 안 돼요. VIP만 예외 요청이 되고, 일반은 거절."
RULES_V3 = [
    ("연체·일반 등급", lambda f: f.overdue_days >= 90 and f.approval is not ApprovalState.APPROVED
     and f.customer_grade != "VIP", "REJECT"),
    ("연체·승인 없음", lambda f: f.overdue_days >= 90 and f.approval is not ApprovalState.APPROVED,
     "HOLD"),
] + RULES_V2

VERSIONS = [
    ("v1", RULES_V1, "영업본부장의 한 문장"),
    ("v2", RULES_V2, "물류팀 인터뷰 — 가용 재고(할당·안전 재고·분할 출고)"),
    ("v3", RULES_V3, "여신팀 인터뷰 — 연체 90일, 승인, 등급별 예외"),
]


def first_match(rules, f: OrderFacts) -> tuple[str, str]:
    """위에서부터 처음 맞는 규칙 하나만 쓴다 (규칙 순서가 곧 우선순위)."""
    for name, cond, concl in rules:
        if cond(f):
            return concl, name
    raise RuntimeError("맞는 규칙 없음")


def fired(rules, f: OrderFacts) -> list[str]:
    return [f"{name}→{concl}" for name, cond, concl in rules if cond(f) and name != "기본"]


def main():
    base = load_order_facts(connect(), "O-17")
    ks = cases(base)
    expected = {k: decide(f).verdict.value for k, f in ks.items()}

    print("=== 1. 규칙 버전별 판정 (정답: 5장 정책 엔진)")
    for ver, rules, source in VERSIONS:
        wrong = 0
        print(f"\n[{ver}] 지식 출처: {source} / 규칙 {len(rules)}개")
        for k, f in ks.items():
            got, by = first_match(rules, f)
            ok = got == expected[k]
            wrong += not ok
            print(f"  {k:22} → {got:6} ({by}) 정답 {expected[k]:6} {'OK' if ok else '틀림'}")
        print(f"  틀린 건수: {wrong}/{len(ks)}")

    print("\n=== 2. 아직 인터뷰하지 않은 상황")
    new = {
        "K6 VIP·승인 거절·재고 충분": base.with_changes(approval=ApprovalState.REJECTED,
                                                allocated_to_others=200),
        "K7 VIP·연체 없음·품질 미확인": base.with_changes(overdue_days=0, allocated_to_others=200,
                                                 stock_quality="PENDING"),
    }
    for k, f in new.items():
        got, by = first_match(RULES_V3, f)
        exp = decide(f).verdict.value
        print(f"  {k:22} → {got:6} ({by}) 정답 {exp:6} {'OK' if got == exp else '틀림'}")

    print("\n=== 3. 규칙 충돌: 같은 규칙, 순서만 다르게")
    appended = RULES_V1[:1] + RULES_V3[:2] + RULES_V1[1:]
    f = ks["K1 기준 사례 O-17"]
    print("  O-17에 맞는 규칙:", fired(RULES_V3, f))
    print("  우선순위 v3 순서     →", first_match(RULES_V3, f))
    print("  VIP 규칙을 맨 앞에 둠 →", first_match(appended, f))


if __name__ == "__main__":
    main()

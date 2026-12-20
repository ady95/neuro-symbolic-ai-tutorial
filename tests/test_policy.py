import pytest

from nsai.facts import ApprovalState
from nsai.policy import Verdict, available_to_ship, decide


def rules(decision):
    return {f.rule: f.verdict for f in decision.findings}


def test_baseline_facts(o17):
    assert (o17.on_hand, o17.allocated_to_others, o17.safety_stock) == (1500, 300, 300)
    assert o17.quantity == 1000 and o17.split_allowed is False
    assert o17.overdue_days == 120 and o17.customer_grade == "VIP"
    assert o17.approval is ApprovalState.NOT_FOUND
    assert available_to_ship(o17) == 900


def test_baseline_decision_is_hold(o17):
    d = decide(o17)
    assert d.verdict is Verdict.HOLD
    assert rules(d) == {"R1-재고": Verdict.HOLD, "R2-연체": Verdict.HOLD, "R3-품질": Verdict.ALLOW}
    assert d.findings[0].facts["shortage"] == 100
    assert any("승인 요청 생성" in a for a in d.next_actions)


def test_counterexample_allocation_200_still_hold(o17):
    """재고 조건만 충족 → 승인 불명확이므로 여전히 보류."""
    d = decide(o17.with_changes(allocated_to_others=200))
    assert available_to_ship(o17.with_changes(allocated_to_others=200)) == 1000
    assert d.verdict is Verdict.HOLD
    assert rules(d)["R1-재고"] is Verdict.ALLOW
    assert rules(d)["R2-연체"] is Verdict.HOLD


def test_counterexample_approval_only_still_short(o17):
    """승인만 완료 → 100개 부족은 그대로."""
    d = decide(o17.with_changes(approval=ApprovalState.APPROVED))
    assert d.verdict is Verdict.HOLD
    assert rules(d)["R2-연체"] is Verdict.ALLOW
    assert d.findings[0].facts["shortage"] == 100


def test_both_conditions_fixed_allows(o17):
    d = decide(o17.with_changes(allocated_to_others=200, approval=ApprovalState.APPROVED))
    assert d.verdict is Verdict.ALLOW


@pytest.mark.parametrize("days, needs_approval", [(89, False), (90, True), (91, True)])
def test_overdue_boundary(o17, days, needs_approval):
    f = o17.with_changes(overdue_days=days, allocated_to_others=200)
    d = decide(f)
    assert (rules(d)["R2-연체"] is Verdict.HOLD) == needs_approval


def test_lookup_failure_is_not_absence(o17):
    """조회 실패면 요청을 만들지 않고 재조회부터."""
    d = decide(o17.with_changes(approval=ApprovalState.LOOKUP_FAILED))
    assert d.verdict is Verdict.HOLD
    assert any("재조회" in a for a in d.next_actions)
    assert not any("요청 생성" in a for a in d.next_actions)


def test_explicit_rejection_rejects(o17):
    d = decide(o17.with_changes(approval=ApprovalState.REJECTED))
    assert d.verdict is Verdict.REJECT and d.next_actions == []


def test_vip_exception_only_for_overdue(o17):
    """VIP 예외는 연체 규칙에만 — 일반 고객은 승인 요청 대상이 아니다."""
    d = decide(o17.with_changes(customer_grade="STANDARD", allocated_to_others=200))
    assert d.verdict is Verdict.REJECT


def test_approved_but_quality_unknown_blocks(o17):
    """승인 완료와 품질 미확인이 동시에 → 출고 차단(보류)."""
    d = decide(o17.with_changes(allocated_to_others=200, approval=ApprovalState.APPROVED,
                                stock_quality="UNKNOWN"))
    assert d.verdict is Verdict.HOLD
    assert rules(d)["R3-품질"] is Verdict.HOLD


def test_lookup_failed_from_db(con):
    """DB에서 승인 테이블 조회가 실패하면 LOOKUP_FAILED가 된다."""
    from nsai.facts import load_order_facts

    con.execute("DROP TABLE approval")
    assert load_order_facts(con, "O-17").approval is ApprovalState.LOOKUP_FAILED

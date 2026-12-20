import sys
from pathlib import Path

from nsai.decision_table import check, expand
from nsai.facts import ApprovalState, load_order_facts

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "ch15"))
from exceptions import (decide_approval_overrides, decide_vip_first,  # noqa: E402
                        decide_vip_skips_overdue)


def test_current_policy_has_no_violation(o17):
    rows = expand(o17)
    assert len(rows) == 144
    assert check(rows) == {}


def test_wrong_exceptions_are_caught(o17):
    assert "I3 90일 이상 연체는 승인 없이 출고 허용 금지" in check(expand(o17, decide_vip_skips_overdue))
    assert "I1 품질 합격이 아니면 출고 허용 금지" in check(expand(o17, decide_approval_overrides))
    assert len(check(expand(o17, decide_vip_first))) >= 4


def test_conflicting_records_become_conflict(con):
    con.execute("INSERT INTO approval VALUES ('AP-02','O-17','OVERDUE_EXCEPTION','APPROVED','영업본부장')")
    con.execute("INSERT INTO approval VALUES ('AP-03','O-17','OVERDUE_EXCEPTION','REJECTED','영업본부장')")
    assert load_order_facts(con, "O-17").approval is ApprovalState.CONFLICT


def test_approval_on_other_order_does_not_count(con):
    con.execute("INSERT INTO approval VALUES ('AP-01','O-12','OVERDUE_EXCEPTION','APPROVED','영업본부장')")
    assert load_order_facts(con, "O-17").approval is ApprovalState.NOT_FOUND


def test_requested_then_approved_is_approved(con):
    con.execute("INSERT INTO approval VALUES ('AP-04','O-17','OVERDUE_EXCEPTION','REQUESTED','영업본부장')")
    assert load_order_facts(con, "O-17").approval is ApprovalState.REQUESTED
    con.execute("INSERT INTO approval VALUES ('AP-05','O-17','OVERDUE_EXCEPTION','APPROVED','영업본부장')")
    assert load_order_facts(con, "O-17").approval is ApprovalState.APPROVED

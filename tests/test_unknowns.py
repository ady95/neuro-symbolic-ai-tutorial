"""14장: '모름'을 0이나 '없음'으로 바꾸지 않는다."""
import shutil
import sys
from pathlib import Path

import pytest

from nsai.actions import available_actions
from nsai.facts import ApprovalState, load_order_facts
from nsai.kg import build_graph
from nsai.policy import Verdict, decide

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "ch14"))
import unknowns  # noqa: E402


def _r2(d):
    return next(x for x in d.findings if x.rule == "R2-연체")


def test_missing_overdue_is_unknown_not_zero(con):
    con.execute("DELETE FROM receivable WHERE customer_id = 'C-001'")
    con.commit()
    f = load_order_facts(con, "O-17")
    assert f.overdue_days is None
    d = decide(f)
    assert _r2(d).verdict is Verdict.HOLD
    assert any("여신" in a for a in d.next_actions)
    assert not any("승인 요청 생성" in a for a in d.next_actions)


def test_missing_overdue_blocks_exception_request(con):
    con.execute("DELETE FROM receivable WHERE customer_id = 'C-001'")
    con.commit()
    req = next(a for a in available_actions(con, "O-17", "U-KIM")
               if a["code"] == "request")
    assert not req["enabled"]
    assert any("여신" in b for b in req["blocked_by"])


def test_lookup_failure_is_not_absence(con):
    con.execute("ALTER TABLE approval RENAME TO approval_offline")
    con.commit()
    f = load_order_facts(con, "O-17")
    assert f.approval is ApprovalState.LOOKUP_FAILED
    assert not any("승인 요청 생성" in a for a in decide(f).next_actions)


@pytest.mark.skipif(shutil.which("java") is None, reason="Java 런타임 필요")
def test_owl_needs_closure_to_conclude_unapproved(con):
    g = build_graph(con)
    unknowns.add_approval_classes(g)
    assert unknowns.classes_of(g, "O-17") == []
    unknowns.close_approvals(g, "O-17")
    assert unknowns.classes_of(g, "O-17") == ["UnapprovedOrder"]

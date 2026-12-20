"""2장: 규칙 버전이 늘수록 기준 사례는 맞지만, 인터뷰하지 않은 상황은 여전히 틀린다."""
import sys
from pathlib import Path

from nsai.facts import ApprovalState, load_order_facts
from nsai.policy import decide

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "ch02"))
import expert_rules as er  # noqa: E402


def _wrong(rules, ks):
    return sum(er.first_match(rules, f)[0] != decide(f).verdict.value for f in ks.values())


def test_versions_converge_on_known_cases(con):
    ks = er.cases(load_order_facts(con, "O-17"))
    assert [_wrong(r, ks) for _, r, _ in er.VERSIONS] == [3, 1, 0]


def test_unseen_case_still_wrong(con):
    f = load_order_facts(con, "O-17").with_changes(approval=ApprovalState.REJECTED,
                                                   allocated_to_others=200)
    assert er.first_match(er.RULES_V3, f)[0] == "HOLD"
    assert decide(f).verdict.value == "REJECT"


def test_rule_order_changes_result(con):
    f = load_order_facts(con, "O-17")
    appended = er.RULES_V1[:1] + er.RULES_V3[:2] + er.RULES_V1[1:]
    assert er.first_match(er.RULES_V3, f)[0] == "HOLD"
    assert er.first_match(appended, f)[0] == "ALLOW"

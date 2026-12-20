"""32장: 세무 상담 — 진술과 증빙, 적용 시점, 필요한 질문만, 전문가 검토 (실습용 가상 규칙)."""
from datetime import date

import pytest

from nsai.tax import EVIDENCE_REQUEST, assess, load_tax, rules

R01 = {"doc": "R-01", "acquired_on": date(2025, 12, 20), "amount": 4_500_000}
BASE = {"acquired_on": date(2025, 12, 20), "amount": 4_500_000, "use": "BUSINESS"}


@pytest.fixture(scope="module")
def g():
    return load_tax()


def test_rule_version_by_date(g):
    assert rules(g, date(2025, 12, 31)) == [("TR-2025", 3_000_000)]
    assert rules(g, date(2026, 1, 1)) == [("TR-2026", 5_000_000)]
    assert len(rules(g, None)) == 2


def test_base_case_answer(g):
    a = assess(g, BASE, [R01])
    assert (a.status, a.rule) == ("ANSWER", "TR-2025") and a.conclusion.startswith("5년 분할")


def test_limit_is_inclusive(g):
    a = assess(g, dict(BASE, amount=3_000_000), [dict(R01, amount=3_000_000)])
    assert a.conclusion.startswith("즉시")


def test_evidence_overrides_statement(g):
    a = assess(g, BASE, [dict(R01, acquired_on=date(2026, 1, 5))])
    assert (a.status, a.rule) == ("ANSWER", "TR-2026") and a.conclusion.startswith("즉시")
    assert a.conflicts and "증빙 기준" in a.conflicts[0]


def test_statement_only_is_conditional(g):
    a = assess(g, BASE, [])
    assert a.status == "CONDITIONAL" and a.questions == [EVIDENCE_REQUEST]


def test_ask_date_only_when_it_changes_conclusion(g):
    a = assess(g, {"amount": 4_500_000, "use": "BUSINESS"})
    assert a.status == "ASK" and len(a.questions) == 1 and "날짜" in a.questions[0]
    b = assess(g, {"amount": 2_500_000, "use": "BUSINESS"})
    assert b.status == "CONDITIONAL" and b.rule == "모든 버전"
    c = assess(g, {"amount": 6_000_000, "use": "BUSINESS"})        # 두 버전 모두 분할
    assert c.status == "CONDITIONAL" and c.conclusion.startswith("5년 분할")


def test_evidence_fills_missing_date(g):
    a = assess(g, {"amount": 4_500_000, "use": "BUSINESS"}, [dict(R01, acquired_on=date(2026, 1, 5))])
    assert (a.status, a.rule) == ("ANSWER", "TR-2026")


def test_missing_amount_and_use_asked_first(g):
    a = assess(g, {})
    assert a.status == "ASK" and len(a.questions) == 2 and "부가세 제외" in a.questions[0]


def test_mixed_use_goes_to_review(g):
    a = assess(g, dict(BASE, use="MIXED"), [R01])
    assert a.status == "REVIEW" and a.conclusion and not a.rule


def test_personal_use_not_applicable(g):
    assert "대상이 아님" in assess(g, dict(BASE, use="PERSONAL"), [R01]).conclusion


def test_date_outside_versions_goes_to_review(g):
    a = assess(g, dict(BASE, acquired_on=date(2024, 6, 1)), [dict(R01, acquired_on=date(2024, 6, 1))])
    assert a.status == "REVIEW" and "규칙 버전" in a.conclusion

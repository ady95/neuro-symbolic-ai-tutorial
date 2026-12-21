"""38장: 정책 버전 레지스트리, 과거 판정 재현, 영향 분석, 회귀 검사."""
from collections import Counter
from datetime import date

import pytest

from nsai.decision_table import check
from nsai.facts import connect, load_order_facts
from nsai.maintenance import (PolicyVersion, add_version, decide_with, history, impact, load_registry,
                              pair_violations_param, policy_for, replay, table_rows, unexpected_changes,
                              versions)
from nsai.policy import POLICY_VERSION, Verdict, decide

NEW = PolicyVersion("shipment-policy/2027-03-01", date(2027, 3, 1), 60, "FIN-REG-007 제6판(안)",
                    "PROPOSED", "RECEIVED_DATE")


@pytest.fixture
def g():
    g = load_registry()
    add_version(g, NEW)
    return g


@pytest.fixture(scope="module")
def records():
    return history()


@pytest.fixture(scope="module")
def base():
    con = connect()
    yield load_order_facts(con, "O-17")
    con.close()


def test_registry_active_only_by_default(g):
    assert [v.overdue_limit for v in versions(g)] == [60, 90]
    assert [v.overdue_limit for v in versions(g, include_proposed=True)] == [60, 90, 60]
    assert versions(g)[-1].version == POLICY_VERSION


def test_policy_for_dates_and_transition(g):
    d = date.fromisoformat
    assert policy_for(g, d("2026-11-28"), d("2026-11-30")).overdue_limit == 60
    assert policy_for(g, d("2026-11-30"), d("2026-12-01")).overdue_limit == 90       # 판정일 기준
    # PROPOSED는 포함을 요청할 때만 쓴다
    assert policy_for(g, d("2027-03-02"), d("2027-03-02")).overdue_limit == 90
    assert policy_for(g, d("2027-03-02"), d("2027-03-02"), include_proposed=True).overdue_limit == 60
    # 경과조치: 시행 전 접수 주문은 종전 규정
    assert policy_for(g, d("2027-02-26"), d("2027-03-02"), include_proposed=True).overdue_limit == 90


def test_decide_default_unchanged(base):
    assert decide(base).verdict is Verdict.HOLD
    assert decide(base).policy_version == POLICY_VERSION
    d = decide(base.with_changes(overdue_days=70), limit=60, version="v-test")
    assert d.policy_version == "v-test" and "70일 ≥ 60일" in d.findings[1].reason


def test_history_is_deterministic(records):
    assert len(records) == 60
    assert records == history()
    assert Counter(r.version for r in records) == {"shipment-policy/2025-06-01": 56, "shipment-policy/2026-12-01": 4}


def test_replay_modes(g, records):
    def bad(mode):
        return [r for r, v, _ in replay(records, g, mode) if v is not r.verdict]
    assert bad("recorded") == []
    lag = bad("by_date")
    assert len(lag) == 5 and {r.decided for r in lag} <= {date(2026, 12, 2), date(2026, 12, 3)}
    assert len(bad("current_policy")) == 11
    assert len(bad("current_facts")) == 11


def test_impact(g, records):
    old = versions(g)[-1]
    ch = impact([r.facts for r in records], old, NEW)
    assert len(ch) == 11
    assert all(60 <= f.overdue_days < 90 for f, _, _ in ch)
    assert Counter((a.verdict.value, b.verdict.value) for _, a, b in ch) == {
        ("ALLOW", "REJECT"): 5, ("ALLOW", "HOLD"): 4, ("HOLD", "REJECT"): 2}


def test_regression_declared_only(g, records, base):
    old = versions(g)[-1]
    assert unexpected_changes([r.facts for r in records], old, NEW) == []
    rows = table_rows(base, old)
    assert unexpected_changes([r.facts for r in rows], old, NEW) == []


def test_undeclared_change_is_caught(base):
    old = PolicyVersion("a", date(2026, 1, 1), 90, "", "ACTIVE", "DECISION_DATE")
    new = PolicyVersion("b", date(2027, 1, 1), 60, "", "ACTIVE", "DECISION_DATE")
    f = base.with_changes(overdue_days=120)      # 범위 밖: 판정이 같아야 한다
    assert decide_with(f, old).verdict is decide_with(f, new).verdict
    assert unexpected_changes([f], old, new) == []


def test_stale_invariant_vs_parametric(g, base):
    old = versions(g)[-1]
    ro, rn = table_rows(base, old), table_rows(base, NEW)
    assert check(ro) == {}
    stale = check(rn)
    assert list(stale) == ["I8 연체 90일 미만인데 등급만으로 판정이 달라짐"] and len(stale[list(stale)[0]]) == 16
    assert pair_violations_param(ro, 90) == [] and pair_violations_param(rn, 60) == []

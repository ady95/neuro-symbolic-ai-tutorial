"""40장: 문제 적합성, 반례의 경계 도달률, 포트폴리오 집계."""
import pytest

from nsai.decision_table import expand
from nsai.expertise import BOUNDARIES, PROBLEMS, apply_case, coverage, ontology_stats, recommend, count_tests
from nsai.facts import ApprovalState, connect, load_order_facts


@pytest.fixture(scope="module")
def base():
    con = connect()
    yield load_order_facts(con, "O-17")
    con.close()


def test_recommend_tiers():
    tiers = {p.name: recommend(p)[0] for p in PROBLEMS}
    assert tiers["손글씨 숫자 합"] == 0 and tiers["출고 판정 O-17"] == 5
    assert recommend(PROBLEMS[3])[1].startswith("경량 구조")


def test_base_hits_no_extreme_boundary(base):
    # O-17 자체: 가용 900 < 1000, 120일, 승인 없음 → 닿는 경계는 없다 (B05는 901일 때)
    assert coverage([base]) == set()


def test_boundaries_exact(base):
    assert coverage([base.with_changes(overdue_days=90)]) == {"B02"}
    assert coverage([base.with_changes(overdue_days=89)]) == {"B01"}
    assert coverage([base.with_changes(quantity=901)]) == {"B05"}
    assert "B04" in coverage([base.with_changes(quantity=900)])
    assert coverage([base.with_changes(approval=ApprovalState.CONFLICT)]) == {"B10"}


def test_decision_table_blind_spots(base):
    cov = coverage([r.facts for r in expand(base)])
    assert len(BOUNDARIES) == 13
    assert {b for b, _, _ in BOUNDARIES} - cov == {"B02", "B03", "B05"}


def test_apply_case_validation(base):
    assert apply_case(base, {"overdue_days": None}).overdue_days is None
    assert apply_case(base, {"approval": "APPROVED"}).approval is ApprovalState.APPROVED
    assert apply_case(base, {"color": "red"}) is None
    assert apply_case(base, {"approval": "MAYBE"}) is None
    assert apply_case(base, {"quantity": -1}) is None
    assert apply_case(base, {"quantity": True}) is None


def test_portfolio_counts():
    names = {n for n, c, p in ontology_stats()}
    assert {"amc.ttl", "policy.ttl"} <= names
    assert sum(count_tests().values()) > 200

"""36장: 용어 충돌·데이터 불일치·책임과 갱신 진단."""
from datetime import date

import pytest

from nsai.facts import connect, load_order_facts
from nsai.governance import TACIT_EFFECT, audit_items, changed_rules, glossary, mismatches, rule_verdicts


@pytest.fixture(scope="module")
def f():
    con = connect()
    yield load_order_facts(con, "O-17")
    con.close()


def test_base_rule_verdicts(f):
    assert rule_verdicts(f) == {"R1-재고": "HOLD", "R2-연체": "HOLD", "R3-품질": "ALLOW", "전체": "HOLD"}


def test_glossary_conflicts(f):
    g = glossary(f)
    stock = g["가용 재고"]
    assert [d.value for d in stock] == [1200, 900]
    assert changed_rules(stock[0].facts, stock[1].facts) == ["R1-재고 ALLOW→HOLD"]
    vip = g["VIP"]
    assert "전체 HOLD→REJECT" in changed_rules(vip[0].facts, vip[1].facts)
    days = g["연체일"]
    assert changed_rules(days[0].facts, days[1].facts) == []         # 차이는 있지만 판정 영향 없음


def test_mismatch_impacts(f):
    m = {x.field: x for x in mismatches(f)}
    assert m["on_hand"].impact == "수량만 바뀜" and list(m["on_hand"].shortages.values()) == [100, 130]
    assert m["overdue_days"].impact == "판정이 바뀜" and m["overdue_days"].changes == ["R2-연체 HOLD→ALLOW"]
    assert m["stock_quality"].impact == "일치"


def test_audit_items():
    issues = {it.key: iss for it, iss in audit_items(date(2026, 12, 20))}
    assert issues["R1-재고 (가용 재고 계산)"] == []
    assert "책임자 없음" in issues["R3-품질 (출고 전 합격)"]
    assert any("조직도 변경" in x for x in issues["예외 승인권자 = 영업본부장"])
    assert any("검토 기한 경과" in x for x in issues["R2-연체 (90일 기준)"])


def test_tacit_practice_would_ship(f):
    how, fn = TACIT_EFFECT[3]
    assert changed_rules(f, fn(f)) == ["R1-재고 HOLD→ALLOW"]

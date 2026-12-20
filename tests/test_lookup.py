"""27장: 온톨로지 기반 도구 선택과 조회 결과 네 가지 구분."""
import shutil

import pytest

from nsai.facts import DEFAULT_DB, connect
from nsai.lookup import (Found, call, facts_from, load_graph, lookup, naive_facts, needs,
                         select_tools, targets, tools)
from nsai.policy import Verdict, decide

ARGS = ("O-17", "VIP", "A기업", "C-001", "P-01")


@pytest.fixture
def con(tmp_path):
    db = tmp_path / "work.db"
    shutil.copy(DEFAULT_DB, db)
    c = connect(db)
    yield c
    c.close()


@pytest.fixture
def g(con):
    return load_graph(con)


def test_registry_loaded(g):
    assert len(tools(g)) == 6 and len(needs(g)) == 5


@pytest.mark.parametrize("need,expected", [
    ("need_ship", ["tool_approval", "tool_credit", "tool_order", "tool_stock"]),
    ("need_production", ["tool_equipment", "tool_order", "tool_stock"]),
    ("need_split", ["tool_contract", "tool_order"]),
    ("need_overdue", ["tool_approval", "tool_credit"]),
    ("need_site", ["tool_order"]),
])
def test_select_tools(g, need, expected):
    chosen, cover = select_tools(g, [need])
    assert chosen == expected and all(cover.values())


def test_targets_follow_relations(g):
    got = {t: targets(g, "O-17", t) for t in tools(g)}
    assert got == {"tool_approval": ["O-17"], "tool_contract": ["CT-2026-A"], "tool_credit": ["C-001"],
                   "tool_equipment": ["EQ-01"], "tool_order": ["O-17"], "tool_stock": ["P-01"]}


def test_denied_names_who_can_view(con, g):
    r = call(con, g, "U-LEE", "O-17", "tool_credit")
    assert r.status is Found.DENIED and r.data == {} and r.targets == []
    assert "김영업·박본부장" in r.reason


def test_denied_does_not_reveal_existence(con, g):
    before = call(con, g, "U-LEE", "O-17", "tool_credit")
    con.execute("DELETE FROM receivable WHERE customer_id = 'C-001'")
    after = call(con, g, "U-LEE", "O-17", "tool_credit")
    assert (before.status, before.reason) == (after.status, after.reason)


def test_not_found_vs_found(con, g):
    assert call(con, g, "U-KIM", "O-17", "tool_credit").data == {"overdue_days": 120}
    con.execute("DELETE FROM receivable WHERE customer_id = 'C-001'")
    assert call(con, g, "U-KIM", "O-17", "tool_credit").status is Found.NOT_FOUND


def test_contract_outside_validity_is_not_found(con):
    con.execute("UPDATE sales_order SET due_date = '2027-01-05' WHERE order_id = 'O-17'")
    r = call(con, load_graph(con), "U-KIM", "O-17", "tool_contract")
    assert r.status is Found.NOT_FOUND and "2027-01-05" in r.reason


def test_no_related_object_is_not_found(con):
    con.execute("DELETE FROM equipment")
    r = call(con, load_graph(con), "U-KIM", "O-17", "tool_equipment")
    assert r.status is Found.NOT_FOUND and r.targets == []


def test_lookup_error_is_error(con, g):
    con.execute("ALTER TABLE approval DROP COLUMN kind")
    assert call(con, g, "U-KIM", "O-17", "tool_approval").status is Found.ERROR


def test_collapse_turns_overdue_customer_into_allow(con):
    con.execute("UPDATE allocation SET quantity = 200 WHERE order_id = 'O-12'")   # 가용 1,000
    res = lookup(con, "U-LEE", "O-17", ["need_ship"])
    assert decide(naive_facts(res, *ARGS)).verdict is Verdict.ALLOW       # 120일 연체인데 허용
    kept = facts_from(res, *ARGS)
    assert kept.overdue_days is None and decide(kept).verdict is Verdict.HOLD


def test_found_path_matches_reference_case(con):
    res = lookup(con, "U-KIM", "O-17", ["need_ship"])
    d = decide(facts_from(res, *ARGS))
    assert d.verdict is Verdict.HOLD
    assert [f.verdict for f in d.findings] == [Verdict.HOLD, Verdict.HOLD, Verdict.ALLOW]

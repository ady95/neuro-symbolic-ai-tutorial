"""21~23장: 세 가지 활용 방식, Ontology-aware RAG, 지칭 표현 연결 (LLM 없이 검사할 수 있는 부분)."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for ch in ("ch21", "ch22", "ch23"):
    sys.path.insert(0, str(ROOT / ch))

import contract_rag as cr  # noqa: E402
import linking as lk  # noqa: E402
import three_ways as tw  # noqa: E402
from nsai.facts import connect  # noqa: E402
from nsai.kg import build_graph  # noqa: E402


def test_glossary_and_schema_come_from_ontology(con):
    g = build_graph(con)
    assert "VIP 고객: 연체 예외 승인을 요청할 수 있는 고객 등급." in tw.glossary(g)
    assert "amc:shipsTo 배송처 (amc:Order → amc:Site)" in tw.schema_text(g)


def test_three_level_grade():
    q1, q2 = tw.QUESTIONS[0], tw.QUESTIONS[1]
    assert tw.grade(q1, {"answer": "가용 900개, 100개 부족"}) == "OK"
    assert tw.grade(q1, {"answer": "1,200개로 충분", "conclusion": "해당없음"}) == "틀림"
    assert tw.grade(q2, {"conclusion": "모름"}) == "모름"


def test_contract_filter_keeps_only_current_contract_of_buyer():
    con = connect(cr.db_with_contracts())
    keep, log = cr.contract_filter(build_graph(con), con, "O-17")
    assert keep == {"CT-2026-A"}
    assert any("CT-2026-B 제외: 계약 상대" in x for x in log)


def test_contract_filter_empty_when_due_outside_validity():
    con = connect(cr.db_with_contracts("2027-01-05"))
    assert cr.contract_filter(build_graph(con), con, "O-17")[0] == set()


def test_plain_retrieval_misses_current_clause():
    """일반 검색은 Q1에서 A기업 현행 계약의 분할 납품 조항을 가져오지 못한다."""
    hits = cr.bm25(cr.QUESTIONS[0]["text"], cr.chunks())
    assert "CT-2026-A" not in {c.contract_id for _, c in hits}


def test_last_shipped_product_and_related_orders():
    con = connect(lk.history_db())
    g = lk.graph_with_dates(con)
    c = lk.iri("customer", "C-001")
    assert lk.last_shipped(g, c).target == ["P-02"]
    assert lk.related_open_orders(g, c).target == ["O-17", "O-18", "O-19"]


def test_same_day_history_needs_question():
    g = lk.graph_with_dates(connect(lk.history_db(same_day=True)))
    link = lk.last_shipped(g, lk.iri("customer", "C-001"))
    assert link.target == ["P-01", "P-02"]
    assert lk.question(g, "product", link.target).startswith("어느 제품")


def test_injected_links_all_caught():
    con = connect(lk.history_db())
    g = lk.graph_with_dates(con)
    onto = {"T1": {"product": lk.last_shipped(g, lk.iri("customer", "C-001"))},
            "T2": {"orders": lk.related_open_orders(g, lk.iri("customer", "C-001")), "question": "?"}}
    for rid, _, ans in lk.INJECTED:
        assert lk.validate(g, ans, onto[rid]), (rid, ans)

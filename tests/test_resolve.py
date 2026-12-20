from nsai.kg import build_graph
from nsai.resolve import clarifying_question, resolve


def test_ship_to_alias_resolves(con):
    g = build_graph(con)
    r = resolve(g, {"ship_to": "평택공장", "product": "P-01", "quantity": 1000})
    assert r.order_id == "O-17"
    assert any("배송처" in e and "skos:altLabel" in e for e in r.candidates[0].evidence)


def test_customer_and_product_alias_resolve(con):
    g = build_graph(con)
    r = resolve(g, {"customer": "주식회사 에이", "product": "제어 모듈", "quantity": 1000})
    assert r.order_id == "O-17"


def test_unknown_name_is_not_guessed(con):
    g = build_graph(con)
    r = resolve(g, {"customer": "에이치기업", "product": "제어 모듈", "quantity": 1000})
    assert r.order_id is None and r.candidates == []
    assert r.unmatched == ["에이치기업"]


def test_customer_name_does_not_match_site(con):
    """'평택공장'을 주문자 자리에 넣으면 연결하지 않는다 — 역할이 다르다."""
    g = build_graph(con)
    r = resolve(g, {"customer": "평택공장", "product": "P-01"})
    assert r.candidates == []
    assert "주문자가 아니라 배송처 site_S-01" in r.role_conflicts[0]


def test_customer_alias_in_ship_to_slot_is_conflict(con):
    g = build_graph(con)
    r = resolve(g, {"ship_to": "주식회사 에이", "product": "제어 모듈", "quantity": 1000})
    assert r.order_id is None
    assert "배송처가 아니라" in r.role_conflicts[0] and "customer_C-001" in r.role_conflicts[0]


def test_product_and_quantity_alone_do_not_identify(con):
    """LLM이 고객 표현을 빠뜨려도 제품·수량만으로 주문을 고르지 않는다."""
    g = build_graph(con)
    r = resolve(g, {"product": "제어 모듈", "quantity": 1000})
    assert r.order_id is None and "주문자·배송처" in r.reason


def test_two_candidates_ask_question(con):
    con.execute("INSERT INTO sales_order VALUES "
                "('O-18','C-001','S-01','P-01',300,1,'2026-12-24','RECEIVED')")
    g = build_graph(con)
    r = resolve(g, {"customer": "A기업", "product": "제어 모듈", "quantity": None})
    assert [c.order_id for c in r.candidates] == ["O-17", "O-18"]
    q = clarifying_question(g, r)
    assert "O-17" in q and "O-18" in q and "1000개" in q and "300개" in q


def test_ground_fixes_llm_role_and_drop(con):
    from nsai.resolve import ground

    g = build_graph(con)
    text = "주식회사 에이 쪽 제어 모듈 천 개 내일 가능할까요?"
    for llm_out in ({"customer": None, "ship_to": "주식회사 에이", "product": "제어 모듈", "quantity": 1000},
                    {"customer": None, "ship_to": None, "product": "제어 모듈", "quantity": 1000}):
        req, notes = ground(g, llm_out, text)
        assert req["customer"] == "주식회사 에이" and req["ship_to"] is None
        assert resolve(g, req).order_id == "O-17"


def test_ground_keeps_unknown_name_and_stops(con):
    from nsai.resolve import ground

    g = build_graph(con)
    text = "에이치기업 제어 모듈 천 개 내일 됩니까?"
    for llm_out in ({"ship_to": "에이치기업", "product": "제어 모듈", "quantity": 1000},
                    {"ship_to": None, "product": "제어 모듈", "quantity": 1000}):
        req, _ = ground(g, llm_out, text)
        assert resolve(g, req).order_id is None

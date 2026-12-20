from rdflib import RDF

from nsai.kg import AMC, build_graph, iri, order_context


def test_sql_and_sparql_agree(con, o17):
    """10장: SQL과 그래프 질의로 같은 주문을 조회해 수량을 대조한다."""
    ctx = order_context(build_graph(con), "O-17")
    assert ctx == {
        "customer_name": o17.customer_name,
        "quantity": o17.quantity,
        "on_hand": o17.on_hand,
        "safety_stock": o17.safety_stock,
        "overdue_days": o17.overdue_days,
        "allocated_to_others": o17.allocated_to_others,
    }


def test_orderer_and_ship_to_are_different(con):
    g = build_graph(con)
    o = iri("order", "O-17")
    assert g.value(o, AMC.orderedBy) == iri("customer", "C-001")
    assert g.value(o, AMC.shipsTo) != g.value(o, AMC.orderedBy)


def test_vip_is_not_asserted_customer(con):
    """A-Box에는 VIPCustomer만 적었다 — Customer 분류는 추론해야 얻는다(12장)."""
    g = build_graph(con)
    a = iri("customer", "C-001")
    assert (a, RDF.type, AMC.VIPCustomer) in g
    assert (a, RDF.type, AMC.Customer) not in g

"""SQLite 원천 데이터 → RDF 지식그래프(A-Box) 매핑과 SPARQL 조회.

T-Box(ontology/amc.ttl)와 A-Box(DB에서 만든 인스턴스)를 한 그래프에 담는다.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from rdflib import RDF, RDFS, Graph, Literal, Namespace, URIRef
from rdflib.namespace import XSD

AMC = Namespace("https://example.org/amc#")
ONTOLOGY = Path(__file__).resolve().parent.parent / "ontology" / "amc.ttl"


def iri(kind: str, key: str) -> URIRef:
    """식별자 규칙: amc:{종류}_{원천 키}. 하이픈은 그대로 둔다."""
    return AMC[f"{kind}_{key}"]


def build_graph(con: sqlite3.Connection, tbox: Path = ONTOLOGY) -> Graph:
    g = Graph()
    g.bind("amc", AMC)
    g.parse(tbox, format="turtle")

    for r in con.execute("SELECT customer_id, name, grade FROM customer"):
        c = iri("customer", r[0])
        g.add((c, RDF.type, AMC.VIPCustomer if r[2] == "VIP" else AMC.Customer))
        g.add((c, RDFS.label, Literal(r[1], lang="ko")))

    for r in con.execute("SELECT customer_id, overdue_days FROM receivable"):
        g.add((iri("customer", r[0]), AMC.overdueDays, Literal(r[1], datatype=XSD.integer)))

    for r in con.execute("SELECT product_id, name, safety_stock FROM product"):
        p = iri("product", r[0])
        g.add((p, RDF.type, AMC.Product))
        g.add((p, RDFS.label, Literal(r[1], lang="ko")))
        g.add((p, AMC.safetyStock, Literal(r[2], datatype=XSD.integer)))

    for r in con.execute("SELECT product_id, on_hand, quality FROM inventory"):
        inv = iri("inventory", r[0])
        g.add((inv, RDF.type, AMC.Inventory))
        g.add((inv, AMC.forProduct, iri("product", r[0])))
        g.add((inv, AMC.onHand, Literal(r[1], datatype=XSD.integer)))
        g.add((inv, AMC.qualityStatus, Literal(r[2])))

    for r in con.execute(
        "SELECT order_id, customer_id, ship_to, product_id, quantity, split_allowed "
        "FROM sales_order"
    ):
        o = iri("order", r[0])
        site = iri("site", r[2].replace(" ", "_"))
        g.add((o, RDF.type, AMC.Order))
        g.add((o, AMC.orderedBy, iri("customer", r[1])))
        g.add((site, RDF.type, AMC.Site))
        g.add((site, RDFS.label, Literal(r[2], lang="ko")))
        g.add((o, AMC.shipsTo, site))
        g.add((o, AMC.forProduct, iri("product", r[3])))
        g.add((o, AMC.quantity, Literal(r[4], datatype=XSD.integer)))
        g.add((o, AMC.splitAllowed, Literal(bool(r[5]))))

    for i, r in enumerate(con.execute("SELECT order_id, product_id, quantity FROM allocation")):
        a = iri("allocation", f"{r[0]}_{i}")
        g.add((a, RDF.type, AMC.Allocation))
        g.add((a, AMC.allocatedTo, iri("order", r[0])))
        g.add((a, AMC.forProduct, iri("product", r[1])))
        g.add((a, AMC.quantity, Literal(r[2], datatype=XSD.integer)))

    for r in con.execute("SELECT approval_id, order_id, status FROM approval"):
        ap = iri("approval", r[0])
        g.add((ap, RDF.type, AMC.Approval))
        g.add((ap, AMC.approvalFor, iri("order", r[1])))
        g.add((ap, AMC.approvalStatus, Literal(r[2])))
    return g


ORDER_CONTEXT = """
PREFIX amc: <https://example.org/amc#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
SELECT ?customerName ?quantity ?onHand ?safety ?overdue
       (COALESCE(SUM(?allocQty), 0) AS ?allocatedToOthers)
WHERE {
  ?order amc:orderedBy ?customer ;
         amc:forProduct ?product ;
         amc:quantity ?quantity .
  ?customer rdfs:label ?customerName .
  OPTIONAL { ?customer amc:overdueDays ?overdue }
  ?product amc:safetyStock ?safety .
  ?inv a amc:Inventory ; amc:forProduct ?product ; amc:onHand ?onHand .
  OPTIONAL {
    ?alloc a amc:Allocation ; amc:forProduct ?product ;
           amc:allocatedTo ?other ; amc:quantity ?allocQty .
    FILTER (?other != ?order)
  }
}
GROUP BY ?customerName ?quantity ?onHand ?safety ?overdue
"""


def order_context(g: Graph, order_id: str) -> dict:
    rows = list(g.query(ORDER_CONTEXT, initBindings={"order": iri("order", order_id)}))
    if not rows:
        raise KeyError(f"그래프에 주문이 없습니다: {order_id}")
    r = rows[0]
    return {
        "customer_name": str(r.customerName),
        "quantity": int(r.quantity),
        "on_hand": int(r.onHand),
        "safety_stock": int(r.safety),
        "overdue_days": int(r.overdue) if r.overdue is not None else None,
        "allocated_to_others": int(r.allocatedToOthers),
    }

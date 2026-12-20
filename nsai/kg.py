"""SQLite 원천 데이터 → RDF 지식그래프(A-Box) 매핑과 SPARQL 조회.

매핑은 코드가 아니라 표(MAPPINGS)로 선언한다. 책의 'DB 매핑표'와 같은 내용이며,
컬럼 하나를 어떤 개념·관계로 옮기는지 한눈에 검토할 수 있다.
T-Box(ontology/amc.ttl)와 A-Box(DB에서 만든 인스턴스)를 한 그래프에 담는다.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from rdflib import RDF, RDFS, Graph, Literal, Namespace, URIRef
from rdflib.namespace import SKOS, XSD

AMC = Namespace("https://example.org/amc#")
ONTOLOGY = Path(__file__).resolve().parent.parent / "ontology" / "amc.ttl"


def iri(kind: str, key: str) -> URIRef:
    """식별자 규칙: amc:{종류}_{원천 키}."""
    return AMC[f"{kind}_{key}"]


@dataclass
class TableMapping:
    table: str                 # 원천 테이블
    kind: str                  # IRI 접두어 (customer → amc:customer_C-001)
    key: str                   # 기본키 컬럼
    cls: URIRef | None         # rdf:type (None이면 class_of로 결정)
    literals: dict = field(default_factory=dict)  # 컬럼 → (속성, 데이터타입)
    links: dict = field(default_factory=dict)     # 컬럼 → (속성, 대상 kind)
    class_of: object = None    # 행 → 클래스 (등급에 따라 VIP 등)


MAPPINGS = [
    TableMapping("customer", "customer", "customer_id", None,
                 literals={"name": (RDFS.label, "ko")},
                 class_of=lambda r: AMC.VIPCustomer if r["grade"] == "VIP" else AMC.Customer),
    TableMapping("site", "site", "site_id", AMC.Site,
                 literals={"name": (RDFS.label, "ko")},
                 links={"customer_id": (AMC.siteOf, "customer")}),
    TableMapping("product", "product", "product_id", AMC.Product,
                 literals={"name": (RDFS.label, "ko"),
                           "safety_stock": (AMC.safetyStock, XSD.integer)}),
    TableMapping("inventory", "inventory", "product_id", AMC.Inventory,
                 literals={"on_hand": (AMC.onHand, XSD.integer),
                           "quality": (AMC.qualityStatus, None)},
                 links={"product_id": (AMC.forProduct, "product")}),
    TableMapping("sales_order", "order", "order_id", AMC.Order,
                 literals={"quantity": (AMC.quantity, XSD.integer),
                           "split_allowed": (AMC.splitAllowed, XSD.boolean),
                           "status": (AMC.orderStatus, None)},
                 links={"customer_id": (AMC.orderedBy, "customer"),
                        "ship_to": (AMC.shipsTo, "site"),
                        "product_id": (AMC.forProduct, "product")}),
    TableMapping("contract", "contract", "contract_id", AMC.Contract,
                 literals={"valid_from": (AMC.validFrom, XSD.date),
                           "valid_to": (AMC.validTo, XSD.date)},
                 links={"customer_id": (AMC.contractWith, "customer"),
                        "product_id": (AMC.forProduct, "product")}),
    TableMapping("equipment", "equipment", "equipment_id", AMC.Equipment,
                 literals={"name": (RDFS.label, "ko"),
                           "units_per_hour": (AMC.unitsPerHour, XSD.integer),
                           "status": (AMC.equipmentStatus, None),
                           "available_from": (AMC.availableFrom, XSD.dateTime)},
                 links={"product_id": (AMC.canProduce, "product")}),
    TableMapping("approval", "approval", "approval_id", AMC.Approval,
                 literals={"status": (AMC.approvalStatus, None)},
                 links={"order_id": (AMC.approvalFor, "order")}),
]


def _literal(value, dtype):
    if dtype == "ko":
        return Literal(value, lang="ko")
    if dtype is XSD.boolean:
        return Literal(bool(value))
    if dtype is None:
        return Literal(value)
    return Literal(value, datatype=dtype)


def build_graph(con: sqlite3.Connection, tbox: Path = ONTOLOGY) -> Graph:
    g = Graph()
    g.bind("amc", AMC)
    g.bind("skos", SKOS)
    g.parse(tbox, format="turtle")
    con.row_factory = sqlite3.Row

    for m in MAPPINGS:
        for r in con.execute(f"SELECT * FROM {m.table}"):
            s = iri(m.kind, r[m.key])
            g.add((s, RDF.type, m.class_of(r) if m.class_of else m.cls))
            g.add((s, AMC.sourceId, Literal(r[m.key])))
            for col, (prop, dtype) in m.literals.items():
                g.add((s, prop, _literal(r[col], dtype)))
            for col, (prop, kind) in m.links.items():
                g.add((s, prop, iri(kind, r[col])))

    # 키가 없는 테이블은 행마다 따로 옮긴다
    for i, r in enumerate(con.execute("SELECT * FROM allocation")):
        a = iri("allocation", f"{r['order_id']}_{i}")
        g.add((a, RDF.type, AMC.Allocation))
        g.add((a, AMC.allocatedTo, iri("order", r["order_id"])))
        g.add((a, AMC.forProduct, iri("product", r["product_id"])))
        g.add((a, AMC.quantity, Literal(r["quantity"], datatype=XSD.integer)))
    for r in con.execute("SELECT * FROM receivable"):
        g.add((iri("customer", r["customer_id"]), AMC.overdueDays,
               Literal(r["overdue_days"], datatype=XSD.integer)))
    for r in con.execute("SELECT * FROM alias"):
        g.add((iri(r["entity_type"], r["entity_id"]), SKOS.altLabel, Literal(r["alias"], lang="ko")))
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

"""7장 실습: 주문자·계약자·배송처가 서로 다른 주문을 표와 그래프로 표현해 비교한다.

    python ch07/roles.py

기준 사례(O-17)는 세 역할이 모두 A기업 쪽이다. 이 장에서는 역할이 갈라지는
가상의 주문 O-21을 따로 만든다 (합성 DB에는 넣지 않는다).
"""
import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from rdflib import Graph  # noqa: E402

# 1. 고객 칸이 하나뿐인 주문표 ───────────────────────────────
FLAT_ORDERS = [
    {"order_id": "O-17", "customer": "A기업", "qty": 1000},
    {"order_id": "O-21", "customer": "B상사", "qty": 200},
]
FLAT_OVERDUE = {"A기업": 120, "B상사": 0, "B홀딩스": 100}


def flat_overdue_check(order_id: str) -> str:
    o = next(x for x in FLAT_ORDERS if x["order_id"] == order_id)
    days = FLAT_OVERDUE[o["customer"]]
    return f"{o['customer']} 연체 {days}일 → {'승인 필요' if days >= 90 else '통과'}"


# 2. 역할을 관계로 나눈 그래프 ───────────────────────────────
TTL = """
@prefix amc:  <https://example.org/amc#> .
@prefix owl:  <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .

# --- 온톨로지(개념 정의) ---
amc:Customer a owl:Class ; rdfs:label "고객"@ko .
amc:Site     a owl:Class ; rdfs:label "배송처"@ko .
amc:Order    a owl:Class ; rdfs:label "주문"@ko .
amc:Contract a owl:Class ; rdfs:label "계약"@ko .

amc:orderedBy a owl:ObjectProperty ; rdfs:label "주문자"@ko ;
    rdfs:domain amc:Order ; rdfs:range amc:Customer ;
    rdfs:comment "주문서를 보낸 법인. 대금 지급 책임과는 별개."@ko .
amc:underContract a owl:ObjectProperty ; rdfs:label "근거 계약"@ko ;
    rdfs:domain amc:Order ; rdfs:range amc:Contract .
amc:contractWith a owl:ObjectProperty ; rdfs:label "계약 당사자"@ko ;
    rdfs:domain amc:Contract ; rdfs:range amc:Customer ;
    rdfs:comment "대금 지급 책임을 지는 법인. 여신(연체) 판단의 기준."@ko .
amc:shipsTo a owl:ObjectProperty ; rdfs:label "배송처"@ko ;
    rdfs:domain amc:Order ; rdfs:range amc:Site .
amc:siteOf a owl:ObjectProperty ; rdfs:label "배송처 소유자"@ko ;
    rdfs:domain amc:Site ; rdfs:range amc:Customer .
amc:overdueDays a owl:DatatypeProperty ; rdfs:label "연체일"@ko ; rdfs:domain amc:Customer .

# --- 지식 그래프(실제 개체와 관계) ---
amc:customer_C-001 a amc:Customer ; rdfs:label "A기업" ; amc:overdueDays 120 .
amc:customer_C-002 a amc:Customer ; rdfs:label "B상사" ; amc:overdueDays 0 .
amc:customer_C-003 a amc:Customer ; rdfs:label "B홀딩스" ; amc:overdueDays 100 .
amc:customer_C-004 a amc:Customer ; rdfs:label "C물류" ; amc:overdueDays 0 .

amc:site_S-01 a amc:Site ; rdfs:label "A기업 평택공장" ; amc:siteOf amc:customer_C-001 .
amc:site_S-03 a amc:Site ; rdfs:label "C물류 이천센터" ; amc:siteOf amc:customer_C-004 .

amc:contract_CT-2026-A a amc:Contract ; amc:contractWith amc:customer_C-001 .
amc:contract_CT-2026-B a amc:Contract ; amc:contractWith amc:customer_C-003 .

amc:order_O-17 a amc:Order ; amc:orderedBy amc:customer_C-001 ;
    amc:underContract amc:contract_CT-2026-A ; amc:shipsTo amc:site_S-01 .
amc:order_O-21 a amc:Order ; amc:orderedBy amc:customer_C-002 ;
    amc:underContract amc:contract_CT-2026-B ; amc:shipsTo amc:site_S-03 .
"""

PREFIX = """PREFIX amc: <https://example.org/amc#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX owl: <http://www.w3.org/2002/07/owl#>
"""

# 개념 정의를 묻는 질의: '주문'은 어떤 관계를 가질 수 있는가? (T-Box)
SCHEMA_Q = PREFIX + """
SELECT ?label ?range ?comment WHERE {
  ?p rdfs:domain amc:Order ; rdfs:label ?label ; rdfs:range ?r .
  ?r rdfs:label ?range .
  OPTIONAL { ?p rdfs:comment ?comment }
} ORDER BY ?label"""

# 실제 관계를 묻는 질의: O-21은 누구와 어떻게 연결되는가? (A-Box)
ROLES_Q = PREFIX + """
SELECT ?orderer ?payer ?site ?siteOwner WHERE {
  ?o amc:orderedBy/rdfs:label ?orderer ;
     amc:underContract/amc:contractWith/rdfs:label ?payer ;
     amc:shipsTo ?s .
  ?s rdfs:label ?site ; amc:siteOf/rdfs:label ?siteOwner .
}"""

# 업무 질문: 연체 판단은 대금 지급 책임자(계약 당사자) 기준
OVERDUE_Q = PREFIX + """
SELECT ?payer ?days WHERE {
  ?o amc:underContract/amc:contractWith ?c .
  ?c rdfs:label ?payer ; amc:overdueDays ?days .
}"""


def graph() -> Graph:
    return Graph().parse(data=TTL, format="turtle")


def graph_overdue_check(g: Graph, order_id: str) -> str:
    from rdflib import URIRef
    o = URIRef(f"https://example.org/amc#order_{order_id}")
    (r,) = list(g.query(OVERDUE_Q, initBindings={"o": o}))
    days = int(r.days)
    return f"{r.payer} 연체 {days}일 → {'승인 필요' if days >= 90 else '통과'}"


def main():
    print("=== 1. 고객 칸이 하나인 주문표로 연체 확인")
    for oid in ("O-17", "O-21"):
        print(f"  {oid}: {flat_overdue_check(oid)}")

    g = graph()
    print("\n=== 2. 개념 정의 조회: '주문'이 가질 수 있는 관계 (온톨로지)")
    for r in g.query(SCHEMA_Q):
        print(f"  {r.label} → {r.range}" + (f"  ({r.comment})" if r.comment else ""))

    print("\n=== 3. 실제 관계 조회: 주문별 역할 (지식 그래프)")
    from rdflib import URIRef
    for oid in ("O-17", "O-21"):
        o = URIRef(f"https://example.org/amc#order_{oid}")
        for r in g.query(ROLES_Q, initBindings={"o": o}):
            print(f"  {oid}: 주문자 {r.orderer} / 대금 지급 {r.payer} / 배송처 {r.site}({r.siteOwner})")

    print("\n=== 4. 같은 연체 확인을 계약 당사자 기준으로")
    for oid in ("O-17", "O-21"):
        print(f"  {oid}: {graph_overdue_check(g, oid)}")


if __name__ == "__main__":
    main()

"""8장 실습: T-Box(개념)와 A-Box(사실)를 나눠 적고, SPARQL로 기준 사례를 조회한다.

    python ch08/tbox_abox.py
"""
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from rdflib import OWL, RDF, RDFS, Graph, Namespace  # noqa: E402

AMC = Namespace("https://example.org/amc#")
TBOX = HERE / "tbox_v01.ttl"
ABOX = HERE / "abox_o17.ttl"

PREFIX = """PREFIX amc: <https://example.org/amc#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
"""

O17 = PREFIX + """
SELECT ?customer ?grade ?qty ?onHand ?safety ?allocated
       (?onHand - ?allocated - ?safety AS ?available)
       (?qty - (?onHand - ?allocated - ?safety) AS ?shortage)
WHERE {
  amc:order_O-17 amc:orderedBy ?c ; amc:forProduct ?p ; amc:quantity ?qty .
  ?c rdfs:label ?customer ; a ?gradeClass .
  ?gradeClass rdfs:label ?grade .
  ?inv a amc:Inventory ; amc:forProduct ?p ; amc:onHand ?onHand .
  ?p amc:safetyStock ?safety .
  { SELECT (SUM(?q) AS ?allocated) WHERE {
      ?a a amc:Allocation ; amc:forProduct amc:product_P-01 ;
         amc:quantity ?q ; amc:allocatedTo ?other .
      FILTER (?other != amc:order_O-17) } }
}
"""

CUSTOMERS_DIRECT = PREFIX + "SELECT ?name WHERE { ?c a amc:Customer ; rdfs:label ?name } ORDER BY ?name"
CUSTOMERS_PATH = PREFIX + """
SELECT ?name WHERE { ?c a/rdfs:subClassOf* amc:Customer ; rdfs:label ?name } ORDER BY ?name"""

APPROVAL = PREFIX + "SELECT ?a ?status WHERE { ?a amc:approvalFor amc:order_O-17 ; amc:approvalStatus ?status }"


def layer(p, o) -> str:
    """트리플이 어느 어휘 층을 쓰는가."""
    for ns, name in ((OWL, "OWL"), (RDFS, "RDFS")):
        if str(p).startswith(str(ns)) or str(o).startswith(str(ns)):
            return name
    if p == RDF.type:
        return "RDF"
    return "도메인"


def load(*paths: Path) -> Graph:
    g = Graph()
    for p in paths:
        g.parse(p, format="turtle")
    return g


def main():
    tbox, abox = load(TBOX), load(ABOX)
    g = load(TBOX, ABOX)

    print("=== 1. T-Box와 A-Box")
    print(f"  T-Box {len(tbox)}트리플 / A-Box {len(abox)}트리플 / 합계 {len(g)}트리플")
    print("  T-Box 클래스:", sorted(str(tbox.value(c, RDFS.label)) for c in tbox.subjects(RDF.type, OWL.Class)))
    print("  T-Box 어휘 층:", dict(Counter(layer(p, o) for _, p, o in tbox)))
    print("  A-Box 어휘 층:", dict(Counter(layer(p, o) for _, p, o in abox)))

    print("\n=== 2. SPARQL: O-17의 판단 재료")
    for r in g.query(O17):
        print(f"  주문자 {r.customer} ({r.grade}) / 주문 {r.qty} / 물리 재고 {r.onHand}"
              f" / 다른 주문 할당 {r.allocated} / 안전 재고 {r.safety}")
        print(f"  가용 {r.available} → 부족 {r.shortage}")
    rows = list(g.query(APPROVAL))
    print("  O-17 승인 기록:", rows or "조회 결과 없음")

    print("\n=== 3. SPARQL: '고객' 목록")
    print("  a amc:Customer            :", [str(r.name) for r in g.query(CUSTOMERS_DIRECT)])
    print("  a/rdfs:subClassOf* Customer:", [str(r.name) for r in g.query(CUSTOMERS_PATH)])

    print("\n=== 4. 반례: A-Box 입력 실수 — 주문자 자리에 제품을 넣으면")
    bad = load(TBOX, ABOX)
    bad.remove((AMC["order_O-17"], AMC.orderedBy, None))
    bad.add((AMC["order_O-17"], AMC.orderedBy, AMC["product_P-01"]))
    print("  파싱·적재: 오류 없음, 트리플", len(bad))
    for r in bad.query(O17):
        print(f"  주문자 {r.customer} ({r.grade}) / 주문 {r.qty} / 가용 {r.available} → 부족 {r.shortage}")


if __name__ == "__main__":
    main()

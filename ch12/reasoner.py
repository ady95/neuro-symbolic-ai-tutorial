"""12장 실습: OWL 추론기로 분류하고, 모순과 누락을 구별한다.

    python ch12/reasoner.py      # Java 런타임 필요 (HermiT)
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from rdflib import OWL, RDF, RDFS, Graph, Literal  # noqa: E402

from nsai.facts import connect  # noqa: E402
from nsai.kg import AMC, build_graph, iri  # noqa: E402
from nsai.reasoning import materialize, reason  # noqa: E402

CUSTOMERS = """
PREFIX amc: <https://example.org/amc#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
SELECT ?name WHERE { ?c a amc:Customer ; rdfs:label ?name } ORDER BY ?name
"""


def names(g: Graph) -> list[str]:
    return [str(r.name) for r in g.query(CUSTOMERS)]


def short(node) -> str:
    return str(node).split("#")[-1]


def copy(g: Graph) -> Graph:
    out = Graph()
    for t in g:
        out.add(t)
    return out


def main():
    g = build_graph(connect())

    print("=== 1. '고객' 목록 조회 — 추론 전")
    print("amc:Customer 인스턴스:", names(g))

    print("\n=== 2. HermiT로 분류한 뒤")
    mg, res = materialize(g)
    print("일관성:", res.consistent, "/ 새로 추론된 rdf:type:")
    for s, _, o in sorted(res.inferred):
        print(f"  {short(s)} a {short(o)}")
    print("amc:Customer 인스턴스:", names(mg))

    print("\n=== 3. 관계의 범위(range)에서 따라 나오는 분류")
    g3 = copy(g)
    g3.add((iri("order", "O-77"), RDF.type, AMC.Order))
    g3.add((iri("order", "O-77"), AMC.orderedBy, iri("customer", "C-777")))   # C-777의 타입은 적지 않음
    r3 = reason(g3)
    print("C-777에 대해 추론된 분류:",
          sorted(short(o) for s, _, o in r3.inferred if s == iri("customer", "C-777")))

    print("\n=== 4. 함정: 정의역(domain)은 제약이 아니라 추론 규칙이다")
    g4 = copy(g)
    g4.add((AMC.forProduct, RDFS.domain, AMC.Order))      # '대상 제품은 주문에만 쓴다'는 의도
    r4 = reason(g4)
    print("일관성:", r4.consistent)
    for s, _, o in sorted(r4.inferred):
        if o == AMC.Order:
            print(f"  {short(s)} a Order   ← 주문이 아닌데 주문으로 분류됨")

    print("\n=== 5. 상호 배타 분류로 만든 논리적 모순")
    g5 = copy(g)
    g5.add((AMC.SuspendedCustomer, RDF.type, OWL.Class))
    g5.add((AMC.SuspendedCustomer, RDFS.subClassOf, AMC.Customer))
    g5.add((AMC.SuspendedCustomer, RDFS.label, Literal("거래 정지 고객", lang="ko")))
    g5.add((AMC.SuspendedCustomer, OWL.disjointWith, AMC.VIPCustomer))
    print("배타 공리만 추가:", reason(g5).consistent)
    g5.add((iri("customer", "C-001"), RDF.type, AMC.SuspendedCustomer))
    r5 = reason(g5)
    print("A기업을 거래 정지 고객으로도 등록:", r5.consistent, r5.message)

    print("\n=== 6. 단순 누락은 모순이 아니다")
    g6 = copy(g)
    g6.remove((iri("customer", "C-001"), AMC.overdueDays, None))
    r6 = reason(g6)
    print("A기업의 연체일 삭제:", "일관성 유지" if r6.consistent else "모순",
          "/ 연체일 값:", g6.value(iri("customer", "C-001"), AMC.overdueDays))


if __name__ == "__main__":
    main()

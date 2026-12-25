"""6-1장 실습: 주문 하나로 RDF, RDFS·OWL, SPARQL, 추론, SHACL을 차례로 써 본다.

    python ch06/terms.py
"""
import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

import owlrl  # noqa: E402  (pySHACL과 함께 설치된다)
from pyshacl import validate  # noqa: E402
from rdflib import RDF, SH, Graph, Namespace  # noqa: E402

AMC = Namespace("https://example.org/amc#")

PREFIXES = """
@prefix amc:  <https://example.org/amc#> .
@prefix owl:  <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix sh:   <http://www.w3.org/ns/shacl#> .
@prefix xsd:  <http://www.w3.org/2001/XMLSchema#> .
"""

# 사실: 누가 무엇을 주문했는가 (RDF)
FACTS = """
amc:customer_C-001 a amc:VIPCustomer ;
    rdfs:label "A기업"@ko .

amc:order_O-17 a amc:Order ;
    amc:orderedBy amc:customer_C-001 ;
    amc:quantity 1000 .
"""

# 비교용으로 더한 두 번째 주문
MORE_FACTS = """
amc:customer_C-002 a amc:Customer ;
    rdfs:label "B상사"@ko .

amc:order_O-12 a amc:Order ;
    amc:orderedBy amc:customer_C-002 ;
    amc:quantity 300 .
"""

# 뜻: 개념과 관계의 정의 (RDFS, OWL)
MEANING = """
amc:Customer    a owl:Class .
amc:VIPCustomer a owl:Class ; rdfs:subClassOf amc:Customer .
amc:Order       a owl:Class .

amc:orderedBy a owl:ObjectProperty ;
    rdfs:domain amc:Order ; rdfs:range amc:Customer .
amc:quantity  a owl:DatatypeProperty ;
    rdfs:domain amc:Order ; rdfs:range xsd:integer .
"""

# 검사: 주문이 갖춰야 할 모양 (SHACL)
SHAPE = """
amc:OrderShape a sh:NodeShape ;
    sh:targetClass amc:Order ;
    sh:property [
        sh:path amc:quantity ;
        sh:minCount 1 ;
        sh:message "주문에는 수량이 있어야 합니다" ;
    ] .
"""

# 질문: 500개 이상 주문한 고객은 누구인가 (SPARQL)
QUERY = """
PREFIX amc: <https://example.org/amc#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
SELECT ?name ?qty WHERE {
  ?order amc:orderedBy ?customer ;
         amc:quantity ?qty .
  ?customer rdfs:label ?name .
  FILTER (?qty >= 500)
}
"""


def load(*parts: str) -> Graph:
    return Graph().parse(data=PREFIXES + "".join(parts), format="turtle")


def infer(g: Graph) -> Graph:
    """RDFS 규칙으로 따라 나오는 사실을 채운 사본. 원본은 바꾸지 않는다."""
    out = Graph()
    for t in g:
        out.add(t)
    owlrl.DeductiveClosure(owlrl.RDFS_Semantics).expand(out)
    return out


def check(g: Graph) -> list[str]:
    """SHACL 검사. 어긋난 대상과 이유를 돌려준다."""
    _, report, _ = validate(g, shacl_graph=load(SHAPE))
    return [f"{short(report.value(r, SH.focusNode))}: {report.value(r, SH.resultMessage)}"
            for r in report.subjects(RDF.type, SH.ValidationResult)]


def short(term) -> str:
    """긴 주소를 접두사 표기로 줄인다."""
    return term.n3(load().namespace_manager)


def main():
    facts = load(FACTS)
    print("=== 1. RDF: 사실은 트리플의 모음이다")
    for s, p, o in sorted(facts):
        print(f"  {short(s)} | {short(p)} | {short(o)}")

    g = load(FACTS, MORE_FACTS, MEANING)
    print("\n=== 2. SPARQL: 500개 이상 주문한 고객은?")
    for r in g.query(QUERY):
        print(f"  {r.name} / {r.qty}개")

    fact = (AMC["customer_C-001"], RDF.type, AMC.Customer)
    print("\n=== 3. 추론: 'A기업은 고객이다'가 그래프에 있는가?")
    print("  추론 전:", "있음" if fact in g else "없음")
    print("  추론 후:", "있음" if fact in infer(g) else "없음")

    print("\n=== 4. SHACL: 주문에 수량이 있는가?")
    print("  그대로 검사       :", check(g) or "이상 없음")
    g.remove((AMC["order_O-17"], AMC.quantity, None))
    print("  O-17 수량을 지우면:", check(g) or "이상 없음")


if __name__ == "__main__":
    main()

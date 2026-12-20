"""11장 실습: 같은 업무 문장을 명제 논리 → 술어 논리 → 기술 논리로 옮겨 본다.

    python ch11/logic.py
"""
import itertools
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from rdflib import RDF, RDFS, Graph, URIRef  # noqa: E402

from nsai.facts import connect  # noqa: E402
from nsai.kg import AMC, build_graph  # noqa: E402


def implies(p: bool, q: bool) -> bool:
    return (not p) or q


# 1. 명제 논리 ─────────────────────────────────────────────
def propositional():
    print("=== 1. 명제 논리: 'VIP이면 예외 승인을 요청할 수 있다' (V → E)")
    print("   V     E   | V→E  | E→V(역)")
    for v, e in itertools.product([True, False], repeat=2):
        print(f"  {v!s:5} {e!s:5} | {implies(v, e)!s:5}| {implies(e, v)!s:5}")
    rows = [(v, e) for v, e in itertools.product([True, False], repeat=2)
            if implies(v, e) and not implies(e, v)]
    print("  원래 문장은 참인데 역은 거짓인 경우:", rows)

    print("\n  출고 규칙의 뼈대: 재고충분 ∧ 연체해소 ∧ 품질합격 → 출고가능")
    print("  '승인 완료(연체해소=참)'만으로 출고가능을 끌어낼 수 있는가?")
    for stock in (True, False):
        allowed = stock and True and True
        print(f"    재고충분={stock!s:5} 연체해소=True 품질합격=True → 출고가능={allowed}")


# 2. 술어 논리 ─────────────────────────────────────────────
def instances(g: Graph, cls: URIRef) -> set[URIRef]:
    """cls와 그 하위 클래스의 인스턴스 (rdfs:subClassOf* 를 따라감)."""
    q = """SELECT ?x WHERE { ?x a/rdfs:subClassOf* ?c }"""
    return {r.x for r in g.query(q, initBindings={"c": cls})}


def label(g: Graph, x: URIRef) -> str:
    return str(g.value(x, RDFS.label) or x.split("#")[-1])


def check_forall(g: Graph, sub: URIRef, sup: URIRef):
    """∀x (sub(x) → sup(x))가 이 그래프(모델)에서 성립하는가? 반례 목록을 돌려준다."""
    return sorted(label(g, x) for x in instances(g, sub) - instances(g, sup))


def predicate(g: Graph):
    print("\n=== 2. 술어 논리: ∀x (VIP고객(x) → 고객(x))")
    print("  VIP고객:", sorted(label(g, x) for x in instances(g, AMC.VIPCustomer)))
    print("  고객   :", sorted(label(g, x) for x in instances(g, AMC.Customer)))
    print("  ∀x (VIP고객(x) → 고객(x)) 반례:", check_forall(g, AMC.VIPCustomer, AMC.Customer) or "없음 → 성립")
    print("  ∀x (고객(x) → VIP고객(x)) 반례:", check_forall(g, AMC.Customer, AMC.VIPCustomer))

    print("\n  관계가 들어간 문장: ∀o (주문(o) → ∃c (주문자(o, c) ∧ 고객(c)))")
    customers = instances(g, AMC.Customer)
    for o in sorted(g.subjects(RDF.type, AMC.Order)):
        cs = [c for c in g.objects(o, AMC.orderedBy) if c in customers]
        print(f"    {o.split('#')[-1]}: 주문자 {[label(g, c) for c in cs]} → {'성립' if cs else '반례'}")


# 3. 기술 논리 ─────────────────────────────────────────────
DL_TABLE = [
    ("VIPCustomer ⊑ Customer", "∀x (VIP(x) → Customer(x))", "amc:VIPCustomer rdfs:subClassOf amc:Customer"),
    ("Order ⊑ ∃orderedBy.Customer", "∀o (Order(o) → ∃c (orderedBy(o,c) ∧ Customer(c)))",
     "owl:Restriction + owl:someValuesFrom"),
    ("∃orderedBy.⊤ ⊑ Order", "∀o,c (orderedBy(o,c) → Order(o))", "amc:orderedBy rdfs:domain amc:Order"),
    ("⊤ ⊑ ∀orderedBy.Customer", "∀o,c (orderedBy(o,c) → Customer(c))", "amc:orderedBy rdfs:range amc:Customer"),
    ("Suspended ⊓ VIP ⊑ ⊥", "∀x ¬(Suspended(x) ∧ VIP(x))", "owl:disjointWith"),
]


def description_logic(g: Graph):
    print("\n=== 3. 기술 논리(DL): 같은 문장을 클래스 사이의 관계로")
    for dl, fol, ttl in DL_TABLE:
        print(f"  {dl:28} | {fol:46} | {ttl}")
    print("\n  amc.ttl에 실제로 있는 DL 공리 (subClassOf / domain / range):")
    for p, sym in ((RDFS.subClassOf, "⊑"), (RDFS.domain, "domain"), (RDFS.range, "range")):
        n = len(list(g.triples((None, p, None))))
        print(f"    {sym:7} {n}개")


def main():
    g = build_graph(connect())
    propositional()
    predicate(g)
    description_logic(g)


if __name__ == "__main__":
    main()

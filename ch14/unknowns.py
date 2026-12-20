"""14장 실습: 열린 세계와 닫힌 세계, 그리고 '모름'의 종류별 후속 조치.

    python ch14/unknowns.py      # 실습 1은 Java 런타임 필요 (HermiT)
"""
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "data"))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from rdflib import OWL, RDF, BNode, Graph, Literal, XSD  # noqa: E402
from rdflib.collection import Collection  # noqa: E402

from build_db import build  # noqa: E402
from nsai.facts import connect, load_order_facts  # noqa: E402
from nsai.kg import AMC, build_graph, iri  # noqa: E402
from nsai.policy import decide  # noqa: E402

ASK_APPROVED = """
PREFIX amc: <https://example.org/amc#>
ASK { ?a amc:approvalFor ?o ; amc:approvalStatus "APPROVED" }
"""


def _restriction(g, prop, **kw):
    r = BNode()
    g.add((r, RDF.type, OWL.Restriction))
    g.add((r, OWL.onProperty, prop))
    for k, v in kw.items():
        g.add((r, getattr(OWL, k), v))
    return r


def _inverse(g, prop):
    p = BNode()
    g.add((p, OWL.inverseOf, prop))
    return p


def _class(g, name, *, intersection):
    c = AMC[name]
    g.add((c, RDF.type, OWL.Class))
    expr = BNode()
    g.add((expr, RDF.type, OWL.Class))
    lst = BNode()
    Collection(g, lst, intersection)
    g.add((expr, OWL.intersectionOf, lst))
    g.add((c, OWL.equivalentClass, expr))
    return c


def add_approval_classes(g: Graph):
    """승인된 주문 / 승인되지 않은 주문을 OWL 정의로 추가한다."""
    status_ok = _restriction(g, AMC.approvalStatus, hasValue=Literal("APPROVED"))
    approved_ap = _class(g, "ApprovedApproval", intersection=[AMC.Approval, status_ok])
    has_ok = _restriction(g, _inverse(g, AMC.approvalFor), someValuesFrom=approved_ap)
    approved = _class(g, "ApprovedOrder", intersection=[AMC.Order, has_ok])
    not_approved = BNode()
    g.add((not_approved, RDF.type, OWL.Class))
    g.add((not_approved, OWL.complementOf, approved))
    _class(g, "UnapprovedOrder", intersection=[AMC.Order, not_approved])


def close_approvals(g: Graph, order_id: str):
    """'이 주문에 대한 승인 기록은 이것이 전부다'라는 닫힘 공리 (승인 0건)."""
    r = _restriction(g, _inverse(g, AMC.approvalFor),
                     maxCardinality=Literal(0, datatype=XSD.nonNegativeInteger))
    g.add((iri("order", order_id), RDF.type, r))


def classes_of(g: Graph, order_id: str) -> list[str]:
    from nsai.reasoning import reason
    res = reason(g)
    if not res.consistent:
        return ["(모순)"]
    node = iri("order", order_id)
    return sorted(o.split("#")[-1] for s, _, o in res.inferred
                  if s == node and o.split("#")[-1] in ("ApprovedOrder", "UnapprovedOrder"))


def part1(tmp: Path):
    print("=== 1. 'O-17은 승인되지 않았는가?' — 세 가지 방식")
    con = connect(build(tmp / "w.db"))
    rows = con.execute("SELECT count(*) FROM approval WHERE order_id = 'O-17'").fetchone()[0]
    print(f"  SQL (닫힌 세계): 승인 행 {rows}건 → '승인 없음'")
    g = build_graph(con)
    ok = g.query(ASK_APPROVED, initBindings={"o": iri("order", "O-17")}).askAnswer
    print(f"  SPARQL ASK (실패를 부정으로): 승인 완료 존재 = {ok} → '승인 없음'")
    if shutil.which("java") is None:
        print("  OWL 추론: Java 런타임이 없어 건너뜀")
        return
    add_approval_classes(g)
    print("  OWL 추론 (열린 세계):", classes_of(g, "O-17") or "분류 없음 → '모름'")
    close_approvals(g, "O-17")
    print("  OWL + 닫힘 공리(승인 0건):", classes_of(g, "O-17"))
    g2 = build_graph(con)
    add_approval_classes(g2)
    ap = iri("approval", "AP-900")
    g2.add((ap, RDF.type, AMC.Approval))
    g2.add((ap, AMC.approvalFor, iri("order", "O-17")))
    g2.add((ap, AMC.approvalStatus, Literal("APPROVED")))
    print("  OWL + 승인 완료 기록 추가:", classes_of(g2, "O-17"))


def scenario(tmp: Path, name: str, sql: list[str]):
    con = connect(build(tmp / f"{name}.db"))
    for s in sql:
        con.execute(s)
    con.commit()
    f = load_order_facts(con, "O-17")
    return f, decide(f)


SCENARIOS = [
    ("기록 없음", "none", []),
    ("요청 대기", "req", ["INSERT INTO approval VALUES ('AP-901','O-17','OVERDUE_EXCEPTION',"
                        "'REQUESTED','영업본부장')"]),
    ("명시적 거절", "rej", ["INSERT INTO approval VALUES ('AP-902','O-17','OVERDUE_EXCEPTION',"
                          "'REJECTED','영업본부장')"]),
    ("조회 실패", "fail", ["ALTER TABLE approval RENAME TO approval_offline"]),
    ("연체 기록 없음", "nodays", ["DELETE FROM receivable WHERE customer_id = 'C-001'"]),
]


def part2(tmp: Path):
    print("\n=== 2. '값이 없다'의 다섯 가지 얼굴 (O-17, 재고 조건은 그대로)")
    for label, name, sql in SCENARIOS:
        f, d = scenario(tmp, name, sql)
        r2 = next(x for x in d.findings if x.rule == "R2-연체")
        print(f"\n  [{label}] 승인={f.approval.value} 연체일={f.overdue_days}")
        print(f"    R2 {r2.verdict.value}: {r2.reason}")
        print(f"    최종 {d.verdict.value}")
        for a in d.next_actions:
            if "추가 생산" not in a:
                print(f"    다음 조치: {a}")


def main():
    tmp = Path(tempfile.mkdtemp())
    part1(tmp)
    part2(tmp)


if __name__ == "__main__":
    main()

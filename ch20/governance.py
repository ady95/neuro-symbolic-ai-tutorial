"""20장 실습: LLM이 만든 지식 후보를 4단계로 검증하고, 승인된 변경만 반영한다.

    python ch20/governance.py      # 논리 일관성 단계는 Java 런타임 필요 (HermiT)
                                   # Java가 없으면 그 단계는 SKIP, 제안은 INCOMPLETE로 반영되지 않는다

단계: 1 원문 대조 → 2 데이터 제약(SHACL) → 3 논리 일관성(OWL) → 4 업무 반례(정책 회귀)
결과: ch20/out/report.md, amc_v0.3.ttl, amc_shapes_v0.3.ttl, change_log.jsonl
공통 온톨로지(ontology/amc.ttl)는 바꾸지 않는다.
"""
import json
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "data"))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

import tempfile  # noqa: E402

from pyshacl import validate  # noqa: E402
from rdflib import RDF, Graph, Namespace  # noqa: E402

from build_db import build  # noqa: E402
from nsai.facts import connect, load_order_facts  # noqa: E402
from nsai.kg import AMC, ONTOLOGY, build_graph  # noqa: E402
from nsai.knowledge import load_doc, locate  # noqa: E402
from nsai.policy import decide  # noqa: E402
from nsai.shapes import SHAPES  # noqa: E402

OUT = Path(__file__).resolve().parent / "out"
PREFIXES = """@prefix amc: <https://example.org/amc#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
@prefix sh: <http://www.w3.org/ns/shacl#> .
"""

PROPOSALS = [
    {"id": "P1", "title": "주문에 입금 상태(입금 예정·완료) 추가", "from": "17장",
     "source": "출고업무매뉴얼", "quote": "입금 예정 통보는 입금 완료로 보지 않는다.",
     "tbox": """amc:paymentStatus a owl:DatatypeProperty ; rdfs:label "입금 상태"@ko ;
         rdfs:domain amc:Order ; rdfs:range xsd:string ;
         rdfs:comment "NONE | NOTICED(입금 예정 통보) | CONFIRMED(입금 완료). 예정은 완료가 아니다."@ko .""",
     "shapes": """amc:PaymentShape a sh:NodeShape ; sh:targetClass amc:Order ;
         sh:property [ sh:path amc:paymentStatus ; sh:maxCount 1 ;
                       sh:in ( "NONE" "NOTICED" "CONFIRMED" ) ] .""",
     "abox": ""},
    {"id": "P2", "title": "가용 재고를 재고의 속성으로 저장", "from": "17장 (LLM: NEW)",
     "source": "출고업무매뉴얼",
     "quote": "가용 재고는 물리 재고에서 다른 주문에 할당된 수량과 안전 재고를 뺀 수량이다.",
     "tbox": """amc:availableQty a owl:DatatypeProperty ; rdfs:label "가용 재고"@ko ;
         rdfs:domain amc:Inventory ; rdfs:range xsd:integer .""",
     "shapes": "", "abox": "amc:inventory_P-01 amc:availableQty 900 .",
     "counterexample": "stale_available"},
    {"id": "P3", "title": "구매자를 고객과 다른 개념으로 분리", "from": "17장 (LLM: NEW)",
     "source": "CT-2026-A_공급계약서", "quote": "구매자: A기업",
     "tbox": """amc:Buyer a owl:Class ; rdfs:label "구매자"@ko ; owl:disjointWith amc:Customer .
         amc:contractWith rdfs:range amc:Buyer .""",
     "shapes": "", "abox": ""},
    {"id": "P4", "title": "장기 연체 = 180일 이상이면 신규 주문 제한", "from": "19장 반례",
     "source": "여신관리규정", "quote": "장기간 연체가 계속되는 거래처에 대하여는 신규 주문 접수를 제한할 수 있다.",
     "numbers": [180], "tbox": "", "shapes": "", "abox": ""},
    {"id": "P5", "title": "거래처 모회사 관계 추가", "from": "18장 CRM parent_id",
     "source": None, "quote": None, "schema_source": "CRM crm_account.parent_id (외래 키)",
     "tbox": """amc:parentCompany a owl:ObjectProperty ; rdfs:label "모회사"@ko ;
         rdfs:domain amc:Party ; rdfs:range amc:Party .""",
     "shapes": "", "abox": "", "open_question": "parent_id가 법적 지배 관계인가, 영업상 묶음인가?"},
]

# 현업 승인 기록 (사람이 내린 결정을 데이터로 남긴다)
DECISIONS = {
    "P1": {"approver": "물류팀장", "date": "2026-12-20", "decision": "APPROVE"},
    "P5": {"approver": "여신관리팀장", "date": "2026-12-20", "decision": "DEFER",
           "note": "CRM 모회사 정보의 정의 확인 후 재검토"},
}


# 1단계: 원문 대조 ─────────────────────────────────────────────
def stage_source(p) -> tuple[str, str]:
    if p.get("schema_source"):
        return "PASS", f"스키마 출처: {p['schema_source']}"
    if not p.get("source"):
        return "FAIL", "출처 없음"
    text = load_doc(p["source"])
    where = locate(p["quote"], text)
    if not where:
        return "FAIL", "인용이 원문에 없음"
    nums = set(re.findall(r"\d+", text))
    bad = [n for n in p.get("numbers", []) if str(n) not in nums]
    if bad:
        return "FAIL", f"원문에 없는 숫자 {bad}"
    return "PASS", f"{where['section']} @{where['start']}"


def merged(p, con) -> Graph:
    g = build_graph(con)
    for part in ("tbox", "abox"):
        if p.get(part):
            g.parse(data=PREFIXES + p[part], format="turtle")
    return g


# 2단계: 데이터 제약 ───────────────────────────────────────────
SH = Namespace("http://www.w3.org/ns/shacl#")


def stage_shacl(p, con) -> tuple[str, str]:
    sg = Graph().parse(SHAPES, format="turtle")
    if p.get("shapes"):
        sg.parse(data=PREFIXES + p["shapes"], format="turtle")
    _, report, _ = validate(merged(p, con), shacl_graph=sg, advanced=True, inference="none")
    vio = [r for r in report.subjects(RDF.type, SH.ValidationResult)
           if report.value(r, SH.resultSeverity) == SH.Violation]
    return ("PASS", "위반 없음") if not vio else ("FAIL", f"위반 {len(vio)}건")


# 3단계: 논리 일관성 ───────────────────────────────────────────
def stage_logic(p, con) -> tuple[str, str]:
    if shutil.which("java") is None:
        return "SKIP", "Java 런타임 없음"
    from nsai.reasoning import reason
    res = reason(merged(p, con))
    return ("PASS", "일관성 유지") if res.consistent else ("FAIL", res.message)


# 4단계: 업무 반례 ─────────────────────────────────────────────
BASELINE = {"O-17": "HOLD", "O-12": None}


def stage_business(p, con) -> tuple[str, str]:
    for oid, expected in BASELINE.items():
        if expected and decide(load_order_facts(con, oid)).verdict.value != expected:
            return "FAIL", f"{oid} 판정이 기준과 다름"
    if p.get("counterexample") == "stale_available":
        tmp = connect(build(Path(tempfile.mkdtemp()) / "ch20.db"))   # 반례는 사본 DB에서
        tmp.execute("UPDATE allocation SET quantity = 200 WHERE order_id = 'O-12'")
        g = merged(p, tmp)                                   # 제안대로 저장한 900은 그대로
        stored = int(g.value(AMC["inventory_P-01"], AMC.availableQty))
        f = load_order_facts(tmp, "O-17")
        live = f.on_hand - f.allocated_to_others - f.safety_stock
        if stored != live:
            return "FAIL", f"할당 300→200 변경 후 저장값 {stored} ≠ 계산값 {live}"
    if p.get("open_question"):
        return "HOLD", f"현업 확인 필요: {p['open_question']}"
    return "PASS", "기준 사례 판정 유지"


STAGES = [("원문 대조", lambda p, con: stage_source(p)), ("데이터 제약", stage_shacl),
          ("논리 일관성", stage_logic), ("업무 반례", stage_business)]


def run_pipeline(con) -> list[dict]:
    results = []
    for p in PROPOSALS:
        row = {"id": p["id"], "title": p["title"], "stages": []}
        for name, fn in STAGES:
            status, detail = fn(p, con)
            row["stages"].append((name, status, detail))
        fails = [s for s in row["stages"] if s[1] == "FAIL"]
        skips = [s for s in row["stages"] if s[1] == "SKIP"]
        holds = [s for s in row["stages"] if s[1] == "HOLD"]
        # 필수 검사를 건너뛴 제안은 통과로 보지 않는다 — 검사를 못 했다 ≠ 문제가 없다
        row["verdict"] = ("REJECT" if fails else "INCOMPLETE" if skips
                          else "NEEDS_DECISION" if holds else "READY")
        results.append(row)
    return results


def report_md(results) -> str:
    lines = ["| 제안 | 원문 대조 | 데이터 제약 | 논리 일관성 | 업무 반례 | 검증 결과 |",
             "|---|---|---|---|---|---|"]
    for r in results:
        cells = [f"{s} ({d})" if s != "PASS" else "PASS" for _, s, d in r["stages"]]
        lines.append(f"| {r['id']} {r['title']} | " + " | ".join(cells) + f" | {r['verdict']} |")
    return "\n".join(lines) + "\n"


def apply_approved(results) -> list[dict]:
    OUT.mkdir(exist_ok=True)
    g = Graph().parse(ONTOLOGY, format="turtle")
    sg = Graph().parse(SHAPES, format="turtle")
    log = []
    for r in results:
        d = DECISIONS.get(r["id"])
        p = next(x for x in PROPOSALS if x["id"] == r["id"])
        applied = r["verdict"] == "READY" and d and d["decision"] == "APPROVE"
        if applied:
            g.parse(data=PREFIXES + p["tbox"], format="turtle")
            if p.get("shapes"):
                sg.parse(data=PREFIXES + p["shapes"], format="turtle")
        log.append({"proposal": r["id"], "title": r["title"], "verification": r["verdict"],
                    "decision": (d or {}).get("decision", "NONE"), "approver": (d or {}).get("approver"),
                    "date": (d or {}).get("date"), "applied": bool(applied),
                    "source": p.get("source"), "quote": p.get("quote")})
    g.serialize(OUT / "amc_v0.3.ttl", format="turtle")
    sg.serialize(OUT / "amc_shapes_v0.3.ttl", format="turtle")
    with open(OUT / "change_log.jsonl", "w", encoding="utf-8", newline="\n") as fh:
        for e in log:
            fh.write(json.dumps(e, ensure_ascii=False) + "\n")
    return log


def main():
    con = connect()
    results = run_pipeline(con)

    print("=== 1. 4단계 검증")
    for r in results:
        print(f"\n  [{r['id']}] {r['title']} → {r['verdict']}")
        for name, status, detail in r["stages"]:
            print(f"    {name:6} {status:5} {detail}")

    (OUT).mkdir(exist_ok=True)
    (OUT / "report.md").write_text(report_md(results), encoding="utf-8")

    print("\n=== 2. 승인 결정과 반영")
    for e in apply_approved(results):
        print(f"  {e['proposal']} 검증 {e['verification']:14} 결정 {e['decision']:7} "
              f"{'반영' if e['applied'] else '미반영'}" + (f" ({e['approver']}, {e['date']})" if e['approver'] else ""))
    g = Graph().parse(OUT / "amc_v0.3.ttl", format="turtle")
    print(f"\n  온톨로지 0.3 사본: {len(g)}트리플 (0.2: {len(Graph().parse(ONTOLOGY, format='turtle'))}트리플)")


if __name__ == "__main__":
    main()

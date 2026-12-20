"""10장 실습: 기업 온톨로지 구축 — 매핑, SQL·SPARQL 대조, 5장 실패 요청 재해석.

    python ch10/enterprise_kg.py
    NSAI_REPLAY=1 python ch10/enterprise_kg.py   # LLM 응답 재생
"""
import shutil
import sys
import tempfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from rdflib import RDF  # noqa: E402

from nsai.facts import DEFAULT_DB, connect, load_order_facts  # noqa: E402
from nsai.kg import AMC, MAPPINGS, build_graph, order_context  # noqa: E402
from nsai.llm import chat_json  # noqa: E402
from nsai.resolve import EXTRACT_PROMPT_V2, clarifying_question, ground, resolve  # noqa: E402


def extract(text: str) -> dict:
    return chat_json([{"role": "system", "content": EXTRACT_PROMPT_V2},
                      {"role": "user", "content": text}])


def step1_mapping():
    print("=== 1. DB 매핑표")
    for m in MAPPINGS:
        cls = "VIPCustomer|Customer" if m.class_of else m.cls.split("#")[1]
        cols = [f"{c}→{p.n3().split('#')[-1].rstrip('>')}" for c, (p, _) in m.literals.items()]
        links = [f"{c}→{p.split('#')[1]}" for c, (p, _) in m.links.items()]
        print(f"{m.table:12} amc:{cls:22} {', '.join(cols + links)}")
    print()


def step2_build(con):
    print("=== 2. 지식그래프 생성")
    g = build_graph(con)
    # rdf:type의 값이 amc 클래스이면 인스턴스(T-Box 선언은 owl:Class 등)
    counts = Counter(str(o).split("#")[1] for o in g.objects(None, RDF.type)
                     if str(o).startswith(str(AMC)))
    print("트리플 수:", len(g))
    print("인스턴스:", dict(sorted(counts.items())))
    out = ROOT / "data" / "amc_kg.ttl"
    g.serialize(out, format="turtle")
    print("저장:", out.relative_to(ROOT), "\n")
    return g


def step3_compare(con, g):
    print("=== 3. 같은 주문을 SQL과 SPARQL로 조회해 대조")
    f = load_order_facts(con, "O-17")
    sql = {"customer_name": f.customer_name, "quantity": f.quantity, "on_hand": f.on_hand,
           "safety_stock": f.safety_stock, "overdue_days": f.overdue_days,
           "allocated_to_others": f.allocated_to_others}
    kg = order_context(g, "O-17")
    for k in sql:
        mark = "일치" if sql[k] == kg[k] else "불일치"
        print(f"{k:20} SQL={sql[k]!s:6} SPARQL={kg[k]!s:6} {mark}")
    print()


def show(g, text, req=None, use_dictionary=True):
    llm = req or extract(text)
    keys = ("customer", "ship_to", "product", "quantity")
    print("요청:", text)
    print("LLM 추출:", {k: llm.get(k) for k in keys})
    req, notes = ground(g, llm, text) if use_dictionary else (llm, [])
    for n in notes:
        print("  사전 보정:", n)
    res = resolve(g, req)
    if res.order_id:
        print("식별:", res.order_id)
        for e in res.candidates[0].evidence:
            print("  근거:", e)
    elif res.candidates:
        print("식별: 후보", [c.order_id for c in res.candidates])
        print("질문:", clarifying_question(g, res))
    else:
        print("식별: 멈춤 —", res.reason)
        for t in res.unmatched:
            print(f"  모르는 표현: '{t}'")
        for c in res.role_conflicts:
            print("  역할 불일치:", c)
    print()


def step4_reinterpret(g):
    print("=== 4. 5장에서 멈췄던 요청을 온톨로지로 다시 해석")
    text = "주식회사 에이 쪽 제어 모듈 천 개 내일 가능할까요?"
    print("--- (a) LLM 추출만으로 식별")
    show(g, text, use_dictionary=False)
    print("--- (b) 온톨로지 사전으로 보정한 뒤 식별")
    for text in ["평택공장으로 나갈 P-01 1,000개, 내일 출고되나요?",
                 "주식회사 에이 쪽 제어 모듈 천 개 내일 가능할까요?",
                 "에이치기업 제어 모듈 천 개 내일 됩니까?"]:
        show(g, text)


def step5_counterexample():
    print("=== 5. 반례: A기업의 P-01 접수 주문이 하나 더 있다면")
    tmp = Path(tempfile.mkdtemp()) / "amc.db"
    shutil.copy(DEFAULT_DB, tmp)
    con = connect(tmp)
    con.execute("INSERT INTO sales_order VALUES "
                "('O-18','C-001','S-01','P-01',300,1,'2026-12-24','RECEIVED')")
    con.commit()
    g = build_graph(con)
    req = {"customer": "A기업", "product": "제어 모듈", "quantity": None}
    show(g, "A기업 제어 모듈 건 내일 나갈 수 있나요? (수량 언급 없음)", req)
    con.close()


def main():
    con = connect()
    step1_mapping()
    g = step2_build(con)
    step3_compare(con, g)
    step4_reinterpret(g)
    step5_counterexample()


if __name__ == "__main__":
    main()

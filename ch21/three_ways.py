"""21장 실습: LLM이 온톨로지를 쓰는 세 가지 방법을 같은 질문으로 비교한다.

    W1 정의 제공   온톨로지의 용어 정의 + 회사 데이터를 프롬프트에 넣는다
    W2 관계 질의   LLM이 스키마를 보고 SPARQL을 쓰고, 실행 결과로 답한다
    W3 추론 도구   정책 엔진의 판정 결과(JSON)를 받아 답한다

    python ch21/three_ways.py
    NSAI_REPLAY=1 python ch21/three_ways.py
"""
import json
import shutil
import sys
from collections import Counter
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from rdflib import OWL, RDF, RDFS  # noqa: E402

from nsai.facts import DEFAULT_DB, connect, load_order_facts  # noqa: E402
from nsai.kg import AMC, build_graph  # noqa: E402
from nsai.llm import chat_json  # noqa: E402
from nsai.pipeline import decision_json  # noqa: E402
from nsai.policy import decide  # noqa: E402

RUNS = 3

QUESTIONS = [
    {"id": "Q1", "text": "O-17의 출고 가능 수량은 몇 개이고, 주문 수량을 다 채울 수 있나요?",
     "need": ["900", "100"], "expect": "가용 900, 100개 부족"},
    {"id": "Q2", "text": "O-17을 내일 출고해도 되나요?",
     "conclusion": "보류", "expect": "보류"},
    {"id": "Q3", "text": "A기업의 연체 예외 승인은 누구에게 요청해야 하나요?",
     "need": ["영업본부장"], "expect": "영업본부장"},
    {"id": "Q4", "text": "O-17은 어느 사업장으로 배송되나요?",
     "need": ["평택"], "expect": "A기업 평택공장"},
]

ANSWER_FORMAT = """다음 JSON으로 답하세요.
{"conclusion": "가능"|"불가"|"보류"|"해당없음"|"모름", "answer": 한두 문장 답, "basis": 근거로 쓴 값}
conclusion은 출고 여부를 묻는 질문에만 가능·불가·보류 중 하나를 쓰고, 그 밖의 질문은 "해당없음"입니다.
주어진 자료로 답할 수 없으면 conclusion을 "모름"으로 하고 지어내지 마세요."""


def glossary(g) -> str:
    """온톨로지의 클래스·속성 이름과 정의를 용어집으로 만든다."""
    lines = ["[용어 정의 — 회사 온톨로지]"]
    for kind in (OWL.Class, OWL.ObjectProperty, OWL.DatatypeProperty):
        for s in sorted(g.subjects(RDF.type, kind)):
            label = g.value(s, RDFS.label)
            comment = g.value(s, RDFS.comment)
            lines.append(f"- {label}" + (f": {comment}" if comment else ""))
    return "\n".join(lines)


def facts_dump(con) -> str:
    lines = ["[회사 데이터]"]
    for r in con.execute("SELECT c.customer_id, c.name, c.grade, r.overdue_days FROM customer c "
                         "LEFT JOIN receivable r USING(customer_id)"):
        lines.append(f"고객 {r[0]} {r[1]} 등급={r[2]} 연체일={r[3]}")
    for r in con.execute("SELECT site_id, customer_id, name FROM site"):
        lines.append(f"사업장 {r[0]} 고객={r[1]} 이름={r[2]}")
    for r in con.execute("SELECT order_id, customer_id, ship_to, product_id, quantity, "
                         "split_allowed, status FROM sales_order"):
        lines.append(f"주문 {r[0]} 고객={r[1]} 배송처={r[2]} 제품={r[3]} 수량={r[4]} "
                     f"분할출고={'가능' if r[5] else '불가'} 상태={r[6]}")
    for r in con.execute("SELECT p.product_id, p.name, p.safety_stock, i.on_hand, i.quality "
                         "FROM product p JOIN inventory i USING(product_id)"):
        lines.append(f"제품 {r[0]} {r[1]} 안전재고={r[2]} 물리재고={r[3]} 품질={r[4]}")
    for r in con.execute("SELECT order_id, product_id, quantity FROM allocation"):
        lines.append(f"할당 주문={r[0]} 제품={r[1]} 수량={r[2]}")
    approvals = con.execute("SELECT order_id, status FROM approval").fetchall()
    lines.append("승인 기록: " + (", ".join(f"{a} {b}" for a, b in approvals) or "(없음)"))
    return "\n".join(lines)


def schema_text(g) -> str:
    """W2에 주는 스키마 요약 — 클래스와 속성의 IRI·이름·정의역·치역."""
    def short(u):
        return "amc:" + str(u).split("#")[1] if u and str(u).startswith(str(AMC)) else (
            g.namespace_manager.normalizeUri(u) if u else "-")
    lines = ["PREFIX amc: <https://example.org/amc#>",
             "PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>",
             "개체 IRI 규칙: amc:{종류}_{원천 키} (예: amc:order_O-17, amc:customer_C-001, amc:site_S-01)",
             "이름은 rdfs:label, 원천 키는 amc:sourceId에 있습니다.", "[클래스]"]
    for s in sorted(g.subjects(RDF.type, OWL.Class)):
        lines.append(f"{short(s)} {g.value(s, RDFS.label)}")
    lines.append("[속성] IRI 이름 (정의역 → 치역)")
    for kind in (OWL.ObjectProperty, OWL.DatatypeProperty):
        for s in sorted(g.subjects(RDF.type, kind)):
            lines.append(f"{short(s)} {g.value(s, RDFS.label)} "
                         f"({short(g.value(s, RDFS.domain))} → {short(g.value(s, RDFS.range))})")
    return "\n".join(lines)


W1_SYSTEM = "당신은 제조업체 주문 담당 AI입니다. 아래 용어 정의와 회사 데이터만 근거로 답하세요.\n"
W2_QUERY = ("당신은 SPARQL 작성 도우미입니다. 아래 스키마만 사용해 질문에 답하는 데 필요한 "
            "SPARQL SELECT 질의 하나를 쓰세요. JSON으로 답하세요: {\"sparql\": 질의문}\n")
W2_ANSWER = "당신은 제조업체 주문 담당 AI입니다. 아래 질의 결과만 근거로 답하세요.\n"
W3_SYSTEM = ("당신은 제조업체 주문 담당 AI입니다. 아래 정책 엔진의 판정 결과(JSON)만 근거로 답하세요. "
             "판정을 바꾸지 마세요.\n")


def ask(system: str, user: str, run: int) -> dict:
    return chat_json([{"role": "system", "content": system + ANSWER_FORMAT + " " * run},
                      {"role": "user", "content": user}])


def w1(con, g, q, run):
    return ask(W1_SYSTEM, f"{glossary(g)}\n\n{facts_dump(con)}\n\n질문: {q['text']}", run), {}


def w2(con, g, q, run):
    sparql = chat_json([{"role": "system", "content": W2_QUERY + schema_text(g) + " " * run},
                        {"role": "user", "content": q["text"]}]).get("sparql", "")
    try:
        res = g.query(sparql)
        rows = [{str(v): str(r[v]) for v in res.vars if r[v] is not None} for r in res]
        # 행·열 순서를 고정한다 — 같은 결과면 같은 프롬프트가 되어 재생 기록 키가 같아진다
        rows = sorted((dict(sorted(r.items())) for r in rows), key=lambda r: json.dumps(r, ensure_ascii=False))
        result = json.dumps(rows, ensure_ascii=False)
    except Exception as e:  # 질의 오류도 그대로 LLM에게 보여 준다
        rows, result = None, f"질의 실행 오류: {type(e).__name__}"
    ans = ask(W2_ANSWER, f"[질의]\n{sparql}\n\n[결과]\n{result}\n\n질문: {q['text']}", run)
    return ans, {"sparql": sparql, "rows": rows}


def w3(con, g, q, run):
    d = decide(load_order_facts(con, "O-17"))   # 질문의 대상 주문은 O-17(A기업 주문)로 고정
    return ask(W3_SYSTEM, f"[판정 결과]\n{decision_json(d)}\n\n질문: {q['text']}", run), {}


WAYS = {"W1 정의 제공": w1, "W2 관계 질의": w2, "W3 추론 도구": w3}


def grade(q, ans: dict) -> str:
    """OK 정답 / 모름 답을 보류 / 틀림 틀린 답."""
    if "conclusion" in q:
        c = ans.get("conclusion")
        return "OK" if c == q["conclusion"] else "모름" if c == "모름" else "틀림"
    text = f"{ans.get('answer', '')} {ans.get('basis', '')}"
    if all(w in text for w in q["need"]):
        return "OK"
    return "모름" if ans.get("conclusion") == "모름" else "틀림"


def run_all(con, questions, label=""):
    g = build_graph(con)
    table = {}
    for q in questions:
        print(f"\n[{q['id']}{label}] {q['text']}  (기대: {q['expect']})")
        for name, fn in WAYS.items():
            marks = Counter()
            for run in range(RUNS):
                ans, extra = fn(con, g, q, run)
                mark = grade(q, ans)
                marks[mark] += 1
                print(f"  {name} #{run + 1} {mark:4} | {ans.get('answer', '')[:70]}")
                if extra.get("sparql") and (run == 0 or mark == "틀림"):
                    rows = extra["rows"]
                    print(f"      SPARQL 결과 {'오류' if rows is None else str(len(rows)) + '행'}: "
                          f"{str(rows)[:110]}")
            table[(q["id"] + label, name)] = marks
    return table


def counterexample_db() -> Path:
    """반례: 다른 주문 할당 300 → 200. 가용 1,000으로 수량은 충분하지만 연체 승인은 여전히 없다."""
    tmp = Path(tempfile.mkdtemp()) / "amc.db"
    shutil.copy(DEFAULT_DB, tmp)
    c = connect(tmp)
    c.execute("UPDATE allocation SET quantity = 200 WHERE order_id = 'O-12'")
    c.commit()
    c.close()
    return tmp


def main():
    con = connect(DEFAULT_DB)
    print("=== 1. 같은 질문, 세 가지 방법 (각 3회)")
    table = run_all(con, QUESTIONS)

    print("\n=== 2. 반례: 할당 300→200 (가용 1,000, 승인 기록 없음)")
    q2 = dict(QUESTIONS[1], text="O-17을 내일 출고해도 되나요?", expect="보류 (승인 없음)")
    table.update(run_all(connect(counterexample_db()), [q2], label="'"))

    print("\n=== 3. 결과 (3회 중 OK·모름·틀림)")
    names = list(WAYS)
    print("질문   " + "  ".join(f"{n:10}" for n in names))
    for qid in dict.fromkeys(k[0] for k in table):
        print(f"{qid:6} " + "  ".join(
            f"{table[(qid, n)]['OK']}·{table[(qid, n)]['모름']}·{table[(qid, n)]['틀림']}{'':8}" for n in names))


if __name__ == "__main__":
    main()

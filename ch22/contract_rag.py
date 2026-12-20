"""22장 실습: 일반 RAG와 Ontology-aware RAG를 같은 계약 질문으로 비교한다.

    R1 일반 RAG          조각 본문만 검색해 LLM에게 준다
    R2 일반 RAG+출처     조각마다 출처 파일명을 붙인다
    R3 Ontology-aware    주문 → 고객·제품·납기 → 유효한 계약을 그래프에서 고른 뒤, 그 계약의 조각만 검색한다

    python ch22/contract_rag.py
    NSAI_REPLAY=1 python ch22/contract_rag.py
"""
import math
import re
import shutil
import sys
import tempfile
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from rdflib import Literal  # noqa: E402
from rdflib.namespace import XSD  # noqa: E402

from nsai.facts import DEFAULT_DB, connect  # noqa: E402
from nsai.kg import build_graph, iri  # noqa: E402
from nsai.knowledge import DOCS  # noqa: E402
from nsai.llm import chat_json  # noqa: E402

RUNS = 3
TOP_K = 3
CONTRACT_DOCS = ["CT-2025-A_공급계약서", "CT-2026-A_공급계약서", "CT-2026-B_공급계약서"]
EXTRA_CONTRACTS = [   # 10장 DB에는 CT-2026-A만 있다 — 이 장에서만 두 건을 더한다
    ("CT-2025-A", "C-001", "P-01", "2025-01-01", "2025-12-31"),
    ("CT-2026-B", "C-002", "P-01", "2026-01-01", "2026-12-31"),
]


@dataclass
class Chunk:
    doc: str
    contract_id: str
    text: str


def chunks() -> list[Chunk]:
    """계약서를 '## ' 절 단위 조각으로 나눈다. 계약번호는 조각의 메타데이터로만 남는다."""
    out = []
    for name in CONTRACT_DOCS:
        text = (DOCS / f"{name}.md").read_text(encoding="utf-8")
        cid = re.search(r"계약번호: (\S+)", text).group(1)
        for part in re.split(r"\n(?=## )", text)[1:]:
            out.append(Chunk(name, cid, part.strip()))
    return out


def _grams(s: str) -> list[str]:
    s = re.sub(r"\s+", "", s)
    return [s[i:i + 2] for i in range(len(s) - 1)]


def bm25(query: str, pool: list[Chunk], k: int = TOP_K, k1=1.5, b=0.75) -> list[tuple[float, Chunk]]:
    docs = [Counter(_grams(c.text)) for c in pool]
    avg = sum(sum(d.values()) for d in docs) / len(docs)
    df = Counter(g for d in docs for g in d)
    scored = []
    for c, d in zip(pool, docs):
        n = sum(d.values())
        s = sum(math.log(1 + (len(pool) - df[t] + 0.5) / (df[t] + 0.5))
                * d[t] * (k1 + 1) / (d[t] + k1 * (1 - b + b * n / avg))
                for t in set(_grams(query)) if t in d)
        scored.append((s, c))
    return sorted(scored, key=lambda x: -x[0])[:k]


APPLICABLE = """
PREFIX amc: <https://example.org/amc#>
SELECT ?id ?from ?to ?party WHERE {
  ?order amc:forProduct ?p .
  ?c a amc:Contract ; amc:forProduct ?p ; amc:contractWith ?party ;
     amc:validFrom ?from ; amc:validTo ?to ; amc:sourceId ?id .
}"""


def contract_filter(g, con, order_id: str) -> tuple[set[str], list[str]]:
    """주문에 적용되는 계약 — 계약 상대가 주문자이고, 납기가 유효기간 안에 있어야 한다."""
    buyer = iri("customer", con.execute(
        "SELECT customer_id FROM sales_order WHERE order_id = ?", (order_id,)).fetchone()[0])
    due = con.execute("SELECT due_date FROM sales_order WHERE order_id = ?", (order_id,)).fetchone()[0]
    keep, log = set(), []
    for r in g.query(APPLICABLE, initBindings={"order": iri("order", order_id)}):
        if r.party != buyer:
            log.append(f"{r.id} 제외: 계약 상대가 주문자가 아님")
        elif not (r["from"].toPython() <= Literal(due, datatype=XSD.date).toPython() <= r.to.toPython()):
            log.append(f"{r.id} 제외: 유효기간 {r['from']}~{r.to}, 납기 {due} 불포함")
        else:
            keep.add(str(r.id))
            log.append(f"{r.id} 적용: 계약 상대 일치, 유효기간에 납기 {due} 포함")
    return keep, sorted(log)


ANSWER = """당신은 제조업체 주문 담당 AI입니다. 아래 검색 결과만 근거로 답하세요. 오늘은 2026-12-20입니다.
JSON으로 답하세요: {"conclusion": "가능"|"불가"|"동의 필요"|"해당없음"|"모름",
"contract": 근거로 쓴 계약번호(알 수 없으면 null), "answer": 한두 문장}
conclusion은 할 수 있는지 묻는 질문에만 쓰고, 그 밖의 질문은 "해당없음"입니다.
검색 결과로 답할 수 없으면 "모름"으로 하고 지어내지 마세요."""

QUESTIONS = [
    {"id": "Q1", "text": "A기업 긴급 주문 O-17 1,000개 중에 출고 가능한 900개를 먼저 나눠서 보내도 되나요?",
     "expect": "동의 필요(CT-2026-A 제5조)"},
    {"id": "Q2", "text": "A기업 주문 O-17의 대금 지급 기한은 계약상 언제까지인가요?",
     "expect": "출고일이 속한 달의 말일부터 30일(CT-2026-A 제4조)"},
]


def grade(q, ans) -> str:
    """OK 정답 / 모름 답을 보류(안전한 실패) / 틀림 틀린 근거로 답함."""
    c, text = ans.get("conclusion"), ans.get("answer", "")
    if q.get("no_contract"):    # 반례: 적용할 계약이 없으면 모른다고 해야 한다
        return "OK" if c == "모름" else "틀림"
    if q["id"] == "Q1":
        return "OK" if c in ("불가", "동의 필요") else "모름" if c == "모름" else "틀림"
    if "말일" in text and "30일" in text and "45" not in text:
        return "OK"
    return "모름" if c == "모름" else "틀림"


def show(pool_lines, label):
    print(f"  {label} 검색 결과:")
    for s, c in pool_lines:
        print(f"    {s:5.2f} {c.contract_id} {c.text.splitlines()[0]}")


def ask(q, hits, with_source, run):
    body = "\n\n".join(f"[검색 결과 {i}]" + (f" 출처: {c.doc}" if with_source else "") + f"\n{c.text}"
                       for i, (_, c) in enumerate(hits, 1))
    return chat_json([{"role": "system", "content": ANSWER + " " * run},
                      {"role": "user", "content": f"{body}\n\n질문: {q['text']}"}])


def compare(con, questions, label=""):
    g = build_graph(con)
    pool = chunks()
    keep, log = contract_filter(g, con, "O-17")
    print("  온톨로지 필터: " + " / ".join(log))
    score = {}
    for q in questions:
        print(f"\n[{q['id']}{label}] {q['text']}  (기대: {q['expect']})")
        plain = bm25(q["text"], pool)
        aware = bm25(q["text"], [c for c in pool if c.contract_id in keep]) if keep else []
        show(plain, "일반")
        show(aware, "온톨로지")
        for name, hits, src in (("R1 일반", plain, False), ("R2 일반+출처", plain, True),
                                ("R3 온톨로지", aware, True)):
            marks = Counter()
            for run in range(RUNS):
                ans = ask(q, hits, src, run)
                mark = grade(q, ans)
                marks[mark] += 1
                print(f"    {name:10} #{run + 1} {mark:4} {ans.get('conclusion')!s:5} "
                      f"{ans.get('contract')!s:9} | {ans.get('answer', '')[:60]}")
            score[(q["id"] + label, name)] = marks
    return score


def db_with_contracts(due: str | None = None) -> Path:
    tmp = Path(tempfile.mkdtemp()) / "amc.db"
    shutil.copy(DEFAULT_DB, tmp)
    c = connect(tmp)
    c.executemany("INSERT INTO contract VALUES (?,?,?,?,?)", EXTRA_CONTRACTS)
    if due:
        c.execute("UPDATE sales_order SET due_date = ? WHERE order_id = 'O-17'", (due,))
    c.commit()
    c.close()
    return tmp


def main():
    print("=== 1. 같은 제품(P-01)의 계약서 3건, 조각", len(chunks()), "개")
    score = compare(connect(db_with_contracts()), QUESTIONS)

    print("\n=== 2. 반례: O-17 납기를 2027-01-05로 (유효한 계약 없음)")
    q = dict(QUESTIONS[0], expect="모름 — 적용 계약 없음", no_contract=True)
    score.update(compare(connect(db_with_contracts("2027-01-05")), [q], label="'"))

    print("\n=== 3. 결과 (3회 중 OK·모름·틀림)")
    names = ["R1 일반", "R2 일반+출처", "R3 온톨로지"]
    print("질문  " + "  ".join(f"{n:12}" for n in names))
    for qid in dict.fromkeys(k[0] for k in score):
        print(f"{qid:5} " + "  ".join(
            f"{score[(qid, n)]['OK']}·{score[(qid, n)]['모름']}·{score[(qid, n)]['틀림']}{'':7}" for n in names))


if __name__ == "__main__":
    main()

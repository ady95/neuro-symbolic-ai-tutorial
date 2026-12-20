"""6장 실습: 역량 질문을 먼저 쓰고, 같은 지식을 네 가지 방식으로 표현해 본다.

    python ch06/krr.py
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from rdflib import RDF, RDFS, Graph, Literal, Namespace  # noqa: E402

from nsai.facts import connect, load_order_facts  # noqa: E402
from nsai.policy import OVERDUE_LIMIT_DAYS, decide  # noqa: E402

# 1. 역량 질문 ──────────────────────────────────────────────
# (질문, 답의 출처) — 출처: 데이터(저장된 값) / 계산(값에서 파생) / 추론(분류·관계) / 정책(회사 규칙)
COMPETENCY_QUESTIONS = [
    ("O-17의 주문자는 누구인가?", "데이터"),
    ("주문자의 고객 등급은 무엇인가?", "데이터"),
    ("P-01의 가용 재고는 몇 개인가?", "계산"),
    ("A기업은 고객인가?", "추론"),
    ("O-17에 연체 예외 승인이 필요한가?", "정책"),
    ("O-17의 승인 상태는 무엇인가?", "데이터"),
    ("O-17을 지금 출고할 수 있는가?", "정책"),
]


def answer_all(con) -> list[tuple[str, str, str]]:
    f = load_order_facts(con, "O-17")
    d = decide(f)
    available = f.on_hand - f.allocated_to_others - f.safety_stock
    answers = [
        f.customer_name,
        f.customer_grade,
        f"{available} (= {f.on_hand} - {f.allocated_to_others} - {f.safety_stock})",
        "예 (VIP 고객 ⊑ 고객)" if f.customer_grade == "VIP" else "예",
        f"예 (연체 {f.overdue_days}일 ≥ {OVERDUE_LIMIT_DAYS}일)",
        f.approval.value,
        f"{d.verdict.value} — " + "; ".join(x.rule for x in d.findings if x.verdict.value != "ALLOW"),
    ]
    return [(q, src, a) for (q, src), a in zip(COMPETENCY_QUESTIONS, answers)]


# 2. 같은 지식, 네 가지 표현 ───────────────────────────────
# 지식: "VIP 고객은 고객이다. 연체 90일 이상인 고객의 주문은 예외 승인이 필요하다.
#        VIP 고객만 예외 승인을 요청할 수 있다."
# 질문: A기업은 예외 승인을 요청할 수 있는가? 그리고 그 이유는?

FACTS = {"name": "A기업", "grade": "VIP", "overdue": 120}


def as_rules(c: dict):
    """규칙: if-then 함수. 빠르고 명확하지만 '고객인가'는 코드에 숨어 있다."""
    needs = c["overdue"] >= 90
    can_request = needs and c["grade"] == "VIP"
    return can_request, "if overdue >= 90 and grade == 'VIP'"


FRAMES = {
    "고객": {"is_a": None, "예외요청가능": False},
    "VIP고객": {"is_a": "고객", "예외요청가능": True},
    "A기업": {"instance_of": "VIP고객", "연체일": 120},
}


def frame_get(name: str, slot: str):
    """프레임: 슬롯을 찾고, 없으면 상위 프레임에서 상속받는다."""
    f = FRAMES[name]
    if slot in f:
        return f[slot], name
    parent = f.get("instance_of") or f.get("is_a")
    return frame_get(parent, slot) if parent else (None, None)


def as_frames(c: dict):
    value, source = frame_get(c["name"], "예외요청가능")
    return value, f"'예외요청가능' 슬롯을 {source} 프레임에서 상속"


LOGIC_RULES = [
    ({"VIP고객(x)"}, "고객(x)"),
    ({"고객(x)", "연체90일이상(x)"}, "승인필요(x)"),
    ({"VIP고객(x)", "승인필요(x)"}, "예외요청가능(x)"),
]


def forward_chain(facts: set[str]) -> list[str]:
    """논리: 전방 연쇄. 새 결론이 안 나올 때까지 규칙을 적용하고 증명 순서를 남긴다."""
    known, proof = set(facts), []
    changed = True
    while changed:
        changed = False
        for body, head in LOGIC_RULES:
            if body <= known and head not in known:
                known.add(head)
                proof.append(f"{' ∧ '.join(sorted(body))} → {head}")
                changed = True
    return proof


def as_logic(c: dict):
    facts = {"VIP고객(x)"} if c["grade"] == "VIP" else {"고객(x)"}
    if c["overdue"] >= 90:
        facts.add("연체90일이상(x)")
    proof = forward_chain(facts)
    return any(p.endswith("예외요청가능(x)") for p in proof), " / ".join(proof)


EX = Namespace("https://example.org/ch06#")


def as_graph(c: dict):
    """그래프: 개념과 개체를 같은 그래프에 두고, 관계를 따라가며 답한다."""
    g = Graph()
    g.add((EX.VIP고객, RDFS.subClassOf, EX.고객))
    g.add((EX.VIP고객, EX.권한, EX.예외승인요청))
    a = EX[c["name"]]
    g.add((a, RDF.type, EX.VIP고객 if c["grade"] == "VIP" else EX.고객))
    g.add((a, EX.연체일, Literal(c["overdue"])))
    q = """SELECT ?cls WHERE { ?a a/rdfs:subClassOf* ?cls . ?cls ex:권한 ex:예외승인요청 }"""
    rows = list(g.query(q, initNs={"ex": EX, "rdfs": RDFS}, initBindings={"a": a}))
    needs = int(g.value(a, EX.연체일)) >= 90
    path = f"A기업 -a-> {rows[0].cls.split('#')[-1]} -권한-> 예외승인요청" if rows else "경로 없음"
    return bool(rows) and needs, path


def main():
    con = connect()
    print("=== 1. 역량 질문과 답의 출처")
    for q, src, a in answer_all(con):
        print(f"  [{src}] {q}\n         → {a}")

    print("\n=== 2. 같은 질문, 네 가지 표현: A기업은 예외 승인을 요청할 수 있는가?")
    for name, fn in (("규칙", as_rules), ("프레임", as_frames), ("논리", as_logic), ("그래프", as_graph)):
        ok, why = fn(FACTS)
        print(f"  {name:4}: {ok}  | 근거: {why}")

    print("\n=== 3. 반례: 등급만 일반 고객으로 바꾸면")
    FRAMES["A기업"]["instance_of"] = "고객"
    other = dict(FACTS, grade="STANDARD")
    for name, fn in (("규칙", as_rules), ("프레임", as_frames), ("논리", as_logic), ("그래프", as_graph)):
        ok, why = fn(other)
        print(f"  {name:4}: {ok}  | 근거: {why}")


if __name__ == "__main__":
    main()

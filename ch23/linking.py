"""23장 실습: "지난번 제품", "A사 쪽 물량" 같은 지칭 표현을 주문 이력에 연결한다.

    1. LLM 단독 연결: 주문 이력 표를 주고 어떤 제품·주문인지 고르게 한다 (3회)
    2. 온톨로지 연결: 이름 → 개체, 지칭 표현 → 정의된 관계 경로로 후보를 찾는다
    3. 후보가 여럿이면 후보를 구분하는 속성으로 질문을 만든다
    4. LLM이 고른 연결을 온톨로지로 검증한다

    python ch23/linking.py
    NSAI_REPLAY=1 python ch23/linking.py
"""
import shutil
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from rdflib import RDF, RDFS, Literal  # noqa: E402
from rdflib.namespace import XSD  # noqa: E402

from nsai.facts import DEFAULT_DB, connect  # noqa: E402
from nsai.kg import AMC, build_graph, iri  # noqa: E402
from nsai.llm import chat_json  # noqa: E402
from nsai.resolve import names_of  # noqa: E402

RUNS = 3

# 이 장에서만 쓰는 주문 이력 — 기준 사례(O-17)는 그대로 두고 앞뒤 이력을 더한다
HISTORY = {
    "product": [("P-02", "전원 모듈", 100)],
    "inventory": [("P-02", 400, "PASSED", "2026-12-20T09:00:00")],
    "sales_order": [
        ("O-05", "C-001", "S-01", "P-01", 500, 1, "2026-10-15", "SHIPPED"),
        ("O-09", "C-001", "S-01", "P-02", 200, 1, "2026-11-20", "SHIPPED"),
        ("O-11", "C-002", "S-02", "P-01", 100, 1, "2026-12-10", "SHIPPED"),
        ("O-18", "C-001", "S-01", "P-01", 300, 0, "2026-12-23", "RECEIVED"),
        ("O-19", "C-002", "S-01", "P-01", 150, 1, "2026-12-24", "RECEIVED"),
    ],
}


def history_db(same_day: bool = False) -> Path:
    tmp = Path(tempfile.mkdtemp()) / "amc.db"
    shutil.copy(DEFAULT_DB, tmp)
    c = connect(tmp)
    for table, rows in HISTORY.items():
        for r in rows:
            c.execute(f"INSERT INTO {table} VALUES ({','.join('?' * len(r))})", r)
    if same_day:   # 반례: 두 출고가 같은 날
        c.execute("UPDATE sales_order SET due_date = '2026-11-20' WHERE order_id = 'O-05'")
    c.commit()
    c.close()
    return tmp


def graph_with_dates(con):
    """10장 매핑에 없는 납기(출고일)를 이 장에서만 더한다."""
    g = build_graph(con)
    for oid, due in con.execute("SELECT order_id, due_date FROM sales_order"):
        g.add((iri("order", oid), AMC.dueDate, Literal(due, datatype=XSD.date)))
    return g


def label(g, node) -> str:
    return str(g.value(node, RDFS.label) or node.split("#")[1])


def sid(node) -> str:
    return str(node).split("_", 1)[1]


# ---------------------------------------------------------------- 지칭 표현의 정의
# 현업과 합의한 정의를 관계 경로로 적어 둔다. LLM이 아니라 이 표가 의미를 정한다.
RELATIVE = {
    "지난번": "그 고객이 주문한 출고 완료(SHIPPED) 주문 중 납기가 가장 늦은 주문",
    "쪽 물량": "그 고객이 주문했거나(orderedBy) 그 고객의 사업장으로 가는(shipsTo/siteOf) 접수 주문",
}


@dataclass
class Link:
    target: list[str]                       # 연결된 개체 ID (여럿이면 모호)
    evidence: list[str] = field(default_factory=list)


def link_customer(g, term: str) -> Link:
    hits = [(n, names_of(g, n)[term]) for n in set(g.subjects(RDF.type, None))
            if term in names_of(g, n) and ((n, RDF.type, AMC.Customer) in g or (n, RDF.type, AMC.VIPCustomer) in g)]
    return Link([sid(n) for n, _ in hits], [f"'{term}' = {label(g, n)} {sid(n)}의 {k}" for n, k in hits])


def last_shipped(g, customer) -> Link:
    shipped = [(o, g.value(o, AMC.dueDate).toPython()) for o in g.subjects(AMC.orderedBy, customer)
               if str(g.value(o, AMC.orderStatus)) == "SHIPPED"]
    if not shipped:
        return Link([], [f"{sid(customer)}의 출고 완료 주문 없음"])
    latest = max(d for _, d in shipped)
    orders = sorted(o for o, d in shipped if d == latest)
    products = sorted({sid(g.value(o, AMC.forProduct)) for o in orders})
    ev = [f"{sid(o)} 출고 {latest} → 제품 {sid(g.value(o, AMC.forProduct))}" for o in orders]
    return Link(products, ev)


def related_open_orders(g, customer) -> Link:
    out, ev = [], []
    for o in sorted(g.subjects(AMC.orderStatus, Literal("RECEIVED"))):
        paths = []
        if g.value(o, AMC.orderedBy) == customer:
            paths.append("주문자")
        if g.value(g.value(o, AMC.shipsTo), AMC.siteOf) == customer:
            paths.append(f"배송처 {label(g, g.value(o, AMC.shipsTo))}")
        if paths:
            out.append(sid(o))
            ev.append(f"{sid(o)}: {' + '.join(paths)}")
    return Link(out, ev)


def question(g, kind: str, ids: list[str]) -> str | None:
    if len(ids) < 2:
        return None
    if kind == "product":
        return "어느 제품을 말씀하시나요? " + " / ".join(
            f"{p}({label(g, iri('product', p))})" for p in ids)
    parts = []
    for oid in ids:
        o = iri("order", oid)
        parts.append(f"{oid}(주문자 {label(g, g.value(o, AMC.orderedBy))}, "
                     f"배송처 {label(g, g.value(o, AMC.shipsTo))}, {g.value(o, AMC.quantity)}개, "
                     f"납기 {g.value(o, AMC.dueDate)})")
    return "어느 주문을 말씀하시나요? " + " / ".join(parts)


EXTRACT = """주문 요청에서 개체를 가리키는 표현을 원문 그대로 JSON으로 뽑으세요.
{"customer": 고객 이름, "product": 제품을 가리키는 표현(지칭 표현 포함), "orders": 주문 묶음을 가리키는 표현,
 "quantity": 정수 또는 null}  원문에 없으면 null. 표현을 해석하거나 바꾸지 마세요."""


def ontology_link(g, text: str) -> dict:
    req = chat_json([{"role": "system", "content": EXTRACT}, {"role": "user", "content": text}])
    out = {"request": req}
    cust = link_customer(g, (req.get("customer") or "").strip())
    out["customer"] = cust
    if len(cust.target) != 1:
        out["stop"] = f"고객 식별 실패: {req.get('customer')}"
        return out
    c = iri("customer", cust.target[0])
    prod = req.get("product") or ""
    if "지난번" in prod:
        out["product"] = last_shipped(g, c)
        out["question"] = question(g, "product", out["product"].target)
    if req.get("orders") and "쪽" in req["orders"]:
        out["orders"] = related_open_orders(g, c)
        out["question"] = question(g, "order", out["orders"].target)
    return out


# ---------------------------------------------------------------- LLM 단독 연결과 검증
def history_table(con) -> str:
    lines = ["[고객] C-001 A기업(다른 표기: A사, 주식회사 에이) / C-002 B상사",
             "[사업장] S-01 A기업 평택공장(C-001) / S-02 B상사 본사(C-002)",
             "[제품] P-01 산업용 제어 모듈 / P-02 전원 모듈", "[주문 이력]"]
    for r in con.execute("SELECT order_id, customer_id, ship_to, product_id, quantity, due_date, status "
                         "FROM sales_order ORDER BY due_date"):
        lines.append(f"{r[0]} 주문자={r[1]} 배송처={r[2]} 제품={r[3]} 수량={r[4]} 납기={r[5]} 상태={r[6]}")
    return "\n".join(lines)


LLM_LINK = """당신은 주문 담당 AI입니다. 아래 표만 근거로, 요청이 가리키는 제품 또는 주문을 고르세요.
JSON으로 답하세요: {"product": 제품 ID 또는 null, "orders": [주문 ID 목록], "basis": 근거 한 문장,
"ambiguous": 후보가 여럿이라 확인이 필요하면 true}"""


def llm_link(con, text: str, run: int) -> dict:
    return chat_json([{"role": "system", "content": LLM_LINK + " " * run},
                      {"role": "user", "content": f"{history_table(con)}\n\n요청: {text}"}])


def validate(g, ans: dict, onto: dict) -> list[str]:
    """LLM이 고른 연결을 온톨로지로 검사한다. 빈 목록이면 통과."""
    problems = []
    p = ans.get("product")
    if p:
        node = iri("product", p)
        if (node, RDF.type, AMC.Product) not in g:
            problems.append(f"{p}는 회사 제품이 아님")
        elif "product" in onto and p not in onto["product"].target:
            problems.append(f"'지난번' 정의와 다름: 최근 출고 제품은 {onto['product'].target}")
    for oid in ans.get("orders") or []:
        if (iri("order", oid), RDF.type, AMC.Order) not in g:
            problems.append(f"{oid}는 없는 주문")
    if "orders" in onto:
        got, want = set(ans.get("orders") or []), set(onto["orders"].target)
        if got != want:
            problems.append(f"후보 불일치: 누락 {sorted(want - got)} 초과 {sorted(got - want)}")
    if onto.get("question") and not ans.get("ambiguous"):
        problems.append("후보가 여럿인데 확인 없이 확정")
    return problems


def note(onto: dict, ans: dict) -> str:
    """오류는 아니지만 온톨로지와 결과가 다른 경우."""
    if ans.get("ambiguous") and not onto.get("question"):
        return "참고: 합의된 정의로 확정 가능한데 확인을 요청함"
    return ""


REQUESTS = [
    ("T1", "A사에서 지난번 제품 그대로 200개 다시 보내 달래요."),
    ("T2", "A사 쪽 물량 내일 나갈 수 있어요?"),
]


def run(con, requests, tag=""):
    g = graph_with_dates(con)
    for rid, text in requests:
        print(f"\n[{rid}{tag}] {text}")
        onto = ontology_link(g, text)
        print("  LLM 추출:", onto["request"])
        for k in ("customer", "product", "orders"):
            if k in onto:
                print(f"  온톨로지 {k:8}: {onto[k].target}  근거 {onto[k].evidence}")
        if onto.get("question"):
            print("  확인 질문:", onto["question"])
        for i in range(RUNS):
            ans = llm_link(con, text, i)
            probs = validate(g, ans, onto)
            print(f"  LLM 단독 #{i + 1}: 제품 {ans.get('product')} 주문 {ans.get('orders')} "
                  f"모호 {ans.get('ambiguous')} → {'통과' if not probs else '검출 ' + str(probs)} {note(onto, ans)}")
            print(f"      근거: {str(ans.get('basis'))[:90]}")


# 검증기가 실제로 잘못된 연결을 잡는지 확인하려고 일부러 만든 연결
INJECTED = [
    ("T1", "기준 사례 제품으로 착각", {"product": "P-01", "orders": [], "ambiguous": False}),
    ("T1", "없는 제품", {"product": "P-03", "orders": [], "ambiguous": False}),
    ("T2", "배송처 경로 누락", {"product": None, "orders": ["O-17", "O-18"], "ambiguous": True}),
    ("T2", "할당 완료 주문 포함", {"product": None, "orders": ["O-12", "O-17", "O-18", "O-19"],
                             "ambiguous": True}),
    ("T2", "후보 여럿인데 하나로 확정", {"product": None, "orders": ["O-17", "O-18", "O-19"],
                                 "ambiguous": False}),
]


def injected(con):
    g = graph_with_dates(con)
    texts = dict(REQUESTS)
    ontos = {rid: ontology_link(g, texts[rid]) for rid in texts}
    for rid, name, ans in INJECTED:
        probs = validate(g, ans, ontos[rid])
        print(f"  [{rid}] {name:14} → {'통과' if not probs else '검출 ' + str(probs)}")


def main():
    print("=== 지칭 표현의 정의")
    for k, v in RELATIVE.items():
        print(f"  '{k}': {v}")
    con = connect(history_db())
    print("\n=== 주문 이력")
    print(history_table(con))
    run(con, REQUESTS)
    print("\n=== 반례: O-05의 출고일을 O-09와 같은 날(2026-11-20)로")
    run(connect(history_db(same_day=True)), REQUESTS[:1], tag="'")
    print("\n=== 잘못된 연결 주입 → 온톨로지 검증")
    injected(con)


if __name__ == "__main__":
    main()

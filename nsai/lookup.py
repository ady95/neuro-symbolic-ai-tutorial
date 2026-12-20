"""온톨로지 기반 도구 선택과 정보 조회 (27장).

    질문 유형(정보 요구) → 필요한 속성 → 그 속성을 제공하는 조회 도구
    조회 도구의 대상 → 주문에서 관계 경로를 따라가 찾는다 (LLM이 ID를 채우지 않는다)
    조회 결과 → FOUND · NOT_FOUND · DENIED · ERROR 네 가지를 끝까지 구분한다

'권한이 없어 못 본 것'과 '봤는데 기록이 없는 것'은 다르다.
둘 다 빈 값으로 뭉치면 뒤 단계가 '연체 없음'처럼 가장 편한 쪽으로 해석한다.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from rdflib import RDF, RDFS, Graph, URIRef

from .facts import ApprovalState, OrderFacts, lookup_approval
from .kg import AMC, build_graph, iri

TOOLS_TTL = Path(__file__).resolve().parent.parent / "ontology" / "tools.ttl"


class Found(str, Enum):
    FOUND = "FOUND"            # 조회 성공, 값 있음
    NOT_FOUND = "NOT_FOUND"    # 조회 성공, 기록 없음
    DENIED = "DENIED"          # 권한이 없어 조회하지 않음 — 기록이 있는지도 모른다
    ERROR = "ERROR"            # 조회 시도 중 오류 — 다시 하면 달라질 수 있다


@dataclass
class ToolResult:
    tool: str
    label: str
    status: Found
    targets: list[str] = field(default_factory=list)
    data: dict = field(default_factory=dict)
    reason: str = ""

    def line(self) -> str:
        body = self.data if self.status is Found.FOUND else self.reason
        return f"{self.label}({self.tool}) {self.status.value} {body}"


# ---- 온톨로지 읽기 -------------------------------------------------------------

def load_graph(con: sqlite3.Connection) -> Graph:
    g = build_graph(con)
    g.parse(TOOLS_TTL, format="turtle")
    return g


def _local(node) -> str:
    return str(node).split("#")[1]


def needs(g: Graph) -> dict[str, str]:
    """정보 요구 목록: 이름 → 한글 라벨."""
    return {_local(n): str(g.value(n, RDFS.label))
            for n in sorted(g.subjects(RDF.type, AMC.InformationNeed))}


def tools(g: Graph) -> dict[str, dict]:
    out = {}
    for t in sorted(g.subjects(RDF.type, AMC.LookupTool)):
        out[_local(t)] = {
            "label": str(g.value(t, RDFS.label)),
            "comment": str(g.value(t, RDFS.comment)),
            "about": g.value(t, AMC.aboutClass),
            "path": str(g.value(t, AMC.pathFromOrder)),
            "permission": str(g.value(t, AMC.requiresPermission)),
            "function": str(g.value(t, AMC.implementedBy)),
            "provides": {_local(p) for p in g.objects(t, AMC.provides)},
        }
    return out


def select_tools(g: Graph, need_names: list[str]) -> tuple[list[str], dict[str, str]]:
    """정보 요구 → 필요한 속성 → 도구. 반환: (도구 목록, 속성 → 도구)."""
    reg = tools(g)
    wanted = set()
    for n in need_names:
        wanted |= {_local(p) for p in g.objects(AMC[n], AMC.needs)}
    cover = {}
    for prop in sorted(wanted):
        owner = next((name for name, t in reg.items() if prop in t["provides"]), None)
        cover[prop] = owner
    chosen = sorted({t for t in cover.values() if t})
    return chosen, cover


def targets(g: Graph, order_id: str, tool: str) -> list[str]:
    """주문에서 도구의 관계 경로를 따라가 조회 대상 ID를 찾는다."""
    t = tools(g)[tool]
    order = iri("order", order_id)
    if not t["path"]:
        return [order_id]
    q = f"""PREFIX amc: <{AMC}>
            PREFIX rdfs: <{RDFS}>
            SELECT DISTINCT ?id WHERE {{
              ?o {t['path']} ?x .
              ?x a/rdfs:subClassOf* ?cls ; amc:sourceId ?id .
            }} ORDER BY ?id"""
    return [str(r.id) for r in g.query(q, initBindings={"o": order, "cls": t["about"]})]


# ---- 권한 ---------------------------------------------------------------------

def permission(con, actor: str, perm: str) -> tuple[bool, str]:
    who = con.execute("SELECT name, role FROM app_user WHERE user_id = ?", (actor,)).fetchone()
    if who is None:
        return False, f"알 수 없는 사용자 {actor}"
    ok = con.execute("SELECT 1 FROM role_permission WHERE role = ? AND permission = ?",
                     (who["role"], perm)).fetchone()
    if ok:
        return True, ""
    holders = [r["name"] for r in con.execute(
        "SELECT u.name FROM app_user u JOIN role_permission p ON p.role = u.role "
        "WHERE p.permission = ? ORDER BY u.user_id", (perm,))]
    return False, (f"{who['name']}({who['role']})에게 {perm} 권한 없음 — "
                   f"조회 가능: {'·'.join(holders) or '없음'}")


# ---- 도구 구현 — 대상 ID는 targets()가 준다 ---------------------------------------

def get_order(con, ids, order_id):
    r = con.execute("SELECT quantity, split_allowed, ship_to, due_date FROM sales_order "
                    "WHERE order_id = ?", (ids[0],)).fetchone()
    if r is None:
        return Found.NOT_FOUND, {}, "주문 기록 없음"
    return Found.FOUND, {"quantity": r[0], "split_allowed": bool(r[1]),
                         "ship_to": r[2], "due_date": r[3]}, ""


def get_stock(con, ids, order_id):
    r = con.execute("SELECT i.on_hand, i.quality, p.safety_stock FROM inventory i "
                    "JOIN product p ON p.product_id = i.product_id WHERE i.product_id = ?",
                    (ids[0],)).fetchone()
    if r is None:
        return Found.NOT_FOUND, {}, "재고 기록 없음"
    alloc = con.execute("SELECT COALESCE(SUM(quantity), 0) FROM allocation "
                        "WHERE product_id = ? AND order_id <> ?", (ids[0], order_id)).fetchone()[0]
    return Found.FOUND, {"on_hand": r[0], "quality": r[1], "safety_stock": r[2],
                         "allocated_to_others": alloc}, ""


def get_credit(con, ids, order_id):
    r = con.execute("SELECT overdue_days FROM receivable WHERE customer_id = ?", (ids[0],)).fetchone()
    if r is None:
        return Found.NOT_FOUND, {}, f"{ids[0]}의 채권 기록 없음"
    return Found.FOUND, {"overdue_days": r[0]}, ""


def get_approval(con, ids, order_id):
    s = lookup_approval(con, ids[0])
    if s is ApprovalState.LOOKUP_FAILED:
        return Found.ERROR, {}, "승인 조회 실패"
    if s is ApprovalState.NOT_FOUND:
        return Found.NOT_FOUND, {}, "승인 기록 없음"
    return Found.FOUND, {"approval": s.value}, ""


def get_contract(con, ids, order_id):
    """경로로 찾은 계약 중 주문 제품을 다루고 납기에 유효한 것만."""
    o = con.execute("SELECT product_id, due_date FROM sales_order WHERE order_id = ?",
                    (order_id,)).fetchone()
    marks = ",".join("?" * len(ids))
    rows = con.execute(f"SELECT contract_id, valid_from, valid_to FROM contract "
                       f"WHERE contract_id IN ({marks}) AND product_id = ? "
                       f"AND valid_from <= ? AND ? <= valid_to",
                       (*ids, o[0], o[1], o[1])).fetchall()
    if not rows:
        return Found.NOT_FOUND, {}, f"납기 {o[1]}에 유효한 계약 없음"
    return Found.FOUND, {"contracts": [tuple(r) for r in rows]}, ""


def get_equipment(con, ids, order_id):
    marks = ",".join("?" * len(ids))
    rows = con.execute(f"SELECT equipment_id, units_per_hour, status, available_from FROM equipment "
                       f"WHERE equipment_id IN ({marks}) ORDER BY equipment_id", ids).fetchall()
    return Found.FOUND, {"equipment": [tuple(r) for r in rows]}, ""


FUNCTIONS = {f.__name__: f for f in (get_order, get_stock, get_credit, get_approval,
                                     get_contract, get_equipment)}


def call(con, g: Graph, actor: str, order_id: str, tool: str) -> ToolResult:
    """권한 → 대상 → 조회 순서. 권한이 없으면 데이터에 손대지 않는다 (있는지 없는지도 알리지 않음)."""
    t = tools(g)[tool]
    res = ToolResult(tool, t["label"], Found.ERROR)
    ok, why = permission(con, actor, t["permission"])
    if not ok:
        res.status, res.reason = Found.DENIED, why
        return res
    res.targets = targets(g, order_id, tool)
    if not res.targets:
        res.status, res.reason = Found.NOT_FOUND, f"주문 {order_id}에 연결된 {_local(t['about'])} 없음"
        return res
    try:
        res.status, res.data, res.reason = FUNCTIONS[t["function"]](con, res.targets, order_id)
    except sqlite3.Error as e:
        res.status, res.reason = Found.ERROR, f"조회 오류 {e}"
    return res


def lookup(con, actor: str, order_id: str, need_names: list[str]) -> dict[str, ToolResult]:
    g = load_graph(con)
    chosen, _ = select_tools(g, need_names)
    return {t: call(con, g, actor, order_id, t) for t in chosen}


# ---- 조회 결과 → 판정용 사실 ------------------------------------------------------

NEXT_STEP = {
    Found.NOT_FOUND: "기록 없음 — 원천 부서에 기록 누락인지 확인",
    Found.DENIED: "권한 없음 — 조회 가능한 담당자에게 확인 요청 (기록 유무를 추정하지 않음)",
    Found.ERROR: "조회 오류 — 재조회",
}


def facts_from(results: dict[str, ToolResult], order_id: str, grade: str, name: str,
               customer_id: str, product_id: str) -> OrderFacts:
    """조회 결과로 OrderFacts를 만든다. FOUND가 아닌 값은 '모름'(None·LOOKUP_FAILED)으로 둔다."""
    o, s = results["tool_order"].data, results["tool_stock"].data
    credit, appr = results["tool_credit"], results["tool_approval"]
    approval = {Found.FOUND: lambda: ApprovalState(appr.data.get("approval")),
                Found.NOT_FOUND: lambda: ApprovalState.NOT_FOUND}.get(
        appr.status, lambda: ApprovalState.LOOKUP_FAILED)()
    return OrderFacts(order_id, customer_id, name, grade, product_id, o["quantity"], o["split_allowed"],
                      s["on_hand"], s["allocated_to_others"], s["safety_stock"], s["quality"],
                      credit.data["overdue_days"] if credit.status is Found.FOUND else None,
                      approval, "2026-12-20T09:00:00")


def naive_facts(results: dict[str, ToolResult], order_id: str, grade: str, name: str,
                customer_id: str, product_id: str) -> OrderFacts:
    """흔한 구현: 실패한 조회를 빈 dict로 돌려주고, 꺼낼 때 기본값 0을 쓴다."""
    o, s = results["tool_order"].data, results["tool_stock"].data
    credit = results["tool_credit"].data if results["tool_credit"].status is Found.FOUND else {}
    appr = results["tool_approval"].data
    return OrderFacts(order_id, customer_id, name, grade, product_id, o["quantity"], o["split_allowed"],
                      s["on_hand"], s["allocated_to_others"], s["safety_stock"], s["quality"],
                      credit.get("overdue_days", 0),
                      ApprovalState(appr.get("approval", "NOT_FOUND")), "2026-12-20T09:00:00")

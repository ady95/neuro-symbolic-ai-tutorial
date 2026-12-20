"""객체 화면 — 주문 하나에 연결된 객체·판단 근거·가능한 행동을 한데 모은다 (30장).

연결된 객체는 SQL 조인이 아니라 온톨로지 그래프의 관계를 따라가서 찾는다.
그래서 새 관계(예: 계약)를 매핑표에 추가하면 화면 코드를 고치지 않아도 나타난다.
"""
from __future__ import annotations

from rdflib import RDF, RDFS, Graph
from rdflib.namespace import SKOS

from .actions import action_log, available_actions
from .facts import load_order_facts
from .kg import AMC, build_graph, iri
from .policy import decide


def _label(g: Graph, node) -> str:
    return str(g.value(node, RDFS.label) or g.value(node, AMC.sourceId) or node.split("#")[-1])


def _summary(g: Graph, node) -> dict:
    """개체의 클래스·이름·다른 표기·값 속성."""
    out = {"id": str(g.value(node, AMC.sourceId) or node.split("#")[-1]),
           "class": str(g.value(g.value(node, RDF.type), RDFS.label) or ""),
           "name": str(g.value(node, RDFS.label) or ""),
           "aliases": sorted(str(a) for a in g.objects(node, SKOS.altLabel))}
    props = {}
    for p, o in g.predicate_objects(node):
        if p in (RDF.type, RDFS.label, SKOS.altLabel, AMC.sourceId):
            continue
        if (p, RDF.type, None) in g and not isinstance(o, type(node)):
            v = o.toPython()
            props[str(g.value(p, RDFS.label) or p.split("#")[-1])] = \
                v if isinstance(v, (int, bool)) else str(v)
    out["props"] = props
    return out


def links(g: Graph, node, depth: int = 2, _seen=None) -> list[dict]:
    """개체에서 나가는(→) 관계와 들어오는(←) 관계를 depth 단계까지 따라간다."""
    seen = _seen if _seen is not None else {node}
    out = []
    pairs = [("→", p, o) for p, o in g.predicate_objects(node)] + \
            [("←", p, s) for s, p in g.subject_predicates(node)]
    level = []
    for direction, p, other in pairs:
        if not p.startswith(str(AMC)) or (other, RDF.type, None) not in g or other in seen:
            continue
        seen.add(other)                     # 같은 단계의 이웃을 먼저 모두 표시해 둔다
        level.append((direction, p, other))
    for direction, p, other in sorted(level, key=lambda x: (x[0], str(x[1]))):
        item = {"direction": direction, "relation": str(g.value(p, RDFS.label)), **_summary(g, other)}
        item["children"] = links(g, other, depth - 1, seen) if depth > 1 else []
        out.append(item)
    return out


def order_view(con, order_id: str, actor: str) -> dict:
    g = build_graph(con)
    o = iri("order", order_id)
    d = decide(load_order_facts(con, order_id))
    return {
        "order": _summary(g, o),
        "links": links(g, o),
        "decision": d,
        "actions": available_actions(con, order_id, actor),
        "log": action_log(con, order_id),
    }


def render_text(view: dict) -> str:
    o = view["order"]
    lines = [f"■ 주문 {o['id']}  {o['props']}"]
    lines.append("  연결된 객체")

    def walk(items, indent):
        for x in items:
            alias = f" (다른 표기: {', '.join(x['aliases'])})" if x["aliases"] else ""
            props = f" {x['props']}" if x["props"] else ""
            lines.append(f"{indent}{x['direction']} {x['relation']}: {x['class']} {x['id']} "
                         f"{x['name']}{alias}{props}")
            walk(x.get("children", []), indent + "    ")
    walk(view["links"], "    ")
    lines.append("  판단 근거")
    for line in view["decision"].explain().splitlines():
        lines.append("    " + line)
    lines.append("  가능한 행동")
    for a in view["actions"]:
        state = "가능" if a["enabled"] else "불가 — " + "; ".join(a["blocked_by"])
        lines.append(f"    [{a['label']}] {state}")
    if view["log"]:
        lines.append("  실행 기록")
        for row in view["log"]:
            lines.append(f"    #{row[0]} {row[1]} {row[2]} {row[3]} {row[4]}")
    return "\n".join(lines)

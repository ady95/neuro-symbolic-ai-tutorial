"""온톨로지로 요청 속 표현을 회사의 개체에 연결한다 (10장).

5장의 resolve_order는 고객 이름을 정규식으로 다듬어 비교했다.
여기서는 그래프에 등록된 이름(rdfs:label)·다른 표기(skos:altLabel)·원천 ID만 쓴다.
모르는 표현을 추측으로 맞추지 않고, 어떤 표기가 어떤 개체와 맞았는지 근거를 남긴다.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from rdflib import RDF, RDFS, Graph, URIRef
from rdflib.namespace import SKOS

from .kg import AMC

EXTRACT_PROMPT_V2 = """주문 처리 요청에서 다음 항목을 JSON으로 추출하세요.
- customer: 주문한 고객 이름(원문 그대로)
- ship_to: 배송처·사업장 이름(원문 그대로)
- product: 제품 코드 또는 이름(원문 그대로)
- quantity: 수량(정수, 모르면 null)
- due: 납기 표현(원문 그대로, 모르면 null)
- intent: "조회" 또는 "실행" 중 요청이 원하는 것
- ambiguous: 해석이 모호한 표현 목록(원문 그대로)
추측으로 값을 채우지 말고, 원문에 없으면 null로 두세요."""

# 요청 필드 → (주문에서 따라갈 관계, 설명)
FIELD_PATHS = {
    "customer": (AMC.orderedBy, "주문자"),
    "ship_to": (AMC.shipsTo, "배송처"),
    "product": (AMC.forProduct, "제품"),
}


@dataclass
class Candidate:
    order_id: str
    evidence: list[str] = field(default_factory=list)


# 주문을 식별하려면 이 역할 중 하나는 반드시 있어야 한다 (제품·수량만으로는 식별하지 않는다)
PARTY_FIELDS = ("customer", "ship_to")


@dataclass
class OntologyResolution:
    candidates: list[Candidate]
    unmatched: list[str] = field(default_factory=list)       # 어떤 개체에도 연결되지 않은 표현
    role_conflicts: list[str] = field(default_factory=list)  # 알려진 표현이지만 다른 역할
    reason: str = ""

    @property
    def order_id(self) -> str | None:
        return self.candidates[0].order_id if len(self.candidates) == 1 else None


def _clean(text: str) -> str:
    return " ".join((text or "").split())


def names_of(g: Graph, node: URIRef) -> dict[str, str]:
    """개체가 가진 모든 이름 → 이름의 종류."""
    out = {}
    for o in g.objects(node, AMC.sourceId):
        out[_clean(str(o))] = "원천 ID"
    for o in g.objects(node, RDFS.label):
        out[_clean(str(o))] = "rdfs:label"
    for o in g.objects(node, SKOS.altLabel):
        out[_clean(str(o))] = "skos:altLabel"
    return out


def _owners(g: Graph, term: str) -> list[tuple[URIRef, str]]:
    """표현을 이름으로 가진 개체와 그 클래스 이름."""
    out = []
    for node in set(g.subjects()):
        if term in names_of(g, node):
            cls = g.value(node, RDF.type)
            out.append((node, g.value(cls, RDFS.label) or cls))
    return out


def resolve(g: Graph, req: dict, status: str = "RECEIVED") -> OntologyResolution:
    terms = {k: _clean(req.get(k)) for k in FIELD_PATHS if req.get(k)}
    qty = req.get("quantity")

    unmatched, conflicts = [], []
    for fld, term in terms.items():
        owners = _owners(g, term)
        if not owners:
            unmatched.append(term)
            continue
        expected = g.value(FIELD_PATHS[fld][0], RDFS.range)
        if not any((o, RDF.type, expected) in g or _is_subclass(g, o, expected) for o, _ in owners):
            node, label = owners[0]
            conflicts.append(f"'{term}'은(는) {FIELD_PATHS[fld][1]}가 아니라 "
                             f"{label} {node.split('#')[1]}의 이름")
    if unmatched or conflicts:
        return OntologyResolution([], unmatched, conflicts, "연결할 수 없는 표현이 있음")
    if not any(f in terms for f in PARTY_FIELDS):
        return OntologyResolution([], reason="주문자·배송처가 없어 식별하지 않음 — 확인 질문 필요")

    cands = []
    for order in g.subjects(AMC.orderStatus, None):
        if str(g.value(order, AMC.orderStatus)) != status:
            continue
        if qty is not None and int(g.value(order, AMC.quantity)) != int(qty):
            continue
        evidence, ok = [], True
        for fld, term in terms.items():
            prop, role = FIELD_PATHS[fld]
            target = g.value(order, prop)
            kind = names_of(g, target).get(term)
            if kind is None:
                ok = False
                break
            evidence.append(f"'{term}' = {role} {target.split('#')[1]}의 {kind}")
        if ok:
            cands.append(Candidate(str(g.value(order, AMC.sourceId)), evidence))
    reason = {0: "조건에 맞는 접수 주문 없음", 1: "1건 식별"}.get(len(cands), "후보 여러 건")
    return OntologyResolution(sorted(cands, key=lambda c: c.order_id), reason=reason)


def _is_subclass(g: Graph, node: URIRef, cls: URIRef) -> bool:
    """node의 클래스가 cls의 하위 클래스인가 (VIPCustomer → Customer). 추론은 12장에서."""
    for t in g.objects(node, RDF.type):
        if (t, RDFS.subClassOf, cls) in g:
            return True
    return False


# 개체의 클래스 → 요청에서 맡는 역할
ROLE_OF_CLASS = {AMC.Customer: "customer", AMC.VIPCustomer: "customer",
                 AMC.Site: "ship_to", AMC.Product: "product"}


def mentions(g: Graph, text: str) -> dict[str, tuple[str, URIRef]]:
    """원문에 그대로 등장하는, 회사가 이미 아는 이름을 찾는다 (긴 이름 우선).

    반환: 역할 → (원문 표현, 개체). 같은 역할에 서로 다른 개체가 둘 이상이면 넣지 않는다.
    """
    found: dict[str, set] = {}
    taken: list[tuple[int, int]] = []
    names = []
    for node in set(g.subjects(RDF.type, None)):
        role = next((ROLE_OF_CLASS[t] for t in g.objects(node, RDF.type) if t in ROLE_OF_CLASS), None)
        if role:
            names += [(n, role, node) for n in names_of(g, node) if len(n) >= 2]
    for name, role, node in sorted(names, key=lambda x: -len(x[0])):
        i = text.find(name)
        if i < 0 or any(a <= i < b for a, b in taken):
            continue
        taken.append((i, i + len(name)))
        found.setdefault(role, set()).add((name, node))
    return {r: next(iter(v)) for r, v in found.items() if len({n for _, n in v}) == 1}


def ground(g: Graph, req: dict, text: str) -> tuple[dict, list[str]]:
    """LLM 추출 결과를 온톨로지 사전으로 보정한다.

    - 아는 이름은 온톨로지가 역할을 정한다 (LLM이 넣은 자리는 무시)
    - 모르는 표현은 LLM이 넣은 자리에 그대로 두어 resolve()에서 멈추게 한다
    """
    out, notes = dict(req), []
    known = {}
    for node in set(g.subjects()):
        for n in names_of(g, node):
            known[n] = node
    for fld in FIELD_PATHS:
        term = _clean(out.get(fld))
        if term and term in known:
            out[fld] = None
    for role, (name, node) in mentions(g, text).items():
        if _clean(req.get(role)) != name:
            notes.append(f"'{name}' → {role} ({node.split('#')[1]}, 온톨로지 사전)")
        out[role] = name
    return out, notes


def clarifying_question(g: Graph, res: OntologyResolution) -> str | None:
    """후보가 여럿이면 후보를 구분하는 속성(수량·배송처·납기)을 묻는다."""
    if len(res.candidates) < 2:
        return None
    parts = []
    for c in res.candidates:
        o = URIRef(AMC[f"order_{c.order_id}"])
        site = g.value(g.value(o, AMC.shipsTo), RDFS.label)
        parts.append(f"{c.order_id}({site}, {g.value(o, AMC.quantity)}개)")
    return "어느 주문을 말씀하시나요? " + " / ".join(parts)

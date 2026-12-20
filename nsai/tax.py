"""세무 상담 판정 (32장) — 실습용 가상 규칙이며 실제 세법과 다르다.

상담 정보를 네 가지로 나눈다.
    고객 진술   상담 문장에서 나온 값 (source="진술")
    확인 사실   증빙 문서로 확인된 값 (source="증빙") — 진술과 다르면 증빙을 쓰고 불일치를 기록
    적용 시점   취득일이 속한 규칙 버전 (ontology/tax.ttl의 RuleVersion)
    전문가 검토 ReviewTrigger에 걸리면 답하지 않고 넘긴다

판정 상태
    ANSWER       확인 사실만으로 결론이 정해짐
    CONDITIONAL  결론은 나오지만 진술에 기대고 있음 → 증빙 요청
    ASK          결론을 바꿀 수 있는 정보가 빠짐 → 그 정보만 묻는다
    REVIEW       전문가 검토 대상
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from rdflib import Graph, Literal, Namespace
from rdflib.namespace import XSD

TAX_TTL = Path(__file__).resolve().parent.parent / "ontology" / "tax.ttl"
TAX = Namespace("https://example.org/tax#")
EVIDENCE_REQUEST = "구입 영수증이나 거래명세서를 보내 주세요. 날짜와 금액이 확인되면 답변을 확정하겠습니다."
SLOTS = ("acquired_on", "amount", "use")


def load_tax() -> Graph:
    g = Graph()
    g.parse(TAX_TTL, format="turtle")
    return g


@dataclass
class Fact:
    slot: str
    value: object
    source: str          # "진술" | "증빙"
    doc: str = ""        # 증빙 문서 ID


@dataclass
class Assessment:
    status: str
    rule: str = ""
    conclusion: str = ""
    questions: list[str] = field(default_factory=list)
    basis: list[str] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)


RULES_AT = """
PREFIX tax: <https://example.org/tax#>
SELECT ?r ?limit WHERE {
  ?r a tax:RuleVersion ; tax:validFrom ?f ; tax:validTo ?t ; tax:limit ?limit .
  FILTER (?f <= ?d && ?d <= ?t)
}"""
ALL_RULES = """
PREFIX tax: <https://example.org/tax#>
SELECT ?r ?limit WHERE { ?r a tax:RuleVersion ; tax:limit ?limit . } ORDER BY ?r"""


def rules(g: Graph, on: date | None) -> list[tuple[str, int]]:
    """적용 시점에 맞는 규칙 버전. 날짜를 모르면 등록된 모든 버전이 후보."""
    if on is None:
        rows = g.query(ALL_RULES)
    else:
        rows = g.query(RULES_AT, initBindings={"d": Literal(on.isoformat(), datatype=XSD.date)})
    return [(str(r.r).split("#")[1], int(r.limit)) for r in rows]


def merge(stated: dict, evidence: list[dict]) -> tuple[dict[str, Fact], list[str]]:
    """진술과 증빙을 합친다. 같은 정보가 둘 다 있으면 증빙을 쓰고 차이를 남긴다."""
    facts: dict[str, Fact] = {s: Fact(s, v, "진술") for s, v in stated.items() if v is not None}
    conflicts = []
    for doc in evidence:
        for s in ("acquired_on", "amount"):
            if doc.get(s) is None:
                continue
            old = facts.get(s)
            if old and old.source == "진술" and old.value != doc[s]:
                conflicts.append(f"{s}: 진술 {old.value} ≠ 증빙 {doc[s]} ({doc['doc']}) → 증빙 기준")
            facts[s] = Fact(s, doc[s], "증빙", doc["doc"])
    return facts, conflicts


def outcome(amount: int, limit: int) -> tuple[str, str]:
    """(종류, 설명). 종류가 같으면 결론이 같다."""
    if amount <= limit:
        return "즉시", f"즉시 비용 처리 가능 (취득가 {amount:,}원 ≤ 한도 {limit:,}원)"
    return "분할", f"5년 분할 비용 처리 (취득가 {amount:,}원 > 한도 {limit:,}원)"


def assess(g: Graph, stated: dict, evidence: list[dict] | None = None) -> Assessment:
    facts, conflicts = merge(stated, evidence or [])
    q = {s: str(g.value(TAX[s], TAX.question)) for s in SLOTS}
    need_ev = {s: bool(g.value(TAX[s], TAX.requiresEvidence).toPython()) for s in SLOTS}
    basis = [f"{f.slot}={f.value} ({f.source}{' ' + f.doc if f.doc else ''})" for f in facts.values()]

    # 1. 전문가 검토 조건
    for t in g.subjects(TAX.onSlot, None):
        slot = str(g.value(t, TAX.onSlot)).split("#")[1]
        if slot in facts and str(facts[slot].value) == str(g.value(t, TAX.whenValue)):
            return Assessment("REVIEW", conclusion=str(g.value(t, TAX.reason)), basis=basis, conflicts=conflicts)
    use = facts.get("use")
    if use and use.value == "PERSONAL":
        return Assessment("ANSWER", conclusion="업무용 장비가 아니므로 이 규칙의 대상이 아님",
                          basis=basis, conflicts=conflicts)

    # 2. 빠진 정보 — 결론을 바꿀 수 있는 것만 묻는다
    ask = [q[s] for s in ("amount", "use") if s not in facts]
    on = facts.get("acquired_on")
    cands = rules(g, on.value if on else None)
    if on and not cands:
        return Assessment("REVIEW", conclusion=str(g.value(TAX.review_no_rule, TAX.reason)),
                          basis=basis, conflicts=conflicts)
    if "amount" in facts:
        amount = int(facts["amount"].value)
        kinds = {outcome(amount, lim)[0] for _, lim in cands}
        date_matters = len({outcome(amount, lim)[0] for _, lim in rules(g, None)}) > 1
        if on is None and len(kinds) > 1:
            ask.insert(0, q["acquired_on"])
    if ask:
        return Assessment("ASK", questions=ask, basis=basis, conflicts=conflicts)

    if on:
        rule, limit = cands[0]
        conclusion = outcome(amount, limit)[1]
    else:
        rule = "모든 버전"
        conclusion = outcome(amount, cands[0][1])[1].split(" (")[0] + " (취득일과 관계없이 같은 결론)"
    # 3. 결론을 정한 정보 중 증빙이 필요한데 진술뿐인 것
    decisive = ["amount"] + (["acquired_on"] if date_matters else [])
    weak = [s for s in decisive if need_ev[s] and facts[s].source == "진술"]
    if weak:
        return Assessment("CONDITIONAL", rule, conclusion, [EVIDENCE_REQUEST], basis, conflicts)
    return Assessment("ANSWER", rule, conclusion, [], basis, conflicts)

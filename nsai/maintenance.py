"""지식 유지보수 — 정책 버전 레지스트리, 과거 판정 재현, 변경 영향 분석, 회귀 검사 (38장).

정책이 바뀌어도 두 가지가 유지되어야 한다.
    1. 과거 판정을 당시 정책과 당시 사실로 그대로 재현할 수 있다.
    2. 새 정책이 무엇을 바꾸는지 시행 전에 알 수 있고, 선언한 변경 밖으로 번지지 않는다.

판정 기록(HISTORY)은 합성 자료다.
"""
from __future__ import annotations

import random
from dataclasses import dataclass, replace
from datetime import date, timedelta
from pathlib import Path

from rdflib import Graph, Literal, Namespace, URIRef
from rdflib.namespace import RDF, XSD

from .decision_table import Row, expand
from .facts import ApprovalState, OrderFacts
from .policy import Decision, Verdict, decide

POL = Namespace("https://example.org/policy#")
TTL = Path(__file__).resolve().parent.parent / "ontology" / "policy.ttl"
TODAY = date(2026, 12, 21)


# ---------------------------------------------------------------- 정책 버전 레지스트리
@dataclass(frozen=True)
class PolicyVersion:
    version: str
    valid_from: date
    overdue_limit: int
    source: str
    status: str        # ACTIVE | PROPOSED
    basis: str         # DECISION_DATE | RECEIVED_DATE


def load_registry() -> Graph:
    g = Graph()
    g.parse(TTL)
    return g


def versions(g: Graph, include_proposed: bool = False) -> list[PolicyVersion]:
    q = """SELECT ?id ?from ?lim ?src ?st ?basis WHERE {
             ?v a pol:PolicyVersion ; pol:versionId ?id ; pol:validFrom ?from ;
                pol:overdueLimit ?lim ; pol:source ?src ; pol:status ?st ; pol:dateBasis ?basis }
           ORDER BY ?from"""
    out = [PolicyVersion(str(r.id), r["from"].toPython(), int(r.lim), str(r.src), str(r.st), str(r.basis))
           for r in g.query(q, initNs={"pol": POL})]
    return [v for v in out if include_proposed or v.status == "ACTIVE"]


def add_version(g: Graph, v: PolicyVersion) -> None:
    node = URIRef(POL + "SP-" + v.valid_from.isoformat())
    g.add((node, RDF.type, POL.PolicyVersion))
    g.add((node, POL.versionId, Literal(v.version)))
    g.add((node, POL.validFrom, Literal(v.valid_from, datatype=XSD.date)))
    g.add((node, POL.overdueLimit, Literal(v.overdue_limit)))
    g.add((node, POL.source, Literal(v.source)))
    g.add((node, POL.status, Literal(v.status)))
    g.add((node, POL.dateBasis, Literal(v.basis)))


def _at(vs: list[PolicyVersion], day: date) -> PolicyVersion:
    cands = [v for v in vs if v.valid_from <= day]
    if not cands:
        raise ValueError(f"{day}에 시행 중인 정책 버전이 없습니다")
    return cands[-1]


def policy_for(g: Graph, received: date, decided: date, include_proposed: bool = False) -> PolicyVersion:
    """주문에 적용할 정책 버전. 판정일 기준이 원칙이고, 경과조치가 있는 버전은 접수일을 본다."""
    vs = versions(g, include_proposed)
    v = _at(vs, decided)
    if v.basis == "RECEIVED_DATE" and received < v.valid_from:
        v = _at([x for x in vs if x.valid_from < v.valid_from], received)
    return v


def decide_with(f: OrderFacts, v: PolicyVersion) -> Decision:
    return decide(f, limit=v.overdue_limit, version=v.version)


# ---------------------------------------------------------------- 판정 기록 (합성)
CUSTOMERS = [("C-001", "A기업", "VIP"), ("C-002", "B상사", "STANDARD"), ("C-003", "C정밀", "VIP"),
             ("C-004", "D테크", "STANDARD"), ("C-005", "E산업", "STANDARD"), ("C-006", "F전자", "VIP")]
LAG_UNTIL = date(2026, 12, 3)   # 제5판 반영이 늦어 12-01~12-03에는 시스템이 제4판으로 판정했다


@dataclass(frozen=True)
class Record:
    order_id: str
    received: date
    decided: date
    facts: OrderFacts          # 판정 당시 사실 스냅샷
    version: str               # 시스템이 실제로 쓴 정책 버전
    verdict: Verdict           # 기록된 판정
    current_facts: OrderFacts  # 오늘 DB에서 다시 읽으면 나오는 사실


def _overdue(rng: random.Random) -> int | None:
    r = rng.random()
    if r < 0.45:
        return 0
    if r < 0.60:
        return rng.randint(1, 59)
    if r < 0.82:
        return rng.randint(60, 89)
    if r < 0.95:
        return rng.randint(90, 150)
    return None


def history(n: int = 60, seed: int = 38) -> list[Record]:
    rng = random.Random(seed)
    g = load_registry()
    vs = versions(g)
    start = date(2026, 9, 1)
    span = (date(2026, 12, 20) - start).days
    days = sorted(start + timedelta(days=rng.randint(0, span)) for _ in range(n - 4))
    days += [date(2026, 12, 1), date(2026, 12, 2), date(2026, 12, 2), date(2026, 12, 3)]   # 지연 구간
    days.sort()
    out = []
    for i, decided in enumerate(days, 1):
        cid, name, grade = rng.choice(CUSTOMERS)
        od = _overdue(rng)
        if date(2026, 12, 1) <= decided <= LAG_UNTIL:
            od = rng.randint(60, 89)              # 지연 구간의 사례는 기준 차이가 드러나도록
        appr = ApprovalState.NOT_FOUND
        if od is not None and od >= 60:
            appr = rng.choice([ApprovalState.NOT_FOUND, ApprovalState.NOT_FOUND,
                               ApprovalState.APPROVED, ApprovalState.REQUESTED, ApprovalState.REJECTED])
        qty = rng.choice([100, 200, 300, 500, 800, 1000])
        alloc = rng.choice([0, 100, 200, 300, 400]) if rng.random() < 0.85 else 1500 - 300 - qty + 50
        q = rng.choices(["PASSED", "UNKNOWN", "FAILED"], [0.9, 0.05, 0.05])[0]
        f = OrderFacts(f"H-{i:03d}", cid, name, grade, "P-01", qty, False, 1500, max(0, alloc), 300,
                       q, od, appr, decided.isoformat())
        received = decided - timedelta(days=rng.randint(0, 3))
        used = _at(vs, decided) if decided > LAG_UNTIL else _at(vs, date(2026, 11, 30))
        verdict = decide_with(f, used).verdict
        # 오늘의 사실: 일부는 입금 완료(0일), 나머지는 연체가 그만큼 늘었다
        if od is None:
            cur_od = None
        elif od > 0 and rng.random() < 0.4:
            cur_od = 0
        else:
            cur_od = od + (TODAY - decided).days if od > 0 else 0
        out.append(Record(f.order_id, received, decided, f, used.version, verdict,
                          replace(f, overdue_days=cur_od, checked_at=TODAY.isoformat())))
    return out


# ---------------------------------------------------------------- 재현
def replay(records: list[Record], g: Graph, mode: str) -> list[tuple[Record, Verdict, str]]:
    """mode: recorded(기록된 버전+스냅샷) / by_date(날짜로 고른 버전+스냅샷) /
             current_policy(현행 정책+스냅샷) / current_facts(기록된 버전+오늘 사실)"""
    vs = {v.version: v for v in versions(g, include_proposed=True)}
    current = versions(g)[-1]
    out = []
    for r in records:
        if mode == "recorded":
            v, f = vs[r.version], r.facts
        elif mode == "by_date":
            v, f = policy_for(g, r.received, r.decided), r.facts
        elif mode == "current_policy":
            v, f = current, r.facts
        elif mode == "current_facts":
            v, f = vs[r.version], r.current_facts
        else:
            raise ValueError(mode)
        out.append((r, decide_with(f, v).verdict, v.version))
    return out


# ---------------------------------------------------------------- 영향 분석
def rule_verdicts(d: Decision) -> dict[str, Verdict]:
    return {x.rule: x.verdict for x in d.findings}


def impact(facts: list[OrderFacts], old: PolicyVersion, new: PolicyVersion) -> list[tuple[OrderFacts, Decision, Decision]]:
    """판정이 바뀌는 주문만 돌려준다."""
    out = []
    for f in facts:
        a, b = decide_with(f, old), decide_with(f, new)
        if a.verdict is not b.verdict:
            out.append((f, a, b))
    return out


def needs_head_approval(d: Decision) -> bool:
    return any("예외 승인 요청 생성" in a for a in d.next_actions)


# ---------------------------------------------------------------- 회귀 검사
def declared_change(f: OrderFacts, old: PolicyVersion, new: PolicyVersion) -> bool:
    """개정이 선언한 변경 범위: 연체일이 두 기준 사이에 있는 주문의 R2만 바뀔 수 있다."""
    lo, hi = sorted((old.overdue_limit, new.overdue_limit))
    return f.overdue_days is not None and lo <= f.overdue_days < hi


def unexpected_changes(facts: list[OrderFacts], old: PolicyVersion, new: PolicyVersion) -> list[str]:
    """선언 밖의 변경: R2 밖의 규칙이 바뀌었거나, 범위 밖 주문의 판정이 바뀐 경우."""
    out = []
    for f in facts:
        a, b = decide_with(f, old), decide_with(f, new)
        ra, rb = rule_verdicts(a), rule_verdicts(b)
        for rule in ra:
            if ra[rule] is rb[rule]:
                continue
            if rule != "R2-연체" or not declared_change(f, old, new):
                out.append(f"{f.order_id} {rule} {ra[rule].value}→{rb[rule].value}")
        if a.verdict is not b.verdict and not declared_change(f, old, new):
            out.append(f"{f.order_id} 전체 {a.verdict.value}→{b.verdict.value}")
    return out


def table_rows(base: OrderFacts, v: PolicyVersion) -> list[Row]:
    return expand(base, lambda f: decide_with(f, v))


def pair_violations_param(rows: list[Row], limit: int) -> list[str]:
    """15장 I8을 기준값에 묶지 않고 다시 쓴 것: 연체가 '현행 기준' 미만이면 등급만으로 판정이 달라지지 않는다."""
    out = []
    index = {tuple(r.case.values()): r for r in rows}
    for r in rows:
        if r.case["등급"] != "VIP" or r.facts.overdue_days is None or r.facts.overdue_days >= limit:
            continue
        twin = index[tuple({**r.case, "등급": "일반"}.values())]
        if r.decision.verdict != twin.decision.verdict:
            out.append(f"I8' 연체 {limit}일 미만인데 등급만으로 판정이 달라짐: {r.case}")
    return out


def knowledge_copies(root: Path, needle: str = "90일") -> dict[str, int]:
    """기준값이 글자로 복사된 곳. 레지스트리를 바꿔도 이곳들은 따라 바뀌지 않는다."""
    out = {}
    skip = {"maintenance.py", "test_maintenance.py"}
    for p in sorted(list(root.glob("nsai/*.py")) + list(root.glob("ch*/*.py")) + list(root.glob("tests/*.py"))):
        if p.name in skip or p.parts[-2] == "ch38":
            continue
        n = p.read_text(encoding="utf-8").count(needle)
        if n:
            out[p.relative_to(root).as_posix()] = n
    return out

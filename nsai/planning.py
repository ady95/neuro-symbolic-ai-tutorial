"""부족분 보충 계획과 납기 검증 (28장).

    공정 단계(ontology/process.ttl) — 어떤 단계가 어떤 순서로 필요한가
    자원 후보 — 주문에서 관계 경로를 따라 찾은 설비 (forProduct/^canProduce)
    숫자 — 근무 시간·예외일·소요 시간·입고 마감은 DB 표에서

각 단계를 자원의 근무 시간 안에서만 배치하고, 마지막 단계의 끝을 입고 마감과 비교한다.
계획은 사실이 아니다. 계획이 가능해도 판정(HOLD)은 생산이 실제로 끝날 때까지 바뀌지 않는다.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

from rdflib import RDF, RDFS, Graph

from .facts import load_order_facts
from .kg import AMC, build_graph, iri
from .policy import available_to_ship

PROCESS_TTL = Path(__file__).resolve().parent.parent / "ontology" / "process.ttl"
NOW = datetime(2026, 12, 20, 10, 0)     # 실습 재현용 고정 시각 (nsai/actions.py와 같음)
HORIZON_DAYS = 14                       # 이 기간 안에 근무 시간을 못 찾으면 배치 실패


@dataclass
class Step:
    name: str
    label: str
    resource: str
    ready: datetime          # 앞 단계가 끝나 시작할 수 있게 된 시각
    start: datetime
    end: datetime

    @property
    def wait(self) -> timedelta:
        return self.start - self.ready


@dataclass
class Plan:
    equipment: str | None
    steps: list[Step]
    deadline: datetime
    excluded: str = ""       # 이 자원을 쓸 수 없는 이유

    @property
    def arrival(self) -> datetime | None:
        return self.steps[-1].end if self.steps else None

    @property
    def feasible(self) -> bool:
        return not self.excluded and self.arrival is not None and self.arrival <= self.deadline

    @property
    def slack(self) -> timedelta | None:
        return None if self.arrival is None else self.deadline - self.arrival

    def render(self) -> str:
        if self.excluded:
            return f"  {self.equipment}: 제외 — {self.excluded}"
        lines = [f"  {s.label:14} {s.resource:9} {s.start:%m-%d %H:%M} ~ {s.end:%m-%d %H:%M}"
                 + (f"  (대기 {_hm(s.wait)})" if s.wait else "") for s in self.steps]
        verdict = "가능" if self.feasible else "불가"
        lines.append(f"  도착 {self.arrival:%m-%d %H:%M} / 마감 {self.deadline:%m-%d %H:%M} "
                     f"→ {verdict} (여유 {_hm(self.slack)})")
        return "\n".join(lines)


@dataclass
class PlanResult:
    order_id: str
    shortage: int
    best: Plan | None
    candidates: list[Plan] = field(default_factory=list)
    options: list[str] = field(default_factory=list)   # 불가할 때 사람이 고를 선택지

    @property
    def status(self) -> str:
        return "FEASIBLE" if self.best and self.best.feasible else "INFEASIBLE"


def _hm(td: timedelta) -> str:
    m = int(td.total_seconds() // 60)
    sign = "-" if m < 0 else ""
    m = abs(m)
    return f"{sign}{m // 60}시간" + (f" {m % 60}분" if m % 60 else "")


# ---- 근무 시간 -----------------------------------------------------------------

def window(con, cal_id: str, day: date) -> tuple[datetime, datetime] | None:
    """하루의 근무 시간. 예외일이 있으면 예외일 기준, 달력 ID가 비어 있으면 24시간."""
    start = datetime.combine(day, datetime.min.time())
    if not cal_id:
        return start, start + timedelta(days=1)
    ex = con.execute("SELECT open_time, close_time FROM calendar_exception "
                     "WHERE calendar_id = ? AND date = ?", (cal_id, day.isoformat())).fetchone()
    row = ex or con.execute("SELECT open_time, close_time FROM work_calendar WHERE calendar_id = ?",
                            (cal_id,)).fetchone()
    if row is None or row[0] is None:
        return None
    o, c = (datetime.combine(day, datetime.strptime(t, "%H:%M").time()) for t in row)
    return o, c


def book(con, cal_id: str, ready: datetime, minutes: int) -> tuple[datetime, datetime] | None:
    """ready 이후 근무 시간 안에서 minutes만큼 배치한다. 근무 시간이 끝나면 다음 날 이어서 한다."""
    left, start, day = minutes, None, ready.date()
    for _ in range(HORIZON_DAYS):
        w = window(con, cal_id, day)
        if w and w[1] > ready:
            s = max(ready, w[0])
            start = start or s
            if w[1] - s >= timedelta(minutes=left):
                return start, s + timedelta(minutes=left)
            left -= int((w[1] - s).total_seconds() // 60)
            ready = w[1]
        day += timedelta(days=1)
    return None


# ---- 온톨로지 ------------------------------------------------------------------

def load_graph(con) -> Graph:
    g = build_graph(con)
    g.parse(PROCESS_TTL, format="turtle")
    return g


def steps(g: Graph) -> list[dict]:
    out = []
    for s in g.subjects(RDF.type, AMC.ProcessStep):
        v = lambda p: g.value(s, p)  # noqa: E731
        out.append({"name": str(s).split("#")[1], "label": str(g.value(s, RDFS.label)),
                    "order": int(v(AMC.stepOrder)), "path": str(v(AMC.resourcePath) or ""),
                    "calendar": None if v(AMC.calendarId) is None else str(v(AMC.calendarId)),
                    "rule": str(v(AMC.durationRule)), "key": str(v(AMC.leadTimeKey) or ""),
                    "subject": str(v(AMC.leadTimeSubject) or ""),
                    "subject_path": str(v(AMC.leadTimeSubjectPath) or ""),
                    "only_short": bool(v(AMC.onlyIfShortage).toPython())})
    return sorted(out, key=lambda x: x["order"])


def follow(g: Graph, order_id: str, path: str) -> list[str]:
    q = f"""PREFIX amc: <{AMC}>
            SELECT DISTINCT ?id WHERE {{ ?o {path} ?x . ?x amc:sourceId ?id }} ORDER BY ?id"""
    return [str(r.id) for r in g.query(q, initBindings={"o": iri("order", order_id)})]


# ---- 계획 ---------------------------------------------------------------------

def shortage_of(con, order_id: str) -> int:
    f = load_order_facts(con, order_id)
    return max(0, f.quantity - available_to_ship(f))


def deadline_of(con, order_id: str) -> datetime:
    due, cutoff = con.execute(
        "SELECT o.due_date, r.cutoff_time FROM sales_order o "
        "JOIN site_receiving r ON r.site_id = o.ship_to WHERE o.order_id = ?", (order_id,)).fetchone()
    return datetime.fromisoformat(f"{due}T{cutoff}")


def plan_with(con, g, order_id: str, equipment: str | None, short: int, now: datetime) -> Plan:
    plan = Plan(equipment, [], deadline_of(con, order_id))
    t = now
    for st in steps(g):
        if st["only_short"] and short == 0:
            continue
        if st["rule"] == "RATE":
            rate, status, avail = con.execute(
                "SELECT units_per_hour, status, available_from FROM equipment WHERE equipment_id = ?",
                (equipment,)).fetchone()
            if status == "DOWN":
                plan.excluded = "설비 고장"
                return plan
            ready = max(t, datetime.fromisoformat(avail)) if status == "MAINTENANCE" and avail else t
            minutes, resource, cal = math.ceil(short * 60 / rate), equipment, equipment
        else:
            subject = st["subject"] or follow(g, order_id, st["subject_path"])[0]
            hours = con.execute("SELECT hours FROM lead_time WHERE step = ? AND subject_id = ?",
                                (st["key"], subject)).fetchone()[0]
            ready, minutes = t, int(hours * 60)
            resource, cal = st["calendar"] or "운송", st["calendar"]
        slot = book(con, cal, ready, minutes)
        if slot is None:
            plan.excluded = f"{st['label']}: {HORIZON_DAYS}일 안에 근무 시간 없음"
            return plan
        plan.steps.append(Step(st["name"], st["label"], resource, t, *slot))
        t = slot[1]
    return plan


def plan_order(con, order_id: str, now: datetime = NOW,
               exclude: dict[str, str] | None = None) -> PlanResult:
    """exclude: 설비 ID → 제외 사유 (31장의 품질 이상 설비 등). 후보에는 남기되 계획하지 않는다."""
    exclude = exclude or {}
    g = load_graph(con)
    short = shortage_of(con, order_id)
    if short == 0:
        p = plan_with(con, g, order_id, None, 0, now)
        return PlanResult(order_id, 0, p, [p])
    produce = next(s for s in steps(g) if s["rule"] == "RATE")
    cands = [Plan(eq, [], deadline_of(con, order_id), excluded=exclude[eq]) if eq in exclude
             else plan_with(con, g, order_id, eq, short, now) for eq in follow(g, order_id, produce["path"])]
    usable = [p for p in cands if not p.excluded]
    best = min(usable, key=lambda p: p.arrival) if usable else None
    res = PlanResult(order_id, short, best, cands)
    if not res.best or not res.best.feasible:
        f = load_order_facts(con, order_id)
        if f.split_allowed:
            res.options.append(f"분할 출고: 가용 {available_to_ship(f)}개 먼저, 나머지 {short}개는 계획대로")
        else:
            res.options.append("분할 출고: 불가 — 분할 출고 불가 주문")
        if res.best:
            res.options.append(f"납기 협의: 예상 도착 {res.best.arrival:%Y-%m-%d %H:%M} 기준 (영업 담당 결정)")
        res.options.append("보류 유지: 판정 HOLD 그대로")
    return res

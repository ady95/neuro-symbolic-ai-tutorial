"""행동: 추가 생산 요청 (29장).

28장의 계획을 실제 요청으로 옮긴다. 행동 계약은 다음과 같다.

    입력      주문, 실행자, 사용자가 화면에서 본 계획(수량·설비·도착 예정)
    권한      REQUEST_PRODUCTION
    사전조건  부족 있음 · 최신 계획 가능 · 진행 중인 생산 요청 없음 · 화면의 계획 = 최신 계획
    효과      production_request에 REQUESTED 1건
    사후조건  이 주문의 REQUESTED 요청이 정확히 1건이고 수량 = 최신 부족 수량
    멱등 키   REQUEST_PRODUCTION:{주문}

사전조건은 화면을 연 시점이 아니라 실행 시점에, 기록과 같은 잠금 안에서 다시 계산한다.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Callable

from .actions import ActionResult, Condition, _done_before, _log, has_permission
from .planning import NOW, PlanResult, plan_order

PRODUCE = "추가 생산 요청"


@dataclass(frozen=True)
class PlanBasis:
    """사용자가 요청 버튼을 누를 때 보고 있던 계획."""
    quantity: int
    equipment: str | None
    arrival: str            # 'YYYY-MM-DD HH:MM'

    def text(self) -> str:
        return f"부족 {self.quantity}개, {self.equipment}, 도착 {self.arrival}"


def basis_of(r: PlanResult) -> PlanBasis:
    p = r.best
    return PlanBasis(r.shortage, p.equipment if p else None,
                     f"{p.arrival:%Y-%m-%d %H:%M}" if p and p.arrival else "")


def production_conditions(con, order_id: str, actor: str, seen: PlanBasis | None = None,
                          now: datetime = NOW) -> tuple[list[Condition], PlanResult]:
    r = plan_order(con, order_id, now)                       # 실행 시점의 최신 계획
    latest = basis_of(r)
    p = r.best
    if r.shortage == 0:
        plan_cond = Condition("계획 가능", False, "부족 없음 — 생산 요청 불필요")
    elif p is None:
        plan_cond = Condition("계획 가능", False, "사용할 수 있는 설비 없음")
    else:
        plan_cond = Condition("계획 가능", p.feasible,
                              f"{p.equipment}, 도착 {latest.arrival}, 마감 {p.deadline:%Y-%m-%d %H:%M}")
    open_req = con.execute("SELECT request_id FROM production_request "
                           "WHERE order_id = ? AND status = 'REQUESTED'", (order_id,)).fetchone()
    conds = [
        has_permission(con, actor, "REQUEST_PRODUCTION"),
        Condition("부족 있음", r.shortage > 0, f"최신 부족 {r.shortage}개"),
        plan_cond,
        Condition("진행 중 요청 없음", open_req is None,
                  "없음" if open_req is None else f"{open_req[0]}이(가) 이미 진행 중"),
    ]
    if seen is not None:
        diff = [f"{k} {a}→{b}" for k, a, b in (("수량", seen.quantity, latest.quantity),
                                              ("설비", seen.equipment, latest.equipment),
                                              ("도착", seen.arrival, latest.arrival)) if a != b]
        conds.append(Condition("화면의 계획과 일치", not diff,
                               "일치" if not diff else "계획 이후 변경: " + ", ".join(diff)))
    return conds, r


def request_production(con, order_id: str, actor: str, seen: PlanBasis | None = None, *,
                       lock: bool = True, between: Callable[[], None] | None = None,
                       now: datetime = NOW) -> ActionResult:
    """lock=False와 between은 경쟁 상태를 재현하는 실습용이다. 실제로는 항상 lock=True."""
    key = f"REQUEST_PRODUCTION:{order_id}"
    if con.in_transaction:
        con.commit()
    if lock:
        con.execute("BEGIN IMMEDIATE")         # 검사부터 기록까지 다른 쓰기를 막는다
    try:
        prev = _done_before(con, key)
        if prev:
            _log(con, actor, PRODUCE, order_id, None, "DUPLICATE", "이미 처리된 요청")
            con.commit()
            return ActionResult(PRODUCE, order_id, actor, "DUPLICATE", detail=f"이전 처리 결과: {prev[0]}")
        conds, r = production_conditions(con, order_id, actor, seen, now)
        if between:
            between()                          # 실습: 검사와 기록 사이에 다른 요청이 끼어드는 지점
        if not all(c.ok for c in conds):
            reason = "; ".join(c.detail for c in conds if not c.ok)
            _log(con, actor, PRODUCE, order_id, key, "BLOCKED", reason)
            con.commit()
            return ActionResult(PRODUCE, order_id, actor, "BLOCKED", conds, reason)
        n = con.execute("SELECT COUNT(*) FROM production_request").fetchone()[0] + 1
        rid = f"PR-{n:03d}"
        b = basis_of(r)
        con.execute("INSERT INTO production_request VALUES (?,?,?,?,?,?, 'REQUESTED', ?)",
                    (rid, order_id, con.execute("SELECT product_id FROM sales_order WHERE order_id = ?",
                                                (order_id,)).fetchone()[0],
                     b.quantity, b.equipment, b.arrival, actor))
        _log(con, actor, PRODUCE, order_id, key, "DONE", f"{rid} 생성 ({b.text()})")
        con.commit()
    except Exception:
        con.rollback()
        raise
    # 사후조건 — 기록을 다시 읽어 기대와 비교한다
    rows = con.execute("SELECT request_id, quantity FROM production_request "
                       "WHERE order_id = ? AND status = 'REQUESTED'", (order_id,)).fetchall()
    post_ok = len(rows) == 1 and rows[0][1] == b.quantity
    post = Condition("사후조건", post_ok,
                     f"진행 중 요청 {len(rows)}건: " + ", ".join(f"{x[0]}({x[1]}개)" for x in rows))
    outcome = "DONE" if post_ok else "VIOLATION"
    return ActionResult(PRODUCE, order_id, actor, outcome, conds + [post], f"{rid} 생성")

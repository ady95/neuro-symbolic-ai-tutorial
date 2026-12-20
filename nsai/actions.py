"""행동(Action) — 판단을 상태 변경으로 옮기는 유일한 통로 (29·30장).

모든 행동은 같은 형식을 따른다.
    1. 권한 확인          — 누가 이 행동을 할 수 있는가
    2. 최신 상태 재조회    — 화면을 본 시점이 아니라 실행 시점의 사실로
    3. 사전조건 검사       — 행동마다 정의한 조건을 하나씩 확인
    4. 중복 확인          — 같은 멱등 키로 이미 처리했으면 결과만 돌려줌
    5. 상태 변경 + 기록    — 한 트랜잭션으로
    6. 사후조건 확인       — 바뀐 상태를 다시 읽어 기대와 비교
LLM은 이 함수를 '호출 제안'할 수 있을 뿐, 조건을 건너뛸 수 없다.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field

from .facts import ApprovalState, load_order_facts
from .policy import EXCEPTION_APPROVER, EXCEPTION_GRADE, OVERDUE_LIMIT_DAYS, Verdict, decide

NOW = "2026-12-20T10:00:00"  # 실습 재현을 위한 고정 시각. 실제 시스템에서는 datetime.now()


@dataclass
class Condition:
    name: str
    ok: bool
    detail: str


@dataclass
class ActionResult:
    action: str
    order_id: str
    actor: str
    outcome: str                          # DONE | BLOCKED | DUPLICATE
    conditions: list[Condition] = field(default_factory=list)
    detail: str = ""

    def explain(self) -> str:
        lines = [f"[{self.outcome}] {self.action} 주문={self.order_id} 실행자={self.actor}"]
        for c in self.conditions:
            lines.append(f"  {'OK  ' if c.ok else '불가'} {c.name}: {c.detail}")
        if self.detail:
            lines.append(f"  → {self.detail}")
        return "\n".join(lines)


# ---- 공통 조건 ---------------------------------------------------------------

def has_permission(con, actor: str, permission: str) -> Condition:
    row = con.execute(
        "SELECT u.name, u.role FROM app_user u JOIN role_permission p ON p.role = u.role "
        "WHERE u.user_id = ? AND p.permission = ?", (actor, permission)).fetchone()
    if row:
        return Condition("권한", True, f"{row[0]}({row[1]})에게 {permission} 권한 있음")
    who = con.execute("SELECT name, role FROM app_user WHERE user_id = ?", (actor,)).fetchone()
    name = f"{who[0]}({who[1]})" if who else f"알 수 없는 사용자 {actor}"
    return Condition("권한", False, f"{name}에게 {permission} 권한 없음")


def _log(con, actor, action, order_id, key, outcome, detail):
    con.execute("INSERT INTO action_log (at, actor, action, order_id, idempotency_key, outcome, detail) "
                "VALUES (?,?,?,?,?,?,?)", (NOW, actor, action, order_id, key, outcome, detail))


def _done_before(con, key: str):
    return con.execute("SELECT detail FROM action_log WHERE idempotency_key = ? AND outcome = 'DONE'",
                       (key,)).fetchone()


# ---- 행동 1: 연체 예외 승인 요청 ----------------------------------------------

REQUEST = "연체 예외 승인 요청"


def request_conditions(con, order_id: str, actor: str) -> list[Condition]:
    f = load_order_facts(con, order_id)          # 실행 시점의 최신 사실
    state_msg = {
        ApprovalState.NOT_FOUND: (True, "승인 기록 없음 — 요청 가능"),
        ApprovalState.REQUESTED: (False, "이미 요청되어 결과 대기 중 (중복 요청 금지)"),
        ApprovalState.APPROVED: (False, "이미 승인됨 — 요청 불필요"),
        ApprovalState.REJECTED: (False, "이미 거절됨 — 재요청은 별도 절차"),
        ApprovalState.LOOKUP_FAILED: (False, "승인 조회 실패 — 먼저 재조회"),
        ApprovalState.CONFLICT: (False, "승인 기록 충돌 — 정정 후 진행"),
    }[f.approval]
    return [
        has_permission(con, actor, "REQUEST_APPROVAL"),
        Condition("승인 필요",
                  f.overdue_days is not None and f.overdue_days >= OVERDUE_LIMIT_DAYS,
                  f"연체 {f.overdue_days}일 (기준 {OVERDUE_LIMIT_DAYS}일)" if f.overdue_days is not None
                  else "연체 정보 없음 — 먼저 여신 확인"),
        Condition("예외 대상 등급", f.customer_grade == EXCEPTION_GRADE, f"고객 등급 {f.customer_grade}"),
        Condition("승인 상태", *state_msg),
    ]


def request_overdue_exception(con: sqlite3.Connection, order_id: str, actor: str) -> ActionResult:
    key = f"REQUEST_OVERDUE_EXCEPTION:{order_id}"
    prev = _done_before(con, key)
    if prev:                                     # 같은 요청의 재시도 → 새로 만들지 않음
        _log(con, actor, REQUEST, order_id, None, "DUPLICATE", "이미 처리된 요청")
        con.commit()
        return ActionResult(REQUEST, order_id, actor, "DUPLICATE", detail=f"이전 처리 결과: {prev[0]}")
    conds = request_conditions(con, order_id, actor)
    if not all(c.ok for c in conds):
        reason = "; ".join(c.detail for c in conds if not c.ok)
        _log(con, actor, REQUEST, order_id, key, "BLOCKED", reason)
        con.commit()
        return ActionResult(REQUEST, order_id, actor, "BLOCKED", conds, reason)
    n = con.execute("SELECT COUNT(*) FROM approval").fetchone()[0] + 1
    approval_id = f"AP-{n:03d}"
    with con:                                    # 상태 변경과 기록을 한 트랜잭션으로
        con.execute("INSERT INTO approval VALUES (?, ?, 'OVERDUE_EXCEPTION', 'REQUESTED', ?)",
                    (approval_id, order_id, EXCEPTION_APPROVER))
        _log(con, actor, REQUEST, order_id, key, "DONE", f"{approval_id} 생성")
    after = load_order_facts(con, order_id).approval   # 사후조건
    post = Condition("사후조건", after is ApprovalState.REQUESTED, f"승인 상태 {after.value}")
    return ActionResult(REQUEST, order_id, actor, "DONE", conds + [post], f"{approval_id} 생성")


# ---- 행동 2: 승인 -------------------------------------------------------------

APPROVE = "연체 예외 승인"


def approve_conditions(con, order_id: str, actor: str) -> list[Condition]:
    f = load_order_facts(con, order_id)
    return [has_permission(con, actor, "APPROVE"),
            Condition("승인 상태", f.approval is ApprovalState.REQUESTED,
                      f"현재 {f.approval.value} (REQUESTED여야 함)")]


def approve_overdue_exception(con, order_id: str, actor: str) -> ActionResult:
    conds = approve_conditions(con, order_id, actor)
    if not all(c.ok for c in conds):
        reason = "; ".join(c.detail for c in conds if not c.ok)
        _log(con, actor, APPROVE, order_id, None, "BLOCKED", reason)
        con.commit()
        return ActionResult(APPROVE, order_id, actor, "BLOCKED", conds, reason)
    with con:
        con.execute("UPDATE approval SET status = 'APPROVED' WHERE order_id = ? AND status = 'REQUESTED'",
                    (order_id,))
        _log(con, actor, APPROVE, order_id, f"APPROVE:{order_id}", "DONE", "승인 완료")
    return ActionResult(APPROVE, order_id, actor, "DONE", conds, "승인 완료")


# ---- 행동 3: 출고 -------------------------------------------------------------

SHIP = "출고"


def ship_conditions(con, order_id: str, actor: str) -> list[Condition]:
    d = decide(load_order_facts(con, order_id))
    holds = [f"{x.rule} {x.verdict.value}" for x in d.findings if x.verdict is not Verdict.ALLOW]
    return [has_permission(con, actor, "SHIP"),
            Condition("출고 판정", d.verdict is Verdict.ALLOW,
                      "ALLOW" if not holds else f"{d.verdict.value} ({', '.join(holds)})")]


def ship(con, order_id: str, actor: str) -> ActionResult:
    conds = ship_conditions(con, order_id, actor)
    if not all(c.ok for c in conds):
        reason = "; ".join(c.detail for c in conds if not c.ok)
        _log(con, actor, SHIP, order_id, None, "BLOCKED", reason)
        con.commit()
        return ActionResult(SHIP, order_id, actor, "BLOCKED", conds, reason)
    with con:
        con.execute("UPDATE sales_order SET status = 'SHIPPED' WHERE order_id = ?", (order_id,))
        _log(con, actor, SHIP, order_id, f"SHIP:{order_id}", "DONE", "출고 처리")
    return ActionResult(SHIP, order_id, actor, "DONE", conds, "출고 처리")


ACTIONS = {
    "request": (REQUEST, request_conditions, request_overdue_exception),
    "approve": (APPROVE, approve_conditions, approve_overdue_exception),
    "ship": (SHIP, ship_conditions, ship),
}


def available_actions(con, order_id: str, actor: str) -> list[dict]:
    """화면에 보일 행동 목록 — 실행하지 않고 조건만 평가한다."""
    out = []
    for code, (label, conds_fn, _) in ACTIONS.items():
        conds = conds_fn(con, order_id, actor)
        out.append({"code": code, "label": label, "enabled": all(c.ok for c in conds),
                    "blocked_by": [c.detail for c in conds if not c.ok]})
    return out


def run_action(con, code: str, order_id: str, actor: str) -> ActionResult:
    return ACTIONS[code][2](con, order_id, actor)


def action_log(con, order_id: str) -> list[tuple]:
    return con.execute("SELECT log_id, actor, action, outcome, detail FROM action_log "
                       "WHERE order_id = ? ORDER BY log_id", (order_id,)).fetchall()

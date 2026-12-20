"""주문 판단에 필요한 사실(facts)을 DB에서 모은다.

LLM도 규칙도 이 구조를 통해서만 사실을 받는다. 값이 '없음'인지
'조회 실패'인지 구분하기 위해 승인 상태를 문자열 대신 열거형으로 둔다.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, replace
from enum import Enum
from pathlib import Path

DEFAULT_DB = Path(__file__).resolve().parent.parent / "data" / "amc.db"


class ApprovalState(str, Enum):
    APPROVED = "APPROVED"            # 유효한 승인 있음
    REJECTED = "REJECTED"            # 명시적 거절
    NOT_FOUND = "NOT_FOUND"          # 조회 성공, 기록 없음
    REQUESTED = "REQUESTED"          # 요청 후 대기 중
    LOOKUP_FAILED = "LOOKUP_FAILED"  # 조회 자체가 실패 — 없음과 다르다
    CONFLICT = "CONFLICT"            # 승인과 거절 기록이 함께 있음 — 어느 쪽도 믿을 수 없다


@dataclass(frozen=True)
class OrderFacts:
    order_id: str
    customer_id: str
    customer_name: str
    customer_grade: str
    product_id: str
    quantity: int
    split_allowed: bool
    on_hand: int
    allocated_to_others: int
    safety_stock: int
    stock_quality: str
    overdue_days: int | None   # None = 연체 기록 없음(모름). 0으로 채우지 않는다 (14장)
    approval: ApprovalState
    checked_at: str

    def with_changes(self, **kw) -> "OrderFacts":
        """반례 실험용: 조건 하나만 바꾼 복사본을 만든다."""
        return replace(self, **kw)


def connect(db_path: Path | str = DEFAULT_DB) -> sqlite3.Connection:
    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    return con


def load_order_facts(con: sqlite3.Connection, order_id: str) -> OrderFacts:
    o = con.execute(
        """SELECT o.order_id, o.customer_id, c.name, c.grade, o.product_id,
                  o.quantity, o.split_allowed, p.safety_stock,
                  i.on_hand, i.quality, i.checked_at
           FROM sales_order o
           JOIN customer c  ON c.customer_id = o.customer_id
           JOIN product p   ON p.product_id  = o.product_id
           JOIN inventory i ON i.product_id  = o.product_id
           WHERE o.order_id = ?""",
        (order_id,),
    ).fetchone()
    if o is None:
        raise KeyError(f"주문을 찾을 수 없습니다: {order_id}")

    allocated = con.execute(
        "SELECT COALESCE(SUM(quantity), 0) FROM allocation "
        "WHERE product_id = ? AND order_id <> ?",
        (o["product_id"], order_id),
    ).fetchone()[0]

    overdue = con.execute(
        "SELECT overdue_days FROM receivable WHERE customer_id = ?",
        (o["customer_id"],),
    ).fetchone()

    return OrderFacts(
        order_id=o["order_id"],
        customer_id=o["customer_id"],
        customer_name=o["name"],
        customer_grade=o["grade"],
        product_id=o["product_id"],
        quantity=o["quantity"],
        split_allowed=bool(o["split_allowed"]),
        on_hand=o["on_hand"],
        allocated_to_others=allocated,
        safety_stock=o["safety_stock"],
        stock_quality=o["quality"],
        overdue_days=overdue["overdue_days"] if overdue else None,
        approval=lookup_approval(con, order_id),
        checked_at=o["checked_at"],
    )


def lookup_approval(con: sqlite3.Connection, order_id: str) -> ApprovalState:
    """연체 예외 승인 상태를 조회한다.

    - 조회 중 예외가 나면 '없음'이 아니라 '조회 실패'
    - 최종 상태(승인·거절)가 서로 다르게 기록되어 있으면 '충돌' (15장)
    """
    try:
        statuses = {r["status"] for r in con.execute(
            "SELECT status FROM approval WHERE order_id = ? AND kind = 'OVERDUE_EXCEPTION'",
            (order_id,),
        )}
    except sqlite3.Error:
        return ApprovalState.LOOKUP_FAILED
    if not statuses:
        return ApprovalState.NOT_FOUND
    final = statuses & {"APPROVED", "REJECTED"}
    if len(final) == 2:
        return ApprovalState.CONFLICT
    if final:
        return ApprovalState(final.pop())
    return ApprovalState.REQUESTED

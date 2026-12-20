"""AI Manufacturing Corp. 합성 데이터베이스를 만든다.

기준 사례: A기업(C-001)이 제품 P-01을 1,000개 긴급 주문(O-17).
모든 장이 같은 숫자를 쓰므로, 값을 바꾸면 책 본문도 함께 고쳐야 한다.

사용:
    python data/build_db.py            # data/amc.db 생성(덮어쓰기)
    python data/build_db.py out.db     # 다른 경로에 생성
"""
import sqlite3
import sys
from pathlib import Path

SCHEMA = """
CREATE TABLE customer (
    customer_id   TEXT PRIMARY KEY,
    name          TEXT NOT NULL,
    grade         TEXT NOT NULL          -- 'VIP' | 'STANDARD'
);
CREATE TABLE product (
    product_id    TEXT PRIMARY KEY,
    name          TEXT NOT NULL,
    safety_stock  INTEGER NOT NULL       -- 출고 뒤 남겨야 하는 최소 수량
);
CREATE TABLE inventory (
    product_id    TEXT PRIMARY KEY REFERENCES product,
    on_hand       INTEGER NOT NULL,      -- 물리 재고
    quality       TEXT NOT NULL,         -- 'PASSED' | 'FAILED' | 'UNKNOWN'
    checked_at    TEXT NOT NULL          -- 재고 조회 시각
);
CREATE TABLE sales_order (
    order_id      TEXT PRIMARY KEY,
    customer_id   TEXT NOT NULL REFERENCES customer,   -- 주문자
    ship_to       TEXT NOT NULL,                       -- 배송처
    product_id    TEXT NOT NULL REFERENCES product,
    quantity      INTEGER NOT NULL,
    split_allowed INTEGER NOT NULL,      -- 0: 분할 출고 불가
    due_date      TEXT NOT NULL,
    status        TEXT NOT NULL          -- 'RECEIVED' | 'ALLOCATED' | 'SHIPPED'
);
CREATE TABLE allocation (                -- 다른 주문에 이미 배정한 재고
    order_id      TEXT NOT NULL REFERENCES sales_order,
    product_id    TEXT NOT NULL REFERENCES product,
    quantity      INTEGER NOT NULL
);
CREATE TABLE receivable (                -- 채권(연체)
    customer_id   TEXT PRIMARY KEY REFERENCES customer,
    overdue_days  INTEGER NOT NULL
);
CREATE TABLE approval (                  -- 연체 예외 승인 기록
    approval_id   TEXT PRIMARY KEY,
    order_id      TEXT NOT NULL REFERENCES sales_order,
    kind          TEXT NOT NULL,         -- 'OVERDUE_EXCEPTION'
    status        TEXT NOT NULL,         -- 'APPROVED' | 'REJECTED' | 'REQUESTED'
    approver_role TEXT NOT NULL
);
"""

ROWS = {
    "customer": [
        ("C-001", "A기업", "VIP"),
        ("C-002", "B상사", "STANDARD"),
    ],
    "product": [
        ("P-01", "산업용 제어 모듈", 300),
    ],
    "inventory": [
        ("P-01", 1500, "PASSED", "2026-12-20T09:00:00"),
    ],
    "sales_order": [
        ("O-17", "C-001", "A기업 평택공장", "P-01", 1000, 0, "2026-12-21", "RECEIVED"),
        ("O-12", "C-002", "B상사 본사", "P-01", 300, 1, "2026-12-22", "ALLOCATED"),
    ],
    "allocation": [
        ("O-12", "P-01", 300),
    ],
    "receivable": [
        ("C-001", 120),
        ("C-002", 0),
    ],
    "approval": [],   # 기준 사례: O-17에 대한 승인 기록 없음
}


def build(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    con = sqlite3.connect(path)
    con.executescript(SCHEMA)
    for table, rows in ROWS.items():
        for row in rows:
            marks = ",".join("?" * len(row))
            con.execute(f"INSERT INTO {table} VALUES ({marks})", row)
    con.commit()
    con.close()
    return path


if __name__ == "__main__":
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).with_name("amc.db")
    print("created:", build(out))

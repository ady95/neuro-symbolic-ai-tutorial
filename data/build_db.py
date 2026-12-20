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
CREATE TABLE site (                      -- 배송처(고객의 사업장)
    site_id       TEXT PRIMARY KEY,
    customer_id   TEXT NOT NULL REFERENCES customer,
    name          TEXT NOT NULL
);
CREATE TABLE alias (                     -- 다른 표기(CRM·ERP에서 수집)
    entity_type   TEXT NOT NULL,         -- 'customer' | 'product' | 'site'
    entity_id     TEXT NOT NULL,
    alias         TEXT NOT NULL,
    source        TEXT NOT NULL
);
CREATE TABLE contract (                  -- 공급 계약
    contract_id   TEXT PRIMARY KEY,
    customer_id   TEXT NOT NULL REFERENCES customer,
    product_id    TEXT NOT NULL REFERENCES product,
    valid_from    TEXT NOT NULL,
    valid_to      TEXT NOT NULL
);
CREATE TABLE equipment (                 -- 생산설비
    equipment_id  TEXT PRIMARY KEY,
    name          TEXT NOT NULL,
    product_id    TEXT NOT NULL REFERENCES product,   -- 생산 가능 제품
    units_per_hour INTEGER NOT NULL,
    status        TEXT NOT NULL,         -- 'RUNNING' | 'MAINTENANCE'
    available_from TEXT NOT NULL         -- 정비 종료 등으로 사용 가능해지는 시각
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
    ship_to       TEXT NOT NULL REFERENCES site,       -- 배송처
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
CREATE TABLE app_user (                 -- 시스템 사용자 (30장)
    user_id       TEXT PRIMARY KEY,
    name          TEXT NOT NULL,
    role          TEXT NOT NULL
);
CREATE TABLE role_permission (
    role          TEXT NOT NULL,
    permission    TEXT NOT NULL          -- 'VIEW' | 'VIEW_CREDIT' | 'VIEW_CONTRACT' | 'VIEW_PRODUCTION' | 'REQUEST_PRODUCTION' | 'REQUEST_APPROVAL' | 'APPROVE' | 'SHIP'
);
CREATE TABLE action_log (                -- 행동 실행 기록 (감사·중복 방지)
    log_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    at            TEXT NOT NULL,
    actor         TEXT NOT NULL,
    action        TEXT NOT NULL,
    order_id      TEXT NOT NULL,
    idempotency_key TEXT,
    outcome       TEXT NOT NULL,         -- 'DONE' | 'BLOCKED' | 'DUPLICATE'
    detail        TEXT NOT NULL
);
CREATE TABLE approval (                  -- 연체 예외 승인 기록
    approval_id   TEXT PRIMARY KEY,
    order_id      TEXT NOT NULL REFERENCES sales_order,
    kind          TEXT NOT NULL,         -- 'OVERDUE_EXCEPTION'
    status        TEXT NOT NULL,         -- 'APPROVED' | 'REJECTED' | 'REQUESTED'
    approver_role TEXT NOT NULL
);
CREATE TABLE work_calendar (            -- 자원별 근무 시간 (28장). 설비는 설비 ID, 그 밖은 부서 ID
    calendar_id   TEXT PRIMARY KEY,
    open_time     TEXT NOT NULL,         -- 'HH:MM'
    close_time    TEXT NOT NULL
);
CREATE TABLE calendar_exception (       -- 특정 날짜의 근무 시간 변경 (점검·휴무)
    calendar_id   TEXT NOT NULL,
    date          TEXT NOT NULL,
    open_time     TEXT,                  -- NULL이면 하루 종일 닫힘
    close_time    TEXT
);
CREATE TABLE lead_time (                -- 공정 단계의 소요 시간 (28장)
    step          TEXT NOT NULL,         -- 'INSPECTION' | 'SHIP_PREP' | 'TRANSPORT'
    subject_id    TEXT NOT NULL,         -- 제품·부서·배송처 ID
    hours         REAL NOT NULL
);
CREATE TABLE production_request (       -- 추가 생산 요청 (29장)
    request_id    TEXT PRIMARY KEY,
    order_id      TEXT NOT NULL REFERENCES sales_order,
    product_id    TEXT NOT NULL REFERENCES product,
    quantity      INTEGER NOT NULL,
    equipment_id  TEXT NOT NULL REFERENCES equipment,
    planned_arrival TEXT NOT NULL,
    status        TEXT NOT NULL,         -- 'REQUESTED' | 'CANCELLED' | 'DONE'
    requested_by  TEXT NOT NULL
);
CREATE TABLE site_receiving (           -- 배송처 입고 마감 시각 (28장)
    site_id       TEXT PRIMARY KEY REFERENCES site,
    cutoff_time   TEXT NOT NULL
);
"""

ROWS = {
    "customer": [
        ("C-001", "A기업", "VIP"),
        ("C-002", "B상사", "STANDARD"),
    ],
    "site": [
        ("S-01", "C-001", "A기업 평택공장"),
        ("S-02", "C-002", "B상사 본사"),
    ],
    "alias": [
        ("customer", "C-001", "A사", "CRM"),
        ("customer", "C-001", "주식회사 에이", "CRM"),
        ("product", "P-01", "제어 모듈", "ERP"),
        ("site", "S-01", "평택공장", "ERP"),
    ],
    "contract": [
        ("CT-2026-A", "C-001", "P-01", "2026-01-01", "2026-12-31"),
    ],
    "equipment": [
        ("EQ-01", "1라인 조립기", "P-01", 50, "MAINTENANCE", "2026-12-20T18:00:00"),
    ],
    "product": [
        ("P-01", "산업용 제어 모듈", 300),
    ],
    "inventory": [
        ("P-01", 1500, "PASSED", "2026-12-20T09:00:00"),
    ],
    "sales_order": [
        ("O-17", "C-001", "S-01", "P-01", 1000, 0, "2026-12-21", "RECEIVED"),
        ("O-12", "C-002", "S-02", "P-01", 300, 1, "2026-12-22", "ALLOCATED"),
    ],
    "allocation": [
        ("O-12", "P-01", 300),
    ],
    "receivable": [
        ("C-001", 120),
        ("C-002", 0),
    ],
    "app_user": [
        ("U-KIM", "김영업", "SALES_REP"),
        ("U-PARK", "박본부장", "SALES_HEAD"),
        ("U-LEE", "이물류", "LOGISTICS"),
    ],
    "role_permission": [
        ("SALES_REP", "VIEW"), ("SALES_REP", "REQUEST_APPROVAL"),
        ("SALES_HEAD", "VIEW"), ("SALES_HEAD", "APPROVE"),
        ("LOGISTICS", "VIEW"), ("LOGISTICS", "SHIP"),
        # 조회 권한 세분화 (27장) — 물류는 여신·계약 정보를 볼 수 없다
        ("SALES_REP", "VIEW_CREDIT"), ("SALES_REP", "VIEW_CONTRACT"), ("SALES_REP", "VIEW_PRODUCTION"),
        ("SALES_HEAD", "VIEW_CREDIT"), ("SALES_HEAD", "VIEW_CONTRACT"), ("SALES_HEAD", "VIEW_PRODUCTION"),
        ("LOGISTICS", "VIEW_PRODUCTION"),
        ("SALES_REP", "REQUEST_PRODUCTION"), ("SALES_HEAD", "REQUEST_PRODUCTION"),   # 29장
    ],
    "production_request": [],
    "action_log": [],
    "work_calendar": [
        ("EQ-01", "08:00", "22:00"),        # 1라인 2교대
        ("QC_LAB", "09:00", "18:00"),       # 품질 검사실
        ("WAREHOUSE", "08:00", "20:00"),    # 출고 창고
    ],
    "calendar_exception": [],
    "lead_time": [
        ("INSPECTION", "P-01", 4),          # 추가 생산분 품질 검사
        ("SHIP_PREP", "WAREHOUSE", 1),      # 출고 준비(포장·상차)
        ("TRANSPORT", "S-01", 3),           # 평택공장까지 운송
    ],
    "site_receiving": [("S-01", "18:00")],  # 납기일 18시까지 입고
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

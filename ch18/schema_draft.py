"""18장 실습: CRM 스키마에서 온톨로지 초안을 만들고, ERP·CRM 고객 식별자를 연결한다.

    python ch18/schema_draft.py                 # 실제 LLM 호출
    NSAI_REPLAY=1 python ch18/schema_draft.py   # 기록된 응답 재생

CRM 데이터와 ERP 추가 거래처는 이 장에서만 쓰는 가상 데이터다 (합성 DB에 넣지 않는다).
사업자번호는 모두 가짜 형식(100-00-0000x)이다.
"""
import re
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from nsai.llm import chat_json  # noqa: E402

CRM_DDL = """
CREATE TABLE crm_account (            -- 영업 관리 시스템의 거래처
    account_id   TEXT PRIMARY KEY,
    account_name TEXT NOT NULL,
    biz_no       TEXT,                  -- 사업자등록번호 (없을 수 있음)
    account_type TEXT,                  -- CUSTOMER | PROSPECT | PARTNER
    parent_id    TEXT REFERENCES crm_account(account_id)   -- 모회사
);
CREATE TABLE crm_contact (
    contact_id   TEXT PRIMARY KEY,
    account_id   TEXT NOT NULL REFERENCES crm_account(account_id),
    name         TEXT,
    role         TEXT                   -- 구매 담당, 재무 담당 등
);
CREATE TABLE crm_opportunity (        -- 영업 기회 (견적 단계)
    opp_id       TEXT PRIMARY KEY,
    account_id   TEXT NOT NULL REFERENCES crm_account(account_id),
    product_code TEXT,
    quantity     INTEGER,
    stage        TEXT                   -- LEAD | QUOTE | WON | LOST
);
"""

CRM_ACCOUNTS = [
    ("CRM-0091", "에이기업(주)", "100-00-00001", "CUSTOMER", None),
    ("CRM-0092", "A기업 평택공장", None, "CUSTOMER", "CRM-0091"),
    ("CRM-0100", "B상사", "100-00-00002", "CUSTOMER", "CRM-0300"),
    ("CRM-0300", "B홀딩스", "100-00-00003", "CUSTOMER", None),
    ("CRM-0201", "한빛상사", None, "PROSPECT", None),
    ("CRM-0400", "다온테크", "100-00-00009", "PROSPECT", None),
]
# ERP 거래처 마스터: 합성 DB의 C-001·C-002에 사업자번호를 붙이고, 동명 거래처 두 곳을 더한 가상 데이터
ERP_CUSTOMERS = [
    ("C-001", "A기업", "100-00-00001", "평택"),
    ("C-002", "B상사", "100-00-00002", "서울"),
    ("C-005", "한빛상사", "100-00-00005", "부산"),
    ("C-006", "한빛상사", "100-00-00006", "대전"),
]


def crm_db() -> sqlite3.Connection:
    con = sqlite3.connect(":memory:")
    con.executescript(CRM_DDL)
    con.executemany("INSERT INTO crm_account VALUES (?,?,?,?,?)", CRM_ACCOUNTS)
    return con


# 1. 스키마에서 바로 읽히는 것 (LLM 없이) ──────────────────────────
def schema_facts(con) -> dict:
    tables = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")]
    fks = []
    for t in tables:
        for row in con.execute(f"PRAGMA foreign_key_list({t})"):
            fks.append((t, row[3], row[2]))            # (테이블, 컬럼, 참조 테이블)
    return {"tables": tables, "fks": fks}


# 2. LLM 초안 ─────────────────────────────────────────────────
DRAFT_PROMPT = """당신은 DB 스키마를 보고 온톨로지 초안을 만드는 도우미입니다.
회사 온톨로지에 이미 있는 개념: 고객, VIP 고객, 거래 당사자, 배송처, 제품, 주문, 공급 계약, 승인.
아래 스키마의 테이블·컬럼을 보고 JSON으로만 답하세요. 기존 개념과 같으면 maps_to에 그 이름, 새 개념이면 "NEW".
{"classes": [{"name": "...", "table": "...", "maps_to": "...", "note": "..."}],
 "relations": [{"name": "...", "column": "테이블.컬럼", "domain": "...", "range": "...", "maps_to": "..."}],
 "questions": ["스키마만으로는 판단할 수 없어 현업에 확인할 것"]}"""


def llm_draft(ddl: str) -> dict:
    return chat_json([{"role": "system", "content": DRAFT_PROMPT},
                      {"role": "user", "content": ddl}])


# 3. ERP·CRM 고객 식별자 연결 ─────────────────────────────────────
SITE_WORDS = ("공장", "지점", "센터", "창고", "사업장")


def norm_name(name: str) -> str:
    n = re.sub(r"\(주\)|주식회사|㈜|\s", "", name)
    return n.replace("에이", "A").replace("비", "B")


def link(crm_rows, erp_rows) -> list[tuple[str, str, str, str]]:
    """(CRM ID, 결정, 대상 ERP ID, 이유). 결정: AUTO | REVIEW | NEW"""
    by_biz = {r[2]: r for r in erp_rows if r[2]}
    out = []
    for acc_id, name, biz, _type, _parent in crm_rows:
        if biz and biz in by_biz:
            out.append((acc_id, "AUTO", by_biz[biz][0], "사업자번호 일치"))
            continue
        if any(w in name for w in SITE_WORDS):
            out.append((acc_id, "REVIEW", "", "이름에 사업장 표현 — 거래처가 아니라 배송처일 수 있음"))
            continue
        same = [r for r in erp_rows if norm_name(r[1]) == norm_name(name)]
        if len(same) == 1:
            out.append((acc_id, "REVIEW", same[0][0], "이름만 일치 — 사업자번호로 확인 필요"))
        elif len(same) > 1:
            ids = ", ".join(f"{r[0]}({r[3]})" for r in same)
            out.append((acc_id, "REVIEW", "", f"동명 거래처 {len(same)}곳: {ids}"))
        else:
            out.append((acc_id, "NEW", "", "ERP에 없음 — 신규 또는 잠재 고객"))
    return out


def naive_link(crm_rows, erp_rows) -> list[tuple[str, str]]:
    """반례: 이름에 ERP 거래처명이 들어 있으면 처음 찾은 곳에 연결."""
    out = []
    for acc_id, name, *_ in crm_rows:
        hit = next((r[0] for r in erp_rows if norm_name(r[1]) in norm_name(name)), "")
        out.append((acc_id, hit))
    return out


def main():
    con = crm_db()
    facts = schema_facts(con)
    print("=== 1. 스키마에서 바로 읽히는 것")
    print("  테이블:", facts["tables"])
    for t, col, ref in facts["fks"]:
        print(f"  외래 키: {t}.{col} → {ref}")

    print("\n=== 2. LLM 초안: 클래스와 관계")
    draft = llm_draft(CRM_DDL)
    for c in draft.get("classes", []):
        print(f"  [클래스] {c.get('name')} ← {c.get('table')} → {c.get('maps_to')}  {c.get('note', '')}")
    for r in draft.get("relations", []):
        print(f"  [관계]   {r.get('name')} ← {r.get('column')} ({r.get('domain')} → {r.get('range')})"
              f" → {r.get('maps_to')}")
    for q in draft.get("questions", []):
        print(f"  질문: {q}")
    cols = {str(r.get("column", "")).split(".")[-1] for r in draft.get("relations", [])}
    missing = [f"{t}.{c}" for t, c, _ in facts["fks"] if c not in cols]
    print("  외래 키 중 초안에 관계로 없는 것:", missing or "없음")

    print("\n=== 3. ERP·CRM 고객 식별자 연결")
    for acc_id, decision, target, why in link(CRM_ACCOUNTS, ERP_CUSTOMERS):
        name = next(r[1] for r in CRM_ACCOUNTS if r[0] == acc_id)
        print(f"  {acc_id} {name:10} → {decision:6} {target:5} {why}")

    print("\n=== 4. 반례: 이름만으로 연결하면")
    for acc_id, target in naive_link(CRM_ACCOUNTS, ERP_CUSTOMERS):
        name = next(r[1] for r in CRM_ACCOUNTS if r[0] == acc_id)
        print(f"  {acc_id} {name:10} → {target or '(연결 없음)'}")


if __name__ == "__main__":
    main()

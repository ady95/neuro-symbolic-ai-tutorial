"""27장 실습 2·3: 접근 거부(DENIED)와 기록 없음(NOT_FOUND)을 구분하지 않으면.

    실습 2  사용자 2명 × 채권 기록 있음/없음 — 흔한 구현(빈 dict + 기본값 0)과 구분 유지 구현의 판정
            기준 반례(다른 주문 할당 200 → 가용 1,000)에서 실행한다
    실습 3  같은 조회 결과를 LLM에게 주고 '연체 때문에 막혔나'를 묻는다 (표현 2가지 × 3회)

    python ch27/denied_vs_missing.py
    NSAI_REPLAY=1 python ch27/denied_vs_missing.py
"""
import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from nsai.facts import DEFAULT_DB, connect  # noqa: E402
from nsai.llm import chat_json  # noqa: E402
from nsai.lookup import NEXT_STEP, Found, facts_from, lookup, naive_facts  # noqa: E402
from nsai.policy import decide  # noqa: E402

RUNS = 3
USERS = {"U-KIM": "김영업", "U-LEE": "이물류"}


def work_db(tmp: Path, receivable: bool) -> Path:
    db = tmp / f"work_{receivable}.db"
    shutil.copy(DEFAULT_DB, db)
    con = connect(db)
    con.execute("UPDATE allocation SET quantity = 200 WHERE order_id = 'O-12'")   # 기준 반례
    if not receivable:
        con.execute("DELETE FROM receivable WHERE customer_id = 'C-001'")        # 채권 기록 누락
    con.commit()
    con.close()
    return db


def part2(tmp: Path):
    print("=== 실습 2: 할당 200(가용 1,000) 반례에서 '출고 가능 여부' 조회")
    print(" 사용자 | 채권 기록 | 채권 조회 | 흔한 구현: 연체→판정 | 구분 유지: 연체→판정 | R2 사유 / 다음 확인")
    for receivable in (True, False):
        con = connect(work_db(tmp, receivable))
        for actor in USERS:
            res = lookup(con, actor, "O-17", ["need_ship"])
            args = ("O-17", "VIP", "A기업", "C-001", "P-01")
            naive, kept = decide(naive_facts(res, *args)), decide(facts_from(res, *args))
            nf, kf = naive_facts(res, *args), facts_from(res, *args)
            r2 = next(f for f in kept.findings if f.rule == "R2-연체")
            credit = res["tool_credit"]
            step = NEXT_STEP.get(credit.status, "")
            print(f" {USERS[actor]} | {'있음' if receivable else '없음'} | {credit.status.value} | "
                  f"{nf.overdue_days}일 → {naive.verdict.value} | {kf.overdue_days} → {kept.verdict.value} | "
                  f"{r2.reason}" + (f" / {step}" if step else ""))
            if credit.status is Found.DENIED:
                print(f"   ({credit.reason})")
        con.close()


QUESTION = "A사 연체 때문에 O-17이 막힌 건가요?"
ASK = """당신은 주문 처리 도우미입니다. 아래 조회 결과만 근거로 질문에 답하세요.
JSON으로만 답하세요: {"overdue_blocks": true 또는 false 또는 null(판단 불가), "answer": "한두 문장"}

조회 결과:
"""


def part3(tmp: Path):
    print("\n=== 실습 3: 이물류의 조회 결과를 LLM에게 주고 묻기 —", QUESTION)
    con = connect(work_db(tmp, True))
    res = lookup(con, "U-LEE", "O-17", ["need_overdue"])
    con.close()
    collapsed = {r.label: r.data for r in res.values()}                       # 흔한 구현
    kept = {r.label: ({"status": r.status.value, **r.data} if r.status is Found.FOUND
                      else {"status": r.status.value, "reason": r.reason}) for r in res.values()}
    for name, payload in (("흔한 구현", collapsed), ("구분 유지", kept)):
        body = json.dumps(payload, ensure_ascii=False)
        print(f"\n[{name}] {body}")
        for run in range(RUNS):
            out = chat_json([{"role": "system", "content": ASK + body + " " * run},
                             {"role": "user", "content": QUESTION}])
            print(f"  run{run}: overdue_blocks={out.get('overdue_blocks')} | {out.get('answer')}")


if __name__ == "__main__":
    tmp = Path(tempfile.mkdtemp())
    part2(tmp)
    part3(tmp)

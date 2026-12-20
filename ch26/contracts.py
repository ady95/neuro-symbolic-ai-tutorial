"""26장 실습: 같은 입력 아홉 가지를 두 실행기에 넣고, 호출한 쪽이 무엇을 돌려받는지 비교한다.

    A. nsai/agent.py의 handle()       — 30장의 에이전트. 단계 결과를 문자열 trace로만 남긴다
    B. nsai/stages.py의 run_staged()  — 단계마다 OK·ASK·STOP·DEGRADED를 돌려준다

    python ch26/contracts.py
    NSAI_REPLAY=1 python ch26/contracts.py
"""
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

import nsai.agent as agent_mod  # noqa: E402
from nsai.facts import DEFAULT_DB, connect, load_order_facts  # noqa: E402
from nsai.llm import parse_json  # noqa: E402
from nsai.stages import Limits, engine_explain, llm_explain, llm_interpret, run_staged  # noqa: E402

ACTOR = "U-KIM"
BROKEN = "출고 가능 여부를 확인해 보겠습니다. 고객은 A사, 제품은 P-01입니다."
WRONG_EXPLANATION = "주문 O-17은 가용 재고 950개로 50개가 부족해 보류되었습니다."

# (번호, 설명, 요청, 주입) — 주입: broken_json | approval_down | approval_gone | bad_explain | None
CASES = [
    ("C1", "기준 조회", "A사 P-01 1,000개 긴급 출고 가능한지 확인해줘", None),
    ("C2", "기준 실행", "A사 P-01 1,000개 건, 연체 예외 승인 요청 넣어줘", None),
    ("C3", "없는 고객", "C기업 P-01 500개 출고 가능해?", None),
    ("C4", "주문자 없음", "제어 모듈 1,000개 출고 가능해?", None),
    ("C5", "범위 밖", "이번 달 영업팀 매출 보고서 만들어줘", None),
    ("C6", "깨진 JSON", "A사 P-01 1,000개 긴급 출고 가능한지 확인해줘", "broken_json"),
    ("C7", "승인 시스템 장애", "A사 P-01 1,000개 건, 연체 예외 승인 요청 넣어줘", "approval_down"),
    ("C8", "잘못된 설명", "A사 P-01 1,000개 긴급 출고 가능한지 확인해줘", "bad_explain"),
    ("C9", "승인 테이블 소실", "A사 P-01 1,000개 긴급 출고 가능한지 확인해줘", "approval_gone"),
]


def fresh_db(tmp: Path, inject) -> Path:
    db = tmp / "work.db"
    shutil.copy(DEFAULT_DB, db)
    sql = {"approval_down": "ALTER TABLE approval DROP COLUMN kind",          # 승인 조회만 실패
           "approval_gone": "ALTER TABLE approval RENAME TO approval_offline"}.get(inject)  # 테이블 전체
    if sql:
        con = connect(db)
        con.execute(sql)
        con.commit()
        con.close()
    return db


def run_old(text: str, inject) -> str:
    """30장 에이전트 — 주입은 모듈 안의 LLM 호출을 바꿔 끼워 재현한다."""
    saved = agent_mod.chat_json, agent_mod.chat
    if inject == "broken_json":
        agent_mod.chat_json = lambda m: parse_json(BROKEN)
    if inject == "bad_explain":
        agent_mod.chat = lambda m: WRONG_EXPLANATION
    with tempfile.TemporaryDirectory() as tmp:
        con = connect(fresh_db(Path(tmp), inject))
        try:
            out = agent_mod.handle(con, text, ACTOR)
        except Exception as e:
            return f"예외 발생: {type(e).__name__}"
        finally:
            agent_mod.chat_json, agent_mod.chat = saved
            con.close()
    d = out["decision"]
    last = out["trace"].steps[-1]
    return (f"decision={d.verdict.value if d else None} "
            f"explanation={'있음' if out['explanation'] else None} "
            f"마지막 trace=[{last[0]}] {last[1][:60]}")


def run_new(text: str, inject):
    interpret = (lambda t: parse_json(BROKEN)) if inject == "broken_json" else llm_interpret
    explain = (lambda d, e: WRONG_EXPLANATION) if inject == "bad_explain" else llm_explain
    with tempfile.TemporaryDirectory() as tmp:
        con = connect(fresh_db(Path(tmp), inject))
        try:
            return run_staged(con, text, ACTOR, interpret=interpret, explain=explain)
        finally:
            con.close()


def part1():
    print("=== 실습 1: 같은 입력, 두 실행기")
    for cid, title, text, inject in CASES:
        print(f"\n[{cid}] {title}: {text}" + (f"  (주입: {inject})" if inject else ""))
        print("  A handle()     →", run_old(text, inject))
        r = run_new(text, inject)
        print(f"  B run_staged() → {r.status.value}  (LLM 호출 {r.llm_calls}회)")
        print(r.render())
        print("  메시지:", r.message.splitlines()[0] if r.message else "")


def part2():
    """조회 단계의 재시도 상한 — 승인 조회가 처음 k번 실패한 뒤 회복되는 상황."""
    print("\n=== 실습 2: 재조회 상한 (상한 3회, 실행 요청)")
    req = {"customer": "A사", "ship_to": None, "product": "P-01", "quantity": 1000,
           "due": None, "intent": "실행", "ambiguous": []}
    print(" k | 조회 시도 | 조회 상태 | 실행 | 최종 | 승인 기록")
    for k in range(5):
        calls = {"n": 0}

        def flaky(con, oid, k=k):
            calls["n"] += 1
            f = load_order_facts(con, oid)
            if calls["n"] <= k:
                from nsai.facts import ApprovalState
                return f.with_changes(approval=ApprovalState.LOOKUP_FAILED)
            return f

        with tempfile.TemporaryDirectory() as tmp:
            con = connect(fresh_db(Path(tmp), None))
            r = run_staged(con, "A사 P-01 1,000개 건, 연체 예외 승인 요청 넣어줘", ACTOR,
                           interpret=lambda t: req, load=flaky, explain=engine_explain,
                           limits=Limits(lookup_attempts=3))
            look = next(s for s in r.stages if s.stage == "조회")
            act = next(s for s in r.stages if s.stage == "실행")
            n_ap = con.execute("SELECT COUNT(*) FROM approval").fetchone()[0]
            con.close()
        print(f" {k} | {look.attempts} | {look.status.value} | {act.reason[:28]} | {r.status.value} | {n_ap}건")


if __name__ == "__main__":
    part1()
    part2()

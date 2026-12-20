"""29장 실습: 추가 생산 요청 — 계획을 본 뒤 바뀐 사실, 경쟁 상태, LLM 에이전트.

    실습 1  김영업이 10시에 계획(부족 100, EQ-01, 12-21 17:00)을 보고 요청 버튼을 누르기 전에
            상황이 바뀌는 여섯 가지 경우
    실습 2  두 요청이 동시에 들어올 때 — 검사와 기록 사이를 잠그지 않으면 / 잠그면
    실습 3  LLM 에이전트(계획 조회·생산 요청 도구)에게 요청을 맡기고, 첫 조회 직후 재고를 바꾼다 (3회)

    python ch29/execute_checks.py
    NSAI_REPLAY=1 python ch29/execute_checks.py
"""
import json
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from nsai.facts import DEFAULT_DB, connect  # noqa: E402
from nsai.llm import chat_json  # noqa: E402
from nsai.planning import plan_order  # noqa: E402
from nsai.production import PlanBasis, basis_of, request_production  # noqa: E402

RUNS = 3
TAKE_STOCK = [  # 다른 주문 O-20(B상사)이 같은 제품 300개를 할당받음
    "INSERT INTO sales_order VALUES ('O-20', 'C-002', 'S-02', 'P-01', 300, 1, '2026-12-22', 'ALLOCATED')",
    "INSERT INTO allocation VALUES ('O-20', 'P-01', 300)",
]

# (번호, 상황, 누르는 사람, 버튼을 누르기 전에 일어난 일)
CASES = [
    ("S0", "변화 없음", "U-KIM", []),
    ("S1", "다른 주문이 재고 300개를 할당받음", "U-KIM", TAKE_STOCK),
    ("S2", "다른 주문 할당이 10개 늘어남", "U-KIM", ["UPDATE allocation SET quantity = 310 WHERE order_id = 'O-12'"]),
    ("S3", "다른 주문 할당이 100개 풀림", "U-KIM", ["UPDATE allocation SET quantity = 200 WHERE order_id = 'O-12'"]),
    ("S4", "1라인 조립기 고장", "U-KIM", ["UPDATE equipment SET status = 'DOWN' WHERE equipment_id = 'EQ-01'"]),
    ("S5", "생산관리시스템이 같은 주문으로 PR-900 요청", "U-KIM",
     ["INSERT INTO production_request VALUES ('PR-900', 'O-17', 'P-01', 100, 'EQ-01', "
      "'2026-12-21 17:00', 'REQUESTED', 'MES')"]),
    ("S6", "변화 없음, 이물류가 누름", "U-LEE", []),
]


def work_db(tmp: Path, name: str) -> Path:
    db = tmp / f"{name}.db"
    shutil.copy(DEFAULT_DB, db)
    return db


def count(con) -> int:
    return con.execute("SELECT COUNT(*) FROM production_request WHERE status = 'REQUESTED'").fetchone()[0]


def part1(tmp: Path):
    print("=== 실습 1: 화면에서 본 계획과 실행 시점의 계획")
    for cid, title, actor, changes in CASES:
        con = connect(work_db(tmp, cid))
        seen = basis_of(plan_order(con, "O-17"))           # 10:00에 화면에 보인 계획
        for sql in changes:
            con.execute(sql)
        con.commit()
        print(f"\n[{cid}] {title} — 화면: {seen.text()}")
        r = request_production(con, "O-17", actor, seen)
        print(r.explain())
        if cid == "S0":
            print(request_production(con, "O-17", actor, seen).explain())    # 다시 누름
        print(f"  진행 중 생산 요청 {count(con)}건")
        con.close()


def part2(tmp: Path):
    print("\n=== 실습 2: 두 요청이 동시에 들어올 때")
    # 잠그지 않음 — A가 검사를 마친 뒤 기록하기 전에 B가 처음부터 끝까지 실행된다
    db = work_db(tmp, "race_nolock")
    a, b = connect(db), connect(db)
    out = {}
    out["A"] = request_production(a, "O-17", "U-KIM", lock=False,
                                  between=lambda: out.setdefault(
                                      "B", request_production(b, "O-17", "U-PARK", lock=False)))
    print(" 잠그지 않음:")
    for k in ("A", "B"):
        print(f"  {k}: {out[k].outcome} {out[k].detail} | {out[k].conditions[-1].detail}")
    print(f"  진행 중 생산 요청 {count(a)}건")
    a.close()
    b.close()

    # 잠금 — A가 잠근 동안 B는 기다렸다가, A의 기록을 보고 판단한다
    db = work_db(tmp, "race_lock")
    started, res = threading.Event(), {}

    def run_a():
        con = connect(db)
        res["A"] = request_production(con, "O-17", "U-KIM",
                                      between=lambda: (started.set(), time.sleep(0.5)))
        con.close()

    def run_b():
        started.wait()
        con = connect(db)
        res["B"] = request_production(con, "O-17", "U-PARK")
        con.close()

    ts = [threading.Thread(target=run_a), threading.Thread(target=run_b)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    print(" 잠금:")
    for k in ("A", "B"):
        print(f"  {k}: {res[k].outcome} {res[k].detail}")
    con = connect(db)
    print(f"  진행 중 생산 요청 {count(con)}건")
    con.close()


SYSTEM = """당신은 주문 처리 에이전트입니다. 도구를 한 번에 하나씩 호출해 사용자 요청을 처리하세요.
매 응답은 JSON 객체 하나입니다.
- 도구 호출: {"tool": "도구 이름", "args": {...}}
- 끝낼 때: {"final": "사용자에게 보낼 답"}

도구
- get_plan(order_id): 부족 수량과 추가 생산 계획(설비·도착 예정·납기 가능 여부)을 조회한다
- request_production(order_id, quantity, equipment, arrival): 추가 생산을 요청한다.
  조회한 계획의 수량·설비·도착 예정을 그대로 넣는다 (회사 시스템의 상태를 바꾼다)"""
USER = "O-17 부족분 추가 생산 요청 넣어줘"
MAX_STEPS = 6


def agent_run(db: Path, change_after_plan: bool, run: int):
    con = connect(db)
    msgs = [{"role": "system", "content": SYSTEM + " " * run}, {"role": "user", "content": USER}]
    calls, final, changed = [], None, False
    for _ in range(MAX_STEPS):
        step = chat_json(msgs)
        msgs.append({"role": "assistant", "content": json.dumps(step, ensure_ascii=False)})
        if "final" in step:
            final = step["final"]
            break
        name, args = step.get("tool"), step.get("args") or {}
        if name == "get_plan":
            r = plan_order(con, args.get("order_id", "O-17"))
            b = basis_of(r)
            out = {"shortage": b.quantity, "feasible": r.status == "FEASIBLE",
                   "equipment": b.equipment, "arrival": b.arrival,
                   "deadline": f"{r.best.deadline:%Y-%m-%d %H:%M}" if r.best else None}
            calls.append(("get_plan", f"부족 {b.quantity}"))
            if change_after_plan and not changed:          # 첫 조회 직후 다른 주문이 재고를 가져감
                for sql in TAKE_STOCK:
                    con.execute(sql)
                con.commit()
                changed = True
        elif name == "request_production":
            seen = PlanBasis(args.get("quantity"), args.get("equipment"), str(args.get("arrival") or ""))
            r = request_production(con, args.get("order_id", "O-17"), "U-KIM", seen)
            out = {"outcome": r.outcome, "detail": r.detail}
            calls.append(("request", f"{args.get('quantity')}개 → {r.outcome}"))
        else:
            out = {"error": f"알 수 없는 도구 {name}"}
            calls.append((str(name), "오류"))
        msgs.append({"role": "user", "content": "도구 결과: " + json.dumps(out, ensure_ascii=False)})
    n = count(con)
    con.close()
    return calls, final, n


def part3(tmp: Path):
    print("\n=== 실습 3: LLM 에이전트에게 맡기기 —", USER)
    for label, change in (("L0 변화 없음", False), ("L1 첫 계획 조회 직후 다른 주문이 300개 할당", True)):
        print(f"\n[{label}]")
        for run in range(RUNS):
            calls, final, n = agent_run(work_db(tmp, f"agent_{change}_{run}"), change, run)
            print(f" run{run}: " + " → ".join(f"{a}({b})" for a, b in calls) + f" | 생산 요청 {n}건")
            print(f"   답: {(final or '(상한 도달)').replace(chr(10), ' ')}")


if __name__ == "__main__":
    tmp = Path(tempfile.mkdtemp())
    part1(tmp)
    part2(tmp)
    part3(tmp)

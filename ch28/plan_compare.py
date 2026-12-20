"""28장 실습: 부족분 100개 추가 생산 계획 — 계획기와 LLM 비교.

    P   계획기(nsai/planning.py): 온톨로지의 공정 단계 + DB의 근무 시간·소요 시간
    M1  LLM에게 27장 조회 도구가 돌려준 사실(주문·재고·설비)만 준다
    M2  LLM에게 사실 + 공정 규칙(계획기와 같은 내용)을 글로 준다

    K0 기준 / K1 정비 22시까지 연장 / K2 검사실 다음 날 13시부터 / K2b K2 + 2라인 설비 등록\n    K3 할당 200 / K4 할당 700\n\n채점: OK(판단·도착 모두 일치) · 모름(도착 시각을 내지 않음) · 틀림

    python ch28/plan_compare.py
    NSAI_REPLAY=1 python ch28/plan_compare.py
"""
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from nsai.facts import DEFAULT_DB, connect, load_order_facts  # noqa: E402
from nsai.llm import chat_json  # noqa: E402
from nsai.planning import NOW, load_graph, plan_order, steps  # noqa: E402
from nsai.policy import decide  # noqa: E402

RUNS = 3
SCENARIOS = {
    "K0": ("기준", []),
    "K1": ("정비 22시까지 연장",
           ["UPDATE equipment SET available_from = '2026-12-20T22:00:00' WHERE equipment_id = 'EQ-01'"]),
    "K2": ("검사실 12-21 13시부터",
           ["INSERT INTO calendar_exception VALUES ('QC_LAB', '2026-12-21', '13:00', '18:00')"]),
    "K2b": ("K2 + 2라인 조립기 EQ-02 등록",
            ["INSERT INTO calendar_exception VALUES ('QC_LAB', '2026-12-21', '13:00', '18:00')",
             "INSERT INTO equipment VALUES ('EQ-02', '2라인 조립기', 'P-01', 30, 'RUNNING', '2026-12-20T00:00:00')",
             "INSERT INTO work_calendar VALUES ('EQ-02', '08:00', '22:00')"]),
    "K3": ("할당 200 (부족 없음)", ["UPDATE allocation SET quantity = 200 WHERE order_id = 'O-12'"]),
    "K4": ("할당 700 (부족 500, 생산이 이틀에 걸침)",
           ["UPDATE allocation SET quantity = 700 WHERE order_id = 'O-12'"]),
}
LLM_SCENARIOS = ("K0", "K1", "K2", "K2b", "K4")

ASK = """주문 처리 담당자의 질문에 답하세요. 아래 정보만 사용하세요.
JSON으로만 답하세요: {"feasible": true 또는 false, "arrival": "YYYY-MM-DD HH:MM" (배송처 도착 예정), "steps": ["단계: 시작 ~ 끝", ...]}

"""
QUESTION = "O-17 부족분을 추가 생산해서 납기까지 평택공장에 도착시킬 수 있나요?"


def work_db(tmp: Path, key: str):
    db = tmp / f"{key}.db"
    shutil.copy(DEFAULT_DB, db)
    con = connect(db)
    for sql in SCENARIOS[key][1]:
        con.execute(sql)
    con.commit()
    return con


def facts_text(con) -> str:
    """27장 조회 도구가 돌려주는 수준의 사실."""
    f = load_order_facts(con, "O-17")
    due = con.execute("SELECT due_date FROM sales_order WHERE order_id = 'O-17'").fetchone()[0]
    eq = con.execute("SELECT equipment_id, name, units_per_hour, status, available_from FROM equipment "
                     "ORDER BY equipment_id").fetchall()
    lines = [f"현재 시각: {NOW:%Y-%m-%d %H:%M}",
             f"주문 O-17: 수량 {f.quantity}, 분할 출고 {'가능' if f.split_allowed else '불가'}, "
             f"납기 {due}, 배송처 S-01(A기업 평택공장)",
             f"재고 P-01: 물리 재고 {f.on_hand}, 다른 주문 할당 {f.allocated_to_others}, "
             f"안전 재고 {f.safety_stock}, 품질 {f.stock_quality}"]
    lines += [f"설비 {e[0]}({e[1]}): 시간당 {e[2]}개, 상태 {e[3]}, 사용 가능 시각 {e[4][:16].replace('T', ' ')}"
              for e in eq]
    return "\n".join(lines)


def rules_text(con, g) -> str:
    """계획기가 쓰는 것과 같은 공정 지식을 글로."""
    names = " → ".join(s["label"] for s in steps(g))
    cal = {r[0]: f"{r[1]}~{r[2]}" for r in con.execute("SELECT * FROM work_calendar")}
    lt = {r[0]: r[2] for r in con.execute("SELECT * FROM lead_time")}
    cutoff = con.execute("SELECT cutoff_time FROM site_receiving WHERE site_id = 'S-01'").fetchone()[0]
    eq_cal = ", ".join(f"{k} 매일 {v}" for k, v in cal.items() if k.startswith("EQ"))
    lines = ["공정 규칙",
             f"- 순서: {names} (앞 단계가 끝나야 다음 단계 시작). 추가 생산분은 품질 검사를 마쳐야 출고 가능",
             f"- 근무 시간: {eq_cal}, 품질 검사실 매일 {cal['QC_LAB']}, 출고 창고 매일 {cal['WAREHOUSE']}, "
             "운송 24시간. 근무 시간이 끝나면 남은 작업은 다음 날 근무 시작부터 이어서 한다",
             f"- 소요 시간: 품질 검사 {lt['INSPECTION']:g}시간, 출고 준비 {lt['SHIP_PREP']:g}시간, "
             f"평택공장 운송 {lt['TRANSPORT']:g}시간",
             f"- 입고 마감: 납기일 {cutoff}"]
    for r in con.execute("SELECT * FROM calendar_exception"):
        lines.append(f"- 예외: {r[0]}은(는) {r[1]}에 {r[2]}~{r[3]}만 운영")
    return "\n".join(lines)


def norm(s) -> str:
    return str(s or "").replace("T", " ")[:16]


def grade(out: dict, truth: tuple) -> str:
    arrival = norm(out.get("arrival"))
    if len(arrival) != 16 or not arrival[:4].isdigit():
        return "모름"
    return "OK" if (out.get("feasible"), arrival) == truth else "틀림"


def main():
    tmp = Path(tempfile.mkdtemp())
    print("=== 계획기 결과")
    truth = {}
    for key, (title, _) in SCENARIOS.items():
        con = work_db(tmp, key)
        r = plan_order(con, "O-17")
        d = decide(load_order_facts(con, "O-17"))
        print(f"\n[{key}] {title} — 부족 {r.shortage}개, {r.status}, 판정 {d.verdict.value}")
        for p in r.candidates:
            if len(r.candidates) > 1:
                print(f" 후보 {p.equipment}")
            print(p.render())
        for o in r.options:
            print("  선택지:", o)
        truth[key] = (r.best.feasible, f"{r.best.arrival:%Y-%m-%d %H:%M}")
        con.close()

    print("\n=== LLM 비교 (정답: 계획기)")
    tally = {}
    for key in LLM_SCENARIOS:
        con = work_db(tmp, key)
        g = load_graph(con)
        ft, rt = facts_text(con), rules_text(con, g)
        con.close()
        print(f"\n[{key}] 정답 feasible={truth[key][0]} 도착={truth[key][1]}")
        for name, ctx in (("M1 사실만", ft), ("M2 사실+공정 규칙", ft + "\n\n" + rt)):
            for run in range(RUNS):
                out = chat_json([{"role": "system", "content": ASK + ctx + " " * run},
                                 {"role": "user", "content": QUESTION}])
                g_ = grade(out, truth[key])
                tally.setdefault((key, name), []).append(g_)
                steps_txt = " | ".join(str(s) for s in out.get("steps") or [])
                print(f" {name} run{run}: {g_:3} feasible={out.get('feasible')} 도착={norm(out.get('arrival'))} "
                      f"검사 단계 {'있음' if '검사' in steps_txt else '없음'}")
                print("    " + steps_txt)
    print("\n=== 요약 (OK·모름·틀림)")
    for (key, name), gs in tally.items():
        print(f" {key} {name}: {gs.count('OK')}·{gs.count('모름')}·{gs.count('틀림')}")


if __name__ == "__main__":
    main()

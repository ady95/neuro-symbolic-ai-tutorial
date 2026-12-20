"""31장 실습: 설비 지식그래프로 품질 이상 설비를 제외하고 주문 계획을 다시 세운다.

    실습 1  기준·반례 3가지 — 그래프 추론으로 찾은 제외 설비와, 제외 전후의 계획
    실습 2  같은 원천 자료(정비 이력·공급사 통지·생산 로트)와 규칙을 LLM에게 주고 제외 설비 판정 (3회)
    실습 3  같은 판정을 설비 20대·100대 규모의 합성 공장 자료로 (3회)

    X1 3라인의 부품 교체(MT-07) 기록이 없음
    X2 2라인도 12-19에 부품 교체
    X3 3라인 최근 로트 불량률 1.2%

    python ch31/plant_quality.py
    NSAI_REPLAY=1 python ch31/plant_quality.py
"""
import random
from datetime import date, timedelta
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from nsai.facts import DEFAULT_DB, connect  # noqa: E402
from nsai.llm import chat_json  # noqa: E402
from nsai.plant import PLANT_SQL, check_equipment, exclusions, extend_plant, load_graph  # noqa: E402
from nsai.planning import plan_order  # noqa: E402

RUNS = 3
SCENARIOS = {
    "기준": [],
    "X1": ["DELETE FROM part_install WHERE event_id = 'MT-07'"],
    "X2": ["INSERT INTO part_install VALUES ('MT-08', 'EQ-02', '2026-12-19', '토크 드라이버', 'L-2615', "
           "'통지 SN-01 대응 교체')"],
    "X3": ["UPDATE production_lot SET defect_rate = 1.2 WHERE lot_id = 'LOT-1219-3'"],
}

ASK = """생산 계획에 쓸 설비를 고르려 합니다. 아래 자료와 규칙만 근거로, 기준일 2026-12-20에
품질 이상으로 제외해야 할 설비를 판정하세요.

규칙
1. 현재 장착된 부품의 로트가 공급사 사용 중지 권고 대상이면 제외한다.
2. 가장 최근 생산 로트의 불량률이 1.0%를 넘으면 제외한다.

JSON으로만 답하세요: {"excluded": {"설비 ID": "사유"}, "usable": ["설비 ID", ...]}

"""


def work_db(tmp: Path, key: str):
    db = tmp / f"{key}.db"
    shutil.copy(DEFAULT_DB, db)
    con = connect(db)
    extend_plant(con)
    for sql in SCENARIOS[key]:
        con.execute(sql)
    con.commit()
    return con


def source_text(con) -> str:
    """그래프를 만들기 전의 원천 자료 그대로 (정비 이력은 사건 기록이며 '현재 장착' 표는 없다)."""
    eq = [f"- {r[0]} {r[1]} (시간당 {r[2]}개)" for r in con.execute(
        "SELECT equipment_id, name, units_per_hour FROM equipment ORDER BY equipment_id")]
    mt = [f"- {r[0]} {r[2]} {r[1]} {r[3]} 장착, 로트 {r[4]} ({r[5]})" for r in con.execute(
        "SELECT * FROM part_install ORDER BY event_id")]
    sn = [f"- {r[0]} {r[1]} {r[2]} 로트 {r[3]}: {r[4]}" for r in con.execute("SELECT * FROM supplier_notice")]
    lots = [f"- {r[0]} {r[1]} {r[2]} 불량률 {r[3]}%" for r in con.execute(
        "SELECT * FROM production_lot ORDER BY lot_id")]
    return "\n".join(["설비", *eq, "", "정비 이력(부품 장착)", *mt, "", "공급사 통지", *sn,
                      "", "생산 로트", *lots])


def main():
    tmp = Path(tempfile.mkdtemp())
    truth = {}
    print("=== 실습 1: 그래프 추론과 계획")
    for key in SCENARIOS:
        con = work_db(tmp, key)
        checks = check_equipment(load_graph(con))
        ex = exclusions(con)
        truth[key] = set(ex)
        print(f"\n[{key}]")
        for e, c in checks.items():
            print(f"  {e} {'사용 가능' if c.usable else '제외'}" + ("" if c.usable else f" — {'; '.join(c.reasons)}"))
        for label, x in (("품질 지식 없이", {}), ("제외 반영", ex)):
            r = plan_order(con, "O-17", exclude=x)
            print(f"  계획({label}): {r.best.equipment}, 도착 {r.best.arrival:%m-%d %H:%M}, {r.status}")
        con.close()

    print("\n=== 실습 2: LLM에게 같은 자료로 판정시키기 (정답: 그래프 추론)")
    tally = {}
    for key in SCENARIOS:
        con = work_db(tmp, key)
        text = source_text(con)
        con.close()
        if key == "기준":
            print(text)
        print(f"\n[{key}] 정답 제외: {sorted(truth[key]) or '없음'}")
        for run in range(RUNS):
            out = chat_json([{"role": "system", "content": ASK + text + " " * run},
                             {"role": "user", "content": "제외할 설비를 판정해 주세요."}])
            got = set((out.get("excluded") or {}).keys())
            ok = got == truth[key]
            tally.setdefault(key, []).append(ok)
            print(f"  run{run}: {'OK  ' if ok else '틀림'} 제외 {sorted(got) or '없음'}")
            for e, why in (out.get("excluded") or {}).items():
                print(f"     {e}: {why}")
    print("\n=== 요약 (OK 횟수 / 3)")
    for key, oks in tally.items():
        print(f"  {key}: {sum(oks)}/3")


PART_TYPES = {"토크 드라이버": "L", "비전 센서": "V", "서보 모터": "S"}


def scaled_db(tmp: Path, n_eq: int = 20, seed: int = 31):
    """설비 n_eq대의 합성 공장. 정비 이력은 사건 기록이며, 몇 가지 함정을 섞는다.

    - 통지 대상 로트를 장착했다가 교체한 설비 / 교체했다가 같은 로트로 되돌린 설비
    - 기준일 이후 날짜의 통지 1건 (아직 효력 없음)
    - 오래된 로트는 불량률이 높았지만 최근 로트는 정상인 설비
    """
    rnd = random.Random(seed)
    db = tmp / "scaled.db"
    shutil.copy(DEFAULT_DB, db)
    con = connect(db)
    con.executescript(PLANT_SQL)
    con.execute("DELETE FROM equipment")
    eqs = [f"EQ-{i:02d}" for i in range(1, n_eq + 1)]
    for e in eqs:
        con.execute("INSERT INTO equipment VALUES (?, ?, 'P-01', ?, 'RUNNING', '2026-12-20T00:00:00')",
                    (e, f"{int(e[3:])}라인 조립기", rnd.choice([30, 40, 50, 60])))
    lots = {t: [f"{p}-{n}" for n in rnd.sample(range(2500, 2700), 8)] for t, p in PART_TYPES.items()}
    bad = {"토크 드라이버": lots["토크 드라이버"][0], "비전 센서": lots["비전 센서"][0]}
    future = lots["서보 모터"][0]
    ev = 0
    for e in eqs:
        for t in PART_TYPES:
            days = sorted(rnd.sample(range(1, 200), rnd.randint(2, 4)))
            for d in days:
                ev += 1
                day = (date(2026, 6, 1) + timedelta(days=d)).isoformat()
                lot = rnd.choice(lots[t][:4])            # 앞쪽 로트가 자주 쓰여 통지 대상과 겹치게
                con.execute("INSERT INTO part_install VALUES (?, ?, ?, ?, ?, ?)",
                            (f"MT-{ev:03d}", e, day, t, lot, rnd.choice(["정기 교체", "고장 수리", "점검 후 재장착"])))
    con.execute("INSERT INTO supplier_notice VALUES ('SN-01', '2026-12-15', '토크 드라이버', ?, "
                "'토크 편차 초과 — 사용 중지 권고')", (bad["토크 드라이버"],))
    con.execute("INSERT INTO supplier_notice VALUES ('SN-02', '2026-11-28', '비전 센서', ?, "
                "'오검출 증가 — 사용 중지 권고')", (bad["비전 센서"],))
    con.execute("INSERT INTO supplier_notice VALUES ('SN-03', '2026-12-27', '서보 모터', ?, "
                "'발열 — 사용 중지 권고 (12-27 발효 예정)')", (future,))
    n = 0
    for e in eqs:
        for d in sorted(rnd.sample(range(1, 19), 3)):
            n += 1
            con.execute("INSERT INTO production_lot VALUES (?, ?, ?, ?)",
                        (f"LOT-{n:03d}", e, f"2026-12-{d:02d}", round(rnd.uniform(0.2, 1.6), 1)))
    con.commit()
    return con


def part3(n_eq: int):
    tmp = Path(tempfile.mkdtemp())
    con = scaled_db(tmp, n_eq)
    text = source_text(con)
    t0 = time.perf_counter()
    truth = set(exclusions(con))
    took = time.perf_counter() - t0
    n_ev = con.execute("SELECT COUNT(*) FROM part_install").fetchone()[0]
    n_lot = con.execute("SELECT COUNT(*) FROM production_lot").fetchone()[0]
    con.close()
    print(f"\n=== 실습 3: 설비 {n_eq}대 — 정비 이력 {n_ev}건, 생산 로트 {n_lot}건, 자료 {len(text):,}자 "
          f"(그래프 추론 {took:.1f}초)")
    print(f" 정답 제외 {len(truth)}대: {sorted(truth)}")
    for run in range(RUNS):
        out = chat_json([{"role": "system", "content": ASK + text + " " * run},
                         {"role": "user", "content": "제외할 설비를 판정해 주세요."}])
        got = set((out.get("excluded") or {}).keys())
        miss, extra = sorted(truth - got), sorted(got - truth)
        print(f"  run{run}: 제외 {len(got)}대 | 놓침 {len(miss)} {miss} | 잘못 제외 {len(extra)} {extra}")
        for e in extra + miss:
            if e in (out.get("excluded") or {}):
                print(f"     {e}: {out['excluded'][e]}")


if __name__ == "__main__":
    main()
    for n in (20, 100):
        part3(n)

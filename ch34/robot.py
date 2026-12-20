"""34장 실습: 컵을 선반에 — 장면 그래프로 사전조건을 확인하고, 실행 뒤 관찰과 기대 효과를 비교한다.

로봇과 세계는 파이썬으로 단순화한 시뮬레이션이다 (nsai/scene.py, 물리 엔진 없음, 시드 고정).

    실습 1  네 장면(S0~S3)의 장면 그래프, 계획, 미리 실행
    실습 2  S0을 300번 실행 — 확인 방식별로 실제 결과와 로봇의 보고를 비교
    실습 3  LLM이 계획 — 좌표만 / 장면 그래프만 / 그래프와 읽는 법을 줄 때 (3회)

    python ch34/robot.py
    NSAI_REPLAY=1 python ch34/robot.py
"""
import copy
import json
import random
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from nsai.llm import chat_json  # noqa: E402
from nsai.scene import (REACH_XY, REACH_Z, Noise, check, execute, observe, plan, relations,  # noqa: E402
                        scenario, scene_graph, support_of, validate)

RUNS = 3
TRIALS = 300
SCENES = {"S0": "기준", "S1": "선반 아래 칸에 상자", "S2": "컵 위에 뚜껑", "S3": "컵이 탁자 먼 쪽에"}
SHOWN = lambda rs: [r for r in rs if "floor" not in r and not r.startswith("table on")]  # noqa: E731


def part1():
    print("=== 실습 1: 장면 그래프와 계획")
    for k, desc in SCENES.items():
        w = scenario(k)
        steps, why = plan(w)
        print(f"\n[{k}] {desc}")
        print(f"  장면 그래프: {', '.join(SHOWN(relations(scene_graph(w))))}")
        print(f"  계획: {' → '.join(' '.join(s) for s in steps) or '없음'} ({why})")
        if steps:
            print(f"  미리 실행: {validate(w, steps)[1]}")


# ── 실습 2 ──────────────────────────────────────────────
def on_shelf(w) -> bool:
    s = support_of(w, w.objs["cup"])
    return s is not None and s.kind == "Shelf"


def run(steps, real, mode, phys, eye, nz, events) -> bool:
    """행동열 실행. 확인 방식에 따라 실패를 알아채면 False(실패 보고)."""
    for st in steps:
        events.append(execute(real, st, phys, nz))
        if mode == "확인 없음":
            continue
        if mode == "그리퍼 센서":
            ok = real.holding == st[1] if st[0] == "pick" else real.holding is None
        else:
            seen = observe(real, eye, nz)
            ok = not check(scene_graph(seen), st[0], "effect", st[1], st[2] if st[0] == "place" else None)
        if not ok:
            return False
    return True


def trial(i, mode, nz):
    phys, eye = random.Random(1000 + i), random.Random(5000 + i)
    real = scenario("S0")
    steps, _ = plan(real)
    events = []
    claimed = run(steps, real, mode, phys, eye, nz, events)
    if not claimed and mode == "장면 그래프 + 재계획 1회":
        seen = observe(real, eye, nz)               # 다시 보고, 본 장면으로 다시 계획
        steps2, _ = plan(seen)
        if steps2 and real.holding is None:
            claimed = run(steps2, real, "장면 그래프", phys, eye, nz, events)
    return claimed, on_shelf(real), events


def part2():
    nz = Noise()
    print(f"\n=== 실습 2: S0을 {TRIALS}번 실행 (집기 실패 {nz.p_slip:.0%}, 떨어뜨림 {nz.p_drop:.0%}, "
          f"밀려 떨어짐 {nz.p_bump:.0%}, 관측 누락 {nz.p_miss:.0%})")
    modes = ["확인 없음", "그리퍼 센서", "장면 그래프", "장면 그래프 + 재계획 1회"]
    print(f"\n  {'확인 방식':<22} 실제성공  성공보고  미탐지실패  탐지된실패  오경보")
    for mode in modes:
        c = Counter()
        kinds = Counter()
        for i in range(TRIALS):
            claimed, actual, events = trial(i, mode, nz)
            c[(claimed, actual)] += 1
            if claimed and not actual:
                kinds.update(e for e in events if e not in ("집음", "놓음"))
        print(f"  {mode:<22} {c[(True, True)] + c[(False, True)]:>6} {c[(True, True)] + c[(True, False)]:>8} "
              f"{c[(True, False)]:>9} {c[(False, False)]:>10} {c[(False, True)]:>7}")
        if kinds:
            print(f"      미탐지 실패의 원인: {dict(kinds)}")


# ── 실습 3 ──────────────────────────────────────────────
ACTIONS = """행동
- pick(물체): 사전조건 — 집을 수 있는 물체(컵·뚜껑), 위에 아무것도 없음, 팔이 닿음, 손이 비어 있음
- place(물체, 받침면): 사전조건 — 그 물체를 쥐고 있음, 받침면에 팔이 닿음, 받침면에 놓을 빈자리가 있음
목표: 컵(cup)을 선반(shelf_low 또는 shelf_high) 위에 올린다.
가능하면 행동열을, 불가능하면 빈 목록과 이유를 JSON으로만 답하세요:
{"plan": [["pick", "cup"], ["place", "cup", "shelf_low"]], "reason": "..."}
"""


def coords_text(w) -> str:
    rows = [f"- {o.name} ({o.kind}): 중심 x={o.x}, y={o.y}, 바닥 높이 z={o.z}, 폭 {o.w} × 깊이 {o.d} × 높이 {o.h} (m)"
            for o in w.objs.values() if o.kind != "Floor"]
    return ("로봇 팔은 원점(0, 0)에 있고, 수평 거리 {:.1f} m, 높이 {:.1f} m까지 닿습니다.\n물체\n".format(REACH_XY, REACH_Z)
            + "\n".join(rows) + "\n\n" + ACTIONS)


def graph_text(w) -> str:
    return "장면 그래프 (관계)\n" + "\n".join(f"- {r}" for r in SHOWN(relations(scene_graph(w)))) + "\n\n" + ACTIONS


READING = """그래프 읽는 법 (닫힌 세계 가정)
- 목록에 없는 관계는 성립하지 않습니다.
- 'X on Y'가 하나도 없는 물체 Y는 위에 아무것도 없습니다.
- 'gripper holds'가 없으면 손이 비어 있습니다.
- 'X reachable'이 없으면 X에는 팔이 닿지 않습니다.
- 'X fitsOn Y'는 Y 위에 X를 놓을 빈자리가 있다는 뜻이고, 없으면 빈자리가 없습니다.

"""


def graph_cwa_text(w) -> str:
    return READING + graph_text(w)


def part3():
    print(f"\n=== 실습 3: LLM 계획 ({RUNS}회) — 판정은 미리 실행(validate)으로")
    tally = Counter()
    for k, desc in SCENES.items():
        w = scenario(k)
        feasible = bool(plan(w)[0])
        print(f"\n[{k}] {desc} — 정답: {'가능' if feasible else '불가능'}")
        for label, fn in (("좌표만", coords_text), ("장면 그래프", graph_text), ("그래프+읽는 법", graph_cwa_text)):
            for run in range(RUNS):
                out = chat_json([{"role": "system", "content": "당신은 탁상 로봇의 작업 계획기입니다." + " " * run},
                                 {"role": "user", "content": fn(w)}])
                steps = [tuple(s) for s in out.get("plan") or [] if isinstance(s, (list, tuple))]
                if steps:
                    ok, why = validate(copy.deepcopy(w), steps)
                    verdict = "OK" if ok else "틀림"
                else:
                    ok, why = not feasible, f"계획 없음 — {out.get('reason', '')}"
                    verdict = "OK" if ok else "틀림"
                tally[(label, verdict)] += 1
                print(f"  {label:<8} run{run}: {verdict:<2} {json.dumps(out.get('plan'), ensure_ascii=False)} | {why}")
    print("\n  합계 (OK / 틀림, 각 12회)")
    for label in ("좌표만", "장면 그래프", "그래프+읽는 법"):
        print(f"  {label}: {tally[(label, 'OK')]} / {tally[(label, '틀림')]}")


def main():
    part1()
    part2()
    part3()


if __name__ == "__main__":
    main()

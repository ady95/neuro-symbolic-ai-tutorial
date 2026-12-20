"""33장 실습: 번호판 인식 후보에 형식 제약을 적용한다.

인식기는 학습된 모델이 아니라 혼동 유형을 통제한 모의 인식기다 (nsai/plate.py, 합성 1,000건, 시드 고정).

    실습 1  네 가지 대표 사례 — 고쳐지는 오류, 못 고치는 오류, 빠진 자리, 드문 형식
    실습 2  1,000건 평가 — 신경망만 / 형식 제약 / 드문 형식 추가 / 신뢰도 기준
    실습 3  어려운 30건과 쉬운 30건을 LLM에게 — 후보와 형식 규칙을 주고 판독 (3회)

    python ch33/plates.py
    NSAI_REPLAY=1 python ch33/plates.py
"""
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from nsai.llm import chat_json  # noqa: E402
from nsai.plate import accept, constrained, greedy, load_formats, show, simulate  # noqa: E402

RUNS = 3
BASE = load_formats()
FULL = load_formats(with_region=True)
TAU = 0.5


def outcome(read: str | None, truth: str) -> str:
    return "정답" if read == truth else "사람 확인" if read is None else "오인식 통과"


def kind_of_error(s, read: str) -> str:
    if s.dropped:
        return "빠진 자리 → 다른 형식으로 읽힘"
    if s.fmt == "FMT_REGION" and read[:2] != s.truth[:2]:
        return "지역명 혼동"
    return "형식에 맞는 문자로 혼동"


def part1(samples):
    print("=== 실습 1: 대표 사례")
    picks = {
        "A 형식 밖 문자를 고침": lambda s: greedy(s.pos).text != s.truth and constrained(s.pos, BASE).text == s.truth,
        "B 형식 안의 혼동은 못 고침": lambda s: not s.dropped and s.fmt != "FMT_REGION"
        and greedy(s.pos).text == constrained(s.pos, BASE).text != s.truth,
        "C 빠진 자리": lambda s: s.dropped and constrained(s.pos, BASE).text not in (None, s.truth),
        "D 드문 형식": lambda s: s.fmt == "FMT_REGION" and greedy(s.pos).text == s.truth,
    }
    for name, cond in picks.items():
        s = next(x for x in samples if cond(x))
        print(f"\n[{name}] 정답 {s.truth}")
        print(f"  후보: {show(s.pos)}")
        print(f"  신경망만      : {greedy(s.pos).text}")
        b = constrained(s.pos, BASE)
        print(f"  형식 제약     : {b.text or '형식에 맞는 후보 없음 → 사람 확인'} ({b.fmt})")
        f = constrained(s.pos, FULL)
        print(f"  + 드문 형식   : {f.text or '형식에 맞는 후보 없음 → 사람 확인'} ({f.fmt})")
        print(f"  신뢰도 {TAU} 기준 : {accept(f, TAU) or '사람 확인'} (가장 약한 자리 {f.weakest:.2f})")


def part2(samples):
    print(f"\n=== 실습 2: {len(samples):,}건 평가")
    fmts = Counter(s.fmt for s in samples)
    print(f"  형식: {dict(fmts)} | 저조도·역광 {sum(s.noisy for s in samples)}건 | 자리 누락 {sum(s.dropped for s in samples)}건")
    methods = {
        "신경망만": lambda s: greedy(s.pos).text,
        f"신경망만 + 신뢰도 {TAU}": lambda s: accept(greedy(s.pos), TAU),
        "형식 제약(기본 형식)": lambda s: constrained(s.pos, BASE).text,
        "형식 제약(+드문 형식)": lambda s: constrained(s.pos, FULL).text,
        f"형식 제약(+드문 형식) + 신뢰도 {TAU}": lambda s: accept(constrained(s.pos, FULL), TAU),
    }
    print(f"\n  {'방식':<28} 정답  오인식통과  사람확인  (드문 형식 {fmts['FMT_REGION']}건 중 사람확인)")
    for name, fn in methods.items():
        c, rare = Counter(), 0
        for s in samples:
            r = fn(s)
            c[outcome(r, s.truth)] += 1
            rare += s.fmt == "FMT_REGION" and r is None
        print(f"  {name:<28} {c['정답']:>4} {c['오인식 통과']:>10} {c['사람 확인']:>9}  {rare:>4}")
    print("\n  형식 제약(+드문 형식)의 오인식 통과 내역")
    kinds = Counter()
    for s in samples:
        r = constrained(s.pos, FULL).text
        if r is not None and r != s.truth:
            kinds[kind_of_error(s, r)] += 1
    for k, v in kinds.most_common():
        print(f"    {k}: {v}")


RULES = """번호판 인식기가 자리마다 후보 문자 3개와 확률을 냈습니다. 아래 형식 규칙에 맞는 번호판으로 판독하세요.
확신할 수 없으면 판독하지 말고 null을 답하세요 (사람이 확인합니다).

형식 (자리 순서)
{formats}

문자 집합
{classes}

JSON으로만 답하세요: {{"plate": "판독 결과 문자열 또는 null", "reason": "짧은 이유"}}
"""


def rules_text() -> str:
    names = {"Digit": "숫자", "AnyUse": "용도한글", "Region": "지역명", "Business": "사업용한글"}
    sets = {"숫자": "0~9",
            "용도한글": "가 나 다 라 마 거 너 더 러 머 버 서 어 저 고 노 도 로 모 보 소 오 조 구 누 두 루 무 부 수 우 주 "
                    "바 사 아 자 배 하 허 호",
            "사업용한글": "바 사 아 자",
            "지역명": "서울 부산 대구 인천 광주 대전 울산 세종 경기 강원 충북 충남 전북 전남 경북 경남 제주"}
    fm = [f"- {f.label}: " + " ".join(names[n] for n in f.order) for f in FULL]
    return RULES.format(formats="\n".join(fm), classes="\n".join(f"- {k}: {v}" for k, v in sets.items()))


def evaluate_set(title, subset, system):
    rows = {"신경망만": Counter(), "형식 제약(+드문 형식)": Counter(),
            f"형식 제약(+드문 형식) + 신뢰도 {TAU}": Counter()}
    for s in subset:
        rows["신경망만"][outcome(greedy(s.pos).text, s.truth)] += RUNS
        rows["형식 제약(+드문 형식)"][outcome(constrained(s.pos, FULL).text, s.truth)] += RUNS
        rows[f"형식 제약(+드문 형식) + 신뢰도 {TAU}"][outcome(accept(constrained(s.pos, FULL), TAU), s.truth)] += RUNS
    llm = Counter()
    print(f"\n[{title} {len(subset)}건]")
    for i, s in enumerate(subset):
        cand = "\n".join(f"자리{k + 1}: " + ", ".join(f"{t}({p:.2f})" for t, p in c) for k, c in enumerate(s.pos))
        for run in range(RUNS):
            out = chat_json([{"role": "system", "content": system + " " * run},
                             {"role": "user", "content": cand}])
            plate = out.get("plate")
            plate = str(plate).replace(" ", "") if plate not in (None, "", "null") else None
            o = outcome(plate, s.truth)
            llm[o] += 1
            if o == "오인식 통과" and run == 0:
                print(f"  #{i:02d} 정답 {s.truth} → LLM {plate} | {out.get('reason', '')}")
    rows["LLM (후보 + 형식 규칙)"] = llm
    print(f"  {'방식':<28} 정답  오인식통과  사람확인  (총 {len(subset) * RUNS})")
    for name, c in rows.items():
        print(f"  {name:<28} {c['정답']:>4} {c['오인식 통과']:>10} {c['사람 확인']:>9}")


def part3(samples):
    print(f"\n=== 실습 3: LLM에게 후보와 형식 규칙을 주고 판독 ({RUNS}회)")
    system = rules_text()
    hard = [s for s in samples if greedy(s.pos).text != s.truth or constrained(s.pos, FULL).text != s.truth][:30]
    easy = [s for s in samples if greedy(s.pos).text == s.truth == constrained(s.pos, FULL).text][:30]
    evaluate_set("어려운 사례 — 신경망이나 형식 제약이 틀린", hard, system)
    evaluate_set("쉬운 사례 — 둘 다 맞힌", easy, system)


def main():
    samples = simulate()
    part1(samples)
    part2(samples)
    part3(samples)


if __name__ == "__main__":
    main()

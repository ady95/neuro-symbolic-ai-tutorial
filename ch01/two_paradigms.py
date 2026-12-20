"""1장 실습: 제품 라벨 읽기 — 예제에서 배우는 인식기와 규칙(형식·제품 목록) 검사.

    python ch01/two_paradigms.py

외부 라이브러리 없이 5x5 점 그림으로 문자 인식을 흉내 낸다.
번호판 인식(문자 인식 + 번호판 형식 검사)과 같은 구조다.
"""
import random
import re
import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

GLYPHS = {
    "P": ["####.", "#...#", "####.", "#....", "#...."],
    "-": [".....", ".....", "#####", ".....", "....."],
    "0": [".###.", "#..##", "#.#.#", "##..#", ".###."],
    "O": [".###.", "#...#", "#...#", "#...#", ".###."],
    "1": ["..#..", ".##..", "..#..", "..#..", ".###."],
    "I": [".###.", "..#..", "..#..", "..#..", ".###."],
    "7": ["#####", "....#", "...#.", "..#..", "..#.."],
}


def bits(rows: list[str]) -> list[int]:
    return [1 if c == "#" else 0 for r in rows for c in r]


# 1. 패턴을 배우는 AI: 잡음 섞인 예제에서 문자별 평균 모양을 배운다 ─────────
def noisy(v: list[int], rng: random.Random, flips: int) -> list[int]:
    v = v[:]
    for i in rng.sample(range(len(v)), flips):
        v[i] = 1 - v[i]
    return v


def train(samples_per_char: int = 30, seed: int = 0) -> dict[str, list[float]]:
    rng = random.Random(seed)
    model = {}
    for ch, rows in GLYPHS.items():
        xs = [noisy(bits(rows), rng, rng.randint(0, 3)) for _ in range(samples_per_char)]
        model[ch] = [sum(col) / len(xs) for col in zip(*xs)]
    return model


def recognize(model, v: list[int]) -> list[tuple[str, float]]:
    """모든 문자에 대한 유사도(0~1)를 높은 순으로 돌려준다."""
    scores = {ch: 1 - sum(abs(a - b) for a, b in zip(v, c)) / len(v) for ch, c in model.items()}
    return sorted(scores.items(), key=lambda kv: -kv[1])


# 2. 규칙을 따르는 AI: 형식과 제품 목록 ───────────────────────────────
FORMAT = re.compile(r"^P-\d{2}$")
SLOT = ["P", "-", "digit", "digit"]          # 자리마다 허용되는 문자 종류
CATALOG = {"P-01": "제어 모듈"}               # 회사 제품 목록 (합성 DB와 같음)


def allowed(slot: str, ch: str) -> bool:
    return ch.isdigit() if slot == "digit" else ch == slot


def rule_check(code: str) -> str:
    if not FORMAT.match(code):
        return "형식 위반"
    if code not in CATALOG:
        return "제품 목록에 없음"
    return f"OK ({CATALOG[code]})"


# 3. 결합: 인식기의 후보 중 규칙을 만족하는 것을 고른다 ──────────────────
def combined(model, images: list[list[int]], min_score: float = 0.8) -> tuple[str, list[str]]:
    out, notes = [], []
    for i, (slot, v) in enumerate(zip(SLOT, images)):
        ranked = recognize(model, v)
        top = ranked[0][0]
        best = next(((ch, s) for ch, s in ranked if allowed(slot, ch)), None)
        if best is None or best[1] < min_score:
            out.append("?")
            notes.append(f"{i + 1}번째 자리: 규칙에 맞는 최선 후보 '{best[0]}'({best[1]:.2f})도 "
                         f"기준 {min_score} 미만 → 사람 확인")
            continue
        if best[0] != top:
            notes.append(f"{i + 1}번째 자리: 인식 1순위 '{top}'({ranked[0][1]:.2f})는 형식 위반 "
                         f"→ 후보 '{best[0]}'({best[1]:.2f})로 보정")
        out.append(best[0])
    return "".join(out), notes


def label(chars: str, damage: dict[int, list[str]] | None = None) -> list[list[int]]:
    imgs = [bits(GLYPHS[c]) for c in chars]
    for i, rows in (damage or {}).items():
        imgs[i] = bits(rows)
    return imgs


LABELS = {
    "L1 깨끗한 라벨": label("P-01"),
    "L2 0이 번져 O처럼 보임": label("P-01", {2: [".###.", "#...#", "#...#", "#..##", ".###."]}),
    "L3 1의 윗부분이 I처럼 뭉개짐": label("P-01", {3: [".###.", ".##..", "..#..", "..#..", ".###."]}),
    "L4 마지막 자리가 지워짐": label("P-01", {3: [".....", ".....", "..#..", ".....", "....."]}),
    "L5 다른 제품 라벨 P-07": label("P-07"),
}


def main():
    model = train()
    print("=== 패턴 인식만 / 규칙 검사만 / 결합")
    for name, imgs in LABELS.items():
        pattern = "".join(recognize(model, v)[0][0] for v in imgs)
        code, notes = combined(model, imgs)
        print(f"\n[{name}]")
        print(f"  패턴 인식만 : {pattern}  → 규칙 검사 {rule_check(pattern)}")
        print(f"  결합        : {code}  → 규칙 검사 {rule_check(code) if '?' not in code else '판독 보류'}")
        for n in notes:
            print(f"    {n}")
    print("\n규칙 검사만으로는? 입력이 문자열이 아니라 점 그림이므로 시작할 수 없음")


if __name__ == "__main__":
    main()

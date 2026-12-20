"""번호판 인식 후보에 형식 제약 적용 (33장).

인식기(신경망 쪽)는 자리마다 상위 3개 후보와 확률을 낸다. 이 모듈의 인식기는 학습된 모델이 아니라
혼동 유형을 통제하려고 만든 **모의 인식기**다 (합성 데이터, 시드 고정).

    greedy       자리마다 가장 확률 높은 문자 — 신경망만
    constrained  온톨로지의 형식(자리별 문자 집합)을 만족하는 문자열 중 확률이 가장 높은 것
    threshold    가장 자신 없는 자리의 신뢰도가 기준 미만이면 '사람 확인'으로 넘김 (두 방식 모두에 적용 가능)
                 constrained의 신뢰도는 '형식이 허용한 후보들 안에서의 비중'이다
"""
from __future__ import annotations

import random
from dataclasses import dataclass
from pathlib import Path

from rdflib import RDF, Graph, Namespace
from rdflib.collection import Collection

ONTO = Path(__file__).resolve().parent.parent / "ontology"
PLT = Namespace("https://example.org/plate#")


@dataclass
class Format:
    name: str
    label: str
    rarity: str
    slots: list[set[str]]
    order: list[str]            # 자리별 문자 집합 이름 (Digit, AnyUse …)


def load_formats(with_region: bool = False) -> list[Format]:
    g = Graph()
    g.parse(ONTO / "plate.ttl", format="turtle")
    if with_region:
        g.parse(ONTO / "plate_region.ttl", format="turtle")
    out = []
    for f in sorted(g.subjects(RDF.type, PLT.PlateFormat)):
        classes = list(Collection(g, g.value(f, PLT.slots)))
        slots = [set(str(g.value(c, PLT.members)).split()) for c in classes]
        out.append(Format(str(f).split("#")[1], str(g.value(f, PLT.label) or ""), str(g.value(f, PLT.rarity)),
                          slots, [str(c).split("#")[1] for c in classes]))
    return out


# ── 디코딩 ────────────────────────────────────────────────
Positions = list[list[tuple[str, float]]]      # 자리마다 [(문자, 확률), ...] 확률 내림차순


@dataclass
class Read:
    text: str | None            # None이면 형식에 맞는 후보 없음
    fmt: str
    weakest: float              # 가장 자신 없는 자리의 신뢰도 (constrained는 허용 후보 안에서 정규화)
    score: float                # 고른 문자 확률의 곱


def greedy(pos: Positions) -> Read:
    chosen = [p[0] for p in pos]
    return Read("".join(t for t, _ in chosen), "-", min(p for _, p in chosen), _prod(chosen))


def constrained(pos: Positions, formats: list[Format]) -> Read:
    best = Read(None, "-", 0.0, 0.0)
    for f in formats:
        if len(f.slots) != len(pos):
            continue
        chosen, conf = [], []
        for cands, allowed in zip(pos, f.slots):
            ok = [c for c in cands if c[0] in allowed]
            if not ok:
                break
            chosen.append(ok[0])
            conf.append(ok[0][1] / sum(p for _, p in ok))   # 형식이 허용한 후보 안에서의 비중
        else:
            score = _prod(chosen)
            if score > best.score:
                best = Read("".join(t for t, _ in chosen), f.name, min(conf), score)
    return best


def _prod(chosen) -> float:
    s = 1.0
    for _, p in chosen:
        s *= p
    return s


def accept(r: Read, tau: float) -> str | None:
    """기준 tau 이상이면 판독 결과, 아니면 None(사람 확인)."""
    return r.text if r.text is not None and r.weakest >= tau else None


# ── 모의 인식기 ───────────────────────────────────────────
# 비슷하게 생긴 문자. 번호판에 쓰이지 않는 문자(O, I, B, 카, 퍼 …)도 섞여 있다.
CONFUSE = {
    "0": "O 8 6", "1": "I 7", "2": "Z 7", "3": "8", "4": "A 9", "5": "S 6", "6": "8 5", "7": "1",
    "8": "B 3 0", "9": "8 g",
    "가": "거 카", "나": "너 다", "다": "더 타", "라": "러 카", "마": "머 파", "거": "가 커", "너": "나 더",
    "더": "다 터", "러": "라 커", "머": "마 퍼", "버": "바 퍼", "서": "사 저", "어": "아 머", "저": "자 서",
    "고": "교 코", "노": "누 도", "도": "두 노", "로": "루 토", "모": "무 오", "보": "부 포", "소": "수 조",
    "오": "우 조", "조": "주 초", "구": "고 쿠", "누": "노 두", "두": "도 누", "루": "로 투", "무": "모 우",
    "부": "보 푸", "수": "소 주", "우": "오 주", "주": "조 수", "바": "버 파", "사": "서 차", "아": "어 자",
    "자": "저 차", "배": "베 패", "하": "허 파", "허": "하 혀", "호": "후 효",
    "서울": "서을 세종", "부산": "부신 울산", "대구": "대고 대전", "인천": "인친 인전", "광주": "광조 경주",
    "대전": "대진 대구", "울산": "울신 부산", "세종": "세중 서울", "경기": "경가 강기", "강원": "강월 경원",
    "충북": "충남 총북", "충남": "충북 총남", "전북": "전남 진북", "전남": "전북 진남", "경북": "경남 경복",
    "경남": "경북 강남", "제주": "제조 재주",
}
PRIVATE = "가 나 다 라 마 거 너 더 러 머 버 서 어 저 고 노 도 로 모 보 소 오 조 구 누 두 루 무 부 수 우 주".split()
REGIONS = "서울 부산 대구 인천 광주 대전 울산 세종 경기 강원 충북 충남 전북 전남 경북 경남 제주".split()


@dataclass
class Sample:
    truth: str
    fmt: str
    pos: Positions
    noisy: bool
    dropped: bool


def _plate(rnd: random.Random) -> tuple[list[str], str]:
    d = lambda k: [str(rnd.randint(0, 9)) for _ in range(k)]  # noqa: E731
    u = rnd.random()
    if u < 0.05:
        return [rnd.choice(REGIONS), *d(2), rnd.choice("바사아자"), *d(4)], "FMT_REGION"
    h = rnd.choices([rnd.choice(PRIVATE), rnd.choice("바사아자"), rnd.choice("하허호"), "배"], [80, 10, 6, 4])[0]
    return ([*d(3), h, *d(4)], "FMT_NEW") if u < 0.75 else ([*d(2), h, *d(4)], "FMT_OLD")


def _position(rnd: random.Random, true: str, p_conf: float) -> list[tuple[str, float]]:
    others = CONFUSE[true].split()
    rnd.shuffle(others)
    if rnd.random() < p_conf:                       # 혼동: 비슷한 문자가 1위, 정답은 2위
        p1 = rnd.uniform(0.4, 0.8)
        p2 = rnd.uniform(0.12, 1 - p1 - 0.02)
        toks = [others[0], true, others[1] if len(others) > 1 else "?"]
    else:
        p1 = rnd.uniform(0.55, 0.99)
        p2 = rnd.uniform(0.0, 1 - p1) * 0.8
        toks = [true, others[0], others[1] if len(others) > 1 else "?"]
    cands = zip(toks, [round(p1, 3), round(p2, 3), round(max(1 - p1 - p2, 0.001), 3)])
    return sorted(cands, key=lambda c: -c[1])        # 인식기는 확률 내림차순으로 낸다


def simulate(n: int = 1000, seed: int = 33) -> list[Sample]:
    rnd = random.Random(seed)
    out = []
    for _ in range(n):
        toks, fmt = _plate(rnd)
        noisy = rnd.random() < 0.15                 # 야간·역광·오염
        pos = [_position(rnd, t, 0.08 if noisy else 0.005) for t in toks]
        dropped = rnd.random() < 0.03               # 검출 단계에서 숫자 한 자리를 놓침
        if dropped:
            idx = rnd.choice([i for i, t in enumerate(toks) if t.isdigit()])
            pos.pop(idx)
        out.append(Sample("".join(toks), fmt, pos, noisy, dropped))
    return out


def show(pos: Positions) -> str:
    return " | ".join(" ".join(f"{t}:{p:.3f}" for t, p in c) for c in pos)

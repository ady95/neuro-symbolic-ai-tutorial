"""16장 실습: 같은 규정 문서에 수작업 기준표와 LLM 초안을 적용해 비교한다.

    python ch16/acquisition.py                 # 실제 LLM 호출
    NSAI_REPLAY=1 python ch16/acquisition.py   # 기록된 응답 재생
"""
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from nsai.knowledge import extract, load_doc, quote_found  # noqa: E402

DOC = "여신관리규정"

# 지식 엔지니어가 문서를 읽고 직접 만든 기준표 (항목 이름, 찾을 핵심어)
GOLD = [
    ("개념: 거래처 = 대금 지급 책임 법인", ["거래처", "대금 지급"]),
    ("개념: 연체일 정의", ["연체일", "지급 기한"]),
    ("개념: 입금 예정은 입금이 아님", ["입금 예정"]),
    ("개념: VIP 거래처", ["VIP", "상위 등급"]),
    ("규칙: 연체 90일 이상 → 승인 없이 출고 불가", ["90일"]),
    ("규칙: VIP만 영업본부장 예외 요청, 그 외 출고 안 함", ["VIP", "영업본부장"]),
    ("규칙: 예외 승인은 1건 한정, 다른 요건 면제 안 함", ["1건"]),
    ("규칙: 장기간 연체 → 신규 주문 제한 가능", ["장기간"]),
    ("규칙: 기록 없는 구두 승인은 무효", ["구두"]),
    ("시행: 2026-12-01, 기준 60일 → 90일", ["60일"]),
]


def covers(cand, keywords) -> bool:
    blob = " ".join([cand.name, cand.statement, cand.quote])
    return all(k in blob for k in keywords)


def main():
    text = load_doc(DOC)
    t0 = time.perf_counter()
    cands, questions = extract(DOC)
    elapsed = time.perf_counter() - t0

    print(f"=== 1. LLM 초안: {DOC}")
    if os.getenv("NSAI_REPLAY") != "1":
        print(f"  LLM 호출 시간: {elapsed:.1f}초")
    kinds = {}
    for c in cands:
        kinds[c.kind] = kinds.get(c.kind, 0) + 1
    print(f"  후보 {len(cands)}개 {kinds} / 현업 확인 질문 {len(questions)}개")
    for c in cands:
        mark = "인용 OK" if quote_found(c, text) else "인용 불일치"
        print(f"  [{c.kind:8}] {c.name} — {mark}")

    print("\n=== 2. 수작업 기준표와 대조")
    hit = 0
    for item, kw in GOLD:
        found = [c.name for c in cands if covers(c, kw)]
        hit += bool(found)
        print(f"  {'찾음' if found else '놓침'} {item}" + (f"  ← {found[0]}" if found else ""))
    print(f"  기준표 {len(GOLD)}개 중 {hit}개를 후보가 포함")

    extra = [c for c in cands if not any(covers(c, kw) for _, kw in GOLD)]
    bad = [c for c in cands if not quote_found(c, text)]
    print("\n=== 3. 검토자가 새로 해야 하는 일")
    print(f"  기준표에 없는 후보 {len(extra)}개 — 채택 여부 판단")
    for c in extra:
        print(f"    - {c.name}: {c.statement[:60]}")
    print(f"  원문과 다른 인용 {len(bad)}개 — 원문 대조 후 수정")
    for c in bad:
        print(f"    - {c.name}: '{c.quote[:60]}'")
    print(f"  현업 확인 질문 {len(questions)}개")
    for q in questions:
        print(f"    - {q}")


if __name__ == "__main__":
    main()

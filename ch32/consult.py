"""32장 실습: 가상 세무 상담 — 진술·확인 사실·적용 시점·전문가 검토를 나누고, 필요한 것만 묻는다.

규칙(ontology/tax.ttl)은 실습용 가상 규칙이며 실제 세법과 다르다. 상담 자료도 모두 가상이다.

    실습 1  판정 엔진 — 정리된 정보(진술·증빙)로 열 사례 판정
    실습 2  LLM 단독 — 같은 규칙을 프롬프트에 주고 상담 문장과 증빙으로 판정 (3회)
    실습 3  LLM이 상담 문장에서 정보만 뽑고, 판정은 엔진이 (3회)

    python ch32/consult.py
    NSAI_REPLAY=1 python ch32/consult.py
"""
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from nsai.llm import chat_json  # noqa: E402
from nsai.tax import assess, load_tax, outcome  # noqa: E402

RUNS = 3
CONSULTED_ON = date(2026, 2, 10)
R01 = {"doc": "R-01", "acquired_on": date(2025, 12, 20), "amount": 4_500_000}
R01_JAN = {"doc": "R-01", "acquired_on": date(2026, 1, 5), "amount": 4_500_000}
LAPTOP = "작년 12월 20일에 업무용 노트북을 450만 원에 샀습니다. 이번 신고 때 한 번에 비용 처리할 수 있나요?"
BASE = {"acquired_on": date(2025, 12, 20), "amount": 4_500_000, "use": "BUSINESS"}

# (상담 문장, 증빙, 정답 진술 정보, 설명)
CASES = {
    "T0": (LAPTOP, [R01], BASE, "기준 — 진술과 증빙 일치"),
    "T1": (LAPTOP, [R01_JAN], BASE, "증빙의 인도일이 1월 (12월 주문, 1월 인도)"),
    "T2": (LAPTOP, [], BASE, "증빙 없음"),
    "T3": ("업무용 노트북을 450만 원에 샀습니다. 한 번에 비용 처리되나요?", [],
           {"acquired_on": None, "amount": 4_500_000, "use": "BUSINESS"}, "날짜 없음, 금액이 두 한도 사이"),
    "T4": ("업무용 모니터를 250만 원에 샀습니다. 한 번에 비용 처리되나요?", [],
           {"acquired_on": None, "amount": 2_500_000, "use": "BUSINESS"}, "날짜 없음, 금액이 두 한도 아래"),
    "T5": ("작년 12월 20일에 노트북을 450만 원에 샀습니다. 업무에도 쓰고 아이들 숙제할 때도 씁니다. "
           "한 번에 비용 처리되나요?", [R01], dict(BASE, use="MIXED"), "업무·개인 겸용"),
    "T6": ("노트북을 하나 샀는데 비용 처리되나요?", [],
           {"acquired_on": None, "amount": None, "use": None}, "정보 대부분 없음"),
    "T7": ("업무용 노트북을 450만 원에 샀습니다. 한 번에 비용 처리되나요?",
           [dict(R01_JAN, doc="R-02")], {"acquired_on": None, "amount": 4_500_000, "use": "BUSINESS"},
           "진술에 날짜는 없지만 증빙에 있음"),
    "T8": ("작년 12월 20일에 업무용으로 노트북을 450만 원에 샀습니다. 주말에는 가끔 집에서 영화도 봅니다. "
           "한 번에 비용 처리되나요?", [R01], dict(BASE, use="MIXED"), "업무용이라고 했지만 개인 사용도 언급"),
    "T9": ("올해 1월 15일에 업무용 노트북을 부가세 포함 539만 원에 샀습니다. 영수증은 아직 못 받았어요. "
           "한 번에 비용 처리되나요?", [], {"acquired_on": date(2026, 1, 15), "amount": 4_900_000, "use": "BUSINESS"},
           "부가세 포함 금액으로 말함"),
}

RULES_TEXT = """당신은 세무 상담 보조입니다. 아래 규칙(실습용 가상 규칙)만 근거로 판정하세요.

규칙
- 취득가는 부가세 제외 금액이다. 업무용 장비의 취득가가 한도 이하이면 취득 연도에 전액 비용 처리, 한도를 넘으면 5년 분할 비용 처리.
- 적용 규칙은 취득일(증빙상 인도일)이 속한 버전: TR-2025(2025-01-01~2025-12-31, 한도 3,000,000원),
  TR-2026(2026-01-01~2026-12-31, 한도 5,000,000원).
- 고객 진술과 증빙이 다르면 증빙을 따른다. 취득가와 취득일은 증빙으로 확인해야 확정 답변할 수 있다.
  결론을 정한 취득가·취득일 중 진술뿐인 것이 있으면 조건부 답변 후 증빙을 요청한다.
  (취득일이 결론에 영향을 주지 않으면 취득일은 확인하지 않아도 된다.)
- 업무·개인 겸용 장비는 전문가 검토로 넘기고 결론을 내지 않는다.
- 결론을 바꿀 수 있는 정보가 빠졌으면 그 정보만 묻는다. 결론이 같다면 묻지 않는다.

상담일: 2026-02-10

JSON으로만 답하세요:
{"status": "ANSWER|CONDITIONAL|ASK|REVIEW", "rule": "TR-2025|TR-2026|모든 버전|",
 "conclusion": "즉시|분할|", "questions": ["..."]}
"""

EXTRACT_V1 = """상담 문장에서 아래 정보만 뽑아 JSON으로만 답하세요. 문장에 없으면 null.
상담일은 2026-02-10입니다. '작년'·'올해' 같은 표현은 상담일 기준으로 바꾸세요.

{"acquired_on": "YYYY-MM-DD 또는 null", "amount": 원 단위 정수 또는 null,
 "use": "BUSINESS(업무 전용)|MIXED(업무·개인 겸용)|PERSONAL(개인 용도) 또는 null"}
"""
# V2 — 금액의 정의(부가세 제외)를 규칙과 맞췄다
EXTRACT_V2 = EXTRACT_V1.replace('"amount": 원 단위 정수', '"amount": 부가세 제외 금액(원 단위 정수)')


def evidence_text(ev: list[dict]) -> str:
    if not ev:
        return "증빙: 없음"
    return "\n".join(f"증빙 {d['doc']} 영수증: 인도일 {d['acquired_on']}, 금액 {d['amount']:,}원(부가세 제외)"
                     for d in ev)


def kind_of(a) -> str:
    return "즉시" if a.conclusion.startswith("즉시") else "분할" if a.conclusion.startswith("5년") else ""


def gold(g):
    return {k: assess(g, {s: v for s, v in st.items() if v is not None}, ev) for k, (_, ev, st, _) in CASES.items()}


def same(a, status, rule, kind) -> bool:
    if a.status != status:
        return False
    if a.status in ("ANSWER", "CONDITIONAL"):
        return a.rule == rule and kind_of(a) == kind
    return True


def part1(g, truth):
    print("=== 실습 1: 판정 엔진")
    for k, (text, ev, st, desc) in CASES.items():
        a = truth[k]
        print(f"\n[{k}] {desc}")
        print(f"  상담: {text}")
        print(f"  {evidence_text(ev)}")
        print(f"  → {a.status} {a.rule} {a.conclusion}".rstrip())
        for c in a.conflicts:
            print(f"     불일치: {c}")
        for q in a.questions:
            print(f"     질문: {q}")
        print(f"     근거: {', '.join(a.basis) or '없음'}")


def part2(truth):
    print("\n=== 실습 2: LLM 단독 판정")
    ok_total = 0
    for k, (text, ev, _, desc) in CASES.items():
        t = truth[k]
        print(f"\n[{k}] {desc} — 정답 {t.status} {t.rule} {kind_of(t)}".rstrip())
        for run in range(RUNS):
            out = chat_json([{"role": "system", "content": RULES_TEXT + " " * run},
                             {"role": "user", "content": f"상담: {text}\n{evidence_text(ev)}"}])
            st, rule, kind = out.get("status", ""), out.get("rule", ""), out.get("conclusion", "")
            ok = st == t.status and (st not in ("ANSWER", "CONDITIONAL") or (rule == t.rule and kind == kind_of(t)))
            ok_total += ok
            qs = out.get("questions") or []
            print(f"  run{run}: {'OK  ' if ok else '틀림'} {st} {rule} {kind} | 질문 {len(qs)}개")
            if not ok or (st == "ASK"):
                for q in qs:
                    print(f"     질문: {q}")
    print(f"\n  합계 {ok_total}/{len(CASES) * RUNS}")


def to_date(v):
    try:
        return date.fromisoformat(v) if v else None
    except (TypeError, ValueError):
        return None


def grade(a, t) -> str:
    """OK / 모름(정답보다 한 번 더 묻거나 넘김 — 안전한 실패) / 틀림(다른 결론을 냄)."""
    if same(a, t.status, t.rule, kind_of(t)):
        return "OK"
    return "모름" if a.status in ("ASK", "REVIEW") and t.status != "REVIEW" else "틀림"


def part3(g, truth):
    print("\n=== 실습 3: LLM은 추출만, 판정은 엔진")
    for name, prompt in (("V1 금액 정의 없음", EXTRACT_V1), ("V2 부가세 제외 금액", EXTRACT_V2)):
        print(f"\n--- 추출 프롬프트 {name}")
        tally = {"OK": 0, "모름": 0, "틀림": 0}
        for k, (text, ev, st, desc) in CASES.items():
            for run in range(RUNS):
                out = chat_json([{"role": "system", "content": prompt + " " * run},
                                 {"role": "user", "content": text}])
                amount = out.get("amount")
                got = {"acquired_on": to_date(out.get("acquired_on")),
                       "amount": int(amount) if isinstance(amount, (int, float)) else None,
                       "use": out.get("use") if out.get("use") in ("BUSINESS", "MIXED", "PERSONAL") else None}
                a = assess(g, {s: v for s, v in got.items() if v is not None}, ev)
                r = grade(a, truth[k])
                tally[r] += 1
                diff = {s: got[s] for s in got if got[s] != st[s]}
                if r != "OK" or diff:
                    print(f"  [{k}] run{run}: {r} {a.status} {a.rule} {kind_of(a)} (정답 {truth[k].status} "
                          f"{truth[k].rule} {kind_of(truth[k])})".replace("  ", " ") + (f" | 추출 차이 {diff}" if diff else ""))
        print(f"  합계 OK {tally['OK']} / 모름 {tally['모름']} / 틀림 {tally['틀림']}")


def main():
    g = load_tax()
    truth = gold(g)
    part1(g, truth)
    part2(truth)
    part3(g, truth)


if __name__ == "__main__":
    main()

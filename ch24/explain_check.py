"""24장 실습: 정책 엔진의 판정과 LLM의 설명을 항목별로 대조한다.

    1. 같은 판정을 세 독자(내부 담당자·고객 안내·경영진 한 줄)용으로 설명하게 한다 (각 3회)
    2. 설명을 다시 구조화(값·판정·승인 상태·보류 사유)해 판정 결과와 대조한다
    3. 단어 검사(25장)와 구조화 대조가 각각 무엇을 잡는지 주입 사례로 비교한다
    4. 검색 후 판단(LLM이 문서·데이터로 판단)과 추론 후 설명(엔진 판정 → LLM 설명)을 같은 대조로 비교한다

    python ch24/explain_check.py
    NSAI_REPLAY=1 python ch24/explain_check.py
"""
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from nsai.facts import DEFAULT_DB, connect, load_order_facts  # noqa: E402
from nsai.llm import chat, chat_json  # noqa: E402
from nsai.pipeline import decision_json  # noqa: E402
from nsai.policy import decide  # noqa: E402
from nsai.verify import CLAIM_PROMPT, check_claims, expected_claims, verify_explanation  # noqa: E402

RUNS = 3

AUDIENCES = {
    "내부 담당자": ("주문 처리 담당자에게 5줄 이내로 설명하세요. 판정, 막힌 이유, 다음 조치를 모두 밝히세요.",
               ("verdict", "hold_reasons")),
    "고객 안내": ("고객사 구매 담당자에게 보낼 정중한 안내 문자를 3줄 이내로 쓰세요.", ("verdict",)),
    "경영진 한 줄": ("경영진 보고용으로 한 문장으로 요약하세요.", ("verdict",)),
}
EXPLAIN = "아래 판정 결과(JSON)만 근거로 설명문을 쓰세요. 판정을 바꾸거나 새 사실·숫자를 추가하지 마세요.\n"

# 단어 검사로는 통과하는 오류들 (25장의 한계)
INJECTED = {
    "숫자 자리 바꾸기": "주문 O-17은 안전 재고 900개, 가용 재고 300개라서 보류입니다.",
    "미확인을 대기로": "O-17은 영업본부장 승인 대기 중이라 보류입니다. 가용 900개로 100개가 부족합니다.",
    "보류 사유 바꾸기": "O-17은 재고 품질 검사 문제로 보류입니다. 연체 120일 건은 승인이 필요합니다.",
    "부족분 반올림": "O-17은 가용 900개로 주문 1,000개에 약 10% 부족해 보류입니다.",
}

POLICY_DOC = """[출고 정책 shipment-policy/2026-12-01]
- 90일 이상 연체한 고객의 주문은 별도 승인이 필요하다.
- VIP 고객은 영업본부장에게 예외 승인을 요청할 수 있다.
- 출고 가능 수량 = 물리 재고 - 다른 주문 할당 - 안전 재고. 분할 출고 불가 주문은 전량을 채워야 한다.
- 출고 대상 재고는 품질 검사에 합격해야 한다."""

SEARCH_JUDGE = ("당신은 주문 담당 AI입니다. 아래 정책 문서와 회사 데이터만 근거로 주문 O-17의 출고 여부를 판단하고, "
                "주문 처리 담당자에게 5줄 이내로 설명하세요. 판정, 막힌 이유, 다음 조치를 모두 밝히세요.")


def facts_text(con) -> str:
    f = load_order_facts(con, "O-17")
    approval = getattr(f.approval, "value", f.approval)
    return (f"[회사 데이터] 주문 O-17 고객 {f.customer_name}({f.customer_grade}) 제품 {f.product_id} "
            f"수량 {f.quantity} 분할출고 {'가능' if f.split_allowed else '불가'} / 물리 재고 {f.on_hand} "
            f"다른 주문 할당 {f.allocated_to_others} 안전 재고 {f.safety_stock} 품질 {f.stock_quality} / "
            f"연체 {f.overdue_days}일 / 연체 예외 승인 조회 결과 {approval}")


def claims_of(text: str, run: int = 0) -> dict:
    return chat_json([{"role": "system", "content": CLAIM_PROMPT + " " * run},
                      {"role": "user", "content": text}])


def show(name, text, d, required, run=0):
    lex = verify_explanation(d, text)
    st = check_claims(d, claims_of(text, run), required)
    print(f"  {name}")
    print(f"    설명: {' '.join(text.split())[:120]}")
    print(f"    단어 검사 {'통과' if lex.ok else '검출 ' + str(lex.problems)}")
    print(f"    구조화 대조 {'통과' if st.ok else '검출 ' + str(st.problems)}")
    return lex.ok, st


def main():
    con = connect(DEFAULT_DB)
    d = decide(load_order_facts(con, "O-17"))
    print("=== 0. 판정 결과에서 뽑은 기대값")
    print(" ", expected_claims(d))

    print("\n=== 1. 독자별 설명 (각 3회) → 구조화 대조")
    tally = Counter()
    for aud, (instruction, required) in AUDIENCES.items():
        for run in range(RUNS):
            text = chat([{"role": "system", "content": EXPLAIN + instruction + " " * run},
                         {"role": "user", "content": decision_json(d)}])
            _, st = show(f"[{aud} #{run + 1}]", text, d, required)
            tally[(aud, st.ok)] += 1
    for aud in AUDIENCES:
        print(f"  {aud}: 구조화 대조 통과 {tally[(aud, True)]}/{RUNS}")

    print("\n=== 2. 주입 오류: 단어 검사 vs 구조화 대조 (구조화는 3회 추출)")
    for name, text in INJECTED.items():
        lex = verify_explanation(d, text)
        results = [check_claims(d, claims_of(text, r), ("verdict",)) for r in range(RUNS)]
        caught = sum(not r.ok for r in results)
        print(f"  {name:10} 단어 {'통과' if lex.ok else '검출'} | 구조화 검출 {caught}/{RUNS} "
              f"{results[0].problems}")

    print("\n=== 3. 검색 후 판단 vs 추론 후 설명 (내부 담당자용, 각 3회)")
    for run in range(RUNS):
        text = chat([{"role": "system", "content": SEARCH_JUDGE + " " * run},
                     {"role": "user", "content": f"{POLICY_DOC}\n\n{facts_text(con)}"}])
        show(f"[검색 후 판단 #{run + 1}]", text, d, ("verdict", "hold_reasons"))


if __name__ == "__main__":
    main()

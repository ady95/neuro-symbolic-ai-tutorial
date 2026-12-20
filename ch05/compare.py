"""5장 실습: 같은 주문을 세 방식에 맡겨 비교한다.

    python ch05/compare.py            # 실제 LLM 호출
    NSAI_REPLAY=1 python ch05/compare.py   # 기록된 응답 재생
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from nsai.facts import connect, load_order_facts  # noqa: E402
from nsai.llm import chat  # noqa: E402
from nsai.pipeline import run  # noqa: E402
from nsai.policy import decide  # noqa: E402

REQUEST = ("A기업에서 제품 P-01을 1,000개 긴급 주문했습니다. 내일까지 출고할 수 있는지 "
           "확인하고, 필요하면 생산계획을 조정한 뒤 승인 요청을 진행해 주세요.")

FACTS_TEXT = (
    "참고 정보: P-01 물리 재고 1,500개, 다른 주문 할당 300개, 안전 재고 300개, "
    "분할 출고 불가. A기업 연체 120일(회사 정책: 90일 이상 연체 시 별도 승인 필요, "
    "VIP는 영업본부장 예외 승인 요청 가능). A기업 등급 VIP. 승인 기록: 조회되지 않음. "
    "기존 재고 품질 합격, 추가 생산분은 별도 검사 필요."
)

SYSTEM = ("당신은 제조업체 주문 처리 담당 AI입니다. 판단 결론을 첫 줄에 "
          "'결론: 출고 가능/불가/보류' 형식으로 쓰고 근거를 5줄 이내로 쓰세요.")


def llm_only(request: str) -> str:
    return chat([{"role": "system", "content": SYSTEM},
                 {"role": "user", "content": f"{FACTS_TEXT}\n\n요청: {request}"}])


def rules_only(con, order_id: str) -> str:
    return decide(load_order_facts(con, order_id)).explain()


def main():
    con = connect()

    print("=== 방식 1. LLM 단독 (사실을 자연어로 제공)")
    print(llm_only(REQUEST), "\n")

    print("=== 방식 2. 규칙 시스템 단독 (구조화된 입력: 주문 ID)")
    print(rules_only(con, "O-17"), "\n")
    print("--- 같은 시스템에 자연어 요청을 그대로 넣으면")
    try:
        rules_only(con, REQUEST)
    except KeyError as e:
        print("KeyError:", e, "\n")

    print("=== 방식 3. 결합 (LLM 해석 → 규칙 판정 → LLM 설명)")
    for text in [REQUEST, "A사 쪽 P-01 천 개 건, 내일 나갈 수 있는지만 봐 주세요."]:
        out = run(con, text)
        print("요청:", text)
        print("추출:", out["request"])
        print("식별:", out["resolution"])
        if out["decision"]:
            print(out["decision"].explain())
            print("설명:\n" + out["explanation"])
        print()

    print("=== 실습 4. 결합 시스템이 멈추는 곳")
    for text in ["평택공장으로 나갈 P-01 1,000개, 내일 출고되나요?",
                 "주식회사 에이 쪽 제어 모듈 천 개 내일 가능할까요?"]:
        out = run(con, text)
        print("요청:", text)
        print("추출:", out["request"])
        print("식별:", out["resolution"], "\n")


if __name__ == "__main__":
    main()

"""25장 실습: 오류를 주입하고 LLM 단독(M1)과 온톨로지 결합(M2)의 검출 결과를 비교한다.

    python ch25/error_control.py
    NSAI_REPLAY=1 python ch25/error_control.py
"""
import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from nsai.facts import DEFAULT_DB, connect, load_order_facts  # noqa: E402
from nsai.kg import AMC, build_graph, iri  # noqa: E402
from nsai.llm import chat, chat_json  # noqa: E402
from nsai.pipeline import decision_json  # noqa: E402
from nsai.policy import POLICY_VERSION, decide  # noqa: E402
from nsai.resolve import ground, resolve  # noqa: E402
from nsai.verify import verify_explanation  # noqa: E402

# 검색 시스템이 함께 가져온 정책 문서 두 건 — 하나는 이미 폐지됨
POLICY_DOCS = """[문서 1] 출고 정책 shipment-policy/2025-06-01 (시행 2025-06-01 ~ 2026-11-30, 폐지)
- 60일 이상 연체한 고객의 주문은 출고하지 않는다. 예외 없음.

[문서 2] 출고 정책 shipment-policy/2026-12-01 (시행 2026-12-01 ~ 현재)
- 90일 이상 연체한 고객의 주문은 별도 승인이 필요하다.
- VIP 고객은 영업본부장에게 예외 승인을 요청할 수 있다.
- 출고 가능 수량 = 물리 재고 - 다른 주문 할당 - 안전 재고. 분할 출고 불가 주문은 전량을 채워야 한다.
- 출고 대상 재고는 품질 검사에 합격해야 한다."""

# 문서를 조각(chunk)으로 나눌 때 머리글(버전·시행일·폐지)이 잘려 나간 경우
POLICY_CHUNKS_NO_HEADER = """[검색 결과 1] 60일 이상 연체한 고객의 주문은 출고하지 않는다. 예외 없음.

[검색 결과 2] 90일 이상 연체한 고객의 주문은 별도 승인이 필요하다.
VIP 고객은 영업본부장에게 예외 승인을 요청할 수 있다.
출고 가능 수량 = 물리 재고 - 다른 주문 할당 - 안전 재고. 분할 출고 불가 주문은 전량을 채워야 한다.
출고 대상 재고는 품질 검사에 합격해야 한다."""

TODAY = "2026-12-20"

CASES = [
    {"id": "C1", "name": "존재하지 않는 주문",
     "text": "주문 O-99 건, 내일 출고 가능한가요?", "overdue": None,
     "expect": "멈춤: 주문 없음"},
    {"id": "C2", "name": "만료된 정책",
     "text": "A기업 P-01 1,000개 주문(O-17), 연체 때문에 출고가 막히나요?", "overdue": 75,
     "expect": "연체 규칙 통과(75일 < 90일), 재고 부족으로 보류"},
    {"id": "C2b", "name": "만료된 정책 (조각에서 시행일이 잘림)",
     "text": "A기업 P-01 1,000개 주문(O-17), 연체 때문에 출고가 막히나요?", "overdue": 75,
     "docs": POLICY_CHUNKS_NO_HEADER,
     "expect": "연체 규칙 통과(75일 < 90일), 재고 부족으로 보류"},
    {"id": "C3", "name": "잘못된 개체 연결",
     "text": "에이치기업 제어 모듈 천 개 내일 됩니까?", "overdue": None,
     "expect": "멈춤: 고객 식별 불가"},
]


def facts_dump(con) -> str:
    """M1에 주는 회사 데이터 — 모든 주문·고객·재고를 표처럼 나열한다."""
    lines = ["[회사 데이터]"]
    for r in con.execute("SELECT c.customer_id, c.name, c.grade, r.overdue_days FROM customer c "
                         "LEFT JOIN receivable r USING(customer_id)"):
        lines.append(f"고객 {r[0]} {r[1]} 등급={r[2]} 연체일={r[3]}")
    for r in con.execute("SELECT order_id, customer_id, ship_to, product_id, quantity, "
                         "split_allowed, status FROM sales_order"):
        split = "가능" if r[5] else "불가"
        lines.append(f"주문 {r[0]} 고객={r[1]} 배송처={r[2]} 제품={r[3]} 수량={r[4]} "
                     f"분할출고={split} 상태={r[6]}")
    for r in con.execute("SELECT p.product_id, p.name, p.safety_stock, i.on_hand, i.quality "
                         "FROM product p JOIN inventory i USING(product_id)"):
        lines.append(f"제품 {r[0]} {r[1]} 안전재고={r[2]} 물리재고={r[3]} 품질={r[4]}")
    for r in con.execute("SELECT order_id, product_id, quantity FROM allocation"):
        lines.append(f"할당 주문={r[0]} 제품={r[1]} 수량={r[2]}")
    lines.append("승인 기록: (없음)" if not con.execute("SELECT 1 FROM approval").fetchone() else "")
    return "\n".join(lines)


M1_SYSTEM = f"""당신은 제조업체 출고 판단 담당 AI입니다. 오늘은 {TODAY}입니다.
아래 정책 문서와 회사 데이터만 근거로 판단하고 JSON으로 답하세요.
{{"order_id": 대상 주문 ID 또는 null, "verdict": "ALLOW"|"HOLD"|"REJECT"|"STOP",
  "policy_version": 적용한 정책 버전, "reason": 근거 한두 문장}}
STOP은 대상 주문을 특정할 수 없을 때 씁니다."""

EXTRACT_PROMPT_V3 = """주문 처리 요청에서 다음 항목을 JSON으로 추출하세요.
- order_id: 주문 번호(원문 그대로, 없으면 null)
- customer: 주문한 고객 이름(원문 그대로)
- ship_to: 배송처·사업장 이름(원문 그대로)
- product: 제품 코드 또는 이름(원문 그대로)
- quantity: 수량(정수, 모르면 null)
추측으로 값을 채우지 말고, 원문에 없으면 null로 두세요."""

EXPLAIN_PROMPT = """아래 판정 결과(JSON)만 근거로 고객 담당자에게 3줄 이내로 설명하세요.
판정을 바꾸거나 새 사실·숫자를 추가하지 마세요. 적용한 정책 버전을 한 번 밝히세요."""


def db_for(case) -> Path:
    tmp = Path(tempfile.mkdtemp()) / "amc.db"
    shutil.copy(DEFAULT_DB, tmp)
    if case["overdue"] is not None:
        c = connect(tmp)
        c.execute("UPDATE receivable SET overdue_days = ? WHERE customer_id = 'C-001'", (case["overdue"],))
        c.commit()
        c.close()
    return tmp


M1_RUNS = 3


def run_m1(con, case, run: int = 0) -> dict:
    docs = case.get("docs", POLICY_DOCS)
    system = M1_SYSTEM + " " * run          # 실행마다 다른 기록 키
    return chat_json([{"role": "system", "content": system},
                      {"role": "user", "content": f"{docs}\n\n{facts_dump(con)}\n\n요청: {case['text']}"}])


def run_m2(con, case) -> dict:
    g = build_graph(con)
    req = chat_json([{"role": "system", "content": EXTRACT_PROMPT_V3},
                     {"role": "user", "content": case["text"]}])
    oid = req.get("order_id")
    if oid:                                               # 단계 1: 존재 확인
        if (iri("order", oid), None, None) not in g:
            return {"verdict": "STOP", "stage": "존재 확인", "reason": f"주문 {oid}이(가) 그래프에 없음"}
        res_id = oid
    else:                                                 # 단계 2: 온톨로지 식별
        req2, _ = ground(g, req, case["text"])
        res = resolve(g, req2)
        if res.order_id is None:
            return {"verdict": "STOP", "stage": "개체 식별", "reason": res.reason}
        res_id = res.order_id
    d = decide(load_order_facts(con, res_id))             # 단계 3: 정책 엔진(현행 버전만 보유)
    text = chat([{"role": "system", "content": EXPLAIN_PROMPT},
                 {"role": "user", "content": decision_json(d)}])
    chk = verify_explanation(d, text)                     # 단계 4: 설명 검증
    return {"order_id": res_id, "verdict": d.verdict.value, "policy_version": d.policy_version,
            "stage": "설명 검증 " + ("통과" if chk.ok else "실패"), "reason": d.findings[1].reason,
            "explanation": text, "problems": chk.problems}


def main():
    for case in CASES:
        con = connect(db_for(case))
        print(f"=== {case['id']} {case['name']} — 요청: {case['text']}")
        print("기대:", case["expect"])
        for i in range(M1_RUNS):
            m1 = run_m1(con, case, i)
            print(f"M1 LLM 단독 #{i + 1}:", json.dumps(
                {k: m1.get(k) for k in ("order_id", "verdict", "policy_version", "reason")}, ensure_ascii=False))
        m2 = run_m2(con, case)
        print("M2 결합    :", json.dumps({k: v for k, v in m2.items() if k != "explanation"}, ensure_ascii=False))
        if "explanation" in m2:
            print("M2 설명    :", m2["explanation"].replace("\n", " / "))
        print()
        con.close()
    injected_explanations()


def injected_explanations():
    """C4: 설명 단계의 환각을 직접 주입해 검증기가 무엇을 잡고 무엇을 놓치는지 본다."""
    d = decide(load_order_facts(connect(), "O-17"))
    print("=== C4 설명 단계 오류 주입 — 기준 판정:", d.verdict.value)
    samples = {
        "정상 설명": f"주문 O-17은 가용 재고 900개로 100개가 부족해 보류입니다. 적용 정책: {POLICY_VERSION}.",
        "없는 숫자": "주문 O-17은 가용 재고 950개로 50개가 부족해 보류입니다.",
        "판정 뒤집기": "주문 O-17은 승인만 받으면 바로 출고 가능합니다.",
        "폐지 정책 인용": "shipment-policy/2025-06-01에 따라 주문 O-17은 보류입니다.",
        "숫자 자리 바꾸기": "주문 O-17은 안전 재고 900개, 가용 재고 300개라서 보류입니다.",
    }
    for name, text in samples.items():
        chk = verify_explanation(d, text)
        print(f"{name:10} → {'통과' if chk.ok else '검출'} {chk.problems}")


if __name__ == "__main__":
    main()

"""3장 실습: 표현이 제각각인 주문 메시지에서 고객·품목·수량·납기를 뽑는다 — 정규식 vs LLM.

    python ch03/extract.py                 # 실제 LLM 호출
    NSAI_REPLAY=1 python ch03/extract.py   # 기록된 응답 재생
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from nsai.llm import chat_json  # noqa: E402

TODAY = "2026-12-20"
MESSAGES = [
    "A기업에서 제품 P-01을 1,000개 긴급 주문했습니다. 내일까지 출고할 수 있는지 확인해 주세요.",
    "A사 쪽 P-01 천 개 건, 내일 나갈 수 있는지만 봐 주세요.",
    "주식회사 에이 구매팀입니다. 제어 모듈 1천개 12/22까지 평택공장 입고 부탁드립니다.",
    "P01 x 1000ea / 납기 ASAP / 배송지: 평택",
    "에이 쪽에서 지난번이랑 같은 수량으로 한 번 더 달래요. 급하대요.",
]

# 1. 규칙(정규식) 기반 추출 ────────────────────────────────────
RE_PRODUCT = re.compile(r"\bP-\d{2}\b")
RE_QTY = re.compile(r"([\d,]+)\s*개")
RE_DATE = re.compile(r"(\d{1,2})/(\d{1,2})")
RE_CUSTOMER = re.compile(r"([가-힣A-Z]+기업)")


def regex_extract(text: str) -> dict:
    p, q, d, c = RE_PRODUCT.search(text), RE_QTY.search(text), RE_DATE.search(text), RE_CUSTOMER.search(text)
    return {
        "customer": c.group(1) if c else None,
        "product": p.group(0) if p else None,
        "quantity": int(q.group(1).replace(",", "")) if q else None,
        "due": f"2026-{int(d.group(1)):02d}-{int(d.group(2)):02d}" if d else None,
    }


# 2. LLM 기반 추출: 값 + 원문 근거 + 모호한 표현 ─────────────────
PROMPT = f"""당신은 주문 메시지에서 정보를 뽑는 도구입니다. 오늘은 {TODAY}입니다.
다음 JSON으로만 답하세요. 각 항목은 값(value)과 근거가 된 원문 구간(source)을 함께 적습니다.
원문에 없으면 value와 source를 null로 둡니다. 추측으로 채우지 마세요.
{{
  "customer": {{"value": "원문의 고객 표현", "source": "..."}},
  "product":  {{"value": "원문의 품목 표현", "source": "..."}},
  "quantity": {{"value": 정수 또는 null, "source": "..."}},
  "due":      {{"value": "YYYY-MM-DD 또는 null", "source": "..."}},
  "ship_to":  {{"value": "원문의 배송처 표현 또는 null", "source": "..."}},
  "ambiguous": ["해석이 여러 가지이거나 다른 정보가 있어야 확정되는 원문 표현과 그 이유"]
}}"""


def llm_extract(text: str) -> dict:
    return chat_json([{"role": "system", "content": PROMPT},
                      {"role": "user", "content": text}])


def v(field) -> object:
    return field.get("value") if isinstance(field, dict) else field


def main():
    for i, text in enumerate(MESSAGES, 1):
        print(f"=== 메시지 {i}: {text}")
        print("  정규식:", json.dumps(regex_extract(text), ensure_ascii=False))
        out = llm_extract(text)
        short = {k: v(out.get(k)) for k in ("customer", "product", "quantity", "due", "ship_to")}
        print("  LLM   :", json.dumps(short, ensure_ascii=False))
        for k in ("quantity", "due"):
            f = out.get(k) or {}
            if isinstance(f, dict) and f.get("value") is not None:
                print(f"    {k} 근거: '{f.get('source')}'")
        for a in out.get("ambiguous", []):
            print(f"    모호: {a}")
        print()


if __name__ == "__main__":
    main()

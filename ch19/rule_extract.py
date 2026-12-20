"""19장 실습: 자연어 규정을 결정표 행으로 뽑고, 실행 가능한 규칙으로 바꿔 정책 엔진과 대조한다.

    python ch19/rule_extract.py                 # 실제 LLM 호출
    NSAI_REPLAY=1 python ch19/rule_extract.py   # 기록된 응답 재생
"""
import itertools
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from nsai.facts import ApprovalState, connect, load_order_facts  # noqa: E402
from nsai.knowledge import load_doc  # noqa: E402
from nsai.llm import chat_json  # noqa: E402
from nsai.policy import check_overdue  # noqa: E402

DOC = "여신관리규정"
FIELDS = {"overdue_days": "연체일(정수)", "customer_grade": "VIP | STANDARD",
          "approval_status": "APPROVED | NOT_FOUND | REJECTED", "consecutive_overdue_days": "연체 지속 기간(일)"}
EFFECTS = {"REQUIRE_APPROVAL": "별도 승인 없이는 출고 불가", "NO_SHIP": "출고하지 않음",
           "MAY_REQUEST_EXCEPTION": "예외 승인을 요청할 수 있음", "RESTRICT_NEW_ORDERS": "신규 주문 접수 제한 가능"}

PROMPT = f"""당신은 업무 규정을 결정표 행으로 옮기는 도우미입니다.
조건의 field는 다음 중에서만 고르세요: {FIELDS}
effect는 다음 중에서만 고르세요: {EFFECTS}
op는 >=, >, <, <=, ==, != 중 하나입니다.
원문에 숫자나 값이 없으면 value를 null로 두고 questions에 확인 질문을 쓰세요. 숫자를 추측하지 마세요.
한 조문이 앞 조문의 조건을 이어받으면 그 조건도 conditions에 포함하세요.
JSON으로만 답하세요:
{{"rules": [{{"id": "...", "applies_to": "...", "conditions": [{{"field": "...", "op": "...", "value": ..., "source_text": "원문 표현"}}],
  "effect": "...", "exceptions": ["..."], "effective_from": "YYYY-MM-DD 또는 null", "quote": "근거 원문 그대로"}}],
 "questions": ["..."]}}"""


def extract_rules() -> dict:
    return chat_json([{"role": "system", "content": PROMPT},
                      {"role": "user", "content": load_doc(DOC)}])


# 실행 가능한 규칙으로 변환 ─────────────────────────────────────
class Incomplete(Exception):
    pass


OPS = {">=": lambda a, b: a >= b, ">": lambda a, b: a > b, "<": lambda a, b: a < b,
       "<=": lambda a, b: a <= b, "==": lambda a, b: a == b, "!=": lambda a, b: a != b}


def compile_rule(rule: dict):
    conds = rule.get("conditions", [])
    for c in conds:
        if c.get("value") is None:
            raise Incomplete(f"'{c.get('source_text')}'의 값이 비어 있음")
        if c.get("field") not in FIELDS or c.get("op") not in OPS:
            raise Incomplete(f"알 수 없는 필드·연산자: {c.get('field')} {c.get('op')}")

    def fires(facts: dict) -> bool:
        return all(c["field"] in facts and OPS[c["op"]](facts[c["field"]], c["value"]) for c in conds)
    return fires


def numbers_not_in_source(rule: dict, text: str) -> list:
    """조건의 숫자 값이 원문에 있는가 — 지어낸 숫자 찾기."""
    nums = set(re.findall(r"\d+", text))
    return [c["value"] for c in rule.get("conditions", [])
            if isinstance(c.get("value"), (int, float)) and str(int(c["value"])) not in nums]


def r2_from_rules(compiled: list, facts: dict) -> str:
    """추출된 규칙들로 연체 판정(R2)을 만든다."""
    fired = {eff for eff, fn in compiled if fn(facts)}
    if "NO_SHIP" in fired:
        return "REJECT"
    if "REQUIRE_APPROVAL" in fired and facts["approval_status"] != "APPROVED":
        return "HOLD"
    return "ALLOW"


def clauses(text: str) -> list[str]:
    """제3조·제4조의 항(문장)들."""
    out, on = [], False
    for line in text.splitlines():
        if line.startswith("## "):
            on = line.startswith("## 제3조") or line.startswith("## 제4조")
            continue
        if on and line.strip():
            out.append(re.sub(r"^\d+\.\s*", "", line.strip()))
    return out


def uncovered(rules: list[dict], text: str) -> list[str]:
    quotes = " ".join(r.get("quote", "") for r in rules)
    return [c for c in clauses(text) if c[:15] not in quotes]


def main():
    text = load_doc(DOC)
    out = extract_rules()

    print("=== 1. 결정표 행으로 추출")
    print(f"  {'ID':6} | {'대상':10} | 조건 | 결과 | 시행일")
    for r in out["rules"]:
        conds = " ∧ ".join(f"{c['field']} {c['op']} {c['value']}" for c in r.get("conditions", []))
        print(f"  {r['id']:6} | {r.get('applies_to', '')[:10]:10} | {conds or '(없음)'} | "
              f"{r['effect']} | {r.get('effective_from')}")
        if r.get("exceptions"):
            print(f"         예외: {r['exceptions']}")
    for q in out.get("questions", []):
        print(f"  질문: {q}")

    print("\n  결정표에 들어오지 못한 조문:")
    for c in uncovered(out["rules"], text):
        print(f"    - {c}")

    print("\n=== 2. 실행 가능한 규칙으로 변환")
    compiled = []
    for r in out["rules"]:
        try:
            compiled.append((r["effect"], compile_rule(r)))
            print(f"  {r['id']:6} 변환 OK")
        except Incomplete as e:
            print(f"  {r['id']:6} 변환 보류 — {e}")

    print("\n=== 3. 정책 엔진(5장 R2)과 대조: 연체일 × 등급 × 승인 12가지")
    base = load_order_facts(connect(), "O-17")
    diffs = 0
    for days, grade, appr in itertools.product((89, 90, 91), ("VIP", "STANDARD"),
                                               (ApprovalState.NOT_FOUND, ApprovalState.APPROVED)):
        f = base.with_changes(overdue_days=days, customer_grade=grade, approval=appr)
        facts = {"overdue_days": days, "customer_grade": grade, "approval_status": appr.value}
        mine, policy = r2_from_rules(compiled, facts), check_overdue(f).verdict.value
        if mine != policy:
            diffs += 1
            print(f"  다름: 연체 {days}일 {grade:8} 승인 {appr.value:9} → 추출 규칙 {mine:6} 정책 엔진 {policy}")
    print(f"  12가지 중 {12 - diffs}가지 일치")

    print("\n=== 4. 반례: '장기간'을 180일로 채운 추출")
    filled = {"id": "R-X", "conditions": [{"field": "consecutive_overdue_days", "op": ">=", "value": 180,
                                           "source_text": "장기간 연체"}],
              "effect": "RESTRICT_NEW_ORDERS", "quote": "장기간 연체가 계속되는 거래처에 대하여는 신규 주문 접수를 제한할 수 있다."}
    compile_rule(filled)
    print("  실행 변환: 통과 (값이 채워져 있으므로)")
    print("  원문에 없는 숫자:", numbers_not_in_source(filled, text), "→ 지어낸 값, 채택 불가")


if __name__ == "__main__":
    main()

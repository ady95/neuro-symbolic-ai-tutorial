"""36장 실습: 기업 적용 진단 — 무엇이 기술 문제이고 무엇이 조직의 결정인가.

    실습 1  부서별 용어 정의 — 같은 말, 다른 계산, 바뀌는 판정
    실습 2  원천 시스템 간 불일치 — 판정을 바꾸는 차이만 골라낸다
    실습 3  지식 항목의 책임자와 검토 주기
    실습 4  인터뷰 속 암묵지 — LLM이 공식 규칙과 대조 (3회)
    정리    결정 대장 (decision register)

    python ch36/adoption_audit.py
    NSAI_REPLAY=1 python ch36/adoption_audit.py
"""
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from nsai.facts import connect, load_order_facts  # noqa: E402
from nsai.governance import (FORMAL_RULES, INTERVIEW, INTERVIEW_TRUTH, SOURCE_NOTE, TACIT_EFFECT,  # noqa: E402
                             audit_items, changed_rules, glossary, mismatches, rule_verdicts)
from nsai.llm import chat_json  # noqa: E402

RUNS = 3
REGISTER = []      # (항목, 유형, 판정 영향, 기술로 할 일, 조직이 정할 일)


def part1(f):
    print("=== 실습 1: 부서별 용어 정의")
    base = rule_verdicts(f)
    print(f"  기준 판정(O-17): {base}")
    for term, defs in glossary(f).items():
        print(f"\n  [{term}]")
        for d in defs:
            print(f"    {d.dept}: {d.text} → {d.value}")
        ch = changed_rules(defs[0].facts, defs[1].facts)
        print(f"    {defs[0].dept} 정의 → {defs[1].dept} 정의로 바꾸면: {', '.join(ch) or '바뀌는 판정 없음 (이 주문에서는)'}")
        REGISTER.append((f"용어 '{term}'", "용어 충돌", ", ".join(ch) or "없음(현재 사례)",
                         "부서별 정의를 다른 이름으로 나눠 등록, 판정에 쓰는 정의를 하나로 고정",
                         "판정에 쓸 정의와 용어 책임자" if ch else "기록만 — 영향이 생기면 재검토"))


def part2(f):
    print("\n=== 실습 2: 원천 시스템 간 불일치")
    for m in mismatches(f):
        vals = ", ".join(f"{k}={v}" for k, v in m.values.items())
        extra = f" | {', '.join(m.changes)}" if m.changes else (
            f" | 부족 수량 {m.shortages}" if m.impact == "수량만 바뀜" else "")
        print(f"  {m.field:<20} {vals:<34} → {m.impact}{extra}")
        if m.field in SOURCE_NOTE:
            print(f"  {'':<20} 원인: {SOURCE_NOTE[m.field]}")
        if m.impact in ("판정이 바뀜", "수량만 바뀜"):
            REGISTER.append((f"데이터 '{m.field}'", "데이터 불일치",
                             ", ".join(m.changes) or f"부족 수량 {'·'.join(map(str, m.shortages.values()))}",
                             "불일치 감지 시 판정에 두 값과 출처를 함께 표시, 판정을 바꾸면 보류",
                             "이 필드의 기준 시스템과 반영 주기"))


def part3():
    print("\n=== 실습 3: 지식 항목의 책임자와 검토 주기 (기준일 2026-12-20)")
    for it, issues in audit_items():
        mark = "; ".join(issues) or "OK"
        print(f"  {it.key:<28} 책임자 {it.owner or '없음':<6} 검토 {it.reviewed} → {mark}")
        if issues:
            REGISTER.append((it.key, "책임·갱신", "-", "검토 기한·원천 변경 자동 알림",
                             "책임자 지정" if it.owner is None else "재검토 일정"))


ASK = FORMAL_RULES + """

아래 인터뷰의 각 발언이 공식 규칙과 어떤 관계인지 분류하세요.
- 일치: 공식 규칙과 같은 내용
- 충돌: 공식 규칙과 다르게 처리함
- 새 규칙: 공식 규칙에 없는 내용
JSON으로만 답하세요: {"items": [{"no": 발언 번호, "summary": "요지", "relation": "일치|충돌|새 규칙", "rule": "R1|R2|R3|-"}]}
"""


def numbered() -> str:
    lines = INTERVIEW.splitlines()
    return "\n".join([lines[0]] + [f"{i}. {t}" for i, t in enumerate(lines[1:], 1)])


def part4(f):
    print(f"\n=== 실습 4: 인터뷰 속 암묵지 — LLM 분류 ({RUNS}회)")
    print(numbered())
    tally = Counter()
    found = {}
    for run in range(RUNS):
        out = chat_json([{"role": "system", "content": ASK + " " * run},
                         {"role": "user", "content": numbered()}])
        got = {int(x.get("no", 0)): x for x in out.get("items") or [] if str(x.get("no", "")).isdigit()}
        row = []
        for i, (summary, rel, rule) in enumerate(INTERVIEW_TRUTH, 1):
            x = got.get(i, {})
            ok = x.get("relation") == rel and (rel == "새 규칙" or x.get("rule") == rule)
            tally[ok] += 1
            row.append("OK" if ok else f"틀림({x.get('relation')}/{x.get('rule')})")
            found.setdefault(i, Counter())[(x.get("relation"), x.get("rule"))] += 1
        print(f"  run{run}: " + " | ".join(f"{i}:{r}" for i, r in enumerate(row, 1)))
    print(f"  합계 {tally[True]}/{tally[True] + tally[False]}")
    print("\n  정답과 LLM 분류")
    for i, (summary, rel, rule) in enumerate(INTERVIEW_TRUTH, 1):
        print(f"    {i}. {summary:<18} 정답 {rel}/{rule:<3} LLM {dict(found[i])}")
        impact = "공식 규칙과 충돌" if rel == "충돌" else "공식 규칙 없음"
        if i in TACIT_EFFECT:
            how, fn = TACIT_EFFECT[i]
            ch = changed_rules(f, fn(f))
            print(f"       이 관행을 O-17에 적용하면({how}): {', '.join(ch)}")
            impact = ", ".join(ch)
        if rel != "일치":
            REGISTER.append((f"암묵지 '{summary}'", "암묵지", impact,
                             "인터뷰에서 후보 추출·분류 (LLM)",
                             "공식화할지, 금지할지" if rel == "충돌" else "공식 규칙으로 올릴지"))


def register():
    print(f"\n=== 결정 대장 ({len(REGISTER)}건)")
    for i, (item, kind, impact, tech, org) in enumerate(REGISTER, 1):
        print(f"  {i:>2}. [{kind}] {item} | 영향: {impact} | 기술: {tech} | 조직: {org}")
    print(f"  유형별: {dict(Counter(r[1] for r in REGISTER))}")


def main():
    con = connect()
    f = load_order_facts(con, "O-17")
    con.close()
    part1(f)
    part2(f)
    part3()
    part4(f)
    register()


if __name__ == "__main__":
    main()

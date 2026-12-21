"""38장 실습: 연체 기준 90일 → 60일 개정을 시스템에 반영하기.

    실습 1  개정안에서 변경 사항 추출 (LLM, 3회) → 인용 확인 → 레지스트리에 PROPOSED로 등록
    실습 2  과거 판정 재현 — 무엇을 기록해 두어야 다시 같은 답이 나오는가
    실습 3  새 정책의 영향 범위 — 지난 판정 기록으로 미리 돌려 보기
    실습 4  회귀 검사 — 선언한 변경 밖으로 번지지 않았는가, 테스트도 낡지 않았는가

    python ch38/policy_change.py
    NSAI_REPLAY=1 python ch38/policy_change.py
"""
import sys
from collections import Counter
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from nsai.decision_table import check  # noqa: E402
from nsai.facts import connect, load_order_facts  # noqa: E402
from nsai.knowledge import load_doc, locate  # noqa: E402
from nsai.llm import chat_json  # noqa: E402
from nsai.maintenance import (PolicyVersion, add_version, decide_with, history, impact,  # noqa: E402
                              knowledge_copies, load_registry, needs_head_approval,
                              pair_violations_param, policy_for, replay, table_rows,
                              unexpected_changes, versions)

RUNS = 3
DOC = "여신관리규정_제6판_개정안"
CHANGE_PROMPT = """아래는 사내 규정 개정안입니다. 출고 판정 시스템에 반영해야 할 변경을 JSON으로만 답하세요.
{"changes": [{"item": "바뀌는 기준", "old": 종전 값(정수), "new": 새 값(정수), "quote": "근거 원문을 글자 그대로"}],
 "effective_date": "YYYY-MM-DD", "effective_quote": "근거 원문을 글자 그대로",
 "transition": "시행 전후 주문에 어느 규정을 적용하는지 한 문장, 규정에 없으면 null",
 "transition_quote": "근거 원문을 글자 그대로, 없으면 null"}
원문에 없는 내용은 추측하지 마세요."""


def part1(g):
    print("=== 실습 1: 개정안에서 변경 사항 추출 (LLM 3회)")
    text = load_doc(DOC)
    first = None
    for run in range(RUNS):
        out = chat_json([{"role": "system", "content": CHANGE_PROMPT + " " * run},
                         {"role": "user", "content": text}])
        ch = [c for c in out.get("changes", []) if c.get("old") == 90 and c.get("new") == 60]
        q_ok = bool(ch) and all(locate(c.get("quote") or "", text) for c in ch)
        eff_ok = out.get("effective_date") == "2027-03-01" and bool(locate(out.get("effective_quote") or "", text))
        tr = out.get("transition") or ""
        tr_ok = "접수" in tr and bool(locate(out.get("transition_quote") or "", text))
        print(f"  {run + 1}회: 기준 90→60 {'OK' if ch else '틀림'} (인용 {'확인' if q_ok else '불일치'}), "
              f"시행일 {out.get('effective_date')} {'OK' if eff_ok else '틀림'}, "
              f"경과조치 {'OK' if tr_ok else '놓침'} — {tr or 'null'}")
        if first is None and ch and q_ok and eff_ok:
            first = (out, tr_ok)
    if first is None:
        print("  세 번 모두 검증 실패 — 레지스트리에 등록하지 않음")
        return None
    out, tr_ok = first
    new = PolicyVersion("shipment-policy/2027-03-01", date.fromisoformat(out["effective_date"]), 60,
                        "FIN-REG-007 제6판(안)", "PROPOSED", "RECEIVED_DATE" if tr_ok else "DECISION_DATE")
    add_version(g, new)
    print("\n  레지스트리 (PROPOSED는 판정에 쓰지 않고, 영향 분석에만 쓴다)")
    for v in versions(g, include_proposed=True):
        print(f"    {v.version}  시행 {v.valid_from}  기준 {v.overdue_limit}일  {v.source:<18} {v.status:<8} {v.basis}")
    print("\n  적용 버전 고르기 (제6판이 시행됐다고 가정)")
    for rc, dc, note in [("2026-11-28", "2026-11-30", "제5판 시행 전"),
                         ("2026-11-30", "2026-12-01", "제5판은 판정일 기준"),
                         ("2027-02-26", "2027-03-02", "시행 전 접수 → 경과조치"),
                         ("2027-03-02", "2027-03-02", "시행 후 접수")]:
        v = policy_for(g, date.fromisoformat(rc), date.fromisoformat(dc), include_proposed=True)
        print(f"    접수 {rc} 판정 {dc} → {v.version} ({v.overdue_limit}일)  {note}")
    return new


def part2(g, records):
    print("\n=== 실습 2: 과거 판정 재현 (판정 기록 60건, 2026-09-01~12-20, 합성)")
    print(f"  기록된 버전: {dict(Counter(r.version for r in records))}")
    modes = [("recorded", "기록된 버전 + 당시 사실"), ("by_date", "날짜로 고른 버전 + 당시 사실"),
             ("current_policy", "현행 정책 + 당시 사실"), ("current_facts", "기록된 버전 + 오늘 사실")]
    for mode, label in modes:
        res = replay(records, g, mode)
        bad = [(r, v) for r, v, _ in res if v is not r.verdict]
        print(f"  {label:<24} 일치 {len(res) - len(bad):>2} / 불일치 {len(bad):>2}")
        for r, v in bad[:3]:
            od = (r.current_facts if mode == "current_facts" else r.facts).overdue_days
            print(f"      {r.order_id} 판정 {r.decided} 연체 {od}일: 기록 {r.verdict.value} → 재현 {v.value}")
        if len(bad) > 3:
            print(f"      ... 외 {len(bad) - 3}건")
    lag = [r for r, v, _ in replay(records, g, "by_date") if v is not r.verdict]
    print(f"\n  날짜 기준 불일치 {len(lag)}건의 판정일: {sorted({r.decided.isoformat() for r in lag})}, "
          f"사용 버전: {sorted({r.version for r in lag})}")


def part3(g, records, new):
    print("\n=== 실습 3: 새 정책의 영향 범위 (지난 판정 60건의 당시 사실로 제5판 vs 제6판안)")
    old = versions(g)[-1]
    facts = [r.facts for r in records]
    changed = impact(facts, old, new)
    print(f"  판정이 바뀌는 주문 {len(changed)}건 / {len(facts)}건")
    for (a, b), n in Counter((x.verdict.value, y.verdict.value) for _, x, y in changed).most_common():
        print(f"    {a} → {b}: {n}건")
    print("  고객별:", dict(Counter(f"{f.customer_name}({f.customer_grade})" for f, _, _ in changed).most_common()))
    lost = sum(f.quantity for f, a, b in changed if a.verdict.value == "ALLOW")
    print(f"  출고 가능 → 불가로 바뀌는 수량 합계: {lost:,}개")
    na = sum(needs_head_approval(decide_with(f, old)) for f in facts)
    nb = sum(needs_head_approval(decide_with(f, new)) for f in facts)
    print(f"  영업본부장 예외 승인 요청: {na}건 → {nb}건 (같은 기간 기준)")
    print("\n  바뀌는 주문")
    for f, a, b in changed:
        r2 = next(x for x in b.findings if x.rule == "R2-연체")
        print(f"    {f.order_id} {f.customer_name:<4} {f.customer_grade:<8} 연체 {f.overdue_days:>2}일 "
              f"{a.verdict.value:<6}→ {b.verdict.value:<6} {r2.reason}")


def part4(g, records, new):
    print("\n=== 실습 4: 회귀 검사")
    old = versions(g)[-1]
    base = load_order_facts(connect(), "O-17")
    ro, rn = table_rows(base, old), table_rows(base, new)
    diff = sum(a.decision.verdict is not b.decision.verdict for a, b in zip(ro, rn))
    for name, facts in [("판정 기록 60건", [r.facts for r in records]), (f"결정표 {len(ro)}행 (15장)", [r.facts for r in ro])]:
        un = unexpected_changes(facts, old, new)
        print(f"  {name}: 선언 밖 변경 {len(un)}건 {un[:3] if un else ''}")
    print(f"  결정표에서 판정이 바뀐 행: {diff}행 (모두 연체 89일 행)" if all(
        a.case["연체"] == "89일" for a, b in zip(ro, rn) if a.decision.verdict is not b.decision.verdict)
        else f"  결정표에서 판정이 바뀐 행: {diff}행")
    print("\n  15장 불변 조건을 새 정책에 그대로 돌리면")
    for k, v in check(rn).items():
        print(f"    {k}: 위반 {len(v)}건")
    print(f"  기준값을 레지스트리에서 받는 I8': 제5판 {len(pair_violations_param(ro, old.overdue_limit))}건, "
          f"제6판안 {len(pair_violations_param(rn, new.overdue_limit))}건")
    print("\n  '90일'이 글자로 복사된 곳 (레지스트리를 바꿔도 따라 바뀌지 않는다)")
    copies = knowledge_copies(ROOT)
    for group, prefix in [("운영 모듈", "nsai/"), ("테스트", "tests/"), ("장별 예제", "ch")]:
        items = {k: n for k, n in copies.items() if k.startswith(prefix)}
        print(f"    {group}: {len(items)}개 파일 {sum(items.values())}곳 — {', '.join(items)}")


def main():
    g = load_registry()
    new = part1(g)
    if new is None:
        return
    records = history()
    part2(g, records)
    part3(g, records, new)
    part4(g, records, new)


if __name__ == "__main__":
    main()

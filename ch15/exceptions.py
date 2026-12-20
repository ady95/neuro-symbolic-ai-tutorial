"""15장 실습: 예외 규칙의 범위, 규칙 충돌, 기록 모순을 결정표로 검사한다.

    python ch15/exceptions.py
"""
import shutil
import sys
import tempfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from nsai.decision_table import check, expand, to_markdown  # noqa: E402
from nsai.facts import DEFAULT_DB, ApprovalState, connect, load_order_facts  # noqa: E402
from nsai.policy import (Decision, Verdict, check_overdue, check_quality,  # noqa: E402
                         check_stock, decide)


# --- 잘못 만든 예외 규칙 세 가지 -------------------------------------------

def decide_vip_first(f):
    """“급한 VIP 주문은 먼저 처리한다”를 그대로 옮긴 규칙 (2장)."""
    if f.customer_grade == "VIP":
        return Decision(f.order_id, Verdict.ALLOW)
    return decide(f)


def decide_vip_skips_overdue(f):
    """VIP는 연체 규칙을 건너뛴다 — 범위는 맞췄지만 '승인을 요청할 수 있다'를 '면제'로 읽음."""
    if f.customer_grade == "VIP":
        findings = [check_stock(f), check_quality(f)]
    else:
        findings = [check_stock(f), check_overdue(f), check_quality(f)]
    vs = {x.verdict for x in findings}
    v = Verdict.REJECT if Verdict.REJECT in vs else Verdict.HOLD if Verdict.HOLD in vs else Verdict.ALLOW
    return Decision(f.order_id, v, findings)


def decide_approval_overrides(f):
    """승인이 나면 출고한다 — 승인을 '모든 제한의 해제'로 읽음."""
    if f.approval is ApprovalState.APPROVED:
        return Decision(f.order_id, Verdict.ALLOW)
    return decide(f)


def report(name, fn, base):
    rows = expand(base, fn)
    bad = check(rows)
    total = sum(len(v) for v in bad.values())
    print(f"--- {name}: {len(rows)}행 중 위반 {total}건")
    for inv, cases in bad.items():
        print(f"  {inv}: {len(cases)}건  예) {cases[0]}")
    return rows


def main():
    con = connect()
    base = load_order_facts(con, "O-17")

    print("=== 1. 예외 규칙 버전별 불변 조건 검사")
    report("A. VIP 우선", decide_vip_first, base)
    report("B. VIP는 연체 규칙 면제", decide_vip_skips_overdue, base)
    report("C. 승인이 모든 제한을 해제", decide_approval_overrides, base)
    rows = report("D. 현재 정책 (예외는 연체 규칙 안에서만)", decide, base)
    print()

    print("=== 2. 출고 결정표 요약 (현재 정책)")
    print("판정 분포:", dict(Counter(r.decision.verdict.value for r in rows)))
    allow = [r.case for r in rows if r.decision.verdict is Verdict.ALLOW]
    print("ALLOW가 되는 조합:")
    for c in allow:
        print("  ", c)
    out = ROOT / "ch15" / "decision_table.md"
    out.write_text(to_markdown(rows) + "\n", encoding="utf-8")
    print("전체 결정표 저장:", out.relative_to(ROOT), "\n")

    print("=== 3. 승인 완료 + 품질 미확인")
    f = base.with_changes(allocated_to_others=200, approval=ApprovalState.APPROVED,
                          stock_quality="UNKNOWN")
    print(decide(f).explain(), "\n")

    print("=== 4. 승인 기록의 범위와 모순 (DB 기록을 바꿔 본다)")
    tmp = Path(tempfile.mkdtemp()) / "amc.db"
    shutil.copy(DEFAULT_DB, tmp)
    c2 = connect(tmp)
    c2.execute("INSERT INTO approval VALUES ('AP-01','O-12','OVERDUE_EXCEPTION','APPROVED','영업본부장')")
    c2.commit()
    print("(a) 승인이 다른 주문 O-12에 기록됨 → O-17 승인 상태:",
          load_order_facts(c2, "O-17").approval.value)
    c2.execute("INSERT INTO approval VALUES ('AP-02','O-17','OVERDUE_EXCEPTION','APPROVED','영업본부장')")
    c2.execute("INSERT INTO approval VALUES ('AP-03','O-17','OVERDUE_EXCEPTION','REJECTED','영업본부장')")
    c2.commit()
    f = load_order_facts(c2, "O-17").with_changes(allocated_to_others=200)
    print("(b) O-17에 승인과 거절이 함께 기록됨 → 승인 상태:", f.approval.value)
    print(decide(f).explain())
    c2.close()


if __name__ == "__main__":
    main()

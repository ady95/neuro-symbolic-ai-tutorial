"""13장 실습: 연체 승인 규칙을 SHACL과 Python 결정 함수로 표현하고 경계값을 비교한다.

    python ch13/rules.py
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "data"))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

import tempfile  # noqa: E402

from build_db import build  # noqa: E402
from nsai.facts import connect, load_order_facts  # noqa: E402
from nsai.kg import build_graph  # noqa: E402
from nsai.policy import check_overdue, decide  # noqa: E402
from nsai.shapes import blocking, validate  # noqa: E402


def fresh(tmp: Path, name: str):
    return connect(build(tmp / f"{name}.db"))


def show(issues):
    if not issues:
        print("  (문제 없음)")
    for i in issues:
        where = f"{i.focus}.{i.path}" if i.path else i.focus
        print(f"  [{i.severity}] {where}: {i.message}")


def o17_shacl(issues):
    return [i for i in issues if i.focus == "order_O-17" and not i.path]


def main():
    tmp = Path(tempfile.mkdtemp())

    print("=== 1. 기준 사례 그래프 검사")
    con = fresh(tmp, "base")
    show(validate(build_graph(con)))

    print("\n=== 2. 경계값: 연체일만 바꿔 SHACL과 정책 엔진 비교")
    print(f"  {'연체일':>5} | {'SHACL 경고':^10} | R2 판정 | 근거")
    for days in (89, 90, 91):
        con = fresh(tmp, f"d{days}")
        con.execute("UPDATE receivable SET overdue_days = ? WHERE customer_id = 'C-001'", (days,))
        con.commit()
        warn = "있음" if o17_shacl(validate(build_graph(con))) else "없음"
        r2 = check_overdue(load_order_facts(con, "O-17"))
        print(f"  {days:>6} | {warn:^11} | {r2.verdict.value:^7} | {r2.reason}")

    print("\n  반례: 같은 91일, 고객 등급만 일반(STANDARD)으로")
    con = fresh(tmp, "normal")
    con.execute("UPDATE receivable SET overdue_days = 91 WHERE customer_id = 'C-001'")
    con.execute("UPDATE customer SET grade = 'STANDARD' WHERE customer_id = 'C-001'")
    con.commit()
    warn = "있음" if o17_shacl(validate(build_graph(con))) else "없음"
    r2 = check_overdue(load_order_facts(con, "O-17"))
    print(f"  {91:>6} | {warn:^11} | {r2.verdict.value:^7} | {r2.reason}")

    print("\n=== 3. 승인 완료 기록을 넣으면")
    con = fresh(tmp, "approved")
    con.execute("INSERT INTO approval VALUES ('AP-900', 'O-17', 'OVERDUE_EXCEPTION', "
                "'APPROVED', '영업본부장')")
    con.commit()
    print("  SHACL 경고:", "있음" if o17_shacl(validate(build_graph(con))) else "없음")
    d = decide(load_order_facts(con, "O-17"))
    print("  R2:", next(f.reason for f in d.findings if f.rule == "R2-연체"),
          "/ 최종:", d.verdict.value, "(재고 100개 부족은 그대로)")

    print("\n=== 4. 연체 기록이 아예 없으면")
    con = fresh(tmp, "missing")
    con.execute("DELETE FROM receivable WHERE customer_id = 'C-001'")
    con.commit()
    issues = validate(build_graph(con))
    show(issues)
    f = load_order_facts(con, "O-17")
    print(f"  정책 엔진이 읽은 연체일: {f.overdue_days} → R2 {check_overdue(f).verdict.value}")
    print("  판단 전 관문(Violation):", "멈춤" if blocking(issues) else "통과")

    print("\n=== 5. 수량 0 주문과 고객이 아닌 주문자")
    con = fresh(tmp, "bad")
    con.execute("INSERT INTO sales_order VALUES ('O-90', 'C-002', 'S-02', 'P-01', 0, 1, "
                "'2026-12-23', 'RECEIVED')")
    con.execute("INSERT INTO sales_order VALUES ('O-91', 'P-01', 'S-02', 'P-01', 10, 1, "
                "'2026-12-23', 'RECEIVED')")
    con.commit()
    show([i for i in validate(build_graph(con)) if i.focus in ("order_O-90", "order_O-91")])


if __name__ == "__main__":
    main()

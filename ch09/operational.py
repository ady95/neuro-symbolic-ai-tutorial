"""9장 실습: 공리·정책·행동을 구분하고, 조회와 상태 변경을 비교한다.

    python ch09/operational.py
"""
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "data"))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from rdflib import OWL, RDF, RDFS, Graph  # noqa: E402

from build_db import build  # noqa: E402
from nsai import policy  # noqa: E402
from nsai.actions import ACTIONS, action_log, available_actions, run_action  # noqa: E402
from nsai.facts import connect, load_order_facts  # noqa: E402
from nsai.kg import AMC, ONTOLOGY  # noqa: E402
from nsai.policy import decide  # noqa: E402

# (업무 문장, 종류, 사는 곳을 확인하는 함수)
STATEMENTS = [
    ("VIP 고객은 고객이다", "공리",
     lambda t: (AMC.VIPCustomer, RDFS.subClassOf, AMC.Customer) in t),
    ("주문자는 고객이어야 한다", "공리",
     lambda t: (AMC.orderedBy, RDFS.range, AMC.Customer) in t),
    ("연체 90일 이상이면 예외 승인이 필요하다", "정책",
     lambda t: policy.OVERDUE_LIMIT_DAYS == 90),
    ("예외 승인은 영업본부장이 한다", "정책",
     lambda t: policy.EXCEPTION_APPROVER == "영업본부장"),
    ("가용 재고가 부족하면 출고를 보류한다", "정책",
     lambda t: callable(policy.check_stock)),
    ("영업 담당자가 연체 예외 승인을 요청한다", "행동",
     lambda t: "request" in ACTIONS),
    ("물류 담당자가 출고를 실행한다", "행동",
     lambda t: "ship" in ACTIONS),
]
WHERE = {"공리": "ontology/amc.ttl", "정책": "nsai/policy.py", "행동": "nsai/actions.py"}


def approval_rows(con) -> int:
    return con.execute("SELECT COUNT(*) FROM approval WHERE order_id = 'O-17'").fetchone()[0]


def main():
    tbox = Graph().parse(ONTOLOGY, format="turtle")

    print("=== 1. 업무 문장을 공리·정책·행동으로 나누기")
    for text, kind, found in STATEMENTS:
        print(f"  [{kind}] {text:28} → {WHERE[kind]} {'OK' if found(tbox) else '없음'}")

    con = connect(build(Path(tempfile.mkdtemp()) / "ch09.db"))

    print("\n=== 2. 조회: 두 번 물어도 세상은 그대로")
    for i in (1, 2):
        d = decide(load_order_facts(con, "O-17"))
        print(f"  {i}회차 판정 {d.verdict.value} / 승인 기록 {approval_rows(con)}건")

    print("\n=== 3. 행동: 승인 요청은 세상을 바꾼다")
    for actor, label in (("U-LEE", "이물류(물류)"), ("U-KIM", "김영업(영업)"), ("U-KIM", "김영업 재시도")):
        r = run_action(con, "request", "O-17", actor)
        print(f"  {label:12} → {r.outcome:9} {r.detail}")
    print(f"  승인 기록 {approval_rows(con)}건 / 승인 상태 {load_order_facts(con, 'O-17').approval.value}")
    print("  행동 기록:")
    for log_id, actor, action, outcome, detail in action_log(con, "O-17"):
        print(f"    #{log_id} {actor} {action} {outcome} — {detail}")

    print("\n=== 4. 운영 온톨로지 목록: 객체·링크·액션")
    objects = sorted(str(tbox.value(c, RDFS.label)) for c in tbox.subjects(RDF.type, OWL.Class))
    links = sorted(str(tbox.value(p, RDFS.label)) for p in tbox.subjects(RDF.type, OWL.ObjectProperty))
    print(f"  객체 유형 {len(objects)}개: {', '.join(objects)}")
    print(f"  링크 유형 {len(links)}개: {', '.join(links)}")
    print(f"  액션 유형 {len(ACTIONS)}개 (김영업 기준 지금 실행 가능 여부):")
    for a in available_actions(con, "O-17", "U-KIM"):
        state = "가능" if a["enabled"] else "불가 — " + "; ".join(a["blocked_by"])
        print(f"    {a['label']}: {state}")


if __name__ == "__main__":
    main()

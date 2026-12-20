"""기준 사례(O-17) 판정과 반례 두 가지를 출력한다.  python -m nsai.demo"""
import sys

from .facts import ApprovalState, connect, load_order_facts
from .policy import decide

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


def main():
    f = load_order_facts(connect(), "O-17")
    print(decide(f).explain(), end="\n\n")
    print("반례 1 — 다른 주문 할당 300 → 200")
    print(decide(f.with_changes(allocated_to_others=200)).explain(), end="\n\n")
    print("반례 2 — 승인만 완료")
    print(decide(f.with_changes(approval=ApprovalState.APPROVED)).explain())


if __name__ == "__main__":
    main()

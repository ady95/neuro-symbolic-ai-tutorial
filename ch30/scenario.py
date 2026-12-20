"""30장 실습: 미니 운영 시스템 — 객체 화면, 에이전트, 행동, 재조회.

    python ch30/scenario.py
    NSAI_REPLAY=1 python ch30/scenario.py
매번 data/amc.db를 복사한 작업용 DB에서 실행하므로 원본은 바뀌지 않는다.
"""
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from nsai.actions import available_actions, run_action  # noqa: E402
from nsai.agent import handle  # noqa: E402
from nsai.facts import DEFAULT_DB, connect  # noqa: E402
from nsai.objectview import order_view, render_text  # noqa: E402

REQUEST = ("A기업에서 제품 P-01을 1,000개 긴급 주문했습니다. 내일까지 출고할 수 있는지 "
           "확인하고, 필요하면 생산계획을 조정한 뒤 승인 요청을 진행해 주세요.")


def fresh_db() -> Path:
    tmp = Path(tempfile.mkdtemp()) / "amc.db"
    shutil.copy(DEFAULT_DB, tmp)
    return tmp


def section(title):
    print(f"\n=== {title}")


def main():
    con = connect(fresh_db())

    section("1. 김영업이 객체 화면을 연다")
    print(render_text(order_view(con, "O-17", "U-KIM")))

    section("2. 김영업이 에이전트에게 기준 요청을 보낸다")
    out = handle(con, REQUEST, "U-KIM")
    print(out["trace"].render())
    print("설명:\n" + out["explanation"])

    section("3. 같은 요청을 다시 보낸다 (재시도)")
    out = handle(con, REQUEST, "U-KIM")
    print(out["trace"].render())
    print("API를 직접 다시 호출하면:")
    print(run_action(con, "request", "O-17", "U-KIM").explain())

    section("4. 이물류가 출고를 시도한다")
    print(run_action(con, "ship", "O-17", "U-LEE").explain())

    section("5. 박본부장이 승인한다 → 주문 상태 재조회")
    print(run_action(con, "approve", "O-17", "U-PARK").explain())
    print(render_text(order_view(con, "O-17", "U-PARK")))

    section("6. 반례: 화면을 본 뒤 다른 시스템이 먼저 요청을 넣은 경우")
    c2 = connect(fresh_db())
    shown = available_actions(c2, "O-17", "U-KIM")
    print("화면에 보인 상태:", [(a["label"], "가능" if a["enabled"] else "불가") for a in shown][:1])
    c2.execute("INSERT INTO approval VALUES ('AP-900','O-17','OVERDUE_EXCEPTION','REQUESTED','영업본부장')")
    c2.commit()
    print("그사이 영업지원시스템이 AP-900을 요청함")
    print(run_action(c2, "request", "O-17", "U-KIM").explain())


if __name__ == "__main__":
    main()

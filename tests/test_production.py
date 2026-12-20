"""29장: 추가 생산 요청 — 실행 시점 재검사, 화면 계획 대조, 멱등성, 경쟁 상태."""
import shutil
import threading
import time

import pytest

from nsai.facts import DEFAULT_DB, connect
from nsai.planning import plan_order
from nsai.production import PlanBasis, basis_of, request_production


@pytest.fixture
def db(tmp_path):
    p = tmp_path / "work.db"
    shutil.copy(DEFAULT_DB, p)
    return p


@pytest.fixture
def con(db):
    c = connect(db)
    yield c
    c.close()


def requested(con):
    return con.execute("SELECT request_id, quantity FROM production_request "
                       "WHERE status = 'REQUESTED'").fetchall()


def seen_now(con):
    return basis_of(plan_order(con, "O-17"))


def test_basis_of_reference_plan(con):
    assert seen_now(con) == PlanBasis(100, "EQ-01", "2026-12-21 17:00")


def test_done_then_duplicate(con):
    s = seen_now(con)
    r = request_production(con, "O-17", "U-KIM", s)
    assert r.outcome == "DONE" and r.conditions[-1].name == "사후조건" and r.conditions[-1].ok
    assert [tuple(x) for x in requested(con)] == [("PR-001", 100)]
    assert request_production(con, "O-17", "U-KIM", s).outcome == "DUPLICATE"
    assert len(requested(con)) == 1


def test_stock_taken_after_plan_blocks(con):
    s = seen_now(con)
    con.execute("INSERT INTO allocation VALUES ('O-20', 'P-01', 300)")
    con.commit()
    r = request_production(con, "O-17", "U-KIM", s)
    failed = {c.name for c in r.conditions if not c.ok}
    assert r.outcome == "BLOCKED" and failed == {"계획 가능", "화면의 계획과 일치"}
    assert "수량 100→400" in r.detail and requested(con) == []


def test_small_change_still_needs_reconfirm(con):
    s = seen_now(con)
    con.execute("UPDATE allocation SET quantity = 310 WHERE order_id = 'O-12'")
    con.commit()
    r = request_production(con, "O-17", "U-KIM", s)
    assert r.outcome == "BLOCKED" and r.detail == "계획 이후 변경: 수량 100→110"


def test_without_screen_basis_uses_latest(con):
    con.execute("UPDATE allocation SET quantity = 310 WHERE order_id = 'O-12'")
    con.commit()
    r = request_production(con, "O-17", "U-KIM")
    assert r.outcome == "DONE" and requested(con)[0][1] == 110


def test_released_stock_means_no_request(con):
    s = seen_now(con)
    con.execute("UPDATE allocation SET quantity = 200 WHERE order_id = 'O-12'")
    con.commit()
    r = request_production(con, "O-17", "U-KIM", s)
    assert r.outcome == "BLOCKED" and "생산 요청 불필요" in r.detail


def test_equipment_down_blocks(con):
    s = seen_now(con)
    con.execute("UPDATE equipment SET status = 'DOWN'")
    con.commit()
    assert "사용할 수 있는 설비 없음" in request_production(con, "O-17", "U-KIM", s).detail


def test_other_path_request_blocks(con):
    s = seen_now(con)
    con.execute("INSERT INTO production_request VALUES ('PR-900', 'O-17', 'P-01', 100, 'EQ-01', "
                "'2026-12-21 17:00', 'REQUESTED', 'MES')")
    con.commit()
    r = request_production(con, "O-17", "U-KIM", s)
    assert r.outcome == "BLOCKED" and "PR-900" in r.detail


def test_permission(con):
    r = request_production(con, "O-17", "U-LEE", seen_now(con))
    assert r.outcome == "BLOCKED" and "REQUEST_PRODUCTION 권한 없음" in r.detail
    assert request_production(con, "O-17", "U-PARK", seen_now(con)).outcome == "DONE"


def test_blocked_is_logged(con):
    request_production(con, "O-17", "U-LEE", seen_now(con))
    row = con.execute("SELECT actor, outcome FROM action_log WHERE action = '추가 생산 요청'").fetchone()
    assert tuple(row) == ("U-LEE", "BLOCKED")


def test_race_without_lock_creates_two_and_postcondition_flags(db):
    a, b = connect(db), connect(db)
    out = {}
    ra = request_production(a, "O-17", "U-KIM", lock=False,
                            between=lambda: out.setdefault("b", request_production(b, "O-17", "U-PARK",
                                                                                     lock=False)))
    assert out["b"].outcome == "DONE" and ra.outcome == "VIOLATION"
    assert len(requested(a)) == 2
    a.close()
    b.close()


def test_race_with_lock_keeps_one(db):
    started, res = threading.Event(), {}

    def run_a():
        c = connect(db)
        res["a"] = request_production(c, "O-17", "U-KIM", between=lambda: (started.set(), time.sleep(0.3)))
        c.close()

    def run_b():
        started.wait()
        c = connect(db)
        res["b"] = request_production(c, "O-17", "U-PARK")
        c.close()

    ts = [threading.Thread(target=run_a), threading.Thread(target=run_b)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert (res["a"].outcome, res["b"].outcome) == ("DONE", "DUPLICATE")
    c = connect(db)
    assert len(requested(c)) == 1
    c.close()

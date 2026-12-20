"""28장: 근무 시간 배치, 공정 단계, 납기 검증, 대체 설비."""
import shutil
from datetime import date, datetime

import pytest

from nsai.facts import DEFAULT_DB, connect, load_order_facts
from nsai.planning import book, load_graph, plan_order, steps, window
from nsai.policy import Verdict, decide


@pytest.fixture
def con(tmp_path):
    db = tmp_path / "work.db"
    shutil.copy(DEFAULT_DB, db)
    c = connect(db)
    yield c
    c.close()


def dt(s):
    return datetime.fromisoformat(s)


def test_steps_come_from_ontology(con):
    assert [s["name"] for s in steps(load_graph(con))] == \
        ["step_produce", "step_inspect", "step_prep", "step_transport"]


def test_window_default_exception_closed_and_24h(con):
    d = date(2026, 12, 21)
    assert window(con, "QC_LAB", d) == (dt("2026-12-21T09:00"), dt("2026-12-21T18:00"))
    con.execute("INSERT INTO calendar_exception VALUES ('QC_LAB', '2026-12-21', '13:00', '18:00')")
    assert window(con, "QC_LAB", d)[0] == dt("2026-12-21T13:00")
    con.execute("INSERT INTO calendar_exception VALUES ('WAREHOUSE', '2026-12-21', NULL, NULL)")
    assert window(con, "WAREHOUSE", d) is None
    assert window(con, "", d) == (dt("2026-12-21T00:00"), dt("2026-12-22T00:00"))


def test_book_continues_next_day(con):
    assert book(con, "EQ-01", dt("2026-12-20T21:00"), 120) == (dt("2026-12-20T21:00"), dt("2026-12-21T09:00"))
    assert book(con, "QC_LAB", dt("2026-12-20T20:00"), 240) == (dt("2026-12-21T09:00"), dt("2026-12-21T13:00"))


def test_reference_plan(con):
    r = plan_order(con, "O-17")
    p = r.best
    assert r.shortage == 100 and r.status == "FEASIBLE"
    assert [(s.start, s.end) for s in p.steps] == [
        (dt("2026-12-20T18:00"), dt("2026-12-20T20:00")),   # 정비 끝난 뒤 2시간 생산
        (dt("2026-12-21T09:00"), dt("2026-12-21T13:00")),   # 검사실 개시를 기다림
        (dt("2026-12-21T13:00"), dt("2026-12-21T14:00")),
        (dt("2026-12-21T14:00"), dt("2026-12-21T17:00")),
    ]
    assert p.slack.total_seconds() == 3600


def test_plan_does_not_change_verdict(con):
    assert plan_order(con, "O-17").status == "FEASIBLE"
    assert decide(load_order_facts(con, "O-17")).verdict is Verdict.HOLD


def test_maintenance_delay_leaves_zero_slack(con):
    con.execute("UPDATE equipment SET available_from = '2026-12-20T22:00:00'")
    p = plan_order(con, "O-17").best
    assert p.feasible and p.slack.total_seconds() == 0 and p.steps[0].start == dt("2026-12-21T08:00")


def test_lab_closed_morning_is_infeasible_with_options(con):
    con.execute("INSERT INTO calendar_exception VALUES ('QC_LAB', '2026-12-21', '13:00', '18:00')")
    r = plan_order(con, "O-17")
    assert r.status == "INFEASIBLE" and r.best.arrival == dt("2026-12-21T21:00")
    assert r.options[0].startswith("분할 출고: 불가") and "21:00" in r.options[1]


def test_alternative_equipment_found_by_path(con):
    con.execute("INSERT INTO calendar_exception VALUES ('QC_LAB', '2026-12-21', '13:00', '18:00')")
    con.execute("INSERT INTO equipment VALUES ('EQ-02', '2라인 조립기', 'P-01', 30, 'RUNNING', "
                "'2026-12-20T00:00:00')")
    con.execute("INSERT INTO work_calendar VALUES ('EQ-02', '08:00', '22:00')")
    r = plan_order(con, "O-17")
    assert [p.equipment for p in r.candidates] == ["EQ-01", "EQ-02"]
    assert r.best.equipment == "EQ-02" and r.best.arrival == dt("2026-12-20T21:20")


def test_down_equipment_excluded(con):
    con.execute("UPDATE equipment SET status = 'DOWN'")
    r = plan_order(con, "O-17")
    assert r.best is None and r.status == "INFEASIBLE" and r.candidates[0].excluded == "설비 고장"


def test_no_shortage_skips_production_and_inspection(con):
    con.execute("UPDATE allocation SET quantity = 200")
    r = plan_order(con, "O-17")
    assert r.shortage == 0 and [s.name for s in r.best.steps] == ["step_prep", "step_transport"]


def test_multi_day_production(con):
    con.execute("UPDATE allocation SET quantity = 700")
    r = plan_order(con, "O-17")
    assert r.shortage == 500 and r.best.steps[0].end == dt("2026-12-21T14:00")
    assert r.best.arrival == dt("2026-12-21T22:00") and r.status == "INFEASIBLE"

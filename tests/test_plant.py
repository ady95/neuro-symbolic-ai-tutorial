"""31장: 설비 지식그래프 — 현재 장착 부품 추론, 품질 제외 규칙, 계획 재계산."""
import shutil
from datetime import date

import pytest
from rdflib import Literal
from rdflib.namespace import XSD

from nsai.facts import DEFAULT_DB, connect
from nsai.plant import (CURRENT_PARTS, CURRENT_PARTS_NOT_EXISTS, check_equipment, exclusions,
                        extend_plant, load_graph)
from nsai.planning import plan_order


@pytest.fixture
def con(tmp_path):
    db = tmp_path / "work.db"
    shutil.copy(DEFAULT_DB, db)
    c = connect(db)
    extend_plant(c)
    yield c
    c.close()


def test_base_db_untouched():
    c = connect(DEFAULT_DB)
    assert [r[0] for r in c.execute("SELECT equipment_id FROM equipment")] == ["EQ-01"]
    c.close()


def test_current_part_is_latest_installation(con):
    ev = check_equipment(load_graph(con))["EQ-03"].evidence
    assert "현재 토크 드라이버 = L-2615 (MT-07, 2026-12-18 장착)" in ev


def test_two_query_forms_agree(con):
    g = load_graph(con)
    a = Literal("2026-12-20", datatype=XSD.date)
    slow = sorted((str(r.eq), str(r.ptype), str(r.lot)) for r in g.query(CURRENT_PARTS_NOT_EXISTS,
                                                                          initBindings={"asof": a}))
    fast = sorted((str(r.eq), str(r.ptype), str(r.lot)) for r in g.query(CURRENT_PARTS.replace("ASOF", "2026-12-20")))
    assert slow == fast and len(fast) == 6


def test_reference_exclusions(con):
    ex = exclusions(con)
    assert set(ex) == {"EQ-02"} and "SN-01" in ex["EQ-02"] and "MT-03" in ex["EQ-02"]


def test_recalled_part_excluded_even_with_good_lots(con):
    c = check_equipment(load_graph(con))["EQ-02"]
    assert "최근 로트 LOT-1219-2(2026-12-19) 불량률 0.6%" in c.evidence and not c.usable


def test_old_bad_lot_does_not_exclude(con):
    assert check_equipment(load_graph(con))["EQ-03"].usable      # 12-17 로트 1.8%, 최신 0.5%


def test_notice_after_asof_ignored(con):
    assert set(exclusions(con, asof=date(2026, 12, 14))) == set()     # SN-01은 12-15부터


def test_installation_after_asof_ignored(con):
    # 12-18 교체는 12-17 기준으로는 아직 일어나지 않은 일 → 그날 EQ-03은 L-2607 장착 중 + 최근 로트 1.8%
    reasons = check_equipment(load_graph(con), asof=date(2026, 12, 17))["EQ-03"].reasons
    assert any("L-2607" in r for r in reasons) and any("1.8%" in r for r in reasons)


def test_plan_switches_when_excluded(con):
    assert plan_order(con, "O-17").best.equipment == "EQ-02"
    r = plan_order(con, "O-17", exclude=exclusions(con))
    assert r.best.equipment == "EQ-03" and f"{r.best.arrival:%m-%d %H:%M}" == "12-20 20:30"
    assert [p.excluded != "" for p in r.candidates] == [False, True, False]


def test_counterexamples(con):
    con.execute("DELETE FROM part_install WHERE event_id = 'MT-07'")
    assert set(exclusions(con)) == {"EQ-02", "EQ-03"}
    assert plan_order(con, "O-17", exclude=exclusions(con)).best.equipment == "EQ-01"
    con.execute("INSERT INTO part_install VALUES ('MT-07', 'EQ-03', '2026-12-18', '토크 드라이버', "
                "'L-2615', '복구')")
    con.execute("INSERT INTO part_install VALUES ('MT-08', 'EQ-02', '2026-12-19', '토크 드라이버', "
                "'L-2615', '교체')")
    assert exclusions(con) == {}
    con.execute("UPDATE production_lot SET defect_rate = 1.2 WHERE lot_id = 'LOT-1219-3'")
    assert set(exclusions(con)) == {"EQ-03"}

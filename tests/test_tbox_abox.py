"""8장: 손으로 쓴 A-Box가 기준 사례 수치와 DB에서 만든 그래프와 일치하는가."""
import sys
from pathlib import Path

from nsai.kg import order_context, build_graph

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "ch08"))
import tbox_abox as t  # noqa: E402


def test_handwritten_abox_matches_base_case():
    g = t.load(t.TBOX, t.ABOX)
    (r,) = list(g.query(t.O17))
    assert (str(r.customer), int(r.qty), int(r.onHand), int(r.allocated), int(r.safety)) == \
        ("A기업", 1000, 1500, 300, 300)
    assert (int(r.available), int(r.shortage)) == (900, 100)
    assert list(g.query(t.APPROVAL)) == []


def test_handwritten_abox_agrees_with_db_graph(con):
    ctx = order_context(build_graph(con), "O-17")
    (r,) = list(t.load(t.TBOX, t.ABOX).query(t.O17))
    assert ctx["quantity"] == int(r.qty) and ctx["overdue_days"] == 120


def test_direct_type_query_misses_vip():
    g = t.load(t.TBOX, t.ABOX)
    assert [str(r.name) for r in g.query(t.CUSTOMERS_DIRECT)] == ["B상사"]
    assert [str(r.name) for r in g.query(t.CUSTOMERS_PATH)] == ["A기업", "B상사"]

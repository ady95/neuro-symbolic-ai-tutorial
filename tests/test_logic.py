"""11장: 전칭 문장과 그 역을 그래프(모델)에서 검사한다."""
import sys
from pathlib import Path

from nsai.kg import AMC, build_graph

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "ch11"))
import logic  # noqa: E402


def test_implication_truth_table():
    assert [logic.implies(p, q) for p, q in [(1, 1), (1, 0), (0, 1), (0, 0)]] == [1, 0, 1, 1]


def test_vip_implies_customer_but_not_converse(con):
    g = build_graph(con)
    assert logic.check_forall(g, AMC.VIPCustomer, AMC.Customer) == []
    assert logic.check_forall(g, AMC.Customer, AMC.VIPCustomer) == ["B상사"]


def test_transitive_subclass_reaches_party(con):
    g = build_graph(con)
    assert {logic.label(g, x) for x in logic.instances(g, AMC.Party)} >= {"A기업", "B상사"}

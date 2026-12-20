"""9장: 공리·정책·행동이 각자의 자리에 있고, 조회는 상태를 바꾸지 않는다."""
import sys
from pathlib import Path

from rdflib import Graph

from nsai.actions import run_action
from nsai.facts import load_order_facts
from nsai.kg import ONTOLOGY
from nsai.policy import decide

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "ch09"))
import operational as op  # noqa: E402


def test_statements_live_where_classified():
    t = Graph().parse(ONTOLOGY, format="turtle")
    assert all(found(t) for _, _, found in op.STATEMENTS)


def test_query_is_side_effect_free_action_is_not(con):
    for _ in range(2):
        decide(load_order_facts(con, "O-17"))
    assert op.approval_rows(con) == 0
    outcomes = [run_action(con, "request", "O-17", a).outcome for a in ("U-LEE", "U-KIM", "U-KIM")]
    assert outcomes == ["BLOCKED", "DONE", "DUPLICATE"]
    assert op.approval_rows(con) == 1

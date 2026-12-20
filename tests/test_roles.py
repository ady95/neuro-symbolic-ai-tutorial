"""7장: 역할이 갈라진 주문에서 연체 기준이 계약 당사자로 잡히는가."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "ch07"))
import roles  # noqa: E402


def test_flat_table_misses_payer_overdue():
    assert roles.flat_overdue_check("O-21").endswith("통과")


def test_graph_uses_contract_party():
    g = roles.graph()
    assert roles.graph_overdue_check(g, "O-21") == "B홀딩스 연체 100일 → 승인 필요"
    assert roles.graph_overdue_check(g, "O-17") == "A기업 연체 120일 → 승인 필요"

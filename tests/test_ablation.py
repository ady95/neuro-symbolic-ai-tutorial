"""37장: 평가 세트의 정답과, LLM 없이 계산되는 구성 요소 제거 효과."""
import sys
from collections import Counter
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "ch37"))
import ablation as A  # noqa: E402
from nsai.facts import load_order_facts  # noqa: E402
from nsai.kg import build_graph  # noqa: E402
from nsai.pipeline import resolve_order  # noqa: E402
from nsai.policy import decide  # noqa: E402


@pytest.fixture(scope="module")
def dbs(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("abl")
    out = {cid: A.work_db(tmp, cid, mods) for cid, _, mods, _ in A.CASES}
    yield out
    for c in out.values():
        c.close()


def test_gold_distribution(dbs):
    golds = {cid: decide(load_order_facts(c, "O-17")).verdict.value for cid, c in dbs.items()}
    assert Counter(golds.values()) == {"HOLD": 9, "ALLOW": 4, "REJECT": 3}
    assert golds["E06"] == "ALLOW" and golds["E07"] == "HOLD"           # 89일 / 90일 경계
    assert golds["E13"] == "ALLOW" and golds["E14"] == "HOLD"           # 900 / 901 경계


def test_unknown_overdue_as_zero_allows(dbs):
    for cid in ("E08", "E16"):
        f = load_order_facts(dbs[cid], "O-17")
        assert f.overdue_days is None and decide(f).verdict.value == "HOLD"
        assert decide(f.with_changes(overdue_days=0)).verdict.value == "ALLOW"


def test_string_resolution_vs_ontology(dbs):
    con = dbs["E01"]
    g = build_graph(con)
    req = {"customer": "주식회사 에이", "product": "제어 모듈", "quantity": 1000}
    assert resolve_order(con, req).order_id is None                    # 문자열 정규화로는 못 찾음
    assert A.identify(g, req, "주식회사 에이에서 주문한 제어 모듈 1,000개") == "O-17"
    req = {"customer": None, "ship_to": "평택공장", "product": "P-01", "quantity": 1000}
    assert A.identify(g, req, "평택공장으로 갈 P-01 1000개") == "O-17"


def test_grade():
    assert A.grade("ALLOW", "HOLD") == "잘못된 허용"
    assert A.grade("모름", "ALLOW") == "멈춤"
    assert A.grade("HOLD", "ALLOW") == "불필요한 보류"
    assert A.grade("HOLD", "REJECT") == "기타 오류"
    assert A.grade("HOLD", "HOLD") == "정답"

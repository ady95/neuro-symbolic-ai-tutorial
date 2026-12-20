"""6장: 역량 질문의 답과 네 가지 지식 표현의 일치."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "ch06"))
import krr  # noqa: E402


def test_competency_answers(con):
    got = {q: a for q, _, a in krr.answer_all(con)}
    assert got["O-17의 주문자는 누구인가?"] == "A기업"
    assert got["P-01의 가용 재고는 몇 개인가?"].startswith("900")
    assert got["O-17의 승인 상태는 무엇인가?"] == "NOT_FOUND"
    assert got["O-17을 지금 출고할 수 있는가?"].startswith("HOLD")


def test_four_representations_agree():
    vip = dict(krr.FACTS)
    std = dict(krr.FACTS, grade="STANDARD")
    fns = (krr.as_rules, krr.as_frames, krr.as_logic, krr.as_graph)
    assert [fn(vip)[0] for fn in fns] == [True] * 4
    saved = krr.FRAMES["A기업"]["instance_of"]
    krr.FRAMES["A기업"]["instance_of"] = "고객"
    try:
        assert [fn(std)[0] for fn in fns] == [False] * 4
    finally:
        krr.FRAMES["A기업"]["instance_of"] = saved

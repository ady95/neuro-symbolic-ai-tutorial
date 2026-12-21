"""39장: 출발점 진단, 섀도 운영 대조, RAG 질문 로그."""
from collections import Counter

import pytest

from nsai.adoption import COMPANIES, QUESTIONS, direction, first_task, rag_vs_engine, shadow, sheet_id_coverage
from nsai.maintenance import history


@pytest.fixture(scope="module")
def records():
    return history()


def test_first_tasks():
    assert sheet_id_coverage() == pytest.approx(0.3)
    tasks = [first_task(c)[0] for c in COMPANIES]
    assert tasks[0].startswith("식별자와 별칭 정비")
    assert tasks[1].startswith("섀도 운영")
    assert tasks[2].startswith("질문 로그에서 판정 질문 분리")


def test_shadow_disagreements(records):
    rows = shadow(records)
    dis = [x for x in rows if x.gold]
    assert len(rows) == 60 and len(dis) == 14
    assert Counter(x.gold for x in dis) == {"기존 시스템 오류": 5, "암묵지": 4, "데이터 지연": 2,
                                            "규정 위반": 2, "확인 누락": 1}
    assert Counter(direction(x) for x in dis) == {"엔진이 더 엄격": 7, "엔진이 더 느슨": 7}
    assert not any(x.gold == "엔진 오류" for x in dis)


def test_legacy_errors_are_version_mismatches(records):
    dis = [x for x in shadow(records) if x.gold]
    legacy = {x.record.order_id for x in dis if x.record.version != x.engine.policy_version}
    assert legacy == {x.record.order_id for x in dis if x.gold == "기존 시스템 오류"}


def test_looser_cases_are_explained(records):
    looser = [x for x in shadow(records) if x.gold and direction(x) == "엔진이 더 느슨"]
    assert {x.gold for x in looser} == {"기존 시스템 오류", "암묵지"}


def test_rag_vs_engine(records):
    assert Counter(k for _, k, _, _ in QUESTIONS) == {"판정": 9, "정보": 8, "행동": 3}
    bad = {oid for oid, rag, eng, _ in rag_vs_engine(records) if rag != eng}
    assert bad == {"H-001", "H-021", "H-012", "H-056"}

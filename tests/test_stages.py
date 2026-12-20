"""26장: 단계 계약과 실패 반환 — LLM 없이 해석·설명을 바꿔 끼워 검사한다."""
import shutil

import pytest

from nsai.facts import DEFAULT_DB, ApprovalState, connect, load_order_facts
from nsai.llm import parse_json
from nsai.stages import Limits, Status, check_request, engine_explain, run_staged

TEXT = "A사 P-01 1,000개 건, 연체 예외 승인 요청 넣어줘"


def req(**kw):
    base = {"customer": "A사", "ship_to": None, "product": "P-01", "quantity": 1000,
            "due": None, "intent": "실행", "ambiguous": []}
    return {**base, **kw}


@pytest.fixture
def con(tmp_path):
    db = tmp_path / "work.db"
    shutil.copy(DEFAULT_DB, db)
    c = connect(db)
    yield c
    c.close()


def run(con, r, text=TEXT, **kw):
    kw.setdefault("explain", engine_explain)
    return run_staged(con, text, "U-KIM", interpret=lambda t: r, **kw)


def approvals(con):
    return con.execute("SELECT COUNT(*) FROM approval").fetchone()[0]


def test_check_request_contract():
    assert check_request(req()) == []
    assert check_request(req(intent="출고")) != []
    assert check_request(req(quantity="1,000")) != []
    assert check_request(req(quantity=True)) != []
    assert check_request(["A사"]) == ["JSON 객체가 아님"]


def test_execute_ok(con):
    r = run(con, req())
    assert r.status is Status.OK
    assert [s.stage for s in r.stages] == ["해석", "식별", "조회", "판정", "실행", "설명"]
    assert r.actions[0].outcome == "DONE" and approvals(con) == 1
    assert r.llm_calls == 0                       # 해석·설명을 바꿔 끼웠으므로


def test_query_intent_never_executes(con):
    r = run(con, req(intent="조회"))
    assert r.status is Status.OK and r.actions == [] and approvals(con) == 0


def test_unknown_name_asks(con):
    r = run(con, req(customer="C기업", quantity=500), "C기업 P-01 500개 출고 가능해?")
    assert r.status is Status.ASK and "C기업" in r.message
    assert r.stages[-1].stage == "식별"


def test_no_party_asks(con):
    r = run(con, req(customer=None, product="제어 모듈"), "제어 모듈 1,000개 출고 가능해?")
    assert r.status is Status.ASK and "고객" in r.message


def test_out_of_scope_stops(con):
    r = run(con, req(intent="기타", customer=None, product=None, quantity=None))
    assert r.status is Status.STOP and len(r.stages) == 1


def test_broken_json_retries_then_stops(con):
    calls = []

    def bad(text):
        calls.append(text)
        return parse_json("출고 가능 여부를 확인해 보겠습니다.")

    r = run_staged(con, TEXT, "U-KIM", interpret=bad, explain=engine_explain,
                   limits=Limits(parse_attempts=2))
    assert r.status is Status.STOP and len(calls) == 2 and r.stages[0].attempts == 2


def test_contract_violation_then_recovery(con):
    answers = iter([req(quantity="1,000"), req()])
    r = run_staged(con, TEXT, "U-KIM", interpret=lambda t: next(answers), explain=engine_explain)
    assert r.status is Status.OK and r.stages[0].attempts == 2


def flaky(k):
    n = {"calls": 0}

    def load(con, oid):
        n["calls"] += 1
        f = load_order_facts(con, oid)
        return f.with_changes(approval=ApprovalState.LOOKUP_FAILED) if n["calls"] <= k else f
    return load


@pytest.mark.parametrize("k,status,made", [(0, Status.OK, 1), (2, Status.OK, 1),
                                           (3, Status.DEGRADED, 0), (4, Status.DEGRADED, 0)])
def test_lookup_retry_cap(con, k, status, made):
    r = run(con, req(), load=flaky(k), limits=Limits(lookup_attempts=3))
    look = next(s for s in r.stages if s.stage == "조회")
    assert look.attempts == min(k + 1, 3)
    assert r.status is status and approvals(con) == made


def test_degraded_lookup_blocks_execution_even_with_db_failure(con):
    con.execute("ALTER TABLE approval DROP COLUMN kind")
    r = run(con, req())
    assert r.status is Status.DEGRADED and r.actions == []
    assert "불완전" in next(s for s in r.stages if s.stage == "실행").reason


def test_unexpected_error_becomes_stop(con):
    con.execute("ALTER TABLE approval RENAME TO approval_offline")
    r = run(con, req())
    assert r.status is Status.STOP and r.stages[-1].stage == "식별"


def test_bad_explanation_falls_back(con):
    r = run(con, req(intent="조회"),
            explain=lambda d, e: "주문 O-17은 가용 재고 950개로 50개가 부족합니다.")
    s = r.stages[-1]
    assert s.stage == "설명" and s.status is Status.DEGRADED
    assert "가용 900개" in r.message              # 판정 원문으로 대체


def test_explain_exception_falls_back(con):
    def boom(d, e):
        raise TimeoutError
    r = run(con, req(intent="조회"), explain=boom)
    assert r.status is Status.DEGRADED and "R1-재고" in r.message

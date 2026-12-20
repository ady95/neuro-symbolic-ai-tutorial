from nsai.actions import available_actions, run_action
from nsai.facts import ApprovalState, load_order_facts
from nsai.policy import Verdict, decide


def test_request_then_duplicate(con):
    r = run_action(con, "request", "O-17", "U-KIM")
    assert r.outcome == "DONE"
    assert load_order_facts(con, "O-17").approval is ApprovalState.REQUESTED
    again = run_action(con, "request", "O-17", "U-KIM")
    assert again.outcome == "DUPLICATE"
    assert con.execute("SELECT COUNT(*) FROM approval WHERE order_id='O-17'").fetchone()[0] == 1


def test_permission_blocks(con):
    r = run_action(con, "request", "O-17", "U-LEE")
    assert r.outcome == "BLOCKED" and "권한 없음" in r.detail
    assert load_order_facts(con, "O-17").approval is ApprovalState.NOT_FOUND


def test_stale_screen_is_rechecked(con):
    assert available_actions(con, "O-17", "U-KIM")[0]["enabled"]
    con.execute("INSERT INTO approval VALUES ('AP-900','O-17','OVERDUE_EXCEPTION','REQUESTED','영업본부장')")
    r = run_action(con, "request", "O-17", "U-KIM")
    assert r.outcome == "BLOCKED" and "이미 요청" in r.detail


def test_lookup_failure_blocks_request(con):
    con.execute("DROP TABLE approval")
    r = run_action(con, "request", "O-17", "U-KIM")
    assert r.outcome == "BLOCKED" and "재조회" in r.detail


def test_approval_resolves_r2_but_not_shortage(con):
    run_action(con, "request", "O-17", "U-KIM")
    assert run_action(con, "approve", "O-17", "U-PARK").outcome == "DONE"
    d = decide(load_order_facts(con, "O-17"))
    rules = {f.rule: f.verdict for f in d.findings}
    assert rules["R2-연체"] is Verdict.ALLOW and d.verdict is Verdict.HOLD
    assert run_action(con, "ship", "O-17", "U-LEE").outcome == "BLOCKED"


def test_ship_when_all_clear(con):
    con.execute("UPDATE allocation SET quantity = 200")
    run_action(con, "request", "O-17", "U-KIM")
    run_action(con, "approve", "O-17", "U-PARK")
    assert run_action(con, "ship", "O-17", "U-LEE").outcome == "DONE"
    status = con.execute("SELECT status FROM sales_order WHERE order_id='O-17'").fetchone()[0]
    assert status == "SHIPPED"

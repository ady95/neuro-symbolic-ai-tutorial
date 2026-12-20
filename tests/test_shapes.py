"""13장: SHACL 형상 검사와 정책 엔진의 경계값 일치."""
import pytest

from nsai.facts import load_order_facts
from nsai.kg import build_graph
from nsai.policy import Verdict, check_overdue
from nsai.shapes import blocking, validate


def _o17_warning(con):
    return [i for i in validate(build_graph(con)) if i.focus == "order_O-17" and not i.path]


def test_base_case_has_only_overdue_warning(con):
    issues = validate(build_graph(con))
    assert not blocking(issues)
    assert [i.focus for i in issues] == ["order_O-17"]
    assert "120일" in issues[0].message


@pytest.mark.parametrize("days, warned, verdict", [
    (89, False, Verdict.ALLOW), (90, True, Verdict.HOLD), (91, True, Verdict.HOLD)])
def test_shacl_and_policy_agree_on_boundary(con, days, warned, verdict):
    con.execute("UPDATE receivable SET overdue_days = ? WHERE customer_id = 'C-001'", (days,))
    con.commit()
    assert bool(_o17_warning(con)) is warned
    assert check_overdue(load_order_facts(con, "O-17")).verdict is verdict


def test_approved_clears_warning(con):
    con.execute("INSERT INTO approval VALUES ('AP-900', 'O-17', 'OVERDUE_EXCEPTION', "
                "'APPROVED', '영업본부장')")
    con.commit()
    assert not _o17_warning(con)


def test_missing_overdue_blocks_before_policy(con):
    con.execute("DELETE FROM receivable WHERE customer_id = 'C-001'")
    con.commit()
    issues = blocking(validate(build_graph(con)))
    assert [(i.focus, i.path) for i in issues] == [("customer_C-001", "overdueDays")]


def test_vip_passes_customer_class_constraint(con):
    # sh:class는 데이터 그래프의 rdfs:subClassOf를 따라간다 — VIPCustomer도 Customer로 통과
    assert not [i for i in validate(build_graph(con)) if i.path == "orderedBy"]


def test_zero_quantity_and_non_customer_orderer(con):
    con.execute("INSERT INTO sales_order VALUES ('O-90', 'C-002', 'S-02', 'P-01', 0, 1, "
                "'2026-12-23', 'RECEIVED')")
    con.execute("INSERT INTO sales_order VALUES ('O-91', 'P-01', 'S-02', 'P-01', 10, 1, "
                "'2026-12-23', 'RECEIVED')")
    con.commit()
    got = {(i.focus, i.path) for i in blocking(validate(build_graph(con)))}
    assert got == {("order_O-90", "quantity"), ("order_O-91", "orderedBy")}

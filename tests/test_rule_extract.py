"""19장: 빈 값은 실행 변환을 막고, 지어낸 숫자는 원문 대조로 걸린다."""
import sys
from pathlib import Path

import pytest

from nsai.knowledge import load_doc

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "ch19"))
import rule_extract as rx  # noqa: E402


def test_null_value_blocks_compile():
    with pytest.raises(rx.Incomplete):
        rx.compile_rule({"conditions": [{"field": "consecutive_overdue_days", "op": ">=",
                                         "value": None, "source_text": "장기간"}]})


def test_invented_number_detected():
    rule = {"conditions": [{"field": "consecutive_overdue_days", "op": ">=", "value": 180}]}
    assert rx.numbers_not_in_source(rule, load_doc("여신관리규정")) == [180]
    rule90 = {"conditions": [{"field": "overdue_days", "op": ">=", "value": 90}]}
    assert rx.numbers_not_in_source(rule90, load_doc("여신관리규정")) == []


def test_replay_rules_agree_except_standard_approved(monkeypatch):
    monkeypatch.setenv("NSAI_REPLAY", "1")
    out = rx.extract_rules()
    compiled = []
    for r in out["rules"]:
        try:
            compiled.append((r["effect"], rx.compile_rule(r)))
        except rx.Incomplete:
            pass
    assert rx.r2_from_rules(compiled, {"overdue_days": 89, "customer_grade": "STANDARD",
                                       "approval_status": "NOT_FOUND"}) == "ALLOW"
    assert rx.r2_from_rules(compiled, {"overdue_days": 90, "customer_grade": "VIP",
                                       "approval_status": "NOT_FOUND"}) == "HOLD"
    assert len(rx.uncovered(out["rules"], load_doc("여신관리규정"))) == 2

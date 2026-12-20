"""18장: 식별자 연결은 사업자번호만 자동, 동명·사업장은 검토로."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "ch18"))
import schema_draft as sd  # noqa: E402


def test_link_decisions():
    got = {a: (d, t) for a, d, t, _ in sd.link(sd.CRM_ACCOUNTS, sd.ERP_CUSTOMERS)}
    assert got["CRM-0091"] == ("AUTO", "C-001")
    assert got["CRM-0092"][0] == "REVIEW"           # 평택공장 = 사업장
    assert got["CRM-0201"] == ("REVIEW", "")        # 동명 2곳
    assert got["CRM-0300"][0] == "NEW"


def test_naive_link_is_silently_wrong():
    naive = dict(sd.naive_link(sd.CRM_ACCOUNTS, sd.ERP_CUSTOMERS))
    assert naive["CRM-0092"] == "C-001" and naive["CRM-0201"] == "C-005"


def test_schema_fks_and_replay_draft(monkeypatch):
    monkeypatch.setenv("NSAI_REPLAY", "1")
    facts = sd.schema_facts(sd.crm_db())
    assert len(facts["fks"]) == 3
    draft = sd.llm_draft(sd.CRM_DDL)
    cols = {r["column"].split(".")[-1] for r in draft["relations"]}
    assert {"parent_id", "account_id"} <= cols

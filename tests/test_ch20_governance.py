"""20장: 필수 검사를 건너뛴 제안은 반영되지 않는다 (검수 반영)."""
import importlib.util
from pathlib import Path

import pytest

from nsai.facts import connect

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def gov():
    spec = importlib.util.spec_from_file_location("ch20_governance", ROOT / "ch20" / "governance.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_without_java_nothing_is_ready(gov, monkeypatch):
    monkeypatch.setattr(gov.shutil, "which", lambda name: None)
    con = connect()
    results = {r["id"]: r for r in gov.run_pipeline(con)}
    con.close()
    assert all(r["verdict"] != "READY" for r in results.values())
    assert results["P1"]["verdict"] == "INCOMPLETE"
    assert results["P3"]["verdict"] == "INCOMPLETE"
    assert any(s == ("논리 일관성", "SKIP", "Java 런타임 없음") for s in results["P1"]["stages"])


def test_with_java_only_p1_ready(gov):
    if gov.shutil.which("java") is None:
        pytest.skip("Java 런타임 없음")
    con = connect()
    results = {r["id"]: r["verdict"] for r in gov.run_pipeline(con)}
    con.close()
    assert results == {"P1": "READY", "P2": "REJECT", "P3": "REJECT", "P4": "REJECT", "P5": "NEEDS_DECISION"}

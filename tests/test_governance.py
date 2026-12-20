"""20장: 4단계 검증 결과와 승인된 변경만 반영."""
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "ch20"))
import governance as gv  # noqa: E402


@pytest.mark.skipif(shutil.which("java") is None, reason="Java 런타임 필요")
def test_pipeline_verdicts(con):
    got = {r["id"]: r["verdict"] for r in gv.run_pipeline(con)}
    assert got == {"P1": "READY", "P2": "REJECT", "P3": "REJECT", "P4": "REJECT", "P5": "NEEDS_DECISION"}


def test_source_stage_rejects_invented_number():
    p4 = next(p for p in gv.PROPOSALS if p["id"] == "P4")
    assert gv.stage_source(p4)[0] == "FAIL"


def test_only_ready_and_approved_applied(tmp_path, monkeypatch):
    monkeypatch.setattr(gv, "OUT", tmp_path)
    fake = [{"id": "P1", "title": "", "verdict": "READY"}, {"id": "P5", "title": "", "verdict": "NEEDS_DECISION"},
            {"id": "P2", "title": "", "verdict": "REJECT"}]
    log = {e["proposal"]: e["applied"] for e in gv.apply_approved(fake)}
    assert log == {"P1": True, "P5": False, "P2": False}
    assert "paymentStatus" in (tmp_path / "amc_v0.3.ttl").read_text(encoding="utf-8")

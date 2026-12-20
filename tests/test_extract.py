"""3장: 정규식 추출의 한계를 고정한다 (LLM 결과는 replay로 재생)."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "ch03"))
import extract  # noqa: E402


def test_regex_misses_korean_particle_and_number_words():
    assert extract.regex_extract(extract.MESSAGES[0])["product"] is None   # 'P-01을' — 조사
    assert extract.regex_extract(extract.MESSAGES[1])["quantity"] is None  # '천 개'


def test_llm_replay_keeps_ambiguity(monkeypatch):
    monkeypatch.setenv("NSAI_REPLAY", "1")
    out = extract.llm_extract(extract.MESSAGES[4])
    assert extract.v(out["quantity"]) is None
    assert any("지난번" in a for a in out["ambiguous"])

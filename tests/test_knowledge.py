"""PART 4: 지식 후보의 인용 검사와 16장 재생 결과."""
import sys
from pathlib import Path

from nsai.knowledge import Candidate, extract, load_doc, quote_found

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "ch16"))
import acquisition  # noqa: E402


def test_quote_must_be_verbatim():
    text = load_doc("여신관리규정")
    ok = Candidate("rule", "r", "", "연체일이 90일 이상인 거래처의 주문은 별도 승인 없이는 출고할 수 없다.", "x")
    paraphrase = Candidate("rule", "r", "", "연체 90일 넘으면 승인 없이 출고 불가", "x")
    assert quote_found(ok, text)
    assert not quote_found(paraphrase, text)


def test_ch16_replay_covers_gold(monkeypatch):
    monkeypatch.setenv("NSAI_REPLAY", "1")
    text = load_doc(acquisition.DOC)
    cands, questions = extract(acquisition.DOC)
    assert all(quote_found(c, text) for c in cands)
    assert all(any(acquisition.covers(c, kw) for c in cands) for _, kw in acquisition.GOLD)
    assert any("장기간" in q for q in questions)

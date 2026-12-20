"""17장: 출처 위치 찾기와 입금 상태 구분."""
import sys
from pathlib import Path

from nsai.knowledge import load_doc, locate

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "ch17"))
import doc_extract as de  # noqa: E402


def test_locate_returns_section_and_offsets():
    text = load_doc("출고업무매뉴얼")
    where = locate("입금 예정 통보는 입금 완료로 보지 않는다.", text)
    assert where["section"] == "4. 결제 조건 확인"
    assert text[where["start"]:where["end"]] == "입금 예정 통보는 입금 완료로 보지 않는다."
    assert locate("입금 예정이 확인되면 출고한다.", text) is None


def test_payment_states_must_be_separate():
    assert de.can_ship_merged(True) is True
    assert de.can_ship_separated("NOTICED") is False
    assert de.can_ship_separated("CONFIRMED") is True


def test_replay_candidates_all_sourced(monkeypatch):
    monkeypatch.setenv("NSAI_REPLAY", "1")
    for doc in de.DOCS:
        text = load_doc(doc)
        cands, _ = de.extract_with_ontology(doc, de.ontology_labels())
        assert cands and all(locate(c["quote"], text) for c in cands)

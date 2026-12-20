"""33장: 번호판 후보에 형식 제약 적용 (모의 인식기)."""
from collections import Counter

from nsai.plate import accept, constrained, greedy, load_formats, simulate

BASE, FULL = load_formats(), load_formats(with_region=True)


def P(*cols):
    """'8:0.6 B:0.3 3:0.1' 꼴 문자열을 자리 후보로."""
    return [[(t, float(p)) for t, p in (x.split(":") for x in c.split())] for c in cols]


NEW_OK = ["1:0.9 7:0.1", "2:0.9 Z:0.1", "3:0.9 8:0.1", "가:0.9 거:0.1",
          "4:0.9 A:0.1", "5:0.9 S:0.1", "6:0.9 8:0.1", "7:0.9 1:0.1"]


def test_formats_from_ontology():
    assert [f.name for f in BASE] == ["FMT_NEW", "FMT_OLD"]
    assert {f.name: len(f.slots) for f in FULL} == {"FMT_NEW": 8, "FMT_OLD": 7, "FMT_REGION": 8}
    assert next(f for f in FULL if f.name == "FMT_REGION").order[0] == "Region"


def test_invalid_char_corrected():
    pos = P(*NEW_OK[:4], "B:0.6 4:0.3 9:0.1", *NEW_OK[5:])
    assert greedy(pos).text == "123가B567"
    r = constrained(pos, BASE)
    assert r.text == "123가4567" and r.fmt == "FMT_NEW"
    assert abs(r.weakest - 0.75) < 1e-9                    # 허용 후보 4(0.3), 9(0.1) 안에서의 비중


def test_valid_confusion_not_corrected():
    pos = P(*NEW_OK[:4], "8:0.6 3:0.4", *NEW_OK[5:])      # 정답 3이지만 8도 형식에 맞다
    assert constrained(pos, BASE).text == "123가8567"


def test_dropped_digit_read_as_old_format():
    pos = P(*NEW_OK[1:])                                  # 첫 숫자 누락 → 7자리
    assert constrained(pos, BASE).fmt == "FMT_OLD"


def test_rare_format_rejected_without_knowledge():
    pos = P("전남:0.7 전북:0.3", *NEW_OK[1:3], "아:0.9 어:0.1", *NEW_OK[4:])
    assert constrained(pos, BASE).text is None
    assert constrained(pos, FULL).text == "전남23아4567"
    assert accept(constrained(pos, BASE), 0.0) is None


def test_region_format_requires_business_hangul():
    pos = P("전남:0.7 전북:0.3", *NEW_OK[1:3], "가:0.9 거:0.1", *NEW_OK[4:])
    assert constrained(pos, FULL).text is None


def test_threshold():
    pos = P(*NEW_OK[:4], "B:0.6 4:0.2 9:0.2", *NEW_OK[5:])
    assert accept(constrained(pos, BASE), 0.4) == "123가4567"
    assert accept(constrained(pos, BASE), 0.6) is None     # 4와 9가 반반


def test_simulation_is_deterministic():
    s = simulate()
    assert Counter(x.fmt for x in s) == {"FMT_NEW": 702, "FMT_OLD": 258, "FMT_REGION": 40}
    assert sum(greedy(x.pos).text == x.truth for x in s) == 850
    assert sum(constrained(x.pos, FULL).text == x.truth for x in s) == 867

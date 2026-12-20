"""1장: 인식기 단독은 형식 위반을 내고, 규칙을 더하면 보정되거나 사람 확인으로 멈춘다."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "ch01"))
import two_paradigms as tp  # noqa: E402


def test_pattern_only_vs_combined():
    m = tp.train()
    got = {}
    for name, imgs in tp.LABELS.items():
        pattern = "".join(tp.recognize(m, v)[0][0] for v in imgs)
        got[name[:2]] = (pattern, tp.combined(m, imgs)[0])
    assert got == {"L1": ("P-01", "P-01"), "L2": ("P-O1", "P-01"), "L3": ("P-0I", "P-01"),
                   "L4": ("P-0-", "P-0?"), "L5": ("P-07", "P-07")}
    assert tp.rule_check("P-07") == "제품 목록에 없음"

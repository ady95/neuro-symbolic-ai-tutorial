"""35장 선택 실습: 합만 보고 숫자 분류기 학습 (numpy·scikit-learn이 없으면 건너뜀)."""
import sys
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("sklearn")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "ch35"))
import digit_sum as D  # noqa: E402


@pytest.fixture(scope="module")
def split():
    return D.data()


def test_rule_tables():
    assert D.S_OF[3, 4] == 7 and (D.S_OF == 9).sum() == 10 and (D.S_OF == 0).sum() == 1


def test_one_per_digit(split):
    _, _, ytr, _ = split
    a = D.one_per_digit(ytr, 0)
    assert sorted(ytr[a]) == list(range(10))


def test_learns_digits_from_sums_only(split):
    Xtr, Xte, ytr, yte = split
    idx = D.pairs(1000, len(Xtr), np.random.default_rng(36 * 100 + 1000))
    m = D.train_from_sums(Xtr, ytr, idx, 36)
    test_idx = D.pairs(500, len(Xte), np.random.default_rng(0))
    s_acc, d_acc = D.evaluate(Xte, yte, test_idx, m)
    assert d_acc > 0.9 and s_acc > 0.9
    prod = np.multiply.outer(np.arange(10), np.arange(10))
    assert D.evaluate(Xte, yte, test_idx, m, rule=prod)[0] > 0.9          # 규칙만 바꿔 곱셈

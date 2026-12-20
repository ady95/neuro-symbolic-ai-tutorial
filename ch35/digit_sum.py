"""35장 선택 실습: 손글씨 숫자 두 개의 합 — 합만 보고 숫자 분류기를 학습한다 (DeepProbLog의 원리).

추가 패키지: pip install numpy scikit-learn   (8×8 손글씨 숫자 1,797장이 scikit-learn에 들어 있다)

    A 지도 학습      숫자 라벨로 학습 (비교 기준, 라벨이 있다면의 상한)
    B 합 + 규칙      숫자 라벨 없이 합만 본다. 규칙 sum(X, Y, S) :- digit(X, A), digit(Y, B), S = A + B 로
                     P(S) = Σ_{A+B=S} p(A|x)·p(B|y) 를 계산하고 -log P(S)를 줄인다
    C 합을 직접      두 이미지를 이어 붙여 합(0~18)을 바로 맞히는 신경망 (규칙 없음)

    python ch35/digit_sum.py
"""
import sys

import numpy as np
from sklearn.datasets import load_digits
from sklearn.model_selection import train_test_split
from sklearn.neural_network import MLPClassifier

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

SIZES = (50, 200, 1000, 3000)
SEED = 35
SEEDS = (35, 36, 37, 38, 39)


def data(seed: int = SEED):
    d = load_digits()
    X = d.data / 16.0
    return train_test_split(X, d.target, test_size=0.33, random_state=seed, stratify=d.target)


def pairs(n: int, pool: int, rnd: np.random.Generator):
    return rnd.integers(0, pool, size=(n, 2))


def softmax(z):
    z = z - z.max(axis=1, keepdims=True)
    e = np.exp(z)
    return e / e.sum(axis=1, keepdims=True)


class Digit:
    """숫자 분류기 p(숫자 | 이미지) — 은닉층 하나의 작은 신경망 (64 → 32 → 10), Adam으로 학습."""

    def __init__(self, seed: int):
        r = np.random.default_rng(seed)
        self.params = [r.normal(0, 0.3, (64, 32)), np.zeros(32), r.normal(0, 0.3, (32, 10)), np.zeros(10)]
        self.m = [np.zeros_like(w) for w in self.params]
        self.v = [np.zeros_like(w) for w in self.params]
        self.t = 0

    def forward(self, X):
        W1, b1, W2, b2 = self.params
        h = np.tanh(X @ W1 + b1)
        return h, softmax(h @ W2 + b2)

    def grads(self, X, h, dz):
        """dz = 손실의 출력 로짓 기울기 (행마다)."""
        W2 = self.params[2]
        dh = (dz @ W2.T) * (1 - h ** 2)
        n = len(X)
        return [X.T @ dh / n, dh.mean(axis=0), h.T @ dz / n, dz.mean(axis=0)]

    def adam(self, gs, lr=0.01, b1=0.9, b2=0.999):
        self.t += 1
        for i, g in enumerate(gs):
            self.m[i] = b1 * self.m[i] + (1 - b1) * g
            self.v[i] = b2 * self.v[i] + (1 - b2) * g * g
            mh, vh = self.m[i] / (1 - b1 ** self.t), self.v[i] / (1 - b2 ** self.t)
            self.params[i] -= lr * mh / (np.sqrt(vh) + 1e-8)

    def predict(self, X):
        return self.forward(X)[1].argmax(axis=1)


STEPS, BATCH = 3000, 32


def batches(n, seed):
    r = np.random.default_rng(seed)
    for _ in range(STEPS):
        yield r.integers(0, n, size=min(BATCH, n))


def train_supervised(X, y, idx, seed):
    m = Digit(seed)
    Xi, yi = X[idx.ravel()], y[idx.ravel()]
    for bt in batches(len(Xi), seed):
        h, p = m.forward(Xi[bt])
        m.adam(m.grads(Xi[bt], h, p - np.eye(10)[yi[bt]]))
    return m


S_OF = np.add.outer(np.arange(10), np.arange(10))           # S_OF[a, b] = a + b


def train_from_sums(X, y, idx, seed, rule=S_OF, anchors=None):
    """숫자 라벨은 쓰지 않는다. 쌍의 결과(합)만 본다. anchors가 있으면 그 이미지들만 숫자 라벨을 쓴다."""
    m = Digit(seed)
    X1, X2 = X[idx[:, 0]], X[idx[:, 1]]
    s = rule[y[idx[:, 0]], y[idx[:, 1]]]                      # 관찰 가능한 것은 이 값뿐
    for bt in batches(len(idx), seed):
        mask = (rule[None, :, :] == s[bt, None, None]).astype(float)  # 결과 s를 만드는 (a, b) 쌍
        h1, p1 = m.forward(X1[bt])
        h2, p2 = m.forward(X2[bt])
        joint = p1[:, :, None] * p2[:, None, :] * mask       # 규칙을 만족하는 증명들의 확률
        ps = joint.sum(axis=(1, 2)) + 1e-12                  # P(s) = 증명 확률의 합
        q1 = joint.sum(axis=2) / ps[:, None]                 # P(a | s) — 규칙이 알려 준 '그럴듯한 숫자'
        q2 = joint.sum(axis=1) / ps[:, None]
        g1 = m.grads(X1[bt], h1, p1 - q1)                    # -log P(s)의 기울기 (두 이미지 몫을 더한다)
        g2 = m.grads(X2[bt], h2, p2 - q2)
        g = [a + b for a, b in zip(g1, g2)]
        if anchors is not None:
            Xa, ya = X[anchors], y[anchors]
            ha, pa = m.forward(Xa)
            g = [a + b for a, b in zip(g, m.grads(Xa, ha, pa - np.eye(10)[ya]))]
        m.adam(g)
    return m


def one_per_digit(y, seed):
    """숫자마다 한 장씩, 라벨을 아는 이미지 10장."""
    r = np.random.default_rng(seed)
    return np.array([r.choice(np.flatnonzero(y == d)) for d in range(10)])


def train_direct(X, y, idx, seed):
    Xp = np.hstack([X[idx[:, 0]], X[idx[:, 1]]])
    s = y[idx[:, 0]] + y[idx[:, 1]]
    return MLPClassifier(hidden_layer_sizes=(128,), max_iter=2000, random_state=seed).fit(Xp, s)


def evaluate(Xte, yte, test_idx, model=None, direct=None, rule=S_OF):
    truth = rule[yte[test_idx[:, 0]], yte[test_idx[:, 1]]]
    if direct is not None:
        pred = direct.predict(np.hstack([Xte[test_idx[:, 0]], Xte[test_idx[:, 1]]]))
        return (pred == truth).mean(), None
    d = model.predict(Xte)
    pred = rule[d[test_idx[:, 0]], d[test_idx[:, 1]]]
    return (pred == truth).mean(), (d == yte).mean()


def fmt(v):
    return f"{np.mean(v):6.1%}"


def converged(accs):
    """숫자 정확도 90% 이상이면 수렴으로 본다."""
    return sum(a >= 0.9 for a in accs)


def main():
    Xtr, Xte, ytr, yte = data()
    rnd = np.random.default_rng(SEED)
    test_idx = pairs(2000, len(Xte), rnd)
    k = len(SEEDS)
    print(f"=== 데이터: 학습 이미지 {len(Xtr)}장, 평가 이미지 {len(Xte)}장, 평가 쌍 {len(test_idx)}개")
    print(f"\n=== 실습 1: 학습 쌍 수별 합 정확도 — 시드 {k}개 평균, B는 숫자 정확도 90% 이상을 수렴으로 셈")
    print(f"  {'학습 쌍':>6}  {'A 숫자 라벨':<10}{'B 합 + 규칙':<20}{'B2 합 + 규칙 + 라벨 10장':<24}{'C 합을 직접'}")
    keep = None
    for n in SIZES:
        res = {key: [] for key in ("A", "B", "Bd", "B2", "B2d", "C")}
        for seed in SEEDS:
            idx = pairs(n, len(Xtr), np.random.default_rng(seed * 100 + n))
            res["A"].append(evaluate(Xte, yte, test_idx, train_supervised(Xtr, ytr, idx, seed))[0])
            mb = train_from_sums(Xtr, ytr, idx, seed)
            b = evaluate(Xte, yte, test_idx, mb)
            res["B"].append(b[0])
            res["Bd"].append(b[1])
            b2 = evaluate(Xte, yte, test_idx, train_from_sums(Xtr, ytr, idx, seed, anchors=one_per_digit(ytr, seed)))
            res["B2"].append(b2[0])
            res["B2d"].append(b2[1])
            res["C"].append(evaluate(Xte, yte, test_idx, direct=train_direct(Xtr, ytr, idx, seed))[0])
            if n == 1000 and b[1] >= 0.9 and keep is None:
                keep = mb
        print(f"  {n:>6}  {fmt(res['A'])}    {fmt(res['B'])} (수렴 {converged(res['Bd'])}/{k})   "
              f"{fmt(res['B2'])} (수렴 {converged(res['B2d'])}/{k})       {fmt(res['C'])}")
    print("  살펴본 실패 사례: 숫자 t를 t-1·t+1로 번갈아 읽는 해 — 두 이미지의 오차가 상쇄되면 합이 맞는다")

    print("\n=== 실습 2: 규칙만 바꾸기 — 합으로 배운 숫자 분류기(B, 1,000쌍)로 곱셈")
    prod = np.multiply.outer(np.arange(10), np.arange(10))
    acc, _ = evaluate(Xte, yte, test_idx, keep, rule=prod)
    print(f"  곱 정확도 {acc:.1%} (곱셈 예시를 하나도 보지 않음)")
    print("  C(합을 직접 맞히는 신경망)는 숫자를 따로 내지 않으므로 곱셈에 다시 쓸 수 없다")

    print("\n=== 실습 3: 정확한 추론의 비용 — 결과 하나를 설명하는 증명(숫자 조합) 수")
    for k in (1, 2, 3, 4):
        print(f"  {k}자리 수 두 개의 합: 가능한 숫자 조합 {10 ** (2 * k):,}개 (이미지 {2 * k}장)")
    counts = [int((S_OF == s).sum()) for s in range(19)]
    print(f"  한 자리 합에서 결과별 증명 수: {dict(enumerate(counts))}")


if __name__ == "__main__":
    main()

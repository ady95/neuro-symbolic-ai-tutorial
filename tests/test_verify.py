from nsai.policy import POLICY_VERSION, decide
from nsai.verify import verify_explanation


def test_correct_explanation_passes(o17):
    d = decide(o17)
    assert verify_explanation(d, f"O-17은 가용 900개로 100개 부족해 보류입니다. {POLICY_VERSION}").ok


def test_unknown_number_detected(o17):
    chk = verify_explanation(decide(o17), "가용 재고 950개로 50개 부족해 보류입니다.")
    assert not chk.ok and "950" in chk.problems[0]


def test_flipped_verdict_detected(o17):
    assert not verify_explanation(decide(o17), "승인만 받으면 바로 출고 가능합니다.").ok


def test_expired_policy_citation_detected(o17):
    assert not verify_explanation(decide(o17), "shipment-policy/2025-06-01에 따라 보류입니다.").ok


def test_rule_level_pass_word_is_not_final_verdict(o17):
    """규칙 하나가 통과했다는 말은 최종 판정어가 아니다 (첫 버전의 오탐)."""
    assert verify_explanation(decide(o17), "품질 조건은 허용 판정이며, 전체는 보류입니다.").ok


def test_known_limit_swapped_numbers_pass(o17):
    """한계: 판정 결과에 있는 숫자를 엉뚱한 항목에 붙이면 잡지 못한다."""
    assert verify_explanation(decide(o17), "안전 재고 900개, 가용 재고 300개라서 보류입니다.").ok


# ---- 24장: 구조화 대조
from nsai.verify import check_claims, expected_claims  # noqa: E402


def test_expected_claims_o17(o17):
    e = expected_claims(decide(o17))
    assert e["available"] == 900 and e["shortage"] == 100 and e["approval"] == "기록 없음"
    assert e["hold_reasons"] == ["연체", "재고"]


def test_swapped_number_caught_by_structure(o17):
    chk = check_claims(decide(o17), {"verdict": "보류", "available": 300})
    assert not chk.ok and "available" in chk.problems[0]


def test_unknown_approval_reworded_as_waiting_caught(o17):
    assert not check_claims(decide(o17), {"verdict": "보류", "approval": "대기 중"}).ok


def test_wrong_hold_reason_caught(o17):
    chk = check_claims(decide(o17), {"verdict": "보류", "hold_reasons": ["품질"]})
    assert not chk.ok and "품질" in chk.problems[0]


def test_silence_is_not_error_unless_required(o17):
    d = decide(o17)
    assert check_claims(d, {"verdict": "보류"}).ok
    assert not check_claims(d, {"verdict": "보류"}, required=("verdict", "hold_reasons")).ok

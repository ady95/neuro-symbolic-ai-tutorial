"""도입 전략 — 출발점 진단, 섀도 운영(shadow mode) 대조, RAG 질문 로그 분석 (39장).

섀도 운영: 새 시스템이 판정만 하고 실행은 하지 않는다. 같은 주문을 사람이 실제로 어떻게
처리했는지와 대조해, 불일치마다 원인을 분류한다. 모든 자료는 합성이다.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass

from .maintenance import Record, decide_with, load_registry, policy_for
from .policy import Decision, Verdict

# ---------------------------------------------------------------- 실습 1: 출발점 진단
# 가: 영업 담당자별 엑셀 거래처 목록을 모은 것 (고객 ID 열이 일부만 채워져 있다)
SHEET_ROWS = [
    ("C-001", "A기업"), ("", "A사"), ("", "주식회사 에이"), ("", "(주)A기업"), ("C-002", "B상사"),
    ("", "B상사 본사"), ("", "비상사"), ("C-003", "C정밀"), ("", "C정밀(주)"), ("", "씨정밀"),
    ("C-004", "D테크"), ("", "디테크"), ("C-005", "E산업"), ("", "E산업 평택"), ("", "이산업"),
    ("C-006", "F전자"), ("", "F전자㈜"), ("", "에프전자"), ("", "A기업 평택공장"), ("", "B상사"),
]


@dataclass
class Company:
    name: str
    profile: str
    id_coverage: float        # 고객 식별자가 채워진 비율
    rules_written: bool       # 판정 규칙이 문서·코드로 정리되어 있는가
    decision_log: bool        # 과거 판정·처리 기록이 남아 있는가
    question_log: bool        # 사용자 질문 로그가 남아 있는가


def sheet_id_coverage(rows=SHEET_ROWS) -> float:
    return sum(1 for cid, _ in rows if cid) / len(rows)


COMPANIES = [
    Company("가 제조", "업무 규칙은 담당자 경험, 거래처는 엑셀", sheet_id_coverage(), False, False, False),
    Company("나 제조", "ERP·여신 시스템 운영, 출고 판단은 담당자", 1.0, True, True, False),
    Company("다 제조", "규정 문서 RAG 챗봇 운영 중", 1.0, True, False, True),
]


def first_task(c: Company) -> tuple[str, str, str]:
    """(첫 과제, 근거, 성공 기준). 위에서부터 먼저 걸리는 조건이 첫 과제다."""
    if c.id_coverage < 0.95:
        return ("식별자와 별칭 정비 (10장)",
                f"고객 식별자 보유율 {c.id_coverage:.0%} — 무엇을 판정할지부터 특정할 수 없음",
                "판정 대상 고객의 식별자 보유율 100%, 별칭 충돌 0건")
    if c.question_log and not c.decision_log:
        return ("질문 로그에서 판정 질문 분리, 판정은 엔진으로 (22·25장)",
                "RAG가 문서 검색으로 판정까지 답하고 있음",
                "판정 질문의 엔진 처리 비율과 RAG 답변과의 불일치 원인 목록")
    if c.decision_log:
        return ("섀도 운영 — 실행 없이 판정만, 기존 처리와 대조",
                "규칙과 처리 기록이 있어 새 판정을 과거 처리와 바로 비교할 수 있음",
                "불일치 전부 원인 분류, 엔진 오류 0건, 엔진이 더 느슨한 사례 전부 설명")
    return ("규칙 문서화 (16~20장)", "규칙이 문서로 없음", "핵심 판정 규칙 문서화와 책임자 지정")


# ---------------------------------------------------------------- 실습 2: 섀도 운영
CATEGORIES = ["암묵지", "데이터 지연", "규정 위반", "확인 누락", "기존 시스템 오류", "엔진 오류"]

# 담당자 처리가 시스템 판정과 다른 주문: 주문 → (실제 처리, 메모, 정답 분류)
# 실제 처리는 SHIPPED / HELD / REJECTED. 여기 없는 주문은 당시 시스템 판정대로 처리했다.
OVERRIDES = {
    "H-009": ("SHIPPED", "안전 재고에서 100개 당겨서 출고함. 물류팀장 구두 확인.", "암묵지"),
    "H-016": ("SHIPPED", "늘 하던 대로 안전 재고 절반까지는 써서 맞춤.", "암묵지"),
    "H-018": ("SHIPPED", "품질팀 종이 성적서로 합격 확인 후 출고. 시스템 입력은 다음 날 됨.", "데이터 지연"),
    "H-028": ("SHIPPED", "QC 합격 결과를 메일로 받음. 시스템에는 아직 안 올라온 상태였음.", "데이터 지연"),
    "H-024": ("SHIPPED", "영업본부장님께 전화로 승인 받음. 승인 시스템 기록은 나중에 하기로.", "규정 위반"),
    "H-034": ("SHIPPED", "본부장님 구두 승인으로 출고.", "규정 위반"),
    "H-012": ("SHIPPED", "연체 없는 고객이라 바로 출고.", "확인 누락"),
    "H-033": ("HELD", "최근 클레임이 많은 고객이라 출고 전 영업팀 확인 받기로 함.", "암묵지"),
    "H-046": ("HELD", "월말 재고 실사 전이라 대량 출고는 실사 후로 미룸.", "암묵지"),
}
LEGACY_MEMO = "시스템 판정대로 처리."
_ACT = {Verdict.ALLOW: "SHIPPED", Verdict.HOLD: "HELD", Verdict.REJECT: "REJECTED"}


@dataclass
class ShadowRow:
    record: Record
    engine: Decision          # 판정일 기준 올바른 버전으로 엔진이 낸 판정
    human: str                # 실제 처리
    memo: str
    gold: str | None          # 불일치일 때 정답 분류


def shadow(records: list[Record]) -> list[ShadowRow]:
    g = load_registry()
    out = []
    for r in records:
        d = decide_with(r.facts, policy_for(g, r.received, r.decided))
        if r.order_id in OVERRIDES:
            human, memo, gold = OVERRIDES[r.order_id]
        else:
            human, memo, gold = _ACT[r.verdict], LEGACY_MEMO, None
        agree = human == _ACT[d.verdict]
        if not agree and gold is None:
            gold = "기존 시스템 오류"          # 사람은 당시 시스템을 따랐고, 그 시스템이 틀렸다(38장)
        out.append(ShadowRow(r, d, human, memo, None if agree else gold))
    return out


def direction(row: ShadowRow) -> str:
    """엔진이 사람보다 엄격한가(사람은 출고, 엔진은 막음) 느슨한가."""
    order = {"SHIPPED": 2, "HELD": 1, "REJECTED": 0}
    e, h = order[_ACT[row.engine.verdict]], order[row.human]
    return "엔진이 더 엄격" if e < h else "엔진이 더 느슨" if e > h else "같음"


def engine_reason(d: Decision) -> str:
    return "; ".join(f"{x.rule} {x.verdict.value}: {x.reason}" for x in d.findings if x.verdict is not Verdict.ALLOW) \
        or "모든 규칙 통과"


CLASSIFY_PROMPT = """출고 판정 시스템을 섀도 운영(판정만 하고 실행하지 않음)하며 담당자의 실제 처리와 대조했습니다.
각 불일치 항목의 원인을 아래 중 하나로 분류해 JSON으로만 답하세요.
- 암묵지: 문서화되지 않은 현장 관행이나 판단 기준을 따름
- 데이터 지연: 실제로는 확인된 사실이 시스템에 늦게 들어옴
- 규정 위반: 규정이 요구하는 절차(기록된 승인 등)를 거치지 않음
- 확인 누락: 시스템에 없는 정보를 확인하지 않고 있다고/없다고 가정함
- 기존 시스템 오류: 담당자는 당시 시스템 판정을 따랐으나 그 판정이 당시 규정과 다름
- 엔진 오류: 새 엔진의 판정이 틀림
참고: 연체 예외 승인은 승인 시스템에 기록되어야 효력이 있습니다.
{"items": [{"id": "주문 ID", "category": "분류", "reason": "한 줄"}]}"""


def classify_payload(rows: list[ShadowRow]) -> str:
    lines = []
    for x in rows:
        r = x.record
        lines.append(f"- {r.order_id}: 엔진 {x.engine.verdict.value} ({engine_reason(x.engine)}) / "
                     f"당시 시스템 사용 정책 {r.version} / 엔진 적용 정책 {x.engine.policy_version} / "
                     f"담당자 처리 {x.human} / 메모: {x.memo}")
    return "\n".join(lines)


# ---------------------------------------------------------------- 실습 3: RAG 질문 로그
# (질문, 정답 유형, RAG가 남긴 판정 — 판정 질문만, 관련 주문)
QUESTIONS = [
    ("연체 예외 승인은 누가 할 수 있나요?", "정보", None, None),
    ("VIP 거래처 기준이 뭐예요?", "정보", None, None),
    ("H-001 주문 출고 가능한가요?", "판정", "ALLOW", "H-001"),
    ("안전 재고는 왜 300개로 잡혀 있나요?", "정보", None, None),
    ("H-021 E산업 주문 내보내도 되나요?", "판정", "ALLOW", "H-021"),
    ("H-033 주문 출고해도 되죠?", "판정", "ALLOW", "H-033"),
    ("구두 승인도 효력이 있나요?", "정보", None, None),
    ("H-012 출고 가능 여부 알려 주세요.", "판정", "ALLOW", "H-012"),
    ("H-034 주문 승인 요청 올려 주세요.", "행동", None, "H-034"),
    ("연체일은 어떻게 계산하나요?", "정보", None, None),
    ("H-018 품질 확인 안 됐는데 나갈 수 있어요?", "판정", "HOLD", "H-018"),
    ("규정 제5판에서 바뀐 게 뭐예요?", "정보", None, None),
    ("H-040 주문 거절된 이유가 뭔가요?", "판정", "REJECT", "H-040"),
    ("H-016 출고 처리해 주세요.", "행동", None, "H-016"),
    ("H-025 C정밀 주문 출고 가능해요?", "판정", "HOLD", "H-025"),
    ("분할 출고는 언제 가능한가요?", "정보", None, None),
    ("H-047 F전자 주문 승인 상태 확인 후 출고 가능한지 알려 주세요.", "판정", "HOLD", "H-047"),
    ("H-009 주문 재고 부족분 생산 요청 넣어 주세요.", "행동", None, "H-009"),
    ("H-056 A기업 주문 출고 가능해요?", "판정", "HOLD", "H-056"),
    ("품질 검사 결과는 어디서 보나요?", "정보", None, None),
]

QUESTION_PROMPT = """사내 출고 업무 챗봇에 들어온 질문을 아래 중 하나로 분류해 JSON으로만 답하세요.
- 정보: 규정·용어·절차에 대한 설명을 원함 (특정 주문의 결론이 필요 없음)
- 판정: 특정 주문이 출고 가능한지, 왜 그런 결론인지를 원함
- 행동: 승인 요청·출고 처리·생산 요청 등 시스템에 무언가를 실행해 달라고 함
{"items": [{"no": 번호, "type": "정보|판정|행동"}]}"""

_OID = re.compile(r"H-\d{3}")


def question_payload() -> str:
    return "\n".join(f"{i}. {q}" for i, (q, *_rest) in enumerate(QUESTIONS, 1))


def rag_vs_engine(records: list[Record]) -> list[tuple[str, str, str, str]]:
    """판정 질문에 대해 RAG가 남긴 판정과 엔진 판정을 비교: (주문, RAG, 엔진, 엔진 근거)."""
    g = load_registry()
    by_id = {r.order_id: r for r in records}
    out = []
    for q, kind, rag, oid in QUESTIONS:
        if kind != "판정":
            continue
        r = by_id[oid]
        d = decide_with(r.facts, policy_for(g, r.received, r.decided))
        out.append((oid, rag, d.verdict.value, engine_reason(d)))
    return out


def tally(labels: list[str]) -> dict[str, int]:
    return dict(Counter(labels).most_common())

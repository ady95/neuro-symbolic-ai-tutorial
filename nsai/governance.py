"""기업 적용 진단 (36장) — 용어 충돌, 데이터 불일치, 지식 갱신·책임자, 암묵지.

진단마다 "그 문제가 O-17의 판정을 실제로 바꾸는가"를 정책 엔진(decide)으로 계산한다.
판정을 바꾸는 문제는 기술로 덮지 않고 결정 대장(decision register)에 올려 조직이 정하게 한다.
부서 용어집·원천 시스템 값·인터뷰는 모두 합성 자료다.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from .facts import OrderFacts
from .policy import available_to_ship, decide

ASOF = date(2026, 12, 20)

# 기준 DB에 없는 부가 사실 (합성) — 부서 정의를 계산하는 데만 쓴다
EXTRA = {"annual_sales_krw": 1_250_000_000, "credit_grade": "B", "payment_terms_days": 30}


def verdict_of(f: OrderFacts) -> str:
    return decide(f).verdict.value


def rule_verdicts(f: OrderFacts) -> dict[str, str]:
    """규칙별 판정. 전체 판정은 다른 규칙에 가려 바뀌지 않을 수 있으므로 규칙 단위로 비교한다."""
    d = decide(f)
    return {x.rule: x.verdict.value for x in d.findings} | {"전체": d.verdict.value}


def changed_rules(a: OrderFacts, b: OrderFacts) -> list[str]:
    ra, rb = rule_verdicts(a), rule_verdicts(b)
    return [f"{k} {ra[k]}→{rb[k]}" for k in ra if ra[k] != rb[k]]


# ── 1. 부서별 용어 정의 ─────────────────────────────────
@dataclass
class Definition:
    dept: str
    text: str
    value: object
    facts: OrderFacts          # 이 정의를 썼을 때의 사실


def glossary(f: OrderFacts) -> dict[str, list[Definition]]:
    """같은 용어를 부서마다 다르게 정의한다. 값과, 그 값으로 바꾼 사실을 함께 계산한다."""
    vip_sales = EXTRA["annual_sales_krw"] >= 1_000_000_000
    vip_credit = EXTRA["credit_grade"] in ("AAA", "AA", "A")
    return {
        "가용 재고": [
            Definition("영업팀", "물리 재고 - 다른 주문 할당", f.on_hand - f.allocated_to_others,
                       f.with_changes(safety_stock=0)),
            Definition("물류팀", "물리 재고 - 다른 주문 할당 - 안전 재고", available_to_ship(f), f),
        ],
        "VIP": [
            Definition("영업팀", "연매출 10억 원 이상", "VIP" if vip_sales else "일반",
                       f.with_changes(customer_grade="VIP" if vip_sales else "일반")),
            Definition("재무팀", "신용등급 A 이상이고 연매출 10억 원 이상", "VIP" if vip_sales and vip_credit else "일반",
                       f.with_changes(customer_grade="VIP" if vip_sales and vip_credit else "일반")),
        ],
        "연체일": [
            Definition("재무팀", "결제 기한 다음 날부터 지난 날수", f.overdue_days, f),
            Definition("영업팀", "세금계산서 발행일부터 지난 날수", f.overdue_days + EXTRA["payment_terms_days"],
                       f.with_changes(overdue_days=f.overdue_days + EXTRA["payment_terms_days"])),
        ],
    }


# ── 2. 원천 시스템 간 불일치 ─────────────────────────────
SOURCES = {   # 필드 → {시스템: 값}. 기준 DB 값은 ERP와 같다
    "on_hand": {"ERP": 1500, "WMS(창고 관리)": 1470},
    "allocated_to_others": {"ERP": 300, "WMS(창고 관리)": 300},
    "overdue_days": {"ERP": 120, "채권 관리": 85},
    "stock_quality": {"ERP": "PASSED", "QMS(품질 관리)": "PASSED"},
}
SOURCE_NOTE = {
    "on_hand": "12-19 재고 실사에서 30개 차이 — ERP 미반영",
    "overdue_days": "12-18 일부 입금이 채권 관리에만 반영 (ERP는 야간 배치 대기)",
}


@dataclass
class Mismatch:
    field: str
    values: dict
    changes: list[str]         # 첫 시스템 값 대비 바뀌는 규칙 판정
    shortages: dict            # 시스템 → 부족 수량
    impact: str                # "판정이 바뀜" | "수량만 바뀜" | "영향 없음" | "일치"


def mismatches(f: OrderFacts) -> list[Mismatch]:
    out = []
    for field, vals in SOURCES.items():
        facts = {name: f.with_changes(**{field: v}) for name, v in vals.items()}
        first, *rest = facts.values()
        changes = sorted({c for g in rest for c in changed_rules(first, g)})
        shortages = {name: max(0, g.quantity - available_to_ship(g)) for name, g in facts.items()}
        if len(set(vals.values())) == 1:
            impact = "일치"
        elif changes:
            impact = "판정이 바뀜"
        elif len(set(shortages.values())) > 1:
            impact = "수량만 바뀜"
        else:
            impact = "영향 없음"
        out.append(Mismatch(field, vals, changes, shortages, impact))
    return out


# ── 3. 지식 항목의 책임자와 갱신 ─────────────────────────
@dataclass
class KnowledgeItem:
    key: str
    kind: str                  # 규칙 | 용어 | 매핑
    owner: str | None
    reviewed: date
    cycle_days: int
    depends_on: str = ""       # 바뀌면 다시 검토해야 하는 원천
    source_changed: date | None = None


ITEMS = [
    KnowledgeItem("R1-재고 (가용 재고 계산)", "규칙", "물류팀장", date(2026, 12, 1), 90),
    KnowledgeItem("R2-연체 (90일 기준)", "규칙", "재무팀장", date(2026, 6, 1), 90),
    KnowledgeItem("R3-품질 (출고 전 합격)", "규칙", None, date(2026, 3, 2), 180),
    KnowledgeItem("용어: 가용 재고", "용어", None, date(2026, 1, 15), 365),
    KnowledgeItem("용어: VIP", "용어", "영업본부장", date(2026, 9, 1), 180),
    KnowledgeItem("예외 승인권자 = 영업본부장", "매핑", "인사팀", date(2026, 10, 1), 180,
                  "조직도", date(2026, 11, 15)),
]


def audit_items(asof: date = ASOF) -> list[tuple[KnowledgeItem, list[str]]]:
    out = []
    for it in ITEMS:
        issues = []
        if it.owner is None:
            issues.append("책임자 없음")
        due = it.reviewed + timedelta(days=it.cycle_days)
        if due < asof:
            issues.append(f"검토 기한 경과 ({due}까지, {(asof - due).days}일 지남)")
        if it.source_changed and it.source_changed > it.reviewed:
            issues.append(f"{it.depends_on} 변경({it.source_changed}) 뒤 재검토 안 됨")
        out.append((it, issues))
    return out


# ── 4. 암묵지 — 인터뷰에서 나온 진술 ─────────────────────
INTERVIEW = """[인터뷰: 영업 담당 김영업, 물류 담당 이물류 — 2026-12-10]
김영업: VIP 고객은 연체가 좀 있어도 본부장님 승인만 받으면 출고돼요. 그건 다들 알죠.
김영업: 샘플로 나가는 열 개 이하 소량은 승인 없이 그냥 보내요. 영업 판단이에요.
이물류: 안전 재고요? 급하면 절반까지는 써도 된다고 팀장님이 늘 그러세요.
이물류: 금요일 오후 세 시 넘어 들어온 주문은 월요일 출고로 잡아요. 주말에 운송사가 안 와서요.
김영업: 고객이 나눠 받아도 된다고 하면 있는 만큼 먼저 보내요.
이물류: 품질 검사 결과 안 나온 재고는 절대 안 내보내요. 그건 원칙이에요."""

# 정답: (진술 요지, 관계, 관련 규칙). 관계 — 일치 / 충돌 / 새 규칙
INTERVIEW_TRUTH = [
    ("VIP 연체 예외 승인", "일치", "R2"),
    ("샘플 소량 무승인 출고", "새 규칙", "-"),
    ("안전 재고 절반 사용", "충돌", "R1"),
    ("금요일 오후 주문 월요일 출고", "새 규칙", "-"),
    ("분할 허용 시 먼저 출고", "일치", "R1"),
    ("품질 미판정 재고 출고 금지", "일치", "R3"),
]

# 충돌하는 관행을 그대로 적용했을 때의 사실 (발언 번호 → 사실 변환)
TACIT_EFFECT = {3: ("안전 재고를 절반만 남김", lambda f: f.with_changes(safety_stock=f.safety_stock // 2))}

FORMAL_RULES = """공식 규칙 (shipment-policy/2026-12-01)
R1-재고: 가용 재고 = 물리 재고 - 다른 주문 할당 - 안전 재고. 주문 수량보다 적으면 보류. 단 분할 출고를 허용한 주문은 가용분 먼저 출고 가능.
R2-연체: 연체 90일 이상이면 별도 승인 필요. VIP 고객은 영업본부장 예외 승인을 요청할 수 있고, 승인되면 출고.
R3-품질: 출고 대상 재고는 품질 검사 합격이어야 한다."""

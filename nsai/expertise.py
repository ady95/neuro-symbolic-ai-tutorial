"""전문가 역량 점검 — 문제 적합성 판단, 반례의 경계 도달률, 포트폴리오 집계 (40장)."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from rdflib import Graph, URIRef
from rdflib.namespace import OWL, RDF

from .facts import ApprovalState, OrderFacts
from .policy import OVERDUE_LIMIT_DAYS, available_to_ship

ROOT = Path(__file__).resolve().parent.parent

# ---------------------------------------------------------------- 실습 1: 온톨로지가 필요한 문제인가
CRITERIA = [
    ("식별", "같은 대상이 여러 이름·출처로 들어오는가"),
    ("관계", "판단하려면 여러 개체 사이의 관계를 따라가야 하는가"),
    ("변경", "규칙이 버전·예외·시행일과 함께 바뀌는가"),
    ("재현", "판단 근거를 나중에 재현하고 설명해야 하는가"),
    ("위험", "잘못된 판단이 실행으로 이어져 비용이 큰가"),
]


@dataclass
class Problem:
    name: str
    chapter: str
    answers: tuple[bool, bool, bool, bool, bool]   # CRITERIA 순서


PROBLEMS = [
    Problem("회의록 요약", "-", (False, False, False, False, False)),
    Problem("손글씨 숫자 합", "35장", (False, False, False, False, False)),
    Problem("사내 규정 FAQ 챗봇", "22·39장", (False, False, True, False, False)),
    Problem("번호판 인식", "33장", (False, False, True, True, False)),
    Problem("로봇 작업 계획", "34장", (False, True, False, False, True)),
    Problem("공장 품질 추적", "31장", (True, True, False, True, True)),
    Problem("세무 상담", "32장", (False, True, True, True, True)),
    Problem("출고 판정 O-17", "5~30장", (True, True, True, True, True)),
]


def recommend(p: Problem) -> tuple[int, str]:
    n = sum(p.answers)
    if n <= 1:
        return n, "온톨로지 과함 — LLM·RAG·코드 몇 줄"
    if n <= 3:
        return n, "경량 구조 — 형식 문법·결정표·장면 그래프"
    return n, "온톨로지 + 정책 엔진 + 검증"


# ---------------------------------------------------------------- 실습 2: 반례가 경계에 닿는가
Pred = Callable[[OrderFacts, int], bool]


def _over(f: OrderFacts, lim: int) -> bool:
    return f.overdue_days is not None and f.overdue_days >= lim


BOUNDARIES: list[tuple[str, str, Pred]] = [
    ("B01", "연체 = 기준-1일", lambda f, lim: f.overdue_days == lim - 1),
    ("B02", "연체 = 기준일", lambda f, lim: f.overdue_days == lim),
    ("B03", "연체 기록 없음", lambda f, lim: f.overdue_days is None),
    ("B04", "주문 = 가용", lambda f, lim: f.quantity == available_to_ship(f)),
    ("B05", "주문 = 가용+1", lambda f, lim: f.quantity == available_to_ship(f) + 1),
    ("B06", "기준 이상 + 승인 완료", lambda f, lim: _over(f, lim) and f.approval is ApprovalState.APPROVED),
    ("B07", "기준 이상 + 승인 거절", lambda f, lim: _over(f, lim) and f.approval is ApprovalState.REJECTED),
    ("B08", "기준 이상 + 요청 대기", lambda f, lim: _over(f, lim) and f.approval is ApprovalState.REQUESTED),
    ("B09", "기준 이상 + 승인 조회 실패", lambda f, lim: _over(f, lim) and f.approval is ApprovalState.LOOKUP_FAILED),
    ("B10", "기준 이상 + 승인 기록 충돌", lambda f, lim: _over(f, lim) and f.approval is ApprovalState.CONFLICT),
    ("B11", "기준 이상 + 일반 등급", lambda f, lim: _over(f, lim) and f.customer_grade != "VIP"),
    ("B12", "품질 미확인", lambda f, lim: f.stock_quality not in ("PASSED", "FAILED")),
    ("B13", "품질 불합격", lambda f, lim: f.stock_quality == "FAILED"),
]


def coverage(facts: list[OrderFacts], limit: int = OVERDUE_LIMIT_DAYS) -> set[str]:
    return {bid for bid, _, pred in BOUNDARIES if any(pred(f, limit) for f in facts)}


FIELDS = {"quantity": int, "allocated_to_others": int, "on_hand": int, "safety_stock": int,
          "overdue_days": (int, type(None)), "customer_grade": str, "stock_quality": str, "approval": str}
GRADES = {"VIP", "STANDARD"}
QUALITIES = {"PASSED", "FAILED", "UNKNOWN"}


def apply_case(base: OrderFacts, changes: dict) -> OrderFacts | None:
    """LLM이 제안한 변경을 기준 사실에 적용. 허용되지 않은 필드·값이면 None."""
    kw = {}
    for k, v in changes.items():
        if k not in FIELDS or isinstance(v, bool) or not isinstance(v, FIELDS[k]):
            return None
        if k == "approval":
            if v not in ApprovalState.__members__:
                return None
            v = ApprovalState[v]
        if (k == "customer_grade" and v not in GRADES) or (k == "stock_quality" and v not in QUALITIES):
            return None
        if isinstance(v, int) and v < 0:
            return None
        kw[k] = v
    return base.with_changes(**kw)


# ---------------------------------------------------------------- 실습 3: 포트폴리오 집계
def ontology_stats() -> list[tuple[str, int, int]]:
    out = []
    for p in sorted((ROOT / "ontology").glob("*.ttl")):
        g = Graph().parse(p)
        classes = len(set(g.subjects(RDF.type, OWL.Class)))
        props = len(set(g.subjects(RDF.type, OWL.ObjectProperty)) | set(g.subjects(RDF.type, OWL.DatatypeProperty)))
        out.append((p.name, classes, props))
    return out


def shacl_shapes() -> int:
    g = Graph().parse(ROOT / "ontology" / "amc_shapes.ttl")
    return len(set(g.subjects(RDF.type, URIRef("http://www.w3.org/ns/shacl#NodeShape"))))


def count_tests() -> dict[str, int]:
    out = {}
    for p in sorted((ROOT / "tests").glob("test_*.py")):
        n = len(re.findall(r"^def test_", p.read_text(encoding="utf-8"), re.M))
        out[p.stem.removeprefix("test_")] = n
    return out


def llm_chapters() -> list[str]:
    return sorted({p.parent.name for p in ROOT.glob("ch*/*.py")
                   if re.search(r"\bchat(_json)?\(", p.read_text(encoding="utf-8"))})

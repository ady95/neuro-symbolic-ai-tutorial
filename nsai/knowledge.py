"""LLM으로 문서에서 지식 후보를 추출하고, 출처를 검사한다 (PART 4: 16~20장).

지식 후보(Candidate)는 '공식 지식'이 아니다. 원문 인용이 확인되고, 검증과 승인을
거친 것만 온톨로지·정책에 반영한다(20장).
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .llm import chat_json

DOCS = Path(__file__).resolve().parent.parent / "data" / "docs"


@dataclass
class Candidate:
    kind: str                 # concept | relation | rule
    name: str                 # 짧은 이름
    statement: str            # 후보가 주장하는 내용 (LLM의 요약)
    quote: str                # 근거 원문 (글자 그대로)
    source: str               # 문서 이름
    status: str = "PROPOSED"  # PROPOSED | APPROVED | REJECTED
    issues: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def load_doc(name: str) -> str:
    return (DOCS / f"{name}.md").read_text(encoding="utf-8")


EXTRACT_PROMPT = """당신은 기업 문서에서 업무 지식 후보를 뽑는 도우미입니다.
문서에서 다음 세 종류를 찾아 JSON으로만 답하세요.
- concept: 업무 용어와 그 정의
- relation: 개념 사이의 관계 (예: 계약은 거래처와 맺는다)
- rule: 조건과 결과가 있는 업무 규칙, 예외, 시행일
각 항목의 quote에는 근거가 된 원문 문장을 한 글자도 바꾸지 말고 그대로 옮기세요.
문서에 없는 내용은 만들지 마세요. 의미가 불분명한 표현은 questions에 현업 확인 질문으로 적으세요.
{"candidates": [{"kind": "...", "name": "...", "statement": "...", "quote": "..."}],
 "questions": ["..."]}"""


def extract(doc_name: str, run: int = 0) -> tuple[list[Candidate], list[str]]:
    text = load_doc(doc_name)
    out = chat_json([{"role": "system", "content": EXTRACT_PROMPT + " " * run},
                     {"role": "user", "content": f"문서 이름: {doc_name}\n\n{text}"}])
    cands = [Candidate(c.get("kind", ""), c.get("name", ""), c.get("statement", ""),
                       c.get("quote", ""), doc_name) for c in out.get("candidates", [])]
    return cands, list(out.get("questions", []))


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().strip('"“”')


def quote_found(c: Candidate, text: str) -> bool:
    """인용문이 원문에 그대로 있는가 (공백 차이만 허용)."""
    q = _norm(c.quote)
    return bool(q) and q in _norm(text)

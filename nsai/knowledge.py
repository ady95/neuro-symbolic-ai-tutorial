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


def locate(quote: str, text: str) -> dict | None:
    """인용문의 위치(조항 제목, 글자 위치)를 찾는다. 없으면 None."""
    q = _norm(quote)
    flat, index = [], []                    # 공백을 하나로 접은 텍스트와 원래 위치
    prev_space = False
    for i, ch in enumerate(text):
        if ch.isspace():
            if prev_space:
                continue
            ch, prev_space = " ", True
        else:
            prev_space = False
        flat.append(ch)
        index.append(i)
    pos = "".join(flat).find(q)
    if not q or pos < 0:
        return None
    start, end = index[pos], index[pos + len(q) - 1] + 1
    heading = ""
    for line in text[:start].splitlines():
        if line.startswith("#"):
            heading = line.lstrip("# ").strip()
    return {"section": heading, "start": start, "end": end}


ONTOLOGY_HINT = """회사 온톨로지에 이미 있는 개념(클래스)과 관계:
{labels}
각 concept 후보에는 maps_to를 적으세요: 위 목록의 개념과 같으면 그 이름, 새 개념이면 "NEW".
비슷하지만 업무상 다른 개념은 하나로 합치지 말고 따로 적고, 차이를 statement에 쓰세요."""


def extract_with_ontology(doc_name: str, labels: list[str], run: int = 0) -> tuple[list[dict], list[str]]:
    """온톨로지 개념 목록을 함께 주고 추출한다. 후보마다 maps_to가 붙는다."""
    text = load_doc(doc_name)
    system = EXTRACT_PROMPT.replace('"quote": "..."}', '"quote": "...", "maps_to": "..."}') + "\n" \
        + ONTOLOGY_HINT.format(labels=", ".join(labels))
    out = chat_json([{"role": "system", "content": system + " " * run},
                     {"role": "user", "content": f"문서 이름: {doc_name}\n\n{text}"}])
    return list(out.get("candidates", [])), list(out.get("questions", []))

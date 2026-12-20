"""SHACL 형상으로 그래프를 검사한다 (13장).

OWL 추론기(12장)는 '모순'을 찾고, SHACL은 '조건 미충족'을 찾는다.
SHACL은 닫힌 세계로 검사하므로 값이 없으면 없는 것으로 본다.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from pyshacl import validate as _validate
from rdflib import Graph, Namespace
from rdflib.namespace import RDF

SHAPES = Path(__file__).resolve().parent.parent / "ontology" / "amc_shapes.ttl"
SH = Namespace("http://www.w3.org/ns/shacl#")


@dataclass(frozen=True)
class Issue:
    focus: str        # 예: order_O-17
    path: str         # 예: overdueDays (SPARQL 제약이면 빈 문자열)
    severity: str     # Violation | Warning
    message: str


def _short(node) -> str:
    return str(node).split("#")[-1] if node is not None else ""


def validate(g: Graph, shapes: Path = SHAPES) -> list[Issue]:
    sg = Graph().parse(shapes, format="turtle")
    _, report, _ = _validate(g, shacl_graph=sg, inference="none", advanced=True)
    issues = []
    for r in report.subjects(RDF.type, SH.ValidationResult):
        issues.append(Issue(_short(report.value(r, SH.focusNode)),
                            _short(report.value(r, SH.resultPath)),
                            _short(report.value(r, SH.resultSeverity)),
                            str(report.value(r, SH.resultMessage))))
    return sorted(issues, key=lambda i: (i.severity != "Violation", i.focus, i.path))


def blocking(issues: list[Issue]) -> list[Issue]:
    """판단 전에 멈춰야 하는 문제 — Violation만. Warning은 정책 엔진이 판정한다."""
    return [i for i in issues if i.severity == "Violation"]

"""OWL 추론기(HermiT, Owlready2 경유)로 그래프에서 '적혀 있지 않은 사실'을 끌어낸다 (12장).

RDFLib 그래프 → N-Triples 파일 → Owlready2 → HermiT → 추론된 rdf:type 트리플을 RDFLib로 되돌림.
HermiT는 Java로 실행되므로 Java 런타임이 필요하다.
"""
from __future__ import annotations

import tempfile
from dataclasses import dataclass
from pathlib import Path

from rdflib import OWL, RDF, XSD, Graph, Literal, URIRef

from .kg import AMC


@dataclass
class ReasoningResult:
    consistent: bool
    inferred: Graph            # 새로 추론된 rdf:type 트리플만
    message: str = ""


def for_hermit(g: Graph) -> Graph:
    """HermiT가 받지 않는 데이터 타입을 바꾼 사본.

    - xsd:date는 OWL 2 데이터 타입 목록에 없어 HermiT가 거부한다.
      분류 추론에는 날짜 값이 쓰이지 않으므로 xsd:dateTime으로 바꿔 넘긴다.
    - OWL 2 DL은 개체를 owl:NamedIndividual로 선언해야 개체로 다룬다.
      '아무개 rdf:type amc:VIPCustomer'만으로는 Owlready2가 개체 목록에 넣지 않는다.
    (둘 다 12장 실습에서 실제로 겪은 문제)
    """
    out = Graph()
    tbox = {OWL.Class, OWL.ObjectProperty, OWL.DatatypeProperty, OWL.Ontology}
    schema = {s for s, o in g.subject_objects(RDF.type) if o in tbox}
    obj_props = {s for s in g.subjects(RDF.type, OWL.ObjectProperty)}
    individuals = {s for s in g.subjects() if str(s).startswith(str(AMC)) and s not in schema}
    individuals |= {o for p in obj_props for o in g.objects(None, p)}
    for ind in individuals:
        out.add((ind, RDF.type, OWL.NamedIndividual))
    for s, p, o in g:
        if isinstance(o, Literal) and o.datatype == XSD.date:
            o = Literal(f"{o}T00:00:00", datatype=XSD.dateTime)
        elif o == XSD.date:
            o = XSD.dateTime
        out.add((s, p, o))
    return out


def reason(g: Graph) -> ReasoningResult:
    """HermiT로 분류(classification)와 일관성(consistency)을 검사한다."""
    import owlready2 as owl

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "kg.nt"
        for_hermit(g).serialize(path, format="nt", encoding="utf-8")
        world = owl.World()
        with open(path, "rb") as fh:
            onto = world.get_ontology("https://example.org/amc-kg").load(fileobj=fh, format="ntriples")
        try:
            with onto:
                owl.sync_reasoner_hermit(world, infer_property_values=False, debug=0)
        except owl.OwlReadyInconsistentOntologyError as e:
            return ReasoningResult(False, Graph(), f"논리적 모순: {type(e).__name__}")
        # Owlready2는 개체의 '가장 구체적인 클래스'만 저장한다. 상위 클래스까지 모두
        # 꺼내려면 INDIRECT_is_a(추론 후의 전체 조상 클래스)를 읽어야 한다.
        inferred = Graph()
        inferred.bind("amc", AMC)
        for ind in world.individuals():
            s = URIRef(ind.iri)
            if not str(s).startswith(str(AMC)):
                continue
            for c in ind.INDIRECT_is_a:
                iri = getattr(c, "iri", None)
                if iri and iri.startswith(str(AMC)) and (s, RDF.type, URIRef(iri)) not in g:
                    inferred.add((s, RDF.type, URIRef(iri)))
        return ReasoningResult(True, inferred)


def materialize(g: Graph) -> tuple[Graph, ReasoningResult]:
    """추론 결과를 합친 새 그래프. 원본 그래프는 바꾸지 않는다."""
    res = reason(g)
    out = Graph()
    for prefix, ns in g.namespaces():
        out.bind(prefix, ns)
    for t in g:
        out.add(t)
    for t in res.inferred:
        out.add(t)
    return out, res

"""6-1장: 용어 페이지의 예제가 본문 설명대로 동작하는지."""
import sys
from pathlib import Path

from rdflib import RDF

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "ch06"))
import terms  # noqa: E402

AMC = terms.AMC


def test_facts_are_five_triples():
    assert len(terms.load(terms.FACTS)) == 5


def test_query_filters_by_quantity():
    g = terms.load(terms.FACTS, terms.MORE_FACTS, terms.MEANING)
    assert [(str(r.name), int(r.qty)) for r in g.query(terms.QUERY)] == [("A기업", 1000)]
    g.set((AMC["order_O-17"], AMC.quantity, terms.load("amc:x amc:quantity 499 .").value(AMC.x, AMC.quantity)))
    assert list(g.query(terms.QUERY)) == []


def test_inference_needs_the_definition():
    fact = (AMC["customer_C-001"], RDF.type, AMC.Customer)
    g = terms.load(terms.FACTS, terms.MORE_FACTS, terms.MEANING)
    assert fact not in g and fact in terms.infer(g)
    assert fact not in g  # 원본은 그대로


def test_shape_finds_missing_quantity():
    g = terms.load(terms.FACTS, terms.MORE_FACTS, terms.MEANING)
    assert terms.check(g) == []
    g.remove((AMC["order_O-17"], AMC.quantity, None))
    assert len(terms.check(g)) == 1

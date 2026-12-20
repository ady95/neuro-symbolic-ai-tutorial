"""12장: OWL 추론기(HermiT) 테스트. Java 런타임이 없으면 건너뛴다."""
import shutil

import pytest
from rdflib import OWL, RDF, RDFS, Graph

from nsai.kg import AMC, build_graph, iri
from nsai.reasoning import for_hermit, materialize, reason

pytestmark = pytest.mark.skipif(shutil.which("java") is None, reason="Java 런타임 필요")


def _copy(g):
    out = Graph()
    for t in g:
        out.add(t)
    return out


def test_vip_customer_is_classified_as_customer(con):
    g = build_graph(con)
    a = iri("customer", "C-001")
    assert (a, RDF.type, AMC.Customer) not in g
    mg, res = materialize(g)
    assert res.consistent
    assert (a, RDF.type, AMC.Customer) in mg
    assert (a, RDF.type, AMC.Party) in mg


def test_hermit_copy_has_no_xsd_date(con):
    g = for_hermit(build_graph(con))
    assert not [o for o in g.objects() if getattr(o, "datatype", None) and o.datatype.endswith("#date")]


def test_disjoint_classes_make_inconsistency(con):
    g = _copy(build_graph(con))
    g.add((AMC.SuspendedCustomer, RDF.type, OWL.Class))
    g.add((AMC.SuspendedCustomer, RDFS.subClassOf, AMC.Customer))
    g.add((AMC.SuspendedCustomer, OWL.disjointWith, AMC.VIPCustomer))
    assert reason(g).consistent
    g.add((iri("customer", "C-001"), RDF.type, AMC.SuspendedCustomer))
    res = reason(g)
    assert not res.consistent
    assert "모순" in res.message


def test_missing_value_is_not_inconsistent(con):
    g = _copy(build_graph(con))
    g.remove((iri("customer", "C-001"), AMC.overdueDays, None))
    assert reason(g).consistent

"""제조 설비 지식그래프 — 부품·정비 이력·공급사 통지·생산 로트로 품질 이상 설비를 찾는다 (31장).

기준 DB는 그대로 두고, extend_plant()로 작업용 DB에 공장 데이터를 더한다.
(기준 DB에 설비를 추가하면 27·28·30장의 결과가 바뀌기 때문이다.)

    현재 장착 부품 = 설비·부품 종류별로 가장 늦은 장착 사건의 로트   (SPARQL, MAX 하위 질의)
    사용 중지      = 현재 장착 로트에 기준일 이전 공급사 통지가 있음
    불량률 초과    = 가장 최근 생산 로트의 불량률 > 규칙의 기준값
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path

from rdflib import RDF, Graph, Literal
from rdflib.namespace import XSD

from .kg import AMC, build_graph, iri

PLANT_TTL = Path(__file__).resolve().parent.parent / "ontology" / "plant.ttl"
ASOF = date(2026, 12, 20)

PLANT_SQL = """
CREATE TABLE part_install (event_id TEXT PRIMARY KEY, equipment_id TEXT, date TEXT,
                           part_type TEXT, lot TEXT, note TEXT);
CREATE TABLE supplier_notice (notice_id TEXT PRIMARY KEY, date TEXT, part_type TEXT, lot TEXT, content TEXT);
CREATE TABLE production_lot (lot_id TEXT PRIMARY KEY, equipment_id TEXT, date TEXT, defect_rate REAL);
"""

PLANT_ROWS = {
    "equipment": [
        ("EQ-02", "2라인 조립기", "P-01", 60, "RUNNING", "2026-12-20T00:00:00"),
        ("EQ-03", "3라인 조립기", "P-01", 40, "RUNNING", "2026-12-20T00:00:00"),
    ],
    "work_calendar": [("EQ-02", "08:00", "22:00"), ("EQ-03", "08:00", "22:00")],
    "part_install": [
        ("MT-01", "EQ-01", "2026-11-03", "토크 드라이버", "L-2588", "정기 교체"),
        ("MT-02", "EQ-01", "2026-11-03", "비전 센서", "V-310", "정기 교체"),
        ("MT-03", "EQ-02", "2026-11-20", "토크 드라이버", "L-2607", "라인 증설"),
        ("MT-04", "EQ-02", "2026-11-20", "비전 센서", "V-310", "라인 증설"),
        ("MT-05", "EQ-03", "2026-12-02", "토크 드라이버", "L-2607", "고장 수리"),
        ("MT-06", "EQ-03", "2026-12-02", "비전 센서", "V-322", "고장 수리"),
        ("MT-07", "EQ-03", "2026-12-18", "토크 드라이버", "L-2615", "통지 SN-01 대응 교체"),
    ],
    "supplier_notice": [
        ("SN-01", "2026-12-15", "토크 드라이버", "L-2607", "토크 편차 초과 — 사용 중지 권고"),
    ],
    "production_lot": [
        ("LOT-1219-1", "EQ-01", "2026-12-19", 0.4),
        ("LOT-1219-2", "EQ-02", "2026-12-19", 0.6),
        ("LOT-1217-3", "EQ-03", "2026-12-17", 1.8),
        ("LOT-1219-3", "EQ-03", "2026-12-19", 0.5),
    ],
}


def extend_plant(con) -> None:
    con.executescript(PLANT_SQL)
    for table, rows in PLANT_ROWS.items():
        for row in rows:
            con.execute(f"INSERT INTO {table} VALUES ({','.join('?' * len(row))})", row)
    con.commit()


def load_graph(con) -> Graph:
    g = build_graph(con)
    g.parse(PLANT_TTL, format="turtle")
    d = lambda s: Literal(s, datatype=XSD.date)  # noqa: E731
    for ev, eq, day, ptype, lot, note in con.execute("SELECT * FROM part_install"):
        n = iri("install", ev)
        g.add((n, RDF.type, AMC.PartInstallation))
        g.add((n, AMC.sourceId, Literal(ev)))
        g.add((n, AMC.onEquipment, iri("equipment", eq)))
        g.add((n, AMC.eventDate, d(day)))
        g.add((n, AMC.partType, Literal(ptype)))
        g.add((n, AMC.partLot, Literal(lot)))
    for nid, day, ptype, lot, content in con.execute("SELECT * FROM supplier_notice"):
        n = iri("notice", nid)
        g.add((n, RDF.type, AMC.SupplierNotice))
        g.add((n, AMC.sourceId, Literal(nid)))
        g.add((n, AMC.eventDate, d(day)))
        g.add((n, AMC.partType, Literal(ptype)))
        g.add((n, AMC.partLot, Literal(lot)))
        g.add((n, AMC.noticeText, Literal(content)))
    for lid, eq, day, rate in con.execute("SELECT * FROM production_lot"):
        n = iri("lot", lid)
        g.add((n, RDF.type, AMC.ProductionLot))
        g.add((n, AMC.sourceId, Literal(lid)))
        g.add((n, AMC.producedBy, iri("equipment", eq)))
        g.add((n, AMC.eventDate, d(day)))
        g.add((n, AMC.defectRate, Literal(rate, datatype=XSD.decimal)))
    return g


# 처음 쓴 형태 — '더 늦은 장착이 없는 것'. 읽기 쉽지만 RDFLib에서는 장착 건수의 제곱에 비례해 느리다
CURRENT_PARTS_NOT_EXISTS = """
PREFIX amc: <https://example.org/amc#>
SELECT ?eq ?ptype ?lot ?ev ?day WHERE {
  ?e a amc:PartInstallation ; amc:onEquipment ?eqn ; amc:partType ?ptype ;
     amc:partLot ?lot ; amc:eventDate ?day ; amc:sourceId ?ev .
  ?eqn amc:sourceId ?eq .
  FILTER (?day <= ?asof)
  FILTER NOT EXISTS {
    ?e2 a amc:PartInstallation ; amc:onEquipment ?eqn ; amc:partType ?ptype ; amc:eventDate ?d2 .
    FILTER (?d2 > ?day && ?d2 <= ?asof)
  }
} ORDER BY ?eq ?ptype"""

# 바꾼 형태 — 설비·부품 종류별 가장 늦은 날짜를 먼저 구하고, 그 날짜의 장착을 찾는다
# HAVING은 빈 결과에서 RDFLib가 돌려주는 '값 없는 한 줄'을 걸러 낸다 (없으면 모든 장착과 결합된다)
CURRENT_PARTS = """
PREFIX amc: <https://example.org/amc#>
PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>
SELECT ?eq ?ptype ?lot ?ev ?day WHERE {
  { SELECT ?eqn ?ptype (MAX(?d) AS ?day) WHERE {
      ?x a amc:PartInstallation ; amc:onEquipment ?eqn ; amc:partType ?ptype ; amc:eventDate ?d .
      FILTER (?d <= "ASOF"^^xsd:date)
    } GROUP BY ?eqn ?ptype HAVING (COUNT(?d) > 0) }
  ?e a amc:PartInstallation ; amc:onEquipment ?eqn ; amc:partType ?ptype ;
     amc:eventDate ?day ; amc:partLot ?lot ; amc:sourceId ?ev .
  ?eqn amc:sourceId ?eq .
} ORDER BY ?eq ?ptype"""

RECALLED = """
PREFIX amc: <https://example.org/amc#>
SELECT ?nid ?nday ?text ?ptype ?lot WHERE {
  ?n a amc:SupplierNotice ; amc:partType ?ptype ; amc:partLot ?lot ;
     amc:eventDate ?nday ; amc:sourceId ?nid ; amc:noticeText ?text .
  FILTER (?nday <= ?asof)
}"""

LATEST_LOT = """
PREFIX amc: <https://example.org/amc#>
PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>
SELECT ?eq ?lid ?day ?rate WHERE {
  { SELECT ?eqn (MAX(?d) AS ?day) WHERE {
      ?x a amc:ProductionLot ; amc:producedBy ?eqn ; amc:eventDate ?d .
      FILTER (?d <= "ASOF"^^xsd:date)
    } GROUP BY ?eqn HAVING (COUNT(?d) > 0) }
  ?l a amc:ProductionLot ; amc:producedBy ?eqn ; amc:eventDate ?day ; amc:defectRate ?rate ; amc:sourceId ?lid .
  ?eqn amc:sourceId ?eq .
} ORDER BY ?eq"""


@dataclass
class EquipmentCheck:
    equipment: str
    evidence: list[str]
    reasons: list[str]          # 비어 있으면 사용 가능

    @property
    def usable(self) -> bool:
        return not self.reasons


def check_equipment(g: Graph, asof: date = ASOF) -> dict[str, EquipmentCheck]:
    a = {"asof": Literal(asof.isoformat(), datatype=XSD.date)}
    eqs = sorted(str(g.value(e, AMC.sourceId)) for e in g.subjects(RDF.type, AMC.Equipment))
    out = {e: EquipmentCheck(e, [], []) for e in eqs}
    threshold = float(g.value(AMC.rule_defect, AMC.threshold))
    notices = {}                                   # (부품 종류, 로트) → 기준일까지 나온 통지
    for n in g.query(RECALLED, initBindings=a):
        notices.setdefault((str(n.ptype), str(n.lot)), []).append(n)
    for r in g.query(CURRENT_PARTS.replace("ASOF", asof.isoformat())):
        c = out[str(r.eq)]
        c.evidence.append(f"현재 {r.ptype} = {r.lot} ({r.ev}, {r.day} 장착)")
        for n in notices.get((str(r.ptype), str(r.lot)), []):
            c.reasons.append(f"사용 중지 부품: {r.ptype} {r.lot} ({r.ev} 장착 후 교체 없음) "
                             f"← {n.nid}({n.nday}) {n.text}")
    for r in g.query(LATEST_LOT.replace("ASOF", asof.isoformat())):
        c = out[str(r.eq)]
        rate = float(r.rate)
        c.evidence.append(f"최근 로트 {r.lid}({r.day}) 불량률 {rate}%")
        if rate > threshold:
            c.reasons.append(f"최근 로트 불량률 초과: {r.lid} {rate}% > {threshold}%")
    return out


def exclusions(con, asof: date = ASOF) -> dict[str, str]:
    """계획기(plan_order)에 넘길 제외 목록."""
    return {e: "; ".join(c.reasons) for e, c in check_equipment(load_graph(con), asof).items()
            if not c.usable}

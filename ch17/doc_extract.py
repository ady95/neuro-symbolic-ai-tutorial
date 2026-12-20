"""17장 실습: 매뉴얼·계약서에서 개념과 관계를 근거 문장과 함께 뽑는다.

    python ch17/doc_extract.py                 # 실제 LLM 호출
    NSAI_REPLAY=1 python ch17/doc_extract.py   # 기록된 응답 재생
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from rdflib import OWL, RDF, RDFS, Graph  # noqa: E402

from nsai.kg import ONTOLOGY  # noqa: E402
from nsai.knowledge import Candidate, extract, extract_with_ontology, load_doc, locate  # noqa: E402

DOCS = ["출고업무매뉴얼", "CT-2026-A_공급계약서"]
OUT = Path(__file__).resolve().parent / "candidates.json"


def ontology_labels() -> list[str]:
    g = Graph().parse(ONTOLOGY, format="turtle")
    names = []
    for t in (OWL.Class, OWL.ObjectProperty, OWL.DatatypeProperty):
        names += [str(g.value(s, RDFS.label)) for s in g.subjects(RDF.type, t) if g.value(s, RDFS.label)]
    return sorted(set(names))


def payment_items(items) -> list[str]:
    out = []
    for i in items:
        d = i if isinstance(i, dict) else i.to_dict()
        if "입금" in d["name"] + d.get("statement", ""):
            out.append(f"[{d['kind']}] {d['name']}: {d.get('statement', '')}")
    return out


# 입금 상태를 하나로 합친 모델 vs 나눈 모델 (선입금 거래처의 출고 판단)
def can_ship_merged(paid: bool) -> bool:
    return paid                                   # '입금' 하나: 예정 통보도 True로 기록됨


def can_ship_separated(payment_state: str) -> bool:
    return payment_state == "CONFIRMED"           # NONE | NOTICED(입금 예정) | CONFIRMED(입금 완료)


def main():
    labels = ontology_labels()
    print(f"온톨로지 개념·관계 {len(labels)}개: {', '.join(labels[:8])} ...")

    print("\n=== 1. '입금' 관련 후보: 안내 없는 추출 vs 온톨로지 목록을 준 추출")
    doc = DOCS[0]
    plain, _ = extract(doc)
    guided, _ = extract_with_ontology(doc, labels)
    for name, items in (("안내 없음", plain), ("온톨로지 줌", guided)):
        print(f"  [{name}]")
        for line in payment_items(items):
            print(f"    {line}")

    print("\n  선입금 거래처가 '입금 예정' 통보만 보낸 경우 출고 판단")
    print(f"    입금 하나로 합친 모델 (예정 통보 → paid=True): 출고 {can_ship_merged(True)}")
    print(f"    입금 예정·완료를 나눈 모델 (NOTICED)        : 출고 {can_ship_separated('NOTICED')}")

    print("\n=== 2. 출처가 있는 지식 후보 (온톨로지 목록을 준 추출)")
    records = []
    for doc in DOCS:
        text = load_doc(doc)
        guided, questions = extract_with_ontology(doc, labels)
        print(f"\n  [{doc}] 후보 {len(guided)}개, 확인 질문 {len(questions)}개")
        for c in guided:
            where = locate(c.get("quote", ""), text)
            rec = {"source": doc, **c, "provenance": where,
                   "status": "PROPOSED" if where else "REJECTED_NO_SOURCE"}
            records.append(rec)
            loc = f"{where['section']} @{where['start']}" if where else "원문에 없음"
            print(f"    [{c.get('kind', ''):8}] {c.get('name', '')} → {c.get('maps_to', '')} | {loc}")
        for q in questions:
            print(f"    질문: {q}")
    OUT.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n=== 3. 반례: 인용을 바꾼 후보")
    text = load_doc(DOCS[0])
    fake = Candidate("rule", "입금 예정 출고", "", "입금 예정이 확인되면 출고한다.", DOCS[0])
    print("  인용 '입금 예정이 확인되면 출고한다.' →", locate(fake.quote, text) or "원문에 없음 → 후보 기각")

    new = [r for r in records if r.get("maps_to") == "NEW" and r["status"] == "PROPOSED"]
    print(f"\n저장: {OUT.name} (후보 {len(records)}개, 새 개념·관계 후보 {len(new)}개)")


if __name__ == "__main__":
    main()

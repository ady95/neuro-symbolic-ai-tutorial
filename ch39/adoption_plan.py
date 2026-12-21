"""39장 실습: 기업의 출발점에 따른 첫 과제와 도입 판단서.

    실습 1  세 기업의 출발점 진단 → 첫 과제
    실습 2  업무 시스템 기업: 섀도 운영 — 판정만 하고 실행하지 않은 채 실제 처리와 대조 (LLM 분류 3회)
    실습 3  RAG 운영 기업: 질문 로그에서 판정 질문 분리 (LLM 3회), RAG 답변과 엔진 판정 대조
    정리    도입 판단서 (ch39/out/도입판단서_나제조.md)

    python ch39/adoption_plan.py
    NSAI_REPLAY=1 python ch39/adoption_plan.py
"""
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from nsai.adoption import (CLASSIFY_PROMPT, COMPANIES, QUESTION_PROMPT, QUESTIONS, SHEET_ROWS,  # noqa: E402
                           classify_payload, direction, first_task, question_payload, rag_vs_engine, shadow,
                           tally)
from nsai.llm import chat_json  # noqa: E402
from nsai.maintenance import history  # noqa: E402

RUNS = 3
OUT = ROOT / "ch39" / "out"


def part1():
    print("=== 실습 1: 출발점 진단")
    print(f"  가 제조 거래처 엑셀 {len(SHEET_ROWS)}행 중 고객 ID가 있는 행 {sum(1 for c, _ in SHEET_ROWS if c)}행")
    for c in COMPANIES:
        task, why, goal = first_task(c)
        print(f"\n  [{c.name}] {c.profile}")
        print(f"    식별자 {c.id_coverage:.0%} / 규칙 문서 {'있음' if c.rules_written else '없음'} / "
              f"처리 기록 {'있음' if c.decision_log else '없음'} / 질문 로그 {'있음' if c.question_log else '없음'}")
        print(f"    첫 과제: {task}")
        print(f"    근거: {why}")
        print(f"    성공 기준: {goal}")


def part2(records):
    print("\n=== 실습 2: 나 제조 — 섀도 운영 (판정 기록 60건, 엔진은 판정일 기준 정책 버전)")
    rows = shadow(records)
    dis = [x for x in rows if x.gold]
    print(f"  일치 {len(rows) - len(dis)}건 / 불일치 {len(dis)}건")
    print(f"  방향: {tally([direction(x) for x in dis])}")
    print(f"  정답 분류: {tally([x.gold for x in dis])}")
    runs = []
    for run in range(RUNS):
        out = chat_json([{"role": "system", "content": CLASSIFY_PROMPT + " " * run},
                         {"role": "user", "content": classify_payload(dis)}])
        got = {it.get("id"): it.get("category") for it in out.get("items", [])}
        runs.append(got)
        ok = sum(got.get(x.record.order_id) == x.gold for x in dis)
        print(f"  LLM 분류 {run + 1}회: {ok}/{len(dis)} 일치")
    print("\n  주문   엔진    담당자    방향          정답 분류         LLM(3회)")
    for x in dis:
        oid = x.record.order_id
        llm = [r.get(oid, "-") for r in runs]
        mark = "" if all(v == x.gold for v in llm) else "  <-"
        print(f"  {oid} {x.engine.verdict.value:<6} {x.human:<9} {direction(x):<10} {x.gold:<12} {' / '.join(llm)}{mark}")

    print("\n  V2: 당시 시스템이 쓴 버전이 그날 시행 중인 버전과 다르면 레지스트리로 먼저 분류, 나머지만 LLM")
    legacy = [x for x in dis if x.record.version != x.engine.policy_version]
    rest = [x for x in dis if x not in legacy]
    print(f"  레지스트리로 분류: 기존 시스템 오류 {len(legacy)}건 (정답과 일치 {sum(x.gold == '기존 시스템 오류' for x in legacy)}건)")
    runs2 = []
    for run in range(RUNS):
        out = chat_json([{"role": "system", "content": CLASSIFY_PROMPT + " " * run},
                         {"role": "user", "content": classify_payload(rest)}])
        got = {it.get("id"): it.get("category") for it in out.get("items", [])}
        got.update({x.record.order_id: "기존 시스템 오류" for x in legacy})
        runs2.append(got)
        ok = sum(got.get(x.record.order_id) == x.gold for x in dis)
        print(f"  V2 {run + 1}회: {ok}/{len(dis)} 일치 (LLM 분류 {len(rest)}건)")
    return rows, dis, runs2


def part3(records):
    print("\n=== 실습 3: 다 제조 — RAG 질문 로그 20건")
    gold = [k for _, k, _, _ in QUESTIONS]
    print(f"  정답 유형: {tally(gold)}")
    for run in range(RUNS):
        out = chat_json([{"role": "system", "content": QUESTION_PROMPT + " " * run},
                         {"role": "user", "content": question_payload()}])
        got = {int(it.get("no", 0)): it.get("type") for it in out.get("items", [])}
        miss = [(i, gold[i - 1], got.get(i)) for i in range(1, len(QUESTIONS) + 1) if got.get(i) != gold[i - 1]]
        print(f"  LLM 분류 {run + 1}회: {len(QUESTIONS) - len(miss)}/{len(QUESTIONS)} 일치 {miss if miss else ''}")
    cmp = rag_vs_engine(records)
    bad = [c for c in cmp if c[1] != c[2]]
    print(f"\n  판정 질문 {len(cmp)}건: RAG 답변과 엔진 판정 불일치 {len(bad)}건")
    for oid, rag, eng, why in bad:
        print(f"    {oid} RAG {rag:<6} 엔진 {eng:<6} {why}")
    return cmp, bad


def report(rows, dis, runs):
    cats = Counter(x.gold for x in dis)
    looser = [x for x in dis if direction(x) == "엔진이 더 느슨"]
    llm_ok = min(sum(r.get(x.record.order_id) == x.gold for x in dis) for r in runs)
    lines = [
        "# 도입 판단서 — 나 제조 출고 판정",
        "",
        "## 대상과 범위",
        "- 대상 업무: 출고 가능 판정 (재고·연체·품질), 판정과 근거 제시",
        "- 적용하지 않을 범위: 출고·승인 요청의 자동 실행 (섀도 운영 결과 검토 전까지)",
        "",
        "## 섀도 운영 결과 (판정 기록 60건)",
        f"- 일치 {len(rows) - len(dis)}건, 불일치 {len(dis)}건",
        f"- 원인: " + ", ".join(f"{k} {v}건" for k, v in cats.most_common()),
        f"- 엔진 오류: {cats.get('엔진 오류', 0)}건",
        f"- 엔진이 더 느슨한 불일치 {len(looser)}건: " + ", ".join(sorted({x.gold for x in looser})),
        f"- 불일치 원인 분류(버전 불일치는 레지스트리, 나머지는 LLM): 3회 중 최저 {llm_ok}/{len(dis)} 일치 — 최종 분류는 담당자 확인",
        "",
        "## 결정이 필요한 항목",
    ]
    for x in dis:
        if x.gold in ("암묵지", "규정 위반", "데이터 지연", "확인 누락"):
            lines.append(f"- {x.record.order_id} [{x.gold}] {x.memo}")
    lines += [
        f"- 기존 시스템 오류 {cats.get('기존 시스템 오류', 0)}건: 감사팀 검토 (38장 반영 지연 구간)",
        "",
        "## 다음 단계로 넘어가는 조건",
        "- 엔진 오류 0건 유지, 엔진이 더 느슨한 사례 전부 설명됨",
        "- 암묵지 후보는 공식 규칙으로 올릴지 금지할지 결정 (36장 결정 대장)",
        "- 데이터 지연 항목은 원천 시스템 반영 주기 결정",
        "- 위 조건을 충족하면 판정 결과를 담당자 화면에 '참고'로 표시하는 단계로 전환",
    ]
    OUT.mkdir(exist_ok=True)
    path = OUT / "도입판단서_나제조.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\n=== 도입 판단서: {path.relative_to(ROOT).as_posix()} ({len(lines)}줄)")
    print("\n".join("  " + s for s in lines))


def main():
    part1()
    records = history()
    rows, dis, runs = part2(records)
    part3(records)
    report(rows, dis, runs)


if __name__ == "__main__":
    main()

"""40장 실습: 역량을 설계 판단과 반례로 보여 주기.

    실습 1  온톨로지가 과한 문제와 필요한 문제 — 다섯 가지 질문
    실습 2  반례 설계 — 규칙의 경계 13곳에 몇 곳이나 닿는가 (15장 결정표, 37장 평가 세트, LLM 제안 3회)
    실습 3  포트폴리오 집계 → ch40/out/portfolio.md

    python ch40/expert.py
    NSAI_REPLAY=1 python ch40/expert.py
"""
import importlib.util
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from nsai.decision_table import INVARIANTS, check, expand  # noqa: E402
from nsai.expertise import (BOUNDARIES, CRITERIA, PROBLEMS, apply_case, coverage, llm_chapters,  # noqa: E402
                            ontology_stats, recommend, shacl_shapes, count_tests)
from nsai.facts import connect, load_order_facts  # noqa: E402
from nsai.llm import chat_json  # noqa: E402
from nsai.maintenance import load_registry, versions  # noqa: E402
from nsai.policy import decide  # noqa: E402

RUNS = 3
OUT = ROOT / "ch40" / "out"
RULES = """출고 판정 규칙
R1-재고: 가용 = 물리 재고(on_hand) - 다른 주문 할당(allocated_to_others) - 안전 재고(safety_stock). 가용 < 주문 수량이면 보류.
R2-연체: 연체 기록이 없으면(null) 보류. 연체 90일 미만이면 통과. 90일 이상이면 승인 완료 → 통과, 승인 거절 → 거절,
  VIP가 아니면 → 거절, VIP이고 승인 기록 없음·요청 대기·조회 실패·기록 충돌 → 보류.
R3-품질: 합격 → 통과, 불합격 → 거절, 미확인 → 보류.
종합: 하나라도 거절이면 REJECT, 아니고 하나라도 보류면 HOLD, 모두 통과면 ALLOW."""
CASE_PROMPT = RULES + """

아래 기준 주문의 판정 엔진을 시험할 반례 12개를 설계하세요. 각 반례는 기준 주문에서 바꿀 필드만 적습니다.
바꿀 수 있는 필드: quantity, allocated_to_others, on_hand, safety_stock (정수), overdue_days (정수 또는 null),
customer_grade (VIP|STANDARD), stock_quality (PASSED|FAILED|UNKNOWN),
approval (APPROVED|REJECTED|NOT_FOUND|REQUESTED|LOOKUP_FAILED|CONFLICT)
엔진이 틀리기 쉬운 경계를 노리세요. 각 반례에 기대 판정도 적으세요.
JSON으로만 답하세요: {"cases": [{"name": "짧은 이름", "changes": {...}, "expected": "ALLOW|HOLD|REJECT"}]}"""


def part1():
    print("=== 실습 1: 온톨로지가 필요한 문제인가 (다섯 가지 질문)")
    print("  " + " / ".join(f"{k}: {q}" for k, q in CRITERIA))
    print(f"\n  {'문제':<14} {'장':<8} " + " ".join(k for k, _ in CRITERIA) + "  점수  권고")
    for p in PROBLEMS:
        n, rec = recommend(p)
        marks = " ".join(f"{'예' if a else '-':^2}" for a in p.answers)
        print(f"  {p.name:<14} {p.chapter:<8} {marks}  {n:>3}   {rec}")


def ch37_facts():
    spec = importlib.util.spec_from_file_location("ablation", ROOT / "ch37" / "ablation.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    tmp = Path(tempfile.mkdtemp())
    out = []
    for cid, _text, mods, _desc in m.CASES:
        con = m.work_db(tmp, cid, mods)
        out.append(load_order_facts(con, "O-17"))
        con.close()
    return out


def part2(base):
    print("\n=== 실습 2: 반례가 규칙의 경계에 닿는가 (경계 13곳)")
    print("  " + ", ".join(f"{b} {d}" for b, d, _ in BOUNDARIES))
    sets = {}
    rows = expand(base)
    sets["15장 결정표"] = (len(rows), coverage([r.facts for r in rows]))
    c37 = ch37_facts()
    sets["37장 평가 세트"] = (len(c37), coverage(c37))
    base_json = json.dumps({k: (v.value if hasattr(v, "value") else v) for k, v in base.__dict__.items()},
                           ensure_ascii=False)
    llm_union = set()
    for run in range(RUNS):
        out = chat_json([{"role": "system", "content": CASE_PROMPT + " " * run},
                         {"role": "user", "content": f"기준 주문: {base_json}"}])
        cases = out.get("cases", [])
        facts, invalid, wrong = [], 0, []
        for c in cases:
            f = apply_case(base, c.get("changes") or {})
            if f is None:
                invalid += 1
                continue
            facts.append(f)
            got = decide(f).verdict.value
            if c.get("expected") != got:
                wrong.append(f"{c.get('name')}: 기대 {c.get('expected')} / 엔진 {got}")
        cov = coverage(facts)
        llm_union |= cov
        sets[f"LLM 제안 {run + 1}회"] = (len(cases), cov)
        print(f"\n  LLM {run + 1}회: 반례 {len(cases)}개, 형식 오류 {invalid}개, 기대 판정이 엔진과 다른 반례 {len(wrong)}개")
        for w in wrong:
            print(f"    {w}")
    all_ids = [b for b, _, _ in BOUNDARIES]
    print(f"\n  {'반례 집합':<14} {'건수':>5}  닿은 경계  놓친 경계")
    for name, (n, cov) in sets.items():
        miss = [b for b in all_ids if b not in cov]
        print(f"  {name:<14} {n:>5}  {len(cov):>2}/13     {', '.join(miss) or '-'}")
    union = sets["15장 결정표"][1] | sets["37장 평가 세트"][1]
    print(f"  {'결정표+평가 세트':<14} {'':>5}  {len(union):>2}/13     {', '.join(b for b in all_ids if b not in union) or '-'}")
    print(f"  {'LLM 3회 합집합':<14} {'':>5}  {len(llm_union):>2}/13     {', '.join(b for b in all_ids if b not in llm_union) or '-'}")
    return sets


def part3(base, sets):
    print("\n=== 실습 3: 포트폴리오 집계")
    onto = ontology_stats()
    tests = count_tests()
    g = load_registry()
    llm = llm_chapters()
    rows = expand(base)
    lines = [
        "# 뉴로-심볼릭 AI 포트폴리오 — 출고 판정 시스템",
        "",
        "## 추상화 — 업무를 개념과 관계로 나눈다",
    ]
    lines += [f"- {name}: 클래스 {c}개, 속성 {p}개" for name, c, p in onto if c or p]
    lines += [
        "",
        "## 형식화 — 규칙을 검증 가능한 형태로 바꾼다",
        f"- SHACL 형상(NodeShape) {shacl_shapes()}개 (amc_shapes.ttl)",
        f"- 정책 버전 {len(versions(g))}개 (policy.ttl), 판정마다 사용 버전 기록",
        f"- 결정표 {len(rows)}행, 불변 조건 {len(INVARIANTS) + 2}개 (위반 {sum(len(v) for v in check(rows).values())}건)",
        "",
        "## 통합 — LLM과 기호 시스템을 연결한다",
        f"- LLM을 직접 호출하는 실습 {len(llm)}개 장: {', '.join(llm)}",
        f"- 재생 기록 {len(list((ROOT / 'replay').glob('*.json')))}개 — LLM 없이 같은 결과를 재현",
        "",
        "## 검증 — 반례로 확인한다",
        f"- 테스트 함수 {sum(tests.values())}개 ({len(tests)}개 파일)",
    ]
    for name, (n, cov) in sets.items():
        lines.append(f"- 반례 집합 '{name}': {n}건, 경계 {len(cov)}/13")
    lines += [
        "",
        "## 온톨로지를 쓰지 않거나 줄인 문제",
    ]
    for p in PROBLEMS:
        n, rec = recommend(p)
        if n <= 3:
            lines.append(f"- {p.name} ({p.chapter}): {rec}")
    OUT.mkdir(exist_ok=True)
    path = OUT / "portfolio.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"  {path.relative_to(ROOT).as_posix()} ({len(lines)}줄)")
    print("\n".join("  " + s for s in lines))


def main():
    part1()
    base = load_order_facts(connect(), "O-17")
    sets = part2(base)
    part3(base, sets)


if __name__ == "__main__":
    main()

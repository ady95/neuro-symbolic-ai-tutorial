"""27장 실습 1: 질문에 필요한 조회 도구를 누가 고르는가.

    M1  LLM이 도구 설명을 보고 도구와 대상 ID를 직접 고른다 (함수 호출 방식)
    M2  LLM은 질문 유형(정보 요구)만 고르고, 도구와 대상은 온톨로지가 정한다

정답 도구는 사람이 질문마다 따로 적어 두었다. 질문 5개 × 방식 2개 × 3회.

    python ch27/select_tools.py
    NSAI_REPLAY=1 python ch27/select_tools.py
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from nsai.facts import connect  # noqa: E402
from nsai.llm import chat_json  # noqa: E402
from nsai.lookup import load_graph, needs, select_tools, targets, tools  # noqa: E402

RUNS = 3

# (번호, 질문, 정답 도구) — 정답은 업무 담당자가 판단에 필요하다고 본 조회
QUESTIONS = [
    ("Q1", "O-17 지금 출고할 수 있어요?",
     {"tool_order", "tool_stock", "tool_credit", "tool_approval"}),
    ("Q2", "O-17 부족분을 추가 생산하면 언제 끝나요?",
     {"tool_order", "tool_stock", "tool_equipment"}),
    ("Q3", "O-17은 계약상 나눠서 납품해도 되는 주문인가요?",
     {"tool_order", "tool_contract"}),
    ("Q4", "A사 연체 때문에 O-17이 막힌 건가요?",
     {"tool_credit", "tool_approval"}),
    ("Q5", "O-17은 어디로 배송되나요?",
     {"tool_order"}),
]

ABOUT = {"Order": "주문 ID", "Product": "제품 ID", "Customer": "고객 ID",
         "Contract": "계약 ID", "Equipment": "설비 ID"}


def m1_prompt(reg):
    lines = [f"- {t['function']}: {t['label']} — {t['comment']} (인자: {ABOUT[str(t['about']).split('#')[1]]})"
             for t in reg.values()]
    return ("주문 처리 질문에 답하려고 합니다. 아래 조회 도구 중 답에 필요한 도구를 모두 고르고, "
            "각 도구에 넘길 인자(ID)를 채우세요. 인자를 질문에서 알 수 없으면 null로 두세요.\n"
            + "\n".join(lines)
            + '\nJSON으로만 답하세요: {"calls": [{"tool": "도구 이름", "target": "ID 또는 null"}]}')


def m2_prompt(g):
    lines = [f"- {k}: {v}" for k, v in needs(g).items()]
    return ("주문 처리 질문이 묻는 정보 유형을 아래 목록에서 모두 고르세요.\n" + "\n".join(lines)
            + '\nJSON으로만 답하세요: {"needs": ["유형 이름", ...]}')


def score(chosen: set, gold: set) -> str:
    miss, extra = sorted(gold - chosen), sorted(chosen - gold)
    short = lambda xs: ",".join(x.replace("tool_", "") for x in xs) or "-"  # noqa: E731
    return f"누락 {short(miss):18} 추가 {short(extra):12}"


def main():
    con = connect()
    g = load_graph(con)
    reg = tools(g)
    by_fn = {t["function"]: name for name, t in reg.items()}
    truth = {name: targets(g, "O-17", name) for name in reg}
    p1, p2 = m1_prompt(reg), m2_prompt(g)
    total = {"M1": [0, 0, 0], "M2": [0, 0, 0]}      # 누락 있는 실행, 추가 있는 실행, 대상 오류
    for qid, q, gold in QUESTIONS:
        print(f"\n=== {qid} {q}  정답: {sorted(x.replace('tool_', '') for x in gold)}")
        for run in range(RUNS):
            r1 = chat_json([{"role": "system", "content": p1 + " " * run}, {"role": "user", "content": q}])
            calls = r1.get("calls") or []
            chosen = {by_fn.get(c.get("tool"), c.get("tool")) for c in calls}
            wrong = [f"{c.get('tool')}={c.get('target')}" for c in calls
                     if c.get("target") is not None and by_fn.get(c.get("tool")) in truth
                     and str(c.get("target")) not in truth[by_fn[c.get("tool")]]]
            nulls = sum(c.get("target") is None for c in calls)
            print(f" M1 run{run}: {score(chosen, gold)} 대상 null {nulls} 대상 오류 {wrong or '-'}")
            total["M1"][0] += bool(gold - chosen)
            total["M1"][1] += bool(chosen - gold)
            total["M1"][2] += bool(wrong)

            r2 = chat_json([{"role": "system", "content": p2 + " " * run}, {"role": "user", "content": q}])
            picked = [n for n in (r2.get("needs") or []) if n in needs(g)]
            chosen2, _ = select_tools(g, picked)
            print(f" M2 run{run}: {score(set(chosen2), gold)} 유형 {picked}")
            total["M2"][0] += bool(gold - set(chosen2))
            total["M2"][1] += bool(set(chosen2) - gold)
    n = len(QUESTIONS) * RUNS
    print(f"\n=== 합계 ({n}회): 누락 있는 실행 · 추가 있는 실행 · 대상 오류 있는 실행")
    for m, (a, b, c) in total.items():
        print(f" {m}: {a} · {b} · {c}")
    print("\n온톨로지가 채운 대상:", {k.replace('tool_', ''): v for k, v in truth.items()})


if __name__ == "__main__":
    main()

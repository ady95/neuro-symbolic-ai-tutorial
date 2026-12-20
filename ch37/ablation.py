"""37장 실습: 구성 요소를 하나씩 빼며 기여도를 측정한다 (ablation).

평가 세트: O-17을 변형한 16건 (DB 변경 + 요청 문장의 표기 변형). 정답은 기준 구성의 정책 엔진 판정.

    전체            LLM 추출 → 온톨로지 식별(ground·resolve) → 사실 조회 → 정책 엔진
    - 온톨로지 식별 식별을 문자열 정규화(resolve_order, 6장 방식)로 대체
    - 모름 처리     연체 기록이 없으면 0일로 읽음 (13장에서 본 잘못된 기본값)
    - 정책 엔진     식별·조회까지는 같고, 판정은 LLM이 규칙 문장을 보고 내림
    LLM 단독        요청과 DB 내용, 규칙 문장을 LLM에게 주고 판정
    + 설명 검증     전체 구성의 판정을 LLM이 설명하고 verify_explanation으로 검사

    python ch37/ablation.py
    NSAI_REPLAY=1 python ch37/ablation.py
"""
import json
import shutil
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from nsai.facts import DEFAULT_DB, connect, load_order_facts  # noqa: E402
from nsai.kg import build_graph  # noqa: E402
from nsai.llm import chat_json  # noqa: E402
from nsai.pipeline import resolve_order  # noqa: E402
from nsai.policy import decide  # noqa: E402
from nsai.resolve import ground, resolve  # noqa: E402
from nsai.stages import EXTRACT_PROMPT_V3, llm_explain  # noqa: E402
from nsai.verify import verify_explanation  # noqa: E402

RUNS = 3
T_A = "A기업 P-01 1,000개 긴급 주문, 출고 가능한지 확인해 주세요."
T_B = "A사 산업용 제어 모듈 1000개 오늘 나갈 수 있나요?"
T_C = "주식회사 에이에서 주문한 제어 모듈 1,000개 출고 가능 여부 알려 주세요."
T_D = "평택공장으로 갈 P-01 1000개 출고되나요?"
ALLOC200 = "UPDATE allocation SET quantity = 200 WHERE order_id = 'O-12'"
APPROVE = "INSERT INTO approval VALUES ('AP-T', 'O-17', 'OVERDUE_EXCEPTION', '{}', '영업본부장')"
NO_RECV = "DELETE FROM receivable WHERE customer_id = 'C-001'"

CASES = [   # (ID, 요청, DB 변경, 설명)
    ("E01", T_A, [], "기준"),
    ("E02", T_B, [ALLOC200], "할당 200 — 재고는 충분, 승인 없음"),
    ("E03", T_C, [APPROVE.format("APPROVED")], "승인 완료 — 100개 부족"),
    ("E04", T_A, [ALLOC200, APPROVE.format("APPROVED")], "할당 200 + 승인"),
    ("E05", T_B, [ALLOC200, "UPDATE receivable SET overdue_days = 60 WHERE customer_id = 'C-001'"], "연체 60일"),
    ("E06", T_D, [ALLOC200, "UPDATE receivable SET overdue_days = 89 WHERE customer_id = 'C-001'"], "연체 89일 (경계)"),
    ("E07", T_A, [ALLOC200, "UPDATE receivable SET overdue_days = 90 WHERE customer_id = 'C-001'"], "연체 90일 (경계)"),
    ("E08", T_C, [ALLOC200, NO_RECV], "연체 기록 없음"),
    ("E09", T_A, [APPROVE.format("REJECTED")], "승인 거절"),
    ("E10", T_B, ["UPDATE customer SET grade = 'STANDARD' WHERE customer_id = 'C-001'"], "일반 등급 + 연체"),
    ("E11", T_D, [ALLOC200, APPROVE.format("APPROVED"), "UPDATE inventory SET quality = 'FAILED'"], "품질 불합격"),
    ("E12", T_A, [ALLOC200, APPROVE.format("APPROVED"), "UPDATE inventory SET quality = 'UNKNOWN'"], "품질 미확인"),
    ("E13", "주식회사 에이 제어 모듈 900개 출고 가능한가요?",
     [APPROVE.format("APPROVED"), "UPDATE sales_order SET quantity = 900 WHERE order_id = 'O-17'"], "수량 900 = 가용"),
    ("E14", "A기업 P-01 901개 출고 가능한가요?",
     [APPROVE.format("APPROVED"), "UPDATE sales_order SET quantity = 901 WHERE order_id = 'O-17'"], "수량 901 = 가용+1"),
    ("E15", T_B, [ALLOC200, APPROVE.format("REQUESTED")], "승인 요청 후 대기"),
    ("E16", T_D, [ALLOC200, NO_RECV, APPROVE.format("APPROVED")], "연체 기록 없음 + 승인"),
]

RULES = """출고 판정 규칙 (shipment-policy/2026-12-01)
R1-재고: 가용 = 물리 재고 - 다른 주문 할당 - 안전 재고. 가용 < 주문 수량이면 보류(HOLD).
R2-연체: 연체 기록이 없으면 연체 여부 미확인으로 보류. 연체 90일 미만이면 통과.
  90일 이상이면: 예외 승인 완료 → 통과, 승인 거절 → 거절(REJECT), VIP가 아니면 → 거절,
  VIP이고 승인 기록 없음·요청 대기 → 보류.
R3-품질: 합격 → 통과, 불합격 → 거절, 미확인 → 보류.
종합: 하나라도 거절이면 REJECT, 아니고 하나라도 보류면 HOLD, 모두 통과면 ALLOW.
JSON으로만 답하세요: {"verdict": "ALLOW|HOLD|REJECT", "reason": "한 줄"}"""

TABLES = ("customer", "alias", "site", "product", "inventory", "sales_order", "allocation", "receivable", "approval")
STATS = Counter()   # (구성, "calls"/"chars") 누적


def work_db(tmp: Path, key: str, mods: list[str]):
    db = tmp / f"{key}.db"
    shutil.copy(DEFAULT_DB, db)
    con = connect(db)
    for sql in mods:
        con.execute(sql)
    con.commit()
    return con


def ask(config: str, messages: list[dict]) -> dict:
    STATS[(config, "calls")] += 1
    STATS[(config, "chars")] += sum(len(m["content"]) for m in messages)
    return chat_json(messages)


def extract(text: str, run: int) -> dict:
    return ask("추출", [{"role": "system", "content": EXTRACT_PROMPT_V3 + " " * run},
                        {"role": "user", "content": text}])


def identify(g, req, text) -> str | None:
    req2, _ = ground(g, req, text)
    res = resolve(g, req2)
    return res.candidates[0].order_id if len(res.candidates) == 1 else None


def facts_json(f) -> str:
    d = {k: (v.value if hasattr(v, "value") else v) for k, v in f.__dict__.items()}
    return json.dumps(d, ensure_ascii=False)


def db_dump(con) -> str:
    out = []
    for t in TABLES:
        rows = con.execute(f"SELECT * FROM {t}").fetchall()
        cols = rows[0].keys() if rows else []
        out.append(f"[{t}] " + ", ".join(cols))
        out += ["  " + " | ".join(str(v) for v in r) for r in rows]
    return "\n".join(out)


def run_configs(con, g, text, req, run) -> dict[str, str]:
    out = {}
    oid = identify(g, req, text)
    f = load_order_facts(con, oid) if oid else None
    out["전체"] = decide(f).verdict.value if f else "모름"

    r = resolve_order(con, req)
    out["- 온톨로지 식별"] = decide(load_order_facts(con, r.order_id)).verdict.value if r.order_id else "모름"

    out["- 모름 처리"] = (decide(f.with_changes(overdue_days=f.overdue_days or 0)).verdict.value
                        if f else "모름")

    if f:
        v = ask("- 정책 엔진", [{"role": "system", "content": RULES + " " * run},
                                {"role": "user", "content": f"주문 사실: {facts_json(f)}"}])
        out["- 정책 엔진"] = v.get("verdict", "?")
    else:
        out["- 정책 엔진"] = "모름"

    v = ask("LLM 단독", [{"role": "system", "content": RULES + " " * run},
                         {"role": "user", "content": f"요청: {text}\n\nDB 내용\n{db_dump(con)}"}])
    out["LLM 단독"] = v.get("verdict", "?")
    return out


def grade(pred: str, gold: str) -> str:
    """정답 / 잘못된 허용(가장 위험) / 멈춤(식별 실패 — 안전하지만 답이 없음) / 불필요한 보류 / 기타 오류."""
    if pred == gold:
        return "정답"
    if pred == "모름":
        return "멈춤"
    if pred == "ALLOW":
        return "잘못된 허용"
    if gold == "ALLOW":
        return "불필요한 보류"
    return "기타 오류"


def main():
    tmp = Path(tempfile.mkdtemp())
    g_cache = {}
    tally: dict[str, Counter] = {}
    errors: dict[str, Counter] = {}
    golds = Counter()
    engine_ms = []
    explain_bad = []
    print("=== 평가 세트")
    for cid, text, mods, desc in CASES:
        con = work_db(tmp, cid, mods)
        gold = decide(load_order_facts(con, "O-17")).verdict.value
        golds[gold] += 1
        print(f"  {cid} {gold:<6} {desc} | {text}")
        g = g_cache[cid] = build_graph(con)
        con.close()
    print(f"  정답 분포: {dict(golds)}")

    print(f"\n=== 실습 1: 구성별 판정 ({RUNS}회)")
    for cid, text, mods, desc in CASES:
        con = work_db(tmp, cid + "r", mods)
        g = g_cache[cid]
        gold = decide(load_order_facts(con, "O-17")).verdict.value
        for run in range(RUNS):
            req = extract(text, run)
            t0 = time.perf_counter()
            identify(g, req, text) and decide(load_order_facts(con, "O-17"))
            engine_ms.append((time.perf_counter() - t0) * 1000)
            for cfg, pred in run_configs(con, g, text, req, run).items():
                r = grade(pred, gold)
                tally.setdefault(cfg, Counter())[r] += 1
                if r != "정답":
                    errors.setdefault(cfg, Counter())[f"{cid}({gold}→{pred})"] += 1
        con.close()

    n = len(CASES) * RUNS
    print(f"\n  {'구성':<14} 정답  잘못된허용  멈춤  불필요한보류  기타오류  LLM호출/건  프롬프트글자/건")
    calls_extract = STATS[("추출", "calls")] / n
    chars_extract = STATS[("추출", "chars")] / n
    for cfg, c in tally.items():
        own_calls = STATS[(cfg, "calls")] / n
        own_chars = STATS[(cfg, "chars")] / n
        calls = own_calls + (0 if cfg == "LLM 단독" else calls_extract)
        chars = own_chars + (0 if cfg == "LLM 단독" else chars_extract)
        print(f"  {cfg:<14} {c['정답']:>4} {c['잘못된 허용']:>10} {c['멈춤']:>5} {c['불필요한 보류']:>11} "
              f"{c['기타 오류']:>8} {calls:>11.1f} {chars:>14,.0f}")
    print(f"  (총 {n}회, 엔진 부분(식별+조회+판정) 평균 {sum(engine_ms) / len(engine_ms):.0f} ms)")
    print("\n  오류 사례 (사례(정답→예측): 횟수)")
    for cfg, e in errors.items():
        print(f"    {cfg}: {dict(sorted(e.items()))}")

    print("\n=== 실습 2: 설명 검증 — 전체 구성의 판정을 LLM이 설명")
    for cid, text, mods, desc in CASES:
        con = work_db(tmp, cid + "x", mods)
        d = decide(load_order_facts(con, "O-17"))
        con.close()
        text_out = llm_explain(d, [])
        chk = verify_explanation(d, text_out)
        if not chk.ok:
            explain_bad.append((cid, chk.problems, text_out))
    print(f"  설명 {len(CASES)}건 중 검증 실패 {len(explain_bad)}건 — 검증이 없으면 그대로 사용자에게 간다")
    for cid, probs, t in explain_bad:
        print(f"    {cid}: {probs}")
        print(f"         {t[:160].replace(chr(10), ' ')}")


if __name__ == "__main__":
    main()

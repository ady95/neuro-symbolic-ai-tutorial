# 뉴로-심볼릭 AI 따라하기 — 예제 코드

위키독스 책 「[뉴로-심볼릭 AI 따라하기](https://wikidocs.net/book/22676)」의 실습 코드와 합성 데이터입니다.
가상 제조업체 AI Manufacturing Corp.의 긴급 주문(O-17)을 처리하는 뉴로-심볼릭 AI 에이전트를 단계별로 만듭니다.

## 빠른 시작

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate   /   macOS·Linux: source .venv/bin/activate
pip install -r requirements.txt
python data/build_db.py        # data/amc.db 생성
python -m pytest -q            # 기준 사례·반례 테스트
```

기준 사례 판정 결과를 확인합니다.

```bash
python -m nsai.demo
```

## LLM 설정

`.env.example`을 `.env`로 복사하고 값을 채웁니다. OpenAI 호환 API라면 어떤 서버든 사용할 수 있습니다.

LLM을 호출할 수 없다면 재생 모드로 따라 할 수 있습니다. 책에서 기록한 LLM 응답(`replay/`)을 그대로 돌려줍니다.

```bash
# macOS·Linux
NSAI_REPLAY=1 python -m pytest -q
```

재생 모드에서는 후속 판단(정책·검증) 코드를 똑같이 실행할 수 있지만, LLM 성능 측정은 실제 호출로 따로 해야 합니다.

## 구성

| 경로 | 내용 |
|---|---|
| `data/build_db.py` | 합성 데이터베이스(SQLite) 생성 |
| `ontology/amc.ttl` | 주문 온톨로지 T-Box |
| `nsai/facts.py` | 주문 판단에 필요한 사실 조회 |
| `nsai/policy.py` | 출고 정책 판정(ALLOW / HOLD / REJECT)과 근거 |
| `nsai/kg.py` | DB → RDF 매핑과 SPARQL 조회 |
| `nsai/llm.py` | LLM 호출(실행·기록·재생 모드) |
| `tests/` | 기준 사례, 반례, 경계값 테스트 |

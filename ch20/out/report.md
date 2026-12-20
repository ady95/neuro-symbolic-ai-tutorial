| 제안 | 원문 대조 | 데이터 제약 | 논리 일관성 | 업무 반례 | 검증 결과 |
|---|---|---|---|---|---|
| P1 주문에 입금 상태(입금 예정·완료) 추가 | PASS | PASS | PASS | PASS | READY |
| P2 가용 재고를 재고의 속성으로 저장 | PASS | PASS | PASS | FAIL (할당 300→200 변경 후 저장값 900 ≠ 계산값 1000) | REJECT |
| P3 구매자를 고객과 다른 개념으로 분리 | PASS | PASS | FAIL (논리적 모순: OwlReadyInconsistentOntologyError) | PASS | REJECT |
| P4 장기 연체 = 180일 이상이면 신규 주문 제한 | FAIL (원문에 없는 숫자 [180]) | PASS | PASS | PASS | REJECT |
| P5 거래처 모회사 관계 추가 | PASS | PASS | PASS | HOLD (현업 확인 필요: parent_id가 법적 지배 관계인가, 영업상 묶음인가?) | NEEDS_DECISION |

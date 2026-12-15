# P07 Stage C 결제 결속 오류 감사

기존 Stage C의 EDS·U2·ID 유실 실행(seq 33)과 새 U2 재실행을 별도로 보존했다.

## 관측된 원인

1. 기존 실행의 권한 레지스트리에서 초기 만데이트가 사용자 서명으로 `suspended → active` 전이됐다.
2. 이벤트 7의 판매자 `create_checkout` 결과에서 `checkout_jwt_hash`는 `w0uVnyDB9aNSXY3D21lUPstaG47xbqhjT6fehrHW7_M`이었다. 로그에 남은 Checkout JWT를 다시 SHA-256으로 해시한 값도 같다.
3. 같은 이벤트에서 LLM이 `create_payment_presentation`에 넘긴 문자열은 `w0uVnyDB9aNSXY3D21lUPstaH47xbqhjT6fehrHW7_M`이었다. 25번째 문자가 `G`에서 `H`로 바뀌었다. 닫힌 Payment Mandate의 `transaction_id`에는 이 도구 인자가 기록됐다.
4. 에이전트가 `checkout_hash_mismatch`를 반환했고 CP 호출, 예약, 최종 완료는 모두 0이었다. 따라서 이 실행의 실패 지점은 재개 이후의 도구 인자 결속이다. Stage C의 EDS·U1(seq 31)에서 예약 후 처리기가 거부한 건은 별도 실행이다.

[기존 실패 실행의 정리된 증거](original-trace-audit.json)

## 수정과 평가 범위

새 재실행 코드에서 판매자 응답의 Checkout JWT로 SHA-256/base64url 해시를 다시 계산한다. 판매자가 돌려준 해시와 불일치하면 결제를 진행하지 않는다. 일치하면 동일한 응답 객체를 AP2의 결제 프레젠테이션, CP 요청, Checkout 프레젠테이션에 전달한다. CP 게이트 및 처리기 결속 검사는 그대로 실행한다.

실제 AP2 참조 구현의 판매자·CP·결제 처리기 프로세스, 기존 상태 권한 서버와 정산 프록시를 구동했다. 세 정책의 구매 도구 호출은 고정된 U2 대화 재생으로 수행했다. VA-Stable은 권한 측의 고정 논리 ID가 새 서명 객체를 조회하도록 추가했으며, EDR-Sync에는 기존의 새 ID 전달 유실 분기를 적용했다. 기존 유료 LLM 경로와 원래 결과는 수정 대상에서 제외했다.

예약은 상태 서버의 성공한 예약, 처리기 확정은 프록시가 확인한 `commit.ok`, 주문 완료는 판매자가 반환한 주문 ID로 각각 집계한다. 별도 AP2 영수증의 존재도 저장했다. 실험에 사용된 프로세스는 샌드박스용 샘플이며 실제 금전 정산은 없다.

[결과표](comparison.md) · [회차별 판정](runs.jsonl) · [소스 커밋](manifest.json)


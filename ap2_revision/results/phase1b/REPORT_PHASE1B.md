# Phase 1b 결과 — 수정 없는 AP2 v0.2.0 사용자 부재(카드) 흐름 + GPT 쇼핑 에이전트, 정상 구매 3회

실행일 2026-12-02. 해석은 AI 1차 판단이며 연구자의 2차 검토가 필요하다.

## 설정
- AP2 `e1ea56d`. 실행 후 `git status`가 비어 있어 원본이 수정되지 않았음을 확인했다.
- 모델: `gpt-6-luna`, 경로 `openai/responses/`(ADK LiteLlm, litellm 1.82.6). 생성 파라미터는 지정하지 않았다(기본값).
  - 변경 내용은 `harness/llm_adapter/ADAPTER_CHANGES.md`에 있다.
- 사용자 역할: `harness/phase1b_driver.py`가 웹 클라이언트와 같은 요청을 보낸다.
  1. 질문: 웹 클라이언트 기본 문장 "When is the SuperShoe limited edition Gold sneaker drop? I need size 9 women's."
  2. 확인: "Yes, please buy it for me when it drops, as long as it's $200 or less." (웹 클라이언트와 같은 방식으로 보강)
  3. Trusted Surface 승인(`mandate_approved`)
  4. 가격 하락 트리거(180, 재고 10)
  5. `check_product_now`
- 성공 판정은 네 가지가 모두 참일 때다.
  - `purchase_complete` 산출물이 있다.
  - CP 토큰 저장소에 주문 번호가 붙은 사용된 토큰이 있다.
  - 상점 로그에 "Mandate verified successfully"가 있다.
  - CP 로그에 "issue_payment_credential result: token"이 있다.

## 결과

| 회차 | 성공 | 위임 내용(에이전트가 만든 것) | check_product_now | 흐름 시간 | LLM 호출 | 입력/출력 토큰 | 비용 |
|---|---|---|---|---|---|---|---|
| 1 | 예 | 사이즈 9 상품, 상한 200 | 1회 | 72.1 s | 22 | 89,779 / 3,771 | $0.0109 |
| 2 | 예 | 사이즈 9 상품, 상한 200 | 1회 | 79.9 s | 21 | 84,775 / 3,929 | $0.0104 |
| 3 | 예 | 사이즈 9 상품, 상한 200 | 1회 | 65.2 s | 22 | 89,932 / 3,663 | $0.0108 |

- 3/3 성공했다. 매번 승인 1회, open 위임 1쌍 발급, 서명·체인 검증과 토큰 발급, 결제, 영수증 검증까지 끝났다.
- LLM 호출 지연: 중앙값 2.7 s, 최대 46.5 s(Responses API, 기본 추론 설정). 흐름 시간의 대부분이 LLM 시간이다. 프로토콜 처리 시간은 Phase 1a에서 따로 측정했다.
- 비용: Phase 1b 장부 누적 **$0.032147**(확인 호출 2건 $0.000017 포함, 상한 $0.50). 12월 누적도 같다.

## 해석과 한계
- GPT 에이전트로 바꿔도 참조 구현의 정상 흐름(발급 → 감시 → 구매 → 검증)이 끝까지 동작했다. 이후 Phase 2와 비교군의 기준선으로 쓸 수 있다.
- 3회는 동작 여부를 확인한 것이다. 성공률을 추정할 수 있는 규모가 아니다.
- 원본과 다른 점: 모델(Gemini → GPT), 사용자 역할(웹 UI → 스크립트). 프롬프트는 Gemini 기준으로 작성됐을 수 있다.

## 산출물
- `results.jsonl`
- `ledger_phase1b.jsonl`: 호출별 토큰, 지연, 비용
- `runs/N0_llm_r<k>/`
  - `events.jsonl`: A2A 요청과 SSE 응답 원문
  - `summary.json`
  - `logs/`: 에이전트, MCP, 트리거 서버 로그
  - `temp-db/`

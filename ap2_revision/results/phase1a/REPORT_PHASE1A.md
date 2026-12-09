# Phase 1a 결과 — 수정 없는 AP2 v0.2.0 사용자 부재(카드) 흐름, LLM 없음

실행일 2026-12-02. 비용 $0, LLM 호출 0회. 해석은 AI 1차 판단이며 연구자의 2차 검토가 필요하다.

## 실행 환경
- AP2 `e1ea56db72a6385bce3e5c1112b3a56ce60acb43`(v0.2.0-4, 코드는 v0.2.0과 같음). 실행 후 `git status`가 비어 있어 AP2 원본이 수정되지 않았음을 확인했다.
- Python 3.13.3. venv는 `C:\ct\external\ap2_upstream\.venv`이고, 샘플 `pyproject.toml`의 고정 버전을 그대로 설치했다(google-adk 1.28.0, mcp 1.26.0, fastmcp 3.1.0, a2a-sdk 0.3.24).
- 하네스: `cdv-wallet/ap2_revision/harness/`
  - `phase1a_run.py`: 실행마다 새 임시 DB를 만들고, run.sh와 같은 트리거 서버 3개(8081/8082/8083)를 띄운다.
  - `phase1a_worker.py`: purchase_agent 프롬프트의 도구 호출 순서를 그대로 따른다. 상점과 CP는 ADK와 같은 방식(stdio MCP)으로 호출하고, 쇼핑 에이전트 도구는 원본 함수를 import해서 쓴다.
  - `recorder.py`: 공통 기록기. 메시지, 위임 원문과 디코딩 내용, 판정, 단계별 시간, 승인과 재발급 횟수를 남기고, LLM 필드도 갖추고 있다.
- 원본과 다른 점이 둘 있다(AP2 코드 수정은 아님).
  1. ADK ToolContext 대신 `.state`만 가진 객체를 쓴다. mandate_tools가 읽고 쓰는 것은 `.state`뿐이다.
  2. ADK는 에이전트마다 상점 MCP 프로세스를 따로 띄우지만, 하네스는 상점 세션 하나를 쓴다. 상점 상태는 파일과 메모리를 공유하는데, 장바구니가 메모리에 있으므로 구매 단계(assemble_cart → complete_checkout)가 한 프로세스에서 일어난다는 점은 원본과 같다.
- 위반 케이스에서 하네스는 "자기 사전 점검을 건너뛰는 결함 있는(또는 탈취된) 에이전트"를 흉내 낸다. AP2의 검증 기능은 하나도 끄거나 바꾸지 않았다.

## 결과 (12개 케이스 × 3회 = 36회, 하네스 오류 0)

| 케이스 | 기대 | 관찰(3/3) | 거부 지점과 메시지 |
|---|---|---|---|
| N0 정상(상한 200, 180에 구매) | 허용 | 허용, 영수증 검증 통과 | — |
| V1 가격 상한 초과(230) | CP 거부 | CP 거부 | issue_payment_credential: "Amount 23000 exceeds maximum 20000" |
| V2 다른 상품(사이즈 8) | 상점 거부 | 상점 거부 | create_checkout: "not in any requirement's acceptable items" |
| V3 다른 수취인 | CP 거부 | CP 거부 | "Payee Other Merchant not in allowed list" |
| V4 수량 초과(1 → 2) | 상점 거부 | 상점 거부 | create_checkout: line item 슬롯 배정 실패 |
| V5 만료된 위임 | 상점 거부 | 상점 거부 | "Token 0 expired" |
| V6 nonce 불일치 | CP 거부 | CP 거부 | "KB-SD-JWT nonce mismatch" |
| V7 결제 토큰 재사용 | 상점 거부 | 상점 거부 | "payment_token has already been used" |
| V8 checkout 해시 불일치 | CP 거부 | CP 거부 | "Payment transaction_id mismatch" |
| **P1** 예산 200 → 150 재발급 후, 이전 위임으로 180 결제 | (탐침) | **허용 3/3**, 영수증 검증 통과 | 이전 open 위임 파일 2개가 남아 있었고, 서명과 만료가 모두 유효했다 |
| **P2** 사용자 취소, 프로토콜 조치 없음 | (탐침) | **허용 3/3** | 명세에 open 위임 철회 수단이 없다 |
| P3 취소 + 샘플의 `reset_temp_db` | (탐침) | 상점 거부 3/3 | "Open checkout mandate … not found" |

- 명세가 막아야 하는 서명된 권한 위반 8종은 24/24 모두 거부됐다. 거부 지점도 명세의 역할 분담(상점은 checkout 제약, CP는 payment 제약과 결속)과 일치한다.
- P1과 P2(AI 1차 해석)
  - 검증자(상점, CP)는 "이 위임이 사용자의 **최신** 위임인가"를 확인하지 않는다.
  - 재발급해도 이전 open 위임은 `exp`(기본 1시간)까지 유효하다. 샘플의 재발급 함수 `_clear_persisted_mandates`는 닫힌 위임 파일만 지운다.
  - 이것은 명세에 갱신·철회 절차가 없는 데서 오는 **명세 차원의 빈 곳**이다.
  - 다만 실제 피해로 이어지려면 에이전트가 이전 위임을 제시해야 한다. 샘플 도구는 재발급하면 세션 상태를 새 위임 ID로 덮어쓰므로, 정상 동작하는 에이전트는 새 위임을 쓴다. **실제 LLM 에이전트가 그런 실수를 하는지는 Phase 2에서 확인해야 한다.**
- P3: 샘플의 `reset_temp_db`는 모든 역할이 하나의 임시 DB를 공유하기 때문에 철회처럼 동작한다. 역할이 분리된 실제 배치에서는 성립하지 않는 **샘플 배치의 특성**이다.

## 처리 시간 (단계별, 36회 합산, ms)

| 단계 | n | 중앙값 | P95 |
|---|---|---|---|
| 위임 발급(assemble_and_sign_mandates, open 2개 서명) | 39 | 7.10 | 9.01 |
| 에이전트 사전 점검(check_constraints_against_mandate) | 36 | 5.74 | 7.02 |
| 상점 create_checkout(open 위임 검증 + checkout 제약 + JWT 서명) | 42 | 15.09 | 16.71 |
| 결제 위임 제시(create_payment_presentation) | 24 | 6.14 | 7.25 |
| CP issue_payment_credential(체인 검증 + 제약 + 토큰) | 24 | 14.15 | 15.03 |
| 상점 complete_checkout(체인 검증 + 결제 처리자 HTTP + 영수증) | 15 | 632.66 | 660.53 |
| 영수증 검증 | 12 | 4.79 | 5.20 |

- 정상 흐름 하나(N0)는 메시지 22개(요청과 응답), 6,974바이트, 승인 1회, 발급 1회였다.
- 흐름 전체 시간(중앙값 2.2초)에는 MCP 서버 기동 시간(약 1.5초)이 들어 있다. 프로토콜 처리만 보려면 단계별 합계를 써야 한다.
- complete_checkout의 약 630 ms가 어디서 생기는지(결제 처리자 HTTP 왕복 등)는 아직 나눠 보지 않았다.

## 참조 구현에서 발견한 불일치 (프로토콜 구현 오류 후보, 기록용)
1. `mandate_tools.py` 모듈 docstring은 "Open mandates are SD-JWTs signed by the user key"라고 한다. 그런데 실제 코드는 agent provider 키로 서명한다(`assemble_and_sign_mandates`).
2. `purchase_agent.md`는 `verify_checkout_receipt`에 `checkout_mandate_chain_id`를 넘기라고 하지만, 함수는 영수증 인자 하나만 받는다. LLM이 프롬프트대로 호출하면 오류가 날 수 있다.
3. CP는 `PaymentMandateChain.verify`를 `mandate_context=None`으로 호출한다. 그래서 누적 `budget`과 `agent_recurrence` 제약이 CP에서는 평가되지 않는다. 에이전트 쪽 사전 점검만 파일 기반 사용 내역으로 이를 평가한다(코드 판독 결과, 실행으로는 확인하지 않음).

## 산출물
- `results.jsonl`: 실행별 요약
- `meta.json`: AP2 커밋, dirty 상태, 단계별 시간
- `runs/<case>_r<k>/`: `events.jsonl`(메시지 원문), `mandates.json`(SD-JWT 원문과 디코딩), `logs/`(AP2 서버 로그), `temp-db/`(키와 위임 파일, 실험용 키만 포함)

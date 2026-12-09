# LLM 연결 변경 기록 (Phase 1b 이후 모든 LLM 비교군 공통)

작성 2026-12-02. 연구자 지시: Google AI Studio 대신 기존 OpenAI 키를 쓰고, ADK의 LiteLLM 연결을 이용한다. AP2 원본 저장소는 수정하지 않는다.

## 바뀐 것 (이 두 가지뿐)
1. **`AGENT_MODEL` 환경 변수**
   - 샘플은 원래 이 변수를 읽는다(`shopping_agent_v2/shopping_agent/agent.py:173`, 기본값 `gemini-3.1-flash-lite-preview`).
   - 어댑터가 이 값을 `openai/responses/gpt-6-luna`로 지정한다.
2. **ADK 모델 레지스트리에 클래스 하나 등록** (`launch_agent.py`의 `BudgetedLiteLlm`)
   - ADK의 `google.adk.models.lite_llm.LiteLlm`을 상속한 클래스로, 담당 범위는 `openai/.*`다.
   - 추가한 동작은 두 가지다.
     - 모델 호출 직전에 비용 상한을 확인한다.
     - 호출마다 장부 행을 남긴다(입력·출력 토큰, 지연, 비용).
   - 요청과 응답 내용은 LiteLlm을 그대로 통과한다.
   - 실행은 샘플의 원래 진입점 `run_server.py`를 원래 작업 폴더(`shopping_agent_v2`)에서 `runpy`로 그대로 돌린다.

## 바꾸지 않은 것
- 프롬프트 3개(`consent_agent.md`, `monitoring_agent.md`, `purchase_agent.md`)
- 도구 목록과 스키마, MCP 서버 연결 방식(`_make_mcp_toolset`)
- 위임 생성·서명·결속(`mandate_tools.py`), CP·상점·결제 처리자 검증
- 생성 파라미터: temperature, max tokens, reasoning effort 모두 지정하지 않음(공급자 기본값)
- 실행 후 AP2 저장소 `git status`가 비어 있는지 매번 확인한다.

## 경로 선택 이유
- `openai/gpt-6-luna`(Chat Completions)로 도구를 붙여 호출하면 거절된다:
  "Function tools with reasoning_effort are not supported for gpt-6-luna in /v1/chat/completions. To use function tools, use /v1/responses or set reasoning_effort to 'none'."
- `reasoning_effort='none'`을 강제하면 생성 설정을 바꾸게 된다. 그래서 그 대신 LiteLLM의 Responses API 경로(`openai/responses/`)를 쓴다.
- 확인 호출 1건 결과(장부 `results/phase1b/ledger_phase1b.jsonl`):
  - 도구 호출 정상(`check_product {"item_id":"shoe_9_0"}`)
  - 입력 55 토큰, 출력 23 토큰, 비용 $0.000017, 지연 5.8초
  - Chat Completions 경로로 거절된 첫 시도는 비용 $0이었다.

## 원본 샘플과 다른 점 (실행 방식)
- **모델 공급자**: Gemini → OpenAI. 프롬프트가 Gemini 기준으로 작성됐을 수 있으므로, 결과를 "참조 구현 + GPT"로 표기한다.
- **사용자 역할**: 웹 클라이언트(Node) 대신 스크립트 사용자(`phase1b_driver.py`)가 맡는다. 다음을 웹 클라이언트와 똑같이 보낸다.
  - JSON-RPC `message/stream` 요청
  - `sessionId` 메타데이터
  - 사용자 문장 보강(`augmentUserMessageForAgent` 이식)
  - `mandate_approved`, `check_product_now`
- **환경 문제**: 서버 실행은 run.sh 대신 드라이버가 한다(이 PC에 uv, Node, lsof가 없음).

## 모델과 비용
- 모델: `gpt-6-luna`. 단가는 입력 $0.10 / 출력 $0.50 (100만 토큰당), 프로젝트가 기존에 쓴 단가표 기준이다.
- 이후 모든 LLM 비교군에 같은 모델, 같은 경로, 같은 기본 설정을 쓴다(연구자 지시).
- 대안 `gpt-6.1-sol`(입력 $2.00 / 출력 $10.00)은 20배 비싸서, Phase 1b 상한 $0.50 안에서는 3회를 보장할 수 없다.
- 예상 비용(추정)
  - 정상 구매 1회에 모델 호출 15–30번, 호출당 입력 3–8천 토큰을 가정했다(프롬프트, 도구 스키마, 대화 이력 포함).
  - 회당 약 $0.005–0.03, 3회에 약 $0.02–0.09.
  - 상한은 $0.50(장부 누적 기준, 확인 호출 포함)이다.

## v2 추가 (2026-12-09, 계측 파일럿 P용; v1 `launch_agent.py`와 기존 결과는 그대로 둠)
- **`llm_adapter/launch_agent_v2.py`**
  - v1을 그대로 가져다 쓴다(모델 경로, 장부, 예산 상한 동일).
  - 바꾸는 것 1: ADK `get_fast_api_app`에 `session_service_uri="memory://"`를 강제한다.
    - 이유: v1 실행에서는 AP2 사본의 `shopping_agent/.adk/session.db`에 세션과 앱 상태(`app:` 키)가 실행 사이에 남았다(F2).
    - 이제 세션은 실행마다 새로 시작하고, 끝나면 사라진다.
  - 바꾸는 것 2: `EXP_CONSENT_RULE_FILE`이 있을 때만, 동의(consent) 에이전트 지시문 끝에 규칙 1개를 덧붙인다.
    - 대상은 AP2-EDR-Agent-Adapted 비교군뿐이다. 규칙 파일은 `prompts/edr_agent_adapted_rule.md`.
    - 디스크의 프롬프트 파일은 바꾸지 않는다. 메모리에 올라온 모듈 속성만 바꾼다(ADK 로더가 같은 모듈 객체를 재사용함을 확인함).
    - 덧붙이기 전·후 지시문 길이를 `EXP_ADAPTER_LOG`에 남긴다.
- **`cp_gate_hook/sitecustomize.py`** (CP 쪽 상태 확인)
  - 에이전트 환경의 PYTHONPATH 앞에 이 폴더를 넣고 `EXP_CP_GATE_URL`을 줄 때만 동작한다. AP2-Ref에는 주지 않는다.
  - 동작 조건: 현재 프로세스가 `credentials_provider_mcp` 서버일 때(작업 폴더 이름으로 판단).
  - 하는 일: 원본 CP의 `issue_payment_credential`을 감싼다. CP 자신의 검증보다 먼저 `open_checkout_hash`의 상태를 서명된 상태 서비스에서 확인한다.
    - 정책 R3a+: 직접 조회, 신선도 1초, 순번 역행 거부, 실패 시 거부.
    - active가 아니면 토큰을 발급하지 않고 `status_check_failed_at_cp` 오류를 돌려준다.
  - 모든 판정을 `EXP_CP_GATE_LOG`에 기록한다.
  - AP2 소스 파일은 수정하지 않는다.
- 생성 파라미터와 모델은 v1과 같다.

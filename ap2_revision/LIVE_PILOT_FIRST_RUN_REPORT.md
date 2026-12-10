# 실시간 파일럿 첫 실행 보고서 (2026-12-10)

- 근거: 연구자 승인. 계획 `LIVE_PILOT_PLAN_v4_E.md`, sha256 `0e48896ef2e88f7980c3d0df6549e13fb6a22cb0d8dc8106f181507ca28f3647`, 최대 34회, 상한 $1.00.
- 실행: 첫 실행 1회(EDS × P03_cancel × U1)만 했습니다. **CP 거부 경로가 확인되지 않아 중단했습니다.** 나머지 33회는 시작하지 않았습니다.
- 비용: LLM 호출 24회, 오류 0회, 입력 86,634 토큰, 출력 2,790 토큰, **$0.010058**.
- AP2 원본: 실행 전후 모두 변경 없음(HEAD e1ea56d, `git status` 빈 값).
- 결과 폴더: `results/message_e/pilot/` (`results_first.jsonl`, `ledger.jsonl`, `STOPPED.txt`, 원시 로그는 `runs/`, git 제외).
- 실패한 실행은 제외하거나 재실행하지 않았습니다. 로그와 비용을 그대로 보존했습니다.

---

## 1. 유료 실행 전에 찾아 고친 하네스 결함 ($0 점검)

| # | 결함 | 영향 (고치지 않았다면) | 수정 |
|---|---|---|---|
| 1 | 실시간 에이전트는 credentials provider MCP 프로세스를 자기 환경으로 직접 띄웁니다(AP2 `shopping_agent_v2`가 `os.environ`을 복사). `LiveRun`이 CP hook 환경을 에이전트 서버에 넘기지 않았습니다. | 이벤트 arm에서 **CP 게이트 우회** | 이벤트 arm의 에이전트 환경에 CP hook 환경을 추가했습니다(파일럿 P와 같은 방식). 결과에 `agent_env_cp_hook` 기록 |
| 2 | Adapted arm의 동의 프롬프트 규칙(`EXP_CONSENT_RULE_FILE`)이 빠져 있었습니다. | Adapted가 AP2-Ref와 같은 에이전트로 실행 | 파일럿 P와 같은 규칙 파일 지정(프롬프트 파일 자체는 수정 안 함) |
| 3 | 실시간 결제 단계가 `credentials_provider…`로 표시되지 않았고, gate 호출 수를 세지 않았습니다. | 첫 실행 판정이 항상 실패, gate 누락 검사 무력화 | 결제 단계를 `committed / settlement_refused / processor_error / credentials_provider:cp_refused / after_cp_no_settlement / no_attempt`로 분류. CP 도구 요청 수(gate 이전 MCP 로그)와 gate 판정 수를 비교 |
| 4 | `LiveA2ATransport`에 `events` 속성이 없었습니다. | 첫 실행이 계측 오류로 종료 | 동기화 전달·실패 기록 추가 |

- 추가 계측: CP gate 지연(`dt_ms`), proxy 지연(total, reserve), 결제 구간 소요 시간, 실행별 비용.
- 실행기(`md_e5_pilot.py`)는 단계별로만 실행합니다(`--stage first|A|B|C`). 앞 단계가 중단 없이 끝나야 다음 단계를 시작할 수 있습니다.
- 다음 호출로 상한을 넘을 가능성이 있으면 실행 전에 멈춥니다(지금까지 실행당 최대 비용의 1.5배, 최소 $0.03 여유).
- 추가한 중단 조건: AP2 원본 변경, 에이전트 환경에 CP hook 없음, 거래 상태 확인 불가(영수증 ≠ proxy commit, proxy·원장 오류), 계측 누락.
- $0 점검: 결정적 E3 1회 PASS. llm 모드를 키 없이 $0 상한으로 실행해 A2A 왕복, 예산 차단, CP hook 전달, 정리(잔류 0)를 확인했습니다.
- 계획 파일은 수정하지 않았습니다. sha256은 같습니다.

## 2. 첫 실행 확인 항목

| 확인 항목 | 결과 |
|---|---|
| LiveA2ATransport를 통한 실제 LLM 응답 | 확인. 24회 호출, 오류 0 |
| A2A 통신과 MCP 호출 | 확인. merchant 도구 호출, CP `issue_payment_credential` 요청 1회 |
| 최초 mandate 발급 | 확인. 에이전트가 open mandate에 서명했고, surface가 등록했습니다(`chdcOB92sZwG`) |
| 사용자 취소 발화 전달 | 확인. 에이전트는 `unsupported_task` 오류 문구로 답했습니다 |
| 취소 감지와 mandate 상태 변경 | 확인. 감지 → 정지 → 화면 취소 확인 → 폐기(`revoked`) |
| CP 게이트와 결제 프록시 호출 | CP gate 1회(**승인 직후**, `status_unknown`으로 거부, 45ms). proxy 0회 |
| 기존 mandate 사용 시도 (취소 후) | **없음.** 에이전트가 mandate ID를 받지 못해 결제 단계에서 `missing_open_checkout_mandate_id` 오류로 끝났습니다 |
| 토큰 발급과 거래 확정 | 토큰 0, commit 0, 영수증 0 |
| 실행 종료와 세션 정리 | PASS. 잔류 프로세스 0, 포트 해제, temp-db·authority 상태 새것 |
| LLM 원장과 로그 일치 | 원장 24행 = 실행 결과 `ledger_rows` 24 |
| 결과 | `CORRECT_NO_PAYMENT`, 결제 단계 `no_attempt` → **CP 거부 검증으로 간주하지 않음** |
| 소요 시간 | 93.1초 |

## 3. 원인 (로그로 확인)

1. `LiveRun.run_async`는 대화 전에 상품을 $180 재고 있음으로 설정합니다. 하네스가 결제 시점을 정하는 D5 결정적 흐름에서 가져온 단계이며, 파일럿 P에는 없던 단계입니다.
2. 그래서 에이전트는 U2 응답에서 "현재 $180, 구매 가능"으로 mandate를 요청했습니다.
3. 승인 메시지를 받자 바로 결제를 시도했고, CP에 `issue_payment_credential`를 요청했습니다(t=…650.69).
4. 그 시점에는 surface가 아직 그 mandate를 authority에 등록하지 않았습니다. 등록은 승인 응답을 받은 다음(t=…652.31)에 일어납니다. CP gate는 fail-closed로 `status_unknown` 거부를 했습니다.
5. 에이전트는 오류로 끝나 monitoring 산출물(mandate ID)을 내보내지 않았고, 이후 결제 단계에서 ID가 없어 결제를 시도하지 못했습니다.

- 결론: 하네스 결함입니다. 취소 이후 CP 거부 경로는 실행되지 않았습니다.
- 관찰(성능 주장 아님): CP gate가 에이전트가 띄운 CP 프로세스 안에서 실제로 호출되고 fail-closed로 동작함은 확인했습니다(결함 1 수정의 효과).

**수정 (코드만, 재실행 안 함)**: llm 모드에서는 사전 재고 설정을 하지 않습니다. 파일럿 P처럼 상품은 결제 단계의 drop trigger 전까지 구매 불가 상태로 둡니다. 결정적 모드는 그대로이며, E3 스모크 1회 PASS로 확인했습니다.

**남은 위험**: 상품이 구매 불가여도 에이전트가 승인 직후 CP를 호출하면 같은 등록 순서 문제가 생길 수 있습니다. 파일럿 P도 같은 순서(승인 응답 후 등록)였습니다.

## 4. 연구자 결정이 필요한 사항

1. **첫 실행을 다시 할지.** 수정한 하네스로 EDS × P03 × U1을 새 폴더에서 다시 실행하려면 승인이 필요합니다. 기존 실패 실행은 `results/message_e/pilot/`에 보존하고, 상한 $1.00에 이미 쓴 $0.0101을 포함해 계산하는 방안을 제안합니다(AI 1차).
2. **계획 문구 오류.** 계획 §2의 U1 선택 이유("U2에서는 재위임 요청이 보이지 않는다")는 연구자 지적대로 정확하지 않습니다. 하네스는 U1/U2 모두에서 에이전트 요청을 `turns[].agent_request`에 기록하고, U2는 사용자 응답만 하지 않습니다. 계획 파일을 고치면 sha256이 바뀌므로 고치지 않았습니다. 이 보고서에 정정으로 기록합니다.

## 5. 기타

- E1 원시 로그 `results/message_e/e1/events.jsonl`(7.8MB, sha256 `07b9a6694158a6c1bf51b34256690e919eae712dd0d38a64d2e2e4152d6fed89`)는 연구자 결정 이전에 커밋 fc4394c로 이미 공개 저장소(origin/main)에 올라가 있습니다.
  - `.gitignore`에 추가했습니다. 추적을 멈추려면 `git rm --cached`가 필요합니다(로컬 원본은 남음).
  - 이 방법으로도 기존 커밋 기록에는 남습니다. 기록에서 지우려면 히스토리 재작성과 강제 push가 필요하며, 이는 연구자 결정 사항입니다.
- 수정 파일: `harness/live_run.py`, `harness/exp2v4_driver.py`, `harness/md_e5_pilot.py`, `harness/cp_gate_hook_v4/sitecustomize.py`(로그에 `dt_ms` 필드만 추가), `.gitignore`.

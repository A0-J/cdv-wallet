# 외부 작업(Codex, 2026-12-11) 검토 기록 (AI 1차)

연구자가 Codex의 작업 결과 두 개를 전달했습니다. 이 문서는 그 결과를 원본 로그와 파일로 확인한 기록입니다.
- Codex 코드는 다시 실행하지 않았습니다. 확인은 파일과 원본 로그를 읽는 것으로만 했습니다.
- Codex 파일은 아무것도 수정하거나 옮기지 않았습니다.

## 1. Codex가 한 일 (파일로 확인)

| 작업 | 위치 (`C:\cdv-wallet\`, **이 저장소 밖**) | 시각 | 모드 | 비용 |
|---|---|---|---|---|
| Stage B·C 실시간 로그 감사 + 로컬 비교 240회 (EDR-Sync, VA-Stable, EDS × U1·U2 × 장애 2 × 20회) | `results/ap2-recovery/comparison.{md,json}`, `experiments/ap2_mandate_recovery.py` | 12:35–12:39 | **프로세스 내부 실행** (원본 reserve/commit 메서드 직접 호출. LLM, 네트워크, 사용자 지연 없음) | $0 |
| seq 33 원인 분석 | `results/ap2-recovery/live-p07-v1/root-cause.md` | 12:51 | 로그 분석 | $0 |
| 실제 AP2 샌드박스 재실행: P07 U2 × 장애 2 × 비교군 3, 각 1회. 상점 checkout hash를 다시 계산해 결제·CP·체크아웃 도구에 같은 값을 넘기도록 **수정한 경로** | `results/ap2-recovery/live-p07-v1/`, `experiments/ap2_bound_checkout_replay.py` | 12:51 | 실제 AP2 프로세스 + 고정 U2 재생 (LLM 없음) | $0 |
| **실시간 LLM 재시험** (붙여 주신 요약에는 없음) | `results/ap2-recovery/live-llm-bound-v1`, `-v2` | 12:55–12:57 | 실제 AP2 + `gpt-6-luna` | v1: 모델 호출 0 (오류). v2: EDR-Sync 29회, VA-Stable 28회. `llm-usage.jsonl` 기록 $0.0155 (29행). **호출 수 기준 약 $0.03 추정**, 정확한 값은 미확인 |
| 그 밖의 시도 | `live-smoke` ~ `live-smoke-5` | 12:43–12:45 | 원본 추적 감사, 1회 시도 | 비용 기록 없음 |

## 2. 사실 확인 결과

| Codex 주장 | 확인 | 근거 |
|---|---|---|
| seq 33: LLM이 checkout hash 한 글자를 잘못 넘김 (`…staG47…` → `…staH47…`) | **맞음** | 원본 `runs/EDS__P07_full_retract__U2__loss/events.jsonl`에 상점 `checkout_jwt_hash`(G)와 도구 인자 `checkout_hash`·`transaction_id`(H)가 모두 기록돼 있음 |
| Stage B U2에서 EDR-Sync는 재발급, EDS·STD-Strong은 기존 mandate 재개로 예약 | 맞음 | 이 저장소의 K6 분석과 같음 |
| Stage C 처리 방식 4칸 | 맞음 | 같음 |
| 로컬 비교: ID 유실 시 EDR-Sync 0/20, VA-Stable 20/20, EDS 20/20 | 파일상 맞음. **해석 제한** | 프로세스 내부 결정론적 반복이므로 20회는 독립 표본이 아님(연구자 지시) |
| 복구 시간 p50 6.3 ms 등 | 파일상 맞음. **비교 불가** | 프로세스 내부 처리 시간. 시간 측정 프로토콜 미고정. 이전 교훈(1.9 s는 subprocess 시작 시간) |
| 샌드박스 재실행: 유실 조건에서 VA-Stable·EDS 완료, EDR-Sync CP 거부 | 파일상 맞음 | 칸마다 1회. **수정된 경로**(hash 재계산)이고 LLM 없음. 기존 LLM 경로의 재발률이나 완료율이 아님 |
| (이 저장소의 이전 보고) "도구 인자 원문이 로그에 없다" | **이 저장소 쪽이 틀렸음** | 인자는 `events.jsonl`에 있음. `TECHNICAL_REPORT_20261211.md` §5.4와 `MESSAGE_K_REPORT.md` K6-4를 정정함 |

**추가 확인** (이 저장소에서 새로 확인한 것)
- seq 31의 원인도 로그로 확인됩니다. LLM이 checkout JWT(1,140자) payload에 4글자(`N1Yn`)를 끼워 넣어 다음 도구에 넘겼습니다. 상점이 결제 완료 시 해시한 값 `biKim…`이 거래 ID `X9nv…`와 달라져 처리기가 거절했습니다.
- **동시 실행 오염 없음**: Codex 로컬 비교(12:35–12:39)는 네트워크를 쓰지 않았습니다. Codex 실시간 실행은 12:43에 시작했고, 이 저장소의 Stage C는 12:39:26에 끝났습니다.
- AP2 원본 `e1ea56d`의 작업 트리 변경은 0입니다(검토 시점).

## 3. 기존 결정·규칙과의 충돌 (연구자 판단 필요)

| # | 내용 | 관련 결정 |
|---|---|---|
| C1 | **작업 위치가 `C:\cdv-wallet`(오래된 clone)입니다.** HEAD는 `08a3174`이고, `experiments/`, `wallet/`, `README.md`, `.gitignore`가 미추적 상태입니다. 그곳의 `/results/`는 .gitignore 대상이라 결과가 git에 들어가지 않습니다. 그 clone에서 push하면 원격과 충돌합니다 | CDV-Wallet 작업은 `C:\agentic-wallet-security\cdv-wallet`에서만 함 |
| C2 | **실시간 LLM 호출**(v2, 약 $0.015–0.03)이 승인된 계획 sha 없이 실행됐습니다 | 메시지 K 검토 §6 "현 단계에서는 추가 유료 실험을 실행하지 않는다", 유료 실행마다 계획 sha 승인 |
| C3 | **VA-Stable 구현**과 **hash 재계산 수정 경로**가 만들어졌습니다 | 메시지 K 검토 §6 "새로운 알고리즘 구현은 별도 승인 전까지 진행하지 않는다". 다만 연구자가 Codex에 직접 요청한 작업이면 그 요청이 승인에 해당하는지는 연구자가 판단 |
| C4 | hash 재계산 수정은 **에이전트 행동을 바꾸는 것**입니다(LLM이 넘긴 값 대신 검증된 값을 씀). 비교군 공통 수정으로 채택하면, 이전 실시간 결과(Stage A–C)와 조건이 달라집니다 | 비교군·판정 규칙 변경 없음(K6 조건) |
| C5 | 로컬 비교의 "20/20"을 비율로 보고했습니다 | 결정론적 반복은 독립 표본이 아님 |

## 4. 이 저장소의 계획과 비교

- Codex의 VA-Stable 결과는 `VA_STABLE_DESIGN_AND_COMPARISON_PLAN.md` §3.7의 사전 예측과 방향이 같습니다.
  - 유실 시 VA-Stable ≈ EDS > EDR-Sync
  - 사용자 승인 동작은 같음
  - 서명 객체는 EDS가 적음 (Codex 표기: 전자서명 2개 vs 1개)
- 다만 Codex 구현이 이 설계의 요구사항을 갖췄는지는 확인하지 않았습니다. 확인할 항목은 다음과 같습니다.
  - 조회 고정(pin)
  - 서명된 조회 응답
  - L ↔ task ↔ h_v 결속
  - 유출 사본 부활 지표(S4)
  - stale 조회 장애
- **Codex 비교는 2×2 중 EDS+VA 칸이 없습니다.** 논리 ID 효과와 객체 재사용 효과의 상호작용은 추정되지 않았습니다.

## 5. 결정이 필요한 것

1. Codex 결과를 연구 기록으로 쓸지
   - 쓴다면: `C:\cdv-wallet`에서 이 저장소로 옮길 범위(코드, 결과), 그리고 출처를 "외부 작업"으로 표시할지
   - 쓰지 않는다면: 참고만 하고 보존
2. 실시간 LLM 호출(C2)의 비용 기록과 승인 처리
3. hash 재계산 수정(C4)을 공통 수정으로 채택할지. 채택하면 이후 실시간 결과는 Stage A–C와 따로 보고해야 함
4. seq 31·33 원인을 "추정"에서 "로그로 확인"으로 바꿀지 (결정 ① 보완)

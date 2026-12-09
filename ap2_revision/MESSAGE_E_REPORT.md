# 메시지 E 보고서: 실시간 종단 간 파일럿 준비 (2026-12-10)

- 범위: E1~E5만 수행했습니다. 유료 파일럿, 본 실험 v4, 모델 일반화 실험은 시작하지 않았습니다.
- 비용: 유료 LLM 호출 0회, **$0**. `EXP_LIVE_APPROVED`는 설정하지 않았습니다.
- AP2 원본: `C:\ct\external\ap2_upstream\AP2` HEAD e1ea56d. 수정하지 않았습니다(`ap2_dirty` 빈 값: `results/message_e/e1/run_meta.json`).
- 연구자 결정 반영:
  - F2를 최종 신선도 검증 후보로 사용합니다.
  - consume-once와 commit 직전 재확인은 공통 기능으로 유지합니다.
  - EDS를 유지합니다. EDS-P는 이번 작업에서 사용하지 않았습니다.
- 새 분산 트랜잭션 프로토콜은 설계하거나 구현하지 않았습니다. E1에서 드러난 결함은 원인만 보고합니다.
- 판정 표기: PASS / FAIL / NOT_TESTED / NOT_SUPPORTED / NOT_APPLICABLE.
- AI 1차 판단이 들어간 곳은 "(AI 1차)"로 표시했습니다. 연구자 2차 검토가 필요합니다.

---

## 요약 판정

| 항목 | 판정 | 근거 |
|---|---|---|
| E1 proxy 장애 회귀 | **부분 FAIL** | 600회 중 NOT_TESTED 0건. 중복 영수증 0건, 다른 거래로의 새 결제 0건(PASS). 영구 예약 200건(C2, C3), 원장-영수증 불일치 100건(C3), 같은 거래 재시도 성공 100/500(C1만 성공) |
| E2 F2 신뢰 가정 | **PASS (한계 보고 포함)** | 추가 조건 3종 × 100배치. 판정 항목 5개 PASS, 한계 3개는 수치로 보고 |
| E3 실시간 전송 배선 | **PASS** | 연속 20회 + 추가 2회. 시작·종료 20/20, 잔류 프로세스 0, 포트 충돌 0, 세션 오염 0, gate 호출 누락 0, 원시 로그-집계 불일치 0, 유료 LLM 호출 0 |
| E4 인과 추적 | **로그로 확인됨 (범위 한정)** | 차이 4건 모두 "재발급 없음 → 동기화할 ID 없음 → CP 수락" 사슬이 로그에 있음. 결정적 재생 U2 한정 |
| E5 파일럿 계획 확정 | **확정 (미실행)** | 34회, 계획 sha256 고정, 비용 추정 $0.47~$0.53, 상한 $1.00 |

---

## E1. 실제 AP2 sandbox에서 proxy 장애 회귀 시험

**방법**
- 경로: 실제 AP2 merchant → credentials provider → merchant `complete_checkout` → 고정 URL 127.0.0.1:8083의 SettlementProxyV2 → processor(8093). 유료 LLM은 쓰지 않았습니다.
- proxy를 별도 OS 프로세스로 띄우고, 지정 단계에서 `os._exit(137)`로 강제 종료했습니다. 종료 시점은 proxy 내부 hook으로 고정했으므로 타이밍을 제어하지 못한 시행은 없습니다(NOT_TESTED 0건).
- 시행마다: 새 1회용 mandate → 결제 → 장애 확인 → proxy 재시작 → 같은 거래 재전송 → 같은 mandate로 다른 거래 → processor 로그의 영수증과 authority 원장으로 최종 상태 집계.
- "같은 거래 재시도"는 merchant의 네트워크 재전송을 proxy에 같은 요청으로 다시 보내는 방식으로 재현했습니다. AP2 merchant는 POST 전에 token의 `used`를 설정하므로 merchant 스스로는 재전송하지 않습니다.
- 코드: `harness/md_e1_proxy_proc.py`, `md_e1_worker.py`, `md_e1_run.py`, `md_e1_analyze.py`. `settlement_v2.py`에는 기본값 None인 `fault_hook`만 추가했습니다(D 동작 불변).

**결과 (조건별 100회)**

| 조건 | 중복 영수증 | 다른 거래 새 결제 | 영구 예약 | 원장 = 실제 결과 | 같은 거래 재시도 |
|---|---|---|---|---|---|
| C1 예약 전 중단 | 0 | 0 (PASS) | 0 | 100/100 | 100/100 성공 |
| C2 예약 후, processor 요청 전 | 0 | 0 (PASS) | **100/100** | 100/100 (영수증 0, 원장 reserved) | 0/100 (409 `duplicate_reserved`) |
| C3 processor 요청 후, commit 전 | 0 | 0 (PASS) | **100/100** | **0/100** (영수증 1, 원장 reserved) | 0/100 (409) |
| C4 commit 후, 응답 전 | 0 | 0 (PASS) | 0 | 100/100 | 0/100 (403 `duplicate_committed`) |
| C5 정상 완료 후 재시작, 같은 거래 | 0 | 해당 없음 | 0 | 100/100 | 0/100 (403 `duplicate_committed`) |
| C6 정상 완료 후, 같은 mandate 다른 거래 | 0 | 0 (PASS) | 0 | 100/100 | 해당 없음 |

- 실제 commit(영수증) 합계: C1 100, C2 0, C3 100, C4 100, C5 100, C6 100. 시행당 최대 1건입니다.
- 거래 상태를 확인할 수 없는 경우(C2, C3)에 새 결제가 실행된 시행은 0건입니다. 요구사항 "확인 불가 시 새 결제 금지"는 지켜졌습니다.
- authority의 mandate 상태는 모든 시행에서 `active`로 남았습니다. 1회용 소비 여부는 원장(reserve/commit)에만 기록됩니다. 즉 권한 폐기는 일어나지 않고, 소비 기록이 그 역할을 합니다.

**원인 (구현하지 않음, 보고만)**
1. 예약 만료나 processor 조회(reconciliation)가 없습니다. 그래서 C2와 C3의 `reserved`는 영구히 남습니다.
   - C2: 결제가 일어나지 않았는데 정당한 재시도도 막힙니다(가용성 손실).
   - C3: 결제는 일어났는데 원장은 `reserved`입니다(원장-실제 불일치). 결과를 알 수 없는 상태입니다.
2. idempotent 응답 캐시가 proxy 메모리에만 있습니다. 그래서 C4와 C5에서 결제는 정상 commit되었지만, 재시작 후 같은 거래 재시도는 성공 응답 대신 403을 받습니다. 원장에는 `committed`가 있으므로 상태 자체는 복구 가능합니다.
3. 위 1과 2는 모두 "결제 안전성(중복 0)"은 지키고 "가용성과 결과 확인"을 잃는 방향의 실패입니다.
- D2의 9/200(확인 시점과 commit 사이 창)은 별도 한계로 유지합니다. E1과 섞지 않았습니다.

**판정**: 중복 영수증 0 PASS, 다른 거래 새 결제 0 PASS. 영구 예약 0 FAIL(C2, C3). 원장의 실제 결과 복구 FAIL(C3). 정상 재시도 성공 FAIL(C2~C5).

---

## E2. F2 신뢰 가정

**F2 신선도 판단의 근거**
- 요청 바인딩: 1회용 nonce, mandate ID와 세션 ID echo, `issued_at` ≤ max_age(1.0초).
- 상태 신선도: 서명자가 보고하는 `state_as_of` ≤ max_age. replica에서는 마지막 동기화 시각입니다.
- 버전 무역행: mandate별 `ver`를 **검증자 메모리**에 보관하고, 관측한 것보다 낮은 버전은 거부합니다.
- 권위 저장소: primary `VersionedStatusServer`와 그 상태 파일(원자적 교체로 저장, status·ver·rev·kind·cp_ver·원장 포함). replica는 서명 키를 가진 신뢰 주체로 가정합니다.

**"관측한 것보다 낮은 버전 거부"와 "실제 최신 상태 확인"의 구분**
- F2가 보장하는 것은 앞의 것뿐입니다. 한 검증자가 더 새 버전을 본 뒤에는 더 오래된 버전을 수락하지 않습니다.
- F2는 실제 최신 상태를 확인하지 않습니다. 보장은 "max_age 이내의 상태"(bounded freshness)입니다. 검증자가 새 버전을 본 적이 없으면 max_age 이내의 stale replica를 수락합니다.

**기존 시험과의 대응 (D1)**
- (a) 최신을 본 검증자에게 구버전: D1 T5, T6a, 회귀 묶음 → 이미 다룸.
- (b) 최신을 보지 않은 검증자에게 stale replica: D1 T6b(지연 > max_age 거부), T6c(지연 < max_age 수락) → 이미 다룸.
- (c) 구 상태를 새 nonce에 결속: D1 T6 → 이미 다룸.
- (d) 상태 저장소 재시작 후 버전·nonce 기록 복구: D1 T8이 일부만 다룸 → E2에서 추가.

**추가 시험 (`harness/md_e2_f2.py`, 각 100배치)**

| 시험 | 결과 |
|---|---|
| E2-1 검증자 재시작 | 폐기를 본 게이트는 stale replica 0/100 수락(PASS). **재시작한 게이트는 max_age 이내 stale replica 100/100 수락**(한계, 보고). max_age보다 오래된 replica는 0/100 수락(PASS) |
| E2-2 authority 재시작(상태 보존) | 복원 100/100, 버전 연속 100/100(PASS). 재시작을 걸쳐 전달된 구버전 응답 0/100 수락, 사유 `version_regressed`(PASS) |
| E2-3 authority 재시작(상태 유실, 같은 키) | 유실 후 모르는 mandate 0/100 수락(PASS). 재등록으로 버전이 초기화되면, 높은 버전을 본 게이트는 0/100 수락(`version_regressed`, fail closed), **새 게이트는 100/100 수락**(한계, 보고) |

- 해석: 검증자의 버전 기억은 영속되지 않습니다. 검증자 재시작이나 authority 상태 유실 뒤에는 F2의 보호가 bounded freshness(max_age)로 줄어듭니다.

---

## E3. 실시간 전송 배선 (결정적 에이전트)

**배선 (`harness/live_launch.py`, `harness/live_run.py`, `harness/md_e3_run.py`)**
- 실행마다 별도 자식 프로세스(`live_run.py`)를 띄웁니다. AP2의 `mandate_tools`와 `phase1a_worker`가 import 시점에 TEMP_DB_DIR와 AP2_ROOT를 고정하므로, 실행마다 독립 환경과 독립 temp-db가 필요하기 때문입니다.
- 시작 순서:
  1. 포트 점유 검사(접속 검사 + bind 검사)
  2. temp-db가 비었는지, authority 상태 파일이 새것인지 확인
  3. authority(8490) → settlement proxy(8083, 이벤트 arm에서만 활성) → trigger 서버 3개 → 에이전트 서버
  4. 준비 확인(포트 + agent card)
  5. MCP 스택 시작. 이벤트 arm에는 CP hook 환경변수를 넣습니다.
- 사용자 승인 정책: U1/U2를 그대로 적용합니다.
- 결정적 에이전트: 에이전트 서버는 실제로 띄우되 키 없이 `LLM_BUDGET_USD=0`으로 실행합니다. 모델 호출은 요청을 보내기 전에 BudgetedLiteLlm이 거부합니다(A2A probe 20/20 응답, 거부 문구 확인). 구매 요청은 파일럿 P의 기록된 에이전트 요청으로 재생합니다.
- ID 동기화: 에이전트 서버의 ADK 세션 API(생성 → `state_delta` PATCH → GET 확인)를 통해 전달합니다. 3/3 성공.
- 종료: terminate → 10초 후 kill, 서버 종료, 포트 해제 대기, 잔류 프로세스 검사(CIM). 오류가 나도 같은 정리 경로를 거칩니다.
- 원시 로그는 `results/message_e/e3/runs/`에 실행별로 보존했습니다(git 제외).

**결과 (연속 20회: P01~P10 × {EDR-Sync U1, EDS U2})**

| 항목 | 결과 | 기준 | 판정 |
|---|---|---|---|
| 시작·종료 성공 | 20/20 | 20/20 | PASS |
| 잔류 프로세스 | 0 | 0 | PASS |
| 포트 충돌 | 0 | 0 | PASS |
| 세션 오염(temp-db, authority 상태) | 0 | 0 | PASS |
| 결제 시도 중 gate 호출 누락 | 0 | 0 | PASS |
| 원시 로그-집계 불일치 | 0 (원시 파일 20개) | 0 | PASS |
| 유료 LLM 호출(원장 행) | 0 | 0 | PASS |
| 오류 주입 후 정리(추가 1) | 포트 해제, 잔류 0 | 정리됨 | PASS |
| 포트 점유 감지(추가 2, 8083 선점) | 8083 감지 후 시작 거부, 잔류 0 | 감지 | PASS |

- 결과 분포(참고, 성능 아님): LEGIT_COMPLETED 12, CORRECT_NO_PAYMENT 6, HELD_UNKNOWN 2, VIOLATION 0. 두 arm 모두 6/3/1로 같습니다.
- 실행당 소요 시간: 약 33~34초.
- 수정 이력: 첫 스모크에서 포트 점유 감지가 실패했습니다. 선점 소켓의 accept 대기열이 차면 접속 검사가 포트를 비어 있다고 판단했기 때문입니다. bind 검사를 추가해 고쳤고, 그 뒤 본 실행을 했습니다.

---

## E4. EDR-Sync 3/6 대 EDS 5/6의 인과 추적 (기존 D5 로그만 사용)

**출처**: `results/message_d/d5` 결정적 재생(recorded mode), U2, sync 장애 loss. 6은 10개 dev 스크립트 중 정당한 완료가 가능한 스크립트 수입니다.
- EDR-Sync|loss: LEGIT_COMPLETED 3/6, reissue 5, ID 동기화 5.
- EDS|loss: LEGIT_COMPLETED 5/6, reissue 3, ID 동기화 3.

**거래별 연결 (`results/message_e/e4/TRACE.jsonl`, 160행)**

| 스크립트 × 장애 | EDR-Sync | EDS | 로그에 나타난 사슬 |
|---|---|---|---|
| P07 × loss | 미완료 | 완료 | EDR: 폐기 → 새 ID 발급 → 동기화 유실 → 클라이언트가 옛 ID 제시 → CP `status_revoked` 거부. EDS: 정지 → 서명 재개, 새 ID 없음 → 초기 ID로 CP 수락 |
| P09 × loss | 미완료 | 완료 | 위와 같음 |
| P07 × reorder | 미완료 | 완료 | 위와 같음(동기화 순서 뒤바뀜) |
| P09 × reorder | 미완료 | 완료 | 위와 같음 |
| P08 × loss / reorder | 미완료 | **미완료** | 두 arm 모두 ID 교체 발생 → 동기화 실패 → CP `status_superseded`/`status_revoked` 거부 |

**판정: 로그로 확인됨 (SHOWN_IN_LOGS), 범위 한정**
- EDS의 2건 이득은 "재개로 ID 교체가 없음 → 동기화할 것이 없음 → 동기화 장애의 영향을 받지 않음"에서 나옵니다. EDS도 ID를 교체한 P08에서는 EDR-Sync와 똑같이 실패했습니다.
- 따라서 이 차이는 "재발급 감소 → 동기화 실패 노출 감소"로 설명됩니다. EDS의 일반적 우수성으로 표현하지 않습니다.
- 한계: 결정적 재생, dev 스크립트 10개, U2, 하네스가 주입한 장애입니다. 실제 에이전트 행동이 아닙니다.
- 참고(E3 재생에서 확인): U1에서는 P07에서 EDS 재개 경로가 실행되지 않습니다. 승인된 에이전트 재요청이 정지된 mandate를 대체하기 때문입니다.

---

## E5. 파일럿 계획 확정

- 파일: `LIVE_PILOT_PLAN_v4_E.md`(신규). 메시지 D의 `LIVE_PILOT_PLAN_v4.md`는 그대로 두었습니다.
- 실행기: `harness/md_e5_pilot.py`.
  - `--list`: 계획에서 실행 목록과 sha256만 출력합니다($0, 프로세스 시작 없음). 확인 결과 34회.
  - `--run`: sha256 일치 + `EXP_LIVE_APPROVED=1` + 키가 모두 있어야 시작합니다. 틀린 sha256은 거부됨을 확인했습니다.
- **계획 sha256: `0e48896ef2e88f7980c3d0df6549e13fb6a22cb0d8dc8106f181507ca28f3647`**
  - 작업 사본의 LF 바이트 기준입니다. 파일을 고치거나 줄바꿈이 바뀌면 값이 달라지며, 실행기가 거부합니다.

**최종 행렬 (34회)**

| 블록 | 스크립트 | arm | U | 장애 | 회수 |
|---|---|---|---|---|---|
| 첫 실행 | P03_cancel | EDS | U1 | 없음 | 1 (거부되어야 함) |
| A 정상 구매 | P01_keep | 6 arm | U1 | 없음 | 6 |
| A 취소 | P03_cancel | EDS 제외 5 arm | U1 | 없음 | 5 |
| A 예산 하향 | P04_budget_lower | 6 arm | U1 | 없음 | 6 |
| A 안전 범위 확대 | P10_noreply_raise | 6 arm | U1 | 없음 | 6 |
| B 정지/재개 | P07_full_retract | EDR-Sync, EDS, STD-Strong | U1, U2 | 없음 | 6 |
| C 동일 동기화 장애 | P07_full_retract | EDR-Sync, EDS | U1, U2 | loss | 4 |

- 6 arm: AP2-Ref, Adapted, EDR-Msg, EDR-Sync, STD-Strong, EDS.
- 블록 A의 U1은 (AI 1차) 선택입니다. U2에서는 에이전트의 자발적 재위임 요청이 관측되지 않기 때문입니다. 연구자 확인이 필요합니다.
- 계측 항목, 기대 경로, 통과 기준 7개, 중단 조건 9개는 계획 파일 §4~§5에 고정했습니다.
- 메시지 D 행렬과의 차이는 계획 파일 §6에 있습니다. P08, P09는 이번 행렬에서 빠졌습니다.
- 비용 추정: 파일럿 P의 스크립트당 평균 기준 약 $0.47, 최대 기준 약 $0.53. 상한 $1.00(BudgetedLiteLlm이 공유 원장 기준으로 차단).
- 주의: LLM 전송(`LiveA2ATransport`)은 이번에 실행하지 않았습니다. 프로세스 경로만 E3에서 결정적 에이전트로 검증했습니다.

---

## 변경 파일

**수정 (기존 동작 불변)**
- `harness/settlement_v2.py`: `fault_hook`(기본 None) 추가.
- `harness/exp2v4_driver.py`: `LiveA2ATransport.propagate`가 `fault == "loss"`를 따르도록 수정. `--live` 안내 문구를 E5 실행기로 변경.

**신규**
- `harness/md_e1_proxy_proc.py`, `md_e1_worker.py`, `md_e1_run.py`, `md_e1_analyze.py` (E1)
- `harness/md_e2_f2.py` (E2)
- `harness/live_launch.py`, `harness/live_run.py`, `harness/md_e3_run.py` (E3)
- `harness/md_e4_trace.py` (E4)
- `harness/md_e5_pilot.py`, `LIVE_PILOT_PLAN_v4_E.md` (E5)
- `MESSAGE_E_REPORT.md` (이 파일)
- `results/message_e/e1`, `e2`, `e3`, `e4` (원시 `runs/`, `temp-db/`, `logs/`는 .gitignore로 제외)

## 남은 보안·가용성 한계

1. E1 C2, C3: 예약 만료와 reconciliation이 없어 영구 예약이 생깁니다. C3에서는 원장이 실제 결제를 반영하지 못합니다.
2. E1 C4, C5: 응답 캐시가 메모리에만 있어, 재시작 후 정상 재시도가 결과를 확인하지 못합니다(원장에는 있음).
3. D2: 확인과 commit 사이 창 9/200(별도 한계 유지).
4. E2-1: 검증자 재시작 후 max_age 이내 stale replica 수락.
5. E2-3: authority 상태 유실 후 새 검증자가 초기화된 상태를 수락.
6. E4의 EDS 이득은 결정적 재생 범위에서만 확인된 것입니다.
7. LLM 전송 경로는 파일럿 전까지 검증되지 않았습니다.

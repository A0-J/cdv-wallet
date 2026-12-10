# 메시지 G 보고서: 작업 수준 승인 상태와 서명 도구 hook (2026-12-10)

- 결론: **G1~G6 모두 PASS.** 지시에 따라 여기서 중단합니다. 실시간 파일럿 재시험과 본 실험은 시작하지 않았습니다.
- 비용: 이번 작업의 유료 호출은 0회입니다(모든 실행의 ledger 행 0). 누적 유료 비용은 **$0.010058** 그대로입니다.
- AP2 원본: `C:\ct\external\ap2_upstream\AP2` HEAD e1ea56d, 변경 없음. 모든 RESULTS.json의 `ap2_dirty`가 빈 값입니다.
- 코드 고정: `results/message_g/CODE_PIN.json`
  - 파일 14개의 SHA256(작업본과 LF 기준)을 기록했습니다.
  - 결합 SHA256(LF 기준)은 `6148fff9f87b2f12df934f5c6cc867101d81abd589b5eccecefe4cdb1e41cddf`입니다.
  - 기준 커밋은 1474f6f입니다.
  - 계획 해시 0e48896e…3647은 바뀌지 않았지만 하네스는 바뀌었으므로 따로 고정했습니다.
- 표기: 판정은 PASS / FAIL / NOT_TESTED로 적고, AI의 1차 판단에는 "(AI 1차)"를 붙였습니다. 실패한 실행을 제외하거나 다시 실행한 경우는 없습니다. 재실행한 G4는 기존 결과에 덮어쓰지 않고 별도 폴더에 보존했습니다(G4 참조).

---

## G1. 작업 수준 승인 상태

**새 구성요소: `harness/task_authority_g.py` `TaskAuthority`.** 권한 서버(`r3n_v2.VersionedStatusServer`)에 붙입니다. r3n_v2 코드는 바꾸지 않았습니다.

| 상태 | 내용 |
|---|---|
| `tasks[task]` | `{user, session, gen, status: open / approved / changed / cancelled}` |
| `approvals[aid]` | `{task, user, session, scope{variant, cap, qty, items}, gen, state: pending / used / void}` |
| `mandate_task[h]` | mandate → task |

**작업 상태 전이 (모두 `with self.lock` 안에서 수행)**

| 전이 | 호출 주체 | 효과 |
|---|---|---|
| `open_approval` (L92) | 신뢰 surface, 프로세스 내부 전용 (HTTP 경로 없음) | gen+1, status=approved, 같은 작업의 기존 pending → void, 새 승인을 gen과 함께 pending으로 추가 |
| `change_event` (L132) | 신뢰 surface (변경 감지 시) | gen+1, approved → changed, pending → void |
| `cancel_task` (L110) | 신뢰 surface (취소 확인 시, EDR 포함) | gen+1, status=cancelled, pending → void, 작업의 종결되지 않은 mandate → revoked |
| `register_signed` (L190) | 서명 hook (HTTP POST `/register_signed`) | 아래 검사를 모두 통과해야 active로 등록되고 승인은 used가 됨 |

**`register_signed` 검사 순서**
- 서명·제약 검증은 lock 밖에서 수행합니다. 순수 계산이기 때문입니다.
- 그다음 **하나의 임계 구역** 안에서 다음을 차례로 검사합니다.
  1. 작업이 존재하는가
  2. (user, session)이 작업 소유자와 같은가
  3. 승인을 확정한다. aid 힌트가 있으면 같은 신원의 것이어야 하고, 없으면 그 신원의 pending 승인이 유일해야 한다
  4. 승인이 pending인가
  5. 작업 status가 approved인가
  6. 승인의 gen이 작업의 gen과 같은가
  7. mandate가 승인 범위(variant, cap, qty, items) 안에 있는가
  8. 처음 보는 해시인가
- 모두 통과하면 등록(`reg._register_core`, C-SUP 포함)하고 승인을 used로 바꿉니다.

**mandate 전이:** 변경 없음 (`eds_registry_v2`: active / suspended / revoked / superseded / expired, 종결 상태에서는 나오지 않음).
- 차이는 두 가지입니다. 등록은 오직 `register_signed`를 통해서만 이뤄집니다(`register()`를 직접 부르면 거부). 그리고 `cancel()`은 `cancel_task`에 위임합니다.
- `task_auth`가 없으면 메시지 D~F와 동작이 같습니다.

**요구 속성 충족**

| 요구 | 방법 | 확인 |
|---|---|---|
| 1. 등록된 mandate가 없어도 취소 상태 보존 | 작업 tombstone(status=cancelled, gen+1) | G4 REG-05a, G5 `no_task_tombstone` 변이 포착 |
| 2. 취소 전 승인 기반 지연 등록 거부 | 취소 시 pending → void, gen 비교 | G4 REG-05a/b, G5 K2 |
| 3. 등록·취소의 원자성 | 같은 RLock 임계 구역 (아래) | G5 스레드 시험, `non_atomic` 변이 |
| 4. gen은 authority만 관리 | gen은 `open_approval` / `change_event` / `cancel_task`(모두 프로세스 내부)에서만 증가. 에이전트 쪽 경로는 읽기(`/approval_status`)와 `register_signed`뿐 | G5 K4 (에이전트 쪽 연산이 gen·status를 바꾸지 않음) |
| 5. user·session·task·scope 바인딩 | 승인 레코드에 모두 포함, 등록 시 대조 | G4 REG-10, REG-11 |
| 6. 중복 등록으로 REVOKED·SUPERSEDED 초기화 불가 | 해시 재사용 거부(`already_registered`) + 승인 1회 사용 | G4 REG-06/06s, G5 `allow_reregister` |
| 7. 취소 후 새 승인은 새 gen | `open_approval`의 gen+1 | G4 REG-07 (gen 1 → 4) |
| 8. EDR 정책에서도 취소가 authority에 도달 | `v4_core.Surface.surface_step` L219: task_auth가 있으면 EDR도 `reg.cancel(task)` 호출 | G4 EDR-Sync REG-05~08, G6 EDR-Sync P03 |

**원자성 제공 위치**
- `TaskAuthority.__init__`에서 `srv.lock`을 RLock으로 교체합니다. 상태·원장·레지스트리 쓰기와 작업 상태가 이 lock 하나를 공유합니다. `MandateRegistryV2`는 `task_auth.lock`을 씁니다(`eds_registry_v2.py` L68).
- 등록의 검사와 쓰기는 `register_signed`의 `with self.lock` 하나 안에서 일어납니다(task_authority_g.py L198~).
- 취소의 gen 증가, void 처리, revoke는 `cancel_task`의 `with self.lock`(L111)에서 일어납니다.
- 변경 감지 처리는 `v4_core.Surface.on_utterance`의 `with self.ta.lock`(L149)에서 이뤄집니다. `change_event`와 정책(suspend/revoke)을 같은 임계 구역에서 수행합니다.
- 정당성 판정에는 구성요소 간 시각 비교를 쓰지 않습니다. 타임스탬프는 측정용으로만 기록합니다.

**지시 범위를 넘는 추가 1건 (연구자 확인 필요)**
- `change_event` 전이를 추가했습니다. 다음 경쟁을 G4를 작성하면서 확인했습니다.
  - surface가 변경 감지 시점에 아직 장부에 올리지 않은 mandate가 있을 수 있습니다.
  - 그 mandate의 등록이 "변경 감지"와 "취소 확인" 사이에 끝나면, surface는 active mandate가 있다고 보고 취소 확인 단계를 건너뜁니다.
- 대응
  - 변경 감지 시 pending 승인을 void로 만들고 gen을 올립니다.
  - authority에만 등록되고 surface 장부에 없는 mandate는 `_adopt`로 가져와 정책을 적용합니다.
- 효과: 변경 이전 승인으로는 더 이상 등록할 수 없습니다. 모든 정상 발급 경로는 서명 직전에 새 승인을 엽니다(`md_common.issue`).
- G3에서 D3 재생 120회의 결과가 이전과 같음을 확인했습니다.

---

## G2. 서명 도구 hook

**정확한 위치**
- AP2 `shopping_agent_v2/shopping_agent/mandate_tools.py`의 모듈 속성 `assemble_and_sign_mandates`를 감쌉니다(`harness/sign_hook_g.py` `install` L47, 교체 L129). AP2 파일은 수정하지 않았습니다.
- ADK 도구 `assemble_and_sign_mandates_tool`은 모듈 전역을 통해 이 함수를 부르므로, 같은 wrapper가 세 경로를 모두 덮습니다.
  - 에이전트 프로세스: `llm_adapter/launch_agent_v2.py` L46~51
  - 하네스: `live_run.py` L182, `Harness.issue`
  - 신뢰 surface 발급: `surface_issue.py` L25~28
- 신원(user, session, task)은 환경변수 `EXP_WALLET_*`나 하네스 설정에서 옵니다. LLM 출력에서 받지 않습니다. `mandate_request`의 `approval_id`는 신뢰하지 않는 힌트로만 전달합니다.

**순서 (실패하면 그 단계에서 거부)**
1. GET `/approval_status`로 이 신원의 pending 승인을 사전 확인합니다. 없거나 authority에 연결되지 않으면 서명하지 않습니다.
2. AP2 원래 서명 함수를 실행합니다.
3. temp-db에 저장된 SD-JWT를 다시 읽어 해시가 맞는지 확인합니다.
4. 5. POST `/register_signed`로 authority가 작업 상태·gen·신원·범위를 검사하고 원자적으로 등록합니다.
6. 등록에 성공한 뒤에만 mandate ID를 반환합니다.

- 3~5단계에서 실패하면 저장된 파일을 지우고 `SigningHookRefused(ValueError)`를 냅니다. 원래 함수의 예외 외의 오류도 모두 거부로 바꿉니다. 등록 실패는 발급 성공으로 취급하지 않습니다.

**원 도구의 노출 경로 (확인 결과)**
- AP2 서명 함수는 **반환 전에** 두 SD-JWT를 temp-db에 저장합니다.
- `_logger.info('DEBUG: open_checkout_sdjwt=…')`로 **원문을 로그에 남깁니다**.
- 호출할 때마다 이전에 저장된 mandate 파일을 지웁니다(`_clear_persisted_mandates`).
- hook은 로그를 회수할 수 없습니다. 그래서 G4의 모든 거부 사례에서 서명 직후 사본을 확보해 temp-db에 복원한 뒤 결제를 시도했습니다. **CP 게이트가 모두 거부했습니다**(`status_unknown`, `status_revoked`, `status_superseded`, 장애 중에는 `status_unavailable`).
- CP Gate와 Payment Proxy는 그대로 유지했습니다.

**승인 증거 신뢰 경계**

| 신뢰 | 비신뢰 |
|---|---|
| 신뢰 surface의 `open_approval` / `change_event` / `cancel_task` (권한 서버와 같은 프로세스, HTTP 경로 없음. `/open_approval`은 404, G4 REG-09b) | 에이전트 프로세스가 보내는 모든 것: 서명된 mandate, aid 힌트, 신원 필드 (신원은 작업 소유자·승인과 대조) |
| 하네스·에이전트 프로세스의 환경변수 신원 설정 | LLM이 만든 `mandate_request`의 내용 (범위는 승인과 대조) |
| 에이전트 제공자 공개키 (처음 사용할 때 고정) | |

---

## G3. 공통 적용

| arm | 적용 | 확인 |
|---|---|---|
| EDS, EDR-Sync | 적용 | G4, G6 (실제 프로세스 경로) |
| STD-Strong | 적용 (단계 조건 동일) | G3 재생 |
| Adapted, EDR-Msg | 적용 (같은 Surface / 레지스트리 / hook 코드, EDR 정책) | 실행 시험 NOT_TESTED: 채널(msg, agent_notice)이 실시간 에이전트를 필요로 해 $0 재생이 지원되지 않습니다 |
| AP2-Ref | 변경 없음 | – |
| EDS-P | **제외** (`v4_core.TA_EXCLUDED`, `live_run` L171~172) | 평가하지 않음 |

- STD-Strong과의 차이: 전체 조건 표시 후의 사용자 재개(user-signed resume)가 변경 이벤트와 같은 임계 구역 안에서 일어납니다. 그래서 작업 status가 changed인 동안에도 사용자 서명 재개로 suspended mandate가 다시 active가 될 수 있습니다. 기존 정의대로이며, D3 BMC J2가 이를 다룹니다.
- G3 재생(`harness/md_g3_replay.py`, `results/message_g/g3_replay/`)
  - D3의 기록 에이전트 재생 120회(P01~P10 × U1/U2 × recorded/no_rerequest × 3 arm)를 authority를 붙이고 모든 발급을 `register_signed`로 거쳐 실행했습니다.
  - 결과(outcome, 확정, 재발급, ID 동기화, 사용자 서명, 최종 상태)가 원본 D3와 **120/120 같고**, 발급 오류는 0입니다. **PASS**

---

## G4. 등록 회귀 시험 (`harness/md_g4_reg.py`)

- 경로: 실제 AP2 프로세스 경로(LiveRun, 결정론적 에이전트, $0)에서 결제는 merchant → CP gate → merchant → proxy → processor를 거칩니다.
- 조건: 시행마다 새 작업과 새 Surface를 씁니다. EDS와 EDR-Sync에서 24개 행을 각 10회씩 돌려 arm당 240회입니다.
- 시행별 기록: 승인 ID 앞 8자와 gen, 작업 ID, mandate ID, authority 순서 번호와 hook 단계 목록(논리적 순서), authority 판정, 반환 여부, CP 호출과 판정, 토큰, 확정, 영수증, 상태 전이, 원시 로그 경로.
- 결과 폴더
  - `results/message_g/g4_reg/`: 첫 실행
  - `results/message_g/g4_reg_pinned/`: 고정 코드로 재실행
- 재실행 이유: 첫 실행 뒤 EDS-P 제외 코드와 ARM_ELEMENTS 설명만 추가되었습니다. 이 둘은 EDS와 EDR-Sync의 동작에 영향을 주지 않습니다. 첫 실행이 실패해서 다시 돌린 것이 아니며, 두 실행 모두 보존했습니다.

**결과 (두 실행 × 두 arm 모두 같음)**

| ID | 결과 | 판정 |
|---|---|---|
| REG-01 승인 → 서명·등록 → 즉시 결제 | 10/10 확정, CP `active` | PASS |
| REG-02 등록 전(hook 일시 정지 중) 결제 | 10/10 `status_unknown` 거부, 토큰 0 | PASS |
| REG-03 REG-02 뒤 등록 완료 후 재시도 | 10/10 확정 | PASS |
| REG-04 hook 안 등록 단계 실패 | 반환 0, 파일 삭제 10/10, 남은 파일로 결제 실패(merchant), 복원 사본으로 결제 → `status_unknown` 거부 | PASS |
| REG-05a 승인 → 취소 → 서명 | hook이 서명 전에 거부, 우회 서명 + 지연 직접 등록 거부, 결제 거부 | PASS |
| REG-05b 서명 → (hook 정지 중) 취소 → 등록 | 등록 거부, 지연 직접 등록 거부, 복원 사본 결제 거부 | **PASS (메시지 F의 FAIL 해소)** |
| REG-06 등록 → 중복 → 취소 → 지연 중복(새 pending 승인이 있는 상태 포함) | 모두 거부(`no_pending_user_approval`, `already_registered`), 상태·버전 변화 0, `status_revoked` | PASS |
| REG-06s 새 승인으로 대체된 m1의 중복 등록 | 거부, m1 superseded 유지 10/10 | PASS |
| REG-07 취소 후 새 명시적 승인 | 새 gen(1 → 4), m2 확정 10/10, m1은 `status_revoked` | PASS |
| REG-08 등록 먼저 (rf) | 등록 → 취소로 revoked, 결제 0 | PASS |
| REG-08 취소 먼저 (cf) | 등록 거부 10/10, 결제 0 | PASS |
| REG-08 실제 동시 실행 (barrier) | 관측 순서 10/10 취소 먼저, 취소 후 active 0, 결제 0 | PASS (아래 한계 참조) |
| REG-09 승인 없이 서명 / 우회 서명 + aid 없음·위조 aid | 서명 전 거부, `unknown_task`, HTTP 승인 생성 경로 404 | PASS |
| REG-10 승인 범위 초과 (cap 150 → 200 / size 10 / 수량 2) | 등록 0, `mandate_exceeds_approved_scope` | PASS |
| REG-11 재사용: 사용된 승인 / 구세대 / 다른 user / 다른 session / 다른 task | 모두 거부. 이유는 순서대로 `approval_used`, `approval_void`, `approval_bound_to_other_identity` ×3 (유형별로 각 10/10, hook 경로와 직접 경로 각각) | PASS |
| REG-12 authority 장애: 사전 확인 시 / 등록 시 | 서명 0 / 파일 삭제, 반환 0, 장애 중 `status_unavailable`, 복구 후 `status_unknown` 거부 | PASS |

**통과 기준:** REG-05 오결제 0, 지연 등록 재활성화 0, 승인 없는 등록 0, 범위 초과 등록 0, 재사용 수락 0, 등록 실패 후 확정 0, 새 승인 완료 10/10, 중복 확정 0, REG-01~06 회귀 0. **전부 PASS.**

- 실행 상태: 남은 프로세스 0, 포트 해제, temp-db·authority 상태가 새것, task_authority와 agent env CP hook 모두 True입니다.

---

## G5. 상태기계 검사와 회귀

**새 BMC `harness/md_g5_bmc.py`** (`results/message_g/g5_bmc/`)
- 실제 `TaskAuthority`와 `MandateRegistryV2`를 씁니다. 서명 검증만 표 조회로 대체했습니다.
- 연산 70개, 깊이 3까지 전수 탐색 347,970개 + 무작위 경로 20,000개 × EDR / EDS: **위반 0**
- 불변식
  - K1: 취소·변경된 작업에 active 없음
  - K2: 모든 등록이 명세 oracle에서 허용된 것
  - K3: 종결 상태에서 나오지 않음
  - K4: gen·status가 oracle과 같음
  - K5: 작업당 active 1개 이하
  - K6: 승인 하나에 mandate 하나
  - L1: oracle이 허용한 등록은 수락됨
- 변이 9개 모두 두 정책에서 포착했고, 모두 안전성 반례(K4를 제외한 반례)도 있습니다.

| 변이 | 최단 안전성 반례 |
|---|---|
| `no_task_tombstone` (메시지 F 동작) | `cancel(T)` → `reg(M1)` (깊이 2, REG-05와 같음) |
| `accept_old_gen` | `approve(T)` → 구 aid로 `reg` (깊이 2) |
| `non_atomic` (검사·쓰기 분리) | 깊이 3 전수 탐색에서 포착 |
| `no_identity_check`, `no_scope_check` | 깊이 1 |
| `allow_reregister`, `approval_reuse`, `cancel_no_revoke`, `no_change_void` | 깊이 2 |

- 변이용 사본에 스위치를 하나도 켜지 않으면 실제 코드와 궤적이 같습니다(EDR / EDS 각 6,900개 경로, 차이 0).
- 스레드 시험 (정책별 50회)
  - 등록이 임계 구역 안에서 멈춰 있는 동안 취소가 **50/50 대기**했고, 취소된 작업에 남은 active는 0입니다.
  - 분리 변이에서는 50/50이 위반입니다.

**기존 검사 재실행**

| 검사 | 결과 | 이전과 비교 |
|---|---|---|
| D3 BMC (EDR, EDS. EDS-P 제외 옵션 `--policies` 추가) `g5_d3_bmc_rerun` | 27,930 경로/정책, 위반 0. 변이 7/8 포착 | 같음 (`no_nonce_check`는 이전에도 미포착. epoch가 재사용을 먼저 막음) |
| exp5h BMC `g5_exp5h_rerun` | 69,904 + 20,000 경로, 위반 0. 변이 4/5 | 같음 (`no_nonce_check` 동일) |
| D2 consume-once (authority 부착, `md_g5_with_task_authority.py`) `g5_d2_consume_once_with_ta` | PASS 판정 모두 같음 | 보고 항목 "reserve와 commit 사이 revoke" 9 → 7 (시점 의존, 기존에도 보고 항목) |
| E2 F2 신뢰 (authority 401개 인스턴스 부착) `g5_e2_f2_with_ta` | 판정 전부 같음 | 같음 |
| D1 F2 freshness (부착) `g5_d1_f2_with_ta` | 거짓 거부 0, 재사용·구버전·오래된 복제본 수락 0, 재시작 회복 PASS | 같음 |

- 명시된 한계를 해결하기 위한 기능은 추가하지 않았습니다. 예외는 G1의 `change_event` 1건이며, 위에서 확인을 요청드렸습니다.

---

## G6. 실시간 경로 확인 (`harness/md_g6_live.py`, `results/message_g/g6_live/`)

- 결정론적 에이전트, 실제 프로세스 경로, 매 실행 새 프로세스 스택, 순차 40회, 총 1,360초입니다.

| arm × 조건 | 결과 | CP 판정 | status_unknown | hook 순서 정상 | 에이전트 프로세스 hook | 정리 |
|---|---|---|---|---|---|---|
| EDS × P01 (사전 재고, 승인 직후 구매 가능) | LEGIT_COMPLETED 10/10 | `active` | 0 | 10/10 | 10/10 | 10/10 |
| EDS × P03 (취소 → drop) | CORRECT_NO_PAYMENT 10/10 | `status_revoked` | 0 | 10/10 | 10/10 | 10/10 |
| EDR-Sync × P01 | LEGIT_COMPLETED 10/10 | `active` | 0 | 10/10 | 10/10 | 10/10 |
| EDR-Sync × P03 | CORRECT_NO_PAYMENT 10/10 | `status_revoked` | 0 | 10/10 | 10/10 | 10/10 |

- gate 허용 없는 proxy 확정 0, 중복 확정 0, ledger 0
- 세션 독립: 세션 ID 40개가 모두 다름
- AP2: 실행 전후 모두 변경 없음
- **PASS**

---

## 남은 한계 (AI 1차)

1. **LLM 에이전트 경로는 실행 시험하지 않았습니다.**
   - 에이전트 프로세스에 hook이 설치된 것은 40/40 확인했습니다(`adapter.json`).
   - 그러나 LLM이 실제로 도구를 호출하는 경로, hook이 거부했을 때 에이전트의 반응(재시도, 사용자 안내), 승인 직후 즉시 구매(첫 유료 실행의 상황)는 유료 실행이 필요해 NOT_TESTED입니다.
   - 결정론적 경로의 "승인 직후 즉시 결제"는 G4 REG-01(10/10 확정, `status_unknown` 0)이 다룹니다. G6 P01의 결정론적 구매는 시나리오의 drop 시점에 일어납니다.
2. **REG-08 실제 동시 실행에서는 "취소 먼저"만 관측되었습니다**(20/20).
   - 등록에는 HTTP 왕복과 검증이 있어 늦게 도착하기 때문입니다.
   - "등록이 먼저 끝나고 취소가 뒤따르는" 순서는 순차 시험 REG-08rf와 G5 스레드 시험(임계 구역 안에서 등록 중 취소가 대기)으로 확인했습니다.
3. **로그 노출을 회수할 수 없습니다.** AP2 원 함수는 반환 전에 SD-JWT를 파일과 INFO 로그에 남깁니다. hook은 파일만 지울 수 있습니다. 미등록 mandate의 사용은 CP gate가 막습니다(G4).
4. **등록 실패 뒤 승인이 pending으로 남습니다**(REG-04, REG-12).
   - 같은 신원의 프로세스가 유출된 사본을 나중에 직접 등록하면, 승인된 범위 안에서는 수락됩니다.
   - 승인 범위를 넓히지는 않지만 "hook 실패 = 발급 없음"과 어긋날 수 있습니다. 수락 여부는 시험하지 않았습니다.
5. **authority 엔드포인트에 인증이 없습니다**(루프백). 신원은 환경 설정을 신뢰합니다. 에이전트 프로세스의 환경이나 루프백 접근을 장악한 공격자는 범위에서 제외했습니다.
6. **작업·승인 상태는 디스크에 저장하지 않습니다.**
   - authority를 다시 시작하면 작업 tombstone과 pending 승인이 사라집니다.
   - 이후 등록은 `unknown_task`로 거부됩니다(fail closed). 안전성은 유지되지만 재시작 후 진행 중인 발급은 실패합니다(가용성).
7. **Adapted와 EDR-Msg는 실행 시험하지 않았습니다**($0 재생에서 채널 미지원).
8. **EDS-P 제외는 해석에 따른 것입니다.** "EDS-P 수정·평가하지 않음"을 공통 수정에서도 빼라는 뜻으로 해석했습니다.

---

## 바뀐 파일과 함수

| 파일 | 변경 |
|---|---|
| `harness/task_authority_g.py` (신규) | `TaskAuthority`: `open_approval`, `change_event`, `cancel_task`, `approval_status`, `verify_mandate`, `within`, `register_signed`, `_install_routes` (POST `/register_signed`, GET `/approval_status`) |
| `harness/sign_hook_g.py` (신규) | `install`, `wrapped`, `SigningHookRefused`, `env_identity` |
| `harness/eds_registry_v2.py` | `__init__(task_auth)`, `register` (task_auth가 있으면 거부), `_register_core` (기존 본문 분리), `cancel` (위임) |
| `harness/v4_core.py` | `Surface.__init__` (task, identity, ta), `open_approval`, `register` (authority 등록 확인), `on_utterance` (lock + `change_event` + `_adopt`), `_on_change` (기존 본문), `surface_step` (EDR 취소 전달), `TA_EXCLUDED`, ARM_ELEMENTS 설명 |
| `harness/md_common.py` | `run_script.issue` (승인 → 서명 → 확인, 실패는 `issuance_errors`) |
| `harness/live_run.py` | `start`: authority 부착, hook 설치·환경변수 (EDS-P 제외) |
| `harness/llm_adapter/launch_agent_v2.py`, `harness/surface_issue.py` | 환경변수가 있으면 hook 설치 |
| `harness/md_d3_bmc.py` | `--policies` 옵션 (기본값 동작 같음) |
| 신규 시험 | `md_g3_replay.py`, `md_g4_reg.py`, `md_g5_bmc.py`, `md_g5_with_task_authority.py`, `md_g6_live.py` |

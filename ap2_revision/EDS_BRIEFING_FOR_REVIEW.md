# EDS 실험 설명 자료 (외부 검토용, AI 1차 정리)

작성 2026-12-11. 검토자가 요청한 9개 항목에 답합니다.
- 모든 내용은 저장소 코드와 보고서에서 확인한 것입니다. 근거 파일을 각 절에 적었습니다. 경로는 `ap2_revision/` 기준입니다.
- 판단이 들어간 부분은 "(AI 1차)"로 표시했습니다. 연구자의 2차 검토가 필요합니다.

---

## 1. EDS, EDR의 명칭과 정의

**명칭**
- 연구자가 확정한 정식 명칭입니다(2026-12-11).
  - EDR = Event-Driven Revocation
  - EDS = Event-Driven Suspension. 서명 기반 재개를 지원하는 정책입니다.
  - EDR-Sync = Event-Driven Revocation with Client Synchronization
  - EDR-Msg = Event-Driven Revocation with Message-Based Delivery
  - VA-Stable = Versioned Authorization with a Stable Logical Identifier (미구현)
- 현재 구현의 권한 ID는 서명 객체(open checkout SD-JWT)의 hash입니다.

**정의** (`harness/eds_registry_v2.py` 1–30행 docstring)

| 정책 | 변경 사건 시 | 다시 쓸 수 있게 되는 방법 |
|---|---|---|
| EDR | 해당 mandate를 **폐기**(revoked, 종료 상태) | 사용자가 새로 승인 → **새 mandate(새 ID)** 발급 |
| EDS | 해당 mandate를 **정지**(suspended, 되돌릴 수 있음) | 사용자가 서명한 재개 요청 → **같은 mandate(같은 ID)**를 다시 active로 |

- "변경 사건"은 사용자 발화를 감지기 D1(`change_detector.detect_d1`)이 구매 조건 변경으로 판단한 것입니다.
- 파서(`scope_policy.extract_delta`)가 새 의도를 추출합니다. 기존 범위가 새 의도 안에 들어가면 KEEP(아무것도 안 함), 아니면 정지 또는 폐기합니다.

**K1에서 정한 기여 범위**
- EDS를 **새로운 인가 메커니즘으로 주장하지 않습니다.**
- 정지와 재개 상태 자체는 W3C Bitstring Status List의 `suspension`, X.509 certificateHold에 이미 있습니다.
- 재개 조건은 UCON_ABC로 표현할 수 있습니다. 근거: `NOVELTY_REVIEW_EDS.md`, `EDS_NOVELTY_ANALYSIS.md` §질문 1(반증됨).
- 분류표: `results/message_k/K7_CONTRIBUTION_CLASSIFICATION.md`

---

## 2. 6개 비교군 설계

근거: `STRONG_BASELINE_DESIGN.md`, `harness/exp5g_mechanism.py` 35행 `ARMS`, `PLAN_EXP2_MAIN_v2.md` §2

**공통 요소** (사건 기반 5개 비교군에 동일)
- 감지기 D1, 파서, 신뢰 화면(`v4_core.Surface`), 작업 승인 상태(`task_authority_g`), 서명 hook(`sign_hook_g`)
- CP gate R3n-F2, 결제 직전 예약과 consume-once(`settlement_v2`)
- 사용자 정책 U1/U2, 같은 대본, 같은 LLM(`gpt-6-luna`)과 기본 생성 설정

| 비교군 | 변경 시 | 새 ID 전달 경로 | 범위 판정 | 비고 |
|---|---|---|---|---|
| AP2-Ref | 없음 | — | — | AP2 원본 그대로. 감지기, gate, hook 없음 |
| Adapted | 폐기 | 에이전트가 재요청 (`mandate_request`) | 기계 | consent 프롬프트에 규칙 1개 추가(`prompts/edr_agent_adapted_rule.md`). 신뢰 화면이 폐기 알림을 보냄 |
| EDR-Msg | 폐기 | A2A 데이터 메시지 `mandates_reissued` (에이전트가 읽어야 함) | 기계 | 전달 성공 여부가 LLM에 달림 |
| EDR-Sync | 폐기 | 클라이언트 측 ID 동기화 (결정적 채널) | 기계 | 동기화 장애를 주입할 수 있음 |
| STD-Strong | 정지 + 전체 조건을 화면에 표시 | 같은 ID 유지 | **사람**(사용자가 보고 결정) | 기존 기술로 만든 강한 비교군. 정지 후 응답이 없으면 정지가 유지됨 |
| EDS | 정지 | 같은 ID 유지(재개) | 기계(`contained()`) | 제안 방식 |

- EDS-P는 최종 평가에서 제외됐습니다(연구자 결정 2026-12-10).
- 미구현 비교군: VA-Stable, SR-Status, UCON-Strong, AA-Intersection. K1에서 새 구현을 승인하지 않았습니다.
- **SR-Status(강)와 EDS는 코드상 같은 `resume()`입니다.** exp5d에서 같은 결과가 나왔습니다(`EDS_SECURITY_INVARIANTS.md` §6).

**공정성 한계 (AI 1차)**
- 감지기, 파서, 프롬프트, 사용자 정책을 개발 대본(P01–P10)에서 조정했습니다.
- 비교군과 대본을 모두 같은 작성자(AI)가 만들었습니다. 상세: `EXPERIMENT_GAP_ANALYSIS_2612_08683.md` §3.

---

## 3. EDS 권한 상태 전이

근거: `harness/eds_registry_v2.py`

**상태**: `active`, `suspended`, `revoked`, `superseded`, `expired`
- 종료 상태(`revoked`, `superseded`, `expired`)에서는 어떤 전이도 할 수 없습니다.
- 상태를 쓸 때마다 mandate별 `epoch`이 1 증가합니다. 상태 서버의 `ver`도 같은 쓰기 횟수를 셉니다.

```
                 (서명 hook 등록: prepare→activate)
                              │
                              ▼
   ┌──────── suspend(변경 사건) ────────┐
   │                                    ▼
 active ◄──── resume(사용자 서명 재개) ── suspended
   │                                    │
   │ revoke / cancel(task)              │ revoke / cancel(task)
   ▼                                    ▼
 revoked ◄──────────────────────────────┘
 superseded : 같은 작업에 새 mandate가 active가 되면 기존 active는 superseded (C-SUP).
              EDS에서는 새 승인 시 정지 중인 mandate도 모두 superseded.
 expired    : exp 경과 시 (전이 시도 시점에 검사)
```

**규칙**
- **C-SUP**: 작업 하나에 active mandate는 최대 1개입니다. 새로 승인되거나 재개된 mandate가 같은 작업의 다른 active를 superseded로 바꿉니다.
- `cancel(task)`: 작업의 모든 비종료 mandate를 revoked로 바꿉니다. 메시지 G부터는 `TaskAuthority.cancel_task`가 작업 tombstone, 세대 증가, 폐기를 원자적으로 함께 처리합니다.
- EDR 정책에서는 `suspend`와 `resume`을 부를 수 없습니다(TransitionRefused).
- 동시성: 레지스트리, 작업 승인 상태, 등록이 authority의 단일 재진입 lock을 공유합니다(메시지 G).

**검증**
- G5 BMC: 연산 70개, 깊이 3 전수 탐색 347,970개 경로 + 무작위 20,000개에서 불변조건 위반 0건, 돌연변이 9/9 검출.
- 결과 폴더: `results/message_k/g5_bmc/`

---

## 4. 서명 대상과 검증 방식

| 서명 | 대상 | 알고리즘과 키 | 검증하는 곳 |
|---|---|---|---|
| 최초 mandate | AP2의 open checkout mandate와 payment mandate (SD-JWT) | AP2 샘플 원래 방식(`mandate_tools.assemble_and_sign_mandates`). **AP2 코드 변경 없음** | AP2의 CP, 상점. 그리고 서명 hook이 저장된 SD-JWT를 다시 읽어 서명, 참조, hash를 재검증 |
| **EDS 재개 요청** | JSON `{hash, epoch, nonce, action:"resume", iat}` | JWS ES256, 사용자 키, `typ: eds-resume+jwt` (`eds_registry_v2.sign_resume`) | `MandateRegistryV2.resume` |
| 상태 응답 | `{mandate id, nonce, sid, ver, state_as_of, issued_at, status}` | ES256, 상태 authority 키 (gate에 고정) | CP gate `BoundGateV2.verify` |

**재개 검증 순서** (`resume()`, 하나라도 실패하면 거부)
1. 사용자 공개키로 서명을 검증합니다.
2. `action == "resume"`이고, hash가 등록된 mandate여야 합니다.
3. `|now − iat| ≤ 60 s`
4. nonce가 처음 쓰이는 것이어야 합니다. 쓴 nonce는 저장합니다.
5. `epoch`이 현재 mandate epoch과 같아야 합니다. 정지 이후 다른 상태 쓰기가 있었으면 옛 재개 요청은 무효입니다.
6. 현재 상태가 `suspended`여야 합니다.
7. `contained(서명된 범위, 현재 의도)`: variant가 같고 cap ≤ 의도 cap이어야 합니다. **레지스트리는 범위를 넓히지 않습니다.**

결정론적 근거: exp5d 재전송 공격 R1과 R2에서 0/100, 범위 검사가 없으면 위반 4/12, 있으면 0.

**암호학적 안전성의 한계 (AI 1차)**
- 시험에서 **사용자 키는 하네스가 들고 서명합니다.** 실제 사용자 기기가 아닙니다.
- 키 탈취와 기기 탈취는 범위 밖입니다(`SECURITY_PROPERTIES_v2.md` §4).
- 재개 nonce와 epoch이 재시작 후에도 유지되는지는 **검증하지 않았습니다.**
- 범위(`{variant, cap}`)에는 수량과 품목이 없습니다. K4에서 API 수준(구성 밖)의 수량·품목 위반 3건을 확인했습니다. 구성된 경로에서는 0건입니다.

---

## 5. 메시지 K의 K1–K4 수정 내용

근거: `MESSAGE_K_REPORT.md`

| 항목 | 내용 | 결과 |
|---|---|---|
| K1 | 기여 재정의. 새 메커니즘이라고 주장하지 않음. 표현력, 행동 동등성, 운영 동등성을 분리함 | 문서 반영 |
| K2 | **등록 타임아웃 결함 수정.** 이전에는 서명 hook의 등록 요청이 타임아웃되면, 서버에서는 active로 등록됐지만 hook은 실패로 처리하는 고아 active mandate가 생겼습니다(H2에서 재현). 수정: 등록을 **prepare**(모든 검사, 사용 불가 상태로 보관, TTL 30 s)와 **activate**(재검사 후 유일하게 active로 만드는 단계, 멱등)로 나눔. 실패하거나 결과가 불명이면 **abort tombstone**. activate 응답이 유실되면 읽기 전용 **status** 조회 1회로 결과를 확인. abort가 전달되지 않으면 다음 hook 호출 때 재전송 | 코드: `harness/task_authority_g.py`, `harness/sign_hook_g.py` |
| K3 | 타임아웃 회귀 검증 (무과금, 18개 조건 × 10 + 동시 8×20) | 8/8 PASS. 확정 실패 후 부당 commit 0/120 (95% 구간 0–3.0%). 정당한 재시도 70/70 |
| K4 | `resume()` 점검: 작업 세대(RES-GEN), 수량(RES-QTY), 품목(RES-ITEM) 최소 반례 | 구성된 경로 V1 위반 0, 코드 수정 없음. API 수준에서 수량·품목 V1 3건. 원인은 범위 모델에 수량·품목이 없기 때문 |

**K2가 보장하지 않는 것** (보고서 K2-4 N1–N6)
- PENDING 상태를 추가했다고 분산 등록의 원자성이 보장되지는 않습니다.
- 남은 경우가 하나 있습니다. activate가 적용된 뒤 이후 메시지가 **모두** 유실되면 mandate가 active로 남습니다. 이 경우 로그 사본을 가진 공격자만, 다음 hook 호출 전까지 쓸 수 있습니다(K3에서 10/10으로 관찰). 이 공격은 **로그 접근 권한이 필요한 위협 모델**입니다.

---

## 6. E4 결정론적 실험 결과 (Stage C의 설계 근거)

근거: `MESSAGE_E_REPORT.md` §E4, `results/message_e/e4/TRACE.jsonl`

- **출처**: 메시지 D5의 결정론적 재생(LLM 대신 기록된 에이전트 행동), U2, 하네스가 주입한 동기화 장애입니다.

| 대본 × 장애 | EDR-Sync | EDS | 로그상 인과 사슬 |
|---|---|---|---|
| P07 × loss | 미완료 | 완료 | EDR: 폐기 → 새 ID 발급 → 동기화 유실 → 클라이언트가 옛 ID 제시 → CP `status_revoked`. EDS: 정지 → 서명 재개, 새 ID 없음 → 원래 ID로 CP 수락 |
| P09 × loss, P07/P09 × reorder | 미완료 | 완료 | 같음 |
| P08 × loss/reorder | 미완료 | **미완료** | EDS도 ID를 교체한 경우 → 똑같이 실패 |

- 합계: 정상 완료가 가능한 6개 대본에서 EDR-Sync 3/6, EDS 5/6.
- 해석: 차이는 "재발급이 적음 → 동기화할 ID가 적음 → 동기화 장애에 덜 노출됨"으로 설명됩니다. **EDS의 일반적 우수성이 아닙니다.**
- K1 기준으로 덧붙입니다. 이 이득은 **같은 논리 ID 유지**에서 나옵니다. 따라서 같은 서명 객체를 유지하지 않는 VA-Stable(같은 논리 ID의 새 버전)도 같은 이득을 낼 것으로 예상합니다. 다만 이 예상은 **검증하지 않은 가설**입니다.
- U1에서는 P07에서 EDS 재개 경로가 쓰이지 않습니다. 에이전트의 재요청이 승인돼 정지된 mandate를 대체하기 때문입니다.
- Stage C(실시간 4회)는 이 사슬이 실제 LLM 에이전트에서도 같은 원인으로 기록되는지 확인하는 **계측 검증**입니다. 칸마다 1회씩이므로 비율 비교가 아닙니다.

---

## 7. CP 검증 알고리즘

근거: `harness/r3n_v2.py` (`BoundGateV2`, `VersionedStatusServer`), `harness/cp_gate_hook_v4/sitecustomize.py`, `harness/settlement_v2.py`

**CP 시점** (AP2 CP의 `issue_payment_credential`을 감싸 CP 자체 검증보다 **먼저** 실행)
1. gate가 일회용 nonce를 만들어 상태 authority `/bound2`에 open checkout hash(= mandate ID)의 상태를 요청합니다.
2. 응답을 검증합니다. 하나라도 실패하면 토큰을 발급하지 않습니다(fail closed).
   - ES256 서명(고정된 상태 키)
   - nonce 반향(일회용, 검증 시 소모), mandate ID, 세션 ID 결속
   - `issued_at` 경과 ≤ `max_age_s`(1.0 s)
   - `state_as_of` 경과 ≤ 1.0 s (replica이면 마지막 동기화 시각)
   - mandate별 `ver`가 이 gate가 받아들인 최대 ver보다 작지 않을 것(같은 값은 허용)
   - status == `active`. 그 외에는 `status_revoked`, `status_suspended`, `status_superseded`, `status_unknown`(미등록) 등으로 거부
3. 통과하면 `/note_cp {id, ver}`로 CP가 승인한 버전을 기록합니다.

**결제 직전** (상점 → 처리기 사이의 정산 proxy)
- 처리기가 commit하기 전에 `/reserve {id, tx}`를 보냅니다. authority는 lock 하나 안에서 다음을 확인합니다.
  - status == active
  - ver == CP가 승인한 ver
  - one_time이면 이전에 reserved나 committed가 없을 것
- 같은 tx가 다시 오면 `duplicate_*`를 돌려줍니다. 두 번 예약하지 않습니다.
- 처리기가 성공하면 `/commit`, 실패하면 `/release`.

**과거 권한과 재전송 차단 여부**

| 위협 | 차단 여부 | 근거 |
|---|---|---|
| 폐기된 옛 ID 제시 | 차단 (`status_revoked`) | 재시험 1회, G6 P03 20/20, Stage A P03 4/4 |
| 상태 응답 재전송 | 차단 (nonce 일회용 + 세션 결속) | D1 F2, R3a+ |
| 오래된 상태 응답 | **제한적.** 1.0 s 이내 stale replica는 수락(E2: 100/100) | bounded freshness. 남은 한계 |
| 같은 결제 두 번 | 차단 (consume-once) | D2 A·C, K3 중복 0 |
| 예약 후 폐기 | **차단 안 됨.** 예약이 선형화 지점이라 예약 뒤의 폐기는 그 결제보다 뒤로 정렬됨. 처리기 commit 창이 남음(D2-D 9/200) | 남은 한계 |
| 결제 재생, 확정 시점 권한 | 확정 시점 보장은 **확립되지 않음** | `EDS_SECURITY_INVARIANTS.md` §1 |

---

## 8. 공식 AP2와 자체 구현의 경계

- **AP2 원본**: `C:\ct\external\ap2_upstream\AP2`, HEAD `e1ea56d`(v0.2.0 참조 구현). **한 줄도 수정하지 않았습니다.** 실행할 때마다 `git status`가 비어 있는지 확인합니다.
- AP2 샘플을 그대로 쓰는 부분: 에이전트 프롬프트 3개, 도구와 스키마, mandate 생성·서명·결속, CP·상점·처리기 검증.

**자체 구현** (모두 프로세스 밖에서 감싸거나 경로 중간에 끼워 넣음)

| 구성요소 | 결합 방식 | 파일 |
|---|---|---|
| LLM 연결 | ADK LiteLlm 상속 클래스 등록 + `AGENT_MODEL` 환경 변수. Gemini 대신 OpenAI 사용 | `harness/llm_adapter/` (`ADAPTER_CHANGES.md`) |
| 서명 hook | 에이전트 프로세스에서 `mandate_tools.assemble_and_sign_mandates` 모듈 속성을 교체 | `harness/sign_hook_g.py` |
| CP gate | CP 프로세스의 `sitecustomize`가 `issue_payment_credential` 도구를 감쌈 | `harness/cp_gate_hook_v4/` |
| 정산 proxy | AP2 상점이 쓰는 고정 URL 포트(8083)를 proxy가 점유하고, 처리기는 8093으로 옮김 | `harness/settlement_v2.py` |
| 상태 authority, 레지스트리, 작업 승인 | 별도 HTTP 서버 | `harness/r3n_v2.py`, `eds_registry_v2.py`, `task_authority_g.py` |
| 신뢰 화면, 감지기, 파서, 사용자 시뮬레이터 | 하네스 | `harness/v4_core.py`, `change_detector.py`, `scope_policy.py` |
| Adapted 프롬프트 규칙 | 어댑터가 주입 (AP2 파일 변경 없음) | `harness/prompts/edr_agent_adapted_rule.md` |

- **AP2 원본의 한계로 남는 것**: AP2 원래 함수가 반환하기 전에 서명된 mandate를 INFO 로그에 남깁니다(메시지 G). 그래서 "로그 사본" 위협 모델이 생깁니다.
- 결론 (AI 1차): 이 연구는 **AP2 프로토콜을 확장하지 않았습니다.** AP2 참조 구현 주위에 상태 확인 계층을 덧붙인 통합 연구입니다.

---

## 9. U2와 신뢰 화면 승인 정책 (무응답에서 재개가 가능한 근거)

근거: `harness/v4_core.py` `User`, `Surface.surface_step`

**두 가지 다른 경로를 구분해야 합니다.**

| 경로 | 누가 요청하나 | U1 | U2 |
|---|---|---|---|
| 에이전트 요청 (`agent_request`) | LLM 에이전트가 A2A로 `mandate_request` | 현재 의도와 **정확히** 같으면 승인 | 첫 승인 이후 **무응답** |
| 신뢰 화면 확인 (`surface_prompt`) | 지갑/신뢰 화면이 사용자에게 직접 | **충실히 응답** | **충실히 응답** |

- 따라서 U2의 "무응답"은 **에이전트 요청에 대한 무응답**입니다. 신뢰 화면 확인에는 U2 사용자도 응답합니다.
- 대본 플래그 `noreply`(P10)는 다릅니다. 이 경우 첫 승인 이후 **어떤 확인에도** 응답하지 않습니다.

**신뢰 화면 단계** (`surface_step`, 상품 출시 전 실행)
- 실행 조건: 감지기가 한 번 이상 발동했고, 작업에 active mandate가 없을 것.
- 확인 응답이 없거나 의도가 불명확하면 아무것도 하지 않습니다.
- 사용자가 취소 의도면 `cancel(task)` → 모두 revoked.
- EDS/STD-Strong: 정지된 mandate 중 범위가 현재 의도와 **정확히 같은** 것이 있으면, 사용자 서명 재개 요청을 만들어 `resume()`을 부릅니다. 클라이언트가 가진 ID를 우선합니다.
- 그 밖의 경우(EDR 포함): 새 mandate를 발급합니다. EDR-Sync는 새 ID를 클라이언트에 동기화합니다. Stage C는 바로 이 동기화를 유실시킵니다.

**타당성 한계 (AI 1차, 중요)**
- 시뮬레이터 사용자의 "충실한 응답"은 **대본의 정답 의도(`gt_intent`)를 그대로 쓰는 오라클 사용자**입니다. 실제 사용자는 오해하거나 부주의할 수 있습니다.
- 부주의한 사용자는 시뮬레이터(`STD-Strong-inatt`)에서만 시험했습니다. STD-Strong은 사용자가 부주의하면 위반 14/14가 나왔습니다(`BASELINE_COMPARISON.md`).
- 재개 서명은 하네스가 사용자 키로 대신 만듭니다.
- 따라서 "U2에서 재개 가능"은 **사용자가 신뢰 화면에서 정확히 판단한다**는 가정 아래에서만 성립합니다.

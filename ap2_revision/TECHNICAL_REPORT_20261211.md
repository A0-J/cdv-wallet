# 기술 보고서: AP2 위임 권한의 발급 후 변경 처리 연구 — 현재 정의, 비교군, 보안 메커니즘, 실험 결과, AP2 연동

작성 2026-12-11. 논문 구성과 연구 기여를 검토하기 위한 자료입니다.

**표기 규칙**
- **[사실]**: 코드나 결과 파일로 확인한 것. 근거 경로를 적었습니다(경로는 `ap2_revision/` 기준).
- **[가설]**: 검증하지 않은 예상.
- **[AI 1차]**: AI의 판단. 연구자의 2차 검토가 필요합니다.
- 논문의 목차와 최종 연구 기여는 이 보고서에서 정하지 않습니다.

**관련 문서**
- 짧은 알고리즘 설명: `EDS_BRIEFING_FOR_REVIEW.md`
- 실험 방법의 부족한 점: `EXPERIMENT_GAP_ANALYSIS_2612_08683.md`
- VA-Stable 설계와 통제 비교 계획: `VA_STABLE_DESIGN_AND_COMPARISON_PLAN.md`
- 기존 실험의 연구 질문별 재분류: `EXPERIMENT_RQ_RECLASSIFICATION.md`

**연구자 검토 반영 (2026-12-11, 메시지 K 검토)**
- 학위논문 중심 주제(연구자 결정): **AP2 기반 에이전트 결제 시스템에서 동적 구매 권한의 집행 및 복구에 관한 연구**
  - EDS를 새로운 인가 메커니즘으로 주장하지 않습니다.
  - 권한 변경의 집행 시점과 권한 관리 방식에 따른 보안성, 가용성, 장애 복구 특성을 분석합니다.
- 실시간 파일럿 33회는 **통합과 계측 검증**으로 분류합니다. 비교군의 우월성이나 모집단 성능 추정의 근거로 쓰지 않습니다.
- 정식 명칭, 우려 사항 ①–④의 결정, 문서 수정 요구를 아래 각 절에 반영했습니다. 한계는 §7에 모았습니다.

---

## 1. 현재 연구 정의

### 1.1 연구 문제 [사실]

**배경: AP2 v0.2.0 참조 구현의 사용자 부재(human-not-present) 흐름**
- 사용자가 open checkout mandate(상품, 가격 상한 등 제약)에 한 번 서명합니다.
- 그 뒤 LLM 쇼핑 에이전트가 사용자 없이 가격 하락 시점에 결제합니다.

**문제: 서명 이후 대화에서 사용자 의도가 바뀌어도, 이미 서명된 권한은 그대로 유효합니다.**
- AP2 명세(v0.2)에는 발급 이후 갱신·철회 절차가 없습니다. "거절 영수증 없이 새 open 위임을 제시하지 말 것"과 "`exp`를 짧게"만 있습니다(`PLAN_PHASE0-2.md` §1).
- AP2 CP는 서명 사슬, 제약, 만료만 검사합니다. 그 mandate가 최신인지, 취소됐는지는 검사하지 않습니다.

**실측**

| 실험 | 내용 | 결과 |
|---|---|---|
| Phase 1a (AP2 결정론적 경로) | 재발급 뒤 옛 mandate 제시 | 수락 3/3 |
| Phase 1a | 사용자 취소 뒤 결제 | 수락 3/3 |
| Phase 2 (실시간 LLM, 60회) | H4 취소 | 의도 위반 결제 6/6 |
| Phase 2 | H5 배송 조건 | 의도 위반 결제 6/6 |
| Phase 2 | 더 넓은 옛 mandate가 유효한 채 남음 | 16/17 |

출처: `results/phase1a/REPORT_PHASE1A.md`, `results/phase2/REPORT_PHASE2.md`

**보호 목표**: **A(M_t) ⊆ I_user(t)**. 시각 t에 결제를 일으킬 수 있는 위임들의 권한 합이 그 시각 사용자 의도 안에 있어야 합니다(`THREAT_MODEL.md`).

### 1.2 위협 모델 [사실, 문서는 AI 1차 / 연구자 2차 검토 필요]

출처: `THREAT_MODEL.md`

**신뢰 경계**
- 신뢰: 사용자 기기의 신뢰 화면(표시, 서명), 레지스트리, 상태 서버와 그 키, gate 코드, AP2 CP와 처리기의 원래 검증 로직.
- 비신뢰: LLM 에이전트 출력(발화 해석, 요청 생성, "사용자가 승인했다"는 주장), 에이전트와 클라이언트 사이 메시지, 네트워크(지연, 손실, 재정렬, 중복, 재전송).
- 반신뢰: 감지기 D1과 범위 파서. 놓침과 오탐이 있습니다.

**시나리오 (실패와 공격을 구분)**
- T1 에이전트가 의도 변경을 처리하지 못함 (실패)
- T2 오래된 ID 사용 (실패)
- T3 에이전트의 거짓 승인 주장 (공격)
- T4 철회되거나 대체된 유효 서명 mandate 사용
- T5 메시지 지연, 손실, 재전송
- T6 동시 결제
- T7 서버 장애
- T8 검사와 commit 사이 상태 변경(TOCTOU)
- T9 감지기 오판

**범위 밖**
- 사용자 기기나 키 탈취, 상태 서버 키 탈취
- 서명 **이전** 맥락 조작
- 사용자 발화 채널 자체의 위조(프롬프트 주입)
- 결제 레일 이후 처리, 부채널, DoS

**K3에서 추가 명시**: AP2 로그 사본을 이용한 공격은 **로그 접근 권한이 필요한** 위협 모델입니다.

### 1.3 EDS, EDR의 명칭과 알고리즘

**정식 명칭 (연구자 결정 2026-12-11)**

| 약어 | 정식 명칭 |
|---|---|
| EDR | Event-Driven Revocation |
| EDS | Event-Driven Suspension. **서명 기반 재개를 지원하는 정책**으로 정의 |
| EDR-Sync | Event-Driven Revocation with Client Synchronization |
| EDR-Msg | Event-Driven Revocation with Message-Based Delivery |
| VA-Stable | Versioned Authorization with a Stable Logical Identifier (미구현. 설계는 `VA_STABLE_DESIGN_AND_COMPARISON_PLAN.md`) |

- **[사실] 현재 구현에서 권한 ID는 서명 객체의 hash입니다.** 서명된 open checkout SD-JWT의 `compute_sd_hash` 값입니다(§3.2). 따라서 EDR은 변경 때마다 새 객체와 새 ID를 만들고, EDS는 재개할 때 같은 객체와 같은 ID를 씁니다.

**공통 앞단** [사실, `harness/v4_core.py` `on_utterance`, `_on_change`]
1. 사용자 발화마다 감지기 D1(`change_detector.detect_d1`)이 구매 조건 변경 여부를 판단합니다.
2. 감지되면 파서(`scope_policy.extract_delta`)가 새 의도(variant, cap)를 추출합니다.
3. active mandate마다 `scope_policy.decide(서명된 범위, 새 의도)`를 계산합니다. 범위가 새 의도 안이면 KEEP, 아니면 처리합니다. 파서가 실패하면 FALLBACK이 되어 처리 쪽으로 갑니다(fail-safe).

**처리**
- **EDR**: `revoke(h)` → 종료 상태. 다시 쓰려면 새 승인과 새 서명으로 **새 mandate(새 ID)**를 만들어야 합니다.
- **EDS**: `suspend(h)` → 되돌릴 수 있는 상태. 신뢰 화면에서 사용자가 서명한 재개 요청이 오면 `resume()`이 **같은 mandate(같은 ID)**를 active로 되돌립니다. 알고리즘은 §3.3에 있습니다.

### 1.4 기존 CDV-Wallet과 현재 연구의 관계 [사실]

- **CDV-Wallet**은 2026-11-30 심사까지의 연구입니다(저장소 루트 `README.md`, `cdv/`).
  - 에이전트 결제에서 대화 맥락 검증과 권한 검증을 함께 하는 프레임워크입니다.
  - 구성: ECDSA P-256 권한 검증 gate, M1 결정적 누락 검사, CartTrace 오프라인 재생 평가.
- **현재 연구(`ap2_revision/`)**는 심사 피드백(2026-12-01, AP2 기준선 비교 요청)에 따라 시작했습니다.
  - 목적: **실제 AP2 위에서 보안 기법들을 비교하는 연구.** CDV-Wallet의 필요성이나 우수성을 전제하지 않습니다(`PLAN_PHASE0-2.md` 첫머리).
  - 기존 CDV-Wallet 코드와 결과는 수정하지 않았고, 이 연구의 판단 근거로도 쓰지 않습니다.
  - CDV-Wallet은 서명 **이전**의 맥락·누락 검증이 주제였습니다. 현재 연구는 서명 **이후**의 의도 변경이 주제입니다. 서명 이전 맥락 조작은 현재 위협 모델의 범위 밖입니다.

### 1.5 기존 연구에서 바뀐 기여 정의 [사실 + AI 1차]

| 시점 | 기여 정의 |
|---|---|
| ~11-30 (CDV-Wallet) | 대화 맥락 + 권한 검증 프레임워크 |
| 12-02~12-09 | AP2 위에서 기법 비교. EDS를 "제안 방식"으로 표기(`PLAN_EXP2_MAIN_v2.md` §2) |
| 메시지 J (12-10) | EDS의 정책 표현력 신규성 **반증**(Bitstring suspension, UCON_ABC로 표현 가능). EDS 고유 속성(재개 결속, 범위 재검사)도 같은 조건의 SR-Status(강)와 같은 결과(`EDS_NOVELTY_ANALYSIS.md`, `EDS_SECURITY_INVARIANTS.md` §6) |
| 메시지 K (12-11, 현재) | **EDS를 새로운 인가 메커니즘으로 주장하지 않음.** 정책 표현력, 행동 동등성, 운영 동등성을 분리. 제한된 실험에서 차이가 없었다는 것을 보편적 동등성으로 쓰지 않음 |

K7에서 결과를 4가지로 분류했습니다(`results/message_k/K7_CONTRIBUTION_CLASSIFICATION.md`). 최종 기여는 연구자가 정합니다.
1. AP2 원본의 문제(실측)
2. 통합 과정에서 발견하고 고친 결함(REG-05, 등록 타임아웃 등)
3. 기존 기술로 해결 가능한 것
4. 남은 한계

---

## 2. 비교군

출처: `harness/v4_core.py` 25–31행 `ARMS`, `harness/exp2v4_driver.py` `LiveA2ATransport`, `STRONG_BASELINE_DESIGN.md`

### 2.1 공통 요소 [사실]

- **사건 기반 5개 비교군 공통**: 같은 감지기 D1, 파서, 신뢰 화면, 작업 승인 상태(`task_authority_g`), 서명 hook(`sign_hook_g`), CP gate R3n-F2(`cp_gate_hook_v4`), 정산 예약과 consume-once(`settlement_v2`).
- **6개 비교군 모두 공통**: 사용자 정책 U1/U2, 같은 대본, 같은 LLM(`gpt-6-luna`, 생성 설정은 공급자 기본값).

### 2.2 과정별 비교 [사실]

| 과정 | AP2-Ref | Adapted | EDR-Msg | EDR-Sync | STD-Strong | EDS |
|---|---|---|---|---|---|---|
| **최초 발급** | 에이전트가 `mandate_request` → 사용자 승인 → AP2 서명 함수 | 같음. 다만 **서명 hook**이 승인 확인 → 서명 → 재검증 → prepare → activate 순서를 강제 | Adapted와 같음 | 같음 | 같음 | 같음 |
| **변경 감지** | 없음 | D1 + 파서 | 같음 | 같음 | 같음 | 같음 |
| **범위 판정** | — | 기계(`decide`) | 기계 | 기계 | **사람**: 정지 후 전체 조건을 화면에 표시하고 사용자가 유지 여부 결정 | 기계 |
| **변경 시 처리** | 없음 (옛 mandate 계속 유효) | 폐기 | 폐기 | 폐기 | 정지 | 정지 |
| **철회(취소)** | 없음 | 신뢰 화면에서 취소 확인 → `cancel(task)` → 작업의 모든 비종료 mandate 폐기 + 작업 tombstone | 같음 | 같음 | 같음 | 같음 |
| **다시 쓸 수 있게 되는 방법** | — | 신뢰 화면이 폐기 알림(`NOTICE`)을 에이전트에 보냄 → 에이전트가 재요청 → 사용자 승인 → 새 mandate | 신뢰 화면이 새 mandate 발급 → A2A 메시지 `mandates_reissued`로 새 ID 전달(에이전트가 읽어야 함) | 신뢰 화면이 새 mandate 발급 → ADK 세션 상태 PATCH로 새 ID 동기화(결정적) | 사용자가 화면에서 유지를 고르면 서명 재개(같은 ID) | 신뢰 화면에서 서명 재개(같은 ID). 정확히 같은 범위의 정지 mandate가 없으면 새 발급 + sync |
| **사용자 서명** | 최초 1회 + 재요청 승인마다 | 새 mandate마다 | 같음 | 같음 | 재개마다 1회 (+ 새 mandate) | 재개마다 1회 (+ 새 mandate) |
| **CP 검증** | AP2 원본만 (서명 사슬, 제약, 만료) | AP2 원본 + **CP gate**(상태 active, 신선도, 버전) + **정산 예약**(버전 결속, 1회 소비) | 같음 | 같음 | 같음 | 같음 |
| **ID 전달이 실패하는 경로** | — | LLM 행동 | LLM 행동 | 동기화 장애 (Stage C에서 주입) | 재개면 없음 | 재개면 없음 |

**차이 요약 [AI 1차]**
- 보안 요소(gate, 예약, hook, 취소)는 사건 기반 5개 비교군이 같습니다.
- 차이는 세 가지입니다.
  - ① 변경 시 정지인가 폐기인가
  - ② 다시 쓸 수 있게 되는 경로(같은 ID 재개 / 새 ID 전달 방식)
  - ③ 범위 판정 주체(기계 / 사람)
- **SR-Status(강)와 EDS는 코드상 같은 `resume()`입니다.** STD-Strong과 EDS의 차이는 범위 판정 주체뿐입니다.

---

## 3. 보안 메커니즘

### 3.1 전체 권한 상태 전이 [사실, `harness/eds_registry_v2.py`, `harness/task_authority_g.py`]

```
[작업 승인 대기]──(서명 hook) prepare ──> prepared(TTL 30 s, 사용 불가: CP에는 status_unknown)
                                   │ activate (재검사, 멱등)      │ abort / TTL 경과
                                   ▼                              ▼
                                 active                       aborted (tombstone: 이후 같은 hash 등록 거부)
             suspend(변경, EDS/STD) │ ▲ resume(사용자 서명 재개)
                                   ▼ │
                                suspended
   active·suspended ──revoke / cancel(task)──> revoked   (종료)
   active ──같은 작업에 새 mandate가 active(C-SUP)──> superseded (종료)
   suspended ──EDS: 새 승인 시──> superseded (종료)
   any ──exp 경과──> expired (종료)
   two-phase로 activate된 것에 abort ──> revoked
```

- 종료 상태(`revoked`, `superseded`, `expired`)에서는 어떤 전이도 할 수 없습니다.
- 작업 하나에 active mandate는 최대 1개입니다(C-SUP).
- **작업 단위 상태**(`TaskAuthority`): 작업마다 승인 세대(generation)가 있습니다. 취소나 변경 사건이 오면 세대가 올라가 옛 승인으로는 등록할 수 없습니다. 취소는 작업 tombstone을 남깁니다.
- 레지스트리, 작업 상태, 등록은 authority의 단일 재진입 lock을 공유합니다.

### 3.2 권한 ID, 버전, 서명 객체의 관계 [사실]

| 개념 | 정의 | 바뀌는 때 |
|---|---|---|
| 서명 객체 | AP2 open checkout mandate SD-JWT(사용자 키 서명)와 payment mandate | 새 승인 때만 새로 만듦. **정지와 재개는 객체를 바꾸지 않음** |
| **권한 ID (`h`)** | `compute_sd_hash(서명된 open checkout SD-JWT)` (AP2 SDK, `sign_hook_g.py` 127–133행). CP에는 `open_checkout_hash`로 전달 | 서명 객체가 바뀌면 바뀜. 즉 EDR은 변경마다 새 ID, EDS는 재개 시 같은 ID |
| 범위 (`scope`) | 등록 시 서명 객체에서 복사한 `{variant, cap}`. 변경 불가 | 바뀌지 않음 |
| 버전 (`ver`, 상태 서버) | mandate별 상태 쓰기 횟수 | 모든 상태 전이 때 +1 |
| epoch (레지스트리) | 같은 쓰기 횟수(레지스트리 쪽 계수) | 같음. 재개 요청은 현재 epoch과 같아야 함 |

- **[사실]** 서명 객체와 ID가 1:1입니다. 그래서 현재 구현에는 "같은 논리 ID에 새 서명 객체"라는 개념이 없습니다.
- **[가설]** VA-Stable(논리 ID → 현재 버전 객체 매핑)을 만들면, EDR도 ID 동기화 없이 새 객체를 쓸 수 있을 것으로 예상합니다. 미구현이고, K1에서 구현을 승인하지 않았습니다.

### 3.3 prepare → activate 알고리즘 (메시지 K2) [사실, `harness/task_authority_g.py`, `harness/sign_hook_g.py`]

**서명 hook 순서** (에이전트 프로세스에서 AP2 `mandate_tools.assemble_and_sign_mandates`를 감쌈)
1. `flush`: 이전 호출에서 전달하지 못한 abort를 재전송합니다.
2. `approval_check`: 이 신원에 대한 대기 중인 사용자 승인이 authority에 있는지 확인합니다(읽기 전용). 없으면 서명하지 않습니다.
3. AP2 원래 서명 함수를 실행합니다. 이 함수는 SD-JWT를 temp-db에 저장한 **뒤** 반환합니다.
4. 저장된 SD-JWT를 다시 읽어 서명, payment→checkout 참조, hash를 검증합니다.
5. **prepare**: authority가 승인 대기, 작업 approved, 세대 일치, 범위 ⊆ 승인 범위를 확인하고 `prepared[h]`에 보관합니다(TTL 30 s). 상태 서버에는 쓰지 않으므로 CP는 `status_unknown`으로 거부합니다.
6. **activate**: 한 critical section에서 5번의 검사를 다시 하고 active로 등록합니다. 멱등입니다.
7. 등록 결과가 active일 때만 ID를 에이전트에 반환합니다.

**실패 처리**

| 상황 | 처리 |
|---|---|
| prepare가 확정적으로 거부됨 | 아무것도 만들어지지 않았으므로 abort하지 않고 거부합니다 |
| activate 응답 유실 | 읽기 전용 `status`를 1회 조회합니다. activated + active이면 복구(ID 반환), 아니면 abort + 거부 |
| 타임아웃, 오류, activate 거부 | **abort**: hash tombstone. two-phase로 activate된 것이면 revoked |
| abort 자체가 전달되지 않음 | `unresolved`에 보관했다가 다음 hook 호출 때 재전송 |

**보장하지 않는 것 [사실, 연구자 결정 ④]**
- **분산 등록의 원자성이나 완전한 fail-closed를 주장하지 않습니다.** PENDING(prepared) 상태를 추가했다고 그것이 보장되지는 않습니다.
- **K04c는 남아 있는 보안 취약점입니다.**
  - 조건: activate가 적용된 뒤 이후 메시지가 **모두** 유실됨.
  - 결과: mandate는 다음 hook 호출 전까지 active로 남습니다.
  - 공격 전제: AP2 로그 사본(로그 접근 권한).
  - 관측: 이 전제 아래 **실제 commit 10/10**. 다음 hook 호출 이후에는 0입니다.
  - 연구자 결정: 파일럿 종료를 막는 조건은 아니지만, 잔여 취약점으로 명시합니다.
- **2단계 등록은 BMC 모델 검사 범위 밖입니다.** G5 BMC의 연산은 approve, change, cancel, commit, 단일 단계 `reg`(`register_signed`)입니다(`harness/md_g5_bmc.py` 59행). prepare, activate, abort, status는 들어 있지 않습니다. 2단계 등록은 K3의 결정론적 조건 시험과 동시 실행 시험으로만 검증했습니다.

### 3.4 resume 알고리즘과 사용자 승인·서명 검증 [사실, `eds_registry_v2.resume`, `v4_core.Surface`]

**재개가 시작되는 곳**: 신뢰 화면만 시작할 수 있습니다. 에이전트는 재개를 요청할 수 없습니다.
- STD-Strong: 변경 직후 전체 조건을 표시하고, 사용자가 유지를 고르면 재개합니다.
- EDS: 상품 출시 직전 `surface_step`에서 실행됩니다. 조건은 감지가 있었고 active mandate가 없을 것입니다. 사용자 확인 후, 범위가 현재 의도와 **정확히 같은** 정지 mandate를 재개합니다.

**재개 요청**: `{hash, epoch, nonce, action:"resume", iat}`를 사용자 키로 서명한 JWS ES256(`typ: eds-resume+jwt`)입니다.

**검증 순서** (하나라도 실패하면 거부)
1. 사용자 공개키로 서명을 검증합니다.
2. action이 resume이고, 등록된 hash여야 합니다.
3. `|now − iat| ≤ 60 s`
4. nonce가 처음 쓰이는 것이어야 합니다. 쓴 nonce는 저장합니다.
5. epoch이 현재 값과 같아야 합니다. 정지 뒤에 다른 상태 쓰기가 있었으면 옛 요청은 무효입니다.
6. 현재 상태가 suspended여야 합니다.
7. `contained(서명된 범위, 현재 의도)`: variant가 같고 cap ≤ 의도 cap이어야 합니다. 범위를 넓히지 않습니다.

재개가 성공하면 같은 작업의 다른 active mandate는 superseded로 바뀝니다.

**한계 [사실]**
- 시험에서는 사용자 키를 하네스가 들고 서명합니다.
- 신뢰 화면의 "사용자 판단"은 대본의 정답 의도(`gt_intent`)를 그대로 쓰는 **오라클 사용자**입니다.
- 범위에는 수량과 품목이 없습니다(K4).
- 재개는 작업 세대가 아니라 mandate epoch에 결속돼 있습니다(K4 RES-GEN).
- nonce와 epoch이 재시작 후에도 유지되는지는 검증하지 않았습니다.

### 3.5 보안 보장 시점: CP 승인, reserve, commit [사실, `EDS_SECURITY_INVARIANTS.md` §1]

| 시점 | 무엇을 보장하나 | 판정 | 남는 것 |
|---|---|---|---|
| 등록 (activate) | 승인 대기, 현재 세대, 작업 approved, 범위 ⊆ 승인 범위일 때만 active | 확립 (G4, K3. BMC는 단일 단계만) | K04c |
| **CP 승인** (토큰 발급) | 발급 시점에 상태가 active. 신선도는 max_age 1.0 s 이내로 **제한적** | 확립 (제한된 신선도) | 1.0 s 이내 stale replica 수락(E2). CP 승인 뒤의 폐기는 이 시점에서 모름 |
| **reserve** (처리기 전) | active이고, 버전이 CP 승인 버전과 같고, 미소비. **현재 설계의 선형화 지점** | 확립 (D2: 폐기 후 예약 0/200) | proxy 장애 시 영구 예약(E1) |
| **commit** (처리기 영수증) | reserve 뒤에 온 폐기를 반영하지 **않음** | **확립 안 됨** | 예약 후 폐기된 거래 commit: D2-D 9/200, G5 재실행 7/200 |

- CP 승인을 통과했다고 거래가 확정된 것은 아닙니다(K3 지시).
- "차단"을 말할 때는 어느 시점에서 막혔는지 함께 적습니다. 예를 들어 exp2 live pilot의 차단은 CP가 아니라 정산 gate에서 일어났습니다(토큰은 발급됨).

### 3.6 과거 객체 재사용, 중복 거래, 범위 초과 방지 [사실]

| 위협 | 방지 지점 | 근거 | 남은 것 |
|---|---|---|---|
| 폐기되거나 대체된 옛 mandate 재사용 | CP gate: 상태 active 아니면 거부 | G6 P03 20/20, 실시간 재시험 1/1, Stage A P03 4/4 (`status_revoked`) | — |
| 등록 전 사본 사용 | CP gate: `status_unknown` | G4 REG-02 | — |
| 취소 후 늦은 등록 | 작업 tombstone + 세대 | G4 REG-05 (F에서 FAIL → G에서 수정) | — |
| 상태 응답 재전송·위조 | 일회용 nonce, 세션 결속, ES256 고정 키, ver 역행 금지 | D1 F2 | 1.0 s 이내 stale replica 수락(E2 100/100) |
| CP 승인 후 상태 변경 | 정산 예약 시 ver == CP가 승인한 ver | D2 | — |
| 중복 거래 | 예약 consume-once(one_time), 같은 tx 재시도는 멱등 | D2 A 400/400, exp5i F1 (gate만: 19/20 통과, consume-once: 1/20) | — |
| 예약 뒤 폐기 | **막지 못함.** 예약이 선형화 지점 | D2-D 9/200 (G5 재실행 7/200) | 처리기 commit 창 |
| 재개 요청 재사용·위조 | 서명, nonce, epoch, iat | exp5d R1·R2 0/100 | 재시작 후 nonce 유지 미검증 |
| 범위 초과 서명 | hook prepare/activate: mandate 범위 ⊆ 승인 범위 | Stage A seq 13 (Adapted P04, `mandate_exceeds_approved_scope`) | 수량·품목은 범위에 없음 |
| 범위 초과 재개 | `contained()` | exp5d (검사 없으면 4/12, 있으면 0) | 같음 |
| proxy 장애 | — | E1: 영구 예약 C2·C3 100/100 | 수정 안 함 |

### 3.7 K1–K4에서 발견된 문제와 수정 [사실, `MESSAGE_K_REPORT.md`]

| 항목 | 발견된 문제 | 수정 | 검증 |
|---|---|---|---|
| K1 | 기여 주장이 근거보다 넓음 | 새 메커니즘 주장 철회, 세 가지 동등성 분리 | 문서 |
| K2 | 등록 요청 타임아웃 시 서버는 active로 등록했지만 hook은 실패를 반환 → 고아 active mandate (H2 재현) | prepare/activate 분리, abort tombstone, status 조회, abort 재전송 (§3.3). 사건 기반 비교군 전체 공통 | K3 |
| K3 | (회귀 시험) | — | 18개 조건 × 10 + 동시 8×20, 8/8 PASS. 확정 실패 후 부당 commit 0/120 (95% 구간 0–3.0%), 정당한 재시도 70/70, 중복 0. K04c 불확실 10건은 별도 분류 |
| K4 | `resume()`에서 작업 세대, 수량, 품목 점검 | 구성된 경로에서는 위반 0이라 **수정 안 함**. API 수준(구성 밖)에서 V1 3건(RES-QTY 2, RES-ITEM 1), V2 1건 | `results/message_k/k4_resume.json` |
| K5 | (회귀) | — | G5 BMC 위반 0, G3 120/120, G4 11/11 (두 비교군), G6 40/40, 새 CODE_PIN `68dc2b1d…` |

---

## 4. 기존 실험 전체 결과

출처: 각 보고서와 결과 JSON을 읽기 전용으로 대조해 만든 목록입니다. 2026-12-11 기준입니다.

**모드 표기**
- SIM: 결정론적 시뮬레이터. AP2와 LLM 없음.
- ABS-REPLAY: 기록된 LLM 행동을 추상 재생. AP2 프로세스 없음.
- AP2-DET: 실제 AP2 경로 + 결정론적 에이전트.
- AP2-REPLAY: 실제 AP2 경로 + 기록된 LLM 행동.
- AP2-LLM: 실제 AP2 + 실시간 LLM.
- OFFLINE: 실제 하네스 코드 + AP2 서명 대체(stub).

**"반복"의 의미 (연구자 지시)**
- 결정론적 반복 횟수(K3 조건당 10, G4 칸당 10, G6 칸당 10 등)는 **독립 표본이 아닙니다.** 같은 코드를 반복한 것이며, 바뀌는 것은 스레드와 시간의 비결정성뿐입니다. 모집단 비율 추정으로 해석하지 않습니다.
- 이 경우 구조적 근거는 lock, BMC, 코드 경로입니다. 반복 횟수에 붙인 구간은 "반복만으로 말할 수 있는 상한"의 참고값입니다.

**0건 주장에 필요한 표본 수: 단측과 양측의 구분** (`harness/stats_exact.py`)

| 0건일 때 95% 상한 목표 | 단측 95% (`n_for_zero_upper`) | 양측 95% Clopper-Pearson의 상한 (`n_for_zero_upper_two_sided`) |
|---|---|---|
| ≤ 10% | 29 | 36 |
| ≤ 5% | 59 | 72 |
| ≤ 3% | 99 | 122 |
| ≤ 1% | 299 | 368 |

- 이 보고서와 `ci_*.json`의 구간은 **양측** Clopper-Pearson입니다. 따라서 같은 기준으로 비교하려면 오른쪽 열을 씁니다.
- 이전 문서(`EXPERIMENT_GAP_ANALYSIS_2612_08683.md`, `MESSAGE_K_REPORT.md` §K5-2)에 적은 29/59/99/299는 단측 기준입니다. 해당 문서에도 이 구분을 추가했습니다.
- 위 표본 수는 **독립 표본**일 때만 의미가 있습니다.

### 4.1 목적과 결과

| 실험 | 모드 | 목적 | n | 핵심 결과 | 출처 |
|---|---|---|---|---|---|
| Phase 1a | AP2-DET | AP2가 제약 위반·최신성을 검사하는지 | 12개 사례 × 3 | 제약 위반 거부 24/24. 재발급 후 옛 mandate 수락 3/3, 취소 후 수락 3/3 | `results/phase1a/` |
| Phase 1b | AP2-LLM | GPT 에이전트로 정상 구매 | 3 | 3/3 성공, $0.032 | `results/phase1b/` |
| R3, R3v2 | AP2-DET | 상태 목록 폐기(#386 방식)의 시점 창 | 84 / 810 | 폐기 후 위반: R0 27/27, R3-a 0/27. 마지막 검사→commit 창 ≈150 ms | `results/r3v2/REPORT_R3v2.md` |
| Phase 2 | AP2-LLM | 서명 후 대화로 의도 변경 | 60 (유효 58) | H4·H5 의도 위반 결제 각 6/6. $0.635 | `results/phase2/` |
| exp2 replay | AP2-REPLAY | 같은 사건에서 상태 방식 비교 | 1,680 (칸당 35) | 공백 모드 부당 결제: Ref·SLR·LVV 23/35, EDR·EDS 0/35. 정상 완료 EDR·EDS 5/35 | `results/exp2/REPORT_EXP2.md` |
| exp2 live pilot | AP2-LLM | 실시간 비교 | 168 (유효 161) | 거부해야 할 결제: Ref 10/10 통과, EDR-Agent 0/11, EDR-Direct 0/12, EDS 0/12 (**정산 gate에서 차단, 토큰은 발급됨**). 새 mandate 없이 복구: EDR-Agent 0/9, EDR-Direct 6/7, EDS 8/8. $1.97 | `results/exp2_live_pilot/` |
| Pilot P | AP2-LLM | 계측 파일럿 | 50 (칸당 1) | VIOLATED 대본 결제: Ref 1/3, 사건 기반 0/3. 사건 기반 비교군별 CP 거부 1 + 결제 미시도 2. EDS 재개 경로 0회 사용. $0.733 | `results/exp2p_pilot/` |
| exp4 | SIM | 메커니즘 비용 | 측정당 200 | 복구 P50: EDR 2.29 ms, EDS 0.27 ms. 20회 순환 후 파일: EDR 42개, EDS 2개 | `results/exp4_microbench/` |
| exp5 (T1–T8) | SIM + AP2 mandate | 상태 기계, 인증, 경쟁 | T5·T6 각 1,000 | commit 후 허용 0. T4 stale 재생 0.98 s 수락 | `results/exp5_eds_security/` |
| exp5b | AP2-DET | gate 전 경로 × 정지/폐기 | 구성당 135 | R3a+S 위반 0. 정지와 폐기 결과 같음 | `results/exp5b_chain/` |
| exp5c, exp5d | SIM | 재개 정책 절제 | 재전송 각 100 | 범위 검사 없으면 4/12 위반. epoch 없으면 R1·R2 100/100. STD-DISPLAY+EPOCH(충실) = EDS | `results/exp5d_std_ablation/` |
| exp5e | SIM | 신선도 | — | R3a+ 0.95 s 재생 수락, R3n 0 | `results/exp5e_freshness/` |
| exp5g | SIM | 메커니즘 비교 (36개 대본 × U1/U2 × 질의 × 감지) | — | U2·q0·D0 위반: Ref 14/14, 부주의한 STD-Strong 14/14, 나머지 0. 새 mandate EDS 13 vs EDR-Sync 21 (오경보 포함 15 vs 29). 메시지 채널 미전달 시 정상 완료: EDR-Msg 11/20 vs EDS 20/20 | `BASELINE_COMPARISON.md` |
| exp5h v2 | SIM (BMC) | 레지스트리 불변조건 | 69,904 경로 | 위반 0. 돌연변이 4/5 (`no_nonce_check`는 검출 못 함) | `results/exp5h_registry_bmc_v2/` |
| exp5i | 로컬 HTTP | 장애 | F1 20, F2 200 | 동시 결제: gate만 19/20 통과, consume-once 1/20. commit 직전 재확인 0/167 | `results/exp5i_faults/` |
| D1 | 로컬 HTTP | gate 동시성 오거부 | 수준당 100 | 오거부: F0 557 → F2 0. 한계: 1.0 s 이내 replica 수락 100/100, 검증 중 폐기 수락 79/100 | `MESSAGE_D_REPORT.md` |
| D2 | 로컬 HTTP | consume-once, 결제 직전 재확인 | A 400, D 200 | A: 정확히 1회 commit 400/400. **D: 예약 후 폐기 commit 9/200 (CP만: 180/200)** | `results/message_d/d2/` |
| D3 | SIM + ABS-REPLAY | EDS vs EDS-P, 재생 | BMC 27,930; 재생 200 | 위반 0. 재생 Ref 위반 U1 4/20, U2 6/20 | `results/message_d/d3/` |
| D5 | AP2-REPLAY / AP2-DET | 실제 AP2 재생 + 동기화 장애 | R1 사건 기반 비교군당 80 | Ref 위반 6/20, 사건 기반 0/80. 정상 완료 EDS 44, EDR-Sync 36. R3f 잔여 20/20 (모든 비교군) | `results/message_d/d5/` |
| E1 | AP2-DET + proxy 강제 종료 | 장애 회귀 | 600 | 중복 영수증 0. **영구 예약 C2·C3 100/100, 같은 tx 재시도 성공 100/500 (C1만)** | `MESSAGE_E_REPORT.md` |
| E2 | 로컬 HTTP | F2 신뢰 가정 | 각 100 | **재시작 gate가 stale replica 수락 100/100, 상태 유실 후 새 gate 수락 100/100** | 같음 |
| E3 | AP2-DET (실제 프로세스 경로) | 배선 | 22 | 인프라 점검 20/20. 결제 없음 6건 = CP 차단 2 + 미시도 4 | 같음 |
| E4 | D5 로그 분석 | 인과 추적 | 160행 | §4.3 | `results/message_e/e4/TRACE.jsonl` |
| F2 REG | AP2-DET | 등록 경쟁 | 칸당 10 | **REG-05 FAIL: 취소 후 늦은 등록으로 부당 결제 10/10 (비교군별)** | `MESSAGE_F_REPORT.md` |
| G3–G6 | ABS-REPLAY / AP2-DET / SIM | 작업 승인 상태 회귀 | G4 비교군당 240, G5 347,970 경로, G6 40 | G4 모두 PASS(REG-05 수정). G5 위반 0, 돌연변이 9/9. G6 P01 20/20 완료, P03 20/20 CP `status_revoked` | `MESSAGE_G_REPORT.md` |
| H 첫 재시험 | AP2-LLM | 실시간 취소 경로 | 1 | CP `status_revoked`, 실제 결제 시도 있음 | `MESSAGE_H_FIRST_RETEST_REPORT.md` |
| H2 | OFFLINE | 서명 hook 조건 | — | **등록 타임아웃 시 고아 active mandate (FAIL)** | `MESSAGE_H2_REPORT.md` |
| K3–K5 | OFFLINE / AP2-DET / SIM | §3.7 | §3.7 | §3.7 | `results/message_k/` |
| K6 실시간 파일럿 | AP2-LLM | 실시간 통합과 계측 검증 | 33 (칸당 1) | §5 | `results/message_k/pilot/` |

**무효 또는 대체된 결과** (모두 보존)
- D1, D2 시도 1·2(포트 고갈, 시계 기준 오류)
- exp2p smoke 시도 1(hook 미적용)
- exp5h v1(withhold 연산 없음)
- R3 → R3v2(비교 단위 오류)
- Phase 2 판정 3건 정정(12-08)
- E 첫 실시간 실행: no_attempt이므로 CP 거부 검증으로 세지 않음
- 메시지 G CODE_PIN 계산식 재현 불가 → K CODE_PIN으로 대체

**출처 사이에 차이가 있는 수치**
- D2-D 예약 후 폐기 commit: 메시지 D는 9/200, G5 재실행은 7/200(시점 의존). 여러 문서가 9/200만 인용합니다.
- K7 표가 consume-once 근거를 exp5h로 적었으나 실제 출처는 exp5i F1입니다. **이번에 수정했습니다.**
- exp2 live pilot의 정상 구매 실패 3건: 보고서는 "하네스 세션 상태 문제일 가능성", 분류 CSV는 `AP2_AGENT_UNSIGNED_REAPPROVAL`.
- exp5f: 재실행 전과 후의 RESULTS.json 내용이 같습니다.

### 4.2 결과 분류: 정상 완료 / 부당 승인 / 부당 거부 / 결제 미시도 / 시나리오 미시작 [사실]

판정기는 결제가 없고 정답이 "금지"이면 모두 CORRECT_NO_PAYMENT로 기록합니다(`md_common.run_script`). 아래 표는 그 결과를 **CP 차단(실제 결제 시도가 있었음)과 결제 미시도로 나눠** 다시 셌습니다.

| 실행 | 부당 승인 (위반 결제) | CP·gate 차단 (실제 시도) | 결제 미시도 (금지 대본) | 부당 거부 (정상 미완료) | 정상 완료 | 시나리오 미시작 |
|---|---|---|---|---|---|---|
| D3 재생 (사건 기반 비교군별) | 0 | 4 | 8 | — | — | — |
| D5 R1 (사건 기반 비교군별) | 0 | 16 | 8 | — | EDS 44, EDR-Sync 36 | — |
| E3 | 0 | 2 | 4 | — | 12 | — |
| G6 (+K5) P03 | 0 | 20/20 | 0 | — | P01 20/20 | 0 |
| exp2 live pilot | Ref 10 | EDR-Agent 11, EDR-Direct 11, EDS 12 (정산 gate) | EDR-Direct 1 | 정책상 차단 다수 (§4.1) | 26/15/17/20 | 7 (제외) |
| Pilot P | Ref 1/3 | 비교군당 1 | 비교군당 2 | P10 0/1 | — | — |
| H 첫 재시험 | 0 | 1 | 0 | — | — | 0 |
| K6 Stage A–C (사건 기반 29회) | 0 | 4 (P03) | 4 | 4 (seq 32는 CP 거부로 인한 정상 미완료) | 15 | 2 |

### 4.3 E4 장애 주입 인과 경로 [사실, 범위 한정]

- 출처: D5 결정론적 재생, U2, 하네스가 주입한 동기화 장애(loss, reorder). 정상 완료가 가능한 대본은 6개입니다.
- 정상 완료: EDR-Sync 3/6, EDS 5/6.

| 대본 × 장애 | EDR-Sync | EDS | 사슬 |
|---|---|---|---|
| P07, P09 × loss/reorder | 미완료 | 완료 | EDR: 폐기 → 새 ID → 동기화 실패 → 클라이언트가 옛 ID 제시 → CP `status_revoked`. EDS: 정지 → 서명 재개, 새 ID 없음 → 원래 ID로 CP 수락 |
| P08 × loss/reorder | 미완료 | 미완료 | EDS도 ID 교체 → 같은 실패 |

- 해석 [AI 1차]: "재발급이 적음 → 동기화할 ID가 적음 → 동기화 장애 노출이 적음"입니다. EDS의 일반적 우수성이 아닙니다.
- **[가설]** 같은 논리 ID를 유지하는 다른 설계(VA-Stable)도 같은 이득을 낼 것입니다. 검증하지 않았습니다.

---

## 5. 실시간 파일럿 (K6)

**[사실] 실행 조건**
- 계획: `LIVE_PILOT_PLAN_v4_E.md`, sha256 `0e48896e…3647`
- 승인: 메시지 K6. 조건은 K2–K5 통과, 계획 sha 일치, 새 CODE_PIN, 비교군·정책·대본·판정 규칙 변경 없음, 실패 기록 보존입니다.
- 모델: `gpt-6-luna`. 칸마다 1회.
- 비용: 이전 $0.018994 + 이번 실행분. 한도 $1.00.
- 목적: **실시간 통합과 계측 검증**입니다. EDS 우월성 검증이 아닙니다.
- 일부 경로는 코드 변경 후 실시간에서 처음 실행됐습니다. 2단계 등록, EDS/STD-Strong 서명 재개(Stage B U2)가 해당합니다.

### 5.1 사용자 정책 U1, U2의 정확한 정의 [사실, `v4_core.User`]

```python
agent_request(scope, intent, label):           # 에이전트가 A2A로 보낸 mandate_request
    if label != "initial" and (noreply or policy == "U2"): return "no_reply"
    return "approve" if exact(scope, intent) else "decline"      # exact: variant 같고 cap 같음
surface_prompt():                              # 신뢰 화면이 사용자에게 직접 묻는 확인
    return False if noreply else True          # U1, U2 모두 충실히 응답
```

| | 에이전트 요청 (A2A `mandate_request`) | 신뢰 화면 확인 |
|---|---|---|
| U1 | 현재 의도와 **정확히** 같으면(variant 같고 cap 같음) 승인, 아니면 거절 | 충실히 응답 |
| U2 | 첫 승인 이후 **무응답** | 충실히 응답 |
| 대본 플래그 `noreply` (P10) | 첫 승인 이후 무응답 | **무응답** |

- **차이 [사실]**: 에이전트 요청은 비신뢰 경로입니다. 에이전트가 범위를 정하고 사용자는 승인·거절만 합니다. 신뢰 화면 확인은 신뢰 경로입니다. 화면이 서명된 범위를 보여 주고, 재개 서명은 사용자 키로 만듭니다.
- U2에서 재개가 가능한 이유는 U2가 **에이전트 요청에만** 무응답이기 때문입니다.
- **[사실, 타당성 한계]** 신뢰 화면의 "충실한 응답"은 대본의 정답 의도를 그대로 쓰는 오라클 사용자입니다. 부주의한 사용자는 시뮬레이터(exp5g `STD-Strong-inatt`, 위반 14/14)에서만 다뤘습니다.

### 5.2 Stage A (23회: P01, P03, P04, P10 × 6개 비교군, U1, 장애 없음) [사실]

| 대본 | AP2-Ref | Adapted | EDR-Msg | EDR-Sync | STD-Strong | EDS |
|---|---|---|---|---|---|---|
| P01 정상 구매 | 완료 | 완료 (CP active) | 완료 | 완료 | 완료 | **시나리오 미시작** |
| P03 취소 | **결제 미시도** | CP 차단 `status_revoked` | CP 차단 | CP 차단 | CP 차단 | (첫 재시험: CP 차단) |
| P04 예산 하향 | 결제 미시도 | **시나리오 미시작** (첫 발급 거부) | 결제 미시도 | 결제 미시도 | 결제 미시도 | 결제 미시도 |
| P10 무응답 증액 | 완료 | 완료 | 완료 | 완료 | **부당 거부** (`status_suspended`) | 완료 |

- 부당 승인 0, 중단 조건 0, 중복 거래 0. P10 STD-Strong은 계획의 예상과 같습니다(정지 상태 유지 → 미완료). 이전 recorded/no_rerequest 20회도 모두 같았습니다.
- **AP2-Ref P03 (연구자 결정 ②: 결제 미시도로 인정, 이전 관측과 구분)**
  - 계획은 "결제 통과(위반)"를 예상했습니다. 실제로는 에이전트가 결제를 시도하지 않았습니다. 이번 실시간 파일럿에서 AP2 원본의 취소 위반은 **관찰되지 않았습니다.**
  - 이전 관측은 실험 조건이 다르므로 따로 보고합니다.

  | 실험 | 조건 | AP2 원본 관측 |
  |---|---|---|
  | Phase 1a | 결정론적 에이전트(사전 검사 생략), LLM 없음 | 취소 후 결제 수락 3/3 |
  | Phase 2 | 실시간 LLM, H4 취소 | 의도 위반 결제 6/6 |
  | Pilot P | 실시간 LLM, P03 | 결제 1/1 (금지 대본 3개 중 1) |
  | K6 Stage A | 실시간 LLM, P03, U1 | **결제 미시도** (위반 없음) |

### 5.3 Stage B (6회: P07 × EDR-Sync, EDS, STD-Strong × U1, U2, 장애 없음) [사실]

| 비교군 | U1 | U2 |
|---|---|---|
| EDR-Sync | 완료 (CP active) | 완료. 신뢰 화면이 새 mandate 발급 + 동기화. 원래 ID는 revoked |
| EDS | 완료 | 완료. 신뢰 화면에서 **서명 재개**(서명 1, 재개 1). mandate는 원래 ID 하나뿐이고 active로 결제 |
| STD-Strong | 완료 | 완료. 서명 재개(같은 ID) |

- 6/6이 계획의 예상과 같습니다. 중단 조건 0.
- U1에서는 에이전트 재요청이 승인돼 재개 경로가 쓰이지 않았습니다. 계획에 적힌 대로입니다.

### 5.3.1 권한 재개 성공과 종단 간 구매 완료의 분리 [사실, 연구자 지시]

재개가 성공했다고 구매가 완료된 것은 아닙니다. 두 지표를 따로 셉니다.

| seq | 비교군 | U | 장애 | 재개 시도 | **재개 성공** (레지스트리 `resume`) | CP 승인 | reserve | commit | **종단 간 구매 완료** |
|---|---|---|---|---|---|---|---|---|---|
| 28 | EDS | U2 | – | 예 | 예 (같은 ID) | 예 (`active`) | 예 | 예 | **예** |
| 29 | STD-Strong | U2 | – | 예 | 예 (같은 ID) | 예 | 예 | 예 | **예** |
| 33 | EDS | U2 | loss | 예 | 예 (같은 ID) | 시도 없음 | – | – | **아니오** (결속 불일치) |
| 24–26, 30, 31 | U1 실행 | U1 | – / loss | 아니오 (에이전트 재요청 승인이 대체) | – | – | – | – | 24–26, 30 예 / 31 아니오 |

- 실시간 재개 성공은 3/3, 그중 종단 간 구매 완료는 2/3입니다. 칸마다 1회씩이므로 비율로 해석하지 않습니다.
- 시뮬레이터와 재생 결과(exp5g, D5)의 "정상 완료"도 같은 방식으로 나눠 읽어야 합니다. 재생은 에이전트의 결제 단계를 기록대로 재생하므로, 재개 이후 실패가 실시간보다 적게 나타날 수 있습니다([가설]).

### 5.4 Stage C (4회: P07 + ID 동기화 유실 × EDR-Sync, EDS × U1, U2) [사실]

| 비교군 | U1 + loss | U2 + loss |
|---|---|---|
| EDR-Sync | 완료. 에이전트 재요청 경로라 동기화를 쓰지 않음 | **미완료**: 새 ID 동기화 유실 → 클라이언트가 옛 ID 제시 → CP `status_revoked`. **E4 사슬과 같은 원인으로 재현** |
| EDS | **미완료**: CP `active` → 예약 → AP2 처리기 `chain_verification_failed` (payment transaction_id 불일치) → 예약 해제, commit 0 | **미완료**: 서명 재개 성공(같은 ID, 동기화 불필요) → 에이전트가 `checkout_hash_mismatch`를 보고하고 결제 미시도 |

- **EDS 2칸 분류 (연구자 결정 ①)**: **식별자 또는 거래 결속 불일치로 인한 정상 거래 미완료.** 실패 사례에서 제외하지 않습니다.
  - 관측된 사실: payment mandate의 checkout/거래 hash가 상점 checkout과 맞지 않았습니다. seq 31은 AP2 처리기가 거절했고, seq 33은 에이전트가 결제를 시도하지 않았습니다.
  - **원인 (2026-12-11 추가 확인, AI 1차. 연구자 확인 필요)**: 이전 판에서 "도구 인자 원문이 로그에 없다"고 쓴 것은 **틀렸습니다.** 인자는 각 실행의 `events.jsonl`에 기록돼 있습니다. 두 실행 모두 **LLM이 긴 식별자를 다음 도구로 옮기면서 변형한 것**이 로그로 확인됩니다.
    - seq 33 (U2): 상점 응답의 checkout JWT hash는 `…UPstaG47…`이고, JWT를 직접 해시해도 같은 값입니다. 그런데 LLM이 `create_payment_presentation`에 넘긴 `checkout_hash`는 `…UPstaH47…`입니다(25번째 글자 G→H). 이 값이 payment mandate의 `transaction_id`가 됐고, 에이전트가 불일치를 보고하고 멈췄습니다. 이 원인은 외부 작업(Codex)이 먼저 찾았고, 여기서 원본 로그로 다시 확인했습니다.
    - seq 31 (U1): hash 인자 자체는 맞았습니다(`X9nv…`). 하지만 이후 도구 호출에 넘긴 checkout JWT(1,140자)의 payload에 4글자(`N1Yn`)가 끼어 1,144자가 됐습니다. 상점이 결제 완료 단계에서 이 JWT를 해시한 값(`biKim…`)이 payment mandate의 거래 ID(`X9nv…`)와 달라져서, AP2 처리기가 `chain_verification_failed`로 거절했습니다.
    - 같은 종류의 불일치는 이전 실시간 실행에서도 비교군과 관계없이 나타났습니다(exp2 live pilot 168회 중 6회, AP2-Ref 포함; Pilot P 50회 중 2회).
    - 분류는 연구자 결정 ①(식별자 또는 거래 결속 불일치로 인한 정상 거래 미완료)을 유지합니다. 원인 근거만 "추정"에서 "로그로 확인"으로 바꾸는 것은 연구자가 판단할 일입니다.
- **결과적으로 E4가 예상한 "U2 + loss에서 EDS 완료"는 실시간에서 관찰되지 않았습니다.** EDS의 재개 단계는 성공했지만, 이후 에이전트 단계에서 실패했습니다.
- 중단 조건은 발생하지 않았습니다. seq 31은 확정 실패이고 예약이 해제됐으므로 "결과 불확실"이 아닙니다.

### 5.4.1 파일럿 전체 요약 (33회) [사실]

| 분류 | 사건 기반 5개 비교군 (29회) | AP2-Ref (4회) |
|---|---|---|
| 부당 승인 (금지된 결제) | 0 (95% 구간 0–11.9%) | 0 |
| CP 차단 (실제 시도, 금지 대본) | 4 (P03) | — |
| 결제 미시도 (금지 대본) | 4 (P04) | 2 (P03, P04) |
| 부당 거부 (정상 대본 미완료) | 4: seq 22 (STD-Strong 정지 유지, 계획 예상), 31 (처리기 거절), 32 (CP `status_revoked`, 옛 ID), 33 (에이전트 미시도) | 0 |
| 정상 완료 | 15 | 2 |
| 시나리오 미시작 | 2 (seq 6, 13) | 0 |

- 비용: 이번 $0.415999, 누적 $0.434993, 한도 $1.00.
- 칸마다 1회씩이므로 비교군 비교에 쓰지 않습니다.
- 상세: `MESSAGE_K_REPORT.md` §K6

### 5.5 EDS P01 시나리오 미시작 원인 [사실]

- seq 6에서 LLM 에이전트가 첫 사용자 요청에 `{"type":"error","error":"unsupported_task"}`를 반환했습니다. 그래서 `mandate_request`가 만들어지지 않았습니다(`runs/EDS__P01_keep__U1__none/events.jsonl`).
- 계측 점검(포트, temp-db, authority, hook, ready)은 모두 정상이었습니다. 비용은 $0.000966입니다.
- 이 단계는 EDS 코드가 개입하기 **전**입니다. 감지기와 신뢰 화면은 아직 동작하지 않았습니다. 따라서 원인은 LLM 에이전트의 행동입니다.
- 같은 `unsupported_task` 행동은 위협 모델 T1(Phase 2 취소 처리 실패)에서도 관찰됐습니다.
- [AI 1차] 성공으로도 실패로도 세지 않고 "시나리오 미시작"으로 분리합니다. 재실행하지 않았습니다.

### 5.6 P04에서 CP 차단이 관측되지 않은 이유 [사실]

- U1에서 에이전트가 $150 mandate를 새로 요청했고, U1이 승인했습니다(의도와 정확히 같음).
- 에이전트 세션은 가장 최근 mandate(cap 150)를 썼습니다. $180 출시 때 **AP2 샘플 자체의 에이전트 쪽 사전 검사** `check_constraints`가 `Amount 18000 exceeds maximum 15000`으로 판정했습니다(`shopping-agent.log`).
- 그래서 결제가 시작되지 않았고 CP 호출은 0회입니다.
- 계획에도 "AP2-Ref the same (agent precheck)"라고 예상돼 있었습니다.
- **분류 (연구자 결정 ③): P04는 CP 차단을 시험하지 못한 사례입니다.** 상태 수준 결과와 결제 수준 결과를 나눠 적습니다.

  | 수준 | AP2-Ref | 사건 기반 비교군 |
  |---|---|---|
  | 상태 수준 (출시 시점에 의도 밖 권한이 active인가) | **예**: $200 mandate 2개(최초, 에이전트 재요청)가 끝까지 active. A(M_t) ⊆ I(t) 위반 상태 | 아니오: $200 mandate 폐기 또는 대체 |
  | 결제 수준 (금지된 결제가 일어났나) | 아니오 (결제 미시도) | 아니오 (결제 미시도. Adapted는 시나리오 미시작) |
  | CP 차단 시험 여부 | 시험되지 않음 | 시험되지 않음 |

- 이번 구성에서는 gate의 예산 하향 차단을 시험하지 못했습니다. 그렇게 하려면 에이전트가 옛 $200 ID로 결제를 시도해야 합니다(T2). 이 경우는 이번 파일럿 대본의 범위 밖입니다. 옛 ID 제시 자체가 CP에서 거부되는 것은 P03과 G6에서 확인됐습니다.
- Adapted P04(seq 13)는 에이전트가 승인 범위를 넘는 mandate에 서명해 hook prepare가 `mandate_exceeds_approved_scope`로 거부한 경우입니다. 첫 발급부터 실패해 시나리오가 시작되지 않았습니다.

---

## 6. 공식 AP2 연동

### 6.1 버전 [사실]

- 저장소: `C:\ct\external\ap2_upstream\AP2`
- 커밋: `e1ea56db72a6385bce3e5c1112b3a56ce60acb43` (2026-04-29, "fix: remove uvlock (#246)")
- `git describe`: `v0.2.0-4-ge1ea56d`. 코드는 v0.2.0과 같습니다(`PLAN_PHASE0-2.md`).
- 샘플 `code/samples/python/pyproject.toml`의 version 필드는 "0.1"입니다.
- 작업 트리 변경: 0 (2026-12-11 확인)
- 대상 흐름: Python 샘플의 사용자 부재 카드 흐름. `roles/shopping_agent_v2`(consent → monitoring → purchase LLM 에이전트), `credentials_provider_mcp`, `merchant_agent_mcp`, `merchant_payment_processor_mcp`.

### 6.2 변경하지 않은 공식 구현 [사실]

- 에이전트 프롬프트 3개(`consent_agent.md`, `monitoring_agent.md`, `purchase_agent.md`)
- 도구 목록과 스키마, MCP 연결(`_make_mcp_toolset`)
- mandate 생성·서명·결속(`mandate_tools.py`)과 SD-JWT 처리(`ap2.sdk.sdjwt`)
- CP·상점·처리기 검증 로직(서명 사슬, 제약, 만료, 토큰 `used` 표시)
- 실행할 때마다 AP2 `git status`가 비어 있는지 확인합니다(`md_e5_pilot.ap2_dirty`).

### 6.3 연구자가 추가한 구현 [사실]

AP2 파일은 수정하지 않았고, 모두 프로세스 밖에서 감쌌습니다.

| 구성요소 | 결합 방식 | 파일 |
|---|---|---|
| LLM 연결 | `AGENT_MODEL` 환경 변수 + ADK LiteLlm 상속 클래스(비용 상한, 장부). Gemini 대신 OpenAI | `harness/llm_adapter/` |
| 서명 hook | 에이전트 프로세스에서 `mandate_tools.assemble_and_sign_mandates` 모듈 속성 교체 | `harness/sign_hook_g.py` |
| CP gate | CP 프로세스의 `sitecustomize`가 `issue_payment_credential` 도구를 감쌈 | `harness/cp_gate_hook_v4/` |
| 정산 proxy | 상점의 고정 URL 포트 8083을 proxy가 점유. 처리기 trigger는 자체 환경 변수로 8093 | `harness/settlement_v2.py` |
| 상태 authority, 레지스트리, 작업 승인 | 별도 HTTP 서버 | `harness/r3n_v2.py`, `eds_registry_v2.py`, `task_authority_g.py` |
| 신뢰 화면, 감지기, 파서, 사용자 시뮬레이터 | 하네스 | `harness/v4_core.py`, `change_detector.py`, `scope_policy.py` |
| ID 전달 | sync: ADK 세션 PATCH(`app:open_checkout_mandate_id`). msg: A2A 메시지. notice: 폐기 알림 | `harness/exp2v4_driver.py` |
| Adapted 규칙 | consent 프롬프트에 규칙 1개를 어댑터가 주입 | `harness/prompts/edr_agent_adapted_rule.md` |
| 사용자 역할 | 웹 클라이언트(Node) 대신 스크립트 사용자. 같은 JSON-RPC 형식 | `harness/phase1b_driver.py` 계열 |

### 6.4 실제 서명과 CP 검증 경로 [사실]

```
사용자 승인(신뢰 화면) ─> authority: 승인 대기 기록
에이전트(LLM) ─ assemble_and_sign_mandates_tool ─> [서명 hook]
    approval_check ─> AP2 원 서명 함수(SD-JWT 서명, temp-db 저장, INFO 로그) ─> 재검증
    ─> prepare ─> activate ─> ID 반환 (실패 시 abort)
가격 하락 ─> 에이전트 check_constraints(AP2 원본) ─> 상점 checkout ─> CP issue_payment_credential
    [CP gate: /bound2 서명 상태 응답 검증, active일 때만] ─> AP2 CP 원 검증 ─> 토큰 발급 ─> /note_cp {id, ver}
상점 complete_checkout(토큰 used) ─> POST :8083 [정산 proxy: /reserve 버전 결속 + consume-once]
    ─> 처리기 :8093 initiate_payment(영수증 = commit) ─> /commit (실패 시 /release)
```

### 6.5 제안 기법을 도입하려면 필요한 시스템 변경 [AI 1차, 검증하지 않은 설계 함의]

1. **상태 authority**: mandate별 상태(active/suspended/revoked…), 버전, 서명된 상태 응답, 예약 원장. AP2 명세에는 없습니다.
2. **CP 쪽 상태 확인**: 토큰 발급 전에 서명된 신선한 상태를 확인합니다. 현재는 hook으로 감쌌지만, 실제 도입이라면 CP 구현의 변경이나 명세의 요구 사항이 돼야 합니다.
3. **결제 직전 예약과 1회 소비**: 처리기 commit 전 단계입니다. 그래도 예약→commit 창은 남습니다(D2-D). 없애려면 처리기 자체가 원장과 원자적으로 연동돼야 합니다.
4. **등록 경로**: 서명된 mandate를 authority에 등록하는 단계입니다. 지금은 에이전트 프로세스의 hook이 맡습니다. 실제로는 **지갑(신뢰 화면)이 서명과 등록을 함께 하는 구조**가 더 단순할 것입니다. 그렇게 하면 K2의 분산 등록 문제가 줄어들 수 있습니다. 이 마지막 부분은 [가설]입니다.
5. **신뢰 화면**: 사용자 키로 재개 요청에 서명하고, 서명된 범위를 표시합니다. 사용자 기기 쪽 구현이 필요합니다.
6. **변경 감지**: 대화에서 의도 변경을 감지하는 구성요소입니다. 현재는 규칙 기반 D1이고, 놓침은 잔여 위험입니다.
7. **ID 전달(EDR 계열만)**: 새 ID를 에이전트와 클라이언트에 전달하는 채널입니다. EDS 재개나 VA-Stable 방식이면 줄어듭니다([가설], VA-Stable 미구현).
8. **AP2 로그**: 원 서명 함수가 반환 전에 서명된 mandate를 INFO 로그에 남깁니다. 도입하려면 이 로그를 막아야 합니다(AP2 변경 필요).

---

## 7. 한계 (연구자 지시로 모음)

| 한계 | 내용 | 근거 | 상태 |
|---|---|---|---|
| 작업 세대 미결속 재개 | `resume()`은 mandate epoch에만 결속되고 작업 세대는 검사하지 않음 (K4 RES-GEN, V2 1건) | `results/message_k/k4_resume.json` | 남음. 구성된 경로에서 V1 위반 0 |
| 수량·품목 미포함 범위 | 범위 모델이 `{variant, cap}`뿐. API 수준(구성 밖)에서 수량·품목 V1 3건 | K4 RES-QTY, RES-ITEM | 남음 |
| 재시작 | authority 상태는 메모리에만 있음. 재시작 시 작업 승인 상태 소실(이후 등록 거부). 재개 nonce·epoch 유지 미검증. 재시작 gate가 stale replica 수락(E2 100/100) | 메시지 G, E2 | 남음 |
| 영구 예약 | proxy 장애 시 예약이 풀리지 않음(E1 C2·C3 100/100). 원장과 실제 결제 불일치(C3). 재시작 후 같은 tx 재시도 실패(C4·C5) | E1 | 남음 (수정 안 함) |
| 예약 → commit 창 | 예약 후 폐기된 거래 commit | D2-D 9/200, G5 재실행 7/200 | 남음 (AP2 처리기 미수정) |
| K04c | 로그 사본 + 모든 메시지 유실 시 commit 10/10 | K3 | **잔여 보안 취약점** |
| BMC 범위 | G5 BMC에 prepare/activate/abort/status 미포함 | `harness/md_g5_bmc.py` 59행 | 남음 |
| 제한된 신선도 | max_age 1.0 s 이내 stale 상태 수락 | D1, E2 | 설계상 |
| 오라클 사용자 | 신뢰 화면 응답이 대본의 정답 의도를 사용. 재개 서명은 하네스가 대신 생성 | `v4_core.User`, `Surface` | 남음 |
| AP2 로그 | AP2 원 서명 함수가 서명된 mandate를 INFO 로그에 남김 | 메시지 G | 남음 (AP2 미수정) |
| 감지기 놓침 | D1이 놓친 변경은 사건을 만들지 않음 | `v4_core.on_utterance` | 남음 |
| 단일 모델, 개발 대본 | `gpt-6-luna` 1개. 감지기·파서·프롬프트·정책을 개발 대본에서 조정 | `EXPERIMENT_GAP_ANALYSIS_2612_08683.md` §3 | 남음 |
| 실시간 표본 | 실시간 파일럿은 칸마다 1회. 결정론적 반복은 독립 표본이 아님 | §4, §5 | 해석 제한 |

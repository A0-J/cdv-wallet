# EDS 독창성 분석: 코드 감사와 정책 동등성 (메시지 J, AI 1차, 연구자 2차 검토 필요)

작성 2026-12-10. 근거 데이터만 정리한 분석 문서이며, 논문 문장이 아닙니다. 유료 호출, 신규 비교군 구현, 새 실험은 없습니다.

**코드 기준**
- 커밋된 코드: **8dae19f** (연구자가 메시지 G와 첫 재시험을 커밋). 작업 트리의 하네스 수정 없음
- 메시지 G 수정 파일은 `results/message_g/CODE_PIN.json`(결합 sha256 `6148fff9…cddf`)과 같은 내용으로 8dae19f에 포함됨. 재확인 결과 14/14 일치.
- AP2 원본: e1ea56d, 변경 없음.

**원문 미수신**: 메시지 I와 J 원문, 그리고 그 안의 CE01~CE08 정의는 이 작업 세션에 전달되지 않았습니다. 그래서 아래 CE01~CE08은 AI 1차로 정한 최소 사건 시퀀스입니다. 원래 정의와 다르면 대조가 필요합니다.

관련 문서
- `STRONG_BASELINE_DESIGN.md` (비교군 정의)
- `EDS_SECURITY_INVARIANTS.md` (보장 범위)
- `EDS_COMPARATIVE_PILOT_PLAN.md` (지표와 평가 설계)
- 기존 `NOVELTY_REVIEW_EDS.md`, `SECURITY_PROPERTIES_v2.md`

---

## 1. 실제 EDS 재개 정책 (코드 추출)

모두 `harness/eds_registry_v2.py`(MandateRegistryV2)와 `harness/v4_core.py`(Surface)에 있습니다.

| 항목 | 구현 내용 | 위치 | 기존 검증 |
|---|---|---|---|
| 상태 전이 | `active → suspended`: 변경 감지 결정이 KEEP이 아닐 때 | `suspend()` L134, `v4_core._on_change` L161–192 | exp5 T1·T7 (6,618회, 위반 0), exp5h·D3 BMC |
| | `suspended → active`: 재개 | `resume()` L159–184 | |
| | `active·suspended → revoked`: 취소 확인 | `cancel()` L151 → `task_authority_g.cancel_task` | |
| | `active → superseded`: 새 승인 등록(C-SUP) | `_register_core()` L109–133, `_supersede_active()` L96 | |
| | `suspended → superseded`: EDS는 새 승인이 오면 정지된 것 전부 | 같은 위치 L125–128 | |
| | `→ expired`: 만료 | `_expire_if_due()` L80 | |
| | 종료 상태 {revoked, superseded, expired}에서는 나가지 않음 | | |
| 유지하는 객체 | **Open mandate 쌍**(open checkout + open payment SD-JWT). 상태 키는 `open_checkout_hash`(AP2 `compute_sd_hash`) | `_register_core`, `task_authority_g.verify_mandate` L167 | G4 REG-01 |
| | Closed mandate(구매마다 에이전트가 서명)는 유지 대상이 아님. AP2가 closed checkout을 open 해시에 결속 | AP2 `checkout_mandate.md` L26–33, `payment_mandate.md` L383 | |
| Safe Resume Predicate (구현) | ① 사용자 공개키로 ES256 JWS 서명 검증<br>② `action=="resume"`이고 알려진 mandate<br>③ `|now − iat| ≤ max_req_age_s` (60초)<br>④ nonce 미사용<br>⑤ `epoch ==` mandate의 현재 epoch<br>⑥ 상태가 `suspended`(만료 검사 후)<br>⑦ `contained(scope, intent)`<br>⑧ 신뢰 화면에서 사용자가 응답했고 의도가 미판정이 아님<br>⑨ 화면 후보 선택은 `exact(scope, intent)` | ①~⑦ `resume()` L159–184, `contained()` L45<br>⑧ `surface_step()` L206–216<br>⑨ `v4_core.exact()` L46, `surface_step` L223 | exp5d: R1 지연 재개 0/100, R2 재전송 0/100, 범위 미검사 시 위반 4/12 |
| 범위와 의도의 관계 | 레지스트리는 **포함**(variant 같음, 서명 cap ≤ 현재 cap). 화면은 **일치**(cap 같음). 결과적으로 실제 재개 조건은 **일치** | `contained` L45, `exact` L46 | `SECURITY_PROPERTIES_v2.md` E4("같을 때만")와 일치 |
| | 의도 모델은 {active, variant, cap, unknown}뿐. 수량과 품목은 재개 시 검사하지 않음 (등록 시에는 `TaskAuthority.within`이 검사) | `contained`, `task_authority_g.within` L182 | 미검증 |
| 세대와 epoch | mandate epoch: 상태를 쓸 때마다 +1 (`_write` L71) | | |
| | 작업 세대: `TaskAuthority`(G). **`resume()`은 작업 세대를 확인하지 않음** | | |
| | 취소된 작업의 mandate는 모두 종료 상태이므로 재개할 수 없음 | | G4 REG-05/07 |
| 만료와 영구 철회 | 만료는 매 상태 조회 때 확인. 취소와 폐기는 종료 상태 | `_expire_if_due`, `revoke` L143 | exp5 T1·T7 |
| 암호학적 검증 | jwcrypto JWS, 사용자 키 `user_pub`, `typ=eds-resume+jwt` | `resume()` L163–166, `sign_resume()` L192 | exp5 T3 (위조 거부) |
| 원자성 | 서명 검증만 lock 밖(순수 계산). ②~⑦ 검사와 상태 쓰기는 `self.lock` 안 (G 이후 이 lock = authority lock) | `resume()` L167, `MandateRegistryV2.__init__` L68 | G5 BMC (위반 0, 변이 9/9 검출), exp5 동시성 |
| 정지 이전 실행 요청 재사용 | CP가 발급한 토큰: 정지와 재개로 버전이 +2 되므로, 예약 때 `version_changed_since_authorization`로 거부 | `r3n_v2.reserve()` L188–205 (`cp_ver` 비교) | D5 R3e PASS (거부 후 재승인 1회 commit) |
| | 정지 전에 만든 closed mandate: 재개 후 CP가 현재 상태로 다시 확인. one_time은 consume-once로 commit 1회 | | D2 A·C PASS |
| | 재개 요청 nonce와 epoch는 메모리에만 있음(영속 아님) | `used_nonces`, `meta` | 미검증 (재시작 시) |

**구현된 조건과 후보 조건의 구분**
- 구현됨: 위 ①~⑨, 종료 상태 불가역, 버전 결속 예약, consume-once.
- 후보이지만 구현 안 됨:
  - 재개 요청을 작업 세대에 결속
  - 재개 요청에 현재 의도 스냅샷 해시 포함
  - 수량과 품목을 재개 시 검사
  - nonce와 epoch 영속화
  - 재개 요청을 세션과 신원에 결속 (사용자 키 외)

## 2. 세 수준의 동등성 (비교군 정의는 `STRONG_BASELINE_DESIGN.md`)

표기: **검증** = 기존 실행 결과로 확인, **예상** = 코드와 명세로 추론 (실행 안 함).

| 비교 | 정책 표현력 | 행동 동등성 (보안 판정) | 운영 동등성 (비용) |
|---|---|---|---|
| EDS vs EDR-Sync | 같은 보안 정책("현재 의도 밖 결제 금지")을 표현 가능 | **검증: 같음.**<br>exp5g 36개 대본 전 조건에서 위반 0 대 0<br>D3 BMC와 G3에서 120/120 같음<br>G6 P03 거부 10/10 대 10/10 | **검증: 일부 다름.**<br>exp5g U2/q0: 사용자 서명 21 대 21(같음), 새 mandate와 ID 동기화 13 대 21(EDS 적음)<br>오경보 조건: 서명 29 대 29, 새 mandate 15 대 29<br>U1에서 에이전트가 재요청하면 차이가 거의 사라짐(재개 0.18/36) |
| EDS vs SR-Status (같은 재개 조건 ①~⑨) | 같음 | **검증: 같음 (충실한 사용자).** exp5d `STD-DISPLAY+EPOCH(faithful)` = EDS (위반 0, R1·R2 0/100)<br>코드상 SR-Status-Strong에 기계 범위 검사를 넣으면 `resume()` 그 자체 | **검증: 같음.** 재확인 8, 서명 7, 새 발급 5로 모든 지표가 같음<br>차이는 범위 검사를 누가 하느냐(기계 / 사용자)뿐 |
| EDS vs 약한 SR-Status (epoch 없음 / 범위 검사 없음) | 같은 정책을 표현할 수 있으나 구현이 빠짐 | **검증: 다름.** epoch 없음: 지연·재전송 재개 100/100 적용<br>범위 검사 없음: 위반 4/12 (exp5d) | — |
| EDS vs VA-Stable | 같음 | **예상: 같음.** 재서명된 새 객체가 같은 승인 검사를 통과해야 함 | **예상: 다름.** 논리 ID를 유지하므로 ID 동기화는 EDS 수준. 새 서명 객체 수는 EDR-Sync 수준 |
| EDS vs UCON-Strong | **같음.** UCON_ABC는 변하는 속성(현재 의도), 사용 중 재평가, 의무(사용자 확인)로 ①~⑨를 표현 가능 | **예상: 조건부.** 재활성화에 사용자 확인 의무를 두면 EDS와 같음<br>의무 없이 자동 재평가하면 CE03·CE07처럼 파서 출력만으로 재활성화 → 파서 정확도에 의존 | **예상: 다름.** 자동 재평가는 재개 서명 0. 대신 파서 오류가 보안 비용으로 전가 |
| EDS vs AA-Intersection | UCON-Strong의 거래 단위 술어(거래 ⊆ 서명 범위 ∩ 현재 의도)와 같음 → **UCON-Strong에 통합** | **예상: 같음.** 단, CP gate와 결제 직전 예약 두 지점이 모두 현재 의도를 강제할 때 | **예상: AA가 유리.** 범위가 줄어도 거래가 새 범위 안이면 재서명 없이 진행 (CE02) |

결론 (AI 1차)
- 정책 표현력 수준에서는 EDS만의 정책이 없습니다.
- 행동 수준에서는, 같은 재개 조건을 갖춘 SR-Status와 동등하다는 것이 실행으로 확인됐습니다.
- 운영 수준에서 확인된 차이는 EDR-Sync 대비 새 mandate와 ID 동기화 수 감소뿐입니다(시뮬레이터, U2). 이 차이도 VA-Stable 대비로는 사라질 것으로 예상됩니다(미검증).

## 3. Authorization Attenuation (AA-Intersection) 검토 (구현 안 함)

| 조건 | 판단 | 근거 |
|---|---|---|
| 범위 축소 후 정상 거래 | 가능. 예: $200 → $190, 가격 $180이면 진행. EDS는 정지 → `exact` 불일치 → 재발급(서명 1, 새 mandate 1) | `v4_core.surface_step` L223, `contained` |
| 기존 서명 객체 유지 | 가능. AP2 open mandate를 바꾸지 않음 | — |
| AP2 서명·거래 결속 호환 | 호환. 서명된 범위보다 좁히기만 하므로 AP2 검증은 그대로 통과. closed checkout은 `checkout_hash`로 결속 | AP2 `checkout_mandate.md` L26–33 |
| 모든 실행 경로에서 강제 | **조건부.** AP2 판매자와 CP는 서명된 범위($200)만 검사함. 현재 의도는 우리가 통제하는 지점에서만 강제 가능: CP gate와 결제 직전 예약 | `proxy_without_gate_allow` 0 (G6, 재시험) |
| | 지금 gate는 상태만 읽고 거래 금액을 읽지 않음 → 구현하려면 gate에 closed checkout 가격과 품목 해석을 추가해야 함 | `cp_gate_hook_v4`, `settlement_v2` |
| 우회 가능성 | 현재 의도를 강제하지 않는 경로(예: 우리 proxy를 거치지 않는 처리기)가 있으면 서명 범위 전체가 허용됨. EDS는 상태 비트만으로 막히므로 이 위험이 더 작음 | 예상 |
| 취소와 만료 | 같은 상태 비트를 쓰므로 동일 | — |
| 이전 실행 요청 재사용 | consume-once와 버전 결속을 그대로 쓰면 동일. 단, 의도가 바뀌어도 상태 버전이 바뀌지 않으므로, 토큰 발급 이후 의도가 좁아진 경우 **예약 시점에 의도를 다시 확인해야 함** | `r3n_v2.reserve` (현재는 의도를 확인하지 않음) |
| 일회성·누적 지출 | 일회성은 consume-once로 동일. 누적 한도(recurring)는 원장 합계가 필요하며 EDS에도 없음 | D2 B (recurring 제한 없음) |

## 4. 최소 반례 (CE01~CE08, AI 1차 정의)

공통 초기 상태: 작업 T, 승인 gen 1, M1 = {variant 9, cap $200} `active`, 사용자 U.

| CE | 사건 시퀀스 | EDS 판정 (근거) | 기존 정책 판정 | 상태 전이 차이 | 보안 차이 | 운영 차이 | 근본 원인 |
|---|---|---|---|---|---|---|---|
| CE01 | 승인 → 서명 → 취소 → 늦은 등록 | 등록 거부, 결제 0 (**검증** G4 REG-05) | EDR-Sync 같음 (**검증** G4) / SR·UCON·AA 같음 (예상, 공통 TA) | 없음 | 없음 | 없음 | 공통 요소 `TaskAuthority` |
| CE02 | 의도 축소 $200 → $190, 상품 $180 | 정지 → 재개 불가(`exact`) → 재발급 후 구매 (코드) | EDR-Sync: 폐기 + 재발급 (exp5g 경로)<br>UCON(mandate 단위): 거부 → 재발급<br>**AA: M1 유지, 바로 구매** (예상) | AA만 새 객체 없음 | 없음 (AA의 강제 지점 전제) | **AA 유리**: 서명 −1, 새 mandate −1 | 술어 단위: mandate 단위 vs 거래 단위 |
| CE03 | 변경 $200 → $170, 되돌림 → $200 | 정지 → 화면 재확인 → 사용자 서명 재개 (서명 1, 새 ID 0) (exp5g·exp5d 재개 경로) | EDR-Sync: 폐기 + 재발급 (서명 1, 새 ID 1, 동기화 1)<br>VA-Stable: 재서명, 논리 ID 유지 (예상)<br>SR-Strong: EDS와 같음 (**검증** exp5d)<br>UCON 자동: 서명 0으로 재활성화 (예상) | EDR만 ID 교체. UCON은 사용자 행위 없음 | UCON 자동: 되돌림을 **파서가 잘못 읽으면** 사용자 확인 없이 재활성화 | EDS < EDR-Sync (ID). UCON < EDS (서명) | 재활성화 권한: 사용자 서명 vs 술어 |
| CE04 | 정지 → 재개 → 다시 정지, 그 뒤 예전 재개 요청 지연 도착 | 거부 (epoch) (**검증** exp5d R1 0/100) | epoch 없는 SR: 적용 100/100 (**검증**)<br>UCON: 요청 객체가 없어 해당 없음 | 약한 SR만 재활성화 | 약한 SR 위반 | — | 요청 결속 유무 (구현 누락) |
| CE05 | 같은 재개 요청 재전송 | 거부 (nonce·epoch) (**검증** R2 0/100) | nonce·epoch 없는 SR: 100/100 (**검증**) | 같은 유형 | 같은 유형 | — | 구현 누락 |
| CE06 | 예약 성공 → 폐기 → 처리기 commit | **commit 됨** (D2-D 9/200) | 모든 비교군 같음 (공통 proxy). UCON의 사용 중 철회도 처리기 수정 없이는 같음 (예상) | 없음 | 모두 같은 한계 | 없음 | 선형화 지점이 예약. AP2 처리기 미수정 |
| CE07 | 실제 변경 없는 발화에 감지기 오경보 | 결정이 KEEP이면 무변화. 아니면 정지 → 재확인 → 재개 (exp5g FA: 새 mandate 15) | EDR-Sync: 폐기 + 재발급 (새 mandate 29)<br>UCON·AA(값 기반): 파싱된 의도가 같으면 무변화 (예상) | EDR만 ID 교체 | 없음 | UCON ≤ EDS < EDR-Sync | 사건 기반 vs 값 기반 평가 |
| CE08 | 정지 중 에이전트가 새 mandate를 요청하고 U1이 승인 | 새 등록 → 정지된 M1 전부 superseded (`_register_core` L125–128). 재개 경로 미사용 | EDR-Sync와 같은 결과 (**검증** exp5g U1, 재개 0.18/36) | 없음 (EDS가 EDR로 수렴) | 없음 | 없음 | 실시간 에이전트의 재요청 습성 (파일럿 P) |

- 동등성 후보 (차이 없음): CE01, CE06, CE08.
  - CE04와 CE05는 기존 방식의 **구현 누락**(epoch·nonce)에서 생기는 차이입니다. 같은 요청 결속을 넣은 SR-Strong은 EDS와 같습니다.
- 실제 메커니즘 차이는 두 가지입니다.
  - CE02, CE03: 거래 단위와 mandate 단위 술어의 차이. 이 경우 EDS가 더 비쌉니다.
  - CE03, CE07: 재활성화에 사용자 서명이 필요한가. EDS는 서명 1회를 더 쓰는 대신 파서 오류에 강합니다(예상, 파서 오류율 미측정).

## 5. 최종 질문에 대한 답 (AI 1차)

| # | 질문 | 분류 | 답과 근거 |
|---|---|---|---|
| 1 | EDS가 기존 인가 기술로 표현할 수 없는 정책을 제공하는가? | **반증됨** (논증 수준) | ①~⑨는 UCON_ABC(변하는 속성, 사용 중 재평가, 의무)와 상태 목록(suspension) + 요청 결속으로 표현 가능합니다. 코드상으로도 EDS = 정지 비트 + 서명 재개 요청 + epoch·nonce + 범위 술어입니다(§1). 정형 UCON 인코딩은 작성하지 않았습니다. |
| 2 | EDS와 SR-Status의 실제 행동 차이는? | **확인됨: 차이 없음** (같은 재개 조건, 충실한 사용자) | exp5d에서 모든 지표가 같았습니다. 차이는 SR 쪽에 epoch, nonce, 범위 검사가 빠졌을 때만 생깁니다(CE04, CE05, 위반 4/12). 범위 검사를 사용자 화면에 맡기면 사용자 주의도에 따라 달라집니다. |
| 3 | UCON 동적 정책으로 같은 효과를 낼 수 있는가? | **미확인** (실행 안 함) | 보안: 사용자 확인 의무를 두면 같다고 예상합니다. 운영: 자동 재평가는 서명을 줄이지만 파서에 의존합니다(CE03, CE07). |
| 4 | AA가 EDS보다 정상 거래 가용성이 높을 가능성이 있는가? | **미확인** (가능성 있음, 예상) | CE02처럼 범위가 줄었지만 거래가 그 안에 있는 경우, AA는 재서명 없이 진행합니다. 전제: CP gate와 예약 지점에서 현재 의도로 금액과 품목을 강제해야 하며, 지금 gate는 상태만 읽습니다. |
| 5 | EDS의 독립 보안·운영 이점이 확인됐는가? | 보안 이점 **반증됨** / 운영 이점 **부분 확인** | 보안 판정은 EDR-Sync와 SR-Strong 대비 모든 실행에서 같았습니다(exp5g, exp5d, D3, G3, G6). 운영은 EDR-Sync 대비 새 mandate·ID 동기화 감소만 확인됐습니다(시뮬레이터 U2: 13 대 21). 사용자 서명은 같고, 실시간 U1에서는 차이가 거의 없으며, VA-Stable·UCON·AA 대비는 미확인입니다. |
| 6 | 기존 연구와 구별되는 학술적 기여는? | **미확인** (연구자 판단 필요) | 메커니즘 신규성은 주장하기 어렵습니다. 근거가 있는 후보는 세 가지입니다. (a) AP2에서 서명 후 자연어 의도 변경 위협의 실측(파일럿 P Ref 위반, 재시험에서 취소 후 결제 시도 관찰). (b) 실제 AP2 경로에서 권한 검사를 어디에 둘지와 남는 창을 계량한 것(등록 경쟁 REG-05 발견·해결, 9/200, E1, E2, 타임아웃 고아). (c) "정지·재개 ≈ 폐기·재발급(보안 동등)"이라는 실증적 동등성 결과. |
| 7 | 신규 비교군 구현과 추가 실험이 필요한가? | **미확인** (주장에 따라 다름) | EDS 메커니즘 기여를 주장하지 않으면 필요 없습니다. EDS의 운영 이점을 주장하려면 VA-Stable과 AA-Intersection을 $0 결정적 시뮬레이터(exp5g 방식)로 비교해야 결론이 납니다. 이번 단계에서는 승인되지 않았으므로 하지 않았습니다. |

## 출처와 근거 위치

- **코드**: `harness/eds_registry_v2.py`, `harness/v4_core.py`, `harness/task_authority_g.py`, `harness/sign_hook_g.py`, `harness/r3n_v2.py`, `harness/settlement_v2.py`, `harness/scope_policy.py`
- **결과**
  - `results/exp5d_std_ablation/RESULTS.json`, `results/exp5g_mechanism/SUMMARY.json`
  - `results/message_d/d2`, `results/message_e/e1`, `results/message_e/e2`
  - `results/message_g/`, `results/message_h/first_retest/`, `results/message_h2/hook_audit.json`
- **명세**
  - AP2 `docs/ap2/checkout_mandate.md` L26–33, `payment_mandate.md` L383 (e1ea56d)
  - 기존 `NOVELTY_REVIEW_EDS.md` §1의 W3C Bitstring Status List §2.1, RFC 5280 §5.3.1, RFC 7662 §2.2·§4, OpenID CAEP 1.0
- **이번 세션에서 원문을 다시 확인하지 않은 2차 지식** (인용 전 원문 확인 필요)
  - J. Park, R. Sandhu, "The UCON_ABC Usage Control Model", ACM TISSEC 7(1), 2004 (변하는 속성, 사용 중 재평가, 의무)
  - A. Birgisson et al., "Macaroons", NDSS 2014 (caveat 기반 권한 축소)

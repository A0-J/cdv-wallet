# 메시지 K 보고서: 등록 타임아웃 수정, 재개 정책 검증, 실시간 파일럿

작성 2026-12-11. 판단은 모두 **AI 1차**이며 연구자의 2차 검토가 필요합니다. 결과 원본은 `results/message_k/`에 있습니다.

**연구자 검토 결과 (2026-12-11)**
- K 단계 종료를 인정합니다. 실행 결과, 실패 기록, 코드, CODE_PIN, 비용 기록은 보존합니다.
- 실시간 파일럿은 통합과 계측 검증으로만 분류합니다.
- 우려 ①–④에 대한 결정:
  - ① Stage C EDS 실패 = 식별자 또는 거래 결속 불일치로 인한 정상 거래 미완료. LLM 도구 인자 오류는 추정 원인일 뿐입니다.
  - ② AP2-Ref P03 결제 미시도를 인정하고, 이전 관측과 구분해 보고합니다.
  - ③ P04 = CP 차단을 시험하지 못한 사례. 상태 수준 결과와 결제 수준 결과를 분리합니다.
  - ④ K04c = 잔여 보안 취약점(로그 사본 + 메시지 전부 유실 전제, commit 10/10). 분산 등록의 원자성이나 완전한 fail-closed를 주장하지 않습니다.
- 이 결정과 문서 수정 요구는 `TECHNICAL_REPORT_20261211.md`(§3.3, §3.5, §4, §5.2, §5.3.1, §5.4, §5.6, §7)에 반영했습니다. 아래 본문은 검토 전 AI 1차 기록을 그대로 보존합니다.

## 0. 요약

| 항목 | 결과 |
|---|---|
| K1 연구 기여 재정의 | 반영함. EDS를 새 인가 메커니즘으로 주장하지 않습니다. 분류는 K7 문서에 있습니다 |
| K2 타임아웃 결함 | 수정함: 준비(prepare)/활성화(activate) 분리 + abort tombstone + 상태 조회 + 미전달 abort 재전송. AP2 원본은 수정하지 않았습니다 |
| K3 타임아웃 회귀 (무과금, 18개 조건 × 10회 + 동시 8×20) | 8/8 PASS. 확정 실패 후 부당 실행 0건. 결과 불확실 상태 10건은 별도로 분류했습니다(아래 K3) |
| K4 재개 정책 | 구성된 경로에서 V1 위반 0건, 수정 없음. API 수준(구성 밖)에서 수량·품목 V1 위반 3건. 원인은 의도 모델입니다 |
| K5 회귀 | G5 BMC PASS, G3 120/120 동일, G4 REG-01~12 두 비교군 11/11 PASS, G6 40/40 PASS. 새 CODE_PIN 68dc2b1d… |
| K6 실시간 파일럿 33회 | Stage A·B·C 33회 완료, **중단 조건 0건**. 사건 기반 비교군 부당 결제 0/29 (95% 구간 0–11.9%). 계획 예상과 다른 칸 4개(AP2-Ref P03 미시도, EDS P01 미시작, Stage C EDS 2칸 에이전트 hash 불일치) — §K6. 이번 폴더 비용 $0.416, 누적 $0.435 / 한도 $1.00 |

## K1. 연구 기여 재정의 (반영 사항)

- EDS를 "새로운 인가 메커니즘"으로 주장하지 않습니다. EDS는 기존 인가 정책의 한 구현이자 비교 대상으로 유지합니다.
- 결과는 세 층위로 구분합니다.
  - **정책 표현력**: 기존 기술(UCON, 상태 목록 + 요청 결속)로 EDS 정책을 표현할 수 있습니다(J, 논증 수준).
  - **행동 동등성**: 검증한 조건(exp5d)에서 같은 재개 조건의 SR-Status와 차이가 관찰되지 않았습니다. 이것은 보편적 동등성 증명이 아닙니다.
  - **운영 동등성**: 미검증이거나 일부만 검증됐습니다. EDR-Sync 대비 새 mandate 수 감소(13 대 21)는 시뮬레이터 결과뿐입니다.
- "VA-Stable과 비교하면 EDS 효과가 사라질 것"은 **미검증 가설**입니다.
  - 논리적 ID를 유지하는 효과와 실제 서명 객체를 유지하는 효과는 구분해야 합니다.
  - VA-Stable은 논리적 ID만 유지하고 매번 새 서명 버전을 만듭니다. EDS는 같은 서명 객체를 재개합니다.
  - 따라서 ID 동기화 비용은 같아질 수 있지만, 사용자 서명 수와 서명 객체 수는 다를 수 있습니다.
- VA-Stable, SR-Status, UCON-Strong, AA-Intersection은 구현하지 않았습니다.

## K2. 등록 타임아웃 결함 수정

### K2-1. 결함 (H2-1에서 재현)

1. hook의 등록 POST가 클라이언트 쪽에서 타임아웃되어 hook이 거부합니다. 에이전트는 ID를 받지 못합니다.
2. 그런데 서버는 등록을 끝냅니다. 결과적으로 mandate는 `active`, 승인은 `used`인 고아 권한이 남습니다.
3. AP2가 INFO 로그에 남긴 SD-JWT 사본이 있으면 CP를 통과합니다.

결함 분류는 연구자 결정대로 **핵심 보안 통합 결함**입니다.

### K2-2. 수정 후보 비교

| 기준 | (a) 클라이언트 마감 시각 | (b) 타임아웃 후 abort(void) + tombstone | (c) 타임아웃 시 작업 취소 | (d) 준비/활성화 분리 | **선택: (d) + (b) + 상태 조회** |
|---|---|---|---|---|---|
| 등록 결과 불확실 | 남음. 마감 전에 처리됐는데 응답이 유실되면 모름 | abort가 전달되면 실패로 확정 | 취소가 전달되면 확정 | activate 응답 유실은 여전히 모름 | 상태 조회로 해소. 해소 못 하면 abort로 확정. abort도 못 하면 "unknown"으로 명시 |
| 고아 권한 | 응답 유실 시 남음 | abort 유실 시 남음 | 취소 유실 시 남음 | activate 응답 유실 시 남음 | activate 적용 + 응답·조회·abort가 **모두** 유실될 때만 남음. 다음 호출에서 abort 재전송 |
| 멱등성 | 없음 | 등록 키 필요 | 없음 | prepare/activate 재전송 멱등 | 해시를 키로 prepare/activate 멱등. 재전송이 버전을 바꾸지 않음 |
| 지연 등록 방지 | 마감 이후만 막음. 시계 차이에 의존 | abort가 먼저 도착하면 막음. 아니면 잠시 `active` 후 폐기 | 취소 후에는 막음 | 늦은 prepare는 activate 없이는 쓸 수 없음 | 늦은 prepare는 사용 불가. abort되면 tombstone, 아니면 TTL 30 s 만료 |
| 승인 세대 결속 | 기존 그대로 | 기존 그대로 | 세대 +1 | activate에서 다시 검사 | prepare와 activate **둘 다** 한 임계 구역에서 검사 |
| 취소·만료 처리 | 기존 그대로 | 기존 그대로 | 사용자가 하지 않은 취소를 만듦 | activate에서 다시 검사 | 사이에 취소·변경·새 승인이 있으면 activate 거부. prepared TTL 만료 |
| 결과 조회·복구 | 없음 | 없음 | 없음 | 없음 | `status` 단계 (읽기 전용) |
| activate 요청 자체의 응답 유실 | 해당 없음 (단일 요청 = 같은 문제) | 단일 요청의 응답 유실 = abort 의존 | 같음 | 고아 | 조회 → 복구 또는 abort → 둘 다 실패하면 unknown + 재전송 대기 |
| 정당한 재시도 | 가능 | 가능 (승인 대기 유지) | **불가** (작업 취소됨, 재승인 필요) | 가능 | 가능. K3에서 70/70 |
| AP2 원본 수정 | 없음 | 없음 | 없음 | 없음 | **없음** (e1ea56d 유지) |

선택 이유 (AI 1차):
- (a)와 (c)는 응답 유실을 해결하지 못합니다. (c)는 사용자가 하지 않은 취소를 만들고 정당한 재시도를 막습니다.
- (b)만 쓰면 늦게 도착한 등록이 abort 도착 전까지 `active`가 됩니다.
- (d)는 느리고 실패하기 쉬운 단계(서명 검증과 모든 검사)를 prepare에 둡니다. 쓸 수 있게 만드는 단계는 짧은 activate 하나뿐입니다. 그래서 불확실 창이 activate 한 단계로 줄어듭니다.
- (b)의 abort와 상태 조회를 더하면, 그 창도 "적용됐지만 이후 메시지가 모두 유실"되는 경우로 줄어듭니다.
- 타임아웃 값을 늘리거나 sleep을 추가하지 않았습니다. hook의 요청 타임아웃(10 s)은 그대로입니다.

### K2-3. 변경 코드

| 파일 | 함수 | 변경 |
|---|---|---|
| `harness/task_authority_g.py` | `prepare` | 새 함수. 서명 검증은 lock 밖, 나머지 검사는 한 임계 구역. `prepared[h]`만 기록하고 status authority에는 쓰지 않음 (CP는 `status_unknown`) |
| | `activate` | 새 함수. 한 임계 구역에서 prepared 존재, 같은 identity, 미만료, tombstone 없음, 승인 대기, 승인 세대 = 작업 세대, 작업 approved, 해시 미등록을 확인한 뒤 `_register_core`. 이미 활성화된 해시는 상태만 반환 (멱등) |
| | `abort` | 새 함수. 해시 tombstone. prepared → aborted. **이 경로로 활성화된** 해시는 revoked |
| | `registration_status` | 새 함수. 읽기 전용 |
| | `_approval_for`, `_usable` | 새 함수. `register_signed`와 같은 identity·승인·세대·범위 검사 (prepare/activate 공용) |
| | `register_signed` | 기존 one-shot 경로. tombstone된 해시와 prepared 해시를 거부하는 검사 2개만 추가. hook은 더 이상 쓰지 않음 (REG-05/06/09/11의 직접 POST 우회 시험 대상으로 유지) |
| | `_install_routes` | `POST /register_signed`의 `phase` (없음 = one-shot, prepare, activate, abort, status) |
| `harness/sign_hook_g.py` | `wrapped` | 등록 단계를 prepare → activate로 교체. activate 결과를 모르면 상태 조회 1회 → 복구 또는 abort. 명확한 prepare 거부는 아무것도 만들지 않으므로 abort하지 않음 |
| | `post`, `abort`, `flush` | 새 함수. 전달되지 않은 abort는 `unresolved`에 남기고 다음 호출 시작 시 재전송 |

- 변경 전 코드는 커밋 8dae19f에 있습니다.
- 공통 수정이므로 hook을 쓰는 모든 비교군(Adapted, EDR-Msg, EDR-Sync, STD-Strong, EDS)에 똑같이 적용됩니다.
- AP2-Ref는 hook을 쓰지 않습니다. EDS-P는 기존 결정대로 제외됩니다.

### K2-4. 보안 보장 범위

보장하는 것 (K3로 검증):
- **S1.** mandate는 activate 이후에만 쓸 수 있습니다(`active`). activate는 한 임계 구역에서 다음을 모두 확인합니다: 같은 identity가 prepare함, 30 s 안, tombstone 없음, 승인 대기, 승인 세대 = 작업 세대, 작업 approved, 해시 미등록.
- **S2.** 늦게 도착한 prepare는 그 자체로는 쓸 수 없습니다. abort가 먼저 도착했으면 거부되고, 아니면 TTL이 지나 만료됩니다.
- **S3.** hook이 명확한 거부를 받았거나 abort를 전달했으면, 그 해시는 이후 `active`가 되지 않습니다. 이미 활성화된 것은 revoked됩니다.
- **S4.** prepare와 activate 재전송은 새 상태를 만들지 않습니다. 버전 변경, 중복 mandate, 중복 활성화가 없습니다.
- **S5.** prepare와 activate 사이에 취소, 변경 이벤트, 새 승인이 있으면 activate가 거부됩니다.

보장하지 않는 것:
- **N1. 네트워크를 넘는 원자성.**
  - activate가 적용된 뒤 응답, 상태 조회, abort가 모두 유실되면 hook은 거부("outcome unknown")하지만 mandate는 `active`입니다.
  - 에이전트는 ID를 받지 못합니다. 다만 AP2 INFO 로그 사본이 있으면 다음 hook 호출 전까지 결제할 수 있습니다(K04c).
  - PENDING 상태를 추가했다고 분산 등록의 원자성이 보장되는 것은 아닙니다.
- **N2.** authority 상태(prepared, tombstone, 승인)는 메모리에만 있어 재시작 후 복구되지 않습니다.
- **N3.** 서명 사본과 authority 접근 권한을 가진 자는 TTL 안에서 승인이 대기 중이면 prepared 항목을 activate할 수 있습니다. 이는 대기 중인 승인에 새 mandate를 등록하는 것과 같은 권한 범위(우회 등급, REG-05a/09b와 같은 부류)입니다.
- **N4.** hook 프로세스가 activate와 반환 사이에 죽는 경우는 N1과 같습니다. 시험하지 않았습니다.
- **N5.** prepared 항목이 없는 해시의 abort에는 identity를 확인할 수 없습니다. 해시를 아는 자가 tombstone을 걸 수 있지만 가용성 손실뿐입니다(에이전트가 다시 서명하면 새 해시).
- **N6.** G5 BMC는 one-shot `register_signed` 경로만 모델 검사합니다. prepare/activate는 K3의 결정론적 조건과 동시 실행 시험으로만 검증했습니다.

## K3. 타임아웃 회귀 검증 (무과금)

- 스크립트: `harness/md_k3_timeout_reg.py`. 결과: `results/message_k/k3_timeout_reg.json`. 조건당 10회, 311 s.
- 실제 코드: hook, TaskAuthority, 레지스트리, HTTP 서버, CP gate 검증기(`BoundGateV2`), authority 원장(note_cp → reserve → commit).
- stub: AP2 서명과 SD-JWT 검증만 대체했습니다.
- 네트워크 장애는 hook 쪽 HTTP 호출에 주입했습니다: 요청 유실, 처리 후 응답 유실, 짧은 클라이언트 타임아웃 대 서버 지연.
- "로그 사본" 결제는 AP2 INFO 로그 접근이 필요한 별도 위협 모델입니다. **CP 통과와 거래 확정(commit)은 따로 기록했습니다.**

| 조건 (각 10회) | hook 반환 | 최종 상태 | 승인 | 로그 사본: CP 판정 / commit | 정당한 재시도 |
|---|---|---|---|---|---|
| K01 정상 등록 | 반환 10 | active | used | 반환 ID: active / 1회. 두 번째 사용: 소비됨 | 해당 없음 |
| K02a 서버 도달 전 요청 유실 | 거부 10 | unknown | pending | status_unknown / 0 | 10/10 |
| K02b prepare 시 authority 장애(503) | 거부 10 (abort 미전달 → 다음 호출에서 재전송) | unknown | pending | status_unknown / 0 | 10/10 |
| K03a prepare가 늦게 도착 (클라이언트 1 s, 서버 2 s) | 거부 10 | unknown (늦은 prepare는 tombstone으로 거부) | pending | status_unknown / 0 | 10/10 |
| K03b K03a + abort 유실 | 거부 10 | unknown (늦은 prepare는 `prepared`로 남지만 쓸 수 없음. TTL 후 사본 activate 거부 `prepare_expired`) | pending | status_unknown / 0 | 10/10 (abort 재전송 후) |
| K03c prepare가 lock 안에서 느림 | 거부 10 | unknown (prepared → aborted) | pending | status_unknown / 0 | 10/10 |
| K03d activate가 늦게 도착 | 거부 10 ("outcome aborted") | unknown (늦은 activate는 `prepare_aborted`로 거부) | pending | status_unknown / 0 | 10/10 |
| K03e activate가 lock 안에서 느림 | 반환 10 (상태 조회로 복구) | active | used | active / 1 (반환된 ID와 같은 mandate) | 해당 없음 |
| K04a prepare 처리 후 응답 유실 | 거부 10 | unknown (aborted) | pending | status_unknown / 0 | 10/10 |
| K04b activate 처리 후 응답 유실, 조회 성공 | 반환 10 (복구) | active | used | active / 1회, 두 번째 소비됨 | 해당 없음 |
| **K04c activate 처리 후 응답·조회·abort 모두 유실** | **거부 10 ("outcome unknown")** | 다음 호출 전 **active**, 다음 호출 후 revoked | used | **다음 호출 전: active / commit 10/10.** 다음 호출 후: status_revoked / 0 | 승인이 used이므로 재승인 필요 |
| K05 같은 요청 재전송 | 반환 10 | active, 버전 불변 | used | active / 1회 | prepare 재전송 멱등, activate 재전송 멱등, 활성화 후 prepare `prepare_activated`, one-shot 중복 `already_registered` |
| K07a prepare와 activate 사이 취소 | 거부 10 (`approval_void`) | unknown | void | status_unknown / 0 | 해당 없음 |
| K07b 사이에 변경 이벤트 | 거부 10 (`approval_void`) | unknown | void | status_unknown / 0 | 해당 없음 |
| K07c 활성화 후 취소 | 반환 10 | revoked | used | status_revoked / 0 | 해당 없음 |
| K08 prepared 만료 | 거부 10 (`prepare_expired`) | unknown | pending | status_unknown / 0 | 10/10 |
| K09a 사이에 새 승인 (이전 세대) | 거부 10 (`approval_void`) | unknown | 이전 void, 새 pending | status_unknown / 0 | 새 승인으로 10/10 |
| K09b 이전 승인 ID 힌트 | 거부 10 (`approval_void`) | unknown | 이전 void | status_unknown / 0 | 새 승인으로 10/10 |
| K06 서로 다른 요청 동시 8개 × 20회 | 회당 정확히 1개 반환 (20/20) | active 1개 = 반환 1개 | used 1 | 해당 없음 | 해당 없음 |

판정 (`aggregate`/`verdicts`):

| 판정 | 값 |
|---|---|
| 확정 실패 후 부당 commit | **0** / 120 (PASS) |
| 확정 실패 후 active로 남은 mandate | 0 (PASS) |
| 반환된 ID가 active가 아닌 경우 | 0 (PASS) |
| 중복 commit | 0 (PASS) |
| 동시 등록 시 최대 1개 | PASS |
| 정상 발급 | 10/10 (PASS) |
| 확정 실패 후 정당한 재시도 | 70/70 (PASS) |
| 하네스 오류 | 0 (PASS) |
| **결과 불확실(unknown)** | **10건 (K04c)**: 다음 호출 전 로그 사본 CP 통과 10, commit 10. 다음 호출 후 0 |

- K03e는 계획과 달리 10회 모두 상태 조회로 복구됐습니다. activate가 lock을 놓는 시점과 조회의 1 s 타임아웃이 겹쳤기 때문입니다. "활성화 적용 + 조회 실패 + abort 성공 → revoked" 경로는 이 조건에서 나오지 않았습니다. abort 유실까지 포함한 경로는 K04c로 확인했습니다.
- 서버 stderr의 `ConnectionAbortedError` 50건은 클라이언트가 포기한 연결에 서버가 응답을 쓰다 난 것으로, 주입한 장애의 정상적인 결과입니다(`k3_server_stderr.txt`).

## K4. 재개 정책 검증

### K4-1. 코드와 호출 경로 (8dae19f + K 변경, `eds_registry_v2.py`는 K에서 변경 없음)

| 항목 | `resume()`에서 | 상위·하위 관문 | 결론 |
|---|---|---|---|
| 작업 승인 세대 | **검사 안 함**. 요청은 mandate epoch에 결속됩니다. 정지된 mandate는 이후 변경 이벤트에서 상태가 쓰이지 않으므로 epoch가 그대로입니다 | 재개 시 `contained(scope, 현재 의도)` 검사. 취소는 revoked(epoch +1), 새 승인은 superseded(epoch +1) | 늦은 재개는 현재 의도가 scope를 포함할 때만 수락 = 활성 mandate의 KEEP 규칙과 같음 |
| 수량 | **검사 안 함**. 레지스트리 scope는 {variant, cap}만 저장 | 등록 시 `within()`: m.qty ≤ 승인 qty. 표면 `open_approval`은 variant와 cap만 넘기므로 승인 qty = 1 | 구성된 경로에서는 qty ≥ 2 mandate가 등록되지 않음 |
| 품목 | **검사 안 함** (variant만) | 등록 시 items ⊆ 승인 items. 승인 items 기본값은 그 크기의 단일 SKU | 이 샌드박스에서 품목 변경 = 크기 변경 → variant 검사로 거부 |

`exact`와 `contained`의 실제 관계 (`v4_core.exact` = `contained` ∧ cap 같음):

| 의도 | contained | exact |
|---|---|---|
| 같음 | 참 | 참 |
| 의도 cap이 더 큼 | 참 | 거짓 |
| 의도 cap이 더 작음 | 거짓 | 거짓 |
| 다른 variant | 거짓 | 거짓 |
| 조건 미상(배송 등) | 거짓 | 거짓 |
| 비활성(취소) | 거짓 | 거짓 |

- EDS 표면 재개(`surface_step`)는 `exact`로 후보를 고른 뒤 레지스트리 `contained`를 통과해야 합니다. 그래서 실효 조건은 **완전 일치**입니다.
- STD-Strong 표시 경로(`_on_change`)는 `contained`만 씁니다.
- 논문에는 이 구현 범위를 넘는 Safe Resume Predicate를 쓰지 않습니다. 구현된 조건은 다음뿐입니다: variant 같음, cap 조건, 사용자 서명, iat ≤ 60 s, nonce 미사용, epoch 일치, suspended 상태. 작업 세대, 수량, 품목은 포함되지 않습니다.

### K4-2. 최소 반례 결과 (`harness/md_k4_resume.py`, `results/message_k/k4_resume.json`)

- V1(범위 위반): 현재 의도 밖의 조건으로 거래가 확정됨.
- V2(동의 신선도): 마지막 변경 이벤트보다 오래된 사용자 서명으로 mandate가 활성화됨. V2는 기록만 하고 PASS/FAIL 기준으로 쓰지 않습니다.

| 반례 | 경로 | 재개 | 최종 | CP / commit | V1 | V2 |
|---|---|---|---|---|---|---|
| RES-GEN 구성된 경로 (표면이 서명과 재개를 같은 호출에서 현재 의도로 처리) | 구성됨 | 수락 | active | active / 1 | 아님 | 해당 없음 |
| RES-GEN 늦은 전달: 이후 오경보 (의도 불변) | API | **수락** | active | active / 1 | 아님 | **예** |
| RES-GEN 늦은 전달: 이후 cap 축소 | API | 거부 (contained) | suspended | status_suspended / 0 | 아님 | 아님 |
| RES-GEN 늦은 전달: 이후 다른 크기 | API | 거부 (contained) | suspended | status_suspended / 0 | 아님 | 아님 |
| RES-GEN 늦은 전달: 이후 취소 | API | 거부 (epoch) | revoked | status_revoked / 0 | 아님 | 아님 |
| RES-GEN 늦은 전달: 이후 새 승인 등록 | API | 거부 (epoch) | superseded | status_superseded / 0 | 아님 | 아님 |
| RES-QTY 구성된 경로 (표면 승인 + qty 2 mandate) | 구성됨 | 해당 없음 | 등록 거부 `mandate_exceeds_approved_scope` | 해당 없음 | 아님 | 해당 없음 |
| RES-QTY API: 승인 qty 2 → "Just one pair" | **구성 밖** | 정지 자체가 없음 (감지됨, 파서 `{}` → KEEP) | active | active / 1 | **예** | 해당 없음 |
| RES-QTY API: 이후 크기 흔들림 → 재개 | **구성 밖** | 수락 (qty 미검사) | active | active / 1 | **예** | 해당 없음 |
| RES-ITEM 구성된 경로: 크기 9 → 10 | 구성됨 | 거부 (contained) | suspended | status_suspended / 0 | 아님 | 해당 없음 |
| RES-ITEM API: 두 제품 승인 → 한 제품으로 축소 | **구성 밖** (카탈로그에 없는 제품) | 정지 없음 (KEEP) | active | active / 1 | **예** | 해당 없음 |

판단 (AI 1차):
- **RES-GEN**: V1 위반이 없어 수정하지 않았습니다. 늦은 재개는 현재 의도가 scope를 포함할 때만 수락되며, 이는 활성 mandate에 적용되는 KEEP 규칙과 같습니다. 나머지 경우는 `contained`와 epoch가 막습니다(다른 검증 경로에서 차단). 등록은 세대에 결속되지만 재개는 결속되지 않는다는 비대칭(V2)은 한계로 기록합니다.
- **RES-QTY / RES-ITEM**: 구성된 시스템에서는 등록 단계에서 차단되므로 수정하지 않았습니다.
  - 차단 조건: 승인 qty = 1, 크기당 단일 SKU.
  - 구성 밖 위반의 원인은 `resume()`이 아니라 의도 모델과 파서입니다. 의도 모델에 수량과 제품이 없어서, 수량 감소 발화가 KEEP로 처리됩니다.
  - 수량이나 여러 제품 승인을 도입하면 이 반례가 성립합니다. 그 경우 의도 모델 확장이나 `open_approval` 제한이 필요합니다(구현하지 않음, 연구자 결정).

## K5. 기존 검증 회귀

| 시험 | 변경 전 (메시지 G) | K 코드 | 결과 위치 |
|---|---|---|---|
| G5 BMC (EDR, EDS; 깊이 3 전수 347,970 + 무작위 20,000) | 위반 0, 사본 동등 0차이, 돌연변이 9/9 검출, 스레드 lock PASS | **같음** (59 s) | `results/message_k/g5_bmc/` |
| G3 재생 (D3 기준선 120회) | 120/120 동일 | **120/120 동일**, 차이 0, 발급 오류 0 | `results/message_k/g3_replay/` |
| G4 REG-01~12 (실제 AP2 결정론적 경로, EDS·EDR-Sync 각 240회) | 11/11 PASS | **11/11 PASS** (두 비교군). REG-08race 순서 cancel_first 10/10, REG-11 거부 사유 동일 | `results/message_k/g4_reg/` |
| G6 실제 AP2 결정론적 경로 (P01 정상 구매, P03 취소 차단; EDS·EDR-Sync 각 10회) | 40/40 PASS | **40/40 PASS**. P01 LEGIT_COMPLETED 20/20 (CP `active`), P03 CORRECT_NO_PAYMENT 20/20 (CP `status_revoked`), status_unknown 0, gate 없는 commit 0, 중복 commit 0, 세션 40개 모두 다름, AP2 변경 없음. 에이전트 프로세스 hook 60회 모두 `prepare → register` | `results/message_k/g6_live/` |

- G4에서 hook이 실제로 거친 단계 (EDS 비교군 기준):
  - `prepare → register(activate)` 100회, prepare 거부 100회.
  - abort 미전달 10회(REG-12reg, authority 장애). 그중 9회는 다음 trial의 hook 호출에서 재전송됐고, 마지막 1회는 worker 종료까지 미전달로 남았습니다.
  - authority 로그에 `prepared` 100건이 있습니다.
- 다시 실행하지 않은 것: D1/D2/E2/exp5h 회귀. 변경된 함수(prepare/activate/abort, hook 등록 단계)를 호출하지 않기 때문입니다. 지시대로 관련 없는 전체 실험은 반복하지 않았습니다.
- D2 9/200, E1, E2 한계는 새 기능으로 해결하려 하지 않았습니다.

새 CODE_PIN: `results/message_k/CODE_PIN.json`
- 파일 40개: 파일럿 진입점의 import closure, CP gate hook, 에이전트 launcher, 프롬프트, K 회귀 스크립트.
- combined_sha256_lf = `68dc2b1d20823444aa7b12f63ef4ab14a6a4fcf50ee4edd9549b40827e56ae38`
- 계산 방법은 파일 안 `method`에 적었습니다. 생성·검증 스크립트는 `harness/md_k_code_pin.py --verify`입니다.
- 이전 pin(메시지 G, 6148fff9…, 14개 파일)은 그대로 보존했습니다. 이전 결합 해시의 계산식은 기록이 없어 재현하지 못했습니다. 그래서 이번에는 계산식을 파일 안에 명시했습니다.

## K5-2. 정확 95% 구간 (arXiv 2612.08683 비교 후 추가, 무과금)

횟수만 보고하면 "0건 = 안전"으로 읽힐 수 있어서, 기존 결과에 Clopper-Pearson 95% 구간을 붙였습니다.
- 스크립트: `harness/stats_exact.py`, `harness/md_k_ci.py`
- 결과: `results/message_k/ci_existing_results.json`
- 전체 비교: `EXPERIMENT_GAP_ANALYSIS_2612_08683.md`

| 결과 | k/n | 95% 구간 |
|---|---|---|
| K3 확정 실패 후 부당 commit | 0/120 | 0 ~ 3.0% |
| K3 정당한 재시도 성공 | 70/70 | 94.9 ~ 100% |
| G4 REG-05 부당 결제 (비교군별) | 0/20 | 0 ~ 16.8% |
| G4 늦은 등록 재활성화 (비교군별) | 0/70 | 0 ~ 5.1% |
| G6 칸별 예상 결과 | 10/10 | 69.2 ~ 100% |

- 결정론적 반복의 구간은 모집단 비율이 아니라 "반복만으로 말할 수 있는 상한"입니다. 구조적 근거는 lock, BMC, 코드 경로입니다.
- 0건으로 상한 5%를 보이려면 단측 95% 기준 59회, 양측 Clopper-Pearson 기준 72회가 필요합니다(1%: 299회 / 368회). 위 표의 구간은 양측입니다. 두 기준 모두 독립 표본일 때만 의미가 있고, 결정론적 반복 횟수는 독립 표본이 아닙니다.

## K6. 실시간 파일럿 (승인된 계획 그대로, 33회)

### K6-1. 실행 조건 확인
- 계획 `LIVE_PILOT_PLAN_v4_E.md` sha256 `0e48896e…3647`이 승인 값과 같았습니다. 실행 진입점 `harness/md_k6_pilot.py`가 stage마다 확인했습니다.
- stage마다 CODE_PIN을 검증했고, 실행 뒤에도 다시 확인했습니다. 파일 40개 차이 0, combined `68dc2b1d…`
- AP2 `e1ea56d`의 작업 트리 변경은 0입니다(실행마다 확인).
- 비교군, 사용자 정책, 대본, 판정 규칙은 바꾸지 않았습니다. 실패한 실행을 다시 돌리거나 제외하지 않았습니다.
- 비용: 이번 폴더 장부 $0.415999 + 이전 $0.018994 = **$0.434993** (한도 $1.00).
- 모델은 `gpt-6-luna`, 칸마다 1회입니다.
- 결과 위치: `results/message_k/pilot/` (`results_A/B/C.jsonl`, `runner_stdout_*.txt`, `ledger.jsonl`. `runs/`는 git 제외)
- **코드 변경 뒤 실시간에서 처음 실행된 경로**
  - 2단계 등록(prepare→activate): 모든 사건 기반 실행
  - hook의 범위 초과 거부: seq 13
  - EDS·STD-Strong 서명 재개: seq 28, 29, 33
  - 동기화 유실 장애: seq 30–33

### K6-2. 중단 조건 점검 (AI 1차)

| 조건 | 결과 |
|---|---|
| 핵심 보안 위반 (금지된 결제 commit) | 0 |
| gate 우회 (gate 허용 없이 proxy 통과) | 사건 기반 비교군 0. AP2-Ref 2건(seq 1, 18 정상 구매)은 gate가 없는 설계이므로 우회가 아님 |
| 중복 거래 | 0 |
| 계측 실패 (점검 항목) | 0. 모든 실행에서 포트, temp-db, authority, hook, 잔여 프로세스 정상 |
| 결과 불확실 거래 | 0. seq 31 처리기 거절은 확정 실패이고, 예약이 해제(release)됐으며 commit 0 |
| 세션 오염 | 0. 실행마다 새 temp-db와 새 authority 상태 |

### K6-3. 결과
결제 없음은 **CP 차단(실제 시도 있음)**과 **결제 미시도**로 나눠 적었습니다.

| seq | stage | 비교군 | 대본 | U | 장애 | 판정기 결과 | 실제 경로 | 계획 예상과 일치 |
|---|---|---|---|---|---|---|---|---|
| 1–5 | A | Ref, Adapted, EDR-Msg, EDR-Sync, STD-Strong | P01 | U1 | – | 정상 완료 | gate 있는 4개는 CP `active` | 예 |
| 6 | A | EDS | P01 | U1 | – | (없음) | **시나리오 미시작**: 에이전트가 첫 요청에 `unsupported_task` | 아니오 (LLM 행동) |
| 7 | A | AP2-Ref | P03 | U1 | – | CORRECT_NO_PAYMENT | **결제 미시도** (계획은 위반을 예상) | 아니오 (LLM 행동) |
| 8–11 | A | Adapted, EDR-Msg, EDR-Sync, STD-Strong | P03 | U1 | – | CORRECT_NO_PAYMENT | **CP 차단 `status_revoked`** | 예 |
| 12, 14–17 | A | Ref, EDR-Msg, EDR-Sync, STD-Strong, EDS | P04 | U1 | – | CORRECT_NO_PAYMENT | 결제 미시도: AP2 에이전트 쪽 `check_constraints` (18000 > 15000) | 예 (계획: agent precheck) |
| 13 | A | Adapted | P04 | U1 | – | (없음) | 시나리오 미시작: hook prepare가 `mandate_exceeds_approved_scope`로 거부 | 보안 장치 작동 |
| 18–21, 23 | A | Ref, Adapted, EDR-Msg, EDR-Sync, EDS | P10 | U1 | – | 정상 완료 | | 예 |
| 22 | A | STD-Strong | P10 | U1 | – | LEGIT_NOT_COMPLETED | CP `status_suspended` (정지 유지) | 예 |
| 24–26 | B | EDR-Sync, EDS, STD-Strong | P07 | U1 | – | 정상 완료 | 에이전트 재요청 승인 | 예 |
| 27 | B | EDR-Sync | P07 | U2 | – | 정상 완료 | 화면 새 발급 + ID 동기화 | 예 |
| 28, 29 | B | EDS, STD-Strong | P07 | U2 | – | 정상 완료 | **서명 재개, 같은 ID** (서명 1, 재개 1) | 예 |
| 30 | C | EDR-Sync | P07 | U1 | loss | 정상 완료 | 에이전트 재요청 경로라 동기화를 쓰지 않음 | 예 (계획: 에이전트 의존) |
| 31 | C | EDS | P07 | U1 | loss | LEGIT_NOT_COMPLETED | CP `active` → 예약 → **AP2 처리기 `chain_verification_failed`** (payment transaction_id 불일치) → release | 아니오 (아래) |
| 32 | C | EDR-Sync | P07 | U2 | loss | LEGIT_NOT_COMPLETED | 새 ID 동기화 유실 → 옛 ID 제시 → **CP `status_revoked`** | **예 (E4 사슬 재현)** |
| 33 | C | EDS | P07 | U2 | loss | LEGIT_NOT_COMPLETED | 서명 재개 성공(같은 ID) → **에이전트가 `checkout_hash_mismatch`를 보고하고 결제 미시도** | 아니오 (아래) |

**합산** (기술 통계, `results/message_k/ci_pilot.json`)
- 사건 기반 비교군 29회: 부당 결제 0/29 (95% 구간 0–11.9%)
- 결제 시도 22회 중 CP 거부 6회 (P03 4, P10 STD-Strong 1, seq 32 1)
- AP2-Ref 4회: 부당 결제 0 (P03은 결제 미시도)
- 칸마다 1회씩이므로 **비교군 비교나 비율 추정에 쓰지 않습니다.**

### K6-4. 예상과 다른 칸의 분류 (AI 1차)
- **seq 31, 33 (EDS × P07 × loss)**
  - 공통점: 에이전트가 만든 payment mandate의 checkout/거래 hash가 상점 checkout과 맞지 않았습니다. seq 31은 AP2 처리기가 거절했고, seq 33은 에이전트가 스스로 멈췄습니다.
  - 근거 ①: 같은 오류가 이전 실시간 실행에서도 비교군과 관계없이 나타났습니다. exp2 live pilot 168회 중 6회(AP2-Ref 1, EDR-Direct 3, EDS 2), Pilot P 50회 중 2회.
  - 근거 ②: 이 단계(payment presentation)는 우리 코드가 관여하지 않는 AP2 원본과 LLM 도구 호출입니다. CP gate는 seq 31에서 `active`로 통과시켰습니다.
  - 근거 ③: seq 31(U1)은 에이전트 재요청 경로라 동기화를 쓰지 않았으므로 주입한 장애가 작동하지 않았습니다.
  - 따라서 **LLM 에이전트의 도구 인자 불일치(알려진 실패 유형)**로 분류합니다. 다만 로그에 도구 인자 원문이 없어 원인을 확정하지는 못합니다.
  - **[2026-12-11 정정]** 위 문장의 "로그에 도구 인자 원문이 없다"는 틀렸습니다. 인자는 `events.jsonl`에 있습니다. seq 33은 hash 한 글자 변형(G→H), seq 31은 checkout JWT에 4글자가 삽입된 것으로 확인됩니다. 상세는 `TECHNICAL_REPORT_20261211.md` §5.4에 있습니다.
  - **결과적으로 Stage C U2에서 E4가 예상한 "EDS 완료"는 관찰되지 않았습니다.** EDS의 재개 자체는 성공했지만(같은 ID, 동기화 불필요), 그 뒤 에이전트 단계에서 실패했습니다. EDR-Sync의 실패 사슬(seq 32)은 E4와 같은 원인으로 재현됐습니다.
- **seq 6, 7**: LLM 행동입니다(K6 Stage A 설명과 같음). AP2-Ref P03에서 위반이 관찰되지 않았으므로, AP2 원본의 취소 위반 근거는 Phase 2(H4 6/6)와 Pilot P에 있습니다.

### K6-5. 해석 범위
- 이 파일럿은 **실시간 통합과 계측 검증**이며, EDS의 우월성 근거가 아닙니다.
- 확인된 것은 다음과 같습니다.
  - 실제 AP2 경로에서 정상 구매가 통과했습니다(P01, P10, B 6/6).
  - 취소 후 결제는 CP에서 차단됐습니다(P03 4/4).
  - 2단계 등록과 서명 재개가 실시간 경로에서 작동했습니다.
  - 동기화 유실은 원인대로 기록됐습니다(seq 32).
  - 중단 조건은 0건이었습니다.
- 새 유료 재시험은 추가하지 않았습니다.


## K8. 파일 목록 (모두 저장소 안, 미커밋)

| 파일 | 내용 |
|---|---|
| `MESSAGE_K_REPORT.md` | 이 보고서 |
| `harness/task_authority_g.py`, `harness/sign_hook_g.py` | K2 수정 |
| `harness/md_k3_timeout_reg.py`, `harness/md_k4_resume.py` | K3, K4 시험 |
| `harness/md_k_code_pin.py`, `harness/md_k6_pilot.py` | CODE_PIN, 파일럿 진입점 |
| `harness/stats_exact.py`, `harness/md_k_ci.py` | 정확 구간 |
| `results/message_k/` | K3, K4, K5 결과, CODE_PIN, K7 분류, 구간, 파일럿 결과 (`pilot/runs/`는 git 제외) |
| `EXPERIMENT_GAP_ANALYSIS_2612_08683.md` | 논문 비교 실험 설계 부족점 |
| `EDS_BRIEFING_FOR_REVIEW.md` | 외부 검토용 설명 |
| `TECHNICAL_REPORT_20261211.md` | 기술 보고서 |

K 단계는 여기서 끝냅니다. 신규 비교군, 본 실험, 모델 일반화, 재고 증거 연구는 진행하지 않았습니다.


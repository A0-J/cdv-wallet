# EDS·공통 보안 속성: 목표, 확립, 미검증, 한계 (메시지 J, AI 1차)

작성 2026-12-10. 기존 결과를 지우거나 성공으로 다시 분류하지 않습니다. D2 9/200, E1, E2를 그대로 보존합니다.

## 1. 보장 지점의 구분

| 지점 | 형식 | 판정 |
|---|---|---|
| 등록 시점 | Register(M, t_g) ⇒ 승인이 pending이고, 세대가 현재 세대이며, 작업 상태가 approved이고, 범위가 승인 안 | **확립** (G4 REG-01~12, G5 BMC) |
| 토큰 발급 시점 | Token(M, t_k) ⇒ max_age 이내의 상태에서 active | **확립 (제한된 신선도)**. D1 F2, 재시험 `status_revoked` |
| 예약 시점 | Reserve(T, t_r) ⇒ Authorized(T, t_r): active이고, CP가 승인한 버전과 같고, 미소비 | **확립**. D2-D에서 폐기 후 예약 0/200 |
| 확정 시점 | Commit(T, t_c) ⇒ Authorized(T, t_c) | **확립 안 됨.** D2-D에서 예약 후 폐기된 9/200이 commit됨. 예약 → 처리기 commit 창이 남음 |

예약 시점의 보장을 확정 시점의 보장으로 확대 해석하지 않습니다. 현재 설계의 선형화 지점은 예약(`r3n_v2.reserve`)입니다. 예약 뒤에 온 폐기는 그 결제보다 뒤에 일어난 것으로 정렬됩니다.

## 2. 목표 속성 (Target)

- T1. 취소·변경 이후 승인된 범위 밖의 결제 확정 없음
- T2. 종료 상태 불가역
- T3. 사용자가 서명한 요청만 재개, 그리고 현재 의도 안에서만
- T4. one_time mandate는 commit 최대 1회
- T5. 상태 확인 불가 시 거부 (fail-closed)
- T6. 정상 거래 가용성 유지

## 3. 확립된 속성 (Established)

| 속성 | 근거 | 범위 |
|---|---|---|
| 종료 상태 불가역, active는 작업당 최대 1개 | exp5 T1·T7, exp5h, D3, G5 BMC (위반 0) | 상태 기계 (모델 검사 + 실행) |
| 취소 후 늦은 등록 거부 | G4 REG-05 PASS (EDS·EDR-Sync 각 20회), G5 | 메시지 G 이후 |
| 재개 요청 결속 (epoch, nonce, 서명) | exp5d R1·R2 0/100, exp5 T3 | 결정적 |
| 범위 재검사 | exp5d (검사 없으면 위반 4/12, 있으면 0) | 결정적 |
| 예약 시점 권한 확인 + consume-once | D2 A·C, D5 R3 | 실제 AP2 경로 |
| 등록 전 사본 사용 거부 (`status_unknown`) | G4 REG-02 | 실제 AP2 경로 |
| 실시간 취소 후 결제 시도 거부 | 재시험 1회 (`status_revoked`) | **제한적** (1회) |

## 4. 미검증 속성 (Unverified)

- Adapted와 EDR-Msg의 실시간 경로 (나머지 33회 범위)
- hook 거부를 받은 LLM의 행동
- 반복 오경보의 가용성 비용
- 파서 오류율이 재개 판단에 미치는 영향
- 재개 시 수량·품목 검사 (의도 모델에 없음)
- 재개 nonce·epoch의 재시작 후 유지
- 누적 지출 한도 (recurring)
- VA-Stable, UCON-Strong, AA-Intersection 대비 결과

## 5. 확인된 한계 (Known Limitation, 보존)

| 한계 | 근거 | 상태 |
|---|---|---|
| 예약 → 처리기 commit 창: 예약 후 폐기된 거래 확정 | D2-D 9/200, D5 R3f 구성상 20/20 | 남음 (AP2 처리기 미수정) |
| proxy 장애: 영구 예약(C2·C3), 원장과 실제 결제 불일치(C3), 재시작 후 정상 재시도 실패(C4·C5) | E1 (600회) | 남음 (수정 안 함) |
| 오래된 상태 수락: 재시작한 gate가 max_age 이내 stale replica 수락(100/100), authority 상태 유실 후 새 gate 수락(100/100) | E2-1, E2-3 | 남음. 보장은 bounded freshness |
| AP2 원 함수가 반환 전에 서명된 mandate를 INFO 로그에 남김 | 메시지 G, 재시험 로그 1줄 | 남음 (AP2 미수정) |
| 등록 타임아웃 시 고아 active mandate | H2 오프라인 시험 (`results/message_h2/hook_audit.json`) | **새로 발견, 미수정** (연구자 판단) |
| authority 재시작 시 작업 승인 상태 소실 (이후 등록은 거부되므로 fail-closed) | 메시지 G | 남음 |
| 감지기가 놓친 변경은 `change_event`도 발동하지 않음 | `v4_core.on_utterance` | 감지기 D1의 한계 |
| 상태 서비스 서명 키 탈취, 사용자 기기 탈취 | `SECURITY_PROPERTIES_v2.md` §4 | 범위 밖 |

## 6. EDS 고유 속성과 공통 속성

- 위 확립 속성 중 **EDS에만 해당하는 것**은 재개 요청 결속과 범위 재검사(§3의 3~4번째 행)뿐입니다.
- 이 둘도 같은 조건을 갖춘 SR-Status(강)에서 같은 결과를 냈습니다(exp5d).
- 나머지 속성은 모든 사건 기반 비교군에 공통입니다.

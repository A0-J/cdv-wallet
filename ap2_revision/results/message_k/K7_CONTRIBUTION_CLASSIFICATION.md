# K7. 현재 결과 분류 (AI 1차, 연구자 검토 필요)

작성 2026-12-11. 논문 문장이 아니라 분류표입니다.

## 규칙

- 기존 결과는 다시 분류하지 않고 출처를 그대로 적습니다.
- UCON, Macaroons, CAEP 등 원문을 다시 확인하지 않은 선행연구는 **미검증**으로 표시합니다.
- 기존 기술 대비 새로운 학술적 기여가 확인됐다고 주장하지 않습니다.

## 1. AP2 원본 참조 구현에서 확인된 문제 (AP2 e1ea56d, 수정 없음)

| 문제 | 근거 | 상태 |
|---|---|---|
| 서명 후 사용자가 의도를 바꾸거나 취소해도 mandate 단위로 폐기하거나 상태를 확인하는 경로가 없음. 토큰 단위 `revoke_payment_credential`과 `used` 플래그는 있음 | `AP2_ROOT_CAUSE_ANALYSIS.md` | 확인됨 (코드와 로그) |
| consent 프롬프트가 취소 발화를 `unsupported_task`로 보냄. 이후 이전 mandate로 결제를 시도함 | `AP2_ROOT_CAUSE_ANALYSIS.md` ③; 첫 재시험(`results/message_h/first_retest`)에서 취소 후 결제 시도 관찰 | 확인됨 (실시간 1회 + 파일럿 P) |
| processor가 토큰을 소비하지 않아 재시도하면 중복 영수증이 생김 | D5 (`MESSAGE_D_REPORT.md`) | 확인됨 (결정론적 재현) |
| 서명 함수가 SD-JWT 원문을 반환 전에 파일과 INFO 로그에 남김 | `MESSAGE_G_REPORT.md` | 확인됨 (코드) |
| 에이전트가 거의 매 턴 mandate 요청을 다시 냄 ("Thanks!"에도) | 파일럿 P | 관찰됨 (LLM 행동, 1개 모델) |

## 2. 제안 시스템 통합 과정에서 발견된 결함 (우리 코드)

| 결함 | 발견 | 조치 | 결과 |
|---|---|---|---|
| R3a+ 서명 스냅샷이 max_age 안에서 오래된 `active` 응답의 재전송을 수락함 | exp5 | R3n-F2 (nonce, session, `state_as_of`, 버전) | D1 PASS |
| R3n 전역 seq 비후퇴 검사가 20개 동시 검사에서 10.5%를 잘못 거부함 | exp5g/h | F2로 교체 (mandate별 버전) | D1 PASS |
| consume-once 없음: 동시 결제 20회 중 19회 통과 | exp5i F1 (`results/exp5i_faults/RESULTS.json`; 이전 판의 exp5h는 오기) | SettlementProxyV2 예약 + 버전 결속 + 1회 소비 | D2 PASS (단, 9/200 잔여: 4절) |
| REG-05: 취소 이전에 승인되고 취소 이후에 등록된 mandate가 `active`가 되어 결제됨 | F (20/20 FAIL) | G: 작업 승인 세대, 취소/변경 tombstone, 서명 hook | G4 REG-01~12 PASS. K5 재검증 PASS |
| 등록 타임아웃 고아: 클라이언트는 포기했으나 서버가 등록을 완료해 `active`이고 승인은 `used`로 남음 | H2-1 | **K2: 준비/활성화 분리 + abort tombstone + 상태 조회 + 미전달 abort 재전송** | K3: 확정 실패 후 부당 실행 0건. 불확실 상태 잔여는 4절 |
| 하네스: 사전 재고 버그, CP hook이 에이전트 환경에 없음 | 첫 실시간 실행, E | E/G 하네스 수정 | 재시험 PASS |

## 3. 기존 인가 기술로 해결 가능한 문제 (AI 1차 대응 관계)

| 문제 | 해당 기존 기술 (미검증 표시 포함) | 이 연구에서 쓴 형태 |
|---|---|---|
| mandate 상태 확인 없음 | 상태 목록(W3C Bitstring Status List `suspension`/`revocation`), RFC 7662 introspection, X.509 certificateHold, CAEP (원문 재확인 안 함 → 미검증) | 상태 authority + CP gate |
| 오래된 상태 응답의 재전송 | nonce 결속 신선도 (OCSP nonce 계열, 미검증) | R3n-F2 |
| 중복 결제 | idempotency key, 1회 소비 원장 | 예약 + consume-once |
| 취소와 늦은 등록의 경합 | tombstone, 세대(epoch/generation) 비교, 단일 임계 구역 | TaskAuthority |
| 등록 결과 불확실 | 2단계 등록(prepare/commit), idempotent 재시도, 결과 조회, 시간 제한 | K2 (분산 원자성은 아님) |
| 정지 후 조건부 재개 정책 | UCON_ABC의 mutable attribute와 ongoing authorization (미검증) | EDS 재개 조건 (J 분석: 표현 가능, 반증됨) |
| 범위 축소 위임 | Macaroons caveat (미검증) | AA-Intersection 검토만 (구현 안 함) |

## 4. 기존 기술 적용 이후에도 남는 보안·운영상 한계

| 한계 | 근거 | 비고 |
|---|---|---|
| 예약 → processor commit 창: 예약 후 폐기된 거래가 확정됨 | D2-D 9/200 | AP2 processor를 수정하지 않는 한 남음. 확정 시점 권한 보장 아님 |
| proxy 장애 후 영구 예약, 원장-영수증 불일치, 재시작 후 재시도 403 | E1 (C2, C3 각 100/100 영구 예약; C3 원장 불일치 100건) | 예약 만료와 reconciliation 없음 |
| 신선도는 bounded freshness뿐. 재시작한 gate가 max_age 안의 오래된 replica를 수락함 | E2 (100/100) | 버전 기억이 영속화되지 않음 |
| **등록 결과 불확실 잔여**: activate가 적용된 뒤 activate 응답, 상태 조회, abort가 모두 유실되면 hook은 거부하지만 mandate는 `active`로 남음 | K3 K04c 10/10: 다음 hook 호출 전 로그 사본으로 CP 통과와 commit 10/10. 다음 호출에서 abort 재전송 후 0/10 | AP2 INFO 로그 접근이 필요한 위협 모델. 에이전트는 ID를 받지 못함 |
| 준비 상태(prepared)는 TTL(30 s) 안에서, 사본을 가진 자가 승인 대기 중에 activate할 수 있음 | K2 설계 검토 (시험은 TTL 경과 후 거부만 확인) | 에이전트가 대기 중 승인에 새 mandate를 등록하는 것과 같은 권한 범위. 우회 등급 |
| authority 상태(승인, tombstone, prepared, nonce, epoch)는 메모리에만 있음 | 코드 | 재시작 후 복구 없음 |
| 의도 모델은 {size(variant), cap, active}뿐. 수량·제품 변경을 표현하지 못함 | K4 RES-QTY/RES-ITEM API 수준 V1 위반 3건 | 구성된 경로(qty=1, 크기당 단일 SKU)에서는 등록 단계에서 차단됨 |
| 재개 요청은 작업 세대에 결속되지 않음 | K4 RES-GEN: 오경보 뒤 늦은 재개 수락 (V2) | 현재 의도에 포함될 때만 수락되므로 KEEP 규칙과 같음. V1 위반 0 |
| 감지기 누락과 오경보 비용 | exp5g, G6 | 오경보 시 사용자 서명 증가 EDR-Sync/EDS +8, STD-Strong +14 (시뮬레이터) |
| SD-JWT 원문의 INFO 로그 노출 | G | AP2 원본 동작. hook은 파일만 지울 수 있음 |

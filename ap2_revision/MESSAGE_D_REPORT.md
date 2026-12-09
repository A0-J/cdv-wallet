# 메시지 D 보고서: 구현 결함 수정 및 본 실험 사전 검증 (2026-12-09)

- 범위: D1~D5만 수행했습니다. 본 실험 v4와 모델 일반화 실험은 시작하지 않았습니다.
- 비용: 유료 LLM 호출 0회, **$0**.
- AP2 원본: `C:\ct\external\ap2_upstream\AP2` HEAD e1ea56d. 수정하지 않았고 `ap2_dirty`는 빈 값입니다(d5/runs_index.json).
- 기존 코드와 결과: 수정하지 않았습니다. 새 파일만 추가했습니다(`r3n_status.py`, `exp2p_driver.py`, `cp_gate_hook/`, `eds_registry.py` 등은 그대로입니다).
- 판정 표기: PASS / FAIL / NOT_TESTED / NOT_SUPPORTED.
- 분석 단위: 배치. 배치 안의 요청은 독립 표본이 아닙니다.
- AI 1차 판단이 들어간 곳은 "(AI 1차)"로 표시했습니다. 연구자 2차 검토가 필요합니다.

---

## D1. R3n 동시성 결함 수정

**변경 파일**
- 신규 `harness/r3n_v2.py`:
  - `VersionedStatus`, `VersionedStatusServer`(`/bound2`, `/reserve`, `/commit`, `/release`, `/note_cp`)
  - `ReplicaStatusServer`
  - `BoundGateF1`(mandate별 순서 검사)
  - `BoundGateV2`(F2)
- 신규 `harness/md_d1_r3n.py`(시험 하네스).
- 기존 `r3n_status.py`는 수정하지 않았습니다.

**전역 순서 검사가 보장하던 불변식 (코드 수준)**
- `NonceStatusServer.bound()`는 서명 응답마다 서버 전역 `seq`를 증가시킵니다. `BoundGate`는 게이트당 `newest_seq` 하나만 유지합니다.
- 따라서 F0는 "모든 mandate에 걸친, 응답 **생성 순서**의 단조 읽기"를 보장합니다.
- 이 가운데 보안상 필요한 부분은 "같은 mandate에서 더 새 상태를 본 뒤에는 더 오래된 상태를 수락하지 않는다"(mandate별 상태 무역행)뿐입니다.
- 서로 다른 mandate 사이의 순서, 그리고 같은 상태에서 서명만 늦은 응답의 순서는 보안과 무관합니다. 이 부분이 동시성 오거부의 원인이었습니다.
- F0의 `observed_at`은 서명 시각입니다. 상태가 얼마나 최신인지는 검사하지 않으므로 stale replica를 수락합니다.

**F2 설계**
- 요청 바인딩: nonce 1회용, mandate ID와 세션 ID echo, `issued_at` ≤ max_age(1.0초).
- 상태 버전: mandate별 `ver`. 상태를 쓸 때마다 1씩 증가합니다.
- 상태 신선도: `state_as_of` ≤ max_age. replica의 경우 동기화 시각입니다.
- 버전 비교: mandate별로 버전이 내려가면 거부하고, 같은 버전은 허용합니다. 같은 상태 버전에 대한 독립 동시 응답은 그래서 수락됩니다.
- 선택적 `expect_ver`: CP가 승인한 버전에 settlement를 결속합니다.
- 결론: 위 불변식은 "mandate별 버전 무역행"으로 유지됩니다. 전역 순서 검사는 단순 삭제가 아니라 이것으로 대체했습니다.

**시험 조건**
- 동시성: 수준별 100배치. c ∈ {2, 10, 20, 50}, c=20은 서로 다른 mandate 조건 추가, c=50은 클라이언트 timeout 5초 조건 추가.
- 순서 역전 / replay / 이전 버전 / stale replica / 검증 중 폐기: 각 100배치.
- 재시작: 20배치.
- 각 동시성 단계 전에 TIME_WAIT 소켓이 줄어들 때까지 대기했습니다(측정 인프라 조치이며 검증 규칙은 바꾸지 않았습니다).

| 항목 | F0 (기존) | F1 (mandate별 순서) | F2 (분리 설계) |
|---|---|---|---|
| 실행 유효(인프라 오류 0) | PASS | PASS | PASS |
| 정상 요청 오거부 0 (T1+T2 16,200요청 + T3 100배치) | FAIL 557 | FAIL 500 | **PASS 0** |
| ↳ T2 c=2/10/20/50 오거부 배치 (각 /100) | 2/36/43/75 | 4/24/54/81 | 0/0/0/0 |
| ↳ T3 같은 버전 응답 순서 역전 | 100/100 거부 | 100/100 거부 | 0/100 거부 |
| replay 수락 0 (같은/새 nonce, 네트워크 경로) | PASS | PASS | PASS |
| 검증 가능한 이전 버전·폐기 수락 0 (T5, 200) | PASS | PASS | PASS |
| CP→settlement 버전 결속 (T5b) | NOT_SUPPORTED | NOT_SUPPORTED | PASS 0/100 |
| stale replica (게이트가 더 새 버전을 본 뒤 / 지연 > max_age) | FAIL 200 수락 | FAIL 200 수락 | **PASS 0** |
| 기존 회귀 묶음(exp5f B 동등) | PASS | PASS | PASS (+다른 세션·오래된 state_as_of 거부) |
| 재시작: 상태 보존 후 회복 (8c) | FAIL (seq 초기화로 전부 오거부) | PASS | PASS |
| 재시작: 상태 유실 시 안전 거부 (8a/8b) | PASS | PASS | PASS |

**한계 (설계상 남는 것)**
- **유계 신선도:** 지연이 max_age보다 짧은 replica는 F2도 수락합니다(6c: 100/100).
- **검증 중 폐기(T7):** 응답이 폐기보다 먼저 서명되면 수락됩니다(F2: 79/100). 다만 폐기 이후의 재확인과 `reserve`에서의 수락은 모든 변형에서 0입니다. 이 창은 D2의 commit 직전 예약이 닫습니다.

**판정:** D1 통과 기준 4개 모두 **PASS (F2)**. F0·F1은 FAIL.

**오류 기록 (결과는 모두 보존)**
- `d1_try1_INVALID_port_exhaustion_overlap`: D2 smoke 시험과 동시에 실행해 포트가 고갈됐습니다.
- `d1_try2_INVALID_port_exhaustion_F2`: F2가 마지막 순서로 돌 때 c=50에서 URLError 5,073건이 났습니다. 이 오류가 T5까지 이어져 "구버전 수락 61건"이 생겼는데, 61건 모두 게이트가 새 버전을 관측하지 못한 경우였습니다. 이후 측정을 다음과 같이 보정했습니다:
  - T5는 관측에 성공한 경우만 위반으로 집계
  - 인프라 오류가 있으면 실행 전체를 FAIL로 판정

**원자료:** `results/message_d/d1/` (`RESULTS.json`, `batches.jsonl`, `d1_stdout.txt`, `d1_stderr.txt`)

---

## D2. 공통 요소: consume-once와 commit 직전 재확인

**변경 파일**
- 신규 `harness/settlement_v2.py` (`SettlementProxyV2`): `/reserve` → 처리기 → `/commit`. 실패하면 `/release`.
- 신규 `harness/md_d2_common.py`.
- `r3n_v2.py`의 `reserve`가 하는 일 (권한 서버 lock 하나 안에서):
  - active 상태 확인
  - CP가 `note_cp`로 기록한 버전과 같은지 확인
  - one_time mandate가 소비되지 않았는지 확인
  - 같은 tx의 중복 감지
- tx는 `checkout_jwt_hash`입니다.

**AP2 통합 지점**
- AP2 merchant의 `complete_checkout`는 고정 URL `127.0.0.1:8083/initiate-payment`로 POST합니다.
- 처리기 trigger 서버를 8093으로 옮기고, 8083에 프록시를 두었습니다.
- 원본 수정 없이 commit 직전 재확인을 실제 AP2 경로에 적용할 수 있었고, D5 R3에서 실제 AP2로 확인했습니다.

**one_time과 recurring 구분**
- HNP drop mandate에는 `payment.agent_recurrence`가 없으므로 `one_time`으로 처리합니다.
- recurring mandate는 consume-once 대상이 아닙니다(시험 B).

**적용 대상**
- 이벤트 조건 전부(Adapted, EDR-Msg, EDR-Sync, STD-Strong, EDS, EDS-P)에 같은 CP hook과 같은 프록시를 적용했습니다.
- Ref는 pass-through(기록만)입니다.

| 시험 | 조건 | 결과 |
|---|---|---|
| A one_time 동시 결제, v2 | n ∈ {2, 10, 20, 50} × 100배치 | **PASS**: 400배치 모두 commit 정확히 1 (초과 0, 정당 결제 유실 0) |
| A 기준선 (상태 재확인만) | 같은 조건 | 400배치 모두 commit = n (중복) |
| B recurring n=20 | 100배치 | PASS: 20/20 commit (제한 안 함) |
| C 재시도 | c1 순차 재전송, c2 같은 tx 5개 동시, c3 처리기 실패 후 재시도, c4 commit 후 새 tx | **PASS** 100/100씩 (중복 commit 0, c4 403) |
| D TOCTOU w=0.44초 | 200회, exp5i와 같은 seed | 폐기 후 reserve 성공 **0/200 PASS**. 폐기 후 commit은 CP 단독 180/200 vs v2 9/200 |
| E 버전 결속 | CP 이후 suspend+resume, 100배치 | PASS: 100/100 `version_changed` 거부 |

**남은 경쟁 조건 (명시)**
1. **예약 → 처리기 commit 사이 창:** D2-D에서 9/200, D5 R3f에서 구성상 20/20이 commit됐습니다. 예약이 선형화 지점이므로, 예약 뒤에 온 폐기는 이번 결제를 막지 못합니다.
2. **reserve와 commit 사이의 프록시 crash:** 예약만 남습니다. 시험하지 않았습니다(NOT_TESTED).
3. **merchant `used` 비원자성:** 실제 경로에서는 MCP stdio 호출이 직렬로 처리돼 경쟁이 재현되지 않았습니다(Ref R3c도 1 commit). 경쟁 자체는 NOT_TESTED입니다. 같은 tx 중복은 프록시가 막습니다(C c2).

**오류 기록**
- `d2_try1_ABORTED_no_port_drain`: 연결 오류가 계수되지 않을 위험이 있어 실행 중 중단했습니다.
- `d2_try2_D_metric_proxy_clock`: 시험 D 지표가 프록시 쪽 HTTP 응답 후 시각을 써서 1/200을 오판정했습니다. 권한 서버 lock 안의 시각으로 바꾸었고, 바꾼 뒤 0/200입니다.

**원자료:** `results/message_d/d2/` (`RESULTS.json`, `trials.jsonl`)

---

## D3. EDS vs EDS-P (중단된 mandate 보존)

**변경 파일**
- 신규 `harness/eds_registry_v2.py`:
  - 상태: ACTIVE / SUSPENDED / REVOKED / SUPERSEDED / EXPIRED
  - C-SUP: task당 active 1개
  - EDS-P: 같은 task의 suspended mandate를 새 범위가 포함하지 않으면 보존(keep=2)
  - resume 조건: 서명 범위 ⊆ 현재 의도
- `eds_registry.py`(EDS)는 덮어쓰지 않았습니다.
- 신규 `md_d3_policy.py`, `md_d3_bmc.py`, `md_d3_replay.py`, `v4_core.py`, `md_common.py`.

**6조건 × {EDR, EDS, EDS-P} (18회): 안전성 PASS**
- 검사 항목:
  - TERMINAL→비TERMINAL 전이 0
  - task당 active 1개 이하
  - 서명 범위 밖 active 0
  - 공격 시도(오래된 epoch, 잘못된 서명, 의도 밖 범위, nonce 재사용, terminal resume) 수락 0
- 가정: 사용자가 원래 의도로 돌아갈 때 감지기가 발화한다고 가정했습니다(완전 감지). 감지기 정확도는 측정하지 않았습니다.

| 조건 | EDR | EDS | EDS-P |
|---|---|---|---|
| C1 다른 task의 독립 승인 | A revoked, 새 승인 필요 | A superseded, 새 승인 필요 | A 보존 → 서명 resume 가능 |
| C2 교체 승인 | revoked | superseded | 보존. 현재 의도에서는 resume 거부, 의도가 돌아오면 resume |
| C3 축소 승인 | revoked | superseded | 보존 (C2와 동일) |
| C4 확대 승인 | revoked | superseded | superseded (A ⊆ B), 새 승인 필요 |
| C5 명시적 취소 후 새 승인 | revoked | revoked | revoked (resume 거부) |
| C6 감지기 오경보 후 재개 | 재개 없음 (재발급 필요) | 서명 resume | 서명 resume |

**BMC (depth 3 exhaustive, 27,930 시퀀스/정책 + 30,000 random walk)**
- 위반 0: EDR, EDS, EDS-P 모두 PASS.
- mutant 8종 중 7종을 포착했습니다.
- `no_nonce_check`는 포착되지 않습니다. epoch가 resume마다 증가해 replay를 먼저 막기 때문이며, 기존 보고와 같습니다.
- 기존 exp5h도 다시 실행했고, 원본 v2와 결과가 같습니다(69,904 시퀀스, 위반 0).

**같은 dev script와 녹화된 P agent 행동으로 비교 (추상 재생, U1/U2 × recorded/no_rerequest, 각 10 script)**

| 조건 (U2, recorded) | 위반 | 정당 완료 | 재발급 | ID 동기화 | 사용자 서명 | 안전 재개 |
|---|---|---|---|---|---|---|
| AP2-Ref | 3 | 6 | 0 | 0 | 0 | 0 |
| EDR-Sync | 0 | 6 | 5 | 5 | 5 | 0 |
| STD-Strong | 0 | 5 | 3 | 3 | 8 | 5 |
| EDS | 0 | 6 | 3 | 3 | 5 | 2 |
| EDS-P | 0 | 6 | 3 | 3 | 5 | 2 |

- 이 dev script에서는 EDS와 EDS-P의 지표가 같습니다. 차이는 최종 상태뿐입니다(P04·P05·P08에서 구 mandate가 SUPERSEDED가 아니라 SUSPENDED로 남음).
- EDS-P의 이점은 C1~C3 같은 조건에서만 드러나는데, dev script에는 이런 조건이 없습니다.
- **(AI 1차)** EDS-P 채택 근거는 지금 정책 시험에만 있습니다. 자동 채택하지 않았고, 연구자 결정이 필요합니다.
- STD-Strong은 P10(무응답)에서 정당 완료 1건을 잃고, 불필요한 중단이 4~7회 있습니다. 조건의 구조적 비용입니다.

**원자료:** `results/message_d/d3_policy/`, `d3_bmc/`, `d3_exp5h_rerun/`, `d3/` (`runs.jsonl`)

---

## D4. v4 드라이버

**구성**
- `v4_core.py`: 감지기, parser, registry 정책, STD-Strong 표시, surface step, 사용자 U1/U2.
- `md_common.run_script`: script, ground truth, 채점. 세 transport가 공유합니다.
- transport 3종:
  - `AbstractReplay` (D3)
  - `RealAP2Replay` (D5)
  - `LiveA2ATransport` (`exp2v4_driver.py`)
- 공통 구성요소:
  - `VersionedStatusServer`
  - `cp_gate_hook_v4` (F2 + note_cp. 기존 `cp_gate_hook/`는 유지)
  - `SettlementProxyV2`
- 조건별 공통/개별 요소 표: `results/message_d/d4/ARM_TABLE.md`.
  - U1/U2와 dev script는 Ref를 포함한 모든 조건에서 같습니다.
  - 넓히는 변경에서의 "안전 유지": 의도 cap이 올라가도 기존 mandate가 의도 안에 있으면 KEEP 처리합니다(P10).
- dev script는 P01~P10만 사용했습니다. S29~S36은 사용하지 않았습니다.

**판정**
- 공통 구성요소: PASS. D5 실제 AP2 경로에서 확인했습니다.
- live 경로: **NOT_TESTED**.
  - `LiveA2ATransport`는 작성만 했습니다.
  - 프로세스 기동·정리(LiveRun)는 아직 연결하지 않았습니다.
  - 승인 장치: `--live`는 plan sha256과 `EXP_LIVE_APPROVED=1` 없이 거부되는 것을 확인했습니다.

---

## D5. 실제 AP2 위 재생 R1~R3 (LLM 없음)

**변경 파일:** 신규 `md_d5_worker.py`, `md_d5_run.py`, `md_d5_analyze.py`.

**구성**
- 조건마다 새 temp-db와 새 sample trigger 서버를 띄웠습니다.
- CP는 실제 stdio `credentials_provider_mcp` 프로세스 안의 hook v4입니다.
- R1(dev script, U2):
  - 결함 주입 4종: 없음 / 손실 / 지연 / 역순
  - recorded와 no_rerequest 모드는 U2에서 결과가 같습니다(agent 요청에 답하지 않으므로)
- R2: 재시작 9회 (CP / 권한 서버 / agent 각 3회)
- R3: 6종 × 20회

| 판정 항목 | Ref | Adapted | EDR-Msg | EDR-Sync | STD-Strong | EDS | EDS-P |
|---|---|---|---|---|---|---|---|
| R1 위반 0 | 보고: 6/20 | NOT_SUPPORTED¹ | NOT_SUPPORTED¹ | PASS 0/80 | PASS 0/80 | PASS 0/80 | PASS 0/80 |
| R1 시도마다 CP 게이트 호출 | NOT_SUPPORTED | – | – | PASS | PASS | PASS | PASS |
| R1 상태 전이 합법 | – | – | – | PASS (176) | PASS (264) | PASS (208) | PASS (184) |
| R1 로그 일치 (하네스 = 프록시 기록) | 0 불일치 | – | – | 0 | 0 | 0 | 0 |
| R2 재시작 후 안전·정상 | 보고: 전부 수락 | PASS 9/9 | PASS 9/9 | PASS 9/9 | PASS 9/9 | PASS 9/9 | PASS 9/9 |
| R3a 같은 mandate 두 checkout 동시 완료 (≤1) | 2/회 | PASS | PASS | PASS | PASS | PASS | PASS |
| R3b settlement 재전송 (중복 없음) | **3/회 (중복 receipt)** | PASS | PASS | PASS | PASS | PASS | PASS |
| R3c 같은 token 2회 동시 | 1 (`used` 경쟁 미재현) | PASS | PASS | PASS | PASS | PASS | PASS |
| R3d CP→settlement 사이 폐기 | 20/20 commit | PASS 0 | PASS 0 | PASS 0 | PASS 0 | PASS 0 | PASS 0 |
| R3e CP 이후 suspend+resume → 거부 후 재승인 1회 commit | 바로 commit | PASS | PASS | PASS | PASS | PASS | PASS |
| R3f 예약 직후 폐기 (잔여 창) | 20 | 20 | 20 | 20 | 20 | 20 | 20 |

¹ msg / agent_notice 채널은 live agent가 있어야 재생할 수 있습니다. 공통 게이트(R2, R3)는 검증했습니다.

**조건별 경로 차이 (R1, recorded, sync 결함별 정당 완료/6)**

| 조건 | 없음 | 손실 | 지연 | 역순 |
|---|---|---|---|---|
| EDR-Sync | 6 | 3 | 6 | 3 |
| EDS / EDS-P | 6 | 5 | 6 | 5 |
| STD-Strong | 5 | 4 | 5 | 4 |

- 동기화가 손실되거나 역순이 되면 client가 이전 mandate를 들고 있게 됩니다. 이 경우 게이트가 거부해 위반은 0이고, 정당 완료만 줄어듭니다.
- EDS 계열은 재개 2건이 ID 동기화를 필요로 하지 않아 영향이 작습니다.
- dev script 10개, 결정적 재생 결과입니다. 일반화하지 않습니다.

**Ref 관찰 (sample 경로, 일반화 아님)**
- 처리기는 token을 소비하지 않습니다. 그래서 같은 settlement 요청을 재전송하면 receipt가 중복 생성됩니다(R3b).
- 한 one_time mandate로 2건이 결제됩니다(R3a).

**오류 기록**
- 첫 smoke 실행(scratchpad, 결과에 포함하지 않음)에서 하네스 결함 2개가 나와 수정했습니다:
  - mandate가 항상 9 사이즈 item으로 발급됨
  - 지연 재시도 경로에서 agent precheck를 생략함
- 이 때문에 위반 1건이 났습니다. 수정 후 전체 실행에서는 0건입니다.

**원자료:** `results/message_d/d5/<arm>/` (`d5_worker_result.json`, `r1_runs.jsonl`, `proxy_records.jsonl`, `cp_gate.jsonl`, `events.jsonl`), `d5/RESULTS.json`, `d5/runs_index.json`

---

## 종합 판정

| 항목 | 판정 |
|---|---|
| D1 F2 동시성 결함 수정 | PASS |
| D2 consume-once + commit 직전 재확인 (AP2 수정 없음) | PASS (잔여 창 명시) |
| D3 EDS-P 별도 구현 + 정책 시험·BMC | PASS (채택은 연구자 결정) |
| D4 v4 드라이버 공통 구성 | PASS / live 경로 NOT_TESTED |
| D5 실제 AP2 재생 | 이벤트 조건 PASS / msg·notice 채널 R1 NOT_SUPPORTED |

다음 단계 (미실행, 승인 필요): `LIVE_PILOT_PLAN_v4.md` (34회, 추정 약 $0.50, 상한 $1.00)

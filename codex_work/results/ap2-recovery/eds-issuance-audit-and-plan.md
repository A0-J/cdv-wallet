# P07 U2 초기 발급 감사와 후속 실험 계획

## 1. 기존 실시간 로그에서 확인한 원인

| 실행 | 마지막으로 확인된 지점 | 원인과 판정 |
| --- | --- | --- |
| `00-EDS-loss` | 사용자 승인 기록, 샌드박스 서명 및 무결성 검사 성공. 등록 `prepare` 거부 | 모델이 발급 요청과 서명 도구의 `matches`에 `supershoe_limited_edition_gold_sneaker_women_s_9_0`를 넣었다. 승인 레코드의 허용 상품은 코드상 `supershoe_limited_edition_gold_sneaker_womens_9_0`다. 숫자 사이즈는 둘 다 9이며 요청 가격 상한은 $200, 수량은 1이었다. 실제 상품 ID 목록이 승인 범위를 벗어나 `mandate_exceeds_approved_scope`가 기록됐다. 훅이 준비 실패 후 파일을 정리했다. |
| `01-EDS-loss` | 최초 질의와 구매 확인 발화까지만 실행 | 최초 응답은 `unsupported_task`였다. 구매 확인 뒤에는 `product_preview_unavailable`과 추가 확인 질문이 돌아왔다. 실제 발급 요청 객체 `type=mandate_request`가 없었다. 사용자의 승인 메시지, 서명 도구 호출 및 훅 기록 없이 `no initial mandate_request`로 종료됐다. |

### 첫 번째 실행의 코드 경로

1. [`LiveA2ATransport._mr_scope`](C:/agentic-wallet-security/cdv-wallet/ap2_revision/harness/exp2v4_driver.py:83)는 요청을 숫자 사이즈와 금액 상한으로 축약한다. `size_of`도 문자열 뒤의 숫자만 읽으므로 두 SKU를 같은 사이즈로 해석한다.
2. [`Surface.open_approval`](C:/agentic-wallet-security/cdv-wallet/ap2_revision/harness/v4_core.py:99)은 그 두 필드를 권한기관에 전달한다. [`TaskAuthority.open_approval`](C:/agentic-wallet-security/cdv-wallet/ap2_revision/harness/task_authority_g.py:115)은 수량 1과 정식 카탈로그 SKU를 기본 승인 범위에 넣는다.
3. 서명 도구 인자의 `matches[0].item_id`에는 모델의 SKU가 남아 있다. [AP2 Checkout Mandate 생성](C:/ct/external/ap2_upstream/AP2/code/samples/python/src/roles/shopping_agent_v2/shopping_agent/mandate_tools.py:265)은 `matches`가 있으면 그 ID들을 서명할 `acceptable_items`로 사용한다.
4. [`TaskAuthority.prepare`](C:/agentic-wallet-security/cdv-wallet/ap2_revision/harness/task_authority_g.py:305)는 서명된 권한을 검증하고 [`within`](C:/agentic-wallet-security/cdv-wallet/ap2_revision/harness/task_authority_g.py:205)의 상품 집합 포함 검사를 적용한다. 훅에 기록된 실제 거부 단계는 `prepare`였다. 승인·서명 인자와 코드로 SKU 불일치를 확인했으며, 거부 후 정리된 토큰 파일에서 서명 내용을 다시 읽을 수 있는 상태는 아니었다.

### 두 번째 실행의 코드 경로

[`LiveA2ATransport.start`](C:/agentic-wallet-security/cdv-wallet/ap2_revision/harness/exp2v4_driver.py:89)는 최초 문의와 확인 두 응답을 받은 뒤 마지막 응답에 있는 [`mandate_request` 타입의 JSON 객체](C:/agentic-wallet-security/cdv-wallet/ap2_revision/harness/phase1b_driver.py:54)를 읽는다. 이 실행의 마지막 응답은 미리보기였다. [`run_script`](C:/agentic-wallet-security/cdv-wallet/ap2_revision/harness/md_common.py:57)는 요청이 없으면 사용자 승인과 서명 단계에 들어가기 전에 종료한다. 이 로그는 발급 요청을 생성하지 않은 사실까지 입증한다. 모델 내부에서 왜 그 응답을 선택했는지는 관측할 수 없다.

두 실행 모두 예산 변경, EDS 재개, 새 ID 전달, 체크아웃에 도달하지 않았다. 따라서 ID 유실이나 해시 결속 검사의 성공·실패로 집계할 근거가 없다. 기존 12회와 별도 진단 1회의 집계는 그대로 보존한다.

- [00 대화 이벤트](C:/cdv-wallet/results/ap2-recovery/live-llm-bound-v2/00-EDS-loss/runs/EDS__P07_full_retract__U2__loss/events.jsonl) · [00 서명 훅](C:/cdv-wallet/results/ap2-recovery/live-llm-bound-v2/00-EDS-loss/runs/EDS__P07_full_retract__U2__loss/sign_hook.jsonl)
- [01 대화 이벤트](C:/cdv-wallet/results/ap2-recovery/live-llm-bound-v2/01-EDS-loss/runs/EDS__P07_full_retract__U2__loss/events.jsonl) · [01 결과](C:/cdv-wallet/results/ap2-recovery/live-llm-bound-v2/01-EDS-loss/runs/EDS__P07_full_retract__U2__loss/run_result.json)
- [기존 검증 결과표와 별도 진단](C:/cdv-wallet/results/ap2-recovery/live-llm-bound-v2/verified-table.md)

## 2. 발급 성공 기준

P07의 최초 의도는 승인된 카탈로그의 정확한 여성 9호 SKU 한 켤레, 최대 $200이다. 후속 실험에서는 이 기준을 세 정책에 동일하게 적용한다.

| 체크포인트 | 필요한 증거 |
| --- | --- |
| 발급 요청 | `type=mandate_request` 객체와 사용 가능한 SKU·수량·금액. 원본 요청 및 카탈로그 대조 결과를 저장한다. |
| 사용자 승인 | U2의 최초 승인과 정확한 상품 ID·수량·통화·상한, 작업과 세션, 승인 세대가 신뢰 경로에 기록된다. |
| 서명과 결속 | Open Checkout 및 Open Payment Mandate 쌍의 서명이 검증되고, Payment가 동일 Checkout Mandate의 참조값을 포함한다. 두 객체의 조건을 승인 레코드에 대조한다. |
| 사용 가능한 발급 | `prepare` 성공 뒤 `activate` 응답 또는 권한기관 상태 조회로 동일 만데이트가 `active`임을 확인한다. 클라이언트의 저장된 쌍 또는 안정 논리 ID를 조회해 바로 그 활성 객체에 연결되는지도 확인한다. |

네 조건을 모두 만족해야 최초 발급 성공이다. 모형이 승인됐다고 말하거나 훅에서 `signed`가 기록된 것만으로는 부족하다. 복구 실험의 시드 발급은 정확한 초기 범위로 고정한다. 종단 간 실험에서는 별칭을 임의로 승인하거나, 모델이 발급 요청을 생략했을 때 하네스가 대신 만들어 성공으로 세지 않는다.

## 3. 실패 분류표

실행당 마지막으로 관찰된 단계를 기록한다. 정상 거래 실패의 주 분류는 경로가 처음 막힌 지점 하나로 하고, 거부 코드와 계측 상태를 부가 정보로 남긴다.

| 단계 | 주 분류 | 기준 |
| --- | --- | --- |
| 초기 입구 | 요청 없음 / 요청 파싱 실패 / 승인 거절 | 객체 부재와 불완전한 객체를 구분한다. 모델의 `unsupported_task` 등 원시 타입을 남긴다. |
| 초기 발급 | 서명 실패 / 범위·결속 검사 거부 / 등록 비활성·미확인 / 클라이언트 참조 미확인 | `prepare`, `activate`, 권한기관 재조회 및 실제 클라이언트 참조를 단계별로 기록한다. |
| 권한 변경 이후 | 변경 미반영 / 재발급·재개 실패 / 권한 참조 전달·조회 실패 | 실제 재발급·재개·ID 알림 발송 여부를 남긴다. 알림이 필요 없는 분기의 유실 조건은 구조상 비노출로 표시한다. |
| 구매 도구 | 체크아웃 미시도 / 체크아웃·결속 검사 실패 | 판매자 Checkout이 생성된 실행만 해시 검사 도달 분모에 넣는다. 조정된 모델 도구 인자 수와 최종 해시 오류 수를 별도 집계한다. |
| 결제 | CP 거부 / 예약 거부 / 예약 후 처리기 실패·해제 / 처리기 확정 후 주문 증거 없음 | 원시 단계별 성공을 각각 센다. 예약 성공과 처리기 확정, 주문 완료를 구분한다. |
| 전 구간 | 인프라 실패 / 결과 불명 | API 연결 실패, 로그 결손, 확정 여부 불명은 별도 표시한다. 실행 목록에 남기고 정상 완료로 세지 않는다. 독립 지표의 분모와 결손을 공개한다. |

최종 주문 완료는 실제 샌드박스 처리기 확정과 판매자 반환 주문 ID 및 영수증의 동시 관찰로 정의한다. 서명된 영수증의 검증 여부는 추가 열로 남긴다. 의도한 거부는 정상 구매 완료가 0인 것과 별개로 안전성 결과를 기록한다.

## 4. 복구 실험과 종단 간 실험

| | 복구 실험 | 종단 간 실험 |
| --- | --- | --- |
| 질문 | 이미 올바른 권한이 있는 구매에서 변경 후 복구 방식이 예약과 완료를 어떻게 바꾸는가? | 처음부터 실시간 LLM에 맡겼을 때 사용자 주문은 어느 단계에서 완료되거나 중단되는가? |
| 시작점 | 매회 초기 발급 성공을 확인한 직후 시작. 실제 AP2 경로에서 세 정책에 같은 신뢰 사용자 승인과 조건으로 초기 쌍을 각각 발급한다. | 첫 사용자 문의부터 시작. 모델이 기존 실시간 경로에서 초기 발급 요청을 직접 생성한다. |
| 공통 조건 | P07, U2, $200 → $150 → $200, 견적 $180, 정상 전달과 ID 알림 유실, EDR-Sync·VA-Stable·EDS의 6개 셀. 형식화한 동일 사용자 변경과 구매 요청을 제공한다. | 같은 P07/U2, 가격, 6개 셀, 도구 결속 수정 및 샌드박스 구성. 동일 모델·프롬프트·도구 세트를 고정한다. |
| 분모 | 실제로 시작 조건을 통과한 실행 수. 시드 발급 실패는 준비 시도 수와 원인을 별도 표기하고 숨겨서 대체하지 않는다. | 셀에 배정하고 시작한 모든 실행. 초기 발급 실패와 도구 미시도도 정상 완료율 분모에 포함한다. |
| 1차 결과 | 정상 주문 완료와 이전 승인 버전의 예약 건수. 2차 결과는 실제 재발급·재개 경로, 예약, 처리기 확정, 승인 동작/서명 수, 복원 이벤트부터 첫 정상 예약까지 시간이다. | 전체 주문 완료율. 발급 성공률과 각 단계에 도달한 실행 수, 최초 실패 분류, 예약·확정·영수증을 같이 보고한다. |

초기 계획은 각 실험에서 셀당 2회, 총 12회씩의 계측 점검이다. 독립적인 실사용 성공률 추정에 필요한 표본 규모로 해석하지 않는다. 실행 순서는 회차 내 섞고, 각 실행은 새 세션·권한기관·샌드박스 상태에서 시작한다. 승인된 사용자 의도·SKU·권한 상태 검사·결속 코드·정산 기준은 공통으로 사용한다.

유실은 새 권한 ID 전달 알림에만 적용한다. EDR-Sync는 해당 알림이 유실되면 실제 클라이언트에 남은 ID를 기록한다. VA-Stable은 같은 논리 ID에서 권한기관이 현재 서명 객체를 찾는지, EDS는 기존 객체가 서명된 재개를 거쳐 새 활성 버전으로 예약됐는지 기록한다. 잘못된 이전 승인 버전의 예약은 정당하게 재개되고 새로 검증된 같은 객체의 예약과 구분한다.

측정 원본은 고유 실행 폴더에 보존하고, 6개 셀의 예정·완료·초기 발급·체크아웃·예약·확정·주문 증거 수를 순서대로 제시한다. 초기 실패를 줄이기 위해 정확한 카탈로그 ID를 구조화해 공급하거나 확인 동작을 바꾸는 경우에는 이를 별도 변경 버전으로 정의하고 세 정책에 같은 변경을 적용한 뒤 다시 비교한다.


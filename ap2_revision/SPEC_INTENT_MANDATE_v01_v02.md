# AP2 v0.1 Intent Mandate vs v0.2 open mandate (명세 확인 메모, 2026-12-08)

출처는 모두 로컬 클론 `C:\ct\external\ap2_upstream\AP2`이다.
- 태그 `v0.1.0`: 2025-09-16
- 태그 `v0.2.0`: 2026-04-28 (`b4587ac`)
- HEAD: `e1ea56d`

해석은 AI 1차 판단이며 연구자 2차 검토가 필요하다.

| 항목 | v0.1 (Intent Mandate) | v0.2 (open Checkout/Payment Mandate) |
|---|---|---|
| 사람 부재 시 사용자 서명 대상 | Intent Mandate. Cart Mandate 대신 사용자가 서명한다(v0.1 `docs/specification.md` §5.2 항목 2) | open Checkout Mandate + open Payment Mandate. Trusted Surface가 승인한다(v0.2 `docs/ap2/specification.md` "Autonomous") |
| 의도 표현 방식 | 자연어 설명(에이전트가 이해한 의도, "Prompt Playback") + 상품 범주/SKU, 환불 가능 여부, 결제수단, TTL(§4.1.2) | 기계 검증 가능한 제약: `line_items`, `allowed_merchants`, `amount_range`, `allowed_payees`, `payment_reference` 등. 검증자에게는 관련 제약만 공개(SD-JWT) |
| 검증자가 의도 일치를 판정하는 근거 | 자연어 의도를 판단한다. 상점이 "이 의도로는 이행 불충분"이라고 판단해 사용자 재확인을 강제할 수 있다(§5.2 항목 3) | 제약과 closed mandate를 결정적으로 대조한다. 검증자는 사람 참여 여부와 무관하게 **항상 closed mandate**를 받는다 |
| 에이전트 바인딩 | 명시 없음 | open mandate에 에이전트 공개키 `cnf`가 MUST. closed mandate는 에이전트 키로 서명 |
| 서명자 | 사용자(기기 하드웨어 키 등) | 사용자 **또는** 에이전트 제공자 신뢰 목록(trust list). HNP 샘플은 에이전트 제공자 키를 쓴다 |
| 유효기간 | TTL 항목 | `exp`는 RECOMMENDED("과업에 필요한 가장 작은 값"). 필수 아님 |
| 사후 변경 | "intent mandate를 더 많은 정보로 갱신"하는 경로가 있으나 **상점이 재확인을 요구할 때만** 언급된다(§5.2 항목 3). 사용자 주도 변경·철회는 없다 | 사용자 주도 변경·철회 절차가 없다. "이전 open mandate에서 거부 영수증을 받기 전에는 다음 open mandate를 제시하지 말라"(MUST NOT)는 규칙은 같은 open mandate로 여러 체크아웃을 승인하는 것을 막는 규칙이다. 의도 변경을 다루는 규칙이 아니다 |
| 철회(revocation) | 없음 | 없음(Issue #386이 상태 목록 제안, 미반영) |
| 코드 | 샘플에 `IntentMandate` 모델 | v0.2 SDK에도 `ap2/models/mandate.py`에 `IntentMandate` 클래스가 남아 있다. 주석은 "human-present 흐름의 초기 필드", 필드는 `natural_language_description`, `merchants`, `skus`, `requires_refundability`, `intent_expiry`, `user_cart_confirmation_required`. v0.2 HNP 샘플(`shopping_agent_v2`)은 이를 쓰지 않고 open mandate를 쓴다 |

## 우리 실험과의 관계 (AI 1차)

1. **실험 대상.** 우리 실험은 v0.2 open mandate다. 위원회가 말한 "Intent Mandate"는 v0.1 용어다. v0.2에서 같은 역할(사람 부재 시 사용자가 미리 승인하는 위임)은 open mandate가 맡는다.
2. **v0.1 → v0.2의 변화.** 의도가 **자연어 → 기계 검증 가능한 제약**으로 바뀌었다.
   - 그 결과 "제약으로 표현 가능한 위반"은 검증자가 결정적으로 막는다. Phase 1a에서 24/24를 거부했다.
   - 반대로 **제약으로 표현할 수 없는 조건**은 서명된 권한에서 빠진다. Phase 2 H5·H7에서 샘플 생성기가 `delivery_by`·`free_shipping`을 조용히 버렸다.
   - v0.1이라면 자연어 설명에 남았을 조건이다. 다만 v0.1은 그것을 기계적으로 집행하지도 못했다.
3. **두 버전 공통.** 서명 뒤 사용자 주도 변경·철회 절차가 없다. 그래서 Phase 2 H4(취소)의 결과는 v0.1이었어도 명세상 같았을 것으로 판단한다(추정, 미측정).
4. **A-VIP의 결정 바인딩.** 사람 참여 v1을 대상으로 한다. 이 차이도 같은 맥락에서 설명된다.

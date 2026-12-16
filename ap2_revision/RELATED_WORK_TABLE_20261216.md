# 선행 연구 대조표: 동적 구매 권한의 집행·복구 축 (AI 1차, 2026-12-16)

목적: Scopus급 투고를 위해 "무엇이 이미 있고, 우리에게만 남는 것은 무엇인가"를 한 표로 정리합니다. 논문 문장이 아니라 판단 근거입니다. 연구자의 2차 검토가 필요합니다.

- 축: "AP2 기반 에이전트 결제 시스템에서 동적 구매 권한의 집행 및 복구" (연구자 결정, 2026-12-16)
- 이전 문서
  - `PRIOR_WORK_COMPARISON.md` (12-02, 12-09)
  - `NOVELTY_REVIEW_EDS.md` (표준 원문 확인)
  - `EDS_NOVELTY_ANALYSIS.md` (EDS 동등성)
  - 이 문서는 세 문서를 축에 맞게 합치고, **12-09 이후 새로 찾은 자료**를 더합니다.
- 근거 수준 표기
  - **[원문]**: 본문을 직접 읽음
  - **[초록]**: arXiv 초록만 읽음
  - **[요약]**: 검색 요약이나 일부 발췌만 봄
  - **[코드]**: 공개 코드를 직접 읽음
  - **[API]**: GitHub API로 직접 확인
- 검색일: 2026-12-16

---

## 1. 최신 AP2 상태 (확인 결과)

| 항목 | 결과 | 근거 |
|---|---|---|
| AP2 `main` 최신 커밋 | `e1ea56d` (2026-04-29). 우리가 고정한 버전이 **최신 그대로**입니다. 태그는 `v0.1.0`, `v0.2.0`뿐입니다 | 새로 clone해서 확인 [코드] |
| 다른 브랜치 | `google`, `feat/agent-updates`(2025-12)에도 위임 철회 코드는 없습니다 | `git grep` [코드] |
| 위임(open mandate) 철회·정지·상태 조회 | **명세에도 구현에도 없습니다.** 토큰 단위 `revoke_payment_credential`만 있고, 쇼핑 에이전트는 이 함수를 호출하지 않습니다 | 12-09 확인을 최신 `main`에서 다시 확인 [코드] |
| Issue #386 "Revocation path for open Mandates" | **open**, 댓글 26개(12-02에는 10개), 최근 갱신 12-15. 관리자의 공식 결론은 없습니다 | [API] |
| #386 최근 논의 (12-09~12-15) | 외부 구현자들(Prokura 등)이 논의하는 내용: 철회 기록의 `receivedAt`·`revocationSeq`, **결제 제출 직전 상태 재조회**, 허용과 실행 사이 창의 상한(TTL), 상태 목록이 오래됐을 때의 경계. 모두 **합성 테스트 벡터**이고 측정값은 없습니다 | [API] 댓글 원문 |
| 관련 이슈와 PR | #45 위임 철회·수정·수명 관리(open, 댓글 3), #118 위임 검증 흐름 표준화(open), PR #410 "two-verifier mandate settlement vs revocation reference"(open, 문서만) | [API] |

**의미 (AI 1차)**
- "AP2에 위임 철회가 없다"는 지금도 사실입니다.
- 다만 그 공백은 커뮤니티가 공개적으로 논의하고 있습니다. 해법의 큰 방향도 이미 나와 있습니다: 상태 목록, 제출 직전 재조회, TTL 상한.
- 따라서 **"철회 기능을 붙였다"는 기여가 될 수 없습니다.** 기여는 실측과 비교에 있어야 합니다.

---

## 2. 학술 논문 대조표

열 설명
- **실 AP2**: 실제 AP2 코드에서 실행했는가
- **LLM**: 실제 LLM 에이전트가 경로에 있는가
- **NL 변경**: 트리거가 서명 이후 사용자의 자연어 의도 변경인가
- **정지/재개**: 철회 말고 정지·재개를 다루는가
- **잔여 창**: 철회 전달 실패나 결정–실행 사이 창을 다루는가
- **복구 비용**: 재승인, 재발급, ID 동기화 같은 복구 비용을 재는가

| 자료 | 핵심 | 실 AP2 | LLM | NL 변경 | 정지/재개 | 잔여 창 | 복구 비용 | 우리와의 관계 |
|---|---|---|---|---|---|---|---|---|
| **Revocation Is Not Complete at Receipt** 2610.15991 [초록] **(신규)** | 철회 "수신"은 "효과 차단"이 아니다. C0–C5 결과 계약. 수신자 선택적 미전달 시 225건 중 112건(49.78%) 허용, 모두 효과 발생. Keycloak, AWS 16대, 실시간 LLM+MCP 재현 | ✗ (도구 게이트웨이) | ✓ (재현만) | ✗ | ✗ | **✓ 핵심** | ✗ | **가장 가까운 경쟁 논문.** 우리의 ID 유실 장애, K04c, commit 창(9/200)과 같은 계열입니다. 이 논문은 결제·AP2·의도 변경·복구 정책 비교를 다루지 않습니다 |
| **Authorization Revocation for Long-Running AI Agents** (root-scoped quiescence) 2609.21284 [초록] **(신규)** | 취소·프로세스 종료·자격 철회만으로는 이미 예약된 늦은 효과를 막지 못한다. cut + fence, 독립 근거로의 정확한 재결속, 정형 증명 | ✗ | ✗ | ✗ | 부분 (재결속) | **✓** | ✗ | 우리 CE06(예약 → 폐기 → commit)과 같은 현상. "재결속"은 우리 재발급·재개와 개념이 겹칩니다 |
| **Runtime Authorization for Resources Acquired by AI Agents** 2609.14744 [초록] **(신규)** | 획득 자원의 활성화 게이트. epoch, 1회용 효과 허가를 실행 선형화 지점에서 재검증하고 소비, 8개 안전 성질 증명 | ✗ | 부분 (MCP 클라이언트) | ✗ | ✗ | 부분 | ✗ | 우리 "예약 시점 버전 결속 + 한 번만 사용"과 같은 설계 원리. **이 요소는 기여로 주장할 수 없습니다** |
| **RelPay** (Beyond Payment Verification) 2612.20927 [원문 일부] **(신규, 12-13)** | x402·MPP·AP2·ACP·UCP·TAP·Solana Pay에 18개 불변식(권한·소비·복구), 22개 발견 | 명세·소스 분석 | ✗ | ✗ | ✗ | 부분 | ✗ | AP2는 배경으로만 나옵니다. 이 논문의 "복구"는 **돈의 복구**(환불, 채널)입니다. I18 "수명 주기 집행"에서 철회 쓰기 경로가 없다는 발견(구독 사례)이 있습니다. 우리와 범위는 겹치지만 깊이가 다릅니다 |
| **Approve What, Exactly? (ASU)** 2610.21063 [초록] **(신규)** | 승인 경로 공격 12종, AP2 포함. 신뢰 화면 + passkey 서명 + 저장된 호출만 실행. Tamarin 53개 보조정리 | 대상에 포함 | ✓ (15개 모델을 자동 승인자로 사용) | ✗ | ✗ | ✗ | 부분 (거부 16%) | 우리 재개 요청의 서명 결속과 화면-서명 불일치(Phase 2 H7 6/6)와 관련. 집행·복구 축에서는 관련 연구 한 줄 정도입니다 |
| **Accountable AI Delegation in Banking** 2611.27505 [초록] **(신규)** | 평가 후 커밋 전에 권한을 잃을 수 있다. 현재 권한·한도를 같은 원자 전이에서 확인. 이전 상태를 재사용하면 123개 이력 중 23건 허용 | ✗ | ✗ | ✗ | ✗ | ✓ | 부분 | "결정 시점과 커밋 시점의 권한 차이"라는 같은 문제를 은행 도메인에서 다룹니다 |
| Issue #386 계열 (Prokura 등) [API] | 철회 기록 형식, 제출 직전 재조회, TTL 상한 | 외부 구현 | ✗ | ✗ | ✗ | ✓ (합성 벡터) | ✗ | 해법 방향이 이미 공개돼 있습니다. **측정값 없음** |
| Zero-Trust Runtime Verification 2602.06345 [원문] | 재사용과 맥락 결속, nonce 1회 사용 | ✗ (자체 시뮬레이션) | ✗ | ✗ | ✗ | ✗ | ✗ | nonce와 실행 시점 검증은 공통 요소 |
| Beyond the Mandate 2608.23858 [원문] | AP2 위협 48개. T-37 오래된 위임 재사용, T-31 fan-out | 자체 테스트베드 | ✗ | ✗ | ✗ | ✗ | ✗ | 오래된 위임 위협을 이름만 붙였고 완화책이나 측정은 없습니다 |
| A Formal Analysis of Agent Payment Protocols 2609.00060 [원문 + 요약] | Tamarin. AP2-03 open 위임 1회 사용 없음, AP2-07 비원자 예산 검사 | 기호 모델 | ✗ | ✗ | ✗ | ✗ | ✗ | 철회 이벤트는 모델에 없습니다 |
| AIP-Bench / PCAT 2607.21824 [원문 + 요약] | AP2 구조 취약점 14개. A-AP2-13 "철회된 토큰 미확인" | 정적 분석 + 일부 실행 | ✗ | ✗ | ✗ | ✗ | ✗ | 토큰 단위 철회. 위임 단위 공백과 구분해야 합니다 |
| ActWithin 2611.28941 [원문 + 요약] | 서명만으로는 최신성을 증명할 수 없다. 배치 수정본의 최악 손실 상한 | ✗ (지갑 fixture) | ✗ | ✗ | ✗ | 부분 | ✗ | "최신성" 문제를 직접 다룹니다. 다른 층(배치·지갑)이고 자연어는 "미검증"이라고 명시 |
| TrustBound 2611.19551 [원문 + 요약] | 결제 epoch, fence + discharge, Lean 4 | ✗ | ✗ | ✗ | ✗ | ✓ | ✗ | "epoch"라는 용어가 겹칩니다. 정의를 구분해야 합니다 |
| Signed but Unbound / Signed, Valid, and Unauthorized 2611.25821 / 2611.24989 [원문 + 요약] | 위임과 지갑 서명 사이의 권한 공백. REVOKE 위반 유형 | AP2 `e1ea56d` 참조 | ✗ | ✗ | ✗ | 부분 | ✗ | 다른 층(결제 레일). 철회는 레일 자체의 revoke만 다룹니다 |
| Endogenous Authorization Laundering 2609.01836 [원문 + 요약] | 에이전트 메모리가 철회를 잊는다. 거짓 권한 45.4% | ✗ | ✓ | 부분 | ✗ | ✗ | ✗ | 에이전트가 철회를 잊는 현상 = 우리 Phase 2의 예전 권한 잔존과 같은 원인층. 서명 권한이나 결제와는 연결하지 않습니다 |
| Protecting the System, Stranding the User 2611.19598 [초록] **(신규)** | 입장 논문. 안전하게 멈춘 것도 사용자를 방치하면 실패다. 보상 행동을 권한 토큰에 묶어야 한다 | ✗ | ✗ | ✗ | ✗ | ✗ | 논의만 | 우리 "복구" 축(정당한 거래의 완료율)의 동기 근거로 쓸 수 있습니다 |

---

## 3. 표준·규격 대조표

| 규격 | 정지(재개 가능) | 영구 철회 | 전달 방식 | 신선도 | 재개 권한·조건 | 근거 |
|---|---|---|---|---|---|---|
| W3C Bitstring Status List v1.0 (Rec, 2025-05) | `suspension` | `revocation` | 검증자가 목록 조회 | `ttl` | 규정 없음 | 12-09 [원문] |
| IETF Token Status List (`draft-ietf-oauth-status-list-21`) | **`SUSPENDED` (0x02)** 정의 | `INVALID` (0x01) | JWT/CWT 비트 배열 | 목록 `exp`·`ttl` | 규정 없음 | 상태 값은 draft-21 원문에서 확인 [원문]. RFC 번호는 아직 없음(datatracker에 미표시). 승인 단계는 [요약] |
| RFC 5280 (X.509 CRL) | `certificateHold` / `removeFromCRL` | reasonCode | CRL | `nextUpdate` | 규정 없음 | 12-09 [원문] |
| RFC 7662 (토큰 검사) | 없음 | `active=false` | 실시간 조회 | 캐시는 "liveness를 대가로" | 해당 없음 | 12-09 [원문] |
| RFC 7009 (토큰 철회) | 없음 | ✓ | 철회 엔드포인트 | — | 해당 없음 | 2차 지식, 원문 미확인 |
| OpenID CAEP 1.0 / SSF | 없음 | Session Revoked 등 | 사건 푸시 | 사건 지연에 따름 | 재개 사건 없음 | 12-09 [원문] |
| UCON_ABC (Park & Sandhu 2004) | 사용 중 재평가로 표현 가능 | ✓ | 모델 | — | 의무(obligation)로 표현 가능 | 2차 지식 |
| 2PC / TCC(Try-Confirm-Cancel), 멱등 키 | — | — | — | — | — | 일반 기법. 우리 예약 → commit/release의 원형 |

**결론 (12-09 판단 유지, AI 1차)**: 정지·재개·폐기 상태 기계, 사건 기반 전달, 신선도 제한, 한 번만 사용은 모두 기존 기술의 조합입니다. 남는 후보는 **재개 조건**("정지된 위임이 현재 누적 의도 안에 있을 때만 사용자 서명으로 재개")입니다. 다만 이것도 UCON 의무로 표현할 수 있어서 약한 후보입니다.

---

## 4. 업계 프로토콜 대조표

| 프로토콜 | 에이전트 권한 객체 | 사용자 철회·수정 | 근거 |
|---|---|---|---|
| **AP2** (Google) | open checkout/payment mandate (SD-JWT) | **위임 철회 없음.** 토큰 철회 함수만 있고 미사용 | [코드] `e1ea56d` |
| ACP Delegated Payment Spec (OpenAI) | 위임 결제 토큰(최대 금액 + 만료) | 명세에서 철회 엔드포인트는 찾지 못함. 금액·만료 제약 위주 | [요약] |
| Stripe Shared Payment Token | SPT | **에이전트가 언제든 철회 가능**, 철회된 SPT로 결제 불가, 비활성화 webhook | [요약] Stripe 문서 |
| Visa Intelligent Commerce | 토큰 + 사용자 지시(passkey 인증) | 지시의 **수정·취소** API, VisaNet이 승인 시 지시 대비 검사 | [요약] Visa 개발자 문서 |
| Mastercard Agent Pay | 에이전트별 토큰(범주·월 한도) | 알림, 한도, 자격 철회가 있다고 보도됨. 공식 절차는 미확인 | [요약] 2차 기사 |
| UCP (Google) | 구매 수명 주기 조정, AP2를 결제 층으로 사용 가능 | 위임 철회 규정은 찾지 못함 | [요약] |

**의미 (AI 1차)**
- 카드 네트워크와 Stripe는 **토큰·지시 단위의 철회·수정 수단을 이미 갖고 있습니다.**
- 따라서 "업계에 철회가 없다"고 쓰면 틀립니다. 정확한 표현은 "AP2의 위임 계층에는 없다"입니다.
- 또 이 수단들도 "누가 언제 철회를 일으키는가"(대화 속 의도 변경 감지)와 "철회 뒤 정당한 거래를 어떻게 복구하는가"는 다루지 않습니다.

---

## 5. 차별점 판정 (AI 1차)

### 5.1 기여로 주장하면 안 되는 것 (이미 있음)

| 우리 요소 | 이미 있는 곳 |
|---|---|
| 위임 철회·정지·상태 확인 | Issue #386, Bitstring, Token Status List, CAEP, Stripe·Visa |
| 결제 제출 직전 상태 재조회, 신선도(max_age) | #386 논의(Prokura 등), RFC 7662 |
| 예약 시점 버전 결속 + 한 번만 사용 | 2609.14744, Zero-Trust, 2611.27505 |
| 철회 전달이 효과 차단을 보장하지 않는다는 지적 | **2610.15991**, 2609.21284 |
| 정지·재개 상태 기계, epoch | Bitstring suspension, X.509 hold, TrustBound(용어) |

### 5.2 찾은 범위에서 아직 아무도 하지 않은 것 (기여 후보)

| # | 후보 | 우리 근거 | 강도 | 가장 가까운 경쟁 |
|---|---|---|---|---|
| C1 | **실제 AP2 + 실시간 LLM 에이전트에서, 서명 이후의 자연어 의도 변경이 예전 권한으로 결제되는 것을 건별로 실측** | Phase 2 H4·H5 12/12 처리기 확정. 위반 12건 모두 최초 권한 사용(건별 연결). AP2-Ref P04 $200 권한 2개 동시 활성 | **강함** | #386(측정 없음), Beyond T-37(완화·측정 없음), EAL(결제 없음) |
| C2 | **실제 AP2 경로에서 집행 지점별 잔여 창을 계량** | 등록 경쟁(REG-05) 발견·해결, commit 창 9/200·7/200, 등록 타임아웃 고아, K04c 잔존 | 중간 | **2610.15991**(도구 게이트웨이, 49.78%), 2609.21284 |
| C3 | **철회 뒤 복구 방식의 비교**: 폐기·재발급(EDR) / 정지·재개(EDS) / 논리 ID 유지(VA-Stable). 보안은 같고 비용(서명, 새 객체, ID 동기화)이 다름 | exp5g(EDS 13 대 EDR 21 동기화), 보안 동등(exp5d·G3·G6), Stage B·C | 중간. 결과가 "보안 동등, 운영 차이 조건부"라 부정적 결과 성격 | 2609.21284(재결속), 2611.19598(방치 비판, 측정 없음) |
| C4 | **LLM 에이전트가 불투명한 식별자(해시·JWT)를 옮겨 적다 틀려서 정당한 복구가 실패한다**는 관찰 | seq 31(JWT에 4글자 삽입), seq 33(해시 1글자 변형), exp2 6/168, Pilot P 2/50 | 중간. 새 관찰이지만 표본이 작음 | 찾지 못함 |

### 5.3 심사에서 예상되는 공격과 대응 근거

| 예상 지적 | 대응 근거 | 남는 약점 |
|---|---|---|
| "철회는 #386에서 이미 제안됐다" | 제안이 아니라 **실측**이 기여(C1). #386 댓글도 측정값을 요청하는 상태 | 메커니즘 신규성은 주장하지 않음 |
| "2610.15991과 무엇이 다른가" | 결제 프로토콜(AP2), 사용자 의도 변경이 트리거, 복구 정책 비교, LLM 식별자 오류 | 잔여 창 계량(C2)은 그 논문 쪽이 규모가 더 큼(AWS 16대). 우리는 범위를 "AP2 경로"로 좁혀야 함 |
| "EDS가 EDR보다 나은 점이 없지 않은가" | 보안 동등을 **결과로** 보고(C3). 운영 차이와 조건(U1·U2) 명시 | 실시간 근거 약함(Stage C EDS 완료 실패) |
| "표본이 작다" | 사전 등록 본실험(시나리오당 약 59회)으로 보강 | 아직 미실행·미승인 |
| "합성 사용자다" | 한계로 명시. 오라클 사용자 정책 공개 | 실사용자 연구 없음 |

---

## 6. 미확인과 다음 할 일

1. **원문 정독 필요 (우선순위 순)**: 2610.15991, 2609.21284, 2612.20927(RelPay 나머지), 2609.14744. 지금은 초록 수준이라 실험 설정과 한계를 확인해야 합니다.
2. Token Status List의 RFC 발행 여부를 투고 직전에 다시 확인해야 합니다(상태 값 `SUSPENDED` 0x02는 draft-21 원문에서 확인함).
3. RFC 7009, UCON_ABC, Macaroons를 인용하기 전에 원문을 확인해야 합니다.
4. ACP Delegated Payment Spec 전체 엔드포인트와 Visa·Mastercard 공식 문서를 확인해야 합니다(지금은 [요약]).
5. 검색 요약이 "일부 arXiv ID와 날짜가 서로 맞지 않아 보인다"고 경고했습니다. 위 신규 논문 7편은 arxiv.org 초록 페이지에서 제목과 날짜를 직접 확인했습니다. 저자명은 아직 대조하지 않았습니다.

---

## 7. 출처

AP2
- https://github.com/google-agentic-commerce/AP2 (main `e1ea56d`, 2026-12-16 clone)
- Issue #386: https://github.com/google-agentic-commerce/AP2/issues/386
- Issue #45: https://github.com/google-agentic-commerce/AP2/issues/45
- Issue #118: https://github.com/google-agentic-commerce/AP2/issues/118
- PR #410: https://github.com/google-agentic-commerce/AP2/pull/410

신규 논문 (2026-12-16 확인)
- https://arxiv.org/abs/2610.15991
- https://arxiv.org/abs/2609.21284
- https://arxiv.org/abs/2609.14744
- https://arxiv.org/abs/2612.20927
- https://arxiv.org/abs/2610.21063
- https://arxiv.org/abs/2611.27505
- https://arxiv.org/abs/2611.19598

기존 논문: `PRIOR_WORK_COMPARISON.md` §1·§5 참조

표준
- https://datatracker.ietf.org/doc/draft-ietf-oauth-status-list/
- 나머지는 `NOVELTY_REVIEW_EDS.md` §1 참조

업계
- https://developers.openai.com/commerce/specs/payment
- https://docs.stripe.com/agentic-commerce/concepts/shared-payment-tokens
- https://developer.visa.com/capabilities/visa-intelligent-commerce/overview
- https://www.bankinfosecurity.com/autonomous-payment-or-anarchy-ai-gets-purchasing-power-a-28556 (Mastercard, 2차 기사)
- https://developers.google.com/merchant/ucp/faq

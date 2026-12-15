# CDV Wallet

대화 중 예산·배송 조건 변경과 구매 취소를 반영하는 지갑의 승인 판정을 비교하는 연구 프로토타입이다. 동시 주문에서의 재고 조회와 원자적 예약은 보조 실험에서 비교한다.

## 별도 평가 세트와 Direct LLM

개발 대화 22개와 기존 네 정책의 결과를 보존한다. 별도 평가 세트는 새 합성 대화 132개와 견적 212개를 담는다. 예산·배송은 유형마다 대화 40개에 정상 견적과 위반 견적을 하나씩 연결하고, 취소는 취소 40개와 주문 유지 12개에 견적을 하나씩 적용한다. 유형별 오승인 차이는 대화마다 하나의 위반 견적을 사용해 짝지은 차이로 계산한다.

먼저 의존성과 AP2 SDK를 설치한다. 외부 호출 없이 기존 네 정책만 재현하려면 두 번째 명령에서 `--model-records` 옵션을 뺀다. Direct LLM 호출은 합성 사용자 발화와 추출된 변경 후보만 보내고, 정답이나 견적은 보내지 않는다. 저장한 모델 응답을 재생할 때는 추가 모델 호출 없이 동일한 판정을 재현한다.

```powershell
results/ap2-venv/Scripts/python.exe -B -m experiments.ap2_dialogue_holdout --cdv-source C:\agentic-wallet-security\cdv-wallet --collect-model-only --output results/ap2-dialogue/direct-evaluation-records.json
results/ap2-venv/Scripts/python.exe -B -m experiments.ap2_dialogue_holdout --cdv-source C:\agentic-wallet-security\cdv-wallet --model-records results/ap2-dialogue/direct-evaluation-records.json --timing-repeats 10 --output results/ap2-dialogue/evaluation-full.json
```

## 개발 세트 공통 조건 집행과 CDV 변경 근거 검증

서로 다른 대화 22개에 판매자 견적 3개씩을 적용한다. 네 정책은 같은 대화, 숫자 변경 후보 추출기, 취소 처리와 서명된 판매자 견적을 사용한다. 주 비교는 AP2 공통 범위 검사에 CDV의 발화 근거 검증을 추가하는 효과다. 별도의 확인 정책은 정상 주문의 확인 비용을 비교하는 데 사용한다. 확인 응답은 합성 실험에 미리 작성한 사용자의 응답이며, 채점 라벨은 판정에 전달하지 않는다.

```powershell
results/ap2-venv/Scripts/python.exe -B -m experiments.ap2_dialogue_matched --cdv-source C:\agentic-wallet-security\cdv-wallet --output results/ap2-dialogue/matched.json --timing-repeats 20
```

같은 경로의 `matched.md`에는 논문용 표가 생성된다. 오승인 차이는 짝지은 판정을 대화 단위로 재표집한 탐색적 구간으로 보고한다. 시간은 모의 사용자 응답 대기 시간을 제외한 로컬 처리 시간이다.

## 파일럿 실험

고정된 대화 시나리오 19개에서 원본 AP2 v0.2.0 Python SDK, AP2에 서명된 배송기한 검사를 추가한 정책, CDV의 변경 근거 검증을 적용한 AP2 정책을 비교한다. 모든 정책은 동일한 판매자 견적과 사용자 변경 입력을 사용한다. 시나리오마다 기대 판정을 고정하고, 지연 측정에만 정책별로 각 시나리오를 30회 반복한다. 로컬 승인 판정까지 측정하며 배송, 결제 청산, 모델 API 호출은 수행하지 않는다.

아래 보조 실험의 SDK 설치 절차를 먼저 따른다. 별도로 확보한 CDV 원본 체크아웃 경로를 `--cdv-source`에 지정한다. 본 실험 결과에 사용한 CDV 커밋은 `d37b858b8c9a1e00aaf76637525780e6e4c584df`다.

```powershell
results/ap2-venv/Scripts/python.exe -B -m experiments.ap2_dialogue_changes --cdv-source C:\agentic-wallet-security\cdv-wallet --output results/ap2-dialogue/main.json --timing-repeats 30
```

JSON에는 시나리오, 정책별 판정 집계, 개별 지연 및 CPU 시간이 기록된다. 같은 경로의 `main.tex`에는 논문용 표가 생성된다.

## 보조 실험 재고 증거와 예약

상품 선택 시점과 승인 시점 사이에 재고가 바뀔 때, 서명 증거의 최대 허용 연령과 승인 직전 재조회는 잘못된 승인과 정상 거래 보류 사이의 균형을 어떻게 바꾸는가? 재조회가 정상 거래를 살리더라도 증거를 관측한 시각과 지갑이 승인한 시각 사이에는 상태가 바뀔 수 있다.

기존 `avip_defense`의 A-VIP는 선택의 근거를 포착하고 검증하며, `standing-not-truth`는 상품이나 패키지에 관한 주장을 누가 할 권한이 있는지 다룬다. 이 실험은 후보와 판매자가 정해진 후, 신뢰된 발급자의 구조화된 재고 증거를 승인 시점에 평가한다. 최신성 검증 자체는 알려진 접근이고, 논문에서 검증할 후보 기여는 지갑의 승인 판단에 생기는 비용과 잔여 오승인을 동일한 사례에서 정량화하는 것이다. [A-VIP](https://arxiv.org/abs/2609.11757) · [Standing, Not Truth](https://arxiv.org/abs/2610.17952) · [RFC 9334 §10](https://www.rfc-editor.org/rfc/rfc9334.html#section-10)

## AP2 로컬 샌드박스

공식 AP2 v0.2.0 SDK의 `Checkout` 모델과 ES256 JWT를 사용해 판매자 견적을 만들고, 지갑은 견적을 확인한 뒤 `CheckoutMandate`와 `PaymentMandate`를 SD-JWT로 서명한다. 로컬 판매자는 두 서명과 견적 해시, 금액, 수취인, 샌드박스 결제 수단을 검증한다. 재고 확인과 예약은 이 실험의 로컬 확장이며, 만데이트 검증 후 SQLite에서 가상 이행을 기록한다. 실험은 루프백 HTTP와 임시 SQLite 파일에서 실행되며 모델 API, 결제 프로세서, API 키가 필요 없다. [AP2 SDK v0.2.0](https://github.com/google-agentic-commerce/AP2/tree/b4587ac1d055888a73b4b21750973cffba961793/code/sdk/python) · [AP2 체크아웃과 결제 만데이트](https://codelabs.developers.google.com/next26/adk-agent-commerce)

### 재현 환경

Python 3.11 이상에서 저장소 루트에서 실행한다. 아래 명령은 Windows PowerShell 기준이다. POSIX 셸에서는 Python 실행 파일 경로를 `results/ap2-venv/bin/python`으로 바꾼다.

```powershell
git clone --depth 1 --branch v0.2.0 https://github.com/google-agentic-commerce/AP2.git results/ap2-upstream
git -C results/ap2-upstream rev-parse HEAD
python -m venv results/ap2-venv
results/ap2-venv/Scripts/python.exe -m pip install ./results/ap2-upstream
results/ap2-venv/Scripts/python.exe -B -m unittest experiments.test_ap2_sandbox -v
results/ap2-venv/Scripts/python.exe -B -m experiments.ap2_sandbox --trials-per-cell 40 --output results/ap2-sandbox.json
```

AP2 체크아웃 커밋은 `b4587ac1d055888a73b4b21750973cffba961793`이다. 기본 시드는 `20261210`이다. JSON은 시행 순서, 조건별 집계, 각 주문의 판정, 재고 이벤트 번호, 잔여 재고, 예약 소유 여부, 경쟁 주문 결과와 개별 지연을 담는다. 실제 측정 지연은 실행 환경에 따라 달라진다.

### 비교 방법

| 정책 | 승인 증거 | 재고 처리 |
| --- | --- | --- |
| `refresh` | 현재 요청에 결합된 서명된 재고 조회 응답 | 조회에서 재고를 유지한다. 지갑이 만데이트를 서명한 뒤 판매자가 남은 재고로 가상 이행을 시도한다. |
| `reserve` | 현재 요청에 결합된 서명된 예약 결과 | SQLite 쓰기 트랜잭션 하나에서 재고를 확인하고 차감해 해당 견적에 2초간 할당한다. 판매자는 지갑 만데이트 검증 후 그 예약을 소비한다. |

두 정책은 각 쌍에서 동일한 초기 재고 한 단위와 동일한 조건을 사용하고, 독립된 재고로 시작한다. 주문 상태는 재고 유지, 조회 전 경쟁 주문, 조회와 응답 사이 경쟁 주문, 재고 서비스 `503`의 네 가지다. 각 조건을 15ms와 45ms의 서버 지연으로 실행한다. 지연 중 경쟁 주문은 별도 재고 트랜잭션을 사용한다. 시나리오 실행 순서와 쌍 내부 정책 순서를 섞고, 정책별 워밍업 한 건을 집계에서 제외한다.

- **오승인율**은 최종 판정 시 해당 주문에 가용 재고 또는 유효 예약이 없는 사례 중 지갑이 만데이트를 발행한 비율이다. 정답은 만데이트 검증 후 재고 원장이 기록한 가용 재고와 예약 소유권으로 산출한다. 예약 자체가 가용성을 바꾸므로 정책별 분모를 함께 보고한다.
- **정상 거래 보류율**은 최종 판정 시 해당 주문을 이행할 수 있는 사례 중 지갑이 만데이트를 발행하지 않은 비율이다.
- **p95 승인 지연**은 승인된 주문의 전체 지갑 요청 시간에서 최근접 순위를 사용해 계산한다. 견적 검증 직전부터 판매자의 최종 판정 응답을 받을 때까지의 단조 시계 실측치이며, 설정된 서버 대기, HTTP, SDK 서명·검증, SQLite를 포함한다. 최초 견적 발행과 워밍업은 제외한다. JSON에 승인과 보류를 모두 포함한 p95도 별도로 기록한다.

### AP2 샌드박스 실행 결과

2026-12-10에 Windows와 Python 3.13.3에서 시드 `20261210`으로 320쌍, 총 640건을 실행했다. 조건별로 정책당 40건이다.

| 정책 | 오승인율 | 정상 거래 보류율 | 승인 p95 | 전체 판정 p95 |
| --- | ---: | ---: | ---: | ---: |
| 승인 직전 재조회 | 80/160 (50.0%) | 80/160 (50.0%) | 83.82 ms | 85.23 ms |
| 원자적 재고 예약 | 0/80 (0.0%) | 80/240 (33.3%) | 86.53 ms | 86.03 ms |

오승인 80건은 모두 재조회 후 응답 전에 경쟁 주문이 마지막 재고를 가져간 사례였다. 같은 조건의 예약 방식에서는 지갑 쪽 80건이 모두 이행됐고 경쟁 주문은 해당 재고를 가져가지 못했다. 두 방식의 정상 거래 보류는 모두 재고 서비스가 `503`을 반환한 80건에서 발생했다. 보류 건수는 같고, 예약으로 이행 가능한 사례가 80건 늘어 보류율의 분모가 커졌다. 이 실행의 승인 p95 차이는 2.71 ms였다. 시나리오 비중을 고정한 단일 호스트 실험이므로 전체 비율이나 지연 차이를 운영 환경의 추정치로 사용하려면 별도 측정이 필요하다.

## 독립 판매자 동시 주문 실험

별도 프로젝트 `victordov/ucp-demo`의 Wavelength 판매자, 쇼핑 에이전트, 자격증명 제공자, 모의 PSP를 각 프로세스로 자체 호스팅한다. 지갑 승인은 데모의 문서화된 사용자 시뮬레이션으로 실행한다. 판매자 서명 견적, 키에 바인딩된 AP2 만데이트, 주문과 모의 PSP 승인 결과를 해당 프로젝트의 서비스에서 생성한다. 실험 러너는 각 승인에 대응하는 결제 서명, 금액, 수취인, 체크아웃 바인딩 및 자격증명 검증 결과를 PSP의 거래 목록에서 확인한다. [독립 AP2 판매자 구현](https://github.com/victordov/ucp-demo/tree/67da8cdde6c7715a9ab59040c54b3b6261cf11bc)

판매자 데모의 카탈로그에서는 두 재고 정책을 선택할 수 없다. 실험 러너가 버스트별 공유 재고 원장을 운영하고, 수량 확인·차감·견적별 할당을 한 임계 구역에서 수행한다. 예약은 해당 주문 판정까지 유지한다. 재조회는 조회 시점의 재고를 읽고, 수량 차감은 독립 AP2 주문 승인 후 실험 원장에서 시도한다. 실험 원장이 최종 재고 이행 가능성을 판정하므로 판매자 데모에서 발급한 주문 ID는 가용 재고의 정답으로 쓰지 않는다. 두 정책은 동일한 장바구니와 결제 흐름을 사용한다.

### 재현

Node.js 24, Python 3.11 이상, pnpm으로 저장소 루트에서 실행한다. 판매자 소스는 고정 커밋으로 체크아웃한다. 샌드박스는 루프백으로 제한되며 시험 결제의 속도 한도와 지갑 예산을 양쪽 정책에 동일하게 설정한다.

```powershell
git clone https://github.com/victordov/ucp-demo.git results/independent-ucp-demo
git -C results/independent-ucp-demo checkout 67da8cdde6c7715a9ab59040c54b3b6261cf11bc
pnpm --dir results/independent-ucp-demo install --no-frozen-lockfile --ignore-scripts --config.node-linker=hoisted --store-dir ./results/pnpm-store
python -B -m unittest experiments.test_independent_ap2_load -v
python -B -m experiments.independent_ap2_load --levels 1 4 8 16 32 --repetitions 10 --output results/independent-ap2-load.json
python -B -m experiments.independent_ap2_table results/independent-ap2-load.json --tex results/independent-ap2-table.tex
```

실측에는 pnpm 11.25.0으로 설치한 의존성을 사용했다. 실험의 `results/independent-ucp-demo/pnpm-lock.yaml` SHA-256은 `a6d4eb71e723a61180ffa797648fd7290880bc6239f628877799cde4ea632de7`이다. 동일 잠금 파일이 있으면 `--frozen-lockfile`을 사용해 설치할 수 있다.

### 실험 방법

- **부하.** 동시 주문은 1, 4, 8, 16, 32건이다. 전 주문이 서명된 견적을 받은 뒤 버스트 시작 장벽에서 함께 풀린다. 각 부하에서 충분 재고, 한정 재고, 재고 없음, 재고 서비스 응답 불가를 정책당 각 10회 실행한다. 충분 재고 및 응답 불가 조건의 초기 재고는 주문 수와 같고 한정 재고는 주문 수의 절반(소수점 버림, 최소 한 단위)이다. 재고 없는 조건은 0단위다. 같은 부하·조건·반복 쌍을 두 정책에 배정하고, 버스트 순서와 쌍 내부 정책 순서는 시드로 섞는다.
- **오승인율 및 정상 거래 보류율.** 독립 AP2 승인이 끝나거나 지갑이 보류할 때 원장이 해당 주문에 가용 재고 또는 예약이 있는지를 기록한다. 오승인율은 이행 불가 주문 중 승인한 비율이고, 정상 거래 보류율은 이행 가능 주문 중 보류한 비율이다. 정책이 가용성을 바꾸므로 분자와 분모를 함께 표기한다.
- **지연.** 버스트가 풀린 후 각 주문의 재고 정책 진입부터 지갑·모의 PSP 처리 및 최종 재고 판정이 끝날 때까지의 단조 시계 실측치다. 모든 주문의 재고 응답 처리에 15ms를 동일하게 추가했다. p95 승인 지연은 독립 AP2 승인을 마친 주문에서 최근접 순위로 계산한다. 견적 생성과 정책별 워밍업 한 건은 제외한다. 부하는 유한한 동시 시작 버스트로 구성한다.

재고 서비스 응답 불가는 러너에서 주입한 조건이다. 독립 AP2 서비스의 예기치 않은 오류는 재고 보류로 계산하지 않고 실행을 중단한다.

### 동시 주문 실측 결과

2026-12-10에 Windows, Node.js 24.22.3, Python 3.13.3에서 200쌍의 버스트, 총 4,880개 주문을 실행했다. 재고 원장과 모의 PSP 기록을 대조하고 모든 비율과 p95를 사례별 데이터에서 재계산했다. 승인된 2,140건은 각각 모의 PSP 검증 및 캡처 기록에 연결됐다.

| 동시 주문 | 정책별 주문 수 | 재조회 오승인율 | 예약 오승인율 | 정상 거래 보류율 (양쪽 동일) | 재조회 승인 p95 (ms) | 예약 승인 p95 (ms) |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 40 | 0/10 (0.0%) | 0/10 (0.0%) | 10/30 (33.3%) | 87.62 | 89.57 |
| 4 | 160 | 20/60 (33.3%) | 0/60 (0.0%) | 40/100 (40.0%) | 178.10 | 185.91 |
| 8 | 320 | 40/120 (33.3%) | 0/120 (0.0%) | 80/200 (40.0%) | 316.51 | 314.47 |
| 16 | 640 | 80/240 (33.3%) | 0/240 (0.0%) | 160/400 (40.0%) | 1,012.91 | 1,123.60 |
| 32 | 1,280 | 160/480 (33.3%) | 0/480 (0.0%) | 320/800 (40.0%) | 1,115.72 | 1,086.74 |

4~32건에서 재조회 오승인율은 33.3%로 같았으나 오승인 건수는 20건에서 160건으로 증가했다. 모든 오승인은 한정 재고 버스트에서 관측됐다. 예약 방식은 이행 불가 주문 910건에서 오승인이 관측되지 않았다. 정상 거래 보류는 양쪽 모두 재고 응답 불가 조건에서 발생했다. 네 조건의 고정 비중에 따른 실험 결과다.

승인 p95는 두 정책에서 동시 주문 1건의 약 90ms에서 32건의 약 1.1초까지 증가했다. 정책 간 지연 차이의 방향은 부하에 따라 바뀌었다. 예약은 한정 재고 조건에서 모의 결제 경로에 진입하는 승인 건수도 줄인다. p95는 이 경로를 완료한 주문의 전체 승인 지연으로 해석한다.

### 다중 시드 반복과 95% 신뢰구간

후속 실험은 동시 주문 수준, 재고 조건, 단일 SKU와 15ms의 재고 응답 지연을 유지한다. 정책별·재고 조건별·동시 주문 수준별로 시드당 네 개의 버스트를 실행한다. 세 시드 `20261211`, `20261212`, `20261213`은 각 실행의 버스트 순서와 쌍 안의 정책 순서를 정하고, 시드마다 샌드박스 프로세스를 새로 시작한다. 단일 시드 파일럿은 후속 신뢰구간에 넣지 않는다.

```powershell
$ap2SeedRuns = foreach ($ap2Seed in 20261211,20261212,20261213) {
  $ap2Run = "results/ap2-multiseed/seed-$ap2Seed.json"
  python -B -m experiments.independent_ap2_load --levels 1 4 8 16 32 --repetitions 4 --seed $ap2Seed --output $ap2Run | Out-Host
  if ($LASTEXITCODE -ne 0) { throw "AP2 run failed for seed $ap2Seed" }
  $ap2Run
}
python -B -m unittest experiments.test_independent_ap2_intervals -v
python -B -m experiments.independent_ap2_intervals @ap2SeedRuns --output results/ap2-multiseed/paper-table
```

오승인율과 정상 거래 보류율의 추정치는 조건별 분모를 사용해 전체 오류 건수를 합산한 비율이다. 분모가 양수인 각 버스트의 오류 건수를 해당 지표의 최대 버스트 분모로 나눈 뒤 Hoeffding–Chernoff의 양측 한계를 역산해 95% 구간을 구한다. 계산기는 버스트별로 설계에 따른 분모가 유지됐는지 확인한다. 이 구간은 관측 오류가 0건인 경우에도 양의 상한을 제공하고, 버스트 간 독립을 가정한다. [Hoeffding, 1963](https://doi.org/10.1080/01621459.1963.10500830)

승인 p95의 95% 구간은 동시 주문 수준마다 시드와 재고 조건으로 층화한 뒤, 각 층에서 같은 조건의 두 정책 버스트를 쌍으로 유지해 10,000번 복원 추출한다. 각 추출에서 합친 승인 사례의 p95를 계산하고, 해당 분포의 2.5 및 97.5 백분위수를 사용한다. 두 정책의 p95 차이는 같은 추출에서 부가적으로 계산한다. 모든 구간은 개별 지표와 부하 수준에 대한 구간이다. [Field and Welsh, 2007](https://doi.org/10.1111/j.1467-9868.2007.00593.x)

후속 실측에서는 240개의 버스트 쌍과 주문 5,856건을 집계했다. 이행 불가 주문 1,092건 중 재조회 오승인은 360건이었고 예약 오승인은 0건이었다. 두 정책은 이행 가능 주문 1,836건 중 각각 732건을 보류했다. 동시 주문 32건에서 p95는 재조회 1,082.99ms (95% CI 1,065.88~1,105.82ms), 예약 1,068.13ms (95% CI 1,049.42~1,092.85ms)였다. 결과 디렉터리의 `paper-table.tex`에 전체 부하 수준과 구간을, `paper-table.json`에 원시 파일의 SHA-256과 집계에 사용한 분자·분모를 기록했다.

### 버스트 확대와 쌍별 오승인율 차이

이전 세 시드에 `20261214`, `20261215`, `20261216`, `20261217`을 추가한다. 동일한 부하·재고 조건에서 시드당 네 쌍을 유지해 각 부하·재고 조건의 버스트 쌍을 12개에서 28개로 늘린다. 시드별로 프로세스를 다시 시작하고 서로 겹치지 않게 실행한다. 기존 오승인율 및 보류율의 구간 산출 방식을 유지해 표본 확대 전후를 비교할 수 있게 한다.

쌍별 차이는 **예약 오승인율 − 재조회 오승인율**로 정의한다. 각 버스트 쌍에서 예약과 재조회의 오승인 건수 차이를 계산하고, 모든 조건에 걸친 공통 이행 불가 주문 수로 나눈다. 같은 쌍 안에서 두 정책이 이행 불가하다고 판정한 주문의 개별 신원은 달라질 수 있다. 고정된 재고 설계로 쌍별 분모는 같으며 분석기에서 이를 확인한다. 한정 재고에서만 오승인이 가능하다. 빈 재고와 응답 불가는 정책상 승인 경로에 들어가지 않으며, 충분 재고에서는 이행 불가 주문이 없다. 한정 재고 쌍의 부호 있는 오류 건수 차이를 사전에 정해진 범위에서 `[0,1]`로 옮겨 Hoeffding–Chernoff 한계를 역산하고 전체 분모에 맞춰 환산한다. 동시 주문 1건에서는 한정 재고가 한 단위라 차이의 범위가 설계상 0으로 고정된다. [Hoeffding, 1963](https://doi.org/10.1080/01621459.1963.10500830)

```powershell
foreach ($ap2ExpansionSeed in 20261214,20261215,20261216,20261217) {
  $ap2Run = "results/ap2-multiseed/seed-$ap2ExpansionSeed.json"
  python -B -m experiments.independent_ap2_load --levels 1 4 8 16 32 --repetitions 4 --seed $ap2ExpansionSeed --output $ap2Run
  if ($LASTEXITCODE -ne 0) { throw "AP2 run failed for seed $ap2ExpansionSeed" }
}
$ap2ExpandedRuns = Get-ChildItem results/ap2-multiseed/seed-*.json | ForEach-Object FullName
python -B -m experiments.independent_ap2_intervals @ap2ExpandedRuns --output results/ap2-multiseed/paper-table-expanded
```

확대 실험에서 새 주문 7,808건을 실행했다. 기존 5,856건을 합친 분석에서 재조회 오승인은 이행 불가 주문 2,548건 중 840건, 예약 오승인은 0건이었다. 동시 주문 4·8·16·32건에서 예약 오승인율의 95% 구간 상한은 각각 19.0%에서 8.5%로 낮아졌다. 같은 부하의 쌍별 오승인율 차이는 −33.3%p (95% CI −33.3~−25.1%p)였다. 모든 부하의 보류율, 승인 p95 및 구간도 `paper-table-expanded.tex`와 `paper-table-expanded.json`에 담았다.

### 예약 오승인율 상한 5% 목표

동시 주문 `c`가 4·8·16·32일 때, 재고 조건당 `b`개의 버스트 쌍 중 양수 오승인 분모를 갖는 조건은 빈 재고와 한정 재고다. 예약 정책의 해당 버스트 수는 `2b`이고 두 조건의 버스트당 분모는 각각 `c`와 `c/2`다. 기존의 양측 95% 구간은 최대 버스트 분모 `c`를 사용하므로, 예약 오승인이 계속 0건이면 상한은 `(4/3) × (1 − 0.025^(1/(2b)))`이다. `b=48`의 상한은 5.0263%, `b=49`의 상한은 4.9256%다. 기존 28쌍에서 **재고 조건당 21쌍, 부하당 84쌍**을 더하면 목표를 충족하는 최소 표본이 된다. 이 계산은 부하별 구간에 적용된다.

새 시드 일곱 개에서 조건당 세 쌍씩 수집한다. 네 재고 조건을 모두 실행해 기존 조건 비중을 유지한다. 추가 실험의 대상은 동시 주문 4·8·16·32건이며, 동시 주문 1건은 기존 관측치로 보고한다. 모든 시드에서 같은 샌드박스 리비전과 15ms 응답 지연을 사용한다. 분석은 시드별로 선언된 부하 및 반복 수를 검증하고, 해당 부하를 실제 실행한 시드의 버스트 쌍만 사용한다.

```powershell
foreach ($ap2TargetSeed in 20261218,20261219,20261220,20261221,20261222,20261223,20261224) {
  $ap2Run = "results/ap2-multiseed/seed-$ap2TargetSeed.json"
  python -B -m experiments.independent_ap2_load --levels 4 8 16 32 --repetitions 3 --seed $ap2TargetSeed --output $ap2Run
  if ($LASTEXITCODE -ne 0) { throw "AP2 run failed for seed $ap2TargetSeed" }
}
$ap2TargetRuns = Get-ChildItem results/ap2-multiseed/seed-*.json | ForEach-Object FullName
python -B -m experiments.independent_ap2_intervals @ap2TargetRuns --output results/ap2-multiseed/paper-table-target-5pct
```

목표 실험에서 336쌍과 주문 10,080건을 추가했다. 누적 주문 23,744건에서 이행 불가 주문 4,438건 중 예약 오승인은 0건, 재조회 오승인은 1,470건이었다. 동시 주문 4·8·16·32건에서 각각 예약 오승인율의 양측 95% 구간 상한은 **4.9256%**, 쌍별 오승인율 차이(예약 − 재조회)는 **−33.33%p (95% CI −33.33~−28.50%p)**였다. `paper-table-target-5pct.tex`와 `paper-table-target-5pct.json`에 부하별 비율, 승인 p95, 분자·분모와 원시 결과 파일 해시를 기록했다.

## 오프라인 실험 재현

Node.js 22 이상에서 저장소 루트에서 실행한다. 실험은 Node.js 표준 라이브러리로 실행되며, API 키와 서브모듈 데이터가 필요 없다.

```text
node --test wallet/approval.test.mjs
node experiments/availability.mjs
node experiments/availability.mjs --seed cdv-pilot-v1 --trials-per-cell 50 --cache-max-age 30 --refresh-max-age 10
```

표준 출력의 JSON에 설정, 셀별 집계, 사례별 정답과 정책 판정이 포함된다. 동일 시드와 설정으로 동일한 결과를 생성한다. 로컬 보관 예시는 Windows PowerShell에서 `New-Item -ItemType Directory -Force results`를 실행한 뒤 `cmd.exe /d /c 'node experiments\availability.mjs > results\availability.json'`을 실행하면 된다.

## 방법

세 정책은 공통으로 장바구니의 SKU, 수량, 통화, 금액을 사용자 정책과 대조한다. 판매자별로 등록된 재고 발급자의 Ed25519 서명을 확인하고 증거의 장바구니 해시와 유효기간을 대조한다. 재조회는 현재 요청의 식별자와 요청 시작 시각도 확인한다. 검증에 필요한 증거가 없으면 보류한다. 아래에서 `t`는 합성 시간 단위다.

| 정책 | 승인에 사용한 증거 |
| --- | --- |
| `cached` | 최초 관측 증거를 서명된 유효기간 300t 동안 사용 |
| `max-age` | 동일한 증거에 지갑의 허용 연령 기본값 30t 추가 |
| `refresh` | 승인 요청에 해당하는 새 응답을 사용하고 허용 연령 기본값 10t 적용 |

재고는 시각 0에서 있고, 사례별로 최대 한 번 소진된다. 24개 셀은 승인 요청 시작 시각 `5/30/120t`, 응답 지연 `1/10t`, 130t 이내 소진 확률 `0.2/0.6`, 응답 불가 확률 `0/0.15`의 완전요인 조합이다. 소진이 예정되면 시점은 1~130t에서 균등하게 정한다. 정책 세 개는 같은 사례와 판정 시각을 공유한다. 재조회 응답은 요청을 보낸 시각의 재고를 보고하며, 요청 시작과 응답 도착 사이에 상태가 바뀔 수 있다. 합성 재고 타임라인의 판정 시점 상태가 정답이다. 시간 단위와 확률은 실측 추정치가 아니다.

- **오승인율**은 판정 시 재고가 없는 사례 중 승인한 비율이다.
- **정상 거래 보류율**은 판정 시 재고가 있는 사례 중 보류한 비율이다.
- JSON은 분자, 분모, 판정 사유와 `cached` 대비 쌍별 판정 변화를 보존한다. 분모가 0인 셀의 비율은 `null`이다. 전체 집계는 이 합성 시나리오 구성에 해당한다.

## 기본 파일럿 결과

시드 `cdv-pilot-v1`의 1,200개 사례에서 202건은 판정 시 재고가 없었고 998건은 재고가 있었다.

| 정책 | 오승인 | 정상 거래 보류 |
| --- | ---: | ---: |
| `cached` | 202/202 (100%) | 0/998 (0%) |
| `max-age` | 14/202 (6.9%) | 612/998 (61.3%) |
| `refresh` | 21/202 (10.4%) | 76/998 (7.6%) |

재조회 오승인은 응답 지연 1t에서 4/104건, 10t에서 17/98건이었다. 캐시 허용 연령을 5, 10, 30, 60, 130t로 바꾸면 오승인은 각각 0, 7, 14, 54, 202건이었고, 정상 거래 보류는 998, 805, 612, 252, 0건이었다. 기본 대조군의 100%는 모든 사례가 재고 있음으로 시작하고 관찰 기간에 캐시 유효기간이 만료되지 않는 설계에서 나온 값이다.

## 저널 투고까지 남은 검증

1. **판매자가 운영하는 샌드박스 검증.** 제3자 자체 호스팅 데모에서 확장해 판매자 소유의 재고·예약 API와 이벤트 로그로 같은 정책을 검증한다. 현재 독립 데모 실험에는 한 판매자와 한 SKU를 사용한다. [AP2 v0.2 체크아웃 예제](https://codelabs.developers.google.com/next26/adk-agent-commerce)
2. **부하와 운영 조건 확장.** 공통 SKU를 놓고 많은 주문을 동시에 실행해 할당 공정성, 경쟁 주문의 성공률, 예약 만료·해제, p50/p95와 시스템 처리량을 함께 측정한다. 클록 편차, 재입고, 부분 수량, 서비스 중단과 지연 간 상관을 추가한다.
3. **확증 실험을 사전등록.** 개발 데이터에서만 허용 연령과 타임아웃을 조정한다. 판매자나 재고 이벤트를 기준으로 분리한 검증 데이터에 정책을 고정하고, 동일한 주문에 대한 오승인율 및 정상 거래 보류율의 차이와 95% 신뢰구간을 보고한다. 같은 판매자에서 반복 측정하면 판매자 단위로 재표집한다. 최종 표본 수는 파일럿에서 추정한 대조군과의 쌍별 불일치율, 사전에 정한 최소 효과를 기준으로 정한다.
4. **평가 패키지 고정.** 실험 커밋, 서브모듈 버전, 런타임, 설정, 비식별 이벤트 로그와 결과 생성 명령을 묶고 제3자가 재실행할 수 있도록 한다. 본문의 주장 범위는 평가한 환경에서의 승인 판단으로 한정한다. [ACM Artifact Review and Badging](https://prod-www.acm.bloomreach.cloud/publications/policies/artifact-review-and-badging-current)

프로토타입은 정직한 재고 발급자, 로컬 시계, 지갑 내부에서 구성된 사용자 정책과 요청 상태를 가정한다. 키는 실행마다 생성한다. 샌드박스의 조건별 비중과 인위적 서버 지연은 실험 설계값이다.

# 재현성 기록 (AI 1차, 2026-12-09)

## 1. 환경
| 항목 | 값 |
|---|---|
| AP2 | `C:\ct\external\ap2_upstream\AP2`, `e1ea56db72a6385bce3e5c1112b3a56ce60acb43`(v0.2.0). 수정 없음. `git status` 깨끗함 |
| Python (AP2 venv) | 3.13.3, `C:\ct\external\ap2_upstream\.venv\Scripts\python.exe` |
| 주요 패키지 | fastmcp 3.1.0, mcp 1.26.0, google-adk 1.28.0, jwcrypto 1.5.6, litellm 1.82.6, openai 3.62.2 |
| LLM (P) | gpt-6-luna, 모든 비교군 같은 설정. 호출 원장: `results/exp2p_pilot/ledger.jsonl` |
| OS | Windows 11. 루프백 포트: 상태 서버 8090, 정산 프록시 8083, 처리기 8093, exp5i 8191–8192 |
| 시스템 Python | 3.13.3. exp5g는 표준 라이브러리만 쓴다. exp5f/5h/5i는 jwcrypto가 필요하므로 AP2 venv로 실행한다. |

## 2. 실행 명령 ($0, 저장소 `C:\agentic-wallet-security\cdv-wallet\ap2_revision\`에서)
```
VENV=/c/ct/external/ap2_upstream/.venv/Scripts/python.exe
EXP5F_OUT=exp5f_prereq_rerun_variantkey $VENV harness/exp5f_prereq.py   # 범위 판정, R3n, 재개, AP2 제약 검사
python harness/exp5g_mechanism.py --reps 400 --seed 20261209            # 메커니즘 비교 (결정적)
$VENV harness/exp5h_registry_bmc.py --depth 4 --walks 20000 --out results/exp5h_registry_bmc_v2
$VENV harness/exp5i_faults.py --n 20 --trials 200 --w 0.44 --seed 20261209
```
- 모든 스크립트는 출력 폴더가 이미 있으면 멈춘다(`exist_ok=False`). 기존 결과는 덮어쓰지 않는다. 다시 실행하려면 `--out`이나 `EXP5F_OUT`으로 새 폴더를 준다.
- **결정성**
  - exp5g는 대본·조건별 문자열 seed를 쓴다. 같은 입력이면 같은 출력이 나온다.
  - exp5h도 같은 seed면 같은 경로가 나온다. 단, 서명 바이트는 실행마다 다르고 판정은 같다.
  - **exp5i는 스레드와 실제 시간을 쓰므로 수치가 실행마다 조금 달라진다.** 비율과 결론(단일 확인 대 재확인)은 재현되지만 정확한 개수는 재현되지 않는다.

## 3. 결과 폴더와 코드 해시 (작업 사본 기준 sha256)
| 결과 | 코드 | sha256(앞 12자리) |
|---|---|---|
| `results/exp5f_prereq/`(키 통일 전), `results/exp5f_prereq_rerun_variantkey/`(키 통일 후, 전부 통과) | `harness/exp5f_prereq.py`, `harness/scope_policy.py` | scope_policy `ab11570b37aa` |
| `results/exp5g_mechanism/` | `harness/exp5g_mechanism.py`, `harness/scripts_spec.py` | `f9357a2194e0`, `a1b0635341ce` |
| `results/exp5h_registry_bmc/`(v1: 보류 요청 연산 없음), `results/exp5h_registry_bmc_v2/` | `harness/exp5h_registry_bmc.py`, `harness/eds_registry.py` | `6ee76d934bd1`, `f8e9d960953d` |
| `results/exp5i_faults/` | `harness/exp5i_faults.py`, `harness/r3n_status.py` | `02cf51121d1b`, `5a266a2c8515` |
| `results/exp2p_pilot/` (P, 50회, $0.7331) | `harness/exp2p_driver.py` | `d2d2c6580907` |

- 해시는 작업 사본 기준이다. 작업 사본은 CRLF, git은 LF일 수 있으므로 커밋 뒤에는 `git ls-files -s`의 blob 해시로 다시 고정한다.

## 4. 기록되는 것과 저장소에 올리지 않는 것
- **실행마다 기록**: 운전기 사건 로그(`events.jsonl`), 위임·상태 기록, CP/상점/처리기 로그, LLM 원장(호출·토큰·비용), 비교군 순서와 seed
- **올리지 않는 것** (`.gitignore`: `ap2_revision/results/**/runs/`, `**/temp-db/`, `**/logs/`)
  - 원본 실행 로그, 임시 DB
  - 테스트용 서명 키: 실행마다 메모리에서 생성하며, 파일로 남기지 않는다.
  - API 키
- 연구자 봉인 대본 문구는 저장소의 라벨 표(`scripts_spec.py`)와 따로 보관한다.

## 5. 본 실험 전에 동결할 것 (EVALUATION_PROTOCOL_v4 §6)
- 운전기 v4, 파서·감지기, Adapted 규칙 파일, 대본 문구(S01–S36)의 sha256
- 비교군 순서 무작위화 seed(대본 × 반복마다)
- 분석 스크립트: 결과를 보기 전에 커밋한다.
- 유료 실행은 계획 파일의 sha256을 연구자가 승인한 뒤에만 시작한다.

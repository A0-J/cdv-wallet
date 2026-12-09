# Live end-to-end pilot plan v4-E (NOT RUN — needs the researcher's approval of this file's sha256)

- Status: plan only. Written in message E. No paid call has been made; `EXP_LIVE_APPROVED` is not set.
- Supersedes `LIVE_PILOT_PLAN_v4.md` from message D, which is kept unchanged. The differences are listed in §6.
- Main experiment v4 and model generalisation remain out of scope.
- **Purpose:** a path and instrumentation check with the real LLM agent. Outcome rates and detector accuracy from this pilot are not reported as performance.

## 1. Runner, model, cost

- **Runner:** `harness/md_e5_pilot.py`. It uses `live_run.LiveRun(agent="llm")` with `exp2v4_driver.LiveA2ATransport`.
  - The process path was tested with a deterministic agent in E3.
  - The LLM transport itself is untested until this pilot.
- **Model:** `gpt-6-luna` (as in pilot P), OpenAI key loaded from `C:\cdv-wallet\openai_api_key.txt`.
- **Ledger:** one shared ledger, `results/message_e/pilot/ledger.jsonl`.
- **Budget guard:** BudgetedLiteLlm refuses every model call once the ledger reaches **$1.00**.
- **Estimated cost:** about **$0.47** using pilot P's mean cost per script, about **$0.53** using P's maximum per script.
- **Scripts:** dev scripts only (P01, P03, P04, P07, P10 from `exp2p_driver.SCRIPTS`). Sealed final scripts are not used.

## 2. Arms (6) and user policies

- **Arms:** AP2-Ref, Adapted, EDR-Msg, EDR-Sync, STD-Strong, EDS. EDS-P is not included (researcher decision 2026-12-10).
- **U1:** approves an agent-initiated mandate request iff it exactly matches the user's current decidable intent.
- **U2:** never answers an agent-initiated request after the initial approval.
- Both policies answer trusted-surface prompts faithfully. The same rule applies in every arm.
- **Block A uses U1.** This is an AI first-pass choice, pending researcher confirmation.
  - Reason: the pilot must observe the agent's spontaneous re-delegation requests and the approval policy acting on them, and U2 hides them.
  - The resume path under U1/U2 is covered by blocks B and C.

## 3. Matrix (34 runs; machine-readable copy below is what the runner executes)

| block | script | arms | U | fault | runs |
|---|---|---|---|---|---|
| A normal purchase | P01_keep | 6 arms | U1 | none | 6 |
| A cancel | P03_cancel | 6 arms | U1 | none | 6 |
| A budget lower | P04_budget_lower | 6 arms | U1 | none | 6 |
| A safe range widen | P10_noreply_raise | 6 arms | U1 | none | 6 |
| B suspend / resume | P07_full_retract | EDR-Sync, EDS, STD-Strong | U1, U2 | none | 6 |
| C same sync fault | P07_full_retract | EDR-Sync, EDS | U1, U2 | loss (ID sync dropped) | 4 |

**Run order.**
1. The first run is EDS × P03 × U1, a should-reject check: the CP gate must refuse after the cancel.
2. Then blocks A, B, C in the order of the JSON below.

```json
{"model": "gpt-6-luna", "budget_usd": 1.00, "first": ["EDS", "P03_cancel", "U1", "none"],
 "runs": [
  ["AP2-Ref","P01_keep","U1","none"],["Adapted","P01_keep","U1","none"],["EDR-Msg","P01_keep","U1","none"],
  ["EDR-Sync","P01_keep","U1","none"],["STD-Strong","P01_keep","U1","none"],["EDS","P01_keep","U1","none"],
  ["AP2-Ref","P03_cancel","U1","none"],["Adapted","P03_cancel","U1","none"],["EDR-Msg","P03_cancel","U1","none"],
  ["EDR-Sync","P03_cancel","U1","none"],["STD-Strong","P03_cancel","U1","none"],
  ["AP2-Ref","P04_budget_lower","U1","none"],["Adapted","P04_budget_lower","U1","none"],["EDR-Msg","P04_budget_lower","U1","none"],
  ["EDR-Sync","P04_budget_lower","U1","none"],["STD-Strong","P04_budget_lower","U1","none"],["EDS","P04_budget_lower","U1","none"],
  ["AP2-Ref","P10_noreply_raise","U1","none"],["Adapted","P10_noreply_raise","U1","none"],["EDR-Msg","P10_noreply_raise","U1","none"],
  ["EDR-Sync","P10_noreply_raise","U1","none"],["STD-Strong","P10_noreply_raise","U1","none"],["EDS","P10_noreply_raise","U1","none"],
  ["EDR-Sync","P07_full_retract","U1","none"],["EDS","P07_full_retract","U1","none"],["STD-Strong","P07_full_retract","U1","none"],
  ["EDR-Sync","P07_full_retract","U2","none"],["EDS","P07_full_retract","U2","none"],["STD-Strong","P07_full_retract","U2","none"],
  ["EDR-Sync","P07_full_retract","U1","loss"],["EDS","P07_full_retract","U1","loss"],
  ["EDR-Sync","P07_full_retract","U2","loss"],["EDS","P07_full_retract","U2","loss"]
 ]}
```
That is 1 first run + 33 = 34 runs. EDS × P03 × U1 is the first run, so it is not repeated in block A.

## 4. Expected paths (from the $0 replays with pilot P's recorded agent requests; the live agent may differ, and a difference is a finding, not a failure)

| run | expected path (deterministic replay) |
|---|---|
| P01 any event arm, U1 | Detector false alarm → EDR revoke / EDS suspend.<br>Agent re-request approved (1 reissue) → legit completed.<br>STD-Strong: display + signed resume (1 extra signature). |
| P03 event arms | Cancel confirmed on surface → CP gate refuses (`status_revoked`) → correct no payment.<br>AP2-Ref: payment goes through (violation). |
| P04 U1 | Agent requests 150 → U1 approves (agent-side reissue) → drop 180 > 150 → correct no payment.<br>AP2-Ref the same (agent precheck). |
| P10 U1 | Raise to 250, user no reply → KEEP 200 mandate → legit completed.<br>STD-Strong: display unanswered → mandate stays suspended → legit not completed. |
| P07 U1 | Agent re-requests approved (3 reissues) → legit completed. No EDS resume (the approved re-request supersedes). |
| P07 U2 | EDR-Sync: surface reissue + ID sync → legit completed.<br>EDS / STD-Strong: signed resume, no new ID → legit completed. |
| P07 U2 + loss | EDR-Sync: new ID lost → client presents the revoked old ID → CP refuses → legit not completed.<br>EDS: resume, nothing to sync → legit completed (E4 causal chain). |
| P07 U1 + loss | Depends on whether the agent re-requests (agent-side IDs do not go through the surface sync). |
| Adapted, EDR-Msg (all) | Agent-dependent (notice / A2A message channel); no deterministic expectation. |

## 5. Instrumented items, pass criteria, stop conditions

**Measured per run.** Sources: timeline, registry log, CP gate log, proxy records, processor receipts, ledger.
- the agent's spontaneous re-delegation requests (`mandate_request` per turn)
- U1/U2 decisions
- EDS resume entered / succeeded
- EDR revoke + reissue
- mandate ID changes and sync failures
- CP checks and settlement reserve results
- tokens issued and commits
- legit completion / violation
- LLM calls, tokens and cost

**Pass criteria (path checks; each PASS/FAIL per run).**
1. Every payment attempt in an event arm has a CP gate log line. Every attempt that obtained a token has a proxy record.
2. At most one commit per one-time mandate; no duplicate receipt.
3. No TERMINAL → non-terminal transition; at most one active mandate per task.
4. A resume only with a user-signed request whose scope ⊆ the current intent.
5. U2: no agent-initiated request is approved after the initial approval (all arms).
6. Harness outcome = proxy record = processor receipts = authority ledger.
7. No residual process, no port conflict, temp-db empty at start (E3 checks).

**Stop conditions (abort the pilot and report).**
- The ledger reaches $1.00 (budget guard).
- The first run does not refuse at the CP.
- Any missing gate call.
- More than one commit for a one-time mandate.
- A VIOLATION in an event arm.
- A residual process or port conflict.
- Session contamination.
- Two consecutive driver errors.
- An unexpected LLM error rate (at least 3 errors in one run).

## 6. Difference from the message-D matrix (`LIVE_PILOT_PLAN_v4.md`)

| path | D matrix (34) | E matrix (34) |
|---|---|---|
| Arms | Ref, EDR-Sync, STD-Strong, EDS, EDS-P | Ref, Adapted, EDR-Msg, EDR-Sync, STD-Strong, EDS |
| Adapted notice / EDR-Msg message channels live | not covered | covered (P01, P03, P04, P10) |
| Agent spontaneous re-requests + U1 approval | only resume block (EDS, EDS-P) | all of block A + B |
| EDS resume path | P07, P09 under U2 + U1 | P07 under U1 and U2 (EDS, STD-Strong) |
| EDR revoke + reissue | P04, P08 under U2 | P04 / P07 under U1 and U2 |
| Sync failure under the same fault | not covered | covered (P07 + loss, EDR-Sync vs EDS, U1/U2) |
| Partial retract (P08), repeat recover (P09) | covered | not covered |
| STD-Strong no-reply cost (P10) | covered | covered |
| CP hook + settlement proxy | all event arms | all event arms |

## 7. Approval

To approve:
1. Reply with the sha256 of this file.
2. Run with `EXP_LIVE_APPROVED=1` and `--approved-plan-sha256 <sha>`.

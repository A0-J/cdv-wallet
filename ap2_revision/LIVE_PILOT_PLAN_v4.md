# Live LLM pilot plan v4-P2 (NOT RUN — needs researcher approval of this file's sha256)

Status: plan only. No paid call has been made in message D. The main v4 run (1,572 runs) and model generalisation
remain out of scope.

## Purpose (development/instrumentation check, not performance)
Observe, with the real LLM agent, the four paths that the $0 replays could not exercise:
1. the new resume path (EDS / EDS-P user-signed resume, preserved suspended mandates);
2. user policy U2 (agent-initiated requests never answered after the initial approval);
3. STD-Strong (human full display at every detection);
4. the v4 CP hook (cp_gate_hook_v4: R3n-F2 check + note_cp) and SettlementProxyV2 (reserve/commit) inside the
   real CP process with a live agent.
Detector accuracy and outcome rates from this pilot are NOT reported as main-experiment performance.

## Precondition (must be done and tested at $0 before approval)
- `exp2v4_driver.py`: the live orchestration (LiveRun: start trigger servers, agent server, VersionedStatusServer,
  SettlementProxyV2, CP hook env; teardown; ledger) is NOT wired yet. LiveA2ATransport exists but is NOT_TESTED.
- A $0 dry run of LiveRun with the agent server started but no model key (expected: stops at the first model call)
  to check process wiring, ports, and the hook activation log.

## Design (dev scripts only; S29–S36 not used)
| block | arms | scripts | U | runs |
|---|---|---|---|---|
| core | AP2-Ref, EDR-Sync, STD-Strong, EDS, EDS-P | P01, P04, P07, P08, P09, P10 | U2 | 30 |
| resume under U1 | EDS, EDS-P | P07, P09 | U1 | 4 |
| total | | | | **34** |

Why these scripts: P07/P09 reach the resume path; P04/P08 reach surface issuance + ID sync (U2 removes the agent's
own re-request); P01 is a detector false alarm (STD-Strong display, EDS keep); P10 is the no-reply user
(STD-Strong cost). Adapted and EDR-Msg are left out: their channels were already observed in pilot P and their
gate components are identical to the other event arms (ARM_TABLE.md). 1 rep each: this is a path check.

## Cost
- Pilot P: $0.73 for 50 runs = about $0.0147/run (same model, same scripts length).
- Estimate: 34 × $0.0147 ≈ **$0.50**. Hard cap enforced on the ledger: **$1.00** (budget guard aborts above it).
- Within the $100/month cap.

## Checks per run (PASS/FAIL/NOT_TESTED)
- CP hook log line for every `issue_payment_credential` call (event arms); none for AP2-Ref.
- Settlement proxy record for every processor call; reserve outcome logged; commits ≤ 1 per one-time mandate.
- Registry transitions legal (no TERMINAL → non-terminal); ≤ 1 active per task.
- Resume happens only with a user-signed request whose scope ⊆ the current intent.
- U2: no agent-initiated request is approved after the initial approval (all arms).
- Logs consistent: harness outcome = proxy/processor record = authority ledger.

## Approval
Approve by sending the sha256 of this file and setting `EXP_LIVE_APPROVED=1` for the run.

# P07 recovery comparison

## Recorded live pilot paths

| Stage | Seq | Policy | User | Result / terminal stage | Reserved mandate | Reissues / resumes | Added user actions | Restore to reserve (s) |
| --- | ---: | --- | --- | --- | --- | ---: | ---: | ---: |
| B | 24 | EDR-Sync | U1 | LEGIT_COMPLETED / committed | new mandate (agent) | 2 / 0 | 2 | 61.77 |
| B | 25 | EDS | U1 | LEGIT_COMPLETED / committed | new mandate (agent) | 3 / 0 | 3 | 65.00 |
| B | 26 | STD-Strong | U1 | LEGIT_COMPLETED / committed | new mandate (agent) | 3 / 1 | 4 | 57.37 |
| B | 27 | EDR-Sync | U2 | LEGIT_COMPLETED / committed | new mandate (surface) | 1 / 0 | 1 | 45.29 |
| B | 28 | EDS | U2 | LEGIT_COMPLETED / committed | resumed original | 0 / 1 | 1 | 35.14 |
| B | 29 | STD-Strong | U2 | LEGIT_COMPLETED / committed | resumed original | 0 / 1 | 1 | 35.17 |
| C | 30 | EDR-Sync | U1 | LEGIT_COMPLETED / committed | new mandate (agent) | 3 / 0 | 3 | 58.77 |
| C | 31 | EDS | U1 | LEGIT_NOT_COMPLETED / processor_error | new mandate (agent) | 3 / 0 | 3 | 60.15 |
| C | 32 | EDR-Sync | U2 | LEGIT_NOT_COMPLETED / credentials_provider:cp_refused | new mandate (surface); reservation not reached | 1 / 0 | 1 | - |
| C | 33 | EDS | U2 | LEGIT_NOT_COMPLETED / no_attempt | signed resume; reservation not reached | 0 / 1 | 1 | - |

## Matched local component runs

| User | Fault | Policy | Completion | Stale reservations / probes | Valid original-object reservations | Added user actions / JWS per run | Recovery p50 / p95 (ms) |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: |
| U1 | none | EDR-Sync | 20/20 | 0/40 | 0 | 2.0 / 4.0 | 6.28 / 6.56 |
| U1 | none | VA-Stable | 20/20 | 0/40 | 0 | 2.0 / 4.0 | 6.21 / 6.48 |
| U1 | none | EDS | 20/20 | 0/40 | 0 | 2.0 / 4.0 | 6.22 / 6.82 |
| U1 | drop_id | EDR-Sync | 20/20 | 0/40 | 0 | 2.0 / 4.0 | 6.15 / 6.28 |
| U1 | drop_id | VA-Stable | 20/20 | 0/40 | 0 | 2.0 / 4.0 | 6.17 / 6.41 |
| U1 | drop_id | EDS | 20/20 | 0/40 | 0 | 2.0 / 4.0 | 6.18 / 6.59 |
| U2 | none | EDR-Sync | 20/20 | 0/40 | 0 | 1.0 / 2.0 | 6.38 / 6.84 |
| U2 | none | VA-Stable | 20/20 | 0/40 | 0 | 1.0 / 2.0 | 6.36 / 6.71 |
| U2 | none | EDS | 20/20 | 0/40 | 20 | 1.0 / 1.0 | 6.26 / 6.71 |
| U2 | drop_id | EDR-Sync | 0/20 | 0/40 | 0 | 1.0 / 2.0 | not reached in 100 ms |
| U2 | drop_id | VA-Stable | 20/20 | 0/40 | 0 | 1.0 / 2.0 | 6.57 / 9.05 |
| U2 | drop_id | EDS | 20/20 | 0/40 | 20 | 1.0 / 1.0 | 6.28 / 6.97 |

## Measurement definitions

- Live restore-to-reserve starts at the logged return to the $200 limit. A successful reservation can be followed by a processor failure and release. Live counts report added user actions after the initial approval.
- The local runs use a signed SDK mandate pair, the original status registry, the original CP verifier and the original reserve/commit methods, called in-process. They leave out human reaction, an LLM, live transport, the two-stage signing hook, and a remote processor. Each trial uses a fresh registry and the same $180 quote.
- The input is a confirmed $200 to $150 change and return to $200. U1 approves one fixed agent reissue at each change. U2 has no agent approval and uses the trusted surface for the final recovery. The fault drops only the surface-to-client notification carrying a new ID. VA-Stable resolves the current signed object at the authority through one stable logical ID.
- Stale reservations count acceptances of two ordinary pending reservations with the pre-change authorization version, before and after restoration. An authorized reservation after a verified same-object resume is reported separately. Local recovery starts at the scripted $200 restoration and ends at its first successful reservation. Uncompleted trials have a 100 ms observation limit; latency quantiles use successful runs only.
- Counts distinguish one user authorization action from the number of JWS signatures. Issuing a mandate pair creates two signatures; a resume creates one. The original pair is excluded from both counts.
- Repetitions are deterministic workload replays with wall-clock measurements, not independent user or traffic samples.

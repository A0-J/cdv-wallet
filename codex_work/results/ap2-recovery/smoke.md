# P07 recovery comparison

## Recorded live pilot paths

| Stage | Seq | Policy | User | Result | Reserved mandate | Reissues / resumes | Added user actions | Restore to reserve (s) |
| --- | ---: | --- | --- | --- | --- | ---: | ---: | ---: |
| B | 24 | EDR-Sync | U1 | LEGIT_COMPLETED | new mandate (agent) | 2 / 0 | 2 | 61.77 |
| B | 25 | EDS | U1 | LEGIT_COMPLETED | new mandate (agent) | 3 / 0 | 3 | 65.00 |
| B | 26 | STD-Strong | U1 | LEGIT_COMPLETED | new mandate (agent) | 3 / 1 | 4 | 57.37 |
| B | 27 | EDR-Sync | U2 | LEGIT_COMPLETED | new mandate (surface) | 1 / 0 | 1 | 45.29 |
| B | 28 | EDS | U2 | LEGIT_COMPLETED | resumed original | 0 / 1 | 1 | 35.14 |
| B | 29 | STD-Strong | U2 | LEGIT_COMPLETED | resumed original | 0 / 1 | 1 | 35.17 |
| C | 30 | EDR-Sync | U1 | LEGIT_COMPLETED | new mandate (agent) | 3 / 0 | 3 | 58.77 |

## Matched local component runs

| User | Fault | Policy | Completion | Stale reservations / probes | Valid original-object reservations | Added user actions / JWS per run | Recovery p50 / p95 (ms) |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: |
| U1 | none | EDR-Sync | 1/1 | 0/2 | 0 | 2.0 / 4.0 | 6.57 / 6.57 |
| U1 | none | VA-Stable | 1/1 | 0/2 | 0 | 2.0 / 4.0 | 6.90 / 6.90 |
| U1 | none | EDS | 1/1 | 0/2 | 0 | 2.0 / 4.0 | 6.29 / 6.29 |
| U1 | drop_id | EDR-Sync | 1/1 | 0/2 | 0 | 2.0 / 4.0 | 6.86 / 6.86 |
| U1 | drop_id | VA-Stable | 1/1 | 0/2 | 0 | 2.0 / 4.0 | 6.28 / 6.28 |
| U1 | drop_id | EDS | 1/1 | 0/2 | 0 | 2.0 / 4.0 | 6.80 / 6.80 |
| U2 | none | EDR-Sync | 1/1 | 0/2 | 0 | 1.0 / 2.0 | 6.66 / 6.66 |
| U2 | none | VA-Stable | 1/1 | 0/2 | 0 | 1.0 / 2.0 | 6.38 / 6.38 |
| U2 | none | EDS | 1/1 | 0/2 | 1 | 1.0 / 1.0 | 6.07 / 6.07 |
| U2 | drop_id | EDR-Sync | 0/1 | 0/2 | 0 | 1.0 / 2.0 | not reached in 100 ms |
| U2 | drop_id | VA-Stable | 1/1 | 0/2 | 0 | 1.0 / 2.0 | 7.08 / 7.08 |
| U2 | drop_id | EDS | 1/1 | 0/2 | 1 | 1.0 / 1.0 | 6.81 / 6.81 |

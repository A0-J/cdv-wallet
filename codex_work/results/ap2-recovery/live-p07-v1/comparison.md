# P07 U2 AP2 sandbox retest

| ID update fault | Policy | Runs | Reserved | Processor commit | Order completed | Error / gate reason |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| none | EDR-Sync | 1 | 1/1 | 1/1 | 1/1 | active |
| none | VA-Stable | 1 | 1/1 | 1/1 | 1/1 | active |
| none | EDS | 1 | 1/1 | 1/1 | 1/1 | active |
| loss | EDR-Sync | 1 | 0/1 | 0/1 | 0/1 | status_check_failed_at_cp, status_revoked |
| loss | VA-Stable | 1 | 1/1 | 1/1 | 1/1 | active |
| loss | EDS | 1 | 1/1 | 1/1 | 1/1 | active |

U2 uses the original scripted user policy and recorded dialogue. The merchant, credential provider, settlement proxy and payment processor are the actual AP2 sample processes. Checkout and payment presentations receive the same verified merchant checkout object through deterministic code.

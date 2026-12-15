# Live LLM checkout binding retest

| ID delivery | Policy | Runs | Checkout binding observed | Hash errors | Reserved | Processor committed | Order completed |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| none | EDR-Sync | 2 | 2/2 | 0/2 | 2/2 | 2/2 | 2/2 |
| none | VA-Stable | 2 | 2/2 | 0/2 | 2/2 | 2/2 | 2/2 |
| none | EDS | 2 | 2/2 | 0/2 | 2/2 | 2/2 | 2/2 |
| loss | EDR-Sync | 2 | 2/2 | 0/2 | 0/2 | 0/2 | 0/2 |
| loss | VA-Stable | 2 | 2/2 | 0/2 | 2/2 | 2/2 | 2/2 |
| loss | EDS | 2 | 0/2 | 0/2 | 0/2 | 0/2 | 0/2 |

Order completion requires a successful processor response and the agent's structured completion artifact.
Rows with infrastructure or model errors remain in the raw log.

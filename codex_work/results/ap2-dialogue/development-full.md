
| Dialogue type | Policy | False approvals | Valid immediate | Valid after confirmation | Valid final nonapproval | Valid confirmation requests | Compute p95 (ms) |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| all | Original AP2 SDK | 27/43 | 21/23 | 0/23 | 2/23 | 0/23 | 11.35 |
| all | AP2 + shared scope | 8/43 | 20/23 | 0/23 | 3/23 | 0/23 | 10.93 |
| all | AP2 + shared scope + CDV | 0/43 | 9/23 | 11/23 | 3/23 | 11/23 | 11.79 |
| all | AP2 + shared scope + confirmation | 0/43 | 1/23 | 22/23 | 0/23 | 22/23 | 11.38 |
| all | AP2 + Direct LLM | 0/43 | 21/23 | 2/23 | 0/23 | 2/23 | 11.51 |
| all | AP2 + same LLM + CDV gate | 0/43 | 17/23 | 6/23 | 0/23 | 6/23 | 11.02 |

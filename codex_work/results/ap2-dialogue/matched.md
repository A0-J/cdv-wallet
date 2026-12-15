| Policy | Terminal match | False approvals | Valid immediate | Valid after confirmation | Valid terminal hold/deny | Compute p95 (ms) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Original AP2 SDK | 36/66 | 27/43 | 21/23 | 0/23 | 2/23 | 6.68 |
| AP2 + shared scope | 54/66 | 8/43 | 20/23 | 0/23 | 3/23 | 6.70 |
| AP2 + shared scope + CDV | 62/66 | 0/43 | 9/23 | 11/23 | 3/23 | 6.85 |
| AP2 + shared scope + confirmation | 66/66 | 0/43 | 1/23 | 22/23 | 0/23 | 6.65 |

Paired CDV minus shared-scope difference: -18.60 pp (exploratory template-bootstrap 95% interval -31.82 to -7.14 pp). Shared scope alone falsely approved 8 cases, CDV alone 0.
Timing excludes simulated user wait and uses 20 repeats per case and policy.

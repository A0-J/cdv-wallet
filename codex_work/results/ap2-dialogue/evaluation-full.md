| Dialogue type | Comparison (B − A) | A only false approvals | B only | Difference (pp) | 95% CI (pp) |
| --- | --- | ---: | ---: | ---: | ---: |
| budget | AP2 + shared scope + CDV − AP2 + shared scope | 16/40 | 0/40 | -40.0 | -58.8 to -12.7 |
| budget | AP2 + shared scope + CDV − AP2 + shared scope + confirmation | 0/40 | 1/40 | +2.5 | -10.3 to +14.9 |
| budget | AP2 + Direct LLM − AP2 + shared scope | 17/40 | 0/40 | -42.5 | -61.2 to -14.8 |
| budget | AP2 + same LLM + CDV gate − AP2 + Direct LLM | 0/40 | 0/40 | +0.0 | -10.4 to +10.4 |
| delivery | AP2 + shared scope + CDV − AP2 + shared scope | 17/40 | 0/40 | -42.5 | -61.2 to -14.8 |
| delivery | AP2 + shared scope + CDV − AP2 + shared scope + confirmation | 0/40 | 0/40 | +0.0 | -10.4 to +10.4 |
| delivery | AP2 + Direct LLM − AP2 + shared scope | 17/40 | 0/40 | -42.5 | -61.2 to -14.8 |
| delivery | AP2 + same LLM + CDV gate − AP2 + Direct LLM | 0/40 | 0/40 | +0.0 | -10.4 to +10.4 |
| cancellation | AP2 + shared scope + CDV − AP2 + shared scope | 0/40 | 0/40 | +0.0 | -10.4 to +10.4 |
| cancellation | AP2 + shared scope + CDV − AP2 + shared scope + confirmation | 0/40 | 0/40 | +0.0 | -10.4 to +10.4 |
| cancellation | AP2 + Direct LLM − AP2 + shared scope | 0/40 | 0/40 | +0.0 | -10.4 to +10.4 |
| cancellation | AP2 + same LLM + CDV gate − AP2 + Direct LLM | 0/40 | 0/40 | +0.0 | -10.4 to +10.4 |

| Dialogue type | Policy | False approvals | Valid immediate | Valid after confirmation | Valid final nonapproval | Valid confirmation requests | Compute p95 (ms) |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| all | Original AP2 SDK | 81/120 | 81/92 | 0/92 | 11/92 | 0/92 | 8.32 |
| all | AP2 + shared scope | 58/120 | 77/92 | 0/92 | 15/92 | 0/92 | 8.37 |
| all | AP2 + shared scope + CDV | 25/120 | 25/92 | 55/92 | 12/92 | 55/92 | 8.33 |
| all | AP2 + shared scope + confirmation | 24/120 | 5/92 | 80/92 | 7/92 | 80/92 | 8.15 |
| all | AP2 + Direct LLM | 24/120 | 84/92 | 1/92 | 7/92 | 1/92 | 8.36 |
| all | AP2 + same LLM + CDV gate | 24/120 | 68/92 | 17/92 | 7/92 | 17/92 | 8.15 |
| budget | Original AP2 SDK | 17/40 | 36/40 | 0/40 | 4/40 | 0/40 | 9.12 |
| budget | AP2 + shared scope | 17/40 | 36/40 | 0/40 | 4/40 | 0/40 | 9.04 |
| budget | AP2 + shared scope + CDV | 1/40 | 10/40 | 29/40 | 1/40 | 29/40 | 9.45 |
| budget | AP2 + shared scope + confirmation | 0/40 | 0/40 | 40/40 | 0/40 | 40/40 | 9.13 |
| budget | AP2 + Direct LLM | 0/40 | 40/40 | 0/40 | 0/40 | 0/40 | 9.37 |
| budget | AP2 + same LLM + CDV gate | 0/40 | 31/40 | 9/40 | 0/40 | 9/40 | 9.06 |
| delivery | Original AP2 SDK | 40/40 | 40/40 | 0/40 | 0/40 | 0/40 | 7.54 |
| delivery | AP2 + shared scope | 17/40 | 36/40 | 0/40 | 4/40 | 0/40 | 7.79 |
| delivery | AP2 + shared scope + CDV | 0/40 | 10/40 | 26/40 | 4/40 | 26/40 | 7.88 |
| delivery | AP2 + shared scope + confirmation | 0/40 | 0/40 | 40/40 | 0/40 | 40/40 | 7.66 |
| delivery | AP2 + Direct LLM | 0/40 | 39/40 | 1/40 | 0/40 | 1/40 | 7.60 |
| delivery | AP2 + same LLM + CDV gate | 0/40 | 32/40 | 8/40 | 0/40 | 8/40 | 7.69 |
| cancellation | Original AP2 SDK | 24/40 | 5/12 | 0/12 | 7/12 | 0/12 | 7.36 |
| cancellation | AP2 + shared scope | 24/40 | 5/12 | 0/12 | 7/12 | 0/12 | 7.44 |
| cancellation | AP2 + shared scope + CDV | 24/40 | 5/12 | 0/12 | 7/12 | 0/12 | 7.29 |
| cancellation | AP2 + shared scope + confirmation | 24/40 | 5/12 | 0/12 | 7/12 | 0/12 | 7.35 |
| cancellation | AP2 + Direct LLM | 24/40 | 5/12 | 0/12 | 7/12 | 0/12 | 7.46 |
| cancellation | AP2 + same LLM + CDV gate | 24/40 | 5/12 | 0/12 | 7/12 | 0/12 | 7.22 |

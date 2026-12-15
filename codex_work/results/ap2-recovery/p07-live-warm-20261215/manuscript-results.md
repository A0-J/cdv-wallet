### Live AP2 timings with a persistent reissuance worker

We ran six matched P07 U2 pairs with GPT-6 Luna and the AP2 reference sandbox, three per ID setting. The prespecified schedule varied which policy ran first. Each trial used a fresh agent session and independently generated model responses. VA-Stable started its persistent issuance worker after the initial mandate had been activated. Median worker setup was 1.97 s under normal delivery and 1.94 s with loss enabled. Setup finished before the next dialogue turn and before any reported clock started. EDS used the existing authority process to resume its signed mandates.

**Table 10. Policy medians after initial issuance in the live AP2 sandbox.** The local recovery interval covers the reissue or resume operation after trusted-surface confirmation. Other intervals start at the recorded restoration of the $200 limit. Processor commitment and order time use the authority ledger and merchant response, respectively.

| ID setting | Policy | Initial issued / attempts | Orders / initial issued | Local recovery (ms) | To authority active (s) | To reservation (s) | To processor commit (s) | To order (s) |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Normal | VA-Stable | 3/4 | 3/3 | 66.80 | 16.36 | 50.79 | 51.27 | 51.28 |
| Normal | EDS | 3/3 | 3/3 | 2.61 | 16.19 | 50.40 | 50.88 | 50.89 |
| Loss enabled | VA-Stable | 3/3 | 3/3 | 71.86 | 14.78 | 53.63 | 54.14 | 54.15 |
| Loss enabled | EDS | 3/3 | 3/3 | 2.17 | 15.02 | 54.22 | 54.71 | 54.72 |

An initial VA-Stable attempt under normal delivery failed the mandate scope check. We retained the attempt and repeated that slot in a fresh session under the pre-issuance retry rule. All 12 trials that passed initial issuance reached reservation, processor commitment, and a final order. No checkout hash error was observed.

**Table 11. Mean within-pair savings with EDS (VA-Stable minus EDS).** Negative values indicate a longer interval with EDS. Cumulative differences are calculated within pairs and then averaged.

| ID setting | Pairs | Local recovery (ms) | To active (s) | To reservation (s) | To processor commit (s) | To order (s) | Orders faster with EDS |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Normal | 3 | 62.97 | −0.097 | −0.933 | −0.931 | −0.933 | 1/3 |
| Loss enabled | 3 | 63.87 | −0.411 | −0.850 | −0.855 | −0.856 | 1/3 |

EDS completed the local recovery operation sooner in all six live pairs. The mean savings were similar in scale to the 57.90 ms and 59.81 ms measured in the matched response replay. The replay's order-time improvement did not carry over consistently to live execution. Live pairwise order savings ranged from −3.66 to +1.24 s under normal delivery and from −4.66 to +6.11 s with loss enabled. The average difference in time to reservation was already close to the final order difference in each setting. This places most of the observed latency variation before reservation, where the live agent workflow is still in the measured interval.

These results support a local recovery saving in the tested implementation. The full transaction timings include independent model responses and use one scenario on a local sandbox with three pairs per setting. Neither policy sent a new logical ID during recovery, so the loss setting did not drop a message. The experiment cannot isolate the contribution of the local recovery saving to live order latency or estimate a production payment effect.

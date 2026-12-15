### Recovery with a persistent reissuance worker

We repeated the same six P07 U2 pairs from Table 6 with the same recorded LLM responses and execution order. After the initial mandate was active, VA-Stable started a local signing worker and loaded the provider key and cryptography backend. The worker remained alive through the replay and served reissuance through a local pipe. Readiness preceded the first replayed turn. VA-Stable still created two fresh mandates through the original prepare and activate path. EDS used the existing signed mandates and signed a resume authorization. All 12 trials reached processor commitment and returned a merchant order and receipt.

**Table 8. AP2 recovery with a prestarted VA-Stable worker.** Values are medians in milliseconds. The boundaries match Table 6. Worker preparation precedes the timed intervals.

| ID setting | Policy | Orders / trials | JWS signs / checks | Sign | Verify | Reissue or resume | Restore to order |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Normal | VA-Stable | 3/3 | 2 / 2 | 0.269 | 0.240 | 63.919 | 842.252 |
| Normal | EDS | 3/3 | 1 / 1 | 0.181 | 0.110 | 1.976 | 793.244 |
| Loss enabled | VA-Stable | 3/3 | 2 / 2 | 0.262 | 0.239 | 68.287 | 887.978 |
| Loss enabled | EDS | 3/3 | 1 / 1 | 0.186 | 0.105 | 2.245 | 778.862 |

**Table 9. Mean within-pair time saved by EDS (VA-Stable minus EDS, milliseconds).** The cold-worker order column reports the earlier replay from Table 7.

| ID setting | Pairs | JWS sign and verify | Other recovery work | Outside recovery | Warm-worker order | Cold-worker order |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Normal | 3 | 0.233 | 57.664 | −11.951 | 45.946 | 2231.314 |
| Loss enabled | 3 | 0.216 | 59.595 | 31.760 | 91.571 | 2190.046 |

With the worker prestarted, mean paired recovery savings were 57.90 ms under normal delivery and 59.81 ms with loss enabled. The VA-Stable worker took a median 1.91 s and 1.90 s to prepare outside the timed intervals. Median time spent inside the issuer during reissuance was 63.77 ms and 68.07 ms, respectively. The timed JWS calls accounted for less than 0.24 ms of the paired recovery savings in either setting. The remaining gap covers other work along the reissuance path, including mandate construction and the authority registration protocol.

EDS reached the final order sooner in all six pairs. The pairwise savings ranged from 27.97 to 62.85 ms under normal delivery and from 66.61 to 109.12 ms with loss enabled. Prestarting the VA-Stable worker reduced the earlier seconds-scale gap to tens of milliseconds in this replay. Both policies retained a stable logical ID and no notification was dropped, so the difference between settings does not measure a loss penalty. The comparison covers one fixed dialogue, one host, and a local sandbox processor. Its remaining order-time gap includes downstream timing variation and does not estimate the impact of reuse on live LLM or production payment latency.

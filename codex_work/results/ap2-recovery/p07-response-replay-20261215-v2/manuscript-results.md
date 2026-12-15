### Matched replay separates cryptographic work from recovery latency

We initialized and verified a fresh AP2 mandate before replaying the post-issuance turns from one successful P07 U2 live trace. Both policies consumed the same recorded dialogue responses and used the recorded checkout tool sequence with freshly generated sandbox objects. The replay excluded model inference, agent routing delays, and initial issuance from the timed intervals. We ran 12 trials in alternating policy orders across six matched pairs, three per ID setting. Every trial reached a processor commitment and returned a merchant order ID and receipt.

**Table 6. AP2 recovery and final order under matched response replay.** Times are medians in milliseconds. Signing and verification sum the observed JWS function durations within recovery. Recovery time starts at approval registration for VA-Stable and signed resume entry for EDS, after the scripted trusted-surface confirmation. It ends when each recovery path returns with active authority. Final order time starts at restoration of the $200 limit and ends when the merchant returns the order and receipt.

| ID setting | Policy | Orders / trials | JWS signs / checks | Sign | Verify | Reissue or resume | Restore to order |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Normal | VA-Stable | 3/3 | 2 / 2 | 2.893 | 0.231 | 2233.635 | 3063.431 |
| Normal | EDS | 3/3 | 1 / 1 | 0.181 | 0.114 | 2.116 | 805.965 |
| Loss enabled | VA-Stable | 3/3 | 2 / 2 | 2.900 | 0.231 | 2211.159 | 3000.132 |
| Loss enabled | EDS | 3/3 | 1 / 1 | 0.188 | 0.107 | 2.014 | 802.361 |

**Table 7. Mean within-pair time saved by EDS (VA-Stable minus EDS, milliseconds).** Each row's components add to the total before rounding. Negative values indicate a longer interval under EDS.

| ID setting | Pairs | JWS sign and verify | Other recovery work | Outside recovery | Restore to order |
| --- | ---: | ---: | ---: | ---: | ---: |
| Normal | 3 | 2.834 | 2211.340 | 17.140 | 2231.314 |
| Loss enabled | 3 | 2.843 | 2208.391 | -21.187 | 2190.046 |

The recorded JWS operations account for about 0.13% of the replay order-time difference in either setting. VA-Stable starts a fresh Python process for reissuance. The median interval from process launch to the signing module being ready was 1.96 s with normal delivery and 1.94 s with loss enabled. EDS resumes in the existing authority process. Most of the difference in this implementation came from avoiding reissuance work outside cryptography, especially process startup. The benchmark did not test a persistent reissuance worker.

Table 5 reported live paired median order-time savings of 3.26 s and 3.35 s. The replay shows that avoiding the current reissuance path can produce a seconds-scale difference while model output is fixed. The cryptographic saving itself was about 2.8 ms. These two experiments use different timing conditions, so the replay does not identify what fraction of the live difference was caused by mandate reuse. It uses one completed dialogue and a local sandbox processor. Neither stable-ID policy sent a new-ID notification in this flow.

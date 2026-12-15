## Mandate reuse under a stable logical ID

The P07 U2 experiment comprised 24 sandbox runs across three policies, two ID delivery conditions, and two workflows. Table 3 compares the 16 VA-Stable and EDS runs, with two replications per policy in each condition. All 16 reached reservation, processor commitment, and a final order. VA-Stable retained the logical ID and resolved a replacement signed mandate pair. EDS reactivated the same signed pair after verified reauthorization. The ID loss condition suppressed any new-ID notification. Both stable-ID policies completed without requiring that notification.

**Table 3. Approval, signing, and recovery costs for VA-Stable and EDS.** Counts are per run after initial issuance. Times are medians of two wall-clock observations from the logged restoration of the $200 limit. Activation is the authority's first active state for the usable mandate. Reservation is the first successful reservation recorded by the authority. Live timing includes agent orchestration.

| Workflow | ID delivery | Policy | Added user approvals | Added signatures | Restore to active | Restore to first reservation |
| --- | --- | --- | ---: | ---: | ---: | ---: |
| Fixed-input recovery | Normal | VA-Stable | 1 | 2 | 24.5 ms | 310.0 ms |
| Fixed-input recovery | Normal | EDS | 1 | 1 | 1.9 ms | 303.9 ms |
| Fixed-input recovery | Loss | VA-Stable | 1 | 2 | 18.7 ms | 293.7 ms |
| Fixed-input recovery | Loss | EDS | 1 | 1 | 1.9 ms | 308.8 ms |
| Live LLM | Normal | VA-Stable | 1 | 2 | 12.69 s | 39.61 s |
| Live LLM | Normal | EDS | 1 | 1 | 10.00 s | 37.74 s |
| Live LLM | Loss | VA-Stable | 1 | 2 | 12.53 s | 39.80 s |
| Live LLM | Loss | EDS | 1 | 1 | 11.75 s | 40.17 s |

Both policies recorded one initial user approval and one additional confirmation in every run. VA-Stable created two new provider signatures for the open Checkout and Payment Mandates. EDS produced one user-signed resume authorization and reused the existing mandate objects. The total count including initial issuance was four versus three. These counts cover provider mandate signatures and the user resume signature.

EDS reduced the recovery signing count from two to one in every condition. Median time to activation was lower for EDS in all four cells. The time to first reservation was lower with EDS under normal delivery and higher under ID loss in both workflows. With two observations per cell, the timing results are descriptive and do not establish a general latency advantage.

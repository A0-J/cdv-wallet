### Live AP2 timing from permission restoration to order completion

We ran 12 new trials on the AP2 reference sandbox with a live GPT-6 Luna agent, using the P07 script and U2 user policy. Under U2, agent-initiated requests after initial approval received no response, and the trusted surface could still request approval. Each ID-notification setting had three matched pairs. We randomized pair order and varied which policy ran first with a fixed seed (412607). Each policy ran first in three of the six pairs. VA-Stable and EDS used the same logical ID throughout recovery. VA-Stable signed replacement Checkout and Payment Mandates, while EDS reused the existing signed mandates and signed one resume authorization.

**Table 5. Live AP2 sandbox milestones after restoration of the $200 limit.** Time values are cumulative medians in seconds over the runs that reached each milestone. The clock starts when the harness records the restored scope. Activation is the authority's transition to active. Reservation is the first successful reservation at the authority. Processor commitment is the authority's recorded commit following the successful processor response. Order completion is the receipt of the merchant tool response with an order ID and checkout receipt. Completion denominators include all scheduled and started trials.

| ID setting | Policy | Orders / trials | Recovery signatures | To active | To reservation | To processor commit | To order |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Normal | VA-Stable | 3/3 | 2 | 12.11 | 40.49 | 40.99 | 41.00 |
| Normal | EDS | 3/3 | 1 | 10.36 | 37.27 | 37.74 | 37.75 |
| Loss enabled | VA-Stable | 2/3 | 2 | 11.75 | 39.44 | 39.93 | 39.94 |
| Loss enabled | EDS | 2/3 | 1 | 10.06 | 36.09 | 36.58 | 36.59 |

All ten trials with an initial mandate reached each subsequent milestone. The two trials without an initial mandate occurred in the same loss-enabled pair and ended before recovery. The agent produced no initial structured mandate request in the EDS trial. In the VA-Stable trial, the AP2 approval tool rejected malformed JSON in the initial mandate request. These attempts remain in the completion denominator. Paired latencies use the five pairs with both milestones observed.

EDS reached activation sooner in all five observed pairs. The median paired difference in time to order (EDS minus VA-Stable) was −3.26 s under normal delivery (range −3.57 to +2.01 s, EDS faster in two of three pairs) and −3.35 s with loss enabled (range −5.75 to −0.95 s, EDS faster in both pairs). Across the four cells, the median reservation-to-commit interval was 0.465–0.495 s, and the median commit-to-order interval was 0.009–0.010 s. The observed timing differences therefore appeared mainly before reservation.

The earlier 24-run evaluation tested recovery when a newly issued ID could be lost. In its live loss condition, EDR-Sync completed 0/2 orders, while VA-Stable and EDS each completed 2/2. The current timing comparison uses two stable-ID policies. Neither sends a new-ID notification during P07 recovery, so enabling loss drops zero messages. The fixed-input benchmark in Table 4 isolates the local work saved by reusing signed objects. In the live sandbox, EDS again saved one recovery signature per activated run, and most completed pairs favored EDS through final order. This pilot changes the entire recovery workflow and includes live model orchestration. Its small sample, single scenario, scripted user, and sandbox processor leave the contribution of signature savings to end-to-end latency unresolved.

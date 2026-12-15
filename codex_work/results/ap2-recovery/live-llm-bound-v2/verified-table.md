# Live LLM P07 U2 retest

| ID delivery | Policy | Runs | Merchant checkout captured | Corrected inputs | Hash errors | Reserved | Processor committed | Final order |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| none | EDR-Sync | 2 | 2/2 | 0 | 0/2 | 2/2 | 2/2 | 2/2 |
| none | VA-Stable | 2 | 2/2 | 0 | 0/2 | 2/2 | 2/2 | 2/2 |
| none | EDS | 2 | 2/2 | 0 | 0/2 | 2/2 | 2/2 | 2/2 |
| loss | EDR-Sync | 2 | 2/2 | 0 | 0/2 | 0/2 | 0/2 | 0/2 |
| loss | VA-Stable | 2 | 2/2 | 1 | 0/2 | 2/2 | 2/2 | 2/2 |
| loss | EDS | 2 | 0/2 | 0 | 0/2 | 0/2 | 0/2 | 0/2 |

Completed run logs analyzed: 12. Corrected inputs count tool calls. Other counts are per run.
Reservations and processor commits come from the authority/proxy. Final orders require a successful processor commit and the merchant complete_checkout tool response with an order ID and receipt. Agent completion artifacts and explicit receipt verification are logged separately.
Checkout hash errors include terminal checkout/hash binding failures observed in the tool trace or proxy.

## Separate diagnostic · EDS, ID loss

This run was added after the 12 planned observations because both planned EDS/loss runs stopped before checkout. It is outside the matrix above.

| Runs | Signed resume | Checkout binding observed | Hash errors | Reserved | Processor committed | Final order | Receipt verified |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 1/1 | 1/1 | 0/1 | 1/1 | 1/1 | 1/1 | 1/1 |

The first planned EDS/loss run was rejected during initial registration as `mandate_exceeds_approved_scope`. In the second, the agent provided no initial mandate request. Neither was exposed to the checkout binding check. In the first VA-Stable/loss run, the model copied the hash correctly but supplied a JWT with different bytes. The binding restored the merchant JWT; the order completed.

[Diagnostic verification](diagnostic-verified.json) · [Matrix log checks](quality-checks.json)


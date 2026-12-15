# Live AP2 sandbox timing after restoration

P07 U2, GPT-6 Luna. Three scheduled pairs per condition. Timing cells show median (min–max; measured runs), in seconds.

| ID notification condition | Policy | Initial issued / started | Activated / started | Reserved / started | Processor committed / started | Order completed / started | Recovery signatures |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| none | VA-Stable | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 2 |
| none | EDS | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 1 |
| loss | VA-Stable | 2/3 | 2/3 | 2/3 | 2/3 | 2/3 | 2 |
| loss | EDS | 2/3 | 2/3 | 2/3 | 2/3 | 2/3 | 1 |

## Cumulative time from restored intent

| ID notification condition | Policy | Authority active | First valid reservation | Processor committed | Merchant order |
| --- | --- | ---: | ---: | ---: | ---: |
| none | VA-Stable | 12.115 (11.739–13.363; 3) | 40.494 (37.650–40.845; 3) | 40.992 (38.119–41.311; 3) | 41.001 (38.128–41.319; 3) |
| none | EDS | 10.356 (9.954–10.801; 3) | 37.274 (37.269–39.650; 3) | 37.737 (37.734–40.125; 3) | 37.747 (37.743–40.135; 3) |
| loss | VA-Stable | 11.754 (11.470–12.039; 2) | 39.442 (37.562–41.321; 2) | 39.933 (38.063–41.804; 2) | 39.943 (38.073–41.814; 2) |
| loss | EDS | 10.061 (9.808–10.315; 2) | 36.087 (35.564–36.611; 2) | 36.583 (36.056–37.109; 2) | 36.592 (36.065–37.118; 2) |

## Time since the preceding milestone

| ID notification condition | Policy | Authority active | First valid reservation | Processor committed | Merchant order |
| --- | --- | ---: | ---: | ---: | ---: |
| none | VA-Stable | 12.115 (11.739–13.363; 3) | 27.481 (25.910–28.379; 3) | 0.469 (0.466–0.498; 3) | 0.009 (0.009–0.009; 3) |
| none | EDS | 10.356 (9.954–10.801; 3) | 27.320 (26.913–28.850; 3) | 0.465 (0.463–0.475; 3) | 0.009 (0.009–0.010; 3) |
| loss | VA-Stable | 11.754 (11.470–12.039; 2) | 27.687 (26.092–29.282; 2) | 0.492 (0.483–0.501; 2) | 0.010 (0.010–0.010; 2) |
| loss | EDS | 10.061 (9.808–10.315; 2) | 26.026 (25.756–26.296; 2) | 0.495 (0.492–0.498; 2) | 0.009 (0.009–0.009; 2) |

## Paired cumulative differences (EDS minus VA-Stable)

| ID notification condition | Authority active | First valid reservation | Processor committed | Merchant order | Faster final orders with EDS |
| --- | ---: | ---: | ---: | ---: | ---: |
| none | -1.759 (-3.409–-0.938; 3) | -3.225 (-3.571–2.001; 3) | -3.257 (-3.573–2.007; 3) | -3.257 (-3.572–2.007; 3) | 2/3 |
| loss | -1.693 (-2.231–-1.155; 2) | -3.354 (-5.757–-0.951; 2) | -3.350 (-5.747–-0.953; 2) | -3.351 (-5.748–-0.954; 2) | 2/2 |

The clock starts at the harness event accepting the restored $200 scope. Activation is the authority's active transition for the usable mandate. The first reservation is the authority's linearization timestamp. Processor commitment is the persisted authority commit following a successful processor response. Final order time is the shopping agent's receipt of the AP2 merchant tool response containing an order ID and receipt, corroborated by the transcript. Explicit receipt verification is tracked separately. The stages use the same host wall clock.

Each matched pair used the same scenario and notification setting in consecutive isolated sessions. Execution order and pair order were fixed before the first run. Timing summaries include observed stages with valid timestamps. All attempted runs remain in the completion denominators. Paired timing uses only pairs with both timestamps for the reported stage.

The loss setting suppresses a new logical ID notification if one is emitted. Both policies resolve recovery with the stable logical ID in this P07 flow, so no such notification is dropped. Recovery signing covers provider Checkout/Payment Mandate signatures and the user resume signature. Live timing includes the sandbox services and live LLM workflow.

# Live AP2 with a prestarted reissuance worker

Timing cells show median (min–max; count), in seconds. Stage times start at the restored $200 scope. The local recovery operation starts after the scripted trusted-surface confirmation.

| ID setting | Policy | Initial issued / attempts | Orders / initial issued | Local recovery | To active | To reservation | To processor commit | To order |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| none | VA-Stable | 3/4 | 3/3 | 0.067 (0.057–0.073; 3) | 16.360 (14.779–16.433; 3) | 50.793 (46.716–51.622; 3) | 51.269 (47.220–52.116; 3) | 51.276 (47.228–52.124; 3) |
| none | EDS | 3/3 | 3/3 | 0.003 (0.003–0.003; 3) | 16.185 (14.469–17.209; 3) | 50.401 (50.373–51.156; 3) | 50.878 (50.873–51.648; 3) | 50.886 (50.884–51.657; 3) |
| loss | VA-Stable | 3/3 | 3/3 | 0.072 (0.047–0.080; 3) | 14.776 (13.574–14.792; 3) | 53.633 (50.220–53.948; 3) | 54.138 (50.695–54.440; 3) | 54.147 (50.704–54.449; 3) |
| loss | EDS | 3/3 | 3/3 | 0.002 (0.002–0.002; 3) | 15.022 (14.323–15.031; 3) | 54.221 (47.834–58.295; 3) | 54.714 (48.332–58.793; 3) | 54.724 (48.340–58.803; 3) |

## Within-pair savings (VA-Stable minus EDS)

| ID setting | Local recovery | To active | To reservation | To processor commit | To order |
| --- | ---: | ---: | ---: | ---: | ---: |
| none | 0.064 (0.054–0.070; 3) | 0.248 (-2.430–1.892; 3) | -0.363 (-3.657–1.221; 3) | -0.379 (-3.653–1.239; 3) | -0.380 (-3.656–1.238; 3) |
| loss | 0.070 (0.044–0.078; 3) | -0.255 (-1.447–0.468; 3) | -4.002 (-4.661–6.114; 3) | -4.019 (-4.656–6.109; 3) | -4.020 (-4.656–6.109; 3) |

Means are useful for comparison to the recorded-response replay and are expressed here in milliseconds.

| ID setting | Local recovery | To active | To reservation | To processor commit | To order |
| --- | ---: | ---: | ---: | ---: | ---: |
| none | 62.966 (3) | -96.932 (3) | -932.944 (3) | -931.185 (3) | -932.879 (3) |
| loss | 63.868 (3) | -411.230 (3) | -849.779 (3) | -855.319 (3) | -855.817 (3) |

Eligibility requires successful initial issuance. Each slot retains all attempts and retries only pre-issuance misses. Post-issuance outcomes are kept on their first eligible attempt. Timing differences use both observations at the indicated endpoint. Worker initialization precedes the first post-issuance dialogue turn and is excluded from the reported intervals.

# Live AP2 sandbox timing after restoration

P07 U2, GPT-6 Luna. Three scheduled pairs per condition. Timing cells show median (min–max; measured runs), in seconds.

| ID notification condition | Policy | Initial issued / started | Activated / started | Reserved / started | Processor committed / started | Order completed / started | Recovery signatures |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| none | VA-Stable | 3/4 | 3/4 | 3/4 | 3/4 | 3/4 | 2 |
| none | EDS | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 1 |
| loss | VA-Stable | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 2 |
| loss | EDS | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 | 1 |

## Cumulative time from restored intent

| ID notification condition | Policy | Authority active | First valid reservation | Processor committed | Merchant order |
| --- | --- | ---: | ---: | ---: | ---: |
| none | VA-Stable | 16.360 (14.779–16.433; 3) | 50.793 (46.716–51.622; 3) | 51.269 (47.220–52.116; 3) | 51.276 (47.228–52.124; 3) |
| none | EDS | 16.185 (14.469–17.209; 3) | 50.401 (50.373–51.156; 3) | 50.878 (50.873–51.648; 3) | 50.886 (50.884–51.657; 3) |
| loss | VA-Stable | 14.776 (13.574–14.792; 3) | 53.633 (50.220–53.948; 3) | 54.138 (50.695–54.440; 3) | 54.147 (50.704–54.449; 3) |
| loss | EDS | 15.022 (14.323–15.031; 3) | 54.221 (47.834–58.295; 3) | 54.714 (48.332–58.793; 3) | 54.724 (48.340–58.803; 3) |

## Time since the preceding milestone

| ID notification condition | Policy | Authority active | First valid reservation | Processor committed | Merchant order |
| --- | --- | ---: | ---: | ---: | ---: |
| none | VA-Stable | 16.360 (14.779–16.433; 3) | 34.433 (31.937–35.189; 3) | 0.494 (0.476–0.503; 3) | 0.008 (0.008–0.008; 3) |
| none | EDS | 16.185 (14.469–17.209; 3) | 34.216 (33.164–36.687; 3) | 0.492 (0.476–0.499; 3) | 0.009 (0.008–0.012; 3) |
| loss | VA-Stable | 14.776 (13.574–14.792; 3) | 38.842 (35.443–40.374; 3) | 0.492 (0.475–0.504; 3) | 0.009 (0.008–0.009; 3) |
| loss | EDS | 15.022 (14.323–15.031; 3) | 39.190 (32.812–43.971; 3) | 0.497 (0.493–0.499; 3) | 0.009 (0.009–0.010; 3) |

## Paired cumulative differences (EDS minus VA-Stable)

| ID notification condition | Authority active | First valid reservation | Processor committed | Merchant order | Faster final orders with EDS |
| --- | ---: | ---: | ---: | ---: | ---: |
| none | -0.248 (-1.892–2.430; 3) | 0.363 (-1.221–3.657; 3) | 0.379 (-1.239–3.653; 3) | 0.380 (-1.238–3.656; 3) | 1/3 |
| loss | 0.255 (-0.468–1.447; 3) | 4.002 (-6.114–4.661; 3) | 4.019 (-6.109–4.656; 3) | 4.020 (-6.109–4.656; 3) | 1/3 |

The clock starts at the harness event accepting the restored $200 scope. Activation is the authority's active transition for the usable mandate. The first reservation is the authority's linearization timestamp. Processor commitment is the persisted authority commit following a successful processor response. Final order time is the shopping agent's receipt of the AP2 merchant tool response containing an order ID and receipt, corroborated by the transcript. Explicit receipt verification is tracked separately. The stages use the same host wall clock.

Each matched pair used the same scenario and notification setting in consecutive isolated sessions. Execution order and pair order were fixed before the first run. Timing summaries include observed stages with valid timestamps. All attempted runs remain in the completion denominators. Paired timing uses only pairs with both timestamps for the reported stage.

The loss setting suppresses a new logical ID notification if one is emitted. Both policies resolve recovery with the stable logical ID in this P07 flow, so no such notification is dropped. Recovery signing covers provider Checkout/Payment Mandate signatures and the user resume signature. Live timing includes the sandbox services and live LLM workflow.

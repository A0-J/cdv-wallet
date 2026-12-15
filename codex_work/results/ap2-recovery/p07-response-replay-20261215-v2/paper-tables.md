# P07 post-issuance AP2 replay

| ID setting | Policy | Completed | JWS sign, verify (count) | Sign | Verify | Reissue or resume | Restore to order |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| none | VA-Stable | 3/3 | 2, 2 | 2.893 | 0.231 | 2233.635 | 3063.431 |
| none | EDS | 3/3 | 1, 1 | 0.181 | 0.114 | 2.116 | 805.965 |
| loss | VA-Stable | 3/3 | 2, 2 | 2.900 | 0.231 | 2211.159 | 3000.132 |
| loss | EDS | 3/3 | 1, 1 | 0.188 | 0.107 | 2.014 | 802.361 |

Times are in milliseconds. The first table gives per-policy medians.

| ID setting | Pairs | JWS sign + verify | Other recovery work | Outside recovery | Restore to order |
| --- | ---: | ---: | ---: | ---: | ---: |
| none | 3 | 2.834 | 2211.340 | 17.140 | 2231.314 |
| loss | 3 | 2.843 | 2208.391 | -21.187 | 2190.046 |

The second table gives mean within-pair savings (VA-Stable minus EDS). Components sum to the final column before rounding. Other recovery work includes process startup, imports, object construction, authority operations, local transport and any remaining overhead within reissue or resume. Outside recovery includes the rest of the restoration-to-order interval.

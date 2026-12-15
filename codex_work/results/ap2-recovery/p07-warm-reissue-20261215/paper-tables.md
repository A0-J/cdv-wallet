# P07 post-issuance AP2 replay

| ID setting | Policy | Completed | JWS sign, verify (count) | Sign | Verify | Reissue or resume | Restore to order |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| none | VA-Stable | 3/3 | 2, 2 | 0.269 | 0.240 | 63.919 | 842.252 |
| none | EDS | 3/3 | 1, 1 | 0.181 | 0.110 | 1.976 | 793.244 |
| loss | VA-Stable | 3/3 | 2, 2 | 0.262 | 0.239 | 68.287 | 887.978 |
| loss | EDS | 3/3 | 1, 1 | 0.186 | 0.105 | 2.245 | 778.862 |

Times are in milliseconds. The first table gives per-policy medians.

| ID setting | Pairs | JWS sign + verify | Other recovery work | Outside recovery | Restore to order |
| --- | ---: | ---: | ---: | ---: | ---: |
| none | 3 | 0.233 | 57.664 | -11.951 | 45.946 |
| loss | 3 | 0.216 | 59.595 | 31.760 | 91.571 |

The second table gives mean within-pair savings (VA-Stable minus EDS). Components sum to the final column before rounding. Other recovery work includes object construction, authority operations, local transport and any remaining overhead within reissue or resume. Outside recovery includes the rest of the restoration-to-order interval.

| ID setting | Worker setup before replay | IPC round trip during recovery | Issuance inside worker |
| --- | ---: | ---: | ---: |
| none | 1906.924 | 63.884 | 63.774 |
| loss | 1903.618 | 68.250 | 68.068 |

Worker figures are medians in milliseconds. Worker setup precedes replay and is excluded from the recovery and order intervals. IPC includes processing inside the worker.

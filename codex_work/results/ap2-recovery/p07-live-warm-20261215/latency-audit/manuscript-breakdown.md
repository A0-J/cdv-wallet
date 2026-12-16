#### Timing breakdown of the existing live warm-worker runs

We reanalyzed the 12 completed runs in Tables 10 and 11 without new model calls or payment executions. We clipped all observations to the interval from restored scope to the first valid reservation. We reconstructed model wrapper intervals from the sequential usage ledger. The wrapper covers response generation, transport and generator bookkeeping. We assigned overlapping time to the observed tools or local recovery before attributing the remainder of those intervals to the model wrapper. The tool column covers timed merchant and credentials-provider MCP requests. It includes the pre-reservation portion of checkout and is a lower bound because local tools and some service calls lack matched timestamps. The unclassified column preserves remaining time, including unobserved tool or orchestration work. Merchant wall timestamps were aligned to the proxy's incoming payment request timestamp with residuals below 3 ms.

**Table 12. Paired timing differences before and after the first reservation (EDS minus VA-Stable, seconds).** Positive values indicate a longer interval with EDS. The four measured or unclassified components sum to the time to reservation before rounding.

| ID setting | Pair | Model interval | Observed MCP | Local recovery | Unclassified | To reservation | After reservation | To order |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Normal | 1 | +0.400 | −0.035 | −0.054 | +0.052 | +0.363 | +0.018 | +0.380 |
| Normal | 2 | +3.715 | +0.003 | −0.064 | +0.003 | +3.657 | −0.001 | +3.656 |
| Normal | 3 | −1.183 | +0.001 | −0.070 | +0.031 | −1.221 | −0.017 | −1.238 |
| Loss enabled | 1 | +4.035 | +0.004 | −0.044 | +0.007 | +4.002 | +0.018 | +4.020 |
| Loss enabled | 2 | +4.726 | +0.027 | −0.078 | −0.014 | +4.661 | −0.005 | +4.656 |
| Loss enabled | 3 | −6.092 | +0.009 | −0.070 | +0.039 | −6.114 | +0.005 | −6.109 |

In the four pairs with a later EDS order, the model interval was 0.40–4.73 s longer with EDS. Local recovery was 44–78 ms shorter in those pairs, and the difference after reservation was at most 18 ms in absolute terms. This decomposition locates the observed differences in the model wrapper interval. It does not isolate provider inference, transport, or the causal effect of the policy on model latency. This timing analysis concerns transaction recovery after permission restoration. It supplies no direct evidence about user-turn interpretation or CDV's incremental authorization accuracy.

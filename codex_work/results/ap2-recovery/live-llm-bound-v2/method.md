# P07 U2 live language-model retest

The live AP2 agent, merchant, credential provider and payment processor use the pinned reference sample. This run uses GPT-6 Luna through the existing ADK/LiteLLM route. The in-process adapter adds before/after tool callbacks to the existing agent and keeps the original signing hook and in-memory session service. The reference tree, the historical Stage C output and the earlier deterministic retest are preserved.

The trusted wallet selects the open mandate pair. With EDR-Sync ID notification loss the customer-facing driver retains the old pair, so the CP still decides against the revoked mandate. VA-Stable resolves the new signed mandate behind the stable customer reference. EDS reuses the original pair after a signed resume.

The after-tool callback accepts checkout data only from the merchant tool response and recomputes the Checkout JWT hash. The before-tool callback then supplies that same value to the payment presentation, CP credential request and checkout presentation. A missing checkout or a disagreement with the merchant hash stops the operation. AP2 signature, scope, state, reservation and processor checks still run.

The main matrix is P07/U2 with normal new-ID delivery and dropped new-ID notification, once per policy in each of two rounds. The previous Stage C failure trace is separately identified in the manifest. A successful order is independently counted from the actual merchant tool's order ID and receipt plus processor commit. An explicit agent completion message and independent receipt verification are also recorded.

The final table and JSON can be regenerated from saved runs without further model calls.

```powershell
C:/ct/external/ap2_upstream/.venv/Scripts/python.exe -X utf8 -B -m experiments.ap2_live_binding_evidence results/ap2-recovery/live-llm-bound-v2
```


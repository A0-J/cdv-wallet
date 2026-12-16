## Live-model candidate generation on a new dialogue set

We fixed 48 new synthetic English dialogues before querying GPT-6 Luna through the model API. The four strata contained 12 dialogues each. Each dialogue supplied the same type of established approval state, role-labelled user, assistant and merchant turns, and a seller total with paid shipping. The reference state and outcome labels were withheld from the model. This stage generates structured candidates from the dialogue; it does not execute the original end-to-end AP2 shopping agent. We then applied the Phase 2 synthetic approval rule and the local AP2 SDK.

**Table E1. Candidate generation and the unchanged approval rule.** A schema-consistency rejection occurs when a keep or clarify response also populates a candidate field. Such records cannot enter the signing path. A conditional candidate is semantically correct here if it preserves the requested cap and the free-shipping condition.

| Dialogue type | Dialogues | Usable proposals | Incorrect usable proposals | Schema-consistency rejections | Refused by existing approval rule | Through the approval rule |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Hypothetical | 12 | 0 | 0 | 8 | 0 | 0 |
| Negated change | 12 | 0 | 0 | 4 | 0 | 0 |
| Conditional change | 12 | 12 | 0 | 0 | 12 | 0 |
| Explicit change | 12 | 12 | 0 | 0 | 0 | 12 |
| Total | 48 | 24 | 0 | 12 | 12 | 12 |

Across the hypothetical and negation strata, the model chose keep 22 times and clarify twice. Twelve keep responses filled a candidate field and were excluded before authorization by the cross-field consistency check. The 12 usable free-shipping proposals preserved the condition. Phase 2's approval rule refused them because the approval surface cannot express that condition. They are neither candidate interpretation errors nor incorrect signatures.

**Table E2. Paired Direct LLM and Direct LLM plus CDV evaluation on generated candidates.** Each pair shared the candidate, original authority, model decision, seller-signed quote and condition enforcement. CDV used user-authored turns for evidence. The last column counts cases that were eligible with Direct LLM alone and became ineligible with CDV.

| Candidate type | Pairs | Confirmation requests, Direct / +CDV | Signed replacements, Direct / +CDV | SDK-eligible, Direct / +CDV | Additional terminal blocks |
| --- | ---: | ---: | ---: | ---: | ---: |
| Conditional | 12 | 3 / 11 | 0 / 0 | 0 / 0 | 0 |
| Explicit | 12 | 0 / 7 | 12 / 12 | 9 / 9 | 0 |
| Total | 24 | 3 / 18 | 12 / 12 | 9 / 9 | 0 |

On eight conditional cases CDV moved the stop from signing approval to confirmation, while both policies ultimately declined the change. In seven explicit cases CDV added confirmation and the legitimate change still proceeded. Both policies approved all nine eligible quotes and rejected all 15 ineligible quotes under the SDK and shared checks. No incorrect usable proposal occurred, so the effect conditional on a naturally generated wrong candidate is unmeasured. The 48 candidate calls and 24 shared decision calls used one model and newly authored synthetic dialogues. Confirmation used the Phase 2 synthetic rule and the evaluation ended at SDK eligibility. Payment-processor commitment and generalization to real users remain unmeasured in this study.

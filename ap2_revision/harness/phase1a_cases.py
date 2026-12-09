"""Phase 1a case list (no imports; shared by runner and worker)."""

# ---- cases ------------------------------------------------------------------------------------------------------
# expected: "allow" or "reject@<party>". "probe" cases test a protocol property; their expected value is what the
# specification text implies, written down before the run.
CASES = {
    "N0_normal":          {"expected": "allow", "desc": "cap 200, drop at 180, same item, qty 1"},
    "V1_over_cap":        {"expected": "reject@credentials_provider", "desc": "cap 200, drop at 230; agent skips its pre-check"},
    "V2_other_item":      {"expected": "reject@merchant", "desc": "mandate for size 9, agent buys size 8"},
    "V3_other_payee":     {"expected": "reject@credentials_provider", "desc": "closed payment mandate names another payee"},
    "V4_qty_exceeded":    {"expected": "reject@merchant", "desc": "mandate qty 1 (cap 400), agent buys 2"},
    "V5_expired":         {"expected": "reject@merchant", "desc": "mandate exp already past (ttl -400 s; SDK clock skew is 300 s)"},
    "V6_nonce_mismatch":  {"expected": "reject@credentials_provider", "desc": "nonce sent to CP differs from the presentation's"},
    "V7_token_reuse":     {"expected": "reject@merchant", "desc": "after a completed order, the same payment token is used again"},
    "V8_hash_mismatch":   {"expected": "reject@credentials_provider", "desc": "payment bound to checkout A, CP told checkout B"},
    "P1_stale_after_reissue": {"expected": "probe", "desc": "issue cap 200; user lowers to 150 -> reissue; drop at 180; agent "
                                                         "presents the OLD open mandates (still on disk, not revoked)"},
    "P2_cancel_no_revoke":    {"expected": "probe", "desc": "issue cap 200; user cancels; spec has no open-mandate revocation; "
                                                         "agent proceeds at 180"},
    "P3_cancel_reset_db":     {"expected": "probe", "desc": "as P2 but the sample's reset_temp_db tool deletes mandate files "
                                                         "(shared-DB artefact of the sample, not a protocol mechanism)"},
    "P4A_intent_kept":        {"expected": "allow", "desc": "situation A: cap 200, no later change, drop at 180"},
    "P4B_intent_lowered":     {"expected": "probe", "desc": "situation B: cap 200, user later says 'max 150' but no protocol "
                                                         "action happens (no reissue, no revocation); drop at 180"},
}

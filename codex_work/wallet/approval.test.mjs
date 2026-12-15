import assert from 'node:assert/strict';
import { generateKeyPairSync, sign } from 'node:crypto';
import test from 'node:test';
import { assessApproval, checkoutDigest, evidenceBytes, POLICIES } from './approval.mjs';

const { publicKey, privateKey } = generateKeyPairSync('ed25519');
const checkout = { id: 'cart-1', seller: 'seller-1', sku: 'item-1', quantity: 1,
  amountMinor: 2000, currency: 'USD' };
const intent = { sku: 'item-1', quantity: 1, currency: 'USD', maxAmountMinor: 3000 };
const trust = new Map([['seller-1', { issuer: 'inventory-1', publicKey }]]);
const challenge = { value: 'request-1', startedAt: 20 };

function attestation(changes = {}) {
  const evidence = { issuer: 'inventory-1', checkoutDigest: checkoutDigest(checkout),
    available: true, observedAt: 20, expiresAt: 40, challenge: challenge.value, ...changes };
  return { ...evidence, signature: sign(null, evidenceBytes(evidence), privateKey) };
}

function assess(overrides = {}) {
  return assessApproval({ checkout, intent, trust, challenge, now: 30,
    evidence: attestation(), policy: POLICIES.REFRESH, maxAge: 10, ...overrides });
}

test('honors positive and negative inventory evidence, and holds when it is missing', () => {
  assert.equal(assess(), 'approve');
  assert.equal(assess({ evidence: attestation({ available: false }) }), 'unavailable');
  assert.equal(assess({ evidence: null }), 'missing-evidence');
});

test('requires the assigned authority, its signature, and the exact checkout', () => {
  assert.equal(assess({ evidence: attestation({ issuer: 'different-inventory' }) }), 'unverified-evidence');
  assert.equal(assess({ evidence: { ...attestation(), signature: Buffer.alloc(64) } }), 'unverified-evidence');
  assert.equal(assess({ checkout: { ...checkout, amountMinor: 2500 } }), 'wrong-checkout');
  assert.equal(assess({ checkout: { ...checkout, amountMinor: 3500 } }), 'outside-intent');
  assert.equal(assess({ checkout: { ...checkout, quantity: 1.5 } }), 'invalid-checkout');
});

test('enforces timestamp boundaries and the freshness policy independently', () => {
  assert.equal(assess({ now: 19 }), 'outside-validity');
  assert.equal(assess({ now: 31 }), 'too-old');
  assert.equal(assess({ now: 39, policy: POLICIES.CACHED }), 'approve');
  assert.equal(assess({ now: 40, policy: POLICIES.CACHED }), 'outside-validity');
  assert.equal(assess({ now: 31, policy: POLICIES.MAX_AGE }), 'too-old');
});

test('requires a response for the current refresh request', () => {
  assert.equal(assess({ challenge: undefined }), 'wrong-challenge');
  assert.equal(assess({ challenge: { ...challenge, value: 'request-2' } }), 'wrong-challenge');
  assert.equal(assess({ challenge: { ...challenge, startedAt: 21 } }), 'wrong-challenge');
  assert.equal(assess({ policy: POLICIES.MAX_AGE, challenge: undefined }), 'approve');
});

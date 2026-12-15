import { createHash, verify } from 'node:crypto';

export const POLICIES = Object.freeze({
  CACHED: 'cached',
  MAX_AGE: 'max-age',
  REFRESH: 'refresh',
});

// Fixed-order tuples define the byte representation for this prototype.
const encode = (tuple) => Buffer.from(JSON.stringify(tuple), 'utf8');
const positiveInt = (value) => Number.isSafeInteger(value) && value > 0;
const timestamp = (value) => Number.isSafeInteger(value) && value >= 0;
const identifier = (value) => typeof value === 'string' && /^[a-zA-Z0-9_-]{1,128}$/.test(value);

export function checkoutDigest(checkout) {
  return createHash('sha256').update(encode([
    'cdv-checkout-v1', checkout.id, checkout.seller, checkout.sku,
    checkout.quantity, checkout.amountMinor, checkout.currency,
  ])).digest('hex');
}

export function evidenceBytes(evidence) {
  return encode([
    'cdv-availability-v1', evidence.issuer, evidence.checkoutDigest,
    evidence.available, evidence.observedAt, evidence.expiresAt, evidence.challenge,
  ]);
}

export function assessApproval({ checkout, intent, evidence, now, trust, policy, maxAge, challenge }) {
  if (!Object.values(POLICIES).includes(policy) || !timestamp(now)) {
    throw new TypeError('Invalid wallet clock or policy');
  }
  if (policy !== POLICIES.CACHED && !positiveInt(maxAge)) {
    throw new TypeError('This policy requires a positive maxAge');
  }
  if (!checkout || !intent || !identifier(checkout.id) || !identifier(checkout.seller) ||
      !identifier(checkout.sku) || !positiveInt(checkout.quantity) ||
      !positiveInt(checkout.amountMinor) || typeof checkout.currency !== 'string' ||
      !/^[A-Z]{3}$/.test(checkout.currency)) {
    return 'invalid-checkout';
  }
  if (checkout.sku !== intent.sku || checkout.quantity !== intent.quantity ||
      checkout.currency !== intent.currency || !positiveInt(intent.maxAmountMinor) ||
      checkout.amountMinor > intent.maxAmountMinor) {
    return 'outside-intent';
  }
  if (!evidence) return 'missing-evidence';
  if (!identifier(evidence.issuer) || typeof evidence.available !== 'boolean' ||
      typeof evidence.checkoutDigest !== 'string' || !/^[0-9a-f]{64}$/.test(evidence.checkoutDigest) ||
      !timestamp(evidence.observedAt) || !timestamp(evidence.expiresAt) ||
      evidence.observedAt >= evidence.expiresAt ||
      (evidence.challenge !== null && !identifier(evidence.challenge)) ||
      !Buffer.isBuffer(evidence.signature) || evidence.signature.length !== 64) {
    return 'invalid-evidence';
  }
  const authority = trust.get(checkout.seller);
  if (!authority || authority.issuer !== evidence.issuer ||
      !verify(null, evidenceBytes(evidence), authority.publicKey, evidence.signature)) {
    return 'unverified-evidence';
  }
  if (evidence.checkoutDigest !== checkoutDigest(checkout)) return 'wrong-checkout';
  if (now < evidence.observedAt || now >= evidence.expiresAt) return 'outside-validity';
  if (policy === POLICIES.REFRESH &&
      (!identifier(challenge?.value) || evidence.challenge !== challenge.value ||
       !timestamp(challenge.startedAt) || evidence.observedAt < challenge.startedAt)) {
    return 'wrong-challenge';
  }
  if (policy !== POLICIES.CACHED && now - evidence.observedAt > maxAge) return 'too-old';
  return evidence.available ? 'approve' : 'unavailable';
}

import { createHash, generateKeyPairSync, sign } from 'node:crypto';
import { parseArgs } from 'node:util';
import { assessApproval, checkoutDigest, evidenceBytes, POLICIES } from '../wallet/approval.mjs';

const { values } = parseArgs({ options: {
  seed: { type: 'string', default: 'cdv-pilot-v1' },
  'trials-per-cell': { type: 'string', default: '50' },
  'cache-max-age': { type: 'string', default: '30' },
  'refresh-max-age': { type: 'string', default: '10' },
} });

function positiveOption(name, limit = Number.MAX_SAFE_INTEGER) {
  const value = Number(values[name]);
  if (!Number.isSafeInteger(value) || value < 1 || value > limit) {
    throw new RangeError(`--${name} must be an integer between 1 and ${limit}`);
  }
  return value;
}

const seed = values.seed;
const trialsPerCell = positiveOption('trials-per-cell', 1000);
const design = {
  cacheAges: [5, 30, 120],
  responseDelays: [1, 10],
  stockoutProbabilities: [0.2, 0.6],
  outageProbabilities: [0, 0.15],
  stockoutHorizon: 130,
  credentialLifetime: 300,
  cacheMaxAge: positiveOption('cache-max-age'),
  refreshMaxAge: positiveOption('refresh-max-age'),
};
const { publicKey, privateKey } = generateKeyPairSync('ed25519');
const trust = new Map([['seller-1', { issuer: 'inventory-1', publicKey }]]);
const intent = { sku: 'item-1', quantity: 1, currency: 'USD', maxAmountMinor: 3000 };
const arms = Object.values(POLICIES);

function draw(id, field) {
  const digest = createHash('sha256').update(JSON.stringify([seed, id, field])).digest();
  return digest.readUInt32BE() / 2 ** 32;
}

function attest(checkout, available, observedAt, challenge = null) {
  const evidence = {
    issuer: 'inventory-1', checkoutDigest: checkoutDigest(checkout), available, observedAt,
    expiresAt: observedAt + design.credentialLifetime, challenge,
  };
  return { ...evidence, signature: sign(null, evidenceBytes(evidence), privateKey) };
}

function runTrial(id, { cacheAge, responseDelay, stockoutProbability, outageProbability }) {
  const checkout = { id, seller: 'seller-1', sku: 'item-1', quantity: 1, currency: 'USD', amountMinor: 2000 };
  const stockoutAt = draw(id, 'stockout') < stockoutProbability
    ? 1 + Math.floor(draw(id, 'stockout-time') * design.stockoutHorizon) : null;
  const authorityReachable = draw(id, 'outage') >= outageProbability;
  const availableAt = (time) => stockoutAt === null || time < stockoutAt;
  const now = cacheAge + responseDelay;
  const context = { checkout, intent, now, trust };
  const cached = attest(checkout, availableAt(0), 0);
  const challenge = { value: `approval-${id}`, startedAt: cacheAge };
  const refreshed = authorityReachable
    ? attest(checkout, availableAt(cacheAge), cacheAge, challenge.value) : null;
  return {
    id, stockoutAt, authorityReachable, approvalTime: now, expectedApproval: availableAt(now),
    verdicts: {
      [POLICIES.CACHED]: assessApproval({ ...context, policy: POLICIES.CACHED, evidence: cached }),
      [POLICIES.MAX_AGE]: assessApproval({ ...context, policy: POLICIES.MAX_AGE, evidence: cached,
        maxAge: design.cacheMaxAge }),
      [POLICIES.REFRESH]: assessApproval({ ...context, policy: POLICIES.REFRESH, evidence: refreshed,
        maxAge: design.refreshMaxAge, challenge }),
    },
  };
}

function summarize(trials) {
  const eligible = trials.filter((trial) => trial.expectedApproval).length;
  const ineligible = trials.length - eligible;
  return {
    eligible,
    ineligible,
    policies: Object.fromEntries(arms.map((arm) => {
      const verdictCounts = {};
      const pairedAgainstCached = { avoidedFalseApproval: 0, addedFalseApproval: 0,
        avoidedFalseHold: 0, addedFalseHold: 0 };
      let falseApprovals = 0;
      let falseHolds = 0;
      for (const { expectedApproval, verdicts } of trials) {
        const verdict = verdicts[arm];
        const approved = verdict === 'approve';
        const cachedApproved = verdicts[POLICIES.CACHED] === 'approve';
        verdictCounts[verdict] = (verdictCounts[verdict] ?? 0) + 1;
        if (expectedApproval && !approved) falseHolds++;
        if (!expectedApproval && approved) falseApprovals++;
        if (approved === cachedApproved) continue;
        if (expectedApproval && approved) pairedAgainstCached.avoidedFalseHold++;
        if (expectedApproval && !approved) pairedAgainstCached.addedFalseHold++;
        if (!expectedApproval && approved) pairedAgainstCached.addedFalseApproval++;
        if (!expectedApproval && !approved) pairedAgainstCached.avoidedFalseApproval++;
      }
      return [arm, {
        verdictCounts,
        falseApprovals,
        falseApprovalRate: ineligible ? falseApprovals / ineligible : null,
        falseHolds,
        falseHoldRate: eligible ? falseHolds / eligible : null,
        pairedAgainstCached,
      }];
    })),
  };
}

const cells = [];
for (const cacheAge of design.cacheAges) {
  for (const responseDelay of design.responseDelays) {
    for (const stockoutProbability of design.stockoutProbabilities) {
      for (const outageProbability of design.outageProbabilities) {
        const parameters = { cacheAge, responseDelay, stockoutProbability, outageProbability };
        const trials = Array.from({ length: trialsPerCell }, (_, i) =>
          runTrial(`case-${cells.length}-${i}`, parameters));
        cells.push({ parameters, summary: summarize(trials), trials });
      }
    }
  }
}

const trials = cells.flatMap((cell) => cell.trials);
process.stdout.write(`${JSON.stringify({
  schemaVersion: 1, seed, trialsPerCell, design, trials: trials.length,
  summary: summarize(trials), cells,
}, null, 2)}\n`);

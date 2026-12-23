import { isDeepStrictEqual } from 'node:util';
import cli from '../../scripts/headgate-cli-review.js';

const levels = ['trivial', 'fast-standard', 'standard', 'complex'];

export function receipt({ risk, complexity, policy }) {
  const { targets } = cli.resolveExecutionPlan({ complexity });
  return { risk, complexity, policy, reviewers: targets.map(({ provider, model, effort }) => ({ provider, model, effort })) };
}

// The pinned runtime preserves this structured block when converting findings into inline comments.
export function stampReview(body, proof) {
  cli.validateSubmittedReviewMarkers(body);
  const marker = '```json-reconciliation\n{';
  if (!body.includes(marker)) throw Error('Missing generated reconciliation block');
  return body.replace(marker, () => `${marker}"clara_review":${JSON.stringify(proof)},`);
}

function evidence(row, context) {
  const blocks = [...row.body.matchAll(/^```json-reconciliation\r?\n([^\n]+)\r?\n```[ \t]*\r?$/gm)];
  if (blocks.length !== 1) return null;
  const data = JSON.parse(blocks[0][1]);
  if (data.head_sha !== context.head || data.pr !== context.number || data.reconciliation_failed !== false ||
      !Array.isArray(data.entries)) return null;
  const proof = data.clara_review;
  if (!proof || !/^R[0-3]$/.test(proof.risk) || proof.risk < context.risk ||
      levels.indexOf(proof.complexity) < levels.indexOf(context.complexity) ||
      !isDeepStrictEqual(proof, receipt({ ...proof, policy: context.policy }))) return null;
  return data;
}

function findings(row, context) {
  const ledgers = [...row.body.matchAll(/<!-- headgate-findings-ledger:base64:([A-Za-z0-9+/=]+) -->/g)];
  if (ledgers.length !== 1) throw Error('Missing or ambiguous App ledger');
  const data = JSON.parse(Buffer.from(ledgers[0][1], 'base64').toString('utf8'));
  if (data.schema_version !== 1 || data.repository !== context.repo || data.pr_number !== context.number ||
      data.head_sha !== context.head || !Array.isArray(data.findings)) throw Error('App ledger identity mismatch');
  return data.findings.filter(f => f.severity === 'critical' || f.severity === 'high');
}

export function gateEvidence(reviews, context) {
  const rows = reviews.filter(r => r.commit_id === context.head && r.user?.type === 'Bot' &&
    r.user.login === 'headgate-code-reviewer[bot]' && r.submitted_at)
    .sort((a, b) => a.submitted_at.localeCompare(b.submitted_at) || a.id - b.id);
  const latest = rows.at(-1);
  if (!latest) return { pending: 'No review for this commit. Request /headgate review.' };
  if (latest.state === 'DISMISSED') return { pending: 'HeadGate review dismissed. Request a fresh audit.' };
  // A missing receipt can never authorize success, but cannot erase a blocking review either.
  if (latest.state === 'CHANGES_REQUESTED') return { rows };
  const data = evidence(latest, context);
  if (!data) return { pending: 'Review does not cover the current policy or reviewer set. Run HeadGate in audit mode.' };
  const previous = rows.findLast(r => r.state === 'CHANGES_REQUESTED');
  if (!previous || latest.state !== 'COMMENTED' || context.risk !== 'R3') return { rows };
  const blockers = findings(previous, context);
  const terminal = new Set(['RESOLVED', 'RETRACTED', 'SUPERSEDED']);
  const closed = ref => data.entries.some(e => e.prior_finding_ref === ref && terminal.has(e.status) && !e.blocks_automation);
  if (!blockers.length || findings(latest, context).length || data.entries.some(e => e.blocks_automation) ||
      !blockers.every(f => closed(f.id))) return { rows };
  // evaluate-gate otherwise permanently prefers the old terminal change request over a clean R3 comment.
  return { rows: [latest], reconciledReviewId: latest.id };
}

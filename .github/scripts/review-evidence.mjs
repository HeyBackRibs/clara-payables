import { isDeepStrictEqual } from 'node:util';
import cli from '../../scripts/headgate-cli-review.js';

const risks = ['R0', 'R1', 'R2', 'R3'];
const levels = ['trivial', 'fast-standard', 'standard', 'complex'];

function meetsFloor(order, actual, required) {
  const floor = order.indexOf(required);
  return floor !== -1 && order.indexOf(actual) >= floor;
}

function validRoute(risk, route) {
  return risk === 'R3' ? route === 'complex' : levels.includes(route);
}

export function receipt({ risk, complexity, route, policy }) {
  if (!validRoute(risk, route)) throw Error('Missing or invalid review route');
  const { targets } = cli.resolveExecutionPlan({ complexity, route });
  return { risk, complexity, route, policy, reviewers: targets.map(({ provider, model, effort }) => ({ provider, model, effort })) };
}

// The pinned runtime preserves this structured block when converting findings into inline comments.
export function stampReview(body, proof) {
  cli.validateSubmittedReviewMarkers(body);
  const marker = '```json-reconciliation\n{';
  if (!body.includes(marker)) throw Error('Missing generated reconciliation block');
  return body.replace(marker, () => `${marker}"clara_review":${JSON.stringify(proof)},`);
}

function evidence(row, context) {
  const blocks = [...(row.body || '').matchAll(/^```json-reconciliation\r?\n([^\n]+)\r?\n```[ \t]*\r?$/gm)];
  if (blocks.length !== 1) return null;
  let data;
  try {
    cli.validateSubmittedReviewMarkers(row.body);
    data = JSON.parse(blocks[0][1]);
  } catch {
    return null;
  }
  if (data?.head_sha !== context.head || data.pr !== context.number || data.reconciliation_failed !== false ||
      !Array.isArray(data.entries)) return null;
  const proof = data.clara_review;
  if (!proof || !meetsFloor(risks, proof.risk, context.risk) ||
      !meetsFloor(levels, proof.complexity, context.complexity) ||
      !validRoute(proof.risk, proof.route) || !meetsFloor(levels, proof.route, context.route) ||
      !isDeepStrictEqual(proof, receipt({ ...proof, policy: context.policy }))) return null;
  return data;
}

function findings(row, context) {
  const ledger = row.body.match(/<!-- headgate-findings-ledger:base64:([A-Za-z0-9+/=]+) -->/);
  if (!ledger) return null;
  let data;
  try {
    data = JSON.parse(Buffer.from(ledger[1], 'base64').toString('utf8'));
  } catch {
    return null;
  }
  if (data?.schema_version !== 1 || data.repository !== context.repo || data.pr_number !== context.number ||
      data.head_sha !== context.head || !Array.isArray(data.findings)) return null;
  return data.findings;
}

const terminal = new Set(['RESOLVED', 'RETRACTED', 'SUPERSEDED']);
const validRef = ref => typeof ref === 'string' && ref.length > 0 && ref.trim() === ref;

function reconciled(rows, context, latestData) {
  const open = new Set();
  const seen = new Set();
  const blockers = new Set();
  for (const row of rows) {
    if (row.state === 'DISMISSED') continue;
    if (row.state === 'COMMENTED' && !/json-reconciliation|headgate-findings-ledger/.test(row.body)) continue;
    const data = row === rows.at(-1) ? latestData : evidence(row, context);
    const ledger = data && findings(row, context);
    if (!ledger) return false;
    let blocking = false;
    const refs = new Set();
    // Dispositions address earlier rounds only, never this review's new findings.
    for (const entry of data.entries) {
      const ref = entry?.prior_finding_ref;
      if (!validRef(ref) || refs.has(ref.toLowerCase()) ||
          typeof entry.blocks_automation !== 'boolean' || typeof entry.automation_eligible !== 'boolean' ||
          (entry.thread_id != null && typeof entry.thread_id !== 'string') ||
          (entry.automation_eligible && entry.status !== 'RESOLVED')) return false;
      const key = ref.toLowerCase();
      refs.add(key);
      seen.add(key);
      if (terminal.has(entry.status)) {
        if (entry.blocks_automation) return false;
        open.delete(ref);
      } else if (entry.status === 'STILL OPEN') {
        if (entry.blocks_automation || blockers.has(key)) {
          blocking = true;
          blockers.add(key);
          open.add(ref);
        }
      } else return false;
    }
    const ids = new Set();
    for (const finding of ledger) {
      if (!validRef(finding?.id) || !['critical', 'high', 'medium', 'low', 'info'].includes(finding.severity)) return false;
      const key = finding.id.toLowerCase();
      const high = finding.severity === 'critical' || finding.severity === 'high';
      // A bare ID cannot identify which occurrence a later disposition covers.
      if (ids.has(key) || blockers.has(key) || (high && seen.has(key))) return false;
      ids.add(key);
      seen.add(key);
      if (high) {
        blocking = true;
        blockers.add(key);
        open.add(finding.id);
      }
    }
    if (row.state === 'CHANGES_REQUESTED' && !blocking) return false;
  }
  return open.size === 0;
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
  if (latest.state !== 'COMMENTED' || context.risk !== 'R3') return { rows };
  // A COMMENTED verdict alone does not prove that all findings are advisory.
  const current = findings(latest, context);
  if (!current || current.some(f => !['medium', 'low', 'info'].includes(f?.severity))) {
    return { pending: 'R3 requires a valid HeadGate ledger without blocking findings.' };
  }
  if (!rows.some(r => r.state === 'CHANGES_REQUESTED')) return { rows };
  if (!reconciled(rows, context, data)) {
    // An intervening approval would otherwise hide the outstanding request from both gates.
    if (rows.findLast(r => ['APPROVED', 'CHANGES_REQUESTED'].includes(r.state)).state === 'APPROVED') {
      return { pending: 'Incomplete reconciliation of earlier HeadGate change requests.' };
    }
    return { rows };
  }
  // evaluate-gate otherwise permanently prefers the old terminal change request over a clean R3 comment.
  return { rows: [latest], reconciledReviewId: latest.id };
}

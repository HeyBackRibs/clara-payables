import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import test from 'node:test';
import cli from '../../scripts/headgate-cli-review.js';
import { gateEvidence, receipt, stampReview } from './review-evidence.mjs';

const context = { repo: 'org/repo', number: 6, head: 'a'.repeat(40), policy: 'b'.repeat(40),
  risk: 'R2', complexity: 'standard', route: 'standard' };
const { repo, number, head, risk, complexity, route } = context;
const blocker = { ids: ['FAST-001'], path: 'amount.js', line: 1, summary: 'Missing negative amount guard',
  active: true, currency: 'current_head', severity: 'high', resolution_latest: null };
const claim = { ref: 'FAST-001', status: 'RESOLVED', evidence: 'amount.js now rejects negative amounts before saving.' };
const advisory = `## Finding FAST-002
- Path: amount.js
- Line: 2
- Severity: medium
- Confidence: high
- Category: quality
- Evidence: The error has no unit.
- Consequence: The caller cannot distinguish cents from dollars.
- Fix: Name the unit in the message.`;

for (const { name, prior, inline } of [
  { name: 'clean first review', prior: false },
  { name: 'clean review resolving a high finding', prior: true },
  { name: 'resolved high finding with a new inline advisory', prior: true, inline: true },
]) test(`pinned submission preserves the receipt: ${name}`, async t => {
  const { HEADGATECTL_BIN, HEADGATE_RUNTIME, HEADGATE_REQUIRE_GATE_BINARY } = process.env;
  const bin = HEADGATECTL_BIN || (HEADGATE_RUNTIME && join(HEADGATE_RUNTIME, 'tools/headgatectl/target/release/headgatectl'));
  if (!HEADGATE_RUNTIME || !bin || !existsSync(bin)) {
    if (HEADGATE_REQUIRE_GATE_BINARY === '1') assert.fail('Pinned HeadGate runtime and headgatectl binary required');
    return t.skip('Set HEADGATE_RUNTIME and HEADGATECTL_BIN to run the submission contract');
  }

  const cwd = mkdtempSync(join(tmpdir(), 'headgate-submit-'));
  t.after(() => rmSync(cwd, { recursive: true, force: true }));
  const env = {
    HOME: cwd, PATH: cwd, HEADGATE_RUNTIME: resolve(HEADGATE_RUNTIME), HEADGATE_COMPLEXITY: complexity,
    GITHUB_REPOSITORY: repo, PR_NUMBER: String(number), HEAD_SHA: head, RISK_TIER: risk,
    HEADGATE_FINDING_REGISTRY: join(cwd, 'registry.json'), HAS_PRIOR_FINDINGS: String(prior), HUMAN_REVIEW_TIERS: '["R3"]',
  };
  writeFileSync(env.HEADGATE_FINDING_REGISTRY, JSON.stringify({
    schema_version: 1, status: 'ok', head_sha: head, entries: prior ? [blocker] : [],
  }));
  writeFileSync(join(cwd, 'gh'), `#!/bin/sh
case "$1 $2" in
  'api repos/${repo}/pulls/${number}/files') printf '%s\\n' '[[{"filename":"amount.js","patch":"@@ -0,0 +1,2 @@\\n+if (amount < 0)\\n+  throw Error(amount);"}]]' ;;
  'api graphql') echo '{"data":{"repository":{"pullRequest":{"reviewThreads":{"nodes":[]}}}}}' ;;
  'api repos/${repo}/pulls/${number}/reviews')
    [ "$3 $4 $5 $6" = '--method POST --input -' ] || exit 2
    /bin/cat >> "$HOME/posted.json" ;;
  *) exit 3 ;;
esac\n`, { mode: 0o700 });

  const response = ['## Verdict: APPROVE', '', inline ? advisory : '## Findings\n\nNo findings.'];
  if (prior) response.push('', '```reconciliation-claims', JSON.stringify({ claims: [claim] }), '```');
  const result = await cli.run({
    env, route, context: 'amount.js rejects negative amounts before saving.',
    priorContext: { number, head_sha: head, reconciliation_failed: false, has_prior_findings: prior,
      findings: prior ? [{ source: 'review', summary: blocker.summary }] : [] },
    spawn: () => ({ status: 0, stdout: response.join('\n') }),
    submitReview(_repo, _number, payload) {
      execFileSync(resolve(bin), ['submit-review', '--event', payload.event, '--body-stdin'], {
        cwd, env, input: stampReview(payload.body, receipt(context)),
      });
    },
  });
  assert.equal(result.degraded, false);
  const posted = JSON.parse(readFileSync(join(cwd, 'posted.json'), 'utf8'));
  assert.equal(posted.event, 'APPROVE');
  assert.equal(posted.commit_id, head);
  if (inline) assert.deepEqual(posted.comments.map(c => [c.path, c.line, c.side]), [['amount.js', 2, 'RIGHT']]);
  const review = { id: 1, state: 'APPROVED', user: { type: 'Bot', login: 'headgate-code-reviewer[bot]' },
    submitted_at: '2026-01-01T00:00:00Z', commit_id: posted.commit_id, body: posted.body };
  const evidence = gateEvidence([review], context);
  assert.deepEqual(evidence.rows, [review], evidence.pending);
  const { entries } = JSON.parse(posted.body.match(/^```json-reconciliation\n(.+)$/m)[1]);
  assert.deepEqual(entries.map(e => [e.prior_finding_ref, e.status, e.blocks_automation]),
    prior ? [[claim.ref, 'RESOLVED', false]] : []);
  const gate = execFileSync(resolve(bin), ['evaluate-gate'], { cwd, encoding: 'utf8',
    env: { ...env, REVIEWS_JSON: JSON.stringify(evidence.rows) } });
  assert.match(gate, /^state=success$/m);
  assert.match(gate, /^reason=headgate_approved_no_blockers$/m);
});

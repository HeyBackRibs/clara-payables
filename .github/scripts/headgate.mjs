import { execFileSync } from 'node:child_process';
import { appendFileSync, copyFileSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import cli from '../../scripts/headgate-cli-review.js';
import { changedFiles, classify } from './classify-risk.mjs';
import { commitIdentities, contributors, decideGate, isIndependentCandidate } from './human-gate.mjs';
import { canReviewDelta, gateEvidence, receipt, stampReview } from './review-evidence.mjs';
import { allowed, api, graphql, openPulls, overrides, pages, reviewPolicy, reviewRows, snapshot } from './replay-targets.mjs';

const { GITHUB_REPOSITORY: repo, PR_NUMBER: number, REVIEW_MODE: mode, RUNNER_TEMP: temp,
  HEADGATE_RUNTIME: runtime, APP_TOKEN: app, GITHUB_EVENT_NAME: event } = process.env;
if (repo !== 'HeyBackRibs/clara-payables' || !/^[1-9]\d*$/.test(number) || !app ||
    !['gate', 'audit', 'gate-replay'].includes(mode)) throw Error('Invalid review inputs');
const ctx = join(temp, 'headgate-context');
const context = join(ctx, 'review_context.md');
let candidate;
const exec = (cmd, args, opts = {}) => execFileSync(cmd, args, {
  encoding: 'utf8', maxBuffer: 32 * 1024 * 1024, ...opts,
});
const git = (...args) => exec('git', args).trimEnd();
const pr = () => JSON.parse(api(`pulls/${number}`));
const load = name => JSON.parse(readFileSync(join(ctx, name), 'utf8'));
const source = pr();
const head = source.head.sha;
const trusted = git('rev-parse', 'HEAD');
const bootstrap = process.env.HEADGATE_BOOTSTRAP_SHA;
const base = bootstrap ? source.base.sha : trusted;
const eligible = p => p.state === 'open' && !p.draft && p.base.ref === 'main' &&
  p.head.repo?.full_name === repo && p.head.sha === head && p.base.sha === source.base.sha;
const requirements = { repo, number: Number(number), head };
const env = { ...process.env, GH_REPO: repo, HEAD_SHA: head, EVENT_HEAD_SHA: head, EVENT_BASE_SHA: base,
  INPUT_PR_NUMBER: number, INPUT_REVIEW_MODE: mode, EVENT_NAME: event, HEADGATE_CONTEXT_DIR: ctx,
  HEADGATE_CONVERGENCE: '1', REVIEW_CONTEXT: context, AUTO_MERGE_ENABLED: 'false',
  AUTO_MERGE_TIERS: '[]', AUTO_APPROVE_TIERS: '["R0","R1","R2"]', HUMAN_REVIEW_TIERS: '["R3"]' };

function step(cmd, args, extra = {}) {
  const output = join(temp, 'step-outputs');
  writeFileSync(output, '');
  exec(cmd, args, { cwd: candidate, env: { ...env, ...extra, GITHUB_OUTPUT: output }, stdio: 'inherit' });
  return Object.fromEntries(readFileSync(output, 'utf8').split('\n').filter(Boolean).map(line => {
    const i = line.indexOf('=');
    return [line.slice(0, i), line.slice(i + 1)];
  }));
}
const ctl = (command, extra) => step('headgatectl', [command], extra);
function status(state, description, evaluated) {
  const current = pr();
  if (!eligible(current)) throw Error('PR closed or changed during review');
  let url = `https://github.com/${repo}/actions/runs/${process.env.GITHUB_RUN_ID}`;
  if (evaluated) {
    const latest = snapshot(current, openPulls(), reviewRows(number), { policy: reviewPolicy() });
    if (latest.stamp !== evaluated.stamp) {
      state = 'pending';
      description = 'Review inputs changed during evaluation. Awaiting replay.';
    } else {
      url += `?headgate=${evaluated.stamp}`;
      if (evaluated.ambiguous) {
        state = 'failure';
        description = 'Cannot isolate headgate/gate: this commit must belong to exactly one open PR to main';
      }
    }
  }
  api(`statuses/${head}`, '--silent', '-f', 'context=headgate/gate', '-f', `state=${state}`,
    '-f', `description=${description}`, '-f', `target_url=${url}`);
  console.log(`headgate/gate ${head}: ${state} — ${description}`);
}
function label(risk) {
  const labels = source.labels.map(l => l.name);
  const endpoint = `repos/${repo}/issues/${number}/labels`;
  const auth = { ...process.env, GH_TOKEN: app };
  if (!labels.includes(`risk:${risk}`)) {
    exec('gh', ['api', endpoint, '--input', '-', '--silent'], {
      env: auth, input: JSON.stringify({ labels: [`risk:${risk}`] }),
    });
  }
  for (const old of labels.filter(l => /^risk:R[0-3]$/.test(l) && l !== `risk:${risk}`)) {
    exec('gh', ['api', `${endpoint}/${encodeURIComponent(old)}`, '-X', 'DELETE', '--silent'], { env: auth });
  }
}

// HeadGate's generic patch can omit lockfiles, rename sources and lines beyond 4,000.
// Bind the planner to the complete same three-dot diff used for Clara's classification.
function prepareScope(changes, risk, complexity) {
  const scope = load('review_scope.json');
  const bytes = readFileSync(context);
  const offset = bytes.length - scope.diff_bytes;
  if (scope.base_sha !== base || scope.head_sha !== head || !Number.isSafeInteger(offset) || offset < 0 ||
      !bytes.toString('utf8', offset).startsWith('\n### Diff\n\n```diff\n')) throw Error('Invalid review scope');
  const lines = bytes.toString('utf8', 0, offset).split('\n');
  if (!lines[2]?.startsWith('**Complexity:**')) throw Error('Unexpected review header');
  lines[2] = `**Complexity:** ${complexity} | **Files:** ${changes.length} | **Risk Tier:** \`${risk}\``;
  const patch = git('diff', '--text', '--no-ext-diff', '--no-textconv', '--no-renames', `${base}...${head}`, '--');
  if (!patch) throw Error('Missing PR patch');
  const diff = `\n### Diff\n\n\`\`\`diff\n${patch}\n\`\`\`\n`;
  const fullContext = lines.join('\n') + diff;
  writeFileSync(context, fullContext);
  writeFileSync(join(ctx, 'review_scope.json'), JSON.stringify({ ...scope,
    files: changes.map(c => c.path), diff_bytes: Buffer.byteLength(diff) }));
  return fullContext;
}

async function review(changes, risk) {
  const prepared = ctl('prepare');
  if (prepared.opt_in !== 'true' && !process.env.HEADGATE_BOOTSTRAP_SHA) throw Error('Base policy did not opt in');
  if (prepared.auto_merge_enabled !== 'false' || (prepared.opt_in === 'true' &&
      prepared.human_review_tiers !== env.HUMAN_REVIEW_TIERS)) throw Error('Unsafe base policy');
  if (prepared.should_review !== 'true') throw Error('No reviewable files in HeadGate context');
  if (prepared.budget_mode === 'gate-replay') return;
  const registry = load('headgate_finding_registry.json');
  env.HEADGATE_FINDING_REGISTRY = join(ctx, 'headgate_finding_registry.json');
  const unresolved = registry.status !== 'ok' || registry.entries.some(e => e.active);
  const { complexity, route } = classify(changes, { labels: overrides(source), audit: mode === 'audit', unresolved });
  env.HEADGATE_COMPLEXITY = complexity;
  env.HEADGATE_CLI_TIMEOUT_MS = route === 'complex' ? '1200000' : '600000';
  env.HEADGATE_FAST_LATENCY_SLO_MS = String(Number(prepared.latency_budget_seconds) * 1000);
  const preflight = ctl('submit-preflight', { GH_TOKEN: app, PREFLIGHT_FILE: join(ctx, 'headgate_preflight.json') });
  if (preflight.has_blocking === 'true') return;
  const fullContext = prepareScope(changes, risk, complexity);
  const plan = step('node', [join(runtime, '.github/headgate/scripts/plan-review.js')]);
  if (plan.phase === 'reuse') return;
  if (plan.phase === 'handoff') {
    status('pending', 'HeadGate awaits a maintainer decision or explicit audit');
    return 'handoff';
  }
  if (plan.proceed !== 'true') throw Error('Missing HeadGate review plan');
  // The pinned planner counts vetoes as rounds. A skipped peer has no baseline for a delta.
  if (route === 'complex' && ['verify', 'final'].includes(plan.phase)) {
    const reviewPlan = load('review_plan.json');
    if (!canReviewDelta(reviewRows(number), { ...requirements, head: reviewPlan.previous, complexity, route })) {
      const { scopedContext } = await import(join(runtime, '.github/headgate/scripts/plan-review.js'));
      writeFileSync(context, scopedContext(Buffer.from(fullContext), load('review_scope.json'), { ...reviewPlan, phase: 'full' }));
      console.log('Restored full review scope because the prior round lacks the required reviewer pair.');
    }
  }
  status('pending', `HeadGate ${risk} complexity=${complexity} route=${route} review in progress`);
  exec('bash', ['scripts/mac-runner/setup-ai-clis.sh', '--check', route], { stdio: 'inherit' });
  const result = await cli.run({ env, route, submitReview(_repo, _pr, payload) {
    const current = pr();
    if (!eligible(current) || overrides(current).join() !== overrides(source).join() ||
        reviewPolicy().join() !== requirements.policy.join()) {
      throw Error('PR changed before review submission');
    }
    const input = stampReview(payload.body, receipt({ ...requirements, complexity, route }, payload.earlyBlock));
    exec('headgatectl', ['submit-review', '--event', payload.event, '--body-stdin'], {
      input, env: { ...env, GH_TOKEN: app }, stdio: ['pipe', 'ignore', 'inherit'],
    });
  } });
  appendFileSync(process.env.GITHUB_STEP_SUMMARY, `\nReviewer attempts for #${number} at \`${head}\`: ${result.providers.length} (\`${result.models}\`).\n`);
  if (result.degraded) throw Error('Required subscription review inconclusive');
}

function finalize(risk) {
  const reviews = reviewRows(number);
  const evaluated = snapshot(source, openPulls(), reviews, requirements);
  const evidence = gateEvidence(reviews, requirements);
  if (evidence.pending) return status('pending', evidence.pending, evaluated);
  // Use upstream ledger validation and thread reconciliation, but not its unrestricted
  // human override or approval mirror. Clara writes exactly one final status.
  const final = ctl('finalize', { OPT_IN: 'false', SHOULD_REVIEW: 'true', RUN_RECONCILE: 'true',
    LEDGER_OUTPUT: join(temp, 'headgate-findings-ledger.json'), SUMMARY_OUTPUT: join(temp, 'ledger.md') });
  if (final.ledger_ok !== 'true') throw Error('Invalid HeadGate ledger');
  appendFileSync(process.env.GITHUB_OUTPUT, 'ledger_ok=true\n');
  const bot = ctl('evaluate-gate', { REVIEWS_JSON: JSON.stringify(evidence.rows) });
  let writers = null;
  if (risk === 'R3' && bot.reason === 'r3_requires_human_review' &&
      reviews.some(r => isIndependentCandidate(r, head, source.user.login))) {
    const commits = commitIdentities(repo, number, graphql);
    if (commits && commits.length === source.commits) {
      const ref = encodeURIComponent(`refs/heads/${source.head.ref}`);
      writers = contributors(commits, pages(`activity?ref=${ref}`), head);
    }
  }
  const decision = decideGate({ risk, bot, reviews, head, author: source.user.login, canApprove: evaluated.canApprove,
    ownerApproval: evaluated.ownerApproval, contributors: writers, reconciledReviewId: evidence.reconciledReviewId });
  status(decision.state, decision.description, evaluated);
}

async function main() {
  if (!eligible(source)) return;
  if (event === 'issue_comment' && !allowed(process.env.GITHUB_ACTOR)) return;
  if (trusted !== (bootstrap || git('rev-parse', 'refs/remotes/origin/main'))) throw Error('Untrusted policy checkout');
  // An older PR base is valid if the current trusted main is its descendant.
  git('merge-base', '--is-ancestor', source.base.sha, base);
  // The full checkout already fetched every same-repository branch. A second fetch
  // on macOS can invoke the signed-in user's interactive Keychain helper.
  if (git('rev-parse', '--verify', `${head}^{commit}`) !== head) throw Error('Missing review head');
  const changes = changedFiles(base, head);
  const { risk, complexity, route, files } = classify(changes, { labels: overrides(source) });
  Object.assign(requirements, { risk, complexity, route, policy: reviewPolicy() });
  env.RISK_TIER = risk;
  console.log(`Clara policy: #${number} ${head} ${risk} complexity=${complexity} route=${route} ${overrides(source).join(' ')}`);
  for (const { path, tier, rule } of files) console.log(`  ${tier} ${rule}: ${path}`);
  label(risk);
  if (changes.some(c => c.binary)) {
    return status('failure', 'Unreviewable binary content. Submit a reviewable text change.',
      snapshot(source, openPulls(), reviewRows(number), requirements));
  }
  // A disposable, object-sharing clone has no registration in the persistent runner checkout.
  candidate = mkdtempSync(join(temp, 'review-head-'));
  try {
    git('clone', '--quiet', '--shared', '--no-checkout', '--no-tags', '.', candidate);
    git('-C', candidate, 'update-ref', '--no-deref', 'HEAD', head);
    copyFileSync('.headgate.yml', join(candidate, '.headgate.yml'));
    // v2 preflight only reads Go source. Keep its inputs as inert files.
    for (const { path } of changes) {
      if (!path.endsWith('.go')) continue;
      const entry = git('--literal-pathspecs', 'ls-tree', head, '--', path);
      if (entry.startsWith('100')) git('-C', candidate, '--literal-pathspecs', 'restore', '--source=HEAD', '--', path);
    }
    if (mode !== 'gate-replay' && await review(changes, risk) === 'handoff') return;
    finalize(risk);
  } finally {
    rmSync(candidate, { recursive: true, force: true });
  }
}

try {
  await main();
} catch (error) {
  if (eligible(pr())) status('pending', 'HeadGate INCONCLUSIVE — inspect the run and retry');
  throw error;
}

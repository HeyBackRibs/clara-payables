import { execFileSync } from 'node:child_process';
import { appendFileSync, copyFileSync, readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import cli from '../../scripts/headgate-cli-review.js';
import { changedFiles, classify } from './classify-risk.mjs';
import { decideGate } from './human-gate.mjs';

const { GITHUB_REPOSITORY: repo, PR_NUMBER: number, REVIEW_MODE: mode, RUNNER_TEMP: temp,
  HEADGATE_RUNTIME: runtime, APP_TOKEN: app, GITHUB_EVENT_NAME: event } = process.env;
if (repo !== 'HeyBackRibs/clara-payables' || !/^[1-9]\d*$/.test(number) || !app ||
    !['gate', 'audit', 'gate-replay'].includes(mode)) throw Error('Invalid review inputs');
const ctx = join(temp, 'headgate-context');
const context = join(ctx, 'review_context.md');
const candidate = join(temp, 'review-head');
const exec = (cmd, args, opts = {}) => execFileSync(cmd, args, {
  encoding: 'utf8', maxBuffer: 32 * 1024 * 1024, ...opts,
});
const git = (...args) => exec('git', args).trimEnd();
const api = (endpoint, ...args) => exec('gh', ['api', `repos/${repo}/${endpoint}`, ...args]);
const pr = () => JSON.parse(api(`pulls/${number}`));
const load = name => JSON.parse(readFileSync(join(ctx, name), 'utf8'));
const pages = endpoint => JSON.parse(api(`${endpoint}?per_page=100`, '--paginate', '--slurp')).flat();
const allowed = login => ['write', 'maintain', 'admin'].includes(
  JSON.parse(api(`collaborators/${encodeURIComponent(login)}/permission`)).permission);
const source = pr();
const head = source.head.sha, base = source.base.sha;
const eligible = p => p.state === 'open' && !p.draft && p.base.ref === 'main' &&
  p.head.repo?.full_name === repo && p.head.sha === head && p.base.sha === base;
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
function status(state, description) {
  if (!eligible(pr())) throw Error('PR closed or changed during review');
  api(`statuses/${head}`, '--silent', '-f', 'context=headgate/gate', '-f', `state=${state}`,
    '-f', `description=${description}`, '-f', `target_url=https://github.com/${repo}/actions/runs/${process.env.GITHUB_RUN_ID}`);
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
  const patch = git('diff', '--no-ext-diff', '--no-textconv', '--no-renames', `${base}...${head}`, '--');
  if (!patch) throw Error('Missing PR patch');
  const diff = `\n### Diff\n\n\`\`\`diff\n${patch}\n\`\`\`\n`;
  writeFileSync(context, lines.join('\n') + diff);
  writeFileSync(join(ctx, 'review_scope.json'), JSON.stringify({ ...scope,
    files: changes.map(c => c.path), diff_bytes: Buffer.byteLength(diff) }));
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
  const { complexity } = classify(changes, { labels: source.labels.map(l => l.name), audit: mode === 'audit', unresolved });
  env.HEADGATE_COMPLEXITY = complexity;
  env.HEADGATE_CLI_TIMEOUT_MS = complexity === 'complex' ? '1200000' : '600000';
  env.HEADGATE_FAST_LATENCY_SLO_MS = String(Number(prepared.latency_budget_seconds) * 1000);
  const preflight = ctl('submit-preflight', { GH_TOKEN: app, PREFLIGHT_FILE: join(ctx, 'headgate_preflight.json') });
  if (preflight.has_blocking === 'true') return;
  prepareScope(changes, risk, complexity);
  const plan = step('node', [join(runtime, '.github/headgate/scripts/plan-review.js')]);
  if (plan.phase === 'reuse') return;
  if (plan.phase === 'handoff') {
    status('pending', 'HeadGate awaits a maintainer decision or explicit audit');
    return 'handoff';
  }
  if (plan.proceed !== 'true') throw Error('Missing HeadGate review plan');
  status('pending', `HeadGate ${risk} ${complexity} review in progress`);
  exec('bash', ['scripts/mac-runner/setup-ai-clis.sh', '--check', complexity], { stdio: 'inherit' });
  const result = await cli.run({ env, submitReview(_repo, _pr, payload) {
    if (!eligible(pr())) throw Error('PR changed before review submission');
    exec('headgatectl', ['submit-review', '--event', payload.event, '--body-stdin'], {
      input: payload.body, env: { ...env, GH_TOKEN: app }, stdio: ['pipe', 'ignore', 'inherit'],
    });
  } });
  if (result.degraded) throw Error('Required subscription review inconclusive');
}

function finalize(risk) {
  const reviews = pages(`pulls/${number}/reviews`);
  const botReviews = reviews.filter(r => r.commit_id === head && r.user?.login === 'headgate-code-reviewer[bot]' && r.user.type === 'Bot');
  if (!botReviews.length) {
    status('pending', 'No review for this commit. Request /headgate review.');
    if (mode !== 'gate-replay') throw Error('Missing current-head App review');
    return;
  }
  // Use upstream ledger validation and thread reconciliation, but not its unrestricted
  // human override or approval mirror. Clara writes exactly one final status.
  const final = ctl('finalize', { OPT_IN: 'false', SHOULD_REVIEW: 'true', RUN_RECONCILE: 'true',
    LEDGER_OUTPUT: join(temp, 'headgate-findings-ledger.json'), SUMMARY_OUTPUT: join(temp, 'ledger.md') });
  if (final.ledger_ok !== 'true') throw Error('Invalid HeadGate ledger');
  appendFileSync(process.env.GITHUB_OUTPUT, 'ledger_ok=true\n');
  const bot = ctl('evaluate-gate', { REVIEWS_JSON: JSON.stringify(botReviews) });
  const decision = decideGate({ risk, bot, reviews, head, author: source.user.login, canApprove: allowed });
  status(decision.state, decision.description);
}

async function main() {
  if (!eligible(source)) return;
  if (event === 'issue_comment' && !allowed(process.env.GITHUB_ACTOR)) return;
  const trusted = git('rev-parse', 'HEAD');
  if (trusted !== (process.env.HEADGATE_BOOTSTRAP_SHA || base)) throw Error('Trusted checkout does not match policy revision');
  // The full checkout already fetched every same-repository branch. A second fetch
  // on macOS can invoke the signed-in user's interactive Keychain helper.
  if (git('rev-parse', '--verify', `${head}^{commit}`) !== head) throw Error('Missing review head');
  const changes = changedFiles(base, head);
  const { risk, reasons } = classify(changes, { labels: source.labels.map(l => l.name) });
  env.RISK_TIER = risk;
  console.log(`Clara policy: #${number} ${head} ${risk} ${reasons.join(', ')}`);
  label(risk);
  // The planner needs HEAD, not executable PR files. Never check out PR symlinks.
  git('worktree', 'add', '--detach', '--no-checkout', candidate, head);
  try {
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
    git('worktree', 'remove', '--force', candidate);
  }
}

try {
  await main();
} catch (error) {
  if (eligible(pr())) status('pending', 'HeadGate INCONCLUSIVE — inspect the run and retry');
  throw error;
}

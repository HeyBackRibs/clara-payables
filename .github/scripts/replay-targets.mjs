import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { pathToFileURL } from 'node:url';
import { realpathSync } from 'node:fs';
import cli from '../../scripts/headgate-cli-review.js';

const repo = process.env.GITHUB_REPOSITORY;
export const api = (endpoint, ...args) => execFileSync('gh', ['api', `repos/${repo}/${endpoint}`, ...args],
  { encoding: 'utf8', maxBuffer: 32 * 1024 * 1024 });
export const pages = endpoint => JSON.parse(api(`${endpoint}${endpoint.includes('?') ? '&' : '?'}per_page=100`,
  '--paginate', '--slurp')).flat();
export const openPulls = () => pages('pulls?state=open&base=main').filter(p => !p.draft && p.head.repo?.full_name === repo);
export const reviewRows = number => pages(`pulls/${number}/reviews`);
export const overrides = pr => pr.labels.map(l => l.name).filter(l => /^risk-override:R[0-3]$/i.test(l)).sort();

export const allowed = login => ['write', 'maintain', 'admin'].includes(
  JSON.parse(api(`collaborators/${encodeURIComponent(login)}/permission`)).permission);

export function reviewPolicy() {
  return execFileSync('git', ['rev-parse', 'HEAD:.headgate.yml', 'HEAD:.github',
    'HEAD:scripts/headgate-cli-review.js', 'HEAD:scripts/mac-runner'], { encoding: 'utf8' }).trimEnd().split('\n');
}

export function snapshot(pr, pulls, reviews, { policy, canApprove = allowed, env = process.env }) {
  const peers = pulls.filter(p => p.head.sha === pr.head.sha).map(p => p.number).sort();
  const ambiguous = peers.length !== 1 || peers[0] !== pr.number;
  const permissions = new Map();
  const hash = createHash('sha256').update(JSON.stringify(peers));
  if (!ambiguous) {
    const routes = ['trivial', 'fast-standard', 'standard', 'complex']
      .map(complexity => cli.resolveExecutionPlan({ complexity, env }).targets);
    hash.update(JSON.stringify([pr.head.sha, overrides(pr), policy, routes]));
    for (const r of reviews) {
      if (r.state === 'PENDING') continue;
      const login = r.user?.login;
      if (login && r.user.type === 'User' && ['APPROVED', 'CHANGES_REQUESTED'].includes(r.state) &&
          !permissions.has(login)) permissions.set(login, canApprove(login));
      hash.update(JSON.stringify([r.id, r.state, r.commit_id, r.submitted_at, login, r.user?.type,
        r.author_association, !!r.performed_via_github_app, r.body]));
    }
    hash.update(JSON.stringify([...permissions]));
  }
  // The human gate must consume exactly the authorization evidence behind the stamp.
  return { ambiguous, stamp: hash.digest('hex'), canApprove: login => permissions.get(login) === true };
}

export function replayTargets(pulls, reviews, status, options) {
  const targets = [];
  for (const pr of pulls) {
    const gate = status(pr.head.sha);
    if (!gate) continue; // New heads are handled by pull_request_target.
    try {
      const { stamp } = snapshot(pr, pulls, reviews(pr.number), options);
      if (gate.target_url?.endsWith(`?headgate=${stamp}`)) continue;
    } catch {
      // A missing permission lookup must trigger a fail-closed replay, not preserve a green status.
      console.warn(`Cannot verify review inputs for #${pr.number}; requesting replay`);
    }
    targets.push(String(pr.number));
  }
  return targets;
}

if (process.argv[1] && import.meta.url === pathToFileURL(realpathSync(process.argv[1])).href) {
  const status = sha => JSON.parse(api(`commits/${sha}/status`)).statuses.find(s => s.context === 'headgate/gate');
  console.log(JSON.stringify(replayTargets(openPulls(), reviewRows, status, { policy: reviewPolicy() })));
}

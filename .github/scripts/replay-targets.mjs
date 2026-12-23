import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { pathToFileURL } from 'node:url';
import { realpathSync } from 'node:fs';

const repo = process.env.GITHUB_REPOSITORY;
export const api = (endpoint, ...args) => execFileSync('gh', ['api', `repos/${repo}/${endpoint}`, ...args],
  { encoding: 'utf8', maxBuffer: 32 * 1024 * 1024 });
export const pages = endpoint => JSON.parse(api(`${endpoint}${endpoint.includes('?') ? '&' : '?'}per_page=100`,
  '--paginate', '--slurp')).flat();
export const openPulls = () => pages('pulls?state=open&base=main').filter(p => !p.draft && p.head.repo?.full_name === repo);
export const reviewRows = number => pages(`pulls/${number}/reviews`);
export const overrides = pr => pr.labels.map(l => l.name).filter(l => /^risk-override:R[0-3]$/i.test(l)).sort();

// A dismissal can change state without changing the review ID or submission time.
export function snapshot(pr, pulls, reviews) {
  const peers = pulls.filter(p => p.head.sha === pr.head.sha).map(p => p.number).sort();
  const states = reviews.filter(r => r.state !== 'PENDING').map(r => [r.id, r.state, r.commit_id, r.user?.login]);
  const input = peers.length === 1 ? [peers, overrides(pr), states] : [peers];
  return { ambiguous: peers.length !== 1 || peers[0] !== pr.number,
    stamp: createHash('sha256').update(JSON.stringify(input)).digest('hex') };
}

export function replayTargets(pulls, reviews, status) {
  const targets = [];
  for (const pr of pulls) {
    const gate = status(pr.head.sha);
    if (!gate) continue; // New heads are handled by pull_request_target.
    const { stamp } = snapshot(pr, pulls, reviews(pr.number));
    if (!gate.target_url?.endsWith(`?headgate=${stamp}`)) targets.push(String(pr.number));
  }
  return targets;
}

if (process.argv[1] && import.meta.url === pathToFileURL(realpathSync(process.argv[1])).href) {
  const status = sha => JSON.parse(api(`commits/${sha}/status`)).statuses.find(s => s.context === 'headgate/gate');
  console.log(JSON.stringify(replayTargets(openPulls(), reviewRows, status)));
}

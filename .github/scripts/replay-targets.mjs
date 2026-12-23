import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { pathToFileURL } from 'node:url';
import { realpathSync } from 'node:fs';
import cli from '../../scripts/headgate-cli-review.js';

const repo = process.env.GITHUB_REPOSITORY;
export const api = (endpoint, ...args) => execFileSync('gh', ['api', `repos/${repo}/${endpoint}`, ...args],
  { encoding: 'utf8', maxBuffer: 32 * 1024 * 1024 });
export const graphql = (query, variables) => JSON.parse(execFileSync('gh', ['api', 'graphql', '--input', '-'], {
  encoding: 'utf8', maxBuffer: 32 * 1024 * 1024, input: JSON.stringify({ query, variables }),
}));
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

const validId = id => Number.isSafeInteger(id) && id > 0;

function ownerCommand(pr, comments) {
  const base = pr.base?.repo;
  const owner = base?.owner;
  const head = pr.head.sha;
  if (base?.full_name !== 'HeyBackRibs/clara-payables' || base.private !== true ||
      owner?.type !== 'User' || owner.login !== 'HeyBackRibs' || !validId(owner.id) ||
      !/^[a-f0-9]{40}$/.test(head)) return null;
  const isOwner = user => user?.type === 'User' && user.login === owner.login && user.id === owner.id;
  if (!isOwner(pr.user)) return null;

  let latest = null;
  for (const c of comments(pr.number)) {
    if (c.body !== `/headgate approve ${head}` || !validId(c.id) || !isOwner(c.user) ||
        c.author_association !== 'OWNER' || c.performed_via_github_app !== null ||
        c.created_at !== c.updated_at || typeof c.created_at !== 'string' ||
        !Number.isFinite(Date.parse(c.created_at))) continue;
    if (!latest || c.created_at > latest.created_at ||
        (c.created_at === latest.created_at && c.id > latest.id)) latest = c;
  }
  return latest;
}

// REST timestamps cannot distinguish edits made in the same second as creation.
function unedited(id, query) {
  if (typeof id !== 'string' || !id) return false;
  const result = query('query($id: ID!) { node(id: $id) { ... on IssueComment { id lastEditedAt } } }', { id });
  const node = result?.data?.node;
  return node?.id === id && node.lastEditedAt === null &&
    (result.errors === undefined || (Array.isArray(result.errors) && result.errors.length === 0));
}

export function snapshot(pr, pulls, reviews, { policy, canApprove = allowed, env = process.env,
  comments = number => pages(`issues/${number}/comments`), graphql: query = graphql }) {
  const peers = pulls.filter(p => p.head.sha === pr.head.sha).map(p => p.number).sort();
  const ambiguous = peers.length !== 1 || peers[0] !== pr.number;
  const permissions = new Map();
  const permitted = login => {
    if (!permissions.has(login)) permissions.set(login, canApprove(login));
    return permissions.get(login) === true;
  };
  let ownerApproval = null;
  const hash = createHash('sha256').update(JSON.stringify(peers));
  if (!ambiguous) {
    const routes = ['trivial', 'fast-standard', 'standard', 'complex']
      .map(complexity => cli.resolveExecutionPlan({ complexity, env }).targets);
    hash.update(JSON.stringify([pr.head.sha, overrides(pr), policy, routes]));
    let latestApp;
    for (const r of reviews) {
      if (r.state === 'PENDING') continue;
      const login = r.user?.login;
      if (login && r.user.type === 'User' && ['APPROVED', 'CHANGES_REQUESTED'].includes(r.state)) permitted(login);
      if (r.commit_id === pr.head.sha && r.user?.type === 'Bot' && login === 'headgate-code-reviewer[bot]' &&
          r.submitted_at && (!latestApp || r.submitted_at > latestApp.submitted_at ||
            (r.submitted_at === latestApp.submitted_at && r.id > latestApp.id))) latestApp = r;
      hash.update(JSON.stringify([r.id, r.state, r.commit_id, r.submitted_at, login, r.user?.type,
        r.author_association, !!r.performed_via_github_app, r.body]));
    }
    if (latestApp?.state === 'COMMENTED') {
      const command = ownerCommand(pr, comments);
      if (command && permitted(command.user.login) && unedited(command.node_id, query)) {
        ownerApproval = { id: command.id, login: command.user.login, head: pr.head.sha, created_at: command.created_at };
        hash.update(JSON.stringify([pr.user.id, ownerApproval, command.node_id]));
      }
    }
    hash.update(JSON.stringify([...permissions]));
  }
  // The human gate must consume exactly the authorization evidence behind the stamp.
  return { ambiguous, stamp: hash.digest('hex'), ownerApproval, canApprove: login => permissions.get(login) === true };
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

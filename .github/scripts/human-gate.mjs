const headgate = 'headgate-code-reviewer[bot]';
const trusted = new Set(['OWNER', 'MEMBER', 'COLLABORATOR']);
const failure = description => ({ state: 'failure', description });

export function contributors(commits, activity, head) {
  if (!head || !Array.isArray(commits) || commits.at(-1)?.sha !== head || !Array.isArray(activity)) return null;
  const logins = new Set();
  function add(account) {
    if (typeof account?.login !== 'string' || !account.login.trim()) return false;
    logins.add(account.login.toLowerCase());
    return true;
  }
  for (const commit of commits) {
    if (!commit?.sha || !add(commit.author) || !add(commit.committer)) return null;
  }

  // A force push can point outside the PR commit list. Trace the ref back to creation.
  let tip = head;
  for (const event of activity) {
    if (event?.after !== tip || !add(event.actor)) return null;
    if (event.activity_type === 'branch_creation') return event.before === '0'.repeat(40) ? logins : null;
    if (!['push', 'force_push'].includes(event.activity_type) || !event.before) return null;
    tip = event.before;
  }
  return null;
}

export function decideGate({ risk, bot, reviews, head, author, canApprove, contributors, reconciledReviewId }) {
  if (!head || !author || !['R0', 'R1', 'R2', 'R3'].includes(risk)) {
    return failure('Missing or invalid HeadGate context');
  }
  // Only the policy hold is releasable. Reconciliation and blocker failures always win.
  const held = risk === 'R3' && bot?.state === 'failure' && bot.reason === 'r3_requires_human_review';
  if (!held && bot?.state !== 'success') return failure(bot?.description || 'HeadGate decision unavailable');

  let latestBot;
  let terminalBot;
  const humans = new Map();
  for (const review of reviews) {
    const { user, state, submitted_at: time } = review;
    if (state === 'PENDING' || !user?.login) continue;
    if (user.login === headgate && user.type === 'Bot' && review.commit_id === head) {
      if (!latestBot || time >= latestBot.submitted_at) latestBot = review;
      if (['APPROVED', 'CHANGES_REQUESTED'].includes(state) &&
          (!terminalBot || time >= terminalBot.submitted_at)) terminalBot = review;
      continue;
    }
    if (!['APPROVED', 'CHANGES_REQUESTED', 'DISMISSED'].includes(state)) continue;
    const login = user.login.toLowerCase();
    // headgatectl's approval mirror is not a human sign-off, even under a user token.
    if (review.state === 'APPROVED' && review.body?.trim() === 'HeadGate approved this PR.') continue;
    if (user.type !== 'User' || login.endsWith('[bot]') ||
        !trusted.has(review.author_association) || review.performed_via_github_app) continue;
    // REST returns UTC timestamps in chronological order. Keep dismissals to revoke older approvals.
    const previous = humans.get(login);
    if (!previous || time >= previous.submitted_at) humans.set(login, review);
  }
  const reviewedAt = Date.parse(latestBot?.submitted_at);
  const reconciled = risk === 'R3' && latestBot?.state === 'COMMENTED' &&
    reconciledReviewId != null && reconciledReviewId === latestBot.id;
  if (!['APPROVED', 'COMMENTED'].includes(latestBot?.state) || !Number.isFinite(reviewedAt) ||
      (terminalBot?.state === 'CHANGES_REQUESTED' && !reconciled)) {
    return failure('Awaiting a clean HeadGate review on the current head');
  }

  if (risk === 'R3' && !(contributors instanceof Set)) return failure('Cannot verify R3 contributor identities');
  let approved = false;
  for (const [login, review] of humans) {
    // A push invalidates an approval, not an outstanding request for changes.
    if (review.state === 'CHANGES_REQUESTED') {
      if (canApprove(review.user.login) === true) return failure('Reviewer requested changes');
    } else if (risk === 'R3' && review.state === 'APPROVED' && review.commit_id === head &&
               login !== author.toLowerCase() && !contributors.has(login) &&
               Date.parse(review.submitted_at) > reviewedAt && canApprove(review.user.login) === true) {
      approved = true;
    }
  }
  if (risk !== 'R3') return { state: 'success', description: bot.description };
  if (!approved) return failure('R3 requires independent approval after HeadGate on the current head');
  return { state: 'success', description: 'HeadGate and independent R3 review passed' };
}

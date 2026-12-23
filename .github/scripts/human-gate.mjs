const headgate = 'headgate-code-reviewer[bot]';
const trusted = new Set(['OWNER', 'MEMBER', 'COLLABORATOR']);
const failure = description => ({ state: 'failure', description });

export function decideGate({ risk, bot, reviews, head, author, canApprove }) {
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
      if (state !== 'COMMENTED' && (!terminalBot || time >= terminalBot.submitted_at)) terminalBot = review;
      continue;
    }
    if (!['APPROVED', 'CHANGES_REQUESTED', 'DISMISSED'].includes(state)) continue;
    const login = user.login.toLowerCase();
    // headgatectl's approval mirror is not a human sign-off, even under a user token.
    if (review.state === 'APPROVED' && review.body?.trim() === 'HeadGate approved this PR.') continue;
    if (user.type !== 'User' || login.endsWith('[bot]') || login === author.toLowerCase() ||
        !trusted.has(review.author_association) || review.performed_via_github_app) continue;
    // REST returns UTC timestamps in chronological order. Keep dismissals to revoke older approvals.
    const previous = humans.get(login);
    if (!previous || time >= previous.submitted_at) humans.set(login, review);
  }
  const reviewedAt = Date.parse(latestBot?.submitted_at);
  if (!['APPROVED', 'COMMENTED'].includes(latestBot?.state) || !Number.isFinite(reviewedAt) ||
      terminalBot?.state === 'CHANGES_REQUESTED') {
    return failure('Awaiting a clean HeadGate review on the current head');
  }

  let approved = false;
  for (const review of humans.values()) {
    // A push invalidates an approval, not an outstanding request for changes.
    if (review.state === 'CHANGES_REQUESTED') {
      if (canApprove(review.user.login) === true) return failure('Reviewer requested changes');
    } else if (risk === 'R3' && review.state === 'APPROVED' && review.commit_id === head &&
               Date.parse(review.submitted_at) > reviewedAt && canApprove(review.user.login) === true) {
      approved = true;
    }
  }
  if (risk !== 'R3') return { state: 'success', description: bot.description };
  if (!approved) return failure('R3 requires independent approval after HeadGate on the current head');
  return { state: 'success', description: 'HeadGate and independent R3 review passed' };
}

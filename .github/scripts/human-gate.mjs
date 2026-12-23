const headgate = 'headgate-code-reviewer[bot]';
const trusted = new Set(['OWNER', 'MEMBER', 'COLLABORATOR']);
const failure = description => ({ state: 'failure', description });

const authorFields = `totalCount pageInfo { hasNextPage endCursor } nodes { user { login } }`;
const commitsQuery = `query($owner: String!, $name: String!, $number: Int!, $after: String) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $number) {
      commits(first: 100, after: $after) {
        totalCount pageInfo { hasNextPage endCursor }
        nodes { commit {
          oid author { user { login } } committer { user { login } }
          authors(first: 100) { ${authorFields} }
        } }
      }
    }
  }
}`;
const authorsQuery = `query($owner: String!, $name: String!, $oid: GitObjectID!, $after: String!) {
  repository(owner: $owner, name: $name) {
    object(oid: $oid) { ... on Commit { oid authors(first: 100, after: $after) { ${authorFields} } } }
  }
}`;

function connection(page, next) {
  const total = page?.totalCount;
  if (!Number.isSafeInteger(total) || total < 1) return null;
  const rows = [];
  const cursors = new Set();
  while (page?.totalCount === total && Array.isArray(page.nodes) && page.nodes.length) {
    rows.push(...page.nodes);
    const { hasNextPage, endCursor } = page.pageInfo ?? {};
    if (hasNextPage === false) return rows.length === total ? rows : null;
    if (hasNextPage !== true || rows.length >= total || !endCursor || cursors.has(endCursor)) return null;
    cursors.add(endCursor);
    page = next(endCursor);
  }
  return null;
}

const mapped = account => typeof account?.login === 'string' && /^\S+$/.test(account.login);
function complete(commit) {
  return !!commit?.sha && mapped(commit.author) && mapped(commit.committer) &&
    Array.isArray(commit.authors) && commit.authors.every(mapped) &&
    commit.authors.some(account => account.login.toLowerCase() === commit.author.login.toLowerCase());
}

export function commitIdentities(repo, number, graphql) {
  const [owner, name] = repo.split('/');
  function repository(query, variables) {
    const result = graphql(query, { owner, name, ...variables });
    return result?.errors?.length ? null : result?.data?.repository;
  }
  function page(after) {
    const variables = { number: Number(number) };
    if (after) variables.after = after;
    return repository(commitsQuery, variables)?.pullRequest?.commits;
  }
  const rows = connection(page(), page);
  if (!rows) return null;
  const commits = [];
  const seen = new Set();
  for (const row of rows) {
    const commit = row?.commit;
    const oid = commit?.oid;
    if (!oid || seen.has(oid)) return null;
    seen.add(oid);
    const authors = connection(commit.authors, after => {
      const object = repository(authorsQuery, { oid, after })?.object;
      return object?.oid === oid ? object.authors : null;
    });
    const identity = { sha: oid, author: commit.author?.user, committer: commit.committer?.user,
      authors: authors?.map(actor => actor?.user) };
    if (!complete(identity)) return null;
    commits.push(identity);
  }
  return commits;
}

export function contributors(commits, activity, head) {
  if (!head || !Array.isArray(commits) || commits.at(-1)?.sha !== head || !Array.isArray(activity)) return null;
  const logins = new Set();
  const add = account => logins.add(account.login.toLowerCase());
  for (const commit of commits) {
    if (!complete(commit)) return null;
    add(commit.committer);
    for (const author of commit.authors) add(author);
  }

  // A force push can point outside the PR commit list. Trace the ref back to creation.
  let tip = head;
  for (const event of activity) {
    if (event?.after !== tip || !mapped(event.actor)) return null;
    add(event.actor);
    if (event.activity_type === 'branch_creation') return event.before === '0'.repeat(40) ? logins : null;
    if (!['push', 'force_push', 'pr_merge'].includes(event.activity_type) || !event.before) return null;
    tip = event.before;
  }
  return null;
}

function isHumanReview(review) {
  const { user } = review;
  // headgatectl's approval mirror is not a human sign-off, even under a user token.
  return user?.type === 'User' && mapped(user) && !user.login.toLowerCase().endsWith('[bot]') &&
    trusted.has(review.author_association) && !review.performed_via_github_app &&
    !(review.state === 'APPROVED' && review.body?.trim() === 'HeadGate approved this PR.');
}

export function isIndependentCandidate(review, head, author) {
  return review.state === 'APPROVED' && review.commit_id === head && isHumanReview(review) &&
    review.user.login.toLowerCase() !== author.toLowerCase();
}

export function decideGate({ risk, bot, reviews, head, author, canApprove, contributors, reconciledReviewId, ownerApproval }) {
  if (!head || !author || !['R0', 'R1', 'R2', 'R3'].includes(risk)) {
    return failure('Missing or invalid HeadGate context');
  }
  // Only the policy hold is releasable. Reconciliation and blocker failures always win.
  const held = risk === 'R3' && bot?.state === 'failure' && bot.reason === 'r3_requires_human_review';
  if (!held && bot?.state !== 'success') return failure(bot?.description || 'HeadGate decision unavailable');

  let latestBot;
  let terminalBot;
  let requestedChanges = false;
  const humans = new Map();
  for (const review of reviews) {
    const { user, state, submitted_at: time } = review;
    if (state === 'PENDING' || !user?.login) continue;
    if (user.login === headgate && user.type === 'Bot' && review.commit_id === head) {
      if (!latestBot || time >= latestBot.submitted_at) latestBot = review;
      if (state === 'CHANGES_REQUESTED') requestedChanges = true;
      if (['APPROVED', 'CHANGES_REQUESTED'].includes(state) &&
          (!terminalBot || time >= terminalBot.submitted_at)) terminalBot = review;
      continue;
    }
    if (!['APPROVED', 'CHANGES_REQUESTED', 'DISMISSED'].includes(state)) continue;
    if (!isHumanReview(review)) continue;
    const login = user.login.toLowerCase();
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

  const ownerEligible = held && latestBot.state === 'COMMENTED' && (!requestedChanges || reconciled) &&
    author.toLowerCase() === 'heybackribs' && /^[0-9a-f]{40}$/.test(head);
  const signed = ownerEligible && Number.isSafeInteger(ownerApproval?.id) && ownerApproval.id > 0 &&
    ownerApproval.head === head && ownerApproval.login?.toLowerCase() === author.toLowerCase() &&
    typeof ownerApproval.created_at === 'string' && Date.parse(ownerApproval.created_at) > reviewedAt &&
    canApprove(ownerApproval.login) === true;
  const traced = contributors instanceof Set;
  let approved = false;
  let unverified = false;
  for (const [login, review] of humans) {
    // A push invalidates an approval, not an outstanding request for changes.
    if (review.state === 'CHANGES_REQUESTED') {
      if (canApprove(review.user.login) === true) return failure('Reviewer requested changes');
    } else if (risk === 'R3' && !signed && isIndependentCandidate(review, head, author) &&
               Date.parse(review.submitted_at) > reviewedAt) {
      if (!traced) unverified = held;
      else if (!contributors.has(login) && canApprove(review.user.login) === true) approved = true;
    }
  }
  if (risk !== 'R3') return { state: 'success', description: bot.description };
  if (signed) return { state: 'success', description: 'HeadGate and owner R3 sign-off passed' };
  if (approved) return { state: 'success', description: 'HeadGate and independent R3 review passed' };
  if (unverified) return failure('Cannot verify R3 contributor identities');
  if (ownerEligible) return failure(`R3 requires independent approval or an owner PR comment: /headgate approve ${head}`);
  return failure('R3 requires independent approval after HeadGate on the current head');
}

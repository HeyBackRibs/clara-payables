import { execFileSync } from 'node:child_process';

function validate({ path, lines }) {
  if (typeof path !== 'string' || !path.trim() || /[\\\p{Cc}\p{Cf}\p{Cs}\p{Zl}\p{Zp}]/u.test(path) ||
      path.split('/').some(part => !part || part === '.' || part === '..')) {
    throw new Error('Invalid changed path');
  }
  if (!Number.isSafeInteger(lines) || lines < 0) throw new Error('Invalid line count');
}

export function changedFiles(base, head) {
  for (const sha of [base, head]) {
    if (typeof sha !== 'string' || !/^[a-f0-9]{40}$/i.test(sha)) throw new Error('Expected a full commit SHA');
  }
  // Renames are a deletion plus an addition: the source may carry a human-review floor.
  const output = execFileSync('git', [
    'diff', '--no-renames', '--numstat', '-z', '--no-ext-diff', '--no-textconv',
    '--ignore-submodules=none', `${base}...${head}`, '--',
  ], { maxBuffer: 4 * 1024 * 1024 });
  if (!output.length || output.at(-1) !== 0) throw new Error('Empty or incomplete change manifest');
  const text = new TextDecoder('utf-8', { fatal: true }).decode(output);
  return text.slice(0, -1).split('\0').map(record => {
    const match = /^(?:(\d+)\t(\d+)|-\t-)\t([^\t]+)$/.exec(record);
    if (!match) throw new Error('Invalid Git numstat record');
    const [, added, removed, path] = match;
    const change = added === undefined
      ? { path, lines: 0, binary: true }
      : { path, lines: Number(added) + Number(removed) };
    validate(change);
    return change;
  });
}

// R2 requires exact paths approved by both reviewers and the owner.
// Editing this list is a governance change, so it is always R3 itself.
const approvedR2 = [
  'tests/test_adoption.py',
  'tests/test_funnel.py',
  'payables/templates/pilot.html',
];

// Only the offline archive's index, timestamped OMP pages and selection list are prose.
// The exporter and its redaction rules remain under scripts/ governance.
const sessionPage = /^docs\/ai-sessions\/\d{4}-\d{2}-\d{2}T\d{2}-\d{2}-\d{2}-\d{3}Z_[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\.html$/;

// The first match decides. Never infer safety from file contents: anything unlisted is R3.
const rules = [
  ['governance', 'R3', path => /(^|\/)\./.test(path)],
  // Includes variants that tools load, such as AGENTS.override.md and CLAUDE.local.md.
  ['agent-instructions', 'R3', path => /(^|\/)(agents|claude|gemini|skill)([._-][^/]*)?\.md$|(^|\/)codeowners$/i.test(path)],
  ['documentation', 'R0', path => /(^|\/)README\.md$|^(docs|artifacts)\/.+\.md$/.test(path)],
  ['documentation', 'R0', path => path === 'scripts/public-sessions.txt' ||
    path === 'docs/ai-sessions/index.html' || sessionPage.test(path)],
  ['governance', 'R3', path => /^scripts\/|^(pyproject\.toml|uv\.lock)$/.test(path)],
  ['database', 'R3', path => /^(sql|fixtures|data)\/|\.sql$/.test(path)],
  ['styling', 'R1', path => /\.css$/.test(path)],
  ['approved-r2', 'R2', path => approvedR2.includes(path)],
  ['tests', 'R3', path => /^tests\//.test(path)],
  ['application', 'R3', path => /^payables\//.test(path)],
  ['unlisted', 'R3', () => true],
];

// Prose, tests and generated lockfiles don't measure implementation scope, whatever their risk.
const outsideScope = /\.md$|^tests\/|\.test\.|\.lock$|(^|\/)(package-lock|npm-shrinkwrap)\.json$|-lock\.yaml$/;

export function classify(changes, { labels = [], audit = false, unresolved = false } = {}) {
  if (!Array.isArray(changes) || !changes.length) throw new Error('Empty change manifest');
  let total = 0, implementation = 0, count = 0;
  const files = changes.map(change => {
    validate(change);
    const { path, lines, binary } = change;
    const [rule, tier] = binary ? ['binary', 'R3'] : rules.find(([, , matches]) => matches(path));
    total += lines;
    if (rule !== 'documentation' && !outsideScope.test(path)) {
      implementation += lines;
      count++;
    }
    return { path, tier, rule };
  });
  if (!Number.isSafeInteger(total)) throw new Error('Invalid total line count');

  // Overrides can only raise the highest tier in the diff.
  const overrides = labels.map(label => /^risk-override:(R[0-3])$/i.exec(label)?.[1].toUpperCase()).filter(Boolean);
  const risk = [...files.map(file => file.tier), ...overrides].sort().at(-1);

  const complexity = implementation >= 1000 || count >= 15 ? 'complex'
    : implementation >= 150 || count > 4 ? 'standard'
    : implementation >= 50 || count > 2 || total >= 400 ? 'fast-standard' : 'trivial';

  let route = complexity;
  if (risk === 'R3') route = 'complex';
  else if (risk === 'R2' && complexity === 'trivial') route = 'fast-standard';
  else if (risk < 'R2' && complexity !== 'trivial') route = 'fast-standard';
  if ((audit || unresolved) && route !== 'complex') route = 'standard';
  return { risk, complexity, route, files };
}

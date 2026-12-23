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

const governance = /(^|\/)(?:\.github|\.omp|\.githooks|\.gitmodules|\.gitattributes|\.gitignore|scripts?|codeowners|agents|governance|polic(?:y|ies)|rules|dockerfile|(?:docker-)?compose|makefile|ci|deploy)(?:[./_-]|$)|head[-_]?gate|risk[-_]?(?:config|policy)/;
const dependencies = /(^|\/)(?:requirements[^/]*\.(?:txt|in)|constraints[^/]*\.txt|pyproject\.toml|setup\.(?:py|cfg)|pipfile|package\.json|(?:package-lock|npm-shrinkwrap)\.json|pnpm-lock\.yaml|go\.(?:mod|sum)|cargo\.toml|gemfile|composer\.json|\.npmrc|dependencies)(?:$|[./])|\.lock(?:b|\.|$)|[-_]lock\./;
const security = /security|auth(?!or(?:s|\.))|secrets?|credentials?|password|passkey|permissions?|access[-_]?control|login|log[-_]in|sign[-_]?in|csrf|cors|crypto|encrypt|private[-_]?key|api[-_]?key|(^|[./_-])(?:roles?|rbac|otp|mfa|jwt|tokens?(?!\.css$)|ssh|tls|certs?|pem|key|env)(?:[./_-]|$)/;
const identityData = /session|(^|\/)(?:data|fixtures?)\/.*(?:user|identity|account|company|companies|sensitive)/;
const money = /money|monetary|currency|decimal|centavos?|amount|principal|interest|balance|transaction|refund|(^|[./_-])(?:brl|cents?|fines?|fees?|totals?|quotes?|limits?|multas?|juros)(?:[./_-]|$)/;
const payments = /approv|registry|calendar|cut[-_]?off|business[-_]?day|time[-_]?zone|sao[-_]?paulo|payment|pagamento|boleto|idempoten|ledger|reconcil|transfer|batch|execut|settle|schedul|roll[-_]?back|reversal|rejection|refusal|retry|retries|timeout|dispatch|beneficiary|barcode|feature[-_]?flag|(^|[./_-])(?:rails?|pay|paid|payees?|payouts?|pix|bills?|billing|utility|holds?|flags?|audit|dda)(?:[./_-]|$)/;
const database = /(^|\/)(?:payables\/.*\.pyi?$|migrations?(?:\/|$))|(^|[./_-])(?:sql|db|schema|seed|history|conftest)(?:[./_-]|$)|(^|\/)test_app\.py$/;
const editorial = /\.(?:md|rst|markdown)$|(^|\/)(?:docs\/.*\.txt|(?:license|changelog)(?:\.txt)?)$/;
const testFile = /(^|\/)(?:__tests__|tests?|specs?)\/|(^|\/)test_|[._-](?:test|spec)\./;
const dataFile = /(^|\/)(?:data|fixtures?)\/|\.(?:csv|tsv|jsonl?|parquet|xlsx?)$/;
const uiFile = /(^|\/)(?:frontend|web|ui|templates|static|components)\/|\.(?:html|css|jsx|tsx|vue|svelte)$/;

export function classify(changes, { labels = [], audit = false, unresolved = false } = {}) {
  if (!Array.isArray(changes) || !changes.length) throw new Error('Empty change manifest');
  const reasons = new Set();
  let total = 0, implementation = 0, files = 0;
  let docsOnly = true, data = false, ui = false, backend = false;
  for (const change of changes) {
    validate(change);
    if (change.binary) reasons.add('risk:binary');
    total += change.lines;
    if (!Number.isSafeInteger(total)) throw new Error('Invalid total line count');
    const lower = change.path.toLowerCase();
    if (governance.test(lower) || dependencies.test(lower)) reasons.add('risk:governance');
    // Split camel-case UI names such as OTPInput and PayNow before matching whole terms.
    const path = change.path.replace(/(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])/g, '_').toLowerCase();
    if (security.test(path)) reasons.add('risk:security');
    if (editorial.test(path)) continue;
    docsOnly = false;
    if (identityData.test(path)) reasons.add('risk:security');
    if (database.test(path) || money.test(path) || payments.test(path)) reasons.add('risk:financial');
    data ||= dataFile.test(path);
    if (testFile.test(path)) continue;
    implementation += change.lines;
    files++;
    ui ||= uiFile.test(path);
    backend ||= /(^|\/)(?:backend|api|server)\/|\.(?:py|go|rs|java)$/.test(path);
  }

  const crossComponent = ui && (backend || data);
  let risk = reasons.size ? 'R3' : docsOnly ? 'R0' : 'R1';
  if (risk !== 'R3') {
    if (data) reasons.add('risk:data');
    if (crossComponent) reasons.add('risk:cross_component');
    if (implementation >= 800 || files >= 11) reasons.add('risk:broad_change');
    if (reasons.size) risk = 'R2';
    else reasons.add(docsOnly ? 'risk:editorial_only' : 'risk:functional_change');
  }
  const floor = risk;
  for (const label of labels) {
    const override = /^risk-override:(R[0-3])$/i.exec(label)?.[1].toUpperCase();
    if (override > risk) risk = override;
  }
  if (risk !== floor) reasons.add(`risk:override_${risk}`);

  let complexity;
  if (risk === 'R3' || crossComponent || implementation >= 1000) {
    complexity = 'complex';
    reasons.add(risk === 'R3' ? 'complexity:human_review' : crossComponent ? 'complexity:cross_component' : 'complexity:large_implementation');
  } else if (risk === 'R2' || audit || unresolved) {
    complexity = 'standard';
    if (risk === 'R2') reasons.add('complexity:r2_floor');
    if (audit) reasons.add('complexity:audit_mode');
    if (unresolved) reasons.add('complexity:prior_open_findings');
  } else if (total < 400 && implementation < 150 && files <= 4) {
    complexity = 'trivial';
    reasons.add('complexity:small_change');
  } else {
    complexity = 'fast-standard';
    reasons.add('complexity:medium_change');
  }
  return { risk, complexity, reasons: [...reasons] };
}

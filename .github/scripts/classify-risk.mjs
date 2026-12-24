import { isUtf8 } from 'node:buffer';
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
  // One ordered stream: NUL-delimited numstat, an empty record, then matching patches.
  // No rename detection: a deletion can carry a human-review floor of its own.
  const output = execFileSync('git', [
    'diff', '--no-renames', '--numstat', '-z', '--patch', '--full-index', '--unified=0', '--no-color',
    '--no-ext-diff', '--no-textconv', '--ignore-submodules=none', `${base}...${head}`, '--',
  ], { maxBuffer: 32 * 1024 * 1024 });
  const end = output.indexOf('\0\0');
  if (end <= 0 || output.indexOf(0, end + 2) !== -1) throw new Error('Empty or incomplete change manifest');
  const records = new TextDecoder('utf-8', { fatal: true }).decode(output.subarray(0, end)).split('\0');
  let offset = end + 2;
  return records.map((record, index) => {
    const match = /^(?:(\d+)\t(\d+)|-\t-)\t([^\t]+)$/.exec(record);
    if (!match) throw new Error('Invalid Git numstat record');
    const [, added, removed, path] = match;
    // Paths must be valid UTF-8. Undecodable payloads block review like binary files,
    // without losing the other entries in the manifest.
    const next = output.indexOf('\ndiff --git ', offset);
    if ((next < 0) !== (index === records.length - 1) ||
        output.toString('ascii', offset, offset + 11) !== 'diff --git ') throw new Error('Incomplete Git patch manifest');
    const bytes = output.subarray(offset, next < 0 ? output.length : next + 1);
    offset = next + 1;
    const change = added === undefined || !isUtf8(bytes)
      ? { path, lines: 0, binary: true }
      : { path, lines: Number(added) + Number(removed) };
    validate(change);
    if (change.binary) return change;

    const patch = bytes.toString('utf8');
    const start = patch.indexOf('\n@@ ');
    const content = [];
    let additions = 0;
    let copyOnly = template.test(path) && change.lines > 0;
    // Keep hunk boundaries: a markup deletion elsewhere is not a text replacement.
    if (start !== -1) {
      for (const hunk of patch.slice(start).split('\n@@ ').slice(1)) {
        const before = [], after = [];
        for (const [, sign, line] of hunk.matchAll(/\n([+-])([^\n]*)/g)) {
          (sign === '+' ? after : before).push(line);
          content.push(line);
        }
        additions += after.length;
        if (before.some(line => /\bcompany_id\b/i.test(line))) change.tenantRisk = true;
        copyOnly &&= before.length === after.length && before.every((line, i) => {
          const tag = visibleText.exec(line);
          return tag && tag[1] === visibleText.exec(after[i])?.[1];
        });
      }
    }
    if (copyOnly) change.copyOnly = true;
    if (additions !== Number(added) || content.length !== change.lines) throw new Error('Incomplete Git patch');
    change.content = content.join('\n');
    // A hunk can change just a value, a branch body or a continuation of a sensitive
    // statement. Classify both complete revisions from Git, not the checkout.
    // Additions/deletions already have their entire contents in the patch.
    const blobs = /^index ([a-f0-9]{40})\.\.([a-f0-9]{40})/m.exec(patch);
    if (blobs && !blobs.slice(1).includes('0'.repeat(40)) && /\.(?:pyi?|sql|[cm]?[jt]sx?|vue|svelte)$/i.test(path)) {
      const sources = blobs.slice(1).map(id =>
        execFileSync('git', ['cat-file', 'blob', id], { maxBuffer: 32 * 1024 * 1024 }));
      if (!sources.every(isUtf8)) return { path, lines: 0, binary: true };
      change.sources = sources.map(source => source.toString('utf8'));
    }
    return change;
  });
}

const instructions = /(^|\/)(?:\.omp|\.claude|\.cursor|\.agents|\.github\/(?:instructions|agents|prompts)|codeowners|agents\.md|claude\.md|copilot-instructions\.md)(?:\/|$)/;
const governance = /(^|\/)(?:\.github|\.githooks|\.gitmodules|\.gitattributes|\.gitignore|scripts?|agents|governance|polic(?:y|ies)|rules|dockerfile|(?:docker-)?compose|makefile|ci|deploy|config)(?:[./_-]|$)|head[-_]?gate|risk[-_]?(?:config|policy)|\.(?:ya?ml|toml|ini|cfg|sh)$/;
const dependencies = /(^|\/)(?:requirements[^/]*\.(?:txt|in)|constraints[^/]*\.txt|pyproject\.toml|setup\.(?:py|cfg)|pipfile|package\.json|(?:package-lock|npm-shrinkwrap)\.json|pnpm-lock\.yaml|go\.(?:mod|sum)|cargo\.toml|gemfile|composer\.json|\.npmrc|dependencies)(?:$|[./])|\.lock(?:b|\.|$)|[-_]lock\./;
const lockFile = /(?:\.lockb?|[-_]lock\.(?:yaml|json)|npm-shrinkwrap\.json|go\.sum)$/;
const security = /security|auth(?!or(?:s|\.))|secrets?|credentials?|password|passkey|permissions?|access[-_]?control|login|log[-_]in|sign[-_]?in|csrf|cors|crypto|encrypt|private[-_]?key|api[-_]?key|tenant|company|session|before_request|(^|[./_-])(?:roles?|rbac|otp|mfa|jwt|tokens?(?!\.css$)|ssh|tls|certs?|pem|key|env)(?:[./_-]|$)/;
const identityData = /(^|\/)(?:data|fixtures?)\/.*(?:user|identity|account|company|companies|sensitive)/;
const money = /money|monetary|currency|decimal|centavos?|amount|principal|interest|balance|transaction|refund|(^|[./_-])(?:brl|cents?|fines?|fees?|totals?|quotes?|multas?|juros|valor|price)(?:[./_-]|$)/;
const payments = /approv|registry|calendar|cut[-_]?off|business[-_]?day|time[-_]?zone|sao[-_]?paulo|payment|pagamento|boleto|idempoten|ledger|reconcil|transfer|batch|settle|schedul|roll[-_]?back|reversal|rejection|refusal|retry|retries|timeout|dispatch|beneficiary|barcode|feature[-_]?flag|(^|[./_-])(?:rails?|pay|paid|payees?|payouts?|pix|bills?|billing|utility|holds?|flags?|audit|dda)(?:[./_-]|$)/;
const critical = /(^|\/)(?:payables\/(?:app|__main__|__init__|dashboard|adapter|capture|decisions|drafts|eligibility|recovery|reservation|weekly)\.pyi?$|payables\/(?:templates|static)\/(?:capture|weekly)\.(?:html|js)$|migrations?(?:\/|$)|sql\/\d+|test_app\.py$)|execut|(^|[./_-])(?:db|schema|seed|history|conftest|limits?|integrity|invariants?|atomicity|constraints?|triggers?)(?:[./_-]|$)/;
const writes = /\b(?:insert\s+into|update\s+\w+|delete\s+from|merge\s+into|truncate|alter|drop|create\s+(?:table|index|view|function)|grant|revoke|upsert|commit|rollback|constraint|trigger|unique|integrity|invariants?|atomic|execute\s+procedure)\b|for\s+(?:no key )?update|on\s+conflict|foreign\s+key|pg_advisory|rowcount|\.(?:delete|save|flush|commit)\s*\(/i;
const editorial = /\.(?:md|rst|markdown)$|(^|\/)(?:docs\/.*\.txt|(?:copy|locales?|i18n)\/.*\.(?:txt|json|po)|(?:license|changelog)(?:\.txt)?)$/;
const testFile = /(^|\/)(?:__tests__|tests?|specs?)\/|(^|\/)test_|[._-](?:test|spec)\./;
const styles = /\.(?:css|scss|sass|less)$/;
const uiFile = /\.(?:html?|jsx|tsx|vue|svelte|jinja2?)$/;
const template = /\.(?:html?|jinja2?)$/i;
const visibleText = /^\s*(<(h[1-6]|p|span|strong|em|small|li|dt|dd|div|title)(?:\s+class="[\w -]+")?>)[^<>{}]+<\/\2>\s*$/i;
const dynamicUI = /[{}]|\b(?:fetch|axios|async|await|function|script|action|method|on\w+|javascript)\b|=>|<\/?(?:form|input|button|textarea|select|option)\b/i;
const tenantPredicate = /\bcompany_id\b\s*(?:[=<>!]|is\b|in\b)|[=<>!]\s*(?:\w+\.)?company_id\b/i;
const accessGuard = /(?:^|_)(?:owner|ownership|members?|membership|forbidden|unauthorized|denied|admin|current_user|user_id|401|403)(?:_|$)/;

// Recognize complete safe reads instead of enumerating unsafe SQL. Only a literal
// statement on one relation, filtered first by the company and bound to a company
// variable, qualifies. Prefixed or split strings, joins, disjunctions and other
// bindings don't match, so they keep both reviewers. So do new tables and views.
const column = String.raw`(?:\*|[\w.]+(?:::\w+)?(?:\s+as\s+\w+)?)`;
const columns = String.raw`(?<cols>${column}(?:\s*,\s*${column})*)`;
const company = String.raw`(?:\w+\.)?company_id\s*=\s*%(?:\(company(?:_id)?\))?s`;
const filter = String.raw`[\w.]+\s*(?:=|<>|!=|<=?|>=?|\bi?like\b|\bis\b)\s*(?:%s|%\(\w+\)s|true|false|null|not\s+null|\d+|'[^'"\n]*')`;
const ending = String.raw`(?:\s+order\s+by\s+[\w.]+(?:\s+(?:asc|desc))?(?:\s*,\s*[\w.]+(?:\s+(?:asc|desc))?)*)?(?:\s+limit\s+(?:\d+|%s))?\s*;?\s*`;
const scopedSql = String.raw`select\s+${columns}\s+from\s+(?:public\.)?\w+(?:\s+(?:as\s+)?\w+)?\s+where\s+(?:${company}|\(\s*${company}\s*\))(?:\s+and\s+${filter})*${ending}`;
const globalSql = String.raw`select\s+${columns}\s+from\s+(?:public\.)?(?:global_flags|provider_calendar)(?:\s+where\s+${filter}(?:\s+and\s+${filter})*)?${ending}`;
const binding = String.raw`(?:[(\[]\s*company(?:_id)?\s*(?:,\s*[\w.]+\s*)*,?\s*[)\]]|\{\s*["']company(?:_id)?["']\s*:\s*company(?:_id)?\s*(?:,\s*["']\w+["']\s*:\s*[\w.]+\s*)*,?\s*\})`;
const call = (sql, args) => new RegExp(String.raw`\.execute\(\s*(?<quote>"""|'''|"|')\s*${sql}\k<quote>\s*${args}\s*,?\s*\)`, 'gi');
const safeCalls = [call(scopedSql, String.raw`,\s*${binding}`), call(globalSql, String.raw`(?:,\s*[(\[][\w\s.,]*[)\]])?`)];
const safeSql = [scopedSql, globalSql].map(sql => new RegExp(String.raw`^\s*${sql}$`, 'i'));
const queryLeft = /\.\s*(?:execute\w*|query|raw|copy\w*)\s*\(|\bselect\b[\s\S]*?\bfrom\b|\bjoin\s+[\w.]+(?:\s+(?:as\s+)?\w+)?\s+(?:on|using)\b/i;
const imports = /^[ \t]*from[ \t]+[\w.]+[ \t]+import\b|\bfrom\s*['"][^'"\n]+['"]/gim;
// Static tags are not comparisons. Tags with expressions or handlers stay visible.
const staticTag = /<\/?[a-z][\w-]*(?:\s+(?!on)[\w:@-]+(?:=(?:"[^"{}]*"|'[^'{}]*'))?)*\s*\/?>/gi;
const literal = /"""[^{]*?"""|'''[^{]*?'''|"[^"{\n]*"|'[^'{\n]*'/g;
const operator = /[-+*/<>]|[!=]=|=\s*\d|(?<!\{)%(?!\})/;
const calculation = /\b(?:sum|avg|round|decimal|float|int|number|parse_?float|parse_?int|min|max|abs|pow|divmod)\s*\(/i;
const movement = /(?:^|_)(?:execute|execution|submit|send|process|initiate|perform|create|cancel)(?:_|$)/;

// A name anywhere in the file can feed a calculation on another line. A monetary
// value may be selected, copied under the same name or displayed, nothing else.
function financialLogic(content, terms) {
  if (/\b(?:sum|avg|round|decimal)\s*\(/i.test(content) || /(?:^|_)(?:refund|transaction)(?:_|$)/.test(terms)) return true;
  if (/(?:payment|pagamento|boleto|bill|payout)/.test(terms) && movement.test(terms)) return true;
  if (!money.test(terms)) return false;
  if (calculation.test(content) || operator.test(content.replace(literal, '""').replace(/[-=]>/g, ' '))) return true;
  for (const [, name, value] of words(content).matchAll(/\b(\w+)["'\]]*\s*(?::[^=\n]+)?=(?!=)\s*([^\n]*)/g)) {
    if (money.test(name) && !new RegExp(String.raw`^(?:\w+\.)+${name}\s*$`).test(value)) return true;
  }
  return false;
}

function sensitiveLogic(source, lower, reasons) {
  const isSql = lower.endsWith('.sql');
  let content = source;
  // Selected columns still count: a scoped read can expose a password hash.
  for (const safe of isSql ? safeSql : safeCalls) content = content.replace(safe, ' $<cols> ');
  if (isSql && content === source) reasons.add('risk:integrity');
  const terms = words(content).replace(/\bcompany_id\b/g, '').replace(/[^a-z0-9]+/g, '_');
  if (security.test(terms) || accessGuard.test(terms) || tenantPredicate.test(content) ||
      queryLeft.test(content.replace(imports, ' ')) ||
      (/\bcompany_id\b/i.test(source) && /\brequest\b|\broute\s*\(/i.test(source))) reasons.add('risk:security');
  // Domain nouns also occur in search results, labels and projections. Keep the
  // broader filename floors, but look for operations on those values in content.
  const operations = terms.replace(/(?:payments?|pagamentos?|boletos?|bills?)(?=_|$)/g, '');
  if (payments.test(operations) || financialLogic(content.replace(staticTag, ' '), terms)) reasons.add('risk:financial');
  if (writes.test(content)) reasons.add('risk:integrity');
}
const words = text => text.replace(/(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])/g, '_').toLowerCase();

function riskFor(change, lower, reasons) {
  if (change.binary) {
    reasons.add('risk:binary');
    return 'R3';
  }
  if (instructions.test(lower) || dependencies.test(lower) || (!editorial.test(lower) && governance.test(lower))) {
    reasons.add('risk:governance');
    return 'R3';
  }
  if (editorial.test(lower)) return 'R0';
  const path = words(change.path);
  if (security.test(path) || identityData.test(path)) reasons.add('risk:security');
  if (styles.test(lower)) return 'R1';
  if (critical.test(path) || money.test(path) || payments.test(path)) reasons.add('risk:financial');
  else if (change.copyOnly && template.test(lower) && !security.test(path) && !identityData.test(path) && !testFile.test(lower)) return 'R0';
  const content = change.content ?? '';
  if (change.tenantRisk) reasons.add('risk:security');
  for (const source of change.sources ?? [content]) sensitiveLogic(source, lower, reasons);
  if (testFile.test(lower)) return 'R2';
  return uiFile.test(lower) && !dynamicUI.test(content) ? 'R1' : 'R2';
}

export function classify(changes, { labels = [], audit = false, unresolved = false } = {}) {
  if (!Array.isArray(changes) || !changes.length) throw new Error('Empty change manifest');
  const reasons = new Set();
  let total = 0, implementation = 0, files = 0;
  let risk = 'R0';
  for (const change of changes) {
    validate(change);
    total += change.lines;
    if (!Number.isSafeInteger(total)) throw new Error('Invalid total line count');
    const lower = change.path.toLowerCase();
    const tier = riskFor(change, lower, reasons);
    if (tier > risk) risk = tier;
    if (tier === 'R0') continue;
    if (testFile.test(lower) || lockFile.test(lower)) continue;
    implementation += change.lines;
    files++;
  }
  if (reasons.size) risk = 'R3';
  else reasons.add({ R0: 'risk:editorial_only', R1: 'risk:presentation', R2: 'risk:application' }[risk]);
  const floor = risk;
  for (const label of labels) {
    const override = /^risk-override:(R[0-3])$/i.exec(label)?.[1].toUpperCase();
    if (override > risk) risk = override;
  }
  if (risk !== floor) reasons.add(`risk:override_${risk}`);

  const complexity = implementation >= 1000 || files >= 15 ? 'complex'
    : implementation >= 150 || files > 4 ? 'standard'
    : implementation >= 50 || files > 2 || total >= 400 ? 'fast-standard' : 'trivial';
  reasons.add(`complexity:${complexity}`);
  let route = complexity;
  if (risk === 'R3') route = 'complex';
  else if (risk === 'R2' && complexity === 'trivial') route = 'fast-standard';
  else if (risk < 'R2' && complexity !== 'trivial') route = 'fast-standard';
  if ((audit || unresolved) && route !== 'complex') route = 'standard';
  if (audit) reasons.add('route:audit_mode');
  if (unresolved) reasons.add('route:prior_open_findings');
  reasons.add(`route:${route}`);
  return { risk, complexity, route, reasons: [...reasons] };
}

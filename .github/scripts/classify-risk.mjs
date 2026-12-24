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
    // Keep hunk boundaries: an unrelated addition cannot supply a missing tenant filter
    // or turn a markup deletion elsewhere into a text replacement.
    if (start !== -1) {
      for (const hunk of patch.slice(start).split('\n@@ ').slice(1)) {
        const before = [], after = [];
        for (const [, sign, line] of hunk.matchAll(/\n([+-])([^\n]*)/g)) {
          (sign === '+' ? after : before).push(line);
          content.push(line);
        }
        additions += after.length;
        if (before.some(line => /\bcompany_id\b/i.test(line)) || unsafeRead(after.join('\n'))) change.tenantRisk = true;
        copyOnly &&= before.length === after.length && before.every((line, i) => {
          const tag = visibleText.exec(line);
          return tag && tag[1] === visibleText.exec(after[i])?.[1];
        });
      }
    }
    if (copyOnly) change.copyOnly = true;
    if (additions !== Number(added) || content.length !== change.lines) throw new Error('Incomplete Git patch');
    change.content = content.join('\n');
    // A hunk can change just a value or a continuation of an existing statement.
    // Inspect both Git objects, not the checkout. Additions/deletions already have
    // their entire contents in the patch.
    const blobs = /^index ([a-f0-9]{40})\.\.([a-f0-9]{40})/m.exec(patch);
    if (blobs && !blobs.slice(1).includes('0'.repeat(40)) && /\.(?:pyi?|sql|[cm]?[jt]sx?)$/i.test(path)) {
      for (const id of blobs.slice(1)) {
        const blob = execFileSync('git', ['cat-file', 'blob', id], { maxBuffer: 32 * 1024 * 1024 });
        if (!isUtf8(blob)) return { path, lines: 0, binary: true };
        const source = blob.toString('utf8');
        if (unsafeRead(source)) change.tenantRisk = true;
        if (writes.test(source)) change.writeRisk = true;
      }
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
// New tables and views are tenant-scoped unless explicitly known to be global.
const globalTable = /^(?:public\s*\.\s*)?(?:global_flags|provider_calendar)(?=\s|$|[')])/i;
const tenantPredicate = /\bcompany_id\b\s*(?:[=<>!]|is\b|in\b)|[=<>!]\s*(?:\w+\.)?company_id\b/i;
const boundCompany = /\bwhere\s+(\()?\s*(?:\w+\.)?company_id\s*=\s*%(?:\(company(?:_id)?\))?s\s*(\))?(?=\s*(?:$|["'`;]|(?:and|group by|order by|limit|offset|fetch)\b))/i;
const accessGuard = /(?:^|_)(?:owner|ownership|members?|membership|forbidden|unauthorized|access_denied|current_user|user_id|401|403)(?:_|$)/;
const movement = /(?:^|_)(?:execute|execution|submit|send|process|initiate|perform|create|cancel)(?:_|$)/;

function financialLogic(content, terms) {
  if (/\b(?:sum|avg|round|decimal)\s*\(/i.test(content) || /(?:^|_)(?:refund|transaction)(?:_|$)/.test(terms)) return true;
  if (/(?:payment|pagamento|boleto|bill|payout)/.test(terms) &&
      movement.test(terms.replace(/(?:^|_)execute_select_|(?:cursor|conn|connection|db)_execute_/g, '_'))) return true;
  if (!money.test(terms)) return false;
  // Check destinations too: the operands in total_centavos = units * count
  // need not be monetary. A projection alone is not a calculation.
  for (const line of words(content).split('\n')) {
    if (/^\s*(\w+)\s*=\s*(?:\w+\.)+\1\s*$/.test(line)) continue;
    if (/\b(?:float|int|number|parse_float|parse_int)\s*\(/.test(line) && money.test(line.replace(/\W+/g, '_'))) return true;
    for (const [, left, right] of line.matchAll(/\b(\w+)(?=\s*(?::\s*[\w.]+\s*)?(?:[+*/<>=-]|!=))|(?:[+*/<>-]|[!<>=]=)\s*(\w+)/g)) {
      if (money.test(left ?? right)) return true;
    }
  }
  return false;
}

// Only a positive, parameterized WHERE predicate proves scope for a simple read.
// Don't let a literal, comment, another query or a disjunction stand in for it.
function unsafeRead(content) {
  if (/^\s*(?:or\s+|set\s+\w+\s*=)/im.test(content)) return true;
  if (/\bcompany_id\b/i.test(content) && /\brequest\s*(?:\.|\[)/i.test(content)) return true;
  if (!/\b(?:select|from|join)\b/i.test(content)) return false;
  // Keep quote boundaries (including Python f/r prefixes). Ignore only the
  // module clause of imports, not a SQL expression later on the same line.
  const code = content.replace(/^[ \t]*from[ \t]+[\w.]+[ \t]+import\b/gim, '')
    .replace(/^([ \t]*(?:import|export)\b[^;\n]*?)\bfrom\s*['"][^'"\n]+['"]/gm, '$1')
    .replace(/\.(?:join|from|select)\s*\(/gi, '(');
  for (const sql of code.split(/;|(?=\bselect\b)/i)) {
    const source = /\b(from|join)\b\s*/i.exec(sql);
    if (!source) {
      if (/^select\b/i.test(sql)) return true;
      continue;
    }
    const tail = sql.slice(source.index + source[0].length);
    const where = tail.search(/\bwhere\b/i);
    const relations = where < 0 ? tail : tail.slice(0, where);
    if (!/^select\b/i.test(sql) || /^join$/i.test(source[1]) || /\b(?:join|from)\b|,/i.test(relations)) return true;
    if (globalTable.test(tail)) continue;
    if (where < 0 || /\b(?:or|not|case|union)\b|--|\/\*|[{}]/i.test(sql)) return true;
    const bound = boundCompany.exec(tail.slice(where));
    if (!bound || bound.index !== 0 || Boolean(bound[1]) !== Boolean(bound[2])) return true;
  }
  return false;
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
  const terms = words(content).replace(/%\((?:company|company_id)\)s|\bcompany_id\b/g, '').replace(/[^a-z0-9]+/g, '_');
  if (security.test(terms) || accessGuard.test(terms) || change.tenantRisk || unsafeRead(content) ||
      /\bor\s+(?:true\b|1\s*=\s*1\b)/i.test(content) ||
      (tenantPredicate.test(content) && !boundCompany.test(content))) reasons.add('risk:security');
  // Domain nouns also occur in search results, labels and projections. Keep the
  // broader filename floors, but look for operations on those values in content.
  const operations = terms.replace(/(?:payments?|pagamentos?|boletos?|bills?|from_(?:public_)?(?:global_flags|provider_calendar))(?=_|$)/g, '');
  if (payments.test(operations) || financialLogic(content, terms)) reasons.add('risk:financial');
  if (change.writeRisk || writes.test(content) || (lower.endsWith('.sql') && (!content.trim() ||
      /\b(?:insert|update|delete|merge|create|replace|copy|call|execute)\b/i.test(content)))) reasons.add('risk:integrity');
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

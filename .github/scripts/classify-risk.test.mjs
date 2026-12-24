import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, renameSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';
import { changedFiles, classify } from './classify-risk.mjs';

const file = (path, lines = 1) => ({ path, lines });

function check(changes, risk, complexity, route, options) {
  const result = classify(changes, options);
  assert.deepEqual([result.risk, result.complexity, result.route], [risk, complexity, route], JSON.stringify(changes));
  assert.ok(result.reasons.some(reason => reason.startsWith('risk:')));
  assert.ok(result.reasons.some(reason => reason.startsWith('complexity:')));
}

test('prose is editorial even when discussing security, money or governance', () => {
  check(['README.md', 'docs/payment-rails.md', 'docs/SECURITY.md', 'docs/HeadGate.md', 'docs/governance.md',
    '.github/notes.md', 'artifacts/current-mvp/prd.md', 'policy.md', 'locales/en.json'].map(path =>
    ({ ...file(path), content: 'Update the payment approval and authorization rules' })), 'R0', 'trivial', 'trivial');
});

test('presentation stays distinct from application code, data, queries and tests', () => {
  check([file('payables/static/tokens.css'), file('payables/templates/workspace.html')], 'R1', 'trivial', 'trivial');
  check([file('payables/static/approvals.css'), file('ui/Button.tsx')], 'R1', 'trivial', 'trivial');
  for (const path of ['payables/search.py', 'payables/lib/new.py', 'tests/test_layout.py', 'src/button.test.js',
    'data/requests.csv', 'tests/fixtures/example.json', 'web/search.js', 'queries/dashboard.py', 'tests/test_dashboard_layout.py']) {
    check([file(path)], 'R2', 'trivial', 'fast-standard');
  }
  for (const path of ['queries/search.sql', 'sql/search.sql', 'payables/search.py']) {
    const sql = 'SELECT name FROM products WHERE company_id = %s ORDER BY name LIMIT 10';
    check([{ ...file(path), content: path.endsWith('.py') ? `cursor.execute("${sql}", (company_id,))` : sql }], 'R2', 'trivial', 'fast-standard');
  }
  for (const content of ['import { render } from "./layout.js"', 'export { render } from "./layout.js"']) {
    check([{ ...file('web/search.js'), content }], 'R2', 'trivial', 'fast-standard');
  }
  check([file('web/index.html'), file('api/search.js')], 'R2', 'trivial', 'fast-standard');
  check([file('web/index.html'), file('data/requests.csv')], 'R2', 'trivial', 'fast-standard');
});

const execute = (sql, args = ', (company_id,)') => `cursor.execute("${sql}"${args})`;
const bound = execute('SELECT email FROM users WHERE company_id = %s');

test('ordinary tenant reads and domain vocabulary are application logic, not money movement', () => {
  for (const content of [
    execute('SELECT payment_id, balance_centavos FROM public.payments WHERE company_id = %s'),
    execute('SELECT u.email FROM users u WHERE u.company_id = %(company)s ORDER BY email', ', {"company": company_id}'),
    execute('SELECT email FROM users WHERE (company_id = %s)'),
    execute('SELECT invoice_id, total_centavos FROM invoices WHERE company_id = %s'),
    execute('SELECT boleto FROM bills WHERE company_id = %s AND active = true'),
    execute('SELECT name FROM new_catalog WHERE company_id = %s AND id = %s', ', (company_id, key)'),
    execute('SELECT amount_centavos FROM payments WHERE company_id = %s'),
    execute('SELECT * FROM public.global_flags', ''),
    execute('SELECT * FROM provider_calendar', ''),
    `${bound}\nif not rows or stale:\n    return {"rows": []}`,
    'raise ValueError("x") from exc',
    'from layout import render',
    'return [payment for payment in payments if payment.visible]',
    'return boleto.label, payment.balance',
    'total_centavos = row.total_centavos',
    'label = "Fees"',
  ]) check([{ ...file('payables/search.py'), content }], 'R2', 'trivial', 'fast-standard');
});

test('scope bypasses, execution, secrets, financial computations and writes require human review', () => {
  for (const content of [
    'SELECT email FROM users', 'SELECT company_id, email FROM users',
    'SELECT * FROM payment_overview',
    'SELECT * FROM public.registry_reversals',
    'SELECT * FROM mock_payment_updates',
    'SELECT name FROM new_catalog',
    'SELECT * FROM history.provider_calendar',
    'SELECT * FROM history.global_flags',
    'SELECT * FROM global_flags g JOIN new_catalog c ON c.id = g.id',
    'SELECT * FROM provider_calendar p, new_catalog c WHERE p.id = c.id',
    'UPDATE public.global_flags SET enabled = true',
    'DELETE FROM provider_calendar',
    'SELECT email FROM users WHERE company_id = company_id',
    'SELECT email FROM users WHERE company_id = %s OR TRUE',
    'SELECT email FROM users WHERE NOT (company_id = %s)',
    'SELECT email FROM users WHERE (company_id = %s) IS FALSE',
    'SELECT email FROM users -- WHERE company_id = %s',
    'SELECT email FROM users WHERE email = \'WHERE company_id = %s\'',
    'SELECT email FROM users; SELECT name FROM companies WHERE company_id = %s',
    'SELECT password_hash FROM users WHERE company_id = %s',
    'SELECT SUM(total_centavos) FROM invoices WHERE company_id = %s',
    'net = amount_centavos - fee_centavos', 'execute_payment(request)',
    'UPDATE payments SET status = %s WHERE company_id = %s',
    'cursor.execute("SELECT email FROM users WHERE (company_id = %s)" " IS FALSE", (company_id,))',
    execute('SELECT email FROM users WHERE company_id = %s OR active'),
    execute('SELECT email FROM users WHERE company_id = %s', ', (org_id,)'),
    execute('SELECT email FROM users WHERE company_id = %s', ''),
    execute('SELECT password_hash FROM users WHERE company_id = %s'),
    `company_id = org_id\n${bound}`,
    `@app.route("/<company_id>")\ndef show(company_id):\n    ${bound}`,
    'cursor.execute(query)',
  ]) check([{ ...file('payables/search.py'), content }], 'R3', 'trivial', 'complex');
});

test('monetary destinations, comparisons and numeric conversions require dual review', () => {
  for (const content of [
    'total_centavos = unit_cost * quantity', 'fees = rate * quantity',
    'value = float(total_centavos)', 'value = int(amount_centavos)',
    'if threshold < amount_centavos:',
    'net = row["amount_centavos"] - row["fee_centavos"]', 'charge = rate * row.total_centavos',
    'if limit < row.total_centavos:', 'row["total_centavos"] = unit_cost * quantity',
    'def scale(amount_centavos, factor):\n    return (amount_centavos\n            * factor)',
    'value = float(\n    total_centavos\n)', 'total_centavos = compute(units)', 'label = f"{amount_centavos * 2}"',
    ...['<', '<=', '>', '>=', '==', '!='].map(op => `if amount_centavos ${op} limit_centavos:`),
  ]) check([{ ...file('payables/calc.py'), content }], 'R3', 'trivial', 'complex');
});

test('sensitive paths, loaded instructions and executable governance require both reviewers even when tiny', () => {
  for (const path of [
    'payables/app.py', 'payables/__main__.py', 'payables/seed.py', 'payables/db.py', 'payables/history.py',
    'payables/weekly.py', 'payables/decisions.py', 'payables/adapter.py', 'payables/reservation.py',
    'payables/recovery.py', 'payables/drafts.py', 'payables/dashboard.py', 'payables/eligibility.py', 'payables/capture.py',
    'sql/001_workspace.sql', 'custom/view.sql', 'migrations/001.py', 'fixtures/provider_calendar.csv',
    'fixtures/rejections.csv', 'fixtures/users.csv', 'tests/test_history.py', 'tests/test_seed.py', 'tests/test_schema.py',
    'tests/conftest.py', 'tests/test_auth.py', 'tests/test_fees.py', 'tests/fixtures/bills.csv', 'tests/test_invariants.py',
    'src/BRLFormatter.ts', 'lib/centavos.js', 'lib/fine.js', 'lib/interest.ts', 'lib/amount.js',
    'providers/registry.ts', 'lib/cut-off.js', 'lib/rails.ts', 'lib/idempotency.js', 'lib/ledger.js',
    'lib/reconciliation.ts', 'lib/transfer.js', 'lib/runBatch.js', 'lib/limits.ts', 'lib/scheduling.js',
    'lib/rollback.js', 'config/feature_flags.yaml', 'src/execute.ts', 'tests/test_utility_bill.py',
    'payables/templates/login.html', 'web/ApprovalDialog.jsx', 'web/OTPInput.tsx', 'web/PaymentForm.tsx',
    'web/PayNow.vue', 'web/BoletoUpload.vue', 'web/PixForm.tsx', 'src/auth/tokens.css', '.env.local',
    'auth/session.js', 'secrets.yaml', '.github/workflows/check.yml', '.github/workflows/application-ci.yml',
    '.omp/AGENTS.md', '.omp/rules/payables-invariants.md', '.headgate.yml', 'scripts/verify.sh', 'pyproject.toml', 'uv.lock',
    'requirements-dev.txt', 'package-lock.json', 'package.json', 'pnpm-lock.yaml', 'docs/CODEOWNERS',
    'AGENTS.md', '.github/copilot-instructions.md', 'payables/tenant.py', 'src/csrf.js', '.github/scripts/headgate.mjs',
  ]) {
    check([file('README.md'), file(path, 0)], 'R3', 'trivial', 'complex', { labels: ['risk-override:R0'] });
  }
});

test('implementation thresholds, not risk, determine complexity', () => {
  for (const [lines, complexity] of [
    [49, 'trivial'], [50, 'fast-standard'], [149, 'fast-standard'], [150, 'standard'], [999, 'standard'], [1000, 'complex'],
  ]) {
    check([file('ui/styles.css', lines)], 'R1', complexity, complexity === 'trivial' ? 'trivial' : 'fast-standard');
    check([file('src/search.js', lines)], 'R2', complexity, complexity === 'trivial' ? 'fast-standard' : complexity);
    check([file('lib/ledger.py', lines)], 'R3', complexity, 'complex');
  }
  for (const [files, complexity] of [
    [2, 'trivial'], [3, 'fast-standard'], [4, 'fast-standard'], [5, 'standard'], [14, 'standard'], [15, 'complex'],
  ]) check(Array.from({ length: files }, (_, i) => file(`src/color${i}.js`)), 'R2', complexity,
    complexity === 'trivial' ? 'fast-standard' : complexity);
  check([file('README.md', 399)], 'R0', 'trivial', 'trivial');
  check([file('README.md', 400)], 'R0', 'fast-standard', 'fast-standard');
  check([file('README.md', 1000), file('tests/test_layout.py', 1000)], 'R2', 'fast-standard', 'fast-standard');
  check([file('uv.lock', 2000), file('tests/test_ledger.py', 1000)], 'R3', 'fast-standard', 'complex');
});

test('audit, findings and overrides raise review floors, never measured complexity', () => {
  const docs = [file('README.md')];
  check(docs, 'R0', 'trivial', 'standard', { audit: true });
  check(docs, 'R0', 'trivial', 'standard', { unresolved: true });
  check(docs, 'R1', 'trivial', 'trivial', { labels: ['risk-override:R1', 'risk-override:R30'] });
  check(docs, 'R2', 'trivial', 'fast-standard', { labels: ['risk-override:R2', 'risk-override:R0'] });
  check(docs, 'R3', 'trivial', 'complex', { labels: ['risk-override:R1', 'risk-override:R3', 'risk-override:R2'] });
  check([file('data/requests.csv')], 'R2', 'trivial', 'fast-standard', { labels: ['risk-override:R1'] });
  check([file('src/payment.js')], 'R3', 'trivial', 'complex', { audit: true, unresolved: true });
});

test('invalid manifests and non-SHA revisions fail closed', () => {
  assert.throws(() => classify([]), /manifest/);
  for (const path of ['', '/etc/file', '../x', 'dir//x', './x', 'a\nb', 'a\tb', 'a\0b', 'a\\b', 'a\u202eb']) {
    assert.throws(() => classify([file(path)]), /path/);
  }
  for (const count of [-1, 0.5, NaN, '0', Number.MAX_SAFE_INTEGER + 1]) {
    assert.throws(() => classify([file('x', count)]), /line count/);
  }
  const sha = 'a'.repeat(40);
  for (const value of ['HEAD', '--all', sha.slice(1), sha + '0', sha + '\n', 'z'.repeat(40)]) {
    assert.throws(() => changedFiles(value, sha), /SHA/);
    assert.throws(() => changedFiles(sha, value), /SHA/);
  }
});

function repository(t) {
  const cwd = process.cwd();
  const dir = mkdtempSync(join(tmpdir(), 'clara-risk-'));
  t.after(() => {
    process.chdir(cwd);
    rmSync(dir, { recursive: true, force: true });
  });
  process.chdir(dir);
  const env = { PATH: process.env.PATH, HOME: dir, GIT_CONFIG_NOSYSTEM: '1' };
  const git = (...args) => execFileSync('git', args, { encoding: 'utf8', env }).trim();
  git('init', '--quiet');
  return function snapshot(parent) {
    git('add', '--all');
    return git('-c', 'user.name=Test', '-c', 'user.email=test@example.invalid',
      'commit-tree', git('write-tree'), '-m', 'snapshot', ...(parent ? ['-p', parent] : []));
  };
}

test('Git distinguishes new scoped reads from removing or replacing their filter', t => {
  const snapshot = repository(t);
  writeFileSync('README.md', 'base');
  const base = snapshot();
  const query = 'SELECT payment_id FROM public.payments\nWHERE company_id = %s\n';
  writeFileSync('search.sql', query);
  const scoped = snapshot(base);
  check(changedFiles(base, scoped), 'R2', 'trivial', 'fast-standard');
  for (const replacement of ['', 'WHERE company_id = %(company)s\n', 'WHERE active = true\n']) {
    writeFileSync('search.sql', query.replace('WHERE company_id = %s\n', replacement));
    check(changedFiles(scoped, snapshot(scoped)), 'R3', 'trivial', 'complex');
  }
});

test('prefixed SQL and partial reads require dual review directly and through Git', t => {
  const snapshot = repository(t);
  const path = 'payables/search.py';
  mkdirSync('payables');
  for (const [fragment, before = '', after = '', original = ''] of [
    ['cursor.execute(f"SELECT email FROM users")'],
    ['cursor.execute(r"SELECT email FROM users")'],
    ['cursor.execute(f"""SELECT email FROM users""")'],
    ['cursor.execute(f"SELECT * FROM payment_overview")'],
    ['LEFT OUTER JOIN users u ON u.id = p.owner_id', 'cursor.execute("""SELECT p.id FROM products p\n',
      'WHERE p.company_id = %s""", (company_id,))'],
    ['u.email FROM users u', 'cursor.execute("""SELECT\n', 'ORDER BY 1""")', '1\n'],
  ]) {
    // Git always supplies complete revisions, so only whole calls are tested directly.
    if (fragment.startsWith('cursor')) check([{ ...file(path), content: fragment }], 'R3', 'trivial', 'complex');
    writeFileSync(path, before + original + after);
    const base = snapshot();
    writeFileSync(path, `${before}${fragment}\n${after}`);
    check(changedFiles(base, snapshot(base)), 'R3', 'trivial', 'complex');
  }
});

test('Git catches isolated changes to SQL predicates, writes, bindings and access guards', t => {
  const snapshot = repository(t);
  mkdirSync('payables');
  const path = 'payables/search.py';
  const read = 'cursor.execute("""SELECT email FROM users\nWHERE company_id = %s\nORDER BY email""",\n(company_id,))';
  const update = 'cursor.execute("""UPDATE products\nSET active =\n    true\nWHERE id = %s""", (key,))';
  const handler = 'def show():\n    return record.name';
  for (const [before, after] of [
    [read, read.replace('ORDER BY', 'OR active\nORDER BY')],
    [update, update.replace('SET active', 'SET visible')],
    [update, update.replace('true', 'false')],
    [read, read.replace('(company_id,)', '(request.args["id"],)')],
    ['', 'cursor.execute("SELECT email FROM users WHERE company_id = %s", (request.args["company_id"],))'],
    [handler.replace('return', 'if record.owner_id != g.user.id:\n        abort(403)\n    return'), handler],
    [handler.replace('return', 'if not live_membership(g.user.id):\n        return None\n    return'), handler],
    ['if blocked:\n    abort(403)', 'if blocked:\n    pass'],
    ['if record.owner_id != g.user.id:\n    return None\nreturn record.name',
      'if record.owner_id != g.user.id:\n    pass\nreturn record.name'],
    [read.replace('(company_id,)', '(g.org_id,)'), read.replace('(company_id,)', '(org_id,)')],
    ['total_centavos = (\n    unit_cost\n    * quantity\n)', 'total_centavos = (\n    unit_cost\n    * (quantity + 1)\n)'],
  ]) {
    writeFileSync(path, before);
    const base = snapshot();
    writeFileSync(path, after);
    check(changedFiles(base, snapshot(base)), 'R3', 'trivial', 'complex');
  }
});

test('Git keeps ordinary edits around a scoped read at R2', t => {
  const snapshot = repository(t);
  mkdirSync('payables');
  const path = 'payables/search.py';
  const source = `${bound}\nif not rows:\n    raise ValueError("x") from exc\nreturn {"rows": cursor.fetchall()}\n`;
  writeFileSync(path, source);
  const base = snapshot();
  writeFileSync(path, source.replace('"rows"', '"results"'));
  check(changedFiles(base, snapshot(base)), 'R2', 'trivial', 'fast-standard');
});

test('Git distinguishes visible template copy from markup, controls and executable changes', t => {
  const snapshot = repository(t);
  const path = 'payables/templates/workspace.html';
  mkdirSync('payables/templates', { recursive: true });
  writeFileSync(path, '<h1>Payments</h1>\n');
  const base = snapshot();
  function replace(line) {
    writeFileSync(path, `${line}\n`);
    return changedFiles(base, snapshot(base));
  }
  check(replace('<h1>Review boletos</h1>'), 'R0', 'trivial', 'trivial');
  check(replace('<h1>Choose from available layouts</h1>'), 'R0', 'trivial', 'trivial');
  check(replace('<h1 class="title">Payments</h1>'), 'R1', 'trivial', 'trivial');
  check(replace('<h1>Payments</h1>\n<th class="num">Total</th>'), 'R1', 'trivial', 'trivial');
  for (const line of ['<h1>{{ title }}</h1>', '<button>Payments</button>', '<script>render()</script>']) {
    check(replace(line), 'R2', 'trivial', 'fast-standard');
  }
  check(replace('<input name="csrf_token">'), 'R3', 'trivial', 'complex');
  check(replace('<p>{{ amount_centavos - fee_centavos }}</p>'), 'R3', 'trivial', 'complex');
});

test('real Git diff retains deleted critical paths and spaced names', t => {
  const snapshot = repository(t);
  writeFileSync('payments.js', 'one\ntwo\n');
  const base = snapshot();
  assert.throws(() => changedFiles(base, base), /manifest/);
  renameSync('payments.js', 'plain text.md');
  const head = snapshot(base);
  const changes = changedFiles(base, head);
  assert.deepEqual(changes, ['payments.js', 'plain text.md'].map(path => ({ ...file(path, 2), content: 'one\ntwo' })));
  check(changes, 'R3', 'trivial', 'complex');
  writeFileSync('line\nbreak.md', 'x');
  assert.throws(() => changedFiles(base, snapshot(head)), /path/);
});

test('Git binary markers require human review in mixed changes and on both sides of a rename', t => {
  const snapshot = repository(t);
  mkdirSync('payables/static', { recursive: true });
  const css = 'payables/static/layout.css';
  const js = 'payables/static/layout.js';
  writeFileSync(css, 'body { margin: 0; }\n');
  const base = snapshot();
  writeFileSync(css, 'body { margin: 1px; }\n');
  writeFileSync(js, '/*\0*/\ndocument.body.hidden = true;\n');
  const head = snapshot(base);
  const changes = changedFiles(base, head);
  const binary = { path: js, lines: 0, binary: true };
  assert.deepEqual(changes, [{ ...file(css, 2), content: 'body { margin: 0; }\nbody { margin: 1px; }' }, binary]);
  check(changes, 'R3', 'trivial', 'complex', { labels: ['risk-override:R1'] });

  renameSync(js, 'notes.md');
  const renamed = changedFiles(head, snapshot(head));
  assert.deepEqual(renamed, [{ ...binary, path: 'notes.md' }, binary]);
  for (const change of renamed) check([change], 'R3', 'trivial', 'complex');
});

test('Git marks only the undecodable CSV as binary on modification and deletion', t => {
  const snapshot = repository(t);
  const path = 'legacy.csv';
  writeFileSync(path, 'preço\n', 'latin1');
  const base = snapshot();
  writeFileSync('notes.md', 'ordinary');
  writeFileSync(path, 'preços\n', 'latin1');
  const modified = snapshot(base);
  rmSync(path);
  for (const head of [modified, snapshot(base)]) {
    const changes = changedFiles(base, head);
    assert.deepEqual(changes, [{ path, lines: 0, binary: true }, { ...file('notes.md'), content: 'ordinary' }]);
    check(changes, 'R3', 'trivial', 'complex');
  }
});

test('Git evidence includes both signs, not context, hunk headings or file headers', t => {
  const snapshot = repository(t);
  const snippets = {
    'search.py': '    WHERE company_id = current_company',
    'result.sql': 'DELETE FROM products WHERE obsolete',
    'detail.html': '<input name="csrf_token">',
    'display.js': 'const value = principal + feeCentavos;',
    'test_example.py': 'assert result.idempotency_key == original',
    'filter.py': 'return row.tenantId == requested',
  };
  for (const [path, line] of Object.entries(snippets)) writeFileSync(path, line);
  writeFileSync('other.py', 'def payment():\n    return 1\n');
  const base = snapshot();
  for (const path of Object.keys(snippets)) writeFileSync(path, 'plain');
  writeFileSync('other.py', 'def payment():\n    return 2\n');
  const middle = snapshot(base);
  for (const [path, line] of Object.entries(snippets)) writeFileSync(path, line);
  const head = snapshot(middle);
  for (const change of [...changedFiles(base, middle), ...changedFiles(middle, head)]) {
    if (change.path === 'other.py') check([change], 'R2', 'trivial', 'fast-standard');
    else check([change], 'R3', 'trivial', 'complex');
  }
});

test('hosted application CI requires dual review even with read-only permissions', t => {
  const snapshot = repository(t);
  const path = '.github/workflows/application-ci.yml';
  mkdirSync('.github/workflows', { recursive: true });
  const base = snapshot();
  const workflow = `on: [pull_request]
permissions:
  contents: read
jobs:
  checks:
    runs-on: ubuntu-latest
    steps:
      - name: Verify
        run: |
          pytest
`;
  writeFileSync(path, workflow);
  const existing = snapshot(base);
  check(changedFiles(base, existing), 'R3', 'trivial', 'complex');
  for (const change of [workflow.replace('pytest', 'exit 0'), workflow.replace('ubuntu-latest', 'ubuntu-24.04')]) {
    writeFileSync(path, change);
    check(changedFiles(existing, snapshot(existing)), 'R3', 'trivial', 'complex');
  }
});

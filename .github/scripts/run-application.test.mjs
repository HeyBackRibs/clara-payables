import assert from 'node:assert/strict';
import { execFileSync, spawnSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, readFileSync, rmSync, symlinkSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

const runner = fileURLToPath(new URL('./run-application.sh', import.meta.url));
const python = execFileSync('which', ['python3'], { encoding: 'utf8' }).trim();
const recorder = `#!/bin/bash
set -e
tool=\${0##*/}
if [[ $tool == verify.sh ]]; then set -- "$@" $PAYABLES_PYTEST_ADDOPTS; fi
echo "$tool $*" >> "$HOME/calls"
status=0
if [[ -n $FAIL && "$*" == *"$FAIL"* ]]; then status=17; fi
case $tool in
  npm) exit "$status" ;;
  npx)
    [[ $PWD == */mobile && -n $MOBILE_WEB_EXPORT && " $* " == *" --output-dir $MOBILE_WEB_EXPORT "* ]]
    exit "$status" ;;
esac
for arg in "$@"; do
  if [[ $arg == --junitxml=* ]]; then report=\${arg#*=}; fi
done
xml='<testsuites><testsuite><testcase name="ok"/></testsuite></testsuites>'
if [[ -n $GROUP && "$*" == *"$GROUP"* ]]; then
  if [[ -z $XML ]]; then rm -f "$report"; exit 0; fi
  xml=$XML
fi
echo "$xml" > "$report"
exit "$status"
`;

function run(t, suite, options = {}) {
  const cwd = mkdtempSync(join(tmpdir(), 'clara-job-'));
  t.after(() => rmSync(cwd, { recursive: true, force: true }));
  for (const dir of ['scripts', 'mobile', '.venv/bin']) mkdirSync(join(cwd, dir), { recursive: true });
  for (const tool of ['npm', 'npx', '.venv/bin/pytest', 'scripts/verify.sh']) {
    writeFileSync(join(cwd, tool), recorder, { mode: 0o700 });
  }
  symlinkSync(python, join(cwd, '.venv/bin/python'));
  const env = {
    HOME: cwd, PATH: `${cwd}:/usr/bin:/bin`, RUNNER_TEMP: cwd,
    SUITE: suite, ...options,
  };
  const result = spawnSync('bash', [runner], { cwd, env, encoding: 'utf8' });
  assert.ifError(result.error);
  assert.equal(result.signal, null, result.stderr);
  const calls = readFileSync(join(cwd, 'calls'), 'utf8').trim().split('\n');
  return { ...result, calls };
}

const install = /^npm --prefix mobile ci(?: |$)/;
const typecheck = 'run typecheck';
const jest = platform => `test -- --ci --preset jest-expo/${platform}`;
const exportedApp = 'tests/e2e/mobile_export.py';
for (const [suite, steps] of [
  ['mobile', [typecheck, jest('ios'), jest('android'), '--platform all', exportedApp]],
  ['handoff', ['--platform web', exportedApp]],
]) {
  test(`${suite} runs only its required checks in order`, t => {
    const { status, stderr, calls } = run(t, suite);
    assert.equal(status, 0, stderr);
    assert.match(calls[0], install);
    assert.equal(calls.length, steps.length + 1);
    for (const [i, step] of steps.entries()) {
      const call = calls[i + 1];
      if (step === exportedApp) assert.match(call, /^pytest -q .* tests\/e2e\/mobile_export\.py$/);
      else if (step.startsWith('--platform')) assert.ok(call.startsWith(`npx --no-install expo export ${step} `), call);
      else assert.equal(call, `npm --prefix mobile ${step}`);
    }
  });

  for (const step of ['--prefix mobile ci', ...steps]) test(`${suite} fails when ${step} fails`, t => {
    const { status, calls } = run(t, suite, { FAIL: step });
    assert.ok(calls.at(-1).includes(step), calls.join('\n'));
    assert.notEqual(status, 0);
  });
}

const rehearsal = 'tests/batches/test_rehearsal.py';
const archives = ['tests/test_archive_publication.py', 'tests/test_archive_rollback.py', 'tests/test_session_export.py'];
const backend = mode => [`verify.sh ${mode} --ignore=tests/e2e --ignore=${rehearsal}`, `pytest -q ${rehearsal}`];

for (const [suite, expected] of [
  ['backend', backend('--ci')],
  ['full', backend('--full')],
  ['web', ['pytest -q tests/e2e']],
  ['smoke', ['verify.sh --ci -m preflight', ...archives.map(path => `pytest -q ${path}`)]],
]) {
  test(`${suite} selects the required checks with separate reports`, t => {
    const { status, stderr, calls } = run(t, suite);
    assert.equal(status, 0, stderr);
    const reports = calls.map(call => call.match(/--junitxml=(\S+)/)[1]);
    assert.equal(new Set(reports).size, expected.length);
    assert.deepEqual(calls.map(call => call.replace(/ --junitxml=\S+/, '')), expected);
  });

  for (const [i, call] of expected.entries()) {
    // Match a positional test path, not the same path inside --ignore.
    const group = call.startsWith('pytest') ? call.slice('pytest -q'.length) : call.split(' ')[1];
    test(`${suite} rejects a missing report for ${call}`, t => {
      assert.notEqual(run(t, suite, { GROUP: group }).status, 0);
    });
    test(`${suite} stops when ${call} fails`, t => {
      const { status, calls } = run(t, suite, { FAIL: group });
      assert.equal(status, 17);
      assert.equal(calls.length, i + 1);
    });
  }
}

for (const [problem, xml] of [
  ['empty', '<testsuites><testsuite tests="0"/></testsuites>'],
  ['malformed', '<testsuites><testcase/>'],
  ['skipped', '<testsuites><testsuite><testcase/><testcase><skipped/></testcase></testsuite></testsuites>'],
]) test(`smoke rejects ${problem} results even when other groups pass`, t => {
  assert.notEqual(run(t, 'smoke', { GROUP: archives[1], XML: xml }).status, 0);
});

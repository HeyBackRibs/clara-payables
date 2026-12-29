import { changedFiles } from './classify-risk.mjs';

const shards = 10;
const backend = [
  ...Array.from({ length: shards }, (_, index) => ({ suite: String(index), shards })),
  { suite: 'tests/batches/test_rehearsal.py' },
];
const web = { suite: 'tests/e2e' };
const mobile = [{ suite: 'ios' }, { suite: 'android' }, { suite: 'mobile' }];
const full = [{ ...backend[0], full: true }, ...backend.slice(1), web, ...mobile];

const document = /^(docs|artifacts)\/(?:[\w -]+\/)*[\w -]+\.(md|html|pdf)$/;
const mobileTest = /^tests\/(batches\/)?test_mobile_\w+\.py$/;
const webAsset = /^payables\/(static\/[\w-]+\.(js|css|xml)|templates\/[\w-]+\.html)$/;
const browserTest = /^tests\/e2e\/test_\w+\.py$/;
const handoffAsset = /^payables\/(templates\/(login|workspace|weekly|batch)\.html|static\/(app|tokens|dashboard|weekly|batch)\.(css|js))$/;

function select({ GITHUB_EVENT_NAME, BASE_SHA, HEAD_SHA }) {
  if (GITHUB_EVENT_NAME !== 'pull_request') return full;

  let needsBackend = false, needsWeb = false, needsMobile = false, needsHandoff = false;
  for (const { path } of changedFiles(BASE_SHA, HEAD_SHA)) {
    if (path === 'README.md' || path === 'scripts/public-sessions.txt' || document.test(path)) continue;
    if (/\.sql$/i.test(path)) return full;
    if (path.startsWith('mobile/') || path === 'tests/e2e/mobile_export.py') {
      needsMobile = true;
    } else if (path === 'payables/mobile.py' || path === 'payables/mobile_launcher.py' ||
               path === 'tests/mobile_helpers.py' || mobileTest.test(path)) {
      needsBackend = needsMobile = true;
    } else if (webAsset.test(path) || browserTest.test(path)) {
      needsBackend = needsWeb = true;
      needsHandoff ||= handoffAsset.test(path) || path === 'tests/e2e/test_batches.py';
    } else {
      return full;
    }
  }

  if (needsWeb && needsMobile) return full;
  const include = needsBackend ? [...backend] : [{ suite: 'smoke' }];
  if (needsWeb) include.push(web);
  if (needsMobile) include.push(...mobile);
  else if (needsHandoff) include.push({ suite: 'handoff' });
  return include;
}

let include;
try {
  include = select(process.env);
} catch (error) {
  console.error('Running all application suites:', JSON.stringify(error.message));
  include = full;
}
console.log(JSON.stringify({ include }));

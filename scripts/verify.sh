#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
mode=--changed
for mode; do
  [[ $mode == --changed || $mode == --ci || $mode == --full ]] || { echo 'Usage: ./scripts/verify.sh [--changed | --ci | --full]' >&2; exit 2; }
done
unset GIT_LITERAL_PATHSPECS GIT_GLOB_PATHSPECS GIT_NOGLOB_PATHSPECS GIT_ICASE_PATHSPECS
paths=('*.ts' '*.tsx' '*.js' '*.jsx' '*.py' ':!*/'{node_modules,.venv,dist,build}'/*'
       ':!'{.omp,.dexter,scripts,docs,.omp-sessions,data,artifacts}'/*')
forbidden='parseFloat[[:space:]]*\(|\bfloat[[:space:]]*\([^)]*(amount|valor|fine|multa|interest|juros|total|price|cent|boleto)|\.toFixed[[:space:]]*\(|\b(datetime\.(now|today|utcnow)|date\.today)[[:space:]]*\([[:space:]]*\)|\bnew[[:space:]]+Date[[:space:]]*\([[:space:]]*\)|\bassert[[:space:]]+True\b|expect[[:space:]]*\([[:space:]]*true[[:space:]]*\)[[:space:]]*\.toBe[[:space:]]*\([[:space:]]*true[[:space:]]*\)|toBeCloseTo[[:space:]]*\('
if [[ $mode != --changed ]]; then
  git ls-files -z -- "${paths[@]}"
else
  git diff --no-renames --name-only --diff-filter=d -z HEAD -- "${paths[@]}" &&
    git ls-files -z --others --exclude-standard -- "${paths[@]}"
fi | xargs -0 sh -c '
  grep -nHE -- "$@" /dev/null >&2 && { echo "FAIL financial invariants" >&2; exit 1; }
  test "$?" = 1
' grep "$forbidden"

.venv/bin/ruff check payables tests
.venv/bin/ruff format --check payables tests
for file in payables/static/*.js; do node --check "$file"; done
export TZ=UTC CI=true
opts=${PAYABLES_PYTEST_ADDOPTS:-}
[[ $mode != --changed ]] || opts='-m preflight'
manager=(npm --silent)
command -v bun >/dev/null && manager=(bun)
for dir in . backend frontend web api app server client apps/* packages/*; do
  [[ -d $dir ]] || continue
  if [[ $dir == . || -f $dir/pyproject.toml || -d $dir/tests ]]; then
    tests=$(find "$dir" -maxdepth 3 \( -path '*/.venv*' -o -path '*/node_modules*' \) -prune \
      -o -type f \( -name 'test_*.py' -o -name '*_test.py' \) -print -quit)
    runner=$PWD/$dir/.venv/bin/pytest
    [[ -x $runner ]] || runner=$PWD/.venv/bin/pytest
    [[ -x $runner ]] || runner=pytest
    if [[ $dir == . ]]; then
      [[ -n $tests ]] || { echo 'FAIL: application tests unavailable' >&2; exit 1; }
      PYTEST_ADDOPTS="${PYTEST_ADDOPTS:-} $opts" "$runner" -q
    elif [[ -n $tests ]]; then (cd "$dir" && "$runner" -q); fi
  fi
  [[ -f $dir/package.json ]] || continue
  if [[ ${manager[0]} == bun && -f $dir/tsconfig.json && ( -d $dir/node_modules || -d node_modules ) ]]; then
    (cd "$dir" && bun x tsc --noEmit)
  fi
  for script in test test:e2e; do
    [[ $script == test || $mode == --full ]] || continue
    if grep -E "\"$script\"[[:space:]]*:" "$dir/package.json" >/dev/null; then
      (cd "$dir" && "${manager[@]}" run "$script")
    else [[ $? == 1 ]] || exit 1; fi
  done
done
if [[ $mode == --full && -x scripts/verify-e2e.sh ]]; then ./scripts/verify-e2e.sh; fi
echo "PASS ($mode)"

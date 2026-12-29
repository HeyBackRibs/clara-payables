#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
mode=--changed
for mode; do
  case $mode in
    --changed|--full) ;;
    *) echo 'Usage: ./scripts/verify.sh [--changed | --full]' >&2; exit 2 ;;
  esac
done

# Apply the same path filters to tracked changes, untracked files and full runs.
unset GIT_LITERAL_PATHSPECS GIT_GLOB_PATHSPECS GIT_NOGLOB_PATHSPECS GIT_ICASE_PATHSPECS
paths=('*.ts' '*.tsx' '*.js' '*.jsx' '*.py'
       ':!'{.omp,.dexter,scripts,docs,.omp-sessions,data,artifacts}'/*'
       ':!*/'{node_modules,.venv,dist,build}'/*')
forbidden='parseFloat[[:space:]]*\(|\bfloat[[:space:]]*\([^)]*(amount|valor|fine|multa|interest|juros|total|price|cent|boleto)|\.toFixed[[:space:]]*\(|\b(datetime\.(now|today|utcnow)|date\.today)[[:space:]]*\([[:space:]]*\)|\bnew[[:space:]]+Date[[:space:]]*\([[:space:]]*\)|\bassert[[:space:]]+True\b|expect[[:space:]]*\([[:space:]]*true[[:space:]]*\)[[:space:]]*\.toBe[[:space:]]*\([[:space:]]*true[[:space:]]*\)|toBeCloseTo[[:space:]]*\('
if [[ $mode == --full ]]; then
  git ls-files -z -- "${paths[@]}"
else
  git diff --no-renames --name-only --diff-filter=d -z HEAD -- "${paths[@]}" &&
    git ls-files -z --others --exclude-standard -- "${paths[@]}"
fi | xargs -0 sh -c '
  if grep -nHE -- "$@" /dev/null >&2; then
    echo "FAIL financial invariants" >&2
    exit 1
  else
    test "$?" = 1
  fi
' grep "$forbidden"

.venv/bin/ruff check payables tests
.venv/bin/ruff format --check payables tests
for file in payables/static/*.js; do node --check "$file"; done
export TZ=UTC CI=true

run_python() {
  local dir=$1 tests='' runner=$PWD/$1/.venv/bin/pytest
  if [[ -f $dir/pyproject.toml || -d $dir/tests ]]; then
    tests=$(find "$dir" -maxdepth 3 \( -path '*/.venv*' -o -path '*/node_modules*' \) -prune \
      -o -type f \( -name 'test_*.py' -o -name '*_test.py' \) -print -quit)
  fi
  [[ -x $runner ]] || runner=$PWD/.venv/bin/pytest
  [[ -x $runner ]] || runner=pytest
  if [[ -n $tests ]] && command -v "$runner" >/dev/null; then
    (cd "$dir" && "$runner" -q)
  elif [[ $dir == . ]]; then
    echo 'FAIL: application tests unavailable; run uv sync --locked --python 3.12' >&2
    exit 1
  fi
}

# Only the application writes the CI report or selects preflight tests.
opts=${PAYABLES_PYTEST_ADDOPTS:-}
[[ $mode != --changed ]] || opts='-m preflight'
PYTEST_ADDOPTS="${PYTEST_ADDOPTS:-} $opts" run_python .

for dir in . backend frontend web api app server client apps/* packages/*; do
  [[ -d $dir ]] || continue
  if [[ -f $dir/package.json ]]; then
    test_cmd=(npm test --silent)
    if command -v bun >/dev/null; then
      test_cmd=(bun test)
      if [[ -f $dir/tsconfig.json && ( -d $dir/node_modules || -d node_modules ) ]]; then
        (cd "$dir" && bun x tsc --noEmit)
      fi
    fi
    if grep '"test"' "$dir/package.json" >/dev/null; then
      (cd "$dir" && "${test_cmd[@]}")
    else
      [[ $? == 1 ]]
    fi
  fi
  if [[ $dir != . ]]; then run_python "$dir"; fi
done
echo "PASS ($mode)"

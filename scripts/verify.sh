#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."

mode="--changed"
while (($#)); do
  case "$1" in
    --changed|--full) mode="$1" ;;
    *) echo "Usage: ./scripts/verify.sh [--changed | --full]" >&2; exit 2 ;;
  esac
  shift
done

# 1) Fast deterministic static invariants check (< 0.5s)
check_invariants() {
  local targets=()
  if [[ "$mode" == "--changed" ]] && git rev-parse --verify HEAD >/dev/null 2>&1; then
    while IFS= read -r -d '' f; do
      [[ -f "$f" ]] && targets+=("$f")
    done < <(
      git diff --no-renames --name-only -z HEAD --
      git ls-files -z --others --exclude-standard
    )
  else
    while IFS= read -r -d '' f; do
      targets+=("$f")
    done < <(git ls-files -z)
  fi

  local code_files=()
  for f in "${targets[@]:-}"; do
    [[ -z "$f" ]] && continue
    case "$f" in
      .omp/*|.dexter/*|scripts/*|docs/*|.omp-sessions/*|data/*|artifacts/*|*/node_modules/*|*/.venv/*|*/dist/*|*/build/*) continue ;;
      *.ts|*.tsx|*.js|*.jsx|*.py) code_files+=("$f") ;;
    esac
  done

  if ((${#code_files[@]} == 0)); then
    return 0
  fi

  local inv_regex='parseFloat[[:space:]]*\(|\bfloat[[:space:]]*\([^)]*(amount|valor|fine|multa|interest|juros|total|price|cent|boleto)|\.toFixed[[:space:]]*\(|datetime\.(now|today)[[:space:]]*\([[:space:]]*\)|\bnew[[:space:]]+Date[[:space:]]*\([[:space:]]*\)|\bassert[[:space:]]+True\b|expect[[:space:]]*\([[:space:]]*true[[:space:]]*\)[[:space:]]*\.toBe[[:space:]]*\([[:space:]]*true[[:space:]]*\)|toBeCloseTo[[:space:]]*\('
  local tmp_out
  tmp_out="$(mktemp "${TMPDIR:-/tmp}/clara-inv.XXXXXX")"
  local failed=0
  for f in "${code_files[@]}"; do
    if grep -nE "$inv_regex" "$f" >"$tmp_out" 2>/dev/null; then
      echo "FAIL invariants in $f:" >&2
      cat "$tmp_out" >&2
      failed=1
    fi
  done
  rm -f "$tmp_out"
  return "$failed"
}

check_invariants

# 2) Auto-detect and run fast project checks once code exists (root + standard subdirs)
ran=0

run_js_checks() {
  local dir="$1"
  [[ -f "$dir/package.json" ]] || return 0
  if [[ -f "$dir/tsconfig.json" ]] && command -v bun >/dev/null 2>&1 && [[ -d "$dir/node_modules" || -d "node_modules" ]]; then
    (cd "$dir" && bun x tsc --noEmit)
    ran=1
  fi
  if grep -q '"test"' "$dir/package.json"; then
    if command -v bun >/dev/null 2>&1; then
      (cd "$dir" && bun test)
    else
      (cd "$dir" && npm test --silent)
    fi
    ran=1
  fi
}

run_py_checks() {
  local dir="$1"
  [[ -f "$dir/pyproject.toml" || -d "$dir/tests" ]] || return 0
  if find "$dir" -maxdepth 3 \( -path '*/.venv*' -o -path '*/node_modules*' \) -prune -o -type f \( -name 'test_*.py' -o -name '*_test.py' \) -print -quit | grep -q .; then
    if [[ -x "$dir/.venv/bin/pytest" ]]; then
      (cd "$dir" && .venv/bin/pytest -q)
      ran=1
    elif [[ -x ".venv/bin/pytest" ]]; then
      (cd "$dir" && "$OLDPWD/.venv/bin/pytest" -q)
      ran=1
    elif command -v pytest >/dev/null 2>&1; then
      (cd "$dir" && pytest -q)
      ran=1
    fi
  fi
}

candidate_dirs=(".")
for sub in backend frontend web api app server client apps/* packages/*; do
  [[ -d "$sub" ]] && candidate_dirs+=("$sub")
done

for d in "${candidate_dirs[@]}"; do
  run_js_checks "$d"
  run_py_checks "$d"
done

if ((ran == 0)); then
  echo "PASS (invariants ok; no test suite configured yet)"
else
  echo "PASS ($mode)"
fi

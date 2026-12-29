#!/bin/bash
set -euo pipefail

# Validate each invocation before another suite can replace its evidence.
checked() {
  local report
  report=$(mktemp "$RUNNER_TEMP/pytest.XXXXXX")
  if [[ $1 == --ci || $1 == --full ]]; then
    PAYABLES_PYTEST_ADDOPTS="--junitxml=$report ${*:2}" ./scripts/verify.sh "$1"
  else
    .venv/bin/pytest -q "--junitxml=$report" "$@"
  fi
  .venv/bin/python - "$report" <<'PY'
import sys, xml.etree.ElementTree as ET
report = ET.parse(sys.argv[1])
if report.find('.//testcase') is None:
    sys.exit('::error::Pytest report contains no tests.')
for case in report.findall('.//testcase[skipped]'):
    sys.exit(f"::error::Required application test skipped: {case.get('classname')}.{case.get('name')}")
PY
}

case "$SUITE" in
  smoke)
    checked --ci -m preflight
    for group in archive_publication archive_rollback session_export; do
      checked "tests/test_$group.py"
    done ;;
  ios|android|mobile|handoff)
    npm --prefix mobile ci --ignore-scripts --no-fund --no-audit --prefer-offline
    if [[ $SUITE == ios || $SUITE == android ]]; then
      if [[ $SUITE == ios ]]; then npm --prefix mobile run typecheck; fi
      npm --prefix mobile test -- --ci --preset "jest-expo/$SUITE"
    else
      platform=web
      if [[ $SUITE == mobile ]]; then platform=all; fi
      export EXPO_NO_TELEMETRY=1 MOBILE_WEB_EXPORT="$RUNNER_TEMP/mobile-export"
      (cd mobile && npx --no-install expo export --platform "$platform" --max-workers 2 --output-dir "$MOBILE_WEB_EXPORT")
      checked tests/e2e/mobile_export.py
    fi ;;
  tests/*) checked "$SUITE" ;;
  [0-9]*)
    uv pip install --no-deps --require-hashes -r - <<< 'pytest-shard==0.1.2 --hash=sha256:407a1df385cebe1feb9b4d2e7eeee8b044f8a24f0919421233159a17c59be2b9'
    opts=("--shard-id=$SUITE" "--num-shards=$SHARDS" --ignore=tests/e2e --ignore=tests/batches/test_rehearsal.py)
    if [[ $SUITE == 0 ]]; then
      mode=--ci
      if [[ ${FULL:-} == true ]]; then mode=--full; fi
      checked "$mode" "${opts[@]}"
    else
      checked "${opts[@]}"
    fi ;;
  *) echo "Unknown application suite: $SUITE" >&2; exit 1 ;;
esac

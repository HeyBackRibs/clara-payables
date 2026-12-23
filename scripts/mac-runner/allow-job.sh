#!/bin/bash
set -euo pipefail
shopt -u nocasematch

# Workflow display names and runner labels can be copied by a PR.
if [[ ${GITHUB_REPOSITORY-} == 'HeyBackRibs/clara-payables' &&
      ${GITHUB_WORKFLOW_REF-} == 'HeyBackRibs/clara-payables/.github/workflows/headgate.yml@refs/heads/main' &&
      ${GITHUB_REF-} == 'refs/heads/main' ]]; then
  case ${GITHUB_EVENT_NAME-} in
    pull_request_target|schedule|issue_comment|workflow_dispatch) exit 0 ;;
  esac
fi

echo 'Runner denied job: only trusted HeadGate events on main are allowed.' >&2
# A failed hook still permits always() steps. Stop only this installation's waiting job worker.
worker="${BASH_SOURCE[0]%/*}/runner/bin/Runner.Worker"
if parent=$(/bin/ps -ww -p "$PPID" -o comm=) && [[ $parent -ef $worker ]]; then
  kill -KILL "$PPID"
fi
exit 1

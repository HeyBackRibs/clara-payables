#!/bin/bash
set -euo pipefail
umask 077

# The runner has its own security session. Only these two fixed Claude operations
# run in the signed-in user's GUI session, where the subscription is available.
args=(--safe-mode --strict-mcp-config)
if [[ $# == 1 && $1 == auth ]]; then
  args+=(auth status --json)
elif [[ $# == 3 && $1 == review && $2 =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ && $3 =~ ^(low|medium|high|xhigh|max)$ ]]; then
  args+=(-p --output-format json --no-session-persistence --restricted --tools '' --model "$2" --effort "$3")
else
  echo 'Invalid Claude operation or routing arguments.' >&2
  exit 2
fi

account=$(node -p 'require("node:os").userInfo().homedir')
claude="$account/.local/share/clara-payables-runner/bin/claude"
[[ -x $claude && ! -L $account/.claude && ! -L $account/.claude.json ]] || {
  echo 'Expected the installed Claude CLI and non-symlinked account configuration.' >&2
  exit 1
}
user=$(id -un)
domain="gui/$(id -u)"
dir=$(mktemp -d /tmp/clara-claude.XXXXXXXX)
label="local.clara.headgate.${dir##*.}"
cleanup() {
  /bin/launchctl bootout "$domain/$label" >/dev/null 2>&1 || :
  rm -rf "$dir"
}
trap cleanup EXIT
trap 'exit 143' TERM HUP INT

# Keep PR text out of arguments and the plist. A private FIFO carries just the exit code.
if [[ $1 == review ]]; then cat > "$dir/input"; else : > "$dir/input"; fi
mkfifo "$dir/done"
exec 3<>"$dir/done"
/usr/bin/jq -n --arg label "$label" --arg dir "$dir" --arg home "$account" --arg user "$user" \
  --arg path "$PATH" --arg claude "$claude" --args '
  {Label:$label, RunAtLoad:true, WorkingDirectory:$dir,
   ProgramArguments:(["/usr/bin/env", "-i", "/bin/sh", "-c",
      "umask 077; /usr/bin/env -i \"$@\" <input >output 2>/dev/null; echo $? >done", "claude-session",
      ("HOME="+$home), ("USER="+$user), ("LOGNAME="+$user), ("PATH="+$path),
      "LANG=en_US.UTF-8", "CI=1", "NO_COLOR=1", "DISABLE_AUTOUPDATER=1", $claude] + $ARGS.positional)}
  ' -- "${args[@]}" | /usr/bin/plutil -convert xml1 -o "$dir/job.plist" -
/bin/launchctl bootstrap "$domain" "$dir/job.plist"
IFS= read -r -t 1200 -u 3 status || { echo 'Claude session timed out.' >&2; exit 1; }
[[ $status == 0 ]] || exit 1
cat "$dir/output"

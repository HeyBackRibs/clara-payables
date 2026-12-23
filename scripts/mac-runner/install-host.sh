#!/bin/bash
set -euo pipefail
set +x
umask 077

fail() { echo "$*" >&2; exit 1; }
[[ $(uname -s) == Darwin && $(uname -m) == arm64 && $(id -u) != 0 ]] || fail 'Run as the signed-in user on Apple Silicon macOS.'

repo=HeyBackRibs/clara-payables
name=clara-payables-mac
base="$HOME/.local/share/clara-payables-runner"
runner_dir="$base/runner"
runner_home="$base/home"
private_bin="$base/bin"
hook="$base/allow-job.sh"
hook_source="$(cd "$(dirname "$0")" && pwd -P)/allow-job.sh"
runner_path="$private_bin:/opt/homebrew/opt/coreutils/libexec/gnubin:/opt/homebrew/opt/gnu-tar/libexec/gnubin:/opt/homebrew/opt/findutils/libexec/gnubin:/opt/homebrew/opt/gnu-sed/libexec/gnubin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"

for tool in /usr/bin/jq /opt/homebrew/bin/{bash,gh,node,cargo,rustc} /opt/homebrew/opt/{coreutils/libexec/gnubin/ls,gnu-tar/libexec/gnubin/tar,findutils/libexec/gnubin/find,gnu-sed/libexec/gnubin/sed}; do
  [[ -x $tool ]] || fail "Missing required executable: $tool"
done
for dir in "$base" "$runner_home" "$private_bin" "$runner_dir"; do
  [[ ! -L $dir ]] || fail "Refusing symlink: $dir"
done
mkdir -p "$runner_home" "$private_bin"
chmod 700 "$base" "$runner_home" "$private_bin"
[[ -f $hook_source && ! -L $hook_source ]] || fail 'Expected a regular allow-job.sh beside this installer.'
for file in "$hook" "$runner_dir/.env" "$runner_dir/.path"; do
  [[ ! -L $file && ( ! -e $file || -f $file ) ]] || fail "Refusing symlink or non-regular file: $file"
done

runner_version=2.339.1
runner_sha=7858ee3f0b31047857e4d2a5ab1858ac57dc585152033cc3c806434376826962
stage=$(mktemp -d "$base/install.XXXXXX")
trap 'rm -rf "$stage"' EXIT
if [[ ! -d $runner_dir ]]; then
  curl -fsSL --retry 3 "https://github.com/actions/runner/releases/download/v$runner_version/actions-runner-osx-arm64-$runner_version.tar.gz" -o "$stage/runner.tgz"
  printf '%s  %s\n' "$runner_sha" "$stage/runner.tgz" | shasum -a 256 --check --status
  mkdir "$stage/runner"
  tar -xzf "$stage/runner.tgz" -C "$stage/runner"
  mv "$stage/runner" "$runner_dir"
fi

cd "$runner_dir"
unset GH_DEBUG
api() { /opt/homebrew/bin/gh api --hostname github.com "$@"; }
if [[ ! -f .runner ]]; then
  [[ ! -e .service && ! -e .credentials ]] || fail 'Incomplete runner configuration; inspect it before registering.'
  [[ $(./bin/Runner.Listener --version) == "$runner_version" ]] || fail 'Unexpected runner version.'
  # Feed the token over stdin, not argv, and never inherit the administrator environment.
  api --method POST "repos/$repo/actions/runners/registration-token" | /usr/bin/jq -er '.token | strings | select(length > 0)' |
    /usr/bin/env -i HOME="$runner_home" PATH="$runner_path" /bin/bash -es -- "https://github.com/$repo" "$name" 3<&0 <<'REGISTER'
      IFS= read -r ACTIONS_RUNNER_INPUT_TOKEN <&3
      export ACTIONS_RUNNER_INPUT_TOKEN
      exec ./config.sh --unattended --url "$1" --name "$2" --labels "$2" --work _work
REGISTER
fi
runner_id=$(/usr/bin/jq -er --arg url "https://github.com/$repo" --arg name "$name" '
  select(.gitHubUrl == $url and .agentName == $name) | .agentId | numbers
' .runner) || fail 'Refusing to modify a different runner.'
api "repos/$repo/actions/runners/$runner_id" | /usr/bin/jq -e --arg name "$name" '
  .name == $name and any(.labels[]; .name == $name)
' >/dev/null || fail 'GitHub runner identity or label mismatch.'

/usr/bin/install -m 700 "$hook_source" "$stage/allow-job.sh"
mv -f "$stage/allow-job.sh" "$hook"
printf 'ACTIONS_RUNNER_HOOK_JOB_STARTED=%s\n' "$hook" > "$stage/.env"
hook_changed=false
if ! cmp -s "$stage/.env" .env; then hook_changed=true; fi
mv -f "$stage/.env" .env
printf '%s\n' "$runner_path" > "$stage/.path"
mv -f "$stage/.path" .path
if [[ ! -f .service ]]; then
  # Preserve the official launch agent and replace only its process environment.
  plutil -convert json -o - bin/actions.runner.plist.template |
    /usr/bin/jq --arg home "$runner_home" --arg path "$runner_path" '
      .ProgramArguments = (["/usr/bin/env", "-i", "HOME=" + $home, "PATH=" + $path,
        "USER={{User}}", "LOGNAME={{User}}", "LANG=en_US.UTF-8", "ACTIONS_RUNNER_SVC=1",
        "HOMEBREW_NO_AUTO_UPDATE=1", "AGY_CLI_DISABLE_AUTO_UPDATE=true"] + .ProgramArguments)
    ' | plutil -convert xml1 -o "$base/service.plist.in" -
  GITHUB_ACTIONS_RUNNER_SERVICE_TEMPLATE="$base/service.plist.in" ./svc.sh install
fi
label=$(/usr/libexec/PlistBuddy -c 'Print :Label' "$(cat .service)")
if ! launchctl print "gui/$(id -u)/$label" >/dev/null 2>&1; then
  ./svc.sh start
elif [[ $hook_changed == true ]]; then
  echo 'Job hook configuration changed. When idle, restart the runner with ./svc.sh stop && ./svc.sh start from the runner directory.' >&2
fi
./svc.sh status

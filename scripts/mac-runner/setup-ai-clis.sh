#!/bin/bash
set -euo pipefail
set +x
umask 077

fail() { echo "$*" >&2; exit 1; }
[[ $(uname -s) == Darwin && $(uname -m) == arm64 && $(id -u) != 0 ]] || fail 'Run as the signed-in user on Apple Silicon macOS.'

base="$HOME/.local/share/clara-payables-runner"
runner_home="$base/home"
private_bin="$base/bin"
runner_path="$private_bin:/opt/homebrew/opt/coreutils/libexec/gnubin:/opt/homebrew/opt/gnu-tar/libexec/gnubin:/opt/homebrew/opt/findutils/libexec/gnubin:/opt/homebrew/opt/gnu-sed/libexec/gnubin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"
for dir in "$base" "$runner_home" "$private_bin" "$runner_home/.codex" "$runner_home/.gemini" "$runner_home/.gemini/antigravity-cli"; do
  [[ ! -L $dir ]] || fail "Refusing symlink: $dir"
  mkdir -p "$dir"
  chmod 700 "$dir"
done

link_once() {
  if [[ -L $2 && $(readlink "$2") == "$1" ]]; then return; fi
  [[ ! -e $2 && ! -L $2 ]] || fail "Refusing to replace $2"
  ln -s "$1" "$2"
}
for tool in codex agy; do
  binary="$HOME/.local/bin/$tool"
  [[ -f $binary && -x $binary ]] || fail "Standalone CLI required: $binary"
  link_once "$binary" "$private_bin/$tool"
done
[[ -f $HOME/.codex/auth.json ]] || fail 'Sign in using codex login with ChatGPT first.'
link_once "$HOME/.codex/auth.json" "$runner_home/.codex/auth.json"

# Antigravity also needs its OAuth file; keep plugins, conversations and settings separate.
oauth=.gemini/antigravity-cli/antigravity-oauth-token
if [[ -f "$HOME/$oauth" && ! -e "$runner_home/$oauth" ]]; then
  link_once "$HOME/$oauth" "$runner_home/$oauth"
fi
user=$(id -un)
cd "$runner_home"
run_cli() {
  /usr/bin/env -i HOME="$runner_home" PATH="$runner_path" USER="$user" LOGNAME="$user" LANG=en_US.UTF-8 \
    AGY_CLI_DISABLE_AUTO_UPDATE=true "$@" </dev/null
}
run_cli codex login status 2>&1 | grep -F 'Logged in using ChatGPT' >/dev/null || fail 'Codex requires a ChatGPT subscription login.'
run_cli agy login --status >/dev/null 2>&1 || fail "Antigravity is not signed in. Run HOME=\"$runner_home\" AGY_CLI_DISABLE_AUTO_UPDATE=true \"$private_bin/agy\" login and retry."
models=$(run_cli agy models 2>/dev/null) || fail 'Cannot list Antigravity subscription models.'
for model in claude-sonnet-5-5-low claude-sonnet-5-5-medium gemini-4-neon-xhigh; do
  grep -Eq "^${model}([[:space:]]|$)" <<<"$models" || fail "Antigravity subscription model unavailable: $model"
done
echo 'Codex ChatGPT login, Antigravity login and required Antigravity models verified.'

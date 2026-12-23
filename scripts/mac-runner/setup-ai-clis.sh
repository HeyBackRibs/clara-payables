#!/bin/bash
set -euo pipefail
set +x
umask 077

fail() { echo "$*" >&2; exit 1; }
[[ $(uname -s) == Darwin && $(uname -m) == arm64 && $(id -u) != 0 ]] || fail 'Run as the signed-in user on Apple Silicon macOS.'

user=$(id -un)
run_cli() {
  /usr/bin/env -i HOME="$runner_home" PATH="$runner_path" USER="$user" LOGNAME="$user" LANG=en_US.UTF-8 \
    AGY_CLI_DISABLE_AUTO_UPDATE=true "$@" </dev/null
}
check_codex() {
  run_cli codex login status 2>&1 | grep -F 'Logged in using ChatGPT' >/dev/null || fail 'Codex requires a ChatGPT subscription login.'
}
check_claude() {
  local claude_home
  claude_home=$(run_cli node -p 'require("node:os").userInfo().homedir')
  [[ ! -L "$claude_home/.claude" && ! -L "$claude_home/.claude.json" ]] || fail 'Refusing symlinked Claude Code configuration.'
  run_cli HOME="$claude_home" claude --safe-mode --strict-mcp-config auth status --json 2>/dev/null | /usr/bin/jq -e '
    .loggedIn == true and .authMethod == "claude.ai" and .apiProvider == "firstParty"
    and (.apiKeySource == null or .apiKeySource == "none")
  ' >/dev/null 2>&1 || fail 'Claude Code requires a Claude.ai subscription. Run claude auth login as the signed-in macOS user with the default home and configuration.'
}
if [[ $# == 2 && $1 == --check ]]; then
  runner_home="$HOME"
  runner_path="$PATH"
  cd "$runner_home"
  case "$2" in
    trivial|fast-standard) check_claude ;;
    standard) check_codex ;;
    complex) check_codex; check_claude ;;
    *) fail 'Unknown review complexity.' ;;
  esac
  exit 0
fi
[[ $# == 0 ]] || fail 'Usage: setup-ai-clis.sh [--check COMPLEXITY]'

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
# Pin a version that supports Sonnet and Opus 5.6 without modifying other runners.
version=2.1.357
checksum=c48f67bce7a56f3ee13922cb03cc0e5eaf5ced60bd23b4b367d9c77e6dc9d091
claude="$base/claude-$version"
if [[ ! -e "$claude" ]]; then
  download=$(mktemp "$base/claude.XXXXXX")
  trap 'rm -f "$download"' EXIT
  curl -fsSL "https://downloads.claude.ai/claude-code-releases/$version/darwin-arm64/claude" -o "$download"
  printf '%s  %s\n' "$checksum" "$download" | shasum -a 256 --check --status
  chmod 700 "$download"
  mv "$download" "$claude"
fi
link_once "$claude" "$private_bin/claude"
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
cd "$runner_home"
check_codex
run_cli agy login --status >/dev/null 2>&1 || fail "Antigravity is not signed in. Run HOME=\"$runner_home\" AGY_CLI_DISABLE_AUTO_UPDATE=true \"$private_bin/agy\" login and retry."
check_claude
echo 'Codex ChatGPT, Claude Code subscription and Antigravity logins verified.'

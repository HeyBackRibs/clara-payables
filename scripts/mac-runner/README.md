# Clara HeadGate

`clara-payables-mac` is a repository runner on Apple Silicon, not a GitHub-hosted VM. It runs one job at a time under the signed-in macOS account. Its launch agent, private HOME, binaries and workspace live separately from other runners. **This is not a security sandbox.** Keep the repository private, restrict write access to trusted operators and keep fork workflows disabled.

## Provision or repair

Use GitHub CLI as a Clara repository administrator. Install the Homebrew tools checked by `install-host.sh`, Apple command-line tools, and standalone `codex` and `agy` under `~/.local/bin`. Use existing ChatGPT, Claude.ai and Antigravity subscription logins, not API keys. Setup downloads and verifies Claude Code 2.1.357 for this runner only. Run from the root of a trusted, reviewed checkout:

```sh
bash scripts/mac-runner/setup-ai-clis.sh
bash scripts/mac-runner/install-host.sh
gh api repos/HeyBackRibs/clara-payables/actions/runners --jq '.runners[] | {name,status,busy}'
```

The installer copies `allow-job.sh` outside the checkout to `~/.local/share/clara-payables-runner/` and registers it as the pre-job hook. Restart an existing idle service if the installer reports a configuration change. Only Clara’s `headgate.yml` on `refs/heads/main` can run on the Mac, for `pull_request_target`, `issue_comment`, `schedule` and `workflow_dispatch`. PR revisions and temporary branch workflows are denied. Update the installed hook by rerunning the trusted installer, never by loading it from a PR job.

A failed hook alone does not prevent unconditional steps. On denial, the hook checks its direct parent against the installed `Runner.Worker` executable and stops that job worker, not the listener. GitHub can report a lost worker. After runner upgrades, use a no-permissions, no-checkout job on a temporary branch with an unconditional `echo` step. Verify that the step never runs and the listener remains online. If the worker layout changes or the step runs, take the runner offline until the check is repaired.

Stay signed in to the macOS desktop as the runner user. The native runner keeps its separate audit session. Only Claude Code login checks and reviews run through a short-lived LaunchAgent in that user’s GUI session, using the user’s real `HOME` without a `CLAUDE_CONFIG_DIR` override. Everything else uses the runner’s private `HOME`.

No Claude credentials are copied. If the check fails, verify `claude auth status` from your normal Mac terminal and use your Claude.ai subscription, not Console billing. Reviews run from a temporary directory with tools, customizations, MCP servers and session persistence disabled. The helper removes the LaunchAgent and its temporary files after each invocation.

The launcher clears inherited environment variables. The Codex auth link and Antigravity login are private to the local machine. Never commit or upload them. Keep the Mac logged in, awake and online. From `~/.local/share/clara-payables-runner/runner`, run `./svc.sh status`, `./svc.sh stop` or `./svc.sh start`. Stop only when idle. To retire it, uninstall the stopped service and remove only `clara-payables-mac` in Clara’s Actions settings.

Install `headgate-code-reviewer` on Clara with repository contents read, pull requests write and issues read. The App posts reviews and labels. The workflow uses the repository token for commit statuses. Create `risk:R0` through `risk:R3` and the corresponding `risk-override:R0` through `risk-override:R3` labels. Overrides can raise but never lower risk. No merge permission is needed.

**Open credential risk:** `HEADGATE_APP_ID` and `HEADGATE_APP_PRIVATE_KEY` (base64 PEM) are still repository Actions secrets. The Mac hook does not stop a same-repository writer from referencing them in another workflow on a hosted runner. Do not expand write access until the App credentials are isolated, for example by moving them to a main-only protected environment, binding the trusted review job to it and removing the repository copies. Validate denial on a non-main ref before relying on the boundary.

## Operate

- Opening, reopening or marking a same-repository PR to `main` ready starts a review. A push reclassifies without spending a review round. Comment `/headgate review` or `@headgate` as a writer to request review of a new head.
- Review and dismissal events use PR-controlled workflow code. Instead, a trusted default-branch scan checks reviews, writer permissions, policy and reviewer configuration every 15 minutes. It retries interrupted or changed evaluations. Schedules can be delayed. Only pending scans coalesce; replays do not cancel queued reviews. A writer can comment `/headgate replay` for immediate, model-free reevaluation.
- Only a current-head App review with evidence of the required risk, reviewer set and policy can authorize success. After a risk escalation or policy change, use **Actions → HeadGate → audit**. Separate PRs sharing one head SHA must use distinct commits before either can pass. Binary content blocks automated review.
- The first review covers the PR. The next two check fixes, regressions and unresolved findings. Repeated requests reuse a completed same-head verdict. After round three, resolve disputes manually or request `audit` via **Actions → HeadGate** on `main`. Use `gate-replay` for a model-free refresh.
- A maintainer can post `/headgate by-design FAST-001 "reason"` on its own line, using the actual finding ID. `accept`, `false-positive` and `follow-up` are also supported. Request review again. The pinned planner validates authorship, timing, uniqueness and unchanged files. Dispositions cannot substitute for R3 approval.
- Trivial and fast-standard use Claude Code `claude-sonnet-5-6` at low and medium effort respectively. Standard requests Codex `gpt-6.3-astra` xhigh Fast. Complex requires **both** Codex `gpt-6.3-astra` ultra Fast and Claude Code `claude-opus-5-6` xhigh. Fast mode uses more ChatGPT subscription allowance. Antigravity remains available in the adapter, not as an automatic fallback. A required reviewer failure is inconclusive, never an approval.
- [Clara policy](../../.github/scripts/classify-risk.mjs) classifies both sides of renames before review exclusions. R0 is editorial, R1 bounded implementation, R2 broader logic or data, R3 financial, security or governance. R3 always gets complex review. High and critical findings block; lower severities are advisory. The upstream deterministic preflight targets Go, not the Python payment core. Continue running the application tests independently.
- **For your own R3 PR as `HeyBackRibs`:** wait for both reviewers to finish and the App to report `Human Review Required` without blockers. Post `/headgate approve <full-head-sha>` as a new, standalone PR conversation comment, replacing the placeholder with the current 40-character lowercase commit SHA. The command triggers a model-free replay. Wait for **`headgate/gate` and `HeadGate tests`** to pass on that SHA, then merge manually. This is HeadGate sign-off, not a GitHub approving review.
- Only the private repository's owner can use this exception on their own PR. An edited or deleted comment does not count. A different commit or a later model review needs a new sign-off. Every earlier same-head App blocker needs a verified disposition, and writer vetoes still apply. No payment approval rules change.
- Ordinary R3 review approvals still require an independent writer after the clean App review. The opener, authors, co-authors, committers, branch pushers and stacked-merge actors are excluded. Missing identities or incomplete branch history block that path.
- Never merge with a pending or failed gate. Require `headgate/gate` and `HeadGate tests` in a ruleset if your plan supports it. The test job runs without subscription credentials on a GitHub-hosted runner. No workflow merges PRs.

Run `actionlint`, `shellcheck scripts/mac-runner/*.sh` and `node --test .github/scripts/*.test.mjs scripts/headgate-cli-review.test.js` locally. Set `HEADGATE_RUNTIME` to the checkout of [HeadGate v2](https://github.com/HeyBackRibs/HeadGate/tree/438901e618979c86f2cb0377a73d785dbaca16eb) to include its real parser. The [subscription adapter](../headgate-cli-review.js) follows [CrossRibs](https://github.com/HeyBackRibs/CrossRibs/tree/94abe092d02b919516e18642f9dca83ed438bb60) without accessing that private repository at runtime.

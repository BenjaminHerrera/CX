<a id="development-guide"></a>

# 💻 Development Guide

Read [CONTRIBUTING.md](../CONTRIBUTING.md) for issue and PR processes, then use
[architecture](ARCHITECTURE.md) to understand persistence and access boundaries.

The multi-CLI and session-menu integration has merged into `main`. Start new
branches from the current `origin/main` and target PRs at `main`. The
[v2 record](V2.md) explains the historical scope and integration decisions.

<a id="local-setup"></a>

## 🚀 Local Setup

Use a Linux/WSL2 checkout with Bash 4+, GNU coreutils, Git, Node.js 24/npm, and
Python 3.11+. Docker is needed for image/runtime checks, not offline suites.
Python rendering dependencies are bundled in `bin/vendor`.

The full CI mirror requires `tmux` on `PATH` for tests. CI installs it with
`apt`. For CX sessions and workflows, select a `cx-env` environment that
includes `tmux`, such as `tools`. Setup fails if it cannot find `tmux`.

For this repository, use `bash scripts/offline-checks.sh all` as the recommended
brief check. It runs setup and then each group of tests. To focus on one, run
`bash scripts/offline-checks.sh setup` once, then replace `setup` with the name
of the group, such as `workflow` or `github`. Run `node scripts/docs.mjs --check`
separately for handbook changes.

GitHub runs the same groups in parallel parts, such as
`bash scripts/offline-checks.sh 1/4`. The list `parts` at the top of the script
says which group belongs to which part. The check `Offline checks` passes only
if every part has passed.

Use an existing named development environment when working inside cx. Obtain
permission before installing into a user's persistent environment; never use
Micromamba base for project packages. Setup uses `npm ci` when needed to install locked
SDK dependencies in the checkout only. Do not commit `node_modules`.

To try the source launcher on a Docker host, use `./bin/cx --build`, then
`./bin/cx /path/to/disposable/project`. The top-level `./cx` is the portable
entry point and selects private bundle-local `data/`; choose a project outside
that bundle. Do not use real credentials for automated tests.

<a id="cli-account-development"></a>

## 👤 Account Development

Read [accounts and native history](ACCOUNTS.md) before changing selection, auth or
storage seams. `tests/accounts.mjs` uses fake CLIs and a PTY for picker/filtering,
credential refresh/logout isolation, safe profile removal, argument boundaries
and task I/O. Removal checks cover duplicate names, automation defaults,
shared-history preservation, and refusal of symlinked storage. The
existing smoke suite preserves explicit legacy-home behavior and verifies both
archives. Add new runtime sources to both Docker's context allowlist and the
release allowlist.

`CX_NATIVE_HISTORY=1 CX_NATIVE_CLAUDE=/path/to/claude node tests/native-history.mjs`
checks actual CLI resume and concurrent distinct writes with fixture auth against
a loopback model simulator. It uses disposable homes and never logs into providers.
Record exact versions and keep live subscription/API login and Docker checks as
open gates when unavailable. The historical CX-2 record retains SSH/MCP/Slurm
live-check limitations; do not infer a live pass from the merge.
The suite includes `tests/codex-account-history.mjs`, which can also run separately
with `CX_NATIVE_HISTORY=1`. It checks native subscription-identity filtering and
ownership rejection with the native check enabled, plus the production shared
history listing client. `node tests/codex-resume.mjs` covers the cx picker and
native CLI handoff. Passing an API-style fixture test does not prove subscription
account compatibility; report native restrictions and host tests separately.

Session deletion uses `container/cx-sessions.mjs`, mounted read-only by the host
launcher in a network-disabled container with histories only. It reuses the
Codex app-server client and native `thread/delete`; never replace that operation
with direct database writes. `tests/sessions.mjs` covers file/index isolation,
collision handling, native failures and unsafe paths. Set `CX_NATIVE_HISTORY=1`
to add real Codex fixture deletion, SQLite cleanup, spawned descendants and
preservation of similar UUIDs in the other storage namespace. Keep the exact
lookup guards: native 0.169.0 can fuzzy-match a different rollout when an ID is
absent from active or archived storage (see the [native lookup implementation](https://github.com/openai/codex/blob/rust-v0.169.0/codex-rs/rollout/src/list.rs)). The helper reads the single native state
database for descendant IDs and refuses conflicting database versions.

`scripts/import-sessions.mjs` is a host Node 24 maintenance utility, also
installed as `program/bin/cx-import-sessions.mjs`. It uses only built-in modules,
copies allowed history paths, snapshots native SQLite for read-only integrity
checks, and never merges databases or imports credentials. Additions need
source/package coverage, not Docker build inputs. `tests/import-sessions.mjs`
checks dry runs, repeat imports, conflicts/dependencies, indexes, compressed
rollouts, independent copies, path boundaries, source preservation and WAL
snapshots. SQLite cache rows are not evidence that a rollout is unimportable.
Check backing files, ordinals, projection offsets and ancestor lengths; require
`--skip-unavailable` before omitting unavailable histories and their descendants.
`CX_NATIVE_HISTORY=1` adds real Codex discovery in an initialized shared store,
plus paginated resume that compares native turns/items before and after import,
with temporary homes and no provider login or model requests. Codex's
[materialization pipeline](https://github.com/openai/codex/blob/rust-v0.169.0/codex-rs/thread-store/src/local/thread_history_materialization.rs)
rebuilds these projections from durable rollout records.

<a id="component-map"></a>

## 🧱 Component Map

| Files | Responsibility |
|---|---|
| `bin/cx`, `cx` | Host options, paths, Docker arguments; portable entry point |
| `container/Dockerfile`, `container/cx-entrypoint` | Image and process/environment startup |
| `container/cx-env` | Persistent workspace environment selection |
| `bin/cx-ssh-bridge.py`, `container/cx-remote` | Host SSH supervisor and container CLI client |
| `bin/cx_screen.py`, `bin/vendor/` | Terminal rendering and bundled libraries |
| `container/mcp/` | Stdio MCP adapter and locked npm dependencies |
| `bin/cx-slurm-setup.py`, `scripts/cx-interactive-hook.sh` | Per-alias remote setup and shell readiness |
| `config/config.toml` | Default Codex developer instructions. The same text as `container/cx-guidance.txt`, which Claude Code gets. Change both |
| `install.sh`, `uninstall.sh`, `scripts/package.sh` | Managed installation, removal, source archives |

<a id="choosing-validation"></a>

## 🧪 Choose the Right Checks

`node tests/workflow.cjs`, `python3 -B tests/workflow_sessions.py` and
`python3 -B tests/session_menu.py` cover the Sessions brief-revision boundary:
locked expected-revision/digest and selected-service checks, narrative-only
changes without dropping unknown fields, retained coordinator/events/budgets,
file snapshots, complete paginated review, separate authorization, stale service
and unknown-response refusal without replay. Fixtures use temporary profiles,
fake Docker responses and native stubs, not live Docker, SSH or providers.
These suites also run from either extracted edition without Git metadata.

`node tests/workflow-native-batch.cjs` checks bounded concurrent assignment ownership,
creation attribution, Git integration and whole-batch recovery without a native
CLI. The existing source-native dispatcher fixtures accept `batch`, `batch-write`,
`batch-interrupted` and single-writer `write` cases via their platform case
environment variables. `CX_NATIVE_WORKFLOW_DISPATCH_KILL` (Codex) or
`CX_NATIVE_WORKFLOW_CLAUDE_KILL` (Claude) SIGKILLs the exact native launcher at a
recovery window. `intent` kills after the intent is saved but before the native
start. `child-done` kills after child completion but before the parent result.
`commit` and `commit-lock` kill during the writer commit and need a writer case.
`review` kills during coordinator review. Refusal windows then require ordinary
recovery to refuse and `--abandon-native` to succeed after the owner reaps
leftovers. `review` requires recovery and a continued run to complete;
see [the validation limits](CX25-VALIDATION.md#configured-two-worker-native-batches).

`node tests/workflow-parent.cjs` checks optional parent delivery with fake Unix
native transport, including actual process kills and no uncertain queue replay.
`node tests/workflow-parent-current.cjs` adds fake native-process/package drift,
real local peer refusal and public current/start preflight checks.
`node tests/workflow-parent-claude.cjs` covers the finite managed Claude owner
broker and tagged parent backend with disposable Linux process/Unix-peer fixtures.
It requires an existing Python3 and no native CLI, provider or account login.
`CX_NATIVE_WORKFLOW_CLAUDE_OWNER=1 node tests/workflow-parent-claude-managed-native.cjs`
is the separate opt-in source-managed owner/broker/receiver test. It uses existing
Claude 2.1.358, synthetic profiles and a loopback provider. Registration comes from
an authenticated native fixture hook, with built-in tools disabled; this is not
interactive tool approval or live subscription evidence. Default execution skips.
Use `--check-fixtures` for metadata, known fixture setup and process-control
checks without a native CLI or provider. Both extracted editions include its
managed hook/TUI helpers as well as the original raw-native helpers.
`CX_NATIVE_WORKFLOW=1 node tests/workflow-parent-native.cjs` exercises the actual
Codex explicit remote TUI and current-owner default daemon against disposable
loopback providers; it also runs the embedded negative. The current cases can be
run separately with `CX_NATIVE_WORKFLOW=1 node tests/workflow-parent-current-native.cjs`.
They invoke public `parent register --current` from an actual native owner tool,
not a driver-injected thread ID. Tests use existing binaries and fixture-only
native updater-disabled configuration/local package copies, never live accounts.
They do not establish automatic app discovery, live image or host socket mapping.

`CX_NATIVE_WORKFLOW_CLAUDE=1 node tests/workflow-parent-claude-native.cjs`
is a separate opt-in transport feasibility test, skipped by default. It requires
existing Claude Code 2.1.358, Python3 stdlib and the bundled renderer. Use
`CX_NATIVE_CLAUDE=/path/to/claude` to select that existing binary and `CX_TEST_TMP`
for an executable temporary directory. Fresh profiles and a synthetic loopback
provider exercise native async Stop-hook exit 2 versus exit 0, exact notice
UserPromptSubmit/completed-Stop joins, ordinary owner continuation and an unsent
draft. No permission-mode override, login or production hook installation occurs.
`node tests/workflow-parent-claude-native.cjs --check-fixtures` runs only pure
metadata and rendered-setup checks without a native CLI or provider. Both entries
work from extracted editions without Git metadata. These raw-native cases are
separate from [managed Claude delivery](WORKFLOWS.md#managed-claude-owner-delivery)
and its [validation limits](CX25-VALIDATION.md).

- **Launcher, paths, mounts, installation:** run `smoke.mjs`; use live Docker
  verification for changed container/mount behavior.
- **SSH transport, framing, handoff:** run `ssh_bridge.py` and `remote-client.mjs`.
  Keep one command owner, bounded output, and explicit unknown outcomes.
- **Terminal rendering/input:** run `screens.py` and `ssh_bridge.py`; use tmux
  checks when available, then test affected behavior in the real terminal.
- **MCP:** run `mcp.mjs` and `ssh_bridge.py`; rebuild the image when adapter
  sources or dependencies change. Do not edit the lockfile manually.
- **Slurm:** run `slurm_setup.py`, `ssh_bridge.py`, and `mcp.mjs`. Use fixtures
  routinely; live CPU/GPU allocation needs explicit authorization.
- **Documentation/packaging:** check local links and `git diff --check`; run
  `node scripts/docs.mjs --check` and generate a wiki preview. Run `smoke.mjs`
  when changing distribution files or scripts. See [wiki publication](GITHUB.md#wiki-publication).

The [maintenance guide](MAINTAINING.md) explains coverage and live checklists.
A skipped test is not a pass. Record the environment and limits of validation.

<a id="compatibility-and-failure-behavior"></a>

## 🔒 Compatibility and Failure Behavior

Preserve installed and portable paths, saved settings, and local operation
without SSH dependencies. Do not silently weaken mounts or copy credentials
into releases. Changes to mounted individual files must support in-place edits.

Remote commands run in a stateful shell. Authentication stays with the user.
Poll tracked IDs after timeouts; never replay uncertain commands through another
transport. Readiness must match the Slurm job ID and startup token; check the
physical hostname separately. Remote mounts stay on the initial login host.

<a id="github-titles-and-names"></a>

## 📄 GitHub Titles and Names

Use standard English title case for human-facing GitHub issue and pull request
titles, rule/ruleset names, workflow and job display names, and release titles.
Capitalize the first and last words and major words (nouns, pronouns, verbs,
adjectives, and adverbs). Keep articles, coordinating conjunctions, and short
prepositions lowercase unless they start or end the title. Do not simply
capitalize every word. Preserve acronyms and established spelling such as
`SSH`, `MCP`, `GPU`, `GitHub`, `Codex`, and `cx`.

Examples: `Fix SSH Session Switching`, `Add Support for Remote Files`,
`cx Main Protections`, and `Offline Checks`. Preserve any issue-template prefix,
such as `[Bug]: Fix SSH Session Switching`.

This convention applies to display text. Keep branch names, labels, file paths,
command names, and machine identifiers in their existing conventions. When
renaming a workflow/job or ruleset, update matching required-check contexts,
setup-script lookups, examples, and documentation together. Do not rename
existing GitHub objects solely as part of an unrelated change.

<a id="documentation-and-releases"></a>

## 📚 Documentation and Releases

Keep examples generic; site-specific functions and scheduler policy belong to
the server. Document new options in help and `docs/USAGE.md`, setup changes in
`docs/INSTALL.md`, and architectural changes in `docs/ARCHITECTURE.md`.
Add distribution files to the package allowlist. Update `VERSION` and release
references only when preparing a requested release. Follow the
[release checklist](GITHUB.md#release-checklist); never publish a used portable bundle.


<a id="session-menu-development"></a>

## 💬 Session Menu Development

`bin/cx_sessions.py` owns the menu model, saved pane, keyboard actions and bounded
asynchronous worker. `bin/cx-session-supervisor.py` reuses the PTY/screen plumbing
for local sessions without invoking SSH or loading its configuration. The SSH
supervisor retains its existing transport and calls the same menu controller.
Opening the menu changes display/input routing, not remote focus/readiness.

`container/cx-session-menu.mjs` runs as a history-only, network-disabled utility,
reusing `cx-sessions.mjs` for deletion and `cx-codex-resume.mjs` for native RPC.
Keep mutation requests bound to an explicit CLI/UUID. Never replay an initial
task during handoff, kill a potentially busy assistant to switch, or infer an
active ID from recent history. Recheck remote ownership at handoff, not just at
selection. Switching preserves the prior process and restores existing PTYs;
keep background reads, resize, exit cleanup and Claude writer leases paired. Idle ready allocations remain owned by the same bridge.

Run `session-menu.mjs` for native pagination/naming and history safety fixtures;
`CX_NATIVE_HISTORY=1` adds real Codex naming/discovery with a disposable rollout
and no provider requests. The native test also checks repeated helper launches
and repair of an old temporary path in a disposable Codex database. Keep the
menu's Codex home at the same container path as managed assistant homes for
listing and deletion. The native regression also lists active/archived chats,
recreates an empty helper home, and verifies native deletion and SQLite cleanup
without removing an unrelated conversation. Only
repair paths from the old menu layout with a verified full ID and guard updates
against concurrent changes. `session_menu.py` covers keyboard/modal routing,
cursor preservation, Unicode, resize, clean/failed/busy handoff, helper startup failure, retained
allocation identity and a real local PTY draft-restoration check. Run existing
screens/SSH/removal/account suites after changing those seams. Fixtures do not
establish real Docker, Claude live resume, Windows Terminal selection/paste or
site scheduler behavior. See `docs/CX7-VALIDATION.md` for remaining live gates.

The resume-style menu uses a local filtered view keyed by CLI/UUID. Search never
reads chat previews. Keep internal-source filtering separate from display names;
F2 explicitly requests reviewer/subagent rows and labels them. Test search-mode
key isolation, filter/sort/density changes and narrow layouts in session_menu.py,
and native request/source filtering in session-menu.mjs. Native helper mutations
retain exact IDs even when the visible list is filtered.

<a id="mcp-image-startup-checks"></a>

## 🌐 SSH Adapter Startup Checks

`container/cx-mcp-check.mjs` uses Node built-ins to start the installed server,
initialize MCP and list the required tools within five seconds. The host
launcher mounts this helper into a network-disabled, read-only container as the
same UID/GID as the assistant, without profiles, credentials or a bridge mount.
It probes the actual installed server and SDK; it does not use source code as a
fallback or execute a remote tool. Diagnostics distinguish missing/unreadable
code, loader failures, protocol failures and timeout, retaining bounded stderr.
`--no-ssh-mcp` skips the probe and keeps the command-line bridge.

Run `node tests/mcp-preflight.mjs` for non-root permission, dependency/syntax,
handshake, timeout, bounded-output and simulated-status fixtures. Under root,
the unreadable-file fixture is explicitly skipped. Existing MCP tests retain
tracked-command routing/restart coverage. Fake-Docker launcher tests do not prove
image permissions or native CLI tool use.

On a consenting local Docker host, run `./scripts/verify-mcp-image.sh --build`.
It builds a disposable image from MCP files forced to 0600, checks root-owned
read-only code as UID/GID 23456, verifies discovery/status against a disposable
bridge, and tests deliberate installed permission/load failures. It also runs
installed and portable launchers for Codex and Claude with `--version`, exercising
preflight without provider login or model requests. The disposable image and
fixtures are removed afterwards. Without `--build`, it tests `CX_IMAGE` and does
not establish resilience to restrictive source modes. Native CLI tool-use and
live provider/SSH checks remain separate.

Run `CX_NATIVE_MCP=1 node tests/native-history.mjs` to verify that real Codex
and Claude binaries discover and call `ssh_status` through the source adapter.
The test uses disposable homes, a loopback model simulator and a Unix-socket
bridge fixture. Set `CX_NATIVE_CODEX` or `CX_NATIVE_CLAUDE` to select binaries.

Run `CX_NATIVE_CONNECTION=1 node tests/native-history.mjs` for the connection
diagnostic with native binaries and loopback providers. The fixture exercises
both providers and uses synthetic credentials with disposable history.


<a id="issue-workflow-checks"></a>

## 🤖 Issue Workflow Checks

`node tests/workflow-native-spawn.cjs` covers the opt-in Codex native dispatch
guard, exact durable consumption, bounded invocation trust composition, native
completion metadata and no-replay recovery. It needs no native CLI/provider.
`tests/workflow-native-spawn-native.cjs` skips by default. Set
`CX_NATIVE_WORKFLOW_DISPATCH=1` for the actual Codex0.180.0 source-adapter fixture
with disposable profiles and a synthetic loopback provider; use
`CX_NATIVE_WORKFLOW_DISPATCH_CASE=interrupted` or `nested` for its separate bounded
SIGKILL/recovery and native depth cases. Python3 stdlib supplies the subreaper.
Use `node tests/workflow-native-spawn-native.cjs --check-fixtures` for offline
supervisor exit/cleanup reporting, and run the supervisor Python fixture with
`--check` for deterministic fresh-process visibility/reconciliation checks.
These commands use disposable control processes without a native CLI or provider.
There is no login, profile config write or permission override. Test fixtures
do not establish subscription entitlement or live host/image support.

`node tests/workflow-native-claude.cjs` covers Claude guard/protocol admission,
effective hook composition, concurrent consumption, native lifecycle joins,
foreground completion and no-replay recovery offline. The source fixture
`tests/workflow-native-claude-native.cjs` skips by default. Set
`CX_NATIVE_WORKFLOW_CLAUDE_DISPATCH=1` for Claude 2.1.358, disposable profiles and a
loopback provider through the public workflow/source adapter. Optional
`CX_NATIVE_WORKFLOW_CLAUDE_CASE=nested|interrupted|rewrite` selects recursive
refusal, exact native SIGKILL/recovery, or matching-hook refusal before any prompt.
It reuses the corrected process supervisor/reporting helpers. Native denied-Write
policy stays selected; a denied tool may be omitted from native tool definitions.
No permission bypass or permission-allow hook is added. These analysis fixtures
do not establish ordinary native write/commit permissions or subscription tiers.

`node tests/workflow-queue.mjs` runs one unattended queue in which nearly every issue meets a
problem: lost connections, answers that CX cannot read, files left by reviews and checks,
refused and lost GitHub requests, a dead worker, and a person who merges or closes a pull
request. The scheduler, the workflows, Git and the worktrees are real. GitHub, Codex and the
clock are simulated by `tests/fixtures/queue`. If a queue stops for a new reason, add it there
first. With the argument `machines`, GitHub gives some checks no machine for a while.
`CX_QUEUE_TEST_KEEP=1` keeps its folder. It needs `curl`.

Run `node tests/workflow.cjs`, `node tests/workflow-github.cjs` and `node tests/watch.cjs`. `node tests/workflow.cjs WORDS` runs only the tests whose name contains the words. Use `CX_NATIVE_WORKFLOW=1 node tests/workflow-native.cjs` for real Codex and Claude loopback event-to-action checks. Set `CX_TEST_TMP` to an executable temporary directory if `/tmp` is mounted noexec. No subscription login or dependency installation is involved. See [CX-25 evidence and open gates](CX25-VALIDATION.md).

`node tests/workflow-sessions-integration.cjs` retains its 27 integration checks
and then runs three joint watcher/consumer interruption checks. The latter also
run separately with `node tests/workflow-joint-restart.cjs`, including from an
extracted archive without Git metadata. They require Linux `/proc`, existing Git
and Python3 with its standard library subreaper support; native commands are fake.
The original runtime-spawned watcher and consumer are killed at selected durable
delivery boundaries, explicitly recovered, and checked for stable event identity,
one resumed handoff, stopped pause/cancel and exact child cleanup. No live provider,
GitHub, SSH or Docker transport is used.

<a id="optional-live-github-read-check"></a>

## 🧪 Optional Live GitHub Read Check

On a Docker host, build the current image with `./bin/cx --build`. Export a
read-only `GH_TOKEN` for a repository you maintain, with access to contents,
pull requests and Actions. Run `bash scripts/verify-github-reads.sh OWNER/REPO`
manually. Set `CX_IMAGE` to select a different local build. This check stays
outside CI and routine tests. It uses GET requests through the installed
workflow and watcher, including a missing branch, and reports request labels
and statuses without response bodies. A handled permission denial exercises
error parsing only. Unexpected responses or parser failures give a nonzero exit.

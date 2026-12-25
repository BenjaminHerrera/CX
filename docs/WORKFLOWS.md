# Issue Workflows Preview

`cx-workflow` runs a scoped local task in a private Git worktree with one native
persistent coordinator conversation and one implementation worker at a time.
The runtime resumes that coordinator only; implementers receive a focused brief
and accepted project decisions. The default uses independent native exec/print
conversations. The [Codex native worker preview](#codex-native-worker-preview)
dispatches a literal no-history child through that same coordinator.
It uses the selected native CLI/profile and login, without extracting credentials
or calling provider APIs. It never switches provider or billing automatically.

This is a partial CX-25 preview. Live host validation, automatic main-conversation delivery and subscription
entitlement validation remain open. Managed Sessions group participants and
provide bounded unread notices; these do not prove an idle parent model turn.
Use `Refs #25` for this work. A local workflow completes with reviewed artifacts; a GitHub workflow can publish
a draft and merge only under its accepted scoped authority. This feature branch
still does not establish completion or closure of the entire CX-25 issue.

## Plan Multiple Issues

From the repository root, run `cx-workflow issues 40 41 42 --authorize` to
post a public dispatch plan on each issue and run the issue presets in order.
Add `--dry-run` to stop after posting the plan. Add `--background` to detach
the dispatcher inside this container. It stops when the container stops.
The log is in `batches/ID/consumer.log` under the workflow home.

On the host, select the same managed account and project when resuming.

```bash
cx workflows issues 40 41 42 --project . --cli codex --account alpha --authorize --background
cx workflows list --batch ID --json
cx workflows watch --batch ID
cx workflows issues --resume ID --project . --cli codex --account alpha --authorize --background
```

Host batches run in one foreground container. With `--background`, the host
detaches the launcher, keeps its brokers running and returns the batch ID
and a private log path. Check that log before retrying an uncertain launch.
Use the full ID from the selected project for list and watch. These views
show outcomes, skipped prerequisites, rounds and recorded role totals per
issue and overall. Input, output and cached tokens are separate. `wallMs`
sums role durations in milliseconds. Unknown measurements appear as `?`
or JSON `null`. Press `q` to exit a live watch.

Use `cx workflows status ID PROJECT` with the batch ID for the same JSON
report as `list --batch ID --json`. Each issue includes its merge commit or
input question when available. Token totals count input plus output.

For delivery to an eligible dispatching session, start inside CX with
`cx-workflow issues 40 41 42 --authorize --background --parallel --parent-current`.
An explicit Codex `--parent-target FILE` also works in place of
`--parent-current`. One receiver handles the batch. As issues finish, block
or need input, CX saves a combined report and queues updates in order.
Each notice prioritizes changed issues within the 1,000-byte transport limit.
Use `cx-workflow status ID` for the full report. Parent controls take the
batch ID. After interruption, inspect `cx-workflow parent status ID` and
follow the parent recovery instructions before restarting the receiver with
`cx-workflow parent run ID`. Resuming the scheduler preserves the queue and
delivery history. If the receiver has exited when you change a child, use
`cx-workflow parent run ID` again to drain new notices. An uncertain send
requires reconciliation.

Use the child workflow ID and project with `cx workflows status`, `events`,
`cancel`, `revise`, `recover` and `cleanup`. While the launcher runs, host
controls use its container. After exit, status and events read saved records.
Changes use a temporary launcher with the original managed account and take
the batch lock. Cleanup checks terminal state and leaves the shared container
to Docker for automatic removal. After revision or recovery, resume through
`cx-workflow issues --resume ID --authorize` with the batch ID. Individual
`revise --resume` and `recover --container-gone` are unavailable for children.

Each launch reads the latest default branch and resolves the issue preset
again. Shared modifiers such as `--no-merge` and `--stop-at draft-pr` apply
to every issue. If an issue fails, blocks or stops before merging, CX skips
its dependents and continues independent work.

Use 2–20 distinct numbers from the same repository. The planner
orders issues by in-batch dependencies from body text, unchecked tasks and
GitHub blockers. It estimates overlap using file references and tracked paths.
The estimate ignores common test commands, read-only references and files
described as unchanged. Plan comments name likely shared paths. Review the
estimate for missed or ambiguous references. An owner can explicitly use
`--parallel --ignore-overlap` to bypass file overlap waits for the batch.
Dependencies still require a successful merge. The scheduler still updates
and rechecks each PR before merging.

At launch CX records the batch ID, child base commit, dependency and overlap
outcomes and merge SHAs for merged predecessors. Coordinators use this record
during planning and review. The dispatcher has already enforced in-batch
ordering. Issue comments cannot override the record. Coordinators still ask
about unmet or unverified dependencies outside the batch or missing from the plan.

The dispatcher prints a batch ID before posting. Use
`cx-workflow issues --resume ID --authorize` under the same account after
interruption. It verifies uncertain comments against GitHub before continuing
and refuses to replay missing or ambiguous writes. If dispatch stopped before
saving the first child state, resume reuses the reserved workflow ID only
when task ownership and the remaining files are consistent with initialization.
Missing state without a reservation or conflicting evidence requires manual
reconciliation.

### Stopping and resuming a batch

A single batch issue cannot be paused. Before updating CX or rebooting,
check the batch with `cx workflows watch --batch ID`. Wait for active reviews,
pushes and merges to finish when possible. Use Ctrl-C for a foreground batch
or `docker stop CONTAINER` for its service. Allow shutdown to finish before
updating or rebooting. Keep the project, workflow store and account intact.

After restarting, run `cx workflows issues --resume ID --authorize --background`
on the host or `cx-workflow issues --resume ID --authorize` in the container.
Use the batch ID. CX reports each idle issue it continues after checking its
recorded shutdown, worktree, session ownership and fresh GitHub evidence.
This includes issues waiting for a merge turn or polling GitHub.

A forced kill, unresolved lock, active action, uncertain write or changed
worktree requires inspection. Independent parallel issues can continue.
Inspect the affected child's status and events, reconcile the operation,
then use `cx workflows recover CHILD_ID --reconciled` on the host or
`cx-workflow recover CHILD_ID --reconciled` inside CX. Resume the batch
again after the scheduler exits to pick up recovered issues.

Batch records live under
`batches/ID` in the private workflow home. The dispatcher uses Linux `flock`
to exclude a second writer.

For batch PRs the coordinator requests a regular merge after acceptance.
Resume through the batch dispatcher to grant a merge. It checks the
reviewed head, required checks and current default branch under a repository
lock shared by batches in the same workflow home. If another merge has an
unknown outcome, reconcile the workflow named in the error before resuming.
A stale branch also stops the merge.

### Parallel Dispatch

`cx-workflow issues 40 41 42 --parallel --max 2 --budget 200000 --authorize`
runs up to two independent children concurrently and saves the token
limit with the plan. Without `--parallel`, dispatch remains sequential with the
recovery behavior above.

The requested limit defaults to two. Set `maxParallel = 3` in the host
`CX_WORKFLOW_DEFAULTS` TOML file or the default branch's `.cx/workflow.toml`.
The repository setting takes precedence over the host setting. Explicit
`--max N` takes precedence over both. Valid limits are 1 through 20.

In parallel mode an interrupted child holds back dependents and issues
with likely file overlap. Unrelated issues can continue. CX defers new
starts when the one-minute load average reaches the host CPU count and
checks again every two seconds. The optional positive integer `--budget`
stops new starts when recorded input plus output tokens reach the limit.
Cached counts are separate and unknown counts contribute nothing. Running
work can exceed the budget. Neither guard cancels a running child. Use
`list --batch ID` or `watch --batch ID` to see skipped issues and reasons.

For open PRs authorized to merge, CX reads the current base branch tip
even while waiting for CI. The PR's reported base SHA can stay fixed after
someone merges another PR. Batch and single-issue workflows merge the
updated tip locally, repeat local checks, push, and require fresh review
and CI on the new head. This works with or without a rule requiring
up-to-date branches. A manual brief needs push authorization to update
the PR. CX checks the tip again before merging, under the batch merge
lock for scheduler-managed PRs.

Each PR allows ten catch-up attempts before CX asks the owner how to
proceed. A clean update gets a new review number without using a correction
round. Conflicts go to a bounded implementation round. An exhausted
correction budget requires an owner decision.

When GitHub reports a blocked or unstable PR, CX checks CI and reviews
again and records missing checks, requested changes and approval counts
for the current head. Unknown mergeability triggers retries with delays
up to two minutes, even without new watcher events. If GitHub keeps
reporting a branch as behind for six reads after Git confirms it already
contains the current tip, CX asks the owner to inspect the branch rules.

Use `cx-workflow cancel BATCH_ID` to stop admission and request child
cancellation. Check individual workflow status for interrupted actions
or uncertain writes requiring reconciliation. Restarting a failed issue
with `issue NN --restart --authorize` retains its batch and requires
the scheduler lock. CX inherits the batch options and rejects changes to
the planned stop rule. If a restart is interrupted, resume the batch to
reconcile ownership. CX keeps the previous workflow if ownership has yet
to change and adopts the prepared replacement once ownership has changed.

For a batch member, host `cx workflows issue NN --restart --authorize --background`
keeps the scheduler in a detached host launcher. CX checks the service identity
and scheduler lock before returning the batch ID. If startup is unconfirmed,
inspect the launcher log and batch status before acting. Host list, status and
watch show stopped work and the resume command when the scheduler lock is free.
After reconciliation, run `cx workflows issues --resume ID --authorize --background`
in the original project with the same CLI and account. Avoid repeating the restart.

In managed Sessions, expand the original dispatching conversation to see
its coordinators. Each batch workflow shows the first eight characters of
its batch ID. Search by the full batch ID to filter the tree. Resuming from
another conversation keeps the original grouping. If CX could not identify
the original caller or it is absent from the view, workflows appear under
their own headers. Grouping does not register a parent delivery target.

## Start From a GitHub Issue

“Implement #33, use cx-workflow” authorizes the preset described below.
From the host, `cx workflows issue 33 --project DIR --authorize` starts a
background service with the managed automation default. Select a specific
account with `--cli codex --account NAME` or the Claude equivalent. Configure
GitHub access as for other managed workflows. The host has no parent chat.

Inside an eligible CX owner session, run this from the repository root.
Omit `--parent-current` for manual status delivery.

```sh
cx-workflow issue 33 --authorize --background --parent-current
```

Use `--project DIR` to select another checkout and `--repo OWNER/REPO` to
verify its GitHub origin. The command resolves the latest default branch
commit, reads the open issue and comments, and starts one coordinator. Its
first turn writes a brief using the discussion, repository instructions and
linked repository Markdown files at that commit. Ambiguous scope or missing
testable acceptance criteria block publication and implementation. Inspect
`cx-workflow status ID` for the question and use an authorized narrative
revision to clarify scope before resuming.

**Authorization includes a public issue comment** containing the validated
brief, checks, plan and override sources. Keep commands and descriptions
suitable for public posting. The private workflow record retains the brief
and write journal. An uncertain post requires reconciliation. CX looks for
the exact comment before continuing. With `--dry-run`, the workflow pauses
after posting. Use `cx-workflow resume ID` only after the owner agrees.

The default authorizes implementation, checks, push, draft PR, regular merge
and issue closure after review and required checks. Sessions are archived on
success. CX uses `feature/cx-NN-<slug>` for BenjaminHerrera/CX and
`cx-workflow/NN-<slug>` elsewhere. Local checks use the offline script through
`cx-env run --` when available, otherwise recognized test commands from
required CI jobs. Plain test steps such as `run: node test.js`, `run: npm run test:unit`
and `run: node scripts/run_tests.js` have source
`ci`. Discovery skips actions, shell expressions and steps that depend on
secrets, services, matrix expansion or environment settings. If no local
test is available, supply one with `--check 'unit=node test.js'` to continue.
The docs check runs when available and the diff check always runs.

The issue comment summarizes the objective, acceptance criteria, actions,
checks, stop rules and override sources. Expand **Full brief (JSON)** to
inspect the complete plan.

The issue preset uses the CX container as the Codex isolation boundary
(`sandbox = "danger-full-access"`). Claude uses `permissionMode = "acceptEdits"`
and still needs shell permission in the selected profile. Both use native
dispatch with authorized workflow hooks. The plan records these settings and
their sources. Before reading the issue in the first coordinator turn, the
service checks shell execution with a one-minute read-only digest challenge.
A completed probe with a missing or incorrect digest ends the workflow as
`failed` before any GitHub write. An interrupted probe or unresolved native
action requires explicit recovery, even after cancellation.

Use `cx-workflow issue NN --authorize --restart --background` to replace a
cancelled or failed preset for the same issue. Cancel a blocked run first.
Active runs, recovery states and unresolved GitHub writes prevent restart.
The new workflow records `restartOf`, preserves the prior worktree and starts
a fresh local branch at the discovered base. Keep the same GitHub branch
name (use the `branch` override if the title changed). CX reuses that name
without deleting or force-pushing an existing branch. Reconcile divergent
published commits before restarting.

### Issue Overrides

Higher priority wins in this order.

1. Explicit owner modifiers passed as JSON through `--owner`.
2. Flags such as `--no-merge`, `--stop-at draft-pr|review|merge`,
   `--cli codex|claude`, `--max-rounds N`, `--keep-sessions`,
   `--check 'unit=npm test'` and `--dry-run`. Select the matching CLI session.
3. Explicit issue process notes such as “don't merge” or a fenced
   `cx-workflow` TOML block.
4. Committed `.cx/workflow.toml` at the resolved base.
5. Host TOML defaults selected by the absolute `CX_WORKFLOW_DEFAULTS` path.
6. Built-in defaults.

Owner JSON and project or host TOML can set the matching `sandbox` or
`permissionMode` from the manual brief choices below and `dispatch` to
`"independent"` (omit worker hooks) or `"native"` (authorize them).
Issue text cannot change these execution permissions.

For example, set `maxRounds = 7` and `sensitivePaths = ["infra/"]` on separate
lines in the project file. Checks accumulate by name. Only explicit owner
or issue instructions can lift standing exclusions for releases, version
changes, wiki publication, deployment, CI or repository settings and
security-sensitive paths. Issue notes cannot supply executable commands.

Use `--owner '{"closeIssue":false}'` for “don't close the issue” or
`--owner '{"docs":false}'` for “skip the docs check”. The draft stop completes
on a confirmed draft at the approved commit. The review stop (`--no-merge`)
waits for CI and coordinator review. The merge stop leaves the issue open.
CX pushes and opens the draft after the first implementation round that
adds a commit beyond the accepted base. If any round leaves HEAD unchanged,
CX stops and asks what to implement before publishing. If GitHub rejects
the draft with HTTP 422 because there are no commits between branches, CX
records the rejection and sends the implementer back for a new commit within
the correction limit.

A fresh reviewer on the same CLI
inspects each HEAD and runs temporary acceptance tests. Each round has one
journaled PR comment. Only concrete wrong output, failing tests or cited rules
block. The next reviewer receives a ledger of open, fixed-with-evidence and
withdrawn findings. A fresh coordinator checks scope and each requirement after
CI passes. For one low-risk file with up to ten changed lines, automatic acceptance
requires explicit full coverage, a named passing runtime test and its observed
assertions. PR feedback persists through waits and revisions and requires fresh
acceptance. The report records eligibility and use. Pending CI waits for results.
Failed checks go to the implementer for correction.

Five rounds are allowed by default. A stalled second round, three distinct
consecutive failures of one required check, or sensitive changes such as SSH,
authentication, packaging or workflows require dispatcher input. This includes
the MCP server, remote watch client and host launcher, and Slurm setup. Extend the
sensitive path prefixes with `sensitivePaths` in `.cx/workflow.toml`.
The journal records wall milliseconds and available input, output and cached
token counts per model action. Role totals appear in status, JSON listings
and watch. Missing counts stay unknown.

### Issue Reports

Read `issueReport` with `cx workflows status ID [PROJECT]` or
`cx workflows list [PROJECT] --json`. It includes outcome, PR number,
confirmed merge SHA, completed implementation rounds, latest local check
counts, CI success, failures and decisions needed. Blocked work and recovery
include a question. Reconcile uncertain writes before recovery.

For both issue presets and manual `start --brief` workflows, the coordinator
receives the implementer handoff during review. CX keeps the latest handoff
in `implementationReport`. On completion, failure or cancellation, CX rebuilds
`report` from terminal evidence as a serialized `issueReport` with the outcome,
merge SHA, required checks and API source (`checks` or `actions`), rounds,
measurements by role, cleanup outcomes and outstanding questions. Read status
for full details when the parent notice is shortened.

Use the parent delivery options below to send bounded JSON notices to the
dispatching session. Notices include the first failure and question, shortened
to fit the transport. Check status for details. A dry run asks before work
begins. Without a registered parent, inspect status or Sessions manually.

## Start a Local Task

Save a private JSON brief outside the project, for example:

```json
{
  "task": "fix-local-parser",
  "objective": "Handle empty parser input",
  "repository": "/workspace/main",
  "base": "HEAD",
  "platform": "codex",
  "scope": ["Handle empty input and add a regression"],
  "exclusions": ["No release or remote writes"],
  "constraints": ["Preserve existing nonempty input behavior"],
  "acceptance": ["Empty input returns the documented result", "Regression passes"],
  "decisions": [],
  "actions": ["implement", "check"],
  "checks": [{"name": "regression", "argv": ["node", "tests/parser.mjs"]}]
}
```

Use `cx-workflow validate --brief FILE` to inspect the resolved base and original
applicable instruction manifest without creating state or launching agents.
Discuss and refine the brief first. Only explicit owner authorization permits
`cx-workflow start --brief FILE --authorize --background`. Without `--background`
the runtime runs in the foreground. `task` is a stable repository/task identity;
a second start is refused. Use the existing workflow identity for continuation.
The accepted brief, resolved base SHA and new identity are printed and persisted.

To stack a task, add `"reuse": {"workflow": "<previous UUID>"}` to the new brief
and set `base` to the previous accepted commit. Keep the source worktree or its automatic
cleanup snapshot until the new start succeeds. The source must be completed or cancelled, idle, owned by
you, in this project and repository, and clean in tracked files at that commit.
CX copies Git-ignored files using reflinks where available, with independent
file copies otherwise. Ordinary untracked files stay behind. CX preserves relative
links inside the checkout. CX skips external and broken ignored links
(including interpreter links) and CX test scratch directories. The reuse
or cleanup journal records skipped counts by category. Build products with embedded absolute paths may still need
rebuilding. Inspect `reuse` in status and
`worktree-reuse` in events for the source and file count. To permit a fresh
start if staging fails, set `"optional": true` inside `reuse`. CX records the
fallback reason. Checkout conflicts still stop initialization.

Set `"cleanup": "on-success"` to archive workflow conversations and remove
the stopped service after acceptance (after confirmed merge if authorized).
The default is `none`. Export `CX_WORKFLOW_CLEANUP=on-success` before launching
cx to set a host default. The host accepts only `none` or `on-success`.
Explicit brief values take precedence. Permanent conversation removal requires
`"cleanup": "on-success-delete"` in the brief.
Rebuild the image for these helpers. Failed, blocked, cancelled and uncertain
workflows retain their resources.

CX removes the clean workflow checkout and local branch only with publication
evidence for the accepted commit. It first copies ignored files into the
workflow's private `artifacts` directory so later stacked starts can still
use `reuse`. Unsupported artifacts or an unpushed commit leave the checkout
in place. Check `cleanup` in status for retained work and conversation outcomes,
and `cleanup-service` in events for host removal. The workflow store, snapshot
and journal persist. Inspect unverified outcomes before manual cleanup.

Change `platform` to `claude` when the main session uses Claude. An optional
`model` uses the selected profile's actual entitlement. Optional `sandbox` (Codex: `read-only`, `workspace-write`, `danger-full-access`)
or `permissionMode` (Claude: `manual`, `acceptEdits`, `plan`, `dontAsk`) records
an explicit native policy. Omission uses native profile configuration; parent
per-launch permission flags are not inherited. Optional `profile` selects a named
Codex configuration profile; native account storage still comes from `CODEX_HOME`. A writer, whether the default implementer or a native worker, may commit its own
changes, but ordinary permissions often cannot.
Its issue worktree is a linked worktree whose index and objects live under the
main repository's `.git`, outside the worktree:

- Claude `acceptEdits` lets the worker edit, but `git add` and `git commit` need
  approval that a non-interactive worker cannot give.
- A Codex `workspace-write` sandbox cannot write that Git directory.

CX does not widen native permissions. Instead, after an implementation action
is proven complete, the CX runtime, which runs outside the native sandbox,
commits what the writer left uncommitted. An action is proven complete when:

- **Default implementer** (no `workers`): the native CLI exited 0 with a parsed
  successful final result (a Codex agent message with no failed turn, or a
  Claude `success` result), the action was not interrupted, and the runtime has
  saved its result record, `implementer-<action>.json`, before committing.
- **Native worker**: its completion proof is verified (and, for a batch, saved as
  `proven.json`).

The runtime commit:

- It stages exactly the listed paths as raw bytes, never `-A` or `.`.
- It refuses symlinks, gitlinks, type changes, unmerged and unsafe paths.
- In a batch, it accepts only the writer's owned paths.
- It commits with `--no-verify`, `core.hooksPath=/dev/null` and fsmonitor off.
  Workers can edit tracked hook scripts, and those must not run outside the
  sandbox. The workflow's required checks are where project checks run.
- It uses the repository's configured `user.name` and `user.email`; it never
  invents one.
- It records a `runtime-commit` event and `lastRuntimeCommit` in `status`. The
  coordinator then reviews an ordinary new HEAD.

It never commits on interruption, abandonment or cancel, or for an unproven
completion. A refusal, including a missing identity, stops in `needs-recovery`
with the reason. After the owner fixes the cause, ordinary `recover --reconciled`
retries the commit for that proven completion, from the saved result record or
proofs, and returns to coordinator review without re-running the implementer. A
result record that no longer matches the action, revision, start head, session
or brief refuses recovery. A repeated refusal writes nothing. Without a record
(for example, a crash before the CLI finished), recovery commits nothing and
the owner commits or cleans the work. This runtime
never silently bypasses approvals. No API key is required
by the runtime; actual native login, organization and CLI restrictions still apply.

The packaged `cx-workflow` skill is installed in both native profiles on launch.
Existing project instructions are preserved. Rebuild the image for this feature;
older Codex configurations should incorporate the short workflow guidance from
`config/config.toml` or load the skill directly.

### Check environment

For CX repository work, the recommended brief check is
`bash scripts/offline-checks.sh all`. Use
`{"name":"Offline checks","argv":["bash","scripts/offline-checks.sh","all"]}`
in the checks array. Setup requires tmux on PATH and may need registry access
to install the locked MCP test dependencies. If tmux is missing, setup fails
before running tests. Provision it outside the workflow. See the
[development guide](DEVELOPMENT.md#local-setup) for focused groups.

Workers can run `cx-workflow checks` from the workflow worktree root to
reproduce the brief checks with the runtime environment and temporary directory.
It reports names and exit codes without recording evidence, changing workflow
state or granting authority. The checks themselves can still modify files.
Each runtime and worker check gets its own 1800-second limit by default. SIGINT and SIGTERM stop its process group. On a nonzero exit the worker
also prints a short redacted tail of the check output to stderr.

Brief checks inherit only `PATH`, `HOME`, `LANG`, standard Linux `LC_*` locale
settings, `TERM` and the package cache paths `PIP_CACHE_DIR`, `UV_CACHE_DIR`,
`npm_config_cache`, `YARN_CACHE_FOLDER` and `CONDA_PKGS_DIRS` when set. CX supplies `TMPDIR` in private workflow storage
outside the worktree (mode `0700`), so tests can run temporary executables even
when `/tmp` is mounted `noexec`. Implementers and native dispatchers share that
directory and retain their workflow controls. The default path is
`/cx-env/t/<workflow UUID without hyphens>`, leaving 65 bytes for Unix socket
paths. Custom workflow homes keep temporary storage under their own `t/`
directory. CX records the path and removes it on completion or cancellation
once participants have stopped. Cleanup-only recovery also handles older
workflows with an existing `tmp/` directory under their workflow ID.

Checks receive no inherited `CX_*` or credential variables. To supply an extra
setting, use an argument array like `["env", "MODE=test", "node", "test.js"]`.
Keep secrets out of briefs. Filtering variables does not restrict file access.

### Action Time Limits

Each implementation turn defaults to 900 seconds, including native dispatch.
Each coordinator review turn defaults to 600 seconds. To override both, add
`"limits": {"actionSeconds": 1200}` to the brief. The optional `limits` object
accepts `actionSeconds` (integer from 60 through 3600), `checkSeconds` (integer
from 60 through 7200) and the run and correction limits described below. For example, `"limits": {"checkSeconds": 2400}`
allows each brief check up to 40 minutes, including in `cx-workflow checks`.
A worker running checks still has to finish within its model turn. GitHub
requests and capability probes keep their separate time limits.

If a turn times out, inspect the interrupted work before recovery. To raise the
limit while stopped, update the brief and use
`cx-workflow revise ID --brief FILE --authorize` with owner authorization.

Workflow status, list, watch and batch reports show what a waiting workflow
needs, including a batch merge lease. After 15 minutes without progress CX
queues one notice naming the reason for the dispatcher. It uses the existing
parent delivery channel or retains the notice locally when no receiver is
registered. Work continues. Polling and resuming the same wait preserve the
timer and notice history. A new head or wait reason starts a fresh timer.

Set `stallSeconds` in the issue preset (including an explicit `--owner`
override), or `limits.stallSeconds` in a manual brief. Both accept integer
seconds from 60 through 604800.

Each run defaults to 12 hours. Set `limits.runSeconds` to an integer from
60 through 604800 (seven days). When time runs out, CX finishes the active
action under its existing limits and pauses before starting more work.
A review action includes its checks and verdict. Completed and blocked
outcomes stand. Use `cx-workflow resume ID` for a standalone workflow. For
a batch, use `cx-workflow issues --resume BATCH_ID --authorize` even if
the scheduler finished. This gives each expired child a fresh interval,
resumes revised or recovered work and leaves unchanged blocked children
stopped. Dispatch and scheduling have no overall deadline.

## Lifecycle and Evidence

Use `cx-workflow list`, `status ID` and `events ID` for inspectable state,
accepted briefs, bounded handoffs, check results, action IDs and errors.
For an unexpected interruption, look for `runner-stop` events. Each records
the UTC time and runner PID. The reason distinguishes a caught signal
(`SIGINT` or `SIGTERM`), the configured run deadline and a consumed control
request (`pause` or `cancel`). Concurrent signals and controls produce separate
entries. The signal handler cannot identify the sender or catch `SIGKILL`.
`pause ID` interrupts only this workflow's current action; `cancel ID` stops its
workers and watcher. Interrupted native/check process groups receive SIGTERM,
then SIGKILL after two seconds if necessary. The runtime waits for live group
members to stop before reporting the paused/cancelled state, even when the direct
CLI leader exits first. Unreconciled groups retain an explicit error. Neither removes the worktree, dirty changes, drafts or
other assistants. Managed `--background` hands the accepted identity to an independent service
container when the host socket is available; closing a view or exiting the
foreground assistant leaves that service owned by the host. Without the host
socket, the explicitly reported container-bound fallback stops when its container
or host stops. An unknown handoff never starts a second local consumer. A background process cannot survive host
shutdown.

The handoff result is saved as `handoff.json` in the workflow's directory. When
the host replies with an error, the bounded, redacted message is printed and
saved with `outcome: "host-error"`; `outcome: "unknown"` means the host did not
reply. The host launcher for each service writes its own startup failures and
the service container's exit code to `<id>.service.log` (private, at most 64 KiB)
in the workflow registry. Container output stays in `docker logs`. Host-side
service sockets are bound by a short name inside their directory, so a long
data home path does not exceed the operating system's socket path limit. Main-chat notifications are unavailable; inspect status explicitly.

After `completed`, `cancelled` or `failed`, the service journals `service-exited` and
exits cleanly once the consumer has exited, no parent notices or outbox entries
await delivery and no watcher or GitHub intent remains. Notices created without
a registered parent remain unread in Sessions until acknowledged. Registering
a parent queues those notices for delivery. Losing the registration does not
clear pending deliveries. Other workflow states
keep the service available for controls and recovery.

### List and Watch Workflows

Run `cx workflows list [PROJECT] [--json]` on the host for the current or
specified project. Use `cx workflows list --all` to include other stores under
the same environment home. Running workflows appear first. JSON includes the full
ID, project store, task, saved state, phase, worker role and ID, elapsed seconds,
check result and PR number. List and watch show the latest local results for
the recorded HEAD in `CHECK` (JSON `lastCheck`). A failed required check shows
`fail:<name>` even during fixes. Otherwise the value is `running` during checks,
`pass` after all required checks pass, or `-` before results are available.
Running workflows come first, with the most
recently updated first in each group. During review, watch shows the coordinator
and its available messages for the current action. A saved running state can outlive a crashed
service. These commands do not contact Docker or change the workflow.

`cx workflows watch [ID] [PROJECT]` refreshes running workflows every two
seconds. Supply a full ID or unique eight-character prefix to select one
workflow in that project, including a finished one. Press **q** to return.
Redirecting input or output produces one snapshot. The active action shows up
to 20 lines from the latest 4,096 characters of redacted assistant messages
as the native CLI emits them. Some CLIs buffer replies until completion or
omit nested worker messages. Earlier workflows may have no output snapshot.
Treat displayed text as private even after redaction.

On the host, `cx workflows status ID [PROJECT]` and
`cx workflows events ID [PROJECT]` read the saved state and journal directly
when the container has stopped or been removed. Status includes
`"service": "stopped"`. These reads require matching workflow identity and
owned regular files (8 MiB state, 16 MiB journal maximum).

Use `cx workflows cleanup ID [PROJECT]` to remove a stopped service container
after completion or cancellation. CX checks the registered instance label and
refuses running containers and nonterminal workflows. An unresolved GitHub
intent or uncertain write also prevents cleanup because reconciliation requires
the container. Cleanup preserves the workflow store, worktree and history.
A removed container cannot be restarted for recovery. If cancellation leaves
a preset in `needs-recovery`, inspect status and events. Verify that workers
stopped and independently reconcile every remote write, including pending
GitHub requests. Never repeat a write whose outcome is unknown. Only then run
`cx workflows recover ID [PROJECT] --reconciled --container-gone` on the host.
This confirms reconciliation in the journal and cancels the run, preserving
the checkout, history and interrupted action in storage. CX requires a matching
store and service record and an explicit missing-container response from Docker.
Busy locks, pending controls and unresolved native dispatch can prevent this
operation. After cancellation, use the issue preset's `--restart` for a new run.

A push-only workflow can wait for CI once CX confirms publication of the
reviewed commit, even without a PR.

Runtime-owned waiting calls no models during quiet periods. Optional `watch`
contains a read-only `cx-watch` source and argument array, for example
`["file", "--path", "/workspace/main/build-status"]`. The runtime starts its
own watcher and serializes events into resumed coordinator actions. External
comments are untrusted observations and never authorize scope changes. GitHub
short SHAs and CI events are hints; only actual local full HEAD/check evidence
can satisfy this preview's local acceptance. GitHub workflows instead re-fetch full PR heads, app-bound checks, run attempts
and feedback before review and merge. Watcher events never grant merge authority.

Configured checks run before each review after implementation. Acceptance requires
a coordinator verdict for the exact current commit, a clean worktree and successful
checks on that SHA. New heads invalidate prior evidence. The coordinator must
inspect the actual diff and all acceptance criteria; implementer reports cannot
approve themselves. Manual briefs allow three correction rounds by default after the initial
implementation. Set `limits.correctionRounds` from 1 to 20 to override the limit. Failures,
permission/auth/quota restrictions and malformed responses retain state for
explicit recovery. Bounds are one live native action, no recursive dispatch,
per-action and per-run limits as described above, bounded metadata reads
and bounded events. Ordinary
checks, GitHub requests and capability probes have a combined stdout/stderr limit
of 256 KiB. Native structured JSON streams have a separate hard 2 MiB limit because
they include tool events as well as the final answer. CX keeps the raw wire stream
in memory and persists only bounded final summaries, decisions and native identity
metadata in its workflow artifacts. The native CLI still owns its ordinary durable
conversation/tool history. Large
reviews should use targeted file reads and bounded diff sections. Exceeding either
limit stops the action and retains its context/ownership for explicit recovery.
Token/subscription balances are not measured. Fresh context removes unrelated
history; it does not reset quota or guarantee lower total usage.

## Codex Native Worker Preview

With rebuilt runtime code and Codex 0.178.0, add this to the accepted brief:

```json
"workers": {"dispatch": "native", "hookAuthorization": "authorize"}
```

This explicitly authorizes the CX PreToolUse guard for this workflow's native
invocations. It enables native v2 agents, limits concurrent children and depth to
one, and preserves other native configuration/trust entries. CX does not write
the profile configuration, bypass permission/trust policy, or issue an overriding
permission-allow response. Another enabled hook that could rewrite spawn arguments
is refused; unrelated hooks remain configured. Unsupported versions/platforms or
unverifiable activation refuse rather than silently falling back.

After its review verdict, the existing issue coordinator resumes in a dispatch
turn and calls builtin `spawn_agent` with the exact focused message, a unique
action task name and explicit `fork_turns="none"`. Before creation, the native
callback verifies its recorded process generation and current workflow/action,
brief, revision, head and correction reservation, then fsyncs one immutable spawn
intent. Forked/changed/recursive/duplicate calls and context-injecting follow-ups
are refused. Native settings/model selection and filesystem permissions remain
inherited; same-user application code is trusted, not isolated by this guard.

After native dispatch, only wait for the final results. Follow-up messages
are denied. After a recorded denial and observed completion of all children,
CX gives the parent 60 seconds to finish within the action limit. It then
stops the stalled launcher and still requires full native completion proof.
Missing proof requires recovery. Only the owner can authorize
`--abandon-native` after reconciliation. CX never replays the call.

Codex 0.178.0 marks the `spawn_agent` message as encrypted. With the OpenAI
service the coordinator's call can carry that message as opaque ciphertext, which
the guard and the child both receive and only the service can decrypt. The guard
then admits the call only if every other argument is exactly the authorized task
name and `fork_turns="none"`, with no added argument, and the message has the
ciphertext shape. The single-use intent and completion proof record
`messageForm: "encrypted"` and the ciphertext's digest. In that form CX proves
which call created the child, not the plaintext the service decrypts; the
coordinator's dispatch turn is trusted to copy the authorized message. A plaintext
message must still equal the authorized prompt exactly. Claude Agent inputs are
always plaintext.

When the guard refuses a tool call it writes `hook-denied.json` beside the action's
dispatch configuration: the failing check (such as `arguments`, `session`,
`consumed` or `input-json`), a fixed reason and the tool name, at most eight
entries, never tool input or prompts. If the action then fails, the workflow error
names the last denial, `status` shows `nativeDenial` and `events` has a
`native-hook-denied` entry. Explicit recovery clears `nativeDenial`.

The runtime records the actual native child UUID and protects its history before
releasing the startup gate. Native metadata must confirm its parent, null fork
origin, worktree and one completed child turn, plus a new completed coordinator
turn beyond the recorded dispatch boundary. Stable history revisions are checked
without loading child transcripts or reasoning. Native v2 `wait_agent` is only a
mailbox wake. Program checks and a separate exact-head coordinator review follow;
a dispatch handoff cannot approve or merge.

A native usage limit or authentication failure (a Codex `turn.failed` usage-limit
or 401 message, or a Claude error result with `api_error_status` 429, 401 or 403)
escalates the workflow to `needs-recovery`. It records a bounded, redacted reason, an
`escalation` record and a `native-limit` event. Work, intents and counters are
kept, nothing is retried and no other account or billing path is tried. After
the limit resets or the owner signs in again, `recover ID --reconciled` clears the
escalation and returns to review. Other native failures keep the generic reason.
A coordinator `blocked` verdict, for example a scope change or an unresolved
decision, stops without dispatch and returns to the owner as a notice. The owner
either declines with `cancel`, which keeps the work, or resolves it with an
authorized brief revision followed by `resume`.

Host controls use the service launcher to select the native adapter and
environment. Recovery and revision still refuse changed account or profile
bindings. A stopped service reports a completed, cancelled or failed workflow as
already terminal for pause, cancel and resume. Successful host controls print
one JSON line. Pause, cancel, resume, recover and cleanup confirm the operation
and workflow ID. Revision reports the revision number and status before any
optional resume. Use `status` to check progress after a request.

Pause and cancel delegate only to a live consumer with the recorded process
identity. For a live consumer, `cancel` returns a JSON receipt with
`pending: true`. Exit code zero confirms the request was queued. Check
`cx workflows status ID` for the outcome. Interrupted actions or unresolved
GitHub writes can leave the workflow in `needs-recovery`. Only a confirmed
cancellation returns `ok: true`. After a crash the service clears that consumer's lock. If a stale
lock remains, pause records the paused state directly unless the workflow
needs recovery. In `needs-recovery`, a new pause is refused. Inspect the work
and run `recover ID --reconciled` first. Recovery keeps a previously requested
pause.

CX saves the GitHub comment ID immediately after posting a brief, review or
dispatch plan. If the reply was lost, recovery checks for exactly one comment
with the expected CX marker and author. Missing, duplicate or foreign matches
leave the write unresolved. Recovery never reposts. This also works for older
briefs containing backticks and for children of stopped batches. Use
`cx workflows recover ID PROJECT --reconciled` with the child ID, then resume
through the batch scheduler. For a plan interrupted before any child started,
resume the batch to reconcile its pending comment.

When no runtime
owns the workflow, for example after a crash, `cancel` also stops that workflow's
leftover processes. Those are same-user processes that carry its marker, or that
are related to the recorded native launcher by ancestry, process group or
session. Group and session relation counts only while the launcher's PID has
not been reused. Each target's start time is re-verified before SIGTERM and again
before SIGKILL, after a bounded grace, and the reap is verified. A
`leftovers-stopped` event records each PID, its reason, the signals sent and the
outcome. Nothing is selected by name. Unrelated processes, dirty work, intents,
commits and locks are untouched. `recover ID --reconciled --stop-leftovers` runs
the same stop before recovery and can be combined with `--abandon-native`.
If a consumer dies during a check or worker action, plain recovery identifies
the live group and suggests `--stop-leftovers`. The runtime verifies the group
leader's recorded PID, start time, boot, PID namespace and workflow marker
(the private `TMPDIR` for restricted checks) before targeting the group.
The process scan also identifies checks by that directory when they run in
separate sessions without a recorded group, including worker checks.
If identity cannot be verified, inspect and reconcile the remaining processes.

An interrupted
consumed spawn without confirmed completion stays `needs-recovery`; even explicit
recovery refuses automatic resume/replay, preserving dirty work, claims and
counters. Inspect/reconcile that native outcome before further dispatch. A saved
validated completion can recover to review. For Codex, if the dispatch saw its
parent turn complete but could not yet read the completed native turns, explicit
recovery re-reads that metadata read-only. It never re-runs a worker or a model
turn. Once the proof verifies, it records the completion and returns to review. When the outcome cannot be established,
see [abandoning an unresolved native worker](#abandoning-an-unresolved-native-worker).
Metadata requests are bounded and can delay control completion;
no new native execution starts after an observed abort.

One native implementation child is the default. Optional
[two-worker batches](#optional-two-worker-batches) are available on both platforms.
Simulated interrupted-native recovery windows are covered; live
subscription/image/SSH compatibility and live host restart remain open. Omitting `workers` preserves
the existing exec/print path. See [the validation limits](CX25-VALIDATION.md).

## Claude Native Worker Preview

With Claude Code 2.1.323 and rebuilt runtime code, use `platform: "claude"` and the
same explicit `workers` authorization above. The existing issue coordinator
dispatches one builtin `Agent` with an exact focused prompt,
`subagent_type: "general-purpose"` and `run_in_background: false`. Native model,
authentication and permission settings stay selected; no API fallback, permission
bypass or permission-allow hook output is added.

The same native CLI answers read-only `initialize`, `get_settings` and
`get_hooks_listing` control requests before CX admits its prompt. Version, effective
guard declarations, failure-blocking support and native policy must agree.
Another Agent-matching hook is refused because it could rewrite arguments;
unrelated hooks stay configured. Each exact Agent call receives a fresh audit
bound to its action, process generation and native tool-use ID. The callback waits
for that receipt before reserving the immutable spawn intent. Review-phase,
background, changed, recursive and duplicate calls refuse. Checks and separate
exact-head review follow completion; the dispatch handoff cannot approve.

Native callbacks record startup and child Start/Stop separately from workflow
state. The consumer joins those records to the actual foreground Agent result and
successful parent CLI result/exit. A Stop callback alone, an async launch or a
model's claimed child ID cannot establish completion. Claude agent IDs stay tagged
under the coordinator UUID in workflow details, with their parent/tool invocation.
They are never standalone conversation history/resume/archive/delete targets.
The coordinator's history claim protects its subagent artifacts.

This subset refuses custom agent definitions and Skill activation, which can add
unverified agent configuration or hooks. Metadata calls have a two-second bound;
the callback audit wait is six seconds and native guard timeout is eight seconds
with `onFailure: "block"`. Unsupported metadata stops the action and retains
state; native guard failures block the tool call. A JSON frame is limited to one
MiB within the two-MiB total native wire bound. Owned-process controls
remain in effect. Unknown consumed spawns retain dirty work, membership, ownership
and counters; even explicit recovery refuses automatic replay. Exact saved
completion can recover to review. Broader native reconciliation, live subscription
and write-policy compatibility remain open; see [validation](CX25-VALIDATION.md).

## Optional Two-Worker Batches

Set `"maxConcurrent": 2` inside the authorized `workers` object to allow an
optional pair of independent tasks. The default ceiling is one. The coordinator
may include the following in an `implement` or `revise` verdict; omitting
`assignments` still selects one worker:

```json
"assignments": [
  {"name": "parser", "mode": "implementation", "files": ["src/parser.js"], "instructions": "Implement the accepted parser change and commit only this file."},
  {"name": "cases", "mode": "analysis", "files": ["tests/parser.js"], "instructions": "Analyze these cases and report gaps without editing or committing."}
]
```

Exactly two assignments are supported, with unique ASCII names of at most 32
characters, bounded instructions and disjoint exact relative file paths. Directory
scopes, symlinks, hardlinks and missing analysis files refuse; new writer files are
allowed. At most one task may use `implementation`; the other is analysis only.
This serializes staging/commits in the issue worktree. Both may be analysis tasks.
Each child gets its own assignment plus accepted brief/decisions/instructions,
without its peer's task or coordinator transcript.

Creation guards serialize only the short native identity attribution, retaining
one durable intent per assignment. The children then run concurrently. Each child's
ordinary tools wait only for its own recorded identity, never for its sibling's.
If the writer commits before the coordinator creates the sibling, that creation
guard accepts only history the final fence would accept. A HEAD change before
the writer has started refuses creation. Claude uses two
foreground Agent calls in one assistant message; Codex creates both before waiting.
No additional model/policy/worktree overrides or context follow-ups are allowed.
Each actual native ID is published in workflow membership while running.

The batch must start and finish with a clean Git tree. The resulting HEAD must
descend from its accepted boundary, and every changed path in every new commit
must belong to the sole writer. Analysis-only batches cannot change HEAD.
History checks inspect every new commit against all of its parents, including
merge resolutions, and compare raw NUL-delimited filenames without decoding them.
They read real commit objects: replace refs and commit-graph files are ignored, and
grafted parentage or a shallow boundary inside the audited range is refused.
Direct Claude editing tools additionally check the caller's declared file ownership.
Shared shell access and ignored files are not isolated by this Git fence: selected
native permissions remain authoritative, and same-user code is trusted. This is
explicit ownership/integration in one issue worktree, not a shell sandbox.

Both native completions and the completed coordinator dispatch are required before
the Git fence, program checks and separate exact-head review. One batch consumes
one existing correction round, never a new budget per child. An uncertain creation,
missing result, interrupted worker or failed fence retains the whole batch for
reconciliation without replay. Exact saved whole-batch completion can recover to
review only while its Git evidence still matches. More than two workers and
multiple writers remain unsupported in this preview.

### Abandoning an Unresolved Native Worker

A consumed native worker intent without a validated completion stays
`needs-recovery`, and ordinary `recover ID --reconciled` refuses it. After
inspecting `status`, `events`, the worktree and processes, the owner can end that
action explicitly with `recover ID --reconciled --abandon-native` (host:
`cx workflows recover ID [PROJECT] --reconciled --abandon-native`). It applies to
single workers and batches on both platforms and:

- requires positive proof that the whole native generation is gone (add
  `--stop-leftovers` to stop this workflow's own leftovers first): its recorded
  launcher identity is not live, its process group has no live members and no
  process carries the workflow marker. A missing or incomplete launcher record or
  missing `/proc` refuses. A same-user process whose environment cannot be read
  (for example a non-dumpable agent) refuses when it or an ancestor is the
  launcher or in the launcher's process group or session; unrelated ones are
  recorded in the event and do not block. Limit: a non-dumpable descendant that
  left the launcher's session and was reparented away cannot be attributed.
  Environments that read back empty, as they briefly do during exec or exit,
  are re-read for about 100 ms. One that stays empty is never treated as
  unmarked: ordinary recovery and terminal release refuse it. A launcher from a
  former PID namespace counts as gone only after a verified restart of the same
  service instance;
- refuses when the outcome is resolved (use ordinary recovery), when no intent was
  consumed, and when a GitHub write intent is also unresolved, reporting both;
- keeps every intent, start and stop record and adds `abandoned.json` beside them.
  It never replays the worker and never refunds the correction already charged;
- retains partial commits, dirty files and Git locks. `index.lock`, `HEAD.lock`,
  `config.lock`, `packed-refs.lock` and the branch ref lock appear in `status`
  and Sessions details and block any new dispatch until the owner resolves them;
- returns to coordinator review of the current tree and HEAD. It never dispatches
  on its own; a new implementation needs the coordinator's normal verdict.

Each abandonment journals one `native-abandoned` event with the observed window
(`before-native-start`, `child-started`, `child-stopped` or `parent-completed`),
platform, per-slot intent IDs and start/stop evidence, liveness evidence and Git
head, commit count, dirty count and locks. Codex records no child stop, so its
window cannot be narrower than `child-started` or `parent-completed`. Repeating
the command after success is refused and adds no event; a retry after a crash
completes the same abandonment once.

## GitHub Workflows

Extend the accepted local brief with explicit remote actions and metadata:

```json
{
  "actions": ["implement", "check", "push", "draft-pr", "merge"],
  "github": {
    "repository": "OWNER/REPO",
    "branch": "feature/scoped-fix",
    "baseBranch": "main",
    "title": "Handle Empty Parser Input",
    "body": "Refs #25. Implementer evidence and coordinator review are recorded in CX.",
    "issue": 25,
    "requiredChecks": [{"context": "Offline checks", "appId": 15368}],
    "mergeMethod": "merge",
    "completeIssue": false
  }
}
```

The example is the GitHub extension; retain all required local brief fields.
Use the repository's actual check names and app IDs, or context strings where
no app binding is appropriate. For an existing PR, specify `pr` instead of
new-draft title/body, and choose a base containing its current head. Start still
creates a private local worktree; publishing targets the accepted branch.
`push` permits only a fast-forward to the authorized origin/ref. `draft-pr`
creates an attributable draft with a durable workflow marker. Both actions
normally require HEAD to descend from and be ahead of the accepted base.
A manual brief can also publish the accepted base itself when local Git
confirms that HEAD contains commits absent from the live GitHub base branch.
If the branch already contains HEAD, the tip or history is unavailable locally,
or GitHub rejects the draft with “No commits between”, the manual workflow
stops as `blocked`. Issue presets still require a new commit. Workers cannot
approve or merge through CX orchestration. Shell permissions remain shared.

If no implementation is needed, return `approve` when the brief authorizes
`push`, `draft-pr` or `merge`, or when HEAD differs from the accepted base.
This first approval starts a review-only round. CX runs the brief checks and
resumes the coordinator with the results for that exact commit. Failed checks
can lead to implementation, revision or a blocked verdict. Acceptance requires
a fresh approval of the same HEAD, passing checks and a clean worktree.
Local workflows at the unchanged base still require an implementation round.

When local review and checks pass, the coordinator returns `approve` for the
exact local HEAD. Only then does CX push and create a draft PR, in that order
and as authorized. CX waits for required CI and requests a fresh review of
that exact HEAD with GitHub evidence before final acceptance or merge.
For briefs authorizing `push` or `draft-pr`, a coordinator `wait` blocks the
workflow if there is no PR, no recorded draft creation write and no pending
GitHub write. Waiting cannot trigger publication.

Required contexts combine the explicit brief, active repository/organization
branch rules and legacy protection. CX supports branches protected solely by
rulesets and reads legacy protection settings only when present.
App-bound checks must match their integration.
Missing, queued, failed, neutral or skipped checks do not count as successful;
latest observed Actions workflows on the head must also finish successfully.
This conservative policy can wait on an optional failing workflow. Same-head
reruns are distinguished by run ID and attempt. Unavailable protection metadata
or authentication stops for inspection; it is never interpreted as no rules.
A newer head, base, check generation or pending/edited feedback invalidates review.
Full issue and PR comments, reviews and review comments are fetched as untrusted
observations. Startup/baseline reconciliation and 120-second HTTP-only refresh
recover lost wakeups without idle model turns.

GitHub CLI 2.23-compatible REST calls use explicit pages and JSON stdin, without
`--slurp` or classic-Projects PR editing. Git authentication uses only the scoped
native `gh auth git-credential` path; credential values stay out of command args,
state and diagnostics. Each push, draft creation, draft-ready transition, merge
and optional issue closure records an intent before dispatch. Unknown outcomes
require explicit recovery and read-only reconciliation, never replay. A rejected
write or ambiguous server result is visible in state/audit artifacts.

`github.mergeMethod` defaults to `merge`, which creates a regular merge commit
titled `Merge pull request #<N>: <PR title>`. Set it to `squash` for the title
`<PR title> (#<N>)`. Both methods use the reviewed PR title and the message
`Reviewed head <sha>; CX workflow <id>.` With `rebase`, CX sends neither a
commit title nor a message.

Merge requests use the 2026-03-10 asynchronous REST endpoint with expected full
head SHA, explicit `bypass_rules: false`, and direct merge. Pending requests
are polled by program code; pending/enqueued is never reported as merged. Active
merge queues are explicitly unsupported and block before a request, preserving
repository rules. See [GitHub's asynchronous merge contract](https://docs.github.com/en/rest/pulls/pulls?apiVersion=2026-03-10#merge-a-pull-request-asynchronously). The runtime never falls back to an administrator bypass or
synchronous merge. The result must be confirmed against the actual merged PR
and merge commit. New feedback after an irreversible merge blocks issue closure.

Use `Refs`, not automatic closing keywords, in PR text and implementation commit
messages. CX rejects those keywords before merge so partial work cannot close an
issue indirectly. Explicit `close-issue` additionally requires a tracked issue,
owner-authorized `github.completeIssue: true`, and a coordinator verdict declaring
`completeIssue: true` after evaluating the full accepted issue scope. Otherwise
the issue remains open. Release/deployment authority is never part of these actions.

### GitHub Token Permissions

GitHub workflows use the token from `CX_GH_TOKEN_FILE` (see
[GitHub CLI access](ACCOUNTS.md#github-cli-access)).
CX tries the Checks API first. If a fine-grained token receives HTTP 403 on a
private repository, CX can use **Actions: read** when all required checks are
bound to GitHub Actions (app ID 15368). It matches job names exactly in the
latest push and pull request runs for the head SHA. Missing jobs block approval.
The snapshot, events and issue report identify the source as `checks` or `actions`.

For other apps or unbound contexts, use a classic token with the `repo` scope
or a GitHub CLI OAuth login with Checks access. Include the `workflow` scope
when changing workflow files.

For reference, these are the repository permissions each part of a workflow uses,
as GitHub names them for fine-grained tokens:

| Workflow part | Requests | Permission |
|---|---|---|
| Every evaluation (waiting, review, acceptance) | branch, Git ref | Contents: read |
| | branch rules | Metadata: read |
| | legacy protection, when the base branch is protected | Administration: read |
| | commit statuses | Commit statuses: read |
| | check runs | Checks API or eligible fallback above |
| | Actions runs and fallback jobs | Actions: read |
| | pull requests, reviews and review comments | Pull requests: read |
| | issue comments | Issues: read |
| `push` | `git push` | Contents: write, plus Workflows: write for workflow files |
| `draft-pr`, draft to ready | create the PR; mark it ready | Pull requests: write (GitHub states none for the ready mutation) |
| `merge` | asynchronous merge | Contents: write |
| `close-issue` | close the issue | Issues: write |

A rejected read names its request class and, for a 403 or 404, the permission
GitHub documents for it, for example `GitHub branch-protection read rejected
(403); needs Administration: read`. The URL and token are never included. A
rejected write names its action, such as `push` or `merge`.

## Native Participants and History Ownership

The runtime records each native participant by platform, exact UUID, role and
action ID. Codex `thread.started` is claimed while streaming, before accepting a
final result; an unresolved startup guard blocks history changes until explicit
reconciliation. Claude fresh contexts use a capability-detected, preassigned
`--session-id`, claimed before dispatch and verified against the result. Coordinator
resume retains the same UUID; implementation conversations are distinct.

Managed launchers explicitly map native history roots with
`CX_WORKFLOW_CODEX_HISTORY` or `CX_WORKFLOW_CLAUDE_HISTORY`. CX never guesses a
history root from a profile path. Active, waiting, paused, blocked and recoverable
participants remain owned: direct archive/delete and menu mutations refuse them.
Only safely stopped completed, cancelled or failed workflows release exact claims. Shared
history-gate contention during cleanup records `needs-recovery`, retains ownership
and releases the consumer lease so explicit recovery can proceed. Dirty worktrees,
drafts and unrelated histories are preserved.

`save` publishes bounded role/status metadata and a coalesced notice outbox into
the explicitly mapped registry, not briefs, raw feedback or tool transcripts.
Sessions displays each task as `[CX-WORKFLOW] <task title>` and each participant
as `[CX-WORKFLOW] <native name>`, including owned sessions without a visible
group. The searchable label is display-only. The [Sessions](SESSIONS.md)
**Workflows** filter defaults to **All**. Choose **Hide** to exclude these
rows or **Only** to focus on them. Space expands or collapses a task group.

Opening an unread notice acknowledges
only that UI notice. Optional explicitly registered Codex parent delivery verifies
a separate native receipt, as described below. Other modes remain
`awaiting-user-interaction`. Raw unmanaged workflows without these
mappings report history/UI protection unavailable.

### Explicit Codex Parent Delivery

The experimental explicit mode supports a known Codex remote TUI on an owned
local Unix app-server endpoint reachable in this process namespace. An optional
current-owner mode also supports eligible Linux Codex 0.178.0 default daemons,
as described below. Managed Claude has a separate opt-in mode below. App delivery
remains unavailable. Do not select a
recent history entry or start another server as a substitute for the owning parent.

Record an owner-controlled private target outside the project:

```json
{"schema":1,"mode":"codex-unix-idle","endpoint":"unix:///private/server.sock",
 "threadId":"00000000-0000-4000-8000-000000000001","idleParentOnly":true}
```

Use the actual native UUID and socket. Registration reads and binds the exact
thread's current/latest origin; optional `originTurnId` must be an exact native
turn. The origin may still be active. Starting from the main turn needs no pause:

```bash
cx-workflow start --brief /private/brief.json --parent-target /private/target.json --authorize --background
```

For an existing active workflow, run `cx-workflow parent register ID --target FILE
--authorize`, then `cx-workflow parent run ID`. `run` owns a program wait and
can be placed in an owner-managed background terminal/process. Start's receiver
is detached but container-bound; independent workflow-service progress does not
prove the parent receiver survived its own container exit. No host socket mounts
or namespace translation are added. Check `parent status ID` for actual state.

From an active native Codex owner turn with its authoritative `CODEX_THREAD_ID`,
you can instead use:

```bash
cx-workflow start --brief /private/brief.json --parent-current --authorize --background
cx-workflow parent register ID --current --authorize
```

The existing-workflow command still needs `parent run ID`. These flags are mutually
exclusive with their target-file alternatives. Current setup requires Linux,
Python3, the default local profile, an existing dedicated native daemon package in
the selected `CODEX_HOME`, a live matching PID record and exact loaded active
origin. It verifies native birth/boot/PID namespace, UID, selected home, package
manifest/executable, owned alias/protected socket and peer before RPC. The parent
UUID comes only from the native owner context; do not manufacture/export one to
make an unrelated shell appear eligible. No socket/history search, daemon startup,
installation, updater/profile change or replacement server occurs during resolution.
Missing/unstable records, Python, wrong peers and unavailable contexts refuse setup
before workflow dispatch. Rebuild the image for the Python3 helper; raw source or
older images need an existing Python3 on the invoking CLI's PATH.

Registration retains that exact daemon, package, socket, target and origin. Later
owner `run`/recovery commands use the stored target even if their own thread ID is
different. A daemon restart, package/socket replacement or selected-context drift
requires explicit reconciliation; an unknown send never replays or silently
rebinds. Stop/reconcile before explicitly registering a new eligible target.
Embedded/`--no-daemon`, named-profile, unverified SSH/app and cross-container
contexts are not generically supported. This does not override native client or
MCP send approval policy.

The receiver waits for origin completion and ordinary later owner turns on that
same parent. It records the actual latest completed send boundary before native
queueing, without steering, automatic resume or model polling. There is no default
expiry; optional target `deadline` is an explicitly chosen future epoch millisecond.
The initial mode requires the idle/no-draft opt-in: native draft/check-to-queue
races are not an atomic guarantee. Missing, archived or unloaded targets stop
delivery rather than inhibiting normal parent archive/delete. The main parent
never becomes a workflow-owned history participant.

Selected platform/account/auth/profile/context, native-home directory and exact
socket identities are bound. An owned native socket alias is resolved only from
the explicit path; both alias and private canonical socket metadata are retained.
Endpoint replacement, home/profile/revision drift and competing receivers require
explicit reconciliation. No auth-token values or native transcript copies enter
the registration. Same-user shared filesystem permissions are not an isolation
boundary or proof of hidden credential equality.

Notices contain at most 1000 UTF-8 bytes of status, summary, head, revision and a
details command, explicitly marked as observations rather than owner authorization.
Up to 256 unreceived notices remain in a separate durable ledger;
Sessions' 32 display trim/read never consumes them. Overflow preserves retained
records and reports a delivery blocker, while normal workflow saves continue.
Submission, exit0 or UI read is not received: the exact full rendered body/digest
must appear as the first user input in a distinct completed native turn. Receipt
evidence stores bounded IDs/digests/statuses, not parent output or reasoning.

`cx-workflow parent stop ID` stops this receiver only. After a crash or uncertain
send inspect its records, then use `parent recover ID --reconciled`. Recovery
verifies stopped exact process identities and queries native evidence; it never
replays an unknown send. Missing proof remains unresolved. Retargeting needs a
new explicit registration after unknown actions are reconciled. Brief revision
invalidates the old registration. Parent status is read-only.

Notification transport has its own recorded process identity and group guards;
it does not count as an implementation participant. Delivery alone cannot change
a cancelled/completed workflow outcome or retain participant histories. Native
workers still prevent terminal history cleanup until their processes stop.

Managed native actions use `CX_WORKFLOW_NATIVE_ADAPTER` to load the selected
profile's authentication and CX/SSH/MCP context for each turn while honoring the
brief's native permission/sandbox flags. There is no silent raw fallback after a
configured adapter fails. Raw local/loopback execution remains available without
that managed capability. No provider credential is copied to workflow artifacts.

### Managed Claude Owner Delivery

The experimental Claude mode requires a managed interactive Linux session,
Claude Code 2.1.323 and Python3. Select its finite runtime when launching CX:

```bash
cx PROJECT --agent claude --account NAME --claude-parent-runtime 3600
```

The value must be 60..604800 seconds. There is no default. Coverage ends at the
absolute deadline measured from that native launch; it does not restart when a
workflow begins. Existing user/project hooks, permissions, guidance and native
trust confirmations remain in force. The opt-in refuses an explicit native
`--settings` argument rather than replacing it. Rebuild the image for the new
helpers. Starting a workflow does not install hooks into an already-running
Claude session.

From that owner conversation, use the existing commands:

```bash
cx-workflow start --brief /private/brief.json --parent-current --authorize --background
cx-workflow parent register ID --current --authorize
```

The existing-workflow command also needs `parent run ID`. Native SessionStart
seals the actual owner UUID; current registration binds the active origin,
selected account/profile directory, native process generation and local broker.
Linux Unix peer credentials and native ancestry authenticate the launch context.
They do not isolate arbitrary same-user code or distinguish every in-process
agent. Workflow workers and identified subagent contexts cannot register as the
owner. One workflow may bind to a finite owner launch. This preview cannot
replace an existing workflow's parent registration, including after owner
replacement; it retains that registration and its pending evidence. Retargeting
is refused before mutation. The main history is never an implementation
participant.

Waiting uses one native Stop-hook waiter and program polling, with zero model
polling. `submitted` means the complete rendered notice matched native
UserPromptSubmit in a distinct prompt. `response-observed` additionally joins a
same-prompt Stop with `stop_hook_active=true`. Another user/plugin Stop handler
may continue that response; this status does not claim final idle or Codex's
completed-turn `received`. Sessions read acknowledgement, workflow acceptance
and notification evidence remain separate.

The original owner container must remain available. Expiry or owner exit stops
delivery and retains unobserved notices. `parent stop ID` stops notification
delivery only. After interruption, inspect `parent status ID`, then use
`parent recover ID --reconciled`; unknown emission never authorizes replay.
Missing hooks, native/profile/socket changes and unavailable peers refuse
delivery. No daemon replacement, cross-container socket mapping, billing change
or client approval override occurs. Live subscription and host evidence remain
in the [validation record](CX25-VALIDATION.md).

### Native Claude Feasibility Test

Developers can separately run the original raw-native feasibility test,
`CX_NATIVE_WORKFLOW_CLAUDE=1 node tests/workflow-parent-claude-native.cjs`, with
existing Claude Code 2.1.323, Linux/Python3 and an executable `CX_TEST_TMP` path.
It uses fresh synthetic profiles and a loopback provider, preserves the native
default auto policy and installs hooks only in its disposable settings. Default
execution skips. The positive/exit-0 pair tests a full notice's native submit and
completed-response identity while retaining an unsent draft; it does not enable
this transport in `cx-workflow parent`.

The fixture's 85-second flow and bounded cleanup do not settle production receiver
lifetime, active-owner wake, crash recovery, subscriptions or arbitrary parallel
user/plugin Stop-hook decisions. See the [native feasibility evidence and limits](CX25-VALIDATION.md#opt-in-native-claude-transport-feasibility).

## Authorized Brief Revisions

Sessions provides a narrower [file-based revision flow](SESSIONS.md) for an
already paused, quiescent workflow in the current managed project/account. It
allows narrative changes only, reviews the full bounded diff and requires a
separate confirmation bound to the original service instance/boot, selected
identity, revision and both brief digests. It refuses active/uncertain writes or
known cancelled/merged lifecycle provenance without performing reconciliation.
Original services created before selected-account registry metadata was recorded
cannot use this UI. The file is host-local in both local and SSH mode; there is
no remote read, automatic recovery or resume. Read-only template export is an
explicit create-only private host-file operation. No brief contents enter the
status projection or notice outbox.

From the host, run `cx workflows revise ID [PROJECT] --brief FILE --authorize`
without launching an assistant session. Stop the workflow first and leave its
service container running. PROJECT defaults to the current directory. Supply
the complete revised brief as an owned regular UTF-8 JSON file on the host
(no symlinks, maximum 32 KiB). Keep the original container repository path.
CX sends the file through stdin and prints the ID, revision and status.
Add `--resume` to continue after a successful revision that leaves the workflow
paused. If resume fails, inspect status before taking further action. The
revision remains applied.

While stopped, use `cx-workflow revise ID --brief FILE --authorize` for an explicit
owner-approved scope/acceptance/action revision. CX archives the previous brief,
retains the issue's coordinator and pending events/write intents, increments the
revision, clears acceptance/check evidence and returns to review. Unknown writes
still require reconciliation. Resource/correction budgets are retained. The task,
base, native profile/account and GitHub repository/branch/PR/issue identity cannot
be retargeted by this operation. A new identity needs a separately authorized task.
Workflow workers cannot invoke owner authorization controls through CX.

## Explicit Recovery and Storage

State defaults to `/cx-env/workflows`, or `CX_WORKFLOW_HOME` for custom roots.
Use a private directory outside the project. A private ownership record prevents
duplicate starts for a task and a consumer lock prevents concurrent runs. Worktrees
and artifacts are retained after completion and cancellation for inspection.
Raw stderr/tool transcripts and hidden reasoning are not saved. Known secret
environment values are rejected from briefs. Secret environment values and
token-shaped strings (`sk-`, `gh?_`, `github_pat_`, bearer tokens, `key=`/`token=`/
`password=`/`secret=` values) are redacted from stored reports, decisions, errors,
events, the watcher spool and the Sessions projection. This cannot identify every
possible secret, so never put credentials in artifacts.

Start persists nonsecret managed data-root/workspace context, platform, `CX_ACCOUNT`, `CX_AUTH_MODE`, native home,
history/home paths, explicit ownership/projection roots, managed native adapter,
optional named profile and available data-root context.
`run`, `resume` and `recover` reject a changed or missing binding before state
mutation or native dispatch. Use the same selected account and authentication
mode; there is no profile migration command. Earlier preview states without a
binding remain inspectable but cannot resume/recover. This binds declared CX
selection and paths, not the provider identity inside credential files. Credentials
are never read to establish it; a same-label account remounted at identical paths
without a distinct data-root identity cannot be detected and is unsupported.
New managed workflows bind `CX_WORKFLOW_CONTEXT`, refusing a different mapped
data root before dispatch or recovery; credential/provider identity is not inferred.

If the managed consumer exits unexpectedly, the service records the exit
code or signal in `needs-recovery` and journals `consumer-exited`. It retains
interrupted work for inspection. Status shows the path to `consumer.log` in
workflow storage. This owner-only log keeps up to 256 KiB of redacted stdout
and stderr, dropping old output and omitting oversized lines. Host control
failures include a bounded, redacted line from the container when available.

After a restart, inspect `status`, `events`, child processes and dirty work.
`recover ID --reconciled` refuses a live recorded consumer or worker group,
requeues interrupted observations and invalidates acceptance. An interrupted action
returns to coordinator review rather than replaying its native work.
A verified restart of the same service invalidates only PIDs from its former
namespace; direct `run` refuses the restart marker until explicit recovery verifies
service instance/boot, native groups, history ownership and external writes. The
marker is acknowledged only after recovery state is durably saved.
After in-container recovery, use `run ID` to continue. Host
`cx workflows recover ID [PROJECT] --reconciled` starts the consumer when
reconciliation leaves it ready or waiting with no interrupted action. A paused
workflow stays paused until explicit resume. Neither path replays uncertain work.
If the coordinator saved an implementation dispatch but no action intent was yet
started, recovery preserves that reserved dispatch without charging another
correction. The reservation must match the exact head, brief revision, coordinator
and correction counter; it is consumed in the same durable write as the new action
intent, before native launch. Pending observations and dirty files remain intact.
`run` and `resume` also refuse missing or stale reservations. Older preview states
with an unbound `next=implement` require owner reconciliation or an explicitly
authorized brief revision before returning to review; no counter is refunded or
reset. A brief revision invalidates the old reservation. Pausing retains it;
cancelling prevents it from launching.
A fresh Claude coordinator's preassigned native UUID is recorded before launch,
so interruption before final output resumes that same context. A failed native
resume blocks for reconciliation; it never falls back to a fresh coordinator.
Recovery is serialized under the consumer lock. If recovery itself was killed,
inspect the PID in `recovery.lock` and remove that lock only after establishing
that its process has stopped, then retry recovery.
The flag records the owner's inspection of unknown external outcomes. Ambiguous
writes require human reconciliation. Remote write intents survive interruption; recovery confirms their exact outcome
without replay. A known asynchronous merge request can resume program-owned
result polling without another model approval. Missing request IDs or unknown
outcomes remain blocked until established.
A paused workflow without an uncertain active action can use `resume ID`.
If the consumer is already running, both `cx workflows resume ID` and
`cx-workflow resume ID` report `alreadyRunning` and the current status on one
line and exit successfully without starting another consumer.

After a confirmed push, CX allows the pull request API up to one minute to
catch up when it reports the previous branch head. CX rechecks the branch and
PR identities on every read. Other mismatches stop the workflow.
Stopped pause/cancel requests persist through repeated recovery of pending remote
outcomes. Learning that an already-requested merge completed does not reopen a
cancelled workflow or release a pause. Recovery may confirm that outcome through
GET, but cannot issue a new closure write. Only explicit `resume` releases a pause;
cancellation remains terminal once its outstanding intent is reconciled.

If a process stops after saving `completed`, `cancelled` or `failed` but before releasing
history claims, inspect its state and use
`recover ID --reconciled --cleanup-only`. This explicit mode verifies the same
identity, stopped consumer/watcher/children, existing worktree and history mutation
gate. It refuses active action records, unresolved GitHub intents and foreign
participant ownership. It releases only this workflow's recorded history claims
and startup guards, preserving the terminal outcome, exact acceptance, coordinator,
correction count, pending/seen observations, remote write history and dirty work.
It dispatches no native work, makes no GitHub requests and does not return to
review. Repeating successful cleanup is safe. Ordinary recovery still handles
cancelled workflows with remote intents through read-only outcome reconciliation;
resolve those intents before requesting cleanup-only recovery.

Same-instance service restarts preserve `completed`, `cancelled` and `failed` outcomes,
including repeated restarts before or after cleanup. They remain idle and require
explicit cleanup instead of reopening review. A terminal outcome recorded by an
older service is retained only when its recorded boot matches the previous
same-instance service marker; inconsistent provenance stops startup for inspection.
Service startup also migrates a directly recorded legacy pause before normalizing
its status. An older normalized `previousStatus=paused` is retained only with a
matching nonblank prior boot. Repeated boots preserve that pause, and outcome
recovery cannot release it. Unverified pause provenance or inconsistent control
flags stop startup before changing service metadata or workflow state. If older
boots have already erased every pause record, the service cannot reconstruct the
owner's intent. After reconciling the work, run `recover ID --reconciled` first.
Then run `pause ID` before resuming work if the workflow should remain paused.
From the host, use `cx workflows recover ID [PROJECT] --reconciled --cleanup-only`.
The host forwards both flags when recovering the registered running service or
restarting that same stopped service. Cleanup-only is refused for other controls
or without explicit reconciliation. This does not reconstruct a missing container.

Pause/cancel takes effect at backend request/write boundaries as well as native
actions. A pending server merge cannot be undone by stopping its local process.
Cancellation preserves the intent and permits explicit GET-only recovery to learn
the eventual result; it never resumes implementation or closes an issue. A pause
remains paused after reconciliation until intentional `resume ID`.

The watcher opt-in durable spool is fsynced before removing its pending queue
entry. Runtime delivery IDs survive queue replay, while repeated content transitions
receive different identities. Restart replay is deduplicated without observation timestamps; same-head
CI generations remain distinct. Spools are bounded at 8 MiB and event state at
4096 unique events/256 pending observations. Capacity errors stop for inspection.
Only coordinator turns consume pending observations. Observations arriving during
implementation remain queued for review; observations arriving during an approving
review force another coordinator evaluation before acceptance. Standalone
`cx-watch` retains its command syntax and output.

Applicable original ancestor/root AGENTS and Claude instruction sources are
fingerprinted at start and their source paths deliberately included in focused
native inputs for permitted tool reads. Native memory discovery, managed exclusions
and permission restrictions remain effective; inaccessible required instructions
block work. Changed sources require an owner decision before continuation.
Automatic parity for managed instruction exclusions across relocated worktrees
remains a live integration gate.

Context boundaries are not permission boundaries. Workers inherit the selected
profile and shell permissions, repository instructions and shared filesystem.
CX role restrictions apply to its acceptance state; they cannot prevent a worker
with shell credentials from issuing commands outside CX. No worker receives
exclusive credentials. Independent remote watches use batch SSH and never take
over the shared MCP shell or inherit its cwd, modules or compute allocation.

## Validation and Remaining Gates

Run `node tests/workflow-sessions-integration.cjs`, `node tests/workflow.cjs`, `node tests/workflow-github.cjs`, `node tests/watch.cjs` and
`CX_NATIVE_WORKFLOW=1 node tests/workflow-native.cjs`. The native suite uses
real installed CLIs against disposable loopback providers. See the
[CX-25 validation record](CX25-VALIDATION.md). Fixture auth is not evidence of
ChatGPT Plus, Claude Pro, higher-tier seats or organization-policy eligibility.
Live subscriptions, native worker write permissions, Docker installation,
foreground conversation responsiveness and a live GitHub merge demonstration
remain release gates, along with the separate integrations listed above.

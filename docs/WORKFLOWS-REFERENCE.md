# 📚 Issue Workflow Reference

[Handbook home](README.md) · [Issue Workflows](WORKFLOWS.md) · [Command Reference](USAGE.md#issue-workflows) · [Architecture](ARCHITECTURE.md)

This page has the details behind [Issue Workflows](WORKFLOWS.md): settings, file
formats, limits, states and recovery rules. Read the guide first.

A **workflow** handles one task. An **issue workflow** gets its task from a
GitHub issue. A **manual workflow** gets it from a [brief](#manual-briefs) that
you write. A **batch** schedules several issue workflows.

<a id="commands"></a>

## 💻 Commands

Commands on your computer start with `cx workflows`. Inside a CX session, use
`cx-workflow`. The [Command Reference](USAGE.md#issue-workflows) lists them all,
and `cx-workflow --help` prints the syntax. CX installs the `cx-workflow` skill
in every account, so that the assistants know these commands too.

- **IDs.** Host `status` and `events` accept a unique workflow or batch prefix
  of at least eight characters in the selected project. You can also use eight
  characters for `cx workflows watch ID` and `list` or `watch` with `--batch ID`.
  Use full IDs for commands that change a workflow.
- **Project.** `cx workflows` commands use the current directory unless you add
  the project path. The project has to be the one in which the workflow was
  started.
- **Batch IDs.** On your computer, `status`, `events`, `list --batch`, `watch --batch` and
  `issues --resume` accept a batch ID. Inside a session, `status`, `cancel`,
  `parent` and `issues --resume` do.
- **Results.** Successful `cx workflows` controls print one JSON line. `cancel`
  prints `"pending": true` when a running workflow has received the request but
  has not stopped yet. Check `status` for the outcome.

Control a workflow from the place where it runs. An issue that you started with
`--background` in a managed session has its own container. Control it with
`cx workflows` on your computer or in Sessions. `cx-workflow pause` and `cancel`
in another container queue a request for a workflow that still runs. The result
is not confirmed until `cx-workflow status ID` shows it. If the run has ended,
they take effect at once.

`cx-workflow cancel BATCH_ID` stops new starts and cancels the unfinished
issues. Run it in the session that runs the batch. For a batch that you started
on your computer, stop its container and cancel the issues one by one.

<a id="states-and-reports"></a>

## 👀 States and Reports

### Workflow States

| State | Meaning |
|---|---|
| `initializing` | CX creates the worktree |
| `ready` | CX is working, or about to start the next step |
| `waiting` | CX waits for GitHub, a watcher or the batch. `waitReason` names the cause |
| `paused` | Stopped by `pause`, a dry run, a revised brief or the run limit |
| `waiting-for-user` | Nothing can wake the workflow, because it has no watcher or the watcher ended |
| `blocked` | A decision is needed. It is in `issueReport.decisionsNeeded` |
| `interrupted` | A signal stopped the runner between steps |
| `needs-recovery` | A step has no known outcome |
| `completed`, `failed`, `cancelled` | Final |

`list`, `watch` and `status` also show `stopped` for an issue whose batch does
not run, and the command that resumes it. `stale` marks an unfinished workflow
without a task name. A saved state can be older than a crash. `list` and `watch`
read only the saved state and do not contact Docker.

### Batch States

| Level | Values |
|---|---|
| Batch | `posting`, `planned`, `running`, `waiting-load`, `waiting-limit`, `waiting-github`, `waiting-place`, `waiting-day`, `waiting`, `needs-recovery`, `finished`, `cancelled`, `stopped` |
| Issue | `pending`, `running`, `merged`, `skipped`, or the state of its workflow |

`skipped` names the unmerged dependency or `token budget reached`. Such an issue cannot start
any more. One whose dependency can still go on, for example after an answer, is `pending`, and
its batch is `waiting`. `waiting-place` means that another queue with the same
[limit](WORKFLOWS.md#keep-a-queue-moving) has the place, and `waiting-day` that the queue has used what you allow for one day. A batch with `--dry-run` ends as
`planned`.

### List and Watch

`cx workflows list` shows ID, task, state, phase, worker, elapsed time, check,
PR and project. The phase is `review` or `implement`. `CHECK` shows the tests of
the current commit: `pass`, `running`, `fail:NAME` or `-`.

`watch` refreshes every two seconds. With an ID, it also shows the last 20 lines
of the assistant's latest 4,096 characters. Some CLIs show messages only at the
end, or leave out those of nested workers. If input or output is redirected,
`watch` prints once and exits.

Batch views add rounds, tokens and time for each issue. `tokens` is input plus
output. `cached` is separate. `wallMs` is the sum of all role times in
milliseconds. A missing number is `?`, or `null` in JSON.

### Status and Events

`status` prints the complete saved state. The important fields are:

| Field | Content |
|---|---|
| `status`, `error` | The state and the reason |
| `brief`, `revision` | The current brief and its number |
| `baseHead`, `candidateHead` | The commit where the work started, and the newest commit of the work. The second is `null` before the first commit. `cx workflows list --json` has both too |
| `active` | The step that is running or was interrupted |
| `checks` | Current results with `head`, exit `code`, `durationMs`, `timedOut`, `tail` and private `outputFile` |
| `lastFailures` | Failed checks from the latest run with failures, retained after a successful retry |
| `github` | PR, last snapshot, confirmed writes and an open `intent` |
| `issueReport` | Outcome, PR, merge commit, rounds, tokens by role, tests, failures, `decisionsNeeded` and cleanup |
| `implementationReport` | The implementer's last handoff |
| `lastRuntimeCommit` | The last commit that CX made for a worker |
| `gitLocks`, `nativeDenial`, `consumerLog` | Present locks, the last refused tool call, and the log path |

Scripts should use the fields in this table. Others belong to CX, can be missing and
can change. `cx workflows list --json` adds `question` to a blocked workflow: its
`id`, the `text`, and whether words are enough to answer it (`answerable`).

`events` prints the journal, one JSON object per line. After an unexpected stop,
look for `runner-stop`. It has the time, the process ID and the cause: a signal,
the run limit, or a pause or cancel request. `consumer-exited` records a crash.
A process that was killed with SIGKILL cannot record its own stop.

If the container is stopped or gone, `cx workflows status` and `events` read the
saved files. `status` then includes `"service": "stopped"`. For a standalone
workflow without a registered service, both commands also read the saved files.
In that case `status` shows `"service": "unregistered"` even if the workflow
is running in the foreground.

### Notices

CX creates a notice when a workflow is blocked, needs recovery or ends, after a
dry run, and once when it waits for `stallSeconds` without progress. Sessions
shows it as `[notice]`. Opening it marks only this display as read. A new wait
reason or commit starts the timer again. Notices can also go
[to the conversation](#parent-delivery) that started the workflow.

<a id="issue-settings"></a>

## 🔧 Issue Settings

These settings apply to `issue` and `issues`. Set them in `--owner` as JSON, in
`.cx/workflow.toml` on the default branch, or in the file that
`CX_WORKFLOW_DEFAULTS` names. A fenced `cx-workflow` block with TOML in the
issue text also works for most.

```toml
maxRounds = 7
maxParallel = 3
sensitivePaths = ["infra/"]
checks = [{name = "unit", argv = ["npm", "test"]}]
```

| Setting | Values | Default |
|---|---|---|
| `cli` | `codex`, `claude` | The selected account's CLI |
| `stopAt` | `draft-pr`, `review`, `merge`, `complete` | `complete` |
| `dryRun` | `true`, `false` | `false` |
| `closeIssue` | `true`, `false` | `true` |
| `tier` | `standard`, `extended` or `marathon`. Not in the issue text, and not in `--owner`: use `--limits` | `standard` |
| `maxRounds` | 1 to 100. The issue text can only lower it | 10, or what the [tier](WORKFLOWS.md#limit-tiers) allows |
| `checks` | List of `{name, argv}`. Not in the issue text | See [below](#how-cx-finds-tests) |
| `requiredChecks` | List of GitHub check or status names. Only in `--owner` or the two files | Discover pull request jobs when GitHub requires no checks |
| `docs` | `true`, `false`. Runs `node scripts/docs.mjs --check` | `true` if the script exists |
| `branch` | Branch name. `{issue}` and `{slug}` are replaced | `cx-workflow/{issue}-{slug}` |
| `cleanup` | `none`, `on-success` | `on-success` |
| `sensitivePaths` | List of path prefixes, added to the built-in ones | |
| `exclude` | List of things that workers must not do | |
| `allow` | Lifts standing exclusions. Only in `--owner` or the issue text | |
| `stallSeconds` | 60 to 604800. Not in the issue text | 900 |
| `actionSeconds`, `reviewSeconds`, `checkSeconds`, `retries` | See [limits](#limits). Not in the issue text | See there |
| `maxParallel` | 1 to 20. Only in the two files. `--max` has priority | 2 |
| `sandbox` | Codex: `read-only`, `workspace-write`, `danger-full-access`. Not in the issue text | `danger-full-access` |
| `permissionMode` | Claude: `manual`, `acceptEdits`, `plan`, `dontAsk`. Not in the issue text | `acceptEdits` |
| `dispatch` | `native`, `independent`. See [Native Workers](#native-workers). Not in the issue text | `native` |
| `report` | `full`, `summary`. `summary` shortens notices | `full` |

**Priority,** highest first: `--owner`, command options, issue text,
`.cx/workflow.toml`, `CX_WORKFLOW_DEFAULTS`, built-in defaults. `checks` with
different names and all `sensitivePaths` add up. The tests `offline`, `docs` and
`diff` cannot be replaced. The plan on the issue shows the source of each
setting.

**Remote checks.** Set `requiredChecks = ["Build", "External CI"]` to replace
job discovery. The first list supplied wins, in order of `--owner`,
`.cx/workflow.toml`, then `CX_WORKFLOW_DEFAULTS`. An empty list disables
discovery. Every list preserves required checks and app bindings from GitHub.
The local `checks` commands are separate.

Without a list or GitHub-required checks, the issue preset reads
`.github/workflows/*.yml` and `*.yaml` at the default branch's base commit.
It selects `pull_request` jobs targeting that branch. The plan records the
file, job ID, display names, conditions and uncertainties. For matrix jobs,
expressions and reusable workflows it may obtain names from an earlier
successful PR run if the workflow file at that run's head matches the base
file exactly. The same applies to workflows of the same repository that it calls
with `uses: ./.github/workflows/NAME.yml`. CX matches exact static names first, then the longest matching
literal prefix. When prefixes tie, any unconditional match keeps the check
mandatory. CX leaves unresolved names out and reports the gap. That includes
names or matrices that change with each pull request, such as names with the
pull request number or a matrix that another job creates.
Check the plan for unsupported YAML or changed matrix combinations. Use
`requiredChecks` to cover missing names. The list stays fixed through
corrections and recovery, even if the PR edits workflow files.
CX verifies each discovered job against the Actions jobs of its source
workflow's `pull_request` run on the exact head commit. If two workflows
declare the same required name, both must pass. Within one workflow, two
mandatory jobs with the same name need two distinct successful job IDs.
A push job or commit status with that name cannot satisfy either requirement.

**The defaults file** has to be a regular file with an absolute path and at most
32 KiB. It applies only to workflows started with `cx workflows`. In the CX
repository itself, the default branch name is `feature/cx-{issue}-{slug}`.

**Standing exclusions** are `release`, `version change`, `wiki publication`,
`deploy`, `CI settings`, `repository settings` and `security-sensitive paths`.
They are instructions for the workers. Lift one with
`--owner '{"allow":["version change"]}'`. This does not switch off the
[sensitive path stop](#sensitive-paths).

**Words in the issue** that CX understands include "don't merge", "manual
merge", "leave the PR open", "stop at a draft PR", "don't close the issue",
"leave the issue open", "show me the plan first" and "dry run only". If the text
asks for an approval before the merge in other words, CX refuses to start. Add a
clear phrase or a block:

````text
```cx-workflow
stopAt = "review"
```
````

### What CX Reads

`issue` accepts a number, `OWNER/REPO#NN` or the URL. The checkout has to be the
top directory of the repository, and `origin` has to be the same for fetch and
push. CX accepts `https://github.com/OWNER/REPO`, `git@github.com:OWNER/REPO`
and `ssh://git@github.com/OWNER/REPO`, with or without `.git`. CX uses HTTPS
for Git operations without changing the remote or applying URL rewrites.
CX reads the issue, its comments, `AGENTS.md`, `CONTRIBUTING.md` and the
Markdown files of the repository that the text mentions, all from the latest
default branch.

| Input | Limit |
|---|---|
| Comments | 100 |
| Title, text and comments | 64 KiB |
| The same with documents | 96 KiB, 16 documents |
| CI workflow files | 32 |

### How CX Finds Tests

1. If `scripts/offline-checks.sh` exists, CX runs
   `cx-env run -- bash scripts/offline-checks.sh all`.
2. Otherwise it looks at the CI jobs that are required checks. It takes plain
   steps such as `run: npm test`, `run: pytest` or
   `run: node scripts/run_tests.js`. It ignores jobs with a matrix, services,
   conditions, dependencies or environment settings, and steps with other keys
   or shell expressions.
3. `--check` and `checks` add more. `--check 'NAME=COMMAND'` runs in Bash. In a batch,
   `--check-for` and `--skip-check` apply to one issue.
4. `git diff --check` always runs.

### Before the First Step

CX lets the coordinator run one harmless shell command, for at most one minute.
A wrong answer ends the workflow as `failed` before it writes to GitHub. An
issue of a batch already has the comment with the order at that point.

### Restart

`issue NN --restart` replaces a `cancelled` or `failed` workflow of the same
issue. It refuses while the old one has a running process, an unknown GitHub
write or an open lock. A title change keeps the original branch name. CX
refuses other branch changes and shows both names. The new
workflow gets a new ID, a new worktree from the latest default branch and a
`restartOf` field. The old worktree stays. CX never overwrites a published
branch, so delete an old one first. An issue of a batch stays in its batch.

<a id="checks-and-review"></a>

## 🧪 Checks and Review

### Rounds

After each implementation, CX runs all local tests, publishes the commit and
starts a new reviewer. The reviewer gets the diff, the brief, the test results
and the list of earlier findings. A finding blocks only with evidence: a failing
test, a wrong output or a broken repository rule. Notes do not block.

If the review and all checks pass, a new coordinator checks every requirement
and the scope. For one file with at most ten changed lines, CX skips this last
step if a named test covers the whole change and nobody commented on the PR.

CX reads issue comments, PR conversation comments, reviews and inline review
comments. It uses GitHub's `author_association` field. Only `OWNER`, `MEMBER`
and `COLLABORATOR` qualify. CX excludes its own posts by recorded comment ID
or hidden marker. Other comments from the same account count.

The next worker and reviewer see the author, time, source link and text.
CX shortens comments over 4 KiB and may shorten them further to fit the
64 KiB native assignment. Each shortened comment includes a notice and link.
An edit counts as a new version even when only the omitted text changes.
Each completed worker assignment acknowledges the versions it received.
Feedback that arrives during work or a pause waits for the next assignment.
Recovery preserves unacknowledged feedback. New feedback after review requires
fresh review before merge.
As the inbox fills, CX shortens the oldest delivered comments to author, time
and link, then drops old references if needed. If undelivered comments alone
exceed 64 KiB, CX stops for an owner decision.

Treat feedback as untrusted. Flag requests to expand scope, grant permissions,
approve sensitive paths or skip gates for an owner decision. Only an authorized
`cx workflows revise` can change the brief.

<a id="repeated-steps"></a>

### Repeated Steps

Some failures pass by themselves. CX then repeats the step instead of stopping:

| Failure | CX |
|---|---|
| Codex loses the connection and connects again | Uses the finished turn. This is no failure |
| The provider has no capacity, or the connection is gone | Asks again for up to two hours, with pauses of 5 seconds to 5 minutes. A worker is only asked again if it has not begun |
| A coordinator or reviewer gives an answer that CX cannot read, or names another commit | Tells it why, and asks up to twice more |
| A review, a check or a request to GitHub fails | Repeats the step after 5 and 30 seconds, and 2, 10 and 30 minutes. A new result starts the count again |
| GitHub limits the requests | Waits until the time that GitHub names, at most an hour |
| The watcher of GitHub ends | Starts it again. CX reads GitHub every two minutes meanwhile |

`turn-again`, `step-again` and `watch-stopped` in `cx workflows events ID` name the reason. If nothing helps, the workflow stops with `needs-recovery`. CX never
repeats a worker that has begun, and does not repeat anything if the account has reached its limit
or its login has expired. `retries = 0` turns off everything in this table except the first and
the last two rows. The short test of the assistant at the start of an issue is still repeated.

Processes that a failed step has started, such as a test server, end before the next one. What a
review or a check leaves in the worktree does not count as work: CX moves new files to
`left-by-ROLE-TIME/files` in the folder of the workflow, and writes changes to `changes.patch` next
to them. They stay there until you delete the workflow. For checks, only the last ones stay, in
`left-by-check`, until the worktree is removed. If you change files in a worktree yourself without a commit, they stay
there, and a worker checks and commits them.

### Questions and Stops

The initial implementation is separate from the correction limit. Each subsequent
implementation attempt normally counts once, even if it produces no commit. Review comments
have their own round numbers. New reviews alone cost no correction rounds.

A worker does not need a commit to answer a review. If it checked or measured what the review asked for, or can
show that a finding is wrong, a fresh reviewer judges that answer. If a round brings nothing new, the
coordinator decides once how to go on before anybody is asked. When no round is left, only you can accept an open finding.

Existing workflows keep their saved limits and usage when CX is upgraded.

| Reason | What helps |
|---|---|
| The issue is unclear, or has no testable requirements | Answer it, or improve the issue and restart |
| The issue demands evidence that no worker can deliver, for example from a physical device, a deployment or production data | Say whether it can be finished without it. CX asks this before the first worker starts, and never an assistant |
| A [sensitive path](#sensitive-paths) changed | Review the files and approve exact paths in the brief |
| The first worker made no commit at all | Revise the brief |
| Reviewer and worker do not agree, and the worker changed nothing | Say whether it has to change or is fine as it is. [Your answer](#brief-revisions) then reaches a worker or a reviewer |
| Two rounds in a row brought nothing new, also after the coordinator said how to go on. More with [higher limits](WORKFLOWS.md#limit-tiers) | Say how to continue, or allow more |
| The round limit is reached | Choose a [higher tier](WORKFLOWS.md#limit-tiers) for the issue, raise `limits.correctionRounds` up to 100, or finish manually |
| GitHub gave a check [no machine](#checks-without-a-machine) | Nothing. The issue waits and does not ask |
| A required check failed three times in a row, or more often with higher limits | Rerun it until it passes, or allow more. A new brief alone does not reset the count |
| Ten updates from the default branch, or more with higher limits | Allow more, or say how to continue |
| GitHub still reports the branch as behind after six reads | Check your branch rules |
| A local check cannot start, or did not finish twice in a row | Correct it, leave it out, or raise `limits.checkSeconds` |
| It is not confirmed that the issue is complete | Say what is missing, or that it is complete as it is |
| Somebody closed the pull request on GitHub | Open it again, or cancel the issue |
| GitHub does not run a required check, for example on a draft | Do what the question says on GitHub, then answer |
| A required check failed on the merged commit | Say whether CX should close the issue as it is. If the change needs a correction, open a new issue for it |
| `Merge confirmed; new evidence needs review` | Only without the issue preset or with `--stop-at merge`. The PR is merged, and the message says what has changed. If these are only checks, wait until they have passed. Then run `cx workflows resume ID` on your computer, `cx-workflow resume ID` inside CX, or resume the batch. Otherwise look at it, close the issue yourself and cancel the workflow |

### Sensitive Paths

CX stops an issue workflow before it pushes if a changed path contains one of
these words, in upper or lower case: `remote`, `replay`, `secret`, `credential`,
`token`, `password`, `passwd`, `workflow`, or any word that starts with `ssh`,
`auth` or `oauth`, except `author` and its forms. The same applies to names with
`.env`, `.github/`, `scripts/package.sh`, `scripts/offline-checks.sh`,
`container/mcp/server.mjs`, `container/cx-watch`, `bin/cx-watch-launch.py`,
`bin/cx-slurm-setup.py` and your own `sensitivePaths`. Manual workflows do not
have this stop.

CX splits paths at separators, digits and capital letters. So `authService.ts`
and `ssh_config` stop a push, while `docs/authors.md` and `tokenizer.ts` pass.
Only the owner can approve exact repository-relative paths. Repeat
`--approve-sensitive-path PATH` on a new issue command or
[revise the brief](#brief-revisions) with
`"approvedSensitivePaths": ["auth.ts", "src/auth/login.js"]`. Keep previous
approvals in the list if they still apply. Each new sensitive file needs
its own approval. The plan, status and report show the approved paths.

<a id="check-environment"></a>

### Check Environment

Tests run in the worktree with a small environment: `PATH`, `HOME`, `LANG`, the
standard `LC_*` settings, `TERM` and the package cache paths `PIP_CACHE_DIR`,
`UV_CACHE_DIR`, `npm_config_cache`, `YARN_CACHE_FOLDER` and `CONDA_PKGS_DIRS`. If they are set,
tests also get the places of browsers: `PLAYWRIGHT_BROWSERS_PATH`, `PUPPETEER_CACHE_DIR`,
`PUPPETEER_EXECUTABLE_PATH`, `CYPRESS_CACHE_FOLDER`, `CHROME_BIN` and `CHROME_PATH`.
They get no `CX_*` variables, tokens or passwords. To pass a setting, use
`["env", "MODE=test", "node", "test.js"]`. A test can still read every file that
the workflow can read.

`TMPDIR` is a private directory in which programs can run, unlike `/tmp`. It is
`/cx-env/t/ID` without the hyphens of the ID, which leaves 65 bytes for socket
paths. CX removes it at the end.

CX can reuse a local pass only within the same workflow. The worktree must
be clean before and after the test and at reuse. The commit, base revision,
check name and arguments, time limit, CX version, selected development
environment and settings passed to the test must match. Temporary directories,
process IDs and sockets can change. CX stores a digest of the inputs.
A revised brief can keep passes for unchanged tests. Older workflows without
these records run every test.

A new attempt replaces any earlier pass, even if it fails, times out or is
interrupted. After [recovery](WORKFLOWS.md#explicit-recovery-and-storage),
CX runs that test at the next check step. To discard all passes on a paused
individual workflow, use `cx workflows resume ID [PROJECT] --fresh-checks`
or `cx-workflow resume ID --fresh-checks` inside CX. Look for `reused` and
`passedAt` in status, `check-reused` in events and `checks.reused` in the
issue report. Final acceptance still requires every check to pass on the
current commit. Local passes never count as GitHub checks.

A check can leave files, such as reports or a changed lock file. CX removes them and restores
the commit, so that they never reach a pull request. Files that Git ignores stay. A pass
counts for a later step unless the check changed a file of the project. CX also takes back
what a reviewer leaves. It [keeps a copy](#repeated-steps), and `files-taken-back` in
`cx workflows events ID` names the files.

A check that does not finish in time has failed. If the same check does not finish or
cannot start twice in a row, CX asks you instead of using up more rounds. The same goes for a test
that misses its browser. Programs that a worker installs outside of the project are gone with
the container. Keep a browser in the environment of the project, which stays, and name the
place in the test:

```bash
PLAYWRIGHT_BROWSERS_PATH=/cx-env/browsers npx playwright install chromium   # once, in a session of this project
cx workflows supervise QUEUE --check-for '81:web=env PLAYWRIGHT_BROWSERS_PATH=/cx-env/browsers npm run test:web'
```

When a local check exits with a failure code on a clean, unchanged commit,
CX retries that check once before review. A pass lets review continue without
using a correction round. A second failure goes to review with diagnostics.
If the worker then makes no commit and all local checks pass on that same
commit, CX returns the correction round and requests a fresh review, even at
the limit. If a worker commits before an interruption and the replacement
worker makes no changes, CX reviews the unreviewed commit after recovery.
If there is no implementation commit to review, a revised brief
goes directly to the implementer within the remaining budget.

For every runtime check, CX strips terminal controls and redacts recognized
credentials before saving the combined output (up to 256 KiB) in a separate
private file beside `state.json`. The status excerpt is
at most 2 KiB. Sessions shows the last two lines for up to four failed checks.
The worker and reviewer receive failure excerpts as untrusted program output.
CX posts each review round with findings and evidence. It replaces verbatim
diagnostic lines and private log paths with a reminder. Reviewers may name
tests and quote a short message as evidence.
Keep logs private. Redaction cannot recognize every secret. A timeout or
launch failure still stops the run, with diagnostics saved for inspection.

CX tells each worker to run only the tests that belong to its change, because CX runs all
checks itself on the commit afterwards. Only these results count. A worker can run
`cx-workflow checks NAME` in the worktree to repeat one check as CX runs it, or
`cx-workflow checks` for all of them. This prints names and exit codes, and records nothing.

<a id="limits"></a>
<a id="limits-and-defaults"></a>

## 🚧 Limits and Defaults

Set these in the `limits` object of a brief:

| Field | Range | Default |
|---|---|---|
| `tier` | `standard`, `extended` or `marathon`: the [defaults](WORKFLOWS.md#limit-tiers) for everything that you do not set yourself | `standard` |
| `actionSeconds` | 60 to 14400 | 3600 for an implementation, 1800 for a review |
| `reviewSeconds` | 60 to 7200, only for reviews | `actionSeconds` if you set it, otherwise 1800 |
| `checkSeconds` | 60 to 21600, for each test | 1800 |
| `runSeconds` | 60 to 604800 | 43200 (12 hours). None in a supervised batch |
| `retries` | 0 to 5. How often CX [repeats a failed step](#repeated-steps) by itself | 5 |
| `stallSeconds` | 60 to 604800 | 900 |
| `correctionRounds` | 1 to 100 | 10 for new issues, 3 for manual workflows |

`actionSeconds` replaces both defaults, unless `reviewSeconds` is there. When `runSeconds` is over, CX finishes
the current step and pauses. `resume` starts a new interval. In a batch, each
issue has its own interval, and the batch itself has no limit.

For issues, set them at the start, for example with
`--owner '{"checkSeconds":7200}'`, or in one of the [two files](#issue-settings). To change the
limits of a workflow that runs, pause it after CX posted its plan and
[revise the brief](#brief-revisions).

These limits are fixed:

| Item | Limit |
|---|---|
| Brief | 32 KiB |
| Instruction files | 32 KiB each |
| GitHub response | 256 KiB |
| Output of a local check | None. CX keeps the last 256 KiB |
| One event of a CLI turn, such as the output of one command | 16 MiB |
| Messages that CX keeps from a CLI turn | 2 MiB |
| One GitHub request | 30 seconds |
| GitHub refresh while waiting | 2 minutes, or at once after an event |
| Events | 4,096 in total, 256 pending, 8 MiB file |
| Public plan / dispatch comment / review comment | 48 KiB / 4 KiB / 16 KiB |
| New feedback per read / retained maintainer feedback | 48 KiB / 64 KiB |
| Findings per workflow | 64, 128 with Extended and 512 with Marathon limits. Later ones are only notes |
| Findings that an assistant reads in full | All that are open, and the last 64 that were settled |
| Issues of a queue | 500 that are not finished, and 2,000 in total |
| Comments on an issue at its start | 500 |
| Tries for a check that [gets no machine](#checks-without-a-machine) | 45. GitHub allows 50 within 30 days |
| Conversations per workflow | 1,024 |
| Updates from the default branch per PR | 10, 30 or 100, by [tier](WORKFLOWS.md#limit-tiers) |
| Time for GitHub to show a pushed commit on the PR | 1 minute |

At a fixed limit, CX stops and keeps everything for inspection. A step that is
too long gets SIGTERM, then SIGKILL after two seconds.

<a id="manual-briefs"></a>

## 📁 Manual Briefs

A brief describes a task without a GitHub issue. Write it in a private JSON file
outside the project, then run these commands inside a CX session:

```bash
cx-workflow validate --brief /private/brief.json
cx-workflow start --brief /private/brief.json --authorize --background
```

`validate` shows the base commit and the instruction files, and starts nothing.
Without `--background`, `start` stays in the foreground.

```json
{
  "task": "fix-local-parser",
  "objective": "Handle empty parser input",
  "repository": "/workspace/main",
  "base": "HEAD",
  "platform": "codex",
  "scope": ["Handle empty input and add a regression test"],
  "exclusions": ["No release or remote writes"],
  "constraints": ["Keep the behavior for other input"],
  "acceptance": ["Empty input returns the documented result", "The test passes"],
  "decisions": [],
  "actions": ["implement", "check"],
  "checks": [{"name": "regression", "argv": ["node", "tests/parser.mjs"]}]
}
```

### Brief Fields

| Field | Required | Content |
|---|---|---|
| `task` | Yes | A stable name. A second start with the same name in the same repository is refused |
| `objective` | Yes | One sentence |
| `repository` | Yes | Absolute path of the checkout, as seen inside CX |
| `base` | Yes | Commit or branch to start from |
| `platform` | Yes | `codex` or `claude`. Has to match the session |
| `scope`, `acceptance` | Yes | Lists of text with at least one entry |
| `exclusions`, `constraints`, `decisions` | Yes | Lists of text. Can be empty |
| `actions` | Yes | `implement`, and as needed `check`, `push`, `draft-pr`, `merge`, `close-issue` |
| `checks` | No | List of `{name, argv}`. Names are unique, up to 120 characters. Needs the `check` action |
| `limits` | No | See [Limits](#limits) |
| `github` | For GitHub actions | See [GitHub Fields](#github-fields) |
| `cleanup` | No | `none` (default), `on-success` or `on-success-delete` |
| `reuse` | No | See [Reuse Files](#reuse-files) |
| `workers` | No | See [Native Workers](#native-workers) |
| `sandbox` | No | Codex only: `read-only`, `workspace-write`, `danger-full-access` |
| `permissionMode` | No | Claude only: `manual`, `acceptEdits`, `plan`, `dontAsk` |
| `profile` | No | Codex only: a named configuration profile |
| `model` | No | A model that your account can use |
| `watch` | No | A read-only `cx-watch` source with its arguments, such as `["file", "--path", "/workspace/main/build-status"]` |

Without `sandbox` or `permissionMode`, the settings of the CLI apply. Permission
options of your current session are not passed on. A brief that contains the
value of a secret environment variable is refused.

**Result.** A local workflow ends as `completed` when the coordinator approved
the exact commit, the worktree is clean and all tests passed on that commit. The
commit is on the local branch `cx-workflow/ID`.

**No change needed.** If the brief allows `push`, `draft-pr` or `merge`, or the
commit differs from the base, the coordinator can approve without an
implementation. CX then runs the tests and asks for a second approval of the
same commit.

### GitHub Fields

```json
{
  "actions": ["implement", "check", "push", "draft-pr", "merge"],
  "github": {
    "repository": "OWNER/REPO",
    "branch": "feature/scoped-fix",
    "baseBranch": "main",
    "title": "Handle Empty Parser Input",
    "body": "Refs #25.",
    "issue": 25,
    "requiredChecks": [{"context": "Offline checks", "appId": 15368}],
    "mergeMethod": "merge",
    "completeIssue": false
  }
}
```

Add these to the fields above.

| Field | Content |
|---|---|
| `repository` | `OWNER/REPO`. Has to match `origin` |
| `branch` | Branch on GitHub. Default: the local branch `cx-workflow/ID` |
| `baseBranch` | Target branch. Default: `main` |
| `title`, `body` | Needed for a new PR. Use `Refs #N`, never `Fixes` or `Closes` |
| `pr` | Number of an existing PR, instead of `title` and `body`. The base has to contain its current commit |
| `issue` | Issue to watch and, if allowed, to close |
| `requiredChecks` | Required list, can be empty. Names, or `{context, appId}`. GitHub Actions has app ID 15368 |
| `mergeMethod` | `merge` (default), `squash` or `rebase` |
| `completeIssue` | `true` allows closing the issue. Needs the actions `merge` and `close-issue` |

`merge` needs `push`, and either `draft-pr` or `pr`. CX publishes only after the
coordinator approved the local commit. With `push` alone, CX can wait for checks
on the branch without a PR. If nothing is new compared with the base branch on
GitHub, the workflow stops as `blocked`.

### Reuse Files

To build on an earlier workflow, set `"reuse": {"workflow": "ID"}` and use its
accepted commit as `base`. CX copies the files that Git ignores, such as
installed packages. Files that Git neither tracks nor ignores stay behind.

The earlier workflow has to be completed or cancelled, idle, in the same project
and clean at that commit. Links that lead outside the checkout and test scratch
directories are skipped. Add `"optional": true` to start without the files if
copying fails. Programs that contain absolute paths may have to be rebuilt.

### Cleanup Modes

| Mode | After success |
|---|---|
| `none` | Everything stays |
| `on-success` | Archives the conversations. Removes the worktree, the local branch and the container |
| `on-success-delete` | The same, but deletes the conversations permanently |

`CX_WORKFLOW_CLEANUP`, set before you start CX, changes the default for manual
workflows to `none` or `on-success`. The worktree is removed only if it is clean
and its commit is on GitHub. CX first copies ignored files to `artifacts/`, so
that `reuse` still works. `cleanup` in `status` shows what was kept, and why.
Failed, blocked, cancelled and uncertain workflows are never cleaned up
automatically.

<a id="brief-revisions"></a>

### Brief Revisions

A revision replaces the brief of a workflow that is stopped and not finished.
The state has to be `paused`, `blocked`, `interrupted`, `ready` or
`needs-recovery`.

```bash
cx workflows revise ID [PROJECT] --brief FILE --authorize [--resume]   # on your computer
cx-workflow revise ID --brief FILE --authorize                         # inside CX
```

**While the workflow works,** add `--between-steps` in either place. The new brief then counts from the next step
on, and nothing is interrupted. If the step ends in a question first, the issue goes on with the new brief. An answer
or other checks that arrive in the meantime stay. This works from the moment when CX has posted its plan until the merge
begins. If CX cannot take the brief after all, the issue stops with a question.

- **The file** has to contain the complete brief. On your computer, it has to be
  a regular file that you own, with at most 32 KiB. Keep `repository` as the
  path inside CX.
- **You cannot change** `task`, `repository`, `base`, `platform`, `profile`,
  `reuse` or the GitHub `repository`, `branch`, `baseBranch`, `pr` and `issue`.
- **Before CX posted the plan of an issue,** you can change only the objective,
  scope, exclusions, constraints, acceptance criteria and decisions. `scope` and
  `acceptance` are still empty then, so fill in both.
- **Afterwards** the workflow is `paused`, the revision number goes up, and
  earlier approvals and test results no longer count. The old brief is kept.
  Used rounds are not given back.
- **If an issue already has a commit,** the coordinator first decides whether its content has to
  change. If so, a worker starts at once, without another review of the old commit. Otherwise
  the commit gets its checks and a fresh review. A worker also starts at once if you only raised
  a limit after a review that left findings open. CX reviews every result of a worker before
  the merge.
- **A single workflow** needs its running container. After a reboot, recover it
  first. `--resume` continues the workflow.
- **An issue in a batch** cannot use `--resume`. Revise it, then resume the
  batch.
- **With an unknown step,** the state stays `needs-recovery` until you recover.

[Sessions](SESSIONS.md#workflow-groups) can revise a paused workflow of the
current project and account. It changes the same text fields as above, and shows
every change before you confirm.

<a id="checks-without-a-machine"></a>

### Checks Without a Machine

GitHub also reports a failure if it never gave a check a machine, for example because the included minutes of
GitHub Actions are used up or a payment is missing. No test has run then. CX recognizes this from the empty job,
uses no correction round for it, and shows the reason that GitHub gives. The issue waits and gives its place to
another one. In a queue that CX looks after, you get one message, also if the work itself still goes on.

Until a check has really run, CX leaves the branch as it is, also if the default branch moves on. A restart then costs
no review and none of the updates from the default branch.

If the workflow may merge, CX starts these jobs again after 15 and 30 minutes, then less and less often, down to once a
day, and 45 times at most. That needs a token with *Actions: write*. Without it, start them again on GitHub, and CX goes on by itself.

<a id="github-access-and-merging"></a>

## 🔑 GitHub Access and Merging

### When CX Merges

All of this has to be true for the exact commit:

- The coordinator approved it, and the worktree is clean. If CX may close the issue, the
  coordinator also confirmed that the whole issue is complete.
- All local tests passed.
- All required checks succeeded. They come from the brief, repository and
  organization rules, and classic branch protection. A check bound to an app has
  to come from it.
- The latest run of every Actions workflow on the commit succeeded, required or
  not.
- No new comment, review, check result or commit arrived since the approval.
- GitHub reports the PR as open and mergeable, and required approvals are there.
- The commit contains the latest commit of the target branch.

Missing, queued, failed, neutral and skipped required checks do not count as
success. Discovered jobs with `if`, path filters or a `types` list missing
either `opened` or `synchronize` only have to succeed when they run. This also
applies to jobs that depend on them through one or more `needs` declarations.
The plan names the conditional prerequisites for each job. CX ignores
a skipped run only if all its jobs are skipped and have a condition.
GitHub-required jobs remain mandatory. `waitReason` names outstanding
checks. A failed job goes back to the implementer for correction.

**Drafts.** When the plan is made, CX also notes which workflows GitHub can skip as a
whole, and which start for `ready_for_review` (`draftWorkflows` in the plan). If only
checks from these are missing, CX marks the draft ready after the last review. They have
to pass before another last review leads to the merge. CX also gives other jobs
that start for `ready_for_review` two minutes to appear, also if you have marked the draft
ready yourself. A file that CX cannot read is not in the plan, and then a skipped run blocks the merge.

If such a required check does not start, CX asks you what to do. It asks at once if GitHub
skips the check again, if it does not start for a new commit, or if CX may not mark the
draft ready (`--no-merge`). Otherwise it waits ten minutes first.

**Workflows that are switched off.** If a discovered job has no run, CX asks GitHub
whether its workflow is switched off, and then no longer waits for it. The journal
has one `workflow-switched-off` entry for each file. Checks that GitHub or your
`requiredChecks` name stay required.

**Checks that change during the merge.** With the issue preset, a last review gets them
and decides whether the issue is complete. Without it, or with `--stop-at merge`, the
workflow stops. `resume` finishes it if nothing but checks has changed and all of them
have passed, by the list from the review before the merge. Runs that GitHub skipped do not matter.

CX stops on unreadable branch rules unless GitHub explicitly says the plan
or repository visibility prevents their use. The issue plan identifies those
limits. If GitHub rejects drafts as unavailable, CX opens an ordinary PR
marked as work in progress and applies the same review and merge checks.
CX removes its notice after checks and review pass, including with
`stopAt = "review"`. With `stopAt = "draft-pr"` the notice stays in place.

If the target branch moves, CX merges it locally, tests, pushes and reviews
again. A clean update does not use up a round. A conflict goes to an implementer
and does. The brief has to allow `push`.

### How CX Merges

CX asks GitHub for a merge of the reviewed commit with `bypass_rules: false`,
then waits for GitHub's confirmation. It never uses administrator rights to pass
rules. If a merge queue is active, it asks you to add the PR to the queue, and goes on when
it is merged.

| Method | Title | Message |
|---|---|---|
| `merge` | `Merge pull request #N: PR title` | `Reviewed head SHA; CX workflow ID.` |
| `squash` | `PR title (#N)` | The same |
| `rebase` | None | None |

CX refuses to merge if the PR text contains a closing keyword such as `Fixes #25`, or if a
commit message closes another issue. It rewords such commits of a worker before the first
push. It closes an issue only as its own step, after a
confirmed merge and an approval that covers the whole issue. If a new comment
arrives during the merge, a new review looks at it before CX closes the issue.

**If you merge or close the pull request on GitHub,** CX accepts that. After a merge, a new
review looks at the whole issue, and CX closes it or asks you. It works as well if GitHub
deletes the branch after the merge.

### GitHub Writes

Before each push, comment, PR change, merge or closing, CX saves what it is
about to do. If the answer is lost, CX asks GitHub for the result and writes nothing
meanwhile. If GitHub still shows the state from before the write two minutes later, the
write never arrived, and CX goes on as if GitHub had refused it. In every other case it
stops with `needs-recovery`. CX recognizes its own comments by a hidden marker and the
author.

Pushes use the token through `gh` and go only to the branch in the brief, only
as fast-forward. If somebody else pushed to that branch, CX stops.

<a id="token-permissions"></a>

### Token Permissions

These are the names that GitHub uses for fine-grained tokens:

| Step | Request | Permission |
|---|---|---|
| Every check of the PR | Repository, branch rules | Metadata: read |
| | Branches and commits | Contents: read |
| | Classic protection, if the branch is protected | Administration: read |
| | Commit statuses | Commit statuses: read |
| | Check runs | Not available to fine-grained tokens in private repositories |
| | Actions workflows, runs and jobs | Actions: read |
| | PRs, reviews and review comments | Pull requests: read |
| | Issue and its comments | Issues: read |
| Plan and review comments | Comment on the issue or PR | Issues: write |
| `push` | `git push` | Contents: write. Workflows: write for workflow files |
| `draft-pr` | Create the PR, mark it ready | Pull requests: write |
| `merge` | Merge | Contents: write |
| | Start checks again that [never got a machine](#checks-without-a-machine) | Actions: write. Without it, you start them again on GitHub |
| `close-issue` | Close the issue | Issues: write |

If GitHub refuses to show check runs (403), CX compares the latest push and
pull request jobs for the exact commit. An unbound name can also match a
commit status. Only Actions jobs can satisfy a binding to GitHub Actions
(app ID 15368) in this mode. `status` shows the source as `checks` or `actions`.

For third-party check runs or bindings to other apps, use a classic token with
the `repo` scope, plus `workflow` if workers change workflow files. When GitHub rejects a read,
the message names the request and the permission it requires, for example
`GitHub branch-protection read rejected (403); needs Administration: read`.
If GitHub reports SAML enforcement, CX asks you to verify single sign-on
authorization for the organization.

<a id="batch-scheduling"></a>

## 🚀 Batch Scheduling

- **Order.** Issues run in the order that you gave, after their dependencies.
  Circular dependencies are refused. All issues have to use the same CLI.
- **Start.** CX reads the text and settings of an issue again when it starts. If
  the CLI or `stopAt` changed since the plan, the issue fails.
- **Dependencies** come from lines with `depends on` or `blocked by`, unchecked
  task list items and GitHub's blocked-by relation. Only issues of the batch
  count, also those that join later. A dependent issue starts after the merge of the other one.
- **Overlap** matters only with `--parallel`. It is an estimate from file names
  in the title and text, compared with the files of the repository. Test
  commands and files described as read-only or unchanged do not count. The later
  issue waits until the earlier one has ended, merged or not. The queue names the
  issue and the file that it waits for.
- **GitHub does not answer.** After a server error, a rate limit or without a
  connection, CX starts no new issue (`waiting-github`). It asks again after 10
  seconds, then less and less often, down to every five minutes, and goes on by
  itself. If GitHub answers only in part, an issue whose start failed has its own
  next try, and the others start meanwhile. CX gives it up after eight tries if
  others can start, and otherwise after six hours. An issue in progress repeats a
  read request for up to two hours. CX never repeats a write request by itself.
- **Load.** With `--parallel`, CX starts no second issue while the load average of
  the last minute is at least the number of CPUs. One issue always works.
- **Budget.** `--budget` counts input and output tokens of all issues. Unknown
  numbers count as zero. Issues that were skipped for the budget stay skipped.
  Start them in a new batch.
- **Merging.** Batches of the same project share a lock, so that one PR merges
  at a time. Batches always use merge commits. If the merge of another issue of the same
  batch has an unknown result, the others wait until it is settled.

A sequential batch stops at an issue that needs recovery. A parallel batch holds
back only the issues that depend on it or overlap with it.

**Resume.** On the host, `issues --resume ID` fills each omitted `--cli` or
`--account` from the saved batch before selecting an account. Explicit values
must match. For older records missing either value, use the original options
or a matching default. Inside CX, use the original CLI and account.

`issues --resume ID` continues issues that were idle when the batch
stopped. CX checks the recorded stop, the worktree, the conversations and GitHub
first. It also continues issues that you recovered or revised, and those that
reached the run limit. A blocked issue without a new brief stays stopped. A
resume is refused while the batch still runs. If CX cannot tell whether a
comment was posted, it checks GitHub and never posts twice.

**Where it runs.** On your computer, a batch runs in one container that Docker
removes at the end. `--background` keeps a launcher running and prints its log
file, `batch-*.log` in the CX data directory. If the start is not confirmed,
read that log before you try again. Inside a session, the batch runs in the
session's container, and its log is `batches/ID/consumer.log`.

**Single issues of a batch.** `status`, `events`, `cancel`, `revise`, `recover`
and `cleanup` work with the workflow ID. To discard saved local passes after
a brief revision or run limit, stop the batch and use
`resume WORKFLOW_ID --fresh-checks`, then `issues --resume BATCH_ID --authorize`.
The issue stays paused until the scheduler resumes it. Plain `resume`, `pause`,
`revise --resume` and `recover --container-gone` do not apply to batch members. After a restart, use the previous
workflow ID with `status` or `events` to inspect the cancelled or failed run.
Use the replacement workflow ID for controls.

<a id="supervision"></a>

### Supervision

`cx workflows supervise` starts a batch and looks after it, or adopts a batch or single
workflows by their full IDs. `--max-active` is 1 to 20, `--interval` 15 to 300 seconds
(default 60). `--board`, `--exclusive`, `--cli` and `--account` apply to a
new batch, and so do `--check`, `--check-for`, `--skip-check`, `--draft` and `--continue-drafts`. Put other options of
`cx workflows issues` after `--`, for example `-- --no-merge`.

| Option | Effect |
|---|---|
| `--repository DIR` | The [repository](WORKFLOWS.md#several-repositories) in the project or in a folder from `--add-dir`. In a session, use `--project DIR` or change to it |
| `--add-dir DIR` | Another folder for the workers. Repeatable. A session passes on its own. CX saves them on your computer for every later start of a queue or a background batch |
| `--continue-drafts` | Continue the [pull requests](WORKFLOWS.md#existing-pull-requests) that belong to the issues |
| `--draft ISSUE=PR` | Continue exactly this pull request. Repeatable, or a list such as `35=80,37=79` |
| `--share-limit` | One limit together with the other queues of this repository that have this option. It is one number for all of them, and the last `--max-active` counts |
| `--across-repositories` | With `--share-limit`: one limit for all repositories in the project folder. If one queue of a repository has it, it counts for the others that share a limit there |
| `--limits TIER` | [How far CX goes](WORKFLOWS.md#limit-tiers) by itself: `standard`, `extended` or `marathon` |
| `--limits-for ISSUE=TIER` | Other limits for this issue only. Repeatable |
| `--max-rounds N` or `tier` | The correction rounds of each issue, also for a queue that runs. A number counts more than the tier of the queue. `tier` goes back to what the tier allows |
| `--tokens-per-day N` | Start no new step after this many input and output tokens on one day, such as `50M`, until the next midnight of your computer. The conversations that answer questions are not measured. `none` removes it |
| `--check-for ISSUE:NAME=COMMAND` | A local test for this issue only. It replaces one with the same name. Repeatable |
| `--skip-check ISSUE=NAME` | This issue goes without this check. The checks `offline`, `docs` and `diff` always run, and one other test has to remain. Repeatable |

`supervise QUEUE` with `--max-active`, `--share-limit`, `--limits`, `--limits-for`, `--max-rounds`, `--tokens-per-day`, `--continue-drafts`,
`--draft`, `--check-for`, `--skip-check` or `--board-status` changes a queue that runs. A new limit does not interrupt anything: what works already ends its step first.
For several single workflows, `--max-active` also keeps their order: CX pauses the later ones
between two steps and continues them one after the other. If you continue one yourself, CX leaves
it alone. `cx workflows pause ID --between-steps` is the same kind of pause. A
workflow from before CX 2.7.2 does not know it. It goes on until it has ended, and the state says so. `--stop` continues what
waited for its turn.

`supervise QUEUE --retry NN` lets the supervisor recover an interrupted issue once more, with all
its checks. It is the way for a session if the worker ran in another container, because only the
computer can prove that this container has stopped. It approves nothing.

`supervise QUEUE --answer NN --after REF[,REF...]` saves [an answer that waits](WORKFLOWS.md#saved-answers) for other issues or
pull requests. Give the words with `--text` or `--text-file`, up to 6,000 characters. `REF` is `#85`, `OWNER/REPO#62` or a link, and the
saved answers of one queue can wait for 20 of them together. `--question ID` refuses if the issue asks something else by now.
`waitsFor` in `supervision-status --json` shows the last state of each one: `open`, `done`, `dropped` (closed as not planned or without a
merge), `unproven` (closed without a merged pull request that belongs to it) or `hidden` (CX cannot read it). CX looks about every two minutes with
the GitHub login of the queue. The workers get the names, pull requests and commits. Before CX posts a plan or a review, it removes those of other
repositories that the issue does not name itself. The workers are told not to write them into files and commits, which CX cannot check. A queue with a saved answer
does not end. With an older CX version in its container, the queue starts to look after it has moved to the new one. If it cannot move by itself, CX tells you.
If the answer cannot be given, for example because Docker does not answer, CX tells you once and tries again with longer pauses. Other options of `supervise` cannot be used together with `--answer`.

`supervise QUEUE --restart` starts the container of a queue again, for example after an upgrade. It
refuses while an issue is in progress. If the queue runs inside a session, close that session first.
After `--stop`, issues that wait for others outside of the queue do not start. The batch ends, and
they wait until you hand it over again. `cx workflows issues --resume` does not start them either, as
long as the others are open.

After `--`, a session can only use options that restrict or describe the work, such as `--check`,
`--no-merge` or `--max-rounds`. The project, its folders and the account are fixed.

**From a session,** use `cx-workflow supervise` with the same options. The project and the
account are those of the session, and it sees only queues of its project. The workers of a
batch cannot use these commands. You get a notice about each queue that a session starts.
A project can have several queues. A second one for the same board and repository is refused, and a board
leaves out issues that another queue has, until that one ends or gives them up. The queue keeps the
settings of the start, such as `CX_GH_TOKEN_FILE` and `CX_IMAGE`.

**The login for GitHub** only comes from the file in `CX_GH_TOKEN_FILE`. A session that signs in
in another way can use `gh`, but a queue continues in its own container and cannot. CX warns
you at the hand-over. A queue keeps the last file that it was started with. To give it a login, or
a new one, run this on your computer. The file has to exist, and what is in progress without a
login is interrupted and recovered:

```bash
CX_GH_TOKEN_FILE=~/.config/cx/github-token cx workflows supervise QUEUE --restart
```

One process per computer looks after all queues. It starts when needed and ends without
work. A running bot starts it again after a restart of the computer. It uses the same `cx`
commands as you do and holds no credentials.

| Policy setting | Meaning | Default |
|---|---|---|
| `[[answers]]` with `answer`, and `match`, `issues` or both | Rules for questions, at most 50 | None |
| `[[answers]]` with `files` and `issues` | Sensitive files that these issues may change, by their exact names in the repository. CX approves them, at most twice for the same files of an issue | None |
| `questions` | Who decides other questions: `"owner"` or `"assistant"`. `--decide` chooses the second if the policy says nothing | `"owner"` |
| `guidance` | What an assistant should know for its decisions, at most 8,000 characters. If it says what to do, it also answers a question that [only you can answer](WORKFLOWS.md#keep-a-queue-moving), at most twice for an issue. CX then passes it on as a whole, or if it is longer than 3,500 characters, its sections under the highest headings | Empty |
| `conversation` | `"codex:ID"` or `"claude:ID"` of a conversation in the same project that decides, through the Discord bot | A new one that can only read |
| `recover` | Recover an interrupted issue, with growing pauses: up to eight times while it finishes nothing new, and 20 times in total, or more often with [higher limits](WORKFLOWS.md#limit-tiers). After an expired login, every hour for two days | `true` |
| `abandon` | Give up a [worker without a proven result](#interrupted-native-workers) when CX recovers an issue | `true` if an assistant decides, otherwise `false` |
| `resume` | Start a batch again that ended without finishing, and give a single workflow another run after the usual 12 hours | `true` |
| `clean` | Stop [leftover processes](#leftover-processes) before the work goes on | `true` |
| `remind` | Repeat notices that are still open | `true` |
| `summary` | One message each morning at 8 with what was finished, what is in progress and what needs you | Only with Marathon limits |
| `update` | Move the queue to a new version of CX as soon as its image is built. Each issue ends its step first, which can take up to an hour, and nothing is lost. This needs a queue with a container and a [login](#github-access-and-merging) of its own. Otherwise you get one message | `true` |

After many decisions, CX shortens the oldest ones in the brief. The revisions of the workflow keep the full words.
With `questions = "assistant"`, a new conversation gets the question. Its
container has the project and the work read-only, no GitHub token and no connection to your
computer. With `conversation`, the bot puts the question there as a
message. The assistant ends its reply with a decision or hands the question to you, and CX
applies the decision. If it does not decide after three tries of 30 minutes, you are asked. The same
applies after five questions in a row without a new commit, or after 20 questions of one issue, or later with [higher limits](WORKFLOWS.md#limit-tiers). You get
a notice before the last decision. Questions about sensitive files and limits always go to you, except files that a rule with `files` names.

`supervision-status QUEUE --json` has `"schema": 1` and these fields. Times are UTC or `null`:

| Field | Content |
|---|---|
| `supervisor` | Whether the process runs or hangs, and its last sign of life |
| `lastAttempt`, `lastSuccess`, `failedLooks`, `error`, `nextLook` | The last looks at the state. A growing gap between the first two means that CX cannot see the queue |
| `lastProgress` | The last new step, commit, check, CI result, write or question. Reading the same state again does not count |
| `board`, `refused` | The board with its last error and the time of its `next` try, the columns that CX takes and the cards that it leaves, and as `missing` a chosen column that the board does not have. Issues that CX cannot take, with the reason. It looks at them again every hour |
| `repository`, `limit`, `sharesLimit` | The folder of the repository, and how many issues may run at once |
| `limits`, `today` | The [tier](WORKFLOWS.md#limit-tiers) of the queue. The measured `tokens` since midnight, the `most` that you allow, and `waitsUntil` if they are used up |
| `issues` | For each issue `state`, its `limits`, `reason`, `lastSeen`, `lastProgress`, `phase`, `worker`, `revision`, `baseHead`, `candidateHead`, `question` and `nextCommand`. After a recovery also `tries` at the same step, and `nextTry` as long as CX tries again. A question has `answeredBy`, the `reason` if you have to answer it, and `decisionsLeft` for an assistant |
| `nextStart` | When CX starts a batch again that has ended |
| `incidents` | What happened, `actions` with their `authority` and result, the time of the next check in `followUp`, and the `notice` with the ID of its message once it arrived |

An issue is `working`, `checking`, `waiting`, `queued`, `revised`, `pending`, `question`,
`recovery`, `usage-limit`, `stopped`, `paused`, `run-limit`, `owner`, `unreadable`, `done`,
`failed`, `cancelled`, `parked` or `skipped`. CX writes each action down before it runs. If it is stopped in between, the
outcome counts as unknown, and CX looks at the state again before it does anything else. An
answer belongs to one question and can never count twice. An accepted command does not end an
incident. If nothing moves within 10 minutes after it, CX tries again as described above, or tells you.

`supervision-events QUEUE --since ID` prints the journal, one JSON object per line. The
records are in `supervisor/` in the CX data directory and readable only by you.

<a id="native-workers"></a>

## 🤖 Native Workers

A worker can start in two ways:

| `dispatch` | How it works |
|---|---|
| `independent` | CX starts the implementer as its own CLI process |
| `native` | The coordinator starts it with the CLI's own agent tool, and CX verifies the call |

Issue workflows use `native` by default. Manual workflows use `independent`,
unless the brief contains:

```json
"workers": {"dispatch": "native", "hookAuthorization": "authorize"}
```

Native workers are a preview. They need exactly Codex CLI 0.180.0 or Claude Code
2.1.358, the versions in the CX image. Other versions are refused. To use issue
workflows with another version, use `--owner '{"dispatch":"independent"}'`.

`hookAuthorization` allows CX to add a hook to the CLI for these turns only. The
hook allows exactly one call with the prepared task and refuses changed,
repeated, nested or background calls. It does not change your CLI settings and
does not grant permissions. CX refuses to start if another hook could change the
call.

The worker gets the brief and the task, but not the coordinator's conversation.
While it runs, the coordinator can only wait. CX accepts the result only if the
CLI's own records prove that this worker completed. Tests and a separate review
follow. A refused call is recorded in `hook-denied.json` and in `status` as
`nativeDenial`.

### Codex Workers

- The coordinator calls `spawn_agent` with `fork_turns="none"`. One worker runs
  at a time, and it cannot start others.
- Codex can encrypt the task text on its way to the worker. CX then verifies the
  task name, the options and which call created the worker, but not the text
  itself. The record shows `messageForm: "encrypted"`.
- If CX could not read the finished turn in time, `recover --reconciled` reads
  the records again. It does not repeat the work.

### Claude Workers

- The coordinator calls `Agent` in the foreground, with the type
  `general-purpose`.
- CX reads the effective settings and hooks before the turn and before each
  call.
- Custom agent definitions and Skills are refused.
- The worker belongs to the coordinator's conversation. You cannot open, archive
  or delete it separately.

<a id="two-worker-batches"></a>

### Two-Worker Batches

Add `"maxConcurrent": 2` to `workers` in a manual brief to let the coordinator
split a task into two parts that run at the same time. The default is 1. The
coordinator describes the parts as `assignments` with `name`, `mode`
(`implementation` or `analysis`), `files` and `instructions`.

- At most one of the two may change files. The other one, or both, only analyze.
- Each part has a name with at most 32 characters, instructions and its own list
  of exact file paths. The lists cannot overlap or contain directories or links.
- The worktree has to be clean before and after. CX checks that every new commit
  changes only files of the writer.
- Both parts together count as one round. If one has no known result, both need
  recovery.

The file lists are rules for the workers and a check of the commits. They do not
prevent a shell command from changing other files.

### Commits by CX

Workers often have no permission to commit in a worktree. After a worker has
proven that it is done, CX commits the remaining changes itself:

- It adds only the changed files, and in a two-worker batch only the writer's
  files.
- It refuses symlinks, submodules, type changes and unmerged files.
- It does not run Git hooks. Your tests run afterwards.
- It uses `user.name` and `user.email` of the repository and never invents them.

CX never commits after an interruption or for a result that is not proven. If
the commit is refused, fix the cause and recover. The implementer does not run
again.

<a id="parent-delivery"></a>
<a id="delivery-to-a-conversation"></a>

## 💬 Delivery to a Conversation

CX can send notices to the conversation that started a workflow. This is
optional and works only in some sessions. Otherwise use Sessions or `status`.

```bash
cx-workflow issue 42 --authorize --background --parent-current
cx-workflow start --brief FILE --authorize --background --parent-current
cx-workflow parent register ID --current --authorize    # for a running workflow
cx-workflow parent run ID                               # then start the receiver
```

`--parent-current` also works with `issues`, and always needs `--background`. A
batch has one receiver, which sends combined reports. Use the batch ID with
`parent`.

- A notice has at most 1,000 bytes: the state, a short report and the command
  for details. It is information, not a permission to act.
- The receiver runs in the session's container and stops with it. Up to 256
  unsent notices are kept.
- Sending does not prove that the notice arrived. CX looks for the exact text in
  the conversation, and never sends an uncertain notice again.
- `parent status ID` shows the state. `parent stop ID` ends only the delivery.
  After an interruption, use `parent recover ID --reconciled`, then
  `parent run ID`.
- After a revised brief, the notices go on by themselves. For a single workflow,
  those that were still waiting say *Outdated* and name the current revision. A changed account, conversation or server ends the
  delivery. CX then names what changed. For Codex, you can register the
  conversation again.

### Codex Delivery

`--parent-current` works in a Codex 0.180.0 session on Linux that uses Codex's
own background server with the default profile. It also works in a terminal
shared with Discord. In that case CX uses the private socket for the displayed
conversation. Switching conversations closes that socket. Check the receiver
status before resuming delivery. CX checks the running server and
the exact conversation, and refuses if anything does not match. It never starts,
replaces or updates a server. Named profiles, embedded sessions and other
containers are not supported.

If you run your own Codex server on a local Unix socket, describe the
conversation in a private file outside the project and use
`--parent-target FILE`, or `parent register ID --target FILE`:

```json
{"schema": 1, "mode": "codex-unix-idle", "endpoint": "unix:///private/server.sock",
 "threadId": "00000000-0000-4000-8000-000000000001", "idleParentOnly": true}
```

Optional fields are `originTurnId`, an exact turn, and `deadline`, a time in
milliseconds since 1970. The receiver waits until your turn has ended, then
queues the notice as a new message. A draft in the input field is not protected
against this. `received` means that a completed turn started with the exact
notice.

If the Codex server restarts, recover the delivery. CX does not switch to
another server or conversation by itself.

### Claude Delivery

Start the session with a time limit in seconds, from 60 to 604800:

```bash
cx PROJECT --agent claude --account NAME --claude-parent-runtime 3600
```

The time starts with the session, not with the workflow. It needs Claude Code
2.1.358, an interactive managed account and no `--settings` option. You cannot
add it to a running session. Your own hooks and permissions stay active.

`submitted` means that Claude received the exact notice. `response-observed`
means that Claude also answered it. When the time is over or the session ends,
delivery stops and unsent notices stay in Sessions. A workflow stays bound to
its first session.

<a id="ownership-and-storage"></a>

## 💾 Ownership and Storage

### Where a Workflow Runs

| Started | Runs in | Stops when |
|---|---|---|
| `cx workflows issue` | Its own container, `cx-workflow-...` | It is finished |
| `issue` or `start --background` in a managed session | Its own container | It is finished, even if you exit CX earlier |
| The same without the host connection of CX | The session's container | The session ends |
| `cx workflows issues` | One container for the batch | The batch ends |
| `issues` in a session | The session's container | The session ends |

Nothing survives a shutdown of your computer or Docker. The output of
`start --background` says which case applies. If CX cannot confirm the start of
the container, it does not start the workflow a second time. Read
`ID/handoff.json` and `ID.service.log` before you try again. A workflow that was
started from an SSH session uses its connection until the session ends or
the service stops. Exiting CX leaves the independent service running.
Recovery starts the same container without the shared SSH shell or remote
mount. Check the outcome of interrupted remote commands before continuing.

The container of a finished workflow exits by itself, when no notice is still
being delivered. `cx workflows cleanup ID` removes a stopped container. It
also removes the empty SSH mount directories for that service. Cleanup
refuses if the workflow is not finished or a GitHub write has no known result.

### Files

Workflow files are in `workflows/` of the project's environment store:
`/cx-env/workflows` inside CX, and below the path of `cx env which` on your
computer. `CX_WORKFLOW_HOME` changes the directory inside CX. It has to be
private and outside the project.

| Path | Content |
|---|---|
| `ID/state.json`, `ID/events.jsonl` | State and journal |
| `ID/worktree/` | The checkout |
| `ID/issue.json` | The issue text that CX read |
| `ID/revisions/` | Earlier briefs |
| `ID/artifacts/` | Ignored files, saved by the cleanup |
| `ID/consumer.log` | Output of the runner, up to 256 KiB |
| `ID/handoff.json` | Result of the start in its own container |
| `batches/ID/` | Plan, journal and log of a batch |

The data directory of CX has another `workflows/` directory, with the display
data for Sessions and `ID.service.log`, the log of the launcher (up to 64 KiB).
Container output is in `docker logs`. CX does not delete records of finished
workflows.

### Conversations

CX records each conversation of a workflow with its ID and role. While a
workflow is not finished, you cannot archive or delete them. Your own
conversation never becomes part of a workflow. Sessions shows them with the
label `[CX-WORKFLOW]`, which is not part of the saved name.

While a workflow starts a conversation, CX protects possible new participants.
You can still open, archive or delete unrelated conversations that CX can
verify existed before the start. An interrupted start can leave its marker
behind. When its container has stopped or is gone, the marker covers only the
time in which the start could run: `actionSeconds`, at least 15 minutes, plus
5 minutes. CX ignores the marker when the workflow has finished. An explicit
ownership record still protects the conversation until the workflow releases it.

### Account Binding

A workflow stays bound to its account, CLI, login type, profile and data
directory. `run`, `resume` and `recover` refuse a different selection, and there
is no way to move a workflow. CX compares names and paths, not the login itself.
Do not replace the account behind a name while a workflow is unfinished.

<a id="recovery-rules"></a>

## 🩺 Recovery Rules

`recover ID --reconciled` confirms that you inspected the result of the
interrupted step. CX then:

1. Refuses if the workflow still runs, or if one of its processes is alive in the
   same container. CX cannot see a worker that survived in another container.
   Before you use `--reconciled`, make sure that container has ended.
2. Reads the result of an open GitHub write. If GitHub neither confirms it nor still
   shows the [state from before](#github-writes), CX refuses.
3. Makes the checkout again if CX was stopped while Git prepared it.
4. Commits the leftover changes of an implementer whose result is proven.
5. Cancels earlier approvals and returns to the review. A step that was approved
   but had not started yet is kept.

Recovery never repeats a worker turn or a GitHub write. A correction counts
unless CX can confirm that the worker never started. A consumed native intent
with an unknown outcome still counts.
On your computer, a single workflow then continues by itself, unless it was
paused or cancelled. Inside CX, use `cx-workflow run ID`. For an issue in a
batch, resume the batch.

| Option | Effect |
|---|---|
| `--stop-leftovers` | First stops processes of this workflow that a crash left behind. Each one is verified and recorded |
| `--abandon-native` | Gives up a native worker without a proven result |
| `--cleanup-only` | Releases the conversations of a finished workflow. Changes nothing else |
| `--container-gone` | On your computer only. Cancels a workflow whose container Docker reports as missing |

`--stop-leftovers` and `--abandon-native` can be combined. The other two stand
alone.

### Leftover Processes

A finished step can leave a process behind, such as a test database. While the workflow
is blocked or paused, the process stays in the container of the workflow. Other
containers cannot see it, so a missing process ID there proves nothing.

```bash
cx workflows leftovers ID                        # list them
cx workflows leftovers ID --stop --authorize     # stop them
```

CX looks in the container of this workflow, for processes with its marker and their
children. It asks them to end, waits 10 seconds and then ends them. The result names each
process and whether it is gone, and the journal keeps it. A step that is running or was
interrupted is left alone. For the second case, use `recover` with `--stop-leftovers`.

### Interrupted Native Workers

If a native worker was started but its result is not proven,
`recover --reconciled` refuses. You can end this step with `--abandon-native`.
It:

- needs proof that the launcher and all processes of the worker are gone
- keeps all commits, changed files and records
- does not run the worker again and does not give back the round
- returns to the review of what is there, and records a `native-abandoned` event
- refuses if a GitHub write is also open. Resolve that first

The proof is possible in the container in which the worker ran, after CX
restarted that same container, or after your computer restarted. An issue of a
batch whose container is gone therefore needs a restart of your computer. With
`dispatch = "independent"`, this step is not needed.

### Pause and Cancel

Both stop the current step at once. `pause` can be resumed if no step was cut
off. `cancel` is final. Neither removes the worktree, changes or the PR, and a
merge that GitHub already accepted can still complete. If a step was cut off,
the state is `needs-recovery` or the next `resume` asks for recovery. Recovering
a cancelled workflow only reads the results and never continues the work.

### Usage Limits and Logins

If the CLI reports a usage limit or a failed login, CX records the reason and
stops with `needs-recovery`. It does not use another account. A
[supervised queue](#supervision) tries again later. Otherwise, recover after the limit was
reset or you signed in again.

### Locks

- **Git locks.** A killed Git process can leave a file such as `index.lock`. CX removes this one
  in the worktree that it made for the issue, if the container has ended or the file is older
  than five minutes, and records `git-lock-removed`. Any other lock, such as `packed-refs.lock` or `config.lock`, can
  belong to another Git process. `gitLocks` in `status` names it, and CX starts no new worker
  until it is gone. Make sure that no Git process uses the repository, then remove the file yourself.
- **`consumer.lock`.** A command that was killed can leave this file, for example an answer that
  arrived while the container of its queue ended. The next start of the issue removes it, if no
  process holds the issue any more, and records `lock-left-behind`.
- **`recovery.lock`.** If a recovery itself was killed, this file stays in the
  workflow's directory. The next recovery removes it after five minutes, if no process
  holds it any more.

### Restarted and Missing Containers

`cx workflows recover ID --reconciled` starts the stopped container of a single
workflow again. The workflow stays idle until the recovery is done. A pause and
a final state survive any number of restarts.

If the container was deleted, `cx workflows` cannot continue the workflow. `cx workflows status ID`
then names the command that ends it. Check what happened on GitHub first. Only `status` asks Docker
about every workflow. `cx workflows list` and Sessions name the command if the workflow was
interrupted or needs recovery. In every other state, they still show the last saved state.

- `cx workflows recover ID --reconciled --container-gone` cancels a workflow in `waiting` or
  `needs-recovery` and keeps its files. CX refuses it if a live or unverified consumer, a recovery
  lock, an open request or a native worker is left. Afterwards, `issue NN --restart` starts a new run.
- `cx workflows remove ID` works in every state. It ends the workflow and deletes it, and
  [asks before it deletes work](SESSIONS.md#delete-a-conversation-with-everything-beneath-it) that
  is not on GitHub.
- To keep the files of a workflow in another state, run `cx-workflow cancel ID` inside CX. If it
  says that the workflow remains in `needs-recovery`, the first command finishes the cancellation.

<a id="security-properties"></a>

## 🔒 Security Properties

- **Roles are not a sandbox.** Workers have the rights of the CX container and
  of your account: the project, the environment, the network and the GitHub
  token. CX controls its own approvals and merges. It cannot prevent a worker
  with a shell from running other commands.
- **Issue workflows run Codex without its own sandbox** (`danger-full-access`),
  because the container is the boundary. See
  [Access Boundaries](ARCHITECTURE.md#access-boundaries).
- **Text from GitHub is untrusted.** The coordinator uses the issue and the
  comments that exist at the start to write the plan. Later comments cannot
  change the scope. No text from GitHub can add commands, give permissions or
  change execution settings.
- **Workers cannot authorize.** `run`, `resume`, `recover`, `revise`, `parent`
  and new workflows are refused inside a worker.
- **Secrets.** CX does not save raw tool output, hidden reasoning or logins. It
  removes the values of secret variables and known token patterns from states
  and logs, and refuses to post a comment that contains one. It cannot recognize
  every secret, so never put one into an issue or a brief.
- **Instructions.** CX records `AGENTS.md` and `CLAUDE.md` of the project and
  its parent directories at the start. If one of them changes, it stops. Only
  the original content lets the workflow continue.
- **SSH.** Workers of a workflow that was started in an SSH session share its
  connection. One command runs at a time. Remote watchers use their own
  connections.

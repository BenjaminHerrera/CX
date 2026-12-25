# Changelog

## Unreleased

Planned for v2.4.0 (CX-25 issue workflows). The version and release heading are set
during owner-authorized release preparation.

- Close issues after a confirmed merge even when GitHub briefly reports the PR
  as open. Resume affected workflows and batches without repeating review.
- Continue idle batch issues on resume after a normal service stop and
  report which issues still need reconciliation.
- Show why workflows are waiting in status, list, watch and batch reports.
  Queue one notice per wait after a configurable delay without progress
  (15 minutes by default).
- Preserve GitHub error statuses during first pushes and permission checks,
  and use smaller pages for workflow and watch requests.
- Catch up workflow PRs using the current base branch tip when GitHub
  reports an older PR base or marks the branch behind.
- Confirm GitHub comments by ID and recover lost replies or older briefs
  containing backticks without posting a duplicate.
- Keep the batch scheduler alive after a host issue restart and show the
  resume command for stopped batches and their affected children.
- Exclude test commands and read-only references from overlap estimates,
  name shared files in plans and support an explicit `--ignore-overlap` override.
- Resume revised, recovered and time-limited children through the batch
  scheduler and refresh combined reports after host controls.
- Send combined batch reports to an opted-in dispatching session and show
  outcomes, input questions and usage totals in host status and list.
- Route host status, events, cancel, revise, recover and cleanup commands for
  batch children through their shared launcher or saved project and account.
- Give batch coordinators the dispatcher’s dependency and overlap results,
  merge SHAs and starting commit during planning and review.
- Pause workflows between actions at a configurable 12-hour default run limit.
  Each batch child gets its own limit, with no deadline for the whole batch.
- Route batch merge requests through a repository lock and recheck the
  default branch before submitting each SHA-bound merge. Release the lock
  while waiting for GitHub to refresh a stale PR base.
- Run independent batch children concurrently within configured limits, defer starts under load and support
  an optional measured token budget.
- Merge updated default branches into active batch PRs and repeat checks
  and review after each clean update without spending a correction round.
- Request cancellation for a whole batch and retain membership on restart.
- Let unrelated issues continue when a parallel batch child needs recovery.
- Record runner stop signals, deadlines and pause or cancel requests with
  timestamps in the workflow journal.
- Group batch workflows under the original dispatching session across
  resumes and support batch ID searches in Sessions.
- Generate final reports for manual workflows from confirmed outcomes and
  retain the implementation handoff separately.
- Launch and resume issue batches from the host and inspect outcomes, skipped
  prerequisites, rounds, tokens and time with `list --batch` or `watch --batch`.
- Run issue batches sequentially from fresh default-branch commits, resume
  unfinished launches with the same workflow ID and wait for interrupted
  children to recover before skipping dependents of unmerged issues.
- Plan multiple issues with dependency and file overlap detection, resumable
  public comments and a dry run.
- Explain pending cancellations and blocked restarts, and allow owners to
  reconcile and cancel workflows whose service container is missing.
- Build final issue reports from terminal checks, merge and cleanup evidence
  with rounds, role measurements and outstanding questions.
- Verify required GitHub Actions checks through exact-head jobs when the
  Checks API returns 403 on private repositories.
- Resolve issue preset CLI permissions and native worker hooks, show their
  sources and verify shell execution before posting the plan.
- Restart cancelled or failed issue presets explicitly with `--restart`,
  linking the new workflow to its predecessor and preserving its checkout.
- Require a commit beyond the workflow base for issue preset pushes and draft
  PRs, and return presets to implementation when GitHub reports no commits.
  Manual workflows can publish an unchanged reviewed HEAD when local Git
  confirms it contains commits absent from the live base branch.
- Derive local tests from simple required CI steps and ask when no test is available.
- Summarize the issue brief above the expandable JSON plan.
- Show current HEAD check failures and progress in workflow listings and watch.
- Open issue drafts early and post evidence-backed fresh reviewer rounds.
- Check acceptance separately and record the small-change exception.
- Ask about sensitive changes, stalls and repeated required CI failures.
- Configure workflow correction limits.
- Clear stale workflow errors on completion.
- Track model action time and available tokens by role.
- Start a managed host workflow with `cx workflows issue NN --authorize`.
- Receive structured issue reports and questions through parent notices,
  workflow status and JSON listings.
- Start a container workflow from a GitHub issue with a coordinator-authored
  brief and a journaled public plan comment.
- Resolve issue workflow overrides and pause after posting with `--dry-run`.
- Install, upgrade and uninstall CX through a symlinked `PREFIX/share/cx`.
- Allow symlinked parents for the package cache and shared environment store
  while rejecting symlinks at the store itself.
- Keep the newest three managed program backups by default and configure
  retention with `install.sh --keep-backups N` or `--keep-backups all`.
- Show elapsed workflow time and coordinator task names in Sessions and
  label unnamed unfinished workflows as stale.
- Recover tracked SSH cancellations at the Bash prompt and report unknown
  outcomes after five seconds without confirmation.
- Keep project and shared environments on PATH in Codex and Claude command
  shells for sessions and workflows.
- Keep account and routing test scratch outside the checkout and record
  skipped scratch and external ignored links during workflow reuse.
- Use `cx workflows list` to see workflows sorted by activity with running
  tasks first and `cx workflows watch` to see the active review role and
  available output. Expand workflow trees in Sessions to view worker output
  without resuming conversations.
- Opt into successful workflow cleanup to archive conversations and remove
  stopped services and clean published checkouts while preserving reusable artifacts.
- Reuse ignored build artifacts from an accepted workflow at the same commit
  in a new, independent worktree with the optional `reuse` brief field.
- Select owner-only shared environments across projects with `@shared/NAME`
  and manage them with `cx-env shared` under an exclusive write lock.
- Detect editable installs pointing at temporary worktrees with `cx-env doctor`
  and after managed installs. Shared environments reject these references.
- Share environment stores across clones by origin or name and inspect or
  adopt stores with `cx env which` and `cx env adopt`.
- Share package downloads across projects and workflow services. Use
  `CX_CACHE_HOME` to choose storage and `cx cache path` or `cx cache clear` to manage it.
- Give each workflow check 1800 seconds by default and support
  `limits.checkSeconds` for both runtime and worker checks.
- Run the CI offline checks locally or in a workflow with
  `bash scripts/offline-checks.sh all` or select individual groups.
- Retry reads for up to one minute when a PR still shows the previous
  branch head after a confirmed push.
- Report the current status and exit successfully when either resume
  command finds an already-running workflow consumer.
- Allow coordinators to approve existing work after CX runs the brief checks
  and requests a fresh review of the same commit.
- Recover detached workflow checks, honor worker check limits, show redacted
  failure output, allow push-only CI waits and preserve service containers
  for unresolved GitHub writes.
- Recover interrupted workflow check groups with `--stop-leftovers`, refuse
  new pauses during recovery and confirm successful host controls on one line.
- Preserve service identity for host workflow controls and make pause and
  cancel take effect after a consumer crash.
- Revise a stopped workflow from the host with `cx workflows revise` and
  optionally resume it without launching a separate assistant session.
- Stop finished idle workflow services, keep host status and events available,
  and add `cx workflows cleanup` to remove stopped terminal containers.
- Default GitHub workflows to regular merges and use the reviewed PR title
  for merge and squash commits.
- Bound native dispatcher waits after denied follow-ups and let workers run
  `cx-workflow checks` without recording review evidence.
- Record unexpected workflow consumer exits and bounded private logs, report
  container control errors and restart runnable consumers after host recovery.
- Filter inherited variables for workflow checks and give checks, implementers
  and native dispatchers a private executable temporary directory per workflow
  with a short default path for Unix sockets.
- Allow workflow briefs to set `limits.actionSeconds` for model turns. Implementation
  defaults to 15 minutes.
- Explain how coordinator approval triggers GitHub publication, block waits
  that cannot start publication and raise the default review limit to 10 minutes.
- Add a Workflows filter to the Sessions menu (`All` by default, `Hide`, or
  `Only`). The menu prefixes workflow sessions with `[CX-WORKFLOW]` without
  changing their saved names.
- Support GitHub workflow base branches protected solely by rulesets.
- Name a rejected GitHub read by its request class and the token permission
  GitHub documents for it, without the URL (for example `branch-protection read
  rejected (403); needs Administration: read`), and document the token each
  GitHub workflow action needs. Fine-grained tokens cannot read check runs, so
  GitHub workflows need a classic `repo` token or a `gh auth login` token.
- Document that a workflow's service container stays running, idle, after the
  workflow finishes, and how to remove it.
- Accept a Codex native worker spawn whose `message` the OpenAI service returns as
  opaque ciphertext (Codex 0.178.0 marks it `encrypted`). The guard admits only
  the exact authorized task name and `fork_turns` with no other argument, consumes
  the single-use intent, and records the delivered form and ciphertext digest in
  the intent and completion proof. Every such live dispatch was previously denied.
- Record each native guard denial in a bounded `hook-denied.json` (the failing
  check name and tool, never tool input) and name it in the workflow error,
  `status` (`nativeDenial`) and a `native-hook-denied` event.
- Create the image's `/opt/cx/skills` directories at mode 0755: they were created
  0644 by `COPY --chmod`, so the runtime user could not read the packaged
  `cx-workflow` skill. `verify-docker.sh` now checks, as the runtime user, that the
  skill is readable and installed into both CLIs' profiles.
- Start `--background` workflow services under long data home paths: host
  sockets are bound by a short name inside their directory instead of a full
  path that can exceed the AF_UNIX limit. Keep a host handoff error in the
  printed message and `handoff.json` (`outcome: "host-error"`), and log each
  service launcher's startup failures and container exit code to a private,
  bounded `<id>.service.log`.
- Pin the image's Codex CLI to 0.178.0 (previously `latest`), the version the
  native-worker previews require, and check offline that the Dockerfile pins,
  build defaults and native gates agree. `verify-docker.sh` checks the built
  image's CLI versions.
- Redact secret environment values and token-shaped strings from workflow
  events, the watcher spool and watch state, and the Sessions projection.
- Escalate native usage-limit and authentication failures with a bounded reason,
  keeping work and counters and never retrying, and redact token-shaped strings
  from runtime errors and reports.
- Commit what an implementer (the default exec/print implementer or a native
  worker) leaves uncommitted from the CX runtime after a proven completion: owned paths only, staged explicitly, with hooks disabled and
  the repository's configured identity. Ordinary Claude and Codex permissions
  cannot commit in a linked worktree, and CX does not widen them.
- Rescan for leftover processes forked during a stop, for up to three rounds.
- Retry a refused runtime commit on ordinary recovery for a proven completion:
  a default implementer's result record and batch proofs are saved before the
  commit.
- Let `cancel` and `recover --reconciled --stop-leftovers` stop a crashed
  workflow's own leftover processes, verified by marker or launcher relation
  and start time, with SIGTERM then SIGKILL, a verified reap and a journal entry.
- Re-read empty /proc environments in workflow process scans instead of treating
  a process mid-exec as unmarked, and let explicit recovery re-verify a Codex
  native completion read-only when its turn evidence lagged.
- Let a started batch worker use ordinary tools without waiting for its sibling's
  creation. A slow second spawn previously denied the writer's own commit after
  3.5 seconds. A later sibling's creation guard now audits the writer's history.
- Add owner-only `recover --reconciled --abandon-native` for consumed native
  worker intents without a validated completion. It requires a verified reap of
  the native generation, refuses beside GitHub intents, never replays or refunds,
  journals one event, retains commits, dirty work and Git locks, and returns to
  coordinator review. Git locks block new dispatch and appear in status and
  Sessions details.
- Fix native batch ownership checks to audit merge changes against every parent
  and preserve exact filename bytes through NUL-delimited Git records.
- Read batch ownership history from real commit objects. Replace refs and
  commit-graph files are ignored; grafts and shallow boundaries inside the
  audited range are refused.

- Add optional two-worker native batches with focused assignments, disjoint file
  ownership and at most one writer in the issue worktree. Join both native
  completions, verify committed Git changes against ownership, then run checks
  and separate coordinator review. Unknown batches retain all intents for
  reconciliation without replay or correction refunds; one worker stays default.

- Add an opt-in Claude 2.1.323 foreground native worker preview. Audit effective
  native hooks before prompt admission and each Agent call, retain one durable
  spawn intent, join native lifecycle with the foreground result, and run checks
  before separate coordinator review. Preserve native permissions and unknown
  outcomes without replay. Custom agents and Skill activation are unsupported.

- Add workflow membership and Sessions details for Claude native subagents:
  retain their typed agent ID, coordinator UUID and tool invocation without
  treating an agent ID as a resumable conversation or history mutation target.

- Add an opt-in Codex 0.178.0 native worker preview. Authorize its invocation-only
  spawn guard in the accepted brief; dispatch one no-history child from the same
  coordinator, verify native lineage/completed turns, run checks and review
  separately. Retain unresolved spawns without replay or correction refunds.

- Add opt-in managed Claude owner notifications with an explicit finite launch
  runtime. Bind the actual native session and selected profile, retain durable
  notice attempts, and distinguish submission and response observation from
  Codex completed-turn receipts. Expiry and unknown outcomes retain pending work.
  Recovered offers stay armed until matching native submission evidence arrives.

- Add file-based narrative brief revision in Sessions for paused workflows in the
  current managed project/account. Review every diff page, then explicitly
  authorize against the original service, revision and brief digests. Keep the
  workflow paused and refuse stale previews or uncertain writes without replay.

- Add optional `--parent-current` / `parent register --current` for eligible
  Linux Codex 0.178.0 default-daemon owner turns. Verify the exact native process,
  package, protected socket and peer before attaching, preserve that binding
  through delivery/recovery, and refuse unavailable contexts without starting a
  daemon. Rebuilt images include Python3 for the stdlib peer verifier.

- Keep parent notification transports separate from native implementation
  participants so delivery does not invalidate cancellation or completion, or
  retain participant histories. Uncertain notification sends still require
  exact process reconciliation and are never replayed automatically.

- Add opt-in durable parent delivery for an explicitly registered local Unix
  Codex remote TUI. Retain unreceived notices independently of Sessions reads,
  wait through parent turns without model polling and verify exact native input
  receipts. Automatic app discovery remains unavailable.

- Preserve legacy pauses before service restart normalization and across repeated
  same-instance boots. Verify older pause provenance before changing state, and
  require explicit resume after pending or confirmed merge recovery.

- Keep stopped pending-merge workflows paused or cancelled through repeated outcome
  recovery. Require explicit resume to release a pause and prevent later merge
  confirmation from reopening cancellation or closing its issue, including older
  stopped-state snapshots without explicit control flags.

- Add offline SIGKILL coverage for selected GitHub write/confirmation windows,
  asynchronous outcome reconciliation and stale issue-closure authority, with
  exact owned-child cleanup and no replay of uncertain writes.

- Preserve a committed, unlaunched workflow correction through explicit recovery
  without charging another round; bind dispatch to its reviewed head, brief,
  coordinator and counter, and refuse stale or missing reservations. Record fresh
  Claude coordinator UUIDs before launch so recovery resumes their own context.

- Preserve completed/cancelled workflow outcomes across repeated same-instance
  service restarts and forward explicit cleanup-only recovery from the host.

- Add explicit cleanup-only recovery for stopped completed/cancelled workflows
  interrupted before history claim release, preserving acceptance and work without
  dispatching native actions or replaying remote writes.

- Bound native workflow JSON streams separately at 2 MiB so tool transcripts
  can accompany a bounded final answer; ordinary command/GitHub output stays
  capped at 256 KiB and oversized native turns retain explicit recovery state.
  Successful recovery clears the current diagnostic while preserving its audit history.

- Connect workflow core to managed Sessions: stream/claim native identities,
  protect owned history, publish bounded participant notices, hand off background
  tasks to the independent host service and require verified restart recovery.

- Add scoped GitHub workflow publishing, marked draft PRs, full-head/app-bound
  checks and run-attempt reconciliation, coordinator-only asynchronous merge
  with rules enforced, durable no-replay writes and full-issue closure gates.
  Add explicit owner-authorized brief revisions; merge queues remain blocked.

- Add the CX-25 local issue workflow preview: accepted briefs, isolated worktrees,
  persistent native coordinator review, fresh implementers, bounded corrections,
  durable watcher delivery and explicit recovery. Include managed skills for both
  CLIs. Preserve pending coordinator feedback through implementation, complete
  process-group shutdown before pause/cancel and bind continuation to the selected
  account/auth/native profile context. Live subscription and host validation gates remain open.

### CX-25 Sessions and Host Runtime Integration

- Group issue/local-task coordinators and workers in Sessions using exact native
  identities, bounded details, and explicit pause/cancel controls.
- Protect workflow-owned native history independently of display projections and
  hand authorized background workflows to separately owned host containers.
- Keep recovery explicit and report unverified parent-turn delivery honestly.


## 2.3.0 — 2026-12-04

- Add CX-22 session archiving and retrieval. Use `a` to archive
  stopped conversations, `u` to restore only, and Enter to restore and resume.
  Codex uses native archive RPCs; Claude stores CX-owned archive metadata.
- Open Sessions for normal managed local and SSH interactive launches, including
  model options. Offer archived-only retrieval, a New Conversation action, and
  return to Sessions after normal exit while preserving explicit task/resume intent.
- Cancel delayed restore-and-resume switches when Sessions closes, and retain
  Claude's native agent selection across New Conversation and same-CLI resume.
- Route Codex sandbox and approval options into Sessions and retain their long,
  short, equals, and attached forms when starting or resuming conversations.

- Verify live archive/routing workflows for Codex and Claude, locally and over
  SSH, in installed and portable editions through owner-reported acceptance.
  See the [CX-22 validation record](docs/MAINTAINING.md#cx-22-archive-and-routing-validation).

## 2.2.1 — 2026-11-24

- Match ordinary fresh Claude sessions to their history rows using a native
  session UUID, so switching back restores the running process and draft.

- Fix deletion of idle Claude conversations while another
  Claude assistant is open. Remove the selected row from CX immediately, queue
  disk cleanup until Claude writers exit, and preserve updates to shared indexes.

## 2.2.0 — 2026-11-23

- Teach Codex and Claude startup prompts when and how to use `cx-watch`,
  including independent remote polling, background monitors and restart state.

- Recover stale Claude writer leases during session maintenance after verifying
  the host process has exited and no active Docker container can write that
  history. Keep deletion blocked when ownership or container status is uncertain.

- Fix Codex chat deletion from Sessions failing with `ENOENT` for
  `/codex-home/sessions`. Recreate shared history links at the same stable
  Codex home used by listing before invoking native deletion.

- Add `cx-watch` for change-driven GitHub, command, and file monitoring
  with persistent state and independent SSH polling. Track same-head CI reruns
  and watch configured aliases from local or SSH sessions. The owner confirmed
  the requested integration test passed; see the
  [validation record](docs/MAINTAINING.md#cx-18-watcher-and-session-maintenance-validation)
  and [watcher guide](docs/WATCH.md). Rebuild the image and restart CX to use it.

- Open Sessions automatically after the first Bash prompt and successful setup
  in managed interactive SSH launches. Start the selected assistant if history
  discovery succeeds with no eligible sessions. `Ctrl-] c` remains available for
  manual handoff. See the [SSH guide](docs/SSH.md#connect-with-an-existing-alias)
  and [PR #20](https://github.com/BenjaminHerrera/CX/pull/20).
- Add `cx test_connection` to check startup, authentication, and provider
  reachability for Codex and Claude. It uses temporary homes and leaves no saved
  conversations. It returns status 1 if either check fails. See the
  [connection check guide](docs/USAGE.md#test-both-provider-connections).

- Add GitHub CLI to the CX image for Codex and Claude in local and SSH sessions.
  Rebuild the image in either edition, then set `CX_GH_TOKEN_FILE` when launching
  an assistant. The maintainer confirmed Docker verification and live GitHub
  authentication. See [GitHub CLI setup](docs/ACCOUNTS.md#github-cli-access)
  and [PR #19](https://github.com/BenjaminHerrera/CX/pull/19).

## 2.1.3 — 2026-11-21

- Fix [CX-15](https://github.com/BenjaminHerrera/CX/issues/15) by keeping Codex
  history paths stable across Sessions launches. Repair old menu paths when
  the exact managed transcript can be verified by full session ID.
- Skip corrupt or truncated Zstandard rollouts during repair so other sessions
  remain visible. Verified that the same conversation appears across two fresh
  Sessions helper containers on the Docker host.

## 2.1.2 — 2026-11-21

- Fix [CX-13](https://github.com/BenjaminHerrera/CX/issues/13) by making the
  root-owned SSH MCP adapter readable by the session user, even when source
  files have mode 0600. Rebuild the Docker image for either edition.
- Check MCP initialization and tool discovery as the session UID/GID before
  launching Codex or Claude. Startup errors include bounded diagnostics and
  rebuild guidance. The check runs without network, credentials or SSH access.
- Verified the restrictive-source Docker build, both packaged launchers and
  native `ssh_status` calls through Codex and Claude against a simulated bridge.
  See the [CX-13 validation record](docs/MAINTAINING.md#cx-13-validation-target-v212).

## 2.1.1 — 2026-11-16

- Size the Sessions metadata column to the longest metadata in the filtered
  list, reducing excess padding while keeping separators aligned across pages.
  Narrow layouts still reserve room for session names.

## 2.1.0 — 2026-11-16

- Style Help Menu after the alias reference, with a yellow banner, section rules,
  shortcut badges with one space on each side and aligned descriptions. List
  only keybindings, without unrelated information entries.

- Add Ctrl-] ? Help Menu to every CX header, including Sessions modal views,
  SSH login/disconnection and assistant screens. Restore drafts, focus and menu
  state on Esc; keep pasted text and bare question marks as ordinary input.
- Standardize headers as VIEW[/account]  --  Ctrl-] ?: Help Menu. Move other
  shortcut hints into help and show notices/history offsets separately.

## 2.0.1 — 2026-11-16

- Switch Sessions immediately on Enter while preserving the previous assistant
  process, saved screen and draft; restore running sessions without replaying
  tasks. Keep SSH work/authentication gates and Claude writer leases intact.
- Default Sessions to name sorting and compact rows, with separate right-aligned
  CLI/update metadata and a stacked layout on narrow terminals. Pad metadata to
  align vertical separators; color Codex rows light blue and Claude rows orange.

- Add a task-oriented user handbook and generated GitHub wiki, covering both
  CLIs, session management, SSH/Slurm, imports, persistence and upgrades.
  Update contributor guidance to branch from main after v2 integration, and
  check documentation links/anchors and wiki generation in CI.
- Simplify the Sessions banner and separate assistant/account labels from filter
  controls. Show local session shortcuts without SSH hints, and keep transport
  notices visible below the menu banner.

- Restyle Sessions after Codex's resume picker: searchable named rows, relative
  update times, CLI/status/sort controls, density toggle and a position footer.
  Hide internal Codex reviewer/subagent threads by default; F2 opts into them
  without hiding user conversations that happen to share their names.

- Add a saved blue Sessions menu in managed local and SSH sessions: Ctrl-] s,
  cursor/page navigation, stable names, persistent rename and confirmed deletion
  through the existing removal backend. Keep instance-local active selection and
  preserve previous assistants as running sessions during immediate switching;
  never inject a quit command or replay a task. Keep SSH command/allocation state in the bridge.
- Discover Codex history with paginated native APIs and persist explicit native
  names with thread/name/set. Keep per-CLI/UUID explicit CX names above imported
  titles, and show neutral labels for unnamed histories instead of chat previews.
- Protect Claude deletion with conservative managed-writer leases and an atomic
  deletion gate. Record live terminal/Docker/site checks separately from fixtures.

- Add a standalone native session import script for Codex and Claude, with
  dry run, custom paths, duplicate/conflict handling, private independent copies
  and index merging. Preserve native originals and exclude credentials/settings;
  validate durable backing files for SQLite-projected/paginated histories
  instead of rejecting every cached session. Add explicit `--skip-unavailable`
  for missing/truncated rollouts and dependent histories; never merge databases.
- Add `cx sessions remove ID` for managed Codex and Claude histories, with
  CLI disambiguation, native Codex deletion, transcript/index cleanup and
  protection against unrelated-session deletion. Show full IDs in the CX
  Codex resume picker.
- Add `cx accounts remove NAME` with CLI disambiguation, matching automation
  default cleanup, and preservation of shared conversation history.
- Add Claude SSH launch guidance and session-only cx_ssh MCP registration through
  built-in agent adapters. Preserve shared command tracking and native ownership.
- Validate Claude SSH MCP conflicts against container-visible paths and active
  project configuration; preserve single-value settings and task arguments.
- Use installed Claude option declarations when validating SSH MCP configs,
  including configurations following session names or agent definitions.
- Identify the selected agent/account in the blue assistant terminal bar.

- Establish the `v2` integration workflow for multi-CLI/account development,
  including CI on integration pushes and implementation PRs targeting `v2`.
- Add named Codex/Claude accounts, explicit subscription/API-key login, an
  interactive combined picker, and noninteractive automation defaults.
- Isolate profile credentials, settings, plugins and caches while sharing native
  conversation history and resume metadata within each CLI. Preserve explicit
  `CX_CODEX_HOME` legacy mode; leave existing native homes untouched.
- Build Claude Code 2.1.323 alongside Codex, disable Claude self-updates, add
  `CX_CLAUDE_VERSION` and `CX_DATA_HOME`, and translate common `exec` tasks.
- Load Claude project instructions/settings/MCP without wrapper repository edits,
  append cx guidance and refresh prompt context on resume. Reject root bypass.
- Load AGENTS-only project instructions at startup through native imports with
  deduplication; consume wrapper escapes so forwarded native options are parsed.
- Add shared Codex history discovery for interactive managed `resume`, then hand
  the selected ID to native Codex while preserving ownership checks. Direct
  cross-account subscription resume was confirmed by the user; picker host
  validation remains open.
- Add account/adapter and real-CLI loopback regression suites. Live provider
  login and Docker checks remain open gates; Claude SSH parity belongs to CX-2.
- Simplify the README and add a documentation index, contributor and development
  guides, support/security/conduct policies, and repository instructions for agents.
- Add GitHub issue forms, a pull request template, offline CI, and maintainer
  guidance for repository settings, triage, review, and releases.
- Include the new documentation in source archives and installed program files.
- Document manual GitHub protection setup; remove the one-time setup script
  and ruleset payload from the repository and distribution archives.

## 1.2.1 — 2026-11-09

- Add `cx --setup-slurm SSH_ALIAS --shared-dir /path` for per-server shared
  tracker directories and remote hook installation. Save settings separately
  for each SSH alias without requiring Docker or changing SSH configuration;
  an optional job-ID pattern handles site-specific allocation messages.
- Require explicit per-server Slurm setup for interactive allocations instead
  of using an Alpine-specific fallback; recognize standard Slurm submission and
  queue messages and lock the confirmed job ID for the session.
- Add interactive MCP sessions for the existing `cpu` and `gpu` functions.
  Confirm an allocation-shell startup marker against the Slurm job ID before
  allowing framed commands; support polling, cancellation, and shell exit.
- Add a remote Bash startup hook and private shared-directory rendezvous for
  Slurm configurations using `--export=NONE` and GNU screen.
- Preserve manual SSH handoff, the persistent login shell, existing CLI tools,
  and explicit authorization for Slurm allocations. Never replay uncertain work.
- Add simulated allocation, real-PTY, marker-fragmentation, and MCP tests.
- Verify live CPU and GPU `sinteractive` allocations on Alpine, including
  compute-node command execution and allocation cleanup.

**Upgrade:** run `./install.sh`, install the remote startup hook, and restart
cx. The image must be rebuilt for the new MCP tools. See
[upgrade instructions](docs/INSTALL.md#upgrading-to-121).

## 1.2.0 — 2026-11-09

- Add automatic, session-only cx_ssh MCP registration for --ssh sessions,
  with --no-ssh-mcp opt-out and explicit missing-adapter/conflict errors.
- Expose ssh_status, ssh_exec, ssh_poll, and ssh_cancel through a container
  stdio adapter using locked SDK dependencies and the existing private socket.
- Track commands in the host bridge across MCP restarts and tool-call timeouts.
  Preserve one persistent shell, CLI compatibility, manual authentication,
  renderer styling, and SSHFS browsing. Never replay commands automatically.
- Bound output and completed records, report truncation and unknown outcomes,
  and support explicit one-shot Ctrl-C requests without promising rollback.
- Add protocol, tracked-command, SDK-client, and wrapper regression coverage.

**Upgrade:** run `./install.sh` with its default image build and restart cx.
Automatic MCP requires the new image; older images can use --no-ssh-mcp.
See [upgrade instructions](docs/INSTALL.md#upgrading-to-120).

## 1.1.4 — 2026-11-08

- Restore wheel scrolling in SSH mode. Route wheel events to mouse-aware
  applications or browse up to 2,000 saved terminal lines per normal/alternate
  screen, including output moved by explicit scroll commands. Keep history
  positions across session switches and new output.
- Enable wheel capture by default. Hold Shift while dragging to select text;
  Ctrl-] m toggles capture for plain dragging. Ctrl-] b or typing returns from
  renderer history to the live view. Clicks and drags never enter child PTYs.
- Preserve dim placeholder text, shaded prompt backgrounds, underline styles
  and colors, hidden/overlined text, and existing bold/italic/reverse styles.
  Keep indexed colors as terminal palette references and retain RGB colors.
- Cache startup terminal theme replies for application color queries without
  injecting responses into authentication or chat input. Forward the host's
  COLORTERM capability to containers. Vendor sources remain unchanged.
- Add wheel routing/encoding, history isolation/pinning, style round-trip,
  theme-reply isolation, and independent native-terminal regression checks.

**Upgrade from 1.1.0–1.1.3:** run `./install.sh --no-build` on the host
and restart SSH-mode sessions. The existing 1.1.0 image remains compatible.
Selection now uses Shift-drag while wheel capture is on. See
[upgrade instructions](docs/INSTALL.md#upgrading-to-120).

## 1.1.3 — 2026-11-08

- Keep native drag-to-select available in SSH mode, including after switching
  sessions. Disable application mouse capture and discard late mouse reports
  so they cannot enter password fields or prompts.
- Report mouse modes as disabled to both applications. Local sessions
  without `--ssh` retain their usual mouse behavior.
- Document Windows Terminal copying, the Shift-drag workaround for older
  sessions, and the application mouse-control limitation. Add regression
  tests for repeated switching, mouse-mode queries, and late reports.

**Upgrade from 1.1.0–1.1.2:** run `./install.sh --no-build` on the host
and restart SSH-mode sessions. The existing 1.1.0 image remains compatible.
See [upgrade instructions](docs/INSTALL.md#upgrading-to-120).

## 1.1.2 — 2026-11-08

- Give SSH and Codex independent saved terminal screens, cursors, alternate
  buffers, and scroll regions. Background output updates only its own screen;
  switching redraws current content instead of replaying raw output.
- Add a persistent full-width top bar: green for SSH and blue for CODEX.
  Notices stay in the reserved row and applications cannot clear or scroll
  over it. Application PTYs receive the remaining window height.
- Answer terminal display queries against each session's virtual screen,
  and preserve content across resizing.
- Add Ctrl-] q to exit an SSH-mode session while retaining Ctrl-] r/c for
  switching. Restore the enclosing terminal screen when cx exits.
- Bundle unmodified pure Python pyte/wcwidth sources and licenses. No tmux or
  host Python package installation is required for SSH mode.
- Add screen-isolation, color, Unicode, alternate-buffer, resize, and independent
  native-terminal checks. tmux is used only as an optional test terminal.

**Upgrade from 1.1.x:** run `./install.sh --no-build` and restart SSH-mode
sessions. The 1.1.0 image remains compatible; older installations still need
the workspace/image migration. See [upgrade instructions](docs/INSTALL.md#upgrading-to-120).

## 1.1.1 — 2026-11-08

- Fixed Ctrl-] r sending `stty echo` into password/MFA or other interactive
  input. Switching between established terminals now changes input routing
  without typing commands into either application.
- Route terminal query replies back to their requesting PTY, buffer split
  escape sequences, and discard unsolicited/stale reports. Restore common
  input modes per terminal, including Windows Terminal and enhanced keyboard
  modes, so delayed replies and key releases do not become prompt text.
- Preserve bracketed paste and the original remote TTY settings, hide internal
  command framing from output, and initialize PTY dimensions before launch.
- Added authentication, terminal-response, keyboard-release, paste, Unicode,
  and Windows Terminal protocol regression tests. Real Windows Terminal,
  live SSH/MFA, and Docker validation still require host testing.

**Upgrade from 1.1.0:** run `./install.sh --no-build` from this release and
restart all SSH-mode cx sessions. This release changes host-side supervision;
the 1.1.0 container image remains compatible. Credentials, configuration,
project paths, and environment stores are preserved. Older installations
still need the 1.1.0 image/layout migration. See
[upgrade instructions](docs/INSTALL.md#upgrading-to-120).

## 1.1.0 — 2026-11-06

- Added optional host SSH sessions using existing SSH configuration, keys,
  agents, and interactive authentication/MFA. Terminal handoff preserves a
  remote Bash shell; `cx-remote` provides command execution and status.
- Added optional SSHFS browsing at `/workspace/remote`, read-only by default
  and writable with `--ssh-mount=rw`, while retaining remote command execution.
- Added repeatable `--add-file FILE` for individual local read/write mounts
  without exposing their parent directories. Files and added directories
  share collision-safe names; standalone files require in-place writes.
- Grouped project mounts under `/workspace/main`, `/workspace/cx-external`,
  and `/workspace/remote`. Sessions start at `/workspace`; non-interactive
  exec tasks skip the Git check for that parent directory.
- Added session instructions for the selected SSH host, remote directory,
  mount path/mode, terminal interaction, and individual-file limitations.
- Styled pre-SSH connection help to match the shell command references.
- Extended offline tests, Docker verification, and release packaging to cover
  the new helpers and mount options. Consolidated user and maintenance docs.

**Upgrade:** rebuild the image and restart sessions. Update scripts using
old container paths. Existing installed system configuration is preserved;
compare it with the new defaults. Credentials, environments, and host project
paths are unchanged. See [upgrade instructions](docs/INSTALL.md#workspace-migration-from-10x).

## 1.0.0

Based on the externally supplied cx launcher, Dockerfile, cx-entrypoint,
cx-env, and cx-config/config.toml.

- Added a user installer, managed upgrades with backups, and an uninstaller.
- Added a relocatable portable launcher with private data storage.
- Replaced hardcoded build/configuration paths with package-relative paths.
- Added `--build`, `--doctor`, and `--version`; help works without Docker.
- Made terminal allocation conditional so piped `exec` commands can run.
- Applied root and credential overlap checks to shell and normal workspaces.
- Made ignored directory mounts explicitly read-only.
- Added documentation, release archives/checksums, and offline regression tests.
- Added a real Docker verification script for both extracted editions.
- Kept source maintenance tools out of installed runtime folders.

The supplied container dependency versions, environment selection behavior,
and persistent-package approval instructions are retained. The original
external files were used as input and were not modified.

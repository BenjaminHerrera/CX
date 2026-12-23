# CX-25 Preview Validation

This record describes partial implementation for target v2.4.0. Release metadata
remains 2.3.0. The issue stays open; no release, deployment or merge is authorized
by this record. Coordinator: the owner's CX Codex session. Implementer: delegated
Codex worker on `feature/cx-25-issue-workflows`.

## Automated Evidence

- `node tests/workflow.cjs`: authorization, fresh/resumed roles, exact-SHA
  acceptance, required checks, three corrections, durable event identities,
  recovery, busy worker refusal, quiet waiting, spool replay and bounded abort.
  Draft correction regressions cover feedback arriving across implementation and
  approval, selected account/auth/platform/home drift through public controls, and
  public pause/cancel with a TERM-ignoring descendant after its leader exits.
- `CX_NATIVE_WORKFLOW=1 node tests/workflow-native.cjs`: real Codex 0.178.0 and
  Claude Code 2.1.323, disposable native homes and loopback providers. Initial
  Issue B inputs exclude Issue A/parent markers, preserve project instructions
  and decisions, resume only the issue coordinator, and dispatch fresh workers.
  Both platforms also performed a real fixture command write and Git commit,
  with explicit native write policy in disposable workspaces. Real cx-watch file
  changes resumed the native coordinator while quiet waits made zero model requests.
- Existing watcher and package/documentation suites retain their own scope.

The coordinator supplies native evidence; the implementation worker supplies
runtime regressions. Record exact reviewed commit and final command results in
the PR. These tests use synthetic credentials and cannot establish live
subscription entitlement or unattended permission to edit/commit on real profiles
under ordinary selected host/profile permissions. The fixture also verifies
linked-worktree commits with Git metadata outside the worktree and preservation
of the original repository.

## GitHub Backend Fixture Evidence

`node tests/workflow-github.cjs` covers full-SHA/app-bound required checks, active
rules/protection permissions, same-head Actions attempts, feedback edits and lost
notifications, coordinator-only acceptance, stale evidence, marked draft creation,
unknown push/PR/merge recovery, asynchronous pending results, no-bypass merge and
explicit full-issue closure. A production-runtime fixture pauses and explicitly
recovers an inactive pending merge, with one model turn and one merge request.
`tests/workflow.cjs` also covers explicit brief revision without losing coordinator,
pending observations or uncertain remote intents. All remote writes are fake.

The coordinator's native suite additionally demonstrates real cx-watch GitHub/CI
attempt changes reaching the actual native coordinator on both supported CLIs,
with full head/attempt metadata and zero quiet model requests. While the GitHub
consumer waits, both actual native CLIs also hold an independent unrelated
foreground conversation with distinct session IDs and no cross-history markers;
the workflow then resumes on the CI change. This does not establish automatic
notification delivery into the parent UI. GitHub transport
and model providers are loopback fixtures. Native identity/policy/permission live
gates remain separate; this is no authorization to merge the implementation PR.

## Sessions Core Hook Evidence

`node tests/workflow-sessions-integration.cjs` uses production runtime/ownership
modules with fake native CLIs and host transport. It covers streaming Codex claims,
Claude preassigned identities/capabilities, coordinator continuity/fresh workers,
startup guards, retained waiting/paused ownership, safe terminal release, shared
mutation-gate contention, verified service restart/stale namespace PIDs, managed
data-root identity, policy-preserving native adapter arguments, and handoff without
stale parent overwrite or duplicate local fallback. Native/provider/host evidence
remains explicitly distinguished from these fixtures.

The coordinator also ran the actual native suite through the managed CX adapter
on both recorded CLI versions. Claude loaded its synthetic key from the disposable
selected profile, and the loopback provider checked the request credential;
Codex retained a seeded profile developer instruction. Actual native UUIDs matched
the ownership records and bounded projections. Waiting and blocked histories
remained protected; local completion released the exact claims after process
shutdown and retained a pending completion notice. These are native loopback
results, without live provider, Docker or parent-notification evidence.

`CX_NATIVE_HISTORY=1 node tests/codex-config.mjs` also passes against Codex
0.178.0 with disposable native homes and SQLite storage. Native parsed-config
inspection rejects reserved MCP keys in tables, inline/quoted keys and CLI
overrides while retaining owner instructions; it makes no model or MCP calls.

## Native Stream Bound Regression

An owner-run Codex 0.178.0 coordinator on the selected personal subscription
profile consumed actual PR feedback but stopped at the former 256 KiB combined
output limit. Metadata-only inspection counted six tool calls with 150076 bytes
of combined tool results (largest 41511 bytes); structured protocol events and
overhead pushed the wire stream over the old cap. No tool text or hidden reasoning
was copied into this record. This observation is not subscription-tier entitlement
or full-workflow completion evidence.

`tests/workflow-sessions-integration.cjs` now checks a native JSON tool stream
above 256 KiB completing without wire transcript persistence in CX artifacts, a stream above the hard
2 MiB bound stopping with coordinator identity/budget/history ownership retained,
and ordinary execution still rejecting more than 256 KiB or an unbounded override.
The native action timeout remains five minutes. Recovery is explicit and reuses
that workflow's own coordinator context.

## CI Workflow Suite Diagnostics

The seven workflow suites run as separate named CI steps, each bounded at three
minutes within the existing fifteen-minute job. The commands, triggers, permissions
and concurrency policy are unchanged. This exposes which suite stalled and makes
its failure logs available sooner. A read-only reproduction of the former combined
step passed all seven commands as a non-root user on `9760b90`; that local pass does
not establish the cause of the observed hosted-runner stall.

## Terminal Cleanup Recovery

Focused terminal cleanup regressions SIGKILL actual runtime processes immediately
after completed acceptance is saved and before history claims are released, for
both CLI adapters using synthetic executables. Explicit cleanup preserves outcome,
acceptance, coordinator, correction count, pending/seen observations and dirty work,
with no new native or GitHub invocation. Guard cases cover unresolved actions and
intents, identity drift, live consumers/watchers/marked children, missing worktrees,
history mutation contention and foreign claims. This covers one completion window;
the broader crash matrix and live host evidence below remain open.

The completion SIGKILL fixtures now compose repeated same-instance service
restarts before cleanup and another restart after cleanup, for both adapters.
Additional completed/cancelled fixtures retain verified older terminal provenance
and reject inconsistent boot provenance without changing either persisted state
or service metadata. Host control fixtures verify cleanup-only flag forwarding
for running and restarted registered services, reject unreconciled or unrelated
controls, and exercise the launcher's default project with either flag order.
These are synthetic service/Docker fixtures, not live host restart evidence.

The service-pause regression reproduced a separate composition failure on
`650e57a`: two production service boots erased a legacy paused pending merge;
pending/confirmed recovery then allowed ordinary continuation and one synthetic
issue-closure write. Startup now migrates direct pause before normalization and
retains a single verified older pause across repeated boots. The focused Sessions
integration suite has 27 checks, including both adapters, malformed or mismatched
boot rejection before writes, and explicit owner pause when all older evidence is
already erased. A GitHub composition check exercises current, direct legacy and
verified normalized pause through two boots and repeated pending/confirmed
recovery. Before explicit resume each retains one original native turn, zero
service-spawned consumers and zero closure writes; resume alone permits continuation.
The merge-crash group passed all 14 checks in 98.0 seconds in isolated local
execution. These fixtures use production service/runtime functions with synthetic
native and remote transports; they establish no live host or provider behavior.

## Explicit Codex Parent Delivery Increment

The source increment based on `73f3cd9`, with its notification ownership correction,
has 29 fake local parent-transport checks:
active-origin/ordinary-owner-turn waiting, main-turn start setup, full-body receipt
and corruption rejection, more than 32 retained notices and256-record overflow,
separate UI/native acknowledgement, selected context/revision/alias drift, owner
controls/deadline and absence of default expiry, producer contention and namespace
refusal. Cancellation and waiting-for-user notices share the same durable/UI
identity; received requires native proof. Deterministic target-lock, copied-record,
missed-projection and delayed-start cases verify scope and lifecycle invariants.
Actual SIGKILL fixtures cover intent, simulated effect, receipt save and
projection save. A dead leader with a live same-group child refuses recovery;
failure cleanup reaps exact fixture-owned children and preserves an unrelated
process. No uncertain queue operation replays. Brief changes permit read-only
old-intent receipt reconciliation but cannot renew its dispatch authority.
Held queue transports also compose with public cancellation, coordinator approval
and explicit terminal history cleanup without changing the terminal outcome or
retaining participant claims. A live marked native worker still refuses cleanup;
the queue retains its separate exact process/intent guards and never replays an
uncertain send. These cases use production receivers/executors and fake native
commands, without provider requests.

`tests/workflow-parent-native.cjs` uses installed Codex 0.178.0, an actual remote
TUI/Unix app-server/queue and a disposable loopback provider. The source receiver
registers an active origin, waits through a later owner turn and verifies the full
rendered notice/digest in the first user input of a distinct completed native turn.
Quiet intervals make zero additional model requests, parent profile instructions
are retained and no parent history claim is created. Receipt logs project only
native IDs/digests and booleans; native homes/history are removed after cleanup.
The attempted status-read tool action hits this container's native `bwrap` barrier
under the selected read-only policy, so that action is explicitly skipped without
bypass. It is not a successful tool-action or live-host claim.

Sessions projection/control 14, controller 57, core 23, existing integration 27,
ownership (including the exact four-file history-only utility mount layout) and
package 25 checks pass locally. Native receipt is locally opt-in; its default CI
step skips without `CX_NATIVE_WORKFLOW=1` and is not hosted native evidence.
This evidence does not establish
default CX/app parent discovery, Claude received semantics, draft race atomicity,
cross-container endpoint mapping, selected live subscription/plan access or whole
runtime restart. The main parent remains independently archivable/deletable;
missing or replaced targets stop delivery instead of claiming their history.

## Optional Current-Owner Codex Binding

The source increment based on `d522d9c` adds opt-in `--parent-current` and
`parent register --current`, not automatic registration for every CX/app session.
The existing parent suite has29 checks, including bounded transient target-lock
contention during observer initialization. The new current suite has13 checks:
absent/invalid caller ID, worker/profile exclusion, missing/disappearing PID,
birth/boot/home/executable/flag mismatch, peer/Python refusal, loaded active origin,
immutable package/selection/alias drift, recorded-target continuation across owner
IDs, unknown-send recovery, start preflight/handoff and replacement before dispatch.
Kernel metadata is mocked there; Unix peer/RPC and public controls are real fixtures.

The actual native current suite uses Codex0.178.0 through source `cx-agent`.
A native owner tool runs the public `parent register --current --authorize` CLI
with its actual exported UUID; the driver has no thread ID. Selected identity
fields match its prepared workflow state. Native PID/package/protected-socket
and peer checks precede registration. After active-origin completion, a later
ordinary TUI owner turn remains active while program waiting makes zero extra
model calls and sends nothing. One later production queue yields a distinct
completed native turn whose first user input matches the entire notice/digest.
Main history remains unclaimed. A separate real `--no-daemon` owner exports a UUID
but public current setup refuses its absent record before RPC/queue; no fallback
server starts. The current native cases run from the combined opt-in parent suite
or separately via `tests/workflow-parent-current-native.cjs`.

Native fixtures initialize only fresh disposable configuration: native updates
disabled and an identical existing CLI package copied by native's own first-start
path. Production resolution never writes these settings or installs/starts a
daemon. The test owner CLI preserves its trusted fixture PATH to use the existing
Python environment in an older image; no ID/account/policy value is injected.
Rebuilt images declaratively add Python3 for the stdlib verifier. No package
manager or Docker build ran for this change; live image/install behavior remains
open. Optional native checks still skip by default in hosted CI.

This proves a fresh synthetic local source-adapter context, not a current root
client, live subscription/profile, general named-profile/SSH/app eligibility,
cross-container mapping, draft atomicity, Claude receipt or native MCP permission
popup changes. Missing/changed current bindings remain unavailable without
searching, silently rebinding or replaying an uncertain send.

## Local Interruption Windows

On the pre-fix base `f57d617`, an actual SIGKILL immediately after saving the
third correction's dispatch reproduced `recover` changing `next=implement` to
`review`. A repeated corrective verdict blocked at counter four without launching
the reserved implementer. The regression now preserves a head/revision/coordinator/
counter-bound reservation and executes it once, retaining counter three, for both
synthetic native adapters. Public run/resume/recover refuse absent or stale
reservations; owner pause/cancel/revise cases preserve work and do not reset limits.

Additional offline fixtures kill actual runtime processes at implementation action
intent, native process start, streamed Codex identity/claim persistence, dirty
implementation, uncommitted native review result, and committed quiet wait. They
verify live-child recovery refusal, stopped-group reconciliation, pending/seen
identity, original coordinator/revision/budget, and review rather than uncertain
action replay. A real `cx-watch` producer is killed after spool fsync and before
stdout/queue acknowledgement; its retained queue automatically replays the same
delivery ID and the recovered consumer delivers it once to its coordinator.
A fresh Claude coordinator is also killed while its real fixture process waits
after receiving its focused input, before final JSON. Recovery retains the
preassigned UUID, pending context and decisions; a synthetic failed resume stops
without a fresh-conversation fallback, then explicit recovery resumes the same ID.
Fault hooks exist only in disposable subprocess fixtures.

These tests cover selected local process-crash windows. They do not establish
power-loss durability, every save/journal/cleanup interleaving, arbitrary native
history recovery (including an unobserved fresh Codex coordinator UUID), all
remaining Claude startup windows, other watcher-consumer restart interleavings,
live service/container/host crashes or live remote write/merge interruption. Existing
fake GitHub reconciliation tests remain separate evidence, and the broader crash
matrix is still open.

### Joint Watcher and Consumer Process Recovery

The three selected cases in `tests/workflow-joint-restart.cjs` compose the actual
production consumer with the original `cx-watch` process it spawned, rather than
replacing that producer with a standalone command. The existing integration entry
retains its 27 checks, then runs these three separately reported cases within its
three-minute CI step. The standalone entry works from either extracted source
archive without a checkout or private paths. Runtime content hashes guard against
source changes during the test; each disposable repository supplies its own head.

The first case stops the consumer in quiet wait and kills its original producer
after changed-event spool fsync, before stdout or producer queue acknowledgement.
Explicit recovery retains the coordinator, revision and correction count; public
run restarts the producer from its persisted queue. Two spool records carry the
same delivery ID and yield one exact event in one resumed coordinator handoff.
The other cases kill the consumer after fully saving pending/seen or active-event
intent, and kill the original producer after its queue-removal save. Queued pause
prevents native dispatch until explicit resume; queued cancel vetoes dispatch and
acceptance permanently. All retain dirty work during recovery, stable event/context
identity and the original budget. Quiet intervals make zero additional fake-native
calls. Identity-checked subreaper cleanup reaps exact children, including on an
intentional assertion-failure path, while preserving an unrelated process.

Final validation of the first port on `62800bc` exposed a fixture enumeration
failure: an unrelated same-UID nondumpable process denied `/proc` environment
reads, and Python repeated the permission error during cleanup. The scanner now
skips inaccessible or disappeared enumeration candidates while retaining strict
birth/reaping checks for known children. All three cases also keep a separate
owned nondumpable Python child alive through cleanup, with a ready handshake and
stat-only birth tracking. Only that fixture child changes its own dumpable flag;
no actual client permissions or native policy are changed.
Privileged hosts that can still inspect that child report a narrow skip of the
kernel-denial assertion; all three recovery cases and unrelated-child preservation
remain required.
The correction passed the combined 27 + 3 integration command and the three
standalone cases from source and both extracted editions, with actual kernel
denial and both unrelated children preserved. This is targeted fixture evidence;
it does not substitute for final validation of the reviewed commit.

A subsequent combined integration run on `8e22125` exposed another fixture race:
after verifying and killing its original watcher, the reap wait still read detailed
`/proc` metadata that could become inaccessible during teardown. Reap waits and
known-child cleanup checks now use the retained birth/stat identity, while strict
executable/context checks still precede signals. Permission errors are not globally
treated as process absence.

The active case deterministically reproduces that reader interleaving in the
fixture process only. It holds the verified subreaper, kills the verified watcher,
and confirms a real unreaped zombie. One captured pre-kill stat snapshot followed
by denied detailed metadata makes the former reader fail. The birth-only wait
must remain pending until the verified subreaper resumes and records the exact
watcher's reap. Scoped readers are restored and the subreaper resumed in failure
cleanup. The three original windows and unrelated nondumpable-child check remain
required; production runtime and permission policy are unchanged.
The corrected combined 27 + 3 command and all three standalone cases from source
and both Unicode/space-path archives passed, including the deterministic denied
reader and actual-reap assertions. Full reviewed-commit validation remains a
separate requirement.

The initial private fixture passed all three cases in 32.6 seconds on base
`9bd5207`. The source integration command then passed its original 27 checks and
the three joint cases. Each extracted edition independently passed all three from
paths containing spaces and Unicode, without Git metadata (33.3 seconds install,
33.2 seconds portable). The existing 25-check package suite verifies both archives
include the driver and all three helpers.

These are local process fixtures with fake native commands and no
GitHub/provider/SSH/Docker transport. They establish neither power-loss durability,
every producer/consumer interleaving, live host recovery nor full-issue acceptance.

## Remote Write Process Interruption Windows

`tests/workflow-github.cjs` additionally SIGKILLs actual production-runtime consumers
at three selected boundaries for each of push, draft PR creation, draft readiness,
merge and full-scope issue closure: durable intent before transport spawn, simulated
remote effect before response, and confirmed audit before outer action completion.
The default command retains all 47 GitHub checks. CI uses the same file with
`--group baseline` (18), `--group write-crash` (15) and `--group merge-crash` (14),
each under the existing three-minute step bound; malformed selectors fail. All
three groups are required. These 15 primary cases compare exact intent/head/revision/coordinator/audit identity,
retain pending/seen observations and dirty work, refuse live-child recovery,
reconcile matching outcomes through GET, and never repeat a mutation. Absent
or mismatched proof remains unresolved even when the fixture knows no write ran.

Async cases cover a lost request UUID, persisted pending/enqueued UUID, transient
reads, wrong head, unexpected bypass, unknown/rejected status and exact merged
proof. Known-request waiting and completion make no additional synthetic native
turns or merge requests. A cancel queued after consumer death prevents issue
closure after merge confirmation. Changed feedback, CI attempt, local head or
owner-authorized brief revision blocks stale closure authority. New feedback can
reach the same coordinator as an observation and return to waiting without a
correction charge.

The fake remote owns atomic world-state writes; parent controls are separate
files. Absolute-path executable probes and narrow fake git/gh/native adapters
fail closed. The suite uses Linux `/proc` and a disposable Python-standard-library
subreaper to preserve and then reap orphaned fixture children. Failure cleanup
checks exact context/workflow/executable identity and preserves an unrelated
process. Fault hooks exist only in disposable subprocesses; the suite uses no
real GitHub transport, native provider, account credentials or Docker/SSH runtime.
A public-route reproduction on `c3bb609` found a stopped-control defect after
recovering a pending merge: direct cancel saved only terminal status, then later
recovery reopened it and a normal continuation issued a synthetic close PATCH.
Direct pause also returned to waiting/ready during recovery. Stopped controls now
persist their requested action and cancellation flag. Repeated GET-only recovery
retains pause/cancel through merge confirmation; only explicit resume releases a
pause, and cancellation cannot reopen the workflow. Separate cases retain the
queued-control path under a stale consumer lease. Legacy stopped snapshots infer
those flags in memory before reconciliation can save a pending result or confirmed
audit. A pure GET failure preserves the original state bytes. Actual SIGKILL during
the first legacy confirmation save proves that the flags survive before recovery's
final transition; explicit cleanup of the proven-dead recovery lock then permits
safe recovery without reopening work.

This is process-interruption evidence against file-backed fake transports, not
server/network durability, live GitHub write/merge evidence, power loss, every
intent/audit/journal interleaving, all combined host/service/watcher crashes or a
complete crash matrix. Existing native-adapter and subscription evidence remains
separate.

## Opt-In Native Claude Transport Feasibility

`CX_NATIVE_WORKFLOW_CLAUDE=1 node tests/workflow-parent-claude-native.cjs` ports
the private feasibility proof into a standalone source test. Default execution
skips; `--check-fixtures` exercises only pure identity/digest projection and bounded
rendered-setup recognition. The native path pins existing Claude Code 2.1.323 and
uses Linux `/proc`, Python stdlib PTY/subreaper support and CX's bundled renderer.
Homes, settings and model responses are disposable synthetic fixtures. No real
profile, login, provider, permission override or production hook is used.

The positive case completes an origin and later ordinary owner turn in the same
actual TUI, then leaves an unsent draft. A native `asyncRewake` Stop hook exiting 2
delivers the full exact notice to the synthetic provider. Native UserPromptSubmit
must contain that full body/digest and join the same session/distinct prompt to a
completed Stop with `stopHookActive=true`. The draft remains absent until explicit
owner Enter without retyping. The exit-0 control stays idle before that Enter.
Four positive requests versus three negative requests, zero extra quiet requests
and inherited native `permissionMode=auto` are required.

Pre-origin setup uses the rendered current screen only: at most four cosmetic,
own-empty-workspace or synthetic-key acknowledgements, one key navigation and one
workspace navigation. Unknown screens refuse with metadata only. Projection stops
permanently at the first native hook or provider boundary. No raw viewport mode,
native prompt body, terminal output or native history is retained in results.
Each case has an 85-second flow budget plus bounded process cleanup, eight model
requests and 2 MiB request/terminal bounds. Exact markers and retained process
birth identities govern signalling/reaping; an unrelated nondumpable child stays
alive throughout the pair. Fresh native profiles/history are removed after verified
cleanup. Both release editions include the standalone driver and three helpers.

This is selected Linux/native-version transport evidence under controlled fixture
hooks, not packaged Claude parent delivery. Native Stop audits a completed response
before other parallel user/plugin Stop decisions might block or continue; the
fixture's known hooks and quiet-after-response checks do not prove arbitrary
user-hook final idle or general production receipt semantics. Wake during an active
owner turn, durable rearming beyond the 55-second waiter/60-second hook lifetime,
crash/unknown-result recovery, multiple notices, actual subscription entitlement,
managed CX launch integration and live host behavior are separate from that
raw-native test. The finite managed adapter below uses explicitly weaker,
tagged response-observation semantics.

The source positive/negative pair passed with Claude 2.1.323. Each extracted
edition also passed its pair from Unicode/space paths without Git metadata. Each
required four versus three model requests, zero extra quiet requests, the exact native submit/
Stop join, default auto policy, retained draft and verified cleanup of every
recorded identity. Pure fixtures also cover delayed process visibility with
birth/parent refusal and exact rendered setup choices. These are local opt-in
results, not hosted native CI or subscription evidence.

## Finite Managed Claude Owner Delivery

`node tests/workflow-parent-claude.cjs` exercises the managed owner broker and
tagged parent backend with disposable Linux process/Unix-socket fixtures and
Python3. It uses real kernel peer credentials, fake native identities and no
provider or account login. The production entry point is the explicit
`--claude-parent-runtime SECONDS` launch option followed by the existing current
registration controls. See [the supported contract](WORKFLOWS.md#managed-claude-owner-delivery).

The staged source passed 31 focused Claude checks, including actual receiver
SIGKILL/unknown-result recovery, exact hook application/native ancestry, duplicate
waiters, stale revision and generation refusal, quiet expiry, split UTF-8 input,
ledger errors and safe optional projection failure. Existing checks passed for
29 Codex parent cases, 37 accounts, 21 Sessions cases and 63 menu cases. These are local offline results;
record exact reviewed source hashes and any later corrections with the PR.

The subsequent offered-attempt recovery correction keeps receiver startup armed;
the existing proof validator alone establishes submission/response observation.
Its 34-case Claude suite covers a durable offer with no emitter or callback,
exact receiver SIGKILL/reaping, explicit recovery and resumed waiting with the
same attempt and pending notice. Public status and the published Sessions
projection remain armed with no submission proof. The same attempt later gains
matching full-body Submit and active Stop evidence. A second recovered offer
also stays armed while retaining the previous attempt's historical proofs.
The regression failed against the previous startup logic with false `submitted`.
Unknown emitted effects continue to refuse replay. This correction uses offline
kernel-peer/native-ancestry fixtures; the native results below precede it.

The opt-in `CX_NATIVE_WORKFLOW_CLAUDE_OWNER=1 node
tests/workflow-parent-claude-managed-native.cjs` also passed against the staged
source with actual Claude 2.1.323. The product hooks-only overlay composed with
the synthetic profile audit hooks. An authenticated native UserPromptSubmit hook
invoked one public current registration, then the production parent receiver;
this is not an interactive Bash-tool approval test. A real durable workflow
attention notice reached the same owner in a new prompt, and both product and
independent fixture callbacks joined its exact body/digest to the native response.
Four model requests, quiet0 and the retained draft were required. All 56 recorded
identities were absent/reaped, the subreaper verified descendant cleanup, and the
unrelated nondumpable control survived until its own cleanup. Native/source hashes
were unchanged. This proves owner registration/notification in a local synthetic
task-state fixture, not the complete task coordinator/merge or live host path.

Both extracted editions also passed the managed native case from Unicode/space
paths without Git metadata. Each used four requests, quiet0, the preserved draft
and a matching product response observation; all 55/54 recorded processes were
reaped with subreaper and unrelated-process checks. Both passed the 31-case Claude
suite and 21 Sessions parser checks. Source validation additionally passed 27 core
and 13 current-parent checks, ownership checks, 27 integration cases plus three
joint restarts, 25 smoke checks and documentation checks. The existing Codex parent fixture now waits for
the exact startup acknowledgement and released control lock before teardown;
an earlier parallel run exposed that fixture race, and its corrected 29-case run
passed. Runtime locking was not weakened. Final archives are rebuilt after this
record update and compared against the tested runtime/fixture bytes.

Implementation-time precursor proofs separately exercised the unmodified source
`cx-agent --cx-session` with Claude Code 2.1.323 and fresh synthetic profiles.
The native owner, selected profile key/directory, context and source guidance,
project AGENTS/CLAUDE and user instructions matched. The source's existing native
policy was `bypassPermissions`; this differs from the raw-native `auto` test.
Known fixture-only setup acknowledged the exact generated AGENTS import and
existing source policy warning, with no new permission flag or real profile edit.
Four requests covered origin, ordinary later owner conversation, full-notice
submission/response and explicit Enter of a retained draft. Quiet periods made
zero extra model requests; all 34 recorded processes were reaped and an unrelated
nondumpable child was preserved/reaped. Exact native Submit and same-prompt Stop
prove response observation, not universal final idle. The active-owner and
blocking-user-Stop precursor cases also established deferred delivery and the
need to preserve that distinction. These precursor fixtures are separate from
the product broker/receiver test above.

Separate literal-native spawn proofs used Codex 0.178.0 with per-invocation stable
v2 opt-in and explicit `fork_turns="none"`, and Claude 2.1.323 non-fork foreground
Agent. Native child IDs/events identified the actual first child requests before
checking their contents. Parent marker A was absent; focused brief B, selected
project decisions and project instructions were present. Resumed parents retained
A. Injecting A into the identified child input failed the independent predicate.
Five/four synthetic model requests and 11/10 reaped processes were recorded.
Child request sizes were 36,595/48,703 bytes in these fixtures; these are measured
input bytes, not token counts, subscription balances or general usage savings.
The default implementation path retains independent exec/print conversations.
The subsequent native worker previews below add opt-in literal paths for both
platforms; the subsequent two-worker subset below addresses bounded additional workers.

Finite coverage, submission and response observation do not prove indefinite idle
coverage, post-all-user-hook final idle, live subscription entitlement, Docker
image/mount/tini behavior, selected-account SSH transport or a full owner-to-merge
demonstration. No production hook forces user trust confirmations or enables
hooks disabled by native policy.

## Codex Native Worker Preview

The accepted `workers: {dispatch:"native", hookAuthorization:"authorize"}` subset
uses Codex0.178.0, one native child and depth one. It resumes the same coordinator
for dispatch, consumes the exact no-history spawn through a durable native guard,
claims the actual UUID, verifies native lineage/completed-turn metadata, runs
program checks and resumes separate review. The default exec/print behavior is
retained. Other matching rewrite hooks, versions/platforms and unverifiable
activation are refused. Invocation trust preserves unrelated trust/disabled
entries without writing native profile configuration or overriding permissions.

The source-adapter positive passed with actual Codex0.178.0: eight synthetic
requests, exactly one child, actual forked and duplicate-call denial, native
completion, a program check, separate review and local acceptance. Native UUID /
request-header correlation identified the child independently of input content.
Its 38,777-byte initial request contained the focused brief and repository
instructions without the unrelated coordinator-only marker. The parent retained
that marker. These are input bytes, not token counts or subscription usage.
All 53 recorded identities were reaped/absent.

A separate SIGKILL case passed during the actual child's outstanding request.
The exact supervisor-recorded executable/birth/boot and runtime launcher were
checked before signalling. Explicit public recovery refused the consumed unknown
spawn with byte-identical state/intent, retained dirty work/history claims and
unchanged correction count; no further model request occurred. Five requests and
31 reaped identities were recorded. Unknown native outcomes cannot resume through
this preview's recovery CLI; broader authoritative reconciliation remains open.

The final native depth case also completed the normal dispatch/check/review path:
the sole actual child did not expose a recursive spawn builtin at depth one.
It made eight synthetic requests, rejected forked/duplicate calls and reaped all
52 recorded identities. This final case includes the effective native depth cap;
the interruption case preceded that additional cap. Each used fresh selected
profiles and the source account adapter, without a permission/sandbox override or
configuration-file write. None establishes live subscription or write permissions.

The initial source proof needed three bounded corrections: quoted dotted trust
paths failed preflight with zero model calls; the fixture initially used legacy
wait arguments; ordinary-input/activity matching was then replaced by the actual
v2 contract. V2 wait is a mailbox wake, and child input is a native agent message.
The exact guarded arguments establish dispatch input; stable native header
revisions, lineage, null fork origin and completed child/new parent turns
establish completion without reading transcripts. (For encrypted spawn messages,
see [Encrypted Spawn Messages and Guard Denials](#encrypted-spawn-messages-and-guard-denials).)
Failed cases cleaned all
6/29/40 recorded identities. No uncertain operation or historical budget replayed.

Offline source checks passed: 18 native dispatch authority/recovery cases,
27 core cases, 47 fake GitHub cases, ownership checks, 25 smoke/package checks
and documentation/whitespace (29 documents / 243 links). Both extracted editions
passed the 18 dispatch and 27 core cases under Unicode/space paths without Git
metadata. A final pure-tested storage-path normalization also covers recovery
when `CX_WORKFLOW_HOME` is relative; it leaves the absolute-path native behavior
above unchanged. Final archives are rebuilt and byte-verified after this record
update. Native cases were not repeated from extracted editions, and the unchanged
full workflow/parent/native suites were not rerun for this increment.

### Native Fixture Visibility Correction

The subsequent review reproduced a transient `/proc/PID/environ` denial after
a live descendant birth snapshot. It aborted the committed supervisor before
model execution and was initially masked by the JS driver's 85-second timeout.
That was a fixture/reporter defect; diagnostic-workaround native runs are not
treated as passes of the affected committed fixture.

Fresh candidates now retain their observed birth/ownership while rich metadata
visibility retries for at most five seconds. Genuine disappearance or kernel
reaping reconciles a pending row; EACCES does not. Unresolved pending rows, birth
changes and known-identity denial prevent a positive cleanup proof. Kernel reaping
continues after observation errors. The JS driver immediately reports unexpected
supervisor exit or failed/incomplete cleanup through the same monitor exercised
by offline control processes. Production runtime code is unchanged.

Eight Python fixture groups passed, including one injected environment-read
denial for a still-live owned child, bounded persistent denial, strict known-birth
denial/substitution and actual reaped absence. JS lifecycle checks verified prompt
unexpected-exit/cleanup-failure reporting with real disposable Node processes.
All three corrected committed native cases then passed as ordinary UID1000,
without diagnostic workarounds: positive/nested/interrupted used 8/8/5 synthetic
requests and reaped all 53/57/36 recorded identities. Positive/interrupted cases
deferred 1/3 fresh observations and reconciled their genuine disappearance;
every cleanup had empty unresolved visibility and no failure. Fresh input,
fork/duplicate/depth refusal, program checks/separate review and interrupted
no-replay/dirty-work/counter retention checks remained effective. Config files
and permission/sandbox choices stayed unchanged. These remain local synthetic
provider results; the full-issue live gates below are still open.

### Encrypted Spawn Messages and Guard Denials

The owner's L1 run at `c0ee748` (Codex account, subscription) reached the dispatch
turn, and the guard denied the coordinator's exact `spawn_agent` call. Its
`task_name` and `fork_turns` were the authorized values. The `message` was a
2,744-character Fernet-shaped token, not the worker prompt. Codex 0.178.0 declares
that parameter `encrypted` (`multi_agents_spec.rs`). For an OpenAI-provider call
the ciphertext reaches the PreToolUse hook and the child unchanged
(`AgentMessage::Encrypted`), and `thread/read` history omits inter-agent messages.
No client-side comparison with the authorized prompt is therefore possible. All
earlier native cases used plaintext synthetic providers.

The guard now admits that form only inside the authorized envelope; see
[the workflow guide](WORKFLOWS.md#codex-native-worker-preview). The native
fixture's `CX_NATIVE_WORKFLOW_DISPATCH_MESSAGE=encrypted` mode reproduces the
live shape: the synthetic provider returns each `spawn_agent` message as a random
Fernet-shaped token with `encrypted_function_args: ["message"]`.
`CX_NATIVE_WORKFLOW_DISPATCH_CASE=denied` ends after a refused spawn, as the live
run did.

Evidence with actual Codex 0.178.0 (npm tarball, sha512 verified) and the
source adapter:

- **Reproduction.** At unmodified `c0ee748`, the encrypted positive case made four
  coordinator requests and no child request: the exact encrypted spawn was denied,
  as in the live run.
- **Encrypted.** `positive` (8 requests, one child), `write` (the worker committed
  its owned file), `batch` and `batch-write` (two children, 10 and 11 requests)
  completed through checks and separate review. Each consumed intent and proof
  recorded `encrypted` with the ciphertext digest. Each child's first request
  carried that ciphertext and not the plaintext brief. Forked and duplicate spawns
  were still denied (the duplicate after a writer's commit by the `head` check).
  `interrupted`, `batch-interrupted` and the `intent` SIGKILL window refused
  recovery without replay, as with plaintext.
- **Denied.** With either message form, the coordinator ended after one refused
  spawn. The workflow error ended "native guard denied collaborationspawn_agent
  (check arguments: Native spawn is outside the accepted dispatch)"; `status`
  showed `nativeDenial` and `events` one `native-hook-denied` entry. The record
  held no ciphertext or brief text. No intent was consumed, so `recover
  --reconciled` returned to review, cleared the denial and released the startup
  gate.
- **Plaintext regression.** `positive`, `write`, `batch`, `batch-write`,
  `interrupted`, `batch-interrupted`, `nested`, the `review` SIGKILL window and
  the usage-limit provider failure passed unchanged. Claude 2.1.323 `positive`,
  `write`, `batch` and `batch-write` passed with the shared hook entry point.

Every case reaped all recorded identities (14-71). Claude 2.1.323 has no encrypted
tool-input marker; its Agent inputs stay plaintext and exact. These are synthetic
provider runs: the live OpenAI ciphertext shape is reproduced, not its decryption.
The reviewer's live L1 rerun at `1d66e0d` (install edition, Codex subscription
account, fresh data home) then completed a native dispatch end to end: the intent
and proof recorded `encrypted` (2,552 bytes), the worker committed, checks and
review passed, and the coordinator read the skill without a permission error.

The packaged-skill fix was checked on the owner's Docker host (Ubuntu 26.04.1,
Docker 29.9.1) as a non-root user: the `c0ee748` image fails the new
`verify-docker.sh` skill check with the same "Permission denied", and the
patched image passes the whole script for both editions.

## Claude Subagent Membership Groundwork

The membership increment at `63b2935` added typed Claude agent IDs separately
from conversation UUIDs. Consumer-side observations require an existing issue coordinator and the
current implementation action; identity/tool-call rebinding and participant
overflow refuse before inserting a member. Repeated observations preserve status
and do not imply completion. Display projections retain only the bounded agent,
parent, tool-call and action identity, plus role/status. The host validates the
association independently and strips native payload fields. A UUID-shaped native
agent ID is still display-only; it cannot hide an unrelated ordinary history row
or become a separate resume/archive/delete target. Parent ownership continues to
protect Claude's subagent artifacts.

Offline checks passed: eight new Claude membership groups, 23 workflow projection
and host tests, 64 Sessions menu tests, existing ownership tests, 27 workflow
integration cases plus three joint restart cases, 27 core cases, 18 native-dispatch
authority/recovery cases, 25 smoke/package checks and docs 29/243. Both extracted
editions are checked with the membership, projection and menu suites under paths
with spaces and Unicode, without Git metadata. That membership-only increment changed no native
CLI invocation, hook configuration, policy, credentials or completion/recovery
evidence and did not enable Claude literal dispatch. No new native/provider test
was run for this registry-only change; previous native evidence remains tied to
its recorded sources.

## Claude Foreground Native Dispatch

The Claude 2.1.323 source path now resumes the same issue coordinator for a
foreground builtin Agent. Before admitting its prompt, the same CLI answers
native initialize/effective-settings/hook-listing requests. Native policy and
failure-blocking support must agree with the exact declaration. Each accepted
Agent tool use is audited again while its callback waits, before the immutable
intent is consumed. Other matching handlers refuse; unrelated hooks remain.
Custom agent definitions and Skill activation are unsupported in this subset.
Native profile/auth/model/permission choices are preserved without an API fallback
or permission-allow hook output.

Separate private callback records bind session generation, native child Start/Stop
and tool invocation without writing workflow state. The consumer publishes typed
membership while the child is running. Matching foreground result plus successful
parent CLI result/exit establish completion; Stop alone and async launches do not.
Program checks precede separate same-coordinator review. Unknown consumed intent
refuses even explicit recovery, without replay, state changes or correction refund.

Actual source-adapter loopback cases passed as ordinary UID1000: positive,
nested, interrupted and matching-hook refusal made 7 / 8 / 4 / 0 synthetic model
requests. Recorded identities were fully reaped (28 / 29 / 19 / 8 respectively).
The child had 51,410 bytes of initial native input, with focused brief, accepted
project decision and project instructions present and the parent-only history
marker absent. Classification used native Start/foreground dependency membership
before testing the markers. The nested case exercised an actual recursive Agent
attempt and native guard refusal. The configured native denied-Write policy kept
Write out of child definitions; profile settings remained byte-identical. This
is preserved denial, not evidence of ordinary native write/commit capability.
The extra Agent-matching hook refused before CX admitted any prompt/model request.

The interruption case verified the exact live native process generation and
current selected executable before SIGKILL. Public recovery then refused with
identical workflow state and spawn-intent bytes, retained dirty work/root history
claim and no additional provider requests. The supervisor reused the corrected
bounded descendant visibility/cleanup implementation. Final positive/interrupted
runs also covered the controlled-prompt admission check. The normal Codex native
regression passed with eight synthetic requests and all 51 identities reaped.

Two fixture assumptions were corrected during validation: native deny can omit
Write from tool definitions, and an owned process's first executable observation
can be the launcher shell before exec. Neither was a production runtime failure;
both failed runs stopped and reaped every recorded identity before correction.
Earlier correction budgets were not reset. A separate native metadata-only probe
verified the read-only control interfaces without a model request and reaped both
recorded identities. No native SDK package was installed; the runtime uses the
selected CLI's bounded JSON protocol directly.

Offline guard/protocol checks cover 21 groups, including pre-prompt admission,
matching-hook/failure-policy verification, per-call audits, concurrent exclusive
consumption, post-audit authority changes, callback identity, typed lifecycle and
foreground/no-replay recovery. Existing core, ownership, projection/menu,
Codex-dispatch and GitHub/watch regressions remain part of verification. Both
extracted editions include the helper/tests and are checked without Git metadata;
actual native cases are source runs, not extracted-image or subscription evidence.
The implementation uses synthetic credentials and a local analysis task. Broader
app/profile/lifecycle, live subscription, write-policy, Docker/image/SSH and the
complete owner-to-merge demonstration remain open.

## Configured Two-Worker Native Batches

Optional `workers.maxConcurrent:2` allows a coordinator-owned pair of focused
assignments on both pinned native platforms. One writer at most, disjoint exact
file ownership, a clean Git boundary, durable per-assignment creation intents and
both actual native completions precede the final Git fence, checks and separate
review. The default is still one worker. The creation attribution is serialized;
actual worker execution overlaps. No correction budget is created per child.
Shared native shell access is not isolated by the Git fence; ignored files are
outside that evidence. More workers, multiple writers and partial replay remain
unsupported. Unknown consumed batches require reconciliation.

The Git fence enumerates every new commit and uses merge-aware `diff-tree`
evidence against every parent. Its filename records are NUL-delimited raw bytes,
so embedded newlines or invalid UTF-8 cannot become different authorized paths.
Parentage comes from real commit objects. Local replace refs and commit-graph
files, which are never pushed, are ignored. Grafts are refused because Git still
honors them with replace objects disabled. A shallow boundary inside the audited
range is refused; a shallow accepted head is allowed.
The 30-case offline batch suite includes ordinary owned merges, an analyst change
introduced and restored through merge resolutions, a reverted newline-containing
filename and non-UTF-8 history names. It also hides an intermediate analyst edit
with a replace ref, grafts and a forged commit-graph parent, and crosses a shallow
boundary. These checks cover intermediate history even when the final diff and
worktree are clean.

Owner abandonment of unresolved native workers is covered offline through the real
`recover` CLI with real reaped and live launcher processes. Batch (38 checks),
single Codex (20) and single Claude (23) suites show, for every unresolved window
they can stage (`before-native-start`, `child-started`, Claude `child-stopped`,
Codex `parent-completed`), that ordinary recovery refuses first. They then show
that abandonment refuses a live launcher, a missing launcher record and a live
marked process, and succeeds only after a verified reap. Success leaves intents
unchanged, keeps the correction counter, and returns to review with exactly one
event, and a second attempt adds none. A writer commit plus `index.lock` is retained
and blocks dispatch until removed. A launcher from a former PID namespace refuses
until a verified same-instance service restart. A non-dumpable same-user process
refuses only when it descends from, or shares a session with, the launcher; an
unrelated one does not block. Neither result depends on the host's own processes. A GitHub intent beside a native intent refuses
and names both, and a valid saved completion refuses abandonment and recovers to
review. The host forwarding, Sessions details and projection bounds have their
own checks.

A started batch worker no longer waits for its sibling's start record. Before this
change, a sibling created more than 3.5 seconds later made the hook deny the
writer's own tool call; an offline reproduction showed that denial after 3503 ms.
The batch suite now covers that slow-second ordering deterministically: a writer
commits before its sibling exists, the sibling's guard accepts owned history and
refuses foreign history, and a HEAD change before the writer started refuses.
A child whose own start is never recorded gets a retryable refusal.
The intermittent actual-native Codex `batch-write` failures had a different cause:
the test fixture supervisor read an empty `/proc/PID/environ` during a
descendant's exec transition and treated it as a context mismatch. In a local
measurement, 15,695 of 180,012 reads during process start or exit were empty.
The supervisor now defers empty reads until its visibility deadline. The runtime's
own marker scans (abandonment, ordinary recovery and terminal release) re-read an
empty environment for about 100 ms and treat one that stays empty as unknown. A
deterministic regression stubs one process's environment. Two empty reads of a
marked process still refuse abandonment, and a persistently empty one refuses
ordinary recovery. Codex completion evidence that lagged at dispatch is re-read
during ordinary recovery. With a fake app-server, an in-progress child turn
refuses and writes nothing; a completed one reaches review without abandonment,
for both a batch and a single worker.

Actual-process SIGKILL cells now cover recovery windows 1, 3, 4 and 5 on Codex
0.178.0 and Claude 2.1.323, for single workers and batches. Each cell kills the
exact recorded native launcher through the source fixture's kill-window variable.

| Window | Kill point | Single case | Batch case | Expected outcome |
|---|---|---|---|---|
| 1 | Intent saved, before the native start | `positive` | `batch` | Refuse, then abandon as `before-native-start` |
| 3 | Child completed, before the parent result | `positive` | `batch` | Refuse, then abandon as `child-started` (Codex) or `child-stopped` (Claude) |
| 4 | During the writer commit, with and without `index.lock` | `write` | `batch-write` | Refuse, then abandon as `child-started`; the commit or lock is retained |
| 5 | During coordinator review | `positive` | `batch` | Ordinary recovery and a continued run complete with no new child request |

Window 2 remains the existing `interrupted` and `batch-interrupted` cases.

In the refusal cells, ordinary recovery exits 1 with state bytes unchanged and no
new model request. The owner then reaps leftovers. Claude's lock cells left a
sleeping Bash child, which had to be stopped first. `--abandon-native` then
exits 0 with exactly one event in the expected window. Intent bytes,
the correction counter and dirty work or commits are retained, and an
`index.lock` stays in place and in status. Window 5 cells resume to
`completed`. Every run reaped all recorded identities with no unresolved
visibility. Window 1 depends on killing before native creation; the fixture
records whether a start record already existed at the kill, and none did.

#### Crash leftovers, cancel and ordinary writer permissions

`cancel` on an idle workflow and `recover --reconciled --stop-leftovers` stop that
workflow's own leftovers. Offline, one crashed batch has four processes alive.
Two are stopped: a SIGTERM-ignoring marked process (TERM, then KILL) and a
non-dumpable descendant left in the dead launcher's session. Two survive: a
process marked for another workflow and an unrelated non-dumpable process. Dirty
work, the intent and `index.lock` are retained, and one `leftovers-stopped` event
lists exactly the two stopped PIDs. In the native cells, the harness no longer
kills anything itself. Abandonment runs with `--stop-leftovers`, and a
`RESOLVE=cancel` variant ends the refusal cell with `cancel`. Claude's lock cells
leave two Bash leftovers carrying the marker, and both mechanisms stopped them
with SIGTERM. Codex left none.

Ordinary-permission writer observations (`…_POLICY=ordinary`, `write` and
`batch-write`):

- Claude with `permissionMode: acceptEdits` and no Write or Bash pre-allowance can
  edit, but `git add`/`git commit` require approval, which the non-interactive
  worker cannot give. After the proven completion the CX runtime commits the
  writer's leftovers (one path; batch slot `first`), and both `write` and
  `batch-write` reach `completed` with a clean tree and one `runtime-commit`
  event. Offline checks cover these runtime-commit cases:
  - a single-worker commit of a modified, an untracked and a deleted file;
  - a batch owned-only commit, where a non-owned dirty path refuses with nothing
    staged;
  - a tracked `core.hooksPath` hook that a plain `git commit` runs but the
    runtime commit does not;
  - a missing identity refuses;
  - a gitlink and a symlink refuse;
  - a refused commit on a proven completion (batch and single, through the real
    `recover` CLI) refuses again without writing while no identity is
    configured. Once an identity is configured, ordinary recovery commits and
    reaches review with `implemented`. A non-owned dirty path in a batch
    refuses with nothing written.
- The default (exec/print) implementer, without `workers`, gets the same runtime
  commit. Its completion is proven by a successful native exit with a parsed
  final result, no interruption, and a saved `implementer-<action>.json` written
  before the commit. Offline (`tests/workflow.cjs`): the runtime commits a
  default implementer's untracked file (a name with a space) and the workflow
  completes on the new HEAD; a refused commit (no identity) stops in
  `needs-recovery`, a repeated recovery refuses without writing, a changed
  record refuses, and with an identity ordinary recovery commits and returns to
  review without re-running the implementer; an unrecorded implementation and
  an interrupted implementer that exits 0 are never committed. Native synthetic
  (`tests/workflow-native.cjs` "the default native implementer's uncommitted
  write…"): a production `run()` in a linked worktree where Claude with
  `acceptEdits` and no Bash allowance only uses Write, and Codex (disposable
  `danger-full-access`) writes without committing; both reach `completed` with
  one `runtime-commit` by the repository identity.
- Codex with `sandbox: workspace-write` cannot be evaluated in this container.
  Bubblewrap cannot create user namespaces ("No permissions to create new
  namespace"), so every command fails before running. This is an environment
  limit, not a pass. On a host where the sandbox works, the linked worktree's
  index and objects live under the main repository's `.git`, outside the
  sandbox's writable roots, so commits are expected to fail and stop the same
  way without the runtime commit. CX deliberately does not add that directory to
  the writable roots; the runtime commit covers it. The host-sandbox behavior
  remains owner live evidence.

The source fixtures have optional `batch`, `batch-write` and `batch-interrupted`
cases using the existing native-dispatch case environment variables. They hold
both initial child requests to establish overlap, join requests to native
membership/authorized focused inputs before checking markers, and verify own
instructions without peer instructions or parent-only history. Writer cases
commit the owned file through actual native tools and require checks plus a new
coordinator review at the changed HEAD. Interruptions kill the exact selected
native generation and exercise public recovery without replay, dirty-work loss
or correction refund. Supervisor cleanup must reap every recorded identity with
no unresolved visibility. Default execution still skips native cases.

Codex's writer fixture explicitly selects `sandbox: "danger-full-access"` in its
disposable brief; it is not proof of ordinary sandbox write permissions. Claude's
writer fixture uses a disposable selected profile allowing Write and Bash, with
ordinary native permission checks and no bypass. All providers/authentication are
synthetic and loopback-only. These runs are source evidence, not live subscription,
Docker, SSH, extracted-image or complete issue acceptance.

## Live Runs on the Owner's Host

Evidence comments: [L1](https://github.com/BenjaminHerrera/CX/pull/26#issuecomment-7970961877), [L1 matrix and L3](https://github.com/BenjaminHerrera/CX/pull/26#issuecomment-7971336516), [L2, L3 and L5 first attempt](https://github.com/BenjaminHerrera/CX/pull/26#issuecomment-7972003220) and [L5](https://github.com/BenjaminHerrera/CX/pull/26#issuecomment-7972503708).
Run by the reviewer as a dedicated unprivileged user in the `docker` group on the
owner's machine (Ubuntu 26.04.1, Linux 7.0.0-48 x86_64, Docker 29.9.1), with the
owner's authorization and accounts `codex/smoke` (ChatGPT Pro Lite) and
`claude/smoke` (Claude Team). Image `sha256:56f392757a4b…` built from `1d66e0d`,
with Codex 0.178.0 and Claude 2.1.323; fresh data homes.

- **L1 editions.** `verify-docker.sh --build` passed, including the skill check.
  From the install edition, Codex native, Claude native, both default
  implementers and both two-worker batches completed with check code 0; from the
  portable edition, Codex and Claude native completed. Codex workers committed
  their own changes; Claude `acceptEdits` workers could not, and the runtime
  committed exactly the owned file. Live Codex spawns were admitted as
  `encrypted`. `error`, `nativeDenial` and `escalation` were null throughout.
- **L2 SSH.** Through a key-only loopback alias to the same host and user, Codex
  and Claude native workflows completed with the selected account identity. Without
  a terminal, SSH mode refuses as documented.
- **L3.** Codex with no brief `sandbox` stopped as `blocked` (Bubblewrap cannot
  create namespaces on this host), with no false completion. Claude `acceptEdits`
  with `Bash(git add:*)` and `Bash(git commit:*)` allowed completed; the worker
  still did not commit, and the runtime commit did.
- **L4.** Higher tiers only, by owner decision.
- **L5 owner-to-merge.** A disposable repository (`BenjaminHerrera/cx25-l5`, made
  public so the owner's fine-grained token could read check runs) with `main`
  protected by a strict required check `test` (GitHub Actions). Each workflow was
  started with `--parent-current --background` from an interactive main session,
  with actions `implement, check, push, draft-pr, merge` and `completeIssue: false`:
  - **Codex** (`1b831394`): the worker committed; push, draft PR, ready and merge
    were confirmed; [PR #2](https://github.com/BenjaminHerrera/cx25-l5/pull/2)
    passed CI and was squash-merged as `ceafaa9` at the reviewed head `ef3b4cc`.
    The notice reached the main session while an unrelated question was queued,
    and `parent status` showed it received.
  - **Claude** (`69122071`): the runtime committed; the same writes were
    confirmed; [PR #4](https://github.com/BenjaminHerrera/cx25-l5/pull/4) was
    squash-merged as `dd55731` at the reviewed head `2d1d495`. The notice arrived
    through the Stop hook after the unrelated answer.

  Both issues stayed open. A first attempt (`f4f2db03`), with the repository
  private, failed closed on the token's 403 before any model call or write;
  fine-grained tokens cannot call the Checks API, and
  [the workflow guide](WORKFLOWS.md#github-token-permissions) now lists the token
  each action needs. The notice summary is truncated and does not name the PR or
  merge commit; that is a possible follow-up.
- **Service lifetime.** Finished workflows' service containers stay running, idle;
  [the workflow guide](WORKFLOWS.md#lifecycle-and-evidence) now documents this and how
  to remove them.

## Definition-of-Done Traceability

Strict status for each issue Definition-of-Done item. "Met offline" uses fake or
fixture transports only. "Met with actual native synthetic provider" means real
Codex 0.178.0 and Claude 2.1.323 CLIs against loopback providers with disposable
authentication. "Needs live evidence" means every testable clause is covered and
the rest require the owner (steps L1-L5 below). "Not met" means at least one
clause has no evidence yet. Partial evidence is never counted as met. "Met live"
adds live runs on the owner's Docker host with subscription accounts
([Live Runs on the Owner's Host](#live-runs-on-the-owners-host)).

| # | Definition-of-Done item | Evidence | Status | Gap |
|---|---|---|---|---|
| 1 | Both CLIs expose the skill and run an authorized task with one coordinator and dispatchable implementers on the selected platform/profile | `tests/workflow-native.cjs` "the native CLI discovers the packaged cx-workflow skill…" on both CLIs, from source and from both extracted editions; `tests/workflow.cjs` "fresh implementer and resumed coordinator complete exact-SHA review"; native dispatch `positive`/`batch`/`write` cells; Claude ordinary `acceptEdits` writers, native-worker and default-implementer, complete through the runtime commit; [live](#live-runs-on-the-owners-host) Claude `acceptEdits`, with and without git allowances, in native, default and batch modes through `runtime-commit`; Codex on both editions | Met live | Codex ordinary `workspace-write` can't run on the owner's host (`apparmor_restrict_unprivileged_userns=1`; `bwrap` can't create a namespace); CX refused truthfully (`blocked`), as the runbook anticipates. Codex in CX's own `danger-full-access` posture completes on both editions |
| 2 | Discussion launches no workers; the brief records scope, acceptance and authority; scope changes and unresolved decisions return to the owner | `tests/workflow.cjs` "discussion requires authorization and validates scope/actions", "read-only brief validation records original instructions without dispatch", "explicit brief revisions retain context…", "a blocked verdict for a scope change returns to the owner without dispatch; the owner declines or authorizes"; owner notice for `blocked` in `tests/workflow-sessions.cjs` | Met offline | None within the item |
| 3 | Fresh-context input for Issue B excludes Issue A and parent history, keeps instructions, decisions and brief; resume keeps its own continuity | `tests/workflow-native.cjs` (both CLIs); native dispatch child-input marker checks; [Codex Native Worker Preview](#codex-native-worker-preview) | Met with actual native synthetic provider | Sizes are input bytes, not token or quota usage |
| 4 | The main session stays responsive while implementation, testing, review and CI waiting progress elsewhere; main gets bounded summaries | `tests/workflow-native.cjs` "independent native conversation stays responsive and isolated during implementation, checks and review" and "unrelated native conversation stays isolated during GitHub wait…" on both CLIs; `tests/workflow-parent-native.cjs`; `tests/workflow-parent-claude-managed-native.cjs`; projection bounds in `tests/workflow-sessions.cjs`; [live](#live-runs-on-the-owners-host) L5: the owner's interactive main session answered an unrelated question while each workflow ran, and received a bounded notice on both CLIs | Met live | None within the item |
| 5 | Dispatch/review/fix loops; three correction rounds, escalation, worker failure, quota exhaustion, cancellation and approval rejection have tested behavior | `tests/workflow.cjs` correction rounds, "worker failure retains interrupted action…", "pause and cancel interrupt owned workers…", "usage-limit and auth failures escalate with a bounded reason, keep work and never retry", the blocked-verdict owner decline; native provider-failure cells (real 429 and 401 responses) on both CLIs; approval rejection as native permission denial: Claude's selected policy denies Write and `git commit` without bypass, and both CLIs' guard denials are counted in the native receipts | Met with actual native synthetic provider | Live usage-limit and authentication wording was not observed: no live run hit a limit or an authentication failure |
| 6 | A fake GitHub/event transport covers duplicates, lost notifications, ack/restart, head changes, same-head CI reruns, stale reviews, transient/auth errors and unknown writes, with no duplicate dispatch or unsafe merge | `tests/workflow-github.cjs` (47 cases incl. "feedback edits and lost notifications…", "auth, transient errors…", "unknown push and PR outcomes reconcile…", write/merge SIGKILL groups); `tests/workflow.cjs` duplicate-delivery and spool cases; `tests/workflow-joint-restart.cjs`; `tests/watch.cjs` | Met offline | None within the item, which asks for a fake transport |
| 7 | Quiet waits cost zero model turns; a real watched CI/PR event reaches the coordinator while the parent is idle, with no reminder or cron, on both CLIs | `tests/workflow.cjs` "quiet waits create no periodic model turns…"; `tests/workflow-native.cjs` zero quiet requests and a loopback CI rerun resuming the coordinator on both CLIs; [live](#live-runs-on-the-owners-host) L5: no action between the waiting review and the real CI event on both CLIs | Met live | None within the item |
| 8 | Coordinator-only merge tied to the brief, reviewed SHA and required checks; a newer head forces re-evaluation; implementers cannot merge; protections stay effective | `tests/workflow-github.cjs` "only coordinator can accept or merge; newer heads invalidate review", "coordinator exact-head acceptance issues one rules-enforced merge…", merge-queue and closure refusals; [live](#live-runs-on-the-owners-host) L5: squash merges at the reviewed heads through a protected `main` with a strict required check, on both CLIs | Met live | Merge queues are unsupported and refused before a merge request |
| 9 | Recovery tests simulate shutdown at dispatch, implementation, review, waiting and merge; state survives; no duplicate coordinator or replay; dirty work kept | `tests/workflow-sessions-integration.cjs` SIGKILL groups; `tests/workflow-github.cjs` write/merge-crash; `tests/workflow.cjs` "task ownership prevents duplicate coordinator starts"; native SIGKILL windows 1-5 on both CLIs ([Configured Two-Worker Native Batches](#configured-two-worker-native-batches)) | Met with actual native synthetic provider | Simulated shutdowns only; live host or power-loss restart is not covered |
| 10 | Sessions grouping, local use without GitHub, archive/delete, saved drafts/PTYs and issue cleanup; remote watch independence and shared MCP ownership without allocations | `tests/ssh_bridge.py` "active workflow with parked draft and shared MCP ownership" (one fixture); `tests/workflow_sessions.py` grouping, local launcher and cleanup-only cases, and a real host handoff through the watch launcher under a long data home; `tests/session_menu.py` draft/PTY parking; `tests/watch.cjs` independent remote watch; `tests/workflow-sessions.cjs` ownership | Met live | The interactive Sessions-menu archive/restore sequence over SSH was not rerun for CX-25 (owner-verified for CX-22) |
| 11 | Credentials absent from briefs, artifacts, logs, summaries and packaged files; permission inheritance and role-enforcement limits documented | `tests/workflow.cjs` brief credential rejection and "planted credentials never reach workflow state, events, journals, reports or native prompts"; `tests/workflow-sessions.cjs` planted projection/outbox check; `tests/smoke.mjs` planted runtime data absent from both packaged editions; [workflow guide](WORKFLOWS.md) permission and redaction limits | Met offline | Redaction is pattern-based and cannot identify every possible secret (documented) |
| 12 | Native subscription access on entry paid and higher tiers for each platform, with exact CLI versions | [Live runs](#live-runs-on-the-owners-host) with Codex 0.178.0 (ChatGPT Pro Lite) and Claude 2.1.323 (Claude Team): native, default and two-worker on both CLIs | Met on higher tiers | Entry paid tier not tested, by owner decision: "You don't need to test on other tiers for now. Use what you have." Live runs used Codex Pro Lite and Claude Team |
| 13 | Both extracted editions contain the skill and runtime files and pass checks; no runtime data in archives | Both editions' packaged checks each increment (188); from inside each extracted edition, native dispatch `positive` and `batch-write` on both CLIs and the whole `tests/workflow-native.cjs` suite (14 cases, including skill discovery); `tests/smoke.mjs` planted runtime data absent from both editions, and Dockerfile CLI pins equal the native gates | Met live | None within the item |
| 14 | Docs updated for v2.4.0 (help, guides, Sessions, architecture, configuration and upgrade, agent instructions, CHANGELOG); docs and link checks pass | Docs check (29 documents / 253 links); help, the workflow, watch and Sessions guides, architecture, upgrading, usage and maintaining, the skill and the agent guidance cover the v2.4.0 behavior; CHANGELOG entries under Unreleased labeled for v2.4.0 | Met (release heading deferred to authorized release prep) | `VERSION` and the v2.4.0 heading change only in owner-authorized release preparation |
| 15 | End-to-end owner demonstration with a versioned record naming who supplied live evidence | None; [live](#live-runs-on-the-owners-host) L1-L5, run by the reviewer on the owner's host with the owner's accounts and decisions | Met live | None within the item |

Usage-limit and authentication evidence: a loopback provider returned the real
response shapes to Codex 0.178.0 and Claude 2.1.323. Codex reported `turn.failed`
"You've hit your usage limit…" (1 request, no retry) and "unexpected status 401
Unauthorized…" (6 requests, its own retries). Claude reported an error `result`
with `api_error_status` 429 or 401 (`CLAUDE_CODE_MAX_RETRIES=1` for these cells).
Each workflow stopped in `needs-recovery` with the matching `escalation`,
started no worker and kept its counter at 0. A token planted in the failure text
is redacted from the stored reason.

Phase responsiveness evidence: for each CLI, `tests/workflow-native.cjs` holds the
workflow's real fresh-implementer request, then a real program check, then the
coordinator's second review request. While each is held it runs a separate
native conversation. That conversation completed in about 0.3-0.6 s each time,
received no workflow history, and the workflow's requests received none of it.
The workflow then completed with its check passing.

Planted-credential evidence: `tests/workflow.cjs` sets a secret-named environment
value and two token-shaped strings, and plants them in:
- the implementer's output;
- the coordinator's summary and feedback;
- a check's stdout and stderr;
- a real `cx-watch` event in the workflow's spool;
- a raw event enqueued directly.

The workflow completes. No planted value appears in any file under its state
directory (`state.json`, `events.jsonl`, `watch-events.jsonl`, native records) or
in any prompt sent to the native CLI. Each fix is load-bearing:
- without the `enqueue` redaction, the raw event leaks into `events.jsonl`;
- with the previous `cx-watch` redactor, it leaks into `watch-events.jsonl`;
- without the Sessions `clean()` change, a planted environment value reaches the
  projection.

`tests/smoke.mjs` plants credential-bearing runtime data in an ignored checkout
path and finds it in neither extracted edition.

Composed Sessions evidence: `tests/ssh_bridge.py` runs one fixture (fake SSH, no
allocation). A workflow worker's MCP command owns the shared remote shell, and
the owner's own command gets busy status 125. The owner's attempts to archive,
restore or delete the workflow-owned coordinator row are refused without a
request. Switching conversations is refused while the workflow command runs, and
the owner's process and unsent draft stay intact. After the workflow command
completes with its own output (none of the owner's), the owner parks the drafted
conversation, opens another and returns with the draft restored.

Extracted-edition native evidence at 8d051ea and 6d735f4: from inside freshly
extracted install and portable editions (paths with a space, Unicode and an
apostrophe; no Git metadata), these all passed:
- native dispatch `positive` and `batch-write` on Codex 0.178.0 and Claude
  2.1.323 (8 runs, every identity reaped, writer commits made);
- the whole native workflow suite (14 PASS lines per edition).

Skill discovery: the managed adapter links `skills/cx-workflow` into each
selected profile, pointing at the packaged skill. Codex then lists
`cx-workflow: (file: …/cx-workflow/SKILL.md)` in its skills instructions, and
Claude presents the skill's description, both in the native CLI's own provider
requests.

Owner live steps. For each, record the CX head SHA, the native CLI versions and the
host OS and architecture. Supply `cx-workflow status`/`events` output without
secrets, and name who ran the step.

- **L1 Docker-host editions.** Run `./scripts/verify-docker.sh --build`, then
  [Owner Docker and SSH Checks](MAINTAINING.md#owner-docker-and-ssh-checks)
  steps 1-3 for both editions. In each, run `cx-workflow validate --brief FILE`
  and an authorized local task from the [workflow guide](WORKFLOWS.md#start-a-local-task)
  to completion. Report the Docker version, the image ID and the image's CLI
  versions; `verify-docker.sh` now fails unless they are the Dockerfile pins
  (Codex 0.178.0, Claude 2.1.323). The first L1 run, at `2202ec2`, built Codex
  0.179.0 from the former `latest` default; the pin fixes that. The L1 run at
  `c0ee748` found the packaged skill unreadable by the runtime user (0644 skill
  directories) and every live Codex native dispatch denied (an encrypted spawn
  message); see [Encrypted Spawn Messages and Guard Denials](#encrypted-spawn-messages-and-guard-denials).
  `verify-docker.sh` now also checks the skill as the runtime user. The L1 rerun at
  `1d66e0d` passed for the install edition with Codex. It also found that host
  `cx workflows …` controls failed for a user without a legacy `~/.codex`; they
  no longer need a native CLI home. Report `status`'s `nativeDenial`, if any.
  **Result:** passed at `1d66e0d` for both editions and both CLIs
  ([L1](https://github.com/BenjaminHerrera/CX/pull/26#issuecomment-7970961877), [matrix](https://github.com/BenjaminHerrera/CX/pull/26#issuecomment-7971336516)).
- **L2 Selected-account SSH.** Run the same checklist's step 6 with
  `--ssh ALIAS --remote-dir DIR --account ACCOUNT`, then the L1 local task
  from that session. **Result:** passed for Codex and Claude ([evidence](https://github.com/BenjaminHerrera/CX/pull/26#issuecomment-7972003220)).
- **L3 Ordinary selected-profile write.** Run a local task whose implementer edits
  and commits one file:
  - Codex: `sandbox` omitted or `workspace-write`, on a host where its sandbox
    runs.
  - Claude: `permissionMode` omitted or `acceptEdits`, with and without
    `Bash(git add:*)` and `Bash(git commit:*)` allowed.

  Run it once with the default implementer (no `workers`) and once with a
  native worker. Report whether the worker committed itself or the CX runtime
  recorded a `runtime-commit`, and whether the workflow completed.
  **Result:** Claude `acceptEdits` completed through `runtime-commit` with and
  without git allowances. Codex `workspace-write` cannot run on the owner's host
  (`apparmor_restrict_unprivileged_userns=1`), and CX reported `blocked`
  ([L3](https://github.com/BenjaminHerrera/CX/pull/26#issuecomment-7971336516), [allowances](https://github.com/BenjaminHerrera/CX/pull/26#issuecomment-7972003220)).
- **L4 Subscription tiers.** Run L3 with one worker and with
  `workers.maxConcurrent: 2` on each of: the Codex entry plan and a higher plan,
  and the Claude entry plan and a higher plan. Report each plan, model and any
  entitlement or quota error verbatim. **Result:** higher tiers only (Codex Pro
  Lite, Claude Team), by owner decision: "You don't need to test on other tiers
  for now. Use what you have." ([decision](https://github.com/BenjaminHerrera/CX/pull/26#issuecomment-7972003220)).
- **L5 Owner-to-merge.** In a disposable GitHub repository with a required
  check, authorize a GitHub brief from the main session. Keep an unrelated
  conversation going while the workflow implements, opens the draft PR, passes
  CI, is reviewed and merged by the coordinator, and returns a bounded report.
  Report the PR URL, merge SHA, events and the main-session notice receipt.
  Use `--background`. The first L1 attempt (at `e2d72cd`) found that the
  service could not start under a real data home, because its watch socket
  path exceeded the AF_UNIX limit; the fix binds host sockets by short names.
  Report `handoff.json` and the service log if a handoff fails. **Result:** passed
  for Codex and Claude, merged as `ceafaa9` and `dd55731` ([L5](https://github.com/BenjaminHerrera/CX/pull/26#issuecomment-7972503708)).

## Open Full-Issue Gates

The Sessions narrative brief-revision subset is covered by offline core, host
and menu fixtures: current managed context/account, already paused/quiescent
original service, host-local snapshot, complete diff pages and separate explicit
authorization with locked revision/digest checks. Protected and unknown fields
are retained exactly; stale service/boot/profile/revision or an unknown reply
cannot replay authorization. The broader CLI revision remains available. Live
Docker lifecycle validation of this UI, legacy service migration, cross-context
revision, remote file selection and editing action/policy fields in Sessions are
not established by these fixtures.

Configurable two-worker batches are now implemented in the bounded subset above.
Both native worker previews require explicit activation. Simulated interrupted-native
recovery windows 1-5 are covered on both platforms for single workers and
batches (see above); live host restart is not. Live GitHub writes/merge, Sessions/service lifecycle,
selected-account SSH transport, both extracted editions on a Docker host and
ordinary selected-profile write permissions remain unverified. Native subscription
evidence on entry paid and higher tiers/seats has not been supplied. The complete
owner authorization, independent conversation, dispatch/review/CI/merge and bounded
completion-report demonstration remains open. Selected process-shutdown fixtures
do not establish live host restart behavior. Broader revision UI and merge-queue
handling remain documented limits rather than universal additional acceptance
requirements. The [workflow guide](WORKFLOWS.md) documents the usable preview.

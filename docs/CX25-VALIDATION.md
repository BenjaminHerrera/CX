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
remaining Claude startup windows, the watcher-consumer joint restart,
live service/container/host crashes or live remote write/merge interruption. Existing
fake GitHub reconciliation tests remain separate evidence, and the broader crash
matrix is still open.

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

## Open Full-Issue Gates

Live GitHub write/merge evidence, merge-queue support, live Sessions/service lifecycle validation,
main-session bounded notifications, brief revision UI, remaining shutdown crash-window
injection stages, selected-account SSH transport end-to-end integration, both
extracted editions in a live Docker host and real native write permission checks
remain open. Native subscription evidence on entry paid and higher tiers/seats
has not been supplied. No foreground conversation/merge/owner completion
end-to-end demonstration is claimed. The [workflow guide](WORKFLOWS.md) documents
the usable local preview and its limits.

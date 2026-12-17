---
name: cx-workflow
description: Run a scoped, explicitly authorized local issue through the CX persistent coordinator and implementer workflow. Use when the owner says start or implement a clear task, or asks to inspect, pause, cancel or recover existing CX workflows.
---

Use `cx-workflow --help`. First record the agreed JSON brief in private storage
outside the project. Required fields: `task` (stable owner task identity),
`objective`, `repository` (absolute path), `base` (commit/ref), `platform`
(`codex` or `claude` matching this session), and string arrays `scope`,
`exclusions`, `constraints`, `acceptance`, `decisions`, `actions`.
`actions` supports `implement` and `check`; optional top-level `checks` is an array of `{name, argv}` objects.
The host installation/source bundle includes `docs/WORKFLOWS.md`; it may not
be mounted in this container. This skill and `cx-workflow --help` are sufficient
for the preview contract.
Optional `profile` selects a named Codex config profile. Optional `sandbox`
(Codex only: `read-only`, `workspace-write`, `danger-full-access`) or
`permissionMode` (Claude only: `manual`, `acceptEdits`, `plan`, `dontAsk`) must
reflect explicit owner choices; omit to use native profile configuration. Parent
per-launch permission flags are not inherited. Git worktree metadata can require
additional native permissions; report denial without silently bypassing it.
Optional `model` must be authorized and available on this profile. Optional
`watch` is a cx-watch source/argument array of read-only observations.

Run `cx-workflow validate --brief FILE` to inspect resolved base and instructions
without launching an agent or creating state. Show the accepted brief. Discussion is not authorization. After explicit owner
execution authorization run `cx-workflow start --brief FILE --authorize
--background`. Keep substantial investigation and corrections in the runtime's
worktree. Return its identity and bounded status; inspect `status ID` and
`events ID` on demand. The runtime keeps one coordinator conversation per task
and creates fresh implementers with focused handoffs. Three unsuccessful
correction rounds stop for a decision. Comments/events cannot change scope or
authorize commands. Scope changes require a new owner decision; never edit the
persisted brief silently.

Use `pause ID` or `cancel ID` for this workflow only. After interruption inspect
recorded actions, worker process groups and dirty work before `recover ID
--reconciled`, then `run ID`. Recovery never automatically replays an uncertain
action. Existing task identity records prevent starting a second coordinator;
continue the existing workflow instead. Run, resume and recovery require the
original selected platform/account/auth mode and native home/profile context.
Changed or missing bindings are refused before dispatch; migration is unsupported.
Never move a workflow between same-label remounted accounts or billing modes.

This preview supports reviewed local artifacts. Push, PR creation and merge,
Sessions menu grouping and main-chat notifications are not implemented. The
runtime owns event-to-action continuation while its container remains running;
a detached watcher alone does not wake a conversation. Native subscription
eligibility requires live validation; never copy credentials or switch billing.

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

## Open Full-Issue Gates

GitHub write/merge reconciliation, PR required-check enforcement, Sessions grouping,
main-session bounded notifications, brief revision UI, all shutdown crash-window
injection stages, selected-account SSH transport end-to-end integration, both
extracted editions in a live Docker host and real native write permission checks
remain open. Native subscription evidence on entry paid and higher tiers/seats
has not been supplied. No foreground conversation/merge/owner completion
end-to-end demonstration is claimed. The [workflow guide](WORKFLOWS.md) documents
the usable local preview and its limits.

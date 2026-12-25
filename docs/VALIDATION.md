# 📜 Validation Records

[Handbook home](README.md) · [Maintenance](MAINTAINING.md)

What was tested when a feature was built, by version. These records are not kept
up to date. Current checks are in [Maintenance](MAINTAINING.md).
Older records: [CX-2](CX2-VALIDATION.md), [CX-7](CX7-VALIDATION.md),
[CX-25](CX25-VALIDATION.md) and the [v2 integration](V2.md).

## CX-18 GitHub CLI Validation

The maintainer confirmed Docker verification and live GitHub authentication
for the GitHub CLI change in PR #19. The Docker verifier checks `gh` availability
in both packaged editions. The live authentication check confirms the token
works against GitHub. For setup and the authentication command, see
[GitHub CLI access](ACCOUNTS.md#github-cli-access) and
[PR #19](https://github.com/BenjaminHerrera/CX/pull/19).

## CX-18 SSH Handoff and Connection Check Validation

[PR #20](https://github.com/BenjaminHerrera/CX/pull/20) merged into `main` as
`94a3970`. Its final review passed 69 SSH bridge tests, 41 Sessions menu tests,
documentation checks, and [GitHub CI](https://github.com/BenjaminHerrera/CX/actions/runs/45327103195/job/138219219653).
The simulated SSH tests cover login and startup prompts, automatic menu and
assistant launch, manual fallback, and keeping the current directory in nested
Bash. The native connection fixture used Codex 0.172.0 and Claude Code 2.1.358
against loopback providers. Repeated probes preserved fixture history, and a
provider rejection produced a redacted error.

The automated checks above used simulated SSH and loopback providers. For
repeatable host checks, follow the [live SSH checklist](MAINTAINING.md#live-ssh-and-mount-verification)
and run [the provider check](USAGE.md#test-both-provider-connections).
Verify that Sessions has the same entries before and after the provider check.
The owner's subsequent integration-test confirmation is recorded below.

## CX-18 Watcher and Session Maintenance Validation

[PR #21](https://github.com/BenjaminHerrera/CX/pull/21) completes the `cx-watch`
workstream from [CX-18](https://github.com/BenjaminHerrera/CX/issues/18), following
the GitHub CLI work in PR #19 and SSH/connection checks in PR #20. It also fixes
Codex menu deletion using an inconsistent history home, recovers confirmed
stale Claude writer leases on the host, and adds watcher guidance to both CLIs.

The owner reported that the requested test passed and explicitly authorized
merging PR #21 and closing CX-18. This is owner-confirmed validation; raw host
output was not supplied, and Docker/live SSH were not rerun in the development
container.

Automated coverage includes watcher sources, state/restarts, CI reruns on an
unchanged head, and independent batch SSH for configured aliases. Native Codex
0.172.0 fixtures verify active and archived chat deletion after a fresh helper
launch, SQLite cleanup, and preservation of unrelated conversations. Host-side
lease tests retain markers for active PIDs, overlapping writable containers,
unknown states, malformed/symlinked records, and failed Docker inspection.
Launcher/package tests cover both extracted editions; prompt tests cover
Claude startup and Codex/Claude SSH launches with preserved older settings.

For upgrades, rebuild the image and start a new CX session. Local Codex users
retaining an older configuration should merge the watcher paragraph into
`developer_instructions`; SSH launches append it automatically. See
[Watch for Changes](WATCH.md) and [session maintenance](ACCOUNTS.md#remove-a-session).

## CX-13 Validation (Target v2.1.2)

The fix merged into `main` in [PR #14](https://github.com/BenjaminHerrera/CX/pull/14)
(merge commit `223570a`). It normalizes public MCP runtime permissions during
the image build and checks installed startup under the session UID/GID.
Existing images need a rebuild; source-file chmod alone does not fix an already
built image. See
[rebuild instructions](INSTALL.md#cx-13-mcp-adapter-rebuild-target-v212) and
[probe development](DEVELOPMENT.md#mcp-image-startup-checks).

**Docker verification: passed (owner-confirmed).** The owner confirmed that
`./scripts/verify-mcp-image.sh --build` passed after PR review, satisfying the
Docker image and packaged-startup verification gate for CX-13. The recorded
Docker-host run used Codex 0.171.0 and Claude Code 2.1.358.

The passing script covers:

- A disposable image built from MCP sources forced to 0600 initialized and
  discovered tools as UID/GID 23456; `ssh_status` succeeded against the simulated
  bridge for both CLI configurations. The verifier also checked root ownership,
  readability and lack of write access to installed runtime files.
- Deliberately unreadable and unloadable installed adapters produced the expected
  `adapter_permission` and `adapter_load` failures.
- Install and portable editions both passed the session-user startup preflight
  and native `--version` launch for both CLIs.

Local review also passed the existing MCP suite, seven preflight checks, 25
smoke/install/package checks, remote-client checks, documentation and syntax
checks. GitHub's Offline checks passed. The review container could not rerun
Docker, and its account suite stopped because host Python 3 was unavailable;
those review limitations are separate from the confirmed Docker-host result.

The Docker test packages reported CX 2.1.1 with the CX-13 fix applied.
For v2.1.2, `CX_NATIVE_MCP=1 node tests/native-history.mjs` passed with Codex
0.171.0 and Claude Code 2.1.358. Both native clients advertised `ssh_status`
to a loopback model simulator, called the actual source adapter, and returned
the simulated Unix-socket bridge's response. Each client sent exactly one
status request. The fixture uses disposable homes and synthetic API keys.
Provider authentication and live SSH execution remain unverified for CX-13.

## CX-22 Archive and Routing Validation

On December 4, 2026, the owner reported **all PASS** for the live checklist
at implementation commit `8ef71f74b3cca82080227bb1af9044d2db72331b`,
merged through [PR #23](https://github.com/BenjaminHerrera/CX/pull/23).

| Edition | Codex local | Claude local | Codex SSH | Claude SSH |
|---|---|---|---|---|
| Installed | PASS | PASS | PASS | PASS |
| Portable | PASS | PASS | PASS | PASS |

These are owner-reported Docker/provider/SSH results, recorded in the
[acceptance comment](https://github.com/BenjaminHerrera/CX/pull/23#issuecomment-7427035225);
the reviewer did not independently execute those live checks or receive host
logs. Reviewer-run checks passed: 52 menu/controller tests, 6 PTY routing tests,
33 account/adapter checks, 4 archive checks, and documentation/whitespace checks.
The release preparation changes versions and documentation; it does not alter
the accepted archive/routing behavior. This evidence does not establish
unrelated SSHFS/FUSE, Windows Terminal, or live scheduler compatibility.

The implementation was checked with native Codex 0.174.0 using disposable
histories and no model requests. The native protocol schema accepts
`thread/archive` and `thread/unarchive` with a full `threadId`. The native
fixture archives, restarts its history client, unarchives, and compares UUID,
title and transcript contents. Claude archive fixtures preserve transcript
and native index bytes and verify CX-owned metadata across a fresh helper.
Claude Code 2.1.358 is the configured image baseline.

Run the focused checks from the implementation checkout:

```bash
node tests/session-menu.mjs
CX_NATIVE_HISTORY=1 node tests/session-archive.mjs
python3 -B tests/session-routing.py
python3 -B tests/session_menu.py
node tests/accounts.mjs
node tests/sessions.mjs
```

The PTY routing suite uses fake Docker and SSH with real host supervisors.
It covers both CLIs in local/SSH mode, model and Codex policy options, startup selection, new
conversations, assistant exit, empty/archived-only history, explicit tasks,
native selectors, discovery failure and explicit quit. The existing SSH,
terminal, MCP, account and package suites retain their individual scope.

### Owner Docker and SSH Checks

The owner reported the following checklist passing for CX-22. Use disposable
conversations to reproduce it when upgrading or testing another host.

1. Build the image from the implementation checkout. Create both archives with
   `./scripts/package.sh --output /tmp/cx22-packages`, extract each to a fresh
   directory, and install the install edition under a temporary prefix using
   its `install.sh --no-build --prefix PREFIX`. Use `PREFIX/bin/cx` and the
   portable edition's `./cx` as the two launchers in the steps below.
2. For each edition, select a separate disposable `CX_DATA_HOME`, add a
   subscription profile with `accounts add --agent CLI --account smoke --auth
   subscription`, and use its explicit `--login` command. Repeat with Codex
   and Claude. Authentication stays in the native CLI.
3. Launch `PROGRAM PROJECT --agent CLI --account smoke --model MODEL`. On
   empty history the assistant should start. Send a short message and exit
   that disposable conversation. Sessions should return. Rename the row
   `CX-22 smoke`, then press `a` and confirm it leaves Active.
4. Select Archived, search for `CX-22 smoke`, and press `u`. Confirm the row
   returns to Active without an assistant launch. Archive again, restart CX,
   and confirm archived-only discovery exposes the Archived view. Press Enter
   to restore and resume. Confirm the previous message, title and UUID remain.
5. Open Sessions while that assistant runs. Confirm archive is refused for its
   running row. Press `n` to start another conversation, then select the saved
   running row and verify its process and draft are retained. Delete only the
   disposable stopped conversation. A Claude pending-deletion row must stay
   hidden and unavailable for restore.
6. Repeat the routing/archive sequence using `--ssh ALIAS --remote-dir DIR`
   on an authorized test host. Complete login/MFA and shell-startup prompts
   directly. Sessions must appear after readiness without another keypress.
   Verify opening the menu leaves an existing command or idle allocation under
   the same bridge ownership and never replays it. Record local/SSH and
   install/portable results for each CLI independently.
7. Confirm explicit prompt, full resume UUID, `--last`, exec/print, login,
   auth-status, `test_connection`, shell and help commands follow their
   explicit launch paths. Ctrl-] q must exit. Record native versions, any
   discovery errors, and the exact implementation SHA alongside the results.


## CX-25 Preview

See the [versioned validation record](CX25-VALIDATION.md) for the partial local runtime, native loopback evidence and remaining full-issue gates. Both archives must include `container/cx-workflow`, its skill and the workflow suites. Optional parent delivery adds `workflow-parent.cjs` fake crash/transport checks and `CX_NATIVE_WORKFLOW=1 node tests/workflow-parent-native.cjs` for a disposable actual Codex parent receipt. Queue submission and UI notice reads do not count as receipt. This preview does not satisfy live subscription, host lifecycle or full GitHub merge acceptance.

Current-owner binding additionally uses `tests/workflow-parent-current.cjs`;
the opt-in native parent suite includes actual native owner-tool public CLI
registration and `--no-daemon` refusal. Keep current helpers/peer script in both
release editions and the image context. Rebuilt images declare Python3; syntax
and package fixtures do not prove a Docker build or installed-image behavior.

The existing Sessions integration command also runs three joint watcher/consumer
restart cases after its 27 original checks. `node tests/workflow-joint-restart.cjs`
is the standalone entry; both archives include its three fixture helpers. These
Linux process-SIGKILL cases use fake native commands and a stdlib Python subreaper,
with no GitHub/provider transport. They cover selected original-producer delivery
and consumer acknowledgement windows, not a complete crash matrix or live host
restart acceptance.

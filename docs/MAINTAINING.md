<a id="maintenance-and-verification"></a>

# 🧪 Maintenance and Verification

The v2 integration is on `main`. This guide describes validation and packaging
for current work; implementation-time records remain in the handbook's
[validation section](README.md#validation-and-versions).

Start with the [development guide](DEVELOPMENT.md) for local setup and component
workflows. See [GitHub maintenance](GITHUB.md) for triage, repository settings,
and the release checklist. The [documentation index](README.md) lists all guides.

The launcher is Bash; interactive supervision and the SSH bridge use Python 3.11+ standard
library modules plus bundled pure Python pyte/wcwidth sources for screen
rendering. The container client and wrapper tests use Node.js built-in
modules. The MCP suite requires the locked SDK dependencies; other suites need no npm dependencies.
Host Node.js is needed for maintenance, not ordinary cx use. Host Python is
required for managed interactive sessions, SSH mode and their tests.

<a id="offline-checks"></a>

## 🧪 Offline Checks

Run from the repository or an extracted release. Installed program folders
contain runtime code and documentation, while tests and maintenance scripts
remain in the source distribution.

```bash
node tests/smoke.mjs
node scripts/docs.mjs --check
node tests/accounts.mjs
node tests/sessions.mjs
node tests/session-menu.mjs
python3 -B tests/session_menu.py
node tests/import-sessions.mjs
node tests/remote-client.mjs
npm ci --prefix container/mcp --ignore-scripts
node tests/mcp.mjs
node tests/mcp-preflight.mjs
python3 -B tests/ssh_bridge.py
python3 -B tests/slurm_setup.py
python3 -B tests/screens.py
```

| Suite | Coverage |
|---|---|
| `scripts/docs.mjs --check` | Canonical handbook source inventory, local Markdown targets/anchors; wiki generation is also checked in CI and both extracted editions |
| `import-sessions.mjs` | Copy-only native history migration, dry run, independent copies, archive/compression deduplication, conflicts, metadata merge, SQLite/WAL and missing/truncated rollout checks; opt-in native discovery and paginated resume |
| `sessions.mjs` | Exact-ID removal, CLI collisions, transcript/index preservation, symlink refusal and native error handling; opt-in native Codex fixtures cover archives, descendants and SQLite cleanup |
| `workflow-claude-membership.cjs`, `workflow_sessions.py`, `session_menu.py` | Typed Claude subagent membership, parent/action and rebinding checks, projection privacy, grouping and detail rendering; agent IDs never become standalone history targets. These offline checks alone do not establish native completion |
| `workflow-native-claude.cjs`, `workflow-native-claude-native.cjs` | Offline native protocol/guard/lifecycle/recovery checks; opt-in actual Claude foreground dispatch, nested refusal, exact SIGKILL/no replay and matching-hook refusal with synthetic profiles/providers. Preserves native policy; no live subscription/write/host/image claim |
| `smoke.mjs` | Shell syntax, Docker argument generation, workspace layout, file/directory mounts, masking, piped tasks, credential/path rejection, install/upgrade/removal, environments, packaging, and extracted editions |
| `screens.py` | Saved screen isolation, full-width bars, normal/alternate scrollback, pinned history, resize, Unicode, dim text and background shading, indexed/RGB colors, underline styles, standalone imports, and optional native VT tests |
| `slurm_setup.py` | Fake SSH server setup, separate aliases, paths with spaces, job-ID patterns, idempotence, hook discovery, configuration privacy, and refusal of unmanaged hooks |
| `remote-client.mjs` | Command transport, quoting, streamed output, and returned exit status |
| `mcp-preflight.mjs` | Real source adapter initialization, simulated status, unreadable/missing code, loader/protocol failures, bounded diagnostics and timeout; no installed-image claims |
| `mcp.mjs` | SDK discovery, input validation, structured results, command routing, and adapter restarts |
| `ssh_bridge.py` | Real PTYs with fake SSH, persistent shell state, framing, terminal handoff, resizing/restoration, manual input exclusion, terminal-reply ownership, Windows/enhanced keyboard modes, paste, wheel routing/encoding, capture toggle, history controls, theme reply isolation, TTY restoration, and mocked SSHFS setup/cleanup/instructions |

The suites use temporary fixtures, never sign in, and never send model
requests. The wrapper suite uses fake Docker. The SSH suite requires Linux
PTYs and Python 3.11+; it mocks FUSE operations. Passing these tests does not
establish live Docker, SFTP, SSHFS, or authentication compatibility.

<a id="native-cli-account-compatibility"></a>

## 👤 Account Compatibility Checks

Use `CX_NATIVE_HISTORY=1 CX_NATIVE_CLAUDE=/path/to/claude node tests/native-history.mjs`
for real native storage, selected-auth resume and concurrent distinct conversation
checks against a loopback simulator. This suite does not establish live account
login, provider compatibility or Docker mount behavior. See [supported
versions](ACCOUNTS.md#supported-versions). Recheck compatible CLI
versions when changing either version override or storage topology.

The image pins both CLIs: `ARG CODEX_VERSION=0.178.0` and
`ARG CLAUDE_VERSION=2.1.323` in `container/Dockerfile`, with the same defaults in
`bin/cx` and `scripts/verify-mcp-image.sh`. The workflow native-worker previews
and current-parent delivery accept only those exact versions. `tests/smoke.mjs`
fails if a pin, a build default or a native gate drifts, and
`scripts/verify-docker.sh` fails if the image's CLIs differ from the pins.
Moving either pin is a separate change that updates the gates together and
reruns the actual native suites (`CX_NATIVE_WORKFLOW=1 tests/workflow-native.cjs`
and both native-dispatch harnesses) on the new version.

<a id="native-workflow-suites"></a>

## 🤖 Native Workflow Suites

```bash
scripts/verify-native.sh
```

This runs five suites with the real Codex and Claude programs of the built image.
They cover workflow runs and the delivery of results to a conversation. Synthetic
profiles and a loopback provider replace accounts and models. CI skips them, so
run them before a release and after a change to launch options, the image or the
pinned CLI versions. It takes two to three minutes.

<a id="live-docker-verification"></a>

## 🐳 Live Docker Verification

On a supported host with a local Docker daemon:

```bash
./scripts/verify-docker.sh --build
```

This builds the image, checks that its Codex and Claude versions equal the
Dockerfile pins, checks as the runtime user that the packaged `cx-workflow` skill
is readable and installed into both CLIs' profiles, packages and extracts both editions, installs to a
disposable prefix, and runs containers against temporary projects. It checks
the three-folder workspace layout, project and added-directory writes,
standalone file writes, read-only ignore masks, and persistent storage. It
uses disposable credential stores and makes no sign-in or model requests.
Fixtures are removed afterward. Omit `--build` to use an existing image.

The source directory must be writable. Tests exercise paths containing spaces.
Afterward, use a disposable project to validate live Codex sign-in and account
access. Check each architecture and Docker mode you intend to support.

<a id="live-ssh-and-mount-verification"></a>

## 🌐 Live SSH and Mount Verification

On a host with Python 3.11+, OpenSSH, SSHFS/FUSE, and an accessible SSH/SFTP
server, use a disposable remote directory:

1. Start a managed interactive SSH session with a configured alias and
   `--remote-dir`. Complete login/MFA and any Bash startup prompts. Confirm
   Sessions opens without a shortcut. With a disposable empty history, confirm
   CX starts the selected assistant instead. Dismiss the initial menu and press
   Ctrl-] c to check the manual launch path. Check `cx-remote status` and
   confirm that a directory change persists when you start a nested `bash -i`.
2. Switch with Ctrl-] r and Ctrl-] c. Confirm each saved screen restores
   without the other session's text, the full-width bar changes green/blue,
   and the bar survives clear-screen commands, alternate buffers, and resizing. Repeat Ctrl-] r at a password/MFA
   prompt and confirm no extra text is submitted. Check Windows Terminal/WSL
   separately, including focus changes, delayed terminal replies, enhanced
   keyboard key releases, Unicode, and bracketed paste. Check resizing,
   interruption, and reconnection. Disconnected commands must not be replayed.
   Scroll Codex chat history with the wheel, check Shift-drag and Ctrl+Shift+C,
   and toggle Ctrl-] m for plain drag selection. Confirm Ctrl-] b returns to
   live output and streaming output does not snap saved history back. Compare
   dim placeholder text, prompt backgrounds, indexed colors, and text styles
   against a local session using the same Windows Terminal theme.
3. Start with `--ssh-mount` and inspect `/workspace/remote`. Confirm reads
   succeed and writes through the mount fail. Confirm remote command execution
   still works.
4. Repeat with `--ssh-mount=rw`, write a disposable file through the mount,
   and verify its contents on the server. Exit and confirm the owned SSHFS
   mount is gone. Exercise mount failure and busy-unmount recovery separately.
5. For each Slurm site, use an authorized small CPU and GPU allocation to
   check readiness, `hostname`, command output and exit status, persistent shell
   state, and close/cleanup. Check Delta MFA on Delta itself. The mount stays
   on the configured SSH host; it does not follow compute nodes.

The 1.2.1 checks include the wrapper, bridge, screen-rendering, and client
suites. The screen suite additionally runs independent native VT checks when
tmux is present in the test environment; otherwise those checks are skipped.
tmux is never required to run cx. The offline tests do not use a live SSH
account or send a model request. Windows Terminal input records are tested as protocol
fixtures, not through a live Windows Terminal application. Live
Windows Terminal/WSL sessions, Docker builds and bind mounts, SSHFS/FUSE,
real sign-in, and Delta MFA remain unverified in the supplied environment.

<a id="build-shareable-archives"></a>

## 📦 Build Release Archives

Update `VERSION`, the changelog, and release-specific documentation first:

```bash
./scripts/package.sh
cd dist
sha256sum -c SHA256SUMS
```

For version 2.4.0 the outputs are:

```text
dist/
├── cx-2.4.0-install.tar.gz
├── cx-2.4.0-portable.tar.gz
└── SHA256SUMS
```

Each archive contains a versioned top-level directory, `START-HERE.txt`,
documentation, runtime helpers, maintenance tools, tests, and a per-file
`MANIFEST.sha256`. Verify extracted files with
`sha256sum -c MANIFEST.sha256`. The outer checksums verify the compressed
archives. Use `./scripts/package.sh --output /some/directory` for another
destination. Docker images are not bundled.

Packaging uses the explicit list in `scripts/package.sh`; review it when
adding files. Do not replace it with `tar .`, since a working portable bundle
can contain credentials and environments. `data/`, `dist/`, logs, test
fixtures, and Python bytecode are ignored by Git and excluded from archives.
Keep intended runtime helpers and tests in the release file list even when
those files have not yet been committed.

<a id="source-lineage"></a>

## 📄 Source Origin and Licenses

The original inputs were `.local/bin/cx`,
`.local/bin/cx-config/config.toml`, and the Dockerfile, `cx-entrypoint`, and
`cx-env` under `.local/share/cx`. Personal settings, credentials, workspace
metadata, and existing environments were not imported into the repository.

CX is released under the [MIT license](../LICENSE) starting with 2.4.0. Earlier
releases were published without a license. Container components retain their
upstream licenses. The bundled renderer libraries retain their own licenses and
replaceable source copies. See
[third-party notices](../bin/vendor/README.md); retain every listed source and
license file when updating or packaging them. The screen suite verifies that
the renderer imports with site packages disabled.

Terminal protocol references used for input routing:

- [Microsoft console virtual terminal sequences](https://learn.microsoft.com/en-us/windows/console/console-virtual-terminal-sequences)
- [Windows Terminal input mode specification](https://github.com/microsoft/terminal/blob/main/doc/specs/%234999%20-%20Improved%20keyboard%20handling%20in%20Conpty.md)
- [xterm control sequences](https://invisible-island.net/xterm/ctlseqs/ctlseqs.html)
- [Enhanced keyboard protocol](https://sw.kovidgoyal.net/kitty/keyboard-protocol/)

MCP verification: use the SDK client against the real adapter, plus bridge
PTY tests for tracked output and cancellation. Verify discovery in a rebuilt
Docker image and a live Codex SSH session. Check --no-ssh-mcp, a missing adapter,
reserved-name conflicts, adapter restart/polling, output truncation, and unknown
outcomes after disconnect. Release archives contain adapter sources and
lockfile, never node_modules; run npm ci for source MCP tests.

Interactive-session checks use a fake allocator and real PTY plus unit tests
for token/job matching, fragmented frames, manual-focus gating, nested shell
state, output, return codes, cancellation, and disconnect. Validate GNU screen
attachment and Slurm with a small explicitly authorized allocation on-site;
the simulator cannot prove site-specific timing or authentication behavior.
On 2026-11-09, live Alpine `sinteractive` CPU and A100 MIG GPU tests reached
compute nodes through the MCP bridge, ran commands, and closed both jobs; the
CPU test also confirmed shell state persists across commands. The scheduler
showed neither job remaining afterward. Other sites and allocation modes
still need their own checks.


Named-session release checks are recorded in [CX-7 validation](CX7-VALIDATION.md).
Menu fixtures and native Codex naming checks do not establish live Docker, SSH
handoff, Windows Terminal selection/paste, or scheduler compatibility. Confirm
fresh guidance and native ownership failures on an integrated host before release.
Claude writer leases cover interactive supervision and managed exec/print launches;
inspect stale leases/gates only with the related writers and maintenance stopped.

<a id="cx-18-github-cli-validation"></a>
<a id="cx-18-ssh-handoff-and-connection-check-validation"></a>
<a id="cx-18-watcher-and-session-maintenance-validation"></a>
<a id="cx-13-validation-target-v212"></a>
<a id="cx-22-archive-and-routing-validation"></a>
<a id="cx-25-preview"></a>
<a id="owner-docker-and-ssh-checks"></a>

## 📜 Validation Records

Results from earlier versions are in [Validation Records](VALIDATION.md).

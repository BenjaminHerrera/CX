<a id="system-map-and-access-model"></a>

# 🧱 Architecture and Access Model

[Handbook home](README.md) · [Workspace walkthrough](WORKSPACES.md) · [Session walkthrough](SESSIONS.md)

<a id="package-layout"></a>

## 📁 Package Layout

```text
cx package/
├── cx                    Portable entry point; selects bundle-local data
├── bin/
│   ├── cx                Host launcher used by both editions
│   ├── cx-ssh-bridge.py   Optional host SSH/terminal/filesystem supervisor
│   ├── cx-slurm-setup.py  Per-alias shared-path and remote hook setup
│   ├── cx_screen.py       Independent saved screens and reserved session bar
│   ├── cx-discord.py      Optional Discord bot; see Discord Bot below
│   └── vendor/            Pure Python renderer libraries and upstream licenses
├── config/config.toml    Default Codex developer instructions
├── container/
│   ├── Dockerfile        Node/Codex/Micromamba image
│   ├── cx-entrypoint     Select environment and start the requested process
│   ├── cx-env            Inspect and select persistent environments
│   ├── cx-remote         Container client for the host SSH bridge
│   ├── mcp/              Stdio SSH adapter and locked SDK dependencies
│   └── .dockerignore     Restrict image build inputs
├── install.sh            Install or upgrade managed program files
├── uninstall.sh          Remove managed code; preserve configuration/data
├── VERSION               Package release version
├── docs/                 User and maintainer guides
├── scripts/              Release packaging and live Docker checks
└── tests/                Offline regression suites
```

Installed `PREFIX/bin/cx` is a symlink to `PREFIX/share/cx/program/bin/cx`.
That launcher resolves its real path. `program/config` links to the preserved
`PREFIX/share/cx/config`, so upgrades replace code independently of settings.
Portable mode reaches the same launcher through the top-level `cx` wrapper.

<a id="account-adapters-and-shared-history"></a>

## 👤 Account Adapters and Shared History

`bin/cx-accounts.sh` owns host metadata, combined CLI/account selection, and
selected-profile/history mounts. `container/cx-agent` contains the two built-in
adapters for authentication, task flags and native launches; it has no plugin
loader. Common Docker, workspace, limits and environment policy remain in the
launcher/entrypoint. Claude project settings are read through ephemeral native
project-source links; common guidance appends to the default prompt and native
prompt snapshots are disabled so resume receives current context.
An ephemeral native memory file imports the project's `AGENTS.md` files because
additional-directory discovery loads only Claude memory files. Native import
deduplication, relative resolution, exclusions and managed restrictions remain in
effect. The wrapper's first `--` is consumed at the final CLI adapter boundary;
subsequent arguments become native options, and a second `--` remains native.

Managed homes default to `CX_DATA_HOME` (`~/.local/share/cx/data`, or portable
`bundle/data`). Only one profile home plus one CLI history tree is mounted.
Codex sessions/archives/index/history/locks are linked into shared storage and
`CODEX_SQLITE_HOME` selects shared native SQLite metadata. Claude shares native
`projects/` with configuration private in `CLAUDE_CONFIG_DIR`. No credentials or
settings are copied between accounts, and no databases or historical attribution
are rewritten. Directory mounts support atomic credential refresh/logout.
Explicit `CX_CODEX_HOME` retains legacy behavior outside history sharing.
The optional host `scripts/import-sessions.mjs` copies native file-backed
histories into this managed layout. It preserves originals and attribution,
merges only history/index records, and never imports credentials or databases.
SQLite-projected native conversations import from validated durable rollouts;
native resume reconstructs their projections. Missing or truncated backing
history is refused unless explicitly skipped. See
[import behavior](ACCOUNTS.md#import-existing-native-sessions).
Shared storage does not override native account restrictions: Codex 0.169.0
filters account-scoped ChatGPT conversations by identity in its resume picker and
can reject cross-account resume when its ownership check is enabled. Managed
interactive `resume` uses `container/cx-codex-resume.mjs` to list shared history
through native `thread/list`, then hands the chosen ID to the real Codex CLI.
The helper never performs the resume or changes native checks. See the
[shared picker](ACCOUNTS.md#shared-codex-resume-picker).

See [accounts](ACCOUNTS.md) for the storage tree, native compatibility checks,
concurrency contract and live-check limitations. Both adapters share SSH/MCP;
the [CX-2 record](CX2-VALIDATION.md) retains its implementation-time validation.
Native configuration and ownership checks remain in force.

<a id="agent-neutral-ssh-launch"></a>

## 🌐 SSH Launch

The host adapter module `bin/cx_agent.py` builds CLI-specific session overrides;
the supervisor retains PTYs, filesystem lifecycle and command ownership only.
Codex receives its existing configuration overrides. Claude receives current
session instructions in the container environment and registers the same stdio
MCP adapter with session-only `--mcp-config`. Existing user/project servers remain
configured; `cx_ssh` is reserved and conflicts fail before assistant startup.
`container/cx-claude-config.mjs` validates Claude configs inside the container so
absolute paths, bind mounts and ignore masks match the CLI view. It scans the
active user/project sources and explicit config arguments, excluding unrelated
project entries saved in the account config. Native option arity comes from
the installed CLI's help, including aliases, optional and variadic values;
unknown arity fails explicitly rather than silently skipping later configs.
`--no-ssh-mcp` retains the command-line bridge and manual authentication guidance.
Both assistants reuse command tracking, cancellation and Slurm readiness matching.
The assistant bar shows the selected CLI/account. See [validation](CX2-VALIDATION.md)
for open live integration gates; fixtures do not prove live terminal or site parity.

<a id="session-data-flow"></a>

## 🔄 Session Data Flow

Sessions, `cx sessions remove ID`, `cx workflows remove ID` and the Discord
menu share the host planner in `bin/cx_delete.py`. It checks native descendants
and joins exact `startingSession` IDs to CX workflow records. Queues from before
this ID was passed on take it from the record of the supervisor, for the display
and for the selection of a deletion. The saved state stays as it is. The host binds
project paths to the data home and environment store by context hash. The
brief supplies only the path within a known mount.

The planner checks the full selection and collects consent for each changed
worktree and unsaved branch before releasing ownership. It rejects symbolic
links below the launcher’s canonical data home on paths to managed directories.
At any depth inside a workflow's own folder
it unlinks symbolic links as entries through directory handles and never follows
their targets. A link in place of the folder itself, its `worktree` or `artifacts`
folder or a record that CX must read is refused, as are links in Git metadata,
batch, service and ownership records. The unsaved-commit check uses local objects only.
It excludes the start commit in the workflow's `base` field if that is a full
ID of a local commit and an ancestor of the branch, and if it came from GitHub with
an issue preset or another branch or tag outside `cx-workflow/` contains it. After confirmation CX queues cancellation, verifies service identity
before stopping a dedicated container and signals only exactly marked workers
through PID file descriptors. It checks final losses before deleting anything.
Unverified ownership, live locks or unreadable records block cleanup. CX skips protected process environments after retries. For ended
workflows each uncertain GitHub write record needs separate consent. A display
alone never authorizes deletion of conversations. A service receipt can still
identify a stopped container through its instance label and store mount.
An absent project leaves its
Git entries for later inspection.
For each ended workflow CX removes its own claims and chats, exact Git
registration and verified local ref, stopped container and records. It retains
`state.json` until the other records are gone and the display row until last.
The main conversation goes last overall. Users can inspect and resume partial
cleanup from the remaining row. Host claim release and the history
deletion helper publish a hard link to a locked file as the history mutation
gate. Claude deletion also links its writer gate to that file. After a crash,
a confirmed retry can reclaim those links once the kernel lock is free.
Other mutation directories still require reconciliation. The bot retains exact-ID deletion notices
until the associated channel or card is gone.

A network-disabled Node helper handles a selection in one container. It
returns a result for each conversation and checks the descendant IDs again
before native deletion. A failed or uncertain request stops the batch without
automatic replay. The host mounts `cx-sessions.mjs` and its app-server client
read-only, alongside only the requested CLI histories; no profiles or project
directories are exposed. Codex uses a temporary empty home linked to shared
history and native deletion with exact-lookup guards. Claude deletes exact-ID
transcripts/session folders and filters project indexes. Both affect shared
history across accounts. See [session removal](ACCOUNTS.md#remove-a-session).

```mermaid
flowchart TD
    User[User starts cx] --> Launcher[Host Bash launcher]
    Launcher --> Docker[Disposable Docker container]
    Main[Selected local project] <-->|/workspace/main| Docker
    Extra[Extra local files and directories] <-->|/workspace/cx-external| Docker
    Auth[Codex credentials and settings] <-->|/codex-home| Docker
    Envs[Local workspace environment store] <-->|/cx-env| Docker
    Config[Package configuration] -->|read only at /etc/codex| Docker
    Docker --> Codex[Codex CLI or Bash shell]
    Launcher -. optional SSH .-> Bridge[Host Python supervisor]
    Docker <-->|private command socket| Bridge
    Bridge <-->|persistent SSH shell| Remote[Remote machine]
    Remote <-->|optional SSHFS view| Files[Host FUSE mount]
    Files <-->|/workspace/remote| Docker
```

Sessions start at `/workspace`, a container directory containing `main/`,
`cx-external/`, and `remote/`. The selected project mounts at `main/`; the
other folders are empty until used. The parent and unused placeholders are
read-only. No corresponding folders are created in the host project.

The image contains Node 24 on Debian Bookworm, Codex CLI, Micromamba, Git,
ripgrep, jq, curl, SSH client tools, bubblewrap, Bash, and tini. It does not
include a complete Python or application development environment. Optional
SSH supervision runs on the host; development environments live in `/cx-env`.

<a id="mounts-and-persistence"></a>

## 💾 Mounts and Persistence

| Container path | Source | Behavior |
|---|---|---|
| `/workspace/main` | Selected local project | Read/write; host changes persist |
| `/workspace/cx-external/...` | `--add-dir` and `--add-file` sources | Read/write; host changes persist |
| `/workspace/remote` | Optional host SSHFS mount | Read-only by default; rw edits affect the server |
| `/codex-home` or `/claude-home` | Selected private profile | Persistent selected-account credentials, settings and caches |
| `/cx-history` | Selected CLI history | Shared native history and resume metadata |
| `/cx-cache` | `CX_CACHE_HOME` or `CX_DATA_HOME/cache` | Shared package downloads, writable across projects |
| `/cx-env-shared` | `CX_ENV_SHARED_HOME`, default `CX_ENV_HOME/shared` | Owner-only environments in sessions and workflow services, read-only by default. `CX_ENV_SHARED_WRITE=1` requires an exclusive lock for the container lifetime. Overlapping extra mounts are refused |
| `/cx-env` | Workspace subfolder of `CX_ENV_HOME` | Persistent environments and selection |
| `/etc/codex` | Package configuration directory | Read-only system configuration |
| `/cx-ssh/bridge.sock` | Private host socket, SSH mode only | Serialized command requests and output |
| `/home/codex`, `/tmp` | Container tmpfs | Discarded when the container exits |

The launcher mounts the host user's mode `0700` cache in sessions. Workflow
services copy the same mount and environment. The launcher sets
`PIP_CACHE_DIR=/cx-cache/pip`, `UV_CACHE_DIR=/cx-cache/uv`,
`npm_config_cache=/cx-cache/npm`, `YARN_CACHE_FOLDER=/cx-cache/yarn` and
`CONDA_PKGS_DIRS=/cx-cache/conda` for Micromamba and conda.
These five settings also reach checks. Cargo keeps its temporary home because
`CARGO_HOME` can contain credentials and configuration alongside registry and
Git data. Use [cx cache clear](USAGE.md#share-package-downloads) on the host.

Under `CX_ENV_HOME`, `CX_ENV_STORE` then `.cx/env` select `named+NAME`.
A host adoption record (`adopt+` plus the full canonical path SHA-256)
pins a target ahead of automatic lookup. Existing path directories keep
their sanitized basename and first 16 hex digits of the canonical path
SHA-256, with `workspace-path` recording the source. For fresh paths,
`repo+` plus SHA-256 of lowercase host and case-sensitive repository path
identifies a network Git origin. Scheme, credentials, query, fragment,
trailing slash and `.git` are discarded. Local absolute, dot-relative and
`file:///` origins use a canonical local source path in a separate namespace.
Plain paths preserve literal `#` and `?` characters. In file URLs, encode them
as `%23` and `%3F` to select the same store.
Without a supported origin, CX uses the workspace path.
The plus sign separates these keys from legacy basenames.
Workflow services inherit the exact session mount. New registry entries
record the selection rule and path digest, checked against the resolved store and Docker
mount before recovery or resume. In each store, `active` holds the selection,
and `envs/` holds Micromamba environments. A new environment is never created
automatically. SSH host selection does not create a separate remote
Micromamba store or install packages on the server.

Extra directories and files share a sanitized naming space with numeric
suffixes for collisions. Files already inside the primary project reuse
that location and its masks. A standalone file bind mount exposes only that
file, supports in-place writes, and cannot be removed or replaced by rename
at its container mountpoint. Canonical credential paths are rejected.

<a id="ssh-supervision-and-remote-mounts"></a>

## 🌐 SSH Supervision and Remote Mounts

The Python 3.11+ supervisor owns separate PTYs for host OpenSSH and the
Docker/Codex launcher. Keyboard input reaches only the selected terminal.
Users complete authentication directly. For an eligible initial connection,
OpenSSH requests an interactive Bash login shell with a one-time
`PROMPT_COMMAND` hook. The hook performs setup and emits a randomized status
marker after the login files finish. The bridge consumes the marker and opens
Sessions without sending keystrokes to the remote PTY. Custom SSH commands and
shell configurations that replace the hook can use Ctrl-] c at a Bash prompt.
Remote commands run serially in one Bash shell and return combined
terminal output and status using randomized start/completion markers. Echoed
internal command text is excluded from results, and each command restores
its starting remote TTY settings on normal completion.

The terminal router buffers split escape sequences. Display queries are
answered from the requesting PTY's saved virtual terminal, so physical
terminal replies cannot enter another application's password or prompt.
Common input modes are tracked per PTY and restored on handoff. The bridge
owns physical SGR mouse tracking and forwards only wheel events to children
which request mouse input, encoding their requested protocol and excluding
the bar row. Other wheel events navigate that screen's saved history.
Clicks, drags, out-of-bounds events, and reports received with wheel capture
disabled are discarded. Shift-drag preserves native terminal selection;
Ctrl-] m disables capture for plain dragging. Bracketed paste bypasses shortcut
interpretation; enhanced keyboard releases are not treated as new keypresses.
Switching to an existing terminal only changes input routing. The initial
manual Ctrl-] c performs shell setup at a Bash prompt. The display layer keeps
an independent normal and alternate terminal screen
for each PTY. It draws only the active screen, never replays raw background
output, and reserves a full-width top row: green for SSH, blue for CODEX.
Notices stay in this row. Child PTY dimensions exclude it. The enclosing
terminal screen is restored on exit.

Both normal and alternate screens retain up to 2,000 lines of styled
scrollback, including lines moved by CSI S/T scroll commands. A separate
viewport offset leaves application buffers, cursor
coordinates, and query replies live while history is displayed. New scrolled
lines advance the offset to keep the viewed content in place until it ages
out; typing or Ctrl-] b returns to the live screen. Switching preserves offsets.
Local subclasses extend pyte's cells with dim/hidden/overline and underline
attributes; indexed colors stay palette references rather than fixed RGB
approximations. Vendor sources remain unchanged. Default color probes run
once at startup; validated replies populate a local cache for theme queries
and are never forwarded as input. COLORTERM is passed to Docker from the host.
The pyte/wcwidth sources are bundled with upstream notices; no runtime tmux
or host package installation is required. Rendering covers VT text rather
than arbitrary terminal graphics extensions.

A private per-session bridge directory and socket are accessible only to the
invoking UID. The directory is mounted read-only into Docker, but connecting
to its socket permits commands as the authenticated remote account. SSH
control sockets remain in a separate host-only directory. The bridge opens
no TCP listener and does not copy host SSH credentials into the container.
Normal host SSH configuration controls keys, jump hosts, and agent forwarding.

With `--ssh-mount[=ro|rw]`, host SSHFS reuses the authenticated SSH control
connection and mounts the selected absolute remote directory before Docker
starts. Docker binds that view at `/workspace/remote`. Read-only mode is
applied at both SSHFS and Docker layers. FUSE and its permissions belong to
the host; the container gets neither `/dev/fuse` nor extra capabilities.

The view remains on the initial host/path even when the command shell changes
directory or enters a compute allocation. Shell reconnection does not repair
a disconnected filesystem view; restart cx to recreate it. On exit, the
supervisor attempts unmounting after the local session stops. Failed unmounts
retain the temporary directory rather than recursively traversing a live
remote filesystem. See [SSH usage](USAGE.md#work-through-ssh) for recovery.

<a id="instructions-and-configuration"></a>

## 🔧 Instructions and Configuration

Normal launches mount the package's `config.toml` as system configuration.
SSH launches read its `developer_instructions` and append session details
through a CLI override: SSH host, initial directory, layout, authentication
handoff, file mount limitations, and optional SSHFS path/access mode. This
also adds current SSH guidance when an installed base configuration was
preserved from an older release. Codex user/task/project configuration can
also affect behavior; wrapper instructions are not the entire Codex prompt.

The container entrypoint selects the persistent environment before starting
Codex or a shell. `cx --shell` performs environment setup but does not start
Codex or inject developer instructions.

<a id="access-boundaries"></a>

## 🔒 Access Boundaries

Docker is the local outer boundary. Codex runs with `--sandbox danger-full-access`
inside it and can modify the shared writable files, credentials, and local
environments. Containers use the invoking UID/GID, a read-only root
filesystem, dropped Linux capabilities, and `no-new-privileges`. The main
Codex container also has configurable memory/CPU/process limits and a
file-descriptor limit. Shell/authentication helpers retain lighter limits.
Networking is enabled. No Docker socket, host root, arbitrary host home, or
SSH agent is automatically mounted.

Claude asks about an added folder in every session, because CX starts it in
`/workspace`. The launcher asks instead, once per folder, and keeps the answers in
`data/trusted-projects`. This file is not mounted into containers. After a yes,
`container/cx-claude-trust.mjs` marks `/workspace/main` as trusted in the settings of
the account. It also records accepted external folders at their container paths
under `/workspace/cx-external`. Different host folders can share a container path,
so the launcher checks the host path before every interactive Claude session.

Remote execution uses the remote account's permissions and is not constrained
by Docker's local filesystem boundary or resource limits. A read-only remote
mount does not revoke write permissions available through remote commands.
The terminal framing protocol is cooperative, not an isolation boundary
against the remote shell.

`.codexignore` adds empty read-only overlays at literal local paths. It does
not hide names or prevent access through hard links, separate mounts, or
explicit file aliases. SSHFS views do not inherit these masks. A mount error
fails the Docker launch instead of silently dropping the requested masks.

Docker and the host administrator remain trusted. Credential storage is
writable because login refreshes must persist. Package-approval wording is
an agent instruction, not a kernel-enforced package-manager policy.

Release packaging uses an explicit source list. It excludes credentials,
runtime data, environments, and caches. Never distribute a used portable
bundle wholesale; its private `data/` can contain tokens and project data.

<a id="discord-bot"></a>

## 📱 Discord Bot

The optional bot is a host service written with the Python standard library.
`bin/cx-discord.py` holds the commands and the service, `cx_discord_net.py` the
gateway and REST client, `cx_discord_bot.py` the channels and cards,
`cx_discord_text.py` the formatting, `cx_discord_files.py` the files, `cx_discord_timer.py` the times of timers and
`cx_conversation.py` the assistants. The
service makes outgoing connections only. A private Unix socket in
`data/discord/` accepts `status`, `stop`, `reload`, `idle` and `release` from the same
user. The token stays in the memory of the service and is never passed on.

**Supervisor.** `bin/cx_supervisor.py` is a separate host process, so that it works without
the bot. It reads the saved states through `cx workflows list` and acts only through `cx`
commands, with the policy that the owner saved. The bot takes `notice` and `decide` on its
socket, posts each notice once and returns the ID of the message as the receipt.

**Workflow cards.** The bot keeps one card per workflow and edits it in place. It makes a
card for a workflow that it sees at work or that needs the owner. For each project it also
saves the time of its last successful look. A workflow that has started after that time and
is completed or failed gets its card and one message, although no look has seen it at work,
for example because the bot was off. If these are more than five at once, they only get
their cards, without messages. This ends three days after the last change of the
workflow. Everything else that has ended without a card is old and stays silent: also if
another store answers for the folder, and after a cleanup or a deletion, which change the
time of the last change but not of the start. The bot saves each card before the next one.

**Timers.** `/timer` stores a text and a time under the conversation ID in the bot's
private state. A due timer enters the same queue as a message of the owner, so it has no
rights of its own. Only the owner can create one, and an assistant cannot. The bot checks
first whether the conversation is free. It never queues a second run, asks for a takeover
or ends a terminal. A run that still waits when the bot stops is dropped.

**History changes.** The history helpers replace a private marker in the
affected assistant’s shared history. The bot checks the markers and deletion
receipts in its existing polling loop. A change triggers a full listing.
Without a receipt, cleanup requires a verified archive or two successful
listings with separate exact absence checks. The `idle` request lets the
deletion planner check for work and, after consent, close an idle driver.
The planner still acquires the conversation lock before deleting history.

**Input.** The bot drops every event that does not come from the configured user in
the configured server. It saves each message with its ID in `state.json` before it
handles it. A message is `queued`, `held` until the owner confirms it, or `sent`.
It becomes `sent` before the assistant gets it. After a restart, queued messages
run in order, and sent ones are reported as unknown and never repeated. Input waits
until the recovery of a previous run is done. Messages that are older than 15
minutes need a confirmation. A replayed event has no effect.

**Output.** Replies and questions are retried in order until Discord has them. Posts
carry a nonce that Discord enforces for a few minutes. After a longer outage the bot
looks into the channel before it posts again. Creating a channel or a thread has no
nonce, so the bot looks for the result after a lost reply. Known secret values and
token-shaped text are replaced before each post.

**Sharing an open Codex terminal.** When Discord is configured and `join` is
enabled (the default), `cx-agent` can run `cx_codex_open.py` for an interactive
session. It starts Codex app-server inside the container. The server receives
configuration and feature overrides including SSH settings. Added directories
extend its configured writable roots. The terminal connects with `--remote`.
Incompatible arguments such as `--profile` and server startup failures keep
the ordinary launch path.

All sockets are private Unix sockets under the container's temporary directory.
A relay tracks terminal starts, resumes, forks and unsubscribes. It ignores
background title generation and suspends joining during side conversations.
Remote resume and fork cannot take CLI permission flags. The relay forwards
explicit terminal choices unchanged, including named permission profiles.
When a start, resume or fork specifies no permissions, the relay supplies the
launch settings with any later choices accepted on the main display. Before
forwarding a reply, it checks the approval policy and the active sandbox
or named profile, even when the terminal changed only one. Unreadable requests
and mismatched permissions close the connection. Other frames pass through unchanged.

For `cx-workflow --parent-current`, the relay exposes a private socket named
for the displayed conversation. Switching away closes that socket and its
connections. The receiver checks the exact active origin and binds the socket
identity as it does for an explicit local target.

Switching conversations also disconnects Discord. The host uses the launcher
PID and start time to address the container through Docker.
`cx_open_session.py` verifies a unique display, project
and account, then resumes by ID with turns excluded and no policy overrides.
The relay rechecks the display before forwarding requests. The bot starts or
steers a turn and recognizes its own prompts by client ID. It never answers
unsupported or secret requests. Resolved requests close the matching cards.

The terminal owns its lock, container and resources. The bot closes only its
pipe, leaves delivery receipts for history comparison and never replays an
uncertain send. With no verified match, the usual takeover checks apply.

**Sharing an open Claude Code terminal.** The same launch note, unique
display check and Discord controls apply. The launcher mounts one private
`/cx-questions` plugin for this terminal. With joining enabled, SessionStart
establishes a new display generation and SessionEnd invalidates it. No
successful startup hook means no join. The plugin keeps bounded events and
outstanding permissions in a private file. A short lease limits event collection
to the attached bot. A PermissionRequest hook waits outside the file lock.
The next tool or turn event from that assistant closes a request answered on
the computer. A Discord decision addresses a single open request.

Hooks carry prompts, steps and the final reply. What Claude writes between two
steps is only in the native conversation file, and only after the next step has
begun. While a turn runs, the joined bot reads new lines of that file twice a
second with the reader described under [computer activity](#computer-activity).
It posts entries with the stop reason `tool_use` and keeps their IDs as receipts.
The final reply still comes from the Stop hook. Each hook event has a time, so
words of a later turn never appear before the end of an earlier one. A slow disk
delays these words, and a file that cannot be read costs them. Neither ends the
connection. A new question waits 0.4 seconds, so that the words that explain it
come first. When the bot joins in the middle of a turn, it adds what the channel
misses of this turn.

Only the host can write a delivery request. The PTY supervisor waits for a
second without a key. Text that was typed in the last ten seconds must also be on
the screen, without a change for a second. The supervisor checks the
display generation and composer, claims the request once and holds keyboard
input through draft stashing, bracketed pastes and Enter. It rechecks the
display between stages. If a redraw, state read or lock is late, the supervisor
repeats only the checks. All stages share a ten-second limit from the first
keystroke. The bot allows five more seconds for confirmation. Each image gets a private temporary file in the plugin
mount. UserPromptSubmit identifies the submission, and the bot removes the
files on receipt or disconnect. A missing confirmation never triggers replay.
Stop addresses the active turn by ID and sends Escape. The launcher removes
the plugin directory on exit.

**Background work and usage.** Each driver reports the running tasks, the size of the
context and the limits of the account. The bot shows them in one note, which it posts,
edits or deletes, never repeats. Its message ID is in the channel state, and so are the IDs
of old notes and moved status messages until Discord has deleted them. After a restart the bot deletes the note,
because nobody knows whether it is still true. A note that Discord refuses never holds up
the conversation. The bot tries again later.

| Source | Background work | Context | Limits |
|---|---|---|---|
| Claude, phone-only | `background_tasks_changed` | `usage` of the last message, `modelUsage` | `rate_limit_event`, `get_usage` |
| Claude, joined | `background_tasks` and `session_crons` of the Stop hook | `usage` in the conversation file, `context_window` of the hook | `get_usage` |
| Codex, both | `thread/backgroundTerminals/list`, child threads | `thread/tokenUsage/updated` | `account/rateLimits/read` and `updated` |

The hooks keep the tasks of the last Stop event in their private file, so a bot that joins
later knows them, too. A bot that only follows the terminal shows them in its status message.
For the limits of a joined Claude session, the bot sends the control
request `get_usage` to a second Claude process in the same container. That process loads no
conversation, settings, hooks or MCP servers, calls no model and ends right away. Like
every start of Claude Code, it can update `.claude.json` in the account's profile. Codex
updates leave out what did not change, so the bot merges them. The bot asks at most every
five minutes per account. Local workflows come from the same check as before a switch between
devices. While something runs, the bot asks again every 20 seconds.

**Phone-only conversations.** An open conversation runs in one container that the normal
launcher starts, with the same mounts, account, limits and permissions as in a
terminal. Claude runs with stream-json, Codex with its app server. The container
stays for 10 minutes after the last use. Background work and open questions keep
it longer.

**Ownership.** `data/conversations/AGENT-ID.json` holds a kernel lock and records
project and account. Terminals share the lock, and the bot needs it alone. The
launcher of the bot's container holds it too, so it outlives a killed bot. A
terminal asks the bot to release the conversation after a reply finishes.

The launcher also notes each terminal session with its time, project and
conversation ID in `launch-PID-TIME.json`. A new conversation has no ID yet when
its terminal starts. The bot assigns it to a project if all sessions that ran then
agree. A terminal without an ID may have any conversation of its project open. The
bot treats a conversation as possibly open if it changed while that terminal ran
and the last change did not come from Discord. `Take over` ends only terminals that
surely have the conversation, or the only possible one. These notes are optional: if
CX cannot write them, sessions work as before.

**Workflow conversations.** Before matching terminal launches, Discord joins
exact CLI and conversation IDs from private workflow projections, state and
ownership records. It excludes the starting user session and parent delivery
target from the participant list. After cleanup, the original working
directory can still identify a workflow worktree by its UUID under the
default or configured workflow root.
The bot checks the Codex rollout header or the first Claude record with a
working directory within 50 lines, with a 4 MiB limit per file. For Codex,
the session UUID precedes any optional rollout UUID suffix. The history helper
reads the header of compressed rollouts with the same limit and reports where
conversations without a terminal began. A conversation with two such files has
no evidence. The helper remembers what it has read in `cx-compressed-starts.json` in the
Codex history, by name, size and time of each file. The directory counts
only for a conversation that started without a terminal, as workers do
(`codex exec` with its agents, or `claude --print`), and only while the
workflow runs or after its records are gone. A finished workflow has recorded
all its participants, so a user who works in its worktree keeps an ordinary
conversation. Launch source and entrypoint alone leave the conversation
ordinary. Discord requests one
history listing and uses the same title and creation time lookup as the
terminal menu. For Claude, that lookup scans the full transcript so it can
find the first timestamp and the latest explicit title even when the index
is missing or stale. The read limits above apply only to workflow recognition.

The launcher resolves each added project’s environment store. Only a path
store identifies a workspace on its own. Named, adopted and Git origin stores
can serve several projects, including unadded ones. For those stores the
starting user conversation must identify one of the added projects using
that store. The bot assigns ordinary conversations from launch records before
checking the starter, regardless of listing order. An existing participant
assignment must agree with the resolved project and cannot grant access on
its own. The visibility
setting in the bot’s state affects only display. Workflow conversations never count
toward a provisional Codex handoff. The bot checks ownership again on menu
actions, and the native history helper retains its mutation checks.

<a id="computer-activity"></a>

**Computer activity.** Every five seconds the host checks open conversation
channels in allowed projects. It checks the project against the conversation
record and excludes workflow-owned IDs. Per-channel locks serialize delivery
with catch-up and takeover. The reader runs off the event loop, opens a unique
native JSONL file without following links, and checks the Claude session ID or
Codex rollout header. An unchanged file needs only a metadata check. The first
read checks the Codex header where applicable and searches backward in 4 MiB
windows past tool output until it finds spoken messages. For Codex it also
checks back to the last user message or turn boundary for unanswered questions
that may precede newer commentary. Later reads start at
the last complete line and process appends in order, skipping records over
4 MiB in bounded chunks. This path starts no container and writes no history.

The reader accepts finished Claude messages and Codex `item_completed` events
for `UserMessage` and `AgentMessage`. It ignores raw model messages, partial
lines, deltas and tool output. Claude Code saves some words between two steps as
a thinking block with the display `updates` and shows them in the terminal. The
reader, the saved history and phone-only use treat these as text. They ignore
thinking with any other display. Codex acknowledges `request_user_input_async`
before the answer. The reader matches the question to its agent message by
call ID and waits for a user message or turn boundary to mark it resolved.
The bot updates the activity time at most once a minute per channel.
It redacts text before queuing it and sends no
answer controls. Only a newly recorded open question can notify. Before
retrying an alert the bot checks for a recorded answer or a closed session.
If a Codex alert never arrived and the question has since closed, the completed
agent message appears silently in its place.
The private channel state keeps the activity post ID, file position, message and question
identities and outstanding posts with their Discord nonces. Earlier pages use
the first displayed record as an anchor, even across a terminal resume.
For a burst of new messages, paging stops at the previous read position.
Live **Load earlier** requests use the same channel lock and delivery queue.
The bot keeps up to 1,000 message receipts per active conversation, including
those pages, to skip copies when checking saved history.
A full page of mirrored messages can still have deferred records before it,
so saved history remains accessible through **Load earlier**. On exit or
takeover, saved history fills gaps using message IDs and, for generated Codex
IDs or Claude hooks without IDs, one matching text fingerprint per delivered message.
A receipt from a hook takes the ID of the first saved row with the same text, so
following after a joined session does not repeat it. This applies only to rows
from before the session was left. Following pauses while posts of that session
are still on their way. When a saved page
has earlier history, the bot matches live receipts in file order. It keeps
skipped receipts for **Load earlier** so an older copy cannot hide a repeated
prompt at the end of the page. When comparing
two saved Codex pages, the fingerprint must also match the turn time so a
later repetition of the same prompt remains visible. When a channel opens
during a terminal session, the bot queues the header, status and history together
before posting. On exit or takeover it compares the last 20 saved messages
with the opening receipts, including deferred Claude messages and Codex turns
that began before the channel opened. For a launch without a conversation ID,
the bot checks that the native history file changed during the launch and
after any Discord work.
The channel can open after that change.

**Handoffs.** For an exact host-selected conversation, `bin/cx_handoff.py`
stages a private launch record under `data/conversations/`. The launcher
publishes it under the lock. The agent, ID, account, project, launcher PID,
supervisor start time and generation distinguish a live terminal from unrelated
or stale launches. A new Codex launch has a private provisional UUID. The bot
checks the full history list before filtering the menu. It requires one matching
launch and one conversation created in that launch interval, with the same
account and project. A host-only exclusive claim binds that launch once.
A terminal that exits before discovery leaves its provisional record for
matching against the completed launch interval. The bot removes the live
bridge reference and asks before continuing without a recorded connection.
For a live takeover, the foreground child PID must still match. A matching
park request keeps the supervisor in its event loop after the assistant exits.
The bot must acquire the exclusive lock before launch. Enter on PHONE and
the continuation command use the same release decision. Active replies,
queued input, delivery to the assistant and unfinished switches block
release. Held requests keep their decision cards. The bot can finish posting
replies in order and editing cards after release. An open question can
follow the conversation. The bot checks again after copying eligible
`/tmp` files and querying Codex background terminals. It serializes the final
check and shutdown decision with native events so a wake-up that starts
a reply first retains ownership. Background work still prevents idle close
and expiry.

Container-local commands, watches and agents end. The bot sends one silent
channel message with the ended tasks or a count, and leaves the same details
and any open question in the conversation record. The launcher reads them
under the lock for the assistant's switch notice before replacing that record.
The original supervisor retains its SSH connection, shell and remote commands.
A separate SSH terminal needs its own login. A held message stays pending across a failed
switch. A sent message remains uncertain across interruption.

Only the host selects additional mounts, the token-file path and the existing
bridge directory. No handoff control files are mounted. The bridge's existing
status response can veto reuse but cannot supply new launch paths. Native
history supplies bounded setting values only. CX scans the initial file length
one record at a time so later output cannot hide earlier restrictions. The
Codex app server receives supported named profile settings through the same
configuration allowlist as launch overrides. Missing or ambiguous bindings
cannot transfer SSH. Manual authentication, command serialization, allocation
tracking and unknown outcomes remain the supervisor's responsibility.

`bin/cx_scratch.py` runs inside the source and destination containers. The host
bounds an opaque stream in a private file and mounts it read-only for restore
into fresh noexec tmpfs. Both endpoints enforce 256 MiB of file data and
50,000 regular files. The host bound also accounts for pathname and length
headers. Directory descriptors, no-follow opens and exclusive
creation keep both ends inside the scratch tree. The copy is removed after
handoff or container exit. Later launches prune abandoned copies. Snapshot
failure is reported and does not authorize replay. At a limit the program exits
with its own status and sends the reason and up to three folder totals as JSON
on stderr, apart from the archive. The totals follow the copy's rules for files
and links. Measuring stops 80 seconds after the start, within the host's 90,
and then reports no totals. The host treats this data as untrusted. It bounds
and validates it and reports a plain failure if anything is unexpected. It
discards the partial archive in every case.

<a id="background-watch-transport"></a>

## 👀 Background Watch Transport

Assistant launches with host Python and OpenSSH run through
`bin/cx-watch-launch.py`, which mounts a private `/cx-watch-host` socket.
The socket accepts bounded watch requests for aliases resolved by host
OpenSSH. Each request uses a separate batch SSH channel and keeps host
credentials on the host. Local CX sessions can use this transport too.
The launcher closes active watch connections when the container exits.
The SSH bridge's existing watch endpoint remains available for older clients.

<a id="ssh-mcp-adapter-120"></a>

## 🌐 SSH Adapter

Codex starts a container-local Node stdio MCP adapter, which forwards requests
to the same private Unix socket as cx-remote. Dependencies are pinned and
locked, installed only into the Docker image at build time. No host/remote
server or HTTP listener is added. Session overrides register cx_ssh without
writing user configuration; --no-ssh-mcp retains CLI-only operation.

The bridge owns session UUID, command records and duplicate-ID tombstones.
submit starts one command in the existing shell; poll reads a bounded output
ring by absolute byte cursor; cancel sends Ctrl-C once. Legacy streaming exec
continues to work and shares the same busy/manual-focus exclusion. Finished
records are capped at 32, output at 1 MiB per command, chunks at 64 KiB.
Disconnect reports unknown outcome without inventing an exit code or retrying.
MCP disconnect does not terminate work. Manual SSH output is excluded from
recorded results. Records disappear when the bridge exits.

<a id="interactive-compute-sessions-121"></a>

## 📅 Interactive Compute Sessions

An explicitly requested cpu/gpu invocation creates a random rendezvous file in
the SSH alias's configured shared directory (`interactive/`) before starting
the existing shell function. An unconfigured alias fails before sending a
command. The host-side setup helper
uses OpenSSH to install the managed Bash hook, append an idempotent startup
source line, and register remote roots under `~/.config/cx/slurm-roots`.
Its host-side JSON registry maps exact SSH aliases to roots using an atomic,
locked update. The compute hook reads all registered roots because accounts
may share a home directory across multiple clusters. No credentials are copied.
A per-alias optional regular expression with one numeric capture group augments
the built-in Slurm job-ID patterns; a captured ID still must match the random
token emitted by the compute-shell hook. Once confirmed, the job ID is locked
for that interactive session so later command output cannot change its target.
A compute-shell Bash startup hook emits the token and SLURM_JOB_ID.
The bridge requires both that token and the job ID observed in the allocator
output before enabling command input. A printable nonce-framed protocol is used
inside the nested shell because GNU screen consumes C0 control characters.
Nested command IDs retain bounded output and exit status independently of the
parent allocation; only one nested command runs at a time. Manual focus gates
input, and shell disappearance or disconnect yields unknown outcomes. The
outer function removes its rendezvous file on normal return; interrupted or
disconnected sessions can leave stale files requiring manual cleanup.


<a id="named-session-menu"></a>

## 💬 Session Menu

Managed interactive local sessions run under a host PTY supervisor; local mode
reuses the saved-screen/input classes but never starts SSH. SSH mode keeps the
existing bridge, remote shell and command records. `SessionMenu` adds a third
isolated pane and asynchronously invokes a history-only Docker helper, so remote
framing and MCP polling continue while lists/actions load. The menu consumes its
own keys, replies and paste and restores the prior pane without submitting input.

Names are native explicit titles plus per-CLI/UUID CX sidecars with explicit-name
precedence. Backend operations require exact CLI/UUID pairs. Deletion reuses the
native Codex/reference checks and Claude deletion implementation, with conservative
managed Claude writer leases and a deletion gate. No global active-selection file
exists. Enter preserves the current PTY/process in the menu's live-session map
and immediately restores an existing assistant or starts native resume after a
fresh remote-ownership check. The event loop drains all background PTYs, renders
output to their own panes, resizes them and reaps their exits. Switching never
kills an assistant or submits prompt input. Unknown native IDs use temporary
live-only rows, never inferred history identities. Claude writer leases remain
until the associated process exits. Menu deletion refuses saved running rows.
The original task is discarded on new resume, while project/additional mounts
and freshly generated SSH instructions are kept. Restored PTYs retain their
existing launch context. CX exit cleans up every owned assistant, while failure
to start a selected resume leaves saved processes and remote state available.


`bin/cx_help.py` owns a read-only saved-screen shortcut overlay. Terminal and
Sessions prefix paths open it independently of remote readiness and modal
state; its input and paste handling never forward keys to a native PTY. Esc
restores the underlying view and modes. Async native exits may change the
underlying view, so help reattaches to the new owner rather than a dead PTY.
All CX headers reserve the help hint; notices and history offsets use a
physical footer without modifying the native saved screen.


SSH MCP startup is validated separately from transport readiness. The host
read-only mounts `container/cx-mcp-check.mjs` into an isolated container under
the assistant UID/GID, with no credential/profile or bridge mounts and no
network. The built-in-only probe reads the installed server, initializes MCP
and lists tools; it never submits a command or invokes a status tool in normal
preflight. Five-second/1-MiB output limits and 8-KiB stderr capture bound failures.
The Docker build normalizes MCP code/dependency readability and directory
traversal under root ownership without granting session-user writes. No
credential or bridge-socket permissions are broadened.


<a id="issue-workflow-runtime"></a>

## 🤖 Issue Workflow Runtime

The batch dispatcher holds a kernel file lock on the batch directory's
consumer lock file. It owns the plan and launch reservations. Each child
retains its workflow state and consumer lease. The deterministic scheduler
uses the saved order, dependency and overlap edges, host load and measured
usage to admit work up to the configured cap. Confirmed merges wake
running siblings to refresh their bases and invalidate stale evidence. Batch coordinators persist exact-head requests. The scheduler
serializes eligible requests in arrival order and holds a repository-scoped
`flock` in the workflow home while rechecking evidence and submitting the
merge. A durable owner record points to the last child's write intent so
pending asynchronous merges remain exclusive after process death.

`container/cx-workflow` owns private accepted briefs, isolated worktrees, a per-task ownership record, a single-consumer lease, native coordinator resume and fresh independent implementation conversations. Durable watcher spools feed bounded serialized actions without model polling. The GitHub backend binds coordinator merge authority to exact head, revision, full feedback/check generation and repository rules; remote writes have durable no-replay intents. Shared native credentials and shell access are inherited; roles are orchestration restrictions, not credential isolation. See [workflow controls and recovery](WORKFLOWS.md).

Two runtime responsibilities sit outside native sandboxes. After a proven
implementation (a default implementer's successful, uninterrupted result or a
native worker's verified proof), the runtime commits what a writer left
uncommitted: owned paths only in a batch, staged as raw bytes, with hooks and
fsmonitor disabled and the repository's configured identity. The result record
or batch proofs are saved before the commit so that ordinary recovery can retry
a refused commit. Crash recovery stops only a
workflow's own leftovers: processes carrying its marker, or related to the
recorded launcher by ancestry, process group or session. Each is re-verified
before it is signalled. Abandonment requires proof that the whole native
generation is gone. See [the workflow guide](WORKFLOWS.md).

<a id="workflow-session-ownership-and-host-handoff"></a>

## 🤖 Workflow Ownership and Host Handoff

The opt-in Codex native worker backend resumes the issue coordinator for an
implementation dispatch turn. A workflow/action-specific PreToolUse declaration
uses native invocation-only trust with explicit brief authorization; effective
trust entries and native depth/concurrency limits are verified before launch.
Its authenticated descendant callback consumes a separate fsynced spawn intent,
without writing the consumer's state. The intent binds the exact arguments, or,
for a message the OpenAI service returns encrypted, the exact remaining arguments
and the ciphertext digest; CX cannot read that plaintext. Refusals are recorded as
bounded check names, without tool input. A global history startup guard covers
creation until the actual child UUID is claimed. Read-only native lineage and
completed-turn headers bind completion beyond the saved coordinator boundary;
child transcripts are not used. Checks and separate review remain in the original
runtime. Unknown consumed spawns keep ownership and block automatic recovery.
See [the preview contract](WORKFLOWS.md#codex-native-worker-preview).

The Claude 2.1.358 backend uses the same coordinator and finite native CLI action.
Its native JSON control protocol supplies effective settings and the live hook
listing, including policy and failure-blocking support, before the program sends
its prompt. Each exact root Agent tool use triggers another audit; the native
callback waits for that generation/tool-specific private receipt before consuming
the one immutable spawn intent. Other Agent-matching handlers refuse rather than
race argument rewrites; unrelated native hooks and policy remain intact. Callbacks
publish separate atomic SessionStart/SubagentStart/SubagentStop records, leaving
the consumer as the only workflow state writer. Native Stop observation alone
cannot establish completion: the matching foreground Agent result and successful
parent CLI action are required. No child transcript is loaded or child UUID
invented. Unknown consumed intent blocks recovery without replay. Custom agent
definitions and Skill activation remain unsupported. See
[the Claude subset](WORKFLOWS.md#claude-native-worker-preview).

Optional Codex parent delivery uses an explicit owned local Unix endpoint and
exact parent UUID, separate from native participant ownership. A bounded read-only
observer uses paginated turn/item metadata; only native `codex queue` sends a
1000-byte notice. Durable send intent precedes dispatch, and exact full-body first
user input in a distinct completed turn establishes receipt. Unknown sends never
replay. Selected context and alias/canonical socket metadata bind the target.
A registration follows owner-authorized brief revisions, because a notice never
grants authority. Neither a replacement history server nor newest-session
discovery is allowed.
The authoritative parent notice ledger is separate from bounded UI history/read
state and the active workflow JSON. The program receiver waits without model
polling/default expiry, but remains tied to its own CX process/container lifetime.
Optional current-owner setup derives only the exact native caller UUID and selected
home's existing default-daemon record/alias. Linux birth/boot/namespace, UID,
selected package/executable, protected socket and Python stdlib peer checks precede
RPC; stored bindings are rechecked without re-resolving a later caller. No native
settings/package initialization or bootstrap occurs in production probes. Automatic
app discovery and cross-container socket mapping remain outside
this slice. See [parent setup and recovery](WORKFLOWS.md#explicit-codex-parent-delivery).

An optional finite Claude owner launch adds a temporary hooks-only overlay and
private Python Unix broker. Kernel incoming peer credentials and nearest native
ancestry bind callbacks to the selected native process/profile generation;
clients authenticate the broker peer and socket identity. Native SessionStart
provides the session UUID. The existing parent controls and notice ledger retain
one durable attempt; exact Submit/Stop callbacks produce tagged submission or
response observations, separate from Codex receipts. Expiry, missing callbacks
and uncertain effects retain pending notices. Native same-process application
code remains trusted; this mechanism is not a security sandbox or a claim of
post-all-hooks final idle. See [the finite Claude contract](WORKFLOWS.md#managed-claude-owner-delivery).

The host launcher derives a workspace projection context from the selected data
root and canonical workspace environment store. Assistants receive only that
workspace's private `/cx-workflows` registry. Version 1 projections allow bounded
task titles, role/status membership with exact native UUIDs and bounded summaries;
brief bodies, transcripts and credentials stay outside this display registry.
Both local and SSH supervisors read the same host registry without model calls.
History utilities retain their network-disabled, credential-free mounts.

Native history stores contain authoritative `cx-workflow-owned` records. A shared
mutation gate serializes ownership publication with archive/delete operations.
Codex native initialization publishes a conservative starting guard before spawn,
then replaces it with the authoritative `thread.started` identity; Claude can
preassign a supported explicit session UUID. Starting and uncertain records block
mutation until reconciled. Opening a conversation during a start is allowed only if its
native file proves that it began outside of this workflow's worktree, where every worker
starts. Waiting and paused contexts retain ownership. Display
projections cannot authorize mutation or establish liveness.

Claude subagent membership uses a separate `kind: "claude-subagent"` record with
`id: null`, a bounded native `nativeId`, `parentSession` coordinator UUID,
`parentToolUseId` and implementation `actionId`. The consumer-side membership
helper requires that existing coordinator and active action, rejects rebinding
either the native identity or the tool invocation, and preserves an observed
member's status on repeated observations. Callers still have to authenticate
native events and establish completion; membership alone proves neither. The
display writer and host reader validate the parent association and allowlist
these fields without native payloads. Sessions shows the agent and parent in
workflow details; only actual conversation UUIDs enter ordinary history groups,
resume and archive/delete operations. Even a UUID-shaped agent ID remains typed
display metadata. Parent history ownership covers its subagent artifacts. This
registry is used by the guarded foreground Claude dispatcher.

A narrow launcher-owned Unix socket accepts only an already-persisted authorized
ready workflow UUID. The host resolves it within the mapped store and starts an
independent workflow container using the original launcher-built mounts, selected
profile, resource limits and environment. Agents receive no Docker socket. A
private registry binds controls to a random instance label and exact container;
status does not create a consumer. The service retains its PID namespace after a
consumer stops, allowing explicit recovery without interpreting another
container's PIDs. Explicit reconciled recovery can restart the same stopped service container;
its new boot stays idle and invalidates former PID identities before recovery.
Missing service containers require inspection, rather than automatic replacement. The service never deletes worktrees as cancellation cleanup.

Workflow containers enter through the selected-profile adapter service mode.
Provider API keys are cleared from the orchestrator environment. Each native
action enters the adapter again, loading only its selected native profile's auth;
Claude keys are scoped to that native action. Native workflow mode preserves the
accepted sandbox/permission policy and Codex profile developer instructions.
Claude actions receive managed guidance and serialized SSH/MCP registration
without creating a foreground browser overlay inside the worker's worktree.

Codex workflow actions reconstruct the managed `cx_ssh` MCP registration from
the inherited bridge socket and opt-out flag. Before adding that fixed config,
the native app-server `config/read` interface checks parsed effective config and
layers for reserved-name collisions. This makes no model or remote MCP call and
does not rewrite config. Unsupported config inspection fails with an explicit
rebuild/opt-out diagnostic. Native profile developer instructions remain in place;
bounded SSH execution and unknown-outcome guidance enters the focused workflow
prompt through the launcher environment.

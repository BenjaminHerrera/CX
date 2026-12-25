# Command and Configuration Reference

[Handbook home](README.md) · [Getting Started](GETTING-STARTED.md) · [Sessions](SESSIONS.md) · [SSH walkthrough](SSH.md)

Use the handbook for task-oriented walkthroughs. This page retains the full
command, configuration and remote-tool reference.

Examples below use an installed `cx`. For portable use, replace it with the
absolute path to the bundle's `cx` file. Paths containing spaces are supported;
quote them. Paths used in Docker mounts cannot contain commas.

## Accounts and CLI Selection

Create a fresh account with `cx accounts add --agent codex --account personal
--auth subscription`, then explicitly log in with `cx --agent codex --account
personal --login`. Use `--agent claude` for Claude Code. Interactive launches
show a CLI/account picker; scripts require a complete pair or a saved
`cx accounts default --agent codex --account personal` selection. Native
`--profile` is unchanged and wrapper parsing stops at `--`.

Remove a local profile with `cx accounts remove NAME`. If both CLIs have that
name, add `--agent codex` or `--agent claude`. Close its sessions first. Shared
history is preserved; see [account removal](ACCOUNTS.md#remove-an-account).

Delete a shared conversation with `cx sessions remove SESSION_ID`, optionally
adding `--agent codex` or `--agent claude` to disambiguate. Use a full UUID and
stop sessions for that CLI first. This permanently removes the conversation
from all accounts sharing its history; see [session removal](ACCOUNTS.md#remove-a-session).

[Accounts and shared history](ACCOUNTS.md) describes API-key authentication,
private mounts, native resume, Claude project settings/MCP, and migration.
To copy existing native conversations, preview with
`node scripts/import-sessions.mjs --dry-run`, then run without `--dry-run`.
See [native session import](ACCOUNTS.md#import-existing-native-sessions) for
Node requirements, portable paths, conflict handling and SQLite limitations.
Existing native homes are untouched. Explicit `CX_CODEX_HOME` retains legacy
Codex operation outside managed history sharing. Rebuild the image after upgrade.

## Named Session Menu

Press **Ctrl-] s** while CX owns an interactive local or SSH terminal, or launch
`cx sessions select /path/to/project`. Bare managed `resume` / `--resume` also
opens Sessions. The menu has its own saved screen and a blue header; SSH keeps
its green header. Python 3.11+ is required on the host for interactive managed
sessions. Legacy `CX_CODEX_HOME` keeps native behavior and has no CX session menu.

Every CX banner offers `Ctrl-] ?: Help Menu`, including compact Sessions and
all its modal/error states. Headers use `VIEW[/account]  --  Ctrl-] ?: Help Menu`:
for example `CODEX/personal`, `CLAUDE/work`, `SSH` or `Sessions` before the
separator. No other shortcut hints appear in the header. Press Ctrl-], release
it, then ?; Esc restores the previous view, draft, scroll position, focus and
Sessions editing/filter state. Arrow/Page keys or the wheel scroll the help.
Repeated requests keep one overlay; bare ? and pasted text do not open help.
Help identifies unavailable controls and works without input/reconnection or
interruption during authentication, disconnection or active remote commands.
Notices/history offsets appear separately in the terminal footer or view body.
Native CLI headers remain controlled by the CLI.

Normal managed interactive startup opens Sessions, including local launches
with ordinary model options. Empty history starts a new conversation, and
archived-only history opens Archived. Native prompts, exec/print/non-TTY runs,
full resume IDs, `--last`, authentication, and utility commands keep their
explicit behavior. After a normally routed assistant exits, Sessions returns.
See [Archive and Retrieve](SESSIONS.md#archive-and-retrieve) for lifecycle and
CLI-specific archive semantics.

The layout follows Codex's resume picker: a title, search field, filter controls,
compact session records sorted by name, relative update times and a position
indicator. CLI/update metadata is right-aligned separately from the name; narrow
terminals stack metadata on the following line. The
selected row has a cyan `›` cursor; `*` marks the active conversation separately.
Press `/` to search names, projects, CLIs or IDs. While searching, letters edit
the query; Enter resumes, Esc finishes editing and Ctrl-U clears it. Use Tab to
focus CLI, Status, Sort or Workflows and Left/Right to change values. Active
(non-archived) sessions are shown initially. Ctrl-O toggles comfortable/dense rows.
Internal Codex subagent/reviewer threads are hidden by source metadata, not by
name. F2 explicitly shows/hides them; no histories are deleted by filtering.

Use Up/Down, Page Up/Down or the mouse wheel to move the highlighted row.
The `*` marker identifies a known active session; the cursor does not activate it.
Press Enter to restore/resume, `n` to start fresh, `a` to archive, `u` to restore only, and `r` to rename (Ctrl-U clears, Enter saves, Esc cancels),
`d` or Delete to confirm removal (`y` confirms, `n`/Esc cancels), `f` to refresh,
and Esc/`q` to return. Duplicate names remain separate CLI/UUID rows.

Enter immediately switches when allowed. The previous assistant remains alive
as a saved background session; choosing its `[running]` row restores the same
process, screen and unsent draft. No exit command or prompt text is injected,
and initial tasks are never replayed. Background work may continue; keyboard
input goes only to the selected assistant. When switching CLIs, choose a
configured account. Native credentials and ownership checks still apply.

Switching is gated during authentication, manual SSH focus and unfinished remote
commands, with a visible explanation. Return to assistant focus with Ctrl-] c.
An idle ready allocation can survive a switch: SSH, cwd, bridge IDs, mounts and
allocation remain intact. Remote ownership is checked again at handoff. All
assistants use the same serialized bridge; unknown commands are never replayed.
A restored process retains its context; a new resume gets fresh guidance.

Esc/q returns to the previous assistant, including after a failed resume.
Ctrl-] q explicitly exits CX and stops all its saved assistants. Saved processes
are local to this CX invocation. Unknown native IDs get temporary live menu
rows, never guessed history IDs; return through those rows instead of opening
the same conversation again. See [Sessions](SESSIONS.md) for lifecycle details.

The shortcut is not installed for exec/print or redirected commands and is not
interpreted inside bracketed paste. Menu input never goes to the previous PTY.
Cancel restores that PTY's saved screen, scroll position, draft, colors and modes.
Shift-drag selects text; the existing Ctrl-] m wheel/selection toggle remains.
Real Windows Terminal/WSL and live SSH switching still need manual validation.

See [session names and safety](ACCOUNTS.md#session-names-and-menu-safety) for
persistence, native discovery and deletion gates.

## Start a session

```bash
cx /path/to/project
cd /path/to/project
cx .
cx --agent codex --account personal . exec "Explain the test failures"
printf '%s\n' 'Summarize this repository' | cx --agent codex --account personal . exec -
```

The optional first directory selects the local project. cx handles its own
commands, `--add-dir`, `--add-file`, and SSH options; other arguments pass to
the selected CLI. Use an explicit project directory if a native argument could also name
an existing directory. Paths in prompts and other Codex arguments are not
translated automatically: use the appropriate `/workspace/main`,
`/workspace/cx-external`, or `/workspace/remote` container path.

Docker gets a terminal only when stdin and stdout are terminals. Redirected
`exec` commands work without `-t`. The container's exit status is returned to
your shell. Container files outside the mounts and persistent environment store
are discarded when the process exits.

## Workspace directory layout

Both CLI sessions and `cx --shell` start at `/workspace`:

```text
/workspace/
├── main/          # the local directory selected by cx
├── cx-external/   # extra local directories and files
└── remote/        # optional SSHFS view from --ssh-mount
```

For `cx ~/projects/app`, the contents of `~/projects/app` appear directly
inside `/workspace/main`. These are container mount locations; cx does not
create these three folders inside your local project. `ls -al` at startup
shows all three. `cx-external` and `remote` remain empty when unused.

Use `cd main` for local project commands, `cd cx-external/NAME` for an added
directory, or `cd remote` to browse a mounted SSH project. The `/workspace`
parent and unused placeholders are read-only; create project files in the
mounted directories. Remote command execution continues to use server paths.
For Codex, `cx ... exec` automatically adds `--skip-git-repo-check`, because the browser
parent is above the selected project repository.

After upgrading, rebuild the image to create this layout. Update scripts that
previously used `/workspace/FILE`, `/cx-external/NAME`, or `/remote/FILE` to
`/workspace/main/FILE`, `/workspace/cx-external/NAME`, or
`/workspace/remote/FILE`, respectively. Host paths and CLI directory arguments
are unchanged.

## Extra directories

```bash
cx /projects/app --add-dir ../shared --add-dir /datasets/current
cd /projects/app
cx --shell --add-dir ../shared
```

Relative paths resolve from the primary workspace. A subdirectory of that
workspace stays at `/workspace/main/subdirectory`. An external directory
becomes `/workspace/cx-external/BASENAME`; name collisions get `-2`, `-3`, etc.
These mounts are writable and changes affect the host immediately. `--add-dir` cannot expose
`/`, an ancestor of the workspace, or the credential directory and its
ancestors/children.

`cx --shell` uses the current directory as its workspace and accepts
`--add-dir` and `--add-file` options. It starts Bash after environment setup.
`exit` leaves it.
The shell shares project and environment mounts and uses an empty persistent
home without managed account credentials. Explicit legacy mode keeps its home
mount. It does not run an assistant or load assistant instructions.

## Add individual files

Use repeatable `--add-file FILE` options to share existing regular local files
read/write without exposing the rest of their parent directory:

```bash
cx ~/projects/app --add-file ~/notes.md --add-file ../settings.json
cx ~/projects/app --add-file=/path/to/report.txt
cd ~/projects/app
cx --shell --add-file ~/notes.md
```

Relative paths resolve from the selected local project, just like `--add-dir`.
Files outside the project appear at `/workspace/cx-external/FILENAME`, with
spaces and other unsupported filename characters replaced by underscores.
File and directory name collisions share the same `-2`, `-3`, etc. suffixes.
Repeated references to the same canonical file are mounted once. Symbolic
links resolve to their target file, including its target filename. Files
already inside the project remain at `/workspace/main/...`; their existing
`.codexignore` masks are retained.

The source must already exist and be a readable, writable regular file.
Create a new file on the host first if necessary. Missing files, directories,
special files, and files in the Codex credential directory (including through
symlinks) are rejected. Docker mount paths cannot contain commas.

Edits affect the host file immediately. Because an individual file is a Docker
bind mount, edit its contents **in place**. Tools that save by renaming a
replacement over the mounted file, or that delete it, can fail with a busy
mountpoint error. If that happens, write the new contents into the existing
file instead. To support ordinary rename-based saves or creating sibling files,
share the containing directory with `--add-dir` instead. Replacing the host
file by rename during a running session can leave the mount attached to the
old file; restart cx to pick up the replacement.

Standalone external file mounts are explicit grants: `.codexignore` overlays
from other directory mounts do not mask these additional file aliases.
`--add-file` always refers to a local host file, including during SSH sessions;
remote files remain accessible through the optional remote mount or
`cx-remote exec`.

## Hide specific project paths

Create a `.codexignore` in the primary or added directory:

```text
# Literal paths relative to this directory
.env
secrets
build/private-report.txt
```

Each existing file is overlaid with an empty read-only bind mount. Each
existing directory is overlaid with an empty read-only tmpfs. The ignore file
itself is also hidden. Filenames remain visible. This is a mount overlay list,
not `.gitignore`: it has no globs, negations, or recursive matching. Blank
lines and lines starting with `#` are ignored; spaces in paths are significant.
Paths containing `..` segments or leading `/` are rejected.

Use direct, ordinary files and directories for these entries. Symbolic links,
hard links, alternate mounts, or a separately added directory can provide
other paths to the same data. Missing entries are not mounted; files created
at those paths during the session will be visible. Prefer keeping secrets
outside shared directories. See [the access model](ARCHITECTURE.md).

## Share package downloads

Sessions and workflow services reuse one owner-only package cache across
projects. The installed default is `~/.local/share/cx/data/cache`. Portable
bundles use `data/cache` inside the bundle. Both follow `CX_DATA_HOME`.
Set `CX_CACHE_HOME` to a dedicated empty host directory to override either
default. CX refuses symlinks, foreign ownership and unmanaged nonempty paths.

Run `cx cache path` on the host to initialize and print the directory.
Stop package operations in all sessions and workflows before running
`cx cache clear`. It deletes cached contents in place and retains the directory
and its management marker. A failed clear may leave some downloads behind.
Use `./cx cache path` and `./cx cache clear` for portable bundles.

All projects sharing a cache can read and modify its contents. Use separate
overrides for projects with different trust requirements. Keep credentials
and private registry URLs with embedded tokens out of the cache. In SSH mode
only local container tools use this mount. CX creates no remote cache.
See the [mount table](ARCHITECTURE.md) for tool settings.

## Choose persistent development environments

Inside `cx --shell` or a Codex session, the helper is named **cx-env**:

```bash
cx-env active
cx-env list
cx-env path
```

On the host, inspect where a project will mount its Micromamba root at
`/cx-env` before starting a session.

```bash
cx env which /path/to/project
CX_ENV_STORE=app cx /path/to/project
```

The host override wins. To share across clones by default, commit a plain
`.cx/env` containing `store = app`. Names follow the environment name rules
below. Unknown keys produce a warning. Otherwise CX honors an explicit
adoption, keeps an existing path store, or shares by Git origin for fresh
paths. Projects without a supported origin fall back to their path.
Only share between trusted checkouts. Each can modify packages, the active
selection and workflow data used by the others.

To switch an existing path store, first finish its workflows. Run one of
these commands on the host, omitting PROJECT for the current directory.

```bash
cx env adopt PROJECT --store app --keep-old
cx env adopt PROJECT --repo --keep-old --use-existing
```

`--keep-old` is required. The old directory stays intact and CX records
the new target for this path. Nothing is moved or merged. A new target
starts empty. If the target already exists, inspect it before opting in
with `--use-existing`. A conflicting override or project file must be
removed first. Use the same store when controlling a workflow later.

The default environment name is `default`; the name can be
selected before an environment exists. Creation is explicit:

```bash
# Inside the container; downloads packages into this workspace's store.
micromamba create -y -n tools -c conda-forge python=3.12
cx-env use tools
cx-env run -- python --version
```

`cx-env use` changes the selection for future container sessions. It cannot
change the parent shell's PATH. `cx-env run -- COMMAND` uses the newly selected
environment in the current session. After restarting cx, its entrypoint adds
the selected environment's `bin` directory to PATH automatically. Codex and
Claude command shells retain this selection across Bash login in sessions,
workflow coordinators and workers. Rebuild the image to install the login hook.

You can temporarily select an environment from the host:

```bash
CX_ENV_NAME=tools cx /path/to/project
```

An explicit override takes priority for that session even if `cx-env use`
changes the saved selection. Names must be 1–64 ASCII letters, digits, `.`,
`_`, or `-`, start with a letter or digit, and must not be `base`.

The container exports `CX_ENV_NAME`, `CX_ENV_PREFIX`, and `CX_ENV_AVAILABLE`.
If the selected environment is absent, it reports `false`; it does not create
an environment automatically. Use named environments for package installation.
System directories are read-only, and `/tmp` in Codex sessions is `noexec`.
Put executable tools in a named environment rather than `/tmp`.

### Shared environments

Sessions and workflow services mount the owner's shared store read-only at
`/cx-env-shared`. Every project can read this store. Keep secrets out of it.
To create or change an environment, first launch a trusted maintenance shell
from your project directory with `CX_ENV_SHARED_WRITE=1 cx --shell`. Inside it, run:

```bash
cx-env shared create tools -c conda-forge python
cx-env shared install tools -c conda-forge pytest
cx-env shared list
cx-env use @shared/tools
```

Exit and launch normally. Use `CX_ENV_NAME=@shared/tools cx /another/project`
to reuse the same prefix. The part after `@shared/` follows the project naming
rules. Both directories are visible to Micromamba. Use `cx-env path @shared/tools`
for the exact prefix when names coincide. Remove it with `cx-env shared remove tools`
in a maintenance shell. Each change affects every dependent project. CX refuses
extra file or directory mounts that overlap the shared store, including its
ancestors. A writable session or workflow service holds an exclusive lock
until it exits, including during direct package-manager use. A second writer
fails immediately. Launch workflows from a normal read-only session since a
service inherits the launch mode and would compete with a writable parent.
Readers can still run and may observe changes in progress.

### Editable installs

Use a virtualenv in the worktree for development dependencies:

```bash
python -m venv .venv
.venv/bin/python -m pip install -e .
```

Keep `.venv/` out of Git. Run `cx-env doctor [NAME]` to inspect the selected
or named environment, including `@shared/tools`. CX also checks after shared
creation and installation and after `cx-env run` install or develop commands.
References into `/workspace`, workflow worktrees or `/cx-env/t` can break when
a checkout disappears. Project environments warn. Shared checks exit nonzero.
The check runs after installation and cannot roll it back. Remove the reported
packages before reuse. For installs outside the helper, run doctor manually.

The included developer instructions ask the agent to explain persistent
package changes and obtain approval unless you explicitly requested those
changes. This is an instruction to the agent, not an enforced package-manager
permission gate. A human running shell commands controls those changes directly.

## Settings

| Variable | Default for installed cx | Meaning |
|---|---|---|
| `CX_IMAGE` | `local/codex-isolated:latest` | Image to build and run |
| `CX_CODEX_VERSION` | `0.178.0` | Codex npm version for builds only |
| `CX_CLAUDE_VERSION` | `2.1.323` | Claude npm version for builds only |
| `CX_DATA_HOME` | `~/.local/share/cx/data` | Managed profiles, shared native history and automation default |
| `CX_GH_TOKEN_FILE` | Unset | Host token file mounted read-only for `gh` in assistant containers. See [GitHub CLI access](ACCOUNTS.md#github-cli-access). |
| `CX_CODEX_HOME` | Unset | Explicit legacy Codex home; bypasses managed accounts/history |
| `CX_ENV_STORE` | Unset | Named store override on the host |
| `CX_ENV_HOME` | `~/.local/share/cx/environments` | Workspace environment stores |
| `CX_ENV_SHARED_HOME` | `CX_ENV_HOME/shared` | Dedicated owner-only directory for shared environments |
| `CX_ENV_SHARED_WRITE` | Unset | Set to `1` at launch to enable shared changes |
| `CX_ENV_NAME` | Saved selection, else `default` | Session environment override |
| `CX_CONFIG_DIR` | Package `config/` | Directory containing system `config.toml` |
| `CX_SLURM_CONFIG` | `$XDG_CONFIG_HOME/cx/slurm-servers.json`, else `~/.config/cx/slurm-servers.json` | Host file holding shared directories keyed by SSH alias |
| `CX_MEMORY` | `8g` | Assistant container memory limit |
| `CX_CPUS` | `4` | Assistant container CPU limit |
| `CX_PIDS` | `1024` | Assistant container process limit |

Portable defaults for `CX_DATA_HOME` and `CX_ENV_HOME` are `data/` and
`data/environments` under the bundle. Explicit variables override these defaults.
Use absolute paths for directory overrides. Shell and login utility containers
retain their original behavior and do not apply the three resource limits.

```bash
CX_MEMORY=4g CX_CPUS=2 cx /path/to/project
CX_CODEX_HOME="$HOME/.codex-cx" cx --login
CX_CODEX_HOME="$HOME/.codex-cx" cx /path/to/project
```

Environment storage may not overlap the primary workspace or credentials.
The workspace may not overlap credentials. Do not put a portable bundle inside
your project or use your entire home directory as the workspace.

Persistent Codex preferences belong in the active credential store's
`config.toml`. For example:

```toml
# ~/.local/share/cx/data/profiles/codex/NAME/home/config.toml
model = "YOUR_MODEL"
```

Replace the placeholder with a model your account supports. For portable use,
edit `data/profiles/codex/NAME/home/config.toml`. The package's separate `config/config.toml` is
mounted at `/etc/codex/config.toml` during Codex workspace runs and provides the
persistent environment instructions. Installed configuration is stored at
`PREFIX/share/cx/config/config.toml` and is preserved across upgrades.

CLI overrides, trusted project configuration, and user configuration can
supersede system defaults. See [official Codex configuration
precedence](https://learn.chatgpt.com/docs/config-file/config-basic). The
original launcher's embedded-mode note for `-c`, `--enable`, `--disable`, and
`--search` is retained; the exact UI behavior depends on the installed Codex
version. Use persistent config for routine preferences.

Host shell variables such as `OPENAI_API_KEY`, proxy variables, and SSH agent
sockets are not forwarded automatically. This launcher provides ChatGPT device
login through `cx --login`; custom providers that need environment variables
require an intentional launcher change. Git can use HTTPS or credentials
available in shared folders; your host `~/.ssh` is not mounted by default.

## Work through SSH

SSH mode requires Python 3.11 or newer and OpenSSH **on the host**, a local
interactive terminal, and a remote Bash shell. Rebuild the cx image after
upgrading to get the `cx-remote` client. No Python packages are required.

```bash
cx . --ssh my-server --remote-dir /remote/path/to/project
```

`my-server` is the same host alias you would give your host's `ssh` command. The
host SSH process uses your existing configuration, keys, agent, ProxyJump,
and known hosts. cx does not copy those credentials into the container or
change your SSH configuration. `--remote-dir` is optional and is a literal
remote path (use an absolute path rather than `~`). Wrapper options precede
any `--` argument separator. Supply each of `--ssh`, `--remote-dir`, and
`--ssh-mount` at most once; `--add-dir` and `--add-file` are repeatable.

Complete password, passphrase, host-key confirmation, MFA and shell startup
prompts in the SSH pane. A normal managed interactive launch opens Sessions
automatically when Bash confirms readiness and setup succeeds. If discovery
finds no eligible conversations, CX starts a new session. A discovery error
stays in the menu. Dismiss the initial menu and press Ctrl-] c to start a fresh
assistant.

If the SSH pane stays visible at a Bash prompt, press Ctrl-] c to hand off
manually. Reconnects and launches with explicit CLI arguments use this path.
Switching between established terminals changes input routing. The bridge
isolates common keyboard/focus/paste modes
and answers display queries from the requesting session's virtual terminal.
Physical terminal reports left over from previous activity are discarded
instead of becoming password or prompt text. On normal completion, commands restore the
remote terminal settings they started with; internal framing is hidden from
normal output. Bracketed paste is passed through without interpreting its
contents as bridge shortcuts.

While the assistant runs:

- **Ctrl-] ?** opens Help Menu; Esc returns to the previous view without submitting input.
- **Ctrl-] r** switches to the remote terminal for authentication or interaction.
- **Ctrl-] c** returns to the assistant once that interaction is complete.
- **Ctrl-] s** opens the named session menu.
- **Ctrl-] b** returns from the renderer's saved history to the live screen.
- **Ctrl-] m** toggles wheel capture; when off, plain dragging selects text.
- **Ctrl-] q** exits the SSH-mode cx session (status 130), including during login.
- **Ctrl-] Ctrl-]** sends a literal Ctrl-] to the selected terminal.
- To interrupt a remote command, switch to SSH and press Ctrl-C. Return only
  after reaching a shell prompt. The command is reported as interrupted;
  its effects may be incomplete.

### Separate screens and session bar

SSH-mode sessions use independent saved terminal screens. The full-width top
row is **green and labeled SSH** or **blue with the selected assistant/account**.
The separate menu screen is labeled **Sessions**. The bar stays visible
when an application clears its screen, uses an alternate buffer, or scrolls.
Brief connection notices appear in this bar instead of over application text.

Ctrl-] r/c restores the selected session's current screen, cursor, and styles.
Output produced while a session is hidden updates only its saved screen; cx
does not replay old raw output over the active application. Background Codex
updates are visible when you return to it. The bar reserves one row, and cx
resizes both application PTYs to the remaining height.

Wheel scrolling is enabled by default. When an application requests mouse
input, wheel events go to that application with coordinates adjusted for the
bar. Otherwise, the wheel browses the renderer's saved history, three lines
per event. Each session's normal and alternate screens keep up to 2,000
scrolled-off lines independently. This is terminal output history, not a
separate copy of the full Codex conversation.

While browsing saved history, the bar shows **HISTORY** and the cursor is
hidden. New output continues updating the live screen without snapping your
view back. Scroll down, press **Ctrl-] b**, or type to return to the live view.
Switching between SSH and Codex preserves each screen's history position.

Hold **Shift while dragging** to select text, then use your terminal's copy
shortcut (**Ctrl+Shift+C** in Windows Terminal). Press **Ctrl-] m** to disable
wheel capture for plain drag selection; press it again to restore scrolling.
Clicks and drags are not forwarded to applications; use keyboard navigation
for those controls. Managed interactive local sessions use the same saved-screen
renderer and selection controls, without opening an SSH connection.
See [Windows Terminal selection](https://learn.microsoft.com/en-us/windows/terminal/selection).

The renderer ships with cx as pure Python source. There is no tmux dependency
and no host pip installation. It preserves VT dim/bold/italic text, underline
styles and colors, reverse/hidden/struck/overlined text, foreground and
background shading, ANSI/indexed palette references, and RGB colors across
switches and history views. Your terminal still chooses the font face and
determines which style extensions it can display. `COLORTERM` is forwarded
from the host so applications retain its color capability information.
The bridge probes the terminal's default foreground/background/cursor colors
once and caches valid replies for application theme queries; terminals that
do not answer use the existing light-text/dark-background defaults. These
replies are consumed locally, never entered into a password or prompt.
The renderer also handles cursor operations and normal/alternate screens;
terminal graphics extensions are not forwarded.
Display queries use virtual coordinates that exclude the bar. Advanced
keyboard support is not advertised by the virtual terminal; standard input
and the existing input-mode safeguards remain available.

Closing cx restores the enclosing terminal's screen. Managed interactive local
sessions also have a blue assistant bar and the Sessions shortcut. Legacy and
noninteractive runs retain their native terminal behavior.

### SSH MCP tools

`--ssh HOST` automatically registers the session-only `cx_ssh` stdio server
after you complete SSH login and hand control to Codex. It uses the existing
private bridge socket; SSH keys and authentication stay on the host. It adds
no network listener and does not change saved MCP settings or permissions.

```bash
cx /path/to/project --ssh my-server --remote-dir /srv/project
# CLI-only fallback:
cx /path/to/project --ssh my-server --no-ssh-mcp
```

| Tool | Arguments and result |
|---|---|
| `ssh_status` | No arguments; readiness, focus, mount, bridge session ID, active command ID. |
| `ssh_exec` | `command`: start once and return a command ID. Directory/environment changes persist. |
| `ssh_poll` | `command_id`, optional byte `cursor`: state, combined output, next cursor, truncation, exit code when known. |
| `ssh_cancel` | `command_id`: request Ctrl-C once; interruption is not rollback. |

Only one command runs at a time across MCP and CLI. Busy/manual SSH focus
rejects new commands without queueing. Polling never reruns commands. Tool
errors/timeouts must not trigger a fallback execution through `cx-remote`.
A transport error from `ssh_exec` includes its generated ID; poll that ID or
inspect status instead of resubmitting the command.

Tracking lives in the host bridge for this cx session, surviving MCP restarts
and tool-call timeouts. It does not survive exiting cx. States are `running`,
`interrupt_requested`, `completed`, and `unknown`. A confirmed completion
includes the actual exit code. SSH disconnect leaves unfinished work unknown;
reconnecting never replays it. Tool-call cancellation alone does not interrupt
remote work; use `ssh_cancel` explicitly. If Ctrl-C does not produce completion
framing within five seconds for a regular tracked command, CX marks it unknown.
Use Ctrl-] r to confirm the remote prompt is idle before Ctrl-] c or reconnect.
Do not automatically repeat the command.

Each command keeps the latest 1 MiB of output; retain up to 32 finished records.
Poll retrieves up to 64 KiB per call using `next_cursor`. Truncation and expired
IDs are explicit. Text output is a UTF-8 preview; `output_base64` preserves exact
PTY bytes, including split Unicode. stdout/stderr are combined. Output during
manual SSH interaction is excluded from agent results, as with CLI execution.

The `cx_ssh` registration name is reserved. Rename a conflicting user/project
server or pass `--no-ssh-mcp`. File browsing and editing still use ordinary
file tools through SSHFS or existing remote commands; no dedicated MCP file
or environment-management tools are added.

### Interactive CPU and GPU sessions

Run setup on the Linux/WSL host for each SSH alias. Choose an **absolute path
on storage shared by that server's login and compute nodes**. It can contain
spaces and is interpreted on the server, not inside the cx container:

```bash
cx --setup-slurm my-cluster --shared-dir /shared/myuser/cx
cx --setup-slurm another-cluster --shared-dir '/shared/myuser/cx data'
cx --setup-slurm third-cluster --shared-dir /shared/myuser/cx \
  --job-id-pattern 'Allocation #([0-9]+)'
```

Setup uses your host OpenSSH configuration and interactive authentication; it
does not require Docker or request a Slurm allocation. It creates a private
`interactive` directory beneath the selected root and installs
`~/.bashrc.d/cx-interactive.sh`. If needed it appends a managed source line to
`~/.bashrc`, first backing up the existing file. It refuses to overwrite an
unrecognized hook. Repeating setup is idempotent; running it again with a new
path updates that alias while retaining remote roots for other sessions.

Host-side mappings are saved in `~/.config/cx/slurm-servers.json` (under
`$XDG_CONFIG_HOME/cx` when set), or in the file named by `CX_SLURM_CONFIG`.
Later `cx --ssh my-cluster` sessions select that alias's configured directory
automatically. `ssh_status` reports it as `interactive_directory`, a remote
path; it is not automatically mounted into the container. The remote hook
reads configured roots from `~/.config/cx/slurm-roots` and emits a marker
containing the Slurm job ID and random token when an interactive allocation shell
reaches a prompt. It is inactive outside Slurm. Interactive allocation tools
require a configured alias; without one they return `not_configured` before
sending a command. Normal SSH and `cx-remote` work without Slurm setup.
The selected directory contains interactive rendezvous files; command output
and status records remain in the host bridge's memory for the current session.
The hook and the small roots locator stay under the remote home directory so
Bash can find the selected shared paths during startup. Slurm output-log paths
remain controlled by your `cpu` and `gpu` functions and site configuration.

Setup checks login-node paths and hook installation; it cannot prove that the
chosen directory or Bash startup configuration is shared with compute nodes.
The bridge recognizes `Interactive job with ID N`, `Granted job allocation N`,
`Submitted batch job N`, and `salloc: job N` or `srun: job N` in scheduler
output. For another message, supply `--job-id-pattern` with
exactly one capture group for the numeric job ID, as in the example. The
pattern augments the built-in patterns and is saved for that alias. Repeating
setup without the flag keeps the existing pattern; pass `--job-id-pattern ''`
to remove it. The existing `cpu` and `gpu` Bash functions must be loaded in
the login shell and launch an interactive Bash shell with `SLURM_JOB_ID` set.
The observed job ID becomes fixed once the allocation shell is confirmed; later
command output cannot redirect the session to another job ID.

Readiness confirms the Slurm job ID, not that the shell is physically on a
compute node. Some `salloc` workflows leave the shell on a login node; check
`hostname` and use your site's `srun` or other approved method as needed.

For an explicitly requested allocation, call `ssh_interactive_start` with a
`cpu ...` or `gpu ...` command, then `ssh_poll` its returned ID until
`interactive_ready` is true. cx requires the matching Slurm job ID and token;
queue messages or a login/authentication prompt do not count as readiness.
Call `ssh_interactive_exec` with the session ID and command, then poll its new
command ID for combined output and exit status. Directory and environment
changes persist in the compute shell. Commands must fit in a terminal line.
Call `ssh_interactive_close` on the session ID to exit the shell and return to
the login shell. Only one nested command can run at once. `ssh_cancel` requests
Ctrl-C for a queued allocation or active nested command; once an allocation is
ready, use close to exit it. If the prompt returns without a completion marker,
the outcome is unknown. Never replay work after a timeout or disconnect.

If authentication is needed, use Ctrl-] r and complete it manually. Input is
blocked while you control SSH. cx requires another matching hook marker after
manual input before it permits another command. The remote mount remains rooted
on the login host; it does not follow the compute allocation. GNU screen and
live Slurm behavior depend on the site; test with a small authorized allocation.

### Remote commands

The container helper provides remote execution:

```bash
cx-remote status
cx-remote exec 'pwd; hostname'
cx-remote exec 'module load python; export PROJECT_MODE=analysis'
cx-remote exec 'printf "%s\n" "$PROJECT_MODE"'
```

Commands run serially in the same shell: `cd`, loaded modules, variables, and
activated environments persist. Output combines stdout and stderr through a
terminal and may contain terminal control sequences. Requesting another command
while the shell is busy or in user control returns an error. Direct terminal
interaction is not included in command output returned to Codex; output produced
while you control the remote terminal is shown there instead.

Without `--ssh-mount`, local file tools access the local project and any added
local files/directories; use
`cx-remote` to read or edit remote files. Optional filesystem access at
`/workspace/remote` is described below.

SSH mode combines the installed system developer instructions with remote
instructions through a session CLI override, including for preserved older
configs. As with other CLI overrides, Codex UI behavior depends on its version.

If SSH disconnects, cx reports an unknown command outcome and never retries
that command automatically. Press Ctrl-] r to reconnect, log in again, then
Ctrl-] c to resume. A new shell loses previous state and reapplies the initial
`--remote-dir`. Confirm earlier command effects before repeating work.

On any Slurm server, request resources only when explicitly authorized.
Use the interactive MCP tools for the supported cpu/gpu shell workflow, or
switch to the remote terminal for manual interaction. A command that exits or replaces the
shell, or changes its input/prompt behavior, can prevent completion detection;
use terminal handoff to recover. Closing cx terminates its local SSH process;
remote job cleanup follows the remote system's normal policies.

Headless SSH mode and attaching unrelated existing SSH terminals are not
supported. Site-specific MFA and live Docker integration require validation on
your host; offline tests use a fake SSH endpoint and real pseudo-terminals.

### Browse remote files inside the container

Keep the SSH shell and remote execution, and optionally mount the selected
remote directory at `/workspace/remote`:

```bash
cx /local/project --ssh my-server --remote-dir /remote/project --ssh-mount
cx /local/project --ssh my-server --remote-dir /remote/project --ssh-mount=rw
```

`--ssh-mount` and `--ssh-mount=ro` provide read-only file browsing.
`--ssh-mount=rw` allows edits that immediately affect the server. These options
require `--ssh` and an explicit absolute `--remote-dir`. Without them, cx
keeps its existing local-only or SSH-command-only behavior.

The host needs `sshfs`, working FUSE, and `fusermount3` (or `fusermount`).
The server must support SFTP. The mount uses `allow_other,default_permissions`
so Docker can access it; non-root hosts normally need `user_allow_other`
enabled in `/etc/fuse.conf`. cx does not install packages or change that
file. The temporary parent directory is private to your user. See the
[SSHFS manual](https://github.com/libfuse/sshfs/blob/master/sshfs.rst) for
FUSE permissions and setup. Rootless or UID-remapped Docker may require
additional host permission configuration.

Complete the normal SSH login/MFA and choose a conversation if Sessions opens.
When the assistant starts, cx mounts SSHFS over the authenticated SSH control
connection and adds `/workspace/remote` to the assistant's available
directories. Mount failure stops session startup with a diagnostic.

Codex receives the host alias, initial remote directory, container mount path,
and read/write mode in its session instructions. `cx-remote status` reports
the initial directory, mount path/mode, and whether the SSHFS process is alive.
That process status is not a guarantee of server reachability. Ordinary file
tools can browse `/workspace/remote`; local project files remain at `/workspace/main`.
Remote programs still run through `cx-remote exec` using server paths:

```bash
# Container-side file access, read-only unless --ssh-mount=rw:
ls /workspace/remote
cat /workspace/remote/README.md
# Execution on the remote machine:
cx-remote exec 'pwd; hostname; ./run-tests'
```

The mount always points to the initial directory on the configured SSH host.
It does not follow `cd` in the persistent shell or move to a Slurm compute
node. SFTP and the interactive shell must see the same server path. This is
a live filesystem view, not a synchronized copy; network latency, SSHFS
semantics, and remote permission checks apply. `.codexignore` overlays for
local workspaces do not mask files in this optional remote mount.

If the SSH transport or filesystem connection fails, file operations may
error or wait for the SSH keepalive timeout. Restart cx to recreate the mount;
reconnecting only the command shell does not repair the existing Docker bind
mount. The read-only option affects the filesystem view, not the SSH account's
ability to modify files through commands. cx unmounts its owned SSHFS mount
on normal exit and attempts a lazy detach if it is busy. If unmounting fails,
it reports and retains the temporary directory for manual recovery.

Live SSHFS/FUSE and Docker mount behavior must be validated on a host with
those facilities; offline tests mock mount lifecycle operations.

## Troubleshooting

| Symptom | What to do |
|---|---|
| `cx: command not found` | Add the installation prefix's `bin` to PATH; for portable use, invoke its `cx` path. |
| Docker is missing or inaccessible | Run `docker info` as your user, start Docker, check local context or WSL integration. |
| Image does not exist | Run `cx --build` or portable `./cx --build`. |
| Device login fails | Check account or workspace device-login settings and [the authentication guide](https://learn.chatgpt.com/docs/auth). |
| Keyring unavailable inside container | Configure `cli_auth_credentials_store = "file"` in the active Codex user config, if your organization permits it, then sign in again. |
| Permission denied in a project or environment store | Verify ownership for the invoking UID/GID. Rootless/remapped Docker may need host ownership adjustments. |
| Workspace overlaps credentials | Select only the project directory; keep the portable bundle and its `data/` outside it. |
| Environment selection seems unchanged | Use `cx-env run -- COMMAND` now or restart the session; check for a `CX_ENV_NAME` override. |
| Packages vanished after moving a project | Stores are keyed by absolute project path; recreate from an environment export. |
| Program tries writing under `/usr` or `/tmp` execution fails | Install tools into a named environment in `/cx-env`; the root is read-only and Codex `/tmp` is `noexec`. |
| Connection to a private service fails | Host network/proxy variables are not automatically forwarded; the container has its own network context. |
| A new build still has an old Codex version | Use `cx --rebuild` to bypass cached npm layers. |
| File save fails with a busy mountpoint | For `--add-file`, write in place or share its parent using `--add-dir`. |
| Password input contains unexpected text or Codex receives stray terminal sequences after handoff | Install the updated wrapper and exit all old SSH sessions. Restart cx; if the host display remains garbled, run `reset` outside cx first. |
| SSH login needs MFA or interaction | Complete the prompts in the SSH pane. If Sessions or the assistant does not open, press Ctrl-] c at a Bash prompt. |
| Dragging does not select text in an SSH-mode session | Hold Shift while dragging, then copy with Ctrl+Shift+C in Windows Terminal. Ctrl-] m disables wheel capture for plain drag selection. |
| Wheel does not scroll chat history in SSH mode | Press Ctrl-] m to enable wheel capture. Mouse-aware applications handle their own scrolling; otherwise the renderer browses its saved terminal history. |
| SSHFS mount fails at startup | Check host SSHFS/FUSE, server SFTP, and `user_allow_other` in `/etc/fuse.conf`. |
| Remote mount fails after a disconnect | Restart cx to recreate the filesystem view; shell reconnection alone is insufficient. |
| `/workspace/main` or the remote client is missing | Rebuild the image after upgrading and restart the session. |
| A mount path contains a comma | Move it to a path without commas. Spaces are supported. |

`cx --doctor` prints paths and prerequisite status without creating data or
changing settings. It returns nonzero if a required item is missing. It does
not inspect credentials or send them anywhere.

### Updating to the 1.2.1 SSH MCP bridge

Run `./install.sh` from the release on the host, including its default image
build, then restart sessions. A host-only `--no-build` update needs `cx --build`
before automatic MCP works. Use `--no-ssh-mcp` temporarily with older images.
See [installation and upgrades](INSTALL.md#upgrading-to-121).


### Test Both Provider Connections

Run `cx test_connection` on the host. CX has one saved automation default,
which identifies a CLI and account. The check uses that account for its CLI
and selects the other CLI's profile if it has exactly one. With no saved
default, CX checks each CLI that has exactly one managed profile. The command
reports missing or ambiguous profiles and continues with the other CLI.

If both CLIs have several profiles, choose one with
`cx accounts default --agent CLI --account NAME` and run the check. To check a
profile for the other CLI, switch the default and run it again. This setting
also affects other noninteractive CX launches.

Each diagnostic checks CLI startup and native authentication, then sends a
short provider request that may consume usage. A request is limited to 30
seconds, plus bounded startup and auth checks. The exit status is 0 when both
checks succeed and 1 when either fails or cannot run. CX prints summaries
instead of raw native output. The profile mounts read-only, and the check uses
a temporary home without mounting shared session history or SQLite.


## Issue Workflow Preview

Use `cx workflows issue NN --project DIR --authorize` for the
[issue preset](WORKFLOWS.md#start-from-a-github-issue). This authorizes public
posting, merge and closure by default. Add `--dry-run` to pause after posting.

If Docker removed a service in `needs-recovery`, first verify all workers stopped
and reconcile remote writes. Then use
`cx workflows recover ID [PROJECT] --reconciled --container-gone` to cancel it.

On the host, use `cx workflows revise ID [PROJECT] --brief FILE --authorize [--resume]` to revise a stopped workflow with a running service.

Inside a running CX container, use `cx-workflow --help`, `cx-workflow start --brief FILE --authorize --background`, `cx-workflow status ID`, `pause ID`, `resume ID`, `cancel ID` and `recover ID --reconciled`. See the [brief format, private state and limitations](WORKFLOWS.md). Local workflows produce reviewed artifacts; scoped GitHub workflows can publish drafts and perform coordinator-authorized merges with durable reconciliation.

Each run pauses between actions after 12 hours by default. Set
[`limits.runSeconds`](WORKFLOWS.md#action-time-limits) in the brief to change
this interval. Batch children get separate intervals.

For optional Claude owner notifications, launch the managed interactive session
with `--claude-parent-runtime SECONDS` (60..604800), then register from that owner
using `--parent-current`. The deadline starts at launch. See
[Claude delivery, observed responses and recovery](WORKFLOWS.md#managed-claude-owner-delivery).

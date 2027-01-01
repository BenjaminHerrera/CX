<a id="command-and-configuration-reference"></a>

# 📚 Command and Configuration Reference

[Handbook home](README.md) · [Getting Started](GETTING-STARTED.md) · [Troubleshooting](TROUBLESHOOTING.md)

This page lists every command, option, setting and path. For step-by-step
instructions, use the [guides](README.md).

| Look up | Section |
|---|---|
| A command | [Commands](#commands) |
| Launch options | [Start a Session](#start-a-session) |
| Shortcuts | [Keyboard Shortcuts](#keyboard-shortcuts) |
| Sharing and hiding files | [Workspace](#workspace-directory-layout) |
| Development tools and caches | [Environments](#choose-persistent-development-environments) |
| Servers, remote tools and Slurm | [SSH](#work-through-ssh) |
| `cx workflows` and `cx-workflow` | [Issue Workflows](#issue-workflows) |
| `cx-watch` | [Watch for Changes](#watch-for-changes) |
| Environment variables, limits and paths | [Settings](#settings) |

**Conventions:** `CLI` stands for `codex` or `claude`. Square brackets mark
optional parts. With a portable bundle, use the path of its `cx` file instead of
`cx`. Quote paths that contain spaces. A path that CX mounts into the container
cannot contain a comma.

<a id="commands"></a>

## 💻 Commands

Run these on your computer, outside CX.

| Command | Effect |
|---|---|
| `cx [DIR] [options]` | [Open a project](#start-a-session). `DIR` defaults to the current directory |
| `cx [DIR] exec "TASK"` | [Run one task](#run-one-task) and exit |
| `cx --shell [options]` | [Open a shell](#open-a-shell) in the container instead of an assistant |
| `cx --login`, `--auth-status`, `--logout` | [Sign in or out](ACCOUNTS.md#authentication) |
| `cx accounts list`, `add`, `default`, `remove` | [Manage accounts](#accounts-and-cli-selection) |
| `cx sessions select [DIR]` | [Open Sessions](#named-session-menu) |
| `cx sessions remove ID [--agent CLI] [--yes] [--end-running] [--discard ITEM]...` | [Delete a conversation](ACCOUNTS.md#remove-a-session) |
| `cx workflows ...` | [Run and control issue workflows](#issue-workflows) |
| `cx discord ...` | [Use CX from your phone](DISCORD.md) |
| `cx env which`, `adopt` | [Show or change a project's environment store](#environment-stores) |
| `cx cache path`, `clear` | [Show or empty the package cache](#share-package-downloads) |
| `cx calls` | [Follow, end or switch off calls between sessions](SESSIONS.md#calls-between-sessions) |
| `cx test_connection` | [Test both providers](#test-both-provider-connections) |
| `cx --setup-slurm ALIAS --shared-dir DIR` | [Set up Slurm for a server](#interactive-cpu-and-gpu-sessions) |
| `cx --build` | Build the image and reuse cached layers |
| `cx --rebuild` | Build every layer again |
| `cx update` | [Install the newest release](UPGRADING.md#update-with-one-command). `--check` only looks, `--auto on` does it by itself, once an hour |
| `cx --doctor` | [Check the installation](#check-the-installation) |
| `cx --version` | Show the version of CX |
| `cx --help` | Show the built-in help |

Run these inside a CX session or `cx --shell`:

| Command | Effect |
|---|---|
| `cx-env` | [Select and run development environments](#choose-persistent-development-environments) |
| `cx-remote` | [Run commands on the server](#remote-commands) in SSH mode |
| `cx-watch` | [Wait for CI, reviews, commands or files](#watch-for-changes) |
| `cx-call` | [Talk to another session](SESSIONS.md#calls-between-sessions) |
| `cx-workflow` | [Run issue workflows](#commands-inside-a-session) from a conversation |
| `gh` | [GitHub CLI](ACCOUNTS.md#github-cli-access). Needs a token file |

The installer has its own [options](INSTALL.md#installer-options), and so does the
[import script](ACCOUNTS.md#import-existing-native-sessions).

<a id="start-a-session"></a>

## 🚀 Start a Session

```bash
cx /path/to/project
cx .
cx --agent codex --account personal . --model YOUR_MODEL
```

| Option | Effect |
|---|---|
| `--agent CLI` | Choose Codex or Claude |
| `--account NAME` | Choose the [account](ACCOUNTS.md#selection-and-automation) |
| `--add-dir DIR` | [Share another directory](#extra-directories). Repeatable |
| `--add-file FILE` | [Share one file](#add-individual-files). Repeatable |
| `--ssh ALIAS` | [Connect to a server](#work-through-ssh) |
| `--remote-dir DIR` | Start directory on the server. Needs `--ssh` |
| `--ssh-mount`, `--ssh-mount=ro`, `--ssh-mount=rw` | [Browse server files](#browse-remote-files-inside-the-container), read-only by default. Needs `--ssh` and an absolute `--remote-dir` |
| `--no-ssh-mcp` | Do not register the [SSH tools](#ssh-mcp-tools). Needs `--ssh` |
| `--claude-parent-runtime SECONDS` | Let a Claude session receive [workflow notices](WORKFLOWS.md#managed-claude-owner-delivery) for 60 to 604800 seconds. Interactive Claude accounts only |

- **The project directory comes first.** Only `--agent` and `--account` can stand
  before it. Always give it, for example as `.`, if the next argument could also be
  the name of a directory.
- **Use each option once,** except for `--add-dir` and `--add-file`.
- **Paths:** a session starts in `/workspace`, and your project is in
  [`/workspace/main`](#workspace-directory-layout). CX does not translate paths in
  prompts or CLI options, so write them as the container sees them.

The container is the boundary for the assistant. Inside it, Codex runs with
`--sandbox danger-full-access` and Claude with `--dangerously-skip-permissions`.
Read the [access model](ARCHITECTURE.md#access-boundaries) to see what this allows.

### Pass Options to the CLI

CX passes every option that is not in the table to Codex or Claude, for example
`--model`, `--sandbox` or Codex's `--profile`. Use `--` if an option has the same
name as one of CX:

```bash
cx --agent claude --account work . -- --agent reviewer
```

CX removes the first `--` and does not read anything after it. To give the CLI a
`--` of its own, write `-- --`.

With Codex, `-c`, `--enable`, `--disable` and `--search` apply to one run, and
Codex then runs in its embedded mode. Put lasting preferences in the
[account's settings](#configuration-files).

### Run One Task

```bash
cx --agent codex --account personal . exec "Explain the test failures"
printf '%s\n' 'Summarize this repository' | cx --agent claude --account work . exec -
cx --agent claude --account work . exec --resume SESSION_ID "Continue"
```

`exec` runs the task without a menu. For Claude, CX translates it to `--print`.
`exec -` reads the task from standard input. In a script, give `--agent` and
`--account` or save a [default account](ACCOUNTS.md#selection-and-automation).

You can redirect input and output, and CX returns the exit status of the CLI. For
Codex, CX adds `--skip-git-repo-check`, because `/workspace` itself is not a Git
repository.

### Open a Shell

```bash
cd /path/to/project
cx --shell --add-dir ../shared
```

`cx --shell` opens Bash with the current directory as the project. It accepts only
`--add-dir` and `--add-file`. Your [environments](#choose-persistent-development-environments)
are available. Accounts, the GitHub token and assistant instructions are not.
Type `exit` to leave.

### What Stays After a Session

CX keeps changes in shared directories, environments, accounts and conversations.
Everything else in the container is deleted when it exits, including `/tmp` and
the home directory `/home/codex`.

<a id="accounts-and-cli-selection"></a>

<a id="accounts"></a>

## 👤 Accounts

| Command | Effect |
|---|---|
| `cx accounts list [--agent CLI]` | List accounts and their login types |
| `cx accounts add --agent CLI --account NAME --auth subscription\|api-key` | Create an account |
| `cx accounts default --agent CLI --account NAME` | Set the account for scripts |
| `cx accounts remove NAME [--agent CLI]` | Delete an account. Conversations stay |
| `cx --agent CLI --account NAME --login` | Sign in |
| `cx --agent CLI --account NAME --auth-status` | Show the login state |
| `cx --agent CLI --account NAME --logout` | Sign out |

[Accounts and Shared History](ACCOUNTS.md) covers API keys, scripts, GitHub access
and storage.

<a id="named-session-menu"></a>

<a id="sessions"></a>

## 💬 Sessions

`cx DIR`, `cx sessions select [DIR]`, Codex `resume` and Claude `--resume` open the
Sessions menu. CX skips it for `exec`, a prompt, a session ID, `--last`,
`--continue` and CLI options that the menu does not handle, for redirected input or
output, and with `CX_CODEX_HOME`. The menu needs Python 3.11+ on your computer.

`cx sessions select` accepts the same options as `cx`. See [Sessions](SESSIONS.md)
for searching, switching, archiving and workflow groups.

### Keyboard Shortcuts

Press **Ctrl-]**, let go, then press the second key. These work in every
interactive session with an account. **r** and **c** are for SSH mode.

| Shortcut | Effect |
|---|---|
| **Ctrl-] ?** | Open the help. **Esc** closes it and restores the screen |
| **Ctrl-] s** | Open Sessions |
| **Ctrl-] r** | Show the SSH terminal. If the connection was lost, connect again |
| **Ctrl-] c** | Return to the assistant, or start it at a remote Bash prompt |
| **Ctrl-] u** | After an update of CX, [move this session to the new version](UPGRADING.md#update-with-one-command) at once |
| **Ctrl-] b** | Return from the scrolled-back output to the live screen |
| **Ctrl-] m** | Turn mouse wheel capture on or off |
| **Ctrl-] q** | Exit CX and stop all its assistants |
| **Ctrl-] Ctrl-]** | Send Ctrl-] to the program |

Inside Sessions:

| Key | Effect |
|---|---|
| Up, Down, Page Up, Page Down, mouse wheel | Move the selection |
| **Enter** | Resume, or return to a running assistant. Restores an archived conversation first |
| **n** | Start a new conversation |
| **/** | Search names, projects, CLIs and IDs. **Ctrl-U** clears the search |
| **Tab**, then Left or Right | Select and change the CLI, Status, Sort and Workflows filters |
| **a**, **u** | Archive, or restore without starting |
| **r** | Rename. **Enter** saves, **Esc** cancels, **Ctrl-U** clears |
| **d** or Delete | Delete. **y** confirms, **n** or **Esc** cancels |
| **f** | Refresh the list |
| **Ctrl-O** | Switch between compact and detailed rows |
| **F2** | Show or hide internal Codex threads |
| **Space**, **+**, **-** | Open or close a [workflow group](SESSIONS.md#workflow-groups) |
| **Esc** or **q** | Close the menu |

CX ignores shortcuts inside pasted text. In `exec` runs and redirected commands
there are none.

<a id="separate-screens-and-session-bar"></a>

### Screens, Scrolling and Copying

- **Each program has its own screen.** The bar at the top is green for SSH and
  blue for the assistant and Sessions. Output from a hidden screen appears when
  you return to it.
- **The wheel scrolls.** Programs that use the mouse get the wheel events. For
  others, CX shows its saved output, up to 2,000 lines per screen. `HISTORY`
  appears while you look at older lines. Type, or press **Ctrl-] b**, to return.
- **To copy text,** hold **Shift** while you drag, or turn off wheel capture with
  **Ctrl-] m**. Then use your terminal's copy shortcut, such as **Ctrl+Shift+C** in
  Windows Terminal.
- **Clicks and drags** do not reach the program. Use the keyboard.
- **Colors and text styles** are kept. Images in the terminal are not supported.

<a id="workspace-directory-layout"></a>

<a id="workspace"></a>

## 📁 Workspace

```text
/workspace/
├── main/          your project
├── cx-external/   other directories and files you shared
└── remote/        server files, if you use --ssh-mount
```

CX does not create these directories in your project. Unused ones are empty, and
`/workspace` itself is read-only. Changes in `main/` and `cx-external/` affect your
files directly. [Workspaces and Environments](WORKSPACES.md) explains how to use
them.

You cannot use or share `/`, your whole home directory, the CX data directory, or
your `~/.codex` and `~/.claude` directories. Keep a portable bundle outside the
project.

<a id="extra-directories"></a>

### Share Another Directory

```bash
cx /projects/app --add-dir ../shared --add-dir /datasets/current
```

- A relative path starts at the project, not at your current directory.
- The directory appears as `/workspace/cx-external/NAME` and is writable. If the
  name is taken, CX adds `-2`, `-3` and so on.
- Characters other than letters, digits, `.`, `_` and `-` become `_` in the name.
- A directory inside the project stays at its place in `/workspace/main`.
- A directory that contains the project is refused.

<a id="add-individual-files"></a>

### Share One File

```bash
cx ~/projects/app --add-file ~/notes.md --add-file ../settings.json
```

The same rules for paths and names apply. In addition:

- The file has to exist, and you need permission to read and write it.
- A symlink is replaced by the file it points to, with that file's name.
- **Change the file in place.** Programs that save by replacing or deleting the
  file fail with a "busy" error. Share its directory with `--add-dir` instead.
- If a program outside CX replaces the file, restart CX to see the new one.
- `--add-file` is for files on your computer, also in SSH mode.

<a id="hide-specific-project-paths"></a>

### Hide Paths From the Assistant

Create a `.codexignore` file in the project, or in a directory outside the project
that you add with `--add-dir`:

```text
# One path per line, relative to this directory
.env
secrets
build/private-report.txt
```

Files and directories on the list appear empty and read-only. Their names stay
visible. The `.codexignore` file itself is hidden as well.

- These are exact paths. Patterns such as `*.env` or `!keep` do not work.
- Paths that start with `/` or contain `..` are refused. Spaces count.
- A path that does not exist when the session starts is not hidden later.
- The same data can still be reached through a hard link, a symlink's target,
  another shared directory or `--add-file`. Files on a server are never hidden.

Keep secrets outside shared directories if you can.

<a id="choose-persistent-development-environments"></a>

<a id="environments"></a>

## 🧰 Environments

Environments hold tools that you install with Micromamba. They stay between
sessions, and each project has its own. CX never creates one by itself.

```bash
# inside a session or cx --shell
micromamba create -y -n tools -c conda-forge python=3.12
cx-env use tools
cx-env run -- python --version
```

| Command | Effect |
|---|---|
| `cx-env active` | Show the name of the selected environment |
| `cx-env list` | List the project's environments |
| `cx-env path [NAME]` | Show the directory of an environment |
| `cx-env use NAME` | Select an environment for this project |
| `cx-env run [--] COMMAND` | Run a command in the selected environment |
| `cx-env doctor [NAME]` | Look for [editable installs](#editable-installs) that can break |
| `cx-env shared list` | List [shared environments](#shared-environments) |
| `cx-env shared create NAME [PACKAGE...]` | Create a shared environment |
| `cx-env shared install NAME PACKAGE...` | Install packages into it |
| `cx-env shared remove NAME` | Delete it |

- `cx-env use` cannot change the `PATH` of a running session. Use `cx-env run` now.
  From the next session on, the environment is on `PATH`.
- Until you choose another name, `default` is selected, even if no environment with
  this name exists.
- To use an environment for one launch, set `CX_ENV_NAME=tools` on your computer.
  This has priority over `cx-env use`.
- A name has 1 to 64 letters, digits, `.`, `_` or `-`, and starts with a letter or
  digit. `base` is reserved.
- Do not install tools into system directories or `/tmp`. The first are read-only,
  and assistants cannot run programs from `/tmp`.

The assistant is instructed to ask before it changes packages, unless you asked
for that change. This is an instruction, not a technical barrier.

### Environment Stores

A store is the directory on your computer that holds a project's environments and
workflow records. `cx env which [PROJECT]` shows the store and the rule that
selected it. CX uses the first rule that applies:

| Rule | Store |
|---|---|
| `CX_ENV_STORE` | The name in the variable `CX_ENV_STORE` |
| `.cx/env` | The name in the project's `.cx/env` file, as `store = app`. Other keys are ignored with a warning |
| `adopt` | The store you chose with `cx env adopt` |
| `path` | The store that already exists for this project path |
| `origin` | One store for all clones with the same Git `origin` |
| `path` | A new store for this project path, if there is no usable `origin` |

Share a store only between checkouts that you trust. Each can change the packages,
the selection and the workflow records of the others.

To move a project from its path store to another one, finish its workflows first,
then run:

```bash
cx env adopt [PROJECT] --store app --keep-old     # a named store
cx env adopt [PROJECT] --repo --keep-old          # the store of its Git origin
```

`--keep-old` is required. CX records the new store and leaves the old one as it
is. It does not copy environments, so a new store starts empty. If the store
already exists, inspect it and add `--use-existing`. Remove a conflicting
`CX_ENV_STORE` or `.cx/env` first.

### Shared Environments

Every project can read shared environments, but not change them. Do not store
secrets there. To change one, start a shell with write access:

```bash
CX_ENV_SHARED_WRITE=1 cx --shell

# inside the shell
cx-env shared create tools -c conda-forge python
cx-env shared install tools -c conda-forge pytest
cx-env use @shared/tools
exit
```

- Use the name `@shared/NAME` with `cx-env use`, `path`, `doctor` and
  `CX_ENV_NAME`.
- A change affects every project that uses the environment, even while a session is
  running there.
- Only one session with write access can run at a time. A second one stops with an
  error.
- Start issue workflows from a normal session. A workflow takes over the write
  access of its session and would block it.
- You cannot share a directory that overlaps the shared store.

### Editable Installs

Install a project in editable mode into a virtual environment in its own checkout,
and keep `.venv/` out of Git:

```bash
python -m venv .venv
.venv/bin/python -m pip install -e .
```

An editable install in a CX environment points to a checkout and breaks when that
checkout is deleted. CX looks for this after `cx-env shared create` and `install`,
and after `cx-env run` with an `install` or `develop` command. For a project
environment it prints a warning. For a shared one the command fails. The install
itself is not undone, so remove the reported packages.

<a id="share-package-downloads"></a>

### Package Cache

All projects share one cache for downloads of pip, uv, npm, Yarn, Micromamba and
conda.

| Command | Effect |
|---|---|
| `cx cache path` | Show the directory and create it if needed |
| `cx cache clear` | Delete the downloads. Stop all package installs first |

The cache is `cache/` in your data directory. Set `CX_CACHE_HOME` to use another
one. It must be empty at first, belong to you, not be a symlink and not overlap
your project, environments or accounts. Every project can change the cache, so use
separate ones for projects that you trust differently. Do not put private registry URLs with tokens in it. CX creates no
cache on servers.

<a id="work-through-ssh"></a>

<a id="ssh"></a>

## 🌐 SSH

```bash
cx . --ssh my-server --remote-dir /remote/path/to/project
```

The assistant runs on your computer and sends commands to a Bash shell on the
server. [SSH and Remote Files](SSH.md) explains the login and daily use.

- **Your computer** needs OpenSSH, Python 3.11+ and an interactive terminal. The
  server needs Bash. SSH mode does not work in scripts.
- **`my-server`** is an alias from your SSH configuration. CX uses your keys, agent,
  jump hosts and known hosts, and copies none of them into the container.
- **`--remote-dir`** is used literally. Write an absolute path, not `~`.
- **One command runs at a time.** While you use the SSH terminal, or while another
  command runs, new commands are refused, not queued.
- **State stays between commands:** the directory, variables, loaded modules and
  activated environments. A new connection starts again in `--remote-dir`.
- **After a lost connection,** the result of a running command is unknown. CX never
  repeats it. Press **Ctrl-] r** to connect again and **Ctrl-] c** to return. Check
  what the command did before you run it again.
- **What the assistant sees:** the output of its own commands, with standard output
  and errors combined. It does not see what happens while you use the terminal.
- **Closing CX** ends the SSH connection. Remote jobs follow the rules of the server.

<a id="ssh-mcp-tools"></a>
<a id="updating-to-the-121-ssh-mcp-bridge"></a>

### SSH Tools for the Assistant

With `--ssh`, CX gives the assistant an MCP server named `cx_ssh`. It exists only
for this session, opens no network port and does not change your MCP settings.

| Tool | Arguments | Effect |
|---|---|---|
| `ssh_status` | None | Show the connection, who controls the terminal, the mount and the active command |
| `ssh_exec` | `command` | Start a command and return its ID |
| `ssh_poll` | `command_id`, optional `cursor` | Return the state, output and exit code |
| `ssh_cancel` | `command_id` | Send Ctrl-C once. This does not undo anything |
| `ssh_interactive_start` | `command` | Start a [Slurm](#interactive-cpu-and-gpu-sessions) `cpu` or `gpu` session |
| `ssh_interactive_exec` | `session_command_id`, `command` | Run a command in that session |
| `ssh_interactive_close` | `command_id` | Leave that session |

A command is `running`, `interrupt_requested`, `completed` or `unknown`. Only
`completed` can have an exit code.

- **Never repeat a command** after a timeout, an error or `unknown`, also not with
  `cx-remote`. Poll its ID or check `ssh_status`. If the tool loses its connection,
  the error from `ssh_exec` still contains the ID.
- **Cancel:** if the command does not end within five seconds, its state becomes
  `unknown`. Press **Ctrl-] r**, check that the shell is idle, then press
  **Ctrl-] c**. If the tool call itself is aborted, the remote command continues.
- **Output:** CX keeps the last 1 MiB of each command and the last 32 finished
  commands until you exit. A poll returns up to 64 KiB. Continue with
  `next_cursor`. `truncated` shows that older output is gone. `output` is text and
  `output_base64` contains the exact bytes.
- **The name `cx_ssh` is reserved.** Rename your own MCP server if it uses this name,
  or start with `--no-ssh-mcp`. The assistant then uses `cx-remote`.

<a id="remote-commands"></a>

### Commands on the Server

`cx-remote` uses the same remote shell from inside the container:

```bash
cx-remote status
cx-remote exec 'pwd; hostname'
cx-remote exec 'module load python; export PROJECT_MODE=analysis'
```

`exec` takes one quoted command and returns its exit status. Status 125 means that
the shell is busy or that you control it. Status 255 means that there is no
connection or that the result is unknown. `status` prints JSON with the directory,
the mount and the active command.

A command that exits the shell, replaces it or changes its prompt can prevent CX
from seeing its end. Use the SSH terminal to recover.

<a id="browse-remote-files-inside-the-container"></a>

### Mount Server Files

```bash
cx . --ssh my-server --remote-dir /remote/project --ssh-mount
cx . --ssh my-server --remote-dir /remote/project --ssh-mount=rw
```

The directory appears at `/workspace/remote`. It is read-only unless you use `rw`.
Changes then go directly to the server. See [Installation](INSTALL.md#optional-ssh-prerequisites)
for SSHFS, FUSE and `user_allow_other`.

- **Read-only applies to the mount only.** Commands on the server can still change
  files.
- **The mount stays at `--remote-dir`** on the login server. It does not follow `cd`
  or a Slurm session.
- **Programs run on the server** with `cx-remote` or the SSH tools, using server
  paths, not `/workspace/remote`.
- **If the mount fails at the start,** or is not ready after 30 seconds, the session
  does not start.
- **If the connection is lost,** file access can hang for about 45 seconds and then
  fail. Restart CX. Connecting the shell again does not repair the mount.
- **On exit,** CX removes the mount. If that fails, CX shows the directory and keeps
  it. Unmount it before you delete it.

<a id="interactive-cpu-and-gpu-sessions"></a>

### Slurm CPU and GPU Sessions

```bash
cx --setup-slurm my-cluster --shared-dir /shared/myuser/cx
cx --setup-slurm my-cluster --shared-dir /shared/myuser/cx \
  --job-id-pattern 'Allocation #([0-9]+)'
```

| Option | Meaning |
|---|---|
| `--shared-dir DIR` | Absolute path of a directory that you own on the server. Login and compute nodes must share it |
| `--job-id-pattern REGEX` | For servers with their own message format. Exactly one group captures the job ID. Without the option, CX keeps the saved pattern. An empty value removes it |

Run the command once per SSH alias, and again to change the directory. It needs
OpenSSH and Python on your computer, but not Docker, and it does not request an
allocation. It writes these files:

| Where | File | Purpose |
|---|---|---|
| Your computer | `~/.config/cx/slurm-servers.json` | Directory and pattern per alias |
| Server | `DIR/interactive/` | Files that connect CX with the compute shell |
| Server | `~/.bashrc.d/cx-interactive.sh` | Startup hook. Does nothing outside Slurm |
| Server | `~/.config/cx/slurm-roots` | Directories that the hook checks |
| Server | `~/.bashrc` | Loads the hook. CX backs up the file before it adds this |

CX does not replace a hook file that it does not recognize. It cannot check that
the compute nodes load the same `~/.bashrc`.

- **Functions:** your server's login shell must provide `cpu` and `gpu` functions
  that open Bash with `SLURM_JOB_ID` set. `ssh_interactive_start` accepts only these
  two, with their arguments.
- **Job IDs:** CX recognizes `Interactive job with ID N`, `Granted job allocation N`,
  `Submitted batch job N`, `salloc: job N` and `srun: job N`.
- **Ready** means that the job ID and the token of the hook match. It does not prove
  that the shell is on a compute node, so check `hostname`.
- **Length:** a command for `ssh_interactive_exec` must fit on one terminal line,
  about 3,000 bytes. Use a script for longer ones.
- **Leaving:** `ssh_cancel` stops a waiting allocation or a running command. Use
  `ssh_interactive_close` to leave a ready session.
- **Without setup,** the interactive tools return `not_configured`. Everything else
  in SSH mode works.

The assistant requests an allocation only if you ask for one.
[Slurm Setup](SLURM.md) shows a complete example.

<a id="discord-bot"></a>

## 📱 Discord Bot

[CX on Your Phone](DISCORD.md) explains the setup and daily use.

| Command | Effect |
|---|---|
| `cx discord setup` | Connect your bot. Asks for its token and checks the settings |
| `cx discord start`, `stop`, `status` | Control the bot on this computer |
| `cx discord enable`, `disable` | Start the bot with your user session through systemd |
| `cx discord add PROJECT [--name NAME] [--agent CLI] [--account NAME]` | Allow a project in Discord |
| `cx discord remove PROJECT\|NAME` | Take a project and its channels out of Discord |
| `cx discord projects`, `logs` | List the projects or show the last service messages |
| `cx discord appearance [--name NAME] [--picture FILE] [--banner FILE] [--about TEXT]` | [Change how the bot looks](DISCORD.md#change-how-the-bot-looks) |

<a id="issue-workflows"></a>
<a id="issue-workflow-preview"></a>

## 🤖 Issue Workflows

A workflow takes a GitHub issue to a reviewed and merged pull request.
[Issue Workflows](WORKFLOWS.md) explains the process, permissions and recovery.
This section lists the commands.

### Commands on Your Computer

| Command | Effect |
|---|---|
| `cx workflows issue NN --authorize` | Implement one issue in the background. `NN` can also be the issue's URL |
| `cx workflows issues NN NN... --authorize` | Implement up to 100 issues, one after another |
| `cx workflows supervise NN... --authorize`, `supervise --board REF --authorize` | [Implement issues or a project board and keep them moving](WORKFLOWS.md#keep-a-queue-moving) |
| `cx workflows supervision-status [QUEUE] [--json]`, `supervision-events QUEUE [--since ID]` | Show supervised queues, or the journal of one |
| `cx workflows issues --resume ID [--cli CLI] [--account NAME] --authorize` | Continue a batch with its saved CLI and account |
| `cx workflows list [PROJECT] [--all \| --batch ID] [--json]` | List workflows. Batch IDs accept the first eight characters |
| `cx workflows watch [ID \| --batch ID] [PROJECT]` | Follow running workflows. Batch IDs accept the first eight characters. `q` exits |
| `cx workflows status ID [PROJECT]` | Show the state and report. Also accepts a batch ID |
| `cx workflows events ID [PROJECT]` | Show the journal |
| `cx workflows resume ID [PROJECT] --fresh-checks` | [Run local tests again](WORKFLOWS.md#check-environment) on a paused workflow. For a batch member, resume the batch separately |
| `cx workflows pause`, `resume` or `cancel ID [PROJECT]` | Control a workflow |
| `cx workflows answer ID [PROJECT] --text ANSWER --authorize` | [Answer the question](WORKFLOWS.md#answer-a-question) of a blocked workflow and let it continue |
| `cx workflows answer ID [PROJECT] --approve-files --authorize` | Approve exactly the [sensitive files](WORKFLOWS-REFERENCE.md#sensitive-paths) that the question names |
| `cx workflows leftovers ID [PROJECT] [--stop --authorize]` | [List or stop processes](WORKFLOWS-REFERENCE.md#leftover-processes) that a finished step left running |
| `cx workflows revise ID [PROJECT] --brief FILE --authorize [--resume]` | Replace the brief of a stopped workflow, or with `--between-steps` of one that works |
| `cx workflows recover ID [PROJECT] --reconciled` | Recover after an interruption that you have [checked](WORKFLOWS.md#explicit-recovery-and-storage). The work continues, unless the workflow was paused or cancelled |
| `cx workflows remove ID [--yes] [--end-running] [--discard ITEM]...` | [Delete a workflow](WORKFLOWS.md#clean-up) |
| `cx workflows cleanup ID [PROJECT]` | Remove the stopped container of a finished workflow |

`PROJECT` is the directory in which the workflow was started. It defaults to the
current one. `recover` also accepts `--container-gone` or `--cleanup-only`, or
`--stop-leftovers` and `--abandon-native`. Read about
[recovery](WORKFLOWS.md#explicit-recovery-and-storage) before you use them.

`--authorize` is required. It allows CX to post on the issue, push, merge and close
the issue. These options limit or change that:

| Option | Effect |
|---|---|
| `--dry-run` | Stop after posting the plan |
| `--stop-at draft-pr\|review\|merge` | Stop at the draft, after the review, or after the merge with the issue open |
| `--no-merge` | Same as `--stop-at review` |
| `--project DIR` | Use another checkout |
| `--cli CLI`, `--account NAME` | Choose the account. Otherwise CX uses the [default](ACCOUNTS.md#selection-and-automation) |
| `--repo OWNER/REPO` | Check that the checkout belongs to this repository |
| `--check 'NAME=COMMAND'` | Add a local check. Repeatable |
| `--limits TIER` | [How far CX goes](WORKFLOWS.md#limit-tiers) by itself: `standard`, `extended` or `marathon` |
| `--limits-for ISSUE=TIER` | Other limits for one issue of `issues`. Repeatable |
| `--max-rounds N` | Allow 1 to 100 correction rounds after initial implementation. New issues default to 10 |
| `--keep-sessions` | Keep the conversations and the checkout after success, instead of cleaning up |
| `--owner JSON` | Set [any other setting](WORKFLOWS.md#issue-overrides), such as `'{"closeIssue":false}'` |
| `--approve-sensitive-path PATH` | Approve one exact repository-relative path. Repeat for each file. `issue` only |
| `--restart` | Start again after a failed or cancelled run. `issue` only |
| `--background` | Return at once. `issues` only, because `issue` always does |
| `--parallel` | Work on several issues at the same time. `issues` only |
| `--max N` | Limit for `--parallel`, 1 to 20. The default is 2 |
| `--budget TOKENS` | With `--parallel`, start no further issue after this many tokens |
| `--ignore-overlap` | With `--parallel`, do not wait for issues that likely change the same files |

A run pauses after 12 hours by default. Change this with
[`limits.runSeconds`](WORKFLOWS.md#action-time-limits).

### Commands Inside a Session

`cx-workflow` has the same `issue` and `issues` commands and options, without
`--account`. `issue` runs in the background only with `--background`. It also has:

| Command | Effect |
|---|---|
| `cx-workflow list`, `status ID`, `events ID` | Inspect workflows |
| `cx-workflow resume ID --fresh-checks` | [Run local tests again](WORKFLOWS.md#check-environment) on a paused workflow. For a batch member, resume the batch separately |
| `cx-workflow pause`, `resume` or `cancel ID` | Control a workflow |
| `cx-workflow recover ID --reconciled` | Recover after an interruption that you have checked. Then use `run`, or `resume` if it is paused |
| `cx-workflow run ID` | Continue a workflow that is ready |
| `cx-workflow validate --brief FILE` | Check a brief that you wrote yourself |
| `cx-workflow start --brief FILE --authorize [--background]` | Start a workflow from a brief |
| `cx-workflow revise ID --brief FILE --authorize` | Replace the brief |
| `cx-workflow parent ...` | Control notices to the conversation that started the workflow |

Add `--background --parent-current` to `issue`, `issues` or `start` to get notices in
the current conversation. Claude needs the launch option
[`--claude-parent-runtime`](WORKFLOWS.md#managed-claude-owner-delivery) for this.
Run `cx-workflow --help` for the full syntax.

<a id="watch-for-changes"></a>

## 👀 Watch for Changes

`cx-watch` runs inside CX and prints a line only when something changes.
[Watch for Changes](WATCH.md) has examples and describes the events.

```text
cx-watch github --repo OWNER/NAME [--pr N | --branch NAME | --closes N]... [--issue N]...
cx-watch local  --cmd 'COMMAND'
cx-watch remote --host ALIAS --cmd 'COMMAND'
cx-watch file   --path PATH [--host ALIAS] [--grep REGEX]
cx-watch state  show|clear SOURCE [same arguments] | --state PATH
```

| Option | Default | Effect |
|---|---|---|
| `--json` | Off | Print one JSON object per line |
| `--once` | Off | Check once and exit |
| `--interval SECONDS` | 60 for GitHub, else 30 | Time between checks. At least 10 |
| `--debounce SECONDS` | 20 | Combine changes of the same kind |
| `--heartbeat SECONDS` | Off | Print a regular sign of life |
| `--max-runtime SECONDS` | No limit | Stop after this time |
| `--state PATH` | Kept with the project's environments | File that remembers what was already reported |
| `--verbose` | Off | Print diagnostics to standard error |
| `--until merged\|closed\|any` | `any` | GitHub: stop at this pull request state |
| `--until-ci done` | Off | GitHub: stop when CI has a result |
| `--since TIME` | Off | GitHub: also report activity after this ISO time |
| `--token-file PATH` | [Automatic](WATCH.md) | GitHub: read the token from this file |
| `--cmd-timeout SECONDS` | 30 | Commands and files: limit per check, 1 to 3600 |
| `--until-match REGEX` | Off | Commands and files: stop when the output or event matches |

<a id="settings"></a>

## 🔧 Settings

### Environment Variables

Set these on your computer when you start CX. Use absolute paths.

**Where data is stored**

| Variable | Default | Meaning |
|---|---|---|
| `CX_DATA_HOME` | `~/.local/share/cx/data` | Accounts, conversations and cache. Cannot overlap `~/.codex` or `~/.claude` |
| `CX_RENEW` | `1` | `0` keeps this session on its version when CX is [updated](UPGRADING.md#update-with-one-command) |
| `CX_CACHE_HOME` | `CX_DATA_HOME/cache` | [Package cache](#share-package-downloads) |
| `CX_ENV_HOME` | `~/.local/share/cx/environments` | [Environment stores](#environment-stores) |
| `CX_ENV_SHARED_HOME` | `CX_ENV_HOME/shared` | [Shared environments](#shared-environments) |
| `CX_CONFIG_DIR` | `PREFIX/share/cx/config` | Directory with [`config.toml`](#configuration-files) |
| `CX_SLURM_CONFIG` | `~/.config/cx/slurm-servers.json` | Slurm settings per server. Follows `XDG_CONFIG_HOME` |

In a portable bundle, the defaults are `data/`, `data/cache`, `data/environments`
and `config/` inside the bundle.

**What a session uses**

| Variable | Default | Meaning |
|---|---|---|
| `CX_ENV_NAME` | Saved selection, else `default` | Environment for this launch: `NAME` or `@shared/NAME` |
| `CX_ENV_STORE` | Unset | Named [environment store](#environment-stores) |
| `CX_ENV_SHARED_WRITE` | Unset | `1` allows changes to shared environments |
| `CX_DISCORD_TOKEN_FILE` | `~/.config/cx/discord-token` | File with the token of your [Discord bot](DISCORD.md#set-up-the-bot) |
| `CX_GH_TOKEN_FILE` | Unset | File with a [GitHub token](ACCOUNTS.md#github-cli-access) |
| `CX_CODEX_HOME` | Unset | Use [your own Codex directory](ACCOUNTS.md#use-your-own-codex-directory) without accounts and Sessions |
| `CX_WORKFLOW_DEFAULTS` | Unset | TOML file with [defaults](WORKFLOWS.md#issue-overrides) for `cx workflows issue` and `issues`. At most 32 KiB, not a symlink |
| `CX_WORKFLOW_FOLDERS` | Unset | More folders for the workers of `cx workflows` commands, one path per line, like `--add-dir`. A [queue](WORKFLOWS.md#several-repositories) saves its own |
| `CX_WORKFLOW_CLEANUP` | Unset | `on-success` archives the conversations of finished workflows whose brief does not set `cleanup`. `none` keeps them |

**Limits of the assistant container**

| Variable | Default | Meaning |
|---|---|---|
| `CX_MEMORY` | `8g` | Memory |
| `CX_CPUS` | `4` | CPUs |
| `CX_PIDS` | `1024` | Processes |

These three do not apply to `cx --shell` or to the login commands. An assistant also
has 1 GB in `/tmp`, 512 MB in its home directory and 4,096 open files.

**The image**

| Variable | Default | Meaning |
|---|---|---|
| `CX_IMAGE` | `local/codex-isolated:latest` | Image to build and run |
| `CX_CODEX_VERSION` | `0.180.0` | Codex version. Used only by `--build` and `--rebuild` |
| `CX_CLAUDE_VERSION` | `2.1.358` | Claude Code version. Used only by `--build` and `--rebuild` |

```bash
CX_MEMORY=4g CX_CPUS=2 cx /path/to/project
```

Except for `TERM` and `COLORTERM`, other variables of your computer do not reach the
container. Provider keys, proxy settings and your SSH agent are examples.

### Variables Inside a Session

| Variable | Meaning |
|---|---|
| `CX_ENV_NAME`, `CX_ENV_PREFIX` | Name and directory of the selected environment |
| `CX_ENV_AVAILABLE` | `true` if that environment exists, else `false` |
| `CX_AGENT`, `CX_ACCOUNT` | CLI and account of the session |
| `CX_SSH_SOCKET` | Set in SSH mode |
| `CX_SSH_HOST` | SSH alias |
| `CX_SSH_REMOTE_ROOT`, `CX_SSH_MOUNT_MODE` | Mount directory and `ro` or `rw`, with `--ssh-mount` |
| `CX_WORKFLOW_HOME` | Unset. Set it if `cx-workflow` should use another private directory than `/cx-env/workflows` |

### Configuration Files

| File | Purpose |
|---|---|
| `CX_DATA_HOME/profiles/codex/NAME/home/config.toml` | Codex settings of one account, such as `model = "YOUR_MODEL"` |
| `CX_DATA_HOME/profiles/claude/NAME/home/settings.json` | Claude settings of one account |
| `CX_DATA_HOME/trusted-projects` | [Folders that you trust](WORKSPACES.md#trust-a-project) for Claude, one per line |
| `PREFIX/share/cx/config/config.toml` | Defaults for every Codex session, with the instructions about the container. An upgrade updates this text if you never changed it, and keeps the settings that you added |
| `PROJECT/.codexignore` | [Hidden paths](#hide-specific-project-paths) |
| `PROJECT/.cx/env` | [Environment store](#environment-stores) of the project |
| `PROJECT/.cx/workflow.toml` | [Workflow defaults](WORKFLOWS.md#issue-overrides) of the repository |

`PREFIX` is `~/.local` unless you installed with `--prefix`. In a portable bundle,
the shared Codex configuration is `config/config.toml`. CX mounts it as
`/etc/codex/config.toml`. Account settings, trusted project settings and command
options have priority over it, see the
[Codex documentation](https://learn.chatgpt.com/docs/config-file/config-basic).
Claude does not read this file. It gets the same instructions from the image.

### Paths Inside the Container

| Path | Content |
|---|---|
| `/workspace` | [Your files](#workspace-directory-layout) |
| `/cx-env` | The project's environment store |
| `/cx-env-shared` | Shared environments, normally read-only |
| `/cx-cache` | Package cache |
| `/codex-home` or `/claude-home` | Home directory of the selected account |
| `/cx-history` | Conversations of this CLI |
| `/etc/codex` | CX configuration, read-only |
| `/tmp`, `/home/codex` | Temporary. Deleted at the end |

The rest of the container is read-only.

<a id="check-your-setup"></a>

## 🩺 Check Your Setup

### Check the Installation

`cx --doctor` shows the version, the paths in use and whether Docker, the image and
the configuration are available. It changes nothing and does not read your logins.
The exit status is 1 if something required is missing.

<a id="test-both-provider-connections"></a>

### Test Both Providers

`cx test_connection` checks for Codex and for Claude whether the CLI starts, whether
the account is signed in and whether the provider answers a short request. **The
requests can count against your usage.**

- For each CLI, CX uses your [default account](ACCOUNTS.md#selection-and-automation)
  if it belongs to that CLI, else the only account of that CLI.
- If a CLI has several accounts and none is the default, CX reports this and goes on
  with the other CLI. Choose one with `cx accounts default` and run the check again.
  This also changes the account that your scripts use.
- The request stops after 30 seconds.
- CX prints a short result, not the CLI's own output. The account is mounted
  read-only, and your conversations are not available to the check.

The exit status is 0 only if both checks succeed.

<a id="troubleshooting"></a>

<a id="fix-a-problem"></a>

## 🆘 Fix a Problem

[Troubleshooting](TROUBLESHOOTING.md) covers installation, Sessions, SSH, Slurm and
the terminal. These messages and symptoms concern commands and settings:

| Problem | What to do |
|---|---|
| `cx: command not found` | Add `PREFIX/bin`, normally `~/.local/bin`, to your `PATH` |
| `Docker is not running or your user cannot access it` | Run `docker info` as your normal user. Start Docker, or turn on its WSL integration |
| `Image ... does not exist` | Run `cx --build` |
| `Image lacks ...`, or a client is missing in the container | The image is older than CX. Run `cx --rebuild` and start a new session |
| The image still has an old Codex or Claude version | Run `cx --rebuild`. It does not reuse cached layers |
| Codex device login fails | Check that your account or workspace [allows device login](https://learn.chatgpt.com/docs/auth) |
| Codex reports that the keyring is not available | Set `cli_auth_credentials_store = "file"` in the account's `config.toml`, if your organization allows it, and sign in again |
| `Refusing to expose private account, credential or shared environment storage` | Choose only the project directory. Keep a portable bundle outside it |
| A path contains a comma | Move or rename it. Spaces are allowed |
| Permission denied in a project or environment | Check that the files belong to your user. Rootless Docker can need other permissions |
| A shared file cannot be saved, or is "busy" | Change it in place, or share its directory with [`--add-dir`](#extra-directories) |
| A program cannot write to `/usr` or run from `/tmp` | Install tools into an [environment](#choose-persistent-development-environments) |
| The selected environment is not used | Use `cx-env run -- COMMAND` or restart. Check whether `CX_ENV_NAME` is set |
| Environments are missing after you moved a project | Run `cx env which`. Use a [named store](#environment-stores), or export and create the environment again |
| A private service cannot be reached | Proxy variables are not passed on, and the container has its own network |
| `/workspace/remote` stopped working | Restart CX. A new shell connection does not repair the mount |
| The terminal shows stray characters | Exit CX and run `reset`. If it happens again, upgrade CX and restart all sessions |

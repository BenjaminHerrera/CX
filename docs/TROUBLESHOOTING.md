<a id="troubleshooting"></a>

# 🩺 Troubleshooting

[Handbook home](README.md) · [Command Reference](USAGE.md) · [Get help](../SUPPORT.md)

Find your symptom below. Start with these checks in a terminal on your computer,
outside CX:

```bash
cx --version
cx --doctor
docker info
python3 --version
```

`cx --doctor` shows the paths that CX uses and what is missing. It changes
nothing and does not check your logins.

| Problem with… | Go to |
|---|---|
| Installing, upgrading or starting CX | [Installation and Image](#installation-and-image) |
| Logins, accounts or GitHub access | [Accounts and Connection](#accounts-and-connection) |
| The conversation menu | [Sessions](#sessions) |
| Keys, scrolling or copying text | [Terminal](#terminal) |
| Missing files or tools | [Files and Environments](#files-and-environments) |
| Servers | [SSH and Remote Files](#ssh-and-remote-files) |
| CPU and GPU allocations | [Slurm](#slurm) |
| Issue workflows | [Workflows](#workflows) |

<a id="installation-or-account-selection"></a>
<a id="installation-and-image"></a>

## 📦 Installation and Image

### The Installer Says "Already Exists and Is Not Managed by This Installer"

The installer found a `cx` command that does not belong to a working CX
installation. It never overwrites it. See what it is:

```bash
ls -l ~/.local/bin/cx
```

| What you see | What to do |
|---|---|
| Another program or your own script | Move it aside: `mv ~/.local/bin/cx ~/.local/bin/cx.original` |
| A link to `../share/cx/program/bin/cx`, and `~/.local/share/cx` is on another drive | Mount the drive. Versions before 2.4.0 also stop here when the drive is mounted. Use the installer of 2.4.0 or later |
| The same link, but you deleted `~/.local/share/cx/program` | Remove the link: `rm ~/.local/bin/cx` |

Then run `./install.sh` again. If you use `--prefix DIR`, look in `DIR/bin` and
`DIR/share/cx` instead.

### The Image Is Outdated After an Upgrade

CX consists of a program on your computer and a Docker image. If only the
program was upgraded, you can see one of these signs:

- `Image lacks …` or `Image … does not exist`
- The SSH adapter does not start
- `cx-watch`, `cx-workflow` or `gh` is not found inside CX
- Codex or Claude has an older version than expected

Build the image and start a new session. Sessions that are already running keep
the old image:

```bash
cx --build       # portable: ./cx --build
```

If the versions are still old, use `cx --rebuild`. To check them, run
`cx --shell`, then `codex --version` and `claude --version`. CX 2.12.0 includes
Codex CLI 0.180.0 and Claude Code 2.1.358. `cx --doctor` only checks that an
image exists, not that it is current. If you set `CX_IMAGE`, build with the same
value.

### Other Installation Problems

| Symptom | What to do |
|---|---|
| `cx: command not found` | Add `~/.local/bin`, or `DIR/bin` for a custom prefix, to your `PATH` |
| `Docker is not running or your user cannot access it` | Start Docker and run `docker info` as your normal user. In WSL2, check the Docker Desktop integration |
| `refusing to replace unmanaged …/program` | This directory was not created by the installer. Move it aside and install again |
| `Interactive session menus require Python 3.11 or newer` | Install a newer Python. Tasks with `exec` work without it |
| The container stops when a task needs much memory | Raise the limits when you start CX, for example `CX_MEMORY=16g`. The defaults are 8 GB, 4 CPUs (`CX_CPUS`) and 1024 processes (`CX_PIDS`) |

<a id="accounts-and-connection"></a>
<a id="provider-connection-check"></a>

## 🔑 Accounts and Connection

To find out whether the login or the network is the problem, run:

```bash
cx test_connection
```

It checks one Codex and one Claude account. For each, it starts the assistant,
checks the login and sends one short request. This can count toward your usage.

| Result | What to do |
|---|---|
| `no managed profile` | Create an account with `cx accounts add`. Ignore this for an assistant that you do not use |
| `multiple profiles` | Choose one with `cx accounts default --agent CLI --account NAME`. Scripts use this account too |
| `authentication unavailable` or `credentials rejected or expired` | Sign in again with `cx --agent CLI --account NAME --login` |
| `network, DNS or TLS failure` or `request timed out` | Check your connection. CX does not pass the proxy settings of your terminal to the container |
| `provider rejected the request or rate-limited it` | Check the limits of your account and try later |

| Symptom | What to do |
|---|---|
| `No matching accounts` | Create an account first. CX does not use your normal `~/.codex` or `~/.claude` login |
| `Noninteractive use requires --agent and --account` | Name both, or save a default with `cx accounts default` |
| The Codex sign-in does not finish | Check that your ChatGPT account or workspace allows device login |
| Codex reports that no keyring is available | Add `cli_auth_credentials_store = "file"` to `~/.local/share/cx/data/profiles/codex/NAME/home/config.toml`, if your organization allows it. Then sign in again |
| An API key from your terminal is ignored | CX does not pass it on. Use an [API key account](ACCOUNTS.md#authentication) |
| The wrong account was signed in or out | Check both `--agent` and `--account`. Each command changes only that account |
| `gh` cannot sign in | Start CX with `CX_GH_TOKEN_FILE`, then check with `gh api user --jq .login`. See [GitHub CLI Access](ACCOUNTS.md#github-cli-access) |

<a id="session-menu-or-switching"></a>
<a id="sessions"></a>

## 💬 Sessions

| Symptom | What to do |
|---|---|
| `Switch refused` | In SSH mode, finish the login or wait for the running command. Press **Ctrl-] c**, then try again |
| A conversation is missing | Clear the search. Set CLI, Status and Workflows to **All**. Press **F2** for internal Codex threads. The installed and the portable edition have separate conversations |
| Resuming fails | Read the message. Then try the account that started the conversation. CX does not try again by itself |
| **Ctrl-] s** does nothing | You use `CX_CODEX_HOME`, which has no menu. Unset it and [add an account](GETTING-STARTED.md#choose-your-first-account) |
| `Exit the running assistant before…` | The conversation runs in the background. Open it, exit the assistant and try again |
| `Conversation owned by workflow` | The workflow is not finished. Open its details to see the status |
| `Workflow … is starting` or `A workflow is starting` | Try again in a few seconds. CX protects new conversations until it knows whether they belong to the workflow. If the message stays, the workflow was interrupted. Run `cx workflows status ID` and use the command that it shows, or delete the workflow with `cx workflows remove ID` |
| A deleted Claude conversation still appears in Claude | CX deletes the files when all Claude assistants have exited |
| `History operation timed out` or `outcome unknown` | Press **f** to refresh and look at the list before you repeat the action |

### Deleting a Conversation with Open Workflows

Close the conversation in your terminal or Discord and resolve pending messages.
Choose **d** in Sessions, **Delete** in Discord or `cx sessions remove ID`.
To keep the conversation, use `cx workflows remove ID` instead. Confirm the
listed workflows to end them directly, even after a restart. If you keep any
work, nothing is deleted and the workflows stay ended. Check GitHub for pending
merges or uncertain writes. CX never repeats them.

If another workflow is starting a conversation, CX waits up to 15 seconds
when previewing or confirming deletion. If startup takes longer, CX names
the workflow. Try again after it finishes starting the conversation.

If Docker or Git stops responding, check Docker and inspect the repository.
CX removes leftover Git locks for the ended workflow’s own worktree and branch
when you delete it. If CX names a shared lock such as `packed-refs.lock` or
`config.lock`, wait for Git to finish and inspect any remaining lock before retrying.
Restore damaged records from backup. After an interruption, refresh and retry
the same row. CX checks what remains before continuing.

### Claude Reports "History Deletion Is in Progress"

A deletion is running, or an earlier one was interrupted. CX already waited ten
seconds. Try again in a moment. If a deletion stopped, inspect the remaining
conversation or workflow and repeat the deletion to release abandoned locks.
If an empty lock directory remains:

1. Exit all CX sessions.
2. Check with `docker ps` that no CX container is running.
3. Remove the empty lock directory:

   ```bash
   rmdir ~/.local/share/cx/data/history/claude/cx-delete-lock
   ```

For a portable bundle, use its `data/` directory instead of
`~/.local/share/cx/data`. CX leaves this directory in place. If a crash left other markers, CX clears
them once it has checked that no Claude assistant is running.

<a id="text-selection-scrolling-or-stray-input"></a>
<a id="terminal"></a>

## 💻 Terminal

| Symptom | What to do |
|---|---|
| Dragging does not select text | Hold **Shift** while you drag, then copy with your terminal's shortcut, such as Ctrl+Shift+C in Windows Terminal. Or press **Ctrl-] m** first |
| The wheel does not scroll | Press **Ctrl-] m** to turn wheel scrolling on |
| The screen does not follow new output | You scrolled up. Press **Ctrl-] b** |
| Strange characters appear | Exit all CX sessions and start again. If your terminal stays garbled, run `reset` outside CX |

If the problem returns, [report it](#ask-for-help) with the name of your terminal
and whether you use local or SSH mode.

<a id="paths-environments-and-remote-work"></a>
<a id="files-and-environments"></a>

## 📁 Files and Environments

| Symptom | What to do |
|---|---|
| CX opened another directory and sent the path as a message | The path does not exist. CX then opens the current directory and treats the text as a prompt. Check the spelling |
| Your project path does not exist inside CX | Use `/workspace/main`. See [Know Your Directories](WORKSPACES.md#know-which-directory-you-are-using) |
| `Refusing to expose private account…` | The directory contains your logins or CX data. Open only the project directory |
| A path with a comma is refused | Rename it or use another path. Spaces work |
| A single shared file cannot be saved | Edit it in place, or share its directory with `--add-dir` |
| `Permission denied` in your project | Check who owns the files. Rootless Docker and user namespaces can need extra permissions |
| A new environment is not on the `PATH` | Use `cx-env run -- COMMAND`, or start a new session. Check whether `CX_ENV_NAME` is set |
| Tools are gone after you moved a project | A project without a Git `origin` has an environment store for its path. Compare the stores with `cx env which`. See [Know Where Environments Belong](WORKSPACES.md#know-where-environments-belong) |
| `shared environment store is busy` | Another session can change shared environments. Exit it first |
| A program in `/tmp` does not start, or `/usr` is read-only | This is intended. Install tools into a [named environment](WORKSPACES.md#keep-development-tools-between-runs) |
| A service on your computer or in your private network is not reachable | The container has its own network. `localhost` inside CX is the container |

<a id="ssh-and-remote-files"></a>

## 🌐 SSH and Remote Files

> Never run a server command again only because it timed out or was interrupted.
> Check first what it did.

### The SSH Terminal Is Stuck After a Cancelled Command

CX sends Ctrl-C once when the assistant cancels a command. If the server does not
confirm within five seconds, CX marks the result as unknown and blocks new
commands. Your check unlocks the terminal:

1. Press **Ctrl-] r** to show the SSH terminal.
2. Press Enter. An idle shell shows a new prompt. If a program still runs, stop
   it, for example with Ctrl-C.
3. **Only when you see an idle prompt,** press **Ctrl-] c**. CX prepares the shell
   again and returns to the assistant. If you set `--remote-dir`, the shell is
   back in that directory.

Do not press **Ctrl-] c** while a program still runs. CX would type its setup
command into that program.

If the prompt does not come back, close the connection: press Enter, then type
`~.` in the SSH terminal. Press **Ctrl-] r** to log in again, then **Ctrl-] c** at
the prompt.

### The SSH Adapter Does Not Start

CX checks its SSH adapter before the assistant starts. The message contains
`adapter_missing`, `adapter_permission`, `adapter_load`, `adapter_handshake` or
`adapter_timeout`. The image is usually older than the program:

```bash
cx --rebuild     # portable: ./cx --rebuild
```

After `adapter_timeout`, try once more first, because a busy computer can be the
reason. If you cannot rebuild now, start CX with `--ssh HOST --no-ssh-mcp`. The
assistant then uses `cx-remote`. Slurm allocations do not work this way.

If the message says that `cx_ssh` is reserved, one of your own MCP servers uses
this name. Rename it in the file that the message shows.

### Other SSH Problems

| Symptom | What to do |
|---|---|
| The login fails | Check that `ssh my-server` works in a normal terminal. Enter passwords and MFA codes only on the SSH screen |
| CX stays on the SSH screen after the login | Press **Ctrl-] c** at the prompt |
| `Shell setup failed` | Check that `--remote-dir` exists and is an absolute path. If your login shell is not Bash, type `bash` first, then press **Ctrl-] c** |
| Commands are answered with `busy` | Another command runs, or you use the SSH terminal. Wait, or press **Ctrl-] c** |
| `SSH closed` | Press **Ctrl-] r**, log in, then **Ctrl-] c**. The new shell has lost its modules and variables |
| `SSHFS mount failed` | Check SSHFS and FUSE on your computer, SFTP on the server and `user_allow_other` in `/etc/fuse.conf`. See [For SSH and Remote Files](INSTALL.md#optional-ssh-prerequisites) |
| Files in `/workspace/remote` hang or disappear | Restart CX. A reconnected shell does not repair the mount |
| Files in `/workspace/remote` cannot be changed | The mount is read-only. Use `--ssh-mount=rw` |
| `Could not unmount …` when CX exits | Run `fusermount3 -u` with the path from the message, then delete the directory |

<a id="slurm"></a>

## 📅 Slurm

### A Slurm Allocation Never Becomes Ready

1. Check with `squeue --me` on the server whether the job still waits in the
   queue.
2. If CX reports `not_configured`, run [`cx --setup-slurm`](SLURM.md#configure-each-ssh-alias)
   for exactly the alias that you use with `--ssh`.
3. Press **Ctrl-] r** and then Enter at the prompt inside the allocation. Look for
   a line that starts with `__CX_READY_`:

| Result | Reason and fix |
|---|---|
| The line appears | CX did not recognize the job ID in your cluster's messages. Set a [pattern](SLURM.md#if-cx-does-not-recognize-the-job-id) |
| No line, and `echo $SLURM_JOB_ID` is empty | Your `cpu` or `gpu` function does not start a shell inside the allocation |
| No line, but the job ID is set | The compute node does not load `~/.bashrc`, or it cannot read the shared directory |

Press **Ctrl-] c** to return.

### Commands Run on the Login Node

A ready allocation can still have its shell on the login node. Check `hostname`
and use `srun` or your site's method. See
[Check Where Commands Run](SLURM.md#check-readiness-and-location).

<a id="workflows"></a>

## 🤖 Workflows

| Symptom | What to do |
|---|---|
| The status is `blocked` or `waiting-for-user` | The workflow needs your decision. Read the reason in the details in Sessions, or with `cx workflows status ID /path/to/project` |
| A reboot interrupted planning, dispatch, work or review | Check `cx workflows status ID`, files, workers and GitHub writes. Follow [recovery](WORKFLOWS.md#recover-an-interrupted-issue) on the same ID. Use `--abandon-native` only for an unresolved worker after it stopped. If ownership is uncertain, stop and reconcile it first |
| The status is `needs-recovery` | Do not start the work again. Check what was done, then follow [Issue Workflows](WORKFLOWS.md) |
| `No workflow … in this project's registry` | Use the full ID, and run the command from the project where the workflow started. If a conversation started it, use `cx-workflow` in a session of that project |
| Docker refused service startup | Check the short redacted error in the conversation, `ID.service.log` in the workflow registry or `handoff.json` in the workflow directory. Check Docker, `cx workflows status ID` and any remote writes before [recovery](WORKFLOWS.md#stop-and-continue). Never start a second consumer |
| Sessions or Discord reports an interrupted local workflow | The session container ended. Inspect the worktree and events before [continuing from the same project and account](WORKFLOWS.md#stop-and-continue). Independent services survive session switches |
| A phone session stays open | Use `/status` to check for local workflows or a long-running background command. When Docker does not answer, CX keeps the session open and checks again. Idle shutdown resumes when CX confirms the work has ended |
| A scheduled task or automation finds no `/cx-env`, no project or no `cx-workflow` | It runs outside CX. Use `/timer` in Discord, or see [Scheduled Tasks](#scheduled-tasks) |
| SSH is unavailable to a background workflow | Exiting CX ends the shared shell and remote mount. A recovered service starts without them. Verify interrupted remote commands before continuing |

<a id="scheduled-tasks"></a>

### Scheduled Tasks Do Not See the CX Session

Scheduled tasks of ChatGPT and Codex, and cloud agents of Claude, do not run in CX.
A task that you create from a conversation in CX keeps the text of the conversation,
but not its container. It finds no project, no `/cx-env`, no SSH connection and no CX
commands, and can still count as completed. CX cannot attach them, because nothing
outside can enter a session. Delete such a task and use one of these:

| You want | Use |
|---|---|
| To repeat a request in a conversation and get the result on your phone | [`/timer`](DISCORD.md#timers) in Discord |
| To hear about changes while the session is open | [`cx-watch`](WATCH.md) |
| Reports about an issue workflow | [Discord](DISCORD.md#follow-issue-workflows), or [notices in the conversation](WORKFLOWS-REFERENCE.md#parent-delivery) |
| To run a task without Discord, or in a new conversation each time | A timer of your computer that starts CX, such as cron |

For cron, run `crontab -e` on your computer and add one line. This example runs every
hour. Use your own paths, account and task:

```text
0 * * * * cd /path/to/project && $HOME/.local/bin/cx --agent codex --account personal . exec "Read-only: run python3 /cx-env/check.py and report problems" >> $HOME/cx-check.log 2>&1
```

Each run is a new conversation with the same project and
[environments](WORKSPACES.md#keep-development-tools-between-sessions). It uses the limits of your account. The computer has to
be on, and Docker has to run.

<a id="discord-bot"></a>

## 📱 Discord Bot

Run `cx discord status` and `cx discord logs` first.

Allow about ten seconds for changes from Sessions or CX commands. If the
menu, a channel or a workflow card stays out of date, check history in
Sessions and restore the bot’s Discord permissions. The bot retries after
an outage or restart. You can also tap **Refresh**. Finish pending replies,
questions and waiting messages before expecting a channel to disappear.
The bot keeps channels when history is hidden or unreadable.
Running `cx discord remove PROJECT` removes that project’s channels.
For an interrupted deletion, check the result in Sessions first. The bot
can retry Discord cleanup without repeating the deletion on your computer.

| Symptom | What to do |
|---|---|
| The bot stops with *Discord rejected the bot token* | Reset the token in the developer portal and run `cx discord setup` |
| The menu says that CX was updated | Nothing. The bot starts again by itself when no conversation works. A bot of 2.9.1 or earlier warns that it is outdated: run `cx discord stop`, then `cx discord start` |
| A session keeps its old version after an [update](UPGRADING.md#update-with-one-command) | It names the reason in its terminal and, after half an hour, in Discord. Press Ctrl-] u to move it at once |
| The menu hides conversations | Check the counts by reason. Run `cx discord status` for folders and `cx discord add PROJECT` to add one. For unknown projects open the conversation once from Sessions. Use **F2** there for internal threads, or **Show workflows** in Discord for verified workflow projects |
| Codex offers Take over instead of joining | Check `cx discord join`, rebuild an older image with `cx --rebuild` and reopen the terminal. Close any `/side` conversation and check that just one terminal shows this conversation with the same project and account. Options such as `--profile` and an unavailable experimental Codex server use the ordinary handoff. Check `cx discord logs` |
| Claude Code offers Take over instead of joining | Check `cx discord join` and reopen one CX terminal with the matching account and project. If your organization disables hooks or `chat:stash` in `keybindings.json` uses an unsupported shortcut, use the ordinary handoff |
| A Claude Code message is waiting | Let the current turn finish, close any dialog and finish your second draft if you already have one stashed. Leave the stash in place. Send plain text instead of a command |
| The Joined message closes or delivery is unknown | Check the conversation on the computer before sending anything again. In Claude Code, check for Discord text in the input and a stashed draft before pressing Enter. Switching threads, closing the terminal or losing the connection ends participation. CX never retries an uncertain send. The next message checks the open terminal again |
| Claude questions arrive late or never | Open the terminal after `cx discord setup`, start the bot and keep the Discord channel open. If organization policy disables hooks, CX uses history alone and cannot alert when Claude records a question together with its answer |
| The terminal says *This conversation is working in Discord* | Wait until it finishes or tap **Stop** there |
| A new channel name does not appear | Discord limits renames. The bot applies the last one as soon as Discord allows it |
| The bot stops when you sign out | Run `loginctl enable-linger` and `cx discord enable` |

See [CX on Your Phone](DISCORD.md#when-something-goes-wrong) for the messages in
Discord.

<a id="ask-for-help"></a>

## 🆘 Ask for Help

Open an [issue](https://github.com/BenjaminHerrera/CX/issues/new/choose) and
include:

- The command, what you expected and what happened
- The output of `cx --version` and `cx --doctor`
- Your operating system and terminal
- Whether you use local mode, SSH or Slurm

Remove private data from the output first. Never attach account directories, SSH
keys, MFA codes, the `data/` directory of a portable bundle, or conversations that
you have not read through.

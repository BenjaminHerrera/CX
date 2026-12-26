<a id="ssh-and-remote-files"></a>

# 🌐 SSH and Remote Files

[Handbook home](README.md) · [Slurm Setup](SLURM.md) · [SSH Reference](USAGE.md#work-through-ssh)

In SSH mode, the assistant still runs on your computer. CX connects it to a Bash
shell on your server, so that it can run commands there. You log in yourself,
and your SSH keys never enter the container.

<a id="connect-with-an-existing-alias"></a>

<a id="connect-to-a-server"></a>

## 🔑 Connect to a Server

You need OpenSSH and Python 3.11+ on your computer, a terminal, and Bash on the
server. Check first that `ssh my-server` works in your terminal. Then start CX:

```bash
cx /path/to/local/project --ssh my-server --remote-dir /remote/projects/app
```

- `my-server` is an alias from your SSH configuration. CX uses its keys, jump
  hosts, agent and known hosts as they are.
- `/path/to/local/project` is a directory on **your computer**.
- `--remote-dir` is the directory on the server where the shell starts. It is
  optional. Use an absolute path, because `~` does not work here.

Then:

1. Log in on the SSH screen. Enter passwords, MFA codes and host key
   confirmations only there, never in the chat.
2. When the server shows its prompt, CX opens [Sessions](SESSIONS.md). Select a
   conversation, or press **n** for a new one. If you have no conversations, CX
   starts one.
3. If the SSH screen stays at the prompt, press **Ctrl-] c** to start the
   assistant.

Step 3 is needed when you start CX with a prompt or a session ID, when you use
`CX_CODEX_HOME`, after a reconnect, and when your SSH alias sets its own
`RemoteCommand`. A server startup file that replaces `PROMPT_COMMAND` has the
same effect.

**Switching to Discord.** Leave the terminal running after [taking over on
your phone](DISCORD.md#switch-between-phone-and-computer). The same supervisor
owns the shell, SSHFS view and any allocation. The remote directory and exported
variables survive repeated switches. Use the original command ID to check a
running command. For manual input press **Ctrl-] r** on the computer, complete
the interaction there and press **Ctrl-] c**. Press **Enter** on the PHONE screen
after the reply finishes, even with an open question. The original SSH
connection, shell and remote commands stay live. CX copies eligible `/tmp`
files. Background commands, watches and agents in the Discord container end.
CX reports them silently in the channel and in the assistant's switch notice.
If a reply, message delivery to the assistant or switch is in progress,
follow the PHONE instructions and press **Enter** to check again. The channel
description's command uses the same return rules, but a separate SSH terminal
needs a new login.

A new Codex conversation can share the shell
only when both its launch and its history match uniquely. If CX cannot verify
the launch options on return, the assistant stays stopped and the supervisor
keeps the connection open for a retry.

Closing that terminal ends access. Disconnects can leave command outcomes
unknown. Check the server before taking further action. Discord offers a local
continuation or lets you leave the conversation on the computer. Opening it
locally without SSH shows the connection command. A new login creates a fresh
shell and cannot recover the original command registry.

<a id="navigate-the-screens"></a>
<a id="shortcut-help"></a>

<a id="move-between-the-screens"></a>

## 💻 Move Between the Screens

The SSH terminal and the assistant have separate screens. The bar at the top is
green for SSH and blue for the assistant and Sessions. Press **Ctrl-]**, let go,
then press the second key:

| Shortcut | Action |
|---|---|
| **Ctrl-] r** | Show the SSH terminal. Reconnect if the connection is closed |
| **Ctrl-] c** | Show the assistant |
| **Ctrl-] s** | Open Sessions |
| **Ctrl-] b** | Go back to the live output after scrolling up |
| **Ctrl-] m** | Turn wheel scrolling on or off |
| **Ctrl-] q** | Exit CX |
| **Ctrl-] Ctrl-]** | Send a real Ctrl-] to the program on the screen |
| **Ctrl-] ?** | Show the help. Esc closes it |

To select text, hold **Shift** while you drag, then use the copy shortcut of
your terminal, such as Ctrl+Shift+C in Windows Terminal. After **Ctrl-] m**, you
can drag without Shift.

The help is safe to open at any time, also during the login or while a command
runs. It sends nothing to the server.

<a id="let-the-assistant-use-the-remote-shell"></a>

<a id="let-the-assistant-use-the-server"></a>

## 🤖 Let the Assistant Use the Server

Ask in the conversation, for example:

> Check the working directory and the Git status on the server.

The assistant uses CX's SSH tools, which are registered under the name `cx_ssh`.
Directory changes, loaded modules and variables stay in the server shell between
commands.

The shell runs **one command at a time**. While a command runs, or while you use
the SSH terminal, other commands get a `busy` answer. They are not queued.

You can also run commands yourself, from a shell **inside the CX container**:

```bash
cx-remote status
cx-remote exec 'git status --short'
```

If the SSH tools do not work, start CX with `--no-ssh-mcp`. The assistant then
uses `cx-remote`. Slurm sessions need the SSH tools. See
[SSH Tools](USAGE.md#ssh-mcp-tools) for the complete list and its limits.

> **The assistant has your permissions on the server.** It can change or delete
> everything that your account can.

### Commands With an Unknown Result

After a lost connection or an interrupted command, CX may not know whether the
command finished. It marks the result as unknown and never runs the command
again. Check the effects on the server before you or the assistant repeat it.

### Cancel a Command

Ask the assistant to cancel. Or press **Ctrl-] r**, then **Ctrl-C**, and return
with **Ctrl-] c** when the prompt is back. The command can already have changed
something.

If the assistant cancels and the server does not confirm within five seconds,
CX blocks new commands until you have checked the terminal. See
[The SSH Terminal Is Stuck After a Cancelled Command](TROUBLESHOOTING.md#the-ssh-terminal-is-stuck-after-a-cancelled-command).

### Reconnect

If the connection closes, press **Ctrl-] r** and log in again. Then press
**Ctrl-] c** at the prompt. The conversation continues, but the server shell is
new: loaded modules, variables and the current directory are gone, and it starts
in `--remote-dir` again.

<a id="browse-files-without-repeated-remote-commands"></a>

<a id="browse-server-files"></a>

## 📁 Browse Server Files

Add `--ssh-mount` to see the server directory as files:

```bash
cx /path/to/local/project --ssh my-server \
  --remote-dir /remote/projects/app --ssh-mount
```

The assistant can then read `/workspace/remote` like local files. The mount is
read-only. Use `--ssh-mount=rw` to allow changes. They reach the server at once.

- **You need** SSHFS and FUSE on your computer, SFTP on the server and an
  absolute `--remote-dir`. See
  [For SSH and Remote Files](INSTALL.md#optional-ssh-prerequisites).
- **Read-only applies to the files only.** The assistant can still change them
  with commands on the server.
- **The mount stays at `--remote-dir`.** It does not follow `cd`, a Slurm
  allocation or a reconnect. If it disconnects, restart CX.
- **`.codexignore` does not hide files** on the mount.
- **Programs run through the SSH shell,** with server paths instead of
  `/workspace/remote`.

If mounting fails, the assistant does not start and CX shows the reason.

<a id="use-github-in-ssh-mode"></a>

## 🔑 Use GitHub in SSH Mode

Set `CX_GH_TOKEN_FILE` when you start CX to use `gh` in the assistant's
container. The server does not receive this token. See
[GitHub CLI Access](ACCOUNTS.md#github-cli-access).

<a id="next-steps"></a>

## 📚 Next Steps

- [Slurm Setup](SLURM.md): use CPU and GPU allocations.
- [Watch for Changes](WATCH.md#wait-for-a-remote-result): wait for a result on a
  server while the shell stays free.
- [Troubleshooting](TROUBLESHOOTING.md#ssh-and-remote-files): login, mount and
  terminal problems.

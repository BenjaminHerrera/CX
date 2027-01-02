<a id="cx-on-your-phone"></a>

# 📱 CX on Your Phone

[Handbook home](README.md) · [Sessions](SESSIONS.md) · [Issue Workflows](WORKFLOWS.md) · [Troubleshooting](TROUBLESHOOTING.md)

Use your CX conversations from Discord. You run your own bot on the computer
where CX is installed. Your files, accounts and assistants stay there, and the
bot answers only you.

Each open conversation has its own channel. The **🔒-menu** channel lists all
conversations of the projects you allow. A lock marks the channels that always
stay.

> **What Discord can see.** Your messages, the replies and any code in them pass
> through Discord and are stored there, and so are the locations of your project
> folders and the name of your computer. They are not end-to-end encrypted. Do
> not add projects that must not leave your computer.

<a id="set-up-the-bot"></a>

## 🚀 Set Up the Bot

You need a Discord account, Python 3.11 or newer on the host, and a computer that
is on whenever you want to use your phone. Protect your Discord account with
two-factor login: whoever controls it can give commands to your computer.

1. Create a **private Discord server** that only you use.
2. Open the [Discord developer portal](https://discord.com/developers/applications)
   and choose **New Application**.
3. On the **Installation** page, set **Install Link** to **None** and save.
   Discord refuses to make a bot private while it has an install link.
4. On the **Bot** page, turn on **Message Content Intent**, turn off **Public
   Bot** and save. Then choose **Reset Token** and copy the token.
5. On your computer, run:

   ```bash
   cx discord setup
   ```

   Setup asks for the token without showing it and checks the settings. If the bot
   is not in your server yet, it prints a link to add it. Then it offers to
   [dress the bot](#change-how-the-bot-looks) and asks for your first project.

6. Start the bot and open the **🔒-menu** channel in Discord:

   ```bash
   cx discord start
   ```

After an [update of CX](UPGRADING.md#update-with-one-command), the bot starts again by itself as soon as no conversation
works, and tells you about the new version. `cx discord status` shows the running and the installed
version. A bot of 2.9.1 or earlier needs `cx discord stop`, then `cx discord start`.

Setup saves the token in `~/.config/cx/discord-token`, readable only by you.
Never paste the token into Discord or a conversation. If it leaks, choose **Reset
Token** in the developer portal and run setup again.

<a id="start-the-bot-with-your-computer"></a>

### Start the Bot with Your Computer

```bash
cx discord enable
loginctl enable-linger   # also run while you are not signed in
```

This needs systemd. `cx discord disable` stops the bot and the automatic start.
If you use a custom workflow directory, set `CX_WORKFLOW_HOME` when you run
`cx discord enable` so the bot can recognize workflow conversations after restart.

<a id="change-how-the-bot-looks"></a>

### Change How the Bot Looks

A new bot has no picture. Setup can give it a name, the CX logo, a banner and a
description, or use a picture of your own. Change it later with:

```bash
cx discord appearance                          # the CX look
cx discord appearance --name "My Helper" --picture ~/me.png
```

`--banner FILE` and `--about TEXT` change the profile. Discord accepts PNG, JPG and
GIF, and only a few name changes per hour.

The line under the bot's name shows what happens now, for example
*1 waiting for you · 2 working*. A yellow moon means that something waits for you.

<a id="choose-the-projects"></a>

## 📁 Choose the Projects

Discord reaches only the projects that you add on your computer:

```bash
cx discord add ~/projects/my-app
cx discord add ~/projects/api --name backend --agent claude --account work
cx discord projects
cx discord remove backend
```

Without `--agent` and `--account` you choose them for each new conversation.
Removing a project also removes its channels. The conversations stay in CX.

The menu and `cx discord status` count hidden conversations by reason, including
internal threads. Only `cx discord status` lists unadded folders.
Run `cx discord add PROJECT` for each folder you want to share. For an unknown project, open the conversation once from
[Sessions](SESSIONS.md). Internal threads are available there with **F2**.
Workflow conversations have their own count and **Show workflows** button.
If CX cannot verify a workflow project or finds conflicting assignments, check
the starting conversation and project on your computer.

CX knows the project of conversations that you start or open in a terminal from this
version on. Close terminals that you started before the upgrade, because the bot
cannot see them. If terminals of two projects ran when a conversation began, CX does
not guess. Open such a conversation once from [Sessions](SESSIONS.md), and it
appears in the menu.

Setup asks whether to list older conversations too. If you say yes, you choose the
project when you open one.

You cannot add your home directory, or a directory with the tokens and accounts of
CX.

<a id="use-the-menu"></a>

## 💬 Use the Menu

| Do this | To |
|---|---|
| **Open a conversation** | Get its channel, or bring it back with the last 20 messages |
| **New** | Choose a project and an assistant, and write the first message |
| **Rename, archive or delete** | Manage a conversation without opening it |
| **Search**, **Archived**, **Refresh** | Change what the menu shows |
| **🤖 Show workflows**, **🤖 Hide workflows** | Include or hide workflow conversations |
| **Previous**, **Next** | Turn the page. They appear with more than six conversations |

🟢 means working, 🟡 waiting for your answer, 🔵 open in Discord, ⚪ not open and
📦 archived.

When the bot is connected, changes in Sessions and CX commands normally appear
within about ten seconds. Renaming updates the menu and the open channel.
Archiving moves the conversation to **Archived** and removes its channel.
Restoring brings it back to **Active**. Open it to create a channel again.

The menu hides workflow conversations by default and shows how many it hid in
the footer. Your own conversation stays visible when you start a workflow.
Tap **🤖 Show workflows** beside **Archived** to include the assistants working
on an issue or local task in an added project. The choice applies to search
and archived conversations and survives a bot restart.

If your environment store can serve several projects, the menu only shows
workflow conversations when it can match the starting user conversation to
the added project. Workflows started directly from a shell can therefore
stay hidden.

Look for 🤖 and the issue number or task name. If cleanup removed the name,
the menu says **Workflow**. While a workflow is in progress, follow it in
**🔒-workflows**. You can open, rename, archive or delete its conversations
once it finishes and releases them. Older conversations stay available while a
workflow starts another conversation. If the bot cannot yet tell who owns a
new conversation, it waits briefly. If it asks you to try again, wait a few
seconds and repeat the action.

<a id="work-in-a-conversation"></a>

## 📱 Work in a Conversation

Write a message, as in the terminal. You can add images up to 5 MB and text files
up to 512 KB. The assistant can also [send you files](#files). A message that you send while the assistant works reaches it during
its work.

- **Progress.** One message shows the current step. **Details** lists the steps. The
  message moves down when the assistant writes something.
- **Stop.** The assistant stops and keeps the conversation. If it does not react
  within 10 seconds, CX ends a phone-only assistant. Your next message starts it again.
- **Notifications.** Discord notifies you about the final reply, a question or an
  error. Everything else is silent.
- **Gray boxes.** A gray box is a copy of something that was said elsewhere: in the
  **New** form, on your computer, or earlier in the conversation. Everything else is
  live.
- **Questions.** Tap an answer or type your own. Each button works once.
- **Long output.** Long code blocks and very long replies arrive as files.
- **Agents.** Each agent of the assistant works in its own thread.
- **Background work and usage.** After a reply, a silent note at the end of the channel
  shows what still runs and how much is used. See
  [Background Work and Usage](#background-work-and-usage).

| Command | Does |
|---|---|
| `/new`, `/open` | Start or find a conversation |
| `/rename TITLE` | Rename it in Discord and CX |
| `/model` | View or change the model and reasoning effort for this conversation |
| `/stop` | Stop the current work |
| `/history` | Show the last messages again |
| `/pin` | Keep the channel, or let it expire again |
| `/close` | Remove the channel and keep the conversation |
| `/archive` | Archive the conversation and remove the channel |
| `/workflow ISSUE` | Start an [issue workflow](WORKFLOWS.md) |
| `/timer` | Send a text to this conversation at regular times. See [Timers](#timers) |
| `/status`, `/refresh` | Show running work and the usage of your accounts, or refresh the menu |
| `/update` | Look for a new version of CX and [install it](UPGRADING.md#update-from-discord), or switch automatic updates on or off |

In an existing conversation, use `/model` to see the current settings. Choose
a model from the active account, then pick an effort level if the model offers
one. Each selection takes effect on the next turn. The same private message
shows what the assistant accepted or why it refused. A reply already in
progress continues. Reopen `/model` to refresh the choices after a change on
your computer.

CX remembers accepted choices for this conversation across idle shutdowns,
bot restarts and switches between devices. Account defaults stay the same.
An open Codex terminal can share changes during a reply. In an open Claude
Code terminal, wait for the reply to finish and close any dialogs first.
CX uses the terminal's session-only pickers, so you may see fewer models.
Each picker leaves a line in the terminal, so CX opens as few as it can.
It temporarily stashes a draft while using the pickers. If Claude asks to
reread the conversation for the selected model, CX confirms the switch and
warns you that the next reply will take longer and use more tokens. CX cancels
unexpected questions. If CX cannot verify the terminal or its controls, make
the change on the computer.

<a id="files"></a>

### 📎 Files

**From the assistant.** Ask for a file, for example *send me the plot as PNG*. The
assistant puts a line such as `[[file: out/plot.png]]` in its reply, and the bot attaches
the file instead of the line. This works with Codex and Claude Code, in an open session
and phone-only. If an assistant says that it has no Discord sender or cannot attach files, its
session is older than the last update, or your `config.toml` has [a text of your
own](UPGRADING.md#your-own-text-for-codex). Tell it about this line, or open a new session.

| Rule | Detail |
|---|---|
| Where from | The project, folders that you added to the session, a mounted remote folder, and `/tmp`. A link that leads elsewhere is refused |
| Never | Files that CX uses for tokens and accounts, files named like keys or passwords (`.env`, `*.pem`), and files that contain a known secret or text that looks like a token |
| How much | 10 files in one reply, and 10 MB for each. A server with boost level 2 or higher takes 50 MB |

If a file is not sent, the channel says why. Like every message, a file is stored by
Discord. The check for secrets cannot catch everything.

**From you.** Text files are part of your message. For an open Claude Code session, CX
saves a long text, or one with tabs, inside the container and tells Claude where it is.
The copy is gone when the session ends. Claude still knows what it has read.

<a id="background-work-and-usage"></a>

### 🔄 Background Work and Usage

A finished reply does not mean that nothing happens any more. The note at the end of
the channel lists what still runs:

> 🔄 **Still running in the background**<br>
> • Wait for the build · started 3 minutes ago<br>
> • Review the code · started 1 minute ago<br>
> 📊 Context 122k of 1M (12%) · 5-hour limit 94% left, resets 4:10 AM · weekly limit 85% left, resets January 3

- **Background work.** Shell commands and agents that the assistant left running, and local
  issue workflows. For an open Claude Code session also the number of prompts that it
  scheduled. A task disappears when it ends. Claude Code then continues by itself. In a
  phone-only conversation with Claude Code, **Stop it** ends the background work. In all
  other cases, ask the assistant to stop a task.
- **Context.** How much of this conversation the model reads again with each message.
  The assistant can shorten a conversation before the context is full.
- **Limits.** How much of your account's limits is left, and when they reset. With 25% or
  less left, a limit gets a ⚠️. Accounts with an API key have no such limits.

There is one note at most. It moves instead of repeating, and the *Working* message shows
the same during a reply. The note appears after the first reply in a phone-only
conversation or when a session is joined. It goes away when CX leaves the session. While the
channel only follows an open Claude Code session, the message **Open on your computer** lists
the tasks. Codex reports them only to a session that is joined. If you stop a task of an open
Claude Code session on the computer, the list changes with the next reply.
Terminals that you opened before the update to 2.6.3 show no background work.

<a id="timers"></a>

### ⏰ Timers

A timer sends your text to the conversation at regular times, as if you wrote it there.
For example, *check every hour whether the job is done*. Unlike the scheduled tasks of
Claude and ChatGPT, it works with your project, your environments and your SSH connection.

- **Create one.** `/timer when: every hour text: Check whether the job is done`. Use an
  interval such as `30m`, `every 2 hours` or `3 days`, or a time such as `8:00`,
  `weekdays 8:30` or `mon, thu 6 pm`. Times are those of your computer. The shortest
  interval is 10 minutes.
- **Change one.** `/timer` without anything lists the timers of the conversation. There
  you can pause, resume and delete them.
- **Notifications.** Discord notifies you after every run. With **Only if there is
  something new**, the assistant answers *NOTHING NEW* when nothing changed, and that
  reply is silent. The assistant decides what is new.
- **Costs.** Each run is a message and uses the limits of your account.

A timer never interrupts and never piles up:

- If the assistant is busy or waits for an answer, an interval run is left out. A run at a
  fixed time waits for up to an hour.
- If the conversation is open on the computer, the text goes into that session. If CX
  cannot join it, the run is left out. CX never ends a terminal for a timer.
- After your computer or the bot was off, or Discord was not reachable, at most one missed
  run follows.
- After three failed runs in a row, the timer pauses and says why. It also pauses when
  the terminal of an SSH session was closed. Write a message first and choose how to go on.
- Timers need the channel. If you remove it or archive the conversation, they wait until
  you open it again. A channel with a running timer does not expire. Deleting the
  conversation deletes its timers.

The channel description shows the title, the project folder, the computer, the
assistant with its account, the conversation ID and the command to continue the
conversation in a terminal.

You can also rename the channel itself. Channel names have no capital letters, so
use `/rename` for an exact title. Discord limits how often a channel can change
its name, so a new name can appear with a delay.

The assistant has the same permissions as in a terminal. It works inside the CX
container, with the project that you chose.

<a id="follow-work-from-the-computer"></a>

## 👀 Follow Work from the Computer

**Join an open Codex or Claude Code session.** After `cx discord setup`, open a new CX terminal
and write in its conversation channel. If you open the terminal again later, or restart
the bot, CX joins the session again by itself within a minute. Codex takes messages and images even
during a turn. Claude Code waits until the turn finishes, and the channel says so.
You can keep typing on the computer. Your draft, background work, temporary files and SSH connection
stay there. A **Joined** message offers
**Take over** if you want to switch to phone-only use.

For Claude Code, CX puts your draft aside before pasting and submitting your
message. Claude restores the draft automatically. A grey prompt suggestion
in an empty input is replaced by the message. If you have already stashed
a draft, leave the input empty. Spaces do not matter. With both a stash and a second draft, Discord
explains the delay and waits. Close any open dialog to continue. Send ordinary
text or images. CX rejects commands such as `/clear`, `!pwd` and `exit`.

While joined, Discord shows prompts from the computer, what the assistant writes
between its steps, replies and progress. With Claude Code, words between two steps
can appear a moment after the next step has started. Hidden thinking stays out.
Computer work is silent except for questions and approvals. Replies to your
Discord messages keep their usual notifications. That includes the reply after a
background task that Claude Code started for your last Discord message. Answer on either device.
The first answer counts and closes the request. Answer secret questions only
on the computer. **Stop** interrupts just the running turn. Use `/permissions`
in the terminal to change permissions. Codex keeps your choice when you
start, resume or fork a conversation there.

CX checks that exactly one terminal displays this conversation with the same
project and account. Switching conversations ends the link, including Claude
Code’s `/clear` and `/resume`. While a Codex `/side` conversation is open, CX
pauses joining. Close it before sending the
next message to the main conversation. Closing the terminal leaves the next
message to the normal handoff checks below. If the link to Claude Code
expires, Discord reports messages that never reached the terminal. Your
next message tries to rejoin. Check the conversation before resending
anything marked as unknown.
Use `cx discord join` to see the setting, `cx discord join off` to disable it or
`cx discord join on` to restore the default. The change applies to new terminals
and the next message. Reopen the terminal after enabling it.

**Follow without joining.** Keep a channel open to follow the computer before
writing, with sharing off or when joining is unavailable.

- **Messages.** Your prompts, each finished reply and what the assistant writes between
  its steps appear in gray boxes, normally within 30 seconds and without a sound.
  Tool output, hidden thinking and unfinished text stay out.
  If more than 20 messages are new, **Load earlier** offers the rest.
- **Status.** One message says that the conversation is open on your computer and
  when it was last active. CX updates it at most once a minute and closes it when
  the terminal ends or you take over.
- **Questions.** If the assistant asks you something, Discord notifies you once.
  Reopening the channel does not repeat a pending Claude Code alert.
  Answer on the computer, or write in the channel and tap **Take over**. A question
  inside an ordinary reply does not notify you.

After `cx discord setup`, new Claude Code terminals load a session-only plugin,
even if you start the bot later. It reports questions as Claude asks them,
even if Claude saves them only with your answer.
It leaves your settings, hooks and other plugins in place. Only a joined channel
can send your answer or one-time approval.
CX removes the private question text after the answer or terminal exit. If your
organization disables hooks, CX can alert only when the question reaches history
while it is still open.

Following without joining never types into the terminal. After a restart of the bot or
an outage of Discord, the messages that you missed follow in the same channel. If CX
is not sure about a message, it waits until the terminal closes and then adds it from
the saved history.

<a id="switch-between-phone-and-computer"></a>

## 🔄 Switch between Phone and Computer

For phone-only use, choose **Take over**. For the most complete transfer,
open a saved conversation in [Sessions](SESSIONS.md) and keep that terminal open.
A new Codex conversation also works when only one terminal matches its creation
time and it is the only new conversation from that launch. When several launches
or conversations could match, CX asks before continuing without the connection
and launch options. If the launch may have restricted permissions, CX holds
your message. Resume the exact conversation on the computer with its original
options and try again.
If the terminal closed before Discord first found a matching conversation,
CX still checks whether you would lose SSH. If you closed a local terminal
and nothing is missing, write in the channel to continue directly.

Use `/status` to see local workflows and background tasks. After ten idle
minutes the bot checks for active workflow consumers and workers, including
detached consumers, and Codex background terminals. They keep the session
open until they finish. An unrelated detached process might end at idle
shutdown. If Docker cannot confirm which workflows are running, the bot
keeps the session open and tries again later. The switch card warns you
when it cannot check. A workflow in its own service continues after you exit CX.

- **Computer to phone.** Write in the channel. Read the card before tapping
  **Take over**. The card names local workflows that would stop. CX stops
  the local assistant container, including background
  tasks and watches. Unsent terminal drafts disappear. The terminal shows
  **PHONE**. On a connected session the same SSH shell keeps its directory,
  environment, allocation, command IDs and mounted folder. A running remote
  command can finish during the switch. Poll its ID instead of starting it again.
- **Phone to computer.** After the reply finishes, press **Enter** on PHONE
  or run the command from the channel description in a new terminal. You can
  bring an open question back with you. Local background commands, watches
  and agents end with the Discord container. CX copies eligible `/tmp` files
  and lists the ended tasks or their count in one silent channel message
  and in the assistant's switch notice. The original terminal keeps its SSH
  connection, shell and remote commands. A separate SSH terminal needs a new login.
- **If a workflow is interrupted**, check Sessions or the workflow channel.
  Inspect `cx workflows status ID` before [recovering](WORKFLOWS.md#stop-and-continue).
- **If PHONE stays open**, check the reason. Wait for the reply or use **Stop**
  in Discord, let queued messages reach the assistant, or let the current
  switch finish. Requests waiting for your decision stay in the channel.
  You can return while the bot retries a reply or card update. Each press
  of **Enter** checks again. If the assistant exits
  with an error on return, CX shows its exit status and keeps the terminal and
  connection open. CX never repeats your last message or remote command.
- **Missing connection.** A closed, disconnected, older or unidentified terminal
  cannot share its shell. The card offers **Take over** without that state or
  **Leave it** to keep work on the computer. If only SSH disconnected, CX
  still copies scratch files and keeps the matching terminal open for return.
  The bot never logs in. If a login
  or other interaction is needed, use **Ctrl-] r** on your computer, complete
  it there and press **Ctrl-] c**. Never put a password or MFA code in chat.
- **Interrupted switch.** A waiting message has not been delivered. Use **Try
  again** to continue or **Leave it** to discard it. If CX reports an unknown
  outcome, inspect history and remote results before deciding what to do.
  CX never automatically repeats uncertain requests.

Inside a terminal you can switch to another conversation, for example with `/resume`.
CX cannot see which one. If a conversation changed while such a terminal was
running, the bot asks before it continues. With several terminals it does not guess
which one to end.

<a id="what-comes-along"></a>

### What Comes Along

CX remembers added files and folders, the GitHub token file location, SSH mount
mode and the SSH MCP choice for a matched launch. If a file disappears the bot
warns you. The token stays out of the continuation command. On a switch the
assistant receives a system notice separate from your message.

Codex can carry its model, profile, reasoning effort, sandbox, approval policy
and supported configuration overrides such as `model_provider`. When resuming,
CX adds the container paths of mounted folders and native `--add-dir` folders
to `sandbox_workspace_write.writable_roots` from `config.toml`. If a profile or
`-c` overrides that list, CX adds the folders to the override instead. The
sandbox mode stays in effect. Claude Code can
carry its model, fallback model, effort and permission mode. CX uses the last
recorded value for each setting in Codex turn contexts or Claude main conversation
records, even when a long tool response follows. Claude side conversations
do not change your settings. If you started Claude with the CX default
permissions, you can still return to that mode after accepting a plan on
either device. An explicit launch mode keeps its original limits.

When you return with a new computer command, put CX `--add-dir` and
`--add-file` before the `--` separator to add folders and files. CX keeps
the previous mounts first and includes the additions on your next switch
to Discord. Claude asks you to trust each new external folder on the computer.
Set `CX_GH_TOKEN_FILE` on the new computer command to add or replace the
GitHub token file for both devices. CX stores only the file path. Pressing
**Enter** in the original terminal reuses the saved mount and token file paths.

You can also add a Codex profile
if the conversation has none. CX keeps stricter sandbox and approval limits.
If you specify a different profile for a conversation that already uses one,
CX stops the return because it cannot safely combine two profiles. Retry
with the continuation command from Discord. Claude Code adds any new
`--disallowedTools` rules to the existing list. These limits also apply
the next time you switch to Discord.

Codex 0.180 supports the legacy `untrusted` approval policy through the
Discord app server, but its interactive CLI rejects it. If this policy applies,
pressing **Enter** leaves the conversation on Discord and shows a warning
on the computer. CX will not substitute a less restrictive policy.

Codex keeps the working directory selected with `--cd` or `-C` and the
additional writable directories selected with `--add-dir` after the CX
`--` separator. These paths refer to locations inside the container.
Relative additional directories start from the selected working directory.
Use CX `--add-dir` before the separator to mount a folder from your computer.

Codex keeps live web search (`--search`) and local model selection (`--oss`
with `--local-provider ollama` or `--local-provider lmstudio`). If you chose
the provider interactively, CX checks the conversation header. If it cannot
identify the local provider, the conversation stays on the computer to
avoid sending your message to a different provider. Use `--local-provider`
together with `--oss` to select a local provider. Codex 0.180 ignores the
legacy `tools.web_search` key. CX lists it as missing and continues the
switch. The app server still enforces `--strict-config`.

The Codex app server cannot open a named profile directly. CX reads supported
settings from the selected account's `NAME.config.toml` and applies your
launch options over them. The computer still uses the profile name. If CX
cannot read the profile or preserve a restriction, continue on the computer.

CX remembers effort selected with Discord’s `/model`. It cannot recover an
unrecorded choice made only in the terminal or a one-time approval. Recorded settings
cannot lift explicit launch restrictions. CX identifies missing added folders
and files by name when possible. It lists options it cannot carry without
showing their values. When an omitted option could restrict the assistant,
such as inline Claude settings, CX leaves the conversation on the computer.

Keep important work in your project. CX tries to copy up to 256 MiB and 50,000
regular files from the container's `/tmp` in each direction. Links, sockets,
processes and executable permissions do not follow. If `/tmp` exceeds a limit
or the copy fails, CX copies nothing and a warning gives the reason:

- **Too large** names up to three of the largest folders directly in `/tmp`.
- **Too many files** names up to three folders with the most files.
- **Copying failed** covers everything else, such as a timeout.

The warning leaves out the folders if CX cannot measure them in time. Before the
next switch, move important files to your project and delete what you no longer
need. The new `/tmp` still disallows execution.

<a id="channels-expire"></a>

## 🧹 Channels Expire

A channel disappears after a week without use. The conversation is not archived or
deleted, and you can bring it back from the menu. Channels that are pinned,
working or waiting for an answer stay.

Discord allows 50 channels in a category. When they are all used, the bot removes
the channel that you have not used for the longest time.

If you delete a channel yourself, the conversation stays too. To delete a
conversation for good, use the menu. The confirmation shows how many
conversations and workflows will go, including subagents and archived
participants. Check each issue or task and short ID. Confirm each unsaved
worktree or branch separately with **Discard**. Check any uncertain write
on GitHub before discarding its local record. **Keep it** cancels the entire
deletion.

The bot closes its own idle assistant after confirmation. Busy assistants,
pending messages and open terminals prevent deletion. If CX refuses, the
channel stays. **Delete for good** ends the listed open workflows, even
after a restart. You can delete directly without recovery commands. CX checks
for unsaved work after stopping them. **Keep it** leaves the workflows ended.
The bot removes associated channels and workflow cards even for
deletions started in Sessions or with a command. The bot waits for replies,
queued messages and open questions to finish, then checks again. It catches
up after a restart or when Discord access returns. If the connection drops,
the bot waits for missed messages before removing a channel. Hiding a conversation,
changing filters or losing access to history never requests deletion.
For older deletions without a receipt, the bot checks the full history
and the exact ID more than once before removing a channel.

<a id="follow-issue-workflows"></a>

## 🤖 Follow Issue Workflows

Use `/workflow 42`, or ask the assistant to implement the issue with
`cx-workflow`. The **🔒-workflows** channel has one card per issue with the state, the
pull request and the time. **Pause** and **Cancel** control the workflow. The bot
creates this channel with the first workflow, and it never expires.

You get a notification when it ends or needs you: in the conversation where you
used `/workflow`, or in the workflows channel if you started it elsewhere.

**Look after a queue.** Tell the assistant to work on a board or a list of issues without your
input. It starts the queue itself, and you have nothing to run on your computer. CX then keeps
the issues moving and writes here when it needs you. See
[Keep a Queue Moving](WORKFLOWS.md#keep-a-queue-moving).

**Answer a question.** The notification contains the question. Tap **Answer** and write
what you decide. The workflow continues with it, and each new question notifies you
again. A text answer cannot approve sensitive files or raise a limit. If CX asks about
sensitive files, tap **Allow This File** instead. CX shows you the exact paths and asks once
more. For other limits, the card says that you need your computer. See
[Answer a Question](WORKFLOWS.md#answer-a-question).

<a id="when-something-goes-wrong"></a>

## 🩺 When Something Goes Wrong

```bash
cx discord status
cx discord logs
```

| You see | What to do |
|---|---|
| The bot is offline | Run `cx discord status`, then `cx discord start` |
| *Turn on Message Content Intent* | Change it on the Bot page, then start the bot |
| *CX restarted while it worked on your last message* | Read what was saved. Send the message again only if it had no effect |
| *You sent this while CX was offline* | The message is older than 15 minutes. Tap **Run it** or **Ignore**. Newer messages run by themselves, in order |
| *This conversation may be open on your computer* | Tap **It is not open** if you are sure. Otherwise tap **Take over** |
| *This conversation is open on your computer* | Tap **Take over** or close it there |
| *The assistant could not start* | Your message was not sent. The reason follows. Sign in or build the image on your computer |

CX never sends a message twice by itself. If it cannot know whether the assistant
got a message, it says so. If Discord cannot be reached, replies and questions wait
until it can.

Sign in to accounts, SSH hosts and services on your computer. The bot does not ask
for passwords or codes.

<a id="how-the-bot-is-protected"></a>

## 🔒 How the Bot Is Protected

- It accepts one Discord user in one server. It ignores everyone else, other bots
  and direct messages.
- It connects to Discord. Your computer opens no port.
- `/update` installs only published releases of CX, and only after you tap **Install**. It checks them like `cx update`.
- Its category is visible only to you and the bot. An administrator of the server
  can see every channel.
- The token stays in the service on your computer. It is never in a container, a
  command line or a log.
- Known secrets and text that looks like a token are removed before posting. This
  cannot catch everything.
- Mentions in replies have no effect. A link whose text looks like another address
  shows its real target.
- `~/.local/share/cx/data/discord/audit.jsonl` records each prompt, command and
  button with its time, without the text.
- `cx discord stop` ends the access at once. You can also remove the bot from your
  server or reset its token.

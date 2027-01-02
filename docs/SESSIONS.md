<a id="sessions"></a>

# 💬 Sessions

[Handbook home](README.md) · [Getting Started](GETTING-STARTED.md) · [Accounts and History](ACCOUNTS.md)

A session is a conversation with Codex or Claude. The Sessions menu lists all of
them, from every project. Use it to resume, rename, archive or delete a
conversation, and to switch between several running ones.

Accounts of the same assistant share their conversations. A Codex conversation
always stays a Codex conversation, and a Claude conversation stays with Claude.

<a id="open-the-menu"></a>

<a id="open-sessions"></a>

## 🚀 Open Sessions

| From | Do this |
|---|---|
| Your terminal | `cx /path/to/project`, or `cx sessions select /path/to/project` |
| A running CX session | Press **Ctrl-]**, let go, then **s** |

`cx /path/to/project` opens Sessions after you choose an account. If you have no
conversations yet, CX starts a new one directly. If all of them are archived,
the menu shows the archived ones.

Options such as `--model`, `--sandbox` and `--ask-for-approval` still open the
menu. CX applies them to a new conversation and to one that you resume with the
same assistant.

### When CX Skips the Menu

CX starts the assistant directly when you say exactly what to run: a prompt,
`exec`, a session ID, `--last` or Claude's `--continue`. The menu also needs a
terminal and Python 3.11+ on your computer. It is not available when you set
`CX_CODEX_HOME`.

<a id="find-and-manage-a-conversation"></a>

## 💬 Find and Manage a Conversation

The menu starts with your active conversations, sorted by name.

| Key | Action |
|---|---|
| Up / Down, Page Up / Page Down, mouse wheel | Move the selection |
| **Enter** | Resume the conversation. An archived one is restored first |
| **n** | Start a new conversation with the current assistant and account |
| **/** | Search by name, project, assistant or ID. The text of the chat is not searched |
| **r** | Rename. Enter saves, Esc cancels, Ctrl-U clears the field |
| **a** / **u** | Archive a stopped conversation / restore an archived one |
| **d** or Delete | Delete. **y** confirms, **n** or Esc cancels |
| **Tab**, then Left / Right | Choose a filter, then change its value |
| **Ctrl-O** | Show more or less detail per row |
| **F2** | Show or hide the internal reviewer and subagent threads of Codex |
| **f** | Refresh the list |
| **Esc** or **q** | Close the menu |

While you search, letters go into the search field. Enter resumes the selected
result, Esc ends the search input and Ctrl-U clears it.

### Filters

| Filter | Values |
|---|---|
| CLI | All, Codex, Claude |
| Status | Active, Archived, All |
| Sort | Name, Updated |
| Workflows | [All, Hide, Only](#filter-workflows) |

CX remembers the filters, the sorting and the detail for the next time.

### Marks in the List

Codex rows are light blue and Claude rows are orange. The bottom of the screen
shows the full ID of the selected conversation.

| Mark | Meaning |
|---|---|
| `*` | The conversation you are in |
| `[running]` | An assistant that keeps running in the background |
| `[internal]` | An internal Codex thread, shown with F2 |
| `[notice]` | A workflow update that you have not opened |
| `Queue 1a2b3c4d · …` | All issues of a [queue](#read-the-rows), with what needs a look first |
| `Untitled Session [1a2b3c4d]` | A conversation without a name |

Two conversations can have the same name. Compare the assistant and the ID.

<a id="switch-without-losing-your-current-draft"></a>

<a id="switch-without-losing-your-draft"></a>

## 🔄 Switch Without Losing Your Draft

1. Open Sessions, select a conversation and press Enter.
2. CX keeps the current assistant running in the background and opens the other
   conversation.
3. To return, select the row marked `[running]`. Its screen and your unsent
   draft are still there.

A background assistant can finish its work, but only the assistant on the
screen receives your keys. Switching never sends your draft and never interrupts
an assistant.

CX resumes with your current account. If the conversation belongs to the other
assistant, choose one of its accounts. The provider can refuse to resume a
conversation that another account started.

A new conversation can appear as `Running Codex session` until CX knows its ID.
Use this row to return to it. Do not open the same conversation from a second
row. You cannot rename, archive or delete it while it is listed this way.

### Switch in SSH Mode

Press **Ctrl-] c** first, so that the assistant is on the screen. CX refuses to
switch during the SSH login, while you use the SSH terminal and while a remote
command runs. Wait for the command, then try again. An idle Slurm allocation and
the SSH connection stay open when you switch. All conversations in this CX
window share one server shell.

### Exit an Assistant or CX

- **To end one assistant,** exit it with its own command. Sessions opens again.
  If you started CX with a prompt or an ID and nothing else runs, CX exits.
- **To exit CX,** press **Ctrl-] q**, or close Sessions when no assistant is
  running. In SSH mode, closing Sessions returns you to the SSH terminal.

Exiting CX stops the assistants and workflows running inside these sessions.
Workflows in their own containers continue. If a local workflow was interrupted,
open its notice and [check its status](#control-a-workflow) before recovery.

<a id="archive-and-retrieve"></a>

<a id="archive-and-restore"></a>

## 💾 Archive and Restore

Press **a** to archive a stopped conversation. Nothing is deleted. To find it
again, change the Status filter to **Archived** or **All**. Press **u** to
restore it, or Enter to restore and resume it.

- Exit a running assistant before you archive its conversation.
- If restoring fails, CX shows the error and does not resume.
- Codex uses its own archive, so the change also applies there. For Claude, only
  CX knows about the archive. Claude's own history still lists the conversation.

<a id="rename-or-delete"></a>

## 🧹 Rename or Delete

**Names** can have up to 200 characters. They stay the same after restarts, new
messages and imports, and all accounts of that assistant see them. See
[Session Names and Menu Safety](ACCOUNTS.md#session-names-and-menu-safety).

While a workflow starts, you can still open and rename ordinary conversations
that CX can verify are older than the start. If CX cannot yet tell who owns a
conversation, try again in a few seconds.

**Deleting is permanent and affects every account of that assistant.** Press **d**
on a conversation, check what CX lists, and confirm. You cannot delete a running
conversation. You can also delete by ID in your terminal:

```bash
cx sessions remove SESSION_ID
cx sessions remove SESSION_ID --agent claude     # if both assistants use this ID
```

If another Claude assistant is running, the row disappears at once, but CX
deletes the files after all Claude assistants have exited. Claude's own history
can list the conversation until then. Do not resume it there.

<a id="delete-a-conversation-with-everything-beneath-it"></a>

### Delete a Conversation with Everything Beneath It

Deleting a main conversation also deletes its subagents and every issue workflow
that was started from it. That includes the queues that it handed over, as the tree shows them:

- the conversations of the workflow, also archived ones
- its worktree, its local branch `cx-workflow/ID` and its stopped container
- its records and saved files, and its cards and channels in Discord

Everything on GitHub stays, and so do your own files and branches and the workflows
that you started elsewhere.

**To delete only a workflow** and keep the conversation, press **d** on the row of
the workflow, or run `cx workflows remove ID`. This also works if its main
conversation is already gone.

### What CX Asks First

CX lists the workflows and marks open ones. Decline to leave everything as it
is. Confirm once to end them all and delete the selection. This works even
after a restart, with no recovery or cancellation commands. CX then checks
the final work and asks separately before discarding

- changed files in a worktree
- commits of the workflow that are not on GitHub
- a change on GitHub whose result CX does not know. Check it there first

**If you keep one of them, CX deletes nothing. Workflows stay ended.** Files that Git ignores, such as
`node_modules`, do not count and go with the worktree.

In a script, CX deletes a conversation without workflows at once. If there are
workflows, it prints the list and deletes nothing. Add `--yes`, and `--discard ITEM`
for each of the items above. With `--yes` CX can end a stopped workflow. To
end a live one in a script, also pass `--end-running`. Check the printed items
before supplying their exact IDs.

### If CX Refuses or Stops

| Situation | What to do |
|---|---|
| The conversation is open | Close it on the computer or in Discord |
| A workflow is running or was interrupted | Press **d** on its row or the starting conversation. Review which workflows will end |
| An unsafe entry in the workflow folder is named | Follow the step in the message, then delete again |
| The deletion was interrupted | Delete the same conversation or workflow again. CX removes the rest |
| The row is gone, but files are left | Run `cx sessions remove ID` again. The next deletion also looks for such files |
| A Claude deletion stays queued | Close all Claude assistants, then run `cx sessions cleanup-claude --agent claude` |
| Only the row of a workflow is left | Press **d** on it. CX removes the row and a leftover container, and no conversations |

CX never repeats a deletion by itself if it does not know the result.

If you use [Discord](DISCORD.md), the bot normally shows changes from Sessions
and CX commands within about ten seconds. Names change in both places.
Archiving removes the channel, and restoring lets you open it again from the
menu. Confirmed deletions remove the affected channels and workflow cards.
The bot waits for outstanding messages, questions and replies, then checks
again. It catches up after downtime and keeps channels when history is
unreadable or a conversation is only hidden.

`cx accounts remove NAME` removes an account and keeps its conversations. See
[Remove an Account](ACCOUNTS.md#remove-an-account).

<a id="calls-between-sessions"></a>

## 📞 Let Sessions Call Each Other

Two sessions can talk to each other, also from different projects and between Codex and Claude
Code. That helps if one session builds a tool and another one uses it. You say what the call is
about, and the sessions exchange messages until they have found the answer:

> Call the session of my-app and find out together why its queue stops.

- **Name the other session by its folder.** A name belongs to one folder for good. If another folder
  is called the same, its name also has the folder above, such as `work-my-app`. If several sessions
  of a folder are open, the assistant sees their titles and asks you if it is not sure.
- **The other session learns about it** through its Discord channel, if you use the
  [bot](DISCORD.md). It wakes the conversation for new messages, unless it is at work or already
  waits for one. If nobody reads a message, it tries three times, half an hour apart. Without a
  channel, tell the other session once: *Answer the call* and the code that the first one shows.
- **You always have the last word.** A message is information from another assistant and never a
  permission from you. If a session needs a decision, it asks you in its own conversation.
- **It stays on your computer.** The messages go through CX and not through GitHub or the
  internet. A session only sees its own calls. Of other projects, it sees the names of their open
  sessions, the titles of their conversations, and what they write to it. Values that look like
  tokens are removed.
- **It uses your limits.** Each message is a turn of an assistant. A call takes up to 300 messages or
  4 MiB, and ends after a day without a message. A project can have five open calls. CX keeps an ended
  call for a week, and at most 20 calls of a project.

The workers of [issue workflows](WORKFLOWS.md) in their own container cannot call, because they read
what strangers write in issues. A workflow that a session runs itself, without `--background`, shares the
container of that session, so CX cannot fully keep its workers from it. Both sessions have to run
on the same computer with the same CX data directory.

On your computer, you can follow and end every call:

```bash
cx calls                 # all calls of the last days, and the sessions that are open
cx calls read CODE       # everything that was said
cx calls end CODE        # hang up, or --all
cx calls off             # no session can call any more. Allow it again with: on
```

Inside a session, `cx-call --help` lists the commands for assistants.

<a id="workflow-groups"></a>

<a id="follow-workflows"></a>

## 🤖 Follow Workflows

An [issue workflow](WORKFLOWS.md) uses several conversations: a coordinator,
implementers and reviewers. Sessions groups them in a tree, so that they do not
fill your list. It shows the workflows of all your projects.

```text
› − Plan the next release                  │               review · running · 0:12:31
      [CX-WORKFLOW] issue-42               │   coordinator · review · running · 0:12:31
        [CX-WORKFLOW] implementer 3f2a91c0 │ implementer · review · completed · 0:12:31
```

The top row is the conversation that started the workflow. If CX does not know
it, or if it is not in the same Status view, the top row is the task itself.
Below it are the coordinator and then the workers.

| Key on the top row | Action |
|---|---|
| **Space** | Open or close the tree |
| **+** / **-** | Open / close the tree |

Trees start closed. A search opens the trees that match.

**A queue has one row** for all its issues. It names what needs a look, what is in progress, and how many wait or have ended:

```text
› − Plan the next release                                            │ open · 5:12:31
    + Queue 51016394 · #35 Login in progress · 2 waiting · 1 ended   │ open · 5:12:31
```

It stands below the conversation that handed the queue over, also while the queue runs without that conversation. Space or Enter
opens its issues, and each of them opens in the same way. If only one issue is left to show, it stands there without the row of the queue.

**Ended workflows leave the *Active* view** as soon as you have opened their notice, and otherwise after a day. Status *All* and a
search still find them. The short conversations in which an assistant decides a question of a queue are not saved any more. Those
of earlier versions are hidden like internal threads, and **F2** shows them.

### Filter Workflows

Press **Tab** until **Workflows** is selected, then Left or Right:

| Value | Shows |
|---|---|
| **All** | Conversations and workflows. This is the default |
| **Hide** | Your own conversations only, including those that started a workflow |
| **Only** | Workflows and their sessions only |

The other filters and the search still apply. CX puts `[CX-WORKFLOW]` in front of
workflow names on the screen, so you can also search for that text. The label is
not part of the saved name.

### Read the Rows

Each row shows the role, the phase, the last reported status and the time since
you authorized the workflow. The clock stops when the workflow is paused, needs
recovery or has ended. A dash means that no time was recorded. An unfinished
workflow without a task name is shown as `stale` and does not count as running.

The status is the last one that the workflow reported. It does not prove that
the workflow is still running.

### Open Details and Output

| Enter on | Opens |
|---|---|
| The conversation that started the workflow | The conversation, as usual |
| The task or the coordinator | Details: status, summary, participants and recovery hints |
| An implementer or reviewer | Its latest output, read-only. It refreshes about every two seconds |

Output is shortened, and known secret patterns are removed. Treat it as private
anyway. Some workers have no separate output. Press **q** or Esc to go back.

`[notice]` marks an update that needs your attention, such as a question.
Opening the details marks it as read. It does not answer the question.

You cannot archive, restore or delete the conversations of an unfinished
workflow, neither in the menu nor with `cx sessions remove`. After a successful
issue workflow, CX archives them. Set Status to **Archived** or **All** to find
the tree.

### Control a Workflow

In the details view, **p** pauses the workflow and **c** cancels it.

> **Both keys act at once, without a second question.** You cannot resume a
> cancelled workflow. Its worktree, uncommitted changes and draft pull request
> stay.

Closing the view does not stop a workflow. It runs in its own container and
continues as long as your computer and Docker run. To resume it, or to control
it without the menu, use your terminal:

```bash
cx workflows list /path/to/project
cx workflows status WORKFLOW_ID /path/to/project
cx workflows pause WORKFLOW_ID /path/to/project
cx workflows resume WORKFLOW_ID /path/to/project
cx workflows cancel WORKFLOW_ID /path/to/project
```

The commands need the full ID. The details view shows it, and so does
`cx workflows list --json`.

If the status is `needs-recovery`, do not start the work again. Follow
[Issue Workflows](WORKFLOWS.md) to check what happened and recover.

### Change the Brief of a Paused Workflow

The brief is the task description that the workflow follows. You can change its
objective, scope, exclusions, constraints, acceptance criteria and decisions.
The workflow has to be paused, and you have to be in the same project and
account.

1. Open the details and press **t**. Enter the full path of a new file on your
   computer, without `~`. CX writes the current brief there and never overwrites
   a file.
2. Edit the file outside Sessions. Do not put logins or tokens in it.
3. Press **r** and enter the same path. This only shows the changes.
4. Read every page with **n** and **p**. The terminal needs at least 40 columns
   and 14 rows.
5. Press **a**, then **y** to authorize the change. Esc discards it.

The path is on your computer in SSH mode too. The workflow stays paused, and
earlier approvals and check results no longer count. Resume it from your
terminal.

If CX reports an unknown outcome, check the status before you try again. For
other changes, use `cx workflows revise`. See [Issue Workflows](WORKFLOWS.md).

<a id="shortcut-help"></a>

## 🆘 Shortcut Help

Press **Ctrl-]**, let go, then **?**. This works everywhere in CX, also during an
SSH login or while a command runs. In Sessions, the help also lists the keys of
the menu. Scroll with the arrow keys, Page keys or the wheel.

Esc closes the help and brings back your screen, draft, filters and search.
Opening the help never sends input and never interrupts a command. A plain `?`
is ordinary text.

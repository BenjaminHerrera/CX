# Sessions

[Handbook home](README.md) · [Account setup](GETTING-STARTED.md#choose-your-first-account) · [History reference](ACCOUNTS.md)

An **account** holds one CLI's credentials and settings. A **session** is a
conversation. Codex profiles share Codex history; Claude profiles share Claude
history. A Codex conversation remains a Codex conversation when resumed with
another account. CX does not convert conversations between CLIs or override
provider ownership restrictions.

## Open the Menu

Normal managed interactive launches open Sessions after account selection.
Ordinary options such as `--model`, Codex `--sandbox` / `-s`, and
`--ask-for-approval` / `-a` keep this routing. Sandbox and approval policies
are retained for New Conversation and same-CLI resume. Successful empty discovery
starts a new conversation; archived-only history opens the Archived view.
Discovery failures stay visible, with `f` to retry discovery or `n` to
deliberately start fresh.

Inside an interactive managed CX session, press **Ctrl-]**, release it, then
**s**. This works in local and SSH mode. From your host terminal:

```bash
cx sessions select /path/to/project
cx sessions select /path/to/project --agent claude --account work
```

Managed bare `resume` and `--resume` also open Sessions. Explicit session IDs
retain native CLI resume behavior. The menu requires host Python 3.11+ and an
interactive terminal; it is not enabled in redirected tasks or legacy
`CX_CODEX_HOME` mode.

## Shortcut Help

Every CX header uses `VIEW[/account]  --  Ctrl-] ?: Help Menu`, for example
`CODEX/personal  --  Ctrl-] ?: Help Menu` or
`Sessions  --  Ctrl-] ?: Help Menu`. Press **Ctrl-]**, release it, then **?**.
The help hint is the only shortcut in the header; Help Menu contains the
complete controls, including Sessions editing and confirmation keys.

Help works in list, search, rename, deletion confirmation, account selection
and error states. Esc closes help and restores your filters, selection, unsaved
name/search text, previous pane, scroll position and draft. Repeated requests
keep one help view. Arrows, Page keys or the wheel scroll the reference. Bare
`?` remains ordinary input, and pasted text cannot open help.

SSH authentication and busy/disconnected states do not prevent opening help.
It does not reconnect, change readiness, submit input or interrupt commands.
Help uses an alias-reference style: a yellow banner, yellow section rules,
black-on-yellow shortcut badges with one space on each side and aligned yellow
descriptions. Only keybindings appear in the reference. The view/account
identity stays visible; Esc restores the original header color. Narrow
terminals shorten the label/help text while retaining `Ctrl-] ?` when it fits.
History offsets and temporary notices appear separately in the terminal footer
or the relevant view body, never in place of the help hint. Native CLI headers
are controlled by Codex/Claude and are unchanged.

## Find and Manage a Conversation

The blue Sessions screen shows the current account, persistent session names,
project context and IDs. Names do not change to the newest chat message.
Unnamed sessions have a neutral `Untitled Session [short-id]` label. Equal
names remain separate conversations; check their CLI and ID.

| Key | Action |
|---|---|
| Up / Down, Page Up / Page Down, mouse wheel | Move the highlighted row |
| `/` | Search names, projects, CLIs or IDs; chat text is not searched |
| Tab, then Left / Right | Change CLI, Status, Sort or Workflows |
| Ctrl-O | Toggle comfortable/dense rows |
| F2 | Show/hide internal Codex reviewer/subagent threads |
| Enter | Restore an archived conversation if needed, then resume or restore its saved process |
| `n` | Start a new conversation with the current CLI/account and applicable launch options |
| `a` | Archive the selected stopped conversation |
| `u` | Restore the selected archived conversation without starting it |
| `r` | Rename; Ctrl-U clears, Enter saves, Esc cancels |
| `d` or Delete | Request deletion; `y` confirms, `n` or Esc cancels |
| `f` | Refresh the list |
| Esc or `q` | Close the menu |

While editing a search, letters go into the search field. Enter resumes the
highlighted result, Esc leaves search editing, and Ctrl-U clears the query.
Active/non-archived sessions are shown initially, sorted by name in compact rows.
CLI and last-updated metadata occupy a separate right-aligned area; narrow
terminals stack that area below the name. The metadata column fits the longest metadata string in the filtered list,
keeping vertical separators aligned across rows and pages without fixed excess
padding. It recalculates on filtering and resize, reserving room for names. Codex rows are light blue and Claude
rows are warm orange; the selected row also has a bold cursor.
Change the status control
to find archived sessions. F2 changes visibility only; it does not delete
internal threads or filter by their names.

The cursor marks the candidate row. A separate `*` marks a **known active
conversation in this CX instance**. A new native session can be labeled
native/new until CX has an explicit UUID; CX does not guess from recent messages.

## Switch Without Losing Your Current Draft

1. Open Sessions, highlight a conversation and press Enter.
2. CX keeps the current assistant running in a saved background session and
   immediately resumes the selected conversation, or restores its existing PTY.
3. Select a `[running]` row to return to its process, screen and unsent draft.

No manual `/exit` or Ctrl-D is required. Switching does not submit text or
interrupt the old assistant. Background assistants can continue their work;
only the selected assistant receives your keyboard input. Esc/`q` returns to
the prior assistant; after a failed resume it restores the saved assistant.
When switching CLIs, choose an existing compatible account in the menu.

Ordinary fresh Claude launches receive a native session UUID before startup.
When that conversation appears in history, selecting its row restores the saved
running process and draft.

An assistant whose native ID is unknown appears as `Running Codex session` or
`Running Claude session` when saved. This is a temporary PTY identity within
this CX instance, not a guessed native conversation ID. Use that row to return;
it cannot be renamed or deleted through the history helper. CX does not equate
it with a newly discovered native history row. Avoid opening the same
conversation again as a separate native resume.

In SSH mode, return to assistant focus with **Ctrl-] c** before switching.
Authentication, manual SSH focus and unfinished remote commands block switching
with an explanation. An idle ready allocation and the existing SSH connection
stay in place. Remote ownership is checked again at handoff; uncertain work is
never replayed. All assistants share the same serialized bridge, and background
output continues to update its own saved screen. A restored process retains its
existing context; a new resume receives current workspace and SSH guidance.

Saved processes live only until this CX instance ends. **Ctrl-] q** explicitly
exits CX, including from the menu, and stops all its assistants. To finish one
assistant, return to it and exit using its native controls. If others remain,
CX opens Sessions so you can select one. Running conversations cannot be deleted
from the menu, and saved Claude writers retain their history leases.

In SSH mode the remote shell is shared and runs one command at a time. While any
command runs on it, including one from a workflow worker, other commands get a
busy result and Sessions refuses to switch conversations. The running
conversation and its unsent draft stay intact; switch after the command finishes.
Workflow-owned conversations cannot be archived, restored or deleted from Sessions.

After successful [workflow cleanup](WORKFLOWS.md), use Archived or All to
find the coordinator and implementers. Expand the group to restore a conversation.
The explicit `on-success-delete` mode requests deletion and prevents restoration.

## Archive and Retrieve

Press `a` on a stopped conversation to move it from Active into Archived.
Use the status filter to select Archived or All, then search by title, project,
CLI, or full UUID. Press `u` to restore it to Active without launching an
assistant. Press Enter on an archived row to restore it and then resume with
the chosen account. A failed restore stays visible and never starts a resume.

Codex uses its native `thread/archive` and `thread/unarchive` operations.
Claude archive state is private CX metadata shared among its managed accounts.
Its transcript and native indexes stay in place, so Claude's own history can
still show a CX-archived conversation. Archive state survives CX restarts.
Archive and restore preserve UUIDs and saved titles. Running/saved assistants
and rows without a native ID must exit before archiving. Pending deletions
cannot be restored.

Press `n` from Sessions to start fresh. The current assistant, if any, is saved.
When a normally routed assistant exits, Sessions opens again. Esc/q exits
a local CX instance when no assistant is available to restore; in SSH mode it
returns to the existing remote pane. Ctrl-] q exits CX explicitly.

Explicit prompts, exec/print/piped runs, full resume UUIDs, `--last`, native
continue modes, authentication and maintenance commands keep their explicit
launch path. Legacy `CX_CODEX_HOME` launches retain native behavior. After a
login/status command finishes, launch CX normally to enter Sessions.

## Rename or Delete

CX names persist across restarts, later messages and imports, and are shared
by accounts of the same CLI. Renaming does not change a transcript's ID,
ownership or contents. [Naming details](ACCOUNTS.md#session-names-and-menu-safety)
describe the native metadata and CX name records.

Deletion is permanent for every account sharing that CLI's history. Read the
name, CLI and full UUID in the confirmation. A running active conversation
cannot be deleted. If another Claude assistant is open, deletion removes the
selected row from CX immediately and queues its disk cleanup. CX finishes the
cleanup after all managed Claude writers exit, or on the next session
maintenance call. Codex retains native writer and history-reference checks.
Queued Claude transcripts can still appear in Claude's native history until
disk cleanup finishes.

For removal by a known full UUID, close relevant sessions and run on the host:

```bash
cx sessions remove SESSION_ID
cx sessions remove SESSION_ID --agent claude
```

Use `--agent` if the same UUID exists under both CLIs. Profile removal is a
different operation: `cx accounts remove NAME` removes that profile while
preserving shared conversations. See [account removal](ACCOUNTS.md#remove-an-account)
and [session removal](ACCOUNTS.md#remove-a-session) for failure and recovery rules.


## Workflow Groups

`cx-workflow list` exposes durable task metadata with coordinator platform, status
and worktree. See [workflow lifecycle and ownership](WORKFLOWS.md).

Use Tab to focus **Workflows** after **Sort**, then Left or Right to cycle
through **All** (default), **Hide** and **Only**. Hide removes workflow groups
and their sessions. Only shows those groups and sessions, including sessions
identified by native ownership even when no group is available. CLI, Status
and search still apply. Search for `[CX-WORKFLOW]` to match the display label
on task titles and native session names. Renaming a session edits its native
name without adding the label to history.

Sessions groups workflows across projects in the selected data root. Each tree
starts collapsed to one line. The starting session stays at the top when CX
recorded its ID and it is visible in the same archive view. Otherwise a task
header takes its place. Coordinators appear two spaces in and workers four.
After successful cleanup, find the tree under Archived. Rows show the phase,
reported state and elapsed workflow time in hours, minutes and seconds.
Coordinators use the task name. Each participant shows the same workflow
clock, measured from authorization or the first recorded event. Paused,
recoverable and finished workflows stop at the last report. A dash means
timing records are unavailable. Unnamed unfinished groups appear as stale
with a short workflow ID and do not count as running.

On the top row, Space toggles the tree, + expands and - collapses. Search
reveals matching workers with their parents. Enter on a task header or
coordinator opens details. Enter on a worker opens a read-only view that
refreshes about every two seconds. It shows bounded, redacted assistant text
for that participant in the current action. Some native children provide no
separate output. Press q or Esc to return. Worker rows never resume a session
or forward keystrokes. The starting session retains its usual controls.

Optional Claude parent notifications expose `submitted`, `response-observed`
and finite expiry separately from Codex's completed-turn `received` evidence.
Reading a Sessions notice does not advance those native delivery states. See
[managed Claude owner delivery](WORKFLOWS.md#managed-claude-owner-delivery).

The details view offers `p` to pause and `c` to cancel that workflow. Closing the
view leaves its independently owned workflow service running. These controls
retain worktrees, drafts and artifacts. History archive/delete operations refuse
contexts owned by active, waiting, paused or recoverable workflows, including
requests through `cx sessions remove`. A missing display projection does not
release native ownership. A stale native-start or mutation gate requires explicit
inspection; CX does not clear it based on a PID guess.

For a paused workflow in the current managed project/account, `t` creates a new
private JSON brief template at a host-local path you choose; it never overwrites
an existing file. Edit that file outside Sessions, then press `r` and enter its
host-local path to preview changes. The path is local to the host even in SSH
mode; CX does not read a remote file or borrow the SSH command channel.
Only objective, scope, exclusions, constraints, acceptance and decisions can
change through this UI. All actions, checks, watches, models, permission policies,
budgets, target identities and other fields must remain unchanged.

Use `n`/`p` to read every page of the complete before/after diff, displayed as
inert JSON with escaped Unicode. Then press `a` to open a separate confirmation
and `y` to authorize revision N → N+1. Entering a filename or opening the
confirmation does not authorize anything. Esc discards the preview. Terminal
resizing requires reviewing the pages at the new size. The file is read once;
authorization applies those reviewed bytes even if the pathname changes later.

Revision requires a quiescent original service with matching context/account,
service instance/boot, revision and brief digests. Active/uncertain actions,
pending writes, cancellation/merged provenance, service restarts and stale
previews refuse the operation. Legacy services without recorded selected-account
metadata and workflows in another context require the owning CLI. A successful
revision retains conversations, events and budgets, invalidates acceptance/check
evidence and stays paused; resume separately. A lost reply has an unknown outcome:
inspect/reconcile it and obtain a fresh preview. CX never retries authorization.
Keep credentials out of brief files; detection cannot find every secret.

Host controls use the selected data and environment roots:

```bash
cx workflows status WORKFLOW_UUID /path/to/project
cx workflows pause WORKFLOW_UUID /path/to/project
cx workflows cancel WORKFLOW_UUID /path/to/project
cx workflows recover WORKFLOW_UUID /path/to/project --reconciled
cx workflows resume WORKFLOW_UUID /path/to/project
```

Inspect actions, worktrees, events and external outcomes before supplying
`--reconciled`. Recovery and resuming are separate actions. Stopped service containers require explicit reconciled recovery of the same
registered instance. Restart leaves the consumer idle until recovery completes;
a missing container is reported for inspection. CX does not replace a lost
container or replay an uncertain action. Arbitrary custom workflow
stores without a validated host mapping cannot use this handoff.

The service owns a separate Docker container and independent batch watch helper,
so exiting a foreground assistant does not stop it. The machine and Docker must
remain available. SSH/MCP commands still depend on the existing bridge and its
serialized ownership; closing that bridge removes this capability. A Sessions
notice or accepted callback does not prove an idle native parent conversation
started a turn. Optional [explicit Codex parent delivery](WORKFLOWS.md#explicit-codex-parent-delivery)
uses a separate durable registration/receiver and native receipt. Eligible managed
Claude owners have [finite opt-in delivery](WORKFLOWS.md#managed-claude-owner-delivery)
with separately tagged response observation. Unsupported app/owner contexts
remain awaiting user interaction. The main parent is never a claimed
workflow participant, so normal parent history controls remain available.

Workflow transitions needing attention retain up to 32 coalesced, bounded notices
in the private registry. `[notice]` marks an unread task update; opening details
marks only the UI notice read. This does not acknowledge a native assistant turn
or claim that a parent conversation woke. The parent ledger retains up to 256
unreceived notices independently of this display trim. Parent delivery status and
receipt are distinct from `[notice]` unread state. Whole supervisor exit requests a pause
for workflows started by that supervisor; an unavailable host leaves durable
ownership and recovery evidence in place.

Recovery reestablishes the service's independent watch socket before attaching to
the same container. SSH bridge and filesystem mount sources still belong to their
original supervisor; if those sources disappeared, restart can fail and requires
inspection of the SSH connection and mounts. Live SSH reconnection after host
restart remains an unverified gate. No bridge or remote command is reconstructed
or replayed automatically.

Service startup acknowledgement requires a listening control socket and confirmed
runtime consumer ownership. A boot marker alone does not mean the consumer
started. Restart marks the workflow `needs-recovery` and retains prior action
and decision evidence until explicit reconciliation.

Workflow status in the menu is the last reported snapshot. It does not prove a
service or native worker is currently alive. Controls verify the registered
container instance; quiet projection refresh does not inspect Docker or call a
model.

A return to the same attention state after an intervening transition creates a
fresh unread notice. Consecutive saves of the same state are coalesced. The
outbox keeps a durable transition sequence and retains its 32-notice bound.

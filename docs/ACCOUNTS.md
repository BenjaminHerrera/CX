<a id="cli-accounts-and-shared-history"></a>

# 👤 Accounts and Shared History

[Handbook home](README.md) · [Getting Started](GETTING-STARTED.md#choose-your-first-account) · [Sessions](SESSIONS.md) · [Command Reference](USAGE.md)

An **account** in CX is a private profile for one CLI, Codex or Claude Code, on
your computer. A **session** is a conversation. All accounts of the same CLI share
their conversations.

| Item | Belongs to |
|---|---|
| Login, settings, plugins and caches | One account |
| Conversations, their names and archive state | All accounts of that CLI |
| Development environments | The [project](WORKSPACES.md), for every account |

<a id="add-an-account"></a>

## 🚀 Add an Account

Run this on your computer, outside CX:

```bash
cx accounts add --agent codex --account personal --auth subscription
cx --agent codex --account personal --login

cx accounts add --agent claude --account work --auth subscription
cx --agent claude --account work --login
```

`accounts add` creates an empty profile. It does not sign in, and it does not
copy anything from `~/.codex` or `~/.claude`.

A name has 1 to 64 ASCII letters, digits, dots, underscores or hyphens, and
starts with a letter or digit. Codex and Claude can each have an account with
the same name.

### Account Commands

| Command | Effect |
|---|---|
| `cx accounts list [--agent CLI]` | Show the CLI, name and login type of each account. Never shows secrets |
| `cx accounts add --agent CLI --account NAME --auth subscription\|api-key` | Create an account. Fails if it exists |
| `cx accounts default --agent CLI --account NAME` | Choose the account for scripts |
| `cx accounts remove NAME [--agent CLI]` | [Delete an account](#remove-an-account) and keep its conversations |

`CLI` is `codex` or `claude`. These commands do not need Docker.

<a id="authentication"></a>

<a id="sign-in-and-out"></a>

## 🔑 Sign In and Out

| Command | Effect |
|---|---|
| `cx --agent CLI --account NAME --login` | Sign in |
| `cx --agent CLI --account NAME --auth-status` | Show whether the account is signed in |
| `cx --agent CLI --account NAME --logout` | Sign out |

Each command affects only the selected account. The type you chose with `--auth`
decides how the login works:

| `--auth` | Codex | Claude Code |
|---|---|---|
| `subscription` | Codex device login | Claude's own login |
| `api-key` | Reads the key from standard input | Asks for the key in a hidden prompt. Needs a terminal |

For a Codex API key, use a pipe or a private file:

```bash
cx --agent codex --account work-api --login < /private/path/key-file
```

- **Complete the provider's login yourself.** Never put a key in a command
  argument, a prompt or a repository file.
- **Claude API keys** are stored in the account's private directory with mode
  0600. `--logout` deletes the stored key.
- **Provider variables on your computer are not used.** CX does not pass on
  `OPENAI_API_KEY`, `ANTHROPIC_API_KEY` or similar variables.

To check that both providers can be reached, run
[`cx test_connection`](USAGE.md#test-both-provider-connections).

<a id="selection-and-automation"></a>

<a id="choose-an-account"></a>

## 👤 Choose an Account

**In a terminal**, CX shows a numbered list unless you give both `--agent` and
`--account`. One of the two shortens the list. Enter a number, or `q` to cancel.
The list appears even if you have one account or a saved default.

**In scripts and redirected commands**, give both options or save a default:

```bash
cx --agent claude --account work . exec "Explain the failures"

cx accounts default --agent codex --account personal
cx . exec "Run the tests"
```

If you give only one option, it has to match the default. CX never switches to
another CLI or account by itself. To clear the default, delete the file
`automation-default` in your [data directory](#storage-and-isolation).

The options can stand before or after the project directory. Claude Code has an
`--agent` option of its own. To use it, see
[Pass Options to the CLI](USAGE.md#pass-options-to-the-cli).

<a id="shared-codex-resume-picker"></a>

<a id="continue-a-conversation-with-another-account"></a>

## 💬 Continue a Conversation With Another Account

Open [Sessions](SESSIONS.md) with the account you want to use, highlight a
conversation and press Enter. If it belongs to the other CLI, CX asks for an
account of that CLI.

- **Conversations keep their CLI.** CX does not convert between Codex and Claude.
- **Use different conversations in parallel.** Several accounts can work at the
  same time, but do not open one conversation twice.
- **The provider can refuse.** Codex can reject a conversation that belongs to
  another ChatGPT account. CX shows the error and does not bypass the check.

You can also resume from the command line:

| Command | Result |
|---|---|
| `cx PROJECT resume` (Codex), `cx PROJECT --resume` (Claude) | Opens Sessions |
| `cx PROJECT resume ID` (Codex), `cx PROJECT --resume ID` (Claude) | Resumes that conversation directly |
| `cx PROJECT resume --last` (Codex), `cx PROJECT --continue` (Claude) | Uses the CLI's own choice |

If you combine Codex `resume` with an option that Sessions does not handle, such
as `--oss`, CX shows a numbered list with 20 conversations per page instead.
Enter a number, `n` or `p` to change pages, or `q` to cancel. The list contains
conversations of all accounts for the current directory. Add `--all` for every
directory and `--include-non-interactive` for scripted runs.

Inside a Codex session, `/resume` is Codex's own list. It can leave out
conversations of other accounts. Use Sessions to find them.

<a id="session-names-and-menu-safety"></a>

### Conversation Names

Press `r` in Sessions to name a conversation. A name has up to 200 characters
and is visible to every account of that CLI.

- A name from CX has priority over the CLI's own title. It stays the same after
  new messages, restarts and imports.
- CX never takes a name from chat text. A conversation without a name or title
  shows as `Untitled Session [short-id]`.
- Renaming does not change the conversation. For Codex, CX also sets Codex's own
  title. Claude's title stays as it is.
- The project shown can be `/workspace`, because that is where the assistant ran.

Listing, renaming, archiving and deleting run in a separate container without
network access, logins or project files.

<a id="github-cli-access"></a>

<a id="use-github-inside-cx"></a>

## 🔑 Use GitHub Inside CX

The GitHub CLI `gh` is part of the image. To sign it in, save a token in a
private file outside your projects and start CX with its path:

```bash
chmod 600 ~/.config/cx/github-token
CX_GH_TOKEN_FILE="$HOME/.config/cx/github-token" cx /path/to/project
```

Then check it from inside the session:

```bash
gh api user --jq .login
```

- **What the assistant can do** depends on the token's permissions. Grant only
  what your task needs. Issue workflows list theirs in
  [GitHub token permissions](WORKFLOWS.md#github-token-permissions).
- **Where it applies:** every assistant of that CX launch, including those opened
  from Sessions and in SSH mode. `cx --shell` and remote servers do not get it.
- **The file** must contain one token and nothing else. Its path cannot contain
  commas or quotes. CX mounts it read-only and does not copy it.
- **Any code in the session can read the token.** Use it only for sessions you
  trust, and keep it out of prompts and output.
- **`gh auth` commands are disabled** in such a session, except
  `gh auth git-credential`, which Git can use as a credential helper.

Without a token, CX works as usual, but `gh` is not signed in. `GH_TOKEN` and
`GITHUB_TOKEN` on your computer are not passed on. Your `~/.ssh` and
`~/.gitconfig` are not mounted either, so set `user.name` and `user.email` in the
repository if the assistant should commit.

| Error from `gh` | Meaning |
|---|---|
| 401 | GitHub rejected the token |
| 403 or 404 | The token may lack a permission or access to the repository |

<a id="remove-an-account"></a>

## 🧹 Remove an Account

Close the account's sessions, then run:

```bash
cx accounts remove work
cx accounts remove work --agent claude     # if both CLIs have this name
```

This deletes the account's login, settings, plugins and caches from your
computer. Conversations and other accounts stay. If the account was the default
for scripts, the default is cleared.

It does not sign out at the provider or revoke tokens. Run `--logout` first if
you want that. CX refuses to remove a profile directory that is a symlink.

<a id="remove-a-session"></a>

<a id="delete-a-conversation"></a>

## 🧹 Delete a Conversation

**Deleting is permanent and affects every account of that CLI.** To hide a
conversation instead, [archive it](SESSIONS.md#archive-and-retrieve).

In Sessions, highlight the conversation, press `d`, check the name, CLI and ID,
and press `y`. Or stop the CLI's sessions and use the full ID:

```bash
cx sessions remove 01234567-89ab-cdef-0123-456789abcdef
cx sessions remove 01234567-89ab-cdef-0123-456789abcdef --agent claude
```

Sessions shows the full ID of the highlighted row at the bottom. `--agent` is
needed only if both CLIs have the same ID. The command needs Docker and the CX
image, but no login.

| CLI | What is deleted |
|---|---|
| Codex | The conversation, the conversations its agents created, and their history and index entries |
| Claude | The conversation, its subagent files, and its index entries, CX name and archive state |

Other conversations, accounts, project files and Claude's project memory stay.
Logs in an account's private directory and data at the provider are not deleted.
To be able to undo a deletion, stop CX and copy the `history` directory first.

### If Deletion Is Delayed or Refused

| Situation | What happens, and what to do |
|---|---|
| The conversation is running | Sessions refuses. Exit its assistant first |
| It belongs to an issue workflow | CX refuses until the [workflow](WORKFLOWS.md) has ended and released it |
| Another Claude assistant is running | CX hides the conversation at once and deletes the files after all Claude assistants have exited. Until then, Claude's own list can still show it. Do not resume it |
| CX was killed and Claude still counts as running | CX clears the leftover entry in `history/claude/cx-live` once the process is gone and no container uses the history. If it cannot confirm this, the deletion stays queued |
| A Claude deletion was interrupted | Inspect the remaining row and repeat the deletion to clear abandoned locks. If an empty `cx-delete-lock` directory remains in `history/claude`, check that no CX process or container is running before removing that directory |
| "Multiple Codex state database versions found" | Back up the history and keep only the `state_*.sqlite` file that your Codex version uses |
| The deletion failed halfway | Part of the data can be gone. Read the error and check Sessions. CX does not try again by itself |

A Claude or Codex that you run outside CX on the same data is not covered by
these checks. Stop it before you delete anything.

<a id="import-existing-native-sessions"></a>

<a id="import-conversations-from-outside-cx"></a>

## 📥 Import Conversations From Outside CX

[Import Native Sessions](IMPORTING.md) shows the steps. This section lists every
option and rule. The script needs Node 24 on your computer. It does not need
Docker, a login or other packages.

```bash
# From a checkout or an extracted release. Stop Codex, Claude and CX first.
node scripts/import-sessions.mjs --dry-run
node scripts/import-sessions.mjs
```

An installed CX has the same script at
`PREFIX/share/cx/program/bin/cx-import-sessions.mjs`, where `PREFIX` is
`~/.local` by default.

| Option | Default | Effect |
|---|---|---|
| `--dry-run` | Off | Show what would be imported and change nothing |
| `--agent codex\|claude\|all` | `all` | Import from one CLI or both |
| `--data-home DIR` | `CX_DATA_HOME`, else `~/.local/share/cx/data` | Destination. For a portable bundle, use its `data` directory |
| `--codex-home DIR` | `CODEX_HOME`, else `~/.codex` | Codex source |
| `--claude-home DIR` | `CLAUDE_CONFIG_DIR`, else `~/.claude` | Claude source |
| `--codex-sqlite-home DIR` | The directory given with `--codex-home`, else `CODEX_SQLITE_HOME`, else the Codex source | Where Codex keeps its databases |
| `--on-conflict error\|skip` | `error` | `error` stops if CX has a different version of a conversation. `skip` keeps the CX version and imports the rest |
| `--skip-unavailable` | Off | Leave out conversations whose files are missing or incomplete |

**What is copied:** active and archived Codex conversations, also compressed
ones, with their history and index entries. For Claude, the transcripts with
their session and subagent folders and index entries. IDs, content and original
project paths stay the same.

**What is not copied:** logins, settings, plugins, caches, Claude's project
memory and SQLite databases. Codex rebuilds its database from the conversation
files when you resume. Names and pins that exist only in the database are lost.

**Rules:**

- Your originals are never changed.
- Files that CX already has are skipped, so you can repeat an import. Existing
  names and index entries in CX stay.
- There is no option to overwrite a conversation in CX.
- By default, one missing or incomplete file stops the import before anything is
  copied. CX lists the affected IDs. Restore the files, or use
  `--skip-unavailable`. Conversations that were forked from a skipped one are
  skipped as well.
- Symlinks in the history, overlapping source and destination directories, and
  damaged indexes are refused.
- Keep Codex, Claude and CX stopped until the import ends. The script blocks a
  second import, but it cannot block the CLIs.

If an import is interrupted, run it again. If it reports another active import,
check that none is running, then delete `.import-sessions.lock` and any
`.import-sessions-*` directory in the data directory.

Imported conversations keep their old project path. If a CLI's own list hides
them, use Sessions, `resume --all` in Codex, or the conversation's ID.

<a id="claude-project-context-and-compatibility"></a>

<a id="how-claude-reads-your-project"></a>

## 📁 How Claude Reads Your Project

Both CLIs start in `/workspace`, one level above your project in
`/workspace/main`. CX makes sure that Claude still finds the project's files:

| Project file | How Claude gets it |
|---|---|
| `CLAUDE.md` | Claude reads it directly |
| `AGENTS.md` and `.claude/AGENTS.md` | CX adds them as imports. Text that `CLAUDE.md` already imports is not loaded twice |
| `.claude/settings.json` and `.claude/settings.local.json` | Used as project settings with their normal priority |
| `.mcp.json` | Its MCP servers are added to those of your account |

CX creates the links and imports for this inside the container only. It does not
change your project. It also adds a short description of the container to Claude's
prompt, and a link to the `cx-workflow` skill to the account's skills, for both
CLIs. An existing skill with that name is kept.

<a id="storage-and-isolation"></a>

<a id="where-accounts-are-stored"></a>

## 💾 Where Accounts Are Stored

The data directory is `~/.local/share/cx/data`, or `data/` in a portable bundle.
Set `CX_DATA_HOME` to use another one.

```text
data/
├── profiles/{codex,claude}/NAME/
│   ├── auth-mode              subscription or api-key
│   └── home/                  login, settings, plugins and caches
├── history/codex/             Codex conversations, indexes and databases
├── history/claude/            Claude conversations and project memory
├── cache/                     shared package downloads
└── automation-default         the account for scripts
```

- **One account at a time is visible.** A session sees its own `home/` directory
  at `/codex-home` or `/claude-home`, and the shared history of its CLI at
  `/cx-history`. It does not see other accounts.
- **Accounts are not a barrier between people.** Everyone who can use these
  accounts can read all shared conversations of that CLI.
- **CX refuses risky directories.** You cannot use or share a directory that
  contains, or is inside, the data directory, `~/.codex` or `~/.claude`. This also
  applies through symlinks.
- **Settings:** edit `home/config.toml` for Codex and `home/settings.json` for
  Claude.
- **Links in `home/`** such as `sessions` or `projects` point to a path inside the
  container. Back up `history/` itself. CX stops if it finds a real file or
  directory in their place and does not overwrite it.

See [Back Up Your Data](UPGRADING.md#keep-the-right-data) for backups.

### Use Your Own Codex Directory

If you set `CX_CODEX_HOME`, CX uses that directory as the Codex home. This turns
off accounts, shared history and Sessions, and it does not work with Claude or
`--account`. CX never touches your normal `~/.codex` unless you select it this way.

```bash
CX_CODEX_HOME="$HOME/.codex-cx" cx --login
CX_CODEX_HOME="$HOME/.codex-cx" cx /path/to/project
```

`cx --shell` can also read this directory while the variable is set. Old portable
bundles kept their Codex home in `data/codex`. You can select it the same way.

<a id="verification-and-open-gates"></a>

<a id="supported-versions"></a>

## 🚧 Supported Versions

- The image contains Codex CLI 0.180.0 and Claude Code 2.1.358. You can
  [build it with other versions](INSTALL.md#build-options).
- Shared Codex conversations need Codex 0.169.0 or later. CX refuses to start an
  older version.
- If a Claude version lacks an option that CX needs, CX stops with an instruction
  to rebuild the image.
- Claude Code does not run as root in CX.
- The CLIs do not update themselves inside CX.

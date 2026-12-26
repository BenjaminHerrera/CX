<a id="workspaces-and-environments"></a>

# 📁 Workspaces and Environments

[Handbook home](README.md) · [Command Reference](USAGE.md) · [Access model](ARCHITECTURE.md#access-boundaries)

The assistant sees only what you share with it. This guide explains where your
files appear inside CX, how to share more, and how to keep tools installed
between sessions.

<a id="know-which-directory-you-are-using"></a>

<a id="know-your-directories"></a>

## 📁 Know Your Directories

You open a directory of your computer:

```bash
cx ~/projects/app
```

Inside CX, every session starts in `/workspace`:

```text
/workspace/
├── main/          your project
├── cx-external/   other files and directories you shared
└── remote/        server files, if you mounted them
```

| What | Path inside CX |
|---|---|
| A file of your project | `/workspace/main/README.md` |
| A shared directory | `/workspace/cx-external/shared/` |
| A shared file | `/workspace/cx-external/notes.md` |
| A mounted server directory | `/workspace/remote/` |

These are your real files, not copies. A change inside CX changes the original.
`remote/` stays empty unless you use [`--ssh-mount`](SSH.md#browse-files-without-repeated-remote-commands).

<a id="add-local-directories-or-files"></a>

<a id="share-more-files-or-directories"></a>

## 📁 Share More Files or Directories

Add options when you start CX. Repeat them as often as you need:

```bash
cx ~/projects/app --add-dir ../shared --add-dir /data/datasets
cx ~/projects/app --add-file ~/notes.md
```

- **Relative paths start at the project,** not at your current directory.
- **Everything you add is writable.** A file must already exist, and you must be
  able to read and write it.
- **Names stay the same.** If two have the same name, the second one gets `-2`.
  Characters other than letters, digits, `.`, `_` and `-` become `_`.
- **Paths cannot contain commas.** Put paths with spaces in quotes.
- **Items inside the project** stay at their place in `/workspace/main`.

> **A single file has to be edited in place.** An editor that saves by replacing
> the file fails. Share its directory with `--add-dir` instead.

CX refuses your home directory, directories that contain the project, and paths
that overlap your Codex, Claude or CX logins. Keep a portable CX bundle outside
your projects. To work in a server directory, use `--remote-dir` with
[SSH](SSH.md), not `--add-dir`.

<a id="trust-a-project"></a>

## 🔒 Trust a Project

Claude loads the skills, commands, plugins and settings of a project, and they can
run commands without asking. Before CX starts Claude in a folder for the first time,
it asks whether you trust it. Answer yes only if you created the project or trust its
source. Without a yes, Claude does not start.

CX remembers only yes. Any other answer stops the launch and CX asks again
next time. Each external folder added with `--add-dir` and each server folder
mounted with `--ssh-mount` needs its own yes. Folders inside the project are
covered by your project answer. CX always asks again for paths with control
characters because it cannot save them safely.

Codex, tasks such as `cx exec`, and sessions without a terminal skip these
questions. Use them only with projects and added folders that you trust.

To be asked again, remove the line of the folder from
`~/.local/share/cx/data/trusted-projects`. In a portable bundle, the file is
`data/trusted-projects`.

<a id="hide-selected-project-paths"></a>

<a id="hide-files-from-the-assistant"></a>

## 🔒 Hide Files From the Assistant

Create a file named `.codexignore` in the project. Write one path per line,
relative to the project:

```text
# Lines like this one are comments
.env
private-data
```

The assistant sees an empty file or directory instead. The names stay visible.
`.codexignore` works for Codex and Claude, and each directory that you add with
`--add-dir` can have its own.

> **This is not a security boundary.** Patterns such as `*.key` do not work. A
> path that does not exist at the start is not hidden if it appears later. Files
> on a mounted server are never hidden. Keep secrets outside the directories you
> share.

See [Hide Specific Project Paths](USAGE.md#hide-specific-project-paths) for the
exact rules.

<a id="keep-development-tools-between-runs"></a>

<a id="keep-development-tools-between-sessions"></a>

## 🧰 Keep Development Tools Between Sessions

The container is discarded after each session. Tools that you install into a
named environment stay. You can ask the assistant to create one, or do it
yourself:

1. Open a shell for the project. It needs no account:

   ```bash
   cd ~/projects/app
   cx --shell
   ```
2. In this shell, create an environment and select it:

   ```bash
   micromamba create -y -n tools -c conda-forge python=3.12
   cx-env use tools
   cx-env run -- python --version
   ```
3. Exit the shell. New sessions of this project have the tools on their `PATH`.

`cx-env use` applies to future sessions. In the current one, put
`cx-env run --` in front of a command. Do not install into Micromamba's `base`
environment.

| Command inside CX | Effect |
|---|---|
| `cx-env list` | List environments and mark the selected one |
| `cx-env active` | Show the selected name |
| `cx-env use NAME` | Select an existing environment for future sessions |
| `cx-env run -- COMMAND` | Run a command in the selected environment |
| `cx-env doctor [NAME]` | Find editable installs that point into a workspace or a temporary worktree |

To use another environment once, set it in your terminal:

```bash
CX_ENV_NAME=tools cx ~/projects/app
```

### Share an Environment With Every Project

Open a shell that may change shared environments:

```bash
CX_ENV_SHARED_WRITE=1 cx --shell
```

Create the environment there and exit:

```bash
cx-env shared create tools -c conda-forge python=3.12
```

Then run `cx-env use @shared/tools` once in each project that needs it. Normal
sessions can only read shared environments. See
[Shared Environments](USAGE.md#shared-environments) for changes, removal and
locks.

### Know Where Environments Belong

CX decides at startup which environment store a project uses:

- **Clones of the same Git repository share one store,** also after you move
  them. CX compares their `origin` address.
- **A project without a usable origin** has a store for its path. If you move
  the project, it starts with an empty one.
- **A project that already had a path store** from an earlier version keeps it
  until you run `cx env adopt`.
- **To choose a name yourself,** commit a file `.cx/env` with the line
  `store = app`, or set `CX_ENV_STORE=app` when you start CX.

Check the result in your terminal:

```bash
cx env which ~/projects/app
```

Share a store only between checkouts that you trust. Each one can change the
others' tools. See
[Development Environments](USAGE.md#choose-persistent-development-environments)
for `cx env adopt`.

Package downloads are kept in a cache that all projects share. See
[Share Package Downloads](USAGE.md#share-package-downloads).

<a id="what-persists"></a>

<a id="know-what-is-kept"></a>

## 💾 Know What Is Kept

| Content | Where it is kept |
|---|---|
| Your project and shared files | In their original place on your computer |
| Files on a mounted server | On the server |
| Logins and settings of an account | `~/.local/share/cx/data` |
| Conversations and their names | `~/.local/share/cx/data`, shared by accounts of the same assistant |
| Environments and workflow records | `~/.local/share/cx/environments` |
| Everything else in the container, such as `/tmp` | Deleted when the session ends |

The portable edition uses `data/` and `data/environments/` in its bundle.
`CX_DATA_HOME` and `CX_ENV_HOME` change these places. See
[Back Up Your Data](UPGRADING.md#keep-the-right-data).

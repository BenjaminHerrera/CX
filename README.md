<p align="center">
  <img src="docs/assets/banner.svg" alt="CX: Codex and Claude Code in Docker, with your projects, accounts and servers" width="900">
</p>

<p align="center">
  <a href="https://github.com/BenjaminHerrera/CX/releases/latest"><img src="https://img.shields.io/github/v/release/BenjaminHerrera/CX?label=release" alt="Latest release"></a>
  <a href="https://github.com/BenjaminHerrera/CX/actions/workflows/ci.yml"><img src="https://github.com/BenjaminHerrera/CX/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI status"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue" alt="MIT license"></a>
</p>

<p align="center">
  <a href="#quick-start">Quick Start</a> ·
  <a href="docs/README.md">User Handbook</a> ·
  <a href="docs/USAGE.md">Command Reference</a> ·
  <a href="CHANGELOG.md">Changelog</a> ·
  <a href="https://github.com/BenjaminHerrera/CX/issues/new/choose">Report a Problem</a>
</p>

CX runs Codex or Claude Code in a Docker container on your own computer. The
assistant works on the project you give it and keeps its tools, accounts and
conversations between runs. When you need more, it connects to an SSH server,
uses Slurm, or takes a GitHub issue all the way to a merged pull request.

<p align="center">
  <img src="docs/assets/sessions.svg" alt="The Sessions menu lists Codex and Claude conversations together" width="760">
  <br>
  <sub>The Sessions menu, with example conversations</sub>
</p>

<a id="features"></a>

## ✨ Features

| | |
|---|---|
| 📦 **Contained by default** | The assistant sees the directories you share, not your whole home directory. |
| 💬 **One menu for every conversation** | Name, search, archive, resume and switch between Codex and Claude sessions. |
| 👤 **Separate accounts** | Keep personal and work logins apart, each with its own settings. |
| 🤖 **From issue to merge** | Hand over a GitHub issue. One agent implements it, another reviews it, and CX merges after your checks pass. |
| 📱 **CX on your phone** | Continue conversations from Discord with your own private bot. |
| 🌐 **Remote servers** | Run commands over SSH, browse server files and use Slurm CPU or GPU sessions. |
| 🔧 **Tools that stay** | Install tools once per project, or share environments and downloads across projects. |

<a id="quick-start"></a>

## 🚀 Quick Start

You need Linux or WSL2, Docker, Bash 4+, Python 3.11+ and a Codex or Claude
account. Run these commands on your computer, outside CX:

```bash
git clone https://github.com/BenjaminHerrera/CX.git
cd CX
./install.sh
export PATH="$HOME/.local/bin:$PATH"     # add this line to ~/.bashrc as well
cx --doctor
```

Add an account, sign in and open a project:

```bash
cx accounts add --agent codex --account personal --auth subscription
cx --agent codex --account personal --login
cx /path/to/project
```

For Claude Code, use `--agent claude`. The
[Getting Started guide](docs/GETTING-STARTED.md) covers both, and
[Upgrade and Back Up](docs/UPGRADING.md) covers existing installations.

<a id="everyday-use"></a>

## 💻 Everyday Use

```bash
cx .                                   # open this project
cx sessions select .                   # start at the conversation menu
cx . --add-dir ../shared               # share another directory
cx . --add-file ~/notes.md             # share one file
cx . exec "Run the tests"              # run one task and exit
cx . --ssh my-server --remote-dir /remote/app --ssh-mount
```

Inside a session, press **Ctrl-]**, let go, then press a key:

| Key | Opens |
|---|---|
| **s** | Sessions: resume, rename, archive or start a conversation |
| **r** / **c** | The SSH terminal / back to the assistant |
| **?** | Help with every shortcut |

Your files are where the assistant expects them:

```text
/workspace/
├── main/          your project
├── cx-external/   other files and directories you shared
└── remote/        server files, if you mounted them
```

<a id="issue-workflows"></a>

## 🤖 Hand Over an Issue

```bash
cx workflows issue 42 --authorize                       # one issue
cx workflows issues 42 43 44 --authorize                # several, one after another
cx workflows issues 42 43 44 --parallel --max 2 --authorize
```

Or ask in a conversation: *"Implement #42, use `cx-workflow`."*

1. A **coordinator** reads the issue and posts its plan.
2. An **implementer** makes the change in a separate worktree and opens a draft PR.
3. A **reviewer** with fresh context checks each round on the PR.
4. CX merges after acceptance and passing checks, closes the issue and reports back.

<p align="center">
  <img src="docs/assets/workflows.svg" alt="Two parallel issue workflows, one expanded to show its coordinator, implementer and reviewer" width="760">
  <br>
  <sub>Two issues from a parallel run. Each one took under four minutes on a small test repository</sub>
</p>

`--authorize` allows CX to push, merge and close the issue. Add `--dry-run` to
stop after the plan, or `--stop-at draft-pr` to merge yourself. See
[Issue Workflows](docs/WORKFLOWS.md) for permissions, limits and recovery.

<a id="cx-on-your-phone"></a>

## 📱 Take It with You

<p align="center">
  <img src="docs/assets/discord.svg" alt="CX connected to Discord: a terminal and a phone that show the same conversation" width="760">
</p>

```bash
cx discord setup     # connect your own Discord bot
cx discord start
```

Start a conversation at your desk, answer its questions on the train and finish it
in the terminal. Each open conversation is a Discord channel, and buttons answer
questions, stop work or approve a step. Only you can use the bot, and it reaches
only the projects that you choose. See [CX on Your Phone](docs/DISCORD.md).

<a id="find-your-guide"></a>

## 📚 Find Your Guide

| I want to… | Guide |
|---|---|
| Install CX and run a first session | [Getting Started](docs/GETTING-STARTED.md) |
| Find, archive, resume or rename conversations | [Sessions](docs/SESSIONS.md) |
| Use CX from your phone | [CX on Your Phone](docs/DISCORD.md) |
| Bring in existing Codex or Claude conversations | [Import Native Sessions](docs/IMPORTING.md) |
| Share files and keep tools between runs | [Workspaces and Environments](docs/WORKSPACES.md) |
| Work on a server | [SSH and Remote Files](docs/SSH.md) |
| Use Slurm CPU or GPU sessions | [Slurm Setup](docs/SLURM.md) |
| Let CX implement GitHub issues | [Issue Workflows](docs/WORKFLOWS.md) |
| Wait for CI, reviews or files | [Watch for Changes](docs/WATCH.md) |
| Upgrade, back up or recover | [Upgrade and Back Up](docs/UPGRADING.md) |
| Fix a problem | [Troubleshooting](docs/TROUBLESHOOTING.md) |

<a id="access-and-contributing"></a>

## 🔒 Know What You Share

The assistant can change every writable file, account setting and environment
you give it. Over SSH, it has the permissions of your account on that server,
even when files are mounted read-only. Read the
[access model](docs/ARCHITECTURE.md#access-boundaries) before you share
sensitive data, and report vulnerabilities through the
[security policy](SECURITY.md).

CX is an independent project, not an official OpenAI or Anthropic product. You
use your own Codex or Claude account, and its limits apply.

<a id="contributing"></a>

## 🤝 Contributing

Bug reports, ideas and pull requests are welcome. Start with
[Contributing](CONTRIBUTING.md) and [Development](docs/DEVELOPMENT.md), and see
[Support](SUPPORT.md) for questions. Everyone follows the
[Code of Conduct](CODE_OF_CONDUCT.md).

<a id="license-status"></a>
<a id="license"></a>

## 📄 License

CX is released under the [MIT license](LICENSE). Bundled libraries keep their own
licenses: `pyte` is LGPL v3 and `wcwidth` is MIT. See the
[third-party notices](bin/vendor/README.md).

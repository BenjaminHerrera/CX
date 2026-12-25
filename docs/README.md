<a id="cx-user-handbook"></a>

# 📚 CX User Handbook

New to CX? Start with [Getting Started](GETTING-STARTED.md). The same guides are
in the [GitHub Wiki](https://github.com/BenjaminHerrera/CX/wiki) and in every
release.

<a id="set-up-and-use-cx"></a>

## 🚀 Set Up and Use CX

| Guide | What it covers |
|---|---|
| [Getting Started](GETTING-STARTED.md) | Install, sign in and open your first project |
| [Installation](INSTALL.md) | Releases, portable bundles, other drives, build options and removal |
| [Upgrade and Back Up](UPGRADING.md) | Upgrade, back up your data and roll back |
| [Sessions](SESSIONS.md) | Find, resume, rename, archive and switch between conversations |
| [CX on Your Phone](DISCORD.md) | Use your conversations from Discord with your own bot |
| [Accounts and History](ACCOUNTS.md) | Logins, API keys, shared conversations and GitHub access |
| [Workspaces and Environments](WORKSPACES.md) | Share files, hide paths and keep development tools |
| [Import Native Sessions](IMPORTING.md) | Copy conversations from your normal Codex or Claude installation |

<a id="work-with-servers-and-github"></a>

## 🌐 Work with Servers and GitHub

| Guide | What it covers |
|---|---|
| [Issue Workflows](WORKFLOWS.md) | Hand over GitHub issues and get back reviewed, merged pull requests |
| [Watch for Changes](WATCH.md) | Wait for CI, reviews, commands or files |
| [SSH and Remote Files](SSH.md) | Work on a server and browse its files |
| [Slurm Setup](SLURM.md) | Use CPU and GPU allocations |

<a id="look-things-up"></a>

## 💡 Look Things Up

| Guide | What it covers |
|---|---|
| [Command and Configuration Reference](USAGE.md) | Every command, option, setting and path |
| [Issue Workflow Reference](WORKFLOWS-REFERENCE.md) | Brief format, limits, states and recovery rules |
| [Troubleshooting](TROUBLESHOOTING.md) | Fix startup, menu, terminal, mount and allocation problems |
| [Changelog](../CHANGELOG.md) | What changed in each version |

<a id="understand-the-data-model"></a>

## 🧱 Terms You Will See

- **Account:** a named Codex or Claude login with its own settings.
- **Session:** a conversation. Accounts of the same assistant share them.
- **Workspace:** your project at `/workspace/main`, plus anything else you share.
- **Environment:** development tools that stay installed for a project.
- **SSH shell:** a terminal on your server. The assistant still runs on your computer.
- **Workflow:** a run that takes a GitHub issue to a merged pull request.

CX does not convert conversations between Codex and Claude, and it does not lift
the limits of your accounts. Read the
[access model](ARCHITECTURE.md#access-boundaries) to see what the assistant can
reach.

<a id="contribute-or-maintain"></a>

## 🤝 Contribute or Maintain

| Guide | What it covers |
|---|---|
| [Contributing](../CONTRIBUTING.md) | Report problems and propose changes |
| [Development](DEVELOPMENT.md) | Local setup, components and checks |
| [Architecture](ARCHITECTURE.md) | How CX is built and where its boundaries are |
| [Maintenance](MAINTAINING.md) | Verification and packaging |
| [GitHub Maintenance](GITHUB.md) | Releases, wiki, triage and repository settings |
| [Support](../SUPPORT.md) · [Security](../SECURITY.md) · [Code of Conduct](../CODE_OF_CONDUCT.md) | Project policies |

<a id="validation-and-versions"></a>

## 📜 Validation Records

These [records](VALIDATION.md) describe what was tested when a feature was built.
They are not kept up to date. Current checks are in [Maintenance](MAINTAINING.md),
and each release lists its own results and limits.

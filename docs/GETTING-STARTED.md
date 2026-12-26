<a id="getting-started"></a>

# 🚀 Getting Started

[Handbook home](README.md) · [Installation options](INSTALL.md) · [Troubleshooting](TROUBLESHOOTING.md)

CX runs Codex or Claude Code in a Docker container on your computer. You open
one of your projects, and the assistant works on it. Follow the steps from top
to bottom. Run every command in a normal terminal on your computer.

<a id="before-you-start"></a>

<a id="check-your-computer"></a>

## 🩺 Check Your Computer

You need:

- Linux, or Windows with WSL2
- Docker, running on the same computer
- Bash 4+, Python 3.11+ and Git
- A Codex or Claude account. CX does not include one.

These commands have to work as your normal user, without `sudo`:

```bash
docker info
python3 --version
```

If one of them fails, see [Prepare Your Computer](INSTALL.md#1-prepare-docker).

<a id="install-from-the-repository"></a>

<a id="install-cx"></a>

## 📦 Install CX

```bash
git clone https://github.com/BenjaminHerrera/CX.git
cd CX
./install.sh
export PATH="$HOME/.local/bin:$PATH"
cx --doctor
```

The first installation builds a Docker image and can take several minutes. Add
the `export` line to `~/.bashrc` as well, so that new terminals find `cx`.

`cx --doctor` lists what CX found. If a line says `MISSING`, fix that first.

<a id="choose-your-first-account"></a>

<a id="add-an-account-and-sign-in"></a>

## 👤 Add an Account and Sign In

An account in CX is a login with a name you choose, such as `personal` or
`work`. Create one for the assistant you want to use:

| Assistant | 1. Create the account | 2. Sign in |
|---|---|---|
| Codex | `cx accounts add --agent codex --account personal --auth subscription` | `cx --agent codex --account personal --login` |
| Claude | `cx accounts add --agent claude --account personal --auth subscription` | `cx --agent claude --account personal --login` |

Complete the sign-in steps on the screen yourself. CX does not reuse a login
from Codex or Claude outside CX. Then check the result:

```bash
cx accounts list
cx --agent codex --account personal --auth-status     # or --agent claude
```

You can add more accounts later. For API keys, see
[Authentication](ACCOUNTS.md#authentication).

<a id="open-a-project"></a>

## 📁 Open a Project

```bash
cx ~/projects/app
```

Use the path of one of your projects. CX refuses your home directory, because it
contains your logins.

1. Type the number of your account and press Enter.
2. If you already have conversations, CX opens the Sessions menu. Choose one
   or press `n` to start a new one.
3. Before Claude starts, CX asks whether you [trust the project](WORKSPACES.md#trust-a-project)
   and any external folders you added, unless you already answered yes.
4. Ask for something, for example:

   > Look at main/ and explain how to run this project's tests.

Inside CX, your project is at `/workspace/main`. It is your real project, not a
copy. The assistant can change every file in it and usually does not ask before
it runs a command. Commit your work first.

To skip the account question, name the account:

```bash
cx --agent codex --account personal ~/projects/app
```

<a id="return-to-a-conversation"></a>

<a id="leave-and-come-back"></a>

## 💬 Leave and Come Back

CX shortcuts start with **Ctrl-]**. Press it, let go, then press the next key:

| Key | Effect |
|---|---|
| **s** | Open Sessions, the list of your conversations |
| **?** | Show every shortcut. Esc closes the help |
| **q** | Exit CX and stop its assistants. Conversations stay saved, an unsent draft does not |

To continue later, open the project again with `cx ~/projects/app`, select a
conversation with the arrow keys and press Enter. [Sessions](SESSIONS.md)
explains how to search, rename, archive and switch.

<a id="choose-your-next-task"></a>

<a id="choose-your-next-step"></a>

## 📚 Choose Your Next Step

| You want to… | Guide |
|---|---|
| Bring in conversations from your normal Codex or Claude | [Import Native Sessions](IMPORTING.md) |
| Share more files or keep tools installed | [Workspaces and Environments](WORKSPACES.md) |
| Hand a GitHub issue to CX | [Issue Workflows](WORKFLOWS.md) |
| Use `gh` inside CX | [GitHub CLI Access](ACCOUNTS.md#github-cli-access) |
| Work on a server | [SSH and Remote Files](SSH.md) |
| Use Slurm CPU or GPU sessions | [Slurm Setup](SLURM.md) |
| Test whether both assistants can connect | [Connection check](USAGE.md#test-both-provider-connections) |
| Upgrade or back up CX | [Upgrade and Back Up](UPGRADING.md) |
| Fix a problem | [Troubleshooting](TROUBLESHOOTING.md) |

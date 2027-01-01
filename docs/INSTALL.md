<a id="installation-and-distribution"></a>

# 📦 Installation

[Handbook home](README.md) · [Getting Started](GETTING-STARTED.md) · [Upgrade and Back Up](UPGRADING.md)

New to CX? [Getting Started](GETTING-STARTED.md) is the short version. This page
covers every installation option.

CX comes in two editions with the same features:

| Edition | Choose it when | Where your data lives |
|---|---|---|
| **Installed** | CX stays on one computer | `~/.local/share/cx` |
| **Portable** | You want everything in one movable directory | `data/` inside the bundle |

<a id="1-prepare-docker"></a>

## 🐳 Prepare Your Computer

CX runs on Linux and on Windows through WSL2, on amd64 and arm64. Native macOS
and PowerShell are not supported.

1. Install Docker using its official instructions, or use Docker Desktop with
   WSL2 integration.
2. Check that it works as your normal user:

   ```bash
   docker version
   docker info
   ```
3. Check that you have Bash 4+ and Python 3.11+. No Python packages or tmux are
   needed.

Do not run CX as root. Containers use your user ID, so files keep your
ownership. CX never installs software on your computer, changes groups or asks
for `sudo`. Use a local Docker daemon that can access your projects. Rootless
Docker and user namespace remapping may need extra permission settings. In WSL2,
keep projects in the Linux filesystem.

<a id="optional-ssh-prerequisites"></a>

### For SSH and Remote Files

- **`--ssh`** needs OpenSSH and an interactive terminal. CX uses your SSH
  aliases, keys and jump hosts as they are. The server has to give you a Bash
  shell.
- **`--ssh-mount`** also needs SSHFS, working FUSE and `fusermount3` or
  `fusermount`. The server must support SFTP. Non-root users normally need
  `user_allow_other` in `/etc/fuse.conf`, because Docker has to read the mount.
  CX does not change that file for you.

See [SSH and Remote Files](SSH.md) for how to connect.

<a id="3-install-and-sign-in"></a>

## 🚀 Install

From the repository:

```bash
git clone https://github.com/BenjaminHerrera/CX.git
cd CX
./install.sh
```

<a id="2-verify-and-extract-a-release"></a>

Or from a [release](https://github.com/BenjaminHerrera/CX/releases/latest).
Download the archive and `SHA256SUMS`, then:

```bash
sha256sum --ignore-missing -c SHA256SUMS
tar -xzf cx-2.11.3-install.tar.gz
cd cx-2.11.3-install
./install.sh
```

The checksum detects a damaged download. It does not prove who published it.

Then add CX to your PATH, add an account and open a project:

```bash
export PATH="$HOME/.local/bin:$PATH"     # add this line to ~/.bashrc as well
cx --doctor
cx accounts add --agent codex --account personal --auth subscription
cx --agent codex --account personal --login
cx /path/to/project
```

The first build downloads the base image, Linux tools, Micromamba and both
assistants. It can take several minutes. If the build fails, the installed
program is not changed.

### Installer Options

| Option | Effect |
|---|---|
| `--prefix DIR` | Install to `DIR/bin` and `DIR/share/cx`. Accounts and environments stay in your home directory unless you set `CX_DATA_HOME` and `CX_ENV_HOME` |
| `--no-build` | Copy the program only. Run `cx --build` later |
| `--keep-backups N` | Keep the newest `N` program backups instead of three. Use `all` to keep every one |

<a id="use-another-drive"></a>

### Keep CX on Another Drive

Make `~/.local/share/cx` a symlink to a private directory on that drive, then
install as usual. The drive has to be mounted whenever you use, upgrade or
remove CX. The package cache and the shared environment store may be below a
symlinked directory, but must themselves be real directories that you own.

<a id="portable-edition"></a>

## 🎒 Use the Portable Edition

```bash
tar -xzf cx-2.11.3-portable.tar.gz
cd cx-2.11.3-portable
./cx --build
./cx accounts add --agent codex --account personal --auth subscription
./cx --agent codex --account personal --login
./cx /path/to/project
```

- **Keep the bundle outside your projects.** Its `data/` directory contains your
  logins, conversations and environments.
- **You can move it** to another place or a compatible computer. Keep the file
  permissions. The Docker image is not part of the bundle, so build it again.
- **Environments follow the Git repository.** A project without a Git origin is
  matched by its path instead, so it gets a new environment if you move it. To
  use an environment on another computer, export and recreate it with
  Micromamba.

<a id="account-migration-and-image-rebuild"></a>
<a id="build-options"></a>

## 🔧 Build Options

| Command | Effect |
|---|---|
| `cx --build` | Refresh the base image and reuse cached layers |
| `cx --rebuild` | Build every layer again |

The image contains Codex CLI 0.180.0 and Claude Code 2.1.358. To choose another
version, or to keep a second image:

```bash
CX_IMAGE=local/cx:team CX_CODEX_VERSION=YOUR_VERSION cx --rebuild
CX_IMAGE=local/cx:team cx /path/to/project
```

`CX_CLAUDE_VERSION` works the same way. Native workflow workers accept only the
default versions. Claude does not update itself inside CX, so update it by
rebuilding the image. Builds are not byte-for-byte reproducible.

<a id="transfer-a-docker-image-without-rebuilding"></a>

### Copy an Image to Another Computer

On the computer that has the image:

```bash
docker save -o cx-image.tar local/codex-isolated:latest
```

On the other one, with the same CPU architecture and CX already installed:

```bash
docker load -i cx-image.tar
cx --doctor
```

<a id="updates"></a>
<a id="upgrading-to-112"></a>
<a id="upgrading-to-113"></a>
<a id="upgrading-to-114"></a>
<a id="upgrading-to-120"></a>
<a id="upgrading-to-121"></a>
<a id="upgrading-to-201"></a>
<a id="upgrading-to-210"></a>
<a id="upgrading-to-211"></a>
<a id="upgrading-to-212"></a>
<a id="upgrading-to-213"></a>
<a id="upgrading-to-221"></a>
<a id="upgrading-to-230"></a>
<a id="rollback-and-portable-updates"></a>

## 🔄 Upgrade or Roll Back

`cx update` installs the newest release. To install another version, run its `./install.sh` with your original options. Your settings,
accounts, conversations and environments are kept.
[Upgrade and Back Up](UPGRADING.md) covers backups, portable bundles, rolling
back and older versions.

<a id="cx-13-mcp-adapter-rebuild-target-v212"></a>
<a id="mcp-adapter-errors"></a>

### If the SSH Adapter Does Not Start

CX checks its SSH adapter before the assistant starts. A permission or loading
error usually means that the image is older than the program. Run
`cx --rebuild` (portable: `./cx --rebuild`) and start a new session.

If you cannot rebuild yet, connect with `--ssh HOST --no-ssh-mcp`. The
assistant then uses `cx-remote` for server commands. Never repeat an earlier
command whose result is unknown.

The adapter's name, `cx_ssh`, is reserved. Rename your own MCP server if it uses
the same name.

<a id="workspace-migration-from-10x"></a>

### Workspace Paths Before 1.1

| Path in 1.0.x | Path now |
|---|---|
| `/workspace/FILE` | `/workspace/main/FILE` |
| `/cx-external/NAME` | `/workspace/cx-external/NAME` |
| `/remote/FILE` | `/workspace/remote/FILE` |

Sessions start in `/workspace`. Update scripts that use the old paths. Nothing
moves on your computer.

<a id="migrate-from-the-supplied-local-layout"></a>

### Replace Another `cx` Command

The installer does not overwrite a `cx` that it did not install. Move the old
one aside first:

```bash
mv "$HOME/.local/bin/cx" "$HOME/.local/bin/cx.original"
./install.sh
```

Existing environments in `~/.local/share/cx/environments` are kept. To keep
using your normal `~/.codex` directory instead of CX accounts, set
`CX_CODEX_HOME="$HOME/.codex"`. This also turns off the Sessions menu.

<a id="remove-an-installation"></a>

## 🧹 Remove CX

```bash
~/.local/share/cx/program/uninstall.sh
# with a custom prefix:
./uninstall.sh --prefix DIR
```

This removes the program and its command. Your configuration, accounts,
environments, program backups and Docker images stay, and so do your projects.
Delete `~/.local/share/cx` yourself if you no longer need that data.

To remove a portable bundle, stop its sessions and delete its directory. This
deletes its `data/` as well.

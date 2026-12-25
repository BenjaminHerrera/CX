<a id="upgrade-and-back-up"></a>

# 🔄 Upgrade and Back Up

[Handbook home](README.md) · [Installation](INSTALL.md) · [Changelog](../CHANGELOG.md)

An upgrade replaces the program on your computer and rebuilds the Docker image.
Your projects, accounts, conversations and environments stay where they are.

<a id="upgrade-to-v240"></a>
<a id="upgrade-to-v230"></a>
<a id="update-from-an-earlier-cx-checkout"></a>

## 🚀 Upgrade to 2.4.1

1. Exit every running CX session.
2. [Back up your data](#keep-the-right-data) if you have not done so recently.
3. Update and install. From a Git checkout:

   ```bash
   git switch main
   git pull --ff-only
   ./install.sh
   ```

   From a release, extract `cx-2.4.1-install.tar.gz` and run `./install.sh`
   inside it. If you installed with `--prefix`, use the same prefix again.
4. Check the result and start a new session:

   ```bash
   cx --version     # cx 2.4.1
   cx --doctor
   ```

**What to know about this release:**

- **The image has to be rebuilt.** `./install.sh` does this. If you use
  `./install.sh --no-build`, run `cx --build` afterwards.
- **Codex CLI is pinned to 0.180.0.** Earlier images installed the latest version
  at build time. Set `CX_CODEX_VERSION` before building to choose another one.
  Native workflow workers then refuse to start.
- **Old program backups are removed.** Each upgrade now keeps the three newest
  `backup-*` directories in `PREFIX/share/cx`. To keep more, run
  `./install.sh --keep-backups N` or `--keep-backups all`. These backups contain
  program files only, never your data.
- **CX can live on another drive.** `~/.local/share/cx` may be a symlink. If an
  earlier installer stopped with "already exists and is not managed by this
  installer" for this reason, run the new one again.
- **Issue workflows are new.** They need a Git identity in each repository
  (`user.name` and `user.email`) and GitHub access. See
  [Issue Workflows](WORKFLOWS.md).

Your settings in `~/.local/share/cx/config/config.toml` are kept. Two defaults
there are new. Compare your file with the new release's `config/config.toml` if
you want them:

- `check_for_update_on_startup = false` stops Codex from offering an update when
  it starts. Decline that offer. It cannot work inside CX.
- The default instructions now mention issue workflows.

<a id="portable-updates-and-rollback"></a>

## 🎒 Upgrade a Portable Bundle

1. Stop every session that uses the bundle.
2. Extract the new bundle outside your project.
3. Move your private `data/` directory into it, and copy over any changes you
   made to `config/config.toml`.
4. Run `./cx --build` in the new bundle.

Never replace saved data with an empty directory, and never share a used bundle:
its `data/` directory contains your logins and conversations.

<a id="keep-the-right-data"></a>

## 💾 Back Up Your Data

| Data | Default location |
|---|---|
| Accounts, conversations and session names | `~/.local/share/cx/data` |
| Development environments and workflow records | `~/.local/share/cx/environments` |
| Your CX configuration | `~/.local/share/cx/config` |
| Slurm settings per server | `~/.config/cx/slurm-servers.json` |
| Projects and shared files | Where you keep them |
| Files on servers | On the server |

If you set `CX_DATA_HOME`, `CX_ENV_HOME`, `CX_CONFIG_DIR`, `XDG_CONFIG_HOME` or
`CX_SLURM_CONFIG`, use those locations instead. Stop CX before you copy, copy
whole directories, and keep file permissions. Store backups privately: they
contain your logins.

<a id="roll-back"></a>

## ⏪ Roll Back

The installer saves the previous program in
`PREFIX/share/cx/backup-TIMESTAMP.SUFFIX/program`. To return to it, move the
current `program` directory aside and move the saved one into its place. Then
run `cx --build`, so that the image matches the program again.

Going back does not undo changes made to projects, conversations, environments
or servers in the meantime.

<a id="ssh-handoff-and-provider-checks-from-main"></a>
<a id="github-cli-access-from-main"></a>
<a id="cx-15-codex-sessions-history-fix-in-v213"></a>
<a id="cx-13-mcp-startup-fix-in-v212"></a>
<a id="changes-in-211"></a>
<a id="changes-in-210"></a>
<a id="changes-in-201"></a>
<a id="issue-workflow-preview"></a>

## 📜 Coming From an Older Version

Follow the steps above. These notes apply in addition:

| Upgrading from | Also do this |
|---|---|
| 2.2.x or earlier | Nothing extra. Sessions now opens first; press `n` for a new conversation |
| 2.1.x or earlier | For `gh` inside CX, add a [GitHub token file](ACCOUNTS.md#github-cli-access). If you changed `developer_instructions`, merge in the watcher paragraph from the new `config/config.toml` |
| 2.1.2 or earlier | Open Sessions once. It repairs Codex entries whose saved path is outdated |
| 1.x | Rerun `cx --setup-slurm ALIAS --shared-dir /shared/path/cx` for each Slurm server |
| 1.0.x | Update scripts for the [new workspace paths](INSTALL.md#workspace-migration-from-10x) |

The [changelog](../CHANGELOG.md) lists every change by version.

<a id="migrate-older-account-homes"></a>

## 👤 Move Older Account Data

CX accounts start empty and need their own login. To copy conversations from
your normal Codex or Claude installation, follow
[Import Native Sessions](IMPORTING.md). It does not copy logins.

If you set `CX_CODEX_HOME`, CX uses that directory directly and skips accounts
and Sessions. To switch to CX accounts, unset it, add an account and sign in.
The old directory stays in place.

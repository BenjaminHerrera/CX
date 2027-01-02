<a id="upgrade-and-back-up"></a>

# 🔄 Upgrade and Back Up

[Handbook home](README.md) · [Installation](INSTALL.md) · [Changelog](../CHANGELOG.md)

An upgrade replaces the program on your computer and rebuilds the Docker image.
Your projects, accounts, conversations and environments stay where they are.

<a id="update-with-one-command"></a>

## 🔄 Update With One Command

```bash
cx update             # install the newest release
cx update --check     # only say whether there is one
cx update --auto on   # look once an hour, and install a new release by itself
```

CX takes the newest published release, never the development branch. It checks the checksums, builds the
image and replaces the program last. If a step fails, your version stays in use and the message says
why. This needs an installed CX: a [portable copy](INSTALL.md#portable-edition) and a Git checkout
say what to do instead.

**What is open moves by itself** as soon as it is idle:

| What | How it gets the new version |
|---|---|
| A session in a terminal | Its container ends, and the same conversation goes on in the same terminal, with your options, folders and the files in `/tmp`. Links and empty folders in `/tmp` are not kept, and its files are then only readable for you. With SSH, the connection and the remote shell stay |
| The Discord bot | Starts again between two answers, and at most about five minutes later if a conversation in a terminal still works. It always ends its own answers first |
| A [queue](WORKFLOWS.md#keep-a-queue-moving) | Each issue ends its step first |
| A single workflow | Keeps the version that it started with |

**A session never moves while it would lose something:** an answer in progress, an open question, text that you
have typed and not sent, a command or an assistant in the background, a planned wake-up, a workflow in this container, remote work, or
new files in the home folder of the container, such as a `git config --global` or a login that you made inside the session.
It waits, and after ten minutes says why. Commands that only wait, `cx-call wait` and `cx-watch`, do not hold it up. They end, and
the assistant gets one message to start them again.

To move such a session at once, press **Ctrl-]**, let go, then **u**. In Discord, its channel offers **Move now**
after half an hour. An answer is always finished first, but commands, other assistants, workflows and planned wake-ups in the
background end. The assistant gets one message that names them. It checks how far they came before it runs anything again.

| Setting | Effect |
|---|---|
| `cx update --auto on` or `off` | Automatic updates. They are off until you switch them on, because new code then runs without a question. CX looks for a new release once an hour, and the Discord bot tells you about each one. An installation that failed is tried again after a day. After three failed tries, it waits for you |
| `cx update --sessions off` | Open sessions stay on their version until you press Ctrl-] u or open them again. `on` is the default |
| `CX_RENEW=0` | The same for one session, when you start it |

Sessions that were opened with 2.9.1 or earlier do not know this yet. Close them once and open them again.

<a id="update-from-discord"></a>

### Update from Discord

Send `/update` to [the bot](DISCORD.md). It shows the installed version and the newest one. Tap **Install** to update, or switch
automatic updates on or off. The installation runs on your computer, so you can go on working or close Discord. The bot tells you in
the same channel when it is done, or why it failed. If it failed, your version stays in use.

<a id="upgrade-to-v2100"></a>
<a id="upgrade-to-v2113"></a>
<a id="upgrade-to-v2112"></a>
<a id="upgrade-to-v2111"></a>
<a id="upgrade-to-v2110"></a>
<a id="upgrade-to-v291"></a>
<a id="upgrade-to-v290"></a>
<a id="upgrade-to-v280"></a>
<a id="upgrade-to-v274"></a>
<a id="upgrade-to-v273"></a>
<a id="upgrade-to-v272"></a>
<a id="upgrade-to-v271"></a>
<a id="upgrade-to-v270"></a>
<a id="upgrade-to-v263"></a>
<a id="upgrade-to-v262"></a>
<a id="upgrade-to-v261"></a>
<a id="upgrade-to-v260"></a>
<a id="upgrade-to-v253"></a>
<a id="upgrade-to-v252"></a>
<a id="upgrade-to-v251"></a>
<a id="upgrade-to-v250"></a>
<a id="upgrade-to-v240"></a>
<a id="upgrade-to-v230"></a>
<a id="update-from-an-earlier-cx-checkout"></a>

## 🚀 Upgrade to 2.12.1

**From 2.10 or later, run `cx update`.** Open sessions, the Discord bot and queues [move by themselves](#update-with-one-command).

From an earlier version:

1. Exit every running CX session. This is the last time: later versions reach open sessions by themselves.
2. [Back up your data](#keep-the-right-data) if you have not done so recently.
3. Update and install. From a Git checkout:

   ```bash
   git switch main
   git pull --ff-only
   ./install.sh
   ```

   From a release, extract `cx-2.12.1-install.tar.gz` and run `./install.sh`
   inside it. If you installed with `--prefix`, use the same prefix again.
4. Restart the Discord bot, also for the last time: `cx discord stop`, then `cx discord start`. If you
   started it with `cx discord enable`, run that command again instead.
5. Check the result and start a new session:

   ```bash
   cx --version     # cx 2.12.1
   cx --doctor
   cx update --auto on   # if CX should update itself from now on
   ```

**What to know about this release:**

- **The image has to be rebuilt.** `./install.sh` does this. If you use
  `./install.sh --no-build`, run `cx --build` afterwards.
- **After an installation from a Git checkout, `cx update` works as well.** It installs the newest release in the same place.
- **Queues of 2.8.0 and later move by themselves** as soon as the image is built. The steps in progress end first, so
  this can take up to an hour. `update = false` in the [policy](WORKFLOWS-REFERENCE.md#supervision) turns it off.
- **Single workflows keep the version that they started with.** Let running ones
  finish before you upgrade, or [start them again](WORKFLOWS.md#start-over-after-an-upgrade).
- **The Sessions menu looks emptier.** Nothing was deleted. Ended workflows are under Status *All*, and the conversations in
  which an assistant decided something appear with **F2**.

**If you come from 2.8.0,** these changes are new for you too:

- **Nothing changes in the limits of your queues.** They are the tier *Standard* now. For more, choose another
  [tier](WORKFLOWS.md#limit-tiers), also while a queue works: `cx workflows supervise QUEUE --limits marathon`.
- **Marathon can use a lot of your subscription.** Set a limit for one day with `--tokens-per-day`.
- **The text of an issue can no longer raise its number of correction rounds,** only lower it. Raise it with
  `--limits-for ISSUE=TIER`.

**If you come from 2.7.4,** these changes are new for you too:

- **Move your queues once.** A queue that works keeps the old behavior until you run
  `cx workflows supervise QUEUE --restart`, best when no issue is in progress. If the queue runs
  inside a session, close that session first. From 2.8.0 on, queues move by themselves.
- **CX can start checks again that never got a machine from GitHub.** That needs a token with
  *Actions: write*. Without it, CX waits and tells you.
- **CX may ask you before the work starts,** if an issue has a goal that nobody can reach there, such as
  a measurement on a physical phone.
- **Sessions can call each other** if you ask them to. `cx calls off` switches this off.

**If you come from 2.7.3,** these changes are new for you too:

- **A queue that stands still goes on after the upgrade,** as soon as the supervisor runs. It comes
  with the bot or with the next CX session. For an issue that failed in its very first step, use
  `cx workflows issue NN --restart`.
- **Do not use `--stop` to move a queue of 2.7.2:** it also starts the issues that wait for others.
- **CX asks before it merges an issue that the last review does not call complete.**
- **Longer turns:** a worker has 60 minutes and a review 30. If you have set `actionSeconds`, your value stays.

**If you come from 2.7.2,** these changes are new for you too:

- **One issue at a time in a workspace with several repositories:** run
  `cx workflows supervise QUEUE --share-limit --across-repositories --max-active 1` for each queue.
- **You no longer need a check to keep an order.** Remove one that only waits for the commit of
  another branch, and write `Depends on #40` into the issue.

**If you come from a version before 2.7.2,** these changes are new for you too:

<a id="your-own-text-for-codex"></a>

- **Codex gets the current guide now.** Some installations still had the text of an old
  version, and Codex did not know that it can send files to Discord or hand a board to a queue.
  The installer updates every text that CX ever shipped, keeps your settings around it and saves
  the old file as `config.toml.previous`. If you wrote your own text, it stays, and the installer
  says so. `cx --doctor` then names the paragraphs of `container/cx-guidance.txt` that are missing
  in your `developer_instructions`, and the line where they belong. Copy the ones that you want.
  SSH sessions and Claude Code get everything without this step. Open your Codex sessions again.
- **An issue with an open pull request is not started again.** Until now, CX could open a
  second one. It now names the first one, and `--continue-drafts`
  [continues it](WORKFLOWS.md#existing-pull-requests).
- **A queue waits for open issues outside of it.** An issue that says `Depends on #40` starts
  after #40 is closed, also if #40 is not part of the queue or belongs to another repository.

**If you come from 2.7.0,** issues that it gave up because of a short outage of GitHub can be tried
again: move their cards from Blocked back to where they were, or use
`cx workflows supervise QUEUE --add NN`.

**If you come from a version before 2.7.0,** these changes are new for you too:

- **Open your terminals again.** Older ones keep working with the new bot, but their
  assistants do not know how to [send files](DISCORD.md#files).
- **The limits in Discord now show what is left,** not what is used.
- **New:** tell a session to [work on a board or a list of issues](WORKFLOWS.md#keep-a-queue-moving)
  without your input. If you or an assistant wrote a script for this, stop it first. For a
  board, your GitHub token needs [access to projects](WORKFLOWS.md#github-token-permissions).

**If you come from a version before 2.6.3,** these changes are new for you too:

- **New in Discord:** a [note about background work and usage](DISCORD.md#background-work-and-usage)
  at the end of each channel, and [`/timer`](DISCORD.md#timers).

**If you come from a version before 2.6.2,** these changes are new for you too:

- **Most conversations that an old workflow blocked are free after the upgrade.** Those
  from the first minutes after the interrupted start stay protected. CX then names the
  workflow and the command to look at it.

**If you come from a version before 2.6.1,** these changes are new for you too:

- **`/model` in Discord** changes the model and effort of a conversation.
- **New issue workflows allow 10 correction rounds instead of 5.** To keep 5, set
  `maxRounds = 5` in [your defaults](WORKFLOWS.md#issue-overrides) or use `--max-rounds 5`.
- **Codex and your own `config.toml`.** An upgrade keeps your
  `~/.local/share/cx/config/config.toml`. To tell Codex that scheduled tasks run outside
  CX, copy the paragraph that starts with *Scheduled tasks, automations and cloud agents*
  from the new `config/config.toml` to your `developer_instructions`. SSH sessions and
  Claude Code get it without this step.

**If you come from a version before 2.6.0,** these changes are new for you too:

- **Messages from Discord now go into the open session.** You no longer need
  **Take over** to write from your phone while a terminal is open. To keep the
  earlier way, run `cx discord join off`. See
  [Follow Work from the Computer](DISCORD.md#follow-work-from-the-computer).
- **Channels disappear when you archive or delete on the computer.** Discord now
  follows changes in Sessions. A channel whose conversation no longer exists goes too.
- **Deleting a conversation ends its open workflows.** You confirm once. CX still asks
  separately before it discards work.
- **Closing CX no longer stops an issue workflow that runs in its own container.** It
  keeps working in the background. Use `cx workflows pause ID` or
  `cx workflows cancel ID` to stop it.

**If you come from a version before 2.5.3,** this change is new for you too:

- **Deleting a conversation can delete more than before.** The issue workflows that
  you started from it go too. CX lists them and asks first. See
  [Delete a Conversation](SESSIONS.md#delete-a-conversation-with-everything-beneath-it).

**If you come from a version before 2.5.2,** this change is new for you too:

- **Issue workflows look for the CI jobs that have to pass.** This happens only if
  GitHub names no required checks. The plan on the issue lists the jobs. To choose
  them yourself, set [`requiredChecks`](WORKFLOWS-REFERENCE.md#issue-settings).

**If you come from a version before 2.5.1,** these changes are new for you too:

- **Sessions keep their connection when you switch to your phone.** This works for
  terminals that you start with 2.5.1 or newer.
- **CX also asks about folders that you add with `--add-dir`** before it starts
  Claude. It remembers only a yes. See [Trust a Project](WORKSPACES.md#trust-a-project).

**If you come from a version before 2.5.0,** these changes are new for you too:

- **Newer assistants.** The image contains Codex CLI 0.180.0 and Claude Code 2.1.358.
  If you set `CX_CODEX_VERSION` or `CX_CLAUDE_VERSION` for an earlier release,
  remove them to get these versions.
- **Codex can approve steps by itself in one mode.** CX gives Codex full access
  inside the container, and that stays the same. Only if you start Codex with
  `--sandbox workspace-write` does the new version let an automatic reviewer decide
  about steps that leave the sandbox. To decide yourself, add
  `approvals_reviewer = "user"` to `config.toml`.
- **CX asks whether you trust a project** before it starts Claude there for the
  first time.
- **The Discord bot is optional.** Nothing connects to Discord until you run
  `cx discord setup`. See [CX on Your Phone](DISCORD.md).

**If you come from a version before 2.4.0,** these changes are new for you too:

- **The versions of the CLIs are fixed.** Earlier images installed the latest Codex
  version at build time. Set `CX_CODEX_VERSION` before building to choose another one.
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

Your settings in `~/.local/share/cx/config/config.toml` are kept. Version 2.4.0 added
two defaults there. Compare your file with the new release's `config/config.toml` if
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

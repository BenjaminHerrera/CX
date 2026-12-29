<a id="watch-for-changes"></a>

# 👀 Watch for Changes

[Handbook home](README.md) · [Issue Workflows](WORKFLOWS.md) · [GitHub CLI Access](ACCOUNTS.md#github-cli-access)

`cx-watch` waits for something to happen: a review, a CI result, a file or the
output of a command. It checks in the background and prints a line only when
something changes, so that the assistant does not spend turns on asking again.

<a id="ask-your-assistant"></a>
<a id="workflow-event-consumers"></a>

## 🚀 Ask Your Assistant

The assistant knows `cx-watch`. Say what you are waiting for:

> Watch PR 42 and tell me when CI finishes or someone comments.

> Wait until results.json exists in my project directory on my-cluster, then
> summarize it.

If the assistant can watch the output of a background command, it reacts to
events by itself. Otherwise it checks when you ask. A watcher cannot wake a
conversation that you have closed.

[Issue workflows](WORKFLOWS.md) start their own watchers. You do not need one for
them.

All commands below run **inside CX**, in the assistant's container or in
`cx --shell`. `cx-watch --help` lists every option.

<a id="follow-a-pull-request-and-ci"></a>

## 👀 Follow a Pull Request and CI

```bash
cx-watch github --repo OWNER/REPO --pr 42 --until-ci done
```

Choose at least one thing to follow. You can repeat and combine these options:

| Option | Follows |
|---|---|
| `--pr N` | This pull request: commits, state, comments, reviews and CI |
| `--branch NAME` | Open pull requests from this branch |
| `--closes N` | Open pull requests whose text closes issue N, such as "Fixes #18" |
| `--issue N` | State and comments of this issue |

`--branch` and `--closes` also find pull requests that are opened later. By
default, the watch ends when a pull request is merged or closed. Use
`--until merged`, `--until closed` or `--until-ci done` to choose the end.

### GitHub Token

`cx-watch` only reads from GitHub. It uses the first token that it finds:

1. The file given with `--token-file PATH`
2. `GH_TOKEN`, then `GITHUB_TOKEN`
3. A single file in `/workspace/cx-external/` with `token` in its name. If there
   are several, choose one with `--token-file`
4. The file that you gave CX with `CX_GH_TOKEN_FILE`
5. The login of `gh`

A fine-grained token needs these read permissions:

| To follow | Permission |
|---|---|
| Pull requests, reviews and their comments | Metadata, Pull requests |
| Comments on issues | Issues |
| Any pull request, because its CI is always included | Actions |

`cx-watch` also includes check runs from other apps if the token can read them.

<a id="wait-for-a-remote-result"></a>

<a id="wait-for-a-file-or-command"></a>

## 🌐 Wait for a File or Command

```bash
# A file on a server
cx-watch file --host my-server --path /remote/project/results.json --until-match '^exists '

# New lines in a local log
cx-watch file --path /workspace/main/build.log --grep 'ERROR|DONE'

# The output of a command on a server, or in the container
cx-watch remote --host my-server --cmd 'squeue --me'
cx-watch local --cmd 'git -C /workspace/main status --short'
```

- **Use commands that only read.** They run again at every check.
- **`file`** reports when the file appears, changes or disappears. `--grep`
  prints new lines that match.
- **`remote` and `local`** report when the exit code or the output changes.
- **`--until-match REGEX`** ends the watch when the output, a new line or the file
  state matches. The file state is `exists PATH` or `missing PATH`.

### Servers

`my-server` is an alias from the SSH configuration on your computer. This works
in local and in SSH mode. Each check uses its own connection, so it also works
while the server shell is busy. It starts in your home directory on the server
and does not see the modules or the Slurm allocation of that shell.

The connection cannot ask for a password or MFA code. If your server needs one,
start `cx --ssh my-server`, log in, and watch from that session. The server
needs the usual GNU tools, including `timeout` and `stat`.

<a id="output-and-restarts"></a>

<a id="read-the-output"></a>

## 💻 Read the Output

The first line is a `baseline` with the current state. After that, `cx-watch` is
silent until something changes:

| Event | Meaning |
|---|---|
| `pr_opened`, `head`, `state` | A pull request was found, got new commits or changed its state |
| `review`, `review_comment`, `comment` | Someone wrote on GitHub. Long texts are shortened |
| `ci` | CI started or finished for a commit. A rerun counts as a new start |
| `appeared`, `changed`, `disappeared`, `line` | A file or an output changed |
| `warn`, `recovered` | A check failed and will be repeated / checks work again |
| `failing` | Checks have been failing for the time in `--alert-after`. Again after twice the time |
| `end`, `error` | The watch ended as planned / stopped with an error |

`--json` prints one JSON object per line, with `time`, `source`, `target`,
`event` and `data`. Known tokens and values that look like secrets are replaced
with `[redacted]`.

<a id="common-options"></a>

## 🔧 Common Options

| Option | Effect | Default |
|---|---|---|
| `--interval SECONDS` | Time between checks, at least 10 | 60 for GitHub, otherwise 30 |
| `--debounce SECONDS` | Combine changes of the same kind for this long | 20 |
| `--max-runtime SECONDS` | End after this time | No limit |
| `--once` | Check once and exit | Off |
| `--exit-code` | With `--once`, exit with the code of the watched command, or 1 if the check failed | Off |
| `--heartbeat SECONDS` | Print a regular sign of life with the time of the last success | Off |
| `--alert-after SECONDS` | Report checks that keep failing for this long | Off |
| `--since TIME` | Also report GitHub activity after this ISO time | Off |
| `--cmd-timeout SECONDS` | Limit for one command or remote file check, 1 to 3600 | 30 |
| `--state PATH` | Where to remember what was already reported | See below |
| `--verbose` | Print diagnostics to stderr | Off |

`cx-watch` exits with 0 when the watch ended as planned or reached
`--max-runtime`, 1 after an error, 2 for wrong options and 130 when interrupted.
`--once` exits with 0 also when the watched command failed. Add `--exit-code` to
get its result.

> **A lasting failure is not a change.** If a command keeps failing with the same
> output, `cx-watch` reports it once and is then silent, as if nothing had happened.
> For a watch that you rely on, add `--alert-after 600`. The `failing` event and each
> heartbeat then say since when the command fails, how many checks failed and when the
> last one succeeded.

### Restart a Watch

`cx-watch` remembers what it has reported. Start it again with the same
arguments, and it continues without repeating old events. Many assistants stop a
background command after about 30 minutes. `--max-runtime 1700` ends the watch
shortly before that, so that the assistant can start it again.

In CX, the state is stored with the environments of your project. Run only one
watch per state. To look at it or start over, repeat the arguments of the watch:

```bash
cx-watch state show github --repo OWNER/REPO --pr 42
cx-watch state clear github --repo OWNER/REPO --pr 42
```

If you chose the file with `--state PATH`, use `cx-watch state show --state PATH`.

<a id="limits"></a>

## 🚧 Limits

- `--until-match` searches the first 128 KiB of each output stream. A file check
  reads at most 128 KiB of new text at a time. Very long lines can be split or
  left out.
- An event contains at most 400 characters of command output, 80 characters of a
  comment and 40 combined items.
- Eight server checks can run at the same time. More of them wait and try again.

# 🤖 Issue Workflows

[Handbook home](README.md) · [Workflow Reference](WORKFLOWS-REFERENCE.md) · [Sessions](SESSIONS.md) · [GitHub token](ACCOUNTS.md#github-cli-access)

Hand CX a GitHub issue and get back a reviewed, merged pull request:

```bash
cx workflows issue 42 --authorize
```

<a id="issue-workflows"></a>
<a id="issue-workflows-preview"></a>
<a id="how-it-works"></a>

## 💡 How It Works

1. A **coordinator** reads the issue, its comments and the Markdown files it
   mentions. It posts a plan on the issue, or asks you if something is unclear.
2. An **implementer** makes the change in a separate Git worktree. CX runs your
   tests, pushes a branch and opens a draft pull request (PR).
3. A **reviewer** with fresh context tests the change. CX posts the result on
   the PR. Problems go back to a new implementer.
4. When the required checks pass, a last review compares the change with every
   requirement. Then CX merges the PR, closes the issue and cleans up.

All of them use the CLI and account that you choose. CX never switches to
another account. Your own checkout and your uncommitted changes are not touched.

<a id="what-you-authorize"></a>

## 🔒 What You Authorize

Every start needs `--authorize`. It allows CX to do this on GitHub with your
token:

| Step | What CX does |
|---|---|
| Plan | Posts a comment on the issue with the plan, the test commands and the settings |
| Branch | Pushes `cx-workflow/42-short-title`, never by force |
| Pull request | Opens a draft and adds one comment per review |
| Merge | Marks the PR ready and merges it with a merge commit |
| Issue | Closes it |

To allow less, add one of these options:

| Option | CX stops |
|---|---|
| `--dry-run` | After it posted the plan |
| `--stop-at draft-pr` | After it opened the PR. No reviewer checks it |
| `--no-merge` | After the review and passing checks. The PR stays open for you to merge |
| `--stop-at merge` | After the merge. The issue stays open |

CX does not bypass branch rules, delete branches on GitHub or repeat a GitHub
write whose result is unknown. It asks GitHub until it knows the result. Workers are told not to make releases, change
versions, deploy or change repository settings.

- **The plan is as public as the issue.** Keep secrets out of issues, settings
  and test commands.
- **Comments become part of the plan.** If other people can comment on the
  issue, read it first or use `--dry-run`.
- **Workers can read your GitHub token.** Grant only
  [what they need](#github-token-permissions).

<a id="before-you-start"></a>

## 🔑 Before You Start

Set up your computer once. The first line names a private file with your
[GitHub token](ACCOUNTS.md#github-cli-access). The second sets the account for
commands that cannot ask:

```bash
export CX_GH_TOKEN_FILE="$HOME/.config/cx/github-token"   # add to ~/.bashrc as well
cx accounts default --agent codex --account personal
```

Then check each repository, in its top directory:

```bash
git config user.name "Your Name"             # without --global
git config user.email "you@example.com"
git remote get-url origin                    # check the GitHub owner and repository
```

Workers do not see your global Git settings or your SSH keys. Set your
name in the repository. You can clone from github.com over HTTPS or SSH.
CX fetches and pushes over HTTPS without changing `origin`.

**Claude needs permission to run commands.** Codex does not. Add this to
`~/.local/share/cx/data/profiles/claude/NAME/home/settings.json` (portable:
`data/profiles/...` in the bundle):

```json
{"permissions": {"allow": ["Bash"]}}
```

If a blocked workflow reports that Claude could not run commands, Claude
was refused Bash access during planning, review or final acceptance. The
message keeps CX's reason for stopping and omits worker text that could
repeat a command or private path. If a reviewer or coordinator asked a
question saved in `decisions`, read it in `cx-workflow status ID`.
You can allow Bash in the Claude account settings above or add the specific
test with `--check` when starting the workflow. CX leaves the account
permissions unchanged.

<a id="github-token-permissions"></a>

### GitHub Token Permissions

A classic token with the `repo` scope covers everything, but it opens all your
repositories. A fine-grained token for one repository needs:

| Permission | Access |
|---|---|
| Contents, Issues, Pull requests | Read and write |
| Actions, Commit statuses | Read |
| Administration | Read, if the default branch is protected |

A fine-grained token works for private repositories on GitHub Free with
Actions jobs and commit statuses. To read third-party check runs, use a
classic token with the `repo` scope. For a [project board](#keep-a-queue-moving), a classic
token also needs the scope `project`. A fine-grained token works only for boards of an
organization, with *Projects: Read and write*. The [full list](WORKFLOWS-REFERENCE.md#token-permissions)
shows what each step uses.

### Private Repositories on GitHub Free

If GitHub says your plan lacks rulesets or classic branch protection, CX
records that in the issue plan. If drafts are unavailable, CX opens an
ordinary PR with a work-in-progress notice. CX removes the notice after
review and checks pass, before merging or handing the PR back with
`--no-merge`. `--stop-at draft-pr` stops after creation and keeps the notice.
**Anyone with merge access can merge it manually** unless
GitHub enforces restrictions. CX applies its checks to its own merges.

### Branch Rules

- **Check the plan before starting.** When GitHub names no required checks,
  CX looks for pull request jobs targeting the default branch at the base
  commit. It waits even for jobs that appear late. Use `--dry-run` to see
  uncertain names and `--owner '{"requiredChecks":["Build","External CI"]}'`
  to supply a replacement list. GitHub's own requirements always apply.
- **Every Actions run that starts on the PR's latest commit has to succeed**,
  including optional ones. CX treats a skipped run as never started only
  when every job in it was skipped and has a condition. GitHub-required
  jobs always have to pass.
- **Jobs that do not run on drafts are fine.** CX reviews the draft, marks it
  ready, and waits for these jobs before it merges. If your jobs have
  `if: github.event.pull_request.draft == false`, add `ready_for_review` to the
  `types` of `pull_request`, together with `opened`, `synchronize` and `reopened`.
  Otherwise GitHub does not start them. CX then merges without them, or asks you to
  close the pull request and open it again if GitHub requires them.
- **A workflow that is switched off in the Actions tab** holds nothing up. The
  plan names it. If GitHub requires one of its checks, CX still waits for it.
  Then switch the workflow on, or remove the rule.
- **A job can start so late that CX has merged already.** CX then waits for it before
  it closes the issue. If it fails, CX tells you what to do. See [Questions and Stops](WORKFLOWS-REFERENCE.md#questions-and-stops).
- **Allow merge commits.** CX uses no other merge method for issues.
- **Required approvals** have to come from another person. CX waits for them.
- **Merge queues are not supported.** CX stops before merging. Use `--no-merge`
  and merge through the queue yourself.

<a id="check-environment"></a>

### Local Tests

CX checks your test results before each review. It uses `scripts/offline-checks.sh all`
if that script exists, otherwise plain test commands from your required CI jobs,
such as `run: npm test`. To add one, use `--check 'unit=npm test'`. If CX has no
test, it does not start. It then suggests a command that fits your repository, for example from
`package.json`, a `Makefile` or `Cargo.toml`. You choose.

`--check` applies to every issue of a batch, also to cards that join later. For a single issue,
use `--check-for '81:unit=npm test'` to set a check, and `--skip-check 81=unit` to leave one out.
Both also work for a [queue that runs](#keep-a-queue-moving), before and after the plan of the
issue. A step in progress ends first. Its commits and its pull request stay. An issue, its
comments and the workers cannot change checks.

You do not need a check to keep an order. Write [`Depends on #40`](#dependencies-and-overlapping-files)
instead. If a check asks for a commit with `git merge-base --is-ancestor COMMIT HEAD`, the issue
waits until the pull request with this commit is merged. If that work waits for this issue in
turn, CX does not start it. It names both issues and the check to leave out.

The tests run in a new worktree. Files that Git ignores, such as `node_modules`,
are missing at first. Tokens and other variables of your shell are not passed
on. See [Check Environment](WORKFLOWS-REFERENCE.md#check-environment).

When a comment arrives or CI finishes on the same commit, CX can reuse
individual passing tests from this workflow. Status and the issue report
show which results CX reused and when they first passed. The event journal
records each reuse. Required GitHub checks and final review still apply.

To run all the tests again, pause the workflow and wait for `paused`. Run
`cx workflows resume ID --fresh-checks` on your computer or
`cx-workflow resume ID --fresh-checks` inside CX. This clears the saved passes
for the next local check step. Use it after changing installed dependencies
or other inputs outside Git. If the workflow was paused in the middle of a
step, [recover it](#explicit-recovery-and-storage) first.

For a stopped batch, you can clear the passes of one issue paused after a
brief revision or at its run limit. Use its workflow ID first, then the batch ID.

```bash
cx workflows resume WORKFLOW_ID --fresh-checks
cx workflows issues --resume BATCH_ID --authorize --background
```

The first command leaves the issue paused. Only the batch scheduler starts
work again. For a blocked issue, [revise the brief](#answer-a-question) first.
For an interrupted issue, inspect `cx workflows status WORKFLOW_ID` and follow
its [recovery instructions](#recover-an-interrupted-issue).

After each implementation step, CX runs all tests again, even if the
implementer made no commit.

If a test fails, open **Workflow details** in Sessions or run
`cx workflows status ID`. Look under `lastFailures` for the commit, the last
lines and the path to a private log. A successful retry leaves that failure
visible. The worker and reviewer get the same short excerpt. Keep it off GitHub.
The private log holds up to 256 KiB of output. Each PR review still includes
findings and test evidence. CX replaces repeated diagnostic lines and log paths
with a reminder to consult the private output.

To guide the next assignment, comment on the issue or PR, submit a review or
leave an inline comment. CX passes along feedback from GitHub owners, members
and collaborators. An edit counts as new feedback. Comments cannot change
the plan, approve sensitive files or skip checks. Use `cx workflows revise`
to authorize a change to the brief.

<a id="start-from-a-github-issue"></a>
<a id="start-one-issue"></a>

## 🚀 Start One Issue

The issue should say what to change and how to test that it works. It has to be
open.

**From your terminal,** in the top directory of the repository:

```bash
cx workflows issue 42 --authorize
cx workflows issue 42 --project ~/app --cli claude --account work --authorize
```

The command returns after the start. The work continues in its own container, so
you can close the terminal.

**To see the plan first,** add `--dry-run`. If you agree with the plan, continue
with `cx workflows resume ID`.

**From a conversation** in a CX session that has your GitHub token, ask:

> Implement #42, use `cx-workflow`.

You can add "don't merge", "stop at a draft PR", "don't close the issue" or
"show me the plan first". The workflow uses the CLI and account of that
conversation.

- **Background work continues in its own container.** You can switch between
  the phone and computer or close CX after startup. The service keeps the
  project, account, environment, mounts and limits. It skips temporary session
  copies and question plugins. The shared SSH shell and remote mount last
  only while the original bridge and service stay up. After a reboot, use
  [recovery](#stop-and-continue). The service restarts without SSH.
- **Some sessions get the result as a message.** Claude needs a launch option
  for this. See
  [Delivery to a Conversation](WORKFLOWS-REFERENCE.md#parent-delivery).
  Otherwise look for `[notice]` in Sessions.

<a id="plan-multiple-issues"></a>
<a id="run-several-issues"></a>

## 🤖 Run Several Issues

```bash
cx workflows issues 40 41 42 --authorize --background                      # one by one
cx workflows issues 40 41 42 --parallel --max 2 --authorize --background   # in parallel
```

This is a batch: up to 100 issues of one repository, by default one after another.
Each issue starts from the latest default branch and gets its own PR. CX first
posts the order on every issue.

- `--background` prints the batch ID and a log file, then returns. Without it,
  the terminal has to stay open.
- Options such as `--no-merge` apply to every issue. With `--dry-run`, CX only
  posts the order. To start, run the command again without it.
- If an issue ends without a merge, CX continues with those that do not depend
  on it. If one needs recovery, the batch stops there.
- In a conversation, ask: *"Implement #40, #41 and #42 with `cx-workflow`."*
  Such a batch runs inside your session and ends with it. Start long batches
  from your terminal.

<a id="parallel-dispatch"></a>

### Work in Parallel

With `--parallel`, CX works on independent issues at the same time:

| Option | Effect |
|---|---|
| `--max N` | At most `N` at once, 1 to 20. The default is 2 |
| `--budget TOKENS` | Start no further issue after this many tokens. Running issues continue |
| `--ignore-overlap` | Do not wait for issues that likely change the same files |
| `--exclusive N,N` | Never run these issues at the same time, for example two with load tests |

If one issue needs recovery, CX holds back only those that wait for it. All
issues of a batch share one container with 4 CPUs and 8 GB of memory. Set
`CX_CPUS` and `CX_MEMORY` before the start to change that.

### Dependencies and Overlapping Files

- **Dependencies.** Write `Depends on #40` or `Blocked by #40` in the issue, add
  `- [ ] #40` to a task list, or use GitHub's "blocked by" relation. CX merges
  #40 first. While #40 has a question, is paused or was interrupted, the dependent
  issue stays `pending`. If #40 cannot be merged any more, it is `skipped`.
- **Issues outside the queue.** In a queue that CX [looks after](#keep-a-queue-moving), an
  issue also waits for an open one that is not part of it. That includes other
  repositories, for example `Depends on me/backend#12`, if your GitHub token can read them.
  CX looks every few minutes. To lift the wait, close that issue or change the text. In
  other batches, CX asks you.
- **Overlapping files.** With `--parallel`, issues that name the same file run
  one after another. This is an estimate from the text, so name the files in
  your issues. This includes a file that they only mention, such as `AGENTS.md`.
  The queue and the comment on each issue name the file.
- **Merging.** CX merges one PR at a time. When the default branch moves, CX
  merges it into the open PRs, then tests and reviews them again.

<a id="keep-a-queue-moving"></a>

### Keep a Queue Moving

Tell the assistant in any CX session what should be done:

> Work on the board https://github.com/users/me/projects/4 automatically, without my input.

> Do #40, #41 and #42 without my input.

The assistant hands the queue to a supervisor on your computer and ends its turn. The queue
goes on while no conversation is open, and you do not have to answer ordinary questions. You
can also start it yourself:

```bash
cx workflows supervise --board https://github.com/users/me/projects/4 --decide --authorize
cx workflows supervise 40 41 42 43 --max-active 2 --policy ~/queue.toml --authorize
cx workflows supervise BATCH_ID --authorize          # look after a batch that runs already
cx workflows supervision-status                      # what moves, what waits, and who was told
cx workflows supervise QUEUE --add 45,46             # more issues
cx workflows supervise QUEUE --max-active 1          # another number of issues at once
cx workflows supervise QUEUE --limits marathon       # let it go further by itself
cx workflows supervise QUEUE --max-rounds 60         # or tier, for what its limits allow
cx workflows supervise QUEUE --skip-check 81=unit    # one issue goes without a check
cx workflows supervise QUEUE --retry 45              # try to recover an interrupted issue again
cx workflows supervise QUEUE --restart               # use the CX version that is installed now
cx workflows supervise QUEUE --stop                  # only stop the supervision
```

**A board.** CX takes the open issues of this repository in the order of the board. It leaves
alone what looks parked or taken: columns such as *Backlog*, *On hold*, *Blocked*, *In
Progress* and *Done*. The start names the columns that it takes and the cards that it leaves.
`--board-status "Todo,In Progress"` chooses the columns yourself, for example to go on with
cards of an earlier script. If you rename one of them on the board, it stays chosen. If one is gone, CX tells you.
To choose others for a queue that runs: `cx workflows supervise QUEUE --board-status "Todo,Ready"`.

New cards join within five minutes, or within half an hour if everything was done. CX moves
its cards to the columns that your board has, such as *In Progress*, *In Review*, *Blocked*
and *Done*. After the merge, it also links the pull request to the closed issue, so that the
column *Linked pull requests* of the board shows it. With `-- --no-merge`, a card stays in review until you merge. You can move cards too: put a waiting card into *Backlog*, and CX leaves it until
you take it out again. The GitHub token needs [access to projects](#github-token-permissions).

<a id="several-repositories"></a>

**A folder with several repositories.** CX takes the repository in which the command runs,
wherever it is below the opened folder or in a folder from `--add-dir`. The assistant changes
to it before the start. If CX finds no repository there, it lists those below and starts
nothing. The workers see the same folders as the session. On your computer, name both:

```bash
cx workflows supervise --board https://github.com/users/me/projects/4 --project ~/work --repository v2/app --authorize
```

Each repository gets a queue of its own, also from the same board. The start names the cards
of other repositories.

<a id="existing-pull-requests"></a>

**Pull requests that exist already.** CX does not start an issue again if an open pull request
belongs to it. It tells you which one. Say *continue the existing drafts*, or add
`--continue-drafts`. CX then builds on the latest commit, keeps the branch and the number, and
reviews the whole pull request. Drafts come first, as far as the dependencies allow it.

- A pull request belongs to an issue if its text says `Refs #35`, `Part of #35` or similar, or
  if its branch starts with the number, such as `35-login` or `fix/35-login`. If it names several
  issues, it belongs to none of them.
- For all others, name the pair: `--draft 35=80`.
- CX does not continue one from a fork, one for another target branch, or one that says
  `Closes #35`. Write `Refs #35` instead. CX closes the issue after the merge.
- For a queue that runs already: `cx workflows supervise QUEUE --continue-drafts`.

**One limit for several queues.** `--max-active` counts for each queue. Add `--share-limit` to
each one if all queues of a repository should work on at most that many issues together. With
several repositories in the opened folder, also add `--across-repositories` to each one. Then
*one at a time* means one issue in the whole folder. The oldest queue comes first.
An issue that has only waited for 30 minutes, for example for a review, gives its place away.
A single workflow keeps its place.

**Add issues to any queue.** If a queue was started from single workflows, `--add` starts a
second one that shares its limit and comes after it.

<a id="limit-tiers"></a>

**How far it goes by itself.** One word chooses the limits of a queue: *Standard*, *Extended* for large issues, or
*Marathon* for a whole board that may take days. Say it to the assistant, such as *Work through the board in
Marathon mode*, or use `--limits`:

| For each issue | Standard | Extended | Marathon |
|---|---|---|---|
| Correction rounds | 10 | 25 | 100 |
| One step of a worker | 1 hour | 2 hours | 4 hours |
| One review | 30 minutes | 1 hour | 2 hours |
| One local test | 30 minutes | 2 hours | 6 hours |
| Decisions of an assistant in a row, without a new commit | 5 | 8 | 15 |
| Decisions of an assistant in total | 20 | 60 | 200 |
| Updates after the default branch moved | 10 | 30 | 100 |
| Failures of the same required check in a row | 3 | 5 | 10 |
| Rounds in a row that bring nothing new | 2 | 3 | 5 |
| Recoveries without progress / in total | 8 / 20 | 12 / 50 | 20 / 200 |
| Tries after an expired login | 2 days | 2 days | Without an end |

- **At a limit, only this issue stops.** You get the reason, and the others go on. Issues that depend on it wait.
- **Change it at any time,** also while the queue works: `cx workflows supervise QUEUE --limits extended`, or for one
  issue `--limits-for 37=marathon`. Nothing is interrupted. An issue that has stopped at such a limit goes on by itself, as
  long as you have not set exactly this limit yourself. If you lower the limits, a correction that was already decided still runs.
- **A single limit of yours wins,** for example `-- --max-rounds 40`.
- **A Marathon queue reports every morning at 8:** what is finished, what is in progress, what needs you, and the measured
  usage. `summary = true` or `false` in the [policy](WORKFLOWS-REFERENCE.md#supervision) changes that for any queue.
- **Limit the usage of one day** with `--tokens-per-day 50M`. When a queue has used that much, steps in progress end, and the next
  ones begin after midnight. `none` removes the limit. `supervision-status` shows what today has used.

No choice changes what protects your work: reviews and tests before each merge, your word for sensitive files and
for goals that nobody can reach, and no repetition of a step with an unclear result. Only you choose the limits. The
text of an issue can lower its own number of rounds, never raise it.

**Who decides.** With `--decide`, and always when a session starts the queue without
`--ask-owner`, an assistant answers the questions. It is a new conversation that can only
read your project, with the account of the queue. A session that starts a queue also tells you
so in Discord, with everything that it approved in advance. With Claude, also
[let it run commands](#before-you-start) once. Otherwise tests that only an issue asks for become
questions for you.

| It sees | It does |
|---|---|
| A step that fails for a reason that can pass, for example a lost connection, no capacity at the provider or an answer that CX cannot read | The issue tries the step again by itself, with growing pauses. This also works without a supervisor. After about a quarter of an hour, you get one message. See [what CX repeats](WORKFLOWS-REFERENCE.md#repeated-steps) |
| A question that one of your rules covers | Gives your answer once, then checks that the work goes on |
| Another question | An assistant decides, or you do in Discord with the **Answer** button. The other issues go on |
| Checks that [get no machine from GitHub](WORKFLOWS-REFERENCE.md#checks-without-a-machine), for example because the included minutes are used up | Tells you once with the reason. The issue waits without a correction round, and CX starts the checks again from time to time |
| The usage limit of your account | Starts nothing new, and tries again after 30 minutes, an hour and then every two hours |
| An interrupted issue | Recovers it, if CX can prove that this is safe. If it stops again without finishing anything, CX tries again after 2, 10 and 30 minutes, then after one to four hours, up to eight times with [Standard limits](#limit-tiers). You hear about it after the third try, and when CX gives up. If an assistant decides, this includes a worker that has ended without a proven result: its commits and files stay, and the review looks at them. If a process of the stopped worker still runs, CX ends it or waits for its end. If the provider refuses a step twice for its safety rules, CX asks you at once, and never rewords the issue to get around that |
| An expired login | Tells you at once, and tries again after two minutes, after half an hour and then every hour, for two days. Sign in again, and the work goes on |
| A batch that ended although issues can go on, for example with the computer | Starts it again, with the same growing pauses. Issues at a time limit that you have set stay paused |
| Nothing moves any more | Names every reason in one message. The first reminder comes after an hour, later ones less and less often, down to one per day |
| All issues only wait for a place, for example because one cannot start | Tells you after 15 minutes |
| GitHub does not answer | Starts nothing new, asks again and goes on by itself. It only tells you after 10 minutes |
| The queue has no [login for GitHub](ACCOUNTS.md#github-cli-access) | Tells you at once, with the command that solves it |
| An issue that could not start | Tells you at once, and goes on with the others. To try it again, move its card back to where it was, or use `--add` |
| Long checks, CI, an issue that waits for another one | Nothing. It mentions a step once that shows nothing new for 90 minutes, or longer with higher limits, and never ends healthy work |

**What still comes to you:** sensitive files, a larger scope, higher limits, expired logins, and
what only you can do on GitHub, for example with a pull request that somebody closed. If a review
cannot confirm that an issue is complete, this is a question like others: an assistant can say
once where the proof is or what is still to do. Only you can accept that something is missing. The other issues go on meanwhile.
If only you can answer a question, for example about a test on a physical phone, an assistant first looks whether you already
have, in `guidance` or in a rule with only `issues` for this one. CX then gives the workers your own words. You can approve sensitive
files [in Discord](DISCORD.md#follow-issue-workflows). To avoid the stop, approve known files by their exact names in
[the policy](#keep-a-queue-moving), or for all issues at the start with `-- --approve-sensitive-path deploy/app.yaml`.

<a id="saved-answers"></a>

**An answer that waits for other issues.** Sometimes you have decided, but something else has to be merged first. Save the
answer, and CX gives it once at the right time, also if the session that saved it is closed or CX was updated:

```bash
cx workflows supervise QUEUE --answer 38 --text "Repeat the test on both merges." --after OWNER/REPO#62,#85
cx workflows supervise QUEUE --answer 38 --withdraw     # take it back
```

- **Done means proven.** Each issue has to be closed as completed, and a merged pull request has to belong to it: one of CX, one that GitHub
  links with the issue, or one that says `Refs #62` or `Part of #62` and was merged into the default branch within the last hour before the issue was closed. A revert does not count. If you name a
  pull request, it has to be merged. CX adds the pull requests and their merge commits to your answer, so that the worker knows them.
- **CX asks you instead of guessing** if an issue was closed without such a pull request, was closed as not planned or cannot be read. It keeps
  looking, so reopening an issue is enough.
- **It belongs to one question.** If the issue asks something else meanwhile, CX does not give the answer and tells you. If you answer the question
  yourself or give the issue a new brief, the saved answer is dropped.
- **Two issues cannot wait for each other.** CX refuses that. If what it waits for stands still or was cancelled in the same queue, CX tells you.
- Until then, no assistant decides this question. You can still answer it yourself at any time. The other issues of the queue go on.
- **An assistant that decides for the queue can do the same.** If its decision needs other issues first, CX keeps the answer instead of
  letting the issue go on without them, and tells you. Take it back with `--withdraw`, or answer the question yourself.

In a session, just say it: *when #62 of the backend and #85 are merged, give this answer to #38*.

**What CX looks up itself:** the state of the issues and pull requests that an issue or a question names, the first 20, also in
other repositories that the login of the queue can read. So nobody has to ask whether something is closed or merged. These
states only go to the assistants. Before CX posts the plan of an issue, it removes commits and pull requests of other repositories that the issue does not name itself.

**What you hear in Discord:** a message for each finished issue, one when the whole queue has
ended, and one when something needs you. Questions and interruptions that CX handles itself
only show on the card of the issue. If a session started the queue, the messages arrive in its
channel, with a silent copy in **🔒-workflows**. Otherwise they only arrive there. Say “one at a time” if you want a single issue at once.
Otherwise two run at the same time.

Notices need the [Discord bot](DISCORD.md). Without it, they stay in
`supervision-status`. The bot also starts the supervisor again if it is gone, for example
after a restart of the computer. Without the bot, the next CX session or `supervision-status`
does that. For that, let the
[bot start with your computer](DISCORD.md#start-the-bot-with-your-computer). To stop a supervised batch, stop its supervision first. The
supervisor would otherwise start it again.

**The policy** is optional. CX saves a copy when you start, so a later change of the file
has no effect:

```toml
guidance = "Follow docs/PLAN.md. Prefer small changes and no new dependencies."

[[answers]]                       # your answer to questions that match
match = "closing keyword"
answer = "Use Refs #N. CX closes the issue after the merge."

[[answers]]
issues = [41, 42]                 # your decision for these issues, whatever the words are
answer = "The greeting is in upper case."

[[answers]]
issues = [43]                     # sensitive files that this issue may change
files = ["src/login/ResetPassword.tsx"]
```

`match` is a regular expression without regard to case. An assistant writes the questions,
so the words can differ from what you expect. If you know what an issue will ask, use
`issues`, or write the decision into the issue. A rule with `match` answers at most two
questions of an issue, and one with only `issues` answers one. If the question is one that only you can answer, a
rule with only `issues` counts if an assistant finds that it settles every point. A rule with `files` names whole
files, without patterns. If an issue also changes another sensitive file, CX asks you. All settings are in the
[reference](WORKFLOWS-REFERENCE.md#supervision).

<a id="list-and-watch-workflows"></a>
<a id="issue-reports"></a>
<a id="follow-progress"></a>

## 👀 Follow Progress

```bash
cx workflows list                            # add --all for every project
cx workflows watch                           # live view. q exits
cx workflows watch 1a2b3c4d                  # one workflow with its latest output
cx workflows watch --batch BATCH_ID          # a batch with rounds and tokens
cx workflows status ID                       # the full state and report
```

`watch` accepts the first eight characters of a workflow ID. On the host,
`cx workflows status ID` and `cx workflows events ID` accept any prefix of at
least eight characters that identifies one workflow or batch in this project.
If several match, type more characters. Use the full ID from
`cx workflows list --json` for pause, cancel, resume, recover, revise and cleanup.
Outside the project
directory, add its path at the end. [Sessions](SESSIONS.md#workflow-groups)
shows workflows too, below the conversation that started them.

| State | Meaning | What to do |
|---|---|---|
| `ready` | CX is working, or about to | Nothing |
| `waiting` | CX waits for checks, a review or its turn to merge. The list shows the reason | Nothing |
| `paused` | You paused it, a dry run ended, or 12 hours are over | [Continue](#stop-and-continue) |
| `blocked` | CX has a question | [Answer it](#answer-a-question) |
| `stopped` | Its batch is not running | [Resume the batch](#stop-and-continue) |
| `interrupted` | The local workflow stopped | [Inspect the work before recovery](#stop-and-continue) |
| `needs-recovery` | A step was interrupted | [Recover](#recover-an-interrupted-issue) |
| `failed` | The worker could not run commands | Fix the [permission](#before-you-start), then [start over](#start-over-or-take-over) |
| `completed`, `cancelled` | Finished | See [Clean Up](#clean-up) |

<a id="answer-a-question"></a>

## 💬 Answer a Question

CX asks when an issue is unclear, a change is risky or the work does not get
better. The workflow stands still until you answer.

**In Discord,** tap **Answer** below the question. See
[Follow Issue Workflows](DISCORD.md#follow-issue-workflows).

**On your computer,** run:

```bash
cx workflows answer ID --text "Empty input returns null" --authorize
```

`ID` is the full ID from `cx workflows list --json`, which also shows the question.
Add the project path after it outside the project directory. `--text-stdin` reads the
answer from the standard input.

Your answer becomes a decision in the brief, the task description for all workers, and
the workflow continues. This works before and after CX has posted its plan. CX posts an
answer from before the plan on GitHub together with the plan. It refuses text that looks
like a token or password. If the issue itself is wrong, improve it on GitHub and
[start over](#start-over-or-take-over).

An issue of a batch continues as soon as its running batch has a free place. If the
batch has finished, CX starts it again for the answered issue only. A batch that you
stopped stays stopped, and one from before CX 2.7.0 does not notice the answer. In both
cases, CX prints the command that [resumes it](#stop-and-continue).

A text answer never approves files, raises a limit or settles a step with an unknown
result. For that, and to change more than one decision, revise the brief:

1. Save the current brief:

   ```bash
   cx workflows status ID | python3 -c 'import json,sys; json.dump(json.load(sys.stdin)["brief"], sys.stdout, indent=2)' > ~/brief.json
   ```
2. Add your answer to `decisions`, for example `["Empty input returns null"]`.
   You can also change the scope, the acceptance criteria and the
   [limits](WORKFLOWS-REFERENCE.md#limits). Leave the rest as it is.
3. Send it back and continue. For an issue in a batch, leave out `--resume`. In a
   [queue that CX looks after](#keep-a-queue-moving), it takes the next free place.
   Otherwise, wait until the batch has ended and [resume it](#stop-and-continue).

   ```bash
   cx workflows revise ID --brief ~/brief.json --authorize --resume
   ```

These questions need more than an answer:

- **Sensitive files.** Review the changes. To approve exactly the files that
  the question names, tap **Allow This File** in Discord, or run this command.
  Other sensitive files still stop the workflow:

  ```bash
  cx workflows answer ID --approve-files --authorize
  ```

  The question on the phone shows every file. If the names are too long or unusual for
  that, use the command. To approve only some files, add
  `"approvedSensitivePaths": ["src/auth/login.js", "secrets.yaml"]` to the
  brief with the exact paths. For a new issue, repeat
  `--approve-sensitive-path PATH` for each file.
- **`Three consecutive failures of ...`** Run the check on GitHub again until it
  passes. Then send the brief back.
- **`Correction round limit reached`** Raise `limits.correctionRounds` in the brief, or
  finish the work yourself.
- **`The local check ... cannot start`** or **`did not finish`**. Correct the check with
  `cx workflows supervise QUEUE --check-for 42:'NAME=COMMAND'`, leave it out with `--skip-check 42=NAME`,
  or give it [more time](WORKFLOWS-REFERENCE.md#limits).

For these, do something on GitHub first and then answer with any words. CX looks at GitHub and
goes on from there:

- **`was closed on GitHub without a merge`** Open the pull request again, or cancel the issue.
- **`has a merge queue`** or **`closes another issue`** Merge the pull request on GitHub.
- **`these checks did not pass afterwards`** The pull request is merged already. Start the
  checks again if they failed only by chance. If the change needs a correction, open a new
  issue for it. Then answer whether CX should close this issue.

**Is the issue complete?** CX closes an issue after the merge, so the last review has to confirm
that every requirement is met. If it does not, CX asks before it merges anything, and issues
that depend on this one wait. Answer what is missing, or that the issue is complete as it is.
If the pull request is merged already, for example because you merged it on GitHub, a new
review looks at the whole issue, and CX closes it or asks you.

<a id="issue-overrides"></a>
<a id="change-the-defaults"></a>

## 🔧 Change the Defaults

| Option | Effect |
|---|---|
| `--check 'NAME=COMMAND'` | Add a local test. Repeatable |
| `--limits standard\|extended\|marathon` | [How far CX goes](#limit-tiers) by itself. `tier` in one of the files below |
| `--max-rounds N` | Allow 1 to 100 correction rounds after initial implementation. New issues default to 10 |
| `--keep-sessions` | Keep the conversations and the worktree after success |
| `--owner JSON` | Set anything else, such as `'{"closeIssue":false}'` |

For all issues of a repository, commit a file `.cx/workflow.toml`, for example
with the line `maxRounds = 7`. For all repositories, set `CX_WORKFLOW_DEFAULTS`
to the full path of such a file. It applies to workflows that you start from
your terminal. An issue can also restrict its workflow, for example with the
words "don't merge". It cannot add commands or change permissions.

If settings differ, the first of these wins (an issue can only lower `maxRounds`): `--owner`, options, the issue,
`.cx/workflow.toml`, `CX_WORKFLOW_DEFAULTS`, built-in defaults. The
[reference](WORKFLOWS-REFERENCE.md#issue-settings) lists every setting.

<a id="stopping-and-resuming-a-batch"></a>
<a id="stop-and-continue"></a>

## 🔄 Stop and Continue

Stop while the state is `waiting`, if you can. If you stop a worker in the
middle of its work, you have to [recover](#recover-an-interrupted-issue) the
issue.

**One issue.** Use your terminal, even if you started it in a conversation:

```bash
cx workflows pause ID                        # --between-steps lets the current step end first
cx workflows resume ID
cx workflows cancel ID                       # final. Files, commits and the PR stay
```

A pause or cancel request from another container can be queued without
confirmation. Check
`cx workflows status ID`. If a merge is confirmed but CX needs to review new
evidence before closing the issue, use `cx workflows resume ID`.

If the session that ran a foreground workflow ended, open another CX session
in the same project and account and use `cx-workflow pause ID`, `cx-workflow cancel ID`
or, after checking the work and any remote writes, `cx-workflow recover ID --reconciled`.
CX checks a kernel lock shared across containers. Older runs without this
lock can still require verification in the original container.

**A batch.** You cannot pause one issue of a batch. Press Ctrl-C to stop all of
it, or stop the container of a background batch:

```bash
docker ps --no-trunc --filter label=io.cx.batch.instance --format '{{.Names}} {{.Command}}'
docker stop -t 60 NAME                       # the one with "issues" in its command
```

To continue, use the same project and account. CX continues the issues that were
idle and names those that need recovery:

```bash
cx workflows issues --resume BATCH_ID --authorize --background
```

CX uses the batch's saved CLI and account even if you have no automation
default. You can omit either `--cli` or `--account`. Any value you supply
must match the saved one.

### Reboot or Update CX

1. Pause single issues and stop batches. Nothing restarts by itself.
2. Reboot or update. Do not delete stopped containers, for example with
   `docker system prune`. A single issue needs its container to continue, and it
   finishes with the CX version it started with.
3. For a single issue, run `cx workflows recover ID --reconciled`. If its state
   is then `paused`, run `cx workflows resume ID`.
4. Resume batches as shown above. They use the new CX version.

<a id="explicit-recovery-and-storage"></a>
<a id="recover-an-interrupted-issue"></a>

## 🩺 Recover an Interrupted Issue

`needs-recovery` means that a step was cut off, or that it [failed again and
again](WORKFLOWS-REFERENCE.md#repeated-steps). Your files, commits and PR are kept. In a
queue with a [supervisor](#keep-a-queue-moving), CX recovers the issue by itself.

After a reboot, use the original workflow ID. A Codex or Claude Code coordinator
can dispatch again after recovery, even if its last turn was interrupted.
You keep the findings, decisions and rounds already used. No `--restart` or
cherry-pick is needed. Sessions, Discord and the `nextCommand` field in
`cx workflows status ID` show the next command for an interrupted issue.
For a batch, recover the interrupted child by its own ID before resuming the batch.

1. **Look.** Read `error` in `cx workflows status ID`. Check on GitHub whether
   the comment, push or merge it names happened.
2. **Recover.** Run `cx workflows recover ID --reconciled`. The option confirms
   that you looked. CX checks that the old processes are gone, reads the result
   from GitHub and returns to the review. It never repeats the interrupted step.
3. **Continue.** A single issue continues by itself, unless it was paused. For
   an issue in a batch, [resume the batch](#stop-and-continue).

If a container stops while opening a conversation, CX protects conversations
that could belong to that startup until recovery. You can still use conversations
that CX can verify were created after the stop. If Docker has already removed
the container, CX uses the first confirmed absence as the cutoff.

If CX refuses, the message tells you why. The
[recovery rules](WORKFLOWS-REFERENCE.md#recovery-rules) explain every case.

| Message contains | What to do |
|---|---|
| `Consumed native worker without validated completion` | [Decide](#abandoning-an-unresolved-native-worker) whether to give up the implementer's turn |
| `still alive` | Add `--stop-leftovers`. It stops only processes of this workflow |
| `Watcher stopped` | Only for a workflow with its own `watch` source. Check the exit code or signal and the last 2 KiB of redacted error output in `cx workflows status ID`. Fix the source before recovery |
| `Codex history request timed out` | CX already tried the read once more on a new app server. Inspect status before recovery. CX never retries a change to a conversation |
| `usage limit` | Wait for the reset, then recover |
| `authentication failed` | Sign in with `cx --agent CLI --account NAME --login`, then recover |
| `No Git author identity` | [Set name and email](#before-you-start), then recover |
| `GitHub write outcome unresolved` | GitHub shows neither the new nor the old state yet. Try it again after two minutes. If it stays, check the outcome on GitHub |
| `container missing` | The container was deleted, so the workflow cannot continue. Check what it did on GitHub, then run the command that `cx workflows status ID` names. It [cancels or removes](WORKFLOWS-REFERENCE.md#restarted-and-missing-containers) the workflow |

<a id="abandoning-an-unresolved-native-worker"></a>

### Give Up an Interrupted Worker

Only you can decide this. Look at the files and commits first, then run
`cx workflows recover ID --reconciled --abandon-native`. CX keeps the worker's
commits and files, counts the round as used and lets the coordinator review what
is there. CX first checks that the earlier worker has stopped. For a stopped
batch, CX checks the specific container that ran the issue. You can recover
after a container stop or crash without rebooting. If Docker cannot confirm
the container's identity or that it stopped, CX refuses recovery.

### Start Over or Take Over

**To start over,** run `cx workflows cancel ID`, unless the workflow has failed.
If it opened a PR, close the PR and delete its branch on GitHub. Then run
`cx workflows issue 42 --restart --authorize`. Even if you renamed the issue,
CX checks and reuses the original branch name, including for a batch member.
If you changed the branch settings, restore the original name before restarting.

<a id="start-over-after-an-upgrade"></a>

**After an upgrade,** a workflow keeps the version of CX that it started with. If a
fix in the new version concerns a workflow that stopped, start it over:

```bash
cx workflows cancel ID PROJECT
cx workflows recover ID PROJECT --reconciled   # only for needs-recovery
gh pr close PR_NUMBER --delete-branch
cx workflows issue 42 --restart --project PROJECT --authorize
```

**To keep the pull request,** leave out `gh pr close` and add `--continue-drafts` to the last
command. The new workflow [continues it](#existing-pull-requests).

**To take over,** use the local branch `cx-workflow/ID` in your project. It has
the commits of the workflow. Push it under a name of your own, then cancel the
workflow:

```bash
git log --oneline main..cx-workflow/ID
git push origin cx-workflow/ID:my-branch
```

If a cancelled workflow still shows `needs-recovery`, recover it once.

<a id="action-time-limits"></a>
<a id="validation-and-remaining-gates"></a>
<a id="limits-and-costs"></a>

## 🚧 Limits and Costs

These are the *Standard* limits. [Two other tiers](#limit-tiers) allow more.

| Limit | Default |
|---|---|
| One run, before it pauses | 12 hours. None in a supervised batch. A supervised single workflow goes on by itself, unless it finished nothing in the last 12 hours |
| One implementation turn / one review turn | 60 minutes / 30 minutes |
| One local test | 30 minutes |
| Correction rounds | 10 for new issues, 3 for manual briefs |
| Updates of a PR after the default branch moved | 10 |
| Notice when nothing moves | After 15 minutes |

You can change most of these [in the brief](WORKFLOWS-REFERENCE.md#limits).

- **Usage.** Each issue uses a coordinator, and an implementer and a reviewer
  for every round. All count towards your account's limits, and parallel issues
  use them up faster. CX uses no model while it waits.
- **Sensitive files.** CX stops before it pushes a change to a path that
  contains [a sensitive word or protected filename](WORKFLOWS-REFERENCE.md#sensitive-paths).
  CX splits paths at separators, digits and camelCase boundaries, so `authService.ts` and `ssh_config` stop a push while `docs/authors.md` and `tokenizer.ts` pass. Add path
  prefixes with `sensitivePaths`.
- **Instructions.** If you change `AGENTS.md` or `CLAUDE.md` in your checkout while a
  workflow runs, for example with `git pull`, the next step uses the new version.
- **Isolation.** Workers have the same access as an assistant in a CX session.
  Their roles are rules, not a
  [security boundary](WORKFLOWS-REFERENCE.md#security-properties).

<a id="clean-up"></a>

## 🧹 Clean Up

After success, CX archives the conversations and removes the worktree, the local
branch and the container. In [Sessions](SESSIONS.md#workflow-groups), look under
**Archived**. The branch on GitHub stays, unless your repository deletes merged
branches.

After a cancelled or failed run, everything stays for you to inspect:

- To remove the stopped container, run `cx workflows cleanup ID`.
- To remove the worktree, run this inside a CX session of the project:
  `git -C /workspace/main worktree remove /cx-env/workflows/ID/worktree`.

To delete any workflow permanently, run
`cx workflows remove ID` with its full ID or press **d** on its Sessions row.
This removes its conversations, saved artifacts, stopped container, worktree,
local `cx-workflow/ID` branch and records. It leaves the starting conversation
alone and works even if that conversation is gone. GitHub stays unchanged.

Review the [confirmation options](SESSIONS.md#rename-or-delete). Each changed
checkout and each branch without evidence of a saved copy needs separate
consent. A confirmed workflow push or merge, a remote-tracking branch or the
current project branch can establish that a commit is saved. The commit that an
issue workflow started from came from GitHub and needs no consent, even if your
local `origin/main` is older. A workflow with its own brief can start from a commit
that exists only here. That start needs no consent only while another branch or tag
keeps it. If CX cannot verify it in the local repository, it asks.

Confirm once to end the selected open workflows and delete them. CX first
requests cancellation. If necessary it stops the verified dedicated container
or individual workers with exact workflow markers. Shared sessions and
unselected batch members keep running. After a host restart you can delete
directly, even with a missing container. CX never starts a container or worker
to end a workflow. Recovering an already ended workflow with
`cx workflows recover ID --reconciled` clears stale markers and reports the end.

CX checks for lost work after termination. A pending merge can still happen.
Check GitHub before discarding any uncertain write record. CX never repeats
the write. Keeping any item preserves the whole selection with workflows ended.
For scripts use `--yes`, add `--end-running` for live workflows and supply
`--discard ITEM` separately for each loss you accept.

CX removes symbolic links in the workflow folder as links. Their targets stay
unchanged. It refuses files of other users, pipes and devices, and a link in
place of the workflow folder, its `worktree` or `artifacts` folder or a record
that CX must read. For an entry inside the folder, the message names its path
there and the next step. Nothing is deleted until you resolve it.

Restore Docker or fix unreadable records or Git metadata before retrying.
If the workflow folder is gone,
CX offers to remove the remaining display files and any stopped container
it can verify from the service receipt. If container removal fails, the row
and receipt remain available for retry.

If the project is unavailable, CX lists Git entries it cannot remove. Inspect those
entries when you regain access. After an interruption, check the remaining
resources and repeat the deletion from the remaining row.

<a id="more-detail"></a>

## 📚 More Detail

| Topic | Reference |
|---|---|
| <a id="start-a-local-task"></a>Run a task from your own brief, without an issue | [Manual Briefs](WORKFLOWS-REFERENCE.md#manual-briefs) |
| <a id="authorized-brief-revisions"></a>What a revised brief can change | [Brief Revisions](WORKFLOWS-REFERENCE.md#brief-revisions) |
| <a id="github-workflows"></a>How CX checks, publishes and merges a PR | [GitHub Access and Merging](WORKFLOWS-REFERENCE.md#github-access-and-merging) |
| <a id="lifecycle-and-evidence"></a>States, reports, logs and files | [States and Reports](WORKFLOWS-REFERENCE.md#states-and-reports) |
| <a id="codex-native-worker-preview"></a><a id="claude-native-worker-preview"></a>Native workers (preview) | [Codex](WORKFLOWS-REFERENCE.md#codex-workers), [Claude](WORKFLOWS-REFERENCE.md#claude-workers) |
| <a id="optional-two-worker-batches"></a>Two workers for one task (preview) | [Two-Worker Batches](WORKFLOWS-REFERENCE.md#two-worker-batches) |
| <a id="native-participants-and-history-ownership"></a>Which conversations belong to a workflow | [Ownership and Storage](WORKFLOWS-REFERENCE.md#ownership-and-storage) |
| <a id="explicit-codex-parent-delivery"></a><a id="managed-claude-owner-delivery"></a><a id="native-claude-feasibility-test"></a>Notices in a conversation | [Codex](WORKFLOWS-REFERENCE.md#codex-delivery), [Claude](WORKFLOWS-REFERENCE.md#claude-delivery) |

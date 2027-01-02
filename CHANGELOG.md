<a id="changelog"></a>

# 📜 Changelog

<a id="2121"></a>

## 🔄 2.12.1 — 2027-01-02

A bug fix release. It solves all open issues, and everything that was still open in the list of small points ([#60](https://github.com/BenjaminHerrera/CX/issues/60)).

### 🐛 Fixed

**Sessions**

- **A queue stands below its conversation.** If an assistant handed a queue over, its workflows stood at the top level, and the conversation
  had no **+** or **-**. This also works for queues that exist already. A queue with several issues keeps its one row there.
  See [Follow Workflows](docs/SESSIONS.md#follow-workflows). ([#215](https://github.com/BenjaminHerrera/CX/issues/215))
- **Deleting a conversation also deletes the queues that it handed over,** as the tree shows them. CX lists them first and asks, as before. ([#215](https://github.com/BenjaminHerrera/CX/issues/215))
- **The leftover of a killed workflow no longer blocks your conversations.** CX could refuse for ever to delete or open newer ones. ([#217](https://github.com/BenjaminHerrera/CX/issues/217))
- **n** starts a new conversation while the list still loads. ([#60](https://github.com/BenjaminHerrera/CX/issues/60))

**Queues and Issue Workflows**

- **A renamed column of your board stays chosen.** With `--board-status`, a queue took no more cards from it and said nothing. If a chosen
  column is gone, CX tells you. You can also choose other columns while the queue runs. See [A Board](docs/WORKFLOWS.md#keep-a-queue-moving). ([#214](https://github.com/BenjaminHerrera/CX/issues/214))
- **A new brief reaches the worker sooner.** If the work has to change, a worker starts at once. Before, CX reviewed the old commit completely
  first. See [Brief Revisions](docs/WORKFLOWS-REFERENCE.md#brief-revisions). ([#60](https://github.com/BenjaminHerrera/CX/issues/60))
- **Workers no longer run all the checks that CX runs anyway.** They test what they change. ([#60](https://github.com/BenjaminHerrera/CX/issues/60))
- **The planner asks less.** It writes into the plan what it can decide itself. ([#60](https://github.com/BenjaminHerrera/CX/issues/60))
- **After the container of a workflow was deleted, CX names a command that works.** ([#60](https://github.com/BenjaminHerrera/CX/issues/60))
- After an interruption, Codex no longer waits for an assistant that has ended, and a new brief no longer shortens the protection of an
  interrupted start. ([#60](https://github.com/BenjaminHerrera/CX/issues/60))
- A conversation does not get the same notice twice, and two workflows that stop at the same moment wait for each other. ([#60](https://github.com/BenjaminHerrera/CX/issues/60))
- An issue that waits shows the limits that it will get, and CX looks at a board sooner after a failed read. ([#60](https://github.com/BenjaminHerrera/CX/issues/60))
- **Checks that do not run on drafts no longer stop an issue,** also if GitHub requires them. CX marks the draft ready and waits for them before
  the merge. See [Requirements](docs/WORKFLOWS.md#before-you-start). ([#60](https://github.com/BenjaminHerrera/CX/issues/60))
- **CX waits for checks that start only when a draft is marked ready.** It could merge before it saw them. If a required check never starts by
  itself, CX asks you and says what to do on GitHub. ([#60](https://github.com/BenjaminHerrera/CX/issues/60))
- **If a required check fails after the merge, no assistant closes the issue** before you have answered. ([#60](https://github.com/BenjaminHerrera/CX/issues/60))
- `cx workflows resume` finishes a merged workflow without the issue preset if only its checks have changed and all have passed. ([#60](https://github.com/BenjaminHerrera/CX/issues/60))
- **A workflow that is switched off in the Actions tab holds nothing up.** ([#60](https://github.com/BenjaminHerrera/CX/issues/60))
- CX learns the names of your jobs again if a workflow that they call has changed. ([#60](https://github.com/BenjaminHerrera/CX/issues/60))

**Discord and Devices**

- **A message no longer waits because of spaces** that are left in the input of an open Claude Code terminal. On a slow terminal, it waits
  until your typed text is on the screen. ([#60](https://github.com/BenjaminHerrera/CX/issues/60))
- **A short issue gets its *Finished* message,** also if it ends within a minute. After a longer break of
  the bot, many at once only get their cards. ([#60](https://github.com/BenjaminHerrera/CX/issues/60))
- **Discord shows the background tasks** of an open Claude Code session that it only follows. ([#60](https://github.com/BenjaminHerrera/CX/issues/60))
- `/model` opens fewer menus in an open Claude Code terminal, so it leaves fewer lines there. ([#60](https://github.com/BenjaminHerrera/CX/issues/60))
- A conversation that you start while a workflow starts a worker opens right away if its file shows that it began in another folder. ([#60](https://github.com/BenjaminHerrera/CX/issues/60))
- Conversations of cleaned-up workflows are recognized in compressed Codex files, too. ([#60](https://github.com/BenjaminHerrera/CX/issues/60))
- The failure of an automatic update no longer appears in the channel where you asked for an update. ([#60](https://github.com/BenjaminHerrera/CX/issues/60))
- `cx --doctor` names what your own text for Codex misses, and where it belongs. `cx update` tells you when to look. ([#60](https://github.com/BenjaminHerrera/CX/issues/60))

### 🔧 For Developers

- Several tests no longer depend on the speed of the computer. ([#60](https://github.com/BenjaminHerrera/CX/issues/60))
- The outdated page `docs/CX25-VALIDATION.md` is gone. ([#212](https://github.com/BenjaminHerrera/CX/issues/212))

<a id="2120"></a>

## 🔄 2.12.0 — 2027-01-01

Your board shows the pull requests of finished issues, and a session knows what an update has ended.

### ✨ New

- **A queue fills the column "Linked pull requests" of your board.** After the merge, CX links the pull request to the closed issue. If an
  automation of the board moves the card because of that, CX puts it back once. A card that you have moved stays.
  See [A Board](docs/WORKFLOWS.md#keep-a-queue-moving). ([#188](https://github.com/BenjaminHerrera/CX/issues/188))

### 🐛 Fixed

- **After "Move now" or Ctrl-] u, the assistant hears about everything that has ended.** It only heard about commands that wait. Now the message
  also names scripts that were cut off, other assistants, work of workflows and planned wake-ups, and asks the assistant to check how far
  they came. ([#204](https://github.com/BenjaminHerrera/CX/issues/204))
- **The model card in Discord shows each change from the terminal.** One that arrived while the bot was busy with the card was lost.
  ([#208](https://github.com/BenjaminHerrera/CX/issues/208))

### 🔧 For Developers

- The tests on GitHub run in four parallel parts and take about 6 minutes instead of 19 to 24.
  ([#205](https://github.com/BenjaminHerrera/CX/issues/205))

<a id="2113"></a>

## 🔄 2.11.3 — 2027-01-01

Queues keep to a shared limit, and wait for work that they need.

### ✨ New

- **An assistant that decides for a queue can decide to wait.** If an issue needs another one first, CX keeps the decision and gives it to the
  workers when the other one is merged. Until now, the issue went on at once without it.
  See [An Answer That Waits](docs/WORKFLOWS.md#saved-answers). ([#198](https://github.com/BenjaminHerrera/CX/issues/198))

### 🐛 Fixed

- **Queues with one shared limit no longer exceed it.** If issues of two queues asked something and were answered within about a minute, both
  could go on at the same time. ([#197](https://github.com/BenjaminHerrera/CX/issues/197))
- **The Discord bot uses a new version within minutes.** It waited up to an hour for a moment in which no conversation works. Now it waits
  five minutes at most for those in a terminal, which go on without it. ([#202](https://github.com/BenjaminHerrera/CX/issues/202))

<a id="2112"></a>

## 🔄 2.11.2 — 2027-01-01

You can update CX from Discord.

### ✨ New

- **Update CX from Discord:** `/update` shows the installed version and the newest one, installs it after a tap on **Install**, and switches
  automatic updates on or off. The bot says in the same channel when it is done, or why it failed.
  See [Update from Discord](docs/UPGRADING.md#update-from-discord). ([#194](https://github.com/BenjaminHerrera/CX/issues/194))

<a id="2111"></a>

## 🔄 2.11.1 — 2027-01-01

Automatic updates arrive within about an hour.

### 🔄 Changed

- **CX looks for a new release once an hour** instead of once a day, if you have switched automatic updates on with `cx update --auto on`.
  An installation that failed still waits for a day before the next try, and after three failed tries for you.
  See [Update With One Command](docs/UPGRADING.md#update-with-one-command). ([#191](https://github.com/BenjaminHerrera/CX/issues/191))

<a id="2110"></a>

## 🔄 2.11.0 — 2027-01-01

An answer can wait for other issues, and nobody has to be there when they are done.

### ✨ New

- **Save an answer until other issues are merged:** `cx workflows supervise QUEUE --answer 38 --text "…" --after OWNER/REPO#62,#85`. The queue
  looks itself, also in other repositories, and gives the answer once, together with the merge commits. It survives an update, a restart of the computer
  and the end of the session. If an issue was closed without a merged pull request, or the question has changed, CX asks you instead.
  See [An Answer That Waits](docs/WORKFLOWS.md#saved-answers). ([#186](https://github.com/BenjaminHerrera/CX/issues/186))

### 🐛 Fixed

- CX took a part of names such as `task-scheduler` for a token and removed it from its own status texts.

<a id="2101"></a>

## 🔄 2.10.1 — 2027-01-01

A queue goes on after its provider has ended a worker with an error.

### 🐛 Fixed

- **A queue gives up a worker that its provider has ended,** for example because of a safety filter, an overload or a lost connection. Until now, CX looked
  for the result of that worker again and again, and the issue stood still. The notice now names the reason of the provider.
  ([#184](https://github.com/BenjaminHerrera/CX/issues/184))
- If a provider refuses the same step twice for its safety rules, CX asks you at once. It never rewords an issue to get around such a filter.

<a id="2100"></a>

## 🔄 2.10.0 — 2027-01-01

CX updates itself with one command or on its own, and everything that is open moves to the new version without an interruption.

### ✨ New

- **`cx update`** installs the newest release: it checks the checksums, builds the image and replaces the program last. If a step
  fails, your version stays in use. `cx update --auto on` looks once a day and does it by itself.
  See [Update With One Command](docs/UPGRADING.md#update-with-one-command). ([#179](https://github.com/BenjaminHerrera/CX/issues/179))
- **Open sessions move to the new version by themselves** as soon as they are idle, with the same conversation, options and files.
  An SSH connection stays. What would be lost keeps a session where it is. **Ctrl-] u** or a button in Discord moves it at once.
- **The Discord bot restarts itself** after an update, between two answers, and tells you about the new version.
- **CX looks up the issues that others depend on.** The planner and the assistant that decides learn whether an issue or pull request is closed
  or merged, by what and when, also in other repositories. Until now, a queue could stop and ask you that.
  ([#181](https://github.com/BenjaminHerrera/CX/issues/181))
- **Approve exact files in the policy** of a queue, with `files` and `issues`. CX no longer stops there.
- **Change the number of correction rounds while a queue works:** `--max-rounds 60`, or `--max-rounds tier`. If a number that you have set is in
  the way of a higher tier, CX says so.

### 🔄 Changed

- **The Sessions menu is tidy.** A queue has one row, ended workflows leave the *Active* view, and the menu remembers its filters.
  Conversations in which an assistant decided a question no longer appear as *Untitled Session*.
  ([#180](https://github.com/BenjaminHerrera/CX/issues/180))

### 🐛 Fixed

- `supervise QUEUE --limits-for ISSUE=TIER` without `--limits` changed the limits and then ended with an error.

<a id="291"></a>

## 🔄 2.9.1 — 2026-12-31

A queue goes on by itself after locks that a killed command has left.

### 🐛 Fixed

- **A queue stood still after an answer that arrived in the second in which it ended.** The answer was saved, but a lock stayed
  behind. The queue then ended after each start, and nothing named the reason. It now removes such a lock if nobody holds it
  any more, and says why if it cannot go on with an issue. ([#176](https://github.com/BenjaminHerrera/CX/issues/176))
- The same for what a killed recovery leaves behind, and for a consumer that the state still names although it died before the answer.
- **A crash in the middle of a Git command no longer needs you.** CX removes `index.lock` in the worktree of the issue as soon as
  no Git command can be at work there any more, and its own `git status` no longer takes this lock. Other locks still stop the issue.
  ([#175](https://github.com/BenjaminHerrera/CX/issues/175))

<a id="290"></a>

## 🔄 2.9.0 — 2026-12-31

You decide with one word how far a queue goes by itself: *Standard*, *Extended* or *Marathon*.

### ✨ New

- **Three tiers of limits:** *Standard*, *Extended* and *Marathon*. One word says how far a queue goes by itself, for example
  `cx workflows supervise --board URL --limits marathon --authorize`. Marathon allows 100 correction rounds, steps of four hours
  and 200 decisions of an assistant for each issue. See [How far it goes by itself](docs/WORKFLOWS.md#limit-tiers).
  ([#169](https://github.com/BenjaminHerrera/CX/issues/169))
- **Change the limits while a queue works,** for all of it or for one issue with `--limits-for 37=extended`. Nothing is interrupted,
  and an issue that has stopped at a limit goes on by itself. Until now, that needed a new brief.
- **A summary every morning** for a Marathon queue: what is finished, what is in progress and what needs you.
- **A limit for the usage of one day:** `--tokens-per-day 50M`. The next steps begin after midnight.

### 🔄 Changed

- A queue takes 500 issues that are not finished. Finished ones no longer count, up to 2,000 in total.
- The text of an issue can only lower its number of correction rounds, not raise it.
- `reviewSeconds` limits a review on its own. `actionSeconds`, `checkSeconds` and `correctionRounds` allow more than before.
- An issue can have 500 comments when it starts, instead of 100.
- After many rounds, an assistant reads the open findings and the last 64 in full, and older ones shortened.

### 🐛 Fixed

- **CX no longer asks you what you have already written.** Before a question comes to you that only you can answer, an assistant
  looks whether the guidance of the queue or a rule for this issue settles it. The workers then get your own words. And the
  planner no longer asks who reviews, reads the history or uses a local test environment, because CX does that itself.
  ([#174](https://github.com/BenjaminHerrera/CX/issues/174))
- An issue whose checks or limits you changed after its queue had ended did not go on right away.

<a id="280"></a>

## 🔄 2.8.0 — 2026-12-31

A queue meets fewer dead ends: an answer without a commit, a goal that nobody can reach, a check that GitHub never
starts, and a new version of CX no longer stop it for hours. And sessions can call each other.

### ✨ New

- **A worker can answer a review without a commit.** If it checked or measured what was asked for, or can
  show that a finding is wrong, a fresh reviewer judges the answer. Until now, the queue stopped with a question. If
  the two do not agree, one question names both sides. ([#165](https://github.com/BenjaminHerrera/CX/issues/165))
- **The coordinator settles a finding that comes back,** once, before anybody is asked.
- **An assistant decides as long as that helps.** The limit of five decisions counts again from zero after
  a new commit, up to 20 for one issue. The status names who has to act and why, and you get a message before the
  last decision. ([#164](https://github.com/BenjaminHerrera/CX/issues/164))
- **Goals that nobody can reach come to you before the work starts,** for example measurements on a physical
  phone. Until now, an assistant could decide that the work waits for them, and a queue went in circles for hours.
- **An answer that you prepared counts once,** also after a queue was stopped and taken up again.
- **Queues move to a new version by themselves.** From this version on, a queue that CX looks after ends the steps in progress as
  soon as the image of the new version is built, and goes on with it. Move queues that run with an older version once with
  `cx workflows supervise QUEUE --restart`. `update = false` in the policy turns it off.
- **Change the brief of an issue while it works.** `cx workflows revise ID --brief FILE --authorize --between-steps` counts
  from the next step on. Until now, the issue had to stop first.
- **Long checks run once in a round.** CX tells the worker and the reviewer which checks it runs itself, and the worker
  when its step ends. Until now, a worker often ran the same long test right before CX did.
- **Messages name the real reason first.** If a worker tries to report its progress, CX still refuses that, but it no longer
  hides why a step failed.
- **A check that never got a machine from GitHub is no failed test.** The issue waits without holding up others, tells you the
  reason, and CX starts the check again later. See [Checks without a machine](docs/WORKFLOWS-REFERENCE.md#checks-without-a-machine).
- **Sessions can call each other.** Ask one session to talk to another one, also from another
  project. They exchange messages and files, and the Discord bot wakes the one that is called. See
  [Let sessions call each other](docs/SESSIONS.md#calls-between-sessions). `cx calls` shows every call on
  your computer, and `cx calls off` switches them off.

<a id="274"></a>

## 🔄 2.7.4 — 2026-12-30

An unattended queue keeps going. Until now, many situations stopped it although nothing was
wrong with the work, and Codex met them most often. Queues that already stand still because of them go on after
the upgrade.

### ✨ New

- **CX repeats what fails for a moment.** Reviews, checks and requests to GitHub are tried again
  with growing pauses, before an issue stops. See
  [Repeated steps](docs/WORKFLOWS-REFERENCE.md#repeated-steps). `retries = 0` turns this off.
- **The supervisor keeps trying.** It recovers an interrupted issue and starts a batch up to eight
  times with growing pauses, instead of once, and tells you after the third try. If you sign in
  again within two days after a login has expired, the work goes on by itself.
- **Merge or close a pull request on GitHub yourself.** CX notices it and goes on from there.
- **More time for slow tests:** `--owner '{"checkSeconds":7200}'`. `actionSeconds` and `retries`
  work in the same way, also in `.cx/workflow.toml`.

### 🔄 Changed

- **An issue is only merged if the last review confirms that it is complete.** Otherwise CX asks
  first, and issues that depend on it wait. Only you can accept that something is missing, not an
  assistant that decides questions for you.
- A worker has 60 minutes for one turn and a review 30, instead of 15 and 10.
- You can change `AGENTS.md` and `CLAUDE.md` while issues are in progress. The next step uses the
  new version.
- In a supervised batch, an issue does not pause after 12 hours any more.
- A tiny change skips the last review only if the first one calls the whole issue complete.
- Files that you change in a worktree without a commit go to a worker, who checks and commits them.
- With a merge queue, CX asks you to add the pull request to it, and goes on after the merge.

### 🐛 Fixed

- **Codex:** a lost connection threw away the finished turn, although Codex had connected again.
- **Codex:** no capacity at the provider stopped the issue without a reason. A moment of too many
  requests counted as the usage limit of the account.
- An issue whose merge was not confirmed as complete stopped again and again after the merge.
- An answer with a sentence around it, a long finding, or a password-like word in a review stopped
  the issue. In the first step, the issue even failed for good.
- Files that a test suite or a reviewer leaves, a changed lock file, and logs of more than 256 KiB
  stopped the whole queue. A check that takes too long now goes back to the worker, and then to you.
- In repositories that delete branches after a merge, every issue stopped after its merge.
- After an interruption, the finished commits of a worker could end in the question *No
  implementation to publish*, again and again after each answer. Now they get fresh checks and a review.
- A queue could lose its GitHub login: if a session that was opened through Discord started it, or if it
  was continued from a shell or a bot without `CX_GH_TOKEN_FILE`. CX took that for an outage or a
  limit of GitHub. A queue now keeps its login. If it has none, CX says so at the hand-over and in
  Discord, and `cx workflows supervise QUEUE --restart` gives it one.
- An outage of GitHub was still shown after GitHub had answered again, if the issue was interrupted in between.
- If the project board failed right before the end of a queue, its cards kept an old state for half an hour.
- A browser that is missing in the container used up the correction rounds. CX now asks you the
  second time. Tests also see where Playwright, Puppeteer and Cypress have their browsers.
- If GitHub limits the requests, CX waits until the time that GitHub names. If `gh` has no answer,
  CX gives its reason.
- If CX was stopped between a merge and the closing of its issue, the issue stayed open for ever,
  although the batch called it merged.
- A lost answer of GitHub could not be solved with any command. CX now finds out whether the
  request arrived.
- A commit such as `Fix #42: ...` stopped the issue right before its merge.
- A recovery that was stopped blocked every later one, and so did programs that have nothing to do
  with the issue. An issue that was stopped while Git prepared its checkout could not go on.
- After a restart of the computer, a CX session starts the supervisor again. Until now, only the
  Discord bot did.

<a id="273"></a>

## 🔄 2.7.3 — 2026-12-30

You can correct the checks of a single issue in a queue that runs, and *one at a time* can mean one
issue in the whole workspace, over all its repositories.

### ✨ New

- **Checks for one issue.** `--check-for '81:unit=npm test'` sets a check for one issue, and
  `--skip-check 81=unit` leaves one out. Both work at the start and for a queue that runs. The
  issue keeps its ID, commits and pull request, and the others keep their checks.
- **One limit across repositories.** Add `--share-limit --across-repositories` to your queues, and
  CX works on one issue after the other, whatever repository it belongs to.
- **Move an idle queue to the new version.** `cx workflows supervise QUEUE --restart` starts its
  container again. CX refuses while an issue is in progress.

### 🔄 Changed

- If a check needs the commit of a pull request that is not merged yet, the issue waits for it.
- If two issues wait for each other because of such a check, CX says so before it starts, and names
  the check to leave out.
- For a workflow from before 2.7.2, the state says that it cannot pause between two steps. The
  journal no longer shows `Unknown workflow command`.

### 🐛 Fixed

- `revise` refused to change checks until the plan of an issue was published. An issue could start
  with a check that can never pass.
- `cx workflows supervise QUEUE --stop` also started issues that still waited for work outside of the
  queue. Now they stay until you hand the queue over again.

<a id="272"></a>

## 🔄 2.7.2 — 2026-12-30

One sentence is enough for a whole board: a queue continues drafts that exist already, keeps the
order of your issues, and waits for what is not finished yet, also in other repositories. Codex
knows how to send you files again.

### ✨ New

- **Continue existing drafts.** CX finds the open pull request that belongs to an issue, builds on
  its latest commit and reviews the whole change. Say *continue the existing drafts*, or add
  `--continue-drafts`. See [Pull requests that exist already](docs/WORKFLOWS.md#existing-pull-requests).
- **Your repository can be anywhere in the opened folder,** for example `v2/app`, or in a folder
  from `--add-dir`. CX uses the one in which the command runs. Several repositories can each
  have their own queue.
- **A queue waits for open issues outside of it,** also in other repositories, for example
  `Depends on me/backend#12`. You do not have to say when the next issue can start.
- **Add issues to every queue,** change its limit while it runs with `--max-active`, and give several
  queues one limit with `--share-limit`.
- **CX suggests the test command of your repository** if you did not name one.

### 🔄 Changed

- An issue with an open pull request is not started a second time. CX names the pull request
  and how to continue it.
- If a queue cannot start, CX names what is wrong with each issue, and not only with the last one.
- An issue behind one with a question stays `pending` and says so. It used to show `skipped`.
- Single workflows with `--max-active` run in the order in which you handed them over.
- `cx-workflow` works in every subfolder of a repository.

### 🐛 Fixed

- **Codex did not know that it can send files to Discord** if CX was first installed with an early
  version. The installer kept its old text for Codex with every update. It now updates each text
  that CX ever shipped, and your own settings stay.
- Codex sessions with SSH missed the parts about boards and Discord files.
- A session could not start a queue if its repository was inside of the opened folder.
- A queue gave up an issue if a process of its stopped worker was still running for a moment. CX now
  ends that process or tries again. A session can ask for another try with
  `cx-workflow supervise QUEUE --retry NN`.

<a id="271"></a>

## 🔄 2.7.1 — 2026-12-29

A queue no longer gives up when GitHub does not answer for a moment, and it keeps going on a
busy computer. You can approve sensitive files on your phone.

### ✨ New

- **Approve sensitive files in Discord.** If CX asks about a file with a sensitive name, the
  notification shows the exact files and a button to allow them. It asks once more before
  anything happens. On your computer, use `cx workflows answer ID --approve-files --authorize`.
  A text answer, a policy rule and an assistant still cannot approve files.
- **A queue says why an issue waits,** for example because it names the same file as another one.
- **Try an issue again that could not start:** move its card back, or use
  `cx workflows supervise QUEUE --add NN`.

### 🔄 Changed

- In a queue that CX looks after, an issue with a new brief takes the next free place. Until
  now, it waited for the end of all the others.
- If a request to GitHub takes too long, the message says so.
- If an assistant leaves a question to you, `supervision-status` names you as the one to answer.

### 🐛 Fixed

- **A short outage of GitHub no longer makes all waiting issues fail.** CX starts nothing new,
  asks again with growing pauses, and goes on by itself. You get one message if it takes longer
  than 10 minutes. If GitHub answers only in part, each issue has its own next try.
- Issues in progress repeat a request that GitHub did not answer, instead of stopping. An issue
  whose pull request was merged just before an outage is closed afterwards. Until now, it was
  stuck, together with all issues that depend on it.
- A queue with two or more issues at the same time could stand still on a busy computer after
  an issue was finished. One issue always works now.
- A new card is not refused for an hour because GitHub did not answer once.

<a id="270"></a>

## 🔄 2.7.0 — 2026-12-29

Tell a session once to work on your project board or a list of issues, and CX does it without
you, also after the session ends. It notices when nothing moves and tells you what only you
can decide. Assistants also send you files in Discord, and you can answer the questions of a
workflow there.

### ✨ New

- **Work on a board or a list of issues without your input.** Say so in any session. A
  supervisor on your computer then works through the queue, also while no conversation is
  open. An assistant decides ordinary questions, interrupted issues and usage limits are
  handled where this is safe. You hear about each finished issue and what only you can decide,
  in the channel of that session and in the workflow channel. New cards join, and CX moves
  the cards. See [Keep a Queue Moving](docs/WORKFLOWS.md#keep-a-queue-moving).
- **Batches take up to 100 issues,** and `--exclusive` keeps heavy ones apart.
- **Assistants send you files in Discord,** such as plots, PDFs and logs. Ask for one. CX holds
  back a file in which it finds a password, key or token. See [Files](docs/DISCORD.md#files).
- **Restarted sessions join Discord again by themselves,** also after a restart of the bot.
  Until now, this took a message in the channel.
- **Answer the questions of a workflow in Discord.** The notification contains the whole
  question and an **Answer** button. The same workflow continues with your answer, also in
  a running batch. On your computer, use `cx workflows answer ID --text ANSWER --authorize`.
  An answer never approves sensitive files or raises a limit. See
  [Answer a Question](docs/WORKFLOWS.md#answer-a-question).
- **`cx-watch --alert-after SECONDS`** reports a check that keeps failing. Heartbeats name
  the last success, and `--once --exit-code` returns the result of the command. See
  [Read the Output](docs/WATCH.md#read-the-output).
- **`cx workflows leftovers ID`** lists and stops processes that a finished step left
  running, such as a test database. See
  [Leftover Processes](docs/WORKFLOWS-REFERENCE.md#leftover-processes).
- **`baseHead` and `candidateHead`** in `cx workflows status` and `list --json` name the
  first and the newest commit of the work.

### 🔄 Changed

- **An unchanged Codex configuration follows an update.** The installer replaces
  `config.toml` if it is still the one that CX shipped, and keeps yours if you changed it.
- **A busy computer no longer stops a whole batch.** With `--parallel`, one issue always
  works, and only further ones wait for a lower load.
- **Limits show what is left,** not what is used. The ⚠️ appears with 25% or less left.
- **Notices from before a revised brief say that they are outdated,** so that an assistant
  does not act on them.

### 🐛 Fixed

- **An open Claude Code session takes text files up to 512 KB,** also with tabs and Windows
  line endings. Until now, it refused files above about 58 KB.
- **Every question of a workflow notifies you.** Discord stayed silent when a workflow asked
  again after an answer.
- **Fewer needless questions while planning.** The planner knows that CX writes `Refs #N` and
  closes the issue itself after the merge. Tests that an issue asks for become acceptance
  criteria.
- **A question before the plan can be answered** without changing the issue and starting over.
- **Workers start on a busy computer.** A check at their start had only 5 to 8 seconds, and
  the issue then stopped with a *Native dispatch* error.

<a id="263"></a>

## 🔄 2.6.3 — 2026-12-29

Discord now shows what happens between two replies: the words of the assistant during its
work, what still runs in the background, and how much of your limits is used. Timers repeat
a request for you.

### ✨ New

- **Background work and usage in the channel.** After a reply, one silent note at the end of
  the channel lists what still runs, such as a build or an agent. It also shows how full the
  conversation is, how much of your 5-hour and weekly limits is used, and when they reset.
  `/status` lists the running work and the limits of all accounts. See
  [Background Work and Usage](docs/DISCORD.md#background-work-and-usage).
- **`/timer` in Discord** sends a text to a conversation at regular times, such as
  *check every hour whether the job is done*. It works with your project, environments and
  SSH connection, unlike the scheduled tasks of Claude and ChatGPT. A timer never interrupts
  the assistant and never piles up. See [Timers](docs/DISCORD.md#timers).

### 🔄 Changed

- **The *Working* message moves down** when the assistant writes something, so it stays at
  the end of the channel.
- **A message to a busy Claude Code session** is confirmed with one line that says it waits.
- **Replies to background tasks notify you** if your last message came from Discord.

### 🐛 Fixed

- **Messages of Claude Code during its work arrive.** In an open session, Discord showed
  only the final reply since 2.6.0. In phone-only use, some of these messages were missing.
- Messages of an open session no longer appear a second time after CX leaves it.
- An open Claude Code session no longer disconnects from Discord by chance.
- The report of a finished background task no longer looks as if you had typed it.
- After a terminal was killed, CX no longer asks about its connection for up to a week.
- A question that you answer by typing no longer keeps its buttons.
- Hindi, Tamil and similar scripts keep their vowel signs in the terminal.
- **Deleting a workflow** no longer stops because of a leftover symbolic link, and no longer
  asks about unsaved work if there is none. What CX still refuses is named with the next step.
- **The warning about files in `/tmp`** says whether they were too large, too many or could
  not be copied, and names the largest folders.
- **An issue workflow keeps the error of its watcher,** and repeats a slow read of the Codex
  history once instead of stopping.
- **`cx workflows issues --resume ID`** no longer needs `--cli` and `--account`, and
  `--fresh-checks` works for an issue in a stopped batch.

<a id="262"></a>

## 🔄 2.6.2 — 2026-12-28

Fixes for conversations that an old workflow blocked, for notices that stopped after a
revised brief, and for long tasks with a lot of output.

### 🐛 Fixed

- **An old interrupted workflow no longer blocks other conversations.** In 2.6.1, one that
  was cut off while starting could keep conversations of the same CLI from being opened in
  Discord, renamed, archived or deleted. The message was *A workflow is starting*. If a
  start really is in progress, CX now names the workflow and the command to look at it.
- **Notices go on after a revised brief.** `cx-workflow revise` used to end the notices to
  the conversation that started the workflow, without saying so. The conversation now stays
  registered, and waiting notices still arrive once. If you change the account or the
  Codex server, the message says what changed.
- **Long tasks with a lot of output finish.** CX used to stop a workflow with *Action output
  limit reached* after 2 MiB of output in one turn. It now reads the output as it arrives.
  Only a single event of more than 16 MiB, or more than 2 MiB of messages, still stops it.
- Special characters at the border of two parts of the output are no longer damaged.

<a id="261"></a>

## 🔄 2.6.1 — 2026-12-28

Change the model and effort of a conversation from Discord. Issue workflows survive a
restart of the computer, and they no longer stop because of a check that failed by chance.

### ✨ New

- **`/model` in Discord** shows the model and effort of a conversation and changes them
  from the next message on, for Codex and Claude Code. It also works while the
  conversation is open on your computer, and your draft stays. The choice stays with this
  conversation on both devices. The defaults of your account do not change. See
  [Work in a Conversation](docs/DISCORD.md#work-in-a-conversation).
- **Up to 25 correction rounds** for a workflow. New issue workflows allow 10 instead of 5.

### 🔄 Changed

- **Only real rounds count.** A step that never started and a check that failed by chance
  use up no round. A failed check runs a second time before CX sends the work back.
- **A passed local check is reused** while the commit and the check stay the same, for
  example after a comment or a finished CI run. To run all of them again, pause the
  workflow and use `cx workflows resume ID --fresh-checks`.
- After an interruption, Sessions, Discord and `cx workflows status` name the one command
  that is needed.

### 🐛 Fixed

- **An interrupted workflow can go on after a restart of the computer,** also in a
  correction round and in a batch. CX keeps commits, unfinished files, findings, rounds and
  the pull request. A new run with `--restart` is no longer needed. See
  [Recover an Interrupted Issue](docs/WORKFLOWS.md#recover-an-interrupted-issue).
- A workflow no longer stops for good with *Implementation produced no new commit* when
  nothing is left to correct.
- Two workflows that start at the same moment wait for each other instead of failing.
- An interrupted start of a workflow no longer blocks your new conversations in Discord.
- The newest effort levels of Codex, `ultra` and `persistent`, stay when you switch
  between phone and computer.
- The assistant knows that scheduled tasks and cloud agents run outside CX, and offers
  what works instead. See [Scheduled Tasks](docs/TROUBLESHOOTING.md#scheduled-tasks).

<a id="260"></a>

## 🔄 2.6.0 — 2026-12-28

Write from Discord into the session that is open on your computer. Delete a conversation
in one step, and keep workflows running when you use your phone.

### ✨ New

- **Your messages from Discord go into the open session** of Codex and Claude Code, with
  images. Nothing is taken over. Drafts, SSH, background work and files in `/tmp` stay,
  and the reply appears on both sides. Answer questions and approvals on either device.
  **Take over** stays for phone-only use. Turn it off with `cx discord join off`. See
  [Follow Work from the Computer](docs/DISCORD.md#follow-work-from-the-computer).
- **Discord follows your computer.** Renames, archives, restores and deletions from
  Sessions or a command appear in the menu and the channels within seconds. The bot
  catches up after it was off.

### 🔄 Changed

- **Deleting a conversation ends its open workflows itself,** also after a restart of the
  computer. You confirm once and need no `recover` or `cancel` first. CX still asks
  separately before it discards work. See
  [Delete a Conversation](docs/SESSIONS.md#delete-a-conversation-with-everything-beneath-it).
- The bot keeps a Codex session open while a workflow or a background command runs in it.
- **Closing CX no longer stops an issue workflow** that runs in its own container. Use
  `cx workflows pause ID` or `cx workflows cancel ID` to stop it.

### 🐛 Fixed

- A workflow gets its own container again when you start it from a session that was
  switched between computer and phone. In 2.5.3 it failed with *exit code 125*. If a
  service cannot start, the session now shows the reason.
- `cx workflows recover` no longer starts a workflow that has already ended.
- CX waits a moment while a workflow starts an assistant, and no longer refuses to open
  or delete other conversations with a wrong reason.
- Text after some emoji, such as ❤️, no longer disappears in the CX terminal.

<a id="253"></a>

## 🔄 2.5.3 — 2026-12-27

Delete a conversation with everything beneath it, and see at once when the Discord bot
or an issue workflow needs you.

### ✨ New

- **Delete a conversation with everything beneath it.** Its issue workflows go too, with
  their conversations, worktrees, local branches, containers and records. CX lists them
  first and asks separately about work that is not on GitHub. It works in Sessions, in
  Discord and with `cx sessions remove`. See
  [Delete a Conversation](docs/SESSIONS.md#delete-a-conversation-with-everything-beneath-it).
- **Delete a single workflow,** with **d** on its row in Sessions or with
  `cx workflows remove ID`.
- **See why a check of a workflow failed.** `cx workflows status` and the details in
  Sessions show its last lines. The assistant gets them too.
- **Guide a running workflow with comments.** Comments of owners, members and
  collaborators on the issue or the pull request reach the assistant and the reviewer in
  the next round. They cannot change the plan or skip a check.

### 🔄 Changed

- **CX tells you when the Discord bot is outdated,** in `cx discord status`, in the menu
  and after `./install.sh`.
- The Discord menu and `cx discord status` say why conversations are hidden and what to do.

### 🐛 Fixed

- The conversation menu loads again in Sessions and Discord when many conversations
  start with a very long prompt, such as those of issue workflows. A slow computer
  gets 60 instead of 15 seconds to read the Codex history.
- Every question of Claude Code in an open terminal reaches your phone at once.
- Claude Code no longer refuses to start with *history deletion is in progress* while
  CX tidies up for a moment. CX waits up to ten seconds first.

<a id="252"></a>

## 🔄 2.5.2 — 2026-12-27

Run issue workflows in private repositories on GitHub's Free plan, and keep the
Discord menu to your own conversations.

### ✨ New

- **Issue workflows run in private repositories on GitHub Free.** A fine-grained token
  is enough. CX finds the jobs that run on your pull requests, shows them in the plan
  and waits for all of them before it merges, also when GitHub does not let it read
  the branch rules. A failed job goes back to the assistant. See
  [Private Repositories on GitHub Free](docs/WORKFLOWS.md#private-repositories-on-github-free).
- `requiredChecks` in `.cx/workflow.toml` or your defaults file replaces the list that
  CX found. Checks that GitHub itself requires always stay required.
- **The Discord menu hides workflow conversations.** Tap **🤖 Show workflows** beside
  **Archived** to see them, with their issue number or task name. The bot remembers
  your choice.

### 🔄 Changed

- CX opens a normal pull request marked as work in progress if GitHub refuses a draft.
  It removes the mark before it merges.

### 🐛 Fixed

- **Enter** takes a conversation back from your phone while background work still runs.
  CX names the local tasks that ended. If you have to wait, the terminal says why.
- Conversations of a workflow no longer keep CX from finding the new conversation of a
  terminal, so the SSH connection stays with it more reliably.
- An open Codex question with an emoji no longer stops the return to the computer.
- The bot no longer gives up a message when a long Discord outage ends while it checks
  the connection.
- The Discord menu shows a new name, an archived or a deleted conversation at once, also
  while it refreshes.

<a id="251"></a>

## 🔄 2.5.1 — 2026-12-26

Move a conversation between your computer and your phone without losing your place,
and see work from the computer in Discord while it happens.

### ✨ New

- **Switch between computer and phone without losing your place.** Tap **Take over**
  in Discord, and press **Enter** in the terminal to take the conversation back. The
  SSH connection, the remote shell and commands that still run stay the same while the
  terminal is open. See [Switch between Phone and Computer](docs/DISCORD.md#switch-between-phone-and-computer).
- Added folders, the GitHub token file, your settings and files in `/tmp` (up to 256 MiB)
  come along. A switch never gives the assistant more permissions. If something cannot
  come along, CX names it or asks first.
- **Follow work from the computer on your phone.** While the terminal is open, the
  channel shows your prompts and each finished reply. It stays silent until the
  assistant asks you something. See [Follow Work from the Computer](docs/DISCORD.md#follow-work-from-the-computer).

### 🔄 Changed

- CX also asks whether you trust a folder that you add with `--add-dir` before it
  starts Claude. It remembers only a yes.
- The bot has a new banner. Run `cx discord appearance` to use it.

### 🐛 Fixed

- Codex conversations resume again with folders from `--add-dir`. Codex 0.180.0 ended
  them right after the start.
- An issue workflow can be restarted after you rename the issue. CX keeps the original
  branch name, also for issues in a batch.
- `cx workflows status` and `cx workflows events` accept the first eight or more
  characters of an ID. Commands that change a workflow say when they need the full ID.
- If Claude may not run commands during a review, the blocked workflow explains how to
  allow Bash or add the test with `--check`.

<a id="250"></a>

## 📱 2.5.0 — 2026-12-25

Use CX from your phone. Your own private Discord bot shows your conversations,
answers in seconds and hands them back to your computer when you return.

### ✨ New

**CX on your phone**

- Connect your own bot with `cx discord setup`. It checks the settings in Discord,
  prints the link that adds the bot to your server, and offers it a name and a
  picture. See [CX on Your Phone](docs/DISCORD.md).
- Every open conversation has its own channel. A menu lists all others: search,
  open, rename, archive or delete them, or start a new one. Renaming a channel
  renames the conversation in CX.
- Answer questions and approvals with buttons, add instructions while the assistant
  works, stop it, and send or receive files. The work of subagents appears in threads.
- Move between phone and computer in the same conversation. Only one side has it open
  at a time. Work from the computer appears in the channel afterwards.
- Start an issue workflow with `/workflow` and follow it on one card with its pull
  request, **Pause** and **Cancel**.
- Only you can use the bot, and only for projects that you add with `cx discord add`.
  Nothing connects to Discord until you set it up.

### 🔄 Changed

- The image contains Codex CLI 0.180.0 and Claude Code 2.1.358.
- Before CX starts Claude in a project for the first time, it asks whether you trust the
  project, and remembers the answer. See [Trust a Project](docs/WORKSPACES.md#trust-a-project).
- CX records the project and account of the conversations that you open in
  `data/conversations/`.

### 🚧 Known Limitations

- Messages, replies and the code in them pass through Discord and are stored there.
  Leave out projects that must not leave your computer.
- The computer that runs the bot must be on and connected.

<a id="241"></a>

## 📦 2.4.1 — 2026-12-25

### 🐛 Fixed

- An issue workflow no longer stops when a reviewer or coordinator puts its answer
  in a code block. This happened with Claude. A workflow keeps the version that it
  started with, so start the issue again if one stopped with *is not valid JSON*.
  See [Start Over After an Upgrade](docs/WORKFLOWS.md#start-over-after-an-upgrade).
- When an issue workflow cannot start in the background, CX shows the reason of the
  workflow, not a later note about another task.
- CX removes the files of deleted Claude conversations as soon as the last Claude
  session ends. Before, it did so only when you opened Sessions.

<a id="240"></a>

## 🚀 2.4.0 — 2026-12-25

Hand a GitHub issue to CX and get back a reviewed, merged pull request. This
release adds issue workflows, shared environments and downloads, and safer
installs. CX is now available under the MIT license.

### ✨ New

**Issue workflows**

- Start work on an issue with `cx workflows issue NN --authorize`, or ask your
  assistant to "implement #NN, use `cx-workflow`". A coordinator writes the
  brief, an implementer makes the change in its own worktree, and a separate
  reviewer checks it with fresh context.
- Follow every round on GitHub: a plan comment on the issue, an early draft PR
  and review comments with evidence. CX merges after acceptance and required
  checks, closes the issue and reports back to the session that started it.
- Run several issues with `cx workflows issues NN NN`. They run one after
  another by default. Add `--parallel --max N` to run independent issues at the
  same time. CX orders dependent or overlapping issues, merges one PR at a
  time and brings open PRs up to date when the default branch moves.
- Preview the plan with `--dry-run`, stop at a draft PR with
  `--stop-at draft-pr`, and override checks and limits per run.
- CX asks instead of guessing when an issue is unclear, a change is sensitive
  or progress stalls. Uncertain GitHub writes are never repeated automatically.
- Watch progress with `cx workflows list` and `cx workflows watch`. Stop,
  revise, recover, restart or clean up a run from the host.

**Sessions**

- See workflows as a tree under the conversation that started them, with
  elapsed time, current role and worker output. Filter them with the Workflows
  setting (`All`, `Hide` or `Only`).

**Environments and downloads**

- Share package downloads across projects. Choose the location with
  `CX_CACHE_HOME` and manage it with `cx cache path` and `cx cache clear`.
- Share named environments across projects with `@shared/NAME` and
  `cx-env shared`. Clones of the same repository can share one environment store;
  inspect or adopt stores with `cx env which` and `cx env adopt`.
- Find editable installs that point at temporary worktrees with `cx-env doctor`.

### 🔄 Changed

- The image pins Codex CLI 0.178.0 instead of installing `latest`, and includes
  Python 3. Rebuild the image when you upgrade.
- New installations turn off Codex's offer to update itself, which cannot work in
  the read-only image. Rebuild the image to change its version.
- The installer keeps the three newest program backups. Change this with
  `./install.sh --keep-backups N` or `--keep-backups all`.
- Project and shared environments stay on `PATH` in Codex and Claude command
  shells.
- Every guide in the [handbook](docs/README.md) is rewritten around what you want
  to do. Issue workflows have a guide and a separate reference. Links to older
  sections still work.

### 🐛 Fixed

- Install, upgrade and uninstall work when `PREFIX/share/cx` is a symlink, for
  example to a larger drive. The package cache and shared environment store
  also accept symlinked parent directories.
- Cancelling a tracked SSH command recovers at the Bash prompt. If CX cannot
  confirm the result within five seconds, it reports the outcome as unknown.
- `cx-watch` reads GitHub in smaller pages and keeps GitHub's error status.

### 🔒 Security

- Workflow events, watch state, errors and reports redact secret environment
  values and token-shaped strings.
- Workflow checks run with a filtered environment and a private temporary
  directory.

### 📄 License

- CX is released under the [MIT license](LICENSE). Bundled libraries keep their
  own licenses: `pyte` is LGPL v3 and `wcwidth` is MIT.

### 🚧 Known Limitations

- Issue workflows were tested on GitHub.com with Codex CLI 0.178.0 and Claude
  Code 2.1.323, for single issues and parallel batches. Resuming a batch after
  its service stopped was tested live with Codex only.
- GitHub merge queues are not supported. CX stops before merging.
- If a run is interrupted while a worker is active, CX keeps the work and asks
  the owner to decide how to continue.
- Plan and usage limits of your Codex or Claude account still apply. Parallel
  runs use them up faster.

<a id="230--2026-12-04"></a>

## 📦 2.3.0 — 2026-12-04

- Add CX-22 session archiving and retrieval. Use `a` to archive
  stopped conversations, `u` to restore only, and Enter to restore and resume.
  Codex uses native archive RPCs; Claude stores CX-owned archive metadata.
- Open Sessions for normal managed local and SSH interactive launches, including
  model options. Offer archived-only retrieval, a New Conversation action, and
  return to Sessions after normal exit while preserving explicit task/resume intent.
- Cancel delayed restore-and-resume switches when Sessions closes, and retain
  Claude's native agent selection across New Conversation and same-CLI resume.
- Route Codex sandbox and approval options into Sessions and retain their long,
  short, equals, and attached forms when starting or resuming conversations.

- Verify live archive/routing workflows for Codex and Claude, locally and over
  SSH, in installed and portable editions through owner-reported acceptance.
  See the [CX-22 validation record](docs/MAINTAINING.md#cx-22-archive-and-routing-validation).

<a id="221--2026-11-24"></a>

## 📦 2.2.1 — 2026-11-24

- Match ordinary fresh Claude sessions to their history rows using a native
  session UUID, so switching back restores the running process and draft.

- Fix deletion of idle Claude conversations while another
  Claude assistant is open. Remove the selected row from CX immediately, queue
  disk cleanup until Claude writers exit, and preserve updates to shared indexes.

<a id="220--2026-11-23"></a>

## 📦 2.2.0 — 2026-11-23

- Teach Codex and Claude startup prompts when and how to use `cx-watch`,
  including independent remote polling, background monitors and restart state.

- Recover stale Claude writer leases during session maintenance after verifying
  the host process has exited and no active Docker container can write that
  history. Keep deletion blocked when ownership or container status is uncertain.

- Fix Codex chat deletion from Sessions failing with `ENOENT` for
  `/codex-home/sessions`. Recreate shared history links at the same stable
  Codex home used by listing before invoking native deletion.

- Add `cx-watch` for change-driven GitHub, command, and file monitoring
  with persistent state and independent SSH polling. Track same-head CI reruns
  and watch configured aliases from local or SSH sessions. The owner confirmed
  the requested integration test passed; see the
  [validation record](docs/MAINTAINING.md#cx-18-watcher-and-session-maintenance-validation)
  and [watcher guide](docs/WATCH.md). Rebuild the image and restart CX to use it.

- Open Sessions automatically after the first Bash prompt and successful setup
  in managed interactive SSH launches. Start the selected assistant if history
  discovery succeeds with no eligible sessions. `Ctrl-] c` remains available for
  manual handoff. See the [SSH guide](docs/SSH.md#connect-with-an-existing-alias)
  and [PR #20](https://github.com/BenjaminHerrera/CX/pull/20).
- Add `cx test_connection` to check startup, authentication, and provider
  reachability for Codex and Claude. It uses temporary homes and leaves no saved
  conversations. It returns status 1 if either check fails. See the
  [connection check guide](docs/USAGE.md#test-both-provider-connections).

- Add GitHub CLI to the CX image for Codex and Claude in local and SSH sessions.
  Rebuild the image in either edition, then set `CX_GH_TOKEN_FILE` when launching
  an assistant. The maintainer confirmed Docker verification and live GitHub
  authentication. See [GitHub CLI setup](docs/ACCOUNTS.md#github-cli-access)
  and [PR #19](https://github.com/BenjaminHerrera/CX/pull/19).

<a id="213--2026-11-21"></a>

## 📦 2.1.3 — 2026-11-21

- Fix [CX-15](https://github.com/BenjaminHerrera/CX/issues/15) by keeping Codex
  history paths stable across Sessions launches. Repair old menu paths when
  the exact managed transcript can be verified by full session ID.
- Skip corrupt or truncated Zstandard rollouts during repair so other sessions
  remain visible. Verified that the same conversation appears across two fresh
  Sessions helper containers on the Docker host.

<a id="212--2026-11-21"></a>

## 📦 2.1.2 — 2026-11-21

- Fix [CX-13](https://github.com/BenjaminHerrera/CX/issues/13) by making the
  root-owned SSH MCP adapter readable by the session user, even when source
  files have mode 0600. Rebuild the Docker image for either edition.
- Check MCP initialization and tool discovery as the session UID/GID before
  launching Codex or Claude. Startup errors include bounded diagnostics and
  rebuild guidance. The check runs without network, credentials or SSH access.
- Verified the restrictive-source Docker build, both packaged launchers and
  native `ssh_status` calls through Codex and Claude against a simulated bridge.
  See the [CX-13 validation record](docs/MAINTAINING.md#cx-13-validation-target-v212).

<a id="211--2026-11-16"></a>

## 📦 2.1.1 — 2026-11-16

- Size the Sessions metadata column to the longest metadata in the filtered
  list, reducing excess padding while keeping separators aligned across pages.
  Narrow layouts still reserve room for session names.

<a id="210--2026-11-16"></a>

## 📦 2.1.0 — 2026-11-16

- Style Help Menu after the alias reference, with a yellow banner, section rules,
  shortcut badges with one space on each side and aligned descriptions. List
  only keybindings, without unrelated information entries.

- Add Ctrl-] ? Help Menu to every CX header, including Sessions modal views,
  SSH login/disconnection and assistant screens. Restore drafts, focus and menu
  state on Esc; keep pasted text and bare question marks as ordinary input.
- Standardize headers as VIEW[/account]  --  Ctrl-] ?: Help Menu. Move other
  shortcut hints into help and show notices/history offsets separately.

<a id="201--2026-11-16"></a>

## 📦 2.0.1 — 2026-11-16

- Switch Sessions immediately on Enter while preserving the previous assistant
  process, saved screen and draft; restore running sessions without replaying
  tasks. Keep SSH work/authentication gates and Claude writer leases intact.
- Default Sessions to name sorting and compact rows, with separate right-aligned
  CLI/update metadata and a stacked layout on narrow terminals. Pad metadata to
  align vertical separators; color Codex rows light blue and Claude rows orange.

- Add a task-oriented user handbook and generated GitHub wiki, covering both
  CLIs, session management, SSH/Slurm, imports, persistence and upgrades.
  Update contributor guidance to branch from main after v2 integration, and
  check documentation links/anchors and wiki generation in CI.
- Simplify the Sessions banner and separate assistant/account labels from filter
  controls. Show local session shortcuts without SSH hints, and keep transport
  notices visible below the menu banner.

- Restyle Sessions after Codex's resume picker: searchable named rows, relative
  update times, CLI/status/sort controls, density toggle and a position footer.
  Hide internal Codex reviewer/subagent threads by default; F2 opts into them
  without hiding user conversations that happen to share their names.

- Add a saved blue Sessions menu in managed local and SSH sessions: Ctrl-] s,
  cursor/page navigation, stable names, persistent rename and confirmed deletion
  through the existing removal backend. Keep instance-local active selection and
  preserve previous assistants as running sessions during immediate switching;
  never inject a quit command or replay a task. Keep SSH command/allocation state in the bridge.
- Discover Codex history with paginated native APIs and persist explicit native
  names with thread/name/set. Keep per-CLI/UUID explicit CX names above imported
  titles, and show neutral labels for unnamed histories instead of chat previews.
- Protect Claude deletion with conservative managed-writer leases and an atomic
  deletion gate. Record live terminal/Docker/site checks separately from fixtures.

- Add a standalone native session import script for Codex and Claude, with
  dry run, custom paths, duplicate/conflict handling, private independent copies
  and index merging. Preserve native originals and exclude credentials/settings;
  validate durable backing files for SQLite-projected/paginated histories
  instead of rejecting every cached session. Add explicit `--skip-unavailable`
  for missing/truncated rollouts and dependent histories; never merge databases.
- Add `cx sessions remove ID` for managed Codex and Claude histories, with
  CLI disambiguation, native Codex deletion, transcript/index cleanup and
  protection against unrelated-session deletion. Show full IDs in the CX
  Codex resume picker.
- Add `cx accounts remove NAME` with CLI disambiguation, matching automation
  default cleanup, and preservation of shared conversation history.
- Add Claude SSH launch guidance and session-only cx_ssh MCP registration through
  built-in agent adapters. Preserve shared command tracking and native ownership.
- Validate Claude SSH MCP conflicts against container-visible paths and active
  project configuration; preserve single-value settings and task arguments.
- Use installed Claude option declarations when validating SSH MCP configs,
  including configurations following session names or agent definitions.
- Identify the selected agent/account in the blue assistant terminal bar.

- Establish the `v2` integration workflow for multi-CLI/account development,
  including CI on integration pushes and implementation PRs targeting `v2`.
- Add named Codex/Claude accounts, explicit subscription/API-key login, an
  interactive combined picker, and noninteractive automation defaults.
- Isolate profile credentials, settings, plugins and caches while sharing native
  conversation history and resume metadata within each CLI. Preserve explicit
  `CX_CODEX_HOME` legacy mode; leave existing native homes untouched.
- Build Claude Code 2.1.323 alongside Codex, disable Claude self-updates, add
  `CX_CLAUDE_VERSION` and `CX_DATA_HOME`, and translate common `exec` tasks.
- Load Claude project instructions/settings/MCP without wrapper repository edits,
  append cx guidance and refresh prompt context on resume. Reject root bypass.
- Load AGENTS-only project instructions at startup through native imports with
  deduplication; consume wrapper escapes so forwarded native options are parsed.
- Add shared Codex history discovery for interactive managed `resume`, then hand
  the selected ID to native Codex while preserving ownership checks. Direct
  cross-account subscription resume was confirmed by the user; picker host
  validation remains open.
- Add account/adapter and real-CLI loopback regression suites. Live provider
  login and Docker checks remain open gates; Claude SSH parity belongs to CX-2.
- Simplify the README and add a documentation index, contributor and development
  guides, support/security/conduct policies, and repository instructions for agents.
- Add GitHub issue forms, a pull request template, offline CI, and maintainer
  guidance for repository settings, triage, review, and releases.
- Include the new documentation in source archives and installed program files.
- Document manual GitHub protection setup; remove the one-time setup script
  and ruleset payload from the repository and distribution archives.

<a id="121--2026-11-09"></a>

## 📦 1.2.1 — 2026-11-09

- Add `cx --setup-slurm SSH_ALIAS --shared-dir /path` for per-server shared
  tracker directories and remote hook installation. Save settings separately
  for each SSH alias without requiring Docker or changing SSH configuration;
  an optional job-ID pattern handles site-specific allocation messages.
- Require explicit per-server Slurm setup for interactive allocations instead
  of using an Alpine-specific fallback; recognize standard Slurm submission and
  queue messages and lock the confirmed job ID for the session.
- Add interactive MCP sessions for the existing `cpu` and `gpu` functions.
  Confirm an allocation-shell startup marker against the Slurm job ID before
  allowing framed commands; support polling, cancellation, and shell exit.
- Add a remote Bash startup hook and private shared-directory rendezvous for
  Slurm configurations using `--export=NONE` and GNU screen.
- Preserve manual SSH handoff, the persistent login shell, existing CLI tools,
  and explicit authorization for Slurm allocations. Never replay uncertain work.
- Add simulated allocation, real-PTY, marker-fragmentation, and MCP tests.
- Verify live CPU and GPU `sinteractive` allocations on Alpine, including
  compute-node command execution and allocation cleanup.

**Upgrade:** run `./install.sh`, install the remote startup hook, and restart
cx. The image must be rebuilt for the new MCP tools. See
[upgrade instructions](docs/INSTALL.md#upgrading-to-121).

<a id="120--2026-11-09"></a>

## 📦 1.2.0 — 2026-11-09

- Add automatic, session-only cx_ssh MCP registration for --ssh sessions,
  with --no-ssh-mcp opt-out and explicit missing-adapter/conflict errors.
- Expose ssh_status, ssh_exec, ssh_poll, and ssh_cancel through a container
  stdio adapter using locked SDK dependencies and the existing private socket.
- Track commands in the host bridge across MCP restarts and tool-call timeouts.
  Preserve one persistent shell, CLI compatibility, manual authentication,
  renderer styling, and SSHFS browsing. Never replay commands automatically.
- Bound output and completed records, report truncation and unknown outcomes,
  and support explicit one-shot Ctrl-C requests without promising rollback.
- Add protocol, tracked-command, SDK-client, and wrapper regression coverage.

**Upgrade:** run `./install.sh` with its default image build and restart cx.
Automatic MCP requires the new image; older images can use --no-ssh-mcp.
See [upgrade instructions](docs/INSTALL.md#upgrading-to-120).

<a id="114--2026-11-08"></a>

## 📦 1.1.4 — 2026-11-08

- Restore wheel scrolling in SSH mode. Route wheel events to mouse-aware
  applications or browse up to 2,000 saved terminal lines per normal/alternate
  screen, including output moved by explicit scroll commands. Keep history
  positions across session switches and new output.
- Enable wheel capture by default. Hold Shift while dragging to select text;
  Ctrl-] m toggles capture for plain dragging. Ctrl-] b or typing returns from
  renderer history to the live view. Clicks and drags never enter child PTYs.
- Preserve dim placeholder text, shaded prompt backgrounds, underline styles
  and colors, hidden/overlined text, and existing bold/italic/reverse styles.
  Keep indexed colors as terminal palette references and retain RGB colors.
- Cache startup terminal theme replies for application color queries without
  injecting responses into authentication or chat input. Forward the host's
  COLORTERM capability to containers. Vendor sources remain unchanged.
- Add wheel routing/encoding, history isolation/pinning, style round-trip,
  theme-reply isolation, and independent native-terminal regression checks.

**Upgrade from 1.1.0–1.1.3:** run `./install.sh --no-build` on the host
and restart SSH-mode sessions. The existing 1.1.0 image remains compatible.
Selection now uses Shift-drag while wheel capture is on. See
[upgrade instructions](docs/INSTALL.md#upgrading-to-120).

<a id="113--2026-11-08"></a>

## 📦 1.1.3 — 2026-11-08

- Keep native drag-to-select available in SSH mode, including after switching
  sessions. Disable application mouse capture and discard late mouse reports
  so they cannot enter password fields or prompts.
- Report mouse modes as disabled to both applications. Local sessions
  without `--ssh` retain their usual mouse behavior.
- Document Windows Terminal copying, the Shift-drag workaround for older
  sessions, and the application mouse-control limitation. Add regression
  tests for repeated switching, mouse-mode queries, and late reports.

**Upgrade from 1.1.0–1.1.2:** run `./install.sh --no-build` on the host
and restart SSH-mode sessions. The existing 1.1.0 image remains compatible.
See [upgrade instructions](docs/INSTALL.md#upgrading-to-120).

<a id="112--2026-11-08"></a>

## 📦 1.1.2 — 2026-11-08

- Give SSH and Codex independent saved terminal screens, cursors, alternate
  buffers, and scroll regions. Background output updates only its own screen;
  switching redraws current content instead of replaying raw output.
- Add a persistent full-width top bar: green for SSH and blue for CODEX.
  Notices stay in the reserved row and applications cannot clear or scroll
  over it. Application PTYs receive the remaining window height.
- Answer terminal display queries against each session's virtual screen,
  and preserve content across resizing.
- Add Ctrl-] q to exit an SSH-mode session while retaining Ctrl-] r/c for
  switching. Restore the enclosing terminal screen when cx exits.
- Bundle unmodified pure Python pyte/wcwidth sources and licenses. No tmux or
  host Python package installation is required for SSH mode.
- Add screen-isolation, color, Unicode, alternate-buffer, resize, and independent
  native-terminal checks. tmux is used only as an optional test terminal.

**Upgrade from 1.1.x:** run `./install.sh --no-build` and restart SSH-mode
sessions. The 1.1.0 image remains compatible; older installations still need
the workspace/image migration. See [upgrade instructions](docs/INSTALL.md#upgrading-to-120).

<a id="111--2026-11-08"></a>

## 📦 1.1.1 — 2026-11-08

- Fixed Ctrl-] r sending `stty echo` into password/MFA or other interactive
  input. Switching between established terminals now changes input routing
  without typing commands into either application.
- Route terminal query replies back to their requesting PTY, buffer split
  escape sequences, and discard unsolicited/stale reports. Restore common
  input modes per terminal, including Windows Terminal and enhanced keyboard
  modes, so delayed replies and key releases do not become prompt text.
- Preserve bracketed paste and the original remote TTY settings, hide internal
  command framing from output, and initialize PTY dimensions before launch.
- Added authentication, terminal-response, keyboard-release, paste, Unicode,
  and Windows Terminal protocol regression tests. Real Windows Terminal,
  live SSH/MFA, and Docker validation still require host testing.

**Upgrade from 1.1.0:** run `./install.sh --no-build` from this release and
restart all SSH-mode cx sessions. This release changes host-side supervision;
the 1.1.0 container image remains compatible. Credentials, configuration,
project paths, and environment stores are preserved. Older installations
still need the 1.1.0 image/layout migration. See
[upgrade instructions](docs/INSTALL.md#upgrading-to-120).

<a id="110--2026-11-06"></a>

## 📦 1.1.0 — 2026-11-06

- Added optional host SSH sessions using existing SSH configuration, keys,
  agents, and interactive authentication/MFA. Terminal handoff preserves a
  remote Bash shell; `cx-remote` provides command execution and status.
- Added optional SSHFS browsing at `/workspace/remote`, read-only by default
  and writable with `--ssh-mount=rw`, while retaining remote command execution.
- Added repeatable `--add-file FILE` for individual local read/write mounts
  without exposing their parent directories. Files and added directories
  share collision-safe names; standalone files require in-place writes.
- Grouped project mounts under `/workspace/main`, `/workspace/cx-external`,
  and `/workspace/remote`. Sessions start at `/workspace`; non-interactive
  exec tasks skip the Git check for that parent directory.
- Added session instructions for the selected SSH host, remote directory,
  mount path/mode, terminal interaction, and individual-file limitations.
- Styled pre-SSH connection help to match the shell command references.
- Extended offline tests, Docker verification, and release packaging to cover
  the new helpers and mount options. Consolidated user and maintenance docs.

**Upgrade:** rebuild the image and restart sessions. Update scripts using
old container paths. Existing installed system configuration is preserved;
compare it with the new defaults. Credentials, environments, and host project
paths are unchanged. See [upgrade instructions](docs/INSTALL.md#workspace-migration-from-10x).

<a id="100"></a>

## 📦 1.0.0

Based on the externally supplied cx launcher, Dockerfile, cx-entrypoint,
cx-env, and cx-config/config.toml.

- Added a user installer, managed upgrades with backups, and an uninstaller.
- Added a relocatable portable launcher with private data storage.
- Replaced hardcoded build/configuration paths with package-relative paths.
- Added `--build`, `--doctor`, and `--version`; help works without Docker.
- Made terminal allocation conditional so piped `exec` commands can run.
- Applied root and credential overlap checks to shell and normal workspaces.
- Made ignored directory mounts explicitly read-only.
- Added documentation, release archives/checksums, and offline regression tests.
- Added a real Docker verification script for both extracted editions.
- Kept source maintenance tools out of installed runtime folders.

The supplied container dependency versions, environment selection behavior,
and persistent-package approval instructions are retained. The original
external files were used as input and were not modified.

# Gvidanto user guide

This guide is for the owner of a project who wants Gvidanto to carry a task
through phases, pull requests and independent reviews. It covers installation,
both ways of giving a task, the first survey, how the plugin is built, what it
may and may not do on its own, how it recovers, how it waits, and how to turn
everything off again.

Requirement IDs (`R-…`) refer to [SPEC.md](SPEC.md), decisions (`D-…`) to
[DECISIONS.md](DECISIONS.md). What was really run, what was simulated and
what was not run is in [VERIFICATION.md](VERIFICATION.md). What the plugin
runs, sends and stores is summed up in [PRIVACY.md](PRIVACY.md).

Contents:

1. [Installation](#installation)
2. [Giving a task: the two input modes](#giving-a-task-the-two-input-modes)
3. [The first survey](#the-first-survey)
4. [Architecture](#architecture)
5. [The permission model](#the-permission-model)
6. [One phase, from branch to merge](#one-phase-from-branch-to-merge)
7. [Crash recovery and moving between sessions](#crash-recovery-and-moving-between-sessions)
8. [Isolation between tasks](#isolation-between-tasks)
9. [Waiting states and wake-ups](#waiting-states-and-wake-ups)
10. [Loop protection, disputes and the owner's answer](#loop-protection-disputes-and-the-owners-answer)
11. [Run reports](#run-reports)
12. [Command reference](#command-reference)
13. [Known limitations](#known-limitations)
14. [Disabling and removal](#disabling-and-removal)

## Installation

Gvidanto is a Claude Code plugin named `gvidanto`. Its repository is also a
plugin marketplace named `gvidanto`, so the plugin's full name is
`gvidanto@gvidanto`. It has no tag and no GitHub release; it is installed
straight from the repository (D-081). A submission to the official Claude
plugin directory needs the owner's fresh explicit approval (D-112, which
withdraws the authorisation of D-090); the directory, not this guide, shows
whether it is listed, and installation from the repository works either way.

Whatever the route, install **one copy** per project: the plugin, or the
fallback, never both (R-COMPAT-2).

### Local, from the GitHub repository

```
/plugin marketplace add George2012/gvidanto
/plugin install gvidanto@gvidanto
```

The same from a terminal: `claude plugin marketplace add George2012/gvidanto`,
then `claude plugin install gvidanto@gvidanto`. Start a new session afterwards.
On Windows, type the commands and the slash commands of a headless session
(`claude -p "/gvidanto-status"`) in PowerShell or `cmd`: Git Bash rewrites an
argument that starts with `/` into a path unless `MSYS_NO_PATHCONV=1` is set.

### Updating

A new version does not arrive by itself. Update the marketplace copy first,
then the plugin, and start a new session:

```
claude plugin marketplace update gvidanto
claude plugin update gvidanto@gvidanto
```

`claude plugin list` shows the installed version. `/gvidanto:version`
(`/gvidanto-version` in the fallback) names the version the session runs and
the state schema it reads and writes, and reads nothing of the project;
`/gvidanto:doctor` names the version among its other findings. Neither knows
whether a newer version exists. A run that is under way stays as it is:
the new version reads its state, and a run saved by an earlier version is
migrated when it is loaded. A cloud session loads the version your account
has when the session starts; a session that is already open keeps the
version it started with. How the account's copy is updated is described
under "Claude Code on the web".

The other direction does not work: once a newer version has saved a run, an
older one cannot read it. This matters when the same run is continued from
two places, for example your machine and cloud sessions, or a session left
open across an update. The older version changes nothing and refuses every
command for that run. From 0.1.3 on the refusal says "the state was saved by
a later version of Gvidanto"; versions before 0.1.3 say "the state has the
wrong fields" and name a field they do not know. Update the plugin in the
place that refuses, and start a new session there. Update every place that
continues a run before you start the run.

### Rolling back

There are no tags: a version is a commit of the repository. To go back to
an earlier version, install it from a clone that has that commit checked
out:

```
claude plugin uninstall gvidanto@gvidanto
claude plugin marketplace remove gvidanto
git clone https://github.com/George2012/gvidanto.git
git -C gvidanto checkout <commit>
claude plugin marketplace add ./gvidanto
claude plugin install gvidanto@gvidanto
```

`git -C gvidanto log --oneline -- gvidanto/__init__.py` lists the commits
that changed the version. Start a new session and check with
`/gvidanto:version`; a version before 0.1.4 has no such command, and there
the line `plugin.manifest` of `/gvidanto:doctor` shows the version. Keep the
clone: the marketplace is that folder, and the
installed version follows what the clone has checked out when you update.

A roll-back changes the plugin only. The records of your runs, the branches
and the pull requests stay as they are, and the rule above holds: an earlier
version refuses a run that a later state schema saved. Versions 0.1.3, 0.1.4,
0.1.5 and 0.2.0 share state schema 6, so a run moves between them in both
directions; 0.1.2 and earlier cannot read a run that 0.1.3 or a later version
saved. The copy of your claude.ai account, which cloud sessions load, follows
the repository; choosing an earlier commit there was not tried.

### Local, from a clone or from the package

Add the folder of a clone as a marketplace and install from it:

```
git clone https://github.com/George2012/gvidanto.git
claude plugin marketplace add ./gvidanto
claude plugin install gvidanto@gvidanto
```

`claude --plugin-dir ./gvidanto` loads the clone for one session without
installing anything.

The package is a reproducible zip of the plugin, built from the commit the
clone has checked out (D-078): the manifests, the icon, the skills, the
agents, the module, the launcher, the wake-up template, the README and the
licence. Two
builds of one commit are byte for byte the same; the command prints the
SHA-256. Unpacked, its `gvidanto` folder is a marketplace like the clone:

```
python gvidanto/scripts/gvidanto.py package --out dist
```

### Claude Code on the web

A copy installed on your computer is not available in a cloud session
(R-COMPAT-2). Add the plugin to your claude.ai account:

1. Open [claude.ai/customize/plugins](https://claude.ai/customize/plugins)
   and add the marketplace `George2012/gvidanto`. Then install the plugin
   `gvidanto` from the list of that marketplace: adding the marketplace alone
   installs nothing, and the plugin must appear among your own plugins. On
   Team and Enterprise plans an owner of the organisation decides whether you
   may add a marketplace.
2. Start a **new** cloud session on your repository; a running session does
   not pick the plugin up.
3. Check that it loaded: run `/gvidanto:doctor`. Its report lists the skills
   and agents of the package under `plugin.components` and adds, from what
   the session can see, whether each agent is available as
   `gvidanto:<role>`. Expected: session kind `cloud`, `env.graphql`
   `UNSUPPORTED`, `github.repo` `PASS`, every agent available, and "Nothing
   was changed" at the end.

This route ran in P7 (2026-12-25): with the marketplace added but the plugin
not installed, a cloud session answered "Unknown skill"; after the
installation the plugin loaded in an interactive and in a scheduled cloud
session ([VERIFICATION.md](VERIFICATION.md), section 6), and a run was
started, continued by a scheduled session and finished there (section 7).

A cloud session loads the plugin when it starts, and a session that is
already running keeps the version it started with. Do not assume that a new
version has arrived: `/gvidanto:version` names the version the session runs
(so does the row `plugin.manifest` of `/gvidanto:doctor`). In P7, after a new version was merged, the owner opened
the plugin list at claude.ai (the plugin was listed there, and no control to
update it was visible; whether it was installed again there was not
recorded), and the next new session ran the new version. Whether a new
session gets a new version without a step at that list was not tested. When
`doctor` names an old version, open the list at claude.ai/customize/plugins,
install the plugin from the marketplace's list again where the page offers
it, and start a new session.

**What a cloud session cannot read.** GitHub is reached through a proxy
there. It lets the module read the repository, its branches, pull requests,
reviews, comments, checks and workflows, but not the environments, and the
session's GitHub access may not list deployments. The module cannot tell
then whether a push or a merge deploys something, so it treats the two as
possibly present (D-092):

- it asks for the right `deploy` together with the other rights, and pushes
  and merges only with it;
- `--store-branch` is refused unless you also give `--store-deploy-unknown`,
  which says that you accept a push to the service branch without that
  knowledge. Signs that were read (an active workflow, an environment, a
  recorded deployment, GitHub Pages) are never set aside by it.

Check the repository's settings yourself before you accept: the module
cannot.

A run that will go on in a cloud session is best started in one. Started
where the two lists could be read and were empty, a run was never asked
about `deploy`. Continued in the cloud, it stops before its next push, and
that stop asks for a new run with the right; at a merge the gate refuses and
names the missing right. The module does not add a right to a run that is
under way.

**The target branch.** A cloud session works on a branch of its own. Without
`--target` the module takes the repository's default branch, as the remote
names it, never the session's branch. When the remote does not answer, the
start is refused and asks you to name the branch with `--target`. A target
that has no commit in the clone is refused with the commands that fetch it;
a clone that follows a single branch needs
`git remote set-branches --add origin <branch>` before the fetch.

### Fallback installation

The fallback puts the same sources into the project itself, where Claude Code
loads a project's own skills and agents (D-083):

```
python "<path to a clone>/scripts/gvidanto.py" install-fallback --project "<path to your project>"
```

| Path in the project | Content |
| --- | --- |
| `.claude/gvidanto/` | The module and the files of the package: the explicit module location |
| `.claude/gvidanto/fallback.json` | The record of the installation: every file with its SHA-256 |
| `.claude/skills/gvidanto-<name>/SKILL.md` | The skills; the commands are `/gvidanto-doctor`, `/gvidanto-start`, `/gvidanto-status`, `/gvidanto-pause`, `/gvidanto-resume`, `/gvidanto-continue`, `/gvidanto-report`, `/gvidanto-version` |
| `.claude/agents/gvidanto-<role>.md` | The roles: `gvidanto-planner`, `gvidanto-implementer`, `gvidanto-reviewer`, `gvidanto-expert` |

From a Git clone of the plugin the installation takes the files of the commit
`HEAD` names, as `package` does: a file that is untracked, ignored or changed
in the clone is never installed, and the output names the commit and the
changed or new files it left out (D-083). From an unpacked package it takes
the files on disk.

The installed skills start the module as
`python3 "${CLAUDE_PROJECT_DIR}/.claude/gvidanto/scripts/gvidanto.py"`, and the
module's guides name the same launcher. Where a message of the module names
`/gvidanto:<name>`, use `/gvidanto-<name>`; each installed skill says so.

The installation refuses, and changes nothing, when:

- a file or folder it would write is already there and it did not write it;
- the target is the plugin's own directory, or the plugin it runs from lies
  inside the project;
- the plugin `gvidanto` is enabled for the project in the user's, the
  project's or the local settings (`enabledPlugins` in
  `settings.json`, `.claude/settings.json`, `.claude/settings.local.json`; a
  later one overrides an earlier one), or one of these files cannot be read;
- it runs in a Claude Code session that loaded the plugin.

What it cannot see: managed settings of an organisation, a session started
with `--plugin-dir`, and a plugin added at claude.ai for cloud sessions. Do
not combine those with the fallback. When you later run `/gvidanto-doctor`
from the fallback, it fails `plugin.copies` if the plugin is enabled as well;
the plugin's own doctor fails it when it finds `.claude/gvidanto/` in the
project.

Running `install-fallback` again brings an earlier installation up to date.
`uninstall-fallback` removes it (see [Disabling and removal](#disabling-and-removal)).

For a cloud session, commit the three folders to the repository: the session
starts from a fresh clone, and Claude Code documents that it loads the
project's `.claude/skills` and `.claude/agents` there. This was not run while
this version was built. Commit them only on purpose: they then reach
everybody who clones the repository.

The continuation handler refuses to run from the fallback: a wake-up may be
opened on the head of a pull request, so it takes its rules only from an
installed plugin, never from the project (R-WAIT-7, D-076). Use the plugin when
you want scheduled wake-ups.

A session opened on the head of a pull request may still load that head's own
project configuration as Claude Code does for any session: `.claude/settings.json`
with its hooks, `.claude/skills`, `.claude/agents` and `CLAUDE.md`. Gvidanto cannot
prevent that. Trigger wake-ups only on events of pull requests you trust (the
run's own branches, `gvidanto/<run>/...`, where the platform offers a filter),
not on pull requests from forks. This was not checked in a cloud session.

## Giving a task: the two input modes

Gvidanto decides the mode from the text by fixed rules, never by a guess of a
model (D-028). A request is a plan only when it marks its stages itself, with a
stage word and a number ("Phase 2", "Stage 2", "Этап 2") or with a stage
identifier ("P2"). Without such markers the mode is `GOAL`, which leads to
questions instead of assumptions. A numbered list of wishes is a goal, not a
plan.

### `GOAL`: a goal in your own words

```
/gvidanto:start Add CSV export of the report, with tests and documentation
```

1. The Planner reads the request and the repository, read-only, and lists
   what is unknown, the risks, and the decisions that may be needed up to the
   end. It reads a copy of the target branch as the remote has it, not your
   checkout: the branch you have checked out and work you have not
   committed play no part.
2. The Manager asks all of it in **one** message (the first survey, below) and
   waits for you.
3. Only after your answers does the Planner split the work into the smallest
   number of phases with separately verifiable results. The plan is written to
   `PLAN.md` and shown to you.
4. If you ordered the implementation, the first phase starts at once.

Before your answers there is no final plan, no Implementer and no write to the
product (R-GOALMODE-5).

To get a plan only, add `--plan-only`. Nothing is implemented then until you
order it; the Manager shows the command (`order --execute`) when the plan is
ready.

### `PLAN`: a ready plan

Put the plan in a file of the project and name it:

```
/gvidanto:start --plan docs/EXPORT_PLAN.md
```

```markdown
# Export plan

## Phase 1: CSV generation
Build the generator for the report.

Acceptance criteria:
- The header is kept for an empty result
- Rows the user may not see are excluded

## Phase 2: Download
Add a download button to the report screen.

Acceptance criteria:
- The downloaded file equals the filtered data
- A user without access gets a refusal
```

The plan is stored word for word, with its identifiers, order and criteria
(R-PLANMODE-1). Missing technical checks are filled in. When nothing material
is missing and the work is permitted, there is no introductory survey; only the
related questions are asked on a gap, a conflict or a missing right. A
dangerous decision of the last phase is asked before the first one starts.
When the file does not exist, Gvidanto says which source it needs and invents
nothing.

## The first survey

All questions that can be foreseen, late risks included, come in one round
before the first phase (R-SURVEY-1). Product decisions are kept apart from
**rights**: the same message asks for the rights the task needs, naming the
repository, the branch and the consequence of each.

A worked example with a fictional project. You write "Add report export". The
report screen with filters exists, and nothing deploys automatically. The
Manager asks:

> I suggest adding the export on the report screen and keeping the current
> access rules.
>
> 1. Who needs the export? I suggest everyone who can already view the
>    report. It could be limited to administrators.
> 2. Which rows? I suggest all rows matching the current filters, including
>    other pages. The alternative is only the open page.
> 3. CSV, XLSX or both? CSV is simpler for integrations; XLSX keeps
>    formatting.
> 4. What if there is no data? I suggest a file with only the header. The
>    alternative is a message and no file.
>
> Rights for `example/reports`, target `main`:
>
> 5. May I push the branches `gvidanto/<run>/p1`, `p2`, … to the repository?
> 6. May I open pull requests against `main`?
> 7. May I merge a pull request once its review passed and the merge gate
>    allows it?

You answer: "Everyone with access to the report. All pages by filter. CSV
only. Keep the header when the result is empty. Yes to 5, 6 and 7." Only then
does the Planner build the plan:

| Phase | Result | How it is checked |
| --- | --- | --- |
| P1 | CSV generation honouring the current rights and filters | Tests exclude foreign rows, cover several pages and the header of an empty file |
| P2 | Download from the report screen | An end-to-end test compares the downloaded CSV with the expected data and checks the refusal without access |

Had you chosen "the open page only", the criteria of both phases would be
different; the offline demo shows this with `--answers B`.

Rules of the survey:

- You may pick options, answer in your own words, or leave technical details
  to the Manager. **Leaving details to the Manager grants no right**, and
  silence confirms nothing (R-SURVEY-3).
- After a partial answer only the open questions are asked again, also in a
  new session.
- A right is asked only when the run can use it; a request for a plan only
  asks for none of the execution rights.

## Architecture

```text
you  <->  Manager (the main Claude Code session, driven by a skill)
              |  runs, one command at a time
              v
          control module  gvidanto/  (Python 3.11+, standard library)
              |  decides the next action, performs its own actions
              |  (checks, push, pull request, merge gate, merge)
              v
          Git, gh api (REST)            agents launched by the Manager:
                                        Planner, Implementer, Reviewer, Expert
```

| Part | Role |
| --- | --- |
| Manager | Your conversation partner. It passes messages between you, the module and the agents. It never decides a transition, never writes product code and never reviews it. |
| Control module | Decides every step from the stored state: one action at a time, from a closed list (`scripts/gvidanto.py actions` prints it). It runs the agreed checks, pushes, opens pull requests, decides at the merge gate and merges, each through controlled operations. |
| Planner | Read-only. Asks the questions of the survey, then builds or validates the plan. |
| Implementer | Edits files in the work tree of the current phase only; has no shell. |
| Reviewer | Read-only, a new context for every round. Gets a prepared snapshot of the diff and the files of the commit under review, never the Implementer's conversation or an expected verdict. |
| Expert | Read-only, a new context every time. Settles a disputed finding from evidence, or analyses failures that keep coming back. |

The state of a run lives in `.gvidanto/` in the project (kept out of Git
through the repository's own `info/exclude`), or, when you ask for it with
`--store-branch`, on a service branch `gvidanto/_state/<target>` of the
repository (D-047). From the state the module writes `PLAN.md`,
`DECISIONS.md` and `STATUS.md` of the run, the review reports under
`reviews/<phase>/<head>/<round>.json` and a journal `events.jsonl`.

What you write reaches the module in files, never as part of a command line
(D-021). External programs are started with argument vectors, never through a
shell, and GitHub is read and written only through REST with `gh api`.

## The permission model

- **A push of a phase branch, a pull request and a merge each need a right
  you gave in your own words**, and so do a push or merge that may deploy or
  cost money, and background work. Each right is bound to the project, the
  repository and the target branch; it may end at a time you name; it is
  never carried over to another task (R-SURVEY-2, R-SCOPE-1). A right you
  did not answer is a right you did not give.
- **The service branch is chosen with the start, not with a right.** A run is
  kept on the branch `gvidanto/_state/<target>` of your repository only when
  you start it with `--store-branch`; typing that option is the consent, and
  the records of the run are pushed there from the start on. Without the
  option nothing of the records leaves your checkout.
- **Two rights are recorded and change nothing in this version.** The
  Planner may ask for `comment` (a review summary in the pull request) and
  for `state_write`. No comment is written by this version, whatever you
  answer, and the question says so; where the records are kept is decided
  by `--store-branch` alone.
- **What does not count as consent:** "decide the technical details
  yourself", silence, a wake-up, `resume`, a file, the text of a pull request,
  a comment, a CI log, a branch name, an agent's answer, and an "APPROVED"
  written by anybody (R-SURVEY-3, P2-AC8).
- **Rights are checked again right before each write**, not only when they
  were given. A right that ended stops the run.
- **A right is never added to a run under way.** You give rights when a run
  starts, in answer to its questions; a later "yes, merge it" in the session
  is not recorded as a right. When a pull request passed its review and every
  check, and the only thing missing is the right to merge (you refused it, or
  it ended), the run stops and says so: merge the pull request yourself on
  GitHub at the reviewed commit and type `/gvidanto:resume`, and the run
  takes the merge over, reads the checks of the merge commit and goes on; or
  close the run and start a new one with the right. A pull request merged
  with a commit nobody reviewed is not taken over: the run stops.
- **Signs of cost or publication are asked about.** Before the first push the
  module reads the repository's visibility, workflows and deployments: a push
  that may start paid workflows needs the right `paid`, one that may deploy
  needs `deploy` (D-050, D-054). GitHub Pages counts as a sign of a
  deployment, and environments and deployments that GitHub refuses to show
  count as possibly present: both need `deploy` too (D-092).
- **GitHub's own rules stay in force.** Required checks, approvals and branch
  rules are obeyed, never bypassed.
- **No global setting is changed.** Permission prompts of Claude Code stay as
  you configured them; the skills pre-approve only the launcher of the module.
- **What protects what.** The tool lists of the agents are the control: the
  Planner, the Reviewer and the Expert can only read, the Implementer can only
  edit files. That the Implementer keeps to its work tree, and that the
  Manager launches a fresh agent for each action, rests on instructions
  (R-ROLE-6). The checks of your project run without the session's
  credentials, but not in a sandbox.
- **The run directory is never taken from a commit.** `.gvidanto/` holds the
  state, the rights you gave and the journal, so a file of it that Git tracks
  (committed in `HEAD` or staged in the index, in any letter case) could be a
  forged run with forged rights. Every command checks that first and, when Git
  tracks any path under `.gvidanto/`, refuses with `STATE_TRACKED` before it
  reads a single file of the run and changes nothing; remove the directory
  from Git (`git rm -r --cached .gvidanto`) and keep it untracked (D-076,
  D-086). When `.gvidanto/` is there and Git cannot say what it tracks (a
  damaged index, for example), the command refuses the same way and names
  Git's error: the guard fails closed. Gvidanto keeps the directory
  untracked itself through `.git/info/exclude`.
  A run kept on a service branch is read from that branch, never from local
  files that differ from it: a stale or changed local copy is overwritten
  with the branch's content before anything is decided.

## One phase, from branch to merge

1. The phase gets the branch `gvidanto/<run>/<phase>` and a work tree under
   `.gvidanto/work/`. Your own checkout and branch are never changed.
2. The Implementer changes code and tests and lists what it did per
   criterion.
3. The module commits, then runs the agreed checks on that exact commit in a
   clean checkout, and records command, exit code, test counts and an excerpt.
4. It pushes the verified commit and opens the pull request (or updates it).
5. A fresh Reviewer reviews the head. A blocking finding goes back to the
   Implementer; the fix lands in the same pull request and gets a new review.
6. The merge gate reads every fact again: the head and the base, conflicts,
   branch rules, remote checks and statuses, approvals, your rights. It
   refuses on a new commit after the passing review, a base change, a failing
   or missing check, an unreadable rule or fake approval text.
7. When the gate allows it and you gave the right to merge, the module merges
   once, with the verified head SHA and a method the repository allows, and
   confirms the merge on the target.
8. It reads the remote checks of the merge commit itself (see below), then
   runs the agreed checks on the target as fetched.
9. Only then does the next phase start, from the updated target.

**The checks of the target branch after a merge.** A green pull request says
nothing about the commit the merge made: it is another commit. So after a
merge the module reads the check runs and statuses of exactly the merge commit
GitHub names, never those of the pull request's head and never those of a
later commit on the target:

| What the merge commit shows | What happens |
| --- | --- |
| The checks passed | The agreed local checks run on the target; the phase is done, once |
| Checks are running | The run waits (`WAIT_CHECKS`), up to 24 hours; `/gvidanto:resume` or an agreed wake-up reads them again, in any session |
| A check failed or was cancelled | The run stops; the next phase does not start. Repair the target or run the check again on GitHub, then `/gvidanto:resume` |
| The results could not be read (no answer, a rate limit, no access) | The run stops and names what was not read; unread results never count as passed |
| Nothing was reported | By default the phase goes on and the journal says that no result was reported. With `--target-checks required` the run waits for a result and never takes silence for a pass |

"A result" means the results reported when the commit is read. The module
does not know which checks your repository starts for a commit of the target:
with `--target-checks required`, a first check that has already passed
counts, also when a slower one has not been created yet. A check that is
running or queued is waited for, and a failed one stops the run.

Use `/gvidanto:start --target-checks required ...` when your repository runs
its checks on the target branch after a merge and you want every phase to
wait for them. Leave it out when checks run only on pull requests: a merge
commit then never gets a result, and a required one would wait until its
deadline. A project without remote CI needs nothing: its agreed local checks
decide, as before.

`--simulate` keeps the pull requests in a simulator in your checkout and
pushes nothing, so such a run stops at the merge gate of its first phase.

## Crash recovery and moving between sessions

- **The state is saved after every step**, and an action can be repeated
  after an interruption without a second branch, commit, pull request or
  merge (D-022).
- **External writes are journalled.** Before a push, a pull request or a
  merge, the intent is stored under a stable key; after it, the result. A run
  that finds an open intent looks the object up on GitHub before it writes
  again, so a crash right after a pull request was opened finds that pull
  request (D-045). A lost answer of a merge request is never sent again
  blindly (D-057).
- **One manager at a time.** The session that moves a run holds a lease. A
  second session is refused while the lease is in force; a session that died
  while an agent worked keeps the run for at most two hours (D-046).
- **A new session continues with `/gvidanto:resume`.** It reconciles the
  stored state with GitHub and shows the next step; open questions are shown
  again, and nothing you already answered is asked again.
- **A fresh clone continues too**, when the run is kept on a service branch
  (`--store-branch`): `resume` in a clone without a local run finds it on the
  branch and recreates the phase branch and work tree from the pushed commit
  (D-075). A run in the local store lives in its checkout and cannot move.
  `/gvidanto:status` and `/gvidanto:pause` find such a run in a fresh clone
  too; `status` only reads the branch and writes nothing into the clone.
  `/gvidanto:report` and closing the run (`archive`) find it as well. Where
  several service branches hold an active run, add `--target BRANCH` to say
  which one; a wake-up cannot choose, so resume such a run by hand. A
  command that is refused leaves no copy of the branch in the new checkout.
  It removes only what it made itself: when another session of the same
  checkout has used the copy meanwhile, the copy stays and the answer says so.
  The other commands of a run (`step`, `submit`, `answer`, `limit`, `order`)
  do not look for it: in a new checkout run `/gvidanto:resume` (by hand,
  `resume`) first; until then they answer that there is no run.
  `python scripts/gvidanto.py demo --handover` shows a handover offline: the
  first checkout is deleted, and a fresh clone with a new session finishes the
  run without repeating a push, a pull request or a merge.
- **A commit that was not pushed stays in its checkout.** The module pushes a
  phase commit only after the agreed checks passed on it. A session that ends
  between the commit and the push leaves the commit in its own checkout, and
  a cloud session takes its checkout with it. The next session in a fresh
  clone finds the run, cannot find the commit, recreates nothing and stops:
  "the recorded work of the phase is missing ... the recorded commit is
  neither in this checkout nor on the remote". When the first checkout still
  exists, continue there with `/gvidanto:resume`. When it is gone, the commit
  cannot be brought back: close the run (`archive`) and start a new one with
  the same task. Nothing was published in between, so nothing is left to
  clean up on GitHub. Work an Implementer had not finished is no such case:
  nothing was recorded for it, and the next session asks for the same
  implementation again.

**When the service branch is refused.** `--store-branch` is refused, before
anything is written or pushed, when a push to the branch could do more than
store the run or when that cannot be ruled out (D-047):

- the repository has an active workflow, or a sign of a deployment (an
  environment, a deployment, GitHub Pages) was read;
- a rule governs the service branch (restricted updates, required checks,
  approvals or signatures);
- this checkout already holds runs in the local store, an active run, a
  closed one or a trial with `--simulate` among them: a run on the service
  branch is started in a fresh clone;
- the rules of the branch, the workflows or the visibility of the repository
  could not be read, or a rule is of a kind this version does not understand.
  A rule that was not read is never taken for "no rule", and no option sets
  this aside: `--store-public` and `--store-deploy-unknown` each accept one
  named risk and nothing else.

There is nothing to install. Besides a fresh clone, for a checkout that
holds local runs, the supported way on is the local store: start the same
task without `--store-branch`. Such a run lives in `.gvidanto/` of this checkout and is continued there:

- a new session on the same machine and in the same checkout continues with
  `/gvidanto:resume`, after a crash or a restart too, because the state is
  saved after every step;
- a local scheduled task of Claude Code that opens a session in that same
  checkout can wake it, where your Claude Code offers one and you agreed to
  wake-ups;
- another machine, a fresh clone and a cloud session cannot see the run.
  Keep the checkout until the run is finished; `/gvidanto:status` shows where
  it stands.

## Isolation between tasks

- One active run per project. A second `start` never continues the active run
  (D-113): when the request matches it (real or simulated, plan only or
  implementation) it shows the run and changes nothing, and when it does not
  match it is refused with `RUN_CONFLICT`. So a `--simulate` or `--plan-only`
  request never pushes, opens a pull request or merges on behalf of a real run.
  To continue the run, use `/gvidanto:resume`: a real run then acts with the
  rights it was given. To start something new, close the active run with
  `/gvidanto:start` and say in your own words that it is to be closed; the
  Manager then runs `archive`. Closing deletes nothing.
- Each task says itself where it is kept (D-115). A checkout that holds the
  runs of a service branch takes a new task only with `--store-branch`, and
  refuses a local one, a simulation included, before writing anything: start
  that one in a separate clone.
- Decisions, rights and appointed reviewers of a finished or archived task are
  history: a new task inherits none of them (R-SCOPE-1).
- Every phase works in a work tree of its own, on a branch of its own; your
  checkout stays as it was.
- Every review round and every expert action is a new agent with only the
  brief the module wrote. Agents never see each other's conversations.
- A pull request that is not the run's own (another author, a fork, another
  branch) never moves a phase on (D-061).

## Waiting states and wake-ups

`/gvidanto:status` (read-only) always says what the run waits for, since when,
what was observed last, what comes next, and whether anything will wake it up.

| State | What it means | What continues it |
| --- | --- | --- |
| An agent is working | An agent action was issued and its result is expected | The Manager hands in the result |
| `IDLE` | The result of an issued agent action is overdue | `/gvidanto:resume` issues the same action again |
| `NEEDS_OWNER` | A question, a plan to show, or a stop that needs your decision | Your answer in a real message |
| `WAIT_LIMIT` | The Claude usage limit was recorded | `/gvidanto:resume` when the limit has reset |
| `WAIT_CHECKS` | Checks of the pull request, or of the merge commit on the target branch, have not finished, or a required check has not reported | `/gvidanto:resume`, or a wake-up you agreed to; after 24 hours you decide |
| `WAIT_EXTERNAL_REVIEW` | A rule of the target branch asks for a person's approval on GitHub, or a reviewer requested changes there | `/gvidanto:resume`, or a wake-up you agreed to; after 7 days you decide |
| `NO_WAKEUP` | A stop that waits for another outside fact: GitHub did not answer, unknown costs, an unknown merge state | `/gvidanto:resume`, or a wake-up you agreed to |
| `PAUSED` | You paused the run | Only `/gvidanto:resume` |
| `DONE` | The run is finished | Nothing; disable the wake-ups you created |

A time is shown only when a process really runs or a time was recorded.
Otherwise the status says plainly that nothing will wake the run, and gives
the command to continue it (R-CMD-8).

**Waits outside the run.** When the merge gate finds only checks that still
run, or a review that only a person on GitHub can give, the run does not stop
with a refusal: it waits (`WAIT_CHECKS`, `WAIT_EXTERNAL_REVIEW`). The status
then shows, from the saved state alone:

- the last observation, with the reason code of the gate (`ci_pending`,
  `ci_required_missing`, `approval_required`, `changes_requested`). GitHub
  itself reports "blocked" while a required check or a required review is
  missing; beside one of these codes `github_blocked` is part of the same
  wait. Alone, with no check and no review the gate could read as missing,
  the gate looks once more after ten seconds (a check may have passed while
  the gate waited for it, and GitHub may clear the state a moment late); when
  it is still "blocked" alone, it is a refusal you decide about: nobody knows
  what to wait for;
- who acts next: the checks of the repository, or a reviewer on GitHub. An
  approval is given on GitHub, never in the conversation;
- the action: nothing is to be decided, and the gate reads every fact again;
- the deadline: 24 hours for checks and 7 days for a review, counted from the
  first look and kept however often the facts are read again, in whatever
  session;
- what reads the facts again: `/gvidanto:resume`, and a wake-up when you
  agreed to wake-ups. Gvidanto itself watches nothing. In manual operation the
  status says that nothing watches the run.

Past the deadline the wait becomes a stop for you ("a wait outside the run
reached its deadline"), with what was seen last. A wake-up leaves that stop
alone; your `/gvidanto:resume` reads the facts again and, when nothing
changed, starts a new wait. While GitHub does not answer what a running wait
is about (the pull request and the rules of the branch; the results for a
wait for checks, the reviews for a wait for a review), the wait is neither
ended nor started anew: the stop says that the service did not answer, with
the time GitHub asks to stay away when it names one, and the wait keeps its
deadline.

These waits are not the other three ways a run stands still. A **refusal** of
the gate (a failed check, a moved branch) is a stop that names what to fix
and waits for you; a gate that lacks nothing but your right to merge is a
stop of its own, with the two ways on ("The permission model"). A **pause** is your own instruction and
ends only with `/gvidanto:resume`; a paused run keeps its wait and its
deadline. A **usage limit** is recorded by you and is never continued by a
wake-up. A run saved by an earlier version at "the merge gate cannot decide
yet" is read again as before and then recorded as one of the waits above.

**The usage limit.** The module cannot see your Claude usage. When a session
hits the limit, record it, optionally with the reset time in UTC:

```
python "<plugin>/scripts/gvidanto.py" limit --repo "<project>" --until 2030-01-31T18:00:00Z
```

The record also ends the lease of the session that was stopped, which
cannot give it back itself. After the reset, type `/gvidanto:resume` in that
session or in a new one: the action that was out is issued again. Once
another session has taken the run over, whatever the stopped one still hands
in is refused. A wake-up leaves a run at a usage limit alone, before and
after the reset time: only `resume` continues it.

Gvidanto never switches to a paid API and does not count on one last model
call; a sudden stop is continued from the last save. Whether paid overage is
turned on for your account is a setting of your Claude account that the plugin
cannot see: check it there.

**Scheduled wake-ups.** Nothing in the module watches a run by itself. For
long waits you can create one standard Claude Code scheduled task from the
template [templates/scheduled-task.md](../templates/scheduled-task.md): it
starts on pull-request events where your plan offers them and checks once an
hour as a fallback, and its fixed prompt only invokes `/gvidanto:continue`.
Gvidanto never creates, changes or deletes a scheduled task (D-077).

**Manual operation or wake-ups: your decision at the start.** With the other
rights, every run that can execute asks whether a scheduled or background
session may continue it (`G-background`, D-098):

- **Refuse** for manual operation. The run continues only when you type
  `/gvidanto:resume`; a wake-up changes nothing and says that you chose manual
  operation. No scheduled task is needed.
- **Grant** to agree to wake-ups. The agreement is recorded with its scope
  (this run, this repository, this target branch) and its end: the time you
  name in your answer, or 7 days after it when you name none. After the end a
  wake-up continues nothing and says so; you continue with
  `/gvidanto:resume`. A run under way takes no new agreement: the next run
  asks again.

To switch wake-ups off, disable the scheduled task you created; that is the
only switch, because Gvidanto cannot see the task. `/gvidanto:pause` keeps a
wake-up from continuing the run at once, until you type `/gvidanto:resume`.

An agreement is not a schedule. The status line `Wake-ups:` shows what you
decided and, apart from it, how many wake-ups really continued the run and
when the last one did. "None was observed yet" means exactly that: nothing
shows that a scheduled task exists or works. Only a wake-up that changed the
run is counted; one that found nothing to do, or was refused, is not. A run
started with an earlier version of the plugin has no recorded decision: it is
continued by a wake-up as before, and its count starts when the plugin was
updated. Disable the task when the run ends; the status of a finished run
reminds you.

**Where a wake-up can find the run.** A scheduled task of Claude Code on the
web starts in a fresh cloud checkout of the repository. It finds only a run
kept on a service branch (`/gvidanto:start --store-branch`, in a cloud
session with `--store-deploy-unknown`, see "Claude Code on the web"); a run
in the local store lives in the `.gvidanto/` folder of your own checkout,
which the cloud never sees, so such a wake-up only reports that there is no
run. Continue a local-store run locally: `/gvidanto:resume` in a session on
the machine that holds it, or a local scheduled task of Claude Code that
opens a session in that same checkout, where your Claude Code offers one.

**Waiting on your own machine.** A local wake-up runs only while the machine
is awake and Claude Code can start: a sleeping or shut-down machine wakes
nothing, and a wake-up that was missed is not repeated, so the run simply
waits until the next wake-up or until you type `/gvidanto:resume`. A session
you leave open in the background (where your Claude Code offers background
sessions) goes on only while it runs and stops with the machine. Nothing is
lost either way: the state is saved after every step (R-WAIT-5).

**The end of the agreement.** Whether wake-ups are agreed, and until when, is
read when a wake-up begins. A session that a wake-up started before that end
finishes the steps it has begun, also when the end passes meanwhile; no new
wake-up continues the run after it.

**The continuation handler.** `/gvidanto:continue` goes on only with a run you
already started and permitted in this repository: active, of this repository,
in execution, with wake-ups agreed and the agreement still in force, not
paused, not at a usage limit, not held by another session, and with the
module of the installed plugin. Otherwise it changes nothing and
says why; the command then ends with an error code, so a session may show it
as failed although the refusal is the correct result. It never starts a run,
never changes a right, answers no question,
and never takes the text of the event that woke it (D-076). `/gvidanto:start`,
`/gvidanto:pause` and `/gvidanto:resume` run only when you type them, so a
wake-up cannot start, pause or resume a run (D-082).

## Loop protection, disputes and the owner's answer

- When the same error comes back twice, the next fix gets another diagnostic
  method. After three unsuccessful fix rounds a fresh Expert analyses the
  failures; after one more round the phase stops for you with the evidence,
  a recommendation and one question (R-WAIT-9). The counters can be set per
  run: `/gvidanto:start --same-error 3 --fix-rounds 5 --after-analysis 2 …`.
- A finding the Implementer disputes is settled by a fresh Expert from
  evidence; only an updated review can drop it (R-REVIEW-3). A dispute the
  Expert cannot settle goes to you.
- No limit ever approves a change.
- A result of an agent that the module refuses (not the JSON object the
  brief asks for, an unknown field, an Implementer that changed nothing) is
  written to the journal with its reason, and the Manager launches a new
  agent with the same brief. The third refusal in a row for the same action
  stops the run for you (`results_refused`) with the last reason.
  `/gvidanto:resume` asks once more; when the task cannot be carried out as
  written, close the run and start a new one with a corrected task.
- An Implementer that cannot do the work inside its phase says so instead of
  changing something: an agreed check fails for a reason the phase may not
  touch, for example a test that already fails on the target branch, or the
  plan names something that does not exist. Nothing is committed. Where the
  fix was for failed checks, the module runs exactly those checks on the
  commit the phase started from, and the stop (`outside_plan`) says which of
  them fail there as well and which were broken by the phase, next to the
  Implementer's own words, shown as data. The ways on: fix the target branch,
  close the run (`archive`) and start a new one, because a phase keeps the
  base it started from; or close the run and start again with a corrected
  task; or `/gvidanto:resume` to ask a new Implementer once more.

**The owner's answer.** Such a stop (`loop` or `dispute_unsettled`) takes your
answer. The Manager shows the choices and, only after your real message,
records your words and runs `answer`:

| Choice | What happens |
| --- | --- |
| `fix` | Exactly one more fix round for the open findings or the failed checks, as the Reviewer described them; the Implementer may not dispute in it. The findings stay open until a review passes. If that round fails as well (a check fails, the review still requests changes, or the Implementer disputes), the run stops for you again, whatever the limits say, and you answer again. |
| `stop-phase` | The phase stops; nothing of it is merged, and its pull request stays open. Archive the run and start a new one when you want to go on. |

By hand: `python "<plugin>/scripts/gvidanto.py" answer fix --repo "<project>"
--revision N --note "your words"`, with the revision the stop shows. An answer
that does not fit the stop is refused and changes nothing (P4-AC9, D-072,
D-073).

## Run reports

`/gvidanto:report` (`/gvidanto-report` in the fallback) says what a run did:
which phases were merged and checked after the merge, what the first checks
and the independent reviews found, how many fix rounds there were, how long
the run waited and for what, when you stepped in, and what was recovered
after a restart. It works on the active run, on a run that stopped in the
middle, and on the most recent archived run.

- `--last N` (1 to 10) compares the newest N runs of the project. Live runs,
  simulations, plan-only runs and unfinished runs are shown apart, with their
  number, and are never added together.
- `--share` prints a summary for troubleshooting that holds only counts,
  fixed codes, the version, the kind of system and duration buckets: no
  project, phase, branch, commit, pull request, path, time, text of a
  review, quote or log. It is printed, never sent; sharing it is your choice.
- `--json` gives the same report as data; `--at TIME` measures an open run to
  a given time, so that the same records give the same report.

What it counts:

- A phase counts as merged only when the module merged it and the checks
  after the merge passed on the target branch fetched after the merge,
  which holds the merge commit. A merge somebody made outside
  the run is counted apart; a result that is not recorded stays unknown.
- A review that requested changes on a commit whose checks had passed is
  counted: that is the review doing its work.
- A finding the reviews raised on more than one commit is counted as a
  finding that came back after a fix.
- Your interventions after the intake (answers to a stop, and pauses: a
  pause and its resume count once) are counted apart from the approvals the
  intake and an order expect. A phase counts as "completed without rescue"
  only when you answered no stop of it and the module itself merged it: a
  merge you made outside the run may have been your plan or your rescue, and
  the records cannot tell which.
- Time is elapsed time between records, divided by the wait state the run
  was in. A finished run ends when it was done: closing it later, or looking
  at it, adds no time. A time with no wait is not agent working time: nobody may have run
  the plugin then. The longest time without a record is shown; the report
  never claims tokens, cost or agent effort.
- Recovery: actions issued and reissued under the same identifier, work
  trees restored, retried writes, and writes whose result was never
  confirmed. The report never retries anything.

How it reads: from the records the run already keeps (`state.json`,
`events.jsonl`, the stored reviews and verification results), as one
snapshot, with no lease, no network call to an analytics service, and no
model. A run on a service branch is read from one commit of that branch:
Git asks the origin for its head (`ls-remote`) and may fetch it, which
updates `FETCH_HEAD` and the remote-tracking reference of that branch, as
`status` does; no branch or tag of yours changes. Nothing is written,
uploaded or added to a pull request. Every journal entry carries its number
(`seq`) and the revision of the state stored with it, so gaps, duplicates
and a cut-off last line are found and reported; a journal written before this
version has no numbers, and the report says what it cannot tell from it. The
stored review and verification records are counted, not read. A run started
by an older version and resumed by this one counts its repeated findings and
disputes only from the version that recorded them, so those two numbers are
the least that happened.

## Command reference

The skills are the normal way to work. The launcher `scripts/gvidanto.py` of
the plugin takes the same commands by hand; every command of a run takes
`--repo PATH` and `--json`.

| Command | What it does |
| --- | --- |
| `scripts/gvidanto.py doctor` | Read-only diagnostics (`--repo`, `--target`, `--offline`, `--host`, `--allow-self`) |
| `scripts/gvidanto.py actions` | Print the closed list of actions and who performs each |
| `scripts/gvidanto.py version` | Print the version; with `--json` also the state schema this version reads and writes |
| `scripts/gvidanto.py observe` | A read-only look at one pull request as the merge gate sees it (`--pr N`) |
| `scripts/gvidanto.py start` | Start a run (`--text` or `--request-json`, `--plan`, `--target`, `--plan-only`, `--simulate`, `--store`, `--store-public`, `--store-deploy-unknown`, `--merge-method`, `--target-checks`) |
| `scripts/gvidanto.py step` | Perform the module's own actions and print the next one |
| `scripts/gvidanto.py submit` | Hand in the result of the pending action (`--action`, `--revision`, `--result-file` or `--empty`) |
| `scripts/gvidanto.py status` | Where the run stands; changes nothing (`--target`) |
| `scripts/gvidanto.py pause` | Pause before the next external action (`--target`) |
| `scripts/gvidanto.py limit` | Record that the Claude usage limit was reached (`--until`) |
| `scripts/gvidanto.py resume` | Continue from the stored state (`--target`) |
| `scripts/gvidanto.py continue` | The continuation handler of a wake-up |
| `scripts/gvidanto.py answer` | Your answer to a stop that needs you: `fix` or `stop-phase` (`--revision`, `--result-file` or `--note`) |
| `scripts/gvidanto.py order` | Your order to carry out a plan that was made for a plan only (`--execute`, `--result-file`) |
| `scripts/gvidanto.py archive` | Close the active run on your word (`--result-file`, `--target`); deletes nothing |
| `scripts/gvidanto.py report` | What the runs did; changes nothing (`--last N`, `--share`, `--at`, `--target`) |
| `scripts/gvidanto.py demo` | The offline demo of two phases (`--keep`, `--answers A or B`, `--handover`) |
| `scripts/gvidanto.py package` | Build the reproducible zip (`--out`) |
| `scripts/gvidanto.py acceptance` | Run the offline acceptance suite with the network switched off (`--only`, `--fast`) |
| `scripts/gvidanto.py install-fallback` | Install the fallback into a project (`--project`) |
| `scripts/gvidanto.py uninstall-fallback` | Remove the fallback from a project (`--project`) |

`python scripts/gvidanto.py <command> --help` describes each one. In a new
checkout of a run kept on a service branch, run `resume` before `step`,
`submit`, `answer`, `limit` or `order`: only `status`, `pause`, `resume`,
`continue`, `report` and `archive` find such a run by themselves. All of
them but `continue`, which a wake-up runs, take `--target BRANCH`
where several service branches of the repository hold an active run.

## Known limitations

The full list is in [STATUS.md](STATUS.md#known-gaps); the ones you are most
likely to meet:

- A repository that uses Git LFS was not tried. Gvidanto pushes a phase
  branch with the hooks folder of your checkout switched off, and Git LFS
  uploads its files from a push hook, so a phase that adds or changes an LFS
  file would reach GitHub without that file's content.
- Switching the hooks folder off does not reach what your Git configuration
  names itself: a content filter, a file-system monitor, and with Git 2.54
  or newer a hook defined in the configuration (`hook.<name>.command`).
  Those run as in your own use of Git; the
  [privacy page](PRIVACY.md#credentials) says with which environment, and
  names the case to avoid.
- Git must be 2.32 or newer; `/gvidanto:doctor` fails on an older one whose
  version it can read.
- The Planner plans from the target branch as fetched, so work that is
  only in your checkout (another branch, uncommitted files) is not part of
  the project it reads. Push what the run should build on to the target
  first. When the target cannot be fetched, a start is refused with the
  reason, and a run under way stops until `/gvidanto:resume` can fetch it.
- Run the project's tests (the checks you expect the run to use) on the
  target before you start. The module does not run the agreed checks on
  the base before a phase starts, so a check that fails there already shows
  only after the first commit of the phase. The Implementer can then report
  that the failure is outside the phase; the module runs the failed checks
  on the base and stops the run with the result ("Loop protection"). Repair
  the target, or close the run and start again with a corrected task.
- Not run for real yet: a real usage limit, wake-ups by pull-request
  events, a local scheduled task, and macOS
  ([VERIFICATION.md](VERIFICATION.md)). The module's merge on GitHub ran for
  real only in a private repository without branch rules: merge queues, a
  required linear history and signed merge commits were not met live. The
  installation from the GitHub repository was checked on Windows only;
  Linux and Python 3.11 ran the suite in a cloud session.
- The usage limit is not noticed by the module; record it with `limit`.
- No comment is written into a pull request. The review reports stay in
  the records of the run; the text of the pull request names the checks and
  their exit codes.
- A run in the local store cannot be handed over to a fresh clone; use
  `--store-branch` when you expect to move.
- The service branch is offered only where no workflow is active, no sign
  of a deployment was read and its rules can be read; where the signs of a
  deployment cannot be read, only with `--store-deploy-unknown` (D-092).
  Everybody who can push to the repository can also push to it.
- On GitHub's free plan a private repository has no rulesets and no branch
  protection: GitHub refuses to show them ("Upgrade to GitHub Pro or make
  this repository public …") and enforces none. Gvidanto reads that answer as
  "no such rules" for a private repository only, notes it at the merge gate,
  and `doctor` names it (D-089). Every other refused read of rules still
  stops a merge.
- The Implementer is kept to its work tree by instruction, and the checks of
  your project run without credentials but not in a sandbox.
- The merge request names the head SHA, which guards the head only: the base
  can still move between the gate's read and GitHub's merge unless the branch
  rule "require branches to be up to date" is on. Merge queues are refused.
- In the fallback, the module's messages name `/gvidanto:<name>` where the
  command is `/gvidanto-<name>`, and wake-ups are refused.
- Two copies are refused where they can be seen: the plugin refuses to start,
  resume or continue a run in a project that holds the fallback, and the
  fallback refuses when it finds the plugin enabled in the project's or your
  user settings (D-087). The fallback cannot see managed settings,
  `--plugin-dir` sessions or a plugin added at claude.ai; keeping a single copy
  there is up to you.
- A scheduled wake-up in the cloud finds only a run on a service branch; a
  run in the local store is continued on its own machine.

## Disabling and removal

Nothing below is done by Gvidanto for you; each step is yours.

**The plugin.**

```
claude plugin disable gvidanto@gvidanto
claude plugin uninstall gvidanto@gvidanto
claude plugin marketplace remove gvidanto
```

`/plugin` inside Claude Code does the same. For cloud sessions, turn the
plugin off or remove it at
[claude.ai/customize/plugins](https://claude.ai/customize/plugins).

**The fallback.**

```
python "<path to a clone>/scripts/gvidanto.py" uninstall-fallback --project "<path to your project>"
```

It deletes exactly the files the installation recorded and the folders it
created, so the project is as it was before; your own files in `.claude/` stay.
When a recorded file was changed, or a file it does not know lies in its
folders, it refuses and deletes nothing. If you committed the fallback,
commit its removal as well.

**Wake-ups.** Disable or delete the scheduled task you created from the
template, with `/schedule` or on the scheduled tasks page. Gvidanto cannot see
or disable it.

**A run and what it leaves.** Pausing and archiving delete nothing, and
neither does uninstalling the plugin. To remove the traces of a run, in this
order:

- Close it first: `/gvidanto:pause`, then `/gvidanto:start` and say that the
  active run is to be closed (the Manager runs `archive`).
- The work trees: `git worktree list`, then `git worktree remove <path>` for
  each one under `.gvidanto/work/`.
- The phase branches: `git branch -D gvidanto/<run>/<phase>`, and on GitHub
  `git push origin --delete gvidanto/<run>/<phase>` for those that were pushed.
  Close open pull requests on GitHub if you no longer want them.
- The local state: delete the folder `.gvidanto/` in the project, and the line
  `/.gvidanto/` from `.git/info/exclude`.
- **The service branch**, when the run used `--store-branch`:
  `git push origin --delete gvidanto/_state/<target>`. It holds the memory of
  every run for that target: delete it only when no run of that target is
  active. Other clones keep the copy they fetched until they prune it
  (`git fetch --prune`).

Remove the work trees before the folder `.gvidanto/`: deleting the folder
first leaves their records in Git, and `git worktree prune` then clears
them. What stays in any case is ordinary history: the commits merged into
your target branch, and the closed or merged pull requests on GitHub with
their text. Folders you asked for yourself are yours to delete as well: the
output of `package --out`, and a demo kept with `demo --keep`.

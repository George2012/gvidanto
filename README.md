# Gvidanto

A Claude Code plugin for phased development, independent code review, and pull
request management.

You give one task to one Manager session. The Manager clarifies the
requirements, splits the work into phases, and takes each phase through
implementation, verification, a pull request, an independent review in a fresh
context, fixes in the same pull request, a guarded merge and a post-merge
check. You do not relay messages between agents.

> **Status: in development.** The plugin is being built in five phases. What
> works today is listed in [docs/STATUS.md](docs/STATUS.md). Until the last
> phase is merged, treat everything else in the specification as a target.

## What works today

- `/gvidanto:doctor` — read-only diagnostics of the environment and the
  repository. It sends only `GET` requests, runs only read-only Git commands
  and reports each capability as `PASS`, `FAIL`, `NOT_RUN` or `UNSUPPORTED`.
  A right that was not exercised is reported as unverified, never as granted.
- `/gvidanto:start`, `/gvidanto:resume`, `/gvidanto:status`, `/gvidanto:pause`
  — every phase of a plan, from a request to a merged pull request. The
  Manager asks everything it can foresee in one round, keeps a plan with
  verifiable criteria, has the phase implemented in a separate work tree,
  runs the agreed checks on the exact commit in a clean checkout, pushes the
  verified commit, opens the pull request, and gets an independent review for
  every new commit. Fixes go into the same pull request. The merge gate then
  reads every fact again (the head, the base, conflicts, rules, remote checks
  and statuses, approvals, the owner's rights) and decides. When it allows the
  merge and the owner gave the right to merge, the module merges the pull
  request once, with a method the repository allows, confirms the merge on
  the target branch and runs the agreed checks there; only then does the next
  phase start, from the updated target. A run can be paused before any of
  these writes, and a new session continues it from the stored state; one
  session holds a run at a time.
- Loop protection and disputes. When the same error comes back, the next fix
  gets another diagnostic method; after three unsuccessful fix rounds a fresh
  expert analyses the failures, and after one more the phase stops for you
  with the evidence and one question. A finding the Implementer disputes is
  settled by a fresh expert from evidence, and only an updated review can
  drop it. No limit ever approves a change. The counters can be set per run
  in the request file (`"loop": {"same_error": 2, "fix_rounds": 3,
  "after_analysis": 1}`), or with `/gvidanto:start --fix-rounds 5` and the
  like.
- `gvidanto limit --repo <project> [--until <UTC time>]` records that the
  Claude usage limit was reached; `/gvidanto:resume` continues the run.
  `/gvidanto:status` tells an idle run, a run at the usage limit, a run that
  waits for an outside fact and a paused run apart, and says when nothing
  will wake the run by itself.
- `gvidanto observe --repo <project> --pr <n>` — a read-only look at one pull
  request, as the merge gate sees it.
- `gvidanto demo` — the same cycle offline, with scripted stand-ins for the
  roles, in a sandbox that is built for the purpose.

Options of `start` that change the cycle: `--merge-method merge|squash|rebase`
names the preferred merge method (used only when the repository allows it;
it comes before a method the plan names for a phase, then the first allowed
of squash, merge, rebase is taken; `PLAN.md` shows each phase's method; when
GitHub does not report the repository's merge settings to your account, only
the method you or the plan named is tried, and GitHub's answer decides), and
`--store-public` accepts a service branch (`--store branch`) in a public
repository, where it publishes the memory of the run. `/gvidanto:start`
takes both (`--merge-method`, `--store-public`, `--store-branch`) and the
loop counters as `--same-error N`, `--fix-rounds N` and `--after-analysis N`;
the command line `gvidanto start --text` takes the first two, and the loop
counters only in a request file (`--request-json`).

`--simulate` (on the command line or with `/gvidanto:start`) keeps pull
requests in a simulator inside your checkout and pushes nothing, so nothing
leaves the machine. Because nothing was pushed, there is nothing to merge: a
simulated run stops at the merge gate of its first phase (when the gate
allows the merge, with `merge_without_push`), and `resume` does not change
that. Only the offline
demo (`gvidanto demo`, below) merges, into a local origin it creates for
itself.

What this version does **not** do yet: it cannot record the owner's answer
after loop protection or an unsettled dispute stopped a phase and continue
(planned for P4, criterion P4-AC9 in [docs/PLAN.md](docs/PLAN.md)),
it does not notice the usage limit by itself, and a merge through GitHub
itself has not been run live yet (see
[docs/CAPABILITIES.md](docs/CAPABILITIES.md)).

## Requirements

- Claude Code with plugin support
- Python 3.11 or newer (standard library only)
- Git
- GitHub CLI (`gh`), signed in for the host of your repository

No API key, no third-party AI service, no server and no CI workflow is needed.

## Try it from a clone

```
git clone https://github.com/George2012/gvidanto.git
claude --plugin-dir ./gvidanto
```

Then, inside a repository of yours:

```
/gvidanto:doctor
```

The control module can also be started directly, from any directory:

```
python "<path to the clone>/scripts/gvidanto.py" doctor --repo "<path to your project>"
python "<path to the clone>/scripts/gvidanto.py" actions
```

## Offline demo

```
python "<path to the clone>/scripts/gvidanto.py" demo
python "<path to the clone>/scripts/gvidanto.py" demo --answers B --keep "<a new directory>"
```

The demo builds a fictional project with a local bare repository as its
remote and carries two phases through to their merges. In the first, a
review finds a defect, the fix arrives in the same pull request together
with a regression test, a second review run checks the new commit, and the
module merges the pull request and runs the checks on the updated target.
The second phase starts from that target, passes its first review and is
merged as well. The demo prints every action, the module's own included,
and ends with `Result: OK` only when the simulated origin holds both merges
on its target, both pull requests are merged and nothing was made twice.
The control module is the real one.
The roles are scripted: no agent is started, no GitHub request is made, and a
guard refuses any command that names the GitHub CLI or a remote address. The
demo therefore shows how the module behaves, not how an agent behaves.
`--keep` leaves the sandbox with its history, `PLAN.md`, `DECISIONS.md` and
`STATUS.md` for inspection; `--answers B` lets a second fictional owner
answer, which changes the criteria.

## Checks

Run from the repository root:

```
python -m unittest discover -s tests
claude plugin validate .
python scripts/gvidanto.py demo
```

## Documents

| Document | Content |
| --- | --- |
| [docs/SPEC.md](docs/SPEC.md) | What the plugin must do, with requirement IDs |
| [docs/PLAN.md](docs/PLAN.md) | The five development phases and their acceptance criteria |
| [docs/STATUS.md](docs/STATUS.md) | What is implemented and verified now |
| [docs/DECISIONS.md](docs/DECISIONS.md) | Technical decisions and their reasons |
| [docs/CAPABILITIES.md](docs/CAPABILITIES.md) | What was verified in local and cloud sessions |
| [CLAUDE.md](CLAUDE.md) | Navigation and check commands for working on this repository |

This repository has no license file.

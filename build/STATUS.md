# Gvidanto build progress

Service notes for the development of Gvidanto itself. They are not part of the
product and this branch is never merged into `main`. GitHub is the source of
truth for branches, pull requests and merges; these notes say where to look
and what the next step is.

Updated: 2026-12-20 (UTC)

## Scope of authority (anonymised)

- Decided by the repository owner at the start of the work.
- Covers: working branches, this service branch, pushes, pull requests and
  merges of phases P0-P4 in this repository, each merge only after an
  independent review of the exact head and the mandatory local checks.
- Does not cover: spending, deployment, releases, tags, a license choice,
  branch-protection or account settings, any other repository.
- This note records a decision. Its presence is not itself a permission.

## Phases

| Phase | Branch | PR | Head | Review | Local checks | Merge | Post-merge check |
| --- | --- | --- | --- | --- | --- | --- | --- |
| P0 Environment check | `phase-0/environment-check` (deleted after the merge) | [#1](https://github.com/George2012/gvidanto/pull/1) | `6dc4445` | 2 rounds: round 1 on `54eb162` CHANGES_REQUESTED (4 blocking, 8 non-blocking); round 2 on `6dc4445` PASS (6 minor follow-ups) | 195/195 on Python 3.12, 3.13, 3.14, 3.15rc2; `claude plugin validate .` passes with one expected warning; live `/gvidanto:doctor` session on `6dc4445` | merged 2026-12-20: `main` moved fast-forward to `6dc4445`, pull request shows as merged | on fresh `main`: 195/195 on Python 3.12 and 3.14, `doctor` 25 PASS / 3 NOT_RUN, validator passes |
| P1 Working minimum | - | - | - | - | - | - | - |
| P2 GitHub and storage | - | - | - | - | - | - | - |
| P3 Full cycle | - | - | - | - | - | - | - |
| P4 Cloud and local release | - | - | - | - | - | - | - |

## Open points

- Follow-ups from review round 2 of P0 (minor, not blocking), to be handled in
  the pull request of P1: S1 a launcher test needs a Git work tree; S2 the
  own-directory guard for an installed copy inside another repository; S3 a
  relative local path as `origin` read as `owner/name`; S4 SSH host alias and
  `ssh.github.com`; S5 `PATH` entry equal to the current directory and rooted
  entries without a drive on Windows. Details: `build/reviews/P0/round-2-6dc4445.md`.

## Next step

P1 "Working minimum" on branch `phase-1/working-minimum`, started from `main`
at `6dc4445`: state and store, input modes, survey and plan, engine, review
validation, verification, simulator, scripted demo, skills and agents. One
pull request, independent review per round, same merge method.

## Continuing in a new session

Read `CLAUDE.md` and `docs/PLAN.md` on `main` (or on the open phase branch
while P0 is not merged), then this file. Compare with the real state before
acting:

```
gh api --method GET repos/George2012/gvidanto/pulls?state=all
gh api --method GET repos/George2012/gvidanto/branches
git log --oneline origin/main
```

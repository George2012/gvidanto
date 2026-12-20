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
| P1 Working minimum | `phase-1/working-minimum` | [#2](https://github.com/George2012/gvidanto/pull/2) | `5cbaf38` | round 1 on `5cbaf38` started | whole suite 1085/1085 on Python 3.12 for `5cbaf38`, and on 3.12, 3.13, 3.14, 3.15rc2 for its parent `ba2d5a6` (the head differs in two documents); demo OK; validator passes with expected warnings; `doctor` 25 PASS / 3 NOT_RUN; live session with real agents in all three roles | - | - |
| P2 GitHub and storage | - | - | - | - | - | - | - |
| P3 Full cycle | - | - | - | - | - | - | - |
| P4 Cloud and local release | - | - | - | - | - | - | - |

## Open points

- The follow-ups S1 to S5 from review round 2 of P0 are handled in the pull
  request of P1.
- The live session of P1 ended at a dispute of a review finding, before a
  second review round with real agents. Dispute handling is a known gap named
  in `docs/STATUS.md` of the phase branch.

## Next step

Review round 1 of pull request #2 on `5cbaf38` asked for changes (2 major, 5
minor, 4 notes; report in `build/reviews/P1/round-1-5cbaf38.md`). The answers
are in commit `9eec234`, the new head of the pull request; the whole suite
passed for it on four Python versions.

Now: review round 2 on `9eec234` by a new reviewer in a new context. Then:
the head compared with the reviewed commit, a fast-forward push of that
commit to `main`, the post-merge check, and P2 "GitHub and storage" from the
new `main`.

## Continuing in a new session

Read `CLAUDE.md` and `docs/PLAN.md` on `main` (or on the open phase branch),
then this file. Compare with the real state before
acting:

```
gh api --method GET repos/George2012/gvidanto/pulls?state=all
gh api --method GET repos/George2012/gvidanto/branches
git log --oneline origin/main
```

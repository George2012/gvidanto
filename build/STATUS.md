# Gvidanto build progress

Service notes for the development of Gvidanto itself. They are not part of the
product and this branch is never merged into `main`. GitHub is the source of
truth for branches, pull requests and merges; these notes say where to look
and what the next step is.

Updated: 2026-12-21 (UTC)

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
| P1 Working minimum | `phase-1/working-minimum` (deleted after merge) | [#2](https://github.com/George2012/gvidanto/pull/2) | `9eec234` | 2 rounds: CHANGES_REQUESTED on `5cbaf38`, PASS on `9eec234` | whole suite 1100/1100 on Python 3.12, 3.13, 3.14, 3.15rc2 for `9eec234` | merged 2026-12-21 as a fast-forward of the reviewed head (D-019) | post-merge on fresh `main`: suite 1100/1100 on 3.12 and 3.14, doctor 25 PASS / 0 FAIL / 3 NOT_RUN, demo OK, validator passed with warnings |
| P2 GitHub and storage | `phase-2/github-and-storage` (deleted after merge) | [#3](https://github.com/George2012/gvidanto/pull/3) | `790fc1d` | 3 rounds: CHANGES_REQUESTED on `f3bc3fa` (4 major) and `82724e0` (1 major), PASS on `790fc1d` (2 minor, 2 notes carried into P3) | whole suite 1310/1310 on Python 3.12, 3.13, 3.14, 3.15rc2 for `790fc1d` | merged 2026-12-21 as a fast-forward of the reviewed head (D-019) | post-merge on fresh `main`: suite 1310/1310 on 3.12 and 3.15rc2, doctor 25 PASS / 0 FAIL / 3 NOT_RUN, demo OK, validator passed with warnings |
| P3 Full cycle | - | - | - | - | - | - | - |
| P4 Cloud and local release | - | - | - | - | - | - | - |

## Open points

- The follow-ups S1 to S5 from review round 2 of P0 are handled in the pull
  request of P1.
- The live session of P1 ended at a dispute of a review finding, before a
  second review round with real agents. Dispute handling is a known gap named
  in `docs/STATUS.md` of the phase branch.

## Next step

Phase 2 is merged (`main` = `790fc1d`). Review round 3 of pull request #3
passed; its findings F1 to F4 (push URL of the service-branch store, public
visibility of the service branch, one missing assertion, quoting in
`observe`) go into the first commit of phase 3.

Phase 3 (full cycle): the module merges through the REST merge endpoint with
the reviewed SHA, checks `main` after the merge, moves to the next phase,
pauses, guards against loops, handles disputes and waits, and a two-phase
offline demo shows it.

## Continuing in a new session

Read `CLAUDE.md` and `docs/PLAN.md` on `main` (or on the open phase branch),
then this file. Compare with the real state before
acting:

```
gh api --method GET repos/George2012/gvidanto/pulls?state=all
gh api --method GET repos/George2012/gvidanto/branches
git log --oneline origin/main
```

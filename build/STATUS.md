# Gvidanto build progress

Service notes for the development of Gvidanto itself. They are not part of the
product and this branch is never merged into `main`. GitHub is the source of
truth for branches, pull requests and merges; these notes say where to look
and what the next step is.

Updated: 2026-12-24 (UTC)

## Scope of authority (anonymised)

- Decided by the repository owner at the start of the work.
- Covers: working branches, this service branch, pushes, pull requests and
  merges of phases P0-P4 in this repository, each merge only after an
  independent review of the exact head and the mandatory local checks.
- Renewed by the owner on 2026-12-24 for phases P5-P9 and the launch, until
  P9 and the launch are done or 2027-01-31: the same development rights; one
  private, synthetic sandbox repository for the pilots; the submission to the
  official Claude plugin directory and the publication of its first approved
  version (D-090), with the owner's own sign-in and acknowledgements.
- Does not cover: spending, deployment, tags, GitHub releases, a public
  archive, webhooks, automatic publication of later versions,
  branch-protection, visibility or account settings, any other repository.
- This note records a decision. Its presence is not itself a permission.

## Phases

| Phase | Branch | PR | Head | Review | Local checks | Merge | Post-merge check |
| --- | --- | --- | --- | --- | --- | --- | --- |
| P0 Environment check | `phase-0/environment-check` (deleted after the merge) | [#1](https://github.com/George2012/gvidanto/pull/1) | `6dc4445` | 2 rounds: round 1 on `54eb162` CHANGES_REQUESTED (4 blocking, 8 non-blocking); round 2 on `6dc4445` PASS (6 minor follow-ups) | 195/195 on Python 3.12, 3.13, 3.14, 3.15rc2; `claude plugin validate .` passes with one expected warning; live `/gvidanto:doctor` session on `6dc4445` | merged 2026-12-20: `main` moved fast-forward to `6dc4445`, pull request shows as merged | on fresh `main`: 195/195 on Python 3.12 and 3.14, `doctor` 25 PASS / 3 NOT_RUN, validator passes |
| P1 Working minimum | `phase-1/working-minimum` (deleted after merge) | [#2](https://github.com/George2012/gvidanto/pull/2) | `9eec234` | 2 rounds: CHANGES_REQUESTED on `5cbaf38`, PASS on `9eec234` | whole suite 1100/1100 on Python 3.12, 3.13, 3.14, 3.15rc2 for `9eec234` | merged 2026-12-21 as a fast-forward of the reviewed head (D-019) | post-merge on fresh `main`: suite 1100/1100 on 3.12 and 3.14, doctor 25 PASS / 0 FAIL / 3 NOT_RUN, demo OK, validator passed with warnings |
| P2 GitHub and storage | `phase-2/github-and-storage` (deleted after merge) | [#3](https://github.com/George2012/gvidanto/pull/3) | `790fc1d` | 3 rounds: CHANGES_REQUESTED on `f3bc3fa` (4 major) and `82724e0` (1 major), PASS on `790fc1d` (2 minor, 2 notes carried into P3) | whole suite 1310/1310 on Python 3.12, 3.13, 3.14, 3.15rc2 for `790fc1d` | merged 2026-12-21 as a fast-forward of the reviewed head (D-019) | post-merge on fresh `main`: suite 1310/1310 on 3.12 and 3.15rc2, doctor 25 PASS / 0 FAIL / 3 NOT_RUN, demo OK, validator passed with warnings |
| P3 Full cycle | `phase-3/full-cycle` (deleted after merge) | [#4](https://github.com/George2012/gvidanto/pull/4) | `4ba109c` | 4 rounds; PASS on `4ba109c` | whole suite 1462/1462 on Python 3.12, 3.13, 3.14, 3.15rc2 | merged 2026-12-22 as a fast-forward of the reviewed head (D-019) | 1462 passed on 3.12, 3.13, 3.14, 3.15rc2; demo OK; doctor 25 PASS / 0 FAIL / 3 NOT_RUN; validator passed with warnings |
| P4 Cloud and local release | `phase-4/release` (deleted after merge) | [#5](https://github.com/George2012/gvidanto/pull/5) | `8b3cd71` | 5 rounds; PASS on `8b3cd71` with follow-ups F1-F3 (closed in P5) | whole suite 1565/1565 | merged 2026-12-23 as a fast-forward of the reviewed head (D-019) | 1565 passed on 3.12, 3.13, 3.14; 3.15rc2 after a rerun; acceptance 4/4; doctor 25/0/3; GitHub install in an isolated profile (no session) |
| Icon (D-088) | `phase-4/icon` (deleted after merge) | [#6](https://github.com/George2012/gvidanto/pull/6) | `3f51f0c` | 2 rounds; PASS on `3f51f0c` | suite passed | merged 2026-12-23 on the owner's "merge" (D-019) | - |
| Icon and packaging tests | `fix/icon-regression-tests` (deleted after merge) | [#7](https://github.com/George2012/gvidanto/pull/7) | `ae42d38` | reviewed by the owner's independent reviewer (findings F1-F4 answered in the pull request) | suite passed at `ae42d38` | merged 2026-12-23 on the owner's "merge" (D-019) | doctor 25/0/3, validator, demo, package on fresh `main` |
| P5 Live installation and records | `phase-5/live-install-and-reconcile` | not opened yet | - | - | baseline on `ae42d38`: 1586 tests OK on 3.13 (4 skipped); other interpreters running | - | - |

## Open points

- P4 round-5 follow-ups F1-F3 are closed on the P5 branch with regression
  tests.
- Found while preparing the pilot sandbox: on GitHub's free plan a private
  repository refuses every read of its rules; D-089 (P5) reads that exact
  answer as "no such rules" for a private repository only.

## Next step

Finish P5: the owner's installation check from GitHub in a fresh profile,
the full suite on the head, a Linux run in a cloud session, then an
independent review and the merge. P6 then runs the installed plugin in the
private sandbox.

## Continuing in a new session

Read `CLAUDE.md` and `docs/PLAN.md` on `main` (or on the open phase branch),
then this file. Compare with the real state before
acting:

```
gh api --method GET repos/George2012/gvidanto/pulls?state=all
gh api --method GET repos/George2012/gvidanto/branches
git log --oneline origin/main
```

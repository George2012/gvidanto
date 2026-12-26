# Gvidanto build progress

Service notes for the development of Gvidanto itself. They are not part of the
product and this branch is never merged into `main`. GitHub is the source of
truth for branches, pull requests and merges; these notes say where to look
and what the next step is.

Updated: 2026-12-25 (UTC)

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
| P5 Live installation and records | `phase-5/live-install-and-reconcile` (kept) | [#8](https://github.com/George2012/gvidanto/pull/8) | `4f5c2c7` | 5 rounds; PASS on `4f5c2c7` | whole suite 1603 passed (4 skipped) on Python 3.12, 3.13, 3.14, 3.15rc2; the owner's installation check; a Linux run in a cloud session | merged 2026-12-24 as a fast-forward of the reviewed head (D-019) | the merged commit is the tested commit: 1603 passed, doctor 25/0/3, demo OK, validator passed with the one known warning |
| P5A Run report | `phase-5a/run-report` (kept) | [#9](https://github.com/George2012/gvidanto/pull/9) | `8ab8367` | 3 final rounds after a rebase; PASS on `8ab8367` | whole suite 1678 passed (4 skipped) on the four interpreters | merged 2026-12-24 as a fast-forward of the reviewed head (D-019) | the merged commit is the tested commit |
| P6 Supervised pilot | `phase-6/pilot` (kept) | [#10](https://github.com/George2012/gvidanto/pull/10) | `d984739` | 6 rounds; PASS on `b3ac15f` (not merged: one test failed) and on `d984739` | whole suite 1679 passed (4 skipped) on the four interpreters | merged 2026-12-25 as a fast-forward of the reviewed head (D-019) | the merged commit is the tested commit |
| P7A Cloud session fixes | `phase-7a/cloud-session-fixes` (kept) | [#11](https://github.com/George2012/gvidanto/pull/11) | `f22d3cf` | 3 rounds, PASS each time: `7ff098c` (10 minor, answered), `72a2777` (5 minor, 2 notes, answered; this head failed engine tests, found before any merge), `f22d3cf` (4 minor, 3 notes, follow in P7) | whole suite 1693 passed (4 skipped) on Python 3.12.10, 3.13.12, 3.14.3, 3.15.0rc2; validator, doctor 25/0/3, demo OK, 3.11 grammar | merged 2026-12-25 as a fast-forward of the reviewed head (D-019); version 0.1.1 (D-093) | the merged commit is the tested commit |
| P7 Cloud recovery | `phase-7/cloud-recovery-2` (kept) | [#12](https://github.com/George2012/gvidanto/pull/12) | `4364505` | 2 rounds: CHANGES_REQUESTED on `263a223` (2 major, 5 minor, 2 notes), PASS on `4364505` (4 minor, 2 notes, follow in P8) | whole suite 1694 passed (4 skipped) on Python 3.12.10, 3.13.12, 3.14.3, 3.15.0rc2; validator, doctor 25/0/3, demo OK, 3.11 grammar | merged 2026-12-26 as a fast-forward of the reviewed head (D-019); version 0.1.2 | the merged commit is the tested commit |
| P8 Hardening | `phase-8/hardening` (kept) | [#13](https://github.com/George2012/gvidanto/pull/13) | `b3c53bc` | 3 rounds: CHANGES_REQUESTED on `8ea6383` (2 major) and `a46bd8b` (2 major), PASS on `b3c53bc` (3 minor, 2 notes, follow in the next pull request) | whole suite 1787 passed (4 skipped) on the four interpreters; validator, doctor 25/0/3, demo OK, 3.11 grammar | merged 2026-12-26 as a fast-forward of the reviewed head (D-019); version 0.1.3, state schema 6 | the merged commit is the tested commit |
| P8 follow-up (D-104) | `phase-8/follow-up` (kept) | [#14](https://github.com/George2012/gvidanto/pull/14) | `72a5a11` | 6 rounds, PASS each time (`build/reviews/P8/follow-up-0.1.4.md`); the first full suites, on `0ae6c7f`, failed one test (the source rule of the package: an owner named in a skill), fixed in `72a5a11` before any merge | whole suite 1811 passed (4 skipped) on Python 3.12.10, 3.13.12, 3.14.3, 3.15.0rc2; validator with the one known warning (root `CLAUDE.md`), doctor 25/0/3, demo OK, 3.11 grammar (87 files) | merged 2026-12-26 as a fast-forward of the reviewed head (D-019); version 0.1.4 | the merged commit is the tested commit |
| Evidence record (documents only) | `docs/live-run-0.1.3` (kept) | [#15](https://github.com/George2012/gvidanto/pull/15) | `e05f6a8` | 2 rounds (`build/reviews/P8/evidence-record.md`): CHANGES_REQUESTED on `de944cf` (4 major, in the text), PASS on `e05f6a8` | whole suite 1811 passed (4 skipped) on Python 3.13.12 and 3.14.3; validator with the one known warning, doctor 25/0/3, demo OK, 3.11 grammar | merged 2026-12-26 as a fast-forward of the reviewed head (D-019); no version change | the merged commit is the tested commit |

## Open points

- P7 and P8 are closed. What their live runs did not show is listed in `docs/VERIFICATION.md`, section 9, and in
  the known gaps of `docs/STATUS.md`: a takeover in the middle of an implementation and a merge by the module with
  version 0.1.3 or later, a wake-up that continues a run and is then counted, a usage limit reported by the
  provider, hosted checks and required approvals, macOS.
- Two wordings of the live run of 0.1.3 and the notes of the reviews of 0.1.4 are open and recorded there.
- The scheduled task of the pilot is switched off by the owner and kept.

## Next step

P9 (preparation for the directory, `docs/PLAN.md`) starts only on the owner's instruction. Before a submission the
owner decides the publisher name and the support address; neither is invented.

## Continuing in a new session

Read `CLAUDE.md` and `docs/PLAN.md` on `main` (or on the open phase branch),
then this file. Compare with the real state before
acting:

```
gh api --method GET repos/George2012/gvidanto/pulls?state=all
gh api --method GET repos/George2012/gvidanto/branches
git log --oneline origin/main
```

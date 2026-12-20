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
| P0 Environment check | `phase-0/environment-check` | [#1](https://github.com/George2012/gvidanto/pull/1) | `54eb162` | round 1 running | 149/149 on Python 3.12, 3.13, 3.14, 3.15rc2; `claude plugin validate .` passes with one expected warning | pending | pending |
| P1 Working minimum | - | - | - | - | - | - | - |
| P2 GitHub and storage | - | - | - | - | - | - | - |
| P3 Full cycle | - | - | - | - | - | - | - |
| P4 Cloud and local release | - | - | - | - | - | - | - |

## Open points

- Q-001 (see `docs/DECISIONS.md` on the phase branch): the merge method for
  development pull requests is waiting for an owner decision. Needed before
  the first merge.

## Next step

1. Read the round 1 review of PR #1, fix findings in the same pull request,
   re-run the local checks, and get a fresh review of the new head.
2. Merge PR #1 once Q-001 is answered, the head is unchanged since the passing
   review and the checks are green on that head.
3. Verify that the merge commit is in the history of `main`, then start P1
   from the refreshed `main`.

## Continuing in a new session

Read `CLAUDE.md` and `docs/PLAN.md` on `main` (or on the open phase branch
while P0 is not merged), then this file. Compare with the real state before
acting:

```
gh api --method GET repos/George2012/gvidanto/pulls?state=all
gh api --method GET repos/George2012/gvidanto/branches
git log --oneline origin/main
```

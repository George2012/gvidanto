# P1 review, round 2

- Pull request: [#2](https://github.com/George2012/gvidanto/pull/2)
- Base `6dc4445aa744d41e490060691ff2bbb3461731af`, head `9eec234684a99fd2d0c06d9dd6ec18c0363b3f41`
- Reviewer: an independent agent in a new context, read-only, on its own checkout of the head. It was given the
  specification, the phase criteria, the range of commits, and the claims of round 1 as claims to verify. It was
  given no expected verdict.
- **Verdict: PASS** — no blocker, no major, 6 minor, 2 notes.

What the reviewer ran: the whole suite once on Python 3.12 (1100 tests, OK, 402 s); `test_engine.py` on 3.14 and
3.15rc2 (75 tests each, OK); the offline demo with answer sets A and B (both `Result: OK`, different criteria); a
complete simulated run through the command line in a scratch repository from `start` to the merge gate, with a
pause and a language change on `resume`; and four experiments in scratch repositories. All scratch work was
outside the checkout.

## Claims of round 1

| Finding | Result |
|---|---|
| F1, F3, F5, F6, F7, F10 | Hold in code and tests. |
| F2 | Holds for commit and push. One hook path is left open: R2-F1. |
| F4 | Holds for the request and the understanding, not for a proposed check command: R2-F2. |
| F9 | Holds for push and pull-request rights. The text of D-038 is not accurate: R2-F4. |
| F8, F11 | Named in the status document as known gaps, as claimed. |

## Criteria

Met: P1-AC1, AC2, AC3, AC4, AC6, AC7, AC9, AC10, AC11, AC12, AC13. P1-AC11 rests on the recorded live session,
which cannot be verified from a checkout.

Gap, minor: P1-AC5 (R2-F4: the late-right question is tested only in the pushing mode the demo and the tests can
enter) and P1-AC8 (R2-F1: the clean checkout runs with the full environment).

## Findings

| ID | Severity | Where | Finding | Suggested |
|---|---|---|---|---|
| R2-F1 | minor | `gvidanto/workspace.py` `clean_checkout` | The clean checkout for verification and for the review snapshot runs `git clone` and `git checkout --detach` with the full session environment. With a user-level relative `core.hooksPath`, a `post-checkout` file from the unreviewed commit ran and saw a planted token variable. Checked on Windows only. Residual of F2. | Run both commands with the hook environment and with hooks switched off; add a test with a relative global `hooksPath`. |
| R2-F2 | minor | `gvidanto/engine.py` `_on_survey` | A credential inside a survey's proposed check command is stored unmasked in the state and in the generated `DECISIONS.md`. A plan with the same command is refused; the survey is not. Residual of F4. | Refuse such a survey as a plan is refused; add the case to the tests. |
| R2-F3 | minor | `skills/start/SKILL.md` | A refused credential-shaped request stays on disk in `.gvidanto/run/inbox/request.json`, untracked and not yet excluded from Git. | Write the exclude entry before the first refusal, or have the skill delete the inbox file when the start is refused. |
| R2-F4 | minor | `docs/DECISIONS.md` D-038, `docs/STATUS.md` | From the skills and the command line, a `deploy`, `merge` or `paid` right of a later phase is never asked in this version; the test covers only the pushing mode. D-038 says the opposite of that test, and a non-simulated run still asks for `run_checks` before it stops. | Correct D-038, name the limit under known gaps, and stop asking `run_checks` in a run that cannot run a check, or say why. |
| R2-F5 | minor | `gvidanto/survey.py`, `gvidanto/textutil.py` | Owner answers, survey questions and review findings are silently rewritten when prose matches a masking pattern, for example an identifier after the word "token". Nothing tells anyone that an answer was changed. | Refuse a masked answer with the place named, or record the change; consider a stronger shape after "token" or "bearer". |
| R2-F6 | minor | `docs/STATUS.md` | Known gaps do not say that the Implementer's file tools are confined to the work tree by instruction only, and that the local state is within reach of a role. | Add the entry. |
| R2-F7 | note | `gvidanto/textutil.py` | Masking covers GitHub tokens, bearer and authorization values and URL credentials only. Other shapes pass. | Name the recognised shapes; widen the list before state is stored on GitHub. |
| R2-F8 | note | `gvidanto/workspace.py` `hook_env` | Not confirmed: `gh` may still read a token from the operating system keyring under the reduced environment. Not tested, because that would touch the real credential store. | Confirm on a throw-away account; if it answers, name the keyring under known gaps. |

## Not checked by the reviewer

- A live Claude Code session: the P1-AC11 evidence, placeholder substitution in the skills, and whether a tool
  call would be denied.
- `claude plugin validate .` and a live `doctor` run.
- Python 3.11 (not installed) and the full suite on 3.13, 3.14 and 3.15rc2 (the engine tests ran on 3.14 and
  3.15rc2).
- macOS, Linux and a cloud session, including the POSIX side of R2-F1.
- R2-F8.
- Several modules and most test bodies were not read line by line; they pass.
- Windows path length for deeply nested projects; concurrent processes on one run.

## What was done with the result

The verdict is `PASS` for the exact head. The whole suite had passed for that head on Python 3.12.10, 3.13.12,
3.14.3 and 3.15.0rc2 (1100 tests each). The head of the pull request and the target were read again and
compared, and `main` was moved to `9eec234` as a fast-forward (D-019).

The six minor findings and the two notes are answered in the first commit of phase 2, where they are reviewed
with that phase. Nothing was changed in the reviewed head after the verdict.

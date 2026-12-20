# P1 review, round 1

- Pull request: [#2](https://github.com/George2012/gvidanto/pull/2)
- Base `6dc4445aa744d41e490060691ff2bbb3461731af`, head `5cbaf387551408a76cfeedc0aa30306fd9f52eba`
- Reviewer: an independent agent in a new context, read-only, on its own checkout of the head. It was given the
  specification, the phase criteria and the two commits, and no expected verdict.
- **Verdict: CHANGES_REQUESTED** — 2 major, 5 minor, 4 notes.

What the reviewer ran: the whole suite once on Python 3.12 (1085 tests, OK), the offline demo (`Result: OK`),
`test_review.py` and `test_demo.py` on 3.13, 3.14 and 3.15rc2, and three throw-away scripts against the package
that confirmed findings F1 to F7. Notes F8 to F11 come from reading only.

## Criteria

| Criterion | Result | Remark |
| --- | --- | --- |
| P1-AC1 | met | |
| P1-AC2 | met | |
| P1-AC3 | met | |
| P1-AC4 | met | |
| P1-AC5 | gap | redaction can rewrite a source criterion (F1); the "no question" path needs a request field the skill does not offer (F8) |
| P1-AC6 | met | |
| P1-AC7 | met | |
| P1-AC8 | met | the recorded Python version is that of the interpreter running Gvidanto (F11) |
| P1-AC9 | met | |
| P1-AC10 | met | |
| P1-AC11 | met | the wording claims no more than one local session can show |
| P1-AC12 | gap | a language switch is recorded only inside an answer to open questions (F7) |
| P1-AC13 | gap | a paused run accepts results for actions that were never issued (F3) |

## Findings

| ID | Severity | Where | Finding |
| --- | --- | --- | --- |
| F1 | major | `gvidanto/engine.py` (`_on_plan`), `gvidanto/textutil.py` | Redaction silently rewrites acceptance criteria. A source criterion "Authorization: only admins may call bye" is accepted and stored as "Authorization: [redacted] may call bye"; "token expiration_timestamp" is masked the same way. The altered text goes into `PLAN.md` and the briefs. |
| F2 | major | `gvidanto/workspace.py` (`commit_all`) | Git hooks from the unreviewed phase work tree run with the session's credentials. With a tracked hooks directory, a hook written by the Implementer ran during the module's commit and saw `GH_TOKEN`, before verification and review. |
| F3 | minor | `gvidanto/engine.py` (`submit`) | A paused run accepts a chain of results (answers with grants, plan, plan shown) for actions that were never issued. |
| F4 | minor | `gvidanto/engine.py` (`start`, `_on_survey`) | A token in the request text or in the survey's `understanding` is stored unredacted in `state.json`; the request-text token also appears in `PLAN.md`. |
| F5 | minor | `gvidanto/engine.py` (`_on_review`) | When the pull request head moves during a review, every report is refused and `resume` reissues the same action; only `archive` leaves the state. |
| F6 | minor | `gvidanto/engine.py`, `gvidanto/workspace.py` | The plan's phase title reaches `git commit -m`, against the repository's own rule that a command line holds only values the module made. No shell is used; no exploit was found. |
| F7 | minor | `gvidanto/survey.py` | A language switch after the questions are resolved cannot be recorded. |
| F8 | note | `skills/start/SKILL.md`, `gvidanto/engine.py` | The engine accepts `grants` in a request; the start skill cannot send them. |
| F9 | note | `gvidanto/engine.py` | A run without `--simulate` asks for push and pull-request rights and then stops for good before the first phase. |
| F10 | note | `gvidanto/engine.py` (`_open_pr`) | `OPEN_PR` pushes the branch tip, not the verified commit; the head comparison comes after the push. |
| F11 | note | `gvidanto/verify.py` | The recorded tool version is that of Gvidanto's interpreter; a check whose program is a relative path (`./gradlew`) is refused as a missing tool. Neither limit is named in the documents. |

## Not checked by the reviewer

The live Claude Code session (cannot be re-run without a nested session); `claude plugin validate .` and the
substitution of the plugin variables in skill text; Python 3.11, macOS and Linux; the whole suite on 3.13 to
3.15; `doctor --allow-self` (network). A suspected false `manual_edit_preserved` after a crash between two
writes of the store was read, not reproduced.

## Outcome

All findings are answered in the same pull request; a new reviewer checks the new head.

# P6 review, round 4

Head `0332baa`, pull request #10. A new read-only reviewer.

**Verdict: CHANGES_REQUESTED** (2 major, 1 minor, 2 notes). The code fix and the pilot's evidence were found sound.

| ID | Severity | Where | Finding |
| --- | --- | --- | --- |
| F1 | major | `docs/VERIFICATION.md`, `docs/STATUS.md`, `docs/PLAN.md` | The Planner's gap was described too narrowly: it reads the checkout as it is, also one on the target branch but behind it, as in runs 2 and 3 of the pilot. The advice did not prevent it. |
| F2 | major | `README.md`, `docs/GUIDE.md` | Both still said that the module's merge on GitHub was not run for real. |
| F3 | minor | `docs/VERIFICATION.md`, `docs/STATUS.md` | The two cases left to regressions were not attempted, which the text should say; the correction after the failing check came through a new run. |
| F4 | note | `docs/VERIFICATION.md` | "The only way on" was stronger than the code supports. |
| F5 | note | `docs/VERIFICATION.md` | The P4 row about development merges needed a pointer to section 5. |

Fixed in `b3ac15f`.

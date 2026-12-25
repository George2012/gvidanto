# P6 review, round 3

Head `36be3f7`, pull request #10. A new read-only reviewer.

**Verdict: CHANGES_REQUESTED** (1 major, 1 minor, 1 note).

| ID | Severity | Where | Finding |
| --- | --- | --- | --- |
| F1 | major | `docs/VERIFICATION.md`, `docs/STATUS.md` | The claim that a failing check could be caused live only by making an agent fail on purpose is false: a failing test in the base of a phase does it safely. |
| F2 | minor | `docs/VERIFICATION.md` | A foreign commit is refused as `head_moved` at the gate, and by the `pr_head` stop earlier. |
| F3 | note | `docs/VERIFICATION.md` | Optional wording. |

A failing check was then exercised live (runs 4 and 5 of the pilot). Fixed in `0332baa`.

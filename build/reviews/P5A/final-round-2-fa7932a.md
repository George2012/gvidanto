# P5A final review, round 2

Head `fa7932a`, pull request #9. A new read-only reviewer.

**Verdict: CHANGES_REQUESTED** (1 minor).

| ID | Severity | Where | Finding |
| --- | --- | --- | --- |
| M1 | minor | `report.py`, `docs/PLAN.md` | The `--share` help and output and the plan still said nothing was sent. |

Fixed in `8ab8367`: the summary is "printed here and sent nowhere"; the plan says "nothing changed or uploaded". An answer now counts for the phase the state names.

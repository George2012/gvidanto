# P5A final review, round 1

Head `1a90c06`, base `4f5c2c7c5b27ce0195219ed3190ff9faa1db712d`, pull request #9. A new read-only reviewer.

**Verdict: CHANGES_REQUESTED** (2 minor, notes).

| ID | Severity | Where | Finding |
| --- | --- | --- | --- |
| M1 | minor | `report.py` | Owner answers were counted from the journal only, so a run whose journal lost them reported fewer answers than the state holds. |
| M2 | minor | `report.py`, docs | The header said nothing was sent, but finding the service branch can ask the origin which branches it has (`ls-remote`). |

Fixed in `fa7932a`: answers are the union of the state and the journal; the header and D-091 say what Git may ask the origin.

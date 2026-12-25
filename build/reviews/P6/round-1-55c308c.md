# P6 review, round 1

Head `55c308c`, pull request #10. A new read-only reviewer.

**Verdict: CHANGES_REQUESTED** (1 major, 6 minor, notes).

| ID | Severity | Where | Finding |
| --- | --- | --- | --- |
| F1 | major | `docs/STATUS.md` | The status still said that no live merge by the module was made. |
| F2 | minor | `docs/STATUS.md` | The sentence about the whole run being exercised only with the simulator was stale. |
| F3 | minor | `docs/CAPABILITIES.md` | The merge row did not say what was not covered live (merge queues, linear history, signed commits). |
| F4 | minor | `docs/CAPABILITIES.md` | "Live writes" and the footer did not mention the pilot. |
| F5 | minor | `docs/VERIFICATION.md` | A sentence of the Manager in run 2 was attributed to the module. |
| F6 | minor | `docs/VERIFICATION.md` | The reason for the cases left to regressions was overstated. |
| F7 | minor | `tests/test_render.py` | No test of a run with a merge by the module and a merge outside it together. |
| N | note | several | Wording ("seconds", "disposable"); elapsed time after archive and whether an owner's merge counts as a rescue, left for P8. |

Fixed in `b403cf8`.

# P8 review, round 2

Head `a46bd8b`, pull request #13. A new read-only reviewer with the findings of round 1.

**Verdict: CHANGES_REQUESTED** (no blocker, 2 major, 1 minor). Both major findings fail closed: nothing merges with
less authority. Of round 1: R2, R3, R4, R7, R8, R9 and R10 fixed; R1, R5 and R6 fixed in part.

| ID | Severity | Where | Finding | Answer |
| --- | --- | --- | --- | --- |
| S1 | major | `gvidanto/gate.py` `observe`, `gvidanto/engine.py` `_merge_check` | A required check that passes while the gate waits for the results still stopped the run for the owner: the pull request is read before the wait, so fresh "success" met the earlier "blocked", which then stood alone. The tests missed it because they read results once. | When "blocked" is the only reason and the engine may wait, the gate looks once more after a short pause and decides on that look; both decisions are journalled. Two regressions with a wait limit above zero. |
| S2 | major | `gvidanto/engine.py` `_merge_check` | An outage beside "blocked" (a required check or approval, and a read that failed) ended the wait: "blocked" was unexplained and not transient. This contradicted the guide and the records. | With a failed read beside it, "blocked" is not judged: the stop is the one for a service that did not answer and the wait is kept. Regression for a required check and for a required approval. |
| S3 | minor | `gvidanto/engine.py` `_merge_check` | The advice to merge by hand remained when a consent to deploy was never given (`deploy_unapproved` is not one of the shared codes). | The advice is given only when the right to merge is the only right any refusal is about. Regression. |

All three are answered in `b3c53bc`.

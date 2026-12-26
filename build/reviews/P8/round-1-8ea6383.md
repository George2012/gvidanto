# P8 review, round 1

Head `8ea6383` (base: the reviewed head of P7, `4364505`). A new read-only reviewer with the plan, the decisions
D-094 to D-102 and the owner's pass rule for the phase.

**Verdict: CHANGES_REQUESTED** (no blocker, 2 major, 5 minor, 3 notes). No change lets a merge, a push, a pull
request or a state write happen with less authority than before. The split of the engine tests lost nothing: all
329 functions and methods of the old module exist unchanged.

| ID | Severity | Where | Finding | Answer |
| --- | --- | --- | --- | --- |
| R1 | major | `gvidanto/engine.py` `_wait_kind`; `gvidanto/sim.py` | On a repository whose rules require a check or an approval, GitHub reports the merge state "blocked"; `github_blocked` was neither a transient nor an external reason, so the run stopped for the owner and the new waits were not reached. The simulator reported "clean" for every open pull request, which hid it. Fails closed: no merge was at risk. | D-103: "blocked" is explained when the gate itself read the missing check or review; alone it stays a refusal; the gate still allows a merge only when the state cleared. The simulator reports "blocked" while a rule it can judge is unmet. Four regressions. |
| R2 | major | `docs/GUIDE.md`, known limitations | The guide still said that an Implementer cannot report a check that already fails on the base; D-094 changed that. | Corrected to what the module does. |
| R3 | minor | `docs/GUIDE.md`, `gvidanto/state.py` | An earlier version refuses a schema-6 state with "unknown field" only, and the guide did not tell the user about mixed versions. | A paragraph in the guide; a later schema is named before the fields are compared. |
| R4 | minor | `gvidanto/state.py` `upgrade` | A damaged schema-5 state with a wait state that is a list or an object raised `TypeError`. | The actor is looked up only for a text; regression. |
| R5 | minor | `tests/test_engine_merge.py` | "An outage neither ends nor restarts a wait" was not pinned, at the gate or after the merge. | Two regressions. |
| R6 | minor | `gvidanto/gate.py`, `gvidanto/engine.py` | The codes for an ended or misplaced right are shared by the rights to merge, to deploy and to pay; `gate_right` advised a merge by hand also for an ended consent to deploy. | A refusal names its right; `gate_right` and its advice only for the right to merge; regression. |
| R7 | minor | `gvidanto/engine.py`, `post_merge_unknown` | The stop named the owner as the one who acts, not the service. | `actor="service"`; asserted. |
| R8 | note | `--target-checks required` | A first check that passed counts although a slower one may not exist yet. | Said in the guide. |
| R9 | note | `continue_run` | The end of the wake-up agreement is read when a wake-up begins. | Said in the guide. |
| R10 | note | `gvidanto/state.py` | A phase wait whose deadline lies before its start validated. | Refused; regression. |

All ten are answered in `a46bd8b`.

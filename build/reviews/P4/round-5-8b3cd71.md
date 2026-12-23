## Independent review, round 5

Fresh context, read-only, Opus. Head reviewed: `8b3cd71`.

**Verdict: PASS.** No blocking or major finding. Round-4 findings F1 to F4 are settled at the head and the fixes of rounds 1 to 3 hold. Reviewer's runs at the head: full suite on 3.12.10 with the UTF-8 variables unset, 1565 OK; `acceptance --fast` 4/4 with no network attempt; `package` on 3.12 and 3.15 into folders with a space and `ü`, identical SHA-256 `de0c4358…4b91`, 59 files; `claude plugin validate .` passed with the two expected warnings; `demo --handover` OK; `doctor --offline --allow-self` 13 PASS, 0 FAIL, 3 NOT_RUN; fallback install and removal in a non-ASCII path left only the project's own files; OwnerAnswerTest and test_loop pass on 3.15.

Criteria: P4-AC1, AC2, AC3, AC5, AC6, AC7, AC8, AC9 met; AC4 with the named gap R-WAIT-8 (the agreed wake-ups are not recorded; a real wake-up is NOT_RUN).

| ID | Severity | File | Finding | Suggestion |
|---|---|---|---|---|
| F1 | minor | gvidanto/proc.py:69 | Remote names Git accepts but `_REMOTE_NAME` excludes (`_up`, `my@remote`, `up+stream`, `üp`) reach a network remote without a record in the network log; Git's `GIT_ALLOW_PROTOCOL=file` still blocks the transport. D-079's "complete list" omits them. | Look up every positional that `git remote` lists instead of matching a pattern, or add the case to D-079 and STATUS with a test. |
| F2 | note | docs/CAPABILITIES.md:62 | Rows backed by offline simulations (continuation handler, fresh-clone continuation, owner answer) are marked Local PASS while the legend says PASS means a real run; each row's note says what ran. | Mark them like row 44 or as "PASS (offline simulation)". |
| F3 | note | gvidanto/state.py:819 | Leftover `owner_extends` wording in the `upgrade()` docstring and STATUS P4-AC9 ("the same stop comes back"; since round 4 it comes back as a `loop` stop). | Reword to the `owner_since` behaviour. |

Decision: merge the reviewed head `8b3cd71` as it is (PASS, no blocking finding). F1 to F3 are recorded as open follow-ups for a later change; none lets a network attempt through, since Git refuses the transport.

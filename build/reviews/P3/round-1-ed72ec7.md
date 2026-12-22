# P3 review round 1 — head ed72ec77a2ae63c1ba0c4368b583ec5c9921f512

Verdict: CHANGES_REQUESTED. Suite 1429 OK on Python 3.12 / Windows (reviewer's run); demo Result: OK.

Criteria: P3-AC1, AC5, AC6, AC7 met with gaps (F1, F2, F3, F7); AC2, AC3, AC4, AC8, AC9, AC10, AC11 met.

## Findings

- F1 major, gvidanto/engine.py:2198 — A resumed merge is sent on a stale gate decision (pause between intent and
  request, or merge_unknown). `_merge` checks only pull.state, head == record['merge']['head'], the merge right and
  the method before `hub.merge_pull`; base, CI, branch rules, approvals, deploy/paid rights are not re-read. In the
  pause case `_intend` saved stage MERGING before `_before_send` raised `_NotSent`; in the lost-answer case
  `_after_merge_error` leaves MERGING with merge_unknown/recheck; `resume` clears the stop and `_step` goes straight
  to MERGE, never MERGE_CHECK. Reproduced: (a) TransportError on merge_pull -> merge_unknown; main moves, head CI
  fails; resume -> merged, gate_checked count stays 1. (b) pause right after the merge intent; CI then fails and
  main requires 1 approval; resume -> merged with no new gate decision. Suggestion: when `_merge` finds a journal
  entry not DONE and the PR still open and unmerged, `_back_to_gate` instead of sending (MERGE_CHECK re-reads every
  fact, MERGE follows in the same step), or `resume` moves a MERGING phase back to MERGE_CHECK. Tests for both.
- F2 major, gvidanto/engine.py:2645 — Reviewer and expert can disagree forever: `_open_dispute` detects a repeat
  only by `review.finding_fingerprint` (path + normalised expected text). A rejected dispute sends the same head
  back to review; CHANGES_REQUESTED on the same head is not counted (record_failure counts only fix and new_head);
  a rejection is never counted; no limit on review rounds or disputes per head. D-066 claims "a finding disputed a
  second time in the phase stops for the owner". Reproduced: 4 reworded disputes in a row: rounds 5, disputes 5,
  loop.unsuccessful 0, no NEEDS_OWNER. Suggestion: bound disputes independently of wording (a second dispute on
  the same head, or a review that keeps a blocking finding on a file the rejection covered -> dispute_unsettled),
  or count rejection + CHANGES_REQUESTED on the same head as an unsuccessful round. Test + align D-066.
- F3 minor, gvidanto/verify.py:267 — failure fingerprint includes test-count lines ("Ran 3 tests" vs "Ran 4
  tests" differ), so adding the regression test the method demands resets the same-error streak. Normalise
  counts, or fingerprint failing test ids and assertion lines.
- F4 minor, gvidanto/engine.py:2187 — the Planner's per-phase merge_method overrides the owner's --merge-method
  and PLAN.md never shows it. Owner's request should win over an agent-written plan; render the method per phase.
- F5 minor, gvidanto/engine.py:2342 — the plan's post_merge items are rendered under "After the merge" but never
  run; with no agreed checks (ABSENT) a phase becomes DONE after the merge with nothing checked on the target.
  Treat ABSENT with non-empty post_merge items as a stop for the owner / required check; at least a known gap.
- F6 minor, docs/DECISIONS.md:73 — R-GATE-5 requires explaining the remaining risk of a base change at request
  time; nothing does. Add to D-057 and STATUS known gaps: sha guards the head only; base freshness needs GitHub's
  "require branches to be up to date"; merge queues are refused.
- F7 minor, tests/test_loop.py:185 — `test_no_outcome_is_an_approval` compares constants and cannot fail, yet is
  cited for P3-AC6. Drop from evidence or replace with a behavioural test.
- F8 minor, docs/CAPABILITIES.md:52 — the demo row still describes one phase without a merge.
- F9 note, engine.py:2282 — `_after_merge_error` reads the target branch and discards the value.
- F10 note, engine.py:1944 — a same-repository PR found on the run's branch is adopted with its author (after a
  lost create_pull answer a collaborator could open it first; content still must equal the verified head).
  Compare with the authenticated user where available, or document next to D-061.
- F11 note, engine.py:1218 — after a limit followed by a pause, the result issued before the limit is refused as
  stale (submit accepts only paused_from). Accept the limit's revision too; test.
- F12 note, workspace.py:806 — D-062 says the simulator merges "without the user's configuration", but the user's
  global Git configuration still applies in its clone. Null GIT_CONFIG_GLOBAL/NOSYSTEM there, or soften D-062.
- F13 note, engine.py:242 — pending CI is recorded as BLOCKED (gate_wait, wake none); WAIT_CHECKS and
  WAIT_EXTERNAL_REVIEW are never set; R-WAIT-2 names WAIT_CHECKS as distinct. Record gate_wait as WAIT_CHECKS, or
  note the mapping.

## Not checked by the reviewer
Python 3.11 (parse only), 3.13–3.15, POSIX; live merge/gate; real limit, wake-up and live expert; executed
upgrade of a schema-2 run parked at P2's merge gate; prompt-injection robustness of agents.

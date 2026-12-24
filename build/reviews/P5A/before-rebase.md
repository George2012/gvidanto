# P5A reviews before the rebase

The run report was reviewed on its branch before P5 merged, by a new read-only reviewer each round. Rounds 2 to 9 returned `CHANGES_REQUESTED`; each finding was fixed with regression tests that fail on the earlier head. Round 10 returned `PASS` on `8b2f1d1`, with one non-blocking minor (a kept copy written before the journal bytes were checked) and notes. These were folded into the first round after the rebase.

The branch was then rebased onto main `4f5c2c7` (P5), which needs a new review of the rebased head: see the final rounds.

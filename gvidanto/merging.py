"""The merge of a phase: the gate, the one request, and the check after it. A part of the engine.

:class:`Merging` is mixed into :class:`gvidanto.engine.Engine`. The gate
(:mod:`gvidanto.gate`) decides on facts read now; the merge is sent once, on
a decision made in the same step (D-057); a merge that happened is confirmed
on the target branch before the phase is done (D-058). A wait for something
outside the run has a deadline here (R-WAIT-2).
"""

from __future__ import annotations

import contextlib
import dataclasses
from typing import TYPE_CHECKING, Any, Callable

from gvidanto import ciwait, gate, journal, routing, triggers, verify, workspace
from gvidanto import grants as rights
from gvidanto import lease as leases
from gvidanto.blocks import _block, _short
from gvidanto.clock import seconds_between, shifted
from gvidanto.errors import GitError, GitHubError
from gvidanto.evidence import awaits_remote
from gvidanto.gitio import Git
from gvidanto.state import MERGE_METHODS, phase_plan
from gvidanto.textutil import quoted_names, redact, squeeze

if TYPE_CHECKING:
    from gvidanto.engine import Pending

#: Where GitHub looks for the workflows of a repository.
WORKFLOW_DIRECTORY = ".github/workflows"

#: The order in which a merge method is chosen when the plan and the request name none
#: the repository allows (D-056).
MERGE_PREFERENCE = ("squash", "merge", "rebase")

#: How long a phase waits for the checks of its pull request, and for a review
#: on GitHub, before the wait becomes a stop for the owner (R-WAIT-2: a bounded
#: wait has a deadline). Nothing runs in between: the facts are read again on
#: ``resume`` and on a wake-up.
CHECKS_WAIT_SECONDS = 24 * 3600
REVIEW_WAIT_SECONDS = 7 * 24 * 3600
_WAIT_SECONDS = {"checks": CHECKS_WAIT_SECONDS, "review": REVIEW_WAIT_SECONDS, "target_checks": CHECKS_WAIT_SECONDS}
#: The stop a wait outside the run is recorded as, and what it waits for, in words.
_WAIT_BLOCK = {"checks": "checks_wait", "review": "review_wait", "target_checks": "target_checks_wait"}
_WAIT_NAMES = {
    "checks": "the checks of the pull request",
    "review": "a review on GitHub",
    "target_checks": "the checks of the target branch",
}


def _names(names: Any, limit: int = 5) -> str:
    return quoted_names(names, limit)


def _unconfirmed_methods(entry: dict[str, Any]) -> list[str]:
    """The methods of earlier merge requests of a journal entry that may have been sent and were never confirmed."""
    found = entry["intent"].get("unconfirmed_methods")
    return [str(item) for item in found if item in MERGE_METHODS] if isinstance(found, list) else []


#: The pause before the one more look at a pull request that GitHub calls "blocked" for no reason
#: the gate could read. Bounded by the engine's own limit for waiting on results.
BLOCKED_SETTLE_SECONDS = 10.0

#: Added to a refused gate that names the right to merge among other reasons.
_RIGHT_ADVICE = (
    "The right to merge is never added to a run under way; one you gave and that ended you can give again. Once the "
    "other reasons are gone, merge the pull request yourself, or close this run and start a new run with the right."
)

#: Added to a stop for a remote result that did not come and that no answer sets aside.
_HAND_ADVICE = (
    "Where no result can come (GitHub Actions switched off, a fork without them), merge the pull request yourself at the "
    "reviewed head {head} as far as the rules of the branch let you, then resume: the run takes the merge over and "
    "checks the target."
)

#: Added to a wait for the checks of the target that ran out, when the run was started to require them.
_REQUIRED_ADVICE = (
    "This run was started to require a result on the target branch (--target-checks required), so it never goes on "
    "without one, whoever asks for it: run the checks for the merge commit on GitHub (run the workflow again, or start it "
    "by hand for the target branch), then resume. When none can come, close this run; the merge stays."
)

#: The same place in a run that pushes nothing: no pull request exists outside this checkout.
#: What to do about a moved target in a run that updates no branch itself: started before 0.5.0, or switched off.
_BEHIND_ADVICE = (
    "This run does not bring its branch up to date by itself. Press Update branch on the pull request (or merge the "
    "target into the branch yourself), then resume: the run takes the new commit over, checks it and has it reviewed."
)
_SIMULATION_ADVICE = (
    "This run was started with --simulate: it pushes nothing, so it holds no right to merge and there "
    "is no pull request on GitHub to merge. Once the other reasons are gone, the simulation ends at this gate with "
    "the reviewed work on its phase branch."
)


def _wait_kind(codes: set[str]) -> str | None:
    """What a refused gate waits for outside the run: ``checks``, ``review``, or ``None``.

    ``None`` when a reason needs a decision or a fix, and when only the
    service did not answer. Checks come first when both are open: they end
    sooner, and the gate names every reason either way.

    GitHub's own "a rule of the branch is not satisfied" is explained when
    the gate itself read the check or the review that is missing: GitHub
    reports that state for exactly these. It then changes nothing about
    what the run waits for. Alone it stays a refusal: the gate found no
    reason for it, so nobody knows what to wait for. A merge is allowed
    only when the state has cleared, whatever is decided here.
    """
    explained = codes & {gate.CI_PENDING, gate.CI_REQUIRED_MISSING, gate.APPROVAL_REQUIRED, gate.CHANGES_REQUESTED}
    if explained:
        codes = codes - {gate.GITHUB_BLOCKED}
    if not codes or not codes <= (gate.TRANSIENT | gate.EXTERNAL):
        return None
    if codes & {gate.CI_PENDING, gate.CI_REQUIRED_MISSING}:
        return "checks"
    if codes & {gate.APPROVAL_REQUIRED, gate.CHANGES_REQUESTED}:
        return "review"
    return None


def _wait_fact_unread(kind: str, observed: gate.Observed) -> bool:
    """Whether the look did not read the fact a wait of this kind is about.

    The pull request names the commit the results and the approvals are
    about, and the rules of the branch say what is required: without either
    neither kind can be judged. A wait for checks is also about the results
    of the head commit, a wait for a review about the reviews.
    """
    if observed.pull is None or observed.rules is None:
        return True
    if kind == "checks":
        results = observed.results
        if results is None or results.outcome == ciwait.UNAVAILABLE:
            return True
        # "Nothing was reported" says nothing while nobody knows whether the repository has workflows.
        return results.outcome == ciwait.NOT_REPORTED and observed.automation is None
    return observed.reviews is None


def _beside_a_kept_wait(observed: gate.Observed) -> frozenset[str]:
    """The reasons that may stand beside an unread fact without ending the wait that runs.

    Without the rules of the branch a required check that has not reported
    reads as "not reported", or as "no checks at all" in a repository with
    no workflows, and either is a refusal on its own: there it is the unread
    rules speaking.
    """
    codes = gate.TRANSIENT | gate.EXTERNAL | {gate.GITHUB_BLOCKED}
    return codes | {gate.CI_NOT_REPORTED, gate.NO_CHECKS} if observed.rules is None else codes


def _outside_wait(
    state: dict[str, Any], record: dict[str, Any], kind: str, waited: dict[str, Any] | None, *, now: str, detail: str,
    advice: str = "",
) -> dict[str, Any]:
    """Record that a phase waits for something outside the run, or that this wait ran out (R-WAIT-2).

    ``waited`` is the wait the phase recorded before this look: the same
    kind keeps its start and its deadline, however often the facts are read
    again. Past the deadline the wait becomes a stop for the owner, and the
    phase waits for nothing: the owner's ``resume`` starts a new wait.
    """
    if waited is not None and waited["kind"] == kind:
        waiting = {**waited, "rechecks": waited["rechecks"] + 1}
    else:
        waiting = {"kind": kind, "since": now, "deadline": shifted(now, _WAIT_SECONDS[kind]), "rechecks": 0}
    if seconds_between(waiting["deadline"], now) >= 0:
        record["waiting"] = None
        text = (
            f"the wait for {_WAIT_NAMES[kind]}, begun at {waiting['since']}, ended at {waiting['deadline']}; "
            f"seen last: {detail}"
        )
        return _block(state, "wait_expired", now=now, detail=text, recheck=True, advice=advice)
    record["waiting"] = waiting
    return _block(state, _WAIT_BLOCK[kind], now=now, detail=detail, recheck=True, since=waiting["since"],
                  deadline=waiting["deadline"])


class Merging:
    """What :class:`gvidanto.engine.Engine` does with a reviewed pull request (see the module text)."""

    def _repo_name(self, state: dict[str, Any], hub: Any) -> str:
        """The repository the pull requests of the run belong to."""
        if state["repo"]["backend"] == "rest":
            return str(state["repo"]["slug"])
        # The simulated repository has a name of its own.
        return str(hub.repo_facts().full_name)

    def _pr_author(self, state: dict[str, Any], phase_id: str, number: int) -> str | None:
        """Who opened pull request ``number`` for the phase, as the journal of the run recorded it."""
        for entry in state["operations"]:
            result = entry["result"] or {}
            if (
                entry["kind"] == "pull_request"
                and entry["phase_id"] == phase_id
                and entry["status"] == journal.DONE
                and result.get("number") == number
                and isinstance(result.get("author"), str)
            ):
                return str(result["author"])
        return None

    def _foreign(self, state: dict[str, Any], phase_id: str, pull: Any, name: str) -> str | None:
        """Why ``pull`` is not the pull request this run opened for the phase; ``None`` when it is (P3-AC11)."""
        record = state["execution"]["phases"][phase_id]
        author = self._pr_author(state, phase_id, int(record["pr"]))
        problems = []
        if pull.number != record["pr"]:
            problems.append(f"number #{pull.number}, the run opened #{record['pr']}")
        if pull.head_ref != record["branch"] or pull.base_ref != state["repo"]["target"]:
            problems.append(f"branches {_names([pull.head_ref, pull.base_ref])}")
        if (pull.head_repo or "").lower() != name.lower() or (pull.base_repo or "").lower() != name.lower():
            problems.append(f"repositories {_names([pull.head_repo or 'none', pull.base_repo or 'none'])}")
        if author is not None and pull.author != author:
            problems.append(f"author {_names([pull.author or 'none'])}, the run's pull request was opened by "
                            f"{_names([author])}")
        return "; ".join(problems) or None

    def _merged_found(
        self, state: dict[str, Any], phase_id: str, pull: Any, now: str, *, external: bool, method: str | None
    ) -> list[dict[str, Any]]:
        """Record a merge GitHub reports, and go on to the check after it."""
        record = state["execution"]["phases"][phase_id]
        merge = record["merge"] or {"head": pull.head_sha, "base": pull.base_sha, "method": None}
        record["merge"] = {
            "head": merge["head"],
            "base": merge["base"],
            "method": method if method is not None else merge.get("method") if not external else None,
            "merge_sha": pull.merge_commit_sha,
            "merged_at": now,
            "external": external,
            "accepted": merge.get("accepted"),
        }
        record["stage"] = "POST_MERGE"
        return [{
            "event": "merge_found" if external else "merged",
            "phase": phase_id,
            "pr": record["pr"],
            "head_sha": merge["head"],
            "merge_sha": pull.merge_commit_sha,
            "method": record["merge"]["method"],
            "external": external,
        }]

    def _expected(self, state: dict[str, Any], phase_id: str, name: str, now: str) -> gate.Expected:
        """What the run holds to be true at ``now``: its review, its checks, its lock and its rights."""
        record = state["execution"]["phases"][phase_id]
        # The whole round counts: a pass that is missing or did not pass leaves the gate without a review.
        passed = routing.passing_review(record)
        review_fact = None
        if passed is not None:
            review_fact = gate.ReviewFact(
                verdict=passed["verdict"], pr=passed["pr"], head=passed["head_sha"], base=passed["base_sha"],
                round=passed["round"], blocking=passed["blocking"],
            )
        checked = record["verifications"][-1] if record["verifications"] else None
        verification = None
        if checked is not None and checked["status"] != verify.STATUS_ABSENT:
            verification = gate.VerificationFact(sha=checked["sha"], passed=checked["status"] == verify.STATUS_PASS)
        module_checked = verification is not None and "kinds" in checked
        return gate.Expected(
            project_id=state["project_id"], repo=name, target=state["repo"]["target"], phase_id=phase_id,
            pr_number=int(record["pr"]), head_ref=record["branch"], review=review_fact, verification=verification,
            local_checks_agreed=module_checked or bool(state["agreed_checks"]) and not awaits_remote(record),
            remote_needed=awaits_remote(record),
            lease_held=leases.status(state, self.owner, now) == leases.MINE,
            paused=state["pause_requested"],
            permits=rights.permits(state, repo=state["repo"]["slug"], branch=state["repo"]["target"], now=now),
            author=self._pr_author(state, phase_id, int(record["pr"])),
        )

    def _scope_of(self, state: dict[str, Any], phase_id: str, hub: Any) -> Any:
        """Which workflows can report for the head of the phase's pull request, as the gate asks for it."""
        record = state["execution"]["phases"][phase_id]

        def scope(automation: Any, pull: Any) -> triggers.Scope:
            return self._workflow_scope(hub, automation, head=pull.head_sha, branch=record["branch"],
                                        base=record["base_sha"], target=state["repo"]["target"])

        return scope

    def _decide_now(
        self, state: dict[str, Any], phase_id: str, name: str, observed: gate.Observed, hub: Any
    ) -> gate.Decision:
        """The decision on facts read just now, with the rights and the lock as they are at this moment.

        Reading may have waited for checks: a right that ended meanwhile has ended.
        """
        if observed.pull is not None and observed.automation is not None:
            started = self._unlisted(state, hub, observed.automation, head=observed.pull.head_sha, merging=True)
            observed = dataclasses.replace(observed, unlisted=started)
        return gate.decide(self._expected(state, phase_id, name, self.clock()), observed)

    def _unlisted(
        self, state: dict[str, Any], hub: Any, automation: Any, *, head: str, merging: bool = False,
        phase_id: str | None = None,
    ) -> tuple[str, ...]:
        """Workflow files GitHub does not list and that publishing ``head`` may start (D-131).

        A push of the phase branch and its pull request start what the files
        of ``head`` say; after a merge everything may run that is not set off
        by hand alone (:func:`gvidanto.triggers.may_run_after_merge`).
        What is not understood or cannot be read may start. A run that pushes
        nothing starts nothing.
        """
        if not state["repo"]["push"] or automation.actions_enabled is False:
            return ()
        if merging:
            return self._costly_files(automation, head)
        record = state["execution"]["phases"][phase_id]
        found = self._workflow_scope(hub, automation, head=head, branch=record["branch"], base=record["base_sha"],
                                     target=state["repo"]["target"])
        listed = (*automation.workflows, *automation.workflow_paths)
        names = dict.fromkeys([*(path for path, _ in found.expected), *found.possible])
        return tuple(name for name in names if name not in listed)

    def _costly_files(self, automation: Any, commit: str) -> tuple[str, ...]:
        """Workflow files of ``commit`` GitHub does not list and that may run once they are on the target.

        Asked before a merge, and early about the target itself. Which of
        them report on the commit is another question (:meth:`_workflow_scope`).
        """
        names, read_file = self._workflow_files(commit)
        if names is None:
            return (WORKFLOW_DIRECTORY,)
        known = {*automation.workflow_paths, *automation.disabled_paths}
        return tuple(path for path in names if path not in known and triggers.may_run_after_merge(read_file(path)))

    def _workflow_files(self, commit: str) -> tuple[tuple[str, ...] | None, Callable[[str], str | None]]:
        """The workflow files in the tree of ``commit`` (``None`` when it cannot be read), and how to read one.

        The reader answers ``""`` for a file the commit does not have and
        ``None`` for one that cannot be read.
        """
        git = Git(str(self.project), runner=self.runner)
        done = git.read_raw(["ls-tree", "-r", "-z", "--name-only", commit, "--", WORKFLOW_DIRECTORY])
        names = tuple(sorted(
            path for path in done.stdout.split("\0")
            if path.endswith((".yml", ".yaml")) and path.rpartition("/")[0] == WORKFLOW_DIRECTORY
        )) if done.ok else None

        def read_file(path: str) -> str | None:
            if names is None:
                return None
            if path not in names:
                return ""
            text = git.read_raw(["cat-file", "-p", f"{commit}:{path}"])
            return text.stdout if text.ok and text.stdout else None

        return names, read_file

    def _merge_check(self, state: dict[str, Any], pending: Pending, now: str) -> list[dict[str, Any]]:
        """Evaluate the merge gate on facts read now and record the decision.

        An allowed merge moves the phase to ``MERGING``; the merge itself is
        the next action. A pull request somebody else merged already is
        reconciled when it is this run's and was merged at the reviewed head
        (D-059); otherwise the run stops.
        """
        phase_id = str(pending.phase_id)
        record = state["execution"]["phases"][phase_id]
        # An answer about missing results counts for this look alone, whatever it finds.
        answered, record["accepted"] = record["accepted"], None
        if record["updates"]["active"] is not None:
            found = self._interrupted_update(state, phase_id, now)
            if found is not None:
                return found
        # A wait outside the run lasts only while the gate finds it again.
        waited, record["waiting"] = record["waiting"], None
        hub = self._hub(state)
        name = self._repo_name(state, hub)
        try:
            seen = hub.get_pull(int(record["pr"]))
        except GitHubError:
            seen = None  # the gate reads it again and names what is missing
        if seen is not None and seen.merged:
            foreign = self._foreign(state, phase_id, seen, name)
            if foreign is not None:
                return [_block(state, "foreign_pr", now=now, detail=f"pull request #{seen.number}: {foreign}", recheck=True)]
            return self._merged_outside(state, phase_id, seen, now)
        expected = self._expected(state, phase_id, name, self.clock())

        read: list[ciwait.Results] = []

        def results(github: Any, sha: str, *, required: Any, workflows: Any) -> ciwait.Results:
            found = ciwait.wait(github, sha, required=required, workflows=workflows, limit=self.wait_limit,
                                sleep=self._awake)
            read.append(found)
            return found

        scope = self._scope_of(state, phase_id, hub)
        with self._held(state):
            observed = gate.observe(hub, expected, results=results, scope=scope)
        decision = self._decide_now(state, phase_id, name, observed, hub)
        earlier: list[dict[str, Any]] = []
        if self.wait_limit > 0 and {item.code for item in decision.refusals if item.right is None} == {
            gate.GITHUB_BLOCKED
        }:
            # GitHub's "blocked" with nothing the gate read to explain it (a right or a consent the run
            # lacks explains nothing about GitHub's state, so it does not count). The pull request is read
            # before the results are waited for, so a required check that passed during that wait
            # leaves the state of before it; and GitHub may clear the state a moment after its reason
            # is gone. One more look, after a short pause, decides. It is a whole look: nothing of
            # the first one is kept, and its decision is journalled as it was.
            earlier.append({"event": "gate_checked", "phase": phase_id, "pr": record["pr"], **decision.to_dict()})
            self._sleep(min(self.wait_limit, BLOCKED_SETTLE_SECONDS))
            read.clear()
            with self._held(state):
                observed = gate.observe(hub, expected, results=results, scope=scope)
            decision = self._decide_now(state, phase_id, name, observed, hub)
        self._rules_read = observed.rules
        event = {"event": "gate_checked", "phase": phase_id, "pr": record["pr"], **decision.to_dict()}
        reasons = "; ".join(f"{item.code}: {item.text}" for item in decision.refusals)
        codes = {item.code for item in decision.refusals}
        # A read that failed, with GitHub's "blocked" beside it: the reason for "blocked" may be in
        # what was not read, so it is not judged now. It is the same stop as a service alone.
        rest = codes - {gate.GITHUB_BLOCKED}
        unread = bool(rest) and rest <= {gate.ENDPOINT_UNAVAILABLE, gate.MERGEABILITY_UNKNOWN}
        # A wait that runs, with the fact it is about unread: nothing says that it is over or that
        # another one began. Only reasons a wait or an unread fact can stand for are beside it;
        # anything else is judged as always.
        kept = (
            waited is not None
            and gate.ENDPOINT_UNAVAILABLE in codes
            and _wait_fact_unread(waited["kind"], observed)
            and codes <= _beside_a_kept_wait(observed)
        )
        asked = [found.retry_after for found in read[-1:] if found.retry_after is not None]  # of the look that decided
        if observed.retry_after is not None:
            asked.append(observed.retry_after)
        retry_after = max(asked) if asked else None
        if retry_after is not None and not decision.allowed:
            # GitHub named the time to stay away: the next look is not earlier. It is named in every
            # stop, also in one that is itself a wait for checks or for a review.
            event["retry_after"] = round(retry_after)
            reasons += f"; GitHub asks to wait {round(retry_after)} s before the next read"
        silence = self._only_silence(state, record, decision, observed)
        accepted = silence is not None and self._answer_fits(
            state, answered, "checks_unreported", decision.head, silence
        )
        if accepted:
            event["accepted"] = answered["n"]
        if decision.allowed or accepted:
            if not state["repo"]["push"]:
                detail = f"pull request #{record['pr']} at {_short(decision.head)} on {_short(decision.base)}"
                return [*earlier, event, _block(state, "merge_without_push", now=now, detail=detail)]
            record["merge"] = {
                "head": str(decision.head), "base": str(decision.base), "method": None, "merge_sha": None,
                "merged_at": None, "external": False, "accepted": answered["n"] if accepted else None,
            }
            record["stage"] = "MERGING"
            return [*earlier, event]
        outside = self._after_look(state, phase_id, observed, codes, now)
        if outside is not None:
            return [*earlier, event, *outside]
        if kept:
            # What could be read may name another wait (a branch that requires a check and an
            # approval, with the results of the checks unread), or a refusal that only the unread
            # rules would turn into a wait: the running wait is not replaced on half the facts. It
            # keeps its start and its deadline, and past the deadline it is the owner's, as ever.
            if seconds_between(waited["deadline"], now) >= 0:
                stopped = _outside_wait(state, record, waited["kind"], waited, now=now, detail=reasons)
                if waited["kind"] == "checks":
                    record["waiting"] = waited  # an outage begins no second wait: the next look finds this one over
                return [*earlier, event, stopped]
            record["waiting"] = waited
            return [*earlier, event, _block(state, "gate_wait", now=now, detail=reasons, recheck=True)]
        kind = _wait_kind(codes)
        over = waited is not None and waited["kind"] == "checks" and seconds_between(waited["deadline"], now) >= 0
        if silence is not None and (codes == {gate.CI_NOT_REPORTED} or over):
            # Nothing reported, nothing failed, and waiting longer brings nothing: the owner decides. A wait
            # keeps its deadline, so that a ``resume`` reads again and starts no new one.
            record["waiting"] = waited
            return [*earlier, event, _block(state, "checks_unreported", now=now, detail=reasons, recheck=True)]
        by_hand = _HAND_ADVICE.format(head=_short(decision.head))
        if kind is not None:
            return [*earlier, event, _outside_wait(state, record, kind, waited, now=now, detail=reasons,
                                                   advice=by_hand if kind == "checks" else "")]
        if decision.retry or unread:
            # GitHub did not answer something, but not what a running wait is about (that case is
            # the kept wait above): its fact was read and names nothing to wait for, so that wait
            # is over. It is not carried past its reason, and not past its deadline.
            return [*earlier, event, _block(state, "gate_wait", now=now, detail=reasons, recheck=True)]
        # Which rights the refusals are about. The advice "merge it yourself" fits only when the right
        # to merge is the only one: a merge by hand also deploys and starts paid workflows, so it is
        # no answer to a consent to those that ended, was given for something else or was never given.
        about = {item.right for item in decision.refusals if item.right is not None}
        if codes and codes <= gate.RIGHTS and about == {"merge"}:
            if not state["repo"]["push"]:
                # A run that pushes nothing is not asked for the right to merge (a right that cannot be
                # used is not asked for), so its absence is no finding and "merge it on GitHub" no advice:
                # the simulation ends here, as it does when the gate allows (``merge_without_push``).
                detail = f"pull request #{record['pr']} at {_short(decision.head)} on {_short(decision.base)}"
                return [*earlier, event, _block(state, "simulation_end", now=now, detail=detail)]
            # Nothing is left to fix: the owner merges, or starts a run that may.
            return [*earlier, event, _block(state, "gate_right", now=now, detail=reasons, recheck=True)]
        advice = ""
        if about == {"merge"}:
            advice = _RIGHT_ADVICE if state["repo"]["push"] else _SIMULATION_ADVICE
        elif codes == {gate.CI_NOT_REPORTED} and state["repo"]["push"]:
            advice = by_hand
        behind = codes & {gate.BASE_MOVED, gate.BEHIND, gate.CONFLICT}
        if behind and state["repo"]["push"] and not (state["workflow"] or {}).get("auto_update"):
            advice = " ".join(item for item in (advice, _BEHIND_ADVICE) if item)
        return [*earlier, event, _block(state, "gate_refused", now=now, detail=reasons, recheck=True, advice=advice)]

    @staticmethod
    def _answer_fits(
        state: dict[str, Any], answered: dict[str, Any] | None, stop: str, head: str | None, seen: str
    ) -> bool:
        """Whether the owner's last answer is about exactly what is seen now: the stop, the reviewed head, the facts."""
        if answered is None or (answered["stop"], answered["head"]) != (stop, head) or not 0 < answered["n"] <= len(state["answers"]):
            return False
        return squeeze(redact(seen)) in state["answers"][answered["n"] - 1]["observation"]

    def _only_silence(
        self, state: dict[str, Any], record: dict[str, Any], decision: gate.Decision, observed: gate.Observed
    ) -> str | None:
        """What the remote results say when their silence is all that stands against a merge, else ``None``.

        Silence is no result at all: what was reported is good or skipped, and
        every open item is a workflow that has not started. It is never offered to the owner
        beside a rule that requires a check, in a run started to require the
        checks of the target, or without agreed local checks that passed on
        this commit; code that no command checked is left to a remote result,
        so its silence can never be accepted (F06).
        """
        codes, results = {item.code for item in decision.refusals}, observed.results
        if results is None or codes not in ({gate.CI_NOT_REPORTED}, {gate.CI_PENDING}):
            return None
        if not all(ciwait.not_started(item) or item.state == "success" for item in results.items):
            return None  # something runs, failed, is missing or contradicts itself: that is no silence
        checked = record["verifications"][-1] if record["verifications"] else None
        if (
            not state["repo"]["push"] or observed.rules is None or observed.rules.required_checks
            or state["request"]["target_checks"] == "required" or not state["agreed_checks"]
            or awaits_remote(record) or checked is None or checked["status"] != verify.STATUS_PASS or checked["sha"] != decision.head
        ):
            return None
        return results.reason

    def _workflow_scope(
        self, hub: Any, automation: Any, *, head: str, branch: str, base: str | None = None, target: str | None = None,
        settled: str | None = None,
    ) -> triggers.Scope:
        """Which workflows can report for ``head``, by their files at the commit (``gvidanto.triggers``).

        GitHub's list of workflows does not have one that the change itself
        adds, and that one runs too: every workflow file in the tree of
        ``head`` counts, listed or not, unless GitHub lists it as switched
        off. The files are read from Git, never from the checkout. A file
        that cannot be read leaves its workflow possible.

        ``settled`` is a commit the target already had before this change
        (the base, unless another one is given). When the target is the
        default branch, GitHub lists every workflow it runs from there: one
        it does not list although the file was there already may be one it
        never runs (Actions switched off, a fork), so it is possible and not
        expected. When GitHub says that Actions are switched off, no workflow
        runs at all.
        """
        names, places = automation.workflows, automation.workflow_paths
        known = places if len(places) == len(names) else ("",) * len(names)
        found = list(zip(names, known))
        trees: dict[str, tuple[tuple[str, ...] | None, Callable[[str], str | None]]] = {}

        def tree(commit: str) -> tuple[tuple[str, ...] | None, Callable[[str], str | None]]:
            if commit not in trees:
                trees[commit] = self._workflow_files(commit)
            return trees[commit]

        added = tree(head)[0]
        if added is None:
            found.append((WORKFLOW_DIRECTORY, ""))  # what is there cannot be read, so something may run
        unlisted = [path for path in added or () if path not in (*known, *automation.disabled_paths)]
        found += [(path, path) for path in unlisted]
        if automation.actions_enabled is False:
            return triggers.Scope(excluded=tuple(name for name, _ in found))

        git = Git(str(self.project), runner=self.runner)
        tips: list[str | None] = []

        def default() -> str | None:
            """The tip of the default branch, fetched when this checkout does not have it; read at most once."""
            if not tips:
                tips.append(self._default_tip(hub, git, base if target is not None else head, target or branch))
            return tips[0]

        made = triggers.scope(found, lambda commit, path: tree(commit)[1](path), head=head, branch=branch, base=base,
                              target=target, default=default)
        before = settled if settled is not None else base
        if before is not None and unlisted and self._is_default(hub, target or branch):
            there = tree(before)[0] or ()
            old = {path for path in unlisted if path in there}
            unsure = tuple(sorted({path for path, _ in made.expected if path in old}))
            made = dataclasses.replace(
                made, expected=tuple(item for item in made.expected if item[0] not in old),
                possible=(*made.possible, *unsure),
            )
        return made

    @staticmethod
    def _is_default(hub: Any, branch: str) -> bool:
        try:
            return bool(hub.repo_facts().default_branch == branch)
        except GitHubError:
            return False

    def _default_tip(self, hub: Any, git: Git, known: str | None, known_branch: str) -> str | None:
        """The commit of the default branch, in this repository's object store; ``None`` when it cannot be had.

        ``known`` is the commit of ``known_branch`` the caller already works
        with: when that is the default branch, nothing else is read.
        """
        try:
            name = hub.repo_facts().default_branch
            if name == known_branch:
                return known
            tip = hub.branch_sha(name)
            if tip is None:
                return None
            if not git.read_raw(["cat-file", "-e", f"{tip}^{{commit}}"]).ok:
                with contextlib.suppress(GitError):  # a narrowed clone gets the commit and not the tracking ref
                    workspace.fetch_target(self.project, name, runner=self.runner)
            return tip if git.read_raw(["cat-file", "-e", f"{tip}^{{commit}}"]).ok else None
        except (GitHubError, GitError, ValueError):
            return None

    def _target_results(self, hub: Any, merge_sha: str, target: str, before: str | None) -> ciwait.Results:
        """The remote results of one commit of the target, read with the bounds of every wait for results.

        A workflow that a push to the target starts has to report; when the
        workflows cannot be read, they are assumed, as the merge gate assumes
        them.
        """
        workflows: Any
        try:
            workflows = self._workflow_scope(hub, hub.automation(), head=merge_sha, branch=target, settled=before)
        except GitHubError:
            workflows = True
        return ciwait.wait(hub, merge_sha, required=(), workflows=workflows, limit=self.wait_limit, sleep=self._awake)

    @staticmethod
    def _merge_method(state: dict[str, Any], phase_id: str, facts: Any, rules: Any) -> tuple[str | None, str]:
        """The merge method, or ``None`` with the reason why there is none (D-132).

        A method has to be allowed by the rules of the target branch, by the
        repository and by the owner. The owner's own choice is never replaced
        by another one: when it is not allowed, nothing is merged. The method
        a plan names is a preference and is passed over when it is not
        allowed. When GitHub did not report the settings of the repository (it
        leaves them out for callers who may not change them), a method the
        owner or the plan named is tried and GitHub's answer decides; without
        a named one nothing is guessed.
        """
        target = state["repo"]["target"]
        by_rules = MERGE_METHODS
        limits = []
        if rules is not None and rules.merge_methods is not None:
            by_rules = tuple(method for method in by_rules if method in rules.merge_methods)
            limits.append(f"the rules of {target} allow {', '.join(rules.merge_methods) or 'none'}")
        if rules is not None and rules.linear_history:
            by_rules = tuple(method for method in by_rules if method != "merge")
            limits.append(f"{target} requires a linear history, so merge (a merge commit) is never used")
        readable = facts.merge_settings_readable
        allowed = tuple(method for method in facts.allowed_merge_methods() if method in by_rules)
        limits.append(f"the repository allows {', '.join(facts.allowed_merge_methods()) or 'none'}" if readable else
                      "GitHub did not report the merge settings to this account")
        usable = allowed if readable else by_rules
        why = "; ".join(limits)
        chosen = state["request"]["merge_method"]
        if chosen is not None:
            if chosen in usable:
                return str(chosen), ""
            return None, f"the owner chose {chosen}, and it is not allowed: {why}"
        named = phase_plan(state, phase_id).get("merge_method")
        if named is not None and named in usable:
            return str(named), ""
        if not readable:
            return None, f"{why}, and neither the request nor the plan names a method that may be tried"
        found = next((method for method in MERGE_PREFERENCE if method in allowed), None)
        return found, "" if found is not None else f"nothing is allowed by both: {why}"

    def _back_to_gate(self, state: dict[str, Any], phase_id: str) -> None:
        """Nothing was merged: the merge gate decides again, on fresh facts, before any new attempt."""
        record = state["execution"]["phases"][phase_id]
        record["merge"] = None
        record["stage"] = "MERGE_CHECK"

    def _merge(self, state: dict[str, Any], pending: Pending, now: str) -> list[dict[str, Any]]:
        """Merge the pull request exactly once, at the head the gate allowed (R-GATE-5, D-057).

        The pull request is read first, every time: a merge that already
        happened, by this run or by somebody else, is recorded and never sent
        again. The intent is stored before the request, the run is read again
        right before it, and an answer that did not come is looked up, never
        answered by a second request.

        While an attempt of another command may still take effect, the run
        waits (:mod:`gvidanto.outbound`): not merged now does not say that it
        will not be.

        After the intent is stored, every condition is read once more
        (:meth:`_last_look`); a change found there is not sent and goes back
        to the gate.

        A request is sent only on a gate decision this engine made in the same
        step, with no save in between (``self._decided``). Every other way to
        be here (a stop, a pause, a limit, a process that died, any resume)
        reads the pull request, records a merge that did arrive, and sends the
        phase back to the gate, which reads every fact again.
        """
        phase_id = str(pending.phase_id)
        record = state["execution"]["phases"][phase_id]
        head, target, slug = record["merge"]["head"], state["repo"]["target"], state["repo"]["slug"]
        decided, self._decided = self._decided, None
        fresh = decided == (state["project_id"], phase_id, head, state["revision"])
        number = int(record["pr"])
        hub = self._hub(state)
        key = journal.key_for("merge", phase_id, head)
        entry = journal.find(state, key)
        sent_before = entry is not None and entry["status"] in (journal.INTENDED, journal.UNKNOWN, journal.DONE)
        unconfirmed = entry is not None and entry["status"] in (journal.INTENDED, journal.UNKNOWN)
        try:
            name = self._repo_name(state, hub)
            pull = hub.get_pull(number)
            out = None
            if unconfirmed and not pull.merged and pull.head_sha == head:
                out = self._still_out(state, key)
                pull = hub.get_pull(number)  # it may have arrived since the first look
        except GitHubError as error:
            if not unconfirmed:
                # No request of this run is on its way: nothing was sent, and the
                # decision is old by the time GitHub answers again.
                self._back_to_gate(state, phase_id)
            return [_block(state, "merge_unknown", now=now, detail=f"pull request #{number}: {error.message}",
                           recheck=True)]
        foreign = self._foreign(state, phase_id, pull, name)
        if foreign is not None:
            self._back_to_gate(state, phase_id)
            return [_block(state, "foreign_pr", now=now, detail=f"pull request #{number}: {foreign}", recheck=True)]
        if pull.merged:
            if pull.head_sha != head:
                return self._merged_outside(state, phase_id, pull, now)
            # The same rule as at the gate and after an error: a request of this run that was
            # never confirmed may arrive late, even after a new gate decision; the merge is then
            # the run's own, with that request's method (review round 4 of P3, F1).
            earlier = _unconfirmed_methods(entry) if entry is not None else []
            if entry is not None and entry["status"] != journal.DONE and (sent_before or earlier):
                journal.complete(state, key, result={"sha": pull.merge_commit_sha, "found": True}, now=now)
            if sent_before:
                method = entry["intent"]["method"] if entry is not None else None
            else:
                method = earlier[-1] if earlier else None
            return self._merged_found(state, phase_id, pull, now, external=not (sent_before or earlier),
                                      method=method)
        if out is not None and pull.head_sha == head:
            if pull.state == "open":
                return [self._in_flight(state, key, f"the merge of pull request #{number} at {_short(head)}", out, now)]
            # Closed, and somebody may open it again: the attempt stays open, and is asked about again then.
            self._back_to_gate(state, phase_id)
            return [{"event": "merge_not_sent", "phase": phase_id, "pr": number, "reason": (
                f"pull request #{number} is {pull.state}; an earlier request to merge it was not confirmed")}]
        if unconfirmed:
            # An earlier attempt was intended (and perhaps sent) but never confirmed:
            # a pause between the intent and the request, a lost answer, a process
            # that died. The pull request is not merged, so that attempt merged
            # nothing; it is closed as such. Its gate decision is old: base, CI,
            # rules, approvals and rights may have changed since, so nothing is
            # sent on it. The gate reads every fact again first (D-057).
            journal.fail(state, key, now=now, error=(
                f"not merged: pull request #{number} was {pull.state} and not merged at {_short(pull.head_sha)} "
                f"when it was read again; earlier: {entry['error'] or 'the request was not confirmed'}"
            ))
            # That request may still be on its way: GitHub can merge it later. Its method is kept,
            # so that such a merge is recognised as the run's own (review round 3 of P3, F7).
            entry["intent"] = {**entry["intent"],
                               "unconfirmed_methods": [*_unconfirmed_methods(entry), entry["intent"]["method"]]}
        if pull.state != "open" or pull.head_sha != head or unconfirmed or not fresh:
            # Closed, or moved since the gate looked, or the decision is old: the gate decides again and names it.
            self._back_to_gate(state, phase_id)
            if pull.state != "open" or pull.head_sha != head:
                why = f"pull request #{number} is {pull.state} at {_short(pull.head_sha)}, the gate allowed {_short(head)}"
            elif unconfirmed:
                why = (f"attempt {entry['attempts']} of the merge at {_short(head)} was not confirmed; the gate "
                       "decides again on fresh facts")
            else:
                why = (f"the gate's decision for {_short(head)} was not made in this step (a stop, a pause, a limit "
                       "or an interruption came after it); the gate decides again on fresh facts")
            return [{"event": "merge_not_sent", "phase": phase_id, "pr": number, "reason": why}]
        answer = rights.permit(state, "merge", repo=slug, branch=target, now=self.clock())
        if not answer.ok:
            self._back_to_gate(state, phase_id)
            return [_block(state, "merge_right", now=now, detail=answer.text, recheck=True)]
        try:
            facts = hub.repo_facts()
        except GitHubError as error:
            # Nothing was sent; by the time GitHub answers again the decision is old.
            self._back_to_gate(state, phase_id)
            return [_block(state, "merge_unknown", now=now, detail=f"merge methods: {error.message}", recheck=True)]
        rules, self._rules_read = self._rules_read, None
        method, why = self._merge_method(state, phase_id, facts, rules)
        if method is None:
            self._back_to_gate(state, phase_id)
            return [_block(state, "merge_method", now=now, detail=why, recheck=True)]
        intent: dict[str, Any] = {"pr": number, "sha": head, "method": method}
        if entry is not None and _unconfirmed_methods(entry):
            intent["unconfirmed_methods"] = _unconfirmed_methods(entry)
        spent = self._count_request(state, number, now)
        if spent is not None:
            self._back_to_gate(state, phase_id)
            return spent
        self._intend(state, key, "merge", phase_id, intent, self.clock())
        kinds, refused = self._last_look(state, phase_id, hub, name, method)
        if refused is not None:
            journal.fail(state, key, error=f"not sent: {refused}", now=self.clock())
            self._uncount_request(state)
            self._back_to_gate(state, phase_id)
            return [{"event": "merge_not_sent", "phase": phase_id, "pr": number, "reason": refused}]
        # Reading took a moment: the run, the lock and the rights once more, right before the request.
        self._before_send(state, key)
        ended = self._ended_right(state, kinds)
        if ended is not None:
            journal.fail(state, key, error=f"not sent: {ended}", now=self.clock())
            self._uncount_request(state)
            self._back_to_gate(state, phase_id)
            return [_block(state, "merge_right", now=now, detail=ended, recheck=True)]
        try:
            with self._request(state, key, f"the merge of pull request #{number} at {_short(head)}") as said:
                self._merge_sent = True
                try:
                    result = hub.merge_pull(number, sha=head, method=method)
                except GitHubError as error:
                    said(f"GitHub did not confirm it: {error.message}")
                    raise
                said(f"GitHub answered that it merged it as {_short(result.sha)}" if result.merged else
                     "GitHub answered that it did not merge it")
        except GitHubError as error:
            definite = error.status is not None and 400 <= error.status < 500
            if definite:
                journal.fail(state, key, error=f"{error.code}: {error.message}", now=now)
            else:
                journal.lose(state, key, error=f"{error.code}: {error.message}", now=self.clock())
            return self._after_merge_error(state, phase_id, key, error, now, definite=definite,
                                           advice=self._by_hand(facts, method, head))
        if not result.merged:
            journal.fail(state, key, error=f"not merged: {result.message}", now=now)
            self._back_to_gate(state, phase_id)
            return [_block(state, "merge_refused", now=now, detail=result.message or "GitHub did not merge",
                           recheck=True, advice=self._by_hand(facts, method, head))]
        journal.complete(state, key, result={"sha": result.sha, "method": method}, now=now)
        record["merge"].update(method=method, merge_sha=result.sha, merged_at=now, external=False)
        record["stage"] = "POST_MERGE"
        return [{"event": "merged", "phase": phase_id, "pr": number, "head_sha": head, "merge_sha": result.sha,
                 "method": method, "external": False}]

    def _last_look(
        self, state: dict[str, Any], phase_id: str, hub: Any, name: str, method: str
    ) -> tuple[tuple[str, ...], str | None]:
        """Read every condition of the merge once more, right before the request, without waiting (D-130).

        The whole gate decides again, with the results of the commit as they
        are now: a check that failed since, a base that moved, a rule, an
        approval or a right that is gone stops the request. Returned are the
        rights the merge needs, and why it is not sent (``None`` when it may
        be). GitHub itself compares the head with the one the request names;
        for the base it has no such field, so a push to the target between
        this look and the merge stays possible and is found by the check after
        the merge.
        """
        expected = self._expected(state, phase_id, name, self.clock())
        observed = gate.observe(hub, expected, scope=self._scope_of(state, phase_id, hub))
        decision = self._decide_now(state, phase_id, name, observed, hub)
        record = state["execution"]["phases"][phase_id]
        number = record["merge"]["accepted"]
        accepted = number is not None and self._answer_fits(
            state, {"stop": "checks_unreported", "n": number, "head": record["merge"]["head"]}, "checks_unreported",
            decision.head,
            self._only_silence(state, record, decision, observed) or "\0",
        )
        if decision.allowed:
            record["merge"]["accepted"] = None  # a result came meanwhile: the merge no longer rests on the answer
        if not decision.allowed and not accepted:
            reasons = "; ".join(f"{item.code}: {item.text}" for item in decision.refusals)
            return (), f"a fact changed since the gate decided; {reasons}"
        if decision.head != state["execution"]["phases"][phase_id]["merge"]["head"]:
            return (), f"the head is {_short(decision.head)}"
        again, why = self._merge_method(state, phase_id, observed.repo, observed.rules)
        if again != method:
            return (), f"the merge method {method} is not the one to use any more; {why or again}"
        kinds = ["merge"]
        if observed.automation.may_deploy or observed.repo.pages:
            kinds.append("deploy")
        started = self._unlisted(state, hub, observed.automation, head=str(decision.head), merging=True)
        if (
            (observed.automation.workflows or started) and observed.automation.actions_enabled is not False
            and observed.repo.private is not False
        ):
            kinds.append("paid")
        return tuple(kinds), None

    @staticmethod
    def _by_hand(facts: Any, method: str, head: str) -> str:
        """The advice after a refusal when GitHub hid the merge settings (review round 4 of P3, F2).

        The method was tried only because the owner or the plan named it; a
        refusal may mean that the repository does not allow it, which this
        account cannot read. Another resume would try the same method again.
        """
        if facts.merge_settings_readable:
            return ""
        return (f"GitHub did not report the merge settings to this account, so the method {method} was tried "
                f"because it was named. If the repository does not allow it, merge the pull request yourself at "
                f"the reviewed head {_short(head)}, then resume: the run takes over a merge at the reviewed head "
                "and checks the target.")

    def _after_merge_error(
        self, state: dict[str, Any], phase_id: str, key: str, error: GitHubError, now: str, *, definite: bool,
        advice: str = "",
    ) -> list[dict[str, Any]]:
        """Read the pull request and the target branch before anything else happens (R-GATE-5)."""
        record = state["execution"]["phases"][phase_id]
        head, number = record["merge"]["head"], int(record["pr"])
        hub = self._hub(state)
        what = f"{error.code}: {error.message}"
        target = state["repo"]["target"]
        try:
            pull = hub.get_pull(number)
            target_sha = hub.branch_sha(target)
        except GitHubError as again:
            if definite:
                # GitHub refused the request, so it merged nothing that is on its way; the
                # attempt is closed as failed, and only a new gate decision leads to another.
                self._back_to_gate(state, phase_id)
            return [_block(state, "merge_unknown", now=now, detail=f"{what}; then {again.message}", recheck=True)]
        # Both are read before anything else happens, and the target is named in the stop.
        where = f"; {target} is at {_short(target_sha)}" if target_sha else f"; {target} was not found"
        if pull.merged and pull.head_sha == head:
            entry = journal.find(state, key)
            if entry is not None and entry["status"] != journal.DONE:
                journal.complete(state, key, result={"sha": pull.merge_commit_sha, "found": True}, now=now)
            # Merged by the request whose answer was lost, or by somebody else at the same moment.
            # After a refusal, an earlier request of this run that was never confirmed may have
            # arrived late: the merge is then the run's own, with that request's method (F7).
            earlier = _unconfirmed_methods(entry) if entry is not None else []
            if not definite:
                return self._merged_found(state, phase_id, pull, now, external=False, method=entry["intent"]["method"])
            return self._merged_found(state, phase_id, pull, now, external=not earlier,
                                      method=earlier[-1] if earlier else None)
        if pull.merged:
            return self._merged_outside(state, phase_id, pull, now)
        if not definite:
            # Not merged, as far as GitHub shows now. The next attempt reads first again.
            return [_block(state, "merge_unknown", now=now, detail=what + where, recheck=True)]
        self._back_to_gate(state, phase_id)
        moved = "" if pull.head_sha == head else f"; the head moved to {_short(pull.head_sha)}"
        return [_block(state, "merge_refused", now=now, detail=what + moved + where, recheck=True, advice=advice)]

    def _post_merge(self, state: dict[str, Any], pending: Pending, now: str) -> list[dict[str, Any]]:
        """Confirm the merge on the target branch and run the agreed checks on it (R-GATE-6, D-058).

        The phase is done only after this passes; the next phase starts from
        the target branch fetched here.
        """
        phase_id = str(pending.phase_id)
        record = state["execution"]["phases"][phase_id]
        target, number = state["repo"]["target"], int(record["pr"])
        # An answer about missing results counts for this look alone, whatever it finds.
        answered, record["accepted"] = record["accepted"], None
        # A check after the merge that ran nothing, recorded while the phase stayed
        # here, was shown to the owner with the items of the plan (see below).
        shown = record["post_merge"] is not None and record["post_merge"]["status"] == verify.STATUS_ABSENT
        hub = self._hub(state)

        def unknown(detail: str, waited: dict[str, Any] | None) -> list[dict[str, Any]]:
            # What was not read is no result: a running wait is neither over nor started anew.
            # Past its deadline the wait is the owner's, also while GitHub does not answer.
            if waited is not None and seconds_between(waited["deadline"], now) >= 0:
                stopped = _outside_wait(state, record, waited["kind"], waited, now=now, detail=detail)
                if state["request"]["target_checks"] != "required":
                    record["waiting"] = waited  # the next look finds the wait over and asks the owner; none begins anew
                return [stopped]
            record["waiting"] = waited
            return [_block(state, "post_merge_unknown", now=now, detail=detail, recheck=True)]

        try:
            name = self._repo_name(state, hub)
            pull = hub.get_pull(number)
        except GitHubError as error:
            detail = f"pull request #{number}: {error.message}"
            asked = ciwait.asked_wait(error)
            if asked is not None and asked > 0:
                detail += f"; GitHub asks to wait {round(asked)} s before the next read"
            return unknown(detail, record["waiting"])
        foreign = self._foreign(state, phase_id, pull, name)
        if foreign is not None:
            return [_block(state, "foreign_pr", now=now, detail=f"pull request #{number}: {foreign}", recheck=True)]
        if not pull.merged:
            detail = f"pull request #{number} is {pull.state} and not merged"
            return [_block(state, "post_merge_failed", now=now, detail=detail, recheck=True)]
        if pull.head_sha != record["merge"]["head"]:
            detail = f"pull request #{number} was merged at {_short(pull.head_sha)}, reviewed {_short(record['merge']['head'])}"
            record["updates"]["foreign"] = {"sha": pull.head_sha, "merged": True, "why": "not the reviewed commit"}
            return [_block(state, "merged_unreviewed", now=now, detail=detail)]
        merge_sha = pull.merge_commit_sha
        if not workspace.is_commit_sha(merge_sha):
            return unknown(f"GitHub names no merge commit for pull request #{number}", record["waiting"])
        record["merge"]["merge_sha"] = merge_sha
        try:
            target_sha = workspace.fetch_target(self.project, target, runner=self.runner)
        except GitError as error:
            return unknown(error.message, record["waiting"])
        try:
            contained, completed = self._in_target(str(merge_sha), target_sha, target)
        except GitError as error:
            return unknown(f"the history of {target} could not be completed: {error.message}", record["waiting"])
        if not contained:
            detail = f"merge commit {_short(merge_sha)} is not in the history of {target} at {_short(target_sha)}"
            return [_block(state, "post_merge_failed", now=now, detail=detail, recheck=True)]
        # The remote checks of the target are those of the merge commit itself: results of the
        # pull request's head belong to another commit, and so do those of a later commit (P8-AC3).
        waited, record["waiting"] = record["waiting"], None
        with self._held(state):
            results = self._target_results(hub, merge_sha, target, record["base_sha"])
        required = state["request"]["target_checks"] == "required"
        where = f"merge commit {_short(merge_sha)} of pull request #{number}"
        if results.outcome in (ciwait.UNAVAILABLE, ciwait.ACCESS_DENIED):
            detail = f"the checks of {where} could not be read: {results.reason}"
            if results.retry_after is not None:
                detail += f"; GitHub asks to wait {round(results.retry_after)} s before the next read"
            return unknown(detail, waited)
        basis, known = "merge_commit", record["updates"]["target_failed"]
        if results.outcome == ciwait.FAILURE:
            later, seen = self._successor(hub, record, results, str(merge_sha), target_sha, target)
            record["updates"]["target_failed"] = sorted(set(results.names("failure"))) or ["(unnamed)"]
            detail = f"{where}: {results.reason}; {seen}"
            if later is not None and later.outcome == ciwait.PENDING:
                return [_outside_wait(state, record, "target_checks", waited, now=now, detail=detail)]
            if later is None:
                asked = (record["updates"]["foreign"] or {}).get("successor") and (
                    record["updates"]["foreign"]["sha"] == target_sha)
                code = "successor_unclear" if asked else "target_checks_failed"
                return [_block(state, code, now=now, detail=detail, recheck=True)]
            basis, results = "successor", later
        elif results.outcome == ciwait.SUCCESS and known:
            basis = "rerun"
        unread = results.outcome not in (ciwait.PENDING, ciwait.AMBIGUOUS, ciwait.SUCCESS)
        unshown = unread and self._left_to_remote(state, phase_id)
        unconfirmed = results.outcome in (ciwait.PENDING, ciwait.AMBIGUOUS) or unshown
        accepted = unconfirmed and not required and self._answer_fits(
            state, answered, "target_unconfirmed", record["merge"]["head"], results.reason
        )
        over = waited is not None and seconds_between(waited["deadline"], now) >= 0
        if unconfirmed and not required and not accepted and (
            over or unshown or results.outcome == ciwait.AMBIGUOUS
        ):
            # Waiting longer brings nothing: the owner sees the facts once and decides. The wait keeps its
            # deadline, so that a ``resume`` reads the results again and starts no new wait (D-129).
            record["waiting"] = waited
            ended = f"; the wait begun at {waited['since']} ended at {waited['deadline']}" if over else ""
            return [_block(state, "target_unconfirmed", now=now, detail=f"{where}: {results.reason}{ended}",
                           recheck=True)]
        if results.outcome == ciwait.AMBIGUOUS and not accepted:
            return [_block(state, "target_checks_unclear", now=now, detail=f"{where}: {results.reason}", recheck=True)]
        silent = results.outcome != ciwait.SUCCESS and results.outcome != ciwait.PENDING
        if (results.outcome == ciwait.PENDING and not accepted) or (silent and required):
            seen = f"no result was reported, and the owner asked for one ({results.reason})" if silent else results.reason
            return [_outside_wait(state, record, "target_checks", waited, now=now, detail=f"{where}: {seen}",
                                  advice=_REQUIRED_ADVICE if required else "")]
        remote = {"sha": merge_sha, "outcome": "not_confirmed" if accepted else results.outcome,
                  "reason": results.reason, "required": required}
        if basis != "merge_commit":
            # The check failed on the merge first: it was run again there, or a later commit repaired it (D-138).
            remote.update(basis=basis, verified_sha=target_sha if basis == "successor" else merge_sha,
                          failed_before=list(record["updates"]["target_failed"]))
        try:
            with self._held(state):
                verification, _ = self._phase_checks(state, phase_id, target_sha)
        except GitError as error:
            # The merge is made and confirmed: only the copy to check it in could not be made, and is made again.
            return unknown(f"{target} at {_short(target_sha)} could not be checked out: {error.message}", waited)
        full = verification.to_dict()
        full["phase_id"] = phase_id
        full["after_merge"] = {"pr": number, "merge_sha": merge_sha, "target": target, "target_checks": remote}
        path = self.store.write_verification(state["project_id"], phase_id, target_sha, full, held=self._fence(state))
        record["post_merge"] = {
            "status": verification.status,
            "target_sha": target_sha,
            "file": path.relative_to(self.store.project_dir(state["project_id"])).as_posix(),
            "at": now,
            "target_checks": remote["outcome"],
            "checks": [
                {key: check[key] for key in ("id", "title", "argv", "exit_code", "timed_out", "counts")}
                for check in verification.checks
            ],
            "reason": "; ".join(item for item in (
                "target checks not confirmed, accepted by the owner" if accepted else "", verification.reason or ""
            ) if item) or verification.reason,
        }
        events: list[dict[str, Any]] = [{
            "event": "post_merge_checked", "phase": phase_id, "merge_sha": merge_sha, "target_sha": target_sha,
            "status": verification.status, "target_checks": remote,
            **({"history_completed": completed} if completed else {}),
        }]
        if verification.status == verify.STATUS_FAIL:
            failed = [check["id"] for check in verification.checks if check["exit_code"] != 0]
            detail = f"{target} at {_short(target_sha)}: {_names(failed)} failed"
            events.append(_block(state, "post_merge_failed", now=now, detail=detail, recheck=True))
            return events
        items = [str(item) for item in phase_plan(state, phase_id).get("post_merge") or []]
        unchecked = items if verification.status == verify.STATUS_ABSENT else []
        if unchecked and not shown:
            # Nothing ran on the target, and the plan names what is to be checked
            # after the merge: the phase is not marked done silently. The owner is
            # shown the items once; their resume records the phase as done, with
            # the items listed as not checked by the module.
            detail = f"{target} at {_short(target_sha)}, items of the plan: " + "; ".join(unchecked)
            events.append(_block(state, "post_merge_unchecked", now=now, detail=detail, recheck=True))
            return events
        record["stage"] = "DONE"
        done: dict[str, Any] = {
            "event": "phase_done", "phase": phase_id, "merge_sha": merge_sha, "target_sha": target_sha,
        }
        if unchecked:
            done["unchecked"] = unchecked
        if accepted:
            done["target_checks"] = "not_confirmed"
        events.append(done)
        return events


__all__ = ["CHECKS_WAIT_SECONDS", "MERGE_PREFERENCE", "Merging", "REVIEW_WAIT_SECONDS"]

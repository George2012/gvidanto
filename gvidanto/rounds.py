"""Reviews, disputes, analyses and loop protection of a phase: the part of the engine that judges a change.

:class:`Rounds` is mixed into :class:`gvidanto.engine.Engine`. It takes the
reports of the Reviewer and of the experts, decides what a review round came
to when every pass of it is in, and what follows a failure: a fix, an
analysis or the owner. Who reviews and how often is decided by the pure
rules of :mod:`gvidanto.routing`, the counters live in :mod:`gvidanto.loop`.

Nothing here approves a change: a round passes only through its reports, and
every limit that is reached ends with the owner and an open pull request.
"""

from __future__ import annotations

import copy
from typing import Any

from gvidanto import expert, review, routing, risk, workspace
from gvidanto import loop as loops
from gvidanto.blocks import DATA_LABEL, _block, _data, _quoted, _short
from gvidanto.errors import GitError, ToolTimeout, ValidationError
from gvidanto.state import phase_plan
from gvidanto.submissions import _clean, _secret_places
from gvidanto.textutil import read_json


def _to_answer(record: dict[str, Any]) -> list[dict[str, Any]]:
    """The open findings the next fix must answer: those of the review, minus the ones an expert rejected.

    A finding an expert rejected stays open until a review drops it; the
    Implementer does not answer it again.
    """
    fix = record["pending_fix"] or {}
    if fix.get("source") != "review":
        return []
    wanted = fix.get("findings")
    return [item for item in record["open_findings"] if wanted is None or item["id"] in wanted]


def contest(record: dict[str, Any], item: dict[str, Any]) -> None:
    """Keep the evidence of an expert who rejected a finding for the next review; the finding stays open until then.

    Only the finding the expert was asked about: another one that reads
    alike is another fault until an expert looked at it.
    """
    record["disputes"]["contested"].append({
        key: copy.deepcopy(item[key])
        for key in ("finding", "fingerprint", "n", "round", "sha", "explanation", "evidence", "agent")
    })


def _twins(record: dict[str, Any], items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The findings of the other review of the round that name exactly what is disputed: file, line and expectation.

    The expert is asked about them as well and decides each by its name.
    Otherwise the Implementer would be told to fix what an expert rejected.
    """
    named = {item["id"] for item in items}
    found = []
    for finding in record["open_findings"] if routing.passes(record) > 1 else []:
        for item in items:
            other = item["finding"]
            if finding["id"] not in named and finding["id"].split("-")[0] != item["id"].split("-")[0] and all(
                finding[key] == other[key] for key in ("path", "line", "expected")
            ):
                named.add(finding["id"])
                found.append({"id": finding["id"], "fingerprint": review.finding_fingerprint(finding),
                              "note": f"(said about {item['id']}, which names the same) {item['note']}",
                              "finding": copy.deepcopy(finding)})
    return found


class Rounds:
    """What :class:`gvidanto.engine.Engine` does with reviews and failures (see the module text)."""

    #: The model the Manager named with the result this engine takes now, or ``None``.
    _reported_model: str | None = None

    def _used_model(self, state: dict[str, Any], role: str) -> dict[str, str | None]:
        """What is known about the model of the agent whose result is taken: named by the module, reported.

        The first is what the module asked for. Only the second says
        anything about what ran, and it is the Manager's word.
        """
        return {"named": state["recovery"]["last_models"].get(role), "reported": self._reported_model}

    def _begin_round(self, state: dict[str, Any], phase_id: str) -> list[dict[str, Any]]:
        """The next review round of the phase begins: how risky the change is, and how it is reviewed.

        Decided for every round anew, from the whole change between the base
        and the head as Git reports it. What Git cannot say makes the change
        sensitive.
        """
        record = state["execution"]["phases"][phase_id]
        record["round"] += 1
        record["review_run"] = self._ids()
        if routing.review_policy(state) is None:
            return []
        base, head = record["base_sha"], record["head_sha"]
        try:
            found = risk.of_change(
                workspace.raw_changes(self.project, base, head, runner=self.runner),
                # The whole of every changed file, so that the definitions a line stands in are seen.
                workspace.diff_text(self.project, base, head, runner=self.runner, context=workspace.WHOLE_FILES),
            )
        except (GitError, ToolTimeout):
            found = risk.unreadable()
        plan = record["routing"] = routing.plan_round(state, record, found)
        return [{
            "event": "review_routed", "phase": phase_id, "round": plan["round"], "head_sha": head, "risk": plan["risk"],
            "reasons": [item["code"] for item in plan["reasons"]], "passes": plan["passes"],
            "authors": [f"{item['model']}={item['basis']}" for item in plan["authors"]],
        }]

    def _on_review(self, state: dict[str, Any], pending: Any, obj: dict[str, Any], now: str) -> list[dict[str, Any]]:
        phase_id = str(pending.phase_id)
        record = state["execution"]["phases"][phase_id]
        phase = phase_plan(state, phase_id)
        routed = record["routing"] is not None
        report = review.validate_report(
            obj,
            phase_id=phase_id,
            pr=record["pr"],
            base_sha=record["base_sha"],
            head_sha=record["head_sha"],
            round=record["round"],
            criteria=phase["criteria"],
            review_pass=routing.next_pass(record) if routed else None,
        )
        # The report is about one commit. It counts only while the pull
        # request still points at that commit.
        pull = self._hub(state).get_pull(record["pr"])
        merged = pull.merged and pull.head_sha == record["head_sha"]
        if not merged and (pull.head_sha != record["head_sha"] or pull.state != "open" or pull.merged):
            # Nothing of the report is recorded. The run stops with the fact,
            # and ``resume`` looks again.
            detail = (
                f"pull request #{record['pr']} is {pull.state} at {_short(pull.head_sha)}, but the report "
                f"reviews {_short(record['head_sha'])}; a report for an old head is not recorded"
            )
            return [_block(state, "pr_head", now=now, detail=detail, recheck=True)]
        places = _secret_places(report, "report")
        if places:
            # The Implementer works from the words of a finding: they are not rewritten.
            raise ValidationError(
                "the review report holds what looks like a credential; a report is stored as it is written, "
                "so it was not recorded",
                problems=places,
            )
        entry = _clean(report)
        entry["review_run"] = record["review_run"]
        entry["at"] = now
        if state["policy"] is not None:
            entry["model"] = self._used_model(state, "reviewer")
        if routed:
            plan = record["routing"]
            entry["routing"] = {
                **{key: copy.deepcopy(plan[key]) for key in ("risk", "reasons", "passes", "authors")},
                "order": routing.reviewer_order(state, record),
            }
        record["reviews"].append(entry)
        verdict = report["verdict"]
        events = [
            {
                "event": "review_recorded",
                "phase": phase_id,
                "pr": record["pr"],
                "head_sha": record["head_sha"],
                "round": record["round"],
                "review_run": record["review_run"],
                "verdict": verdict,
            }
        ]
        found, given = entry, entry["findings"]
        if routed:
            entries = routing.round_reviews(record)
            events[0].update({"pass": report["pass"], "passes": record["routing"]["passes"],
                              "risk": record["routing"]["risk"]})
            if len(entries) < record["routing"]["passes"] and verdict != "BLOCKED":
                # The round has another pass: a second agent reviews the same commit, whatever this one found,
                # so that one fix gets the findings of both. Nothing is decided before.
                record["review_run"] = self._ids()
                return events
            found = review.combine(entries)
            mandatory = {item["id"] for item in phase["criteria"] if item["mandatory"]}
            found["criteria"] = [item for item in found["criteria"] if item["id"] in mandatory]
            verdict = found["verdict"]
            limits = routing.review_policy(state) or {}
            given = review.to_fix(found["findings"], with_minor=record["round"] <= limits["minor_rounds"])
        # The evidence an expert found against a finding was given to this
        # review; the report decides, and the evidence is not given again.
        # When the review keeps changes requested on the head an expert's
        # rejection was about, the rejection settled nothing: that is an
        # unsuccessful round (D-063, D-066).
        if merged and verdict != "PASS":
            # Somebody merged it while it was reviewed, and the review does not pass: no fix can follow in this
            # pull request, and the phase is not done (D-137).
            record["open_findings"] = given
            record["updates"].update(
                merged_by=pull.merged_by,
                foreign={"sha": pull.head_sha, "merged": True, "why": f"the review of it says {verdict}"},
            )
            detail = f"pull request #{record['pr']} was merged at {_short(pull.head_sha)}, and its review says {verdict}"
            return [*events, _block(state, "merged_unreviewed", now=now, detail=detail)]
        after_rejection = any(item["sha"] == record["head_sha"] for item in record["disputes"]["contested"])
        record["disputes"]["contested"] = []
        if verdict == "PASS":
            record["open_findings"] = []
            record["stage"] = "MERGE_CHECK"
        elif verdict == "CHANGES_REQUESTED":
            record["open_findings"] = given
            record["pending_fix"] = {
                "source": "review",
                "round": record["round"],
                "findings": [item["id"] for item in given],
            }
            record["fix_rounds"] += 1
            record["stage"] = "FIX"
            errors = review.errors_of(found)
            events += self._failed(state, phase_id, source="review", errors=errors, now=now, round=record["round"],
                                   after_rejection=after_rejection)
        else:
            # The Reviewer wrote these lines: the Manager reads them as data (review round 4 of P3, F4).
            events.append(_block(state, "review_blocked", now=now,
                                 detail="; ".join(_data(item) for item in found["unverified"])))
        return events

    # -- loop protection, disputes and analyses (R-WAIT-9, R-REVIEW-3) ---------------------

    def _failed(
        self,
        state: dict[str, Any],
        phase_id: str,
        *,
        source: str,
        errors: list[dict[str, str]],
        now: str,
        round: int | None = None,
        after_rejection: bool = False,
    ) -> list[dict[str, Any]]:
        """Record a failure of the phase and decide what follows: a fix, an analysis or the owner.

        ``record["pending_fix"]`` is already set for the next fix. Nothing
        here ever approves: every way out is another fix, an analysis by a
        fresh expert, or a stop that needs the owner.
        """
        record = state["execution"]["phases"][phase_id]
        loop = record["loop"]
        head = record["head_sha"]
        last = record["commits"][-1] if record["commits"] else None
        made_by_fix = last is not None and last["kind"] == "fix" and last["sha"] == head
        entry, assigned = loops.record_failure(
            loop,
            source=source,
            sha=head,
            errors=errors,
            fix=made_by_fix,
            same_error=state["loop_limits"]["same_error"],
            now=now,
            round=round,
            after_rejection=after_rejection,
            dispute_counts=routing.review_policy(state) is None,
        )
        events: list[dict[str, Any]] = [
            {
                "event": "failure_recorded",
                "phase": phase_id,
                "source": source,
                "sha": head,
                "counted": entry["counted"],
                "unsuccessful": loop["unsuccessful"],
                "fingerprints": [item["fingerprint"] for item in entry["errors"]],
            }
        ]
        if assigned is not None:
            record["pending_fix"]["method"] = assigned["method"]
            events.append(
                {
                    "event": "diagnostic_method_assigned",
                    "phase": phase_id,
                    "method": assigned["method"],
                    "fingerprint": assigned["fingerprint"],
                    "repetitions": assigned["count"],
                }
            )
        decision = loops.outcome(loop, state["loop_limits"]) if entry["counted"] else loops.OUTCOME_FIX
        if routing.rounds_used_up(state, record) and not (
            decision == loops.OUTCOME_ANALYZE and state["loop_limits"]["after_analysis"] == 0
        ):
            # Whatever failed, and also when the failure itself is not counted: no review is left that could
            # pass a further fix. Only an analysis the owner wants for themselves, with no fix after it, still comes.
            decision = loops.OUTCOME_STOP
        if decision == loops.OUTCOME_ANALYZE:
            number = len(loop["analyses"]) + len(record["updates"]["analyses"]) + 1
            loop["analysis"] = {"n": number, "agent": self._ids(), "sha": head, "at": now}
            record["stage"] = "ANALYZE"
            events.append(
                {"event": "analysis_requested", "phase": phase_id, "sha": head, "unsuccessful": loop["unsuccessful"]}
            )
        elif decision == loops.OUTCOME_STOP:
            events.append(self._loop_stop(state, phase_id, now))
        return events

    def _loop_stop(self, state: dict[str, Any], phase_id: str, now: str) -> dict[str, Any]:
        record = state["execution"]["phases"][phase_id]
        loop = record["loop"]
        last = loop["failures"][-1] if loop["failures"] else None
        # A label can repeat what the Reviewer wrote: it is shown as data (review round 3 of P3, F4).
        named = "; ".join(f"{_data(item['label'])} [{item['fingerprint']}]" for item in (last or {}).get("errors", []))
        owner = "the fix round the owner granted failed as well; " if loops.owner_failed(loop) else ""
        limit = routing.round_limit(state, record)
        rounds = "" if limit is None else f"{routing.completed_rounds(record)} of {limit} review rounds, "
        detail = (
            f"{phase_id}: {owner}{rounds}{loop['unsuccessful']} unsuccessful fix rounds, {len(loop['analyses'])} analysis "
            f"by an expert; last failure on {record['head_sha']}" + (f": {named}" if named else "")
        )
        advice = ""
        if loop["analyses"]:
            advice = f"The expert recommended {DATA_LABEL}: {_quoted(loop['analyses'][-1]['recommendation'])}"
        return _block(state, "loop", now=now, detail=detail, advice=advice)

    def _identities(self, record: dict[str, Any], phase_id: str) -> dict[str, list[str]]:
        """Who reviewed and who implemented this phase: never the expert of a dispute or an analysis."""
        reviewers = [entry["review_run"] for entry in record["reviews"]]
        if record["review_run"] is not None:
            reviewers.append(record["review_run"])
        implementers = [f"{phase_id}-implement-{index}" for index in range(len(record["commits"]) + 1)]
        open_dispute = record["disputes"]["pending"]
        if open_dispute is not None:
            implementers.append(open_dispute["implementer"])
        return {"Reviewer": reviewers, "Implementer": implementers}

    def _open_dispute(
        self,
        state: dict[str, Any],
        phase_id: str,
        result: dict[str, Any],
        disputed: list[dict[str, Any]],
        now: str,
    ) -> list[dict[str, Any]]:
        """The Implementer disputes findings: nothing is committed, a fresh expert decides.

        A finding is disputed once per phase, and a head once: a second
        dispute of the same finding (after an expert upheld it, or after the
        Reviewer kept it against an expert's evidence), or any second dispute
        on the same head, whatever the words of its findings, is not settled
        by another round: it goes to the owner (D-066).
        """
        record = state["execution"]["phases"][phase_id]
        owner = (record["pending_fix"] or {}).get("owner")
        if owner is not None:
            # The owner answered that the findings are fixed: a dispute is not another way around that.
            named = ", ".join(answer["id"] for answer in disputed)
            detail = f"{phase_id}: disputed again after the owner's answer {owner} to fix them: {named}"
            return [_block(state, "dispute_unsettled", now=now, detail=detail)]
        disputes = record["disputes"]
        findings = {item["id"]: item for item in record["open_findings"]}
        items = []
        for answer in disputed:
            finding = findings[answer["id"]]
            items.append(
                {
                    "id": answer["id"],
                    "fingerprint": review.finding_fingerprint(finding),
                    "note": answer["note"],
                    "finding": copy.deepcopy(finding),
                }
            )
        items += _twins(record, items)
        decided = {entry["fingerprint"]: entry for entry in disputes["results"]}
        again = [item for item in items if item["fingerprint"] in decided]
        if again:
            named = ", ".join(
                f"{item['id']} (earlier: {decided[item['fingerprint']]['outcome']} in dispute "
                f"{decided[item['fingerprint']]['n']})"
                for item in again
            )
            return [_block(state, "dispute_unsettled", now=now, detail=f"{phase_id}: disputed again: {named}")]
        head = record["head_sha"]
        earlier = [entry for entry in disputes["results"] if entry["sha"] == head]
        if earlier:
            # The Reviewer and the Implementer still disagree about this commit
            # after an expert decided: rewording a finding does not open a new round.
            decided = ", ".join(f"{entry['finding']} {entry['outcome']}" for entry in earlier)
            detail = (
                f"{phase_id}: a second dispute on the same head {head}: dispute {earlier[0]['n']} decided "
                f"{decided}; now disputed: {', '.join(item['id'] for item in items)}"
            )
            return [_block(state, "dispute_unsettled", now=now, detail=detail)]
        from gvidanto import engine  # the engine is made of this module

        disputes["count"] += 1
        disputes["pending"] = {
            "n": disputes["count"],
            "attempt": 1,
            "round": record["round"],
            "sha": record["head_sha"],
            "pr": record["pr"],
            "findings": items,
            "decided": [],
            "implementer": engine.action_key(state, engine.Pending("IMPLEMENT", phase_id, "")),
            "summary": result["summary"],
            "agent": self._ids(),
            "at": now,
        }
        record["stage"] = "DISPUTE"
        return [
            {
                "event": "dispute_opened",
                "phase": phase_id,
                "dispute": disputes["count"],
                "findings": [item["id"] for item in items],
                "sha": record["head_sha"],
            }
        ]

    def _recorded_outputs(self, state: dict[str, Any], phase_id: str, sha: str) -> dict[str, str]:
        """The output of every check the module ran on ``sha``, by check id: what an expert may quote."""
        record = state["execution"]["phases"][phase_id]
        for item in reversed(record["verifications"]):
            if item["sha"] != sha:
                continue
            try:
                stored = read_json(self.store.project_dir(state["project_id"]) / item["file"])
            except (OSError, ValueError):
                return {}
            checks = stored.get("checks", []) if isinstance(stored, dict) else []
            return {
                str(check.get("id")): f"{check.get('excerpt') or ''}\n{check.get('error') or ''}"
                for check in checks
                if isinstance(check, dict)
            }
        return {}

    def _on_dispute(self, state: dict[str, Any], pending: Any, obj: dict[str, Any], now: str) -> list[dict[str, Any]]:
        phase_id = str(pending.phase_id)
        record = state["execution"]["phases"][phase_id]
        disputes = record["disputes"]
        open_dispute = disputes["pending"]
        report = expert.validate_dispute(
            obj,
            binding={
                "project_id": state["project_id"],
                "phase_id": phase_id,
                "pr": open_dispute["pr"],
                "head_sha": open_dispute["sha"],
                "round": open_dispute["round"],
                "dispute": open_dispute["n"],
            },
            findings=[item["id"] for item in open_dispute["findings"]],
            agent=open_dispute["agent"],
            others=self._identities(record, phase_id),
            checks=self._recorded_outputs(state, phase_id, open_dispute["sha"]),
        )
        pull = self._hub(state).get_pull(open_dispute["pr"])
        if pull.head_sha != open_dispute["sha"] or pull.state != "open" or pull.merged:
            detail = (
                f"pull request #{open_dispute['pr']} is {pull.state} at {_short(pull.head_sha)}, but the dispute is "
                f"about {_short(open_dispute['sha'])}; a decision about an old head is not recorded"
            )
            return [_block(state, "pr_head", now=now, detail=detail, recheck=True)]
        places = _secret_places(report, "report")
        if places:
            raise ValidationError(
                "the expert's report holds what looks like a credential; it was not recorded", problems=places
            )
        by_id = {item["id"]: item for item in open_dispute["findings"]}
        events: list[dict[str, Any]] = []
        for result in report["results"]:
            entry = {
                "n": open_dispute["n"],
                "attempt": open_dispute["attempt"],
                "finding": result["finding"],
                "fingerprint": by_id[result["finding"]]["fingerprint"],
                "outcome": result["outcome"],
                "explanation": result["explanation"],
                "evidence": result["evidence"],
                "agent": report["agent"],
                "sha": open_dispute["sha"],
                "round": open_dispute["round"],
                "at": now,
            }
            disputes["results"].append(entry)
            events.append(
                {"event": "dispute_decided", "phase": phase_id, "dispute": open_dispute["n"],
                 "finding": result["finding"], "outcome": result["outcome"], "agent": report["agent"]}
            )
        # What this report decided is kept before anything else, also when the dispute ends here undecided
        # (review round 2 of P4, F1): an owner's ``fix`` then fixes no finding an expert rejected.
        open_dispute["decided"] += [item for item in disputes["results"][-len(report["results"]):]
                                    if item["outcome"] != "inconclusive"]
        inconclusive = [item for item in report["results"] if item["outcome"] == "inconclusive"]
        twice = [
            item["finding"]
            for item in inconclusive
            # Two reviews of one round may name the same fault: what counts are the experts, not the findings.
            if len({
                entry["agent"]
                for entry in disputes["results"]
                if entry["fingerprint"] == by_id[item["finding"]]["fingerprint"] and entry["outcome"] == "inconclusive"
            })
            >= 2
        ]
        if twice:
            detail = f"{phase_id}: two experts could not decide {', '.join(twice)} on {open_dispute['sha']}"
            events.append(_block(state, "dispute_unsettled", now=now, detail=detail))
            return events
        if inconclusive:
            # Another fresh expert looks at what the first one could not decide.
            open_dispute["findings"] = [by_id[item["finding"]] for item in inconclusive]
            open_dispute["attempt"] += 1
            open_dispute["agent"] = self._ids()
            events.append({"event": "dispute_retried", "phase": phase_id, "dispute": open_dispute["n"],
                           "attempt": open_dispute["attempt"]})
            return events
        upheld = [item for item in open_dispute["decided"] if item["outcome"] == "upheld"]
        rejected = [item for item in open_dispute["decided"] if item["outcome"] == "rejected"]
        for item in rejected:
            contest(record, item)
        disputes["pending"] = None
        rejected_ids = {item["finding"] for item in disputes["contested"]}
        rest = [item for item in record["open_findings"] if item["id"] not in rejected_ids]
        if not upheld and routing.review_policy(state) is not None and any(item.get("blocking") for item in rest):
            # Another finding has to be fixed in any case: a review of the same commit now would only name it
            # again and use up a round. The next review sees the fix and the expert's evidence together.
            record["pending_fix"]["findings"] = [item["id"] for item in rest]
            record["stage"] = "FIX"
            return events
        if not upheld:
            # Only an updated review of the same head may drop the findings:
            # the pull request is reviewed again, with the expert's evidence.
            record["pending_fix"] = None
            record["stage"] = "PR"
            events.append({"event": "review_requested_again", "phase": phase_id, "sha": record["head_sha"],
                           "contested": [item["finding"] for item in rejected]})
            return events
        fix = record["pending_fix"]
        fix["findings"] = [item["id"] for item in rest]
        fix["upheld"] = [item["finding"] for item in upheld]
        record["stage"] = "FIX"
        errors = [
            {"fingerprint": item["fingerprint"], "label": f"finding {item['finding']} upheld by an expert"}
            for item in upheld
        ]
        events += self._failed(state, phase_id, source="dispute", errors=errors, now=now, round=open_dispute["round"])
        return events

    def _on_analyze(self, state: dict[str, Any], pending: Any, obj: dict[str, Any], now: str) -> list[dict[str, Any]]:
        phase_id = str(pending.phase_id)
        record = state["execution"]["phases"][phase_id]
        loop = record["loop"]
        asked = loop["analysis"]
        report = expert.validate_analysis(
            obj,
            binding={
                "project_id": state["project_id"],
                "phase_id": phase_id,
                "head_sha": asked["sha"],
                "analysis": asked["n"],
            },
            agent=asked["agent"],
            others=self._identities(record, phase_id),
        )
        places = _secret_places(report, "report")
        if places:
            raise ValidationError(
                "the expert's analysis holds what looks like a credential; it was not recorded", problems=places
            )
        entry = dict(report)
        entry["at"] = now
        if record["updates"]["asked"] is not None:
            return self._on_update_analysis(state, phase_id, entry, now)
        loop["analyses"].append(entry)
        loop["analysis"] = None
        loop["since_analysis"] = 0
        record["pending_fix"]["analysis"] = asked["n"]
        record["stage"] = "FIX"
        events: list[dict[str, Any]] = [
            {"event": "analysis_recorded", "phase": phase_id, "analysis": asked["n"], "agent": report["agent"]}
        ]
        if loops.outcome(loop, state["loop_limits"]) == loops.OUTCOME_STOP:
            # No fix round is allowed after the analysis.
            events.append(self._loop_stop(state, phase_id, now))
        return events


__all__ = ["Rounds"]

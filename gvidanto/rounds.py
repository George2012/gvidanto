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

from gvidanto import defects, experiments, expert, review, routing, risk, workspace
from gvidanto import loop as loops
from gvidanto.blocks import BLOCKS, DATA_LABEL, _block, _data, _quoted, _short
from gvidanto.errors import GitError, ToolTimeout, ValidationError
from gvidanto.paths import is_inside
from gvidanto.state import is_granted, phase_plan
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
        for key in ("finding", "fingerprint", "n", "round", "sha", "explanation", "evidence", "agent", "claim")
        if key in item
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
                              "new_evidence": item.get("new_evidence"),
                              "finding": copy.deepcopy(finding)})
    return found


#: The stops of a review that another Reviewer may end once the owner resumes the run.
REVIEW_STOPS = ("review_blocked", "results_refused", "reviewer_unavailable")


def may_try(open_dispute: dict[str, Any]) -> list[str] | None:
    """The checks the expert that is asked now may build an experiment on; ``None`` for none. Once for each expert."""
    offer = open_dispute.get("offer") or {}
    return offer["checks"] if offer.get("checks") and not open_dispute.get("tried") else None


def _about(item: dict[str, Any]) -> dict[str, Any]:
    """What a decision is about, so that it is found again: the defect, the code and the evidence (F42)."""
    finding = item["finding"]
    return {
        "path": str(finding.get("path") or ""), "line": finding.get("line") or 0, "code": item["code"],
        "also": defects.fingerprints(finding)[1:],
        "evidence_keys": [defects.evidence_key(text) for text in (item["note"], item.get("new_evidence")) if text],
        "expected": str(finding.get("expected") or ""), "impact": str(finding.get("impact") or ""),
        "claim": defects.evidence_key(f"{finding.get('reproduce')}\n{finding.get('impact')}"),
    }


def _experts(item: dict[str, Any], results: list[dict[str, Any]], number: int) -> int:
    """How many experts judged this finding: in this dispute, and before in the same code."""
    found = [entry for entry in results if entry["n"] == number and entry["finding"] == item["id"]]
    if "code" in item:
        found += defects.decisions_on(item["finding"], item["code"], results)
    return len({entry["agent"] for entry in found})


def _settled(said: list[str], *, second: bool) -> str | None:
    """Why the outcomes of a dispute settle nothing yet, as a text with ``{names}``; ``None`` when they do.

    ``second``: the finding is grave, so one expert alone does not reject it.
    """
    firm = [item for item in said if item != "inconclusive"]
    if len(set(firm)) > 1:
        return "experts disagree about {names}"
    if said[-1] == "inconclusive":
        return ("two experts could not decide {names}" if len(said) > 1 and not firm else
                "one expert rejected {names} and another could not decide it, which is not enough for a grave finding"
                if firm else "the expert could not decide {names}")
    if second and firm[-1] == "rejected" and len(firm) < 2:
        return "only one expert rejected {names}, which is not enough for a grave finding"
    return None


#: What the owner can do when the Implementer does not make the fix they asked for: another ``fix`` ends the same way
#: when there is nothing to change, and a change of the plan does not settle the finding either.
_WAYS_OUT = (
    "The same answer may come back here when there is nothing to change. If the finding is wrong, or you want to settle "
    "it yourself, push a commit of your own to the phase branch (it may only make plain why the code is right), then "
    "resume: the next Reviewer has to answer this finding and may say, with evidence, that it does not hold any more. "
    "Or merge the pull request yourself, resume and accept it without a review. Or end the phase with stop-phase. "
    "A change of the plan does not end this stop."
)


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
            carried=[item["id"] for item in routing.carried(record, turn=routing.next_pass(record))] if routed else (),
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
        attempts = routing.technical(record)
        if attempts["asked"]:
            entry["attempt"] = attempts["asked"]  # the report of a Reviewer that replaced another one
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
        # What a review needed that could not judge goes with it, until one did.
        record["technical"] = attempts if verdict == "BLOCKED" else None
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
            found = review.combine(entries, routing.carried(record))
            mandatory = {item["id"] for item in phase["criteria"] if item["mandatory"]}
            found["criteria"] = [item for item in found["criteria"] if item["id"] in mandatory]
            verdict = found["verdict"]
            limits = routing.review_policy(state) or {}
            given = review.to_fix(found["findings"], with_minor=record["round"] <= limits["minor_rounds"])
        elif routing.carried(record):
            found = review.combine([entry], routing.carried(record))
            verdict, given = found["verdict"], found["findings"]
        said = {item["id"]: item for one in routing.round_reviews(record) for item in one.get("carried") or []}
        for item in given:
            if item["id"] in said:
                item["checked"] = {key: said[item["id"]][key] for key in ("holds", "evidence")}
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
        contested = [item for item in record["disputes"]["contested"] if item["sha"] == record["head_sha"]]
        after_rejection = bool(contested)
        if verdict != "BLOCKED":  # a review that could not judge weighed no evidence: the next one is given it
            record["disputes"]["contested"] = []
        if verdict == "PASS":
            record["open_findings"] = []
            record["stage"] = "MERGE_CHECK"
        elif verdict == "CHANGES_REQUESTED":
            record["open_findings"] = given
            # Said again word for word although an expert rejected it on this commit: nobody is asked to fix it
            # beside what else has to be fixed, and nobody but the owner settles it when nothing else is left.
            kept = [item["id"] for item in given if item.get("blocking") and routing.expert_policy(state) is not None
                    and defects.kept_without_evidence(item, contested)]
            alone = bool(kept) and not any(item.get("blocking") and item["id"] not in kept for item in given)
            record["pending_fix"] = {
                "source": "review",
                "round": record["round"],
                "findings": [item["id"] for item in given if alone or item["id"] not in kept],
            }
            record["fix_rounds"] += 1
            record["stage"] = "FIX"
            errors = review.errors_of(found)
            events += self._failed(state, phase_id, source="review", errors=errors, now=now, round=record["round"],
                                   after_rejection=after_rejection)
            if alone and record["stage"] == "FIX" and state["wait"] is None:
                detail = (f"{phase_id}: the review keeps {', '.join(kept)} without new evidence, and an expert rejected "
                          f"it on the same commit {record['head_sha']}")
                events.append(_block(state, "dispute_unsettled", now=now, detail=detail))
        else:
            # The Reviewer wrote these lines: the Manager reads them as data (review round 4 of P3, F4).
            needs = [f"needs {item['kind']}: {_data(item['what'])}" for item in entry.get("needs") or []]
            events.append(_block(state, "review_blocked", now=now, recheck=True,
                                 detail="; ".join([*needs, *(_data(item) for item in found["unverified"]), *(
                                     f"found and kept ({item['severity']}, blocking) {item['id']} at "
                                     f"{_quoted(item.get('path') or 'no file')}: {_data(item['impact'])}"
                                     for item in found["findings"] if item.get("blocking") is True)])))
        return events

    # -- a review that did not come about (F08) ----------------------------------------------

    def _replace_reviewer(
        self, state: dict[str, Any], phase_id: str, reason: str, *, failures: int, evidence: str | None = None
    ) -> dict[str, Any]:
        """Ask another Reviewer for the review that is due: the same round, a new agent, another model where possible.

        A report that could not judge the change is kept and no longer
        counted. Nothing here completes or begins a review round.
        """
        record = state["execution"]["phases"][phase_id]
        entries = routing.round_reviews(record)
        if entries and entries[-1]["verdict"] == "BLOCKED":
            entries[-1]["replaced"] = True
        attempts = routing.technical(record)
        used = state["recovery"]["last_models"].get("reviewer")
        if used is not None:
            attempts["avoid"] = [name for name in attempts["avoid"] if name != used] + [used]
        attempts.update(asked=attempts["asked"] + 1, failures=failures)
        if evidence is not None:
            attempts["evidence"] = evidence
        record["technical"] = attempts
        record["review_run"] = self._ids()
        return {"event": "reviewer_replaced", "phase": phase_id, "round": attempts["round"], "pass": attempts["pass"],
                "asked": attempts["asked"], "reason": reason}

    def _review_resumed(self, state: dict[str, Any], observation: str, evidence: str | None) -> list[dict[str, Any]]:
        """The owner resumes a review that was blocked, or whose results were refused: another Reviewer is asked."""
        current = state["execution"]["current"]
        record = state["execution"]["phases"].get(current) if current is not None else None
        if record is None or record["stage"] != "REVIEW":
            if record is not None and evidence is not None:
                # The plan changed after that review: the next one is given what the owner wrote.
                record["technical"] = {"round": record["round"] + 1, "pass": 1, "asked": 0, "failures": 0, "avoid": [],
                                       "evidence": evidence}
            return []
        for code in REVIEW_STOPS:
            if observation.startswith(BLOCKS[code].reason):
                return [self._replace_reviewer(state, str(current), code, failures=0, evidence=evidence)]
        return []

    def _review_overdue(self, state: dict[str, Any], now: str) -> list[dict[str, Any]]:
        """No report came in time: another Reviewer is asked twice, then the owner. The round is not used up."""
        waited = self.next_action(state)
        if waited.name != "REVIEW" or routing.review_policy(state) is None:
            return []
        phase_id = str(waited.phase_id)
        failures = routing.technical(state["execution"]["phases"][phase_id])["failures"] + 1
        if failures <= routing.TECHNICAL_RETRIES:
            return [self._replace_reviewer(state, phase_id, "no_result", failures=failures)]
        return [_block(state, "reviewer_unavailable", now=now, recheck=True,
                       detail=f"{phase_id}: {failures} Reviewers in a row returned no report in time")]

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
        if record["pending_fix"] is None:
            detail = (f"{phase_id}: {rounds}and the plan changed after the last one: no review round is left for "
                      f"{record['head_sha']}")
            advice = "Nothing failed. The answer fix allows one more review of the plan as it is now."
        elif loop["analyses"]:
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
            return [_block(state, "dispute_unsettled", now=now, detail=detail, advice=_WAYS_OUT)]
        disputes = record["disputes"]
        chosen = routing.expert_policy(state)
        findings = {item["id"]: item for item in record["open_findings"]}
        items = []
        for answer in disputed:
            finding = findings[answer["id"]]
            items.append(
                {
                    "id": answer["id"],
                    "fingerprint": review.finding_fingerprint(finding),
                    "note": answer["note"],
                    "new_evidence": answer.get("new_evidence"),
                    "finding": copy.deepcopy(finding),
                }
            )
        items += _twins(record, items)
        if chosen is not None:
            stop = self._decided_before(state, phase_id, items, chosen["max_per_dispute"], now)
            if stop is not None:
                return [stop]
        decided = {entry["fingerprint"]: entry for entry in disputes["results"]}
        again = [item for item in items if item["fingerprint"] in decided] if chosen is None else []
        if again:
            named = ", ".join(
                f"{item['id']} (earlier: {decided[item['fingerprint']]['outcome']} in dispute "
                f"{decided[item['fingerprint']]['n']})"
                for item in again
            )
            return [_block(state, "dispute_unsettled", now=now, detail=f"{phase_id}: disputed again: {named}")]
        head = record["head_sha"]
        earlier = [entry for entry in disputes["results"] if entry["sha"] == head] if chosen is None else []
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
            "offer": self._experiment_offer(state, phase_id, now),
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

    def _decided_before(
        self, state: dict[str, Any], phase_id: str, items: list[dict[str, Any]], most: int, now: str
    ) -> dict[str, Any] | None:
        """Stop a dispute about a defect an expert already decided on in this code; ``None`` when it may be asked.

        It is asked again only when the code changed or the Implementer names
        new evidence, and never of more experts than the run allows (F42).
        """
        record = state["execution"]["phases"][phase_id]
        head, results = record["head_sha"], record["disputes"]["results"]
        named, near = [], []
        for item in items:
            item["code"] = self._code_of(state, phase_id, item["finding"])
            earlier = defects.decisions_on(item["finding"], item["code"], results)
            earlier += [entry for entry in results if "path" not in entry and entry["sha"] == head
                        and entry not in earlier]  # decided by an earlier version, which bound a commit
            if not earlier or defects.may_reopen(earlier, item["new_evidence"], most):
                continue
            last = earlier[-1]
            text = f"{item['id']} (earlier: {last['outcome']} in dispute {last['n']})"
            (named if set(defects.fingerprints(item["finding"])) & {last["fingerprint"], *last.get("also", [])}
             else near).append(text)
        if named:
            detail = f"{phase_id}: disputed again: {', '.join(named + near)}, in the same code and without new evidence"
        elif near:
            detail = (f"{phase_id}: a second dispute on the same head {head}, about the same place and without new "
                      f"evidence: {', '.join(near)}")
        else:
            return None
        if any(item["new_evidence"] for item in items):
            detail += f" that may be asked about (at most {most} experts for one finding in the same code)"
        return _block(state, "dispute_unsettled", now=now, detail=detail)

    def _code_of(self, state: dict[str, Any], phase_id: str, finding: dict[str, Any]) -> dict[str, str | None]:
        """The code of the head a finding is about, read from the snapshot the review was given."""
        tree = self._ensure_snapshot(state, phase_id) / "tree"
        name = str(finding.get("path") or "").replace("\\", "/")
        data = None
        if name and is_inside(tree / name, tree) and (tree / name).is_file():
            data = (tree / name).read_bytes()
        return defects.code_of(data, finding.get("line") or 0)

    # -- experiments of an expert ------------------------------------------------------------

    def _experiment_offer(self, state: dict[str, Any], phase_id: str, now: str) -> dict[str, Any]:
        """The agreed checks the next expert may build an experiment on, or why there is none."""
        chosen = routing.expert_policy(state)
        checks = [check["id"] for check in phase_plan(state, phase_id)["checks"] if check["argv"] in state["agreed_checks"]]
        reason = None
        if chosen is None or not chosen["experiments"]:
            reason = "experiments are switched off for this run"
        elif not checks or not is_granted(state, "run_checks", now=now):
            reason = "the owner agreed to no check that could be run"
        elif not experiments.offered():
            reason = f"{experiments.UNPROVEN}: this machine has no {experiments.SANDBOX}"
        return {"checks": [] if reason else checks, "reason": reason}

    def _experiment(self, state: dict[str, Any], pending: Any, now: str) -> list[dict[str, Any]]:
        """Run what an expert asked for and hand the results to a fresh expert of the same dispute.

        The follow-up is no second opinion: the one before it decided
        nothing. What cannot be isolated is not run, and that is recorded.
        """
        phase_id = str(pending.phase_id)
        record = state["execution"]["phases"][phase_id]
        open_dispute = record["disputes"]["pending"]
        chosen = routing.expert_policy(state) or {}
        workdir = self.store.run_dir(state["project_id"]) / "experiment"
        planned = {check["id"]: check for check in phase_plan(state, phase_id)["checks"]
                   if check["argv"] in state["agreed_checks"]}
        refused = None
        if not chosen.get("experiments") or not is_granted(state, "run_checks", now=now):
            refused = "the right to run checks is not in force now"
        else:
            with self._held(state):
                refused = experiments.isolation_problem(workdir, runner=self.runner)
        events = []
        for asked in open_dispute.pop("requested"):
            check = planned.get(asked["check"])
            if refused is not None or check is None:
                found = {"status": experiments.REFUSED, "reason": refused or "the check is not agreed to any more",
                         "check": asked["check"], "files": [], "exit_code": None, "timed_out": False, "counts": None,
                         "excerpt": "", "at": now}
            else:
                with self._held(state):
                    found = experiments.run(self.project, open_dispute["sha"], check, asked["files"],
                                            minutes=chosen["experiment_minutes"], workdir=workdir,
                                            runner=self.runner, clock=self.clock)
            entry = {**found, "n": len(record["experiments"]) + 1, "dispute": open_dispute["n"],
                     "finding": asked["finding"], "purpose": asked["purpose"], "sha": open_dispute["sha"]}
            record["experiments"].append(entry)
            events.append({"event": "experiment_recorded", "phase": phase_id, "dispute": open_dispute["n"],
                           "experiment": entry["n"], "status": entry["status"], "exit_code": entry["exit_code"]})
        open_dispute["attempt"] += 1
        open_dispute["agent"] = self._ids()
        return events

    def _recorded_outputs(self, state: dict[str, Any], phase_id: str, sha: str) -> dict[str, str]:
        """The output of every check the module ran on ``sha``, by check id: what an expert may quote."""
        record = state["execution"]["phases"][phase_id]
        tried = {f"experiment-{item['n']}": item["excerpt"] for item in record["experiments"]
                 if item["sha"] == sha and item["status"] == experiments.RAN}
        for item in reversed(record["verifications"]):
            if item["sha"] != sha:
                continue
            try:
                stored = read_json(self.store.project_dir(state["project_id"]) / item["file"])
            except (OSError, ValueError):
                return tried
            checks = stored.get("checks", []) if isinstance(stored, dict) else []
            return tried | {
                str(check.get("id")): f"{check.get('excerpt') or ''}\n{check.get('error') or ''}"
                for check in checks
                if isinstance(check, dict)
            }
        return tried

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
            experiments_on=may_try(open_dispute),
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
        if report.get("experiments"):
            # Nothing is decided yet: the module runs what was asked for, and a fresh expert reads the result.
            open_dispute.update(requested=report["experiments"], tried=True)
            return [{"event": "experiment_requested", "phase": phase_id, "dispute": open_dispute["n"],
                     "count": len(report["experiments"]), "agent": report["agent"]}]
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
            if state["policy"] is not None:
                entry["model"] = self._used_model(state, "expert")
            if "code" in by_id[result["finding"]]:
                entry.update(_about(by_id[result["finding"]]))
            disputes["results"].append(entry)
            events.append(
                {"event": "dispute_decided", "phase": phase_id, "dispute": open_dispute["n"],
                 "finding": result["finding"], "outcome": result["outcome"], "agent": report["agent"]}
            )
        # What this report decided is kept before anything else, also when the dispute ends here undecided
        # (review round 2 of P4, F1): an owner's ``fix`` then fixes no finding an expert rejected.
        chosen = routing.expert_policy(state)
        most = chosen["max_per_dispute"] if chosen is not None else 2
        ask_again, unsettled = [], []
        for entry in disputes["results"][-len(report["results"]):]:
            item = by_id[entry["finding"]]
            said = [one["outcome"] for one in disputes["results"]
                    if one["n"] == open_dispute["n"] and one["fingerprint"] == entry["fingerprint"]
                    and one["finding"] == entry["finding"]]
            state_of = _settled(said, second=chosen is not None and defects.grave(item["finding"]))
            if state_of is None:
                open_dispute["decided"].append(entry)
            elif state_of.startswith("experts disagree") or _experts(item, disputes["results"], open_dispute["n"]) >= most:
                unsettled.append((entry["finding"], state_of))
            else:
                ask_again.append(item)
        if unsettled:
            texts = {why: [name for name, one in unsettled if one == why] for _, why in unsettled}
            detail = "; ".join(why.format(names=", ".join(names)) for why, names in texts.items())
            detail = f"{phase_id}: {detail} on {open_dispute['sha']}"
            events.append(_block(state, "dispute_unsettled", now=now, detail=detail))
            return events
        if ask_again:
            # Another fresh expert looks at what one alone could not settle, and is not told what the first said.
            open_dispute["findings"] = ask_again
            open_dispute["attempt"] += 1
            open_dispute["agent"] = self._ids()
            open_dispute.update(tried=False, offer=self._experiment_offer(state, phase_id, now))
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

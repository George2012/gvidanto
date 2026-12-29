"""How a plan comes about and how it changes: the part of the engine around the plan of a run.

:class:`PlanFlow` is mixed into :class:`gvidanto.engine.Engine`. It chooses
how a supplied plan is read (``plan.mode``), asks the owner about stages the
rules cannot decide, has a new plan checked by an independent Reviewer,
corrected twice and then settled by the Expert or the owner, and takes a
change of a plan with its reason, its impact and, where it needs one, the
owner's approval of exactly that change.
"""

from __future__ import annotations

import copy
import dataclasses
from typing import TYPE_CHECKING, Any

from gvidanto import agentio, intake, planchange, planreview, reading, routing
from gvidanto import plan as planning
from gvidanto import survey
from gvidanto.blocks import BLOCKS, _block, _quoted, block_for, is_stop
from gvidanto.errors import ActionMismatch, ApprovalNeeded, StaleRevision, StateError, ValidationError
from gvidanto.state import PLAN_MODES, STOP_CHOICES, open_questions, phase_plan
from gvidanto.submissions import _clean, _is_text, _secret_places
from gvidanto.textutil import quoted_names, redact, squeeze
from gvidanto.updating import passed_at

if TYPE_CHECKING:
    from gvidanto.engine import Pending

#: The identifiers of the questions the module asks itself. The Planner's are Q and a number.
STAGES_QUESTION = "M-stages"
#: The characters of a place or of its text that a question quotes.
PLACE_WIDTH = 160
#: The sections beside the phases that are asked about one by one.
SECTIONS_ASKED = 10
_CHANGE_KEYS = {"reason", "plan"}
_APPROVAL_KEYS = {"quote", "approves"}
#: How many review rounds past the limit a phase gets for changes of the plan nobody approved.
FREE_ROUNDS = 1


def read_plan(text: str, plan_text: str | None) -> tuple[intake.Detection, str]:
    """The stages of a start and the text they stand in: the plan file, else the request itself."""
    if plan_text is None:
        return intake.detect(text), text
    found = intake.detect(plan_text, from_plan_flag=True)
    if found.stages or found.alternative:
        return found, plan_text
    said = intake.detect(text)
    if not said.stages:
        return found, plan_text
    note = "the plan file marks no stage and the request does: the file is the specification of its stages"
    # What the file names keeps its rows; its lines have no order among the stages of the request.
    file = [{**item, "place": "file"} for item in found.unread]
    return dataclasses.replace(
        said, evidence=[note, *said.evidence], unread=intake.with_unread(said.unread, file),
        alternative_unread=intake.with_unread(said.alternative_unread, file) if said.alternative else []), text


def choose(found: intake.Detection, mode: str, *, explicit: bool) -> intake.Detection:
    """The input mode of a run under the plan mode of its settings (``auto``, ``fixed``, ``generated``)."""
    if mode == "generated" and found.recommended == "text":
        # Steps that most likely reproduce a defect are no input of a plan as stages; they stay in the request.
        return dataclasses.replace(found, ambiguous=[], alternative=[], alternative_unread=[])
    if mode == "generated" and found.mode == "PLAN":
        return dataclasses.replace(
            found, mode="GOAL", stages=_all_stages(found), ambiguous=[], alternative=[], peers=[],
            unread=found.alternative_unread if found.alternative else found.unread, alternative_unread=[],
            evidence=["plan mode generated: the supplied stages are the input of the plan, not its order",
                      *found.evidence],
        )
    if mode == "generated":
        return dataclasses.replace(found, stages=found.alternative, ambiguous=[], alternative=[],
                                   unread=found.alternative_unread, alternative_unread=[])
    if mode == "fixed" and explicit and not found.stages and not found.alternative:
        raise ValidationError(
            "the plan mode fixed keeps the stages of a supplied plan, and this request marks none; nothing was started",
            problems=["request.plan_mode: give a plan with stages, or leave the option out"],
        )
    return found


def _all_stages(found: intake.Detection) -> list[intake.Stage]:
    """Every stage and every section that may be one, in the order of the source."""
    stages = found.alternative or found.stages
    for peer in found.peers:
        stages = intake.with_stage(stages, peer.stage)
    return stages


def section_questions(state: dict[str, Any]) -> list[tuple[dict[str, Any], list[int]]]:
    """A question for each section that may be a phase, with the places of its sections in ``detection["peers"]``.

    Up to ``SECTIONS_ASKED`` sections are asked about one by one, more of them with one question.
    """
    peers = state["detection"].get("peers") or []
    groups = [[index] for index in range(len(peers))] if len(peers) <= SECTIONS_ASKED else [list(range(len(peers)))]
    found = []
    for number, group in enumerate(groups, start=1):
        shown = "; ".join(_shown_section(peers[index]) for index in group[:20])
        one = len(group) == 1
        names = quoted_names([peers[index]["stage"]["title"] or peers[index]["stage"]["label"] for index in group[20:]], 200)
        more = f"; and {names}" if len(group) > 20 else ""
        gap = one and peers[group[0]]["stage"]["label"].endswith("which is missing")
        found.append(({
            "id": f"M-section-{number}",
            "text": (f"The numbers of the phases in the supplied text have a gap: line {peers[group[0]]['line']}, "
                     f"{_quoted(peers[group[0]]['why'])}. Is there a phase?" if gap else f"A section of the supplied text stands beside its phases and is not marked as one ({shown}). Is it a "
                     "phase?" if one else f"{len(group)} sections of the supplied text stand beside its phases and are not "
                     f"marked as phases ({shown}{more}). Are they phases?"),
            "options": [
                {"id": "phase", "text": "Yes, a phase" if one else "Yes, each one is a phase",
                 "consequence": "It becomes a phase at its place in the text, with its criteria word for word."},
                {"id": "text", "text": "No, text",
                 "consequence": "No phase is made of it. The plan has to say what becomes of the criteria in it."},
            ],
            "recommended": "phase" if any(peers[index]["recommended"] == "phase" for index in group) else "text",
            "material": True,
            "reason": "the section is on the level of the phases, and " + (
                peers[group[0]]["why"] if one else "each has content of its own or stands where a number is missing"),
        }, group))
    return found


def _shown_section(peer: dict[str, Any]) -> str:
    stage = peer["stage"]
    said = stage["criteria"] or ([squeeze(stage["text"])] if stage.get("text") else [])
    text = f"; it says {quoted_names(said, 3, PLACE_WIDTH)}" if said else ""
    return f"line {peer['line']}: {quoted_names([stage['title'] or stage['label']])}{text}"


def _place_name(place: dict[str, Any]) -> str:
    """The label of a place with its title, as far as the title says more ("Phase 3: Launch")."""
    label, title = place["label"], place["title"]
    if not title or title == label:
        return label
    return title if label in title else f"{label}: {title}"


def stage_question(state: dict[str, Any]) -> dict[str, Any] | None:
    """The question about places that may be stages of their own; ``None`` when the text leaves no doubt."""
    places = state["detection"].get("ambiguous") or []
    if not places:
        return None
    shown = "; ".join(
        f"line {item['line']}: {quoted_names([_place_name(item)], width=PLACE_WIDTH)}"
        + ("" if item["title"] else " without a name")
        + (f" with {quoted_names(item['criteria'], 3)}" if item.get("criteria") else "") for item in places[:8])
    more = f"; and {quoted_names([_place_name(item) for item in places[8:]], 200)}" if len(places) > 8 else ""
    names = quoted_names([stage["id"] for stage in state["detection"]["alternative"]], 40)
    question = {
        "id": STAGES_QUESTION,
        "text": f"Some places of the supplied text may be phases of their own ({shown}{more}). Are they phases?",
        "options": [
            {"id": "phases", "text": "Yes, they are phases",
             "consequence": f"The plan has the phases {names}, in this order."},
            {"id": "text", "text": "No, they are text",
             "consequence": "They stay part of the text and no phase is made of them."},
        ],
        "recommended": state["detection"].get("recommended", "phases"), "material": True,
        "reason": "the text marks these places in another form than its phases, so the rules do not decide it",
    }
    return survey.new_questions([question], round=state["counters"]["survey_rounds"])[0]


def _call_text(found: dict[str, Any], names: list[str]) -> None:
    """Remember what the owner called text: the Planner makes no phase of it without asking them."""
    found["called_text"] = list(dict.fromkeys([*found.get("called_text", []), *(squeeze(name) for name in names if name)]))


def _ask_as_before(state: dict[str, Any]) -> None:
    """The questions of a run that was started before the whole reading was shown: about single places of its text."""
    question = stage_question(state)
    if question is not None and all(item["id"] != STAGES_QUESTION for item in state["questions"]):
        state["questions"].append(question)
        state["planning"]["asked"].append({"id": STAGES_QUESTION, "about": "stages"})
    asked = {item["id"] for item in state["questions"]}
    for question, group in section_questions(state):
        if question["id"] in asked:
            continue
        state["questions"] += survey.new_questions([question], round=state["counters"]["survey_rounds"])
        state["planning"]["asked"].append({"id": question["id"], "about": "section"})
        for index in group:
            state["detection"]["peers"][index]["question"] = question["id"]


def with_reading(found: intake.Detection, text: str, *, file: bool) -> dict[str, Any]:
    """What a start stores of a detection: also the source, whose reading the owner confirms unless it is exact.

    ``text`` is the source of the stages. A supplied plan is acted on when
    every line of it has a certain role (``exactplan``) or when the owner
    said that its reading is right; until then the reading is a proposal.
    """
    stored = found.to_dict()
    if found.mode != "PLAN" and not found.ambiguous:
        return stored
    for key in ("ambiguous", "alternative", "alternative_unread", "recommended", "peers"):
        stored.pop(key, None)
    if found.mode == "PLAN" and not found.ambiguous and not found.peers and reading.is_exact(text, found.stages):
        return {**stored, "reading": {"confirmed": "exact", "source": text, "file": file, "phase": [], "text": []}}
    # What a file of the specification names keeps its rows; its lines are none of this text.
    beside = [item for item in found.unread if "place" in item]
    return {**stored, "stages": [], "unread": [], "reading": {
        "confirmed": None, "source": text, "file": file, "phase": [], "text": [], "beside": beside,
        "supplied": found.mode == "PLAN", "advice": found.recommended}}


def _read(kept: dict[str, Any]) -> reading.Reading:
    """The reading as it is now: what is recognised, with every correction of the owner."""
    made = reading.read(kept["source"], file=kept["file"], proposed=not kept["supplied"])
    made.correct(kept["phase"], kept["text"], kept["source"])
    return made


def ask_stages(state: dict[str, Any], note: str = "", *, instead: dict[str, Any] | None = None) -> None:
    """Put the reading of the supplied text to the owner, whole, in the round of questions that is asked now.

    ``instead`` is a reading that was confirmed before and stays when the
    owner says so: the Planner proposed another one.
    """
    kept = state["detection"].get("reading")
    if kept is None:
        _ask_as_before(state)
    if kept is None or kept["confirmed"] is not None:
        return
    about = {item["id"] for item in state["planning"]["asked"] if item["about"] == "reading"}
    if any(item["id"] in about and item["status"] == "open" for item in state["questions"]):
        return
    made = _read(kept)
    kept["marked"] = sorted(made.marked)
    kept["stages"] = made.stages()
    kept["unread"] = intake.with_unread(made.entries(), kept["beside"])
    options = [{"id": "right", "text": "Yes, these are the phases",
                "consequence": "The plan has exactly these phases, in this order, with these criteria word for word. Everything "
                               "else that is listed stays text of the phase it stands in, or outside of them."}]
    if made.marked:
        options.append({"id": "split", "text": "The lines marked as maybe a phase are phases of their own",
                        "consequence": "Each of them becomes a phase at its place, with the criteria that stand in it, and the "
                                       "new reading is shown once more."})
    if not kept["supplied"]:
        options.append({"id": "text", "text": "No, the text has no phases", "consequence": "It is a goal; its phases are planned."})
    if instead is not None:
        kept["instead"] = instead
        options.append({"id": "keep", "text": "No, keep the phases as I confirmed them",
                        "consequence": "The reading confirmed before stays as it is."})
    recommended = "split" if made.marked else "right"
    if not kept["supplied"] and kept["advice"] == "text":
        recommended = "text"
    question = {
        "id": f"M-reading-{len(about) + 1}",
        "text": f"{made.show(note)}\nWhen a line above is a phase, or a phase above is only text, {reading.HELP}. When the plan itself "
                "has to change, close this run and start again with the changed plan.",
        "options": options, "recommended": recommended, "material": True,
        "reason": "not every line of the supplied text has one certain meaning, so only you can say that nothing was misread",
    }
    state["questions"] += survey.new_questions([question], round=state["counters"]["survey_rounds"])
    state["planning"]["asked"].append({"id": question["id"], "about": "reading"})


def propose_phases(state: dict[str, Any], lines: list[int]) -> None:
    """The Planner names lines of the source that were read as text and may be phases: the owner is shown that reading."""
    kept = state["detection"].get("reading")
    if state["mode"] != "PLAN" or kept is None or kept["confirmed"] is None:
        raise ValidationError("the plan is not valid", problems=[
            "plan.questions: phase_line is for a supplied plan whose reading the owner confirmed; ask without it"])
    before = copy.deepcopy(kept)
    state["detection"]["reading"] = kept = {"supplied": True, "advice": "phases", "beside": [], **kept, "confirmed": None}
    kept["phase"] = [*(line for line in kept["phase"] if line not in lines), *lines]
    kept["text"] = [line for line in kept["text"] if line not in lines]
    try:
        ask_stages(state, f"The Planner thinks that a phase begins at line {', '.join(map(str, lines))}; read so, the plan has the "
                          "phases below.", instead=before)
    except reading.Correction as error:
        raise ValidationError("the plan is not valid", problems=[f"plan.questions: phase_line: {error}"]) from error


def _version(state: dict[str, Any], *, now: str, reason: str, actor: str, approval: str | None = None,
             impact: list[dict[str, Any]] | None = None, rechecks: list[str] | None = None) -> None:
    """Keep what a version of the plan is and why it exists. Called after ``plan_version`` was raised."""
    state["planning"]["versions"].append({
        "version": state["plan_version"], "at": now, "reason": redact(squeeze(reason)), "actor": actor,
        "approval": approval, "digest": planchange.digest(state["plan"]),
        "impact": copy.deepcopy(impact or []), "rechecks": list(rechecks or []),
    })


def _open_findings(
    state: dict[str, Any], impact: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The blocking findings a change of the plan carries into the next review, and those that fall with a criterion.

    One falls only when every criterion it is about is removed by this
    change, which needs the owner and shows the finding in its impact.
    """
    current = state["execution"]["current"]
    record = state["execution"]["phases"].get(current) if current is not None else None
    if record is None:
        return [], []
    removed = {item["what"] for item in impact if item["code"] == "criterion_removed" and item["phase"] == current}
    found = routing.open_blocking(record, [item["id"] for item in phase_plan(state, str(current))["criteria"]])
    fall = [item for item in found if item["about"] and set(item["about"]) <= removed]
    return [item for item in found if item not in fall], fall


def _ends_stop(state: dict[str, Any], record: dict[str, Any], approved: bool, wait: dict[str, Any] | None) -> bool:
    """Whether a change of the plan of the phase that is under way ends ``wait``, the stop of the run or one behind it.

    A stop for the owner stays for their ``resume`` or their answer, while
    the phase still takes that answer: a conflict the change gave up, or a
    commit that is checked and reviewed again, leaves nothing to answer. A free
    change ends one that waits for a fact, and the missing command it adds
    itself. An approved change ends every one that ``resume`` would end, and
    the one of used-up review rounds, because it got a round of its own.
    """
    from gvidanto.engine import answerable  # the engine is built from this module

    if not is_stop(wait):
        return False
    block = block_for(wait["observation"])
    if any(block is BLOCKS[code] for code in STOP_CHOICES):
        if block is BLOCKS["loop"] and approved and record["pending_fix"] is None:
            return True
        return answerable({**state, "wait": wait}) is None
    if not state["counters"].get("recheck"):
        return False
    return approved or block.wake == "none" or block is BLOCKS["code_unchecked"]


class PlanFlow:
    """What :class:`gvidanto.engine.Engine` does with a plan (see the module text)."""

    # -- the plan of the Planner ---------------------------------------------------

    def _on_plan(self, state: dict[str, Any], pending: "Pending", obj: dict[str, Any], now: str) -> list[dict[str, Any]]:
        if open_questions(state) or (state["mode"] == "GOAL" and state["survey"] is None):
            raise ActionMismatch("a plan is not accepted before the survey and the owner's answers")
        result, questions = planning.validate_plan(obj, state=state)
        flow = state["planning"]
        if result is None:
            if planning.rounds_exhausted(state):
                return [_block(state, "not_converged", now=now)]
            state["counters"]["survey_rounds"] += 1
            number = state["counters"]["survey_rounds"]
            lines = [item["phase_line"] for item in questions if "phase_line" in item]
            questions = [item for item in questions if "phase_line" not in item]
            state["questions"].extend(_clean(survey.new_questions(questions, round=number)))
            if lines:
                propose_phases(state, lines)
            state["prep"] = "ASK"
            return [{"event": "questions_asked", "round": number, "questions": [item["id"] for item in questions]}]
        places = _secret_places(result, "plan")
        if places:
            # Masking would change what a criterion says. The plan is refused instead.
            raise ValidationError(
                "the plan holds what looks like a credential; a plan is stored as it is written, so it was "
                "not recorded",
                problems=places,
            )
        before = state["plan"]
        state["plan"] = result
        state["plan_version"] += 1
        if before is None:
            reason, impact = "the plan of the run", []
        else:
            reason = "correction of the gaps the plan check found: " + ", ".join(item["id"] for item in flow["gaps"])
            impact = planchange.compare(before, result, fixed=state["mode"] == "PLAN")
        _version(state, now=now, reason=reason, actor="planner", impact=impact)
        taken = planning.from_source(state, result)
        flow["gaps"] = []
        flow["stage"] = "review" if flow["review"] else None
        state["prep"] = "COVERAGE" if flow["review"] else "SHOW"
        return [
            {
                "event": "plan_recorded",
                "version": state["plan_version"],
                "phases": [phase["id"] for phase in result["phases"]],
                **({"from_source": taken} if taken else {}),
            }
        ]

    # -- the independent check of a plan ---------------------------------------------

    def _on_plan_review(
        self, state: dict[str, Any], pending: "Pending", obj: dict[str, Any], now: str
    ) -> list[dict[str, Any]]:
        found = _clean(planreview.validate_review(obj, state=state))
        flow = state["planning"]
        flow["reviews"].append({"version": state["plan_version"], "by": "reviewer", "at": now, **found, "results": []})
        event = {"event": "plan_reviewed", "version": state["plan_version"], "by": "reviewer",
                 "verdict": found["verdict"], "requirements": len(found["coverage"]),
                 "gaps": [item["id"] for item in found["gaps"]]}
        if found["verdict"] == "PASS":
            self._plan_accepted(state)
            return [event]
        flow["gaps"] = found["gaps"]
        if flow["corrections"] < planreview.MAX_CORRECTIONS:
            flow["corrections"] += 1
            flow["stage"] = None
            state["prep"] = "PLAN"
        else:
            flow["stage"] = "dispute"
        return [{**event, "correction": flow["corrections"], "next": "expert" if flow["stage"] else "planner"}]

    def _on_plan_dispute(
        self, state: dict[str, Any], pending: "Pending", obj: dict[str, Any], now: str
    ) -> list[dict[str, Any]]:
        results = _clean(planreview.validate_settlement(obj, state=state))
        flow = state["planning"]
        standing = {item["gap"] for item in results if item["outcome"] != "rejected"}
        flow["reviews"].append({"version": state["plan_version"], "by": "expert", "at": now, "coverage": [],
                                "verdict": "GAPS" if standing else "PASS", "gaps": copy.deepcopy(flow["gaps"]),
                                "results": results})
        event = {"event": "plan_reviewed", "version": state["plan_version"], "by": "expert",
                 "verdict": "GAPS" if standing else "PASS", "gaps": sorted(standing),
                 "outcomes": {item["gap"]: item["outcome"] for item in results}}
        if not standing:
            self._plan_accepted(state)
            return [event]
        flow["gaps"] = [item for item in flow["gaps"] if item["id"] in standing]
        said = {item["gap"]: item for item in results}
        number = sum(1 for item in flow["asked"] if item["about"] == "gaps") + 1
        identifier = f"M-gaps-{number}"
        listed = "; ".join(
            f"{item['id']}: {_quoted(item['requirement'])}, {_quoted(item['problem'])} "
            f"(the Expert: {said[item['id']]['outcome']})" for item in flow["gaps"]
        )
        state["questions"].extend(survey.new_questions([{
            "id": identifier,
            "text": f"The independent check says that the plan does not cover everything, also after "
                    f"{flow['corrections']} corrections: {listed}. What shall happen?",
            "options": [
                {"id": "correct", "text": "Correct the plan once more",
                 "consequence": "The Planner corrects these points and the plan is checked again."},
                {"id": "accept", "text": "Carry out the plan as it is",
                 "consequence": "These points are recorded as not covered by this run, on your decision."},
            ],
            "recommended": "correct", "material": True,
            "reason": "the Planner, the Reviewer and the Expert did not settle it",
        }], round=state["counters"]["survey_rounds"]))
        flow["asked"].append({"id": identifier, "about": "gaps"})
        flow["stage"] = None
        state["prep"] = "ASK"
        return [{**event, "asked": identifier}]

    @staticmethod
    def _plan_accepted(state: dict[str, Any]) -> None:
        state["planning"].update(stage=None, gaps=[], corrections=0)
        state["prep"] = "SHOW"

    def _module_answers(self, state: dict[str, Any], before: set[str], now: str) -> list[dict[str, Any]]:
        """Apply the owner's answers to the module's own questions about the plan."""
        events: list[dict[str, Any]] = []
        flow = state["planning"]
        about = {item["id"]: item["about"] for item in flow["asked"]}
        for question in state["questions"]:
            if question["id"] not in before or question["id"] not in about or question["status"] != "resolved":
                continue
            answer = question["answer"]
            if about[question["id"]] == "reading":
                events.append(self._reading_answered(state, question))
                continue
            choice = question["recommended"] if answer["delegated"] else answer["choice"]
            if choice is None:
                options = " or ".join(option["id"] for option in question["options"])
                raise ValidationError(
                    "the answers are not valid; nothing was recorded",
                    problems=[f"{question['id']}: this question is decided by its choice {options}"],
                )
            if about[question["id"]] == "stages":
                found = state["detection"]
                if choice != "phases" and not answer["delegated"]:
                    _call_text(found, [name for item in found["ambiguous"] for name in (item["title"], item["label"])])
                if choice == "phases":
                    found["stages"], found["mode"] = found["alternative"], "PLAN"
                    found["unread"] = found.get("alternative_unread") or []
                    state["mode"] = "PLAN"
                found["ambiguous"], found["alternative"], found["alternative_unread"] = [], [], []
                events.append({"event": "stages_decided", "choice": choice, "mode": state["mode"],
                               "stages": [stage["id"] for stage in found["stages"]]})
            elif about[question["id"]] == "section":
                found = state["detection"]
                mine = [item for item in found["peers"] if item.get("question") == question["id"]]
                found["peers"] = [item for item in found["peers"] if item not in mine]
                if choice != "phase" and not answer["delegated"]:
                    _call_text(found, [name for item in mine for name in (item["stage"]["title"], item["stage"]["label"])])
                for item in mine:
                    # Both readings of the other places take it: that question may still be open.
                    for stages, unread in (("stages", "unread"), ("alternative", "alternative_unread")):
                        if stages == "alternative" and not found.get("alternative"):
                            continue
                        if choice == "phase":
                            found[stages] = intake.with_stage(found[stages], copy.deepcopy(item["stage"]))
                            found[unread] = intake.with_unread(found.get(unread) or [], item.get("inside") or [])
                        else:
                            found[unread] = intake.with_unread(found.get(unread) or [], item["unread"])
                events.append({"event": "stages_decided", "choice": choice, "mode": state["mode"],
                               "stages": [stage["id"] for stage in found["stages"]]})
            elif choice == "accept":
                left = [f"{item['id']} (accepted by the owner as not covered): {item['requirement']}"
                        for item in flow["gaps"]]
                old = copy.deepcopy(state["plan"])
                state["plan"]["excluded"] = [*state["plan"]["excluded"], *left]
                state["plan_version"] += 1
                _version(state, now=now, reason="the owner accepted the plan with open points", actor="owner",
                         approval=answer["quote"],
                         impact=planchange.compare(old, state["plan"], fixed=state["mode"] == "PLAN"))
                self._plan_accepted(state)
                events.append({"event": "plan_gaps_accepted", "version": state["plan_version"], "count": len(left)})
            else:
                state["prep"] = "PLAN"
                events.append({"event": "plan_correction_ordered", "version": state["plan_version"]})
        return events

    def _reading_answered(self, state: dict[str, Any], question: dict[str, Any]) -> dict[str, Any]:
        """The owner's word about the reading of the supplied plan: it is right, or lines of it are something else.

        Nobody else confirms it: "leave it to the Manager" is no answer to
        what the owner's own plan says. An answer that changes the reading
        reads the source again and shows the result once more.
        """
        found, answer = state["detection"], question["answer"]
        kept, choice = found["reading"], answer["choice"]

        def refused(why: str) -> ValidationError:
            return ValidationError("the answers are not valid; nothing was recorded", problems=[f"{question['id']}: {why}"])

        if answer["delegated"]:
            raise refused("what your own plan says is not left to the Manager; say right, or name what was misread")
        if choice is not None and answer["text"] is not None:
            raise refused("give one of the options or the lines in words, not both")
        if choice == "right":
            found["stages"], found["unread"], found["mode"] = kept.pop("stages"), kept.pop("unread"), "PLAN"
            state["mode"] = "PLAN"
            for key in ("marked", "beside", "advice", "instead"):
                kept.pop(key, None)
            kept.update(confirmed="owner", supplied=kept["supplied"])
        elif choice == "keep":
            found["reading"] = kept["instead"]
        elif choice == "text":
            found["reading"] = {"confirmed": "text", "source": "", "file": kept["file"], "phase": [], "text": []}
            read = intake.detect(kept["source"], from_plan_flag=kept["file"])
            found["unread"] = intake.with_unread(read.unread, kept["beside"])
        else:
            try:
                phases, texts = (list(kept["marked"]), []) if choice == "split" else reading.parse(answer["text"] or "")
                now = {stage["line"] for stage in kept["stages"]}
                first = reading.read(kept["source"], file=kept["file"], proposed=not kept["supplied"])
                for line in (*phases, *texts):
                    first.row(line)
                    if line in phases and line in now:
                        raise reading.Correction(f"line {line} is the title of a phase already")
                own = {part.line for part in first.parts}
                kept["phase"] = [line for line in (*kept["phase"], *phases) if line not in texts and line not in own]
                kept["text"] = [*(line for line in kept["text"] if line not in phases), *texts]
                made = _read(kept)
            except reading.Correction as error:
                raise refused(str(error)) from error
            if not made.parts:
                raise refused("no phase would be left; close this run and start again with the work as a goal")
            ask_stages(state)
        return {"event": "stages_decided", "choice": choice or "lines", "mode": state["mode"],
                "stages": [stage["id"] for stage in found["stages"]]}

    # -- a change of the plan -------------------------------------------------------

    def plan_now(self) -> dict[str, Any]:
        """The plan as it is, for somebody who proposes a change of it. Reads only."""
        self._discover_store(read_only=True)
        active = self.store.read_only_index()["active"]
        state = self.store.read_only_load(active) if active is not None else None
        if state is None or state["plan"] is None:
            raise StateError("there is no plan of an active run to change")
        return {"ok": True, "revision": state["revision"], "version": state["plan_version"],
                "digest": planchange.digest(state["plan"]), "plan": copy.deepcopy(state["plan"])}

    def replan(self, revision: Any, payload: Any) -> Any:
        """Take a changed plan with its reason (F10).

        ``payload`` holds ``reason`` and the whole changed ``plan``. The
        module compares it with the plan of the run. A change of how the
        work is done is taken as it is. Anything else is refused with its
        impact and the identity of this change (the run, the revision, both
        plans and the impact); it is taken only when
        the payload repeats that identity (``approves``) with the owner's own
        words (``quote``), for the revision it was shown at. A phase that is
        merged, being merged or stopped never changes, and a phase with work
        is never removed. Nothing here grants a right.
        """
        if isinstance(payload, str):
            payload, _ = agentio.parse_result(payload)
        if not isinstance(payload, dict) or not _CHANGE_KEYS <= set(payload) <= _CHANGE_KEYS | _APPROVAL_KEYS or (
            not _is_text(payload["reason"])
        ):
            raise ValidationError(
                "the change of the plan is not valid; nothing was recorded",
                problems=["change: expected reason and plan, and for an approval quote and approves"],
            )
        if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
            raise ValidationError("the revision is a whole number from 0")
        state = self.store.load(self._active())
        self._refuse_strict(state)
        now = self.clock()
        self._lease_free(state, now)  # refused while another manager holds the run
        if state["pause_requested"] or state["limit"] is not None:
            raise StateError("the run is paused or limited; resume it first, then change the plan; nothing was recorded")
        if revision != state["revision"]:
            raise StaleRevision(
                f"the change was made for revision {revision}, but the run is at revision {state['revision']}; read "
                "the plan again",
                detail={"expected": revision, "stored": state["revision"]},
            )
        if state["plan"] is None or state["prep"] not in ("SHOW", "ORDER", "EXEC") or open_questions(state):
            raise StateError("a plan is changed only when it is ready or carried out, with no question open; "
                             "nothing was recorded")
        after, questions = planning.validate_plan(payload["plan"], state=state, keep_stages=False)
        if after is None or questions:
            raise ValidationError("a change of the plan asks no question; nothing was recorded",
                                  problems=["change.plan.questions: leave them out"])
        places = _secret_places({"plan": after, "reason": payload["reason"]}, "change")
        if places:
            raise ValidationError("the change holds what looks like a credential; nothing was recorded", problems=places)
        impact = planchange.compare(state["plan"], after, fixed=state["mode"] == "PLAN")
        if not impact:
            raise ValidationError("the plan is unchanged; nothing was recorded", problems=["change.plan: no difference"])
        self._refuse_closed(state, after, impact)
        impact += [
            {"code": "finding_dropped", "phase": state["execution"]["current"], "owner": True,
             "what": f"{', '.join(item['about'])}: {_quoted(item['finding']['expected'])}"}
            for item in _open_findings(state, impact)[1]
        ]
        identity = planchange.identity(state["project_id"], revision, state["plan"], after, impact)
        quote = payload.get("quote")
        for_owner = [item for item in impact if item["owner"]]
        if for_owner and (not _is_text(quote) or payload.get("approves") != identity):
            raise ApprovalNeeded(
                "this change of the plan needs the owner's approval; nothing was recorded. Show the owner every "
                "line, and hand the same change in again with their own words in quote and this identity in approves: "
                + identity,
                problems=planchange.lines(impact),
                detail={"approves": identity, "revision": state["revision"], "impact": impact},
            )
        new = copy.deepcopy(state)
        self._stored_lease = state["lease"]
        events = self._take_lease(new, now)
        events += self._apply_change(new, after, impact, payload["reason"], quote if for_owner else None, now)
        self._settle(new, now)
        events += self._hold_for_agent(new, now)
        self.store.save(new, expected_revision=new["revision"], events=events)
        return self._step({"replanned": new["plan_version"]})

    @staticmethod
    def _refuse_closed(state: dict[str, Any], after: dict[str, Any], impact: list[dict[str, Any]]) -> None:
        """What no approval changes: a phase that is over, and the existence of one that has work."""
        records = state["execution"]["phases"]
        new = {phase["id"]: phase for phase in after["phases"]}
        problems = []
        for phase_id, record in records.items():
            if record["stage"] in planchange.CLOSED_STAGES and new.get(phase_id) != phase_plan(state, phase_id):
                problems.append(f"phase {phase_id} is {record['stage']}: it does not change any more")
            elif phase_id not in new and record["stage"] != "READY":
                problems.append(f"phase {phase_id} has work of its own: it cannot be removed; stop it instead")
        current = state["execution"]["current"]
        record = records.get(current) if current is not None else None
        if record is not None and record["stage"] in ("DISPUTE", "ANALYZE") and any(
            item["phase"] in (None, current) and item["code"] not in ("phases_reordered", "order_changed")
            for item in impact
        ):
            problems.append(f"phase {current}: an expert is at work on it; hand the change in after the answer")
        if problems:
            raise ValidationError("the plan cannot be changed in this way; nothing was recorded", problems=problems)

    def _apply_change(
        self, state: dict[str, Any], after: dict[str, Any], impact: list[dict[str, Any]], reason: str,
        quote: str | None, now: str,
    ) -> list[dict[str, Any]]:
        flow, records, before = state["planning"], state["execution"]["phases"], copy.deepcopy(state)
        changed = {item["phase"] for item in impact if item["phase"] is not None}
        whole = any(item["code"] in ("goal", "assumptions") for item in impact)
        names = {phase["id"] for phase in after["phases"]}
        affected = planchange.dependents(after, names if whole else changed & names)
        open_now = [name for name in affected if records.get(name, {}).get("stage") not in planchange.CLOSED_STAGES]
        state["plan"] = after
        state["plan_version"] += 1
        approval = redact(quote.strip()) if quote is not None else None
        _version(state, now=now, reason=reason, actor="owner" if quote is not None else "manager", approval=approval,
                 impact=impact, rechecks=open_now)
        current = state["execution"]["current"]
        back = None
        record = records.get(current) if current is not None else None
        touched = record is not None and (whole or current in changed)
        limit = routing.round_limit(state, record) if touched else None
        used_up = limit is not None and routing.completed_rounds(record) >= limit
        granted = False
        if touched and record["reviews"]:
            # What was reviewed was measured against the plan before: no review of it counts, at whatever commit.
            free = record["voided"]["free"] if record["voided"] is not None else 0
            if used_up and quote is None and free < FREE_ROUNDS and passed_at(record, str(record["head_sha"])):
                granted, free = True, free + 1
            record["voided"] = {"round": record["round"], "findings": _open_findings(before, impact)[0], "free": free,
                                "found": record["round"]}
        if touched and record["head_sha"] is not None and (
            record["stage"] in ("VERIFY", "PR", "REVIEW", "MERGE_CHECK")
            or record["stage"] == "FIX" and (record["pending_fix"] or {}).get("source") == "conflict"
        ):
            self._void_update(state, str(current))
            back = "IMPLEMENT" if planchange.new_work(impact, str(current)) else "VERIFY"
            record["stage"], record["waiting"], record["merge"] = back, None, None
            record["technical"] = None  # attempts at a review of the plan before
            if used_up and (quote is not None or granted):
                record["review_limit"] = routing.completed_rounds(record) + 1  # the round this change needs
        if current is not None and current not in names:
            records.pop(current)
            state["execution"]["current"] = None
        if touched:
            updates = record["updates"]
            if _ends_stop(state, record, quote is not None, updates["held"]):
                updates["held"] = None
            if _ends_stop(state, record, quote is not None, state["wait"]):
                # What stood behind it was not answered by the change: it is the stop of the run again.
                state["wait"], updates["held"] = updates["held"], None
                state["counters"].pop("recheck", None)
        for key in ("held_from", "held_at", "paused_from"):
            state["counters"].pop(key, None)
        state["issued"] = None  # an agent at work read the plan before: its result is refused by the revision
        if state["prep"] == "EXEC":
            self._to_execution(state)
        else:
            state["prep"] = "SHOW"
        return [{
            "event": "plan_changed", "version": state["plan_version"], "by": flow["versions"][-1]["actor"],
            "codes": sorted({item["code"] for item in impact}), "rechecks": open_now, "phase": current,
            "stage": back, "approved": quote is not None,
            "findings_carried": len(record["voided"]["findings"]) if touched and record["voided"] is not None else 0,
        }]


__all__ = ["PLAN_MODES", "PlanFlow", "STAGES_QUESTION", "ask_stages", "choose", "read_plan", "stage_question", "with_reading"]

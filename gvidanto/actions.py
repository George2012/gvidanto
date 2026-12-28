"""The closed list of actions the control module can return.

An action tells the Manager what happens next and who does it. The Python
process never launches a subagent itself: for an ``agent`` action the
Manager starts the named role and submits the result back for validation.

Adding an action is a specification change (docs/SPEC.md, section 5).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from gvidanto.errors import ValidationError

ACTOR_MODULE = "module"
ACTOR_AGENT = "agent"
ACTOR_OWNER = "owner"
ACTOR_MANAGER = "manager"
ACTOR_NONE = "none"

ACTORS = (ACTOR_MODULE, ACTOR_AGENT, ACTOR_OWNER, ACTOR_MANAGER, ACTOR_NONE)

ROLE_PLANNER = "planner"
ROLE_IMPLEMENTER = "implementer"
ROLE_REVIEWER = "reviewer"
ROLE_EXPERT = "expert"

ROLES = (ROLE_PLANNER, ROLE_IMPLEMENTER, ROLE_REVIEWER, ROLE_EXPERT)

#: Fields of an action object. No other field is accepted.
ACTION_FIELDS = ("action", "reason", "phase_id", "expected_revision", "inputs")


@dataclass(frozen=True)
class ActionSpec:
    """Static description of one action."""

    name: str
    actor: str
    role: str | None
    summary: str

    def to_dict(self) -> dict[str, Any]:
        return {"action": self.name, "actor": self.actor, "role": self.role, "summary": self.summary}


def _spec(name: str, actor: str, summary: str, role: str | None = None) -> ActionSpec:
    return ActionSpec(name=name, actor=actor, role=role, summary=summary)


_SPECS = (
    _spec(
        "SURVEY",
        ACTOR_AGENT,
        "Read the task and the repository; return known facts, options, risks and "
        "clarification questions. No plan yet.",
        ROLE_PLANNER,
    ),
    _spec("ASK_OWNER", ACTOR_OWNER, "Show all open questions in one message and wait."),
    _spec(
        "PLAN",
        ACTOR_AGENT,
        "Build phases from the answers, or validate and complete a supplied plan.",
        ROLE_PLANNER,
    ),
    _spec(
        "PLAN_REVIEW",
        ACTOR_AGENT,
        "Check in a new context that the plan covers every requirement; return the map and the gaps.",
        ROLE_REVIEWER,
    ),
    _spec(
        "PLAN_DISPUTE",
        ACTOR_AGENT,
        "Settle the gaps of a plan that two corrections did not close; return evidence.",
        ROLE_EXPERT,
    ),
    _spec("SHOW_PLAN", ACTOR_MANAGER, "Show the compact plan and assumptions to the user."),
    _spec(
        "PREPARE_PHASE",
        ACTOR_MODULE,
        "Check approvals and dependencies, refresh the target branch, create or find "
        "the work tree and the single phase branch.",
    ),
    _spec(
        "IMPLEMENT",
        ACTOR_AGENT,
        "Implement the phase, or fix validated findings, inside the phase work tree.",
        ROLE_IMPLEMENTER,
    ),
    _spec(
        "VERIFY",
        ACTOR_MODULE,
        "Check the final commit in a clean work tree and run the agreed local checks.",
    ),
    _spec(
        "OPEN_PR",
        ACTOR_MODULE,
        "Push the phase branch and open or update the single ready pull request.",
    ),
    _spec(
        "REVIEW",
        ACTOR_AGENT,
        "Review the prepared snapshot for the current head and base.",
        ROLE_REVIEWER,
    ),
    _spec(
        "DISPUTE",
        ACTOR_AGENT,
        "Check a disputed finding with a minimal reproduction; return evidence.",
        ROLE_EXPERT,
    ),
    _spec(
        "EXPERIMENT",
        ACTOR_MODULE,
        "Run an agreed check with the test an expert proposed, in a proven isolated copy; hand the result back.",
    ),
    _spec(
        "ANALYZE",
        ACTOR_AGENT,
        "Analyse a phase that kept failing: a root-cause hypothesis, its evidence and a recommendation.",
        ROLE_EXPERT,
    ),
    _spec("MERGE_CHECK", ACTOR_MODULE, "Evaluate the merge gate on fresh GitHub data."),
    _spec(
        "WAIT",
        ACTOR_MODULE,
        "Bounded polling, or a saved continuation point for a long wait.",
    ),
    _spec(
        "MERGE",
        ACTOR_MODULE,
        "Record the intent, call the permitted merge method, reconcile the result.",
    ),
    _spec(
        "POST_MERGE",
        ACTOR_MODULE,
        "Verify the target branch, the permitted deployment and the agreed smoke checks.",
    ),
    _spec(
        "ESCALATE",
        ACTOR_OWNER,
        "A remaining blocker with evidence, a recommendation and one minimal question.",
    ),
    _spec(
        "REPORT",
        ACTOR_MANAGER,
        "Final table of phases, pull requests, SHAs, checks, open limits and documents.",
    ),
    _spec(
        "NONE",
        ACTOR_NONE,
        "Nothing to do: the run is done or paused, or another manager holds the lock.",
    ),
)

ACTIONS: Mapping[str, ActionSpec] = {spec.name: spec for spec in _SPECS}


def describe() -> list[dict[str, Any]]:
    """The action list in a JSON-friendly form, in specification order."""
    return [spec.to_dict() for spec in _SPECS]


def spec_for(name: str) -> ActionSpec:
    """Specification of ``name``; an unknown action is a validation error."""
    try:
        return ACTIONS[name]
    except KeyError:
        raise ValidationError(f"unknown action: {name!r}") from None


def make_action(
    action: str,
    reason: str,
    *,
    phase_id: str | None,
    expected_revision: int,
    inputs: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build and validate an action object."""
    obj = {
        "action": action,
        "reason": reason,
        "phase_id": phase_id,
        "expected_revision": expected_revision,
        "inputs": dict(inputs) if inputs is not None else {},
    }
    return validate_action(obj)


def validate_action(obj: Any) -> dict[str, Any]:
    """Strictly validate an action object and return it.

    The field set is exact: a missing or an extra field is an error, so a
    caller cannot smuggle an override into an action.
    """
    if not isinstance(obj, dict):
        raise ValidationError("an action must be a JSON object")
    missing = [name for name in ACTION_FIELDS if name not in obj]
    if missing:
        raise ValidationError("action is missing fields: " + ", ".join(missing))
    extra = sorted(str(key) for key in obj if key not in ACTION_FIELDS)
    if extra:
        raise ValidationError("action has unknown fields: " + ", ".join(extra))

    name = obj["action"]
    if not isinstance(name, str):
        raise ValidationError("action.action must be a string")
    spec_for(name)

    reason = obj["reason"]
    if not isinstance(reason, str) or not reason.strip():
        raise ValidationError("action.reason must be a non-empty string")

    phase_id = obj["phase_id"]
    if phase_id is not None and (not isinstance(phase_id, str) or not phase_id.strip()):
        raise ValidationError("action.phase_id must be null or a non-empty string")

    revision = obj["expected_revision"]
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 0:
        raise ValidationError("action.expected_revision must be a non-negative integer")

    inputs = obj["inputs"]
    if not isinstance(inputs, dict):
        raise ValidationError("action.inputs must be an object")
    for key in inputs:
        if not isinstance(key, str):
            raise ValidationError("action.inputs keys must be strings")
    return obj


def actor_of(action: Mapping[str, Any]) -> str:
    """Who performs a validated action."""
    return spec_for(action["action"]).actor


def role_of(action: Mapping[str, Any]) -> str | None:
    """Which role an ``agent`` action is for, else ``None``."""
    return spec_for(action["action"]).role

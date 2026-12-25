"""A read-only look at one pull request: what the merge gate would read, and nothing more.

``facts`` reads through the GitHub interface and changes nothing: no
write method of the interface is called. A read that fails becomes a line
in ``errors``, so one missing right does not hide the other facts.
"""

from __future__ import annotations

from typing import Any, Callable

from gvidanto import ciwait
from gvidanto.errors import GitHubError
from gvidanto.github import GitHub
from gvidanto.textutil import quoted_names


def facts(github: GitHub, number: int) -> dict[str, Any]:
    """Pull request ``number``, the rules of its base, the automation, its reviews and the results of its head."""
    errors: list[str] = []

    def read(name: str, call: Callable[[], Any]) -> Any:
        try:
            return call()
        except GitHubError as exc:
            errors.append(f"{name}: {exc.code}: {exc.message}")
            return None

    pull = read("pull", lambda: github.get_pull(number))
    repo = read("repo", github.repo_facts)
    rules = read("rules", lambda: github.branch_rules(pull.base_ref)) if pull is not None else None
    automation = read("automation", github.automation)
    reviews = read("reviews", lambda: github.list_reviews(number))
    results = None
    if pull is not None:
        results = ciwait.read_once(
            github,
            pull.head_sha,
            required=rules.required_checks if rules is not None else (),
            workflows=bool(automation.workflows) if automation is not None else True,
        )
    return {
        "repo": repo.to_dict() if repo is not None else None,
        # The title and the body are text anybody with access may write: left out, as in the gate's record.
        "pull": _without_text(pull.to_dict()) if pull is not None else None,
        "rules": rules.to_dict() if rules is not None else None,
        "automation": automation.to_dict() if automation is not None else None,
        "reviews": [item.to_dict() for item in reviews] if reviews is not None else None,
        "results": results.to_dict() if results is not None else None,
        "errors": errors,
    }


def _without_text(pull: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in pull.items() if key not in ("title", "body")}


def _branch(name: Any) -> str:
    """A branch name from GitHub, shown as a name: anybody who can push chooses it."""
    return quoted_names([name])


def render(found: dict[str, Any]) -> str:
    """The facts in a few lines for a person."""
    lines: list[str] = []
    repo, pull = found["repo"], found["pull"]
    if repo is not None:
        lines.append(f"Repository: {quoted_names([repo['full_name']])} (default branch {_branch(repo['default_branch'])})")
    if pull is not None:
        lines.append(
            f"Pull request #{pull['number']}: {pull['state']}{' (merged)' if pull['merged'] else ''}, "
            f"{_branch(pull['head_ref'])} {pull['head_sha'][:12]} into {_branch(pull['base_ref'])} "
            f"{pull['base_sha'][:12]}"
        )
        lines.append(f"Mergeable: {pull['mergeable']} ({pull['mergeable_state']})")
    rules = found["rules"]
    if rules is not None:
        required = quoted_names(item["context"] for item in rules["required_checks"]) or "none"
        lines.append(
            f"Rules of {_branch(rules['branch'])}: required checks {required}; approvals {rules['required_approvals']}; "
            f"unreadable {'; '.join(rules['unreadable']) or 'none'}; unknown {quoted_names(rules['unknown']) or 'none'}"
        )
    automation = found["automation"]
    if automation is not None:
        # A list GitHub refused to show is "not readable", never "none": what cannot be read may exist (D-092).
        unread = set(automation.get("unreadable") or ())
        environments = quoted_names(automation["environments"]) or "none"
        deployments = "yes" if automation.get("deployments") else "none"
        lines.append(
            f"Automation: workflows {quoted_names(automation['workflows']) or 'none'}; "
            f"environments {'not readable' if 'environments' in unread else environments}; "
            f"recorded deployments {'not readable' if 'deployments' in unread else deployments}"
        )
    if repo is not None and repo.get("pages"):
        # Read with the repository, so it is shown also when the other signs could not be read.
        lines.append("GitHub Pages is enabled: a push or a merge may publish a site")
    if found["reviews"] is not None:
        lines.append(f"Reviews on GitHub: {len(found['reviews'])}")
    results = found["results"]
    if results is not None:
        lines.append(f"Remote results of the head: {results['outcome']}")
    lines += [f"Not read: {item}" for item in found["errors"]]
    lines.append("Nothing was changed: this command only reads.")
    return "\n".join(lines)

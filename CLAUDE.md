# Gvidanto

A Claude Code plugin. The repository root is the plugin root.

## Map

| Path | What it is |
| --- | --- |
| `.claude-plugin/plugin.json` | Plugin manifest. Its version equals `gvidanto.__version__`. |
| `skills/<name>/SKILL.md` | User commands, invoked as `/gvidanto:<name>`. |
| `agents/<name>.md` | Role definitions, launched as `gvidanto:<name>`. |
| `gvidanto/` | Control module: Python 3.11+, standard library only. |
| `scripts/gvidanto.py` | Launcher. Skills call it through `${CLAUDE_PLUGIN_ROOT}`. |
| `tests/` | `unittest` suite. `_support.py` holds the fakes. |
| `docs/SPEC.md` | Requirements with IDs (`R-…`). Read before changing behaviour. |
| `docs/PLAN.md` | Phases P0–P4 and acceptance criteria (`P<n>-AC<m>`). |
| `docs/STATUS.md` | What is implemented and verified. |
| `docs/DECISIONS.md` | Decisions and their reasons. |
| `docs/CAPABILITIES.md` | Verified capabilities, Local and Cloud. |

## Checks

Run all of them from the repository root before opening or updating a pull
request, and quote the real output in the pull request.

```
python -m unittest discover -s tests
claude plugin validate .
python scripts/gvidanto.py doctor --allow-self
```

`claude plugin validate .` passes with one expected warning: this file sits at
the plugin root and is not loaded as plugin context, which is intended.

Run the suite on every installed Python from 3.11 up (for example
`py -3.12 -m unittest discover -s tests`). Never report a test that was not
run as passed. The suite needs Git on `PATH` and nothing else: no network, no
GitHub CLI, no account.

## Rules of this repository

- Standard library only. A dependency needs an entry in `docs/DECISIONS.md`.
- External programs are started through `gvidanto/proc.py` with an argument
  vector. No shell, no command built from strings. Programs are found through
  absolute `PATH` entries only, never in the current directory.
- Git is read through `gvidanto/gitio.py`. Its read-only list names every
  allowed option; a new read needs a new entry and a test, not a wider rule.
- GitHub is reached only through REST with `gh api`: explicit method, host and
  repository, explicit pagination, checked status and structure. No GraphQL,
  `gh pr` or `gh issue`. Paths are built with `RepoRef.api()`, which refuses
  dot segments.
- No top-level `bin/` directory: claude.ai refuses such a plugin.
- The module finds its own files relative to itself and receives the user's
  project as a separate, validated path.
- Code, identifiers, commit messages and pull requests are in English.
- One phase, one branch, one pull request. Fixes go into the same pull request.
  Every review round uses a new context. A new head needs a new review.
- No workflow files, tags, releases or license file are added.
- Nothing private goes into the repository: no tokens, local paths, personal
  addresses or material from other projects. Examples are synthetic.
- The action list in `gvidanto/actions.py` and the table in `docs/SPEC.md`
  section 5 change together; a test compares them.

## Continuing in a new session

Follow "Continuing in a new session" at the end of `docs/PLAN.md`. Progress
notes live on the branch `claude/gvidanto-state/build`. GitHub is the source
of truth for branches, pull requests and merges.

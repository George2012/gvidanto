# Gvidanto

A Claude Code plugin for phased development, independent code review, and pull
request management.

You give one task to one Manager session. The Manager clarifies the
requirements, splits the work into phases, and takes each phase through
implementation, verification, a pull request, an independent review in a fresh
context, fixes in the same pull request, a guarded merge and a post-merge
check. You do not relay messages between agents.

> **Status: in development.** The plugin is being built in five phases. What
> works today is listed in [docs/STATUS.md](docs/STATUS.md). Until the last
> phase is merged, treat everything else in the specification as a target.

## What works today

- `/gvidanto:doctor` — read-only diagnostics of the environment and the
  repository. It sends only `GET` requests, runs only read-only Git commands
  and reports each capability as `PASS`, `FAIL`, `NOT_RUN` or `UNSUPPORTED`.
  A right that was not exercised is reported as unverified, never as granted.

## Requirements

- Claude Code with plugin support
- Python 3.11 or newer (standard library only)
- Git
- GitHub CLI (`gh`), signed in for the host of your repository

No API key, no third-party AI service, no server and no CI workflow is needed.

## Try it from a clone

```
git clone https://github.com/George2012/gvidanto.git
claude --plugin-dir ./gvidanto
```

Then, inside a repository of yours:

```
/gvidanto:doctor
```

The control module can also be started directly, from any directory:

```
python "<path to the clone>/scripts/gvidanto.py" doctor --repo "<path to your project>"
python "<path to the clone>/scripts/gvidanto.py" actions
```

## Checks

Run from the repository root:

```
python -m unittest discover -s tests
claude plugin validate .
```

## Documents

| Document | Content |
| --- | --- |
| [docs/SPEC.md](docs/SPEC.md) | What the plugin must do, with requirement IDs |
| [docs/PLAN.md](docs/PLAN.md) | The five development phases and their acceptance criteria |
| [docs/STATUS.md](docs/STATUS.md) | What is implemented and verified now |
| [docs/DECISIONS.md](docs/DECISIONS.md) | Technical decisions and their reasons |
| [docs/CAPABILITIES.md](docs/CAPABILITIES.md) | What was verified in local and cloud sessions |
| [CLAUDE.md](CLAUDE.md) | Navigation and check commands for working on this repository |

This repository has no license file.

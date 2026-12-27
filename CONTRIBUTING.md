# Contributing to Gvidanto

Thank you for your interest. Gvidanto is free, open-source software under the
MIT licence, and bug reports, ideas and pull requests are welcome.

## Reporting a problem

Open an issue in the
[issue tracker](https://github.com/George2012/gvidanto/issues) with the output
of `/gvidanto:version`, your operating system, the step you tried, what you
expected and what happened. `/gvidanto:report --share` prints a summary of a
run made of counts and codes, with the version and the kind of system, and
without names, paths or texts. The tracker is public: use a small fictional
example, and sanitize any other output you include (see "Keep private things
private"). A vulnerability is reported as [SECURITY.md](SECURITY.md) says,
not in a public issue.

## Before you open a pull request

Run the checks from the repository root and report their real results in the
pull request: the command, the versions, the counts and the statuses,
sanitized. Do not report a check that was not run as passed.

```
python -m unittest discover -s tests
claude plugin validate .
python scripts/gvidanto.py doctor --allow-self
python scripts/gvidanto.py demo
```

The suite and the demo need Git 2.32 or newer and Python 3.11 or newer and
nothing else: no network, no GitHub CLI, no account. The suite takes a while
(several minutes on Linux, half an hour and more on Windows). Run
`claude plugin validate .` with `CLAUDE_CONFIG_DIR` set to a temporary
directory, so that your own configuration is not touched; it passes without a
warning. The doctor needs the GitHub CLI installed (without it `env.gh` is
blocking, with `--offline` too) and reads this repository on GitHub when the
CLI is signed in; without a sign-in add `--offline`, otherwise it reports
`github.repo` as blocking. Before a release candidate the maintainer also
runs `claude plugin validate . --profile directory --strict` and the offline
acceptance.
[.claude/CLAUDE.md](.claude/CLAUDE.md) maps the repository, explains the
checks and lists the rules of the code: the standard library only, no shell,
one pull request per change, a public text for every change of behaviour,
and the others.

## Commit identity

The repository and its history are public, so a commit must not carry a
personal email address.

- Commit with the noreply address of your own GitHub account
  (`<ID>+<login>@users.noreply.github.com`; GitHub: Settings, Emails), set
  with `git config --local`.
- Before every push, read the author and the committer of every commit the
  push would add, not only of the last one:

  ```
  git fetch origin
  git log HEAD --not --remotes=origin --format="%h %an <%ae> | %cn <%ce>"
  ```

- A commit that was pushed stays reachable on GitHub after its branch is
  rewritten, so check first and push second.

[.claude/CLAUDE.md](.claude/CLAUDE.md#commit-identity-and-privacy) has the full procedure.

## Keep private things private

Do not put credentials, tokens, personal addresses, local paths, account
identifiers other than your GitHub login and its noreply address, or material
from other projects into files, commit messages, pull requests, issues or
comments. Use synthetic examples: fictional projects, and
addresses under `example.com` or `.invalid`.

The output of `/gvidanto:doctor`, of a test failure and of Git names local
paths, your user and machine, repositories and accounts. Before you post it,
replace each with a placeholder such as `<path>`, `<user>` or
`<owner/repository>`, and keep the command, the versions, the counts, the
statuses and the error codes as they were. Say that you sanitized it.

## Licence

By contributing you agree that your contribution is published under the MIT
licence of this repository ([LICENSE](LICENSE)).

# Privacy and data handling

What Gvidanto runs, reads, stores and sends. This page describes the version
of the plugin it is shipped with; `/gvidanto:version` names the version a
session runs.

## In short

- Gvidanto has no server of its own. Its publisher receives nothing from
  you: there is no telemetry, no analytics, no update check and no account.
- Gvidanto is a set of instructions for Claude Code plus a Python program
  (the module) that runs where your session runs: on your machine, or in
  your cloud session.
- The module opens no network connection itself. It starts `git` and the
  GitHub CLI `gh`, and those talk to the remote of your repository and to its
  GitHub host, signed in as you.
- The records of a run are kept in the folder `.gvidanto/` of your project.
  They leave your machine only when you start a run with `--store-branch`:
  then they are pushed to a branch of your own repository.
- Nothing is deleted for you. The last section says what to delete.

## Who handles what

| Who | What they get |
| --- | --- |
| Your machine or cloud session | Everything below: the module runs there and writes there |
| Your Git remote and its GitHub host (github.com, or your GitHub Enterprise host) | What `git` and `gh` send: the branches, pull requests and merges of a run, and the service branch when you chose it |
| Anthropic, through your own Claude Code session | What Claude reads while it works as the Manager and as the four agents: your request, your answers, files of your project, diffs and the output of your checks. This is your Claude Code session, under your own terms with Anthropic; Gvidanto adds no other channel and calls no model API itself |
| The publisher of Gvidanto | Nothing |

## What runs on your machine

- **The module.** The skills run
  `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gvidanto.py" <command>` (`python`,
  then `py -3`, when `python3` is not found). It needs Python 3.11 or newer
  and uses the standard library only.
- **Git and the GitHub CLI.** The module starts `git` and `gh api`, and for
  `/gvidanto:doctor` also `gh --version` and `claude --version`. Git must be
  2.32 or newer: an older Git ignores the settings with which the module
  switches hooks and credential helpers off, and `/gvidanto:doctor` fails on
  one. Only the doctor checks the version of Git; a run does not, so run
  the doctor first. Programs are
  started with a list of arguments, not through a shell, and are looked up
  only in absolute entries of `PATH`, never in the current directory (the
  project folder, where the skills run the module). (On
  Windows a program that is a `.bat` or `.cmd` file is still run by the
  command interpreter; the module then refuses arguments outside a safe set
  of characters.)
- **Your project's checks.** The commands you agree to as checks (your tests,
  for example) are run by the module in a clean clone of the commit under
  test. They are your project's own code: they run with your user account's
  access to files and to the network. They are **not** run in a sandbox.
- **Your repository's hooks for a commit.** When the module commits the work
  of a phase, Git runs the hooks your repository has for a commit
  (`pre-commit`, `commit-msg`, `post-commit` and the others Git runs at that
  moment), as it does for your own commits. For everything else the module
  switches the hooks folder off (it points `core.hooksPath` at nothing): for
  the branch and the work tree of a phase, the clean copies for checks and
  reviews, the fetches and the pushes to your remote. So no other hook of
  your hooks folder runs.
- **Programs your Git configuration names.** Git starts what your own
  configuration tells it to, as it does in your own work, and switching the
  hooks folder off does not stop these: a content filter (Git LFS, for
  example) when files are checked out, compared or committed; a signing
  program for a commit; a credential helper or an SSH command when Git talks
  to the remote; a file-system monitor (`core.fsmonitor`); and, with Git 2.54
  or newer, a hook that is defined in the configuration itself
  (`hook.<name>.command`), for any event. Gvidanto configures none of them.
  "Credentials" says which environment they get.
- **Helpers of the module itself.** On Windows the module starts `taskkill`
  to end a program that ran past its time limit, with everything that
  program started. The commands `demo` and `acceptance` start further Python
  processes: the tests of the fictional project, and for `acceptance` the
  module's own test suite and launcher.
- **Nothing else.** The plugin ships no hooks and no MCP server, changes no
  setting of Claude Code, and never creates a scheduled task. `/gvidanto:start`
  and `/gvidanto:resume` pre-approve the commands of the module's own launcher,
  so that a run does not ask for permission at every step; `/gvidanto:continue`
  pre-approves three of them, and the other skills only their own command.
  No other program is pre-approved.

## What is sent over the network

- The module itself sends nothing: it has no network code.
- `git` reads and writes the remotes configured in your repository:
  `ls-remote`; `fetch` of the target branch, of the service branch when a
  run is kept there, and of a phase branch when a run is continued in
  another checkout; `push` of the branches of a run.
- `gh api` sends REST requests to the GitHub host named by the URL of your
  remote `origin`: github.com, or your GitHub Enterprise host. It reads the
  repository, its branches and their rules, pull requests, reviews, checks,
  workflows, deployments and environments, and for `/gvidanto:doctor` the
  login you are signed in with. It writes only what the next section lists.
- Your checks and your commit hooks can use the network like any program you
  run; what they send is up to them.
- Pushing a branch or merging a pull request can start workflows, paid
  builds or a deployment in your repository. The module reads the signs of
  that before the first push and asks you; it can only read signs, so it
  cannot promise to find every one.
- The offline demo (`demo`) and the acceptance command (`acceptance`) refuse
  to start `gh` (all but `gh --version`) and Git commands that name a network
  address. That is a guard on the programs the module starts, not a
  firewall. The demo works in folders it makes itself. Its Git commands run
  with your global and system Git configuration switched off, except those
  that only read or hash the content of a file, which start no program; and
  the two repositories it starts from are made without a
  template folder, so they hold no hook. A hook can reach a later clone
  there only from the template folder your Git uses for new repositories;
  where Git runs it, at a commit or a push of a phase, it gets the reduced
  environment described under "Credentials".

## What is written to your repository host

Only with a right you gave for the run, and an unanswered right counts as
refused:

- **Branches** named `gvidanto/<run>/<phase>`, with the right `push`. Never a
  forced push, and never a push to your target branch.
- **Pull requests**, one per phase, created and updated, with the right
  `pull_request`. The text holds the result and the criteria of the phase,
  the commits, and the check commands with their exit codes.
- **Merges** of those pull requests into the target branch, with the right
  `merge`, only after the review passed and the merge gate read every fact
  again. A merge changes your target branch; that is its purpose.
- **The service branch** `gvidanto/_state/<target>`, only when you start the
  run with `--store-branch`. Choosing that option is the consent: no further
  right is asked. It holds the records of the run (see below). Everybody who
  can read the repository can read it. For a public repository the module
  refuses unless you add `--store-public`. Each run is asked for on its own:
  nothing a checkout did before selects the branch, so a later task is not
  pushed there because an earlier one was. A checkout that holds the copy of
  a service branch refuses a task that asks for the local store, before
  anything is written, and a command that is refused before it moves the
  branch leaves no copy of the branch behind that it made itself.

The module writes nothing else to GitHub: no comment, label, review, status,
issue, release or setting, and it deletes nothing there.

## Credentials

- Gvidanto asks for no key and stores no token. `git` and `gh` use the
  sign-in you already have, and the module does not read it.
- Your checks and commit hooks are started without the usual credential
  variables: GitHub tokens, `SSH_AUTH_SOCK`, askpass programs, and variables
  whose names contain `TOKEN`, `SECRET`, `PASSWORD`, `CREDENTIAL`, `API_KEY`
  and similar; `gh` is pointed at an empty configuration. This lowers the
  risk and is not a barrier: files your account can read, the keyring of the
  system and secrets in variables with other names stay reachable.
- The programs your Git configuration names (a content filter, a signing
  program, a file-system monitor, a hook defined in the configuration) get
  the same reduced environment where the module works on the files of a
  phase: when it reads the state of the work tree of a phase or commits it,
  and in a clean copy. They run with the environment of your session, as in
  your own use of Git, where the module works in your own checkout: when it
  reads its state, makes the branch of a phase and first checks out its work
  tree, fetches and pushes.
- A case to avoid: a program your Git configuration names by a path
  relative to the repository, be it a content filter (`filter.<name>.smudge`
  or `.process`, with any Git) or a hook defined in the configuration (Git
  2.54 or newer). When a phase is continued in another checkout, Git checks
  out the work tree of the phase with the environment of your session, and
  the file it finds under that path is one the Implementer wrote. Name such
  a program by an absolute path, or do not use one in a repository you run
  Gvidanto in.
- A request, plan, answer or report that looks like it holds a GitHub token,
  an authorization value or a password inside a URL is refused, and such text
  in command output is masked before it is stored. Other kinds of secret are
  not recognised: do not put secrets into a task.

## What is stored on your machine

Everything is inside your project, in `.gvidanto/`, which the module keeps
out of Git through a line in `.git/info/exclude`:

| Place | Content |
| --- | --- |
| `.gvidanto/gvidanto.json` and `.gvidanto/projects/<run>/` | The state of the run: your request, your answers in your own words, the rights you gave, the plan, the journal of what was done, the review reports, and the results of checks with parts of their output |
| `.gvidanto/run/<run>/` | Working files: the briefs for the agents and their answers, a copy of the source of the target branch for the Planner, and for each review a copy of the source, the diff and the check results |
| `.gvidanto/work/<run>/<phase>` | The Git work tree in which the Implementer changes files |
| `.gvidanto/sim/` | Simulated pull requests of a run started with `--simulate` |
| `.gvidanto/store.lock` with its guard `.gvidanto/store.lock.break`, and with `--store-branch` `.gvidanto/branch-store.json` and `.gvidanto/branch-copy-claim` | Bookkeeping of the store: which session writes at the moment, which commit of the service branch the folder holds, and which command made that copy. No text of yours |
| Your repository's `.git` | Local branches `gvidanto/...`, the records of the work trees, the fetched commits, and the exclude line |

Your own checkout, its index and the branch you are on are never changed.
The fallback installation, when you use it, writes the plugin's files into
`.claude/` of the project and records what it wrote.

## Personal data in the records

Gvidanto collects no personal data for anybody. The records of a run can
still contain some, because they describe your work:

- what you typed: the request and your answers, word for word;
- the identifier of the Claude Code session that ran the run;
- GitHub logins: the authors and reviewers of the pull requests it read;
- the version of your operating system, and paths of your machine where the
  output of a check shows them;
- your Git name and e-mail address in the commits, as in every commit you
  make.

With `--store-branch` the state of the run, with all of that, is pushed to
the service branch of your repository. Without it, it stays in `.gvidanto/`.
`/gvidanto:report --share` prints a summary built only from counts, codes,
the version, the kind of system (the operating system family and the
version of Python) and rounded durations; it sends nothing, and sharing it
is up to you.

## How long it is kept, and how to remove it

There is no expiry. Finishing, pausing or closing a run deletes nothing, and
uninstalling the plugin does not remove the records, the branches, the pull
requests or the service branch. To remove them, follow
["Disabling and removal"](GUIDE.md#disabling-and-removal) in the guide: the
work trees, the `gvidanto/...` branches on your machine and on GitHub, the
folder `.gvidanto/`, the exclude line and the service branch. What was merged
into your target branch, and the text of the pull requests, stays in your
repository like any other history.

## Security

How to report a vulnerability is in
[SECURITY.md](https://github.com/George2012/gvidanto/blob/main/SECURITY.md).

## Changes and questions

This page changes with the plugin; its history is the history of this file in
the repository. Questions go to the
[issue tracker](https://github.com/George2012/gvidanto/issues). Do not put
private data into an issue: it is public.

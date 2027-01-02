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
- Settings, when you save any with `/gvidanto:config`, are kept in a private
  directory of your user account, outside the project and the plugin. They
  are sent nowhere.
- Small diagnostic files about recovery are written into that same directory
  without any setting of yours: after five commands of a run and by the
  hooks ([Local recovery diagnostics](#local-recovery-diagnostics)). They
  hold codes, numbers, times and two short hashes, are sent nowhere, and stay
  until you delete them.
- The plugin has two hooks. Only the session holding a run can change it.
  The diagnostic files also cover its expired lease and its recorded limit.
  They store no event text.
- No record of a run is deleted for you; only the readable history of a
  finished run expires, after 90 days unless you set another number. The last
  section says what to delete.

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
  `/gvidanto:doctor` also `gh --version` and `claude --version`, and it runs
  `python3`, `python` and `py -3` once each with a fixed line that prints the
  version, to see whether these names start a Python at all (with
  the settings that keep the launchers of Windows from installing one). On macOS and
  other systems without `/proc` the module asks `ps` when a process started. After an interruption on
  Linux it looks at the working directories of the running processes, and at
  the arguments of those named `git`, to see whether one still fills a work
  tree; it stores none of that.
  Git must be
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
- **An experiment of an Expert.** In a dispute an Expert may ask the module to
  run one of those agreed checks with a new test file it wrote. That runs only
  on Linux with `bwrap`, in a throw-away copy of the commit without a network,
  without your files, for at most 15 minutes, and only after a probe showed
  that the copy is cut off. The sandbox program is started with two fixed
  variables and nothing of your environment, and the copy holds neither the
  address of your remote nor Git's logs. It does hold the history of the
  repository, and the system's own table of mounts inside names the directory
  the copy lies in. Where that is not shown,
  nothing runs. It is switched off with `expert.experiments off`. The purpose,
  the names and hashes of the files, the exit code and the end of the output
  are kept with the run, and the output is read by the next Expert.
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
- **The plugin's two hooks.** The plugin declares two hooks of Claude Code
  in `hooks/hooks.json`; "The hooks" below says when the host runs them, what
  they read and what they store. Each starts the module once
  (`python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gvidanto.py" hook <event>`) and
  nothing else. They are part of the installed plugin only: the fallback
  installation has none.
- **Nothing else.** The plugin ships no MCP server, changes no setting of
  Claude Code, and never creates a scheduled task. So that a run does not
  ask for permission at every step, the skills pre-approve commands of the
  module's own launcher, each a fixed list: `/gvidanto:start` and
  `/gvidanto:resume` the commands `start`, `step`, `submit`, `resume`,
  `answer`, `order`, `replan`, `archive`, `model-report` and `status`, and
  `/gvidanto:resume` alone also `renew`;
  `/gvidanto:continue` the commands `continue`, `submit`, `step` and
  `model-report`; every other skill
  only its own command, so only `/gvidanto:config` pre-approves `config`.
  No skill pre-approves `limit`, `hook`, the package or the fallback commands,
  and no other program is pre-approved. With `model-report` the Manager says
  that the host refused the model of an agent; the module takes it only from
  the session that holds the run, for the action, the revision and the model
  it handed out. This limits what a skill runs without a
  prompt; it is not a barrier against a session you allowed to run arbitrary
  commands.

## The hooks

Claude Code runs the hooks of an installed plugin in every session of yours,
whether the session has anything to do with Gvidanto or not. Gvidanto's two
hooks therefore change no run unless all of this holds: the event names a
session and a working directory; that directory lies in a project with a
`.gvidanto/` folder that Git does not track; the project has an active run
with a model policy (a run started with version 0.3.0 or later); and the
lease of that run is in force and held by exactly the session of the event.
An event counts for the lease the hook saw when it first read the run: this
run, this session and this generation of the lease. For
a limit and a model family the lease is checked on the very state the record
is saved against; for the note of another error the run is read again just
before the line is added to its journal, and the store compares the lease once
more inside its lock. After a limit you recorded meanwhile, after the end of
the lease or after another session took the run, nothing is written, also
when the same session holds the run again by then: that is a later lease.
The note of another error is not waited for: while another writer holds the
lock of the store it is dropped. In every
other case the hook reads the event, writes nothing to the run and ends. Local
diagnostics are described below.

An event the host marks as coming from a subagent or an in-process teammate
(a non-empty `agent_id` or `teammate_name`) is ignored first, before
anything of a run is read: such an agent shares the session identifier of
the Manager, and its failed turn or its start is not the Manager's. The two
fields are used as marks only and never stored. `agent_type` alone is no
such mark: Claude Code documents that it is also set for a main session
started with `--agent`.

| Hook | When the host runs it | Used from the event | What is stored |
| --- | --- | --- | --- |
| `StopFailure` | A turn of a session ended with an API error | The session identifier (`session_id`), the working directory (`cwd`), the kind of the error (`error`); `agent_id` and `teammate_name` as marks | For the kind `rate_limit`: a usage limit of the run with the fixed scope `unknown`, the fixed source `hook`, the time, and the session identifier, which the run already holds as the owner of its lease; while it is not saved, a note with the run, the session identifier, the generation of the lease and the time in `.gvidanto/run/` of this checkout, removed once the limit is recorded, by the next command that moves the run when it is no longer true or cannot be read, and when the run is closed. For any other kind: one journal entry with the kind as a word of a fixed list (anything else becomes `unknown`), and nothing else changes; not for a run kept on a service branch |
| `SessionStart` | A session starts or is resumed | The session identifier (`session_id`), the working directory (`cwd`), the model identifier (`model`); `agent_id` and `teammate_name` as marks | The family of the model as one word (`fable`, `opus`, `sonnet`, `haiku` or `other`), with the source `hook`, the session identifier and the time. Not for a run kept on a service branch: there this hook writes nothing to the run and contacts nothing |

Everything else in the event is discarded and never stored: the details of
the error (`error_details`), the last message of the assistant
(`last_assistant_message`), the path of the transcript (`transcript_path`),
the permission mode, the identifier of the prompt (`prompt_id`), the type of
an agent, the model identifier itself (only its family is kept), and any
other field or text. No identifier of the host is stored other than the
session identifier that already is the owner of the lease. At most 64 KiB of an event are read; a larger
or malformed one is ignored. The hooks print nothing, always end with exit
code 0, start no run, give no right, end no pause and touch no other
session's lease.

Where the records go: into the state and the journal of that run, in
`.gvidanto/` of the project. For
a run kept there a hook makes no Git command contact a remote.

A run kept on a service branch (`--store-branch`) is different in one case
only. Whether the session holds the run is read first from the copy in the
checkout, without contacting a remote and without changing a file. A session
that does not hold it, an event of an agent, any error kind other than
`rate_limit` and every `SessionStart` end there. A `rate_limit` of the session
that holds the run goes on: Git fetches the service branch with your
sign-in, the lease is checked again on what the branch holds, and only then
the limit is saved and pushed, as every save of such a run. When the branch
moved in between, it is fetched and checked again and the push repeated,
for up to 30 seconds, while the session still holds the same lease. When it
does not, nothing is recorded on that branch. When the remote does not answer, only the note
described above stays, in this checkout. "Personal data in the records"
says what then lies on the branch.

A limit of the host's hook input: the event carries no time and no
generation of its own, so the module cannot tell a `StopFailure` that
arrives late from a fresh one. Claude Code documents a `prompt_id`, the
identifier of the user prompt being processed; its documentation does not
state whether that identifier stays the same across a retry, a second
delivery or a session that goes on after a limit, and one prompt can meet
more than one real limit, so the module does not use it. Whether the host
ever delivers an event late or twice is not stated either; no host event
was observed. An event of a session that no longer holds the lease (it
ended, or another session took the run over) is ignored. A late event of
the session that still holds the lease records a limit of unknown reach;
that session ends the record itself at its next call of the module, counted
as one automatic attempt, or a wake-up or `/gvidanto:resume` does.

A rate limit that stops only a subagent is not recorded by a hook, by the
rule above. The Manager reports it (`model-report`) as its guide says, or the action of the agent is issued again when its result is overdue. Whether the
host runs `StopFailure` inside a subagent at all is not stated in its
documentation.

To switch the hooks off, disable or uninstall the plugin: they are loaded
with it and removed with it. Nothing depends on them; without them a usage
limit is recorded by the Manager or by you.

## Local recovery diagnostics

Gvidanto keeps a small set of JSON files under `recovery/` in the settings
directory of your user account (the table under
["What is stored on your machine"](#what-is-stored-on-your-machine) names
that directory for each system), outside the project and the plugin. No
setting turns them on or off, and they are written whether or not you ever
saved a setting: the first one creates the settings directory and
`recovery/` in it. They never enter a run, a service branch, a report or the
history. Nothing reads them back, and nothing in them authorizes a write or a
retry. They are there for you, to see afterwards what a stopped session did.

**When one is written.** The name of a file is `<checkout>-`, then:

| What happened | Rest of the name | What it holds beside the time and the version of the plugin |
| --- | --- | --- |
| `start`, `step`, `submit`, `continue` or `resume` of the launcher answered with an action | `<command>-result.json` | The hash of the run, its revision and the next action |
| `continue` or `resume` was refused, in any directory that exists, also one without a run | `<command>-refused.json` | The error code. `<checkout>` is then the nearest directory at or above the given one that holds a `.gvidanto` folder, and the given directory when there is none |
| A `StopFailure` or `SessionStart` event of a session that the files of the checkout name as the holder of the lease of a run with a model policy, also after that lease ended, or as the session of the recorded limit after the lease was given back | `stop-failure-` or `session-start-`, then `result.json`, `ignored.json` or `error.json` | The fields below |
| A command of the session for which a hook recorded the limit finds that limit: the run goes on, or it does not and the file says why | `native-result.json` or `native-blocked.json` | The fields below |

Nothing else writes one: not `status`, `report`, `history`, `config`,
`doctor`, the demo, or a command that ends on a wrong command line; and not
an event of a subagent, a teammate, an unrelated session or a directory
without an active run.

**What is in one.** UTC times, the version of the plugin, the name of the
event and a result code. For a hook and for a return of the session also:
the hash of the run, its revision, the lease as one word (`held`, `expired`,
`released`, or `lost` when the lease the hook saw as it first read the run
was not the session's any more as it wrote: it had ended, was given back or
was taken anew, by another session or by the same one), the generation and
the end of the lease as the hook first read them, whether a
limit was recorded, the count of automatic attempts, and for a failed turn
the category of the error from a closed list. There is no session
identifier, path, model name, error message, transcript, request, plan or
answer in them. `<checkout>` is the first 16 hexadecimal digits of the
SHA-256 of the path of the checkout, and the hash of the run is the same of
its name: somebody who has a file and guesses the path or the name can
confirm the guess.

**How many, how long, how to remove them.** At most 15 files for each
checkout path, each of a few hundred bytes. A new one replaces the earlier
one of its kind; the others stay. There is no expiry, and nothing removes
them for you: not the end or the closing of a run, not `/gvidanto:config
reset`, not `doctor --fix`, not an update or the removal of the plugin.
Delete single files or the whole folder `recovery/` at any time: nothing
depends on them. The next command or hook of the kinds above writes new
ones.

**Permissions and failures.** On POSIX systems the two directories are
created for your user alone (mode 0700) and every file is written for your
user alone (0600); a directory that exists keeps the permissions it has. On
Windows these modes do not apply: the files have the permissions the folder
above them passes on, which for the default place is your profile. That was
not run on Windows or macOS. Nothing is written
when the settings directory lies inside the project or the plugin, when
`GVIDANTO_CONFIG_HOME` is no absolute path, or when `recovery` or the file is
a symbolic link. When the place cannot be written (a read-only or full disk,
a host that lets the command write nowhere outside the project), nothing is
written, nothing is reported, and the command or the hook goes on as without
it. A process that is ended in the middle of a write can leave a temporary
file (`*.tmp`) beside them, which a later write of the same file removes.

A local file can be behind a service branch. The
[guide](GUIDE.md#recovery-logs) says how to read them.

## What is sent over the network

- The plugin manifest lists the public GitHub destinations under
  `network.hosts`. Git uses `github.com` or, for SSH over port 443,
  `ssh.github.com`. The GitHub CLI uses `api.github.com` for REST.
  This list describes the defaults and grants no access. Your Git remote,
  SSH configuration or GitHub Enterprise installation can select other hosts.
- The module itself sends nothing: it has no network code. That holds for
  the hooks and for the settings as well: the settings are read and written
  as local files only, and a hook makes Git reach the network only for a rate limit of
  the session that holds a run kept on a service branch ("The hooks").
- `git` reads and writes the remotes configured in your repository:
  `ls-remote`; `fetch` of the target branch, of the service branch when a
  run is kept there, and of a phase branch when a run is continued in
  another checkout or when somebody else pushed to it; when the recorded
  commit of a phase is not in the checkout, that commit by its name and the
  ref of its pull request (`refs/pull/<number>/head`); in a shallow clone,
  a single commit of the run, or more of the history of those three branches,
  when the run cannot go on without it (the clone may then no longer be
  shallow, for all of its branches); in a partial clone (`--filter`), the
  files it left out; `push` of the branches of a run.
- `gh api` sends REST requests to the GitHub host named by the URL of your
  remote `origin`: github.com, or your GitHub Enterprise host. It reads the
  repository, its branches and their rules, pull requests, reviews, checks,
  workflows with their runs and jobs, deployments and environments, and for `/gvidanto:doctor` the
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
  push to your target branch. A branch of this kind is replaced only after a
  rebase, only with the right `rewrite`, and only from exactly the commit read
  there (`--force-with-lease` with its full SHA); no other branch ever is.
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

  The readable **history** of the run goes to the same branch, in the same
  commits, when the repository is private. In a public repository it does
  not, also with `--store-public`: that needs `--history-public`, a consent
  of its own for that one run. Without it the history stays on your machine.
  A repository can be opened later: before each commit to the branch the
  module reads whether it is private, unless you accepted a public one. When
  it is public by then, the history is left out and the records are not
  written until you say so (`--store-public` with `pause`, `archive` or
  `resume`). When GitHub does not say, nothing is written either. What was
  pushed before is public with the repository.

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
  an access key id of AWS, an authorization value (also a long value after
  the word `Bearer`) or a password inside a URL is refused, and such text in
  command output is masked before it is stored.
- A literal value of 8 to 500 characters behind a name like `password`,
  `api_key`, `client_secret` or `access_token` (`password = "..."`,
  `api_key: ...`) may be an example, so it refuses nothing. It is masked in the
  stored request, in the stored copy of your plan file, in answers, findings
  and command output, and you are told when that happened at the start (several
  values in one plan are numbered). The plan file in your repository still holds
  it, and an agent that reads the repository can see it there. It is
  recognised only when it has a digit (in quotes, a digit or a sign such as
  `!`), and without quotes after a colon only at the end of a line. A value made
  of letters alone, a placeholder (`<...>`, `${...}`, `changeme`, `xxxx`),
  a length (`64-hex-chars`), the name of an algorithm (`aes256gcm`), a reference
  (`vault:`, `ssm:`, `arn:`) and a call or a variable stay as they are. The plan the Planner writes and the
  commands of the checks are stored as written.
- Other kinds of secret are not recognised: do not put secrets into a task.

## What is stored on your machine

The records of a run are inside your project, in `.gvidanto/`, which the
module keeps out of Git through a line in `.git/info/exclude`:

| Place | Content |
| --- | --- |
| `.gvidanto/gvidanto.json` and `.gvidanto/projects/<run>/` | The state of the run: your request, your answers in your own words, the rights you gave, a copy of the plan file you gave (`source-plan.md`, and its text beside the reading you confirmed), the plan, the journal of what was done, the review reports, why each review was asked for as it was (below), and the results of checks with parts of their output |
| `.gvidanto/HISTORY.md` and `.gvidanto/history/<date>_<run>/` | A readable export of each run: summary, report, a copy of the journal, the reviews, the experts' reports, the results of the checks without their output and, unless you set `history.detail full`, without their command lines. Then the directories of the project and of the user are written as `<project>` and `<home>`, and any other absolute path in what was said about an error as `<path>`; other paths a reviewer or an expert wrote stay. Every text of it, the copy of the journal included, passes the redaction of credentials once more before it is written |
| `.gvidanto/run/<run>/` | Working files: the briefs for the agents and their answers, a copy of the source of the target branch for the Planner and the agents that check a plan, and for each review a copy of the source, the diff and the check results; under `sending/` a note for each write to GitHub under way: the number and the start time of the process, a short hash of this machine, whether the request left and when it ended. The notes stay in this checkout; the run itself holds only a random name of the attempt and a time |
| `.gvidanto/work/<run>/<phase>` | The Git work tree in which the Implementer changes files |
| `.gvidanto/sim/` | Simulated pull requests of a run started with `--simulate` |
| `.gvidanto/store.lock` with its guard `.gvidanto/store.lock.break`, and with `--store-branch` `.gvidanto/branch-store.json` and `.gvidanto/branch-copy-claim` | Bookkeeping of the store: which session writes at the moment, which commit of the service branch the folder holds, and which command made that copy. The lock names its process by number and start time and the machine by a short hash. No text of yours |
| `<file>.<hash>.<number>.tmp` beside any of these files, for the moment it is written | The new content of that file. The name holds a short hash of the machine and of the start of the process, and the process number. It goes when the file is whole; what a killed command left is cleared later (see the guide, "What an interrupted command leaves") |
| `.gvidanto/making/`, and `.making-<phase>.json` beside a phase work tree | Which directory a command is filling right now, by which process. No text of yours |
| `.gvidanto/quarantine/` and `.gvidanto/repairs.jsonl` | What was moved aside because the command that made it was cut off (unfinished copies of your source, the records of a start that did not store its run, with your request in them, files that were only written in part, old locks) or, with `doctor --fix`, a list of runs that did not match the runs, and one line for each repair with the way back. Nothing removes them by itself |
| Your repository's `.git` | Local branches `gvidanto/...` (also `gvidanto/<run>/kept-...`, which hold work of yours that nothing else names and are never pushed), the records of the work trees, the fetched commits, and the exclude line |

Your own checkout, its index and the branch you are on are never changed.
The fallback installation, when you use it, writes the plugin's files into
`.claude/` of the project and records what it wrote. While it works, copies
of the files it replaces lie in `.claude/gvidanto-transaction/`.

Since version 0.4.0 the module reads the whole change of a phase with `git
diff` on your machine before each review round, to tell how risky it is. Of
that it stores: the risk as one word, the reasons as fixed codes with up to
three file names each and a count, how many files and lines changed, and for
every commit and review of the phase the model alias that was named for the
agent and the one the Manager reported. No changed line is stored for this.

The state also holds the plan with its versions: the reason of each, what
changed, and your own words where you approved a change; and what the check of
the plan found, in the words of the agent that made it, with the identifiers of
the phases and criteria. For documents, translations and images the module
reads the changed files in a temporary copy, contacts no address a link names,
and records the paths, the faults and the sizes of the images.
Nothing about it is sent anywhere by itself: it is part of the state of the
run and goes where that goes, so with `--store-branch` to the service branch
of your repository.

**Outside the project** two things are stored, both in the settings
directory. The settings, only when you save one with `/gvidanto:config` (or
the launcher's `config`): reading and showing them creates no file and no
directory. And the recovery diagnostics, which need no saved setting and are
written by the commands of a run and by the hooks
([above](#local-recovery-diagnostics)).

| Place | Content |
| --- | --- |
| The settings directory: the one `GVIDANTO_CONFIG_HOME` names when it is set; else `%APPDATA%\gvidanto` on Windows, `~/Library/Application Support/gvidanto` on macOS, and `$XDG_CONFIG_HOME/gvidanto` or `~/.config/gvidanto` elsewhere | Created for your user only on POSIX systems. A directory inside the project or the plugin is refused |
| `config.json` there | Your preferences for every project: keys and values of a closed vocabulary (model aliases, `on` or `off`, a word of a short list, a whole number), a revision and a time. No command, path, address, credential or free text can be stored |
| `projects/<digest>.json` there | Your override for one project: the same kind of keys and values, the identity of the project (the host, owner and name of its `origin` on GitHub as Git reports it, or else the path of its top level) and the path of the checkout the file was last saved from |
| `config.lock` there, with its guard `config.lock.break`, while a setting is written | Bookkeeping: the process and a short hash of the machine; no text of yours |
| `repairs.jsonl` and `quarantine/` there, after a repair | The lock of a process that ended, or settings that were only written in part, and a line about it |
| `recovery/<checkout>-<event>-<kind>.json` there, also when no setting was ever saved | The [recovery diagnostics](#local-recovery-diagnostics): codes, numbers, UTC times, the version of the plugin, a short hash of the path of the checkout and one of the name of the run. No text of yours |

The settings and the recovery diagnostics are never sent anywhere, never
committed (they are not in the project), never packaged and not touched by
an update of the plugin. The
identity and the path stay in the settings file: a run takes a snapshot of
the resolved values when it starts. The snapshot holds the values, and the
journal of the run names for each value that is not a default the layer it
came from (user, project or the options of the run); neither holds a path
of the settings or the path of the checkout. A cloud session runs on another
machine and finds no settings of yours.

## Personal data in the records

Gvidanto collects no personal data for anybody. The records of a run can
still contain some, because they describe your work:

- what you typed: the request and your answers, word for word;
- the identifier of the Claude Code session that ran the run, also beside a
  usage limit or a model family that a hook recorded for that session;
- what the run recorded about models, as fixed words: the model policy it
  took at its start (the mode, the order of aliases, a list per role, the
  recovery, review and report settings), the aliases named for agents and reported
  back by the Manager, the family of the Manager's model as reported or as
  seen by a hook, the models passed over with the reason, recorded limits
  with their reach and reset time, and the kind of an error that ended a
  turn. No model identifier of your account is stored, only the family, and
  none of it is verified;
- the time zone you named at the start, when you named one. When you named
  none, times are shown in the zone of your computer; that zone is not stored,
  but its offset can be seen in what the module prints;
- GitHub logins: the authors and reviewers of the pull requests it read;
- the version of your operating system, and paths of your machine where the
  output of a check shows them;
- your Git name and e-mail address in the commits, as in every commit you
  make.

With `--store-branch` the state of the run, with all of that, is pushed to
the service branch of your repository, where everybody who can read the
repository can read it: the policy snapshot, the models and limits recorded,
the session identifiers and what the `StopFailure` hook recorded included.
Without it, it stays in `.gvidanto/`. The settings files themselves, with
the identity of the project and the path of the checkout, are never part of
a run and never pushed.
`/gvidanto:report --share` prints a summary built only from counts, codes,
the version, the kind of system (the operating system family and the
version of Python) and rounded durations; about models and recovery it
holds counts and fixed words only. The report without that option shows more:
the Reviewer's words and the file names of findings that were left open. It
sends nothing, and sharing it is up to you.

## How long it is kept, and how to remove it

There is no expiry for the records of a run (its readable history has one,
below). Finishing, pausing or closing a run deletes nothing of them, and
uninstalling the plugin does not remove the records, the branches, the pull
requests, the service branch, the settings or the recovery diagnostics. A run keeps the snapshot of
the settings it started with for as long as its records exist, whatever you
change or remove in the settings later. To remove them, follow
["Disabling and removal"](GUIDE.md#disabling-and-removal) in the guide: the
work trees, the `gvidanto/...` branches on your machine and on GitHub, the
folder `.gvidanto/`, the exclude line and the service branch. What was merged
into your target branch, and the text of the pull requests, stays in your
repository like any other history.

- **The history:** the folder of a finished run under `.gvidanto/history/` is
  removed 90 days after the run's end (`history.retention_days`), when the
  next run starts or is closed; reading never removes one. A run that did not
  finish and every file you added or changed are kept. This is about the
  export alone: the records it was made from, under `.gvidanto/projects/`,
  hold the same facts and stay until you delete them. On a service branch the
  folder is removed by a new commit; the earlier commits still hold it, and
  only deleting the branch, or rewriting it yourself, removes them.
- **The settings:** `/gvidanto:config reset --user` and, in a project,
  `/gvidanto:config reset --project` each show a preview and then remove one
  file; or delete the settings directory yourself. A file the reset does not
  read (a symbolic link, a file that is too large) is removed by hand.
- **The recovery diagnostics:** the folder `recovery/` in the settings
  directory has no expiry and is removed by nothing but you: no reset, repair,
  update or removal of the plugin touches it. Delete it, or single files in
  it, whenever you like; deleting the settings directory removes it as well.
  Nothing reads the files, so nothing is lost with them but what they tell
  you. No setting switches them off: the next command of a run or the next
  hook writes new ones.
- **The hooks:** they are part of the plugin. Disabling or uninstalling the
  plugin removes them; what they recorded stays in the records of the run
  until you remove those.
- **A service branch:** deleting it on GitHub removes the records, the
  policy snapshot included, from the repository; clones that fetched it keep
  their copy until they prune it.

## Security

How to report a vulnerability is in
[SECURITY.md](https://github.com/George2012/gvidanto/blob/main/SECURITY.md).

## Changes and questions

This page changes with the plugin; its history is the history of this file in
the repository. Questions go to the
[issue tracker](https://github.com/George2012/gvidanto/issues). Do not put
private data into an issue: it is public.

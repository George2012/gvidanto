# Security

## Reporting a vulnerability

Please do not describe a vulnerability in a public issue.

1. Open the repository's **Security** tab on GitHub. If it offers **Report a
   vulnerability**, use it: the report is private, and only the maintainer
   sees it.
2. If the tab does not offer that (private reporting may be switched off),
   open an [issue](https://github.com/George2012/gvidanto/issues) that says
   only that you have a security report, with no detail, and the maintainer
   will agree a private way to send it.

Say which version you used (`/gvidanto:version`), your operating system, and
the steps that show the problem. Use a throw-away repository for a
demonstration, and leave out tokens and private code.

There is no bounty and no promised response time; this is a project kept by
one maintainer.

## Supported versions

Only the newest version on the branch `main` is maintained. A fix is released
as a new version; earlier versions are not patched.

## What to expect from the plugin

The plugin runs programs on your machine and writes to your repository with
your own sign-in. What it runs, sends and stores, and where its protections
end, is described in [docs/PRIVACY.md](docs/PRIVACY.md) and in
["The permission model"](docs/GUIDE.md#the-permission-model) of the guide.
Among the limits stated there: the checks of your project are not run in a
sandbox, and the Implementer is kept to its work tree by instruction, not by
a technical barrier.

Since version 0.3.0 the plugin also ships two hooks (`SessionStart` and
`StopFailure`) and keeps optional settings in a private directory of your
user account. The hooks only record, for the session that holds the lease
of a run, and store no text of the host's event; the settings are a closed
vocabulary and grant no right. Two limits stated in those documents belong
here as well: the host's hook event carries no time or number of its own, so
a late event of the session that still holds the run cannot be told from a
fresh one; and the settings are ordinary files, which any process with
unrestricted shell access under your account, a session you allowed to run
arbitrary commands included, can edit. The skills pre-approve fixed lists of
the launcher's commands, not the whole launcher; only `/gvidanto:config`
pre-approves `config`, and none pre-approves `limit`, which any session may run
and which ends the lease of the session that holds the run whenever it makes
the run wait. What the Manager reports about a refused model goes through
`model-report`: the module takes it only from the session that holds the run, at
the revision, for the agent action and for the model that are out.

Since version 0.5.0 text that agents, tools and other people wrote is shown
without control characters, escape sequences and marks of the writing
direction, and escaped as Markdown where it goes into a file. That keeps such
text from acting on a terminal or a viewer; it does not make what it says
true. A readable history of each run is kept beside its records; it is
published on a service branch of a public repository only with a consent of
its own (`--history-public`), and nothing more is written to the branch of a
repository that was made public during a run until the owner accepts it.
Credentials are looked for in a text as it will be read, without what a
terminal hides; only the shapes named in the privacy page are recognised.

Since version 0.4.0 the module reads from Git how risky a change is and asks
for two reviews of a sensitive one. That is an aid and no safeguard to rely
on: the rule looks at words of paths and lines and can miss a sensitive
change, and two reviews by agents are no security audit. What always blocks a
merge (critical and major findings, and every finding about a required
criterion, security, rights or lost data) is checked by the module and cannot
be switched off by a setting.

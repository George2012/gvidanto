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

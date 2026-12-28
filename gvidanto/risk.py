"""How risky a change is: a rule over the facts Git reports, never over what somebody wrote about it.

The input is the list of changed files (``git diff --raw``) and the patch
from the base to the head of a phase. Nothing an agent says about the change
and no text of the plan, the pull request or a commit message is looked at.
Every file gets a risk; the change has the highest one of its files, so a
harmless file never hides a sensitive one. Every reason is a code of a closed
list with the files that gave it.

The signals are words of paths and of changed lines. They can miss a risk and
they can see one where there is none. They only choose who reviews and how
often: every change is reviewed as a whole whatever its risk, and what cannot
be read counts as ``sensitive``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

#: From the lowest to the highest.
RISKS = ("simple", "normal", "complex", "sensitive")

#: code -> (risk, what it says). A stored reason holds the code and never this text.
REASONS: Mapping[str, tuple[str, str]] = {
    "documentation": ("simple", "only documentation changed"),
    "code": ("normal", "code, tests or settings changed"),
    "instructions": ("normal", "text that instructs a program or an agent changed"),
    "large": ("complex", "many lines changed"),
    "many_files": ("complex", "many files changed"),
    "dependencies": ("complex", "the dependencies changed"),
    "interface": ("complex", "the description of an interface changed"),
    "build": ("complex", "the build changed"),
    "file_mode": ("complex", "a link, a submodule or an executable file changed"),
    "concurrency": ("complex", "code for work in parallel changed"),
    "security_path": ("sensitive", "the path names access, secrets or security"),
    "security_content": ("sensitive", "changed lines, or what they are part of, are about access, secrets or security"),
    "payment_path": ("sensitive", "the path names payments"),
    "payment_content": ("sensitive", "changed lines, or what they are part of, are about payments"),
    "data_path": ("sensitive", "the path names a migration, a backup or a deletion"),
    "data_content": ("sensitive", "changed lines delete or replace stored data"),
    "execution": ("sensitive", "changed lines start programs or run text as code"),
    "pipeline": ("sensitive", "an automation with the rights of the repository changed"),
    "infrastructure": ("sensitive", "the infrastructure changed"),
    "secret_file": ("sensitive", "a file that usually holds secrets changed"),
    "unreadable": ("sensitive", "a change could not be read as text"),
    "earlier_round": ("sensitive", "an earlier round of this phase was sensitive"),
}

#: More changed lines or files than this, documentation not counted, make a change complex.
LARGE_LINES = 400
MANY_FILES = 12
#: How many files a reason names; it counts all of them.
NAMED_FILES = 3

_DOC_SUFFIXES = (".md", ".markdown", ".rst", ".adoc")
#: Names of documents without a suffix or with ``.txt``. They count only where such documents lie, at the top or in
#: a directory for documentation: elsewhere, and under any more general name, such a file may as well be a program.
_DOC_NAMES = frozenset({
    "readme", "license", "licence", "copying", "notice", "changelog", "authors", "contributors", "contributing",
    "code_of_conduct",
})
_DOC_DIRECTORIES = frozenset({"doc", "docs", "documentation"})
_IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".avif", ".woff", ".woff2", ".ttf", ".pdf")
#: Prose that a program or an agent follows is no documentation: it is judged like code.
_INSTRUCTION_NAMES = frozenset({
    "claude.md", "agents.md", "gemini.md", "skill.md", "copilot-instructions.md", "claude.local.md",
})
_INSTRUCTION_DIRECTORIES = frozenset({
    ".claude", ".cursor", ".codex", ".gemini", ".agents", "agents", "skills", "commands", "prompts", "hooks", "rules",
    "templates", "instructions",
})
_DEPENDENCY_NAMES = frozenset({
    "package.json", "package-lock.json", "npm-shrinkwrap.json", "yarn.lock", "pnpm-lock.yaml", "bun.lock", "bun.lockb",
    "pipfile", "pipfile.lock", "poetry.lock", "uv.lock", "pyproject.toml", "setup.py", "setup.cfg", "go.mod", "go.sum",
    "cargo.toml", "cargo.lock", "gemfile", "gemfile.lock", "composer.json", "composer.lock", "pom.xml", "build.gradle",
    "build.gradle.kts", "packages.lock.json", "constraints.txt", ".gitmodules",
})
_BUILD_NAMES = frozenset({
    "dockerfile", "containerfile", "makefile", "gnumakefile", "cmakelists.txt", "docker-compose.yml",
    "docker-compose.yaml", "compose.yml", "compose.yaml", ".gitattributes",
})
_INTERFACE_SUFFIXES = (".proto", ".graphql", ".gql", ".thrift", ".avsc", ".wsdl", ".xsd")
_INTERFACE_WORDS = frozenset({"openapi", "swagger"})
_PIPELINE_NAMES = frozenset({
    ".gitlab-ci.yml", ".travis.yml", "jenkinsfile", "azure-pipelines.yml", "bitbucket-pipelines.yml", "codeowners",
    "dependabot.yml", "renovate.json",
})
_PIPELINE_PLACES = (".github/workflows/", ".github/actions/", ".circleci/", ".buildkite/")
_INFRASTRUCTURE_SUFFIXES = (".tf", ".tfvars", ".hcl", ".bicep")
_INFRASTRUCTURE_WORDS = frozenset({"terraform", "helm", "kubernetes", "k8s", "ansible", "pulumi", "infra"})
_SECRET_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".jks", ".keystore")
_SECRET_NAMES = frozenset({".npmrc", ".netrc", ".pypirc", ".htpasswd", "id_rsa", "id_ed25519"})

_SECURITY_PATH = frozenset({
    "auth", "authn", "authz", "authentication", "authorization", "login", "logout", "signin", "signup", "session",
    "sessions", "oauth", "oauth2", "oidc", "saml", "sso", "jwt", "mfa", "otp", "totp", "password", "passwords",
    "passwd", "credential", "credentials", "secret", "secrets", "token", "tokens", "crypto", "cryptography", "encrypt",
    "encryption", "decrypt", "decryption", "signing", "signature", "certificate", "certificates", "tls", "ssl",
    "security", "permission", "permissions", "acl", "rbac", "csrf", "cors", "sandbox", "privilege", "privileges",
    "sanitize", "sanitizer", "iam", "firewall", "vault", "keyring", "access", "admin",
})
_PAYMENT_PATH = frozenset({
    "payment", "payments", "payout", "payouts", "billing", "invoice", "invoices", "checkout", "refund", "refunds",
    "charge", "charges", "stripe", "paypal", "subscription", "subscriptions", "wallet", "payroll", "ledger",
})
_DATA_PATH = frozenset({
    "migration", "migrations", "migrate", "backup", "backups", "restore", "purge", "wipe", "erase", "retention",
    "delete", "deletion", "truncate", "alembic", "flyway", "liquibase",
})
_SECURITY_WORDS = frozenset({
    "password", "passwords", "passwd", "passphrase", "credential", "credentials", "secret", "secrets", "bearer",
    "authorize", "authorized", "authorization", "authorise", "authorised", "authorisation", "authenticate",
    "authenticated", "authentication", "permission", "permissions", "privilege", "privileges", "csrf", "xsrf", "jwt",
    "oauth", "saml", "hmac", "encrypt", "encrypted", "encryption", "decrypt", "decrypted", "decryption", "cipher",
    "bcrypt", "scrypt", "argon2", "pbkdf2", "chmod", "chown", "setuid", "sudo", "cors", "login", "logout", "signin", "signup", "auth",
    "authn", "authz", "apikey", "signature", "admin", "administrator", "rbac",
})
_SECURITY_PHRASES = (
    "api key", "private key", "access key", "access token", "auth token", "refresh token", "session token", "api token",
    "id token", "is admin", "set cookie", "session id",
)
_PAYMENT_WORDS = frozenset({
    "payment", "payments", "billing", "invoice", "invoices", "refund", "refunds", "payout", "payouts", "stripe",
    "paypal", "checkout", "iban", "charge", "charges",
})
_PAYMENT_PHRASES = ("credit card", "card number", "charge customer")
_CONCURRENCY_WORDS = frozenset({
    "threading", "multiprocessing", "mutex", "semaphore", "deadlock", "atomic", "synchronized", "goroutine",
})
_DATA_LINE = re.compile(
    r"\b(?:drop\s+(?:table|database|schema|column|index)|truncate\s+(?:table\s+)?\w|delete\s+from|alter\s+table|"
    r"rmtree|rmdir|removedirs|unlink|unlinksync|rmsync|mkfs)\b"
    r"|\bos\.remove\b|\brm\s+(?:-\w*[rf]|--(?:recursive|force))|\b(?:deletemany|delete_many|drop_all|dropdatabase|flushall)\b"
    r"|--force\b|\.delete\s*\(|\bfs(?:\.?promises)?\.rm\b|\bupdate\s+\S+(?:\s+(?:as\s+)?\w+)?\s+set\b",
    re.IGNORECASE,
)
_EXECUTION_LINE = re.compile(
    r"(?:(?<![.\w])|\b(?:window|globalthis|global|self)\.)(?:eval|exec)\s*\(|\bos\.(?:system|popen|exec\w+|spawn\w+)\b|\bsubprocess\b|\bshell\s*=\s*true\b"
    r"|\bchild_process\b|\bpickle\.loads?\b|\byaml\.(?:unsafe_)?load\s*\(|\binnerhtml\b|\bdangerouslysetinnerhtml\b"
    r"|\bverify\s*=\s*false\b|\brejectunauthorized\b|\b__import__\b|\bnew\s+function\s*\(",
    re.IGNORECASE,
)
#: How a function, a method or a class begins in the common languages, on its first line.
_DEFINITION = re.compile(
    r"^\s*(?:"
    r"(?:(?:export|default|public|private|protected|internal|static|final|abstract|async|override|pub)\s+)*"
    r"(?:def|function|func|fn|fun|class|struct|interface|impl|trait|sub|module|procedure|object|enum)\b"
    r"|(?:public|private|protected|internal|static)\s[^;=]*\([^;]*$"
    r"|(?:(?:export|const|let|var|this\.|static|async)\s*)*[\w$.]+\s*[:=]\s*(?:async\s*)?"
    r"(?:function\b|\([^)]*\)[^=]*=>|\w+\s*=>))"
)
#: What begins a block with a brace and defines nothing.
_CONTROL = re.compile(
    r"^[}\s]*(?:if|else|elif|for|foreach|while|switch|catch|do|try|finally|return|with|using|lock|synchronized)\b"
)
#: A longer line begins no definition a person wrote.
_LONGEST_DEFINITION = 400
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_NO_WORD = re.compile(r"[^A-Za-z0-9]+")
_HUNK = re.compile(r"^@@ -\d+(?:,(\d+))? \+\d+(?:,(\d+))? @@")

_REGULAR = ("100644", "100755")
_ABSENT = "000000"


@dataclass
class ChangedFile:
    """One file of a change as Git reports it."""

    path: str
    #: ``A``, ``D``, ``M`` or ``T`` (the type changed).
    status: str
    old_mode: str
    new_mode: str
    #: The added and removed lines without their mark.
    lines: list[str] = field(default_factory=list)
    #: Whether Git showed the content of the change as text.
    shown: bool = True
    #: The definitions (a function, a class) the changed lines stand in, as far as the patch shows them.
    inside: list[str] = field(default_factory=list)


class Unreadable(ValueError):
    """The facts of a change do not fit together, so nothing is concluded from them."""


def _words(text: str) -> list[str]:
    return [word for word in _NO_WORD.sub(" ", _CAMEL.sub(" ", text)).lower().split(" ") if word]


def _depth(line: str) -> int:
    line = line.expandtabs(4)
    return len(line) - len(line.lstrip())


def _begins(line: str) -> bool:
    """Whether a line begins a definition: by its first words, or as a method or a callback that opens a block."""
    if len(line) > _LONGEST_DEFINITION:
        return False
    if _DEFINITION.match(line):
        return True
    text = line.strip()
    if not text.endswith("{") or ";" in text or _CONTROL.match(text):
        return False
    return text[:-1].rstrip().endswith("=>") or 0 < text.find("(") < text.rfind(")")


def _follow(inside: list[tuple[int, str]], line: str) -> None:
    """Keep the open definitions while the lines of a file go by, by their indentation.

    A definition ends where another one begins at its depth or above, or at
    a closing brace. Other lines at its depth do not end it: a text that is
    not indented, inside a function, would hide what the rest belongs to.
    """
    text = line.strip()
    if not text:
        return
    begins = _begins(line)
    if begins or text.startswith("}"):
        depth = _depth(line)
        while inside and inside[-1][0] >= depth:
            inside.pop()
        if begins:
            inside.append((depth, text))


def parse(raw: str, patch: str) -> list[ChangedFile]:
    """The changed files with their changed lines, from ``diff --raw -z`` and ``diff --patch`` of the same commits.

    The lines of a patch are walked by the counts of its hunks, so a changed
    line that looks like the header of a file is never taken for one.
    :class:`Unreadable` when the two do not name the same number of changes.
    """
    parts = raw.split("\0")
    if parts and parts[-1] == "":
        parts.pop()
    if len(parts) % 2:
        raise Unreadable("the list of changed files is not complete")
    files: list[ChangedFile] = []
    sections: list[ChangedFile] = []
    for meta, path in zip(parts[::2], parts[1::2]):
        fields = meta.split(" ")
        if len(fields) != 5 or not fields[0].startswith(":") or fields[4][:1] not in ("A", "D", "M", "T") or not path:
            raise Unreadable("a changed file is not in the expected form")
        item = ChangedFile(path, fields[4][0], fields[0][1:], fields[1])
        files.append(item)
        # A file whose type changed is shown as one removed and one added.
        sections += [item, item] if item.status == "T" else [item]
    position = -1
    old = new = 0
    header = False
    inside: list[tuple[int, str]] = []  # the definitions that are open, each with its indentation
    for line in patch.split("\n"):
        if old > 0 or new > 0:
            mark = line[:1]
            _follow(inside, line[1:])
            if mark in ("+", "-") and line[1:].strip():
                known = sections[position].inside
                known += [text for depth, text in inside if depth < _depth(line[1:]) and text not in known]
            if mark == "+":
                new -= 1
                sections[position].lines.append(line[1:])
            elif mark == "-":
                old -= 1
                sections[position].lines.append(line[1:])
            elif mark == " " or line == "":  # Git may be set to write an empty context line bare
                old, new = old - 1, new - 1
            elif mark != "\\":
                raise Unreadable("a hunk of the patch is not complete")
            if old < 0 or new < 0:
                raise Unreadable("a hunk of the patch does not match its counts")
            continue
        if line.startswith("diff --git "):
            position, header = position + 1, True
            if position >= len(sections):
                raise Unreadable("the patch names more files than changed")
            continue
        hunk = _HUNK.match(line)
        if hunk is not None:
            if position < 0:
                raise Unreadable("the patch begins with a hunk")
            old, new = (int(count) if count is not None else 1 for count in hunk.groups())
            header = False
            # Without the whole file Git's own guess heads the hunk: the nearest line that is not indented.
            inside = [(0, line[hunk.end():].strip())] if line[hunk.end():].strip() else []
        elif not header and line not in ("", "\\ No newline at end of file"):
            # After its hunks a file has nothing more to say: this line is content the counts did not cover.
            raise Unreadable("the patch holds a line outside its hunks")
        elif position >= 0 and (line.startswith("Binary files ") or line.startswith("GIT binary patch")):
            sections[position].shown = False
    if old or new or position + 1 != len(sections):
        raise Unreadable("the patch does not name every changed file")
    return files


def _documentation(parts: list[str], name: str) -> bool:
    if name in _INSTRUCTION_NAMES or any(part in _INSTRUCTION_DIRECTORIES for part in parts[:-1]):
        return False
    stem, _, suffix = name.rpartition(".")
    if name.endswith(_DOC_SUFFIXES):
        return True
    in_docs = any(part in _DOC_DIRECTORIES for part in parts[:-1])
    if suffix == "txt" and stem:
        return (in_docs or len(parts) == 1 and stem in _DOC_NAMES) and not (
            _dependencies(parts, name) or name in _BUILD_NAMES)
    return name in _DOC_NAMES and (in_docs or len(parts) == 1) or in_docs and name.endswith(_IMAGE_SUFFIXES)


def _dependencies(parts: list[str], name: str) -> bool:
    listed = name.startswith(("requirements", "constraints")) or "requirements" in parts[:-1]
    return name in _DEPENDENCY_NAMES or listed and name.endswith((".txt", ".in"))


def _subjects(line: str) -> tuple[set[str], set[str]]:
    """Whether a line is about access or payments, and its words."""
    there, spaced = _known(line)
    found = set()
    if there & _SECURITY_WORDS or _names(_SECURITY_PHRASES, spaced):
        found.add("security_content")
    if there & _PAYMENT_WORDS or _names(_PAYMENT_PHRASES, spaced):
        found.add("payment_content")
    return found, there


def _known(text: str) -> tuple[set[str], str]:
    """The words of a line or a path, also without a number at their end and without a plural s, and as one text."""
    words = _words(text)
    bare = [word.rstrip("0123456789") or word for word in words]
    single = {word[:-1] for word in bare if len(word) > 3 and word.endswith("s")}
    return {*words, *bare, *single}, " " + " ".join(bare) + " "


def _names(phrases: tuple[str, ...], spaced: str) -> bool:
    return any(f" {phrase} " in spaced or f" {phrase}s " in spaced for phrase in phrases)


def _of_file(item: ChangedFile) -> set[str]:
    """The codes of the reasons one file gives."""
    path = item.path.replace("\\", "/")
    lower = path.lower()
    parts = lower.split("/")
    name = parts[-1]
    modes = [mode for mode in (item.old_mode, item.new_mode) if mode != _ABSENT]
    special = any(mode not in _REGULAR for mode in modes) or (
        item.new_mode == "100755" and item.old_mode != "100755"
    )
    pipeline = any(place in "/" + lower for place in ("/" + known for known in _PIPELINE_PLACES))
    program = pipeline or "100755" in modes or any(line.startswith("#!") for line in item.lines)
    if not special and not program and _documentation(parts, name):
        return {"documentation"}
    prose = name.endswith(_DOC_SUFFIXES)
    found: set[str] = {"instructions" if prose or name in _INSTRUCTION_NAMES else "code"}
    if special:
        found.add("file_mode")
    # A name in a path says at least as much as the same word in a line.
    words, spaced = _known(path)
    if words & (_SECURITY_PATH | _SECURITY_WORDS) or _names(_SECURITY_PHRASES, spaced):
        found.add("security_path")
    if words & (_PAYMENT_PATH | _PAYMENT_WORDS) or _names(_PAYMENT_PHRASES, spaced):
        found.add("payment_path")
    if words & _DATA_PATH or name.endswith(".sql"):
        found.add("data_path")
    if name.replace(".yaml", ".yml") in _PIPELINE_NAMES or pipeline:
        found.add("pipeline")
    if name.endswith(_INFRASTRUCTURE_SUFFIXES) or words & _INFRASTRUCTURE_WORDS:
        found.add("infrastructure")
    if name.endswith(_SECRET_SUFFIXES) or name in _SECRET_NAMES or name.endswith(".env") or name.startswith(".env."):
        found.add("secret_file")
    if _dependencies(parts, name):
        found.add("dependencies")
    if name in _BUILD_NAMES or name.startswith("dockerfile."):
        found.add("build")
    if name.endswith(_INTERFACE_SUFFIXES) or words & _INTERFACE_WORDS:
        found.add("interface")
    if not item.shown and not name.endswith(_IMAGE_SUFFIXES):
        found.add("unreadable")
    for line in item.inside:
        # What a changed line is part of: one word changed in the body of a login is about the login.
        found |= _subjects(line)[0]
    for line in item.lines:
        subjects, there = _subjects(line)
        found |= subjects
        if there & _CONCURRENCY_WORDS:
            found.add("concurrency")
        if _DATA_LINE.search(line):
            found.add("data_content")
        if _EXECUTION_LINE.search(line):
            found.add("execution")
    return found


def higher(one: str, other: str) -> str:
    return max(one, other, key=RISKS.index)


def _result(level: str, reasons: list[dict[str, Any]], files: int, lines: int) -> dict[str, Any]:
    return {"risk": level, "reasons": reasons, "files": files, "lines": lines}


def unreadable() -> dict[str, Any]:
    """What a change is when its facts could not be read: sensitive, because nobody knows better."""
    return _result("sensitive", [{"code": "unreadable", "files": [], "count": 0}], 0, 0)


def classify(files: Iterable[ChangedFile]) -> dict[str, Any]:
    """The risk of a change with the reasons for exactly that risk: ``{risk, reasons, files, lines}``."""
    listed = list(files)
    if not listed:
        return unreadable()
    by_code: dict[str, list[str]] = {}
    lines = counted = 0
    for item in listed:
        codes = _of_file(item)
        lines += len(item.lines)
        if codes != {"documentation"}:
            counted += len(item.lines)
        for code in codes:
            by_code.setdefault(code, []).append(item.path)
    others = [item.path for item in listed if item.path not in by_code.get("documentation", [])]
    if counted > LARGE_LINES:
        by_code["large"] = others
    if len(others) > MANY_FILES:
        by_code["many_files"] = others
    level = RISKS[0]
    for code in by_code:
        level = higher(level, REASONS[code][0])
    reasons = [
        {"code": code, "files": sorted(set(by_code[code]))[:NAMED_FILES], "count": len(set(by_code[code]))}
        for code in REASONS if code in by_code and REASONS[code][0] == level
    ]
    return _result(level, reasons, len(listed), lines)


def of_change(raw: str, patch: str) -> dict[str, Any]:
    """The risk of the change two Git reads describe; what does not fit together is ``sensitive``."""
    try:
        return classify(parse(raw, patch))
    except Unreadable:
        return unreadable()


__all__ = ["ChangedFile", "REASONS", "RISKS", "Unreadable", "classify", "higher", "of_change", "parse", "unreadable"]

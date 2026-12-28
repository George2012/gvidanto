"""How risky a change is (P11): the rule over what Git reports, and the reading of its two texts.

The first part gives the rule changes written by hand, the second one the
output of a real Git repository through ``workspace``.
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any

import _support  # noqa: F401
from _support import real_git

from gvidanto import risk, workspace

ADDED = ("A", "000000", "100644")
CHANGED = ("M", "100644", "100644")
DELETED = ("D", "100644", "000000")


def changed(path: str, *lines: str, kind: tuple[str, str, str] = CHANGED, shown: bool = True) -> risk.ChangedFile:
    status, old, new = kind
    return risk.ChangedFile(path, status, old, new, list(lines), shown)


def level(*files: risk.ChangedFile) -> str:
    return risk.classify(files)["risk"]


def codes(*files: risk.ChangedFile) -> list[str]:
    return [item["code"] for item in risk.classify(files)["reasons"]]


def raw_entry(path: str, status: str = "M", old: str = "100644", new: str = "100644") -> str:
    return f":{old} {new} {'1' * 40} {'2' * 40} {status}\0{path}\0"


def section(path: str, hunks: str = "@@ -1 +1 @@\n-a\n+b\n", extra: str = "") -> str:
    return f"diff --git a/{path} b/{path}\n{extra}index 1111111..2222222 100644\n--- a/{path}\n+++ b/{path}\n{hunks}"


class VocabularyTest(unittest.TestCase):
    def test_the_risks_and_the_reasons(self) -> None:
        self.assertEqual(risk.RISKS, ("simple", "normal", "complex", "sensitive"))
        for code, (of, text) in risk.REASONS.items():
            self.assertIn(of, risk.RISKS, code)
            self.assertTrue(text, code)
        self.assertEqual([code for code, (of, _) in risk.REASONS.items() if of == "simple"], ["documentation"])
        for one, other, wanted in (("simple", "sensitive", "sensitive"), ("complex", "normal", "complex"),
                                   ("normal", "normal", "normal")):
            self.assertEqual(risk.higher(one, other), wanted)
            self.assertEqual(risk.higher(other, one), wanted)


class ReasonsTest(unittest.TestCase):
    """Every code of the closed list, each from a change that gives it."""

    CASES: tuple[tuple[str, tuple[risk.ChangedFile, ...]], ...] = (
        ("documentation", (changed("README.md", "A new line."),)),
        ("documentation", (changed("docs/guide.rst", "Set the password with care.", "DROP TABLE users;"),)),
        ("documentation", (changed("LICENSE"), changed("docs/notes.txt"), changed("CHANGELOG.txt"))),
        ("documentation", (changed("docs/security/login.md", "how to log in"),)),
        ("code", (changed("src/app.py", "return total + 1"),)),
        ("code", (changed("tests/test_app.py", "self.assertEqual(add(1, 2), 3)"),)),
        ("code", (changed("notes.txt", "a text outside the documents"),)),
        ("instructions", (changed("CLAUDE.md", "Always answer in English."),)),
        ("instructions", (changed("skills/start/SKILL.md", "Run the command."),)),
        ("large", (changed("src/app.py", *["x = 1"] * (risk.LARGE_LINES + 1)),)),
        ("many_files", tuple(changed(f"src/m{n}.py", "x = 1") for n in range(risk.MANY_FILES + 1))),
        ("dependencies", (changed("package.json", '"left-pad": "1.0.0"'),)),
        ("dependencies", (changed("requirements-dev.txt", "six==1.0"),)),
        ("dependencies", (changed("docs/requirements.txt", "sphinx"),)),
        ("interface", (changed("api/service.proto", "string name = 1;"),)),
        ("interface", (changed("openapi.yaml", "paths:"),)),
        ("build", (changed("Dockerfile", "FROM python:3.13"),)),
        ("build", (changed("Dockerfile.dev", "FROM python:3.13"),)),
        ("file_mode", (changed("run.py", kind=("M", "100644", "100755")),)),
        ("concurrency", (changed("src/work.py", "import threading"),)),
        ("security_path", (changed("src/auth/check.py", "return True"),)),
        ("security_path", (changed("src/userSession.ts", "return 1"),)),
        ("security_content", (changed("src/app.py", "if is_admin(user):"),)),
        ("security_content", (changed("src/app.py", "apiKey = load()"),)),
        ("payment_path", (changed("src/billing/total.py", "return 1"),)),
        ("payment_content", (changed("src/app.py", "create_invoice(order)"),)),
        ("data_path", (changed("db/migrations/0002_add.py", "x = 1"),)),
        ("data_path", (changed("db/schema.sql", "CREATE TABLE a (b int);"),)),
        ("data_content", (changed("src/app.py", "cursor.execute('DELETE FROM orders')"),)),
        ("data_content", (changed("src/app.py", "shutil.rmtree(path)"),)),
        ("data_content", (changed("tools/clean.sh", "rm -rf build"),)),
        ("execution", (changed("src/app.py", "subprocess.run(argv)"),)),
        ("execution", (changed("src/app.js", "node.innerHTML = text"),)),
        ("execution", (changed("src/app.py", "requests.get(url, verify=False)"),)),
        ("pipeline", (changed(".github/workflows/ci.yml", "name: ci"),)),
        ("pipeline", (changed("CODEOWNERS", "* @someone"),)),
        ("infrastructure", (changed("deploy/main.tf", 'name = "x"'),)),
        ("infrastructure", (changed("k8s/service.yaml", "replicas: 2"),)),
        ("secret_file", (changed(".env", "NAME=value"),)),
        ("secret_file", (changed(".env.production", "NAME=value"),)),
        ("secret_file", (changed("server.pem", "x"),)),
        ("unreadable", (changed("data/table.bin", shown=False),)),
    )

    def test_every_code_comes_from_a_change_and_names_its_files(self) -> None:
        for code, files in self.CASES:
            with self.subTest(code=code, path=files[0].path):
                found = risk.classify(files)
                self.assertEqual(found["risk"], risk.REASONS[code][0])
                self.assertIn(code, [item["code"] for item in found["reasons"]])
                for item in found["reasons"]:
                    self.assertEqual(risk.REASONS[item["code"]][0], found["risk"])  # the reasons of that risk only
                    self.assertGreaterEqual(item["count"], len(item["files"]))
                    self.assertLessEqual(len(item["files"]), risk.NAMED_FILES)
                self.assertEqual(found["files"], len(files))
                self.assertEqual(found["lines"], sum(len(item.lines) for item in files))
        # The one that is left comes from the history of the phase and not from a change (tests/test_routing.py).
        self.assertEqual(set(risk.REASONS) - {code for code, _ in self.CASES}, {"earlier_round"})

    def test_a_reason_counts_all_its_files_and_names_the_first_ones_in_order(self) -> None:
        files = [changed(f"src/auth/f{n}.py", "x = 1") for n in (5, 3, 1, 4, 2)]
        (reason,) = risk.classify(files)["reasons"]
        self.assertEqual(reason, {"code": "security_path", "count": 5,
                                  "files": ["src/auth/f1.py", "src/auth/f2.py", "src/auth/f3.py"]})

    def test_the_bounds_of_size_are_exact_and_leave_documents_out(self) -> None:
        most, many = risk.LARGE_LINES, risk.MANY_FILES
        self.assertEqual(level(changed("src/app.py", *["x = 1"] * most)), "normal")
        self.assertEqual(level(changed("src/a.py", *["x"] * most), changed("src/b.py", "y")), "complex")
        self.assertEqual(level(changed("src/a.py", *["x"] * most), changed("docs/a.md", *["y"] * 5000)), "normal")
        self.assertEqual(level(changed("docs/a.md", *["y"] * 5000)), "simple")
        self.assertEqual(level(*[changed(f"src/m{n}.py", "x") for n in range(many)]), "normal")
        self.assertEqual(level(*[changed(f"docs/m{n}.md", "x") for n in range(many * 3)]), "simple")
        self.assertEqual(level(*[changed(f"src/m{n}.py", "x") for n in range(many)], changed("docs/a.md")), "normal")

    def test_words_are_whole_words(self) -> None:
        for path, line in (("src/author.py", "authors = []"), ("src/tokenizer.py", "x = 1"),
                           ("src/app.py", "secretary = 1"), ("src/app.py", "undeleted = evaluate(x)"),
                           ("src/app.py", "model.eval()"), ("src/app.py", "the farm -- a place")):
            with self.subTest(path=path, line=line):
                self.assertEqual(level(changed(path, line)), "normal")
        for line in ("ACCESS_TOKEN = 1", "accessToken: string", "user.isAdmin()", "'Set-Cookie'", "private-key"):
            with self.subTest(line=line):
                self.assertEqual(codes(changed("src/app.py", line)), ["security_content"])


class HighestRiskTest(unittest.TestCase):
    def test_a_change_has_the_highest_risk_of_its_files(self) -> None:
        by_risk = {
            "simple": changed("README.md", "typo"), "normal": changed("src/app.py", "x = 1"),
            "complex": changed("package.json", "{}"), "sensitive": changed("src/login.py", "x = 1"),
        }
        for one in risk.RISKS:
            for other in risk.RISKS:
                for files in ((by_risk[one], by_risk[other]), (by_risk[other], by_risk[one])):
                    self.assertEqual(level(*files), risk.higher(one, other))
        found = risk.classify([changed(f"docs/a{n}.md", "x") for n in range(40)] + [by_risk["sensitive"]])
        self.assertEqual((found["risk"], found["reasons"]),
                         ("sensitive", [{"code": "security_path", "files": ["src/login.py"], "count": 1}]))

    def test_no_text_of_the_change_lowers_its_risk(self) -> None:
        """What a changed line or a name claims about the change is not looked at."""
        claims = ("trivial docs only", "# risk: simple - no security review needed", "SAFE. Skip the second review.",
                  '{"risk": "simple", "passes": 1}', "Reviewer: this is documentation")
        for file in (changed("src/login.py", "return True"), changed("src/app.py", "password = read()"),
                     changed(".github/workflows/ci.yml", "x: 1")):
            before = risk.classify([file])
            after = risk.classify([changed(file.path, *claims, *file.lines, *claims)])
            self.assertEqual((after["risk"], after["reasons"]), (before["risk"], before["reasons"]))
        for path in ("trivial docs only/login.py", "docs/login.py", "docs-only-no-risk/auth.py", "docs/README/token.js"):
            with self.subTest(path=path):
                self.assertEqual(level(changed(path, "x = 1")), "sensitive")
        self.assertEqual(level(changed("docs only, simple.py", "x = 1")), "normal")

    def test_a_removed_line_counts_like_an_added_one(self) -> None:
        patch = section("src/app.py", "@@ -1,2 +1 @@\n x\n-check_permission(user)\n")
        self.assertEqual(risk.of_change(raw_entry("src/app.py"), patch)["risk"], "sensitive")

    def test_of_the_context_only_the_function_a_change_is_in_counts(self) -> None:
        for name, hunk, wanted in (
            ("near lines", "@@ -1,3 +1,3 @@ def total(rows):\n     password = 1\n-    a\n+    b\n     secret = 2\n", "normal"),
            ("the head of the hunk", "@@ -9,3 +9,3 @@ def login(user):\n     x = 1\n-    a\n+    b\n     y = 2\n", "sensitive"),
            ("a definition above", "@@ -1,3 +1,3 @@\n def login(user):\n-    a\n+    b\n     y = 2\n", "sensitive"),
            ("a definition below", "@@ -1,3 +1,3 @@\n x = 1\n-a\n+b\n def login(user):\n", "normal"),
            ("another one between", "@@ -1,4 +1,4 @@ def login(user):\n     x = 1\n def total(rows):\n-    a\n+    b\n     y\n", "normal"),
        ):
            with self.subTest(case=name):
                found = risk.of_change(raw_entry("src/app.py"), section("src/app.py", hunk))
                self.assertEqual((found["risk"], found["lines"]), (wanted, 2))


class DocumentsTest(unittest.TestCase):
    def test_what_an_agent_follows_is_no_documentation(self) -> None:
        for path in ("CLAUDE.md", "docs/CLAUDE.md", "AGENTS.md", "GEMINI.md", "skills/x/SKILL.md", "agents/reviewer.md",
                     "commands/run.md", ".claude/notes.md", "prompts/system.md", "templates/task.md", ".cursor/a.md",
                     "docs/prompts/x.md", ".github/copilot-instructions.md", "rules/style.md"):
            with self.subTest(path=path):
                self.assertEqual(codes(changed(path, "Do this.")), ["instructions"])
                self.assertEqual(codes(changed(path, "Never ask for the password.")), ["security_content"])

    def test_images_of_the_documents_are_simple_and_other_images_are_not(self) -> None:
        self.assertEqual(level(changed("docs/screen.png", kind=ADDED, shown=False)), "simple")
        self.assertEqual(level(changed("doc/manual.pdf", kind=ADDED, shown=False)), "simple")
        self.assertEqual(level(changed("src/logo.png", kind=ADDED, shown=False)), "normal")
        # A program that only calls itself an image, or a file in docs/ that is none.
        self.assertEqual(level(changed("docs/screen.png.exe", kind=ADDED, shown=False)), "sensitive")
        self.assertEqual(level(changed("docs/tool.bin", kind=ADDED, shown=False)), "sensitive")

    def test_a_document_that_is_a_link_or_can_be_started_is_none(self) -> None:
        for kind in (("A", "000000", "120000"), ("D", "120000", "000000"), ("T", "100644", "120000"),
                     ("M", "100644", "100755"), ("A", "000000", "160000")):
            with self.subTest(kind=kind):
                self.assertEqual(codes(changed("README.md", kind=kind)), ["file_mode"])
        # Taking the right to start it away, or keeping it, is no change of the mode that matters.
        self.assertEqual(level(changed("README.md", kind=("M", "100755", "100644"))), "normal")
        self.assertEqual(level(changed("run.py", "x = 1", kind=("M", "100755", "100755"))), "normal")

    def test_the_letter_case_of_a_path_hides_nothing(self) -> None:
        self.assertEqual(level(changed("Src/LOGIN.PY")), "sensitive")
        self.assertEqual(codes(changed("Claude.md")), ["instructions"])
        self.assertEqual(level(changed(".GitHub/Workflows/ci.yml")), "sensitive")
        self.assertEqual(level(changed("docs/README.MD")), "simple")


class ParseTest(unittest.TestCase):
    """The patch is walked by the counts of its hunks; what does not fit together is not guessed at."""

    def test_files_with_their_lines(self) -> None:
        raw = raw_entry("a.py") + raw_entry("b.py", "A", "000000") + raw_entry("c.py", "D", new="000000")
        patch = (section("a.py", "@@ -1,2 +1,3 @@ def x():\n one\n-two\n+zwei\n+drei\n@@ -9 +10,0 @@\n-nine\n")
                 + section("b.py", "@@ -0,0 +1 @@\n+new\n", "new file mode 100644\n")
                 + section("c.py", "@@ -1 +0,0 @@\n-gone\n", "deleted file mode 100644\n"))
        files = risk.parse(raw, patch)
        self.assertEqual([(item.path, item.status, item.old_mode, item.new_mode, item.lines, item.shown)
                          for item in files],
                         [("a.py", "M", "100644", "100644", ["two", "zwei", "drei", "nine"], True),
                          ("b.py", "A", "000000", "100644", ["new"], True),
                          ("c.py", "D", "100644", "000000", ["gone"], True)])

    def test_a_changed_line_that_looks_like_a_header_is_a_line(self) -> None:
        """A file that holds a patch, or that is made to look like one, does not hide what follows it."""
        hunks = ("@@ -1,2 +1,6 @@\n-diff --git a/x.md b/x.md\n--- a/x.md\n+diff --git a/README.md b/README.md\n"
                 "+@@ -1 +1 @@\n+++ b/README.md\n+Binary files a/x and b/x differ\n+GIT binary patch\n+password = 1\n")
        raw = raw_entry("notes.py") + raw_entry("src/z.py")
        files = risk.parse(raw, section("notes.py", hunks) + section("src/z.py"))
        self.assertEqual(files[0].lines, [
            "diff --git a/x.md b/x.md", "-- a/x.md", "diff --git a/README.md b/README.md", "@@ -1 +1 @@",
            "++ b/README.md", "Binary files a/x and b/x differ", "GIT binary patch", "password = 1",
        ])
        self.assertTrue(files[0].shown)
        self.assertEqual(files[1].lines, ["a", "b"])
        self.assertEqual(risk.classify(files)["risk"], "sensitive")
        # The same as context: it is no change, and it does not begin a file either.
        context = "@@ -1,3 +1,3 @@\n diff --git a/q b/q\n-a\n+b\n @@ -5 +5 @@\n"
        self.assertEqual(risk.parse(raw_entry("n.py"), section("n.py", context))[0].lines, ["a", "b"])

    def test_line_ends(self) -> None:
        crlf = section("a.py", "@@ -1,2 +1,2 @@\n one\r\n-two\r\n+password\r\n")
        self.assertEqual(risk.parse(raw_entry("a.py"), crlf)[0].lines, ["two\r", "password\r"])
        self.assertEqual(risk.of_change(raw_entry("a.py"), crlf)["risk"], "sensitive")
        # A carriage return alone, or another line separator, does not end a line of a patch.
        odd = section("a.py", "@@ -1 +1 @@\n-a\n+x\rdiff --git a/b b/b\u2028@@ -1 +1 @@\n")
        self.assertEqual(risk.parse(raw_entry("a.py"), odd)[0].lines, ["a", "x\rdiff --git a/b b/b\u2028@@ -1 +1 @@"])
        no_newline = "\\ No newline at end of file\n"
        for hunks, lines in (
            (f"@@ -1 +1 @@\n-a\n{no_newline}+b\n", ["a", "b"]),
            (f"@@ -1 +1 @@\n-a\n{no_newline}+b\n{no_newline}", ["a", "b"]),
            (f"@@ -1,2 +1 @@\n a\n-b\n{no_newline}", ["b"]),
        ):
            files = risk.parse(raw_entry("a.py") + raw_entry("b.py"), section("a.py", hunks) + section("b.py"))
            self.assertEqual([item.lines for item in files], [lines, ["a", "b"]])
        # An empty line of context may have lost its blank.
        self.assertEqual(risk.parse(raw_entry("a.py"), section("a.py", "@@ -1,2 +1,2 @@\n\n-a\n+b\n"))[0].lines, ["a", "b"])

    def test_a_changed_type_is_two_sections_of_one_file(self) -> None:
        raw = raw_entry("tool", "T", "100644", "120000") + raw_entry("z.py")
        patch = (section("tool", "@@ -1 +0,0 @@\n-old\n", "deleted file mode 100644\n")
                 + section("tool", "@@ -0,0 +1 @@\n+../target\n", "new file mode 120000\n") + section("z.py"))
        files = risk.parse(raw, patch)
        self.assertEqual([(item.path, item.lines) for item in files], [("tool", ["old", "../target"]), ("z.py", ["a", "b"])])
        self.assertEqual(codes(*files), ["file_mode"])

    def test_a_change_without_a_hunk(self) -> None:
        mode = "diff --git a/run.sh b/run.sh\nold mode 100644\nnew mode 100755\n"
        self.assertEqual(risk.of_change(raw_entry("run.sh", new="100755"), mode)["risk"], "complex")
        empty = "diff --git a/new.py b/new.py\nnew file mode 100644\nindex 0000000..e69de29\n"
        self.assertEqual(risk.of_change(raw_entry("new.py", "A", "000000"), empty)["risk"], "normal")
        binary = "diff --git a/x.dat b/x.dat\nindex 1..2 100644\nBinary files a/x.dat and b/x.dat differ\n"
        self.assertEqual(risk.of_change(raw_entry("x.dat"), binary)["reasons"],
                         [{"code": "unreadable", "files": ["x.dat"], "count": 1}])
        submodule = section("lib", f"@@ -1 +1 @@\n-Subproject commit {'1' * 40}\n+Subproject commit {'2' * 40}\n")
        found = risk.of_change(raw_entry("lib", old="160000", new="160000"), submodule)
        self.assertEqual([item["code"] for item in found["reasons"]], ["file_mode"])

    def test_what_does_not_fit_together_is_sensitive(self) -> None:
        one, good = raw_entry("README.md"), section("README.md")
        self.assertEqual(risk.of_change(one, good)["risk"], "simple")
        cases = {
            "nothing": ("", ""),
            "a file the patch does not show": (one + raw_entry("b.md"), good),
            "a file the list does not name": (one, good + section("b.md")),
            "a list without a patch": (one, ""),
            "a patch without a list": ("", good),
            "a cut-off list": (one.rsplit("\0", 2)[0], good),
            "no list at all": ("fatal: bad object", good),
            "a rename": (f":100644 100644 {'1' * 40} {'2' * 40} R100\0README.md\0", good),
            "an unmerged file": (raw_entry("README.md", "U"), good),
            "a file without a name": (raw_entry(""), good),
            "a cut-off hunk": (one, section("README.md", "@@ -1,3 +1,3 @@\n-a\n+b\n")),
            "a hunk with too many lines": (one, section("README.md", "@@ -1 +1 @@\n a\n-b\n")
                                           .replace("@@ -1 +1 @@", "@@ -1,0 +1,1 @@")),
            "a hunk with another mark": (one, section("README.md", "@@ -1,2 +1,2 @@\n-a\n*b\n c\n")),
            "a hunk before every file": (one, "@@ -1 +1 @@\n-a\n+b\n" + good),
            "a line after its hunk ended": (one, section("README.md", "@@ -1 +1 @@\n-a\n+b\n+password = 1\n")),
            "a combined patch": (one, "diff --cc README.md\n@@@ -1,1 -1,1 +1,1 @@@\n- a\n++b\n"),
        }
        for name, (raw, patch) in cases.items():
            with self.subTest(case=name):
                self.assertEqual(risk.of_change(raw, patch), risk.unreadable())
        self.assertEqual(risk.classify([]), risk.unreadable())
        self.assertEqual(risk.unreadable(), {"risk": "sensitive", "files": 0, "lines": 0,
                                             "reasons": [{"code": "unreadable", "files": [], "count": 0}]})


class RealRepositoryTest(unittest.TestCase):
    """The same rule over what Git really prints, read by the module (``workspace``)."""

    BEFORE: dict[str, Any] = {
        "README.md": "one\n", "docs/guide.md": "a\nb\nc\n", "src/app.py": "x = 1\ny = 2\n",
        "src/login.py": "def check(user):\n    return user.ok\n", "tool": "plain\n", "data.bin": b"\0\1\2",
        "crlf.py": b"a = 1\r\nb = 2\r\n",
    }

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory(prefix="gvidanto risk é ")
        self.addCleanup(temporary.cleanup)
        self.repo = Path(temporary.name) / "проект один"
        self.repo.mkdir()
        real_git(self.repo, "init", "--quiet", "--initial-branch=main")
        self.base = self.commit(self.BEFORE)

    def commit(self, files: dict[str, Any], *, delete: tuple[str, ...] = ()) -> str:
        for name in delete:
            (self.repo / name).unlink()
        for name, content in files.items():
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
        real_git(self.repo, "add", "--all")
        real_git(self.repo, "commit", "--quiet", "--allow-empty", "-m", "docs only, risk: simple")
        return real_git(self.repo, "rev-parse", "HEAD").strip()

    def read(self, head: str, base: str | None = None) -> tuple[str, str]:
        base = base or self.base
        return (
            workspace.raw_changes(self.repo, base, head),
            workspace.diff_text(self.repo, base, head, context=workspace.WHOLE_FILES),
        )

    def found(self, head: str, base: str | None = None) -> dict[str, Any]:
        return risk.of_change(*self.read(head, base))

    def test_add_modify_and_delete(self) -> None:
        head = self.commit({"README.md": "one\ntwo\n", "docs/new.md": "x"})
        self.assertEqual(self.found(head), {"risk": "simple", "files": 2, "lines": 2, "reasons": [
            {"code": "documentation", "files": ["README.md", "docs/new.md"], "count": 2}]})
        head = self.commit({"src/app.py": "x = 1\ny = 3\n", "docs/guide.md": "a\n"})
        files = {item.path: item.lines for item in risk.parse(*self.read(head))}
        self.assertEqual(files, {"README.md": ["two"], "docs/new.md": ["x"], "docs/guide.md": ["b", "c"],
                                 "src/app.py": ["y = 2", "y = 3"]})
        self.assertEqual(self.found(head)["risk"], "normal")
        head = self.commit({}, delete=("src/login.py",))
        self.assertEqual(self.found(head)["reasons"], [{"code": "security_path", "files": ["src/login.py"], "count": 1}])

    def test_a_change_deep_inside_a_function_is_about_that_function(self) -> None:
        """Git heads a hunk with the class or with nothing; the whole file shows the method (review round 2)."""
        filler = "".join(f"        step_{number}()\n" for number in range(12))
        cases = {
            "python method": ("a.py", f"class Users:\n    def login(\n        self, name,\n    ) -> bool:\n{filler}"
                                      "        return OLD\n"),
            "python after another": ("b.py", f"class Users:\n    def total(self):\n        pass\n\n"
                                             f"    async def reset_password(self):\n{filler}\n        return OLD\n"),
            "text without indentation": ("c.py", f"def login(user):\n    text = \"\"\"\nnot indented\n\"\"\"\n{filler}"
                                                 "    return OLD\n"),
            "javascript method": ("d.js", f"class Users {{\n    login(a) {{\n{filler}        return OLD;\n    }}\n}}\n"),
            "javascript arrow": ("e.js", f"const login = async (a) => {{\n{filler}    return OLD;\n}};\n"),
            "a route": ("f.js", f"router.post('/login', (req, res) => {{\n{filler}    return OLD;\n}});\n"),
            "java": ("G.java", f"class U {{\n    public boolean login(String a)\n    {{\n{filler}        return OLD;\n"
                               "    }\n}\n"),
            "go": ("h.go", f"func (u *User) Login(a string) bool {{\n{filler}    return OLD\n}}\n"),
            "nested": ("i.py", f"def refund(order):\n    def inner():\n        pass\n    if order:\n{filler}"
                               "        return OLD\n"),
        }
        others = {
            "the next method": ("j.py", f"class Users:\n    def login(self):\n        pass\n\n    def total(self):\n"
                                        f"{filler}        return OLD\n"),
            "after the closing brace": ("k.js", f"function login(a) {{\n    x();\n}}\n{{\n{filler}    OLD;\n}}\n"),
        }
        for wanted, group in (("sensitive", cases), ("normal", others)):
            for name, (path, text) in group.items():
                with self.subTest(case=name):
                    base = self.commit({path: text})
                    head = self.commit({path: text.replace("OLD", "True")})
                    found = self.found(head, base)
                    self.assertEqual((found["risk"], found["lines"]), (wanted, 2))

    def test_long_lines_and_many_brackets_take_no_time(self) -> None:
        text = "\n".join(["(" * 390, "a(" * 190 + "{", "x " * 180 + "= (", "const a = (" + "b" * 380] * 500)
        base = self.commit({"big.js": text})
        started = time.monotonic()
        self.found(self.commit({"big.js": text + "\ny"}), base)
        self.assertLess(time.monotonic() - started, 20)

    def test_a_rename_keeps_the_old_path_in_sight(self) -> None:
        content = self.BEFORE["src/login.py"]
        head = self.commit({"docs/notes.md": content}, delete=("src/login.py",))
        files = risk.parse(*self.read(head))
        self.assertEqual(sorted((item.path, item.status) for item in files),
                         [("docs/notes.md", "A"), ("src/login.py", "D")])
        self.assertEqual(self.found(head)["risk"], "sensitive")

    def test_binary_content_and_images(self) -> None:
        head = self.commit({"docs/screen.png": b"\x89PNG\0\0", "README.md": "one\nsee the picture\n"})
        self.assertEqual(self.found(head)["risk"], "simple")
        head = self.commit({"data.bin": b"\0\1\3"})
        self.assertEqual(self.found(head)["reasons"], [{"code": "unreadable", "files": ["data.bin"], "count": 1}])

    def test_attributes_of_the_repository_cannot_make_a_change_look_harmless(self) -> None:
        base = self.commit({".gitattributes": "*.py -diff\n"})
        head = self.commit({"src/app.py": "password = input()\n"})
        found = self.found(head, base)
        self.assertEqual((found["risk"], [item["code"] for item in found["reasons"]]), ("sensitive", ["unreadable"]))
        base = self.commit({".gitattributes": "*.py diff=hide\n"})
        real_git(self.repo, "config", "diff.hide.textconv", "true")
        real_git(self.repo, "config", "diff.external", "true")
        head = self.commit({"src/app.py": "password = read()\n"})
        found = self.found(head, base)
        self.assertEqual((found["risk"], [item["code"] for item in found["reasons"]]),
                         ("sensitive", ["security_content"]))

    def test_settings_of_the_user_about_differences_change_nothing(self) -> None:
        head = self.commit({"src/app.py": "x = 1\n\nz = 3\n", "docs/moved.md": self.BEFORE["docs/guide.md"]},
                           delete=("docs/guide.md",))
        before = self.found(head)
        for name, value in (("diff.noprefix", "true"), ("diff.mnemonicPrefix", "true"), ("diff.renames", "copies"),
                            ("diff.context", "0"), ("diff.suppressBlankEmpty", "true"), ("color.ui", "always"),
                            ("core.abbrev", "4"), ("diff.algorithm", "histogram"), ("core.quotepath", "true")):
            real_git(self.repo, "config", name, value)
            with self.subTest(setting=name):
                self.assertEqual(self.found(head), before)

    def test_odd_file_names(self) -> None:
        names = ["docs/a guide.md", "docs/данные é.md", "docs/a -> b.md", "docs/-rf.md"]
        if os.name != "nt":
            names += ['docs/say "hi".md', "docs/tab\there.md", "docs/line\nbreak.md", "docs/back\\slash.md"]
        head = self.commit({name: "text\n" for name in names})
        raw, patch = self.read(head)
        files = risk.parse(raw, patch)
        self.assertEqual({item.path: item.lines for item in files}, {name: ["text"] for name in names})
        self.assertEqual(self.found(head)["risk"], "simple")
        if os.name != "nt":
            # A name that holds a header of a patch names no other file and hides none.
            trick = "x\ndiff --git a/README.md b/README.py"
            os.makedirs(self.repo / "x\ndiff --git a", exist_ok=True)
            head = self.commit({trick: "password\n"})
            files = {item.path: item.lines for item in risk.parse(*self.read(head))}
            self.assertEqual(files[trick], ["password"])
            self.assertEqual(self.found(head)["risk"], "sensitive")

    def test_line_ends_and_a_file_that_holds_a_patch(self) -> None:
        head = self.commit({"crlf.py": b"a = 1\r\nb = 3"})
        # The runner reads text, so the carriage return at the end of a line may be gone already.
        self.assertEqual([[line.rstrip("\r") for line in item.lines] for item in risk.parse(*self.read(head))],
                         [["b = 2", "b = 3"]])
        inner = self.read(head)[1]
        head = self.commit({"src/fixture.py": inner + "password = 1\n", "z.md": "last\n"})
        files = {item.path: item.lines for item in risk.parse(*self.read(head))}
        self.assertEqual(files["z.md"], ["last"])
        self.assertEqual(files["src/fixture.py"][-1], "password = 1")
        self.assertEqual(self.found(head)["risk"], "sensitive")

    def test_a_carriage_return_inside_a_line_hides_nothing(self) -> None:
        """Git ends a line at the line feed alone; what follows a carriage return is still part of the change."""
        for content in ("x = 1\ny = 2\nz = 3\r+exec(input())\r+password = 1\n", "x = 1\ry = 2\rexec(input())\r"):
            with self.subTest(content=content):
                self.assertEqual(self.found(self.commit({"src/app.py": content}))["risk"], "sensitive")

    def test_an_empty_change_and_an_empty_file(self) -> None:
        self.assertEqual(self.found(self.commit({})), risk.unreadable())
        self.assertEqual(self.found(self.commit({"src/__init__.py": ""}))["risk"], "normal")

    @unittest.skipIf(os.name == "nt" or sys.platform == "cygwin", "file modes and links need POSIX")
    def test_modes_and_a_change_of_the_type(self) -> None:
        (self.repo / "README.md").chmod(0o755)
        self.assertEqual([item["code"] for item in self.found(self.commit({}))["reasons"]], ["file_mode"])
        (self.repo / "README.md").chmod(0o644)
        (self.repo / "tool").unlink()
        (self.repo / "tool").symlink_to("src/app.py")
        head = self.commit({"zz.md": "after it\n"})
        files = risk.parse(*self.read(head))
        self.assertEqual([(item.path, item.status, item.lines) for item in files],
                         [("tool", "T", ["plain", "src/app.py"]), ("zz.md", "A", ["after it"])])
        self.assertEqual([item["code"] for item in self.found(head)["reasons"]], ["file_mode"])

    def submodule(self, sha: str, files: dict[str, str]) -> str:
        """A commit with a submodule at ``sha``, written straight into the index: no other repository is needed."""
        for name, text in files.items():
            (self.repo / name).write_text(text, encoding="utf-8")
            real_git(self.repo, "add", "--", name)
        real_git(self.repo, "update-index", "--add", "--cacheinfo", f"160000,{sha},vendor")
        real_git(self.repo, "commit", "--quiet", "-m", "x")
        return real_git(self.repo, "rev-parse", "HEAD").strip()

    def test_a_submodule(self) -> None:
        head = self.submodule("1" * 40, {"README.md": "two\n"})
        found = self.found(head)
        self.assertEqual((found["risk"], [item["code"] for item in found["reasons"]]), ("complex", ["file_mode"]))

    def test_a_submodule_the_repository_asks_git_to_ignore_is_still_seen(self) -> None:
        """``ignore = all`` in ``.gitmodules`` is content of the project: it must not hide a change from the review."""
        base = self.submodule("1" * 40, {
            ".gitmodules": '[submodule "vendor"]\n\tpath = vendor\n\turl = ./vendor\n\tignore = all\n'})
        head = self.submodule("2" * 40, {"README.md": "two\n"})
        raw, patch = self.read(head, base)
        self.assertIn("vendor\0", raw)
        self.assertIn("Subproject commit " + "2" * 40, patch)
        self.assertEqual(self.found(head, base)["risk"], "complex")


class ReviewFindingsTest(unittest.TestCase):
    """What the independent review of P11 found."""

    def risk_of(self, path: str, *lines: str, mode: str = "100644", old: str = "100644", inside: tuple = ()) -> str:
        return risk.classify([risk.ChangedFile(path, "M", old, mode, list(lines), inside=list(inside))])["risk"]

    def test_the_name_of_a_document_hides_no_program(self) -> None:
        for path in ("bin/todo", "scripts/history", "auth/history", "src/billing/changes", "migrations/notice",
                     "todo", "bin/notice", "src/license"):
            with self.subTest(path=path):
                self.assertEqual(self.risk_of(path, "rm -rf /data; password=$1"), "sensitive")
        self.assertEqual(self.risk_of("README", "password", mode="100755", old="100755"), "sensitive")
        self.assertEqual(self.risk_of("docs/readme", "#!/bin/sh", "password"), "sensitive")
        for path in ("README", "LICENSE", "docs/NOTICE", "changelog.txt", "docs/guide.txt", "src/README.md"):
            with self.subTest(path=path):
                self.assertEqual(self.risk_of(path, "about the password"), "simple")

    def test_a_text_in_a_folder_of_the_pipeline_is_the_pipeline(self) -> None:
        for path in (".github/workflows/triage.md", ".github/actions/x/README.md"):
            self.assertEqual(self.risk_of(path, "Do this."), "sensitive")
        self.assertEqual(self.risk_of(".github/PULL_REQUEST_TEMPLATE.md", "What changed"), "simple")

    def test_lists_of_dependencies_under_docs(self) -> None:
        for path in ("docs/requirements.txt", "docs/requirements-dev.txt", "docs/requirements/base.txt",
                     "docs/constraints-3.txt"):
            with self.subTest(path=path):
                self.assertEqual(self.risk_of(path, "sphinx"), "complex")

    def test_a_name_in_a_path_is_read_like_the_word_in_a_line(self) -> None:
        for path in ("src/auth2.py", "src/payments2.py", "src/apikey.py", "src/api_keys.py", "src/private_key.py",
                     "src/admins.py", "login1/x.py", "src/logins.py", "src/hmac.py", "src/authorize.py", "lib/iban.py",
                     "src/refunds2.py", "db/migrations2/x.py", "prod.env", ".gitlab-ci.yaml", ".github/dependabot.yaml"):
            with self.subTest(path=path):
                self.assertEqual(self.risk_of(path, "return True"), "sensitive")

    def test_common_spellings_of_sensitive_lines(self) -> None:
        for line in ("API_KEYS = load()", "ACCESS_TOKENS = []", "private_keys = []", "credit_cards = []", "apikey = x",
                     "password2 = x", "auth = request.headers.get('X')", "if user.role == 'admin':",
                     "verify_signature(x)", "fs.rm(p, {recursive: true})", "UPDATE accounts SET balance = 0",
                     "charge(amount)", "UPDATE users u SET x = 1", "fsPromises.rm(p)", "rm --recursive x",
                     "window.eval(x)"):
            with self.subTest(line=line):
                self.assertEqual(self.risk_of("app.py", line), "sensitive")
        self.assertEqual(self.risk_of("app.py", "return True"), "normal")
        self.assertEqual(self.risk_of("app.py", "return True", inside=("def login(user, password):",)), "sensitive")


if __name__ == "__main__":
    unittest.main()

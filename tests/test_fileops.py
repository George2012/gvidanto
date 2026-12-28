"""Renaming and deleting for the Implementer (F13): what is refused, what is done, and what is taken back."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from _engine_support import tree as tree_of

from gvidanto import fileops, workspace
from gvidanto.errors import StateError, ValidationError
from gvidanto.submissions import _relative_file

FILES = {
    "app.py": "import old\n",
    "old.py": "VALUE = 1\n",
    "data/users.csv": "name\nann\n",
    "docs/guide.md": "See [the module](../old.py) and [data](../data/users.csv).\n",
    "docs/start.md": "Go to [the guide](guide.md#one).\n",
    "legacy/one.py": "1\n",
    "legacy/two.py": "2\n",
}


def rename(path: str, to: str) -> dict[str, Any]:
    return {"op": "rename", "path": path, "to": to, "criterion": "P1-AC1"}


def delete(path: str) -> dict[str, Any]:
    return {"op": "delete", "path": path, "criterion": "P1-AC1"}


class Files(unittest.TestCase):
    def setUp(self) -> None:
        self.base = Path(tempfile.mkdtemp(prefix="gvidanto files é ")).resolve()
        self.addCleanup(workspace.remove_tree, self.base)
        self.tree, self.area = self.base / "tree", self.base / "area"
        for name, text in FILES.items():
            path = self.tree / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        self.before = tree_of(self.tree)

    def check(self, *operations: dict[str, Any], texts: Any = (), new: Any = (), tracked: Any = None) -> list[str]:
        return fileops.check(self.tree, operations, tracked=set(FILES if tracked is None else tracked), new=set(new),
                             texts=texts)


class FormTest(unittest.TestCase):
    def problems(self, value: Any) -> list[str]:
        problems: list[str] = []
        fileops.validate(value, problems, criteria=["P1-AC1"], relative=_relative_file)
        return problems

    def test_the_closed_form(self) -> None:
        problems: list[str] = []
        found = fileops.validate([rename("a\\b.py", "c/b.py"), delete("d.py")], problems, criteria=["P1-AC1"],
                                 relative=_relative_file)
        self.assertEqual((problems, found), ([], [rename("a/b.py", "c/b.py"), delete("d.py")]))
        self.assertEqual(self.problems(None), [])

    def test_ordinary_names_are_names(self) -> None:
        """A joiner belongs to some words and symbols, and a tilde to backup copies; an odd old name can be left behind."""
        self.assertEqual(self.problems([rename("a", "docs/notes~1.md"), rename("b", "docs/\u0646\u200c\u0645.md"),
                                        rename("odd: name.", "good.md"), delete("notes ")]), [])

    def test_what_is_refused(self) -> None:
        for value, part in (
            ("rm -rf .", "expected a list"), ([delete("a")] * 51, "at most 50"), (["rm a"], "whose op is"),
            ([{"op": "chmod", "path": "a", "criterion": "P1-AC1"}], "whose op is"),
            ([dict(delete("a"), force=True)], "expected exactly"), ([dict(rename("a", "b"), to=None)], ".to: expected"),
            ([delete("../a")], "relative to the work tree"), ([delete("/etc/passwd")], "relative"),
            ([delete("C:/a")], "relative"), ([delete("a/./b")], "relative"), ([delete(".git/config")], "never touched"),
            ([delete("sub/.GIT/config")], "never touched"), ([rename("a", ".gvidanto/x")], "never touched"),
            ([rename("a", "b"), delete("b")], "two operations"), ([rename("a", "A"), rename("a", "b")], "two operations"),
            ([dict(delete("a"), criterion="P9-AC1")], "criterion of this phase"),
        ):
            with self.subTest(value=str(value)[:60]):
                found = self.problems(value)
                self.assertTrue(any(part in line for line in found), found)


class CheckTest(Files):
    def test_a_deletion_needs_a_reason_in_the_plan(self) -> None:
        self.assertIn("neither the phase", self.check(delete("data/users.csv"))[0])
        self.assertIn("neither the phase", self.check(delete("old.py"), texts=["remove cold.py and old.pyc"])[0])
        self.assertEqual(self.check(delete("old.py"), texts=["old.py is gone."]), [])
        self.assertEqual(self.check(delete("legacy/one.py"), texts=["the directory legacy/ is removed"]), [])
        # What this phase added itself can go without one.
        self.assertEqual(self.check(delete("old.py"), new=["old.py"]), [])

    def test_only_tracked_plain_files_in_free_places(self) -> None:
        for operation, part in (
            (rename("none.py", "x.py"), "tracks no such file"), (rename("legacy", "x"), "tracks no such file"),
            (rename("old.py", "app.py"), "nothing is overwritten"), (rename("old.py", "app.py/x.py"), "app.py is a file"),
            (rename("old.py", "APP.py"), "only in the case"),
        ):
            with self.subTest(operation=operation):
                if operation["to"] == "APP.py" and os.path.exists(self.tree / "APP.py"):
                    part = "nothing is overwritten"
                self.assertIn(part, self.check(operation)[0])
        self.assertIn("tracks no such file", self.check(rename("old.py", "x.py"), tracked=["app.py"])[0])
        self.assertEqual(self.check(rename("old.py", "Old.py")), [])
        self.assertEqual(self.check(rename("old.py", "new/deep/old.py")), [])

    @unittest.skipIf(sys.platform == "win32", "links need a right on Windows")
    def test_no_link_is_followed(self) -> None:
        (self.base / "outside").mkdir()
        (self.base / "outside" / "x.py").write_text("x", encoding="utf-8")
        os.symlink(self.base / "outside", self.tree / "way")
        os.symlink("old.py", self.tree / "also.py")
        tracked = [*FILES, "way/x.py", "also.py"]
        self.assertIn("way is a link", self.check(delete("way/x.py"), tracked=tracked, new=tracked)[0])
        self.assertIn("way is a link", self.check(rename("old.py", "way/y.py"))[0])
        # A change of case is no way around it: the directory of the new name can be a link of its own.
        os.symlink(self.base / "outside", self.tree / "Docs")
        problems = self.check(rename("docs/guide.md", "Docs/guide.md"), tracked=[*FILES, "Docs"])
        self.assertIn("Docs is a link", problems[0])
        self.assertIn("not a file", self.check(delete("also.py"), tracked=tracked, new=tracked)[0])


class ApplyTest(Files):
    def test_all_or_none(self) -> None:
        with fileops.applied(self.tree, [rename("old.py", "lib/new.py"), delete("legacy/one.py"),
                                         delete("legacy/two.py")], self.area):
            self.assertEqual((self.tree / "lib/new.py").read_text(encoding="utf-8"), FILES["old.py"])
            self.assertFalse((self.tree / "legacy").exists())
        self.assertEqual(sorted(name for name in tree_of(self.tree) if not name.endswith("/")),
                         ["app.py", "data/users.csv", "docs/guide.md", "docs/start.md", "lib/new.py"])
        self.assertEqual(list(self.area.iterdir()), [])

    def test_an_error_in_the_block_or_in_an_operation_takes_everything_back(self) -> None:
        with self.assertRaises(ValidationError), \
                fileops.applied(self.tree, [rename("old.py", "lib/new.py"), delete("app.py")], self.area):
            raise ValidationError("no")
        self.assertEqual(tree_of(self.tree), self.before)
        with self.assertRaises(ValidationError), \
                fileops.applied(self.tree, [delete("app.py"), rename("none.py", "lib/x.py")], self.area):
            self.fail("the block was entered")
        self.assertEqual(tree_of(self.tree), self.before)
        self.assertEqual(list(self.area.iterdir()), [])

    def test_operations_that_stand_in_each_others_way_are_refused_and_change_nothing(self) -> None:
        for operations in ([rename("old.py", "d"), rename("app.py", "d/e.py")],
                           [rename("old.py", "d/e.py"), rename("app.py", "d")],
                           [rename("app.py", "z.py"), rename("old.py", "n" * 300)]):
            with self.subTest(operations=str(operations)[:80]):
                with self.assertRaises(ValidationError) as caught, fileops.applied(self.tree, operations, self.area):
                    self.fail("the block was entered")
                self.assertIn("the file system refuses rename", caught.exception.problems[0])
                self.assertEqual(tree_of(self.tree), self.before)
                self.assertEqual(list(self.area.iterdir()), [])

    def test_what_a_dead_process_left_is_taken_back(self) -> None:
        """The process dies after each of its moves in turn; the next result starts from the tree as it was."""
        operations = [rename("old.py", "lib/new.py"), delete("app.py"), rename("docs/guide.md", "docs/Guide.md")]
        real = os.rename
        for stop in range(1, 5):
            with self.subTest(stop=stop):
                count = 0

                def dying(source: Any, target: Any) -> None:
                    nonlocal count
                    count += 1
                    if count == stop:
                        raise KeyboardInterrupt
                    real(source, target)

                with self.assertRaises(KeyboardInterrupt), mock.patch.object(fileops, "undo", lambda *_: None), \
                        mock.patch.object(fileops.os, "rename", dying), \
                        fileops.applied(self.tree, operations, self.area):
                    raise KeyboardInterrupt
                self.assertTrue(fileops.undo(self.area / fileops.JOURNAL_NAME, self.tree))
                self.assertEqual(tree_of(self.tree), self.before)
                self.assertFalse(fileops.undo(self.area / fileops.JOURNAL_NAME, self.tree))

    def test_what_the_commit_would_not_show(self) -> None:
        self.assertEqual(fileops.not_recorded([rename("a.py", "b.py"), delete("c.py")], {"b.py"}), [])
        self.assertIn("would not record b.py", fileops.not_recorded([rename("a.py", "b.py")], set())[0])
        self.assertIn("still record it", fileops.not_recorded([delete("c.py")], {"c.py"})[0])
        # A disk that does not tell the case apart keeps the old name in the index.
        (only,) = fileops.not_recorded([rename("a.py", "A.py")], {"a.py"})
        self.assertIn("core.ignorecase", only)
        self.assertNotIn("lost", only)

    def test_a_damaged_journal_is_not_guessed_at(self) -> None:
        self.area.mkdir()
        (self.area / fileops.JOURNAL_NAME).write_text("{", encoding="utf-8")
        with self.assertRaises(StateError):
            fileops.undo(self.area / fileops.JOURNAL_NAME, self.tree)

    def test_a_change_of_case_only(self) -> None:
        with fileops.applied(self.tree, [rename("old.py", "Old.py")], self.area):
            self.assertIn("Old.py", os.listdir(self.tree))
            self.assertNotIn("old.py", os.listdir(self.tree))

    def test_links_that_would_lead_nowhere_and_places_that_name_the_old_path(self) -> None:
        def after(*operations: dict[str, Any]) -> tuple[list[str], list[str]]:
            gone = {item["path"] for item in operations}
            names = (set(FILES) - gone) | {item["to"] for item in operations if "to" in item}
            with self.assertRaises(ValidationError), fileops.applied(self.tree, operations, self.area):
                found.append(fileops.references(self.tree, operations, sorted(names)))
                raise ValidationError("undo")
            return found.pop()

        found: list[Any] = []
        self.assertEqual(after(rename("old.py", "new.py")), (["docs/guide.md links to old.py"], []))
        # A document that moves takes its own links along: both of them would be wrong from the new place.
        broken, _ = after(rename("docs/guide.md", "guide.md"))
        self.assertIn("docs/start.md links to docs/guide.md", broken)
        broken, _ = after(rename("docs/guide.md", "docs/more/guide.md"))
        self.assertEqual(broken, ["docs/more/guide.md links to data/users.csv", "docs/more/guide.md links to old.py",
                                  "docs/start.md links to docs/guide.md"])
        (self.tree / "app.py").write_text("open('legacy/one.py')\n", encoding="utf-8")
        self.assertEqual(after(delete("legacy/one.py")), ([], ["app.py names legacy/one.py"]))
        # A link that was broken before is no matter of the operation.
        (self.tree / "docs/start.md").write_text("[x](nowhere.md)\n", encoding="utf-8")
        self.assertEqual(after(delete("legacy/one.py"))[0], [])


if __name__ == "__main__":
    unittest.main()

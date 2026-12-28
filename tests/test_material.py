"""Tests of what the module says about files no command checks (``gvidanto.material``, F06)."""

from __future__ import annotations

import json
import struct
import tempfile
import unittest
import zlib
from pathlib import Path

import _support  # noqa: F401

from gvidanto import material

MAX = material.MAX_TEXT


def png(width: int, height: int) -> bytes:
    def chunk(name: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))

    rows = b"".join(b"\0" + b"\0" * width for _ in range(height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


JPEG = b"\xff\xd8\xff\xe0\x00\x04ab\xff\xc0\x00\x11\x08\x00\x20\x00\x40\x03" + b"\0" * 12
GIF = b"GIF89a" + struct.pack("<HH", 7, 9) + b"\0" * 6
WEBP = b"RIFF\0\0\0\0WEBPVP8X" + b"\x0a\0\0\0" + b"\0" * 4 + (99).to_bytes(3, "little") + (49).to_bytes(3, "little")


class KindTest(unittest.TestCase):
    def test_the_path_and_the_mode_decide(self) -> None:
        for kind, paths in {
            material.CODE: ("app.py", "src/index.ts", "run", "Main.java", "page.html", "schema.sql", "x.unknown", "a/b.css"),
            material.CONFIG: ("package.json", "requirements.txt", "Dockerfile", ".github/workflows/ci.yml", "app.toml",
                              "infra/main.tf", ".env.local", "settings.json", "locales/en.yml",
                              # A manifest, a list a tool reads and an instruction stay what they are wherever they lie.
                              "packages/i18n/package.json", "src/messages/tsconfig.json", "lang/package-lock.json",
                              "lang/en/tsconfig.json", ".github/workflows/locales/x.json", "conanfile.txt",
                              "meson_options.txt", "runtime.txt", "packages.txt", "notes/todo.txt", "CLAUDE.md",
                              "skills/x/SKILL.md", ".claude/agents/a.md", "messages/schema.arb", "i18n/deploy.json",
                              "docs/requirements.txt", "messages/is/package.json", "data/is.json", "app.json",
                              "locales/manifest.json", "de/app.json"),
            material.DOCS: ("README.md", "docs/a.txt", "LICENSE", "guide.rst"),
            material.TRANSLATION: ("locales/de.json", "po/de.po", "de.lproj/Localizable.strings",
                                   "i18n/messages_de.properties", "lib/l10n/app_de.arb",
                                   "locales/pt-BR/common.json", "i18n/zh_Hans.json", "locales/en/app.json",
                                   "locales/de/manifest.json"),
            material.IMAGES: ("logo.png", "docs/a.svg", "x/photo.JPG"),
            material.OTHER: ("data/table.csv", "fonts/a.woff2", ".gitignore"),
        }.items():
            for path in paths:
                with self.subTest(path=path):
                    self.assertEqual(material.kind_of(path), kind)
        for mode in ("100755", "120000", "160000"):
            self.assertEqual(material.kind_of("README.md", mode), material.CODE)

    def test_a_change_is_the_union_of_its_files(self) -> None:
        zero, one = "0" * 40, "1" * 40
        change = material.read_change(
            f":100644 100644 {zero} {one} M\0README.md\0:000000 100644 {zero} {one} A\0logo.png\0"
            f":100644 000000 {one} {zero} D\0app.py\0:100755 100644 {one} {one} M\0docs/tool.md\0"
        )
        self.assertEqual(change.kinds(), ["code", "docs", "images"])
        self.assertEqual(change.automated(), ["app.py", "docs/tool.md"])
        self.assertEqual((change.gone(), change.there("code")), ({"app.py"}, ["docs/tool.md"]))
        for bad in (":100644 100644 a b\0x\0", "x\0y\0", f":100644 100644 {zero} {one} M\0"):
            with self.assertRaises(ValueError):
                material.read_change(bad)


class RunTest(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory(prefix="gvidanto é ")
        self.addCleanup(folder.cleanup)
        self.tree, self.base = Path(folder.name) / "tree", Path(folder.name) / "base"
        self.tree.mkdir()
        self.base.mkdir()

    def write(self, name: str, content: str | bytes, root: Path | None = None) -> None:
        path = (root or self.tree) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content.encode("utf-8") if isinstance(content, str) else content)

    def faults(self, *paths: str, status: str = "M") -> list[str]:
        change = material.Change(tuple((path, status, material.kind_of(path)) for path in paths))
        found = material.run(change, self.tree, self.base)
        self.assertEqual(len(found), len(change.kinds()))
        return [line for item in found for line in item["faults"]]

    def test_the_links_and_the_structure_of_a_document(self) -> None:
        self.write("docs/other.md", "# The `other` page!\n\n## Twice\n\n## Twice\n\nUnder\n---\n<a id=\"own\"></a>\n")
        self.write("pic (1).png", png(1, 1))
        good = ("# Title\n\n[a](docs/other.md) [b](docs/other.md#the-other-page) [c](#title) [d](https://example.com/x) "
                "[e](docs/other.md#twice-1) [f](docs/other.md#under) [g](docs/other.md#own) ![h](<pic (1).png> \"t\") "
                "[i](/docs/other.md) [j](mailto:a@example.com) [k](docs) `[no](nowhere.md)`\n\n"
                "```\n[no](nowhere.md)\n# no heading\n```\n\n[ref]: docs/other.md\n")
        self.write("README.md", good)
        self.assertEqual(self.faults("README.md"), [])
        self.write("README.md", good + "[x](gone.md) [y](docs/other.md#gone) [z](#no-heading)\n\n[r]: gone.txt\n\n~~~\nopen")
        self.assertEqual(self.faults("README.md"), [
            "README.md: a code block is not closed", "README.md: the link gone.md leads to no file",
            "README.md: the link docs/other.md#gone leads to no heading",
            "README.md: the link #no-heading leads to no heading", "README.md: the link gone.txt leads to no file",
        ])
        self.write("empty.md", " \n")
        self.write("bad.md", b"\xff\xfe\xfa bad \xff")
        self.write("bad2.md", b"abc \xff")
        self.write("merge.rst", "a\n<<<<<<< ours\nb\n=======\nc\n>>>>>>> theirs\n")
        found = self.faults("empty.md", "bad2.md", "merge.rst", "missing.md")
        self.assertEqual(found, ["empty.md: is empty", "bad2.md: is not UTF-8 text",
                                 "merge.rst: holds the marks of an unresolved merge conflict",
                                 "missing.md: is no ordinary file"])

    def test_a_fault_the_base_had_is_not_one_of_the_change(self) -> None:
        self.write("README.md", "[old](gone.md)\n", self.base)
        self.write("README.md", "[old](gone.md) and more\n")
        self.assertEqual(self.faults("README.md"), [])
        self.write("README.md", "[old](gone.md) [new](gone2.md)\n")
        self.assertEqual(self.faults("README.md"), ["README.md: the link gone2.md leads to no file"])

    def test_a_removed_document_breaks_the_links_of_the_others(self) -> None:
        self.write("index.md", "[a](docs/a.md#x)\n")
        self.write("docs/b.md", "[a](a.md) [root](/docs/a.md)\n")
        self.assertEqual(self.faults("docs/a.md", status="D"), [
            "docs/b.md: the link a.md leads to a file this change removes",
            "docs/b.md: the link /docs/a.md leads to a file this change removes",
            "index.md: the link docs/a.md#x leads to a file this change removes",
        ])

    def test_translations_are_complete_and_keep_their_placeholders(self) -> None:
        self.write("locales/en.json", json.dumps({"a": "Hello {name}", "b": {"c": "%d files", "d": "{{ n }} x"}, "e": "x"}))
        self.write("locales/de.json", json.dumps({"a": "Hallo {name}", "b": {"c": "%d Dateien", "d": "{{n}} x"}, "e": "y"}))
        self.assertEqual(self.faults("locales/de.json", "locales/en.json"), [])
        self.write("locales/de.json", json.dumps({"a": "Hallo {nam}", "b": {"c": "Dateien"}, "e": " ", "z": "?"}))
        self.assertEqual(self.faults("locales/de.json"), [
            "locales/de.json: the text b.d of locales/en.json is missing",
            "locales/de.json: the text z is not in locales/en.json",
            "locales/de.json: the text a has other placeholders than locales/en.json",
            "locales/de.json: the text b.c has other placeholders than locales/en.json",
            "locales/de.json: the text e is empty",
        ])
        self.write("locales/de.json", "{\"a\": 1, \"a\": 2}")
        self.assertEqual(self.faults("locales/de.json"), ["locales/de.json: names a text twice: a"])
        self.write("locales/de.json", "{\"a\": ")
        self.assertIn("is not valid JSON", self.faults("locales/de.json")[0])

    def test_the_other_forms_of_translations(self) -> None:
        self.write("i18n/messages.properties", "# c\na = One {0}\nb: Two\\\n  lines\n")
        self.write("i18n/messages_de.properties", "a=Eins {0}\n")
        self.assertEqual(self.faults("i18n/messages_de.properties"),
                         ["i18n/messages_de.properties: the text b of i18n/messages.properties is missing"])
        self.write("en.lproj/L.strings", '/* c */\n"a" = "Hi %@";\n// d\n"b" = "x";\n')
        self.write("fr.lproj/L.strings", '"a" = "Salut";\n"b" = "y";\n')
        self.assertEqual(self.faults("fr.lproj/L.strings"),
                         ["fr.lproj/L.strings: the text a has other placeholders than en.lproj/L.strings"])
        self.write("fr.lproj/L.strings", '"a" "Salut";\n')
        self.assertIn("line 1 is no entry", self.faults("fr.lproj/L.strings")[0])
        self.write("i18n/messages_en.properties", "a = One {0}\n")
        self.write("po/de.po", 'msgid ""\nmsgstr "Language: de\\n"\n\n#, fuzzy\nmsgid "One"\nmsgstr "Eins"\n\n'
                               'msgid "Two %s"\nmsgstr "Zwei"\n\nmsgid "Three"\nmsgstr ""\n\nmsgid "%d file"\n'
                               'msgid_plural "%d files"\nmsgstr[0] "Eine Datei"\nmsgstr[1] "%d Dateien"\n')
        self.assertEqual(self.faults("po/de.po"), [
            "po/de.po: 'One' is marked fuzzy", "po/de.po: 'Two %s' has other placeholders than its original",
            "po/de.po: 'Three' has no translation"])
        self.write("l10n/app_en.arb", json.dumps({"@@locale": "en", "t": "Hi", "@t": {"description": "d"}}))
        self.write("l10n/app_de.arb", json.dumps({"@@locale": "de", "t": "Hallo"}))
        self.assertEqual(self.faults("l10n/app_de.arb"), [])

    def test_a_new_text_of_the_reference_is_missing_in_its_translations(self) -> None:
        for name in ("locales/{}.json", "locales/{}/common.json", "lib/l10n/app_{}.arb"):
            with self.subTest(name=name):
                english, german = name.format("en"), name.format("de")
                for root in (self.base, self.tree):
                    self.write(english, json.dumps({"a": "x", "old": "y"}), root)
                    self.write(german, json.dumps({"a": "z"}), root)
                self.assertEqual(self.faults(english), [])  # what was missing before is no fault of this change
                self.write(english, json.dumps({"a": "x", "old": "y", "new": "n"}))
                self.assertEqual(self.faults(english), [f"{english}: the text new is missing in {german}"])

    def test_a_file_that_breaks_its_reader_is_a_fault_and_not_a_crash(self) -> None:
        for depth in (70, 990, 5000):
            for text in ('{"a":' * depth + '"x"' + "}" * depth, '{"a":' + "[" * depth + "]" * depth + "}"):
                self.write("locales/de.json", text)
                self.write("locales/de.json", text, self.base)
                self.assertEqual(self.faults("locales/de.json"), ["locales/de.json: is nested too deeply"])
        self.write("locales/de.json", "{}")
        self.assertEqual(self.faults("locales/de.json"), ["locales/de.json: holds no text"])
        self.write("locales/de.json", "{bad")
        self.write("locales/de.json", "{bad too", self.base)
        self.assertEqual(self.faults("locales/de.json"), ["locales/de.json: is not valid JSON (line 1)"])

    def test_footnotes_and_code_blocks_in_lists(self) -> None:
        self.write("a.md", "See[^1].\n\n[^1]: Note about it.\n\n- x\n    ```\n    [a](nope.md)\n    ```\n"
                           "* y\n   ```\n   [b](nope.md)\n     ```\n- ```\n  [c](nope.md)\n  ```\n> ```\n> [d](nope.md)\n> ```\n\n[e](real-gap.md)\n")
        self.assertEqual(self.faults("a.md"), ["a.md: the link real-gap.md leads to no file"])
        # Markdown makes a link of this wherever it stands, so a program text in prose belongs between ticks.
        self.write("a.md", "Use foo[bar](baz) here, or `foo[bar](baz)`.\n")
        self.assertEqual(self.faults("a.md"), ["a.md: the link baz leads to no file"])

    def test_the_time_grows_with_the_size_and_not_with_its_square(self) -> None:
        import time

        size = 200_000
        self.write("b.md", "<a " * size)
        self.write("locales/en.json", json.dumps({"a": "x"}))
        begin = time.monotonic()
        for name, text in (
            ("a.md", "[a](b '" + " " * size + "x"), ("a.md", "`` a ` " * (size // 7)), ("a.md", "[" * size),
            ("a.md", "[ [a](" * (size // 6)), ("a.md", "[x](b.md#q) " + "<" * size), ("a.md", "# " + "[" * size),
            ("a.md", "".join(f"- [x](#entry-{n})\n" for n in range(3200)) + "".join(
                f"## Entry {n}\n\nSome text about this entry.\n\n" for n in range(3200))),
            ("a.md", "[a](" * (size // 4)), ("a.md", "# a" + " " * size + "b"),
            ("locales/de.properties", "a\\\n" * (size // 3)), ("po/de.po", 'msgid ""\n' + '"abcdefgh"\n' * (size // 11)),
            ("locales/de.json", "{" + ",".join(f'"k{n}": "v"' for n in range(size // 12)) + "}"),
            ("a.svg", "<svg " * (size // 5)), ("a.svg", "<svg viewBox=" + " " * size), ("a.svg", "<svg>" + " on" * size),
            ("locales/de.json", json.dumps({"a": "%(" * (MAX // 2)})), ("locales/de.json", json.dumps({"a": "{{ " * (MAX // 3)})),
            ("locales/de.json", json.dumps({"a": "%" + "0" * (MAX - 1)})),
        ):
            self.write(name, text)
            self.faults(name)
        self.assertLess(time.monotonic() - begin, 20)  # the patterns before took minutes; this takes about a second

    def test_images_have_the_format_of_their_name_and_a_size(self) -> None:
        for name, data, facts in (("a.png", png(3, 2), ("png", 3, 2)), ("a.jpg", JPEG, ("jpeg", 64, 32)),
                                  ("a.gif", GIF, ("gif", 7, 9)), ("a.webp", WEBP, ("webp", 100, 50))):
            with self.subTest(name=name):
                self.write(name, data)
                self.assertEqual(material.image_facts(data), facts)
                self.assertEqual(self.faults(name), [])
        change = material.Change((("a.png", "A", material.IMAGES),))
        self.assertEqual(material.run(change, self.tree, None)[0]["notes"], ["a.png: png 3 x 2"])
        self.write("b.png", GIF)
        self.write("c.png", b"text")
        self.write("d.png", png(3, 2).replace(struct.pack(">II", 3, 2), struct.pack(">II", 0, 2)))
        self.write("e.svg", '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 20"/>')
        self.write("f.svg", '<svg viewBox="0 0 1 1"><script>x()</script></svg>')
        self.assertEqual(self.faults("b.png", "c.png", "d.png", "e.svg", "f.svg"), [
            "b.png: is a gif image under the name .png", "c.png: is no image of a known format",
            "d.png: has no width or no height", "f.svg: holds a program"])

    def test_code_gets_no_result_of_the_module(self) -> None:
        change = material.Change((("app.py", "M", material.CODE), ("a.toml", "M", material.CONFIG)))
        self.assertEqual(material.run(change, self.tree, None), [])


if __name__ == "__main__":
    unittest.main()

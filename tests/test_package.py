"""The package layout, the manifest and the sources (P0-AC2, P0-AC9)."""

from __future__ import annotations

import ast
import io
import json
import re
import sys
import tempfile
import token
import tokenize
import unittest
import zlib
from pathlib import Path

import _support  # noqa: F401
from _support import ROOT

import gvidanto
from gvidanto import paths

#: The directories whose files are sources of this repository (the root files are added apart).
SOURCE_TOPS = (".claude-plugin", "agents", "docs", "gvidanto", "scripts", "skills", "templates", "tests")

FRONTMATTER = re.compile(r"\A---\n(.*?)\n---\n", re.DOTALL)

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
#: Chunks that can carry text, a time, a camera or a named profile: never in the icon (D-088).
PNG_METADATA = {b"tEXt", b"zTXt", b"iTXt", b"eXIf", b"tIME", b"iCCP"}
#: Samples per pixel by PNG colour type.
PNG_CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
#: The bit depths the PNG specification allows for each colour type.
PNG_DEPTHS = {0: {1, 2, 4, 8, 16}, 2: {8, 16}, 3: {1, 2, 4, 8}, 4: {8, 16}, 6: {8, 16}}


def png_chunk(kind: bytes, payload: bytes) -> bytes:
    """One PNG chunk with its length and CRC, for building test images in memory."""
    return len(payload).to_bytes(4, "big") + kind + payload + zlib.crc32(kind + payload).to_bytes(4, "big")


def png_image(width: int, height: int, *chunks: bytes) -> bytes:
    """A valid black RGB PNG with optional extra chunks between IHDR and IDAT."""
    header = width.to_bytes(4, "big") + height.to_bytes(4, "big") + bytes([8, 2, 0, 0, 0])
    rows = (b"\x00" + bytes(3 * width)) * height
    return (PNG_SIGNATURE + png_chunk(b"IHDR", header) + b"".join(chunks)
            + png_chunk(b"IDAT", zlib.compress(rows)) + png_chunk(b"IEND", b""))


def png_raw(width: int, height: int, depth: int, colour: int, filters: list[int], idat: bytes | None = None) -> bytes:
    """A PNG with any IHDR values: one row per filter byte, zero samples of the size IHDR implies.

    The CRCs are right and the IDAT data is one complete zlib stream (unless ``idat`` replaces it),
    so a fixture fails only for the value it was built with.
    """
    header = width.to_bytes(4, "big") + height.to_bytes(4, "big") + bytes([depth, colour, 0, 0, 0])
    size = (width * PNG_CHANNELS.get(colour, 1) * depth + 7) // 8
    rows = b"".join(bytes([kind]) + bytes(size) for kind in filters)
    return (PNG_SIGNATURE + png_chunk(b"IHDR", header)
            + png_chunk(b"IDAT", zlib.compress(rows) if idat is None else idat) + png_chunk(b"IEND", b""))


def check_png(data: bytes) -> tuple[int, int]:
    """Check the structure of a PNG and return its size; raise AssertionError on any fault.

    Not a decoder: it checks the signature, every chunk's bounds and CRC, a valid IHDR first,
    a legal pair of colour type and bit depth, non-empty IDAT data that inflates as one complete
    zlib stream of the size IHDR implies with a filter type of 0 to 4 at the start of every row,
    an empty IEND last with nothing after it, and no metadata chunk.
    """
    if not data.startswith(PNG_SIGNATURE):
        raise AssertionError("no PNG signature")
    chunks, offset = [], len(PNG_SIGNATURE)
    while offset < len(data):
        if offset + 12 > len(data):
            raise AssertionError(f"truncated chunk header at byte {offset}")
        length = int.from_bytes(data[offset:offset + 4], "big")
        kind = data[offset + 4:offset + 8]
        end = offset + 12 + length
        if end > len(data):
            raise AssertionError(f"truncated: chunk {kind!r} at byte {offset} runs past the end of the file")
        payload = data[offset + 8:end - 4]
        if zlib.crc32(kind + payload).to_bytes(4, "big") != data[end - 4:end]:
            raise AssertionError(f"chunk {kind!r} at byte {offset} has a wrong CRC")
        chunks.append((kind, payload))
        offset = end
        if kind == b"IEND":
            break
    if offset != len(data):
        raise AssertionError(f"{len(data) - offset} bytes after IEND")
    kinds = [kind for kind, _ in chunks]
    if not kinds or kinds[0] != b"IHDR" or len(chunks[0][1]) != 13:
        raise AssertionError(f"IHDR is not a 13-byte first chunk: {kinds}")
    if kinds[-1] != b"IEND" or chunks[-1][1]:
        raise AssertionError(f"no empty IEND as the last chunk: {kinds}")
    if kinds.count(b"IHDR") != 1 or kinds.count(b"IEND") != 1:
        raise AssertionError(f"IHDR and IEND must appear once: {kinds}")
    if PNG_METADATA & set(kinds):
        raise AssertionError(f"metadata chunk in {kinds}")
    header = chunks[0][1]
    width, height = int.from_bytes(header[:4], "big"), int.from_bytes(header[4:8], "big")
    depth, colour, compression, filtering, interlace = header[8:]
    if not width or not height or (compression, filtering, interlace) != (0, 0, 0):
        raise AssertionError(f"unsupported IHDR {width}x{height} {tuple(header[8:])}")
    if depth not in PNG_DEPTHS.get(colour, ()):
        raise AssertionError(f"illegal colour type {colour} with bit depth {depth}")
    stream = b"".join(payload for kind, payload in chunks if kind == b"IDAT")
    if not stream:
        raise AssertionError("no image data (IDAT)")
    inflater = zlib.decompressobj()
    try:
        pixels = inflater.decompress(stream)
    except zlib.error as error:
        raise AssertionError(f"IDAT does not inflate: {error}") from None
    if not inflater.eof or inflater.unused_data:
        raise AssertionError("IDAT is not one complete zlib stream")
    row = 1 + (width * PNG_CHANNELS[colour] * depth + 7) // 8
    if len(pixels) != row * height:
        raise AssertionError(f"IDAT inflates to {len(pixels)} bytes, IHDR implies {row * height}")
    for index in range(height):
        if pixels[index * row] > 4:
            raise AssertionError(f"row {index} has filter type {pixels[index * row]}, not 0 to 4")
    return width, height


def python_sources() -> list[Path]:
    files: list[Path] = []
    for folder in ("gvidanto", "scripts", "tests"):
        files += sorted(p for p in (ROOT / folder).rglob("*.py") if "__pycache__" not in p.parts)
    return files


def frontmatter(path: Path) -> dict[str, str]:
    text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    match = FRONTMATTER.match(text)
    if not match:
        raise AssertionError(f"{path} has no frontmatter")
    fields: dict[str, str] = {}
    for line in match.group(1).splitlines():
        if line.strip() and not line.startswith((" ", "\t", "-", "#")):
            key, _, value = line.partition(":")
            fields[key.strip()] = value.strip()
    return fields


def newer_fstring_syntax(source: str) -> list[str]:
    """Places where an f-string needs Python 3.12 or newer.

    Before 3.12 an f-string was first read as an ordinary string, so a
    replacement field could not reuse the quote of the string, contain a
    backslash or a comment, or span lines unless the string was triple-quoted.
    ``ast.parse(..., feature_version=(3, 11))`` does not check this. The
    check needs the f-string tokens that exist from 3.12 on; on 3.11 the
    interpreter itself refuses such a source.
    """
    start_type = getattr(token, "FSTRING_START", None)
    if start_type is None:
        return []
    middle_type, end_type = token.FSTRING_MIDDLE, token.FSTRING_END
    problems: list[str] = []
    open_quotes: list[str] = []
    for item in tokenize.generate_tokens(io.StringIO(source).readline):
        where = f"line {item.start[0]}"
        if item.type == start_type:
            quote = item.string.lstrip("rRbBfFuU")
            if open_quotes:
                outer = open_quotes[-1]
                if (len(outer) == 1 and quote[0] == outer) or (len(outer) == 3 and outer in quote):
                    problems.append(f"{where}: nested f-string reuses the outer quote")
            open_quotes.append(quote)
        elif item.type == end_type:
            open_quotes.pop()
        elif open_quotes and item.type != middle_type:
            outer = open_quotes[-1]
            if item.type == token.STRING:
                body = item.string.lstrip("rRbBuU")
                if (len(outer) == 1 and body[:1] == outer) or (len(outer) == 3 and outer in body):
                    problems.append(f"{where}: string in a replacement field reuses the outer quote")
            if "\\" in item.string:
                problems.append(f"{where}: backslash inside a replacement field")
            if item.type == token.COMMENT:
                problems.append(f"{where}: comment inside a replacement field")
            if item.type in (token.NL, token.NEWLINE) and len(outer) == 1:
                problems.append(f"{where}: replacement field spans lines")
    return problems


class ManifestTest(unittest.TestCase):
    def setUp(self) -> None:
        self.manifest = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))

    def test_name_and_version(self) -> None:
        self.assertEqual(self.manifest["name"], "gvidanto")
        self.assertEqual(self.manifest["version"], gvidanto.__version__)
        self.assertRegex(self.manifest["version"], r"^\d+\.\d+\.\d+$")

    def test_network_names_only_the_public_git_and_rest_hosts(self) -> None:
        from gvidanto.ghapi import DEFAULT_HOST, SSH_OVER_HTTPS_HOST

        self.assertCountEqual(self.manifest["network"]["hosts"],
                              [DEFAULT_HOST, "api.github.com", SSH_OVER_HTTPS_HOST])

    def test_the_listing_fields_point_into_this_repository(self) -> None:
        """P9-AC1, P9-AC2: the links and the icon the plugin directory shows, and no private address."""
        repository = self.manifest["repository"]
        self.assertEqual(self.manifest["supportUrl"], repository + "/issues")
        for key, target in (("documentationUrl", "docs/GUIDE.md"), ("privacyPolicyUrl", "docs/PRIVACY.md")):
            with self.subTest(field=key):
                self.assertEqual(self.manifest[key], f"{repository}/blob/main/{target}")
                self.assertTrue((ROOT / target).is_file())
        icon = self.manifest["icon"]
        self.assertTrue(icon.startswith("./"))
        self.assertTrue((ROOT / icon).is_file())
        owner = repository.rstrip("/").split("/")[-2]
        self.assertEqual(self.manifest["author"], {"name": owner, "url": "https://github.com/" + owner})
        # No e-mail address anywhere in the manifests: support is the issue tracker (owner decision).
        for name in ("plugin.json", "marketplace.json"):
            self.assertNotIn("@", (ROOT / ".claude-plugin" / name).read_text(encoding="utf-8"))

    def test_fields_the_validator_warns_about_are_present(self) -> None:
        for key in ("description", "author"):
            self.assertTrue(self.manifest.get(key), key)
        self.assertTrue(self.manifest["author"].get("name"))

    def test_the_licence_is_mit_in_the_manifest_and_in_the_licence_file(self) -> None:
        """Owner decision D-080: MIT, held by the GitHub handle of the repository owner."""
        self.assertEqual(self.manifest["license"], "MIT")
        self.assertEqual([p.name for p in ROOT.glob("LICEN[CS]E*")], ["LICENSE"])
        text = (ROOT / "LICENSE").read_text(encoding="utf-8")
        owner = self.manifest["repository"].rstrip("/").split("/")[-2]
        self.assertTrue(text.startswith("MIT License\n\nCopyright (c) 2026 " + owner + "\n"))
        self.assertIn("THE SOFTWARE IS PROVIDED \"AS IS\", WITHOUT WARRANTY OF ANY KIND", text)
        from gvidanto import package

        self.assertTrue(package.wanted("LICENSE"))

    def test_the_repository_is_a_marketplace_of_this_plugin_alone(self) -> None:
        """P4-AC1, R-COMPAT-2: installation straight from the repository, without a catalogue (D-081)."""
        market = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
        self.assertEqual(market["name"], "gvidanto")
        self.assertTrue(market["owner"]["name"])
        self.assertEqual(len(market["plugins"]), 1)
        entry = market["plugins"][0]
        self.assertEqual((entry["name"], entry["source"]), (self.manifest["name"], "./"))
        self.assertEqual(entry["description"], self.manifest["description"])
        # The version lives in plugin.json only, so the two can never disagree.
        self.assertNotIn("version", entry)

    def test_manifest_is_alone_in_its_directory_apart_from_known_files(self) -> None:
        names = {p.name for p in (ROOT / ".claude-plugin").iterdir()}
        self.assertLessEqual(names, {"plugin.json", "marketplace.json", "icon.png"})

    def test_the_icon_is_a_square_png_the_validator_accepts(self) -> None:
        """D-088: the approved 1024 x 1024 PNG, under 2 MB, structurally sound, with no metadata chunk."""
        data = (ROOT / ".claude-plugin" / "icon.png").read_bytes()
        self.assertLess(len(data), 2 * 1024 * 1024)
        self.assertEqual(data[:8], PNG_SIGNATURE)
        self.assertEqual(data[12:16], b"IHDR")
        width, height = check_png(data)
        self.assertEqual(width, height)
        self.assertTrue(512 <= width <= 2048, width)
        self.assertEqual((width, height), (1024, 1024))

    def test_read_manifest_helper(self) -> None:
        self.assertEqual(paths.read_manifest(ROOT)["name"], "gvidanto")
        self.assertTrue(paths.plugin_root().samefile(ROOT))


class LayoutTest(unittest.TestCase):
    def test_no_top_level_bin_directory(self) -> None:
        """claude.ai refuses a plugin with bin/, and that is the route into cloud sessions."""
        self.assertFalse((ROOT / "bin").exists())

    def test_every_skill_has_a_name_and_a_description(self) -> None:
        skills = sorted(ROOT.glob("skills/*/SKILL.md"))
        self.assertTrue(skills)
        for path in skills:
            with self.subTest(skill=path.parent.name):
                fields = frontmatter(path)
                self.assertEqual(fields.get("name"), path.parent.name)
                self.assertGreater(len(fields.get("description", "")), 40)

    def test_skills_start_the_module_from_the_plugin_root(self) -> None:
        for path in sorted(ROOT.glob("skills/*/SKILL.md")):
            with self.subTest(skill=path.parent.name):
                text = path.read_text(encoding="utf-8")
                self.assertIn('"${CLAUDE_PLUGIN_ROOT}/scripts/gvidanto.py"', text)

    def test_doctor_skill_passes_the_project_separately(self) -> None:
        text = (ROOT / "skills" / "doctor" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn('--repo "${CLAUDE_PROJECT_DIR}"', text)
        self.assertIn("Change nothing", text)

    def test_no_attribute_rewrites_file_contents(self) -> None:
        # P9-AC1: the plugin directory stops at an attribute that rewrites file contents, so line
        # endings are not converted at all and every file is checked out as it was committed.
        rules = [line.split() for line in (ROOT / ".gitattributes").read_text(encoding="utf-8").splitlines()
                 if line.strip() and not line.lstrip().startswith("#")]
        self.assertEqual(rules, [["*", "-text"]])

    def test_text_files_are_committed_with_lf(self) -> None:
        # Nothing normalises line endings any more, so the files themselves are checked.
        found = [path for top in SOURCE_TOPS for path in (ROOT / top).rglob("*")] + list(ROOT.iterdir())
        found.append(ROOT / ".claude" / "CLAUDE.md")
        for path in sorted(found):
            if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".png":
                with self.subTest(file=path.relative_to(ROOT).as_posix()):
                    self.assertNotIn(b"\r", path.read_bytes())

    def test_the_notes_for_working_on_this_repository_are_not_at_the_plugin_root(self) -> None:
        # P9-AC1: a CLAUDE.md at the plugin root is not loaded as plugin context and the validator
        # warns about it; the notes for working on this repository live under .claude/.
        self.assertFalse((ROOT / "CLAUDE.md").exists())
        self.assertTrue((ROOT / ".claude" / "CLAUDE.md").is_file())

    def test_no_file_reaches_256_kib(self) -> None:
        # The plugin directory flags a file of 256 KiB or more for review, images and fonts apart.
        # A source that grows that far is split by behaviour, as the tests of the engine were (P9-AC1).
        limit = 256 * 1024
        found = [path for top in SOURCE_TOPS for path in (ROOT / top).rglob("*")] + list(ROOT.iterdir())
        large = {
            path.relative_to(ROOT).as_posix(): path.stat().st_size
            for path in found
            if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".png"
            and path.stat().st_size >= limit
        }
        self.assertEqual(large, {})


class SourceRulesTest(unittest.TestCase):
    def test_sources_parse_with_the_python_3_11_grammar(self) -> None:
        """Best effort: catches syntax newer than the supported minimum."""
        for path in python_sources():
            with self.subTest(file=str(path.relative_to(ROOT))):
                ast.parse(path.read_text(encoding="utf-8"), filename=str(path), feature_version=(3, 11))

    def test_f_strings_avoid_syntax_newer_than_python_3_11(self) -> None:
        for path in python_sources():
            with self.subTest(file=str(path.relative_to(ROOT))):
                self.assertEqual(newer_fstring_syntax(path.read_text(encoding="utf-8")), [])

    @unittest.skipUnless(hasattr(token, "FSTRING_START"), "needs the f-string tokens of Python 3.12+")
    def test_f_string_check_recognises_newer_syntax(self) -> None:
        quote, backslash = chr(34), chr(92)
        newer = (
            "x = f" + quote + "{" + quote + "a" + quote + "}" + quote,
            "x = f" + quote + "{f" + quote + "{1}" + quote + "}" + quote,
            "x = f" + quote + "{'" + backslash + "n'.join(y)}" + quote,
            "x = f" + quote + "{y +" + chr(10) + " 1}" + quote,
        )
        for source in newer:
            with self.subTest(source=source):
                self.assertNotEqual(newer_fstring_syntax(source + chr(10)), [])
        older = (
            "x = f" + quote + "{'a'} {y!r:>10} {{literal}}" + quote,
            "x = f" + quote * 3 + "{" + quote + "a" + quote + "}" + chr(10) + "{y}" + quote * 3,
            "x = f" + quote + "{d['key']}" + backslash + "n" + quote,
        )
        for source in older:
            with self.subTest(source=source):
                self.assertEqual(newer_fstring_syntax(source + chr(10)), [])

    def test_module_uses_the_standard_library_only(self) -> None:
        allowed = set(sys.stdlib_module_names) | {"gvidanto"}
        for path in python_sources():
            if path.parts[-2] == "tests":
                allowed_here = allowed | {"_support", "_engine_support", "_plan_forms"}
            else:
                allowed_here = allowed
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                names: list[str] = []
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    names = [node.module]
                for name in names:
                    with self.subTest(file=str(path.relative_to(ROOT)), module=name):
                        self.assertIn(name.split(".")[0], allowed_here)

    def test_no_shell_is_ever_requested(self) -> None:
        """External programs are started with argument vectors only."""
        for path in sorted((ROOT / "gvidanto").rglob("*.py")) + sorted((ROOT / "scripts").rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                with self.subTest(file=str(path.relative_to(ROOT))):
                    if isinstance(node, ast.keyword) and node.arg == "shell":
                        self.assertIsInstance(node.value, ast.Constant)
                        self.assertIs(node.value.value, False)
                    if isinstance(node, ast.Attribute) and node.attr in ("system", "popen"):
                        self.fail(f"{path.name} uses os.{node.attr}")

    def test_only_proc_starts_programs(self) -> None:
        for path in sorted((ROOT / "gvidanto").rglob("*.py")):
            if path.name == "proc.py":
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    modules = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.module:
                    modules = [node.module]
                else:
                    continue
                with self.subTest(file=path.name):
                    self.assertNotIn("subprocess", modules)

    def test_no_owner_or_repository_is_built_into_the_module(self) -> None:
        manifest = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
        repository = manifest.get("repository", "")
        owner = repository.rstrip("/").split("/")[-2] if repository.count("/") >= 4 else ""
        self.assertTrue(owner)
        for path in sorted((ROOT / "gvidanto").rglob("*.py")) + sorted(ROOT.glob("skills/*/SKILL.md")):
            with self.subTest(file=str(path.relative_to(ROOT))):
                self.assertNotIn(owner, path.read_text(encoding="utf-8"))


class PathHelpersTest(unittest.TestCase):
    def test_is_inside(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gvidanto paths ") as name:
            base = Path(name)
            (base / "a" / "b").mkdir(parents=True)
            (base / "ab").mkdir()
            self.assertTrue(paths.is_inside(base / "a", base / "a"))
            self.assertTrue(paths.is_inside(base / "a" / "b", base / "a"))
            self.assertTrue(paths.is_inside(base / "a" / "b" / "not yet there", base))
            self.assertFalse(paths.is_inside(base / "a", base / "a" / "b"))
            self.assertFalse(paths.is_inside(base / "ab", base / "a"))

    def test_same_path(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gvidanto paths ") as name:
            base = Path(name)
            (base / "a").mkdir()
            self.assertTrue(paths.same_path(base / "a", base / "a" / ".." / "a"))
            self.assertFalse(paths.same_path(base / "a", base))


class NamingTest(unittest.TestCase):
    def test_state_branch_names(self) -> None:
        from gvidanto import workspace

        # doctor and the store name the same service branch (one definition, in workspace)
        self.assertEqual(workspace.store_branch("main"), "gvidanto/_state/main")
        self.assertEqual(workspace.store_branch("release/1.x"), "gvidanto/_state/release/1.x")
        self.assertFalse(hasattr(paths, "state_branch"))
        self.assertEqual(paths.target_id("feature/ünïcode name"), "feature-n-code-name")

    def test_empty_identifier_is_refused(self) -> None:
        from gvidanto.errors import ProjectError

        for name in ("", "///", " . "):
            with self.subTest(name=name), self.assertRaises(ProjectError):
                paths.target_id(name)


class DocumentsTest(unittest.TestCase):
    def test_phase_zero_documents_exist(self) -> None:
        for name in ("README.md", ".claude/CLAUDE.md", "docs/SPEC.md", "docs/PLAN.md", "docs/STATUS.md",
                     "docs/DECISIONS.md", "docs/CAPABILITIES.md"):
            with self.subTest(document=name):
                self.assertGreater((ROOT / name).stat().st_size, 200)

    def test_check_command_is_documented(self) -> None:
        command = "python -m unittest discover -s tests"
        for name in (".claude/CLAUDE.md", "README.md"):
            with self.subTest(document=name):
                self.assertIn(command, (ROOT / name).read_text(encoding="utf-8"))

    def test_plan_criteria_are_unique_and_reference_known_requirements(self) -> None:
        plan = (ROOT / "docs" / "PLAN.md").read_text(encoding="utf-8")
        spec = (ROOT / "docs" / "SPEC.md").read_text(encoding="utf-8")
        criteria = re.findall(r"^\| (P\d-AC\d+) \|", plan, flags=re.MULTILINE)
        self.assertGreater(len(criteria), 40)
        self.assertEqual(len(criteria), len(set(criteria)))
        defined = set(re.findall(r"^\| (R-[A-Z]+-\d+) \|", spec, flags=re.MULTILINE))
        referenced = set(re.findall(r"R-[A-Z]+-\d+", plan))
        self.assertTrue(defined)
        self.assertEqual(referenced - defined, set())

    def test_capability_table_uses_only_the_four_statuses(self) -> None:
        text = (ROOT / "docs" / "CAPABILITIES.md").read_text(encoding="utf-8")
        cells = re.findall(r"\| (PASS|FAIL|NOT_RUN|UNSUPPORTED|[A-Z_]{4,}) \|", text)
        self.assertTrue(cells)
        self.assertLessEqual(set(cells), {"PASS", "FAIL", "NOT_RUN", "UNSUPPORTED"})


class PngCheckTest(unittest.TestCase):
    """The icon check refuses broken or incomplete PNG data (review of PR #6). Built in memory only."""

    def test_a_valid_image_passes_so_each_refusal_below_is_the_fault_it_names(self) -> None:
        self.assertEqual(check_png(png_image(1024, 1024)), (1024, 1024))

    def test_broken_or_incomplete_png_data_is_refused(self) -> None:
        good = png_image(4, 4)
        header = png_chunk(b"IHDR", (4).to_bytes(4, "big") * 2 + bytes([8, 2, 0, 0, 0]))
        iend = png_chunk(b"IEND", b"")
        rows = zlib.compress((b"\x00" + bytes(12)) * 4)
        idat_at = len(PNG_SIGNATURE) + len(header)
        cases = {
            "signature, IHDR and IEND only (45 bytes)": (PNG_SIGNATURE + header + iend, "no image data"),
            "IEND without its CRC": (good[:-4], "truncated"),
            "file cut in the IDAT header": (good[:idat_at + 10], "truncated chunk header"),
            "file cut inside IDAT data": (good[:idat_at + 20], "runs past the end"),
            "trailing bytes after IEND": (good + b"extra", "bytes after IEND"),
            "a wrong CRC in IDAT": (good[:idat_at + 8] + bytes([good[idat_at + 8] ^ 1]) + good[idat_at + 9:],
                                    "wrong CRC"),
            "an empty IDAT only": (PNG_SIGNATURE + header + png_chunk(b"IDAT", b"") + iend, "no image data"),
            "IDAT that is not a complete zlib stream": (
                PNG_SIGNATURE + header + png_chunk(b"IDAT", rows[:-6]) + iend, "not one complete zlib stream"),
            "IDAT that does not inflate": (
                PNG_SIGNATURE + header + png_chunk(b"IDAT", b"not zlib") + iend, "does not inflate"),
            "IDAT with too few pixels": (
                PNG_SIGNATURE + header + png_chunk(b"IDAT", zlib.compress(b"\x00" * 13)) + iend, "IHDR implies"),
            "IHDR not first": (PNG_SIGNATURE + png_chunk(b"gAMA", bytes(4)) + good[8:], "first chunk"),
            "IEND with data": (good[:-12] + png_chunk(b"IEND", b"x"), "no empty IEND"),
            "no IEND": (good[:-12], "no empty IEND"),
            "no signature": (good[8:], "no PNG signature"),
            "a text chunk": (png_image(4, 4, png_chunk(b"tEXt", b"Author\x00someone")), "metadata chunk"),
            "a time chunk": (png_image(4, 4, png_chunk(b"tIME", bytes(7))), "metadata chunk"),
        }
        self.assertEqual(len(cases["signature, IHDR and IEND only (45 bytes)"][0]), 45)
        for name, (data, reason) in cases.items():
            with self.subTest(name):
                with self.assertRaisesRegex(AssertionError, reason):
                    check_png(data)

    def test_illegal_pairs_of_colour_type_and_bit_depth_are_refused_before_inflating(self) -> None:
        """Review of PR #7, F2: RGB of 0 or 4 bits and every other pair the specification forbids."""
        illegal = [(2, 0), (2, 4), (0, 0), (0, 3), (0, 32), (2, 1), (2, 2), (2, 32), (3, 16), (4, 1),
                   (4, 4), (6, 1), (6, 2), (6, 4), (1, 8), (5, 8), (7, 8)]
        for colour, depth in illegal:
            for label, idat in (("a complete stream", None), ("data that does not inflate", b"not zlib")):
                with self.subTest(colour=colour, depth=depth, idat=label):
                    with self.assertRaisesRegex(AssertionError, f"illegal colour type {colour} with bit depth {depth}"):
                        check_png(png_raw(4, 4, depth, colour, [0] * 4, idat))

    def test_every_legal_pair_of_colour_type_and_bit_depth_passes(self) -> None:
        for colour, depths in PNG_DEPTHS.items():
            for depth in sorted(depths):
                with self.subTest(colour=colour, depth=depth):
                    self.assertEqual(check_png(png_raw(5, 3, depth, colour, [0] * 3)), (5, 3))

    def test_a_filter_type_above_4_is_refused_on_any_row(self) -> None:
        """Review of PR #7, F2: filter 5 on the first row, on a later row and on the last row."""
        for filters, row, kind in (([5, 0, 0, 0], 0, 5), ([0, 0, 5, 0], 2, 5), ([0, 0, 0, 5], 3, 5),
                                   ([0, 0, 0, 255], 3, 255)):
            with self.subTest(filters=filters):
                data = png_raw(4, 4, 8, 2, filters)
                with self.assertRaisesRegex(AssertionError, f"row {row} has filter type {kind}, not 0 to 4"):
                    check_png(data)

    def test_filter_types_0_to_4_pass(self) -> None:
        self.assertEqual(check_png(png_raw(4, 5, 8, 2, [0, 1, 2, 3, 4])), (4, 5))
        self.assertEqual(check_png(png_raw(4, 5, 16, 6, [4, 3, 2, 1, 0])), (4, 5))

if __name__ == "__main__":
    unittest.main()

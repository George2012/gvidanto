"""Input-mode detection and the plan file (P1-AC2, R-ZERO-3, R-ZERO-4).

Expected modes, identifiers, labels and criteria are written out by hand:
no expectation is computed with the module under test, except those of
``plan_corpus.json``, which record what was read and then checked by eye.
"""

from __future__ import annotations

import dataclasses
import hashlib
import itertools
import json
import os
import random
import re
import tempfile
import unittest
from pathlib import Path
from typing import Any

import _support
import _plan_forms as forms
from _support import FakeRunner, Reply, git_args, real_git

from gvidanto import briefs, intake, plan as planning, planreview, proc, reading, stagewords, state
from gvidanto.criterion import split_tail
from gvidanto.errors import SourceMissing, ToolMissing, ValidationError
from gvidanto.textutil import squeeze

EXAMPLE_TABLE = """The plan for the report export:

| Phase | Result | How to check |
| --- | --- | --- |
| P1 | CSV generation honouring current rights and filters | Tests exclude foreign rows and cover the header of an empty file |
| P2 | Download from the report screen | An end-to-end test compares the downloaded CSV with the expected data |
"""

HEADINGS_EN = """# Export plan

Some introduction.

## Phase 1: CSV generation
Build the generator.

Acceptance criteria:
- The header is kept   for an empty result
- [ ] Foreign rows are excluded

## Phase 2: Download
Add the button to the report screen.
"""

HEADINGS_RU = """# План экспорта

## Этап 1. Генерация CSV
Сделать генератор.

Критерии приёмки:
- Заголовок сохраняется для пустого результата
- Чужие строки исключены

## Этап 2. Скачивание
Добавить кнопку на экран отчёта.
"""

# name, text, from_plan_flag, expected mode, expected stage ids, expected ambiguous_order
MODE_TABLE = (
    ("goal in one sentence", "Add CSV export of the report, with tests and documentation", False, "GOAL", [], False),
    ("goal in one sentence, Russian", "Добавь экспорт отчёта в CSV с тестами и документацией", False, "GOAL", [], False),
    ("numbered wish list", "1. Export to CSV\n2. A download button\n3. Documentation", False, "GOAL", [], True),
    ("numbered wish list, brackets", "1) Export to CSV\n2) A download button", False, "GOAL", [], True),
    ("numbered wish list, Russian", "Хочу:\n1. Экспорт в CSV\n2. Кнопку скачивания\n3. Документацию", False, "GOAL", [], True),
    ("bulleted wish list", "- Export to CSV\n- A download button", False, "GOAL", [], False),
    ("one numbered item is not a list", "1. Export to CSV", False, "GOAL", [], False),
    (
        "specification with headings",
        "# Report export\n\n## Background\nUsers ask for it.\n\n## Requirements\n- CSV\n- All pages\n",
        False, "GOAL", [], False,
    ),
    (
        "specification given as a plan file",
        "# Report export\n\n## Background\nUsers ask for it.\n\n## Requirements\n- CSV\n- All pages\n",
        True, "GOAL", [], False,
    ),
    (
        "specification, Russian, given as a plan file",
        "# Экспорт отчёта\n\n## Контекст\nПользователи просят.\n\n## Требования\n1. CSV\n2. Все страницы\n",
        True, "GOAL", [], True,
    ),
    ("stages as headings", HEADINGS_EN, False, "PLAN", ["P1", "P2"], False),
    ("stages as headings, Russian", HEADINGS_RU, False, "PLAN", ["P1", "P2"], False),
    ("stages as headings, from a plan file", HEADINGS_EN, True, "PLAN", ["P1", "P2"], False),
    ("stages as list items", "The plan:\n- Phase 1: export\n- Phase 2: button\n", False, "PLAN", ["P1", "P2"], False),
    (
        "stages as numbered list items",
        "1. Phase 1: export\n2. Phase 2: button\n3. Phase 3: documentation\n",
        False, "PLAN", ["P1", "P2", "P3"], False,
    ),
    ("stages as list items, Russian", "* Шаг 1 — экспорт\n* Шаг 2 — кнопка\n", False, "PLAN", ["P1", "P2"], False),
    (
        "stages as bold lines",
        "**Stage 1: Export**\nBuild it.\n\n**Stage 2: Button**\nAdd it.\n",
        False, "PLAN", ["P1", "P2"], False,
    ),
    (
        "stages as bold lines, bold label only",
        "**Этап 1.** Экспорт\n\n__Этап 2__ Кнопка\n",
        False, "PLAN", ["P1", "P2"], False,
    ),
    ("stages as plain lines", "Phase 1: build the export\nPhase 2: add the button", False, "PLAN", ["P1", "P2"], False),
    ("stages as plain lines, Russian", "Этап 1. Экспорт CSV\nЭтап 2. Кнопка скачивания", False, "PLAN", ["P1", "P2"], False),
    ("stages as plain labels on their own line", "Phase 1\nExport.\n\nPhase 2\nButton.", False, "PLAN", ["P1", "P2"], False),
    ("stages as a table", EXAMPLE_TABLE, False, "PLAN", ["P1", "P2"], False),
    (
        "stages as a numbered table, Russian",
        "| № | Этап | Критерии |\n|---|---|---|\n| 1 | Экспорт | Тесты проходят |\n| 2 | Кнопка | |\n",
        False, "PLAN", ["P1", "P2"], False,
    ),
    (
        "stages as a table with a plural header and numbers",
        "| Phases | Result |\n| --- | --- |\n| 1 | Export |\n| 2 | Button |\n",
        False, "PLAN", ["P1", "P2"], False,
    ),
    (
        "table rows that begin with a stage word",
        "| What | Result |\n| --- | --- |\n| Phase 1 | Export |\n| Phase 2 | Button |\n",
        False, "PLAN", ["P1", "P2"], False,
    ),
    ("bare ids in headings", "## P1 CSV generation\nText.\n\n## M2 Download\n", False, "PLAN", ["P1", "M2"], False),
    (
        "bare ids in a table without a stage header",
        "| ID | Result |\n| --- | --- |\n| P1 | Export |\n| P2 | Button |\n",
        False, "PLAN", ["P1", "P2"], False,
    ),
    ("stage words with their own ids", "## Milestone M1: export\n## Milestone M2: button\n", False, "PLAN", ["M1", "M2"], False),
    ("lettered stages", "## Phase A: export\n## Phase B: button\n", False, "PLAN", ["PA", "PB"], False),
    ("a single numbered stage as a heading", "## Phase 1: Export\nDo it.\n", False, "PLAN", ["P1"], False),
    ("a single numbered stage as a list item", "- Этап 1: экспорт\n", False, "PLAN", ["P1"], False),
    ("a single numbered stage as a bold line", "**Phase 1** Export\n", False, "PLAN", ["P1"], False),
    (
        "a single numbered stage as a table row",
        "| Phase | Result |\n| --- | --- |\n| 1 | Export |\n",
        False, "PLAN", ["P1"], False,
    ),
    ("a single plain line is not a plan", "Phase 1: export everything", False, "GOAL", [], False),
    ("a single bare id is not a plan", "## P1 bugs\nFix them.\n", False, "GOAL", [], False),
    ("a single lettered stage is not a plan", "## Phase A: export\n", False, "GOAL", [], False),
    (
        "prose that mentions a phase",
        "We finished the first phase last year. In phase 2 of the project we want an export of the report.",
        False, "GOAL", [], False,
    ),
    (
        "prose that mentions a phase, Russian",
        "Первый этап мы закончили в прошлом году, теперь на этапе 2 нужен экспорт отчёта.",
        False, "GOAL", [], False,
    ),
    ("prose in a heading", "## The next phase of the product\nAdd the export.\n", False, "GOAL", [], False),
    (
        "list items that only start like a stage",
        "- Step 1 of the wizard fails\n- Step 2 of the wizard is slow\n",
        False, "GOAL", [], False,
    ),
    ("a product name is not a stage id", "## S3-compatible storage\n## S3.example upload\n", False, "GOAL", [], False),
    ("a ratio is not a stage number", "Phase 1.5x faster\nPhase 2.5x faster", False, "GOAL", [], False),
    ("other letters are not stage ids", "## Q3 goals\n## Q4 goals\n", False, "GOAL", [], False),
    ("plurals are not markers", "## Phases 1 and 2\n## Stages 3 and 4\n", False, "GOAL", [], False),
    (
        "markers inside a code block",
        "Example of a plan file:\n```\n## Phase 1: a\n## Phase 2: b\n```\nPlease add an export.",
        False, "GOAL", [], False,
    ),
    ("empty text", "  \n", False, "GOAL", [], False),
    ("Spanish", "Fase 1: exportar\nFase 2: descargar", False, "PLAN", ["P1", "P2"], False),
    ("French", "## Étape 1 : export\n## Étape 2 : bouton\n", False, "PLAN", ["P1", "P2"], False),
    ("German", "- Schritt 1: Export\n- Schritt 2: Knopf\n", False, "PLAN", ["P1", "P2"], False),
    ("Chinese", "阶段1：导出\n阶段2：下载", False, "PLAN", ["P1", "P2"], False),
    ("Japanese", "## フェーズ 1 エクスポート\n## フェーズ 2 ダウンロード\n", False, "PLAN", ["P1", "P2"], False),
)


class ModeTest(unittest.TestCase):
    def test_table_of_inputs(self) -> None:
        for name, text, flag, mode, ids, ambiguous in MODE_TABLE:
            with self.subTest(case=name):
                found = intake.detect(text, from_plan_flag=flag)
                self.assertEqual(found.mode, mode)
                self.assertEqual([stage.id for stage in found.stages], ids)
                self.assertIs(found.ambiguous_order, ambiguous)
                self.assertTrue(found.evidence)
                self.assertTrue(all(isinstance(item, str) and item for item in found.evidence))

    def test_the_plan_flag_never_changes_the_mode(self) -> None:
        for name, text, _flag, mode, ids, _ambiguous in MODE_TABLE:
            with self.subTest(case=name):
                for flag in (False, True):
                    found = intake.detect(text, from_plan_flag=flag)
                    self.assertEqual((found.mode, [stage.id for stage in found.stages]), (mode, ids))

    def test_the_same_text_always_gives_the_same_answer(self) -> None:
        for name, text, flag, _mode, _ids, _ambiguous in MODE_TABLE:
            with self.subTest(case=name):
                first = intake.detect(text, from_plan_flag=flag)
                self.assertEqual(intake.detect(text, from_plan_flag=flag), first)
                windows = text.replace("\n", "\r\n")
                self.assertEqual(intake.detect(windows, from_plan_flag=flag).to_dict(), first.to_dict())

    def test_every_stage_id_can_name_a_phase(self) -> None:
        for name, text, flag, _mode, _ids, _ambiguous in MODE_TABLE:
            for stage in intake.detect(text, from_plan_flag=flag).stages:
                with self.subTest(case=name, stage=stage.id):
                    self.assertTrue(state.is_phase_id(stage.id))

    def test_a_goal_has_no_stages_and_says_why(self) -> None:
        found = intake.detect("1. Export to CSV\n2. A download button")
        self.assertEqual(found.stages, [])
        self.assertIn("no line marks a stage with a stage word and a number or with a stage identifier", found.evidence)
        self.assertTrue(any("numbered list of 2 items" in item for item in found.evidence))

    def test_the_reasons_for_a_goal_are_exactly_these(self) -> None:
        nothing = "no line marks a stage with a stage word and a number or with a stage identifier"
        cases = (
            ("Just a goal.", [nothing], False),
            (
                "# Export\n- one\n- two\n",
                [nothing, "a list of 2 items without stage words", "1 heading(s), none of which marks a stage"],
                False,
            ),
            ("- one\ntext\n", [nothing], False),
            (
                "1. a\n2. b\n- c\n- d\n",
                [nothing, "a numbered list of 2 items without stage words: whether the order is mandatory is not known"],
                True,
            ),
            ("", [nothing, "the text is empty"], False),
            ("  \n\n", [nothing, "the text is empty"], False),
            # A table inside a code block is not read, and its stage word is not reported.
            (
                "```\n| Phase | Result |\n|---|---|\n| 1 | x |\n| 2 | y |\n```\n- a\n- b\n",
                [nothing, "a list of 2 items without stage words"],
                False,
            ),
            # The head of a table without rows is not a line of text.
            (
                "Phase 1: a | b\n---|---",
                [nothing, "a stage word occurs in the text, but not as the marker of a stage"],
                False,
            ),
        )
        for text, evidence, ambiguous in cases:
            with self.subTest(text=text):
                found = intake.detect(text)
                self.assertEqual((found.mode, found.stages), ("GOAL", []))
                self.assertEqual(found.evidence, evidence)
                self.assertIs(found.ambiguous_order, ambiguous)

    def test_a_specification_given_as_a_plan_is_named_as_such(self) -> None:
        text = "# Report export\n\n## Requirements\n- CSV\n"
        with_flag = intake.detect(text, from_plan_flag=True)
        without = intake.detect(text, from_plan_flag=False)
        note = "the text was given as a plan but names no stages: it is treated as a specification"
        self.assertIn(note, with_flag.evidence)
        self.assertNotIn(note, without.evidence)
        self.assertEqual(with_flag.mode, "GOAL")

    def test_a_mention_in_prose_is_reported_as_a_mention(self) -> None:
        found = intake.detect("In this phase we need an export.")
        self.assertEqual(found.mode, "GOAL")
        self.assertIn("a stage word occurs in the text, but not as the marker of a stage", found.evidence)

    def test_a_rejected_single_marker_is_explained(self) -> None:
        found = intake.detect("Phase 1: export everything")
        self.assertEqual((found.mode, found.stages), ("GOAL", []))
        self.assertTrue(any("only one line looks like a stage marker ('Phase 1')" in item for item in found.evidence))

    def test_evidence_names_the_line_of_every_stage(self) -> None:
        found = intake.detect(HEADINGS_EN)
        self.assertIn("line 5: heading 'Phase 1' marks stage P1", found.evidence)
        self.assertIn("line 12: heading 'Phase 2' marks stage P2", found.evidence)

    def test_text_that_is_not_text_is_refused(self) -> None:
        for value in (None, 5, b"Phase 1", ["Phase 1"]):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                intake.detect(value)  # type: ignore[arg-type]


class StageTest(unittest.TestCase):
    def test_ids_labels_and_titles_are_taken_from_the_source(self) -> None:
        cases = (
            ("## Phase 1: CSV generation\n## Phase 2: Download\n", [("P1", "Phase 1", "CSV generation"), ("P2", "Phase 2", "Download")]),
            ("## Этап 1. Генерация CSV\n## Этап 2. Скачивание\n", [("P1", "Этап 1", "Генерация CSV"), ("P2", "Этап 2", "Скачивание")]),
            ("## PHASE 3 - Export\n## PHASE 4 - Button\n", [("P3", "PHASE 3", "Export"), ("P4", "PHASE 4", "Button")]),
            ("## Phase #1: a\n## Phase №2: b\n", [("P1", "Phase #1", "a"), ("P2", "Phase №2", "b")]),
            ("## Stage 1.1: a\n## Stage 1.2: b\n", [("P1.1", "Stage 1.1", "a"), ("P1.2", "Stage 1.2", "b")]),
            ("## Step 2a) x\n## Step 2b) y\n", [("P2a", "Step 2a", "x"), ("P2b", "Step 2b", "y")]),
            ("## P1 CSV generation\n## M2: Download\n", [("P1", "P1", "CSV generation"), ("M2", "M2", "Download")]),
            ("## Milestone M2 — export\n## Milestone M3 — button\n", [("M2", "Milestone M2", "export"), ("M3", "Milestone M3", "button")]),
            ("## Phase II: a\n## Phase IV: b\n", [("PII", "Phase II", "a"), ("PIV", "Phase IV", "b")]),
            ("**Phase 1: Export**\n**Phase 2** — Button\n", [("P1", "Phase 1", "Export"), ("P2", "Phase 2", "Button")]),
            ("- Phase 7: only this\n- Phase 9: and this\n", [("P7", "Phase 7", "only this"), ("P9", "Phase 9", "and this")]),
            ("## Phase 1\n## Phase 2\n", [("P1", "Phase 1", ""), ("P2", "Phase 2", "")]),
        )
        for text, expected in cases:
            with self.subTest(text=text):
                found = intake.detect(text)
                self.assertEqual([(stage.id, stage.label, stage.title) for stage in found.stages], expected)

    def test_source_order_is_kept_even_when_it_is_not_numeric(self) -> None:
        found = intake.detect("## Phase 3: last things first\n## Phase 1: then this\n## Phase 2: and this\n")
        self.assertEqual([stage.id for stage in found.stages], ["P3", "P1", "P2"])

    def test_table_rows_give_id_label_title_and_criteria(self) -> None:
        found = intake.detect(EXAMPLE_TABLE)
        self.assertEqual(
            [stage.to_dict() for stage in found.stages],
            [
                {
                    "id": "P1",
                    "label": "P1",
                    "title": "CSV generation honouring current rights and filters",
                    "criteria": ["Tests exclude foreign rows and cover the header of an empty file"],
                    "line": 5,
                    "at": [5],
                },
                {
                    "id": "P2",
                    "label": "P2",
                    "title": "Download from the report screen",
                    "criteria": ["An end-to-end test compares the downloaded CSV with the expected data"],
                    "line": 6,
                    "at": [6],
                },
            ],
        )
        self.assertEqual(
            found.stages[0].body,
            "Result: CSV generation honouring current rights and filters\n"
            "How to check: Tests exclude foreign rows and cover the header of an empty file",
        )

    def test_a_numbered_table_takes_the_title_from_the_stage_column(self) -> None:
        text = "| № | Этап | Критерии |\n|---|---|---|\n| 1 | Экспорт | Тесты проходят |\n| 2 | Кнопка | |\n"
        found = intake.detect(text)
        self.assertEqual(
            [stage.to_dict() for stage in found.stages],
            [
                {"id": "P1", "label": "1", "title": "Экспорт", "criteria": ["Тесты проходят"],
                 "line": 3, "at": [3]},
                {"id": "P2", "label": "2", "title": "Кнопка", "criteria": [], "line": 4},
            ],
        )

    def test_a_line_with_a_bar_is_a_table_only_above_a_rule(self) -> None:
        found = intake.detect("Phase 1: a | b\nPhase 2: c | d\n")
        self.assertEqual(
            [(stage.id, stage.label, stage.title) for stage in found.stages],
            [("P1", "Phase 1", "a | b"), ("P2", "Phase 2", "c | d")],
        )

    def test_table_rows_in_every_spelling(self) -> None:
        cases = (
            # No spaces around the bars and no line break at the end.
            (
                "|Phase|Result|\n|---|---|\n|1|Generator|\n|2|Button|",
                [("P1", "1", "Generator", "Result: Generator"), ("P2", "2", "Button", "Result: Button")],
            ),
            # No closing bar, and a cell that ends with an escaped bar.
            (
                "| Phase | Result |\n|---|---|\n| 1 | Generator\n| 2 | Uses a \\| b \\|\n",
                [("P1", "1", "Generator", "Result: Generator"), ("P2", "2", "Uses a | b |", "Result: Uses a | b |")],
            ),
            # The criteria column does not give the title, wherever it stands.
            (
                "| Phase | Done when | Result |\n|---|---|---|\n| 1 | Header kept | Generator |\n| 2 | File equal | Button |\n",
                [
                    ("P1", "1", "Generator", "Done when: Header kept\nResult: Generator"),
                    ("P2", "2", "Button", "Done when: File equal\nResult: Button"),
                ],
            ),
            # A row that has only its number is asked about.
            ("| # | Stage |\n|---|---|\n| 1 |\n| 2 | Button |\n", [("P2", "2", "Button", "Stage: Button")]),
            # A marker in the first cell needs no delimiter and no stage header.
            (
                "| Work | Result |\n|---|---|\n| Phase 1 Export | CSV |\n| Phase 2: Button | UI |\n",
                [("P1", "Phase 1", "Export", "Result: CSV"), ("P2", "Phase 2", "Button", "Result: UI")],
            ),
            # A marker without a title of its own is titled by the next cell.
            (
                "| What | Result |\n|---|---|\n| Phase 1 | Generator |\n| Phase 2 | Button |\n",
                [("P1", "Phase 1", "Generator", "Result: Generator"), ("P2", "Phase 2", "Button", "Result: Button")],
            ),
            # Every row of a table of stages is one, also one with a name of several words (F07).
            (
                "| Stage | Result |\n|---|---|\n| Not started | x |\n| Design | A sketch |\n| Build | The code |\n",
                [("Not-started", "Not started", "Not started", "Result: x"),
                 ("Design", "Design", "Design", "Result: A sketch"), ("Build", "Build", "Build", "Result: The code")],
            ),
            # In a numbered table a row without a number is a stage as well.
            (
                "| # | Stage |\n|---|---|\n| a | Export |\n| 1 | Build |\n| 2 | Ship |\n",
                [("a", "a", "Export", "Stage: Export"), ("P1", "1", "Build", "Stage: Build"), ("P2", "2", "Ship", "Stage: Ship")],
            ),
        )
        for text, expected in cases:
            with self.subTest(text=text):
                found = intake.detect(text)
                self.assertEqual(found.mode, "PLAN")
                self.assertEqual([(stage.id, stage.label, stage.title, stage.body) for stage in found.stages], expected)

    def test_a_table_with_a_single_row(self) -> None:
        cases = (
            ("| Work | Result |\n|---|---|\n| Phase 1 | Generator |\n", "PLAN", ["P1"]),
            ("| Phase | Result |\n|---|---|\n| P1 | Generator |\n", "PLAN", ["P1"]),
            ("| Phase | Result |\n|---|---|\n| R2 | Generator |\n", "PLAN", ["R2"]),
            # Without a stage word anywhere, one identifier alone is not a plan.
            ("| Work | Result |\n|---|---|\n| P1 | Generator |\n", "GOAL", []),
        )
        for text, mode, ids in cases:
            with self.subTest(text=text):
                found = intake.detect(text)
                self.assertEqual((found.mode, [stage.id for stage in found.stages]), (mode, ids))

    def test_any_heading_ends_a_stage_that_is_not_a_heading(self) -> None:
        found = intake.detect("- Phase 1: a\n- Phase 2: b\n\n## Notes\nNot part of a phase.\n")
        self.assertEqual([(stage.id, stage.body) for stage in found.stages], [("P1", ""), ("P2", "")])
        found = intake.detect("**Phase 1: a**\nOne.\n**Phase 2: b**\nTwo.\n### Notes\nNot part of a phase.\n")
        self.assertEqual([(stage.id, stage.body) for stage in found.stages], [("P1", "One."), ("P2", "Two.")])

    def test_named_rows_of_a_stage_table_keep_their_names(self) -> None:
        text = "| Stage | Result |\n| --- | --- |\n| Design | A sketch |\n| Build | The code |\n"
        found = intake.detect(text)
        self.assertEqual([(stage.id, stage.label) for stage in found.stages], [("Design", "Design"), ("Build", "Build")])

    def test_a_table_without_a_stage_header_or_stage_ids_is_not_a_plan(self) -> None:
        text = "| Name | Result |\n| --- | --- |\n| Design | A sketch |\n| 2 | The code |\n"
        self.assertEqual(intake.detect(text).mode, "GOAL")

    def test_body_runs_to_the_next_marker(self) -> None:
        found = intake.detect(HEADINGS_EN)
        self.assertEqual(
            found.stages[0].body,
            "Build the generator.\n\nAcceptance criteria:\n- The header is kept   for an empty result\n"
            "- [ ] Foreign rows are excluded",
        )
        self.assertEqual(found.stages[1].body, "Add the button to the report screen.")

    def test_two_stages_are_kept_when_one_has_no_criteria(self) -> None:
        for text, first in (
            (HEADINGS_EN, ["The header is kept for an empty result", "Foreign rows are excluded"]),
            (HEADINGS_RU, ["Заголовок сохраняется для пустого результата", "Чужие строки исключены"]),
        ):
            with self.subTest(text=text[:12]):
                found = intake.detect(text)
                self.assertEqual(found.mode, "PLAN")
                self.assertEqual([stage.id for stage in found.stages], ["P1", "P2"])
                self.assertEqual(found.stages[0].criteria, first)
                self.assertEqual(found.stages[1].criteria, [])

    def test_a_stage_without_any_detail_is_kept(self) -> None:
        found = intake.detect("## Phase 1: Export\nWith details.\n## Phase 2\n")
        self.assertEqual([(stage.id, stage.title, stage.body) for stage in found.stages],
                         [("P1", "Export", "With details."), ("P2", "", "")])

    def test_a_section_after_the_stages_does_not_belong_to_the_last_stage(self) -> None:
        text = "## Phase 1: a\nOne.\n## Phase 2: b\nTwo.\n## Definition of done\n- Everything is documented\n"
        found = intake.detect(text)
        self.assertEqual(found.stages[1].body, "Two.")
        self.assertEqual(found.stages[1].criteria, [])

    def test_a_deeper_heading_stays_inside_its_stage(self) -> None:
        text = "## Phase 1: a\n### Notes\nKeep this.\n### Phase 1.1: detail\nAnd this.\n## Phase 2: b\n"
        found = intake.detect(text)
        self.assertEqual([stage.id for stage in found.stages], ["P1", "P2"])
        self.assertEqual(found.stages[0].body, "### Notes\nKeep this.\n### Phase 1.1: detail\nAnd this.")
        self.assertTrue(any(item.startswith("line 4: heading 'Phase 1.1' looks like a stage marker") for item in found.evidence))

    def test_steps_inside_phases_are_text_of_their_phase(self) -> None:
        text = "## Phase 1: Export\n- Step 1: write\n- Step 2: test\n## Phase 2: Button\n- Step 1: draw\n"
        found = intake.detect(text)
        self.assertEqual([stage.id for stage in found.stages], ["P1", "P2"])
        self.assertEqual(found.stages[0].body, "- Step 1: write\n- Step 2: test")
        self.assertEqual(found.stages[1].body, "- Step 1: draw")
        self.assertTrue(any(item.startswith("line 2: list item 'Step 1' looks like a stage marker") for item in found.evidence))

    def test_a_marker_with_another_stage_word_is_text_and_is_reported(self) -> None:
        found = intake.detect("Phase 1: export\nStep 1: write\nStep 2: test\nPhase 2: button\nStep 1: draw")
        self.assertEqual([(stage.id, stage.label) for stage in found.stages], [("P1", "Phase 1"), ("P2", "Phase 2")])
        self.assertEqual(found.stages[0].body, "Step 1: write\nStep 2: test")
        noted = [item for item in found.evidence if "looks like a stage marker in another form" in item]
        self.assertEqual([item.split(":")[0] for item in noted], ["line 2", "line 3", "line 5"])

    def test_a_stage_named_twice_is_one_stage(self) -> None:
        text = (
            "| Phase | How to check |\n| --- | --- |\n| P1 | The table criterion |\n| P2 | Another one |\n\n"
            "## P1 Export\nDetails.\n\nDone when:\n- The list criterion\n\n## P2 Button\nMore.\n\n## P3 Unknown\n"
        )
        found = intake.detect(text)
        # The sections hold every stage of the table and one more, so they are the stages and the table is an overview.
        self.assertEqual([(stage.id, stage.title) for stage in found.stages],
                         [("P1", "Export"), ("P2", "Button"), ("P3", "Unknown")])
        self.assertEqual(found.stages[0].criteria, ["The table criterion", "The list criterion"])
        self.assertEqual(found.stages[1].criteria, ["Another one"])
        self.assertIn("Details.", found.stages[0].body)
        self.assertTrue(any(
            "line 3: table row 'P1' names stage P1, which follows" in item for item in found.evidence))

    def test_to_dict_is_what_the_state_stores(self) -> None:
        found = intake.detect(HEADINGS_EN)
        self.assertEqual(
            found.to_dict(),
            {
                "mode": "PLAN",
                "evidence": [
                    "2 stages are marked explicitly",
                    "line 5: heading 'Phase 1' marks stage P1",
                    "line 12: heading 'Phase 2' marks stage P2",
                ],
                "ambiguous_order": False,
                "stages": [
                    {
                        "id": "P1",
                        "label": "Phase 1",
                        "title": "CSV generation",
                        "criteria": ["The header is kept for an empty result", "Foreign rows are excluded"],
                        "line": 5,
                        "at": [9, 10],
                        "text": HEADINGS_EN.partition("## Phase 1: CSV generation\n")[2].partition("## Phase 2")[0].strip("\n"),
                    },
                    {"id": "P2", "label": "Phase 2", "title": "Download", "criteria": [], "line": 12, "text": "Add the button to the report screen."},
                ],
                "unread": [{"id": "U1", "line": 1, "kind": "unplaced", "stage": None,
                            "text": "above the phases: Export plan"},
                           {"id": "U2", "line": 3, "kind": "outside", "stage": None, "parts": 1, "last": 3,
                            "text": "outside the phases the plan says: (1) Some introduction."}],
            },
        )
        goal = intake.detect("Add an export").to_dict()
        self.assertEqual(sorted(goal), ["ambiguous_order", "evidence", "mode", "stages"])
        self.assertEqual((goal["mode"], goal["stages"], goal["ambiguous_order"]), ("GOAL", [], False))

    def test_a_detection_fits_into_a_valid_state(self) -> None:
        for text in (HEADINGS_EN, EXAMPLE_TABLE, "Add an export"):
            found = intake.detect(text)
            with self.subTest(mode=found.mode):
                made = state.new_state(
                    project_id="demo-run",
                    request_text=text,
                    mode=found.mode,
                    detection=found.to_dict(),
                    target="main",
                    now="2030-01-01T00:00:00Z",
                )
                self.assertEqual(state.validate_state(made)["detection"]["stages"], found.to_dict()["stages"])

    def test_results_cannot_be_reassigned(self) -> None:
        found = intake.detect(HEADINGS_EN)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            found.mode = "GOAL"  # type: ignore[misc]
        with self.assertRaises(dataclasses.FrozenInstanceError):
            found.stages[0].id = "X"  # type: ignore[misc]


class CriteriaTest(unittest.TestCase):
    def criteria(self, body: str) -> list[str]:
        found = intake.detect("## Phase 1: a\n" + body + "\n## Phase 2: b\n")
        self.assertEqual([stage.id for stage in found.stages], ["P1", "P2"])
        self.assertEqual(found.stages[1].criteria, [])
        return found.stages[0].criteria

    def test_labels_in_english_and_russian(self) -> None:
        labels = (
            "Criteria:",
            "Acceptance criteria:",
            "Acceptance:",
            "**Done when:**",
            "**Definition of done**",
            "### How to check",
            "Exit criteria for this phase:",
            "Критерии:",
            "Критерии приёмки:",
            "Приёмка:",
            "Приемка:",
            "**Готово, когда:**",
            "### Как проверить",
        )
        for label in labels:
            with self.subTest(label=label):
                self.assertEqual(self.criteria(f"Text.\n\n{label}\n- First\n- Second"), ["First", "Second"])

    def test_items_are_kept_verbatim_apart_from_white_space(self) -> None:
        body = "Criteria:\n\n1. The   file has\n   a header\n2) [x] `to_csv([])` returns **one** line\n* [ ] Чужие\tстроки исключены"
        self.assertEqual(
            self.criteria(body),
            ["The file has a header", "`to_csv([])` returns **one** line", "Чужие строки исключены"],
        )

    def test_blank_lines_and_nested_lists_do_not_end_the_block(self) -> None:
        """F28: criteria after a blank line and in a nested list were lost."""
        self.assertEqual(self.criteria("Criteria:\n- One\n\n- Two\n\n\n1. Three"), ["One", "Two", "Three"])
        nested = "Criteria:\n- The formats:\n\n  - CSV\n    - with a header\n\n  - XLSX\n- Rows are filtered\n\nNotes:\n- No"
        self.assertEqual(self.criteria(nested),
                         ["The formats:", "CSV", "with a header", "XLSX", "Rows are filtered"])
        self.assertEqual(self.criteria("Criteria:\n- One\n\n  more of one\n\n- Two\n\nText.\n- No"), ["One more of one", "Two"])
        self.assertEqual(self.criteria("Done when: the page loads\nAcceptance criteria:\n- a"), ["the page loads", "a"])

    def test_the_block_ends_at_other_text(self) -> None:
        self.assertEqual(self.criteria("Criteria:\n- One\n\nA closing remark.\n\n- Not a criterion"), ["One"])
        self.assertEqual(self.criteria("Criteria:\n- One\n\nTasks:\n- Not a criterion"), ["One"])

    def test_a_list_without_a_label_holds_no_criteria(self) -> None:
        self.assertEqual(self.criteria("Tasks:\n- Write the generator\n- Write the tests"), [])
        self.assertEqual(self.criteria("- Write the generator\n- Write the tests"), [])

    def test_a_sentence_that_contains_a_criteria_word_is_not_a_label(self) -> None:
        body = "The acceptance team asked us for the following features:\n- Feature one\n- Feature two"
        self.assertEqual(self.criteria(body), [])
        self.assertEqual(self.criteria("We met the criteria of the audit\n- Item"), [])

    def test_a_label_has_at_most_six_words(self) -> None:
        self.assertEqual(intake.LABEL_WORD_LIMIT, 6)
        self.assertEqual(self.criteria("Criteria we all agreed on today:\n- Item"), ["Item"])
        self.assertEqual(self.criteria("Criteria we all agreed on yesterday evening:\n- Item"), [])
        self.assertEqual(self.criteria("### Criteria we all agreed on today\n- Item"), ["Item"])
        self.assertEqual(self.criteria("### Criteria we all agreed on yesterday evening\n- Item"), [])

    def test_a_sentence_that_begins_in_bold_is_not_a_label(self) -> None:
        self.assertEqual(self.criteria("**Criteria** are listed below\n- Item"), [])
        self.assertEqual(self.criteria("See the **criteria**\n- Item"), [])

    def test_a_label_without_a_list_holds_no_criteria(self) -> None:
        self.assertEqual(self.criteria("Text.\n\nCriteria:"), [])
        self.assertEqual(self.criteria("Criteria:\nJust a sentence."), [])

    def test_a_label_right_after_a_label(self) -> None:
        self.assertEqual(self.criteria("Done when:\nAcceptance criteria:\n- a"), ["a"])

    def test_a_continuation_line_needs_only_one_space(self) -> None:
        self.assertEqual(self.criteria("Criteria:\n- The file has\n a header"), ["The file has a header"])
        self.assertEqual(self.criteria("Criteria:\n- The file has\na header\n- Two"), ["The file has a header", "Two"])

    def test_a_label_inside_a_list_takes_only_its_nested_items(self) -> None:
        body = "- Tasks:\n  - Write code\n- Criteria:\n  - The header is kept\n  - Rows are filtered\n- Later"
        self.assertEqual(self.criteria(body), ["The header is kept", "Rows are filtered"])

    def test_two_blocks_in_one_stage_are_joined_without_repeats(self) -> None:
        body = "Criteria:\n- One\n- Two\n\nText.\n\nHow to check:\n- Two\n- Three"
        self.assertEqual(self.criteria(body), ["One", "Two", "Three"])

    def test_a_table_column_inside_a_stage(self) -> None:
        body = "| Case | Acceptance criteria |\n| --- | --- |\n| Empty | The header   is kept |\n| Many | |\n| Big | Paged |"
        self.assertEqual(self.criteria(body), ["The header is kept", "Paged"])

    def test_a_table_column_of_a_stage_table_in_russian(self) -> None:
        text = "| Этап | Результат | Как проверить |\n| --- | --- | --- |\n| 1 | Экспорт | Тест заголовка |\n| 2 | Кнопка | Сквозной тест |\n"
        found = intake.detect(text)
        self.assertEqual([(stage.id, stage.criteria) for stage in found.stages],
                         [("P1", ["Тест заголовка"]), ("P2", ["Сквозной тест"])])

    def test_criteria_of_list_stages(self) -> None:
        text = "1. Phase 1: export\n   Acceptance:\n   - The header is kept\n2. Phase 2: button\n"
        found = intake.detect(text)
        self.assertEqual([(stage.id, stage.criteria) for stage in found.stages], [("P1", ["The header is kept"]), ("P2", [])])


def isolated_git(argv, *, cwd=None, env=None, timeout=None, input=None):
    """The real runner, without the configuration of the machine it runs on."""
    child = dict(env) if env is not None else proc.base_env()
    child.update({"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"})
    return proc.run(argv, cwd=cwd, env=child, timeout=timeout, input=input)


def no_repository() -> FakeRunner:
    return FakeRunner().on(_support.is_git, Reply(128, "", "fatal: not a git repository\n"))


def tree(root: Path) -> list[str]:
    return sorted(str(path.relative_to(root)) for path in root.rglob("*") if ".git" not in path.parts)


class LoadPlanFileTest(unittest.TestCase):
    def setUp(self) -> None:
        self._directory = tempfile.TemporaryDirectory(prefix="gvidanto план ")
        self.addCleanup(self._directory.cleanup)
        self.project = Path(self._directory.name) / "мой проект"
        (self.project / "docs").mkdir(parents=True)
        self.content = "## Phase 1: Export\n## Phase 2: Кнопка\n"
        (self.project / "docs" / "EXPORT PLAN.md").write_bytes(self.content.encode("utf-8"))

    def test_text_path_and_hash(self) -> None:
        text, source = intake.load_plan_file(self.project, "docs/EXPORT PLAN.md", runner=no_repository())
        self.assertEqual(text, self.content)
        self.assertEqual(
            source,
            {
                "path": "docs/EXPORT PLAN.md",
                "sha256": hashlib.sha256(self.content.encode("utf-8")).hexdigest(),
                "commit": None,
            },
        )

    def test_an_absolute_path_inside_the_project_is_stored_relative(self) -> None:
        full = str(self.project / "docs" / "EXPORT PLAN.md")
        _, source = intake.load_plan_file(self.project, full, runner=no_repository())
        self.assertEqual(source["path"], "docs/EXPORT PLAN.md")

    def test_line_endings_and_byte_order_mark(self) -> None:
        raw = b"\xef\xbb\xbf## Phase 1: a\r\n## Phase 2: b\r\n"
        (self.project / "plan.md").write_bytes(raw)
        text, source = intake.load_plan_file(self.project, "plan.md", runner=no_repository())
        self.assertEqual(text, "## Phase 1: a\n## Phase 2: b\n")
        self.assertEqual(source["sha256"], hashlib.sha256(raw).hexdigest())

    def test_a_missing_file_names_the_source_and_invents_nothing(self) -> None:
        before = tree(self.project)
        runner = FakeRunner()
        with self.assertRaises(SourceMissing) as caught:
            intake.load_plan_file(self.project, "docs/OTHER_PLAN.md", runner=runner)
        self.assertEqual(caught.exception.code, "SOURCE_MISSING")
        self.assertIn("the plan file was not found: docs/OTHER_PLAN.md", caught.exception.message)
        self.assertIn("nothing is assumed about its content", caught.exception.message)
        self.assertEqual(tree(self.project), before)
        self.assertEqual(runner.calls, [])

    def test_a_path_outside_the_project_is_refused(self) -> None:
        outside = Path(self._directory.name) / "outside.md"
        outside.write_text("## Phase 1: a\n## Phase 2: b\n", encoding="utf-8")
        for path in ("../outside.md", "docs/../../outside.md", str(outside)):
            with self.subTest(path=path), self.assertRaises(SourceMissing) as caught:
                intake.load_plan_file(self.project, path, runner=FakeRunner())
            self.assertIn("must be a file inside the project", caught.exception.message)

    def test_what_is_not_a_readable_plan_is_refused(self) -> None:
        (self.project / "empty.md").write_bytes(b" \n\n")
        (self.project / "binary.md").write_bytes(b"\xff\xfe\x00plan")
        cases = (
            ("docs", "the plan file was not found: docs"),
            (".", "must be a file inside the project"),
            ("empty.md", "the plan file is empty: empty.md"),
            ("binary.md", "the plan file is not UTF-8 text: binary.md"),
            ("", "no plan file was named"),
            ("   ", "no plan file was named"),
            ("a\x00b", "no plan file was named"),
        )
        for path, message in cases:
            with self.subTest(path=path), self.assertRaises(SourceMissing) as caught:
                intake.load_plan_file(self.project, path, runner=FakeRunner())
            self.assertIn(message, caught.exception.message)
        with self.assertRaises(SourceMissing):
            intake.load_plan_file(self.project, None, runner=FakeRunner())  # type: ignore[arg-type]

    def test_a_missing_project_directory_is_a_missing_source(self) -> None:
        with self.assertRaises(SourceMissing):
            intake.load_plan_file(self.project / "nowhere", "plan.md", runner=FakeRunner())

    def test_only_these_read_only_git_commands_are_run(self) -> None:
        sha = "0123456789abcdef0123456789abcdef01234567"
        runner = FakeRunner()
        runner.on(lambda argv: "log" in argv, Reply(0, sha + "\n"))
        runner.on(_support.is_git, Reply(0, ""))
        _, source = intake.load_plan_file(self.project, "docs/EXPORT PLAN.md", runner=runner)
        self.assertEqual(source["commit"], sha)
        self.assertEqual(
            [git_args(call.argv) for call in runner.calls],
            [
                ["ls-files", "--error-unmatch", "--", "docs/EXPORT PLAN.md"],
                ["status", "--porcelain", "--untracked-files=no", "--", "docs/EXPORT PLAN.md"],
                ["log", "--no-ext-diff", "--no-textconv", "-1", "--format=%H", "--", "docs/EXPORT PLAN.md"],
            ],
        )
        for call in runner.calls:
            self.assertEqual(call.program, "git")
            self.assertEqual(call.argv[1:3], ("-C", str(self.project.resolve())))
            self.assertEqual(call.env["GIT_LITERAL_PATHSPECS"], "1")

    def test_no_commit_is_named_without_proof(self) -> None:
        sha = "0123456789abcdef0123456789abcdef01234567"
        cases = {
            "untracked": FakeRunner().on(lambda argv: "ls-files" in argv, Reply(1, "", "error: pathspec\n")),
            "modified": FakeRunner()
            .on(lambda argv: "status" in argv, Reply(0, " M docs/EXPORT PLAN.md\n"))
            .on(_support.is_git, Reply(0, sha + "\n")),
            "status fails": FakeRunner()
            .on(lambda argv: "status" in argv, Reply(1, "", "fatal\n"))
            .on(_support.is_git, Reply(0, sha + "\n")),
            "log fails": FakeRunner()
            .on(lambda argv: "log" in argv, Reply(128, sha + "\n", "fatal\n"))
            .on(_support.is_git, Reply(0, "")),
            "log prints something else": FakeRunner()
            .on(lambda argv: "log" in argv, Reply(0, "not a commit\n"))
            .on(_support.is_git, Reply(0, "")),
            "log prints nothing": FakeRunner().on(_support.is_git, Reply(0, "")),
            "git is missing": FakeRunner().on(_support.is_git, ToolMissing("program not found on PATH: git")),
        }
        for name, runner in cases.items():
            with self.subTest(case=name):
                text, source = intake.load_plan_file(self.project, "docs/EXPORT PLAN.md", runner=runner)
                self.assertEqual(text, self.content)
                self.assertIsNone(source["commit"])

    def test_the_commit_that_last_changed_the_file_in_a_real_repository(self) -> None:
        odd = self.project / "docs" / "plan [v2] x.md"
        odd.write_bytes(b"## Phase 1: a\n## Phase 2: b\n")
        real_git(self.project, "init", "-q")
        real_git(self.project, "add", "--", "docs/EXPORT PLAN.md", "docs/plan [v2] x.md")
        real_git(self.project, "commit", "-q", "-m", "add the plans")
        first = real_git(self.project, "rev-parse", "HEAD").strip()
        (self.project / "other.txt").write_bytes(b"something else\n")
        real_git(self.project, "add", "--", "other.txt")
        real_git(self.project, "commit", "-q", "-m", "another file")
        second = real_git(self.project, "rev-parse", "HEAD").strip()
        self.assertNotEqual(first, second)
        (self.project / "untracked.md").write_bytes(b"## Phase 1: a\n## Phase 2: b\n")
        status_before = real_git(self.project, "status", "--porcelain")

        for path in ("docs/EXPORT PLAN.md", "docs/plan [v2] x.md"):
            with self.subTest(path=path):
                _, source = intake.load_plan_file(self.project, path, runner=isolated_git)
                self.assertEqual(source["commit"], first)
        _, source = intake.load_plan_file(self.project, "other.txt", runner=isolated_git)
        self.assertEqual(source["commit"], second)
        _, source = intake.load_plan_file(self.project, "untracked.md", runner=isolated_git)
        self.assertIsNone(source["commit"])

        (self.project / "docs" / "EXPORT PLAN.md").write_bytes(b"## Phase 1: changed\n## Phase 2: b\n")
        text, source = intake.load_plan_file(self.project, "docs/EXPORT PLAN.md", runner=isolated_git)
        self.assertEqual(text, "## Phase 1: changed\n## Phase 2: b\n")
        self.assertIsNone(source["commit"])
        real_git(self.project, "checkout", "-q", "--", "docs/EXPORT PLAN.md")
        self.assertEqual(real_git(self.project, "status", "--porcelain"), status_before)
        self.assertEqual(real_git(self.project, "rev-parse", "HEAD").strip(), second)

    def test_a_loaded_plan_goes_through_detection_and_into_the_state(self) -> None:
        text, source = intake.load_plan_file(self.project, "docs/EXPORT PLAN.md", runner=no_repository())
        found = intake.detect(text, from_plan_flag=True)
        self.assertEqual((found.mode, [stage.id for stage in found.stages]), ("PLAN", ["P1", "P2"]))
        made = state.new_state(
            project_id="demo-run",
            request_text=text,
            mode=found.mode,
            detection=found.to_dict(),
            target="main",
            now="2030-01-01T00:00:00Z",
            plan_source=source,
        )
        self.assertEqual(state.validate_state(made)["request"]["plan_source"], source)



class LostStagesTest(unittest.TestCase):
    """F07 and F11: no stage of a supplied plan is lost, and no other step is taken for one."""

    def ids(self, text: str, mode: str = "PLAN") -> list[str]:
        found = intake.detect(text)
        self.assertEqual(found.mode, mode, found.evidence)
        self.assertEqual(found.ambiguous, [])
        return [stage.id for stage in found.stages]

    def test_a_table_of_named_phases_keeps_every_row(self) -> None:
        text = ("| Phase | Outcome | Acceptance criteria |\n|---|---|---|\n| Discovery | Interviews | Five users |\n"
                "| Design | Mock-ups | Approved |\n| User testing | A report | Ten tasks |\n|  | and a film |  |\n"
                "| Launch | The page | It is online |\n")
        found = intake.detect(text)
        self.assertEqual([stage.id for stage in found.stages], ["Discovery", "Design", "User-testing", "Launch"])
        self.assertEqual([stage.criteria for stage in found.stages],
                         [["Five users"], ["Approved"], ["Ten tasks"], ["It is online"]])
        self.assertIn("and a film", found.stages[2].body)
        self.assertEqual(self.ids("| Project phase | Result |\n|---|---|\n| Discovery | a |\n| Soft launch | b |\n"),
                         ["Discovery", "Soft-launch"])
        self.assertEqual(self.ids("| # | Phase |\n|---|---|\n| 1 | Design |\n| 2 | Build |\n|  | Launch |\n"), ["P1", "P2", "P3"])
        self.assertEqual(self.ids("| Этап | Результат |\n|---|---|\n| Анализ данных | a |\n| Запуск | b |\n"), ["P1", "P2"])

    def test_a_final_phase_is_a_stage(self) -> None:
        cases = {
            "## Phase 1: Build\n\n## Phase 2: Test\n\n## Final phase: Launch\n- go": ["P1", "P2", "P3"],
            "Phase 1: Build\nPhase 2: Test\nLast phase - Launch": ["P1", "P2", "P3"],
            "## First phase: Build\n## Second phase: Test\n## Final phase\n": ["P1", "P2", "P3"],
            "## Phase one: Build\n## Phase two: Test\n": ["P1", "P2"],
            "## Этап 1: Код\n## Заключительный этап: Запуск\n": ["P1", "P2"],
            "## Перша фаза: Код\n## Остання фаза: Запуск\n": ["P1", "P2"],
            "## Fase 1: Código\n## Fase final: Lanzamiento\n": ["P1", "P2"],
            "## Primeira etapa: Código\n## Última etapa: Lançamento\n": ["P1", "P2"],
            "## Prima fase: Codice\n## Ultima fase: Lancio\n": ["P1", "P2"],
            "## Étape 1 : Code\n## Dernière étape : Lancement\n": ["P1", "P2"],
            "## 1. Phase: Entwurf\n## 2. Phase: Bau\n## Letzte Phase: Start\n": ["P1", "P2", "P3"],
            "## Etap 1: Kod\n## Ostatni etap: Start\n": ["P1", "P2"],
            "## 第一阶段：设计\n## 第二阶段：开发\n## 最终阶段：上线\n": ["P1", "P2", "P3"],
            "## 第1段階：設計\n## 第2段階：開発\n## 最終段階：公開\n": ["P1", "P2", "P3"],
            "## Phase: Design\n## Phase: Launch\n": ["P1", "P2"],
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(self.ids(text), expected)
        last = intake.detect("## Phase 1: Build\n## Phase 2: Test\n## Final phase: Launch\nDone when:\n- It is online").stages[-1]
        self.assertEqual((last.label, last.title, last.criteria), ("Final phase", "Launch", ["It is online"]))

    def test_an_ordinal_in_a_sentence_is_no_stage(self) -> None:
        for text in ("The first step of the wizard fails.", "## Final phase of the moon\n## Notes\n", "First step: fix the login."):
            with self.subTest(text=text):
                self.assertEqual(self.ids(text, "GOAL"), [])

    def test_the_steps_that_reproduce_a_defect_are_no_stages(self) -> None:
        cases = (
            "The export crashes.\n\nSteps to reproduce:\nStep 1: open the report\nStep 2: press Export\nStep 3: see the error\n",
            "# Bug\n\n## Steps to reproduce\n\n### Step 1\nOpen.\n### Step 2\nPress.\n### Step 3\nSee.\n## Notes\nx",
            "Step 1: open\nStep 2: press Export\nStep 3: look\n\nExpected: a file\nActual: an error",
            "Экспорт падает.\n\nШаги воспроизведения:\n- Шаг 1: открыть\n- Шаг 2: нажать\n",
            "Schritte zum Reproduzieren:\nSchritt 1: öffnen\nSchritt 2: klicken\n",
        )
        for text in cases:
            with self.subTest(text=text):
                self.assertEqual(self.ids(text, "GOAL"), [])
        both = cases[0] + "\n## Phase 1: Fix the export\n## Phase 2: Add a test\n"
        self.assertEqual(self.ids(both), ["P1", "P2"])
        self.assertEqual(self.ids("Step 1: write the code\nStep 2: write the tests"), ["P1", "P2"])


class NothingLostTest(unittest.TestCase):
    """The safety net: what the rules cannot read is a question or an entry a plan has to answer."""

    def asked(self, text: str) -> list[str]:
        return [item["label"] for item in intake.detect(text).ambiguous]

    def test_numbers_in_forms_no_rule_reads_are_asked_about(self) -> None:
        for line, label, stage in (
            ("## Phases 2 and 3: Publish", "Phases 2 and 3", "Phases-2-and-3"), ("## Phase 2-3: B", "Phase 2-3", "Phase-2-3"),
            ("## Phase 3, C", "Phase 3", "P3"), ("## Phase 4/5: K", "Phase 4/5", "Phase-4-5"),
            ("## Phase 6→ F", "Phase 6", "P6"), ("## Phase-9: I", "Phase-9", "P9"), ("- Phase 7 → G", "Phase 7", "P7"),
            ("## Phase 3+: later", "Phase 3+", "P3"), ("**Phase Thirteen: X**", "Phase Thirteen", "Phase-Thirteen"),
            ("## Stage 3: other word", "Stage 3", "P3"),
        ):
            with self.subTest(line=line):
                found = intake.detect(f"## Phase 1: A\na\n\n{line}\nb\n")
                self.assertEqual([item["label"] for item in found.ambiguous], [label])
                self.assertEqual([item.id for item in found.alternative], ["P1", stage])

    def test_common_forms_are_read_as_they_are(self) -> None:
        for text, expected in (
            ("## 🚀 Phase 1: A\n## ✅ Phase 2: B\n", ["A", "B"]), ("## 1. Phase 1: A\n## 2. Phase 2: B\n", ["A", "B"]),
            ("- Phase 1: A\n- Phase 2 (optional): B\n", ["A", "B (optional)"]),
            ("Phase Nine: C\n\nPhase Ten: D\n", ["C", "D"]), ("第十一阶段：调研\n第十二阶段：设计\n", ["调研", "设计"]),
        ):
            with self.subTest(text=text):
                found = intake.detect(text)
                self.assertEqual(([stage.title for stage in found.stages], found.ambiguous), (expected, []))

    def test_what_speaks_about_a_stage_or_numbers_its_steps_is_not_asked_about(self) -> None:
        for text in (
            "## Phase 1: A\nPhase 1 comes before Phase 2.\n### Step 1: x\n### Step 2: y\n## Phase 2: B\nPhases 1 and 2 are small.\n",
            "The phase 2 trial is over and phase 3 begins.",
        ):
            self.assertEqual(self.asked(text), [])

    def test_the_sections_between_and_beside_belong_to_the_question(self) -> None:
        found = intake.detect(
            "## Discovery\na\n## Design\nb\n## Content migration\nc\n## Launch\nd\n## Party\ne\n## Risks\nr\n")
        self.assertEqual([item.id for item in found.alternative], ["Discovery", "Design", "Content-migration", "Launch"])
        self.assertEqual([(item["id"], item["text"]) for item in found.alternative_unread if item["kind"] == "stage"],
                         [("U5", "Party")])

    def test_steps_of_a_plan_about_a_defect(self) -> None:
        for text, titles in (
            ("## Step 1: Reproduce the bug\nSteps to reproduce:\n- a\n## Step 2: Fix\n## Step 3: Release\n",
             ["Reproduce the bug", "Fix", "Release"]),
            ("# Bug\n## Steps to reproduce\n1. open\n2. click\n\nExpected: ok\nActual: crash\n\n## Step 1: Add a test\n"
             "## Step 2: Fix\n", ["Add a test", "Fix"]),
            ("Steps to reproduce:\nStep 1: open\nStep 2: click\n\n## Stage 1: Fix\n## Stage 2: Release\n", ["Fix", "Release"]),
            ("Steps to reproduce:\nStep 1: open\nStep 2: click\n\nStep 1: Fix\nStep 2: Release\n", ["Fix", "Release"]),
        ):
            with self.subTest(text=text):
                self.assertEqual([stage.title for stage in intake.detect(text).stages], titles)
        found = intake.detect("When I export, it fails:\nStep 1: open the app\nStep 2: click export\nStep 3: see an empty file\n")
        self.assertEqual((found.mode, found.stages, len(found.alternative), found.recommended), ("GOAL", [], 3, "text"))
        self.assertEqual(len(found.ambiguous), 3)

    def test_code_blocks_hide_no_stage(self) -> None:
        for block in ("````\n```\nx\n````", "```\n~~~\n```", "```\nnever closed"):
            with self.subTest(block=block):
                found = intake.detect(f"## Phase 1: A\n{block}\n## Phase 2: B\n## Phase 3: C\n")
                self.assertEqual([stage.id for stage in found.stages], ["P1", "P2", "P3"])

    def test_the_same_name_later_in_a_table_is_another_stage(self) -> None:
        found = intake.detect("| Phase | Acceptance |\n|---|---|\n| Build | a |\n| Build | b |\n| Test | c |\n| Build | d |\n")
        self.assertEqual([(stage.id, stage.criteria) for stage in found.stages],
                         [("Build", ["a", "b"]), ("Test", ["c"]), ("Build-2", ["d"])])
        self.assertEqual(self.asked("## Phase 1: A\n## Phase 1: B\n## Phase 2: C\n"), ["Phase 1"])


class UnreadCriteriaTest(unittest.TestCase):
    """What stands among the criteria is a criterion or an entry of its own, never nothing."""

    def read(self, body: str) -> tuple[list[str], list[str]]:
        found = intake.detect(f"## Phase 1: A\n{body}\n## Phase 2: B\n")
        return found.stages[0].criteria, [item["text"] for item in found.unread if item["kind"] not in intake.SOFT]

    def test_everything_under_a_heading_of_criteria_belongs_to_them(self) -> None:
        self.assertEqual(self.read("### Acceptance criteria\n#### Functional\n- f1\n\n#### Speed\n- s1\n\nSecurity:\n- x"),
                         (["f1", "s1"], ["Security: x"]))
        self.assertEqual(self.read("### Acceptance criteria\n| # | Criterion |\n|---|---|\n| 1 | one |\n| 2 | two |"),
                         (["one", "two"], []))
        self.assertEqual(self.read("### Acceptance criteria\nThe page loads.\n\nThe button works."),
                         ([], ["The page loads.", "The button works."]))

    def test_what_stands_between_and_after_the_items(self) -> None:
        self.assertEqual(
            self.read("Done when:\n\nThe following must hold.\n\n- a\n  ```\n  curl x\n  ```\n- b\n\n> said\n\n- c\nwrapped"),
            (["a", "b", "c wrapped"], ["The following must hold.", "code: curl x", "said"]))
        self.assertEqual(self.read("Done when:\n- a\n\nPerformance:\n- fast"), (["a"], ["Performance: fast"]))
        self.assertEqual(self.read("Done when:\n- a\n\nTasks:\n- code it"), (["a"], ["Tasks: code it"]))
        self.assertEqual(self.read("Done when:\n- a\n  - Acceptance: b\n- c"), (["a", "b", "c"], []))
        long = "Things the team wants as acceptance criteria for the whole release"
        self.assertEqual(self.read(f"{long}\n- a"), ([], [f"{long}: a"]))

    def test_a_row_with_more_cells_than_the_head(self) -> None:
        self.assertEqual(self.read("Criteria:\n\n| Page | Limit |\n|---|---|\n| home | 2 s | on a phone |\n"),
                         (["Page: home; Limit: 2 s; on a phone"], []))

    def test_what_counts_for_nothing_is_named(self) -> None:
        found = intake.detect(
            "| Phase | Days |\n|---|---|\n| Setup | 1 |\n| API | 2 |\n| Total | 3 |\n\n## Phase 1: Setup\n"
            "### Acceptance criteria\n- a\n#### Notes\n- only EUR\n- later\n## Phase 2: API\nDone when:\n- b\n\n"
            "The rest is prose.\n<!-- hidden\nas well -->\n")
        self.assertEqual([stage.criteria for stage in found.stages], [["a"], ["b"]])
        self.assertEqual(([(item["kind"], item["text"]) for item in found.unread], found.ambiguous),
                         ([("unplaced", "in no phase: Phase | Days; Total | 3"), ("besides", "besides its title and criteria, "
                            "phase P1 says: (1) #### Notes | - only EUR | - later"), ("besides", "besides its title and "
                            "criteria, phase P2 says: (1) The rest is prose. | <!-- hidden | as well -->")], []))
        self.assertEqual([line for line in found.evidence if "passed over" in line], [
            "line 5: passed over: the row 'Total' adds up the others and is no stage",
            "lines 11 to 12: passed over: stands under 'Notes' among the criteria",
            "line 17: passed over: is a paragraph after the list of criteria",
            "lines 18 to 19: passed over: it is a comment",
        ])

    def test_criteria_that_several_stages_share(self) -> None:
        found = intake.detect("## Phase 1: A\n## Phase 2: B\n## Acceptance criteria\n- all of it works\n### Phase 1\n- a1\n"
                              "### Phase 2\n- b1\n")
        self.assertEqual([stage.criteria for stage in found.stages], [["a1"], ["b1"]])
        self.assertEqual([(item["id"], item["stage"], item["text"]) for item in found.unread],
                         [("U1", None, "all of it works")])

    def test_more_words(self) -> None:
        for word in ("Abnahme", "DoD", "Готово когда", "Condiciones de aceptación", "Acceptatiecriteria", "Умови приймання"):
            with self.subTest(word=word):
                self.assertEqual(self.read(f"{word}:\n- a")[0], ["a"])


class AmbiguousStagesTest(unittest.TestCase):
    """What may be a stage is named and asked about, never dropped and never decided."""

    def test_marks_in_another_form(self) -> None:
        text = "## Phase 1: Build\nCode.\n## Phase 2: Test\nTests.\n\n**Phase 3: Launch**\n\nDone when:\n- It is online\n"
        found = intake.detect(text)
        self.assertEqual((found.mode, [stage.id for stage in found.stages]), ("PLAN", ["P1", "P2"]))
        self.assertEqual(found.ambiguous, [{"line": 6, "label": "Phase 3", "title": "Launch", "criteria": ["It is online"]}])
        self.assertEqual([stage.id for stage in found.alternative], ["P1", "P2", "P3"])
        # Read as a stage, its criterion belongs to it and no longer to the stage before.
        self.assertEqual([found.stages[1].criteria, found.alternative[1].criteria, found.alternative[2].criteria],
                         [["It is online"], [], ["It is online"]])
        stored = found.to_dict()
        self.assertEqual((len(stored["ambiguous"]), len(stored["alternative"])), (1, 3))

    def test_names_without_a_stage_word(self) -> None:
        cases = {
            "| Activity | Output |\n|---|---|\n| Discovery | Notes |\n| Design | Mock |\n| Launch | Page |\n":
                ("GOAL", ["Discovery", "Design", "Launch"]),
            "| Week | Phase | Output |\n|---|---|---|\n| 1-2 | Concept | Notes |\n| 3 | Go live | Page |\n":
                ("GOAL", ["Concept", "Go-live"]),
            "# Site\n## Discovery\na\n## Design\nb\n## Launch\nc\n": ("GOAL", ["Discovery", "Design", "Launch"]),
            "## Discovery phase\na\n## Build phase\nb\n": ("GOAL", ["Discovery", "Build"]),
            "1. Discovery: talk\n2. Design: draw\n3. Launch: publish\n": ("GOAL", ["Discovery", "Design", "Launch"]),
        }
        for text, (mode, expected) in cases.items():
            with self.subTest(text=text):
                found = intake.detect(text)
                self.assertEqual((found.mode, [stage.id for stage in found.alternative]), (mode, expected))
                self.assertTrue(found.ambiguous)
                self.assertTrue(any("the owner is asked" in line for line in found.evidence))

    def test_a_section_beside_marked_stages_has_its_own_question(self) -> None:
        found = intake.detect("## Phase 1: Build\n## Phase 2: Test\n## Launch\nPublish it.\n")
        self.assertEqual(([stage.id for stage in found.stages], found.ambiguous), (["P1", "P2"], []))
        peer, = found.to_dict()["peers"]
        self.assertEqual((peer["line"], peer["stage"]["id"], peer["stage"]["text"]), (3, "Launch", "Publish it."))

    def test_ordinary_text_is_not_asked_about(self) -> None:
        for text in (
            "# Spec\n## Overview\n## Design\n## Testing\n",
            "## Phase 1: Build\n- Phase 1.1: core\n## Phase 2: Test\n### Notes\n",
            "Overview:\n- Phase 1: a\n- Phase 2: b\n\n## Phase 1\nText\n## Phase 2\nText\n",
            "| Field | Type |\n|---|---|\n| name | text |\n| release | date |\n",
            "## The next phase\nLater.\n## Another phase\nx\n",
        ):
            with self.subTest(text=text):
                found = intake.detect(text)
                self.assertEqual((found.ambiguous, found.alternative), ([], []))
                self.assertNotIn("ambiguous", found.to_dict())
                self.assertEqual(found.peers, [])



class PeersTest(unittest.TestCase):
    """What stands beside the phases like one of them is never the text or the criterion of the phase before it: it is a
    phase, or a question names it with its own title and criterion, and as a phase it takes its criterion along."""

    def test_a_phase_without_its_marker_in_every_form_and_language(self) -> None:
        tried = 0
        for language in forms.LANGUAGES:
            with self.subTest(language=language):
                bad = []
                for case in forms.cases(language, sizes=(3, 4) if language == "en" else (3,)):
                    tried += 1
                    fault = forms.fault(forms.written(case), case)
                    if fault is not None:
                        bad.append((case, fault))
                self.assertEqual(bad[:5], [], len(bad))
        self.assertGreater(tried, 25_000)

    def test_what_stands_around_the_phases_changes_nothing(self) -> None:
        tried = 0
        for language in ("en", "ru", "ar", "he"):
            for how in forms.AROUND:
                bad = []
                for case in forms.cases(language):
                    if case.separator not in ("stop", "dash", "bracket") or case.style == "bold label":
                        continue
                    text = forms.around(forms.written(case), how, case)
                    if text is None:
                        continue
                    tried += 1
                    fault = forms.fault(text, case)
                    if fault is not None:
                        bad.append((case, fault))
                with self.subTest(language=language, around=how):
                    self.assertEqual(bad[:5], [], len(bad))
        self.assertGreater(tried, 5000)

    def test_a_phase_of_the_corpus_that_loses_its_marker_is_asked_about(self) -> None:
        with open(Path(__file__).with_name("plan_corpus.json"), encoding="utf-8") as handle:
            corpus = json.load(handle)
        tried = 0
        for entry in corpus:
            found = intake.detect(entry["text"], from_plan_flag=True)
            if found.mode != "PLAN" or len(found.stages) < 2 or found.ambiguous or found.peers:
                continue
            if entry["name"] == "crit grouped by phase":
                continue  # its criteria stand in another section, below its number, and not with it
            lines = entry["text"].replace("\r", "").split("\n")
            for stage in found.stages:
                before, label, behind = lines[stage.line - 1].partition(stage.label)
                if not stage.criteria or not stage.title or stage.title not in behind or "|" in before + behind:
                    continue
                bare = before + re.sub(r"^\s*[:：.)–—-]+\s*", "", behind).lstrip()
                text = "\n".join([*lines[:stage.line - 1], bare, *lines[stage.line:]])
                name = stage.title.split(":")[0]
                tried += 1
                with self.subTest(document=entry["name"], title=stage.title):
                    again = intake.detect(text, from_plan_flag=True)
                    kept = [other.criteria for other in again.stages if name in other.title]
                    question = reading.read(text, file=True, found=again, proposed=again.mode != "PLAN").show()
                    self.assertTrue(f'"{squeeze(bare)}"' in question or kept == [stage.criteria] or re.search(
                        rf'(?m)^Phase \d+ \(.*\): "{re.escape(name)}', question) is not None, question)
        self.assertGreater(tried, 250)

    HEADS = (("Phase", "Name", "Done when"), ("#", "Phase", "Done when"), ("Stage", "Title", "Acceptance criteria"),
             ("Étape", "Nom", "Terminé quand"), ("المرحلة", "الاسم", "تم عندما"), ("שלב", "שם", "הושלם כאשר"),
             ("Этап", "Название", "Готово, когда"), ("Phase", "Owner", "Name", "Done when"))
    ROWS = (("1", "Soil", "c0 holds"), ("2", "Planting", "c1 holds"), ("3", "Harvest", "c2 holds"))
    WANTED = [("Soil", ["c0 holds"]), ("Planting", ["c1 holds"]), ("Harvest", ["c2 holds"])]
    OPEN = ("TBD", "tbd", "-", "–", "—", "--", "?", "…", "...", "n/a", "N/A", "to be defined", "T.B.D.", "`TBD`", "**TBD**")

    def rows(self, head: tuple[str, ...]) -> list[list[str]]:
        return [[row[0], ("Ann", "Bob")[number % 2], *row[1:]] if len(head) == 4 else list(row)
                for number, row in enumerate(self.ROWS)]

    def read(self, rows: list[list[str]]) -> intake.Detection:
        return intake.detect(forms.table([rows[0], ["---"] * len(rows[0]), *rows[1:]]), from_plan_flag=True)

    def test_the_columns_of_a_table_may_stand_in_any_order(self) -> None:
        for head in self.HEADS:
            for order in itertools.permutations(range(len(head))):
                with self.subTest(head=[head[place] for place in order]):
                    found = self.read([[row[place] for place in order] for row in (list(head), *self.rows(head))])
                    self.assertEqual(forms.shape(forms.agreed(found)), self.WANTED)

    def test_a_repeated_head_a_rule_and_an_empty_row_are_no_phases(self) -> None:
        for head in self.HEADS:
            width = len(head)
            for noise in ([list(head)], [["---"] * width], [list(head), ["---"] * width], [[""] * width], [["-"] * width],
                          [[f"**{cell}**" for cell in head]], [[cell.upper() for cell in head]], [[":---:"] * width]):
                for place in range(4):
                    rows = self.rows(head)
                    with self.subTest(head=head, noise=noise, place=place):
                        found = self.read([list(head), *rows[:place], *noise, *rows[place:]])
                        self.assertEqual((forms.shape(found.stages), forms.questions(found)), (self.WANTED, ""))
        two = "| Phase | Name | Done when |\n|---|---|---|\n| 1 | Soil | a |\n| Phase | Title | Acceptance |\n|---|---|---|\n| 2 | Planting | b |\n"
        self.assertEqual(forms.shape(intake.detect(two).stages), [("Soil", ["a"]), ("Planting", ["b"])])

    def test_a_row_that_goes_on_belongs_to_the_row_before_it(self) -> None:
        found = self.read([["#", "Phase", "Done when"], ["1", "Soil", "a"], ["", "", ""], ["2", "Planting", "b"], ["", "", "and c"],
                           ["3", "Harvest", "d"]])
        self.assertEqual(forms.shape(found.stages), [("Soil", ["a"]), ("Planting", ["b", "and c"]), ("Harvest", ["d"])])

    def test_a_number_that_comes_twice_with_another_name_is_asked_about(self) -> None:
        for text in ("| # | Phase | Done when |\n|---|---|---|\n| 1 | Soil | a |\n| 1 | Harvest | b |\n| 2 | Sale | c |\n",
                     "| Phase | Done when |\n|---|---|\n| Phase 1: Soil | a |\n| Phase 1: Harvest | b |\n| Phase 2: Sale | c |\n"):
            with self.subTest(text=text):
                found = intake.detect(text)
                self.assertEqual([(item["title"], item["criteria"]) for item in found.ambiguous], [("Harvest", ["b"])])
                self.assertEqual(forms.shape(found.alternative), [("Soil", ["a"]), ("Harvest", ["b"]), ("Sale", ["c"])])

    def test_a_placeholder_is_no_number_no_title_and_no_criterion(self) -> None:
        for head in self.HEADS:
            for number in range(3):
                for sign in (*self.OPEN, ""):
                    for part, column in (("number", 0), ("title", len(head) - 2), ("criterion", len(head) - 1)):
                        rows = self.rows(head)
                        rows[number][column] = sign
                        with self.subTest(head=head, number=number, sign=sign, part=part):
                            self.open_part(self.read([list(head), *rows]), number, part, head[-1])
        for lead, indent in (("- ", "  "), ("1. ", "   "), ("## ", ""), ("**", ""), ("", "")):
            for number in range(3):
                for sign in self.OPEN:
                    for part in ("number", "title", "criterion"):
                        lines = []
                        for place, (count, title, said) in enumerate(self.ROWS):
                            if place == number:
                                count, title, said = (sign if part == name else value for name, value in (
                                    ("number", count), ("title", title), ("criterion", said)))
                            name = f"Phase {count}: {title}"
                            lines += [f"**{name}**" if lead == "**" else lead + name, f"{indent}Done when: {said}", ""]
                        with self.subTest(lead=lead, number=number, sign=sign, part=part):
                            self.open_part(intake.detect("\n".join(lines), from_plan_flag=True), number, part, "still open")

    def open_part(self, found: intake.Detection, number: int, part: str, named: str) -> None:
        wanted: list[tuple[str, list[str]]] = [(title, list(criteria)) for title, criteria in self.WANTED]
        title, criteria = wanted[number]
        if part != "number":
            wanted[number] = ("", criteria) if part == "title" else (title, [])
        self.assertEqual(forms.shape(forms.agreed(found)), wanted)
        if part == "number":
            self.assertTrue(title in forms.questions(found) or (title, criteria) in forms.shape(found.stages))
        elif part == "title":
            self.assertIn(criteria[0], forms.questions(found))
        else:
            self.assertIn(named, "".join(item["text"] for item in [*found.unread, *found.alternative_unread]))

    def test_a_milestone_above_the_phases_neither_vanishes_nor_takes_over(self) -> None:
        phases = "## Phase 1: Soil\n\nDone when:\n- a\n\n## Phase 2: Planting\n\nDone when:\n- b\n\n"
        for word in ("Milestone", "Part", "Stage"):
            with self.subTest(word=word):
                found = intake.detect(f"# {word} 2: Payments\n\n{phases}")
                self.assertEqual(forms.shape(found.stages), [("Soil", ["a"]), ("Planting", ["b"])])
                self.assertIn(f"{word} 2: Payments", found.unread[0]["text"])
                self.assertEqual(forms.questions(found), "")
                # One with a criterion and no phase of its own may be a phase: it is asked about with both.
                found = intake.detect(f"# {word} 1: Base\n\n{phases}# {word} 2: Payments\n\nDone when:\n- money moves\n")
                self.assertEqual(forms.shape(found.stages), [("Soil", ["a"]), ("Planting", ["b"])])
                for part in (f"{word} 2: Payments", "money moves"):
                    self.assertIn(part, forms.questions(found))
        found = intake.detect("# Milestone 2: Payments\nDone when: money moves\n\n" + phases)
        self.assertEqual(forms.shape(found.stages), [("Soil", ["a"]), ("Planting", ["b"])])
        self.assertIn(("criteria", None, "money moves"), [(item["kind"], item["stage"], item["text"]) for item in found.unread])
        self.assertEqual(forms.shape(intake.detect(
            "# Phase 1: A\n\n## Step 1: x\n\n## Step 2: y\n\n# Phase 2: B\n\n## Step 1: z\n").stages), [("A", []), ("B", [])])

    def test_the_name_in_front_of_a_criterion_is_never_dropped(self) -> None:
        for text, head, said in (
            ("Harvest. Done when: c", "Harvest", "c"), ("**Harvest.** Done when: c", "**Harvest**", "c"),
            ("**Harvest** – *Done when:* c", "**Harvest**", "c"), ("**Harvest. Done when: c**", "**Harvest**", "c"),
            ("Harvest. **Done when:** **c** x", "Harvest", "**c** x"), ("Harvest (done when: c (d)) in May", "Harvest in May", "c (d)"),
            ("Harvest done when: c", "Harvest", "c"), ("Harvest - Done when - c", "Harvest", "c"), ("收获验收标准：c", "收获", "c"),
            ("Harvest. Done when:", "Harvest", ""), ("Phase 1 acceptance criteria: a", "Phase 1", "a"),
        ):
            with self.subTest(text=text):
                found = split_tail(text)
                assert found is not None
                self.assertEqual((found.head, found.said), (head, said))
        for text in ("Done when: c", "Acceptance criteria for this phase: c", "Overall acceptance criteria: c",
                     "The page is done when all pass", "Water is dear. We are done when we are tired: that is a joke.",
                     "After that there is the barn rehearsal, done when no booking is lost."):
            self.assertIsNone(split_tail(text), text)
        # A task inside a phase that says its own criterion: the criterion is one of the phase, the name stays in a row.
        found = intake.detect("## Phase 1: A\n\n- Write the parser. Done when: all files parse\n\n## Phase 2: B\n\nDone when:\n- b\n")
        self.assertEqual(found.stages[0].criteria, ["all files parse"])
        self.assertIn("Write the parser", found.unread[0]["text"])
        self.assertEqual(forms.questions(found), "")

    def test_ordinary_text_becomes_no_phase(self) -> None:
        body = "## Phase 1: Soil\n\nDone when:\n- a\n\n## Phase 2: Planting\n\nDone when:\n- b\n\n"
        items = "- Phase 1: Soil. Done when:\n  - pH is right. It holds\n  - Fence stands\n- Phase 2: Planting. Done when:\n  - rows\n"
        for text in (body + "## Notes\n\nWater is dear. We are done when we are tired: that is a joke.\n",
                     body + "The work ends in May. Everybody is glad.\n", "The farm grows.\n\n" + body,
                     items, items + "- Risks\n", items + "\nWe sell what grows. It takes a year.\n",
                     body.replace("Done when:\n- a", "- dig\n- rake\n\nDone when:\n- a")):
            with self.subTest(text=text):
                found = intake.detect(text, from_plan_flag=True)
                self.assertEqual([stage.title for stage in found.stages], ["Soil", "Planting"])
                self.assertEqual(forms.questions(found), "")

    def test_digits_and_marks_of_direction(self) -> None:
        found = intake.detect("## \u200fשלב\u200f 1\u200f: אדמה\n\nהושלם כאשר:\n- a\n\n## שלב ב': שתילה\n\nהושלם כאשר:\n- b\n")
        self.assertEqual([(stage.id, stage.title, stage.criteria) for stage in found.stages], [("P1", "אדמה", ["a"]), ("P2", "שתילה", ["b"])])
        for text in ("- المرحلة ١: التربة. تم عندما: خلال ٣ أيام\n- المرحلة ٢: الزراعة. تم عندما: b\n",
                     "١. المرحلة ١: التربة. تم عندما: خلال ٣ أيام\n٢. المرحلة ۲: الزراعة. تم عندما: b\n",
                     "## المرحلة الأولى: التربة\n\nمعايير القبول:\n- خلال ٣ أيام\n\n## المرحلة الثانية: الزراعة\n\nمعايير القبول:\n- b\n"):
            with self.subTest(text=text):
                found = intake.detect(text)  # the criterion keeps its own digits
                self.assertEqual([(stage.id, stage.title, stage.criteria) for stage in found.stages],
                                 [("P1", "التربة", ["خلال ٣ أيام"]), ("P2", "الزراعة", ["b"])])


class CorpusTest(unittest.TestCase):
    """Whole documents and what is read of them: stages with their criteria, questions, and what is not understood.

    ``plan_corpus.json`` was written from the results after they were read
    one by one. A change of a rule that changes an entry has to be meant.
    """

    def test_every_document_is_read_as_recorded(self) -> None:
        with open(Path(__file__).with_name("plan_corpus.json"), encoding="utf-8") as handle:
            corpus = json.load(handle)
        self.assertGreater(len(corpus), 420)
        for entry in corpus:
            with self.subTest(document=entry["name"]):
                found = intake.detect(entry["text"], from_plan_flag=entry.get("plan_file", False))

                def listed(stages: list[intake.Stage]) -> list[list[object]]:
                    return [[stage.id, stage.title, stage.criteria] for stage in stages]

                self.assertEqual((found.mode, listed(found.stages)), (entry["mode"], entry["stages"]))
                for soft, key in ((False, "unread"), (True, "read_as_text")):
                    texts = [item["text"] for item in found.unread if (item["kind"] in intake.SOFT) == soft]
                    self.assertEqual(texts, entry.get(key, []))
                self.assertEqual([[*listed([peer.stage])[0], peer.recommended] for peer in found.peers],
                                 entry.get("sections", []))
                self.assertEqual([item["label"] for item in found.ambiguous], entry.get("asked", []))
                self.assertEqual(listed(found.alternative), entry.get("alternative", []))
                self.assertEqual(found.recommended if found.ambiguous else "phases", entry.get("recommended", "phases"))

    @staticmethod
    def _lost(text: str) -> list[str]:
        """The lines of a plan that neither its stages nor its unread entries nor the evidence give back.

        A line of a stage has to be in the text or the title of a stage. An
        item, a paragraph, a row or code below a label of criteria has to be
        more than that: a criterion, an entry that was not read, or a line
        the evidence names. The rule is written here a second time and simpler
        than in the module: only plain labels, and only until the next heading.
        """
        found = intake.detect(text)
        if found.mode != "PLAN":
            return []

        def bare(value: str) -> str:
            return "".join(sign for sign in value.casefold() if sign.isalnum())

        def named(pattern: str) -> set[int]:
            return {number for line in found.evidence
                    if (match := re.match(rf"lines? ([0-9]+)(?: to ([0-9]+))?: {pattern}", line))
                    for number in range(int(match[1]), int(match[2] or match[1]) + 1)}

        passed, marks = named("passed over"), named(".* (?:(?:marks|names) stage|may be a stage) ")
        read = [bare(item) for stage in found.stages for item in stage.criteria]
        read += [bare(item["text"]) for item in found.unread]
        asked = [peer.stage for peer in found.peers]
        kept = [*read, *(bare(value) for stage in [*found.stages, *asked] for value in (stage.title, stage.body))]
        lost = []
        lost += CorpusTest._unnamed_sections(text, found, kept)
        stage = criteria = fence = False
        lines = text.split("\n")
        for number, line in enumerate(lines, start=1):
            if re.match(r"\s*(```|~~~)", line):
                fence = not fence
                continue
            heading = not fence and re.match(r"#{1,6} ", line) is not None
            if heading:
                stage = re.match(r"## Phase [0-9]+: ", line) is not None
                criteria = False
            line = line.rstrip()
            if not fence and re.fullmatch(r"(#+ )?(\*\*)?(Acceptance criteria|Criteria|Done when)(:\*\*|\*\*:?|:)?", line) and (
                heading or line[-1] in ":*"
            ):
                criteria = stage
                continue
            criteria = criteria and number not in marks
            if number in passed or number in marks or not stage or not bare(line):
                continue
            if "|" in line and number < len(lines) and re.match(r"[-:| ]*-[-:| ]*$", lines[number]):
                continue  # the head of a table
            if heading or not criteria:
                parts, places = [re.sub(r"^#+ Phase [0-9]+", "", line)], kept
            elif "|" in line:
                parts, places = [cell for cell in line.split("|") if not bare(cell).isdigit()], read
            elif re.fullmatch(r"\s*([-*+] )?(\*\*.+\*\*:?|[^:]+[:：])", line):
                parts, places = [line], kept  # another label
            else:
                item = re.sub(r"^\s*([-*+]|[0-9]+[.)])\s+(\[.\]\s+)?", "", line)
                parts, places = [item if any(bare(item) in entry for entry in read) else re.split("[:：]", item)[-1]], read
            if any(bare(part) and not any(bare(part) in place for place in places) for part in parts):
                lost.append(f"{number}: {line}")
        return lost

    @staticmethod
    def _unnamed_sections(text: str, found: intake.Detection, kept: list[str]) -> list[str]:
        """The headings beside a stage, on its level below the same parent, that nothing in the result names.

        Each is a stage, a question, an entry the check of the plan answers,
        or a line of the evidence that says what it was taken for.
        """
        if "```" in text or "~~~" in text or "<!--" in text:
            return []
        said = {int(match[1]) for line in found.evidence if (
            match := re.match(r"line ([0-9]+): .*(?:marks stage|names stage|may be a stage|reproduces|the section)", line))}
        rows: dict[tuple[int, str], list[tuple[int, str]]] = {}
        path: dict[int, int] = {}
        for number, line in enumerate(text.split("\n"), start=1):
            if (match := re.match(r"(#{1,6}) (\S.*)", line)) is not None:
                level = len(match[1])
                parent = max((place for depth, place in path.items() if depth < level), default=0)
                path = {**{depth: place for depth, place in path.items() if depth < level}, level: number}
                rows.setdefault((level, str(parent)), []).append((number, match[2]))
        primary = next((level for (level, _), row in rows.items() if any(re.match("Phase 1: ", name) for _, name in row)), 0)
        missed = []
        for (level, _), row in rows.items():
            if level == primary and any(re.match(r"Phase [0-9]+: ", name) for _, name in row):
                for number, name in row:
                    plain = "".join(sign for sign in re.sub(r"^[0-9]+[.)] ", "", name).casefold() if sign.isalnum())
                    label = re.search(r"criteria|when|criter|definition|abnahme|приём|приемки|kriterien|критери|готов|标准|基準", name, re.IGNORECASE)
                    if number not in said and plain and not label and not any(plain in place for place in kept):
                        missed.append(f"{number}: ## {name}")
        return missed

    def test_no_line_of_a_stage_is_lost(self) -> None:
        with open(Path(__file__).with_name("plan_corpus.json"), encoding="utf-8") as handle:
            texts = [entry["text"] for entry in json.load(handle)]
        for text in texts:
            with self.subTest(text=text):
                self.assertEqual(self._lost(text), [])
        lines = [line for text in texts for line in text.replace("\r", "").split("\n")]
        lines = [line for line in lines if not re.search(r"```|~~~|<!--|-->|<h[1-6]|<details|> ?#|^ *(=+|--+) *$", line)]  # one alone changes all below it
        lines += ["```\nmake all\n```", "<!-- not yet -->"] * 5
        chance = random.Random(20)
        for _ in range(1500):
            body = [chance.choice(lines) for _ in range(chance.randint(3, 25))]
            text = "\n".join(["## Phase 1: Alpha", chance.choice(["Criteria:", "### Acceptance criteria"]), *body])
            with self.subTest(text=text):
                self.assertEqual(self._lost(text), [])
                found = intake.detect(text)
                for stages in (found.stages, found.alternative, [peer.stage for peer in found.peers]):
                    self.assertEqual(len({stage.id for stage in stages}), len(stages))

    @staticmethod
    def _parts(text: str) -> list[tuple[int, str]]:
        """Every heading, cell, item of the two upper levels and line in bold, by a rule simpler than the module's."""
        found: list[tuple[int, str]] = []
        lines = text.replace("\r", "").split("\n")
        fence = comment = table = False
        indents: list[int] = []
        for number, line in enumerate(lines, start=1):
            if re.match(r"\s*(```|~~~)", line):
                fence = not fence
            comment = comment or "<!--" in line
            ended, comment = comment, comment and "-->" not in line
            if fence or ended or re.match(r"\s*(```|~~~)", line):
                continue
            if "|" not in line:
                table = False
            if (item := re.match(r"(\s*)(?:[-*+]|[0-9]+[.)])\s+(\S.*)", line)) is not None:
                depth = len(item[1].expandtabs(4))
                indents = [*(indent for indent in indents if indent < depth), depth]
                if len(indents) <= 2:
                    found.append((number, item[2]))
                continue
            if line.strip():
                indents = [] if not line.startswith((" ", "\t")) else indents
            if "|" in line:
                if table:
                    found += [(number, cell) for cell in re.split(r"(?<!\\)\|", line)]
                table = table or re.fullmatch(r"[-:| ]*-[-:| ]*", line) is not None
            elif (head := re.match(r" {0,3}#{1,6}\s+(\S.*)", line) or re.match(r"((?:\*\*|__)\S.*)", line)) is not None:
                found.append((number, head[1]))
        return [(number, part) for number, part in found if any(sign.isalpha() for sign in part)
                and not (len(part.split()) <= 6 and intake._CRITERIA.search(part))]

    @staticmethod
    def _bare(value: str) -> str:
        return "".join(sign for sign in re.sub(r"<[^<>]*>", "", value).casefold() if sign.isalnum())

    @classmethod
    def _in(cls, part: str, place: str) -> bool:
        """Whether a text gives a part back: word for word, or every word of it where a mark or a link stood between them."""
        def words(value: str) -> set[str]:
            return set(re.findall(r"[^\W\d_]+", value.casefold()))

        plain = re.sub(r"\]\([^()]*\)|\{#[^{}]*\}|^\[[ xX]\]|<[^<>]*>", " ", part)
        return cls._bare(part) in cls._bare(place) or words(plain) <= words(place)

    def test_every_part_of_a_document_is_somewhere(self) -> None:
        """The net under every rule: a part is in a stage, in a question or in a row the check of the plan has to give."""
        with open(Path(__file__).with_name("plan_corpus.json"), encoding="utf-8") as handle:
            corpus = json.load(handle)
        tried = 0
        for entry in corpus:
            found = intake.detect(entry["text"], from_plan_flag=entry.get("plan_file", False))
            readings = [(found.stages, found.unread)] if found.stages or entry.get("plan_file") else []
            readings += [(found.alternative, found.alternative_unread)] if found.alternative else []
            for stages, unread in readings:
                asked = [peer.stage for peer in found.peers]
                kept = [part for stage in [*stages, *asked]
                        for part in (f"{stage.label} {stage.title}", stage.title, stage.body, *stage.criteria)]
                for peer in found.peers:  # a section may be called text: what it holds is named then as well
                    without = [item["text"] for item in [*unread, *peer.unread]]
                    for number, part in self._parts(peer.stage.body):
                        with self.subTest(document=entry["name"], part=part, of=peer.stage.title):
                            self.assertTrue(any(self._in(part, place) for place in without))
                kept += [item["text"] for item in unread]
                for number, part in self._parts(entry["text"]):
                    tried += 1
                    with self.subTest(document=entry["name"], line=number, part=part):
                        self.assertTrue(any(self._in(part, place) for place in kept))
        self.assertGreater(tried, 4000)

    def _unheard(self, text: str, plan_file: bool) -> list[str]:
        """The lines of a text that are in no phase, no question, no row and no line of the evidence.

        Lines without a letter or a digit, the number of an item or a row, the signs of a block of code, the
        head of a table and a line that only says that criteria follow are
        left out.
        """
        found = intake.detect(text, from_plan_flag=plan_file)
        missed = []
        readings = [(found.stages, found.unread)] if found.stages or plan_file else []
        readings += [(found.alternative, found.alternative_unread)] if found.alternative else []
        lines = text.replace("\r", "").split("\n")
        for stages, unread in readings:
            rows = [item["text"] for item in unread]
            peers = [peer.stage for peer in found.peers]
            kept = "\n".join([*rows, *(f"{stage.label} {stage.title}\n{stage.body}\n" + "\n".join(stage.criteria)
                                      for stage in [*stages, *peers])])
            words = [set(re.findall(r"\w+", place.casefold())) for place in kept.split("\n")]
            bare = self._bare(kept)
            counted = [range(int(first), int(last) + 1) for row in rows for first, last in re.findall(
                r"from line ([0-9]+) to line ([0-9]+)|lines ([0-9]+) to ([0-9]+)", row) for first, last in [(first, last)] if first]
            for number, line in enumerate(lines, start=1):
                plain = re.sub(r"^[#\s]*[0-9]+[.)]\s|\]\([^()]*\)|\{#[^{}]*\}|<[^<>]*>|\[[ xX]\]", " ", line)
                cells = [set(re.findall(r"\w+", cell.casefold())) for cell in plain.split("|") if not cell.strip().isdigit()]
                if not self._bare(plain) or re.match(r"\s*(?:[-*+] )?(?:```|~~~)", line) or (
                    "|" in line and number < len(lines) and re.fullmatch(r"[-:| ]*-[-:| ]*", lines[number])
                    or len(line.split()) <= 6 and intake._CRITERIA.search(line)
                ):
                    continue
                if self._bare(line) in bare or any(number in span for span in counted) or any(
                        set(re.findall(r"\w+", plain.casefold())) <= place for place in words) or len(cells) > 2 and all(
                        any(cell <= place for place in words) for cell in cells):
                    continue
                if not any(re.match(rf"lines? {number}\b", said) for said in found.evidence):
                    missed.append(f"{number}: {line}")
        return missed

    #: Text that stands in no phase, in the forms of the owner's plans.
    LOOSE = ("After discovery there is a barn rehearsal with growers.", "> The barn rehearsal takes a week.",
             "```mermaid\ngraph LR\nDiscovery-->Barn\n```", "```\nmake barn\n```", "<p>The barn rehearsal</p>")

    def test_every_line_of_a_document_is_somewhere(self) -> None:
        with open(Path(__file__).with_name("plan_corpus.json"), encoding="utf-8") as handle:
            corpus = json.load(handle)
        chance, tried = random.Random(29), 0
        for entry in corpus:
            plan = entry.get("plan_file", False)
            lines = entry["text"].replace("\r", "").split("\n")
            loose = chance.choice(self.LOOSE)
            texts = [entry["text"]]
            if not re.search(r"```|~~~|<!--", entry["text"]):
                at = chance.randint(0, len(lines))
                texts += [f"{loose}\n\n{entry['text']}", f"{entry['text']}\n\n{loose}\n",
                          "\n".join([*lines[:at], "", loose, "", *lines[at:]])]
            for text in texts:
                tried += 1
                with self.subTest(document=entry["name"], text=text):
                    self.assertEqual(self._unheard(text, plan), [])
        self.assertGreater(tried, 1500)

    def test_entries_with_parts_are_never_put_together(self) -> None:
        text = "".join(f"## Phase {n}: Area {n}\n\nLook.\n\n**Shakedown {n}:** with growers.\n\nDone when:\n- a{n}\n\n"
                       for n in range(1, 71)) + "".join(f"## Note {n}\n\nProse {n}.\n\n" for n in range(70))
        entries = intake.detect(text).unread
        self.assertEqual(sum(item["kind"] == "besides" for item in entries), 70)
        self.assertLessEqual(sum(item["kind"] == "section" for item in entries), intake.MAX_SOFT)
        self.assertTrue(any("Shakedown 3:" in item["text"] for item in entries))

    def test_a_gap_after_the_first_list_of_a_phase_is_most_likely_none(self) -> None:
        start, end = "## Phase 1: Discovery\n\nLook.\n\n- ten interviews\n- two reports\n\n", "## Phase 3: Launch\n\nGo.\n"
        for middle, advice, title in (
            ("", "text", ""), ("> [!NOTE]\n> Barn rehearsal\n\n", "phase", "Barn rehearsal"),
            ("| Step | Result |\n|---|---|\n| Barn rehearsal | none lost |\n\n", "phase", "Barn rehearsal"),
            ("Then the barn is tried.\n\n- none lost\n\n", "phase", "Then the barn is tried."),
        ):
            with self.subTest(middle=middle):
                peer, = intake.detect(start + middle + end).peers
                self.assertEqual((peer.recommended, peer.stage.title), (advice, title))

    @staticmethod
    def _run(found: intake.Detection) -> dict[str, Any]:
        """A state as far as the check of a plan reads it, with the plan that keeps every stage."""
        stages = found.to_dict()["stages"]
        return {"project_id": "p", "plan_version": 1, "mode": found.mode, "questions": [], "detection": found.to_dict(),
                "planning": {"asked": [], "mode": "auto"}, "plan": {"phases": [{
                    "id": stage["id"], "title": stage["title"] or stage["label"], "checks": [],
                    "criteria": [{"id": f"{stage['id']}-AC{n}", "text": text,
                                  "origin": "source" if stage["criteria"] else "added"}
                                 for n, text in enumerate(stage["criteria"] or ["it is shown"], 1)]} for stage in stages]}}

    def test_nothing_that_is_taken_out_passes_a_generic_check(self) -> None:
        with open(Path(__file__).with_name("plan_corpus.json"), encoding="utf-8") as handle:
            corpus = json.load(handle)
        chance, tried, repaired = random.Random(28), 0, 0
        for entry in corpus:
            found = intake.detect(entry["text"], from_plan_flag=entry.get("plan_file", False))
            run = self._run(found)
            wanted = planreview.wanted(run)
            parts = self._parts(entry["text"])
            if not wanted or not parts or not run["plan"]["phases"]:
                continue
            tried += 1
            number, part = chance.choice(parts)
            with self.subTest(document=entry["name"], line=number, part=part):
                full = {"project_id": "p", "plan_version": 1, "verdict": "PASS", "gaps": [], "coverage": [
                    {"requirement": f"{item['id']}: {item['text']}", "source": "plan", "status": "covered",
                     "phase": run["plan"]["phases"][0]["id"],
                     "criteria": [run["plan"]["phases"][0]["criteria"][0]["id"]], "checks": [],
                     "note": f"(1) to ({item['parts']}): covered" if "parts" in item else None} for item in wanted]}
                planreview.validate_review(full, state=run)
                rows = [item["id"] for item in wanted if self._in(part, item["text"])]
                holders = [stage for stage in found.stages if self._in(part, f"{stage.label} {stage.title} {stage.body}")]
                self.assertTrue(rows or holders or any(
                    self._in(part, f"{peer.stage.title} {peer.stage.body}") for peer in found.peers))
                for name in rows:
                    generic = {**full, "coverage": [row for row in full["coverage"] if not row["requirement"].startswith(f"{name}:")]}
                    with self.assertRaises(ValidationError) as caught:
                        planreview.validate_review(generic, state=run)
                    self.assertIn(f"{name} is missing", str(caught.exception.problems))
                for stage in holders if found.mode == "PLAN" else []:
                    problems: list[str] = []
                    planning._check_preservation(
                        problems, run["detection"]["stages"],
                        [phase for phase in run["plan"]["phases"] if phase["id"] != stage.id], unread=found.unread)
                    self.assertTrue(any(stage.id in problem for problem in problems))
                # What is in no phase can be made one, at its place and nowhere else.
                item = next((item for item in found.unread if item["kind"] == "unplaced"), None)
                if found.mode == "PLAN" and item is not None and item.get("names") and "last" not in item:
                    repaired += 1
                    title = item["names"][0][1]
                    lines = [stage.line for stage in found.stages]
                    for at in range(len(lines) + 1):
                        problems, new = [], {"id": "Extra", "title": title, "criteria": []}
                        planning._check_preservation(problems, run["detection"]["stages"], [
                            *run["plan"]["phases"][:at], new, *run["plan"]["phases"][at:]], unread=found.unread)
                        fits = all(line <= item["line"] for line in lines[:at]) and all(line >= item["line"] for line in lines[at:])
                        self.assertEqual(not problems, fits, problems)
        self.assertGreater(tried, 400)
        self.assertGreater(repaired, 10)

    #: What no rule reads as a title, with "Barn rehearsal" in it: it is the text of the phase before.
    QUIET_FORMS = {
        "bold lead with text": "**Barn rehearsal:** we try it with growers for a week.",
        "sentence": "After that there is the Barn rehearsal, done when no booking is lost.",
        "more than eight words": "Barn rehearsal with twelve growers from the northern valley over two weekends\n\n- no lost booking",
        "lower case": "then the Barn rehearsal\n\n- no lost booking",
        "code": "```\nBarn rehearsal\n- no lost booking\n```",
        "quotation": "> Barn rehearsal\n>\n> - no lost booking",
        "definition": "Barn rehearsal\n: no lost booking",
        "bold item": "- **Barn rehearsal**\n  - no lost booking",
    }

    def test_the_text_of_a_phase_is_never_silent(self) -> None:
        """It is in a question or in a row the check of the plan has to give, and whole in the brief of the phase."""
        with open(Path(__file__).with_name("plan_corpus.json"), encoding="utf-8") as handle:
            corpus = json.load(handle)
        tried = held = 0
        for entry in corpus:
            whole = intake.detect(entry["text"], from_plan_flag=True)
            lines = entry["text"].replace("\r", "").split("\n")
            if len(whole.stages) < 2 or whole.stages[1].line <= whole.stages[0].line or "|" in lines[whole.stages[1].line - 1]:
                continue
            place = whole.stages[1].line - 1
            for form, part in self.QUIET_FORMS.items():
                text = "\n".join([*lines[:place], "", part, "", *lines[place:]])
                with self.subTest(document=entry["name"], form=form):
                    tried += 1
                    found = intake.detect(text, from_plan_flag=True)
                    asked, rows = self._shown(found)
                    self.assertTrue("Barn rehearsal" in asked or "Barn rehearsal" in rows, rows)
                    run = self._run(found)
                    for stage in found.stages if found.mode == "PLAN" else []:
                        if "Barn rehearsal" not in stage.body:
                            continue
                        held += 1
                        phase = next(phase for phase in run["plan"]["phases"] if phase["id"] == stage.id)
                        said = " ".join([*briefs._source_says(run, phase), *(item["text"] for item in phase["criteria"])])
                        self.assertIn("Barn rehearsal", said)
        self.assertGreater(tried, 1500)
        self.assertGreater(held, 1000)

    #: Documents 0.4.0 read as a plan that are read in another way now, and why.
    CHANGED = {
        # A criterion is longer now: 0.4.0 cut it at the end of its first line, or cut its label off.
        **dict.fromkeys(("nested bullets", "crit para between", "wrapped", "given/when", "nested label and the items after it"),
                        "the whole criterion"),
        # 0.4.0 read a line of signs, or steps that reproduce a defect, or the steps of tasks, or a total.
        "hr stars list": "a line of stars is no criterion",
        **dict.fromkeys(("steps repro", "bug", "steps noLabel", "steps bug nolabel", "bug step fix"), "steps of a defect"),
        **dict.fromkeys(("superpowers", "plan: superpowers"), "the tasks are asked about, not the steps in them"),
        "table name+table": "one stage and a total",
        # What stands in a comment is no stage; it is named.
        **dict.fromkeys(("commented phase", "comment multi", "comment closes later legit"), "a comment"),
        # A table named the stages by other words than their sections, or was about something else, or lost a row.
        **dict.fromkeys(("dependency table", "overview crit in table", "tool: tl top", "tool: v top ov"), "the sections number them"),
        **dict.fromkeys(("other: a table about parts before a table of phases", "tool: g11"), "a table about parts"),
        **dict.fromkeys(("table5+detail2+new6", "toc bullets then other set", "named table + numbered more",
                         "list has crits, sections diff numbering", "owner: table blank"), "asked about"),
        # A heading between two stages took its criteria along, which 0.4.0 gave to the stage before it.
        **dict.fromkeys(("underlined headings", "form: setext eq", "form: setext dash"), "asked about"),
    }

    def test_nothing_of_the_plans_0_4_0_read_is_gone(self) -> None:
        """``plan_040.json`` holds what version 0.4.0 made of the corpus: the stages, their order and their criteria."""
        with open(Path(__file__).with_name("plan_corpus.json"), encoding="utf-8") as handle:
            corpus = json.load(handle)
        with open(Path(__file__).with_name("plan_040.json"), encoding="utf-8") as handle:
            before = json.load(handle)
        self.assertGreater(len(before), 350)
        self.assertLessEqual(set(self.CHANGED), set(before))
        for entry in corpus:
            if entry["name"] not in before or entry["name"] in self.CHANGED:
                continue
            with self.subTest(document=entry["name"]):
                found = intake.detect(entry["text"], from_plan_flag=entry.get("plan_file", False))
                self.assertEqual(found.mode, "PLAN")
                ids = [stage.id for stage in found.stages]
                old = [name for name, _ in before[entry["name"]]]
                self.assertEqual([name for name in ids if name in old], old)
                read = {text for stage in found.stages for text in stage.criteria}
                self.assertEqual([text for _, criteria in before[entry["name"]] for text in criteria if text not in read], [])

    #: Titles of three words that are in no list, in several languages.
    STRANGE = ("Greenhouse shakedown week", "Ensayo de invernadero", "Probelauf im Gewächshaus", "Полевые испытания теплицы",
               "Essai sous serre", "Próba w szklarni", "Prova in serra", "Ensaio na estufa", "Випробування у теплиці",
               "温室 现场 试验", "温室 現地 試験", "Seradaki saha denemesi")
    #: What may stand below one: prose, a list, criteria.
    BELOW = ("Two farms try it for a week.", "- two farms try it\n- the notes are filed", "Done when:\n- two farms tried it")

    @staticmethod
    def _shown(found: intake.Detection) -> tuple[str, str]:
        """What the owner reads in the questions, and what the check of the plan has to give a row for."""
        run = {"detection": found.to_dict(), "counters": {"survey_rounds": 1}, "questions": [], "planning": {"asked": []}}
        rows = [item["text"] for item in planreview.wanted(run)]
        for peer in run["detection"].get("peers", []):  # as a phase and as text it has the same name in a row
            inside = {"stages": [peer["stage"]], "unread": [{"id": "U1", **item} for item in peer.get("inside", [])]}
            as_phase = [item["text"] for item in planreview.wanted({**run, "detection": inside})]
            rows += as_phase
        run["detection"]["unread"] = run["detection"].get("alternative_unread") or []
        return forms.questions(found), "\n".join(
            [*rows, *(item["text"] for item in planreview.wanted(run))])

    #: Tables of phases in which the middle row lost its number: the head, and the rows around it.
    HEADS = (("Phase", "Name", "Done when"), ("Phase", "Title", "Acceptance criteria"), ("Stage", "Description", "Result"),
             ("Phase", "Goal", "Done when"), ("#", "Phase", "Done when"), ("No.", "Stage", "Notes"), ("Phase", "Owner", "Done when"),
             ("Этап", "Название", "Готово, когда"), ("Fase", "Nombre", "Criterios de aceptación"), ("Phase", "Titel", "Abnahme"),
             ("Étape", "Titre", "Critères d'acceptation"), ("Etap", "Nazwa", "Kryteria odbioru"), ("阶段", "名称", "验收标准"))
    NOTHING = ("", " ", "-", "–", "—", "?", "TBD", "…")

    def test_a_row_without_its_number_is_never_silent(self) -> None:
        for head in self.HEADS:
            for cell in self.NOTHING:
                for first, last in (("1", "2"), ("1", "3"), ("Phase 1", "Final phase"), ("P1", "P2")):
                    for title in self.STRANGE[:3]:
                        rows = [head, ("---",) * 3, (first, "Discovery", "five talks"), (cell, title, "two dry runs"),
                                (cell, cell, "no error in the log"), (last, "Launch", "it is live")]
                        text = "\n".join("| " + " | ".join(row) + " |" for row in rows) + "\n"
                        with self.subTest(text=text):
                            found = intake.detect(text)
                            asked, demanded = self._shown(found)
                            named = {stage.title: stage for stage in [*found.stages, *found.alternative]}
                            self.assertIn(title, named)
                            self.assertTrue(title in asked or title in demanded)
                            self.assertNotIn("two dry runs", " ".join(found.stages[0].criteria) + found.stages[0].body)
                            # What stands below it without a number and a name belongs to it.
                            self.assertIn("no error in the log", " ".join(named[title].criteria) + named[title].body)
                            self.assertEqual([stage.title for stage in found.stages if stage.title != title],
                                             ["Discovery", "Launch"])

    #: Tables and lists that only look like stages: a head with a stage word, and rows about something else.
    UNRELATED = (
        "| Part | Job |\n|---|---|\n| csv.py | writes |\n| cli.py | reads |", "| Step | Command |\n|---|---|\n| 1 | make |\n| 2 | make test |",
        "| Part | Owner |\n|---|---|\n| Reader | Ann |\n| Writer | Bob |", "| File | Change |\n|---|---|\n| a/b.py | new |",
        "| Version | Date |\n|---|---|\n| 1.2.0 | 2030-01-01 |\n| 1.3.0 | 2030-02-01 |", "| Section | Owner |\n|---|---|\n| Intro | Ann |",
        "| Task | Hours |\n|---|---|\n| write | 3 |\n| test | 2 |", "| Schritt | Befehl |\n|---|---|\n| 1 | make |\n| 2 | make test |",
        "| Paso | Orden |\n|---|---|\n| 1 | make |", "| Шаг | Команда |\n|---|---|\n| 1 | make |\n| 2 | make test |",
        "| Krok | Polecenie |\n|---|---|\n| 1 | make |", "| 步骤 | 命令 |\n|---|---|\n| 1 | make |\n| 2 | make test |",
        "| Datei | Änderung |\n|---|---|\n| a.py | neu |", "- csv.py: writes\n- cli.py: reads", "1. make\n2. make test",
    )

    def test_tables_about_something_else_change_no_stage(self) -> None:
        with open(Path(__file__).with_name("plan_corpus.json"), encoding="utf-8") as handle:
            corpus = json.load(handle)

        def names(found: intake.Detection) -> list[tuple[str, str]]:
            return [(stage.id, stage.title) for stage in found.stages]

        tried = 0
        for entry in corpus:
            plan = entry.get("plan_file", False)
            found = intake.detect(entry["text"], from_plan_flag=plan)
            if len(found.stages) < 2 or entry["name"] in self.STEPS:
                continue
            lines = entry["text"].split("\n")
            places = {0, len(lines)}
            row = lines[found.stages[1].line - 1]
            if not re.match(r"\s*(\||[-*+] |[0-9]+[.)] |>|<)", row) and "|" not in row:
                places.add(found.stages[1].line - 1)
            for table in self.UNRELATED:
                for place in sorted(places):
                    part = ["", table, ""] if place else [table, "", "Text.", ""]
                    text = "\n".join([*lines[:place], *part, *lines[place:]])
                    tried += 1
                    with self.subTest(document=entry["name"], table=table, place=place):
                        self.assertEqual(names(intake.detect(text, from_plan_flag=plan)), names(found))
        self.assertGreater(tried, 5000)

    #: Documents whose stages are the steps a table of steps speaks about, or that begin with something that has to be first.
    STEPS: tuple[str, ...] = ("tool: table nogap",)

    @staticmethod
    def _middle(text: str, title: str, below: str) -> dict[str, str]:
        """``text`` with a part called ``title`` between its first two stages, or beside the table or list of them."""
        found = intake.detect(text, from_plan_flag=True)
        stages = sorted(found.stages if len(found.stages) > 1 else found.alternative, key=lambda stage: stage.line)
        if len(stages) < 2 or stages[0].line == stages[1].line:
            return {}
        lines = text.split("\n")
        place = stages[1].line - 1
        mark = re.match(r" {0,3}(#+) ", lines[place])
        level = len(mark[1]) if mark is not None else 2

        def put(at: int, *part: str) -> str:
            return "\n".join([*lines[:at], "", *part, "", below, "", *lines[at:]])

        if re.match(r"\s*(\||[-*+] |[0-9]+[.)] |<t|<li)", lines[place]) or "|" in lines[place]:
            return {"beside": put(len(lines), "#" * level + f" {title}"), "beside, underlined": put(len(lines), title, "---")}
        forms = {
            "same": put(place, "#" * level + f" {title}"), "down": put(place, "#" * min(level + 1, 6) + f" {title}"),
            "parent": put(place, "#" * max(level - 1, 1) + " Kestrel", "", "#" * level + f" {title}"),
            "===": put(place, title, "=" * 12), "---": put(place, title, "-" * 12), "bold": put(place, f"**{title}**"),
            "plain": put(place, title),
        }
        return {**forms, "up": put(place, "#" * (level - 1) + f" {title}")} if level > 1 else forms

    def test_a_strange_part_between_the_stages_is_never_silent(self) -> None:
        """The property F07 is about: its name is in a question or in a row the check of the plan has to give."""
        with open(Path(__file__).with_name("plan_corpus.json"), encoding="utf-8") as handle:
            corpus = json.load(handle)
        chance, tried = random.Random(7), 0
        for entry in corpus:
            title = chance.choice(self.STRANGE)
            for below in self.BELOW:
                for form, text in self._middle(entry["text"], title, below).items():
                    tried += 1
                    found = intake.detect(text, from_plan_flag=True)
                    asked, rows = self._shown(found)
                    with self.subTest(document=entry["name"], form=form, below=below, title=title):
                        self.assertTrue(title in asked or title in rows, asked)
                        self.assertNotIn(title, [stage.title for stage in found.stages])  # never a phase by itself
        self.assertGreater(tried, 3000)

    def test_the_usual_sections_raise_no_question(self) -> None:
        with open(Path(__file__).with_name("plan_corpus.json"), encoding="utf-8") as handle:
            corpus = json.load(handle)
        names = sorted(stagewords.SECTIONS - stagewords.WEAK_NAMES)  # "Implementation" may be a phase as well
        chance, tried = random.Random(8), 0

        def questions(found: intake.Detection) -> int:
            return len(found.peers) + len(found.ambiguous)

        for entry in corpus:
            before = questions(intake.detect(entry["text"], from_plan_flag=True))
            for below in self.BELOW[:2]:
                name = chance.choice(names).capitalize()
                for form, text in self._middle(entry["text"], name, below).items():
                    if form in ("up", "parent"):
                        continue  # it takes the stages below it apart
                    tried += 1
                    with self.subTest(document=entry["name"], form=form, name=name, below=below):
                        # Where a number is missing already, the question names the section instead of nothing.
                        self.assertLessEqual(questions(intake.detect(text, from_plan_flag=True)), before)
        self.assertGreater(tried, 1000)

    def test_every_listed_word_is_found_again(self) -> None:
        for word in stagewords.ORDINAL_WORDS:
            with self.subTest(word=word):
                for text in (word, word.capitalize(), word.upper()):
                    found = intake._ordinal_marker(f"{text} Phase: X") or intake._word_marker(f"{text} Phase: X", strong=True)
                    self.assertIsNotNone(found)
        for word, plurals in stagewords.STAGE_WORDS.items():
            for text in (word, word.upper(), *plurals):
                self.assertEqual(intake._HEADER_FAMILY[text.casefold()], word)
            self.assertEqual(intake._word_marker(f"{word.upper()} 7: X", strong=True)[:2], (word, "P7"))
        for names in (stagewords.STRONG_NAMES, stagewords.WEAK_NAMES, stagewords.NEUTRAL, stagewords.NO_NAMES,
                      stagewords.TOTALS):
            self.assertEqual({name.casefold() for name in names}, names)
        self.assertIsNone(intake._ordinal_marker("F\u0131nal phase: X"))  # a letter a pattern takes for an i

    def test_the_time_grows_with_the_size_and_not_with_its_square(self) -> None:
        import time

        size = 200_000
        begin = time.monotonic()
        for text in (
            "## Phase 1" + " " * size + "x", "# a" + " " * size + "b", "```x\n" * (size // 5),
            "## Phase 1: A\nCriteria:\n" + "- a\n" * (size // 4), "## Phase 1: A\nCriteria:\n- a\n" + "b\n" * (size // 2),
            "| Phase | b |\n|---|---|\n" + "| x y | c |\n" * (size // 12), "<!-- a\n" * (size // 7),
        ):
            intake.detect(text)
        self.assertLess(time.monotonic() - begin, 40)


if __name__ == "__main__":
    unittest.main()

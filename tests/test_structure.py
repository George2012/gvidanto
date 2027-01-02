"""Parts of one form are seen whatever they are called (D-187): no test here uses a word the module knows as a stage.

The labels are made of random letters of thirteen scripts. What has to be
found is known from how a text was written, so nothing here can pass because
a word was added to a list.
"""

from __future__ import annotations

import random
import unittest
from collections.abc import Callable

import _support  # noqa: F401
from gvidanto import reading, structure

SCRIPTS = (
    "abdegiklmnoprstuvz", "абвгдеиклмнопрстуя", "αβγδεικλμνοπρστυ", "ابتجدرسعفقكلمنهوي", "אבגדהולמנרשת", "कखगचजटतनपमरलसह",
    "กขคงจชดตนบปมรล", "აბგდეილმნორსტ", "աբգդեիլմնորստ", "가나다라마바사아자차", "山川木火土金水日月石", "ሀለመሰረበተነአከ", "கசடதபறமனயரலவ",
)
COUNTERS: dict[str, Callable[[int], str]] = {
    "digits": lambda number: f" {number}", "tight": str, "version": lambda number: f" {number}.0", "hash": lambda number: f" #{number}",
    "roman": lambda number: f" {'I' * number}", "letter": lambda number: f" {'ABC'[number - 1]}",
    "circled": lambda number: f" {'①②③'[number - 1]}", "han": lambda number: f" {'一二三'[number - 1]}",
    "arabic": lambda number: f" {'١٢٣'[number - 1]}", "devanagari": lambda number: f" {'१२३'[number - 1]}",
}
FORMS: dict[str, Callable[[str, str, str], str]] = {
    "heading": lambda label, name, body: f"## {label}: {name}\n\n{body}\n",
    "bold": lambda label, name, body: f"**{label}** {name}\n{body}\n",
    "plain": lambda label, name, body: f"{label}: {name}\n\n{body}\n",
    "item": lambda label, name, body: f"- {label} - {name}\n  {body}\n",
    "flat": lambda label, name, body: f"- {label}: {name}\n",
    "text": lambda label, name, body: f"{label} – {name}\n",
    "underlined": lambda label, name, body: f"{label} {name}\n-----\n\n{body}\n",
    "box": lambda label, name, body: f"- [ ] {label}: {name}\n",
    "quotation": lambda label, name, body: f"> {label}: {name}\n>\n> {body}\n",
}


class InventedLabelsTest(unittest.TestCase):
    def test_every_part_is_found_whatever_it_is_called(self) -> None:
        chance = random.Random(187)

        def word(script: str) -> str:
            return "".join(chance.choice(script) for _ in range(chance.randint(3, 7)))

        for script in SCRIPTS:
            for counter, number in COUNTERS.items():
                for form, write in FORMS.items():
                    label, names = " ".join(word(script) for _ in range(chance.randint(1, 2))), [word(script) for _ in range(3)]
                    text = "".join(["", f"{word(script)} {word(script)}.\n\n"][chance.randint(0, 1)]) + "\n".join(
                        write(label + number(place), name, f"- {word(script)}") for place, name in enumerate(names, start=1))
                    self.assertTrue(reading.speaks_of_stages(text), (counter, form, text))
                    begin = [text.split("\n")[line - 1] for line in reading.read(text, file=False).group]
                    self.assertEqual(len(begin), 3, (counter, form, text))
                    for name, line in zip(names, begin):
                        self.assertIn(name, line, (counter, form, text))

    def test_a_form_that_repeats_without_a_number(self) -> None:
        for text in (
            "Primera entrega: suelo\nSegunda entrega: siembra\nTercera entrega: cosecha\n",
            "Toleo la kwanza: udongo\nToleo la pili: kupanda\nToleo la tatu: mavuno\n",
            "## Udongo\n\n- chimba\n\n## Kupanda\n\n- panda\n", "Soil\nZadania: dig\nHotovo: dug\n\nPlanting\nZadania: sow\nHotovo: sown\n",
            "- Soil\n  - dig\n- Planting\n  - sow\n", "| Toleo | Kazi |\n|---|---|\n| Udongo | chimba |\n| Mavuno | kata |\n",
            "- Soil. Hotovo: dug\n- Planting. Hotovo: sown\n", "1. Sürüm: toprak\n2. Sürüm: ekim\n", "**1. Aşama** toprak\n\n**2. Aşama** ekim\n", "1. Aşama - toprak\n2. Aşama - ekim\n", "1st drop: soil\n2nd drop: planting\n", "Release 1: Soil. Release 2: Planting.",
        ):
            with self.subTest(text):
                self.assertTrue(reading.speaks_of_stages(text))

    def test_what_repeats_only_the_sign_of_a_list_is_no_plan(self) -> None:
        for text in (
            "Add a dark theme.", "Fix these:\n1. slow search\n2. broken pictures\n3. wrong totals",
            "- Fix search: too slow\n- Fix pictures: too small", "- [ ] rename a\n- [ ] update the docs",
            "The crash:\n1. Open the app\n2. Click save\n3. Look\n\nExpected: saved. Actual: crash.",
            "Steps to reproduce:\n\nStep 1: open\nStep 2: click\n\nIt hangs.", "Steps to reproduce:\n\nAction 1: open\nAction 2: click",
            "Schritte:\n1. Seite öffnen\n2. Speichern\n\nErwartet: gespeichert.", "It fails:\n\nError: timeout\nError: refused",
            "Make the header blue.\nMake the footer grey.", "Update to version 3.2 and run the tests.",
            "See https://example.com/a and\nhttps://example.com/b",
        ):
            with self.subTest(text):
                self.assertFalse(reading.speaks_of_stages(text))

    def test_headings_begin_the_parts_and_an_overview_only_lists_them(self) -> None:
        text = "- Toleo 1\n- Toleo 2\n\n## Toleo 1\n\n- chimba\n\n## Toleo 2\n\n- panda\n"
        self.assertEqual(reading.read(text, file=False).group, [4, 8])

    def test_a_number_without_a_label_is_no_label(self) -> None:
        for text in ("1", "2026-01-02", "12:30 tea", "3 apples", ""):
            with self.subTest(text):
                found = structure.counter(text)
                self.assertTrue(found is None or found[0][1], found)


if __name__ == "__main__":
    unittest.main()

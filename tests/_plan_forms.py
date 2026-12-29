"""Plans written in every form with one phase that lost its marker, and what has to be read of them by construction.

The generator writes ``k`` phases with a title and a criterion each, all in
one form, and takes the stage word and the number from one of them. The
result is known before anything is read: ``k`` phases, in this order, each
with its own criterion. Nothing here asks the module what is right.
"""

from __future__ import annotations

import re
from typing import Iterator, NamedTuple

from gvidanto import intake

#: The stage word, the label of a criterion, whether it needs a colon, and four titles.
LANGUAGES: dict[str, tuple[str, str, bool, tuple[str, ...]]] = {
    "en": ("Phase", "Done when", False, ("Soil", "Planting", "Harvest", "Market day")),
    "en2": ("Stage", "Acceptance criteria", True, ("Soil test", "Planting", "Harvest", "Market day")),
    "fr": ("Phase", "Terminé quand", False, ("Sol", "Semis", "Récolte", "Jour de marché")),
    "fr2": ("Étape", "Terminé lorsque", False, ("Sol", "Semis", "Récolte", "Jour de marché")),
    "de": ("Phase", "Fertig, wenn", False, ("Boden", "Aussaat", "Ernte", "Markttag")),
    "es": ("Fase", "Terminado cuando", False, ("Suelo", "Siembra", "Cosecha", "Día de mercado")),
    "pt": ("Etapa", "Concluído quando", False, ("Solo", "Plantio", "Colheita", "Dia de feira")),
    "it": ("Fase", "Completato quando", False, ("Suolo", "Semina", "Raccolto", "Giorno di mercato")),
    "pl": ("Etap", "Gotowe, gdy", False, ("Gleba", "Siew", "Zbiory", "Dzień targowy")),
    "ru": ("Этап", "Готово, когда", False, ("Почва", "Посадка", "Урожай", "День рынка")),
    "uk": ("Етап", "Готово, коли", False, ("Ґрунт", "Посадка", "Врожай", "День ринку")),
    "zh": ("阶段", "验收标准", True, ("土壤", "种植", "收获", "市集日")),
    "ja": ("フェーズ", "完了条件", True, ("土壌", "植え付け", "収穫", "市場の日")),
    "ar": ("المرحلة", "تم عندما", False, ("التربة", "الزراعة", "الحصاد", "يوم السوق")),
    "he": ("שלב", "הושלם כאשר", False, ("אדמה", "שתילה", "קציר", "יום שוק")),
}
#: What stands between a title and its criterion on one line, and what closes it.
SEPARATORS = {
    "stop": (". ", ""), "dash": (" - ", ""), "en dash": (" – ", ""), "em dash": (" — ", ""), "two dashes": (" -- ", ""),
    "semicolon": ("; ", ""), "comma": (", ", ""), "colon": (": ", ""), "bracket": (" (", ")"), "square": (" [", "]"),
    "slash": (" / ", ""), "space": (" ", ""),
}
#: Where the criterion of a phase stands: the first three on the line of its title.
ONE_LINE = ("inline", "no colon", "bold label")
STYLES = (*ONE_LINE, "next line", "next label", "nested", "nested label", "below", "list below")
LISTS = {"-": "- ", "*": "* ", "1.": "{}. ", "1)": "{}) ", "- [ ]": "- [ ] ", "wide -": "-   "}
HEADINGS = {"##": "## ", "###": "### "}
FORMS = (*LISTS, *HEADINGS, "html", "underlined", "bold", "bold title", "plain", "plain tight")
TABLES = ("table", "numbered table", "criterion first")


class Case(NamedTuple):
    language: str
    form: str
    style: str
    separator: str
    size: int
    bare: int  # the phase without a marker

    @property
    def expected(self) -> list[tuple[str, list[str]]]:
        return [(title, [criterion(number)]) for number, title in enumerate(LANGUAGES[self.language][3][:self.size])]


def criterion(number: int) -> str:
    return f"c{number} is q{number}"


def _table(case: Case) -> str:
    word, label, _, titles = LANGUAGES[case.language]
    head = {"table": [word, label], "numbered table": ["#", word, label], "criterion first": [label, word]}[case.form]
    rows = [head, ["---"] * len(head)]
    for number in range(case.size):
        bare = number == case.bare
        name = titles[number] if bare else f"{word} {number + 1}: {titles[number]}"
        rows.append({"table": [name, criterion(number)], "criterion first": [criterion(number), name],
                     "numbered table": ["" if bare else str(number + 1), titles[number], criterion(number)]}[case.form])
    return table(rows)


def table(rows: list[list[str]]) -> str:
    return "\n".join("| " + " | ".join(row) + " |" for row in rows) + "\n"


def written(case: Case) -> str:
    if case.form in TABLES:
        return _table(case)
    word, label, _, titles = LANGUAGES[case.language]
    opened, closed = SEPARATORS[case.separator]
    lines: list[str] = []
    for number in range(case.size):
        name = titles[number] if number == case.bare else f"{word} {number + 1}: {titles[number]}"
        said = criterion(number)
        behind = {"inline": f"{opened}{label}: {said}{closed}", "no colon": f"{opened}{label[0].lower()}{label[1:]} {said}{closed}",
                  "bold label": f"{opened}**{label}:** {said}{closed}"}.get(case.style, "")
        lead = {**LISTS, **HEADINGS}.get(case.form, "").format(number + 1)
        inside = " " * len(lead) if case.form in LISTS else ""
        text = f"**{name}**{behind}" if case.form == "bold title" else f"**{name}{behind}**" if case.form == "bold" else name + behind
        lines.append(f"<h2>{text}</h2>" if case.form == "html" else lead + text)
        if case.form == "underlined":
            lines.append("---" if number % 2 else "=====")
        lines += {
            "next line": [f"{inside}{label}: {said}"], "next label": [f"{inside}{label}:", f"{inside}- {said}"],
            "nested": [f"{inside}- {label}: {said}"], "nested label": [f"{inside}- {label}:", f"{inside}  - {said}"],
            "below": ["", f"{inside}{label}: {said}"], "list below": ["", f"{inside}{label}:", "", f"{inside}- {said}"],
        }.get(case.style, [])
        if case.form not in LISTS and case.form != "plain tight":
            lines.append("")
    return "\n".join(lines) + "\n"


def cases(language: str, *, sizes: tuple[int, ...] = (3,)) -> Iterator[Case]:
    colon = LANGUAGES[language][2]
    for form in (*FORMS, *TABLES):
        for style in STYLES if form in FORMS else ("inline",):
            for separator in SEPARATORS if style in ONE_LINE and form in FORMS else ("stop",):
                if style == "no colon" and (colon or separator == "space") or form == "bold" and style == "bold label":
                    continue  # without a colon and without a separator it is a sentence
                yield from (Case(language, form, style, separator, size, bare) for size in sizes for bare in range(size))


#: What may stand around such a plan or change in it without changing what its phases are.
AROUND = ("intro", "under phases", "sections behind", "milestone", "numbers go on", "own number", "crlf", "final", "upper case")


def around(text: str, how: str, case: Case) -> str | None:
    word, label, _, titles = LANGUAGES[case.language]
    if how == "intro":
        return "# Farm plan\n\nWe grow things here. It takes a season.\n\n" + text
    if how == "under phases":
        return {"###": "# Farm\n\n## Phases\n\n", "##": "# Phases\n\n"}.get(case.form, "## Phases\n\n") + text
    if how == "sections behind":
        return text + "\n\n## Risks\n\n- rain\n- wind\n\n## Notes\n\nWater is dear.\n"
    if how == "milestone":
        return "# Milestone 2: Payments\n\n" + text
    if how == "crlf":
        return text.replace("\n", "\r\n")
    if how == "upper case":
        return re.sub(re.escape(label), label.upper(), text, flags=re.IGNORECASE)
    if how == "final":
        return text.replace(f"{word} {case.size}:", "Final phase:") if case.language == "en" and case.bare != case.size - 1 else None
    if case.form in TABLES:
        return None
    if how == "own number":  # "- 3. Harvest" and "**3. Harvest**"
        return re.sub(rf"(?<!\w)({re.escape(titles[case.bare])})", rf"{case.bare + 1}. \1", text, count=1)
    for number in range(case.bare + 1, case.size):  # "numbers go on": Phase 1, Harvest, Phase 2
        text = text.replace(f"{word} {number + 1}:", f"{word} {number}:")
    return text


# -- what is read of them -------------------------------------------------------


def shape(stages: list[intake.Stage]) -> list[tuple[str, list[str]]]:
    return [(stage.title, stage.criteria) for stage in stages]


def agreed(found: intake.Detection) -> list[intake.Stage]:
    """The stages after the owner said yes to every question."""
    stages = found.alternative or found.stages
    for peer in found.peers:
        stages = intake.with_stage(stages, peer.stage)
    return stages


def questions(found: intake.Detection) -> str:
    """The places the recognition is unsure about, with their titles and criteria: what the question marks or shows apart."""
    places = [*((item["title"] or item["label"], item.get("criteria", [])) for item in found.ambiguous),
              *((peer.stage.title or peer.stage.label, [*peer.stage.criteria, peer.stage.text]) for peer in found.peers)]
    return "\n".join(f"{title}: {criteria}" for title, criteria in places)


def fault(text: str, case: Case) -> str | None:
    """What is wrong with the reading of a plan: every phase is kept as it is, or asked about with its title and criterion."""
    found = intake.detect(text, from_plan_flag=True)
    if shape(found.stages) == case.expected:
        return None
    if shape(agreed(found)) != case.expected:
        return f"after a yes: {shape(agreed(found))}"
    title, criteria = case.expected[case.bare]
    asked = questions(found)
    return None if title in asked and criteria[0] in asked else f"asked: {asked!r}"

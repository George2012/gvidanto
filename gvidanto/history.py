"""The history of the runs: one folder a run, readable without Gvidanto, and an index of them.

``history/<date>_<run>/`` holds ``SUMMARY.md`` (in the user's language, as
far as this module speaks it), ``REPORT.md``, ``report.json``,
``events.jsonl``, ``reviews/``, ``experts/`` and ``diagnostics/``;
``HISTORY.md`` beside ``history/`` lists the folders. The date is the UTC day
the run was started and never changes.

A folder is an export. The records of a run stay where they always were
(``projects/<run>/``), and only they are ever read back: the journal there
is the one journal, and ``events.jsonl`` here is a copy that says of which
bytes (``journal`` of ``report.json``). So no fact has two sources, an
interrupted export is made again from the records by the next one, and a run
of an earlier version gets its folder the same way.

``report.json`` is written last and lists every file of the export with its
checksum, and its own (``digest``). ``intent.json`` is there only while an
export is written, or after one was cut off: it holds the checksums of what
was about to be written, so that a half-made export is known as the module's
own. A file that matches neither was changed by somebody else, and one that
is not listed was never the module's: neither is overwritten or removed. The folder of a finished run is removed once its
days are over; one of a run that did not finish never is.

This module makes the texts and the changes of one export
(:func:`files_of`, :func:`apply`). Where the files are kept, under which lock
and whether they may leave this computer is the store's part. Nothing here is
sent anywhere, and no model is asked. Every text of a record passes the
redaction once more before it is written.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Iterable, Protocol

from gvidanto import __version__, report, review, writing, zones
from gvidanto.clock import compact, is_time, parse_time, seconds_between
from gvidanto.errors import StoreConflict
from gvidanto.experiments import RAN
from gvidanto.state import upgrade, validate_state
from gvidanto.textutil import dump_json, markdown, redact, sha256_bytes, squeeze, table_cell, visible

FOLDER = "history"
INDEX = "HISTORY.md"
REPORT = "report.json"
INTENT = "intent.json"
SCHEMA = 1
#: How many earlier runs without a folder get one with one change of the store.
CATCH_UP = 20

#: The journal entries after which the folder of a run is brought up to date: its start, its plan, the end of
#: a phase and every change of what it waits for, which includes its end.
MILESTONES = frozenset({"run_started", "plan_recorded", "phase_done", "wait_changed", "recorded_after_close", "plan_changed"})

_FOLDER = re.compile(r"^([0-9]{4}-[0-9]{2}-[0-9]{2})_([a-z0-9][a-z0-9-]{0,47})\Z")
_UNSAFE = re.compile(r"[^A-Za-z0-9-]+")
#: Events about a branch that was brought up to date and about conflicts, whatever the version calls them.
_UPDATES = re.compile(r"(?:^|_)(?:rebased|rebase|branch_updated|base_updated)(?:_|\Z)")
_CONFLICTS = re.compile(r"(?:^|_)conflicts?(?:_|\Z)")
_MARK = "<!-- gvidanto index sha256="
#: The name a file has until it is complete, after its own (``gvidanto.writing``; without the hexadecimal part
#: in earlier versions).
_UNFINISHED = re.compile(r"(?:\.[0-9a-f]{22})?\.[0-9]+\.tmp\Z")


class Area(Protocol):
    """Where the folders are: a directory, or the tree of a service branch."""

    #: Whether everything written in one change arrives together, so that nothing can be half-made.
    atomic: bool

    def folders(self) -> list[str]: ...
    def linked(self) -> list[str]: ...
    def names(self, folder: str) -> list[str]: ...
    def read(self, name: str) -> bytes | None: ...
    def write(self, name: str, data: bytes) -> None: ...
    def remove(self, name: str) -> None: ...


class LocalArea:
    """The folders in the run directory of a checkout. The caller holds the lock of the store."""

    atomic = False

    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    def _path(self, name: str) -> Path:
        path = self.root / name
        # A link somebody put here would take a write or a removal somewhere else.
        for part in (path, *path.parents):
            if part == self.root:
                break
            if part.is_symlink():
                raise StoreConflict(f"{name} is a link; the history is not written through it")
        return path

    def folders(self) -> list[str]:
        top = self._path(FOLDER)
        return sorted(item.name for item in top.iterdir() if item.is_dir() and not item.is_symlink()
                      ) if top.is_dir() else []

    def linked(self) -> list[str]:
        """The entries among the folders that are links: each is passed over, and the index says so."""
        top = self._path(FOLDER)
        return sorted(item.name for item in top.iterdir() if item.is_symlink()) if top.is_dir() else []

    def names(self, folder: str) -> list[str]:
        top = self._path(f"{FOLDER}/{folder}")
        found = []
        for place, _, files in os.walk(top):
            found += [(Path(place) / name).relative_to(top).as_posix() for name in files]
        return sorted(found)

    def read(self, name: str) -> bytes | None:
        try:
            return self._path(name).read_bytes()
        except (FileNotFoundError, NotADirectoryError, IsADirectoryError):
            return None

    def write(self, name: str, data: bytes) -> None:
        path = self._path(name)
        writing.replace(path, data)

    def remove(self, name: str) -> None:
        path = self._path(name)
        path.unlink(missing_ok=True)
        # Only empty directories go with it; one that still holds a file of somebody stays.
        for parent in path.parents:
            if parent == self.root:
                break
            try:
                parent.rmdir()
            except OSError:
                break


# -- the content of one folder ---------------------------------------------------------


def _clean(value: Any) -> Any:
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, dict):
        return {str(key): _clean(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean(item) for item in value]
    return value


#: Fields that hold what a program or the module said about an error: a place on the computer stands in them often.
_SAID = frozenset({"reason", "error", "errors", "observation", "detail"})
#: An absolute path: in quotes with the spaces it may hold; with a drive; of a network share; below the root with
#: at least two names, so that ``/gvidanto:resume`` is none. What stands inside an address or a word is not one.
_ABSOLUTE = re.compile(
    r"""(?P<quote>['"`])(?:/[^/'"`\n]+/|[A-Za-z]:[\\/]|\\\\)[^'"`\n]*(?P=quote)"""
    r"""|(?<![A-Za-z0-9])[A-Za-z]:[\\/][^\s'"`<>|]*|(?<![\w\\])\\\\[^\s\\'"`]+\\[^\s'"`<>|]*"""
    r"""|file://[^\s'"`<>]+|(?<![\w/:.~>%-])/[^\s/'"`<>|:;,()\[\]{}]+/[^\s'"`<>|:;,()\[\]{}]*"""
)


def local_places(project: Path) -> tuple[tuple[str, str], ...]:
    """The places on this computer an export must not name, with what stands for each, the longest first."""
    found = {}
    for place, name in ((os.path.expanduser("~"), "<home>"), (project, "<project>")):
        for form in {str(place), os.path.realpath(place)}:
            if len(form) > 3:  # not the root of a drive
                found.update({form: name, form.replace("\\", "/"): name})
    return tuple(sorted(found.items(), key=lambda item: -len(item[0])))


def _placeless(value: Any, places: Iterable[tuple[str, str]], *, said: bool = False) -> Any:
    """A copy without the places of this computer; ``said``: without any absolute path.

    What a reviewer or an expert wrote keeps other paths: ``/api/users`` is
    an address of the product there.
    """
    if isinstance(value, str):
        for place, name in places:
            if place in value:  # and not the beginning of a longer name
                value = re.sub(re.escape(place) + r"(?![\w-])", lambda _, put=name: put, value)
        return _ABSOLUTE.sub("<path>", value) if said else value
    if isinstance(value, dict):
        return {key: _placeless(item, places, said=said or key in _SAID) for key, item in value.items()}
    if isinstance(value, list):
        return [_placeless(item, places, said=said) for item in value]
    return value


def _bytes(value: Any) -> bytes:
    return dump_json(_clean(value)).encode("utf-8")


def _list(value: Any) -> list[dict[str, Any]]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _name(value: Any) -> str:
    return _UNSAFE.sub("-", str(value)).strip("-")[:40] or "x"


def _journal_copy(journal: bytes, places: Iterable[tuple[str, str]] | None) -> tuple[bytes, int]:
    """The journal as the export holds it, and in how many lines something was masked once more.

    The entries were redacted when they were written, by the rules of that
    version. With ``places`` it names no place of this computer either. A
    line without anything to mask is copied byte for byte.
    """
    lines, changed = [], 0
    for line in journal.decode("utf-8", "replace").split("\n"):
        try:
            entry = json.loads(line) if line.strip() else None
        except (ValueError, RecursionError):
            entry = None
        if isinstance(entry, dict):
            clean = _clean(entry) if places is None else _placeless(_clean(entry), places)
            fresh = line if clean == entry else json.dumps(clean, ensure_ascii=False, sort_keys=True)
        else:
            fresh = redact(line) if places is None else _placeless(redact(line), places, said=True)
        changed += fresh != line
        lines.append(fresh)
    return ("\n".join(lines).encode("utf-8"), changed) if changed else (journal, 0)


def folder_name(state: dict[str, Any]) -> str:
    """The folder of a run: the UTC day it was started and its identifier. Both never change."""
    return f"{parse_time(state['created_at']).date().isoformat()}_{state['project_id']}"


def completed_at(state: dict[str, Any], entries: list[dict[str, Any]]) -> str | None:
    """When the run finished; ``None`` for one that did not, whether it is open or was closed unfinished."""
    if state["prep"] != "DONE":
        return None
    done = [entry["at"] for entry in entries
            if entry.get("event") == "wait_changed" and entry.get("to") == "DONE" and is_time(entry.get("at"))]
    # The last one: a plan that waited for its order was DONE once before it was carried out.
    return done[-1] if done else state["updated_at"]


def _story(state: dict[str, Any], entries: list[dict[str, Any]]) -> dict[str, Any]:
    """What a history adds to the run report: how experts decided, conflicts, updates of branches, costs."""
    disputes: dict[str, int] = {}
    analyses = replaced = 0
    experiments = {"ran": 0, "refused": 0}
    asked: dict[tuple[str, Any, Any], int] = {}
    for phase_id, record in state["execution"]["phases"].items():
        for item in _list((record.get("disputes") or {}).get("results")):
            word = _name(item.get("outcome")).lower()
            disputes[word] = disputes.get(word, 0) + 1
            key = (phase_id, item.get("n"), item.get("finding"))
            asked[key] = asked.get(key, 0) + 1
        for item in _list(record.get("experiments")):
            experiments["ran" if item.get("status") == RAN else "refused"] += 1
        replaced += sum(1 for item in _list(record.get("reviews")) if item.get("replaced") is True)
        analyses += len(_list((record.get("loop") or {}).get("analyses")))
        analyses += len(_list((record.get("updates") or {}).get("analyses")))
    names = [str(entry.get("event")) for entry in entries]
    return {
        "titles": {str(item.get("id")): str(item.get("title") or "") for item in _list((state["plan"] or {}).get("phases"))},
        "disputes_decided": dict(sorted(disputes.items())),
        # Findings more than one expert was asked about in the same dispute.
        "second_opinions": sum(1 for count in asked.values() if count > 1),
        "experiments": experiments,
        "replaced_reviews": replaced,
        "analyses": analyses,
        "branch_updates": sum(1 for name in names if _UPDATES.search(name)),
        "conflicts": sum(1 for name in names if _CONFLICTS.search(name)),
        # The module sees no bill and no token count: what a run cost is not known, and nothing is estimated.
        "costs": None,
    }


def _records(state: dict[str, Any], places: Iterable[tuple[str, str]] | None) -> dict[str, bytes]:
    """The reports of the reviewers and the experts, and what the checks showed, one file each.

    ``places`` is given for the standard detail, which names no place of this computer; ``None`` for the full one.
    """
    full = places is None

    def _json(value: Any) -> bytes:
        return _bytes(value if full else _placeless(_clean(value), places or ()))

    found: dict[str, bytes] = {}
    planning = state.get("planning") or {}
    for number, item in enumerate(_list(planning.get("reviews")), start=1):
        # The independent check of a plan, before any phase: by a Reviewer, then perhaps by the Expert.
        folder = "experts" if item.get("by") == "expert" else "reviews"
        found[f"{folder}/plan-v{item.get('version')}-check-{number}.json"] = _json(item)
    if _list(planning.get("versions")):
        found["diagnostics/plan-versions.json"] = _json(planning["versions"])
    for phase_id, record in state["execution"]["phases"].items():
        place = _name(phase_id)
        for entry in _list(record.get("reviews")):
            passes = (entry.get("routing") or {}).get("passes", 1)
            turn = f"-p{entry.get('pass')}" if isinstance(passes, int) and passes > 1 else ""
            stem, report_ = f"reviews/{place}-r{entry.get('round')}{turn}", review.report_of(entry)
            if entry.get("replaced") is True:
                # It could not judge, and another Reviewer took its place in the round: both are kept.
                number = 1
                while f"{stem}-replaced-{number}.json" in found:
                    number += 1
                stem, report_ = f"{stem}-replaced-{number}", {**report_, "replaced": True}
            found[f"{stem}.json"] = _json(report_)
        for item in _list((record.get("disputes") or {}).get("results")):
            stem = f"experts/{place}-dispute-{item.get('n')}-{_name(item.get('finding'))}"
            number, name = 2, f"{stem}.json"
            while name in found:  # a second expert decided the same finding
                name, number = f"{stem}-{number}.json", number + 1
            found[name] = _json(item)
        for item in _list(record.get("experiments")):
            # What an expert asked the module to try, and what came of it. A command line and an output may name
            # places on the computer: only the full detail has them.
            left_out = () if full else ("argv", "cwd", "excerpt")
            found[f"experts/{place}-experiment-{_name(item.get('n'))}.json"] = _json(
                {key: value for key, value in item.items() if key not in left_out})
        for item in _list((record.get("loop") or {}).get("analyses")):
            found[f"experts/{place}-analysis-{item.get('analysis')}.json"] = _json(item)
        keys = ("id", "title", "exit_code", "timed_out", "counts", *(("argv", "cwd") if full else ()))
        checks = [
            {"sha": item.get("sha"), "status": item.get("status"), "at": item.get("at"), "reason": item.get("reason"),
             "checks": [{key: check.get(key) for key in keys} for check in _list(item.get("checks"))]}
            for item in _list(record.get("verifications"))
        ]
        after = record.get("post_merge")
        if checks or isinstance(after, dict):
            found[f"diagnostics/{place}-checks.json"] = _json({
                "before_the_merge": checks,
                "after_the_merge": None if not isinstance(after, dict) else {
                    "sha": after.get("target_sha"), "status": after.get("status"), "at": after.get("at"),
                    "reason": after.get("reason"),
                    "checks": [{key: check.get(key) for key in keys} for check in _list(after.get("checks"))],
                },
                "failures": [
                    {"source": item.get("source"), "sha": item.get("sha"), "round": item.get("round"),
                     "at": item.get("at"), "errors": [error.get("label") for error in _list(item.get("errors"))]}
                    for item in _list((record.get("loop") or {}).get("failures"))
                ],
            })
    return found


def _diagnostics(state: dict[str, Any], entries: list[dict[str, Any]], run: dict[str, Any]) -> bytes:
    """Stops, refused results and writes to GitHub: codes, times and counts, no path and no output of a program."""
    return _bytes({
        "stops": [{"at": entry.get("at"), "code": entry.get("code")} for entry in entries
                  if entry.get("event") == "blocked"],
        "refused_results": [{"at": entry.get("at"), "action": entry.get("action"), "phase": entry.get("phase"),
                             "n": entry.get("n")} for entry in entries if entry.get("event") == "result_refused"],
        "writes": [{"kind": item.get("kind"), "phase": item.get("phase_id"), "status": item.get("status"),
                    "attempts": item.get("attempts"), "at": item.get("intended_at")}
                   for item in _list(state["operations"])],
        "recovery": run["recovery"],
        "journal": run["journal"],
    })


def _seal(value: dict[str, Any]) -> str:
    return sha256_bytes(dump_json({key: item for key, item in value.items() if key != "digest"}).encode("utf-8"))


def read_report(data: bytes | None) -> dict[str, Any] | None:
    """A ``report.json`` this module wrote and nobody changed since; ``None`` for anything else."""
    if data is None:
        return None
    try:
        value = json.loads(data.decode("utf-8"))
        ok = (isinstance(value, dict) and value.get("schema") == SCHEMA and isinstance(value.get("files"), dict)
              and value.get("digest") == _seal(value))
    except (ValueError, RecursionError, TypeError):
        return None
    return value if ok else None


def files_of(
    state_data: bytes, journal: bytes, *, status: str, now: str, places: Iterable[tuple[str, str]] = ()
) -> tuple[str, dict[str, bytes], dict[str, Any]]:
    """The folder of a run, the files of its export and its report, from the records as they are stored.

    ``places`` are those of :func:`local_places`: the standard detail names
    none of them, and no absolute path in what was said about an error.
    """
    state = validate_state(upgrade(json.loads(state_data.decode("utf-8"))))
    entries, _ = report.journal(journal)
    run = report.analyse(
        {"project_id": state["project_id"], "status": status, "source": None, "consistent": True,
         "files": {"state.json": state_data, "events.jsonl": journal}, "records": []},
        now=now,
    )
    if not run["readable"]:
        raise ValueError("the records of the run cannot be read")
    hidden = None if state["history"]["detail"] == "full" else tuple(places)
    copied, masked = _journal_copy(journal, hidden)
    story = _story(state, entries)
    finished = completed_at(state, entries)
    value: dict[str, Any] = _clean({
        "schema": SCHEMA,
        "gvidanto": __version__,
        "run": state["project_id"],
        "date": folder_name(state)[:10],
        "started_at": state["created_at"],
        "completed_at": finished,
        "status": status,
        "language": state["language"],
        "as_of": now,
        # The one journal, by its bytes. ``events.jsonl`` here is its copy, with its own checksum in ``files``.
        "journal": {"revision": state["revision"], "sha256": sha256_bytes(journal), "bytes": len(journal),
                    "masked_lines": masked},
        "report": run,
        "story": story,
    })
    if hidden is not None:
        value = _placeless(value, hidden)
    files = _records(state, hidden)
    files["events.jsonl"] = copied
    files["diagnostics/run.json"] = _diagnostics(state, entries, run)
    zone = zones.resolve(state["timezone"]) if state["timezone"] not in (None, zones.LOCAL) else zones.UTC
    files["REPORT.md"] = _report_text(value, zone).encode("utf-8")
    files["SUMMARY.md"] = summary_text(value, zone).encode("utf-8")
    value["files"] = {name: sha256_bytes(data) for name, data in sorted(files.items())}
    value["digest"] = _seal(value)
    files[REPORT] = dump_json(value).encode("utf-8")
    return folder_name(state), files, value


# -- the texts -----------------------------------------------------------------------------

#: What SUMMARY.md says around the recorded facts. A language without an entry gets English; codes, names and
#: what agents and people wrote are never translated.
_WORDS: dict[str, dict[str, str]] = {
    "en": {
        "unrecorded": "Saves without an entry in the journal",
        "title": "Run", "outcome": "Outcome", "started": "Started", "ended": "Finished", "open": "not finished",
        "elapsed": "Elapsed", "waits": "Waits", "phases": "Phases done", "phase": "Phase", "state": "State",
        "pr": "Pull request", "rounds": "Review rounds", "fixes": "Fix rounds", "time": "Time",
        "agents": "Agent launches", "repeated": "repeated", "accepted": "results accepted", "refused": "refused",
        "findings": "Findings left open", "experts": "Decisions of experts", "analyses": "analyses",
        "models": "Models reported", "switches": "model switches", "updates": "Branch updates",
        "conflicts": "conflicts", "costs": "Costs", "unknown": "not known", "none": "none",
        "limits": "Limitations", "next": "Next actions",
        "note": "Made by Gvidanto from the records of the run. A model is named as it was reported, not verified.",
    },
    "de": {
        "unrecorded": "Speicherungen ohne Eintrag im Journal",
        "title": "Lauf", "outcome": "Ergebnis", "started": "Beginn", "ended": "Ende", "open": "nicht beendet",
        "elapsed": "Dauer", "waits": "Wartezeiten", "phases": "Fertige Phasen", "phase": "Phase", "state": "Stand",
        "pr": "Pull Request", "rounds": "Prüfrunden", "fixes": "Korrekturrunden", "time": "Zeit",
        "agents": "Gestartete Agenten", "repeated": "wiederholt", "accepted": "Ergebnisse angenommen",
        "refused": "abgelehnt", "findings": "Offen gelassene Befunde", "experts": "Entscheidungen der Experten",
        "analyses": "Analysen", "models": "Gemeldete Modelle", "switches": "Modellwechsel",
        "updates": "Aktualisierungen des Branches", "conflicts": "Konflikte", "costs": "Kosten",
        "unknown": "nicht bekannt", "none": "keine", "limits": "Einschränkungen", "next": "Nächste Schritte",
        "note": "Von Gvidanto aus den Aufzeichnungen des Laufs erstellt. Ein Modell wird genannt, wie es gemeldet "
                "wurde; es ist nicht geprüft.",
    },
    "es": {
        "unrecorded": "Guardados sin entrada en el diario",
        "title": "Ejecución", "outcome": "Resultado", "started": "Inicio", "ended": "Fin", "open": "sin terminar",
        "elapsed": "Duración", "waits": "Esperas", "phases": "Fases terminadas", "phase": "Fase", "state": "Estado",
        "pr": "Pull request", "rounds": "Rondas de revisión", "fixes": "Rondas de corrección", "time": "Tiempo",
        "agents": "Agentes lanzados", "repeated": "repetidos", "accepted": "resultados aceptados",
        "refused": "rechazados", "findings": "Hallazgos dejados abiertos", "experts": "Decisiones de expertos",
        "analyses": "análisis", "models": "Modelos comunicados", "switches": "cambios de modelo",
        "updates": "Actualizaciones de la rama", "conflicts": "conflictos", "costs": "Costes",
        "unknown": "no se conocen", "none": "ninguno", "limits": "Limitaciones", "next": "Próximos pasos",
        "note": "Generado por Gvidanto a partir de los registros de la ejecución. Un modelo se nombra como se "
                "comunicó; no está verificado.",
    },
    "fr": {
        "unrecorded": "Enregistrements sans entrée dans le journal",
        "title": "Exécution", "outcome": "Résultat", "started": "Début", "ended": "Fin", "open": "non terminée",
        "elapsed": "Durée", "waits": "Attentes", "phases": "Phases terminées", "phase": "Phase", "state": "État",
        "pr": "Pull request", "rounds": "Tours de revue", "fixes": "Tours de correction", "time": "Temps",
        "agents": "Agents lancés", "repeated": "répétés", "accepted": "résultats acceptés", "refused": "refusés",
        "findings": "Constats laissés ouverts", "experts": "Décisions des experts", "analyses": "analyses",
        "models": "Modèles signalés", "switches": "changements de modèle", "updates": "Mises à jour de la branche",
        "conflicts": "conflits", "costs": "Coûts", "unknown": "non connus", "none": "aucun",
        "limits": "Limites", "next": "Prochaines étapes",
        "note": "Produit par Gvidanto à partir des enregistrements de l'exécution. Un modèle est nommé tel qu'il a "
                "été signalé ; il n'est pas vérifié.",
    },
    "pt": {
        "unrecorded": "Gravações sem entrada no diário",
        "title": "Execução", "outcome": "Resultado", "started": "Início", "ended": "Fim", "open": "não terminada",
        "elapsed": "Duração", "waits": "Esperas", "phases": "Fases concluídas", "phase": "Fase", "state": "Estado",
        "pr": "Pull request", "rounds": "Rodadas de revisão", "fixes": "Rodadas de correção", "time": "Tempo",
        "agents": "Agentes iniciados", "repeated": "repetidos", "accepted": "resultados aceitos",
        "refused": "recusados", "findings": "Achados deixados em aberto", "experts": "Decisões de especialistas",
        "analyses": "análises", "models": "Modelos informados", "switches": "trocas de modelo",
        "updates": "Atualizações da branch", "conflicts": "conflitos", "costs": "Custos",
        "unknown": "não conhecidos", "none": "nenhum", "limits": "Limitações", "next": "Próximos passos",
        "note": "Gerado pelo Gvidanto a partir dos registros da execução. Um modelo é citado como foi informado; "
                "não foi verificado.",
    },
    "ru": {
        "unrecorded": "Сохранений без записи в журнале",
        "title": "Запуск", "outcome": "Итог", "started": "Начало", "ended": "Окончание", "open": "не завершён",
        "elapsed": "Прошло", "waits": "Ожидания", "phases": "Завершено фаз", "phase": "Фаза", "state": "Состояние",
        "pr": "Pull request", "rounds": "Раундов ревью", "fixes": "Раундов исправлений", "time": "Время",
        "agents": "Запусков агентов", "repeated": "повторных", "accepted": "результатов принято",
        "refused": "отклонено", "findings": "Оставлено открытых замечаний", "experts": "Решения экспертов",
        "analyses": "анализов", "models": "Сообщённые модели", "switches": "смен модели",
        "updates": "Обновлений ветки", "conflicts": "конфликтов", "costs": "Стоимость", "unknown": "неизвестна",
        "none": "нет", "limits": "Ограничения", "next": "Дальнейшие действия",
        "note": "Составлено Gvidanto по записям запуска. Модель названа так, как о ней сообщили; она не проверена.",
    },
}
LANGUAGES = tuple(sorted(_WORDS))


def _words(language: Any) -> dict[str, str]:
    tag = language.split("-")[0].lower() if isinstance(language, str) else "en"
    return _WORDS.get(tag, _WORDS["en"])


def _waits(waits: dict[str, int]) -> str:
    """The waits with their times. ``no_wait`` is left out: that is the time the run did not wait for anything."""
    return ", ".join(f"{key} {report._duration(value)}" for key, value in waits.items()
                     if value and key != "no_wait") or "-"


def _title(value: dict[str, Any], phase_id: str) -> str:
    return squeeze(visible(str(value["story"]["titles"].get(phase_id) or "")))


def _own_links(value: dict[str, Any]) -> list[str]:
    """The links to pull requests this module writes itself, made from the numbers and the repository on record."""
    return [link for phase in value["report"]["phases"] if (link := report._pr_text(phase)).startswith("[")]


def _phase_rows(value: dict[str, Any]) -> list[str]:
    rows = []
    for phase in value["report"]["phases"]:
        spent = phase["time"]
        took = "-" if spent is None else report._duration(spent["elapsed_seconds"]) + (
            f" ({_waits(spent['waits'])})" if _waits(spent["waits"]) != "-" else "")
        title = _title(value, phase["id"])
        rows.append(
            f"| {phase['id']}{table_cell(': ' + markdown(title)) if title else ''} | {phase['stage']} | {report._pr_text(phase)} | "
            f"{phase['review_rounds']} | {phase['fix_rounds']} | {took} |"
        )
    return rows


def summary_text(value: dict[str, Any], zone: Any = zones.UTC) -> str:
    """``SUMMARY.md``: one page for a person, in the language of the run when this module speaks it."""
    word = _words(value["language"])
    run, story = value["report"], value["story"]
    timing, agents, models = run["time"], run["agents"], run["models"]
    used = ", ".join(f"{item['role']} {item['model']} ({item['count']})" for item in models["used"]["by_role"])
    switches = sum(count or 0 for count in models["switches"].values())
    decided = ", ".join(f"{name} {count}" for name, count in story["disputes_decided"].items())
    ended = zones.shown(value["completed_at"], zone) or word["open"]
    final, lost = run["final"], run["journal"]["unrecorded"]
    lines = [
        f"# {word['title']} {value['run']}",
        "",
        f"- {word['outcome']}: {report._outcome_line(run).partition('Outcome: ')[2].rstrip('.')}",
        f"- {word['started']}: {zones.shown(value['started_at'], zone)}. {word['ended']}: {ended}. "
        f"{word['elapsed']}: {report._duration(timing['elapsed_seconds'])}",
        f"- {word['waits']}: {_waits(timing['waits'])}",
        f"- {word['phases']}: {run['completion']['done']}/{run['completion']['planned']}",
        f"- {word['agents']}: {report._count(agents['launches'])} ({word['repeated']} {agents['relaunched']}); "
        f"{word['accepted']}: {report._count(agents['accepted'])}; {word['refused']}: {agents['refused']}",
        f"- {word['findings']}: {run['review']['left_open']}",
        f"- {word['experts']}: {decided or word['none']}; {word['analyses']}: {story['analyses']}",
        f"- {word['models']}: {used or word['none']}; {word['switches']}: {switches}",
        f"- {word['updates']}: {story['branch_updates']}; {word['conflicts']}: {story['conflicts']}",
        f"- {word['costs']}: {word['unknown'] if story['costs'] is None else story['costs']}",
        *([f"- {word['unrecorded']}: {lost['saves']} ({', '.join(f'r{low} - r{high}' for low, high in lost['between'])})"]
          if lost["saves"] else []),
        "",
        f"| {word['phase']} | {word['state']} | {word['pr']} | {word['rounds']} | {word['fixes']} | {word['time']} |",
        "| --- | --- | --- | --- | --- | --- |",
        *_phase_rows(value),
    ]
    if final is not None:
        own = _own_links(value)
        lines += ["", f"{word['limits']}: {markdown('; '.join(final['limitations']), keep=own) or word['none']}",
                  "", f"{word['next']}: {markdown('; '.join(final['next_actions']), keep=own) or word['none']}"]
    return "\n".join([*lines, "", word["note"]]) + "\n"


def story_lines(value: dict[str, Any]) -> list[str]:
    """What the history says beside the run report, in English."""
    story = value["story"]
    lines = ["", "Time of each phase (from its preparation to its end; the waits inside it in parentheses):"]
    for phase in value["report"]["phases"]:
        spent = phase["time"]
        text = "not started, or not recorded" if spent is None else (
            report._duration(spent["elapsed_seconds"]) + ("" if spent["ended_at"] else " so far")
            + f" (waits: {_waits(spent['waits'])})")
        lines.append(f"- {phase['id']}: {text}.")
    decided = ", ".join(f"{count} {name}" for name, count in story["disputes_decided"].items()) or "none"
    lines += [
        "",
        f"Experts: disputed findings decided: {decided}; second opinions: {story['second_opinions']}; analyses: "
        f"{story['analyses']}; experiments: {story['experiments']['ran']} run, {story['experiments']['refused']} not "
        "run.",
        f"Reviews that could not judge and were replaced: {story['replaced_reviews']}.",
        f"Branches: {story['branch_updates']} update(s) and {story['conflicts']} conflict(s) recorded.",
        "Costs: not known. Gvidanto sees no bill and no token count, and estimates nothing.",
    ]
    return lines


def _report_text(value: dict[str, Any], zone: Any) -> str:
    lines = [f"# Report of run {value['run']}", "",
             f"As of {zones.shown(value['as_of'], zone)}, by Gvidanto {value['gvidanto']}, from revision "
             f"{value['journal']['revision']} of the records.", ""]
    # What agents wrote stands quoted in it: as a file it is escaped as Markdown as well.
    text = "\n".join([*lines, *report.render_run(value["report"], zone), *story_lines(value)])
    return markdown(text, keep=_own_links(value)) + "\n"


# -- one export ------------------------------------------------------------------------------


def _aside(area: Area, name: str, data: bytes, now: str) -> None:
    """Keep a file somebody changed or put here under another name before its place is written."""
    stem, dot, suffix = name.rpartition(".")
    base = f"{stem if dot else name}.manual-{compact(now)}"
    number = 1
    while True:
        candidate = (base if number == 1 else f"{base}-{number}") + (f".{suffix}" if dot else "")
        found = area.read(candidate)
        if found == data:
            return
        if found is None:
            area.write(candidate, data)
            return
        number += 1


def _known(area: Area, place: str) -> dict[str, set[str]]:
    """The checksums of what the module wrote in a folder, or was about to write when it was cut off."""
    known: dict[str, set[str]] = {}
    kept = area.read(place + REPORT)
    before = read_report(kept)
    if kept is not None and before is not None:
        for name, digest in {**before["files"], REPORT: sha256_bytes(kept)}.items():
            known.setdefault(str(name), set()).add(str(digest))
    planned = area.read(place + INTENT)
    value = read_report(planned)
    if planned is not None and value is not None:
        for name, digests in value["files"].items():
            known.setdefault(str(name), set()).update(str(item) for item in digests if isinstance(digests, list))
        known.setdefault(INTENT, set()).add(sha256_bytes(planned))
    return known


def _sweep(area: Area, folder: str, names: Iterable[str]) -> None:
    """Remove the unfinished files a writer that died left of ``names``. The lock is held: nobody writes them now."""
    known = set(names)
    for name in area.names(folder):
        if _UNFINISHED.search(name) and _UNFINISHED.sub("", name) in known:
            area.remove(f"{FOLDER}/{folder}/{name}")


def apply(area: Area, folder: str, files: dict[str, bytes], *, now: str) -> None:
    """Bring one folder to ``files``. What the module did not write there, or somebody changed, is kept."""
    place = f"{FOLDER}/{folder}/"
    known = _known(area, place)
    _sweep(area, folder, {*known, *files, INTENT})
    changed = [name for name in [*sorted(name for name in files if name != REPORT), REPORT]
               if area.read(place + name) != files[name]]
    if changed and not area.atomic:
        found = area.read(place + INTENT)
        if found is not None and sha256_bytes(found) not in known.get(INTENT, set()):
            _aside(area, place + INTENT, found, now)
        plan: dict[str, Any] = {"schema": SCHEMA, "files": {
            name: sorted({*known.get(name, set()), sha256_bytes(data)}) for name, data in files.items()}}
        plan["files"].update({name: sorted(known[name]) for name in known if name not in files and name != INTENT})
        plan["digest"] = _seal(plan)
        area.write(place + INTENT, dump_json(plan).encode("utf-8"))
    for name in changed:
        found = area.read(place + name)
        if found is not None and sha256_bytes(found) not in known.get(name, set()):
            _aside(area, place + name, found, now)
        area.write(place + name, files[name])
    for name in known:
        if name not in files and name != INTENT:
            _drop(area, place, name, known)
    _drop(area, place, INTENT, _known(area, place))


def _drop(area: Area, place: str, name: str, known: dict[str, set[str]]) -> None:
    """Remove a file of an export, unless it is not as the module wrote it."""
    if ".." in name.split("/") or name.startswith("/") or "\\" in name:
        return
    found = area.read(place + name)
    if found is not None and sha256_bytes(found) in known.get(name, set()):
        area.remove(place + name)


def discard(area: Area, folder: str) -> None:
    """Remove what the module wrote in a folder. ``report.json`` goes last: until then it says what is left."""
    place = f"{FOLDER}/{folder}/"
    known = _known(area, place)
    _sweep(area, folder, {*known, INTENT})
    for name in sorted(known, key=lambda item: (item == REPORT, item == INTENT)):
        _drop(area, place, name, known)


def records_over(state_data: bytes, journal: bytes, *, now: str, days: int) -> bool:
    """:func:`is_over` from the records of a run, without making its export."""
    state = upgrade(json.loads(state_data.decode("utf-8")))
    if state["prep"] != "DONE":
        return False
    return is_over({"completed_at": completed_at(state, report.journal(journal)[0])}, now=now, days=days)


def is_over(value: dict[str, Any], *, now: str, days: int) -> bool:
    """Whether a finished run is older than its days: exactly ``days`` old it is still kept.

    A time that lies ahead (a clock that was set back) is not old.
    """
    end = value.get("completed_at")
    return is_time(end) and is_time(now) and seconds_between(str(end), now) > days * 86400


def expire(area: Area, *, now: str, days: int, active: str | None) -> list[str]:
    """Remove the exports of finished runs whose days are over; the folders that were removed or emptied.

    ``report.json`` goes last, so an interrupted removal goes on with the
    next change. A folder without a report this module wrote is not the
    module's: it stays, whatever its name says.
    """
    gone = []
    for folder in area.folders():
        match = _FOLDER.match(folder)
        value = read_report(area.read(f"{FOLDER}/{folder}/{REPORT}")) if match else None
        if (value is None or value.get("run") != match[2] or value["run"] == active
                or value.get("status") != "archived" or not is_over(value, now=now, days=days)):
            continue
        try:
            discard(area, folder)
        except (OSError, StoreConflict):
            continue  # a link in it, or a file somebody holds open: this folder stays, the others are looked at
        gone.append(folder)
    return gone


def index_text(area: Area, *, days: int, passed_over: Iterable[str] = ()) -> str:
    """``HISTORY.md``, made from the folders alone, newest first. It names the folders that could not be written."""
    lines = [
        "# History of the Gvidanto runs", "",
        "Generated from the folders below; an edited copy is kept beside it when it is made again. A finished run is "
        f"kept for {days} days after its end, one that did not finish until you remove it.", "",
        "| Started | Run | Outcome | Phases done | Elapsed |", "| --- | --- | --- | --- | --- |",
    ]
    rows = 0
    for folder in sorted(area.folders(), reverse=True):
        if not _FOLDER.match(folder):
            continue
        value = read_report(area.read(f"{FOLDER}/{folder}/{REPORT}"))
        rows += 1
        if value is None:
            lines.append(f"| {folder[:10]} | {folder[11:]} | not read: its report.json was changed or is missing | - | - |")
            continue
        run = value["report"]
        lines.append(
            f"| {folder[:10]} | [{folder[11:]}]({FOLDER}/{folder}/SUMMARY.md) | {run['outcome']} | "
            f"{run['completion']['done']}/{run['completion']['planned']} | "
            f"{report._duration(run['time']['elapsed_seconds'])}{' so far' if run['time']['open'] else ''} |"
        )
    if not rows:
        lines.append("| - | none | - | - | - |")
    skipped = sorted({*passed_over, *area.linked()})
    if skipped:
        # A name in there may be anybody's: it is shown as code, without what could end that.
        lines += ["", "Not written or read, because a link stands there or in it, or a file could not be written: "
                  + ", ".join("`" + squeeze(visible(name)).replace("`", "'") + "`" for name in skipped) + "."]
    body = "\n".join(lines) + "\n"
    return body + f"\n{_MARK}{sha256_bytes(body.encode('utf-8'))} -->\n"


def _index_is_ours(data: bytes) -> bool:
    body, mark, rest = data.decode("utf-8", "replace").partition("\n" + _MARK)
    return bool(mark) and rest == sha256_bytes(body.encode("utf-8")) + " -->\n"


def write_index(area: Area, *, now: str, days: int, passed_over: Iterable[str] = ()) -> None:
    data = index_text(area, days=days, passed_over=passed_over).encode("utf-8")
    found = area.read(INDEX)
    if found == data:
        return
    if found is not None and not _index_is_ours(found):
        _aside(area, INDEX, found, now)
    area.write(INDEX, data)


# -- the command -------------------------------------------------------------------------------


def overview(records: Iterable[dict[str, Any]], *, now: str, root: Path | None = None) -> list[dict[str, Any]]:
    """One row for each run, newest first, from the records themselves; ``root`` says which folder exists here."""
    rows = []
    for snapshot in records:
        run = report.analyse(snapshot, now=now)
        row: dict[str, Any] = {"run": run["project_id"], "status": run["status"], "outcome": run["outcome"],
                               "date": None, "folder": None, "phases_done": None, "phases": None,
                               "review_rounds": None, "elapsed_seconds": None}
        if run["readable"]:
            started = run["time"]["started_at"]
            row.update(date=parse_time(started).date().isoformat() if is_time(started) else None,
                       phases_done=run["completion"]["done"], phases=run["completion"]["planned"],
                       review_rounds=run["review"]["rounds"], elapsed_seconds=run["time"]["elapsed_seconds"])
            folder = f"{row['date']}_{row['run']}"
            if root is not None and (root / FOLDER / folder / REPORT).is_file():
                row["folder"] = f".gvidanto/{FOLDER}/{folder}"
        rows.append(row)
    return rows


def overview_text(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return "There is no Gvidanto run in this project yet.\n"
    lines = ["# Gvidanto runs, newest first", "",
             "| Started | Run | Status | Outcome | Phases done | Review rounds | Elapsed | Folder |",
             "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for row in rows:
        done = f"{row['phases_done']}/{row['phases']}" if row["phases"] is not None else "-"
        lines.append(
            f"| {row['date'] or '?'} | {row['run'] or '?'} | {row['status']} | {row['outcome']} | {done} | "
            f"{'-' if row['review_rounds'] is None else row['review_rounds']} | "
            f"{report._duration(row['elapsed_seconds'])} | {row['folder'] or 'none here'} |"
        )
    return "\n".join([*lines, "", "Read only: nothing was changed. One run in full: history --run ID."]) + "\n"


def detail(snapshot: dict[str, Any], *, now: str) -> dict[str, Any]:
    """The report of one run with what the history adds to it, from its records."""
    run = report.analyse(snapshot, now=now)
    if not run["readable"]:
        return {"report": run, "story": None}
    files = snapshot["files"]
    state = validate_state(upgrade(json.loads(files["state.json"].decode("utf-8"))))
    entries, _ = report.journal(files.get("events.jsonl"))
    return {"report": run, "story": _clean(_story(state, entries))}


def detail_text(found: dict[str, Any], zone: Any = zones.UTC) -> str:
    lines = report.render_run(found["report"], zone)
    return visible("\n".join([*lines, *(story_lines(found) if found["story"] is not None else [])])) + "\n"


__all__ = [
    "Area", "CATCH_UP", "FOLDER", "INDEX", "LANGUAGES", "LocalArea", "MILESTONES", "REPORT",
    "apply", "completed_at", "detail", "discard", "records_over", "detail_text", "expire", "files_of", "folder_name", "index_text", "is_over",
    "overview", "overview_text", "read_report", "summary_text", "write_index",
]

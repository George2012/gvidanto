"""The words :mod:`gvidanto.intake` knows a stage, its order, its name and its criteria by, in many languages.

The lists are closed and only recognise. Where the text marks stages, a line
that begins with a stage word and a number in a form the rules do not read is
asked about, and so is a section beside one that may be a stage (R-ZERO-4). A
stage named only by a word that is not listed here, in a text that marks its
other stages, is not noticed by these rules: the check of the plan looks for it.
"""

from __future__ import annotations

import re
from typing import Iterable

def _folded(words: Iterable[str]) -> frozenset[str]:
    return frozenset(word.casefold() for word in words)


#: Words that name a stage, each with the plurals accepted as a table header.
STAGE_WORDS: dict[str, tuple[str, ...]] = {
    # English, and what other languages write alike
    "phase": ("phases", "phasen"),
    "stage": ("stages",),
    "step": ("steps",),
    "milestone": ("milestones",),
    "iteration": ("iterations", "iterationen"),
    "part": ("parts",),
    "sprint": ("sprints",),
    # Russian and Ukrainian
    "этап": ("этапы",),
    "фаза": ("фазы", "фази"),
    "шаг": ("шаги",),
    "стадия": ("стадии",),
    "итерация": ("итерации",),
    "етап": ("етапи",),
    "крок": ("кроки",),
    "стадія": ("стадії",),
    "ітерація": ("ітерації",),
    # Spanish, Portuguese, Italian
    "fase": ("fases", "fasi"),
    "etapa": ("etapas",),
    "paso": ("pasos",),
    "passo": ("passos", "passi"),
    "hito": ("hitos",),
    "tappa": ("tappe",),
    # French
    "étape": ("étapes",),
    "jalon": ("jalons",),
    # German
    "schritt": ("schritte",),
    "etappe": ("etappen",),
    "meilenstein": ("meilensteine",),
    # Polish
    "etap": ("etapy",),
    "faza": ("fazy",),
    "krok": ("kroki",),
    "kamień milowy": ("kamienie milowe",),
    # Chinese and Japanese
    "阶段": (),
    "階段": (),
    "步骤": (),
    "里程碑": (),
    "フェーズ": (),
    "段階": (),
    "ステップ": (),
    # Arabic and Hebrew, with and without the article
    "المرحلة": ("المراحل",),
    "مرحلة": ("مراحل",),
    "الخطوة": ("الخطوات",),
    "خطوة": ("خطوات",),
    "שלב": ("שלבים", "השלבים"),
    "השלב": (),
    "צעד": ("צעדים",),
    "אבן דרך": ("אבני דרך",),
}

#: Stage words that also number the steps of a procedure, such as how to reproduce a defect.
STEP_WORDS = frozenset({
    "step", "шаг", "крок", "paso", "passo", "étape", "schritt", "krok", "步骤", "ステップ", "part", "stage",
    "الخطوة", "خطوة", "צעד",
})

#: Stage words that a table may have in its head and be about something else: "| Part | Job |", "| Step | Command |".
WEAK_FAMILIES = (STEP_WORDS | {"passo", "krok"}) - {"stage", "étape"}

#: Words for a part of the work that holds phases: beside phases of their own it is not one more way to count them.
HOLDING_WORDS = frozenset({
    "milestone", "part", "stage", "hito", "jalon", "meilenstein", "kamień milowy", "里程碑", "אבן דרך",
})
#: Words for the phases such a part holds.
HELD_WORDS = frozenset({
    "phase", "фаза", "fase", "faza", "этап", "етап", "etapa", "étape", "etap", "阶段", "階段", "フェーズ", "段階",
    "المرحلة", "مرحلة", "שלב", "השלב",
})

#: The stage words written without spaces around them.
CJK_WORDS = ("阶段", "階段", "步骤", "里程碑", "フェーズ", "段階", "ステップ")

#: Marks the last stage: its number is the one after the stages before it.
LAST = 0

#: Ordinal words, by the number they stand for (``LAST`` for the final one).
_ORDINAL_FORMS: dict[int, str] = {
    1: "first one первый первая перший перша primera primero primeira primeiro prima primo première premier erste "
       "erster erstes pierwszy pierwsza uno una um uma un une eins jeden "
       "الأولى الأول ראשון הראשון ראשונה הראשונה א א' א׳ أ",
    2: "second two второй вторая другий друга segunda segundo seconda secondo deuxième seconde zweite zweiter "
       "zweites drugi druga dos dois due deux zwei dwa "
       "الثانية الثاني שני השני שנייה השנייה ב ב' ב׳ ب",
    3: "third three третий третья третій третя tercera tercero terceira terceiro terza terzo troisième dritte "
       "dritter drittes trzeci trzecia tres três tre trois drei trzy "
       "الثالثة الثالث שלישי השלישי שלישית ג ג' ג׳ ج",
    4: "fourth four четвёртый четвертый четвёртая четвертая четвертий четверта cuarta cuarto quarta quarto "
       "quatrième vierte vierter viertes czwarty czwarta cuatro quatro quattro quatre vier cztery "
       "الرابعة الرابع רביעי הרביעי רביעית ד ד' ד׳ د",
    5: "fifth five пятый пятая п'ятий п'ята quinta quinto cinquième fünfte fünfter fünftes piąty piąta cinco "
       "cinque cinq fünf pięć "
       "الخامسة الخامس חמישי החמישי חמישית ה' ה׳",
    6: "sixth six шестой шестая шостий шоста sexta sexto sesta sesto sixième sechste sechster sechstes szósty "
       "szósta seis sei sechs sześć "
       "السادسة السادس שישי השישי שישית ו' ו׳",
    7: "seventh seven седьмой седьмая сьомий сьома séptima séptimo sétima sétimo settima settimo septième siebte "
       "siebter siebtes siódmy siódma siete sete sette sept sieben siedem "
       "السابعة السابع שביעי השביעי שביעית ז' ז׳",
    8: "eighth eight восьмой восьмая восьмий восьма octava octavo oitava oitavo ottava ottavo huitième achte achter "
       "achtes ósmy ósma ocho oito otto huit acht osiem "
       "الثامنة الثامن שמיני השמיני שמינית ח' ח׳",
    9: "ninth nine девятый девятая дев'ятий дев'ята noveno novena nono nona neuvième neunte neunter neuntes "
       "dziewiąty dziewiąta nueve nove neuf neun dziewięć "
       "التاسعة التاسع תשיעי התשיעי תשיעית ט' ט׳",
    10: "tenth ten десятый десятая десятий десята décimo décima decimo decima dixième zehnte zehnter zehntes "
        "dziesiąty dziesiąta diez dez dieci dix zehn dziesięć "
        "العاشرة العاشر עשירי העשירי עשירית י' י׳",
    11: "eleventh eleven одиннадцатый одиннадцатая undécimo undicesimo onzième elfte elfter once onze undici elf",
    12: "twelfth twelve двенадцатый двенадцатая duodécimo dodicesimo douzième zwölfte zwölfter doce doze dodici "
        "douze zwölf",
    LAST: "final last closing последний последняя финальный финальная заключительный заключительная завершающий "
          "завершающая останній остання фінальний фінальна завершальний завершальна última último ultima ultimo "
          "finale dernière dernier letzte letzter letztes finaler finales abschließende ostatni ostatnia końcowy "
          "końcowa laatste الأخيرة الأخير النهائية النهائي אחרון האחרון אחרונה האחרונה סופי הסופי",
}
#: The keys are folded like every text that is looked up in them (``str.casefold``: "abschließende" has "ss" there).
ORDINALS: dict[str, int] = {word.casefold(): number for number, words in _ORDINAL_FORMS.items() for word in words.split()}
#: The same words for a pattern, as they are written and folded ("ABSCHLIESSENDE").
ORDINAL_WORDS = tuple(dict.fromkeys(
    form for words in _ORDINAL_FORMS.values() for word in words.split() for form in (word, word.casefold())
))
CJK_NUMBERS: dict[str, int] = {sign: number for number, sign in enumerate("一二三四五六七八九十", start=1)}


def cjk_number(signs: str) -> int:
    """``十二`` as 12, up to 99; 0 for what is no number."""
    head, ten, tail = signs.partition("十")
    if not ten:
        return CJK_NUMBERS.get(signs, 0)
    if any(part and part not in CJK_NUMBERS for part in (head, tail)):
        return 0
    return (CJK_NUMBERS[head] if head else 1) * 10 + (CJK_NUMBERS[tail] if tail else 0)


CJK_LAST = ("最终", "最後の", "最终的", "最后", "最後", "最終")

#: Names stages often have when nothing numbers them. A strong name is hardly the title of an ordinary section;
#: a weak one often is, and counts only beside a strong one.
STRONG_NAMES = _folded({
    "discovery", "kickoff", "kick-off", "user testing", "usability testing", "user acceptance testing", "uat", "beta",
    "beta test", "beta testing", "pilot", "launch", "soft launch", "rollout", "roll-out", "go-live", "go live",
    "handover", "development", "прототип", "пилот", "запуск", "внедрение", "пользовательское тестирование", "пілот",
    "впровадження", "тестування з користувачами", "descubrimiento", "lanzamiento", "pruebas de usuario", "desarrollo",
    "descoberta", "lançamento", "testes de usuário", "desenvolvimento", "scoperta", "lancio", "test utente",
    "sviluppo", "découverte", "lancement", "tests utilisateurs", "développement", "nutzertests", "markteinführung",
    "einführung", "entwicklung", "odkrywanie", "uruchomienie", "wdrożenie", "testy użytkowników", "调研", "开发",
    "用户测试", "上线", "发布", "ディスカバリー", "開発", "ユーザーテスト", "ローンチ", "リリース",
})
WEAK_NAMES = _folded({
    "research", "analysis", "planning", "design", "prototype", "prototyping", "implementation", "build", "testing",
    "test", "qa", "integration", "release", "deployment", "review", "maintenance", "support", "polish", "анализ",
    "исследование", "дизайн", "проектирование", "разработка", "реализация", "тестирование", "релиз", "аналіз",
    "дослідження", "проєктування", "розробка", "реалізація", "тестування", "реліз", "análisis", "diseño",
    "implementación", "pruebas", "análise", "implementação", "testes", "analisi", "progettazione", "implementazione",
    "analyse", "conception", "réalisation", "entwurf", "umsetzung", "tests", "analiza", "projekt", "projektowanie",
    "implementacja", "testy", "设计", "实现", "测试", "分析", "設計", "実装", "テスト",
})
#: Words before a stage word that name no stage: "the next phase".
NO_NAMES = _folded({
    "the", "this", "that", "each", "every", "next", "current", "another", "one", "any", "per", "in", "a", "an", "all",
    "эта", "этот", "каждый", "следующий", "следующая", "la", "el", "le", "die", "der", "das", "diese", "jede",
    "nächste", "cette", "chaque", "ogni", "cada", "esta", "este",
})

#: Words that introduce the acceptance criteria of a stage.
CRITERIA_WORDS = (
    "definition of done", "how to check", "done when", "acceptance", "criteria",
    "готово, когда", "как проверить", "критерии", "приёмка", "приемка", "приёмки", "приемки",
    "критерії", "як перевірити", "готово, коли", "приймання",
    "condiciones de aceptación", "condições de aceitação", "condizioni di accettazione",
    "conditions d'acceptation", "warunki akceptacji", "условия приёмки", "условия приемки", "умови приймання",
    "готово когда", "готово коли", "abnahme", "abnahmebedingungen", "acceptatiecriteria", "acceptatie", "dod",
    "criterios", "critérios", "criteri", "critères", "définition de terminé",
    "kriterien", "akzeptanzkriterien", "abnahmekriterien", "fertig, wenn",
    "kryteria", "验收标准", "驗收標準", "受け入れ基準", "受入基準", "完了条件", "完成标准", "完成条件",
    # "Done when" as other languages say it
    "terminé quand", "terminée quand", "terminé lorsque", "terminée lorsque", "fini quand", "fini lorsque",
    "terminado cuando", "terminada cuando", "hecho cuando", "listo cuando", "completado cuando", "concluído quando",
    "concluída quando", "pronto quando", "pronta quando", "feito quando", "fatto quando", "finito quando",
    "completato quando", "fertig wenn", "erledigt, wenn", "erledigt wenn", "abgeschlossen, wenn", "abgeschlossen wenn",
    "gotowe, gdy", "gotowe gdy", "ukończone, gdy", "ukończone gdy", "zakończone, gdy", "zakończone gdy",
    "выполнено, когда", "выполнено когда", "завершено, когда", "завершено когда", "виконано, коли", "виконано коли",
    "تم عندما", "تتم عندما", "يتم عندما", "تنتهي عندما", "ينتهي عندما", "تكتمل عندما", "يكتمل عندما", "اكتمل عندما",
    "مكتمل عندما", "منجز عندما", "معايير القبول", "شروط القبول", "معايير الإنجاز", "تعريف الإنجاز",
    "בוצע כאשר", "הושלם כאשר", "הושלמה כאשר", "מוכן כאשר", "מוכנה כאשר", "גמור כאשר", "הסתיים כאשר", "נגמר כאשר",
    "קריטריוני קבלה", "קריטריונים לקבלה", "תנאי קבלה", "הגדרת סיום",
)
#: The last words of the ones that need no colon: "Harvest. Done when the crop is in".
WHEN_WORDS = frozenset("when когда коли cuando quand lorsque quando wenn gdy عندما כאשר".split())
#: Words before a criteria word that name nothing: "Overall acceptance criteria", "Our definition of done".
NO_LABEL = _folded({
    "overall", "general", "common", "shared", "global", "phase", "stage", "step", "this", "these", "that", "each",
    "every", "main", "key", "our", "their", "project", "with", "from", "same", "following", "all", "additional", "further",
    "user", "minimum", "measurable", "technical", "functional", "are", "the", "business", "exit", "entry", "general",
    "общие", "allgemeine", "gemeinsame", "generales", "gerais", "generali", "générales", "généraux", "ogólne",
})
#: Words of a label that speaks about all stages.
SHARED = _folded({
    "overall", "general", "common", "shared", "global", "project", "general", "общие", "общий", "загальні", "allgemeine",
    "gemeinsame", "generales", "gerais", "generali", "générales", "généraux", "ogólne", "wspólne",
})
#: What a cell or a criterion says that is still open. Signs alone say nothing either (``intake``).
PLACEHOLDERS = _folded({
    "n/a", "n.a.", "na", "tbd", "t.b.d.", "tba", "tbc", "todo", "to do", "to be defined", "to be determined",
    "to be decided", "to be done", "none", "xxx", "pending", "уточняется", "будет уточнено", "не определено", "нет",
    "уточнюється", "немає", "por definir", "a definir", "da definire", "à définir", "a définir", "offen",
    "noch offen", "zu klären", "do ustalenia", "brak", "待定", "未定", "无", "無", "なし", "يحدد لاحقا", "لاحقا", "لا يوجد",
    "ייקבע בהמשך", "ייקבע", "אין",
})

#: Labels and sections that are certainly about something else than criteria or a stage of the work.
NEUTRAL = _folded({
    "note", "notes", "task", "tasks", "to do", "todo", "deliverables", "deliverable", "output", "outputs", "owner",
    "owners", "duration", "estimate", "timeline", "schedule", "budget", "dependencies", "depends on", "risk", "risks",
    "out of scope", "scope", "non-goals", "goals", "goal", "overview", "summary", "introduction", "background",
    "context", "references", "links", "appendix", "glossary", "open questions", "questions", "assumptions", "team",
    "files", "file", "files to touch", "files to change", "commands", "command",
    "verification commands", "commands to run", "rollback", "rollback plan", "roll back", "deliverables and files",
    "goal", "architecture", "implementation", "implementation notes", "approach", "technical notes", "future work",
    "файлы", "команды", "откат", "файли", "команди", "відкат", "archivos", "comandos", "arquivos", "file da modificare",
    "comandi", "fichiers", "commandes", "dateien", "befehle", "pliki", "polecenia",
    "contents", "table of contents", "changelog", "stakeholders", "задачи", "примечание", "примечания", "риски",
    "введение", "обзор", "задачі", "примітка", "примітки", "ризики", "notas", "nota", "tareas", "riesgos", "resumen",
    "tarefas", "riscos", "resumo", "attività", "rischi", "tâches", "risques", "remarque", "aufgaben", "hinweis",
    "risiken", "überblick", "zadania", "uwagi", "ryzyka",
})
#: The usual names of the sections of a plan that are text: with a list of their own they are no question.
SECTIONS = NEUTRAL | _folded({
    # en
    "constraints", "requirements", "non-functional requirements", "functional requirements", "tech stack",
    "technology stack", "technical context", "technical details", "technical design", "testing strategy",
    "test strategy", "test plan", "success metrics", "metrics", "kpis", "milestones", "resources", "decisions",
    "key decisions", "communication", "communication plan", "checklist", "rollout plan", "release plan",
    "prerequisites", "preconditions", "motivation", "problem", "problem statement", "objectives", "purpose",
    "vision", "audience", "users", "target users", "user stories", "use cases", "terminology", "definitions",
    "faq", "contacts", "roles", "responsibilities", "roles and responsibilities", "process", "workflow",
    "conventions", "guidelines", "limitations", "known issues", "known limitations", "issues", "alternatives",
    "alternatives considered", "trade-offs", "tradeoffs", "mitigations", "security considerations",
    "considerations", "monitoring", "documentation", "sources", "further reading",
    "see also", "related work", "related documents", "history", "status", "current state", "current situation",
    "conclusion", "next steps", "later", "ideas", "nice to have", "order", "why this order", "priorities",
    "acknowledgements", "license", "agenda", "attachments", "in scope", "about", "description", "details",
    "automated verification", "manual verification", "automated checks", "manual checks", "automated", "manual",
    "current state analysis", "desired end state", "what we're not doing", "what we’re not doing", "what we are not doing",
    "what we do not do", "what this does not cover", "principles", "guiding principles", "design principles", "ground rules",
    "decision log", "decisions log", "decision record", "change log", "changelog", "governance", "performance considerations",
    "rollout checklist", "release checklist", "launch checklist", "how we work", "how we work together",
    "working agreement", "ways of working", "implementation approach", "approach", "key discoveries", "key findings",
    "findings", "migration notes", "implementation notes", "testing notes", "rollback plan", "rollback", "backout plan",
    "escalation", "file structure",
    "project structure", "directory structure", "repository structure", "files", "commands", "key files", "global constraints",
    "changes required", "key activities", "activities", "summary of changes", "stakeholder map", "raci", "raci matrix",
    "general", "remarks", "comments", "costs", "cost", "effort", "staffing", "tools", "tooling", "environment",
    "environments", "infrastructure", "data model", "dependencies and risks",
    # de
    "ziele", "ziel", "nicht-ziele", "anhang", "anhänge", "offene fragen", "fragen", "hintergrund", "notizen",
    "anmerkungen", "bemerkungen", "einleitung", "einführung in das thema", "zusammenfassung", "übersicht",
    "umfang", "nicht im umfang", "zeitplan", "termine", "budget", "kosten", "team", "beteiligte", "rollen",
    "verantwortlichkeiten", "anforderungen", "voraussetzungen", "einschränkungen", "rahmenbedingungen", "annahmen",
    "abhängigkeiten", "architektur", "technik", "technologie", "technologien", "meilensteine", "ressourcen",
    "entscheidungen", "kommunikation", "checkliste", "glossar", "quellen", "referenzen", "links", "inhalt",
    "inhaltsverzeichnis", "ausgangslage", "motivation", "kennzahlen", "erfolgskriterien", "teststrategie",
    "nächste schritte", "status", "lieferobjekte", "ergebnisse", "kontext", "problemstellung", "zweck",
    "zielgruppe", "warum diese reihenfolge", "ist-zustand", "ist-analyse", "soll-zustand", "zielzustand", "zielbild",
    "was wir nicht tun", "was wir nicht machen", "nicht enthalten", "prinzipien", "grundsätze", "leitlinien",
    "entscheidungsprotokoll", "entscheidungslog", "governance", "arbeitsweise",
    "zusammenarbeit", "so arbeiten wir", "vorgehen", "vorgehensweise", "änderungsprotokoll",
    # es
    "objetivos", "objetivo", "no objetivos", "anexo", "anexos", "apéndice", "apéndices", "preguntas abiertas",
    "preguntas", "antecedentes", "contexto", "introducción", "visión general", "resumen ejecutivo", "alcance",
    "fuera de alcance", "fuera del alcance", "calendario", "cronograma", "plazos", "presupuesto", "costes",
    "costos", "equipo", "interesados", "partes interesadas", "responsables", "requisitos", "restricciones",
    "limitaciones", "supuestos", "suposiciones", "dependencias", "arquitectura", "tecnología", "tecnologías",
    "pila tecnológica", "hitos", "recursos", "decisiones", "comunicación", "lista de verificación", "glosario",
    "referencias", "fuentes", "enlaces", "índice", "contenido", "métricas", "métricas de éxito", "indicadores",
    "estrategia de pruebas", "próximos pasos", "estado", "entregables", "observaciones", "motivación", "problema",
    "análisis del estado actual", "estado actual", "situación actual", "estado deseado", "estado final deseado",
    "qué no haremos", "lo que no haremos", "lo que no hacemos", "principios", "registro de decisiones", "gobernanza",
    "cómo trabajamos", "forma de trabajo", "enfoque", "registro de cambios",
    # pt
    "objetivos", "objetivo", "anexo", "anexos", "apêndice", "apêndices", "perguntas em aberto",
    "questões em aberto", "perguntas", "contexto", "introdução", "visão geral", "escopo", "âmbito",
    "fora do escopo", "fora do âmbito", "cronograma", "calendário", "prazos", "orçamento", "custos", "equipe",
    "equipa", "partes interessadas", "responsáveis", "requisitos", "restrições", "limitações", "premissas",
    "pressupostos", "dependências", "arquitetura", "tecnologia", "tecnologias", "marcos", "recursos", "decisões",
    "comunicação", "lista de verificação", "glossário", "referências", "fontes", "links", "índice", "conteúdo",
    "métricas", "métricas de sucesso", "indicadores", "estratégia de testes", "próximos passos", "estado",
    "entregáveis", "observações", "motivação", "problema", "análise do estado atual", "estado atual", "situação atual",
    "estado final desejado", "estado desejado", "o que não faremos", "o que não vamos fazer", "princípios",
    "registro de decisões", "registo de decisões", "governança", "como trabalhamos", "abordagem",
    # it
    "obiettivi", "obiettivo", "allegato", "allegati", "appendice", "appendici", "domande aperte", "domande",
    "contesto", "premessa", "introduzione", "panoramica", "riepilogo", "sommario", "ambito", "fuori ambito",
    "calendario", "cronoprogramma", "tempistiche", "budget", "costi", "squadra", "team", "parti interessate",
    "responsabili", "requisiti", "vincoli", "limitazioni", "ipotesi", "assunzioni", "dipendenze", "architettura",
    "tecnologia", "tecnologie", "traguardi", "risorse", "decisioni", "comunicazione", "lista di controllo",
    "glossario", "riferimenti", "fonti", "collegamenti", "indice", "contenuti", "metriche", "metriche di successo",
    "indicatori", "strategia di test", "prossimi passi", "stato", "note", "osservazioni", "motivazione",
    "problema", "analisi dello stato attuale", "stato attuale", "situazione attuale", "stato finale desiderato",
    "stato desiderato", "cosa non facciamo", "cosa non faremo", "principi", "registro delle decisioni", "governance",
    "come lavoriamo", "approccio",
    # fr
    "objectifs", "objectif", "non-objectifs", "annexe", "annexes", "appendice", "questions ouvertes", "questions",
    "contexte", "introduction", "vue d'ensemble", "vue d’ensemble", "aperçu", "résumé", "synthèse", "périmètre",
    "portée", "hors périmètre", "calendrier", "échéancier", "délais", "budget", "coûts", "équipe",
    "parties prenantes", "responsables", "exigences", "prérequis", "contraintes", "limites", "limitations",
    "hypothèses", "dépendances", "architecture", "technologie", "technologies", "pile technique", "jalons",
    "ressources", "décisions", "communication", "liste de contrôle", "glossaire", "références", "sources", "liens",
    "sommaire", "table des matières", "métriques", "indicateurs", "indicateurs de succès", "stratégie de test",
    "prochaines étapes", "statut", "état", "livrables", "notes", "remarques", "observations", "motivation",
    "problème", "analyse de l'état actuel", "analyse de l’état actuel", "état actuel", "situation actuelle",
    "état final souhaité", "état cible", "ce que nous ne faisons pas", "ce que nous ne ferons pas", "principes",
    "journal des décisions", "registre des décisions", "gouvernance",
    "comment nous travaillons", "méthode de travail", "approche",
    # pl
    "cele", "cel", "załącznik", "załączniki", "dodatek", "dodatki", "otwarte pytania", "pytania", "tło",
    "kontekst", "wstęp", "wprowadzenie", "przegląd", "podsumowanie", "streszczenie", "zakres", "poza zakresem",
    "harmonogram", "terminy", "budżet", "koszty", "zespół", "interesariusze", "odpowiedzialni", "wymagania",
    "ograniczenia", "założenia", "zależności", "architektura", "technologia", "technologie", "stos technologiczny",
    "kamienie milowe", "zasoby", "decyzje", "komunikacja", "lista kontrolna", "słownik", "słowniczek", "źródła",
    "odnośniki", "linki", "spis treści", "metryki", "wskaźniki", "miary sukcesu", "strategia testów",
    "następne kroki", "status", "notatki", "motywacja", "problem", "analiza stanu obecnego", "stan obecny",
    "stan docelowy", "czego nie robimy", "czego nie zrobimy", "zasady", "dziennik decyzji", "rejestr decyzji",
    "nadzór", "ład projektowy", "jak pracujemy", "podejście",
    # ru
    "цели", "цель", "не цели", "приложение", "приложения", "открытые вопросы", "вопросы", "предыстория",
    "контекст", "краткое содержание", "резюме", "итоги", "границы", "рамки", "объём", "объем", "вне рамок",
    "не входит", "график", "календарь", "сроки", "план-график", "бюджет", "стоимость", "затраты", "команда",
    "участники", "заинтересованные стороны", "ответственные", "требования", "ограничения", "допущения",
    "предположения", "зависимости", "архитектура", "технологии", "стек", "стек технологий", "вехи", "ресурсы",
    "решения", "коммуникация", "чек-лист", "глоссарий", "термины", "ссылки", "источники", "литература",
    "содержание", "оглавление", "метрики", "показатели", "метрики успеха", "показатели успеха",
    "стратегия тестирования", "следующие шаги", "статус", "заметки", "замечания", "мотивация", "проблема",
    "описание", "условия", "анализ текущего состояния", "текущее состояние", "текущая ситуация", "желаемое состояние",
    "целевое состояние", "желаемый результат", "чего мы не делаем", "что мы не делаем", "принципы", "журнал решений",
    "реестр решений", "как мы работаем", "подход", "журнал изменений",
    # uk
    "цілі", "ціль", "мета", "додаток", "додатки", "відкриті питання", "питання", "передумови", "контекст", "вступ",
    "огляд", "підсумок", "межі", "обсяг", "поза межами", "графік", "розклад", "терміни", "строки", "бюджет",
    "вартість", "витрати", "команда", "учасники", "зацікавлені сторони", "відповідальні", "вимоги", "обмеження",
    "припущення", "залежності", "архітектура", "технології", "стек", "стек технологій", "віхи", "ресурси",
    "рішення", "комунікація", "контрольний список", "глосарій", "посилання", "джерела", "зміст", "метрики",
    "показники", "метрики успіху", "стратегія тестування", "наступні кроки", "статус", "нотатки", "зауваження",
    "мотивація", "проблема", "опис", "аналіз поточного стану", "поточний стан", "бажаний стан", "цільовий стан",
    "чого ми не робимо", "що ми не робимо", "принципи", "журнал рішень", "реєстр рішень",
    "як ми працюємо", "підхід", "журнал змін",
    # zh
    "目标", "目標", "非目标", "风险", "風險", "附录", "附錄", "备注", "備註", "说明", "說明", "背景", "概述", "概览", "简介", "引言", "摘要", "总结",
    "范围", "範圍", "不在范围内", "时间表", "时间线", "日程", "进度表", "预算", "預算", "成本", "团队", "團隊", "利益相关者", "干系人", "负责人", "需求",
    "要求", "约束", "限制", "假设", "依赖", "架构", "架構", "技术栈", "技术", "里程碑", "资源", "資源", "决策", "决定", "沟通", "检查清单", "术语表",
    "术语", "参考", "参考资料", "参考文献", "链接", "目录", "目錄", "指标", "成功指标", "测试策略", "后续步骤", "下一步", "状态", "待解决问题", "开放问题",
    "未决问题", "问题", "注意事项", "交付物", "现状分析", "现状", "当前状态", "期望状态", "目标状态", "我们不做什么", "不做的事", "原则", "决策日志", "决策记录",
    "治理", "工作方式", "方法",
    # ja
    "目的", "目標", "ゴール", "リスク", "付録", "備考", "注記", "メモ", "背景", "概要", "はじめに", "要約", "まとめ", "範囲", "スコープ", "対象外",
    "スコープ外", "スケジュール", "日程", "予算", "コスト", "チーム", "関係者", "担当者", "要件", "制約", "制約条件", "前提", "前提条件", "依存関係", "アーキテクチャ",
    "技術スタック", "技術", "マイルストーン", "リソース", "決定事項", "コミュニケーション", "チェックリスト", "用語集", "参考", "参考資料", "リンク", "目次", "指標",
    # ar and he
    "الأهداف", "الهدف", "المخاطر", "الخلفية", "مقدمة", "المقدمة", "ملاحظات", "ملاحظة", "النطاق", "خارج النطاق", "الميزانية",
    "الجدول الزمني", "الفريق", "المتطلبات", "الافتراضات", "ملحق", "ملخص", "أسئلة مفتوحة", "المراجع", "نظرة عامة",
    "מטרות", "מטרה", "סיכונים", "רקע", "הקדמה", "מבוא", "הערות", "הערה", "היקף", "מחוץ להיקף", "תקציב", "לוח זמנים", "צוות",
    "דרישות", "הנחות", "נספח", "סיכום", "שאלות פתוחות", "מקורות", "סקירה",
    "成功指標", "テスト戦略", "次のステップ", "ステータス", "未解決の質問", "未決事項", "質問", "課題", "注意事項", "成果物", "現状分析", "現状", "望ましい状態",
    "あるべき姿", "やらないこと", "行わないこと", "原則", "決定ログ", "決定記録", "ガバナンス", "進め方", "働き方", "アプローチ",
})
#: Headings of what is no part of the work.
NEGATIVE = _folded({
    "non-goals", "non goals", "nongoals", "out of scope", "not in scope", "what we're not doing", "what we’re not doing",
    "what we are not doing", "what we do not do", "what this does not cover", "not included", "excluded", "exclusions",
    "not in this release", "won't do", "won’t do", "not doing", "later", "future work", "nice to have", "deferred", "parked",
    "nicht-ziele", "nicht im umfang", "nicht enthalten", "was wir nicht tun", "was wir nicht machen", "ausgeschlossen",
    "no objetivos", "fuera de alcance", "fuera del alcance", "qué no haremos", "lo que no haremos", "lo que no hacemos",
    "excluido", "não objetivos", "fora do escopo", "fora do âmbito", "o que não faremos", "o que não vamos fazer", "excluído",
    "non obiettivi", "fuori ambito", "cosa non facciamo", "cosa non faremo", "escluso", "non-objectifs", "hors périmètre",
    "ce que nous ne faisons pas", "ce que nous ne ferons pas", "exclu", "poza zakresem", "czego nie robimy",
    "czego nie zrobimy", "nie-cele", "wykluczone", "не цели", "нецели", "не входит", "вне рамок", "чего мы не делаем",
    "что мы не делаем", "исключено", "не цілі", "поза межами", "чого ми не робимо", "що ми не робимо", "не входить",
    "виключено", "非目标", "不在范围内", "我们不做什么", "不做的事", "排除", "対象外", "スコープ外", "やらないこと", "行わないこと", "除外",
})
#: What stands among criteria and is certainly none: it is passed over there, and the evidence names it.
QUIET = _folded({
    "note", "notes", "owner", "owners", "estimate", "estimates", "duration", "references", "links", "примечание",
    "примечания", "примітка", "примітки", "оценка", "оцінка", "ответственный", "відповідальний", "nota", "notas",
    "remarque", "remarques", "hinweis", "hinweise", "aufwand", "uwagi", "referencias", "referências", "riferimenti",
    "références", "verweise",
})
#: The columns of a table that hold the title of a stage; another one may hold a state or a date.
TITLE_HEADERS = _folded({
    "title", "name", "theme", "topic", "what", "название", "имя", "тема", "назва", "título", "nombre", "nome", "titolo",
    "tema", "titre", "nom", "thème", "titel", "bezeichnung", "thema", "nazwa", "tytuł", "temat", "名称", "标题", "名前",
    "タイトル", "الاسم", "اسم", "العنوان", "عنوان", "שם", "כותרת",
})
#: The columns that hold the work itself, where a column behind them counts the stages.
TASK_HEADERS = _folded({
    "task", "tasks", "item", "work", "activity", "deliverable", "feature", "задача", "работа", "завдання", "робота", "tarea",
    "tarefa", "attività", "compito", "tâche", "tache", "activité", "aufgabe", "arbeit", "zadanie", "praca", "任务", "任務", "タスク",
})
#: "All phases" in a column that refers to them.
ALL = _folded({
    "all", "every", "each", "все", "всі", "усі", "todas", "todos", "tutte", "tutti", "toutes", "tous", "alle",
    "wszystkie", "全部", "所有", "すべて", "全て",
})
#: The last row of a table that adds up the others. It is no stage.
TOTALS = _folded({
    "total", "totals", "sum", "subtotal", "grand total", "overall", "in total", "всего", "итого", "итог", "разом",
    "усього", "всього", "підсумок", "suma", "total general", "soma", "totale", "somma", "somme", "au total", "summe",
    "gesamt", "gesamtsumme", "insgesamt", "razem", "łącznie", "ogółem", "totaal", "合计", "总计", "小计", "合計", "総計",
    "計", "σ", "∑",
})
#: Words of a report about a defect.
DEFECT = re.compile(
    r"(?i)(?<!\w)(?:bugs?|crash(?:es|ed)?|defects?|errors?|fail(?:s|ed|ing)?|broken|exception|stack ?trace|regression|"
    r"баг|ошибк\w*|падает|сломал\w*|помилк\w*|error(?:es)?|falla|erros?|errore|erreur|plante|fehler|absturz|stürzt|"
    r"błąd|awaria)(?!\w)|错误|崩溃|エラー|バグ"
)

#: What introduces the steps that reproduce a defect.
_REPRODUCE = (
    r"steps? to (?:reproduce|repeat)", r"reproduction(?: steps)?", r"repro(?: steps)?", r"(?:how )?to reproduce",
    r"reproducing", r"шаги (?:для )?воспроизведения", r"как воспроизвести", r"воспроизведение",
    r"кроки (?:для )?відтворення", r"як відтворити", r"pasos para reproducir", r"cómo reproducir",
    r"passos para reproduzir", r"como reproduzir", r"passi per riprodurre", r"come riprodurre",
    r"étapes (?:pour|de) (?:reproduire|reproduction)", r"comment reproduire", r"schritte zu[mr] repro\w+",
    r"reproduktion(?:sschritte)?", r"kroki (?:do|reprodukcji)(?: odtworzenia| reprodukcji)?", r"jak odtworzyć",
)
REPRODUCE = re.compile(r"(?<!\w)(?i:" + "|".join(_REPRODUCE) + r")(?!\w)|复现步骤|重现步骤|再現手順")
#: A report of a defect says what was expected and what happened instead, each at the start of a line.
EXPECTED = re.compile(
    r"(?im)^\W*(?:expected|ожидаемый|ожидается|очікуваний|esperado|resultado esperado|atteso|risultato atteso|"
    r"résultat attendu|attendu|erwartet|erwartetes|oczekiwany|预期|期待)"
)
ACTUAL = re.compile(
    r"(?im)^\W*(?:actual|observed|фактический|фактически|на самом деле|фактичний|resultado (?:real|actual)|real|"
    r"effettivo|risultato effettivo|résultat (?:réel|obtenu)|obtenu|tatsächlich|tatsächliches|rzeczywisty|实际|実際)"
)

__all__ = [
    "ACTUAL", "ALL", "CJK_LAST", "CJK_NUMBERS", "CJK_WORDS", "CRITERIA_WORDS", "DEFECT", "EXPECTED", "HELD_WORDS", "HOLDING_WORDS", "LAST", "NEGATIVE", "NEUTRAL", "NO_LABEL", "NO_NAMES", "ORDINALS", "ORDINAL_WORDS",
    "PLACEHOLDERS",
    "QUIET", "SECTIONS", "SHARED", "REPRODUCE", "STAGE_WORDS", "STEP_WORDS", "STRONG_NAMES", "TASK_HEADERS", "TITLE_HEADERS", "TOTALS", "WEAK_FAMILIES", "WEAK_NAMES", "WHEN_WORDS", "cjk_number",
]

"""k147: every text the plugin ships for a person or the model is English.

Scanned: the string constants of every claude_code_sessions/**/*.py (AST, so f-string parts too;
docstrings and other bare strings are not texts, comments are not in the AST), desktop/plugin.js
without its comments, and the whole of the manifests, remote_files/ and skills/**/*.md.

A word list, not a language model: it catches German sentences by their everyday words and this
plugin's own vocabulary, not every possible German word. A word that is also English is not listed."""
import ast
import re
from pathlib import Path

import pytest

PACKAGE = Path(__file__).resolve().parents[2] / "claude_code_sessions"

# Matched whatever the case. No English homographs (die, war, not, in, so, also, an, am, man, des, den).
WORDS = """
    ablegen aber alle allein als anfrage antwort antworte antwortet auch auf auftrag aufruf ausgabe auswahl
    bedeutet befehl befehle betriebssystem bei beim bereits beschreibung bestehenden bitte bleiben bleibt
    damit danach dann das dass datei dateien dein deine deinem deinen denn der dich dies diese diesem diesen
    dieser dieses dir doch dort du durch
    ein eine einem einen einer eines eintrag erlaubnis erlaubnisliste erkennen erneut erst es etwas
    fehlen fehlgeschlagen fehlt fehlte felder fertig fragen fragt freigabe
    ganz geben gefunden gelistet genannt genau gerade gesendet gestartet gestoppt gibt
    haben hier
    kennung
    bekannt beendet erlaubt fehler frist gelesen geschickt geschrieben hinweis
    ich ihm ihn ihr ihre ihrem ihren ihrer immer ist
    jede jeden jeder jetzt
    kann kein keine keinem keinen keiner keines
    lassen laufen liegt liste
    mehr mein meine mich mir modell modus muss
    nach nachricht neu neue neuen nicht nichts niemand noch nur nutzer
    ob objekt oder offen offene offenen ohne ordner
    pfad
    rechner
    schon schreiben sein seine seinen seit selbst senden sich sie sind sitzung sitzungen soll sondern sonst
    spur starten steht stoppen
    trotzdem
    um und unbekannt unbekannte uns unten
    verzeichnis verzeichnisdatei vertrauen vertraut vom von vor vorher
    warten weil weiter weitere welche welchem welchen welcher wenn werden werkzeug wieder wird wurde wurden
    zeigt zeile zeit zu zuerst zum zur zurueck zwischen
""".split()
# Only in these spellings: "MIT" is a licence.
CASED = ("mit", "Mit")

GERMAN = re.compile(r"\b(?:%s)\b|\w*[äöüÄÖÜß]\w*" % "|".join(sorted(set(WORDS), key=len, reverse=True)),
                    re.IGNORECASE)
GERMAN_CASED = re.compile(r"\b(?:%s)\b" % "|".join(CASED))

# (file relative to the package, exact text that may stand there, why). Only that text is blanked out, the
# rest of its line is still checked. Every entry has to be in use (test_every_exception_is_still_needed).
EXCEPTIONS: list[tuple[str, str, str]] = []


def german_words(text):
    found = sorted([(m.start(), m.group()) for rx in (GERMAN, GERMAN_CASED) for m in rx.finditer(text)])
    return [word for _, word in found]


def python_texts(source):
    """(first line, the lines of the literal) for every string constant that is not a bare statement."""
    tree = ast.parse(source)
    bare = {id(node.value) for node in ast.walk(tree)
            if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)}
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in bare:
            yield node.lineno, node.value


def python_findings(source):
    """(line, word). The line is looked up in the source, as one literal may span several."""
    lines = source.splitlines()
    spans = {}
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            spans[node.value, node.lineno] = node.end_lineno
    found = []
    for first, value in python_texts(source):
        line = first
        for word in german_words(value):
            last = spans[value, first]
            line = next((n for n in range(line, last + 1) if word in lines[n - 1]), line)
            found.append((line, word))
    return sorted(set(found))


_JS_TOKEN = re.compile(r"""
      (?P<comment>//[^\n]*|/\*.*?\*/)
    | (?P<string>'(?:\\.|[^'\\\n])*'|"(?:\\.|[^"\\\n])*"|`(?:\\.|[^`\\])*`)
    | (?P<slash>/)
    | (?P<other>[^/'"`]+)
""", re.VERBOSE | re.DOTALL)
_JS_REGEX = re.compile(r"/(?:\\.|\[(?:\\.|[^\]\\\n])*\]|[^/\\\[\n])+/[a-z]*")


def js_without_comments(source):
    """The source with every comment blanked, line numbers kept. Strings and regex literals are stepped
    over, so a `//` or a quote inside them opens nothing. A `/` starts a regex where no value precedes
    it. A backtick string is taken whole, comments inside its `${}` included (checked, not skipped)."""
    out, pos, before = [], 0, ""
    while pos < len(source):
        match = _JS_TOKEN.match(source, pos)
        if match is None:
            raise AssertionError("cannot read the JavaScript at line %d" % (source.count("\n", 0, pos) + 1))
        kind, text = match.lastgroup, match.group()
        if kind == "slash" and re.search(r"(?:^|[(,=:\[!&|?{};+\-*%<>~^]|\breturn|\btypeof)\s*$", before):
            regex = _JS_REGEX.match(source, pos)
            if regex:
                text = regex.group()
        out.append(re.sub(r"[^\n]", " ", text) if kind == "comment" else text)
        if kind != "comment":
            before = (before + text)[-40:]
        pos += len(text)
    return "".join(out)


def text_findings(text):
    return [(n, word) for n, line in enumerate(text.split("\n"), 1) for word in german_words(line)]


def shipped_files():
    files = sorted(PACKAGE.rglob("*.py"))
    files += [PACKAGE / name for name in ("desktop/plugin.js", "dashboard/manifest.json", "plugin.yaml")]
    files += sorted(p for p in (PACKAGE / "remote_files").iterdir() if p.is_file())
    files += sorted((PACKAGE / "skills").rglob("*.md"))
    return [p for p in files if "__pycache__" not in p.parts]


def scan(path):
    name = path.relative_to(PACKAGE).as_posix()
    source = path.read_text(encoding="utf-8")
    for file, allowed, _why in EXCEPTIONS:
        if file == name:
            source = source.replace(allowed, " " * len(allowed))
    if path.suffix == ".py":
        return python_findings(source)
    return text_findings(js_without_comments(source) if path.suffix == ".js" else source)


@pytest.mark.parametrize("path", shipped_files(), ids=lambda p: p.relative_to(PACKAGE).as_posix())
def test_no_german_in_a_shipped_text(path):
    findings = scan(path)
    if findings:
        lines = {}
        for line, word in findings:
            lines.setdefault(line, []).append(word)
        pytest.fail("German text:\n" + "\n".join(
            "claude_code_sessions/%s:%d: %s" % (path.relative_to(PACKAGE).as_posix(), line, ", ".join(words))
            for line, words in sorted(lines.items())), pytrace=False)


def test_every_exception_is_still_needed():
    for file, allowed, why in EXCEPTIONS:
        assert why and german_words(allowed), (file, allowed)
        assert allowed in (PACKAGE / file).read_text(encoding="utf-8"), "unused exception: %r in %s" % (allowed, file)


def test_the_scan_covers_what_is_shipped():
    names = {p.relative_to(PACKAGE).as_posix() for p in shipped_files()}
    assert {"tools.py", "judge.py", "dashboard/plugin_api.py", "desktop/plugin.js", "plugin.yaml",
            "dashboard/manifest.json", "remote_files/permission-hook.sh",
            "skills/claude-code-sessions/SKILL.md",
            "skills/claude-code-sessions/references/windows-host.md"} <= names


# --- the detector can fail, and does not fail on English -----------------------------------------


@pytest.mark.parametrize("sentence", [
    "keine offene Abfrage", "Eintrag muss ein Objekt sein", "entries fehlt", "Sitzung auf dem Rechner",
    "Befehl nicht erlaubt", "Der Ordner ist unbekannt", "Erst mit confirm: true.", "Kein Eintrag geschrieben.",
    "und auf Antwort warten", "Gesendet mit Boten", "Ergänzt", "Nichts gesendet.",
])
def test_the_detector_catches_german(sentence):
    assert german_words(sentence), sentence


@pytest.mark.parametrize("sentence", [
    "The session was not started; die and war are words here, so is also a man in an hour.",
    "MIT license. Send only with basis user_said and the user's own words.",
    "Start a session on the host in the folder, mode auto, model haiku.",
    "No open request. The entry must be an object; 'entries' is missing.",
    "Ask first without confirm, then call again with confirm: true.",
    "des_key und_x aufX /srv/dev/alpha",
])
def test_the_detector_leaves_english_alone(sentence):
    assert german_words(sentence) == [], sentence


def test_python_scan_reads_strings_and_f_strings_but_no_docstrings_or_comments():
    source = ('"""Der Ordner."""\n'
              "def f(x):\n"
              '    """nicht"""\n'
              "    # und auf\n"
              '    a = ("The folder "\n'
              '         "fehlt")\n'
              '    return f"{x} ist unbekannt", a\n')
    assert python_findings(source) == [(6, "fehlt"), (7, "ist"), (7, "unbekannt")]


def test_js_scan_skips_comments_only():
    source = ("// Der Ordner\n"
              "/* nicht\n und */\n"
              "const a = 'http://x/ fehlt' // auf\n"
              "const r = s.replace(/^it's '[^']*' \\/\\/ x/, '') /* kein */\n"
              "const t = `${a} // Sitzung`\n"
              "const q = total / 2 // Rechner\n")
    assert text_findings(js_without_comments(source)) == [(4, "fehlt"), (6, "Sitzung")]

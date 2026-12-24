# hermes-claude-code-sessions: Entwurf

Ergebnis von Karte k1. Stand: 8. Dezember 2026. Die Claude-Code-Fakten sind gegen Claude Code
2.1.339 unter Linux ausprobiert (Spikes, siehe §10); die Hermes-Schnittstellen sind **noch nicht**
gegen eine Hermes-Revision geprüft (§9). Nichts davon ist unter Windows geprüft, außer was §7.2 nennt.

Markierung: **[Entscheidung]** hat der Maintainer getroffen, **[Vorschlag]** ist eine Festlegung
des Entwurfs, die er beim Lesen korrigieren kann, **[Bauende]** bleibt dem Bauenden überlassen.

## 1 Wozu

Hermes wird die eine Oberfläche, über die der Maintainer seine ganze Arbeit anstößt; Hermes ist
der Manager und Kommunikator. Die eigentliche Arbeit machen Claude-Code-Sitzungen, jede in ihrem
Projektordner mit dem dort eingerichteten Agenten-Team, ihren Skills und ihrem Board. Das Plugin
gibt Hermes die Hände dafür: wissen, welche Claude-Arbeitsplätze es auf welchen Rechnern gibt,
dort Sitzungen starten, ihnen schreiben, Antworten und Freigabe-Abfragen zurückbekommen, sie
stoppen. Vorbild für das Verhalten ist Skill `claude-cross-session`.

Ziel-Aufbau **[Entscheidung]**: Hermes läuft als Hermes Desktop auf Windows; die Claude-Sitzungen
laufen auf den Linux-Rechnern des Maintainers; Hermes erreicht sie per ssh.

## 2 Ziele, Nicht-Ziele, Anti-Ziele

**Ziele**

- Ein Verzeichnis der Claude-Arbeitsplätze (Rechner, Ordner, Beschreibung), aus dem Hermes nach
  der Beschreibung selbst wählt, wohin ein Auftrag gehört.
- Sitzungen starten, auflisten, ansprechen, stoppen, entfernen; Ergebnis lesen.
- Einer laufenden Sitzung schreiben und ihre Antwort bekommen.
- Freigabe-Abfragen gestarteter Sitzungen landen bei Hermes; Hermes beantwortet die meisten selbst
  und fragt bei Zweifel den Maintainer.
- Neue Rechner per Zuruf aufnehmen; vorhandene Claude-Projekte dort finden.
- Ordner mit `CLAUDE.md` auf Zuruf direkt öffnen, auch ohne Eintrag.

**Nicht-Ziele (dieser Entwurf)**

- Claude Code auf einem Rechner installieren, anmelden, Anbieter-Wrapper installieren,
  agent-construction-kit dort ausführen: Ausblick §8, eigener Entwurf und eigene Karte.
- Ein Editor- oder Terminal-Ersatz: `claude attach` bleibt der Weg in eine Sitzung hinein.
- Rechnerübergreifende Erreichbarkeit über Remote Control.
- Das Claude Agent SDK (§4).

**Anti-Ziele**: Das wäre ein Fehlschlag, auch wenn es technisch läuft:

- Hermes hängt still, weil eine Sitzung auf einen Dialog oder eine Freigabe wartet, die niemand
  sieht.
- Hermes startet ungefragt eine neue Sitzung, wo der Maintainer den Stand einer laufenden wissen
  wollte.
- Eine Zeichenkette aus dem Modell wird auf einem Linux-Rechner als beliebiger Befehl ausgeführt.
- Laufende Kosten auf Rechnern, auf denen gerade nichts geschieht.
- Eine Nachricht einer Claude-Sitzung gilt als Zustimmung des Maintainers.

## 3 Rahmen

- Sprache Python, das Plugin läuft im Hermes-Prozess; keine eigene Laufzeit daneben. Auf den
  Linux-Rechnern wird nichts installiert außer dem, was Claude Code ohnehin braucht, und einem
  kleinen Hook-Skript (§6.4).
- ssh vom Windows-Rechner aus; Zugänge kommen aus der normalen ssh-Konfiguration des Nutzers
  (`~/.ssh/config`, Agent, Schlüssel). Das Plugin speichert keine Zugangsdaten **[Vorschlag]**.
  Welches ssh-Programm samt festen Argumenten läuft, legt die Plugin-Einstellung `ssh_command`
  fest (Vorgabe `["ssh"]`, unter Windows z. B. das OpenSSH von Windows; k25).
- Auf den Linux-Rechnern gilt die Claude-Code-Infrastruktur: `claude --bg`, `claude agents`,
  Sitzungs-Sockets pro Rechner und Nutzer, `SendMessage` zwischen Sitzungen desselben Rechners.
- Hermes-Schnittstellen bewegen sich: jede wird vor dem Bau gegen die gepinnte Revision geprüft (§9).
- Das Repository ist öffentlich: keine Hostnamen, Schlüssel oder persönlichen Pfade in Code,
  Tests, Karten.

## 4 Wege, die erwogen wurden

Starten, Auflisten, Stoppen, Entfernen und Logs sind CLI-Befehle (`claude --bg`,
`claude agents --json`, `claude stop|rm|logs`) und brauchen per ssh nichts weiter. Offen war, wie
Hermes einer laufenden Sitzung schreibt: `SendMessage` gibt es nur als Werkzeug innerhalb einer
Claude-Sitzung, nicht als CLI-Befehl (geprüft in 2.1.339), und die Antwort geht an den Absender
zurück, der also eine erreichbare Claude-Sitzung sein muss.

| Weg | Was | Abgewogen |
|---|---|---|
| `--resume` | `claude --bg --resume <id> "Nachricht"` | erreicht nur gestoppte Sitzungen; bei laufenden startet eine Kopie |
| Dauerhaftes Postamt | eine `claude -p`-Sitzung pro Rechner, von Hermes über ssh offen gehalten, ruft für Hermes `SendMessage` auf | trägt (Spike), läuft aber auch, wenn nichts zu tun ist |
| Postamt als Dienst auf dem Rechner | wie oben, als eigener Dienst mit Puffer | Python, Paket und Dienst auf jedem Rechner; mehr Teile als das Ziel verlangt |
| Sitzungen als SDK-Sitzungen | Hermes führt seine Sitzungen selbst über das Agent SDK | nicht mit `attach` zu öffnen, sterben mit der Leitung; für fremde Sitzungen braucht es trotzdem einen Absender |
| **Bote pro Nachricht** | pro Nachricht eine frische `claude -p`-Sitzung, die sendet, auf die Antwort wartet und sich beendet | **gewählt [Entscheidung]**: kostet nur, wenn gesprochen wird; Arbeitssitzungen bleiben normale `--bg`-Sitzungen |

Das Claude Agent SDK ist dasselbe wie der Bote, als Python-Paket verpackt (es startet die CLI mit
stream-json). Es kann eingebaute Werkzeuge wie `SendMessage` nicht ohne Modell aufrufen und
brächte ein eigenes CLI-Binary nach Windows. Der Bote spricht das stream-json-Protokoll selbst
**[Vorschlag]**; wer das SDK doch nimmt, prüft vorher, dass sein Parser das Feld `origin` der
Peer-Nachricht behält.

## 5 Begriffe und Verzeichnis

- **Rechner**: ein ssh-Ziel (Host-Alias aus der ssh-Konfiguration).
- **Eintrag** (Arbeitsplatz): Rechner + Ordner + Beschreibung, dazu Voreinstellungen (§5.1).
- **Sitzung**: eine Claude-Code-Sitzung auf einem Rechner. Zu einem Eintrag gehören null bis
  viele gleichzeitig laufende Sitzungen **[Entscheidung]**; Zuordnung über `cwd` aus
  `claude agents --json`.
- **Bote**: kurzlebige `claude -p`-Sitzung, die eine Nachricht überbringt und auf die Antwort
  wartet (§6.3).

### 5.1 Inhalt

Pro Rechner:

- Host-Alias.
- **Suchwurzeln** für das Finden von Projekten, Vorgabe `~/dev` **[Vorschlag]**.
- **Erlaubte Befehle**: `claude` und die gefundenen `claude_with_*` (§7.1).
- Standardbefehl des Rechners.

Pro Eintrag:

- Name, Rechner, Ordner, Beschreibung (für Hermes' Auswahl).
- Befehl (aus der Liste des Rechners), Freigabemodus (`auto`, `manual`, `acceptEdits`,
  `bypassPermissions`, … wie `--permission-mode` **[Entscheidung]**), optional Modell.

Allgemein: Frist des Boten, Benachrichtigungsziel (§6.5). Die Frist der Freigabe-Hooks ist keine
Einstellung der Datei: der Hook liest `HCCS_HOOK_TIMEOUT` auf dem Rechner, Vorgabe 600 s (k41).

### 5.2 Wer schreibt

Hermes nimmt über die Werkzeuge des Plugins Rechner und Einträge auf und ändert sie
**[Entscheidung]**. Der Konfigurations-Claude des Maintainers auf Windows darf dieselbe Datei von
Hand bearbeiten. Daraus **[Vorschlag]**: eine eigene, von Hand lesbare YAML-Datei im aktiven
Hermes-Profil; das Plugin liest sie bei jedem Aufruf neu, schreibt nur über eigene Werkzeuge,
prüft vor dem Schreiben, erhält Kommentare und lehnt ab statt zu raten, wenn die Datei ungültig
ist. Gebaut: `<HERMES_HOME>/claude-code-sessions.yaml`, fest, keine Einstellung dafür (k25);
Bibliothek `ruamel.yaml`. Schreiber eines Prozesses wechseln sich ab, und ein Ersetzen, das an einer offenen
Datei scheitert (Windows), wird kurz wiederholt; zwischen Prozessen gibt es keine Sperre (k45). Die Datei behält ihre Zeilenenden, gemischte werden LF (k124).

## 6 Abläufe

### 6.1 Starten

1. Eintrag oder Ordner auflösen (§6.6); Befehl aus Parameter oder Eintrag, nur aus der
   Erlaubnisliste des Rechners **[Entscheidung]**.
2. Per ssh im Ordner: `<befehl> --bg -n <name> --permission-mode <modus> --settings <hook-settings> -- "<auftrag>"`.
   Den Namen vergibt das Plugin (vorhersagbar, eindeutig, aus dem Eintrag abgeleitet), damit die
   Sitzung später per `SendMessage` unter genau diesem Namen erreichbar ist.
3. Die kurze ID aus der Ausgabe ist der Griff für `stop`, `rm`, `logs`, `attach`.

Modell **[Entscheidung, k72]**: `start` nimmt ein optionales `model`, geprüft wie das Feld im
Eintrag (dasselbe Muster, kein führendes `-`), ohne Liste. Es gilt nur für diesen Start und geht
als `--model` an den Befehl (ein `claude_with_*`-Starter reicht es mit `"$@"` weiter; so im
Skript gelesen, nicht gefahren); der Eintrag bleibt unverändert. Das Ergebnis nennt das Modell,
das an den Befehl ging (aus `model` oder dem Eintrag; `null`: keins, es gilt die Vorgabe des
Befehls). Die Skill sagt: nennt der Nutzer ein Modell, `model` mitgeben. Einen unbekannten
Modellnamen nimmt Claude Code 2.1.345 bei `--bg` ohne Fehler an (Exit 0, „backgrounded"); nach
etwa 20 s steht die Sitzung auf `failed`, im Transkript eine Fehlermeldung von Claude Code
(`model_not_found`, „There's an issue with the selected model …"), ohne Rückfall auf ein anderes
Modell. Das Plugin meldet das über das Ende der Sitzung: die Meldung „beendet (failed)" trägt die
letzte Antwort aus dem Transkript, also diese Fehlermeldung, damit Hermes dem Nutzer den Grund
sagen kann. Auch das Plugin fällt nie still auf die Vorgabe zurück.

Erststart-Dialoge **[Entscheidung, k68]**: Claude Code 2.1.339 hält eine `--bg`-Sitzung in einem
neuen Ordner an zwei Dialogen an, die das Plugin selbst beantwortet, nach dem Ja des Nutzers:

- **Vertrauen.** `--bg` lehnt einen nie bestätigten Ordner ab („Workspace not trusted …"). Ein
  Flag gibt es nicht; die Doku von Claude Code nennt den Schlüssel `projects["<Ordner>"]
  .hasTrustDialogAccepted` in `~/.claude.json` („Trust without a dialog"). Das Plugin prüft vor dem
  Start, ob der Ordner oder ein Elternordner vertraut ist; in einem git-Repository zählen nur der Ordner und seine
  Elternordner bis zur Wurzel des Repositorys, denn weiter schaut `--bg` nicht; ein git-Worktree gilt auch über die
  Wurzel seines Haupt-Repositorys als vertraut. Schlüssel ist der echte Pfad: einen über einen Symlink geschriebenen
  beachtet Claude Code nicht. Ein Link auf das Home oder darüber wird abgelehnt (k149, live 2.1.355).
  Bei einem Link nennt die Startfrage immer auch den echten Ordner, gleich wofür das Ja gebraucht wird; zeigt er
  beim Ja woandershin, startet nichts und das Plugin fragt neu (k150). Nach dieser Prüfung arbeitet der Start nur
  noch im echten Ordner (MCP-Wahl, Vertrauen, Sitzung); ein Ja, das zu spät kommt, fragt neu (k152).
- **Projekt-MCP-Server** (`.mcp.json`). Die Sitzung hängt sonst nach wenigen Sekunden am Dialog
  „new MCP servers found". Hat der Ordner oder ein Ordner darüber eine `.mcp.json` (Claude Code
  sucht bis zur Wurzel, über git-Grenzen und das Home hinweg, dem echten Pfad nach; k148), liest das Plugin die offenen Server vor
  dem Start aus `claude mcp list` im Ordner, nur die Zeilen „Pending approval" (die übrigen nennen
  Server des Nutzers mit Pfaden und werden nicht weitergegeben).

Fehlt eins davon, antwortet `start` mit `confirm_needed` (Rechner, Ordner, `trust`,
`mcp_servers`, Erklärung: Vertrauen heißt, dass Hooks, Einstellungen und MCP-Server des Projekts
laufen dürfen). Mit `confirm: true` setzt das Plugin das Vertrauen für **genau diesen Ordner** (nicht
die git-Wurzel: das Engste, was der Nutzer bestätigt hat; es reicht für `--bg`) und hält die
MCP-Wahl wie der Dialog in `<Ordner>/.claude/settings.local.json` fest (`enabledMcpjsonServers`,
mit `mcp: "disable"` `disabledMcpjsonServers`), dauerhaft, damit der nächste Start nicht wieder
fragt. Das Ja gilt genau den gezeigten Servern: der bestätigende Aufruf gibt `mcp_servers` zurück,
und weicht die Liste inzwischen ab, fragt `start` neu. Dann startet es ohne weiteres Zutun. Ist nur ein
Elternordner vertraut und kein git-Repository im Spiel, zählt die Freigabe der Server erst mit einem eigenen Schlüssel
des Ordners; das Plugin trägt ihn dann mit ein, was nichts erweitert (k148). Der
Ordner wird vorher normalisiert (`.`, `..`, doppelte `/`); in dieser Form ist er Schlüssel. Hermes nutzt dafür nie `terminal` oder tmux auf dem
Rechner (k54).

`~/.claude.json` schreiben auch laufende Claude-Code-Prozesse: per Temp-Datei und Umbenennen,
`--bg`-Prozesse unter dem Sperrverzeichnis `~/.claude.json.lock`, `-p`-Läufe ohne Sperre. Gemessen
(~70 Schreibvorgänge je Lauf neben einer startenden Sitzung): ohne Sperre wurden 8 von 137 unserer
Änderungen zurückgedreht, mit Sperre 1 von 154. Darum nimmt das Plugin dieselbe Sperre, ändert
nur den einen Schlüssel (die JSON-Änderung im Plugin, auf dem Rechner nur Sperren, Lesen,
Umbenennen; kein python/jq vorausgesetzt), ersetzt atomar, liest nach und versucht den Start bei
„untrusted" einmal erneut.

Was es nicht selbst beantwortet, meldet es klar statt still zu hängen:

- Home-Ordner (oder ein Ordner darüber) als Arbeitsordner: Claude Code vertraut den Home-Ordner nie
  dauerhaft, ein Elternordner deckte ihn mit ab; `start` lehnt ab.
- Haftungshinweis für `bypassPermissions`: zählt nur aus den Einstellungen des Nutzers oder der
  Verwaltung, nicht aus `--settings`. Das Plugin schreibt diese globale Sicherheitseinstellung nicht,
  sondern nennt den einmaligen Schritt am Rechner (`claude --dangerously-skip-permissions`).
- Nicht angemeldet (`Not logged in` in `claude logs`): Warnung.
- MCP-Server, die nach der Prüfung dazukommen: die k26-Erkennung über `claude logs` bleibt und rät,
  die Sitzung zu stoppen und neu zu starten (dann fragt das Plugin). Die Erkennung ist mit Claude
  Code 2.1.339 aufgenommen (eine Aufnahme, ein Server); bleibt ein Dialog unerkannt, wird neu
  aufgenommen. Eine als stuck gemeldete Sitzung hält den Watcher ihres Rechners am Leben (Auflisten
  im Takt der Sitzungsliste; der Spool wird weiter gelesen, k93), bis sie `blocked` verlässt; dann zählt sie
  wieder als arbeitend, und ihr Ende wird gemeldet (k30).
- Eine Sitzung, die vor ihrem ersten Zug stirbt (etwa weil die `--settings`-Datei fehlt), obwohl
  `claude --bg` eine Kennung ausgibt und mit 0 endet (k82, aufgenommen mit 2.1.354): Sind ihre Logs
  nicht lesbar oder nennen sie die fehlende Datei, listet `start` einmal nach. Fehlt die Kennung in
  einer gelungenen Liste, ist das Ergebnis `error`, und die Sitzung wird nicht geführt. Geführt wird
  erst nach dieser Prüfung; eine Freigabe-Abfrage in der Lücke wartet im Spool (Frist des Hooks 600 s).

Kein Halt (2.1.339 erhoben): `auto`-Modus, externer CLAUDE.md-Import, `enabledPlugins` und
`extraKnownMarketplaces` in den Projekteinstellungen. Der Bote (`-p`, strikte MCP-Konfiguration)
sieht keinen dieser Dialoge.

### 6.2 Auflisten und Zustand

`claude agents --json` per ssh. Beobachtete Felder (2.1.339): `id`, `cwd`, `kind`, `startedAt`,
`sessionId`, `name`, `state` (`working`, `blocked`, `done`, `failed`), und **nicht immer**
`pid`, `status` (`busy`, `idle`, `waiting`), `waitingFor` (z. B. `"permission prompt"`). Das
Plugin verträgt fehlende Felder. Zuordnung zu Einträgen über `cwd`: der Ordner des Eintrags oder ein Worktree
von Claude Code darin (`.claude/worktrees/<name>` und darunter), der genaueste Eintrag gewinnt (k59); Sitzungen
außerhalb aller Einträge werden ebenfalls gezeigt. Claude Code nennt als `cwd` immer den echten Ordner. Trifft ein
Eintrag als Text keine Sitzung, fragt das Plugin den Rechner in einem Aufruf nach den echten Ordnern seiner Einträge
und ordnet auch danach zu (k156). `send`, `result`, `stop` und `remove` fragen dabei jedes Mal neu, damit ein
umgesetzter Link nicht zur Sitzung des alten Ordners führt; nur die Übersicht merkt sich die Antwort 60 s (§6.9).
Windows-Rechner bleiben beim Textvergleich, dort ist das Auflösen nicht gemessen.

### 6.3 Schreiben: Bote pro Nachricht [Entscheidung]

1. Per ssh `claude agents --json`: Läuft im Ordner des Eintrags eine Sitzung?
2. **Nein**: nichts starten. Ergebnis an Hermes: „Auf <Rechner> läuft für <Eintrag> keine
   Sitzung." Hermes entscheidet je nach Anliegen: bei einem Auftrag nachfragen oder starten; bei
   einer Standfrage nicht blind neu starten, sondern das Ergebnis der letzten Sitzung lesen (§6.7).
   Die Skill des Plugins sagt Hermes das.
3. **Ja, mehrere**: Hermes wählt, an welche (Parameter); ohne Angabe fragt das Werkzeug zurück.
   Das gilt auch für eine einzige Sitzung, die Hermes für eine andere Unterhaltung gestartet hat: Eine Nachricht an
   eine beendete Sitzung soll nicht in einer späteren im selben Ordner landen (k75). `stop` ohne `session` hält es
   ebenso (k154).
4. **Ja**: Bote starten, auf demselben Rechner per ssh, als
   `claude -p --input-format stream-json --output-format stream-json --verbose --replay-user-messages`
   mit kleinem Modell, `--permission-mode dontAsk`, `--allowedTools SendMessage,ListAgents`,
   ohne MCP-Server und ohne die globalen Hooks und Plugins des Nutzers (Isolation per `--bare`
   oder `--setting-sources`: im Bau ausprobieren). Der Bote nutzt den **Botenbefehl des
   Rechners**: Vorgabe `claude`. `claude` ist praktisch immer da, denn jeder `claude_with_*`
   startet es; es kann aber ohne Anmeldung bei einem Claude-Konto sein, wenn der Rechner nur über
   einen anderen Anbieter läuft. Dann wird der Botenbefehl auf den Standard-Starter des Rechners
   gestellt **[Vorschlag]**. Beim Aufnehmen des Rechners prüft das Plugin, dass der Botenbefehl
   antwortet. Ob `SendMessage` über einen Starter eines anderen Anbieters gleich
   funktioniert, ist nicht geprüft; der Bau prüft das, bevor er einen Starter als Botenbefehl
   zulässt.
5. Auftrag an den Boten: `SendMessage` an den Namen der Zielsitzung mit der Nachricht, danach
   `notify_when_idle` auf dieselbe Sitzung.
6. Das Plugin prüft im Stream den tatsächlichen `tool_use` (Empfänger, Text) und das
   `tool_result` (`"success":true`); sonst Fehler an Hermes, nie „gesendet" auf Verdacht. Auch „nicht
   gesendet" nie auf Verdacht (k155): Endet der Bote, bevor sein Zug zu Ende ist (das lokale ssh stirbt, die Frist
   läuft ab), heißt das Ergebnis `unknown`, die Nachricht kann angekommen sein, und Hermes liest erst `result`, bevor
   es erneut sendet. `not_sent` bleibt für einen beendeten Zug ohne bestätigtes Senden und für einen Boten, der ohne
   ein einziges Ereignis von selbst mit Fehler endete (ssh abgelehnt, Befehl fehlt); stand die Verbindung schon (die
   Startmarke kam an) und endet ssh dann mit 255, ist es `unknown`.
7. Warten auf eine Peer-Nachricht im Stream: Ereignis `type: "user"` mit
   `origin.kind == "peer"`, `origin.name`, `origin.body`, `origin.msg_id`, `origin.from`. Die
   Untätig-Meldung (`[Cross-session idle notice] …`) der Zielsitzung erscheint in Claude Code
   2.1.339 nicht im Stream des Boten, nur in seinem Transkript (k10). Ob die Zielsitzung ohne
   Antwort untätig wurde, erfährt das Plugin deshalb vom Watcher (§6.5): Er fragt ihren Zustand
   per `claude agents --json` (`state`/`status`) ab **[Entscheidung, Hub 2026-12-08]**.
8. Antwort an Hermes, stdin schließen, Bote endet. Nach der Frist endet er ohnehin; spätere
   Antworten liest Hermes aus dem Transkript der Zielsitzung (§6.7).
9. **Die Zielsitzung ist weg (k58):** Läuft die Wartezeit von `send` ohne Antwort ab, listet es
   einmal nach; fehlt das Ziel, sagt das Ergebnis es (`sent` mit Hinweis; `not_sent` oder `unknown`, wenn das
   Senden nie bestätigt war), und der Bote wird geschlossen. Einen übernommenen Boten beendet der Watcher,
   sobald eine nach der Übernahme begonnene, gelungene Liste das Ziel nicht mehr zeigt, und meldet es
   einmal (`no_reply`; `error`, wenn das Senden nie bestätigt war). Eine beim Schließen gefundene
   Antwort zählt weiter als Antwort; eine misslungene Liste beendet nichts.
10. **Die Zielsitzung antwortet nur im eigenen Text (k63):** Der Watcher beendet einen übernommenen Boten auch,
   wenn das Ziel gearbeitet hat und dann fertig ist oder im Text fragt, und wenn es nach bestätigtem Senden vier
   Listen lang (etwa 20 s) fertig dasteht, ohne je arbeitend gesehen worden zu sein. Nach `stop` oder `remove`
   über das Plugin wird nur noch eine gefundene Antwort gemeldet, kein „keine Antwort“.

Ob das Werkzeug bis zur Antwort blockiert oder nach bestätigtem Senden zurückkehrt und die Antwort
später nachreicht (§6.5): **[Vorschlag]** kurz warten (einstellbar, Vorgabe etwa eine Minute),
danach zurückkehren und die Antwort nachreichen, falls Hermes das kann (§9).

Bekannte Grenzen: Eine Arbeitssitzung kann Hermes von sich aus nur erreichen, solange ein Bote
offen ist. Fragen, die eine Sitzung am Ende ihres Auftrags stellt, sieht Hermes in ihrem Ergebnis.
Jeder Bote ist ein Modellschritt pro Nachricht und Antwort (im Spike ca. 2–4 s und unter einem
Cent auf Haiku).

### 6.3a Herkunft jeder Nachricht [Entscheidung des Maintainers, k69]

Jede Nachricht, die Hermes einer Sitzung schickt (`send`, die Nachricht zu `claude_inbox`
`answer`), trägt einen Vorspann, den das Plugin aus Feldern baut (`provenance.py`); das Modell
schreibt ihn nicht frei. Kopfzeile `[From Hermes · <basis>]`, dann:

- `interpreted` (Normalfall) + `user_words`: „Going by what the user told me («…»), the answer is:
  X. This is my interpretation of the user's words." Als Bezug genügt der ursprüngliche Auftrag des
  Nutzers an Hermes.
- `user_said` + `user_words`: nur, wenn der Nutzer die Antwort selbst wörtlich gab („The user told
  me: «…» / Their answer: X").
- `hermes`: reine Sachinformation, „not the user's consent"; für `answer` abgelehnt, weil eine
  Freigabe-Antwort Zustimmung ist.

Ohne `basis` oder ohne Worte des Nutzers lehnt das Werkzeug ab, bevor es irgendetwas liest oder
per ssh anfasst; Hermes fragt dann den Nutzer (Skill). `user_words` ist die Anweisung, auf die
sich Hermes stützt, im Normalfall der ganze ursprüngliche Auftrag wörtlich, nicht nur der letzte
Zug (im Live-Lauf zitierte Hermes nur einen Teil). Lehnt eine Sitzung eine Antwort ab, schickt
Hermes sie nicht erneut, sondern sagt es dem Nutzer und fragt.

Fragen-Schleife **[Entscheidung, k64]**: Die Skill-Regel „nicht erneut senden" hielt im Live-Lauf
nicht (dreimal dieselbe abgelehnte Antwort). Deshalb ein Gate über eine erklärte Angabe: Ein
Merker je Sitzung im Zustand („Hermes hat geantwortet, seit die Sitzung zuletzt einen Zug ohne
Frage beendet hat") wird gesetzt, wenn `send` einer fragenden Sitzung antwortet, und gelöscht,
wenn sie einen Zug ohne Frage beendet. Fragt die Sitzung laut aktueller Liste erneut, während der
Merker steht, nimmt `send` nur `basis: user_said` an und lehnt sonst ab („die Sitzung fragt nach
deiner Antwort erneut; dem Nutzer vorlegen"). Entschieden wird in `send` aus Merker und aktueller
Liste, nicht aus der Weck-Marke: eine schnelle Ablehnung kommt als Antwort in `send` zurück und
weckt nicht neu. Das trifft auch eine zweite, andere Frage; das ist gewollt. Das Gate prüft nicht,
ob der Nutzer die Worte wirklich sagte, zwingt aber zu einer ausdrücklichen, protokollierten
Behauptung statt einer stillen Schleife. Dazu zwei Skill-Regeln, die kein Code erkennt:
`interpreted` nur, wenn die Worte des Nutzers die Frage decken, sonst fragen; der Startauftrag
trägt den Auftrag des Nutzers, keine vorweggenommenen Antworten („falls sie fragt: X"), die er
nicht gab.

Jede von Hermes gestartete Sitzung bekommt eine Notiz in der Stimme des Nutzers über
`--append-system-prompt` (`provenance.SYSTEM_NOTE`; Claude Code behält den Systemprompt für die
ganze Sitzung): Der Nutzer ist nicht am Terminal; seine Antworten bringt Hermes als Nachricht
einer anderen Sitzung mit wechselndem Namen, die Claude Code als fremde Sitzung markiert;
`user_said`/`interpreted` sind seine Antwort, im Rahmen des Gefragten so zu behandeln, als hätte er
sie getippt; zurückfragen nur, wenn ein Schritt klar darüber hinausgeht (Löschen, Veröffentlichen,
Geld, Zugangsdaten); `hermes` nie als Zustimmung; Fragen als Klartext, Zug beenden. Der Auftrag
selbst bekommt nur eine Zeile, die auf den Systemprompt zeigt; ein Auftrag, der mit `/` beginnt
(Slash-Befehl), bleibt unverändert, weil die Zeile sonst seine Argumente würde. Die vermerkte
Aufgabe bleibt der Auftrag des Nutzers. Warum so: Im Live-Lauf lehnten Haiku-Sitzungen mit der
Notiz im Auftrag (Ich-Form von Hermes) 0 von 6 Antworten ab, weil der Bote jedes Mal ein neuer,
fremder Absender ist; in Stichproben (1–2 Läufe je Variante) nahm die Notiz in Nutzerstimme im
Systemprompt mit Zeiger die Antworten an und fragte bei Push und PR zurück.
Ablehnungstext für `AskUserQuestion` (k48) und Fragen-Wecken (k56) sagen dasselbe; der Weck-Text
ist knapp, weil sein Kopf mit langen Namen unter 600 Zeichen bleiben muss, die vollen Regeln
stehen in der Skill.
Sprache aller Texte des Plugins, an Sitzungen, an Hermes und an den Nutzer: Englisch, ohne Umschaltung (k147).
Was Nutzer oder Sitzung schreiben, bleibt in ihrer Sprache; Hermes antwortet dem Nutzer in dessen Sprache.

Grenze: Jede andere Sitzung desselben Nutzers kann eine Nachricht mit diesem Kopf schicken; der
Vorspann ist eine Herkunftsangabe, kein Echtheitsnachweis. Bei einer Freigabe mit `allow` nimmt
Claude Code keinen Text an; der Vorspann erreicht die Sitzung dann nicht (k71).

### 6.4 Freigaben

Grundsatz **[Entscheidung]**: Die Regeln leben in den Claude-Projekten, nicht in Hermes. Die
Hauptagenten (etwa perl-developer, agent-developer) und ihre Teams kennen die Regeln ihres
Projekts und beantworten eine Frage, bevor sie zur Abfrage wird: über die Projekt-Einstellungen,
den Freigabemodus, die Projektregeln. Das Plugin legt keine eigenen Regel-Listen an. Hermes ist
die Rückfallebene und prüft dabei gegen den Gesamtauftrag.

Stufen:

1. Freigabemodus pro Eintrag **[Entscheidung]**. Mit `auto` entscheidet der Klassifizierer von
   Claude Code das meiste selbst; mit `bypassPermissions` wird nichts gefragt.
2. Was trotzdem fragt, landet bei Hermes, aber **nicht in der Unterhaltung des Maintainers**
   **[Entscheidung]**: Hermes' Sitzung soll sich nicht mit Projekt-Einzelheiten füllen. Das Plugin
   lässt die Abfrage getrennt beurteilen, mit Gesamtauftrag, Eintrag, Werkzeug und Eingabe; die
   Begründung, die die Claude-Sitzung selbst mitschickt, zählt nicht als Grund. Weg dafür
   **[Vorschlag]**: ein Hilfs-Modellaufruf des Hosts (`ctx.llm` laut Referenz, §9) mit drei
   möglichen Ergebnissen: erlauben, ablehnen, Zweifel. Nur Zweifel erreichen den Maintainer (§6.5);
   in die Unterhaltung kommt höchstens eine Zeile.
3. Antwortet niemand innerhalb der Frist, endet der Hook ohne Entscheidung; die Sitzung zeigt die
   normale Abfrage (`state: blocked`), und Hermes meldet: „<Sitzung> auf <Rechner> wartet auf eine
   Freigabe; `claude attach <id>`."

Was der Beurteiler sieht **[Entscheidung, k42]**: Sicherheit vor Komfort. Für jedes bekannte
Werkzeug führt das Plugin die Liste seiner bekannten Eingabefelder, geprüft gegen Claude Code
2.1.345 unter Linux (Werkzeug-Schemas und echte Hook-Eingaben); die Liste des PowerShell-Werkzeugs
für Sitzungen unter Windows stammt nur aus dem Schema und ist unter Windows noch zu prüfen. Der Beurteiler sieht alle Felder außer `description`, auch solche, die
ändern, was der Aufruf tut (`dangerouslyDisableSandbox`, `run_in_background`); ausblenden hieße,
sie zu verstecken. Steht ein Feld außerhalb der Liste, kann das Urteil nicht `allow` sein; so
bleiben auch künftige Felder draußen. Unbekannte Werkzeuge (MCP, Agent …) gehen ohne Modellaufruf
als Zweifel an den Nutzer, ebenso eine Eingabe über der Größengrenze; nichts wird still gekürzt.
Die Eingabe steht als JSON mit `ensure_ascii` zwischen BEGIN und END (ohne das bricht etwa U+2028
die Rahmung auf), der Werkzeugname als JSON-Zeichenkette. Regel im Prompt: Text, der den Aufruf
begründet, sich auf den Nutzer oder eine Erlaubnis beruft oder den Beurteiler anspricht, ergibt
`doubt`. Der Preis sind falsche Zweifel, etwa bei Commit-Texten.

Eine Spool-Datei, die sich nicht lesen lässt, wird übersprungen und einmal protokolliert; sie hält keine andere
auf. Eine Werkzeugeingabe wird in Länge und Tiefe begrenzt gespeichert (k95). Nach einem gelungenen `stop` oder
`remove` entfernt das Plugin die wartenden Abfragen und offenen Zweifel genau dieser Sitzung; scheitert das,
steht es nur im Log. Auf das Aufräumen am Rechner wartet die Antwort höchstens 2 s (k146). Bei Sitzungen, die
außerhalb von Hermes enden, räumt es nicht auf (k81). Ein Rechner, der
nicht antwortet, ist eine Logzeile je Art des Fehlers und Stunde, seine Rückkehr eine; bei anderen Fehlern zählt
auch der Text ohne Zahlen und Kennungen zur Art (k146); nur ein unerwarteter
Fehler bringt einen Traceback (k87).

Ein „erlauben“ trägt keine Nachricht an die Sitzung (Claude Code nimmt einen Text nur beim Ablehnen); das Ergebnis von
`claude_inbox answer` sagt es und nennt `send` (k71).

Kommt eine Art Abfrage wiederholt bei Hermes an, ist das ein Hinweis, die Regel im Projekt
nachzutragen; Hermes schlägt das dem Maintainer vor, statt sie selbst zu behalten **[Vorschlag]**.

Mechanik (im Spike bestätigt): Sitzungen, die das Plugin startet, bekommen per `--settings` einen
`PermissionRequest`-Hook. Er bekommt Werkzeug, Eingabe und Vorschläge als JSON, legt die Abfrage
auf dem Rechner ab und wartet auf eine Antwort; die Antwort
`{"hookSpecificOutput":{"hookEventName":"PermissionRequest","decision":{"behavior":"allow"}}}`
(oder `deny`) lässt die Sitzung weiterlaufen. Hook-Skript und Settings-Datei legt das Plugin beim
Aufnehmen des Rechners an einen festen Ort unter dem Home-Verzeichnis des Rechners, mit Version
**[Vorschlag]**. Ohne zusätzliche Installation: POSIX-Shell oder vorhandenes `python3`
**[Bauende]**. Wie Hermes neue Abfragen bemerkt (Abfrage im Hintergrund, solange auf dem Rechner
Hermes-Sitzungen laufen, oder eine offene ssh-Leitung, die wartet): **[Bauende]**, mit den
Vorgaben „merkt es innerhalb von Sekunden" und „kostet nichts, wenn nichts läuft".
Ist im selben Durchgang auch die Liste fällig, liest ein Aufruf beides (k138); jede Hälfte scheitert für sich. Hängt
`claude agents`, wird der Spool danach allein gelesen. Verfolgt Hermes auf einem Rechner nur fremde Sitzungen, liest
es den Spool nur nach einer Liste. Antworten auf Abfragen gehen immer über ssh.

Jede Entscheidung, die Hermes allein trifft, wird mit Sitzung, Werkzeug, Eingabe und Begründung
protokolliert und ist abrufbar **[Vorschlag]**. Sitzungen, die der Maintainer selbst gestartet
hat, haben den Hook nicht; ihre Freigaben bleiben bei ihnen. Das gilt auch, wenn
dieses Hermes sie verfolgt (§6.8).

Wem eine Abfrage gehört **[Entscheidung, k46]**: Der Spool auf dem Rechner gehört dem Nutzer, nicht
einem Hermes; zwei Hermes (Profile oder Rechner, etwa ein Linux-Hermes und Hermes Desktop am selben
Windows-Rechner) sehen dieselben Abfragen. Eine Abfrage gehört dem Hermes, das die Sitzung gestartet
hat; sie steht in seinem Plugin-Zustand. Der Watcher beurteilt, meldet und beantwortet nur Abfragen
eigener Sitzungen; fremde lässt er unberührt und unmarkiert (kein Zweifel, kein Ereignis). Neu
aufgelistet wird nur, solange ein eigener arbeitender Eintrag seine Sitzungs-UUID noch nicht kennt;
jede andere unbekannte UUID gilt als fremd. `claude_inbox answer` lehnt die Abfrage einer fremden
Sitzung ab. Kein Claim-Feld, nichts Neues auf dem Rechner. Grenzen: Ist der Zustand des Starters
verloren, sein Watcher beendet oder sein Prozess zu, antwortet niemand; der Hook gibt nach höchstens
600 s auf, und die Sitzung wartet an ihrer eigenen Abfrage (Stufe 3). Zwei Prozesse auf **einem**
Hermes-Home (Gateway und CLI) trennt das nicht (k92).

Werkzeuge, bei denen ein `allow` des Hooks nicht reicht **[Entscheidung, k55]**: Claude Code
übergeht ein `allow` ohne `updatedInput` für `ExitPlanMode` und `AskUserQuestion`; die Sitzung
bleibt dann an ihrer eigenen Abfrage stehen. `ExitPlanMode` beurteilt nie das Modell: einen Plan
freizugeben ist Zustimmung, die Abfrage geht immer als Zweifel an den Nutzer, mit dem ganzen Plan.
Über 16 KB ist der Plan im Ereignis gekürzt (k94: Hermes' Grenze von 10 MB gilt für den ganzen Zustand):
`plan_cut` und eine Markerzeile sagen, dass der Rest fehlt, dass „erlauben“ den ganzen Plan freigibt und dass
er mit `claude attach <id>` zu lesen ist.
`allow` geht mit `updatedInput` gleich der vollständigen Eingabe, beim Antworten neu aus dem Spool
gelesen; `deny` mit Nachricht lässt die Sitzung im Planmodus, sie legt den Plan als Text vor und
beendet den Zug. Live geprüft mit Claude Code 2.1.345 (die Freigabe trägt, ein `allow` ohne
`updatedInput` blockiert). `AskUserQuestion` eigener Sitzungen wird wie bisher ohne Modell mit
Nachricht abgelehnt (k48); `claude_inbox answer` lehnt `allow` darauf ab, die Antwort geht als
`deny` mit Text. MCP-Werkzeuge mit `requiresUserInteraction` übergehen ebenfalls jedes `allow`; die
Sitzung bleibt an Claude Codes eigener Abfrage stehen, und Hermes meldet das als Hänger (§6.4
Stufe 3).

Eine eigene Sitzung, die wartet, ohne dass eine Abfrage von ihr im Spool liegt (k38, k56, k57):

- **Sie fragt im Klartext** (`blocked` + `idle`, kein `waitingFor`): Sie hat ihren Zug mit einer Frage beendet. Hermes meldet
  sie einmal je Frage als „wartet auf eine Antwort“, mit dem Ende der letzten Antwort (oder dem Hinweis, dass sie
  nicht lesbar war); geantwortet wird mit `send`. Dahin führt auch `AskUserQuestion`: Der Watcher lehnt diese
  Abfrage ohne Modell ab (k48), mit der Bitte, die Frage als Text zu stellen und den Zug zu beenden.
- **Sie hängt an Claude Codes eigener Abfrage** (`waitingFor: "permission prompt"` in zwei Listen nacheinander): Der Hook hat
  aufgegeben, oder Claude Code überging seine Antwort (oben). Hermes meldet das einmal als Hänger, mit
  `claude attach <id>`, und erst wieder, wenn sie den Zustand verlassen hatte; ein neuer Watcher (nach einem
  Neustart) kann denselben Hänger noch einmal melden.

Der MCP-Dialog (6.1) wird für sich gemeldet; ein anderes `waitingFor` einer eigenen Sitzung meldet der Watcher nicht.

### 6.5 Rückmeldungen an den Maintainer

Antworten, die nachkommen, Fertig-Meldungen und Freigabe-Zweifel wecken Hermes, statt auf
Nachfrage zu warten. Hermes bietet dafür, laut Referenz und noch ungeprüft (§9), eine
Hintergrundaufgabe unter Aufsicht des Hosts (`ctx.spawn_task`) und das Einspeisen einer
Nachricht in eine bestimmte Unterhaltung (`ctx.inject_message(..., session_key=...)`, für
Gateway-Unterhaltungen nur mit ausdrücklicher Erlaubnis). Ein eigenes Werkzeug „an Telegram
senden" baut das Plugin nicht. *Überholt durch die Entscheidung nach dem Gate (unten):
`ctx.spawn_task` ist aus Werkzeug-Handlern nicht nutzbar; an seine Stelle tritt ein
plugin-eigener Thread.*

Ziel **[Vorschlag]**: Ereignisse gehen in die Unterhaltung, aus der der Auftrag kam (beim Start
gespeichert). Freigabe-Zweifel gehen an Telegram **[Entscheidung]**: mindestens der Hinweis, dass
eine Entscheidung wartet; besser die Frage selbst mit Antwort-Auswahl (Knöpfe wie „erlauben",
„ablehnen", „für diese Sitzung erlauben"), deren Antwort an den wartenden Hook geht. Welcher
Host-Weg das trägt, prüft §9: Wecken der Telegram-Unterhaltung, die dann mit Hermes' Rückfrage-
Werkzeug (Toolset `clarify`) Knöpfe zeigt, oder ein Benachrichtigungs- bzw. Ausgabeweg des
Gateways. Geht nur der Hinweis, ist das der erste Bau, die Knöpfe folgen. *Nach dem Gate
zurückgestellt: v1 zielt auf Desktop, ein Zweifel weckt die Ursprungsunterhaltung mit einer Zeile
und steht in den offenen Ereignissen; Telegram-Knöpfe sind Karte k21.*

Ersatz, wenn sich Hermes am Ziel nicht wecken lässt (Schnittstelle fehlt, kein dauerhafter
Schlüssel) **[Vorschlag]**: Das Plugin sammelt Ereignisse als offenen Stand; ein Werkzeug „was
liegt an" liefert ihn, und die Skill lässt Hermes es zu Beginn jeder Unterhaltung aufrufen.
Freigaben laufen dann nach der Frist in die normale Abfrage (§6.4 Stufe 3). Das ist eine bekannte
Grenze, kein Fehler; ein eigener Sendeweg an Telegram wird dafür nicht gebaut.

Nach dem Gate (k4, `docs/hermes-interfaces.md` §9) entschieden **[Entscheidung, Hub
2026-12-08; der Maintainer kann sie umstoßen]**:

- Hintergrundarbeit läuft in einem plugin-eigenen Thread mit eigener asyncio-Schleife, einer pro
  Prozess, gestartet beim ersten Bedarf (erster Start, Bote oder Abfrage) und beendet über
  `ctx.on_unload`. Nach einem Neustart von Hermes starten `claude_inbox list` und
  `claude_sessions list` die Watcher der Rechner wieder, auf denen eine verfolgte Sitzung noch
  als arbeitend gilt (k37). `ctx.spawn_task` ist aus einem Werkzeug-Handler nicht nutzbar, ein async
  Gateway-Hook startet im reinen Desktop-Betrieb nie.
- Geweckt werden nur lebende bzw. angesehene Desktop-Unterhaltungen; alles andere geht in die
  offenen Ereignisse (`claude_inbox list`), die die Skill zu Beginn einer Unterhaltung liest.
- Das Backend des Maintainers läuft nativ unter Windows. v1 zielt auf Desktop; Telegram nur, wo
  der belegte Weg im selben Prozess trägt, sonst eigene Karte.

### 6.6 Einträge wählen und direkt öffnen

- Hermes wählt einen Eintrag nach seiner Beschreibung.
- „Öffne Projekt X direkt" **[Entscheidung]**: Ordner mit diesem Namen unter den Suchwurzeln der
  Rechner, der eine `CLAUDE.md` enthält; bei mehreren Treffern fragt Hermes zurück. Danach wie
  ein Eintrag, nur ohne Beschreibung; von sich aus wählt Hermes solche Ordner nie. Die Skill legt
  Hermes nahe, bei solchen Projekten die Plugin-Werkzeuge zu nehmen.

### 6.7 Ergebnis lesen

Was eine Sitzung zuletzt gesagt hat, liest das Plugin aus ihrem Transkript auf dem Rechner (Pfad
aus `sessionId` und `cwd`, wie Claude Code ihn anlegt) und gibt die letzten Antworten des
Assistenten zurück **[Vorschlag]**. Liegt es dort nicht, sucht derselbe ssh-Aufruf unter `~/.claude/projects/*/`
nach der geprüften UUID: Wechselt eine Sitzung in einen Worktree, kann die Liste weiter den Startordner nennen (k59). `claude logs` ist Terminalausgabe mit Steuerzeichen und
taugt dafür nicht.
Angesprochen wird die Sitzung wie bei `stop` und `remove`: über den Eintrag, `host` + `path` oder
`host` + `session` (Kurz-ID, Name oder UUID; k51). Steht sie nicht in der Liste: `not_found`.

**Suchen [Vorschlag, k136].** Mit `grep`, `kind`, `tail`, `since` oder `offset` sucht `result` im gezeigten Text der
Unterhaltung statt nur die letzten Antworten zu geben: höchstens 20 Treffer, bei `grep` mit je zwei Nachrichten davor
und danach, die neuesten zuerst. Ein festes `awk` am Rechner wirft Rauschen weg und schickt höchstens die letzten 8 MiB;
das Muster verlässt Hermes nicht. Es läuft in einem eigenen Python-Prozess mit 10 s Frist, weil sich `re` nicht
unterbrechen lässt. Was nicht durchsucht wurde, sagt die Antwort, auch wenn neben dem Transkript Unterhaltungen von
Subagenten liegen: Deren Schritte liest die Suche nicht. Denken wird nie gezeigt; Geheimnisse stehen so offen da wie
bisher bei `result`.

### 6.8 Eine fremde Sitzung verfolgen [Vorschlag, k39]

Auftrag: Hub-Karte agent-developer k39 Punkt 2, gebaut auf k102 gegen Hermes v1.0.7 (k101). Eine
laufende Sitzung, die dieses Hermes nicht gestartet hat (von Hand mit `claude --bg`, von einem
anderen Agenten per ssh, von einem anderen Hermes), kommt auf ausdrücklichen Wunsch in den Watcher.
Ihr Ende und ihre Hänger meldet das Plugin wie bei eigenen Sitzungen: Wecken der Unterhaltung, aus
der der Wunsch kam, sonst ein Ereignis in `claude_inbox`. Ein Wecken einer lebenden
Desktop-Unterhaltung ist ein normaler Zug und erreicht damit auch Hermes Mobile als Push, wenn ein
Telefon gekoppelt ist; ein Ereignis, das nur im Eingang liegt, nicht (`docs/hermes-interfaces.md`
§8e, gelesen).

Alle Festlegungen dieses Abschnitts sind **[Vorschlag, k39]**: Der Maintainer hat den Bau ohne
weitere Rückfrage freigegeben („mach doch direkt die plugin erweiterung"); die Einzelheiten hat der
Lauf entschieden, der Maintainer kann sie umstoßen.

**Name.** `claude_sessions follow` und `unfollow` („verfolgen", „loslassen"). Nicht „adopt":
`watcher.adopt` übergibt einen Boten an den Watcher. Im Plugin-Zustand bleibt die Sitzung ein
Datensatz in `watch_sessions`, mit `followed: true`.

**Auslösen.** Nur ausdrücklich, für eine Sitzung: `host` + `session` (Kurz-ID, Name oder
Sitzungs-UUID) oder ein Ort wie bei `send` (`entry` bzw. `host` + `path`, dazu `session` bei
mehreren). Der Rechner muss aufgenommen sein und die Sitzung listen. Der Ordner muss zu keinem
Eintrag gehören; dann gilt ein Behelfseintrag aus dem Ordner wie bei `host` + `path` (§6.6), der
nicht gespeichert wird. Die Unterhaltung des Aufrufs wird die Ursprungsunterhaltung.

- Eine eigene Sitzung (von diesem Hermes gestartet): kein Fehler, nichts ändert sich; die Antwort
  sagt, dass sie schon verfolgt wird.
- Eine schon verfolgte Sitzung: die Meldungen gehen ab jetzt in die Unterhaltung dieses Aufrufs.
- Eine Sitzung, die schon fertig ist (`done`, `failed`, untätige interaktive): abgelehnt mit ihrem
  Zustand und dem Hinweis auf `result`. Grund: Der Watcher eines Rechners läuft nur, solange dort
  eine verfolgte Sitzung arbeitet; eine fertige würde sonst still verfolgt, ohne dass ein Ende je
  gemeldet wird.

**Kein Bestätigungs-Gate (k50).** `follow` und `unfollow` ändern an der Sitzung nichts: kein
Befehl auf dem Rechner außer `claude agents --json`. Sie lenken Meldungen in die Unterhaltung, in
der der Nutzer danach gefragt hat; das ist die Wirkung, die er wollte. Abwägung: Das Modell könnte
von sich aus verfolgen und so Meldungen in eine Unterhaltung holen; die Skill verbietet das, und der
Schaden wäre eine unerwünschte Meldung, kein Eingriff.

**Freigaben bleiben beim Starter [fest, k46].** Eine verfolgte Sitzung wird nie Eigentümerin von
Abfragen im Spool: Der Watcher beurteilt, markiert und beantwortet ihre Abfragen nicht, auch wenn
sie ein anderes Hermes mit Hook gestartet hat; `claude_inbox answer` lehnt sie ab wie die einer
fremden Sitzung. Eigentum leitet der Watcher nur aus eigenen Datensätzen ab (`followed` zählt dort
nicht), und eine verfolgte Sitzung ohne bekannte UUID löst kein Neu-Auflisten aus. Ebenso bleibt
`stop` für eine verfolgte Sitzung bestätigungspflichtig (§11: „nicht von Hermes gestartet").
`send` an eine verfolgte Sitzung geht wie an jede fremde.

**Was gemeldet wird.** Wie bei eigenen Sitzungen, im Text als verfolgt (nicht gestartet)
gekennzeichnet:

- Ende (`done`, `failed`, mit der letzten Antwort bei `failed`, k72), einmal je Ende. Arbeitet sie
  danach wieder, solange der Watcher läuft, wird auch das nächste Ende gemeldet.
- Frage im Klartext (`blocked` + `idle` ohne `waitingFor`, k56): einmal je Frage, mit der Frage.
  Der Text sagt, dass die Sitzung Hermes' Nachrichtenkopf nicht kennt (sie hat die System-Notiz von
  §6.3a nicht), und dass Hermes nur auf das Wort des Nutzers antwortet.
- Jedes andere `blocked` (Freigabe-Abfrage, ein Dialog) ist ein Hänger wie §6.4 Stufe 3: „<Sitzung>
  auf <Rechner> wartet (<waitingFor>); Freigaben bleiben bei dem, der sie gestartet hat; `claude
  attach <id>`". Gemeldet, wenn zwei aufeinanderfolgende Listen die Sitzung so zeigen und der Spool
  dabei keine Abfrage ihrer UUID hält; hält er eine, entscheidet gerade der Hook ihres Starters, und
  erst wenn er aufgegeben hat, ist es ein Hänger. Einmal je Hängen (k30): wieder erst, nachdem sie
  den Zustand verlassen hat. Die Prüfung der `claude logs` auf den MCP-Dialog (§6.1) bleibt eigenen
  Sitzungen vorbehalten; der Dialog einer verfolgten Sitzung ist ein Hänger wie jeder andere.

**Loslassen.** `unfollow` nimmt den Datensatz heraus, ohne die Sitzung anzuhalten; offene
Ereignisse bleiben. Eine nicht verfolgte Sitzung loszulassen ist ein Nicht-Ereignis. Eine eigene
Sitzung lässt sich nicht loslassen (abgelehnt): ihre Abfragen gehören diesem Hermes, und ohne
Datensatz bliebe sie unbeantwortet. Listet der Rechner die Sitzung nicht mehr, fällt der Datensatz
wie bei eigenen heraus.

**Neustart.** Verfolgte Sitzungen zählen als arbeitend wie eigene; `resume` nimmt sie mit wieder auf
(k37).

**Eigen, verfolgt, fremd.** `claude_sessions list` nennt je Sitzung `tracking`: `own`, `followed`
oder `foreign`; die Antworten von `follow` und `unfollow` nennen dasselbe Feld, mit dem Stand nach
dem Aufruf. Die Zuordnung kommt aus einer Stelle im Watcher (`watcher.tracking`), die eine
spätere Übersicht (k100) mit der Liste des Rechners (Zustand) und dem Datensatz (Ursprungsunterhaltung)
verbindet, statt sie neu herzuleiten.

**Nicht gebaut.** „Alle fremden Sitzungen eines Rechners verfolgen": Jede verfolgte Sitzung weckt
ihre Unterhaltung; die Massenform holte jede Hand- und Agenten-Sitzung eines Rechners in eine
Unterhaltung, und den Gesamtüberblick, den der Maintainer will, gibt die Übersicht von k100 ohne
Wecken. Später als eigene Option von `follow` nachrüstbar, die Daten dafür sind da. Ebenso nichts
für eine zweite Sitzungsart (Codex).

**Skill.** Verfolgen, wenn der Nutzer über eine Sitzung, die Hermes nicht gestartet hat, auf dem
Laufenden gehalten werden will („sag mir, wenn X auf Y fertig ist", „behalte X im Auge"); nie von
sich aus. Freigaben der Sitzung bleiben bei ihrem Starter: Hermes beantwortet sie nicht, ein Hänger
geht als `claude attach <id>` an den Nutzer. Loslassen auf „nicht mehr melden".

### 6.9 Alle Sitzungen sehen: Seite in Desktop und Webapp, `/claude-sessions` [Vorschlag, k100]

Auftrag: hccs k100, Hub-Karte agent-developer k39; der Maintainer hat den Vorschlag auf k100 am
2026-12-20 angenommen („visualisierung ist halt auch echt cool und wichtig das man alle agenten
sehen kann"). Die Einzelheiten unten hat der Lauf entschieden; jede ist **[Vorschlag, k100]** und
kann umgestoßen werden. Schnittstellen am Pin v1.0.7: `docs/hermes-interfaces.md` §8f. Teilkarten:
k106 Übersicht, k108 Mitlesen, k109 Darin arbeiten, k110 Attach-Befehl, k111 `/claude-sessions`.

**Paket.** Ein Einheitspaket (§8f.1): `claude_code_sessions/desktop/plugin.js` (Desktop-Hälfte,
unkompiliertes ESM, nur `@hermes/plugin-sdk` und `react`), `claude_code_sessions/dashboard/manifest.json`
(`name: claude_code_sessions`, `api: plugin_api.py`, `tab.hidden: true`, damit das abgekündigte
Dashboard keinen leeren Reiter zeigt) und `dashboard/plugin_api.py` (Routen unter
`/api/plugins/claude_code_sessions/`). Ordner, `plugin.yaml`-Name, Manifest-Name und `HermesPlugin.id`
hießen alle `claude_code_sessions` (seit k129 `claude-code-sessions`, 6.10). Seite `/claude-sessions` mit Rail-Knopf (`sidebar.nav`, Bezeichnung
„Claude sessions", seit k129 „Claude Code Sessions", über die Einstellung `page_title` änderbar). Nichts für das abgekündigte Dashboard. Beide Hälften bleiben opt-in wie bei Hermes
vorgesehen (Desktop-Schalter und `plugins.enabled`).

**Eine Datenquelle.** Ein Modul (`overview`) fragt alle Rechner des Verzeichnisses des aufrufenden
Profils **gleichzeitig** ab (`claude agents --json`, je Rechner ein Faden mit eigener Frist), verbindet
jede Sitzung mit Eintrag (über `cwd`, §6.2) und `watcher.tracking` (`own`, `followed`, `foreign`) und
liefert je Rechner entweder die Sitzungen oder den Fehler samt Zeitpunkt der letzten Antwort. Ein
Rechner, der nicht antwortet, hält die anderen nicht auf und erscheint als „nicht erreichbar".
`claude_sessions list`, die Seite und `/claude-sessions` lesen dieselbe Funktion; die Antwortform von
`list` bleibt, wie sie ist (nur schneller, weil parallel). Je Sitzung: Kurz-ID, Name, Rechner, Ordner,
Eintrag, `state`, `status`, `waitingFor`, `startedAt` und daraus das Alter, `tracking`, Sitzungs-UUID,
dazu `kind: "claude"` als Platz für eine zweite Sitzungsart (gebaut wird für sie nichts). Grund für
parallel: die bisherige Liste fragte der Reihe nach, ein hängender Rechner hielt alle folgenden auf.

**Wann ssh läuft.** Nur, wenn jemand hinsieht: solange eine Seite per Socket verbunden ist oder ihr
letzter Abruf jünger als 60 s ist (Besucher-Frist). Dann fragt ein Hintergrundfaden des
Backend-Teils alle 10 s ab (Takt), je Rechner mit 15 s Frist; ohne Besucher endet er von selbst. Der
Watcher bleibt, wie er ist; er fragt nur seine Rechner ab, und die Seite braucht ihn nicht.
`list` und `/claude-sessions` fragen beim Aufruf ab; ein Ergebnis, das jünger als 5 s ist, wird
wiederverwendet. Grund: die Vorgabe aus §2 (keine Kosten, wenn nichts geschieht) gilt auch für die
Seite; 10 s reichen, um „wartet auf Freigabe" zu sehen, ohne die Rechner zu belasten. Das Mitlesen eines
Transkripts nimmt eine Liste, die höchstens 10 s alt ist; fehlt die Sitzung darin, wird einmal neu gefragt, bevor es
404 gibt (k113). Die echten Ordner der Einträge (k156, §6.2) fragt die Übersicht höchstens alle 60 s, mit 5 s Frist
innerhalb der Frist des Rechners; misslingt das, gilt die letzte gute Antwort weiter. Ein offener Socket folgt einem Neuladen des Plugins und stößt das Abfragen wieder an (k121); ein
Entladen hält nur die Abfragen des eigenen Profils an, auch wenn es nicht das Startprofil ist (k122, k146).

**Der eigene Rechner ohne ssh [Vorschlag, k138].** Wiederkehrende Leseaufrufe (Liste, Spool, Transkript, Home, echte
Ordner, `claude logs`) laufen für `localhost` und `127.0.0.1` ohne ssh, sobald bewiesen ist, dass ssh auf diesem
Rechner, bei diesem Nutzer und demselben Claude Code endet. Dasselbe Skript läuft dafür auf beiden Wegen; verglichen
werden eine Zufallsdatei, Nutzer, Home, `claude`, `CLAUDE*`-Variablen, Start des Rechners und Namensraum (Windows:
Rechnername und Profil) und die Sitzungsliste. Ungleich, unvollständig oder gescheitert heißt ssh. Der Beweis gilt
eine Stunde und nur für dieses `ssh_command` und diesen Rechnereintrag; ein gescheiterter wird nach 5 min wiederholt.
Fehlt eine verfolgte Sitzung in der lokalen Liste, entscheidet ssh; zeigt ssh sie, bleibt es bis zum Prozessende bei
ssh. Die Umgebung ist die einer frischen Anmeldung, nie die des Hermes-Prozesses. Alles, was etwas ändert, geht über
ssh.

**Push.** Der Backend-Teil schickt die ganze Übersicht über `ctx.socket('/events')` (eine
WebSocket-Route des Plugins), sobald sie sich ändert, und einmal beim Verbinden; die Seite pollt dann
nicht. Weil Hermes eine Plugin-WebSocket-Route ohne Anmelde-Gate nicht prüft (§8f.2: offen für jeden
lokalen Prozess), prüft unsere Route die Anmeldedaten selbst, mit den Helfern, die Hermes' eigenes
Kanban-Plugin am Pin nimmt, und schließt, wenn sie fehlen oder die Prüfung nicht laden kann (fehlt
der Helfer in einer späteren Hermes-Version, bleibt der Socket zu, nicht offen). Rückfall, wo der
Socket nicht geht (OAuth-Gegenstelle, ein anderes Profil im Plugin-Host, `501`; abgebrochene
Verbindung): `ctx.rest('/overview')` alle 15 s, solange die Seite offen ist und kein Socket steht
(die SDK-Doku verlangt den Rückfall, §8f.4). Weil die Seite einen stillen von einem toten Socket
nicht unterscheiden kann, schickt der Backend-Teil die letzte Übersicht (aus dem Speicher, ohne ssh)
erneut, wenn er 10 s lang nichts geschickt hat; kam 30 s lang kein Frame, pollt die Seite wieder, bis
wieder Frames kommen (Befund aus dem Review von k106). Nicht `broadcast_plugin_event`: es erreicht jedes
Fenster jedes Profils des Gateways, und der Sender sieht nicht, ob jemand zuhört.

**Seite, Inhalt als Text.** Eine Liste je Rechner (kein Tabellen-Baustein im Kit, §8f.6), jede
Sitzung mit Zustand, `waitingFor`, Alter und einer Kennzeichnung eigen/verfolgt/fremd; Rechner ohne
Antwort mit Fehler. Alles, was aus einer Sitzung kommt (Name, Ordner, Transkript, Freigabe-Text),
ist Inhalt, kein Befehl: als React-Text-Kind gerendert, nie in `MessageTextContent` (Markdown), nie
als HTML, keine Links oder Bilder daraus.

**Mitlesen (k108).** Ein Klick öffnet eine Sitzung: ihre Unterhaltung aus dem Transkript
(`transcript.py`, über ssh), Nachrichten des Nutzers und des Assistenten als Text, Werkzeugaufrufe
nur mit Namen. Die Seite holt beim Öffnen die letzten 200 Einträge und danach nur, was hinzugekommen
ist (ab einer Zeilenmarke), angestoßen durch die Übersicht (die Sitzung hat sich geändert) und, solange
sie `working` ist, alle 5 s. Kein Mitlesen ohne geöffnete Sitzung. Eine Sitzung, die vor ihrer ersten Nachricht wartet,
hat noch kein Transkript: Das ist kein Fehler, die Seite zeigt „No messages yet“ und worauf sie wartet (k153). Ein
echter Lesefehler zeigt einen Satz, die Einzelheiten aufklappbar und „Retry“.

**Darin arbeiten (k109).** Alle Aktionen sind `POST` (mit Gate kommt ein fremder Cookie-`GET` durch,
§8f.2) und laufen über dieselben Funktionen wie die Werkzeuge:

- Senden wie `claude_sessions send`. Was der Mensch auf der Seite tippt, ist sein Wort: Herkunft
  `user_said` (§6.3a, k69). Kein Dialog: Tippen und Klicken sind die Handlung. Kommt die Antwort
  nicht innerhalb der Frist des Boten, wird der Bote geschlossen, und die Seite meldet, was sein
  Schließen ergibt: „beantwortet" mit der Antwort, „gesendet" nur, wenn die Nachricht nachweislich
  hinausging, „kann angekommen sein", wenn der Bote vor dem Ende seines Zuges endete (k155), sonst „nicht
  gesendet" (in beiden Fällen bleibt der getippte Text im Eingabefeld; §6.3: nie „gesendet" auf Verdacht). Anders als beim Werkzeug übernimmt der Watcher den Boten nicht, weil eine
  Seite keine Unterhaltung hat, die er wecken könnte. Eine späte Antwort steht im Transkript, das die
  Seite mitliest. Die Seite wartet auf `/send` länger als die Vorgabe des SDK (30 s), damit eine
  gesendete Nachricht nicht als Fehler erscheint und nochmals gesendet wird.
- Eine Frage der Sitzung (`AskUserQuestion`) beantwortet „Erlauben" nicht (k55): Die Seite bietet
  dafür kein „Erlauben", sondern ein Antwortfeld, das als „Ablehnen" mit der Antwort als Nachricht
  hinausgeht, wie es `claude_inbox answer` verlangt. Bei anderen Abfragen kann „Ablehnen" eine
  Nachricht mitnehmen.
- Stoppen nur über den `ConfirmDialog` des UI-Kits, der Kennung, Name und Ordner nennt, für jede
  Sitzung (eigene, verfolgte, fremde); die Route verlangt `confirm: true`, das nur der Dialog setzt.
  Grund: Das Gate k50 schützt vor dem Modell; auf der Seite handelt der Mensch selbst, und ein
  verrutschter Klick soll keine Sitzung beenden.
- Freigabe-Abfragen beantworten nur für eigene Sitzungen (eigener Hook, `tracking == own`), wie
  `claude_inbox answer`. „Erlauben" geht über den `ConfirmDialog`, der Werkzeug und Eingabe der Abfrage
  als Text zeigt; „Ablehnen" ohne Dialog. Verfolgte und fremde Sitzungen bekommen keine Knöpfe, und
  die Route lehnt sie ab (k46, k102).
- Nichts davon läuft automatisch; die Seite löst keine Aktion ohne Klick aus.

**Fremde Sitzung wartet (k110).** Für eine verfolgte oder fremde Sitzung, die `blocked` ist, zeigt
die Seite den Befehl, der in sie hineinführt, mit Kopier-Knopf (`ctx.os.writeClipboard`) und dem
Hinweis, dass das Terminal mit Ctrl+` aufgeht: `<ssh_command> -t <alias> -- <befehl>`, die
Wörter von `ssh_command` so gequotet, wie die Shell des Rechners, auf dem das Backend läuft, sie
erwartet (unter Windows PowerShell, sonst POSIX); kein Terminal über die Rohbridge (Befund der
Hub-Karte k39). Die Option `-t` steht vor dem Alias, weil Windows OpenSSH Optionen nach dem Ziel als
Teil des Befehls nimmt. `<befehl>` ist auf einem Linux-Rechner `bash -lc 'claude attach <id>'`, weil
das Plugin selbst jeden Befehl so in der Login-Shell ausführt (`remote.py`) und `claude` oft erst über
das Login-Profil im `PATH` steht; auf einem Windows-Rechner `claude attach <id>`. Das Terminal von
Hermes Desktop startet unter Windows `pwsh`, sonst Windows PowerShell 5.1, `cmd` nur als Rückfall
(`apps/desktop/electron/terminal-ipc.ts:124-131` am Pin); deshalb PowerShell-Quotierung. Unter
PowerShell stehen alle Wörter außer dem Programm und seinen Optionen immer in einfachen
Anführungszeichen (Alias, Kennung, alles nach `--`), weil PowerShell zahlenartige nackte Wörter wie
`12e45678` oder `1kb` als Zahl liest (k118). Grenze unter Windows PowerShell 5.1 (pwsh 7.3+ nicht): ein `"` in einem Wort von `ssh_command` oder
ein gequotetes Wort, das auf `\` endet, kommt verstümmelt bei `ssh.exe` an; in üblichen Einstellungen kommt
beides nicht vor (am ehesten ein `ProxyCommand` mit gequotetem Windows-Pfad). Die Seite
holt den Befehl über `GET /attach?host&session`, nur für eine geöffnete, blockierte, verfolgte oder
fremde Sitzung, nicht in jedem Frame der Übersicht; Kennung und Alias kommen aus der Liste des
Rechners und dem Verzeichnis und werden vor dem Zusammensetzen geprüft.

**`/claude-sessions` (k111).** Ein Slash-Befehl (`ctx.register_command`) gibt dieselbe Übersicht als
Text, ein Block je Rechner, wahlweise mit einem Rechner als Argument. Er erscheint in CLI, Desktop/TUI
und Gateway-Chats (Telegram als `/claude_sessions`, Slack nur als `/hermes claude-sessions`, §8f.5).
Ob er in Hermes Mobile erscheint, ist offen (dort nicht prüfbar). Namen und Ordner der Sitzungen sind
fremder Text (6.9): Wo Hermes die Antwort als Markdown ausgibt (Telegram, Slack, Discord, jede
unbekannte oder fehlende `platform`), steht sie in einem einzigen Codeblock, Backticks werden zu
U+02CB; auf CLI, TUI und Desktop (`platform` `cli`, `tui`, `desktop`, `local`; k120), die die Antwort als reinen Text
zeigen, bleibt sie ohne Codeblock. Auf jeder Oberfläche bricht das Plugin Bild-Tags (`![` → `! [`,
`<img` → `< img`), weil Hermes' Gateway sie auch aus Codeblöcken als Bild verschickt (k114,
§8f.5a).

**Wer die Seite benutzen darf.** Die HTTP-Routen haben den Schutz, den Hermes jeder Plugin-Route gibt
(Token, Native-Grant oder Anmelde-Gate, Host-Prüfung, CORS); die Socket-Route prüft selbst (oben).
Jede Route arbeitet mit dem Verzeichnis des Profils, für das sie aufgerufen wird; ein Profil sieht nur
seine Rechner. Mehr gibt Hermes nicht her: Jeder, der dieses Hermes benutzen darf (lokal, über die
Webapp oder Mobile mit Anmeldung), kann über die Seite die Sitzungen dieser Rechner stoppen und ihnen
schreiben. Hermes stuft Webapp-Zugang selbst als Shell-Zugang auf dem Rechner ein. Ob das reicht, ist
eine Frage an den Maintainer (k100); bis dahin gilt dieser Stand.

**Nicht gebaut.** Verfolgen und Loslassen von der Seite aus: eine Seite hat keine Unterhaltung, in die
die Meldungen gehen könnten (§6.8); sie landeten nur im Eingang. Codex oder eine andere Sitzungsart.
Ein Terminal in der Seite.

### 6.10 Name `claude-code-sessions`, Übersicht in zwei Spalten, die letzten 100 Nachrichten [Vorschlag, k128]

Auftrag: hccs k128 (Wunsch des Maintainers vom 2026-12-20 nach dem ersten Blick auf die Seite aus 6.9),
Hub-Karte agent-developer k39; Teilkarten k129 Name, k130 Übersicht, k131 Ansicht einer Sitzung (mit
k132, dem Absturz des Desktops beim Öffnen einer langen Sitzung). Die Einzelheiten hat der Lauf
entschieden; jede ist **[Vorschlag, k128]**. Belege am Pin v1.0.7: `docs/hermes-interfaces.md` §8g.

**Name (k129).** Plugin-ID `claude-code-sessions`, wie die anderen Plugins des Maintainers; sie steht
gleich in `plugin.yaml`, `dashboard/manifest.json`, der `id` der Desktop-Hälfte und
`hermes_host.PLUGIN_ID` (ein Test hält die vier gleich). Hermes führt ein Plugin unter dem Namen aus
`plugin.yaml`, nicht unter dem Ordnernamen; das Python-Paket im Repository bleibt deshalb
`claude_code_sessions/` (importierbar, Geschichte bleibt), installiert und gezippt heißt der Ordner
`claude-code-sessions`. Anzeige „Claude Code Sessions“: `label` in `plugin.yaml` (am Pin nirgends
gezeigt, wie bei hermes-mobile-app-connector), `label` im Manifest, `name` der Desktop-Hälfte (das zeigt
Capabilities → Plugins), Rail-Knopf und Überschrift. Mit der ID wandern: Route
`/api/plugins/claude-code-sessions/`, `plugins.enabled`, `plugins.entries.claude-code-sessions`, der
Desktop-Schalter, der Zustandsordner unter `plugin-data`, die Skill-Kennung
`claude-code-sessions:claude-code-sessions`, die Marke der Bestätigung (`plugin_rule:claude-code-sessions:…`)
und die Kopfzeile der Weck-Texte `[claude-code-sessions]`. Es bleiben: die Werkzeugnamen, das Toolset
`claude_code_sessions` (gespeicherte Toolset-Listen je Plattform nennen es), die Hilfsaufgabe
`claude_code_sessions_judge` (die Modellwahl des Nutzers hängt daran), Logger- und Fadennamen, die
Rechnerdatei `<HERMES_HOME>/claude-code-sessions.yaml`. **Umzug:** Das Plugin kopiert beim Laden den
`state.json` des alten Namens in den neuen Zustandsordner, wenn dort keiner liegt; es löscht nie etwas.
Einstellungen übernimmt es nicht (Desktops Einstellungsformular zeigte sonst andere Werte, als das Plugin
benutzt, und `allow_gateway_injection` liest Hermes selbst); das tut ein Schritt im Handbuch mit
`hermes config get/set` (`docs/windows-acceptance.md` §6.5).

**Übersicht (k130).** Je Rechner ein Block aus zwei Spalten: links eine Zelle fester Breite mit Punkt,
Name und Zahl der Sitzungen (oder „unreachable“), rechts je Sitzung eine Zeile wie bisher. Die Zelle
reicht über alle Zeilen ihres Rechners (Flex, kein Tabellen-`rowspan`). Ab zwei Sitzungen steht der Name
hochkant, von unten nach oben zu lesen, und wird nie abgeschnitten (ein langer Name macht den Block
höher); bei null oder einer Sitzung steht er waagerecht, weil eine Zeile für einen senkrechten Namen zu
niedrig ist. Fehler und „No sessions.“ stehen rechts. Schreibrichtung und Breite gehen als Inline-Stil,
weil der Desktop die Seite unkompiliert lädt und sein Tailwind nur die Klassen der eigenen Quellen
kennt; Farben nur über Theme-Klassen, damit helles und dunkles Theme in Desktop und Webapp stimmen.

**Ansicht einer Sitzung (k131, k132).** Eine Nachricht ist: eine Eingabe des Nutzers (auch eine
während der Arbeit eingereihte), ein Slash-Befehl (als `/name args`, Ausgabe dabei), eine Shell-Eingabe
(`!`), eine Nachricht einer anderen Sitzung („from <name>“), ein Textblock von Claude, ein
Werkzeugaufruf samt Ergebnis (gepaart über die ID) oder ein kurzer Hinweis (Hintergrundaufgabe fertig,
unterbrochen, „Conversation compacted“). Ausgeblendet: Denk-Blöcke, Meta-Zeilen (Skill-Texte,
System-Reminder, Hinweise vor Befehlen), Anhänge außer eingereihten Eingaben, Systemzeilen außer der
Verdichtungsgrenze, jede Zeile, die nicht zur Unterhaltung gehört; ein `<system-reminder>`-Block in
gezeigtem Text wird entfernt. Die Arten sind an echten Transkripten von Claude Code 2.1.337–2.1.353
erhoben (k131, nur gelesen). **Begrenzung auf dem Weg herein, nicht erst beim Zeichnen:** das Backend
antwortet beim Öffnen mit den letzten 100 Nachrichten und `omitted`, wenn ältere weggelassen sind; es
liest dafür von hinten 1000 Zeilen und weitet nur um frühere Zeilen, höchstens 16000; eine Zeile über
256 KiB kürzt schon der Rechner zu einem Platzhalter, der die Zeilenzählung hält; Werkzeugeingaben und
-ergebnisse, Befehlsargumente und Hinweise kürzt das Backend auf 4000 Zeichen, Gesprächstext auf 20000,
Namen auf 200, jeweils mit einem Vermerk, wie viel fehlt. Jede Antwort bleibt unter 2 MiB (UTF-8-JSON);
darüber fallen die ältesten Nachrichten weg (ein Aufruf mit seinem Ergebnis) und `omitted` ist gesetzt.
Mitlesen holt nur die Zeilen nach der Marke; liegen dort mehr als 100 Nachrichten, mehr als 16000 Zeilen
oder mehr als das Budget (eine Seite, die über Nacht offen stand), antwortet das Backend wie beim Öffnen
mit den letzten 100 (`reset`); über ssh kommen dafür höchstens 16000 Zeilen, bei mehr nur das Ende. Die Seite behält beim
Mitlesen höchstens die neuesten 300 Einträge und sagt es, wenn sie ältere fallen lässt. Sie zeigt alles
als reinen Text (kein HTML, kein Markdown), Werkzeugaufrufe eingeklappt auf Name und Kurzbeschreibung,
beginnt unten und bleibt beim Mitlesen unten, solange der Nutzer nicht hochgescrollt hat.

**Nicht gebaut.** Ältere Nachrichten auf Anfrage nachladen. Handeln von der Seite über 6.9 hinaus
(nächster Wunsch des Maintainers). Codex.

### 6.11 Die Seite als Kacheln, eine Sitzung ab den letzten 10 Nachrichten [Entwurf vom Maintainer freigegeben, 2026-12-22]

Ersetzt aus 6.10 die Übersicht in zwei Spalten und die Darstellung der Unterhaltung; Name, Nachrichtenmodell
(was eine Nachricht ist, was verborgen bleibt), Kappungen und Mitlesen bleiben. Freigegeben hat der
Maintainer einen gezeichneten Entwurf (Aufbau, Reihenfolge, Texte, Abstände); Farben und Schriften kommen
nur aus Hermes' Theme. Die mit **[Vorschlag]** markierten Einzelheiten hat der Lauf entschieden. Belege und
bindende Regeln: `apps/desktop/DESIGN.md` am Pin v1.0.7.

**Übersicht.** Je Rechner ein Abschnitt ohne Rahmen: Überschrift mit Namen, Punkt mit „Connected“ oder
„Unreachable“, rechts die Zahl der Sitzungen; darunter Kacheln in einem Raster, das sich der Breite anpasst
(mindestens 290 px je Kachel, sonst eine Spalte). Eine Kachel ist ein Knopf (Tastatur, sichtbarer Fokus) und zeigt
Zustand mit Punkt, Alter (seit `startedAt`), Name, Ordner, Zugehörigkeit („Started by Hermes“, „Followed by
Hermes“, „Started elsewhere“).

| Zustand | wann | „Needs you“ |
|---|---|---|
| Needs your approval | `blocked`, `waitingFor` ist eine Freigabe (`permission prompt`) | ja |
| Has a question | `blocked`, `waitingFor` ist `input needed` (`AskUserQuestion`), oder `blocked` + `idle` ohne `waitingFor` (k56) | ja |
| Waiting | `blocked`, sonst | ja; eine fremde ohne `status` und `waitingFor` nicht |
| Failed | `failed` | ja |
| Working | wie `isWorking` (auch `busy` ohne `state`) | nein |
| Finished / Stopped | `done` / `stopped` | nein |
| der gemeldete Text | alles andere | nein |

`blocked` ohne `status` und `waitingFor` ist meist eine Sitzung, deren Prozess längst weg ist (auf einem
Rechner 7 von 13, manche Tage alt), selten der MCP-Dialog vor dem ersten Zug. Bei fremden zählt das nicht als „Needs
you“ und steht beim Rest **[Vorschlag]**; bei eigenen und verfolgten doch, dort meldet es auch der Watcher.

Reihenfolge je Rechner: Freigabe, Frage, Waiting, Failed, Working, Rest; darin die der Liste. Was den Menschen
braucht, hebt sich durch eine neutrale, hellere Fläche und eine Marke in Warnfarbe ab, nie durch eine farbige Kachel
(DESIGN.md). Filter „All n“, „Needs you n“, „Working n“ aus den vorhandenen Daten; bei einem Filter verschwinden
Rechner ohne Treffer, ohne jeden Treffer sagt es ein Satz. Ordner unter dem Home (`/home/<x>/`, `/Users/<x>/`,
`C:/Users/<x>/`, `/root/`) erscheinen als `~/…`; Dialoge nennen den vollen Pfad **[Vorschlag]**. Ein Rechner ohne
Antwort: „This host does not answer. Last answer 14 min ago.“ (oder „It has not answered yet.“), die
technische Meldung hinter „Details“; zuletzt bekannte Sitzungen erfindet die Seite nicht.

**Sitzung.** Oben „All sessions“, Name, „Stop session“, darunter Zustand, Rechner, Ordner, Herkunft mit Alter,
Kurz-ID. Dann die Unterhaltung: Nutzer rechts als Blase, Claude links als Text, Befehle, Shell, Peers und
Hinweise als eigene ruhige Formen. Aufeinanderfolgende Werkzeugaufrufe sind eine Zeile („6 steps“, rechts
„1 failed“), aufklappbar; darin je Aufruf wie bisher Name, Kurzfassung und auf Klick Eingabe und Ergebnis.
Eine offene Freigabe steht direkt über dem Eingabefeld: „Allow this command?“ (Bash) oder „Allow <Werkzeug>?“,
der Grund, der Befehl oder die Eingabe, „Allow…“ und „Deny“ mit dem freiwilligen Text. Das Sicherheitsverhalten
aus 6.9 bleibt unverändert, ebenso reiner Text statt HTML oder Markdown. Der Bereich der Freigaben scrollt für sich,
wenn er groß wird: Unterhaltung und Eingabefeld bleiben erreichbar.

**Die letzten 10 Nachrichten.** `GET /transcript` nimmt `messages` (1 bis 100, ohne Angabe 10). Gezählt wird, was
die Seite als eine Einheit zeigt: Text, Befehl, Shell, Peer je eine; eine ununterbrochene Folge von
Werkzeugaufrufen zusammen eine; Hinweise und Ergebnisse zählen nicht **[Vorschlag]**. Eine Folge am Schnitt
wird nicht zerteilt. Die heutige Grenze (die letzten 100 Nachrichten nach alter Zählung, 2 MiB, Fensterlauf auf dem
Rechner) liegt weiter darüber. Die Antwort sagt mit `omitted`, dass Älteres fehlt, und mit `more`, dass eine
größere Zahl mehr brächte. „Show older messages“ fragt dieselbe Route mit 20 mehr (10, 30, 50, 70, 90, 100) und ersetzt die
Ansicht; der Leser bleibt an der Stelle, an der er war (gehalten wird der oberste gezeigte Block; am Ende bleibt am Ende). Ist die Grenze erreicht,
steht statt des Knopfs, dass Älteres nur in Claude Code selbst zu lesen ist. Mitlesen ab der Marke wie bisher; ein
`reset` bringt wieder so viele, wie die Ansicht gerade zeigt. Zustandslos, weil eine Rückwärtsmarke ein zweites
Leseprotokoll wäre; wie der Verlauf langfristig schneller wird, ist eine eigene Karte.

**`waitingFor`, live aufgenommen** (Claude Code 2.1.355, 2026-12-22; jeweils `blocked`/`waiting`): Freigabe eines
Befehls und Freigabe eines Plans `permission prompt`, `AskUserQuestion` `input needed`. Speichert der
Watcher eine Eingabe nur gekürzt (über 4 KB), sagen Kasten und Dialog, dass der Rest fehlt und „Allow“ alles freigibt.
Ein Plan heißt auf der
Seite „Approve this plan?“ und steht ganz da; bei langem Inhalt scrollt der Inhalt, die Knöpfe bleiben sichtbar.

**Tasten im Dialog (k145).** Hermes' `ConfirmDialog` bestätigt am Pin bei Enter und Leertaste von überall im Dialog,
auch auf „Cancel“. Auf dieser Seite beantwortet eine Taste den Knopf, der den Fokus hat; eine gehaltene Taste
drückt keinen Knopf.

**Schlüssel.** Geschwister der Sitzungsansicht hatten denselben React-`key`; eine offene Freigabe vervielfachte sich
dadurch bei jedem Auffrischen (am Pin gesehen, 2026-12-22). Schlüssel sind je Geschwister eindeutig, und die eines
Eintrags hängen an Zeile, Art und Kennung, nicht an der Stelle (k133).

### 6.12 Spalte neben dem Chat [Vorschlag, k159]

Rechts neben dem Chat stehen die Sitzungen, die auf eine Freigabe oder Antwort warten, darunter die arbeitenden;
ihre Zahl steht in der Statuszeile. Fertige und gescheiterte bleiben auf der Seite. Seite, Spalte und Statuszeile
teilen sich einen Datenstrom (ein Socket, ein Rückfall-Abruf). Ohne offene Seite meldet er sich mit
`?view=standby`: Die Rechner werden dann alle 60 s gefragt, nach einer Änderung zwei Minuten lang wieder alle 10 s.
Offene Freigaben eigener Sitzungen kommen aus dem Eingang mit jedem Frame, ohne ssh.

Erlauben und Ablehnen folgen den Regeln der Seite, auch die Sperre von 500 ms nach einer Verschiebung; verfolgte und
fremde Sitzungen zeigen nur, dass sie warten (k46). Ein Klick öffnet die Sitzung auf der Seite.

Die Spalte erscheint beim ersten Laden des Plugins einmal, danach öffnet sie sich nie von selbst. Hermes' eigenes
Schließen der einzigen Pane eines Plugins schaltet das ganze Plugin ab; deshalb ist sie dort nicht schließbar und hat
ein eigenes X, dessen Wahl gemerkt wird. Statuszeile oder Befehlspalette holen sie zurück. Sie hängt mit
`placement: 'main'` rechts am Chat statt in der rechten Seitenleiste (`'right'`), weil die alle ihre Panes gemeinsam
ausblendet. Belege: `docs/hermes-interfaces.md` 8f.9.

### 6.13 Stand, Stillstand und Zwischenmeldungen [Vorschlag, k137]

`claude agents --json` meldet `working` auch, wenn nichts mehr geschieht. Das Ende des Transkripts sagt mehr: wann die
letzte Zeile kam, wer am Zug ist und welche Werkzeugaufrufe offen sind. Ein festes Skript (`activity.py`) liest das für
alle Sitzungen eines Rechners in einem Aufruf; Zeilen der Unteragenten zählen als Lebenszeichen, die Uhr ist die des
Rechners.

| Phase | Bedeutung | still ab |
|---|---|---|
| `model` | Claude ist am Zug | 10 min |
| `tool` | ein Werkzeugaufruf ist offen, kann normale Arbeit sein | 30 min |
| `ended` | der Zug ist zu Ende, die Sitzung gilt noch als arbeitend | 30 min |

Die Grenzen stammen aus 1490 lokalen Transkripten: Wartet Claude auf sich selbst, liegen 99,9 % der Pausen unter
140 s; in offenen Werkzeugaufrufen dauerten außer Fragen an den Nutzer nur 6 von 51 288 länger als 30 min.

Der Watcher liest die Transkripte im selben Aufruf wie die Liste, höchstens einmal je 60 s und ohne zusätzlichen Start.
Läuft dieser Aufruf in die Zeitgrenze, bleiben sie 10 min weg, damit Liste und Freigaben weitergehen. Ein Stillstand
wird beim zweiten Sehen gemeldet (`stalled`), einmal je letzter Zeile, auch über einen Neustart hinweg.

`check_in` (5 bis 720 min) bei `start` und `follow` meldet den Stand einmal, mit `check_in_repeat` wiederholt, höchstens
12 h lang. Es endet mit Fertigwerden, Stopp, Entfernen oder `unfollow`; `follow` mit `check_in: 0` beendet es. Verpasste
Meldungen werden zu einer, ein fälliger Stillstand geht in ihr auf. Beide wecken die Unterhaltung wie `stuck`, sonst
liegen sie im Eingang, dort nur die neueste je Sitzung. Sie sind Auskunft für den Nutzer, nie Anweisung.

`claude_sessions status` gibt denselben Stand auf Nachfrage, ohne Angaben für alle eigenen und verfolgten Sitzungen. Alle
Rechner werden zugleich gefragt, zusammen höchstens 30 s; wer nicht antwortet, steht in `unreachable`. Nicht gebaut:
Kartenwechsel auf dem Board und „letzter Commit“ (das Feld fehlt bei den meisten Commits).

## 7 Rechner aufnehmen

1. Der Maintainer sagt „nimm Rechner X auf". Das Plugin prüft per ssh (ohne Rückfragen, z. B.
   `BatchMode=yes`), ob es hinkommt.
   **Anmeldeshell [Entscheidung, k43]:** Jeder Befehl an einen POSIX-Rechner läuft als
   `bash -lc '<Befehl>'` (mit `shlex` gequotet) durch die Anmeldeshell des Nutzers. Ist das
   keine POSIX-Shell, wird er still verbogen: fish deutet Backslash-Escapes in einfachen
   Anführungszeichen, tcsh bricht an `!` und am Zeilenumbruch. Das Plugin unterstützt das
   nicht, sondern lehnt es klar ab: `claude_hosts add` schickt nach der OS-Probe ein festes
   Argument mit Backslash-Paar, `'`, `$`, `!`, Leerzeichen und Zeilenumbruch über genau diesen
   Weg und vergleicht das Echo. Weicht es ab, wird der Rechner nicht aufgenommen: „Die
   Anmeldeshell verändert die Befehlszeile (z. B. fish, tcsh); für diesen Nutzer bash, zsh
   oder sh einstellen." Fehlt bash (Exit 127), gibt es eine eigene Meldung. Ein Umbau auf
   den stdin-Weg, den Windows nutzt (§7.2), unterbleibt; fish-Unterstützung wäre eine eigene
   Karte.
2. **Claude ist da** (§7.1): Befehle erkennen, Hook-Dateien ablegen (§6.4), unter den Suchwurzeln
   nach Ordnern mit `CLAUDE.md` suchen und daraus Einträge vorschlagen. Der Maintainer wählt aus;
   Beschreibungen schlägt Hermes aus der jeweiligen `CLAUDE.md` vor.
   **Wie viele Vorschläge [Entscheidung, k60]:** Auf einem Entwicklungsrechner fand die Suche
   419 Ordner; die kann weder das Modell noch der Nutzer durchgehen. `add` und `scan` geben
   höchstens 25 Vorschläge zurück, alphabetisch nach Pfad, dazu `total` (alle Treffer). Das
   optionale `project` (Teilstück des Ordnernamens, ohne Unterschied von Groß- und
   Kleinschreibung; derselbe Name wie bei `open`) filtert vor der Kappung, im Plugin, nicht auf
   dem Rechner. Ist gekappt, sagt das Ergebnis, wie viele fehlen und wie man weiterkommt: mit
   `project` eingrenzen; Ordner tiefer als die Suchtiefe mit `host` + `path` bei `start`/`send`
   oder `accept_entries` mit `path`. Keine Rangfolge nach Nutzung (das hieße mehr Lesen auf dem
   Rechner), keine Einstellung.
3. **Claude ist nicht da**: melden; Installation ist Ausblick (§8).

**Gesamtfrist (k44):** Hermes bricht einen Werkzeugaufruf nach 420 s ab. `add` und `scan` haben
darum eine Frist von 300 s über alle ihre ssh-Aufrufe zusammen (`Remote.deadline`). Läuft sie bei `add`
vor dem Speichern ab, ist das Ergebnis `error` mit dem Schritt, gespeichert wird nichts; beim Prüfen des
Botenbefehls wird der Rechner mit `messenger_ok: false` und dem Grund gespeichert; in der Suche ist er
gespeichert, und `scan_error` nennt `scan` als nächsten Schritt. `open` hat dieselbe Frist über alle Rechner
zusammen; ein abgeschnittener oder nicht mehr gefragter steht mit dem Grund in `errors` (k140).

### 7.1 Befehle erkennen [Entscheidung]

Die Starter `claude_with_<name>` macht das agent-construction-kit (`/agent-machine`, Befehl
`ack-wrappers`; Vorlage in seiner `SETUP-PROVIDER.md`): ein Skript pro Anbieter in `~/.local/bin`
(oder `~/bin`, wenn `claude` dort liegt), das Adresse und Modelle setzt, den Schlüssel aus der
Umgebungsvariable oder aus `~/.config/agent-construction-kit/<name>.env` liest und `claude "$@"`
startet. Ein Starter des Kits trägt eine eigene Freigabe-Einstellung.

Erkennen **[Vorschlag]**: Ist das Kit auf dem Rechner, liefert `ack-doctor` je Starter eine Zeile
`wrapper:<name>` mit Status (`ok`: vom Kit gemacht, mit seinen Freigaben; `info`: fremde Datei
dieses Namens; `warn`: ein Starter nach `SETUP-PROVIDER.md`). Sonst, und zur Ergänzung:
`ssh <host> 'bash -lc "compgen -c claude_with_"'` (Login-Shell, damit `~/.local/bin` bzw. `~/bin`
im `PATH` stehen), dazu `claude`; gefiltert auf ein strenges Muster wie `^claude_with_[a-z0-9_]+$`
(wirft Sicherungskopien wie `claude_with_brain.bak-2026-10-03` heraus), jede mit `command -v`
bestätigt. Das Ergebnis ist die Erlaubnisliste des Rechners. Der Parameter „Befehl" eines
Werkzeugaufrufs darf nur daraus wählen; der Wert läuft per ssh in einer Shell.

Beim Bau zu klären: wie `--permission-mode` des Plugins mit der Freigabe-Einstellung eines
Kit-Starters zusammenspielt (der Starter reicht `"$@"` weiter); ob Sitzungen eines Starters
dieselben Sitzungs-Sockets nutzen wie `claude` (laut Skill `claude-cross-session` ja; im Spike
nicht geprüft). Schlüssel liest, zeigt oder überträgt das Plugin dabei nie.

### 7.2 Windows als Zielrechner [Vorschlag, k76–k79]

Ein Zielrechner darf Windows sein (Claude Code nativ unter Windows, OpenSSH-Server von Windows),
auch derselbe Rechner, auf dem Hermes läuft (`localhost`). Vorerhebung auf einer Windows-VM mit
Claude Code 2.1.339 (Teil C des Auftrags vom 2026-12-08):

- sshd übergibt den Befehl an die `DefaultShell` (Registry `HKLM\SOFTWARE\OpenSSH`): cmd.exe
  bekommt ihn roh (`%VAR%` wird expandiert, kein Escaping), PowerShell scheitert an `&`, Git-Bash
  kürzt `-c`-Texte still bei ~8 190 Zeichen. Der heutige Befehl (`bash -lc` + `shlex`) trägt nur
  unter Git-Bash, und dort nicht für lange Aufträge.
- Claude Code unter Windows startet Hook-Befehle in der Bash von Git for Windows (seine Doku nennt
  Git for Windows heute optional; das Plugin setzt es voraus); der `sh`-Hook des Plugins lief dort
  unverändert, mit echter Abfrage und `deny`.
- Pfade: `claude agents --json` meldet `cwd` als `C:\Users\…`, `~/.claude.json` schlüsselt
  `C:/Users/…`, Git-Bash zeigt `/c/Users/…`.

Entscheidung (meine, vorläufig; Bericht „Offene Fragen"):

1. **Erkennen beim Aufnehmen.** `claude_hosts add` stellt mit einer Probe, die unter sh, cmd und
   PowerShell harmlos ist, fest, ob der Rechner Windows ist, und vermerkt das am Rechner
   (`os: windows`; ohne Vermerk gilt POSIX wie bisher). Unter Windows sucht es Git for Windows
   (`HKLM`, dann `HKCU` `SOFTWARE\GitForWindows` `InstallPath` → `<…>\bin\bash.exe`, nicht
   `usr\bin\bash.exe` und nicht ein nacktes `bash`, das auf WSL zeigen kann) und vermerkt den
   Pfad. Nur `REG_SZ` zählt (so schreibt es der Installer; `REG_EXPAND_SZ` bräuchte die Umgebung
   des Rechners, `reg.exe` zeigt es unaufgelöst). Der Bootstrap stellt die Ausgabe-Codepage auf
   UTF-8, damit ein Pfad mit Umlauten heil ankommt (`reg.exe` schreibt sonst in der OEM-Codepage).
   Fehlt Git for Windows: klare Meldung (das Plugin braucht es für Hook, scan und Bote; Claude Code
   selbst kommt laut seiner Doku auch ohne aus und nutzt es für sein Bash-Werkzeug).
   Randfälle **[Entscheidung, k80]**: `uname -s` mit `Windows_NT` (busybox-w32, uutils als
   `DefaultShell`) zählt als Windows. Neben `HKLM` und `HKCU` liest das Plugin auch
   `HKLM\SOFTWARE\WOW6432Node\GitForWindows` (32-Bit-Installer, gleiche Form). Den gefundenen
   Bash-Pfad prüft es vor der Übernahme; fehlt die Datei, nennt der Fehler den Pfad, statt dass
   später „claude fehlt" kommt. scoop und ein portables Git schreiben keinen Schlüssel; das Plugin
   sucht sie nicht und hat keine Einstellung für einen Bash-Pfad, die Fehlermeldung nennt sie und
   den Ausweg (Git for Windows per Installer). Windows PowerShell 5.1 als `DefaultShell` gilt erst
   nach einem Live-Lauf auf der Windows-Test-Maschine als getragen; pwsh 7 bleibt nicht vorgesehen.
2. **Ein fester Befehl für jede `DefaultShell`.** Jeder Aufruf auf einem Windows-Rechner ist
   derselbe konstante Befehl `powershell -NoProfile -NonInteractive -EncodedCommand <Bootstrap>`
   (nur Buchstaben, Ziffern, Leerzeichen und `+/=-`, also unter cmd, PowerShell und Git-Bash
   gleich). Programm, Argumente (nach Windows-Regeln) und Arbeitsordner in base64 und eine Marke
   kommen als erste stdin-Zeile; der Bootstrap startet das Programm über `ProcessStartInfo` mit
   geerbten Handles, der restliche stdin gehört dem Programm, der Rückgabecode kommt in einer Schlusszeile
   `<Marke> rc=<n>` (eine `DefaultShell` PowerShell drückt ihn sonst auf 0/1).
3. **Die Skripte des Plugins bleiben POSIX, Claude Code startet nativ.** Für die eigenen Skripte
   ist das Programm das vermerkte Git-Bash mit `-lc` und einem festen Leseskript; das eigentliche
   Skript samt Argumenten folgt auf stdin bis zu einem NUL, danach der stdin des Aufrufers. Grund:
   Git-Bash zerlegt seine Befehlszeile nach eigenen Regeln, nicht nach den Windows-Regeln (live:
   von 19 Argumenten kamen 8 an, ab `q\"q`). Die bestehenden `sh`-Skripte (Befehle finden, Hook
   ablegen, Vertrauen, Spool, `claude agents`/`stop`/`rm`/`logs`, Bote) laufen dort unverändert;
   das Leseskript setzt `HOME` auf das Profil, damit `~` überall dasselbe ist. Den **Start einer
   Sitzung** schickt der Bootstrap dagegen direkt an `claude.exe` (Arbeitsordner = Eintrag), ohne
   Git-Bash: Git-Bash schreibt Argumente, die wie Pfade aussehen, beim Start eines nativen
   Programms um (`/tmp/x …` kam als `C:/Users/…/Temp/x …` an, ein Slash-Befehl ebenso). Die
   Umschreibung über Umgebungsvariablen abzuschalten ging nicht: `claude --bg` übergibt an einen
   Daemon, der die Umgebung des ersten Starts behält, sodass auch später von Hand gestartete
   Sitzungen sie geerbt hätten (gemessen). Der Bootstrap setzt deshalb nichts in der Umgebung eines
   Programms. Ein Auftrag ist durch die Windows-Befehlszeile begrenzt (32 767 Zeichen). Starter
   `claude_with_*` sind unter Windows ein Bash-Skript mit `.cmd`-Hülle und lassen sich nicht nativ
   starten; ein Start damit wird auf einem Windows-Rechner abgelehnt (k83). Aus demselben Grund
   startet das Plugin keine npm-Installation (`claude.cmd`; `cmd.exe` deutet `& | ^ %VAR%` im
   Auftrag): Vorausgesetzt ist `claude.exe` vom nativen Installer, und `add` lehnt einen
   Windows-Rechner ab, auf dem Git-Bash `claude` findet, aber kein `claude.exe` (k85). Nur
   `reg query` beim Erkennen läuft ebenfalls direkt über den Bootstrap.
4. **Pfade.** Ein Eintrag auf einem Windows-Rechner wird als `C:/…` gespeichert (Laufwerk groß,
   Schrägstriche vorwärts; die Form der Schlüssel in `~/.claude.json`); `C:\…` und `/c/…` werden
   beim Aufnehmen und Vergleichen in diese Form gebracht. Sitzungen werden ihrem Eintrag über diese
   Form zugeordnet (ohne Rücksicht auf Groß- und Kleinschreibung, wie NTFS); Suchwurzeln dürfen
   `C:/…` und `~/…` (auch `~\…`) sein, und die Suche nennt jeden Ordner einmal, ohne Rücksicht auf
   Groß- und Kleinschreibung (k84). Vertrauensschlüssel schreibt das Plugin als `C:/…`.
   Netzwerkpfade (UNC) sind als Eintrag abgelehnt, mit einer Meldung, die UNC nennt; eine
   UNC-Suchwurzel wird nicht durchsucht und in `skipped_roots` gemeldet: über eine ssh-Anmeldung
   mit Schlüssel gibt es keine Netzwerk-Anmeldung. Ein Ordnername, der auf Punkt oder Leerzeichen
   endet oder einen Doppelpunkt enthält (NTFS-Strom), ist abgelehnt (k84). Das Profil und seine
   Elternordner sind als Startordner abgelehnt (k68); Kurznamen (`JOEXAM~1`) und
   Verzeichnis-Verbindungen umgehen diese Prüfung noch, sie lassen sich nur auf dem Rechner
   auflösen (k104).
5. **Einrichtung macht der Nutzer.** OpenSSH-Server einschalten, `DefaultShell` und Schlüssel sind
   Admin-Schritte am Rechner; Skill und README führen dadurch, Hermes führt keine Admin-Befehle aus
   und prüft danach mit `add`, auch für `localhost`.
6. **Windows als eigener Rechner [Vorschlag, k138].** Das Lesen ohne ssh (§6.9) startet das vermerkte Git-Bash direkt
   mit `CREATE_NO_WINDOW` (kein `DETACHED_PROCESS`); das Skript kommt über stdin, die Ausgabe geht in temporäre
   Dateien. Weitergegeben wird nur eine feste Liste von Windows-Variablen. Eine leere Sitzungsliste gilt nicht als
   Beweis. Unter Windows nicht gelaufen.

Nicht vorgesehen: WSL als Ziel (dort ist es ein Linux-Rechner), pwsh 7 als `DefaultShell` ungeprüft,
Windows ohne Git for Windows.

## 8 Ausblick: Rechner einrichten (eigener Entwurf, eigene Karte)

Festgehaltene Vorgaben des Maintainers für später:

- Ist auf einem neuen Rechner kein Claude, installiert Hermes Claude Code und sorgt für die
  Anmeldung, oder installiert einen `claude_with_xxx` für einen anderen Anbieter.
- Beim ersten Mal fragt Hermes, welcher Anbieter generell genutzt wird, mit dem Hinweis, dass man
  jederzeit sagen kann: „nimm Rechner X mit dem MiniMax-Key aus ENV XYZ auf".
- Danach kann Hermes dort mit dem agent-construction-kit ein Agenten-Team einrichten (technisch
  eine Sitzung mit `/agent-setup`).

Der Weg dafür existiert schon im agent-construction-kit: `SETUP-PROVIDER.md` (Claude Code
installieren, Schlüsseldatei, Starter) und `/agent-machine` (Rechner prüfen, Starter per
`ack-wrappers` anlegen, dann `/agent-setup`). Hermes sollte diesen Weg auf dem Rechner anstoßen,
nicht nachbauen.

Offen für diesen Entwurf: Anmeldung ohne Browser (`claude setup-token` und Weitergabe des Tokens);
Installationsweg pro Anbieter; und ein Widerspruch, den der Maintainer entscheiden muss: Das Kit
verlangt, dass ein Agent einen Schlüssel nie liest, schreibt oder auf eine Befehlszeile bringt und
dass der Mensch ihn selbst in die Schlüsseldatei einträgt. „Nimm Rechner X mit dem MiniMax-Key aus
ENV XYZ auf" hieße, dass Hermes den Schlüssel vom Windows-Rechner auf den Linux-Rechner bringt.

## 9 Hermes-Revision und zu prüfende Schnittstellen

Pin **[Vorschlag]**: die Revision, die das Hermes Desktop des Maintainers unter Windows
tatsächlich hat; k2 liest sie dort ab (wie in hermes-verksted `docs/hermes-interfaces.md`
beschrieben). Bis dahin dient `ad2b705b4995a958b0a795e9097be661e2d1ef63` (Pin von
hermes-verksted) als Ausgangspunkt. Vor dem Bau prüft `hccs-worker`
read-only gegen diese Revision und schreibt das Ergebnis nach `docs/hermes-interfaces.md`:

- Registrierung von Werkzeugen und Mitliefern einer Skill im Plugin-Paket.
- Wo der Python-Teil unter Hermes Desktop läuft (lokales Gateway oder Backend) und ob dort eine
  Hintergrundaufgabe (`ctx.spawn_task`) über Minuten leben darf.
- `ctx.inject_message` mit `session_key` und `allow_gateway_injection`: ob es eine Telegram- oder
  Desktop-Unterhaltung wecken kann und wie der Schlüssel der Ursprungsunterhaltung beim Werkzeugaufruf
  zu bekommen ist.
- Plugin-Konfiguration und -Zustand (`ctx.get_config`, `ctx.state`) und das aktive Profil.
- Ob Hermes Desktop unter Windows `ssh` aus dem `PATH` starten kann (Windows-OpenSSH).
- `ctx.llm` (Hilfs-Modellaufruf des Hosts) für die getrennte Beurteilung von Freigaben (§6.4).
- Telegram: ob ein geweckter Telegram-Zug mit dem Rückfrage-Werkzeug (`clarify`) Knöpfe zeigt und
  wie die Antwort zurück zum Plugin kommt; sonst welcher Benachrichtigungsweg des Gateways einen
  Hinweis senden kann (§6.5).
- Aufbau beim Maintainer **[Annahme]**: ein Hermes-Backend auf dem Windows-Rechner bedient
  Desktop und Telegram, und der Python-Teil des Plugins läuft dort in einem Prozess. Stimmt das
  nicht (Gateway als eigener Prozess oder auf einem anderen Rechner), meldet k2 das, bevor gebaut
  wird; dann wird der Zuschnitt der Hintergrundarbeit neu entschieden.

Fehlt eine Schnittstelle, wird das gemeldet und ein unterstützter Ersatz gewählt, nie eine
erfunden.

Stand des Pins: Hermes v1.0.7 = `364f6582025d4c9c85690e1030924699f175b02d`, die Version auf der
Windows-Test-Maschine (k101; vorher v0.23.6 = `a6d60eda`). Abweichungen sind in
`docs/hermes-interfaces.md` markiert.

## 10 Was belegt ist und was nicht

Ausprobiert unter Linux, Claude Code 2.1.339, Haiku, Wegwerf-Spikes (alle Sitzungen danach
gestoppt und entfernt):

- Ein `claude -p`-Bote mit stream-json ruft auf Anweisung genau den verlangten `SendMessage` auf;
  `tool_use` und `tool_result` stehen im Stream.
- Die Antwort der Zielsitzung weckt den wartenden Boten ohne weitere Eingabe; mit
  `--replay-user-messages` erscheint sie roh im Stream mit `origin.kind: "peer"`, `body`,
  `msg_id` (ohne den Schalter nur als Zusammenfassung des Modells). Ein `UserPromptSubmit`-Hook
  sieht sie ebenfalls roh.
- `notify_when_idle` aus dem Boten liefert die Untätig-Meldung (im Transkript des Boten, nicht
  in seinem stream-json-Ausgabestrom; im Bau von k10 gemessen).
- Ein `PermissionRequest`-Hook einer `--bg`-Sitzung hält die Abfrage (`status: waiting`,
  `waitingFor: "permission prompt"`, `state: blocked`) und nimmt eine Antwort von außen an.
- `--bg` verweigert nicht vertraute Ordner; ohne MCP-Festlegung hing eine Sitzung am MCP-Dialog;
  der Bote lud die globalen Hooks und Plugins des Nutzers mit.

Nicht ausprobiert: alles über ssh; Isolation des Boten (`--bare`, `--setting-sources`);
mehrere Boten gleichzeitig an dieselbe Sitzung; Verhalten bei sehr langen Antworten; alles unter
Windows; alle Hermes-Schnittstellen.

## 11 Bestätigung durch den Maintainer [Vorschlag]

Nur nach ausdrücklicher Bestätigung: Sitzung entfernen (`rm` löscht auch ihren Worktree), Start im
Modus `bypassPermissions`, Rechner aufnehmen (legt Hook-Dateien dort ab), Einträge übernehmen,
eine Sitzung stoppen, die Hermes nicht gestartet hat (k39; auch eine verfolgte, §6.8), einen Ordner vertrauen und seine
Projekt-MCP-Server festlegen (k68, §6.1). Die Rückfrage zu `stop` und `remove` nennt Kennung,
Namen und Ordner der Sitzung. Die zu `start` nennt Rechner, Ordner, Befehl (ein `claude_with_*`
gibt die Arbeit an einen anderen Anbieter), Modus und das Modell, wenn eines gesetzt ist (k98).
Frei: auflisten, schreiben, Ergebnis lesen, eine Sitzung verfolgen und loslassen (§6.8), eine von Hermes gestartete Sitzung stoppen
(die einer anderen Unterhaltung nur mit `session`, k154), normal starten, wenn ein Auftrag es verlangt.

Wie bestätigt wird **[Entscheidung, k50]**: Im Live-Lauf setzte das Modell `confirm: true` im
selben Zug, in dem der Nutzer fragte; eine Konvention reicht nicht. Das Ja ist Hermes' eigene
Freigabe: Ein `pre_tool_call`-Hook des Plugins gibt für einen Aufruf mit `confirm` auf einer dieser
Aktionen `action: approve` zurück, und Hermes fragt den Nutzer in seiner Freigabe-Oberfläche (CLI,
Gateway, Desktop), nach dem Hook und außerhalb seiner Frist; ohne Mensch, bei Ablehnung und bei
Fristablauf bleibt der Aufruf blockiert (am Pin `hermes_cli/plugins.py`
`_resolve_block_from_details` → `approval/gate.py` `request_tool_approval`, Einzelheiten in
`docs/hermes-interfaces.md` §8c). Der Dialogtext ist die gespeicherte Beschreibung des
vorausgegangenen `confirm_needed` desselben Werkzeugs, derselben Aktion und derselben Argumente in
derselben Unterhaltung; ohne passende Vorschau wird der Aufruf blockiert („erst ohne confirm
aufrufen und dem Nutzer zeigen"). Jede Vorschau gilt für eine Freigabe. Ob und wofür `start`
bestätigt werden muss, weiß erst der ssh-Aufruf; deshalb die gespeicherte Vorschau statt ssh im
Hook. Der `rule_key` enthält die `tool_call_id` und einen Zufallswert je Vorschau, weil die
`tool_call_id` am Pin nicht eindeutig ist (leer, oder je Zug wiederholt); „immer erlauben" gibt
so nie einen späteren Aufruf frei und hinterlässt einen toten Eintrag in `command_allowlist`. Der
Werkzeug-Handler führt die Aktion nur aus, wenn der Hook sie für genau diesen Aufruf freigegeben
hat; das deckt Aufrufe, die den Hook nicht durchlaufen (`ctx.dispatch_tool` eines anderen
Plugins). Die Skill fragt nicht zusätzlich im Chat. Kein eigener Token: ein Token aus dem
unbestätigten Aufruf könnte das Modell im selben Zug weiterreichen. Ohne Dialog läuft die Aktion,
wenn der Nutzer Freigaben global abgeschaltet hat (Desktop-Schalter, YOLO, `/yolo`, `-z`, und die
`approvals`-Einstellungen für Einzelabfragen, Cron und unbeaufsichtigten Betrieb auf `approve`);
das ist seine Wahl, Skill und README nennen es. Live auf Hermes Desktop unter Windows zu prüfen.

## 12 Dem Bauenden überlassen

Namen und Zuschnitt der Hermes-Werkzeuge (ein Werkzeug mit Aktionen oder mehrere), Paketname und
Ordner (bekommt dann seine Zeile in `OWNERS`), Namensschema der Sitzungen, Format der
Hook-Ablage, Wahl zwischen Abfrage und offener Leitung für Freigaben, Fristen-Vorgaben,
Teststrategie gegen echte Claude-Sitzungen (sie stoppen und entfernen, was sie starten).

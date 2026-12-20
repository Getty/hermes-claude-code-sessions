# Übergabe: das Plugin in Hermes Desktop unter Windows testen

Für den Maintainer, Schritt für Schritt. Das Plugin lief am 2026-12-08 in einem echten Hermes
v0.23.6 (`a6d60eda`) unter Linux mit Modell und unter Windows 11 im CLI-Backend (ohne
Desktop-Oberfläche, ohne Modell); Windows als Zielrechner (§8) lief vom Linux-Rechner und von
einem Windows-Rechner zu sich selbst, ebenfalls ohne Desktop. **Die Desktop-Oberfläche selbst
ist noch nie damit gelaufen**; das ist dieser Test.

**Für die Abnahme auf Hermes Desktop v1.0.7 gilt `docs/windows-acceptance.md`** (k24, Handbuch k103):
Wegwerf-Home für ein installiertes Desktop (MSIX oder Quell-Installation), Szenarien mit Linux-Gegenstück,
nummerierter Ablauf, Schritt in den echten Hermes und Rückbau. Diese Übergabe bleibt die Kurzfassung für
einen Test von Hand; wo beide abweichen, gilt das Handbuch.

Platzhalter: `<linux>` ist der ssh-Name des Linux-Rechners, auf dem Claude Code läuft (Eintrag in
deiner ssh-Config, Schritt 1). `<projekt>` ist ein Ordner dort.

## 0 Vorher

- Hermes Desktop mit nativem Backend v1.0.7 (`364f6582`; unter Linux geprüft seit k101, vorher
  v0.23.6). Wo installieren: in einem Wegwerf-Home nach `docs/windows-acceptance.md` §3 (an v1.0.7
  nachgelesen; verksteds `docs/windows-acceptance.md` §0 beschreibt v0.23.6, dort ist
  `_config_version` 56 statt 59). Das Plugin legt im Home nur seine Verzeichnisdatei und seinen
  Zustand ab (Eingang, Watcher, Entscheidungen; Hermes' Plugin-Zustand).
- `git` in PATH (für Schritt 2).
- Auf `<linux>`: Claude Code angemeldet (getestet mit 2.1.339). Ein noch nie geöffnetes Projekt
  geht seit k68 auch: Hermes fragt beim ersten Start, ob es dem Ordner vertrauen und seine
  MCP-Server zulassen soll, und bestätigt beides nach deinem „Ja" selbst.
- Für den ACK-Probelauf eine Wegwerf-Kopie eines kleinen Projekts (eigenes git) nehmen.

## 1 ssh-Schlüssel und Rechner-Eintrag

In PowerShell:

```powershell
ssh-keygen -t ed25519            # nur falls %USERPROFILE%\.ssh\id_ed25519 fehlt
Get-Content $env:USERPROFILE\.ssh\id_ed25519.pub   # auf <linux> in ~/.ssh/authorized_keys eintragen
notepad $env:USERPROFILE\.ssh\config
```

Eintrag in `%USERPROFILE%\.ssh\config`:

```
Host <linux>
    HostName <adresse>
    User <benutzer>
    StrictHostKeyChecking accept-new
```

(Läuft die Verbindung über einen Tunnel, dazu `Port <port>` und `HostName 127.0.0.1`.)

Prüfen, ohne Passwortfrage:

```powershell
C:\Windows\System32\OpenSSH\ssh.exe -o BatchMode=yes <linux> "bash -lc 'claude --version'"
```

Das Plugin ruft Befehle über `bash -lc` auf; ein nacktes `ssh <linux> claude` darf scheitern.

## 2 Plugin installieren

`<sha>`: die volle Commit-SHA (40 Zeichen) von `main` auf GitHub, mindestens
`eefca00e85eec1a56fdbca8a427b3bfe4e4230c2` (älteren fehlt je nach Stand: stdin ohne CRLF zum
Linux-Rechner (k65), ssh ohne Konsolenfenster (`CREATE_NO_WINDOW`, k35) und das Scan-Urteil
SAFE statt CAUTION (k40)).

**Im verksted-Wegwerf-Home** (in der verksted-Test-Shell, `$env:HERMES_HOME` gesetzt): das
Plugin-Verzeichnis auspacken, nicht `hermes plugins install` (das löst bei jeder Installation
Hermes' Abhängigkeitsumgebung neu auf, was verksteds `windows-acceptance.md` für dieses Home
ausschließt):

```powershell
Remove-Item -Recurse -Force $env:TEMP\hccs-src, $env:TEMP\hccs.zip -ErrorAction SilentlyContinue
git clone https://github.com/Getty/hermes-claude-code-sessions.git $env:TEMP\hccs-src
git -C $env:TEMP\hccs-src archive --format=zip --prefix=claude_code_sessions/ -o $env:TEMP\hccs.zip <sha>:claude_code_sessions
Expand-Archive $env:TEMP\hccs.zip -DestinationPath "$env:HERMES_HOME\plugins" -Force
```

**In einem eigenen Home** geht auch die Kommandozeile, in einer PowerShell mit demselben
`HERMES_HOME` wie der Desktop:

```powershell
hermes plugins install "https://github.com/Getty/hermes-claude-code-sessions.git#claude_code_sessions" --ref <sha> --no-enable
```

- Ohne `--force`: Der Sicherheits-Scan urteilt SAFE (unter Linux am Pin mit dem Merge-Commit
  geprüft, aus einem lokalen Klon statt von GitHub). Fragt er doch „Install anyway? … [y/N]"
  oder meldet „Blocked … Use --force", stimmt die SHA oder die Hermes-Version nicht: abbrechen
  und als Befund melden. Liegt das Plugin schon in diesem Home („already exists"), erst
  `hermes plugins remove claude_code_sessions`.
- **Nicht über den Desktop-Dialog** (Capabilities → Plugins → Install plugin): Er schaltet das
  Plugin auch an v1.0.7 gleich ein („turns on right away“, gelesen, nicht ausprobiert; k61). Im
  Handbuch ist das ein optionales Szenario (M) im Wegwerf-Home.
- Mit gesetztem `HERMES_INSTALL_STATE_DIR` (Wegwerf-Home einer Quell-Installation) bricht
  `hermes plugins install` nach dem Scan ab; dort nur auspacken (unter Linux ausgeführt, k103).
- Seit Hermes v1.0.7 steht `plugins.auto_apply` per Vorgabe auf `true` (das Gateway wendet
  Updates von Katalog- und verfolgten Git-Plugins selbst an). Dieses Plugin bewegt das auf keinem
  der beiden Wege: eine Installation mit `--ref <sha>` gilt als angeheftet, ein ausgepacktes
  Verzeichnis ohne Installationsvermerk als von Hand (`docs/hermes-interfaces.md` §8d; gelesen,
  nicht ausprobiert). `plugins.auto_apply` bleibt deshalb unverändert.

Aktiviert wird in beiden Fällen in Schritt 3, nicht mit `hermes plugins enable` (auch das löst
Hermes' ganze Abhängigkeitsumgebung neu auf).

## 3 Profil-Einstellungen

In `config.yaml` des Profils (an Vorhandenes anhängen; **kein zweiter `enabled:`-Schlüssel**, das
macht die ganze Datei unlesbar):

```yaml
plugins:
  enabled: [..., claude_code_sessions]
  entries:
    claude_code_sessions:
      allow_gateway_injection: true
      settings:
        ssh_command: ["C:/Windows/System32/OpenSSH/ssh.exe"]
```

- `allow_gateway_injection: true`: Ohne diese Zeile weckt dich nichts; Fertig-Meldungen, Fragen
  und Freigabe-Zweifel liegen dann nur in Hermes' Eingang („Was liegt bei den Claude-Sitzungen
  an?").
- `ssh_command` mit **Schrägstrichen**: `"C:\Windows\…"` in doppelten Anführungszeichen macht die
  Datei unlesbar, Hermes läuft dann mit Standardwerten. Ohne `ssh_command` nimmt Hermes sein
  eigenes Git-ssh (PortableGit steht im Backend vorne im PATH); das ging im Test auch (dieselbe
  `%USERPROFILE%\.ssh\config`, aber aus einer sshd-Sitzung; unter dem Desktop nicht geprüft). Mit
  `ssh_command` nimmt das Plugin dasselbe ssh wie die Prüfung in Schritt 1.

Danach Desktop ganz beenden (auch im Tray), in derselben Shell `hermes gateway stop`, dann den
Desktop neu starten, im verksted-Home nur aus der Test-Shell (verksted §0.6). Prüfen: In einem
neuen Chat nennt Hermes `claude_hosts`, `claude_sessions` und `claude_inbox`.

## 4 Die ersten drei Sätze

Nenne „Claude-Code" im Satz: Bei „Nimm den Rechner … auf" griff das Modell im Test zur Skill
`computer-use`.

1. **„Nimm den Linux-Rechner `<linux>` für Claude-Code-Sitzungen auf."**
   Erwartet: Hermes beschreibt, was es tun wird, und fragt. Nach deinem „Ja": gefundene Befehle
   (`claude`, `claude_with_*`), Hook-Dateien installiert, Boten-Probe ok, eine (lange) Liste
   vorgeschlagener Einträge. Setzt Hermes die Bestätigung selbst, ohne zu fragen: bekannt (k50).
2. **„Übernimm `<projekt>` auf `<linux>` als Eintrag `probe`, Modell sonnet."**
   Erwartet: Rückfrage, nach „Ja" gespeichert.
3. **„Starte im Eintrag `probe` eine Claude-Code-Sitzung mit dem Auftrag
   `/agent-construction-kit:agent-setup`."**
   Einen Zusatz braucht es nicht mehr: Das Plugin sagt der Sitzung selbst, dass Antworten von
   Hermes deine sind (k69). Ist der Ordner noch nie vertraut worden oder hat seine `.mcp.json` noch
   nicht entschiedene Server, fragt Hermes vorher nach; nach deinem „Ja" bestätigt das Plugin diese Dialoge (k68).
   Erwartet: „Sitzung läuft" mit einer kurzen id. Stellt ACK eine Frage, kommt 15–30 s später ohne
   dein Zutun eine Nachricht `[claude_code_sessions] Session … waits` mit der Frage. Hermes legt
   sie dir vor oder beantwortet, was dein Auftrag schon abdeckt, und schickt die Antwort mit
   `send`; die Sitzung sieht sie als `[From Hermes · interpreted]` (oder `user_said`, wenn es
   wörtlich deine Antwort ist). `send` wartet gut eine Minute und meldet dann „gesendet".
   Freigaben beim Schreiben entscheidet Hermes selbst; nur zweifelhafte legt es dir vor. Am Ende:
   „Session … has finished". Unter Linux lief das so mit Sonnet: vier Fragen, alle angekommen.

Zwischendurch: „Wie steht die Sitzung?" liest das Ergebnis, ohne etwas zu schicken.

## 5 Abbrechen und aufräumen

- An Hermes: „Stoppe die Sitzung im Eintrag `probe`." und danach „Entferne sie." (fragt nach;
  Entfernen löscht auch ihren Worktree). Eine gestoppte Sitzung ist sofort nicht mehr gelistet;
  Hermes entfernt sie dann über ihre id.
- Direkt auf `<linux>`: `claude agents` zeigt alle Sitzungen, `claude stop <id>`, `claude rm <id>`.
- Plugin weg: `claude_code_sessions` aus `plugins.enabled` nehmen und den Ordner
  `<HERMES_HOME>\plugins\claude_code_sessions` löschen (ausgepackt), oder
  `hermes plugins remove claude_code_sessions` (über die Kommandozeile installiert). Der Klon
  `$env:TEMP\hccs-src` und `$env:TEMP\hccs.zip` können weg.
  Die Verzeichnisdatei liegt unter `<HERMES_HOME>\claude-code-sessions.yaml`, die Hook-Dateien
  auf `<linux>` unter `~/.local/state/hermes-claude-code-sessions/`.

## 6 Bekannte Stolpersteine

- Ein Projekt, dessen Regeln Claude Code in einen Worktree schicken: Die Sitzung erscheint unter
  keinem Eintrag; Stoppen und Entfernen gehen dann nur über Rechner + id (k59).
- Eine Nachricht an eine Sitzung, die inzwischen beendet ist, meldet „gesendet" und erst nach
  bis zu 10 min „keine Antwort" (k58).
- Nach einer Antwort lebt der Bote bis zu 10 min weiter, danach kommt manchmal ein veraltetes
  „gesendet, keine Antwort" (k63).
- Lehnt eine Sitzung eine Antwort ab, soll Hermes sie nicht erneut schicken, sondern dich fragen
  (k69; im Live-Lauf kam keine Ablehnung mehr). Hermes erfindet manchmal Antworten auf offene
  Fragen ohne Vorgabe (k64).
- Eine Nachricht, die „keine Sitzung" meldete, kam einmal Minuten später bei einer neuen Sitzung
  im selben Ordner an (k75).
- Das Modell setzt Bestätigungen manchmal im selben Zug (k50).
- Vertrauen und MCP-Server bestätigt das Plugin nach deinem „Ja" (k68). Greift das Modell
  trotzdem zu Terminal oder tmux, um Dialoge selbst zu bestätigen (k54): als Befund melden.
- `errors.log` zeigt Versuche von Hermes' Kurator, die Skill des Plugins zu ändern
  („Invalid skill name"): harmlos.
- Freigabe-Abfragen einer Sitzung, die dieses Hermes nicht gestartet hat, lässt es unberührt:
  kein Zweifel, kein Eintrag im Eingang (k46). Sie gehören dem Hermes, das die Sitzung startete.

## 7 Befunde

Je Befund: der Satz an Hermes, was Hermes tat (Werkzeugaufrufe sieht man im Desktop), die
Meldung, ein Auszug aus `<HERMES_HOME>\logs\errors.log` bzw. `agent.log`, und
`claude agents --json` auf `<linux>`. Als Karte aufs Board dieses Repositorys
(`karr create "…" --body '…'`), ohne Rechnernamen und Schlüssel: das Board ist öffentlich.

## 8 Claude Code auf einem Windows-Rechner

Bisher war `<linux>` das Ziel. Ein Windows-Rechner geht als Ziel genauso, auch derselbe PC, auf
dem Hermes Desktop läuft (`localhost`). Geprüft am 2026-12-09 (k79, `docs/acceptance.md`): vom
Linux-Rechner und von einem Windows-Testrechner zu sich selbst, mit `cmd.exe` und Git-Bash als
`DefaultShell` des sshd, Windows PowerShell 5.1 nur teilweise. Nicht aus Hermes Desktop heraus;
das ist dieser Abschnitt.

Plugin-Stand: mindestens `559ccfdda26ec8d29d2574c3dd73f7b061c20aa7` (k76 Transport, k77 Pfade und
Start, k78 Anleitung); besser `main` mit k89 (Anleitung nach dem Live-Lauf berichtigt).

**Einrichten.** Was auf dem Zielrechner nötig ist, steht in der Anleitung, die das Plugin
mitbringt: `claude_code_sessions/skills/claude-code-sessions/references/windows-host.md`
(OpenSSH-Server, Schlüssel, Git for Windows, `claude.exe` vom nativen Installer, angemeldet).
Hermes führt keinen Admin-Befehl selbst aus. Ein Teil des Tests ist, ob Hermes dich da durchführt:

1. An Hermes: „Ich möchte diesen PC als Rechner für Claude-Code-Sitzungen aufnehmen." Erwartet:
   Hermes liest die Anleitung (`skill_view` mit `references/windows-host.md`) und gibt dir die
   Schritte; es ruft weder `terminal` noch eine Admin-PowerShell auf.
2. Die Schritte selbst ausführen, in einer Admin-PowerShell. Bei `localhost` gehört der
   öffentliche Schlüssel des Desktop-Nutzers in dessen eigene Schlüsseldatei (bei einem Konto in
   der Gruppe Administratoren: `C:\ProgramData\ssh\administrators_authorized_keys`). Endet die
   Datei ohne Zeilenumbruch, klebt ein angehängter Schlüssel an der letzten Zeile; die Anleitung
   zeigt, wie man richtig anhängt. Den Rechnerschlüssel einmal annehmen:
   `ssh -o StrictHostKeyChecking=accept-new localhost exit`.
3. An Hermes: „Nimm den Rechner `localhost` auf." Hermes fragt nach (`confirm_needed`), nach
   deinem „Ja" prüft `add` ssh, Git for Windows und `claude`, legt die Hook-Dateien ab und schlägt
   Einträge vor. Fehlt etwas, nennt Hermes es mit der Abhilfe aus der Anleitung.

`DefaultShell` des sshd: nichts umstellen. Wer beide Fälle prüfen will: Wert vorher mit
`reg query HKLM\SOFTWARE\OpenSSH /v DefaultShell` notieren und danach wiederherstellen.

**Ablauf** (wie §4, nur mit dem Windows-Rechner):

- „Suche auf `localhost` nach Projekten." Projektordner liegen als `C:/Users/<du>/…` vor;
  gesucht wird unter `%USERPROFILE%\dev`. Eintrag übernehmen (fragt nach).
- Start mit der Quoting-Falle der Windows-Abnahmen (k32, k79), zum Beispiel „Schreibe den Satz
  `Grüße 'a' "b" $HOME & %PATH%` unverändert in die Datei zitat.txt." Der Satz muss genau so
  ankommen.
- Ein noch nie geöffneter Ordner mit `.mcp.json`: Hermes nennt Ordner, Vertrauen und MCP-Server
  und startet erst nach deinem „Ja", ohne dass ein Dialog hängen bleibt.
- Nachfrage, Freigabe einer Dateiänderung außerhalb des Projekts, „Wie steht die Sitzung?",
  Stoppen, Entfernen: wie §4 und §5.

**Stolpersteine nur unter Windows:**

- `claude` aus npm (`claude.cmd`) startet nicht; vorausgesetzt ist `claude.exe` vom nativen
  Installer, und `add` lehnt einen Windows-Rechner ohne `claude.exe` mit diesem Hinweis ab (k85).
- `claude_with_*`-Wrapper werden auf Windows-Rechnern abgelehnt (k83); UNC-Ordner
  (`\\server\freigabe`) als Eintrag ebenso.
- Zwei Hermes auf denselben Windows-Rechner (etwa Linux-Hermes und Desktop): jedes beurteilt nur
  die Freigabe-Anfragen der Sitzungen, die es selbst gestartet hat (k46); ist das startende Hermes
  zu, antwortet niemand, und die Sitzung wartet nach höchstens 600 s an ihrer eigenen Abfrage.
- `send` meldete im Live-Lauf immer „gesendet", nie die Antwort direkt; sie kam über „Wie steht
  die Sitzung?" (k88). Unter Linux antwortete die Zielsitzung am 2026-12-20 per SendMessage, einmal
  von drei Läufen aber erst nach etwa 60 s, also nach `reply_wait_s`. Die Diagnose für Windows steht im
  Handbuch, Szenario E. Die Boten-Sitzungen bleiben danach einige Minuten in `claude agents`
  gelistet.
- Ein Rechner, der nicht mehr erreichbar ist, füllt das Log mit einem Traceback je Abfrage (k87):
  alte Einträge aus früheren Tests vorher aus `<HERMES_HOME>\claude-code-sessions.yaml` nehmen.
- Hermes nimmt nach dem Start sein eigenes ssh aus PortableGit, nicht `System32\OpenSSH\ssh.exe`
  (k32-Befund). Beide lesen `%USERPROFILE%\.ssh`; im Live-Lauf lief `localhost` über das
  PortableGit-ssh.

**Aufräumen auf dem Windows-Rechner:** `claude agents` zeigt die Sitzungen (`claude stop <id>`,
`claude rm <id>`); Hook-Dateien liegen unter `%USERPROFILE%\.local\state\hermes-claude-code-sessions`,
Vertrauens-Einträge in `%USERPROFILE%\.claude.json`. Für `localhost` eigens eingetragene
Schlüssel wieder aus der Schlüsseldatei nehmen.

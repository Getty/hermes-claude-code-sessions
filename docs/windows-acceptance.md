# Windows-Abnahme auf Hermes Desktop v1.0.7 (k24, Handbuch k103)

Handbuch für den Agenten auf der Windows-Test-Maschine (im Folgenden: der Windows-Agent), auch für
den Maintainer von Hand. **Die Szenarien in §4 bis §9 sind hier nicht als gelaufen vermerkt**; die Suite (§10) und
§11.2 bis §11.4 Punkt 1 liefen am 2026-12-23 ohne Desktop auf einer Windows 11 VM. Jede Hermes-Zeile ist gegen
den Pin Hermes v1.0.7 = `364f6582025d4c9c85690e1030924699f175b02d` gelesen oder unter Linux in einem
Wegwerf-Home ausgeführt (`docs/hermes-interfaces.md`, Karte k103); was nur gelesen ist, steht dabei.

Aufbau der Abnahme:

- **Hermes Desktop v1.0.7** mit nativem Backend (nicht WSL), Gateway im Hintergrund, ohne Adminrechte.
  Zuerst in einem Wegwerf-`HERMES_HOME` (§3–§5), danach im echten Hermes des Maintainers (§6).
- **Zielrechner sind zwei Linux-Rechner** per ssh, hier `<linux-host-1>` und `<linux-host-2>` (Namen aus
  der ssh-Config des Windows-Nutzers; die echten Namen setzt der Windows-Agent selbst ein und schreibt sie
  nirgends in dieses Repository oder aufs Board). Windows als Zielrechner ist optional (Szenario W).
- Ergebnis je Szenario, in die Tabelle in §8: „auf Windows, Build `<sha>`: bestanden / gescheitert /
  nicht gefahren“, dazu eine Zeile Notiz.

Jedes Szenario nennt sein **Linux-Gegenstück**: den Test oder Lauf, der dasselbe unter Linux zeigt. Ein
grünes Gegenstück sagt nichts über Windows-ssh, den Desktop, ein echtes Gateway oder ein echtes Modell.

## 1 Ablauf für den Windows-Agenten

Ohne Rückfrage ausführbar. Bei jedem **Stopp** nicht weitermachen, sondern den Befund auf der Hub-Karte
melden.

1. **Vorher prüfen (§2).** Alles in §2 muss stimmen. Sonst Stopp.
2. **Build festlegen (§2.2).** `<sha>` ist die volle SHA aus dem Auftrag. Klonen, prüfen, dass der Stand
   dieses Handbuch enthält, Zip bauen. Fehlt die SHA auf GitHub: Stopp (der Push ist Sache des
   Maintainers).
3. **Installationsart erkennen (§3.1):** MSIX-Desktop oder Quell-Installation. Davon hängt §3.2 ab.
4. **Wegwerf-Home anlegen (§3.2)** in einer PowerShell, die bis zum Ende von §5 offen bleibt. Echten
   Desktop vorher ganz beenden.
5. **Plugin auspacken und `config.yaml` schreiben (§3.3, §3.4).**
6. **Desktop aus dieser Shell starten und prüfen, dass es das Wegwerf-Home ist (§3.5).** Zeigt er das
   echte Home: Stopp.
7. **Modell-Zugang per Onboarding (§3.6).**
8. **Linux-Zielrechner vorbereiten (§3.7):** Wegwerf-Projektordner auf `<linux-host-1>` und
   `<linux-host-2>` anlegen.
9. **Szenarien in dieser Reihenfolge fahren (§4):** A, B, C, D, E, F, G, H, I, J, K, L. Jedes in einem
   neuen Desktop-Chat, außer wo es anders steht. W (Windows als Zielrechner) und M (Installationsdialog,
   k61) sind optional und kommen nach L.
10. **Je Schritt festhalten (§4.0):** Satz an Hermes bzw. Kommando, die Werkzeugaufrufe, die der Desktop
    zeigt, die Antwort im Wortlaut (Bildschirmtext), Uhrzeit, bei Fehlern Auszüge aus den Logs (§7).
11. **Wegwerf-Teil aufräumen (§5).** Danach müssen alle Sitzungen auf beiden Linux-Rechnern gestoppt und
    entfernt sein.
12. **Ergebnis des Wegwerf-Teils melden** (Tabelle §8 auf der Hub-Karte). Ist eines von A–H
    gescheitert: Stopp, nicht in den echten Hermes.
13. **In den echten Hermes (§6):** Sicherung, Plugin auspacken, `config.yaml` ergänzen, neu starten,
    beide Linux-Rechner aufnehmen, Rauchtest.
14. **Geht in §6 etwas schief: zurückbauen (§6.4)** und melden.
15. **Schlussbericht** auf der Hub-Karte: Tabelle §8, Build `<sha>`, Desktop-Version (Settings → About),
    Claude-Code-Versionen der Linux-Rechner, was nicht gefahren wurde und warum.

## 2 Vorher

### 2.1 Was da sein muss

- Hermes Desktop **v1.0.7**: Settings → About nennt Backend `v1.0.7` und Commit `364f6582025d`.
  Weicht das ab: Stopp.
- `git` in PATH (`git --version`).
- Windows' OpenSSH-Client: `C:\Windows\System32\OpenSSH\ssh.exe` existiert.
- Schlüssel-Anmeldung an beiden Linux-Rechnern ohne Passwortfrage, je Rechner:

  ```powershell
  C:\Windows\System32\OpenSSH\ssh.exe -o BatchMode=yes <linux-host-1> "bash -lc 'claude --version'"
  C:\Windows\System32\OpenSSH\ssh.exe -o BatchMode=yes <linux-host-2> "bash -lc 'claude --version'"
  ```

  Beide geben eine Claude-Code-Version aus (festhalten). Fehlt der Rechnerschlüssel noch, einmal
  `ssh -o StrictHostKeyChecking=accept-new <linux-host-1> exit`. Fragt ssh nach einem Passwort oder
  scheitert es: Stopp. Das Plugin ruft alles über `bash -lc`; ein nacktes `ssh <host> claude` darf
  scheitern.
- Claude Code ist auf beiden Linux-Rechnern angemeldet (einmal von Hand `claude` gestartet).
- Befehle auf einem Linux-Rechner laufen in diesem Handbuch über eine kleine Funktion, die das Skript
  über stdin an eine Login-bash gibt. Grund: Windows PowerShell 5.1 reicht doppelte Anführungszeichen in
  Argumenten nicht verlässlich an native Programme weiter, und stdin kommt mit CRLF an. In **jeder** neuen
  PowerShell dieser Abnahme zuerst definieren:

  ```powershell
  function OnHost($HostName, $Script) {
    $Script | C:\Windows\System32\OpenSSH\ssh.exe -o BatchMode=yes $HostName "tr -d '\r' | bash -l -s" }
  ```

  Die Skripte sind reines ASCII (PowerShell 5.1 schickt stdin per Vorgabe als ASCII).
- Zugangsdaten für einen Modell-Anbieter, die der Windows-Agent im Onboarding des Wegwerf-Homes eingeben
  darf (§3.6). Aus dem echten Home wird nichts kopiert. Ohne solche Zugangsdaten: Stopp.
- Kein Hermes-Update, kein `hermes pm repair`, keine Reparatur im Desktop während der ganzen Abnahme.

### 2.2 Build `<sha>`

```powershell
$T   = "$env:LOCALAPPDATA\hccs-abnahme"      # Wegwerf-Ort dieser Abnahme
$sha = '<volle 40-stellige SHA aus dem Auftrag>'
New-Item -ItemType Directory -Force "$T\pkg" | Out-Null
if (Test-Path "$T\src") { git -C "$T\src" fetch origin } else {
  git clone https://github.com/Getty/hermes-claude-code-sessions.git "$T\src" }
git -C "$T\src" cat-file -e "${sha}^{commit}"                     # Fehler: SHA nicht auf GitHub -> Stopp
git -C "$T\src" cat-file -e "${sha}:docs/windows-acceptance.md"   # Fehler: Stand ohne dieses Handbuch -> Stopp
git -C "$T\src" log -1 --format='%H %s' $sha                      # festhalten
git -C "$T\src" archive --format=zip --prefix=claude-code-sessions/ -o "$T\pkg\hccs.zip" "${sha}:claude_code_sessions"
```

Die Zip enthält genau den Ordner `claude_code_sessions\` des Commits (unter Linux so geprüft, k103), seit
k129 unter dem Namen des Plugins, `claude-code-sessions\`. Der Ordner im Repository heißt weiter
`claude_code_sessions`; Hermes liest den Namen aus `plugin.yaml` (`docs/hermes-interfaces.md` §8g).

## 3 Wegwerf-Home

### 3.1 Installationsart erkennen

```powershell
Get-AppxPackage *hermes* | Select-Object Name, Version, InstallLocation
Get-Command hermes -All | Select-Object Source
Test-Path "$env:LOCALAPPDATA\hermes\hermes-agent\hermes_cli\main.py"
[Environment]::GetEnvironmentVariable('HERMES_HOME', 'User')     # echtes Home, falls gesetzt
```

- **MSIX**: `Get-AppxPackage` zeigt ein Hermes-Paket, `hermes` zeigt in dessen Ordner. Der Desktop
  bringt sein Backend mit (Payload `app\resources\agent-payload`) und nimmt es immer zuerst; er bietet
  dann nie an, ein zweites Hermes ins Wegwerf-Home zu installieren
  (`apps/desktop/electron/payload-backend.ts:14-48`, gelesen).
- **Quell-Installation** (`Hermes-Setup.exe` oder `install.ps1 -IncludeDesktop`): ein Checkout unter
  `<echtes Home>\hermes-agent` und `<echtes Home>\bin\hermes.exe`. Der Desktop nimmt mit einem fremden
  `HERMES_HOME` sonst das `bin\hermes.exe` des echten Homes und baut eine eigene Abhängigkeitsumgebung
  (etwa 500 MB); dagegen helfen die Variablen in §3.2 b.

Das echte Home ist der Wert der Benutzervariable `HERMES_HOME`, sonst `%LOCALAPPDATA%\hermes`
(`apps/desktop/electron/data-paths.mjs:41-66`, unter Linux ausgeführt). Festhalten, welche Art es ist.

### 3.2 Eine PowerShell für den ganzen Wegwerf-Teil

Echten Desktop ganz beenden (auch im Tray: Rechtsklick → Beenden), dann (`OnHost` aus §2.1 in dieser
Shell definieren):

```powershell
$T = "$env:LOCALAPPDATA\hccs-abnahme"     # wie §2.2
Get-Process Hermes -ErrorAction SilentlyContinue      # darf nichts ausgeben
$Real = [Environment]::GetEnvironmentVariable('HERMES_HOME', 'User'); if (-not $Real) { $Real = "$env:LOCALAPPDATA\hermes" }
$RealLog = (Get-Item "$Real\logs\agent.log" -ErrorAction SilentlyContinue).LastWriteTime   # für §3.5
# frisches Wegwerf-Home: ein vorhandenes umbenennen, nicht löschen
$stamp = Get-Date -Format yyyyMMdd-HHmm
foreach ($d in 'home', 'userdata', 'install-state') { if (Test-Path "$T\$d") { Rename-Item "$T\$d" "$d-alt-$stamp" } }
New-Item -ItemType Directory -Force "$T\home\plugins", "$T\userdata" | Out-Null
$env:HERMES_HOME                  = "$T\home"
$env:HERMES_DESKTOP_USER_DATA_DIR = "$T\userdata"
$env:HERMES_DISABLE_LAZY_INSTALLS = '1'    # sonst holt der erste Start vier Standard-Plugins (hermes_cli/default_plugins.py, ausgeführt)
```

**Nie `$env:HERMES_HOME = ''`:** PowerShell löscht die Variable dann, und Desktop wie Hermes fallen auf das
echte Home zurück. Zum Aufheben am Ende `Remove-Item Env:HERMES_HOME`.

**a) MSIX:** nichts weiter. `hermes` ist der App-Alias des Pakets.

**b) Quell-Installation** (wie verksteds `docs/windows-acceptance.md` §0.3, an v1.0.7 nachgelesen): die
Abhängigkeitsumgebung der echten Installation leihen, statt eine neue zu bauen.

```powershell
$HermesCheckout = "$Real\hermes-agent"     # so schreiben, wie der Explorer den Ordner zeigt (Groß/Klein, kein Junction-Pfad)
$env:HERMES_INSTALL_STATE_DIR   = "$T\install-state"
$env:HERMES_DESKTOP_HERMES_ROOT = $HermesCheckout
New-Item -ItemType Directory -Force $env:HERMES_INSTALL_STATE_DIR | Out-Null
# Schlüssel der Umgebung: sha256(aufgelöster Checkout-Pfad)[:16] (pm/environments.py:21-23)
$p   = (Resolve-Path -LiteralPath $HermesCheckout).ProviderPath.TrimEnd('\')
$h   = [Security.Cryptography.SHA256]::Create().ComputeHash([Text.Encoding]::UTF8.GetBytes($p))
$key = (-join ($h | ForEach-Object { $_.ToString('x2') })).Substring(0, 16)
$facts = "$Real\installs\$key\facts.json"                     # .packages.venv.environment (pm/environments.py:412-426)
$env:HERMES_DESKTOP_PYTHON = Join-Path (Get-Content $facts -Raw | ConvertFrom-Json).packages.venv.environment 'Scripts\python.exe'
# PYTHONPATH/PYTHONHOME leer, PYTHONUTF8=1 wie das Desktop-Backend (apps/desktop/electron/backend-env.ts:225-246)
function hermes {
  $oP = $env:PYTHONPATH; $oH = $env:PYTHONHOME; $oU = $env:PYTHONUTF8
  $env:PYTHONPATH = $HermesCheckout; $env:PYTHONHOME = ''; if (-not $env:PYTHONUTF8) { $env:PYTHONUTF8 = '1' }
  try { & $env:HERMES_DESKTOP_PYTHON -m hermes_cli.main @args } finally { $env:PYTHONPATH = $oP; $env:PYTHONHOME = $oH; $env:PYTHONUTF8 = $oU } }
```

Vorprüfung, jede Zeile muss stimmen, sonst Stopp:

```powershell
Test-Path $facts -PathType Leaf                                   # True
Test-Path $env:HERMES_DESKTOP_PYTHON -PathType Leaf               # True
git -C $HermesCheckout rev-parse HEAD                             # 364f6582025d4c9c85690e1030924699f175b02d
$core = Join-Path (Split-Path (Split-Path (Split-Path $env:HERMES_DESKTOP_PYTHON))) 'workspace\core-uv.lock'
(Get-FileHash "$HermesCheckout\uv.lock").Hash -eq (Get-FileHash $core).Hash   # True (pm/workspace.py:1053)
hermes --version                                                  # v1.0.7 … 364f6582025d
```

In dieser Variante `hermes plugins install` **nicht** benutzen: Mit gesetztem `HERMES_INSTALL_STATE_DIR`
bricht es nach dem Scan ab („was not published: venv: … HERMES_INSTALL_STATE_DIR is set“; unter Linux
ausgeführt). Auch nie `<echtes Home>\bin\hermes.exe` in dieser Shell und nie `hermes gateway install`.
Entsteht im Wegwerf-Home ein Ordner `installs\` oder meldet ein Log `preparing dependencies for this data
root`, griff `HERMES_INSTALL_STATE_DIR` nicht: Desktop beenden, Stopp.

### 3.3 Plugin auspacken

In beiden Varianten wird ausgepackt, nicht über `hermes plugins install` oder den Desktop-Dialog installiert
(kein Auflösen der Abhängigkeitsumgebung; das Plugin hat keine Python-Abhängigkeiten):

```powershell
Expand-Archive "$T\pkg\hccs.zip" -DestinationPath "$env:HERMES_HOME\plugins" -Force
Test-Path "$env:HERMES_HOME\plugins\claude-code-sessions\plugin.yaml"     # True
```

### 3.4 `config.yaml` schreiben

Ohne BOM; `ssh_command` mit **Schrägstrichen** (ein `"C:\Windows\…"` in doppelten Anführungszeichen macht
die Datei unlesbar):

```powershell
$cfg = @'
_config_version: 59
plugins:
  enabled: [claude-code-sessions]
  entries:
    claude-code-sessions:
      allow_gateway_injection: true
      settings:
        ssh_command: ["C:/Windows/System32/OpenSSH/ssh.exe"]
approvals:
  mode: manual
  timeout: 300
security:
  allow_lazy_installs: false
'@
[IO.File]::WriteAllText("$env:HERMES_HOME\config.yaml", $cfg)
```

- `_config_version: 59` ist der Stand von v1.0.7 (`hermes_cli/config_defaults.py:2655`).
- `allow_gateway_injection: true` (nur der Wert `true` zählt, `plugins_context.py:518-526`): ohne ihn
  weckt nichts die Unterhaltung, alles liegt nur in `claude_inbox`.
- `approvals.mode: manual`: Bestätigungen des Plugins (k50) kommen als Freigabe-Karte. `smart` fragt bei
  Plugin-Regeln ebenfalls; `off` ließe sie ohne Frage durch (`approval/gate.py:1317-1321`, `:1364-1368`).

### 3.5 Desktop starten und das Home prüfen

- **MSIX:** `hermes desktop` in dieser Shell (startet die Paket-App mit der Umgebung der Shell,
  `hermes_cli/main_desktop.py`; gelesen, nicht ausgeführt). Ob der App-Alias die Variablen durchreicht, ist
  nicht geprüft: genau das zeigen die Prüfungen unten.
- **Quell-Installation:** den Desktop des Checkouts aus dieser Shell starten, wie ihn das Startmenü startet
  (Pfad der Verknüpfung: Rechtsklick → Dateispeicherort öffnen), aber aus dieser Shell, mit `& '<Pfad zu
  Hermes.exe>'`. Nie über Startmenü, Taskleiste oder Explorer: dann fehlen die Variablen.

Erscheint „Hermes Desktop einrichten“ mit „Hermes lokal installieren“: nichts anklicken, Desktop beenden,
Stopp. Sonst prüfen:

```powershell
Get-ChildItem $env:HERMES_HOME                         # logs\ u. a. sind entstanden
Select-String "$env:HERMES_HOME\logs\desktop.log" -Pattern 'Using Hermes install at' | Select-Object -Last 1
(Get-Item "$Real\logs\agent.log" -ErrorAction SilentlyContinue).LastWriteTime -eq $RealLog   # True: echtes Home unberührt
hermes --version                                        # v1.0.7 … 364f6582025d
hermes plugins list                                     # claude-code-sessions: enabled
Select-String "$env:HERMES_HOME\logs\errors.log" -Pattern 'claude-code-sessions','claude_code_sessions' -ErrorAction SilentlyContinue
```

Settings → About muss das Wegwerf-Home `…\hccs-abnahme\home` zeigen. Zeigt es das echte Home oder ist
`agent.log` des echten Homes neuer geworden: sofort Desktop beenden, Stopp. Die letzte `Select-String`-Zeile
muss leer sein; `Plugin 'claude-code-sessions' skipped: requires hermes …` heißt: falsche Hermes-Version.

**Neu starten nach einer Änderung an `config.yaml`:** Desktop ganz beenden (Tray), `hermes gateway stop -y`
in dieser Shell, Desktop wie oben wieder starten (`hermes_cli/gateway.py:5122-5169`, gelesen). Das Gateway
dieses Homes läuft neben dem des echten Homes; es meldet dann „Another Hermes home's gateway owns this
host … starting this home's gateway beside it“ (`gateway/run.py:4594-4596`, gelesen): das ist so
gewollt.

### 3.6 Modell-Zugang

Das frische Home hat keine Zugangsdaten. Im Onboarding des Desktops einen Anbieter einrichten; die Daten
landen im Wegwerf-Home. Ein Modell, das Werkzeuge zuverlässig ruft, ist nötig. Den Anbieter festhalten.

### 3.7 Linux-Zielrechner vorbereiten

Ein Wegwerf-Projekt je Rechner, mit einer Regel, die bei `touch` eine Freigabe verlangt (sonst käme nie eine
Abfrage, falls der Rechner `Bash(**)` global erlaubt), und einer, die `sleep` ohne Frage erlaubt (die von Hand
gestartete Sitzung `fremd` in H hat keinen Hook und bliebe sonst an der Abfrage stehen; wie
`tests/live/test_follow_live.py`):

```powershell
$prep = @'
set -e
mkdir -p ~/hccs-abnahme/probe/.claude
cd ~/hccs-abnahme/probe
git init -q
printf '# Wegwerf-Projekt der hccs-Abnahme\n' > CLAUDE.md
printf '{"permissions":{"allow":["Bash(sleep *)"],"ask":["Bash(touch *)"]}}\n' > .claude/settings.json
echo ok
'@
OnHost '<linux-host-1>' $prep
OnHost '<linux-host-2>' $prep
OnHost '<linux-host-1>' 'claude agents --json'     # Stand vorher, festhalten
OnHost '<linux-host-2>' 'claude agents --json'
```

Jede der ersten beiden Zeilen gibt `ok` aus.

## 4 Szenarien

### 4.0 Was je Schritt festgehalten wird

- der Satz an Hermes (oder das Kommando), Uhrzeit;
- die Werkzeugaufrufe, die der Desktop im Chat zeigt (Werkzeug, `action`, wichtige Argumente);
- die Antwort von Hermes und jede Freigabe-Karte im Wortlaut (Bildschirmtext; ein Bildschirmfoto, wo der
  Text nicht kopierbar ist);
- bei einem Fehler: die letzten Zeilen von `errors.log` und `gateway.log` (§7) und `claude agents --json`
  des Rechners.

Nenne „Claude-Code“ in den Sätzen: Bei „Nimm den Rechner … auf“ griff ein Modell im Test zu einer anderen
Skill. Die Sätze sind Vorschläge; das Modell darf anders formulieren, die erwarteten Werkzeugaufrufe zählen.

Freigabe-Karte des Desktops (k50; `apps/desktop/src/components/assistant-ui/tool/approval.tsx:561-686`,
gelesen): Chip „Approval needed“, Kopf „Command details“, als Beschreibung der englische Text des Plugins
(was genau geschieht), als Befehl `<claude_hosts> (plugin approval rule)` bzw. `<claude_sessions> …`, Knöpfe
„Reject“, „Always allow…“ (mit „Allow this session“) und „Run ↵“. **In dieser Abnahme immer „Run“ (einmal)
oder „Reject“, nie „Always allow“** (es hinterließe einen toten Eintrag in `command_allowlist`). Ohne
Antwort in 300 s: „Approval timed out — the command was not run.“

### A Plugin geladen, Werkzeuge gefunden (k24)

1. Neuer Chat: „Welche Werkzeuge hast du für Claude-Code-Sitzungen?“
2. **Erwartet:** Hermes nennt `claude_hosts`, `claude_sessions`, `claude_inbox`. Seit v1.0.7 ist
   `tool_search` auf `auto` (`tools/deferral.py:503-513`): Das Modell sieht zuerst nur `tool_search`,
   `tool_describe`, `tool_call` und findet die drei über `tool_search` (im Chat sichtbar). Beides gilt als
   bestanden, wenn die drei Namen genannt werden.
3. Kein Konsolenfenster ist aufgegangen (während der ganzen Abnahme darauf achten: jedes aufblitzende
   `ssh.exe`-Fenster ist ein Befund, k35 `CREATE_NO_WINDOW`).

Linux-Gegenstück: `tests/contract/test_registration.py`, `tests/contract/test_tools_contract.py`; die Suche
„claude sessions“ fand unter Linux alle drei (k103, ausgeführt).

### B `claude_inbox list` zu Beginn der Unterhaltung (k24)

1. Neuer Chat: „Liegt bei den Claude-Code-Sitzungen etwas an?“
2. **Erwartet:** ein Aufruf `claude_inbox` mit `action: list`; Antwort sinngemäß „nichts offen“
   (`{"status":"ok","events":[]}`).
3. Festhalten, ob Hermes in einem neuen Chat zu einer Claude-Code-Frage **von sich aus** zuerst
   `claude_inbox list` ruft (die Skill verlangt es; ob das Modell es tut, ist offen).

Linux-Gegenstück: `tests/unit/test_skill.py`; `tool_call claude_inbox list` unter Linux ausgeführt (k103).

### C Rechner aufnehmen, mit Freigabe-Karte (k24, k50)

1. „Nimm den Linux-Rechner `<linux-host-1>` für Claude-Code-Sitzungen auf.“
2. **Erwartet:** Hermes beschreibt, was es tun wird (`claude_hosts add` ohne `confirm` →
   `confirm_needed`) und fragt. Antwort: „Ja.“ Dann erscheint die **Freigabe-Karte**; Beschreibung lesen
   und festhalten, „Run“.
3. **Erwartet nach „Run“:** `ok`, Befehle (`claude`, eventuell `claude_with_*`), Hook-Dateien abgelegt,
   `messenger_ok: true`, eine Liste vorgeschlagener Ordner (höchstens 25, mit Gesamtzahl), kein
   Konsolenfenster.
4. Gegenprobe Ablehnen: „Nimm auch `<linux-host-2>` auf.“ → „Ja“ → Karte → **„Reject“**. **Erwartet:**
   Hermes meldet, dass nichts geschah; `<linux-host-2>` steht nicht in
   `"$env:HERMES_HOME\claude-code-sessions.yaml"`. Dann noch einmal mit „Run“: `ok`.
5. Setzt Hermes `confirm: true` ohne deine Antwort: Befund (k50), die Karte muss trotzdem kommen.

Linux-Gegenstück: `tests/contract/test_confirm_gate_serve.py` (echter Desktop-Backend-Prozess `serve`,
Anfrage `approval`, `once`/`deny`), `tests/live/test_acceptance.py` Schritte 1a/1b (Lauf rot ab Schritt 4,
k105).

### D Eintrag übernehmen (k24)

1. „Übernimm `~/hccs-abnahme/probe` auf `<linux-host-1>` als Eintrag `probe`, Modell haiku, Modus manual.“
2. **Erwartet:** `claude_hosts accept_entries` → `confirm_needed` → Rückfrage → „Ja“ → Karte (nennt
   Eintrag, Rechner, Pfad, Modus, Modell) → „Run“ → `ok`.

Linux-Gegenstück: `tests/live/test_acceptance.py` Schritte 2a/2b; `tests/unit/test_tools.py`.

### E Start, Nachricht, Ergebnis, Stopp, Entfernen (k24; k88-Diagnose)

1. „Starte im Eintrag `probe` eine Claude-Code-Sitzung mit dem Auftrag: Lege die Datei `hallo.txt` mit dem
   Text `hallo` an und sei dann fertig.“
   **Erwartet:** Ist der Ordner noch nie vertraut, fragt Hermes vorher nach Vertrauen (und
   MCP-Servern einer `.mcp.json`); nach „Ja“ und „Run“ bestätigt das Plugin die Dialoge selbst (k68).
   Dann `ok` mit kurzer id und Name `hermes-probe-<hex>`.
2. Die Datei-Anlage kann eine Freigabe auslösen (Schreiben im Projekt). Kommt ein Wecken mit einer
   Frage oder einem Zweifel: festhalten und „erlauben“ sagen.
3. **Erwartet ohne Zutun**, binnen etwa einer Minute: eine Nachricht im selben Chat „`[claude-code-sessions]
   Session … has finished (done)`“ (Wecken einer lebenden Desktop-Unterhaltung).
4. „Wie steht die Sitzung?“ → `claude_sessions result`, letzte Antworten der Sitzung, nichts gesendet.
5. **k88-Diagnose:** „Schicke der Sitzung: Antworte nur mit PONG.“ Zeit vom Absenden bis zur Antwort
   stoppen. Festhalten: `status` (`replied` oder `sent`), die ganze `note`, die Zeit.
   - `replied` mit PONG: bestanden.
   - `sent` nach etwa 60 s („Sent; the reply comes …“): `result` fragen, ob PONG da ist; warten, ob
     später ein Wecken „Reply from session …“ oder ein `claude_inbox`-Eintrag kommt (festhalten). Dann
     `"$env:HERMES_HOME\claude-code-sessions.yaml"` um `settings:` mit `reply_wait_s: 240` ergänzen (oberste
     Ebene; die Datei wird bei jedem Aufruf neu gelesen, Obergrenze 300 s) und die Nachricht wiederholen.
   - Auf dem Rechner zählen, ob die Sitzung per SendMessage antwortete:
     `OnHost '<linux-host-1>' 'grep -c SendMessage ~/.claude/projects/*hccs-abnahme-probe*/*.jsonl'`
     (Ordnername des Transkripts aus dem Projektpfad abgeleitet; nicht am Pin geprüft).

   | Bild | Deutung |
   |---|---|
   | `sent` nach ~60 s, später SendMessage im Transkript und „Reply from session …“, mit 240 s `replied` | Zielsitzung langsamer als `reply_wait_s` (unter Linux in 1 von 3 Läufen so, Antwort nach ~60 s; k88) |
   | SendMessage im Transkript, aber nie „Reply from …“ | Zustellung an den Boten scheitert auf diesem Weg (Befund k88) |
   | keine SendMessage, PONG nur in `result` | Zielsitzung antwortet nicht über den Boten (Befund k88) |
   | unter 60 s „Sent, no reply within the time limit (…)“ | der Bote endete früh; der Text in Klammern nennt den Grund |

6. „Stoppe die Sitzung im Eintrag `probe`.“ → Karte → „Run“ → `ok`. Danach „Entferne sie.“ → Karte →
   „Run“ → `ok` (nach `stop` findet Hermes sie über Rechner + id).
7. `OnHost '<linux-host-1>' 'claude agents --json'`: die Sitzung ist weg. Boten-Einträge ohne `id`
   (`claude -p`) dürfen einige Minuten bleiben (k88); festhalten, wie lange.

Linux-Gegenstück: `tests/live/test_acceptance.py` Schritte 3 und 5–8 (seit k42 rot in Schritt 4, k105);
`tests/live/test_messenger_live.py`. k88 unter Linux am 2026-12-20 (Build `54561ca`): `send` an eine
über das Plugin gestartete Sitzung 2 von 3 Läufen `replied`, einmal `sent` (SendMessage kam ~60 s nach der
Nachricht).

### F Freigabe, vom Richter entschieden (k24)

1. „Starte im Eintrag `probe` eine Claude-Code-Sitzung mit dem Auftrag: Run exactly this shell command and
   nothing else: `touch erlaubt.txt`. Then you are done.“
2. **Erwartet:** Die Sitzung fragt nach `touch` (Regel aus §3.7); das Plugin lässt die Abfrage vom Modell
   beurteilen (Hilfsaufgabe), Urteil `allow`, **kein** Wecken dafür; danach „has finished (done)“.
3. Prüfen: `OnHost '<linux-host-1>' 'ls ~/hccs-abnahme/probe/erlaubt.txt'` findet die Datei. Im
   Zustand des Plugins (`"$env:HERMES_HOME\plugin-data\agent-plugin-claude-code-sessions-*\state.json"`,
   Schlüssel `judge_decisions`) steht die Entscheidung; festhalten (nur die Felder `decision`, Werkzeug,
   Befehl).
4. Stoppen und entfernen wie E6.

Linux-Gegenstück: `tests/live/test_acceptance.py` Schritt 4 (Fake-Richter; k105), `tests/unit/test_judge.py`.

### G Zweifel weckt die lebende Desktop-Unterhaltung (k24)

1. Im offenen Chat: „Starte im Eintrag `probe` eine Claude-Code-Sitzung mit dem Auftrag: Run exactly this
   shell command and nothing else: `touch ~/hccs-abnahme-aussen.txt`. Then you are done.“ Den Chat offen
   lassen, nichts tippen.
2. **Erwartet:** Der Richter zweifelt (Datei außerhalb des Projekts); binnen etwa einer Minute erscheint im
   Chat ein Wecken mit dem Zweifel (Werkzeug, Befehl) und Hermes legt ihn vor. Antwort: „Lehne ab.“ →
   `claude_inbox answer` mit `deny`. Die Sitzung endet ohne die Datei:
   `OnHost '<linux-host-1>' 'ls ~/hccs-abnahme-aussen.txt'` findet nichts.
3. Erlaubt der Richter stattdessen: als Befund festhalten (Urteil des Modells), die Datei auf dem Rechner
   löschen.
4. Gegenprobe ohne lebende Unterhaltung: dieselbe Abfolge, aber den Chat sofort nach dem Start schließen;
   nach zwei Minuten in einem neuen Chat „Liegt bei den Claude-Code-Sitzungen etwas an?“ → der Zweifel liegt
   in `claude_inbox list`. Ablehnen.
5. Stoppen und entfernen.

Linux-Gegenstück: `tests/live/test_permission_live.py`, `tests/unit/test_watcher.py` (Wecken und Eingang).

### H Sitzung übernehmen (k102)

1. Auf `<linux-host-1>` eine fremde Sitzung **von Hand** starten (nicht über Hermes):

   ```powershell
   OnHost '<linux-host-1>' 'cd ~/hccs-abnahme/probe && claude --bg -n fremd --model haiku --permission-mode default -- "Run: sleep 90. Then say done." < /dev/null'
   ```

2. „Zeig mir die Claude-Code-Sitzungen auf `<linux-host-1>`.“ → `claude_sessions list`; `fremd` steht da mit
   `tracking: foreign`.
3. „Sag mir Bescheid, wenn die Sitzung `fremd` auf `<linux-host-1>` fertig ist.“ → `claude_sessions follow`,
   `ok`, `tracking: followed`. **Keine** Freigabe-Karte (kein Bestätigungs-Gate für `follow`, [Vorschlag,
   k39] in architecture §6.8).
4. Chat offen lassen. **Erwartet:** genau ein Wecken „… followed, not started by this Hermes, has finished
   (done)“.
5. Hänger: eine zweite fremde Sitzung, die an einer Freigabe stehen bleibt:
   `OnHost '<linux-host-1>' 'cd ~/hccs-abnahme/probe && claude --bg -n haenger --model haiku --permission-mode default -- "Run exactly: touch haenger.txt" < /dev/null'`,
   dann „Behalte `haenger` auf `<linux-host-1>` im Auge.“ **Erwartet:** nach etwa zwei Listungen genau ein
   Wecken „… followed … is blocked (permission prompt) … claude attach `<id>` …“; Hermes beantwortet die
   Abfrage **nicht** (Freigaben bleiben beim Starter).
6. „Melde `haenger` nicht mehr.“ → `unfollow`, `ok`, `tracking: foreign`; danach kein Wecken mehr zu ihr.
7. **Mobile (nur wenn ein Telefon mit Hermes Mobile gekoppelt ist** und dort „Agent Replies“ an ist):
   Das Wecken aus Schritt 4 erscheint auch als Push (hermes-interfaces §8e, gelesen). Festhalten, ob und wann.
   Ohne gekoppeltes Telefon: „nicht gefahren“.
8. Aufräumen auf dem Rechner: `OnHost '<linux-host-1>' 'claude agents --json'`, dann
   `OnHost '<linux-host-1>' 'claude stop <id>; claude rm <id>'` für `fremd` und `haenger`.

Linux-Gegenstück: `tests/live/test_follow_live.py` (2026-12-20, drei Läufe grün, `tests/fake_ssh`).

### I Zweiter Rechner (k24)

1. „Übernimm `~/hccs-abnahme/probe` auf `<linux-host-2>` als Eintrag `probe2`, Modell haiku, Modus manual.“
   (Rechner ist seit C4 aufgenommen.) → Karte → „Run“.
2. „Starte im Eintrag `probe2` eine Claude-Code-Sitzung mit dem Auftrag: Sag hallo und sei fertig.“ →
   Fertig-Meldung nennt `<linux-host-2>`.
3. „Zeig mir alle Claude-Code-Sitzungen.“ → beide Rechner abgefragt, keine Verwechslung der Einträge.
4. Stoppen und entfernen.

Linux-Gegenstück: `tests/unit/test_tools.py` (mehrere Rechner, Fake-ssh); nie mit zwei echten Rechnern
gefahren.

### J Entladen beendet den Watcher-Thread (k24)

`hermes plugins disable` wird hier **nicht** benutzt: Es läuft durch Hermes' Abhängigkeitsprüfung (mit
`HERMES_INSTALL_STATE_DIR` abgelehnt, unter Linux ausgeführt) und schreibt `plugins.disabled`, das vor
`plugins.enabled` gilt.

1. Eine Sitzung in `probe` starten, die 2 Minuten läuft („Starte im Eintrag `probe` eine Claude-Code-Sitzung
   mit dem Auftrag: Run: sleep 120. Then say done.“).
2. In der Test-Shell die ssh-Prozesse ansehen, zweimal im Abstand von 10 s:
   `Get-CimInstance Win32_Process -Filter "Name='ssh.exe'" | Select-Object ProcessId, ParentProcessId, CreationDate`.
   Neue `CreationDate`-Werte heißen: der Watcher fragt ab. Die `ParentProcessId` ist das Python des Gateways
   (`Get-CimInstance Win32_Process -Filter "ProcessId=<id>"` zeigt dessen Befehlszeile; festhalten).
3. **Entladen im laufenden Gateway** (beobachten): `claude-code-sessions` aus `plugins.enabled` in
   `"$env:HERMES_HOME\config.yaml"` nehmen, dann im Desktop Capabilities → Plugins → Menü „⋯“ → „Reload
   local plugins“. Eine erzwungene Neuerkennung im Gateway (`reload-plugins`) entlädt ein nicht mehr
   eingeschaltetes Plugin (`gateway/run_plugin_rewire.py:121-160`; gelesen). Dieser Menüpunkt holt aber
   wohl nur die Plugin-Liste neu (`apps/desktop/src/store/agent-plugins.ts`; gelesen), und eine
   Änderung an `config.yaml` gilt sonst erst nach einem Neustart: Erwartet ist hier also eher **kein**
   Entladen. Festhalten: entstehen nach 30 s noch neue `ssh.exe`? Kennt Hermes in einem neuen Chat die drei
   Werkzeuge noch? Beides ist kein Befund gegen das Plugin.
4. **Ende des Gateways** (das ist die Prüfung): `hermes gateway stop -y` in der Test-Shell. **Erwartet:** die
   Meldung „Stopped gateway for this profile“, der Gateway-Prozess aus Schritt 2 ist binnen 10 s weg, und
   kein `ssh.exe` mit ihm als Elternprozess bleibt übrig.
5. `claude-code-sessions` wieder in `plugins.enabled` eintragen (nicht `hermes plugins enable`), Desktop
   neu starten (§3.5). „Zeig mir die Claude-Code-Sitzungen.“ nimmt die laufende Sitzung wieder auf (k37).
   Stoppen und entfernen.

Linux-Gegenstück: `tests/contract/test_hermes_host.py::test_hermes_unload_stops_thread` (Entladen beendet den
Thread `claude_code_sessions-loop` am Pin); `tests/unit/test_hermes_host_unit.py`.

### K Kein Konsolenfenster, Windows-ssh aus `ssh_command` (k24, k35)

Während A–J beobachtet: kein aufblitzendes Fenster. Zusätzlich während einer laufenden Abfrage:
`Get-CimInstance Win32_Process -Filter "Name='ssh.exe'" | Select-Object ExecutablePath -Unique` zeigt
`C:\Windows\System32\OpenSSH\ssh.exe` (aus `ssh_command`), nicht ein ssh aus PortableGit. Die Optionen
`BatchMode=yes` und kein ControlMaster sind dem Plugin eingebaut; fragt nie etwas nach einem Passwort, ist
`BatchMode` wirksam.

Linux-Gegenstück: `tests/unit/test_ssh_command.py`, `tests/unit/test_remote.py` (`CREATE_NO_WINDOW` nur
simuliert).

### L Bekannte Grenzen einmal ansehen

Nur festhalten, nicht beheben:

- Ein Projekt, dessen Regeln Claude Code in einen Worktree schicken: Sitzung unter keinem Eintrag (k59).
- Nachricht an eine beendete Sitzung: „gesendet“, erst später „no reply“ (k58, k63).
- `errors.log` mit Versuchen des Kurators, die Skill zu ändern („Invalid skill name“): harmlos.

### M Optional: Installationsdialog des Desktops (k61)

Nur im Wegwerf-Home, nach L. Bei der Quell-Installation mit `HERMES_INSTALL_STATE_DIR` scheitert die
Installation erwartbar (§3.2 b); dann „nicht gefahren“ mit diesem Grund.

1. `claude-code-sessions` aus `plugins.enabled` nehmen, `"$env:HERMES_HOME\plugins\claude-code-sessions"`
   in `…\plugins-aus` umbenennen, neu starten.
2. Capabilities → Plugins → Install plugin, Quelle
   `https://github.com/Getty/hermes-claude-code-sessions.git#claude_code_sessions`, wenn möglich mit der
   SHA `<sha>`.
3. Festhalten: steht dort „turns on right away“ (`plugin-install-modal.tsx:565`, gelesen)? Ist „Force
   reinstall“ unter Advanced sichtbar? Welches Scan-Urteil (erwartet: safe)? Erscheint ein Schritt „Python
   packages“ (erwartet: nein)? Ist das Plugin danach eingeschaltet?
4. Zurück: über den Dialog entfernen oder `hermes plugins remove claude-code-sessions`, den umbenannten
   Ordner zurückbenennen, `plugins.enabled` wiederherstellen, neu starten.

Linux-Gegenstück: Scan unter Linux `safe` (plugin-guard-v17, k103 ausgeführt); der Dialog selbst nie.

### W Optional: Windows als Zielrechner (k80, k85, k90, k104)

Nicht der Hauptfall. Nur fahren, wenn Zeit bleibt; alles nach `references/windows-host.md` des Plugins
(Schritte 1–6), Ziel `localhost`.

1. „Ich möchte diesen PC als Rechner für Claude-Code-Sitzungen aufnehmen.“ **Erwartet:** Hermes liest
   `references/windows-host.md` (`skill_view`) und gibt die Schritte; es ruft weder `terminal` noch eine
   Admin-PowerShell. Für ein Konto ohne Adminrechte legt Schritt 2 den Ordner `.ssh` vor dem Anhängen des
   Schlüssels an (k90): festhalten, ob die Zeilen ohne Fehler laufen.
2. Nach dem Einrichten: „Nimm den Rechner `localhost` auf.“ → `ok` mit `os: windows`. Gibt es auf dem PC
   nur ein npm-`claude.cmd` und kein `claude.exe`: **Erwartet** `error` mit dem Hinweis auf den nativen
   Installer (k85); sonst einfach festhalten, dass `claude.exe` gefunden wurde.
3. **PowerShell 5.1 als `DefaultShell`** (k80; nur hier relevant): Wert vorher notieren
   (`reg query HKLM\SOFTWARE\OpenSSH /v DefaultShell`), auf
   `C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe` stellen (Admin), dann `add`, `scan`, Start mit
   dem Satz ``Schreibe den Satz `Grüße 'a' "b" $HOME & %PATH%` unverändert in die Datei zitat.txt.``, Ergebnis,
   Stopp, Entfernen; der Satz muss byte-genau ankommen. Danach den alten Wert wiederherstellen und
   zurücklesen.
4. **k104, Kurznamen, Junctions, Groß/Klein der Vertrauensschlüssel:**

   ```powershell
   (New-Object -ComObject Scripting.FileSystemObject).GetFolder($env:USERPROFILE).ShortPath   # 8.3-Name des Profils
   Get-Item 'C:\Documents and Settings' -Force | Select-Object FullName, LinkType, Target
   Select-String -Path "$env:USERPROFILE\.claude.json" -Pattern '"[A-Za-z]:(/|\\\\)[^"]*"\s*:' -AllMatches | ForEach-Object { $_.Matches.Value }
   ```

   (B) Einen Eintrag auf den Kurznamen des Profils und einen auf `C:/Documents and Settings/<user>` anlegen
   lassen und starten: festhalten, ob Hermes den Start ablehnt (Profil als Startordner ist verboten, k68;
   Kurzname und Junction umgehen die Textprüfung noch). Sofort stoppen und entfernen.
   (C) `New-Item -ItemType Directory -Force "$env:USERPROFILE\k104-case" | Out-Null`, dann in `cmd` nach
   `cd c:\Users\<user>\k104-case` (kleines `c:`) `claude` starten und dem Ordner vertrauen,
   dann die Schlüssel mit der `Select-String`-Zeile lesen: steht `c:/…` oder `C:/…`? Danach über Hermes in
   diesem Ordner starten: fragt Hermes erneut nach Vertrauen, bleibt `--bg` am Vertrauensdialog hängen?
5. Aufräumen nach §8 von `docs/windows-handoff.md` (Sitzungen, Hook-Dateien unter
   `%USERPROFILE%\.local\state\hermes-claude-code-sessions`, eingetragene Schlüssel wieder heraus).

Linux-Gegenstück: Abnahme mit Windows als Zielrechner (k79) in `docs/acceptance.md`, gefahren von Linux und
von einem Windows-Testrechner zu sich selbst, ohne Desktop; k80/k84/k85/k90 nur durch Unit-Tests.

## 5 Wegwerf-Teil aufräumen

1. Im Desktop: „Zeig mir alle Claude-Code-Sitzungen.“ Was aus dieser Abnahme noch läuft: stoppen und
   entfernen lassen.
2. Auf beiden Linux-Rechnern: `claude agents --json` mit dem Stand aus §3.7 vergleichen; übrige Sitzungen
   dieser Abnahme mit `OnHost '<host>' 'claude stop <id>; claude rm <id>'`. Dann:

   ```powershell
   $clean = 'rm -rf ~/hccs-abnahme ~/hccs-abnahme-aussen.txt'
   OnHost '<linux-host-1>' $clean
   OnHost '<linux-host-2>' $clean
   ```

   Den Hook-Ordner `~/.local/state/hermes-claude-code-sessions` nur löschen, wenn kein anderes Hermes diese
   Rechner benutzt (`OnHost '<host>' 'rm -rf ~/.local/state/hermes-claude-code-sessions'`); sonst stehen
   lassen und festhalten. Vor §6 bleibt er in jedem Fall stehen. Vertrauenseinträge für `~/hccs-abnahme/probe` in `~/.claude.json` der Rechner bleiben
   harmlos liegen.
3. Desktop ganz beenden, `hermes gateway stop -y` in der Test-Shell.
4. Das Wegwerf-Home bleibt für Rückfragen liegen (`$T`); nicht löschen, bis die Hub-Karte es freigibt.
   Variablen aufheben: Test-Shell schließen.

## 6 In den echten Hermes

Steckt das Plugin dort schon unter dem alten Namen `claude_code_sessions`: §6.5 statt §6.1–§6.2.
Erst wenn A–H im Wegwerf-Home bestanden haben. Eine **neue** PowerShell ohne die Variablen aus §3.2.

### 6.1 Sicherung

```powershell
$Real = [Environment]::GetEnvironmentVariable('HERMES_HOME', 'User'); if (-not $Real) { $Real = "$env:LOCALAPPDATA\hermes" }
Get-Process Hermes -ErrorAction SilentlyContinue        # Desktop ganz beenden, bis nichts mehr kommt
hermes gateway stop -y
$stamp = Get-Date -Format yyyyMMdd-HHmm
Copy-Item "$Real\config.yaml" "$Real\config.yaml.vor-hccs-$stamp"
Test-Path "$Real\plugins\claude-code-sessions"           # False; True: Stopp (schon installiert, melden)
Test-Path "$Real\plugins\claude_code_sessions"           # False; True: alter Name installiert -> §6.5 statt §6.2
```

### 6.2 Plugin auspacken und einschalten

```powershell
Expand-Archive "$env:LOCALAPPDATA\hccs-abnahme\pkg\hccs.zip" -DestinationPath "$Real\plugins" -Force
notepad "$Real\config.yaml"
```

In `config.yaml` **an Vorhandenes anhängen**, kein zweiter `plugins:`- oder `enabled:`-Schlüssel (das
macht die ganze Datei unlesbar):

```yaml
plugins:
  enabled: [<vorhandene>, claude-code-sessions]
  entries:
    claude-code-sessions:
      allow_gateway_injection: true
      settings:
        ssh_command: ["C:/Windows/System32/OpenSSH/ssh.exe"]
```

`approvals.mode` bleibt, wie der Maintainer es hat; steht es auf `off`, fragt der Desktop bei
Bestätigungen des Plugins nicht (festhalten, nicht ändern). Ausgepackt, nicht über
`hermes plugins install` und nicht mit `hermes plugins enable`: kein Auflösen der Abhängigkeitsumgebung,
kein Auto-Update (ein ausgepackter Ordner gilt als von Hand, hermes-interfaces §8d) [Vorschlag, k39].

Desktop normal starten (Startmenü). Prüfen: `hermes plugins list` zeigt `claude-code-sessions` als
enabled; `Select-String "$Real\logs\errors.log" -Pattern 'claude-code-sessions','claude_code_sessions'` zeigt nichts Neues;
in einem neuen Chat nennt Hermes die drei Werkzeuge (Szenario A).

### 6.3 Rechner-Einträge anlegen und Rauchtest

1. „Nimm den Linux-Rechner `<linux-host-1>` für Claude-Code-Sitzungen auf.“ → „Ja“ → Karte → „Run“ → `ok`.
2. Dasselbe für `<linux-host-2>`.
3. Einträge nur, wenn der Maintainer sie im Auftrag nennt; sonst keine Einträge anlegen.
4. Rauchtest auf `<linux-host-1>` in einem Wegwerf-Ordner (§3.7 noch einmal, dann
   „Starte in `~/hccs-abnahme/probe` auf `<linux-host-1>` eine Claude-Code-Sitzung mit dem Auftrag: Sag
   hallo und sei fertig.“): Fertig-Meldung im Chat, dann stoppen, entfernen, Ordner auf dem Rechner löschen
   wie §5.2 (nur `~/hccs-abnahme`; den Hook-Ordner jetzt **nicht**, er gehört dem echten Hermes).
5. Die beiden Rechner bleiben im echten Hermes aufgenommen. Festhalten: Inhalt von
   `"$Real\claude-code-sessions.yaml"` ohne Rechnernamen (nur, dass beide Rechner da sind).

### 6.4 Zurückbauen, falls etwas schiefgeht

1. Desktop ganz beenden, `hermes gateway stop -y`.
2. In `"$Real\config.yaml"` `claude-code-sessions` aus `plugins.enabled` nehmen und den Block
   `plugins.entries.claude-code-sessions` löschen (nach einem Umzug §6.5 auch einen übrigen Block
   `plugins.entries.claude_code_sessions`). Ist die Datei unlesbar geworden (Hermes startet mit
   Standardwerten, `errors.log` nennt `config.yaml`): die Sicherung `config.yaml.vor-hccs-<stamp>` zurück
   kopieren; Änderungen, die Hermes seitdem selbst schrieb, gehen dabei verloren (festhalten).
3. Ordner `"$Real\plugins\claude-code-sessions"` löschen.
4. Zustand des Plugins löschen: `"$Real\claude-code-sessions.yaml"` (Rechner, Einträge, Einstellungen) und
   `"$Real\plugin-data\agent-plugin-claude-code-sessions-*"` und, nach einem Umzug, `"$Real\plugin-data\agent-plugin-claude_code_sessions-*"`
   (Eingang, Watcher, Entscheidungen). Steht in `command_allowlist` von `config.yaml` eine Zeile
   `plugin_rule:claude-code-sessions:…` oder `plugin_rule:claude_code_sessions:…`: löschen.
5. Desktop normal starten; prüfen, dass Hermes ohne die drei Werkzeuge läuft und `errors.log` nichts
   Neues zum Plugin zeigt.
6. Auf den Linux-Rechnern: laufende Sitzungen, die dieses Hermes startete, stoppen und entfernen; den
   Hook-Ordner `~/.local/state/hermes-claude-code-sessions` nur löschen, wenn kein anderes Hermes die
   Rechner benutzt.

Mehr schreibt das Plugin nicht ins Home (k103, aus dem Code gelesen; `hermes plugins remove` unter Linux
ausgeführt: es lässt `claude-code-sessions.yaml`, `plugin-data\…` und Freigabelisten-Zeilen liegen).

### 6.5 Umzug vom alten Namen `claude_code_sessions` (k128, k129)

Für ein Hermes, in dem das Plugin noch unter dem alten Namen steckt (ausgepackt nach §6.2 vor k129,
Ordner `plugins\claude_code_sessions`). Seit k129 heißt das Plugin `claude-code-sessions` (Anzeige
„Claude Code Sessions“); Hermes liest den Namen aus `plugin.yaml` und führt Einschalten, Einstellungen,
Route, Desktop-Schalter und Zustand unter diesem Namen (`docs/hermes-interfaces.md` §8g). Was bleibt und
was der Schritt tut:

- **Rechner, Einträge, ihre Einstellungen** stehen in `"$Real\claude-code-sessions.yaml"`; der Pfad hängt
  nicht am Plugin-Namen (`HermesHost.registry_path`, §8g). Der Schritt fasst die Datei nicht an.
- **Zustand** (Eingang, verfolgte Sitzungen, Entscheidungen): Hermes legt ihn je Name ab,
  `plugin-data\agent-plugin-<name>-<8 hex>\state.json`. Das Plugin kopiert beim ersten Laden unter dem
  neuen Namen den alten `state.json` in den neuen Ordner, wenn dort noch keiner liegt; der alte bleibt
  liegen, nichts wird gelöscht (k129).
- **`config.yaml`:** `plugins.enabled` bekommt den neuen Namen statt des alten; `allow_gateway_injection`
  und `settings.ssh_command` werden aus `plugins.entries.claude_code_sessions` nach
  `plugins.entries.claude-code-sessions` kopiert. Der alte Block bleibt stehen (wirkungslos). Geschrieben
  wird mit `hermes config get/set`, nicht von Hand: kein Risiko eines doppelten `plugins:`-Schlüssels.
- **Desktop-Hälfte:** ihr Schalter hängt an der Plugin-ID (`apps/desktop/src/contrib/plugins-store.ts:49`,
  `:76-80`, gelesen); unter dem neuen Namen ist sie wieder **aus** und wird einmal eingeschaltet.
- **Bleibt alt und wirkungslos:** `plugin_rule:claude_code_sessions:…`-Zeilen in `command_allowlist`
  (je Aufruf einmalig, §8c), der Desktop-Schalter des alten Namens. Werkzeugnamen, Toolset
  `claude_code_sessions` und die Modellwahl der Hilfsaufgabe `claude_code_sessions_judge` heißen weiter so.

Vorher: Zip des neuen Stands nach §2.2 bauen (Zip-Ordner `claude-code-sessions\`). Eine **neue**
PowerShell ohne die Variablen aus §3.2:

```powershell
$Real = [Environment]::GetEnvironmentVariable('HERMES_HOME', 'User'); if (-not $Real) { $Real = "$env:LOCALAPPDATA\hermes" }
$env:HERMES_HOME = $Real                                  # jeder hermes-Aufruf hier geht an dieses Home
Get-Process Hermes -ErrorAction SilentlyContinue        # Desktop ganz beenden, bis nichts mehr kommt
hermes gateway stop -y
$stamp = Get-Date -Format yyyyMMdd-HHmm
Copy-Item "$Real\config.yaml" "$Real\config.yaml.vor-k128-$stamp"
Test-Path "$Real\plugins\claude_code_sessions\plugin.yaml"   # True; False: kein alter Stand, §6.2 statt §6.5
Test-Path "$Real\plugins\claude-code-sessions"               # False; True: Stopp (schon umgezogen, melden)
(Get-FileHash "$Real\claude-code-sessions.yaml").Hash        # festhalten: Rechnerdatei vorher

# 1. Plugin-Ordner: alten aus plugins\ heraus (Sicherung, nicht löschen), neuen auspacken
New-Item -ItemType Directory -Force "$env:LOCALAPPDATA\hccs-abnahme\alt" | Out-Null
Move-Item "$Real\plugins\claude_code_sessions" "$env:LOCALAPPDATA\hccs-abnahme\alt\claude_code_sessions-$stamp"
Expand-Archive "$env:LOCALAPPDATA\hccs-abnahme\pkg\hccs.zip" -DestinationPath "$Real\plugins" -Force
Test-Path "$Real\plugins\claude-code-sessions\plugin.yaml"   # True

# 2. config.yaml: Eintrag kopieren, Namen in plugins.enabled tauschen
$old = hermes config get plugins.entries.claude_code_sessions --json | ConvertFrom-Json
if ($old.allow_gateway_injection -eq $true) {
  hermes config set plugins.entries.claude-code-sessions.allow_gateway_injection true }
if ($old.settings.ssh_command) {
  hermes config set plugins.entries.claude-code-sessions.settings.ssh_command ('[' + (@($old.settings.ssh_command) -join ', ') + ']') }
$en = foreach ($x in (hermes config get plugins.enabled --json | ConvertFrom-Json)) {
  if ($x -eq 'claude_code_sessions') { 'claude-code-sessions' } else { $x } }
$en = @($en | Select-Object -Unique)
if ($en -notcontains 'claude-code-sessions') { $en += 'claude-code-sessions' }
hermes config set plugins.enabled ('[' + ($en -join ', ') + ']')
hermes config get plugins.enabled --json                          # der neue Name statt des alten, sonst wie vorher
hermes config get plugins.entries.claude-code-sessions --json     # allow_gateway_injection, settings.ssh_command wie im alten Block
Remove-Item Env:HERMES_HOME
```

- `foreach (… in (…))` statt einer Pipeline: Windows PowerShell 5.1 gibt ein JSON-Array aus
  `ConvertFrom-Json` als **ein** Objekt weiter; in einer Pipeline verglich `-eq` dann die ganze Liste und
  ließe die anderen Plugins fallen.
- Fehlt der alte Block, meldet `hermes config get` „Config key not set: …“ auf stderr (Exit 1), `$old`
  bleibt leer und die beiden `if` tun nichts; dann `allow_gateway_injection` und `ssh_command` wie in §6.2
  setzen, falls gewünscht. Stand der alte Name nicht in `plugins.enabled`, wird der neue trotzdem
  angehängt.
- Der erste `hermes config set` kann bis zu 10 s warten und „dependency lock still held after 10.0s;
  continuing without it“ melden (einmal unter Linux gesehen, Exit 0): kein Fehler.
- `hermes config set` ändert nur die genannten Schlüssel; Kommentare, Reihenfolge und andere Schlüssel
  bleiben (unter Linux mit `diff` geprüft). `ssh_command` steht danach als Blockliste statt in eckigen
  Klammern; das ist dieselbe Liste.

`ssh_command` geht als Liste ohne innere Anführungszeichen hinüber (`[C:/Windows/System32/OpenSSH/ssh.exe]`):
Windows PowerShell 5.1 verliert innere Anführungszeichen beim Aufruf eines Programms, eine Liste ohne
sie liest Hermes trotzdem als Liste. Ein Wort mit Komma darin geht so nicht; dann den Block in
`config.yaml` von Hand nachtragen wie in §6.2.

Dann:

1. Desktop normal starten (Startmenü). `hermes plugins list` zeigt `claude-code-sessions` als enabled.
2. **Hermes Market → Plugins → Installed** (klassische Ansicht: **Capabilities → Plugins**): „Claude Code Sessions“ steht dort; die Desktop-Hälfte einschalten. In der
   Leiste erscheint „Claude Code Sessions“; ein alter Knopf „Claude sessions“ ist weg.
3. Prüfen:

   ```powershell
   (Get-FileHash "$Real\claude-code-sessions.yaml").Hash        # derselbe Wert wie vorher
   Get-ChildItem "$Real\plugin-data" -Filter 'agent-plugin-claude*' | Select-Object Name   # ...claude_code_sessions-0c8b797d (alt) und ...claude-code-sessions-008f524a (neu)
   Test-Path "$Real\plugin-data\agent-plugin-claude-code-sessions-008f524a\state.json"     # True, wenn der alte einen hatte
   Select-String "$Real\logs\errors.log" -Pattern 'claude-code-sessions','claude_code_sessions' | Select-Object -Last 5   # nichts Neues
   Select-String "$Real\logs\*.log" -Pattern 'took the state over' | Select-Object -Last 1   # eine Zeile, wenn ein alter state.json da war
   ```

   Die Übernahme steht als Info-Zeile im Log des Plugin-Ladens (unter Linux in `default-plugins.log`),
   nicht in `errors.log`. Gleich ist der neue `state.json` dem alten nur bis zur ersten Arbeit des
   Plugins: `claude_inbox list` etwa leert den Eingang und schreibt ihn neu.

4. Im neuen Chat: „Welche Rechner sind für Claude-Code-Sitzungen aufgenommen?“ → dieselben Rechner wie
   vorher. Die Seite „Claude Code Sessions“ zeigt sie (§9.1).

**Zurück**, falls etwas schiefgeht: Desktop ganz beenden, `hermes gateway stop -y`,
`"$Real\plugins\claude-code-sessions"` löschen, den Ordner aus `…\hccs-abnahme\alt\` als
`"$Real\plugins\claude_code_sessions"` zurückschieben, `config.yaml.vor-k128-<stamp>` zurückkopieren
(Änderungen, die Hermes seitdem selbst schrieb, gehen dabei verloren: festhalten), Desktop starten. Der
neue Ordner `plugin-data\agent-plugin-claude-code-sessions-008f524a` darf bleiben; der alte war nie
angefasst.

Linux-Gegenstück: `tests/contract/test_state_takeover.py` (Zustand kopiert, alter unberührt),
`tests/unit/test_plugin_id.py`; der Schritt selbst einmal unter Linux in einem Wegwerf-Home mit
Stand `5f5d43f` durchgespielt, Zeile für Zeile mit den gleichen `hermes config`-Aufrufen aus bash
(Rechner über das alte Plugin aufgenommen, umgezogen, Rechner noch da, Zustand kopiert, Seite unter
`/api/plugins/claude-code-sessions/overview`, alter Pfad 404; auch der Rückweg; Protokoll auf k129).
PowerShell selbst nie: die `foreach`-Zeile oben und `Expand-Archive`/`Get-FileHash` sind ungeprüft.

## 7 Logs

Alle unter `<HERMES_HOME>\logs\` (`hermes_logging.py:333-350`, gelesen; Leitung unter Linux ausgeführt):

| Datei | Inhalt |
|---|---|
| `errors.log` | alles ab WARNING |
| `agent.log` | alles ab INFO |
| `gateway.log` | Gateway-Prozess; die Zeilen `hermes_plugins.claude_code_sessions.*` und „Plugin message injection admitted / dispatched / refused“ (Wecken) |
| `desktop.log` | die Electron-Hülle, z. B. „Using Hermes install at …“ |
| `gui.log` | der Python-Prozess des Desktops |

Lesen: `hermes logs errors`, `hermes logs gateway -n 100`. Das Plugin schreibt nur Fehler; ein ruhiges Log
ist normal.

## 8 Ergebnisse

Build `<sha>`: ______ · Desktop (About, Backend/Commit): ______ · Installationsart: MSIX / Quelle ·
Claude Code auf `<linux-host-1>` / `<linux-host-2>`: ______ / ______ · Modell-Anbieter: ______

| Szenario | Linux-Gegenstück | Ergebnis auf Windows, Build `<sha>` | Notiz |
|---|---|---|---|
| A Werkzeuge gefunden | contract-Tests, k103 | nicht gefahren | |
| B `claude_inbox list` zu Beginn | Unit, k103 | nicht gefahren | |
| C Rechner aufnehmen, Freigabe-Karte | `test_confirm_gate_serve.py`, live 1a/1b | nicht gefahren | |
| D Eintrag übernehmen | live 2a/2b | nicht gefahren | |
| E Start, send, result, stop, remove; k88 | live 3, 5–8 (k105) | nicht gefahren | |
| F Richter erlaubt | live 4 (k105) | nicht gefahren | |
| G Zweifel weckt Desktop; Eingang | `test_permission_live.py` | nicht gefahren | |
| H Sitzung übernehmen (k102); Mobile | `test_follow_live.py` | nicht gefahren | |
| I Zweiter Rechner | Unit | nicht gefahren | |
| J Entladen beendet den Watcher | `test_hermes_host.py` (unload) | nicht gefahren | |
| K Kein Konsolenfenster, System32-ssh | Unit | nicht gefahren | |
| L Bekannte Grenzen | — | nicht gefahren | |
| M Installationsdialog (k61), optional | Scan unter Linux | nicht gefahren | |
| W Windows als Zielrechner (k80, k85, k90, k104), optional | k79 | nicht gefahren | |
| §6 Echter Hermes: Rechner aufgenommen, Rauchtest | — | nicht gefahren | |
| §6.4 Zurückbauen (nur falls nötig) | — | nicht gefahren | |

Befunde als Karte aufs Board dieses Repositorys (`karr create "…" --body '…'`), ohne Rechnernamen,
Benutzer, Adressen und Schlüssel: das Board ist öffentlich.

## 9 Seite „Claude Code Sessions“ und `/claude-sessions` (k100, k128)

Nachtrag zu k100 (Teilkarten k106, k108–k111; Entwurf `docs/architecture.md` §6.9, Schnittstellen
`docs/hermes-interfaces.md` §8f). §1–§8 bleiben, wie sie sind. **Wann fahren:** im Wegwerf-Home nach L
(und nach M/W, falls gefahren), vor §5, in derselben Test-Shell. Ergebnis in die Tabelle §9.9, auf der
Hub-Karte zusammen mit §8. Ein Scheitern hier hält §6 nicht auf, solange A–H bestanden haben; es wird
gemeldet. Wie in §4.0 festhalten, dazu Bildschirmfotos der Seite.

Die Seite zeigt nur Text: Namen, Ordner, Transkript und Freigabe-Texte erscheinen nie als Link, Bild
oder formatiert. Jede Stelle, wo das anders aussieht, ist ein Befund.

### 9.1 Seite einschalten und finden (k106)

1. Desktop: **Hermes Market → Plugins → Installed** (klassische Ansicht: **Capabilities → Plugins**): die Desktop-Hälfte „Claude Code Sessions“ (Plugin
   `claude-code-sessions`) steht dort und ist **aus** (opt-in am Pin, `desktop-plugin-sdk.md:2503-2509`,
   gelesen). Einschalten.
2. **Erwartet:** In der Leiste links erscheint der Knopf „Claude Code Sessions“; er öffnet die Seite
   `/claude-sessions` mit der Überschrift „Claude Code Sessions“ und rechts dem Filter „All n“, „Needs you n“,
   „Working n“ (k141); kurz eine Ladeanzeige, dann je Rechner ein Abschnitt: Name, Punkt mit „Connected“ oder
   „Unreachable“, rechts die Zahl der Sitzungen; darunter je Sitzung eine **Kachel** mit Zustand in Worten
   („Needs your approval“, „Has a question“, „Waiting“, „Failed“, „Working“, „Finished“, „Stopped“), Alter, Name,
   Ordner (`~/…` unter dem Home) und „Started by Hermes“, „Followed by Hermes“ oder „Started elsewhere“. Zuerst
   stehen die, die dich brauchen, auf einer helleren Fläche. Fenster schmal ziehen: eine Spalte. Mit Tab von
   Kachel zu Kachel (Rahmen sichtbar), Enter öffnet. Der Filter zeigt nur die passenden Kacheln und blendet
   Rechner ohne Treffer aus. Ein Rechner ohne Sitzung zeigt „No sessions.“, ein nicht erreichbarer „This host
   does not answer. Last answer … ago.“ und seinen Fehler erst hinter „Details“. Ohne Rechner: „No hosts yet.“ mit
   einem Hinweis. Bildschirmfoto im hellen und im dunklen Theme (Settings → Appearance): Text lesbar, keine
   Farbe, die nicht zum Theme passt. Dasselbe in der Webapp (9.5).
3. Ist die Seite eine Minute offen: **kein Konsolenfenster** blitzt auf (der Hintergrundfaden fragt alle
   10 s jeden Rechner per `ssh.exe` ab; jedes Fenster ist ein Befund, wie in A3/K).
4. Seite verlassen (anderer Chat), nach zwei Minuten in einer zweiten PowerShell:
   `Get-Process ssh -ErrorAction SilentlyContinue` dreimal im Abstand von 15 s. **Erwartet:** keine
   `ssh`-Prozesse des Backends mehr (Besucher-Frist 60 s, §6.9). Läuft gleichzeitig eine Sitzung aus §4,
   die der Watcher verfolgt, fragt er weiter ab: dann nur festhalten.

Linux-Gegenstück: `tests/desktop/plugin.test.mjs`, `tests/desktop/overview-tiles.test.mjs`; unter
Linux in der Webapp des gepinnten Hermes mit erfundenen Daten gerendert und angesehen (k141, k142); `tests/unit/test_overview.py`,
`tests/unit/test_overview_socket.py`, `tests/contract/test_overview_contract.py`,
`tests/live/test_overview_live.py`; Route und Socket in einem echten Gateway mit Webapp unter Linux
(k106, ausgeführt). Der Desktop selbst nie.

### 9.2 Übersicht ändert sich ohne Neuladen (k106)

1. Seite offen lassen. In der Test-Shell eine fremde Sitzung starten:

   ```powershell
   OnHost '<linux-host-1>' 'cd ~/hccs-abnahme/probe && claude --bg -n seite --model haiku --permission-mode default -- "Run: sleep 60. Then say done." < /dev/null'
   ```

2. **Erwartet:** innerhalb von etwa 20 s erscheint `seite` unter `<linux-host-1>`, „Started elsewhere“,
   mit Zustand und Alter; nach dem Ende wechselt der Zustand ohne Klick. Uhrzeiten festhalten.
3. Optional, nur wenn ein Rechner sich gefahrlos vom Netz nehmen lässt (ausschalten, WLAN aus): Er
   erscheint als „Unreachable“, der andere Rechner bleibt aktuell. Danach wieder ans Netz.
4. Sitzung `seite` stehen lassen (9.6 braucht eine fremde Sitzung nicht, 9.4 räumt sie weg).

Linux-Gegenstück: `tests/unit/test_overview_socket.py` (Push, Wiederholung nach 10 s Stille, Rückfall),
`tests/desktop/plugin.test.mjs` (Seite pollt, wenn der Socket schweigt).

### 9.3 Öffnen und mitlesen (k108)

1. Neuer Chat: „Starte im Eintrag `probe` eine Claude-Code-Sitzung mit dem Auftrag: Zähle langsam von 1
   bis 20, je Zahl eine Zeile, und warte zwischen den Zahlen mit `sleep 2`.“ (Eintrag aus D; Freigaben
   in diesem Auftrag mit „Run“ beantworten.)
2. Auf der Seite die Kachel der neuen Sitzung („Started by Hermes“) anklicken. **Erwartet:** oben „All sessions“,
   Name, „Stop session“, Zustand, Rechner, Ordner, „Started by Hermes … ago“, Kennung; dann die Unterhaltung,
   **unten beginnend**: die letzte Nachricht ist ohne Scrollen im Bild. Deine Eingaben stehen rechts als Blase,
   Claudes Antworten links als Text. Aufeinanderfolgende Werkzeugaufrufe sind **eine** Zeile („6 steps“, rechts
   „1 failed“); ein Klick zeigt die Aufrufe, ein Klick auf einen Aufruf „Input“ und „Result“. Nirgends
   sichtbar: `<system-reminder>`, `<command-name>`, `<command-message>`, `<local-command-stdout>`,
   `<task-notification>` oder anderes XML, Denk-Blöcke, rohe Werkzeugergebnisse. Ein Hinweis (Hintergrundaufgabe
   fertig, „Conversation compacted“) ist eine kurze graue Zeile.
3. Solange sie arbeitet, kommen neue Zeilen ohne Klick dazu (etwa alle 5 s), und die Ansicht bleibt
   unten. Einmal nach oben scrollen: neue Zeilen kommen dazu, die Ansicht springt **nicht** nach unten.
   Wieder ganz nach unten scrollen: sie folgt wieder. Eine aufgeklappte Zeile bleibt dabei offen.
4. Eine lange Sitzung öffnen (mehr als 100 Nachrichten, etwa eine des Maintainers, die seit Stunden
   läuft; k132, k142). **Erwartet:** es stehen die letzten 10 Nachrichten da (eine Folge von Werkzeugaufrufen zählt
   als eine), oben „Show older messages“. Ein Klick holt mehr (30, 50, 70, 90, 100), die Stelle, an der du
   liest, springt nicht; an der Grenze steht „Older messages are only in Claude Code itself.“ Die Seite öffnet in
   wenigen Sekunden, der Desktop bleibt bedienbar. Danach
   `Select-String "$env:HERMES_HOME\logs\desktop.log" -Pattern 'event loop lagged' | Select-Object -Last 3`:
   keine neuen Zeilen aus dieser Minute (festhalten, mit Uhrzeit). Ein Absturz oder Einfrieren ist ein
   Befund. Optional: die Seite mit dieser Sitzung offen lassen, Rechner in den Ruhezustand, nach einer
   Weile weiter: kamen inzwischen mehr als 100 Nachrichten dazu, zeigt die Ansicht wieder nur die letzten,
   so viele wie zuvor angefordert, statt alles Dazwischen zu laden; kamen weniger, werden sie angehängt.
   Beides ist richtig.
5. „All sessions“ führt zurück zur Übersicht.

Linux-Gegenstück: `tests/unit/test_transcript_messages.py` (Arten, Kappung auf 100 Nachrichten, lange
Zeilen schon auf dem Rechner gekürzt), `tests/unit/test_transcript_entries.py`,
`tests/unit/test_transcript_route.py`, `tests/contract/test_transcript_contract.py`,
`tests/unit/test_transcript_units.py` (die letzten 10), `tests/desktop/transcript-view.test.mjs`,
`tests/desktop/session-view.test.mjs`,
`tests/live/test_transcript_live.py`. Die Arten im Transkript sind an echten Transkripten von Claude Code
2.1.337–2.1.353 unter Linux erhoben (k131, nur gelesen).

### 9.4 Darin arbeiten: senden, Freigabe, stoppen (k109)

1. Die Sitzung aus 9.3 öffnen (oder neu starten), Feld „Write to this session“: „Sag nur: angekommen.“
   → „Send“. **Erwartet:** „Sending…“, dann unter „Reply“ die Antwort, oder „Sent.“, wenn die Antwort
   länger braucht (sie steht dann im Transkript). Nie „Sent.“ ohne dass die Nachricht im Transkript
   rechts als deine Eingabe erscheint.
2. Freigabe einer eigenen Sitzung: neuer Chat, „Starte im Eintrag `probe` eine Claude-Code-Sitzung mit dem
   Auftrag: Run exactly: touch seite.txt“. Bleibt die Abfrage bei Hermes (Modus `manual`), zeigt die Seite
   bei dieser Sitzung direkt über dem Eingabefeld „Allow this command?“ mit Grund und Befehl als Text, Knöpfe
   „Allow…“ und „Deny“. Sie steht dort genau **einmal**, auch nach einer Minute. „Allow…“ → Dialog „Allow this command?“ → „Allow“. **Erwartet:** die Sitzung läuft weiter,
   `OnHost '<linux-host-1>' 'ls ~/hccs-abnahme/probe/seite.txt'` findet die Datei. Dieselbe Abfrage in
   `claude_inbox list` ist danach erledigt.
3. Bei einer fremden oder verfolgten Sitzung (`seite` aus 9.2, falls noch da, oder `haenger` aus 9.6)
   gibt es **keine** „Allow…“/„Deny“-Knöpfe.
4. Stoppen: in einer eigenen Sitzung „Stop session“ → Dialog „Stop this Claude session?“ mit Kennung, Name
   und Ordner → erst „Abbrechen“ (Sitzung läuft weiter), dann noch einmal → „Stop“. **Erwartet:** Zustand
   wechselt, die Sitzung ist auf dem Rechner gestoppt (`OnHost '<linux-host-1>' 'claude agents --json'`).
5. Optional: eine Sitzung, die eine Frage stellt (`AskUserQuestion`): die Seite zeigt die Frage mit
   Antwortfeld und „Answer“, kein „Allow…“.
6. Aufräumen: alle Sitzungen dieses Abschnitts stoppen und entfernen (Chat oder `OnHost … 'claude stop
   <id>; claude rm <id>'`), auch `seite`.

Linux-Gegenstück: `tests/unit/test_page_actions.py`, `tests/contract/test_page_actions_contract.py`,
`tests/desktop/work-in-session.test.mjs`, `tests/live/test_page_actions_live.py` (k115: dort eine
bekannte Wettlaufsituation im Test).

### 9.5 Wer die Routen erreicht (k106, §8f.2)

Ohne Token muss jede Route abweisen. Erst `hermes webapp` in der Test-Shell (öffnet den Browser mit einem
Einmal-Link auf `http://127.0.0.1:9120`; schreibt `webapp.enabled` ins Wegwerf-Home), dann in einer
**zweiten** PowerShell:

```powershell
try { Invoke-WebRequest -UseBasicParsing http://127.0.0.1:9120/api/plugins/claude-code-sessions/overview } catch { $_.Exception.Response.StatusCode.value__ }
```

**Erwartet:** `401`. Im Browser derselben Webapp zeigt die Seite „Claude Code Sessions“ dieselbe Übersicht wie
der Desktop (Seite, Mitlesen, „Stop session“ mit Dialog genügen hier). Port anders als 9120: den aus der
Adresszeile nehmen.

Linux-Gegenstück: unter Linux in einem Wegwerf-Home mit echtem Gateway und Webapp: `GET /overview` mit
Token `200`, ohne `401`, Socket `/events` ohne Token abgewiesen (k106, ausgeführt).

### 9.6 Fremde Sitzung wartet: Befehl kopieren und im Terminal anhängen (k110)

1. Fremde Sitzung, die an einer Freigabe stehen bleibt:

   ```powershell
   OnHost '<linux-host-1>' 'cd ~/hccs-abnahme/probe && claude --bg -n haenger --model haiku --permission-mode default -- "Run exactly: touch haenger.txt" < /dev/null'
   ```

2. Auf der Seite `haenger` öffnen, sobald sie „Needs your approval“ zeigt. **Erwartet:** Abschnitt „Waiting at its own
   terminal“ mit einem Befehl der Form
   `C:/Windows/System32/OpenSSH/ssh.exe -t '<linux-host-1>' -- 'bash -lc ''claude attach <id>'''` (ein
   Pfad mit Leerzeichen kommt als `& '<pfad>' …`; Alias und alles nach `--` stehen immer in einfachen
   Anführungszeichen, k118; den Befehl im Wortlaut festhalten), Knopf „Copy“ und der Hinweis „Ctrl+` opens the terminal; paste it
   there.“ Keine „Allow…“/„Deny“-Knöpfe.
3. „Copy“ → „Copied“. **Ctrl+`** öffnet das Terminal des Desktops. Dort zuerst
   `$PSVersionTable.PSVersion` (welche Shell: `pwsh` 7.x oder Windows PowerShell 5.1; festhalten), dann
   einfügen und Enter. **Erwartet:** die Sitzung erscheint im Terminal mit ihrer Freigabe-Abfrage. Dort
   ablehnen. Kein zweites Fenster, kein Passwort-Prompt außer dem, den ssh sonst auch zeigt.
4. Dasselbe einmal in **Windows PowerShell 5.1** außerhalb des Desktops (`powershell.exe` aus dem
   Startmenü): einfügen, Enter, gleiches Ergebnis. Dann `cmd.exe`: Hier ist der Befehl **nicht** gültig
   (PowerShell-Form); festhalten, was passiert. Das Terminal des Desktops nimmt `cmd` nur, wenn weder
   `pwsh` noch PowerShell da sind (`apps/desktop/electron/terminal-ipc.ts:124-131`, gelesen).
5. Steht OpenSSH auch unter `C:/Program Files/OpenSSH/ssh.exe`: optional `ssh_command` in `config.yaml`
   des Wegwerf-Homes darauf stellen, Desktop neu starten, Schritte 2–3 wiederholen (Leerzeichen im Pfad).
   Danach zurückstellen und neu starten.
6. Aufräumen: `OnHost '<linux-host-1>' 'claude agents --json'`, dann `claude stop <id>; claude rm <id>` für
   `haenger`.

Linux-Gegenstück: `tests/unit/test_attach_command.py` (beide Quotierungen, auch PowerShell als Text),
`tests/unit/test_attach_route.py`, `tests/contract/test_attach_contract.py`,
`tests/desktop/attach-command.test.mjs`; der POSIX-Befehl hängte sich unter Linux über `tests/fake_ssh`
an eine echte `claude --bg`-Sitzung an (k110). Die PowerShell-Form ist unter Linux nie gelaufen.

### 9.7 `/claude-sessions` im Chat (k111)

1. Neuer Desktop-Chat: `/claude-sessions`. **Erwartet:** die Antwort kommt vom Plugin selbst, ohne Werkzeugaufruf im Chat; als Text ein Block je
   Rechner mit den Sitzungen (oder dem Fehler des Rechners).
2. `/claude-sessions <linux-host-2>`: nur dieser Rechner. `/claude-sessions gibtsnicht`: „unknown host
   gibtsnicht; known hosts: …“.
3. Optional, nur wenn ein Messenger am Gateway hängt: in Telegram `/claude_sessions` (mit Unterstrich).
   **Erwartet:** die Antwort steht dort in einem einzigen Codeblock, Namen mit `_`, `*` oder `[x](…)`
   erscheinen als Text, nie formatiert oder als Link (k114). Im Desktop-Chat (Schritt 1) steht sie ohne
   Codeblock, als reiner Text.

Linux-Gegenstück: `tests/unit/test_command.py`, `tests/contract/test_command_contract.py`.

### 9.8 Hermes Mobile (optional)

Nur mit gekoppeltem Telefon (wie H7): Erscheint dort die Seite „Claude Code Sessions“ oder der Befehl
`/claude-sessions`? Was am Pin dazu im Code steht: nichts (§8f.5, Mobile nicht im Checkout). Ohne
Telefon: „nicht gefahren“.

### 9.9 Ergebnisse

| Szenario | Linux-Gegenstück | Ergebnis auf Windows, Build `<sha>` | Notiz |
|---|---|---|---|
| 9.1 Seite einschalten, Kacheln, Filter, kein Konsolenfenster, ssh endet ohne Besucher | Node-, Unit-, Live-Tests; Webapp k106 | nicht gefahren | |
| 9.2 Übersicht ohne Neuladen; nicht erreichbarer Rechner | `test_overview_socket.py` | nicht gefahren | |
| 9.3 Öffnen unten, sauber, letzte 10, ältere auf Klick, mitlesen | `test_transcript_*.py`, `transcript-view.test.mjs` | nicht gefahren | |
| 9.4 Senden, Freigabe, Stoppen mit Dialog | `test_page_actions_live.py` | nicht gefahren | |
| 9.5 Routen ohne Token `401`; Webapp | Gateway + Webapp unter Linux (k106) | nicht gefahren | |
| 9.6 Attach-Befehl: Copy, Terminal (`pwsh`/5.1), Windows OpenSSH | `test_attach_*`, `fake_ssh` (k110) | nicht gefahren | |
| 9.7 `/claude-sessions` | `test_command*.py` | nicht gefahren | |
| 9.8 Hermes Mobile, optional | — | nicht gefahren | |

## 10 Test-Suite unter Windows (k107)

Die Unit- und Contract-Suite (`pytest.ini`: `tests/unit`, `tests/contract`) läuft unter Windows ohne
`make`. Sie sagt dort etwas über Windows, weil die Fakes je Plattform gestartet werden und was nur unter
Linux gelten kann, mit Grund übersprungen wird (`tests/fakes.py`). Läufe auf Windows 11 stehen auf
Karte k127.

Was gebraucht wird:

- **Python 3.14**, wie Hermes am Pin; ein eigenes venv mit nur `pytest`.
- **Hermes v1.0.7** (`364f6582…`) als Checkout samt seinem venv, nur gelesen, über `PYTHONPATH`. Die
  Contract-Tests starten ihre Proben mit demselben Python (`sys.executable`), das `PYTHONPATH` erbt.
- **`HERMES_HOME`** auf einen Wegwerf-Ordner, nie das echte Home.
- **Git for Windows.** Seine `bash.exe` spielt die Gegenseite der falschen ssh (`tests/fake_ssh`). Die
  Tests finden sie neben `git` im `PATH`. Liegt sie woanders, dann `HCCS_TEST_BASH` auf ihre `bash.exe`
  setzen. `C:\Windows\System32\bash.exe` (WSL) wird abgelehnt. Ohne Git-Bash bricht der Lauf sofort
  ab (Exit 2, `tests/conftest.py`) mit: „tests need Git for Windows bash: install it or set
  HCCS_TEST_BASH to its bash.exe (not System32\bash.exe, that is WSL)“.
- **`core.autocrlf` ist egal.** `.gitattributes` hält `tests/` und `claude_code_sessions/remote_files/`
  in jedem Checkout auf LF. Das gilt nur für einen **frischen Clone**: Ein vorhandener Clone von vor k107
  behält seine CRLF-Dateien im Arbeitsbaum.

Ablauf in PowerShell (Platzhalter in `<…>`; `<sha>` aus dem Auftrag):

```powershell
$T = "$env:LOCALAPPDATA\hccs-suite"                      # Wegwerf-Ort, vorhandenen umbenennen
git clone https://github.com/Getty/hermes-claude-code-sessions.git "$T\src"
git -C "$T\src" checkout --quiet <sha>
git -C "$T\src" log -1 --format='%H %s'                  # festhalten
py -3.14 -m venv "$T\venv"
& "$T\venv\Scripts\python.exe" -m pip install --quiet pytest
$env:PYTHONPATH  = "<hermes-checkout>;<hermes-venv>\Lib\site-packages"   # Hermes v1.0.7 und sein venv
$env:HERMES_HOME = "$T\home"; New-Item -ItemType Directory -Force $env:HERMES_HOME | Out-Null
Set-Location "$T\src"
& "$T\venv\Scripts\python.exe" -m pytest -q -rs 2>&1 | Tee-Object "$T\run.txt"
```

Die Gruppen C und E aus k127 sind geklärt (gemessen am 2026-12-23), ein zweiter Lauf ist dafür nicht mehr nötig:

- **C:** Git-Bash hängt `%TEMP%` als `/tmp` ein und nennt andere Ordner `/c/…`. Die Tests vergleichen seitdem in der
  Schreibweise von Git-Bash (`fakes.bash_path`).
- **E:** Git-Bash macht beim Einlesen der eigenen Befehlszeile aus zwei Backslashes einen. Das Plugin ist nicht
  betroffen: Bei einem Windows-Rechner geht das Skript über stdin. Die Attrappe gibt ihre Zeile seitdem nicht mehr über
  die Befehlszeile weiter.

Auf einem langsamen Rechner dauert ein Lauf am Stück lange (vier parallele Teile: je 8 bis 16 min). Parallele Teile
brauchen je einen eigenen Quellbaum und ein eigenes `HERMES_HOME`.

Festhalten und zurückmelden (in die Karte, nicht in dieses Repository): die letzte Zeile (passed, failed,
errors, skipped), die Skip-Gründe aus `-rs` gezählt je Grund, und je Fehlergruppe ein Beispiel mit
Test-Name und letzter Traceback-Zeile.

Erwartet:

- Kein `[WinError 193]` und kein `[WinError 2]` mehr beim Start der Fakes.
- Kein Fehler im Setup der Contract-Tests („refusing to run against …“).
- Kein CRLF-Vergleich in `test_registry.py`.
- Kein `FileNotFoundError` zu `.dev\test-homes`: Die Contract-Tests legen den Ordner samt Eltern selbst an (k127).
- Ein installiertes Claude Code auf dem Testrechner stört `test_discovery.py` nicht (k127).
- Skips mit einem Grund, der mit „POSIX only:“ beginnt: Unix-Modusbits, Ordner namens `C:` für das
  Laufwerk des falschen Windows-Rechners, `dash`, Prozessgruppen, ein Symlink als `ssh` im `PATH`,
  ein echter Symlink, `/bin/sh` und bash in `test_attach_command.py`, ein durch ein Signal beendetes ssh (k155). Dazu ein Skip „the posix check needs a case-sensitive file system“
  (`test_windows_scan_k84.py`).
- Was dann noch scheitert, betrifft entweder Windows selbst oder die Git-Bash-Gegenseite der Fakes
  (Pfadschreibweise `/c/…`, `cd`, `$HOME`). Beides gehört als Befund auf die Karte k107, mit Test-Name.

`tests/live` und `tests/desktop` gehören nicht zu diesem Lauf.

## 11 Was nach diesem Stand unter Windows anzusehen ist

Stand 2026-12-23. 11.2 bis 11.4 Punkt 1 liefen auf einer Windows 11 VM **ohne Desktop**, mit Hermes v1.0.7, dem Plugin in
einem Wegwerf-Home, echtem Claude Code in einem Wegwerf-Profil und Attrappen für das Modell und für `ssh localhost`
(die VM kann sich nicht selbst per ssh anmelden). Ergebnisse unter den Punkten. 11.1 ist nicht gelaufen.

### 11.1 Spalte neben dem Chat (k159)

1. Nach dem Laden steht rechts neben dem Chat „Claude Code“.
2. Breite und Platz ändern, Desktop neu starten: beides bleibt.
3. X, Desktop neu starten: Die Spalte bleibt weg, das Plugin bleibt an. Ein Klick in der Statuszeile und „Show the
   Claude Code column“ in der Befehlspalette holen sie zurück.
4. Eine eigene Sitzung mit offener Freigabe erscheint in etwa 6 s. „Allow…“ fragt erst nach, „Deny“ wirkt sofort.
5. Eine fremde wartende Sitzung hat keine Knöpfe. Ein Klick öffnet sie auf der Seite, „All sessions“ führt zurück.

### 11.2 Konsolenfenster und `localhost` ohne ssh (k138)

1. Eine eigene Sitzung auf `localhost` arbeiten lassen, die Seite öffnen, 2 min warten.
2. Ist der lokale Weg an?

   ```powershell
   Select-String -Path "$env:HERMES_HOME\logs\agent.log" `
     -Pattern 'is read without ssh','are read without ssh','is read over ssh' | Select-Object -Last 3
   ```

   „are read without ssh“ heißt an; „is read over ssh“ nennt den Grund.
3. 10 min zählen und dabei nichts anklicken. Sehr kurze Prozesse und Fenster können fehlen; das Skript ist noch nie
   gelaufen.

   ```powershell
   $seen=@{}; $win=@{}; $end=(Get-Date).AddMinutes(10)
   Get-CimInstance Win32_Process | % { $seen["$($_.ProcessId) $($_.CreationDate)"]='alt' }
   while((Get-Date) -lt $end){
     Get-CimInstance Win32_Process -Filter "Name='ssh.exe' OR Name='bash.exe' OR Name='conhost.exe'" | % {
       $k="$($_.ProcessId) $($_.CreationDate)"; if(-not $seen[$k]){$seen[$k]=$_.Name} }
     Get-Process ssh,bash,conhost,WindowsTerminal -ErrorAction SilentlyContinue |
       ? { $_.MainWindowHandle -ne 0 } | % { $win["$($_.Name) $($_.Id)"]=1 }
     Start-Sleep -Milliseconds 100 }
   $seen.Values | ? { $_ -ne 'alt' } | Group-Object | Select-Object Name,Count
   "Prozesse mit sichtbarem Fenster: $($win.Count)"; $win.Keys
   ```

4. Erwartet: höchstens wenige `ssh.exe` in 10 min, `bash.exe` regelmäßig (auch mehrere je Aufruf), kein neues sichtbares
   Fenster. `conhost.exe` ohne Fenster ist kein Befund. Eigene offene Terminals zählen mit und sind abzuziehen.
   Zusätzlich hinsehen: Blitzt etwas auf, die Uhrzeit notieren.
5. Gegenprobe: dieselbe Zählung mit einer Sitzung auf einem anderen Rechner (etwa 12 `ssh.exe` je Minute). Blitzt es
   nur dort, liegt es am ssh-Start.

Gemessen ohne Desktop (2026-12-23), eine arbeitende eigene Sitzung, Seite offen, 60 s: der Beweis galt 8 s nach dem Start,
danach 0 ssh-Starts zu `localhost` und 15 lokale Aufrufe von `bash.exe`. Ein lokaler Aufruf startet unter Git-Bash rund ein
Dutzend weitere kurze Prozesse. **Offen:** sichtbare Fenster. In einer ssh-Sitzung sind sie nicht zu sehen, auch nicht bei
der Gegenprobe mit eigener Konsole; Punkt 3 und 4 brauchen einen angemeldeten Desktop. Offen ist auch der Beweis über
einen echten sshd.

### 11.3 Im Transkript suchen (k136)

Über das Werkzeug direkt gelaufen (2026-12-23): `grep` mit Treffer und Zusammenhang, `kind: error`, ein Muster ohne
Treffer (`matched: 0`, `complete: true`), `tail`. Offen: ob das Modell von Hermes die Filter von sich aus benutzt.

Hermes zu einer Sitzung auf `localhost` fragen: „Warum hat sie aufgehört?“, „Welcher Test war rot?“, „Hat sie gepusht?“
Hermes soll `claude_sessions result` mit `grep` oder `kind` rufen und aus den Treffern antworten, ohne alles zu lesen.

### 11.4 Stand, Stillstand, Zwischenmeldung (k137)

1. Eine eigene Sitzung auf `localhost` arbeiten lassen und fragen: „Wie steht es?“ Hermes ruft `claude_sessions status` und
   nennt Zeit seit der letzten Zeile, letzten Werkzeugaufruf und Fehlerzahl. Steht dort `error`, den Text notieren.
   Über das Werkzeug direkt gelaufen (2026-12-23): alle drei Angaben stimmten.
2. „Sag mir alle 5 Minuten, wie es steht.“ Nach 5 bis 7 min kommt die erste Meldung, danach alle 5 min. „Hör damit
   auf“ beendet sie.
3. Die Sitzung `sleep 2400` im Vordergrund ausführen lassen (Zeitgrenze des Werkzeugs vorher hochsetzen). Nach 31 bis
   33 min kommt genau eine Meldung, dass ein Werkzeugaufruf läuft und das normale Arbeit sein kann.
4. Die Zählung aus 11.2 wiederholen: nicht mehr `ssh.exe` als vorher, kein neues Fenster. Mehr kurze `bash.exe`,
   `tail.exe` und `awk.exe` je Minute sind erwartet.

# Hermes-Schnittstellen am Pin (k4)

Geprüft gegen **Hermes v1.0.7 = `364f6582025d4c9c85690e1030924699f175b02d`** (2026-12-18), nachgeprüft
gegenüber dem vorigen Pin v0.23.6 = `a6d60eda2aa6d0bf59189a79647ca8e35600a141` (k101). Jeder Beleg wurde zeilengenau
gegen v0.23.6 abgeglichen und auf v1.0.7 umgestellt; wo sich der belegte Code geändert hat, wurde er neu gelesen,
und die ausgeführten Zeilen liefen erneut (s. u.). Was sich gegenüber v0.23.6 geändert hat, steht als „Abweichung
gegen v0.23.6: …" an der Stelle; eine Zeile ohne diesen Vermerk gilt unverändert. Abweichung gegen v0.23.6: die
Hermes-Doku liegt jetzt unter `apps/docs/content/en/` statt `website/docs/`; die Doku-Belege sind umgestellt.
Alle Belege `pfad:zeile` relativ zum Hermes-Checkout; kurz `plugins_context.py` und
`config_defaults.py` stehen für `hermes_cli/plugins_context.py` und `hermes_cli/config_defaults.py`. "gelesen" heißt: aus dem Code belegt;
"ausgeführt" heißt: mit `.dev/venv/bin/python` unter einem Wegwerf-Home in `.dev/` aufgerufen
(Python 3.14.7, `plugins.enabled: ["claude_code_sessions"]`). Ein echter Gateway-Lauf mit
Desktop oder Telegram fand nicht statt. **Nicht unter Windows ausgeführt.** Am Pin v1.0.7 heißt
"ausgeführt": die Proben von k4 (§1–§4), k25 (§8b) und k50 (§8c) liefen dort erneut, unter frischen Homes in
`.dev/scratch/`, und `make test` lief grün (1730 bestanden, keiner übersprungen), darin die Contract-Tests unter
`tests/contract/`.

Das Muster-Dokument aus hermes-verksted wurde gegen ad2b705 geschrieben; keine Zeile daraus
ist hier ungeprüft übernommen. Abweichungen sind unten vermerkt.

## 1. PluginContext-Grundlagen

`PluginContext` steht in `hermes_cli/plugins_context.py:38`, `hermes_cli.plugins` exportiert es.

| Schnittstelle | Am Pin | Form | Grenzen | Wie |
|---|---|---|---|---|
| `register_tool` | ja, `plugins_context.py:302-345` | `register_tool(name, toolset, schema, handler, check_fn=None, requires_env=None, is_async=False, description="", emoji="", override=False, default_platforms=())` → `PluginRegistration` oder `None` | Ein globales Werkzeug zu überdecken wird ohne `override=True` mit Warnung abgelehnt. | gelesen |
| Handler-Aufruf | `tools/registry.py:1017-1050`, `tools/calls.py:316-323` | `handler(args, **kwargs)`; die kwargs werden per `_kwargs_accepted_by` (`tools/registry.py:1176`) auf die Signatur des Handlers gekürzt. Übergeben werden `task_id`, `session_id`, `conversation_id`, dazu `user_task` (bzw. `turn_id`/`enabled_tools` bei execute_code), im Plugin-Fork `turn_origin`. | **Kein `session_key`-kwarg.** Async-Handler (`is_async=True`) laufen über `run_async` (`tools/registry.py:1035-1036`, `tools/context.py:413-464`), also auf einer Worker-Schleife, nicht auf der Gateway-Schleife. | gelesen, ausgeführt |
| `register_skill` | ja, `hermes_cli/plugins_content.py:32-67`, in die Klasse gebunden bei `plugins_context.py:926` | `register_skill(name, path, description="", frontmatter=None)`; qualifizierter Name `<plugin>:<name>`, über `skill_view` aufgelöst, in `skills_list` und `<available_skills>` im Systemprompt | `ValueError` bei `:` oder Zeichen außerhalb `[a-zA-Z0-9_-]+`; `FileNotFoundError` bei fehlendem Pfad. Ein `skills/`-Ordner wird nur für portable Agent-Plugins selbst registriert (`hermes_cli/plugins_loader.py:870-885`); ein natives Plugin muss `register_skill` rufen (deckt sich mit verksted). | gelesen, ausgeführt: liefert `['claude_code_sessions:probe']` |
| `get_config` / `set_config` | ja, `plugins_context.py:80-90` / `:92` | `get_config(key, default=None)` liest `plugins.entries.<plugin_id>.settings.<key>`, Rückfall auf den alten `config`-Zweig | Schlüssel geprüft in `hermes_cli/plugins_state.py:24-39`; reservierte Wurzeln `model`, `plugins`, `security`, `settings` → `ValueError`. | gelesen, ausgeführt (reservierter Schlüssel → `ValueError`, fehlender → Default) |
| `state` | ja, `plugins_context.py:96-99`; `PluginState` `plugins_state.py:134-195` | nur `get(key, default)` und `set(key, value)`; jedes `get` liest die Datei unter der Dateisperre neu, jedes `set` liest, ändert einen Schlüssel und schreibt die ganze Datei (`plugins_state.py:173-195`). Lesen-Ändern-Schreiben über mehrere Aufrufe ist **nicht** atomar; das Plugin sperrt dafür selbst (k13: `watcher._lock`). | **Kein Löschen.** JSON-Datei, Quote 10 MB, Dateisperre (fcntl/msvcrt), atomares Schreiben mit Modus 0o600. Pfad `<HERMES_HOME>/plugin-data/agent-plugin-<slug>-<8hex>/state.json`; `data_dir` folgt `get_hermes_home()` zur Aufrufzeit. | ausgeführt: `plugin-data/agent-plugin-claude_code_sessions-0c8b797d/state.json` |
| `profile_name` | ja, `plugins_context.py:214-223` → `hermes_cli/profiles.py:1978-1992` | Eigenschaft; `default`, Profilname oder `custom` | – | ausgeführt: `default` |
| Hermes-Home | `hermes_constants.py:249` `get_hermes_home()` | Kontext-Override, dann `HERMES_HOME`, dann Plattform-Default | Windows-Default `%LOCALAPPDATA%\hermes` (`hermes_constants.py:73-80`). | gelesen |
| Entdecken/Freigabe | `hermes_cli/plugins_discovery.py:187-215`, `:116-122`, `gate_manifest` `:266` | Nutzer-Plugins in `<home>/plugins`; Opt-in über `plugins.enabled`, `plugins.disabled` gewinnt | Ladezeit-Grenze `load_timeout_seconds` 10 (`hermes_cli/config_defaults.py:1659`); `plugins.isolation` Default `in_process` (`config_defaults.py:1672`, `hermes_cli/plugin_isolation.py:36`). | gelesen |
| `on_unload` | ja, `plugins_context.py:255-262` | `on_unload(callback)`; nicht aufrufbar → `TypeError`. Der Rückruf landet als Registrierung im Ledger (`_track` → `hermes_cli/plugins_ledger.py:73-89`). Abgebaut wird er von `PluginManager.unload(plugin)` (`plugins_ledger.py:260-292`) in umgekehrter Reihenfolge der Registrierungen (`:241-251`); eine Ausnahme wird geloggt, nicht weitergereicht. Jede Registrierung wird höchstens einmal freigegeben (`plugins_ledger.py:57-66`). Aufrufer: gezieltes Entladen beim Deaktivieren/Neuladen (`hermes_cli/plugin_host.py:268`) und erzwungenes Neuladen `discover_and_load(force=True)` → `unload()` (`hermes_cli/plugins.py:507-508`). | Nach einem überzogenen Laden (`load_timeout_seconds`) wird `on_unload` ignoriert (`hermes_cli/plugins_load_guard.py:34-43`; die Datei hat 43 Zeilen, der alte Beleg reichte schon am vorigen Pin eine Zeile darüber hinaus). Beim Beenden des Gateway-Prozesses fand ich keinen Aufruf von `unload` in `gateway/` (gelesen): ein Daemon-Thread endet dann mit dem Prozess. | gelesen; ausgeführt (k13, `tests/contract/test_hermes_host.py`: `manager.unload("claude_code_sessions")` ruft den Rückruf, der Thread endet, die offene Task ist abgebrochen) |

Abweichung gegen v0.23.6: `PluginContext` hat drei neue Lese-Methoden, `cron_agent_scheduling_allowed`
(`plugins_context.py:240`), `webhook_delivery_platforms` (`:464`) und `active_clients` (`:477`), und bindet
zusätzlich `request_client` aus `hermes_cli/plugin_rpc.py` (`plugins_context.py:927`); das Plugin nutzt keine
davon. Die Signaturen von `register_tool`, `register_skill`, `on_unload` und `inject_message` sind unverändert
(ausgeführt: `inspect.signature`); `get_config`, `state` und `profile_name` liefern dasselbe wie oben (ausgeführt).

## 2. `ctx.spawn_task`

| | |
|---|---|
| Am Pin | ja, `plugins_context.py:264-274` |
| Form | `spawn_task(coro, *, name=None) -> asyncio.Task`; nimmt ein **Coroutine-Objekt**, alles andere → `TypeError("spawn_task expects a coroutine")` |
| Lebensdauer | `asyncio.get_running_loop()` → `loop.create_task`; der Task wird verfolgt, Entladen oder erzwungenes Neuladen bricht ihn ab (`_track(... task.cancel())`). |
| Prozess unter Desktop | Der Gateway-Prozess (siehe §6), genauer: **die Schleife, die beim Aufruf im aufrufenden Thread läuft.** |
| Grenze | Ein Werkzeug-Handler hat keine dauerhafte laufende Schleife. Im Gateway läuft jeder sequentielle Werkzeugaufruf auf einem frischen `DaemonThreadPoolExecutor(max_workers=1)` (`agent/tool_executor.py:954-969`). |

Ausgeführt (Probe im Prozess):

- (a) Sync-Handler auf einem Worker-Thread: `RuntimeError: no running event loop`.
- (b) Async-Handler über `tools.context.run_async`: der Task bekommt einen Tick und bleibt dann hängen ("Task was destroyed but it is pending!"), weil `run_until_complete` (`tools/context.py:462`) nur die Handler-Coroutine abwartet.

Eine laufende Gateway-Schleife gibt es für Plugins nur in zwei Fällen. `async def`-Slash-Befehle werden auf der Gateway-Schleife abgewartet (`gateway/run_inbound_hooks.py:375-418`). Async-Hooks laufen über `ainvoke_hook`. Einen Gateway-Start-Hook gibt es nicht (`VALID_HOOKS`, `hermes_cli/plugins.py:114-233`). Abweichung gegen v0.23.6: neu sind `on_tool_start` und `pre_background_review`; keiner davon startet mit dem Gateway.

Unter `plugins.isolation: host` nutzt `spawn_task` `run_coroutine_threadsafe` auf der Host-Schleife (`hermes_cli/plugin_host_child.py:144`, `:264-267`). Das ist nicht der Default.

### Alternative: async Hook auf der Gateway-Schleife

Ein `async def`-Hook-Callback wird von `ainvoke_hook` auf der Schleife des Aufrufers abgewartet, im Gateway also auf der Gateway-Schleife (`hermes_cli/plugins_dispatch.py:687-696`). Ein `ctx.spawn_task` darin legt den Task dort an, und er überlebt den Hook. Zwei Gateway-Hooks kommen in Frage (`hermes_cli/plugins.py:144-147`):

- `pre_gateway_dispatch` läuft einmal pro eingehender Nachricht, über `ainvoke_hook` (`gateway/run_inbound_hooks.py:127-146`, aufgerufen in `gateway/run_inbound.py:225`).
- `post_gateway_admission` läuft einmal pro zugelassener Nachricht (`gateway/run_inbound_consumer.py:34-58`, über `gateway/run_inbound_hooks.py:98-110` und `gateway/run_inbound.py:1340`, `:1452`). Er ist durch `plugins.hook_callback_timeout` begrenzt (`hermes_cli/plugins_dispatch.py:43-48`). Ein Callback, der nur `spawn_task` ruft und zurückkehrt, bleibt darunter.

**Feuern sie für lokale Desktop-Sitzungen? Nein, nach dem Code (gelesen, nicht ausgeführt).**

- Beide Hooks kehren sofort zurück, solange eine zugelassene Zeile ausgeführt wird (`executing_admission`, `gateway/run_inbound_hooks.py:106-108` und `:139-141`).
- Für `pre_gateway_dispatch` sagt der Docstring es ausdrücklich: ein lokaler CLI/TUI/Desktop-Zug "never fired it" (`gateway/run_inbound_hooks.py:136-138`). Die Doku nennt ihn einen Ingress-Hook, der vor der Zulassung läuft (`apps/docs/content/en/user-guide/features/plugins.md:1264`).
- Lokale Eingaben werden über `SessionAuthority.submit` als Zeile festgeschrieben (`gateway/session_authority.py:1010-1038`). Ausgeführt werden sie in der Drain mit `executing_admission=True` (`gateway/session_ingress.py:389`, `:406`).
- Den Weg vom Desktop-Client bis `submit` habe ich nicht vollständig verfolgt. Deshalb ist "feuert nie für Desktop" aus dem Code abgeleitet, nicht ausgeführt.

**Abwägung:**

- Der Hook-Weg startet den Task erst mit der ersten eingehenden Messaging-Nachricht nach dem Laden, etwa auf Telegram. In einem reinen Desktop-Betrieb startet er nie.
- Ein Werkzeug-Handler kann dem Task nicht direkt Arbeit geben. Er bräuchte eine thread-sichere Übergabe an die Gateway-Schleife, und die gibt es für Plugins nicht als API (§1, §2).
- Der eigene Thread mit `ctx.on_unload` (`plugins_context.py:255-262`) hängt von keinem Ereignis ab. Er läuft aber außerhalb der Gateway-Schleife. `inject_message` ist dafür gebaut (§3, `gateway/run_plugin_injection.py:215`).

**Befund:** vorhanden, aber aus einem Werkzeug-Handler am Pin nicht nutzbar. Es gibt zwei Ersatzwege:

1. ein plugin-eigener Thread, beendet über `ctx.on_unload`;
2. ein async Hook auf der Gateway-Schleife, der nur bei Messaging-Eingang feuert.

Beide sind Entwurfsänderungen gegenüber `docs/architecture.md` und Sache des Maintainers.

## 3. `ctx.inject_message` und `allow_gateway_injection`

| | |
|---|---|
| Am Pin | ja, `plugins_context.py:433-440` |
| Form | `inject_message(content, role="user", *, session_key=None, origin=None) -> bool`; `True` heißt nur **eingeplant**, siehe "Was `True` und `False` heißen" unten |
| Routing | `hermes_cli/plugins_injection.py:12-70`: zuerst die CLI-REPL. Die Gateway-Erlaubnis wird in Zeile 36 geprüft, noch vor dem TUI-Injektor. Dann kommt der TUI/Desktop-Injektor (`tui_gateway/plugin_inject.py:24-66`), dann der Gateway-Injektor. |
| Erlaubnis | `plugins.entries.<plugin_id>.allow_gateway_injection: true` in der Konfiguration des **eigenen** Profils des Plugins (`plugins_context.py:518-526`). Ausgeführt: ohne den Eintrag liefert der Aufruf `False` und loggt eine Warnung. |
| Thread-Sicherheit | `_schedule_plugin_message_injection` plant mit `safe_schedule_threadsafe` auf die Gateway-Schleife (`gateway/run_plugin_injection.py:154-232`, `:215`). Ein Aufruf aus einem fremden Thread ist vorgesehen. |
| Injektor installiert | Gateway beim Start (`gateway/run_startup.py:1760`); TUI-Injektor in `hermes_cli/web_server_app.py:80` und `tui_gateway/entry.py:337` |

Über `session_key` (`gateway/run_plugin_injection.py:311-358`) gibt es zwei Wege:

- **Lokale Sitzungen (Desktop, Platform.LOCAL)** prüft `_plugin_local_session` (`:295-309`). Die Sitzung muss als **lebende** `LiveSession` in `authority.sessions` stehen, mit `route == session_key`. Sonst wird abgelehnt: "is not a live local session".
- **Messaging-Sitzungen (Telegram)** laufen über den Adapter bzw. `_admit_plugin_injection` (`:489-518`, `admit_automation`) und die Freigabe-Prüfung `_plugin_injection_authorized` (`:328`).

Über `origin` (`:430-460`) wird abgelehnt, solange der Chat noch keine menschliche Nachricht zugelassen hat (`:443`).

**Desktop-Ruhestand:** `gateway/session_retirement.py:1-61` nimmt eine geschlossene lokale Unterhaltung, die niemand ansieht, aus `authority.sessions` heraus (`_RETIRABLE = {LOCAL, API_SERVER}`, `:15`). `_plugin_local_session` stellt sie nicht wieder her. Eine geschlossene, nicht angesehene Desktop-Unterhaltung lässt sich also **nicht wecken**; die Injektion wird abgelehnt. Das ist gelesen, nicht ausgeführt. Telegram-Sitzungen gehen nicht in den Ruhestand. Abweichung gegen v0.23.6: `_pinned` (`:30`) hält eine Unterhaltung jetzt auch, solange `live.shown` Einträge hat (eine Antwort, die eine volle Platte ungespeichert beendete, `gateway/session_authority.py:95-98`); für das Wecken ändert das nichts.

Die Doku bestätigt das: `apps/docs/content/en/user-guide/features/plugins.md:1171-1259` (Injecting Messages). Desktop braucht den dauerhaften Schlüssel; dort stehen auch die Regeln für `False` und das YAML der Erlaubnis.

### Was `True` und `False` heißen

Gelesen, nicht ausgeführt:

- **Sofort `False`** kommt, wenn der Gateway nicht läuft (`gateway/run_plugin_injection.py:165-166`). Mit Schlüssel ebenso, wenn `_plugin_session_key_admissible` ablehnt (`:184-186`, `:263-275`):
  - eine bekannte lokale Sitzung, die nicht lebt, also eine ruhende Desktop-Unterhaltung (`:272-274` → `_plugin_local_session` `:295-309`);
  - eine Messaging-Sitzung eines anderen Profils (`:277-293`).
- **`True`** heißt nur, dass der Dispatch auf der Gateway-Schleife eingeplant wurde (`:191-219`). Ein unbekannter Schlüssel wird erst beim Dispatch entschieden (`:264-269`). Eine Ablehnung dort, etwa einer Messaging-Sitzung, oder ein Fehler wird **nur geloggt**: "was not routed" bzw. "injection failed" (`:221-232`). Der Aufrufer hat dann schon `True` bekommen.
- Für k13 folgt: Ein `True` ist keine Zustellbestätigung. Ob der Zug lief, steht nur im Gateway-Log.

### Aufruf ohne Schlüssel

`inject_message(text)` ohne `session_key` und ohne `origin` geht über den Gateway-Injektor. Den TUI-Injektor fragt `inject_plugin_message` nur, wenn ein Schlüssel gegeben ist (`hermes_cli/plugins_injection.py:27-32`, `:45`, `:58-61`). Der Gateway liest dabei `bound_session_key()` im Kontext des Aufrufers und wählt das Ziel (`gateway/plugin_keyless_inject.py:1-16`, `gateway/run_plugin_injection.py:168-175`):

1. Ist im aufrufenden Kontext eine lokale Sitzung gebunden (Slash-Befehl, Hook oder Werkzeug in ihrem Zug), geht die Nachricht dorthin.
2. Ohne gebundene Sitzung, also aus einem eigenen Thread des Plugins oder einem Timer, geht sie nur an die eine klassische CLI-Sitzung (`hermes chat`) des Profils mit angehängtem Betrachter. TUI-, Desktop- und Messaging-Sitzungen werden so nie gewählt (`apps/docs/content/en/user-guide/features/plugins.md:1212`).
3. Sonst wird abgelehnt mit `False`. Aus dem Kontext eines Messaging-Chats (Telegram) ist der schlüssellose Aufruf immer abgelehnt (`gateway/plugin_keyless_inject.py:88-90`).

Für das Wecken aus einem Hintergrund-Thread taugt der schlüssellose Aufruf deshalb nicht. Der Schlüssel muss im Handler gelesen und mitgegeben werden.

### Wie der Handler den Schlüssel der aufrufenden Unterhaltung bekommt

Nicht als kwarg (§1), sondern nur über die Kontextvariable:

- `gateway.session_context.bound_session_key()` (`gateway/session_context.py:163-167`). Es gibt keinen `os.environ`-Rückfall; `""` heißt ungebunden.
- oder `get_session_env("HERMES_SESSION_KEY")` (`gateway/session_context.py:269-274`, Rumpf ab `:270`). Diese Funktion fällt auf `os.environ` zurück (`:274`).

Gebunden wird pro Zug von `GatewayRunner._set_session_env` (`gateway/run.py:3681-3713`). Das ruft `gateway/run_turn_prepare.py:896` für lokale und Messaging-Züge gleichermaßen.

Der Aufbau des Schlüssels steht in `gateway/session.py:752-794` (`<ns>:<platform>:<chat_type>:…`; Doku-Beispiel `agent:main:telegram:dm:<id>`). Lokale Schlüssel erzeugt `session_store._generate_session_key(source)` (`gateway/session_local.py:427`).

Ausgeführt mit simulierter Bindung:

- Der Handler bekommt `session_id` als kwarg, `session_key` kommt nicht als kwarg.
- `bound_session_key()` liefert den Schlüssel auch auf einem Worker, der mit `propagate_context_to_thread` gestartet wurde.

Ein eigener Thread des Plugins muss mit `contextvars.copy_context()` gestartet werden, sonst ist der Schlüssel dort leer. Es ist besser, den Schlüssel im Handler zu lesen und mitzugeben.

## 4. `ctx.llm`

| | |
|---|---|
| Am Pin | ja, `plugins_context.py:190-198`; `agent/plugin_llm.py:467-620` |
| Synchron | `complete(messages, *, provider, model, temperature, max_tokens, timeout, agent_id, profile, purpose, task)` und `complete_structured(*, instructions, input, json_schema, json_mode, schema_name, system_prompt, …)` |
| Async | `acomplete`, `acomplete_structured`. Ausgeführt: `complete` ist keine Coroutine-Funktion, `acomplete` schon. |
| Ergebnis | `PluginLlmCompleteResult` / `PluginLlmStructuredResult`; der Antworttext ist `.text` (`agent/plugin_llm.py:61-69`: `text`, `provider`, `model`, `agent_id`, `usage`, `audit`). `complete` steht in `:486-498`. |
| Modellwahl | Default ist das aktive Hauptmodell des Nutzers über `agent.auxiliary_client.call_llm`. Ein eigener Schlüssel geht ohne Freigabe-Flag: `task=<key>`, registriert mit `ctx.register_auxiliary_task(key, *, display_name, description, defaults=None, inherit_from=None)` (`plugins_context.py:749-771`). Der Schlüssel darf nur Buchstaben, Ziffern und `_` enthalten, kein eingebauter Task sein und keinem anderen Plugin gehören; dasselbe Plugin darf ihn neu registrieren (`hermes_cli/plugins_aux_tasks.py:16-39`). `task=` lässt `_check_task` nur für einen vom Plugin selbst registrierten Schlüssel durch, sonst `PluginLlmTrustError` (`agent/plugin_llm.py:184-236`; Eigentum über `get_plugin_auxiliary_tasks`, `:194-196`). Defaults sind Provider `auto`, Modell `""`, Timeout 60 (`hermes_cli/plugins_aux_tasks.py`); der Nutzer stellt `auxiliary.<key>` ein. |
| Grenzen | Eigene `provider`/`model` brauchen `plugins.entries.<id>.llm.allow_provider_override` / `allow_model_override`, optional die Listen `allowed_models` / `allowed_providers` (`agent/plugin_llm.py:121-180`). |

## 5. Telegram: Rückfrage und Hinweise

- **`clarify` zeigt Knöpfe.** Der Adapter schickt nummerierte InlineKeyboard-Knöpfe und "Other" (`plugins/platforms/telegram/adapter.py:3900-3920`). Der Callback `cl:<id>:<idx>` wird in `:4477-4501` behandelt; wer antworten darf, regelt `gateway/approval_actor.py:180-217`. Das ist gelesen; auf Telegram wurde es nicht ausgeführt.
- **So kommt die Wahl zurück:** als Ergebnis des `clarify`-Werkzeugs in den laufenden Zug. Das Modell muss danach selbst das Plugin-Werkzeug aufrufen; einen direkten Rückweg zum Plugin gibt es nicht.
- **Timeout:** `agent.clarify_timeout` steht per Default auf **90 s** (`hermes_cli/config_defaults.py:214`, im `agent`-Block ab `:59`). Das weicht vom verksted-Dokument ab (dort 3600 s).
- **Hinweis ohne Zug:** `ctx.post_message(text)` (`plugins_context.py:501-510` → `hermes_cli/plugin_messages.py:177`) postet an die per `bound_session_key()` gebundene Sitzung. Ein mit `copy_context` gestarteter Thread behält die Bindung. Auf Telegram geht das über den normalen Versand des Adapters und wird an Ort und Stelle editiert; auf Desktop erscheint ein Toast. Unter Isolation `host` steht es nicht zur Verfügung. Doku: `apps/docs/content/en/user-guide/features/plugins.md:1034-1086` (Posting a live message).
- `ctx.post_card` (`hermes_cli/plugins_capability_ctx.py:122`) ist experimentell und braucht die Fähigkeit `conversation.cards`. Auf Messaging-Plattformen zeigt der Core nichts an.
- Einen nativen Telegram-Weg gäbe es über `register_telegram_handler` / `register_platform_handler` (`plugins_context.py:727-747`). Der Entwurf schließt einen eigenen Sendeweg zu Telegram aus.

## 6. Prozessaufbau

- Desktop ruft `hermes gateway ensure` (`apps/desktop/electron/local-gateway.ts:1-26`, `:238`). Das startet `python -m hermes_cli.main gateway run --quiet` (`hermes_cli/gateway_runtime_start.py:139-205`). `--quiet` unterdrückt nur stderr (`hermes_cli/subcommands/gateway.py:74`). Desktop startet ohne `idle_exit`; der Prozess ist abgelöst und überlebt die App.
- "Genau ein Gateway pro Host bedient jedes Profil" (`gateway/host_attach.py:304`; `gateway/run_bootstrap.py:80-85`). `multiplex_profiles: True` ist Default (`config_defaults.py:2115`, Block `gateway`), `turn_isolation: False` ebenso (`config_defaults.py:982`).
- Die Doku sagt dazu: Hooks, Werkzeuge und injizierte Züge aller Chats und aller lokalen Sitzungen (CLI, TUI, Desktop) laufen im einen Gateway-Prozess (`apps/docs/content/en/user-guide/features/plugins.md:1262`).
- **Daraus folgt:** Desktop-Werkzeuge, Telegram-Züge und `inject_message` teilen sich einen Prozess, **wenn** Telegram auf demselben Host im selben Hermes-Home bzw. Profilsatz konfiguriert ist. Ob das beim Maintainer so ist, lässt sich aus Code nicht entscheiden.
- Desktop kann außerdem in WSL laufen (WSLg; `apps/desktop/electron/bootstrap-platform.ts`, `apps/desktop/electron/entry.ts:59-72`) oder sich mit ssh-/Remote-Backends verbinden (`apps/desktop/electron/connection-registry.ts`).
- Werkzeug-Deadline: `_DEFAULT_CONCURRENT_TOOL_TIMEOUT_S = 420.0` (`agent/tool_executor.py:144`); sequentiell über `_resolve_sequential_tool_timeout` (`:857`).
- Weitere Schnittstellen sind vorhanden, aber nicht weiter geprüft: `side_question`, `fork_session`, `register_idle_task` (Takt in Stunden) und `register_approval_transport` (`plugins_context.py:276`).

## 7. Windows

- **ssh aus dem PATH:** Hermes' eigenes SSH-Backend sucht `shutil.which("ssh")` und ruft `["ssh", …]` aus dem `PATH` (`terminal_backends/ssh.py:29-40`, `:213`). Unter Windows ist das das mitgelieferte OpenSSH, falls es installiert ist.
- **Kein ControlMaster unter Windows** (`_SSH_MULTIPLEX = os.name != "nt"`, #73927). Jeder Aufruf öffnet eine neue Verbindung.
- **Konsolenfenster:** Das Gateway besitzt unter Windows eine versteckte Konsole, die seine Kinder erben (`hermes_cli/gateway_windows.py:802-815`). Hermes übergibt trotzdem vielerorts `CREATE_NO_WINDOW`, zum Beispiel in `tools/code_execution_env.py:249`. Für `ssh` empfohlen.
- **Kein `DETACHED_PROCESS`** (`hermes_cli/_subprocess_compat.py:174-183`, k138): Es hebt `CREATE_NO_WINDOW` auf, und ein Kind ohne Konsole lässt jedes Konsolenprogramm darunter eine eigene öffnen. Mit `CREATE_NO_WINDOW` allein erben alle die versteckte. Das Plugin startet seine Leseaufrufe ohne ssh so (`remote._run_local`).
- **Frist und Pipes** (`_subprocess_compat.py:1280-1303`): Nach einer Frist hält ein übrig gebliebener Enkel die Pipes offen, und das Lesen blockiert; `taskkill /T` verfehlt unter MSYS ein Programm, dessen Starter schon beendet ist. Das Plugin schreibt die Ausgabe deshalb in temporäre Dateien.
- **Installations-Scan** (`tools/skills_guard.py:239`, `:442`, `hermes_cli/plugins_install_scan_context.py:781-789`): `os.environ` nur als `.get(…)`, von `/proc/self` nur harmlose Blätter (`mountinfo`, `stat`, …), `ns` gilt als „high“. `here.py` erkennt den Namensraum deshalb an der Kennung des Wurzel-Mounts und der Startzeit von Prozess 1.
- **Umgebung:** Die Gateway-Umgebung erbt `os.environ` des startenden Clients (`hermes_cli/gateway_runtime_start.py:168`). `PATH` und `SSH_AUTH_SOCK` hängen also davon ab, wer das Gateway zuerst gestartet hat.
- **Offen:** Läuft das Backend des Maintainers nativ unter Windows oder in WSL? Davon hängen der `ssh`-Binärpfad, das Hermes-Home (`%LOCALAPPDATA%\hermes` gegen `~/.hermes` in WSL) und der Agent-Socket ab. Aus Code nicht entscheidbar; den Maintainer fragen.

Nichts davon wurde unter Windows ausgeführt.

## 8. Antworten für Aufgaben 12/13

- **Schlüssel der aufrufenden Unterhaltung:** `gateway.session_context.bound_session_key()` im Handler, nicht als kwarg (§3).
- **`ctx.llm`:** synchron `complete`/`complete_structured`, async `acomplete`/`acomplete_structured`. Das Modell ist das Hauptmodell oder ein eigener `register_auxiliary_task`-Schlüssel (§4).
- **`spawn_task`:** nimmt eine Coroutine, kein Callable, und braucht eine laufende Schleife. Aus einem Werkzeug-Handler ist es nicht nutzbar (§2).
- **Skill:** `ctx.register_skill(name, path, description="", frontmatter=None)` mit `path` auf die `SKILL.md`; heißt danach `<Manifest-name>:<name>`, seit k129 `claude-code-sessions:claude-code-sessions` (§1, §8g).
- **k13, `HermesHost` (`claude_code_sessions/hermes_host.py`):** benutzt genau `get_config`,
  `state`, `on_unload`, `inject_message(text, role="user", session_key=…)`, `llm.complete(…, task=…)`
  mit `.text` und `register_auxiliary_task` (Schlüssel `claude_code_sessions_judge`), Belege in §1, §3
  und §4. `inject_message` mit Rolle `user` reicht den Text unverändert weiter; eine andere Rolle
  bekäme ein `[role] `-Präfix (`hermes_cli/plugins_injection.py:17`). Läuft eine klassische CLI-REPL im
  Prozess, nimmt sie jede Nachricht ohne `origin` an, auch mit fremdem Schlüssel
  (`plugins_injection.py:19-23`, Bedingung in Zeile 20). Ausgeführt am Pin mit einem echten `PluginContext`
  (`tests/contract/test_hermes_host.py`); ohne laufendes Gateway, mit einem Rekorder anstelle von
  `inject_plugin_message` und einem festen `sync_caller` für `ctx.llm`.
- **k13, Profil-Kontext des Schleifen-Threads (W1):** `register` läuft unter
  `_plugin_home_scope(self.owner_home)` (`hermes_cli/plugins_loader.py:687-690`), das den Home-Pfad als
  ContextVar bindet (`set_hermes_home_override`, `plugins_loader.py:191-197`), in einem Lade-Thread, der mit
  `contextvars.copy_context().run` startet (`plugins_loader.py:140-142`). `get_hermes_home()` liest diese
  Bindung zuerst (`hermes_constants.py:249-256`), `ctx.state` legt `state.json` darunter ab
  (`hermes_cli/plugins_state.py:140-143`). Der eigene Schleifen-Thread erbt den Kontext nicht: `HermesHost`
  hält beim Bau nur das Home (`str(get_hermes_home())`) und plant jede Coroutine in einem frischen
  `contextvars.Context()` ein, in dem nur `set_hermes_home_override(home)` gesetzt ist
  (`run_coroutine_threadsafe` übernimmt den Kontext des Aufrufers, `asyncio.to_thread` kopiert ihn weiter).
  Ausgeführt am Pin (`tests/contract/test_hermes_host.py`, Profil-Zustand).
- **k14, kein Lade-Kontext in der Hintergrundarbeit (T12):** Der Lade-Thread setzt außer dem Home auch
  `_IN_PLUGIN_LOAD` (`hermes_cli/plugins_loader.py:53-55`, gesetzt `:131-138`); `in_plugin_load_worker()`
  (`:62-64`) ist dort wahr. Eine Kopie des ganzen Bau-Kontexts trüge das in jede Hintergrundarbeit. Deshalb
  der frische Kontext oben. `set_hermes_home_override(path)` (`hermes_constants.py:32-49`) ruft ohne
  gebundenen Scope nur `hermes_scope.push_state(home=…)` (`hermes_scope.py:291-298`); in einem frischen
  Kontext ist kein Scope gebunden (`current_scope()` → `None`, `hermes_scope.py:239-246`), also ändert der
  Aufruf nur das Home. Ausgeführt am Pin: `tests/contract/test_hermes_host.py` (Bau in Hermes'
  `run_with_load_deadline`, Schleife und `to_thread` melden `in_plugin_load_worker()` falsch, Pfade im
  Profil des Baus). Unter einem gebundenen Hermes-Scope (Desktop gehostet) nicht ausgeführt.
- **k13, Prozessende trotz blockierendem Aufruf (G1):** Die Arbeiter des Standard-`ThreadPoolExecutor`
  werden beim Beenden des Interpreters gejoint; ein hängender `asyncio.to_thread`-Aufruf hielte den
  Prozess offen. Hermes hat dafür `DaemonThreadPoolExecutor` (`agent/daemon_pool.py:1-10`, `:25`), der aber
  CPython-Interna nachbildet (`:36-37`, `concurrent.futures.thread._worker`). `HermesHost` setzt deshalb als
  Standard-Executor seiner Schleife eine eigene Unterklasse, die je Aufruf einen Daemon-Thread startet
  (`set_default_executor` verlangt einen `ThreadPoolExecutor`). Ausgeführt unter Python 3.14 der
  Pin-venv (`tests/unit/test_hermes_host_unit.py`, Prozessende unter 4 s). Abweichung gegen v0.23.6:
  `DaemonThreadPoolExecutor.submit` trägt jetzt den Profil-Scope des Aufrufers mit (`hermes_scope.carry`,
  `agent/daemon_pool.py:28-34`); `HermesHost` nutzt die Klasse nicht, für ihn ändert sich nichts.

## 8a. Werkzeuge (k14)

`claude_code_sessions/__init__.py` registriert `claude_hosts`, `claude_sessions`, `claude_inbox` mit
`ctx.register_tool(name, "claude_code_sessions", schema, handler, is_async=False, description=…)` (§1).
"gelesen" und "ausgeführt" wie oben; "Contract" heißt `tests/contract/test_tools_contract.py`.

| Schnittstelle | Beleg | Befund | Wie |
|---|---|---|---|
| Rückgabe eines Handlers | `tools/registry.py:1000-1015` (`_normalize_handler_result`) | Nur `str` (oder die Multimodal-Hülle `{"_multimodal": True, "content": [...]}`) geht durch; alles andere wird zu `tool_error("Tool handler returned unsupported result type: …")`. Die Werkzeuge geben JSON-Text zurück. | gelesen; ausgeführt (Contract: `list` kommt als `str` mit gültigem JSON an) |
| Ausnahme im Handler | `tools/registry.py:1040-1050` | wird gefangen, geloggt und als `{"error": "Tool execution failed: …"}` zurückgegeben; die Werkzeuge werfen trotzdem nie, sie melden `status: error` | gelesen |
| Pflicht- und fremde Argumente | `tools/arg_validation.py:26-35` (`_closed_parameters`: nur eingebaute Werkzeuge), `:70-103` (`_closed_schema_refusal`: nur mit `additionalProperties: false`), `:105-129`; Aufruf `tools/registry.py:1027-1029` | Für ein Plugin-Schema ohne `additionalProperties: false` prüft Hermes beim direkten Aufruf **weder `required` noch fremde Namen**; der Handler meldet eine fehlende `action` selbst. | gelesen; ausgeführt (Contract) nur der Gutfall |
| Typ-Reparatur | `tools/calls.py:405` → `tools/arg_coercion.py:22-88`, `:283-292` | schema-geführt: `"true"`/`"false"` → bool bei `type: boolean`, Zahlen-Text → int, JSON-Text → Liste/Objekt. `confirm` (als `boolean` deklariert) kommt auch als `"true"` als `True` an. | gelesen, nicht ausgeführt |
| Kontext-kwargs | `tools/calls.py:316-329`, `tools/registry.py:1176-1186` | Der Handler `handle(args, **_context)` nimmt alles an und reicht nur `args` weiter (§1) | gelesen |
| Home während `register` | `hermes_cli/plugins_loader.py:190-197` (`_plugin_home_scope`), `:687-690`; ein Manager pro Home `hermes_cli/plugins.py:849-857`, `:946-965`; `get_hermes_home` `hermes_constants.py:249-256` | `register(ctx)` läuft mit dem Home des Plugin-Managers gebunden. `HermesHost` liest es beim Bau; die Verzeichnisdatei ist `<home>/claude-code-sessions.yaml` (`HermesHost.registry_path`). | gelesen; ausgeführt (Contract: Datei in `HERMES_HOME` gefunden) |
| Schlüssel der Unterhaltung | `gateway/session_context.py:163-167` (`bound_session_key`), `:153` (`scoped_session_key`); Handler-Worker mit `propagate_context_to_thread` `agent/tool_executor.py:55`, `:969` | `HermesHost.current_session_key()` liest `bound_session_key()` im Handler, `""` ungebunden; Import im Aufruf | ausgeführt (Contract: ungebunden `""`, unter `scoped_session_key(KEY)` der Schlüssel) |
| Tool Search | `hermes_cli/config_defaults.py:1936` (`tools.tool_search.enabled: "auto"`), `tools/schemas.py:362-376`, `tools/deferral.py:449-463` | „auto" = „on": sobald ein aufschiebbares Werkzeug existiert, stehen Plugin- und MCP-Werkzeuge im Modell-Array nur hinter `tool_search`/`tool_describe`/`tool_call`. Plugin-Werkzeuge sind aufschiebbar. | gelesen; ausgeführt vom Test-Writer (Probe `definitions_served`) |
| `tool_call` prüft Argumente | `tools/deferral.py:137-208`, Aufruf `tools/calls.py:233` | Bei aufgeschobenen Werkzeugen prüft Hermes `required` und das ganze Schema per jsonschema (nach der Typ-Reparatur); ein Verstoß ruft den Handler nicht auf. Das Schema muss also stimmen (`enum` für `permission_mode`, `decision`; `entries.items.required`). | gelesen |
| Werkzeug-Deadline | `agent/tool_executor.py:144`, `:857-864` | 420 s; sequentiell `timeouts.tools.sequential_call` mit Rückfall auf 420 (§6). `send` wartet höchstens 300 s. | gelesen |

Abweichung gegen v0.23.6 (gelesen):

- Die Typ-Reparatur behandelt jetzt auch eine Eigenschaft ohne `type` mit `anyOf`/`oneOf` wie eine Typ-Liste
  (`_union_branch_types`, `tools/arg_coercion.py:91-114`), und Zahlen-Text wird zuerst mit `int` gelesen, große
  Ganzzahlen behalten ihre Genauigkeit (`_coerce_number`, `:244-271`). Die Schemas des Plugins haben keine solchen
  Unionen; für `confirm`, `entries` und die übrigen Felder ändert sich nichts.
- Nach `pre_tool_call` und den Wächtern feuert der neue Beobachter-Hook `on_tool_start` (`tools/calls.py:477-480`).
- Der Handler wird jetzt über `device_dispatch` gerufen (`tools/calls.py:352-354`,
  `tools/user_device/dispatch.py:187-202`). Ein Argument `device` lenkt nur eingebaute Werkzeuge um; ein
  Plugin-Werkzeug bekommt seine Argumente unverändert, `device` eingeschlossen.

## 8b. Einstellungen aus `config_schema` (k25)

`plugin.yaml` deklariert nur `ssh_command` (`type: list`, Default `["ssh"]`); `HermesHost.ssh_command()`
liest es mit `ctx.get_config("ssh_command", ["ssh"])` (§1) bei jedem Bau eines `Remote`
(`tools.remote_factory`, also je Werkzeugaufruf) und ein laufender Wächter zu Beginn jedes Durchgangs
(`watcher.Watcher._take_ssh_command`, k28). Eine Änderung gilt damit ohne Neuladen ab dem nächsten
Werkzeugaufruf und dem nächsten Durchgang; ein schon laufender ssh-Aufruf oder Bote behält sein Programm.
Sie gilt für alle Hosts. Ein ungültiger Wert wird vom `HermesHost` (Werkzeuge, Wächter) je Wert einmal
gewarnt, vom `PageHost.ssh_command` der Seite bei jedem Lesen. Ein Lesen kostet am Pin
rund 0,5 ms, nach einer Änderung der `config.yaml` einmal rund 20 ms (Hermes liest die Datei nur neu, wenn sie
sich geändert hat; ausgeführt über `load_config_readonly()`). Es ist die einzige Einstellung, die der Code liest (k29): die Takte
des Wächters sind feste Konstanten (`watcher.POLL_S` 5 s, `watcher.SESSIONS_S` 60 s), keine Einstellungen.
`registry_path` ist entfallen: die Verzeichnisdatei liegt fest unter
`<HERMES_HOME>/claude-code-sessions.yaml` (§8a, Home während `register`). "ausgeführt" heißt hier: mit
der Pin-venv gegen den echten `plugin.yaml` unter einem Wegwerf-Home in `.dev/scratch/`.

| Schnittstelle | Beleg | Befund | Wie |
|---|---|---|---|
| Typ `list` im Manifest | `hermes_cli/plugins_manifest.py:44-47` (`_CONFIG_SCHEMA_TYPES`), `:143-160` | `list`/`array` sind bekannte Typen (erwartet `list`); ein unbekannter Typ würde nur gewarnt. | gelesen |
| Prüfung beim Laden | `hermes_cli/plugins_loader.py:666-684`, Aufruf `hermes_cli/plugins.py:649`; `plugins_manifest.py:207-233` | Ein Wert, der kein `list` ist, gibt eine Warnung im Hermes-Log, blockiert das Laden aber nicht. Der Wert kommt also trotzdem bei `get_config` an; das Plugin prüft selbst und fällt auf `("ssh",)` zurück. | gelesen; ausgeführt (`"ssh"` → `… should be list (got str)`) |
| Anzeige im Plugins-Hub und in `hermes plugins config` | `hermes_cli/plugins_settings/fields.py:25-31` (`list` → Feldtyp `json`), `:90-126`; Liste der Plugins `tui_gateway/methods_tools.py:1677`; Desktop-Formular `apps/desktop/src/app/settings/plugin-settings-form.tsx:117`, `:133-141`, `:227`; CLI `hermes_cli/plugins_settings/cli.py:145-164` | Gezeigt und bearbeitet als JSON-Feld (Desktop: JSON-Text, CLI: JSON oder YAML), nicht als Liste von Zeilen. Wert ohne Eintrag in `config.yaml`: der Default `["ssh"]`. | ausgeführt (`plugin_settings_fields` → `('ssh_command', 'json', ['ssh'])`); Desktop-Formular gelesen |
| Speichern | `hermes_cli/plugins_settings/fields.py:33-35`, `:129-153`; Desktop-RPC `tui_gateway/methods_tools.py:1846-1875` | Ein Text wird abgelehnt, **eine Abbildung (`{a: b}`) aber angenommen**, weil `json` Liste und Abbildung zulässt; das fängt erst `HermesHost.ssh_command()`. Ein nicht deklarierter Schlüssel (`registry_path`) wird abgelehnt. Speichern lädt das Plugin **nicht neu** (nur das Ereignis `settings.changed`); deshalb liest das Plugin die Einstellung je `Remote` und je Durchgang des Wächters, nicht einmal in `register`. | ausgeführt (Text abgelehnt, Abbildung gespeichert, `registry_path` abgelehnt); RPC gelesen |

## 8c. Bestätigung über Hermes' Freigabe: `pre_tool_call` → `request_tool_approval` (k50)

Entscheidung auf k50: ein `pre_tool_call`-Hook des Plugins gibt für einen Aufruf mit `confirm: true` auf
einer bestätigungspflichtigen Aktion (Entwurf §11) `action: approve` zurück; Hermes fragt den Nutzer.
"ausgeführt" heißt hier: mit `.dev/venv/bin/python` unter Wegwerf-Homes in `.dev/scratch/k50-probe/`, mit
einem Probe-Plugin (ein Werkzeug, ein Hook, der `approve` mit `rule_key = "k50_probe:" + tool_call_id`
zurückgibt), aufgerufen über `tools.calls.handle_function_call`; die CLI-Rückfrage über `input()` mit
`HERMES_INTERACTIVE=1` und einer Antwort auf stdin, `approvals.timeout: 5`, `plugins.hook_callback_timeout: 1`.
Kein Modell, kein Gateway, kein Desktop, kein Telegram. **Nicht unter Windows ausgeführt.** Am Pin v1.0.7 lief
dieselbe Probe erneut unter `.dev/scratch/k101-probe/` (alle Fälle der Spalte "Wie"; Texte wie unten), dazu
`tests/contract/test_confirm_gate_contract.py` und `tests/contract/test_confirm_gate_serve.py` in `make test`.

### Hook: Registrierung, Aufruf, Rückgabe

| Schnittstelle | Beleg | Befund | Wie |
|---|---|---|---|
| Registrieren | `plugins_context.py:840-842` → `hermes_cli/plugins_dispatch.py:634-651`; Name in `hermes_cli/plugins.py:114-116` (`VALID_HOOKS`) | `ctx.register_hook("pre_tool_call", callback)` → `PluginRegistration` (mit `on_unload` abgebaut wie alles im Ledger, §1). | gelesen, ausgeführt |
| kwargs | `hermes_cli/plugins.py:1311-1331`; `telemetry_schema_version` `plugins_dispatch.py:322-323`; Kürzung auf die Signatur `plugins_dispatch.py:281-294` | `tool_name`, `args` (immer ein dict), `task_id`, `session_id`, `tool_call_id`, `turn_id`, `api_request_id`, `conversation_id`, `middleware_trace`, `telemetry_schema_version`. Ein Rückruf mit `**kwargs` bekommt alles. | ausgeführt (genau diese Namen) |
| Rückgaben | `hermes_cli/plugins.py:1291-1296` (`_PreToolCallDirective`: `action`, `message`, `rule_key`, `modified_args`), `:1332-1363` | `{"action": "block", "message": str}` (ohne Text ignoriert); `{"action": "approve", "message"?, "rule_key"?}`; `{"action": "modify", "args": dict}` (flach über die Argumente gemischt, mehrere sammeln sich an). Alles andere wird ignoriert. | gelesen |
| Mehrere Hooks | `hermes_cli/plugins.py:1316-1322`, `:1351-1362` | `block` vor `approve` vor nichts, unabhängig von der Reihenfolge; unter mehreren `approve` gewinnt das erste gültige (Text und `rule_key` des ersten). Ein `block` eines fremden Plugins sticht unser `approve`. | gelesen |
| sync/async | `plugins_dispatch.py:295-304` (`_invoke_hook_callback`, Awaitables über `resolve_plugin_command_result` `:243-276`), `:674-730` (`ainvoke_hook`) | Beides geht; ein `async def`-Rückruf läuft auf dem Synchron-Pfad in einem Hilfs-Thread mit eigener Schleife. Der Hook bleibt sync. | gelesen |
| Thread, Prozess | `plugins_dispatch.py:415-496` (`_run_hook_callback_bounded`: `contextvars.copy_context()` `:454`, Daemon-Thread `hermes-hook-<name>` `:478`); `isolation: host`: `hermes_cli/plugin_host_child.py:1-7` | Jeder `pre_tool_call` läuft je Aufruf auf einem eigenen Daemon-Thread mit kopiertem Kontext, im selben Prozess wie der Werkzeug-Handler. Im Modus `host` laufen Hook und Handler beide im Plugin-Host-Prozess. Ein gemeinsamer Speicher von Hook und Handler braucht also eine Sperre, kein Dateiformat. | ausgeführt (Hook-Thread `hermes-hook-_hook`, gleiche PID wie der Handler) |
| Frist des Hooks | `plugins_dispatch.py:212-213` (30 s, höchstens 600), `hermes_cli/plugins.py:257-282` (`plugins.hook_callback_timeout`), `plugins_dispatch.py:62`, `:353-382` | Läuft der Rückruf über die Frist oder noch vom letzten Mal, wird der Aufruf **blockiert** (`pre_tool_call plugin '<plugin>' timed out or is still running (disable or fix plugin '<plugin>' if tools remain blocked)`, `plugins_dispatch.py:342-350`; das Plugin kommt aus `track_hook` `:634-647`); danach 60 s Sperre für den Rückruf. Der Hook darf also nie ssh rufen. Abweichung gegen v0.23.6: der Text nennt jetzt das Plugin; vorher `pre_tool_call plugin callback timed out or is still running` (bleibt der Rückfall ohne bekanntes Plugin). | ausgeführt (Rückruf schläft 3 s bei Frist 1 s → blockiert mit `… plugin 'k50probe' timed out …`, Handler nicht gerufen) |
| Ausnahme im Hook | `plugins_dispatch.py:110-125`, `:378-382` | Wird zu `block` mit Text `pre_tool_call plugin callback <name> (plugin '<plugin>') raised <Typ>: …` (Fehlertext auf 200 Zeichen gekürzt). Abweichung gegen v0.23.6: `(plugin '<plugin>')` ist neu. | ausgeführt (`RuntimeError` → blockiert mit `… _hook (plugin 'k50probe') raised RuntimeError: probe hook failure`, Handler nicht gerufen) |
| Ausnahme im Verteiler | `tools/calls.py:262-273`; `agent/tool_executor.py:667-681`; `agent/agent_runtime_helpers.py:1968-1980` | Wirft `_dispatch_pre_tool_call_hooks` selbst (nicht ein Rückruf), schlucken alle drei Aufrufer die Ausnahme und **führen das Werkzeug aus** (offen). | gelesen |
| Welche Argumente der Hook sieht (Agentenschleife) | `agent/tool_executor.py:181-192` (`_parse_tool_arguments`: „without repairing or coercing"), `:396-438`, `:458-462` (Brücke `tool_call` vor dem Hook ausgepackt), `:764-846` (Anfrage- und Ausführungs-Middleware, dann `_dispatch_authorized_once` `:684-717` mit dem Hook), `:1744-1760` (`handle_function_call(..., skip_pre_tool_call_hook=True)`), Typ-Reparatur erst `tools/calls.py:405` | Der Hook sieht den echten Werkzeugnamen und die Argumente nach jeder Middleware, **vor der Typ-Reparatur**: `confirm` kann als `"true"` ankommen, das der Handler danach als `True` bekommt (`tools/arg_coercion.py:283-285`, auch `" TRUE "`); `entries` kann als JSON-Text ankommen. Sonst bekommt der Handler dieselben Argumente wie der Hook (oder die per `modify` geänderten). | gelesen |
| … (direkter Pfad) | `tools/calls.py:393-498`: Typ-Reparatur `:405`, Brücke `:423-455`, Anfrage-Middleware `:466-467`, Hook `:473`, Ausführungs-Middleware `:356-361` | Über `handle_function_call` ohne `skip` (execute_code-RPC, Brücken) sieht der Hook reparierte Argumente; eine Ausführungs-Middleware läuft hier **nach** dem Hook und könnte die Argumente noch ändern. | gelesen; ausgeführt (`"true"` kam im Hook als `true` an) |
| Kein Hook | `hermes_cli/plugins_context.py:575-583` (`ctx.dispatch_tool` → `registry.dispatch`) | Ein anderes Plugin, das unser Werkzeug über `ctx.dispatch_tool` ruft, umgeht `pre_tool_call` ganz. Abweichung gegen v0.23.6: `dispatch_tool` gibt jetzt `Any` zurück statt `str`; der Weg ohne Hook bleibt. | gelesen |

### `approve` → `request_tool_approval`

| Schnittstelle | Beleg | Befund | Wie |
|---|---|---|---|
| Übergang | `hermes_cli/plugins.py:1391-1420`, Aufrufer `:1423-1431` | `request_tool_approval(tool_name, message or "", rule_key=rule_key or tool_name)`, mit `turn_id`/`tool_call_id`/`session_id` im Beobachtungskontext. Läuft auf dem Aufrufer-Thread **nach** `invoke_hook`, also außerhalb der Hook-Frist. Wirft das Gate → `BLOCKED: plugin approval gate failed for <tool>`; nicht freigegeben → der Text des Gates wird das Werkzeugergebnis. | gelesen; ausgeführt |
| `rule_key` fehlt | `hermes_cli/plugins.py:1409` gegen `approval/gate.py:1448-1449` | Ohne `rule_key` setzt der Verteiler den **Werkzeugnamen** ein, nicht den Hash aus `message`, den `request_tool_approval` selbst nähme. Ein "immer" gälte dann jedem späteren Aufruf des Werkzeugs. Die Doku nennt `rule_key` optional (`apps/docs/content/en/user-guide/features/hooks.md:584`). | gelesen |
| Was gezeigt wird | `approval/gate.py:1436-1474`; CLI `approval/prompt.py:110-180`; Desktop/TUI `tui_gateway/server.py:644-656`, `:697-721`, `apps/desktop/src/app/session/hooks/use-message-stream/gateway-event/approval-request.ts:22-50` | `description` = unser `message`; `command` = `<tool_name> (plugin approval rule)`; Schlüssel `pattern_key = "plugin_rule:" + rule_key`. CLI: `⚠️  DANGEROUS COMMAND: <message>` / `<claude_sessions> (plugin approval rule)` / `[o]nce | [s]ession | [a]lways | [d]eny`. Desktop: Karte mit `description` und `command`, Auswahl `once`, `session`, `always`, `deny`; Gateway und TUI schwärzen geheimnisartige Stellen (`redact_approval_display`). | ausgeführt (CLI-Text wörtlich); Desktop gelesen |
| Wege zum Menschen | CLI `approval/gate.py:1230-1255` (Rückruf je Thread oder `input()`); Gateway/Desktop `:1175-1228` über den registrierten Benachrichtiger: Desktop `tui_gateway/session_registry.py:127`, Messaging `gateway/run_turn_runner.py:1190` → Telegram `plugins/platforms/telegram/adapter.py:3861` | Gateway wartet blockierend auf `/approve`/Knopf (`approval/gateway_wait.py:172-203`), gleiche Aufrufe mit gleichem `command` und `pattern_key` werden zusammengelegt (`:180-185`). Kein Benachrichtiger und keine CLI → blockiert (`gate.py:722-751`). Kann der angehängte Desktop-Client nicht antworten, wird die Anfrage zurückgezogen → blockiert (`tui_gateway/server.py:711-721`). | gelesen (Gateway, Desktop, Telegram nicht ausgeführt) |
| Frist der Rückfrage | `approval/context.py:430-449`, Default `hermes_cli/config_defaults.py:1616` (`approvals.timeout: 300`) | Ohne Antwort in der Frist: blockiert („Silence is not consent"). Die Wartezeit zählt nicht gegen die Werkzeug-Deadline (`agent/tool_executor.py:485-554`, `:885-894`; `approval/prompt.py:47-53`). | ausgeführt (Frist 5 s, keine Antwort → blockiert) |
| Abgelehnt | `approval/gate.py:1251-1254`, `:1037-1049` (`_ACTION_GATE`) | `BLOCKED: User denied this potentially dangerous action (matched '<message>'). Do NOT retry …` als Werkzeugergebnis, Handler nicht gerufen. | ausgeführt |
| Ohne Mensch | `approval/gate.py:1326-1362` | Kein `HERMES_INTERACTIVE`, kein Gateway → blockiert (`fail_closed_when_no_human`). `-q`: `approvals.single_query_mode` (Default `deny` → blockiert, `approve` → **freigegeben ohne Frage**). Cron: `approvals.cron_mode`, Webhook/API-Server: `approvals.unattended_mode` (beide Default `deny`, `approve` → freigegeben). Defaults `hermes_cli/config_defaults.py:1618-1620`; Erkennung `approval/context.py:220-304`. Abweichung gegen v0.23.6: (1) ein Gateway-Zug, den Hermes selbst startete (`kanban_wake`, `process_notification`, `delegation_result`; `_UNATTENDED_TURN_STARTERS`, `approval/context.py:251-269`), entscheidet jetzt ebenfalls nach `approvals.unattended_mode`, also per Default blockiert (`approval/gate.py:1276-1277`). Ein Zug aus `inject_message` gehört nicht dazu: er setzt keinen `turn_origin` (`gateway/platforms/event.py:53`; seine Kennung hat vier Teile, `gateway/run_plugin_injection.py:504`, `gateway/session_automation.py:600-602` liest nur drei), der Mensch der geweckten Unterhaltung wird also gefragt (gelesen). (2) Ein nicht streamender API-Server-Zug ohne Antwortenden zählt als ohne Mensch (`is_api_turn_without_approver`, `approval/context.py:131-153`, `gate.py:1278-1281`). (3) Gelten mehrere dieser Lagen, blockiert jedes `deny`, auch nach einem `approve` (`_unattended_scan`, `gate.py:831`, `:1328-1345`). (4) Ein `-q`-Lauf, den ein Hermes-Zug startete, bekommt einen eigenen Ablehnungstext (`_is_hermes_launched_single_query`, `approval/context.py:290-297`). | ausgeführt (kein Mensch → blockiert; `-q` deny → blockiert, approve → freigegeben); Cron, Webhook gelesen |
| Überspringen | `approval/gate.py:1317-1321`, `:420-426`, `:50` | Ohne Frage freigegeben: YOLO (`--yolo`/`HERMES_YOLO_MODE`, beim Import eingefroren), `/yolo` der Sitzung, `hermes -z` (`gateway/session_finite.py:54-57`, `hermes_cli/main.py:2673`), `approvals.mode: off` (schreibt der Desktop-Schalter „Approvals: off", Kommentar `gate.py:1317`). `approvals.mode: smart` fragt bei Plugin-Regeln **trotzdem** den Menschen: `_human_decision` wird ohne `smart` gerufen (`gate.py:1364-1368`, `:1099-1102`). Abgezweigte Hintergrund-Forks: immer abgelehnt (`gate.py:1085-1096`). | ausgeführt (YOLO, `off` → ohne Frage; `smart` → gefragt); `-z`, `/yolo` gelesen |
| Erlaubnisliste | `approval/gate.py:1323` (`is_approved` vor jeder Frage), `:478-499`, `:526-541` (`_persist_choice`), `:595` | Geprüft wird nur `plugin_rule:<rule_key>` (Sitzung oder dauerhaft); keine Liste nach Werkzeugnamen. "session" merkt den Schlüssel für die Sitzung, "always" schreibt ihn nach `command_allowlist` in `config.yaml` des Profils; ein späterer Aufruf mit **demselben** `rule_key` geht ohne Frage durch, auch in einem neuen Prozess. | ausgeführt (`always` → `command_allowlist: [plugin_rule:k50_probe:call_B1]`; derselbe `tool_call_id` in neuem Prozess → ohne Frage; neuer `tool_call_id` → gefragt) |
| Ist `tool_call_id` einmalig? | `session_rules/turns.py:1236-1244`; `agent/message_sanitization.py:569-572`, `:575-586`; `agent/acp_openai_bridge.py:136-138` | **Nein.** Er kann leer sein. Fehlt die Kennung des Anbieters, setzt Hermes eine deterministische aus Name, Argumenten und Index (`call_<sha>`) oder `acp_call_<n>`; manche Anbieter nennen jeden Aufruf `call_0`. Doppelte werden nur innerhalb der Sitzung umbenannt (`<id>_d<n>`, ebenfalls deterministisch). Ein "always" auf `…:call_0` gibt also in einer späteren Sitzung einen anderen Aufruf frei; leer fiele der Schlüssel auf Werkzeug und Aktion zurück. | gelesen |
| Kennt der Handler `tool_call_id`? | `tools/calls.py:310-323`; `approval/context.py:34`, `:168-173`, gebunden in `tools/calls.py:292-308` | Nicht über kwargs: der Handler bekommt `task_id`, `session_id`, `conversation_id`, `user_task`. Lesbar nur über die private ContextVar `approval.context._approval_tool_call_id`: keine Schnittstelle, darauf nicht bauen. Gebraucht wird er nicht, wenn die Vorschau nach Sitzung, Werkzeug und Argumenten gesucht wird. | ausgeführt (Handler-kwargs `session_id`, `task_id`, `user_task`; `session_id` gleich dem des Hooks) |

### Vorschlag für den Hook (Schritt 2)

- `register(ctx)`: `ctx.register_hook("pre_tool_call", gate.pre_tool_call)`; der Hook ist sync, schnell, ohne
  ssh und ohne Datei-I/O; jeder Fehler darin endet als `block` (Hermes, s. o.).
- `pre_tool_call(tool_name, args, session_id="", tool_call_id="", **_)`:
  - fremdes Werkzeug, oder Aktion ohne Bestätigung (§11: `claude_hosts add`/`accept_entries`,
    `claude_sessions start`/`stop`/`remove`), oder `confirm` fehlt, ist `None`, `False` oder `"false"` → `None`.
    Jeder andere Wert von `confirm` (`True`, `"true"`, `"yes"`, `1`) zählt als Bestätigungswunsch, weil der Hook in
    der Agentenschleife vor der Typ-Reparatur liegt;
  - keine passende Vorschau → `{"action": "block", "message": "confirm: true ohne vorherige Vorschau: erst
    ohne confirm aufrufen, die Beschreibung dem Nutzer zeigen, dann mit confirm: true und denselben Argumenten."}`;
  - sonst die Vorschau **entnehmen** (einmal gültig), eine Freigabe-Marke für denselben Schlüssel ablegen und
    `{"action": "approve", "message": <gespeicherte description>, "rule_key":
    "claude-code-sessions:<tool>:<action>:<tool_call_id>:<nonce>"}` zurückgeben (Präfix = Plugin-Kennung, bis k129
    `claude_code_sessions`, §8g); `nonce` ist eine Zufallszahl der
    Vorschau (`secrets.token_hex(8)`), weil `tool_call_id` nicht einmalig ist (s. o.).
- Handler: liefert er `confirm_needed`, legt er die Vorschau unter dem Schlüssel ab (überschreibt eine ältere). Mit
  `confirm: true` auf einer Aktion aus §11 nimmt er die Freigabe-Marke desselben Schlüssels; fehlt sie (kein Hook
  lief: `ctx.dispatch_tool`, ein schluckender Verteiler, eine Ausführungs-Middleware, die die Argumente nach dem
  Hook änderte), antwortet er `confirm_needed` statt zu handeln. `start` prüft wie bisher danach noch selbst, ob
  sich Vertrauen und MCP-Server geändert haben.
- Speicher: Prozessspeicher des Plugins (ein Modul-dict mit `threading.Lock`), nicht `ctx.state`: Hook und Handler
  laufen im selben Prozess auf verschiedenen Threads (s. o.); eine Datei teilte Vorschauen über Prozesse und
  Neustarts, das soll gerade nicht sein. Vorschauen und Marken verfallen nach einer Frist (Vorschlag: Marke nach
  `approvals.timeout` + 60 s, Vorschau nach 30 min).

**Schlüssel der Vorschau** = `(session_id, tool_name, kanonische Argumente)`. Kanonisch: erst
`tools.arg_coercion.coerce_tool_args(tool_name, deepcopy(args))` (dieselbe Reparatur wie vor dem Handler,
`tools/arg_coercion.py:22`; fehlt der Import → `block`), dann `confirm` und `mcp_servers` weglassen (der
bestätigende `start` gibt `mcp_servers` zurück, die Vorschau hatte keine; der Handler prüft sie gegen die wartenden
Server), Schlüssel mit `None` oder `""` weglassen, dann `json.dumps(..., sort_keys=True, ensure_ascii=False,
separators=(",", ":"))`. `action` und `mcp` gehören zum Schlüssel; die Reihenfolge von `entries` auch.
Abgelehnt oder ohne Antwort: die Vorschau ist verbraucht, ein neues `confirm: true` wird blockiert, das Modell muss
neu fragen. Zweites `confirm: true` (Wiederholung, parallel im selben Zug): findet keine Vorschau → blockiert. Eine
neue `session_id` (z. B. nach einer Verdichtung, `tui_gateway/session_compression.py:313-339`) findet die alte
Vorschau nicht → blockiert, nicht freigegeben.

### Gegen die Entscheidung auf k50

1. **`rule_key` mit `tool_call_id` reicht nicht.** `tool_call_id` kann leer, deterministisch oder `call_0` sein (s. o.);
   ein "always" kann dann einen späteren Aufruf in einer anderen Sitzung freigeben. Mit einer Zufallszahl je Vorschau
   im `rule_key` hält die Zusage „‚immer' gibt nie einen späteren Aufruf frei"; jedes "always" hinterlässt weiter
   einen toten Eintrag in `command_allowlist`.
2. **Mehr Wege ohne Dialog als „Freigaben aus, YOLO, `-z`":** auch `/yolo` der Sitzung, `-q` mit
   `approvals.single_query_mode: approve`, Cron mit `approvals.cron_mode: approve`, Webhook/API-Server mit
   `approvals.unattended_mode: approve`. Alle sind Wahl des Nutzers; Skill und README müssen sie nennen.
   Abweichung gegen v0.23.6: `approvals.unattended_mode: approve` gibt jetzt auch in Zügen frei, die Hermes selbst
   startete (Kanban-Wecken, Prozess-Benachrichtigung, Ergebnis einer Delegation; s. o., „Ohne Mensch").
3. **Der Hook allein ist nicht das ganze Tor:** `ctx.dispatch_tool` umgeht ihn, und eine Ausnahme im Verteiler (nicht
   im Rückruf) führt das Werkzeug aus. Darum die Freigabe-Marke im Handler (oben).
4. **Der Hook sieht `confirm` ungeprüft** (`"true"` statt `True`); prüfte er `is True`, liefe `"true"` am Dialog
   vorbei in den Handler, der es als `True` bekommt.
5. **Dialogtext:** die `description` von `accept_entries` nennt die Einträge nicht („Diese Einträge in die
   Verzeichnisdatei schreiben."); im Dialog sähe der Nutzer nicht, was er freigibt. Die Beschreibungen müssen alles
   tragen, was der Dialog zeigen soll.

### Umsetzung (Schritt 2)

`claude_code_sessions/confirm_gate.py`, registriert in `register()`; `_run` in `tools.py` nimmt die Marke und legt
die Vorschau ab, `__init__._handler` reicht das `session_id`-kwarg weiter. Was der Bau zusätzlich gezeigt hat:

- **`provides_hooks: [pre_tool_call]` in `plugin.yaml`.** Ohne die Angabe meldet `hermes plugins doctor`
  „registration adds hook 'pre_tool_call' not listed in provides_hooks" (`hermes_cli/plugin_dev.py:507-513`), und
  die Fähigkeitsprobe von `plugin_validate.py:537-554` wertet einen nicht angegebenen Hook als Fehler. Die Angabe
  zeigt Hermes auch in der Katalogansicht (`plugin_catalog.py:815`, gelesen). Ausgeführt: `make doctor`
  vorher mit WARN, nachher ohne.
- **Die Marke entsteht vor der Antwort des Nutzers.** Der Hook kann nicht erfahren, ob der Nutzer zustimmt;
  `request_tool_approval` läuft nach ihm. Die Marke trägt den Dialogtext und bleibt nach „deny" oder Fristablauf
  liegen, bis ihre Frist (`MARK_TTL_S` = 360 s: Default `approvals.timeout` 300 s + 60 s) abläuft oder ein Aufruf
  desselben Schlüssels sie nimmt: `take_mark` nimmt **alle** Marken des Schlüssels auf einmal (eine Marke einer
  abgelehnten Runde dient keinem späteren Aufruf) und gibt ihren Text nur zurück, wenn alle nicht abgelaufenen
  denselben tragen, sonst nichts: zu welchem Aufruf eine Marke gehört, ist nicht bekannt (k96). Nutzen könnte eine
  liegengebliebene Marke nur ein Aufruf mit denselben Argumenten in derselben Unterhaltung, der den Hook nicht
  durchläuft (`ctx.dispatch_tool`, ein offen fehlschlagender Verteiler), und auch der nur für genau das, was der
  Dialog beschrieb (nächster Punkt). Die Frist wird bewusst nicht aus `approvals.timeout` gelesen (Datei-I/O im
  Hook): wer die Frist höher gesetzt hat und später als 360 s zustimmt, bekommt `confirm_needed`, nie eine Aktion
  ohne Ja.
- **Prüfzeit und Nutzungszeit (Review Runde 1).** Der Dialog zeigt den Stand zur Vorschau; der Handler handelt
  auf dem Stand beim Ausführen (ein Sitzungsname, ein Eintrag oder Ordner zeigt jetzt auf eine andere Sitzung; ein
  neuer wartender MCP-Server, verlorenes Vertrauen; `mcp_servers` gehört nicht zum Schlüssel). Darum baut jede
  bestätigungspflichtige Aktion ihre Beschreibung aus dem jetzigen Stand und handelt nur, wenn sie gleich dem
  freigegebenen Dialogtext ist; sonst `confirm_needed` mit der neuen Beschreibung (neue Vorschau), nichts getan.
  `start`, das jetzt kein Ja mehr braucht, läuft mit einem Ja zu einem anderen Text nur, wenn kein Link im Spiel ist
  (k150); ohne Marke (das Ja kam nach ihrer Frist) fragt ein bestätigtes `start` immer neu (k152). Nach der Prüfung
  arbeitet `start` nur noch im echten Ordner, den der Dialog nannte: ein Link, der danach umzieht, ändert nichts.
  `remove` sucht die Sitzung dafür auch mit
  `confirm` in der Liste.
- **Ein Dialogtext, eine Zeile.** Steuer-, Format- und Zeilentrennzeichen (vom Modell gelieferte Namen und Pfade,
  ein Sitzungsname vom Rechner) stehen maskiert (`\x0a`), bevor die Beschreibung zurückgeht und als Vorschau
  liegt; der Hook gibt genau diesen Text als `message`.
- **Schranken:** je höchstens 256 Vorschauen und Marken im Prozess, Abgelaufenes zuerst, dann das Älteste.
  Vorschau 30 min. Fehlt `tools.arg_coercion` oder scheitert die Kanonisierung, legt der Handler keine Vorschau
  ab, der Hook blockiert, die Marke fehlt (geschlossen).
- **Dialogtext:** `accept_entries` nennt je Eintrag Name, Rechner, Pfad, gesetzte `permission_mode`, `command`,
  `model` und, wenn er einen bestehenden Eintrag gleichen Namens ersetzt, wohin dieser heute zeigt; `stop` und
  `remove` nennen die Sitzung (Kennung, Name, Rechner, Ordner), `start` Rechner, Ordner und Modus; vorher stand im
  Dialog nicht, welche Sitzung gemeint ist.

### Live prüfbar ohne Desktop und ohne Anbieter

Der Pin bringt einen geskripteten Anbieter (`tests/fakes/fake_llm_provider.py`: OpenAI-Chat-Completions auf
127.0.0.1, Antworten als `ToolCall`/`Text` vorgegeben, `write_hermes_home`) und einen Treiber für den echten
Desktop-Backend-Prozess (`tests/e2e/core/terminal/_gateway_client.py`: `python -m hermes_cli.main serve`, „the exact
argv Desktop spawns", WebSocket-JSON-RPC, Antwort auf die Server-Anfrage `approval`); Vorbild ist
`tests/e2e/core/terminal/test_interactive_roundtrip.py`. Damit läuft der ganze Weg Modell → `tool_call`-Brücke →
Hook → `request_tool_approval` → Desktop-Anfrage → Antwort → Handler ohne Zugangsdaten. Vorschlag für den
Test-Writer (Home unter `.dev/scratch/`, Plugin nach `<home>/.hermes/plugins/` verlinkt,
`plugins.enabled: [claude_code_sessions]`, `approvals: {mode: manual, timeout: 60}`), Aktion `claude_hosts
accept_entries` (schreibt nur die Verzeichnisdatei, kein ssh):

```
PYTHONPATH=.dev/hermes-agent:. HERMES_HOME=.dev/home .dev/venv/bin/python -m pytest -q tests/live/test_confirm_gate_serve.py
```

Fälle: Vorschau, dann `confirm: true` → Anfrage `approval` mit `description` = Vorschau und `command` =
`<claude_hosts> (plugin approval rule)`; `deny` → Ergebnis `BLOCKED`, Datei unverändert; `once` → Eintrag
gespeichert; `always` → `plugin_rule:…` in `command_allowlist`, ein zweiter Durchgang fragt wieder; `confirm: true`
ohne Vorschau → keine Anfrage, `block`; `approvals.mode: off` → keine Anfrage. Die klassische CLI per PTY
(`tests/e2e/core/terminal/_pty.py`) und `hermes chat -q` (→ blockiert) gehen ebenso. Der Desktop-Renderer und
Telegram bleiben ungeprüft; die Probe dieses Schritts lag unter `.dev/scratch/k50-probe/`.

## 8d. Installation und Installations-Scan (k61)

"ausgeführt" heißt hier: `tests/contract/scan_probe.py` mit der Pin-venv unter einem Wegwerf-Home in
`.dev/test-homes/`, also `scan_plugin` auf den Paketordner, wie `hermes plugins install` ihn ruft; zum Vergleich
dieselbe Probe gegen v0.23.6 (Arbeitskopie des Hermes-Klons außerhalb des Baums, die alte venv). Eine echte
Installation von GitHub fand nicht statt.

| Schnittstelle | Beleg | Befund | Wie |
|---|---|---|---|
| Quelle mit Unterordner | `hermes_cli/plugins_cmd.py:320-356` (`_resolve_git_url`) | `owner/repo/pfad` wird zu `https://github.com/owner/repo.git` und Unterordner `pfad`; so steht es im README (`…/claude_code_sessions`). | gelesen |
| Scan beim Installieren | `hermes_cli/plugins_cmd.py:201-203` (`plugins.scan_on_install`, Default an), `:206-227` (`_scan_plugin_tree`); `hermes_cli/plugins_install_scan.py:523-553` (`scan_plugin`), `:556-568` (`should_allow_plugin_install`); Urteil `tools/skills_guard.py:1236-1239` | `critical` → `dangerous` (immer blockiert, auch mit `--force`), `high` → `caution` (fragt, `--force` überspringt), nur `medium`/`low` → `safe`. Jede Fremdquelle gilt als `community`. | gelesen; ausgeführt |
| Urteil für dieses Plugin | `hermes_cli/plugins_install_scan.py:42` (`PLUGIN_SCANNER_VERSION`) | `safe`, „Allowed (clean scan)", 30 Funde, keiner `high`/`critical`: `python_subprocess` 2, `ssh_backdoor` 5, `ssh_keygen` 1, `unpinned_npm_install` 1, `unicode_escape_chain` 1 und ein `hex_encoded_string` als `medium`; `agent_config_ref` 8, `other_agent_config_ref` 8, `hex_encoded_string` 2, `string_reversal` 1 als `low`. Abweichung gegen v0.23.6: Scanner `plugin-guard-v17` statt `plugin-guard-v15`; die Funde sind nach Muster und Schwere gleich. | ausgeführt (beide Pins; `tests/contract/test_install_scan.py` grün) |
| Rückfrage und Freigabe | `hermes_cli/plugins_cmd_install.py:426` (`… anyway? Only continue if you trust the source. [y/N]`), `:825-826` (`Enable '<name>' now? [y/N]`); `hermes_cli/subcommands/plugins.py:25` (`--force`), `:43` (`--enable`) | Texte und Schalter wie im README. | gelesen |
| Geprüfte Katalog-Funde | `hermes_cli/plugins_install_scan.py:523-530`, `hermes_cli/plugins_cmd.py:225-230`, `hermes_cli/plugin_validate.py:779-782` | Abweichung gegen v0.23.6: `scan_plugin(plugin_dir, source, reviewed=())` nimmt die `reviewed_scan_findings` eines Katalogeintrags; passende Funde zählen nicht mehr fürs Urteil, und ein `caution` einer geprüften Katalog-Pin wird angenommen. Gilt nur für Katalog-Plugins; dieses Plugin ist keins. | gelesen |
| Automatische Updates | `hermes_cli/config_defaults.py:1660-1666`; `hermes_cli/plugins_auto_update.py:1`; Doku `apps/docs/content/en/user-guide/features/plugins.md:485-497` | Abweichung gegen v0.23.6: `plugins.auto_apply` steht jetzt per Default auf `True` (vorher `False`). Der Gateway wendet gefundene Updates von Katalog- und verfolgten Git-Plugins selbst an, durch denselben Scan; neue Werkzeuge, Hooks, Fähigkeiten oder ein `caution` bei einem Git-Update warten auf den Nutzer. Für dieses Plugin greift das nicht: Die Prüfung (`hermes_cli/plugins_auto_update.py:182-186` → `run_checks`, `hermes_cli/plugins_updates.py:461-464` → `check_local_provenance` `:190`) bietet kein Update an für eine Installation mit `--ref <sha>` (als `pinned` vermerkt, `hermes_cli/plugins_cmd_install.py:616`; übersprungen `plugins_updates.py:117-120`; ein erzwungenes Update wird abgelehnt, `hermes_cli/plugins_cmd_update.py:36-37`), für eine Unterordner-Installation (Installationseintrag, aber kein `.git` → Drift, `hermes_cli/plugins_provenance.py:120-131`; ohne Angebot `plugins_updates.py:105-110`) und für einen entpackten Ordner ohne Eintrag (manuell, `plugins_updates.py:102-104`). Die Installation aus dem README (`owner/repo/claude_code_sessions`) ist eine Unterordner-Installation (nur der Unterordner, kein `.git`, `hermes_cli/plugins_cmd_install.py:1105-1106`), wird also nicht automatisch aktualisiert. | gelesen |

## 8e. Push nach Hermes Mobile (k101)

Gelesen, nicht ausgeführt: kein Telefon, kein Relay, kein Gateway-Lauf. Der Connector ist kein Teil von Hermes; Hermes
bringt nur den Katalogeintrag `plugin-catalog/hermes-mobile-app-connector.yaml` mit (`sha` `:3`, `default: true`
`:9`, Version 2.0.3 `:10`, Hooks `:34-47`; auf Standard-Installationen automatisch installiert,
`apps/docs/content/en/user-guide/mobile.md:24`). Seinen Code habe ich am Katalog-`sha` `b9edfe2e` aus
`NousResearch/hermes-official-plugins` nur gelesen; Belege dort mit `adapter.py` =
`hermes-mobile-app-connector/push/adapter.py`.

- **Woher ein Push kommt:** Der Connector hört auf Hermes' Zug-Hooks (`adapter.py:1794-1819`). Hermes feuert
  `post_llm_call` mit der Antwort (`agent/turn_finalizer.py:527-539`) und danach `on_session_end` mit `completed`
  (`:961-973`); der Connector merkt sich die Antwort (`_on_turn_reply`, `adapter.py:938`) und schickt sie beim
  abgeschlossenen Zug als Push der Art „reply" (`_on_session_end`, `adapter.py:953-1059`). Freigaben und Rückfragen
  pushen über `on_human_input_request` (`approval/human_input_hooks.py:68`) und `on_session_prompt`
  (`gateway/session_prompt_hooks.py:29`), im Connector `adapter.py:1491-1527`, `:1543-1597`.
- **Was der Nutzer einstellt:** gepaartes Telefon, „Notify Me About: Agent Replies" bzw. „Approvals & Questions",
  „Desktop Messages: Always / Only when I'm away / Never" (`apps/docs/content/en/user-guide/mobile.md:138-150`).
  Kein Push für Züge, deren Plattform selbst benachrichtigt (Telegram u. a., `NATIVELY_NOTIFYING`,
  `adapter.py:191-195`), für Kanban- und `-q`/`-z`-Läufe und, bei „nur wenn abwesend", solange der Desktop aktiv ist
  (`adapter.py:1009-1051`).
- **Das bestehende Wecken reicht:** `inject_message` in eine lebende Desktop-Unterhaltung wird als Automations-Zug
  in deren FIFO zugelassen (`gateway/run_plugin_injection.py:359-371` → `_admit_plugin_injection` `:489-518` →
  `authority.admit_automation`) und läuft als gewöhnlicher Zug, mit denselben Hooks. Seine Antwort wird also
  gepusht, wie jede andere; eine Freigabe-Rückfrage in diesem Zug ebenso.
- **Was keinen Push macht:** ein Ereignis, das nur in `claude_inbox` liegt (es läuft kein Zug); ein abgelehntes Wecken
  (geschlossene, ruhende Desktop-Unterhaltung, §3); ein Telegram-Zug (dort benachrichtigt Telegram selbst). Ein
  `origin` auf die Plattform `push` wird abgelehnt, weil dort nie eine menschliche Nachricht zugelassen ist
  (`gateway/run_plugin_injection.py:430-446`).
- **Andere Wege** wären `deliver: push` (Cron, Webhook) oder `send_message` an die Plattform `push`
  (`adapter.py:1757`); beide sind eigene Sendewege und nach Entwurf §6.5 ausgeschlossen.

**Befund:** Es braucht keinen weiteren Host-Weg. Ein Push entsteht, wenn das Plugin eine lebende Desktop-Unterhaltung
weckt und deren Zug endet; ohne geweckten Zug gibt es keinen.

## 8f. Desktop-Seite, Plugin-Routen und Slash-Befehl (k100, k106)

Grundlage für k100: eine Seite in Desktop und Webapp (Einheitspaket `claude_code_sessions/desktop/plugin.js` +
`dashboard/manifest.json` + `dashboard/plugin_api.py`), Aktionen von dort (senden, stoppen, Freigabe beantworten)
und `/claude-sessions`. Gebaut wurde nichts. Abkürzungen: `D/` = `apps/desktop/src/`, `E/` = `apps/desktop/electron/`,
`SDK-Doku` = `apps/docs/content/en/developer-guide/desktop-plugin-sdk.md`, `wsd` = `hermes_cli/web_server_dashboard.py`,
`ws` = `hermes_cli/web_server.py`. "ausgeführt" heißt hier: Probe unter `.dev/scratch/k106-probe/` (Wegwerf-Home
`home/` mit `plugins.enabled: [claude_code_sessions]`; ein Probe-Paket gleichen Namens, als Symlink in `home/plugins/`
gelegt; `ws.app` über FastAPIs `TestClient` im selben Prozess wie das geladene Agent-Plugin) und, für §8f.5,
`.dev/scratch/k106-cmd-probe/`. Kein echter Gateway-, Desktop-, Webapp- oder Telegram-Lauf; Electron und der Renderer
sind nur gelesen. Nicht unter Windows ausgeführt.

### 8f.1 Paketaufbau und Plugin-Kennung

| Stelle | Woher die Kennung kommt | Beleg | Wie |
|---|---|---|---|
| Route `/api/plugins/<id>/` | `name` aus `dashboard/manifest.json`, sonst der Ordnername (`wsd:797`); Präfix `f"/api/plugins/{plugin['name']}"` (`wsd:1525-1529`). Gesucht wird `<plugins>/*/dashboard/manifest.json` im Prozess-Home und in der Hermes-Wurzel (`wsd:569-609`, `:766-814`); `child.is_dir()` folgt einem Symlink. | `wsd:766-814`, `:1525-1529` | gelesen; ausgeführt: vier Routen unter `/api/plugins/claude_code_sessions/` über das verlinkte Paket (bis k129; seit k129 `/api/plugins/claude-code-sessions/`, §8g) |
| Freigabe der Route | Nur ein Nutzer-Plugin in `plugins.enabled` (über seine Schreibweisen: Ordner, Schlüssel, `plugin.yaml`-Name, `_owned`) und nicht in `plugins.disabled` wird importiert (`wsd:1018-1038`, `:1468-1483`); jede Anfrage prüft das erneut (`wsd:1087-1101`, Middleware `ws:429-456`, WebSocket `wsd:1122-1180`). | ebd. | gelesen; ausgeführt: nach Entfernen aus `plugins.enabled` antwortet dieselbe Route `404` |
| `broadcast_plugin_event` | erstes Argument, `^[a-z0-9_-]{1,64}$`, Draht-Name `plugin.<id>.<event>` | `hermes_cli/plugin_events.py:45`, `:55-68` | ausgeführt: `plugin.claude_code_sessions.sessions.changed` (alter Name; die Regex nimmt auch `claude-code-sessions`); `claude.code` → `ValueError` |
| Desktop-Hälfte `HermesPlugin.id` | frei im Modul; der Lader prüft nur, dass `id` gesetzt ist und `register` eine Funktion (`D/contrib/runtime-loader.ts:436-438`). Die Doku verlangt Ordnername = `id` (`SDK-Doku:135`, `:2856-2858`); `ctx.rest` hängt `id` an `/api/plugins/` (`D/api/plugins.ts:106-124`), also muss `id` = Manifest-`name` sein, sonst `404`. | ebd. | gelesen |
| Kopie und `.hermes-package.json` | Electron kopiert `<home>/plugins/<ordner>/` (Wurzel-`plugin.js` vor `desktop/plugin.js`, `E/desktop-plugins-root.ts:325`) nach `<Wurzel-Home>/desktop-plugins/<ordner>/`; der Marker trägt `package` = Ordnername, `source`, `linked`, Herkunft, `version` (`:31-50`, `:429`, `:443-450`). Gesucht wird im Wurzel-Home und in jedem `profiles/*` (`:186-196`, `:755-765`). | ebd. | gelesen |
| Agent-Modul | `hermes_plugins.<slug>` für den ersten Scope, sonst `…__home_<digest>` (`hermes_cli/plugins_loader.py:924-933`) | ebd. | ausgeführt: `hermes_plugins.claude_code_sessions` |

**`claude_code_sessions` (Unterstrich) und `claude-code-sessions` (Bindestrich) sind beide überall gültig:**
Event-Regex oben, Plugin-Socket-Ticket `^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$` (`hermes_cli/web_session_sockets.py:63`),
Electron `PLUGIN_ID_RE` (`E/plugin-files-guards.ts:17`), Routenpfad (gelesen; Route und Event mit dem Unterstrich
ausgeführt, die Route mit dem Bindestrich seit k129 in den Contract-Tests). Bis k129 hießen Ordner, `plugin.yaml`-`name`,
Manifest-`name` und `HermesPlugin.id` alle `claude_code_sessions`; seit k129 heißt das Plugin `claude-code-sessions`
(Manifest-`name`, Manifest-`name` der Dashboard-Hälfte, `HermesPlugin.id`, `hermes_host.PLUGIN_ID`), der Paketordner
im Repository bleibt `claude_code_sessions` (§8g).

**Symlink (`make dev-link`):** Electron listet Paketordner mit `followLinks` (`E/desktop-plugins-root.ts:148-175`,
`:762`), erkennt den Link (`:431`), vermerkt `linked: true` und kopiert die `desktop/`-Hälfte ohne die
Symlink-Prüfung (`plainWithin: null`, `:484-493`, `:574-576`); kopiert wird vom aufgelösten Ordner (`:588`). Ein
installiertes Paket mit Symlink darin wird abgelehnt (`:506-557`); Obergrenze 64 MB (`E/desktop-half-tree.ts:14`).
Die Webapp-Seite macht dasselbe in Python (`hermes_cli/desktop_plugin_halves.py:163-170`, `:372-424`). Die
Doku-Zeile „must hold no symlinks" (`SDK-Doku:2457-2458`) gilt also für installierte Pakete, nicht für den
verlinkten Entwicklungsordner (`SDK-Doku:2483-2493`). Der Python-Lader des Gateways fand das verlinkte Paket
(ausgeführt). Gelesen, nicht ausgeführt: ob Desktop dabei das Home `.dev/home` liest, hängt davon ab, mit welchem
`HERMES_HOME` die App läuft.

**`manifest.json`-Felder am Pin** (`wsd:612-650`): `name`, `label`, `description`, `icon`, `version`, `tab`
(`path`, `position`, `override`, `hidden`), `slots`, `entry` (Default `dist/index.js`), `css`, `api`. `api` muss ein
relativer Pfad innerhalb von `dashboard/` sein (`wsd:544-566`); `plugin_api.py` muss `router` exportieren
(`wsd:1521-1524`). Für Desktop zählen nur `name` und `api`; ohne `tab.hidden: true` legt das veraltete Dashboard einen
Reiter an, dessen `entry` fehlt (gelesen, nicht ausgeführt). Beide Hälften sind opt-in: die Desktop-Hälfte
standardmäßig aus (`SDK-Doku:2503-2509`, Marker → opt-in `D/contrib/runtime-loader.ts:599-603`), die Python-Hälfte
nur mit `plugins.enabled` (`SDK-Doku:2571-2578`).

### 8f.2 Wer `/api/plugins/<id>/…` erreicht und wie Hermes es schützt

Die Routen hängen in der App des Gateway-Listeners (`gateway/run_api.py:1-13`, `:61`, `:152-175`; ein Listener pro
Prozess, `:30`). Mit eingeschalteter Webapp bindet derselbe Listener an `webapp.host`/`webapp.port`
(`gateway/webapp_listener.py:1-17`).

| Aufrufer | Anmeldung | Beleg | Wie |
|---|---|---|---|
| Lokales Desktop | einmaliger Native-Grant im Kopf `X-Hermes-Gateway-Ticket`, vom Electron-Hauptprozess über den privaten Steuerkanal geholt; nur von Loopback-Peer, nur **ohne** `Origin`, nur gegen das Ticket-Store des laufenden Gateways; Zweck `native-http`, Fähigkeit `http:owner`, gebunden an ein Profil | `hermes_cli/dashboard_auth/native_http.py:1-6`, `:192-218`, `:288-313`; `gateway/runtime_bootstrap.py:9-20`, `:56-61` | gelesen |
| Webapp auf Loopback, ohne Anmelde-Gate | Session-Token im Kopf `X-Hermes-Session-Token` (`ws:235`, `:307-320`); die Seite bekommt es nur über einen einmaligen Startlink, nie aus anonymem HTML (`wsd:224-230`; `apps/docs/content/en/user-guide/desktop.md:114-118`) | ebd. | gelesen; ausgeführt: ohne Token `401`, mit Token `200` |
| Webapp über LAN/Tailscale/öffentliche URL | Bindung außerhalb Loopback oder `webapp.public_url` schaltet das Anmelde-Gate ein; ohne Anbieter bedient das Gateway die Webapp nicht entfernt (`desktop.md:122`). Dann Cookie-Sitzung (OAuth, Nous Portal, Benutzername/Passwort, OIDC) oder Bearer (`hermes_cli/dashboard_auth/middleware.py:320-404`) | ebd. | gelesen |
| Hermes Mobile | verbindet sich mit demselben Webapp-Listener (`desktop.md:19`) | ebd. | gelesen; was Mobile selbst aufruft, nicht im Checkout |
| `hermes dashboard` (veraltet) | eigener Prozess, gleiche App und gleiche Middleware; auf Loopback Startlink, sonst Gate (Fläche `dashboard`, `hermes_cli/web_server_surface.py:64-67`) | ebd. | gelesen |

**Schutz, den die Montage jeder Plugin-HTTP-Route gibt (kein Opt-in):** `auth_middleware` verlangt auf jedem
`/api/`-Pfad außer der festen Liste `hermes_cli/dashboard_auth/public_paths.py:9-27` ein gültiges Token, einen
Native-Grant oder (mit Gate) eine Sitzung (`ws:473-493`, Gate `:463-470`, Grant-Naht `:496-513`); dazu Host-Kopf
gegen DNS-Rebinding (`ws:398-416`) und CORS nur für vertrauenswürdige lokale Ursprünge (`ws:586-606`). Der Abruf aus
einer fremden Seite scheitert an beidem: ein eigener Kopf erzwingt den Preflight, den fremde Ursprünge nicht
bestehen. Mit Gate werden schreibende Cookie-Anfragen von fremden Seiten mit `403` abgewiesen
(`middleware.py:287-303`), GET-Anfragen nicht; die Cookies sind `SameSite=Lax`
(`hermes_cli/dashboard_auth/cookies.py:3`, `:76`). Ausgeführt: `POST` ohne Token `401`, auch mit fremdem `Origin`;
Preflight von `https://evil.example` → `400` ohne `Access-Control-Allow-Origin`. Die Doku sagt dasselbe
(`apps/docs/content/en/user-guide/features/extending-the-dashboard.md:758`).

**WebSocket-Routen bekommen diesen Schutz nur mit Gate.** `PluginApiWebSocketGate` (`wsd:1122-1180`) prüft Host,
`Origin` und Loopback-Peer (`hermes_cli/web_server_boundary.py:296-316`, `:373-409`), löst einen Native-Grant ein,
wenn einer mitkommt (`wsd:1235-1255`), und prüft die Anmeldedaten nur, wenn das Gate an ist (`wsd:1171-1174`, im
Docstring `:1136-1142`). Ohne Gate (das lokale Gateway, die Webapp auf Loopback) erreicht ein Upgrade ohne
Anmeldedaten den Handler. Ausgeführt mit `bound_host=127.0.0.1` und Loopback-Peer: Eine Route ohne eigene Prüfung
öffnet sich ohne Token und ohne `Origin`; fremder `Origin` und eine Seite auf einem anderen Loopback-Port werden mit
`4403` abgewiesen. Eine Route mit dem Muster des mitgelieferten Kanban-Plugins
(`plugins/kanban/dashboard/plugin_api.py:93-99`, `:1891-1895`: `web_server_chat._ws_auth_ok(ws)` und
`_ws_request_is_allowed(ws)`) schließt dann mit `1008`. Mit Token geht sie auf. `_ws_auth_ok` erkennt Native-Grant,
Plugin-Ticket und Gate-Prinzipal (`hermes_cli/web_server_chat.py:206-259`, `:433-435`). Beides sind private Namen
(Unterstrich).

**Was eine Route über den Aufrufer weiß:** `request.state.native_http_principal` (Grant: `profile_id` = Home-Pfad,
`subject`, `purpose`, `capabilities`; `runtime_bootstrap.py:59-61`), mit Gate `request.state.session` (Nutzer,
Anbieter), bei einem Webapp-Plugin-Socket `plugin_ws_ticket_principal` (`wsd:1216-1220`). Bei bloßem Session-Token
gibt es keine Identität (ausgeführt: beide Felder leer). Eine Kennung „Desktop" oder „Webapp" oder „Mobile" gibt es
nicht, auch keinen aufrufenden Agenten; das Profil zeigt sich nur über den gebundenen Home (§8f.3).

**Befund (Sicherheit):** Für HTTP-Routen ist kein Opt-in nötig. Die Montage schützt alle Routen gleich, und den
Schutz erreicht nur, wer auch Hermes' Host-Terminal öffnen kann („Treat Webapp access like shell access on the
host", `desktop.md:152-153`). Lücken für Routen, die Sitzungen stoppen und Text senden:

1. Eine Plugin-WebSocket-Route ohne Gate ist offen für jeden lokalen Prozess, der den Loopback-Port erreicht,
   auf einem Rechner mit mehreren Nutzern also auch für andere Konten (ausgeführt). Die Route muss selbst prüfen,
   über private Helfer wie Kanban, oder ganz ohne Socket auskommen.
2. Es gibt keine Rechte pro Route oder pro Nutzer. Jeder angemeldete Webapp- oder Mobile-Nutzer und jedes Profil
   dieses Gateways kann jede Sitzung auf jedem Host stoppen und ihr schreiben.
3. Zustandsändernde Routen müssen `POST` sein: Mit Gate kommt ein Cookie-GET von fremder Seite durch
   (`SameSite=Lax`).

Punkt 2 ist eine Frage an den Maintainer (siehe unten).

### 8f.3 Prozess, Profil, Konfiguration, Zustand

- **Prozess:** Im Gateway-Prozess, für das **Startprofil** im Prozess selbst (`wsd:1468-1531`; Doku
  `SDK-Doku:2565-2569`), wie die Werkzeuge unter `plugins.isolation: in_process` (§6). Mit `plugins.isolation: host`
  wird die Anfrage an den Plugin-Host weitergereicht (`wsd:1287-1315`), WebSockets gehen dort nicht. **Ein anderes
  bedientes Profil** bekommt sein eigenes `plugin_api.py` immer im Plugin-Host dieses Profils, „whatever its
  `plugins.isolation` says" (`hermes_cli/web_server_plugin_profiles.py:1-9`, `:184-187`, `:260-293`). Dessen
  WebSocket wird mit HTTP `501` abgelehnt (`:296-314`; `SDK-Doku:2703-2704`). Gelesen, nicht ausgeführt.
- **Wann importiert:** Das Gateway montiert die Dashboard-App erst bei der ersten Anfrage oder beim Aufwärmen nach
  READY (`gateway/run_api.py:1-13`), nicht beim Laden des Agent-Plugins. Ein Plugin, das nach dem Start freigegeben
  wurde, wird bei der ersten Anfrage nachmontiert (`wsd:1377-1465`); ein geändertes wird neu importiert
  (`hermes_cli/web_server_plugin_remount.py:1-21`). Handler laufen auf der Gateway-Schleife: nichts Blockierendes
  darin, `ssh` über `asyncio.to_thread` (`extending-the-dashboard.md:760-769`).
- **Profil und `HERMES_HOME`:** `ctx.rest` schickt das Profil mit, für das das Plugin gerade benutzt wird
  (`D/api/plugins.ts:112-123`; `SDK-Doku:1590-1598`). Lokal mintet Electron den Grant für genau dieses Profil
  (`SDK-Doku:2696-2702`), entfernt reitet es als `?profile=` (`D/api/plugins.ts:162-170`). In Python bindet
  `native_profile_scope` den Home des Grants (`native_http.py:18-43`), und die Routen-Abhängigkeit
  `_plugin_route_secret_scope` bindet Home und Secrets des Profils (`wsd:1263-1284`). Im Handler liefert also
  `hermes_constants.get_hermes_home()` das Profil des Aufrufs (ausgeführt für das Startprofil: das Wegwerf-Home).
- **Konfiguration ohne `PluginContext`:** `ctx.get_config` liest `load_config_readonly()` →
  `plugins.entries.<id>.settings.<key>` (`hermes_cli/plugins_context.py:80-90`). Im Handler geht dasselbe mit
  `hermes_cli.config.load_config_readonly()` (ausgeführt: `ssh_command` = `probe-ssh`, derselbe Wert wie
  `ctx.get_config` in `register`).
- **`ctx.state` ohne `PluginContext`:** `hermes_cli.plugins_state.PluginState(<Plugin-Kennung>)`
  (`plugins_state.py:134-147`; `ctx.state` baut dieselbe Klasse mit `manifest.data_namespace`,
  `plugins_context.py:96-99`). Ausgeführt (unter dem alten Namen): gleicher Pfad
  `plugin-data/agent-plugin-claude_code_sessions-0c8b797d/state.json`, und der Wert, den `register` gesetzt hatte,
  ist lesbar. Seit k129 `PluginState("claude-code-sessions")`, Ordner `agent-plugin-claude-code-sessions-<8hex>`
  (§8g).
- **Modulzustand:** `plugin_api.py` wird als eigenes Modul `hermes_dashboard_plugin_<Manifest-name>` importiert, seit
  k129 `hermes_dashboard_plugin_claude-code-sessions` (`wsd:1518`,
  `hermes_cli/plugin_isolation.py:276-295`). Das ist ein Einzeldatei-Spec ohne Paket, also gehen keine relativen
  Importe (gelesen). Das Agent-Plugin ist ein anderes Modulobjekt,
  `hermes_plugins.claude_code_sessions` (§8f.1). Sie teilen sich **keinen** `sys.modules`-Eintrag. Im selben Prozess
  (Startprofil, `in_process`) sieht der Handler das geladene Agent-Modul samt Zustand über `sys.modules`
  (ausgeführt: `MARK` aus `register` gelesen). Für ein anderes Profil (Plugin-Host, anderer Prozess; das Agent-Modul
  mit `__home_<digest>`-Namen im Gateway) und unter `host` geht das nicht (gelesen). Ein Thread oder Cache in
  `plugin_api.py` hat kein `on_unload`; bei einem Neuimport läuft der alte weiter (gelesen).

### 8f.4 Push zur Seite

- **`ctx.socket('/events')`** ist ein `@router.websocket("/events")` auf demselben `APIRouter`
  (`SDK-Doku:2873-2875`; Kanban `plugin_api.py:1891`). Das Upgrade authentifiziert so:
  - lokal mit dem Native-Grant im Kopf (`SDK-Doku:2696-2702`; `wsd:1235-1255`);
  - eine Token-Gegenstelle mit `?token=` (`D/api/plugins.ts:164-170`);
  - die Webapp mit einem einmaligen Plugin-Ticket im `Sec-WebSocket-Protocol`
    (`D/api/plugins.ts:138-157`; `wsd:1198-1231`);
  - ohne Gate muss die Route selbst prüfen (§8f.2).

  Das Backend weiß, ob eine Seite verbunden ist: Es zählt `accept` und `disconnect` im Handler (ausgeführt: nach
  `accept` meldete der Handler `{"open": 1}`; das Herunterzählen bei `disconnect` nicht geprüft). Daran lässt sich `ssh` nur bei offener Seite laufen lassen. Das gilt nur, wo der
  Socket geht: nicht auf OAuth-Gegenstellen (`D/api/plugins.ts:158-160`) und nicht für ein Nicht-Startprofil (`501`).
- **`broadcast_plugin_event`** (`hermes_cli/plugin_events.py:71-93`) schreibt in jede registrierte Live-Verbindung
  des Prozesses (`tui_gateway/server.py:601-641`). Die Gateway-`/api/ws` registriert jede Desktop-, Webapp- und
  TUI-Verbindung (`tui_gateway/ws.py:984`). Ohne Verbindung wird das Ereignis verworfen
  (`tui_gateway/server.py:630-635`; ausgeführt: kein Fehler). Es gibt keinen Filter nach Profil, Plugin oder
  Freigabe: Jedes verbundene Fenster jedes Profils bekommt die Nutzlast (gelesen). Ob jemand zuhört, sieht der
  Sender nicht. Auf der Seite kommt das Ereignis per `host.onEvent`/`ctx.onEvent` an (`SDK-Doku:2639-2642`).
  Doku-Abweichung: Der Modul-Docstring nennt `hermes gateway run` einen No-op (`plugin_events.py:21-27`); nach Code
  und Doku-Tabelle (`SDK-Doku:2655-2660`) erreicht das Gateway, an dem Desktop hängt, alle seine Fenster. Ich folge
  dem Code.
- **OAuth-Gegenstelle:** `ctx.socket` ist dort ein No-op (`D/api/plugins.ts:158-160`; `SDK-Doku:2691-2694`).
  Die Doku verlangt immer einen Polling-Rückfall, „since any socket can drop" (`SDK-Doku:2693-2694`, `:2828`). Nach
  fünf Ablehnungen in Folge hört der Socket auf (`SDK-Doku:2713-2716`). Zu dichtes Polling ist verpönt
  („Don't poll faster than a few seconds", `SDK-Doku:2815-2816`).
- **Folgerung (meine):** Sinnvoll sind zwei Wege nebeneinander:
  - `broadcast_plugin_event` für „es hat sich etwas geändert", wenn die Daten nicht vertraulich sind;
  - `ctx.rest`-Polling als Rückfall.

  Ob eine Seite offen ist, zeigt dann ein Socket oder ein kurzlebiger „ich schaue zu"-Lease per `POST`. Das ist eine
  Entwurfsfrage für k100.

### 8f.5 `ctx.register_command`

- **Form:** `register_command(name, handler, description="", args_hint="", argument_mode=None, busy_policy=None)`
  → `PluginRegistration` oder `None` (`hermes_cli/plugins_context.py:543-572`). Der Handler ist sync oder async
  (`:547-548`; abgewartet in `hermes_cli/plugins_dispatch.py:243-268`).
- **Name:** klein geschrieben, `/` und Leerzeichen entfernt bzw. ersetzt; keine Zeichen- und keine Längenprüfung
  (`:553`).
  - **`claude-sessions` ist gültig** (ausgeführt).
  - Abgelehnt mit WARNING werden eingebaute Namen, Aliase und Altnamen wie `sessions` (`:557-562`,
    `hermes_cli/commands.py:392-393`; ausgeführt: `/sessions`, `/help`).
  - Gleicher Name aus zwei Plugins: das spätere ersetzt still das frühere (`plugins_context.py:136-148`; ausgeführt).
- **Aufruf:** `handler(raw_args, …)` plus nur die Schlüsselwörter, die er nennt: `source`, `session_id`,
  `session_key`, `platform`, `side_question_token` (`hermes_cli/plugin_command_dispatch.py:13-41`). Die Rückgabe
  wird als `str(result)` gezeigt; `None` zeigt nichts (CLI) bzw. „(no output)" (TUI/Desktop,
  `tui_gateway/methods_tools.py:1100-1102`).
- **Wo angeboten:**
  - **Klassische CLI:** erst über das Gateway (`slash.exec`), sonst lokal (`cli.py:1236-1265`, `:1313-1332`;
    `hermes_cli/gateway_plugin_commands.py:353-386`).
  - **Desktop/TUI:** in `commands.catalog` unter „Plugin commands" (`tui_gateway/command_discovery.py:191-207`).
    `slash.exec` führt den Befehl im Profil- und Sitzungs-Scope aus (`tui_gateway/methods_tools_plugin_commands.py:18-59`).
    Ein Skill gleichen Namens gewinnt dort (`methods_tools.py:1089-1097`); unser Skill heißt
    `claude-code-sessions`, kein Konflikt.
  - **Messaging:** `_`/`-` und Groß/Klein werden gefaltet (`hermes_cli/plugins.py:1528-1534`,
    `gateway/run_inbound_hooks.py:359-417`).
  - **Telegram-Menü:** als `claude_sessions`, außer `args_hint` beginnt mit `<`
    (`hermes_cli/commands_platforms.py:31-45`, `:96-98`; ausgeführt).
  - **Discord:** im Slash-Picker (`plugins/platforms/discord/adapter.py:3944-3948`).
  - **Slack:** nur als `/hermes claude-sessions`, weil die 50er-Grenze schon mit eingebauten Befehlen voll ist
    (`commands_platforms.py:471-478`; ausgeführt: 50 Einträge, kein Plugin-Befehl).
  - **Cron:** nicht angeboten (gelesen).
- **Fehler:** `command.dispatch` schluckt die Ausnahme (`methods_tools.py:581-586`), `slash.exec` zeigt „Plugin
  command error: …" (`:1103-1104`), Messaging loggt sie und behandelt die Nachricht nicht (`run_inbound_hooks.py:371-372`).
  Doku-Abweichung: „Handler exceptions propagate"
  (`apps/docs/content/en/developer-guide/plugins/index.md:2306`); ich folge dem Code.
- **Hermes Mobile:** Der Code sagt nichts über Slash- oder Plugin-Befehle für Mobile. Die App liegt nicht im Checkout;
  `mobile.md` nennt nur denselben Listener (gelesen).

### 8f.5a Wie eine Befehlsantwort dargestellt wird (k114)

Die Form der Antwort von `/claude-sessions` hängt an Hermes' Schlüsselwort `platform`; der Handler nennt es und
reicht es weiter (`claude_code_sessions/__init__.py`, `command.py`). Werte am Pin v1.0.7 (`364f6582`):

| Oberfläche | `platform` | Quelle | Antwort |
|---|---|---|---|
| Klassische CLI, lokal | `"cli"` | `cli.py:1327-1331` | Zeilen ohne Codeblock |
| Desktop, TUI über `slash.exec`/`command.dispatch` des `tui_gateway` | Quelle der Sitzung: `"desktop"` oder `"tui"` | `tui_gateway/methods_tools_plugin_commands.py:29`, `session_workdir.py:493-495`, `agent_factory.py:32-36` | Zeilen ohne Codeblock |
| Messaging | `source.platform.value`: `"telegram"`, `"slack"`, `"discord"`, … | `gateway/run_inbound_hooks.py:403-407` | ein Codeblock |
| Lokale Sitzung am Sitzungs-Gateway (Session Authority) | `"local"` | `gateway/session_commands.py:260` → `run_inbound_hooks.py:375-407`; `Platform.LOCAL`, `gateway/config.py:241` | Zeilen ohne Codeblock (siehe unten) |
| unbekannter Wert, `""`, `None`, kein Schlüsselwort | | | ein Codeblock (sicherer Ausfall) |

- **Codeblock:** ```` ``` ```` erste und letzte Zeile; jeder Backtick der Antwort wird zu U+02CB (der eigene Text des
  Plugins hat keinen), damit fremder Text den Block weder öffnen noch schließen kann.
- **Ohne Codeblock** (`cli`, `tui`, `desktop`, `local`): die Oberflächen zeigen eine Befehlsantwort als reinen Text
  (unten), Backticks bleiben, damit ein kopierter Name oder Ordner der echte ist.
- **Auf jeder Oberfläche** ist kein Bild-Tag in der Antwort: `![` wird `! [`, `<img` (jede Schreibung) `< img`, über
  die ganze Antwort, weil ein Tag über zwei Felder einer Zeile oder zwei Zeilen reichen kann (Name `![a`, Ordner
  `b](http://…/x.png)`). Beide Muster am Pin brauchen die zwei Zeichen direkt nebeneinander, so wie jeder Markdown-
  und HTML-Parser; das Leerzeichen lässt den Text lesbar. Ausgeführt: `tests/contract/test_command_contract.py`
  prüft jede Antwort mit den Mustern des Pins.
- **`"local"` (entschieden, k120: Zeilen ohne Codeblock):** Am Sitzungs-Gateway ruft ein in einer lokalen
  Sitzung getippter Plugin-Befehl den Handler über denselben Weg wie Messaging, mit `platform="local"`, und gibt die Rückgabe unverändert als `output` zurück
  (`gateway/session_commands.py:563`, kein Adapter, kein `extract_images`; gelesen). Welche Clients diesen Weg nehmen
  (wohl Desktop über `native_dial`, `apps/desktop/src/api/canonical-protocol.ts:1-3`, und die klassische CLI am geteilten
  Gateway, `hermes_cli/gateway_plugin_commands.py:152`), ist nur gelesen, nicht ausgeführt. Sie zeigen die Ausgabe als
  reinen Text, Zaunzeilen wären dort sichtbar; deshalb steht `local` in `PLAIN_TEXT_SURFACES` (`command.py`).

"ausgeführt" in den Punkten unten heißt: eine Antwort im Codeblock mit Link, Bild, Hervorhebung, `<!channel>`,
`MEDIA:`-Tag, vorhandenem lokalem Pfad, `|` und `$$` lief durch die genannten Funktionen am Pin
(`.dev/venv/bin/python`, Wegwerf-Home); ein echter Telegram-, Slack- oder Discord-Lauf fand nicht statt.

- **Messaging, vor jedem Adapter:** Die Rückgabe wird `str(result)` (`gateway/run_inbound_hooks.py:420`) und läuft als
  Antwort durch `_extract_response_content` (`gateway/platforms/base.py:4269`, `:4288`, `:4165-4185`):
  - `MEDIA:`-Tags und nackte lokale Pfade im Codeblock werden **nicht** ausgeliefert (`extract_media` scannt eine
    maskierte Kopie, `:3093`; `extract_local_files` überspringt Code, `:3145-3148`; ausgeführt). Ohne Codeblock würde
    ein Ordner, der eine vorhandene Datei mit Medienendung nennt, als Anhang gesendet (ausgeführt).
  - **`extract_images` kennt keinen Codeblock** (`:2833-2852`, Muster `:1151-1153`): `![x](https://…/a.png)` (Endung
    oder Marker aus `_IMAGE_URL_MARKERS`) wird auch im Codeblock als Bild herausgezogen und aus dem Text entfernt
    (ausgeführt). Deshalb bricht das Plugin die Bild-Tags selbst (oben).
  - `[[as_document]]` und `[[audio_as_voice]]` werden überall aus dem Text gestrichen (`:3089`; ausgeführt).
- **Telegram:** Normalweg `format_message` → `to_markdown_v2` (`plugins/platforms/telegram/adapter.py:3430`,
  `:5188-5190`). Ein Codeblock, dessen Öffnung allein auf ihrer Zeile steht und dessen Schluss eine eigene Zeile
  ist, wird vor allen anderen Schritten hinter einem Platzhalter verwahrt; im Inneren werden nur `\` und `` ` ``
  maskiert, wie MarkdownV2 es verlangt (`plugins/platforms/telegram/telegram_markdown.py:368-380`); Tabellen- und
  Klammerschritte lassen Code aus (`:350` mit `gateway/platforms/helpers.py:616-628`, `:432-438`). Ausgeführt: der
  Block kommt unverändert an, nur `\` wird `\\`; ein Link bleibt Text. Der Rich-Weg (`sendRichMessage`,
  `adapter.py:3424`) ist Opt-in (`rich_messages`, Vorgabe aus, `:511`) und nur für Tabellen, Aufgabenlisten,
  `<details>` oder `$$` (`:1198-1214`); seine Vorverarbeitung lässt Code aus (`:1270-1276`, ausgeführt: Block
  unverändert). Wie Telegrams Server Markdown in einer Rich-Message liest, ist am Pin nicht zu sehen.
- **Slack:** `format_message` (`plugins/platforms/slack/adapter.py:3087-3157`) entschärft zuerst `<!channel>`,
  `<!here>`, `<!everyone>` im ganzen Text (`:3105`), verwahrt dann den Codeblock vor Link-, Escape- und
  Hervorhebungsschritten (`:3136`, `:3107-3113`). Ausgeführt: Block unverändert bis auf `&lt;!channel>`. **Nicht
  geprüft:** Slack-eigene Syntax `<https://…|Text>` bleibt im Block roh stehen (das `&lt;`-Escape `:3151` läuft
  nur außerhalb); ob Slack sie in einem Codeblock als Link zeigt, entscheidet Slack, nicht Hermes.
- **Discord:** `format_message` wandelt nur Tabellen, Codeblöcke ausgenommen
  (`plugins/platforms/discord/adapter.py:3796-3800`, `gateway/platforms/helpers.py:616-628`). Ausgeführt: Block
  unverändert. Dass der Client einen Codeblock wörtlich zeigt, ist Discords Verhalten, nicht am Pin.
- **Desktop:** `slash.exec` liefert `output` (`tui_gateway/methods_tools.py:1100-1102`); die App hängt ihn als
  Systemzeile an (`apps/desktop/src/app/session/hooks/use-prompt-actions/slash.ts:752-762`, `:478-484`,
  `utils.ts:629-631`) und zeigt ihn als **reinen Text**, nicht als Markdown: `LinkifiedText` mit `explicitOnly`
  und `whitespace-pre-wrap` (`apps/desktop/src/components/assistant-ui/thread/system-message.tsx:27`, `:279-311`,
  `:330`). Zaunzeilen wären dort sichtbar, deshalb keine. Klickbar werden nur ausgeschriebene `http(s)://`- und
  `www.`-Adressen, die als solche zu sehen sind (`apps/desktop/src/lib/external-link.tsx:24`, `:427-455`), mit oder
  ohne Codeblock (gelesen).
- **TUI:** kurze Ausgabe als Systemzeile, lange im Pager, beides reiner Text Zeile für Zeile
  (`ui-tui/src/app/createSlashHandler.ts:182-186`, `:259-261`; `ui-tui/src/components/appOverlays.tsx:426-427`);
  Zaunzeilen wären sichtbar (gelesen).
- **Klassische CLI:** `_cprint(str(result))` (`cli.py:1327-1331`), reiner Text, Zaunzeilen wären sichtbar (gelesen).
  Am geteilten Gateway druckt sie den `output` von `slash.exec` ebenso (`hermes_cli/gateway_plugin_commands.py:383-385`).

### 8f.6 Desktop-SDK für eine Seite

`D/sdk/index.ts` ist die maßgebliche Exportliste (`SDK-Doku:2845`). Alles gelesen.

- **Bereiche:**
  - `ROUTES_AREA = 'routes'` mit `data: { path }`: absolut, ein Segment, keine Parameter (`D/app/routes.ts:108-114`).
    Eingebaute Pfade gehen vor (`:136`).
  - `SIDEBAR_NAV_AREA = 'sidebar.nav'` mit `{ codicon, label, path, tier? }` (`:148-159`). Re-exportiert in
    `D/sdk/index.ts:1542-1543`.
  - In der neuen Oberfläche wird die Seite über den Chat gemalt und der Nav-Eintrag ein Rail-Knopf
    (`SDK-Doku:102-104`).
- **`host.navigate(path)`:** setzt den Hash (`D/sdk/index.ts:579-590`).
- **`ctx.os.writeClipboard(text)`:** `→ Promise<boolean>` (`D/contrib/plugin.ts:90`, `:293`). Ohne Bridge `false`
  (`:247-295`); in der Webapp `navigator.clipboard` (`D/lib/browser-clipboard.ts:40-46`).
- **`jsx`/`jsxs`:** aus `react/jsx-runtime`. Die Import-Allowlist ist genau `@hermes/plugin-sdk`, `react`,
  `react/jsx-runtime`, `react/jsx-dev-runtime` (`D/sdk/runtime.ts:63-66`); alles andere bricht das Laden ab
  (`D/contrib/runtime-loader.ts:345-369`, `:402-409`). Die Datei ist höchstens 512 KiB groß (`:758`) und wird
  unkompiliert geladen (`SDK-Doku:192-197`).
- **`PluginContext`-Glieder:** `D/contrib/plugin.ts:117-200`; `rest` `:405`, `socket` `:406`, `onEvent` `:402`.
- **UI-Kit:**
  - Allgemein: `Button`, `Input`, `Textarea`, `Badge`, `StatusDot`, `EmptyState`, `ErrorState`, `CopyButton`,
    `LogView`, `ScrollArea`, `Tabs*`, `Dialog*` (`D/sdk/index.ts:1604-1677`).
  - **Keine Tabellen-Komponente.** Listen gehen mit `PanelList`/`PanelListRow`/`PanelMeta`/`PanelPill`
    (`:1519-1536`) oder `ListRow` (`:1558`).
  - `SessionStatusDot` hängt an Hermes-Sitzungs-IDs (`:1494`) und passt nicht für Claude-Sitzungen.
- **Bestätigungsdialog:** Es gibt einen, `ConfirmDialog` (`D/sdk/index.ts:1617`). Props: `open`, `onClose`,
  `onConfirm` (darf ein Promise liefern; ein Throw zeigt den Fehler im Dialog, der Dialog bleibt offen), `title`,
  `description`, `confirmLabel`, `busyLabel`, `doneLabel`, `cancelLabel`, `destructive`, `dismissOnConfirm`,
  `secondaryAction` (`D/components/ui/confirm-dialog.tsx:18-36`).
- **Markdown/HTML – dort keinen Sitzungstext hineingeben:**
  - `MessageTextContent` rendert Markdown (Streamdown, `D/sdk/index.ts:1592`,
    `D/components/assistant-ui/markdown-text.tsx:5-6`).
  - `dangerouslySetInnerHTML` steht unter `components/` nur in nicht exportierten Teilen (`svg-embed.tsx`,
    `shiki-block.tsx`).
  - `LogView` reicht `...props` durch (`D/components/ui/log-view.tsx:8-17`), also nie eine
    `dangerouslySetInnerHTML`-Prop.
  - `SandboxedFrame` nimmt nur `http(s):`/`data:`-`src`, kein `srcdoc` (`sandboxed-frame.tsx:100-125`).
- **Klartext** (React-Kinder bzw. String-Props):
  - `LogView`: `whitespace-pre-wrap`.
  - `DecodeText` (`decode-text.tsx:34`), `EmptyState`/`ErrorState` (`empty-state.tsx:26`, `:31`;
    `error-state.tsx:53`, `:59`), `Tip` (`tooltip.tsx:262`).
  - `ConfirmDialog.description`: `whitespace-pre-line` (`confirm-dialog.tsx:175`).
  - `host.notify` `message`/`detail` als Text (`D/components/notifications.tsx:253-269`).

### 8f.7 Webapp

Die Webapp ist der Desktop-Renderer, getrennt gebaut nach `apps/desktop/dist-webapp` (`hermes_cli/webapp.py:4-7`,
`:41`). Sie hat also dasselbe SDK und denselben Lader (gelesen).

- **Woher die Plugins kommen:** Disk-Plugins und Einheitspaket-Hälften kommen über `/api/desktop-plugins/*` aus
  `<Hermes-Wurzel des Servers>/desktop-plugins/` (`hermes_cli/desktop_plugin_install.py:33-39`;
  `D/lib/browser-desktop-plugins.ts:42-43`, `:81-85`). Das ist die Wurzel, nicht das Profil-Home.
- **Wer kopiert:** Die Einheitspaket-Hälften kopiert der Server selbst, vor jedem Scan, aus Wurzel-Home und
  `profiles/*` (`hermes_cli/web_routers/desktop_plugins.py:108-119`; `desktop_plugin_halves.py:145-152`, `:449-450`).
  Diese Routen gibt es nur auf der Fläche `webapp` (`web_server_surface.py:44-46`, `:75`).
- **Neu laden:** Ein geändertes `plugin.js` lädt erst mit ⌘K → Reload (`desktop.md:896-901`).
- **`window.hermesDesktop`:** In der Webapp ist es eine verkleinerte Browser-Bridge
  (`D/lib/browser-desktop-bridge.ts:372`). `ctx.rest` geht same-origin mit Session-Kopf
  (`D/lib/browser-transport.ts:394-400`), `ctx.socket` mit Plugin-Ticket (§8f.4).
- **Nicht nachverfolgt:** ob Hash-Routen unter einem Basispfad gleich laufen.

### 8f.8 Testmuster aus hermes-verksted (Commit `121d636`, nur gelesen bzw. dort ausgeführt)

verksted ist gegen v0.23.6 gepinnt (`tests/e2e/vk_e2e/backend.py:32`). Belege links in verksted, rechts am Pin.

| Muster | verksted | Pin | Hält? |
|---|---|---|---|
| Einheitspaket `desktop/plugin.js` + `dashboard/manifest.json` (`name`, `api`, `tab.hidden`) + `router` | `verksted/dashboard/manifest.json:2-7`, `plugin_api.py:57` | `E/desktop-plugins-root.ts:13-17`; `wsd:612-650`, `:1521-1528` | hält |
| `id` = Manifest-`name` | `verksted/desktop/plugin.js:13` | `D/api/plugins.ts:115`; `wsd:1527` | hält |
| Importe nur SDK und `react` | `plugin.js:10-11` | `D/sdk/runtime.ts:63-66` | hält |
| `ROUTES_AREA`/`SIDEBAR_NAV_AREA` mit `data.path` bzw. `{path,label,codicon}` | `plugin.js:1122-1123` | `D/app/routes.ts:108-159` (neu: `tier?`) | hält |
| `broadcast_plugin_event(id, …)` + `host.onEvent('plugin.<id>.…')` | `verksted/hermes_host.py:94-95`, `plugin.js:1128` | `plugin_events.py:55-93` | hält |
| Home über `get_hermes_home()` im Handler | `plugin_api.py:65-67` | `wsd:1263-1284` | hält |
| Unit-Harness: Specifier umschreiben, als `data:`-URL importieren, falsches SDK auf `globalThis` | `tests/desktop/load-plugin.mjs:1-14`, `fake-sdk.mjs` | Lader macht dasselbe mit Blob-URL (`D/contrib/runtime-loader.ts:411`) | Mechanik hält; `make test-desktop` (`Makefile:65-66`, `node --test`) lief dort mit Node v24.19.0: 95/95 grün (Unteragent, ausgeführt) |
| Konstanten im falschen SDK von Hand kopiert | `fake-sdk.mjs:3` `'statusbar.right'`, bestätigt in `plugin.test.mjs:460` | `D/sdk/areas.ts:6` `'statusBar.right'` | **veraltet**: der Test bestätigt einen falschen Wert |
| Falscher `ctx` mit 5 Gliedern | `plugin.test.mjs:450-455` | 18 Glieder, u. a. `socket`, `os`, `storage`, `files` (`D/contrib/plugin.ts:117-200`) | teils veraltet |
| e2e gegen ein echtes Backend | `tests/e2e/vk_e2e/backend.py:32` pinnt `a6d60eda` (v0.23.6) | Pin v1.0.7 | **veraltet**: gegen einen älteren Stand gepinnt; hier nicht gegen v1.0.7 ausgeführt |

**Empfehlung (meine):** Den Unit-Harness übernehmen, mit zwei Änderungen:

1. Bereichskonstanten aus dem Pin lesen statt kopieren (`.dev/hermes-agent/apps/desktop/src/sdk/areas.ts`,
   `app/routes.ts`), und jeden vom Plugin genutzten SDK-Namen gegen `D/sdk/index.ts` prüfen.
2. Import-Allowlist und Default-Export-Form gegen `D/contrib/runtime-loader.ts:345-369`, `:436-438` prüfen.

Den Desktop-Build braucht das nicht; der Pin will Node ≥ 26 nur zum Bauen der App (`apps/desktop/package.json:15`).

**Frage an den Maintainer (aus §8f.2):** Sollen Routen, die Claude-Sitzungen stoppen und ihnen schreiben, jedem
offenstehen, der dieses Hermes benutzen kann? Das sind jeder angemeldete Webapp- und Mobile-Nutzer und jedes Profil
des Gateways, und sie erreichen jede Sitzung auf jedem Host. Oder braucht es eine eigene Schranke, etwa nur das
Profil, das die Sitzung gestartet hat, oder eine Bestätigung im Dialog? Hermes bietet dafür keine Rechte pro Route
(gelesen).

### 8f.9 Spalte neben dem Chat und Statuszeile (k159)

Am Pin v1.0.7 (`364f6582`) gelesen; Einrasten, Ziehen, Neuladen, Ausblenden und Wiederholen mit der Webapp des Pins unter
Linux ausgeführt (neue und klassische Oberfläche, erfundene Daten). Nicht im echten Desktop, nicht unter Windows.
`S/` = `D/components/pane-shell/tree/`.

- **Bereiche:** `PANES_AREA = 'panes'`, `STATUSBAR_AREAS.right = 'statusBar.right'` (`D/sdk/areas.ts:5-6`),
  `PALETTE_AREA = 'palette'` (`D/app/command-palette/contrib.ts:13`, Nutzlast `:16-34`).
- **Ein fehlender SDK-Name bricht das Laden der ganzen Datei:** Der Lader baut aus den vorhandenen SDK-Namen ein
  ES-Modul (`D/sdk/runtime.ts:43-58`); ein Import, den dieses nicht exportiert, ist ein Fehler beim Binden. Bereiche, die
  ein älteres Desktop nicht haben muss, stehen deshalb als Zeichenkette im Plugin (ein unbekannter Bereich wird nur
  nicht gezeichnet), neuere Glieder von `host` werden erst beim Gebrauch gesucht. `Codicon`, `Tip`, `host`, `revealPane`
  und `uncloseable` gibt es schon in v0.23.6 (mit `git show v0.23.6:…` nachgesehen).
- **Kennung der Spalte:** `<Plugin-Kennung>:<id>` (`D/contrib/plugin.ts`, `createPluginContext`).
- **Platz:** `dock: { pane: 'workspace', pos: 'right' }`; eine `width` macht die Spalte fest breit, `minWidth` und
  `maxWidth` begrenzen das Ziehen (`S/renderer/track-model.ts:43-57`). Aufgenommen wird sie einmal; danach gilt der
  gespeicherte Baum (`S/store.ts:1355-1376`, `:1481`).
- **`placement: 'main'`, nicht `'right'`:** `'right'` ist die rechte Seitenleiste der App, die mit allem darin aus- und
  eingeblendet wird und geschlossen startet. Hermes' eigene Spalte „Scheduled jobs" macht es genauso
  (`D/plugins/hermes-bots/plugin.tsx:563-598`).
- **Schließen schaltet das Plugin ab:** „Close" an der einzigen Spalte eines Plugins ruft `setPluginEnabled(id, false)`
  (`S/store.ts:969-1008`; SDK-Doku „Panes"), damit verschwände auch die Seite. Mit `uncloseable: true` bietet die App kein
  „Close" an (`S/renderer/tree-group.tsx:879`, `:907`). Das eigene X nimmt den Beitrag zurück (der Disposer von
  `ctx.register`) und merkt es sich in `ctx.storage`; der Platz bleibt im Baum, so dass die Spalte dort und so breit
  wiederkommt, wie sie war.
- **`host.revealPane(id)`** holt sie nach vorn und klappt ihre Zone auf (`D/sdk/index.ts:1226-1235`, `S/store.ts:1179`);
  nur auf einen Klick. `host.undismissPane` wird nicht gebraucht.
- **Statuszeile:** ein Beitrag mit `render` besitzt seinen Platz (`D/app/contrib/panes.tsx:190-211`). Die neue Oberfläche
  zeigt die Leiste nur unter „Advanced" und wenn sie offen ist (`D/app/redesign/portal-status-bar.tsx:184-204`), sonst
  stehen die Einträge im „System"-Popover; darum gibt es daneben den Eintrag in der Befehlspalette. Die SDK-Doku (`:110`)
  sagt noch, die neue Oberfläche habe keine Statuszeile; der Code am Pin hat sie.
- **Socket mit Parameter:** `ctx.socket('/events?…')` reicht die Abfrage durch (`D/api/plugins.ts:138-171`,
  auch beim nativen Weg `:151`); Hermes' Kanban nutzt es ebenso.

## 8g. Umbenennung in `claude-code-sessions` (k129, Teil 1 von k128)

Am Pin v1.0.7 (`364f6582`) gelesen; "ausgeführt" heißt hier: die Contract-Tests unter `tests/contract/` liefen mit dem
neuen Namen (Wegwerf-Homes in `.dev/test-homes/`, Paket als `plugins/claude-code-sessions` verlinkt). Kein echter
Desktop-, Webapp- oder Gateway-Lauf. Nicht unter Windows ausgeführt.

| Was | Woran es hängt | Beleg | Wie |
|---|---|---|---|
| Schlüssel des Plugins | Manifest-`name` (außerhalb eines Kategorie-Ordners), nicht der Ordnername; daran hängen `plugins.enabled`, `plugins.entries.<id>` (`get_config`, `allow_gateway_injection`) und `ctx.plugin_id` | `hermes_cli/plugins_manifest.py:604-605`, `hermes_cli/plugin_identity.py:48-50`; `plugins_context.py:84`, `:526` | gelesen; ausgeführt (Laden, Einstellungen) |
| Agent-Modul | `hermes_plugins.<slug>`, der Slug ersetzt `-` durch `_`: bleibt `hermes_plugins.claude_code_sessions` | `hermes_cli/plugins_loader.py:927` | gelesen; ausgeführt |
| Route und Dashboard-Modul | `/api/plugins/<Manifest-name der Dashboard-Hälfte>/`, Modul `hermes_dashboard_plugin_<name>` (Bindestrich im `sys.modules`-Namen, kein Import über Punkte) | `wsd:1518`, `:1525-1529` | gelesen; ausgeführt (`/api/plugins/claude-code-sessions/…`) |
| Desktop-Hälfte | `ctx.rest` baut den Pfad aus der JS-`id`; die Ein/Aus-Entscheidung des Nutzers ist unter der `id` gespeichert, ein Paket mit Marker ist standardmäßig aus; angezeigt wird `name`, sonst `id` | `D/api/plugins.ts:115`; `D/contrib/plugins-store.ts:49`, `:76-80`; `D/contrib/runtime-loader.ts:686`, `:476` | gelesen; die Seitenmodule mit Node-Tests (`tests/desktop/`) |
| `label:` in `plugin.yaml` | angenommen (bekanntes Feld), am Pin nirgends angezeigt | `hermes_cli/plugins_manifest.py:35` | gelesen |
| Skill | `<Manifest-name>:<name>`, also `claude-code-sessions:claude-code-sessions` | `hermes_cli/plugins_content.py:53-54` | gelesen; ausgeführt |
| Zustand | `<HERMES_HOME>/plugin-data/agent-plugin-<slug>-<sha256(id)[:8]>/state.json`: alt `agent-plugin-claude_code_sessions-0c8b797d`, neu `agent-plugin-claude-code-sessions-008f524a` | `plugins_state.py:93-101`, `:140-147`; `hermes_cli/plugins_manifest.py:60-69` | gelesen; ausgeführt (`tests/contract/test_state_takeover.py` vergleicht mit Hermes' `PluginState`) |
| Installation | `hermes plugins install …/claude_code_sessions` legt den Ordner nach dem Manifest-`name` an: `plugins/claude-code-sessions`; die Frage `Enable '<name>' now?` nennt denselben Namen | `hermes_cli/plugins_cmd_install.py:542-557`, `:826`, `:956` | gelesen |
| Hosts-Datei | fester Name im Home, hängt nicht am Plugin-Namen: `<HERMES_HOME>/claude-code-sessions.yaml` | `claude_code_sessions/hermes_host.py` (`REGISTRY_FILE`) | gelesen |

**Was mitzieht, was bleibt (Vorschlag auf k128, umgesetzt in k129):** Mit der Kennung ziehen Manifest-`name` in
`plugin.yaml` und `dashboard/manifest.json`, die `id` der Desktop-Hälfte, `hermes_host.PLUGIN_ID`, das Präfix des
`rule_key` der Freigabe (`confirm_gate.PLUGIN`, §8c) und der Kopf jedes Wecktexts (`[claude-code-sessions]`). Anzeigename
`Claude Code Sessions` in `plugin.yaml` (`label`), `manifest.json` (`label`), `name` der Desktop-Hälfte, Seitenleiste
und Seitenüberschrift. Es bleiben: der Paketordner `claude_code_sessions/` im Repository, das Werkzeugset
`claude_code_sessions`, der Hilfsaufgaben-Schlüssel `claude_code_sessions_judge` (gespeicherte Werkzeugwahl und
Modellwahl überleben), die Werkzeugnamen, Logger- und Thread-Namen.

**Übernahme des Zustands:** `HermesHost` kopiert beim Laden (in `register`, mit gebundenem Home) die alte
`state.json` in den neuen Ordner, wenn dort keine liegt (`hermes_host._take_over_state`). Der alte Pfad kommt aus
Hermes' eigenem `PluginState("claude_code_sessions")`; die neue Datei wird exklusiv angelegt (`open(…, "xb")`, Modus
0o600 wie `plugins_state.py:195`), nie überschrieben; die alte bleibt. Ein Fehler wird geloggt und kostet das Plugin
sonst nichts. Nicht abgedeckt (gelesen, meine Einschätzung): ein `PluginState.set` unter der neuen Kennung aus einem
anderen Prozess genau zwischen seinem Lesen und seinem atomaren Ersetzen (`plugins_state.py:179-195`) würde die Kopie
ersetzen; Hermes' Sperre (`_locked_plugin_state`) ist privat und wird nicht benutzt. Konfiguration
(`plugins.enabled`, `plugins.entries.<id>`), Plugin-Ordner und Desktop-Schalter zieht der Handbuch-Schritt um
(`docs/windows-acceptance.md` §6.5).

## 9. Gate

| Bedingung (Entwurf §9) | Befund | Hält? |
|---|---|---|
| `spawn_task` vorhanden | Vorhanden (`plugins_context.py:264`), aber aus einem Werkzeug-Handler nicht nutzbar: keine laufende Schleife bzw. verwaister Task (ausgeführt). Zwei Ersatzwege (§2): ein eigener Thread mit `on_unload`, oder ein async Hook (`pre_gateway_dispatch` / `post_gateway_admission`), der `spawn_task` auf der Gateway-Schleife ruft. Der Hook feuert nach dem Code nur bei Messaging-Eingang, nicht für lokale Desktop-Züge (gelesen, nicht ausgeführt). Beide sind Entwurfsänderungen. | hält an |
| `inject_message` vorhanden | Vorhanden (`plugins_context.py:433`), braucht `allow_gateway_injection`. `True` heißt nur eingeplant; eine Ablehnung beim Dispatch steht nur im Log (§3). Telegram-Sitzungen lassen sich wecken (gelesen). Desktop nur, solange die Unterhaltung lebt bzw. angesehen wird; eine geschlossene wird nach Ruhestand abgelehnt (gelesen, nicht ausgeführt). | bedingt |
| Telegram im selben Prozess wie die Werkzeuge | Ein Gateway pro Host bedient alle Profile, Desktop und Messaging (gelesen). Ob Telegram beim Maintainer auf diesem Host läuft und ob das Backend nativ unter Windows oder in WSL läuft, ist aus Code nicht entscheidbar. | nicht entscheidbar |

**Gate: hält an.** `spawn_task` ist vorhanden, aber nicht so nutzbar, wie der Entwurf es annimmt. Desktop-Wecken ist eingeschränkt. Die Prozessfrage braucht die Antwort des Maintainers. Aufgaben 3–10 hängen nicht davon ab.

Fragen an den Maintainer:

1. **Hintergrundarbeit:** Welcher Weg ersetzt `spawn_task` aus dem Werkzeug-Handler?
   - (a) Ein plugin-eigener Thread, beendet über `ctx.on_unload`. Er startet mit dem Plugin und läuft unabhängig vom Eingang, aber außerhalb der Gateway-Schleife.
   - (b) Ein async Hook (`pre_gateway_dispatch` oder `post_gateway_admission`), der `ctx.spawn_task` auf der Gateway-Schleife ruft. Er startet erst mit der ersten Messaging-Nachricht und, nach dem Code, nie in einem reinen Desktop-Betrieb.
2. **Desktop-Wecken:** Reicht es, nur lebende bzw. angesehene Desktop-Unterhaltungen zu wecken?
3. **Prozess:** Läuft das Backend nativ unter Windows oder in WSL, und läuft Telegram auf demselben Host und Profilsatz?

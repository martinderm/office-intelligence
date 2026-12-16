# Changelog

Alle nennenswerten Änderungen am `office-intelligence`-Bundle. Format orientiert
an [Keep a Changelog](https://keepachangelog.com/de/1.1.0/); jedes Release fasst
die abgeschlossenen Feature Requests (FR) zusammen. Details: Feature-Records im
Archiv [`docs/features/_archive.md`](docs/features/_archive.md) und System Map
([L1](docs/system-map/README.md), [L2](skills/mail-desk/docs/system-map/README.md)).

## [Unreleased]

### 2026-12-16 - Task-Desk: Python-Automation & Register-Lifecycle (Issue #191)

#### Added

- **Stdlib-only Task-Desk-Runtime:** `skills/task-desk/scripts/task_desk_core.py`
  plus die drei CLIs `task_preflight.py` (read-only Kontext, Kandidaten-/
  Release-Gate, Meeting-Metadaten, Routing-/Registerstatus), `task_dispatch.py`
  (strikte Decision-/Register-Validierung, v2-Bootstrap nur bei beiden fehlenden
  Registern, `awaiting_dispatch→dispatched→resolved`, `--resolve`,
  `--bootstrap-empty-registers`) und `task_reconcile.py` (Lifecycle-Close,
  `--dry-run`, Drift-Report). Kanonischer JSON-Envelope
  `{action, success, state, message, data, error}` (einzeilig via `--json`, Exit
  0/1/2, auch argparse-Fehler als Envelope).
- **Register-Lifecycle & Adapter-Grenze:** additive v2-Felder `status`
  (`open|closed`) und `closed_at` in `created-tasks.json`; exakte 5-Zeilen-Factored
  Attribution; `p1→4`…`p4→1`-Priority-Bridge; Todoist-Adapter (`list_tasks.py
  --all --compact --json`, `create_task.py` mit bounded Timeout, injizierbarem
  Runner und `--todoist-cache`-Vorrang); `dispatch_unknown` ohne Retry bei
  Timeout/Non-zero/Malformed/fehlender Task-ID/Index-Write-Fehler.
- **Hermetische Tests:** 5 Testmodule + 1 Support-Modul / 66 Testmethoden unter
  `skills/task-desk/tests/` mit synthetischen Workspaces, Fake-Adaptern und echter
  shared `workspace_lock_guard`-Integration (Guard in place, nie kopiert).

#### Changed

- **v2/v1-Bridge & Lock-Guard:** v1 bleibt read-only/`legacy_read_only` ohne
  Alias/Migration/Byte-Rewrite, Dispatch verweigert v1-Mutationen; malformed/
  unbekannte Versionen fail-closed ohne Byte-Änderung; Guard-Root-Auflösung
  explizit → `WORKSPACE_LOCK_ROOT` → `<workspace>/.agents/skills/workspace-lock`,
  fehlende Installation fail-closed. Atomare Writes je Datei (`tempfile` +
  `os.replace`), keine Multi-File-/SaaS-Atomarität, keine Exactly-once-Behauptung.
- **Synchronisierte Dokumentation:** `skills/task-desk/SKILL.md`,
  `references/task-schemas.md` und `references/task-routing.md` von doc-only auf
  implementierte Runtime aktualisiert; L1-System-Map (`README.md`, `objects.md`,
  `processes.md`, `effects.md`) mit frischer Metrik (13 Dateien, 5 Testmodule +
  1 Support-Modul / 66 Testmethoden) sowie die Task-Desk-Aussagen der
  Mail-Desk-L2 minimal synchronisiert (`synthesis.md`-Bezug und „kein
  `batch-runner.md`“ erhalten).

#### Fixed

- **Task-Desk-Härtung nach Review:** Kontrollzeichen und Zeilenumbrüche werden in
  den Single-Line-Attributionsfeldern (`title`, `context_title`, `evidence_ref.anchor`,
  `reason`, `source.id`) sowie zur Konsistenz in `context.id` und in der
  Register-`title`-Validierung abgelehnt, einschließlich C1 (`U+0080-U+009F` inkl.
  NEL `U+0085`) und der Unicode-Zeilenseparatoren `U+2028`/`U+2029`; `render_attribution`
  prüft defensiv exakt fünf Zeilen. Attribution und `create_task.py`-Argumente
  werden vor dem Persistieren des `awaiting_dispatch`-Queue-Eintrags aufgebaut, sodass
  ein abgelehnter Record keine Register-Mutation oder Orphan-Einträge hinterlässt.
  `--todoist-cache` verlangt
  für Preflight und Reconcile ein JSON-Objekt mit Pflicht-`tasks`-Array (fehlend/
  malformed fail-closed vor Planung/Writes); Reconcile-Real-Writes verlangen beide
  Register als valide v2-Register. `--timeout-seconds <= 0` liefert über alle drei
  CLIs einen Argumentfehler-Envelope mit Exit 2; `create_task.py` erhält alle Werte
  in argparse-sicherer `--option=value`-Form (Titel/Werte mit führendem `-`).
- **Task-Desk-Vertragskonformität:** `todoist-api` bleibt unverändert; dessen
  API-v1-`due_string`-Fix, Nutzung von `update`/`close`, `--all`/`--compact` und
  fehlende Section-Listings sind ausdrücklich Follow-up außerhalb dieses PRs.

### 2026-12-16 - Mail-Desk: v3 UIDPLUS-ID-selektives Draft-Löschen (Issue #184 Option a)

#### Added

- **UIDPLUS-Capability & begrenzte v3-Expunge-Pfade:** `core/himalaya.py`
  probe und cached die Serverfähigkeit pro aufgelöster Installation/Profil/
  Config/Account über das explizite, begrenzte `imap raw CAPABILITY` und
  akzeptiert nur eine exakte Serverantwort mit dem Token `UIDPLUS`. Fehlt sie
  oder schlägt die Probe fehl, brechen `delete_draft` und `replace_draft` vor
  jedem Write mit `expunge_uidplus_unsupported` ab.
- **ID-selektives Löschen:** `delete_draft` listet vorab (Ziel vorhanden, kein
  fremdes `\Deleted`), setzt per genau einem begrenzten `imap store`
  (`+FLAGS.SILENT`/`(\Deleted)`) nur die Ziel-UID, verifiziert post-store nur
  die Zielmarkierung, führt ein begrenztes `imap raw`-Skript
  `SELECT "<folder>"` + `UID EXPUNGE <uid-set>` aus und prüft post-expunge Ziel
  weg/alle anderen intakt. Jede Abweichung stoppt ohne weiteren Write mit
  `expunge_selection_failed`. Die Antwort trägt `expunge_mode="uidplus"`,
  `uidplus`, `flagged_uids` und `expunged_uids`; `replace_draft` prüft die
  Capability vor dem Ersatz-APPEND und nutzt nach verifiziertem APPEND denselben
  selektiven Löschpfad.
- **Übersetzungsgrenze:** `core/himalaya_profile.py::translate_v3_arguments`
  akzeptiert nur `imap raw CAPABILITY`, das exakte
  `SELECT "<folder>"`+`UID EXPUNGE <uid-set>`-Skript und `imap store` mit
  expliziter Ordnerangabe, `+FLAGS.SILENT`/`(\Deleted)` und numerischen UIDs;
  `imap expunge`/`folder expunge`/andere `imap`-Formen werden fail-closed
  abgewiesen (`himalaya_expunge_unsupported`/`himalaya_command_unsupported`).
  Kein `message delete`, kein Move-to-Trash, kein mailbox-weites Expunge.
- Synchronisiert: `references/drafts-and-attachments.md`,
  `references/backends/himalaya.md`, `references/cli-operations.md`,
  `SKILL.md`, L1-/L2-System-Map (`README`, `processes`, `effects`, `objects`).

### 2026-12-16 - Mail-Desk: Draft-Pfad Reply/Forward, MIME-Compiler, Dry-Run, Liste & Idempotenz (Issue #100)

#### Added

- **Gemeinsamer MIME-Compiler:** `skills/mail-desk/scripts/core/mime.py::build_message`
  für `save_draft`/`save_reply_draft`/`save_forward_draft`; `Message-ID`,
  `In-Reply-To` und `References` werden exakt als ASCII-Literale geschrieben
  (niemals RFC 2047, exakte Schreibweise/`<...>`), References dedupliziert und
  die Quell-/Antwort-ID nur bei Fehlen ergänzt; Nicht-ASCII-Betreff und
  Anzeigenamen werden RFC 2047 kodiert; der bisherige
  `build_draft_message`-Output bleibt byte-identisch.
- **Antwort-/Weiterleitungsentwürfe:** `save-reply-draft`/`save_reply_draft`
  leiten To/Cc/Betreff (`Re:`/`AW:`), `In-Reply-To` und `References` aus
  `<folder>/<envelope-id>` ab und hängen einen deterministischen Originalblock
  unter den neuen Text; `save-forward-draft`/`save_forward_draft` nutzen den
  Block `Weitergeleitete Nachricht` ohne Threading-Header; Anhänge werden per
  SHA-256 zurückgelesen. `save-draft` unterstützt `--cc`, `--bcc`,
  `--in-reply-to`, `--references`, gebundenes Account-`From`,
  `--allow-unthreaded` und `--idempotency-key`.
- **Guards/Idempotenz:** `Re:`/`AW:`-Betreff ohne Threading-Header bricht
  fail-closed mit `draft_unthreaded_reply_refused` ab (Override setzt
  `unthreaded_override`); Idempotenzschlüssel im Draft-Journal liefern
  verifizierte Retries ohne zweiten APPEND und stoppen bei Konflikt/unverifiziertem
  Zustand mit `draft_idempotency_conflict`/`draft_idempotency_state_ambiguous`.
- **Read-only & Lookup:** `validate-raw-draft --eml` ist ein reiner Dry-run ohne
  Mailbox-/Journal-Write; `list-drafts` listet Drafts inklusive
  Anhang-Inventar (Dateiname, MIME-Typ, SHA-256) read-only.
  `find_envelopes_by_message_id` beendet unvollständige v1-Listungen sofort ohne
  Header-Reads und nutzt unter v3 die strukturierte Suche
  `envelope search mid:<normalized>` (fail-closed) auch in
  `verify_in_target_folder`; der v3-Read bewahrt `raw_message_id` exakt neben
  normalisierter `message_id`.
- Synchronisiert: `skills/mail-desk/SKILL.md`,
  `skills/mail-desk/references/drafts-and-attachments.md`,
  `skills/mail-desk/references/cli-operations.md`, L1-/L2-System-Map
  (`README`, `processes`, `effects`, `objects`); Regressionen in
  `skills/mail-desk/tests/test_issue100_draft_path.py`.

### 2026-12-16 - Meeting-Desk: Python-Automatisierung & Orchestrierung (Issue #190)

#### Added

- **CLI-Subcommands im Meeting-Writer:** `ingest_meeting.py --publish-summary
  --meeting-id <id> --summary <datei> --workspace <ws> [--reviewed]
  [--dry-run|--apply] --json` und `--retitle --meeting-id <id> --title "<titel>"
  --workspace <ws> [--dry-run|--apply] --json` delegieren an die bestehenden
  Seams `publish_registered_summary`/`retitle_registered_meeting`. Plan/Dry-run
  ist der Default (ohne Lease, keine Mutation); `--apply` verlangt eine eigene
  aktive Workspace-Lock-Lease; jeder Aufruf liefert genau einen kanonischen
  Sechs-Feld-Envelope mit Exit 0/2/3. `--summary` wird als komplette Datei inkl.
  Frontmatter streng (UTF-8, reguläre Datei, ≤ 4 MiB, Steuergrenzen) vor
  Planung/Mutation validiert. `--capabilities` bleibt read-only mit unveränderten
  Action-Namen.
- **Deterministischer Collect/Apply-Loop:** Neu `skills/meeting-desk/scripts/
  meeting_preflight.py` (read-only, keine Lease/Netzwerkaufrufe,
  `meeting-preflight/1`) liefert Registry-Vergleich, kompaktes Arbeitspaket
  (gestempelte Utterances, `summary_md2`, Speaker-Labels/-Vorschlag), begrenzte
  Entity-Kandidaten, strukturierten EVID-Kontext (`entries` für den Tag,
  `month_entries` für den Monat mit `evid_id`/`journal`/`date`/`title`/
  `meeting_id`, `next_evid_id` oder `null` bei voller Sequenz) und normalisierte
  offene Tasks. Neu `skills/meeting-desk/scripts/finalize_meeting.py` (`meeting-finalize/1`)
  führt Plan/Apply für Korrekturvalidierung, Builder+Check mit echten
  `corrections_count`/`unklar_count`, optionalen Summary-Publish (`--reviewed`)
  und optionalen EVID-Block-Render/atomaren Append ins kanonische Monats-Journal
  aus (kanonischer `summary_path`, Topic-vor-Projekt, `--journal` für ungemappte
  Meetings; Journal exakt `<YYYY-MM>.md` des Meeting-Monats und kein
  registrierter Artefakt-/Ownership-Pfad; Default-EVID-Rerun idempotent über
  `Quelle`-`meeting_id` bzw. Konflikt-Rejection, explizite ID über alle
  Tagesjournale geprüft, nächste freie Sequenz journalübergreifend).
- **Regressionen:** `test_issue190_ingest_cli.py` (19), `test_issue190_builder_check.py`
  (12), `test_issue190_preflight.py` (7), `test_issue190_finalize.py` (19); die
  meeting-desk-Suite umfasst nun 244 Testmethoden in 6 Modulen.

#### Changed

- **Review-Abschluss im Summary-Seam:** `publish_registered_summary(...,
  reviewed=True)`/`--publish-summary --reviewed` setzt bei erfolgreichem Apply
  `content_status: "curated"`, `review_recommended: false` und entfernt das
  `content-changed`-Token aus `review_reason` (übrige Tokens behalten ihre
  Reihenfolge; additive Statuswerte, Legacy-Werte bleiben erhalten). Bei
  byte-identischer Summary wird nur die Register-Transition angewandt (kein
  Summary-Rewrite, Ownership unverändert). Ohne `--reviewed` bleibt es
  `provisional`/reviewpflichtig; unveränderter Reingest/Retitle erhalten
  `curated`, geänderter generierter Inhalt fällt zurück.
- **Builder-`--check` und `--meeting-id`-Auflösung:** `--check` ohne
  `--meeting-id` liest die Meeting-ID aus dem führenden `--out`-Frontmatter
  (`meeting_id:` JSON-String) oder bricht fail-closed mit Exit 2 ab — kein
  Dateinamen-Stamm-Fallback mehr. Reines `--check` läuft ohne `--workspace`
  (Workspace-Wurzel aus dem kanonischen Zonensegment des `--raw`-Pfads, sonst
  Exit 2); Build und `--init-template` verlangen weiterhin `--workspace`. Mit
  `--workspace` + `--meeting-id` werden ausgelassene Pfade/Metadaten aus dem
  eindeutigen `meetings.json`-Eintrag aufgelöst (`--raw`, `--out`, `--title`,
  `--date`, `--date-string`, `--corrections` Default `<stem>.corrections.json`);
  explizite Optionen gewinnen, Fehlfälle sind fail-closed (Exit 2).
- **Dokumentation/System Maps:** `skills/meeting-desk/SKILL.md`,
  `scripts/README.md`, `references/data-model.md`, `references/meeting-workflow.md`
  sowie L2- und L1-System-Map mit frischen Metriken (21 Dateien, 244 Tests in
  6 Modulen) synchronisiert.

#### Fixed

- **Wiederholte `content-changed`-Tokens:** `review_reason` wird auf jedem
  Anhängepfad tokenweise dedupliziert (Semikolon-getrennte Tokens, erste
  Occurrence-Reihenfolge, andere Tokens unangetastet); Entfernen erhält die
  Reihenfolge der übrigen Tokens.
- **Doku-Korrektur:** Veraltete „kein CLI-Flag"-Aussagen zu
  `publish_registered_summary`/`retitle_registered_meeting` durch die neuen
  CLI-Verträge ersetzt und Review-Status-/EVID-Regeln präzisiert.
- **EVID-Idempotenz/Journal-Schutz im Finalize:** Default-IDs finden einen
  vorhandenen Block derselben stabilen `meeting_id` in der `Quelle`-Zeile über
  alle Monatsjournale (identisch = No-op mit bestehender ID/Journal, abweichend =
  Exit 2); explizite `--evid-id` wird über alle Tagesjournale auf Duplikate/
  Konflikte geprüft, die nächste freie Sequenz vermeidet alle Tages-IDs. Das
  Journal muss `memory/evidence/.../<YYYY-MM>.md` des Meeting-Monats sein und
  darf weder registrierter Artefaktpfad noch im Ownership-Record stehen.
- **Modus-irrelevante Flags:** `ingest_meeting.py` weist `--publish-summary`
  fremde Optionen (`--title`, `--transcript`, `--raw`, `--date`, …) und
  `--retitle` fremde Optionen (`--reviewed`, `--summary`, …) mit Exit 2 vor
  jeder Planung/Mutation ab; `finalize_meeting.py` verlangt `--summary` für
  `--reviewed` und `--evid-input` für `--evid-id`/`--journal`.
- **Builder-Auflösung/Prüfung:** Die Register-Auflösung greift nur bei
  mindestens einer fehlenden Pfadoption (`--raw`/`--corrections`/`--out`; alle
  drei explizit = Legacy-Explizitmodus mit leeren Metadaten), Alias-Treffer
  normalisieren auf die stabile `meeting_id`, und der `--out`-Frontmatter-Read
  ist containment-geprüft sowie auf reguläre, linkfreie Dateien ≤ 4 MiB begrenzt.
- **Preflight-EVID-Kontext:** `meeting_preflight.py` liefert strukturierte
  `entries` (Tag) und `month_entries` (Monat) mit `evid_id`/`journal`/`date`/
  `title`/`meeting_id` sowie `next_evid_id: null` bei ausgeschöpfter 01..99
  Sequenz (nie `100`).
- **Ingest-Zeitnormalisierung:** Die nicht angeforderte `_same_utc_instant`-
  Sonderbehandlung in `_project_entry` wurde rückgängig gemacht; `dateString`
  folgt wieder strikt dem normalisierten `start.utc`, und der Test-Seed nutzt
  die Writer-Normalisierung statt einer Produktions-Sonderbehandlung.

### 2026-12-02 - Mail-Desk: Batch-Artefakte, Sync-Replay-Zähler und HTML-Preview (Issue #172)

#### Fixed

- **Wrapper-Retention schützt den aktiven Satz:** `_prune_output_dir` erhält den
  aktiven Envelope und die aktive Progress-Datei des laufenden Aufrufs immer;
  `--keep N` begrenzt nur die ungeschützten Dateien. Der exakte Incident-Trigger
  bleibt unbekannt; parallele Same-Mode-Läufe können sich weiterhin gegenseitig
  prunen (Restrisiko).
- **Sync-Sent-Checkpoint-Replays sind ehrlich gezählt:** Checkpoint-Tage liefern
  `envelopes_replayed`; `envelopes_examined` bleibt die Zahl der Live-Reads,
  `total_envelopes_examined = envelopes_examined + envelopes_replayed`. Der
  Erfolgs- und der Partial-Envelope sowie der Wrapper-Summary tragen den neuen
  additiven Zähler.
- **HTML-only Preview-Fallback:** Nach erfolgreichem Full-Read füllt ein leeres
  Preview-Feld aus dem bereits auf 600 Zeichen begrenzten Full-Read-Preview;
  kein Full-Text-Leak über 600 Zeichen.
- Synchronisiert: L1-/L2-System-Map, `references/batch-runner.md`,
  `references/cli-operations.md`; Regressionen in
  `tests/test_issue172_batch_artifacts.py`.

### 2026-12-02 - Mail-Desk: stale Inspect-Cache fail-closed (Issue #171)

#### Fixed

- **Stale `batch-inspected.json` ist keine Skip-Autorität mehr:** `draft` reuse
  nur Einträge mit eigener normalisierter Message-ID, die nicht im aktuellen
  `final-location-index.json` stehen, und nur bei `order=oldest` +
  `skip_known=true`; `newest`, jeder andere Order und `skip_known=false` listen
  frisch (der frische Scan darf bekannte Mails gemäß Flag liefern). Ein
  `read_escalation.status="failed"` bzw.
  `review_reason="read_escalation_failed"` verwirft den Cache und listet genau
  einmal neu; ein erneut unsauberer Satz endet `ok=false` /
  `status="read_escalation_failed"` statt `completed` und erzeugt im
  Runner/CLI-Envelope `success=false` statt `state=Completed`.
- **Konsumierter Cache wird aufgeräumt:** Der neue
  `skills/mail-desk/scripts/core/inspected_cache.py` entfernt nach vollständig
  erfolgreichem `execute`/`reconcile` ausschließlich Einträge, deren
  normalisierte Message-ID im erfolgreichen Satz liegt; fremde und ID-lose
  Einträge bleiben, die Datei wird nur bei leerer `emails`-Liste gelöscht, und
  Cleanup-Fehler beeinflussen den Batch nicht. Der Cleanup betrifft den
  Standardpfad; ein per Config gesetztes `inspected_file` verwaltet der
  Aufrufer. Ein abgeschlossener Read-only-Reconcile ist nur für die Mailbox
  read-only und darf den lokalen Cache prunen.
- Synchronisiert: L1-/L2-System-Map, `references/batch-runner.md`,
  `references/cli-operations.md`; Regressionen in
  `tests/test_issue171_stale_inspected_fail_closed.py`.

### 2026-11-27 - Himalaya v3: list_envelopes mit Ein-Seiten-Semantik

#### Fixed

- **Ein-Seiten-Semantik für `list_envelopes`:** `page_size` ist die Größe genau
  einer Seite (`-s <n>`), und `op_list_envelopes` verfolgt `nextPage` nicht mehr
  implizit — der Default liefert genau eine Seite. Die Live-Form ist das
  v3.0.0-Schema-Objekt `{envelopes,errors,nextPage,total}` (2026-11-27, read-only:
  eine Seite mit 5 Envelopes, 5/5 `messageId`, keine Werte persistiert); die
  Top-Level-Arrayform bleibt als Kompatibilität akzeptiert. `max_pages` ist die
  explizite Python-Follow-Grenze (Gesamtseiten inkl. erster, Default 1, Maximum
  100, `bool` ausgeschlossen, Validierung vor jedem Kind); explizite Grenzen
  unter 100 enden sauber; die harte Grenze der Batch-/Full-Listing-Pfade
  beträgt 100 Seiten inklusive der ersten Seite und bleibt fail-closed. Keine
  CLI-Flag-, Budget- oder Timeout-Änderung; v1-argv und Array-Verhalten bleiben
  byte-identisch.
- Synchronisiert: `references/backends/himalaya.md`,
  `references/cli-operations.md`, L2-System-Map (`README` §47,
  `objects.md`) und L1-System-Map (Live-Form-Phrase).

### 2026-11-27 - Himalaya v3 Live-Fix: nativer `-c`-Token, stdout-Fehlerkanal, Timeout-Details

#### Fixed

- **Profilabhängiger `-c`-Config-Token:** `build_himalaya_command()` leitet den
  Token aus dem aufgelösten Pfad ab (kein erneutes Lesen von `HIMALAYA_CONFIG`)
  und übergibt dem v3-Profil die native Schreibweise — ein nativer Laufwerkspfad
  bleibt nativ, eine lokale Admin-Share-Angabe `\\localhost\<drive>$\<rest>` wird
  zu `<drive>:\<rest>` (Host/Laufwerk case-insensitiv, slash-tolerant), ein echter
  Remote-UNC-Pfad bleibt unverändert. Das v1-Profil behält die byte-identische
  normalisierte UNC-Form. `resolve_himalaya_profile_or_none()` validiert bei
  fehlgeschlagenem normalisiertem Check den rohen, expandierten Pfad und hängt
  damit nicht an der Admin-Freigabe; der
  Bootstrap-Existenzcheck und der Diagnose-Precheck laufen unverändert auf dem
  aufgelösten Pfad. Kein Konfigurationsinhalt wird gelesen oder geloggt.
- **v3-Fehlerkanal:** Ein Non-Zero-v3-Kind schreibt seinen JSON-Fehler
  (`{code,error,sources,backtrace}`) auf stdout. Der Adapter parst höchstens
  64 KiB und speichert nur `himalaya_error_code`/`himalaya_error_message`
  (whitespace-kollabiert, max. 500 Zeichen) plus `exit_code`; Meldung und
  Transient-Klassifikation nutzen `code: error`, stderr bleibt der Fallback.
  Ungültiges, übergroßes oder nicht-objektförmiges stdout wird ignoriert; rohes
  stdout/stderr, `sources`/`backtrace` und Mailinhalt werden nie gespeichert.
  v1 parst stdout nicht und behält `Himalaya failed: <stderr>` mit leeren
  `details`. Retry-Zahlen, Backoff und P1/P2/P3/P5-Defaults bleiben unverändert.
- **Timeout-Details:** `himalaya_timeout` trägt `timeout_seconds`, `duration_ms`,
  `stdout_chars` und `stderr_chars` der Partial-Pipes (`None` = 0, kein
  Partial-Inhalt); der Vorrang von `stats.blocked_error` bleibt unverändert.
- Synchronisiert: `references/backends/himalaya.md`, L2-System-Map (`README` §47,
  `processes.md` §6, `effects.md` §1.2/§5, `objects.md` §6) und L1-System-Map
  §2.1; neue hermetische Regression `tests/test_himalaya_v3_live_fix.py`.

### 2026-11-27 - Himalaya v3 CLI: Versionsmatrix, v3-JSON-Grenze und Expunge-Limit

#### Changed

- **Versionsbewusster Adapter (fail-closed):** genau eine `himalaya --version`-Probe
  pro `(Executable, mtime, size)` (ohne `-c`/Account/Mailbox, kurzer Timeout,
  außerhalb `TransportStats`) wählt das Profil. `1.2.x` bleibt die byte-identische
  v1-argv; `3.x` (`>=3.0.0`, `<4.0.0`) nutzt die zentrale Abbildung in
  `core/himalaya_profile.py` (`mailbox list`, `envelope list/search -m --json`,
  `-p/--page`, `--sort oldest-first|newest-first`, `message read --json`/`--raw`,
  `message add --mailbox --flag draft` ohne `--json`,
  `message copy -f/-t`, `message delete -m`,
  `flag add --flag <flag> -m`; `deleted` ist kein v3-Flag und wird als
  `himalaya_flag_unsupported` verweigert). Mehrwortige Suchwerte werden
  pimdir-konform gequotet (`subject:"Rechnung Q4"`). Unbekannte, fehlende,
  unparsebare oder nicht startbare Versionen stoppen vor jedem Mailbox-Kommando
  als `himalaya_version_unsupported` bzw. `himalaya_unavailable`; kein stiller
  Profilwechsel und kein v3-Rückfall.
- **Strikte v3-JSON-Grenze:** `core/himalaya_normalize.py` validiert die belegte
  Live-Arrayform (Pflichtkey `messageId` `string|null`) und die
  Schema-Objektform `{envelopes,nextPage,total,errors}` und normalisiert beide in
  die interne v1-kompatible Envelope-Form. v1-Arrays ohne `messageId`,
  snake_case-only `message_id`, fehlende/falsch typisierte Keys, widersprüchliche
  Duplikate, nicht-uint `total`, nichtleere `errors` und nicht fortschreitendes
  Paging sind fail-closed; schema-gültige Nulls (`Address.name`, `Flag.iana`)
  werden akzeptiert, `mailbox list` wird aus `{mailboxes,errors}` gelesen
  (`role: "drafts"` löst den Drafts-Ordner). `message read --json` bildet das
  typisierte `headers`-Objekt ab; `cc` und `references` bleiben in den
  Detailfeldern erhalten, `headers_complete` ist nur bei vollständigem Objekt wahr.
- **Alle Aufrufstellen über die Matrix:** Client, Sent-Indexer, `readiness`,
  `mailbox_preflight`, `modes/execute`, `modes/inspect`, Batch-Runner und
  `mail_desk_move_and_patch`; v3-Read nutzt die JSON-View (kein v1-Headertext),
  jeder v3-Mailbox-Listenpfad den profilrichtigen Decoder. Sent-Indexer mappt
  `--page P` auf `-p P` und `date D`/`order by date asc|desc` auf
  `date:D`/`--sort`. Kein rohes `-o json`/`-f`/`--page`/`order by` außerhalb der
  Versionsmodule.
- **v3-Expunge-Limit:** v3 hat keinen In-Place-Expunge. `delete_draft` und der
  Pflicht-Löschschritt von `replace_draft` lösen das Profil über dieselbe
  begrenzte, gecachte `--version`-Probe wie der Kommando-Builder auf (keine
  Mailbox-Aktion) und werfen `himalaya_expunge_unsupported` **vor** jedem
  Save/Append/Flag/Delete/Expunge; kein Move-to-Trash, kein Ersatz-Append.
  `save_draft`/`save_raw_draft` senden die kanonische Rohmail ohne den
  v1-CRLF-Kompensator an `message add` (ohne `-o plain`/`--json`).
- **Thread-Map:** `envelope thread` bleibt v1-only. Der Loader sendet die
  logische v1-Anfrage; unter v3 übersetzt die zentrale Abbildung sie in eine
  begrenzte `envelope list`-Seite (`messageId`/`inReplyTo`, `-s 500`), und das
  Profil des Outputs wählt den v3-Decoder. Ein Fehler deaktiviert nur den
  Accelerator.
- **Suche fail-closed:** `himalaya_search_query_unsupported` und
  `himalaya_json_incompatible` werden aus dem Folder-Sweep (seriell und threaded)
  re-raised statt als leeres Ergebnis zu enden; der v3-Freitextfall wird nach der
  ersten (lesenden) Listung verweigert.

#### Tests/Doku

- Neue hermetische Module `skills/mail-desk/tests/himalaya_v3_fixtures.py`,
  `test_himalaya_v3_cli_profile.py`, `test_himalaya_v3_json_adapter.py` und
  `test_himalaya_v3_callsites.py`; beide Transportschienen
  (`subprocess.run`, `_POPEN`) gescriptet, kein echter Himalaya-Prozess, keine
  Mailbox, kein Netzwerk, keine Credentials. Die Pre-Write-Guards laufen ohne
  Hint-Patch über die echte, gecachte Profilprobe; der Adapter hat **keinen
  Live-Nachweis**; die v3.0.0-Feldwerte sind externe read-only Referenzevidenz.
- Synchronisiert: `references/backends/himalaya.md` (Versionsmatrix, v3-JSON,
  Paging/Suche, Expunge-Limit), `references/cli-operations.md`, `SKILL.md`,
  L2-System-Map (README §47, §44, Topografie; `processes.md`, `effects.md`,
  `objects.md`), L1-System-Map §2.1/§15.

### 2026-11-27 - Issue #103: Versionstoleranter `messageId` im Envelope-Listing

#### Changed

- **Additiv, fail-closed:** `op_list_envelopes` liest das von Upstream-master als
  camelCase `messageId` serialisierte `Envelope.message_id` und toleriert die
  Snake-Case-Variante `message_id`. Nur ein brauchbarer, wohlgeformter Wert
  ergänzt je Eintrag genau ein normalisiertes `message_id` in einer flachen
  Kopie; ein vorhandenes `message_id` wird kanonisiert, alle anderen Schlüssel,
  Werte und ihre Reihenfolge bleiben unverändert. Fehlend, `null`, leer,
  ungültig, nicht-string oder widersprüchlich (abweichende Doppelschreibweise,
  doppelte Envelope-ID mit Konflikt oder einer unbrauchbaren Occurrence) erzeugt
  kein Feld; Nicht-Listen-Wurzeln und
  Nicht-Dict-Einträge gehen unverändert durch. Ohne brauchbaren Wert bleibt der
  bestehende `envelope thread`-/`message read`-Identitätspfad fail-closed.
- **Prädikat-Owner:** `is_well_formed_message_id` liegt jetzt in
  `core.common`; `core.known_skip` re-importiert es unverändert (kein Fork,
  keine Zyklus-Abhängigkeit). Der lokale Himalaya 1.2.0 emittiert das Feld
  weiterhin nicht; keine neue Versionsabhängigkeit, keine Änderung an
  `get_envelopes_list`, `get_oldest_envelopes`, `_scan_unprocessed_emails`,
  Skip-Entscheidungen, `core/himalaya.py`, `core/modes/*` oder den
  E2/P1/P2/P3/P5-Defaults.

#### Tests/Doku

- Neues Modul `skills/mail-desk/tests/test_himalaya_message_id_envelope.py`
  (16 Fälle, hermetisch) grün, inklusive der fail-closed-Regel für eine doppelte
  Envelope-ID mit einer unbrauchbaren Occurrence (beide Listenreihenfolgen);
  mail-desk-Gesamtsuite grün (2881 Tests, 9 Skips, 346 s).
- **Dokumentierte Test-Korrektur (test-correction, kein Produktdefekt):** Der
  vorbestehende, uhrzeitabhängige Fall
  `test_sent_handoff.MultiDateAndOverflowTests.test_empty_explicit_day_rewinds_the_barrier_so_later_mail_is_seen`
  fror seinen ersten `sync_sent_items_by_dates_report([...])`-Aufruf nicht ein
  und schlug deshalb am realen Datum fehl; genau dieser Aufruf ist jetzt über das
  vorhandene `_frozen_datetime`-Muster auf den angefragten Tag fixiert. Keine
  Produktionsänderung in `core/sent_indexer.py`, keine Assertion abgeschwächt.
- Synchronisiert: [`references/backends/himalaya.md`](skills/mail-desk/references/backends/himalaya.md),
  [`references/cli-operations.md`](skills/mail-desk/references/cli-operations.md),
  L1-System-Map §2.1, L2-System-Map §44 und `objects.md` §6.

### 2026-11-25 - Issue #103: P2-Full-Text-Reuse aus dem eigenen Export (E1 Default, E2 gegated)

#### Changed

- **E1 (Default, gateunabhängig):** `core/modes/draft.py` installiert für jeden
  frischen Scan (`source_context is not None`) einen inneren Bind-Wrapper um den
  Full-Reader. Bei `full_body=True` hängt er den bestehenden `raw_eml_sink` an,
  sammelt die Exportbytes und bindet sie nach dem Aufruf über
  `ScanSourceContext.bind(...)` — nur bei nichtleerer `message_id` und nur, wenn
  `lookup(...)` für dieselbe Identität noch nichts hält (kein Doppel-Bind, keine
  Poisoning-Kaskade). Sink-/Bind-Fehler ändern das Leseergebnis nie, Preview-
  Aufrufe bleiben unberührt. Wirkung: der aktive `source_lookup` der Evaluation
  findet die Bytes des eigenen Full-Read-Exports, `evaluation_raw` entfällt
  (projiziert aus der A-Diagnose: −3 Starts, Default bleibt 33; keine erneute
  Live-Messung).
- **E2 (nur Gate `allow_scan_source_full_text=True`):**
  `get_single_email_details` erhält keyword-only
  `allow_full_body_from_export: bool = False` (bool-validiert). Nach
  erfolgreichem Inventar-Export und vor dem CLI-Read liefert derselbe Export den
  `full_body`-Datensatz genau dann, wenn `eml_full_text_parity(eml_data)` gilt
  **und** die EML-eigene Message-ID (`eml_own_message_id`) exakt der
  normalisierten `fallback_envelope["message_id"]` entspricht; sonst bleibt der
  unveränderte CLI-Read (fehlende/abweichende ID, Paritäts-Ablehnung, fehlende
  Inventur, Ausnahme). Der Gate-Wrapper setzt das Flag nur für `full_body=True`
  und nur, wenn für dieses Item keine gehaltene Scan-Quelle vorliegt; eine
  abgelehnte gehaltene Quelle (Parität, Injection-Barrier, Ableitung) hält den
  Export-Reuse aus, weil ihre Bytes identisch wären.
- **Gemeinsame Ableitung:** Die `raw_eml`-Feldableitung liegt jetzt in
  `_details_from_raw_eml` und wird unverändert vom bestehenden `raw_eml`-Zweig
  und von E2 genutzt (`read_level: "full_body"`); keine duplizierte Logik, kein
  neuer Prozessstart.
- **Unverändert:** `allow_eml_details` (P1) bleibt aktiv (Default `True`) und der
  P1-Zweig (`not full_body`) unberührt; `allow_scan_source_full_text` bleibt
  Default `False`; `scan_profile` bleibt `balanced`; P5-Pacing 0/2.0. Keine
  neuen Persistenz-, Log- oder Manifestfelder, keine Mailinhalte/-IDs in
  Artefakten. Die Live-Referenz läuft separat in boku-user.
- **Tests/Doku:** `skills/mail-desk/tests/test_issue103_p2_source_reuse.py`
  (49 Fälle: E1-Default-Reuse, E2-Paritätsfall feldgleich zum CLI-Read,
  Paritäts-Ablehnung, fehlende/abweichende ID, kein Doppel-Bind, unveränderte
  P2-Sequenz); P1 168, P3 13 und die P5-Suite unverändert grün.
  `references/backends/himalaya.md`, `references/batch-runner.md`,
  L1/L2-System-Map, `objects.md`.

### 2026-11-25 - Issue #103: P1 aktiv (Draft-Default `True`)

#### Changed

- **Draft-Default aktiviert:** `core/modes/draft.py` liest
  `allow_eml_details` mit Default `True` (Owner-Freigabe 2026-11-25); die
  Boolean-Validierung bleibt unverändert. Ein qualifizierter
  Einzelanhang-Klassentreffer ersetzt den Preview-Read (1 `scan_inventory`,
  `scan_preview` 0) und spart damit genau einen vermeidbaren Read je Treffer.
  Ein explizites `allow_eml_details=false` bleibt der vollständige Opt-out
  (Export + Read) und ist feldgleich zum bisherigen Ergebnis. Diese Aktivierung
  ersetzt die früheren „P1 inaktiv“-Aussagen der Vorrunden.
- **Unverändert:** Klassengrenze (geschlossene Einzelanhang-Klasse),
  Ausschlüsse/Fallbacks (Mehrfachanhang, Inline-Bild,
  `application/octet-stream`, MIME-defekt, unbelegbare Konfiguration),
  `has_attachment=false` (1 Read, 0 Exporte), P2/P3/P5 und die
  Helper-/Batch-Runner-Defaults `False` (`get_single_email_details`,
  `get_unprocessed_emails`, `_scan_unprocessed_emails`). Keine EML-Bytes in
  Manifest, `batch-inspected.json`, Progress, Index, Journal, Evidence oder
  Logs.
- **A/B-Gate:** Die Live-A/B-Messung läuft separat in boku-user (Owner-Freigabe
  2026-11-25); sie ist nicht Teil dieser Code-Lane.
- **Tests/Doku:** Hermetische Basis 166 Paritätstests plus die neuen
  Default-Tests (168 in der fokussierten Datei: Default `True`, Parität zu
  explizitem `True`, Opt-out `False`, API-Defaults `False`); eine live
  beobachtete Einzel-ID-`References` liegt nicht vor.
  `references/backends/himalaya.md`, `references/batch-runner.md`,
  L1/L2-System-Map, `objects.md`.

### 2026-11-25 - Issue #103: P1 Single-ID-References

#### Changed

- **`_canonical_references_header`:** genau eine ID in spitzen Klammern bleibt
  unverändert (belegte 43-Zeichen-CLI-Form, 43 = 43); mehrere
  Whitespace-getrennte IDs liefern weiterhin die Liste ohne alle `<`/`>`, eine
  einzelne ID ohne Klammern bleibt unverändert. Guards unverändert: Komma,
  angrenzende `><`, unbalancierte/nested Klammern, leere Eingabe (`""`) und
  nicht dekodierbare RFC-2047-Wörter liefern weiterhin `None` bzw. `""`;
  `In-Reply-To` bleibt unberührt und behält seine Klammern.
- **Unverändert:** `allow_eml_details` bleibt Default `False`; P1 bleibt
  inaktiv und produktionswirksam 0 bis zur Owner-Aktivierung. Keine
  Live-Mailbox aus der Code-Lane, keine Aktivierung, kein Merge.
- **Tests/Doku:** `skills/mail-desk/tests/test_issue103_p1_eml_parity.py`
  (166 Fälle: Einzel-ID 43 = 43, RFC-2047-Einzel-ID mit Klammern, Mehr-ID ohne
  Klammern, `In-Reply-To` unverändert, Guards unverändert); volle
  Mail-Desk-Suite 2857 Tests / 9 übersprungen mit dem einen vorbestehenden,
  diff-fremden
  `test_sent_handoff.MultiDateAndOverflowTests.test_empty_explicit_day_rewinds_the_barrier_so_later_mail_is_seen`-Fehlschlag;
  `references/backends/himalaya.md`, `references/batch-runner.md`,
  L1/L2-System-Map.

### 2026-11-25 - Issue #103: P1-Paritätsrunde (reale Feldparität)

#### Changed

- **CLI-stdout-Preview (Modell):** `_details_from_eml` bildet die
  Terminator-Schlusszeile nach — ein Body, der mit `"\n"` endet, erhält vor
  `splitlines()`/Preview-Auswahl die leere Schlusszeile; ohne Umbruch nicht.
  Die Terminatorzeile ist aus M09 (+1 Zeichen) modelliert; ohne/mehrfache
  Schlussumbrüche sind modelliert, nicht live-belegt (Restgrenze dokumentiert).
- **Adressform:** `_canonical_address_header` rendert jede Adresse einzeln —
  `Name <addr>` mit Anzeigename, sonst das nackte `addr` ohne `<>`.
  Gruppe (`:`/`;`) und Kommentar (`(`/`)`) außerhalb von Quotes, leere
  Listenelemente, still verworfene Einträge, `casefold`-Duplikate, ein zitierter
  Local Part (`"a,b"@x.test`) und ein Komma im Angle-Block (`Name <a@x,b@y>`)
  → `None`; `"Doe, John" <…>` und quoted Sonderzeichen bleiben zulässig.
- **References:** Guard gegen angrenzende `><`-Klammern, unbalancierte Klammern
  und Kommas → `None`; fünf Whitespace-getrennte IDs ohne Klammern; 
  `In-Reply-To` behält seine Klammern.
- **Date-Guard:** nur die verankerte Referenzform
  `Thu, 01 Jan 2026 00:00:00 +0000` (geschlossene Wochentags-/Monatsliste,
  zweistelliger Tag, `HH:MM:SS`, numerische `[+-]HHMM`-Zone, Wochentag
  konsistent zum Datum); `Foo,`, einstelliger Tag, `GMT`, falscher Wochentag
  oder ungültiges Datum → `None`.
- **Geschlossene Einzelanhang-Klasse:** Genau ein Inventar-Anhang wird nur
  übernommen, wenn der rohe MIME-Teil über `part_locator` auflösbar ist, eine
  echte `Content-Disposition: attachment` und einen expliziten, nicht
  `image/*`/`application/octet-stream` `Content-Type` trägt, `is_inline` false
  ist, `filename == original_filename` ohne Pfadanteil gilt und das
  CLI-Download-Verzeichnis aus `downloads-dir` belegbar ist. Die Zeile
  `<#part type={mime} filename="{dir}\{name}"><#/part>` wird nach den
  Body-Zeilen und vor der Prozess-Terminator-Zeile eingefügt und erst danach
  auf `preview_lines` gekürzt. Ausgeschlossen bleiben Mehrfachanhänge,
  Inline-Bilder, `application/octet-stream`, fehlende/abweichende Namen und
  unbelegbare Konfiguration (`None`, unveränderter CLI-Read). P1 bleibt
  Default `False` und inaktiv; Produktionswirkung bleibt 0 bis zur separaten
  Owner-Aktivierung.
- **Unverändert:** `allow_eml_details` bleibt Default `False` und inaktiv; der
  P1-Hook, das Inventar-Passthrough, `has_attachment=false`, P2-Volltext, P3
  `balanced`, P5 0/2.0 und die Evaluation-Reuse sind unberührt; keine EML in
  Rückgabe-Dicts/Artefakten.
- **Tests/Doku:** `skills/mail-desk/tests/test_issue103_p1_eml_parity.py`
  (164 Fälle: zusätzlich PDF/DOCX-Anhangszeile mit parametrisiertem
  Download-Verzeichnis, Terminator-/`preview_lines`-29/30/31-Ordnung,
  Ausschlüsse, `resolve_himalaya_downloads_dir` und Default-False-Parität;
  weiterhin Truncation, `preview_lines` 0/3, mehrfache Schlussumbrüche,
  Adress-/References-/Date-Negatives inkl. `casefold`-Duplikat, zitiertem
  Local Part und Komma im Angle-Block, hartkodiertes CLI-Literal),
  `references/backends/himalaya.md`, `references/batch-runner.md`,
  L1/L2-System-Map, `objects.md`.

### 2026-11-24 - Issue #103: P1-Vertragserweiterung für reale Mailklassen

#### Changed

- **`_details_from_eml` (P1) deckt reale Mail ab:** RFC-5322-Unfolding mit genau
  einem Leerzeichen (rohe 8-bit-Header → `None`; gemischte Zeilenenden → `None`;
  früherer Header-Separator), RFC 2047 nur für Subject/From/To/Cc/References
  (Date/In-Reply-To nur Unfold+Strip), kanonische Adressdarstellung wie die CLI
  (Quotes entfernt, Whitespace kollabiert), genau ein eindeutiger
  `text/plain`-Teil in single-part/`multipart/alternative`/`mixed`/`related`
  (ein Teil mit `name=`/`filename=` oder Disposition außer absent/`inline` ist
  nie Body), strikte Charset-Dekodierung aus der geschlossenen Liste
  `us-ascii`/`ascii`/`utf-8`/`iso-8859-1`/`latin-1`/`windows-1252`/`cp1252`/
  `iso-8859-15` und eine auf `preview_lines` (Default 30) truncatete Vorschau.
  Alles Mehrdeutige (Duplikate, kaputte Encoded-Words, unbekannte Charsets,
  HTML-only, mehrere Textkandidaten, Anhang-only, defekte Message-ID,
  Bare-CR/NUL) bleibt `None` mit dem bestehenden CLI-Read ohne Re-Export.
- **Unverändert:** `allow_eml_details` bleibt Default `False` und inaktiv; der
  P1-Hook (nur `inspect_attachments`-Zweig, nach erfolgreichem Export, nur
  `not full_body`) und das Inventar-Passthrough bleiben; `has_attachment=false`
  bleibt strukturell unerreichbar; P2-Volltext, P3 `balanced`, P5 0/2.0 und die
  Evaluation-Reuse sind unberührt. Keine EML in Rückgabe-Dicts/Artefakten.
- **Referenzstatus:** die reale boku-user-Referenz fand auf der alten strikten
  Klasse 0/7 Treffer (7/7 gefaltet, 7/7 RFC 2047, 7/7 `multipart/*`, 7/7 Body
  > 30 Zeilen; 5/7 `has_attachment=false`). Die Erweiterung ist eine bewusste
  Vertragserweiterung, modelliert und **nicht** live-belegt; offen bleibt die
  beobachtete `References`-Abweichung (`+6`, 2/7), die diese Klasse noch nicht
  vollständig erklärt. Die Aktivierung bleibt an eine erneute reale Referenz
  oder eine Owner-Freigabe gebunden.
- **Tests/Doku:** `skills/mail-desk/tests/test_issue103_p1_eml_parity.py`
  (86 Fälle; Folding/RFC 2047/multipart/Preview > 30 sind jetzt goldene Paare),
  `references/backends/himalaya.md`, `references/batch-runner.md`,
  L1/L2-System-Map, `objects.md` §6.

### 2026-11-23 - Issue #103: Pacing und transienter Backoff (P5)

#### Added

- **`transport_pacing_ms` (Default `0`) und
  `transport_transient_backoff_s` (Default `2.0`)** in `inspect`/`draft`/
  `pipeline`, validiert vor jedem Mailboxzugriff; CLI-Flags
  `--transport-pacing-ms`/`--transport-transient-backoff-s` (nur mit
  `--inspect`/`--draft`/`--pipeline`). Pilotwerte 250/5.0; keine automatische
  Aktivierung. `pacing_ms` ist auf 1 Stunde
  (`MAX_TRANSPORT_PACING_MS = 3_600_000` ms) begrenzt; der Betreiber wählt den
  Wert darunter und verantwortet die Wartezeit. `transient_backoff_s` muss
  endlich positiv sein (`nan`/`inf`/`-inf` und Integers jenseits des
  Float-Bereichs werden abgelehnt).
- **Zentrale Pacing-Naht:** `TransportStats.start_process(..., pace=True)`
  wartet die Restzeit bis zum Mindestabstand zwischen zwei realen,
  nicht-Payload Starts der aktiven Batch-Session (`thread`/`list`/`read`/
  `export` in `inspect`/`draft`/`pipeline`), **Start-zu-Start**, unter dem
  Spawn-Lock, prüft Block/Budget danach erneut und aktualisiert die Referenz
  erst nach erfolgreichem Start. `pace=False` für APPEND/Payload und den
  Diagnose-Spawn (kein Warten, keine Referenz); Map-Skips starten keinen
  Prozess und warten nicht. `clock`/`sleep` sind optional injizierbar; ohne
  Injektion werden `time.monotonic`/`time.sleep` zur Aufrufzeit aufgelöst
  (Patches bleiben wirksam).
- **Retry-Backoff:** der erste transiente Retry wartet
  `transient_backoff_s × (attempt + 1)` über den Session-Sleep (Default 2.0
  byte-/zeitgleich); ohne Session bleibt `time.sleep`/2.0. Keine neuen Retries,
  kein Timeout-/Auth-Retry, APPEND genau einmal, #112 (2/5) unverändert.
  `transient_backoff_s` muss endlich positiv sein (`nan`/`inf`/`-inf` und
  Integers jenseits des Float-Bereichs werden an allen Validierungsstellen
  abgelehnt).
- **Metriken:** Snapshot additiv `pacing_ms`, `transient_backoff_s`,
  `pacing_waits`, `pacing_wait_ms_total` (nur Zahlen). Der Standalone-Client
  bleibt ohne Session bei den Defaults.
- **Tests/Doku:** `skills/mail-desk/tests/test_issue103_p5_pacing.py`
  (22 Fälle), `references/batch-runner.md`, `references/backends/himalaya.md`,
  L1/L2-System-Map, `objects.md` §6.

### 2026-11-23 - Issue #103: Preview-first für bekannte Lücken (P3)

#### Added

- **Draft-Profil `scan_profile`:** `balanced` (Default) | `known_heavy`,
  validiert vor jedem Mailboxzugriff (unbekannt → `ValueError`); nur
  `known_heavy` **mit** `skip_known` nutzt Preview-first, eine automatische
  Profilwahl gibt es nicht. `inspect`/`pipeline` bleiben `balanced`.
- **Preview-first:** Nach einem Map-Miss genau **eine** Preview
  (`message read --preview`, `preview_only=True`) ohne Export; Message-ID aus
  dem abgeschlossenen Headerblock, bestehender ID-Fallback bleibt. Index-Treffer
  → `known_count`/`skipped_known` inkrementieren und Skip ohne Export/Read.
  Unbekannt: Vorschau behalten; `has_attachment is False` ohne Export, sonst
  genau **ein** Inventar-Export (`complete_scan_inventory`), der die
  kanonische Inventur in die Vorschau merged — kein zweiter Read; Export-Fehler
  → `attachment_inventory_unavailable` wie heute.
- **Identitätsdrift:** EML-eigene Message-ID ≠ Preview-ID → keine Vermischung,
  kein Sink, regulärer Export+Read für dieses Item.
- **P1/P2 unverändert:** P1 bleibt inaktiv (`allow_eml_details=False`), der
  P2-Full-Text bleibt hinter `allow_scan_source_full_text=False`; die
  Evaluation-Reuse bleibt aktiv und erhält den Export über den bestehenden Sink
  (Bind mit der Preview-ID, P2-Budget-/Identitätsprüfung).
- **Default `balanced`:** exakt die heutige Sequenz (genau ein
  `get_single_email_details` pro Item, kein `preview_only`).
- **Netto-Effekt gegen `balanced`:** bekannte Lücke mit
  `has_attachment is not False` −1 Start; `has_attachment is False` ±0;
  unbekannt mit Inventar ±0 ohne zweiten Read; Drift-Worst-Case 4 statt 2
  Starts. Kein „+1“ gegen `balanced` (ein +1 gilt nur gegen einen
  Export-only-/P1-Pfad, der inaktiv ist). Leere Preview-ID: bei
  `has_attachment is False` bleibt die Preview das Ergebnis (1 Start, ±0);
  sonst direkt regulärer Export + Read (3 Starts, keine Export-Probe).
- **Tests/Doku:** `skills/mail-desk/tests/test_issue103_p3_preview_first.py`
  (13 Fälle), `references/batch-runner.md` (Profil, Ablauf, Netto-Effekt,
  `source_context`/`scan_profile`-Keyword), `references/backends/himalaya.md`,
  L1/L2-System-Map, `objects.md` §6.

### 2026-11-23 - Issue #103: Quellen-Reuse im frischen Draft-Scan (P2)

#### Added

- **Privater Scan-Kontext (`core/scan_source_reuse.py`):** `ScanSourceContext`
  hält die im Scan ohnehin exportierten EML-Bytes für genau einen frischen
  Draft-Scan und seine unmittelbare Verarbeitung — in-memory, nicht
  serialisierbar, ohne Persistenz, Datei oder globalen Zustand. Identität:
  interner Scan-ID, effektiver Account inkl. Default-Fall, exakter Ordner,
  Envelope-ID und eigene normalisierte Message-ID; `bind` prüft zusätzlich die
  **EML-eigene** Message-ID (fehlend, doppelt, unparsebar oder abweichend →
  kein Bind). Grenzen: `MAX_RAW_EML_BYTES` (10 MiB) je EML,
  `target_count × MAX_RAW_EML_BYTES` gesamt, höchstens `target_count` Quellen;
  Überschreitung verwirft die Quelle (keine Truncation). `finally` löscht Bytes
  und Metadaten; bekannt/geskippt/quarantänisiert wird sofort verworfen;
  `count < 1` erzeugt keinen Kontext.
- **Capture-Seam:** `get_single_email_details(..., raw_eml_sink=None)` ruft den
  Sink nach erfolgreichem Export im `inspect_attachments`-Zweig; Sink-Fehler
  erreichen den Read nie, der Default `None` bleibt byte-identisch. Der
  Scan-Export bleibt unbeschränkt — die Inventur eines übergroßen Items bleibt
  `available`/`none`, nur der Kontext verwirft die Quelle.
- **Full-Text-Paritätsklasse (`himalaya.eml_full_text_parity`, modelliert, nicht
  live-belegt):** geschlossene Strukturprüfung (non-multipart `text/plain`,
  `us-ascii`/`ascii`/`utf-8`, 7bit/8bit, keine Faltung/RFC-2047, genau eine
  Message-ID, nichtleerer Body). **Full-Text-Reuse** ist ein eigenes
  Draft-Opt-in `allow_scan_source_full_text` (Default `False`, validiert vor
  jedem Mailboxzugriff, P1-analog) und leitet Details nur bei `True` über den
  injizierten Reader (`raw_eml`-Zweig, `read_level: "full_body"`) ab — nur in
  dieser modellierten Klasse und bei sauberer, unverkürzter
  Injection-Barrier-Bewertung; sonst regulärer Full-Read, Transport-Blocks
  werden re-raised, kein neuer Quarantäne-/Review-Pfad, kein P1-Aufruf.
  Aktivierung erst nach realer anonymisierter CLI-Referenz oder ausdrücklicher
  Owner-Freigabe.
- **Evaluation-Reuse:** `install_draft_attachment_evaluations(...,
  source_lookup=...)` bleibt unabhängig aktiv und konsultiert den Kontext erst
  nach feststehender Identität; alle bestehenden
  MIME-/Policy-/Lease-/Hash-/Handoff-Prüfungen laufen unverändert auf denselben
  Bytes. `inspect` und andere Aufrufer bleiben ohne Lookup.
- **P1 bleibt inaktiv:** `allow_eml_details=False`; P2 setzt das Flag nicht und
  ruft `_details_from_eml` nicht auf. Keine EML in Manifest,
  `batch-inspected.json`, Progress, Index, Journal, Evidence oder Logs.
- **Tests/Doku:** `skills/mail-desk/tests/test_issue103_p2_source_reuse.py`
  (43 Fälle, u. a. Produktions-Seam mit echter MIME-Validierung und
  Gate-Default-off) sowie `references/batch-runner.md` (inkl.
  `source_context`-Keyword für injizierte `get_unprocessed_emails`),
  `references/backends/himalaya.md`, L1/L2-System-Map und `objects.md` §6.

### 2026-11-14 - Issue #88: Deklarierte Inventarwerkzeuge (F21)

#### Added

- **`inventory-legacy` (read-only):** `mail_desk_sent_ledger.py inventory-legacy` fasst das
  strikte Legacy-Inventar über `read_legacy_inventory` zusammen (exakt `INVENTORY_FIELDS`:
  Pflicht `schema_version`, `message_id`, `status` ∈ {`synthesized`, `no_evidence`},
  `recorded_at`; optional `vorgang_ref`, `evid_id`, `reason_code`, `thread_key`). Der feste
  Report (`kind: mail-desk.sent-ledger.legacy-inventory-report`, `view_version: 1`,
  `read_only: true`) liefert `record_count`, `status_counts`, `conflicts` (problematische
  Datensätze, doppelte Message-IDs, geteilte EVID-IDs), das deklarierte `schema` und
  `records[]` mit nur `item_ref`/`thread_ref` (gekürzte SHA-256-Referenzen), `status` und
  `problem`. Keine Lease, kein Write, keine rohe Message-ID/Vorgang/EVID/Thread-Wert.
- **`inventory-promotion` (read-only):** validiert die durable Promotion-Evidence (JSON-Array
  oder `{"promotions": [...]}`) gegen das feste Schema `message_id`/`vorgang_ref`/`evid_id`
  plus optionale, strikt typgeprüfte Thread-Metadaten (`in_reply_to`, `references`,
  `thread_key`). Der feste Report (`kind: mail-desk.sent-ledger.promotion-evidence-inventory`,
  `view_version: 1`, `read_only: true`) liefert `entry_count`, `conflict_free`,
  `classification_counts` (`unique`/`duplicate_message_id`/`shared_evid`), `issue_counts` je
  Issue-Typ, `conflicts`, `thread_metadata`, das deklarierte `schema` und `records[]` mit
  gekürzten `item_ref`/`vorgang_ref`/`evid_ref`/`thread_ref`. `conflict_free` ist `false` bei
  doppelten Message-IDs oder geteilten EVID-IDs; `next` verlangt
  dann zuerst deren Auflösung. `classification` folgt der Rangfolge `duplicate_message_id` vor
  `shared_evid`. Ein Schemaverstoß ist fail-closed `promotion_inventory_invalid` (Exit 2);
  Duplikate und geteilte EVID-IDs bleiben Zähler.
- **API:** `core.sent_ledger.read_promotion_evidence` (gemeinsamer read-only Leser für
  `crash-check`/`recover-promotion`/`inventory-promotion`), `build_legacy_inventory_report`,
  `build_promotion_inventory_report`; `__all__` exportiert die neuen Helfer und
  `INVENTORY_REPORT_VERSION`/`LEGACY_INVENTORY_REPORT_KIND`/`PROMOTION_INVENTORY_REPORT_KIND`.
- **Tests:** `skills/mail-desk/tests/test_sent_ledger_inventory_tools.py` fährt beide
  Inventarwerkzeuge laufend (gültig/Duplikat/geteilt, fehlende Pflichtfelder, Exit 2,
  keine Roh-IDs, Read-only-Hashes, Zielbindung, Lease-Freiheit).
- **Doku:** L1/L2-System-Map (§17/§46), `objects.md` §10.3–10.4, `cli-operations.md`,
  `log-schema.md` und `sent-ledger-migration.md` §6.6/§7 beschreiben die Inventarwerkzeuge,
  ihre festen Schemata und dass das Inventar bei Pflichtfeldern und Typen jeden Eintrag
  strenger als `crash-check` prüft
  (identische Thread-Metadaten-Typprüfung). Die L2-Map §46.1 dokumentiert zusätzlich den
  Consumer-Register-Write-Contract (Hash vor/nach dem Write, genau ein Re-Read oder
  fail-loud, keine blinde Überschreibung, keine Multi-File-Atomarität).

#### Notes

- Beide Werkzeuge sind rein lesend (keine Lease, keine Writes), binden das Ziel an
  `<workspace>/data/mail-desk` und geben nur Zähler, Status-/Klassifikationsverteilung,
  Schemafelder und gekürzte SHA-256-Referenzen aus. Gekürzte Hash-Refs sind **keine**
  Anonymisierung und keine Unumkehrbarkeits-Zusage; sie sind personenbezogen zu behandeln.
  Der Consumer-Register-Write-Contract ist in der L2-Map §46.1 dokumentiert; er bleibt
  SOP/Consumer-Aufgabe und ist nicht Teil des Bundle-Codes.
- Keine Verhaltensänderung an `plan`/`apply`/`recover-promotion`/`pending`/`record`/`consume`/
  `crash-check`; der gemeinsame Evidence-Leser behält Reason-Codes und Meldungen.

### 2026-11-13 - Issue #88: Pending-/Ledger-Konsum-Adapter

#### Added

- **`pending` (read-only):** `mail_desk_sent_ledger.py pending` liefert die offene
  Ledger-/Handoff-Sicht als stabile JSON-Envelope (`kind: mail-desk.sent-ledger.pending-view`,
  `view_version: 1`) mit `handoff_state` (`none`/`pending`, nie `written`),
  `handoff_present`/`handoff_item_count` (fehlende vs. leere Datei), `pending_count`,
  `consumed_ignored`, `consumed_outcomes`/`consumed_sources` (inkl. `no_evidence` und
  `legacy_import`), `counts` und Ledger-Histogramm. `handoff_item_count > 0` bei
  `pending_count == 0` sind ausschließlich konsumierte Reste und blockieren den Sync nicht;
  eine fehlende Datei bleibt kein Leerbeweis. `items[]` enthält nur gekürzte
  SHA-256-Referenzen (`item_ref`, `thread_ref`, `waits_for`; **keine** Anonymisierung, keine
  Unumkehrbarkeits-Zusage), `headers_complete`,
  `truncated_fields` (Feldnamen), `anchored` und `anchor`; keine Betreffzeile, Adresse, Datum,
  Envelope-ID oder rohe/normalisierte Message-ID. `--account` prüft jedes offene Item gegen die
  Workspace-Bindung (`mailbox_mismatch` stoppt die ganze Runde, gehashte `mismatch_refs`).
  Keine Lease nötig; kaputtes JSON, Schema- und Aliasfehler enden fail-closed ohne Write. Der
  Körperleseweg bleibt ein ausdrücklich offener Gate (kein freigegebener `read`-Aufruf).
- **`record` (append = Konsum):** genau ein Selektor (`--item-ref` aus der Pending-Sicht oder
  `--message-id`); Lease **und** kanonische `<workspace>/data/mail-desk`-Bindung werden vor dem
  ersten Append verifiziert (`record_outcome` hat selbst keinen Guard). `synthesized` verlangt eine
  exakte `vorgang_ref`, verbietet `reason_code`, erlaubt optional `evid_id` und prüft fremde
  EVID-Bindungen sowie die frische Ankerreferenz gegen **alle** Ledger-Zeilen (`anchor_conflict`,
  `anchor_ambiguous`, `reference_anchor_unresolved`, `handoff_metadata_incomplete`); der Anker-Gate
  läuft nur für `synthesized`. `no_evidence` verlangt einen schema-gültigen Begründungscode und
  verbietet jeden Anker, hat aber keinen Anker-Gate. Offene
  Vorfahren blockieren (`ancestor_pending`); passende dauerhafte Identität ist ein No-op
  (`already_consumed`), abweichende `ledger_conflict`. Das Handoff bleibt byte-gleich.
  `norm_message_id` erscheint nur bei expliziter `--message-id`-Auswahl; `--account` ist optional
  (ohne ihn kein Account-Gate, Consumer-Pflicht).
- **`consume` (Batch-Konsum bereits ausgewerteter Items):** liest ein consumer-eigenes
  Evaluationsdokument (`schema_version: 1`, `kind: mail-desk.sent-evaluation`, `items[]`) und
  appendet in **einer** lease-gebundenen Runde nur `synthesized` (exakte `vorgang_ref`, optionale
  `evid_id`) und `no_evidence` (schema-gültiger `reason_code`). `not_evaluated` und Items ohne
  Eintrag bleiben offen und werden nur als gehashte `item_ref` gemeldet; es wird kein Outcome
  erfunden. Selektoren sind `item_ref` aus `pending` oder die rohe `message_id`. Das gesamte
  Dokument wird **vor** dem ersten Append validiert; doppelte Ziele (`evaluation_duplicate`), eine
  widersprüchliche dauerhafte Identität (`ledger_conflict`) und eine mehrfach gebundene EVID-ID
  (`evid_shared_conflict`) stoppen ohne Write. Jeder Append nutzt dieselben Gates wie `record`
  (Lease/Bindung, frischer Anker, offene Vorfahren, Account); ein Item mit offenem Vorfahren wird
  `deferred`/`ancestor_pending` und nach dem Vorfahren in derselben Runde erneut versucht. Ein
  fachlicher Item-Konflikt endet als `consume_blocked` (Exit 2), bereits geschriebene Zeilen bleiben
  dauerhaft, ein zweiter Lauf ist idempotent. `--dry-run` nimmt keine Lease, schreibt nichts und
  meldet `would_consume`/`projected_pending_after`. Der Envelope trägt
  `pending_before`/`pending_after`, `consumed`/`appended`, `already_consumed`, `not_evaluated`,
  `deferred`, `blocked`, `evaluation_entries`, `unmatched_evaluations`, Ledger-/Handoff-Hashes und
  `handoff_unchanged`; rohe Message-IDs werden nicht ausgegeben. Der Consumer behält damit nur die
  inhaltliche Auswertung, keine eigene Ledger-Schreiblogik.
- **`crash-check` (read-only):** exakte Triade `message_id` + `vorgang_ref` + `EVID-ID`
  (normalisierte Message-ID, byte-/case-exakte Token, keine Substrings). `unique`/`absent` = Exit 0;
  `conflict` = Fehler-Envelope mit Exit 2 (doppelte/widersprüchliche Ledger-Zeilen, fremde EVID auch
  ohne Ziel-Datensatz, Thread-Anker-Konflikte, offener Vorfahre). Mit Handoff-/Evidence-Metadaten
  werden alle Anker geprüft (`promotion_anchor_conflict`, `promotion_anchor_ambiguous`,
  `promotion_anchor_unresolved`, `handoff_metadata_incomplete`, `promotion_metadata_conflict`);
  Evidence-Thread-Metadaten sind strikt typgeprüft (`references` nur Liste nichtleerer Strings,
  `in_reply_to`/`thread_key` nur Strings), sonst `promotion_metadata_invalid` statt
  `norm_id`-Coercion. Ein offenes Item mit offenem Vorfahren ist `ancestor_pending`;
  `safe_to_append` ist dann **nie** `true`. Optionales `--evidence-file` ergänzt `evidence_state`
  und `safe_to_append` (nur bei eindeutiger
  Evidence, fehlender Zeile und konsistentem Anker ohne offenen Vorfahren); der Aufruf schreibt nie
  und ersetzt `recover-promotion` nicht — beide nutzen dieselbe konservative Anker- und
  Vorfahrenprüfung.
- **`recover-promotion` (gehärtet):** liest das Handoff-Item und alle Anker-Kandidaten; abweichende
  Doppelzeilen, fremde Anker-Vorgänge, referenzlose Anker, unvollständige Header, ein noch offener
  Vorfahre (`ancestor_pending`), malformed Evidence-Thread-Metadaten (`promotion_metadata_invalid`)
  und widersprechende Handoff-/Evidence-Metadaten stoppen vor jedem Append.
- **`--json`:** für den dokumentierten Consumer-Aufruf akzeptiert (JSON bleibt der einzige
  Ausgabemodus); alle Befehle liefern die kanonische sechs-Schlüssel-Envelope.
- **API:** `core.sent_ledger.build_pending_view`, `record_pending_outcome`,
  `consume_evaluated_items`, `read_sent_evaluations`, `check_crash_triad`;
  `core.sent_handoff.pending_handoff_view` als reiner Anker-/Ordnungsschritt auf einem bereits
  geladenen Ledger (kein zweiter, potenziell inkonsistenter Read).
- **Doku:** L1/L2-System-Map (§17/§46), SKILL, Log-Schema, CLI-Operations,
  Batch-Runner-Vertrag und `sent-ledger-migration.md` beschreiben den Adapter; Tests:
  `skills/mail-desk/tests/test_sent_ledger_adapter.py` mit
  `skills/mail-desk/tests/sent_ledger_adapter_fixtures.py`.

#### Notes

- Kein Live-/Mailbox-Zugriff, kein Apply, kein Consumer-Write, keine neue Retention-/MIME-/
  Transportfunktion und keine zweite CLI. Der Körperleseweg bleibt ein offener Gate (kein
  freigegebener `read`-Aufruf). Offene Consumer-Entscheidungen (u. a. strengere
  No-Evidence-Politik, referenzloser Anker, Datenschutz-/Staging-Freigabe) bleiben offen; das
  Bundle erzwingt nur Schema und Sicherheitsvertrag.
- **Ehrlichkeit der Abnahme:** Die positiven Lease-Pfade (`record`, `consume`, `apply`,
  `recover-promotion`) und die Lease-Ablehnung sind in den Offline-Tests mit einem
  **gemockten** Verifier (`verify_workspace_lock`) geprüft; der echte `workspace-lock`-Guard
  und ein Live-/Apply-Lauf in `boku-user` sind **nicht** Teil dieser Abnahme und bleiben ein
  offener Gate. Die Zielbindung (fremder Workspace, Traversal) läuft dagegen ungemockt und
  fail-closed vor dem Verifier.

### 2026-11-13 — Issue #103: Transport-Guard-Item-Isolation, Telemetrie und Progress-Liveness

#### Fixed

- **Item-Timeout tötet nicht mehr den Lauf:** `message read`/`message export` für genau
  einen Envelope werden über Kommandoklasse + dezimale Envelope-ID als item-bezogen erkannt.
  Ein `himalaya_timeout` dieser Aufrufe ist ein Item-Fehler (begrenzt als
  `read_error_reason: "timeout"` sichtbar) und der Batch läuft weiter; der Draft-Pfad kann
  den Preview-Fail-safe ausführen (`read_escalation.fallback: "preview"`,
  `review_required: true`). Erst `ITEM_FAILURE_MAX_CONSECUTIVE = 5` Item-Timeouts ohne
  dazwischenliegenden erfolgreichen Befehl brechen mit
  `consecutive_item_failures_without_progress` ab.
- **F6 unverändert:** Netz-/Start-/Stdin-Fehler sowie Timeouts von
  `envelope list`/`envelope thread`/`folder list` behalten den Zwei-Fehler-Schwellwert
  `two_consecutive_transport_errors`; `mailbox_transport_blocked` bleibt der einzige
  strukturierte Abbruch und wird weiter durch Fallback-Pfade re-raised.
- **Kein `status: running` eines gekillten Laufs:** `runner-progress.json` trägt additiv
  `pid`/`heartbeat_at`. `core.progress.read_runner_progress` liefert eine read-only,
  liveness-geprüfte Sicht und meldet einen verwaisten `running`-Zustand als `aborted` mit
  `interrupted_at` und genullter ETA, ohne die Datei zu verändern;
  `settle_stale_runner_progress` (mutierend, im lease-gebundenen Lauf) oder der nächste
  Tracker schreibt den Zustand fest und bewahrt die Identität unter
  `interrupted_previous_run`. Reguläre Prozessenden beenden aktive Tracker über
  `abort_active_trackers`; Legacy-Zustände ohne `pid` bleiben unangetastet. Die Pid-Prüfung
  ist best-effort und konservativ (unbekannt = lebend); `heartbeat_at` ist informativ.
- **Stabiler Review-Vertrag:** `read_escalation.error.type` bleibt bei
  Full-Read-Timeouts `RuntimeError`; der Item-Grund steht additiv getrennt in
  `read_escalation.reason` (`timeout`/`read_failed`) und `fallback: "preview"`.

#### Added

- **Transport-Telemetrie:** `transport_stats.commands` bleibt im stabilen
  `starts`/`retries`/`errors`-Format; additiv liefert `command_telemetry` je Kommandoklasse
  `duration_ms_total`, die letzten 20 `durations_ms`, `last_duration_ms`, `last_exit_code`
  und `last_reason_code`. Bei einem Block nennt `block_trigger` (und im Envelope
  `transport_trigger`) den auslösenden Aufruf mit Klasse, Envelope-ID, Dauer, Exit und
  Reason; `transport_stats` ergänzt `consecutive_item_failures` und
  `duration_samples_per_command`.
- **Doku:** L1/L2-System-Map, Batch-Runner-, Himalaya-Backend- und Log-Schema-Referenz
  beschreiben Item-Isolation, Telemetrie, Fortschrittsbegriff und Progress-Liveness. Tests:
  `skills/mail-desk/tests/test_issue103_transport_item_isolation.py` (19 Fälle:
  Item-Timeouts für Read/Export, Nicht-Item-/Netz-/Start-/Listen-Negativa, gemischte
  Fehlerfolge, Fünf-Item-Schwelle, Preview-Fallback, Per-Class-Dauern/Exit,
  Block-Envelope-Trigger, Dead-/Live-Pid, Read-only-View, Tracker-Settlement).

#### Notes

- Kein Live-Lauf, keine Mailbox-Aktion, keine Consumer-Daten, keine Änderung an der
  Skip-Mechanik aus #105; `execute`/`verify`/`search`/`sync_sent` bleiben ohne
  Transport-Session und unverändert.

### 2026-11-11 - Issue #107: Sent-Ledger-Outcome, Legacy-Import und Crash-Idempotenz

#### Added

- **Ledger-Outcome (Schema 1, additiv):** `sent-synthesis-ledger.jsonl` trägt optional `outcome`
  (`synthesized`/`no_evidence`), `source` (`synthesis`/`legacy_import`), `reason_code` und `evid_id`.
  Altzeilen ohne `outcome`/`source` gelten unverändert als `synthesized`/`synthesis`; alte Reader lehnen
  neue Felder als `ledger_invalid` ab (fail-closed, Bundle-Pin vor erweitertem Write).
- **`no_evidence`:** `core.sent_handoff.record_no_evidence(data_dir, items, reason_code=...)` konsumiert mit
  Begründungscode, aber ohne Vorgang/EVID-/Thread-Anker. Kanonische Codes: `no_matching_vorgang`,
  `no_relevant_evidence`, `thread_unresolved`, `source_unavailable`, `headers_incomplete`,
  `conflicting_evidence`, `legacy_status_no_evidence`. `record_synthesized(..., evid_id=...)` schreibt die
  Synthese-Zeile mit optionalem EVID-Anker.
- **Konfliktschutz:** Leseindizes bleiben first-line-wins; neue Appends, Legacy-Import und Promotion-Recovery
  prüfen alle Zeilen einer Message-ID (`load_ledger()["all_by_message_id"]`) und stoppen bei abweichendem
  Outcome/Vorgang/EVID/Grund mit `ledger_conflict`; identische Dubletten sind ein idempotenter Skip.
  Ein wiederholter `record_synthesized`-Aufruf darf optionale `vorgang_ref`/`evid_id` weglassen (Wildcard
  gegen die dauerhafte Zeile); aus späteren Thread-Ankern **abgeleitete** Werte brechen alte No-ops nicht,
  explizit übergebene, abweichende Werte bleiben `ledger_conflict`.
- **Workspace-Bindung:** Mutierende Import-/Recovery-Pfade binden das aufgelöste Ziel vor der Lease und vor
  jedem Write an exakt `<workspace>/data/mail-desk`. Ein `--data-dir` in einem anderen Workspace, Traversal
  oder eine Symlink-/Junction-/Reparse-Komponente in `data`/`data/mail-desk` stoppt mit
  `workspace_binding_invalid`; eine Lease für Workspace A autorisiert nie Workspace B.
- **EVID-Eindeutigkeit:** Legacy-Dry-run blockiert `evid_shared_conflict`, wenn dieselbe `evid_id` innerhalb
  des Inventars oder gegen eine andere Message-ID im bestehenden Ledger verwendet wird.
- **Legacy-Import:** `core/sent_ledger.py` und `scripts/mail_desk_sent_ledger.py` mit striktem JSONL-Inventar,
  lesendem Dry-run (`build_legacy_import_plan`), deterministischem `plan_id` aus Target-Fingerprint
  (`target_workspace_id`, kein absoluter Pfad im Report), normalisiertem Inventar und aktuellen
  Ledger-/Handoff-Bytes sowie explizitem `apply_legacy_import(..., approval=plan_id)` unter verifizierter
  Workspace-Lease. Ein Token von Workspace A ist für identische Daten in B stale. Konflikte, fehlende Triade
  (`vorgang_ref` + `EVID-ID`) oder ein veralteter Token schreiben nichts; Teilimporte werden über einen
  frischen Dry-run idempotent fortgesetzt, nach vollständigem Import ist Apply ein sicherer No-op. Keine
  Report-Sonderdatei.
- **Crash-Recovery:** `core.sent_ledger.recover_promotion(...)` prüft das exakte Tripel `message_id` +
  `vorgang_ref` + `EVID-ID` inklusive Teil- und Mehrdeutigkeitskonflikten, doppelten Ledger-Zeilen und fremd
  gebundener EVID-ID. Konkurrierende Evidence mit derselben EVID-ID aber fehlender `message_id` stoppt
  `promotion_recovery_incomplete`; die globale EVID-Prüfung läuft vor dem `already_consumed`-No-op. Löst der
  Thread-Anker einen anderen nichtleeren Vorgang auf, stoppt `promotion_anchor_conflict` (kein `follow_up`
  auf einen fremden Vorgang). Genau ein Evidence-Treffer und höchstens eine passende Ledger-Zeile ⇒
  höchstens eine fehlende Zeile nachtragen; sonst stoppen. At-least-once bleibt, exactly-once bleibt
  außerhalb des Bundles.
- **Schutz:** Mutierende Import-/Recovery-Pfade verlangen eine invocation-eigene, verifizierte
  `workspace-lock`-Lease; statische Symlink-/Hardlink-Aliase und `.torn`-Verhalten bleiben fail-closed.
- **Doku:** L1/L2-System-Map, SKILL, Log-Schema, Batch-Runner und CLI-Operations beschreiben Outcome,
  Provenienz, Dry-run/Approval, Konfliktmatrix, Promotion-Tripel und Versionsskew; neuer Vertrag
  `skills/mail-desk/references/sent-ledger-migration.md`. Tests:
  `skills/mail-desk/tests/test_sent_ledger_{outcomes,legacy_import,recovery,cli}.py`.

#### Notes

- Kein Live-/Consumer-Zugriff, kein realer Backfill, keine Änderung an der externen SOP in boku-user, kein
  zweiter Index und keine neue Retention-/MIME-/Transportfunktion. Hermetische Fixtures only.

### 2026-11-11 — Issue #103: CLI-Batch-Skip über `envelope thread` + Transportzähler

#### Added

- **mail-desk Scan:** Ist `skip_known` aktiv, liest jeder Scan einmal
  `himalaya envelope thread -f <folder> -o json` und baut eine prozesslokale Map
  `Envelope-ID -> normalisierte Message-ID`. Ein bekannter Envelope wird ohne
  Einzel-Read übersprungen; neue und unbekannte Mails laufen unverändert über
  `get_single_email_details` (`core/known_skip.py`).
- **Fail-closed F1–F6:** Map nur aus genau einem erfolgreichen Prozess mit
  gültigem JSON-Array aus `[source, target, weight]`-Tripeln; dezimale
  `id != "0"` und genau eine wohlgeformte, normalisierte Message-ID; Bindung
  nur bei identischer `id` und identischem `subject`; Map-Treffer erzeugt nie
  `collected`; fehlende ID bleibt unbekannt (Einzel-Read); bereits der zweite
  aufeinanderfolgende Transportfehler bricht sofort strukturiert mit
  `mailbox_transport_blocked` ab (kein dritter Start, kein Verschlucken durch
  Fallback-Pfade). Wiederholte IDs bleiben nur bei ausschließlich gültigen,
  identischen Vorkommen erhalten.
- **Transportzähler:** `run_himalaya` zählt erfolgreich erzeugte Prozessstarts,
  Retries und Fehler je Kommandoklasse; das Ergebnis trägt `transport_stats`
  (nur Zähler). Budgetprüfung, Blockveröffentlichung und `Popen` laufen unter
  einem Spawn-Lock, damit parallele Worker weder den letzten Budgetplatz doppelt
  belegen noch nach veröffentlichtem Block starten. Optionales Start-Budget
  über `transport_start_budget`/`--transport-start-budget`; Default 10.000
  (2.500er-Fallbackfenster × bis zu zwei Prozesse je Envelope plus Reserve).
  Die Session gilt nur für `inspect`/`draft`/`pipeline`; `execute`, `verify`,
  `search` und `sync_sent` bleiben unverändert. Classifier-Full-Read,
  Sent-Sync-Aufrufe innerhalb von `inspect`/`draft` und Attachment-Raw-MIME
  reichen F6 durch; bei F6 entstehen keine Manifest- oder Inspect-Ausgabedateien.
- **Thread-Kontext:** Inspect-Threadpools kopieren den `contextvars`-Kontext pro
  Submission, damit Transportzähler und F6-Schutz auch in Worker-Threads gelten.
- **Drafts-Grenze:** Die F6-Durchreichung in `core/drafts.py` ist defensiv. Die
  Drafts-API läuft normalerweise außerhalb der Batch-Transport-Session und ist
  dort inert; innerhalb einer Session bleiben Ordnerliste,
  Eindeutigkeitsprüfung, APPEND-/Readback-Journal und Replace-Lookup/Delete
  fail-closed. Ein bereits erfolgter APPEND wird vor dem Block als
  `appended_unverified` journaliert. Tests:
  `skills/mail-desk/tests/test_draft_transport.py`.
- **Doku:** L1/L2-System-Map, Batch-Runner-Vertrag und Himalaya-Backend
  beschreiben Skip, Normalisierung, Zähler und Abbruch. Tests:
  `skills/mail-desk/tests/test_batch_runner_cli_batch_skip.py`,
  `skills/mail-desk/tests/test_batch_runner_mde2_hardening.py`.

#### Notes

- Kein eigener IMAP-Transport, kein `imaplib`, keine Credentials, kein
  `UIDVALIDITY`, kein Cache über den Scan hinaus; PR #101 und die
  MIME-/Anhangsstrecke bleiben unberührt. Keine Live-Läufe in Tests.

### MIME-Anhangsinventur: Fail-closed-Strukturprüfung

- Nichtleere RFC-822-Quellen werden vor der Inventur auf Defekte im gesamten
  MIME-Baum, mehrfache Singleton-Header und dekodierbare Nutzlasten geprüft.
  `message/rfc822`, unbekannte Transferkodierungen und defekte oder mehrdeutige
  Strukturen ergeben `MimeStructureError` statt einer Teilinventur. Die
  Draft-Reklassifikation setzt den konkreten Fehler elementlokal auf Review/INBOX.
  Leerinput bleibt unverändert.

### 2026-11-11 — Cloud-Atlas: DOC-/POSIX-Härtung (#102)

- **DOC-Konvertierung:** Short-Staging startet initial nur unter Windows ab
  `>= 240` Zeichen geplantem Quell- oder Derivatpfad. Meldet LibreOffice einen
  eindeutigen Pfadlängenfehler, folgt einmalig derselbe Short-Staging-Zweig —
  auch unterhalb von 240 Zeichen und auf POSIX; andere Konverterfehler lösen
  keinen Retry aus. POSIX startet direkt (Vorabprüfung immer `False`) und
  normalisiert Separatoren nicht. Kein neuer POSIX-E2E-Nachweis.
  Vertrag: [effects.md §2](skills/cloud-atlas/docs/system-map/effects.md),
  [Cloud-L2](skills/cloud-atlas/docs/system-map/README.md).

### 2026-11-11 — Cloud-Atlas: Rein lesender Retention-Audit (#104)

- **Retention-/Quarantäne-Policy:** `retention_audit.py` klassifiziert den
  Version-Root als `active`, `retained` oder `quarantine_candidate`
  (>365 Tage hat Vorrang) und meldet unerwartete Layouts/Links. Der Audit ist
  ein separater, rein lesender Einstieg: keine Writes, kein Move/Delete, keine
  Archivierung, keine physische Quarantäne; alle Einträge bleiben
  `action: "none"`, `safe_to_delete: false`, `safe_to_move: false`.
  Vertrag: [effects.md §6.1](skills/cloud-atlas/docs/system-map/effects.md),
  [Cloud-L2](skills/cloud-atlas/docs/system-map/README.md).

### 2026-11-10 — Cloud-Atlas: Einzeldatei-Modus `--only-file` (#99)

- **Einzeldatei-Konvertierung (Vertrag Issue #22):** `convert_cloud_docs.py
  --only-file` konvertiert genau eine Quelle und merged genau einen
  Filemap-Eintrag per Roh-Splice. Mirror und Derivat werden direkt in ein neues,
  unveränderliches Versionsverzeichnis unter `<output_dir>/_versions/`
  geschrieben; der atomare Filemap-Replace ist der einzige Commit-Punkt, das
  Journal folgt `planned → staged → published → committed`. Kein Scan, keine
  Cleanup-/Move-/Delete-Logik, keine Fremdreferenz-Ermittlung; Recovery meldet
  nur und endet sonst fail-closed ohne Writes.
  Vertrag: [Cloud-SKILL](skills/cloud-atlas/SKILL.md),
  [effects.md §6](skills/cloud-atlas/docs/system-map/effects.md),
  [Cloud-L2](skills/cloud-atlas/docs/system-map/README.md).

### 2026-11-09 — Issue #88: Sent-Items-Handoff für die Synthese (Teillieferung)

#### Added

- **mail-desk `sync-sent`:** Envelope-Felder `new_count`/`new_items[]` (inkl. `Cc`,
  `In-Reply-To`, `References`, Envelope-ID, Thread-Schlüssel) und `handoff`; begrenzter (200),
  atomar geschriebener, idempotenter Handoff `data/mail-desk/new-sent-items.json`, der **vor**
  dem Sent-Index fortgeschrieben wird. Konsum-/Dedupe-Ledger
  `sent-synthesis-ledger.jsonl` mit Thread-Ankern (`core/sent_handoff.py`).
  `get_single_email_details` liefert zusätzlich `cc` und `headers_complete`.
- **Fail-closed:** `handoff_pending` (unkonsumierter Handoff + weitere neue Items, nichts
  indexiert), `handoff_invalid`, `sent_window_truncated`, `sync_window_failed`; Exit ≠ 0. >200 neue Items
  werden in 200er-Batches committet (Rest nach Konsum).
- Nicht enthalten: Synthese/LLM-Logik und die Consumer-Pipeline (extern). Issue #88 bleibt
  offen. Vertrag: [L2 §43](skills/mail-desk/docs/system-map/README.md).

#### Fixed (Review-/Audit-Findings zum Erstcommit)

- `sync_sent_items_by_dates` committet einmal statt je Tag (Selbstblockade durch `handoff_pending`).
- Überhang > 200: in der dritten Runde durch deterministische 200er-Batches ersetzt (siehe unten); kein
  Prune-Write (konsumierte Reste werden abgeleitet ignoriert).
- `handoff.state` ist überall `none|written|pending|invalid`; `new_count`/`new_items`/`handoff` auch im
  Legacy-Tupel und in allen Fehler-Envelopes (`sync_failed` statt Erfolg/ungeformtem Fehler).
- Handoff voll schema- und identitätskonsistent validiert, Ledger strikt gegen das Schema (`ledger_invalid`),
  abgerissene (auch UTF-8-)Zeilen blockieren nichts und gehen nicht verloren (Sidecar `.torn`).
- Konsumvertrag: `load_pending_handoff` (frisch verankert, Vorfahren zuerst) und `record_synthesized` mit
  Neuauflösung des Ankers; Verzeichnis-`fsync` best-effort, Crash-Vertrag = Prozess-Absturz.

#### Fixed (zweite Review-/Audit-Runde)

- Überhang > 200 wird in 200er-Batches committet (älteste zuerst, Rest nach Ledger-Konsum, kein ID-Skip).
  Recovery eines Tages nur über `sync_sent_items_by_dates_report(..., include_next_day=False)` (nicht
  `sync_sent_items(dates=[D])`, das D+1 mitliest) und nicht über `--sync-sent N`/`count`.
- Fehler-/Legacy-Envelope vollständig: `reason_code`, `handoff` (inkl. `written_count`/`pending_count`/
  `deferred_count`/`file`) und `write_state` auch bei Bindungs- und Legacy-Fällen; `sync_invalid_count` für
  ungültige Manifest-`count`-Werte.
- Handoff-Grenzen werden auch beim Lesen durchgesetzt (kanonisch 200 Items, 50 References, 100 To/Cc,
  1000 Betreffzeichen); ein dateieigenes höheres `max_items` erweitert nichts.
- Ledger-Dubletten: die erste gültige Zeile je `message_id` gilt für alle Indizes und führt keinen
  widersprüchlichen Thread-Anker ein.
- Fehlervertrag trennt `write_state` `none`/`unknown` (`partial` reserviert); ein fehlgeschlagener
  Handoff-Write nach möglicher Publikation oder Append meldet `new_count: null` statt fälschlich null Writes,
  der Wiederanlauf bleibt idempotent.
- Datumsfenster arbeiten transaktional auf ID-Kopien; ein Lesefehler verwirft Kandidaten und ID-Marken, sodass
  eine später erneut gelistete Mail nicht still übersprungen wird. Ein scheiterndes Fenster bricht den ganzen
  Lauf vor jedem Write ab (`sync_window_failed`), damit das Wasserzeichen keine ältere Lücke überspringt.
- Envelope-Seiten werden bis zur kurzen/leeren Seite paginiert (Dedupe per ID); erst nach `max_pages` volle
  Seiten ergeben `sent_window_truncated` (kein Watermark-Advance, höheres-`max_pages`-Recovery). Das
  Wasserzeichen-Alter blockiert nie: Coverage ab Watermark-Tag (inklusive), leere Tage zählen; Erstlauf mit
  eingefrorenem Laufdatum und 60-Tage-Backfill bzw. `since`. `count` ist ein Item-Budget; bei Erreichen
  `truncated`/`coverage_*` plus Recovery-Aufruf.
- Handoff-/Ledger-`schema_version` und `count` müssen exakt `int` sein (nicht `true`/`1.0`); tief
  verschachteltes JSON (`RecursionError`) ergibt `handoff_invalid`/`ledger_invalid` statt eines Absturzes.
- Untrusted Ledger-/Handoff-Typen (`role`, `truncated_fields`, `match_type`) werden vor Mengenoperationen
  validiert und fail-closed (`ledger_invalid`/`handoff_invalid`) statt `TypeError`.
- Thread-Index verfeinert den Vorgang innerhalb eines Threads über verschiedene Message-IDs, ohne die
  Dubletten-Regel (erste Zeile je Message-ID) zu verletzen.
- L1/L2-Maps, Vertrag, Log-Schema, CLI-Referenz und SKILL synchron aktualisiert.

#### Fixed (dritte Review-/Audit-Runde)

- Persistente, atomare Coverage-Schranke `sent-sync-state.json` (`initial_start`, `covered_through`): jede
  Rückspulung (explizite Daten, älterer `since`, Legacy-Marker) wird **vor** Handoff/Index geschrieben; nach dem
  Append rückt sie nur über einen zusammenhängend angeforderten Prefix, nie über heute/Punktabfragen vor.
  Der heutige Tag wird nie vollständig markiert; Multi-Day-Deferrals und später konsumierte Items können den
  Watermark nicht mehr über unvollständige Tage springen.
- Source-Fenster (`window_date`) statt Mail-Header-Datum bestimmt Sortierung, Barrier und Recovery; fehlende,
  widersprüchliche oder unparsebare Header verschieben kein Item.
- Singular-/plural-int-Datums-API melden `handoff_deferred` und laufen über den Report/State-Pfad; Account-
  Bindung wird vor jedem State-Write geprüft, leere Punktfenster nennen `next_start`/Gap-Recovery. 200er-Batches
  (201/250, Crash/Retry) erzeugen alle IDs eventual. Explizite Datumsaufrufe erzeugen ohne Schranke keine
  jüngere `covered_through` und überspringen keinen Altbestand.
- Legacy `sent-sync-initial-start.json` wird nur gelesen und non-destruktiv migriert; ein älterer `initial_start`
  bleibt erhalten und setzt die Schranke davor zurück.
- `count`-Item-Budget blockiert schon den ersten nichtleeren Tag über Budget (kein Überschreiten); nur
  tatsächlich gelesene/akzeptierte Tage rücken die Schranke vor, der blockierte Tag bleibt `next_start` mit
  erreichbarer Recovery.
- `since`/Initialmarker springen nie über offene Coverage; future `since` wird vor jeder Mutation abgewiesen,
  der Erstlauf mit gültigem `since` persistiert den Marker. State-Schema ist exakt (drei Felder, nicht-null
  `initial_start`); malformed/null/future State und ungültige Kalenderdaten werden vor Read/Write abgewiesen,
  nur autorisierte Reparatur/Quarantäne, kein `since`-Bypass eines malformed State.
- Pagination beendet nur bei klassifiziertem `HimalayaInvocationError`/`himalaya_command_failed` mit exaktem
  „envelope page out of bound“ ab Seite 2 (offline nicht verifizierte **Annahme**); Transport-„buffer index out
  of bounds“ bleibt fail-closed.
- `write_state` unterscheidet `none`/`state`/`unknown` inklusive State-Publish-Fehler und `sync_no_progress`;
  Doku/L1/L2/objects bereinigt.

#### Fixed (vierte Review-/Audit-Runde)

- State-`initial_start`/`covered_through` werden gegen das eingefrorene Laufdatum geprüft; future Werte,
  malformed/null-both State und future `since`/`since` mit Zeitanteil fail-closed vor Read/Write. Altbestand
  `initial_start:null` mit `covered_through` ist nicht sicher migrierbar (auch der Wasserzeichen beweist keine
  lückenlose Untergrenze) und fail-closed; fehlt bei nichtleerem Index jede State-Datei, ebenfalls
  `sent_initial_state_required` (keine Wasserzeichen-Autoinitialisierung). Eine bloße Quarantäne reicht nicht:
  vor Resync muss ein autorisierter Operator einen verifizierten konservativen State/`since` anlegen. Jeder
  originale State/Marker wird vor Merge auf Future geprüft, `covered_through` gleich heute vor dem Read auf
  gestern zurückgesetzt. Nur autorisierte Reparatur/Quarantäne mit validem Schema-JSON, keine autonome Löschung.
- Validierungsfehler setzen keinen synthetischen Handoff-State mehr; der echte Peek-Zustand/pending_count bleibt.
- Count-Break rückt nur tatsächlich akzeptierte Tage vor; ungültige Kalenderdaten und Account-Bindung werden vor
  State-Writes geprüft. Der optionale Draft-Sent-Sync akzeptiert nur echt parsebare ISO-Datum/ISO-Datetime/
  RFC-2822-Header (kein Fallback 2026-01-01 bei „not a date“/unbekanntem Monat) und bricht keinen vollständigen
  Sync ab; der Draft-Pfad schluckt Sync-Ausnahmen wie bisher (Inbound-Semantik unverändert).

#### Fixed (fünfte Review-/Audit-Runde)

- Ein fehlender Coverage-State bei **irgendeinem** bestehenden Sent-Index-Eintrag (auch mit unparsebarem `at`)
  fail-closed `sent_initial_state_required` in allen Einstiegen: Default, `dates`, Report, Singular- und
  Plural-API. Punktdaten, der neueste Watermark und CLI-Defaults initialisieren nie mehr; Handoff/Index bleiben
  unangetastet.
- Datierte APIs reichen ein explizites verifiziertes `since` durch; es ist der exakte Start (kein stilles
  `min(Watermark, since)`), wird vor jedem Read/Write validiert und erlaubt den Resync. Angeforderte Tage vor
  `since` und ein `since` mit Zeitanteil/future sind fail-closed. Crash/Retry wiederholt dieselbe Ablehnung ohne
  Writes; ein pending Handoff bleibt byte-gleich.
- Tests decken alle Einstiege, unparsebares `at`, `since` älter/jünger als der Watermark sowie den
  Repro-Fall (Watermark 2026-01-04, `dates=[2026-01-05]`, Start 2026-01-03) ab; Log-Schema, L1/L2, objects,
  effects, processes, SKILL und Batch-Runner-Vertrag sind synchron.

#### Fixed (sechste Review-/Audit-Runde)

- Recovery bei `sent_initial_state_required` ist exakt dokumentiert und geprüft: Runner ohne `--sync-sent` mit
  `--input`/`--stdin`-Manifest `{"mode":"sync_sent","since":"YYYY-MM-DD","count":N}`, `--keep-input`, Pfade
  unter `data/mail-desk/`. Der direkte `--sync-sent N` setzt den direkten Modus und ignoriert `--input`/`--stdin`;
  der Wrapper `sync-sent --count N` kann kein `since` führen. Ein direkter Runner-Lauf setzt dieselbe gehaltene/
  verifizierte Workspace-Lease voraus wie der Wrapper.
- Ein jüngeres `since` bei bestehendem State wird nie angewendet (kein Coverage-Skip); der Erfolgs-Envelope und
  die CLI-Summary melden additiv `since_requested`, `since_ignored: true`,
  `since_ignored_reason: "coverage_starts_before_requested_since"` und `effective_coverage_start`. Älteres und
  gleiches `since` wenden den Start an (`since_ignored: false`).
- Tests prüfen den Manifest-/stdin-Aufruf offline über gemockte Konfiguration/Dispatch und den Ignore-Hinweis
  (älter/gleich/jünger); `cli-operations.md`, Log-Schema, L1/L2 und SKILL sind synchron.

#### Fixed (siebte Review-/Audit-Runde)

- Der bestehende Wrapper kann jetzt `sync-sent --since YYYY-MM-DD --account <verifiziert>`; er leitet ein
  stdin-Manifest an den Runner und führt die vorhandene maschinelle `verify_workspace_lock`-Prüfung **vor**
  jedem Read/Write aus. Fehlende/fremde Lease stoppt ohne lokale Writes oder Kindprozess. Der direkte
  Runner-Fallback verlangt expliziten Account und dieselbe gehaltene/verifizierte Lease; `--sync-sent`
  bleibt dabei ungesetzt.
- Dokumentation ist portabel (`$MAIL_DESK_SKILL/scripts/...`, kein Workspace-Root-Pfad) und trennt das
  optionale Eingabe-Manifest `batch-sync-sent.json` vom Wrapper-Envelope/Progress unter `tmp/mail-batch/`.
- `sync_sent_items(dates=[...], since=...)` wendet ein älteres `since` nun mit derselben konservativen
  Rewind-Logik wie der Report vor Reads/Commit an; älter/gleich/jünger werden korrekt als
  `since_ignored: false`/`true` samt `effective_coverage_start` gemeldet. Tests decken Barrier-Rewind,
  Retry nach fehlgeschlagenem Fenster, alle drei Formen und die echte Account-Binding-Seam mit
  Offline-Workspace-Fixture ab.

#### Fixed (achte Review-/Audit-Runde)

- Der Wrapper bindet `--data-dir` jetzt kanonisch an den lease-geprüften `--workspace`: relativ oder
  absolut muss der aufgelöste Pfad exakt `<workspace>/data/mail-desk` sein und der Runner-Root-Inferenz
  (`workspace_root_from_data_dir`) entsprechen. Symlinks/Junctions werden aufgelöst; externe Consumer,
  Escapes und fehlende Workspaces stoppen mit `WorkspacePathError` vor Child/Read/Write. Ein fehlendes
  `data/mail-desk` im geprüften Workspace bleibt zulässig; nicht vom Wrapper verwendete Pfade bleiben
  unberührt.
- Tests decken relative/absolute Pfade, externes `--data-dir`, fehlenden Workspace, reale Verzeichnis-Links
  (Symlink oder Windows-Junction, mit Skip wenn nicht verfügbar), fehlende/fremde Lease sowie `--since` und
  Normalpfad ab. CLI-Operations, L1/L2, SKILL und Batch-Runner-Vertrag sind synchron.

#### Fixed (neunte Review-/Audit-Runde)

- Auch das Wrapper-Ausgabeverzeichnis `<workspace>/tmp/mail-batch` wird vor jedem `mkdir`, Prune und Child
  kanonisch an denselben lease-geprüften Workspace gebunden. Zeigen `tmp` oder `mail-batch` per
  Symlink/Junction aus dem Workspace, stoppt der Wrapper mit `WorkspacePathError`, ohne fremde Dateien
  anzulegen, zu überschreiben oder zu löschen; fehlende interne Pfade bleiben zulässig.
- Tests reproduzieren die Lock-Lücke mit realen Links auf beiden Ebenen (`tmp` und `mail-batch`), bestehenden
  externen reconcile-Dateien und `--keep 1`: Dateien bleiben byte-gleich, Guard/Child/Prune werden nicht
  gerufen. Normale Pfade schreiben weiterhin unter `<workspace>/tmp/mail-batch`; CLI-Operations, L1/L2,
  SKILL und Batch-Runner-Vertrag sind aktualisiert.

#### Statische Härtung & akzeptierte Trust-Grenze (zehnte Review-/Audit-Runde)

- Statische Härtung: Jede vorhandene Symlink-/Junction-/Reparse-Point-Komponente in `data`, `data/mail-desk`,
  `tmp` oder `tmp/mail-batch` wird vor mkdir/Prune/Child abgewiesen, auch intern, gebrochen oder
  selbstreferenziell. `durable_append_jsonl` lehnt statische Symlink-/Hardlink-Aliase der Index-/Ledger-Datei
  ab, bevor sie geöffnet wird.
- **Scope-Grenze (akzeptiert, Follow-up Issue #91):** Ein konkurrierender Same-User-Prozess mit
  Schreibrechten im selben Workspace kann Pfade zwischen statischer Prüfung und Zugriff austauschen (TOCTOU)
  oder nach der Prüfung Hardlink-/Symlink-Aliase anlegen. Das liegt ausdrücklich außerhalb des kooperativen
  Lease-Scope; die Lease ist keine OS-Sicherheitsgrenze gegen denselben Benutzer. Vollständige Isolation
  erfordert OS-Mittel (separater Benutzer/Namespace/Container/ACL) oder eine fd-/handle-basierte
  Neuarchitektur und ist als Issue #91 verfolgt. Die Dokumentation nennt diese Grenze ausdrücklich, statt
  Race-Sicherheit zu behaupten.
- Tests: reale interne/externe Junctions, gebrochene und selbstreferenzielle Symlinks, Hardlink-/Symlink-Alias
  der Sent-Index-Datei mit byte-gleicher externer Datei; Race-Injection wird bewusst nicht als „sicher“
  getestet, solange keine belastbare handle-basierte Verankerung existiert.

#### Fixed (elfte Review-/Audit-Runde)

- `<datei>.torn`-Sidecars werden jetzt vor **jeder** Mutation statisch auf Symlink-/Hardlink-Aliase geprüft.
  Ein aliaster Sidecar führt zu `sent_index_alias_invalid`/`ledger_alias_invalid`, ohne Hauptdatei oder externes
  Ziel zu verändern.
- Der statische Alias-Preflight für `sent-index.jsonl` und das Ledger (inkl. Sidecars) läuft jetzt **vor**
  Handoff-Publikation und Index-Append. Direktes `record_synthesized` prüft das Ledger samt Sidecar vor dem
  Lesen/Append. Die Fehler sind keine transienten `sync_failed`/`write_state: unknown`-Fälle: `write_state`
  bleibt `none`/`state`, Handoff/Index bleiben unangetastet; Recovery ist ausschließlich manuelle
  Reparatur/Quarantäne, ein Rerun ohne Korrektur scheitert identisch (keine automatische Löschung).
- Reason-Codes, Sidecar-/Recovery-Semantik und `write_state` sind in Log-Schema, Effects, L1/L2, SKILL,
  CLI-Operations und Batch-Runner-Vertrag synchronisiert; Tests decken Index- und Ledger-Aliase als Hauptdatei
  und Sidecar ab (Hardlink immer, Symlink wo verfügbar).

#### Fixed (zwölfte Review-/Audit-Runde)

- Der Alias-Preflight läuft jetzt in **allen** Einstiegen (Default, `dates`, Report, Singular/Plural und direkter
  Append-API) **vor** Index-/State-Nutzung, Mailbox-Read und jedem Coverage-/Handoff-/Index-Write. Damit kann
  der Report-Pfad bei leerer/dedupten Kandidatenliste keine Coverage mehr fortschreiben, bevor der Alias
  erkannt wird; Index, externes Ziel, State und Handoff bleiben bytegleich, der Collector wird nicht gerufen.
- Alias-Fehler-Details heißen `alias_file`/`alias_kind`/`alias_label`; sie überschreiben nicht mehr
  `handoff.file`. Envelope- und Summary-Tests prüfen Index-/Ledger-/Sidecar-Aliase bei `handoff.state`
  `pending` und `none`, inklusive unverändertem Handoff-Pfad.
- Der Fehlertext behauptet nur noch, dass diese Operation keine Mailbox-, Index-/Ledger-, State-, Handoff- oder
  Append-Ziel-Inhalte gelesen/geschrieben hat (bereits erfolgte Konfig-/Lease-Reads bleiben außen vor).
  Die akzeptierte Same-User-Race-Grenze (#91) wird weiterhin nicht als gelöst dargestellt.

#### Fixed (dreizehnte Review-/Audit-Runde)

- Statische Alias-Fehler lesen den abgewiesenen Pfad nicht mehr für Diagnosen: `failure_envelope` überspringt den
  Handoff-Peek und meldet `handoff.state: unknown` mit `pending_count: null`; auch `peek_handoff_state` prüft das
  Ledger statisch und liest einen Alias nicht. Ein fremdes Hardlink-Ledger kann damit kein falsches `none`/`0`
  mehr vortäuschen.
- `append_sent_index_entries` prüft als direkte API jetzt alle vier Ziele (Index, Ledger und beide
  `.torn`-Sidecars) vor Index-Read/Write; ebenso die private Einzel-Datum-API vor `_known_index_ids`.
  Tests decken Ledger-/Sidecar-Hardlinks für den Direkt-Append und die private API ab.
- `handoff.state` erlaubt additiv `unknown`; Log-Schema, Effects, Objects, L1/L2, SKILL, CLI und Batch-Runner
  sind synchronisiert. Die Same-User-Race-Grenze (#91) bleibt unverändert außerhalb des kooperativen Scope.

#### Fixed (vierzehnte Review-/Audit-Runde)

- `_file_alias_kind` behandelt `PermissionError`/andere `OSError` als `unverifiable` statt sie entweichen zu
  lassen. `peek_handoff_state` wirft dadurch nie und meldet bei unverifizierbarem Ledger `unknown`/
  `pending_count: null`; auch `failure_envelope` bleibt bei invalid-count/sync-Fehlern vollständig geformt.
- Consumer-Reads sind fail-closed: `load_ledger`, `load_pending_handoff` und `load_sent_index` prüfen ihre
  Zieldateien (inklusive `.torn`) statisch vor dem Lesen. Ein fremdes Hardlink-Ledger kann keine
  Konsumentscheidung mehr verfälschen; Tests decken pending Handoff, fremde bereits synthetisierte IDs,
  keine Lese-/Schreib-/Promotion-Aufrufe und bytegleiche externe Dateien ab.
- SOP-Trigger ist maschinenlesbar: `handoff_allows_noop` erlaubt nur `pending_count == 0` bei `state`
  `none`/`written`; `unknown`/`invalid` oder `pending_count: null` blockieren Synthese **und** No-op bis zur
  manuellen Behebung. SKILL, Batch-Runner, L1/L2, Log-Schema und Effects sind synchronisiert.

#### Fixed (fünfzehnte Review-/Audit-Runde)

- Der Classifier verschluckt `sent_index_alias_invalid` nicht mehr: Einzelklassifikation und Draft propagieren
  den strukturierten Fehler, statt den fehlenden Lookup als `needs_reply: true` zu deuten. Der Runner gibt ihn
  ohne Traceback mit `reason_code`/Alias-Details aus; der reguläre Nicht-Alias-Reply (`replied_via_sent`) bleibt
  unverändert.
- `load_pending_handoff`/`read_handoff` prüfen auch das Handoff-Dokument statisch (`handoff_alias_invalid`) vor
  dem Lesen; `peek_handoff_state` prüft Ledger **und** Handoff und liefert bei Alias `unknown`/`null`.
  Tests mit echtem Pending- und leerem Handoff-Hardlink belegen keine Lese-/Schreib-/Promotion-Aufrufe und
  bytegleiche externe Dateien.
- `lstat`-Permission-/IO-Fehler werden als `alias_kind: unverifiable` (`reason: alias_unverifiable`) fail-closed
  behandelt; Log-Schema, Batch-Runner, Effects, L1/L2, SKILL und CLI dokumentieren `unknown`/`null`. Die
  Same-User-Race-Grenze (#91) bleibt unverändert außerhalb des kooperativen Scope.

#### Fixed (sechzehnte Review-/Audit-Runde)

- Der gemeinsame `assert_append_aliases`-Preflight prüft jetzt zusätzlich `new-sent-items.json` statisch
  (`handoff_alias_invalid`) **vor** State-/Index-Nutzung, Mailbox-Read und jeder Coverage-/Handoff-/Index-Mutation.
  Ein Handoff-Hardlink kann damit im Default-/Report-/Datums-/Singular-/Plural-Pfad und bei der direkten
  Append-API keine Reads oder Writes mehr auslösen.
- Tests mit echtem Handoff-Hardlink (leer und pending), vorhandenem und fehlendem State über alle Einstiege:
  0 Mailbox-Aufrufe, State/Index/Handoff/externe Datei bytegleich, keine neuen Dateien, `handoff_alias_invalid`.
- Doku korrigiert: Der Draft-Pfad schluckt weiterhin **nicht-Alias**-Fehler, propagiert aber statische
  `sent_index_alias_invalid`/`ledger_alias_invalid`/`handoff_alias_invalid`; Log-Schema, Effects, Processes,
  L1/L2, SKILL und Batch-Runner sind synchron. Issue #91 bleibt außerhalb des kooperativen Scope.

#### Fixed (siebzehnte Review-/Audit-Runde)

- `assert_append_aliases` prüft den Handoff jetzt mit demselben `reject_static_aliases` wie die Handoff-Reader:
  `new-sent-items.json` **und** `.torn`-Sidecar. Ein Handoff-Sidecar-Hardlink stoppt damit in allen Einstiegen
  vor State-/Index-Nutzung, Mailbox-Read und jedem Write; der Report kann bei leerem Tag keine Coverage mehr
  vorrücken.
- Tests decken echte Handoff-JSON- und `.torn`-Hardlinks, leer/pending und State vorhanden/fehlend über Default,
  `dates`, Report, Singular/Plural und Direkt-Append ab: 0 Mailbox-/State-Writes, unveränderte Dateien, keine
  neuen Dateien, Diagnose `unknown`/`null`. Fehlendes Sidecar blockiert weiterhin nicht.
- Log-Schema, Effects, L1/L2, SKILL und CLI präzisieren Handoff inkl. `.torn`-Sidecar; Issue #91 bleibt
  unverändert außerhalb des kooperativen Scope.

- Root-Katalog und Progress sind historische Linkstubs; unveränderte Snapshots
  samt Provenienz stehen unter [docs/archive/feature-ledgers](docs/archive/feature-ledgers/README.md).
  Einziger aktiver Backlog: [GitHub Issues](https://github.com/martinderm/office-intelligence/issues).
  Aktuelle Vertrags-/Map-Pflege bleibt erhalten; Workstatus und Run-Abnahme im
  Issue/PR/Run. Frühere Ledger-/Record-Anweisungen in datierten Einträgen unten
  beschreiben ausschließlich den damaligen Prozess, keine heutige Pflicht.

### 2026-09-27

#### Added

- **FR-26/MD-V1 — Verify-Evidenz-Scope:** keep_in_folder/unknown-Items sind von
  der Evidenzpflicht ausgenommen (`in_evidence=null`, Scan geskippt) — Batches
  mit keep-Items schließen regelmäßig über `verify` (Handoff released), statt
  fail-closed zu enden; moved-Items behalten den Evidenz-Check. `reconcile`
  bleibt Recovery-Pfad.
- **FR-26/MD-SE1+MD-SE2 — Sent-Sync-Coverage & fail-closed:** das No-Dates-
  Fenster leitet sich aus dem Index-Watermark ab (max `at` → heute, Cap 60
  Tage mit `follow_up_hint`); `--sync-sent N` wird respektiert (N neueste
  Tage); Per-Datum-Himalaya-Fehler propagieren fail-closed (nie still
  `ok: true`); Telemetrie getrennt (`date_windows_synced` vs.
  `envelopes_examined`); page-full-Tage als `truncated_days` sichtbar.
- Guard-Tests: `test_verify_keep_evidence_scope.py` (3),
  `test_sent_sync_watermark.py` (4), `test_review_reason_read_failure.py` (2).
  **Suite 1073/1073 grün.**

#### Fixed

- **FR-26/MD-A5:** `_full_read_failure` trägt
  `review_reason: "read_escalation_failed"` (maschinenlesbare Triage).

### 2026-09-24

#### Added

- **FR-20/MD-A3 — Anhang-Quota Inline vs. Datei:** getrennte Quoten
  (`max_inline_per_message: 3` für Inline-Teile, `max_attachments_per_message: 5`
  für Datei-Anhänge); neuer transparenter Policy-Reason `skipped_inline_limit`;
  Inline-Signaturbilder verdrängen echte Anhänge nicht mehr
  (Befund Env 9438). Nicht-boolsche `is_inline`-Angaben werden fail-closed
  abgewiesen.
- **FR-19/MD-RC1 — Reconcile-Repair-Härtung:** `apply_local_repairs` korrigiert
  neben fehlenden jetzt auch **stale** Index-/Log-Records nach frischer
  Ziel-Verifikation (append-only `reconciled: true`-Log-Eintrag, idempotent);
  `runner-progress.json` wird im Repair-Pfad deterministisch nachgeführt
  (`completed`/`repaired`) statt auf `failed` stehen zu bleiben
  (Befund Env 9428).
- **FR-23/MD-L1 — Workspace-Lock-Delegation:** Batch-Runner akzeptiert
  `--workspace-lease-id`/`--workspace-conversation-id` (nur mit
  `--draft`/`--inspect`) und reicht die Agent-Session-Lease an die
  Anhang-Bewertung weiter; fremde/abgelaufene Leases bleiben fail-closed
  `lock_unavailable` (Befund Env 9451).
- **Batch-CLI-Werkzeuge adoptiert und gehärtet:** `mail_desk_batch_cli.py`
  (Runner-Wrapper: stdout/stderr nach `tmp/mail-batch/`, kompakter Summary-
  Envelope, `--keep N`-Prune, korrektes `--reconcile`-Threading) und
  `catalog_inspect.py` (read-only Katalog-Feldinspektion, `--fields` auch im
  `--id`-Modus, kanonische Envelope-Fehlerpfade).
- `tests/test_skill_routing_contract.py`, `test_runner_lease_delegation.py`,
  `test_reconcile_stale_repair.py`, `test_attachment_inline_quota.py`,
  `test_batch_cli_wrapper.py`, `test_catalog_inspect.py` — Dokument- und
  Verhaltensverträge für die obigen Änderungen.

#### Changed

- **FR-24/MD-R9 — Pflicht-Skill-Routing:** die mail-desk-`SKILL.md`-Description
  routet Batch-Work nicht mehr weg (die Phrase „führt keine Massenpipeline aus"
  ist entfernt); Batch-/Stapelverarbeitung (draft→execute→verify) läuft fachlich
  durch den Skill. Kanonischer Pflicht-Ladeblock (SKILL.md → Adapter-Referenz →
  cli-operations.md → bei Bedarf batch-runner/folder-rules/log-schema) und
  Consumer-Migrationsbaustein (Phase 0 in der Pipeline-SOP; „Pipeline **und**
  Fachvertrag") sind als Migrationsartefakte dokumentiert
  (Befund Batch 2026-W39/4: drei Werkzeugregel-Verletzungen durch ungeladene
  Fachverträge).
- **FR-System nach ICM restrukturiert:** FR-Records mit YAML-Frontmatter liegen
  unter `docs/features/` (Record library); `FEATURE-REQUESTS.md` ist ein schlanker
  Routing-Katalog; Archiv nach `docs/features/_archive.md` verschoben.
- Doku: `cli-operations.md` (Reconcile-Beispiele, Lease-Delegation, `--keep`,
  `--fields`), `batch-runner.md` (getrennte Quoten, Repair-Nachführung,
  Lease-Delegation, Pflicht-Ladeblock-Kontext), `log-schema.md`
  (runner-progress-Status um `aborted`/`repaired` erweitert).
- System Map: L2-Abschnitte 19–23 (MD-BC, MD-R9, MD-L1, MD-RC1, MD-A3);
  Referenzkorrektur in `processes.md` §5 (Quarantäne-Reconciliation →
  `quarantine_index.py`); Metriken 159 Dateien / 71 Testmodule / 1056 Tests.

#### Archived

- FR-13/15/16/17/18/21/22 (Katalog-Ausdünnung) sowie FR-19/20/23/24 nach
  Abschluss — Records im Langzeit-Archiv, aktiver Backlog: FR-09, FR-10, FR-12.
- **`skills/mail-desk/TODO.md` entfernt, historisiert und disponiert:** das frühere
  gemischte Backlog/Changelog-File (operative boku-user-Aufgaben, technische
  Kandidaten Bulk-Copy/Multi-ID-Move, Multi-Batch-Pipelining, persistenter
  IMAP-Session-Pool, Runner-Modularisierungs-Trigger und die Meilensteine
  Januar–September 2026) wurde in
  [`docs/features/_archive.md`](docs/features/_archive.md) überführt (Sektion
  „Mail-Desk-Historik"); Backlog-Pflege läuft jetzt ausschließlich über das
  FR-System (Record library + Katalog).
- **Disposition der technischen Kandidaten (2026-09-24):** Bulk-Copy
  überholt (GroupWise-POA-Sperrverhalten beweist den sequentiellen Flow als
  stabilen Pfad); persistenter IMAP-Pool entwertet (Himalaya bleibt
  Backend-Architektur); Runner-Modularisierung realisiert (Trigger-Kriterium
  1.147 < 1.500 Zeilen). Konsumerspezifische Betriebsaufgaben entfernt
  (Workspace-Sache von boku-user). Verbleibender Restwert als **FR-25
  (low priority)** formuliert: Multi-Batch-Pipelining/Chunk-Modus für
  historische Großaufarbeitung.
- **Verteilte Notiz-Files aufgeräumt:** `skills/project-catalog-entry/TODO.md`
  (reines FR-01a/b1/b2-Nachweisdokument, kein offenes Backlog) in das Archiv
  überführt (Sektion „Project-Catalog-Entry-Historik") und gelöscht; der
  `project-catalog-entry`-SKILL-Verweis zeigt auf die Archiv-Sektion. Das
  run-scoped Bundle-Root-`TODO.md` (Batch-CLI-Adoptions-Abrechnung) ist mit
  dem Run-Manifest abgerechnet und entfernt. Stale refactor-map-Zelle
  („Backlog & Anstehende Optimierungen") als erledigt markiert.
- **Batch-Runner-Referenz Slimming (DOC-S1):** `references/batch-runner.md`
  von 8.754 auf 7.088 Wörter (−19%, 1.643 → 1.401 Zeilen) — Prosa-Dedup und
  repräsentative JSON-Beispiele; **alle 5 JSON-Schemata byte-identisch**, 21
  Sektionen, Quoten/Limits, Lock-/Lease-Verträge und fail-closed-Regeln
  vollständig erhalten; Size-Gate-Test (`test_batch_runner_slim.py`) pinnt das
  Fenster 5.300–7.100 Wörter dauerhaft.
- **FR-Records mit `sub_skills:`-Pflichtfeld:** alle aktiven FR-Records führen
  jetzt das Frontmatter-Feld `sub_skills:` (betroffene Sub-Skills je Paket);
  die Record-Regel ist in `docs/features/CONTEXT.md` verankert.

### 2026-09-23

#### Added

- **FR-22/MD-ID1–ID4 — Identity-freier Desk-Signals-Fallback:** neutraler
  leerer Fallback ohne `mail-desk.json` (keine „martin"-Trigger im Bundle),
  owner-generierte Anrede-Trigger (Schema 2 mit Schema-1-Legacy),
  sent_indexer/internal-domain/Spam-Gegenindikatoren katalogisiert bzw.
  entfernt, `spam_sender_allowlist`-Gate.
- **FR-21/MD-S4+MD-S5 — Desk-Signals-Doku + Katalog-Validator:**
  Dokumentationsverträge (SKILL.md/batch-runner.md/topic-catalog-entry) und
  ausführbarer Workspace-Katalog-Validator `catalog_validator.py` (Exit 0/1/2).
- **FR-18/MD-S1–S3 — Workspace-Agnostizismus:** Desk-Signals-Katalog
  `mail-desk.json` (Schema 1, fail-loud), sent_indexer-Account-Bindung,
  Zoom-Routing im Topic-Katalog.
- **FR-17/MD-R8 — Reply-Heuristik Closing-Mails:** quote-aware
  Downgrade-Verhalten (B-1–B-11), Live-Verifikation an Env 9412.
- Edge-Pins für `ensure_sentence_end` (satz-sichere Evidence-Betreffs).

### 2026-09-22

#### Added

- **FR-17 — Routing-Katalogtreue und Batch-Determinismus:** routing_priority,
  DNR-/Newsletter-Mapping, MIME-Inventarkette, Inline-Bild-Policy,
  MD-R8-Reply-Heuristik.
- **FR-16 — Dokumentations-/Metrik-Hygiene:** Metrik-SSOT (L2-Kopfzeile kanonisch,
  §3.1-Checkliste), Zellen-Splitting, Daedalus-Referenzkorrektur.

### Frühere Meilensteine (Kurzfassung)

- FR-11 — Attachment-Quarantäne mit Retain-/Promote-/Discard-Lebenszyklus.
- FR-08 — Manifestgebundener Anhangsfluss (MD-A1–MD-A5).
- FR-07 — Kontrollierter Batch-Einstieg, Readiness, Recovery, Completion-Gate.
- FR-05/FR-06 — Batch-Runner-Modularisierung und Post-Batch-Synthese.
- FR-01–FR-04 — Projektkatalog Schema v3, Artefakt-Matching, Subtopics/
  Cloud-Sync/Operations/Events, Dossier-/Apply-/Synthese-/Handoff-Pfad.

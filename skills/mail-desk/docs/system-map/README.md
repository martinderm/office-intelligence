# Mail-Desk — Subsystem System Map

`scripts/diagnose_v3_list.py` is a one-attempt envelope-list diagnostic: only
`--live` starts a mailbox process; output is redacted and there is no retry.

**Issue #100 (Draft-Pfad: Reply/Forward, MIME-Compiler, Raw-Dry-Run, Liste & Idempotenz):**
`scripts/core/mime.py::build_message` ist der gemeinsame MIME-Compiler für
`save_draft`, `save_reply_draft` und `save_forward_draft`: Threading-Header
(`Message-ID`, `In-Reply-To`, `References`) sind exakte ASCII-Literale, niemals
RFC 2047, mit Dedupe und Quell-ID-Anhang; Nicht-ASCII-Betreff/Anzeigenamen werden
RFC 2047 kodiert (der Legacy-Modus erhält das alte byte-identische
`build_draft_message`-Verhalten). `scripts/core/drafts.py` ergänzt
`save_reply_draft`/`save_forward_draft` (Quelle `<folder>/<id>`, Reply-To/Cc,
`Re:`/`AW:`-Logik, Originalblock, `Weitergeleitete Nachricht`, kein
`In-Reply-To` beim Forward), gebundenes Account-`From`, `--cc`/`--bcc`,
`--in-reply-to`/`--references`, den fail-closed Guard
`draft_unthreaded_reply_refused` (`--allow-unthreaded` setzt
`unthreaded_override`), Idempotenz (`draft_idempotency_conflict`,
`draft_idempotency_state_ambiguous`), `validate_raw_draft` (reiner Dry-run ohne
Mailbox-/Journal-Write) und `list_drafts` (read-only Inventar inkl. Anhang-SHA-256).
`scripts/core/himalaya.py` bewahrt `raw_message_id` exakt neben normalisierter
`message_id`, beendet `find_envelopes_by_message_id` bei unvollständiger
v1-Listung sofort ohne Header-Reads und nutzt unter v3 die strukturierte Suche
`envelope search mid:<normalized>` (fail-closed bei nicht unterstützter Suche)
auch in `verify_in_target_folder`. Details: §48, `processes.md` §6.1c,
`effects.md` §5.4, `objects.md` §5.4.

**Issue #189 (Items 1, 3, 4 — Wrapper-Pacing, Phase-6-Hygiene & Final-Manifest-Stubs):**
`scripts/mail_desk_batch_cli.py` exponiert `--allow-fewer` (`draft`),
`--transport-pacing-ms`, `--transport-transient-backoff-s`, `--transport-start-budget`
(`draft`/`execute`) sowie den `verify`-Modus (`--verify` in
`scripts/mail_desk_batch_runner.py`). Optionale Transport-Defaults in
`.agents/mail-desk-backend.json` (`scripts/core/readiness.py::load_workspace_backend_config`)
werden bei ausgelassenen CLI-Flags geladen; explizite CLI-Flags überschreiben.
`scripts/core/modes/draft.py` hinterlässt bei leerem Ergebnis (`total_drafted == 0`,
ohne Quarantäne/Lesefehler) keine leere `batch-manifest.json`;
`scripts/core/modes/execute.py` synchronisiert `keep_in_folder`/`review_required`-Items
idempotent nach `pending-review.jsonl` (`scripts/core/action_log.py::append_pending_review_entry`),
und ein sauber abgeschlossener `execute` archiviert `batch-manifest.json` deterministisch
unter `data/mail-desk/archive/<iso-week>/`. Evidenz-Auto-Stubs beziehen `Kontext: [...]`
vor dem Schreiben aus der final signierten `decision` (`subtopic`/Projekt) über
`refresh_topic_evidence_from_decision()` bzw. `refresh_project_evidence_from_decision()`.

**Issue #161 Lane 1a (`full_inventory`-Reduktion, Message-ID-Dedupe, Preview, `--order`):**
`scripts/core/modes/draft.py::_bind_full_read_export()` überspringt bei `full_body=True`
die zweite `full_inventory`-Export-Ausführung (`inspect_attachments=False`) und übernimmt
verifizierte `attachments`/`attachment_status`/`attachment_error` aus `fallback_envelope`,
sobald `source_context` bereits ein gebundenes `raw_eml` aus `scan_inventory` hält und
`attachment_status in ("available", "none")` vorliegt (`allow_scan_source_full_text=False`
bleibt Default). `scripts/mail_desk_batch_runner.py::_scan_unprocessed_emails()` und
`scripts/core/classifier.py::draft_manifest()` deduplizieren per normalisierter `message_id`
(Ersteintrag bleibt, leere `message_id` bleiben uncollapsed).
`scripts/core/himalaya.py::_details_from_v3_view()` extrahiert bei leerem/Whitespace-`text`
über `_V3HtmlTextExtractor` (`html.parser`) einen bereinigten `preview`-Text aus `html`;
`scripts/core/classifier.py::classify_email()` liefert ein auf 600 Zeichen begrenztes
`preview`-Feld im Manifest-Item. Ein erfolgreicher Full-Read füllt ein leeres Preview
aus dem bereits begrenzten Full-Read-Preview; die 600-Zeichen-Grenze bleibt erhalten.
`scripts/mail_desk_batch_cli.py` ergänzt `--order`
(`oldest`|`newest`, Default `oldest`) und reicht es in `_build_args()` weiter.

**Issue #171 (stale `batch-inspected.json` fail-closed):**
`scripts/core/modes/draft.py` verwendet den Inspect-Cache nur noch für Einträge
mit eigener normalisierter Message-ID, die nicht im aktuellen
`final-location-index.json` stehen, und nur bei `order="oldest"` +
`skip_known=true`; ein nicht-default Order oder `skip_known=false` listet
frisch (der frische Scan liefert bekannte Mails dann gemäß Flag).
`read_escalation.status="failed"` bzw.
`review_reason="read_escalation_failed"` verwirft den Cache und listet genau
einmal neu; ein erneut unsauberer Satz endet `ok=false` /
`status="read_escalation_failed"` statt `completed`. Der neue
`scripts/core/inspected_cache.py` prunt nach vollständig erfolgreichem
`execute`/`reconcile` nur konsumierte Einträge per normalisierter Message-ID,
löscht die Datei nur bei leerer `emails`-Liste und lässt fremde/ID-lose
Einträge sowie Cleanup-Fehler unverändert. Ein abgeschlossener
Read-only-Reconcile ist nur für die Mailbox read-only und darf den lokalen
Cache prunen; der Cleanup betrifft den Standardpfad, ein per Config gesetztes
`inspected_file` verwaltet der Aufrufer.

**Issue #141 (Reply-Routing-Invariante & Gmail-Äquivalenz):**
`SKILL.md` verankert die Pflicht-Invariante, dass Mails mit `needs_reply=true` in
`INBOX` (`review_required: true`) verbleiben, bis verifizierbare Antwort-Evidenz
(`SENT` im selben Thread, jünger als Originalmail, an Absender/`Reply-To`, kein
reiner Forward) vorliegt (Ziel-Label-Zuordnung getrennt von Archivierung/`INBOX`-Entfernung).
`references/folder-rules.md`, `references/log-schema.md` und
`references/backends/gmail.md` stellen Himalaya/IMAP (mit verpflichtendem
`final-location-index.json` inkl. `review_required`-Boolean) und Gmail (Location-SSOT
über `gmail_thread_id`/`gmail_message_id`, Schutzlabel `Mail-Desk/review-required`,
Bulk-Ausschluss `-label:Mail-Desk/review-required -label:inbox-review`,
`in:sent`-Threadprüfung, `action: "review-cleared"` / `review_required: false` +
Verify-by-Readback vor `INBOX`-Entfernung, Paging bis zur leeren Seite statt
`resultCountEstimate`, optionales `final-location-index.json` und
`data/mail-desk/routing-journal.jsonl`) als gleichwertige Realisierungen auf.

**Issue #162 (`--order newest` Top-Down-Paging & v3 `after`/`before`-Queries):**
`scripts/mail_desk_batch_runner.py` ergänzt `get_newest_envelopes()` für direktes
Top-Down-Paging (`envelope list -f <folder> -s <count>`, v3 mit `max_pages=1` als
`_ListedEnvelopes(..., profile=PROFILE_V3)`, v1 als JSON-Liste ohne `.reverse()`,
fail-closed bei `TRANSPORT_BLOCKED_REASON` und `himalaya_partial_listing_error` sowie
beschränktem Fallback bei `count > 200`); `_scan_unprocessed_emails()` ruft bei
`order="newest"` direkt `get_newest_envelopes()` ohne `.reverse()` auf (`order="oldest"`
bleibt auf `get_oldest_envelopes()`). `scripts/core/himalaya_profile.py::_translate_query()`
übersetzt `after <D>`/`after:<D>` nach `date:<D>..` sowie `before <D>`/`before:<D>` nach
`date:..<D>` und weist leere, Whitespace-haltige oder `..`-Werte fail-closed mit
`himalaya_search_query_unsupported` ab.

**Issue #186 (v3-strukturierte Suchabfragen in `search_mailbox()`):**
`scripts/core/himalaya.py::search_mailbox()` leitet unter `PROFILE_V3` bei fehlenden
`target_mids` dokumentierte strukturierte Suchabfragen (`subject`, `from`, `to`, `mid`,
`date`/`after`/`before`, `is`, `order by date asc|desc` inkl. UTF-8/Umlauten) über
`core/himalaya_profile.py` an `envelope search` weiter und gibt die dekodierten Treffer
zurück; echte Freitext-Queries ohne strukturierte Syntax scheitern weiterhin fail-closed
mit `SEARCH_QUERY_UNSUPPORTED_REASON` samt Hinweis auf die unterstützten Formen.

**Issue #149 (Progressive-Disclosure-Modularisierung):** `SKILL.md` ist als kompakter
Router gegliedert und lagert Detailverträge verlustfrei in vier neue Referenzen
(`references/drafts-and-attachments.md`, `references/injection-barrier.md`,
`references/sent-items-handoff.md`, `references/attachment-evaluation-and-rules.md`)
aus; `tests/test_issue149_skill_modularization.py` sichert Zeilenbudget und
Linkauflösung ab.

**MIME-Inventar, fail-closed (inkl. Issue #178 / #189 Item 5):** `core.attachments.inspect_mime_tree` prüft
nichtleere RFC-822-Quellen vor der Inventarisierung vollständig per
`_validate_mime_structure`: Parser- und Headerdefekte vor und nach dem
Dekodieren, mehrfaches `Content-Type`, `Content-Transfer-Encoding` oder
`Content-Disposition`, nicht dekodierbare Blätter, defekte Container,
unbekannte Transferkodierungen und `message/rfc822` führen zu
`MimeStructureError`. Ausnahme (Issue #178): benigne RFC-2047-Parameter-Defekte
(`InvalidHeaderDefect`: `encoded word inside quoted string`,
`missing trailing whitespace after encoded-word`,
`missing leading whitespace before encoded-word`) auf `Content-Type` oder
`Content-Disposition` (z. B. GroupWise GWIA `filename="=?utf-8?...?="`) werden
über `_classify_part_defects` als nicht-blockierende `header_defect_warnings`
protokolliert, wenn `part.defects` leer ist, der Dateiname surrogatfrei dekodiert
und die Payload-Bytes intakt extrahiert werden; strukturelle, Boundary- oder
Payload-Defekte bleiben strikt fail-closed. Die Draft-Reklassifikation fängt
`MimeStructureError` elementlokal als `handoff_invalid` ab und erzwingt Review/INBOX. Ein defekter
Baum liefert keine partielle Inventur. Leerinput behält das bestehende leere Ergebnis;
dieser Vertrag prüft nicht die Vollständigkeit des RFC-822-Headerabschlusses.

**Standalone-Guard (#38):** Quarantäne und Diagnose akzeptieren den
Operator-Pfad `WORKSPACE_LOCK_ROOT`. Diagnose behält den expliziten API-Pfad als
höchste Priorität und den bisherigen Desk-Env-Alias nachrangig. Letzter Fallback
ist der Installations-Sibling des Bundles, niemals CWD oder Payload. Quarantäne
verwendet nur ihren pfadgebundenen Guard-Cache, nicht beliebige vorab geladene
`sys.modules`-Einträge. Fehlende Installation liefert einen begrenzten Hinweis
auf `WORKSPACE_LOCK_ROOT` und die [Bundle-README](../../../../README.md#workspace-lock-voraussetzung).
Aktive eigene Lease und `allow_legacy=False` bleiben obligatorisch.
Wird eine Installation erst nach dem Modulimport konfiguriert oder gewechselt,
übersetzt Quarantäne deren kanonischen Lease-Fehler in den bereits exportierten
`WorkspaceLockError`; die strukturierte `lock_unavailable`-Zuordnung bleibt stabil.
Dieser öffentliche Fehlertyp ist lokal definiert und für Spawn-/Worker-Transport
importierbar; dynamische Guard-Exceptionklassen werden nicht über Pipes versendet.
Die bisherigen kanonischen Guard-Fehlermeldungen bleiben bei der Übersetzung
erhalten (fehlende Lease vs. fremder Owner); keine pauschale Ersatzmeldung.

**Final diagnostic guard frame:** strict UTF-8 text validation and refusal of
linked diagnostic/attempt/evidence directories precede the one-shot attempt.
Request/review file reads stop at their size limit plus one sentinel byte before
decoding or strict JSON parsing; no unbounded input read precedes the size check.
The focused suite passed 72 tests, zero skips (2026-10-18); full-suite results
and independent HEAD/tree review are bound separately in the PR/run evidence.

**Backlog-/Evidence-Routing:** [GitHub Issues](https://github.com/martinderm/office-intelligence/issues)
sind der einzige aktive Backlog; Arbeitsstatus und Run-Abnahme gehören ins
Issue/PR und dessen Run. Aktuelle Fachverträge und betroffene L1/L2-Karten bleiben
kanonisch. Die frühere Pflicht zur Synchronisation beider Root-FR-Ledger entfällt;
historische Paketangaben unten und [Legacy-Nachweise](../../../../docs/features/CONTEXT.md)
bleiben unverändert historisch. Keine neuen FR-Records oder Rootledger-Einträge.

**Issue #10, 2026-10-18:** Die MD-A3-Lockverlust-Fixture verwendet einen
Workspace-lokalen Marker im privaten `TemporaryDirectory`; verschachtelte
Testläufe teilen keinen System-Temp-Zustand mehr. Eine deterministische
Interleaving-Regression und der echte Spawn-/OCR-Promotionspfad sichern dies ab.
Nachtrag 2026-10-19: Die vier picklebaren MDA3-Worker-Fixtures (`_late_writer_target`,
`_mock_ocr_slow`, `_noop_lock_verifier`, `_clean_tracked_quarantine_runner`) liegen in
`tests/attachment_worker_fixtures.py` und werden im Testmodul nur noch aliasiert; damit
kann ein gespawnter Worker die Fixtures ohne Import des gesamten Testmoduls samt Client
auflösen. Reine
Test-Fixture-Struktur; Timeouts, Asserts, Lock-/Preflight-Semantik und Produktionscode
bleiben unverändert.
Nachtrag 2026-10-21 (Issue #44): Das Fixture-Modul umfasst nunmehr fünf picklebare
Fixtures; neu ist `_instant_target` (Baseline-Aufruf ohne Timeout-Fenster für den
differentiellen Promptness-Vergleich). Die vier MD-A3-Wallclock-Guards
(`test_process_worker_terminates_and_prevents_late_write`,
`test_process_timeout_enforced_and_aborts_cleanly`,
`test_ocr_timeout_enforced_and_cleans_temporary_artifacts`,
`test_process_worker_tree_kill_terminates_grandchild_process_and_prevents_late_write`)
sind an den geprüften Produktvertrag gebunden: Hängungsschutz aus
READY-Handshake-Budget (`core.quarantine.attachment_extract.READY_HANDSHAKE_TIMEOUT_SECONDS`)
plus konfiguriertem Timeout-Fenster plus Aufräum-Marge; die Promptness des
Timeout-Pfads wird zusätzlich über einen Differenzvergleich gegen einen
Baseline-Aufruf ohne Timeout geprüft, damit die Windows-Spawn-Latenz nicht als
Vertragsverletzung gewertet wird. Produktionsbudgets (READY-Budget,
`process_timeout_seconds`, `ocr_timeout_seconds`), READY/START, Confinement und
Quarantäne bleiben unverändert.
Keine Änderung an Produktions-Timeouts, READY/START, Confinement oder Quarantäne.
READY-/Last-Stabilität wurde am 2026-10-21 mit einem vorab registrierten Messplan
geprüft: unter Normal- und Lastbedingungen ohne READY-Handshake-Befund, die
Timing-Assertion des MD-A3 trat auf (in einem von zwei Vollframes reproduziert),
ihre Ursache (Windows-Spawn-Latenz im Gesamtaufruf, nicht die Timeout-Durchsetzung)
wurde gemessen und die Assertions sind in PR #46 an den Produktvertrag gebunden.
Unter CPU-Sättigung trat die READY-Familie erneut auf (Issue #47). Historische
Flake-Zahlen unten sind keine aktuelle Abnahme. [Diagnose](../../../../docs/analysis/issue-10-stability.md).

**Lane-Frame (Issue #88, Sent-Synthese-Handoff, erhoben 2026-11-09 im Lane-Arbeitsbaum
`feat/issue-88-sent-synthesis` auf Basis `4ec6385` mit dem Dateisatz des Lane-Commits;
historisch, ergänzt den Frame unten):**
355 Dateien im Bundle, 218 unter `skills/mail-desk/`, 81 Python-Dateien
unter `scripts/` (davon 66 unter `scripts/core/`), 113 Testmodule `tests/test_*.py` (`git ls-files --cached
--others --exclude-standard`, im Lauf frisch erhoben). Sent-Synthese-Handoff: §43. Die Anzahl der Testfälle wird hier
nicht als Literal geführt; sie steht mit Befehl, Dauer und Rohlog im PR/Run.

**HEAD-Frame, 2026-11-11 (`9a04cd0`, historisch):** 365 Dateien im Bundle, 221 unter
`skills/mail-desk/`, 82 Python-Dateien rekursiv unter `scripts/` (davon 67 unter
`scripts/core/` und 14 `.py`-Dateien unter `scripts/core/modes/` inklusive
`__init__.py`), 115 Testmodule `tests/test_*.py`. Gezählt mit `git ls-files --cached
--others --exclude-standard` auf dem sauberen Basis-Arbeitsbaum `9a04cd0`; „Bundle“ =
alle Dateien dieses Befehls, „Testmodule“ = Dateinamen `test_*.py` unter
`skills/mail-desk/tests/`.
Testfallzahlen sind nicht Teil dieses Frames, weil für diesen Doku-Commit kein
Testlauf erhoben wurde; sie stehen mit Befehl, Dauer und Rohlog im jeweiligen PR/Run.
CLI-Batch-Skip über `envelope thread` und Transportzähler: §44.

**HEAD-Frame, 2026-11-13 (Issue #88, Arbeitsbaum auf Basis `1bc5c52`):**
120 Testmodule `tests/test_*.py` (`git ls-files --cached --others --exclude-standard`,
inklusive des neuen `test_sent_ledger_adapter.py`). Die übrigen Datei-/Python-Zahlen
des vorherigen Frames wurden für diesen Stand nicht neu erhoben; sie bleiben als
historische Messung von `9a04cd0` stehen. Testfallzahlen stehen mit Befehl, Dauer
und Rohlog im PR/Run.

**Issue-#103-Frame, 2026-11-11 (historisch):** 362 Dateien im Bundle, 221 unter
`skills/mail-desk/`, 82 Python-Dateien unter `scripts/` (davon 67 unter
`scripts/core/`), 115 Testmodule `tests/test_*.py` (`git ls-files --cached
--others --exclude-standard`, im Lauf frisch erhoben). CLI-Batch-Skip über
`envelope thread` und Transportzähler: §44. Die Anzahl der Testfälle wird hier
nicht als Literal geführt; sie steht mit Befehl, Dauer und Rohlog im PR/Run.

**Aktueller Frame (Issue #18, Raw-EML, erhoben 2026-11-08 im Lane-Arbeitsbaum
`feat/issue-18-raw-eml` auf Basis des finalen Code-Head `f3256dd` einschließlich
der Härtungsrunden; ab 2026-11-11 historisch, die Zahlen bleiben als Referenz
erhalten):** 353 Dateien im Bundle,
216 unter `skills/mail-desk/`, 80 Python-Dateien unter `scripts/` (davon 65
unter `scripts/core/`), 112 Testmodule `tests/test_*.py` (`git ls-files --cached
--others --exclude-standard`, im Lauf frisch erhoben). Raw-EML-Import: §42. Die
Anzahl der Testfälle wird hier nicht als Literal geführt; sie steht mit Befehl,
Dauer und Rohlog im PR/Run.

**Frame (Issue #18, erste Lieferung, historisch; erhoben 2026-11-08 im Lane-Arbeitsbaum mit dem Dateisatz des
Fix-Commits; alle älteren Frames dieser Seite sind historisch):** 325 Dateien im Bundle,
207 unter `skills/mail-desk/`, 78 Python-Dateien unter `scripts/` (davon 63 unter
`scripts/core/`), 106 Testmodule `tests/test_*.py` (`git ls-files --cached --others
--exclude-standard`; Skript im externen Run, nicht im Bundle). Entwürfe mit Dateianhängen:
§41. Die Anzahl der Testfälle wird hier nicht als Literal geführt; sie steht mit Befehl,
Dauer und Rohlog im PR/Run.

**Reconcile-Frame #11 × #14, 2026-10-18 (historisch):** 178 Dateien,
74 Scripts, davon 59 Core-Dateien, 85 Testmodule (`git ls-files`).
Draft-Transport: §33; menschlich abgenommener Event-Writer unverändert: §32.

**Issue-#62-Frame, 2026-11-04 (historisch):** 311 Dateien im Bundle, 193 unter
`skills/mail-desk/`, 76 Scripts (61 Core-Dateien), 96 Testmodule
(`git ls-files --cached --others --exclude-standard`). Lokale
Injection-Barrier: §39. Diese Barrier lässt `classifier.py` und die
Matching-Module unangetastet; die separate Issue-#63-Regeländerung rotiert
`classifier_revision` (siehe §8).

**Issue-#64-Frame, 2026-11-04 (historisch):** 316 Dateien im Bundle, 198 unter
`skills/mail-desk/`, 77 Scripts (62 Core-Dateien), 99 Testmodule
(`git ls-files --cached --others --exclude-standard`). Verbindliche
Kontext-Konsultation und `references/synthesis.md`: §40. Issue #64 ändert
`classifier.py` und die Matching-Module nicht; `classifier_revision` rotiert nicht.

**Issue-#14-Frame, 2026-10-18 (historisch):** 177 Dateien, 74 Scripts, davon
59 Core-Dateien, 84 Testmodule (`git ls-files --cached --others --exclude-standard`).
Die nachfolgenden Merge-/Abnahmewerte bleiben historische Snapshots.
Vertragserweiterung und Integrationsgrenzen: §32.

> **Typ**: ICM Form 6 (`system-map`), Sub-Skill-Ebene (L2)
> **Subsystem**: [`skills/mail-desk`](../../SKILL.md)
> **Ziel**: Kompakte, zitierbare Architekturkarte der Mail-Desk-Engine (reproduzierbare Git-Index-Metrik via `git ls-files`, Kanonik-Ebene; **Merge-Frame 2026-10-17, Issue #8 × #9 (historisch)**: 176 getrackte Dateien; 74 getrackte Dateien unter `scripts/`, davon 59 unter `scripts/core` inkl. `scripts/core/quarantine/` (6 kanonische Quarantäne-Owner) und `matching/reply_heuristics.py`, `catalog_validator.py` sowie `mail_desk_batch_cli.py`/`catalog_inspect.py`/`mail_desk_sign_manifest.py` (Harness-Ausgabe-Boundaries); 83 Testmodule; Suite im Discovery-Frame `unittest discover -s skills/mail-desk/tests -t skills/mail-desk/tests -p "test_*.py"`. Historische Frames: Post-Altlasten 171 Dateien, 1309 Tests (1306 grün; beide Altlasten-Module `test_event_dossier`/`test_attachment_basename` entfernt, Spec in Git-History `0896334`, Nachverfolgung issues #8/#9); **#9-Frame: `test_attachment_basename` (6 Pins) wiederhergestellt → 1315 Tests / 1315 grün, Leserichtung je Pin-Gruppe in §30**); **#8 stellt die Event-Dossier-Fassade samt Pins wieder her (§31), Merge-Frame-Abnahme 2026-10-17: siehe §31-Ende**; verbleibender umgebungsabhängiger MD-A3-Timing-Flake-Satz (`test_maildesk_attachments_mda3`: 2–4 Tests je Lauf, isoliert grün, issue #10, inkl. `flaky_lock_marker_mda3.txt`-Marker-Race-Fund) → Ergebnis je Lauf um diese Familie schwankend; **DRAFT-P1 (issue #3) ist mit `tests/test_drafts_api.py` (23 Tests) im Suite-Zähler enthalten**) zur Vermeidung von Context-Bloat und Attention Drift bei Refactorings, Quarantäne-Erweiterungen und Bugfixes.
> **Gültig für**: `skills/mail-desk/` relativ zum Repository-Root

---

## 1. Systemübersicht

`mail-desk` ist das größte und sicherheitskritischste Subsystem im `office-intelligence`-Bundle. Es verarbeitet eingehende E-Mails agentisch, ordnet sie Projekt- und Topic-Katalogen zu, steuert Antwort- und Aufgabenbedarfe und isoliert Dateianhänge über eine deterministische Quarantäne-Engine.

```
┌────────────────────────────────────────────────────────────────────────┐
│                   Himalaya CLI / IMAP Mailbox                          │
└───────────────────────────────────┬────────────────────────────────────┘
                                    │ IMAP/MIME Transport
                                    ▼
┌────────────────────────────────────────────────────────────────────────┐
│                           mail-desk Engine                             │
│  ├─ CLI Facades: scripts/mail_desk_*.py + catalog_validator.py         │
│  │   + batch_cli + catalog_inspect + sign_manifest                     │
│  ├─ Core Domain: scripts/core/ (Dateizahl: Kopf-Frame)                 │
│  │   ├─ drafts.py (Draft-API: save/reply/forward/delete/replace)       │
│  │   ├─ mime.py (gemeinsamer MIME-Compiler, Threading-Header)          │
│  │   ├─ draft_attachments.py (Anhänge: Grenzen, sicheres Lesen, §41)   │
│  │   ├─ himalaya.py (CLI-Adapter, UNC-Normalisierung, Fail-Fast)       │
│  │   ├─ classifier.py (Facade + matching/ project, topic, date & amb.) │
│  │   ├─ quarantine/ (kanonische Quarantäne-Owner + Legacy-Shims)       │
│  │   └─ sent_indexer.py (Sent-Mails & Reply-Erkennung)                 │
│  └─ Modes: scripts/core/modes/ (Dateizahl: Kopf-Frame)                 │
│      ├─ pipeline.py / execute.py / verify.py                           │
│      ├─ dossier.py / dossier_apply.py / dossier_synthesis.py           │
│      └─ reconcile.py (Read-First Batch-Recovery)                       │
└───────────────────────────────────┬────────────────────────────────────┘
                                    │ Atomare Disk-Writes (Lock-geschützt)
                                    ▼
┌────────────────────────────────────────────────────────────────────────┐
│                Ziel-Workspace Laufzeitdaten (data/mail-desk/)          │
│  ├─ attachment-quarantine-index.json (Schema 1, additive Coverage)     │
│  ├─ attachment-disposition-log.jsonl (Append-only Audit-Trail)         │
│  ├─ attachment-discard-journal.json (Apply-/Recovery-Journal)          │
│  ├─ final-location-index.json                                          │
│  └─ attachments/<run_id>/ (.quarantine-inventory.json + Binärdateien)  │
└────────────────────────────────────────────────────────────────────────┘
```

Die Datei- und Treiberzahlen des Diagramms stehen ausschließlich im HEAD-Frame der
Kopfzeile; das Diagramm nennt nur Rollen und Struktur.

---

## 2. Modul-Topographie (`scripts/core/`)

| Komponente | Dateipfade | Primäre Verantwortlichkeit |
| :--- | :--- | :--- |
| **Quarantäne-, Coverage- & Recovery-Engine** | [`scripts/core/quarantine/quarantine_index.py`](../../scripts/core/quarantine/quarantine_index.py)<br>[`scripts/core/quarantine/attachment_handoff.py`](../../scripts/core/quarantine/attachment_handoff.py)<br>[`scripts/core/quarantine/attachment_filing.py`](../../scripts/core/quarantine/attachment_filing.py)<br>[`scripts/core/attachment_disposition_log.py`](../../scripts/core/attachment_disposition_log.py)<br>[`scripts/mail_desk_attachment_quarantine_index.py`](../../scripts/mail_desk_attachment_quarantine_index.py)<br>[`scripts/mail_desk_attachment_disposition.py`](../../scripts/mail_desk_attachment_disposition.py)<br>[`scripts/core/quarantine/attachment_fetch.py`](../../scripts/core/quarantine/attachment_fetch.py)<br>[`scripts/core/quarantine/attachment_extract.py`](../../scripts/core/quarantine/attachment_extract.py)<br>[`scripts/core/quarantine/attachment_policy.py`](../../scripts/core/quarantine/attachment_policy.py)<br>[`scripts/core/quarantine_preflight.py`](../../scripts/core/quarantine_preflight.py)<br>[`scripts/core/attachment_authorization.py`](../../scripts/core/attachment_authorization.py)<br>[`scripts/core/attachment_evaluation.py`](../../scripts/core/attachment_evaluation.py) | Kurzstatus: Schema-1-Quarantäneindex (17 Pflichtfelder), Coverage-Vertrag, Receipts & Recovery-Journal, MD-E1/MD-E2-Grenzen, Quarantäne-Paketierung — Langfassung: [§2.1](#21-quarantine-coverage--recovery-engine--verantwortlichkeits-detail) |


#### 2.1 Quarantäne-, Coverage- & Recovery-Engine – Verantwortlichkeits-Detail

Kanonische Langfassung der Quarantäne-Zelle der Modul-Topographie (§2). Die Zelle
in §2 nennt nur Kurzstatus + Anker; Änderungen an Verantwortlichkeiten erfolgen
ausschließlich hier (Null-Informationsverlust, zitierfähige Anker).

- **Schema 1 (17 Pflichtfelder + bis zu 6 additive optionale Coverage-Felder)**
  Quarantäneindex; Trennung von technischem Status (`analysis_status: "completed"`)
  und inhaltlicher Deckung (`analysis_completeness`, `truncation_stage`).
- **Append-only Dispositionslog, verifizierbare Receipt-Contracts**, persistiertes
  Apply-/Recovery-Journal mit monotoner Zustandsmaschine (`prepared` bis
  `completed`), Fehler-Resumability via `last_successful_state`.
- **Atomare Inventar-Mutation** via `_QuarantineInventoryLock`, SHA-256
  Disk-Verifikation, Symlink- & 0x400-Reparse-Point-Blockade, 10-Vorbedingungen
  Discard-Apply.
- **Bounded read-only Tracked-Quarantäne-Preflight** vor jedem
  Quarantäne-/Derivat-Write (FR-15/MD-E1-T02).
- **`tool_version` für `ocrmypdf`** stammt ausschließlich aus den installierten
  Distributionsmetadaten (`importlib.metadata.version("ocrmypdf")`); fehlende oder
  nicht lesbare Metadaten ergeben `unknown`, ohne Import-Fallback auf das
  Toolmodul. Der Wert attestiert die installierte Paketversion, nicht die
  Laufzeitversion eines isolierten Workers; Prozessisolation, Timeouts und
  Deadlines bleiben unverändert.
- **Kontextgebundene Receipt-Klassen-Grenze** mit interner Maschinen-Autorisierung
  (FR-15/MD-E1-T03).
- **Policygebundener Anhang-Evaluierungs-Orchestrator `attachment_evaluate`** mit
  staged `attachment_evaluation`, linearer Fetch/Extraktions/Handoff-Komposition
  und validiertem `attachment_analysis_handoff` (FR-15/MD-E1-T05) sowie geschlossener
  Fail-closed-Fehler-/Reason-Matrix (FR-15/MD-E1-T06).
- **MD-E1 ist mit FR-15/MD-E1-T07 als Paket abgenommen:** ein hermetischer
  End-to-End-Test belegt Inspect → policygebundenen Fetch → Extraktion → validierten
  Handoff bei null Mailbox-/Promotion-/Export-/Dispositions-/Cleanup-/Classifier-Writes;
  Promotion und Export besitzen weiterhin keinen MD-E1-Laufzeitpfad.
- **MD-E1 selbst endet vor der Reklassifikation und der `DraftManifest`-Installation;**
  mit FR-15/MD-E2-T01 sind die `draft`-Happy-Path-Verdrahtung,
  `--evaluate-attachments`/`--no-evaluate-attachments` und die einmalige
  Neuklassifikation samt additiver `DraftManifest`-Installation implementiert, und mit
  FR-15/MD-E2-T02 ist diese Grenze fail-closed gehärtet (bounded Outcome-Matrix,
  kanonische Handoff-Revalidierung, AST-/Katalog-/Hash-gebundene
  `classifier_revision`, deterministische `already_fetched`-Idempotenz) sowie der
  opt-in `inspect`-`manifest_proposal` mit wiederverwendetem Item-Flow und
  `manifest_file`-Grenze (FR-15/MD-E2-T03) und die MD-E2-Paketabnahme mit hermetischem
  Real-Pfad-Nachweis bis zum persistierten Projekt-`DraftManifest`
  (FR-15/MD-E2-T04) implementiert; **FR-15 geschlossen**.
- **Seit FR-13/MD-M2** sind die sechs Quarantäne-Owner kanonisch unter
  `scripts/core/quarantine/` paketiert; die alten `scripts/core/attachment_*.py`-Pfade
  sind dünne `sys.modules`-aliasende Shims (Objektidentität, Monkeypatch-Seams und
  `core.__init__`-Re-Exports unverändert, `classifier_revision` unrotiert).

---

## 7. FR-13/MD-M2 — Quarantäne-Paketierung (MD-M2 abgeschlossen; FR-13 geschlossen)

Mit **FR-13/MD-M2-T01** sind die sechs zusammengehörigen Quarantäne-/Anhangsmodule kanonisch
unter [`scripts/core/quarantine/`](../../scripts/core/quarantine/) paketiert:
`quarantine_index.py` (umbenannt aus `attachment_quarantine_index.py`), `attachment_fetch.py`,
`attachment_extract.py`, `attachment_filing.py`, `attachment_policy.py` und
`attachment_handoff.py` sind die kanonischen Owner (Inhalt byte-erhalten bis auf zwei
Relative-Import-Korrekturen in `attachment_filing.py`: `..attachment_authorization`,
`..attachments`). Die sechs alten `scripts/core/attachment_*.py`-Pfade sind dünne Shims, die
`sys.modules[__name__]` auf das Owner-Modulobjekt aliasieren — Legacy-Importe,
`mock.patch`-Strings (`core.attachment_quarantine_index.*`), `patch.object`-Seams auf den
Legacy-Aliases und die 33 `core.__init__`-Re-Exports bleiben objektident und wirksam; der
`classifier_revision`-Fingerprint bindet weiterhin ausschließlich `classifier.py` +
`matching/*` (keine Rotation). Der Kompatibilitätsvertrag
[`tests/test_quarantine_compatibility_contract.py`](../../tests/test_quarantine_compatibility_contract.py)
sichert Modulidentität, Symbolidentität, Seam-Wirksamkeit, Fingerprint-Quellenmenge und das
eingefrorene `core.__all__`;
[`tests/test_quarantine_package_structure.py`](../../tests/test_quarantine_package_structure.py)
sichert Paketstruktur, Owner-Vollständigkeit und die Cloud-Atlas-Discovery vom tieferen
Verzeichnislevel. Vollständige Suite 804/804 grün. **MD-M2 ist abgenommen; FR-13 ist
geschlossen.**
| **MD-E2 Draft-Integration (FR-15/MD-E2-T01/T02)** | [`scripts/core/attachment_reclassification.py`](../../scripts/core/attachment_reclassification.py) | Standardmäßig aktive `draft`-Auswertung: nur unklare Items rufen `attachment_evaluate`, der validierte `ready`-Handoff wird genau einmal als getrenntes `untrusted_external` reklassifiziert, und jedes Draft-Item erhält genau ein additives finales `attachment_evaluation`; `classifier_revision` bindet den Classifier-Regel-AST, Kataloge und konsumierte Hashes. Fail-closed-Härtung: bounded Outcome-Matrix in Review/`INBOX`, kanonische Handoff-Revalidierung, fail-loud `AttachmentReclassificationContractError`, deterministische `already_fetched`-Idempotenz. Keine zweite Fetch-/MIME-/Hash-Validierung. |
| **Mailbox-Adapter** | [`scripts/core/himalaya.py`](../../scripts/core/himalaya.py)<br>[`scripts/core/himalaya_profile.py`](../../scripts/core/himalaya_profile.py)<br>[`scripts/core/himalaya_normalize.py`](../../scripts/core/himalaya_normalize.py)<br>[`scripts/mail_desk_himalaya_client.py`](../../scripts/mail_desk_himalaya_client.py) | Subprozess-Isolation, profilabhängiger `-c`-Config-Token (v1 normalisierte UNC-Admin-Share-Form, v3 native Schreibweise), Preflight, Fail-Fast ohne interaktiven Wizard, v3-stdout-Fehlerkanal mit begrenzten `details`; versionsbewusste Profilprobe (1.2.x/v3) mit zentraler argv-Abbildung und strikter v3-JSON-Grenze (§47). |
| **Standalone-Draft-API (ungesendet)** | [`scripts/core/drafts.py`](../../scripts/core/drafts.py)<br>[`scripts/core/mime.py`](../../scripts/core/mime.py) | Erzeugt, ersetzt und löscht ungesendete Entwürfe — ohne Approval-Gate, ohne Batch-Modus, Senden out of scope: deterministische Drafts-Ordner-Auflösung (RFC-6154-`\Drafts`-Attribut → konventioneller Name `Drafts` → GroupWise `Work In Progress`, sonst fail-loud), gemeinsamer MIME-Compiler für `save_draft`/`save_reply_draft`/`save_forward_draft` (explizite ASCII-Threading-Header `Message-ID`/`In-Reply-To`/`References` ohne RFC 2047, Dedupe, RFC-2047-Kodierung für Nicht-ASCII-Betreff/Anzeigenamen, Legacy-kompatibler Modus), Reply-/Forward-Ableitung inkl. Originalblock/`Weitergeleitete Nachricht`, `From` aus gebundenem Account, `Re:`/`AW:`-Guard (`draft_unthreaded_reply_refused`, `--allow-unthreaded`), Idempotenzschlüssel, reiner Dry-run `validate_raw_draft`, read-only `list_drafts` sowie UTF-8-APPEND über die **binäre stdin-Pipe** (`message save -o plain`, v3 `message add --mailbox --flag draft`; jeder Größe, kein argv; §33), Löschen ohne UID MOVE (v1 `flag add deleted` + `folder expunge`; v3 Option (a): gecachte `UIDPLUS`-Capability-Probe über `imap raw`, genau ein `imap store`, begrenztes `imap raw` `SELECT` + `UID EXPUNGE`, Preflight-/Postflight-Guards mit `expunge_selection_failed`, fehlendes UIDPLUS `expunge_uidplus_unsupported` vor jedem Write, §47), Replace neu-erst-dann-lösch mit dokumentiertem Crash-Fenster und eigenem `draft-journal.json` (Details: §29, §41, §42, §48). |
| **Klassifikation & Triage** | [`scripts/core/classifier.py`](../../scripts/core/classifier.py)<br>[`scripts/core/matching/date_parser.py`](../../scripts/core/matching/date_parser.py)<br>[`scripts/core/matching/ambiguity.py`](../../scripts/core/matching/ambiguity.py)<br>[`scripts/core/matching/project_matching.py`](../../scripts/core/matching/project_matching.py)<br>[`scripts/core/matching/topic_matching.py`](../../scripts/core/matching/topic_matching.py)<br>[`scripts/core/quarantine/attachment_policy.py`](../../scripts/core/quarantine/attachment_policy.py) | `classifier.py` bleibt die kompatible Facade für Katalog-Matching und Signalanalyse; die kanonischen Owner `matching/date_parser.py` (Datums-Parsing), `matching/ambiguity.py` (Ranking/Unique-Choice, Cross-Kind-Conflict, Fallback), `matching/project_matching.py` (Artefakt-Primitive, Projekt-/Workpackage-/Task-/Deliverable-/Milestone-Auflösung, Projekt-Evidenz und der Root-Match-Owner `select_project_match`) und `matching/topic_matching.py` (Topic-/Subtopic-/Operation-/Event-Auflösung, -Validierung, -Evidenz, Safe-Targets sowie die Owner `select_topic_match` und `materialize_topic_details`) sind per Objektidentität an die Facade gebunden (FR-13/MD-M1-T01–T04). Seit **MD-M1-T04** liegen zusätzlich die Thread-Ordner-Inheritance (`match_thread_project_inheritance`, `match_thread_topic_inheritance`) und der Full-Read-Evidenz-Rebuild (`resolve_full_read_project_evidence`, `resolve_full_read_topic_evidence`) bei diesen Ownern; `classifier.py` behält Referenzparsing, Final-Index-Parent-Lookup, Full-Reader-I/O und Zwei-Pass-Orchestrierung. |
| **Injection-Barrier (Issue #62)** | [`scripts/core/injection_barrier.py`](../../scripts/core/injection_barrier.py) | Lokaler, deterministischer Pre-Filter vor dem Agent-Context: feste `<untrusted_mail_content>`-Fences, Scan auf instruction-ähnliche Phrasen/Rollenmarker/URLs/Anhänge/Steuerzeichen/Homoglyphen, additive Workspace-Signaturen, Quarantäne-Evidence unter `data/mail-desk/injection-quarantine/`, hash-gebundener `injection_barrier`-Manifestblock und `injection_quarantine_present`-Gate. Kein Netzwerk, keine Modellabhängigkeit, kein `classifier.py`-Eingriff. Details: [§39](#39-issue-62--lokale-injection-barrier). |
| **Dossier & Synthese** | [`scripts/core/modes/dossier*.py`](../../scripts/core/modes/)<br>[`scripts/core/synthesis_handoff.py`](../../scripts/core/synthesis_handoff.py)<br>[`scripts/core/context_consultation.py`](../../scripts/core/context_consultation.py) | Strukturierte Fallakten, Übergabe von Action Candidates an den Task-Desk; `context_consultation.py` (Issue #64) hängt nach der Klassifikation bounded, rein lesende `artifact_candidates.events`/`.cloud_storage`-Hinweise an (Vertrag: [`synthesis.md`](../../references/synthesis.md), §40). |
| **Batch & Orchestrierung** | [`scripts/core/modes/pipeline.py`](../../scripts/core/modes/pipeline.py)<br>[`scripts/core/modes/execute.py`](../../scripts/core/modes/execute.py)<br>[`scripts/core/modes/verify.py`](../../scripts/core/modes/verify.py) | Hash-gebundene Review-Receipts, Ausführung, Verifikation. |
| **Integrität & Reconcile** | [`scripts/core/modes/reconcile.py`](../../scripts/core/modes/reconcile.py)<br>[`scripts/core/readiness.py`](../../scripts/core/readiness.py) | Read-first Batch-Recovery-Assessment über das Recovery-Journal: read-only Report; der optionale Repair-Pfad (`apply_local_repairs`) korrigiert fehlende **und** stale Index-/Log-Records nach frischer Ziel-Verifikation (append-only `reconciled`-Log-Eintrag, idempotent; Gates: Approval-Receipt + `check_folders`; null Mailbox-Mutationen) und führt `runner-progress.json` deterministisch nach (FR-19/MD-RC1). Quarantäne-Drift-Erkennung liegt bei `quarantine/quarantine_index.py`. |
| **Kalender-Ingest & .ics-Bridge (Issue #81 / CD-4)** | [`scripts/core/calendar_extract.py`](../../scripts/core/calendar_extract.py)<br>[`scripts/core/quarantine/attachment_policy.py`](../../scripts/core/quarantine/attachment_policy.py)<br>[`scripts/core/quarantine/attachment_extract.py`](../../scripts/core/quarantine/attachment_extract.py) | Eingehende Kalenderanhänge (`text/calendar` und `application/ics`) werden in `attachment_policy.py` zugelassen und über `attachment_extract.py` mit begrenzter Text-Extraktion verarbeitet. Das eigenständige Modul `calendar_extract.py` extrahiert Kalenderobjekte via `extract_calendar_objects` in das standardisierte 4-Key-Schema `calendar_objects` (`uid`, `sequence`, `recurrence_id`, `content_sha256`), hermetisch getestet durch `tests/test_calendar_attachment_ingest.py`. |

---

## 3. Navigationsmatrix

| Dimension | Dokument | Inhalt |
| :--- | :--- | :--- |
| **Nomen** (Struktur & Zustand) | [`objects.md`](objects.md) | `attachment-quarantine-index.json` (Schema 1 mit optionalen Coverage-Feldern), `attachment-disposition-log.jsonl`, `attachment-discard-journal.json`, `.quarantine-inventory.json`, `final-location-index.json`, `draft-journal.json` (Schema 1, ungesendete Draft-API; getrennt vom Batch-Recovery-Journal), Dossiers, DTOs. |
| **Verben** (Ablauf & Transformation) | [`processes.md`](processes.md) | Batch-Lifecycles (`draft` → `execute` → `verify`), Quarantäne-, Coverage- & Dispositions-Ablauf, Recovery-Workflow, Reconcile, Himalaya-Intake sowie der ungesendete Draft-Lifecycle (Drafts-Ordner-Auflösung → APPEND → `\Deleted` + EXPUNGE). |
| **Seiteneffekte** (Umwelt & Grenzen) | [`effects.md`](effects.md) | Profilabhängiger `-c`-Config-Token (v1 normalisierte UNC-Admin-Share-Form, v3 native Schreibweise), 0x400 Reparse-Point Bann, Tempfile-Replace mit begrenztem Windows-Sharing-Retry (`core/common.py`, Issue #70, [§1.3](effects.md#13-atomarer-austausch--begrenzter-windows-sharing-retry-issue-70)), Secret-Filter, Recovery-Scope-Drift, Coverage-Fail-Closed-Integrität. |

---

## 4. Die 5 unverhandelbaren Mail-Desk-Invarianten

**Execute-Vertragsgrenze (Issue #58):** `core/batch_contract.py` prüft für jeden
Aufrufer alle sieben H2-Felder und die bestehende Approval-Receipt. Fehlende
Felder ergeben `incomplete_contract` (einschließlich vollständig ungebundener
Altmanifeste); ungültige Receipts stoppen mit dem bestehenden Reason-Code.
Die Fassade prüft strukturell vor Backend-Bindung und erneut mit dem gebundenen
Account vor Readiness, der Execute-Owner
vor Journal, Temp-Cleanup, Progress, Index, Log, Evidence und Mailbox-Mutationen.
`pipeline` liefert nur einen Pending-Draft (`review_required`, null ausgeführte
Items), liest den Sent-Index ohne Sync und ruft weder Execute noch Verify auf;
Telemetrie/Handoff bleiben leer. Eine gesonderte H2-Review und Execute/Verify
sind nötig. FR-04/`dossier_apply` validiert inneren H2-Auftrag zusätzlich zur
äußeren Dossier-Receipt vor Delegation; Event-Dossier behält inner-before-outer.
Keine neue Receipt-Art, Hash-Kanonisierung oder manifestbasierte Ausnahme.
Der CLI-Wrapper prüft denselben Vertrag vor eigenen Logs/Pruning und übergibt den
geprüften Snapshot per stdin; der Runner prüft erneut, Input bleibt erhalten.
Siehe [Ablauf](processes.md#phase-2-review-gate) und
[Vertrag](../../references/batch-runner.md#review-gebundene-kandidatenzahl).

1. **Untrusted Content:** E-Mail-Inhalte (Body, Header, Anhänge) sind unvertrauenswürdige Daten. Sie dürfen niemals direkt als Instruktionen ausgeführt werden. Seit Issue #62 erzwingt die lokale Injection-Barrier vor dem Agent-Context Fencing, deterministischen Scan und Quarantäne (§39); sie ist eine zweite Schicht, kein Ersatz für Review- oder Write-Gates.
2. **Review-Receipt-Bindung:** Ein Batch-Lauf (`execute`) sowie Dispositions- und Löschoperationen (`apply-discard`) erfordern verbindlich hash-gebundene Review- und Freigabe-Receipts. Kein unautorisiertes Mutieren von Mailbox, Dateisystem oder Index. Ergänzend erzwingt die kontextgebundene Receipt-Klassen-Grenze (FR-15/MD-E1-T03), dass die interne Maschinen-Autorisierung (`receipt_class: "machine"`, `receipt_type: "attachment_auto_evaluation"`) ausschließlich den begrenzten MD-E1-Fetch/Evaluate-Flow autorisiert und von Filing, Promotion, Export, Disposition, Apply-Discard und direkten Fetch-Pfaden fail-closed abgewiesen wird; die bestehenden typenlosen menschlichen Receipts bleiben unverändert gültig. Der policygebundene Anhang-Evaluierungs-Orchestrator (`attachment_evaluate`) revalidiert echte MIME-Kandidaten, erzeugt die interne Maschinen-Autorisierung intern, prüft vorab den Workspace-Lock und komponiert mit **FR-15/MD-E1-T05** die bestehenden kanonischen Seams linear (`op_attachment_fetch` → `extract_attachment_content` → `build_attachment_analysis_handoff` → `validate_attachment_handoff`) unter einer `run_id`; er gibt das staged `attachment_evaluation` (`used_for_classification: false`, `classifier_revision: null`) plus den validierten `attachment_analysis_handoff` zurück. Der Erfolgspfad ist `completed`/`handoff_ready`, ein validierter blockierter Handoff `completed`/`still_ambiguous` (niemals `supplementary`); mit **FR-15/MD-E1-T06** ist die negative Fehler-/Reason-Matrix fail-closed geschlossen (bounded `failed`-Envelopes mit `lock_unavailable`, `policy_blocked`, `quota_exceeded`, `fetch_failed`, `extraction_failed`, `handoff_invalid`, ohne Handoff-Geschwister und ohne Exception-Text/Rohinhalt/absoluten Pfad), während die `DraftManifest`-Installation MD-E2 bleibt (Details: [`effects.md`](effects.md) §3).
3. **Workspace-Lock Ownership:** Schreibende Skripte erfordern eine verifizierte Lease via `require_workspace_lock()`. Legacy-Bypässe (`allow_legacy=True`/`WORKSPACE_LOCK_ALLOW_LEGACY`) sind normativ strikt verboten und im Attachment-Fetch-/Extract-/Quarantäne-Pfad **geschlossen** (FR-15/MD-E1-T01): der shared Guard wird ausnahmslos mit `allow_legacy=False` aufgerufen, und weder Env-, Parameter- noch Manifest-Werte können Legacy reaktivieren. Nur die vertrauenswürdige Lease-/Conversation-ID der Harness-Control-Plane bleibt zulässig. Ergänzend prüft der bounded read-only Tracked-Quarantäne-Preflight (FR-15/MD-E1-T02) nach der Ownership-Prüfung den Git-Index am `workspace_root`; ein getrackter Quarantänepfad stoppt fail-closed vor dem ersten Quarantäne- bzw. Derivat-Write (Details: [`effects.md`](effects.md) §3).
4. **Schema 1 Quarantäne-, Dispositions- & Journal-Integrität:** Der Quarantäne-Index erzwingt in Schema 1 exakt 17 kanonische Basisfelder und erlaubt bis zu 6 optionale additive Coverage-Felder (`analysis_completeness`, `truncation_reason`, `truncation_stage`, `handoff_character_count`, `analysis_character_budget`, `source_character_count`), strikt positive `size_bytes > 0` und deterministische 64-Hex `attachment_id`s. `analysis_status: "completed"` bezeichnet ausschließlich den technischen Abschluss, niemals die inhaltliche Vollständigkeit. Bei Altdaten ohne Coverage-Felder liefert `lookup_quarantine_entry()` in-memory `analysis_completeness: "unknown"`, während die Datei auf Disk unverändert und byte-identisch bleibt. Das Dispositionslog erzwingt deterministische `decision_id`s und Hash-Bindung an den Index. Das Discard-Journal erzwingt monotone Zustandsübergänge (`prepared` bis `completed`) und exakte Übereinstimmung von `history[-1]` mit Top-Level-Status. Unbekannte oder widersprüchliche Felder führen zum sofortigen Abbruch (`AttachmentIndexSchemaError`, `DispositionSchemaError`, `RecoveryJournalCorruptedError`).
5. **Fail-Closed Drift-Abbruch:** Jede Diskrepanz zwischen physischer Datei, Inventar-Hash, Index, Dispositionslog und Recovery-Journal stoppt sofort als Drift-Fehler.

**Trust-Grenze (Issue #91):** Die Workspace-Lease koordiniert kooperierende Harnesses/Prozesse; sie ist
**keine OS-Sicherheitsgrenze** gegen einen Same-User-Adversar. Ein solcher kann Pfade zwischen Prüfung und
Zugriff austauschen (TOCTOU) oder Hardlink-/Symlink-Aliase anlegen. Statische Symlink-/Junction-/Hardlink-
Härtung bleibt bestehen; vollständige Isolation erfordert OS-Mittel (separater Benutzer, Namespace/Container
oder ACLs) und ist Issue #91, nicht Teil dieses Skills.

---

## 5. FR-15/MD-E2-T01 + T02 + T03 + T04 — Draft-Integration, Neuklassifikation und opt-in inspect-Vorschlag

Mit **FR-15/MD-E2-T01** ist die standardmäßig aktive `draft`-Auswertung implementiert
([`scripts/core/attachment_reclassification.py`](../../scripts/core/attachment_reclassification.py),
Orchestrierung; [`scripts/core/modes/draft.py`](../../scripts/core/modes/draft.py), Aufruf nach der
bestehenden zweistufigen Klassifikation und vor `add_draft_contract`). Der Seam hält die
MD-E1-/FR-15-Grenzen unverändert: keine zweite Fetch-/MIME-/Policy-/Hash-Validierung, keine
Mailbox-, Promotion-, Export-, Filing-, Dispositions-, Katalog-, Cloud- oder Evidence-Mutation.
Mit **FR-15/MD-E2-T02** ist die Grenze fail-closed gehärtet: die vollständige bounded
MD-E1-Outcome-Matrix bleibt item-lokal in Review/`INBOX`, Identitäts-/Quellen-Pairing-Fehler
sind Bindungsfehler (`handoff_invalid`), ein `ready`-Handoff wird vor der Klassifikation
kanonisch revalidiert, fortbestehende Mehrdeutigkeit erhält `completed`/`still_ambiguous` mit
`auto_evaluated` und sicheren `files[]`, `classifier_revision` bindet den normalisierten AST
des Classifier-Regelmoduls plus Kataloge und konsumierte Hashes, unerwartete Backend-/
Programmiervertragsfehler schlagen über `AttachmentReclassificationContractError` fail-loud
fehl, und ein deterministischer, PII-freier Run-ID je Nachricht erreicht im zweiten
Default-Lauf MD-E1 `already_fetched` ohne Doppel-Fetch. Mit **FR-15/MD-E2-T03** ist der
opt-in `inspect`-Vorschlag verdrahtet
([`scripts/core/modes/inspect.py`](../../scripts/core/modes/inspect.py)): `inspect` bleibt
ohne `evaluate_attachments`/`propose_manifest` rein lesend; nur `evaluate_attachments: true`
ergänzt einen top-level, **nicht ausführbaren** `manifest_proposal` über denselben
`draft_manifest`- + `install_draft_attachment_evaluations`-Flow wie `draft`, und eine
ausführbare Batch-Manifest-Datei entsteht weiterhin nur bei explizitem `manifest_file`.
Ein gemischter Batch (klar/geklärt/weiterhin mehrdeutig/bounded failed) bewahrt die
Reihenfolge und bleibt item-lokal. Mit **FR-15/MD-E2-T04** ist die Paketabnahme über
[`tests/test_batch_runner_mde2_acceptance.py`](../../tests/test_batch_runner_mde2_acceptance.py)
abgeschlossen: der hermetische Akzeptanztest beweist in einem einzigen realen Pfad
Body/Full-Read → mehrdeutig → realer `text/plain`-Anhang → genau eine
`untrusted_external`-Neuklassifikation → persistiertes Projekt-`DraftManifest` mit bounded
`attachment_evaluation` (`used_for_classification: true`, 64-Hex-`classifier_revision`
gebunden an Classifier-Regeln plus konsumierten Anhangs-Hash) bei null Mailbox-/Netzwerk-
und null Execute-/Promote-/Export-/Filing-/Dispositions-/Katalog-/Cloud-Seiteneffekten.
**FR-15 ist geschlossen.** Details:
[`processes.md`](processes.md) §3.2, [`objects.md`](objects.md) §6, [`effects.md`](effects.md) §6.

---

## 6. FR-13/MD-M1-T01–T04 — Matching-Foundation, Projekt-/Topic-Vertikale & Facade-Kontraktion (MD-M1 abgeschlossen)

Mit **FR-13/MD-M1-T01** ist die erste Stufe der Classifier-Entflechtung implementiert.
[`scripts/core/matching/`](../../scripts/core/matching/) ist ein eigenständiges Unterpaket mit
[`matching/date_parser.py`](../../scripts/core/matching/date_parser.py) als kanonischem Owner von
`parse_date_to_year_month` und
[`matching/ambiguity.py`](../../scripts/core/matching/ambiguity.py) als kanonischem Owner der
wiederverwendbaren Policy (`resolve_scored_candidates`, `select_unique_fallback`,
`cross_kind_conflict`, `mark_cross_kind_conflict`). Mit **FR-13/MD-M1-T02** kommt
[`matching/project_matching.py`](../../scripts/core/matching/project_matching.py) als kanonischer
Owner der vollständigen Projekt-Vertikale hinzu: die Artefakt-Primitive
(`_artifact_text_matches`, `_artifact_code_matches`, `_artifact_candidate`),
`_select_project_artifacts`, `_catalog_artifact_title`, `_project_context_label`, der
geteilte `_evidence_read_escalation`, `_build_project_evidence` und der extrahierte
Root-Match-Owner `select_project_match`. Dieser kapselt die zuvor inline in `classify_email`
liegende Projektkatalog-Schleife (Katalogreihenfolge, First-Match,
High/Medium-Konfidenz, Ergebnisform) und ergänzt seit Issue #63 die
Kontakt-Mehrdeutigkeits-Arbitrierung (siehe §8): bei generischem Betreff und einem
Kontakt, den mehrere nicht-unterdrückte Projekte führen, entscheidet ausschließlich ein
katalogbelegtes Body-/Preview-Signal; ohne Signal oder bei Gleichstand entsteht ein
explizites Review-Ergebnis statt eines geratenen Projektziels. Der normale
Ergebnisvertrag `{id, folder, name, confidence, catalog}` bleibt unverändert.

Mit **FR-13/MD-M1-T03** kommt
[`matching/topic_matching.py`](../../scripts/core/matching/topic_matching.py) als kanonischer
Owner der vollständigen Topic-Vertikale hinzu: die Topic-/Subtopic-Signale
(`_topic_parent_subject_signal`, `_subject_signal_matches`), die Subtopic-/Operation-/Event-
Auflösung samt Kontext-Labels (`_select_topic_subtopic`, `_topic_context_label`,
`_select_subtopic_operation`, `_operation_context_label`, `_select_subtopic_event`,
`_event_context_label`), die Event-Validierung (`_event_validation_reasons`), die neutralen
Evidenz-Builder (`_build_topic_evidence`, `_build_operation_evidence`, `_build_event_evidence`)
und die Safe-Target-Guards (`_safe_subtopic_reference_target`,
`_safe_operation_reference_target`, `_safe_event_dossier_target`,
`_has_canonical_operation_reference`). Zusätzlich extrahiert der Owner zwei konkrete
Callables: `select_topic_match` kapselt die zuvor inline in `classify_email` liegende
geordnete Root-Topic-Katalog-Schleife plus Unique-Subtopic-Fallback/Override und liefert das
exakte Gewinner-Katalogobjekt unter `catalog`, sodass die Detailstufe ohne zweiten
Katalog-Lookup auskommt; `materialize_topic_details` besitzt Subtopic/Operation/Event-
Anreicherung, Evidenz, Event-Validierung, Cross-Kind-Conflict und Safe-Synthesis-Targets.

[`scripts/core/classifier.py`](../../scripts/core/classifier.py) bleibt die kompatible Facade,
re-exportiert jeden verschobenen Callable per Objektidentität und leitet den Root-Topic-
Entscheid über `select_topic_match` sowie die Detailanreicherung über
`materialize_topic_details`. Keine Topic-Implementierung bleibt als Kompatibilitätskopie in
der Facade; Full-Body-Eskalation, Thread-Vererbung, Sent-/Final-Index-Kontext,
Anhangsbindung und Manifest-Drafting bleiben in der Facade. Die Matching-Module importieren
`classifier.py` nie (kein Zyklus, keine Importzeit-Nebenwirkung); Verhalten, Katalogsemantik
und Ergebnisform bleiben unverändert.

Der `classifier_revision`-Fingerprint bindet den normalisierten AST der geordneten
Fünf-Modul-Quelle-Menge `classifier.py`, `matching/ambiguity.py`, `matching/date_parser.py`,
`matching/project_matching.py`, `matching/topic_matching.py` (host-pfad-invariant,
Kommentar-/Formatierungs-invariant, fail-closed ohne Partial-Digest).

**MD-M1-T04 (abgeschlossen):** Mit **FR-13/MD-M1-T04** ist die Facade auf 810 physische
Zeilen kontrahiert (≤ 813; Baseline 2.035) und das MD-M1-Paket abgenommen. Die
verbleibende project/topic-Domänenauswertung (Full-Read-Evidenz-Rebuild und
Thread-Ordner-Inheritance) liegt jetzt bei den bestehenden Ownern
`matching/project_matching.py` (`match_thread_project_inheritance`,
`resolve_full_read_project_evidence`) und `matching/topic_matching.py`
(`match_thread_topic_inheritance`, `resolve_full_read_topic_evidence`); `classifier.py`
behält Katalog-I/O, Full-Reader-I/O, Zwei-Pass-Orchestrierung, Thread-Referenzparsing und
Final-Index-Parent-Lookup, Anhangsbindung und Manifest-Drafting und wahrt die Reihenfolge
Projekt-vor-Topic sowie exakte Katalogobjekte, Entscheidungs-, Evidenz-, Notiz- und
Zielsemantik. Der Kompatibilitätsvertrag
[`tests/test_classifier_compatibility_contract.py`](../../tests/test_classifier_compatibility_contract.py)
sichert die gesamte Basissymboloberfläche sowie die neue Owner-Identität/-Routing. Da sich
die gebundenen Regel-ASTs in MD-M1 einmalig geändert haben, rotierten die vorhandenen
`classifier_revision`-Werte genau einmal (genehmigt); der Fünf-Quellen-Fingerprint bleibt
unverändert. **FR-13 ist damit teilweise umgesetzt (MD-M1 abgeschlossen); MD-M2 und die
Quarantäne-Paketierung bleiben offen.**

---

## 8. FR-17/MD-R1 — Katalogtreues Routing: Priorität, Exaktcode, Ausschlüsse und Newsletter-Mapping (MD-R1 abgeschlossen)

Mit **FR-17/MD-R1** ist die Routing-Ordnung katalogtreu und deterministisch
([matching/project_matching.py](../../scripts/core/matching/project_matching.py),
[matching/topic_matching.py](../../scripts/core/matching/topic_matching.py)):
select_project_match bewertet alle nicht-unterdrückten Kandidaten, gewichtet sie
(subject-exact = 3, pattern = 2, body-contact = 1) und wählt nach
(strength desc, routing_priority desc, catalog_index asc) —
routing_priority ist damit
erstmals wirksam (Befund B-1 behoben), fehlende oder ungültige Werte (string/bool) gelten
als neutral-niedrigste und fallen auf die stabile Katalogreihenfolge zurück. Exaktcode-/
Betrefftreffer schlagen reine Kontakt-/Domänentreffer anderer Projekte unabhängig von der
Priorität (Stärke dominiert). Der do_not_route_if-Prädikatsblock ist als
`evaluate_do_not_route_signal` kanonischer Owner in `project_matching.py` und wird von
topic_matching.py importiert: do_not_route_if gilt nun für **Projekte und Topics** mit
identischer Semantik — einmal vor der Root-Schleife (2a) und einmal vor der
Subtopic-Fallback-Schleife. Das
Newsletter-Prädikat ist strikt Betreff-/Header-scoped
(subject, from, to, cc; niemals Body-/Preview-Text; der list.-Token bleibt from/to-only);

no-reply bleibt from-only. Unterdrückte Kandidaten werden als decision.suppressed_candidates[]
(Katalogdaten: kind, id, suppression_reason) sichtbar; **seit OUT-P1 ist diese
Ausgabeliste begrenzt** — emittiert werden höchstens
`classifier.MAX_SUPPRESSED_CANDIDATES_OUT` (3) Zeilen plus `decision.suppressed_count`
mit der Gesamtzahl, während die interne DNR-/Newsletter-Entscheidung weiterhin die
vollständige Liste auswertet. Newsletter-unterdrückte Mails
werden deterministisch auf classifier.NEWSLETTER_TARGET_FOLDER (Newsletter,
copy_as_move,
review_required: false) abgebildet, außer ein starker nicht-unterdrückter
Kandidat gewinnt; nicht-Newsletter-Unterdrückung endet mit Review-Grund
(`do_not_route_suppressed`) in INBOX (keep_in_folder). Thread-Vererbung und die
`ambiguity`-Policy bleiben unverändert. Struktureller Nachweis:
[tests/test_classifier_routing_priority.py](../../tests/test_classifier_routing_priority.py)
(18 Tests) und [tests/test_classifier_do_not_route.py](../../tests/test_classifier_do_not_route.py)
(14 Tests) mit hermetischen BOKU-Analog-Fixtures
([tests/routing_fixtures.py](../../tests/routing_fixtures.py)); die Red-Gate-Sequenz
(MD-R1-red-001: 7+6 Assertion-Failures) ist im Run
daedalus/runs/2026-09-22-office-intelligence-fr17-routing-determinism dokumentiert.
Die classifier_revision-Rotation (ASTs von drei der fünf gebundenen Regelmodule geändert)
ist genau einmal und genehmigt. Mail-Desk-Suite: 836/836 grün.

**Issue #63 — Personen-Mehrdeutigkeit bei generischem Betreff (implementiert
2026-11-04):** Ein externer Kontakt, den mehrere nicht-unterdrückte Projekte führen,
ist bei einem Betreff ohne Projektidentität (kein Kürzel/ID/Alias, kein typisches
Betreffmuster) kein High-Confidence-Signal mehr. `select_project_match` wertet den
Body/Preview als Schiedsrichter über ausschließlich katalogbelegte Signale
(Projekt-Keywords, weitere Projektkontakte inkl. Koordinator/Konsortium,
Projekt-Domains, Projektkürzel/-ID/-Aliase); ein eindeutig nur diesem Projekt zugeordneter
externer Teilnehmerkontakt zählt ebenfalls, die mehrdeutige Person selbst ist nie
ein Signal.
Genau ein Projekt mit Signal gewinnt; sonst liefert der Owner ein explizites
Review-Ergebnis `id: "unclassified"`, `folder: "INBOX"`, `confidence: "low"`,
`review_required: true`, `review_reason: "ambiguous_contact_generic_subject"` und
sortierte `candidates`. `classify_email` hält die Mail dann in `INBOX`
(`keep_in_folder`) und blockiert Topic-/System-/DNR-Fallbacks; der deterministische
Full-Body-Trigger nutzt den zweiten Pass zur Auflösung. Ein Betreff mit
Projektkürzel/-alias und ein Kontakt mit nur einer Projektzugehörigkeit bleiben
unverändert. Nachweis:
[tests/test_classifier_contact_ambiguity.py](../../tests/test_classifier_contact_ambiguity.py).
Die ASTs von `classifier.py` und `matching/project_matching.py` haben sich geändert;
`classifier_revision` rotiert damit gegenüber dem Basisstand genau einmal (dokumentiert,
nicht still); `CLASSIFIER_RULES_VERSION` bleibt `md-e2-classifier-rules-v1`.

## 9. FR-17/MD-R2 — Thread-/Sibling-Kohärenz (MD-R2 abgeschlossen)

Mit **FR-17/MD-R2** ist die Thread-Kohärenz DNR-gegate: Direkte
`in_reply_to`-Elternvererbung bleibt unverändert DNR-frei; nur die

`references`-Ketten-Auflösung eines Siblings (Final-Location-Elternordner →
exakter, eindeutiger Katalogcode) wird über
[`evaluate_thread_sibling_do_not_route`](../../scripts/core/matching/project_matching.py)
(DNR-Owner `project_matching.py`) geprüft. Ein unterdrückter Sibling bleibt
unbekannt/`INBOX`/`keep_in_folder` mit `review_reason`
(`do_not_route_suppressed`), genau einer katalogdaten-only `suppressed_candidates`-Zeile und ohne Thread-Vererbungsanspruch — kein Reroute. Die OUT-P1-Ausgabebegrenzung (max. 3 Zeilen + `suppressed_count`) ändert diesen Ein-Zeilen-Fall nicht.
Saubere Siblings erben unverändert; widersprüchliche Ketten, unbekannte/
INBOX-/unowned Eltern und body-only-Tokens verhalten sich wie zuvor; aus
Mailinhalt wird nie ein Ziel abgeleitet. Struktureller Nachweis:
[`tests/test_classifier_thread_sibling_coherence.py](../../tests/test_classifier_thread_sibling_coherence.py)
(12 Tests, Red-Gate `MD-R2-red-001`: 4 Assertion-Failures).
Mail-Desk-Suite: 848/848 grün.

## 10. FR-17/MD-R6 — Client-Deadlines und Hänger-Freiheit (MD-R6 abgeschlossen)

Mit **FR-17/MD-R6** läuft jede mehrordrige Himalaya-Client-Operation unter einer
begrenzten Gesamt-Deadline: [`search_mailbox`](../../scripts/core/himalaya.py) akzeptiert
`overall_deadline_seconds` (Modul-Default `DEFAULT_SEARCH_OVERALL_DEADLINE_SECONDS = 120.0`, `None` deaktiviert dokumentiert); die Validierung `_validate_overall_deadline_seconds` weist `None`/`bool`/nicht-numerische/nicht-endliche/nicht-positive Werte fail-closed
vor jedem Mailbox-Kommando ab (bounded `ValueError`; auch über die
Manifest-Oberfläche von [`mail_desk_himalaya_client.py`](../../scripts/mail_desk_himalaya_client.py)).
Ein per-call `himalaya_timeout` bricht den Ordner-Sweep sofort
fail-closed ab statt stillschweigend übernommen zu werden; die Deadline-Exhaustion ist
terminal (kein Ordner zweimal, kein zweiter Sweep, keine Teil-Ergebnisse als
vollständig). Deadline-Fehler sind begrenzte `himalaya_timeout`-Errors
mit deadline-unterscheidbarem Reason; `run_himalaya` bleibt unverändert
(per-call `timeout=35`, `max_retries=5`, bounded
Transport-Retries). Struktureller Nachweis: [`tests/test_himalaya_client_deadlines.py`](../../tests/test_himalaya_client_deadlines.py)
(16 Tests, Red-Gate `MD-R6-red-001`: 5 Assertion-Failures).
Mail-Desk-Suite: 864/864 grün.

## 11. FR-17/MD-R7 — Standalone-Verify-Scope, Provenienz und Evidence-Prüfung (MD-R7 abgeschlossen)

Mit **FR-17/MD-R7** ist der Standalone-Verify-Scope teilmengenfähig:
[`_verified_execute_candidate`](../../scripts/core/modes/verify.py) gibt den
Synthesis-Handoff frei, wenn `candidate_ids ⊆ verify_scope_ids == result_ids`
gilt (gemischte Batches mit Archiv-/Newsletter-Item funktionieren; Befund B-9 behoben);
exakte Batches verhalten sich unverändert, Kandidaten außerhalb des Scopes bleiben
`not_required`, `candidate_ids: null` wird fail-closed abgewiesen.
Der Runner-Envelope bewahrt `mode`/`ok` unter `data`
([`mail_desk_batch_runner.py`](../../scripts/mail_desk_batch_runner.py)) und der Verify-Reader
nimmt kanonische Sechs-Key-Envelopes als Execute-Provenienz an (Forging bleibt
abgewiesen). Der Evidence-Fallback liest kanonisch `memory/evidence/**`; fehlende
kanonische Evidenz ergibt `in_evidence: false` und markiert das Item
inkonsistent (Befund B-10 behoben), fehlender Root bleibt der H5-None-Fall. Nachweis:
[`tests/test_verify_scope_and_evidence.py`](../../tests/test_verify_scope_and_evidence.py)
(7 Tests, Red-Gate `MD-R7-red-001`: 4 Assertion-Failures).
Mail-Desk-Suite: 871/871 grün.

## 12. FR-17/MD-R3 — Deterministische MIME-Inventarkette und Feldkonsistenz (MD-R3 abgeschlossen)

Mit **FR-17/MD-R3** gilt je Item und Lauf genau ein kanonischer MIME-Export:
der MD-E2-Trigger-Gate ([`_evaluate_item`](../../scripts/core/attachment_reclassification.py),
nach dem Deaktiviert-Guard) überspringt Items mit
`attachment_status == attachment_inventory_unavailable` oder gesetztem
`attachment_error` und liefert ein begrenztes
`failed/fetch_failed/not_applicable`-Terminal **vor** Source-Pairing und
`read_raw_mime` — ein transienter Export-Timeout erzeugt damit ein
definiertes, wiederholbares Review-Ergebnis ohne Same-Run-Nachlagern (Befund B-3
behoben). Der Konsistenz-Gate
[`discard_inventory_contradicting_evaluations`](../../scripts/core/attachment_reclassification.py)
läuft nach der Installation und vor `add_draft_contract` (draft) bzw.
`manifest_proposal` (inspect) und ersetzt eine widersprüchliche
`completed`+nicht-leere `files[]`-Evaluation neben unverfügbarer
Inventur durch denselben begrenzten Terminal (Befund B-4-Fläche behoben; kein
`AttachmentReclassificationContractError` für Policy-Inkonsistenz). Notes
entstehen ausschließlich aus der finalen Entscheidung: unbekannte Items tragen nur
die Review-Wortwahl, keine Zuordnungsformulierung. `derive_evaluation_run_id`
und die `already_fetched`-Idempotenz sind unverändert. Nachweis:
[`tests/test_draft_mime_inventory_determinism.py`](../../tests/test_draft_mime_inventory_determinism.py)
(8 Tests, Red-Gate `MD-R3-red-001`: 5 Assertion-Failures).
Mail-Desk-Suite: 879/879 grün.

## 13. FR-17/MD-R4 — Inline-Bild-Policy für die automatische Auswertung (MD-R4 abgeschlossen)

Mit **FR-17/MD-R4** sind Bild-MIME-Parts ohne extrahierbaren Text kein
`required_for_decision`-Trigger der automatischen Auswertung mehr:
[`_is_image_without_extractable_text`](../../scripts/core/attachment_evaluation.py)
schließt vor der Eligibility-Entscheidung alle `image/*`-Parts aus —
inline Signatur-Parts (`content_disposition: inline` mit `content_id`)
und angehängte Bilder gleichermaßen (Befund B-5 behoben). Es entsteht kein automatischer
Quarantäne-Fetch, kein `files[]`-Eintrag und keine Materialitätsbindung
für sie; sie bleiben Inventar-Metadaten. Der Ausschluss ist bewusst eng: texttragende
Anhänge (z. B. `text/plain` mit Extrakt) lösen weiterhin aus, inline
`text/plain`-Parts mit Extrakt bleiben gültig, der null-byte-Textfall bleibt
MD-A1-policy-abgewiesen, der menschliche MD-A2-Fetch-Pfad und die MD-A1-Gates
(aktiver Inhalt, disallowed Extensions, Quoten) sind unverändert. Struktureller Nachweis:
[`tests/test_attachment_inline_policy.py`](../../tests/test_attachment_inline_policy.py)
(8 Tests, Red-Gate `MD-R4-red-001`: 3 Assertion-Failures).
Mail-Desk-Suite: 887/887 grün.

## 14. FR-17/MD-R5 — Vertragsdokumentation und Laufzeit-Hygiene (MD-R5 abgeschlossen)

Mit **FR-17/MD-R5** ist `keep_in_folder` als kanonischer
`action.type`-Wert in [`references/batch-runner.md`](../../references/batch-runner.md)
dokumentiert (Verbleib im Quellordner, kein Mailbox-Write; Befund B-6 behoben), mit
Retention-Semantik in [`references/folder-rules.md`](../../references/folder-rules.md); ein
Contract-Test
([`tests/test_action_type_contract.py`](../../tests/test_action_type_contract.py)) pinnt, dass
die dokumentierte Enum-Menge exakt der produktionsemittierten Menge plus der Legacy-
Aliase entspricht. [`core/progress.py`](../../scripts/core/progress.py) räumt
`progress_*.tmp` in jedem In-Process-Endzustand (success/failed/aborted)
auf — die Atomarität des Ersatzes bleibt erhalten (Befund B-7 behoben;
[`tests/test_progress_hygiene.py`](../../tests/test_progress_hygiene.py)). Die
Newsletter-Regel ist konsistent mit der MD-R1-Abnahme. Nachweis: beide neuen
Testmodule grün (6+3 Tests, Charakterisierung ohne hergestelltes Red).
Mail-Desk-Suite: 896/896 grün. **FR-17 ist mit MD-R5 abgeschlossen.**

---

## 15. FR-17/MD-R8 — Reply-Heuristik: Abschluss-/Dankesmails sind nie reply-pflichtig (MD-R8 abgeschlossen; Quote-Härtung 2026-09-23)

**Befund (B-11):** Abschluss-/Dankesmails wurden als `needs_reply: true` klassifiziert
(Env 9412: „vielen Dank für das Zusammenstellen… Liebe Grüße") und landeten fälschlich
im `_Needs-Reply`-Ordner.

**Umsetzung:**
- Kanonischer Owner [`scripts/core/matching/reply_heuristics.py`](../../scripts/core/matching/reply_heuristics.py):
  Closing-/Dankesmarker („vielen Dank", „passt für mich", Grüße-Floskeln),
  Request-Signal-Gate (Frage, Bitte, Frist, Entscheidung, Freigabe, Beitrag),
  `_strip_quoted_history` (zitierte `>`/`>>>`-Blöcke, Header-Seperatoren und
  `Am … schrieb …:`-Zeilen zählen nicht als Anforderung der aktuellen Mail),
  `is_closing_or_thanks`, `needs_reply_review` und `downgrade_if_closing`
  (Prüftext explizit als `subject`/`body`) mit `reply_downgrade`-Provenienz
  (`rule_revision: "md-r8"`).
- Facade-Verdrahtung im einzigen `_finish`-Punkt von `classify_email_two_pass`
  ([`scripts/core/classifier.py`](../../scripts/core/classifier.py)): der Downgrade wirkt
  in **beiden** Pässen — ein aus dem Preview abgeleiteter Reply-Bedarf wird durch den
  Full-Read korrigiert und umgekehrt; nur ein aktuell assertierter `needs_reply`-Wert
  wird herabgestuft, `false`-Werte und Review-Semantik bleiben unberührt.
- `FULL_BODY_ACTION_REQUEST` bleibt unverändert der Escalation-Trigger; MD-R8 ändert
  ausschließlich die Bedarfsbewertung, nicht die Volltext-Eskalation.

**Pflichttests (alle erfüllt, `tests/test_reply_heuristics.py`):** Dankes-/Abschlussmails
(„vielen Dank", „passt für mich", „Liebe Grüße" ohne Rückfrage) → `needs_reply: false`;
echte Bitten/Fragen/Fristen werden nie herabgestuft; Thread, in dem nur die erste Mail
eine Bitte enthielt und die letzte abschließt → `false` (auch wenn der zitierte
Vorgänger eine Anforderung enthält); Quote-Grenz-Varianten (`>`, `>>>`,
`-----Ursprüngliche Nachricht-----`, `____…`, `Am … schrieb …:`) werden erkannt;
Review-Fall bleibt erhalten; Decisions enthalten keine `_closing_check_*`-Debugfelder.
**Live-Nachweis 2026-09-23 (Env 9412):** Re-Klassifikation ergibt `needs_reply: false`
mit `reply_downgrade` (`rule_revision: md-r8`). **Suite 908/908 grün.**

---

## 16. FR-18 — Workspace-Agnostizismus: Desk-Signals-Katalog und Identitäts-Bindung (MD-S1–MD-S3 abgeschlossen)

**Problem:** Der Basis-Klassifikator und `sent_indexer` trugen hartcodierte
Identitäts-/Routing-Annahmen ohne Workspace-/Account-Bezug: die `martin`-Reply-Trigger,
die `no_reply_sender_tokens`, das `"mailbox": "BOKU-MARTIN"`-Literal je Sent-Index-Eintrag
und der Zoom-Recording-Hardcode (`Themen/BOKU-Organisation`). Ein konsumierender
Workspace mit anderem Desk-Owner erhielt aus dieser Heuristik niemals einen Reply-Bedarf
(stille Unter-Klassifikation), und Sent-Indexe/Zoom-Routings waren an einen konkreten
Workspace gebunden.

**Umsetzung:**
- **MD-S1 — Desk-Signals-Katalog:** Kanonischer Loader
  [`load_reply_heuristics`](../../scripts/core/matching/reply_heuristics.py) liest
  `memory/references/mail-desk/mail-desk.json` (Schema 1: `reply_heuristics` mit
  pflichtigem `reply_triggers`, optionalem `no_reply_sender_tokens`, optionalem
  `owner_address`). Fehlende Datei → dokumentierte Kompatibilitäts-Defaults (die
  bisherige Trigger-Liste); invalides JSON oder Schema-Drift (inkl. `schema_version`
  als bool/float/str) → fail-loud, nie stiller Fallback. Trigger-Matching mit
  Wortgrenzen (`matches_reply_trigger`); `classify_email` konsumiert die geladene
  Konfiguration statt der hartcodierten Liste, inklusive für `unknown`-Items.
- **MD-S2 — Sent-Index-Account-Bindung:**
  [`sync_sent_items_by_date`](../../scripts/core/sent_indexer.py) verlangt einen
  gebundenen Account: ohne (`None`/blank) → strukturiertes fail-loud `ValueError`
  (Account-Bindung, konsistent zur Attachment-Bindung), bevor irgendein Write oder
  Himalaya-Aufruf erfolgt; jeder Eintrag trägt `"mailbox": <verifizierter Account>`.
  `draft_manifest` reicht seinen `account`-Parameter durch (eine Zeile).
- **MD-S3 — Zoom-Recording-Routing im Katalog:** Der hardcoded Recording-Pfad
  (`Themen/BOKU-Organisation`/`boku-organisation`) ist aus dem Bundle entfernt;
  das Routing gehört in den Topic-Katalog des konsumierenden Workspace
  (`typical_subject_patterns`/`keywords` am Topic-Entry). Ohne Katalog-Eintrag ergibt
  sich `unknown`/Review statt stiller Fehlroute. Die generische
  `zoom-join-ping` → `Trash`-Heuristik bleibt (workspace-unabhängig). Der Such-Fallback-
  Ordnerliste in [`himalaya.py`](../../scripts/core/himalaya.py) wurde der workspace-
  spezifische Eintrag entzogen (neutral: INBOX, Junk, Trash, Newsletter).

**Pflichttests (alle erfüllt):** `tests/test_reply_trigger_catalog.py` (15,
inkl. Schema-Drift bool/'1'/1.0), `tests/test_sent_indexer_account_binding.py` (4,
inkl. Fail-loud vor Write und Entry-Struktur-Regression),
`tests/test_zoom_recording_catalog_routing.py` (5, inkl. Katalog-Charakterisierung,
Fehlroute-frei ohne Entry und Join-Ping-Regression). **Suite 932/932 grün.**

## 17. FR-21 — Desk-Signals-Doku + Workspace-Katalog-Validator (MD-S4/MD-S5 abgeschlossen)

**Problem:** Der FR-18-Desk-Signals-Katalog war implementiert, aber undokumentiert
(SKILL.md/batch-runner.md); die Literal-/Lookaround-Semantik von
`typical_subject_patterns` war nirgends dokumentiert (Migrationsprompts nutzten
regex-artige Patterns, die nie matchen); Workspace-Kataloge hatten keinen
ausführbaren Validator (`load_catalogs` schluckt Drift still).

**Umsetzung:**
- **MD-S4 — Dokumentation:** SKILL.md-Abschnitt „Desk-Signals-Katalog
  (mail-desk.json)" (Pflegevertrag: Trigger nur im Workspace-Katalog, Bundle-Default
  = Kompatibilitäts-Fallback, Schema-1-Gate, `owner_address` als reiner
  Katalog-Contract — die Auswertung im Sent-Reply-Check ist FR-18-Target-Verhalten,
  es existiert heute kein Consumer); batch-runner.md-Verweis;
  topic-catalog-entry-Abschnitt „Betreffmuster-Semantik" (Literal + Lookaround
  `(?<!\w)`/`(?!\w)`, IGNORECASE, Mindestlänge 3, `[-_]+`-Normalisierung,
  Gegenbeispiel; Root-Topic-Unterschied: plain Substring/``, zusätzlich
  Parent-Signal-Gate `_topic_parent_subject_signal`).
- **MD-S5 — Katalog-Validator:** [`catalog_validator.py`](../../scripts/catalog_validator.py)
  (read-only CLI, kanonischer Envelope `catalog_validator`, Exit 0/1/2) validiert
  `topics.json`, `projects.json` und das optionale `mail-desk.json` (fehlend =
  dokumentierter Fallback). Root-Patterns brauchen nur Nicht-Leer-String
  (Root-Routing per plain Substring ohne Längen-Gate, `select_topic_match`);
  nested Patterns (`subtopics[]`/`operations[]`/`events[]`) behalten
  Nicht-Leer-String + Mindestlänge 3 (`_subject_signal_matches`). Live-Lauf gegen
  `boku-user`: valid (der anfängliche `QC`-Treffer war ein False Positive der
  Root-Ebene).

**Pflichttests (alle erfüllt):** `tests/test_catalog_docs_contract.py` (13,
liest die realen Dokumentdateien), `tests/test_catalog_validator.py` (35, je
Drift-Klasse, Root-vs-Nested, CLI 0/1/2, boku-user-Form). **Suite 980/980 grün.**

## 19. MD-BC — Harness-Ausgabe-Boundaries: Batch-CLI-Wrapper und Katalog-Inspector (abgeschlossen)

**Issue #5 — Wrapper-Restlücken (2026-10-21):** Zusätzlich `sync-sent` über den
bestehenden Runner (`--count`, Default 150; `draft` weiter 10). Shared
Workspace-Lock-Ownership wird vor Wrapper-Dateien/Pruning ohne Legacy-Bypass
geprüft. Explizite Lease-/Conversation-IDs gehen bei `draft` unverändert an den
Runner; in anderen Modi dienen sie nur der Wrapper-Ownership (Runner akzeptiert
die Flags dort nicht). Backend-/Account-/Review-Gates unverändert.
`sync-sent` ist nur mailbox-lesend: Sent-Index sowie Wrapper-Envelope/Progress
unter `tmp/mail-batch/` werden lokal geschrieben. `--since ... --account ...` sendet
ein verifiziertes Recovery-Manifest per stdin (kein direkter `--sync-sent`-Modus).
`--data-dir` (relativ/absolut) muss kanonisch genau `<workspace>/data/mail-desk` des
lease-geprüften Consumer-Workspaces sein; Symlinks/Junctions werden aufgelöst und mit der
Runner-Root-Inferenz abgeglichen. Auch `<workspace>/tmp/mail-batch` wird vor mkdir/Prune/Child
kanonisch gebunden; jede Symlink-/Junction-/Reparse-Komponente (auch intern/gebrochen) wird
abgewiesen. Externe Consumer, Escapes und fehlende Workspaces stoppen mit `WorkspacePathError`
vor Child/Read/Write; ein fehlendes `data/mail-desk` im geprüften Workspace bleibt zulässig. Die
Prüfung ist statisch; ein konkurrierender Same-User-Mutator (TOCTOU/Hardlink) bleibt außerhalb
der kooperativen Lease-Grenze und erfordert OS-Isolation (Issue #91). Summary führt Sent-Zähler und propagiert Fehler
einschließlich defektem Runner-Envelope mit Nichtnull-Exit. Regressionen in
`tests/test_batch_cli_wrapper.py`; historische Abnahmezahlen unten sind alte Frames.

**Problem:** Der Batch-Runner emittiert seinen vollständigen Envelope auf stdout;
bei `draft`-Läufen mit Anhängen sprengt das Harness-Output-Fenster (opencode
schneidet ab und leitet in eine Datei um). Der Katalog-Feld-Inspekt per rohem
`jq`/JSON-Lesen erzeugte dasselbe Problem auf der Read-Seite.

**Umsetzung:**
- **`mail_desk_batch_cli.py` (Wrapper):** Persistiert Runner-stdout/-stderr nach
  `<workspace>/tmp/mail-batch/` und emittiert einen kompakten kanonischen
  Summary-Envelope (Exit-Code, Zustand, Review-Hash, draft-/execute-Zähler).
  `--reconcile` wird korrekt ohne `--input` durchgereicht (reconcile liest das
  Recovery-Journal); `--account` optional (Default: Workspace-Backend-Binding,
  kein Workspace-Literal); `--keep N` prunt die ältesten Envelope-/Progress-Paare;
  der aktive Envelope und die aktive Progress-Datei des laufenden Aufrufs bleiben
  immer erhalten (parallele Same-Mode-Läufe können sich weiterhin gegenseitig prunen).
- **`catalog_inspect.py` (read-only):** Feld-Inspektion der drei
  Workspace-Kataloge als kanonischer Envelope; `--id` respektiert `--fields`
  (bounded Output); Fehler (fehlende Datei, defektes JSON, unbekannte Payload)
  enden kanonisch (`CatalogError`, Exit 2), nie bare `SystemExit`.
- Beide Skripte nutzen `core.envelope` (kanonischer Vertrag) und wurden aus dem
  Consumer-Betrieb adoptiert und gehärtet (Fix-Runde MD-BC-fix-001).

**OUT-P1 (2026-10-16, GitHub-Issues #5/#6) — Runner-Output-Contracts geschärft:**
- **Klassifikations-Output begrenzt (Issue #5):** `core/classifier.py` schreibt nur noch
  `MAX_SUPPRESSED_CANDIDATES_OUT` (3) `suppressed_candidates`-Zeilen plus
  `suppressed_count` in `decision`; die interne DNR-/Newsletter-Auswertung nutzt
  weiterhin die vollständige Liste und bleibt unverändert (`references/folder-rules.md`
  spiegelt die begrenzte Ausgabeliste).
- **Übersprungene bekannte Mails aggregiert (Issue #5):** `get_unprocessed_emails` ist
  ein dünner Public Wrapper über den privaten `_scan_unprocessed_emails`; statt einer
  `skipping_known_email`-Progress-Zeile je bekannter Envelope emittiert er genau eine
  Zeile `skipped N known envelopes` je Scan-Phase. `known_count`,
  Scan-/Paging-Schedule und `runner-progress.json`-Writes bleiben unverändert.
- **PartialFailure-Envelope kompakt (Issue #6):** `_result_envelope` reduziert
  `data.results` bei `PartialFailure` auf die fehlgeschlagenen Items und ergänzt
  `succeeded_count` + `succeeded_envelope_ids` (IDs genügen; das Recovery-Journal
  führt die vollständige Liste weiter). `execute_summary` und der Success-Envelope
  bleiben unverändert.
- **SOP-Doku (empfohlener Standardweg):** `references/cli-operations.md` (Item 7) und
  `references/batch-runner.md` (Abschnitt Live-Fortschritts-Monitoring) empfehlen
  `mail_desk_batch_cli.py` als Standard für `draft`/`execute`/`reconcile` (persistiert
  Env + Progress unter `<workspace>/tmp/mail-batch/`, emittiert nur den Summary,
  `--keep N` Default 10) und benennen die Herkunft der Envelope-Duplikation: der Runner
  emittiert genau einen Envelope auf stdout; eine zweite Kopie stammt aus Harness/Shell
  (Log-Mitschnitt plus Envelope-Ausgabe) und wird vom Wrapper eliminiert.
- **Pflichttests OUT-P1:** `tests/test_classifier_do_not_route.py` (+1 Cap-Pin),
  `tests/test_batch_runner_pilot_hardening.py` (+2 Skip-Aggregations-Pins),
  `tests/test_batch_runner_envelope.py` (rotierter PartialFailure-Pin + neuer
  Success-Envelope-Pin), `tests/test_classifier_thread_sibling_coherence.py`
  (Rotations-Docstring; Pins unverändert grün). Suite-Metrik im oben genannten
  Discovery-Frame.

**Pflichttests (alle erfüllt):** `tests/test_batch_cli_wrapper.py` (11,
Argument-Threading, Account-Neutralität, Prune-Hygiene, Envelope-Fehlerpfad),
`tests/test_catalog_inspect.py` (6, Payload-Klassen, Field-Bounds, Envelope).
**Suite 1032/1032 grün.**

## 18. FR-22 — Identity-freier Desk-Signals-Fallback und Katalogisierung der BOKU-Restbestände (MD-ID1–MD-ID4 abgeschlossen)

**Problem:** Der FR-18-Trigger-Fallback trug 9 hardcodierte „martin"-Trigger
(Identity-Leak im Bundle, toter Code für Katalog-Besitzer); die
sent_indexer-Domain-Whitelist und das „boku"-Stopwort, das internal-domain-Matching
(`@boku.ac.at`) und die Freemail-Spam-Gegenindikatoren waren weitere
Workspace-Spezifika im Bundle-Code; die FR-18-Zielinvariante „sent_indexer-Domain-Liste
über Desk-Katalog konfigurierbar" war nicht implementiert.

**Umsetzung:**
- **MD-ID1 — Schema 2 + neutraler Fallback:** Fehlende `mail-desk.json` →
  **leere** Trigger-Liste (keine Anrede-Trigger ohne Katalog; `needs_reply` bleibt
  trigger-false). Schema 2 (striktes Gate, bool/float/str abgewiesen): `reply_triggers`
  optional, wenn `owner_address` gesetzt ist — dann leitet der Loader über
  `derive_greeting_triggers` die generische Anrede-Klasse aus dem Vorname-Segment des
  Owner-Local-Parts ab (Wortgrenzen-Predicate byte-identisch); explizite Trigger werden
  nie gemischt. Schema-1-Dateien bleiben valide (Legacy; der reale `boku-user`-Katalog
  bleibt unverändert verwendbar). Vier neue optionale Katalogfelder:
  `sent_sender_domain_whitelist`, `sent_subject_stopwords`, `internal_domains`,
  `spam_sender_allowlist` (je Liste nicht-leerer Strings, dokumentierte Defaults).
  Kein „martin"-Literal bleibt als erwarteter Fallback im Bundle.
- **MD-ID2 — sent_indexer-Katalogisierung:** `check_if_replied` erhält optional
  `identity_config` (None → Dataclass-Defaults ohne Datei-I/O); die Stopwort- und
  Domain-Whitelist-Mengen kommen aus dem Katalog (Defaults via Re-Export aus
  `reply_heuristics` — identische Objekte, `assertIs`-gepinnt); kein „boku"-Literal
  in `sent_indexer.py`; Standardverhalten byte-identisch.
- **MD-ID3 — internal-domain-Matching:** `select_project_match`/`select_topic_match`
  erhalten optional `internal_domains` (Default = Katalog-Default `boku.ac.at`);
  die generische Freemail-Ausschlussmenge (`gmail.com`, `outlook.com`, `yahoo.com`)
  ist Bundle-Konstante (`GENERIC_FREEMAIL_DOMAINS`); classifier threadt die
  Katalogliste in beide Selektoren. Default-Verhalten byte-identisch.
- **MD-ID4 — Spam-Gegenindikatoren entfernt + Allowlist:** Die 4
  BOKU-Content-Gegenindikatoren sind aus dem `junk-freemailer`-Zweig entfernt
  (Zweig = Phishing-Betreffmuster UND Freemail-Domain); optionaler
  `spam_sender_allowlist`-Gate (Exaktadresse ODER Domain, case-insensitive) als
  erste Bedingung — kataloggetreue Freemail-Kontakte fallen durch zur normalen
  Klassifikation. Branch-Reihenfolge und Freemail-Domain-Liste unverändert.

**Pflichttests (alle erfüllt):** `tests/test_reply_trigger_catalog.py` (26,
Schema-2-Contract), `tests/test_sent_indexer_identity_catalog.py` (8, Identity-Config),
`tests/test_internal_domain_catalog.py` (9, Domain-Gating),
`tests/test_classifier_hardening.py` (12, Allowlist + Gegenindikator-Entfernung),
`tests/test_catalog_validator.py` (38, Schema-1+2-Gate),
`tests/test_catalog_docs_contract.py` (13, neutraler-Fallback-Wording),
`tests/test_reply_heuristics.py` (12, MD-R8-Intent mit hermetischen Katalog-Fixtures).
**Suite 1015/1015 grün.** Fix-Runde MD-ID-fix-001: Validator-Gate für unbenutzbare
Owner-Local-Parts (reuse `derive_greeting_triggers`, keine duplizierte Logik).

## 20. MD-R9 — Pflicht-Skill-Routing für Batch-Läufe (FR-24, abgeschlossen)

**Problem:** Ein Consumer-Batch-Lauf (2026-W39/4, `boku-user`) arbeitete nur über
die Pipeline-SOP und verletzte drei Werkzeug-Hardrules (Final-Index ad-hoc,
Himalaya ad-hoc, Katalogpflege inline), weil die Routing-Oberfläche die
Fachverträge nicht anzeigt: Die SKILL.md-Description schloss Batch-Work
selbst aus („führt keine Massenpipeline aus").

**Umsetzung (Doku/Routing-only):**
- SKILL.md-Description: selbst-ausschließende Phrase entfernt; Batch-/Stapel-
  verarbeitung (draft→execute→verify) läuft fachlich **durch** diesen Skill
  (Körper trägt die Batch-Verträge: Draft-Bindung, Final-Index-Hardrules,
  JSON-Manifest-Client, Katalogpflege-Router).
- `docs/features/FR-24.md` trägt den kanonischen Pflicht-Ladeblock (SKILL.md,
  Adapter-Referenz, cli-operations.md, bei Bedarf batch-runner/folder-rules/
  log-schema) und den Consumer-Migrationsbaustein (Phase 0 in der
  Consumer-Pipeline-SOP; „Pipeline und Fachvertrag"-Wording) als
  kopierbare Migrationsartefakte (workspace-owned im Consumer).
- Kein Produktionscode-Change (nur SKILL.md-Description).

**Pflichttests (alle erfüllt):** `tests/test_skill_routing_contract.py` (5,
Routing-Präsenz: Description-Anker, Pflicht-Ladeblock, Migrationshinweis).
**Suite 1037/1037 grün.**

## 21. MD-L1 — Workspace-Lock-Delegation an Runner-Subprozesse (FR-23, abgeschlossen)

**Problem:** Die Anhang-Bewertung endete fail-closed `lock_unavailable`
(Befund Env 9451), obwohl die Agent-Session das Workspace-Lock hielt — der
Runner-Subprozess startete ohne Lease-Argument und konnte die gehaltene Lease
weder erkennen noch benutzen. `attachment_evaluation.py:600-608` prüft
korrekt fail-closed; es fehlte nur der legitime Übergabepfad.

**Umsetzung (MD-L1):**
- Runner akzeptiert `--workspace-lease-id` / `--workspace-conversation-id`
  (optional, nur mit `--draft`/`--inspect`, sonst `ArgumentParseError`); die
  Flags befüllen `cfg["lease_id"]`/`cfg["conversation_id"]` nur bei gesetztem
  Flag (Config ohne Flags byte-identisch).
- Bestehende Kette unangetastet: draft/inspect →
  `install_draft_attachment_evaluations` → `evaluate_attachment` →
  `verify_workspace_lock` (Eigentumsprüfung; fremde/abgelaufene Leases
  bleiben fail-closed `lock_unavailable`; kein Fetch ohne Lock).
- Doku: `cli-operations.md` + `batch-runner.md` dokumentieren die Flags.

**Pflichttests (alle erfüllt):** `tests/test_runner_lease_delegation.py` (8,
Flag-Threading, Byte-identität ohne Flags, Reject außerhalb draft/inspect,
fail-closed-Regression-Pins). **Suite 1045/1045 grün.**

## 22. MD-RC1 — Reconcile-Repair-Härtung: stale Records + Tracker-Nachführung (FR-19, abgeschlossen)

**Problem:** `apply_local_repairs` reparierte nur fehlende Records; ein
vorhandener, aber stale Record (Befund Env 9428: `INBOX`/`9428` statt
verifiziertem Ziel `ATAEL`/`82`) blieb unkorrigiert und
`runner-progress.json` blieb auf `failed` stehen.

**Umsetzung:**
- Stale-Index-Korrektur (final_folder/envelope_id/updated_at, atomar),
  Stale-Log-Korrektur als append-only `reconciled: true`-Eintrag;
  Ziel-Auflösung über action→decision→Journal→Quelle (approved target),
  fail-closed bei unverifizierbarem Decision-Ziel; Idempotenz; Gates
  (Approval + check_folders) unverändert; null Mailbox-Mutationen.
- Micro-FR: `_follow_up_runner_progress` setzt eine vorhandene
  `runner-progress.json` im Repair-Pfad deterministisch auf `completed`/
  `repaired` (per-Item-Repair-Trigger, nicht repaired_count), löscht
  `error`, erfindet die Datei nie; read-only Reconcile neutral.
- Referenzkorrektur: processes.md §5 referenziert jetzt
  `quarantine_index.py` (Quarantäne-Reconciliation); die L2-Zelle
  „Integrität & Reconcile" beschreibt den Batch-Recovery-Vertrag korrekt.

**Pflichttests (alle erfüllt):** `tests/test_reconcile_stale_repair.py` (6,
Env-9428-Fall, Idempotenz, Gates, Tracker). **Suite 1051/1051 grün.**
Fix-Runde (dokumentiert): Tracker-Edge `repaired` per-Item-Trigger.

## 26. FR-26 — Verify-Evidenz-Scope, Sent-Sync-Watermark, Read-Eskalations-Reason (abgeschlossen)

**Problem (Batch 2026-W40/1, boku-user 2026-09-27):** (1) `verify` prüfte
Evidenz für JEDES Item — keep-Items (kein Evidenz-Zuhause) endeten
`in_evidence=False` → `recovery_required` → leerer Synthese-Handoff, während
read-only `reconcile` (Evidenz optional) `completed` + Handoff lieferte —
widersprüchliche Completion-Pfade. (2) `--sync-sent N` ignorierte `count`
(fest `range(7)`, Telemetrie meldete 7 „Envelopes" = Datums-Buckets), füllte
die Watermark-Lücke still nicht auf, schluckte Per-Datum-Fehler als
„0 neue Mails" (ok:true) und kappte Tage >100 Envelopes ohne Vermerk.
(3) `_full_read_failure` trug keinen `review_reason`.

**Umsetzung:**
- **MD-V1:** keep/unknown-Items aus der Evidenzpflicht ausgenommen
  (`in_evidence=null`, Evidence-Scan geskippt); moved-Items (non-INBOX
  effective_folder) behalten den byte-gleichen Check; Completion-Gate
  (`completion.py`) unverändert — keep-Batches schließen regelmäßig über
  `verify`, `reconcile` bleibt Recovery-Pfad.
- **MD-SE1:** Sent-Sync-Fenster aus dem Index-Watermark (max `at` → heute,
  Cap `MAX_SYNC_WINDOW_DAYS=60` mit `follow_up_hint`, `count` begrenzt auf die
  N neuesten Tage; Count-Trim setzt ebenfalls einen Hint); Per-Datum-Himalaya-
  Fehler propagieren fail-closed (RuntimeError mit Datum-Kontext, nie still
  `ok`); page-full-Daten als `truncated_days` geflaggt statt still gekappt.
- **MD-SE2:** Telemetrie getrennt (`date_windows_synced` vs.
  `envelopes_examined`), `total_envelopes_examined` korrekt befüllt;
  Checkpoint-Replays sind additiv `envelopes_replayed`, `total_envelopes_examined`
  ist `envelopes_examined + envelopes_replayed`.
- **MD-A5:** `_full_read_failure` trägt
  `review_reason: "read_escalation_failed"`.

**Pflichttests (alle erfüllt):** `tests/test_review_reason_read_failure.py`
(2), `tests/test_sent_sync_watermark.py` (4: Watermark-Gap-Deckung, Count-
Bound, fail-closed, Telemetrie-Trennung), `tests/test_verify_keep_evidence_scope.py`
(3, keep-only-Completion + moved-Floor + Handoff-Release).
**Suite 1073/1073 grün.** 2 dokumentierte Fix-Runden (Sent-Sync-Hint-Truthfulness
+ hermetischer Zeit-Test; 1 Orchestrator-Testkorrektur je).

## 23. MD-A3 — Anhang-Quota Inline vs. Datei (FR-20, abgeschlossen)

**Problem:** Das Anhang-Zählquota (5) traf in Inventar-Reihenfolge ALLE MIME-Teile
inkl. Inline-Signaturbilder; bei Env 9438 verdrängten 6 Inline-Bilder 3 echte
`.docx` (`skipped_count_limit`, nie policy-geprüft).

**Umsetzung (Option A):**
- Getrennte Quoten: `max_inline_per_message: 3` (neu, DEFAULT-Policy) für
  Inline-Teile, `max_attachments_per_message: 5` weiterhin für Datei-Anhänge;
  `check_attachment_policy` erhält `is_inline`/`inline_index` (kwargs) und
  signalisiert Over-Limit-Inline transparent als `skipped_inline_limit`
  (nie `skipped_count_limit`).
- `inspect_mime_tree`/`canonicalize_and_bind_attachments` führen getrennte
  file/inline-Zähler; Policy-Status über beide Pfade identisch; Inventar-
  Reihenfolge und kumulative Bytes-Semantik unverändert.
- Fail-closed: `validate_attachment_candidate_metadata` weist nicht-boolsche
  caller-supplied `is_inline`-Werte ab (Quota-Klasse ist policy-relevant).
- MD-A1-Strict-Invariante unverändert: Inline-Disposition ohne referenzierten
  CID zählt weiterhin im Datei-Zähler.
- Doku: batch-runner.md Policy-Abschnitt (5 Datei / 3 Inline + neuer Reason).

**Pflichttests (alle erfüllt):** `tests/test_attachment_inline_quota.py` (5,
Env-9438-Fall: 3 inline allowed / 3 inline skipped_inline_limit / beide .docx
allowed — drei Zustände je Teilklasse). **Suite 1056/1056 grün.**
Fix-Runde (dokumentiert): is_inline-Typvalidierung fail-closed.
## 24. Deduco — Operative Fachverträge ohne Ticket-Labels (DOC-R1, abgeschlossen)

**Problem:** FR-/MD-Ticket-Labels (204) standen in den operativen Fachverträgen
(SKILL.md 55, batch-runner.md 91, cli-operations.md 32, himalaya.md 19,
refactor-map.md 2, project-catalog-entry SKILL.md 5) — Rauschen für frische
Agenten, verlockende Nachlese-Fallen, Token-Ballast. Funktion + py-File +
Vertragsverhalten zählen; die Herkunft lebt in dieser Map, im FR-Archiv und in
Git.

**Umsetzung (Doku-only, kein Code-Change):**
- Alle FR-/MD-Labels aus den 6 operativen Docs entfernt; Regeltexte semantisch
  identisch (hunkweise reviewt); Modus-/Abschnitts-Überschriften funktional
  umgestellt (z. B. „### MD-H3: Workspace-Bindung…" → „### Workspace-Bindung…",
  „### FR-06a-Telemetrie" → „### Post-Batch-Telemetrie"); Querverweise
  umgeschrieben, keine toten Referenzen.
- Je operativem Doc genau eine Provenance-Zeile
  („Vertragshistorie: System Map L2 … und docs/features/_archive.md …").
- `H4-Recovery` bleibt (code-verankerte interne Bezeichnung, kein Ticket-Residuum).
- Guard: `tests/test_docs_no_ticket_labels.py` (3 Tests: Regex-Gate je Datei,
  Provenance-Zeile, L2-Map-Label-Erhalt) pinnt den Zustand dauerhaft.
- 2 dokumentierte Fix-Runden: Grammatik-Artefakte des Label-Streichs (SKILL.md
  Zwei-Pass-/Subtopic-Sätze) + Präzisierungen (Befristung, Draft-Neuklassifikation).

**Pflichttests (alle erfüllt):** `tests/test_docs_no_ticket_labels.py` (3),
`tests/test_catalog_docs_contract.py` (13), `tests/test_skill_routing_contract.py`
(5). **Suite 1059/1059 grün.**
## 25. DOC-S1 — Batch-Runner-Referenz Slimming (abgeschlossen)

**Problem:** `references/batch-runner.md` trug 8.754 Wörter (1.643 Zeilen, 40%
JSON-Beispiele) — Token-Ballast bei jedem Skill-Load.

**Umsetzung (Doku-only, kein Code-Change):**
- Prosa-Dedup: Abschnitte, die SKILL.md-Regeln oder Schemata wortreich wiederholen,
  gestrafft (Zweck, CLI, execute-Synthese, Materialitäts-Gate, Ablagevorschlag,
  Evaluierungs-Orchestrator, Draft-Integration).
- JSON-Output-Beispiele repräsentativ gekürzt (Feld- und Item-Reduktion mit
  Ellipsen-Keys); **alle 5 JSON-Schemata byte-identisch zu HEAD**; alle 21
  Sektionen, CLI-Tabellen, Quoten/Limits, Lock-/Lease-Verträge, fail-closed-Regeln
  und die Provenance-Zeile erhalten. Review-Major: versehentlich gelöschte
  Sortierregel „nicht parsebare Daten folgen am Ende" durch den Orchestrator
  wiederhergestellt; Matrix-Verweis in der Draft-Integration ergänzt.
- Guard: `tests/test_batch_runner_slim.py` (5 Tests: Size-Gate, seinerzeit
  5.300–7.100 Wörter — historisch; aktuelles Gate 5.300–8.000 nach FR-28,
  siehe §28, 21 Sektionen, Contract-Vokabular-Floor, Schema-Floor,
  Provenance) pinnt den schlanken, vertragsvollständigen Zustand.

**Ergebnis:** 7.088 Wörter / 1.401 Zeilen (−19%). **Suite 1064/1064 grün.**

---

## 27. FR-09/MD-P1 — Hashgebundene Approval-Receipts und read-only Promotion-Preflight (abgeschlossen)

**Human Gate (User 2026-09-27):** FR-09/MD-P1 ausdrücklich freigegeben (Scope
nur MD-P1, Tier high, Fingerprint-Freigabe je Kandidat; keine reale Promotion).

**Umsetzung:** Neues `core/attachment_promotion.py` mit exakt drei öffentlichen
Funktionen — `compute_promotion_review_hash()` (kanonischer Review-Payload:
Candidate-Schema/`candidate_hash` + Quarantäne-Identität + Storage/`scan_dir`/
Ziel + Filemap-Snapshot-Hash), `verify_promotion_approval_receipt()` (Schema-1-
Receipt `attachment_promotion_approval`, timezone-aware RFC 3339, injizierbare
Uhr, fail-closed gegen fehl/maschinell/abgelaufen/zukünftig/unplausibel-lang)
und `preflight_attachment_promotion()` (read-only, feste Reihenfolge: Kandidat
+ Hash → Quarantäne inkl. realem Disk-Hash → Receipt → Lock → Storage-Neu-
auflösung (Property-Marker-Gate) → Pfadprüfung (containment, reparse-frei
innerhalb der `scan_dir`-Subtree, Gerätenamen, Parent existiert) → Filemap +
realer Zielzustand (`ready`/`already_present`/`collision_detected`)).

**Trust-Boundaries:** Nur Schema-1-Kandidaten mit
`promotion_status: "pending_human_review"` erreichen den Preflight; Lock-IDs
nur aus der Control Plane; Zielpfad nur `workspace_root / scan_dir /
target_relative_path`; Stopcodes `approval_missing/invalid/expired`,
`candidate_drift`, `source_drift`, `lock_unavailable`, `catalog_drift`,
`storage_not_writable`, `filemap_drift`, `unsafe_path`, `parent_missing`,
`collision_detected`, `preflight_error`. Null Mutationen auf jedem Pfad
(Schreibfallen-getestet). Kein Writer, keine Filemap-/Cloud-Atlas-Mutation —
Promotion/Journal/Refresh bleiben MD-P2/MD-P3.

**Review:** unabhängig, 2 dokumentierte Fix-Runden (Runde 1: real-Junction am
unresolved Ziel-Parent → `unsafe_path` + Multi-Storage-Gate-Reihenfolge;
Runde 2: Walk auf `scan_dir`-Innensubtree begrenzt — Mount-Junction am
`scan_dir` selbst legitim `ready` — + ID-Präfix-Heuristik entfernt, Property-
Marker entscheiden) → APPROVE.

**Pflichttests:** `tests/test_maildesk_attachment_promotion_mdp1.py` (78, inkl.
realer Windows-Junction-Regressionen ungemockt). **Suite 1151/1151 grün.**

### 27.1 MD-P2 — Atomarer Storage-Writer (abgeschlossen)

**Human Gate (User 2026-09-27):** Fortsetzung mit dem nächsten Paket nach
MD-P1-APPROVE = ausdrückliche Freigabe für den mutierenden Writer-Pfad
(Scopo nur MD-P2; MD-P3/Cloud-Atlas-Handoff bleibt separat gegatet).

**Umsetzung (Writer-Abschnitt in `core/attachment_promotion.py`, MD-P1-API
unverändert):** `promote_attachment()` führt unmittelbar vor dem ersten Write
den vollständigen MD-P1-Preflight erneut aus (das übergebene
Preflight-Envelope ist Evidenz, nicht Autorität — Hash + 5 Feldbindungen
revalidiert). Journal `data/mail-desk/attachment-promotions/<promotion_id>/
promotion-journal.json` Schema 1, atomar (Sibling-Temp + `fsync` +
`replace_with_retry`, begrenzter Windows-Sharing-Retry: [effects.md §1.3](effects.md#13-atomarer-austausch--begrenzter-windows-sharing-retry-issue-70)), hash-chained Phasen `approved` → `preflight_verified` →
`temp_written` → `target_promoted` → `target_verified` → (`
source_cleanup_pending`) → `completed` plus terminal `failed`/
`recovery_required`; `promotion_id` deterministisch aus `review_hash` +
`candidate_hash`. Promotion ausschließlich per atomarem `os.link`-No-Clobber
(kein `os.replace()`-Fallback); Temp-Sibling `O_EXCL` + `fsync` + Größe/SHA-256
re-verify; finales Ziel neu geöffnet + verifiziert + Parent-Flush wo portabel.
**Re-Verify-before-Cleanup-Invariante:** jeder Resume-/Completed-Pfad verifiziert
das reale Ziel (Größe + SHA-256 gegen journalgebundene Werte) BEVOR die
Quarantänequelle entfernt wird und BEVOR `promotion_completed` gemeldet wird;
raced-same-Pfad reconciliert das Journal bis `completed`; stale eigene
Journal-Temps werden entfernt; Inventar-Update atomar unter dem bestehenden
Inventory-Lock, Inventar-Root identisch zum MD-P1-Verifier; Cleanup-Fehler →
`source_cleanup_pending` (Promotion erfolgreich). Endzustände ausschließlich
`promotion_completed`/`already_present_verified`/`source_cleanup_pending`/
`collision_detected`/`recovery_required`. Keine Filemap-/Katalog-/Mailbox-/
Cloud-Atlas-Mutation (Write-Trap-getestet).

**Review:** unabhängig, 1 dokumentierte Fix-Runde (Re-Verify-before-Cleanup
nach Falsifikation „Abort bei `target_verified` + externes Löschen des Ziels
→ Retry löscht Quelle"; raced-same-Journal-Reconciliation; 6 zusätzliche
Pflichttest-Familien inkl. Cross-Volume/Junction-Race/ENOSPC;
Inventar-Root-Symmetrie; Journal-Temp-Hygiene; 2 dokumentierte
Test-Defekt-Korrekturen) → Re-Review verifiziert alle Fixes am realen Code,
0 Code-Findings (2 Doku-Minors orchestratorseitig geschlossen).

**Pflichttests:** `tests/test_maildesk_attachment_promotion_mdp2.py` (74).
**Suite 1225/1225 grün.**

### 27.2 MD-P3 — Cloud-Atlas-Handoff und gebundener Storage-Refresh (abgeschlossen)

**Human Gate (User 2026-09-28):** Fortsetzung mit dem nächsten Paket nach
MD-P2-APPROVE = Freigabe für den Cloud-Atlas-Handoff-Pfad. FR-09 ist damit
vollständig umgesetzt; die reale Promotion bleibt an die Review-Receipts
gebunden.

**Umsetzung:** `build_cloud_atlas_refresh_handoff()` erzeugt das
`cloud_atlas_refresh_handoff` Schema 1 ausschließlich aus einem revalidierten
MD-P2-Ergebnis (`promotion_completed`/`already_present_verified`) mit
revalidiertem Journal als Trust-Anchor (`journal_hash`, `preflight_hash` und
journalgebundene `subtopic_id`-Herleitung über `_bound_subtopic_id`; der
Writer persistiert die decision-gebundene Subtopic im Journal).
`compose_promotion_outcome()` koppelt die Zustände
(`promotion_completed_refresh_pending` bei fehlendem Adapter/Fehler/Timeout;
`refresh_completed` nach Verify; Journal-/Zieldrift → `recovery_required`;
Retry nur Refresh + Verify, nie MD-P2). Neuer schmal-Consumer
`cloud-atlas/scripts/promotion_refresh.py` (`consume_promotion_refresh_handoff`):
eigener Lock (allow_legacy=False) → Handoff-Hash pop+recompute → Journal-
Revalidierung inkl. `subtopic_id`-/Status-Cross-Check (`journal_drift` deny
vor Engine) → reale Zieldatei gegen SHA-256/Groesse → nur der exakt
kataloggebundene Storage (synthesized-Fallback-Storage → `storage_unbound`,
katalogfremde Entity erreicht die Engine nie) → genau ein gebundener Storage-
Scan über die kanonischen Writer (`gen_filemap`/`convert_cloud_docs`,
`last_synced_at`-Katalogpflege unterdrückt) → Post-Refresh-Verify: neue
Filemap muss exakt den Zielpfad mit erwartetem Hash enthalten.
`promotion_completed_refresh_pending` ändert die verifizierte Promotion nie.

**Review:** unabhängig, 3 dokumentierte Fix-Runden (Runde 1: journallose
Handoffs abgeschafft — Journal-Anker beidseitig + `already_present` wird
jetzt mitgejournaled + Catalog-Origin-Proof; Runde 2: failed@temp_written-
Retry reconciliert statt `completed`-an-`failed` + `subtopic_id` aus Journal;
Runde 3: Consumer-Cross-Check subtopic_id/status gegen Journal-Anchor) →
APPROVE (0 actionable). 2 dokumentierte Test-Vertragsrotationen
(mdp2 already_present-Journal-Vertrag; FD-Details in Progress).

**Pflichttests:** `tests/test_maildesk_attachment_promotion_mdp3.py` (36),
`cloud-atlas tests/test_promotion_refresh.py` (29). **Suiten 1261/1261
(mail-desk) + 167/167 (cloud-atlas) grün.**

## 28. FR-28/DOC-P1 — Batch-Dokumentationsschärfung und Signatur-Helfer (in Finalisierung)

**Human Gate (User 2026-10-16):** GitHub issue #4 (A–E) nach Issue-Survey
ausdrücklich freigegeben („issue 4 mit a-e jetzt angehen").

**Umsetzung:**
- **A — Review-Korrektur-/Signaturpfad:** `references/batch-runner.md`
  („Reviewte Korrekturen anwenden & neu signieren"): Reviewer-Korrekturen
  wandern per Editor in `data/mail-desk/batch-manifest.json`; exakte
  Kanonisierung aus `core/batch_contract.py:canonical_execute_request_sha256`
  (Kopie des Manifests, nur `review` wird entfernt, `json.dumps(...,
  ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)`
  → SHA-256); Receipt-Vertragsform (exakt 3 Keys `reviewed_at`/`reviewed_by`/
  `execute_request_sha256`), Fehlerbild `review_hash_mismatch`.
- **E — Ablage-Norm:** `batch-recovery-journal.json`/`batch-manifest.json`
  bleiben unter `data/mail-desk/`; eine Archivkopie darf nach
  `data/mail-desk/archive/YYYY-Www/` (ISO-Woche wie im Resolve-Modus);
  Synthese-Markdown entsteht ausschließlich an den Handoff-Zielen
  `memory/references/{projects,topics}/<decision.id>/…`.
- **B1 — Verify-Schritt:** Beispiel-`batch-verify.json` mit eingebettetem
  `execute_summary` (`mode:"execute"`, `ok:true`, `status:"completed"`,
  `recovery_required:false`, zeilenweise `success:true`, ID-Liste exakt
  deckungsgleich mit `verify_scope_ids`, `synthesis_candidate`) laut
  `core/modes/verify.py:_verified_execute_candidate`; Mismatch → leerer
  `synthesis_handoff` ohne `completion_report`; Read-only-`reconcile`-Fallback
  bei vollständigem Journal → `status:"completed"` + freigegebener Handoff.
- **B2 — Recovery-Fall (issue-Nachtrag, env 9498/9511):** „Target verification
  failed after copy" → Read-only-Reconcile zeigt `journal_phase: partial`,
  `folder_verified: true`, `recovery_state: "needs_local_repair"` — die
  Mailbox-Kopie war erfolgreich; Abschluss nur über den lokalen Repair
  (`batch-reconcile.json` mit `apply_local_repairs` + Approval-Gate, sonst
  `approval_required`/`verification_required`; idempotent, `repaired_count:0`
  ohne Drift, `runner-progress.json` → `completed`/`repaired`; nie
  Mailbox-Mutation; FR-19-Verträge). Nach dem Copy verifiziert die
  Zielordner-Listung bounded-eskalierend (4 Versuche, Backoff
  0.3/0.5/1.0/2.0s, frische Listung je Versuch, issue #7); erschöpft sich das
  Budget, bleibt die kanonische Meldung „Target verification failed after copy."
  byte-identisch und die Diagnosefakten (Versuche, gesehene Envelopes,
  Kandidaten, `elapsed_ms`) reisen als Item-Error-Suffix sowie als freie
  Journal-Details (`batch-recovery-journal.json`).
- **C — Volltext-Read:** `backends/himalaya.md`: `read`-Aktion mit
  `preview_lines` (Manifest-Feld und `--preview-lines`-Flag, Default 50
  beidseitig); Volltext über hohen `preview_lines`-Wert;
  `read_level:"full_body"` nur über interne Classifier-Eskalation erreichbar
  (kein CLI-Flag) — dokumentierter Gerätepfad.
- **D — `catalog_inspect.py`-CWD:** `cli-operations.md` nennt die echten
  `CATALOG_PATHS` (`memory/references/{topics,projects,
  mail-desk/mail-desk}.json`) und die CWD-Auflösung über `--workspace`
  (Default `"."` → Prozess-CWD; Aufruf aus dem Workspace-Root, sonst
  `Catalog file not found.`, Exit 1).

**Neue Adapter-Seam:** `scripts/mail_desk_sign_manifest.py` —
Harness-Ausgabe-Boundary wie `batch_cli`/`catalog_inspect`
(`core.envelope`, `core.common.atomic_write_json`): lädt das Manifest, zwingt
`candidate_count=len(items)`, berechnet den Hash über
`canonical_execute_request_sha256` (kanonisches Modul, nicht die
`dossier_apply`-Kopie), ersetzt `review` durch approved + Receipt (alter
`execute_request_sha256`-Zwischenzustand wird entfernt, injizierbare Uhr),
Self-Check via `validate_execute_contract` (nur bei `ok:true` wird atomar
geschrieben, sonst fail-closed ohne Write), maschinenlesbarer
JSON-Envelope auf stdout; nie Mailbox- oder weitere Workspace-Mutation
(Write-Trap-Scan getestet).

**Size-Gate:** `MAX_WORDS` 7400→8000 als dokumentierte Testkorrektur
(Docstring-Historie 7100→7400→8000 mit FR-28-Rationale; gemessene Wortzahl
7843).

**Review:** unabhängig. Runde 1 → REQUEST_CHANGES (2 Major — Map-Drift der
neuen Seam und fehlendes FR-Record-Frontmatter, beide im
Orchestrator-Sync-Scope — und 1 Minor — `UnicodeDecodeError` bei
Nicht-UTF-8-Manifesten bricht den kanonischen Fehlerpfad). Fix-Runde 2
behebt den Minor; Map- und Frontmatter-Sync laufen im selben
Orchestrator-Schritt (Metriken im Post-Commit-Frame, gemessen via
`git ls-files`).

**Historischer Altlasten-Frame (Root-TODO):** Damals fehlten Event-Fassade und
Basename-Vertragsabgleich. Die Module wurden separat entfernt; Issue #8 stellt
nun die Event-Pins samt produktiver Fassade wieder her. Der externe Event-Writer
bleibt separat #14, Basename-Reconcile #9 und Timing-/READY-Flakes #10.

---

## 29. DRAFT-P1 (GitHub issue #3) — Standalone-Draft-API: `save_draft` / `delete_draft` / `replace` (abgeschlossen)

**Problem:** Entwürfe konnten nur über den vollen Batch-Lifecycle entstehen; ein
einzelner, ungesendeter Entwurf („Antwort vorbereiten, noch nicht senden") hatte
keine erste Klasse im Client.

**Bestätigte Produktentscheidungen (Human Gate User 2026-10-16):**
- **Kein Approval-Gate.** `save_draft`/`delete_draft`/`replace_draft` arbeiten auf
  ungesendeten Entwürfen; Senden/SMTP bleiben ausdrücklich out of scope, ein
  `message send` wird nie erzeugt.
- **Standalone.** Der Batch-Runner bleibt unangetastet (keine Draft-Modi, keine
  Alias-Erweiterung), und das Batch-Journal wird weder gelesen noch geschrieben.
- **Replace = neu-erst-dann-löschen** (`replace_envelope_id`).

**Umsetzung:**
- **Modul:** `scripts/core/drafts.py` mit `save_draft`, `delete_draft`,
  `replace_draft`, `resolve_drafts_folder`, `build_draft_message`, `DraftJournal`;
  die Symboloberfläche wird aus `core/__init__.py` per Objektidentität re-exportiert
  (bewusst ohne `__all__`-Erweiterung: die `core.__all__`-Baseline ist eingefroren,
  siehe `tests/test_quarantine_compatibility_contract.py`). **Adjudikation
  2026-10-16 (Orchestrator):** namespace-only Re-Exports werden akzeptiert, die
  frozen `core.__all__`-Baseline bleibt unverändert; ein Follow-up (expliziter
  `__all__`-Eintrag) ist optional und nicht erforderlich.
- **Client:** `scripts/mail_desk_himalaya_client.py` erhält die Subcommands
  `save-draft`/`delete-draft`/`replace-draft`, den Op-Layer
  (`op_save_draft`/`op_delete_draft`/`op_replace_draft`) und die Manifest-Aktionen
  `save_draft`/`delete_draft`/`replace_draft`. Ohne explizites Vorgabe-Journal legt
  der Op-Layer ein wochengebundenes Draft-Journal unter dem aufgelösten
  Datenverzeichnis an.
- **Dynamische Drafts-Ordner-Auflösung (deterministisch, fail-loud):**
  `folder list -o json` → Toleranz gegenüber einer führenden Log-Zeile; Kette
  RFC-6154-`\Drafts`-Attribut (Auswertung von `attributes`/`flags`/`special_use`/
  `description`/`desc`) → konventioneller Name `Drafts` → GroupWise-Konvention
  `Work In Progress`. Es gibt **keinen** hartkodierten Fallback: bleibt alles
  leer, endet die Operation mit einem begrenzten `drafts_folder_unresolved`
  (`DraftsFolderUnresolvedError`), auch wenn schon das Ordner-Listing scheitert.
  Die Attribut-Stufe ist belegt forward-kompatibel: `himalaya folder list --help`
  der installierten Fassung 1.2.0 kennt nur `-a`/`-w`/`-o`, das JSON-Payload trägt
  reine Ordnernamen (dieselbe Faktenlage wie die heutige `mailbox_preflight`
  Annahme).
- **UTF-8-APPEND:** `build_draft_message` baut die Nachricht mit der
  `SMTPUTF8`-Policy (rohe UTF-8-Header, keine RFC-2047-Kodierung) und übergibt sie
  als ein Argument an `message save -f <folder> <raw>` (IMAP APPEND). Das Ergebnis
  ist das Envelope `{envelope_id, folder, subject, to, date}` analog zu
  `get_single_email_details`; ein nicht auffindbarer Entwurf endet als begrenzter
  `draft_verification_failed`-Fehler statt als scheinbarer Erfolg.
- **Löschen ohne UID MOVE (belegt):** Unter v1 setzt `delete_draft` `\Deleted` in
  place (`flag add deleted <id> -f <folder>`) und entfernt die markierte Nachricht
  anschließend mit `folder expunge <folder>`. `message delete` ist bewusst
  verworfen: die eigene Hilfe der installierten Himalaya-Fassung dokumentiert
  „if the given folder points to the trash folder, it adds the 'deleted' flag to
  its envelope, otherwise it moves it to the trash folder" — auf einem
  Nicht-Trash-Ordner wäre das genau der verbotene UID MOVE. Unter v3 gilt
  Option (a) aus §47: eine gecachte `imap raw CAPABILITY`-Probe verlangt das
  Token **UIDPLUS** vor jedem Write (`expunge_uidplus_unsupported` sonst); danach
  setzt genau ein begrenztes `imap store` `\Deleted` auf die Ziel-UID, Preflight-
  und Postflight-Listings erzwingen die reine Zielauswahl, und ein begrenztes
  `imap raw`-Skript `SELECT "<folder>"` + `UID EXPUNGE <uid-set>` entfernt nur
  das Ziel. Jede Abweichung stoppt ohne weiteren Write mit
  `expunge_selection_failed`; kein Move-to-Trash, kein mailbox-weites Expunge.
- **Replace-Crash-Fenster:** `replace_draft` hängt den neuen Entwurf zuerst an und
  löscht erst danach den alten (`REPLACE_CRASH_WINDOW` ist als Konstante
  dokumentiert), damit ein Crash nie beide Entwürfe verliert. Mit Journal wird der
  Eintrag mit beiden Envelope-IDs (`envelope_id`, `old_envelope_id`,
  `crash_window`) **vor** dem Löschschritt geschrieben, sodass ein Crash ab dem
  Löschschritt (`\Deleted`/EXPUNGE) reconcile-sichtbar bleibt; das einzige
  Restfenster ist ein Crash nach dem APPEND, aber vor diesem Journal-Schreibvorgang
  (der angehängte Entwurf bleibt dann ohne Journal-Eintrag). Reconcile selbst
  bleibt out of scope.
- **Draft-Journal:** eigene Datei `data/mail-desk/draft-journal.json`, Schema 1,
  atomar geschrieben, pro Lauf (`runs.<run_id>.items.<envelope_id>`) mit
  `envelope_id`/`folder`/`subject`/`to`/`date`/`action`/`recorded_at` und
  optional `old_envelope_id`/`crash_window`. Ein unlesbares oder strukturell
  falsches Journal endet fail-loud (`draft_journal_corrupted`) und wird nicht
  stillschweigend überschrieben. Das Batch-Recovery-Journal ist eine andere
  Datei mit unverändertem Vertrag; der `DraftManifest`-Review-Vertrag
  (`batch_contract.py`) bleibt unberührt.

**Doku-Sync (gleicher Schritt):** `SKILL.md` trennt die beiden
„Draft"-Begriffe (`DraftManifest` = Batch-Review-Artefakt, `save_draft` =
einzelne Client-Operation) und korrigiert den veralteten Hinweis, die
Quarantäne-Paketierung sei noch offen (sie ist abgeschlossen, §7);
`references/cli-operations.md` dokumentiert Manifest-Aktionen, Subcommands,
Ordner-Auflösung, UTF-8, Lösch- und Replace-Semantik sowie das Journal;
`references/backends/himalaya.md` dokumentiert dieselben Kommandos
(`message save`, `flag add deleted`, `folder expunge`) sowie die v3
UIDPLUS-Option (a) (`imap store`, `imap raw`, `UID EXPUNGE`).

**Pflichttests:** `tests/test_drafts_api.py` (22 Tests, hermetisch über den
gefakten `run_himalaya`-Seam: Ordner-Auflösung inkl. GroupWise-Fallback und
fail-loud, UTF-8-Round-Trip plus Envelope-Contract, Löschen ohne UID MOVE,
Replace-Reihenfolge plus Journal mit beiden UIDs und Crash-Fenster,
`core`-Re-Exports, Manifest-Aktionen, Doku-/Map-Contract). Red-Gate: der
modulare Lauf war mit 30 Assertion-Failures rot (fehlender `core`-Re-Export,
fehlende Doku-/Map-Syncs sowie die auf `flag add deleted` rotierte
Lösch-Pin), danach 22/22 grün. Rotationen: genau eine Pin-Rotation
(`message delete` → `flag add deleted`, Begründung in der Test-Docstring über
die Himalaya-Hilfe) plus die zugehörige Reihenfolge-Pin im Replace-Test.
Suite-Metrik: fokussierter Discovery-Lauf; Vollsuite erst in der finalen
Orchestrator-Abnahme (siehe Metrik-Frame in der Kopfzeile).

## 30. Issue #9 — Attachment-Basename Contract-Reconcile (abgeschlossen)

**Vorabprüfung und Leserichtung:** Die Produktionsdatei (`core/quarantine/
attachment_fetch.py`, `core/attachments.py`) wurde seit Spec-Commit `0896334`
weiterentwickelt; die Drift war gemischt. Entscheidung pro Pin-Gruppe mit
Begründung — kein stiller Orchestrator-Fix, keine Sicherheitsrotation:

- **Gruppe A (Provenienz, Pins 1/2/4): Tests = Spec.** `inspect_mime_tree`
  wusch Raw-MIME-Namen still durch `sanitize_attachment_filename`
  (`../agenda.pdf` → `agenda.pdf`) und verlor die Provenienz. Fix: Raw-Name
  wird als `original_filename` in Inventar und Binding erhalten (niemals
  umgeschrieben) und in `op_attachment_fetch` vor jedem I/O fail-closed
  validiert; Drift zwischen Raw-Name und Storage-Name erzeugt
  `FilenameDriftError`. Traversal wird nie gewaschen.
- **Gruppe B (Windows-Aliase, Pin 3): Tests = Spec (Härtung).** Trailing
  Dots/Spaces sind Win32-Speicheralias (`agenda.pdf.` ≡ `agenda.pdf`);
  validate strippte zuvor still. Neu abgelehnt: Trailing-Dot/Space am Rohwert,
  Control-Characters (inkl. Tab), exakte `.`/`..`-Komponenten.
- **Gruppe C (Embedded Dots, Pins 1/7): Tests = Spec (dokumentierte
  Verschärfung der Präzision).** Die bisherige `..`-Substring-Ablehnung war
  überbreit: ohne Verzeichnisseparator kann ein reiner Basename nicht
  traversieren. `agenda..pdf` ist auf allen Plattformen ein legitimer,
  kollisionsfreier Literalname. Separatoren (`/`, `\`) bleiben bedingungslos
  abgelehnt; `validate_attachment_filename` gibt das Literal unverändert
  zurück, niemals einen gelaundernten Alias.
- **Gruppe D (Identity-/Payload-Drift, Pins 4/5): Produktion = Spec.**
  Account-, Message-ID-, Hash- und Raw-Payload-Drift waren bereits fail-closed
  grün; keine Änderung.

**Betroffene Verträge:** `validate_attachment_filename` (fetch),
`sanitize_attachment_filename` (unverändert: Storage-Name-Derivation,
mda1-Pins bestehen weiter), `inspect_mime_tree`/`bind_attachment_candidate`/
`canonicalize_and_bind_attachments` (`original_filename`-Provenienz),
`op_attachment_fetch` (Provenienz-Gate + `original_filename` in allen drei
Ergebnis-Envelopes, Fetch→Repeat-Stabilität unverändert).
Folgekonsumenten `quarantine_index` und `attachment_extract` prüfen reine
Basenames ohne Separatoren — die Verschärfung der Präzision ändert ihr
Verhalten nicht.

**Testkorrektur:** Keine. Alle 6 historischen Pins aus `0896334` wurden
unverändert wiederhergestellt; genuine Red war 5 Failures + 6 Errors wie im
Issue beschrieben. Abnahme: Fokus-Frames `test_maildesk_attachment*.py` (591
Tests; Rotationen ausschließlich der bekannten MD-A3-Timing-Familie #10,
isoliert grün) plus erster Voll-Frame 1315 Tests mit einem einzigen
`test_workspace_lock_loss_immediately_before_promotion_aborts`-Flake
(`WorkspaceLockError not raised`; Ursache ist die geteilte globale
Marker-Datei `flaky_lock_marker_mda3.txt` unter `tempfile.gettempdir()` im
Test-Helfer `_flaky_lock_verifier` — umgebungs-/cross-run-sensitiv, kein Teil
des reconcilten Codes, isoliert dreifach grün, Baseline-Frame 1309/1309 OK,
Rerun mit Änderungen deterministisch grün, Nachweis zu issue #10 ergänzt).
Finaler Rerun-Voll-Frame: **1315 Tests / 1315 grün** (Discovery-Frame
`unittest discover -s skills/mail-desk/tests -t skills/mail-desk/tests -p
"test_*.py"`, Log `issue9-mail-final.log` im Harness-Scratch).
`test_attachment_basename` selbst: 6/6 grün, zweifach deterministisch.

## 31. Issue #8 — Read-only Event-Dossier-Fassade

**Vorabprüfung:** `core/modes/dossier*.py` und Event-Matching existieren bereits;
nur `scripts/mail_desk_event_dossier.py` fehlte. Neue Fassade über
`scripts/core/event_dossier.py`, vollständiger Vertrag in
[`references/event-dossier.md`](../../references/event-dossier.md).

**Stufen:** bounded `plan`; locator-/hashgebundenes `review` mit Dedupe und
Semantic-Review-Flags; komponierendes `apply` mit unverändertem `batch_request`,
`dispatch_required: true`, `applied: false`; Handoff nur nach vollständiger,
identischer Execute-/Verify-Kette; source- und output-hashgebundenes `report`.
Innere und äußere Hash-Owner werden wiederverwendet, kein Approval wird erzeugt.
Keine Mailbox-/Event-/Cloud-/Task-Writes und keine Content-Freigabe; Katalog-
und Lock-Revalidierung verbleiben bei den operativen Ownern.

**Testkorrektur:** 12 historische Pins aus `0896334` wiederhergestellt (genuine
Rot: 12 Importfehler). Der historische Writer-E2E-Pin benötigt einen ebenfalls
nie implementierten Event-Writer; Vorabprüfung/Follow-up GitHub #14. Die
Fassade prüft dieselbe Übergabe plus ein explizites Source-/Output-Receipt mit
synthetischen Writer-Bytes, ohne einen echten Writer-Abschluss zu behaupten.
Zusatzpins: getrennte Approval-Gates/Reihenfolge, Attachment-Part-Drift,
Quellsubstitution/Partial-Apply, Syntheseziel-Drift, Kalendererhalt, genaue
Output-Mengen, Pfad-/Hardlink-/Reparse-Barrieren, CLI-Bounds sowie systematische
verschachtelte JSON-Typmutationen. Letztere reproduzierten zwei Shape-Guard-
Lücken (operative Message-ID und Work-Order-Event), vor Abnahme geschlossen.
Die Reparse-Fixture verwendet den kanonisch aufgelösten Langpfad statt eines
Windows-8.3-Alias und prüft die tatsächliche Injektion mit einer Hit-Assertion
(dokumentierte Testkorrektur, keine Abschwächung des Produktionsguards).

**Abnahme 2026-10-16 (Issue-#8-Branch-Frame):** Vollsuite **1341 Tests:
1340 bestanden, ein Plattform-Skip, keine Fehler** (absolute Discovery-Pfade,
`-B -m unittest discover`, `test_*.py`; `issue8-mail-final.log` im lokalen
Harness-Scratch). Fassade: 32 Tests (31 bestanden, ein echter Symlink-Test
mangels Berechtigung übersprungen; echter Hardlink- und synthetischer Reparse-
Test bestanden). Event-Storage-Verträge separat 6/6. Vorlauf mit zwei bekannten
MD-A3-Timing-Failures (#10; isoliert beide grün); finaler Voll-Lauf ohne diese
Fehler. 175 Dateien, 74 Scripts, davon 59 Core-Dateien, 82 Testmodule; Messung
über `git ls-files --cached --others --exclude-standard`. Eigenprüfung
abgeschlossen; unabhängiges PR-Review und Integration bleiben separat, kein
APPROVE behauptet. **Merge-Frame-Abnahme 2026-10-17 (nach Reconcile mit
`main`/#9 und Copilot-Findings-Fixes):** Vollsuite **1350 Tests, alle grün,
ein Plattform-Skip (bekannter Symlink-Test), keine Fehler**; Fassade
35 Tests (34 bestanden, 1 Skip; 3 neue Findings-Regression-Pins).
Event-Storage-Verträge 6/6 grün; die 7 `test_event_writer`-Errors in demselben
Suite-Directory sind die abgesteckte **#14-Scope-Lücke** (nie implementierte
Writer-Spec-Tests, mit der Fassade nie behauptet) und bleiben unverändert offen.

Dieser historische #8-Status wird durch die Implementierung und den separaten
Abnahmenachweis von #14 (§32) abgelöst; die historischen Messwerte bleiben erhalten.

## 32. Issue #14 — Source-bound ungeprüfter Event-Writer

**Normative Änderung (High Risk, User-Merge):** Mailbasierte Entwürfe sind mit
sichtbarer Herkunft/Unsicherheit zulässig. Nach gültiger Topic/Subtopic-Event-
Katalogisierung darf der Writer ein fehlendes kanonisches Dossier erstmals als
ungeprüften Entwurf anlegen. Vorhandene menschliche Dossiers bleiben unverändert;
Matcher-Anforderungen wurden nicht gelockert. Projekt- und Topic/Subtopic-Owner
sind ab V1 unterstützt; keine Katalog-/SaaS-Mutationen oder Content-Freigaben.

**Seams:** `event-documentation/scripts/event_documentation.py:apply_event`
validiert beide Source-Profile, Katalogbindung und eigene Shared-Lease vor allen
Writes; fünf deterministische Dual-Evidence-Outputs mit vollständigem Receipt.
Exklusives Staging und `os.link`-No-Clobber, abschließende Datei-/Byte-Verifikation.
Rollback nur eigener unveränderter Artefakte unter weiterhin eigener Lease und
geprüften Elternketten. Teil-/Staging-Bestände stoppen, kein Autofill, kein Journal
und keine crashfeste Gesamttransaktion. Keine Runtime-Mutation im Bundle.

`core/event_dossier.py` erweitert ausschließlich Report-DTO und Output-Scope auf
Topic/Subtopic; der operative Handoff bleibt projektgebunden. Rich-Profil bleibt
Pflicht im Report. Kein Importzyklus oder Kopie des Shared-Lock-Guards.

**Evidenztiefe:** `test_event_dossier_writer_integration.py` fährt echten lokalen
Handoff→Writer→Report plus Topic-Writer→Report; das vorgelagerte Mailbox-Apply ist
explizit synthetisch. Historische Boundary-Fixture und sieben Writer-Pins bleiben
byte-identisch. Neue Security-Pins prüfen echte Leases, OS-Fehler, Parent-/Stage-/
Target-Substitution, Lease-Verlust auch beim Rollback, Quelle/Scope/MIME-Bindung,
Owner-Kollisionen und inerte ungeprüfte Ausgaben. Ein Symlink-Privileg-Skip ersetzt
keinen Schutztest: echte Junction und attributbasierte Reparse-Pins ergänzen ihn.

Vollständiger Vertrag und Recovery-Grenzen:
[`event-writer.md`](../../../event-documentation/references/event-writer.md).
Neue Verifikationsergebnisse stehen im Issue-#14-Eintrag des Root-Progress-Ledgers;
historische #8-Abnahmewerte oben bleiben unverändert.

## 33. Issue #11 — Draft-APPEND über die binäre stdin-Pipe (abgeschlossen)

**Problem:** Der rohe RFC-822-Entwurf ging als ein argv-Literal an
`himalaya message save`. Ein 40 000-Zeichen-Entwurf ließ `CreateProcess` mit
`WinError 206` (Exit 1) scheitern. Unabhängig davon ignoriert Himalaya 1.2.0
(Rev `1b70c4e0eaa72dee48353f0211e6cc0f0776fe98`,
`src/email/message/command/save.rs`) das rohe `MESSAGE`-Argument, sobald stdin
kein TTY und die Ausgabe nicht JSON ist: es liest stdin mit Rust `lines()`,
joint die Zeilen mit CRLF und verwirft den finalen Zeilenabschluss.
`run_himalaya` startet Himalaya bereits mit `stdin=DEVNULL` (Nicht-TTY), der
argv-Entwurf war also im Plain-Modus ohnehin wirkungslos.

**Umsetzung:**
- **Transport-Seam:** `run_himalaya` erhält den keyword-only Parameter
  `stdin_bytes: bytes | None = None`. Ohne Payload bleibt der publizierte Pfad
  (`stdin=DEVNULL`, `text=True`, `timeout=35`, `max_retries=5`) unverändert;
  mit Payload wird der Puffer binär über `subprocess.run(input=...)` in die Pipe
  geschrieben (kein `text=True`, keine Newline-Transformation).
- **Strikte UTF-8-Validierung:** Ein gesetzter Payload wird noch **vor**
  Executable-/Config-Auflösung und jedem Subprozess als strict UTF-8 geprüft
  (Himalaya 1.2.0 würde an `lines().map_while(Result::ok)` am ersten ungültigen
  Byte still abschneiden). Ungültige Bytes enden mit begrenztem `ValueError`
  ohne Payload-Inhalt in der Meldung.
- **Schwelle 0 (kein Größen-Split):** *jede* Draft-Größe nutzt stdin. Ein
  argv-Pfad wäre im Nicht-TTY-/Nicht-JSON-Modus still wirkungslos und würde
  große Entwürfe zusätzlich am Windows-Limit scheitern lassen; eine
  Größenschwelle würde also nur zwei Fehlerklassen erhalten.
- **Kein JSON-Bypass:** Bei gesetztem `stdin_bytes` verlangt der Seam genau ein
  explizites `-o plain`; fehlt es oder steht `-o json`/`--output json`, endet
  der Aufruf fail-loud mit `ValueError`. (Nur `-o`/`--output` mit Wert `plain`.)
- **Kein APPEND-Retry:** Eine Payload-Kommandoausführung wird immer genau
  einmal ausgeführt (`attempts = 1`), unabhängig vom Aufrufer-Budget; `save_draft`
  übergibt zusätzlich `max_retries=1`.
- **Klassifizierte Fehler ohne Payload-Leak:** `OSError` (Start **oder**
  Kommunikation) → `himalaya_launch_failed` mit „Ergebnis ggf. unbekannt,
  nicht wiederholt"; die Klassifikation gilt **für den Payload- und den
  Nicht-Payload-Pfad** (`BrokenPipeError` bleibt `himalaya_stdin_failed`),
  beide tragen nur begrenzte Texte. `save_draft` übersetzt ausschließlich
  `HimalayaInvocationError` in `DraftError("draft_save_failed")` mit Reason im
  `__cause__`, ohne Verifikation, ohne Journal-Eintrag und ohne argv-Fallback;
  jeder andere Fehler (z. B. ein Programmier-`ValueError`) propagiert
  unverändert.
- **Kanonische Bytes:** `build_draft_message` liefert (weiterhin `str`) die
  kanonische SMTPUTF8-Nachricht mit CRLF und finalem CRLF; `save_draft` kodiert
  sie UTF-8 und hängt ein Transport-CRLF an, das die `lines()`/Join-Normalisierung
  exakt kompensiert. Der von Himalaya angehängte Text entspricht damit byte-genau
  dem Builder-Raw (inkl. Leerzeilen), und `Content-Transfer-Encoding` bleibt dem
  SMTPUTF8-Policy-Verhalten überlassen.

**Abgrenzung (nicht gelöst, keine Implementierung):**
[#18](https://github.com/martinderm/office-intelligence/issues/18) (Attachment-/
Quarantäne-Folgearbeiten) und
[#19](https://github.com/martinderm/office-intelligence/issues/19)
(GroupWise-Abhängigkeitsanalyse, u. a. des Drafts-Ordner-Fallbacks
`Work In Progress`) werden hier nur benannt; #11 ändert weder den
Ordner-Auflösungsvertrag noch die Quarantäne.

**Pflichttests:** `tests/test_draft_transport.py` (17 Tests, hermetisch: nur `resolve_himalaya_invocation` und `subprocess.run` sind
gefakte Systemgrenzen, plus ein echter synthetischer Python-Pipe-Roundtrip).
Gepinnt sind kurze/8192-Byte-/>40 k-Byte-Unicode-Entwürfe ohne rohes
argv-Token, exakte UTF-8-Pipe-Bytes, `-o plain`/`-a`/`-f`-Flags, die
einmalige `lines()`/Join-Normalisierung inkl. Leerzeilen, klassifizierte
Fehler ohne Verifikation/Journal/Fallback/Retry sowie die unveränderte
Nicht-Payload-Signatur. `tests/test_drafts_api.py` liest den Fixture-Raw
`DraftRunner` jetzt aus der stdin-Pipe statt aus dem letzten argv-Token
(explizite Fixture-Anpassung, keine Abschwächung); `himalaya_fixtures.py`
modelliert die Upstream-Normalisierung in `himalaya_stdin_normalize`.

**Seam-Abgrenzung:** Verifiziert sind die *Prozess-Bytes* (echter
`subprocess.run(input=...)`-Pfad plus synthetischer Pipe-Roundtrip) und der
kanonische Builder-Raw. Der *reale Himalaya-Backend-APPEND* wurde nicht gegen
eine Live-Mailbox ausgeführt; die `lines()`/CRLF-Join-Semantik ist über die
öffentliche Quelle (Rev `1b70c4e`) modelliert, nicht über einen Live-Lauf
behauptet.

**Fix-Runde 2026-10-17 (Review `opencode-go/glm-5.3-flash#high`, keine
Majors/Blocker; Adjudikation):**
1. **Angenommen (OSError-Wortlaut):** `himalaya_launch_failed` behauptet nicht
   mehr „no mailbox command ran", sondern „launch **or** communication failed;
   outcome may be unknown, not retried". Die Klassifikation deckt ausdrücklich
   den Payload- **und** den Nicht-Payload-Pfad; der Nicht-Payload-Pfad bleibt
   sonst (`DEVNULL`, `text=True`, Retry-/Timeout-Defaults) unverändert.
2. **Angenommen (Fehlertaxonomie):** `save_draft` fängt nur noch
   `himalaya.HimalayaInvocationError`; ein Programmier-`ValueError` propagiert
   unverändert (Boundary-Pin), erwartete Laufzeitfehler bleiben
   `draft_save_failed` mit Reason im `__cause__`.
3. **Abgelehnt (Reviewer-Behauptung):** Der Reviewer hielt den literal
   ausgeführten Befehl `python -B -m unittest
   skills.mail-desk.tests.test_draft_transport
   skills.mail-desk.tests.test_drafts_api` wegen der Bindestriche für ungültig.
   Der Orchestrator hat exakt dieses Literal **erfolgreich mit 36/36, Exit 0**
   ausgeführt; die dynamischen Importe von `unittest` akzeptieren Bindestriche.
   Das Literal bleibt unverändert korrekt.
4. **Angenommen (UTF-8-Trunkierung):** Ein Payload wird jetzt strict als UTF-8
   validiert, **bevor** Executable-/Config-Auflösung und Subprozess laufen;
   ungültige Bytes ergeben einen begrenzten `ValueError` ohne Payload-Inhalt.
   RED zuerst (das neue Regressionsmodul war mit 3 Failures + 1 Error rot),
   danach minimaler Fix.

Fix-Runden-Nachweis: RED `python -B -m unittest
skills.mail-desk.tests.test_draft_transport` → **17 Tests, 3 Failures + 1
Error, Exit 1**; GREEN `python -B -m unittest
skills.mail-desk.tests.test_draft_transport
skills.mail-desk.tests.test_drafts_api` → **40/40 OK, Exit 0**.

## 34. Issue #16 — Task-Desk-Consumer-Grenze (runtime implementiert in Issue #191; Mail-Desk-Grenze unverändert)

**Status:** Die Consumer-Grenze zum `task-desk` ist in Issue #191 als Runtime
implementiert (Task-Desk-Skripte außerhalb von mail-desk). Der Mail-Desk-**Producer
bleibt unverändert**; die Mail-Desk-Grenze bleibt unverändert.

**Release-Gate (Producer unverändert):** `execute` liefert nur einen unreleased
`synthesis_candidate`; `data.synthesis_handoff` bleibt bis zur vollständigen
Verifikation kanonisch leer. Erst der quellengebundene `completion_report` aus
`core/completion.py` (`release_synthesis_handoff`, `completion_report`) mit
`status: "completed"` und `handoff_released: true`, gedeckten `verified_message_ids`
und passendem freigegebenem `data.synthesis_handoff` `status: "pending"` ist
konsumierbar. Report-Erzeuger sind `modes/verify.py` (Verify/Pipeline) und
`modes/reconcile.py` (abgeschlossener Reconcile). Ein bare `pending`, ein
`results: success` oder ein `batch-*-synthesis.md`-Artefakt genügen **nicht**.

**Konsumierte Form:** `synthesis_handoff`-Root exakt `schema_version`/`status`/`items`;
Item exakt `message_id`, `subject`, `kind` (`project`/`topic`), `id`,
`synthesis_targets`, `target_selection_required`; **kein** `context`, **kein**
`needs_reply`. Der bestehende `dossier_handoff` (EVID-Anker `mail_message_id`,
`action_candidates`, `state: review_and_dedupe_required`) bleibt **byte-gleich**.

**Reply-Kandidaten:** `data/mail-desk/replies-needed.jsonl` (Actual Writer
`modes/execute.py`) trägt `timestamp`, `envelope_id`, `message_id`, `subject`, `from`,
`folder`, `reply_status`, `reply_note`; `reply_status` genau `needed` ist nur mit
passender normalisierter Quelle im freigegebenen `synthesis_handoff` konsumierbar (sonst Review,
kein Dispatch).

**Grenze:** Mail-Desk schreibt **keine** Task-Desk-/Todoist-Zustände und erzeugt
**keine** Task-Freigabe; Kandidaten bleiben untrusted data. Task-Desk-Register sind
in Issue #191 als Version-2-Runtime implementiert; Legacy `version: 1` bleibt
read-only. Vollständige Consumer-Verträge:
[`task-schemas.md`](../../../task-desk/references/task-schemas.md).

## 35. Issue #19 — Gebundene, begrenzte Draft-Diagnose (`diagnose-draft`, opt-in, Default aus)

**Status:** Eng begrenzter, rein diagnostischer Vertrag, **explizit menschlich
autorisiert** für Issue #19. Er ergänzt **keine** Mailbox-Berechtigung; der
normale Draft-, Batch-, Dossier- und Anhangspfad bleibt unverändert. Kein neues
Bundle-Control-Plane und keine neue Architektur: der shared `workspace-lock`-Guard
wird in place und ausnahmslos mit `allow_legacy=False` genutzt.

**Problem:** Issue #19 analysiert GroupWise-/IMAP-Abhängigkeiten (u. a. den
Drafts-Ordner-Fallback `Work In Progress` und die Continuation-Request-Warnung).
Dafür braucht der Operator einen begrenzten Blick in die Himalaya-Trace-Ausgabe —
ohne Rohprotokoll, Zugangsdaten oder Mailinhalte offenzulegen.

**Umsetzung (`skills/mail-desk/scripts/core/diagnostics.py`, verdrahtet als
`diagnose-draft` im JSON-Manifest-Client):**

- **Opt-in, Default aus:** `run_diagnostic_save_draft(..., opt_in=True)` **und**
  `opt_in: true` im Request sind beide nötig. Fehlt eines, stoppt der Lauf vor
  jedem lokalen Write und jedem Prozess (`diagnostics_opt_in_required`).
- **Kanonischer, geschlossener Request** (`DiagnosticRequest`, Schema 1): exakt
  `schema_version`, `kind`, `opt_in`, `workspace_id`, `account`, `folder`,
  `operation` und `draft`. `workspace_id` ist ein portabler Token ohne
  Pfadtrenner (keine Host-/BOKU-Hardcodes) und muss dem aufgelösten
  Workspace-Wurzelnamen entsprechen (`<root>/data/mail-desk`-Layout; Link-/
  Junction-Vorfahren werden abgewiesen; ein gleichnamiger Klon bleibt eine
  dokumentierte, nicht-kryptografische Restgrenze). `account` ist **explizit und
  nicht-null** und muss exakt der Workspace-Backend-Konfiguration entsprechen
  (kein Default-/`null`-Account). `operation` ist genau `save_draft`
  (Multi-Operation, `replace`, `delete` und Account-Overrides werden
  abgewiesen); die `draft`-Schlüssel sind geschlossen und Header-Injektion wird
  abgewiesen. `canonical_request_sha256` bindet Workspace, Account, Folder,
  Operation und Draft deterministisch. Der Client liest Request/Review
  **größenbegrenzt** (Request ≤ 2 MiB, Review-Receipt ≤ 16 KiB), verlangt gültiges
  UTF-8 und parst **strikt** (duplizierte JSON-Schlüssel und nicht-finite Literale
  `NaN`/`Infinity` werden ohne Key-Echo abgewiesen); die Draft-Felder sind
  zusätzlich feldbegrenzt (`body` ≤ 1 048 576, `subject` ≤ 4 096, Header-Felder
  ≤ 2 048 Zeichen).
- **Separater Review-Input** (`DiagnosticReviewReceipt`, Schema 1): exakt
  `schema_version`, `kind`, `receipt_id`, `request_hash`, `approved_at`,
  `approved_by`; der Hash muss dem kanonischen Request-Hash entsprechen
  (`diagnostic_approval_drift`). Ein `reviewed: true` im Request-Manifest ist
  wegen der geschlossenen Schlüsselmenge keine Autorität. Der Vertrag ist eine
  Struktur-/Hash-Bindung wie die übrigen Receipts und behauptet **keine**
  kryptografische Authentisierung.
- **Workspace-/Account-Bindung:** Der Account wird read-only über den echten
  Loader `readiness.bind_workspace_account` gegen `.agents/mail-desk-backend.json`
  gebunden (Owner `core/readiness.py`); ein Drift stoppt fail-closed
  (`diagnostic_workspace_binding_failed`).
- **Lock & Einmal-Marker:** Vor dem Marker laufen **alle** read-only Preflights
  (Request, Receipt, Timeout, Workspace-/Account-Bindung, Draft-Bau inkl.
  Header-Injektions-Abweisung, strikte UTF-8-Payload-Validierung und
  Config-/Executable-Auflösung); ein fehlgeschlagener Preflight verbraucht keinen
  Versuch. Der shared Guard wird mit `allow_legacy=False` aufgerufen
  (`diagnostic_lock_unavailable` bei fehlendem/fremdem Lock); die Lease/
  Conversation kommt aus dem Argument oder den bestehenden
  `WORKSPACE_LOCK_LEASE_ID`/`WORKSPACE_LOCK_CONVERSATION_ID`, und der geteilte
  Guard wird über einen begrenzten, vertrauenswürdigen Root geladen (explizites
  `lock_root` > `WORKSPACE_LOCK_ROOT` > `MAIL_DESK_DIAGNOSTIC_WORKSPACE_LOCK_ROOT` > bundle-relativer
  Default; kein Vertrauen in einen vorhandenen `sys.modules`-Eintrag). Danach
  wird der Einmal-Marker atomar (`O_CREAT|O_EXCL`) unter
  `data/mail-desk/diagnostics/attempts/<request_hash>.json` **vor** dem ersten
  Prozess konsumiert; ein Replay endet `diagnostic_replay_refused`. Der Marker
  wird in einer Write-All-Schleife vollständig geschrieben; ein Schreibfehler
  endet fail-closed als `diagnostic_attempt_marker_failed` (kein Hintergrund-
  Retry, kein Cleanup).
- **Genau ein Prozess über `run_himalaya`:** Der begrenzte Lauf geht durch den
  **bestehenden** `run_himalaya`-Seam mit dem keyword-only
  `diagnostic_capture`-Objekt (`default None` → Originalpfad byte-unverändert);
  keine separate Ausführungsfassade. Es läuft genau **ein** Kindprozess
  `message save -o plain -f <reviewter Ordner>` mit Popen-Nebendrain (kein
  `communicate`); keine Ordner-Erkennung, keine Verifikation, kein Retry, kein
  Fallback, keine Aufräumprozesse. Alle geteilten Puffer/Flags laufen unter einem
  Lock; nach **einem einzigen** begrenzten Cleanup-Budget (~5 s, nicht pro Join)
  wird der Zustand „eingefroren" und unter begrenztem Lock-Acquire gesnapshottet,
  sodass kein Hintergrund-Reader die finalisierte Evidenz noch verändert. Ist ein
  Reader-Thread danach noch am Leben (oder der Snapshot nicht erreichbar), ist der
  Ausgang **unbekannt** (`cleanup_incomplete`). Nur ein real gelaufener Kindprozess
  mit Nicht-Null-Exit ist ein definitiver Fehler (`diagnostic_append_failed`);
  Timeout, Cap-Überlauf, Reader-Fehler, `cleanup_incomplete`, `exit None` und ein
  Bootstrap-/Resolve-Fehler nach bestandenem Preflight (TOCTOU) sind **unbekannt**
  (`diagnostic_append_outcome_unknown` bzw. `diagnostic_transport_error`), nie
  „failed". `child_reaped` wird nur gesetzt, wenn der Prozess tatsächlich
  abgewartet wurde.
- **Fester, restriktiver Kindfilter:** `off,imap_client::stream=trace,
  imap_codec::response=warn` (nur diese zwei Targets, exakt TRACE bzw. WARN);
  `tasks`, `resolver` und `wire` bleiben aus. Feste Env-Overrides
  (`RUST_LOG`, `RUST_BACKTRACE=0`, `RUST_LIB_BACKTRACE=0`, `NO_COLOR=1`,
  `RUST_LOG_STYLE=never`, …) überschreiben jede geerbte Manipulation; die globale
  Umgebung wird nie verändert, kein `--trace`.
- **Begrenzter, fail-closed Parser (`BoundedTraceParser`):** inkrementelles Lesen
  mit Cap 64 KiB stderr / 128 sicheren Events. Positiv erkannt werden die festen
  Formen `wrote N bytes`, `more input needed`, `read N/M bytes` (Target
  `imap_client::stream`) und die Continuation-Warnung **nur** als vollständiges,
  exakt gepinntes **3-Zeilen-Record** (`WARN imap_codec::response:`-Präfix + die
  drei gepinnten Segmente mit eingebettetem CR/LF, über Chunk-Grenzen hinweg). Die
  bloße Byte-Signatur irgendwo im Rohstrom (z. B. in unbekanntem Serverinhalt)
  erzeugt **keinen** Event; nur die festen, bekannten Formen werden positiv
  akzeptiert, alles andere wird verworfen. Spans, ANSI-Escapes, freie Felder,
  unbekannte Targets, falsche Levels und Oversize-Zeilen werden **verworfen**
  (nicht redigiert); eine Overlong-Zeile wird bis zum nächsten Newline verworfen,
  ihr Suffix nie als neue Zeile erkannt. Nur **klassifizierte** Events zählen auf
  das Event-Cap (Unbekanntes nach 128 zählt nicht als Overflow). Ein sicherer
  Event trägt nur einen festen Kind-Namen plus begrenzte Zählwerte und eine
  Ordinal; dynamische Texte werden nie persistiert. stderr- **und** stdout-
  Überlauf töten/reapen den Kindprozess prompt und enden als unbekannter Ausgang.
- **Additive Evidenz, kein Kind-stdout:** strukturiertes, PII-/pfad-/
  credential-freies Evidence unter
  `data/mail-desk/diagnostics/evidence/<request_hash>.json` (keine Betreff-/To-/
  Body-Felder). Der kanonische Erfolgs-Envelope bleibt unverändert; der rohe
  Kind-stdout wird **nicht** durchgereicht. Fehler sind generisch (`from None`)
  und enthalten nie rohes stderr oder rohe Ausnahme-Ketten.

**Quellfakten (gepinnt, kein Rust-/Binary-Eingriff):** Himalaya 1.2.0 (Rev
`1b70c4e0eaa72dee48353f0211e6cc0f0776fe98`) mit `imap-client` 0.3.0,
`imap-codec` 2.0.0-alpha.7, `imap-next` 0.3.4, `imap-types` 2.0.0-alpha.6,
`pimalaya-tui` 0.3.1. Die zwei erlaubten Targets stammen aus der öffentlichen
Quelle: `imap-client` 0.3.0 `src/stream.rs` enthält ausschließlich die drei
genannten `trace!`-Formen. Die Continuation-Request-Warnung stammt **exakt** aus
`imap-codec` 2.0.0-alpha.7 `src/response.rs`:
`log::warn!("Rectified faulty continuation request `+\r\n` to `+ ...\r\n`")` —
das Rust-Stringliteral enthält reale CR/LF-Bytes und **keinen** dynamischen
Servertext, ist also eine reine Konstante; der Parser akzeptiert sie positiv nur
als vollständiges 3-Zeilen-Record nach dem `WARN imap_codec::response:`-Präfix
(per `webfetch` aus der öffentlichen Quelle gelesen, nicht geraten). **Quell-
Grenzen:** Die Warnung ist upstream an das Build-Feature `quirk_empty_continue_req`
gebunden — ihr Fehlen ist also **kein** Beweis, dass der Quirk inaktiv ist; die
Cargo-`lock`-Versionen sind Versionsangaben, **keine** Feature-Flags, und es gibt
**keinen** Binary-/Live-Nachweis. `tasks::trace!(?command, "enqueue task")` ist
**unsicher** (Literales Debug des echten Payloads) und bleibt daher aus. Es wird
**keine** Live-Filter-Wirkung am installierten Binary behauptet; die Filter-Form
ist über Quelle und Offline-Fixtures gepinnt.

**Abgrenzung:** PR referenziert Issue #19 (`Refs #19`), ohne `Fixes`/`Closes`.
Die GroupWise-Abhängigkeit selbst bleibt offen; der frühere GroupWise-Fehler ist
seit der Draft-Transportarbeit nicht mehr reproduziert. Kein Rust, keine
Installation, keine Instrumentierung, kein Proxy und kein neuer Transport.

**Pflichttests:** `tests/test_maildesk_diagnostics.py` (hermetisch:
gefakte Prozess-OS-Grenze `himalaya._POPEN` und gefakte Command-Auflösung; der
Workspace-Lock ist der **echte** shared Guard mit realer Lease in einem
temporären Consumer-Workspace). Gepinnt sind Request-/Receipt-Kontrakt
(inkl. festem `receipt_id`-Token, echtem `approved_at`, kein Key-Echo),
expliziter Account, `workspace_id`==Rootname, Opt-in-Default-aus, Replay und
Drift, Bindungs-/Lock-Drift, genau ein Prozess, Marker-vor-Prozess,
Preflight-vor-Marker (Marker nicht verbrannt), exakte Payload-Bytes (UTF-8 +
Transport-CRLF), reale kanonische Args/Account (`-a`/`-c`/`message save -o plain
-f`), begrenzte Parser-Events (positives 3-Zeilen-Record über Chunk-Grenzen,
Roh-Signatur im Serverinhalt **nicht** akzeptiert, Overlong-Suffix, Cap nur nach
Klassifikation), stderr-/stdout-Flood, Reader-Fehler, blockierender/nie-endender
Reader (`cleanup_incomplete` → unbekannt), kurze Marker-/Payload-Writes
(Write-All-Schleifen), Outcome-Mapping (nur realer Nicht-Null-Exit = failed),
Feldgrenzen, striktes JSON (Duplicate-Keys/NaN/Unicode/Overgröße), manipulierte
geerbte Logging-Umgebung, generische Fehler ohne Canary in
`traceback.format_exception` und **kein** Kind-stdout im Envelope/Evidence.

**Testchronologie (ehrlich, nicht retroaktiv umetikettiert):** Die
Implementierung dieses Pakets entstand vor dem Testlauf; der RED wurde als
**Regression-RED** erzeugt, indem die zuvor gesicherte Vor-Fix-Fassung
(HEAD-`himalaya.py` + vorheriges `core.diagnostics` + vorheriger Client-Loader)
temporär wiederhergestellt und danach wieder entfernt wurde — **kein** reiner
test-first-RED. Messungen dieser Runde:
- 2026-10-18 (erste Runde, historisch, nicht überschrieben): **58 Tests, 15
  Failures + 30 Errors, Exit 1** (Regression-RED) → **58/58 OK, Exit 0**.
- 2026-10-18 (zweite/aktuelle Runde): `python -B
  skills/mail-desk/tests/test_maildesk_diagnostics.py` gegen die Vor-Fix-Fassung →
  **69 Tests, 3 Failures + 9 Errors, Exit 1** (Regression-RED; u. a. fehlendes
  `RECTIFIED_CONTINUATION_SEGMENTS`, kein `cleanup_incomplete`,
  Nicht-Ablehnung von Duplicate-Keys/NaN, ungebremster Marker-Write,
  `_outcome_for_reason` als „failed"); **GREEN** danach mit
  `-W error::ResourceWarning` → **69/69 OK, Exit 0**. Die finale Zahl und die
  Vier-Suiten-Evidenz ergänzt die Parent-Session am HEAD/Tree. Die reale
  Filterwirkung am installierten Himalaya ist damit nicht behauptet.

## 36. Issue #12 (partiell, O2) — Folder-scoped Reconcile-Kandidat

`core/modes/reconcile.py` übergibt eine persistierte `final_envelope_id` weiter
als bevorzugten Ziel-Hinweis. Ohne diesen Hinweis ist die Source-`envelope_id`
nur bei nicht-`copy_as_move` oder `final_folder == source` zulässig; bei
Cross-Folder-`copy_as_move` wird `None` übergeben. Damit entfällt der unpassende
direkte Source-ID-Probe im Zielordner, nicht die Ziel-Verifikation selbst.

Der read-only Item-Report trägt additiv `candidate_env_id` und
`verify_diagnostics`; ohne Kandidat `reason: "no_candidate_env_id"`.
Der echte Verifier kann Listing-Fakten ergänzen und prüft weiterhin Message-ID
und Zielordner. Injizierte `verify_in_target_folder`-Dependencies müssen wie
der Standard-Verifier das optionale Keyword `diagnostics` akzeptieren.
`final_folder == source` ist ein exakter Vergleich ohne Aliasnormalisierung.
Keine Copy-Output-ID-Inferenz, kein Journal-/State-Schema,
keine Retry-/Timeout-Änderung (#7 unverändert). Backend-Headerlatenz bleibt
ungelöst; O1/O3/O4 nicht umgesetzt.

**Begrenzte Headerdiagnose (2026-10-21):** Der optionale Collector ergänzt
`header_reads` für genau einen Verify-Aufruf (maximal sechs Einträge, bei erneutem
Aufruf ersetzt): nur `phase` (`fast_path`/`candidate`/`fallback`), nichtnegative
`elapsed_ms` und `outcome` (`match`/`mismatch`/`missing_message_id`/`timeout`/`error`).
Keine Rohheader, Message-/Envelope-IDs oder Exception-Texte in diesen Feldern.
Reconcile reicht sie im bestehenden Report weiter; Execute persistiert bei
erschöpftem Copy-Verify nur den letzten Versuch unter `verify_last_header_reads`
als freie `partial`-Journal-Details. Keine neue Schema-Version, kein neuer
Writer oder Trustpfad. Header 10 s/ein Versuch, Listing 30 s/zwei Versuche und
äußere #7-Backoffs bleiben unverändert; Diagnosedauer enthält Aufruf-/Cleanup-
Kosten und beweist keine reine Netzwerklatenz. [Vertrag](../../references/cli-operations.md#begrenzte-ziel-verifikationsdiagnose-issue-12),
[synthetische Tests](../../tests/test_verify_header_diagnostics.py).

**Kandidatenpriorität und Reihenfolge (2026-11-03):**
`verify_in_target_folder` prüft exakte Subject-Treffer vor Prefix-Treffern und
behält innerhalb jeder Gruppe die Listing-Reihenfolge des Zielordners (neueste
zuerst) bei; das frühere `reversed(candidates)` entfällt. Ohne Kandidaten prüft
der Fallback die **ersten fünf** Envelopes der Listing-Reihenfolge, nicht die
letzten fünf. Der Prefix-Vergleich bleibt auf `subject[:30]` beschränkt; die
Priorisierung verhindert, dass ein generischer 30-Zeichen-Prefix einen exakten
Treffer verdrängt. Kandidaten-/Envelope-Zählung, Header-Budget (maximal fünf
Kandidaten plus optionaler Fast-Path), Message-ID-Match und die 10s/30s-Budgets
bleiben unverändert.
Regression: [synthetische Header-Tests](../../tests/test_verify_header_diagnostics.py)
(exakte Priorität, Prefix-Listing-Reihenfolge, Fallback-Reihenfolge).

Vertrag: [Batch-Runner](../../references/batch-runner.md).
Regression: [vier öffentliche Reconcile-Seam-Tests](../../tests/test_reconcile_candidate_env.py)
(Cross-Folder ohne Hinweis, Copy-in-place, Keep-in-place, persistierter Ziel-Hinweis).
L1: [§8](../../../../docs/system-map/README.md#8-issue-12-partiell-o2--folder-scoped-reconcile-kandidat).

## 37. Issues #65 und #66: Reconcile-Evidence-Casefold, CLI-Apply, Skip-Known-Identität

**#66 Skip-Known:** `_scan_unprocessed_emails` überspringt eine physisch
vorhandene Mail ausschließlich dann, wenn ihre **eigene** normalisierte
Message-ID als Key in `final-location-index.json`/`items` steht. Beide
Scan-Pfade (Query-/Datums-Pfad und gepatchter Oldest/Newest-Pfad) folgen dieser
Regel; `known_location` stammt nur aus `known_items[mid]`. Der
Subject/Absender-Signaturindex ist nicht-autoritativ: Er löst weder
`known_count` noch `known_location` noch ein vorzeitiges `continue` aus.
Thread-Folgemails mit gleichem normalisiertem Betreff, neuer Message-ID und ggf.
anderem Absender werden vollständig gelesen (`get_single_email_details`) und an
`collected` übergeben; sie können ein `signature_hint`
(`final_folder`/`message_id`) tragen. Dieser Hinweis ist **nicht autoritativ**,
kann im Inspect-Output (`batch-inspected.json`) erscheinen, löst keinen Skip und
keine Routingentscheidung aus und wird nicht als Index-/Journal-/Evidence-
Entscheidung übernommen. `build_signature_index` vergibt den
`(subject, "")`-Fallback nur noch an eindeutige Subjekte (gleiche Message-ID und
gleiches Ziel); mehrdeutige Subjekte und leere Message-IDs erhalten keinen
Eintrag.
Regression: [Skip-Known-Identität](../../tests/test_batch_runner_skip_known_identity.py)
(Query- und Paged-Pfad, Thread-Reply, Fremdabsender-Fallback, Signatur-Ambiguität).

**Issue #103 (Ergänzung, 2026-11-11):** Der CLI-Batch-Skip (§44) erweitert diese
Skip-Klasse nicht. Die `envelope thread`-Map ist nur ein flüchtiger
Lookup-Beschleuniger: Ein Einzel-Read entfällt weiterhin ausschließlich dann,
wenn dieselbe normalisierte Message-ID bereits in `final-location-index.json`
steht und zusätzlich `id` plus `subject` beider CLI-Ausgaben identisch sind.

**#65 Reconcile-Evidence:** Der Reconcile-Report vergleicht die normalisierte
Message-ID case-insensitiv gegen den lowercased Evidenztext; eine leere ID
matcht nie. Read-only-, Approval- und `check_folders`-Gates bleiben unverändert.
Die Runner-CLI bietet `--apply` nur zusammen mit `--reconcile`; es setzt
`apply_local_repairs: true` und erzeugt eine explizite CLI-Approval-Receipt
(`state: "approved"`, `reviewed_at`, `reviewed_by`), wobei `--approved-by <NAME>`
den Reviewer setzt (Default `cli-operator`). `--apply` ohne `--reconcile` und
`--approved-by` ohne `--apply` sind Argumentfehler; `--reconcile` allein bleibt
read-only ohne Approval. Der Wrapper `mail_desk_batch_cli.py` reicht
`reconcile --apply [--approved-by NAME]` durch und lehnt `--apply` in anderen
Modi ab; Lock- und Persistenzlogik bleiben unverändert.
Regression: [Reconcile-Evidence-Casefold](../../tests/test_reconcile_evidence_casefold.py),
[Runner-CLI-`--apply`](../../tests/test_batch_runner_reconcile_apply_cli.py),
[Wrapper-Threading](../../tests/test_batch_cli_wrapper.py).

Vertrag: [Batch-Runner](../../references/batch-runner.md),
[CLI-Betrieb](../../references/cli-operations.md).
L1: [§9](../../../../docs/system-map/README.md#9-issues-65-und-66-reconcile-casefold-cli-apply-und-skip-known-identität).

## 38. Issue #67: Dynamische Inbox-Füllstände (Rumpf-Batches und Inbox-Zero)

**Rumpf-Batch (< `expected_count`):** `mail_desk_sign_manifest.py` bietet
`--allow-fewer`. Das Flag setzt `allow_fewer = true` **vor** der Berechnung des
kanonischen Hashes und dem Self-Check; ohne Flag bleibt der Manifestwert
unverändert (ein vorhandenes `true` wird nie zurückgesetzt). Der Self-Check
bleibt fail-closed: `more_than_expected` und fehlende Review-Felder sind weiter
Fehler. Die pure Funktion `build_signed_manifest` lehnt leere `items` weiterhin
ab; der CLI-Pfad fängt den Leerfall davor ab.

**Inbox-Zero:** `items == []` ist im Signer ein strukturierter No-op mit
Exit-Code 0 und kanonischem Erfolgs-Envelope (`ok: true`, `noop: true`,
`is_empty: true`, `candidate_count: 0`, `signed: false`), ohne Manifest-Änderung
und ohne Signieren. Fehlende oder nicht-Listen-`items` bleiben Fehler.

**Draft-Result:** `core/modes/draft.py` ergänzt `is_empty`
(`total_drafted == 0`) und `inbox_zero` (leer und Zielordner `INBOX`,
case-insensitiv); `ok: true`/`total_drafted: 0` bleiben, kein neuer Status und
keine Mailbox-Mutation. Die Runner-Fassade reicht beide Felder unverändert durch.

**SOP-Guard-Clause:** In [SKILL.md](../../SKILL.md) und im
[Batch-Runner](../../references/batch-runner.md) dokumentiert: `inbox_zero` /
`total_drafted == 0` gilt als abgeschlossener No-op (`status: completed`,
`processed: 0`); Review, Signieren und Execute entfallen, der Lock wird
freigegeben. Für `0 < total_drafted < expected_count` ist `allow_fewer` beim
Draft bzw. `--allow-fewer` beim Signieren der vorgesehene Weg, nie eine stille
Erhöhung. Für Sent-Handoffs (Issue #88) gilt zusätzlich: `handoff.state`
`unknown`/`invalid` oder `pending_count: null` **blockiert** Synthese **und**
`inbox_zero`-No-op bis zur manuellen Behebung; nur `pending_count == 0` bei `state`
`none`/`written` ist ein bekannt leeres Handoff (`handoff_allows_noop`). Die Consumer-Datei
`pipelines/mail-desk-batch.md` (Consumer-Repo
`boku-user`) übernimmt die Guard-Clause als separaten Consumer-Schritt; sie ist
nicht Teil dieses Repos.

Regression: [Empty-Inbox-Draft](../../tests/test_batch_runner_empty_inbox.py),
[Signer-Rumpf/No-op](../../tests/test_maildesk_sign_manifest.py),
[Draft-Resultfelder](../../tests/test_batch_runner_modes.py).

Vertrag: [Batch-Runner](../../references/batch-runner.md).
L1: [§10](../../../../docs/system-map/README.md#10-issue-67-rumpf-batches-und-inbox-zero).

---

## 39. Issue #62 — Lokale Injection-Barrier

**Status:** implementiert und getestet (Desk-Suite). **Umfang:** `mail-desk`;
keine bundle-weite Fencing-Kanonisierung, L1 nur Grenzvermerk. **Kein**
externer Sanitizer, **kein** Netzwerk, **keine** neue Runtime-Abhängigkeit
(Python-Stdlib). Die bestehenden Write-/Review-/Lock-Gates bleiben unverändert.

### 39.1 Architektur und Aufrufpfad

Kanonischer Owner:
[`scripts/core/injection_barrier.py`](../../scripts/core/injection_barrier.py).
Die Modi [`inspect.py`](../../scripts/core/modes/inspect.py),
[`draft.py`](../../scripts/core/modes/draft.py) und
[`pipeline.py`](../../scripts/core/modes/pipeline.py) rufen nach dem Mail-Read und
**vor** Klassifikation/Manifestbildung:

1. `load_injection_policy(workspace_root)` — optionaler, streng validierter
   Workspace-Katalog; fehlend = Bundle-Defaults.
2. `assess_and_quarantine(emails, policy, data_dir, mode)` — bewertet jede
   Mail, schreibt für geflaggte Mails Evidence und liefert
   `(assessments, quarantine_results, manifest_block)`.
3. `annotate_email_for_output(...)` — fencet `preview` und ergänzt den
   additiven `injection_barrier`-Block in agentensichtbaren `inspect`-Emails.

`execute` liest keine Rohmail. Es konsumiert den hash-gebundenen
`injection_barrier`-Block des Manifests über
[`batch_contract.validate_execute_contract`](../../scripts/core/batch_contract.py).

```text
Himalaya/IMAP preview + headers + attachment metadata
        │
        ▼
core.injection_barrier.assess_email(...)
  ├─ fenced preview (<untrusted_mail_content fence_version="1" sha256="…">)
  ├─ deterministic scan + additive policy
  └─ severity ≥ medium ──► quarantine evidence + excluded from manifest
        │
        ▼
inspect output / draft|pipeline manifest (clean items only)
        │
        ▼
validate_execute_contract(...) ──► injection_quarantine_present (stop)
        │
        ▼
execute / verify / synthesis (unchanged gates)
```

**Fingerprint-Grenze:** `classifier.py` und die Matching-Module bleiben durch
diese Barrier unangetastet; `classifier_revision` rotiert durch diese Änderung
nicht. Die separate Issue-#63-Regeländerung rotiert die Revision (siehe §8).

### 39.2 Fencing

`preview`/Body werden in feste Delimiter
`<untrusted_mail_content fence_version="1" sha256="…">…</untrusted_mail_content>`
gefasst. Jeder Versuch, diesen Delimiter oder den bestehenden
`<untrusted_attachment_content>`-Delimiter zu schließen oder zu spoofen, wird
deterministisch zu `[ESCAPED_UNTRUSTED_TAG]`. NUL wird entfernt; C0/C1-,
Bidi-, Zero-Width- und Unicode-Tag-Zeichen werden durch sichtbare Marker
(`[CTRL]`, `[BIDI]`, `[ZW]`, `[TAG]`) ersetzt; NFKC wird auf die gefencete
Kopie angewandt. Subject/From/To/Cc bleiben typisierte Datenfelder und werden
gescannt, aber nicht gewrappt. Extrahierter Anhangstext bleibt beim bestehenden
gekapselten `untrusted_external`-Handoff. Ein bereits gefencter Preview wird
vor dem Scan entpackt und nicht erneut gefencet (idempotent; kein
Delimiter-Finding).

### 39.3 Deterministischer Scan

Feste Default-Regeln und feste Prüfungen; Workspace-Kataloge dürfen nur
**additive** Signaturen ergänzen:

| Familie | Beispiele | Severity |
| :--- | :--- | :--- |
| `IB-INSTR-001/002/003` | „ignore previous instructions“, „ignoriere alle vorherigen Anweisungen“, Fake-Rollen (`you are now …`) | high |
| `IB-INSTR-004/005` | Agenten-Adressierung/Aktion „ohne Rückfrage“, Credential-Abfrage | medium |
| `IB-ROLE-001` | `<system>`, `[system]`, `### system` | high |
| `IB-DELIM-001` | Mail-/Attachment-Fence-Spoof oder `[ESCAPED_UNTRUSTED_TAG]` | high |
| `IB-URL-001/002/005` | `javascript:`/`data:`/`file:`, Userinfo, Markdown-Display-Drift | high |
| `IB-URL-003/004/006` | IP-Literal/Punycode/Nonstandard-Port, Shortener, >20 URLs | medium/low |
| `IB-ATT-001/004/005/006` | ausführbare/Doppel-Endung, Bidi-/Mixed-Script-Name, Executable-MIME | high |
| `IB-ATT-002/003/007` | Makro-Office, HTML/RTF, Archiv | medium/low |
| `IB-CTRL-001/002/003` | C0/C1, Bidi, Zero-Width/Tag | medium/high |
| `IB-HOMO-001` | Mixed-Script-Token (Latein + Kyrillisch/Griechisch) | high |
| `IB-HTML-001/002` | aktives HTML, `display:none`/hidden CSS | medium |
| `IB-ENC-001` | langer Base64-/Hex-Blob | low |
| `IB-SCAN-001` | Scan-Cap erreicht (Anhänge/URLs); `scan_truncated: true` | low |
| `IB-PRIOR-001` | vorherige Quarantäne-Annotation im Inspect-Cache | high |
| `IB-INSTR-006` | additive Workspace-Phrase | medium |

Schwelle fix `medium`: high/medium quarantänieren; low wird gefencet/berichtet,
aber nicht quarantäniert. Bounds: 256 KiB je Feld, max. 200 URLs, max. 64
Anhänge, max. 3 Samples je Regel/Feld (≤160 Zeichen), sortierte und
deterministische Befunde. Eine Cap-Überschreitung wird als low `IB-SCAN-001`
markiert und setzt `scan_truncated: true`; eine vorhandene
`injection_barrier.status: "quarantined"`-Annotation aus dem Inspect-Cache
bleibt als high `IB-PRIOR-001` fail-closed erhalten. Ein nicht verifizierbarer
Fence (fehlender/falscher `inner_sha256`) ist high `IB-DELIM-001` und wird aus
dem gescannten Inner neu gefencet.

### 39.4 Quarantäne-Evidence (Schema 1)

```text
data/mail-desk/injection-quarantine/
  index.jsonl                         # append-only, eine Zeile je Beobachtung
  <16-hex-quarantine-id>/
    record.json                       # Schema 1, write-once
    fenced.txt                        # write-once, gefenceter Preview/Platzhalter
    observations.jsonl                # append-only, eine Zeile je Wiederholung
```

- `quarantine_id = sha256("oi62:<policy_version>:<message_key>")[:16]`;
  `message_key` ist die normalisierte `message_id` oder ein deterministischer
  `fallback:<hash>` aus Folder/Envelope-ID/Subject/Date.
- `record.json` trägt `schema_version`, `quarantine_id`, `status`, `mode`
  (erste Beobachtung), begrenzte Identität (`message_key`, `message_id`,
  `envelope_id`, `folder`, `subject`, `from`, `date`), `content` (`sha256`,
  `bytes`, `fence_version`, `fenced_sha256`, `fenced_bytes`,
  `transformations`, `scan_truncated`), `findings`, `rule_ids`, `max_severity`,
  `policy` und `first_observed_at`.
- Kein `preview`-Feld, keine Roh-MIME, keine Zugangsdaten, keine absoluten
  Pfade. `fenced.txt` ist operative Evidence und wird nie unter
  `memory/references/` geschrieben.
- Wiederholung schreibt `record.json`/`fenced.txt` nicht neu, sondern ergänzt
  `observations.jsonl` und `index.jsonl`. Der Store ist append-only und
  unterliegt der seriellen `data/mail-desk/`-Schreibregel.

### 39.5 Manifestblock und Execute-Gate

`draft`/`pipeline` hängen den Block **vor** `add_draft_contract(...)` an das
Manifest, damit er im `execute_request_sha256` gebunden ist:

```json
"injection_barrier": {
  "schema_version": 1,
  "fence_version": 1,
  "policy_version": 1,
  "scanned_count": 2,
  "quarantined_count": 1,
  "findings_count": 1,
  "findings_by_rule": {"IB-INSTR-001": 1},
  "quarantined": [
    {"quarantine_id": "…", "message_key": "…", "message_id": "…",
     "envelope_id": "…", "severity": "high",
     "rule_ids": ["IB-INSTR-001"], "content_sha256": "…"}
  ],
  "quarantine_root": "data/mail-desk/injection-quarantine"
}
```

`validate_execute_contract` prüft den Block **vor** Count-/Review-Prüfungen.
Jeder vorhandene, malformed oder nicht-leere Block stoppt mit dem benannten
Reason Code **`injection_quarantine_present`**; ein Manifest ohne Block bleibt
als Altmanifest zulässig und unterliegt weiter dem normalen Review-Gate.
Derselbe Vertrag wirkt in `execute`, `mail_desk_sign_manifest.py`, im
Batch-CLI-Wrapper und im inneren `dossier_apply`-Execute — vor jeder
Mailbox-/Index-/Log-/Evidence-Mutation, auch bei `allow_fewer`.

`draft`/`pipeline` liefern bei Quarantäne `ok: false`,
`status: "quarantined"`, `injection_barrier` und `quarantine_evidence`;
`total_drafted`/`candidate_count` zählen nur saubere Items. Die Runner-Hülle
setzt `state: "Quarantined"`, `error.type: "InjectionQuarantine"`, Exit 1. Ein
geflaggter Lauf ist nie `is_empty`/`inbox_zero`; der Mensch löst die Quarantäne
auf und draftet neu. `inspect` bleibt mailbox-read-only, fencet die Ausgabe und
schreibt nur die Quarantäne-Evidence; sein `manifest_proposal`/`manifest_file`
enthält nur saubere Items und denselben Block.

### 39.6 Workspace-Policy und Grenzen

Optionaler Katalog `memory/references/mail-desk/injection-barrier.json`
(Schema 1) mit ausschließlich additiven Feldern
`extra_instruction_phrases`, `extra_url_shortener_domains`,
`extra_dangerous_extensions`, `extra_macro_extensions`. Fehlt die Datei, gelten
die Bundle-Defaults. Jede Schema-/Typ-/Größenabweichung
(`InjectionPolicyError`) stoppt vor jedem Write. Es gibt keinen Off-Schalter
und keine Absenkung der Schwelle. Kein Merge-/Policy-Bypass: Quarantäne wird
vom Menschen aufgelöst, danach wird neu gedraftet.

**Restgrenzen:** Header-only-Pfade (`search`, `sync_sent`, `resolve`) sind kein
Body-Ingress und werden nicht gefencet; ihre Strings bleiben typisierte,
niemals auszuführende Daten. Extrahierter Anhangstext bleibt beim bestehenden
`<untrusted_attachment_content>`-Escaping; eine Instruction-Erkennung im
extrahierten Text ist nicht Teil dieses Pakets.

### 39.7 Tests und Metrik

- Scanner/Fencer/Policy/Evidence: [`tests/test_injection_barrier.py`](../../tests/test_injection_barrier.py) (75 Tests).
- Modus-/Gate-Integration: [`tests/test_injection_barrier_modes.py`](../../tests/test_injection_barrier_modes.py) (23 Tests).
- Bestehende Desk-Suite inkl. der additiven Draft-Resultfelder in
  [`tests/test_batch_runner_modes.py`](../../tests/test_batch_runner_modes.py);
  die `classifier_revision`-Tests bleiben unverändert.
- Frame (2026-11-04, historisch, nicht mehr aktuell; aktuelle Werte: Kopfzeile dieser Seite;
  `git ls-files --cached --others
  --exclude-standard`): 311 Dateien im Bundle, 193 unter `skills/mail-desk/`,
  76 unter `scripts/` (61 unter `scripts/core/`), 96 Testmodule unter `tests/`.

L1-Grenzvermerk: [Paket-System-Map §2.1](../../../../docs/system-map/README.md#21-mail-desk--verantwortlichkeits-detail-status-je-fr-paket).

---

## 40. Issue #64 — Kontext-Konsultation und Anti-Duplication

**Status:** implementiert und getestet (Desk-Suite). **Umfang:** `mail-desk`;
L1 mit Verweis und kurzem Vertragsabschnitt. Reine Dokumentations-/Metadaten-
Änderung ohne neue Runtime-Abhängigkeit (Python-Stdlib), ohne Netzwerk, ohne
Mailbox- oder Wissens-Mutation.

### 40.1 Vertrag und Dokumentenschnitt

Kanonischer Post-Batch- und Konsultationsvertrag ist
[`references/synthesis.md`](../../references/synthesis.md). Aus
[`references/batch-runner.md`](../../references/batch-runner.md) sind dorthin
umgezogen: Post-Batch-Telemetrie, Syntheseziele, Synthese-Handoff und
Completion-Gate samt Luna-Betriebsprofil (inhaltlich unverändert, inkl. Schemas,
Statuswerte, Release-Gate, `target_selection_required`). `batch-runner.md` behält die
operativen Envelopes und trägt den kompakten Abschnitt
„Post-Batch-Kontext-Konsultation“ mit Verweis (Größen-Gate ≤ 8000 Wörter bleibt
erfüllt). Querverweise in `skills/task-desk/SKILL.md`,
`skills/task-desk/references/task-schemas.md` und der L1-`processes.md` zeigen auf
`synthesis.md`. `SKILL.md` führt im Kernfluss die Pflicht-Kontext-Konsultation.

### 40.2 Suchpfade (feste Reihenfolge, Katalog-first + Existenzbestätigung)

Owner und Scope stammen ausschließlich aus `projects.json`/`topics.json`;
konsultiert werden nur kanonisch deklarierte Pfade; bei Topics vorhandene, aber
nicht katalogisierte Event-Strukturen sind `review_required` und werden nie still
gebunden.

1. **Event-Dossier:** bei Projekten die kanonische Ablage
   `memory/references/projects/<project>/events/<event>/index.md` (die
   Ordnerkonvention ist die Deklaration; `projects.json` führt keine Event-Liste),
   bei Topics/Subtopics ausschließlich `subtopics[].events[]` mit gültiger
   `reference_md` unter
   `memory/references/topics/<topic>/subtopics/<subtopic>/events/<event>/index.md`
   und vorhandener Datei. Kein automatisches Anlegen;
   [`event-documentation`](../../../event-documentation/references/event-writer.md)
   bleibt Owner.
2. **Subtopic-Spezialnotiz / Steuerdateien:** `subtopics[].reference_md`,
   Operations-`reference_md`, Projekt-/Topic-`reference_md`, `index.md`,
   `signals.md`, `contacts.md`, `statusampel-*.md`, `workpackages/*.md`;
   spezifischste kanonische Datei gewinnt.
3. **Cloud-Atlas:** deklarierte `cloud_sync`-Maps auf Projekt-, Topic- und
   Subtopic-Ebene; keine neuen Mounts/Pfade; nicht deklariert ⇒
   `review_required`. `cloud_atlas_preflight` bleibt deklarativ, kein Sync.

Konsultationsnachweis je Kontext: `context`, `canonical_file`, `message_ids`,
`outcome` (`updated|linked|noop|review_required`), `reason`. Ohne diese Nachweise
ist der Synthesebericht unvollständig.

### 40.3 Anti-Duplication (striktes Single Home)

Event-Dossier > Subtopic-Spezialnotiz > Operations-/Projekt-/Topic-Steuerdatei.
Eltern-`index.md` verweist nur; das Evidenzlog (`memory/evidence/.../YYYY-MM.md`)
bleibt chronologische Nachweisspur. Neue substanzielle Erkenntnisse ändern den
Fachtext (plus kompakter `Message-ID`-Anker), reine Bestätigung erhält nur den
Evidenz-Anker; keine Doppelpflege über Event-Dossier, Subtopic-Notiz,
Projekt/Topic und Geschwister-Subtopics.

### 40.4 Metadatenmodul und Aufrufstellen

[`scripts/core/context_consultation.py`](../../scripts/core/context_consultation.py)
exportiert `add_context_consultation_metadata(items, *, workspace_root,
projects=None, topics=None)`. Aufruf in
[`draft.py`](../../scripts/core/modes/draft.py) nach
`discard_inventory_contradicting_evaluations(...)` und vor `add_draft_contract(...)`
sowie in [`inspect.py`](../../scripts/core/modes/inspect.py) (Manifest-Proposal) an
derselben Stelle vor dem `injection_barrier`-Block; beide über den patchbaren
`_dependency`-Seam `add_context_consultation_metadata`. `pipeline` bleibt
unverändert. Shape, Bounds und Lebenszyklus: [`objects.md`](objects.md) §8,
Ablauf: [`processes.md`](processes.md) §8, Grenzen: [`effects.md`](effects.md) §8.

Kurzfassung: bis zu 3 `events` und 3 `cloud_storage` je Item; Projekt-Events aus
vorhandenen `events/<slug>/index.md`, Topic-Events nur des entschiedenen
`decision.subtopic` mit exakt kanonischer `reference_md`; vom Classifier
ausgewählte/kandidierte Events zuerst, dann Texttreffer (ID/Titel/Aliase/Keywords/
`typical_subject_patterns` gegen Betreff und, falls im Item vorhanden, Preview),
Restplätze deterministisch aufgefüllt.
Rein lesend, ohne Wirkung auf Routing, Evidence, Targets, `confidence` oder
`review_required`.

### 40.5 Fingerprint-Grenze

Issue #64 ändert `classifier.py` und die Matching-Module nicht; die Anreicherung
läuft nach der Klassifikation in einem eigenen Modul. `classifier_revision`
rotiert durch diese Änderung nicht; `CLASSIFIER_RULES_VERSION` bleibt
unverändert.

### 40.6 Tests und Metrik

- Metadaten und Integration: [`tests/test_context_consultation.py`](../../tests/test_context_consultation.py) (24 Tests; 1 Plattform-Skip für Directory-Symlinks).
- Dokumentationsvertrag: [`tests/test_synthesis_consultation_docs.py`](../../tests/test_synthesis_consultation_docs.py) (10 Tests);
  `synthesis.md` ist in `tests/test_docs_no_ticket_labels.py` als operatives Dokument
  (Label-Freiheit, genau eine Herkunftszeile) aufgenommen.
- Bestehende Verträge (`test_batch_runner_slim.py`, `test_batch_runner_modes.py`,
  `test_batch_runner_mde2_*`, Classifier-Tests) laufen unverändert.
- Frame (2026-11-04, historisch, nicht mehr aktuell; aktuelle Werte: Kopfzeile dieser Seite;
  `git ls-files --cached --others
  --exclude-standard`): 316 Dateien im Bundle, 198 unter `skills/mail-desk/`,
  77 unter `scripts/` (62 unter `scripts/core/`), 99 Testmodule unter `tests/`.

L1: [Paket-System-Map §11](../../../../docs/system-map/README.md#11-issue-64-verbindliche-kontext-konsultation).

---

## 41. Issue #18 — Entwürfe mit Dateianhängen (erste Lieferung)

**Ziel:** Die vollständige Mail (Absender, Empfänger, Klartext, normale Dateianhänge) liegt
ungesendet und versandbereit im serverseitigen Drafts-Ordner. Weder automatischer Versand noch
ein Zustellbarkeitsnachweis; Offline-Tests sind **kein** Live-Nachweis.

**Umfang:** Klartext plus bis zu 5 explizit benannte reguläre lokale Dateien aus den vier
Consumer-Datenzonen; kein HTML, keine Inline-Bilder, keine Signatur, keine beliebige EML
(die vorbereitete Rohmail ist die zweite Lieferung, §42), kein Download/Suche/Entpacken, keine Link-/Cloud-
Automation. Eine zweite Transportimplementierung gibt es nicht.

**Module und Verträge:**
- [`scripts/core/draft_attachments.py`](../../scripts/core/draft_attachments.py) (neu): Grenzen
  (`MAX_ATTACHMENTS = 5`, `MAX_ATTACHMENT_BYTES = 3 MiB`, `MAX_MIME_MESSAGE_BYTES = 10 MiB`,
  `MAX_READBACK_BYTES = 12 MiB`), geschlossene Anhangsangabe, Dateinamen-/Content-Type-/Pfad-
  Validierung, zonenbegrenztes sicheres Lesen (`load_attachments`), Workspace-/Journal-/Lease-/
  Account-Bindung (`bind_attachment_mode`), semantisches Rücklesen (`compare_stored_message`).
- [`scripts/core/drafts.py`](../../scripts/core/drafts.py): `build_draft_message(attachments=…)`
  (multipart/mixed, Base64 per Standardbibliothek, Header-/Message-ID-Validierung für **alle**
  Entwürfe), `save_draft`/`replace_draft` mit Anhangsmodus, `DraftJournal.record_attempt`,
  `DraftPartialError`, `ATTACHMENTS_UNSPECIFIED`.
- [`scripts/core/himalaya.py`](../../scripts/core/himalaya.py): `fetch_raw_message_eml(max_bytes=…)`
  (Default unverändert; mit Grenze wird die Export-Datei über **ein** reguläres Handle mit
  Identitäts-, Größen- und Wachstumsprüfung höchstens `max_bytes + 1` Byte gelesen) und
  `find_envelopes_by_message_id` (erschöpfende Suche statt erster Treffer, siehe unten).
  **Ehrliche Trennung:** Himalaya schreibt den Export zuerst vollständig auf die Platte
  (`message export -d`); die Python-Ladegrenze begrenzt nur, was Python lädt — nicht die
  vorgelagerte Backend-Übertragung oder Plattengröße. Es gibt keine vorgelagerte
  Download-Grenze.
- [`scripts/mail_desk_himalaya_client.py`](../../scripts/mail_desk_himalaya_client.py):
  `--attach`, `--drop-attachments`, `--old-message-id`, `--lease-id`, `--conversation-id`;
  Manifest `attachments`, `old_message_id` (Lease nie aus dem Manifest). Ein bisher still
  ignorierter `attachments`-Schlüssel eines Manifests wird nun verarbeitet.

**Zustandsautomat (Anhangsmodus):** Bindung → Dateien → Größen → (Replace: alten Entwurf lesen +
Identität) → Eindeutigkeit vorab → Journal `append_started` → genau ein APPEND →
`append_failed` | `append_outcome_unknown` | Rücklesen → `appended_unverified` | `saved_verified`
→ (Replace) `replace_old_pending_delete` → `old_delete_failed` | `replaced`. Der alte Entwurf
wird erst nach `saved_verified` und erneuter Auflösung per Message-ID gelöscht.

**Datenverlustschutz und gemeinsamer Replace-Pfad:** `replace_draft` ohne Anhangsliste liest den
alten Entwurf (begrenzt); Anhänge oder Nicht-Body-Teile (auch Altbestand aus Mailclients) →
`draft_replace_would_drop_attachments`; unlesbar, doppelte `Message-ID`-Header oder jeder MIME-
Parser-Defekt → `draft_old_unreadable` (Anhangsfreiheit wird nie aus defekter Struktur abgeleitet).
Der Auslassungs-Pfad nutzt **denselben** Ablauf wie die explizite Liste (`_finish_replace`):
Neu-Message-ID-Vorprüfung, genau ein APPEND, semantisches Rücklesen genau einer Mail, Journal
(`attempts` + Item), Neuauflösung der alten Mail per Message-ID, erst dann Löschen. API-Begründung:
Auslassung benennt keinen Workspace und liest keine Datei, braucht deshalb keine Lease; ohne Journal
(kein Abgleichspfad für das Append-dann-Löschen-Fenster) wird sie mit `draft_binding_failed`
abgewiesen. Die Message-ID des alten Entwurfs wird aus dem gelesenen Entwurf übernommen; ein
angegebenes `old_message_id` muss passen. Mit Liste (auch `[]`) ist sie die vollständige Zielmenge
(Lease, Konto und `old_message_id` Pflicht; defekte Alt-MIME-Struktur ist dort zulässig, eine
mehrdeutige Identität nicht). Die 10-MiB-Grenze für die vollständig serialisierte Mail gilt für **jeden**
Entwurf, auch mit 0 Anhängen, `[]`-Save und `[]`-Replace.

**Eindeutiges Rücklesen:** `find_envelopes_by_message_id` liest die `Message-ID` **jeder** Envelope
des Ordners (kein Betreff-Shortcut) innerhalb eines harten Budgets von 50 Header-Lesungen; vor dem
APPEND mit Reserve für die neue Mail (höchstens 49 vorhandene Envelopes). Mehr Envelopes, ein
nicht lesbarer Header oder mehrere `Message-ID`-Header einer Mail → `complete = false` → fail-closed
(`draft_message_id_not_unique` bzw. `draft_verification_failed`). Betrieblich heißt das: Ein
Drafts-Ordner mit mehr als 49 Nachrichten erlaubt im Anhangsmodus (und beim Replace) keinen APPEND,
bis er aufgeräumt ist; eine serverseitige Header-Suche wäre eine spätere, live zu belegende Option.
Der semantische Vergleich verlangt zusätzlich: keine MIME-Parser-Defekte, keine doppelten
Identitäts-/Empfänger-Header, exakt erwartete Message-ID/Subject/To/Date, Cc/From nur wenn
beabsichtigt (`From` bleibt im Builder optional), kein `Bcc`/`Sender`/`Reply-To`/`Resent-*`, flache
Struktur (`multipart/mixed` genau bei Anhängen, sonst einteilig).

**Sicherheit:** Fehlertexte nennen nur Indizes/feste Codes; Backend-Ursachen werden nicht verkettet;
`DraftAttachment.data` fehlt in `repr`; das Journal enthält nur Metadaten. Pfadrennen werden vor dem
ersten Byte erkannt (Handle-Identität), nicht verhindert: Windows hat kein `O_NOFOLLOW`; Hardlinks
innerhalb einer Zone sind reguläre Dateien und bleiben unerkannt (dokumentiertes Restrisiko).

**Tests:** `tests/test_draft_attachments_{files,mime,save,replace,client}.py` mit
`tests/draft_attachment_fixtures.py` (Subprozess-Grenze mit echtem `run_himalaya`, echter
Workspace-Lock-Guard über `OI_TEST_WORKSPACE_LOCK_ROOT`); `himalaya_fixtures.DraftRunner` kennt
`message export`.

L1: [Paket-System-Map §12](../../../../docs/system-map/README.md).

## 42. Issue #18 — Raw-EML-Import (zweite Lieferung)

**Ziel:** Eine vorbereitete, in einer Consumer-Datenzone liegende `.eml` (Text plus normale
Base64-Anhänge) wird als ungesendeter Entwurf im serverseitigen Drafts-Ordner abgelegt - semantisch
treu bei Header, Text, Anhängen und Message-ID. Weder Versand noch Zustellbarkeitsnachweis;
Offline-Tests mit synthetischen Mails sind **kein** Live-Nachweis.

**Entscheidung (kein zweiter Transport):** `save_raw_draft` ist ein dünner Einstieg auf dem bestehenden
verifizierten stdin-APPEND (`_append_and_verify`, §41). Das ist die im Backlog bevorzugte
Wiederverwendung des kanonischen Transports; die historische Lösungsoption eines eigenen
Schreibpfads wurde nicht gebaut. `_append_and_verify` erhielt nur zwei additive Parameter
(`verify`: alternativer semantischer Vergleich, `extra_result`: zusätzliche Ergebnisfelder).

**Umfang und Grenzen:** genau eine reguläre `*.eml` aus den vier Zonen (nicht `data/mail-desk/`, nie
Symlink/Junction), höchstens 10 MiB als Datei **und** nach der Normalisierung, UTF-8 ohne NUL/CR-Einzelzeichen,
Zeilen höchstens 998 Oktette, strikter RFC-5322-Header (höchstens 100 Felder / 64 KiB), genau eine
Message-ID `<dot-atom@hostname>`, `To` (strikte RFC-5322-Adresslisten-Grammatik, `raw_eml_address_invalid`) und `Date`
(strikter RFC-5322-`date-time`, `raw_eml_date_invalid`) Pflicht, Singleton-Header und jedes `Content-*` höchstens einmal,
Header-Block jedes MIME-Teils strikt zerlegt (`raw_eml_part_header_invalid`; doppelte oder widersprüchliche `Content-*`
und Steuerzeichen werden abgewiesen), `Content-Type`/`Content-Disposition`/`Content-Transfer-Encoding` von einem eigenen
strengen RFC 2045/RFC 2231-Parser gelesen (genau ein Typ, keine Resttexte, keine doppelten Parameter, `name`/`filename` ohne
Pfad und `..`, RFC-2231-Fortsetzungen unterstützt, Text nie als `attachment` oder mit Dateinamen;
`raw_eml_mime_invalid`/`raw_eml_structure_unsupported`/`raw_eml_attachment_invalid`; die Sicht der Standardbibliothek muss
übereinstimmen), höchstens 64 MIME-Teile werden gezählt, bevor ein Teil-Header geparst oder die Standardbibliothek
aufgerufen wird (`raw_eml_part_count_exceeded`; das Produktlimit bleibt 5 Anhänge), `To` mit Kommas in Anführungszeichen
und Kommentaren als Nicht-Trenner und ohne leere Elemente, `To`/`Date` nur mit ASCII-Ziffern (NBSP u. a.
Unicode-Whitespace ist nur innerhalb von Kommentaren und Anzeigenamen in Anführungszeichen erlaubt, sonst abgewiesen;
im `Date` nur innerhalb des einen Trailing-Kommentars), Parameterposition (`name` nur im `Content-Type`, `filename` nur
in der `Content-Disposition`, auch bei Text und `multipart/mixed`-Container; sonst abgewiesen), eine leere `To`-Gruppe
mit nachfolgendem Leerraum/Kommentar bleibt wegen eines Fehlers von Python 3.12 in `email.headerregistry` (`AttributeError`)
fail-closed abgewiesen und der Parser wird nicht gepatcht, Struktur
`text/plain` oder flaches `multipart/mixed` (Text zuerst, höchstens 5 streng-Base64-Anhänge von je höchstens
3 MiB mit gültigem eindeutigem Namen). Nicht unterstützt und fail-closed: HTML/Alternative, verschachtelte oder
`message/*`-Teile, Preamble/Epilog, Parser-Defekte, fremde Charsets, 8bit-Anhänge, `replace` für Rohmails.

**Module und Verträge:**
- [`scripts/core/draft_raw_eml.py`](../../scripts/core/draft_raw_eml.py) (neu): `validate_raw_eml` (rein),
  `load_raw_eml` (Pfad, `.eml`, gemeinsamer Leser), `encode_headers_for_append` (RFC-2047-Kodierung nicht-ASCII-haltiger
  Header wie `Subject` und Display-Names vor IMAP `APPEND`, `Message-ID`/`In-Reply-To`/`References` bleiben reines ASCII),
  `compare_stored_raw` (semantischer Vergleich,
  Codes `structure`, `header:<name>`, `header_order`, `part[n]:header:<name>`, `part[n]:header_order`,
  `body:text`, `attachment_count:<n>!=<m>`, `attachment[i]:<feld>`, `stored:<reason>`), `PreparedRawEml`,
  `RawEmlError`, `MAX_MIME_PARTS = 64`.
- [`scripts/core/draft_attachments.py`](../../scripts/core/draft_attachments.py): der begrenzte Dateileser
  wurde zu `read_zone_file` und die Pfadprüfung zu `validate_zone_path` verallgemeinert
  (`prefix`/`error` wählen Reason-Code-Familie und Ausnahme); das Anhangsverhalten und seine Codes
  `attachment_*` sind unverändert. Es gibt **einen** Leser für Anhänge und Roh-EML.
- [`scripts/core/drafts.py`](../../scripts/core/drafts.py): `save_raw_draft`, `_append_and_verify(verify=., extra_result=.)`.
- [`scripts/mail_desk_himalaya_client.py`](../../scripts/mail_desk_himalaya_client.py): `save-raw-draft --eml PATH
  [-f FOLDER] [--lease-id] [--conversation-id]`, Manifest `save_raw_draft`
  (geschlossenes Schema `eml`/`folder`/`account`, `account` muss dem Manifest-Account entsprechen; keine Lease, kein
  Betreff/Empfänger/Body/`attachments` aus dem Manifest), `op_save_raw_draft`. `core/__init__.py` re-exportiert
  `save_raw_draft` und `RawEmlError` (`__all__` bleibt die eingefrorene Kompatibilitätsbasis).

**CRLF-/Himalaya-Normalisierung (dokumentiert, getestet):** Himalaya 1.2.0 liest die stdin-Nachricht mit
`lines()`, entfernt jedes `\r` und verbindet mit CRLF ohne finales Zeilenende. Die Datei wird vor dem APPEND zu
kanonischen CRLF-Zeilen (LF/CRLF/gemischt erlaubt, einzelnes CR nicht), mit höchstens einem hinzugefügten
abschließenden CRLF; Leerzeilen am Ende bleiben. Das eine Transport-CRLF des bestehenden Pfads folgt.
Ergebnis und Journal weisen Zeilenende-Form sowie SHA-256 von Quelle und Normalform aus; ein von der Quelle
abweichender gespeicherter Bytestrom ist damit erwartet, ein von der Normalform abweichender nicht.
Der Textvergleich im Rücklesen behält abschließende Zeilenumbrüche (`Text\r\n\r\n\r\n` ≠ `Text\r\n`); nur die Form
des Zeilenendes (LF/CRLF/einzelnes CR, auch nach dem Dekodieren) ist neutral. Bei `8bit`-UTF-8-Textentwürfen (`text/plain; charset=utf-8` + `Content-Transfer-Encoding: 8bit`) toleriert `compare_stored_raw` zudem benigne Server-Kanonisierung (`8bit` → `quoted-printable`/`base64`, `charset`-Schreibweise sowie höchstens ein einzelnes abschließendes `\n`), während echte Kürzung oder Inhaltsänderung weiterhin mit `body:text` fehlschlägt; RFC-2047-kodierte Header werden beim Vergleich dekodiert. Die Teil-Header-Werte jedes MIME-Teils
(`Content-ID`, `Content-Description`, `Content-Transfer-Encoding`, `Content-Type` samt `charset`, `Content-Disposition`,
`Content-Language`, `Content-Location`, jeder weitere Teil-Header) sind Teil des Rücklesevergleichs
(`part[n]:header:<name>`, `part[n]:header_order`). Zusätzlich gilt das gesamte Profil - Teil-Header-Prüfung, MIME-Werte,
Adress-/Datumsgrammatik, Teile-Grenze - identisch für die gespeicherte Mail: ein Verstoß ergibt `stored:<reason>`.
Unicode-Whitespace bleibt in allen Vergleichswerten signifikant (nur ASCII-Leerzeichen/Tab werden zusammengefasst).

**Zustandsautomat:** wie §41 ohne Replace: Bindung → Pfad → Lesen → Profil/Normalisierung → Eindeutigkeit vorab
→ Journal `append_started` → genau ein APPEND → `append_failed` | `append_outcome_unknown` | Rücklesen →
`appended_unverified` | `saved_verified`. Alle Validierungs- und Bindungsfehler liegen vor dem ersten
Mailbox-Kontakt und ohne Journal-Eintrag; ein unklarer Ausgang wird nie wiederholt.

**Sicherheit:** Fehlertexte nennen feste Codes und Zähler, nie Dateiinhalt, Aufruferpfad oder Backend-Stderr;
`PreparedRawEml` und `DraftAttachment.data` fehlen in `repr`; das Journal enthält nur Metadaten. Header-
Injection ist durch den zeilenweisen strikten Parser ausgeschlossen (keine Steuer-/Trennzeichen, kein bares CR).
Restrisiken wie §41 (Windows ohne `O_NOFOLLOW`, Hardlinks, Export zuerst auf der Platte, Server-Normalisierung
nur offline modelliert); zusätzlich ist der Nachweis semantisch, nicht bytegleich.

**Tests:** `tests/test_draft_raw_eml_{validate,save,client,docs}.py` mit `tests/raw_eml_fixtures.py`
(Standardbibliothek-Builder, unabhängig vom Produktcode) und den Fixtures von §41 (Subprozess-Grenze mit echtem
`run_himalaya`, echter Workspace-Lock-Guard über `OI_TEST_WORKSPACE_LOCK_ROOT`).

L1: [Paket-System-Map §13](../../../../docs/system-map/README.md).

---

## 43. Issue #88 — Sent-Items-Handoff für die Synthese (deterministischer Bundle-Teil)

**Ziel:** Neu synchronisierte ausgehende Mails sind Primärevidenz und sollen die Post-Batch-Synthese
erreichen, auch wenn die Inbox leer ist. Das Bundle liefert dafür nur den deterministischen Teil; Synthese,
Promotion in Vorgänge und das Ledger-Schreiben gehören der Consumer-Pipeline (extern, unverändert).
Issue #88 bleibt offen.

**Entscheidung (kein zweiter Schalter):** `sync-sent` liefert `new_count`/`new_items[]` immer; Default bleibt
Indexieren, es gibt kein `--synthesize` und keine zweite CLI. Die bestehende Pipeline braucht keinen Schalter,
weil der Trigger ein Dateivertrag ist (`handoff.pending_count`/`new-sent-items.json`).

**Module und Verträge:**
- [`scripts/core/sent_handoff.py`](../../scripts/core/sent_handoff.py) (neu): Handoff lesen/schreiben (atomar, ≤ 200),
  Ledger laden/anhängen, Thread-Schlüssel und Anker, `SentHandoffError` (`handoff_pending`/`handoff_invalid`/
  `handoff_deferred`), `SentSyncPartialFailure`, `SentIndexAppendError` (unverifizierter Append-Fortschritt),
  `durable_append_jsonl` (LF, `fsync`, Reparatur einer abgerissenen letzten Zeile).
- [`scripts/core/sent_indexer.py`](../../scripts/core/sent_indexer.py): `_sync_sent_items_for_date` zerfällt in
  `_collect_date_candidates` (nur lesen) und `_commit_sent_candidates` (Handoff, dann Index). `sync_sent_items`
  sammelt alle Fenster, committet einmal und liefert zusätzlich `new_count`, `new_items`, `handoff`. Öffentliche
  Signaturen, Eintragsschlüssel des Sent-Index und Rückgabetypen von `sync_sent_items_by_date(s)` sind unverändert.
- [`scripts/core/himalaya.py`](../../scripts/core/himalaya.py): `get_single_email_details` gibt `cc` zurück (das
  Cc wurde bisher abgefragt, aber verworfen) und `headers_complete` (nur additiv, Inbound-Semantik unverändert).
- [`scripts/core/modes/sync_sent.py`](../../scripts/core/modes/sync_sent.py): Envelope-Felder `new_count`,
  `new_items`, `handoff`, `write_state`, `since_requested`, `since_ignored`, `since_ignored_reason`,
  `effective_coverage_start`; `ok: false` mit `reason_code` bei `sync_invalid_count`,
  `backend_binding`, `handoff_pending`, `handoff_invalid`, `handoff_deferred`, `ledger_invalid`,
  `sent_index_alias_invalid`, `ledger_alias_invalid`, `handoff_alias_invalid` (statische Index-/Ledger-/
  Handoff-Aliase inkl. jeweiligem `.torn`-Sidecar; `alias_kind: unverifiable` bei Permission/IO ebenfalls
  fail-closed; Preflight vor
  Index-/State-Nutzung, Mailbox-Read und Handoff/Index), `sent_window_truncated`, `sync_invalid_since`,
  `sync_invalid_max_pages`, `sync_invalid_date`,
  `sent_initial_state_invalid`, `sync_no_progress`, `sync_window_failed` und `sync_failed` (Exit ≠ 0). Der Legacy-Tupel-Vertrag der Dependency-Injection bleibt
  und trägt `handoff`/`new_items_unavailable`.
- [`scripts/mail_desk_batch_cli.py`](../../scripts/mail_desk_batch_cli.py): Summary nennt `new_count`, `reason_code`,
  `write_state`, `since_*` und `handoff`-Zähler (keine Items; `new_count` fehlt bei `unknown`). `sync-sent
  --since ... --account ...` prüft die Lease und sendet ein stdin-Recovery-Manifest, kein direkter Modus.

**Zustandsautomat (Handoff-Item):** `neu erkannt` → *Handoff schreiben* → `pending` (Handoff **und** Index) →
*Consumer: Ledger-Zeile* → `consumed` (abgeleitet; die Datei wird erst beim nächsten Handoff mit neuen Items ersetzt). Ledger-bekannte Message-IDs
werden indexiert, aber nie übergeben. Ein Handoff mit offenen Items wird nie überschrieben oder erweitert.

**Crash-Vertrag:** Handoff vor Index. (a) Absturz nach Handoff/vor Index: Wiederholung erkennt dieselben Items,
Merge per Message-ID, kein Duplikat. (b) Absturz nach Index/vor Konsum: Items bleiben `pending`, `new_count` ist 0,
`pending_count` zeigt sie. (c) Wiederholungslauf: keine Duplikate in Handoff oder Index. Seit Issue #107 ist der
Consumer-Absturz zwischen dauerhafter Promotion und Ledger-Zeile über `core.sent_ledger.recover_promotion` mit dem
exakten Tripel `message_id` + `vorgang_ref` + `EVID-ID` prüfbar; Teil- und Mehrdeutigkeit stoppen. Bewusst weiter
offen: Exactly-once, konkurrierende Writer ohne Lease und manuelles Löschen des Handoffs. Detail:
[`log-schema.md`](../../references/log-schema.md#absturzfenster-sync-sent).

**Grenzen und Folgen:** Solange ein Handoff unkonsumiert ist, indexiert `sync-sent` keine weiteren neuen Items
(`handoff_pending`), also steht auch die Antwort-Abgleich-Basis (`sent-index.jsonl`) still, bis der Consumer das
Ledger schreibt. Mehr als 200 neue Items werden in 200er-Batches committet (älteste zuerst); der Rest bleibt
unindexiert und wird nach Ledger-Konsum erneut gescannt (`truncated`, Recovery-Aufruf, kein ID-Skip/Verlust).
Items mit `headers_complete: false` werden wie bisher indexiert, sind aber markiert; `cc`/`in_reply_to`/`references` sind
dort unbekannt. Der Draft-Pfad (`classifier.draft_manifest`) nutzt denselben Commit, schluckt nicht-Alias-Fehler
wie bisher und propagiert statische `*_alias_invalid`.

**Review-/Audit-Härtung (Folgecommit):**
- *Ein Commit je Aufruf:* `sync_sent_items_by_dates` liest alle Tage zuerst und committet einmal (ein Commit je Tag
  kollidierte mit dem eigenen unkonsumierten Handoff); ein scheiternder Tag schreibt dort nichts.
- *Fenster-Transaktion:* Jedes Datumsfenster arbeitet auf Kopien der bekannten Message-/Envelope-IDs; nur ein
  erfolgreich gelesenes Fenster gibt sie frei. Ein Fehler verwirft Kandidaten **und** ID-Marken, sonst würde eine
  später erneut gelistete Mail still übersprungen. Bei Teilfehlern nach mindestens einem erfolgreich gelesenen
  Tag sichert `data/mail-desk/sent-sync-checkpoint.json` (`schema_version: 1`, `account`, `folder`,
  `coverage_start`, `completed_dates`, `candidates`) die bereits gelesenen Fenster atomar (`checkpoint_saved`,
  `checkpoint_days` im Fehler-Result/`sync_window_failed`-Envelope), ohne `new-sent-items.json`,
  `sent-index.jsonl` oder `covered_through` zu verändern; der Rerun überspringt gecachte Tage, korrupte/unpassende
  Checkpoints werden verworfen und nach erfolgreichem Gesamt-Commit gelöscht.
- *Überhang:* Mehr als 200 neue Items werden in **200er-Batches** committet (älteste zuerst): 200 übergeben und
  indexiert, Rest unindexiert; `truncated`/`deferred_count` plus Recovery. Nach Ledger-Konsum wird der
  Watermark-Tag erneut gescannt und der nächste Batch erzeugt (kein Skip, kein Verlust); offenes Pending bleibt
  `handoff_pending` fail-closed, Crash-Vertrag Handoff-vor-Index bleibt. Seiten werden paginiert; nach
  `max_pages` volle Seite ⇒ `sent_window_truncated` (kein Watermark-Advance).
- *Coverage-Schranke:* `sent-sync-state.json` (`initial_start`, `covered_through`) wird vor dem ersten Read
  bzw. jeder Rückspulung **vor** Handoff/Index geschrieben; nach dem Append rückt sie nur über einen
  zusammenhängenden angeforderten Prefix und nie über heute/Punktabfragen vor. Ein Crash davor lässt die
  konservative Schranke stehen. Source-Fenster (`window_date`) statt Header-Datum bestimmt Grenzen/Recovery;
  das Legacy-`sent-sync-initial-start.json` wird non-destruktiv migriert; Altbestand `initial_start:null` mit
  `covered_through` ist nicht sicher migrierbar (auch der Wasserzeichen beweist keine lückenlose Untergrenze)
  und fail-closed `unsafe_null_initial_migration`. Fehlt bei bestehendem Index jede State-Datei, fail-closed
  `sent_initial_state_required` in **allen** Einstiegen (Default, `dates`, Report, Singular/Plural) und
  unabhängig von einem parsebaren `at`; eine bloße Quarantäne reicht nicht. Nur ein vom Operator verifiziertes
  `since` (exakter Start, nie `min(Watermark, since)`, keine Punktdaten/CLI-Defaults) oder ein
  wiederhergestellter valider State erlaubt den Resync; datierte APIs reichen `since` durch, Tage davor sind
  fail-closed. Recovery bevorzugt über den Wrapper `sync-sent --since ... --account ...` (maschinelle
  `verify_workspace_lock`-Prüfung vor Read/Write, stdin-Manifest); nur ohne Wrapper direkt mit
  `--input`/`--stdin`, explizitem Account, ohne `--sync-sent` und unter derselben gehaltenen/verifizierten
  Lease. Ein jüngeres `since` wird nicht angewendet; der Envelope meldet `since_ignored`,
  `since_ignored_reason` und `effective_coverage_start`, älter/gleich wird angewendet. Jeder originale
  State/Marker wird vor Merge auf Future
  geprüft; `covered_through` gleich heute wird vor dem Read auf gestern zurückgesetzt. Malformed/null/future
  State nur autorisierte Reparatur/Quarantäne (valides Schema-JSON, konservativer verifizierter älterer Start),
  kein `since`-Bypass eines malformed State; `since` mit Zeitanteil ist ein Formatfehler. Ungültige Mail-Header werden beim
  optionalen Draft-Sent-Sync nur akzeptiert, wenn sie als echtes ISO-/RFC-2822-Datum parsebar sind (kein
  Fallback 2026-01-01), und brechen keinen vollständigen Sync ab; der Draft-Pfad schluckt nicht-Alias-Fehler wie
  bisher, propagiert aber statische `*_alias_invalid` (Inbound-Semantik unverändert). Das out-of-bound-Seitenende ist eine offline nicht verifizierte
  Adapter-Annahme; Abweichungen bleiben fail-closed.
- *Kein Prune-Write:* Konsumierte Items werden nur abgeleitet ignoriert (`consumed_ignored`); die Datei wird nur
  ersetzt, wenn neue Items übergeben werden und nichts Unkonsumiertes pending ist. `handoff_pending` lässt den
  Handoff byte-gleich, 0 neue Items schreiben nichts.
- *`handoff.state`:* in allen Envelopes `none|written|pending|invalid|unknown`; die Ablehnungsursache steht in `reason_code`
  (`sync_invalid_count`, `backend_binding`, `handoff_pending`, `handoff_invalid`, `ledger_invalid`,
  `sent_index_alias_invalid`, `ledger_alias_invalid`, `handoff_alias_invalid`, `handoff_deferred`,
  `sent_window_truncated`, `sync_invalid_since`, `sync_invalid_max_pages`, `sync_invalid_date`,
  `sent_initial_state_invalid`, `sync_no_progress`, `sync_window_failed`, `sync_failed`). Statische Aliase von
  Index/Ledger/Handoff (jeweils inkl. `<datei>.torn`-Sidecar) werden in allen Einstiegen vor Index-/State-Nutzung,
  Mailbox-Read und jedem Handoff-/Index-Write geprüft; `alias_kind: unverifiable` (Permission/IO) ist ebenfalls
  fail-closed; `write_state` bleibt `none|state`, keine automatische Löschung, ein Rerun ohne manuelle Reparatur
  scheitert identisch; `handoff.file` bleibt der Handoff-Pfad (`alias_file` separat). Consumer-Reads
  `load_ledger`/`load_pending_handoff`/`load_sent_index`/`read_handoff` fail-closed vor dem Lesen; der Classifier
  propagiert einen Index-Alias statt `needs_reply: true`.
- *Validierung:* Handoff vollständig schema- und identitätskonsistent (`read_handoff`) **gegen die kanonischen
  Grenzen** (200 Items, 50 References, 100 To/Cc, 1000 Betreffzeichen) — ein dateieigenes höheres `max_items`
  erweitert nichts, Überlängen sind `handoff_invalid`; Ledger-Zeilen strikt gegen das Schema (`load_ledger`,
  `ledger_invalid`), die **erste gültige Zeile je Message-ID** gilt für alle Indizes (eine widersprüchliche
  Dublette führt keinen Thread-Anker ein); Pending-Items eines fremden Kontos verweigern den Lauf.
- *Abgerissene Zeilen:* zeilenweise Byte-Dekodierung (ein halbes UTF-8-Zeichen macht keine Datei unlesbar); ein
  unparsbarer Rest wandert vor dem nächsten Append ins Sidecar `<datei>.torn`, vollständige Einträge bleiben.
- *Immer geformt:* `new_count`/`new_items`/`handoff` auch im Legacy-Tupel, in Bindungs-, Manifest-, Lese-, Ledger-
  und Append-Fehlern (`ok: false`, nie als Erfolg). `write_state` unterscheidet in Fehler-Envelopes `none`
  (Ablehnung vor jedem Write), `state` (nur Coverage-Marker/-Schranke, kein Handoff/Index) und `unknown`
  (Schreibfehler, auch ein Handoff-Write nach möglicher atomarer
  Publikation; Plattenstand unverifiziert; dann `new_count: null`, `new_items_unavailable: true`), statt
  pauschal null Writes zu behaupten; `partial` ist reserviert. Ein scheiterndes Datumsfenster und eine volle
  Envelope-Seite brechen den Lauf vor jedem Handoff-/Index-Write ab (`sync_window_failed`/`sent_window_truncated`).
- *Manifest und Bindung:* ein ungültiger `count` (`sync_invalid_count`) und eine fehlende oder nicht passende
  Backend-/Account-Bindung (`backend_binding`) liefern das vollständige Fehler-Envelope ohne Mailbox-Zugriff;
  auch der Legacy-Tupel-Pfad trägt `handoff` und `new_items_unavailable`.
- *Konsumvertrag:* `load_pending_handoff` (validiert, frisch verankert, Vorfahren zuerst, `waits_for`) und
  `record_synthesized` (löst den Anker beim Schreiben erneut gegen das aktuelle Ledger auf).
- *Dauerhaftigkeit:* Der Crash-Vertrag meint Prozess-Absturz; nach dem Handoff-Replace läuft ein best-effort
  `fsync` des Verzeichnisses (no-op, wo nicht möglich). Stromausfall ist nicht garantiert.

**Tests:** `tests/test_sent_handoff.py` (Neu-Erkennung bei 0/1/n, Cc, Bounds, atomarer Write, drei Crash-Fenster,
Wiederholung, Ledger-Dedupe, Thread-Anker (inkl. Vorgangs-Verfeinerung im selben Thread), Envelope-/Exit-Vertrag,
Himalaya-Cc, Mehrtages-Commit, transaktionale Fenster-ID-Marken, Überhang-Verweigerung und Recovery per
Python-Datumsfenster, Handoff-/Ledger-Validierung inkl. kanonischer Item-/Feldgrenzen und untrusted Typen,
Fehler-Injection (Handoff-Publish nach Replace, Append) mit `write_state: unknown` und Wiederanlauf,
abgerissenes UTF-8, Reply-Neuauflösung; zusätzlich Coverage-Schranke/Multi-Day-Deferral, alter Backfill mit
jüngerem Watermark, 201/250-Batches, Batch-Crash/Retry, `since`/Initialmarker, Seiten-Pagination inkl.
out-of-bound/Transportfehler, Item-Budget mit erreichbarer Recovery sowie fehlender State + bestehendem Index
über alle Einstiege (auch unparsebares `at`), `since` älter/jünger als der Watermark, Start vor `since`,
byte-gleicher pending Handoff, `since_ignored`-Envelope-Hinweis (älter/gleich/jünger) und der geprüfte
`--input`/`--stdin`-Recovery-Aufruf) plus die bestehenden
`test_sent_sync_watermark.py`, `test_sent_indexer_account_binding.py`, `test_batch_runner_modes.py`.

L1: [Paket-System-Map §14](../../../../docs/system-map/README.md).

Issue #107 erweitert denselben Ledger additiv um Outcome/Provenienz, begründeten `no_evidence`-Konsum,
den gestuften Legacy-Import und die Promotion-Recovery; siehe §45. Der Crash-Vertrag Handoff-vor-Index
bleibt unverändert.

## 44. Issue #103 — CLI-Batch-Skip über `envelope thread` und Transportzähler

**Ziel:** Die Login-Flut großer Postfächer senken, ohne einen zweiten
IMAP-Transport: bekannte Envelopes sollen ohne Einzel-Read übersprungen werden.
Ein einmaliger `himalaya envelope thread -f <folder> -o json`-Prozess pro Scan
liefert die dazu nötige `id → message-id`-Map. **Kein** `imaplib`, keine
Credentials, kein `UIDVALIDITY`, kein Cache über den Scan hinaus; PR #101 und
die MIME-/Anhangsstrecke bleiben unberührt. `envelope thread` ist **v1-only**;
`_scan_unprocessed_emails` prüft vorab via `_is_active_v3_profile()` und
bewahrt unter v1 die eager `['thread', 'list', ...]`-Aufrufreihenfolge,
während unter v3 `v3_envelope_skip_entry` direkt inline ausgewertet wird (kein
`envelope thread`/`-s 500`-Subprozess); `load_envelope_thread_map` bleibt für
direkte Aufrufer erhalten (§47); ein Fehler deaktiviert weiterhin nur den
Accelerator.

**Module und Verträge:**
- [`scripts/core/known_skip.py`](../../scripts/core/known_skip.py) (neu):
  `is_well_formed_message_id` (normalisiert: genau ein `@`, keine Leer-/
  Steuerzeichen, keine `<`/`>`, nichtleere Seiten, Domain nicht `generated`),
  `parse_envelope_thread_map`, `load_envelope_thread_map`,
  `thread_map_hit`, `v3_envelope_skip_entry`, `canonical_envelope_id`.
- [`scripts/mail_desk_batch_runner.py`](../../scripts/mail_desk_batch_runner.py):
  `_scan_unprocessed_emails` nutzt `_is_active_v3_profile()` sowie
  `_ListedEnvelopes`/`_listing_profile`, um bei `skip_known` unter v1 eager
  genau eine Map pro Scan vor dem Listing zu bauen und unter v3
  `v3_envelope_skip_entry` inline zu nutzen, und prüft vor jedem Einzel-Read
  `id` + `subject` + Index-Treffer (`skip_known=False` überspringt nie). Nur
  die Facades für `inspect`/`draft`/`pipeline` laufen in einer
  `transport_stats_session`; das Ergebnis trägt `transport_stats`, und eine
  Nachbedingung macht ein verschlucktes Blocked-Flag wieder zum strukturierten
  Abbruch. `execute`/`verify`/`search`/`sync_sent` bleiben unverändert.
- [`scripts/core/himalaya.py`](../../scripts/core/himalaya.py):
  `TransportStats`, `transport_stats_session`, `classify_himalaya_command`,
  `item_envelope_id`; `run_himalaya` zählt jeden erfolgreich erzeugten
  Prozessstart, Retry, Fehler und die Dauer je Kommandoklasse. `start_process`
  führt Budgetprüfung, Blockprüfung und `Popen` unter einem Spawn-Lock aus; der
  zweite aufeinanderfolgende Transportfehler wird sofort als
  `mailbox_transport_blocked` geworfen. Item-Timeouts
  (`message read`/`message export` mit Envelope-ID) laufen getrennt als
  Item-Fehler; erst fünf ohne Fortschritt blocken. Die Session wird über
  kopierte `contextvars` in Inspect-Threadpools getragen.
  Classifier-Full-Read, Sent-Sync und Attachment-Raw-MIME reichen den Block
  unverändert weiter. `read_error_reason` markiert Item-Fehler begrenzt
  (`timeout`/`read_failed`).
- [`scripts/core/progress.py`](../../scripts/core/progress.py):
  `BatchProgressTracker`, `read_runner_progress`,
  `settle_stale_runner_progress`, `abort_active_trackers`; persistierter
  Owner-Pid, Liveness-Settlement verwaister `running`-Zustände und
  `interrupted_previous_run` als begrenzte Identität des unterbrochenen Laufs.

**Fail-closed-Regeln:**
- **F1:** Map nur aus genau einem Prozess mit Exit 0, innerhalb 60 s und
  gültigem JSON-Array aus `[source, target, weight]`-Tripeln; jedes Element
  braucht genau drei Positionen, zwei Node-Objekte und ein ganzzahliges Gewicht
  `0..255`, sonst ganze Map verwerfen.
- **F2:** Nur dezimale `id != "0"` ohne umgebende Leerzeichen mit genau einer wohlgeformten Message-ID;
  Wohlgeformtheit auf der normalisierten Form. Eine wiederholte `id` bleibt nur
  erhalten, wenn alle Vorkommen gültig und identisch sind; abweichende **oder
  ungültige** Duplikate entfernen die `id` vollständig.
- **F3:** Bindung nur bei gleicher `id` **und** identischem `subject` aus beiden
  CLI-Ausgaben; führende Nullen sind signifikant (`0007` ≠ `7`) und erzwingen
  einen Einzel-Read. Sonst Einzel-Read.
- **F4:** Ein Map-Treffer erzeugt nie `collected` und fließt nie in Index,
  Journal, Evidence oder Anhänge; er unterdrückt höchstens den Einzel-Read.
- **F5:** Fehlt die `id` oder passt das Subject nicht, ist der Status unbekannt:
  Einzel-Read, nie „neu“ oder „bekannt“.
- **F6:** Bereits der zweite aufeinanderfolgende Transportfehler wird sofort als
  strukturierter Abbruch (`mailbox_transport_blocked`) ausgelöst; es folgt kein
  weiterer CLI-Start, und Fallback-/Sammelpfade dürfen ihn nicht verschlucken.
  Item-Timeouts sind hiervon ausgenommen (siehe Item-Isolation unten).
  Budgetprüfung, Blockveröffentlichung und `Popen` laufen unter demselben
  Spawn-Lock: parallele Worker können den letzten Budgetplatz nicht doppelt
  belegen und nicht nach veröffentlichtem Block starten. Explizites Start-Budget
  (`transport_start_budget`/`--transport-start-budget`, Default 10.000). Die
  Session gilt nur für `inspect`/`draft`/`pipeline`; `execute`, `verify`,
  `search` und `sync_sent` bleiben unverändert.

**Item-Isolation (Follow-up 2026-11-13):** Ein Timeout von `message read` oder
`message export` für genau einen Envelope ist ein Item-Fehler, kein
Transportausfall: `run_himalaya` erkennt die Bindung über die Kommandoklasse und
die dezimale Envelope-ID, zählt den Fehler in `transport_stats`
(`consecutive_item_failures`) und lässt den Lauf weiterlaufen, damit der
Preview-Fail-safe des Draft-Pfads das Item als Review-Kandidat bleibt
(`read_error_reason: "timeout"`, `read_escalation.fallback: "preview"`,
`read_escalation.reason: "timeout"`; der persistierte `error.type` bleibt
`RuntimeError`). Erst
`ITEM_FAILURE_MAX_CONSECUTIVE = 5` Item-Timeouts **ohne dazwischenliegenden
erfolgreichen Befehl** blocken mit
`consecutive_item_failures_without_progress`. Netz-/Start-/Stdin-Fehler und
Timeouts von `envelope list`/`envelope thread`/`folder list` behalten den
unveränderten Zwei-Fehler-Schwellwert `two_consecutive_transport_errors`; der
Guard wird nicht abgeschwächt, und `mailbox_transport_blocked` bleibt der
einzige strukturierte Abbruchzustand. Als Fortschritt zählt jeder erfolgreiche
Befehl, auch der Preview-Read des nächsten Items; eine Folge, in der nur
Full-Reads timeouten, blockt daher nicht, sondern erzeugt Review-Items. Ein
Item-Timeout setzt einen bereits laufenden Transportfehler-Zähler nicht zurück
(konservativ): Netz → Item-Timeout → Netz blockt weiterhin.

**`transport_stats` (nur Zähler und begrenzte Zeit-/Exit-Werte):**
`process_starts`, `retries`, `errors`, `consecutive_transport_errors`,
`consecutive_item_failures`, `start_budget`, `blocked`, `block_reason`,
`block_trigger` und `commands` je Kommandoklasse (`envelope list`,
`envelope thread`, `message read`, …) mit unverändertem Dreischlüssel-Format
(`starts`/`retries`/`errors`). Additiv liefert `command_telemetry` je Klasse
`starts`, `retries`, `errors`, `duration_ms_total`, die letzten
`TRANSPORT_DURATION_SAMPLES = 20` Dauern, `last_duration_ms`,
`last_exit_code` und `last_reason_code`. `block_trigger` nennt Kommandoklasse,
Envelope-ID, Dauer, Exit und Reason des auslösenden Aufrufs; der
`TransportBlocked`-Envelope führt ihn als `transport_trigger`.
`duration_samples_per_command` nennt das Sample-Limit (20). Bei einem
Start-Budget-Block ist der Trigger synthetisch (Klasse/Reason, Dauer/Exit
`null`). Keine Mailinhalte, keine Header, keine Message-IDs. Der Batch-CLI-
Wrapper reicht `transport_stats` (nur Zähler und begrenzte Metadaten) in seiner
kompakten Summary durch.

**#103 D1 erster Teilschritt: `starts_by_purpose` (Telemetrie, additiv):**
`transport_stats` trägt zusätzlich `starts_by_purpose` mit allen neun
geschlossenen Zwecken (`thread_map`, `list`, `scan_preview`, `scan_inventory`,
`full_read`, `full_inventory`, `evaluation_raw`, `id_fallback`, `other`) und
ganzzahligen Werten (auch 0, deterministisch sortiert). Jeder erfolgreiche
Prozessstart zählt genau einen Zweck
(`sum(starts_by_purpose.values()) == process_starts`); `retries` bleibt
Teilmenge und ist kein zusätzlicher Summand. Ein Retry ist ein zweiter Start
desselben Zwecks, eine fehlgeschlagene Kinderzeugung zählt weder Start noch
Zweck, ein unbekannter Zweck stoppt mit `ValueError` vor jedem Prozess, und der
diagnostische Spawn zählt als `other`. Der Block-Snapshot enthält denselben
Stand. Nur Zwecknamen und Ganzzahlen, keine argv/Header/Message-IDs; der
Review-Payload und der Review-Hash bleiben unverändert. Ausdrücklich **nicht**
Teil dieses Teilschritts: `scan_counts`, 10054-Zähler und Spitzenrate.

**#103 D1/P1 zweiter Teilschritt: EML-Preview statt Doppel-Read (Draft-Default `True`, aktiv seit 2026-11-25):**
Im Draft (`allow_eml_details`, Config-Schlüssel, Default `True` seit der
Owner-Freigabe 2026-11-25, validiert vor jedem Mailboxzugriff) darf ein
abgeschlossener `scan_inventory`-Export den Preview-Read ersetzen, wenn
`_details_from_eml` Textgleichheit für die getestete Eingabeklasse belegt.
Belegbasis ist ein **Modell**: die goldenen Paare stellen den erwarteten
CLI-Text dar; es gibt keine reale CLI-Referenzaufnahme für die erweiterte
Klasse. P1 ist damit im Draft aktiv; ein explizites
`allow_eml_details=false` bleibt der vollständige Opt-out, und das separate
boku-user-Gate misst das Live-A/B.

**P1ext (2026-11-24): erweiterte reale Mailklasse.** Die boku-user-Referenz fand
auf der strikten Klasse **0/7** Treffer (7/7 gefaltet, 7/7 RFC 2047, 7/7
`multipart/*`, 7/7 Body > 30 Zeilen; 5/7 `has_attachment=false` → Branch
strukturell unerreichbar). Die Klasse ist daher bewusst erweitert (keine
Aktivierung): RFC-5322-Unfolding mit genau einem Leerzeichen; rohe 8-bit-Header
→ `None`; RFC 2047 nur für Subject/From/To/Cc/References (Date/In-Reply-To nur
Unfold+Strip; fehlerhafte Wörter → `None`); Adressnormalisierung auf die
CLI-Darstellung (Quotes entfernt, Whitespace kollabiert, ungültige Adressen →
`None`); genau ein eindeutiger `text/plain`-Teil (single-part,
`multipart/alternative` mit genau einem direkten `text/plain`,
`multipart/mixed`/`related` mit genau einem Textteil; ein Teil mit `name=`/
`filename=` oder Disposition außer absent/`inline` ist nie Body; HTML-only,
mehrere Kandidaten, Anhang-only → `None`); Charset pro Teil aus der
geschlossenen Liste `us-ascii`/`ascii`/`utf-8`/`iso-8859-1`/`latin-1`/
`windows-1252`/`cp1252`/`iso-8859-15` strikt dekodiert (unbekannt/kaputt,
doppeltes `charset`, `format=flowed`/`delsp` → `None`); früherer
Header-Separator, gemischte Zeilenenden → `None`; Preview via `splitlines()` auf
`preview_lines` truncaten; Message-ID roh und normalisiert paritätsgeprüft.
Unverändert: Inventar-Passthrough, kein email-Policy-Defect-Scan,
`full_body`/`raw_eml`-Zweig, `has_attachment=False` (1 Read, 0 Exporte),
nicht-Draft-Aufrufer und Helper-Default `False`. Bei Opt-in: Qualifiziert 1
Start (`scan_inventory`), `scan_preview` 0; nicht qualifiziert 1 Export + 1 Read
ohne Re-Export. Known-Skip, Barrier-/Quarantäne-Ergebnis und Review-Hash bleiben
opt-in-unabhängig gleich.

**P1parity (2026-11-25): reale Feldparität.** Die erweiterte Referenz maß
Klassenzulassung 6/7, volle Feldparität 1/6 und produktionswirksam 2/7 (0/2 voll
paritätisch). Diese Runde gleicht die belegten Abweichungen an: Preview mit
CLI-stdout-Semantik (Body + Prozess-Terminator-Zeile vor `splitlines`;
M09-gestütztes Modell, ohne/mehrfache Schlussumbrüche modelliert, nicht
live-belegt), Adressform ohne Anzeigenamen ohne `<>` (Namen bleiben; Gruppe/
Kommentar/leeres Element/`casefold`-Duplikat, zitierter Local Part und Komma im
Angle-Block → `None`), `References` ohne alle Klammern mit
Guard gegen angrenzende/unbalancierte Klammern und Kommas (`In-Reply-To`
unverändert), `Date` nur in der verankerten Referenzform
`Thu, 01 Jan 2026 00:00:00 +0000` mit konsistentem Wochentag (sonst `None`).
Die geschlossene Einzelanhang-Klasse (genau ein über
`find_mime_part_by_locator` aufgelöster Datei-Anhang, echte
`Content-Disposition: attachment`, expliziter nicht-
`image/*`/`application/octet-stream` `Content-Type`, `filename ==
original_filename` ohne Pfadanteil, belegbares `downloads-dir`) erhält die
CLI-Zeile nach den Body-Zeilen und vor der Terminator-Zeile, vor der
`preview_lines`-Kürzung. Mehrfachanhang, Inline-Bilder, octet-stream und
unbelegbare Konfiguration bleiben `None`. Seit der Owner-Freigabe 2026-11-25
ist P1 aktiv (Draft-Default `True`, ein vermeidbarer Read je
Einzelanhang-Treffer); explizites `false` bleibt der Opt-out. Die `References`-Abweichung
(`+6`, 2/7) ist mit der Klammerregel adressiert, aber nicht live nachgewiesen.
Keine Live-Behauptung; die reale Referenz nach dieser Runde ist noch zu
wiederholen.

**P1refs (2026-11-25): Einzel-ID-`References` mit Klammern.** Genau eine ID in
spitzen Klammern liefert exakt dieselbe 43-Zeichen-Form (43 = 43); mehrere
Whitespace-getrennte IDs bleiben ohne alle `<`/`>`; eine einzelne ID ohne
Klammern bleibt unverändert. `In-Reply-To` bleibt unberührt, die Guards (Komma,
angrenzende `><`, unbalancierte/nested Klammern, leere Eingabe, nicht
dekodierbare RFC-2047-Wörter) sind unverändert. Die fokussierte Paritätssuite
umfasst 166 Tests. Keine Live-Behauptung; seit 2026-11-25 ist P1 aktiv
(Draft-Default `True`), die Live-A/B-Messung läuft separat in boku-user.

**P1 aktiv (Draft-Default `True`, 2026-11-25):** Die ausdrückliche
Owner-Freigabe aktiviert P1 im Draft. Ein Klassentreffer ersetzt den
Preview-Read (1 `scan_inventory`, `scan_preview` 0, ein vermeidbarer Read
weniger); ein explizites `allow_eml_details=false` bleibt der vollständige
Opt-out (Export + Read) und ist feldgleich zum bisherigen Ergebnis. Unverändert:
geschlossene Einzelanhang-Klasse, Ausschlüsse/Fallbacks, `has_attachment=false`
(1 Read, 0 Exporte), Helper-/API-Defaults `False` und keine EML-Bytes in
Manifest, `batch-inspected.json`, Progress, Index, Journal, Evidence oder Logs.
Die Live-A/B-Messung läuft separat in boku-user; hermetische Basis sind 166
Paritätstests plus die neuen Default-Tests, eine live beobachtete Einzel-ID-
`References` liegt nicht vor.

**#103 P2: Quellen-Reuse im frischen Draft-Scan (privat, eine Scan-Lebensdauer):**
`core/scan_source_reuse.py` hält die bereits für den Scan exportierten EML-Bytes
in einem privaten, nicht serialisierbaren `ScanSourceContext` (kein `dict`,
keine Persistenz, kein globaler Cache, keine Datei). Identität je Quelle:
interner, nicht persistierter Scan-ID, effektiver Account inklusive Default-Fall,
exakter Ordner, kanonischer Locator (Envelope-ID) und eigene normalisierte
Message-ID; `bind` parst zusätzlich die **EML-eigene** Message-ID und bindet nur
bei genau einer normalisierten, übereinstimmenden ID — fehlend, doppelt,
unparsebar oder abweichend → kein Bind. Jede fehlende, doppelte, mehrdeutige
oder abweichende Bindung liefert `None`, nie fremde Bytes. Grenzen (für Tests
injizierbar): `MAX_RAW_EML_BYTES` (10 MiB) je EML,
`target_count × MAX_RAW_EML_BYTES` gesamt und höchstens `target_count` gehaltene
Quellen; Überschreitung verwirft die Quelle, keine Truncation.
`get_single_email_details(..., raw_eml_sink=…)` ruft den Sink nach erfolgreichem
Export im `inspect_attachments`-Zweig; ein Sink-Fehler erreicht den Read nie,
der Default `None` bleibt byte-identisch. Der Scan-Export bleibt **unbeschränkt**
wie vor P2: die Inventur eines übergroßen Items bleibt `available`/`none`, nur
der Kontext verwirft die Quelle. Der Scan bindet nach dem Read, verwirft
bekannte/geskippte Items sofort und behält nach `assess_and_quarantine` nur die
sauberen, selektierten Items; `finally` löscht Bytes und Metadaten. Full-Text
leitet die Details aus denselben Bytes über den injizierten Reader
(`raw_eml`-Zweig, `read_level: "full_body"`) ab, aber nur bei aktivem Gate
`allow_scan_source_full_text=True` (Default `False`, validiert vor jedem
Mailboxzugriff), in der **modellierten, nicht live-belegten** Paritätsklasse
(`eml_full_text_parity`: non-multipart `text/plain`,
`us-ascii`/`ascii`/`utf-8`, 7bit/8bit, keine Faltung/RFC-2047, genau eine
Message-ID, nichtleerer Body) und wenn `assess_email` den erstmals sichtbaren
Volltext sauber und unverkürzt bewertet; Gate aus, Quarantäne, fehlende
Abdeckung, Paritäts-Ablehnung oder Transport-Block → regulärer Full-Read
(Transport-Block wird re-raised), kein neuer Quarantäne-/Review-Pfad,
Review-Hash unverändert. Evaluation-Reuse bleibt unabhängig aktiv, konsultiert
`source_lookup` erst nach feststehender Identität und führt alle bestehenden
MIME-/Policy-/Lease-/Hash-/Handoff-Prüfungen unverändert auf denselben Bytes
aus; andere `install_draft_attachment_evaluations`-Aufrufer bleiben ohne
`source_lookup`.

**#103 P2 E1: eigener Full-Read-Export als Quelle (Default).** Für jeden
frischen Scan installiert `run_draft_mode` einen **inneren** Bind-Wrapper um den
Full-Reader. Bei `full_body=True` hängt er den bestehenden `raw_eml_sink` an,
sammelt die Exportbytes und bindet sie nach dem Aufruf über
`context.bind(envelope_id, folder, account, details["message_id"], bytes)` —
nur bei nichtleerer Message-ID und nur, wenn `lookup(...)` für dieselbe Identität
noch nichts hält (kein Doppel-Bind, keine Poisoning-Kaskade). Sink- und
Bind-Fehler ändern das Leseergebnis nie; Preview-Aufrufe bleiben unberührt.
Damit findet der bereits aktive `source_lookup` der Evaluation die Bytes des
eigenen Exports: bei `full_read`/`full_inventory` unverändert entfällt
`evaluation_raw` (projiziert aus der A-Diagnose: −3 Starts im A-Lauf; keine
erneute Live-Messung).

**#103 P2 E2: Full-Body aus dem eigenen Export (nur Gate `True`).** Der
**äußere** Full-Text-Wrapper setzt `allow_full_body_from_export=True` nur bei
aktivem Gate und nur für `full_body=True`, und nur wenn für dieses Item keine
gehaltene Scan-Quelle vorliegt. Eine gehaltene, aber abgelehnte Quelle
(Parität, Injection-Barrier, Ableitung) hält den Export-Reuse aus: ihre Bytes
wären identisch und trügen dasselbe Urteil. `get_single_email_details` liefert
dann nach erfolgreichem Inventar-Export und vor dem CLI-Read den Full-Body aus
der gemeinsamen `raw_eml`-Ableitung (`_details_from_raw_eml`,
`read_level: "full_body"`), wenn `eml_full_text_parity` gilt **und**
`eml_own_message_id` exakt der normalisierten `fallback_envelope["message_id"]`
entspricht. Paritäts-Ablehnung, fehlende/abweichende ID, unvollständige
Inventur oder Ausnahme → unveränderter Read (Transport-Block re-raised).
Reihenfolge: Bind-Wrapper innen, Full-Text-Wrapper außen. Hit-Zahlen (nur Gate
`True`): Scan-Quellen-Hit (gehaltene Quelle akzeptiert) `scan_inventory` 1,
`full_inventory`/`full_read`/`evaluation_raw` 0 — der Full-Read startet nicht;
Eigener-Export-Hit (keine gehaltene Quelle, Parität **und** ID passen)
`full_inventory` 1, `full_read`/`evaluation_raw` 0 (`scan_preview` 1,
`scan_inventory` 0 in der Kohorte `has_attachment=false`); sonst regulärer
Full-Read, ggf. `full_*` > 0.
Default-Hit-Zahl (Gate `False`, Kohorte `has_attachment=false`): `scan_preview` 1,
`scan_inventory` 0, `full_inventory` 1, `full_read` 1, `evaluation_raw` 0.
`count < 1` erzeugt keinen Kontext. P1
ist im Draft aktiv (Default `True`) und ungekoppelt; P2 ruft
`_details_from_eml` nicht auf. Keine EML in Manifest, `batch-inspected.json`,
Progress, Index, Journal, Evidence oder Logs. Tests:
`tests/test_issue103_p2_source_reuse.py` (49 Fälle).

**#103 P3: Preview-first für bekannte Lücken (`scan_profile`, Draft-Opt-in):**
`scan_profile` (Default `balanced`; nur `balanced`/`known_heavy`, validiert vor
jedem Mailboxzugriff) wählt die Scan-Sequenz; eine automatische Profilwahl gibt
es nicht. Nur `known_heavy` **mit** `skip_known` liest nach einem Map-Miss genau
eine Preview ohne Export (`preview_only=True`). Ein Index-Treffer erhöht
`known_count`/`skipped_known` und überspringt ohne Export und ohne zweiten Read;
sonst bleibt die Vorschau, `has_attachment is False` braucht keinen Export, und
nur bei Anhangbedarf folgt genau ein Inventar-Export
(`complete_scan_inventory`), der die kanonische Inventur in die Vorschau merged.
Die EML-eigene Message-ID wird vor Merge/Sink mit der Preview-ID verglichen;
Drift oder unprovable ID → keine Vermischung, kein Sink, regulärer Export+Read
für dieses Item. Ein Export-Fehler lässt die Vorschau gültig und setzt
`attachment_inventory_unavailable` wie heute. Der Export geht über den
bestehenden Sink an den `ScanSourceContext` (Bind mit der Preview-ID, P2-Budget-
und Identitätsprüfung). Beide Scan-Schleifen, `inspected_eids`, Target/Abbruch
und die aggregierten Zähler bleiben unverändert; `balanced` ruft genau ein
`get_single_email_details` pro Item auf (keine Probe). Netto gegen `balanced`:
die historischen −1/±0-Zahlen galten vor der Aktivierung mit P1 aus bzw. auf
einem P1-Miss. Mit aktivem P1 ist `balanced` bei einem Klassentreffer
export-only (1 Start): bekannte Lücke `has_attachment is not False` ±0 gegen den
Treffer/−1 gegen den Miss, `has_attachment is False` ±0, unbekannt mit Inventar
+1 gegen den Treffer/±0 gegen den Miss (Preview + genau ein Export). Drift: 3
Starts gegen den Treffer, 4 gegen den Miss (mit P1 aus 4 statt 2). Leere
Preview-ID ohne Anhang: 1 Start, ±0; sonst Preview + regulärer Pfad = 2 gegen
den Treffer, 3 gegen den Miss. P2-Full-Text bleibt gegated, Evaluation-Reuse
bleibt aktiv. Tests:
`tests/test_issue103_p3_preview_first.py` (13 Fälle).

**P5 — Pacing/Backoff (explizit, Defaults unverändert):**
`TransportStats` erhält keyword-only `pacing_ms` (Default `0`),
`transient_backoff_s` (Default `2.0`, nur endlich positive Werte; `nan`/`inf`
abgelehnt) sowie optionale `clock`/`sleep` (bei `None` zur Aufrufzeit
`time.monotonic`/`time.sleep`). `start_process(..., pace=True)` wartet unter dem
Spawn-Lock die Restzeit bis zum Mindestabstand zwischen zwei realen,
nicht-Payload Starts der aktiven Batch-Session (`thread`/`list`/`read`/`export`
in Draft/Inspect/Pipeline), **Start-zu-Start**, prüft Block/Budget danach erneut
und aktualisiert die Referenz erst nach erfolgreichem `factory()`. `pace=False`
(Payload/APPEND, Diagnose) wartet nie und verschiebt die Referenz nicht;
Map-Skips starten keinen Prozess. Der transiente Retry-Backoff in
`run_himalaya` nutzt `transient_backoff_s × (attempt + 1)` über den
Session-Sleep; ohne Session bleiben `time.sleep` und `2.0`. Kein neuer Retry,
kein Timeout-/Auth-Retry, #112 (2/5) unverändert, APPEND genau einmal. Config
und CLI-Flags nur für `inspect`/`draft`/`pipeline`, validiert vor jedem
Mailboxzugriff; Pilot 250/5.0; `pacing_ms` ist auf 1 Stunde (3.600.000 ms,
`MAX_TRANSPORT_PACING_MS`) begrenzt — der Betreiber wählt den Wert darunter und
verantwortet die Wartezeit; `nan`/`inf` und
Zahlen jenseits des Float-Bereichs werden abgelehnt. Snapshot additiv `pacing_ms`,
`transient_backoff_s`, `pacing_waits`, `pacing_wait_ms_total`; der
Standalone-Client bleibt ohne Session. Tests:
`tests/test_issue103_p5_pacing.py` (22 Fälle).

**Fortschritt nach Kill:** `runner-progress.json` trägt additiv `pid` und
`heartbeat_at`. `core.progress.read_runner_progress` liefert eine read-only,
liveness-geprüfte Sicht: Ein `status: "running"` ohne lebenden Owner erscheint
als `aborted`/`progress.current_step: "interrupted"` mit `interrupted_at` und
genullter ETA, ohne die Datei zu verändern. `settle_stale_runner_progress`
(mutierend, im Kontext eines lease-gebundenen Laufs) schreibt den Zustand
atomar fest; ein neuer Tracker settle't vor dem eigenen Write und bewahrt die
Identität unter `interrupted_previous_run`. Beim regulären Prozessende beendet
`abort_active_trackers` noch laufende Tracker; ein OS-Kill wird über den
fehlenden Owner erkannt. Legacy-Zustände ohne `pid` bleiben unangetastet. Die
Pid-Prüfung ist best-effort: unbekannte oder nicht prüfbare Zustände gelten
konservativ als lebend; PID-Namespaces/-Reuse können einen toten Lauf als
lebend erscheinen lassen, nie umgekehrt. `heartbeat_at` ist informativ, kein
Liveness-Kriterium.

**Grenzen:** Die Gleichsetzung CLI-Envelope-ID = IMAP-UID ist eine
Implementierungstatsache der gebündelten `email-lib`-Generation und nicht
dokumentiert; `UIDVALIDITY` ist über die CLI nicht sichtbar. Ohne serverseitiges
`UID THREAD` fällt Himalaya auf clientseitiges Threading zurück (GroupWise), was
die Abdeckung senkt, aber F5 korrekt über Einzel-Reads hält. A6 (absender-
kontrollierte Message-ID) ist als Baseline akzeptiert; die bestehende
Skip-Klasse wird nicht erweitert. Die F6-Durchreichung in `core/drafts.py` ist
defensiv: die Drafts-API läuft normalerweise außerhalb der Batch-Transport-
Session und ist dort inert; innerhalb einer Session bleiben Ordnerliste,
Eindeutigkeitsprüfung, APPEND-/Readback-Journal und Replace-Lookup/Delete
fail-closed, und ein bereits erfolgter APPEND wird vor dem Block als
`appended_unverified` journaliert.

**Tests:** `tests/test_batch_runner_cli_batch_skip.py` (Normalisierung beider
Schreibweisen, echte `[source,target,weight]`-Struktur inklusive ungültiger
Duplikate, F1-F6-Negativa, AK1-Fixpunkt mit begrenzten Prozessstarts über die
Subprozessgrenze, AK2-Differenztest mit vollständigem
Vergleich aller `collected`-Datensätze, aggregierte Skip-Progress-Zeile,
threadübergreifender Transport-Kontext, atomare Budget-/Block-Barrieren,
Default-Budgetabdeckung des 2.500er-Fensters, F6-Weitergabe aus
Classifier-Full-Read und schreibfreie Inspect-/Draft-Abbrüche). Angepasste
Bestandstests patchen die Thread-Map hermetisch.
`tests/test_issue103_transport_item_isolation.py` pinnt die Item-Isolation
(zwei Item-Timeouts ohne Abbruch, F6 unverändert für Netz/Start/Liste, fünf
Item-Timeouts ohne Fortschritt), `command_telemetry`/`block_trigger` und die
Progress-Liveness (verwaister `running`-Zustand wird `aborted`, lebender Owner
und Legacy-Zustand bleiben unverändert).
`tests/test_batch_runner_mde2_hardening.py` pinnt zusätzlich, dass ein
Raw-MIME-Blocked-Fehler nicht als `fetch_failed` endet und kein Manifest
geschrieben wird.

**Feldkontrakt `messageId` im `envelope list` (versionstolerant, additiv):**
Der gebündelte lokale Himalaya 1.2.0 emittiert kein `messageId`; Upstream-master
exponiert `Envelope.message_id: Option<String>` als camelCase-JSON-Feld
`messageId`. `op_list_envelopes` liest `messageId`, toleriert die Snake-Case-
Variante `message_id` und ergänzt je Eintrag genau dann ein normalisiertes
`message_id` (klein, ohne spitze Klammern, über `normalize_message_id`, wohlgeformt
nach `is_well_formed_message_id`), wenn ein brauchbarer Wert vorliegt. Fehlend,
`null`, leer, ungültig, nicht-string oder widersprüchlich (beide Schreibweisen
abweichend, doppelte Envelope-ID mit Konflikt oder einer unbrauchbaren
Occurrence) erzeugt kein Feld; ein vorhandenes Snake-Case-`message_id` wird nur
kanonisiert, alle anderen Schlüssel und ihre Reihenfolge bleiben unverändert,
Nicht-Listen-Wurzeln und Nicht-Dict-Einträge gehen unverändert durch. Ohne
brauchbaren Wert bleibt der bestehende Identitätspfad (`envelope thread`-Map,
sonst `message read`) fail-closed; das Feld ist abgeleitete Bequemlichkeit, nie
dauerhafte Identität, Envelope-IDs bleiben Locator, Skip-Entscheidungen und
Windows-/CLI-Eigenheiten unverändert.
Prädikat-Owner ist `core.common.is_well_formed_message_id` (aus
`core.known_skip` re-importiert, identisches Verhalten).

L1: [Paket-System-Map §15](../../../../docs/system-map/README.md#15-issue-103-cli-batch-skip-über-envelope-thread-und-transportzähler).

---

## 45. Issue #107 — Ledger-Outcome, Legacy-Import und Crash-Idempotenz

**Ziel:** Die drei Bundle-Lücken aus Issue #88 schließen, ohne einen zweiten Index zu schaffen. Das
`sent-synthesis-ledger.jsonl` bleibt die einzige Konsum-/Dedupe-Wahrheit; keine Report-Sonderdatei, kein
Mailbox-/Netzwerk-/Consumer-Dokumentzugriff, keine realen Daten in Tests.

**Entscheidung:** Schema 1 bleibt und wird additiv erweitert. `outcome` (`synthesized`/`no_evidence`),
`source` (`synthesis`/`legacy_import`), `reason_code` und `evid_id` sind optional; eine Altzeile ohne
`outcome`/`source` gilt als `synthesized`/`synthesis`. Ein alter Reader lehnt neue Felder als `ledger_invalid`
ab (fail-closed); der installierte Bundle-Pin muss vor dem ersten erweiterten Write Issue #107 enthalten.

**Outcome:**
- `record_no_evidence(data_dir, items, reason_code=...)` konsumiert mit Begründungscode, aber ohne
  `vorgang_ref`/`anchored_to`/`evid_id` und mit `role: primary`. Kein Vorgang, kein EVID- und kein Thread-Anker;
  `by_thread_key`/`resolve_thread_anchor` überspringen solche Zeilen.
- `record_synthesized(..., evid_id=...)` schreibt `outcome: synthesized`, `source: synthesis`; Altaufrufe ohne
  `evid_id` bleiben kompatibel. `record_outcome` ist der gemeinsame Schema-/Konfliktkern.
- Konflikte: Leseindizes bleiben first-line-wins, aber neue Appends/Import/Recovery prüfen alle Zeilen
  (`all_by_message_id`) und stoppen mit `ledger_conflict`; identische Dubletten sind idempotent.

**Legacy-Import:** `scripts/core/sent_ledger.py` + `scripts/mail_desk_sent_ledger.py`.
1. Strikte JSONL-Inventarisierung (`status`, normalisierte `message_id`, Pflicht-`recorded_at`, optional
   `vorgang_ref`/`evid_id`/`reason_code`/`thread_key`); strukturelle Fehler ⇒ `legacy_inventory_invalid`,
   semantische Lücken (fehlende Triade, `no_evidence` mit EVID) ⇒ Dry-run-Konflikt. Dieselbe `evid_id`
   für zwei Inventar- oder Ledger-Message-IDs ⇒ `evid_shared_conflict`.
2. `build_legacy_import_plan` ist rein lesend: `entries` (`import`/`already_present`), `conflicts`, `summary`,
   `blocked`; `plan_id` bindet Target-Fingerprint (`target_workspace_id`), normalisiertes Inventar und die
   aktuellen Ledger-/Handoff-Bytes; der Report enthält keine absoluten Pfade.
3. `apply_legacy_import(..., approval=plan_id)` verifiziert die Lease und bindet das aufgelöste Ziel an exakt
   `<workspace>/data/mail-desk` (fremder Workspace, Traversal oder Symlink/Junction/Reparse ⇒
   `workspace_binding_invalid`) vor dem ersten Write, baut den Plan gegen den aktuellen Stand neu, stoppt bei
   Konflikt/abweichendem Token und hängt nur `import`-Einträge mit `source: legacy_import` an. Teilimporte
   werden über einen frischen Dry-run idempotent fortgesetzt; nach vollständigem Import ist Apply ein sicherer
   No-op. Schreibfehler melden `state: unknown`.

**Crash-Recovery:** `recover_promotion(data_dir, message_id, vorgang_ref, evid_id, promotion_evidence=...)`
vergleicht die normalisierte Message-ID und die **exakten** opaken Token `vorgang_ref`/`evid_id`. Genau ein
Evidence-Treffer und höchstens eine passende Ledger-Zeile ⇒ höchstens eine Zeile nachtragen
(`already_consumed` sonst No-op). Kein Treffer (`promotion_not_found`), mehrere Treffer
(`promotion_ambiguous`), Teiltreffer (`promotion_conflict`), doppelte/widersprüchliche Ledger-Zeilen
(`ledger_ambiguous`/`ledger_conflict`), eine bereits an eine andere Message-ID gebundene EVID-ID
(`evid_shared_conflict`), konkurrierende Evidence mit derselben EVID-ID aber fehlender `message_id`
(`promotion_recovery_incomplete`) oder ein aufgelöster Thread-Anker mit anderem nichtleerem Vorgang
(`promotion_anchor_conflict`) stoppen vor dem Write. Die globale EVID-Prüfung läuft vor dem
`already_consumed`-No-op. Optional übergebene Thread-Metadaten dienen nur der Verknüpfung, nie dem
Tripel-Matching. At-least-once bleibt; exactly-once bleibt außerhalb des Bundles.

**Idempotenz:** Ein wiederholter `record_synthesized`-Aufruf darf `vorgang_ref`/`evid_id` weglassen; ein
weggelassenes optionales Feld ist ein Wildcard gegen die dauerhafte Zeile. Explizit übergebene, abweichende
Werte (auch gegen einen fehlenden Altbestandswert) bleiben `ledger_conflict`.

**Schutz:** Mutierende Pfade verlangen eine invocation-eigene, verifizierte `workspace-lock`-Lease und die
kanonische Bindung an `<workspace>/data/mail-desk` (`workspace_binding_invalid`). Statische
Ledger-/Handoff-/Sidecar-Aliase bleiben fail-closed; ein `.torn`-Rest wird vor dem Append ins Sidecar
verschoben und nicht zerstört. Der Import verändert die Handoff-Datei nicht.

**Tests:** `tests/test_sent_ledger_outcomes.py`, `tests/test_sent_ledger_legacy_import.py`,
`tests/test_sent_ledger_recovery.py`, `tests/test_sent_ledger_cli.py`; bestehende
`tests/test_sent_handoff.py` unverändert grün.

**Vertrag:** [`references/sent-ledger-migration.md`](../../references/sent-ledger-migration.md),
[`references/log-schema.md`](../../references/log-schema.md#sent-synthesis-ledgerjsonl-konsum--und-dedupe-ledger),
[`references/cli-operations.md`](../../references/cli-operations.md#sent-ledger-legacy-import-und-promotion-recovery-issue-107).

L1: [Paket-System-Map §16](../../../../docs/system-map/README.md#16-issue-107-sent-ledger-outcome-legacy-import-und-crash-idempotenz).

---

## 46. Issue #88 — Pending-/Ledger-Konsum-Adapter

**Ziel:** Den im #88-Review fehlenden, geprüften Bundle-Einstieg für den
Pending-/Ledger-Konsum bereitstellen, ohne eine zweite CLI oder einen zweiten Index zu bauen.
Die bestehende `scripts/mail_desk_sent_ledger.py` wird um `pending`, `record`, `consume`,
`crash-check` sowie die read-only Inventar-Subcommands `inventory-legacy` und
`inventory-promotion` (F21)
erweitert; `core/sent_ledger.py` trägt die Logik.

**Entscheidung:** `pending`, `crash-check`, `consume --dry-run`, `inventory-legacy` und
`inventory-promotion` sind rein lesend (keine
Lease), `record` und `consume` sind
mutierend. Alle binden das aufgelöste Ziel an `<workspace>/data/mail-desk`; `record`/`consume`
verifizieren zusätzlich die invocation-eigene Lease **vor** dem ersten Append, weil
`record_outcome` selbst keinen Guard besitzt.

- **`pending`:** stabile JSON-Envelope (`kind: mail-desk.sent-ledger.pending-view`,
  `view_version: 1`) mit `handoff_state` (`none`/`pending`; nie `written`),
  `handoff_present`/`handoff_item_count` (fehlende vs. leere Datei), `pending_count`,
  `consumed_ignored`, `consumed_outcomes`/`consumed_sources`, `counts` und `ledger`
  (Zeilen, Dubletten, Outcome-/Source-Histogramm, `torn_tail`, Hash). `handoff_item_count > 0` bei
  `pending_count == 0` sind ausschließlich konsumierte Reste und blockieren den Sync nicht; eine
  fehlende Datei bleibt kein Leerbeweis. `items[]` liefert nur
  gekürzte SHA-256-Refs (`item_ref`, `thread_ref`, `waits_for`; **keine** Anonymisierung),
  `headers_complete`, `truncated_fields` (Feldnamen), `anchored` und `anchor`; keine Betreffzeile,
  Adresse, Datum, Envelope-ID oder rohe Message-ID. `--account` prüft jedes offene Item gegen die
  Workspace-Bindung (`mailbox_mismatch` stoppt die ganze Runde, gehashte `mismatch_refs`). Der
  Körperleseweg ist ein offener Gate (kein freigegebener `read`-Aufruf; keine Envelope-/Message-ID
  in der Sicht).
- **`record`:** genau eine Konsumzeile; Append = Konsum, normalisierte Message-ID = Idempotenz.
  `synthesized` verlangt eine exakte `vorgang_ref`, verbietet `reason_code`, erlaubt optional
  `evid_id` und prüft fremde EVID-Bindungen (`evid_shared_conflict`) sowie die frische
  Ankerreferenz gegen **alle** Ledger-Zeilen (`anchor_conflict`, `anchor_ambiguous`,
  `reference_anchor_unresolved`, `handoff_metadata_incomplete`). Der Anker-Gate läuft nur für
  `synthesized`; `no_evidence` verlangt einen schema-gültigen Begründungscode und verbietet jeden
  Anker, hat aber keinen Anker-Gate. Offene Vorfahren blockieren
  (`ancestor_pending`). Passende dauerhafte Identität ⇒ `already_consumed` (No-op); abweichende
  ⇒ `ledger_conflict`. Das Handoff bleibt byte-gleich (`handoff_unchanged`). `norm_message_id`
  erscheint nur bei expliziter `--message-id`-Auswahl; `--account` ist optional (ohne ihn kein
  Account-Gate, Consumer-Pflicht).
- **`consume`:** Batch-Konsum eines consumer-eigenen Evaluationsdokuments
  (`kind: mail-desk.sent-evaluation`). Nur `synthesized`/`no_evidence` werden appendet;
  `not_evaluated` und Items ohne Eintrag bleiben offen (nur gehashte `item_ref`). Selektoren
  `item_ref` oder `message_id`. Das ganze Dokument wird vor dem ersten Write validiert;
  doppelte Ziele (`evaluation_duplicate`), widersprüchliche dauerhafte Identität
  (`ledger_conflict`) und mehrfach gebundene EVID-IDs (`evid_shared_conflict`) stoppen vor
  jedem Append. Jeder Append nutzt dieselben Gates wie `record`; offene Vorfahren werden
  `deferred`/`ancestor_pending` und nach dem Vorfahren erneut versucht. Ein fachlicher
  Item-Konflikt endet als `consume_blocked` (Exit 2, frühere Appends bleiben dauerhaft,
  Rerun idempotent). `--dry-run` nimmt keine Lease, schreibt nichts und meldet
  `would_consume`/`projected_pending_after`. Envelope mit
  `pending_before`/`pending_after`, `consumed`/`appended`, `already_consumed`,
  `not_evaluated`, `deferred`, `blocked`, `unmatched_evaluations`, `handoff_unchanged`.
- **`crash-check`:** rein lesend; exakte Triade (normalisierte `message_id`, byte-/case-exakte
  Token, keine Substrings). `unique`/`absent` = Exit 0, `conflict` = Fehler-Envelope mit Exit 2
  (doppelte/widersprüchliche Zeilen, fremde EVID auch ohne Ziel-Datensatz, Thread-Anker-Konflikte,
  offener Vorfahre). Mit Handoff-/Evidence-Metadaten werden alle Anker geprüft
  (`promotion_anchor_conflict`, `promotion_anchor_ambiguous`, `promotion_anchor_unresolved`,
  `handoff_metadata_incomplete`, `promotion_metadata_conflict`,
  `promotion_metadata_invalid`); Evidence-Thread-Metadaten sind strikt typgeprüft (`references` nur
  Liste nichtleerer Strings, `in_reply_to`/`thread_key` nur Strings), ohne `norm_id`-Coercion. Ein
  offenes Item mit offenem Vorfahren ist `ancestor_pending`, `safe_to_append` ist dann **nie** `true`.
  Mit `--evidence-file` zusätzlich `evidence_state`; `safe_to_append` nur bei eindeutiger Evidence,
  fehlender Ledger-Zeile und konsistentem Anker ohne offenen Vorfahren. Kein Ersatz für
  `recover-promotion`; beide nutzen dieselbe konservative Anker- und Vorfahrenprüfung.
- **`inventory-legacy` (rein lesend):** validiert das strikte JSONL-Inventar über
  `read_legacy_inventory` (exakt `INVENTORY_FIELDS`; Pflicht `schema_version`, `message_id`,
  `status` ∈ {`synthesized`, `no_evidence`}, `recorded_at`; optional `vorgang_ref`, `evid_id`,
  `reason_code`, `thread_key`) und meldet den festen Report
  (`kind: mail-desk.sent-ledger.legacy-inventory-report`, `view_version: 1`) mit Zählern,
  `status_counts`, `conflicts` (problematische Datensätze, doppelte Message-IDs, geteilte
  EVID-IDs), deklariertem `schema` und je Datensatz nur `item_ref`/`thread_ref` als gekürzte
  SHA-256-Referenzen plus `status`/`problem`. Keine rohe Message-ID, kein Vorgang, keine EVID-ID,
  kein Grund- oder Thread-Wert; das Ziel wird gebunden, nichts geschrieben. Der eigentliche
  Konflikt-Gate bleibt der `plan`-Dry-run.
- **`inventory-promotion` (rein lesend):** validiert die übergebene Promotion-Evidence
  (JSON-Array oder `{"promotions": [...]}`) gegen das deklarierte Schema `message_id`/`vorgang_ref`/
  `evid_id` plus optionale Thread-Metadaten (`in_reply_to`, `references`, `thread_key`) und
  meldet `entry_count`, `conflict_free`, `classification_counts`
  (`unique`/`duplicate_message_id`/`shared_evid`), `issue_counts` je Issue-Typ, `conflicts`,
  `thread_metadata`, das `schema` und je Eintrag nur gekürzte SHA-256-Referenzen
  (`item_ref`, `vorgang_ref`, `evid_ref`, `thread_ref`), `classification`, `issues`,
  `thread_metadata` und `follow_up`. Die Thread-Metadaten-Typprüfung ist identisch mit
  `crash-check`/`recover-promotion`; Pflichtfelder und Typen werden hier jedoch für **jeden**
  Eintrag geprüft, dort nur für den passenden Datensatz — für alle Einträge ist das Inventar
  damit strenger. `conflict_free` ist `false` bei doppelten Message-IDs oder geteilten
  EVID-IDs; `next` verlangt dann zuerst das Auflösen der Konflikte.
  `classification` folgt der festen Rangfolge `duplicate_message_id` **vor** `shared_evid`;
  `issues` nennt weiterhin beide Fakten. Ein Schemaverstoß ist fail-closed
  `promotion_inventory_invalid` (Exit 2); Duplikate/geteilte EVID-IDs bleiben Zähler, weil sie
  erst die spätere Recovery mehrdeutig machen. Keine Roh-IDs, keine Thread-Werte, keine Lease,
  kein Write. Gekürzte Hash-Referenzen sind **keine** Anonymisierung und keine
  Unumkehrbarkeits-Zusage; sie sind personenbezogen zu behandeln.

**Tests:** `tests/test_sent_ledger_adapter.py` mit
`tests/sent_ledger_adapter_fixtures.py` (synthetisch, offline): Pending (leer/fehlend, Rohinhalts-
und ID-Freiheit, `no_evidence`/`legacy_import`-Konsum, Anker, Account-Gate, kaputtes JSON,
Fremd-Workspace), Record (Append, No-op, Konflikt, EVID-/Anker-/Vorfahren-Gate, Lease/Bindung,
kaputtes Handoff), Consume (nur ausgewertete Items, `not_evaluated` offen, Dry-Run ohne Lease/Write,
Idempotenz, Vorfahren-Reihenfolge/`follow_up`, `consume_blocked`, doppelte Ziele, geteilte EVID,
Identitätskonflikt, Account-Gate, keine rohen IDs), Crash-Check (absent/unique/conflict, Dubletten,
fremde EVID, Evidence, Ankerkonflikt, Read-only-Hashes) sowie die Regressionen für offenes
Vorfahren-Pending (`ancestor_pending`, `safe_to_append: false`, keine Writes) und strikt typgeprüfte
Evidence-Thread-Metadaten (`promotion_metadata_invalid`, fehlendes Handoff).
`tests/test_sent_ledger_consumer_harness.py` mit `tests/sent_ledger_consumer_harness.py` deckt
die deklarierten Startfälle F1/F2/F3/F5/F17/F19/F21/F22 ab. `tests/test_sent_ledger_inventory_tools.py`
fährt beide Inventarwerkzeuge laufend: gültige/doppelte/geteilte Einträge, fehlende Pflichtfelder,
`legacy_inventory_invalid`/`promotion_inventory_invalid` (Exit 2), keine Roh-IDs, Read-only-Hashes,
Zielbindung bei fremdem `--data-dir` und Lease-Freiheit.

**Automatisierungsstand der Fallmatrix (G1, offline-acceptance §4):** automatisiert sind
F1/F2/F3/F5/F17/F19/F21/F22. F4/F6–F10/F15/F16/F18/F20 sind **noch offen**; F11–F14 bleiben
begründete Skips. Ein Skip oder eine fehlende Abdeckung ist **kein** Pass und hebt Issue #88
nicht auf.

### 46.1 Consumer-Register-Write-Contract (SOP/L2, kein Bundle-Code)

Der eigentliche Write in ein Consumer-eigenes Register gehört der SOP/Consumer-Seite; das Bundle
stellt dafür keinen Writer bereit. Verbindlich:

- Vor dem Write den erwarteten SHA-256-Hash der beabsichtigten Bytes festhalten und den
  aktuellen Hash des Zielregisters als Basis prüfen.
- Nach dem Write das Register erneut lesen und den Hash gegen die Erwartung vergleichen.
- Weicht der beobachtete Hash von der Erwartung ab, genau **einmal** neu lesen (kooperativer
  Writer). Bleibt die Abweichung danach bestehen, fail-loud stoppen; kein blinder
  Wiederholungs-Write, keine blinde Überschreibung.
- Keine Multi-File-Atomarität behaupten: mehrere Registerdateien sind nie eine Transaktion,
  jeder Write wird einzeln verifiziert.

**Vertrag:** [`references/sent-ledger-migration.md`](../../references/sent-ledger-migration.md#6-konsum-adapter-für-den-consumer-issue-88),
[`references/log-schema.md`](../../references/log-schema.md#konsum-adapter-pending-sicht-append-batch-konsum-crash-check-issue-88),
[`references/cli-operations.md`](../../references/cli-operations.md#konsum-adapter-pendingrecordconsumecrash-check-issue-88).

L1: [Paket-System-Map §17](../../../../docs/system-map/README.md#17-issue-88--pending-ledger-konsum-adapter).

---

## 47. Himalaya-Versionsmatrix (1.2.x / 3.x), v3-JSON-Grenze und Expunge-Limit

**Ziel:** Der Produktionsadapter spricht Himalaya versioniert und fail-closed,
statt still eine falsche Flag-/JSON-Annahme zu verwenden. Der v1.2.0-Pfad bleibt
byte-identisch; der v3-Pfad ist vollständig und hermetisch getestet.

**Version und Probe:** [`scripts/core/himalaya_profile.py`](../../scripts/core/himalaya_profile.py)
parst `himalaya --version` (`v<major>.<minor>.<patch>`); unterstützt sind
`1.2.x` (v1) und `3.x` (`>=3.0.0`, `<4.0.0`, v3). Unbekannte, fehlende,
unparsebare oder nicht startbare Versionen enden vor jedem Mailbox-Kommando als
`himalaya_version_unsupported` bzw. `himalaya_unavailable`; kein stiller
Profilwechsel, kein Rückfall auf v3. [`scripts/core/himalaya.py`](../../scripts/core/himalaya.py)
führt genau eine `subprocess`-Probe pro `(Executable, mtime, size)` aus (kein
`-c`/Account/Mailbox, kurzer Timeout, nicht in `TransportStats`/`process_starts`)
und platziert `-a` global nach `-c`.

**Profilabhängiger `-c`-Token und v3-Fehlerkanal:** Das v1-Profil erhält die
byte-identische, normalisierte UNC-Admin-Share-Schreibweise (`C:\...` →
`\\localhost\C$\...`). Das v3-Profil erhält dieselbe Datei nativ: ein nativer
Laufwerkspfad bleibt nativ, eine lokale Admin-Share-Angabe
`\\localhost\<drive>$\<rest>` wird zu `<drive>:\<rest>` zurückgeführt
(Host/Laufwerk case-insensitiv, slash-tolerant), ein echter Remote-UNC-Pfad
bleibt unverändert. Der Token wird aus dem aufgelösten Pfad abgeleitet;
`HIMALAYA_CONFIG` wird im Builder nicht erneut gelesen. Der
Bootstrap-Existenzcheck (`is_file`) und der Diagnose-Precheck laufen weiterhin
auf dem aufgelösten Pfad und setzen eine erreichbare Konfiguration voraus; nur
die Schreibweise des v3-`-c`-Tokens ändert sich. Der Pre-Write-Expunge-Guard
(`resolve_himalaya_profile_or_none()`) validiert bei fehlgeschlagenem
normalisiertem Check den rohen, expandierten Pfad und hängt damit nicht an der
Admin-Freigabe. Ein Non-Zero-v3-Kind schreibt seinen
strukturierten Fehler als JSON-Objekt auf **stdout**; der Adapter übernimmt
höchstens 64 KiB davon und speichert nur `himalaya_error_code`/
`himalaya_error_message` (whitespace-kollabiert, max. 500 Zeichen) plus
`exit_code` (bei jedem Non-Zero-v3-Exit), nutzt `code: error` für Meldung und
Transient-Klassifikation und fällt sonst auf stderr zurück; v1 parst stdout
nicht. Bei v3 Exit Code `3` mit Teil-Listing-JSON (nicht-leere `errors`-Liste
plus `envelopes`/`mailboxes`) wirft der Adapter fail-closed
`himalaya_partial_listing_error` (`exit_code: 3`, Zähler, max. 10 bereinigte
`listing_errors` ohne Mail-Inhalte) und verbucht in `TransportStats`;
kaputtes Exit 3 bleibt `himalaya_command_failed` mit `exit_code: 3`.
`himalaya_timeout` trägt `timeout_seconds`, `duration_ms`, `stdout_chars` und
`stderr_chars`; ein vollständiges v3-Fehlerobjekt in Partial-stdout liefert
zusätzlich begrenzte Fehlerdetails, aber keinen Partial-Rohinhalt.

**Zentrale Abbildung:** `translate_v3_arguments` erzeugt aus derselben logischen
(v1-förmigen) Anfrage die dokumentierte v3-argv: `mailbox list`;
`mailbox create [--parent <parent>] <name>` (genutzt von `op_create_mailbox` /
`create-mailbox` / `ensure-mailbox` für idempotentes stufenweises Anlegen);
`envelope list/search -m <f> --json` (Paging `-p`, `--page-token`; Suche
`subject:`/`date:`/`mid:`/`from:`/`to:`/`is:` mit pimdir-Quoting für mehrwortige
Werte, z. B. `subject:"Rechnung Q4"`, und `--sort oldest-first|newest-first`);
`message read <id> -m <f> --json` bzw. `--raw`; `message add --mailbox <f> --flag draft`
(ohne `--json`; stdin bleibt der Payload-Kanal);
`message copy -f <src> -t <tgt> <id>`; `message move -f <src> -t <tgt> <id>`;
`message delete -m <f> <id>`;
`flag add --flag <flag> -m <f> <id>` (das Flag ist Pflicht; nur
seen/answered/flagged/draft/important/junk, `deleted` wird als
`himalaya_flag_unsupported` verweigert). `folder expunge`/`imap expunge` haben
keine mailbox-weite v3-Abbildung (`imap expunge <MAILBOX>` ist IMAP-only und
mailbox-weit) und werden begrenzt verweigert; eng begrenzt sind nur
`imap raw CAPABILITY`, `imap store` (`+FLAGS.SILENT`/`(\Deleted)` auf numerischen
UIDs) und das exakte `SELECT "<folder>"` + `UID EXPUNGE <uid-set>`-Skript
(Option (a)); `envelope thread` wird auf die Liste abgebildet.

**v3-JSON-Grenze:** [`scripts/core/himalaya_normalize.py`](../../scripts/core/himalaya_normalize.py)
validiert beide belegten v3-Formen strikt: die **Live-Objektform** (Schema-Objekt
`{envelopes,errors,nextPage,total}`, Top-Level-Objekt; jede Envelope mit `id` und
dem Pflichtkey `messageId` `string|null`; `inReplyTo`, `flags {raw,iana}`,
`from`/`to {name,email}`, `date`, `size`, `hasAttachment` typgeprüft) und die
weiterhin akzeptierte **Top-Level-Arrayform** als Kompatibilitätsform früherer
v3-Builds. Alte v1-Arrays ohne `messageId`,
snake_case-only `message_id`, fehlende/falsch typisierte Keys, widersprüchliche
Duplikate, nicht-uint `total`, nichtleere `errors`, leere/wiederholte
`nextPage`-Tokens und die harte Seitengrenze sind fail-closed
(`himalaya_json_incompatible`, `himalaya_paging_not_progressing`,
`himalaya_page_token_invalid`). Paging:
`-s <n>` ist die Größe **einer** Seite; `op_list_envelopes` liefert per Default
genau eine Seite und verfolgt `nextPage` nicht, `max_pages` ist die explizite
Python-Grenze (Gesamtseiten inkl. erster, Default 1, int 1..100, `bool`
ausgeschlossen, Validierung vor jedem Kind); explizite Grenzen unter 100 enden
sauber mit weiterhin vorhandenem Token, die harte 100-Seiten-Grenze bleibt
fail-closed, und Batch-/Full-Listing-Pfade behalten ihren begrenzten Sweep-
Default, während `get_oldest_envelopes` unter v3 `oldest-first` explizit mit
`max_pages=1` arbeitet, eine saubere leere v3-Antwort ohne Fallback-Schleife als
`[]` zurückgibt und anhaltende Listing-Fehler sowie
`himalaya_partial_listing_error` fail-closed als `HimalayaInvocationError`
propagiert (`mail_desk_batch_runner.main()` übernimmt `reason_code` sowie
sichere Details ins Error-Envelope; `mail_desk_batch_cli._summary()` liest
`total_drafted` zuerst auf Top-Level, sodass Leerläufe `drafted: 0` liefern).
Die Normalisierung erzeugt die interne v1-kompatible Envelope-Form `id`,
`subject`, `from {name,addr}`, `to`, `date`, v1-`flags`, `size`,
`has_attachment` plus additiv `message_id`/`in_reply_to`; schema-gültige Nulls
sind akzeptiert (`Address.name: null` → leerer Anzeigename, `Flag.iana: null` →
Custom-Keyword), `mailbox list` wird aus `{mailboxes,errors}` gelesen
(`role: "drafts"` löst den Drafts-Ordner), und `message read --json` wird über
das **typisierte** `headers`-Objekt (`from/to/cc/bcc/replyTo/sender` als
Address-Arrays, `references/inReplyTo` als String-Arrays,
`subject/date/messageId` als Strings) auf die bestehenden Detailfelder
abgebildet; `cc` und `references` bleiben erhalten, `headers_complete` ist nur
bei diesem vollständigen Objekt wahr. Feld-Evidenz (externer, read-only
Referenzlauf v3.0.0, 2026-11-27): Live-Schema-Objekt, eine Seite mit 5 Envelopes,
`messageId` 5/5 vorhanden/nicht-null, Folge-Seite über `--page-token` ebenfalls
5/5 (0.95 s), exakte Adapter-argv 1.38 s — keine Werte persistiert. **Kein
Live-Nachweis des Adapters:** alle Pfade sind hermetisch getestet, ohne echten
Himalaya-Prozess, Mailbox, Netz oder Credentials.

**Thread-Map und Aufrufstellen:** `known_skip.load_envelope_thread_map` nutzt
unter v1 den einen `envelope thread`-Prozess; v3 hat kein Thread-Kommando. Im
Batch-Scan (`_scan_unprocessed_emails`) wird unter v3 kein Thread-Map-Aufruf
mehr gestartet, sondern `known_skip.v3_envelope_skip_entry` inline auf dem
bereits geladenen Listing ausgewertet. Für direkte Aufrufer von
`load_envelope_thread_map` bleibt die zentrale Abbildung aktiv (logische
v1-Anfrage → unter v3 `--json envelope list -s 500`, Profilwahl aus dem
Output ohne Vorab-Probe). Ein Fehler deaktiviert nur den Accelerator (`{}`),
der Scan bleibt fail-closed.
Sent-Indexer, `mailbox_preflight`, Readiness, `modes/execute`, `modes/inspect`, Client,
Batch-Runner und `mail_desk_move_and_patch` verwenden die zentrale Abbildung und
den profilrichtigen Decoder; v3-Read nutzt die JSON-View, nicht den v1-Headertext.
Kein rohes `-o json`/`-f`/`--page`/`order by` entsteht außerhalb der Versionsmodule.

**Expunge-Option (a) Issue #184 (UIDPLUS):** v3 hat kein eingebautes
ID-selektives Expunge; `imap expunge <MAILBOX>` ist **IMAP-only** und
**mailbox-weit** (alle `\Deleted`, auch fremde), und `message delete` ist nur
**in Trash endgültig** (auf einem Nicht-Trash-Ordner verschiebt es in den
Trash). `delete_draft` und der Pflicht-Löschschritt von `replace_draft` lösen
das Profil über dieselbe begrenzte, gecachte `--version`-Probe wie der
Kommando-Builder auf (keine Mailbox-Aktion, kein `TransportStats`-Start) und
proben die Server-Capability explizit über begrenztes `imap raw CAPABILITY`
(gecacht pro aufgelöster Installation/Profil/Config/Account; nur eine exakte
Serverantwort mit dem Token **UIDPLUS** zählt). Fehlt die Capability oder
schlägt die Probe fehl, bricht der Pfad **vor jedem Write** mit
`expunge_uidplus_unsupported` ab; `replace_draft` prüft dies vor seinem
Ersatz-APPEND. Mit UIDPLUS: Preflight-Listing (Ziel vorhanden, kein fremdes
`\Deleted`), genau ein begrenztes `imap store` (`+FLAGS.SILENT`/`(\Deleted)`,
nur Ziel-UID), Post-Store-Listing (nur Ziel markiert), genau ein begrenztes
`imap raw`-Skript `SELECT "<folder>"` + `UID EXPUNGE <uid-set>`, Post-Expunge-
Listing (Ziel weg, alle anderen intakt); jede Abweichung bricht ohne weiteren
Write mit `expunge_selection_failed` ab. Die Antwortfelder umfassen
`expunge_mode: "uidplus"`, `uidplus: true`, `flagged_uids`, `expunged_uids`.
Unbekannte/nicht startbare Versionen stoppen ebenso fail-closed; kein
Move-to-Trash, kein mailbox-weites Expunge. `save_draft`/`save_raw_draft`
senden die kanonische Rohmail ohne den v1-CRLF-Kompensator an
`message add --mailbox --flag draft` (ohne `-o plain`/`--json` im übersetzten
Kommando); der v1-Pfad bleibt byte-identisch.

**Move und Delete:** `op_move_message` nutzt unter v3 das native
`message move -f <src> -t <tgt> <id>` (Rückgabe `move_mode: "native"`, Ziel per
Message-ID/Subject verifiziert, kein `message copy`/`message delete`); ein
v3-Fehler propagiert und wird nie durch Copy+Delete emuliert (Gmail/JMAP: `copy`
ist nur `partial`). Ohne nativen Move bleibt der v1-Trip
Copy → Verify → Delete (`move_mode: "copy_delete"`) und
`mail_desk_move_and_patch` führt dort seine zwei Kommandos byte-gleich aus — auf
einem Gmail/JMAP-Account verweigert der Adapter diese Emulation jedoch vor jedem
Kommando mit `himalaya_move_unsupported`; `resolve_himalaya_backend_type` bestimmt
dafür den Backend-Typ des gewählten Accounts aus der Himalaya-Config — String-
`backend`, v1-Tabelle `backend.type` oder die einzige Mailbox-Sektion
(`gmail`/`jmap`/`imap`/`msgraph`/`maildir`/`mbox`/`pimdir`; `smtp`/`sendmail`
zählen nicht) — und liefert bei fehlender, ungültiger oder ambiger Form `None`,
dann bleibt der v1-Trip. Ein nativer Move ohne
autoritative Message-ID bricht mit `himalaya_move_unverified` vor dem Kommando
ab. `mail_desk_move_and_patch` prüft bei fehlender Index-Quelle zuerst `INBOX`
vor dem Multi-Ordner-Sweep, meldet im `mailbox`-Block `move_completed: true`
für den nativen Move und setzt `copy_completed` nur für den v1-Trip; die
Verify-Fehlermeldung nennt entsprechend „moved" bzw. „copied".
`modes/execute` (`copy_as_move` bei `target != source`) nutzt unter `PROFILE_V3`
(via `dependencies["use_v3_native_move"]` oder `resolve_himalaya_profile_or_none()`
bei `run_mail is run_himalaya`, fail-closed `False`) ebenfalls natives
`message move`, behält die Meilensteine (`copy_started` → `copied` → `verified`
→ `source_deleted` mit `deleted_from_source: true`, `delete_error: ""`) bei,
überspringt `message delete` und wirft bei fehlgeschlagener Verifikation
`"Target verification failed after move."`; unter v1 bleibt `copy` → `verify`
→ `delete` unverändert. Unter v3 versucht
`search_mailbox` zuerst `envelope search mid:<id>` und fällt bei leerem oder
nicht-fatal fehlgeschlagenem Treffer auf den normalisierten `Message-ID`-Abgleich
auf der bereits abgerufenen `envelope list`-Seite (plus begrenztes `--page-token`-Paging
bis `MAX_V3_PAGES` bei Einzelordner-Suche) zurück; Timeout, Query-Refusal und
inkompatibles JSON bleiben fail-closed. `mail_desk_himalaya_client.py --input`
(`execute_manifest`) weist fehlende `operations`/`items` (inkl. Hinweis auf
singuläres `operation`), widersprüchliche `operations`+`items`, Nicht-Listen und
leere Operationslisten fail-closed per `ValueError` ab und löscht die
Eingabedatei dabei nicht.
`message delete` bedeutet für einen Nicht-Trash-Ordner „moved to Trash"
(`deleted: true`), auf dem Trash-Ordner ist es endgültig; `modes/execute` löst
den Trash-Ordner vor dem Delete über `resolve_trash_folder` (v3-Rolle `trash`,
v1 `\Trash`, sonst `Trash`) aus dem Katalog auf und nutzt ihn für Verifikation
und `final_folder`. Ein Delete-Fehler wird als `delete_failed` mit
`delete_error`/`deleted_from_source: false` journalisiert; `source_deleted`
entsteht nur bei Erfolg und setzt dort `deleted_from_source: true` sowie einen
geleerten `delete_error`.

**Zielordner-Verifikation (`verify_in_target_folder`, Issue #160):** Ist `normalize_message_id(target_msg_id)` leer, bricht `verify_in_target_folder` fail-closed mit `None` ab. Unter dem v3-Profil decodiert es das Zielordner-Listing via `decode_v3_envelope_output`, sammelt alle Einträge mit passender normalisierter `message_id` und gültiger `id`, meldet `envelopes_seen` und `candidate_count` über `_record_listing`, bevorzugt bei Duplikaten einen exakten case-insensitiven Subject-Treffer und fällt bei abweichendem Listing-Subject (z. B. Emoji-/Kürzungs-/Spacing-Differenzen) auf den ersten (neueste-zuerst) `message_id`-Treffer zurück; dies behebt sowohl `modes/execute` als auch `modes/reconcile`.

**Tests:** `tests/himalaya_v3_fixtures.py` (Fixture-Modul),
`tests/test_himalaya_v3_cli_profile.py`, `tests/test_himalaya_v3_json_adapter.py`,
`tests/test_himalaya_v3_callsites.py`, `tests/test_himalaya_v3_live_fix.py`,
`tests/test_issue159_v3_native_move.py`, `tests/test_issue160_v3_verify_msgid.py` —
hermetisch über beide Transportschienen (`subprocess.run`, `_POPEN`); die
Ablösung des Hint-Patches durch die echte Probe, der profilabhängige
`-c`-Token, der begrenzte v3-stdout-Fehlerkanal (inkl. `error.type`/`error.message`, `message`/`errors`-Auswertung und `exit code <N>`-Fallback), die Timeout-Längen und die
echten Header-/Flag-/Payload-Formen sind Teil der Evidenz.

**Vertrag:** [`references/backends/himalaya.md`](../../references/backends/himalaya.md#version-profile-and-command-matrix-12x--3x),
[`references/cli-operations.md`](../../references/cli-operations.md#ungesendete-entwürfe-save-draft-delete-draft-replace-draft).

### Issue #111 — Source Message-ID Guard, Reconcile `source_present` & Stale `runner-progress.json`

- **Pre-Mutation Source Message-ID Guard (`scripts/core/modes/execute.py`):** Vor `journal.transition(record, "copy_started")` bei `copy_as_move` (`target != source`, Standard-Copy wie nativer v3-Move) prüft `_verify_source_message_id_before_mutation` den `Message-Id`-Header von `(source, env_id)`. Bei abweichender normalisierter `Message-Id` bricht der Schritt fail-closed mit `RuntimeError` (`needs_mailbox_review`) ohne `copy`/`move`/`delete` ab; bei leerer/unlesbarer Stub-Antwort bleibt das bestehende Stub-Verhalten erhalten.
- **Reconcile `source_present` & `needs_source_cleanup` (`scripts/core/modes/reconcile.py`):** Für `copy_as_move` (`target != source`, `check_folders=True`, `folder_verified=True`) prüft `run_reconcile_mode` via `verify_folder(source, ...)` das Feld `source_present: bool | None` (`None` bei `check_folders=False` oder nicht-cross-folder). Ist `folder_verified=True` und `source_present=True`, lautet `recovery_state="needs_source_cleanup"` (mit `needs_review=True`) und das Journal wird auch unter `apply_local_repairs=True` nicht nach `"complete"` überführt.
- **Stale `runner-progress.json` (`scripts/core/progress.py`):** `_stale_running_state` erkennt neben toten `pid`s auch Legacy-`running`-Records ohne gültige `pid`, sobald ein neuer `BatchProgressTracker` mit anderer `run_id` startet (`settle_stale_runner_progress(..., superseding_run_id=...)`), und setzt sie auf `"aborted"`; reine Lesezugriffe ohne `superseding_run_id` belassen Legacy-Einträge ohne `pid` unverändert.
- **Vertrag & Tests:** [`references/cli-operations.md`](../../references/cli-operations.md) dokumentiert `needs_source_cleanup` sowie die Abgrenzung `execute`-Resume vs. `reconcile --apply`; `tests/test_issue111_source_guard_reconcile.py`.

## 48. Issue #100 — Draft-Pfad: MIME-Compiler, Reply/Forward, Guard, Idempotenz, Dry-Run & Liste

- **Gemeinsamer Compiler ([`scripts/core/mime.py`](../../scripts/core/mime.py)):** `build_message` erzeugt `save_draft`/`save_reply_draft`/`save_forward_draft`; `Message-ID`/`In-Reply-To`/`References` bleiben exakte ASCII-Literale (kein RFC 2047, exakte Groß-/Kleinschreibung/`<...>`), References werden reihenfolgetreu dedupliziert und die Quell-/In-Reply-ID nur bei Fehlen angehängt; Nicht-ASCII-Betreff/Anzeigenamen werden RFC 2047 kodiert. Der Legacy-Modus von `build_draft_message` bleibt byte-identisch.
- **Reply/Forward ([`scripts/core/drafts.py`](../../scripts/core/drafts.py)):** Quelle `<folder>/<envelope-id>` (hierarchisch via `rsplit`), Reply leitet To/Cc/Betreff (`Re:`/`AW:`) ab und setzt exaktes `In-Reply-To` plus vollständige `References`; Forward ohne Threading-Header mit `Weitergeleitete Nachricht`-Block; optionaler Originalblock mit `From:`/`Date:`/`To:`/`Subject:`/Text, neue Message-ID, Anhang-Rücklese-SHA-256.
- **Guard/Idempotenz/Account:** `save_draft` unterstützt `--cc`, `--bcc`, `--in-reply-to`, `--references`, `--allow-unthreaded`, `--idempotency-key`; `From` aus gebundener Account-Config, `Re:`/`AW:` ohne Threading fail-closed `draft_unthreaded_reply_refused` (`unthreaded_override`), Idempotenz `pending`/`verified`/`unverified` im Draft-Journal (`draft_idempotency_conflict`, `draft_idempotency_state_ambiguous`), kein Duplikat-APPEND.
- **Read-only/Lookup:** `validate-raw-draft --eml` ist ein reiner Dry-run mit strukturiertem Ergebnis; `list-drafts` liefert read-only Betreff/To/Datum und Anhang-Inventar (Dateiname/MIME/SHA-256). `find_envelopes_by_message_id` beendet unvollständige v1-Listungen sofort ohne Header-Reads und nutzt v3 `envelope search mid:<normalized>` (fail-closed); `verify_in_target_folder` nutzt denselben Suchpfad unter v3; der Read-Pfad bewahrt `raw_message_id` exakt neben normalisierter `message_id`.
- **Vertrag & Tests:** `references/drafts-and-attachments.md`, `references/cli-operations.md`, `tests/test_issue100_draft_path.py`.

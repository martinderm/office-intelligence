# Office Intelligence — Paket System Map

Mail-Desk `scripts/diagnose_v3_list.py` is a one-attempt envelope-list diagnostic:
only `--live` starts a mailbox process; output is redacted and there is no retry.

The diagnosis-only capture additionally rejects non-UTF-8 request text and linked
diagnostic output directories before its one-shot attempt. The focused guard
frame passed 72 tests, zero skips; the final full-suite and HEAD/tree review
bindings are recorded separately in the PR/run evidence, not inferred from
historical desk counts.
Diagnostic request/review JSON reads are bounded at the file-read boundary,
before decoding or parsing; oversized inputs cannot trigger an unbounded read.

> **Typ**: ICM Form 6 (`system-map`), Föderierte Paket-Ebene (L1)  
> **Ziel**: Kompakte, agentenlesbare Architektur- und Navigationskarte des `office-intelligence`-Skill-Bundles zur Vermeidung von Context-Bloat und Attention Drift bei bereichsübergreifenden Refactorings, Audits und Integrationen.  
> **Gültig für**: Repository Root (relativ)

---

## 1. Systemübersicht

**Issue #189 (Items 1, 3, 4 — Wrapper-Pacing, Phase-6-Hygiene & Final-Manifest-Stubs):** `skills/mail-desk/scripts/mail_desk_batch_cli.py` leitet `--allow-fewer` (`draft`), `--transport-pacing-ms`, `--transport-transient-backoff-s` und `--transport-start-budget` (`draft`/`execute`) weiter, liest optionale Transport-Defaults aus `.agents/mail-desk-backend.json` (`core/readiness.py`), unterstützt den `verify`-Modus (`--verify`) und archiviert `batch-manifest.json` nach sauberem `execute` deterministisch unter `data/mail-desk/archive/<iso-week>/`. `core/modes/draft.py` vermeidet eine leere `batch-manifest.json` bei Zero-Draft, `core/modes/execute.py` synchronisiert `keep_in_folder`/`review_required`-Items nach `pending-review.jsonl`, und `refresh_topic_evidence_from_decision()` / `refresh_project_evidence_from_decision()` sichern `Kontext: [...]` aus der final signierten `decision`.

**Issue #190 (Meeting-Desk: Python-Automatisierung & Orchestrierung):** `skills/meeting-desk/scripts/ingest_meeting.py` ergänzt CLI-Subcommands `--publish-summary`/`--retitle` (Plan/Dry-run Default ohne Lease/Mutation, `--apply` mit eigener Workspace-Lock-Lease, sechs-Feld-Envelope/Exit 0/2/3; modus-irrelevante Flags Exit 2) über den bestehenden Publish-/Titel-Seams sowie `--reviewed` (Summary-Ersatz → `content_status: curated`, `review_recommended: false`, `content-changed` entfernt, auch bei identischen Bytes als Register-Transition) und tokenweise `content-changed`-Deduplizierung in `review_reason`. `skills/meeting-desk/scripts/build_clean_transcript.py` fällt in `--check` nicht mehr auf den Dateinamen-Stamm zurück (Meeting-ID aus containment-geprüftem, begrenztem `--out`-Frontmatter oder Exit 2), erlaubt reines `--check` ohne `--workspace` (Wurzel aus kanonischem `--raw`-Zonensegment), löst mit `--workspace` + `--meeting-id` nur bei fehlender Pfadoption Register-Pfade/Metadaten samt `<stem>.corrections.json` auf (alle drei Pfade explizit = Legacy-Explizitmodus) und normalisiert Alias-Treffer auf die stabile `meeting_id`. Neu sind `meeting_preflight.py` (read-only Collect, `meeting-preflight/1`, strukturierter `evid_context` mit Tages-/Monatseinträgen und `next_evid_id: null` bei voller Sequenz) und `finalize_meeting.py` (Plan/Apply `meeting-finalize/1`: Korrekturvalidierung, Builder+Check mit echten Zählern, optionaler Summary-Publish, optionaler atomarer EVID-Block mit Default-Rerun-Idempotenz über `Quelle`-`meeting_id`, journalweiter ID-Prüfung und Abweisung registrierter Artefakt-/Ownership-Pfade), sodass der Meeting-Loop Collect (Python) → ein kuratierter LLM-Pass → Apply/Verify (Python) ist. Details: [Meeting-Desk L2](../../skills/meeting-desk/docs/system-map/README.md).

**Issue #161 Lane 1a (`full_inventory`-Reduktion, Message-ID-Dedupe, Preview, `--order`):** `skills/mail-desk/scripts/core/modes/draft.py::_bind_full_read_export()` vermeidet den redundanten zweiten `full_inventory`-Export bei gebundenem `scan_inventory`-`raw_eml` + verifiziertem `attachment_status in ("available", "none")` (`inspect_attachments=False`, `allow_scan_source_full_text=False` unverändert). `skills/mail-desk/scripts/mail_desk_batch_runner.py::_scan_unprocessed_emails()` und `skills/mail-desk/scripts/core/classifier.py::draft_manifest()` deduplizieren per normalisierter `message_id`; `skills/mail-desk/scripts/core/himalaya.py::_details_from_v3_view()` fällt bei leerem `text` über `html.parser` auf `html` zurück, `classify_email()` schreibt ein auf 600 Zeichen begrenztes `preview`-Feld ins Manifest-Item, und `skills/mail-desk/scripts/mail_desk_batch_cli.py` unterstützt `--order` (`oldest`|`newest`). Ein erfolgreicher Full-Read füllt ein leeres Preview aus dem bereits begrenzten Volltext-Preview-Fallback; die 600-Zeichen-Grenze bleibt erhalten.

**Issue #171 (stale `batch-inspected.json` ist keine Skip-Autorität):** `skills/mail-desk/scripts/core/modes/draft.py` verwendet den Inspect-Cache nur noch für Einträge mit eigener normalisierter Message-ID, die nicht im aktuellen `final-location-index.json` stehen, und nur bei `order="oldest"` + `skip_known=true`; ein nicht-default Order oder `skip_known=false` listet frisch (der frische Scan liefert bekannte Mails dann gemäß Flag). Ein `read_escalation.status="failed"` (oder `review_reason="read_escalation_failed"`) verwirft den Cache und listet genau einmal neu; bleibt der frische Satz unsauber, liefert der Draft `ok=false` und den Status `read_escalation_failed` (nie `completed`). `skills/mail-desk/scripts/core/inspected_cache.py` entfernt nach vollständig erfolgreichem `execute`/`reconcile` nur konsumierte Cache-Einträge per Message-ID, löscht die Datei nur bei leerer `emails`-Liste und lässt fremde/ID-lose Einträge unangetastet; Cleanup-Fehler beeinflussen den Batch nicht. Ein abgeschlossener Read-only-Reconcile ist nur für die Mailbox read-only und darf den lokalen Cache prunen; der Cleanup betrifft den Standardpfad, ein per Config gesetztes `inspected_file` verwaltet der Aufrufer.

**Issue #141 (Reply-Routing-Invariante & Gmail-Äquivalenz):** `skills/mail-desk/SKILL.md`, `references/folder-rules.md`, `references/log-schema.md` und `references/backends/gmail.md` verankern die einheitliche Reply-Routing-Invariante (`needs_reply=true` behält `INBOX` mit `review_required: true` bis verifizierte `SENT`-Antwort-Evidenz vorliegt) und führen Himalaya/IMAP (`final-location-index.json` mit `review_required`) sowie Gmail (Location-SSOT via `gmail_thread_id`/`gmail_message_id`, `Mail-Desk/review-required`, Verify-by-Readback vor `INBOX`-Entfernung, optionales `routing-journal.jsonl`) als gleichwertige Realisierungen.

**Issue #162 (`--order newest` Top-Down-Paging & v3 `after`/`before`-Queries):** `skills/mail-desk/scripts/mail_desk_batch_runner.py` ergänzt `get_newest_envelopes()` für direktes Top-Down-Paging ohne Umkehrung (`_ListedEnvelopes(..., profile=PROFILE_V3)` mit `max_pages=1` unter v3, v1-JSON-Liste ohne `.reverse()`, fail-closed Propagation von `TRANSPORT_BLOCKED_REASON` und `himalaya_partial_listing_error`); `_scan_unprocessed_emails()` nutzt bei `order="newest"` direkt `get_newest_envelopes()` statt `get_oldest_envelopes()` + `.reverse()`, sodass Postfächer mit `>300` Mails die neuesten Envelopes nicht abschneiden und v3-Inline-`skip_known` aktiv bleibt. `skills/mail-desk/scripts/core/himalaya_profile.py::_translate_query()` übersetzt `after <D>`/`after:<D>` in `date:<D>..` und `before <D>`/`before:<D>` in `date:..<D>` und weist leere, mehrteilige oder `..`-Werte fail-closed mit `himalaya_search_query_unsupported` ab.

**Issue #186 (v3-strukturierte Suchabfragen in `search_mailbox()`):** `skills/mail-desk/scripts/core/himalaya.py::search_mailbox()` übersetzt unter `PROFILE_V3` dokumentierte strukturierte Suchabfragen (`subject`, `from`, `to`, `mid`, `date`/`after`/`before`, `is`, `order by date asc|desc` inkl. UTF-8/Umlauten) über `core/himalaya_profile.py` nach `envelope search` statt sie pauschal abzuweisen; echte Freitext-Queries scheitern weiterhin fail-closed mit `SEARCH_QUERY_UNSUPPORTED_REASON` samt Nennung der unterstützten Formen.

**Issue #122 (Disjunkte `output_dir`-Prüfung im Full-Sync):** `skills/cloud-atlas/scripts/convert_cloud_docs.py` prüft vor dem Full-Sync-Loop (nach dem `--only-file`-Early-Return und vor Verzeichnisanlage, Konvertierung oder Orphan-Cleanup) über `validate_non_overlapping_output_dirs`, dass alle effektiven `output_dir`-Pfade der Geschwister-Storages im jeweiligen Projekt-, Topic- oder Subtopic-Scope (inklusive `--storage-id`-Filter und `--output-dir`-Override) weder identisch noch verschachtelt sind; bei Kollision bricht der Lauf mit `ConversionRunError("config", ...)` ab.

**Issue #149 (Progressive-Disclosure-Modularisierung):** `skills/mail-desk/SKILL.md`
wurde auf einen kompakten Router gekürzt und um vier Detailreferenzen
(`drafts-and-attachments.md`, `injection-barrier.md`, `sent-items-handoff.md`,
`attachment-evaluation-and-rules.md`) sowie `tests/test_issue149_skill_modularization.py`
ergänzt; `skills/cloud-atlas/SKILL.md` nutzt drei neue Referenzen
(`conversion-and-ocr.md`, `only-file-and-retention.md`, `storage-schema-and-exclusions.md`)
mit umgehängten Links in `references/filemap-schema.md`.

**Mail-Desk-MIME-Inventar (inkl. Issue #178 / #189 Item 5):** `inspect_mime_tree` validiert nichtleere
RFC-822-Quellen vor der Inventur über den gesamten MIME-Baum. Parser- und
Headerdefekte, mehrfache MIME-Singleton-Header, nicht dekodierbare Nutzlasten,
unbekannte Transferkodierungen und `message/rfc822` führen zu
`MimeStructureError` statt einer Teilinventur. Ausnahme (Issue #178): benigne
GroupWise-GWIA-RFC-2047-Parameterformatierungs-Defekte (`InvalidHeaderDefect`:
`encoded word inside quoted string`, `missing trailing whitespace after encoded-word`,
`missing leading whitespace before encoded-word`) auf `Content-Type` /
`Content-Disposition` werden als nicht-blockierende `header_defect_warnings`
erfasst, sofern `part.defects` leer ist, der Dateiname surrogatfrei dekodiert
und die Payload intakt extrahiert wird; strukturelle/Payload-Defekte bleiben
fail-closed. Die Draft-Reklassifikation
behandelt `MimeStructureError` elementlokal als `handoff_invalid` mit Review/INBOX.
Der bisherige Leerinput-Vertrag und die Transportpfade bleiben unverändert.
Details: [Mail-Desk L2](../../skills/mail-desk/docs/system-map/README.md).

**Standalone-Installation (#38):** Die sechs Guard-Einstiege in Event-, Meeting-,
Cloud-, Mail-/Diagnose- und Projekt-Migrationscode akzeptieren das gemeinsame
Operator-Environment `WORKSPACE_LOCK_ROOT`. Explizite Aufrufparameter gehen vor,
bestehende Desk-Aliase bleiben nachrangig kompatibel; letzter Fallback ist nur der
Installations-Sibling `../workspace-lock`. Kein CWD-/Payload-Import, kein stiller
Fallback bei ungültiger Konfiguration, keine Guard-Kopie oder Legacy-Lease.
Cloud-/Mail-Caches sind an den ausgewählten Guard-Pfad gebunden; ein fremder
`sys.modules`-Eintrag ist kein Trust Anchor. Fehlende Installation liefert
begrenzt Installationshilfe (Meeting-Writer/-Builder nennen den gewählten Root und die
erwarteten `scripts/`-Dateien des Skill-Roots, #52 P3); Cloud behält `lock_unavailable` mit optionalem,
hashgebundenem `installation_guidance`. Guard-/Ownership-Semantik unverändert.
Setup und eigenständige Beitragsregeln: [README](../../README.md#workspace-lock-voraussetzung),
[CONTRIBUTING](../../CONTRIBUTING.md). Regression: isolierte Bundle-Kopie und echter
Shared-Guard; kein konsumierender Live-Workspace wird verwendet.

`office-intelligence` ist ein **Shared Skill Bundle** für nachvollziehbare Office-, Wissens- und Verwaltungsarbeit nach dem Dual-Evidence-Ansatz.

```text
┌────────────────────────────────────────────────────────────────────────┐
│                   Konsumierender Agent-Workspace                       │
│  (Data Zones: memory/references/, memory/evidence/, memory/cloud/,     │
│   data/)                                                               │
│  (Ref-Leseort: memory/operations/ — Issue #52 P7)                      │
└───────────────────────────────────┬────────────────────────────────────┘
                                    │ Workspace-Lock Guard & CLI-Aufrufe
                                    ▼
┌────────────────────────────────────────────────────────────────────────┐
│                 office-intelligence (Skill Bundle Root)                │
│  ├─ SKILL.md (Router für Fach-Desks)                                   │
│  ├─ docs/system-map/ (Paket System Map)                                │
│  ├─ docs/analysis/ (Konzeptanalysen, z. B. Jev-Integration)            │
│  └─ skills/ (8 modulare Sub-Skills)                                    │
└──────┬──────────────┬──────────────┬──────────────┬────────────────────┘
       │              │              │              │                    │
       ▼              ▼              ▼              ▼                    ▼
┌──────────────┐┌──────────────┐┌──────────────┐┌──────────────┐┌──────────────────────────┐
│  mail-desk   ││ cloud-atlas  ││calendar-desk ││ meeting-desk ││ Schlanke / Katalog-Desks │
│ (L2-Metrik)  ││ (L2-Metrik)  ││ (L2-Metrik)  ││ (L2-Metrik)  ││ - project-catalog-entry  │
│ Deep Map L2  ││ Deep Map L2  ││ Deep Map L2  ││ Record-Writer││ - topic-catalog-entry    │
│              ││              ││              ││ Journal/Lock ││ - task-desk              │
│              ││              ││              ││              ││ - event-documentation    │
└──────────────┘└──────────────┘└──────────────┘└──────────────┘└──────────────────────────┘
```

### Abgrenzung & Rolle
* **Backlog und Arbeitsnachweise:** [GitHub Issues](https://github.com/martinderm/office-intelligence/issues)
  sind der einzige aktive Backlog. Workstatus und Run-Abnahme stehen im Issue/PR
  und dessen Run; aktuelle Verträge/Specs und betroffene L1/L2-Karten bleiben
  kanonisch. Die Root-FR-Ledger wurden zum 2026-10-21 entfernt; ihre Inhalte
  liegen in der Git-Historie und unter
  [docs/archive/feature-ledgers/](../archive/feature-ledgers/README.md) —
  keine Parallelpflege.
* **Issue #10, Fixture-Isolation:** MD-A3-Lockverlust-Simulation hält ihren
  Aufrufzustand im jeweiligen temporären Test-Workspace statt in einem globalen
  System-Temp-Marker. Produktions-Lock-, Quarantäne- und Timeout-Verträge bleiben
  unverändert. Die READY-/Last-Stabilität wurde am 2026-10-21 separat geprüft
  (vorab registrierter Messplan; Diagnose in `docs/analysis/issue-10-stability.md`):
  unter Normal- und Lastbedingungen ohne READY-Handshake-Befund, die Timing-
  Assertion des MD-A3 trat auf (in einem von zwei Vollframes reproduziert) und ist
  in PR #46 an den Produktvertrag gebunden; unter CPU-Sättigung trat die
  READY-Familie erneut auf (Issue #47).
  Die fünf
  picklebaren MDA3-Worker-Fixtures (seit 2026-10-21 um `_instant_target` als
  Baseline-Aufruf ergänzt) liegen in
  `skills/mail-desk/tests/attachment_worker_fixtures.py`; das Testmodul aliasiert
  sie nur, damit ein gespawnter Worker sie ohne Import des ganzen Testmoduls samt
  Client auflösen kann (reine Fixture-Struktur, kein Runtime-Vertrag). Der
  `ocrmypdf`-`tool_version` wird aus installierten Distributionsmetadaten gelesen
  (fehlend/fehlerhaft -> `unknown`, kein Tool-Import-Fallback) und ist keine
  Worker-Laufzeitattestierung; Prozessisolation und Timeouts bleiben unverändert.
  Diagnose:
  [`docs/analysis/issue-10-stability.md`](../analysis/issue-10-stability.md).
* **Kein Agent-Workspace:** Das Bundle verfügt über keine eigene Agent-Control-Plane (kein `.agents/`, keine Session-Lifecycles, keine Dummy-Data-Zones). Es ist eine Funktionsbibliothek und Desk-Föderation für konsumierende Agent-Workspaces (vgl. [`COMPLIANCE-REPORT-AGENT-ARCHITECTURE.md`](../../COMPLIANCE-REPORT-AGENT-ARCHITECTURE.md)).
* **Single Responsibility pro Sub-Skill:** Jeder Sub-Skill kapselt genau eine fachliche Domäne.

---

## 2. Sub-Skill-Topographie & Komplexitätsmatrix

Das Bundle ist intern stark asymmetrisch aufgebaut. Zur Vermeidung von Context-Overload ist die System Map föderiert:

PR #23 integriert den PDF-Stand mit Main `920ac3a` (#14 und #11). Die
deskbezogenen historischen Metriken bleiben Snapshots; die frische vollständige
Vier-Suiten-Abnahme wird im zugehörigen Run referenziert.

| Sub-Skill | Komplexitäts-Klasse | Dateien / Tests | Dokumentationspfad | Primäre Aufgabe |
| :--- | :--- | :--- | :--- | :--- |
| [`mail-desk`](../../skills/mail-desk/SKILL.md) | **Schwergewicht** (L2 System Map) | Kurzstatus: [§2.1](#21-mail-desk--verantwortlichkeits-detail-status-je-fr-paket) · aktuelle Metrik: [L2-Kopfzeile](../../skills/mail-desk/docs/system-map/README.md) | [`../../skills/mail-desk/docs/system-map/README.md`](../../skills/mail-desk/docs/system-map/README.md) | Mail-Ingest, Klassifikation, Quarantäne, Receipts, Draft-/Evaluierungs-Pipeline, Classifier-Routing, Himalaya-Adapter, Dossier-Synthese — Detailstatus je FR-Paket: [§2.1](#21-mail-desk--verantwortlichkeits-detail-status-je-fr-paket) |
| [`cloud-atlas`](../../skills/cloud-atlas/SKILL.md) | **Schwergewicht** (L2 System Map) | Aktuelle Metrik: L2-Kopfzeile | [`README.md`](../../skills/cloud-atlas/docs/system-map/README.md), [`objects.md`](../../skills/cloud-atlas/docs/system-map/objects.md), [`processes.md`](../../skills/cloud-atlas/docs/system-map/processes.md), [`effects.md`](../../skills/cloud-atlas/docs/system-map/effects.md) | Issue #22 **bewusste Scope-Reduktion:** `--only-file` konvertiert genau eine Quelle und merged genau einen Filemap-Eintrag per Roh-Splice (alle anderen Bytes identisch), versionierte unveränderliche Ziele unter `<output_dir>/_versions/` **direkt geschrieben** (kein Verzeichnis-Rename, ohne Aufräumlogik), atomarer Filemap-Replace als einziger Commit-Punkt, minimales Journal (`planned→staged→published→committed`), das **nie** umbenannt, archiviert oder gelöscht wird und dessen Pfad vor jeder Mutation gegen **alle** Einträge der Ziel-Filemap (auch den der Quelle, inkl. Windows-Aliase) geprüft wird (Claim → fail-closed); **Recovery meldet nur** (nachweislicher Commit → weiter, sonst fail-closed ohne Writes). Kein Move/Delete von Artefakten im Produktpfad (auch nicht im Worker; im `--only-file`-Modus bleiben DOC-Short-Path-Staging/LO-Profil im kurzen Data-Zone-Verzeichnis `data/ca-doc/<run-id>`; Profil in beiden DOC-Zweigen, `source.doc` und gestagtes Derivat nur im Short-Path-Zweig (initial ab `>= 240` Zeichen geplantem Quell-/Derivatpfad, nur Windows, oder einmaliger Retry bei eindeutigem LibreOffice-Pfadlängenfehler, auch < 240 und auf POSIX), direkter Pfad ohne Kopie; Profil-URI `<= 120`; POSIX normalisiert Separatoren nicht; der Vollscan nutzt temporäre Verzeichnisse, Word-COM hat kein LO-Profil); einzige Ausnahme: atomarer `os.replace` von Filemap und Journal; OCR schreibt direkt ohne `os.replace(x, x)`). Kein Vollscan-Anteil (ein regulärer Vollscan kennt den Version-Root nicht), keine Fremdreferenz-Ermittlung (Schutz nur gegen die eigene Ziel-Filemap), keine physische Quarantäne/Aufräumlogik (Issue #97 ergänzt nur eine rein lesende logische Retention-/Quarantäne-Klassifikation ohne Move/Delete; >365 Tage hat Vorrang vor den neuesten zwei Versionen; ohne fehlerfreie Katalogbindung von `output_json`+`output_dir` (inkl. Aliasfeldern/Defaults) ist sie nicht autoritativ, Katalog-Guardfehler blockieren nur die Verifikation, unlesbare Quell-Keys mit aktiver Referenz bleiben `unresolved`), keine Journal-Archivierung, keine Sibling-Koordination; Quelle und Ziel-Filemap werden nie hydratisiert (Platzhalter-Attribute inkl. `RECALL_ON_OPEN`, `stat`-Fehler fail-closed, Prüfung vor jedem Öffnen). OS-Locks pro Storage (Output exklusiv, Eltern shared, Filemap exklusiv) und Base-Hash-Prüfung unmittelbar vor dem Replace; kooperierende Läufe geschützt, Writer ohne Harness-Lease außerhalb des Vertrags. `run_ocr_on_pdf()` prüft `is_inplace` fail-closed via `os.path.normcase(os.path.realpath(...))` und setzt `--invalidate-digital-signatures` nur bei `not is_inplace` (`local_derivative`), niemals im In-place-Pfad (`enrich_source` bleibt für signierte PDFs blockiert). |  |
| [`calendar-desk`](../../skills/calendar-desk/SKILL.md) | **Schwergewicht** (L2 System Map) | Metrik-SSOT: L2-Kopfzeile · 254 Tests (6 Testmodule mit 254 Testmethoden) | [`../../skills/calendar-desk/docs/system-map/README.md`](../../skills/calendar-desk/docs/system-map/README.md) | CalDAV-Client, RFC-5545-Codec, Free/Busy-Engine, Slot-Suche, Zwei-Phasen-Write (`plan` -> `apply`), ETag-Preconditions, Journal/Recovery unter `data/calendar-desk/`. |
| [`project-catalog-entry`](../../skills/project-catalog-entry/SKILL.md) | Kompakt (Paket-Map) | 24 Dateien | [`objects.md#project-catalog-entry`](objects.md#31-projektkatalog-project-catalog-entry) | Validierung und Migration von `memory/references/projects/projects.json` und Workpackages. |
| [`topic-catalog-entry`](../../skills/topic-catalog-entry/SKILL.md) | Schlank (Paket-Map) | 3 Dateien | [`objects.md#topic-catalog-entry`](objects.md#32-themenkatalog-topic-catalog-entry) | Pflege von `memory/references/topics/topics.json` und Subtopic-Strukturen. |
| [`task-desk`](../../skills/task-desk/SKILL.md) | Schlank (Paket-Map) | 13 Dateien, 5 Testmodule + 1 Support-Modul / 66 Testmethoden (`git ls-files --cached --others --exclude-standard`, 2026-12-16) | [`processes.md#task-desk`](processes.md#2-handoff-workflow-mail-desk--task-desk) | Action-Item-Extraktion, Priorisierung und Todoist-Vorbereitung; implementierte stdlib-Python-Runtime (`task_preflight.py`, `task_dispatch.py`, `task_reconcile.py`, `task_desk_core.py`) für Preflight, Lock-guarded Dispatch, v2-Register-Lifecycle und Drift-Report; zweiter Batch-Eingang `synthesis_handoff` mit Release-Gate, persistierte `action_id`/`action_ref`, v1-read-only-Bridge (Issue #16; Runtime Issue #191; bleibt Paket-Map ohne eigene L2). |
| [`meeting-desk`](../../skills/meeting-desk/SKILL.md) | **Kompakt** (L2 System Map) | 21 Dateien (`git ls-files --cached --others --exclude-standard`, 2026-12-16); Metrik-SSOT: L2-Kopfzeile | [`../../skills/meeting-desk/docs/system-map/README.md`](../../skills/meeting-desk/docs/system-map/README.md) | Kanonischer Meeting-Writer (Issue #35): Record-v1-Validierung (`--record` 512 KiB Zeichen je Artefakt / 1 MiB Record; `--local` 4 MiB UTF-8-Bytes je Quelldatei, Issue #49), vertrauenswürdiges Katalog-Routing, Objektregister `{"meetings": [...]}`, Journal/Ownership/Recovery unter `data/meeting-desk/`; Adapter schreiben nur Records, der Clean-Transcript-Builder delegiert seine Publikation, akzeptiert `--date` als Epoch-Ganzzahl oder strikten ISO-Kalendertag (#52 P2) und trennt die Bereinigung als Builder-Lauf von der reinen `--check`-Reproduzierbarkeit (#52 P8); Belege dürfen aus `memory/references/` oder dem reinen Leseort `memory/operations/` stammen (#52 P7). Issue #190: CLI-Subcommands `--publish-summary`/`--retitle` (Plan/Apply/Lease/Envelope, modus-irrelevante Flags Exit 2), `--reviewed` → `curated` + `content-changed`-Dedupe, Builder-`--check` ohne Dateinamen-Stamm-Fallback/begrenzter `--out`-Frontmatter-Read/pures Check ohne `--workspace`/Register-Auflösung nur bei fehlender Pfadoption inkl. Alias→stabile ID sowie read-only `meeting_preflight.py` (strukturierter `evid_context`) und `finalize_meeting.py` (Collect → ein LLM-Pass → Apply/Verify inkl. EVID-Render/Append mit Default-Idempotenz und Journal-Schutz) ([CLI/Vertrag](../../skills/meeting-desk/scripts/README.md), [Datenmodell](../../skills/meeting-desk/references/data-model.md), [L2](../../skills/meeting-desk/docs/system-map/README.md)). |
| [`event-documentation`](../../skills/event-documentation/SKILL.md) | Kompakt (Paket-Map) | 8 Dateien (Issue #14, 2026-10-18, `git ls-files --cached --others --exclude-standard`) | [`processes.md`](processes.md#3-meeting--event-intake-workflow) | Source-bound ungeprüfte Event-Entwürfe für Projekte und katalogisierte Topic/Subtopic-Events; Writer-Vertrag in `references/event-writer.md`. |


#### 2.1 Mail-Desk – Verantwortlichkeits-Detail (Status je FR-Paket)

**Issue #58 – zwingende Execute-Reviewgrenze:** Jeder Execute-Auftrag benötigt
den vollständigen H2-Vertrag und eine passende Approval-Receipt; fehlende Felder
stoppen mit `incomplete_contract` vor Mailbox-/lokalen Batch-Mutationen, auch bei
vollständig ungebundenen Altmanifesten. Die Runner-Fassade prüft vor Transport-
Readiness, der Execute-Owner nochmals vor Journal/Progress/Index/Log/Evidence.
`pipeline` liest/klassifiziert nur und liefert einen Pending-Draft ohne Sent-Sync,
Execute, Verify oder Handoff. FR-04/`dossier_apply` prüft inneren H2-Vertrag plus
bestehende äußere Dossier-Receipt; keine Ausnahme und keine automatische Freigabe.
Receipt-Formate und Hash-Kanonisierung bleiben unverändert.
Der CLI-Wrapper prüft denselben Vertrag vor eigenen Logs/Pruning und übergibt den
geprüften Snapshot per stdin (Runner revalidiert). Er bindet `--data-dir` kanonisch an den
lease-geprüften `--workspace` (`<workspace>/data/mail-desk`) und ebenso sein Ausgabeverzeichnis
`<workspace>/tmp/mail-batch` vor mkdir/Prune/Child; jede Symlink-/Junction-/Reparse-Komponente
(auch intern/gebrochen) sowie externe Consumer oder ein fehlender Workspace stoppen mit
`WorkspacePathError` vor Child/Read/Write. Die Prüfung ist statisch: ein konkurrierender
Same-User-Mutator (TOCTOU/Hardlink) bleibt außerhalb der kooperativen Lease-Grenze und erfordert
OS-Isolation (Issue #91).
Details: Mail-Desk-L2 und [`Batch-Vertrag`](../../skills/mail-desk/references/batch-runner.md#review-gebundene-kandidatenzahl).

**Issue #8:** read-only Event-Dossier-Fassade mit fünf Stages; `apply` komponiert
nur den vorhandenen `dossier_apply`-Request, Handoff verlangt vollständige
quellengebundene Apply-/Verify-Ergebnisse. Report verifiziert Source-/Output-
Receipts ohne Inhaltsfreigabe. **Issue #14:** separater `event-documentation`-
Writer für ungeprüfte mailbasierte Entwürfe, Topic-Bootstrap nach Katalogisierung,
No-Clobber und begrenzte fail-closed Recovery; Report unterstützt beide Owner.
Handoff bleibt projektgebunden, Matcher unverändert. High Risk: User-Merge-Gate.
Details und aktuelle Messwerte: L2-Kopfzeile sowie
[`references/event-dossier.md`](../../skills/mail-desk/references/event-dossier.md).

Kanonische Langfassung der mail-desk-Zelle der Komplexitätsmatrix (§2). Die Zelle
in §2 nennt nur Kurzstatus + Anker; Änderungen an Verantwortlichkeiten erfolgen
ausschließlich hier (Null-Informationsverlust, zitierfähige Anker).

- **Mail-Ingest, Klassifikation, versionierter Quarantäneindex** (MD-Q1/MD-Q2/MD-C1
  Schema 1 mit additiven Coverage-Feldern), **Coverage-Vertrag** (MD-C1),
  **Disposition, Verifiable Receipts & Discard-Recovery-Journal** (MD-Q3).
- **Kontextgebundene Receipt-Klassen-Grenze** mit interner Maschinen-Autorisierung
  (FR-15/MD-E1-T03).
- **Policygebundene Anhang-Evaluierung** mit linearer Fetch/Extraktions/Handoff-
  Komposition (FR-15/MD-E1-T05) und **fail-closed Fehler-/Reason-Matrix**
  (FR-15/MD-E1-T06).
- **MD-E1-Paketabnahme** mit hermetischem End-to-End-Nachweis
  Inspect → Fetch → Extract → Handoff und Zero-Write-Garantie (FR-15/MD-E1-T07).
- **Standardmäßig aktive `draft`-Integration** mit fail-closed-Härtung, kanonischer
  Handoff-Revalidierung und deterministischer `already_fetched`-Idempotenz
  (FR-15/MD-E2-T01/T02).
- **Opt-in `inspect`-`manifest_proposal`** (FR-15/MD-E2-T03).
- **MD-E2-Paketabnahme** mit hermetischem Real-Pfad-Nachweis bis zum persistierten
  Projekt-`DraftManifest` (FR-15/MD-E2-T04).
- **Classifier-Entflechtung** mit kanonischen Matching-Ownern und kontrahierter
  Facade (FR-13/MD-M1-T01–T04).
- **Quarantäne-Paketierung** unter `core/quarantine/` mit identitätserhaltenden
  Legacy-Shims (FR-13/MD-M2, FR-13 geschlossen).
 - **Katalogtreues Routing** mit `routing_priority`, Exaktcode-vor-Kontakt und
   `do_not_route_if` für Projekte und Topics inkl. Newsletter-Mapping (FR-17/MD-R1).
 - **Personen-Mehrdeutigkeit bei generischem Betreff** (Issue #63): Ein Kontakt,
   den mehrere Projekte führen, ist ohne Projektidentität im Betreff kein
   High-Confidence-Signal; katalogbelegte Body-/Preview-Signale (Keywords,
   weitere Kontakte, Domains, Projektkürzel/-ID/-Aliase) arbitrieren. Neutraler Body oder
   Gleichstand endet als `unknown`/`unclassified` in `INBOX` mit
   `review_required: true` statt geratenem Routing; die
   `classifier_revision`-Rotation ist dokumentiert.
 - **DNR-gegatete Sibling-Kohärenz** (FR-17/MD-R2).
 - **Begrenzte Client-Deadlines** für mehrordrige Himalaya-Operationen (FR-17/MD-R6).
 - **Versionsbewusster Himalaya-Adapter (1.2.x / 3.x):** genau eine
   `himalaya --version`-Probe pro Executable wählt das Profil (`1.2.x` → v1
   byte-identische argv, `3.x` → dokumentierte v3-argv/JSON); unbekannte/fehlende
   Versionen stoppen fail-closed vor jedem Mailbox-Kommando. Der `-c`-Config-Token
   ist profilabhängig und wird aus dem aufgelösten Pfad abgeleitet (kein erneutes
   Lesen von `HIMALAYA_CONFIG`): v1 erhält die normalisierte UNC-Admin-Share-Form,
   v3 die native Schreibweise (lokale Admin-Share-Angabe → `<drive>:\...`, echter
   Remote-UNC bleibt unverändert); der Bootstrap-Existenzcheck läuft weiterhin auf
   dem aufgelösten Pfad. Ein Non-Zero-v3-Kind liefert seinen JSON-Fehler auf
   stdout; der Adapter speichert nur begrenzte `himalaya_error_code`/
   `himalaya_error_message` (max. 500 Zeichen) plus `exit_code` (bei jedem
   v3-Non-Zero-Exit), auch bei `error: {type, message}`, und nutzt diese für Meldung und
   Transient-Klassifikation, sonst stderr; v3 Exit Code `3` mit nicht-leerer
   `errors`-Liste wirft fail-closed `himalaya_partial_listing_error`
   (`exit_code: 3`, Zähler, max. 10 bereinigte `listing_errors` ohne
   Mail-Inhalte), kaputtes Exit 3 bleibt `himalaya_command_failed`.
   `get_oldest_envelopes` liest unter v3 `oldest-first` genau eine Seite
   (`max_pages=1`), gibt eine saubere leere v3-Antwort ohne Fallback-Schleife
   zurück und propagiert Listing-Fehler fail-closed (`HimalayaInvocationError`,
   kein falsches `inbox_zero`); `mail_desk_batch_cli._summary()` liest
   `total_drafted` zuerst auf Top-Level (`drafted: 0` bei Leerläufen).
   `himalaya_timeout` trägt Timeout, Dauer und die beiden Partial-Pipe-Längen.
   Die zentrale Abbildung
   (`core/himalaya_profile.py`) und die strikte v3-JSON-Grenze
   (`core/himalaya_normalize.py`: Live-Objektform `{envelopes,errors,nextPage,total}`
   von 2026-11-27 mit Pflichtkey `messageId` `string|null`; die Top-Level-Arrayform
   bleibt als Kompatibilitätsform akzeptiert) tragen
   alle Aufrufstellen; v3 hat kein `envelope thread` (Map aus der Liste) und kein
   mailbox-weites Expunge (`imap expunge <MAILBOX>` ist IMAP-only und mailbox-weit,
   `message delete` ist nur in Trash endgültig). `delete_draft`/`replace_draft`
   nutzen unter v3 die explizit gecachte `UIDPLUS`-Capability-Probe (`imap raw`),
   flaggen genau die Ziel-UID per begrenztem `imap store` und entfernen sie per
   `SELECT "<folder>"` + `UID EXPUNGE <uid-set>` nur nach bestandenen
   Preflight-/Postflight-Guards; fehlendes UIDPLUS liefert
   `expunge_uidplus_unsupported` vor jedem Write, jede Auswahlabweichung
   `expunge_selection_failed` ohne weiteren Write (v1: `flag add deleted` +
   `folder expunge`). `create-mailbox` /
   `ensure-mailbox` legt fehlende Ordnerstufen idempotent an (v3 via
   `mailbox create [--parent <parent>] <name>`, v1 via `folder create <path>`,
   Delimiter aus Folder-Antwort oder `--delimiter`). Ein Move läuft unter v3
   **nativ** (`message move -f <src> -t <tgt> <id>`) mit Zielverifikation und ohne
   Copy+Delete-Emulation; der v1-Trip bleibt byte-identisch. Die v1-Emulation
   verweigert auf einem **Gmail/JMAP**-Account (`resolve_himalaya_backend_type`
   bestimmt den Backend aus String-`backend`, v1-`backend.type` oder der einzigen
   `gmail`/`jmap`/`imap`-Sektion des gewählten Accounts; unbekannt oder ambig ⇒
   v1-Trip) vor jedem Kommando mit
   `himalaya_move_unsupported`; ein nativer Move ohne autoritative Message-ID
   verweigert mit `himalaya_move_unverified`. `mail_desk_move_and_patch` prüft bei
   fehlender Index-Quelle zuerst `INBOX` vor dem Multi-Ordner-Sweep und meldet
   `move_completed` für den nativen Move und `copy_completed` nur für den
   v1-Trip; `modes/execute` (`copy_as_move` bei `target != source`) nutzt unter
   `PROFILE_V3` ebenfalls natives `message move` samt Zielverifikation und
   überspringt `message delete` (Journal-Meilensteine bleiben erhalten). Unter v3 versucht `search_mailbox` zuerst `envelope search mid:<id>`
   und fällt bei leerem/nicht-fatalem Ergebnis auf normalisierten `Message-ID`-Abgleich
   in der abgerufenen `envelope list`-Seite (sowie bei Einzelordner-Suche begrenzt
   via `--page-token` bis `MAX_V3_PAGES`) zurück, während Timeout, Query-Refusal
   und inkompatibles JSON fail-closed bleiben. `mail_desk_himalaya_client --input`
   (`execute_manifest`) weist leere, widersprüchliche (`operations` + `items`)
   oder fehlerhafte Manifeste (inkl. Singular `operation`) fail-closed ab und
   behält die Eingabedatei auf der Platte. Der v3-Fehlerkanal (`_parse_v3_stdout_error` + `run_himalaya`) wertet neben `code`/`error` auch `message`, verschachtelte `error.type`/`error.message` und `errors`-Listen aus und fällt bei leerem `stderr`/JSON auf `exit code <N>` zurück; vollständige Fehlerobjekte in Timeout-Partial-stdout werden ebenfalls begrenzt ausgewertet. Der v3-Read bildet das typisierte `headers`-Objekt ab (inkl. `cc`/
   `references`), v3-Suchwerte werden pimdir-konform gequotet (`subject:"…"`), und
   der v1-CRLF-Kompensator des stdin-APPEND entfällt unter v3. Der Adapter ist
   hermetisch getestet, ohne Live-Mailbox-Nachweis.
   Detail: L2-Map §47.
 - **Teilmengenfähiger Verify-Scope** mit Runner-Provenienz und kanonischem
   Evidence-Fallback (FR-17/MD-R7).
 - **Deterministische MIME-Inventarkette** mit Feldkonsistenz-Gate (FR-17/MD-R3).
 - **Inline-Bild-Policy** für die automatische Auswertung (FR-17/MD-R4).
 - **Vertragsdokumentation und Laufzeit-Hygiene** (FR-17/MD-R5).
 - **Reply-Heuristik:** Abschluss-/Dankesmails ohne konkrete Anforderung werden
   auf `needs_reply: false` herabgestuft, in beiden Klassifikationspässen; zitierte
   Thread-Historie zählt dabei nicht als Anforderung; kanonischer Owner
   `core/matching/reply_heuristics.py` (FR-17/MD-R8).
 - **Workspace-Agnostizismus:** Reply-Trigger und Desk-Policies kommen aus dem
   Desk-Signals-Katalog des konsumierenden Workspace (`memory/references/mail-desk/
   mail-desk.json`, Schema 1, fail-loud bei Drift); Sent-Index-Einträge tragen den
   verifizierten Batch-Account; das Zoom-Recording-Routing gehört dem Topic-Katalog
   (FR-18/MD-S1–S3).
 - **Desk-Signals-Doku + Katalog-Validator:** Pflegevertrag/Semantik dokumentiert
   (SKILL.md, batch-runner.md, topic-catalog-entry, FR-21/MD-S4); read-only
   Workspace-Katalog-Validator `skills/mail-desk/scripts/catalog_validator.py`
   (topics/projects/mail-desk, kanonischer Envelope, Exit 0/1/2, FR-21/MD-S5).
 - **Hashgebundene Approval-Receipts + read-only Promotion-Preflight:**
   `core/attachment_promotion.py` (MD-P1) bindet Human-Receipts kanonisch an
   exakt einen `attachment_filing_candidate` (Review-Payload: Candidate-Hash,
   Quarantäne-Identität, Storage/`scan_dir`/Ziel, Filemap-Snapshot-Hash) und
   prüft read-only fail-closed mit 13 Stopcodes; null Mutationen auf jedem Pfad.
   **Atomarer Storage-Writer (MD-P2):** `promote_attachment()` im selben Modul —
   frischer MD-P1-Preflight vor dem ersten Write, hash-chain-Journal unter
   `data/mail-desk/attachment-promotions/`, atomarer `os.link`-No-Clobber,
   Re-Verify-before-Cleanup-Invariante, Inventory-Cleanup unter bestehendem
   Lock; Cloud-Atlas-Handoff bleibt MD-P3 (Human Gate separat).
 - **Basename-Contract-Reconcile (Issue #9):** `validate_attachment_filename`
   lehnt Win32-Speicheralias (Trailing-Dot/Space) und Control-Characters
   fail-closed ab, erlaubt aber kollisionsfreie Embedded-Dot-Basenames
   (`agenda..pdf`); Raw-MIME-Namen bleiben als `original_filename` im Inventar
   erhalten (keine Sanitization-Launderung) und werden im Fetch vor I/O
   erneut fail-closed validiert (`FilenameDriftError` bei Drift). Leserichtung
   je Pin-Gruppe dokumentiert in L2-Map §30.
 - **Draft-APPEND über die binäre stdin-Pipe (Issue #11):** `run_himalaya`
   erhält den keyword-only Seam `stdin_bytes`; der Payload wird strict als
   UTF-8 validiert (`ValueError` ohne Payload-Inhalt, bevor Executable-/Config-
   Auflösung und Subprozess laufen — upstream würde ungültige Bytes still
   abschneiden), dann geht jeder Draft als exakte UTF-8-Bytes über stdin
   (`message save -o plain`, Schwelle 0, kein Größen-Split, kein
   argv-Rohliteral), weil Himalaya 1.2.0 im Nicht-TTY-/Nicht-JSON-Modus nur
   stdin liest (`lines()` mit CRLF-Join); ein großes argv-Argument scheitert
   zusätzlich an `WinError 206`. Ein Transport-CRLF kompensiert die
   Normalisierung, `-o plain` verhindert den JSON-Bypass; `save_draft` fängt nur
   `HimalayaInvocationError` und klassifiziert ihn als `draft_save_failed` ohne
   Verifikation/Journal/Fallback/Retry, andere Fehler propagieren. `OSError`
   (Start oder Kommunikation, Payload- und Nicht-Payload-Pfad) →
   `himalaya_launch_failed` mit unbekanntem Ausgang/nicht wiederholt. Detail:
   L2-Map §33.
 - **Gebundene Draft-Diagnose (Issue #19, opt-in, Default aus):** ein rein
   diagnostischer, explizit menschlich autorisierter Pfad
   ([`../../skills/mail-desk/scripts/core/diagnostics.py`](../../skills/mail-desk/scripts/core/diagnostics.py),
   Client-Subcommand `diagnose-draft`) über den **bestehenden** `run_himalaya`-Seam
   (keyword-only `diagnostic_capture`, Default `None` = unverändert). Geschlossener
   versionierter Request (Workspace/Account/Folder/Operation/`save_draft`, Account
   **explizit und nicht-null**, `workspace_id`==Rootname) plus **separater**,
   hashgebundener Operator-Review-Input (kein `reviewed` im Manifest, keine
   kryptografische Behauptung); read-only Account-Bindung über den echten
   `readiness`-Loader; alle read-only Preflights **vor** dem Einmal-Marker; shared
   Lock-Guard mit `allow_legacy=False` (Lease/Conversation aus Argument oder
   `WORKSPACE_LOCK_LEASE_ID`/`WORKSPACE_LOCK_CONVERSATION_ID`). Fester Kindfilter
   (`off,imap_client::stream=trace,imap_codec::response=warn`), begrenzter
   fail-closed Parser (64 KiB/128 Events, nur feste Kinds plus Zählwerte; exakte
   Continuation-Byte-Signatur) und additive Evidenz unter
   `data/mail-desk/diagnostics/` ohne Mailfelder/Zugangsdaten/Pfade und ohne rohen
   Kind-stdout; keine Verifikation, kein Retry, kein Fallback, kein Cleanup.
   Detail: L2-Map §35.
 - Himalaya-Adapter, Dossier-Synthese.
 - **Lokale Injection-Barrier (Issue #62, Grenzvermerk):** mail-desk filtert
   untrusted Mail-Ingress vor dem Agent-Context deterministisch und rein lokal:
   feste `<untrusted_mail_content>`-Fences, Scan auf instruction-ähnliche
   Muster, URLs, Anhänge, Steuerzeichen und Homoglyphen, Quarantäne-Evidence
   unter `data/mail-desk/injection-quarantine/` und ein hash-gebundener
   `injection_barrier`-Manifestblock, der `execute`, `sign_manifest`,
   CLI-Wrapper und den inneren `dossier_apply`-Execute mit
   `injection_quarantine_present` stoppt. Kein Cloud-Sanitizer, keine neue
   Runtime-Abhängigkeit; `inspect` bleibt mailbox-read-only, die bestehenden
   Write-Gates bleiben unverändert. Durch diese Barrier bleiben `classifier.py`/
   Matching und `classifier_revision` unangetastet; die separate
   Issue-#63-Regeländerung rotiert `classifier_revision` (siehe §8). Vollständiger Vertrag:
   [L2 §39](../../skills/mail-desk/docs/system-map/README.md#39-issue-62--lokale-injection-barrier).
 - **Additiver normalisierter `message_id` in `list_envelopes` (Issue #103, versionstolerant):**
   `op_list_envelopes` liest das von Upstream-master als camelCase `messageId`
   serialisierte `Envelope.message_id` und toleriert die Snake-Case-Variante;
   nur ein brauchbarer, wohlgeformter Wert ergänzt je Eintrag genau ein
   normalisiertes `message_id` (flache Kopie, Reihenfolge sonst unverändert).
   Fehlende, `null`-, leere, ungültige und widersprüchliche Werte erzeugen kein
   Feld und fallen fail-closed auf den bestehenden `envelope thread`-/
   `message read`-Identitätspfad zurück; eine doppelte Envelope-ID behält den
   Wert nur bei durchgehend identischen, brauchbaren Occurrences. Der lokale
   Himalaya 1.2.0 liefert das Feld nicht. Abgeleitete Bequemlichkeit, keine
   dauerhafte Identität; Envelope-IDs bleiben Locator, Skip-Entscheidungen
   unverändert. Detail:
   [L2 §44](../../skills/mail-desk/docs/system-map/README.md#44-issue-103--cli-batch-skip-über-envelope-thread-und-transportzähler),
   [Adapter](../../skills/mail-desk/references/backends/himalaya.md#envelope-messageid-version-tolerant).
 - **Verbindliche Kontext-Konsultation (Issue #64):** Vor Analyse und
   Post-Batch-Synthese wird für jedes berührte oder kandidierende Projekt/Topic der
   kanonisch deklarierte Kontext in fester Reihenfolge konsultiert (Event-Dossier;
   bei Projekten die `events/<slug>/index.md`-Ablage, bei Topics die
   `subtopics[].events[]`-Referenz; Subtopic-Spezialnotiz/Steuerdateien;
   Cloud-Atlas-`cloud_sync`), Owner und Scope nur aus
   `projects.json`/`topics.json`. Strikter Single-Home-Vertrag, Evidenzlog
   bleibt Chronologie, jeder Kontext liefert einen Konsultationsnachweis. Vertrag:
   [`synthesis.md`](../../skills/mail-desk/references/synthesis.md); Detail:
   [§11](#11-issue-64-verbindliche-kontext-konsultation) und
   [L2 §40](../../skills/mail-desk/docs/system-map/README.md#40-issue-64--kontext-konsultation-und-anti-duplication).

---

#### 2.2 Calendar-Desk – Verantwortlichkeits-Detail (Paket CD-1 bis CD-4a)

- **RFC-5545 Codec & Fencing (CD-1):** Parser, Serializer und Injection-Fencing (`<untrusted_calendar_content>`) für VCALENDAR/VEVENT/VALARM mit kanonischer Hash-Berechnung (`content_sha256`) und Zeilenfaltung.
- **CalDAV-Client & Free/Busy (CD-2):** Stdlib-basierter CalDAV-Client mit HTTP Basic Auth, Discovery (`current-user-principal`, `calendar-home-set`), Time-Range-Report, Free/Busy-Aggregation und Slot-Suche (`find-slots`).
- **Zwei-Phasen-Write-Engine (CD-3):** Strenger Zwei-Phasen-Workflow (`plan` -> `apply`) mit ETag-Preconditions (`If-Match` / `If-None-Match`), 412-Precondition-Failed-Konflikterkennung, atomarem Recovery-Journal unter `data/calendar-desk/journal/`, Proposal-Persistierung unter `data/calendar-desk/proposals/` und Workspace-Lock-Erzwingung (`allow_legacy=False`).
- **mail-desk .ics Bridge (CD-4 Vorbereitung):** Extraktion von Kalenderanhängen in mail-desk mit `extract_calendar_objects` und Schema-Parität zu `event_dossier.py` (`{"uid", "sequence", "recurrence_id", "content_sha256"}`). Scope-Grenze (#14): CD-1 bis CD-3 implementiert; CD-4 (Desk Bridges `event_dossier.py`, `ingest-ics`, `match-meeting`) und CD-5 als Restumfang in Issue #81 deklariert.
- **System Map & Bundle Integration (CD-4a):** L2 System Map, Router-Integration im Root-SKILL.md und Standalone-Lock-Testrunner (`test_standalone_workspace_lock.py`).

---

## 3. Navigationsmatrix der Paket-Map

| Dimension | Dokument | Inhalt auf Paket-Ebene |
| :--- | :--- | :--- |
| **Nomen** (Struktur & Zustand) | [`objects.md`](objects.md) | Konsumierende Datenzonen, globale Kataloge (`projects.json`, `topics.json`), Lock-Leases, CLI-Envelopes. |
| **Verben** (Ablauf & Transformation) | [`processes.md`](processes.md) | Desk-übergreifende Workflows, Handoffs (Mail → Task, Meeting → Katalog, Cloud → Mirror). |
| **Seiteneffekte** (Umwelt & Grenzen) | [`effects.md`](effects.md) | Bundle-weite Invarianten, Lock-Zwang, Data-Zone-Containment, Zero-Mutation im Bundle. |

### 3.1 Metrik-SSOT: Kanonische Stellen und Änderungscheckliste (DOC-M1, FR-16)

Die Git-Index-Metrik (getrackte Dateien je Sub-Skill, `scripts/`- bzw. `core`-Zerlegung,
Testmodule, Testanzahl) wird **nicht mehr an mehreren Stellen als Literal gepflegt**:

- **SSOT je Ebene:** Die L2-Subsystem-Map (`skills/<desk>/docs/system-map/README.md`,
  Kopfzeile) ist die kanonische Stelle für die Sub-Skill-Metrik. Die L1-Komplexitätsmatrix
  (§2) referenziert die L2-Karte oder nennt keine Zerlegung; historische Snapshots in den
  [FR-Nachweisen](../features/CONTEXT.md) sind **bewusst eingefrorene
  Abnahmewerte** und werden nicht fortgeschrieben (sie tragen den Zeitstempel
  ihrer Paketabnahme). Die Root-Ledger sind entfernt (2026-10-21); ihre
  Inhalte liegen in der Git-Historie und unter
  [docs/archive/feature-ledgers/](../archive/feature-ledgers/README.md);
  neue Workstatus-/Abnahmenachweise liegen im Issue/PR und dessen Run.
- **Frische-Erhebungsregel:** Vor jedem Dokumentations-Commit, der eine Metrik nennt,
  wird der Wert frisch per `git ls-files` bzw. Testlauf erhoben — nie aus einer anderen
  Dokumentstelle kopiert.

**Änderungscheckliste (alle Stellen je Metrik-Änderung, deterministisch abzuarbeiten):**

1. L2-Subsystem-Map, Kopfzeile (z. B. `skills/mail-desk/docs/system-map/README.md` §Kopf).
2. L2-Subsystem-Map, ASCII-Diagramm in §1 (Datei-/Mode-Zerlegung), falls die Zerlegung
   sich ändert.
3. L1 `docs/system-map/README.md` §2-Komplexitätsmatrix: nur die Zelle „Dateien / Tests"
   des betroffenen Sub-Skills (Zerlegung nur via Anker auf die L2-Karte).
4. L1 §1-Systemübersicht-Diagramm (Sub-Skill-Datei-Anzahl in Box-Labels).
5. `SKILL.md`-Stellen mit Feld-/Schemazählern (z. B. Pflichtfelder des Quarantäneindex).
6. Aktuelle Verträge/Specs synchron halten; neue Workstatus-/Abnahmenachweise
   im Issue/PR und dessen Run, keine neuen FR-Records oder Ledger-Einträge.
7. Verifikation: `git grep` über die neuen Literale muss genau die Stellen der Checkliste
   treffen; historische Snapshots bleiben absichtlich unangetastet.

---

## 4. Die 5 fundamentalen Bundle-Invarianten

1. **Zero Runtime Mutation im Bundle-Root:** Das Repository `office-intelligence` mutiert sich zur Laufzeit niemals selbst. Skripte schreiben ausschließlich in den deklarierten Ziel-Workspace.
2. **Workspace-Lock Ownership:** Jede schreibende Operation (Ersetzen, Erstellen, Löschen) in einem Ziel-Workspace erfordert eine gültige, lease-gebundene `workspace-lock`-Autorisierung. Legacy-Bypässe (`allow_legacy=True`/`WORKSPACE_LOCK_ALLOW_LEGACY`) sind normativ verboten und im `mail-desk`-Attachment-Fetch-/Extract-/Quarantäne-Pfad **geschlossen** (FR-15/MD-E1-T01): der shared Guard läuft ausnahmslos mit `allow_legacy=False`, und weder Env-, Parameter- noch Manifest-Werte können Legacy reaktivieren; zulässig bleibt nur die vertrauenswürdige Lease-/Conversation-ID der Harness-Control-Plane. Ergänzend ist der bounded read-only Produktions-Preflight gegen getrackte Quarantäne **implementiert** (FR-15/MD-E1-T02): nach der Ownership-Prüfung prüft `quarantine_preflight.py` den Git-Index am `workspace_root`, und ein getrackter Quarantänepfad (oder ein nicht sicher lesbarer Index) stoppt fail-closed vor dem ersten Quarantäne-/Derivat-Write. Die kontextgebundene Receipt-Klassen-Grenze ist ebenfalls **implementiert** (FR-15/MD-E1-T03, `attachment_authorization.py`): die interne Maschinen-Autorisierung (`receipt_class: "machine"`, `receipt_type: "attachment_auto_evaluation"`, prozessinterne Provenienz) wird ausschließlich im `evaluation`-Kontext akzeptiert, während Filing/Promotion/Export/Disposition/Apply-Discard/direkter Fetch sie fail-closed abweisen und typenlose menschliche Receipts unverändert bleiben. Der policygebundene Evaluierungs-Orchestrator `attachment_evaluate` ist mit **FR-15/MD-E1-T04** als Skeleton begonnen, mit **FR-15/MD-E1-T05** um die positive Auswertungsstrecke erweitert und mit **FR-15/MD-E1-T06** um die fail-closed Fehler-/Reason-Matrix geschlossen (`skills/mail-desk/scripts/core/attachment_evaluation.py`): er revalidiert echte MIME-Kandidaten, prüft vorab den Workspace-Lock, komponiert die bestehenden kanonischen Seams linear (`op_attachment_fetch` → `extract_attachment_content` → `build_attachment_analysis_handoff` → `validate_attachment_handoff`) unter einer gemeinsamen `run_id` und gibt das staged `attachment_evaluation` (`used_for_classification: false`, `classifier_revision: null`) plus den validierten `attachment_analysis_handoff` zurück. Der erfolgreiche Pfad endet `completed`/`handoff_ready`/`auto_evaluated` mit befüllten sicheren `files[]`; ein validierter `blocked_on_required_attachment`-Handoff bleibt `completed`/`still_ambiguous` (niemals `supplementary`). T06 bildet exakt erwartete kanonische Ausnahmen und den terminalen Extraktionsstatus auf bounded `failed`-Envelopes ab (`lock_unavailable`, `policy_blocked`, `quota_exceeded`, `fetch_failed`, `extraction_failed`, `handoff_invalid`) mit `authorization: "not_applicable"`, leerem `files[]` und ohne Handoff-Geschwister; kanonisch gültige, unvollständige erforderliche Evidenz bleibt `required_for_decision`. Die `DraftManifest`-Installation bleibt MD-E2. Mit **FR-15/MD-E1-T07** ist MD-E1 als Paket abgenommen: ein hermetischer End-to-End-Test belegt Inspect → policygebundenen Fetch → begrenzte Extraktion → validierten Handoff bei null Mailbox-/Promotion-/Export-/Dispositions-Writes; Reklassifikation und `DraftManifest`-Installation bleiben **MD-E2**; MD-E2-T01, MD-E2-T02 und MD-E2-T03 (fail-closed-Härtung, kanonische Handoff-Revalidierung, AST-/Katalog-/Hash-gebundene Revision, deterministische `already_fetched`-Idempotenz und opt-in `inspect`-`manifest_proposal`) sind implementiert; mit **FR-15/MD-E2-T04** ist die Paketabnahme über den hermetischen Akzeptanztest `skills/mail-desk/tests/test_batch_runner_mde2_acceptance.py` abgeschlossen (ein einziger realer Pfad Body/Full-Read → mehrdeutig → realer `text/plain`-Anhang → genau eine `untrusted_external`-Neuklassifikation → persistiertes Projekt-`DraftManifest` mit bounded `attachment_evaluation`, `used_for_classification: true` und 64-Hex-`classifier_revision` bei null Mailbox-/Netzwerk- und null Execute-/Promote-/Export-/Filing-/Dispositions-/Katalog-/Cloud-Seiteneffekten). **FR-15 ist geschlossen.** Details: [`effects.md`](effects.md) §2 und die L2-Karte [`skills/mail-desk/docs/system-map/effects.md`](../../skills/mail-desk/docs/system-map/effects.md) §3.
3. **Strikte Data-Zone-Konformität:** Erzeugte Artefakte dürfen nur in den vier kanonischen Zonen des Ziel-Workspaces abgelegt werden:
   - `memory/references/`: Dauerhafte Wissens- und Katalogstrukturen
   - `memory/evidence/`: Feste Nachweise und Sitzungsprotokolle
   - `memory/cloud/`: Lokale Arbeits- und Konvertierungsspiegel
   - `data/`: Flüchtige oder maschinengenerierte Betriebsdaten (z. B. Mail-Quarantäne)
   - **Leseort, keine Datenzone (Issue #52 P7):** `memory/operations/` ist **ausschließlich** Leseort für Beleg-Referenzen in Korrekturdateien; Schreiboperationen bleiben auf die vier Data-Zones beschränkt.
4. **Dual Evidence Prinzip:** Trennung von operativer Evidenz (Mails, Transkripte, Downloads) und konsolidierter Referenz (Kataloge, Notizen, Action Items).
5. **Structured CLI Envelopes:** Skriptausgaben erfolgen ausnahmslos als parsebares JSON über standardisierte Hüllkurven mit deterministischen Stopcodes.

**Trust-Grenze (Issue #91):** Die Workspace-Lease koordiniert kooperierende Harnesses/Prozesse; sie ist
**keine OS-Sicherheitsgrenze** gegen einen Same-User-Adversar. Ein solcher kann Pfade zwischen Prüfung und
Zugriff austauschen (TOCTOU) oder Hardlink-/Symlink-Aliase anlegen. Statische Symlink-/Junction-/Hardlink-
Härtung bleibt bestehen; vollständige Isolation erfordert OS-Mittel (separater Benutzer, Namespace/Container
oder ACLs) und ist Issue #91, nicht Teil dieses Bundles.

---

## 5. FR-15/MD-E2-T01 + T02 + T03 + T04 Status (Mail-Desk)

**FR-15/MD-E2-T01** implementiert die standardmäßig aktive `draft`-Anhang-Auswertung, die
gegenseitig exklusiven Optionen `--evaluate-attachments`/`--no-evaluate-attachments` (nur
direktes `draft`/`inspect`; `draft` default an, `inspect` default aus) und die genau einmalige
Neuklassifikation mit additivem finalem `attachment_evaluation` je Draft-Item
([`../../skills/mail-desk/SKILL.md`](../../skills/mail-desk/SKILL.md),
[`../../skills/mail-desk/references/batch-runner.md`](../../skills/mail-desk/references/batch-runner.md)).
Nur ein unklares Item ruft `attachment_evaluate`; der validierte Handoff bleibt als
`untrusted_external` gekapselt und wird nie persistiert. **FR-15/MD-E2-T02** härtet die Grenze
fail-closed: die vollständige bounded MD-E1-Outcome-Matrix bleibt item-lokal in Review/`INBOX`,
Identitäts-/Quellen-Pairing-Fehler sind Bindungsfehler (`handoff_invalid`), der `ready`-Handoff
wird vor der Klassifikation kanonisch revalidiert, fortbestehende Mehrdeutigkeit erhält
`completed`/`still_ambiguous` mit `auto_evaluated` und sicheren `files[]`, `classifier_revision`
bindet den normalisierten AST des Classifier-Regelmoduls plus Kataloge und konsumierte Hashes,
unerwartete Backend-/Programmiervertragsfehler schlagen fail-loud über
`AttachmentReclassificationContractError` fehl, und ein deterministischer, PII-freier Run-ID je
Nachricht erreicht im zweiten Default-Lauf MD-E1 `already_fetched` ohne Doppel-Fetch.
**FR-15/MD-E2-T03** verdrahtet den opt-in `inspect`-Vorschlag
([`../../skills/mail-desk/scripts/core/modes/inspect.py`](../../skills/mail-desk/scripts/core/modes/inspect.py)):
`inspect` bleibt ohne Opt-in rein lesend; nur `evaluate_attachments: true` ergänzt einen
top-level, nicht ausführbaren `manifest_proposal`, der denselben
`draft_manifest`- + `install_draft_attachment_evaluations`-Flow wie `draft` nutzt, und eine
ausführbare Batch-Manifest-Datei entsteht weiterhin nur bei explizitem `manifest_file`.
Mit **FR-15/MD-E2-T04** ist die Paketabnahme abgeschlossen
([`../../skills/mail-desk/tests/test_batch_runner_mde2_acceptance.py`](../../skills/mail-desk/tests/test_batch_runner_mde2_acceptance.py)):
der hermetische Akzeptanztest beweist in einem einzigen realen Pfad Body/Full-Read →
mehrdeutig → realer `text/plain`-Anhang → genau eine `untrusted_external`-Neuklassifikation
→ persistiertes Projekt-`DraftManifest` mit bounded `attachment_evaluation`
(`used_for_classification: true`, 64-Hex-`classifier_revision`) und null
Mailbox-/Netzwerk- sowie null Execute-/Promote-/Export-/Filing-/Dispositions-/Katalog-/
Cloud-Seiteneffekten. **FR-15 ist geschlossen.** Mail-Desk-Karten: L2
[`README.md`](../../skills/mail-desk/docs/system-map/README.md) §5, `processes.md` §3.2/§3.3,
`objects.md` §6, `effects.md` §6.

---

## 6. FR-13/MD-M1-T01–T04 — Matching-Foundation, Projekt-/Topic-Vertikale & Facade-Kontraktion (MD-M1 abgeschlossen)

Mit **FR-13/MD-M1-T01** beginnt die Classifier-Entflechtung im `mail-desk`-Subsystem:
`skills/mail-desk/scripts/core/matching/` ist ein eigenständiges Unterpaket mit den
kanonischen Ownern `date_parser.py` (`parse_date_to_year_month`) und `ambiguity.py`
(Ranking/Unique-Choice, Cross-Kind-Conflict, Fallback). Mit **FR-13/MD-M1-T02** kommt der
kanonische Owner `matching/project_matching.py` hinzu: er besitzt die Artefakt-Primitive
(`_artifact_text_matches`, `_artifact_code_matches`, `_artifact_candidate`),
`_select_project_artifacts`, `_catalog_artifact_title`, `_project_context_label`, den
geteilten `_evidence_read_escalation`, `_build_project_evidence` und den extrahierten
Root-Match-Owner `select_project_match`, der die zuvor inline in `classify_email` liegende
Projektkatalog-Schleife kapselt (Katalogreihenfolge, First-Match, High/Medium-Konfidenz,
Ergebnisform) und seit Issue #63 die Kontakt-Mehrdeutigkeits-Arbitrierung ergänzt: Bei
generischem Betreff und einem Kontakt, den mehrere nicht-unterdrückte Projekte führen,
entscheidet ausschließlich ein katalogbelegtes Body-/Preview-Signal; ohne Signal oder bei
Gleichstand entsteht ein explizites Review-Ergebnis (`unclassified`/`INBOX`,
`review_required: true`) statt eines geratenen Projektziels. Mit **FR-13/MD-M1-T03** kommt der kanonische Owner
`matching/topic_matching.py` hinzu: er besitzt die Topic-/Subtopic-/Operation-/Event-Signale,
-Auflösung, -Validierung, -Evidenz und die Safe-Target-Guards sowie die beiden extrahierten
Owner-Callables `select_topic_match` (geordnete Root-Topic-Katalog-Schleife plus
Unique-Subtopic-Fallback/Override; liefert das exakte Gewinner-Katalogobjekt unter `catalog`,
sodass keine zweite Katalog-Suche nötig ist) und `materialize_topic_details`
(Subtopic/Operation/Event-Anreicherung, Evidenz, Validierung, Cross-Kind-Conflict und sichere
Synthesis-Targets). `classifier.py` bleibt die kompatible Facade, re-exportiert jeden
verschobenen Callable per Objektidentität und leitet den Root-Projektentscheid über
`select_project_match`, den Root-Topic-Entscheid über `select_topic_match` und die
Topic-Detailanreicherung über `materialize_topic_details`. Keine verschobene
Matching-Implementierung bleibt als Kompatibilitätskopie in der Facade; Full-Body-Eskalation,
Thread-Vererbung, Sent-/Final-Index-Kontext, Anhangsbindung und Manifest-Drafting bleiben
dort. Verhalten, Katalogsemantik und Ergebnisform bleiben unverändert, und es entsteht kein
Importzyklus. Der `classifier_revision`-Fingerprint bindet die geordnete AST-Quelle-Menge
`classifier.py`, `matching/ambiguity.py`, `matching/date_parser.py`,
`matching/project_matching.py`, `matching/topic_matching.py` host-pfad- und
kommentarinvariant und fail-closed.
**MD-M1-T04 (abgeschlossen):** Mit **FR-13/MD-M1-T04** ist die Facade auf 810 physische
Zeilen kontrahiert (≤ 813; Baseline 2.035) und das MD-M1-Paket abgenommen. Die
verbleibende project/topic-Domänenauswertung (Full-Read-Evidenz-Rebuild und
Thread-Ordner-Inheritance) liegt jetzt bei den bestehenden Ownern
`matching/project_matching.py` (`match_thread_project_inheritance`,
`resolve_full_read_project_evidence`) und `matching/topic_matching.py`
(`match_thread_topic_inheritance`, `resolve_full_read_topic_evidence`); `classifier.py`
behält Katalog-I/O, Full-Reader-I/O, Zwei-Pass-Orchestrierung, Thread-Referenzparsing und
Final-Index-Parent-Lookup, Anhangsbindung und Manifest-Drafting und hält die Reihenfolge
Projekt-vor-Topic sowie exakte Katalogobjekte, Entscheidungs-, Evidenz-, Notiz- und
Zielsemantik. Der Kompatibilitätsvertrag
[`../../skills/mail-desk/tests/test_classifier_compatibility_contract.py`](../../skills/mail-desk/tests/test_classifier_compatibility_contract.py)
sichert die gesamte Basissymboloberfläche. Da sich die gebundenen Regel-ASTs in MD-M1
einmalig geändert haben, rotierten die vorhandenen `classifier_revision`-Werte genau
einmal (genehmigt); der Fünf-Quellen-AST-Fingerprint bleibt `classifier.py`,
`matching/ambiguity.py`, `matching/date_parser.py`, `matching/project_matching.py`,
`matching/topic_matching.py`. **Mit FR-13/MD-M2 ist die Quarantäne-Paketierung abgeschlossen
und FR-13 geschlossen:** die sechs Quarantäne-Owner (`quarantine_index.py` — umbenannt aus
`attachment_quarantine_index.py` —, `attachment_fetch.py`, `attachment_extract.py`,
`attachment_filing.py`, `attachment_policy.py`, `attachment_handoff.py`) liegen kanonisch
unter `scripts/core/quarantine/`; die alten `core/attachment_*.py`-Pfade sind dünne
`sys.modules`-aliasende Shims mit Objektidentität für Importe, Monkeypatch-Seams und
`core.__init__`-Re-Exports (804 Tests grün, `classifier_revision` unrotiert).
**Issue #63 (2026-11-04)** ändert die ASTs von `classifier.py` und
`matching/project_matching.py`; die vorhandenen `classifier_revision`-Werte rotieren
gegenüber dem Basisstand genau einmal (dokumentiert, nicht still),
`CLASSIFIER_RULES_VERSION` bleibt `md-e2-classifier-rules-v1`.
**Issue #64** ändert die Classifier-/Matching-ASTs nicht und rotiert
`classifier_revision` nicht: die Kontext-Konsultations-Metadaten entstehen additiv
in `core/context_consultation.py` nach der Klassifikation (§11).
L2-Detail: [`../../skills/mail-desk/docs/system-map/README.md`](../../skills/mail-desk/docs/system-map/README.md) §6 und §7.

---

## 7. Issue #16 / Issue #191 — Task-Desk Batch-Handoff, Kandidatenverträge & Python-Automation (implementiert)

**Status:** Die Task-Desk-Verträge aus Issue #16 sind mit **Issue #191** als
deterministische, stdlib-only Python-Runtime implementiert:
`skills/task-desk/scripts/task_desk_core.py` plus die drei Entrypoints
`task_preflight.py` (read-only Kontext), `task_dispatch.py` (Validierung,
Lock-guarded Persistenz, Adapter-Dispatch) und `task_reconcile.py` (Lifecycle-Close,
Dry-Run, Drift-Report); 5 Testmodule + 1 Support-Modul / 66 Testmethoden unter
`skills/task-desk/tests/`. Kanonischer JSON-Envelope
`{action, success, state, message, data, error}` (einzeilig via `--json`, Exit
0/1/2, auch argparse-Fehler als Envelope), atomare Writes je Datei
(`tempfile` + `os.replace`, UTF-8, LF). **High Risk** (normative Schemas, Dedupe,
Locks) bleibt mit **Human-Merge-Gate**; Task-Desk bleibt bewusst Paket-Map ohne
eigene L2-Karte.

**Zweiter Batch-Eingang:** Neben dem bestehenden `dossier_handoff` (unverändert)
konsumiert `task-desk` den `mail-desk`-`synthesis_handoff` nur, wenn der
**quellengebundene `completion_report`** `status: "completed"` und
`handoff_released: true` meldet, die verifizierten IDs alle Quell-IDs decken und der
freigegebene `data.synthesis_handoff` `pending` trägt. Erzeugt wird der Report nur
über `core/completion.py`, `modes/verify.py` und `modes/reconcile.py`; ein bare
`pending`, ein `results: success` oder ein Rohlauf genügen **nicht**. Kein neuer
Freigabemechanismus; `batch-*-synthesis.md` ist kein kanonischer Produceroutput.

**Persistierte Kandidatenverträge:** `task-desk` vergibt bei der ersten Aufnahme eine
opake, persistierte `action_id` (zufällige UUID4, nicht aus Text/Message-ID/
Fingerprint abgeleitet); `action_ref` (`{action_id, source}`) ist die **einzige**
Rückreferenz. Wiedererkennung nur über exakt passende `source`; ähnlicher Text allein
ist kein Merge/Skip/Neuanlage. `review-queue.json` (Zielvertrag `version: 2`,
`updated_at`, `entries`) ist ein kleines Audit-/Candidate-Register, kein
Todoist-Spiegel; `created-tasks.json` übernimmt dieselbe `action_id`/`source` plus
Adapter-/Task-ID nach bestätigtem Erfolg. Dispatch-Persistenzlücken enden
`dispatch_unknown` (kein blindes Retry, keine Exactly-once-Behauptung). Vollständige
Verträge: [`../../skills/task-desk/references/task-schemas.md`](../../skills/task-desk/references/task-schemas.md).

**Legacy-Lesestatus:** Der beobachtete Bestand ist `version: 1` (read-only,
`legacy_read_only`/`review_required`) und **nicht** mit v2 kompatibel; kein
`fingerprint`→`action_id`-Alias, keine automatische Migration/Normalisierung.
Aktivierung von v2 und Bestandstransfer sind **separat autorisiert**. Details in der
Task-Desk-Referenz und in [`objects.md`](objects.md) §3.5, [`processes.md`](processes.md)
§2 und [`effects.md`](effects.md) §2/§3.

**Runtime-Verträge (Issue #191):** Decision-Records werden strict validiert
(`title`, `source`, `evidence_ref`; optionale Routing-/Due-/Label-Felder,
`action_ref`/`new_action`+`reason`, `due_date: null`; unknown keys fail-closed).
`created-tasks.json` trägt additiv die Lifecycle-Felder `status` (`open`/`closed`)
und `closed_at` (RFC3339-Z, nur bei `closed`); `task_reconcile.py` markiert
effektiv offene Einträge als `closed`, deren `external_ref.task_id` nicht mehr in
den aktiven Todoist-Tasks erscheint, ohne Identität/Attribution zu ändern (completed
vs. deleted wird nicht behauptet). Preflight ist strikt read-only und benötigt
keinen Lock; Reconcile schreibt nur bei Änderungen und nie im `--dry-run`.
Fehlende Register bleiben unknown inventory: nur `task_dispatch.py
--bootstrap-empty-registers` schreibt beide leeren v2-Register, und nur wenn beide
fehlen; v1 bleibt read-only ohne Byte-Rewrite/Alias, Dispatch verweigert v1-Mutationen.
Einzelne Attributionsfelder (`title`, `context_title`, `evidence_ref.anchor`, `reason`,
`source.id`), `context.id` und Register-`title` lehnen Kontrollzeichen und
Zeilenumbrüche ab (C0/DEL, C1 `U+0080-U+009F` inkl. NEL, `U+2028`/`U+2029`); die
Attribution prüft defensiv exakt fünf Zeilen und wird ebenso wie die
Adapter-Argumente vor dem Persistieren des `awaiting_dispatch`-Eintrags aufgebaut
(kein Orphan-Eintrag bei Ablehnung). `--todoist-cache` verlangt ein JSON-Objekt mit
Pflicht-`tasks`-Array (fehlend/malformed ⇒ fail-closed vor Planung/Writes);
Reconcile-Real-Writes verlangen beide Register als valide v2-Register (fehlende/v1-Queue
verweigert den Write; `--dry-run` meldet/plant nur). Adapterwerte werden als
`--option=value` übergeben; `--timeout-seconds <= 0` ist ein Argumentfehler (Exit 2).
Adapter (`todoist-api`) bleibt extern und unverändert: `list_tasks.py --all
--compact --json`, `create_task.py` mit `p1→4`…`p4→1`, Timeout; Timeout/non-zero/
malformed/fehlende Task-ID/post-confirm-Index-Write-Fehler ⇒ `dispatch_unknown`
ohne Retry. `update`/`close`-Nutzung, API-v1-`due_string`-Fix, `--all`/`--compact`
und fehlende Section-Listings sind Follow-up außerhalb dieses PRs.

**Lock/Write-Grenze:** Consumer-`workspace-lock`-Lease (`allow_legacy=False`) vor
jedem lokalen Task-Desk-Write und Dispatch; der shared Guard wird in place geladen
(nie kopiert), Root-Auflösung `--workspace-lock-root` → `WORKSPACE_LOCK_ROOT` →
`<workspace>/.agents/skills/workspace-lock`, fehlende Installation fail-closed.
Atomar je JSON-Datei (`tempfile` + `os.replace`), **keine** Multi-File-/SaaS-
Atomarität und keine Exactly-once-Semantik (L1 [`effects.md`](effects.md) §2/§3).
Mail-Desk-Seite:
[`../../skills/mail-desk/docs/system-map/README.md`](../../skills/mail-desk/docs/system-map/README.md) §34.

## 8. Issue #12 (partiell, O2) — Folder-scoped Reconcile-Kandidat

Nach unterbrochenem `copy_as_move` ist die Source-Envelope-ID kein verlässlicher
Ziel-Hinweis. Eine persistierte `final_envelope_id` hat weiter Vorrang;
Source-`envelope_id` wird sonst nur bei nicht-`copy_as_move` oder
`final_folder == source` übergeben, andernfalls `None`. Der read-only Report
trägt additiv `candidate_env_id` und `verify_diagnostics` (ohne Kandidat
`reason: "no_candidate_env_id"`). Maßgeblich bleibt die echte Message-ID-/
Zielordner-Verifikation. Kein Journal-/State-Schema, keine Retry-/Timeout-
Änderung und keine neuen IDs aus Copy-Ausgaben; #7 unverändert.

**Partiell:** Backend-Headerlatenz bleibt ungelöst; O1/O3/O4 nicht umgesetzt.
Additive Diagnose (Issue #12): `verify_diagnostics.header_reads` enthält pro
Aufruf maximal sechs `phase`/`elapsed_ms`/`outcome`-Einträge ohne Rohheader,
IDs oder Exception-Texte. Execute hält bei Copy-Verify-Erschöpfung nur den
letzten Versuch als `verify_last_header_reads` in bestehenden Journal-Details.
Keine Budget-/Retry-/Truständerung oder zusätzliche Mailboxoperation.
Vertrag: [begrenzte Headerdiagnose](../../skills/mail-desk/references/cli-operations.md#begrenzte-ziel-verifikationsdiagnose-issue-12).
L2: [Mail-Desk §36](../../skills/mail-desk/docs/system-map/README.md#36-issue-12-partiell-o2--folder-scoped-reconcile-kandidat).
Vertrag: [Batch-Runner, Modus reconcile](../../skills/mail-desk/references/batch-runner.md).
Regression: `skills/mail-desk/tests/test_reconcile_candidate_env.py`.

**Reihenfolgefix (2026-11-03):** Die Ziel-Verifikation prüft exakte
Subject-Treffer vor Prefix-Treffern und behält innerhalb jeder Gruppe die
Listing-Reihenfolge (neueste zuerst) bei; das frühere `reversed()` entfällt.
Ohne Kandidaten prüft der Fallback die ersten fünf Envelopes der
Listing-Reihenfolge. Kein neues Budget, keine neue Mailboxoperation; die
bestehenden maximal fünf Kandidaten plus optionaler Fast-Path bleiben.
Regression: `skills/mail-desk/tests/test_verify_header_diagnostics.py`.

## 9. Issues #65 und #66: Reconcile-Casefold, CLI-Apply und Skip-Known-Identität

**#66:** `skip_known` überspringt eine physisch vorhandene Mail nur noch dann,
wenn ihre eigene normalisierte Message-ID in `final-location-index.json`/`items`
steht. Der Subject/Absender-Signaturindex ist nicht-autoritativ und löst weder
`known_count`/`known_location` noch einen vorzeitigen Skip aus; Thread-Replies
mit gleichem normalisiertem Betreff, neuer Message-ID und ggf. anderem Absender
werden gelesen und gesammelt. Ein `signature_hint` am gesammelten Item ist
**nicht autoritativ**, kann im Inspect-Output erscheinen und ist keine
Skip-/Routing- oder Index-/Journal-/Evidence-Entscheidung. Der
`(subject, "")`-Fallback des Signaturindex gilt nur für eindeutige Subjekte.

**#65:** Der Reconcile-Report vergleicht die normalisierte Message-ID
case-insensitiv gegen den lowercased Evidenztext (leere ID matcht nie). Die
Runner-CLI erlaubt `--apply` nur mit `--reconcile`, setzt
`apply_local_repairs: true` und erzeugt eine explizite CLI-Approval-Receipt;
`--approved-by <NAME>` setzt den Reviewer (Default `cli-operator`). Read-only-,
Approval- und `check_folders`-Gates bleiben unverändert; die Mailbox wird nie
mutiert.

Keine Schema-, State-Machine- oder Retry-Änderung. L2:
[Mail-Desk §37](../../skills/mail-desk/docs/system-map/README.md#37-issues-65-und-66-reconcile-evidence-casefold-cli-apply-skip-known-identität).
Vertrag: [Batch-Runner](../../skills/mail-desk/references/batch-runner.md),
[CLI-Betrieb](../../skills/mail-desk/references/cli-operations.md).
Regression: `skills/mail-desk/tests/test_batch_runner_skip_known_identity.py`,
`skills/mail-desk/tests/test_reconcile_evidence_casefold.py`,
`skills/mail-desk/tests/test_batch_runner_reconcile_apply_cli.py`,
`skills/mail-desk/tests/test_batch_cli_wrapper.py`.

**Issue #103 (2026-11-11)** erweitert diese Skip-Klasse nicht: der
CLI-Batch-Skip (§15) baut nur eine flüchtige `id → message-id`-Map aus einem
`envelope thread`-Prozess und unterdrückt einen Einzel-Read ausschließlich dann,
wenn dieselbe normalisierte Message-ID bereits in `final-location-index.json`
steht und `id` plus `subject` identisch sind. Map-Treffer erzeugen keine
gesammelten Daten; fehlende IDs bleiben unbekannt und werden gelesen.


## 10. Issue #67: Rumpf-Batches und Inbox-Zero

Der Signer `mail_desk_sign_manifest.py` akzeptiert `--allow-fewer` und setzt
`allow_fewer = true` vor Hash und Self-Check; ohne Flag bleibt der Manifestwert
unverändert, `more_than_expected` und fehlende Review-Felder bleiben Fehler.
`items == []` ist ein strukturierter No-op (Exit 0, `noop`/`is_empty`/`signed:
false`, keine Manifest-Änderung); fehlende oder nicht-Listen-`items` bleiben
Fehler. Das Draft-Resultat trägt `is_empty` und `inbox_zero`; bei `inbox_zero`
ist der Lauf ein abgeschlossener No-op (`status: completed`, `processed: 0`) ohne
Review/Signieren/Execute. Die Guard-Clause ist als Skill-Vorlage in SKILL.md und
im Batch-Runner dokumentiert; die Consumer-Pipeline `pipelines/mail-desk-batch.md`
(Consumer-Repo `boku-user`) bleibt ein separater Consumer-Schritt.

Keine Schema-/State-Machine-/Retry-Änderung; keine Mailbox-Mutation.
L2: [Mail-Desk §38](../../skills/mail-desk/docs/system-map/README.md#38-issue-67-dynamische-inbox-füllstände-rumpf-batches-und-inbox-zero).
Vertrag: [Batch-Runner](../../skills/mail-desk/references/batch-runner.md).
Regression: `skills/mail-desk/tests/test_batch_runner_empty_inbox.py`,
`skills/mail-desk/tests/test_maildesk_sign_manifest.py`,
`skills/mail-desk/tests/test_batch_runner_modes.py`.

## 11. Issue #64: Verbindliche Kontext-Konsultation

Der kanonische Vertrag für Post-Batch-Synthese und Konsultation ist
[`skills/mail-desk/references/synthesis.md`](../../skills/mail-desk/references/synthesis.md);
Telemetrie, Syntheseziele, Synthese-Handoff und Completion-Gate sind dorthin aus dem
Batch-Runner-Vertrag gezogen. Vor Analyse/Synthese wird je berührtem oder
kandidierendem Projekt/Topic der deklarierte Kontext in fester Reihenfolge
konsultiert: (1) Event-Dossier; bei Projekten ist die
`events/<slug>/index.md`-Ablage die Deklaration, bei Topics/Subtopics die
katalogdeklarierte `subtopics[].events[]`-Referenz, (2) Subtopic-Spezialnotiz bzw.
Operations-/Projekt-/Topic-Steuerdatei, (3) deklarierte `cloud_sync`-Maps. Owner und
Scope kommen nur aus `projects.json`/`topics.json`; bei Topics nicht katalogisierte
oder fehlende Strukturen sind `review_required`, nie still gebunden oder angelegt.
Anti-Duplication: striktes Single Home (Event-Dossier vor Subtopic-Notiz vor
Steuerdatei), Evidenzlog bleibt Chronologie, Eltern-`index.md` verweist nur.

Additive Classifier-Metadaten: `draft` und `inspect` (mit Manifest-Proposal) rufen nach
der Klassifikation `core/context_consultation.py`; bounded
`decision.artifact_candidates.events`/`.cloud_storage` (je max. 3), rein lesend und
beratend, ohne Routing-, Evidence-, Target- oder Approval-Wirkung. Keine Cloud-/Task-/
Wissensmutation. `classifier.py` und die Matching-Module bleiben unverändert,
`classifier_revision` rotiert nicht (§6).

L2: [Mail-Desk §40](../../skills/mail-desk/docs/system-map/README.md#40-issue-64--kontext-konsultation-und-anti-duplication).
Tests: `skills/mail-desk/tests/test_context_consultation.py`,
`skills/mail-desk/tests/test_synthesis_consultation_docs.py`.

---

## 12. Issue #18: Entwürfe mit Dateianhängen (erste Lieferung)

Der bestehende Draft-Builder und der bestehende binäre stdin-APPEND
(`skills/mail-desk/scripts/core/drafts.py`) tragen jetzt Klartext **und** bis zu 5
explizit benannte reguläre Dateien aus den vier Consumer-Datenzonen
(`memory/references/`, `memory/evidence/`, `memory/cloud/`, `data/` ohne
`data/mail-desk/`): höchstens 3 MiB je Originaldatei und höchstens 10 MiB für die
**vollständig serialisierte** MIME-Mail (Base64/CRLF/Header/Grenzen eingerechnet);
Überschreitung wird vor dem APPEND abgewiesen, nie gekürzt, geteilt, komprimiert
oder verlinkt. Der Anhangsmodus verlangt Workspace-Wurzel, echte Workspace-Lease
(`allow_legacy=False`) und den im Workspace gebundenen Account **vor** jedem
Dateizugriff; Dateien werden begrenzt, ohne Symlink-/Junction-Querung und mit
Handle-Identitätsprüfung vor dem ersten Byte gelesen und nur verpackt. Genau ein
APPEND, kein Retry bei unklarem Ausgang; Erfolg erst nach semantischem Rücklesen
genau einer gespeicherten Mail (Header, Text, Anzahl, Dateiname, MIME, dekodierte
SHA-256, keine MIME-Parser-Defekte, keine doppelten oder unbeabsichtigten Empfänger-/
Identitäts-Header), sonst `draft_verification_failed` ohne Löschen des alten Entwurfs. Die
Eindeutigkeitssuche liest den `Message-ID`-Header jeder Envelope (≤ 50 Lesungen; größere
Ordner fail-closed). Die 10-MiB-Grenze gilt für jeden Entwurf, auch ohne Anhänge. Ersetzen
ohne Anhangsangabe weigert sich bei einem alten Entwurf mit Anhängen, Defekten oder
mehrdeutiger Identität und nutzt sonst denselben verifizierten Ablauf wie mit Liste (auch
`[]` = vollständige Zielmenge). Das Draft-Journal führt additiv `attempts` (nur Metadaten).
Der CLI-Export landet vollständig auf der Platte; die Python-Ladegrenze (12 MiB + 1 Byte,
ein reguläres Handle) begrenzt nicht die vorgelagerte Übertragung. Windows ohne
`O_NOFOLLOW`/Hardlinks: Rennen werden erkannt, nicht verhindert. Kein HTML/Inline/Signatur,
keine beliebige EML (die vorbereitete Rohmail ist die zweite Lieferung, §13), kein Live-Nachweis.

L2: [Mail-Desk §41](../../skills/mail-desk/docs/system-map/README.md#41-issue-18--entwürfe-mit-dateianhängen-erste-lieferung).
Tests: `skills/mail-desk/tests/test_draft_attachments_*.py`.

## 13. Issue #18: Raw-EML-Import (zweite Lieferung)

`save-raw-draft --eml PATH` (Manifest `save_raw_draft`) legt eine vorbereitete reguläre `*.eml` aus den vier
Consumer-Datenzonen (`memory/references/`, `memory/evidence/`, `memory/cloud/`, `data/` ohne
`data/mail-desk/`) als ungesendeten Entwurf ab. Es gibt **keinen zweiten Schreibpfad**: dieselbe
Bindung (Workspace-Wurzel, echte Lease, gebundener Account **vor** dem Lesen), derselbe begrenzte
Dateileser ohne Symlink-/Junction-Querung, derselbe Message-ID-Vorcheck, dasselbe Journal, **genau ein**
binärer stdin-APPEND ohne Retry (unklarer Ausgang wird journalisiert) und dasselbe semantische
Zurücklesen genau einer gespeicherten Mail wie bei Builder-Entwürfen
(`skills/mail-desk/scripts/core/drafts.py`, `_append_and_verify`).
Profil (alles andere fail-closed, `raw_eml_*`): höchstens 10 MiB als Datei und normalisiert, UTF-8,
Zeilen höchstens 998 Oktette, strikter RFC-5322-Header, genau eine Message-ID `<dot-atom@hostname>`,
`To`/`Date` Pflicht, flaches `text/plain` oder `multipart/mixed` mit höchstens 5 Base64-Anhängen von je
höchstens 3 MiB; `To` und `Date` werden gegen die strikte RFC-5322-Grammatik geprüft (nur ASCII-Ziffern;
Unicode-Whitespace ist nur innerhalb von Kommentaren und Anzeigenamen in Anführungszeichen erlaubt; Kommas in
Anführungszeichen und Kommentaren trennen nichts; eine leere Gruppe mit nachfolgendem Leerraum/Kommentar bleibt wegen
eines Fehlers von Python 3.12 in `email.headerregistry` fail-closed abgewiesen), `Content-Type`/`-Disposition`/
`-Transfer-Encoding` von einem eigenen strengen RFC 2045/RFC 2231-Parser gelesen (genau ein Typ, keine Resttexte, keine
doppelten Parameter, Dateinamen ohne Pfad und `..`, Text nie als `attachment`; Parameterposition: `name` nur im
`Content-Type`, `filename` nur in der `Content-Disposition`, auch bei Text und `multipart/mixed`-Container), der Header-Block jedes MIME-Teils
strikt zerlegt, doppelte oder widersprüchliche `Content-*` abgewiesen und höchstens 64 MIME-Teile gezählt, bevor ein
Teil-Header geparst wird (`raw_eml_part_count_exceeded`; das Produktlimit bleibt 5 Anhänge). Fehlende oder
doppelte Message-ID, Fremdkodierung, Limitüberschreitung, ungültige Adresse oder ungültiges Datum stoppen vor
jedem Mailbox-Kontakt. Die Mail wird vor dem APPEND zu kanonischem CRLF normalisiert, weil Himalaya 1.2.0 stdin
zeilenweise liest und mit CRLF neu verbindet; Zeilenende-Form und SHA-256 von Quelle und Normalform stehen
in Ergebnis und Journal. Vor dem APPEND werden nicht-ASCII-Header (`Subject` und Display-Names, während `Message-ID`/`In-Reply-To`/`References` reines ASCII bleiben) per RFC 2047 kodiert (`encode_headers_for_append`). Der Nachweis ist semantisch (Header-Folge mit RFC-2047-Dekodierung, Teil-Header-Werte jedes MIME-Teils, Text samt
abschließenden Zeilenumbrüchen mit Toleranz für benigne `8bit`→`quoted-printable`/`base64`-Umkodierung und einzelne Zeilenende-Normalisierung bei `8bit`-UTF-8-Text, Anhang-Name/Typ/Größe/SHA-256), nicht bytegleich. Kein HTML/Alternative, kein Replace für Rohmails, kein Live-Nachweis (synthetische
Offline-Tests).

L2: [Mail-Desk §42](../../skills/mail-desk/docs/system-map/README.md#42-issue-18--raw-eml-import-zweite-lieferung).
Tests: `skills/mail-desk/tests/test_draft_raw_eml_*.py`.

## 14. Issue #88: Sent-Items-Handoff für die Synthese

`sync-sent` meldet im Envelope `new_count`/`new_items[]` (inklusive Cc, `In-Reply-To`, `References`,
Envelope-ID) und übergibt neue Sent Items als begrenzten (200), atomar geschriebenen, idempotenten Handoff
`data/mail-desk/new-sent-items.json` **vor** dem Fortschreiben von `sent-index.jsonl`. Ein
Konsum-/Dedupe-Ledger (`sent-synthesis-ledger.jsonl`, Schreiber ist der Consumer) markiert konsumierte Items und
verankert Folge-Mails im selben Thread über `In-Reply-To`/`References` am selben Vorgang. Ein unkonsumierter
Handoff wird nie überschrieben: weitere neue Items scheitern mit `handoff_pending` (Exit ≠ 0, nichts
indexiert, Handoff byte-gleich); ein inkonsistenter oder übergroßer Handoff ergibt `handoff_invalid` (die
kanonischen Item-/Feldgrenzen gelten auch beim Lesen, ein dateieigenes höheres `max_items` erweitert nichts), ein
schemaverletzendes Ledger `ledger_invalid`, statische Symlink-/Hardlink-Aliase von Index/Ledger/Handoff
(jeweils inkl. `<datei>.torn`-Sidecar) `sent_index_alias_invalid`/`ledger_alias_invalid`/`handoff_alias_invalid` (Preflight in
allen Einstiegen **vor** Index-/State-Nutzung, Mailbox-Read und Handoff-/Index-Write, `write_state none|state`,
keine automatische Löschung, Rerun ohne Reparatur scheitert gleich; `alias_kind: unverifiable` bei
Permission/IO ebenfalls fail-closed; Consumer-Reads `load_ledger`/`load_pending_handoff`/`load_sent_index`/
`read_handoff` fail-closed; Classifier propagiert Index-Alias statt `needs_reply: true`), ein Manifest mit
ungültigem `count` `sync_invalid_count`, eine fehlende
Backend-/Account-Bindung `backend_binding`, mehr als 200 neue Items in 200er-Batches (älteste zuerst,
Rest nach Konsum) und nach `max_pages`
weiterhin volle Seiten `sent_window_truncated` (kein Watermark-Advance, höheres-`max_pages`-Recovery; sonst
wird paginiert, kein sicherer Skip). Ein fehlender State bei bestehendem Index ist in allen Einstiegen
fail-closed `sent_initial_state_required`; ein verifiziertes `since` ist der exakte Start (nie der Watermark).
Leere Tage zählen; Erstlauf mit eingefrorenem Laufdatum und 60-Tage-Backfill bzw. `since`. `count`
ist ein Item-Budget; schon der erste nichtleere Tag über dem Budget stoppt mit `truncated`/`coverage_*` und
Recovery-Aufruf. Recovery eines Tages nur über
`sync_sent_items_by_dates_report(..., include_next_day=False, max_pages=...)` (int-/Singular-API melden
`handoff_deferred`), nicht über `--sync-sent N`/`count` oder `sync_sent_items(dates=[D])`, das D+1 mitliest;
Datums-CLI bewusst nicht vorhanden. Scheitert ein
Datumsfenster, wird der ganze Lauf vor jedem Handoff-/Index-Write verweigert (`sync_window_failed`,
`failed_dates`), damit das Wasserzeichen keine ältere Lücke überspringt; wurden zuvor bereits `>= 1` Tage
erfolgreich gelesen, sichert `data/mail-desk/sent-sync-checkpoint.json` die abgeschlossenen Tagesfenster atomar
für den nächsten Rerun (`checkpoint_saved`, `checkpoint_days`) und wird nach erfolgreichem Gesamt-Commit entfernt.
Checkpoint-Replays zählen als `envelopes_replayed`; `envelopes_examined` bleibt die Zahl der Live-Reads,
`total_envelopes_examined` ist die Summe beider.
`new_count`/`new_items`/`handoff` stehen auch in allen Fehler-Envelopes; `write_state` unterscheidet dort
wahrheitsgemäß `none`, `state` (nur `sent-sync-state.json`/Coverage-Schranke geschrieben, kein Handoff/Index)
und `unknown` (Schreibfehler — auch ein Handoff-Write nach möglicher atomarer Publikation — Plattenstand
unverifiziert; dann `new_count: null`); `partial` ist reserviert. Die persistente Schranke
(`initial_start`, `covered_through`) wird vor dem ersten Read bzw. jeder Rückspulung **vor** Handoff/Index
geschrieben, steht nie hinter einem unvollständigen Tag, rückt nur über einen zusammenhängenden angeforderten
Prefix und nie über heute/Punktabfragen vor; `since` springt nie über offene Coverage, das Legacy-Marker-File
wird non-destruktiv migriert. Future `initial_start`/`covered_through`, malformed/null-both State, future `since`
und `since` mit Zeitanteil werden vor jedem Read/Write abgewiesen; jeder originale State/Marker wird vor Merge
geprüft, `covered_through` gleich heute wird vor dem Read auf gestern zurückgesetzt. Altbestand
`initial_start:null` mit `covered_through` ist nicht sicher migrierbar und fail-closed
(`unsafe_null_initial_migration`, Wasserzeichen beweist keine lückenlose Untergrenze); eine bloße Quarantäne
reicht nicht. Fehlt bei bestehendem Sent-Index jede State-Datei, fail-closed `sent_initial_state_required` in
**allen** Einstiegen (Default, `dates`, Report, Singular/Plural) und unabhängig von einem parsebaren `at`;
nur ein vom Operator verifiziertes `since` (exakter Start, nie `min(Watermark, since)`, keine Punktdaten oder
CLI-Defaults) bzw. ein wiederhergestellter valider State erlaubt den Resync, datierte APIs reichen `since`
durch und angeforderte Tage davor sind fail-closed. Recovery bevorzugt über den Wrapper
`sync-sent --since ... --account ...` (maschinelle `verify_workspace_lock`-Prüfung vor Read/Write, stdin-Manifest);
nur ohne Wrapper direkt mit `--input`/`--stdin`, explizitem Account, ohne `--sync-sent` und unter derselben
gehaltenen/verifizierten Lease. Ein jüngeres `since` wird nicht angewendet; der Envelope meldet `since_ignored`,
`since_ignored_reason` und `effective_coverage_start`, älter/gleich wird angewendet. Nur autorisierte
Reparatur/Quarantäne mit validem Schema-JSON, keine autonome Löschung. Ungültige Header werden beim optionalen
Draft-Sent-Sync nur als echte ISO-/RFC-2822-Daten akzeptiert (kein Fallback 2026-01-01) und brechen keinen
vollständigen Sync ab; der Draft-Pfad schluckt nicht-Alias-Fehler wie bisher, propagiert aber statische
`sent_index_alias_invalid`/`ledger_alias_invalid`/`handoff_alias_invalid`. Das Source-Fenster statt Header-Datum
bestimmt Grenzen/Recovery. Nur der
klassifizierte `HimalayaInvocationError`/`himalaya_command_failed` mit exakt „envelope page out of bound“ ab
Seite 2 beendet die Pagination; das ist eine offline nicht verifizierte **Annahme**, sonst fail-closed. Doppelte
Ledger-`message_id`s: die erste gültige Zeile gilt für alle Indizes und führt den Thread-Anker. Der Crash-Vertrag
meint Prozess-Absturz (Stromausfall nur best-effort). Dual Evidence: Handoff = operative Evidence, Ledger =
Buchführung; beide nur in der Consumer-Datenzone `data/`. Nicht im Bundle: Synthese, LLM-Logik und die
Consumer-Pipeline (`pipelines/mail-desk-batch.md`); deren `inbox_zero`-No-op darf weder bei offenem Handoff
noch bei `handoff.state unknown|invalid` oder `pending_count: null` greifen – dann ist die Synthese blockiert,
bis ein Mensch die Ursache behebt; nur `pending_count == 0` bei `none|written` gilt als leer.
Der Issue bleibt offen; ungelöst bleiben Exactly-once, parallele Writer ohne Lease und das manuelle Löschen des
Handoffs. Seit Issue #107 ist das Consumer-Fenster zwischen dauerhafter Promotion und Ledger-Zeile über
`recover_promotion` (exaktes Tripel, Teil-/Mehrdeutigkeit stoppt) prüfbar; der Ledger-Vertrag ist additiv um
`outcome`/`source`/`reason_code`/`evid_id`, begründeten `no_evidence`-Konsum und den gestuften Legacy-Import
erweitert (§16).

L2: [Mail-Desk §43](../../skills/mail-desk/docs/system-map/README.md#43-issue-88--sent-items-handoff-für-die-synthese-deterministischer-bundle-teil).
Vertrag: [Batch-Runner](../../skills/mail-desk/references/batch-runner.md#modus-sync_sent-sent-index-und-synthese-handoff-issue-88),
[Log-Schema](../../skills/mail-desk/references/log-schema.md#new-sent-itemsjson-synthese-handoff-issue-88),
[Sent-Ledger #107](../../skills/mail-desk/references/sent-ledger-migration.md).
Tests: `skills/mail-desk/tests/test_sent_handoff.py`, `skills/mail-desk/tests/test_sent_ledger_*.py`.

## 15. Issue #103: CLI-Batch-Skip über `envelope thread` und Transportzähler

**Ziel:** Die Login-Flut großer Postfächer über einen CLI-only-Batch-Skip
senken, ohne einen zweiten IMAP-Transport. Ist `skip_known` aktiv, startet jeder
Scan genau einmal `himalaya envelope thread -f <folder> -o json` (60 s, kein
Retry) und baut eine prozesslokale Map `Envelope-ID → normalisierte
Message-ID`. Ein Envelope aus `envelope list` wird ohne Einzel-Read
übersprungen, wenn die Map ihn über gleiche `id` und identisches `subject`
eindeutig einer Message-ID aus `final-location-index.json` zuordnet. Alles
andere läuft unverändert über `get_single_email_details`. Kein `imaplib`, keine
Credentials, kein `UIDVALIDITY`, kein Cache über den Scan hinaus; PR #101 bleibt
unberührt. `envelope thread` ist **v1-only**: `_scan_unprocessed_emails`
prüft vorab über `_is_active_v3_profile()`, ob das v3-Profil aktiv ist, und
lädt die Thread-Map unter v1 weiterhin eager vor dem Listing (unveränderte
`['thread', 'list', ...]`-Aufrufreihenfolge). Unter dem v3-Profil entfällt der
Thread-Map-Aufruf und `v3_envelope_skip_entry` wird direkt inline aus dem
normalisierten `envelope list`/`envelope search`-Ergebnis ausgewertet (kein
`envelope thread`-/`-s 500`-Subprozess, kein `listing_envelope_thread_map`-Step),
während `load_envelope_thread_map` für direkte Aufrufer abwärtskompatibel bleibt
(L2-Map §47); ein Fehler deaktiviert weiterhin nur den Accelerator.

**Fail-closed:** F1 Map nur aus genau einem erfolgreichen Prozess mit gültigem
JSON-Array aus `[source, target, weight]`-Tripeln (Himalaya
`ThreadedEnvelopes`); jedes Element muss eine 3er-Liste mit zwei Node-Objekten
und einem ganzzahligen Gewicht `0..255` sein, sonst wird die ganze Map
verworfen. F2 dezimale `id != "0"` ohne umgebende Leerzeichen mit genau einer wohlgeformten Message-ID
(genau ein `@`, keine Leer-/Steuerzeichen, keine `<`/`>`, nichtleere Seiten,
keine `generated`-Domain); eine wiederholte `id` bleibt nur erhalten, wenn
**alle** Vorkommen gültig und identisch sind – abweichende oder ungültige
Duplikate entfernen die `id` vollständig. F3 Bindung nur bei gleicher `id` und
identischem `subject`; führende Nullen sind signifikant (`0007` ≠ `7`). F4 Map-Treffer erzeugt nie `collected` und fließt nie in
Index/Journal/Evidence/Anhänge; F5 fehlende ID = unbekannt = Einzel-Read; F6
bereits der **zweite** aufeinanderfolgende Transportfehler wird sofort als
strukturierter `mailbox_transport_blocked`-Abbruch ausgelöst (kein dritter
Prozessstart, kein Verschlucken durch Fallback-Pfade). Budgetprüfung,
Blockveröffentlichung und tatsächliche Prozess-Erzeugung teilen sich einen
Spawn-Lock: parallele Worker können weder den letzten Budgetplatz doppelt
reservieren noch nach veröffentlichtem Block starten. Die Session ist strikt
auf `inspect`, `draft` und `pipeline` begrenzt; `execute`, `verify`, `search`
und `sync_sent` behalten Ergebnis- und Fehlerform unverändert. Classifier-
Full-Read und Attachment-Raw-MIME reichen den Block durch, statt ihn als
Review-Item oder `fetch_failed` zu degradieren.

**Item-Isolation und Telemetrie (Follow-up 2026-11-13):** Ein Timeout von
`message read`/`message export` für genau einen Envelope ist ein Item-Fehler,
kein Transportausfall: Der Lauf läuft weiter, damit der Preview-Fail-safe des
Draft-Pfads das Item als Review-Kandidat behält (`read_error_reason: "timeout"`,
`read_escalation.fallback: "preview"`). Erst `ITEM_FAILURE_MAX_CONSECUTIVE = 5`
Item-Timeouts **ohne erfolgreichen Befehl dazwischen** blocken mit
`consecutive_item_failures_without_progress`; Netz-, Start-, Stdin- und
Nicht-Item-Timeouts behalten den unveränderten Zwei-Fehler-Schwellwert
`two_consecutive_transport_errors`. `transport_stats` bleibt das stabile
Zählerobjekt (`commands` mit `starts`/`retries`/`errors`); additiv liefert
`command_telemetry` je Kommandoklasse `duration_ms_total`, die letzten 20
Dauern, `last_exit_code`/`last_reason_code` (`duration_samples_per_command`
nennt das Limit), und `block_trigger` (im
`TransportBlocked`-Envelope als `transport_trigger`) nennt den auslösenden
Aufruf mit Kommandoklasse, Envelope-ID, Dauer, Exit und Reason. Als Fortschritt
zählt jeder erfolgreiche Befehl (auch der Preview-Read des nächsten Items);
eine Folge, in der nur Full-Reads timeouten, blockt daher nicht, sondern
erzeugt Review-Items. Ein Item-Timeout setzt einen laufenden
Transportfehler-Zähler nicht zurück (konservativ).
`runner-progress.json` trägt additiv `pid`/`heartbeat_at`;
`read_runner_progress` liefert eine read-only, liveness-geprüfte Sicht und
meldet einen verwaisten `status: "running"`-Zustand als `aborted` mit
`interrupted_at` und genullter ETA; `settle_stale_runner_progress` (mutierend,
im lease-gebundenen Lauf) oder der nächste Tracker schreibt ihn fest. Die
Pid-Prüfung ist best-effort und konservativ (unbekannt = lebend); PID-
Namespaces/-Reuse können einen toten Lauf als lebend erscheinen lassen, nie
umgekehrt. `heartbeat_at` ist informativ.

**Transportzähler:** `run_himalaya` zählt Prozessstarts, Retries und Fehler je
Kommandoklasse; das Ergebnis trägt `transport_stats` (Zähler,
`blocked`/`block_reason`, `start_budget`). Additiv liefert `command_telemetry`
je Klasse begrenzte Dauern (letzte 20), `last_exit_code` und
`last_reason_code`; `block_trigger`/`transport_trigger` nennen den auslösenden
Aufruf mit Kommandoklasse, Envelope-ID, Dauer, Exit und Reason. Additiv
partitioniert `starts_by_purpose` jeden erfolgreichen Prozessstart auf die neun
geschlossenen Zwecke (`thread_map`, `list`, `scan_preview`, `scan_inventory`,
`full_read`, `full_inventory`, `evaluation_raw`, `id_fallback`, `other`); die
Summe entspricht `process_starts`, `retries` bleibt Teilmenge, und der
Review-Hash bleibt unverändert. Das
Start-Budget ist über `transport_start_budget` im Manifest oder
`--transport-start-budget` konfigurierbar. Default sind 10.000: das
dokumentierte Fallbackfenster von 2.500 Envelopes kann pro Envelope bis zu zwei
Prozesse (Raw-MIME-Export plus Read) plus Listen-Tiers, Thread-Map und
Readiness auslösen; 10.000 deckt diesen Worst Case mit rund 2x Reserve ab und
bleibt reiner Runaway-Schutz.

**Grenzen:** CLI-Envelope-ID = IMAP-UID ist eine Implementierungstatsache der
gebündelten `email-lib`-Generation, nicht dokumentiert; `UIDVALIDITY` ist über
die CLI nicht sichtbar. Ohne serverseitiges `UID THREAD` (GroupWise) sinkt die
Abdeckung; F5 hält das Verhalten korrekt. A6 (absenderkontrollierte
Message-ID) ist als Baseline akzeptiert.

**Quellen-Reuse im frischen Draft-Scan (P2, 2026-11-23):** Der Draft hält die
ohnehin für den Scan exportierten EML-Bytes privat im Speicher (genau ein
frischer Scan, keine Persistenz, `finally`-Freigabe) und nutzt sie nur bei
exakter Identität inklusive der **EML-eigenen** Message-ID; sonst `None`.
Grenzen: 10 MiB je EML (`MAX_RAW_EML_BYTES`), `target_count × 10 MiB` gesamt und
`target_count` Quellen — Überschreitung verwirft die Quelle, der Scan-Export
bleibt unbeschränkt (Inventur unverändert), keine Truncation. Der erstmals
sichtbare Volltext wird nur bei aktivem Gate
`allow_scan_source_full_text=True` (Default `False`, validiert), in der
**modellierten, nicht live-belegten** Paritätsklasse (`eml_full_text_parity`)
und nach sauberer Injection-Barrier-Bewertung genutzt; sonst bleibt der
reguläre Full-Read (kein neuer Quarantäne-/Review-Pfad, Review-Hash
unverändert). Die Evaluation bleibt unabhängig aktiv und führt alle bestehenden
MIME-/Policy-/Lease-/Hash-/Handoff-Prüfungen unverändert aus. P1 ist im Draft
aktiv (Default `True`) und bleibt ungekoppelt; keine EML in Manifest,
`batch-inspected.json`, Progress, Index, Journal, Evidence oder Logs.

**P2 E1 (Default, gateunabhängig):** `run_draft_mode` legt für jeden frischen
Scan einen inneren Bind-Wrapper um den Full-Reader: bei `full_body=True` hängt
er den bestehenden `raw_eml_sink` an, sammelt die Exportbytes und bindet sie
nach dem Aufruf (`ScanSourceContext.bind`) nur bei nichtleerer Message-ID und
ohne bereits gehaltene Identität — kein Doppel-Bind, keine Poisoning-Kaskade;
Sink-/Bind-Fehler ändern kein Ergebnis, Preview-Aufrufe unberührt. Der aktive
`source_lookup` der Evaluation findet diese Bytes, sodass `evaluation_raw` bei
unverändertem `full_read`/`full_inventory` entfällt.

**P2 E2 (nur Gate `True`):** Der äußere Full-Text-Wrapper setzt
`allow_full_body_from_export=True` nur für `full_body=True` und nur ohne
gehaltene Scan-Quelle; eine abgelehnte gehaltene Quelle (Parität,
Injection-Barrier, Ableitung) hält den Export-Reuse aus, weil ihre Bytes
dasselbe Urteil tragen. Nach erfolgreichem Inventar-Export und vor dem CLI-Read
liefert dann derselbe Export den Full-Body über die gemeinsame
`raw_eml`-Ableitung (`_details_from_raw_eml`, `read_level: "full_body"`), wenn
die Paritätsklasse gilt und die EML-eigene Message-ID exakt der normalisierten
`fallback_envelope["message_id"]` entspricht; jede Abweichung fällt fail-closed
auf den unveränderten Read zurück (Transport-Block re-raised). Reihenfolge:
Bind-Wrapper innen, Full-Text-Wrapper außen.

**Preview-first für bekannte Lücken (`scan_profile`, P3, 2026-11-23):** Das
Draft-Opt-in `scan_profile` (Default `balanced`; nur `balanced`/`known_heavy`,
validiert vor jedem Mailboxzugriff) wählt die Scan-Sequenz; keine automatische
Profilwahl. Nur `known_heavy` **mit** `skip_known` liest nach einem Map-Miss
genau eine Preview ohne Export; ein Index-Treffer überspringt ohne Export und
ohne zweiten Read, sonst bleibt die Vorschau und nur bei Anhangbedarf folgt
genau ein Inventar-Export, der in die Vorschau merged (`has_attachment is
False` ohne Export). Identitätsdrift zwischen Preview und Export → keine
Vermischung, regulärer Export+Read. `balanced` behält die heutige Sequenz
(genau ein `get_single_email_details` pro Item, keine Probe). Beide
Scan-Schleifen und die Zähler bleiben unverändert; P1 aktiv (Draft-Default
`True`), P2-Full-Text
gegated, Evaluation-Reuse aktiv. Netto gegen `balanced`: die historischen
−1/±0-Zahlen galten vor der Aktivierung mit P1 aus bzw. auf einem P1-Miss. Mit
aktivem P1 ist `balanced` bei einem Klassentreffer export-only (1 Start):
bekannte Lücke `has_attachment is not False` ±0 gegen den Treffer/−1 gegen den
Miss, `has_attachment is False` ±0, unbekannt mit Inventar +1 gegen den
Treffer/±0 gegen den Miss (Preview + genau ein Export). Drift: 3 Starts gegen
den Treffer, 4 gegen den Miss (mit P1 aus 4 statt 2). Leere Preview-ID ohne
Anhang: 1 Start, ±0; sonst Preview + regulärer Pfad = 2 gegen den Treffer,
3 gegen den Miss.

**Pacing und transienter Backoff (P5, 2026-11-23):** `transport_pacing_ms`
(Default 0) hält zwischen zwei realen, nicht-Payload Starts der aktiven
Batch-Session (`thread`/`list`/`read`/`export` in `inspect`/`draft`/`pipeline`)
einen Mindestabstand **Start-zu-Start**; `transport_transient_backoff_s`
(Default 2.0, nur endlich positive Werte; `nan`/`inf` abgelehnt) ist der erste
transiente Retry-Backoff (`× (attempt + 1)`). Die Naht ist
`TransportStats.start_process` mit optionaler injizierbarer Uhr/Sleep (sonst zur
Aufrufzeit `time.monotonic`/`time.sleep`): Warten unter dem Spawn-Lock, erneute
Block-/Budget-Prüfung danach, Referenz erst nach erfolgreichem Start;
`pace=False` für APPEND/Payload und Diagnose, Map-Skips starten keinen Prozess.
Config und CLI-Flags nur für `inspect`/`draft`/`pipeline`, validiert vor jedem
Mailboxzugriff; Pilot 250/5.0; `pacing_ms` ist auf 1 Stunde (3.600.000 ms)
begrenzt (der Betreiber wählt den Wert darunter und verantwortet die
Wartezeit), `nan`/`inf` und
Zahlen jenseits des Float-Bereichs werden abgelehnt. Defaults, #112 (2/5),
APPEND und der
Standalone-Client bleiben unverändert; Snapshot additiv `pacing_waits`,
`pacing_wait_ms_total`, `pacing_ms`, `transient_backoff_s`.

**P1-Erweiterung der EML-Preview-Klasse (P1ext, 2026-11-24):** Die reale
boku-user-Referenz fand auf der strikten P1-Klasse 0/7 Treffer (7/7 gefaltet,
7/7 RFC 2047, 7/7 `multipart/*`, 7/7 Body > 30 Zeilen; 5/7
`has_attachment=false`). Die Draft-Option `allow_eml_details` blieb in dieser
Runde Default `False`; seit der Owner-Freigabe 2026-11-25 ist P1 im Draft aktiv
(Default `True`). Erweitert wurde damals nur der Vertrag, nicht die
Aktivierung. `_details_from_eml` akzeptiert jetzt Unfolding, RFC 2047
(Subject/From/To/Cc/References), Adressnormalisierung auf die CLI-Darstellung,
genau einen eindeutigen Nicht-Anhang-`text/plain`-Teil in single-part/
`alternative`/`mixed`/`related`, den Charset des Teils und eine auf
`preview_lines` truncatete Vorschau; alles Mehrdeutige (Duplikate, kaputte
Encoded-Words, unbekannte Charsets, HTML-only, mehrere Textkandidaten,
Anhang-only, defekte Message-ID) bleibt `None` mit dem bestehenden Export+Read
ohne Re-Export. `has_attachment=false` bleibt strukturell unerreichbar; P2/P3/P5
unverändert. Die erweiterte Parität ist modelliert und noch nicht live-belegt.

**P1-Paritätsrunde (P1parity, 2026-11-25):** Die erweiterte Referenz maß
Zulassung 6/7, volle Feldparität 1/6, produktionswirksam 2/7 (0/2). Angeglichen
wurden die belegten Abweichungen: CLI-stdout-Preview (Terminator-Schlusszeile,
M09-gestützt; ohne/mehrfache Schlussumbrüche modelliert, nicht live-belegt),
Adressform ohne Anzeigenamen (ohne `<>`, Namen bleiben; Gruppe/Kommentar/leeres
Element/`casefold`-Duplikat, zitierter Local Part (`"a,b"@x.test`) und Komma im
Angle-Block (`Name <a@x,b@y>`) → `None`), `References` ohne Klammern mit Guard gegen
angrenzende/unbalancierte Klammern und Kommas (`In-Reply-To` unverändert) und
`Date` nur in der verankerten Referenzform `Thu, 01 Jan 2026 00:00:00 +0000` mit
konsistentem Wochentag (sonst `None`). Die geschlossene Einzelanhang-Klasse
(genau ein über `part_locator` auflösbarer Datei-Anhang, echte
`Content-Disposition: attachment`, expliziter nicht-`image/*`/
`application/octet-stream` `Content-Type`, `filename == original_filename`
ohne Pfadanteil, belegbares `downloads-dir`) erhält die CLI-Zeile nach den
Body-Zeilen und vor der Terminator-Zeile, vor der `preview_lines`-Kürzung.
Mehrfachanhang, Inline-Bilder, octet-stream und unbelegbare Konfiguration
bleiben `None`. `allow_eml_details` ist seit der Owner-Freigabe 2026-11-25 im
Draft Default `True` (P1 aktiv, produktionswirksam ein vermeidbarer Read je
Einzelanhang-Treffer); explizites `false` bleibt der Opt-out. Die Referenz nach
dieser Runde ist noch zu wiederholen, keine Live-Behauptung.

**P1-Referenz-Klammerregel (P1refs, 2026-11-25):** Bei genau einer ID in
`References` behält die CLI die spitzen Klammern (belegte 43-Zeichen-Form,
43 = 43); mehrere Whitespace-getrennte IDs bleiben ohne alle `<`/`>`, eine
einzelne ID ohne Klammern bleibt unverändert. `In-Reply-To` ist unberührt; die
Guards (Komma, angrenzende `><`, unbalancierte/nested Klammern, leere Eingabe,
nicht dekodierbare RFC-2047-Wörter) sind unverändert. Die fokussierte
Paritätssuite umfasst 166 Tests. Keine Live-Behauptung; seit der Owner-Freigabe
2026-11-25 ist P1 im Draft aktiv (Default `True`, ein vermeidbarer Read je
Einzelanhang-Treffer); die Live-A/B-Messung läuft separat in boku-user.

**P1-Aktivierung (2026-11-25): P1 aktiv (Draft-Default `True`).** Die
ausdrückliche Owner-Freigabe setzt den Draft-Default auf `True`; ein
Klassentreffer ersetzt den Preview-Read (1 `scan_inventory`, `scan_preview` 0,
ein vermeidbarer Read weniger). Ein explizites `allow_eml_details=false` bleibt
der vollständige Opt-out (Export + Read) und ist feldgleich zum bisherigen
Ergebnis. Unverändert: geschlossene Einzelanhang-Klasse, Ausschlüsse/
Fallbacks, `has_attachment=false` (1 Read, 0 Exporte), Helper-/API-Defaults
`False` und keine EML-Bytes in Manifest, `batch-inspected.json`, Progress,
Index, Journal, Evidence oder Logs. Die Live-A/B-Messung läuft separat in
boku-user; die hermetische Basis sind die 166 Paritätstests plus die neuen
Default-Tests, eine live beobachtete Einzel-ID-`References` liegt nicht vor.

L2: [Mail-Desk §44](../../skills/mail-desk/docs/system-map/README.md#44-issue-103--cli-batch-skip-über-envelope-thread-und-transportzähler).
Vertrag: [Batch-Runner](../../skills/mail-desk/references/batch-runner.md#cli-batch-skip-über-envelope-thread-und-transportzähler),
[Himalaya-Backend](../../skills/mail-desk/references/backends/himalaya.md#batch-known-envelope-skip-over-envelope-thread).
Tests: `skills/mail-desk/tests/test_batch_runner_cli_batch_skip.py`,
`skills/mail-desk/tests/test_batch_runner_skip_known_identity.py`,
`skills/mail-desk/tests/test_issue103_transport_item_isolation.py`
(Item-Isolation, F6-Negativa, Telemetrie/Block-Trigger, Progress-Liveness).

## 16. Issue #107: Sent-Ledger-Outcome, Legacy-Import und Crash-Idempotenz

**Ziel:** Die drei Bundle-Lücken aus Issue #88 schließen, ohne einen zweiten Index zu schaffen. Das
`sent-synthesis-ledger.jsonl` bleibt die einzige Konsum-/Dedupe-Wahrheit.

**Ledger-Schema (weiter Schema 1, additiv):** Jede Zeile kann `outcome` (`synthesized`/`no_evidence`),
`source` (`synthesis`/`legacy_import`), `reason_code` und `evid_id` tragen. Eine Altzeile ohne
`outcome`/`source` gilt als `synthesized`/`synthesis`; alte Schema-1-Ledger bleiben gültig. Ein alter Reader
lehnt die neuen Felder als `ledger_invalid` ab (fail-closed, keine stille Fehlinterpretation); deshalb muss
der installierte Bundle-Pin vor dem ersten erweiterten Write Issue #107 enthalten (**Versionsskew**).

- **`no_evidence`:** konsumiert das Item (Ledger-Präsenz) mit einem Begründungscode, aber **ohne**
  `vorgang_ref`, `anchored_to` oder `evid_id` und `role: primary`. Es entstehen kein Vorgang, kein EVID- und
  kein Thread-Anker; spätere Replies werden nicht an diese Zeile verankert. Kanonische Codes:
  `no_matching_vorgang`, `no_relevant_evidence`, `thread_unresolved`, `source_unavailable`,
  `headers_incomplete`, `conflicting_evidence`, `legacy_status_no_evidence`.
- **Konflikte:** Die Lesesicht bleibt first-line-wins; neue Appends, Import und Recovery prüfen **alle**
  Zeilen einer Message-ID (`all_by_message_id`) und stoppen bei abweichendem Outcome/Vorgang/EVID/Grund mit
  `ledger_conflict`. Identische Dubletten sind ein idempotenter Skip. First-line-wins verdeckt keinen neuen
  Konflikt.
- **Legacy-Import:** Einmalig und gestuft: striktes JSONL-Inventar → normalisierte Message-ID →
  Konfliktprüfung → lesender Dry-run mit `plan_id` aus Target-Fingerprint, normalisiertem Inventar und den
  aktuellen Ledger-/Handoff-Bytes → explizites `approval=plan_id` → Append mit `source: legacy_import`. Fehlende
  Triade (`vorgang_ref` + `EVID-ID` bei Synthese), `no_evidence` mit EVID, Ledger-/Inventarkonflikte,
  eine von zwei Message-IDs gemeinsam genutzte EVID-ID (`evid_shared_conflict`) oder ein veralteter Token
  blockieren vor jedem Write. Ein Teilimport wird über einen frischen Dry-run idempotent fortgesetzt; nach
  vollständigem Import ist Apply ein sicherer No-op. Keine Report-Sonderdatei.
- **Crash-Idempotenz:** Vor erneutem Promoten prüft `core.sent_ledger.recover_promotion` gegen das **exakte**
  Tripel `message_id` + `vorgang_ref` + `EVID-ID`. Genau ein Evidence-Treffer und höchstens eine passende
  Ledger-Zeile ⇒ höchstens eine fehlende Zeile nachtragen (`already_consumed` sonst No-op); kein Treffer,
  Teil-/Mehrdeutigkeit, doppelte/widersprüchliche Ledger-Zeilen, eine fremd gebundene EVID-ID,
  konkurrierende Evidence mit derselben EVID-ID aber fehlender `message_id` oder ein aufgelöster
  Thread-Anker mit anderem nichtleerem Vorgang (`promotion_anchor_conflict`, `promotion_recovery_incomplete`)
  stoppen. Die globale EVID-Prüfung läuft vor dem No-op. At-least-once bleibt; exactly-once bleibt außerhalb
  des Bundles.
- **Schutz:** Mutierende Import-/Recovery-Pfade verlangen eine invocation-eigene, verifizierte
  `workspace-lock`-Lease und binden das aufgelöste Ziel an exakt `<workspace>/data/mail-desk`; fremder
  Workspace, Traversal oder Symlink/Junction/Reparse stoppen mit `workspace_binding_invalid` vor jedem Write.
  Statische Ledger-/Handoff-/Sidecar-Aliase bleiben fail-closed; ein abgerissener `.torn`-Rest wird vor dem
  Append ins Sidecar verschoben und nie zerstört. Kein Mailbox-, Netzwerk- oder Consumer-Dokumentzugriff;
  keine realen Daten in den Tests.

L2: [Mail-Desk §45](../../skills/mail-desk/docs/system-map/README.md#45-issue-107--ledger-outcome-legacy-import-und-crash-idempotenz).
Vertrag: [Sent-Ledger-Migration](../../skills/mail-desk/references/sent-ledger-migration.md),
[Log-Schema](../../skills/mail-desk/references/log-schema.md#sent-synthesis-ledgerjsonl-konsum--und-dedupe-ledger),
[CLI](../../skills/mail-desk/references/cli-operations.md#sent-ledger-legacy-import-und-promotion-recovery-issue-107).
Tests: `skills/mail-desk/tests/test_sent_ledger_outcomes.py`,
`skills/mail-desk/tests/test_sent_ledger_legacy_import.py`,
`skills/mail-desk/tests/test_sent_ledger_recovery.py`,
`skills/mail-desk/tests/test_sent_ledger_cli.py`.

## 17. Issue #88 — Pending-/Ledger-Konsum-Adapter

**Ziel:** Den fehlenden, geprüften Bundle-Einstieg für den Pending-/Ledger-Konsum bereitstellen,
damit der #88-Consumer nicht auf einen Ad-hoc- oder Inline-Ersatz angewiesen ist. Keine zweite CLI:
`skills/mail-desk/scripts/mail_desk_sent_ledger.py` wird um `pending`, `record`,
`consume`, `crash-check` sowie die read-only Inventar-Subcommands `inventory-legacy` und
`inventory-promotion` (F21) erweitert; die Logik liegt in `core/sent_ledger.py`.

- **`pending` (read-only, keine Lease):** stabile JSON-Envelope
  (`kind: mail-desk.sent-ledger.pending-view`, `view_version: 1`) mit `handoff_state`
  (`none`/`pending`, nie `written`), `handoff_present`/`handoff_item_count` (fehlende vs. leere
  Datei), `pending_count`, `consumed_ignored`, `consumed_outcomes`/`consumed_sources` (auch
  `no_evidence`/`legacy_import`), `counts` und `ledger` (Zeilen, Dubletten, Outcome-/Source-
  Histogramm, `torn_tail`, Hash). `handoff_item_count > 0` bei `pending_count == 0` sind
  ausschließlich konsumierte Reste und blockieren den Sync nicht; eine fehlende Datei bleibt kein
  Leerbeweis. `items[]` enthält nur gekürzte SHA-256-Refs (`item_ref`,
  `thread_ref`, `waits_for`; **keine** Anonymisierung, keine Unumkehrbarkeits-Zusage),
  `headers_complete`, `truncated_fields` (Feldnamen), `anchored` und
  `anchor`; keine Betreffzeile, Adresse, Datum, Envelope-ID oder rohe Message-ID. `--account`
  prüft jedes offene Item gegen die Workspace-Bindung; ein Abweicher stoppt die ganze Runde
  (`mailbox_mismatch`, gehashte `mismatch_refs`). Der Körperleseweg ist ein ausdrücklich offener
  Gate (kein freigegebener `read`-Aufruf, keine Envelope-/Message-ID in der Sicht).
- **`record` (mutierend):** genau eine Konsumzeile; Append = Konsum, normalisierte Message-ID =
  Idempotenz. Lease **und** kanonische `<workspace>/data/mail-desk`-Bindung werden vor dem ersten
  Append verifiziert (`record_outcome` selbst hat keinen Guard). `synthesized` braucht eine exakte
  `vorgang_ref`, verbietet `reason_code`, erlaubt optional `evid_id` und prüft fremde EVID-Bindungen
  (`evid_shared_conflict`) sowie die frische Ankerreferenz gegen **alle** Ledger-Zeilen
  (`anchor_conflict`, `anchor_ambiguous`, `reference_anchor_unresolved`,
  `handoff_metadata_incomplete`). Der Anker-Gate läuft nur für `synthesized`; `no_evidence` verlangt
  einen schema-gültigen Begründungscode und verbietet jeden Anker, hat aber keinen Anker-Gate.
  Offene Vorfahren blockieren (`ancestor_pending`); passende dauerhafte
  Identität ist ein No-op (`already_consumed`), eine abweichende `ledger_conflict`. Das Handoff
  bleibt byte-gleich. `norm_message_id` erscheint nur bei expliziter `--message-id`-Auswahl;
  `--account` ist optional (ohne ihn kein Account-Gate, Consumer-Pflicht).
- **`consume` (Batch-Konsum):** liest ein consumer-eigenes Evaluationsdokument
  (`kind: mail-desk.sent-evaluation`, `items[]`) und appendet nur bereits ausgewertete Items
  (`synthesized` mit exakter `vorgang_ref`/optionaler `evid_id`, `no_evidence` mit
  schema-gültigem `reason_code`); `not_evaluated` und Items ohne Eintrag bleiben offen und werden
  nur als gehashte `item_ref` gemeldet. Selektoren `item_ref` oder `message_id`. Das Dokument wird
  vor dem ersten Write vollständig validiert; doppelte Ziele (`evaluation_duplicate`),
  widersprüchliche dauerhafte Identität (`ledger_conflict`) und mehrfach gebundene EVID-IDs
  (`evid_shared_conflict`) stoppen vor jedem Append. Jeder Append nutzt dieselben Gates wie
  `record` (Lease/Bindung, frischer Anker, offene Vorfahren, Account). Offene Vorfahren werden
  `deferred`/`ancestor_pending` und nach dem Vorfahren erneut versucht; ein fachlicher Item-Konflikt
  endet als `consume_blocked` (Exit 2, frühere Appends bleiben dauerhaft, Rerun idempotent).
  `--dry-run` nimmt keine Lease, schreibt nichts und meldet
  `would_consume`/`projected_pending_after`. Envelope mit
  `pending_before`/`pending_after`, `consumed`/`appended`, `already_consumed`, `not_evaluated`,
  `deferred`, `blocked`, `unmatched_evaluations` und `handoff_unchanged`; keine rohen Message-IDs.
- **`crash-check` (read-only, keine Lease):** exakte Triade aus normalisierter `message_id` und
  byte-/case-exakten Token (keine Substrings). `unique`/`absent` = Exit 0; `conflict` = Fehler-
  Envelope mit Exit 2 (doppelte/widersprüchliche Ledger-Zeilen, fremde EVID auch ohne Ziel-Datensatz,
  Thread-Anker-Konflikte, offener Vorfahre). Mit Handoff-/Evidence-Metadaten werden alle Anker geprüft
  (`promotion_anchor_conflict`, `promotion_anchor_ambiguous`, `promotion_anchor_unresolved`,
  `handoff_metadata_incomplete`, `promotion_metadata_conflict`,
  `promotion_metadata_invalid`); strikt typgeprüfte Evidence-Thread-Metadaten
  (`references` nur Liste nichtleerer Strings, `in_reply_to`/`thread_key` nur Strings) verhindern eine
  `norm_id`-Coercion. Ein offenes Item mit offenem Vorfahren ist `ancestor_pending`, `safe_to_append`
  ist dann **nie** `true`. Mit `--evidence-file` zusätzlich
  `evidence_state`; `safe_to_append` nur bei eindeutiger Evidence, fehlender Ledger-Zeile und
  konsistentem Anker ohne offenen Vorfahren. Der Aufruf schreibt nie und ersetzt `recover-promotion`
  nicht; beide nutzen dieselbe konservative Anker- und Vorfahrenprüfung.
- **`inventory-legacy` (read-only, keine Lease):** validiert das strikte JSONL-Inventar über
  `read_legacy_inventory` (exakt `INVENTORY_FIELDS`; Pflicht `schema_version`, `message_id`,
  `status ∈ {synthesized, no_evidence}`, `recorded_at`; optional `vorgang_ref`, `evid_id`,
  `reason_code`, `thread_key`) und liefert einen festen Report
  (`kind: mail-desk.sent-ledger.legacy-inventory-report`, `view_version: 1`) mit `record_count`,
  `status_counts`, `conflicts` (problematische Datensätze, doppelte Message-IDs, geteilte
  EVID-IDs), dem deklarierten `schema` und je Datensatz nur `item_ref`/`thread_ref` als gekürzte
  SHA-256-Referenzen plus `status`/`problem`. Keine rohe Message-ID, kein Vorgang, keine EVID-ID,
  kein Grund- oder Thread-Wert im Report; das Ziel wird an `<workspace>/data/mail-desk` gebunden,
  nichts wird gelesen außer dem übergebenen Inventar und nichts geschrieben.
- **`inventory-promotion` (read-only, keine Lease):** validiert die übergebene
  Promotion-Evidence (JSON-Array oder `{"promotions": [...]}`) gegen das deklarierte Schema
  `message_id`/`vorgang_ref`/`evid_id` plus optionale Thread-Metadaten (`in_reply_to`,
  `references`, `thread_key`) und liefert einen festen Report
  (`kind: mail-desk.sent-ledger.promotion-evidence-inventory`, `view_version: 1`) mit
  `entry_count`, `conflict_free`, `classification_counts`
  (`unique`/`duplicate_message_id`/`shared_evid`), `issue_counts` je Issue-Typ, `conflicts`,
  `thread_metadata`, dem `schema` und je Eintrag nur gekürzten SHA-256-Referenzen
  (`item_ref`, `vorgang_ref`, `evid_ref`, `thread_ref`). `conflict_free` ist `false` bei
  doppelten Message-IDs oder geteilten EVID-IDs; `next` verlangt dann zuerst deren Auflösung
  (`classification`: `duplicate_message_id` vor `shared_evid`). Ein Schemaverstoß ist
  fail-closed `promotion_inventory_invalid` (Exit 2); Duplikate und geteilte EVID-IDs werden als
  Zähler gemeldet, weil sie eine spätere Recovery mehrdeutig machen. Der Report enthält keine
  Roh-IDs und keine Thread-Werte.
- **Abgrenzung:** Der Adapter liest keine Mailbox, keine Consumer-Mailinhalte und kein Netzwerk;
  das Evaluationsdokument von `consume` ist Eingabe (kein Ledger-Report). Er
  ersetzt weder die fachliche Promotion noch den Legacy-Import. Offene Consumer-Entscheidungen
  (u. a. strengere No-Evidence-Politik, referenzloser Anker) bleiben offen; das Bundle erzwingt nur
  den Schema- und Sicherheitsvertrag.

L2: [Mail-Desk §46](../../skills/mail-desk/docs/system-map/README.md#46-issue-88--pending-ledger-konsum-adapter).
Vertrag: [Sent-Ledger-Migration](../../skills/mail-desk/references/sent-ledger-migration.md#6-konsum-adapter-für-den-consumer-issue-88),
[Log-Schema](../../skills/mail-desk/references/log-schema.md#konsum-adapter-pending-sicht-append-batch-konsum-crash-check-issue-88),
[CLI](../../skills/mail-desk/references/cli-operations.md#konsum-adapter-pendingrecordconsumecrash-check-issue-88).
Tests: `skills/mail-desk/tests/test_sent_ledger_adapter.py`,
`skills/mail-desk/tests/sent_ledger_adapter_fixtures.py`,
`skills/mail-desk/tests/test_sent_ledger_consumer_harness.py`,
`skills/mail-desk/tests/sent_ledger_consumer_harness.py`,
`skills/mail-desk/tests/test_sent_ledger_inventory_tools.py`.

### Issue #160 — Himalaya-v3 `verify_in_target_folder` `messageId`-first Matching & Diagnose

- **Fail-Closed & v3-Matching:** `verify_in_target_folder` (`skills/mail-desk/scripts/core/himalaya.py`) liefert bei leerer normalisierter Ziel-Message-ID `None` und prüft unter dem v3-Profil das via `decode_v3_envelope_output` gelesene Listing primär nach normalisierter `message_id` (mit Befüllung von `envelopes_seen` und `candidate_count` in `diagnostics`).
- **Duplikate & Subject-Abweichungen:** Bei mehreren Treffern derselben `message_id` gewinnt ein exakter case-insensitiver Subject-Treffer; weicht der Listing-Betreff durch Emoji, Spacing oder Kürzung ab, gewinnt der erste (neueste-zuerst) `message_id`-Treffer (wirkt einheitlich für `execute` und `reconcile`).
- **Verweise:** [Mail-Desk L2](../../skills/mail-desk/docs/system-map/README.md), [Himalaya-Backend](../../skills/mail-desk/references/backends/himalaya.md), Tests: `skills/mail-desk/tests/test_issue160_v3_verify_msgid.py`.

### Issue #111 — Source Message-ID Guard, Reconcile `source_present` & Stale `runner-progress.json`

- **Source-Guard (`modes/execute.py`):** Vor `copy_started` bei `copy_as_move` (`target != source`, Standard-Copy und nativer v3-Move) verifiziert `_verify_source_message_id_before_mutation` den Quell-`Message-Id`-Header; Mismatch bricht fail-closed (`needs_mailbox_review`) vor jeder Mailbox-Mutation ab.
- **Reconcile (`modes/reconcile.py`):** Cross-folder `copy_as_move` mit `check_folders=True` und `folder_verified=True` protokolliert `source_present: bool | None` und liefert bei `source_present=True` den Zustand `recovery_state="needs_source_cleanup"` (ohne Journal-Abschluss auf `"complete"`).
- **Progress-Settlement (`core/progress.py`):** Legacy-`running`-Einträge ohne gültige `pid` bleiben bei reinen Leseaufrufen unverändert und werden erst beim Start eines neuen `BatchProgressTracker` mit abweichender `run_id` auf `"aborted"` gesetzt (tote `pid`s werden weiterhin jederzeit bereinigt).
- **Verweise:** [Mail-Desk L2](../../skills/mail-desk/docs/system-map/README.md#issue-111--source-message-id-guard-reconcile-source_present--stale-runner-progressjson), [CLI-Operations](../../skills/mail-desk/references/cli-operations.md), Tests: `skills/mail-desk/tests/test_issue111_source_guard_reconcile.py`.

### Issue #100 - Draft-Pfad: MIME-Compiler, Reply/Forward, Threading-Guard, Idempotenz, Dry-Run & Liste

- **Gemeinsamer Compiler:** `skills/mail-desk/scripts/core/mime.py::build_message` kompiliert `save_draft`/`save_reply_draft`/`save_forward_draft`: `Message-ID`/`In-Reply-To`/`References` als exakte ASCII-Literale ohne RFC 2047, deduplizierte References mit Quell-ID-Anhang, RFC-2047-Kodierung für Nicht-ASCII-Betreff/Anzeigenamen; der Legacy-Modus erhält das byte-identische `build_draft_message`-Verhalten.
- **Reply/Forward & Guard:** `save_reply_draft` leitet To/Cc/Betreff (`Re:`/`AW:` bleibt) und die Threading-Kette aus `<folder>/<id>` ab; `save_forward_draft` nutzt `Weitergeleitete Nachricht` ohne Threading-Header. `save-draft` unterstützt `--cc`/`--bcc`/`--in-reply-to`/`--references`, `From` aus der gebundenen Account-Config sowie `--allow-unthreaded`; ein `Re:`/`AW:`-Betreff ohne Threading-Header endet fail-closed mit `draft_unthreaded_reply_refused` (`unthreaded_override` nur bei explizitem Override). `--idempotency-key` reuse verified drafts ohne zweiten APPEND und fail-closed bei `draft_idempotency_conflict`/`draft_idempotency_state_ambiguous`.
- **Read-only & Lookup:** `validate-raw-draft --eml` ist ein reiner Dry-run (null Mailbox-/Journal-Writes), `list-drafts` liefert Betreff/To/Datum plus Anhang-Inventar (Dateiname, MIME, SHA-256) ohne Mutation. `find_envelopes_by_message_id` beendet bei unvollständiger v1-Listung sofort ohne Header-Reads und nutzt unter v3 die strukturierte Suche `envelope search mid:<normalized>` (fail-closed) auch in `verify_in_target_folder`; der Read-Pfad bewahrt `raw_message_id` exakt neben normalisierter `message_id`.
- **Verweise:** [Mail-Desk L2](../../skills/mail-desk/docs/system-map/README.md), [CLI-Operations](../../skills/mail-desk/references/cli-operations.md), [Drafts & Attachments](../../skills/mail-desk/references/drafts-and-attachments.md), Tests: `skills/mail-desk/tests/test_issue100_draft_path.py`.


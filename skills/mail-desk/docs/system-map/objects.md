# Mail-Desk — Subsystem System Map: Nomen (Objects)

> **Typ**: ICM Form 6 (`system-map`), Dimension: Nomen  
> **Subsystem**: [`skills/mail-desk`](../../SKILL.md)
> **Ziel**: Vollständige Dokumentation aller Datenstrukturen, Indizes, Schemas und DTOs des Mail-Desks mit exakten Felddefinitionen und Quellcode-Zitaten.  
> **Gültig für**: `skills/mail-desk/` und `data/mail-desk/` im Ziel-Workspace

---

## 1. Versionierter Quarantäneindex (`attachment-quarantine-index.json`)

**Separater Event-Dossier-DTO (Issue #8):** `core/event_dossier.py` besitzt
`schema_version: 1` mit den Stages `plan/review/apply/handoff/report` und
stufenspezifischen Feld-Allowlisten. Expliziter `scope`: Account, Ordner,
Begriffe, Scan-/Inspect-Limits. Source-Snapshots bewahren normalisierte Message-ID,
Content-Hash, sämtliche Search-/Read-Locations, Thread-Parents und Kalenderdaten;
Attachment-Hash-Dedupe bewahrt alle MIME-Provenienzen. `review_binding` hält
`inner_sha256`, `outer_sha256`, `approval_order`; operative Requests bleiben
unverändert. `work_order` enthält Event, Sources, Attachments, begrenzte
Completeness und `source_snapshot_sha256`. `output_receipt` bindet den exakten
Work-Order, dessen Source-Snapshot und jede Output-Datei samt Byte-Hash.
Keine dieser Strukturen ist ein Quarantäne-Index oder eine neue Autorität;
vollständiger Vertrag: `references/event-dossier.md`. Issue #14 ergänzt den
realen Writer und Topic-Report-DTO: `owner_kind: "topic"`, `owner_id`,
`subtopic_id`, Event-ID/Titel/ISO-Daten. Topic-Referenz bleibt subtopicgebunden,
Topic-Evidence liegt ohne Subtopic-Segment unter `topics/<topic>/events/<event>`.
Report verlangt weiterhin den vollständigen Rich-Snapshot, nicht das Basisprofil
des Writers. Handoff bleibt ausschließlich projektgebunden.

Der Quarantäneindex ist die zentrale Buchführung über alle isolierten Dateianhänge.

* **Dateipfad:** `data/mail-desk/attachment-quarantine-index.json`
* **Implementierungsdatei:** [`scripts/core/quarantine/quarantine_index.py`](../../scripts/core/quarantine/quarantine_index.py)
* **CLI-Fassade:** [`scripts/mail_desk_attachment_quarantine_index.py`](../../scripts/mail_desk_attachment_quarantine_index.py)
* **Aktuelle Schema-Version:** `1`

### 1.1 Root-Struktur
Das Wurzelelement erlaubt ausschließlich drei Felder (`ALLOWED_ROOT_FIELDS`):
```json
{
  "schema_version": 1,
  "updated_at": "2026-09-17T10:00:00Z",
  "items": {
    "<attachment_id>": { "..." : "..." }
  }
}
```

### 1.2 Die kanonischen Eintragsfelder
Schema 1 normalisiert 17 kanonische Basisfelder; `contract_hash` bleibt optional. Zusätzlich können 6 Coverage-Felder nur als konsistenter Gesamtblock vorhanden sein. `CANONICAL_ENTRY_FIELDS` bindet diese insgesamt 23 Felder bei der Idempotenzprüfung:

#### 1.2.1 Basisfelder (Schema 1)
| Feldname | Typ / Regex | Beschreibung |
| :--- | :--- | :--- |
| `attachment_id` | `^[0-9a-fA-F]{64}$` | Deterministischer 64-Hex SHA-256 Hash (siehe unten). |
| `message_id` | String | Normalisierte Message-ID (RFC 822). |
| `account` | String | Mailbox-Account-Bezeichnung. |
| `folder` | String | Ursprünglicher Mailbox-Ordner (z. B. `INBOX`). |
| `part_locator` | `^\d+(?:\.\d+)*$` | MIME-Part Locator (z. B. `1`, `2.1`). |
| `clean_filename` | String | Bereinigter Dateiname ohne Sonderzeichen/Steuerzeichen. |
| `mime_type` | `^[a-zA-Z0-9!#$&^_.+-]+/[a-zA-Z0-9!#$&^_.+-]+$` | Normalisierter MIME-Typ. |
| `sha256` | `^[0-9a-fA-F]{64}$` | Physischer SHA-256 Hash der Binärdatei auf Disk. |
| `size_bytes` | Integer (`> 0`) | Exakte Dateigröße in Bytes (strikt positiv). |
| `run_id` | String | Eindeutige Kennung des Extraktionslaufs. |
| `quarantine_path` | String | Workspace-relativer Pfad: `data/mail-desk/attachments/<run_id>/<file>`. |
| `analysis_status` | Enum | Fest auf `"completed"` (`ALLOWED_ANALYSIS_STATUSES`). Bezeichnet rein den technischen Durchlauf! |
| `analyzed_at` | RFC 3339 String | Zeitstempel der Extraktion und Analyse. |
| `contract_version` | String | Version des Extraktionsvertrags (z. B. `"1.0"`). |
| `contract_hash` | String / Hex | Hash des bindenden Prüfvertrags (optionaler 64-Hex-SHA-256). |
| `lifecycle_state` | Enum | Fest auf `"quarantined"` (`ALLOWED_LIFECYCLE_STATES`). |
| `disposition_ref` | String / `null` | Max. 128 Zeichen (`DISPOSITION_REF_REGEX`) oder `null`. |

#### 1.2.2 Additive Coverage-Felder (Schema 1 optional, nur als vollständiger konsistenter Block)
| Feldname | Typ / Wertebereich | Beschreibung |
| :--- | :--- | :--- |
| `analysis_completeness` | Enum: `full`, `truncated`, `partial`, `unavailable` | Fachliche Abdeckung der Anhangsanalyse (in-memory `unknown` bei unannotierten Altdaten). |
| `truncation_reason` | String / `null` (`ALLOWED_TRUNCATION_REASONS`) | Grund bei Kürzung (z. B. `max_chars_exceeded`, `ocr_page_limit_exceeded`, `timeout_exceeded`). |
| `truncation_stage` | Enum: `none`, `extraction`, `handoff_per_attachment`, `handoff_cumulative_mail` | Verarbeitungsstufe, auf der die Kürzung eintrat. |
| `handoff_character_count` | Integer (`>= 0`) | Tatsächlich im Handoff bereitgestellte Textlänge. |
| `analysis_character_budget` | Integer (`>= 0`) | Wirksames Zeichenbudget für diesen Anhang. |
| `source_character_count` | Integer (`>= 0`) / `null` | Vor der Kürzung ermittelte Gesamtzeichenzahl (oder `null`, wenn vor Zählung geboundet). |

### 1.3 Schema-1-Integrität & In-Memory-Darstellung
* **Single-Schema-Design:** Der Quarantäneindex verbleibt strikt auf `SCHEMA_VERSION = 1`. Es gibt kein Schema 2 und keine Migrationsbefehle.
* **In-Memory-Legacy-Darstellung:** Beim Lesen von Schema-1-Einträgen ohne Coverage-Felder liefert `lookup_quarantine_entry()` in-memory standardmäßig `analysis_completeness: "unknown"`. Die Datei auf Disk bleibt vollständig unberührt und byte-identisch.
* **Fail-Closed-Invariante:** Ein Status `analysis_completeness: "full"` darf niemals mit einem gesetzten `truncation_reason` oder `truncation_stage != "none"` kombiniert werden (`AttachmentIndexSchemaError`).

### 1.4 Ableitung der deterministischen `attachment_id`
Definiert in [`scripts/core/quarantine/quarantine_index.py`](../../scripts/core/quarantine/quarantine_index.py):
```python
canonical_dict = {
    "inventory_sha256": norm_sha,
    "message_id": norm_mid,
    "part_locator": norm_loc,
}
canonical_json = json.dumps(canonical_dict, sort_keys=True, separators=(",", ":"))
attachment_id = hashlib.sha256(canonical_json.encode("utf-8")).hexdigest()
```

### 1.4 Verbotene Inhaltsfelder (`FORBIDDEN_ENTRY_FIELDS`)
Die Anwesenheit folgender Felder (auch verschachtelt) führt über `_find_forbidden_content_keys()` zum sofortigen `ForbiddenContentError`:
`text`, `extracted_text`, `content`, `body`, `prompt`, `llm_prompt`, `response`, `model_response`, `credentials`, `password`, `token`, `tokens`, `api_key`, `envelope_id`, `himalaya_id`.

---

## 2. Versioniertes Append-Only Dispositionslog (`attachment-disposition-log.jsonl`)

Das Dispositionslog ist der unveränderliche, append-only Prüfpfad aller getroffenen Dispositionen (`retain`, `discard`, `promote`).

* **Dateipfad:** `data/mail-desk/attachment-disposition-log.jsonl` (JSON-Lines)
* **Implementierungsdatei:** [`scripts/core/attachment_disposition_log.py`](../../scripts/core/attachment_disposition_log.py)
* **CLI-Fassade:** [`scripts/mail_desk_attachment_disposition.py`](../../scripts/mail_desk_attachment_disposition.py)
* **Aktuelle Schema-Version:** `1`

### 2.1 Eintragsfelder Schema 1
Jede Zeile im JSONL-Format repräsentiert eine Disposition und erzwingt:

| Feldname | Typ / Format | Pflicht | Beschreibung |
| :--- | :--- | :--- | :--- |
| `schema_version` | Integer (`1`) | Ja | Schema-Version des Eintrags. |
| `decision_id` | `^[0-9a-fA-F]{64}$` | Ja | Deterministischer SHA-256 Hash aus `attachment_id`, `index_entry_sha256`, `decision`, `human_receipt_hash`, `timestamp`. |
| `attachment_id` | `^[0-9a-fA-F]{64}$` | Ja | Referenzierte Attachment-ID aus dem Quarantäneindex. |
| `index_entry_sha256` | `^[0-9a-fA-F]{64}$` | Ja | Kanonischer Hash des Quarantäneindex-Eintrags zum Entscheidungszeitpunkt (`canonical_index_entry_sha256`). |
| `decision` | Enum | Ja | `"retain"`, `"discard"`, `"promote"` (`ALLOWED_DECISIONS`). |
| `timestamp` | RFC 3339 String | Ja | Zeitpunkt der Entscheidungserfassung. |
| `human_receipt_hash` | `^[0-9a-fA-F]{64}$` | Ja | SHA-256 Nachweis der menschlichen Freigabe / des Receipts. |
| `rationale` | String (max 500 Zeichen) | Nein | Optionale fachliche Begründung (ohne verbotene Inhalte). |
| `review_after` | RFC 3339 String | Nein | Nur bei `retain`: Wiedervorlagezeitpunkt. |
| `candidate_review_hash` | `^[0-9a-fA-F]{64}$` | Nein | Bei `promote`: Bindung an den FR-08/FR-09 Filing-Candidate. |
| `promotion_id` | String (max 128 Zeichen)| Nein | Nach FR-09-Vollzug: Eindeutige Kennung der Ablage. |
| `promotion_status` | String (max 64 Zeichen) | Nein | Nach FR-09-Vollzug: Status der Cloud-Promotion. |

---

## 3. Versioniertes Discard-Recovery-Journal (`attachment-discard-journal.json`)

Das Discard-Recovery-Journal sichert den zweiphasigen Bereinigungsprozess (`apply_discard`) transaktions- und wiederanlaufsicher ab.

* **Dateipfad:** `data/mail-desk/attachment-discard-journal.json`
* **Implementierungsdatei:** [`scripts/core/attachment_disposition_log.py`](../../scripts/core/attachment_disposition_log.py)
* **Aktuelle Schema-Version:** `1`

### 3.1 Root-Struktur
Das Wurzelelement erzwingt ausschließlich drei Root-Schlüssel (`ALLOWED_JOURNAL_ROOT_KEYS`):
```json
{
  "schema_version": 1,
  "updated_at": "2026-09-17T09:00:00Z",
  "entries": {
    "<journal_entry_id>": { "..." : "..." }
  }
}
```

### 3.2 Deterministische `journal_entry_id`
Der Dictionary-Key und das Feld `journal_entry_id` werden deterministisch berechnet:
```python
journal_entry_id = hashlib.sha256(
    f"{norm_att_id}:{norm_dec_id}:{norm_rcpt_hash}:{norm_prev_hash}".encode("utf-8")
).hexdigest()
```

### 3.3 Eintragsfelder (`DISCARD_JOURNAL_ENTRY_ALLOWED_KEYS`)
Jeder Eintrag unter `entries` erzwingt exakt folgende 17 Felder:

| Feldname | Typ / Format | Beschreibung |
| :--- | :--- | :--- |
| `journal_entry_id` | `^[0-9a-fA-F]{64}$` | Deterministischer SHA-256 Bindungshash. |
| `attachment_id` | `^[0-9a-fA-F]{64}$` | Referenzierte Quarantäne-Attachment-ID. |
| `decision_id` | `^[0-9a-fA-F]{64}$` | Gebundene Dispositionsentscheidung. |
| `apply_receipt_hash` | `^[0-9a-fA-F]{64}$` | SHA-256 Hash des autorisierenden Apply-Receipts. |
| `apply_request_hash` | `^[0-9a-fA-F]{64}$` | Re-berechneter Hash des kanonischen Apply-Requests über alle Scope-Felder. |
| `previous_index_entry_sha256` | `^[0-9a-fA-F]{64}$` | Kanonischer Hash des Quarantäneindex-Eintrags vor Löschung. |
| `quarantine_path` | String | Workspace-relativer Quarantänepfad unter `data/mail-desk/attachments/<run_id>/`. |
| `sha256` | `^[0-9a-fA-F]{64}$` | Physischer SHA-256 Hash der gelöschten Datei. |
| `size_bytes` | Integer (`> 0`) | Physische Dateigröße (strikt positiv). |
| `run_id` | String | Eindeutige Kennung des Quarantänelaufs. |
| `state` | Enum | Aktueller Zustand (`prepared`, `file_deleted`, `inventory_updated`, `index_updated`, `completed`). |
| `last_successful_state` | Enum | Letzter nachweislich erfolgreicher Schritt (bleibt auch bei Fehlern stabil für Recovery). |
| `status` | Enum | `"in_progress"`, `"completed"`, `"failed"`. |
| `created_at` | RFC 3339 String | Erstellungszeitpunkt des Eintrags. |
| `updated_at` | RFC 3339 String | Letzter Aktualisierungszeitpunkt. |
| `history` | Array von Dicts | Lückenlose, monotone History aller Zustandsübergänge und Fehler. |
| `failure_stage` | String / `null` | Bei `status == "failed"`: Name der fehlgeschlagenen Phase (z. B. `"inventory_update"`). |
| `error` | Dict / `null` | Bei `status == "failed"`: Strukturiertes Fehler-Dictionary (ohne verbotene Inhalte). |

### 3.4 History-Integrität & Konsistenzregeln
* **Erlaubte History-Felder:** Ausschließlich `state`, `status`, `timestamp`, `transition`, `stage`, `error` (`DISCARD_JOURNAL_HISTORY_ALLOWED_KEYS`).
* **Startzustand:** Der erste Eintrag muss zwingend `state == "prepared"` (`rank == 1`) sein; verkürzte Historien werden fail-closed abgewiesen.
* **Monotone Schrittfolge:** Jeder erfolgreiche Folgeschritt muss exakt `rank == last_rank + 1` entsprechen (kein Überspringen von Zwischenstufen, keine Rückwärtssprünge).
* **Kopplung von Status und History:**
  * `status == "completed"`: Verlangt `state == "completed"`, `last_successful_state == "completed"`, `failure_stage == null`, `error == null` und `history[-1]` muss ein Erfolgs-Eintrag sein.
  * `status == "in_progress"`: Verlangt Zwischenzustand (`state == last_successful_state != "completed"`), keine Fehlerfelder und `history[-1]` darf kein unbehandelter Failure-Eintrag sein.
  * `status == "failed"`: Verlangt nicht-leere `failure_stage`, strukturiertes `error`-Dict, verbietet `state == "completed"`, und `history[-1]` muss zwingend ein Failure-Eintrag sein, dessen `stage` und kanonischer Fehler exakt mit den Top-Level-Feldern übereinstimmen.

---

## 4. Quarantäne-Inventar (`.quarantine-inventory.json`)

* **Speicherort:** `data/mail-desk/attachments/<run_id>/.quarantine-inventory.json`
* **Implementierungsdatei:** [`scripts/core/quarantine/attachment_fetch.py`](../../scripts/core/quarantine/attachment_fetch.py) und [`attachment_disposition_log.py`](../../scripts/core/attachment_disposition_log.py)
* **Zweck:** Dient als physischer Bindungsnachweis zwischen extrahierter Datei auf Disk und Index. Bevor ein Eintrag in den Quarantäneindex geschrieben wird, prüft `verify_quarantine_attachment_artifact()` physisch, ob:
  1. Die Datei auf Disk existiert.
  2. Sie weder Symlink noch Windows-Reparse-Point ist (`os.lstat().st_file_attributes & 0x400`).
  3. Ihr physischer SHA-256 Hash exakt mit dem Inventar übereinstimmt.
* **Atomare Mutation bei Löschung:** Während `apply_discard` wird das Inventar unter exklusiver Verzeichnis-Sperre (`_QuarantineInventoryLock`) über ein Sibling-Tempfile atomar aktualisiert (`update_quarantine_inventory_atomic`). Schlägt die Inventar-Mutation fehl, bleibt der Quarantäne-Index unberührt für die spätere Recovery.
* **Produktions-Preflight gegen getrackte Quarantäne (FR-15/MD-E1-T02):** Vor dem ersten Quarantäne-Write (`op_attachment_fetch`) und vor dem ersten mutierenden OCR-Derivat-Write (`extract_attachment_content`/`_extract_content_internal`) prüft [`scripts/core/quarantine_preflight.py`](../../scripts/core/quarantine_preflight.py) den Git-Index des vertrauenswürdigen `workspace_root`: jede getrackte Datei unter `data/mail-desk/attachments/` sowie jede getrackte `**/.quarantine-inventory.json`/`**/.quarantine-inventory.lock` ist ein begrenzter fail-closed Stop (`TrackedQuarantineError`). Die Git-Abfrage (`git ls-files`, ohne Shell, mit Timeout) ist strikt read-only; Non-Zero-Exit, Timeout oder unlesbarer Output stoppen fail-closed (`QuarantinePreflightError`). `.gitignore` wird dabei nie autonom verändert. Die Detection-Semantik ist mit dem MD-Q1-Helper (`find_tracked_quarantine_files`/`assert_no_tracked_quarantine_files`) single-sourced.
* **Raw-MIME-Namen-Provenienz (Issue #9):** `inspect_mime_tree` trägt bei
  echtem MIME-Filename das unveränderte Original als `original_filename` im
  Inventarkandidaten (Binding via `bind_attachment_candidate` und
  `canonicalize_and_bind_attachments` erhält es unverändert); `filename`
  bleibt die bereinigte Storage-Derivation. `op_attachment_fetch` validiert
  `original_filename` vor jedem I/O fail-closed neu, bindet es per
  Sanitization-Konsistenz an den Storage-Namen (`FilenameDriftError`) und
  meldet es in allen drei Ergebnis-Envelopes (`fetched` /
  `already_fetched` ×2). Der angelegte Quarantänepfad bleibt exakt
  `data/mail-desk/attachments/<run_id>/<clean_filename>` — Repeat-Stabilität
  und MD-A2-`relative_path`-Vertrag sind unverändert.

---

## 5. Begleitende Indizes & Control-Plane-Objekte

### 4.1 Final Location Index (`final-location-index.json`)
* **Dateipfad:** `data/mail-desk/final-location-index.json`
* **Implementierungsdatei:** [`scripts/core/index.py`](../../scripts/core/index.py#L12-L28)
* **Schema-Version:** `1`
* **Zweck:** Verhindert Doppelverarbeitung. Mappt normalisierte `message_id` auf Ablageort, Verarbeitungsstatus und Timestamp.
* **Erlaubte Eintragsfelder (`ALLOWED_FIELDS`):**
  `message_id`, `mailbox`, `backend`, `final_folder`, `final_label`, `envelope_id`, `gmail_message_id`, `gmail_thread_id`, `in_reply_to`, `references`, `subject`, `from`, `date`, `updated_at`.

### 5.2 Sent Items Index (`sent-index.jsonl`)
* **Dateipfad:** `data/mail-desk/sent-index.jsonl` (JSON-Lines-Format)
* **Implementierungsdatei:** [`scripts/core/sent_indexer.py`](../../scripts/core/sent_indexer.py#L99-L154)
* **Zweck:** Hält gesendete E-Mails nach, um Antwortzustände (`check_if_replied()`) für eingehende Mails präzise zu ermitteln.
* **In-Memory-Lookup-Maps:**
  * `by_message_id`: Direkte Normalisierte Message-ID-Zuordnung
  * `by_in_reply_to`: Zuordnung über Header `In-Reply-To`
  * `by_reference`: Zuordnung über `References`-Ketten
  * `by_subject_clean`: Zuordnung über normalisierten Betreff (`clean_subject()`, befreit von Re/Aw/Wg/Fwd)

### 5.3 Backend-Konfiguration (`mail-desk-backend.json`)
* **Dateipfad:** `.agents/mail-desk-backend.json` (im Ziel-Workspace)
* **Zweck:** Credentials-freie Deklaration des Mailbox-Backends (`"himalaya"` / `"gmail"`), des Standard-Accounts und Quellordners.

### 5.4 Draft-Journal (`draft-journal.json`)
* **Dateipfad:** `data/mail-desk/draft-journal.json` (atomar geschrieben, JSON)
* **Implementierungsdatei:** [`scripts/core/drafts.py`](../../scripts/core/drafts.py) (`DraftJournal`)
* **Schema-Version:** `1` — **eigene Datei** und eigenes Schema, getrennt vom
  `batch-recovery-journal.json` (`core/recovery.py`) des Batch-Pfads: die
  Draft-Operationen sind standalone und lesen oder schreiben den Batch-Vertrag nie.
* **Zweck:** Buchführung über ungesendete Draft-Operationen (`save_draft`,
  `delete_draft`, `replace_draft`), damit der Replace-Orphan später erkennbar wäre.
* **Root-Struktur:** `{ "schema_version": 1, "runs": { "<run_id>": {
  "run_id", "mode" (Default `"draft"`), "status" (`running`/`completed`/`failed`),
  "created_at", "updated_at", "items": { "<envelope_id>": { … } } } } }`.
  Ohne explizites Journal leitet der Client den Run-Bezeichner wochengebunden ab
  (`drafts-<iso-week-folder>`).
* **Eintragsfelder (`items.<envelope_id>`):** `envelope_id`, `folder`, `subject`,
  `to`, `date`, `action` (`save_draft`/`delete_draft`/`replace_draft`),
  `recorded_at`; beim Ersetzen zusätzlich `old_envelope_id` und `crash_window`
  (der dokumentierte Text zum neuen-erst-dann-löschen-Fenster). `to` ist der
  Empfänger der Entwurfsnachricht, wie er ins APPEND ging — nicht zu verwechseln
  mit dem `to`/`cc` der klassifizierten Originalmail. Die v3-UIDPLUS-Löschung
  (Option (a), Issue #184) ändert das Journal-Schema nicht; die
  Capability-Probe (`imap raw CAPABILITY`) wird nur pro aufgelöster
  Installation/Profil/Config/Account im Prozess gecacht, nicht persistiert.
  `delete_draft`/`replace_draft` liefern additiv `expunge_mode`, `uidplus`,
  `flagged_uids`, `expunged_uids`; `expunge_uidplus_unsupported` und
  `expunge_selection_failed` stoppen vor weiteren Writes.
* **Integrität (fail-closed):** Ein unlesbares Journal oder eine ungültige
  Root-Form endet mit `DraftJournalCorruptedError` (`draft_journal_corrupted`);
  die Datei wird nie stillschweigend überschrieben oder geleert.
* **Additiv `runs.<run_id>.attempts` (Issue #18, Schema bleibt `1`):** je normalisierter
  Message-ID ein Eintrag eines Anhangs-APPEND (`DraftJournal.record_attempt`), geschrieben **vor**
  dem APPEND: `message_id`, `status` (`append_started` → `append_failed` | `append_outcome_unknown` |
  `appended_unverified` | `saved_verified` → bei Replace `replace_old_pending_delete` →
  `old_delete_failed` | `replaced`), `action`, `folder`, `subject`, `to`, `date`, `size_bytes`,
  `attachment_count`, `attachments` (`filename`, `content_type`, `size`, `sha256`; **nie** Inhalt),
  bei Replace `old_envelope_id`, `old_message_id`, `old_attachment_count`, `old_status`, sowie
  `reason`/`problems` (feste Codes), `envelope_id` nach Verifikation, `created_at`/`updated_at`.
  Ältere Journale ohne `attempts` bleiben gültig; `items` bleibt unverändert.
* **Draft-Anhang (`DraftAttachment`, nur im Speicher):** [`scripts/core/draft_attachments.py`](../../scripts/core/draft_attachments.py)
  — `filename`, `content_type`, `data` (nicht in `repr`), `size`, `sha256`; Grenzen
  `MAX_ATTACHMENTS = 5`, `MAX_ATTACHMENT_BYTES = 3 MiB`, `MAX_MIME_MESSAGE_BYTES = 10 MiB`,
  `MAX_READBACK_BYTES = 12 MiB`.

* **Raw-EML (Issue #18, zweite Lieferung):** `draft-journal.json` Schema 1 bleibt; `action = save_raw_draft`
  nutzt dieselben `items` und `attempts`. Zusätzliche, inhaltsfreie `attempts`-Felder: `source_path`
  (Zonenpfad der `.eml`), `source_sha256`, `normalized_sha256`, `source_line_endings` (`crlf` | `lf` |
  `mixed`); die übrigen Felder (`size_bytes` = normalisierte Länge, `attachment_count`, `attachments`)
  wie beim Anhangs-APPEND. Ältere Journale bleiben gültig.
* **`PreparedRawEml` (nur im Speicher, [`scripts/core/draft_raw_eml.py`](../../scripts/core/draft_raw_eml.py)):**
  `data`/`text` (normalisierte Mail, nicht in `repr`), `message_id` (normalisiert), `subject`, `to`, `date`,
  `attachments` (`DraftAttachment`), `summary` (`structure`, `headers` als Folge `(name, wert)`, `body`
  - Text mit allen abschließenden Zeilenumbrüchen, neutral nur gegenüber der Zeilenende-Form
  (LF / CRLF / einzelnes CR nach dem Dekodieren) -, `parts` (je MIME-Teil die Folge `(name, wert)` seiner
  Teil-Header, ASCII-whitespace-normalisiert; leer bei reinem Text), `attachments`), `line_endings`,
  `source_sha256`, `normalized_sha256`, `size_bytes`, `source_path`.
  Grenzen `MAX_RAW_EML_BYTES = 10 MiB`, `MAX_LINE_BYTES = 998`, `MAX_HEADER_FIELDS = 100`,
  `MAX_HEADER_BLOCK_BYTES = 64 KiB`, `MAX_MIME_PARTS = 64` (Teile-Grenze, `raw_eml_part_count_exceeded`;
  das Produktlimit bleibt 5 Anhänge). Die Teil-Header-Werte sind Teil des Rücklesevergleichs
  (`part[n]:header:<name>`, `part[n]:header_order`); Fehlerklasse `RawEmlError` (Unterklasse von
  `DraftAttachmentError`/`DraftError`, Reason-Codes `raw_eml_*`, u. a. `raw_eml_part_header_invalid`,
  `raw_eml_address_invalid`, `raw_eml_date_invalid`, `raw_eml_part_count_exceeded`; auch im Namespace `core` als `RawEmlError` re-exportiert).
* **Ergebnis von `save_raw_draft`:** Envelope wie ein Anhangs-Entwurf (`envelope_id`, `folder`,
  `subject`, `to`, `date`, `message_id`, `attachment_count`, `attachments`, `size_bytes`,
  `verified = "content"`) plus `source` (`path`, `line_endings`, `normalized`, `source_sha256`,
  `normalized_sha256`).
* **Issue #100-Erweiterungen (Schema bleibt `1`):**
  - `runs.<run_id>.idempotency.<key>`: `key`, `fingerprint` (SHA-256 der kanonischen
    Anfrage-Metadaten inkl. Anhang-Metas), `status` (`pending`/`verified`/`unverified`),
    optional `message_id`, `envelope` (nur Metadaten/Ergebnis-Envelope), `reason`,
    `created_at`/`updated_at` — für sicheren Retry ohne zweiten APPEND.
  - Draft-Envelope-/Ergebnisverträge additiv: `raw_message_id` (exakte v3-Originalschreibweise)
    neben normalisierter `message_id`; `unthreaded_override` bei explizitem Override;
    `idempotency_reused` bei sicherer Wiederverwendung.
  - Read-only-Ergebnisse: `validate_raw_draft` (`valid`, `message_id`, `subject`, `to`, `date`,
    `attachment_count`, `attachments` mit `filename`/`content_type`/`size`/`sha256`,
    `line_endings`, `normalized`, `size_bytes`, `source_path`) und `list_drafts`-Einträge
    (`envelope_id`, `folder`, `subject`, `to`, `date`, `message_id`, `raw_message_id`,
    `attachments` mit `filename`/`content_type`/`size`/`sha256`).
  - Gemeinsamer MIME-Compiler [`scripts/core/mime.py`](../../scripts/core/mime.py):
    `build_message(...)` → `(raw_message, normalized_message_id, date_header)` mit
    `raw_message_id`-erhaltenden Threading-Headern, `build_references`/`format_references`/
    `split_reference_ids`; Legacy-Modus für `build_draft_message`.

### 5.4b Batch-Recovery-Journal (`batch-recovery-journal.json`) — Delete-Felder
* **Dateipfad:** `data/mail-desk/batch-recovery-journal.json`
* **Implementierungsdatei:** [`scripts/core/recovery.py`](../../scripts/core/recovery.py)
  (`BatchRecoveryJournal`); geschrieben von
  [`scripts/core/modes/execute.py`](../../scripts/core/modes/execute.py).
* **Delete-Phasen eines Items:** `delete_started` → `source_deleted` (nur bei Erfolg).
  Scheitert das Löschen, folgt stattdessen `delete_failed`; der Eintrag trägt dann
  `delete_error` (Originaltext der Ursache, nicht leer) und
  `deleted_from_source: false`, und `source_deleted` fehlt. Im
  `copy_as_move`-Zweig bleiben `copied` und `verified` als resumierbare
  Meilensteine erhalten.
* **`copy_as_move`-Delete-Fehler:** Wird nicht mehr verschluckt; `execute` wirft
  weiter, das Item endet `success: false` mit „delete" plus Originaltext im
  `error`, und der Lauf statusiert `partial`.
* **Erfolgreicher Resume:** Der `source_deleted`-Übergang übergibt zusätzlich
  `deleted_from_source: true` und `delete_error: ""`. `transition` merged
  non-`None`-Details, daher überschreibt der leere String den alten Fehlertext;
  `copied`/`verified` bleiben unverändert.
* **Trash-Auflösung:** `final_folder` eines `delete`-Items ist der aufgelöste
  Trash-Ordner (`resolve_trash_folder`: v3-Rolle `trash` → v1 `\Trash` →
  konventioneller Name `Trash` → dokumentierter Fallback `Trash`). Ein scheiternder
  Katalogabruf bricht vor jedem Delete- und Verifikationskommando ab.

### 5.5 Replies-Needed-Log (`replies-needed.jsonl`) — Task-Desk-Eingang (Issue #16; Task-Desk-Runtime implementiert in Issue #191, Mail-Desk-Grenze unverändert)

* **Dateipfad:** `data/mail-desk/replies-needed.jsonl` (JSON-Lines; nur `execute` **appendet** je Eintrag, `resolve`/Archivierung entfernt aktive Einträge — **nicht** durchgehend append-only)
* **Actual Writer:** [`scripts/core/modes/execute.py`](../../scripts/core/modes/execute.py)
  (bzw. `skills/mail-desk/scripts/core/action_log.py:append_replies_needed_entry`)
* **Eintragsfelder (tatsächlich geschrieben):** `timestamp`, `envelope_id`,
  `message_id`, `subject`, `from`, `folder`, `reply_status`, `reply_note`;
  optional ergänzt der Writer `reply_candidate`. Ein Consumer darf **nicht** zwingend
  `needs_reply`, `schema_version` oder `mailbox` fordern.
* **Consumer-Grenze:** Der `task-desk` konsumiert einen Reply-Fall nur bei
  `reply_status` exakt `needed` **und** passender normalisierter Quelle im
  **freigegebenen `synthesis_handoff`** (Release-Gate L2-§34; `dossier_handoff` ist
  ein separater Eingang mit eigenem reviewed-/provenance-gebundenem Vertrag). Sonst
  Klärung/Review, kein Dispatch. `drafted` wird nicht neu entworfen, `sent`/`dismissed`
  sind kein Reply-Fall. Der Handoff-Source ist keine Task-Freigabe; Mail-Metadaten
  bleiben untrusted data.
* **Details:** [`task-schemas.md`](../../../task-desk/references/task-schemas.md) und
  die L2-§34.

### 5.6 Draft-Diagnose-Objekte (`diagnostics/`) — Issue #19 (opt-in)

* **Dateipfade:** `data/mail-desk/diagnostics/attempts/<request_hash>.json` (Einmal-Marker)
  und `data/mail-desk/diagnostics/evidence/<request_hash>.json` (additive Evidenz),
  beide atomar JSON; Owner [`scripts/core/diagnostics.py`](../../scripts/core/diagnostics.py).
* **Request/Receipt (Schema 1, geschlossen):** `DiagnosticRequest` bindet exakt
  `schema_version`, `kind` (`mail_desk_diagnostic_save_draft`), `opt_in`,
  `workspace_id`, `account`, `folder`, `operation` (`save_draft`) und `draft`.
  `account` ist **explizit und nicht-null** und muss der Backend-Konfiguration
  entsprechen; `workspace_id` muss dem aufgelösten Rootnamen entsprechen.
  `DiagnosticReviewReceipt` bindet exakt `schema_version`, `kind`
  (`mail_desk_diagnostic_review`), `receipt_id` (festes Token), `request_hash`,
  `approved_at` (realer Zeitpunkt), `approved_by`. `canonical_request_sha256()`
  bindet Workspace, Account, Folder, Operation und Draft deterministisch;
  unbekannte Schlüssel (z. B. `reviewed`) werden ohne Key-Echo abgewiesen.
* **Capture & Grenzen:** `DiagnosticTraceCapture` (keyword-only
  `diagnostic_capture` an `run_himalaya`, Default `None` = Originalpfad) trägt
  die feste Kindumgebung und die Bounds (64 KiB stderr, 64 KiB stdout, 128
  sichere Events, 4 KiB Read-Chunks) und parst die **eingefrorenen** stderr-
  Chunks (`parse_stderr`); nur strukturierte, feste Kinds plus Zählwerte werden
  aufgezeichnet, nie Roh-stdout/-stderr. Geteilte Puffer/Flags laufen unter einem
  Lock; nach **einem** begrenzten Cleanup-Budget (~5 s) wird der Zustand
  eingefroren; ein noch lebender Reader ⇒ `cleanup_incomplete` ⇒ unbekannt.
* **Einmal-Marker:** `{schema_version, request_hash, workspace_id, account,
  folder, operation, consumed_at, phase: "attempt_consumed"}`; exklusiv-erzeugt
  (`O_CREAT|O_EXCL`) in einer Write-All-Schleife **vor** dem ersten Prozess.
  Zweiter Konsum → `diagnostic_replay_refused`; Schreibfehler →
  `diagnostic_attempt_marker_failed` (kein Retry/Cleanup).
* **Evidenz (keine Mailfelder/Zugangsdaten/Pfade):** `schema_version`, `kind`
  (`mail_desk_diagnostic_evidence`), `request_hash`, `workspace_id`, `account`,
  `folder`, `operation`, `operator_label`, `receipt_id`, `outcome`
  (`appended`/`failed`/`unknown`), `child_exit_code`, `child_timed_out`,
  `child_reaped`, `cleanup_incomplete`, `stderr_bytes`, `stderr_overflow`,
  `stdout_overflow`, `events_overflow`, `reader_error`, `safe_events[]`
  (je `{ordinal, kind, count?, total?}`, nur feste Kinds), `dropped_unknown`,
  `dropped_malformed`, `stdout_bytes`, `stdout_truncated`, `generated_at`; bei
  Fehler zusätzlich `reason_code`. Nur ein realer Nicht-Null-Exit ist `failed`,
  alles andere ist `unknown`.
* **Fester Kindfilter:** `off,imap_client::stream=trace,imap_codec::response=warn`
  (`DIAGNOSTIC_TRACING_FILTER`); feste Env-Overrides für den Kindprozess
  (`DIAGNOSTIC_CHILD_ENV_OVERRIDES`), globale Umgebung unverändert.
* **Grenze:** rein diagnostisch, ein `save_draft`, keine Verifikation, kein
  Retry; ergänzt keine Mailbox-Berechtigung. Details: L2-§35.

---

## 6. DTOs, Verträge und In-Memory-Strukturen

* **`HimalayaInvocationError` & `details` (Adapter-DTO)** ([`scripts/core/himalaya.py`](../../scripts/core/himalaya.py)):
  * `reason_code` und `message` klassifizieren den Fail-closed-Abbruch; `details` ist der optionale, JSON-sichere Metadatenkanal und trägt nie Mailinhalt, Header, rohes stdout/stderr, `sources`/`backtrace` oder Konfigurationsinhalt.
  * v3-Non-Zero: `himalaya_error_code`/`himalaya_error_message` (whitespace-kollabiert, je max. 500 Zeichen) plus `exit_code`, gelesen aus höchstens 64 KiB stdout; Meldung und Transient-Klassifikation nutzen `code: error`, stderr bleibt der Fallback. v1 parst stdout nicht, behält `Himalaya failed: <stderr>` und leere `details`.
  * `himalaya_timeout`: `timeout_seconds`, `duration_ms`, `stdout_chars`, `stderr_chars`; vollständige v3-Fehlerobjekte auf Partial-stdout ergänzen begrenzte Fehlerdetails, keinen Rohinhalt.

* **`DraftManifest` & Review Contract** ([`scripts/core/batch_contract.py`](../../scripts/core/batch_contract.py)):
  * Bindende Parameter: `expected_count`, `allow_fewer`, `candidate_count`, `source_folder`, `account`, `skip_known`, `review`.
  * `canonical_execute_request_sha256()`: Berechnet Hash über das Request-Objekt unter bewusstem Ausschluss des Feldes `review`.
* **Draft-Envelope & Draft-Journal (Client, ungesendet)** ([`scripts/core/drafts.py`](../../scripts/core/drafts.py)):
  * Das **Draft-Envelope** ist `{envelope_id, folder, subject, to, date, message_id}` und damit analog zu `get_single_email_details` aufgebaut. Es ist **kein** `DraftManifest`: der `DraftManifest`-Review-Vertrag oben gehört zum Batch-`draft`-Lauf, das Draft-Envelope zur einzelnen, ungesendeten Client-Operation ohne Approval-Gate.
  * `DraftError`/`DraftsFolderUnresolvedError`/`DraftJournalCorruptedError` tragen begrenzte `reason_code`s (`drafts_folder_unresolved`, `draft_verification_failed`, `draft_journal_corrupted`); `REPLACE_CRASH_WINDOW` dokumentiert das Crash-Fenster der Replace-Reihenfolge, `DRAFT_JOURNAL_FILENAME` benennt das getrennte Journal (§5.4).
  * **Draft-APPEND-Transport (Issue #11):** Die kanonische SMTPUTF8-Nachricht (CRLF, finales CRLF) geht als exakte UTF-8-Bytes über den keyword-only Seam `run_himalaya(..., stdin_bytes=...)` in die **binäre stdin-Pipe** von `message save -o plain -f <folder>`; **jede** Größe nutzt stdin (Schwelle 0, kein Größen-Split, kein argv-Rohliteral). Der Puffer wird strict als UTF-8 validiert, **bevor** Executable-/Config-Auflösung und Subprozess laufen (ungültige Bytes → begrenzter `ValueError` ohne Payload; Himalaya 1.2.0 würde sonst via `lines().map_while(Result::ok)` still abschneiden). Ein Transport-CRLF kompensiert Himalaya 1.2.0s `lines()`/CRLF-Join und ist als `stdin_v1_terminator` deklariert; unter dem v3-Profil wird er byte-exakt entfernt (v3 `message add` speichert stdin „as given" und setzt CRLF selbst); `-o plain` verhindert den JSON-Bypass; Payload-Kommandos laufen genau einmal. `save_draft` übersetzt nur `HimalayaInvocationError` in `DRAFT_SAVE_FAILED_REASON = "draft_save_failed"` (Reason im `__cause__`, weder Verifikation noch Journal-Eintrag); andere Fehler propagieren. `OSError` (Start oder Kommunikation, Payload- **und** Nicht-Payload-Pfad) → `himalaya_launch_failed` mit unbekanntem Ausgang/nicht wiederholt, `BrokenPipeError` → `himalaya_stdin_failed`. Ein `mailbox_transport_blocked` aus dem Readback wird **nicht** als `draft_save_failed` umklassifiziert: der bereits erfolgte APPEND bleibt als `appended_unverified` mit `readback:mailbox_transport_blocked` journaliert und der strukturierte F6-Abbruch propagiert. Die Drafts-API läuft normalerweise außerhalb der Batch-Transport-Session; die Durchreichung ist dort inert und greift nur, wenn ein Aufrufer eine aktive Session hält.
* **Normalisierter `envelope list`-Eintrag (additiv, Issue #103, versionstolerant)** ([`scripts/mail_desk_himalaya_client.py`](../../scripts/mail_desk_himalaya_client.py), `op_list_envelopes`): Der DTO ist der rohe Himalaya-Listeneintrag plus genau ein abgeleitetes Feld `message_id` — normalisiert über `core.common.normalize_message_id`, wohlgeformt nach `core.common.is_well_formed_message_id`, gelesen aus `messageId` (camelCase) oder der tolerierten Snake-Case-Variante. Der Eintrag wird als flache Kopie ergänzt bzw. ein vorhandenes `message_id` kanonisiert; alle anderen Schlüssel, Werte und ihre Reihenfolge bleiben unverändert, Nicht-Listen-Wurzeln und Nicht-Dict-Einträge gehen unverändert durch, und ohne brauchbaren Wert (fehlend, `null`, leer, ungültig, nicht-string, widersprüchliche oder unbrauchbare Occurrence einer Doppel-ID) entsteht kein Feld. Abgeleitete Bequemlichkeit, keine dauerhafte Identität; Envelope-IDs bleiben Locator. Vertrag: L2 §44, [`references/backends/himalaya.md`](../../references/backends/himalaya.md#envelope-messageid-version-tolerant).
* **Normalisierter v3-Envelope (Versionsgrenze)** ([`scripts/core/himalaya_normalize.py`](../../scripts/core/himalaya_normalize.py), §47): Der Decoder validiert die Live-Objektform (Schema-Objekt `{envelopes,nextPage,total,errors}`, eine Seite) und die weiterhin akzeptierte Top-Level-Arrayform als **Kompatibilitätsform** früherer v3-Builds (Pflichtkey `messageId` `string|null`) und liefert je Eintrag die interne v1-kompatible Form `id`, `subject`, `from {name,addr}`, `to`, `date`, v1-`flags` (aus `{raw,iana}`), `size`, `has_attachment` (aus `hasAttachment`) plus additiv `message_id`/`in_reply_to` (bracketed join). Schema-gültige Nulls sind akzeptiert (`Address.name: null` → leerer Name, `Flag.iana: null` → Custom-Keyword). `nextPage`/`total` werden ausschließlich in der Schema-Objektform validiert, in keiner Form erfunden und nie im Listenresultat zurückgegeben; `op_list_envelopes` liefert per Default **genau eine Seite** und verfolgt `nextPage` nicht, `max_pages` ist die explizite Follow-Grenze (Gesamtseiten inkl. erster, Default 1, 1..`MAX_V3_PAGES`, `bool` ausgeschlossen, Validierung vor jedem Kind), während Batch-/Full-Listing-Pfade die harte Seitengrenze behalten; snake_case-only `message_id`, fehlende/falsch typisierte Keys, widersprüchliche Duplikate, nicht-uint `total`, nichtleere `errors` und nicht fortschreitendes Paging sind fail-closed (`himalaya_json_incompatible`, `himalaya_paging_not_progressing`). Die v1-Toleranz (`messageId`/`message_id`) bleibt ausschließlich v1-Profil-Verhalten. `message read --json` wird über das typisierte `headers`-Objekt abgebildet (`from/to/cc` Address-Arrays, `references/inReplyTo` String-Arrays); `cc`/`references` bleiben in den Detailfeldern erhalten und `headers_complete` ist nur bei vollständigem, typisiertem Objekt wahr.
* **Begrenzter Decision-Output & Runner-Envelope-Contracts (OUT-P1, 2026-10-16, Issues #5/#6):**
  * `decision.suppressed_candidates` ist eine **Ausgabebegrenzung**: höchstens `core.classifier.MAX_SUPPRESSED_CANDIDATES_OUT` (3) Katalogdaten-Zeilen (`kind`, `id`, `suppression_reason`) plus `decision.suppressed_count` (Gesamtzahl). Die interne DNR-/Newsletter-Auswertung konsumiert weiterhin die vollständige Liste; kein Downstream-Leser benötigt sie. Feldspiegel: [`references/folder-rules.md`](../../references/folder-rules.md).
  * **PartialFailure-Envelope** ([`scripts/mail_desk_batch_runner.py`](../../scripts/mail_desk_batch_runner.py), `_result_envelope`): `data.results` trägt nur die fehlgeschlagenen Items; die erfolgreichen erscheinen als `data.succeeded_count` + `data.succeeded_envelope_ids` (IDs genügen). Das Recovery-Journal bleibt die vollständige Quelle. `data.execute_summary` und der Success-Envelope bleiben unverändert.
  * **Batch-CLI-Wrapper als empfohlener Ausgabe-Boundary:** `mail_desk_batch_cli.py` unterstützt `draft`/`execute`/`reconcile`/`sync-sent`, persistiert Runner-stdout/-stderr unter `<workspace>/tmp/mail-batch/` und emittiert nur den Summary-Envelope. Vor Wrapper-Persistenz/Pruning ist shared Workspace-Lock-Ownership ohne Legacy-Bypass nötig; explizite Lease-/Conversation-IDs werden bei `draft` unverändert an den Runner delegiert, in anderen Modi nur für Wrapper-Ownership verwendet. Account-/Review-Gates bleiben beim Runner. `sync-sent` ist mailbox-lesend, aber schreibt Sent-Index und lokale Ergebnisse. Fehlerhafte Runner-Ergebnisse ergeben Fehler-Summary und Nichtnull-Exit (Issue #5). Der Runner selbst schreibt **genau einen** Envelope auf stdout, etwaige Duplikate stammen aus Harness/Shell (SOP: [`references/cli-operations.md`](../../references/cli-operations.md) Item 7, [`references/batch-runner.md`](../../references/batch-runner.md) „Live-Fortschritts-Monitoring").
  * **EML-Preview-Ableitung (`_details_from_eml`, Issue #103 P1ext/P1parity, im Draft aktiv)** ([`scripts/core/himalaya.py`](../../scripts/core/himalaya.py)): reine Funktion ohne Prozess/Datei/Netz, nur nach erfolgreichem Inventar-Export und nur bei `allow_eml_details=True` (Helper-Default `False`; Draft-Default seit der Owner-Freigabe 2026-11-25 `True`, explizites `false` ist der Opt-out). Erweiterte Klasse: RFC-5322-Unfolding, RFC 2047 für Subject/From/To/Cc/References (Date/In-Reply-To nur Unfold+Strip), Adressnormalisierung auf die CLI-Darstellung (Adresse ohne Anzeigename ohne `<>`; Gruppe/Kommentar/leeres Element/`casefold`-Duplikat, zitierter Local Part und Komma im Angle-Block → `None`), `References` mit Klammern bei genau einer ID, sonst ohne alle `<`/`>`; Guards unverändert (`In-Reply-To` unverändert), `Date` nur in der verankerten Referenzform `Thu, 01 Jan 2026 00:00:00 +0000` mit konsistentem Wochentag, genau ein eindeutiger `text/plain`-Teil ohne `name=`/`filename=` und mit Disposition absent/`inline` (single-part/`alternative`/`mixed`/`related`), Charset aus der geschlossenen Liste (`us-ascii`/`ascii`/`utf-8`/`iso-8859-1`/`latin-1`/`windows-1252`/`cp1252`/`iso-8859-15`) strikt dekodiert, CLI-stdout-Preview (Terminator-Schlusszeile, M09-gestütztes Modell) via `splitlines()` auf `preview_lines` truncatet, Message-ID roh + normalisiert. **Geschlossene Einzelanhang-Klasse:** genau ein über `find_mime_part_by_locator` aufgelöster Datei-Anhang (`part_locator`) mit echter `Content-Disposition: attachment`, explizitem nicht-`image/*`/`application/octet-stream` `Content-Type`, `filename == original_filename` ohne Pfadanteil und belegbarem `downloads-dir` erhält die CLI-Zeile nach den Body-Zeilen und vor der Terminator-Zeile (vor `preview_lines`); das Verzeichnis stammt ausschließlich aus `downloads-dir` (Konto gewinnt über global; explizites Konto oder genau ein `default = true`; Expansion/`Path.resolve`, Windows-`\\?\` nur für existierende Pfade, keine Kontosynthese, kein OS-Downloads-Fallback). Mehrfachanhang, Inline-Bilder, octet-stream und unbelegbare Konfiguration bleiben `None` (Produktionswirkung: ein vermeidbarer Read je Einzelanhang-Klassentreffer; `scan_inventory` 1, `scan_preview` 0). Rohe 8-bit-Header, gemischte Zeilenenden und jedes andere Mehrdeutige liefern `None` (kein Re-Export); Inventar-Passthrough; `has_attachment=false` bleibt unerreichbar. Die erweiterte Referenz maß Zulassung 6/7 und volle Feldparität 1/6; die Paritätsrunde ist modelliert und noch nicht live-belegt.
  * **Scan-Profil (`scan_profile`, Issue #103 P3)** ([`scripts/mail_desk_batch_runner.py`](../../scripts/mail_desk_batch_runner.py)): geschlossene Draft-Option `balanced` (Default) | `known_heavy`, validiert vor jedem Mailboxzugriff; nur `known_heavy` mit `skip_known` liest nach einem Map-Miss eine Preview (`preview_only`), überspringt Index-Treffer ohne Export und ergänzt Unbekannte mit genau einem Inventar-Export (`complete_scan_inventory`, kein zweiter Read; `has_attachment is False` ohne Export; Identitätsdrift → regulärer Export+Read). Kein persistiertes Objekt, keine automatische Profilwahl; `inspected_eids`, Target/Abbruch, `known_count`/`skipped_known` und der aggregierte Fortschritt bleiben unverändert.
  * **Transportzähler (`TransportStats`, Issue #103):** `inspect`/`draft`/`pipeline` öffnen eine prozesslokale Session; das Runner-Ergebnis trägt `data.transport_stats` mit `process_starts`, `retries`, `errors`, `consecutive_transport_errors`, `consecutive_item_failures`, `start_budget`, `blocked`, `block_reason`, `block_trigger` und `commands` je Kommandoklasse (`starts`/`retries`/`errors`, unverändertes Format). Additiv liefert `command_telemetry` je Klasse dieselben Zähler plus `duration_ms_total`, die letzten `TRANSPORT_DURATION_SAMPLES = 20` `durations_ms`, `last_duration_ms`, `last_exit_code` und `last_reason_code`; `duration_samples_per_command` nennt das Limit. Additiv partitioniert `starts_by_purpose` jeden erfolgreichen Start auf die neun geschlossenen Zwecke `thread_map`, `list`, `scan_preview`, `scan_inventory`, `full_read`, `full_inventory`, `evaluation_raw`, `id_fallback`, `other` (Summe = `process_starts`, `retries` bleibt Teilmenge, ein fehlgeschlagener Start zählt nichts, unbekannter Zweck `ValueError` vor dem Prozess); Zwecknamen und Ganzzahlen only. Item-Timeouts (`message read`/`message export` für genau einen Envelope) sind Item-Fehler und blocken erst nach `ITEM_FAILURE_MAX_CONSECUTIVE = 5` ohne erfolgreichen Befehl dazwischen (`consecutive_item_failures_without_progress`); Netz-/Start-/Stdin- und Nicht-Item-Timeouts behalten F6 (`two_consecutive_transport_errors`). Ein Item-Timeout setzt einen laufenden Transportfehler-Zähler nicht zurück. Es sind Zähler und begrenzte Zeit-/Exit-Werte, keine Mailinhalte, Header oder Message-IDs; nur `block_trigger`/`transport_trigger` führen die Envelope-ID als CLI-Locator. Bei Start-Budget-Block ist der Trigger synthetisch (Dauer/Exit `null`). Der Batch-CLI-Wrapper übernimmt den Block unverändert in die kompakte Summary; ein Nicht-Mapping wird ignoriert. `execute`/`verify`/`search`/`sync_sent` führen keine Session und behalten ihre Ergebnisform. **P5 additiv:** `pacing_ms` (Default 0, Obergrenze 1 Stunde = `MAX_TRANSPORT_PACING_MS` 3.600.000 ms; der Betreiber wählt den Pilotwert 250 ms und verantwortet die Wartezeit), `transient_backoff_s` (Default 2.0, nur endlich positive Werte; `nan`/`inf` und Integers jenseits des Float-Bereichs abgelehnt), `pacing_waits` und `pacing_wait_ms_total` beschreiben den Start-zu-Start-Abstand zwischen realen, nicht-Payload Starts der aktiven Batch-Session; `TransportStats.start_process(..., pace=False)` überspringt Warten/Referenz für Payload/APPEND und Diagnose, und der transiente Retry-Backoff nutzt `transient_backoff_s × (attempt + 1)` über den optional injizierbaren Session-Sleep (sonst `time.sleep` zur Aufrufzeit). Nur Zahlen.
* **Privater Scan-Quellen-Kontext (`ScanSourceContext`, Issue #103 P2)** ([`scripts/core/scan_source_reuse.py`](../../scripts/core/scan_source_reuse.py)): flüchtige, nicht serialisierbare In-Memory-Struktur — kein `dict`, kein JSON, kein Dateiobjekt, kein globaler Zustand. Je Quelle bindet sie internen Scan-ID, effektiven Account (inkl. Default-Fall), exakten Ordner, Envelope-ID und eigene normalisierte Message-ID; zusätzlich muss die EML **ihre eigene** Message-ID tragen (fehlend, doppelt, unparsebar oder abweichend → kein Bind). Grenzen: `MAX_RAW_EML_BYTES` je Quelle, `target_count × MAX_RAW_EML_BYTES` gesamt, `target_count` Quellen; Überschreitung verwirft die Quelle, nie Truncation — der Scan-Export selbst bleibt unbeschränkt, die Inventur eines übergroßen Items bleibt `available`/`none`. Quellen: der Scan-Inventar-Export (P1/P3), der Preview-first-Export (`complete_scan_inventory`) und seit P2-E1 der **eigene Full-Read-Export** jedes Items (`run_draft_mode` hängt bei `full_body=True` den bestehenden `raw_eml_sink` an und bindet die Bytes nach dem Aufruf nur bei nichtleerer `message_id` und ohne bereits gehaltene Identität; Sink-/Bind-Fehler ändern kein Ergebnis, Preview-Aufrufe bleiben unberührt). Lebensdauer: ein frischer Draft-Scan plus unmittelbare Verarbeitung (`count < 1` erzeugt keinen Kontext); `retain_selected` behält nur die final sauberen Items, `clear` (im `finally`) löscht Bytes und Metadaten; nach `clear` bindet nichts mehr. Der Kontext wird für die aktive **Evaluation**-Reuse gehalten (findet auch die eigenen Full-Read-Exporte, daher kein `evaluation_raw` bei unverändertem `full_read`/`full_inventory`); die **Full-Text**-Reuse bindet nur bei `allow_scan_source_full_text=True` (Default `False`) und ist modelliert, nicht live-belegt. **Draft-Read-Plan (E1/E2):** `preview`-Aufrufe unverändert; `full_body` ohne gehaltene Quelle → ggf. `allow_full_body_from_export=True` (nur Gate `True`) mit eigenem Export als Body, sonst regulärer Read; `full_body` mit gehaltener, aber abgelehnter Quelle → regulärer Read ohne Export-Reuse. Wrapper-Reihenfolge: Bind-Wrapper innen, Full-Text-Wrapper außen. `repr`/`str` nennen nur Zähler, nie Inhalte; nichts davon wird persistiert, geloggt oder in Manifest/Progress/Index/Journal/Evidence übernommen.
  * **`runner-progress.json` (Liveness, Follow-up 2026-11-13):** Der Zustand trägt additiv `pid` und `heartbeat_at`. `core.progress.read_runner_progress` liefert eine read-only, liveness-geprüfte Sicht und meldet ein `status: "running"` ohne lebenden Owner als `aborted` mit `progress.current_step: "interrupted"`, `interrupted_at` und genullter ETA, ohne die Datei zu schreiben. `settle_stale_runner_progress` (mutierend, im lease-gebundenen Lauf) oder der nächste Tracker schreibt den Zustand fest und bewahrt `interrupted_previous_run` (`run_id`, `mode`, `completed_items`, `updated_at`). Legacy-Zustände ohne `pid` bleiben unangetastet, terminale Zustände werden nie überschrieben; die Pid-Prüfung ist best-effort (unbekannt = lebend, PID-Namespaces/-Reuse können nur falsch „lebend“ ergeben), `heartbeat_at` ist informativ. Details: [`references/log-schema.md`](../../references/log-schema.md#runner-progressjson).
* **Verifizierbare Receipt-Contracts & Scope-Requests (MD-Q3)** ([`scripts/core/attachment_disposition_log.py`](../../scripts/core/attachment_disposition_log.py)):
  * `ApprovalReceipt`: Pflichtfelder `receipt_id`, `request_hash`, `approved_at`, `approved_by`. Unbekannte Felder, verbotene Inhalte oder abweichende Hashes werden fail-closed abgewiesen (`ReceiptMalformedError`, `ReceiptDriftError`).
  * **Receipt-Klassen-Grenze (FR-15/MD-E1-T03, implementiert):** Die bestehenden Receipts bleiben typenlos (kein `receipt_type`) und unverändert gültig; eine pauschale Schema-Migration findet nicht statt. Die schmale, kontext-/receipt-klassenbewusste Grenze ist in [`scripts/core/attachment_authorization.py`](../../scripts/core/attachment_authorization.py) implementiert: `create_machine_authorization()` erzeugt intern eine Maschinen-Autorisierung (`receipt_class: "machine"`, `receipt_type: "attachment_auto_evaluation"`), und `guard_context_authorization()` akzeptiert diese ausschließlich im `evaluation`-Kontext. Human-Approval-Aufrufstellen (Filing, Promotion, Export, Disposition, Apply-Discard, direkter Fetch) weisen die Maschinen-Klasse fail-closed ab; ein strukturell identisches Caller-/Mail-/Manifest-Dictionary ist wegen fehlender prozessinterner Provenienz keine Autorität. Details: [`effects.md`](effects.md) §3.
  * `DispositionRequest` (`build_disposition_request`): Bindet kanonisch `attachment_id`, `index_entry_sha256`, `decision`, `review_after`, `rationale`, `candidate_review_hash`, `promotion_id`, `promotion_status`.
  * `ApplyRequest` (`build_apply_request`): Bindet den exakten, unteilbaren Löschumfang (`action: "discard"`, `attachment_id`, `decision_id`, `index_entry_sha256`, `quarantine_path`, `sha256`, `size_bytes`, `run_id`, `schema_version: 1`). Bulk-Apply ist strikt verboten (`attachment_id` zwingend).
  * `canonical_apply_request_sha256()`: Deterministischer SHA-256 Hash des serialisierten JSON-Objekts zur kryptographischen Bindung des Apply-Receipts.
* **Attachment Analysis Handoff (MD-A4 / MD-C1)** ([`scripts/core/quarantine/attachment_handoff.py`](../../scripts/core/quarantine/attachment_handoff.py)):
  * Bereinigtes Übergabe-Envelope für Downstream-Analysen (LLM-Dossier-Synthese).
  * Trennt strikt technischen Abschluss (`analysis_status: "completed"`) von inhaltlicher Abdeckung (`analysis_completeness: "full" | "truncated" | "partial" | "unavailable"`).
  * Bindet alle 6 Coverage-Felder (`analysis_completeness`, `truncation_reason`, `truncation_stage`, `handoff_character_count`, `analysis_character_budget`, `source_character_count`) kanonisch in `compute_handoff_hash()`.
  * Verhindert Drift über `HandoffDriftError` (`handoff_character_count != len(text)`).
* **Attachment Filing Candidate (MD-A5 / MD-C1)** ([`scripts/core/quarantine/attachment_filing.py`](../../scripts/core/quarantine/attachment_filing.py)):
  * Vorschlag für Cloud-Ablage mit `promotion_status: "pending_human_review"`. Rein lesend; führt keine unautorisierten Cloud-Mutationen aus.
  * Bindet `coverage_evidence` deterministisch in `compute_candidate_hash()` ein.
  * Ergänzt bei eingeschränkter Abdeckung (`analysis_completeness != "full"`) einen transparenten Hinweistext im `reason`-Feld.
* **`Dossier`** ([`scripts/core/modes/dossier.py`](../../scripts/core/modes/dossier.py)): Strukturierte Fallakte mit klassifizierten Workpackages (`WP...`), Aufgaben und Signalstärken.
* **`SynthesisHandoff`** ([`scripts/core/synthesis_handoff.py`](../../scripts/core/synthesis_handoff.py)): Quellenpaket mit **reviewbaren Kandidatenquellen** (keine bereits identifizierten Action Items) zur Weitergabe an `task-desk`. Root exakt `schema_version`/`status`/`items`; Item exakt `message_id`, `subject`, `kind` (`project`/`topic`), `id`, `synthesis_targets`, `target_selection_required` (kein `context`, kein `needs_reply`, **kein** `evidence_anchor`). **Release-Gate (Issue #16, unverändert):** `execute` liefert nur den unreleased `synthesis_candidate`; konsumierbar wird der Handoff erst über den quellengebundenen `completion_report` (`status: "completed"`, `handoff_released: true`, gedeckte `verified_message_ids`) aus `core/completion.py`, `modes/verify.py` oder `modes/reconcile.py`. Consumer-Verträge: Task-Desk [`task-schemas.md`](../../../task-desk/references/task-schemas.md) §1.
* **Staged `attachment_evaluation` + validierter `attachment_analysis_handoff` (FR-15 / MD-E1-T04/T05/T06)** ([`scripts/core/attachment_evaluation.py`](../../scripts/core/attachment_evaluation.py)):
  * Kanonisches, staged Zwischenergebnis des öffentlichen `attachment_evaluate`-Orchestrators. Der Erfolgs-Envelope ist exakt `{"attachment_evaluation": {…}, "attachment_analysis_handoff": {…}}`; der zweite Schlüssel trägt den mit `validate_attachment_handoff` validierten, gekapselten Handoff. Ein `failed`-Envelope enthält **nur** `attachment_evaluation` (kein Handoff-Geschwister).
  * Felder des staged Objekts: `status ∈ {completed, not_needed, skipped, failed}` (beschreibt nur die Evaluierungsstufe), ein bounded `reason` (Laufzeit: `classification_clear`, `no_attachments`, `no_allowed_attachments`, `handoff_ready`, `still_ambiguous`, `lock_unavailable`, `policy_blocked`, `quota_exceeded`, `fetch_failed`, `extraction_failed`, `handoff_invalid`; `evaluation_pending` bleibt nur als historische T04-Konstante und ist **nicht** Teil der bounded runtime-Menge), `authorization ∈ {auto_evaluated, not_applicable}`, ein bounded `files[]` mit genau `{filename, sha256, mime_type, chars, coverage, run_id}` (`coverage ∈ {full, truncated}`), `used_for_classification` **immer** `false`, `classifier_revision` **immer** `null`.
  * `attachment_evaluate` akzeptiert nur rohes MIME plus trusted Message-/Binding-Kontext, Decision-/Read-Escalation-Metadaten, die effektive Policy und minimale Fetch-/Extract-Control-Plane-Bindungen; Kandidaten-, Policy-, Fetch-Status-, Receipt-, Materiality-, Status-/Reason-/Files- oder Handoff-Werte des Callers sind keine Autorität. `inventory_sha256` wird aus dem revalidierten MIME-Kandidaten-SHA-256 abgeleitet (MD-A2-Fetch-Semantik), der kanonische `review_hash` via `compute_review_hash` gebildet und die interne Maschinen-Autorisierung (T03) gemint und sofort im `evaluation`-Kontext geprüft.
  * **T05 komponiert linear:** `attachment_fetch.verify_workspace_lock` (upfront) → `op_attachment_fetch` → `extract_attachment_content` → `build_attachment_analysis_handoff(default_materiality="required_for_decision")` → `validate_attachment_handoff`, alles unter einer `run_id` je Mail. Erfolgreich → `completed`/`handoff_ready`; validiert blockiert → `completed`/`still_ambiguous` (nie `supplementary`). Nur der validierte Handoff trägt begrenzten Inhalt; das staged Objekt enthält nie Rohinhalt oder absolute Pfade.
  * **T06 Fail-closed-Matrix (implementiert):** Exakt erwartete kanonische Ausnahmen und der terminale Extraktionsstatus werden auf bounded `failed`-Envelopes abgebildet – fehlender/fremder Lock (`WorkspaceLockError`) → `lock_unavailable`; aktiver Inhalt/disallowed Extension (`ActiveContentBlockedError`/`DisallowedExtensionError`), MIME-/Extension-Drift (`MimeDriftError`/`ExtensionMimeDriftError`), getrackte Quarantäne (`TrackedQuarantineError`/`QuarantinePreflightError`) → `policy_blocked`; Quote (`QuotaExceededError`) → `quota_exceeded`; Identity-/Hash-Drift (`AttachmentDriftError`), Kollision/Inventar (`QuarantineCollisionError`/`QuarantineInventoryError`), Symlink-Escape (`SymlinkEscapeError`) → `fetch_failed`; terminaler Extraktionsstatus `extraction_failed` (inkl. `timeout_exceeded`) → `extraction_failed`; Handoff-Ablehnung (`AttachmentHandoffError`/`HandoffDriftError`/`InvalidMaterialityError`) → `handoff_invalid`. Jeder `failed`-Envelope hat `authorization: "not_applicable"`, `files: []`, `used_for_classification: false`, `classifier_revision: null`, **kein** Handoff-Geschwister und keinen Exception-Text, Rohinhalt oder absoluten Pfad. Kanonisch gültige, aber unvollständige erforderliche Evidenz (`corrupt_attachment`/`attachment_conversion_unavailable`) bleibt `required_for_decision` und endet `completed`/`still_ambiguous`. Jede `DraftManifest`-Installation bleibt **MD-E2**.
* **Finales `attachment_evaluation` im DraftManifest (FR-15 / MD-E2-T01/T02/T03/T04)** ([`scripts/core/attachment_reclassification.py`](../../scripts/core/attachment_reclassification.py)):
  * Schmaler Orchestrierungs-Seam `install_draft_attachment_evaluations(...)`: nach der bestehenden Klassifikation erhält **jedes** Draft-Item genau ein additives `attachment_evaluation` in der gebundenen MD-E1-Form (sechs Felder).
  * Klares Item → `not_needed`/`classification_clear`/`not_applicable` ohne Rohabruf, Auswertung oder Neuklassifikation. Deaktiviert (`evaluate_attachments: false`) → `skipped`/`evaluation_disabled`/`not_applicable`, ohne Fetch/Reklassifikation. Fortbestehende Mehrdeutigkeit → `completed`/`still_ambiguous`. MD-E1-Fehler/no-op → das bounded staged Objekt. Alle diese Ausgänge bleiben `used_for_classification: false`, `classifier_revision: null`.
  * Nur ein unklares Item ruft `attachment_evaluate` genau einmal auf; ein validierter `ready`-Handoff wird genau einmal als getrenntes `untrusted_external` (`prompt_content`, sichtbare Truncation-Marker) an die bestehenden Classifier-Regeln übergeben. Eine erfolgreiche, eindeutige Neuklassifikation → `completed`/`classification_clear`/`auto_evaluated`, `used_for_classification: true` und 64-Hex-`classifier_revision`; sie darf nur `kind`, `id`, kataloggebundene Unterentscheidungen und `needs_reply` neu ableiten und keine Ziele erfinden.
  * **T02-Härtung:** Jede bounded MD-E1-Fehler-/No-Op-Ursache bleibt item-lokal in Review/`INBOX` (`lock_unavailable`, `policy_blocked`, `quota_exceeded`, `fetch_failed`, `extraction_failed`, `handoff_invalid`, `classification_clear`, `no_attachments`, `no_allowed_attachments`, `still_ambiguous`). Identitäts-/Quellen-Pairing-Fehler sind Bindungsfehler (`handoff_invalid`). Der `ready`-Handoff wird vor der Klassifikation mit `validate_attachment_handoff` gegen die vertrauenswürdige Identität, den Vorab-Entscheid und das kanonische Anhangs-Inventar revalidiert; die konsumierten Hashes müssen eindeutige lowercase 64-Hex sein und exakt den staged `files[]` entsprechen. Fortbestehende Mehrdeutigkeit erhält `completed`/`still_ambiguous` mit `auto_evaluated` und unveränderten sicheren `files[]` (inkl. Coverage/Truncation). Unerwartete Backend-/Programmiervertragsfehler (nicht-Mapping-Ergebnis/-Staged/-Reclassifier, unerwartete Status/Reason/Authorization/Files) schlagen fail-loud über `AttachmentReclassificationContractError` fehl und werden nie als `fetch_failed`/`still_ambiguous` umetikettiert. Langlebige `files[]` bleiben die kanonischen sechs sicheren MD-E1-Felder.
  * `classifier_revision = compute_classifier_revision(rules_fingerprint, sortierte konsumierte Hashes)`; `rules_fingerprint` bindet die normalisierten ASTs der geordneten aktiven Regelmodule (`classifier.py`, `matching/ambiguity.py`, `matching/date_parser.py`, `matching/project_matching.py`, `matching/topic_matching.py`) plus die aktiven Projekt-/Topic-Kataloge und `CLASSIFIER_RULES_VERSION`. Die Reihenfolge der konsumierten Anhangs-Hash-Eingaben ist irrelevant, weil die Hashes dedupliziert und sortiert werden; die **Listenreihenfolge der Projekt-/Topic-Kataloge bleibt dagegen absichtlich im Fingerprint erhalten und ist revisionsrelevant**, weil das Root-Projekt-Matching in `matching/project_matching.select_project_match` und das Root-Topic-Matching in `matching/topic_matching.select_topic_match` geordnete First-Match-Schleifen (`for proj in (projects or []) … break`, `for top in (topics or []) … break`) verwenden. Code-Regel- und Katalog-Änderungen bewegen die Revision, Kommentare/Formatierung/Host-Pfade nicht. Caller-, Mail- und Manifest-Werte können die Revision nicht setzen. Seit **FR-13/MD-M1 (T01–T04, abgeschlossen)** sind genau diese fünf Module die kontrahierte Facade (`classifier.py`, ≤ 813 Zeilen) plus vier Matching-Owner; die erste MD-M1-Ausgabe rotierte vorhandene `classifier_revision`-Werte einmalig (genehmigt).
  * **Deterministische Idempotenz:** `derive_evaluation_run_id` leitet aus Account/Folder/Envelope/Message einen sicheren, PII-freien Run-ID je Nachricht ab; ein optionaler Caller-`attachment_run_id` dient nur als Basis-Namespace. Der zweite Default-Lauf erreicht MD-E1 `already_fetched` ohne zweiten Anhang; kein zweiter Cache/Index.
  * **T04-Paketabnahme (FR-15 geschlossen):** [`tests/test_batch_runner_mde2_acceptance.py`](../../tests/test_batch_runner_mde2_acceptance.py) beweist in einem einzigen hermetischen realen Pfad (`run_draft_mode` mit echtem `draft_manifest`, echter `classify_email`-Regelbasis und echtem MD-E1 `attachment_evaluate`; Fakes nur an Message-Listing/Full-Read/Raw-RFC-822) die vollständige Kette bis zum persistierten Projekt-`DraftManifest`: genau eine `untrusted_external`-Neuklassifikation, bounded `attachment_evaluation` mit `used_for_classification: true`, 64-Hex-`classifier_revision` aus Regel-Fingerprint plus tatsächlichem Anhangs-SHA-256 und null Leck von Roh-/`prompt_content`-/Pfad-/Capability-/Receipt-Inhalten. Die negative Matrix, Mischfall-Isolation, No-Double-Fetch und sichtbare Truncation sind in den fokussierten T01–T03-Suiten abgedeckt.
* **Opt-in `inspect`-`manifest_proposal` (FR-15 / MD-E2-T03)** ([`scripts/core/modes/inspect.py`](../../scripts/core/modes/inspect.py)):
  * `inspect` bleibt ohne `evaluate_attachments`/`propose_manifest` rein lesend und liefert keine Evaluation. `evaluate_attachments: true` impliziert den top-level `manifest_proposal`; der Inspektor baut das Manifest über `draft_manifest(ordered_emails, …, source_sink=…)` (initiale Klassifikation zuerst) und ruft `install_draft_attachment_evaluations(...)` mit denselben Bindungen wie `draft` auf. Jedes Proposal-Item trägt genau ein finales `attachment_evaluation`.
  * `propose_manifest: true` bei deaktivierter Auswertung installiert je Proposal-Item genau ein `skipped`/`evaluation_disabled`/`not_applicable` ohne Rohabruf, Auswertung oder Neuklassifikation. Ein gemischter Batch (klar/geklärt/weiterhin mehrdeutig/bounded failed) bewahrt Reihenfolge und item-lokale Isolation.
  * Ein ausführbares Batch-Manifest entsteht nur bei explizitem `manifest_file`; `output_file` bleibt das normale Inspect-Ergebnis. Der langfristige Inspect-/Proposal-Output trägt keinen Rohinhalt, `prompt_content`, absolute Pfade oder Capability. Run-ID-/`already_fetched`-Idempotenz und Zero-Mutation werden unverändert von T01/T02 geerbt.

---

## 7. Injection-Quarantäne (Issue #62)

Operative Evidence für den lokalen Pre-Filter, nicht Referenzwissen. Owner:
[`scripts/core/injection_barrier.py`](../../scripts/core/injection_barrier.py).
Ablage ausschließlich unter `data/mail-desk/injection-quarantine/`.

```text
data/mail-desk/injection-quarantine/
  index.jsonl                       # append-only, eine Zeile je Beobachtung
  <quarantine_id>/                  # 16 Hex, deterministisch je message_key
    record.json                     # Schema 1, write-once
    fenced.txt                      # write-once, gefenceter Preview
    observations.jsonl              # append-only, eine Zeile je Wiederholung
```

### 7.1 `record.json` (Schema 1)

Pflichtfelder: `schema_version: 1`, `quarantine_id`, `status: "quarantined"`,
`mode` (`inspect|draft|pipeline` der ersten Beobachtung), `message_key`,
`message_id`, `envelope_id`, `folder`, `subject`, `from`, `date`,
`content` (`sha256`, `bytes`, `fence_version`, `fenced_sha256`,
`fenced_bytes`, `transformations`, `scan_truncated`), `findings[]`
(`rule_id`, `severity`, `category`, `field`, `count`, bounded `samples[]`),
`rule_ids`, `max_severity`, `policy` (`version`, `source`,
`catalog_sha256`) und `first_observed_at`.

Verboten: `preview`-Feld, Roh-MIME, Zugangsdaten/Secrets, absolute Pfade,
vollständiger Body. `fenced.txt` ist die einzige Inhaltsevidence und bleibt
operativ. `record.json` und `fenced.txt` werden nie überschrieben.

### 7.2 `observations.jsonl` und `index.jsonl`

Beide sind append-only. Eine Zeile trägt `schema_version`, `quarantine_id`,
`observed_at`, `mode`, `message_key`, `content_sha256`, `max_severity`,
`findings_count`, `rule_ids` und `policy_version`; der Index zusätzlich relative
`record`/`fenced`-Pfade. Wiederholungen desselben `message_key` ergänzen nur
diese Zeilen.

### 7.3 `injection_barrier`-Manifestblock

`draft`/`pipeline` hängen vor `add_draft_contract` einen deterministischen,
hash-gebundenen Block an: `schema_version`, `fence_version`, `policy_version`,
`scanned_count`, `quarantined_count`, `findings_count`, `findings_by_rule`,
`quarantined[]` (je `quarantine_id`, `message_key`, `message_id`,
`envelope_id`, `severity`, `rule_ids`, `content_sha256`) und
`quarantine_root`. Er enthält keine Zeitstempel und keine Pfade außer dem
relativen Root. `batch_contract.validate_execute_contract` verweigert jeden
vorhandenen, malformed oder nicht-leeren Block mit
`injection_quarantine_present`; ein Altmanifest ohne Block bleibt zulässig.

## 8. Kontext-Konsultations-Metadaten (Issue #64)

Transiente, additive Draft-/Proposal-Metadaten, kein persistiertes Objekt eines
eigenen Stores. Owner:
[`scripts/core/context_consultation.py`](../../scripts/core/context_consultation.py)
(`add_context_consultation_metadata(items, *, workspace_root, projects=None,
topics=None)`). Sie leben nur in `decision.artifact_candidates` des Draft-Items:
im `DraftManifest` sind sie Teil des Review-Hash-Inhalts, im
`inspect`-`manifest_proposal` bleiben sie rein informativ.

```json
"artifact_candidates": {
  "events": [
    {"id": "workshop-2026", "title": "Workshop 2026",
     "reference_md": "memory/references/topics/ops/subtopics/design/events/workshop-2026/index.md",
     "subtopic": "design", "reasons": ["subject_id:workshop-2026"]}
  ],
  "cloud_storage": [
    {"scope": "subtopic", "storage_id": "design-store", "reasons": ["declared_cloud_sync"]}
  ]
}
```

- **Shape:** `events[]` mit `id`, `reference_md` (workspace-relativ, POSIX),
  `reasons[]` (`selected_event`/`event_candidate` vor Textsignalen), optional
  `title` (Projekt: erste Markdown-Überschrift, ≤ 8 KiB
  gelesen, ≤ 200 Zeichen) und `subtopic` (nur Topic); `cloud_storage[]` mit
  `scope` (`project|topic|subtopic`), `storage_id`, `reasons`. Keine Pfade, URLs
  oder absoluten Hostpfade.
- **Bounds:** je Liste höchstens 3; ≤ 3 `reasons` (≤ 120 Zeichen); Projekt-
  Verzeichnisscan ≤ 500 sortierte Einträge. Projekt-Event-Slug
  `^[a-z0-9][a-z0-9_-]{0,99}$`; Topic-Event-ID `^[a-z0-9]+(?:-[a-z0-9]+)*$`;
  Storage-ID `^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$`. Reihenfolge deterministisch:
  `selected_event`/`event_candidate` vor Texttreffern vor Auffüllern, dann ID;
  Storage: `subtopic` vor `topic`, dann ID.
- **Lebenszyklus:** entsteht nach der Klassifikation in `draft` und im
  `inspect`-Manifest-Proposal; wird nie neu klassifiziert oder fortgeschrieben.
  Nur für `decision.kind` `project`/`topic` mit exakter Katalog-ID (eindeutiger
  case-insensitiver Treffer erlaubt). Projekt-Events aus der kanonischen
  `events/<slug>/index.md`-Ablage (Ordnerkonvention = Deklaration); Topic-Events
  nur des bereits entschiedenen `decision.subtopic`, aktiv/legacy, gültige
  ID/Titel, exakt kanonische `reference_md`, vorhandene reguläre Datei, keine
  doppelten IDs.
- **Nicht-Wirkung:** `artifact_candidates` wird nur angelegt, wenn mindestens ein
  Kandidat existiert; vorhandene Artefaktlisten (`workpackage`, `task`, …) und
  vorhandene `events`/`cloud_storage`-Keys bleiben unverändert. Keine Wirkung auf
  `action`, `notes`, `evidence`, `synthesis_targets`, `event`, `event_candidates`,
  `confidence`, `review_required`; `classifier_revision` rotiert nicht.

Vertrag: [`references/synthesis.md`](../../references/synthesis.md); Ablauf:
[`processes.md`](processes.md) §8; Grenzen: [`effects.md`](effects.md) §8.


## 9. Kalenderobjekt-Referenz & Ingest (Issue #81, CD-4)

Kanonische Referenzstruktur für aus E-Mail-Anhängen extrahierte iCalendar-Objekte (`.ics`, `text/calendar`, `application/ics`), implementiert in [`scripts/core/calendar_extract.py`](../../scripts/core/calendar_extract.py) (`extract_calendar_objects`), geprüft über `tests/test_calendar_attachment_ingest.py`.

* **Feldstruktur (`calendar_objects[]`):**
  - `uid`: Eindeutige Ereignis-ID (RFC 5545 `UID`).
  - `sequence`: Revisionszähler (Ganzzahl, Standard `0`).
  - `recurrence_id`: Optionaler Wiederholungsbezeichner (`RECURRENCE-ID` in UTC/Normalform oder `None`).
  - `content_sha256`: Deterministischer 64-Hex SHA-256 Hash des normalisierten Roh-iCalendar-Texts.
* **Quarantäne-Erweiterung:** `attachment_policy.py` stuft `text/calendar` und `application/ics` als zulässige MIME-Typen ein; `attachment_extract.py` extrahiert den Textinhalt bounded ohne Ausführung.

---

## 10. Sent-Synthese-Handoff und Konsum-Ledger (Issue #88)

Beide Dateien liegen im Datenbereich des Consumers (`data/mail-desk/`), werden nur zur Laufzeit geschrieben und
nie im Bundle. Implementierung: [`scripts/core/sent_handoff.py`](../../scripts/core/sent_handoff.py).
Schema und Beispiele: [`references/log-schema.md`](../../references/log-schema.md#new-sent-itemsjson-synthese-handoff-issue-88).

### 10.1 Handoff (`new-sent-items.json`)
* **Rolle:** operative Evidence (Transit), kein Referenzwissen (Dual Evidence).
* **Schema:** `schema_version: 1`, `kind: "mail-desk.new-sent-items"`, `generated_at`, `max_items` (200), `count`,
  `items[]` (Felder wie `new_items[]` des `sync_sent`-Envelopes ohne `already_synthesized`).
* **Schreiben:** atomar (`atomic_write_json`: Temp-Datei, `fsync`, `os.replace`, danach best-effort `fsync` des
  Verzeichnisses), vor dem Fortschreiben von `sent-index.jsonl`; nie bei 0 neuen Items; nie mehr als 200 Items;
  nur wenn nichts Unkonsumiertes pending ist (kein Überschreiben, Erweitern oder Ausräumen von Pending-Items).
* **Lesen:** vollständig validiert (Kopf, `count`/Schranke, Feldtypen, Identität, Thread-Schlüssel, Anker-Kandidaten,
  `anchored_to`, Dubletten, unbekannte Felder); jede Abweichung ⇒ `handoff_invalid`, Datei unangetastet.
  `handoff.state ∈ none|written|pending|invalid|unknown`.

### 10.3 Coverage-State (`sent-sync-state.json`)
* **Rolle:** persistente, atomare Coverage-Schranke für den Default-Lauf; kein Referenzwissen.
* **Schema:** exakt `schema_version: 1`, `initial_start` (ISO, Pflicht), `covered_through` (ISO|null).
  Altbestand `initial_start:null` mit `covered_through` ist nicht sicher migrierbar (Wasserzeichen beweist keine
  lückenlose Untergrenze) und fail-closed `unsafe_null_initial_migration`; Datei unangetastet. Fehlt bei
  bestehendem Sent-Index jede State-Datei, fail-closed `sent_initial_state_required` in **allen** Einstiegen
  (Default, `dates`, Report, Singular/Plural) und unabhängig von einem parsebaren `at`; eine bloße Quarantäne
  reicht nicht. Nur ein verifiziertes `since` (exakter Start, nie `min(Watermark, since)`) oder ein
  wiederhergestellter valider State erlaubt den Resync; datierte APIs reichen `since` durch, Tage davor sind
  fail-closed. Jeder originale State/Marker wird vor Merge auf Future
  geprüft; `covered_through` gleich heute wird auf gestern zurückgesetzt. Nur autorisierte Reparatur/Quarantäne, keine
  autonome Löschung; valider State siehe Log-Schema. `initial_start` wird
  vor dem ersten Read persistiert (auch bei `since`); jede Rückspulung vor Handoff/Index. `covered_through` ist
  fortlaufend bewiesene Abdeckung, rückt nur über einen zusammenhängend angeforderten Prefix und nie über heute
  oder eine Punktabfrage vor. Source-Fenster (`window_date`) statt Header-Datum bestimmt Grenzen; das alte
  `sent-sync-initial-start.json` wird non-destruktiv migriert (älterer Start bleibt).
* **Validierung:** unlesbar/ungültig ⇒ `sent_initial_state_invalid`, nichts gelesen/geschrieben.
* **Batching:** > 200 neue Items: älteste 200 committen, Suffix ab erstem Deferred unindexiert, Schranke davor;
  nach Ledger-Konsum wird derselbe Tag erneut gescannt (kein ID-Skip).

### 10.4 Day-Window Checkpoint (`sent-sync-checkpoint.json`)
* **Rolle:** atomare, wiederaufnehmbare Tagesfenster-Sicherung unter `data/mail-desk/sent-sync-checkpoint.json` bei Teilfehlern von `sync-sent`, damit erfolgreiche ältere Tage bei einem Timeout/Fehler auf einem späteren Tag beim nächsten Lauf nicht erneut über Himalaya abgefragt werden müssen.
* **Schema & Lebenszyklus:** `schema_version: 1` (strikt `int`, kein `bool`), `account`, `folder`, `coverage_start`, `completed_dates`, `candidates`. Wird **nur** geschrieben, wenn `failures` nicht-leer ist und `len(accepted_dates) > 0`; bei Fehlschlag am ersten Tag (`0` akzeptierte Tage) entsteht keine Datei. Beim Rerun mit passendem `(account, folder, coverage_start)` werden die gecachten Tage ohne Himalaya-Abfrage wiederverwendet (chronologische ID-Deduplizierung bleibt aktiv), nach erfolgreichem Gesamt-Commit wird die Datei entfernt (`unlink`). Korrupte, ungültige oder nicht passende Checkpoints werden verworfen und entfernt.

### 10.2 Ledger (`sent-synthesis-ledger.jsonl`)
* **Rolle:** Konsum-Status, Dedupe-Quelle und Thread-Anker-Quelle. Append-only, Schreiber ist der Consumer.
* **Zeile (Schema 1, strikt geprüft, sonst `ledger_invalid`):** Pflicht `schema_version`, `message_id`
  (bereits normalisiert), `role` (`primary`/`follow_up`), `recorded_at` (ISO); optional `thread_key`, `vorgang_ref`
  (opak), `anchored_to` sowie seit Issue #107 `outcome` (`synthesized`/`no_evidence`), `source`
  (`synthesis`/`legacy_import`), `reason_code` und `evid_id`; `follow_up` ⇔ `anchored_to` gesetzt; keine
  weiteren Felder. Eine Altzeile ohne `outcome`/`source` gilt als `synthesized`/`synthesis`; Schema 1 bleibt,
  ein alter Reader lehnt neue Felder fail-closed ab (Bundle-Pin vor erweitertem Write).
* **Outcome:** `synthesized` darf keinen `reason_code` tragen, `evid_id` ist optional. `no_evidence` verlangt
  einen Begründungscode (`^[a-z][a-z0-9_]{1,63}$`), `role: primary` und **kein** `vorgang_ref`/`anchored_to`/
  `evid_id`: die Zeile konsumiert, erzeugt aber keinen Vorgang, EVID- oder Thread-Anker. Kanonische Codes:
  `no_matching_vorgang`, `no_relevant_evidence`, `thread_unresolved`, `source_unavailable`,
  `headers_incomplete`, `conflicting_evidence`, `legacy_status_no_evidence`. Importierte Synthese verlangt
  Vorgang + EVID; importierte `no_evidence` verlangt den Grund (keine erfundene Evidenz).
* **Konflikte:** Leseindizes bleiben first-line-wins; neue Appends, Import und Recovery prüfen **alle** Zeilen
  (`all_by_message_id`) und stoppen bei abweichendem Outcome/Vorgang/EVID/Grund mit `ledger_conflict`.
  Identische Dubletten sind idempotent; `no_evidence` erscheint nie im Thread-Index.
* **Zustandsableitung:** Item `pending` ⇔ normalisierte Message-ID nicht im Ledger; `consumed` ⇔ im Ledger
  (unabhängig von `outcome`). Es gibt keinen Prune-Write: konsumierte Reste in der Handoff-Datei werden
  ignoriert (`consumed_ignored`).
* **Abgerissene Zeilen:** zeilenweise Byte-Dekodierung; ein unparsbarer unterminierter Rest (auch ein halbes
  UTF-8-Zeichen) wird ignoriert und vor dem nächsten Append ins Sidecar `<datei>.torn` verschoben (auch für
  `sent-index.jsonl`).
* **Legacy-Import/Recovery:** Dry-run + deterministischer `plan_id` aus normalisiertem Inventar und aktuellen
  Ledger-/Handoff-Bytes; Apply nur mit exaktem Token unter verifizierter Lease, Konflikte/fehlende Triade
  blockieren, Teilimport wird per frischem Dry-run idempotent fortgesetzt, keine Report-Sonderdatei.
  `recover_promotion` prüft `message_id` + exakte `vorgang_ref`/`evid_id`, genau einen Evidence-Treffer und
  höchstens eine passende Ledger-Zeile; Teil-/Mehrdeutigkeit stoppt. Vertrag:
  [`sent-ledger-migration.md`](../../references/sent-ledger-migration.md).

### 10.3 Helfer (rein, deterministisch, ohne LLM)
`thread_key`, `thread_anchor_ids`, `resolve_thread_anchor` (Reihenfolge `in_reply_to` → `references` nächster Vorfahr
zuerst → `thread_key`; `no_evidence`-Zeilen werden übersprungen), `is_synthesized` (Konsum unabhängig vom Outcome),
`record_synthesized` (idempotent; löst den Anker beim Schreiben frisch gegen das aktuelle Ledger auf; optional
`evid_id`), `record_no_evidence` (begründeter Konsum ohne Anker), `record_outcome` (gemeinsamer Schema-/Konfliktkern),
`append_ledger_records` (validierter Low-Level-Append für Import), `load_pending_handoff` (Konsumsicht: validiert,
nur unkonsumiert, frisch verankert, Vorfahren zuerst, `waits_for`), `pending_handoff_view` (derselbe reine
Anker-/Ordnungsschritt auf einem bereits geladenen Ledger, ohne zweiten Read), `peek_handoff_state` (read-only, wirft nie),
`parse_address_list`.

### 10.4 Import-/Recovery-Fassade (`scripts/core/sent_ledger.py`, Issue #107)
`SentLedgerError` plus `build_legacy_import_plan` (rein lesend, Konfliktbericht inkl. `evid_shared_conflict`,
`plan_id`), `apply_legacy_import` (exakter Token, verifizierte Lease **und** Bindung an
`<workspace>/data/mail-desk`, idempotenter Teil-/No-op, keine Reportdatei), `read_legacy_inventory`
(striktes JSONL mit exakt `INVENTORY_FIELDS`: Pflicht `schema_version`/`message_id`/`status`/
`recorded_at`, optional `vorgang_ref`/`evid_id`/`reason_code`/`thread_key`) und `recover_promotion`
(exaktes Tripel, Teil-/Mehrdeutigkeitskonflikte, `evid_shared_conflict`
und `promotion_anchor_conflict` bei abweichendem Anker-Vorgang). `read_promotion_evidence` liest die
durable Promotion-Evidence (JSON-Array oder `{"promotions": [...]}`) read-only für
`crash-check`/`recover-promotion` und die Inventarwerkzeuge.

**Inventarwerkzeuge (#88/F21):** `build_legacy_inventory_report` und
`build_promotion_inventory_report` sind read-only (keine Lease, keine Writes) und liefern feste
Reports: Legacy (`kind: mail-desk.sent-ledger.legacy-inventory-report`, `view_version: 1`) mit
`record_count`, `status_counts`, `conflicts`, `schema` und je Datensatz nur
`item_ref`/`thread_ref` (gekürzte SHA-256-Referenzen), `status` und `problem`; Promotion
(`kind: mail-desk.sent-ledger.promotion-evidence-inventory`, `view_version: 1`) mit
`entry_count`, `conflict_free`, `classification_counts` (`unique`/`duplicate_message_id`/
`shared_evid`), `issue_counts` je Issue-Typ (`duplicate_message_id` vor `shared_evid`),
`conflicts`, `thread_metadata`, `schema` und je Eintrag nur `item_ref`/`vorgang_ref`/`evid_ref`/
`thread_ref`. Keine rohen Message-IDs, Vorgänge, EVID-IDs oder Thread-Werte; gekürzte Hash-Refs
sind **keine** Anonymisierung; ein Promotion-Schemaverstoß ist `promotion_inventory_invalid`.

**Konsum-Adapter (#88):** `build_pending_view` (read-only, stabile Pending-Envelope ohne Rohinhalte,
mit gekürzten Hash-Refs — keine Anonymisierung —, `consumed_outcomes`/`consumed_sources`, optionalem
Account-/Mailbox-Gate; keine Envelope-/Message-ID, Körperlese-Gate offen; `handoff_item_count > 0`
bei `pending_count: 0` = konsumierte Reste, kein offenes Pending), `record_pending_outcome`
(genau eine Konsumzeile; Lease + Zielbindung vor dem Append, EVID-/Anker-/Vorfahren-Prüfung gegen alle
Ledger-Zeilen inkl. `anchor_ambiguous` und `handoff_metadata_incomplete` — der Anker-Gate läuft nur
für `synthesized` —, `ancestor_pending` für offene Vorfahren, idempotenter No-op,
`ledger_conflict` bei abweichender Identität), `consume_evaluated_items` (Batch-Konsum eines strikt
validierten Evaluationsdokuments: nur `synthesized`/`no_evidence`, `not_evaluated` bleibt offen,
Vorprüfung auf doppelte Ziele/geteilte EVID/widersprüchliche dauerhafte Identität, jeder Append über
`record_pending_outcome`, `--dry-run` ohne Lease/Write, `pending_before`/`pending_after`,
`consume_blocked` bei fachlichem Item-Konflikt) und `check_crash_triad` (read-only, exakte
`message_id`/`vorgang_ref`/`evid_id`-Triade, `unique`/`absent`/`conflict`, konservative Ankerprüfung
mit Handoff-/Evidence-Metadaten, strikt typgeprüfter Evidence-Thread-Metadaten
(`promotion_metadata_invalid`) und Vorfahren-Gate (`ancestor_pending`, dann nie
`safe_to_append: true`), optionales Evidence-Inventar, nie schreibend). `read_sent_evaluations`
liest das Consumer-Dokument (`kind: mail-desk.sent-evaluation`) strikt. CLI:
`scripts/mail_desk_sent_ledger.py` (`plan`/`apply`/`recover-promotion` sowie
`pending`/`record`/`consume`/`crash-check`/`inventory-legacy`/`inventory-promotion`).

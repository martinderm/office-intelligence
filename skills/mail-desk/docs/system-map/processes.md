# Mail-Desk — Subsystem System Map: Verben (Processes)

> **Typ**: ICM Form 6 (`system-map`), Dimension: Verben  
> **Subsystem**: [`skills/mail-desk`](../../SKILL.md)
> **Ziel**: Detaillierte Darstellung aller Transformations-, Batch- und Quarantäne-Pipelines mit Code-Referenzen.  
> **Gültig für**: `skills/mail-desk/` relativ zum Repository-Root

---

## 1. Übersicht der Lifecycles im Mail-Desk

### Event-Dossier-Fassade (Issue #8, separater Read-only-Lifecycle)

`mail_desk_event_dossier.process_request` delegiert an `core/event_dossier.py`:
1. `plan`: explizite Ordner/Begriffe, bounded erste Envelope-Seite, foldergebundene
   Inspect-IDs; `search_requests` als Batch-Runner-Configs (`mode: "search"`),
   `inspect_requests` im Client-Manifest-Vertrag (`action: "read"`); keine
   Vollständigkeit, keine Live-Account-Behauptung.
2. `review`: Search/Read/MIME-Locatoren exakt binden, Messages mit konsistentem
   Hash und Anhänge nach Hash deduplizieren, alle Provenienzen behalten.
   Content-Drift scheitert; Kalenderkonflikte/fehlende Parents verlangen Review.
   `needs_reply` strikt als JSON-Boolean; `synthesis_targets` mit dem kanonischen
   Execute-Validator vor Annahme geprüft (Freigabe-Bytes unverändert).
3. `apply`: beide externen Receipts validieren (innerer Batch-Hash ohne Review,
   äußerer Dossier-Hash einschließlich finalem innerem Receipt). Nur Request-
   Übergabe, **keine Ausführung** (`applied: false`). Der Batch-Owner revalidiert
   Katalog, Account, Zielordner und Lock vor der eigentlichen Mutation.
4. `handoff`: `_require_completed_apply` plus exakte Request-/Receipt-/Quellen-
   Paarung; Syntheseziele werden an die **kanonische Normalisierung** des
   genehmigten Requests gebunden (nicht an Rohbytes), nie Partial-Apply
   übernehmen. Work-Order an `event-documentation`, weiterhin
   `pending_content_review`.
5. `report`: Work-Order-/Source-Snapshot-Bindung und vollständige Output-Hashliste
   gegen echte lokale Dateien prüfen. Keine Content-Freigabe.

Der separate Event-Writer (GitHub #14) schreibt ausschließlich lokale ungeprüfte
Entwürfe. `test_event_dossier_writer_integration.py` prüft echte Handoff→Writer→
Report-Komposition und Topic-Writer→Report; nur das vorgelagerte operative Apply
bleibt synthetisch. Keine Live-Mailbox-E2E-Behauptung und kein Topic-Handoff.
Die historischen synthetischen Boundary-Pins bleiben unverändert erhalten.
Vollständige DTOs und Bounds: `references/event-dossier.md`.

```
[Mailbox / Himalaya]
         │
         ▼
[1. Preflight & Search] ──────► scripts/core/himalaya.py
         │
         ▼
[2. Draft-Phase] ─────────────► scripts/core/classifier.py (Katalog-Matching)
         │                       └─► Erzeugt Review-Hash & Manifest
         ▼
[3. Human / Agent Gate] ──────► Freigabe erzeugt Review-Receipt
         │
         ▼
[4. Execute-Phase] ───────────► scripts/core/modes/execute.py
         │                       ├─► Optional: Quarantäne-Pipeline (MD-Q1/MD-Q2)
         │                       └─► final-location-index.json Update
         ▼
[5. Verify-Phase] ────────────► scripts/core/modes/verify.py (Zielordner-Check)
         │
         ▼
[6. Dossier & Handoff] ───────► scripts/core/modes/dossier_synthesis.py
          │                       ├─► Kontext-Konsultation vor Synthese
          │                       │   (references/synthesis.md, §8)
          │                       └─► Action Candidates an task-desk
```

---

## 2. Der reguläre Batch-Runner Lifecycle

Definiert in [`references/batch-runner.md`](../../references/batch-runner.md) und implementiert in [`scripts/core/modes/`](../../scripts/core/modes/):

### Phase 1: `draft` ([`scripts/core/modes/draft.py`](../../scripts/core/modes/draft.py))
1. Lädt verarbeitete Mails aus `final-location-index.json` und `sent-index.json`.
2. Ruft unprozessierte E-Mails aus dem Zielordner ab (`get_unprocessed_emails()`).
3. Führt konservative Klassifikation durch:
   - Extrahiert Betreff, Sender und Text-Snippets.
   - Prüft Projektcodes (`WP...`, Projekt-IDs) und Topic-Schlagworte gegen `memory/references/`.
   - Bei Personen-Mehrdeutigkeit (ein externer Kontakt in mehreren Projekten) und
     generischem Betreff ohne Projektidentität entscheidet der Body/Preview als
     Schiedsrichter über katalogbelegte Keywords, weitere Projektkontakte, Domains und
     Projektkürzel/-ID/-Aliase. Ohne Signal oder bei Gleichstand verbleibt das Item als
     `unknown`/`unclassified` mit `review_required: true` in `INBOX` — ohne
     automatische Verschiebung und ohne Rückfall auf `routing_priority`/Katalogreihenfolge.
   - Bei sonstiger Mehrdeutigkeit verbleibt das Item ohne automatische Verschiebung in `INBOX`.
4. Berechnet den `review_hash` über alle vorgeschlagenen Aktionen und emittiert das `DraftManifest`.
5. **Transienter Inspect-Cache (Issue #171):** Ein vorhandenes
   `data/mail-desk/batch-inspected.json` wird nur bei `order="oldest"` +
   `skip_known=true` und nur für Einträge mit eigener normalisierter
   Message-ID wiederverwendet, die nicht im aktuellen
   `final-location-index.json` stehen; Einträge ohne ID, bereits geroutete
   Einträge, jeder nicht-default Order und `skip_known=false` führen zu einem
   frischen INBOX-Listing (das bekannte Mails gemäß Flag liefern darf). Ein
   `read_escalation.status="failed"` bzw.
   `review_reason="read_escalation_failed"` verwirft den Cache und listet genau
   einmal neu; bleibt der frische Satz unsauber, endet der Lauf `ok=false` mit
   `status="read_escalation_failed"` (Manifest bleibt für Review geschrieben).

### Phase 2: Review-Gate
* Ohne einen gültigen, kryptographisch bindenden Receipt mit identischem `review_hash` weigert sich die Folgestufe strikt zu starten.
* Jeder Execute-Auftrag benötigt alle H2-Felder; auch vollständig ungebundene
  Altmanifeste stoppen mit `incomplete_contract`. Die Fassade prüft vor Readiness,
  der Execute-Owner vor Journal/Temp-Cleanup/Progress/Index/Log/Evidence/Mailbox.
  Der CLI-Wrapper prüft vor eigenen Logs/Pruning und übergibt den geprüften
  Snapshot per stdin; der Runner revalidiert.
* `pipeline` ist ausschließlich lesende Vorbereitung: Pending-Draft im Ergebnis,
  kein Sent-Sync, Execute, Verify oder Handoff. Konfidenz/Optionen umgehen kein Gate.
* FR-04/`dossier_apply`: innere H2-Receipt zuerst, bestehende äußere Dossier-Receipt
  danach über den vollständigen inneren Request; beide vor Delegation prüfen.

### Phase 3: `execute` ([`scripts/core/modes/execute.py`](../../scripts/core/modes/execute.py))
1. Validiert den Workspace-Lock (`require_workspace_lock()`).
2. Prüft die Gültigkeit des übergebenen Receipts gegen das Manifest.
3. Führt IMAP-Operationen (Verschieben, Flaggen) atomar aus.
4. Schreibt neue Einträge in `data/mail-desk/final-location-index.json` via atomarem Tempfile-Replace.
5. Nach dem Copy verifiziert die Zielordner-Listung **bounded-eskalierend**: bis zu 4 Versuche mit Backoff 0.3/0.5/1.0/2.0s und einer frischen Himalaya-Listung je Versuch. Erschöpft sich das Budget, bleibt der kanonische Fehler „Target verification failed after copy." byte-identisch und trägt einen Diagnose-Suffix (Versuche, gesehene Envelopes, Kandidaten, `elapsed_ms`); dieselben Fakten gehen als freie Details in `journal.transition(...)`. Kein neuer Kanon-Zustand und kein neuer Result-Schema-Key.
6. **Delete-Pfad gehärtet:** Bei `action.type: delete` löst `resolve_trash_folder` (v3-Rolle `trash`, v1 `\Trash`, sonst konventioneller Name `Trash`, dann dokumentierter Fallback) den Trash-Ordner **vor** dem Delete über die injizierbare `list_folders`-Dependency auf; Verifikation und `final_folder` nutzen denselben Namen. Scheitert der Katalogabruf, bricht das Item vor jedem Delete und jeder Verifikation ab (Originalursache im Fehlertext). Scheitert das Löschen im `copy_as_move`-Zweig, journalisiert der Lauf `delete_failed` mit `delete_error` und `deleted_from_source: false` und wirft weiter; `source_deleted` entsteht nur nach Erfolg, `copied`/`verified` bleiben resumierbar, und der erfolgreiche Resume-Übergang setzt `deleted_from_source: true`, leert `delete_error` und behält `copied`/`verified`. Ein v3-Move der Move-Operationen ist nativ (`message move -f/-t`), nie Copy+Delete. Die v1-Emulation (Copy+Delete) verweigert auf einem Gmail/JMAP-Account vor jedem Kommando mit `himalaya_move_unsupported`; erkannt werden der String-`backend`, die v1-Tabelle `backend.type` und die einzige Mailbox-Sektion `gmail`/`jmap`/`imap`/`msgraph`/`maildir`/`mbox`/`pimdir` (unbekannt, fehlend oder ambig ⇒ v1-Trip); ein nativer Move ohne autoritative Message-ID bricht mit `himalaya_move_unverified` ab. `mail_desk_move_and_patch` meldet `move_completed` nur für den nativen Move und `copy_completed` nur für den v1-Trip.
7. **Cache-Consumption (Issue #171, Option B):** Nur ein vollständig
   erfolgreicher Lauf entfernt konsumierte Einträge aus
   `batch-inspected.json` (`scripts/core/inspected_cache.py`). Gematcht wird
   ausschließlich über die normalisierte Message-ID; fremde und ID-lose
   Einträge bleiben, die Datei wird nur bei leerer `emails`-Liste gelöscht, und
   ohne Treffer bleibt sie byte-identisch. Cleanup-Fehler werden geschluckt und
   dürfen den Batch nie fehlschlagen lassen.

### Phase 4: `verify` ([`scripts/core/modes/verify.py`](../../scripts/core/modes/verify.py))
1. Fragt die Zielordner via Himalaya ab.
2. Bestätigt das physische Vorhandensein der verschobenen Mails am Zielort.
3. Bleibt der unabhängige Gesamt-Batch-Nachlauf; die execute-seitige Copy-Verifikation (Phase 3, Punkt 5) reduziert den zuvor flakigen Recovery-Fall, ersetzt Phase 4 aber nicht.

### 2.1 Release & Task-Desk-Handoff (Issue #16; Task-Desk-Runtime implementiert in Issue #191, Mail-Desk-Grenze unverändert)

`execute` ist bewusst **keine** Completion-Grenze: es hält nur einen
quellengebundenen `synthesis_candidate`, während `data.synthesis_handoff` kanonisch
leer bleibt. Erst ein erfolgreicher, quellengebundener `verify` (direkt oder in
`dossier_apply`) oder ein abgeschlossener `reconcile` liefert genau einen freigegebenen
`synthesis_handoff` plus `completion_report`. Konsumierbar für `task-desk` ist der
Handoff nur bei `completion_report.status: "completed"` **und**
`handoff_released: true` mit gedeckten `verified_message_ids`. Die alte
`dossier_handoff`-Fassade bleibt unverändert; `mail-desk` schreibt **keine**
Task-Desk-/Todoist-Zustände. Reply-Kandidaten entstehen über
`data/mail-desk/replies-needed.jsonl` (Actual Writer `modes/execute.py`). Details:
[`objects.md`](objects.md) §5.5/§6 und die L2-§34.

---

## 3. Die Attachment-Quarantäne-Pipeline (MD-Q1 / MD-Q2)

Implementiert in [`scripts/core/quarantine/quarantine_index.py`](../../scripts/core/quarantine/quarantine_index.py) und [`scripts/core/quarantine/attachment_fetch.py`](../../scripts/core/quarantine/attachment_fetch.py):

```
[MIME-Part Erkennung] ──► [Symlink / Reparse Check] ──► [Download in attachments/<run_id>/]
                                                                   │
                                                                   ▼
[Atomarer Index-Write] ◄── [SHA-256 Re-Verifikation] ◄── [Inventar .quarantine-inventory.json]
```

**Tracked-Quarantäne-Preflight (FR-15/MD-E1-T02):** Nach der Lock-Ownership-Prüfung und vor dem ersten Write prüft [`scripts/core/quarantine_preflight.py`](../../scripts/core/quarantine_preflight.py) den Git-Index am vertrauenswürdigen `workspace_root` (`git ls-files`, read-only, ohne Shell, mit Timeout). Jede getrackte Datei unter `data/mail-desk/attachments/` (inklusive `**/.quarantine-inventory.json`/`.lock`) stoppt fail-closed (`TrackedQuarantineError`); Non-Zero-Exit, Timeout oder unlesbarer Index stoppen fail-closed (`QuarantinePreflightError`). Der Preflight verändert `.gitignore` nie autonom. Derselbe Preflight läuft vor dem ersten mutierenden OCR-Derivat-Write der Extraktionsstufe.

1. **MIME-Inspektion (`inspect_mime_tree`):**
   - Traversiert die MIME-Struktur der Mail und identifiziert Binäranhänge.
2. **Containment- & Sicherheitsprüfung:**
   - Quarantänepfad wird workspace-relativ aufgelöst: `data/mail-desk/attachments/<run_id>/<clean_filename>`.
   - Prüfung auf Symlinks und Windows Reparse-Points (Attribut-Bit `0x400`).
3. **Physischer Download & Inventar-Erzeugung:**
   - Binärdatei wird geschrieben.
   - `.quarantine-inventory.json` wird mit dem tatsächlichen SHA-256 Hash der Disk-Bytes erstellt.
4. **Deterministische ID-Ableitung (`compute_attachment_id`):**
   - SHA-256 Hash über `{"inventory_sha256", "message_id", "part_locator"}`.
5. **Re-Verifikation:**
   - `verify_quarantine_attachment_artifact()` verifiziert die Datei unmittelbar vor dem Index-Write erneut gegen Disk-Bytes.
6. **Atomarer Index-Eintrag:**
   - `save_quarantine_index_atomic()` lädt den bestehenden Index, validiert Schema 1, prüft auf Drift (`AttachmentIndexDriftError`), fügt das Item ein und speichert atomar via `tempfile` + `os.replace`.

### 3.1 Policygebundene Anhang-Evaluierung (`attachment_evaluate`, FR-15/MD-E1-T04/T05/T06/T07)

Implementiert in [`scripts/core/attachment_evaluation.py`](../../scripts/core/attachment_evaluation.py). Der Orchestrator revalidiert die echten MIME-Parts, autorisiert intern, komponiert seit **FR-15/MD-E1-T05** die bestehenden kanonischen Seams linear und schließt mit **FR-15/MD-E1-T06** die negative Fehler-/Reason-Matrix fail-closed; **MD-E1 selbst endet vor der Reklassifikation und der `DraftManifest`-Installation** (beide gehören zu MD-E2). **FR-15/MD-E1-T07** nimmt das Paket ab: ein hermetischer End-to-End-Test beweist Inspect → policygebundenen Fetch → begrenzte Extraktion → validierten Handoff für einen klarstellenden erlaubten Anhang bei null Mailbox-/Promotion-/Export-/Dispositions-/Cleanup-/Classifier-Writes; die Reklassifikation und die `DraftManifest`-Installation sind **nicht Teil der MD-E1-Laufzeit**, sondern werden mit **FR-15/MD-E2-T01/T02** für den `draft`-Happy-Path und mit **FR-15/MD-E2-T03** als opt-in `inspect`-Vorschlag implementiert und mit **FR-15/MD-E2-T04** über den hermetischen Real-Pfad-Akzeptanztest paketabgenommen (FR-15 geschlossen; §3.2/§3.3).

```
[Body-/Full-Read-Decision] ──► Trigger? ──nein──► not_needed/classification_clear
                                   │ ja
                                   ▼
                 [inspect_mime_tree] ──► keine Anhänge ──► not_needed/no_attachments
                                   │
                                   ▼
        [canonicalize_and_bind_attachments] ──► kein allowed+available ──► not_needed/no_allowed_attachments
                                   │ ≥1 zulässiger Part
                                   ▼
   [verify_workspace_lock (upfront, kein I/O davor)] ──► Lock fehlt/fremd ──► failed/lock_unavailable
                                   │ owned
                                   ▼  je Part:
   [verify_attachment_drift] ──► [compute_review_hash] ──► [create_machine_authorization]
                                   ──► [guard_context_authorization(CONTEXT_EVALUATION)]
                                   ──► [op_attachment_fetch] ──► [extract_attachment_content]
                                   │ erwartete kanonische Ausnahme ──► failed/{policy_blocked,quota_exceeded,fetch_failed}
                                   │ Status extraction_failed ──► failed/extraction_failed
                                   ▼ (eine run_id je Mail)
   [build_attachment_analysis_handoff(default_materiality="required_for_decision")]
                                   ──► [validate_attachment_handoff]
                                   │ Handoff-Ablehnung ──► failed/handoff_invalid
                                   ──► staged: completed/handoff_ready bzw. completed/still_ambiguous
```

1. **Trigger:** `decision.kind == "unknown"`, `decision.id == "unclassified"`, `decision.confidence == "low"`, `decision.review_required == true` oder eine dokumentierte `read_escalation` (`status` `failed`/`completed`) ohne eindeutige Zuordnung. Ein klarer Entscheid wird durch eine frühere Eskalation nicht erneut ausgewertet.
2. **Revalidierung:** `inspect_mime_tree` und `canonicalize_and_bind_attachments` (inkl. `check_attachment_policy` mit kumulativen Quoten) binden die echten MIME-Parts; `verify_attachment_drift` prüft Account, Folder, Message-ID, Envelope-ID, Part-Locator und Hash gegen die aktuellen Parts.
3. **Autorisierung:** Für jeden zulässigen (`fetch_status: "available"`, `policy_status: "allowed"`) Part wird der kanonische `review_hash` berechnet, die interne Maschinen-Autorisierung gemint und sofort im `evaluation`-Kontext geprüft. Die effektive `policy_revision` stammt ausschließlich aus dem `version`-Feld der effektiven Policy.
4. **Upfront-Lock & Fetch:** Vor der Fetch-Schleife läuft der kanonische `attachment_fetch.verify_workspace_lock`; kein I/O davor. Ein fehlender oder fremder Lock endet fail-closed `failed`/`lock_unavailable`. `op_attachment_fetch` behält seinen eigenen Lock-/Preflight-/Drift-Check und erhält erst nach bestandenem Guard den nicht-autoritativen `capability.to_dict()`-Snapshot als `approval_receipt`. Alle Anhänge einer Mail teilen eine `run_id`.
5. **Extraktion & Handoff:** `fetched` und `already_fetched` laufen identisch durch `extract_attachment_content`; aus den angereicherten Envelopes und den kanonisch gebundenen Parts entsteht ein `build_attachment_analysis_handoff(default_materiality="required_for_decision")`, das mit `validate_attachment_handoff` validiert wird. Die 15k/30k-Budgets samt sichtbaren Markern stammen unverändert aus dem Builder.
6. **Bounded Ausgang:** klarer Entscheid → `not_needed`/`classification_clear`; unklar ohne Anhang → `no_attachments`; unklar ohne zulässigen Anhang → `no_allowed_attachments`; unklar mit zulässigem Anhang und validiertem `ready`-Handoff → `completed`/`handoff_ready`/`auto_evaluated` mit sicheren `files[]`; validierter `blocked_on_required_attachment`-Handoff → `completed`/`still_ambiguous` (nie `supplementary`). Das staged Objekt trägt immer `used_for_classification: false` und `classifier_revision: null`.
7. **T06 Fail-closed:** Nur exakt erwartete kanonische Ausnahmen werden gefangen (kein `except Exception`; Programmierfehler bleiben fail-loud) und auf bounded `failed`-Envelopes abgebildet: `lock_unavailable` (fehlender/fremder Lock), `policy_blocked` (aktiver Inhalt/disallowed Extension, MIME-/Extension-Drift, getrackte Quarantäne/Preflight), `quota_exceeded`, `fetch_failed` (Identity-/Hash-Drift, Kollision/Inventar, Symlink-Escape), `extraction_failed` (terminaler Extraktionsstatus inkl. Timeout) und `handoff_invalid` (Builder-/Validator-Ablehnung). Jeder `failed`-Envelope trägt `authorization: "not_applicable"`, `files: []`, `used_for_classification: false`, `classifier_revision: null`, kein Handoff-Geschwister und keinen Exception-Text/Rohinhalt/absoluten Pfad. Kanonisch gültige, aber unvollständige erforderliche Evidenz (`corrupt_attachment`/`attachment_conversion_unavailable`) bleibt `required_for_decision`. Die `DraftManifest`-Installation erfolgt in MD-E2 (T01, §3.2), nicht in MD-E1.


---

### 3.2 Draft-Integration und einmalige Neuklassifikation (`attachment_reclassification`, FR-15/MD-E2-T01/T02/T03/T04)

Implementiert in [`scripts/core/attachment_reclassification.py`](../../scripts/core/attachment_reclassification.py)
und aufgerufen aus [`scripts/core/modes/draft.py`](../../scripts/core/modes/draft.py) **nach** der
bestehenden Preview-/Body-/Full-Read-Klassifikation und **vor** `add_draft_contract` (der
Review-Hash bindet die installierte Auswertung):

```
[DraftManifest-Items + Quell-Mails] ──► evaluate_attachments?
        │ nein ──────────────────────► skipped/evaluation_disabled (false/null)
        │ ja, je Item:
        ▼
   [decision_triggers_evaluation?] ──nein──► not_needed/classification_clear (kein Rohabruf)
        │ ja (autoritativer MD-E1-Trigger)
        ▼
   [Identität/Quelle paaren] ──Fehler──► failed/handoff_invalid (Bindungsfehler, false/null)
        ▼
   [Roh-MIME-Abruf] ──Fehler──► failed/fetch_failed (false/null)
        ▼
   [attachment_evaluate genau einmal; deterministic run_id je Nachricht]
        │ bounded Fehler/No-Op ──► staged Objekt (failed/not_needed/still_ambiguous; false/null)
        │ nicht-Mapping/ungültige Vocabulary ──► AttachmentReclassificationContractError (fail-loud)
        ▼ validierter ready-Handoff
   [validate_attachment_handoff gegen Identität/Entscheid/Inventar] ──Fehler──► failed/handoff_invalid
        ▼ konsumierte Hashes gebunden (unique, 64-Hex, == staged files)
   [classify_email(untrusted_external_text=prompt_content) genau einmal]
        │ weiter mehrdeutig ──► completed/still_ambiguous (auto_evaluated, files erhalten, false/null)
        │ nicht-Mapping ──► AttachmentReclassificationContractError (fail-loud)
        ▼ eindeutig
   [installiere completed/classification_clear/auto_evaluated, used_for_classification: true, 64-Hex-Revision]
```

1. Der Rohabruf und die MD-E1-Auswertung erfolgen ausschließlich für ein unklares Item; ein klares
   Item führt keinen Fetch, keine Auswertung und keine Neuklassifikation aus.
2. Der validierte Handoff bleibt gekapselt und wird genau einmal als getrenntes `untrusted_external`
   an die bestehenden Classifier-Regeln übergeben (keine neuen Zieltypen, keine Katalogerfindung).
3. Jedes Item erhält genau ein additives finales `attachment_evaluation`. `used_for_classification:
   true` und eine 64-Hex-Revision nur bei erfolgreicher, eindeutiger Neuklassifikation; sonst
   `false`/`null` (siehe [`objects.md`](objects.md) §6).
4. `--evaluate-attachments`/`--no-evaluate-attachments` sind gegenseitig exklusiv und nur für
   direktes `draft`/`inspect` gültig (`draft` default an, `inspect` default aus); `--pipeline` bleibt
   unverändert. MD-E2-T03 verdrahtet den opt-in `inspect`-Vorschlag (§3.3); mit **MD-E2-T04**
   ist die Paketabnahme über den hermetischen Akzeptanztest
   [`tests/test_batch_runner_mde2_acceptance.py`](../../tests/test_batch_runner_mde2_acceptance.py)
   abgeschlossen (**FR-15 geschlossen**): ein einziger realer Pfad Body/Full-Read → mehrdeutig →
   realer `text/plain`-Anhang → genau eine `untrusted_external`-Neuklassifikation →
   persistiertes Projekt-`DraftManifest` mit bounded `attachment_evaluation`
   (`used_for_classification: true`, 64-Hex-`classifier_revision` gebunden an Classifier-Regeln
   plus konsumierten Anhangs-Hash) bei null Mailbox-/Netzwerk- und null
   Execute-/Promote-/Export-/Filing-/Dispositions-/Katalog-/Cloud-Seiteneffekten.
5. **T02 fail-closed:** Identitäts-/Quellen-Pairing-Fehler sind Bindungsfehler (`handoff_invalid`).
   Der `ready`-Handoff wird vor der Klassifikation kanonisch revalidiert; manipulierte, fehlende,
   doppelte oder hash-abweichende Handoffs stoppen ohne Classifier-Aufruf. Fortbestehende
   Mehrdeutigkeit erhält `completed`/`still_ambiguous` mit `auto_evaluated` und sicheren `files[]`.
   Unerwartete Backend-/Programmiervertragsfehler schlagen fail-loud über
   `AttachmentReclassificationContractError` fehl, statt als bounded Policy-Outcome umetikettiert
   zu werden. Der deterministische, PII-freie Run-ID je Nachricht erreicht im zweiten Default-Lauf
   MD-E1 `already_fetched` ohne Doppel-Fetch (kein zweiter Cache/Index).

---

### 3.3 Opt-in `inspect`-Vorschlag (`inspect.py`, FR-15/MD-E2-T03)

[`scripts/core/modes/inspect.py`](../../scripts/core/modes/inspect.py) bleibt ohne
`evaluate_attachments`/`propose_manifest` rein lesend. `evaluate_attachments: true` impliziert
den top-level `manifest_proposal`: der Inspektor baut das Manifest über
`draft_manifest(ordered_emails, …, source_sink=…)` (die initiale Preview-/Body-/Full-Read-
Klassifikation schließt zuerst ab) und reicht die transienten effektiven Quellen an denselben
`install_draft_attachment_evaluations(...)`-Seam wie `draft` weiter. `propose_manifest: true`
ohne Auswertung installiert je Proposal-Item genau ein `skipped`/`evaluation_disabled`. Ein
gemischter Batch (klar/geklärt/weiterhin mehrdeutig/bounded failed) bleibt geordnet und
item-lokal; ein ausführbares Batch-Manifest entsteht nur bei explizitem `manifest_file`. Die
T01/T02-Semantik (genau eine Neuklassifikation je Item, `already_fetched`-Idempotenz,
Zero-Mutation, kein Rohinhalt/`prompt_content`/absoluter Pfad/Capability im Output) wird
unverändert geerbt. Mit **MD-E2-T04** ist die Paketabnahme abgeschlossen
(`tests/test_batch_runner_mde2_acceptance.py`); **FR-15 ist geschlossen**.

---

## 4. Die Attachment-Disposition & Sichere Bereinigung (MD-Q3)

Implementiert in [`scripts/core/attachment_disposition_log.py`](../../scripts/core/attachment_disposition_log.py) und der CLI [`scripts/mail_desk_attachment_disposition.py`](../../scripts/mail_desk_attachment_disposition.py):

```
┌────────────────────────────────┐
│   Quarantäneindex-Eintrag      │
└───────────────┬────────────────┘
                │
                ▼
┌────────────────────────────────┐       Lock-Prüfung & Verifizierbares Receipt
│  Record Disposition (append)   │──────► Request-Hash-Bindung (canonical_disposition_request_sha256)
└───────────────┬────────────────┘       Audit-Trail in attachment-disposition-log.jsonl
                │
       ┌────────┴────────┐
       ▼                 ▼
[Read-Only Report]   [Apply Discard (mutierend & zweiphasig)]
  - eligible           Verifizierbares Apply-Receipt (exakter Scope-Hash)
  - protected       ──► 1. Journal-Initialisierung (state: prepared)
  - invalid         ──► 2. Synchroner 10-Vorbedingungen-Pre-Unlink-Check
                    ──► 3. Physisches os.unlink (state: file_deleted)
                    ──► 4. Atomares .quarantine-inventory.json Update (state: inventory_updated)
                    ──► 5. Atomare Quarantäneindex-Entfernung (state: index_updated)
                    ──► 6. Journal-Finalisierung (state: completed)
```

### 4.1 Entscheidungserfassung (`record_disposition_entry`)
1. **Lock- & Schema-Prüfung:** Prüft Workspace-Lock (`require_workspace_lock`).
2. **Kanonische Request-Bindung:** Baut `build_disposition_request()` und verifiziert das übergebene `approval_receipt` gegen `canonical_disposition_request_sha256()`. Rohe Hashes ohne verifizierten Contract werden fail-closed abgewiesen.
3. **Index-Hash-Bindung:** Lädt den Quarantäneindex-Eintrag und validiert Identität des kanonischen Eintrags-Hashs (`canonical_index_entry_sha256`).
4. **Append-Only Write:** Schreibt deterministisch gebildeten Eintrag (`decision_id`) append-only mit `flush` und `os.fsync` in `attachment-disposition-log.jsonl`.
5. Der Quarantäneindex wird in dieser Phase bewusst nicht verändert, um den kanonischen Hash für Folgeschritte stabil zu halten.

### 4.2 Read-Only Reporting (`report_dispositions`)
* Rein lesende Inspektion von Index, Dispositionslog, physischer Disk und Inventaren.
* Klassifiziert jedes Quarantäne-Item disjunkt in:
  * `eligible`: Berechtigt für physische Löschung (gültige `discard`-Entscheidung, alle 10 Vorbedingungen erfüllt).
  * `protected`: Vor Löschung geschützt (Entscheidung `retain`, unvollständige `promote`-Ablage, fehlende Freigabe, aktive Sperre/Run).
  * `invalid`: Schemadefekt, Pfadtraversierung, Symlink/Reparse-Point oder Integritätsdrift.

### 4.3 Sichere Physische Bereinigung & Recovery Journal (`apply_discard`)
1. **Exklusiver Lock & Einzel-Scope:** Erfordert verbindlichen Workspace-Lock und explizite `attachment_id` (Bulk-Apply ist strikt verboten).
2. **Verifizierbares Apply-Receipt:** Rekonstruiert den exakten `ApplyRequest` und verifiziert das übergebene `apply_receipt` gegen `canonical_apply_request_sha256()`.
3. **Lineare monotone Zustandsmaschine im Discard-Journal:**
   $$\text{prepared (1)} \longrightarrow \text{file\_deleted (2)} \longrightarrow \text{inventory\_updated (3)} \longrightarrow \text{index\_updated (4)} \longrightarrow \text{completed (5)}$$
   - `prepared`: Etabliert den unveränderlichen Bindungseintrag im Journal (`attachment-discard-journal.json`) vor jeder Disk-Mutation.
   - `file_deleted`: Physisches `os.unlink` der Datei nach 10 Vorprüfungen (Pfad-Containment, Symlink-/0x400-Check, SHA-256, etc.).
   - `inventory_updated`: Aktualisiert `.quarantine-inventory.json` unter Verzeichnis-Lock (`_QuarantineInventoryLock`) via atomarem Sibling-Tempfile.
   - `index_updated`: Entfernt das Item atomar aus `attachment-quarantine-index.json`.
   - `completed`: Markiert den Eintrag im Journal als erfolgreich abgeschlossen (`status: "completed"`).
4. **Fehler-Resumability (Wiederanlauf bei Teilausfall):**
   - Tritt nach physischem `unlink` ein Fehler auf (z. B. Inventar-Disk-Fehler), wird `last_successful_state` **nicht** überschrieben, sondern bleibt auf `file_deleted`.
   - `record_journal_failure()` erfasst `status: "failed"`, `failure_stage: "inventory_update"` und strukturiertes `error` in Journal und History.
   - Der Quarantäneindex bleibt unberührt, damit die Item-Metadaten für die spätere Recovery erhalten bleiben.
   - Ein nachfolgender Aufruf von `apply_discard` mit demselben Receipt erkennt die fehlende Festplattendatei, verifiziert das Journal (`last_successful_state == "file_deleted"`), setzt an Stufe 3 an, aktualisiert das Inventar, entfernt den Indexeintrag und schließt den Vorgang sauber ab (`recovered: True`).
5. **Bereinigung bei bereits bereinigtem Index:**
   - Fehlt der Anhang im Quarantäneindex, wird der Vorgang gegen das Journal geprüft.
   - Ein Teilerfolgszustand (`last_successful_state == "index_updated"`) wird im Journal atomar zu `completed` weitergeführt.
   - Ein bereits abgeschlossener Eintrag wird idempotent bestätigt (`deleted_count: 0`).
   - Widersprüchliche Einträge (`state == "completed"` bei `status == "failed"`) werden fail-closed abgewiesen.

---

## 5. Der Read-Only Reconcile Flow

Implementiert in [`scripts/core/quarantine/quarantine_index.py`](../../scripts/core/quarantine/quarantine_index.py):

* **Ziel:** Vollständige Konsistenzprüfung zwischen Dateisystem, Inventaren und Index ohne jede Schreiboperation.
* **Ergebnisse:**
  * `consistent`: Alle Dateien auf Disk stimmen exakt mit Inventaren und Index überein.
  * `missing_review`: Quarantäne-Dateien existieren, wurden aber noch nicht indiziert oder freigegeben.
  * `drift`: Ein Feld (Hash, Größe, Pfad) weicht ab → Sofortiger Alarmstop (`AttachmentIndexDriftError`).

Hinweis (Referenzkorrektur 2026-09-24, FR-19/MD-RC1): dieser Abschnitt beschreibt die
Quarantäne-Reconciliation; der **Batch-Reconcile-Flow** (Recovery-Journal-Assessment,
read-only Report + optionaler Repair-Pfad über `scripts/core/modes/reconcile.py`) ist
separat — siehe die Modul-Zelle „Integrität & Reconcile" in der L2-Karte. Ein
Batch-Reconcile mit vollständig verifiziertem Satz (`status="completed"`) prunt
nach Issue #171 die konsumierten `batch-inspected.json`-Einträge über dieselbe
Message-ID-Bindung wie `execute`; ein `recovery_required`-Lauf ändert den Cache
nicht. `read_only`/„read-only" bezieht sich dabei ausschließlich auf die
Mailbox, nicht auf den lokalen Cache.

---

## 6. Himalaya Invocation Lifecycle

Implementiert in [`scripts/core/himalaya.py`](../../scripts/core/himalaya.py):

1. **Fail-Fast Bootstrap (`resolve_himalaya_invocation`):**
   - Wählt den Konfigurationspfad: expliziter `HIMALAYA_CONFIG`-Override (mit `expanduser`) oder, wenn nicht gesetzt, der plattformspezifische Default (`%APPDATA%\himalaya\config.toml` unter Windows, sonst `~/.config/himalaya/config.toml`).
   - Normalisiert **beide** Pfadquellen über `normalize_himalaya_config_path()` **vor** der Existenzprüfung; Windows-Laufwerkspfade werden dabei zum v1-Token (`C:\...` → `\\localhost\C$\...`). Relative Overrides bleiben unverändert.
   - Fehlt die Konfigurationsdatei → Sofortiger Abbruch mit Stopcode `himalaya_config_missing` (verhindert den interaktiven Setup-Wizard). Das umfasst auch den Fall, dass die vorausgesetzte lokale Admin-Freigabe `\\localhost\<drive>$` nicht erreichbar ist; v3 ändert nur die Schreibweise des `-c`-Tokens, nicht diesen Bootstrap-Check. Der Pre-Write-Expunge-Guard (`resolve_himalaya_profile_or_none()`) validiert bei fehlgeschlagenem normalisiertem Check den rohen, expandierten Pfad und hängt damit nicht an der Admin-Freigabe.
   - Fehlt die Binärdatei → Abbruch mit `himalaya_unavailable`.
2. **Kommando-Konstruktion (`build_himalaya_command`):**
   - Erzeugt tokenisierte Argumentliste ohne Shell (`shell=False`).
   - Wählt zuerst das Profil aus genau einer versionsfreien `himalaya --version`-Probe
     pro `(Executable, mtime, size)` (kurzer Timeout, kein `-c`/Account/Mailbox, nicht in
     `TransportStats`/`process_starts`): `1.2.x` → v1, `3.x` → v3; alles andere stoppt
     fail-closed vor jedem Mailbox-Kommando (`himalaya_version_unsupported`/`himalaya_unavailable`).
   - **Profilabhängiger `-c`-Token:** v1 erhält die byte-identische, normalisierte
     UNC-Admin-Share-Schreibweise; v3 erhält dieselbe Datei nativ — ein nativer
     Laufwerkspfad bleibt nativ, eine lokale Admin-Share-Angabe
     `\\localhost\<drive>$\<rest>` wird zu `<drive>:\<rest>` zurückgeführt
     (Host/Laufwerk case-insensitiv, slash-tolerant), ein echter Remote-UNC-Pfad
     bleibt unverändert. Der Token wird aus dem aufgelösten Pfad abgeleitet;
     `HIMALAYA_CONFIG` wird im Builder nicht erneut gelesen.
   - v1: fügt Account-Parameter `-a <account>` an vordefinierter Position ein und behält die
     byte-identische Legacy-argv. v3: `translate_v3_arguments` bildet dieselbe logische Anfrage
     auf die dokumentierte v3-argv ab (`--json`, `mailbox list`, `envelope list/search -m`,
     `message read --json`/`--raw`, `message add --mailbox --flag draft` ohne `--json`,
     `message copy -f/-t`, `message move -f/-t`, `message delete -m`,
     `flag add --flag <flag> -m` sowie die eng begrenzten `imap raw CAPABILITY`,
     `imap store` und `SELECT "<folder>"` + `UID EXPUNGE <uid-set>`-Formen) und
     platziert das globale `-a` nach `-c` und vor dem Subkommando;
     `folder expunge`/`imap expunge` bleiben begrenzt verweigert
     (`imap expunge <MAILBOX>` ist IMAP-only und mailbox-weit), `envelope thread`
     wird auf die Liste abgebildet (§47).
3. **Ausführung mit Timeout:**
   - Führt den Subprozess aus; bei Überschreiten des Timeouts erfolgt sofortiger harter Abbruch ohne Retries (`himalaya_timeout`) mit den Details `timeout_seconds`, `duration_ms` und den Längen `stdout_chars`/`stderr_chars` der Partial-Pipes (`None` = 0); ein vollständiges v3-Fehlerobjekt auf Partial-stdout liefert zusätzlich begrenzte Fehlerdetails, keinen Rohinhalt. Der Vorrang von `stats.blocked_error` bleibt unverändert.
   - **v3-Fehlerkanal:** Bei Non-Zero unter dem v3-Profil parst der Adapter höchstens 64 KiB von `stdout` als JSON-Objekt und übernimmt nur die whitespace-kollabierten, auf 500 Zeichen begrenzten Werte `details["himalaya_error_code"]`/`details["himalaya_error_message"]` plus `details["exit_code"]`; Meldung und Transient-Klassifikation nutzen `code: error`, stderr bleibt der Fallback. Ungültiges, übergroßes oder nicht-objektförmiges stdout wird ignoriert; rohes stdout/stderr, `sources`/`backtrace`, Mail- und Konfigurationsinhalt werden nie gespeichert. v1 parst stdout nicht und behält `Himalaya failed: <stderr>` mit leeren `details`. Trifft der so gewonnene v3-Fehlertext eines der bestehenden Transient-Token, greift für Nicht-Payload-Kommandos der unveränderte Transient-Retry/Backoff; Payload-Kommandos (APPEND) bleiben genau ein Versuch.
   - **Optionaler binärer Payload-Seam (Issue #11):** `run_himalaya(..., stdin_bytes=<bytes>)` validiert den Puffer strict als UTF-8 **vor** Executable-/Config-Auflösung und Subprozess (ungültige Bytes → begrenzter `ValueError` ohne Payload-Inhalt; sonst würde Himalaya 1.2.0 an `lines().map_while(Result::ok)` still abschneiden), verlangt bei gesetztem Payload genau ein explizites `-o plain` (sonst `ValueError`), schreibt exakte Bytes in die stdin-Pipe (`subprocess.run(input=...)`, kein `text=True`, keine Newline-Transformation) und führt Payload-Kommandos genau einmal aus (kein APPEND-Retry). Der deklarierte v1-Kompensator (`stdin_v1_terminator`) wird unter dem v3-Profil byte-exakt entfernt, weil v3 `message add` stdin „as given" speichert; v1 bleibt unverändert. `OSError` (Start **oder** Kommunikation) wird auf **beiden** Pfaden als `himalaya_launch_failed` klassifiziert — Wortlaut „outcome may be unknown, not retried" —, `BrokenPipeError` als `himalaya_stdin_failed`, jeweils ohne Payload-Leak. Ohne Payload bleiben `stdin=DEVNULL`, `text=True` sowie Timeout-/Retry-Defaults unverändert.

### 6.1 Ungesendete Draft-Operationen (Client, ohne Approval-Gate)

Implementiert in [`scripts/core/drafts.py`](../../scripts/core/drafts.py) und verdrahtet im
JSON-Manifest-Client ([`scripts/mail_desk_himalaya_client.py`](../../scripts/mail_desk_himalaya_client.py),
Aktionen `save_draft`/`delete_draft`/`replace_draft`). Der Ablauf ist standalone: kein
Batch-Modus, kein Approval-Gate, kein SMTP-/`send`-Schritt; das Batch-Recovery-Journal
bleibt unberührt.

1. **Zielordner auflösen (`resolve_drafts_folder`):**
   - `folder list -o json` lesen (führende Log-Zeile wird toleriert); Fehler beim
     Listing enden fail-loud als `drafts_folder_unresolved`.
   - Kette: RFC-6154-`\Drafts`-Attribut → konventioneller Name `Drafts` → GroupWise
     `Work In Progress`. Ist nichts davon vorhanden, bricht die Operation begrenzt ab;
     es gibt keinen hartkodierten Ordnernamen als stillen Fallback. Ein explizites
     `-f/--folder` überspringt die Auflösung vollständig.
2. **Entwurf anlegen (`save_draft`, Issue #11):** `build_draft_message` erzeugt den
   rohen RFC-822-Text (SMTPUTF8, CRLF, keine RFC-2047-Kodierung, Body als UTF-8).
   Seine exakten UTF-8-Bytes gehen über die **binäre stdin-Pipe** von
   `message save -o plain -f <folder>` (IMAP APPEND) — nie als argv-Literal, weil
   Himalaya 1.2.0 im Nicht-TTY-/Nicht-JSON-Modus nur stdin liest (`lines()` +
   CRLF-Join, finaler Zeilenabschluss entfällt) und ein großes argv-Argument
   zusätzlich am Windows-Limit (`WinError 206`) scheitert. *Jede* Größe nutzt
   stdin (Schwelle 0, kein Größen-Split); ein Transport-CRLF kompensiert die
   `lines()`-Normalisierung, `-o plain` verhindert den JSON-Bypass. Ein
   APPEND-Fehler endet klassifiziert (`draft_save_failed`) ohne Verifikation,
   ohne Journal-Eintrag, ohne argv-Fallback und ohne Wiederholung. Danach wird der
   neue Entwurf über den kanonischen `verify_in_target_folder`-Seam wiedergefunden;
   scheitert das, endet der Lauf als `draft_verification_failed` statt als
   scheinbarer Erfolg. Ergebnis: `{envelope_id, folder, subject, to, date}`.
3. **Entwurf löschen (`delete_draft`, ohne UID MOVE):** Unter v1 setzt
   `flag add deleted <id> -f <folder>` `\Deleted` direkt am Envelope, und
   `folder expunge <folder>` entfernt die markierte Nachricht. `message delete`
   wird bewusst nicht verwendet, weil es eine Nachricht außerhalb des Trash-Ordners
   in den Trash verschiebt (UID MOVE). Unter dem aufgelösten v3-Profil löst die
   Operation das Profil über dieselbe begrenzte, gecachte `--version`-Probe wie
   der Builder (keine Mailbox-Aktion) und probt danach explizit die Serverfähigkeit
   über das begrenzte `imap raw CAPABILITY` (gecacht pro aufgelöster
   Installation/Profil/Account). Fehlt das **UIDPLUS**-Token oder ist die Antwort
   unbekannt/fehlerhaft, bricht sie **vor jedem Write** mit
   `expunge_uidplus_unsupported` ab (kein Move-to-Trash, kein mailbox-weites
   Expunge). Mit UIDPLUS listet der Preflight den Ordner (Ziel vorhanden, kein
   fremdes `\Deleted`), genau ein begrenztes `imap store` setzt `\Deleted` nur auf
   die Ziel-UID, ein Post-Store-Listing verifiziert ausschließlich die Zielmarkierung,
   ein begrenztes `imap raw`-Skript `SELECT "<folder>"` + `UID EXPUNGE <uid-set>`
   entfernt nur das Ziel, und ein Post-Expunge-Listing bestätigt Ziel weg/alle
   anderen intakt; jede Abweichung bricht ohne weiteren Write mit
   `expunge_selection_failed` ab. Unbekannte/nicht startbare Versionen stoppen
   ebenso fail-closed.
4. **Entwurf ersetzen (`replace_draft`):** neu zuerst (`message save`), alt danach
   (v1 `flag add deleted` + `folder expunge`; v3 selektiver `imap store` +
   `imap raw` `UID EXPUNGE`-Pfad). Mit Journal wird der Eintrag mit beiden
   Envelope-IDs **vor** dem Löschschritt geschrieben, sodass das Crash-Fenster
   dazwischen reconcile-sichtbar ist: beide Entwürfe sind sichtbar, weil der neue
   bereits durabel angehängt ist. Einziges Restfenster bleibt ein Crash nach dem
   APPEND, aber vor dem Journal-Schreibvorgang (angehängter Entwurf ohne Eintrag).
   Unter v3 prüft der Start des Replace die UIDPLUS-Capability **vor** jedem
   Ersatz-APPEND; ohne UIDPLUS bricht er mit `expunge_uidplus_unsupported` ab,
   sodass kein Ersatzentwurf angehängt wird.
5. **Journal:** Jede Operation schreibt atomar einen Eintrag in
   `data/mail-desk/draft-journal.json` (Schema 1, siehe [`objects.md`](objects.md) §5.4):
   `envelope_id`, `folder`, `subject`, `to`, `date`, `action`, beim Ersetzen zusätzlich
   `old_envelope_id` und `crash_window`. Ein unlesbares Journal endet fail-loud
   (`draft_journal_corrupted`).

#### 6.1a Entwurf mit Dateianhängen (Issue #18)

Erweitert `save_draft`/`replace_draft` in [`scripts/core/drafts.py`](../../scripts/core/drafts.py);
Validierung, sicheres Lesen, Bindung und Rücklesen in
[`scripts/core/draft_attachments.py`](../../scripts/core/draft_attachments.py). Kein zweiter
Transport: dieselbe binäre stdin-Pipe, genau ein APPEND, nie wiederholt. Anhangsmodus =
nicht-leere `attachments` (save) bzw. eine ausdrücklich übergebene Liste inkl. `[]` (replace).

1. **Bindung (vor jedem Dateizugriff):** `workspace_root` + Journal (`<root>/data/mail-desk`),
   echte Lease über den geteilten Guard (`allow_legacy=False`, `draft_lock_missing`), im Workspace
   gebundener, nicht-`null` Account (`draft_binding_failed`).
2. **Dateien lesen (`load_attachments`):** höchstens 5; Pfad nur in den vier Zonen (ohne
   `data/mail-desk/`); Kette ab Workspace-Wurzel ohne Symlink/Junction (`lstat`); `open` →
   `fstat`-Identität == `lstat`-Identität **vor** dem ersten Byte, `realpath` in Zone, Lesen
   bis `min(Größe, 3 MiB)+1`, Nachprüfung. Verstoß → `attachment_*` (inhaltsfrei).
3. **Bauen:** `build_draft_message(attachments=…)` → `multipart/mixed`, Base64, Header-/Message-ID-
   Validierung; serialisierte Länge ≤ 10 MiB, sonst `message_too_large` vor jedem Mailbox-Schreiben.
4. **Ziel:** Drafts-Ordner (6.1 Schritt 1) erst nach den lokalen Prüfungen; Replace liest zusätzlich den
   alten Entwurf begrenzt (`message export`) und bestätigt dessen Message-ID.
5. **Eindeutigkeit vorab:** die neue Message-ID darf im Ordner nicht vorkommen.
   `find_envelopes_by_message_id` liest die `Message-ID` **jeder** Envelope (kein Betreff-Shortcut)
   innerhalb von 50 Header-Lesungen, vor dem APPEND mit Reserve 1 (≤ 49 vorhandene); mehr Envelopes,
   ein nicht lesbarer Header oder mehrere `Message-ID`-Header einer Mail → unvollständig →
   `draft_message_id_not_unique` (fail-closed).
6. **Journal `append_started`**, dann **ein** APPEND. Eindeutiger Fehler → `append_failed`
   (`draft_save_failed`); unklarer Ausgang (Timeout, transient, Launch, Pipe, fremde Exception) →
   `append_outcome_unknown` (`draft_append_outcome_unknown`). Ursachen werden nicht verkettet.
7. **Rücklesen:** genau **eine** Envelope zur Message-ID (erschöpfend, s. 5), `message export`
   (CLI exportiert zuerst vollständig auf die Platte; Python lädt über ein reguläres Handle mit
   Identitäts-/Wachstumsprüfung höchstens 12 MiB + 1 Byte), semantischer Vergleich: keine
   Parser-Defekte, keine doppelten Identitäts-/Empfänger-Header, Message-ID/Subject/To/Date exakt,
   Cc/From nur wenn beabsichtigt, kein Bcc/Sender/Reply-To/Resent-*, flache Struktur, Text,
   Anhangsanzahl, Name, MIME, Disposition, dekodierte Länge + SHA-256; sonst `appended_unverified` +
   `draft_verification_failed`, alter Entwurf unberührt.
8. **Replace-Ende:** Journal-Item + `replace_old_pending_delete`; alten Entwurf per Message-ID neu
   auflösen (genau eine Treffer-Envelope → `delete_draft`; keine → `old_draft_not_found`; mehrdeutig/
   Fehler → `draft_replace_old_not_deleted` mit neuem Envelope).
9. **Auslassung:** `replace_draft` ohne Anhangsliste liest den alten Entwurf zuerst (Message-ID
   eindeutig, keine Parser-Defekte); Anhänge/Nicht-Body-Teile → `draft_replace_would_drop_attachments`,
   unlesbar/defekt/mehrdeutig → `draft_old_unreadable`; ohne Journal → `draft_binding_failed`. Danach
   läuft derselbe Ablauf 5–8 wie bei expliziter Liste (kein Legacy-Header-Verify, kein Delete per
   alter Envelope-ID).
10. **Größe:** die 10-MiB-Grenze der vollständig serialisierten Mail gilt immer (auch 0 Anhänge,
    `[]`-Save/-Replace), vor jedem APPEND.

#### 6.1b Raw-EML-Import (Issue #18, zweite Lieferung)

`save_raw_draft` in [`scripts/core/drafts.py`](../../scripts/core/drafts.py), Profil und Dateileser in
[`scripts/core/draft_raw_eml.py`](../../scripts/core/draft_raw_eml.py) (Leser gemeinsam mit den Anhängen:
`draft_attachments.read_zone_file`). Kein zweiter Schreibpfad: Schritte 5-7 sind derselbe
`_append_and_verify`-Kern wie in 6.1a, nur der Vergleich im Rücklesen ist
`compare_stored_raw`. Eingang CLI `save-raw-draft --eml`, Manifest `save_raw_draft`.

1. **Bindung (vor jedem Dateizugriff):** wie 6.1a Schritt 1 (`bind_attachment_mode`: Workspace-Wurzel,
   Journal, echte Lease, gebundener Account; `draft_binding_failed` / `draft_lock_missing`).
2. **Pfad und Lesen (`load_raw_eml`):** `validate_zone_path` (vier Zonen, nicht `data/mail-desk/`),
   Endung `.eml` (`raw_eml_extension_invalid`), dann `read_zone_file` mit Grenze 10 MiB aus `fstat`
   (Link-/Junction-Abweisung, Handle-Identität vor dem ersten Byte, Wachstumsprobe,
   Nachprüfung); Fehler `raw_eml_*` (`path_invalid`, `path_forbidden`, `unreadable`, `link_refused`,
   `not_regular_file`, `changed`, `empty`, `too_large`).
3. **Profilprüfung (`validate_raw_eml`, rein, ohne Dateisystem/Mailbox):** UTF-8 / NUL / einzelnes CR /
   Zeilenlänge, Normalisierung zu CRLF (+ ein abschließendes CRLF) mit erneuter 10-MiB-Prüfung
   (`raw_eml_message_too_large`), strikter Header-Block, genau eine gültige Message-ID, `To` als
   RFC-5322-Adressliste (`raw_eml_address_invalid`; Kommas in Anführungszeichen und Kommentaren trennen
   nichts, leere Elemente werden abgewiesen; Unicode-Whitespace ist nur innerhalb von Kommentaren und
   Anzeigenamen in Anführungszeichen erlaubt, sonst abgewiesen; eine leere Gruppe mit nachfolgendem
   Leerraum/Kommentar bleibt wegen des Fehlers von Python 3.12 in `email.headerregistry` fail-closed abgewiesen), `Date`
   als RFC-5322-`date-time` mit ASCII-Ziffern (`raw_eml_date_invalid`), Singleton-Header und jedes
   `Content-*` höchstens einmal, MIME-Version, `Content-Type`/`Content-Disposition`/`Content-Transfer-Encoding`
   der Nachricht von einem eigenen strengen RFC 2045/RFC 2231-Parser gelesen (`raw_eml_mime_invalid`), Struktur
   `text/plain` | flaches `multipart/mixed`; bei `multipart/mixed` läuft die **strenge, begrenzte Sicht zuerst**
   (vor der tolerant parsenden Standardbibliothek): Boundary aus dem strengen Parameter, Zählen der
   Delimiter mit hartem Stopp beim 65. (`raw_eml_part_count_exceeded`, höchstens 64 MIME-Teile, bevor ein
   Teil-Header geparst wird), Header-Block **jedes** Teils strikt zerlegt (`raw_eml_part_header_invalid`:
   Feldsyntax, Steuerzeichen, Feldgrenzen, doppelte oder widersprüchliche `Content-*`/`MIME-Version`) und
   seine MIME-Werte streng gelesen; erst dann ruft die Standardbibliothek die Teile ab, und beide Sichten
   müssen übereinstimmen (Content-Type, Boundary, Dateiname, Teilezahl). Parameterposition: `name` nur im
   `Content-Type`, `filename` nur in der `Content-Disposition`, überall (Text und `multipart/mixed`-Container
   tragen beides in keiner Position, Anhänge nur kanonisch). Der Text darf nicht
   `attachment` sein und keinen `name`/`filename` tragen; Anhänge brauchen `attachment` mit `filename`
   (und gleichem `name`, falls vorhanden). Danach Parser-Defekte,
   Anhänge (streng Base64, höchstens 5 mal 3 MiB, gültige eindeutige Namen). Ergebnis
   `PreparedRawEml` (normalisierte Bytes, Message-ID, Datum, Anhänge, Summary, SHA-256 von Quelle
   und Normalform). Jeder Fehler endet **vor** jedem Mailbox-Kontakt und jedem Journal-Eintrag.
4. **Ziel:** Drafts-Ordner (6.1 Schritt 1) oder explizit `--folder`/`folder`.
5. **Eindeutigkeit vorab, Journal `append_started`, ein APPEND:** wie 6.1a Schritte 5-6; der
   Journal-Eintrag trägt zusätzlich `source_path`, `source_sha256`, `normalized_sha256`,
   `source_line_endings`. Nutzlast = normalisierte Mail + das eine Transport-CRLF; Himalayas
   `lines()`/CRLF-Join-Normalisierung stellt exakt die normalisierte Mail her.
6. **Rücklesen:** genau eine Envelope zur Message-ID, `message export`; `compare_stored_raw` validiert die
   gespeicherte Mail mit demselben Profil und vergleicht die Summary (Struktur, Header-Folge je Name,
   `header_order`, Teil-Header-Werte jedes MIME-Teils (`part[n]:header:<name>`, `part[n]:header_order`),
   Text samt abschließenden Zeilenumbrüchen, Anhangsanzahl, Name/Typ/Größe/SHA-256); sonst `appended_unverified` und
   `draft_verification_failed`.
7. **Ende:** `saved_verified` plus Draft-Journal-Item (`action = save_raw_draft`); Ergebnis wie ein
   Builder-Entwurf plus `source`. Kein Replace für Rohmails.

Zustandsautomat: wie 6.1a, ohne die Replace-Zustände (`replace_old_pending_delete`, `old_delete_failed`,
`replaced`).

#### 6.1c Draft-Pfad Issue #100: MIME-Compiler, Reply/Forward, Guard, Idempotenz, Dry-Run & Liste

Der gemeinsame Compiler [`scripts/core/mime.py`](../../scripts/core/mime.py) (`build_message`)
bedient `save_draft`, `save_reply_draft` und `save_forward_draft`; der
Legacy-Modus von `build_draft_message` bleibt byte-identisch.

1. **Quelle & Threading:** `save_reply_draft`/`save_forward_draft` parsen
   `<folder>/<envelope-id>` (hierarchischer Ordner via `rsplit("/")`; ungültige
   Spezifikation → `draft_source_invalid` vor jedem Write), lesen die Quelle über
   den bestehenden Rohe-Exportpfad (exakte `Message-ID` bleibt `raw_message_id`).
   Reply leitet `To` aus Reply-To/From und `Cc` gefiltert/dedupliziert ab,
   bewahrt `Re:`/`AW:` (sonst `Re:`), setzt `In-Reply-To` exakt auf die rohe
   Quell-ID und `References` auf die deduplizierte Quellkette plus Quell-ID;
   Forward setzt `Fwd:`/bewahrt Präfix, keinen Threading-Header und den Block
   `Weitergeleitete Nachricht`. Beide halten den neuen Text oben und einen
   deterministischen Originalblock (`From:`/`Date:`/`To:`/`Subject:`/Text).
2. **Compiler:** Threading-Header werden explizit als ASCII-Literale geschrieben
   (nie RFC 2047, exakte Groß-/Kleinschreibung/`<...>`), Nicht-ASCII-Betreff und
   Anzeigenamen RFC 2047 kodiert; Anhänge Base64/`attachment` mit den bestehenden
   5/3-MiB/10-MiB-Grenzen; `From` kommt ohne `from_addr` aus der gebundenen
   Account-Config (`resolve_himalaya_account_email`).
3. **Guard & Idempotenz:** `save_draft` unterstützt `--cc`, `--bcc`,
   `--in-reply-to`, `--references`, `--allow-unthreaded` und
   `--idempotency-key`. Ein `Re:`/`AW:`-Betreff ohne Threading-Header bricht vor
   jedem Write mit `draft_unthreaded_reply_refused` ab; der explizite Override
   setzt `unthreaded_override=true`. Ein Idempotenzschlüssel persistiert
   Fingerabdruck/Status (`pending`/`verified`/`unverified`) im Draft-Journal:
   gleicher Schlüssel + gleiche Nutzlast liefert den verifizierten Entwurf ohne
   zweiten APPEND, abweichende Nutzlast → `draft_idempotency_conflict`, nicht
   verifizierter Vorzustand → `draft_idempotency_state_ambiguous`.
4. **Read-only Oberflächen:** `validate_raw_draft` (`validate-raw-draft --eml`)
   ist ein reiner Dry-run über `draft_raw_eml.load_raw_eml` mit begrenzter
   Zonenpfad-Auflösung (null Mailbox-Kommandos, null Journal-/Datei-Writes,
   strukturierter Erfolg/Fehler). `list_drafts` (`list-drafts`) liest den
   Drafts-Ordner ohne Mutation und liefert Betreff/To/Datum sowie Anhang-Inventar
   (Dateiname, MIME-Typ, SHA-256) samt roher/normalisierter Message-ID.
5. **Message-ID-Suche:** `find_envelopes_by_message_id` beendet bei bereits
   unvollständiger v1-Listung sofort ohne sequenzielle Header-Reads; unter v3
   nutzt es die serverseitige strukturierte Suche `envelope search
   mid:<normalized>` (fail-closed `HimalayaInvocationError`, kein Rückfall auf
   unbegrenztes Listing). `verify_in_target_folder` verwendet denselben
   Suchpfad unter v3; der v3-Read liefert `raw_message_id` exakt neben
   normalisierter `message_id`.

### 6.2 Gebundene Draft-Diagnose (Issue #19, opt-in, Default aus)

Implementiert in [`scripts/core/diagnostics.py`](../../scripts/core/diagnostics.py)
und im JSON-Manifest-Client als Subcommand `diagnose-draft`. Der Lifecycle ist
strikt sequenziell und fail-closed:

1. **Opt-in-Gate:** ohne `opt_in=True` (Code *und* Request) kein lokaler Write und
   kein Prozess.
2. **Request-Shape:** geschlossener, versionierter `DiagnosticRequest`; genau
   `save_draft`, portabler `workspace_id`, keine Account-Overrides.
3. **Review-Input:** separater `DiagnosticReviewReceipt`, hashgebunden an den
   exakten kanonischen Request (Workspace/Account/Folder/Operation); Drift →
   `diagnostic_approval_drift`.
4. **Preflight (read-only, vor dem Marker):** Account read-only über
   `readiness.bind_workspace_account` gegen `.agents/mail-desk-backend.json`
   (Account explizit und nicht-null, exakte Übereinstimmung; Drift →
   `diagnostic_workspace_binding_failed`); Workspace-Identität
   (`<root>/data/mail-desk`, `workspace_id`==Rootname, keine Link-/Junction-
   Vorfahren); Timeout-Validierung; Draft-Bau inkl. Header-Injektions-Abweisung;
   strikte UTF-8-Validierung des Payloads; Config-/Executable-Auflösung. Ein
   fehlgeschlagener Preflight verbraucht **keinen** Versuch.
5. **Lock:** shared `workspace_lock_guard` in place mit `allow_legacy=False`
   (begrenzter vertrauenswürdiger Root; kein `sys.modules`-Vertrauen); Lease/
   Conversation aus Argument oder `WORKSPACE_LOCK_LEASE_ID`/
   `WORKSPACE_LOCK_CONVERSATION_ID`; fehlend/fremd → `diagnostic_lock_unavailable`.
6. **Einmal-Marker:** atomarer `O_CREAT|O_EXCL`-Marker unter
   `data/mail-desk/diagnostics/attempts/<request_hash>.json` **vor** dem ersten
   Prozess; Replay → `diagnostic_replay_refused`.
7. **Genau ein Kindprozess über `run_himalaya`:** der Payload-Seam erhält den
   keyword-only `diagnostic_capture` (Default `None` = unverändert) und startet
   genau ein `message save -o plain -f <reviewter Ordner>` mit festem Kindfilter
   und Popen-Nebendrain (kein `communicate`, begrenzter Speicher); stdout/stderr
   gleichzeitig, stdin in eigenem Thread mit Write-All-Schleife (kein Deadlock,
   keine Kurzschreib-Verluste). Kein `folder list`, keine Verifikation, kein
   Retry, kein Fallback, keine Aufräumprozesse.
8. **Parser & Evidenz:** der begrenzte `BoundedTraceParser` (Cap 64 KiB / 128
   sichere Events) emittiert nur feste Kinds plus begrenzte Zählwerte; die
   Continuation-Warnung wird positiv **nur** als vollständiges 3-Zeilen-Record
   erkannt (Roh-Signatur im Serverinhalt ergibt keinen Event; Cap zählt nur
   klassifizierte Events). Geteilte Puffer/Flags laufen unter einem Lock; nach
   **einem** begrenzten Cleanup-Budget (~5 s) wird eingefroren. stderr-/stdout-
   Überlauf, Reader-Fehler, Timeout, `cleanup_incomplete` oder unbekannter Exit
   setzen `child_reaped` nur bei echtem Reap und enden
   `diagnostic_append_outcome_unknown` (nur ein realer Nicht-Null-Exit ist
   `failed`). Strukturierte Evidenz unter `data/mail-desk/diagnostics/evidence/`
   ohne Mailfelder/Zugangsdaten/Pfade; der kanonische Erfolgs-Envelope bleibt
   unverändert (roher Kind-stdout wird **nicht** durchgereicht).

Details: L2-§35 und [`objects.md`](objects.md) §5.6.

---

## 7. Lokale Injection-Barrier (Issue #62)

Vorgeschalteter, rein lokaler Pre-Filter für Body/Preview, Header und
Anhangsmetadaten in `inspect`, `draft` und `pipeline`; kein Netzwerk, kein
Modell, keine Mailbox-Mutation. Die bestehenden Review-/Lock-/Write-Gates
bleiben unverändert.

1. **Policy:** `load_injection_policy(workspace_root)` liest optional
   `memory/references/mail-desk/injection-barrier.json` (Schema 1) streng und
   ausschließlich additiv; fehlt sie, gelten die Bundle-Defaults.
2. **Assess:** `assess_email(...)` scannt die Felder, fencet den Preview mit
   `<untrusted_mail_content fence_version="1" sha256="…">` und stuft
   `medium`/`high` als quarantänisiert ein.
3. **Evidence:** `write_quarantine_evidence(...)` schreibt unter
   `data/mail-desk/injection-quarantine/<id>/` den write-once `record.json`,
   die write-once `fenced.txt` und eine append-only `observations.jsonl`; der
   globale `index.jsonl` wird append-only ergänzt. Derselbe `message_key`
   ergibt dieselbe ID, Wiederholung nur neue Beobachtungen.
4. **Manifest/Proposal:** `draft`/`pipeline` schließen geflaggte Mails aus und
   hängen vor `add_draft_contract` den hash-gebundenen
   `injection_barrier`-Block an. `inspect` fencet die Ausgabe, schreibt die
   Evidence und hält ein optionales Proposal frei von geflaggten Items;
   `inspect` bleibt mailbox-read-only.
5. **Gate:** `validate_execute_contract(...)` stoppt jeden vorhandenen,
   malformed oder nicht-leeren Block mit `injection_quarantine_present`, bevor
   `execute`/`sign_manifest`/CLI-Wrapper/`dossier_apply` eine Mutation beginnen.
   `draft`/`pipeline` liefern `ok: false`, `status: "quarantined"`; die CLI
   meldet `state: "Quarantined"`, `error.type: "InjectionQuarantine"`, Exit 1.
6. **Mensch:** Quarantäne auflösen und neu draften; kein Auto-Bypass, kein
   `allow_fewer`-Schlupfloch, kein `inbox_zero`.

`classifier.py`/Matching bleiben durch diese Barrier unangetastet
(`classifier_revision` rotiert durch die Barrier nicht; die separate
Issue-#63-Regeländerung rotiert sie, siehe L2-§8). Details: L2-§39,
[`objects.md`](objects.md) §7, [`effects.md`](effects.md) §7.

## 8. Kontext-Konsultation und Post-Batch-Synthese (Issue #64)

Der Runner schreibt keine Wissensdateien; die Post-Batch-Synthese ist LLM-/
Agentenarbeit nach dem freigegebenen `synthesis_handoff`. Der kanonische Vertrag
steht in [`references/synthesis.md`](../../references/synthesis.md) (Telemetrie,
Syntheseziele, Handoff, Completion-Gate, Konsultation); `references/batch-runner.md`
behält die operativen Envelopes und verweist dorthin. Mailinhalt bleibt untrusted
data; keine Cloud-/Task-Mutation.

```text
draft / inspect (nach Klassifikation)
  └─ context_consultation.add_context_consultation_metadata(items, workspace_root)
        └─ decision.artifact_candidates.events / .cloud_storage   (≤ 3, read-only, beratend)
execute ─► verify / reconcile ─► completion_report + synthesis_handoff (pending)
                                      │
                                      ▼
   Consult (je berührtem/kandidierendem Projekt/Topic, feste Reihenfolge)
     1. Event-Dossier        Projekt: events/<slug>/index.md (Ablage = Deklaration)
                             Topic: subtopics[].events[] + exakte reference_md
     2. Subtopic-Notiz / Steuerdatei  (spezifischste kanonische Datei gewinnt)
     3. Cloud-Atlas          cloud_sync-Maps Projekt/Topic/Subtopic (kein Sync)
                                      │
                                      ▼
   Write-Entscheid ─► kanonische Datei (Single Home) ─► Evidenz-Anker (Message-ID)
                                      │
                                      ▼
   Bericht je Kontext: context, canonical_file, message_ids, outcome, reason
```

1. **Consult:** Owner/Scope ausschließlich aus `projects.json`/`topics.json`;
   konsultiert werden nur kanonisch deklarierte Pfade. Bei Projekten ist die
   `events/<slug>/index.md`-Ablage die Deklaration, bei Topics/Subtopics nur
   `subtopics[].events[]`; fehlende, nichtkanonische oder (bei Topics) nicht
   katalogisierte Dossiers sowie nicht deklarierte Cloud-Ressourcen ⇒
   `review_required`, nie still gebunden oder angelegt
   (`event-documentation` bleibt Owner der Erstellung).
2. **Write-Entscheid:** neue substanzielle Erkenntnis (Vorgaben, Verfahren, Termine,
   Vereinbarungen, Rollen, Entscheidungen, Deliverables, Risiken) ändert den
   Fachtext; reine Bestätigung erhält nur den Evidenz-Anker; ohne Befund `noop`.
3. **Single Home:** Event-Dossier > Subtopic-Spezialnotiz > Operations-/Projekt-/
   Topic-Steuerdatei; Eltern-`index.md` verweist nur; keine Doppelpflege über
   Geschwister-Subtopics. Konflikte mit menschlichem Text ⇒ `review_required`.
4. **Bericht:** Review-/Run-Evidenz, kein kanonischer Wissensort und keine
   zusätzliche Fachdatei unter `memory/references/`; ohne Konsultationsnachweis je
   Kontext ist die Synthese unvollständig.

Stopbedingungen: fehlende Kataloge, mehrdeutiges Ziel, nichtkanonischer Pfad,
fehlendes Dossier, doppelte Event-IDs, nicht deklarierte Cloud-Ressource.
Details: L2-§40, [`objects.md`](objects.md) §8, [`effects.md`](effects.md) §8.

## 9. Sent-Items-Handoff für die Synthese (Issue #88)

`sync-sent` bleibt ein lesender Mailbox-Zugriff mit lokalen Schreibzugriffen; neu ist, dass es die **neuen**
Sent Items (gegenüber dem vorherigen Indexstand) als Handoff für eine nachgelagerte Synthese bereitstellt.
Es gibt keine Synthese-, LLM- oder Katalog-Logik im Bundle; der Consumer entscheidet über Promotion.

```text
sync-sent
  ├─ 1. Datumsfenster lesen (Watermark-Fenster, keine Schreibzugriffe)  ─► Kandidaten (Index-neu, Cc, Thread-Header)
  ├─ 2. Ledger + vorhandenes Handoff laden und voll validieren
  │      (ungültig ⇒ ledger_invalid/handoff_invalid; fremdes Konto ⇒ handoff_invalid; Stopp)
  │      konsumierte Items nur ableitend ignorieren, kein Write
  ├─ 3. Offene Items vorhanden UND weitere neue Items?  ⇒ handoff_pending, Stopp (Handoff byte-gleich, nichts indexiert)
  ├─ 3b. Mehr als 200 neue Items?  ⇒ älteste 200 committen, Rest unindexiert; Schranke davor, nächster Batch nach Konsum
  ├─ 3c. Seite voll?  ⇒ paginieren bis kurze/leere Seite; nach max_pages voll ⇒ sent_window_truncated, Stopp (kein Watermark-Advance)
  ├─ 3d. Datumsfenster scheitert?  ⇒ sync_window_failed, Stopp (nichts geschrieben)
  ├─ 4. Handoff atomar schreiben (nur bei neuen Items und ohne Pending; ≤ 200)
  ├─ 5. sent-index.jsonl fortschreiben                  ◄── erst nach 4 (Crash-Vertrag)
  └─ 6. Envelope: new_count, new_items[], handoff{state, pending_count, …}, write_state bei ok:false

Consumer (extern): pending (read-only, Lease-frei) → erstes Item ohne offene waits_for →
  consume --evaluations <sent-evaluation.json> (nur synthesized/no_evidence; not_evaluated bleibt offen;
  Lease + Zielbindung, frische Ankerprüfung) → pending erneut … bis pending_count == 0
  ODER record für genau eine Zeile bzw. record_no_evidence für eine begründete No-op-Entscheidung
  Crash zwischen dauerhafter Promotion und Ledger: crash-check (lesend) → nur bei safe_to_append
  recover_promotion/recover-promotion (message_id + exakter vorgang_ref + EVID-ID) → sonst stoppen
```

* **Trigger-Regel:** `handoff.pending_count > 0`, nicht `new_count`. Die Synthese-Phase ist bei `inbox_zero`
  nur dann No-op, wenn auch kein Handoff offen ist (Consumer-Pipeline, außerhalb des Bundles).
* **Idempotenz:** Erkennung relativ zum Index; Merge per normalisierter Message-ID; Ledger-Treffer werden
  indexiert, aber nie erneut übergeben (`already_synthesized`); Folge-Mails im Thread tragen `anchored_to`.
  `no_evidence` ist ebenfalls ein Konsum-Treffer, erzeugt aber keinen Vorgang/EVID-/Thread-Anker.
* **Absturzfenster:** Handoff geschrieben/Index nicht ⇒ Wiederholung erkennt dieselben Items, kein Duplikat;
  Index geschrieben/nicht konsumiert ⇒ Items bleiben `pending`; Tabelle in
  [`log-schema.md`](../../references/log-schema.md#absturzfenster-sync-sent). Das Consumer-Fenster zwischen
  dauerhafter Promotion und Ledger-Zeile ist über `crash-check` (read-only) und
  `core.sent_ledger.recover_promotion` prüfbar (exaktes Tripel, Teil-/Mehrdeutigkeit stoppt,
  `safe_to_append` nie bei offenem Vorfahren); exactly-once bleibt außerhalb des Bundles, at-least-once gilt weiter.
* **Outcome/Import/Recovery (Issue #107):** `record_no_evidence` schreibt einen begründeten Konsum ohne
  Evidenz; neue Appends/Import/Recovery prüfen alle Ledger-Zeilen (`all_by_message_id`) und stoppen bei
  Konflikt statt First-line-wins. Der Legacy-Import ist zweistufig: `build_legacy_import_plan` (lesend,
  Konfliktbericht inkl. `evid_shared_conflict`, `plan_id` aus normalisiertem Inventar + aktuellen
  Ledger-/Handoff-Bytes) und `apply_legacy_import` (exakter Token, verifizierte Lease und Bindung an
  `<workspace>/data/mail-desk`, idempotenter Teil-/No-op, keine Reportdatei). `recover_promotion` prüft das
  exakte Tripel und stoppt bei `promotion_anchor_conflict`, wenn der Thread-Anker einen anderen nichtleeren
  Vorgang trägt.
  Details: [`sent-ledger-migration.md`](../../references/sent-ledger-migration.md).
* **Fehlersemantik:** `write_state` in `ok:false`-Envelopes: `none` (Ablehnung/Fehler vor jedem Write, z. B.
  `sync_invalid_count`, `backend_binding`, `handoff_pending`, `handoff_invalid`, `ledger_invalid`,
  `sent_window_truncated`, `sync_window_failed`), `state` (nur persistierte Coverage-Schranke/Marker, kein
  Handoff/Index) oder `unknown` (Schreibfehler — auch ein
  Handoff-Write nach möglicher atomarer Publikation — beim Append; `new_count: null`,
  `new_items_unavailable: true`, Wiederholung idempotent). `partial` ist reserviert. Kein Fehler behauptet
  pauschal null Writes. Scheitert ein Datumsfenster, wird der ganze Lauf vor jedem Handoff-/Index-Write
  verweigert, damit das Wasserzeichen keine ältere Lücke überspringt.
* **Batch-/Fenster-Recovery:** einen Tag eng nur über
  `sync_sent_items_by_dates_report(..., include_next_day=False, max_pages=...)` (nicht
  `sync_sent_items(dates=[D])`, das D+1 mitliest; int-API meldet `handoff_deferred`), älteste Tage zuerst,
  dazwischen konsumieren. `--sync-sent N`/`count` ist **keine** Recovery,
  sondern ein Item-Budget; schon der erste nichtleere Tag über dem Budget blockiert mit
  `truncated`/`coverage_*` und Recovery-Aufruf. **> 200/Tag**: älteste 200 committen, Rest nach Konsum; die
  atomare Coverage-Schranke steht nie hinter einem unvollständigen Tag; Rückspulung (explizite Daten/`since`/
  Legacy) wird **vor** Handoff/Index dauerhaft geschrieben, rückt nur zusammenhängend und nie über heute/Punkt-
  abfragen vor; Source-Fenster statt Header-Datum bestimmt Grenzen; Legacy-Marker wird non-destruktiv migriert.
  Future `initial_start`/`covered_through`, malformed/null-both State, future `since`/`since` mit Zeitanteil und
  ungültige Kalenderdaten werden vor jedem Read/Write abgewiesen; jeder originale State/Marker wird vor Merge
  geprüft, `covered_through` gleich heute vor dem Read auf gestern zurückgesetzt. Altbestand
  `initial_start:null` mit `covered_through` ist nicht sicher migrierbar und fail-closed
  (`unsafe_null_initial_migration`; Wasserzeichen beweist keine lückenlose Untergrenze); eine bloße Quarantäne
  reicht nicht. Fehlt bei bestehendem Index jede State-Datei, fail-closed `sent_initial_state_required` in
  **allen** Einstiegen und unabhängig von einem parsebaren `at`; nur ein verifiziertes `since` (exakter Start,
  nie `min(Watermark, since)`) oder ein wiederhergestellter valider State erlaubt den Resync, datierte APIs
  reichen `since` durch. Nur autorisierte
  Reparatur/Quarantäne mit validem Schema-JSON, keine autonome Löschung. Ungültige Header werden beim optionalen
  Draft-Sent-Sync nur als echte ISO-Datum/ISO-Datetime/RFC-2822-Daten akzeptiert (kein Fallback-Datum); der
  Draft-Pfad schluckt nicht-Alias-Fehler wie bisher, propagiert aber statische
  `sent_index_alias_invalid`/`ledger_alias_invalid`/`handoff_alias_invalid`.
  Seiten werden bis zur kurzen/leeren Seite paginiert; nur der klassifizierte
  `HimalayaInvocationError`/`himalaya_command_failed` mit exakt „envelope page out of bound“ ab Seite 2 ist
  (offline nicht verifizierte **Annahme**) Ende, sonst fail-closed; nach `max_pages` volle Seiten ergeben `sent_window_truncated` (kein
  Watermark-Advance). Ein fehlender State bei bestehendem Index ist in allen Einstiegen fail-closed; ein
  verifiziertes `since` ist der exakte Start (nie der Watermark); leere Tage zählen; `since`/Schranke springen
  nie über offene Coverage.
* **Weitere Produzenten:** `draft` ruft `sync_sent_items` über `classifier.draft_manifest` auf; dieser Pfad nutzt
  denselben Handoff-Commit (kein Bypass), schluckt aber wie bisher Ausnahmen, auch `handoff_pending`.

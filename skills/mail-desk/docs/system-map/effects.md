# Mail-Desk — Subsystem System Map: Seiteneffekte (Effects)

> **Typ**: ICM Form 6 (`system-map`), Dimension: Seiteneffekte  
> **Subsystem**: [`skills/mail-desk`](../../SKILL.md)
> **Ziel**: Vollständige Dokumentation aller Sicherheitsgrenzen, Dateisystem-Barrieren, Fail-Closed-Bedingungen und Plattformspezifika.  
> **Gültig für**: `skills/mail-desk/` relativ zum Repository-Root

---

## 1. Plattform-Spezifika & Windows-Barrieren

**Read-only Event-Fassade (Issue #8):** `core/event_dossier.py` und die
gleichnamige CLI komponieren nur; keine Mailbox-/Event-/Quarantäne-/Cloud-/Task-
Writes, keine selbst erzeugten Freigaben. `apply` meldet ausdrücklich
`applied: false`, `dispatch_required: true`. Report liest nur exakt receiptierten
Projekt-/Event-Output unter den beiden Dual-Evidence-Zonen: Hash-/Source-Drift,
Partial-Mengen, Traversal/ADS, Symlinks/Reparse-Points und Hardlinks scheitern.
Diese lokale Integritätsprüfung ist keine Race-freie Writer-Attestation.
CLI-Eingaben maximal 2 MiB, striktes JSON, Parser-/Schema-/I/O-Fehler bounded
ohne Rohdaten-/Pfad-Echo. Account bleibt live zu revalidieren, Content bleibt
menschlich zu prüfen. Der separate Writer aus #14 benötigt die eigene echte
Consumer-Lease, vollständigen Preflight und No-Clobber; er schreibt ungeprüfte
Entwürfe für beide Owner-Arten. Der Report erweitert nur die read-only Pfad-/
Receipt-Grenze für Topic/Subtopic und erteilt keine Katalog- oder Content-Freigabe.

### 1.1 Reparse-Point- & Symlink-Erkennung (NTFS 0x400)
Zur Abwehr von Junction-Escapes und Symlink-Angriffen in Quarantäneverzeichnissen implementieren [`scripts/core/quarantine/attachment_fetch.py`](../../scripts/core/quarantine/attachment_fetch.py) und [`quarantine_index.py`](../../scripts/core/quarantine/quarantine_index.py) eine strikte Attributprüfung:

```python
# Bit 0x400 = FILE_ATTRIBUTE_REPARSE_POINT unter Windows
if hasattr(stat_res, "st_file_attributes") and (stat_res.st_file_attributes & 0x400):
    raise SymlinkEscapeError("Reparse point or directory junction detected")
```
* **Effekt:** Dateipfade, die auf Reparse-Points, Directory Junctions oder Windows-Symlinks verweisen, brechen fail-closed mit `SymlinkEscapeError` ab. Quarantänedateien müssen echte, reguläre Dateien sein.

### 1.2 Windows Drive Colon Bug Workaround (Himalaya 1.2.0)
Himalaya interpretiert Doppelpunkte (`:`) in `-c <config>` auf Windows fälschlich als Pfadlistentrenner.
* **Funktion:** `normalize_himalaya_config_path()` in [`scripts/core/himalaya.py`](../../scripts/core/himalaya.py#L70-L88)
* **Geltungsbereich v1:** `resolve_himalaya_invocation()` normalisiert **beide** Pfadquellen vor der Existenzprüfung (`is_file`) identisch: einen expliziten `HIMALAYA_CONFIG`-Override ebenso wie den plattformspezifischen Default aus `_default_himalaya_config_path()` (`%APPDATA%\himalaya\config.toml` unter Windows, sonst `~/.config/himalaya/config.toml`). Das normalisierte Ergebnis bleibt der Bootstrap-Existenzcheck und der `-c`-Token des v1-Profils.
* **Effekt:** Lokale Laufwerkspfade (z. B. `C:\Users\...` oder `D:/...`) werden deterministisch in lokale UNC-Admin-Share-Pfade umgewandelt (`\\localhost\C$\...` bzw. `\\localhost\D$\...`). Relative Overrides bleiben unverändert und stoppen fail-closed als `himalaya_config_invalid`.
* **Betriebliche Voraussetzung (v1-Caveat):** Die Konvertierung setzt voraus, dass die lokale administrative Freigabe `\\localhost\<drive>$` erreichbar ist. Ist sie deaktiviert oder nicht erreichbar, liefert `is_file()` auf dem konvertierten Pfad `False`; der Bootstrap stoppt dann vor jedem Prozessstart fail-closed als nicht verfügbare Konfiguration (`himalaya_config_missing`). Eine Ende-zu-Ende-Unterstützung ohne erreichbare Admin-Freigabe wird nicht behauptet — v3 ändert nur die Schreibweise des `-c`-Tokens, nicht diesen Bootstrap-Check.
* **v3-Token (profilabhängig):** `build_himalaya_command()` leitet den `-c`-Token aus dem aufgelösten Pfad ab und liest `HIMALAYA_CONFIG` nicht erneut: v1 erhält die normalisierte UNC-Form, v3 die native Schreibweise — ein nativer Laufwerkspfad bleibt nativ, `\\localhost\<drive>$\<rest>` wird zu `<drive>:\<rest>` (Host/Laufwerk case-insensitiv, slash-tolerant), ein echter Remote-UNC-Pfad bleibt unverändert. Der Pre-Write-Expunge-Guard (`resolve_himalaya_profile_or_none()`) validiert bei fehlgeschlagenem normalisiertem Check den rohen, expandierten Pfad und hängt damit nicht an der Admin-Freigabe.
* **Restgrenze (v3-Mailbox-Effekt):** Die Wirkung des nativen `-c`-Tokens auf echte v3-Mailbox-Kommandos ist in dieser Lane **nicht live belegt**; belegt sind nur Nicht-Mailbox-Proben (`--version`, `account list`) und hermetische Tests. Der Live-Smoke-/Draft-Test folgt nach dem PR in boku-user.

### 1.3 Atomarer Austausch & begrenzter Windows-Sharing-Retry (Issue #70)
`core.common.atomic_write_text` (und damit `atomic_write_json`/`atomic_rewrite_jsonl`, u. a. `BatchRecoveryJournal._save`) schreibt in ein Sibling-Tempfile, `fsync`t und ersetzt dann das Ziel über `replace_with_retry()` statt über ein nacktes `os.replace`.
* **Ursache:** Unter Windows scheitert `os.replace` mit `PermissionError` (`WinError 5`, auch 32/33), solange ein fremdes Handle (Indexer, Virenscanner, paralleler Leser) das Ziel offen hält — nicht-deterministisch, daher der wechselnde Testausfall.
* **Retry-Policy (nur der Replace):** wiederholt wird ausschließlich ein `PermissionError` mit `winerror` ∈ {5, 32, 33}; Backoff `REPLACE_RETRY_DELAYS_SECONDS = (0.02, 0.05, 0.1, 0.2)` s, also höchstens 5 Versuche und rund 0,4 s. Der Staging-Write und `fsync` werden nie wiederholt; jeder andere Fehler (`FileNotFoundError`, `PermissionError` ohne Sharing-Code, sonstige `OSError`) wird beim ersten Versuch unverändert weitergereicht.
* **Fehlerklassifikation:** Nach Ausschöpfen wird `AtomicReplaceError` (Unterklasse von `OSError`, `reason_code = "atomic_replace_failed"`, `attempts`, `cause_winerror`, `__cause__` = letzter Fehler) geworfen. Die Meldung nennt nur den Dateinamen, keinen absoluten Pfad. Das bisherige Ziel (z. B. das letzte gültige Journal) bleibt unverändert, das Tempfile wird entfernt.
* **Geltungsbereich:** Der Austausch sitzt in der gemeinsamen Primitive `atomic_write_text`/`atomic_write_json`/`atomic_rewrite_jsonl` und gilt damit für **alle** Schreiber darüber: Batch-Recovery-Journal, Draft-Journal (`core/drafts.py`), Action-Log, Manifest-Signatur/-Inspect und Diagnose-Evidence. Zusätzlich nutzen die beiden Attachment-Journale mit eigenem Schreibpfad dieselbe Policy direkt: Promotion-Journal (`attachment_promotion._write_journal_atomic`) und Discard-Journal (`attachment_disposition_log._save_discard_journal_atomic`; dort wird der Fehler weiterhin als `RecoveryJournalCorruptedError` gemeldet, `__cause__` ist der `AtomicReplaceError`). Der Flake trat im Vollsuite-Lauf ebenfalls im Promotion-Journal auf.
* **Weitere Replace-Stellen (Issue #78):** Alle übrigen Stellen, die eine vorhandene Zieldatei ersetzen, nutzen `replace_with_retry()` ebenfalls direkt, ohne Änderung von Staging-Write, `fsync` oder Fehlerklassen der Aufrufer: `core/evidence.py` (`_atomic_write_text`), `core/progress.py` (`runner-progress.json`; der Best-Effort-Charakter bleibt, auch ein `AtomicReplaceError` wird dort weiterhin verschluckt), `core/index.py` (`save_final_index_atomic`), `core/quarantine/quarantine_index.py` (`save_quarantine_index_atomic`), die Inventar-Writes in `core/attachment_promotion.py` (`_write_inventory_atomic`), `core/attachment_disposition_log.py` (dort weiterhin als `InventoryUpdateError`, `__cause__` ist der `AtomicReplaceError`) und `core/quarantine/attachment_fetch.py` (`_record_in_quarantine_inventory_unlocked`), außerdem der Handoff-Write `attachment_promotion.write_cloud_atlas_refresh_handoff` sowie `scripts/mailbox_preflight.py` (`_write_state_atomic`, Fehler wie bisher als `Mailbox preflight failed.`). Bewusst **kein** Replace bleibt der `os.link`-No-Clobber-Pfad der Quarantäne-Promotion (`attachment_fetch`, `attachment_promotion`): dort ist das Ziel nie vorhanden und `os.replace` wäre ein Clobber-Fallback, der verboten ist.
* **Grenzen:** Kein Timeout-Aufschlag, kein globaler Retry; nur der Replace-Schritt wird wiederholt.

---

## 2. Geheimnisschutz & Filterung verbotener Inhalte

Um zu verhindern, dass vertrauliche Mail-Inhalte, Tokens oder Prompts unbemerkt in maschinelle Indizes oder Logs sickern:

* **Rekursiver Filter:** `_find_forbidden_content_keys()` in [`scripts/core/quarantine/quarantine_index.py`](../../scripts/core/quarantine/quarantine_index.py#L210-L221) und [`scripts/core/attachment_disposition_log.py`](../../scripts/core/attachment_disposition_log.py).
* **Verbotene Schlüssel:**
  `text`, `extracted_text`, `content`, `body`, `prompt`, `llm_prompt`, `response`, `model_response`, `credentials`, `password`, `token`, `tokens`, `api_key`, `envelope_id`, `himalaya_id`.
* **Geltungsbereich:** Gilt für Metadaten, `disposition_ref`, `ApprovalReceipt`, `DispositionRequest`, `ApplyRequest`, Disposition-Logs und Discard-Journaleinträge.
* **Effekt:** Taucht einer dieser Schlüssel auf (auch tief geschachtelt), bricht die Operation sofort mit `ForbiddenContentError` ab.

---

## 3. Concurrency & Lock-Ownership

Der Schutz vor Race Conditions und parallelen Mutationen erfolgt mehrstufig:

* **Workspace-Lease (Ebene 1):** Jede schreibende Skriptausführung (`execute`, `save_quarantine_index_atomic`, `apply_attachment_disposition`, `op_attachment_fetch`, `cleanup_run_quarantine` sowie die OCR-Derivat-Promotion in `extract_attachment_content`) verlangt eine verifizierte Workspace-Lease via `require_workspace_lock()`.
  * **Kein Legacy-Bypass (normative Invariante, geschlossen):** Für keinen Attachment-/Quarantäne-Schreibpfad darf `--allow-legacy` (`allow_legacy=True`) oder `WORKSPACE_LOCK_ALLOW_LEGACY` eine Lease ersetzen. Der shared Guard wird ausnahmslos mit `allow_legacy=False` aufgerufen; kein Env-, Parameter- oder Manifest-Wert kann Legacy reaktivieren.
  * **Geschlossener Drift (FR-15/MD-E1-T01):** `verify_workspace_lock()` in [`scripts/core/quarantine/attachment_fetch.py`](../../scripts/core/quarantine/attachment_fetch.py) wertet `WORKSPACE_LOCK_ALLOW_LEGACY` nicht mehr aus und führt keinen `allow_legacy`-Parameter mehr; `op_attachment_fetch`, `cleanup_run_quarantine` sowie [`quarantine/attachment_extract.py`](../../scripts/core/quarantine/attachment_extract.py) (`extract_attachment_content`, `_extract_content_internal`) haben den Parameter ebenfalls verloren. Die Quarantäne-Index-Mutation ([`quarantine/quarantine_index.py`](../../scripts/core/quarantine/quarantine_index.py#L755-L800)) erzwingt weiterhin hardcodiert `allow_legacy=False`.
  * **Zulässige Ownership:** Ausschließlich die vertrauenswürdige Lease-/Conversation-ID aus der Harness-Control-Plane (explizite `lease_id`/`conversation_id`-Argumente oder `WORKSPACE_LOCK_LEASE_ID`/`WORKSPACE_LOCK_CONVERSATION_ID`) wird an den Guard durchgereicht.
  * **Effekt:** Ohne gültige, eigene Lease bricht der Prozess vor jedem Quarantäne-Write mit `WorkspaceLockRequiredError` ab; Tests belegen, dass Env-, Parameter- und Manifest-Werte keinen Schreibpfad öffnen.
* **Inventar-File-Lock (Ebene 2):** Zur Absicherung gleichzeitiger Zugriffe auf Quarantäne-Dateien und `.quarantine-inventory.json` verwendet der Mail-Desk den `_QuarantineInventoryLock` (`.quarantine-inventory.json.lock`).
  * **Mechanismus:** Lock-Directory mit PID-Binding, Timeout (30s) und Prüfung veralteter Locks (Stale-Detection >300s).
  * **Effekt:** Verhindert parallele Teilmutationen von Ingest, Reconcile und Discard-Cleanup.
* **Tracked-Quarantäne-Preflight (Ebene 3, FR-15/MD-E1-T02):** Nach der Lock-Ownership-Prüfung und vor dem ersten Quarantäne-Write (`op_attachment_fetch`) bzw. vor dem ersten mutierenden OCR-Derivat-Write (`extract_attachment_content`/`_extract_content_internal`) prüft [`scripts/core/quarantine_preflight.py`](../../scripts/core/quarantine_preflight.py) den Git-Index des vertrauenswürdigen `workspace_root` (`git ls-files`, ohne Shell, mit Timeout).
  * **Getrackte Quarantäne:** Jede getrackte Datei unter `data/mail-desk/attachments/` sowie jede getrackte `**/.quarantine-inventory.json`/`.quarantine-inventory.lock` stoppt fail-closed mit `TrackedQuarantineError`.
  * **Bounded & fail-closed:** Non-Zero-Exit, Timeout oder unlesbarer Git-Output stoppen fail-closed mit `QuarantinePreflightError` — niemals stiller Pass.
  * **Read-only:** Der Preflight verändert weder `.gitignore` noch staged/committet/entfernt er Dateien oder Repository-Konfiguration; die Detection-Semantik ist mit dem MD-Q1-Test-Helper single-sourced.
* **Receipt-Klassen-Grenze (Ebene 4, FR-15/MD-E1-T03):** [`scripts/core/attachment_authorization.py`](../../scripts/core/attachment_authorization.py) erzwingt die kontextgebundene Receipt-Klassen-Grenze. Die interne Fabrik `create_machine_authorization()` erzeugt ausschließlich aus der vertrauenswürdigen Draft-Control-Plane eine Maschinen-Autorisierung (`receipt_class: "machine"`, `receipt_type: "attachment_auto_evaluation"`, Issuer `mail_desk_auto_evaluator`) mit gebundenem `request_hash` gleich dem kanonischen MD-A2-`review_hash` sowie Policy-, Account-, Message-ID-, Folder-, Envelope-ID-, Part-Locator- und Inventar-Bindungen.
  * **Prozessinterne Identitäts-Provenienz:** Die Fabrik liefert ein opakes Mapping-Objekt; Autorität ist an die exakte Objekt-Identität gebunden, nicht an einen vom Objekt exponierten Wert. Eine modul-private Weak-Identity-Registry (`weakref.WeakKeyDictionary`) ordnet das ausgestellte Objekt dem beim Mint festgehaltenen kanonischen Content-Hash zu; der Guard prüft zuerst, dass der Registry-Eintrag per `is` auf das exakte Objekt verweist, und danach den Content-Hash. Die Registry räumt sich mit der Garbage Collection selbst auf (kein Memory-Leak, keine Single-Use-Anforderung); es wird kein Token/Secret auf dem Capability-Objekt gespeichert, serialisiert oder geloggt. Ein strukturell identisches Caller-/Mail-/Manifest-Dictionary, ein nachgebautes Look-alike-Objekt, `copy`/`copy.deepcopy` und Pickling sind damit keine Autorität; eine Manipulation einzelner Felder (Issuer, Policy, Request-Hash, Bindungen) wird über den Content-Hash erkannt. Die Grenze richtet sich gegen externe Daten; beliebiger, bereits im Prozess laufender Code mit Zugriff auf modul-private Interna liegt außerhalb der Grenze (keine Python-Access-Control-Sandbox).
  * **Kontextbewusster Guard:** `guard_context_authorization()` akzeptiert im `evaluation`-Kontext ausschließlich die exakt intern ausgestellte Maschinen-Autorisierung und verlangt dort zusätzlich expliziten, nicht-leeren `expected_request_hash` und `expected_policy_revision` (fehlt einer, wird auch ein genuines Capability nicht akzeptiert). Jeder Human-Approval-Kontext (Filing, Promotion, Export, Disposition, Apply-Discard und der manifest-getriebene direkte Fetch) weist die Maschinen-Klasse/-Typ/-Issuer fail-closed ab (`ReceiptClassRejectedError`), während die bestehende typenlose menschliche FR-08-MD-A2-Receipt-Form unverändert gültig bleibt (keine Schema-Migration). Der Guard ist an den Callsites [`quarantine/attachment_filing.validate_mda2_attachment`](../../scripts/core/quarantine/attachment_filing.py), [`attachment_disposition_log.record_disposition_entry`/`verify_apply_receipt`](../../scripts/core/attachment_disposition_log.py) und dem direkten Fetch in [`mail_desk_himalaya_client.py`](../../scripts/mail_desk_himalaya_client.py) verdrahtet. Promotion/Export besitzen weiterhin **keine** Laufzeitpfade; nur die Guard-Semantik und Tests existieren, damit künftige Aufrufer die Grenze erben.
  * **Kein Duplikat:** Der Guard selbst ruft keinen zweiten Hash-/Request-Validator auf, sondern verwendet für den `evaluation`-Kontext [`quarantine/attachment_fetch.verify_approval_receipt`](../../scripts/core/quarantine/attachment_fetch.py#L241) weiter. Der pre-existierende Struktur-Validator `attachment_disposition_log.validate_receipt_structure` bleibt der nachgelagerte Validator der Disposition-/Apply-Callsites und wird vom Guard **nicht** aufgerufen. Der MD-E1-Evaluierungs-Orchestrator (`attachment_evaluate`) ist **nicht** Teil von T03 und hier nicht als T03-Arbeit dokumentiert.
* **Evaluierungs-Orchestrator (Ebene 5, FR-15/MD-E1-T04 + T05 + T06 + T07):** [`scripts/core/attachment_evaluation.py`](../../scripts/core/attachment_evaluation.py) stellt den öffentlichen `attachment_evaluate`-Seam bereit. Er akzeptiert nur rohes MIME plus vertrauenswürdigen Message-/Binding-Kontext, Decision-/Read-Escalation-Metadaten, die effektive Policy und minimale vertrauenswürdige Fetch-/Extract-Control-Plane-Bindungen (`run_id`, `data_dir`, `workspace_root`, `lease_id`, `conversation_id`); Kandidaten-, Policy-, Fetch-Status-, Receipt-, Materiality- oder Handoff-Werte des Callers sind keine Autorität. Die echte MIME-Struktur wird über `inspect_mime_tree`, `canonicalize_and_bind_attachments` (inkl. `check_attachment_policy` mit kumulativen Quoten) und `verify_attachment_drift` revalidiert. Für jeden zulässigen Part (`fetch_status: "available"`, `policy_status: "allowed"`) wird der kanonische `review_hash` berechnet und die interne Maschinen-Autorisierung gemint und sofort im `evaluation`-Kontext geprüft; die effektive `policy_revision` stammt ausschließlich aus dem `version`-Feld der effektiven Policy (malformt/fehlend → `AttachmentEvaluationError`).
  * **T05 lineare Komposition:** Vor der Fetch-Schleife ruft der Orchestrator explizit `attachment_fetch.verify_workspace_lock` mit den vertrauenswürdigen Control-Plane-Bindungen auf; kein I/O geschieht vor diesem Guard. Danach läuft pro zulässigem Part das unveränderte `op_attachment_fetch` (mit eigenem Lock-/Preflight-/Drift-Check), dem erst nach bestandenem `evaluation`-Guard der nicht-autoritative `capability.to_dict()`-Snapshot als struktureller `approval_receipt` übergeben wird (die opake Capability wird nie exponiert). Alle Anhänge einer Mail teilen **eine** `run_id`, damit kumulative Count-/Size-Quoten nicht umgangen werden; ohne Vorgabe wird sie vom ersten kanonischen Fetch allokiert und wiederverwendet. `fetched` und `already_fetched` laufen identisch durch `extract_attachment_content`; Office-/PDF-Formate nutzen ausschließlich diesen Extraktor. Aus den angereicherten Envelopes und den kanonisch gebundenen Parts entsteht **ein** `build_attachment_analysis_handoff(default_materiality="required_for_decision")`, das vor der Rückgabe mit `validate_attachment_handoff` validiert wird; `apply_attachment_handoff_to_item` wird nie aufgerufen. Die 15.000-/30.000-Zeichen-Budgets samt sichtbaren Truncation-Markern stammen unverändert aus dem Builder und werden nicht dupliziert.
  * **T06 Fail-closed-Matrix:** Der Orchestrator fängt **nur exakt erwartete** kanonische Ausnahmen (kein `except Exception`, kein pauschales `ValueError`/`RuntimeError`; Programmierfehler bleiben fail-loud) und den terminalen Extraktionsstatus ab. Zuordnung: fehlender/fremder Lock (`WorkspaceLockError`, auch wenn der kanonische Extraktor ihn rethrowt) → `lock_unavailable`; aktiver Inhalt (`ActiveContentBlockedError`/`DisallowedExtensionError`), MIME-/Extension-Drift (`MimeDriftError`/`ExtensionMimeDriftError`), getrackte Quarantäne (`TrackedQuarantineError`/`QuarantinePreflightError`) → `policy_blocked`; Quote (`QuotaExceededError`) → `quota_exceeded`; Identity-/Hash-Drift (`AttachmentDriftError`-Familie), Kollision (`QuarantineCollisionError`), Inventar (`QuarantineInventoryError`), Symlink-/Reparse-Escape (`SymlinkEscapeError`) → `fetch_failed`; Extraktionsstatus `extraction_failed` (inkl. `timeout_exceeded`) → `extraction_failed`; Handoff-Ablehnung (`AttachmentHandoffError`/`HandoffDriftError`/`InvalidMaterialityError`) → `handoff_invalid`. Die `reason`-Menge bleibt bounded (`evaluation_pending` ist **nicht** enthalten). Der Upfront-Lock-Guard läuft **vor** jedem Fetch/Extract/Write; kanonisch gültige, aber unvollständige erforderliche Evidenz (`corrupt_attachment`, `attachment_conversion_unavailable`) ist **kein** Fehler und bleibt `required_for_decision`.
  * **Bounded Rückgabe:** Erfolgs-Envelope `{"attachment_evaluation": {…}, "attachment_analysis_handoff": {…}}`; ein `failed`-Envelope enthält **nur** `attachment_evaluation`. Erfolgreich validierter `ready`-Handoff → `status: "completed"`, `reason: "handoff_ready"`, `authorization: "auto_evaluated"`, befüllte sichere `files[]` (genau `{filename, sha256, mime_type, chars, coverage, run_id}`, `coverage ∈ {full, truncated}`), `used_for_classification` immer `false`, `classifier_revision` immer `null`. Ein validierter `blocked_on_required_attachment`-Handoff bleibt `completed`/`still_ambiguous` und `required_for_decision` (nie `supplementary`). Jeder `failed`-Envelope hat `authorization: "not_applicable"`, `files: []`, `used_for_classification: false`, `classifier_revision: null`, **kein** Handoff-Geschwister und keinen Exception-Text, Rohinhalt oder absoluten Pfad. Absolute Pfade oder Rohinhalte erscheinen nie im staged Objekt; nur der gekapselte Handoff trägt begrenzten Inhalt.
  * **Abgrenzung:** Die `DraftManifest`-Installation erfolgt in MD-E2 (FR-15/MD-E2-T01, §6), nicht in MD-E1. Der Orchestrator ruft keine Mailbox-, Promotions-, Export-, Filing-, Dispositions-, Evidence-, Katalog-, Cloud-, Classifier- oder Cleanup-/GC-Seam auf und bewahrt Quarantäne-Artefakte/Inventar für MD-E2 auf (auch nach einem T06-Fehler; keine automatische Garbage Collection).
  * **MD-E1-Paketabnahme (FR-15/MD-E1-T07):** Ein hermetischer End-to-End-Test belegt in einem einzigen erfolgreichen Lauf Inspect → policygebundenen Fetch → begrenzte Extraktion → validierten Handoff für einen klarstellenden erlaubten Anhang und blockiert gleichzeitig alle bestehenden Downstream-Mutationsseams (Mailbox-`copy`/`move`/`delete`, Filing-Vorschlag, `DraftManifest`-Install, Dispositions-Recorder, Discard-Apply, Quarantäne-Cleanup, Classifier) — keiner wird aufgerufen. Promotion und Export besitzen in MD-E1 keinen Laufzeit-Seam; ihre Abwesenheit ist über die statische Verbotene-Import-/Call-Grenze des Orchestrators belegt statt über einen erfundenen Seam. Reklassifikation und `DraftManifest`-Installation bleiben ausschließlich **MD-E2**; MD-E2-T01, MD-E2-T02, MD-E2-T03 und die Paketabnahme MD-E2-T04 (§6) sind implementiert, **FR-15 ist geschlossen**.
  * **Task-Desk-Consumer-Grenze (Issue #16; Task-Desk-Runtime implementiert in Issue #191, Mail-Desk-Grenze unverändert):** Der Task-Desk verlangt für seine **eigenen** lokalen Writes (Aufnahme/Review) und jeden Adapter-Dispatch eine aktive Consumer-`workspace-lock`-Lease über den gemeinsamen Guard mit `allow_legacy=False`. Eine bestehende Mail-Desk-Batch-Lease ist bei **wahrer Owner-/Harness-Kontext-Bindung** gültig weiterverwendbar, ist aber **allein keine fachliche Freigabe** und autorisiert **per se keine** Task-Desk-/Todoist-Mutation; `mail-desk` schreibt keine Task-Zustände. Der `synthesis_handoff` ist nur über den quellengebundenen `completion_report` konsumierbar (L2-§34), und der Task-Desk schreibt seine Register je Datei atomar (`tempfile` + `os.replace`), ohne Multi-File- oder SaaS-Atomarität zu behaupten.

---

## 6. FR-15/MD-E2-T01 + T02 + T03 + T04 — Draft-Integration und opt-in inspect-Vorschlag als begrenzte, additive Wirkung

[`scripts/core/attachment_reclassification.py`](../../scripts/core/attachment_reclassification.py) fügt je Draft-Item genau **ein** additives Feld `attachment_evaluation` hinzu und verändert sonst nur die vom bestehenden Classifier neu abgeleiteten Routing-Felder (`decision`, `action`, `notes`, `evidence`, `synthesis_targets`). Der Seam geht **nicht** über die MD-E1-/T06-Grenze hinaus:

* **Keine neuen Schreibpfade:** keine Mailbox-, Promotion-, Export-, Filing-, Dispositions-, Cleanup-/GC-, Katalog-, Cloud- oder Evidence-Mutation; Rohabruf und Fetch laufen über die unveränderten MD-E1-/Himalaya-Seams.
* **Keine zweite Validierung:** keine zweite MIME-/Policy-/Hash-/Extraktionslogik; `attachment_evaluate` bleibt die einzige Autorität. Der validierte Handoff wird nur als gekapseltes `untrusted_external` (`prompt_content`) an `classify_email` übergeben und nie persistiert.
* **Fail-closed/isolated:** ein Item-Fehler (Rohabruf, MD-E1-`failed`, weiterhin mehrdeutig) bleibt auf das Item begrenzt und wird `false`/`null`; klares Item und `evaluate_attachments: false` lösen keinen Rohabruf/keine Neuklassifikation aus.
* **T02-Härtung:** Jede bounded MD-E1-Fehler-/No-Op-Ursache bleibt item-lokal in Review/`INBOX` (`lock_unavailable`, `policy_blocked`, `quota_exceeded`, `fetch_failed`, `extraction_failed`, `handoff_invalid`, `classification_clear`, `no_attachments`, `no_allowed_attachments`, `still_ambiguous`). Identitäts-/Quellen-Pairing-Fehler sind Bindungsfehler (`handoff_invalid`). Der `ready`-Handoff wird vor der Klassifikation kanonisch revalidiert; manipulierte, fehlende, doppelte oder hash-abweichende Handoffs stoppen ohne Classifier-Aufruf. Fortbestehende Mehrdeutigkeit erhält `completed`/`still_ambiguous` mit `auto_evaluated` und sicheren `files[]`. Unerwartete Backend-/Programmiervertragsfehler schlagen fail-loud über `AttachmentReclassificationContractError` fehl und werden nie als bounded Policy-Outcome umetikettiert.
* **Content-addressed Revision:** `classifier_revision` ist ein 64-Hex-SHA-256 über `CLASSIFIER_RULES_VERSION`, die normalisierten ASTs der geordneten aktiven Regelmodule (`classifier.py`, `matching/ambiguity.py`, `matching/date_parser.py`, `matching/project_matching.py`, `matching/topic_matching.py`), die kanonischen Projekt-/Topic-Kataloge und die sortierten, deduplizierten konsumierten Anhangs-Hashes; Caller-/Mail-/Manifest-Werte können ihn nicht setzen, Kommentare/Formatierung/Host-Pfade bewegen ihn nicht. Seit **FR-13/MD-M1 (T01–T04, abgeschlossen)** sind diese fünf Module die kontrahierte Facade plus vier Matching-Owner; die erste MD-M1-Ausgabe rotierte vorhandene `classifier_revision`-Werte einmalig (genehmigt).
* **Idempotente Wiederholung:** Der deterministische, PII-freie Run-ID je Nachricht erreicht im zweiten Default-Lauf MD-E1 `already_fetched` ohne zweiten Anhang; es entsteht kein zweiter Cache/Index.
* **Opt-in `inspect`-Vorschlag (T03):** [`scripts/core/modes/inspect.py`](../../scripts/core/modes/inspect.py) bleibt ohne Opt-in rein lesend. `evaluate_attachments: true` baut über `draft_manifest` (initiale Klassifikation zuerst) und denselben `install_draft_attachment_evaluations`-Seam einen top-level, **nicht ausführbaren** `manifest_proposal`; `propose_manifest: true` ohne Auswertung installiert `skipped`/`evaluation_disabled`. Es entsteht **kein** neuer Schreibpfad: eine ausführbare Batch-Manifest-Datei wird weiterhin nur bei explizitem `manifest_file` geschrieben, `output_file` bleibt das normale Inspect-Ergebnis. Kein Rohinhalt/`prompt_content`/absolute Pfade/Capability im langfristigen Inspect-/Proposal-Output; keine Mailbox-/Downstream-Mutation; die T02-Idempotenz (kein Doppel-Fetch) wird geerbt.
* **T04-Paketabnahme (FR-15 geschlossen):** [`tests/test_batch_runner_mde2_acceptance.py`](../../tests/test_batch_runner_mde2_acceptance.py) belegt in einem einzigen hermetischen realen Pfad über [`run_draft_mode`](../../scripts/core/modes/draft.py) die additive Wirkung ohne neuen Schreibpfad: Body/Full-Read → mehrdeutig → realer `text/plain`-Anhang → genau eine `untrusted_external`-Neuklassifikation → persistiertes Projekt-`DraftManifest` mit bounded `attachment_evaluation` (`used_for_classification: true`, 64-Hex-`classifier_revision`) bei null Mailbox-/Netzwerk- und null Execute-/Promote-/Export-/Filing-/Dispositions-/Katalog-/Cloud-Seiteneffekten. Die einzige lokale Nebenwirkung ist das kanonische MD-E1-Quarantäne-Artefakt und das persistierte Manifest.

---

## 4. Fail-Closed Drift- & Integritäts-Erkennung

Der Mail-Desk repariert Diskrepanzen **niemals still oder automatisch**:

* **Basename-Contract (Issue #9):** `validate_attachment_filename` lehnt vor
  jedem I/O fail-closed ab: Directory-Separatoren (`/`, `\`), exakte
  `.`/`..`-Komponenten, Win32-Reservierte Geräte-Namen (mit/ohne Extension),
  `<>:"|?*`/Null-Bytes/Control-Characters (inkl. Tab) sowie Trailing-Dots und
  Trailing-Spaces (Win32-Speicheralias). Embedded Dots ohne Separator
  (`agenda..pdf`) sind erlaubte Literal-Basenames — Traversal erfordert einen
  Separator, der bedingungslos abgelehnt bleibt; der Name wird niemals still
  gelaundernt. Raw-MIME-Provenienz bleibt als `original_filename` im Inventar
  erhalten und wird im Fetch vor I/O erneut fail-closed validiert; Drift gegen
  den Storage-Namen → `FilenameDriftError`. Inventory-Sanitization wäscht
  Raw-Traversal nie (`../agenda.pdf` bleibt sichtbar und wird abgelehnt,
  nicht zu `agenda.pdf` umgeschrieben).

* **Quarantine-Index-Drift:** Die 17 kanonischen Basisfelder sowie der optionale konsistente Block aus 6 Coverage-Feldern im `attachment-quarantine-index.json` werden streng typisiert. `CANONICAL_ENTRY_FIELDS` bindet alle 23 Felder bei der Idempotenzprüfung. Widersprüchliche Alias-Felder (z. B. `folder` vs. `original_folder` oder `clean_filename` vs. `filename`) werden als Manipulation gewertet → `AttachmentIndexDriftError`.
* **Bereinigungs-Scope-Drift:** Beim Ausführen einer Discard-Bereinigung (`apply_attachment_disposition`) muss der tatsächliche Kandidaten-Scope deterministisch mit dem `apply_request_hash` des `ApplyRequest` und `ApprovalReceipt` übereinstimmen. Jede Abweichung im Scope bricht die Bereinigung vor dem Unlink ab → `AttachmentDispositionError`.
* **Recovery-Journal-Integrität:**
  * Das `attachment-discard-journal.json` verlangt eine lückenlos monotone State Machine (`prepared → file_deleted → inventory_updated → index_updated → completed`).
  * Die History muss zwingend mit `prepared` beginnen.
  * Top-Level-`status` (`in_progress`, `completed`, `failed`), `last_successful_state`, `failure_stage` und `error` müssen exakt mit dem letzten History-Eintrag (`history[-1]`) übereinstimmen. Verkürzte oder manipulierte Journale werden strikt abgelehnt.
* **Physische Integrität:** `size_bytes <= 0` in `.quarantine-inventory.json` oder im Index wird als korrupte Datei/Manifest gewertet und abgelehnt.
* **Tracked-Quarantäne-Preflight:** Ein versehentlich im Git-Index getrackter Quarantänepfad ist ein begrenzter fail-closed Stop vor dem ersten Write (§3). Ebenso stoppen Non-Zero-Exit, Timeout oder unlesbarer Git-Output fail-closed; der Preflight repariert nichts und entfernt keine getrackten Dateien.
* **Effekt:** Tritt eine Integritätsverletzung auf, bricht die Engine sofort fail-closed ab (`AttachmentIndexDriftError` bzw. `AttachmentDispositionError`). Es finden keine Schreib- oder Löschoperationen statt; der Zustand verharrt zur menschlichen Begutachtung.

---

## 5. Subprozess-Isolation & Netzwerk-Grenzen

* **Kein interaktiver Setup-Wizard:** Fehlt `config.toml`, wirft `resolve_himalaya_invocation()` sofort `HimalayaInvocationError("himalaya_config_missing")`. Ein interaktives Blockieren des Prozesses ist ausgeschlossen.
* **Timeout-Abbruch:** Hängt die IMAP-Verbindung, greift der Subprozess-Timeout. Ein Timeout führt zu `himalaya_timeout` und wird **nicht** wiederholt (kein Retry-Loop bei hängenden Prozessen). Die Details tragen `timeout_seconds`, `duration_ms`, `stdout_chars` und `stderr_chars` der Partial-Pipes (`None` = 0); vollständige v3-Fehlerobjekte auf Partial-stdout ergänzen begrenzte Fehlerdetails, keinen Rohinhalt.
* **Versionsprofil-Gate:** Vor dem ersten Mailbox-Kommando läuft genau eine `himalaya --version`-Probe (kein `-c`/Account/Mailbox, kurzer Timeout, nicht in `TransportStats`). Nur `1.2.x` (v1) und `3.x` (v3) sind unterstützt; unbekannte/fehlende/nicht startbare Versionen stoppen fail-closed (`himalaya_version_unsupported`/`himalaya_unavailable`). Die v3-argv/JSON-Grenze und das Expunge-Limit stehen in §47; der Adapter ist hermetisch getestet, **ohne Live-Mailbox-Nachweis** (die v3-Feldwerte sind externe read-only Referenzevidenz).

### 5.1 Gebundene Draft-Diagnose (Issue #19, opt-in, Default aus)

* **Ein Prozess, keine Retries/Fallbacks/Cleanups:** Der diagnostische Pfad
  ([`scripts/core/diagnostics.py`](../../scripts/core/diagnostics.py)) geht durch den
  bestehenden `run_himalaya`-Seam (keyword-only `diagnostic_capture`, Default
  `None` = unverändert) und startet genau **einen** `message save -o plain -f
  <reviewter Ordner>` über `subprocess.Popen` mit begrenztem Nebendrain
  (stdout/stderr in eigenen Threads, stdin in eigenem Thread mit Write-All-
  Schleife — kein `communicate`, das unbegrenzt puffern würde, kein
  Stdin-Deadlock, keine Kurzschreib-Verluste). Kein `folder list`, keine
  Verifikation, keine Aufräumprozesse. Ein Timeout, ein stderr-/stdout-Cap-
  Überlauf, ein Reader-Fehler, ein nach **einem** begrenzten Cleanup-Budget
  (~5 s) noch lebender Reader (`cleanup_incomplete`) oder ein unbekannter Exit
  endet `diagnostic_append_outcome_unknown`; nur ein realer Nicht-Null-Exit ist
  `diagnostic_append_failed`, ein Resolve-Fehler nach bestandenem Preflight ist
  unbekannter Transport. Geteilte Puffer werden nach dem Cleanup-Budget unter
  Lock eingefroren; `child_reaped` nur bei echtem Reap. Nichts wird wiederholt.
* **Keine Secret-Persistenz:** Der feste Kindfilter
  (`off,imap_client::stream=trace,imap_codec::response=warn`) und feste
  Env-Overrides werden nur am Kindprozess gesetzt; die globale Umgebung bleibt
  unverändert. Der begrenzte Parser persistiert nur feste Kinds plus begrenzte
  Zählwerte; Auth-/SASL-/Header-/Body-Canaries werden **verworfen**, nie
  redigiert, und erreichen weder Evidence noch Envelope oder Exception-Kette.
* **Additive Evidenz ohne Mailfelder:** nur unter
  `data/mail-desk/diagnostics/evidence/`; der kanonische Erfolgs-Envelope und die
  bestehenden Draft-/Batch-/Anhangspfade bleiben unverändert.
* **Lock & Einmaligkeit:** shared Guard mit `allow_legacy=False`; der
  Einmal-Marker wird vor dem ersten Prozess konsumiert (Replay →
  `diagnostic_replay_refused`).

### 5.2 Entwürfe mit Dateianhängen (Issue #18)

* **Lesende Wirkung auf den Consumer-Workspace:** nur die explizit benannten regulären Dateien der
  vier Zonen, begrenzt (≤ 3 MiB, +1 Byte Wachstumsprobe), ohne Symlink-/Junction-Querung, ohne
  `data/mail-desk/`; kein Schreiben, Ausführen, Entpacken, Suchen oder Laden. Einzige lokale
  Schreibwirkung bleibt das Draft-Journal (`attempts` vor dem APPEND).
* **Mailbox-Wirkung:** genau ein `message save`-APPEND über die bestehende binäre stdin-Pipe
  (nie wiederholt). Vorher lesend: Eindeutigkeitssuche (`envelope list` plus ein `message read -H` je
  Envelope, höchstens 49 vorhandene Envelopes) und bei Replace ein `message export` des alten Entwurfs.
  Danach lesend: dieselbe Suche (höchstens 50 Header-Lesungen) und `message export` der neuen Mail. Der
  CLI-Export landet **zuerst vollständig auf der Platte**; die Python-Ladegrenze (12 MiB + 1 Byte über
  ein reguläres Handle mit Identitäts-/Wachstumsprüfung) begrenzt nicht die vorgelagerte
  Backend-Übertragung oder Plattengröße. Bei Replace (auch bei ausgelassener Anhangsliste) erst nach
  verifizierter neuer Mail `flag add deleted` + `folder expunge` auf die per Message-ID neu aufgelöste
  alte Envelope (v1). Unter dem aufgelösten v3-Profil startet statt `message save` das übersetzte
  `message add --mailbox <f> --flag draft` (ohne `-o plain`/`--json`), wobei der v1-CRLF-
  Kompensator vor dem Child byte-exakt entfernt wird. v3 verlangt vor jedem Ersatz-APPEND eine
  explizite, gecachte `imap raw CAPABILITY`-Probe mit **UIDPLUS**; ohne Capability bricht der
  Replace mit `expunge_uidplus_unsupported` ab und startet keinen Write. Mit UIDPLUS wird die
  alte Ziel-Envelope nach verifiziertem APPEND über den selektiven Pfad gelöscht: Preflight-/
  Post-Store-/Post-Expunge-Listings, genau ein `imap store` (`+FLAGS.SILENT`/`(\Deleted)`), ein
  `imap raw` `SELECT "<folder>"` + `UID EXPUNGE <uid-set>`; jede Abweichung stoppt ohne weiteren
  Write mit `expunge_selection_failed`. Kein SMTP, kein `message send`, kein Move-to-Trash, kein
  mailbox-weites Expunge.
* **Fehlerklassen:** eindeutig gescheitert (`draft_save_failed`), unklarer Ausgang
  (`draft_append_outcome_unknown`: Timeout, transient, Launch, Pipe, fremde Exception), nicht
  verifizierbar (`draft_verification_failed`), Teilausgang (`draft_replace_old_not_deleted`,
  `draft_journal_write_failed` mit Hinweis auf das tatsächliche Mailbox-Ergebnis). Backend-
  Ursachen werden nicht verkettet; weder Fehlertexte noch Tracebacks tragen Anhangsinhalt.
* **Restgrenzen:** Pfadrennen unter Windows (kein `O_NOFOLLOW`) werden vor dem Lesen erkannt, nicht
  verhindert; Hardlinks in der Zone; Server-Normalisierung und `message export` nur offline modelliert.

### 5.3 Raw-EML-Import (Issue #18, zweite Lieferung)

* **Lesende Wirkung auf den Consumer-Workspace:** genau eine explizit benannte reguläre `*.eml` der
  vier Zonen (nicht `data/mail-desk/`), begrenzt auf 10 MiB (aus `fstat` vor dem Lesen, +1 Byte
  Wachstumsprobe), ohne Symlink-/Junction-Querung; die Datei wird nie verändert, ausgeführt,
  entpackt oder gelöscht. Einzige lokale Schreibwirkung ist das Draft-Journal (`attempts` vor dem
  APPEND, danach `items`), weiterhin nur Metadaten (Pfad, SHA-256, Zeilenende-Form, Anhangsdaten).
* **Mailbox-Wirkung:** identisch zu 5.2 ohne Replace: Eindeutigkeitssuche, genau ein
  `message save`-APPEND über die bestehende binäre stdin-Pipe (nie wiederholt, auch nicht bei
  transient aussehenden Fehlern), danach dieselbe Suche und `message export` genau einer Envelope.
  Kein SMTP, kein Löschen, kein `flag`/`expunge`. Die Nutzlast ist die auf kanonisches CRLF
  normalisierte Mail plus ein Transport-CRLF (Himalaya-1.2.0-`lines()`-Verhalten, offline modelliert).
* **Fehlerklassen:** Validierungsfehler `raw_eml_*` und Bindungsfehler **vor** jedem Mailbox-Kontakt;
  danach wie 5.2 `draft_message_id_not_unique`, `draft_journal_write_failed` (vor dem APPEND),
  `draft_save_failed`, `draft_append_outcome_unknown`, `draft_verification_failed`. Fehlertexte
  enthalten nie Dateiinhalt, Aufruferpfade oder Backend-Stderr.
* **Restgrenzen:** wie 5.2 (Windows ohne `O_NOFOLLOW`, Hardlinks, Export zuerst auf der Platte,
  Server-Normalisierung nur offline modelliert); zusätzlich ist der Nachweis semantisch, nicht
  bytegleich, und das Profil nimmt bewusst nur UTF-8/US-ASCII-Text plus Base64-Anhänge.

### 5.4 Draft-Pfad Issue #100: Threading, Idempotenz, Dry-Run und Liste

* **Mailbox-Wirkung:** `save_reply_draft`/`save_forward_draft` lesen die Quelle
  (begrenzter Export) und folgen demselben Bindungs-/APPEND-/Verifikationspfad
  wie 5.2/5.3; Reply schreibt `In-Reply-To`/`References` exakt (nie RFC 2047),
  Forward schreibt keine Threading-Header. `save_draft` mit `--cc`/`--bcc`/
  Threading-Optionen verifiziert diese Header im Rücklesen mit; der
  `Re:`/`AW:`-Guard stoppt ohne Threading-Header vor jedem Write
  (`draft_unthreaded_reply_refused`), außer explizit `--allow-unthreaded`
  (`unthreaded_override`).
* **Journal/Idempotenz:** Ein `--idempotency-key` schreibt nur Metadaten
  (Fingerabdruck, Status, Ergebnis-Envelope) ins bestehende Draft-Journal;
  verified Retry ohne zweiten APPEND, Konflikt `draft_idempotency_conflict`,
  unklarer Vorzustand `draft_idempotency_state_ambiguous`.
* **Read-only Grenzen:** `validate_raw_draft` liest genau eine zonengebundene
  `.eml` über den bestehenden Raw-EML-Validator und schreibt weder Journal noch
  Mailbox (null Mailbox-Kommandos). `list_drafts` liest Ordner-Listing plus
  begrenzte Rohexporte und liefert Anhang-Inventar (Name/MIME/SHA-256), ohne
  Save/Delete/Expunge/Flag-Mutation.
* **Message-ID-Lookup:** `find_envelopes_by_message_id` beendet bei unvollständiger
  v1-Listung sofort ohne Header-Reads; v3 nutzt `envelope search mid:<norm>`
  serverseitig (fail-closed bei Fehler/Unterstützung) auch in
  `verify_in_target_folder`. Der Read-Pfad bewahrt `raw_message_id` exakt.
* **UIDPLUS-Löschung (Issue #184 Option a):** `delete_draft` und der Löschschritt
  von `replace_draft` verlangen unter v3 die gecachte Capability-Probe
  (`imap raw CAPABILITY`); ohne **UIDPLUS** fail-closed
  `expunge_uidplus_unsupported` vor jedem Write. Mit UIDPLUS flaggt genau ein
  `imap store` die Ziel-UID, ein begrenztes `imap raw`-Skript führt
  `UID EXPUNGE` aus, und Preflight-/Postflight-Listings erzwingen die reine
  Zielauswahl (`expunge_selection_failed` bei Abweichung ohne weiteren Write).
  v1 behält `flag add deleted` + `folder expunge`; kein Move-to-Trash.

---

## 7. Lokale Injection-Barrier (Issue #62)

- **Rein lokal, deterministisch, bounded:** nur Python-Stdlib; kein Netzwerk,
  kein Modell, keine Cloud. Scan-Fenster 256 KiB je Feld, max. 200 URLs/64
  Anhänge, max. 3 Samples je Regel/Feld (≤160 Zeichen); fixe Sortierung.
- **Fencing statt Ausführung:** `preview` wird in feste
  `<untrusted_mail_content fence_version="1" sha256="…">`-Delimiter gefasst;
  Mail-/Attachment-Tag-Spoofs werden zu `[ESCAPED_UNTRUSTED_TAG]`. Header
  bleiben typisierte Datenfelder und werden gescannt, nicht gewrappt.
- **Quarantäne-Writes:** ausschließlich unter
  `data/mail-desk/injection-quarantine/` (Data Zone `data/`); `record.json`
  und `fenced.txt` write-once, `observations.jsonl`/`index.jsonl` append-only.
  Kein `preview`-Feld, keine Roh-MIME, keine Zugangsdaten, keine absoluten
  Pfade, keine Writes unter `memory/references/`.
- **Fail-loud vor Mutation:** `draft`/`pipeline` setzen `ok: false`,
  `status: "quarantined"`; die Runner-Hülle `state: "Quarantined"`,
  `error.type: "InjectionQuarantine"`, Exit 1. `validate_execute_contract`
  stoppt `execute`, `sign_manifest`, CLI-Wrapper und inneren `dossier_apply`
  mit `injection_quarantine_present` vor Journal/Progress/Index/Log/Evidence/
  Mailbox. Ein geflaggter Lauf ist kein `inbox_zero`.
- **Additive Policy:** optionaler Workspace-Katalog (Schema 1) kann Signaturen
  nur ergänzen; fehlend = Defaults, jede Abweichung = `InjectionPolicyError`
  vor dem ersten Write. Kein Off-Schalter, keine Schwellenabsenkung.
- **Read-only-Grenze:** `inspect` bleibt mailbox-read-only; es schreibt nur die
  Quarantäne-Evidence. Die bestehenden Lock-/Review-/Write-Gates bleiben
  unverändert; `classifier.py`/Matching und `classifier_revision` bleiben
  unangetastet.

Details: L2-§39, [`objects.md`](objects.md) §7, [`processes.md`](processes.md) §7.

## 8. Kontext-Konsultation (Issue #64)

- **Rein lesend und beratend:** `core/context_consultation.py` liest ausschließlich
  Katalog- und Dossier-Dateien unterhalb des Workspace (bounded, Stdlib), schreibt
  nichts, nutzt weder Netzwerk noch Mailbox und emittiert nur workspace-relative
  POSIX-Pfade.
- **Keine Autorisierung:** Die Metadaten (`decision.artifact_candidates.events`/
  `.cloud_storage`) autorisieren keine Wissens-, Cloud- oder Task-Mutation, keinen
  Cloud-Sync, kein Anlegen von Dossiers und ändern weder Routing, Evidence noch
  Syntheseziele. Die bestehenden Lock-/Review-/Write-Gates bleiben unverändert.
- **Schreibende Synthese bleibt Agentenarbeit:** Wissensdateien ändert nur das
  LLM nach dem freigegebenen Handoff unter dem Single-Home-Vertrag; das
  Evidenzlog bleibt chronologische Nachweisspur
  ([`references/synthesis.md`](../../references/synthesis.md)).
- `classifier.py`/Matching bleiben unangetastet, `classifier_revision` rotiert nicht.

Details: L2-§40, [`objects.md`](objects.md) §8, [`processes.md`](processes.md) §8.

## 9. Sent-Items-Handoff (Issue #88)

* **Schreibreihenfolge:** Handoff (atomar, danach best-effort Verzeichnis-`fsync`) vor Sent-Index (Append mit
  `fsync`). Der Vertrag gilt für Prozess-Absturz, nicht für Stromausfall auf Plattformen ohne Verzeichnis-`fsync`
  (Windows). Eine abgerissene letzte Zeile in `sent-index.jsonl`/Ledger (auch mitten im UTF-8-Zeichen) blockiert kein
  Lesen und wird vor dem nächsten Append ins Sidecar `<datei>.torn` verschoben; vollständige Einträge bleiben.
* **Konsum-Adapter (Issue #88):** `record` schreibt genau eine, `consume` mehrere bereits ausgewertete
  Ledger-Zeilen (append = Konsum, `source: synthesis`, `outcome: synthesized|no_evidence`); beide verifizieren
  invocation-eigene Lease und Bindung an `<workspace>/data/mail-desk` vor dem ersten Append und schreiben das
  Handoff nie um. `consume` liest ein consumer-eigenes Evaluationsdokument (`kind: mail-desk.sent-evaluation`,
  personenbezogen, Consumer-Transit, nie stagen) und appendet nur `synthesized`/`no_evidence`; `not_evaluated`
  bleibt offen. Vorprüfung auf doppelte Ziele, geteilte EVID-IDs und widersprüchliche dauerhafte Identität vor
  dem ersten Write; ein fachlicher Item-Konflikt endet als `consume_blocked` (Exit 2), frühere Zeilen bleiben
  dauerhaft. `pending`/`crash-check` sind read-only und brauchen keine Lease.
* **Fail-closed:** ungültiges Manifest (`sync_invalid_count`, `backend_binding`), unkonsumiertes Handoff + weitere
  neue Items (`handoff_pending`), ungültiges/übergroßes Handoff (`handoff_invalid`, inkl. fremdes Konto und
  Feldlängen), ungültiges Ledger (`ledger_invalid`) stoppen vor jedem Write, Exit ≠ 0. Statische
  Symlink-/Hardlink-Aliase von Index, Ledger, Handoff (jeweils inklusive `<datei>.torn`-Sidecar) sind
  `sent_index_alias_invalid`/`ledger_alias_invalid`/`handoff_alias_invalid`, werden in allen Einstiegen
  **vor** Index-/State-Nutzung, Mailbox-Read und Handoff-/Index-Mutationen geprüft und sind keine transienten
  Fehler: `write_state` bleibt `none`/`state`, Handoff/Index unangetastet (`handoff.file` bleibt der
  Handoff-Pfad, `alias_file` separat), nur manuelle Reparatur/Quarantäne hilft, ein Rerun ohne Korrektur
  scheitert gleich. `alias_kind: "unverifiable"` (Permission/IO bei `lstat`) ist ebenfalls fail-closed und
  liefert `unknown`/`null`, nie „kein Alias“. Mehr als 200 neue Items
  werden in 200er-Batches committet (älteste zuerst, Rest nach Konsum, `truncated`). Jede andere Störung wird
  `sync_failed`. `write_state` unterscheidet: `none` (kein Write), `state` (nur `sent-sync-state.json`/
  Coverage-Schranke, kein Handoff/Index) und `unknown` (Schreibfehler, auch ein Handoff-Write nach möglicher
  atomarer Publikation; `new_count: null`); `partial` ist reserviert. Alle Fehler-Envelopes tragen
  `new_items`, `handoff` mit `state ∈ none|written|pending|invalid|unknown` und die dokumentierten Zähler;
  statische Aliasfehler melden `unknown`/`pending_count: null`, weil der abgewiesene Pfad nicht gelesen wird.
  Consumer-Reads (`load_ledger`, `load_pending_handoff`, `load_sent_index`, `read_handoff`) prüfen ihre
  Zieldateien statisch vor dem Lesen und fail-closed; der Classifier propagiert einen Index-Alias, statt
  `needs_reply` fälschlich auf `true` zu setzen. Ein
  scheiterndes Datumsfenster bricht den ganzen Lauf vor jedem Handoff-/Index-Write ab (`sync_window_failed`,
  `failed_dates`). `count` ist ein Item-Budget (kein Tageslimit): schon der erste nichtleere Tag über Budget
  stoppt mit `truncated`/`coverage_*` und Recovery, ohne ungedeckte Tage zu überspringen. Ein fehlender State
  bei bestehendem Index ist in allen Einstiegen fail-closed; ein verifiziertes `since` ist der exakte Start (nie
  der Watermark; leere Tage zählen; Erstlauf: persistierter Initialstart/`since`, nie über offener Coverage).
  Ein jüngeres `since` wird nicht angewendet; der Envelope meldet `since_ignored`, `since_ignored_reason` und
  `effective_coverage_start`. Rückspulungen (explizite Daten/älterer `since`/Legacy) werden
  **vor** Handoff/Index dauerhaft geschrieben; die Schranke rückt nur über zusammenhängende angeforderte Tage
  und nie über heute/Punktabfragen vor. Future `initial_start`/`covered_through`, malformed/null-both State,
  future `since`/`since` mit Zeitanteil werden vor jedem Read/Write abgewiesen; jeder originale State/Marker wird
  vor Merge geprüft, `covered_through` gleich heute vor dem Read auf gestern zurückgesetzt. Altbestand
  `initial_start:null` mit `covered_through` ist nicht sicher migrierbar und fail-closed
  (`unsafe_null_initial_migration`; Wasserzeichen beweist keine lückenlose Untergrenze); eine bloße Quarantäne
  reicht nicht. Fehlt bei bestehendem Index jede State-Datei, fail-closed `sent_initial_state_required` in
  **allen** Einstiegen und unabhängig von einem parsebaren `at`; nur ein verifiziertes `since` (exakter Start,
  nie `min(Watermark, since)`) oder ein wiederhergestellter valider State erlaubt den Resync, datierte APIs
  reichen `since` durch. Nur autorisierte Reparatur/Quarantäne mit validem Schema-JSON, keine autonome Löschung. Source-Fenster
  statt Header-Datum bestimmt Grenzen/Recovery; ungültige Header werden beim optionalen Draft-Sent-Sync nur als
  echte ISO-Datetime/ISO-Datum/RFC-2822-Daten akzeptiert (kein Fallback-Datum) und brechen keinen vollständigen
  Sync ab. Der Draft-Pfad schluckt nicht-Alias-Fehler wie bisher, propagiert aber statische
  `sent_index_alias_invalid`/`ledger_alias_invalid`/`handoff_alias_invalid`; das alte
  Marker-File wird non-destruktiv migriert. Seiten werden bis zur kurzen/leeren Seite paginiert; das
  dokumentierte „out of bound“-Ende ist eine offline nicht verifizierte **Annahme** und exakt klassifiziert,
  sonst/ nach `max_pages` volle Seiten ergeben `sent_window_truncated` (kein
  Watermark-Advance, höheres-`max_pages`-Recovery).
  Nichts wird still verworfen:
  ein Überhang > 200 wird in 200er-Batches committet (kein ID-Skip, Rest nach Konsum); die atomare
  Coverage-Schranke steht nie hinter unvollständigen Tagen; Recovery eines Tages nur über
  `sync_sent_items_by_dates_report(..., include_next_day=False, max_pages=...)` (int-/Singular-API melden
  `handoff_deferred`; nicht `sync_sent_items(dates=[D])`, das D+1 liest), nicht über `--sync-sent N`/`count`.
  Gekürzte Felder
  stehen in `truncated_fields` und werden beim Lesen gegen dieselben Grenzen validiert.
* **Sicherheitsgrenze:** Handoff-Items sind untrusted Mail-Metadaten (Betreff, Adressen); das Bundle interpretiert
  sie nicht. Single Writer über die Workspace-Lease; keine Dateisperre zusätzlich.
* **Consumer-Trigger:** `pending_count > 0` startet die Synthese; `handoff.state` `unknown`/`invalid` oder
  `pending_count: null` **blockiert** Synthese **und** `inbox_zero`-No-op bis zur manuellen Behebung. Nur
  `pending_count == 0` bei `state` `none`/`written` gilt als bekannt leer (`handoff_allows_noop`).
* **Outcome/Import/Recovery (Issue #107):** `record_no_evidence` konsumiert mit Begründungscode, aber ohne
  Vorgang/EVID-/Thread-Anker; neue Appends, Import und Recovery prüfen alle Ledger-Zeilen und stoppen bei
  Konflikt (`ledger_conflict`) statt First-line-wins. Ein wiederholter `record_synthesized`-Aufruf darf
  optionale `vorgang_ref`/`evid_id` weglassen (Wildcard); explizite Widersprüche bleiben Konflikt. Der
  Legacy-Import schreibt nur mit exaktem Dry-run-`plan_id`, verifizierter Lease und ohne Konflikt; eine von
  zwei Message-IDs geteilte EVID-ID blockiert (`evid_shared_conflict`). Ein Teilimport wird über einen
  frischen Dry-run idempotent fortgesetzt, keine Report-Sonderdatei. `recover_promotion` prüft das exakte
  Tripel `message_id` + `vorgang_ref` + `EVID-ID` (genau ein Evidence-Treffer, höchstens eine passende
  Ledger-Zeile); Teil-/Mehrdeutigkeit, fremd gebundene EVID-ID, widersprüchlicher Anker-Vorgang
  (`promotion_anchor_conflict`) oder Konflikt stoppen vor dem Write.
* **Offene Grenze:** Das Bundle macht das Consumer-Fenster zwischen dauerhafter Promotion und Ledger-Zeile
  über `recover_promotion` prüfbar; exactly-once bleibt außerhalb des Bundles, at-least-once gilt weiter.
  Ein Consumer, der die Recovery nicht aufruft, kann weiterhin doppelt promoten. Mutierende Import-/Recovery-
  Pfade binden das aufgelöste Ziel an `<workspace>/data/mail-desk` (`workspace_binding_invalid` bei fremdem
  Workspace, Traversal oder Symlink/Junction/Reparse).

# Office Intelligence — Paket System Map: Seiteneffekte (Effects)

> **Typ**: ICM Form 6 (`system-map`), Dimension: Seiteneffekte  
> **Ziel**: Vollständige Dokumentation aller Systemgrenzen, Lock-Bedingungen, Dateisystem-Garantien, Fail-Closed-Verhalten und Umwelt-Interaktionen.  
> **Gültig für**: Repository Root & konsumierende Workspaces (relativ)

---

## 1. Zero-Mutation-Garantie für das Bundle

Das Repository `office-intelligence` (einschließlich aller Unterordner in `skills/`) ist ein **statisches Code- und Dokumentations-Paket**.

* **Invariant:** Kein Skript aus dem Bundle modifiziert zur Laufzeit Dateien innerhalb von `skills/office-intelligence/`.
* **Keine Bundle-Control-Plane:** Fachliche Runtime erzeugt keinen Bundle-Zustand. Bundle-Wartung darf ausschließlich die transiente, gitignorierte `.agents/session.lock`-Lease des Shared-Skills halten (AGENTS.md); sie wird nie committed.
* **Zielort aller Mutationen:** Schreiboperationen finden ausnahmslos in den explizit deklarierten Verzeichnissen des Ziel-Workspaces statt (`memory/`, `data/`).

---

## 2. Workspace-Lock & Concurrency-Regeln

Um Race Conditions zwischen parallelen Agenten-Sitzungen (z. B. Codex, Antigravity, Claude Code) zu verhindern, unterliegen alle mutierenden Operationen dem Lock-Guard:

* **Lock-Erwerb:** Vor Beginn einer Mutation muss der ausführende Harness die Lock-Lease im Ziel-Workspace über den Nachbar-Skill `workspace-lock` besitzen.
* **Fail-Closed Guard:** Skripte rufen `require_workspace_lock()` auf:
  * Fehlt die Lease oder ist sie abgelaufen → Sofortiger Abbruch (`WorkspaceLockRequiredError`, Stopcode `WORKSPACE_LOCK_REQUIRED`).
  * Aktiver fremder Lock vorhanden → Sofortiger Abbruch; kein stilles Überschreiben.
* **Task-Desk-Writes & Adapter-Dispatch (Issue #16; Runtime Issue #191):** Vor jedem lokalen `task-desk`-Write (auch Aufnahme/Review) und vor jedem Adapter-Dispatch gilt dieselbe Lease-Prüfung über den gemeinsamen Guard `workspace-lock/scripts/workspace_lock_guard.py` mit `require_workspace_lock(..., allow_legacy=False)`; der Guard wird in place geladen, nie kopiert, und über `--workspace-lock-root` → `WORKSPACE_LOCK_ROOT` → `<workspace>/.agents/skills/workspace-lock` aufgelöst (fehlende Installation fail-closed mit Installationshinweis). Lease-/Conversation-IDs kommen aus expliziten Optionen oder `WORKSPACE_LOCK_LEASE_ID`/`WORKSPACE_LOCK_CONVERSATION_ID` und werden nie persistiert. Lock-Werte aus Mail oder Handoff werden nie übernommen, kein Reacquire/Steal/Legacy. Lock-Ownership ist keine fachliche Autorisierung. `task_preflight.py` ist strikt read-only ohne Lock; `task_reconcile.py --dry-run` schreibt nichts ohne Lock.
* **Kein Legacy-Bypass (normativ, geschlossen):** `--allow-legacy` (`allow_legacy=True`) und Umgebungs-Overrides wie `WORKSPACE_LOCK_ALLOW_LEGACY` dürfen keine Lease ersetzen. Der zuvor offene Drift in den Attachment-Fetch-/Extract-/Quarantäne-Pfaden des `mail-desk` ist mit **FR-15/MD-E1-T01 geschlossen**: `verify_workspace_lock()` wertet den Env-Override nicht mehr aus und führt keinen `allow_legacy`-Parameter mehr; die Aufrufer im Fetch-/Extract-/Cleanup-Pfad rufen den shared Guard ausnahmslos mit `allow_legacy=False` auf, und weder Env-, Parameter- noch Manifest-Werte können Legacy reaktivieren. Zulässig bleibt nur die vertrauenswürdige Lease-/Conversation-ID der Harness-Control-Plane. Detailstand inklusive Quellbezügen steht in der L2-Karte [`skills/mail-desk/docs/system-map/effects.md`](../../skills/mail-desk/docs/system-map/effects.md) §3. Der **Produktions-Preflight gegen getrackte Quarantäne ist mit FR-15/MD-E1-T02 implementiert** (`quarantine_preflight.py`; bounded read-only `git ls-files` ohne Shell mit Timeout, nach der Ownership-Prüfung und vor dem ersten Quarantäne-/Derivat-Write; jede getrackte Datei unter `data/mail-desk/attachments/` bzw. `**/.quarantine-inventory.json`/`.lock` sowie Non-Zero-Exit, Timeout und unlesbarer Index stoppen fail-closed). Der **kontextgebundene Receipt-Klassen-Guard ist mit FR-15/MD-E1-T03 implementiert** (`skills/mail-desk/scripts/core/attachment_authorization.py`; interne Maschinen-Autorisierungs-Fabrik erzeugt `receipt_class: "machine"`/`receipt_type: "attachment_auto_evaluation"` mit prozessinterner Provenienz, und der Guard weist die Maschinen-Klasse in Filing/Promotion/Export/Disposition/Apply-Discard/direktem Fetch fail-closed ab, während typenlose menschliche FR-08-Receipts unverändert gültig bleiben). Der **policygebundene Evaluierungs-Orchestrator ist mit FR-15/MD-E1-T04 als Skeleton begonnen, mit FR-15/MD-E1-T05 um die positive Auswertungsstrecke erweitert und mit FR-15/MD-E1-T06 um die fail-closed Fehler-/Reason-Matrix geschlossen** (`skills/mail-desk/scripts/core/attachment_evaluation.py`): `attachment_evaluate` revalidiert echte MIME-Kandidaten, prüft **vorab** den kanonischen Workspace-Lock (`attachment_fetch.verify_workspace_lock`, kein I/O davor), mintet und prüft die interne Maschinen-Autorisierung im `evaluation`-Kontext und übergibt erst danach den nicht-autoritativen `capability.to_dict()`-Snapshot als strukturellen `approval_receipt` an das unveränderte `op_attachment_fetch` (eigener Lock-/Preflight-/Drift-Check bleibt bestehen). Unter **einer** `run_id` je Mail laufen `fetched` und `already_fetched` identisch durch `extract_attachment_content`; aus den angereicherten Envelopes und den kanonisch gebundenen Parts entsteht **ein** `build_attachment_analysis_handoff(default_materiality="required_for_decision")`, das vor der Rückgabe mit `validate_attachment_handoff` validiert wird. Der Erfolgs-Envelope ist `{"attachment_evaluation": {…}, "attachment_analysis_handoff": {…}}`: erfolgreich `completed`/`handoff_ready`/`auto_evaluated` mit sicheren `files[]`; ein validierter `blocked_on_required_attachment`-Handoff bleibt `completed`/`still_ambiguous` (niemals `supplementary`). **Mit FR-15/MD-E1-T06 ist die negative Fehler-/Reason-Matrix implementiert:** nur exakt erwartete kanonische Ausnahmen (fehlender/fremder Lock, aktiver Inhalt/disallowed Extension, MIME-/Extension-Drift, getrackte Quarantäne/Preflight, Quote, Identity-/Hash-Drift, Kollision/Inventar, Symlink-Escape) und der terminale Extraktionsstatus `extraction_failed` werden auf bounded `failed`-Envelopes abgebildet (`lock_unavailable`, `policy_blocked`, `quota_exceeded`, `fetch_failed`, `extraction_failed`, `handoff_invalid`) mit `authorization: "not_applicable"`, leerem `files[]`, `used_for_classification: false`, `classifier_revision: null`, ohne Handoff-Geschwister und ohne Exception-Text/Rohinhalt/absoluten Pfad; kanonisch gültige, aber unvollständige erforderliche Evidenz (`corrupt_attachment`/`attachment_conversion_unavailable`) bleibt `required_for_decision` und endet `completed`/`still_ambiguous`. Jede `DraftManifest`-Installation bleibt MD-E2; Promotion-/Export-Laufzeitpfade existieren weiterhin nicht. Mit **FR-15/MD-E1-T07** ist MD-E1 als Paket abgenommen: ein hermetischer End-to-End-Test belegt Inspect → policygebundenen Fetch → begrenzte Extraktion → validierten Handoff bei null Mailbox-/Promotion-/Export-/Dispositions-Writes und blockiert zugleich alle bestehenden Downstream-Mutationsseams; Reklassifikation und `DraftManifest`-Installation bleiben **MD-E2**; MD-E2-T01, MD-E2-T02 und MD-E2-T03 (fail-closed-Härtung, kanonische Handoff-Revalidierung, AST-/Katalog-/Hash-gebundene Revision, deterministische `already_fetched`-Idempotenz und opt-in `inspect`-`manifest_proposal` über denselben Item-Flow mit `manifest_file`-Grenze) sind implementiert; mit **FR-15/MD-E2-T04** ist die Paketabnahme über den hermetischen Akzeptanztest `skills/mail-desk/tests/test_batch_runner_mde2_acceptance.py` abgeschlossen (ein einziger realer Pfad Body/Full-Read → mehrdeutig → realer `text/plain`-Anhang → genau eine `untrusted_external`-Neuklassifikation → persistiertes Projekt-`DraftManifest` mit bounded `attachment_evaluation`, `used_for_classification: true` und 64-Hex-`classifier_revision` bei null Mailbox-/Netzwerk- und null Execute-/Promote-/Export-/Filing-/Dispositions-/Katalog-/Cloud-Seiteneffekten). **FR-15 ist geschlossen.**

---

## 3. Dateisystem-Sicherheit & Integrität

### 3.1 Atomare Schreiboperationen (Replace-Semantik)
Keine schreibende Skriptoperation schreibt direkt in eine bestehende Zieldatei:
1. Schreiben der Daten in eine temporäre Datei (`tempfile.NamedTemporaryFile`) im selben Verzeichnis (selbes Dateisystem/Mount-Point).
2. Vollständiges Flush und Sync auf Disk.
3. Atomarer Austausch via `os.replace()`.
4. **Garantie:** Bei einem Prozessabbruch, Stromausfall oder Timeout bleibt die bestehende Datei entweder im Originalzustand erhalten oder wird vollständig ersetzt. Es entstehen keine unvollständigen oder korrupten JSON-/Markdown-Dateien.

**Task-Desk-Register (Issue #16; Runtime Issue #191):** `review-queue.json` und
`created-tasks.json` werden **je Datei** atomar via `tempfile` + `os.replace`
geschrieben (UTF-8, `indent=2`, LF); Parse-/Schemafehler bewahren die bestehenden
Bytes. Es wird **keine** Multi-File-Transaktion und **keine** SaaS-Atomarität
behauptet (keine Exactly-once-Semantik); ein Dispatch mit unbekanntem Ausgang
(Timeout, non-zero, malformed, fehlende Task-ID, Fehler beim `created`-Index-Write)
endet `dispatch_unknown` ohne blindes Retry und ohne false `dispatched`/`created`.
`task_reconcile.py` schreibt `status: closed`/`closed_at` nur nach Guard-Erfolg und
nur bei Änderungen; `projects.json` wird nie automatisch umgeschrieben. Der
Todoist-Adapter (`create_task.py`/`list_tasks.py` via bounded Timeout;
`--todoist-cache` ohne Subprozess) liest nie Secrets; `update_task.py`/
`close_task.py` werden nicht aufgerufen, und `todoist-api`-Änderungen sind
Follow-up außerhalb von Issue #191.

### 3.2 Pfad-Disziplin & Relativität
* Generell **keine absoluten Host-Pfade** (`C:\Users\...`, `/home/...`) in generierte JSON-Dateien, Kataloge oder Evidenzprotokolle schreiben.
* Alle Pfadreferenzen innerhalb von Katalogen und Indizes sind **relativ zum Workspace-Root** zu halten (Portabilität und Vermeidung von Datenlecks bei Git-Push).

### 3.3 Event-Writer: begrenztes No-Clobber (Issue #14)

Abweichend von Replace-Semantik werden neue Event-Outputs exklusiv gestagt und
per `os.link` ohne Überschreiben veröffentlicht, danach alle Dateiidentitäten
und Bytes verifiziert. Es gibt kein Crash-Gesamttransaktionsversprechen oder
Journal. Rollback nur eigener unveränderter neuer Dateien/Verzeichnisse unter
weiterhin eigener Lease und erneut geprüften Elternketten; Lease-Verlust oder
fremde Änderungen hinterlassen gegebenenfalls expliziten Recovery-Bedarf.
Teilbestände, leere Zielverzeichnisse und Staging-Reste stoppen vor neuem Apply.
Shared Guard bleibt in place (`allow_legacy=False`); explizite Dependency-Wahl
ist vertrauenswürdige Operator-Konfiguration, nie Inhalt des Work-Orders.
Kataloge/Outputs werden auf Reparse-/Hardlink-/Pfad-Escapes geprüft. Untrusted
Markdown/HTML wird inert gerendert. Keine Race-Freiheit gegen einen gleichzeitig
umhängenden bösartigen Dateisystemakteur; keine fachliche Freigabe aus Hashes.
Normative Entwurfs-/Bootstrap-Zulassung ist High Risk und erfordert User-Merge.

### 3.4 Meeting-Writer: Journal statt Gesamttransaktion (Issue #35)

Der kanonische Meeting-Writer (`skills/meeting-desk/scripts/ingest_meeting.py`)
erstellt neue Artefakte no-clobber und ersetzt generierte Dateien nur gegen den
im Ownership-Record (`data/meeting-desk/ownership.json`) gebundenen SHA-256;
Raw-Transkripte sind unveränderlich, nicht Writer-eigene Dateien werden nicht
überschrieben. Vor der ersten Mutation wird ein integritätsgesichertes Journal
unter `data/meeting-desk/journal/` mit Stage-Hashes, Vor-/Nachzuständen und
Register-/Ownership-Prestate geschrieben; das Register ist der letzte
Erstell-/Update-Schritt, alte Pfade eines Reroutings werden erst danach gelöscht.
`null` in Record-Artefakten ist „nicht geliefert“, nie Löschen: bestehende
registrierte Pfade/Bytes (auch Raw und menschlich abgeleitete Clean-Fassung)
bleiben bei partiellen Updates erhalten; ein Rerouting mit unvollständigem
Snapshot wird vor Mutation abgewiesen. Ein offenes Journal blockiert jede
mutierende Operation (`recovery_required`,
Exit 3); `--inspect` ist read-only, `--recover` explizit, lease-gebunden,
forward-only und stoppt bei fremden Bytes/fehlenden Zielen. Unbekannte
Journal-Verzeichnis-Einträge und Stage-Orphans werden nie durchsucht oder
gelöscht, sondern blockieren bytegenau erhaltend. Nur journalgebundene,
hash-/pfadgeprüfte eigene Stage-Dateien werden entfernt. Die Lease wird vor
jedem mutierenden Schritt erneut geprüft; CLI-stdout ist UTF-8-bytesicher. Der
lokale Datei-Eingang (`--local`) nutzt denselben Writer und verschiebt Quellen
erst nach der Register-Publikation. Es wird **keine**
Multi-File-ACID-/Power-Loss-Garantie, keine Race-Freiheit gegen bösartige
gleichzeitige Dateisystemakteure und keine globale Snapshot-Isolation für nicht
journalbewusste Leser behauptet.

---

### 3.5 Calendar-Writer: Zwei-Phasen-Write, ETag-Preconditions & Recovery-Journal (Paket CD-3)

- **`write_policy`-Schutz:** Kalender, die in `.agents/calendar-desk-backend.json` mit `write_policy: "read_only"` konfiguriert sind, verweigern jede schreibende Planung oder Ausführung fail-closed mit Stopcode `CALENDAR_WRITE_FORBIDDEN` (Exit-Code 2).
- **Zwei-Phasen-Write (`plan` -> `apply`):**
  - Kein unautorisierter Direkt-Write: Jede Mutation muss zuerst als Plan unter `data/calendar-desk/proposals/<plan_id>.json` manifestiert werden.
  - Erst der `apply`-Schritt führt HTTP-Mutationen (PUT/DELETE) unter Schutz des Recovery-Journals `data/calendar-desk/journal/<plan_id>.json` aus.
  - Deterministische Exit-Codes: 0 (Completed), 1 (Failed/Error), 2 (PreconditionFailed/Conflict/412/WriteForbidden), 3 (RecoveryRequired).
- **ETag-Preconditions & 412-Konflikterkennung:**
  - Erstellung erzwingt `If-None-Match: *`. Existiert bereits eine Ressource am Zielpfad, liefert der Server HTTP 412 und der Writer bricht ohne Überschreiben fremder Ereignisse ab (Exit-Code 2).
  - Updates/Löschungen erzwingen `If-Match: "<etag>"`. Weicht der Server-Zustand ab, verhindert HTTP 412 das unbemerkte Überschreiben konkurrierender Änderungen (Exit-Code 2).
- **Workspace-Lock-Erzwingung:**
  - Der `apply`-Schritt verifiziert die Lock-Ownership zwingend via `require_workspace_lock(allow_legacy=False)`. Ohne aktive Lease stoppt der Schreibprozess vor jedem Netzwerkaufruf.
- **Untrusted Calendar Content Fencing:**
  - Kalenderinhalte aus fremdem Ingress (SUMMARY, DESCRIPTION, LOCATION, ATTENDEE) werden deterministisch mit `<untrusted_calendar_content>` eingezäunt, um Prompt-Injections in nachgelagerten LLM-Kontexten zu neutralisieren.

---

## 4. Externe Subprozesse & Adapter-Grenzen

Das Bundle steuert bei Bedarf externe CLI-Tools an, kapselt diese jedoch strikt:

| Werkzeug | Verwendung | Sicherheits- & Laufzeit-Grenze |
| :--- | :--- | :--- |
| **Himalaya** | E-Mail-Fetch & Search (`mail-desk`) | Strikter Prozess-Timeout; kein interaktiver Konfigurations-Wizard (`himalaya_config_missing` stoppt sofort); keine Shell-Expansion. |
| **Pandoc** | Markdown-Konvertierung (`cloud-atlas`) | Subprozess mit isolierten Argumenten und Timeout; keine Ausführung von eingebetteten Skripten. |
| **LibreOffice** | Headless-Konvertierung (`cloud-atlas`) | Ausführung im Headless-Modus (`--headless --convert-to`); Isolation vor GUI-Abhängigkeiten. |
| **Tesseract OCR** | PDF/Bild-Texterkennung (`cloud-atlas`) | Beschränkt auf lokale Bildanalyse; Fallback auf Originaldatei bei Nichterreichbarkeit. |
| **PyMuPDF** | AcroForm-Formularfelder lesen (`cloud-atlas`, optional) | In-Prozess-Bibliothek (kein Subprozess), rein lesend; fehlt die Abhängigkeit, bleibt der Mirror unverändert (kein `conversion_required`). Legacy-Alias `fitz` als Fallback. |
| **Todoist (`todoist-api`)** | Task-List/Create (`task-desk`) | Externer Skill, unverändert; Skriptverzeichnis via Option/Env/Installationspfad, bounded Timeout, kein Shell, keine Secrets; Fehler/unklarer Ausgang ⇒ `dispatch_unknown` ohne Retry; `--todoist-cache` ersetzt den Subprozess. `update`/`close`/Section-Listings sind Follow-up. |

---

## 5. Sub-Skill-spezifische Effekte (Verweise)

Vertiefende systemspezifische Schutz- und Isolationseffekte sind in den L2-Effektkarten dokumentiert:

* **Mail-Desk Deep Dive:** [`../../skills/mail-desk/docs/system-map/effects.md`](../../skills/mail-desk/docs/system-map/effects.md)  
  *(Windows Reparse-Point-Blockade 0x400, Symlink-Bann, Filterung verbotener Inhalte in Metadaten/Receipts, Inventory-Lock, Monotone Discard-Recovery-Integrität, Fail-Closed Drift-Abbruch, additive Draft-Integration mit genau einem `attachment_evaluation` je Item und content-addressed `classifier_revision` FR-15/MD-E2-T01, fail-closed-Härtung mit kanonischer Handoff-Revalidierung, `still_ambiguous`-Erhalt und deterministischer `already_fetched`-Idempotenz FR-15/MD-E2-T02, opt-in `inspect`-`manifest_proposal` ohne neuen Schreibpfad und mit `manifest_file`-Grenze FR-15/MD-E2-T03, MD-E2-Paketabnahme mit hermetischem Real-Pfad-Nachweis bis zum persistierten Projekt-`DraftManifest` FR-15/MD-E2-T04, gebundene Draft-Diagnose Issue #19 mit festem Kindfilter, begrenztem fail-closed Parser, einem einzigen Prozess und Secret-freier additiver Evidenz; lokale Injection-Barrier Issue #62: deterministisches Fencing/Scan vor dem Agent-Context, Quarantäne-Evidence unter `data/mail-desk/injection-quarantine/`, hash-gebundenes `injection_quarantine_present`-Gate, L2 §39)*
* **Cloud-Atlas Deep Dive:** [`../../skills/cloud-atlas/docs/system-map/effects.md`](../../skills/cloud-atlas/docs/system-map/effects.md)  
  *(Schutz signierter PDFs vor In-Place-Mutation, Differenzierung `enrich_source` vs. `local_derivative`, Tool-Timeouts, optionale AcroForm-Formularfelder-Extraktion mit robusten Widget-/Iterator-/Dokument-Guards, begrenztem Status-/Warnungs-Vertrag und reserviertem generated Feld Issue #20)*
* **Calendar-Desk Deep Dive:** [`../../skills/calendar-desk/docs/system-map/README.md`](../../skills/calendar-desk/docs/system-map/README.md)  
  *(CalDAV-Client, RFC-5545-Codec, Free/Busy-Engine, ETag-Preconditions, Recovery-Journal, Injection-Fencing)*

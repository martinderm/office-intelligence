# mail-desk Batch-Runner Referenz & JSON-Schema

Dokumentation und Spezifikation für [`scripts/mail_desk_batch_runner.py`](../scripts/mail_desk_batch_runner.py).

## Zweck & Architektur

Der Batch-Runner bündelt mehrstufige E-Mail-Verarbeitungsabläufe in **einem Python-Aufruf**, um Token-Verbrauch (ein Aufruf statt vieler Tool-Aufrufe) und Freigabeaufwand (genau **ein** Shell-Befehl pro Batchlauf) zu senken sowie:
1. **Idempotenz & atomare Konsistenz:** Routing, Zielordner-Verifikation, atomarer Index-Upsert (`final-location-index.json`), Protokoll (`action-log.jsonl`) und Evidence-Pflege (`evidence/YYYY-MM.md`) in einer geschlossenen Transaktionskette.
2. **Aufräumlogik:** Das temporäre Eingabemanifest unter `data/mail-desk/` wird nach fehlerfreier Ausführung automatisch gelöscht (`delete_input_on_success: true`).
3. **H4-Recovery:** `batch-recovery-journal.json` hält pro Batch und normalisierter
   Message-ID die Phasen `selected`, `copy_started`, `copied`, `verified`,
   `delete_started`, `source_deleted`, `indexed`, `logged`, `evidenced` und
   `complete` fest; `aborted` und `partial` sind explizite Endzustände (`SIGINT`
   und Timeouts im Execute-Lauf enden sichtbar als `aborted`, nie als Erfolg
   oder dauerhaftes `running`). Ein
   Delete-Fehler schreibt stattdessen `delete_failed` mit `delete_error` und
   `deleted_from_source: false` (`source_deleted` nur bei Erfolg). Nur
   journal-eigene Temp-Siblings werden aufgeräumt; Manifeste/fremde Dateien bleiben
   Recovery-Evidenz. Ein Resume liest die gesamte Phasenhistorie und beginnt exakt
   mit dem ersten noch fehlenden Schritt. Jeder Journal-Write ersetzt das Ziel
   atomar; blockiert unter Windows ein fremdes Handle den Austausch (`WinError 5`),
   wird nur der Replace begrenzt wiederholt (höchstens 5 Versuche, rund 0,4 s) und
   danach als `AtomicReplaceError` (`atomic_replace_failed`) gemeldet — das letzte
   gültige Journal bleibt unverändert erhalten.
4. **Kontrollierter Einstieg:** Ein Auftrag über N Mails erzeugt zuerst einen
   regelbasierten, hash-gebundenen Manifest-Entwurf (`draft`); erst nach
   sichtbarer Review führen `execute` und `verify` aus. `pipeline` ist
   nur Vorbereitung: Sie liefert einen Pending-Draft, führt aber weder
   Sent-Synchronisation noch Execute oder Verify aus.

### Implementierungsstruktur

Der Runner bleibt Eigentümer von CLI, Konfiguration, Dispatch und kanonischem Ergebnis-Envelope; die Handler liegen unter `scripts/core/modes/` (`search`, `resolve` direkt re-exportiert, die übrigen über Kompatibilitäts-Fassaden). So bleiben Imports, Patches, Modus-Aliase und Cleanup-/Manifest-/Sent-Index-/Mutations-/Konsistenz-Semantik stabil, ohne Importzyklus.

### Workspace-Bindung und Transport-Readiness

Jeder Workspace mit Mailbox-Modus deklariert genau eine credentials-freie Bindung
unter `.agents/mail-desk-backend.json`:

```json
{"schema_version": 1, "backend": "himalaya", "account": "primary"}
```

`account: null` bedeutet den lokalen Himalaya-Standardaccount. Die Datei enthält keine
Zugangsdaten und ist die alleinige Quelle für Backend und Account; Apps/Connectoren, ein
Manifest oder `--account` dürfen keine abweichende Auswahl treffen. Ein gleichlautender
`--account`-Wert ist eine überprüfte Anfrage, nie eine Auswahl; ein abweichender Wert
stoppt. Ein im Draft-/Dossier-Manifest enthaltener Account bleibt Teil der Reviewbindung
und muss exakt übereinstimmen.

Nach gültigem H2-Vertrag vor `execute` und der lesenden `pipeline` führt der Runner mit
genau diesem Account/Quellordner ein read-only
`himalaya -o json envelope list -f <folder> -s 1` (10 s, kein Retry) aus; nur eine
parsebare JSON-Liste (auch leer) ist gültig. Das kanonische `mailbox_readiness`-Envelope
stoppt bei ungültiger Konfiguration, falschem Account, fehlendem Adapter, Timeout,
Connectivity-Fehler oder ungültiger Minimalantwort vor jeder Progress-, Index-, Log-,
Evidence- oder Mailbox-Mutation.

---

## Einheitliche Standard-Dateinamen

Unter `data/mail-desk/` gelten folgende Standard-Dateinamen:

| Dateityp | Standard-Pfad | Modus | Zweck & Lebenszyklus |
|---|---|---|---|
| **Inspektions-Anforderung (Input)** | `data/mail-desk/batch-inspect.json` | `inspect` | Temporäres Eingabemanifest zum Vorfiltern; wird bei Erfolg automatisch gelöscht. |
| **Inspektions-Ergebnis (Output)** | `data/mail-desk/batch-inspected.json` | `inspect` | `inspect`-Ausgabe; `draft`-Reuse nur mit Message-ID, `oldest`+`skip_known`. |
| **Entwurf-Anforderung (Input)** | `data/mail-desk/batch-draft.json` | `draft` | Erzeugt einen vollständigen `batch-manifest.json`-Entwurf aus Katalogen. |
| **Ausführungs-Manifest (Input)** | `data/mail-desk/batch-manifest.json` | `execute` | Temporäres Arbeitsmanifest (Routing, Logging, Evidenz); wird bei Erfolg gelöscht. |
| **Pipeline-Anforderung (Input)** | `data/mail-desk/batch-pipeline.json` | `pipeline` | Liest/klassifiziert; liefert nur einen Pending-Draft im Ergebnis, keine Batch-Mutation. |
| **Ausführungs-Ergebnis (Output)** | `data/mail-desk/batch-result.json` | `execute` | Optionales Protokoll des Batch-Laufs. |
| **Verifikations-Anforderung (Input)** | `data/mail-desk/batch-verify.json` | `verify` | Message-IDs/Batch-Files zur Konsistenzprüfung (Index, Log, Evidenz, Ordner). |
| **Such-Anforderung (Input)** | `data/mail-desk/batch-search.json` | `search` | Suchauftrag nach Text oder Message-IDs über mehrere Ordner. |
| **Falllösungs-Anforderung (Input)** | `data/mail-desk/batch-resolve.json` | `resolve` | Schließt und archiviert offene Fälle aus `replies-needed.jsonl`/`pending-review.jsonl`. |
| **Recovery-Anforderung (Input)** | `data/mail-desk/batch-reconcile.json` | `reconcile` | Wiederanlauf-Bericht; mailbox-read-only; abgeschlossener Lauf entfernt konsumierte `batch-inspected.json`-Einträge. |
| **Dossier-Anforderung (Input)** | `data/mail-desk/batch-dossier-request.json` | `dossier` | Mailbox-read-only Auswahl eines routingfähigen Projekts; Eingabe bleibt zur Review. |
| **Dossier-Ergebnis (Output)** | `data/mail-desk/batch-dossier.json` | `dossier` | Lokale, reviewbare Ausgabe eines katalogbasierten `inspect`-Folgeauftrags; keine Mailbox-Aktion. |
| **Dossier-Apply-Anforderung (Input)** | `data/mail-desk/batch-dossier-apply.json` | `dossier_apply` | Menschlich freigegebener, hash-gebundener Execute-Request für genau ein Projekt; bleibt Approval-Receipt. |
| **Dossier-Synthese-Anforderung (Input)** | `data/mail-desk/batch-dossier-synthesis-request.json` | `dossier_synthesis` | Hash-gebundener Snapshot eines erfolgreichen Dossier-Apply-Ergebnisses; bleibt zur Review. |
| **Dossier-Synthese-Auftrag (Output)** | `data/mail-desk/batch-dossier-synthesis.json` | `dossier_synthesis` | Lokaler, quellengebundener LLM-Arbeitsauftrag; keine Synthese/Wissensmutation. |
| **Dossier-Handoff-Anforderung (Input)** | `data/mail-desk/batch-dossier-handoff-request.json` | `dossier_handoff` | Hash-gebundener abgeschlossener Synthese-Review; bleibt zur Review. |
| **Dossier-Handoffs (Output)** | `data/mail-desk/batch-dossier-handoff.json` | `dossier_handoff` | Lokale, projektgebundene Übergaben an Cloud-Atlas und Task-Desk; keine externe Operation. |

### Ablage-Norm für Seitenartefakte

`data/mail-desk/batch-recovery-journal.json` und
`data/mail-desk/batch-manifest.json` bleiben strikt unter `data/mail-desk/`.
Eine **Kopie** des geschlossenen Recovery-Journals darf nach
`data/mail-desk/archive/YYYY-Www/` wandern (ISO-Woche wie `resolve`), das Journal
bleibt. Synthese-Markdown entsteht **ausschließlich** an den
Handoff-Zielen `memory/references/projects|topics/<decision.id>/…`, nie im
Workspace-Root oder anderswo.

---

## CLI-Aufrufe & Parameter

```bash
# Standard 1: Draft für genau fünf Kandidaten
python3 scripts/mail_desk_batch_runner.py --draft 5 --order oldest

# Standard 2: Nach Review und Hash-Receipt den geprüften Draft ausführen
python3 scripts/mail_desk_batch_runner.py --input data/mail-desk/batch-manifest.json

# Standard 3: Anschließend gezielt verifizieren
python3 scripts/mail_desk_batch_runner.py --input data/mail-desk/batch-verify.json

# Pipeline-Vorbereitung (optional gefiltert), danach Draft separat reviewen/ausführen
python3 scripts/mail_desk_batch_runner.py --pipeline 50 --order oldest
python3 scripts/mail_desk_batch_runner.py --pipeline 50 --query 'from partner@example.org'

# Direkte Inspektion
python3 scripts/mail_desk_batch_runner.py --inspect 50 --order oldest

# Neuesten Unterbrechungsjournal-Lauf ausschließlich prüfen
python3 scripts/mail_desk_batch_runner.py --reconcile

# Mailbox-read-only Dossier-Folgeauftrag für ein exakt katalogisiertes Projekt
python3 scripts/mail_desk_batch_runner.py --dossier meshe --max-count 50
```

### Argumente

| Argument | Kurzform | Beschreibung |
|---|---|---|
| `--input <PFAD>` | `-i` | Pfad zur temporären JSON-Eingabedatei (Standard je Modus, z. B. `batch-manifest.json`). |
| `--pipeline [N]` | `-p` | Nur Inspect/Classify für N Mails; Pending-Draft in `data.draft`, keine Ausführung. |
| `--draft [N]` | `-d` | Inspiziert N unverarbeitete Mails, schreibt `batch-manifest.json`-Entwurf. |
| `--expected-count <N>` | | Bindet für `--draft` die erwartete Kandidatenzahl (muss dem Draft-N entsprechen). |
| `--allow-fewer` | | Erlaubt für `--draft` nach Review weniger als `expected_count`, nie mehr. |
| `--inspect [N]` | | Inspiziert N Mails und schreibt `batch-inspected.json`. |
| `--dossier <PROJECT_ID>` | | Mailbox-read-only, katalogbasierter `inspect`-Folgeauftrag für exakt ein routingfähiges Projekt. |
| `--max-count <1..50>` | | Strikte Obergrenze für den `--dossier`-Inspect-Auftrag (Standard: 50). |
| `--order <oldest\|newest>` | | Verarbeitungsreihenfolge nach Alter (Standard: `oldest`). |
| `--folder <ORDNER>` | `-f` | Quellordner im Postfach (Standard: `INBOX`). |
| `--skip-known` / `--no-skip-known` | | Überspringt eine Mail nur bei **eigener** normalisierter Message-ID in `final-location-index.json`/`items` (Standard: `True`); Thread-Replies bleiben sichtbar. |
| `--transport-start-budget <N>` | | Explizites Prozessstart-Budget je Lauf (positiv; Default 10000); nur mit `--inspect`/`--draft`/`--pipeline`. |
| `--query <AUSDRUCK>` | `-q` | Himalaya-Suchausdruck für `inspect`/`draft`/`pipeline`, bis zum Envelope-Abruf weitergereicht; nicht mit `--date` kombinieren. |
| `--date <YYYY-MM-DD>` | | Exakter Himalaya-Datumsfilter für `inspect`/`draft`/`pipeline`; nicht mit `--query` kombinieren. |
| `--min-confidence <high\|medium\|low>` | | Historische Pipeline-Option; erteilt keine Ausführung und filtert keine Review-Kandidaten. |
| `--stdin` | | Liest das JSON-Manifest aus der Standardeingabe. |
| `--account <NAME>` | `-a` | Wählt/übersteuert den Account nicht; muss, falls gesetzt, exakt `.agents/mail-desk-backend.json` entsprechen. |
| `--data-dir <PFAD>` | | Pfad zum Datenverzeichnis (Standard: `data/mail-desk/`). |
| `--index <PFAD>` | | Pfad zur `final-location-index.json`. |
| `--keep-input` | | Verhindert das automatische Löschen des Eingabefiles bei Erfolg. |
| `--reconcile` | | Read-only Recovery-Report für den neuesten Journal-Lauf. |
| `--apply` | | Nur mit `--reconcile`: `apply_local_repairs: true` plus explizite CLI-Approval-Receipt; nie eine Mailbox-Mutation. |
| `--approved-by <NAME>` | | Nur mit `--apply`: Reviewer im Receipt (Default `cli-operator`). |
| `--workspace-lease-id <ID>` | | Delegiert die Consumer-Workspace-Lease an die Anhang-Bewertung; nur mit `--draft`/`--inspect`. |
| `--workspace-conversation-id <ID>` | | Optionaler Conversation-Kontext der delegierten Lease; nur mit `--draft`/`--inspect`. |

---

### Filter, Reihenfolge und bekannte Nachrichten

`--query`/`--date` gelten für `inspect`/`draft`/`pipeline` und die gleichnamigen
Manifestfelder, sind gegenseitig exklusiv und außerhalb dieser Modi ein Argumentfehler.
Gefilterte Ergebnisse werden nach geparsten RFC-5322-Daten chronologisch geordnet;
nicht parsebare Daten folgen am Ende. Bei
`skip_known: true` erweitert der Runner das Abruffenster aufsteigend bis 2.500 Envelopes,
beginnend beim Doppelten des Targets (mindestens 25); Targets über 2.500 erhalten einen
abschließenden Abruf in Zielgröße statt stiller Begrenzung. Prozessfehler oder ungültiges
Envelope-JSON sind Fehlerzustände, nie ein leeres Ergebnis.

`skip_known` gilt identisch für `inspect`/`draft`/`pipeline`; `--no-skip-known` wird
nicht durch einen internen Default überschrieben. Skip-Autorität ist allein die eigene
normalisierte Message-ID in `final-location-index.json`/`items`; der
Signaturindex ist nur ein nicht-autoritativer Hinweis und löst weder
`known_count`/`known_location` noch einen Skip aus. Thread-Replies bleiben lesbar;
`signature_hint` ist nicht autoritativ (kann im Inspect-Output erscheinen, wird
aber nicht als Index-/Journal-/Evidence-Entscheidung übernommen); der
`(subject, "")`-Fallback gilt nur für eindeutige Subjekte.

#### CLI-Batch-Skip über `envelope thread` und Transportzähler

Bei `skip_known` startet jeder Scan genau einmal
`himalaya envelope thread -f <folder> -o json` (60 s, kein Retry) und baut eine
prozesslokale Map `Envelope-ID -> Message-ID`; kein zweiter IMAP-Transport,
keine Credentials, keine Persistenz über den Scan hinaus. Ein Einzel-Read
entfällt nur, wenn die Map gleiche `id` und identisches `subject` bindet **und**
die Message-ID in `final-location-index.json` steht. F1: nur ein Prozess mit
Exit 0, gültigem JSON-Array aus `[source, target, weight]`-Tripeln und innerhalb
des Timeouts liefert eine Map, sonst wird sie ganz verworfen; jede Position muss
die Form `[Node-Objekt, Node-Objekt, Ganzzahl 0..255]` haben. F2: dezimale
`id != "0"` ohne Leerraum, genau eine wohlgeformte Message-ID auf der normalisierten Form
(ein `@`, keine Leer-/Steuerzeichen oder `<`/`>`, nichtleere Seiten, nicht
`generated`); eine wiederholte `id` bleibt nur, wenn alle Vorkommen gültig und
identisch sind, sonst entfällt sie samt ungültiger Duplikate. F3: sonst
Einzel-Read. F4: ein Treffer erzeugt nie gesammelte Daten und fließt nie in
Index/Journal/Evidence/Anhänge. F5: fehlende ID ist unbekannt und wird gelesen.
F6: der zweite Transportfehler bricht
mit `mailbox_transport_blocked` ab; kein weiterer Prozessstart.
Ein Timeout von `message read`/
`message export` je Envelope ist Item-Fehler
(`read_error_reason`) und lässt den Lauf (Preview-Fail-safe)
weiterlaufen; fünf Item-Timeouts ohne erfolgreichen Befehl dazwischen
blocken (`consecutive_item_failures_without_progress`). Netz-/Start-/Stdin- und
Nicht-Item-Timeouts behalten F6. Start-Budget
`transport_start_budget`/`--transport-start-budget`, Default 10.000.
Session: `inspect`/`draft`/`pipeline`;
Classifier-Full-Read/Attachment-Raw-MIME reichen F6 durch; F6: keine
Manifest-/Inspect-Ausgabe. `transport_stats` meldet Starts/Retries/Fehler,
`command_telemetry` (letzte 20 Dauern, `last_exit_code`,
`last_reason_code`) und `block_trigger` (Klasse, Envelope-ID, Dauer, Exit,
Reason; `transport_trigger`). Additiv `starts_by_purpose` je Start:
`thread_map`, `list`, `scan_preview`/`scan_inventory`,
`full_read`/`full_inventory`, `evaluation_raw`, `id_fallback`, sonst `other`.
Der Draft bindet `allow_eml_details` (Config-Schlüssel, Default `True`,
Owner-Freigabe 2026-11-25, validiert vor jedem Mailboxzugriff) an beide
Scan-Schleifen; Helper-/API-Default bleibt `False`, explizites `false` ist der
Opt-out. Die Live-A/B-Messung läuft separat in boku-user; die goldenen Paare
bleiben ein Modell, keine Live-Referenz.
Die P1-Eingabeklasse ist **erweitert** (Issue #103 P1ext): Header-Folding,
RFC 2047, Adressnormalisierung auf die CLI-Darstellung, ein eindeutiger
`text/plain`-Teil in `multipart/alternative`/`mixed`/`related`, Charset pro Teil
und Preview-Truncation auf `preview_lines`; die ursprüngliche Referenz fand
0/7 Treffer, die Erweiterung ist beabsichtigt, aber nicht live-belegt. P1parity
gleicht die reale Feldparität an: CLI-stdout-Semantik inkl.
Terminator-Schlusszeile (M09-gestütztes Modell), Adressform ohne Anzeigenamen
(`<>` entfernt; Gruppe/Kommentar/leeres Element/`casefold`-Duplikat, zitierter
Local Part (`"a,b"@x.test`), Komma im Angle-Block (`Name <a@x,b@y>`)
ausgeschlossen), `References` mit Klammern nur bei einer ID, sonst ohne, Guard
(Komma, angrenzende/unbalancierte Klammern) (`In-Reply-To` unverändert), `Date`
nur in der verankerten Referenzform `Thu, 01 Jan 2026 00:00:00 +0000`
(Wochentag konsistent). **Einzelanhang:** `Content-Disposition: attachment`,
Nicht-Bild-/Octet-`Content-Type`, `filename == original_filename`
ohne Pfadanteil, belegbarem `downloads-dir`; nach den Body-Zeilen und vor der
Terminator-Zeile, dann `preview_lines`. Mehrfachanhang, Inline-Bilder,
octet-stream, unbelegte Konfiguration `None`; P1 aktiv, je Einzelanhang-Treffer
ein vermeidbarer Read weniger. Ein qualifizierter Kandidat nutzt den
Inventar-Export als Preview (1 Start statt 2), sonst Export + Read ohne
Re-Export, `has_attachment=False` bei genau einem Read (dort ist der P1-Zweig
strukturell unerreichbar).

**P2 — Quellen-Reuse im frischen Draft-Scan:** Der Draft hält die Scan-EML-Bytes
eines frischen Scans im Speicher, identisch gebunden (EML-eigene
Message-ID); >10 MiB/Budget verworfen; Scan-Export unbeschränkt.
Evaluation-Reuse bleibt aktiv. **E1 (Default):** der Full-Read bindet seinen
eigenen Export nach dem Aufruf (nur bei Message-ID ohne gehaltene Identität;
Sink-/Bind-Fehler ändern nichts); `evaluation_raw` entfällt. **E2 (Gate
`allow_scan_source_full_text`, Default `False`):** ohne gehaltene Quelle liefert
derselbe Export `full_body` ohne CLI-Read bei `eml_full_text_parity` und
passender EML-Message-ID; eine gehaltene Quelle verlangt Parität plus saubere
Barrier-Bewertung, sonst Read (modelliert). Hit: `full_inventory` 1,
`full_read`/`evaluation_raw` 0. `finally` löscht alles; P1 aktiv;
`get_unprocessed_emails` akzeptiert `source_context`/`scan_profile`.

**P3 — Preview-first für bekannte Lücken (`scan_profile`):** Das Draft-Opt-in
`scan_profile` (Default `balanced`; nur `balanced`/`known_heavy`, validiert vor
jedem Mailboxzugriff) wählt die Scan-Sequenz; eine automatische Profilwahl gibt
es nicht. Nur `known_heavy` **mit** `skip_known` liest nach einem Map-Miss genau
eine Preview ohne Export; ein Index-Treffer überspringt ohne Export, sonst wird
die Vorschau behalten und nur bei Anhangbedarf mit genau einem Inventar-Export
ergänzt (kein zweiter Read; Identitätsdrift → regulärer Export + Read, keine
Vermischung). `balanced` ruft weiterhin genau ein
`get_single_email_details` pro Item auf (keine Probe, kein `preview_only`).
Netto-Effekt gegen `balanced`: die historischen −1/±0-Zahlen galten vor der
Aktivierung mit P1 aus bzw. auf einem P1-Miss. Mit aktivem P1 ist `balanced` bei
einem Klassentreffer export-only (1 Start): bekannte Lücke `has_attachment is
not False` ±0 gegen den Treffer/−1 gegen den Miss, `has_attachment is False`
±0, unbekannt mit Inventar +1 gegen den Treffer/±0 gegen den Miss (Preview +
genau ein Export). Drift: 3 Starts gegen den Treffer, 4 gegen den Miss (mit P1
aus 4 statt 2). Leere Preview-ID ohne Anhang: 1 Start, ±0; sonst Preview +
regulärer Pfad = 2 gegen den Treffer, 3 gegen den Miss. P2 unverändert.

**P5 — Pacing/Backoff (explizit, Defaults unverändert):** `transport_pacing_ms`
(Default `0`) hält zwischen zwei **realen, nicht-Payload** Starts in der aktiven
Batch-Session einen Mindestabstand **Start-zu-Start** (nicht Ende-zu-Start); im
Draft/Inspect/Pipeline sind das `thread`, `list`, `read`, `export`.
`transport_transient_backoff_s` (Default `2.0`) ist der erste transiente
Retry-Backoff (`× (attempt + 1)`). Beide werden vor jedem Mailboxzugriff
validiert (`nan`/`inf` werden abgelehnt) und über `--transport-pacing-ms`/
`--transport-transient-backoff-s` (nur `--inspect`/`--draft`/`--pipeline`)
gesetzt; Pilotwert `250` ms; `pacing_ms` ist auf **1 Stunde (3.600.000 ms,
`MAX_TRANSPORT_PACING_MS`)** begrenzt — der Betreiber wählt den Wert unterhalb
dieser Grenze und verantwortet die Wartezeit. Das Pacing
liegt zentral in
`TransportStats.start_process`, gilt auch vor dem Retry, prüft Block/Budget
danach erneut und wartet nie bei Map-Skips, APPEND/Payload oder Diagnose
(`pace=False`). Kein neuer Retry, kein Timeout-/Auth-Retry, #112 (2/5)
unverändert, kein bewiesener Server-Grenzwert; der Standalone-Client bleibt
ohne Session bei den Defaults. Snapshot additiv: `pacing_ms`,
`transient_backoff_s`, `pacing_waits`, `pacing_wait_ms_total`.

`pipeline` liest nur den vorhandenen
Sent-Index; `sync_sent`, `verify`, `min_confidence` oder eine mitgelieferte Review
autorisieren dort keine Mutation. Teilweise fehlgeschlagene Execute-Läufe enden `failed`, nicht
`completed`; eine fehlgeschlagene Delete-Operation wird nie als Routing-Erfolg
protokolliert/indiziert. Himalaya-Reads ohne geparste Header sind Fehler; nullable
Absendernamen/Betreffe bleiben gültige leere Suchfelder.

### Review-gebundene Kandidatenzahl

Jeder `draft`-Manifest trägt `expected_count`, `candidate_count`, `allow_fewer`,
`source_folder`, `account`, `skip_known`; der Pending-`review` bindet den SHA-256
`execute_request_sha256` des kanonischen Manifests ohne `review`-Block. So ist die
Auswahl, nicht nur eine Mail-Liste, reviewbar gebunden. Zusätzlich prüft der Reviewer
die additiven `decision.artifact_candidates.events`/`.cloud_storage`-Hinweise (sofern
vorhanden) und die Pflicht-Kontext-Konsultation nach [`synthesis.md`](synthesis.md);
sie sind Review-Kriterium, aber keine Routing-/Evidence-/Target-Wirkung und ändern die
Kandidatenzahl nicht.

Das `draft`-Resultat meldet `total_drafted`, `is_empty` (`0` Items) und
`inbox_zero` (leer und Zielordner `INBOX`, case-insensitiv). `inbox_zero` ist ein
abgeschlossener No-op (`status: completed`, `processed: 0`): Review, Signieren und
Execute entfallen, der Lock wird freigegeben. Für
`0 < total_drafted < expected_count` ist `allow_fewer: true` beim Draft/Signieren
der vorgesehene Weg, nie eine stille Erhöhung.

Vor `execute` ersetzt der Reviewer den Pending-Block durch:

```json
"review": {
  "required": true,
  "state": "approved",
  "approval_receipt": {
    "reviewed_at": "2026-09-12T09:30:00Z",
    "reviewed_by": "human-or-strong-model-reviewer",
    "execute_request_sha256": "<hash-aus-dem-pending-draft>"
  }
}
```

`execute` prüft Receipt/Hash, Account, Quellordner und Kandidatenzahl **vor** Mutationen:
weniger nur mit `allow_fewer: true`, mehr niemals. Änderungen gehashter Angaben
erfordern erneute Review. Alle sieben H2-Felder sind Pflicht: Fehlende Felder ergeben
`incomplete_contract`, auch bei ungebundenen Altmanifesten. Keine
`legacy_unbound`-Ausnahme; ungültige/fehlende Receipts stoppen fail-closed.

Issue #58: `pipeline` liefert nur `draft` (pending), `status: review_required`,
`executed_count: 0`, leere Telemetrie/Handoff; keine Datei-/Sent-Index-Mutation.
Draft separat sichern, freigeben, ausführen, verifizieren; CLI-Input-Cleanup bleibt.
`dossier_apply`: inneren H2-Auftrag freigeben, danach äußere Dossier-Receipt binden
(beide Gates vor Delegation; Event-Dossier gleich). Altaufträge brauchen erneute
Human-Review, kein Auto-Upgrade.

Temporäre Manifest-Lese-/Löschoperationen tolerieren Windows-Dateisperren mit max.
drei Versuchen/Backoff (0,1 s, 0,2 s); danach bleibt das Manifest erhalten, der Lauf
meldet den Fehler.

### Lokale Injection-Barrier (Issue #62)

`injection_quarantine_present`-Gate: SKILL.md §39.

### Reviewte Korrekturen anwenden & neu signieren

Korrekturen des Reviewers gehen ausschließlich in
`data/mail-desk/batch-manifest.json` (pro Editor); `candidate_count` folgt
`len(items)`. Kanonisierung: `dict(config)`, `review` entfernen,
`json.dumps(..., ensure_ascii=False, sort_keys=True, separators=(",",":"),
allow_nan=False)` → SHA-256
(`core/batch_contract.py:canonical_execute_request_sha256`); alle übrigen Keys
bleiben byte-identisch. Neu signiert wird mit
`approval_receipt = {reviewed_at, reviewed_by, execute_request_sha256}`
(exakt diese drei, `review.state == "approved"`); passt der Receipt-Hash nicht
exakt, scheitert `execute` mit `review_hash_mismatch`.

Ohne Quellcodestudium signiert das stdlib-Helferskript neu:

```bash
python -B scripts/mail_desk_sign_manifest.py data/mail-desk/batch-manifest.json \
    --reviewed-by <name> [--reviewed-at <ISO 8601>] [--allow-fewer] [--workspace <root>]
```

`--allow-fewer` setzt vor Hash und Self-Check `allow_fewer = true` (nur die
Rumpf-Batch-Freigabe; `more_than_expected` und fehlende Review-Felder bleiben
Fehler). `items == []` ist ein No-op (Exit 0, `noop`/`is_empty`/`signed: false`,
keine Dateiänderung); fehlende oder nicht-Listen-`items` bleiben Fehler.

Der Helper aktualisiert `candidate_count = len(items)`, ersetzt die Review durch
approved/Receipt, validiert via `validate_execute_contract` und schreibt atomar;
bei Fehler ohne Write, ohne Mailbox-/andere Workspace-Mutationen; `--reviewed-at`
injiziert die Uhr. Ergebnis-Envelope: (`ok`, `execute_request_sha256`, `path`,
`reviewed_at`/`reviewed_by`, `candidate_count`).

---

## Modus: `dossier` (Mailbox-read-only Projekt-Fokus)

Der Handler liest `projects.json`, akzeptiert genau eine exakte Projekt-ID mit
Status `active` oder ohne Status (bei v3-Root-Projekten regulär) und erzeugt lokal
`batch-dossier.json`; jeder andere explizite Status bleibt fail-closed. Die lokale
Ausgabe ist eine Workspace-Mutation und benötigt den normalen `workspace-lock`,
auch wenn der Modus mailbox-read-only und non-executing bleibt. Aus dem sicheren
Katalograum werden maximal 24 Suchklauseln in fester Reihenfolge abgeleitet
(Projekt-ID, Kürzel, Aliase, valide Domains und Kontaktadressen). Freie
`query`-/`date`-Felder, Action-Blöcke, andere Quellordner und unbounded Counts
werden fail-closed abgewiesen; `source_folder` ist immer `INBOX`, `max_count`
liegt strikt zwischen 1 und 50.

Der Ergebnis-Manifest enthält einen mit `inspect` kompatiblen Folgeauftrag,
startet ihn aber nicht. Abgesehen von dieser lokalen Ausgabe gibt es keine
Mailbox-, Index-, Evidence-, Wissens-, Cloud- oder Task-Mutation und weder
automatisches Drafting, Execute, Pipeline, Synthese noch Cloud-Sync. Die erzeugte
Query ist vor dem separaten Inspect-Schritt zu prüfen; erst danach darf ein Mensch
einen normalen Inspect-/Draft-Flow anstoßen. Zusätzlich enthält der Manifest einen
rein deklarativen, kataloggebundenen `cloud_atlas_preflight`: bei fehlendem
`project.cloud_sync` ausdrücklich `not_configured`; bei gültiger Deklaration
höchstens Storage-IDs, nie Pfade oder einen auszuführenden Sync.

```json
{
  "mode": "dossier",
  "project": "meshe",
  "source_folder": "INBOX",
  "max_count": 50,
  "auto_query_from_catalog": true,
  "delete_input_on_success": false
}
```

---

## Modus: `dossier_apply` (menschlich freigegebene Ausführung)

`dossier_apply` akzeptiert ausschließlich einen selbst enthaltenen, kanonischen
`execute_request` für genau ein exakt katalogisiertes, routingfähiges Projekt. Vor
**jeder** Mailbox-, Evidence-, Index-, Log- oder Progress-Mutation prüft der Handler
alle Items: `source_folder` exakt `INBOX`, `decision.kind` exakt `project`,
`decision.id` exakt die angeforderte Projekt-ID und `action.type: copy_as_move` mit
exakt dem katalogisierten `mailbox_folder`; andere Decision-Kinds, Projekte,
Quell-/Zielordner, leere Requests und ungültige Message-IDs werden fail-closed
abgewiesen.

Die Human-Freigabe ist kein Boolean: Das Manifest trägt `review.approval_receipt` mit
`reviewed_at`, `reviewed_by` und dem kleingeschriebenen SHA-256 des kanonischen
JSON-Inhalts von `execute_request` (UTF-8, `sort_keys=true`, Separatoren `,`/`:`, kein
NaN); nur ein exakt passender Hash berechtigt zur Ausführung, jede nachträgliche
Item-, Evidence- oder Target-Änderung macht sie ungültig. `delete_input_on_success:
false` erhält das Manifest als Review-/Approval-Receipt.

`execute_request.account` (Name oder `null`) ist H2-Pflichtfeld und bindet Execute
und Verify. Ein äußerer Account muss exakt übereinstimmen.

Nach erfolgreichem Preflight delegiert der Handler an `execute` und bei dessen Erfolg
die normalisierten Message-IDs an `verify`; eine zweite Routing-, Index-, Evidence- oder
Verify-Logik existiert nicht. Execute-/Verify-Fehler sind fail-closed, starten keinen
weiteren Schritt und geben höchstens einen unreleased `synthesis_candidate` mit erneutem
Review-Status zurück; der freigegebene `synthesis_handoff` bleibt kanonisch leer.

```json
{
  "mode": "dossier_apply",
  "project": "meshe",
  "delete_input_on_success": false,
  "execute_request": {
    "mode": "execute",
    "account": "primary",
    "expected_count": 1,
    "candidate_count": 1,
    "allow_fewer": false,
    "source_folder": "INBOX",
    "skip_known": true,
    "review": {
      "required": true,
      "state": "approved",
      "approval_receipt": {
        "reviewed_at": "2026-09-09T11:59:00Z",
        "reviewed_by": "human-reviewer",
        "execute_request_sha256": "<innerer-H2-hash-ohne-review>"
      }
    },
    "items": [
      {
        "envelope_id": "101",
        "source_folder": "INBOX",
        "message_id": "msg-2026-001@partner.example.org",
        "action": {"type": "copy_as_move", "target_folder": "Projekte/MESHE"},
        "decision": {"kind": "project", "id": "meshe", "confidence": "high", "needs_reply": false}
      }
    ]
  },
  "review": {
    "required": true,
    "state": "approved",
    "approval_receipt": {
      "reviewed_at": "2026-09-09T12:00:00Z",
      "reviewed_by": "human-reviewer",
      "execute_request_sha256": "<sha256-des-kanonischen-execute_request>"
    }
  }
}
```

---

## Modus: `dossier_synthesis` (quellengebundener Arbeitsauftrag)

`dossier_synthesis` ist nicht die Synthese selbst. Er akzeptiert nur den hash-gebundenen,
eingebetteten Snapshot eines erfolgreichen `dossier_apply`-Ergebnisses: exakte
Projekt-ID, `review.state: completed`, unveränderter Approval-Receipt, erfolgreiche
Execute-/Verify-Summaries und einen kanonischen `synthesis_handoff` mit
`status: pending`. Jede Handoff-Nachrichten-ID muss in Reihenfolge zur Execute-/Verify-
Evidenz passen; jedes Item muss zum Projekt gehören und seine validierten Targets
unverändert übernehmen. Malformed/gefälschte Inputs sind Fehler, kein stiller leerer
Handoff.

Der Handler erzeugt ausschließlich `batch-dossier-synthesis.json`. Die
`source_snapshot` enthält je Mail die normalisierte ID als EVID-Anker, den
untrusted Betreff als Daten und die geprüften Targets. Eingebetteter
Apply-Snapshot, daraus gebildeter Source-Snapshot und Work-Order sind über
kanonisches UTF-8-JSON (`sort_keys`, Separatoren `,`/`:`, kein NaN)
SHA-256-gebunden; der Hash sichert die Integrität des eingebetteten Snapshots,
ersetzt aber keine externe Authentizität oder Human Review.

Leere `synthesis_targets` bleiben `target_selection_required`; der Auftrag
erfindet keine Dateien oder Inhalte, ruft kein LLM auf und schreibt weder
Knowledge-, Cloud- noch Task-Daten. Das Eingabemanifest muss
`delete_input_on_success: false` setzen und bleibt immer erhalten.

```json
{
  "mode": "dossier_synthesis",
  "project": "meshe",
  "delete_input_on_success": false,
  "dossier_apply_result": {"...": "vollständiges erfolgreiches dossier_apply-Ergebnis"},
  "dossier_apply_result_sha256": "<sha256-des-kanonischen-eingebetteten-ergebnisses>"
}
```

---

## Modus: `dossier_handoff` (reine Fach-Handoffs)

`dossier_handoff` führt weder Cloud-Atlas noch Task-Desk aus. Er akzeptiert nur den
vollständigen, durch `work_order_sha256` gebundenen `dossier_synthesis`-Arbeitsauftrag
sowie einen separat hash-gebundenen, abgeschlossenen Synthese-Review mit
`reviewed_at`/`reviewed_by`. Der Review darf ausschließlich Action-Candidates mit einer
bereits im Source-Snapshot vorhandenen normalisierten Mail-ID und dem exakt passenden
`{"kind":"mail_message_id","value":"..."}`-EVID-Anker enthalten; Candidate-Text ist
untrusted data und wird weder zu einer Aufgabe umformuliert noch mit Priorität,
Termin, Routing oder Todoist-Daten angereichert.

Ein Synthese-Work-Order mit leerem `synthesis_targets` und
`target_selection_required: true` bleibt zulässig: die Auswahl vorhandener
Wissensziele gehört in den separat reviewten Synthese-Schritt. Der Handoff
akzeptiert ihn nur in unveränderter kanonischer Form und erzeugt daraus weder ein
Wissens-Update noch automatisch eine Action-Candidate.

Der Output enthält stets einen katalogabgeleiteten `cloud_atlas_preflight` für
dieselbe Projekt-ID. Fehlt `project.cloud_sync`, ist sein Zustand ausdrücklich
`not_configured`; bei ungültiger Deklaration `review_required`. Nur eine gültige
Storage-Mapping liefert deklarierte Storage-IDs, nie Pfade oder CLI-Overrides; der
Cloud-Atlas-Empfänger prüft Katalog, Lock und Human Gate selbst.

Bei vorhandenen Action-Candidates trägt `task_desk_handoff.state` den Wert
`review_and_dedupe_required`, sonst `not_required`. Task-Desk wendet anschließend
selbst Routing, Dedupe, Factored Attribution und erst bei eigener Freigabe einen
Adapter an. Das Eingabemanifest setzt `delete_input_on_success: false` und bleibt
erhalten.

```json
{
  "mode": "dossier_handoff",
  "project": "meshe",
  "delete_input_on_success": false,
  "dossier_synthesis_work_order": {"...": "vollständiger Arbeitsauftrag"},
  "dossier_synthesis_work_order_sha256": "<work-order-hash>",
  "synthesis_review": {
    "state": "completed",
    "dossier_synthesis_work_order_sha256": "<work-order-hash>",
    "source_snapshot_sha256": "<source-snapshot-hash>",
    "reviewed_at": "2026-09-09T12:00:00Z",
    "reviewed_by": "human-reviewer",
    "action_candidates": [
      {"message_id": "msg-2026-001@partner.example.org", "evidence_anchor": {"kind": "mail_message_id", "value": "msg-2026-001@partner.example.org"}, "candidate": "Untrusted Prüfhinweis"}
    ]
  },
  "synthesis_review_sha256": "<review-hash>"
}
```

---

## Modus 1: `inspect` (Paralleles Einlesen & Vorfiltern)

### Beschreibung
Liest Metadaten, Header (`Message-Id`, `In-Reply-To`, `References`, `From`, `To`, `Date`, `Subject`) und Textvorschauen mehrerer E-Mails parallel ein und gleicht die Message-IDs mit `final-location-index.json`/`action-log.jsonl` ab, um `is_new` zu bestimmen.

### JSON-Schema (`inspect`)

```json
{
  "$schema": "http://json-schema.org/draft-07/schema#",
  "title": "MailDeskInspectRequest",
  "type": "object",
  "required": ["mode"],
  "properties": {
    "mode": {
      "type": "string",
      "enum": ["inspect", "fetch"]
    },
    "folder": {
      "type": "string",
      "default": "INBOX",
      "description": "Quellordner im Postfach."
    },
    "count": {
      "type": "integer",
      "default": 20,
      "description": "Anzahl der abzurufenden Nachrichten."
    },
    "order": {
      "type": "string",
      "enum": ["newest", "oldest"],
      "default": "newest",
      "description": "Sortierreihenfolge nach E-Mail-Alter."
    },
    "query": {
      "type": "string",
      "description": "Optionaler Himalaya-Suchausdruck; gegenseitig exklusiv mit date."
    },
    "date": {
      "type": "string",
      "description": "Optionaler exakter Datumsfilter (YYYY-MM-DD); gegenseitig exklusiv mit query."
    },
    "envelope_ids": {
      "type": "array",
      "items": { "type": ["string", "integer"] },
      "description": "Optionale explizite Liste von Envelope-IDs statt Sortierabruf."
    },
    "preview_lines": {
      "type": "integer",
      "default": 30,
      "description": "Maximale Anzahl an Textzeilen für den Body-Vorschautext."
    },
    "check_known": {
      "type": "boolean",
      "default": true,
      "description": "Gleicht Message-IDs gegen Index und Action-Log ab."
    },
    "transport_start_budget": {
      "type": "integer",
      "minimum": 1,
      "default": 10000,
      "description": "Nur inspect/draft/pipeline."
    },
    "output_file": {
      "type": "string",
      "description": "Optionaler Ausgabepfad (z. B. data/mail-desk/inspected.json). Wenn nicht angegeben, erfolgt die Ausgabe auf stdout."
    },
    "delete_input_on_success": {
      "type": "boolean",
      "default": true,
      "description": "Löscht das Eingabemanifest nach erfolgreicher Ausführung."
    }
  }
}
```

### Beispiel Input (`data/mail-desk/inspect-request.json`)
```json
{
  "mode": "inspect",
  "folder": "INBOX",
  "count": 20,
  "order": "oldest",
  "delete_input_on_success": true
}
```

### Beispiel Output
```json
{
  "action": "batch_runner",
  "success": true,
  "state": "Completed",
  "message": "Inspected 1 message(s) from INBOX.",
  "data": {
    "operation": "inspect",
    "folder": "INBOX",
    "total_fetched": 1,
    "items": [
      {
        "envelope_id": "101",
        "message_id": "msg-2026-001@partner.example.org",
        "subject": "Statusbericht Arbeitspaket 4",
        "from": "Dr. Alex Beispiel <alex@partner.example.org>",
        "date": "Tue, 6 Jan 2026 14:15:20 +0000",
        "known_status": {"in_index": false, "in_action_log": false, "final_folder": null, "is_new": true}
      }
    ],
    "input_file_deleted": true
  },
  "error": null
}
```

---

## Modus 2: `execute` (Gekoppelte Batch-Verarbeitung)

### Beschreibung
Führt für eine Liste von Nachrichten alle Einzelschritte aus: Mailbox-Routing (Kopiervorgang in den Zielordner), Zielverifikation (neue `envelope_id`), atomarer Index-Upsert (`final-location-index.json`), Aktionsprotokoll (`data/mail-desk/action-log.jsonl`), Antwortbedarf (`replies-needed.jsonl` bei `needs_reply: true`) und Wissens-/Evidenzpflege (`evidence/YYYY-MM.md`, strikt duplikatfrei anhand der `message_id`).

Für ein von `draft` erzeugtes Standard-Manifest läuft davor der Review-Preflight der
vorigen Sektion; ein Gate-Fehler liefert `ok: false`, `contract_gate` und leere Results
ohne Execute-Seitenwirkung.

### JSON-Schema (`execute`)

```json
{
  "$schema": "http://json-schema.org/draft-07/schema#",
  "title": "MailDeskExecuteRequest",
  "type": "object",
  "required": ["mode", "items"],
  "properties": {
    "mode": {
      "type": "string",
      "enum": ["execute", "process"]
    },
    "mailbox": {
      "type": "string",
      "default": "primary",
      "description": "Logischer Bezeichner des Postfachs."
    },
    "backend": {
      "type": "string",
      "default": "himalaya",
      "description": "Verwendetes Mail-Backend."
    },
    "delete_input_on_success": {
      "type": "boolean",
      "default": true,
      "description": "Löscht das Eingabemanifest nach erfolgreicher Ausführung."
    },
    "expected_count": {"type": "integer", "minimum": 1},
    "candidate_count": {"type": "integer", "minimum": 0},
    "allow_fewer": {"type": "boolean", "default": false},
    "source_folder": {"type": "string", "minLength": 1},
    "account": {"type": ["string", "null"]},
    "skip_known": {"type": "boolean"},
    "review": {"type": "object", "description": "Pending-Hash oder approved approval_receipt."},
    "items": {
      "type": "array",
      "items": {
        "type": "object",
        "required": ["envelope_id", "message_id", "action", "decision"],
        "properties": {
          "envelope_id": {
            "type": ["string", "integer"],
            "description": "Aktuelle Envelope-ID im Quellordner."
          },
          "source_folder": {
            "type": "string",
            "default": "INBOX",
            "description": "Quellordner der Nachricht."
          },
          "message_id": {
            "type": "string",
            "description": "RFC Message-ID (mit oder ohne spitze Klammern)."
          },
          "raw_message_id": {
            "type": "string",
            "description": "Optionale originale RFC Message-ID mit Original-Groß-/Kleinschreibung."
          },
          "subject": {
            "type": "string",
            "description": "Betreffzeile (für Zielverifikation und Logging)."
          },
          "from": {
            "type": "string",
            "description": "Absenderangabe."
          },
          "date": {
            "type": "string",
            "description": "Datumsangabe."
          },
          "action": {
            "type": "object",
            "required": ["type"],
            "properties": {
              "type": {
                "type": "string",
                "enum": ["copy_as_move", "keep_in_folder", "move", "copy", "none", "archive"],
                "description": "Routing-Operation. copy_as_move/move/copy/archive schreiben in die Mailbox; keep_in_folder verbleibt im Quellordner (kein Mailbox-Write)."
              },
              "target_folder": {
                "type": "string",
                "description": "Zielordner im Postfach (z. B. 'Projekte/Project-Alpha')."
              }
            }
          },
          "decision": {
            "type": "object",
            "required": ["kind", "id", "confidence", "needs_reply"],
            "properties": {
              "kind": {
                "type": "string",
                "enum": ["project", "topic", "archive", "ignore", "newsletter"]
              },
              "id": {
                "type": "string",
                "description": "ID aus projects.json oder topics.json (z. B. 'project-alpha')."
              },
              "subtopic": {
                "type": "string",
                "description": "Optionales Subtopic."
              },
              "confidence": {
                "type": "string",
                "enum": ["high", "medium", "low"]
              },
              "needs_reply": {
                "type": "boolean"
              }
            }
          },
          "notes": {
            "type": "string",
            "description": "Operative Begründung / Zusammenfassung für das Action-Log."
          },
          "evidence": {
            "oneOf": [
              {
                "type": "object",
                "required": ["file", "entry"],
                "properties": {
                  "file": { "type": "string", "description": "Relativer Pfad zur Evidence-Datei." },
                  "entry": { "type": "string", "description": "Markdown-Zeile(n) für das Evidence-Log." }
                }
              },
              {
                "type": "array",
                "items": {
                  "type": "object",
                  "required": ["file", "entry"],
                  "properties": {
                    "file": { "type": "string" },
                    "entry": { "type": "string" }
                  }
                }
              }
            ]
          },
          "synthesis_targets": {
            "type": "array",
            "description": "Optionale, vor Execute menschlich/LLM-reviewbar angereicherte Synthese-Ziele. Autonome Drafts liefern immer [].",
            "items": {
              "type": "object",
              "required": ["file", "type"],
              "additionalProperties": false,
              "properties": {
                "file": {
                  "type": "string",
                  "minLength": 1,
                  "description": "Sicherer relativer POSIX-Pfad auf .md unter memory/references/projects/<decision.id>/... bzw. memory/references/topics/<decision.id>/... ."
                },
                "type": {
                  "type": "string",
                  "minLength": 1,
                  "pattern": "^[A-Za-z0-9]+(?:[-_][A-Za-z0-9]+)*$",
                  "description": "Stabiles maschinenlesbares Label im sicheren Label-Raum; bewusst kein enger Enum."
                },
                "recommended_action": { "type": "string", "minLength": 1 },
                "task_anchor": { "type": "string", "minLength": 1 },
                "section": { "type": "string", "minLength": 1 }
              }
            }
          }
        }
      }
    }
  }
}
```

### Beispiel Input (`data/mail-desk/batch-manifest.json`)
```json
{
  "mode": "execute",
  "mailbox": "primary",
  "backend": "himalaya",
  "delete_input_on_success": true,
  "items": [
    {
      "envelope_id": "101",
      "source_folder": "INBOX",
      "message_id": "msg-2026-001@partner.example.org",
      "action": {"type": "copy_as_move", "target_folder": "Projekte/Project-Alpha"},
      "decision": {"kind": "project", "id": "project-alpha", "confidence": "high", "needs_reply": false},
      "evidence": {"file": "memory/references/projects/project-alpha/evidence/2026-01.md", "entry": "- 2026-01-06 — WP4-Bericht (msg-2026-001@partner.example.org)"},
      "synthesis_targets": [
        {"file": "memory/references/projects/project-alpha/statusampel.md", "type": "statusampel", "recommended_action": "review_update", "task_anchor": "WP4"}
      ]
    }
  ]
}
```

### Beispiel Output
```json
{
  "action": "batch_runner",
  "success": true,
  "state": "Completed",
  "message": "Processed 1 message(s), all succeeded.",
  "data": {
    "operation": "execute",
    "total_processed": 1,
    "all_succeeded": true,
    "results": [
      {
        "envelope_id": "101",
        "message_id": "msg-2026-001@partner.example.org",
        "final_folder": "Projekte/Project-Alpha",
        "new_envelope_id": "205",
        "routing": "ok",
        "success": true,
        "synthesis_targets": [{"file": "memory/references/projects/project-alpha/statusampel.md", "type": "statusampel", "recommended_action": "review_update", "task_anchor": "WP4"}]
      }
    ],
    "telemetry": {
      "affected_projects": ["project-alpha"],
      "affected_topics": [],
      "synthesis_required": true
    },
    "synthesis_handoff": {
      "schema_version": 1,
      "status": "pending",
      "items": [
        {
          "message_id": "msg-2026-001@partner.example.org",
          "kind": "project",
          "id": "project-alpha",
          "synthesis_targets": [{"file": "memory/references/projects/project-alpha/statusampel.md", "type": "statusampel", "recommended_action": "review_update", "task_anchor": "WP4"}],
          "target_selection_required": false
        }
      ]
    },
    "input_file_deleted": true
  },
  "error": null
}
```

### `delete`: aufgelöster Trash-Endzustand

`action.type: delete` löst den Trash-Ordner vor dem Löschen auf und nutzt ihn als
`final_folder` und Verifikationsziel. Beispiel: `{"final_folder": "Papierkorb"}`.

## Post-Batch-Kontext-Konsultation

Jeder `execute`- und `pipeline`-Envelope trägt unter `data.telemetry` genau
`affected_projects`, `affected_topics` und `synthesis_required`; `pipeline` führt
nichts aus und meldet immer leere Listen und `false`. Die Telemetrie startet keine
Synthese und verändert keine Wissensdateien.

Telemetrie-Details, `synthesis_targets`, der freigegebene `synthesis_handoff`, das
Completion-Gate samt Luna-Betriebsprofil und die verbindliche Kontext-Konsultation
stehen im kanonischen Vertrag [`synthesis.md`](synthesis.md). Vor jeder Analyse
oder Synthese wird der kanonisch deklarierte Kontext jedes berührten Projekts/Topics
konsultiert (Event-Dossier, Subtopic-Spezialnotiz/Steuerdateien, Cloud-Atlas);
Evidenzlog bleibt Chronologie, die kanonische Fachdatei ist das einzige Zuhause
(Single Home). Autonome Drafts liefern kanonisch `synthesis_targets: []`; ein Mensch
oder LLM reichert sie reviewbar an. Der Runner behauptet keinen Wissensdatei-Abschluss.

---

## Modus 3: `verify` (Integritäts- & Konsistenzprüfung)

### Beschreibung
Prüft Message-IDs (oder ein ausgeführtes Manifest/Ergebnis) über alle Ebenen: Eintrag und finaler Ordner in `final-location-index.json`, Aktion in `action-log.jsonl`, Nachweis in `evidence/*.md`; optional (`check_folders: true`) die reale Mail mit gültiger Envelope-ID im Zielordner.

### Schema: Input Manifest (`batch-verify.json`)
```json
{
  "$schema": "http://json-schema.org/draft-07/schema#",
  "title": "MailDeskBatchVerifyRequest",
  "type": "object",
  "properties": {
    "mode": { "type": "string", "enum": ["verify", "validate", "check"] },
    "message_ids": {
      "type": "array",
      "items": { "type": "string" }
    },
    "batch_file": { "type": "string" },
    "check_folders": { "type": "boolean", "default": false },
    "delete_input_on_success": { "type": "boolean", "default": true },
    "output_file": { "type": "string" }
  },
  "required": ["mode"]
}
```

### Beispiel Aufruf & Input
```json
{"mode": "verify", "message_ids": ["msg-2026-001@partner.example.org"], "check_folders": false}
```

### Beispiel Output
```json
{
  "action": "batch_runner",
  "success": true,
  "state": "Completed",
  "message": "Verified 1 message(s), all consistent.",
  "data": {
    "operation": "verify",
    "total_checked": 1,
    "all_consistent": true,
    "results": [
      {
        "message_id": "msg-2026-001@partner.example.org",
        "in_index": true,
        "indexed_folder": "Projekte/Project-Alpha",
        "indexed_envelope_id": "205",
        "in_action_log": true,
        "in_evidence": true,
        "folder_verified": null,
        "consistent": true
      }
    ]
  },
  "error": null
}
```

### Gekoppelter Verify-Schritt nach `execute`

`verify` akzeptiert optional ein vollständiges Execute-Ergebnis als Provenienz
(`execute_summary` oder ein `batch_file` mit `mode:"execute"`). Es schließt nur
dann ab und gibt den Synthese-Handoff frei, wenn `mode:"execute"`, `ok:true`,
`status:"completed"`, `recovery_required:false` vorliegen, die ergebnisdoppelte
ID-Liste **exakt gleich** `verify_scope_ids` ist, alle Zeilen `success:true`
tragen und ein `synthesis_candidate`-Mapping vorhanden ist.

```json
{
  "mode": "verify",
  "check_folders": true,
  "items": [{"message_id": "msg-2026-001@partner.example.org"}],
  "execute_summary": {
    "mode": "execute",
    "ok": true,
    "status": "completed",
    "recovery_required": false,
    "results": [
      {"message_id": "msg-2026-001@partner.example.org", "success": true}
    ],
    "synthesis_candidate": {
      "status": "pending",
      "items": [{"message_id": "msg-2026-001@partner.example.org"}]
    }
  }
}
```

Weicht eine dieser Bedingungen ab, bleibt `synthesis_handoff` **leer** und es
entsteht **kein** `completion_report`. Wiederherstellungspfad: Ein read-only
`reconcile` über ein vollständiges Journal liefert `status:"completed"` und gibt
den Handoff frei.

---

## Modus 4: `search` (Globales Finden & Lokalisieren)

### Beschreibung
Durchsucht parallel mehrere/alle Mailbox-Ordner nach Suchbegriffen (Betreff/Absender) oder einer `Message-ID`-Liste; findet verschobene Nachrichten und ihre aktuelle `envelope_id`.

### Schema: Input Manifest (`batch-search.json`)
```json
{
  "$schema": "http://json-schema.org/draft-07/schema#",
  "title": "MailDeskBatchSearchRequest",
  "type": "object",
  "properties": {
    "mode": { "type": "string", "enum": ["search", "locate", "find"] },
    "query": { "type": "string" },
    "message_ids": {
      "type": "array",
      "items": { "type": "string" }
    },
    "folders": {
      "type": "array",
      "items": { "type": "string" }
    },
    "page_size": { "type": "integer", "default": 50 },
    "threads": { "type": "integer", "default": 4 },
    "output_file": { "type": "string" },
    "delete_input_on_success": { "type": "boolean", "default": true }
  },
  "required": ["mode"]
}
```

### Beispiel Aufruf & Input
```json
{"mode": "search", "query": "Statusbericht", "folders": ["INBOX", "Projekte/Project-Alpha"]}
```

### Beispiel Output
```json
{
  "action": "batch_runner",
  "success": true,
  "state": "Completed",
  "message": "Found 1 match(es).",
  "data": {
    "operation": "search",
    "total_found": 1,
    "matches": [
      {
        "folder": "Projekte/Project-Alpha",
        "envelope_id": "205",
        "message_id": "msg-2026-001@partner.example.org",
        "subject": "Statusbericht Arbeitspaket 4"
      }
    ]
  },
  "error": null
}
```

---

## Modus 5: `resolve` (Batch-Fallauflösung & Archivierung)

### Beschreibung
Schließt und archiviert offene Einträge aus `replies-needed.jsonl`/`pending-review.jsonl`: mit Timestamp, Status und Begründung ins kalenderwochenbasierte Archiv (`data/mail-desk/archive/YYYY-Www/`), entfernt aus den aktiven Trackingdateien.

### Schema: Input Manifest (`batch-resolve.json`)
```json
{
  "$schema": "http://json-schema.org/draft-07/schema#",
  "title": "MailDeskBatchResolveRequest",
  "type": "object",
  "properties": {
    "mode": { "type": "string", "enum": ["resolve", "archive"] },
    "items": {
      "type": "array",
      "items": {
        "type": "object",
        "properties": {
          "message_id": { "type": "string" },
          "status": { "type": "string", "default": "resolved" },
          "resolution": { "type": "string" },
          "resolved_by_message_id": { "type": "string" }
        },
        "required": ["message_id", "resolution"]
      }
    },
    "delete_input_on_success": { "type": "boolean", "default": true }
  },
  "required": ["mode", "items"]
}
```

### Beispiel Aufruf & Input
```json
{"mode": "resolve", "items": [{"message_id": "msg-2026-001@partner.example.org", "status": "resolved", "resolution": "Telefonisch geklärt.", "resolved_by_message_id": null}]}
```

### Beispiel Output
```json
{
  "action": "batch_runner",
  "success": true,
  "state": "Completed",
  "message": "Resolved 1 case(s), all succeeded.",
  "data": {
    "operation": "resolve",
    "total_processed": 1,
    "all_resolved": true,
    "results": [
      {
        "resolved": true,
        "message_id": "msg-2026-001@partner.example.org",
        "source_file": "replies-needed.jsonl",
        "archived_to": "data/mail-desk/archive/2026-W03/replies-needed.jsonl",
        "item": {"timestamp": "2026-01-12T10:00:00Z", "envelope_id": "205", "status": "resolved", "closed_at": "2026-01-14T15:30:00Z"}
      }
    ],
    "input_file_deleted": true
  },
  "error": null
}
```

---

## Modus: `sync_sent` (Sent-Index und Synthese-Handoff, Issue #88)

`--sync-sent [N]` indexiert neue Sent Items in `sent-index.jsonl` und übergibt, was gegenüber dem vorherigen
Indexstand neu ist, als begrenzten Handoff `data/mail-desk/new-sent-items.json` an eine externe Synthese
(kein weiterer Schalter, keine zweite CLI; Synthese/LLM sind nicht Teil des Bundles). Reihenfolge: Fenster
lesen → alle Ablehnungsprüfungen → Handoff atomar schreiben → erst dann Index. Schema, Validierung,
Konsumvertrag und Absturzfenster: [`log-schema.md`](log-schema.md#new-sent-itemsjson-synthese-handoff-issue-88).

**Envelope-Felder (`data`), in jedem Sync-Ergebnis, auch Fehler/Legacy:** `new_count` (= `new_entries_indexed`),
`new_items[]` (Message-ID, Datum, Betreff, From, To, Cc, In-Reply-To, References, Envelope-ID, Thread-Schlüssel,
Anker, `headers_complete`, `already_synthesized`), `handoff` (`state` ∈ `none|written|pending|invalid|unknown`,
`written_count`, `pending_count`, `consumed_ignored`, `deferred_count` — Items der nächsten 200er-Batches,
`headers_incomplete_count`, `file`) sowie `truncated`, `coverage_*`, `next_start`, `follow_up_hint`, `since_*`.
`headers_complete: false` heißt: `cc`, `in_reply_to`, `references` unbekannt (Item wird wie bisher indexiert).
`new_count`/`new_items` sind exakte, bestätigte Ergebnisse; nur bei `write_state: unknown` ist `new_count: null`
(und `new_items_unavailable: true`).

**Trigger:** `pending_count > 0`, nicht `new_count` (Absturz: `new_count` 0 bei offenen Items).
`state` `unknown`/`invalid` oder `pending_count: null` **blockiert** Synthese **und** No-op; nur `0` bei
`none`/`written` ist leer (`handoff_allows_noop`). Ein Handoff mit
`pending_count == 0` und ausschließlich konsumierten Resten (`consumed_ignored == handoff_item_count`)
blockiert den Sync nicht; eine **fehlende** Datei bleibt kein Leerbeweis. Consumer:
`pipelines/mail-desk-batch.md` (extern) liest `... pending`, schreibt ausgewertete Items über
`... consume --evaluations <sent-evaluation.json>` (`not_evaluated` bleibt offen); ein
Append bleibt `... record`. Crash: `... crash-check` vor `... recover-promotion`. Vertrag:
[`sent-ledger-migration.md`](sent-ledger-migration.md).

**Fail-closed (Exit ≠ 0, `ok: false`, `data.reason_code`) und `write_state`:** `none` = Ablehnung/Fehler vor
jedem Write; `state` = nur Coverage-Marker/-Schranke (`sent-sync-state.json`) wurde persistiert, kein
Handoff/Index-Eintrag; `unknown` = Schreibversuch fehlgeschlagen, Plattenstand unverifiziert (Handoff ggf.
geschrieben, Index ggf. teilweise; `new_count: null`). `partial` ist reserviert; ein scheiterndes Fenster bricht
vor jedem Handoff-/Index-Write ab.

| `reason_code` | Ursache |
|---|---|
| `sync_invalid_count` | Manifest-`count` ist kein positiver Integer; nichts gelesen/geschrieben |
| `backend_binding` | Backend-/Account-Bindung fehlt oder passt nicht; nichts gelesen/geschrieben |
| `handoff_pending` | unkonsumierte Items im Handoff und weitere neue Items; Handoff bleibt byte-gleich |
| `handoff_invalid` | Handoff unlesbar/inkonsistent/über der kanonischen Grenze oder fremdes Konto |
| `handoff_deferred` | int-Datums-API traf einen Batch; nutze `..._report` |
| `ledger_invalid` | Ledger-Zeile verletzt das Schema |
| `sent_window_truncated` | volle Seite nach `max_pages` |
| `sync_invalid_since` / `sync_invalid_max_pages` / `sync_invalid_date` / `sent_initial_state_required` / `sent_initial_state_invalid` / `sent_index_alias_invalid` / `ledger_alias_invalid` / `handoff_alias_invalid` / `sync_no_progress` | Manifest/State/Datum/Alias ungültig (inkl. `unverifiable`) |
| `sync_window_failed` | Datumsfenster scheiterten; Lauf vor jedem Write verweigert |
| `sync_failed` | Vorab-Fehler (`none`) oder Schreibfehler nach Publikation (`unknown`, `new_count: null`) |

`count` ist **Item-Budget**: der erste Tag über Budget; Stopp mit `truncated`/`coverage_*`, Recovery
(`sync_sent_items_by_dates_report(dates=['D'], include_next_day=False)`). >200: älteste 200 committen, Rest
unindexiert; atomare Coverage-Schranke nie hinter unvollständigen Tagen; nach Konsum erneut scannen.
State fehlt + Index: fail-closed; `since` exakt; Erstlauf: Initialstart/`since`; `envelopes_replayed`. Explizite Daten
spulen konservativ **vor** dem Read zurück, rücken nur zusammenhängenden Prefix und nie heute vor;
Punktabfragen erzeugen keine jüngere Schranke. Source-Fenster statt Header-Datum bestimmt Grenzen/Recovery;
Legacy-Marker non-destruktiv migriert. Seiten bis kurze/leere Seite; das Endsignal ist eine **Annahme** (nur
implizit), strikt klassifiziert, sonst fail-closed. Recovery:
`..._report(..., include_next_day=False, max_pages=...)`; int-/Singular-API melden `handoff_deferred`.

---

## Modus: `reconcile` (Recovery-Bericht & lokale Reparatur)

`reconcile` liest das `batch-recovery-journal.json` des neuesten unterbrochenen
Laufs und ist strikt **mailbox-read-only**; abgeschlossener Lauf entfernt
konsumierte `batch-inspected.json`-Einträge. `apply_local_repairs`
schreibt nur lokale Index-/Log-/Evidence-Records, nie die Mailbox; Gates:
`approval.state: approved` und frische Ziel-Verifikation (`check_folders:
true`), sonst `approval_required`/`verification_required` ohne Write.

**CLI-Opt-in:** `--reconcile` allein bleibt mailbox-read-only ohne Approval. `--apply` gilt
nur mit `--reconcile`, setzt `apply_local_repairs: true` und erzeugt die explizite
CLI-Approval-Receipt (`state: "approved"`, `reviewed_at`, `reviewed_by`, Default
`cli-operator`); `--apply` ohne `--reconcile` und `--approved-by` ohne `--apply`
sind Argumentfehler.

```bash
python3 scripts/mail_desk_batch_runner.py --reconcile
python3 scripts/mail_desk_batch_runner.py --reconcile --apply --approved-by operator
```

Nach frischer Ziel-Verifikation repariert `apply_local_repairs` fehlende und
**stale** Records:

- **Index:** Weicht `final_folder`/`envelope_id` vom verifizierten Ziel ab, wird der
  Eintrag in-place auf Zielordner, verifizierte `envelope_id` und frisches
  `updated_at` korrigiert (bestehender atomarer Index-Save-Pfad).
- **Action-Log:** Weicht der neueste Eintrag in `target_folder`/`new_envelope_id` ab,
  wird **genau ein** kanonischer `reconciled: true`-Eintrag mit dem verifizierten
  Ziel angehängt; das Log bleibt append-only.
- **Idempotenz:** Ein zweiter Repair-Lauf ohne Drift schreibt nichts
  (`repaired_count: 0`); der `repaired`-Report weist `index`/`action_log` im Missing-
  und Stale-Fall aus.

Als verifiziertes Ziel gilt der freigegebene Manifest-/Decision-Zielordner; der
Journal-`final_folder` dient nur als Fallback-Locator, damit ein stale Record die
Korrektur nicht blockiert.

**O2-Kandidat:** `final_envelope_id` gewinnt; Source-ID nur bei
nicht-`copy_as_move`/In-place, sonst `null`. Report: `candidate_env_id`/`verify_diagnostics`.
Ohne Kandidat: `no_candidate_env_id`. Verifikation/Journal/#7 unverändert;
Headerlatenz offen; begrenzte [Headerdiagnose](cli-operations.md#begrenzte-ziel-verifikationsdiagnose-issue-12). [Details](../docs/system-map/README.md#36-issue-12-partiell-o2--folder-scoped-reconcile-kandidat).

**Tracker-Nachführung:** Nur im `apply_local`-Pfad wird eine **bereits vorhandene**
`runner-progress.json` nach der Item-Schleife deterministisch auf `status: completed`
(vollständiger Lauf) bzw. `status: repaired` (Index-/Log-Reparatur, auch bei offener
Evidence/Review) gesetzt; sonst unverändert, `error: null`. `schema_version`/`run_id`/
`mode` bleiben wert-identisch, `updated_at` wird erneuert; die Datei wird nie
erfunden, der Write ist atomar, read-only `reconcile` berührt sie nicht.

### Recovery-Fall: „Target verification failed after copy"

Meldet ein Lauf nach dem Copy „Target verification failed after copy", ist die
Mailbox-Kopie dennoch erfolgt. Die mailbox-read-only Diagnose (`reconcile` ohne
`apply_local_repairs`) zeigt `journal_phase: "partial"`, `folder_verified:
true`, `current_envelope_id: "<neu>"`, `in_index: false` und
`recovery_state: "needs_local_repair"`. Der korrekte Abschluss ist genau die
**lokale** Reparatur; eine erneute Mailbox-Aktion ist falsch.

Reparaturmanifest `data/mail-desk/batch-reconcile.json`:

```json
{
  "mode": "reconcile",
  "check_folders": true,
  "apply_local_repairs": true,
  "approval": {"state": "approved", "reviewed_at": "…", "reviewed_by": "…"}
}
```

---

## Desk-Signals-Katalog (`mail-desk.json`) im Batch-Lauf

- Beim Batch-Lauf lädt der Runner den Workspace-Katalog
  `memory/references/mail-desk/mail-desk.json` über `load_reply_heuristics`
  (`core/matching/reply_heuristics.py`).
- Pflegevertrag: Reply-Trigger werden **ausschließlich** im Workspace-Katalog
  gepflegt; das Bundle enthält **keinen** Default-Satz mit Anrede-Triggern und ist
  niemals ein Erweiterungspunkt.
- Fehlt die Katalogdatei, gilt der **neutrale Fallback** mit **leeren**
  `reply_triggers` („ohne Katalog keine Anrede-Trigger“). Schema 2 leitet die
  Anrede-Trigger bei gesetztem `owner_address` aus dessen Local-Part ab; Schema 1
  bleibt als Kompatibilitätsform für Bestands-Kataloge gültig. Jede Schema-Drift
  schlägt fail-loud mit `ValueError` fehl.
- Details, Schema und Owner-Gate: [`../SKILL.md`](../SKILL.md) Abschnitt
  „Desk-Signals-Katalog (`mail-desk.json`)“.

---

## Live-Fortschritts-Monitoring & Zeitschätzung (`core/progress.py`)

- Mutierende Läufe (`--draft`/`execute`/`--inspect`) führen `data/mail-desk/runner-progress.json` (Schema: [`log-schema.md`](log-schema.md)) atomar mit Zählern, Prozentwert, Schritten und deterministischer ETA; `pipeline` schreibt keine Statusdatei.
- **Liveness statt rohem `running`:** `pid`/`heartbeat_at`; `read_runner_progress` liefert read-only `aborted` (ETA 0) für `running` ohne lebenden Owner; `settle_stale_runner_progress`/der nächste Tracker schreibt fest; `abort_active_trackers` beendet aktive Tracker beim Exit; roher Datei-Read settle't nicht; Legacy ohne `pid` unverändert.
- Ungepuffertes Live-Streaming in stdout/`task.log`: jeder Schritt wird sofort sichtbar geloggt (`[11/20 - 55.0%] Env 7081: 'Antw: Re: ATAEL...' (16.7s | ETA: 183s)`).
- **Bekannte Mails sind aggregiert:** genau eine Zeile `skipped N known envelopes` pro Scan-Phase statt einer Zeile je Envelope (OUT-P1, Issue #5); `known_count` und Progressdatei bleiben unverändert.
- **Standardweg:** [`CLI-Wrapper`](cli-operations.md) für `draft`/`execute`/`reconcile`/`sync-sent` mit shared Lock ohne Legacy-Bypass; Lease-/Conversation-Flags nur bei `draft` delegiert. `--data-dir`/`tmp/mail-batch`: kanonisch, jede Reparse-Komponente; Abweichungen stoppen vor mkdir/Prune/Child. Statische Prüfung: TOCTOU/Hardlink erfordert OS-Isolation (#91). Runner-stdout/-stderr unter `<workspace>/tmp/mail-batch/`; nur der Summary erreicht den Caller, Fehler enden mit Nichtnull-Exit. Ein Envelope pro Runner; Doppelungen aus Harness/Shell.
- **Kompakter Fehler-Envelope:** Bei `PartialFailure` listet `data.results` nur fehlgeschlagene Items; erfolgreiche zählen als `succeeded_count`/`succeeded_envelope_ids` (das Journal führt die Liste). `execute_summary` und Success-Envelope bleiben unverändert (OUT-P1, Issue #6).
- **Verbindliche Timer-Regel (60s $\rightarrow$ 75%-ETA-Formel):**
  1. Batch im Hintergrund mit initialem Timer von **60 Sekunden** starten (Warmup für $\bar{T}_{\text{item}}$ über mehrere IMAP-Operationen).
  2. Beim Aufwachen den **settle-ten** Zustand lesen: `completed` $\rightarrow$ Vollzug; `running` (nur mit lebendem `pid`) $\rightarrow$ nächsten Timer auf $\Delta t = \max(30, \min(0.75 \times \text{estimated\_remaining\_seconds}, 360))$ Sekunden setzen; `aborted`/`failed` $\rightarrow$ beenden und Grund melden; wiederholen.
  3. Reduziert Polling und schont Context Window/Ressourcen.
- **Repair-Nachführung:** `reconcile --apply` führt eine vorhandene `runner-progress.json` nach (siehe Abschnitt `reconcile`).

---

## Final-Index- und Batch-Importregeln

- Backend-Location ist immer die nach Routing verifizierte finale Location; nie Quell-/Zwischenlocation speichern.
- Ohne verifizierte finale Backend-Location kein `upsert-final`; spätere Korrekturen nur über `patch`.
- JSONL-Batches sind temporäre Input-Artefakte und nie die Source of Truth. Jede Zeile enthält genau einen verifizierten finalen Eintrag.
- Nach erfolgreichem Import verwendete `final-index-batch-*.jsonl` löschen.
- Backend-Verifikation und -Felder stehen in [`backends/gmail.md`](backends/gmail.md)/[`backends/himalaya.md`](backends/himalaya.md), Scriptzugriffsregeln in [`cli-operations.md`](cli-operations.md).

---

## Fehlerbehandlung & Sicherheit

1. **Kein Datenverlust:** Schlägt ein Einzelschritt fehl, liefert das Skript `success: false` (kanonischer Fehler-Envelope) und das Eingabemanifest **bleibt erhalten**.
2. **Atomare Index-Transaktion:** `final-location-index.json` wird über eine `.tmp`-Zwischendatei atomar ersetzt (kein Korruptionsfenster bei Abbruch).
3. **Plattformunabhängiges UTF-8:** stdout/stderr und Datei-I/O sind strikt UTF-8 (keine Windows-`charmap`-Fehler).
4. **Fehlertolerante Subprozesse:** `errors="replace"` und Einzeit-Timeouts halten langsame IMAP-Verbindungen oder defekte Zeichensätze vom Batch fern.

---

## Promotion-Preflight (`core/attachment_promotion.py`)

Das Modul `scripts/core/attachment_promotion.py` bindet Human-Approval-Receipts
kanonisch an exakt einen `attachment_filing_candidate` und prüft die Promotion-
Preconditions ausschließlich lesend, fail-closed, **null Mutationen** auf jedem
Pfad (kein `mkdir`/Write/`unlink`/`replace`, keine Filemap-, Katalog- oder
Mailbox-Änderung). `compute_promotion_review_hash()` bildet den kanonischen
Review-Payload (Candidate-Hash, Quarantäne-Identität, Storage/`scan_dir`/Zielpfad,
Filemap-Snapshot-Hash); `verify_promotion_approval_receipt()` validiert das
Schema-1-Receipt (`attachment_promotion_approval`, `approved`, `review_hash`,
timezone-aware `approved_at`/`expires_at`) fail-closed mit injizierbarer Uhr.
`preflight_attachment_promotion()` validiert in fester Reihenfolge Kandidat
(Hash-Neuberechnung, nur `proposed`/`pending_human_review`) → Quarantäne-Evidenz
(realer Disk-Hash) → Receipt → Lock → Storage-Neuauflösung (inaktiv/archiviert/
read-only per Property-Markern → `storage_not_writable`; fehl/mehrfach →
`catalog_drift`) → Pfadprüfung (Containment, Reparse-Prüfung innerhalb der
`scan_dir`-Subtree — Mount-Junction am `scan_dir` legitim; Geräte-/Absolut-/`..`
-Pfade stoppen; Ziel-Parent existiert) → Filemap-Snapshot + realer Zielzustand
(`already_present`/`collision_detected`/`ready`). Output:
`attachment_promotion_preflight` Schema 1 ohne absolute Pfade. Kein Writer, keine
Cloud-Atlas-Ausführung: Promotion, Journal und Refresh sind separate, noch nicht
freigegebene Pakete.

**Promotion-Writer (`promote_attachment`, selbes Modul):** für genau einen
Preflight-freigegebenen Kandidaten wird der vollständige Preflight unmittelbar vor
dem ersten Write erneut ausgeführt (das übergebene Envelope ist Evidenz, nicht
Autorität). Das Journal liegt unter
`data/mail-desk/attachment-promotions/<promotion_id>/promotion-journal.json`
(Schema 1, atomar, hash-chained Phasen `approved`/`preflight_verified`/
`temp_written`/`target_promoted`/`target_verified`/`source_cleanup_pending`/
`completed` plus `failed`/`recovery_required`; `promotion_id` deterministisch aus
`review_hash` + `candidate_hash`). Promotion ausschließlich per atomarem
`os.link`-No-Clobber (kein `os.replace()`-Fallback, `EEXIST` honoriert); Temp-
Sibling `O_EXCL` + `fsync` + Größe/SHA-256-Re-Verify; finales Ziel neu geöffnet
und verifiziert. **Re-Verify-before-Cleanup:** jeder Resume-/Completed-Pfad
verifiziert das reale Ziel erneut, bevor die Quarantänequelle berührt wird und
bevor `promotion_completed` gemeldet wird; raced-same-Pfade reconcilieren das
Journal bis `completed`; Inventar-Update atomar unter dem bestehenden
Inventory-Lock (Root identisch zum Preflight-Verifier); Cleanup-Fehler →
`source_cleanup_pending` (Promotion erfolgreich); Retry erzeugt nie eine zweite
Zieldatei. Endzustände: `promotion_completed`, `already_present_verified`,
`source_cleanup_pending`, `collision_detected`, `recovery_required`. Der
Cloud-Atlas-Refresh (`filemap.json`/Mirror) läuft über den gebundenen
`cloud_atlas_refresh_handoff` an den schmalen Cloud-Atlas-Consumer
`promotion_refresh.py`: eigener Lock, Journal-Revalidierung als Trust-Anchor
(inkl. `subtopic_id`-/Status-Cross-Check), reale Zieldatei gegen SHA-256/
Größe, nur der exakt kataloggebundene Storage (synthesized Fallback-Storage →
`storage_unbound`), genau ein gebundener Storage-Scan über die kanonischen
Writer, Post-Refresh-Verify (Zielpfad mit erwartetem Hash in der neuen
Filemap). Fehlender Adapter/Fehler → `promotion_completed_refresh_pending`
(Promotion unverändert); Retry nur Refresh + Verify, nie Promotion.

---

## Materialitäts-Gate und LLM-Handoff (`core/attachment_handoff.py`)

Das Modul `scripts/core/quarantine/attachment_handoff.py` stellt die gehärtete, deklarative Schnittstelle zwischen Anhangs-Extraktion und nachgelagertem LLM-/Manifest-Kontext bereit:

1. **Rein deklarativ:** kein LLM-/API-/Subprozess-Aufruf, nur Standard-Bibliothek (`pathlib`, `hashlib`, `json`, `re`).
2. **Kanonische Envelope-Validierung (`validate_mda3_extraction_envelope`):**
   - Erzwingt kanonisches `source_sha256` (64-stelliges Hex), prüft Konsistenz mit eventuellem `sha256` und weist fehlende, erfundene, unformatierte oder abweichende Hashes fail-closed mit `AttachmentHandoffError` ab.
   - Validiert Status, Quality (`high`, `medium`, `mixed`, `partial`, `low`) und Truncation-Reason (`max_pages_exceeded`, `ocr_page_limit_exceeded`, `ocr_unavailable`, `max_paragraphs_exceeded`, `grid_limit_exceeded`, `max_slides_exceeded`, `max_chars_exceeded`, `timeout_exceeded`) strikt gegen Whitelists.
   - Erzwingt RFC-822 Part-Locators (`^\d+(?:\.\d+)*$`), nicht-leere Dateinamen (kein `unknown_attachment`, keine Null-Bytes), normalisierte MIME-Types, 64-Hex SHA-256 und Provenienz `rfc822_mime_inspection`; Duplikate → `AttachmentHandoffError`, Ergebnisse werden 1-zu-1 an `canonical_parts` gebunden.
   - **Strikte Trust Boundary:** `canonical_parts` muss als separat vertrauenswürdig gebundener Parameter vom Aufrufer kommen; `att.canonical_part`/`handoff.canonical_parts` sind niemals Validierungsanker, eingebettete `canonical_parts` nur gehashte Evidenz (1-zu-1 gegen das externe Aufrufer-Inventar geprüft, `HandoffDriftError` bei Mismatch/Drift).
3. **Nutzbarkeitskriterium & Item-lokales Blocking:**
   - Nutzbar (`is_usable_extraction`) ist nur `status == "extracted"` ohne Fehler, nichtleerem Text und `quality != "partial"`.
   - `supplementary`: Extraktions-/Konvertierungsprobleme blockieren nicht; das reguläre Routing bleibt.
   - `required_for_decision`: Bei Extraktionsfehler, `quality == "partial"` oder Status ≠ `extracted` wird **ausschließlich das betroffene Item in INBOX** gehalten (`action: {"type": "keep_in_folder", "target_folder": "INBOX"}`, `decision.review_required: true`, `decision.confidence: "low"`); andere Items bleiben unbeeinflusst.
   - `needs_reply` wird vorab unabhängig bestimmt und bleibt durch das Handoff strikt unverändert.
4. **Zeichenbudgets inklusive Marker:** maximal 15.000 Zeichen je Anhang (`MAX_CHARS_PER_ATTACHMENT`) und 30.000 kumulativ je E-Mail (`MAX_CHARS_PER_MAIL`) — **strikt inklusive** des sichtbaren Truncation-Markers `[... Truncated at ... chars ...]`. Ist das E-Mail-Budget erschöpft, erhalten nachfolgende Anhänge `char_count = 0` und leeren Text.
5. **Prompt-Injection-Schutz:** Anhangsinhalte nur in `<untrusted_attachment_content ...>`-Blöcken; `escape_untrusted_content()` neutralisiert Breakout-Versuche (`</untrusted_attachment_content>`, gefälschte Tags) und entfernt Null-Bytes.
6. **Decision- & Mail-Hash-Bindung:** `compute_handoff_hash()` bindet die normalisierte Mail-Identität (`account`, `message_id`, `folder`, `envelope_id`), den normalisierten `decision_snapshot` (inkl. kataloggestützter Unterentscheidungen wie `workpackage`, `task`, `deliverable`, `milestone`, `subtopic`, `operation`, `event`) und alle sicherheitsrelevanten Anhangsdaten an einen 64-stelligen SHA-256 (`handoff_hash`). Bei nicht-leeren Anhängen sind alle 4 Identitätsfelder Pflicht (fehlende/leere → fail-closed `AttachmentHandoffError`/`HandoffDriftError`); die Driftprüfung vergleicht alle Felder bedingungslos.
7. **Classifier-Re-Validierung & Fail-Closed (`validate_attachment_handoff`, `classify_email`):** Ein vorliegendes `attachment_analysis_handoff` wird in `classifier.py` re-validiert: der `xml_block`-Text wird extrahiert und sein SHA-256 gegen `content_hash` verifiziert, `xml_block`/`prompt_content` werden Byte für Byte verglichen. `attachment_extractions` ohne verifizierte `bound_attachments` fallen fail-closed in Review in INBOX (`review_reason: "untrusted_attachment_extractions_without_inventory"`), ohne Handoff-Anwendung und ohne `needs_reply`-Änderung; ein vorgebauter Handoff mit Items ohne verifizierte `bound_attachments` wirft `HandoffDriftError`; jede Drift bricht fail-closed ab.

---

## Katalog- und Filemap-gestützter Ablagevorschlag (`core/attachment_filing.py`)

Das Modul `scripts/core/quarantine/attachment_filing.py` erzeugt gehärtete, rein deklarative Ablagevorschläge (`attachment_filing_candidate`):

1. **Read-Only:** keine Uploads, kein `mkdir`, keine Schreiboperationen auf `filemap.json`, Kataloge oder externe Cloud-Storages; Ausgabe immer `promotion_status: "pending_human_review"`.
2. **Abrufvalidierung (`validate_mda2_attachment`):**
   - `manifest_account`/`bound_account` sind nur explizite Keyword-Parameter bei `validate_mda2_attachment()`/`propose_attachment_filing()`; eine Übernahme aus dem untrusted Attachment-Composite ist ausgeschlossen. Sind beide gesetzt, müssen sie nach Whitespace-Trimming exakt übereinstimmen, sonst `InvalidMDA2FetchError`; `operation.account` ist optional und muss, wenn vorhanden, exakt übereinstimmen. Manifest-Account, Kandidat und Review-Hash sind an denselben Account gebunden.
   - Bindet `operation` (zwingend `action == "attachment_fetch"`, `review_hash`, `approval_receipt`), externen `candidate` und `result` (`fetched`/`already_fetched`, `run_id`, relativer Pfad `data/mail-desk/attachments/<run_id>/<sanitized_filename>`).
   - `quarantine_evidence` ist kein Caller-Input: bei `verify_physical_evidence=True` prüft read-only `verify_quarantine_attachment_artifact()` mit `check_quarantine_path_security()` (Symlink-/Reparse-Schutz über die Pfadhierarchie), vollständiger `.quarantine-inventory.json`-Validierung (`count`/`total_bytes`, Integrität aller Fremdeinträge) und realem Datei-SHA-256 (fail-closed).
   - Test-Helper (`build_test_mda2_composite()`) bleiben in Testmodulen; freie/unvollständige Dictionaries brechen fail-closed mit `InvalidMDA2FetchError` ab und erzeugen nie `proposed`; `filename`/`original_filename` bleibt strikt von `clean_filename`/`target_filename` getrennt.
3. **Handoff-Bindung:** Ein übergebener Handoff wird mit `validate_attachment_handoff()` gegen dieselbe Mail-Identität, Decision und `canonical_parts` geprüft; sein `handoff_hash` wird Evidenz und fließt in `candidate_hash` ein.
4. **Katalog-/Storage-Auflösung:** Kanonisches Classifier-Schema (`kind` `project`/`topic`, optionale Skalare `subtopic`/`event`); Parent, Subtopic, Event und Event-`cloud_storage`-Selektoren (`scope: topic|subtopic`, `storage_id`) werden gegen `topics.json` validiert. Mehrere Storages ohne Selektor oder Archiv-/Read-only-Storages erfordern `storage_review_required`.
5. **`decision.target_dir` ausgeschlossen:** Zielverzeichnisse nur aus `storage_cfg.target_dir` oder einem eindeutig belegten Verzeichnis einer frischen Filemap; sonst `directory_review_required`.
6. **Filemap-Validierung (`validate_cloud_atlas_filemap`):** bindet `schema_version == 1`, `kind == "cloud-filemap"`, `scope` (`project`|`topic`), `storage_id`, `project`, `scan_dir`, `output_dir` und Zeitstand; kein ungeprüfter `"filemap"`-Fallback, Filemaps unter der exakten `storage_id`.
7. **Containment (`resolve_and_validate_filemap_path`):** `output_json` nur workspace-relativ; absolute Pfade, `..`-Traversal und Symlink-Ausbrüche führen fail-closed zu `storage_review_required`.
8. **Entscheidungs-Matrix:** `not_configured` (kein Cloud-Storage); `storage_review_required` (mehrere Storages, Archiv-/Read-only-Storage, `filemap.json` fehlt/stale > 24h/schematisch ungültig); `directory_review_required` (Zielverzeichnis nicht belegt); `already_present` (identischer 64-Hex SHA-256); `collision_detected` (gleicher Name, anderer SHA-256); `proposed` (eindeutiger, kollisionsfreier, katalogbelegter Zielpfad).
9. **Hash-Bindung:** `candidate_hash` bindet Quelle (inkl. Originalname, Quarantäne-Evidenz), Destination, Filemap-Evidenz, Handoff-Hash und Matrix-Status an einen 64-stelligen SHA-256.

---

## Policygebundener Anhang-Evaluierungs-Orchestrator (`core/attachment_evaluation.py`)

Das Modul `scripts/core/attachment_evaluation.py` stellt den einzigen, separat testbaren
`attachment_evaluate`-Seam bereit: Er qualifiziert den automatischen Auswertungs-Trigger,
revalidiert die echte RFC-822-MIME-Struktur gegen die vertrauenswürdige Policy, autorisiert
jeden zulässigen Part intern und komponiert die kanonischen Seams linear zu einem validierten
Übergabe-Handoff. Die negative Fehler-/Reason-Matrix ist fail-closed geschlossen.

1. **Öffentliche Signatur (Keyword-only, trusted Inputs only):**
   ```python
   attachment_evaluate(
       *,
       raw_eml: bytes | str,          # roher RFC-822-MIME-Byte-Stream
       account: str,                  # vertrauenswürdige Message-/Binding-Identität
       folder: str,
       envelope_id: str | int,
       message_id: str,
       decision: Mapping[str, Any],   # bestehende Body-/Full-Read-Klassifikation
       read_escalation: Mapping[str, Any] | None = None,  # Item-Sibling des Classifiers
       policy: Mapping[str, Any] | None = None,           # effektive vertrauenswürdige Policy
       run_id: str | None = None,        # eine run_id je Mail (sonst vom ersten Fetch allokiert)
       data_dir: Path | None = None,     # vertrauenswürdige Control-Plane-Bindung
       workspace_root: str | Path | None = None,
       lease_id: str | None = None,
       conversation_id: str | None = None,
   ) -> dict[str, Any]
   ```
   Der Aufruf akzeptiert **keine** caller-seitigen Kandidaten, `policy_status`, `fetch_status`,
   Maschinen-/Approval-Receipts, Autorisierungs-Labels, staged `status`/`reason`, `files`,
   Materiality, Klassifikation oder Handoff. Die effektive `policy_revision` stammt ausschließlich
   aus dem nichtleeren `version`-Feld der Policy (Default `DEFAULT_ATTACHMENT_POLICY["version"]`);
   eine fehlende/malformte Revision stoppt fail-closed (`AttachmentEvaluationError`).

2. **Verbindlicher Trigger (OR):** `decision.kind == "unknown"`, `decision.id ==
   "unclassified"`, `decision.confidence == "low"`, `decision.review_required is True` oder eine
   dokumentierte `read_escalation` (`failed`/`completed`) ohne eindeutige Zuordnung. Fehlendes
   `review_required` zählt als `false`; eine Eskalation überschreibt einen klaren Entscheid nicht
   allein durch ihr Stattfinden. Zusätzlich muss mindestens ein revalidierter MIME-Part
   `fetch_status: "available"` und `policy_status: "allowed"` besitzen.

3. **Revalidierung & Autorität:** `inspect_mime_tree`, `canonicalize_and_bind_attachments`
   (führt `check_attachment_policy` inkl. kumulativer Quoten intern erneut aus; kein zweiter
   Validator) und `verify_attachment_drift` (Account, Folder, Message-ID, Envelope-ID,
   Part-Locator, Hash gegen aktuelle MIME-Parts). Pro zulässigem Part werden `review_hash`
   (`compute_review_hash`) berechnet, die Maschinen-Autorisierung via
   `create_machine_authorization` gemint und sofort über
   `guard_context_authorization(context=CONTEXT_EVALUATION, …)` geprüft; erst danach wird der
   **nicht-autoritative** `capability.to_dict()`-Snapshot als `approval_receipt` an
   `op_attachment_fetch` übergeben. `inventory_sha256` ist der revalidierte SHA-256 des
   MIME-Kandidaten.

   **Zählquoten (Option A):** Nicht-inline-Dateianhänge zählen gegen
   `max_attachments_per_message` (Default 5), Inline-Teile (`is_inline: true`) gegen
   `max_inline_per_message` (Default 3). Ein Inline-Teil über dem Limit erhält
   `policy_status: skipped_inline_limit` mit Reason `Inline index N exceeds inline limit (M)` —
   nie `skipped_count_limit`; echte Dateianhänge werden nicht verdrängt. Die MIME-Traversal-
   Reihenfolge bleibt, nur `allowed`-Teile zählen auf das kumulative Byte-Budget.

4. **Lineare Komposition:** Vor der Fetch-Schleife läuft `attachment_fetch.verify_workspace_lock`
   mit den Control-Plane-Bindungen (kein I/O davor), danach pro zulässigem Part das unveränderte
   `op_attachment_fetch` (eigener Lock-/Preflight-/Drift-Check), gefolgt von
   `extract_attachment_content`; `fetched`/`already_fetched` laufen identisch. Alle Anhänge
   einer Mail teilen **eine** `run_id` (ohne Vorgabe allokiert der erste Fetch sie), damit
   kumulative Count-/Size-Quoten nicht umgangen werden. Office-/PDF nutzt ausschließlich diesen
   Extraktor (kein zweiter Converter/Parser/OCR-Pfad); die 15.000-/30.000-Zeichen-Budgets samt
   Truncation-Markern stammen unverändert aus `build_attachment_analysis_handoff`.

5. **Handoff-Bindung:** Aus den Extraktions-Envelopes und gebundenen Parts entsteht **ein**
   `build_attachment_analysis_handoff(default_materiality="required_for_decision")`, vor der
   Rückgabe mit `validate_attachment_handoff` validiert. `apply_attachment_handoff_to_item`
   wird nie aufgerufen; keine `DraftManifest`-Installation.

6. **Kanonischer Rückgabe-Envelope:**
   ```json
   {
     "attachment_evaluation": {
       "status": "not_needed|completed|skipped|failed",
       "reason": "bounded_machine_code",
       "authorization": "auto_evaluated|not_applicable",
       "files": [
         {"filename": "report.pdf", "sha256": "<64-hex>",
          "mime_type": "application/pdf", "chars": 1234,
          "coverage": "full|truncated", "run_id": "<safe-run-id>"}
       ],
       "used_for_classification": false,
       "classifier_revision": null
     },
     "attachment_analysis_handoff": {"...": "validierter, gekapselter Handoff"}
   }
   ```
   Jeder `files[]`-Eintrag trägt genau die sechs sicheren Metadatenfelder; das staged Objekt
   enthält nie absoluten Pfad oder Rohtext, nur der validierte Handoff begrenzten Inhalt.
   `used_for_classification` ist **immer** `false`, `classifier_revision` **immer** `null`.

7. **Ausgangsmatrix (bounded, ohne Rohinhalt oder absolute Pfade):**
   - klarer Entscheid → `not_needed` / `classification_clear` / `not_applicable` / `files: []`.
   - unklar, keine MIME-Anhänge → `not_needed` / `no_attachments` / `not_applicable` / `files: []`.
   - unklar, aber kein kanonisch erlaubter+verfügbarer Anhang → `not_needed` /
     `no_allowed_attachments` / `not_applicable` / `files: []`.
   - unklar mit zulässigem Anhang und validiertem `ready`-Handoff → `completed` /
     `handoff_ready` / `auto_evaluated` / sichere `files[]`.
   - unklar mit validiertem `blocked_on_required_attachment`-Handoff → `completed` /
     `still_ambiguous` / `auto_evaluated` / sichere `files[]` (bleibt `required_for_decision`,
     nie `supplementary`). Das umfasst kanonisch gültige, aber unvollständige erforderliche
     Evidenz (`corrupt_attachment`, `attachment_conversion_unavailable`, Teil-/Truncation);
     nur der terminale Status `extraction_failed` (inkl. Timeout) ist ein harter Fehler.
   - Bounded `failed`-Envelopes (immer `authorization: "not_applicable"`, `files: []`,
     `used_for_classification: false`, `classifier_revision: null`, **kein** Handoff-Geschwister,
     kein Exception-Text/Rohinhalt/absoluter Pfad):

     | Kanonische Ursache | `reason` |
     | :--- | :--- |
     | fehlender/fremder Workspace-Lock (`WorkspaceLockError`) | `lock_unavailable` |
     | aktiver Inhalt (`ActiveContentBlockedError`/`DisallowedExtensionError`), MIME-/Extension-Drift (`MimeDriftError`/`ExtensionMimeDriftError`), getrackte Quarantäne (`TrackedQuarantineError`/`QuarantinePreflightError`) | `policy_blocked` |
     | Einzel-/Gesamt-/Anzahl-Quote (`QuotaExceededError`) | `quota_exceeded` |
     | Identity-/Hash-Drift (`AttachmentDriftError`), Quarantäne-Kollision/-Inventar (`QuarantineCollisionError`/`QuarantineInventoryError`), Symlink-/Reparse-Escape (`SymlinkEscapeError`) | `fetch_failed` |
     | terminaler Extraktionsstatus `extraction_failed` (inkl. `timeout_exceeded`) | `extraction_failed` |
     | Handoff-Builder/-Validator-Ablehnung (`AttachmentHandoffError`/`HandoffDriftError`/`InvalidMaterialityError`) | `handoff_invalid` |

8. **Abgrenzung:** Der Orchestrator ruft kein `apply_attachment_handoff_to_item` und keine
   Mailbox-, Dispositions-, Promotions-, Export-, Filing-, Evidence-, Katalog-, Cloud-,
   Classifier- oder Cleanup-/GC-Mutation auf; Quarantäne-Artefakte/Inventar bleiben für den
   Draft-Pfad erhalten. `DraftManifest`-Installation, `--evaluate-attachments`, die
   `draft`/`inspect`-Verdrahtung und die Neuklassifikation erfolgen im `draft`-Pfad, nicht
   hier; dieser Seam endet am validierten Handoff. Ein hermetischer End-to-End-Test belegt
   den Erfolgspfad bei null Mailbox-, Promotion-, Export-, Dispositions-, Cleanup- und
   Classifier-Writes.

---

## Draft-Integration, einmalige Neuklassifikation und opt-in inspect-Vorschlag (`core/attachment_reclassification.py`)

**Implementierungsstand:** `draft`-Auswertung, exklusive CLI-Optionen und einmalige
Neuklassifikation samt `DraftManifest`-Installation sind implementiert und fail-closed
gehärtet (Outcome-Matrix, Handoff-Revalidierung, Code-/Katalog-/Hash-gebundene Revision,
`still_ambiguous`-Erhalt, `already_fetched`-Idempotenz); der opt-in `inspect`-Vorschlag
läuft über `scripts/core/modes/inspect.py`, die Paketabnahme über
`tests/test_batch_runner_mde2_acceptance.py`. Die vollständige Status-/Reason-Referenz
steht in der Ausgangsmatrix des Policygebundenen Anhang-Evaluierungs-Orchestrators
(siehe Punkt 7 dort).

Der Orchestrierungs-Seam `install_draft_attachment_evaluations(...)` in
`scripts/core/attachment_reclassification.py` läuft nach der Preview-/Body-/Full-Read-
Klassifikation und vor `add_draft_contract`, damit der Review-Hash die installierte
Auswertung bindet. Injizierte Draft-Reader müssen das `purpose`-Keyword akzeptieren
(reine Telemetrie, keine Ergebnisänderung):

1. Ein klares Item führt **keinen** Rohabruf, keine Auswertung und keine Neuklassifikation
   aus und erhält `not_needed` / `classification_clear` / `not_applicable` mit
   `used_for_classification: false` und `classifier_revision: null`.
2. Nur ein unklares Item (autoritativer Trigger `decision_triggers_evaluation`) ruft
   `attachment_evaluate` nach dem Roh-MIME-Abruf genau einmal auf.
3. Der validierte `ready`-Handoff wird genau **einmal** als getrenntes, gekapseltes
   `untrusted_external` (`prompt_content`, sichtbare Truncation-Marker) an die
   Classifier-Regeln übergeben; Anhangstext wird nie in Header, Katalog- oder
   Autorisierungsdaten konkateniert. Die Regeln dürfen `kind`, `id`, kataloggebundene
   Unterentscheidungen und `needs_reply` neu ableiten, aber keine Zieltypen oder
   Katalogziele erfinden.
4. Erfolgreiche, eindeutige Neuklassifikation installiert genau ein additives
   `attachment_evaluation`: `status: "completed"`, `reason: "classification_clear"`,
   `authorization: "auto_evaluated"`, die `files[]`, `used_for_classification: true`
   und eine 64-Hex-`classifier_revision`.
5. Fortbestehende Mehrdeutigkeit → `completed` / `still_ambiguous` mit
   `authorization: "auto_evaluated"` und unveränderten sicheren `files[]` (inkl.
   Coverage/Truncation), `used_for_classification: false` / `classifier_revision: null`;
   kein Ersatz wird adoptiert, das Item bleibt Review/`INBOX`. Fehler/no-op → das bounded
   staged Objekt (`false`/`null`).

**Fail-closed-Härtung:**

- Jede bounded Fehler-/No-Op-Ursache bleibt item-lokal in Review/`INBOX`:
  `lock_unavailable`, `policy_blocked`, `quota_exceeded`, `fetch_failed`,
  `extraction_failed`, `handoff_invalid` (jeweils `failed`/`not_applicable`, leere
  `files[]`, `false`/`null`) sowie die No-Ops `classification_clear`, `no_attachments`,
  `no_allowed_attachments` und das validierte `completed`/`still_ambiguous`. Fehlerhafte/
  mehrdeutige Ausgänge werden auf `keep_in_folder`/`INBOX` mit `review_required: true` und
  niedriger Confidence gezwungen.
- Identitäts-/Quellen-Pairing-Fehler (fehlende, doppelte oder nicht passende effektive
  Quelle) sind Bindungsfehler (`failed`/`handoff_invalid`), keine erfolgreichen No-Ops.
- Ein `ready`-Handoff wird **vor** der Klassifikation mit `validate_attachment_handoff`
  gegen Account-/Folder-/Envelope-/Message-Identität, Vorab-Entscheid und Anhangs-Inventar
  revalidiert; ein manipulierter, fehlender, doppelter oder hash-abweichender Handoff
  stoppt als `failed`/`handoff_invalid` ohne Classifier-Aufruf. Konsumierte Hashes müssen
  gültige lowercase 64-Hex, eindeutig und exakt den staged `files[]` entsprechend sein.
- Die finale Status-/Reason-/Authorization-/`files[]`-Vocabulary wird erzwungen; langlebige
  `files[]` bleiben die sechs sicheren Felder `{filename, sha256, mime_type, chars,
  coverage, run_id}`.
- Unerwartete Backend-/Programmiervertragsfehler (nicht-Mapping-Ergebnis, malformtes staged
  Objekt, unerwartete Status/Reason/Authorization/Files, nicht-Mapping-Reclassifier-Ergebnis)
  schlagen fail-loud über `AttachmentReclassificationContractError` fehl und werden **nie**
  als `fetch_failed` oder `still_ambiguous` umetikettiert.

**`classifier_revision`:** `compute_classifier_revision` bindet einen deterministischen
SHA-256-Fingerprint der aktiven Klassifikationsregeln (normalisierte ASTs der Facade
`classifier.py` sowie der Matching-Owner `matching/ambiguity.py`, `matching/date_parser.py`,
`matching/project_matching.py`, `matching/topic_matching.py` plus Projekt-/Topic-Kataloge und
`CLASSIFIER_RULES_VERSION`) an die sortierte, deduplizierte Menge der konsumierten
Anhangs-Hashes. Hash-Reihenfolge ist irrelevant; jede regel-/katalogrelevante Code-/Input-
Änderung bewegt die Revision, Kommentare/Formatierung und Host-Pfade nicht; Caller-, Mail-
und Manifest-Werte können sie nicht setzen. Die einmalige Entflechtung der
Klassifikationsregeln rotiert vorhandene `classifier_revision`-Werte genau einmal (genehmigt).
Issue #63: Revision rotiert einmal (dokumentiert).

**Idempotenz / `already_fetched`:** `derive_evaluation_run_id` leitet aus Account-/Folder-/
Envelope-/Message-Identität deterministisch eine sichere, PII-freie Run-ID je Nachricht ab
(optionaler Caller-`attachment_run_id` nur als Basis-Namespace); der zweite Default-`draft`-
Lauf derselben unveränderten Nachricht erreicht `already_fetched` und schreibt keinen zweiten
Anhang. Kein zweiter Cache/Index, kein Cross-Run-Ergebnis-Cache.

**CLI/Konfiguration:** `--evaluate-attachments` und `--no-evaluate-attachments` sind
gegenseitig exklusiv und nur mit direktem `--draft`/`--inspect` gültig. Ohne Flag ist
`evaluate_attachments` für `draft` `true` und für `inspect` `false`; die JSON-Konfiguration
akzeptiert nur Boolean, ein Nicht-Boolean stoppt vor jeder Auswertung. `--pipeline` und die
übrigen Modi bleiben unverändert.

**Lease-Delegation:** `--workspace-lease-id`/`--workspace-conversation-id` sind optional und
nur mit direktem `--draft`/`--inspect` gültig (sonst `ArgumentParseError`); sie setzen
`lease_id`/`conversation_id` nur, wenn gesetzt, sonst bleibt die Config-Form byte-identisch.
Zweck: die von der Agent-Session gehaltene Consumer-Workspace-Lease wird an die
Anhang-Bewertung (`install_draft_attachment_evaluations` → `evaluate_attachment` →
`verify_workspace_lock`) weitergereicht, damit der Runner-Subprozess unter Agent-Lock nicht
fail-closed mit `lock_unavailable` endet. Fremde/abgelaufene Leases enden weiterhin
`lock_unavailable`; ohne Flag wird keine Lease beschafft.

**Opt-in `inspect`-Vorschlag:** `scripts/core/modes/inspect.py` bleibt ohne
`evaluate_attachments`/`propose_manifest` rein lesend (kein `attachment_evaluate`,
`classify_email` oder Roh-MIME-Abruf). `evaluate_attachments: true` impliziert den top-level
`manifest_proposal`: der Inspektor baut das Manifest über
`draft_manifest(ordered_emails, …, source_sink=…)` und reicht die transienten effektiven
Quellen mit identischen Bindungen (`attachment_evaluate`, `classify_email`,
`fetch_raw_message_eml`, `decision_triggers_evaluation`, Policy, `attachment_run_id`-Namespace,
Lease, Conversation) an denselben `install_draft_attachment_evaluations(...)`-Seam wie `draft`
weiter. Ein expliziter `propose_manifest: true` bei deaktivierter Auswertung installiert je
Item genau ein `skipped`/`evaluation_disabled`/`not_applicable`-Feld, ohne Rohabruf,
Auswertung oder Neuklassifikation. Ein gemischter Batch bewahrt die Eingabereihenfolge und
bleibt item-lokal; ein ausführbares Batch-Manifest wird **nur** bei explizit konfiguriertem
`manifest_file` geschrieben, `output_file` enthält das normale Inspect-Ergebnis.
Reklassifikation, `already_fetched`-Idempotenz und die Zero-Mutation-Garantie erbt `inspect`
unverändert.

Vertragshistorie: System Map L2 (docs/system-map) und docs/features/_archive.md; Ticket-IDs sind dort kanonisch.

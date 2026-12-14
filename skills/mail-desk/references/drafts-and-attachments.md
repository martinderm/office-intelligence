# Ungesendete Draft-API, Anhänge, Raw-EML & Diagnose (`mail-desk`)

## Ungesendete Draft-API (`save-draft`, `delete-draft`, `replace-draft`)

Die drei eigenständigen Entwurfsoperationen ([`scripts/core/drafts.py`](../scripts/core/drafts.py))
arbeiten auf **ungesendeten** Entwürfen über [`scripts/mail_desk_himalaya_client.py`](../scripts/mail_desk_himalaya_client.py).
Sie sind **kein** Batch-Modus und haben **kein** Approval-Gate: ein Entwurf liegt ungesendet in der
Mailbox, Senden/SMTP bleiben out of scope. Der Batch-Runner kennt keine Draft-Modi und bleibt
unangetastet; die Operationen laufen ausschließlich über den JSON-Manifest-Client bzw. dessen CLI-Subcommands.

**Nicht zu verwechseln sind zwei „Draft“-Begriffe:** `DraftManifest` ist das
reviewbare Artefakt eines Batch-`draft`-Laufs (`expected_count`/`allow_fewer`/
Review-Hash, siehe [`batch-runner.md`](batch-runner.md));
`save_draft` ist die einzelne Client-Operation, die genau einen ungesendeten
Entwurf in den Drafts-Ordner legt.

- **Drafts-Ordner:** deterministisch aus der Live-Ordnerliste aufgelöst (zuerst
  das RFC-6154-Attribut, dann der konventionelle Name `Drafts`, dann die
  GroupWise-Konvention `Work In Progress`); ist nichts davon vorhanden, endet die
  Operation fail-loud, ohne hartkodierten Fallback. Ein explizites `--folder`
  überspringt die Auflösung.
- **UTF-8 über stdin:** Die Nachricht wird als roher RFC-822-Text (SMTPUTF8,
  CRLF) gebaut und als exakte UTF-8-Bytes über die **binäre stdin-Pipe** an
  `message save` übergeben — nie als argv-Literal. Himalaya 1.2.0 liest im
  Nicht-TTY-/Nicht-JSON-Modus ausschließlich stdin (Rust `lines()` + CRLF-Join,
  ohne finalen Zeilenabschluss) und ignoriert das rohe `MESSAGE`-Argument;
  deshalb nutzt **jede** Draft-Größe stdin (Schwelle 0, kein Größen-Split), ein
  argv-Pfad wäre still wirkungslos und würde bei großen Entwürfen zusätzlich am
  Windows-Kommandozeilenlimit (`WinError 206`) scheitern. Ein expliziter
  `-o plain`-Ausgabeformat-Wert verhindert, dass der JSON-Zweig stdin umgeht;
  ein Transport-CRLF kompensiert die `lines()`-Normalisierung, sodass der
  angehängte Entwurf byte-genau dem kanonischen Builder-Raw entspricht. Der
  Payload wird strict als UTF-8 validiert, **bevor** Executable-/Config-Auflösung
  und Subprozess starten (ungültige Bytes → begrenzter `ValueError` ohne
  Payload-Inhalt; Himalaya würde sonst via `lines()` still abschneiden). Kein
  7-bit-Downgrade; das Ergebnis trägt `{envelope_id, folder, subject, to, date}`.
  Nur ein `HimalayaInvocationError` wird als `draft_save_failed` klassifiziert
  (keine Verifikation, kein Journal-Eintrag, kein argv-Fallback, keine
  Wiederholung `max_retries=1`); andere Fehler propagieren. `OSError` (Start
  oder Kommunikation, Payload- und Nicht-Payload-Pfad) endet als
  `himalaya_launch_failed` mit unbekanntem Ausgang, nicht wiederholt.
- **Löschen ohne UID MOVE:** `\Deleted` wird direkt am Envelope gesetzt und die
  markierte Nachricht danach per `folder expunge` entfernt; ein `message delete`
  (das eine Nicht-Trash-Nachricht in den Trash-Ordner verschiebt) wird bewusst
  nicht verwendet. Himalaya v3 kennt **kein ID-selektives Expunge**: `imap
  expunge <MAILBOX>` ist **IMAP-only** und **mailbox-weit** (alle `\Deleted`,
  auch fremde); `message delete` ist nur in Trash endgültig. Deshalb brechen
  `delete-draft` und der Pflicht-Löschschritt von `replace-draft` unter dem
  aufgelösten v3-Profil **vor jedem Write** mit `himalaya_expunge_unsupported`
  ab; ein Move-to-Trash ist kein Ersatz. Das Profil stammt aus derselben
  begrenzten, gecachten `--version`-Probe wie der Kommando-Builder (keine
  Mailbox-Aktion). Die Kommandos kommen aus der zentralen Versionsmatrix
  (`1.2.x` → v1 byte-identisch, `3.x` → u. a. `mailbox list`,
  `envelope list/search -m`, `message read --json`,
  `message add --mailbox --flag draft`, `message copy -f/-t`,
  `message move -f/-t`, `message delete -m`,
  `flag add --flag <flag> -m`); unbekannte Versionen stoppen fail-closed vor
  jedem Mailbox-Kommando. Unter v3 geht die kanonische Rohmail ohne den
  v1-CRLF-Kompensator an `message add` (kein `-o plain`, kein `--json` im
  übersetzten Kommando).
- **Ersetzen:** neu zuerst, alt danach (`replace_envelope_id`); das dokumentierte
  Crash-Fenster (beide Entwürfe beobachtbar) und beide Envelope-IDs landen im
  Draft-Journal.
- **Draft-Journal:** eigene Datei `data/mail-desk/draft-journal.json` (Schema 1,
  Eintrag je Envelope-ID mit `envelope_id`/`folder`/`subject`/`to`/`date`); das
  `batch-recovery-journal.json` des Batch-Pfads bleibt unberührt.

### Dateianhänge (Issue #18, erste Lieferung)

`save-draft` und `replace-draft` nehmen Klartext **und** bis zu **5** explizit
benannte lokale reguläre Dateien (`--attach PATH`, Manifest `attachments`).
Quellen liegen nur in den vier Consumer-Datenzonen `memory/references/`,
`memory/evidence/`, `memory/cloud/`, `data/` (nicht in `data/mail-desk/`), je
Datei höchstens **3 MiB**; die **vollständig serialisierte** MIME-Mail (Header,
Text, Base64 + CRLF, Grenzen) höchstens **10 MiB** — nicht die Dateisumme.
Überschreitung wird **vor** dem APPEND abgewiesen, nie gekürzt, geteilt,
komprimiert oder verlinkt. Der Pfad ist der bestehende binäre stdin-APPEND (genau
ein Versuch, nie wiederholt); Anhänge sind Base64 (`multipart/mixed`, Text
zuerst), kein HTML, keine Inline-Bilder, keine Signatur, keine beliebige EML
(eine vorbereitete Rohmail hat den eigenen, engen Pfad `save-raw-draft`). Der
Anhangsmodus verlangt Workspace-Wurzel (aus `MAIL_DESK_DATA_DIR`/`data/mail-desk`),
echte Workspace-Lease (`--lease-id`/`--conversation-id` oder
`WORKSPACE_LOCK_LEASE_ID`/`WORKSPACE_LOCK_CONVERSATION_ID`; nie aus einem Manifest)
und den im Workspace gebundenen Account — jeweils **vor** dem ersten Dateizugriff.
Dateien werden begrenzt und ohne Symlink-/Junction-Querung gelesen (das geöffnete
Handle wird vor dem ersten Byte gegen die geprüfte Kette abgeglichen) und nur
verpackt, nie ausgeführt oder entpackt. Erfolg heißt: genau **eine** gespeicherte
Mail wurde zurückgelesen und stimmt semantisch (Header, Text, Anzahl, Dateiname,
MIME, dekodierte Bytes per SHA-256); Duplikate, Nichtauffindbarkeit oder
Abweichung ergeben `draft_verification_failed` ohne Erfolg und ohne Löschen.
Ein unklarer APPEND-Ausgang (`draft_append_outcome_unknown`) wird nie
wiederholt; das Journal (`attempts`, je Message-ID) hält `append_started` vor
dem APPEND und danach `append_failed`, `append_outcome_unknown`,
`appended_unverified` oder `saved_verified` — nur Metadaten, nie Inhalte.

### Ersetzen mit Anhängen

Ohne Anhangsangabe wird ein alter Entwurf **mit** Anhängen nie ersetzt
(`draft_replace_would_drop_attachments`, auch Altbestand aus Mailclients); ein
nicht lesbarer, MIME-defekter oder mehrdeutiger alter Entwurf ebenso nicht
(`draft_old_unreadable`), und ohne Journal gibt es keinen Ersatz. Ein beweisbar
reiner Text-Entwurf wird über denselben verifizierten Ablauf ersetzt wie mit Liste
(Message-ID-Vorprüfung, semantisches Rücklesen, Journal, Neuauflösung der alten
Mail). Die 10-MiB-Grenze der vollständigen Mail gilt für jeden Entwurf. Die
Message-ID-Suche liest jeden Header des Ordners (≤ 50 Lesungen); ein
Drafts-Ordner mit mehr als 49 Nachrichten ist im Anhangsmodus fail-closed. Mit
`--attach …` ist die **vollständige** gewünschte Liste maßgeblich, mit
`--drop-attachments` (Manifest `"attachments": []`) werden alle bewusst entfernt;
beides verlangt `--old-message-id`. Der alte Entwurf wird erst nach vollständig
verifizierter neuer Mail und erneuter Auflösung per Message-ID gelöscht;
Teilausgänge (`draft_replace_old_not_deleted`) tragen das neue Envelope und stehen
im Journal.

### Vorbereitete Rohmail (Raw-EML, Issue #18, zweite Lieferung)

`save-raw-draft --eml PATH` (Manifest `save_raw_draft` mit `eml`, optional `folder`
und `account` - Letzteres muss dem Manifest-Account entsprechen; geschlossenes
Schema, keine Lease im Manifest) legt **eine** vorbereitete, reguläre `*.eml` aus
den vier Datenzonen (nicht `data/mail-desk/`, nie Symlink/Junction) als
ungesendeten Entwurf ab - ohne Betreff-/Empfänger-/Body-/`--attach`-Flags; die
Mail ist die Datei. Es gibt **keinen zweiten Schreibpfad**: Bindung (Workspace,
Journal, echte Lease, gebundener Account **vor** dem Lesen), Message-ID-Vorprüfung,
Journal `append_started`, **genau ein** binärer stdin-APPEND (nie wiederholt,
unklarer Ausgang `draft_append_outcome_unknown` nur journalisiert) und
semantisches Zurücklesen sind derselbe `_append_and_verify`-Kern wie bei
Builder-Entwürfen. Profil (alles andere fail-closed mit `raw_eml_*`-Code):
höchstens **10 MiB** (Datei und normalisierte Mail), gültiges UTF-8 ohne NUL und
ohne einzelnes CR, Zeilen höchstens 998 Oktette; **strikter RFC-5322-Header**
(kein Leerraum vor dem Doppelpunkt, Faltung nur per Leerzeichen/Tab, keine
Steuerzeichen, Trennzeile Pflicht) mit genau **einer** Message-ID der Form
`<dot-atom@hostname>` sowie `To` (strikte RFC-5322-Adresslisten-Grammatik,
`raw_eml_address_invalid`) und `Date` (strikter RFC-5322-`date-time`,
`raw_eml_date_invalid`); Singleton-Header (`From`, `To`, `Cc`, `Bcc`, `Subject`,
`Date`, `Sender`, `Reply-To`, `In-Reply-To`, `References`, `MIME-Version` und
**jedes** `Content-*`) höchstens einmal; **Teil-Header:** der Header-Block jedes
MIME-Teils wird strikt zerlegt (`raw_eml_part_header_invalid`), doppelte oder
widersprüchliche `Content-*` im Teil und Steuerzeichen werden abgewiesen; dazu
werden `Content-Type`, `Content-Disposition` und `Content-Transfer-Encoding` mit
einem eigenen strengen RFC 2045/RFC 2231-Parser gelesen (genau ein Typ, keine
Resttexte, keine doppelten Parameter, `name`/`filename` ohne Pfad und `..`, Text
nie als `attachment`; `raw_eml_mime_invalid`); höchstens 64 MIME-Teile werden
gezählt, bevor ein Teil-Header geparst wird (`raw_eml_part_count_exceeded`);
`To` kennt Kommas in Anführungszeichen/Kommentaren; `To`/`Date` akzeptieren nur
ASCII-Ziffern, Unicode-Whitespace ist nur innerhalb von Kommentaren und
Anzeigenamen in Anführungszeichen erlaubt, sonst abgewiesen; Parameterposition:
`name` gilt nur im `Content-Type`, `filename` nur in der `Content-Disposition`
(überall, auch bei Text und `multipart/mixed`-Container, sonst abgewiesen); eine
leere `To`-Gruppe mit nachfolgendem Leerraum/Kommentar (`Group:; , a@x`) bleibt
wegen eines Fehlers von Python 3.12 in `email.headerregistry` fail-closed
abgewiesen; Struktur `text/plain` (UTF-8/US-ASCII) oder flach `multipart/mixed`
mit Text zuerst und höchstens **5** Base64-`attachment`-Teilen von je höchstens
**3 MiB** (dekodiert) mit gültigem, eindeutigem Dateinamen; kein HTML/Alternative,
keine geschachtelten oder `message/*`-Teile, keine Preamble/Epilog, kein
Parser-Defekt. Fehlende oder doppelte Message-ID, fremde Kodierung oder ein
überschrittenes Limit stoppen **vor** jedem Mailbox-Kontakt und jedem
Journal-Eintrag. **CRLF-Normalisierung:** Himalaya 1.2.0 liest stdin zeilenweise,
setzt mit CRLF zusammen und entfernt jedes `\r`; deshalb wird die Mail **vor**
dem APPEND auf kanonisches CRLF normalisiert (genau ein abschließendes CRLF falls
fehlend, Leerzeilen am Ende bleiben) und die Journal-/Ergebnis-Angabe `source`
nennt Zeilenende-Form sowie SHA-256 von Quelle und Normalform. Vor dem APPEND werden
nicht-ASCII-Header (`Subject` und Display-Names, während `Message-ID`, `In-Reply-To`
und `References` reines ASCII bleiben) RFC-2047-kodiert (`encode_headers_for_append`).
Der Nachweis ist semantisch (Header-Folge mit RFC-2047- und Adress-Normalisierung,
Teil-Header-Werte je MIME-Teil [`part[n]:header:<name>`],
Text **mit** abschließenden Zeilenumbrüchen — bei `8bit`-UTF-8-Texten tolerant gegenüber
benigner `8bit`→`quoted-printable`/`base64`-Umkodierung und höchstens einem
abschließenden `\n`, Anhang-Name/Typ/Größe/SHA-256),
nicht bytegleich. Offline modelliert, kein Live-Nachweis.

Details: [`cli-operations.md`](cli-operations.md),
[`backends/himalaya.md`](backends/himalaya.md).

## Gebundene Diagnose eines Draft-APPEND (`diagnose-draft`, opt-in, Default aus)

Neben der normalen Draft-API gibt es einen **eng begrenzten, rein diagnostischen**
Pfad, mit dem ein Operator genau **einen** `message save`-APPEND beobachten kann,
ohne Rohprotokoll, Zugangsdaten oder Mailinhalte offenzulegen. Er ist
**ausdrücklich opt-in und standardmäßig aus** (`--opt-in` in der CLI *und*
`opt_in: true` im Request); ohne beides stoppt der Aufruf vor jedem lokalen Write
und jedem Prozess.

- **Kanonischer, geschlossener Request (Schema 1):** bindet exakt `workspace_id`,
  `account`, `folder`, `operation: "save_draft"` und `draft`. Der `workspace_id`
  muss portabel sein und dem aufgelösten Workspace-Wurzelnamen entsprechen
  (`<root>/data/mail-desk`-Layout; Link-/Junction-Vorfahren werden abgewiesen;
  ein gleichnamiger Klon bleibt eine dokumentierte, nicht-kryptografische
  Restgrenze). Der `account` ist **explizit und nicht-null** und muss exakt der
  Workspace-Backend-Konfiguration entsprechen. Die Schlüsselmenge ist geschlossen:
  unbekannte Schlüssel (etwa `reviewed: true` im selben Manifest) werden
  fail-closed abgewiesen; genau **eine** Operation `save_draft` ist erlaubt (kein
  `replace`/`delete`, keine Account-Overrides, keine Mehrfachoperationen).
- **Separater, hashgebundener Review-Input:** Die Freigabe steht **nicht** im
  Request-Manifest, sondern in einer eigenen Operator-Datei (`--review`,
  `DiagnosticReviewReceipt`). Sie ist an den exakten kanonischen Request-Hash
  gebunden (inkl. Workspace/Account/Folder/Operation); Drift wird abgewiesen.
  `approved_at` wird als realer Zeitpunkt geprüft, `receipt_id` als festes Token.
  Diese Prüfung ist eine Struktur-/Hash-Bindung wie bei den übrigen Receipts und
  behauptet **keine** kryptografische Authentisierung.
- **Read-only-Preflight vor dem Marker:** Request, Receipt, Timeout, Workspace-/
  Account-Bindung, Draft-Bau inkl. Header-Injektions-Abweisung, strikte
  UTF-8-Validierung des Payloads und die Config-/Executable-Auflösung laufen
  **vollständig vor** dem Einmal-Marker; ein fehlgeschlagener Preflight
  verbraucht keinen Versuch.
- **Einmalig, ein Prozess:** Danach wird der Einmal-Marker atomar unter
  `data/mail-desk/diagnostics/attempts/` konsumiert (Replay wird abgewiesen). Es
  läuft genau ein `message save -o plain -f <reviewter Ordner>`; keine
  Ordner-Erkennung, keine Verifikation, kein Retry, kein Fallback. Crash/Timeout/
  Cap-Überlauf/Reader-Fehler/unbekannter Exit hinterlassen einen unbekannten
  APPEND-Ausgang.
- **Bestehender Einstiegspunkt:** Der begrenzte Lauf geht durch den vorhandenen
  `run_himalaya`-Seam: der optionale, keyword-only `diagnostic_capture`-Parameter
  (Default `None`, dann ist der Pfad byte-unverändert) schaltet auf einen
  einzelnen, begrenzt gedraineten Kindprozess (Popen-Nebendrain, kein
  `communicate`) um. Der normale Draft-/Batch-Pfad bleibt unberührt.
- **Fester, restriktiver Kindfilter:** Nur `off,imap_client::stream=trace,
  imap_codec::response=warn` wird als Ausgabe-Filter gesetzt; `tasks`, `resolver`
  und `wire` bleiben aus. Der Kindprozess erhält feste Env-Overrides
  (`RUST_LOG`, `RUST_BACKTRACE=0`, `NO_COLOR=1` …); die globale Umgebung wird nie
  verändert.
- **Begrenzter, fail-closed Parser:** stderr wird inkrementell gelesen (64 KiB/
  128 sichere Events); Spans, ANSI, freie Felder, unbekannte Targets und dynamische
  Resttexte werden **verworfen**, nie redigiert. Ein sicheres Event trägt nur den
  festen Kind-Namen und begrenzte Zählwerte. Nur die drei festen
  `imap_client::stream`-Meldungen und die Continuation-Warnung werden positiv
  erkannt — letztere **nur** als vollständiges, exakt gepinntes 3-Zeilen-Record
  mit `WARN imap_codec::response:`-Präfix (eingebettetes CR/LF, über
  Chunk-Grenzen); die bloße Signatur in unbekanntem Inhalt ergibt **keinen**
  Event. Nur klassifizierte Events zählen auf das Cap. Kein Auth-/Header-/Body-
  Canary erreicht Evidence, Envelope oder Exception-Kette.
- **Ausgangsklassifikation:** Nur ein real gelaufener Kindprozess mit Nicht-Null-
  Exit ist ein definitiver Fehler; Timeout, Cap-Überlauf, Reader-Fehler, ein nach
  dem Cleanup-Budget noch lebender Reader (`cleanup_incomplete`) und `exit None`
  sind **unbekannt**, nie „failed". Ein Bootstrap-/Resolve-Fehler nach bestandenem
  Preflight ist unbekannter Transport. Alle geteilten Puffer laufen unter einem
  Lock und werden nach **einem** begrenzten Cleanup-Budget (~5 s) eingefroren;
  `child_reaped` wird nur bei echtem Reap gesetzt.
- **Additive Evidence, kein Kind-stdout:** Die strukturierte Diagnose liegt
  getrennt unter `data/mail-desk/diagnostics/evidence/` (keine Mailfelder,
  Zugangsdaten oder Pfade). Der kanonische Erfolgs-Envelope bleibt unverändert;
  der rohe Kind-stdout wird **nicht** durchgereicht. Request/Review werden
  größenbegrenzt (2 MiB/16 KiB) und strikt (Duplicate-Keys/NaN/UTF-8) gelesen.

Der reguläre `save-draft`-/Batch-/Dossier-/Anhangspfad bleibt davon **unberührt**.
Dieser Pfad ergänzt **keine** Mailbox-Berechtigung und sendet nie.

Vertragshistorie: System Map L2 (docs/system-map) und docs/features/_archive.md; historische Ticket-IDs sind kein aktueller Backlog.

---
name: meeting-desk
description: Zentraler Workflow-Skill für die systematische Erfassung, Klassifikation, Evidenzsicherung und Nachbereitung von Besprechungen, Konferenzschaltungen und Vorträgen innerhalb von office-intelligence. Verwende diesen Skill, wenn Meetings aus SaaS-Adaptern (fireflies-api, zoom-api, Whisper) oder manuellen Uploads in den Workspace integriert, Topics/Projekten zugeordnet, mit Belegankern in Monats-Logs erfasst und Action-Items an den task-desk übergeben werden sollen.
---

# meeting-desk

Zentraler Workflow- und Wissensmanagement-Skill für die operative Besprechungs- und Aufzeichnungsverwaltung nach dem Dual-Evidence-Standard.

---

## 🎯 Zweck & Abgrenzung

- **`office-intelligence/meeting-desk` (dieser Skill)** ist die **fachliche Orchestrierungsschicht**:
  - Steuert den gesamten Lebenszyklus eines Meetings im Workspace.
  - Klassifiziert Meetings in Topics (`topics/<slug>`) oder Projekte (`projects/<slug>`).
  - Sichert die Rohdaten und KI-Zusammenfassungen in **Säule 2 (`memory/evidence/meetings/`)**.
  - Erzeugt maschinenlesbare Beleganker (`### [EVID-...]`) im monatlichen Journal (`YYYY-MM.md`).
  - Extrahiert Folgeaufgaben und übergibt sie strukturiert an **`task-desk`**.
- **SaaS-Adapter (`fireflies-api`, `zoom-api`, etc.)** sind die **technischen Treiber**:
  - Führen reine API-Aufrufe, OAuth/Token-Authentifizierungen, Audio-Uploads und VTT-Downloads aus.
  - Transformieren ihre API-Daten in versionierte Meeting-Records. Sie schreiben **keine**
    Meeting-Dateien und **kein** Register selbst.

**Einzige Schreibgrenze** für Meeting-Ingest ist der kanonische Writer
[`scripts/ingest_meeting.py`](scripts/ingest_meeting.py). Er validiert Record-v1,
nimmt die vertrauenswürdige Katalogauswahl entgegen, erzeugt Pfade/Frontmatter/
Objektregister und führt Journal, Ownership und Recovery. Ad-hoc-Exporte bleiben
davon getrennt (stdout oder explizite `.meeting-export.json` unter `data/`), niemals
ein unregistriertes Summary-/Transkript-Paar.

---

## 🏛️ Zielarchitektur (Dual-Evidence-Standard)

Meetings und Aufzeichnungen sind **empirische Roh-Evidenzen (Säule 2)**:

```
<workspace>/
└── memory/
    │
    ├── references/                          # Säule 1 (Normativ / De Jure)
    │   ├── topics/<slug>/index.md           # Offizielle Themenkataloge & Kontakte
    │   └── projects/<slug>/                 # Projektbeschreibungen & Meilensteine
    │
    └── evidence/                            # Säule 2 (Empirisch / De Facto)
        │
        ├── meetings/                        # Nur Register + Fallback, keine Ablage
        │   ├── meetings.json                # Kanonischer Registrierungsindex aller Meetings (SSOT über Pfade)
        │   └── unrouted/                    # Fallback für ungemappte Meetings, mit Review-Marker
        │
        ├── projects/<proj_id>/meetings/     # Projektgebundene Meetings (Summary + Transkript)
        ├── topics/<topic_id>/meetings/      # Topic-only Meetings (Summary + Transkript)
        ├── {projects|topics}/<id>/events/<event-slug>/meetings/  # Event-gebundene Meetings
        │
        ├── topics/<topic_slug>/
        │   └── YYYY-MM.md                   # Monatsjournal mit [EVID-...] Belegankern
        │
        └── projects/<proj_slug>/
            └── YYYY-MM.md                   # Projektbezogenes Monatsjournal
```

**Regeln zum Ablagebaum:** Genau ein physischer Ort pro Meeting, keine Spiegelkopien, kein Kopieren — nur Verschieben. Bei Doppel-Tagging (Projekt + Topic) entscheidet das Topic — es ist der stabilere Ort, Projekte wechseln. `channel` (Fireflies-/Tool-Spezifikum) ist ausschließlich Metadatum in `meetings.json`, niemals Ordnerstruktur. `meetings.json` ist SSOT über alle Pfade. `recordings/`-Ordner sind abgelöst: Sie enthielten ohnehin nur Summary-/Transkript-Paare (keine Audio-/Videodateien) und heißen ab sofort `meetings/`. Jede physische Meeting-Datei ist registriert — Orphans sind unzulässig. (Der Legacy-Baum `memory/references/meetings/` existiert nicht mehr; alte Referenzen darauf sind zu korrigieren.)

*(Hinweis: Die Kanal-Unterordner unter `memory/evidence/meetings/<channel>/` aus Altsystemen werden beim Routing aufgelöst, nicht weitergeführt.)*

---

## 🔄 Der 5-Stufen-Meeting-Workflow

### 1. Intake & Synchronisation
- **Adapter (Fireflies, TicNote, Zoom, Vimeo/VTT):** API-Daten offline in einen
  `meeting-record/1`-Record transformieren und genau einen UTF-8-JSON-Record über
  `ingest_meeting.py --record -` an den Writer übergeben. Der Adapter schreibt weder
  Meeting-Dateien noch `meetings.json` und erfindet keine Uhrzeit/Dauer.
- **Manuell/lokal:** `ingest_meeting.py --local --summary <p> [--transcript <p> [--raw <p>]] --workspace ...` erzeugt denselben Record und nutzt denselben Writer. Plan/Dry-run ist Default; Apply verlangt den Plan-Hash. Quellbytes bleiben exakt, Raw wird nie umgeschrieben, Quellen werden erst nach Register-Publikation journal-/hashgebunden verschoben. `--rewrite-frontmatter` ist die einzige explizite Frontmatter-Neuschreibung. Fehlende Zeiten/Dauern bleiben unbekannt.
- **Größenlimits:** lokale Quellen (`--summary`/`--transcript`/`--raw`) sind auf **4 MiB UTF-8-Bytes pro Datei** begrenzt; die Meldung nennt Artefaktart, relativen Pfad und Limit. Der `--record`-Transport bleibt bei **512 KiB Zeichen pro Artefakt / 1 MiB pro Record**. Steuerzeichen (NUL und C0 außer `\t\n\r`, U+007F) werden mit Codepoint abgewiesen, nie normalisiert; CRLF/BOM bleiben byte-exakt.
- **Adapter-Konvention:** große Raws (> 512 KiB Zeichen) im Workspace unter `data/inbox/` stagen und über `--local` einliefern; `--record` ist der portable Pfad bis 512 KiB / 1 MiB.
- **Eskalation bei > 4 MiB (Issue #49):** nicht in Schein-Meetings splitten, keinen Stub registrieren, nicht manuell in die Evidence-Zone schreiben. Quelle behalten, Größe und SHA-256 melden, den Owner entscheiden lassen und auf #49 verweisen.
- **Event-Katalog:** `--event` wird gegen `events[]` im Projekt-/Topic-Katalog validiert; der Event muss dort **vor dem ersten Ingest** eingetragen sein (sonst Rejection).
- **Ein Aufruf pro Meeting, Batch-Ergebnisse bleiben pro Meeting sichtbar.** Ein
  Teilfehler ist kein vollständiger Sync-Erfolg. Exit `2` ist eine Rejection, Exit
  `3` bedeutet unbekannter/teilweiser Ausgang: zuerst `--inspect`, keine blinde
  Wiederholung. Journal-Verzeichnis-Einträge, die nicht zum offenen Journal
  gehören, blockieren fail-closed und werden nie gelöscht.
- Ein fehlendes Register ist ein neues Register; ein beschädigtes Register oder ein
  nacktes Legacy-Array wird abgewiesen und nie still durch `[]` ersetzt. Ein
  Alias-Treffer behält die ursprüngliche stabile ID und die registrierten Pfade;
  eine unsourced Legacy-ID wird nur über einen belegten Quell-Präfix adoptiert,
  sonst abgewiesen. Bekannte Zeitpunkte dürfen eine beobachtete Basis tragen.

### 2. Qualitätsprüfung & Zusammenfassungs-Synthese
- Prüfe, ob die importierte Zusammenfassung vollständig und aussagekräftig ist.
- **Korrektur bei Qualitätsmängeln** (z. B. aufgebrauchte Fireflies-Credits oder unzureichende Notizen): Erstelle die Zusammenfassung **aktiv neu anhand des immer vollständigen Transkripts** (Aufbau: Kernthemen, Beschlüsse, Standpunkte der Teilnehmer, nächste Schritte).
- **Workspace-Kontext-Pflicht:** Beziehe bei Ersterfassung und jeder nachträglichen Korrektur die Workspace-Wissensbasis mindestens oberflächlich ein — relevante `topics.json`- / `projects.json`-Einträge, Topic-/Projekt-Dokumente (Dossier, Annex, Feldinventar, Hands-on-Dateien), Operations-Notizen. Typische Ziele: Speech-to-Text-Fehlzuordnungen bei Eigennamen (Projekte, Personen, Abkürzungen wie USAGE-NG, AUCEN, MESHE, KI), Projektname-Konfusionen, Rollen-/Kontextfehler. **Ohne Beleganker in die Workspace-Wissensbasis bleibt das Original stehen** und wird in der Erfassungs-Notiz als „offen/unklar" markiert — es wird nichts geraten.
- **Publikation einer geprüften/neu erstellten Summary:** über den CLI-Subcommand `ingest_meeting.py --publish-summary --meeting-id <id> --summary <datei> --workspace <ws> [--dry-run|--apply] [--reviewed] [--json]` oder die Python-API `ingest_meeting.publish_registered_summary()` (beide in `--capabilities` unter `data.actions` als `publish_registered_summary` ausgewiesen). Plan/Dry-run ist der Default, braucht keine Lease und schreibt nichts; `--apply` mutiert nur mit eigener aktiver Workspace-Lock-Lease (`--lease-id`/`--conversation-id`, gleicher fail-closed Guard wie der Writer). `--summary` ist die komplette Datei inkl. Frontmatter (UTF-8, ≤ 4 MiB, gleiche Steuerzeichenlimits; ungültige/fehlende Eingabe wird vor jeder Mutation abgewiesen); der Writer rendert/prüft das Frontmatter nicht. Sie ersetzt ausschließlich die registrierte, Writer-eigene Summary; Transkript und Raw bleiben unberührt (kein `ingest_record`-Neuschreiben des bereinigten Transkripts). Ohne registrierte Summary wird abgewiesen — sie entsteht über Ingest, nie über diesen Pfad. Jeder Aufruf liefert genau einen Sechs-Feld-JSON-Envelope (Exit 0 Erfolg, 2 Rejection, 3 `recovery_required`). Modus-irrelevante Optionen werden vor jeder Planung/Mutation mit Exit 2 abgewiesen (`--publish-summary`: u. a. `--title`, `--transcript`, `--raw`, `--date`, `--start-utc`, `--duration`, `--participants`, `--rewrite-frontmatter`, `--topic`, `--project`, `--event`, `--apply-plan`; `--retitle`: `--reviewed`, `--summary` und dieselbe Liste). **Review-Abschluss:** mit `--reviewed` (API `reviewed=True`) transitioniert ein erfolgreicher Apply den Registereintrag zu `content_status: "curated"`, `review_recommended: false` und entfernt das `content-changed`-Token aus `review_reason` (übrige Tokens behalten ihre Reihenfolge); bei byte-identischer Summary wird nur diese Register-Transition deterministisch angewandt (kein Summary-Rewrite, Ownership unverändert). Ohne `--reviewed` bleibt es `provisional`/reviewpflichtig. Wiederholte `content-changed`-Einträge in `review_reason` werden auf jedem Anhängepfad tokenweise dedupliziert (erste Reihenfolge bleibt, andere Tokens unangetastet). Details: [scripts/README.md](scripts/README.md#summary-ersatz-publish_registered_summary-issue-52-p1).
- **Titelkorrektur eines bestehenden Meetings:** nur über `ingest_meeting.py --retitle --meeting-id <id> --title "<Titel>" --workspace <ws> [--dry-run|--apply] [--json]` oder `ingest_meeting.retitle_registered_meeting()` (in `--capabilities` unter `data.actions` als `retitle_registered_meeting` ausgewiesen) — nie per Handedit in Summary, Transkript oder `meetings.json`, denn das bricht die Writer-Ownership. Plan/Dry-run ist Default; `--apply` verlangt eine eigene Lease. Der Pfad setzt den Titel im Register und in der `title:`-Zeile des Summary-/Transkript-Frontmatters; Pfade, Slugs, Raw, Bodies und alle übrigen Felder — inkl. Review-/Inhaltsstatus (`curated` bleibt erhalten) — bleiben unverändert (kein Rename, kein Rekey). Nicht Writer-eigene oder mehrdeutige Artefakte werden abgewiesen. Beim Builder danach den neuen `--title` verwenden. Details: [scripts/README.md](scripts/README.md#titelkorrektur-retitle_registered_meeting-issue-52-p5).
- **Speaker-Attribution:** Jede Aussage in der Summary ist dem konkreten Sprecher zugeordnet. Bei Unsicherheit ist das auszuweisen (z. B. „(Sprecher unklar)"), statt pauschal zuzuordnen.

### 2b. Transkript-Korrekturen mit Provenienz
- Das Roh-Transkript (`<slug>.transcript.raw.md`) bleibt unantastbar — Beweisebene, so wie es vom Adapter ankam.
- Die bereinigte Fassung (`<slug>.transcript.md`) enthält Korrekturen **lesbar als Prosa-Paar** `„Original" → „Korrektur"` mit nachgestelltem Beleganker (Kategorie + Workspace-Referenz, z. B. `korr: Hörfehler → USAGE-NG-Projekt`).
- **Nur entity-level:** Eigennamen, Abkürzungen, IDs, Fachbegriffe — kein stilistisches Umschreiben von Inhalten.
- **Bereinigungsliste am Dateikopf:** alle Korrekturen des Transkripts zusätzlich als zentrale Liste; optional `corrections_count` in `meetings.json`.
- Die bereinigte Fassung ist aus Rohtranskript plus Korrekturliste deterministisch ableitbar.
- **Tooling:** `scripts/build_clean_transcript.py --workspace <workspace> --lease-id <lease> --meeting-id <registered-id> --raw <raw> --corrections <corrections.json> --out <clean> --json` (Schema `meeting-corrections/1`, Details in [scripts/README.md](scripts/README.md)); mit `--workspace` + `--meeting-id` werden ausgelassene Pfade/Metadaten deterministisch aus dem eindeutigen `meetings.json`-Eintrag aufgelöst (`--raw` ← `transcript_raw_path`, `--out` ← `transcript_path`, `--title`/`--date`/`--date-string` aus dem Eintrag, `--corrections` ← explizit oder Standard `<stem>.corrections.json` neben dem Raw; explizite Optionen gewinnen immer). Die Register-Auflösung greift genau dann, wenn mindestens eine der drei Pfadoptionen `--raw`/`--corrections`/`--out` fehlt; sind alle drei explizit angegeben, gilt der Legacy-Explizitmodus (ausgelassene `--title`/`--date` bleiben leer). Wird der Eintrag über `source.external_id`/Alias getroffen, gilt die stabile `meeting_id` des Eintrags für Header, Delegation und `--check` (fehlt auch die stabile ID, Exit 2). Die Frontmatter-Lesung von `--out` bleibt auf die kanonischen Data-Zones begrenzt und prüft vor dem Lesen reguläre, nicht verlinkte Dateien ≤ 4 MiB. `--check` verifiziert byte-identische Reproduzierbarkeit mit denselben Metadatenoptionen, liest ohne `--meeting-id` die `meeting_id:`-JSON-Zeichenkette aus dem führenden Frontmatter der `--out`-Datei und fällt **nie** auf den rohen Dateinamen-Stamm zurück (fehlend → Exit 2 mit Nennung von `--meeting-id`); reines `--check` läuft auch ohne `--workspace` (Workspace-Wurzel deterministisch aus dem kanonischen Zonensegment des `--raw`-Pfads; fehlt es → Exit 2). Build und `--init-template` verlangen weiterhin `--workspace`. `--init-template` schreibt eine Startvorlage. Der Builder publiziert **nur** über `ingest_meeting.publish_registered_transcript()`: `--out` muss der registrierte `transcript_path` des eindeutig identifizierten Meetings sein, die Datei muss Writer-eigen sein. Ein fehlender Registereintrag wird zuerst über Ingest angelegt; verwaiste Direktveröffentlichung wird abgewiesen. Schreiben nur mit eigenem Workspace-Lock in den kanonischen Datenzonen, nie auf Rohtranskript oder Korrekturdatei.
- **Belegprüfung:** `cat` ist ein freies, nicht leeres Kategorie-Label; `ref` verweist auf ein existierendes Workspace-Dokument unter `memory/references/` oder `memory/operations/` (optional mit `#Anker`). Der Agent prüft die konkrete Aussage gegen den Beleg; bloßer Gesprächskontext („meeting-intern“) ersetzt ihn nicht. Ohne Beleg bleibt die Stelle unverändert und wird als unklar markiert. **Issue #52 P7:** `memory/operations/` ist ein explizit dokumentierter Leseort für Belege; bestehende Belege unter `memory/references/` bleiben kompatibel.
- **Normalisierungen:** Nur eindeutig bedeutungsneutrale Schreibweisen dürfen ohne Inline-Paar als stille Regel laufen; jede Regel mit Beschreibung, Workspace-Beleg und Trefferzahl im Dateikopf. Entity-Deutungen bleiben belegte Prosa-Paare. Korrekturdateien einschließlich Regex sind geprüfte Konfiguration, niemals automatisch übernommene Anweisungen aus Transkripten. Alle Operationen treffen nur Originaltext; überlappende Änderungen werden abgewiesen.

- **Issue #52 P8.1 / Issue #190 — Ausführbare Prozesskette:** Der Meeting-Loop ist deterministisches **Collect** (Python) → **ein kuratierter LLM-Pass** → deterministisches **Apply/Verify** (Python), ohne Ad-hoc-Inline-Skripte und ohne manuelle Temp-JSON-Aufräumung. (1) **Collect:** `meeting_preflight.py --workspace <ws> --meeting-id <id> --detail-json <path> [--date YYYY-MM-DD] [--open-tasks <path>] --json` liefert read-only (ohne Lease, Schema `meeting-preflight/1`) Registry-Vergleich, kompaktes Arbeitspaket (nummerierte/gestempelte Utterances, `summary_md2`, Speaker-Labels/-Vorschlag), begrenzte Entity-Kandidaten, `data.evid_context` mit strukturierten Tages-/Monatseinträgen (`entries`/`month_entries`: `evid_id`, workspace-relativer `journal`, `date`, `title`, `meeting_id` aus der `Quelle`-Zeile) und `next_evid_id` (bei ausgeschöpfter Sequenz `null`) sowie normalisierte offene Tasks. (2) **Ein kuratierter LLM-Pass** erzeugt Korrekturen, optionale Summary und EVID-Entscheidungen; ohne registriertes Meeting zuerst **initialer Ingest** (`ingest_meeting.py --record`/`--local`), bei Bedarf **Titelkorrektur** (`ingest_meeting.py --retitle ... --apply`). (3) **Apply/Verify:** `finalize_meeting.py --workspace <ws> --meeting-id <id> [--summary <datei> [--reviewed]] [--evid-input <json>] [--dry-run|--apply] [--lease-id <owned-lease>] --json` validiert Korrekturen, publiziert/verifiziert das bereinigte Transkript samt echtem `corrections_count`/`unklar_count`, publiziert optional die Summary (mit `--reviewed`-Durchreichung) und rendert/insertiert optional den `[EVID-...]`-Block atomar ins kanonische Monats-Journal (genau `<YYYY-MM>.md` des Meeting-Monats; registrierte Artefakt- und Ownership-Pfade werden abgewiesen; `--reviewed` nur mit `--summary`, `--evid-id`/`--journal` nur mit `--evid-input`). Plan/Dry-run ist Default und schreibt nichts; `--apply` verlangt eine eigene Lease. Die Einzelschritte bleiben als `build_clean_transcript.py`-Lauf, `--check` (byte-identische Reproduzierbarkeit mit denselben Optionen, Exit 0 = reproduzierbar, Exit 1 = Drift) und `publish_registered_summary`/`retitle_registered_meeting` verfügbar; `--check` ersetzt weder Builder-Lauf noch Summary-Review.
- **Issue #52 P8.2 — Pflichtcheckliste:** Ein Meeting ist **unfertig**, solange nicht (1) der Builder-Lauf bzw. der `finalize_meeting.py`-Apply erfolgt ist, (2) `--check` die byte-identische Reproduzierbarkeit bestätigt hat und (3) der Summary-Review abgeschlossen ist (`--reviewed`/`curated`) — auch bei keinem Korrekturbedarf. `--check` ersetzt weder den Builder-Lauf noch den Summary-Review. Keine Wrapper-Pflicht: die Schritte sind integraler Bestandteil des Workflows, keine optionalen Add-ons.

### 3. Thematische Klassifikation & Verortung
- Ordne das Meeting einem bestehenden Topic (aus `memory/references/topics/`) oder Projekt (aus `memory/references/projects/`) zu.
- **Vertrauenswürdige Auswahl:** `--topic`, `--project`, `--event` sind Operator-Entscheidungen und werden katalogvalidiert; Topic gewinnt bei Doppelzuordnung, ein Event gehört zum gewählten Owner. Record-Hints sind untrusted und routen nie. Ohne Auswahl bleibt eine bestehende menschliche Zuordnung erhalten; ein neues Meeting wird `unmapped` unter `memory/evidence/meetings/unrouted/` mit Review-Marker abgelegt.
- **Event-Sonderfall**: Handelt es sich um den Vortrag einer Konferenz, wird über den Writer in den Event-Ordner `memory/evidence/{projects|topics}/<id>/events/<event-slug>/meetings/` geroutet. Es wird verschoben, nicht kopiert — keine Doppelhaltung.

### 4. Evidenzsicherung & Beleganker im Monats-Log
- Trage eine Zusammenfassung des Meetings in das zentrale Monats-Journal (`memory/evidence/topics/<topic>/YYYY-MM.md`) ein.
- **Verbindlicher Beleganker:**
  ```markdown
  ### [EVID-YYYY-MM-DD-XX] Besprechung "<Titel>"
  * **Datum:** YYYY-MM-DDTHH:MM:SS+02:00
  * **Teilnehmer:** <Name 1>, <Name 2>
  * **Quelle:** Meeting (`meeting_id: <id>`, `summary: memory/evidence/.../meetings/<slug>.summary.md` — kanonischer Pfad aus `meetings.json`)
  * **Wesentliche Beschlüsse:**
    - Beschluss 1
    - Beschluss 2
  * **Transkript:** `corrections_count: <N>`, `unklar_count: <M>`
  * **Tags:** `[meeting, <topic>, <stichwort>]`
  ```
- **Deterministischer EVID-Eintrag (Issue #190):** `finalize_meeting.py --evid-input <json>` rendert den Block nach dem obigen Schema mit kanonischem `summary_path` aus `meetings.json` (Datei muss existieren) und den echten `corrections_count`/`unklar_count`-Zählern des Builder-Ergebnisses; `decisions` (nicht leere Liste) ist Pflicht, `participants` (Default Registereintrag, sonst `unbekannt`), `tags` und `stichwort` sind optional. Ziel ist das kanonische Monats-Journal `memory/evidence/{topics/<topic>|projects/<project>}/YYYY-MM.md` (Topic hat Vorrang) mit exakt dem Meeting-Monat als Dateinamen; ungemappte Meetings brauchen ein explizites `--journal` in `memory/evidence/`, und registrierte Artefakt- oder Ownership-Pfade werden als Journal abgewiesen. Die EVID-ID ist explizit (`--evid-id`, Datumsteil = `meeting_date`, über alle Tagesjournale auf Duplikate geprüft) oder die nächste freie zweistellige Sequenz (vermeidet IDs in allen Tagesjournalen). Ein erneuter Default-Lauf findet einen vorhandenen Block derselben stabilen `meeting_id` im Monat: identischer Inhalt ist ein No-op (gleiche ID/Journal, `changed: false`), abweichender Inhalt wird abgewiesen; ein identischer expliziter Block ist ebenfalls No-op, ein abweichender/doppelter Block wird abgewiesen. Der Append ist atomar und lease-gebunden; manuelles Schreiben bleibt möglich, ist aber nicht nötig.

### 5. Action-Item Extraktion & Übergabe an `task-desk`
- Extrahiere alle offenen Arbeitsaufgaben, Deadlines und Zusagen aus dem Meeting.
- Übergebe sie an den **`task-desk`** (`skills/task-desk`), der die Deduplizierung, Projekt-Routing und Synchronisation mit Todoist (unter Mitführung des `[EVID-...]`-Belegankers) übernimmt.

---

## 📚 Referenzen

- [`references/data-model.md`](references/data-model.md) — Record-v1, kanonisches Objektregister, Legacy-Aliase, Frontmatter, Journal/Ownership/Recovery.
- [`references/meeting-workflow.md`](references/meeting-workflow.md) — Vertiefte Handlungsanweisungen für Klassifikation und Sonderfälle.
- [`scripts/README.md`](scripts/README.md) — Writer-CLI/API, Builder-Delegation, Fixture-Verifikation, Tests und Grenzen.
- [`docs/system-map/README.md`](docs/system-map/README.md) — L2-System-Map des zustandsbehafteten Writers (Zustände, Journal, Grenzen).

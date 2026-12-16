# Meeting Workflow & Triage Guidelines

> **Skill:** `office-intelligence/meeting-desk`

---

## 1. Klassifikations-Entscheidungsbaum

```
[Adapter/Operator erzeugt genau einen meeting-record/1]
        │
        ▼
ingest_meeting.py validiert Record und Katalogauswahl
        │
        ├── Fehler vor dem Write ──► Exit 2, keine Mutation
        ├── offenes Journal ──────► Exit 3, zuerst --inspect/--recover
        │
        ▼
Routing (vertrauenswürdig, nicht aus Record-Hints)
  ├── --event <slug> + --topic/--project
  │      ──► memory/evidence/{topics|projects}/<id>/events/<event>/meetings/
  ├── --topic <slug>  ──► memory/evidence/topics/<id>/meetings/
  ├── --project <slug> ─► memory/evidence/projects/<id>/meetings/
  └── keine Auswahl
         ├── bestehende menschliche Zuordnung bleibt erhalten
         └── neu ──► memory/evidence/meetings/unrouted/ (unmapped, Review)
```

Topic gewinnt bei Doppelzuordnung (stabilerer Ort), das Event muss zum gewählten
katalogisierten Owner gehören. `channel` bleibt Metadatum, nie Ordnerstruktur.
Es wird verschoben, nicht kopiert; die Registerpfade sind SSOT.

---

## 2. Record, Writer und Register

- Adapter liefern Offline-Records (`meeting-record/1`, siehe
  [`data-model.md`](data-model.md)); sie schreiben weder Dateien noch Register.
- Der Writer prüft Record-Version, Typen, Größen/Tiefe, Eigentümer-Lease,
  Katalogbindung und alle Zielpfade **vor** der ersten Mutation.
- Neue Dateien werden no-clobber erstellt; generierte Updates nur gegen den
  gebundenen Ownership-Hash. Nicht Writer-eigene Dateien werden nicht
  überschrieben. Raw bleibt unveränderlich.
- Ein unveränderter Reingest ist ein No-op und erhält `accepted`-Inhalte sowie
  menschliche Reviewentscheidungen. Neuer/geänderter Inhalt wird `provisional`
  und reviewpflichtig; ein Import ist kein Content-Approval.
- Manuell/lokal: Plan/Dry-run ist Standard, Apply verlangt den Plan-Hash.
  `--local --summary ... [--transcript ... [--raw ...]]` nutzt denselben Record
  und Writer; Quellbytes bleiben exakt, Raw unverändert, Quellen werden erst
  nach der Register-Publikation hashgebunden verschoben. Unbekannte Optionen
  (z. B. `--upgrade`) sind Fehler, keine stille Migration.
- Fehlendes Register ≠ beschädigtes Register: ein fehlendes Register wird neu
  angelegt, ein beschädigtes oder nacktes Array wird abgewiesen.
- **Issue #190 — Publish/Retitle per CLI:** Summary-Ersatz läuft über
  `ingest_meeting.py --publish-summary --meeting-id <id> --summary <datei>
  --workspace <ws> [--reviewed] [--dry-run|--apply] --json`; mit `--apply` und
  eigener Lease ersetzt er nur die registrierte, Writer-eigene Summary. Plan ist
  Default (keine Lease, keine Mutation). `--reviewed` setzt bei Erfolg
  `content_status: "curated"`, `review_recommended: false` und entfernt
  `content-changed` aus `review_reason` (andere Tokens in Reihenfolge bleiben;
  bei byte-identischer Summary nur die Register-Transition). Ohne `--reviewed`
  bleibt geänderter Inhalt `provisional`/reviewpflichtig; wiederholte
  `content-changed`-Einträge werden dedupliziert. Titelkorrektur läuft über
  `--retitle --meeting-id <id> --title "<Titel>"` (plan/apply, gleiche
  Lease-Regel) und lässt Pfade, Slugs, Raw, Bodies und Review-/Inhaltsstatus
  unverändert.

### 2b. Deterministischer Meeting-Loop: Collect → kuratierter LLM-Pass → Apply/Verify

- **Collect (`meeting_preflight.py`, read-only, keine Lease):**
  `--workspace <ws> --meeting-id <id> --detail-json <pfad> [--date YYYY-MM-DD]
  [--open-tasks <pfad>] --json` liefert im Sechs-Feld-Envelope `data.schema:
  "meeting-preflight/1"` den Registervergleich (`registered`/`new`),
  das kompakte Arbeitspaket (Utterances `[<idx> | <mm:ss> | <speaker>] <text>`,
  `summary_md2`, Speaker-Labels/-Vorschlag), begrenzte Entity-Kandidaten aus den
  Workspace-Referenzen, `evid_context` mit strukturierten `entries` (Meeting-Tag)
  und `month_entries` (Monat, andere Tage/Journale) inkl. `journal`, `title`,
  `meeting_id` und `next_evid_id` (`null` bei ausgeschöpfter Sequenz) sowie
  normalisierte offene Tasks. Fehlende/ungültige Eingaben enden Exit 2 ohne
  Schreiben; ein beschädigtes/Legacy-Register ist fail-closed.
- **Ein kuratierter LLM-Pass:** Auf Basis des Pakets Korrekturen
  (`meeting-corrections/1`, belegte Refs), bei Bedarf eine neue Summary und die
  EVID-Entscheidungen (`--evid-input`) erzeugen. Ohne registriertes Meeting
  zuerst initialer Ingest; Titelkorrektur vor der Publikation per `--retitle`.
  Die CLI-Subcommands weisen modus-irrelevante Optionen (`--retitle --reviewed`,
  `--retitle --summary`, `--publish-summary --title`, `--transcript`, `--raw`
  usw.) vor Planung/Mutation mit Exit 2 ab.
- **Apply/Verify (`finalize_meeting.py`):** Ein Aufruf validiert Korrekturen,
  baut/prüft das bereinigte Transkript über den Builder/Writer (echte Zähler
  `corrections_count`/`unklar_count`), publiziert optional die Summary (inkl.
  `--reviewed`) und rendert/insertiert optional einen EVID-Block atomar ins
  kanonische Monats-Journal. Plan/Dry-run ist Default ohne Lease/Mutation;
  `--apply` verlangt eine eigene Lease und ein ruhiges Journal, prüft alle
  Stufen vor der ersten Mutation und liefert Exit 0/2/3 (`meeting-finalize/1`).
  EVID-Ziel: `memory/evidence/{topics/<topic>|projects/<project>}/YYYY-MM.md`
  (Topic vor Projekt; Dateiname exakt Meeting-Monat), ungemappte Meetings brauchen
  `--journal` innerhalb `memory/evidence/`; registrierte Artefakt-/Ownership-Pfade
  werden abgewiesen. Der gerenderte Block folgt SKILL §4 mit Datum
  (`dateString` oder `meeting_date`), Teilnehmern (Input > Register >
  `unbekannt`), `Quelle` mit stabiler `meeting_id` und kanonischem
  `summary_path` (Datei muss existieren), Beschlussliste, echten
  `corrections_count`/`unklar_count`-Zählern und Tags `[meeting,
  topic-or-project-slug, ...extras]`. EVID-ID explizit (`--evid-id`, Datumsteil
  = `meeting_date`, über alle Tagesjournale geprüft) oder nächste freie Sequenz;
  erneuter Default-Lauf findet den Block derselben stabilen `meeting_id` im
  Monat (identisch = No-op, abweichend = Rejection); identischer Block gleicher
  ID = No-op. `--reviewed` ohne `--summary` sowie `--evid-id`/`--journal` ohne
  `--evid-input` werden Exit 2 abgewiesen.
- **Builder-Einzelweg:** `build_clean_transcript.py --check` fällt nie auf den
  Dateinamen-Stamm zurück (Meeting-ID aus dem Frontmatter der `--out`-Datei oder
  Exit 2), läuft für reines `--check` auch ohne `--workspace` (kanonisches
  Zonensegment des `--raw`-Pfads), und mit `--workspace` + `--meeting-id` werden
  ausgelassene Pfade/Metadaten samt Standard `<stem>.corrections.json` aus
  `meetings.json` aufgelöst (explizite Optionen gewinnen). Die Register-Auflösung
  greift genau dann, wenn mindestens eine Pfadoption `--raw`/`--corrections`/
  `--out` fehlt; bei allen drei expliziten Pfaden bleiben ausgelassene
  `--title`/`--date` leer (Legacy-Explizitmodus). Alias-Treffer über
  `source.external_id` verwenden die stabile `meeting_id` des Eintrags; die
  `--out`-Frontmatter-Lesung ist containment-geprüft und auf reguläre Dateien
  ≤ 4 MiB begrenzt. Die
  Pflichtkette Builder-Lauf/`--check`/Summary-Review bleibt auch bei Nutzung des
  Finalize-Helfers inhaltlich bindend.

---

## 3. Synthese & Qualitätskriterien für Zusammenfassungen

Wenn automatische Zusammenfassungen unvollständig sind:
1. **Workspace-Kontext laden:** Vor jeder Synthese und jeder Korrektur relevante `topics.json`- / `projects.json`-Einträge, Topic-/Projekt-Dokumente (Dossier, Annex, Feldinventar, Hands-on-Dateien) sowie Operations-Notizen mindestens oberflächlich einbeziehen — ohne Beleganker keine Korrektur, Fundstelle als „offen/unklar" markieren.
2. **Transkript lesen:** Vollständigen Text durchgehen.
3. **Sprecher zuordnen:** Wer vertritt welche Position? Jede Aussage bekommt ihren konkreten Sprecher; Unsicherheit ausweisen („Sprecher unklar"), nie pauschal zuordnen.
4. **Ergebnis festhalten:** Was wurde verbindlich vereinbart?
5. **Fristen notieren:** Gibt es konkrete Datumszusagen?
6. **Action-Items exportieren:** Direkte Übergabe an `skills/task-desk`.
7. **Transkript-Provenienz sichern:** Roh-Transkript (`<slug>.transcript.raw.md`) unangetastet lassen; Korrekturen nur in der bereinigten Fassung (`<slug>.transcript.md`) als lesbares Prosa-Paar `„Original" → „Korrektur"` mit Beleganker (Kategorie + Workspace-Referenz), nur entity-level (Eigennamen, Abkürzungen, IDs, Fachbegriffe), Bereinigungsliste am Dateikopf.
   Für den Builder gelten [CLI und Prüfschritte](../scripts/README.md): geprüfte Korrekturdatei, keine Gesprächskontext-Deutung ohne Workspace-Beleg, stille Regeln nur für bedeutungsneutrale Schreibweisen. Der Builder publiziert ausschließlich über den Writer auf den registrierten `transcript_path`; `--check` bleibt read-only. Überlappende Änderungen müssen in der Korrekturdatei aufgelöst werden, nicht durch eine implizite Reihenfolge.

---

## 4. Journal, Teilabbruch und Recovery

- Ein offenes Journal sperrt jede mutierende Writer-Operation, auch den Builder.
  Ergebnis ist `recovery_required` (Exit 3), nie Erfolg.
- `--inspect` ist read-only; `--recover` ist explizit, lease-gebunden und
  forward-only. Fremde Bytes, fehlende Ziele, korrupte oder mehrere Journale
  stoppen ohne Mutation, ebenso ein nicht passender Workspace-Fingerprint.
- Wiederaufnahme verlangt unveränderte Journal-/Stage-Hashes und pro Datei
  zulässigen Vor- oder Nachzustand. Raw-Evidenz wird nie verändert; Recovery ist
  keine Bestandsmigration.
- Keine Multi-File-ACID-/Power-Loss-Garantie, keine Race-Freiheit gegen einen
  bösartigen gleichzeitigen Dateisystemakteur, keine globale Snapshot-Isolation
  für nicht journalbewusste Leser.

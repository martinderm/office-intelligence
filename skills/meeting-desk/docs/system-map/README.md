# Meeting-Desk - L2 System Map (ICM Form 6)

**Standalone-Guard (#38):** Der explizite Writer-/CLI-Installationspfad geht dem
gemeinsamen Operator-Environment `WORKSPACE_LOCK_ROOT` vor; danach folgt der
kompatible Alias `MEETING_DESK_WORKSPACE_LOCK_ROOT`, zuletzt der Installations-
Sibling des Bundles. Fehlende oder unvollständige Installation (#52 P3) meldet im
Writer und im Builder (auch `--init-template`) den gewählten Root, die erwarteten
Dateien `<root>/scripts/workspace_lock_guard.py` und
`<root>/scripts/invoke_workspace_lock.py` und das Beispiel
`.agents/skills/workspace-lock` (nicht `.agents/skills`); der Builder verdeckt das
nicht als Lease-Fehler. Kein CWD-/Payload-Fallback, keine Suche; Ownership, Guard
und Recovery bleiben unverändert.

> **Metrik (DOC-M1):** 21 Dateien (`git ls-files --cached --others --exclude-standard`,
> 2026-12-16) · 244 Testmethoden in 6 Modulen (`test_ingest_meeting.py`,
> `test_build_clean_transcript.py`, `test_issue190_ingest_cli.py`,
> `test_issue190_builder_check.py`, `test_issue190_preflight.py`,
> `test_issue190_finalize.py`) plus Crash-Treiber und Fixture-Paket.
> Diese Kopfzeile ist die kanonische Metrik-SSOT; L1 nennt nur Dateizahl + Anker.
> **Issue #52 P7:** 11 neue Testmethoden für den operations-Beleg-Leseort in
> `test_build_clean_transcript.py` (akzeptiert, Grenzfälle abgewiesen,
> main-`--check`-Pfad). **Issue #190:** 57 neue Testmethoden in 4 Modulen
> (Ingest-CLI 19, Builder-Check/Auflösung 12, Preflight 7, Finalize 19) für
> CLI-Subcommands, `curated`/Token-Dedupe, `--check`/Register-Auflösung sowie
> Preflight-/Finalize-Kette inkl. EVID-Rendering und Review-Fix-Härtung.
>
> **Typ:** ICM Form 6, L2 des Sub-Skills `meeting-desk`
> **Gültig für:** `skills/meeting-desk/` (Bundle-relativ)

---

## 1. Rolle und Grenze

`meeting-desk` besitzt den zustandsbehafteten Meeting-Ingest: Record-Validierung,
vertrauenswürdiges Routing, Objektregister, Artefaktpublikation, Journal,
Ownership und Recovery. **Eine** Schreibgrenze für Meeting-Artefakte:
`scripts/ingest_meeting.py` (inkl. CLI-Subcommands `--publish-summary` /
`--retitle` als dünne Hüllen über die bestehenden Seams). Der deterministische
Meeting-Loop ist Collect (`meeting_preflight.py`, read-only) → ein kuratierter
LLM-Pass → Apply/Verify (`finalize_meeting.py`), das Korrekturen validiert,
Builder-Publikation + byte-identischen Check ausführt, optional die Summary
publiziert und optional einen EVID-Block atomar ins kanonische Monats-Journal
schreibt; der Clean-Transcript-Builder delegiert weiterhin ausschließlich an
`publish_registered_transcript`.

```
Adapter (fireflies/ticnote/zoom/manual/vimeo-webvtt)
   │  meeting-record/1 (UTF-8 JSON, stdin oder Datei)
   ▼
ingest_meeting.py ── validate/bound ── catalog routing (trusted flags)
   │                       ▲ CLI --publish-summary / --retitle
   │
   ├── memory/evidence/{topics|projects|...}/meetings/<stem>.{summary,transcript,transcript.raw}.md
   ├── memory/evidence/meetings/meetings.json        (Objektregister, zuletzt)
   └── data/meeting-desk/{journal/,ownership.json}   (Staging/Recovery/Ownership)

meeting_preflight.py (read-only) ──► LLM-Pass ──► finalize_meeting.py (Plan/Apply)
                                                    ├── Korrekturen validieren
                                                    ├── Builder build + byte-check (echte Zähler)
                                                    ├── optional Summary-Publish (--reviewed)
                                                    └── optional EVID-Append ins Monats-Journal
```

Nicht im Besitz des Writers: API-/OAuth-Transport, Klassifikationsfreigabe,
Content-Approval (nur die explizite `--reviewed`/`curated`-Transition),
Task-Dispatch, Mail-/Cloud-Mutationen, Consumer-Migration. Ad-hoc-Exporte
bleiben stdout oder `.meeting-export.json` unter `data/`. Preflight und Finalize
sind Stdlib-only, nutzen keine Netzwerkaufrufe und keine Cross-Skill-Importe.

---

## 2. Nomen

| Objekt | Ort / Schema | Wesentliche Regeln |
| :--- | :--- | :--- |
| `meeting-record/1` | Transport, stdin/Datei/`--local` | exakte Root-/Blockfelder; Erweiterungen nur inert in `source_metadata`; strikt begrenztes JSON; beobachtete Start-Basis erlaubt |
| Register | `memory/evidence/meetings/meetings.json` | Objekt mit `meetings`-Liste; Root-Extras/untouched entries bleiben; Legacy-Array = Rejection, keine Migration; gematchte stabile ID/Pfade bleiben erhalten |
| Registereintrag | 25 kanonische Felder + erhaltene Legacy-/Unknown-Felder | stabile Identität (`meeting_id`/`id`/source pair), opake Unicode-IDs exakt (≤512, keine Steuerzeichen), Dateinamen nur per Hash; keine Re-ID; unsourced Legacy nur über belegten Quell-Präfix |
| Summary/Transkript | `*.summary.md`, `*.transcript.md` | generierte Frontmatter, byte-exakter Body, `status: provisional` bis menschliche Freigabe; `null` = nicht geliefert, nie Löschen |
| Content-/Review-Status | Registerfelder `content_status`, `review_recommended`, `review_reason` | neue/geänderte generierte Inhalte `provisional`/reviewpflichtig; additive menschliche Status `accepted` (nur erhalten) und `curated` (Issue #190, nur durch `--reviewed`-Summary-Publish); `review_reason` ist geordnete Semikolon-Tokenliste mit tokenweiser `content-changed`-Dedupe beim Anhängen und ordnungserhaltendem Entfernen; `curated` bleibt bei unverändertem Reingest/Retitle erhalten, geänderter Inhalt fällt auf `provisional` zurück |
| Summary-Ersatz | `publish_registered_summary` (Python-API + CLI `--publish-summary`) | ersetzt **nur** den registrierten `summary_path` eines eindeutig identifizierten Meetings (Issue #52 P1, CLI Issue #190); CLI: Plan/Dry-run Default ohne Lease/Mutation, `--apply` nur mit eigener Lease, sechs-Feld-Envelope/Exit 0/2/3; `--summary` = komplette Datei inkl. Frontmatter (UTF-8, regulär, ≤ 4 MiB, Steuergrenzen), ungültige Eingabe vor Mutation/Plan abgewiesen; Transkript, Raw und deren Ownership-Einträge bleiben byte-/eintragsgleich; nur Ersatz, nie Neuanlage (ohne registrierten `summary_path`/Datei Rejection, kein Orphan); `--reviewed`/`reviewed=True` setzt `content_status: curated`, `review_recommended: false` und entfernt `content-changed` (übrige Tokens in Reihenfolge), auch bei byte-identischer Summary rein als Register-Transition ohne Rewrite/Ownership-Änderung; ohne Flag `provisional` + dedupliziertes `content-changed` |
| Titelkorrektur | `retitle_registered_meeting` (Python-API + CLI `--retitle`) | setzt **nur** `title` im Registereintrag und die `title:`-Zeile im Summary-/Transkript-Frontmatter eines eindeutig identifizierten, Writer-eigenen Meetings (Issue #52 P5, CLI Issue #190); CLI Plan/Dry-run Default, `--apply` mit eigener Lease; Pfade/Slugs, Raw, Bodies, übrige Frontmatter-/Registerfelder, Review-/Content-Status (inkl. `curated`) und Ownership der unberührten Artefakte bleiben identisch; kein Rename/Rekey |
| Raw | `*.transcript.raw.md` | byte-exakt, kein Frontmatter, nach Erstpublikation unveränderlich; auch ohne Clean-Transcript eigenständig registriert; `null` lässt Bestand unverändert |
| Local sources | `--local --summary/--transcript/--raw` in kanonischen Zonen | gleicher Record/Writer; Plan+Hash, byte-exakt; je Quelle max. 4 MiB UTF-8-Bytes (`local_artifact_bytes`, vor dem Dekodieren; Meldung mit Artefaktart, relativem Pfad, Limit; Issue #49), C0-Steuerzeichen/U+007F mit Codepoint abgewiesen, CRLF/BOM unverändert; kindliche Links/Junctions/Hardlinks und Writer-State-/Katalogpfade vor Planung abgewiesen; Löschsteps journal-/hashgebunden nach Register. Große Raws werden in `data/inbox/` gestaged und per `--local` eingeliefert; > 4 MiB: Eskalation an den Owner (kein Split, kein Stub, kein manueller Evidence-Write) |
| Ownership | `data/meeting-desk/ownership.json` (`meeting-desk-ownership/1`) | Pfad → Meeting-ID, SHA-256, Größe, Art, Writer-Version, Zeit |
| Journal | `data/meeting-desk/journal/<id>.journal.json` (`meeting-desk-journal/1`) | Integritätsdigest, Prestate/Poststate, Steps, Stage-Hashes, Workspace-Fingerprint |
| Staging | `data/meeting-desk/journal/<id>/stage/NNN.bin` | geplante Zielbytes, vor Publikation gehasht |
| Beleg-Referenz | `ref` in Korrekturdatei (`meeting-corrections/1`) | muss existierendes Dokument unter `memory/references/` oder `memory/operations/` sein (optional mit `#Anker`); **Issue #52 P7:** `memory/operations/` ist explizit dokumentierter Leseort, Schreibzonen bleiben unverändert |
| Clean-Transcript-Builder | `build_clean_transcript.py` (`--check`, `--meeting-id`-Auflösung) | publiziert nur über `publish_registered_transcript`; `--check` ohne `--meeting-id` liest die `meeting_id:`-JSON-Zeichenkette aus dem führenden `--out`-Frontmatter oder Exit 2 (nie Dateinamen-Stamm-Fallback; Frontmatter-Read containment-geprüft, regulär/linkfrei/≤ 4 MiB); reines `--check` ohne `--workspace` leitet die Wurzel deterministisch aus dem kanonischen Zonensegment des `--raw`-Pfads ab (Build/`--init-template` brauchen `--workspace`); mit `--workspace` + `--meeting-id` greift die Register-Auflösung genau dann, wenn mindestens eine der drei Pfadoptionen `--raw`/`--corrections`/`--out` fehlt (alle drei explizit = Legacy-Explizitmodus mit leeren ausgelassenen Metadaten). Aufgelöst werden `--raw` ← `transcript_raw_path`, `--out` ← `transcript_path`, `--title`/`--date`/`--date-string` aus dem Eintrag, `--corrections` ← explizit oder Standard `<stem>.corrections.json`; Alias-Treffer über `source.external_id` verwenden die stabile `meeting_id` des Eintrags, explizite Optionen gewinnen, Fehlfälle Exit 2 |
| Preflight | `scripts/meeting_preflight.py` (read-only, `meeting-preflight/1`) | Issue #190: ohne Lease/Mutation/Netzwerk, Stdlib-only; Pflicht `--workspace`, `--meeting-id`, `--detail-json`, optional `--date`/`--open-tasks`; sechs-Feld-Envelope, Exit 0/2; `data`: `registry` (Vergleich gegen `meetings.json`, `registered`/`new`, korruptes/Legacy-Register fail-closed), `working_package` (nummerierte/gestempelte Utterances `[<idx> \| <mm:ss> \| <speaker>] <text>`, `summary_md2`, `speaker_labels`, `speaker_suggestion`), begrenzte deduplizierte `entity_candidates`, `evid_context` (strukturierte `entries` für den Tag und `month_entries` für den Monat mit `evid_id`/`journal`/`date`/`title`/`meeting_id`, `next_evid_id` oder `null` bei ausgeschöpfter Sequenz), normalisierte `open_tasks`; Grenzen 4 MiB Detail/Tasks, 1 MiB/2000 Entity-Dateien, 200 Begriffe, 5000 Journals/4 MiB |
| Finalize | `scripts/finalize_meeting.py` (`meeting-finalize/1`) | Issue #190: ein CLI-Aufruf, Plan/Dry-run Default ohne Lease/Mutation, `--apply` nur mit eigener aktiver Lease und ruhigem Journal, Exit 0/2/3; validiert/plant alle Stufen vor erster Mutation: Korrekturen (`meeting-corrections/1`, Refs, Overlaps), Builder-Ableitung + `publish_registered_transcript`-Plan, optionaler Summary-Publish (`--reviewed`-Durchreichung), optionaler EVID-Block; Apply: Builder-Delegation mit Byte-Identitätsprüfung (Drift → Recovery), echte `corrections_count`/`unklar_count`, optional Summary, optional atomarer EVID-Append (`tempfile`+`os.replace`, Journal unverändert seit Plan); `data`: `mode`, `corrections`, `transcript`, `summary` (oder `skipped`), `evid` (oder `skipped`); EVID-Rendering mit kanonischem `summary_path` (Datei muss existieren), Datum `dateString`/`meeting_date`, Teilnehmern (Input > Register > `unbekannt`), Tags `[meeting, topic-or-project, extras...]`, `--journal` Pflicht für ungemappte in `memory/evidence/` mit exaktem Monats-Dateinamen und ohne registrierte Artefakt-/Ownership-Pfade; Default-ID idempotent über `Quelle`-`meeting_id` in allen Monatsjournalen (identisch = No-op, abweichend = Rejection), explizite `--evid-id` über alle Tagesjournale geprüft/duplikatfrei, nächste freie Sequenz vermeidet alle Tages-IDs; `--reviewed` nur mit `--summary`, `--evid-id`/`--journal` nur mit `--evid-input` |

Details: [`references/data-model.md`](../../references/data-model.md).

---

## 3. Zustandsmaschine der Publikation

```
Preflight (read-only)
  record → identity match → routing/catalog → paths/hashes → no open journal
        │ Fehler
        ▼
     Rejected (Exit 2, keine Mutation)
        │ ok
        ▼
  Lease ownership (allow_legacy=False)
        ▼
  Stage bytes → journal(prepared, integrity+hashes) → journal(publishing)
        ▼
  step 1..n: re-check lease → publish → journal(step published)
        │   Dateien: no-clobber create | hash-bound replace | delete nur Cleanup
        │   Ownership vor Register
        ▼
  register publish (letzter Erstell-/Update-Schritt)
        ▼
  cleanup alter Pfade (nur Writer-eigen, hash-gebunden)
        ▼
  journal(completed) → journal identity/hash recheck → Journal/Stage entfernen → Applied (Exit 0)

Jeder Fehler nach Journalerstellung → journal(failed), Exit 3 recovery_required.
Plan-Rejection bei offenem Journal (z. B. veraltete Ownership nach unterbrochener
Publikation) der Registered-Artifact-Seams (Transkript/Summary/Titel) → ebenfalls Exit 3.
Unveränderter Reingest → Unchanged (Exit 0), kein Write.
```

**Zusätzliche Gates (Issue #190):**

- **Reviewed-Transition:** Nur der erfolgreiche Summary-Seam mit `reviewed=True` /
  CLI `--reviewed` setzt `content_status: curated`, `review_recommended: false`
  und entfernt das `content-changed`-Token (übrige Tokens in Reihenfolge); bei
  byte-identischer Summary bleibt die Summary samt Ownership unverändert und nur
  der Registerzustand wird deterministisch fortgeschrieben (Journal/Register-
  Reihenfolge unverändert). Geänderter generierter Ingest setzt wieder
  `provisional`/reviewpflichtig; Retitle lässt den Status unverändert.
- **Token-Dedupe:** `review_reason` wird auf jedem Anhängepfad als geordnete
  Semikolon-Tokenliste dedupliziert (erste Occurrence bleibt, andere Tokens
  unangetastet); Entfernen erhält die Reihenfolge der übrigen Tokens.
- **Builder-`--check` fail-closed:** kein Dateinamen-Stamm-Fallback — ohne
  `--meeting-id` zählt nur die `meeting_id:`-JSON-Zeichenkette im führenden
  `--out`-Frontmatter, sonst Exit 2 mit Nennung von `--meeting-id`; der
  `--out`-Read ist containment-geprüft und auf reguläre, linkfreie Dateien
  ≤ 4 MiB begrenzt. Reines
  `--check` ist ohne `--workspace` erlaubt (read-only, Wurzel aus kanonischem
  Zonensegment des `--raw`-Pfads; fehlt sie → Exit 2). Die
  Register-Auflösungsmode (`--workspace` + `--meeting-id`) greift genau dann,
  wenn mindestens eine Pfadoption `--raw`/`--corrections`/`--out` fehlt (alle
  drei explizit = Legacy-Explizitmodus mit leeren ausgelassenen Metadaten), ist
  fail-closed: unbekannte/mehrdeutige ID, beschädigtes/Legacy-Register, fehlende
  registrierte Pfade oder fehlende Korrekturdatei → Exit 2 ohne Stamm-/Slug-
  Raten; explizite Optionen gewinnen. Alias-Treffer über `source.external_id`
  normalisieren auf die stabile `meeting_id` des Eintrags (fehlt sie → Exit 2).
- **Preflight read-only:** `meeting_preflight.py` erzeugt das Kontextpaket ohne
  Lease, Lock oder Schreibzugriff (Exit 0/2); korrupte/Legacy-Register und
  ungültige/übergroße Eingaben enden fail-closed Exit 2.
- **Finalize-Plan/Apply:** alle angeforderten Stufen (Korrekturen, Builder,
  Summary, EVID) werden im Dry-run/Plan vor der ersten Mutation geprüft und
  geplant; Apply prüft Lease/Ownership und ruhendes Journal erneut, verifiziert
  die Builder-Ausgabe byte-identisch (Drift → `RecoveryRequired`), verwendet die
  echten `corrections_count`/`unklar_count` für das EVID-Rendering und schreibt
  den EVID-Block idempotent (identischer Block = No-op, abweichender Block
  gleicher ID = Rejection) atomar in das kanonische Journal. Default-ID-Läufe
  suchen zuerst in allen Monatsjournalen nach einem Block der stabilen
  `meeting_id` in der `Quelle`-Zeile (identisch = No-op mit bestehender ID/
  Journal, abweichend = Rejection); explizite IDs werden über alle
  Tagesjournale geprüft. Das Journal muss `<meeting_date[:7]>.md` sein und darf
  weder registrierter Artefaktpfad noch im Ownership-Record stehen;
  modus-irrelevante Flags (`--reviewed` ohne `--summary`, `--evid-id`/`--journal`
  ohne `--evid-input`) werden Exit 2 abgewiesen.

---

## 4. Routing und Pfade

| Auswahl | Ziel |
| :--- | :--- |
| `--topic` + `--event` | `memory/evidence/topics/<topic>/events/<event>/meetings/` |
| `--project` + `--event` | `memory/evidence/projects/<project>/events/<event>/meetings/` |
| `--topic` | `memory/evidence/topics/<topic>/meetings/` |
| `--project` | `memory/evidence/projects/<project>/meetings/` |
| keine (neu) | `memory/evidence/meetings/unrouted/`, `classification_status: unmapped` |
| keine (bestehend klassifiziert) | vorhandene Pfade/Zuordnung bleiben unverändert |
| explizites Rerouting | nur vollständiger Artefakt-Snapshot; unvollständig = Rejection vor Mutation; vollständig = Move + Cleanup erst nach Register |

Topic gewinnt bei Doppelzuordnung; Event muss im Katalog des gewählten Owners
stehen. Slugs werden gegen `topics.json`/`projects.json` validiert. Record-Hints
sind untrusted. Dateiname: `<datum|undated>-<title-slug>-<sha256(meeting_id)[:8]>`.

---

## 5. Sicherheits- und Integritätsgates

- **Record/JSON (`--record`):** Größe (1 MiB), Artefakte 512 KiB Zeichen
  (`artifact_chars`), Tiefe 32, 200 000 Nodes, Duplicate Keys,
  NaN/Infinity, Integer-Überlauf, Surrogates, NUL, unbekannte Felder.
- **Lokale Artefakte (`--local`):** 4 MiB UTF-8-Bytes je Quelldatei
  (`local_artifact_bytes`, Issue #49) statt Zeichenlimit; gleiche Semantikregeln
  (nicht leer, Transcript braucht Raw, UTF-8, Steuerzeichen); der öffentliche
  `validate_record()` bleibt der strikte 512-KiB-Adaptervalidator.
- **Register:** 16 MiB, max. 20 000 Einträge, Objekt+Liste, keine stillen
  Reparaturen; mehrdeutige Identität oder Quellsystem-Widerspruch stoppt.
- **Pfade:** kanonische Zonen, kein Traversal, keine Symlinks/Junctions/
  Reparse-Points, keine Hardlink-Aliase, keine Windows-Reserved/ADS/
  Trailing-Dot/Space; Bundle ist kein Workspace.
- **Ownership:** generierte Updates nur gegen den exakt gebundenen Hash; nicht
  Writer-eigene Dateien werden nicht überschrieben; identische Bytes sind No-op.
- **Summary-Ersatz (#52 P1):** gleiche Ownership-Regel, strenger gefasst:
  genau ein Registereintrag; `summary_path` unter `memory/evidence/`, Artefaktart
  kein `*.transcript.md`/`*.transcript.raw.md`-Name und kein Alias eines anderen
  Register-Pfadfelds (weder `transcript_path`/`transcript_raw_path` noch Pfad eines
  anderen Meetings); genau ein Ownership-Eintrag der Art `summary`, an die stabile
  Meeting-ID des Eintrags gebunden (nie an einen Alias), dessen SHA-256 zu den
  aktuellen Bytes passt; Datei muss existieren. Verstoß = Rejection (Exit 2) ohne Mutation. Inhalt
  ≤ 4 MiB UTF-8-Bytes, ohne NUL/C0/U+007F-Steuerzeichen (außer TAB/LF/CR). Geänderter
  Inhalt setzt `content_status: provisional`, `review_recommended` und
  `review_reason` (`content-changed`); identischer Inhalt = `Unchanged`, kein Write.
  Schreibt nur Summary, Ownership-Eintrag des Summary und Register-Review-Zustand
  (gleiche Journal-Reihenfolge, Register zuletzt).
- **Titelkorrektur (#52 P5):** dieselben Ownership-Regeln wie der Summary-Ersatz,
  je Artefaktart (`summary`/`transcript`, Ownership an die stabile ID gebunden,
  SHA-256 = aktuelle Bytes, keine geteilten/aliasierten Pfade); mindestens eines von
  Summary/Transkript muss registriert sein, das Raw wird nie gelesen oder geschrieben.
  Genau eine `title:`-Zeile im terminierten Frontmatter, Wert ein einzeiliger
  JSON-String; sonst Rejection (Exit 2) ohne Mutation. Fehlt Frontmatter oder
  `title:`-Zeile, bleibt das Artefakt byte-identisch. Nur tatsächlich geänderte
  Dateien erhalten einen neuen Ownership-Eintrag; Review-/Inhaltsstatus bleiben
  unverändert. Gleicher Titel = `Unchanged`, kein Write. Schreibt Dateien, Ownership,
  Register zuletzt (gleiche Journal-Reihenfolge).
- **Review-Status/Token (#190):** `curated` entsteht nur über den expliziten
  `reviewed`-Summary-Pfad (`--publish-summary --reviewed`/API `reviewed=True`);
  `review_recommended`/`review_reason` werden dort deterministisch fortgeschrieben
  (`content-changed` entfernt, übrige Tokens in Reihenfolge), ohne die Summary
  neu zu schreiben, wenn die Bytes identisch sind. `content-changed` wird auf
  jedem Anhängepfad dedupliziert; `--retitle` und unveränderter Reingest
  erhalten `curated`. Unveränderter Reingest/Retitle lassen Review-/Content-
  Status unverändert; neuer/geänderter generierter Inhalt setzt `provisional`.
- **Builder-`--check`/Register-Auflösung (#190):** `--check` prüft byte-identisch
  read-only (Exit 1 = Drift) und liest ohne `--meeting-id` nur die
  `meeting_id:`-JSON-Zeichenkette aus dem führenden `--out`-Frontmatter (kein
  Dateinamen-Stamm; fehlend/ungültig → Exit 2 mit `--meeting-id`-Hinweis); der
  `--out`-Frontmatter-Read ist containment-geprüft und nur für reguläre,
  linkfreie Dateien ≤ 4 MiB erlaubt. Reines `--check` braucht kein `--workspace`
  (Wurzel deterministisch aus dem kanonischen Zonensegment des aufgelösten
  `--raw`-Pfads, sonst Exit 2); Build und `--init-template` verlangen
  `--workspace`. Mit `--workspace` + `--meeting-id` greift die Register-Auflösung
  genau dann, wenn mindestens eine Pfadoption `--raw`/`--corrections`/`--out`
  fehlt (alle drei explizit = Legacy-Explizitmodus mit leeren ausgelassenen
  Metadaten); aufgelöst werden `--raw` ← `transcript_raw_path`, `--out` ←
  `transcript_path`, `--title`/`--date`/`--date-string` aus dem Eintrag,
  `--corrections` ← explizit oder `<stem>.corrections.json`; explizite Optionen
  gewinnen; Alias-Treffer (`source.external_id`) verwenden die stabile
  `meeting_id` des Eintrags (fehlt sie → Exit 2); mehrdeutige/unbekannte ID,
  kaputtes/Legacy-Register, fehlende Pfade/Datei → Exit 2 ohne Raten.
- **Preflight (#190):** `meeting_preflight.py` ist strikt read-only (kein
  Lease/Lock/Write, keine Netzwerk-/Cross-Skill-Aufrufe); Pflichtwerte werden
  validiert, Detail/Tasks ≤ 4 MiB strikt UTF-8/JSON (Duplicate Keys abgewiesen),
  Entity-Dateien ≤ 1 MiB/max. 2000 Dateien/max. 200 Begriffe, Journals ≤ 4 MiB/
  max. 5000 Dateien; `evid_context` liefert `entries`/`month_entries` als
  strukturierte Objekte (`evid_id`, workspace-relativer `journal`, `date`,
  `title`, `meeting_id` aus der `Quelle`-Zeile), deterministisch nach
  `(evid_id, journal)` sortiert, und `next_evid_id` als `null`, wenn keine freie
  Sequenz `01`..`99` bleibt; korruptes/Legacy-Register und alle Eingabefehler
  → Exit 2, `state: Rejected`, keine Mutation.
- **Finalize (#190):** Plan/Dry-run Default (keine Lease/Mutation) validiert
  Korrekturen (Schema/Refs/Overlaps), plant Transkript-Publish, Summary-Publish
  und EVID-Block vollständig vor der ersten Mutation. `--apply` verlangt eigene
  aktive Lease (`--lease-id`/`--conversation-id`) und ruhiges Journal (sonst
  Exit 3), prüft die Lease vor Mutationen erneut, verifiziert die Builder-
  Ausgabe byte-identisch (Drift → `RecoveryRequired`, Exit 3), nutzt echte
  `corrections_count`/`unklar_count` und schreibt den EVID-Block atomar
  (`tempfile` + `os.replace`) nur bei unverändertem Journal-Snapshot. EVID-ID:
  Default-Lauf findet einen vorhandenen Block der stabilen `meeting_id` in der
  `Quelle`-Zeile über alle Monatsjournale (identisch = No-op mit bestehender ID/
  Journal, abweichend = Rejection); sonst nächste freie Sequenz, die IDs in
  allen Tagesjournalen vermeidet. Explizite `--evid-id` (Datumsteil =
  `meeting_date`, echte ID) wird über alle Tagesjournale auf Duplikate/
  Konflikte geprüft (identischer Block derselben Meeting-ID = No-op). Das
  Ziel-Journal muss `memory/evidence/.../<meeting_date[:7]>.md` sein,
  `summary_path` muss kanonisch/existierend sein, ungemappte Meetings brauchen
  `--journal`, und registrierte Artefaktpfade oder Ownership-Pfade werden
  abgewiesen. `--reviewed` ohne `--summary` sowie `--evid-id`/`--journal` ohne
  `--evid-input` → Exit 2; Fehler/ungültige `--evid-input`-Daten/fehlende Lease
  → Exit 2 ohne Mutation; keine Cross-Step-Transaktionsbehauptung.
- **Raw:** unveränderlich; abweichender Raw-Inhalt unter derselben Identität
  stoppt.
- **Lease:** kanonischer Shared-Guard in place (`allow_legacy=False`), Root
  explizit (`--workspace-lock-root`/Env/Sibling); Prüfung vor und zwischen
  Publikationsschritten; kein Erwerb/Release durch den Writer.

---

## 6. Recovery-Vertrag

- `--inspect`: read-only; Journal-/Step-Zustand (`pre`/`post`/`foreign`/
  `missing`), Register-/Ownership-Zustand, `recovery_required`; keine Rohinhalte.
- `--recover --lease-id`: explizit, lease-gebunden, forward-only. Voraussetzungen:
  genau ein Journal, Integritätsdigest gültig, Stage-Hashes unverändert,
  Workspace-Fingerprint passend, jedes Ziel in Vor- oder Nachzustand.
  Danach werden offene Steps publiziert, der Journalzustand finalisiert und
  Journal/Stage entfernt.
- Fremde Bytes, fehlende Ziele, korrupte/mehrere Journale oder falsche Workspace-
  Bindung → Exit 3 ohne Mutation. Unbekannte Journal-Verzeichnis-Einträge
  (Dateien, Stage-Verzeichnisse ohne Journal, Junctions/Reparse-Points) sind
  fremder Zustand: Exit 3, bytegenau erhalten, keine Rekursion/Löschung. Kein
  Rollback/Löschen fremder Bestände und kein Rückbau bereits publizierter Bytes;
  Recovery verifiziert/finalisiert nur. Nur journalgebundene, hash-/größen- und
  pfadgeprüfte eigene Stage-Dateien (einfache Ebene) werden nach Erfolg entfernt.
- Lease-Ownership wird vor jedem mkdir/stage/write/rename/delete erneut geprüft;
  Verlust stoppt vor der nächsten Mutation. stdout ist UTF-8-bytesicher
  (cp1252/CJK/Emoji) ohne Traceback.
- Grenzen: keine Multi-File-ACID-/Power-Loss-Garantie, keine Race-Freiheit gegen
  bösartige gleichzeitige Dateisystemakteure, keine globale Snapshot-Isolation
  für nicht journalbewusste Leser. Manuelle Meeting-IDs werden vom Aufrufer als
  Datum+Slug gebildet; der Writer erzwingt Identität/Kollision/Quelle ohne
  automatisches Suffix.

---

## 7. Schnittstellen

| Einstieg | Vertrag |
| :--- | :--- |
| `ingest_meeting.py --capabilities --json` | read-only, ohne Workspace/Lease; `data.record_schema`, `data.writer_version`, Limits/Actions |
| `ingest_meeting.py --record -\|PATH --workspace … --lease-id …` | genau ein Sechs-Feld-Envelope; Exit 0/2/3; `data.entry/meeting_id/paths/changed` |
| `ingest_meeting.py --local --summary … [--transcript … [--raw …]]` | zweiter Eingang, gleicher Record/Writer; Default Plan, Apply mit Plan-Hash; Quellen erst nach Register verschoben |
| `ingest_meeting.py --publish-summary --meeting-id … --summary … --workspace … [--reviewed] [--dry-run\|--apply] --json` | Issue #190 CLI über `publish_registered_summary`; Plan/Dry-run Default ohne Lease/Mutation, `--apply` mit eigener Lease; sechs-Feld-Envelope/Exit 0/2/3; `--summary` komplette Datei inkl. Frontmatter (UTF-8, regulär, ≤ 4 MiB, Steuergrenzen), ungültige Eingabe vor Mutation abgewiesen; `--reviewed` → `curated` + `content-changed`-Entfernung auch bei identischen Bytes (Register-Transition ohne Summary-Rewrite); modus-irrelevante Optionen (`--title`, `--transcript`, `--raw`, `--date`, …) Exit 2 |
| `ingest_meeting.py --retitle --meeting-id … --title … --workspace … [--dry-run\|--apply] --json` | Issue #190 CLI über `retitle_registered_meeting`; Plan/Dry-run Default, `--apply` mit eigener Lease; gleiche Envelopes/Exit 0/2/3; Plan-Action `retitle_meeting`; Review-/Content-Status unverändert; `--reviewed`, `--summary` und gemeinsame modus-irrelevante Optionen Exit 2 |
| `ingest_meeting.py --inspect/--recover` | read-only bzw. explizite Recovery |
| `ingest_meeting.ingest_record(...)` | Python-API, gibt Envelope-kompatibles Dict zurück |
| `ingest_meeting.publish_registered_transcript(...)` | einzige Builder-Publikationsgrenze |
| `ingest_meeting.publish_registered_summary(content, *, workspace_root, lease_id, meeting_id, conversation_id=None, trusted_workspace_lock_root=None, dry_run=False, reviewed=False)` | einzige Summary-Ersatzgrenze (#52 P1, `reviewed` #190); gleiche Signatur/Envelopes wie der Transkriptpfad; Zustände `DryRun`/`Unchanged`/`Applied`/`Rejected`/`RecoveryRequired`; Plan-Action `publish_summary`; in `--capabilities` unter `data.actions` als `publish_registered_summary` ausgewiesen (bestehende Namen unverändert); `reviewed=True` setzt `curated`/`review_recommended: false` und entfernt `content-changed` |
| `ingest_meeting.retitle_registered_meeting(title, *, workspace_root, lease_id, meeting_id, conversation_id=None, trusted_workspace_lock_root=None, dry_run=False)` | einzige Titelkorrektur-Grenze (#52 P5); gleiche Envelopes/Zustände wie die Publish-Seams; Plan-Action `retitle_meeting` (`title.from/to`, `files[].frontmatter_title`); in `--capabilities` unter `data.actions` als `retitle_registered_meeting` ausgewiesen (bestehende Namen unverändert) |
| `build_clean_transcript.py` | fachliche Ableitung; **Bereinigung = Builder-Lauf** (`--raw --corrections --out`), `--check` danach **nur** byte-identische Reproduzierbarkeit (Exit 1 = Drift, kein Ersatz für den Lauf; #52 P8); Publikation delegiert; Kopf-`date` ist `null`, Epoch-Ganzzahl oder quotierter ISO-Kalendertag (`--date YYYY-MM-DD`, ohne erfundene Uhrzeit, `dateString` defaultet auf den Tag; ungültiger Wert → Exit 2 ohne Write, auch `--init-template`; #52 P2). Issue #190: `--check` ohne `--meeting-id` liest `meeting_id:` aus dem führenden `--out`-Frontmatter (JSON-String, containment-geprüft und regulär/≤ 4 MiB) oder Exit 2, nie Dateinamen-Stamm; reines `--check` ohne `--workspace` leitet die Wurzel aus dem kanonischen Zonensegment des `--raw`-Pfads ab (sonst Exit 2), Build/`--init-template` brauchen `--workspace`; mit `--workspace` + `--meeting-id` greift die Register-Auflösung nur bei mindestens einer fehlenden Pfadoption (`--raw`/`--corrections`/`--out`; alle drei explizit = Legacy-Explizitmodus mit leeren ausgelassenen Metadaten) und löst `--raw`/`--out`/`--title`/`--date`/`--date-string`/`--corrections` aus `meetings.json` auf, Alias-Treffer verwenden die stabile `meeting_id`, explizite Optionen gewinnen, Fehlfälle Exit 2 |
| `meeting_preflight.py --workspace … --meeting-id … --detail-json … [--date …] [--open-tasks …] --json` | Issue #190 read-only Collect (kein Lease/Mutation/Netzwerk, Stdlib-only); ein Sechs-Feld-Envelope `action: meeting_preflight`, `data.schema: meeting-preflight/1`, Exit 0/2; `data`: `registry` (`registered`/`new` + Eintrag), `working_package` (`utterances` `[<idx> \| <mm:ss> \| <speaker>] <text>`, `summary_md2`, `speaker_labels`, `speaker_suggestion`), `entity_candidates` (`[{term, sources}]` begrenzt/dedupliziert), `evid_context` (`date`, `month`, `entries`/`month_entries` als Objekte `{evid_id, journal, date, title, meeting_id}`, `next_evid_id` oder `null`), `open_tasks` (normalisiert); `--date` nötig, wenn kein registriertes `meeting_date`; Grenzen 4 MiB Detail/Tasks, 1 MiB/2000 Entity-Dateien, 200 Begriffe, 5000 Journals/4 MiB; korruptes/Legacy-Register fail-closed |
| `finalize_meeting.py --workspace … --meeting-id … [--corrections …] [--summary … [--reviewed]] [--evid-input …] [--evid-id …] [--journal …] [--dry-run\|--apply] --json` | Issue #190 deterministisches Apply/Verify, `action: meeting_finalize`, `data.schema: meeting-finalize/1`, `data.mode` `dry-run`/`apply`, Exit 0/2/3; Plan Default ohne Lease/Mutation, `--apply` mit eigener Lease + ruhigem Journal; `data`: `corrections` (`schema/path/pairs/regex_pairs/rules/unklar`), `transcript` (`corrections_count`/`unklar_count` real, `drift`/`would_change` bzw. `changed`), `summary` (oder `skipped`), `evid` (oder `skipped`); EVID-Block nach SKILL §4 mit kanonischem `summary_path` (existierende Datei), `dateString`/`meeting_date`, Teilnehmern (Input > Register > `unbekannt`), Tags `[meeting, topic-or-project, extras...]`, Transkript-Zählern; `--evid-input` JSON `{decisions (Pflicht nicht leer), participants?, tags?, stichwort?}`; Journal `memory/evidence/{topics/<topic>\|projects/<project>}/YYYY-MM.md` (Topic vor Projekt) mit exaktem Monats-Dateinamen und ohne registrierte Artefakt-/Ownership-Pfade, ungemappt braucht `--journal` in `memory/evidence/`; Default-ID idempotent über `Quelle`-`meeting_id` (identisch = No-op, abweichend = Rejection), explizite ID über alle Tagesjournale geprüft, nächste freie Sequenz über alle Tages-IDs; `--reviewed` nur mit `--summary`, `--evid-id`/`--journal` nur mit `--evid-input`; atomarer Append, unveränderter Journal-Snapshot nötig; keine Cross-Step-Transaktionsbehauptung |
| `verify_meeting_fixtures.py` | read-only Fixture-Digest + Record-Konformität |

Envelope: `action/success/state/message/data/error`; stderr nur begrenzte
Diagnostik; stdout genau eine Zeile.

---

## 8. Tests und belegte Grenzen

- **Bestand und Zählung:** 6 Testmodule mit 244 Testmethoden gesamt — 187
  bestehende Methoden (`test_ingest_meeting.py`, `test_build_clean_transcript.py`)
  plus 57 neue Issue-#190-Methoden in den vier Modulen unten; hinzu kommen
  Crash-Treiber und Fixture-Paket. Keine Live-APIs, keine echten Transkripte,
  keine Consumer-Workspaces; die Suite belegt implementierte Grenzen, nicht
  Dateisystem-Races oder Power-Loss-Verhalten.
- `tests/test_ingest_meeting.py`: Capabilities/CLI/Envelopes, UTF-8 unter cp1252
  inkl. erfolgreichem Apply, Fixture-Konformität, gebundenes JSON,
  Register/Legacy/Aliase (stabile ID/Pfade), Routing/Trusted Choices, Pfad-/
  Link-/Alias-Gates, Human-File- und Raw-Schutz, Journal-Korruption,
  fremde/Orphan-Journal-Einträge inkl. echter NTFS-Junction, Crash nach jedem
  Publikationsschritt mit echter Recovery, Lease-Verlust vor Staging,
  Local-Datei-Eingang mit Move/Crash, Builder→Writer→Datei; Issue-#49-Grenzen
  (`LocalArtifactLimitTests`: Realcase 583 368 Zeichen, CJK-Bytefall, Grenze
  4 MiB / +1 Byte, Steuerzeichen mit Codepoint, CRLF/BOM, Record-Limits
  unverändert, Capabilities, Crash/Recovery mit großem Raw).
  Issue-#52-P1-Grenzen (`RegisteredSummaryPublishTests`): Summary-Ersatz mit
  Transkript-/Raw-Byte- und Ownership-Identität, Idempotenz/Dry-Run, Capability,
  nicht-writer-eigene/mehrdeutige/aliasierte Summaries, fehlendes registriertes
  Summary, Lease-/Journal-/Eingabefehler, unterbrochene Publikation mit
  Recovery, Alias-Bindung an die stabile ID; Transkriptpfad unverändert.
  Issue-#52-P5-Grenzen (`RetitleRegisteredMeetingTests`): Titel in Register +
  Summary/Transkript-Frontmatter, stabile Pfade/Slugs, nur die `title:`-Zeile
  geändert (Builder-Felder und Body erhalten, CRLF), Raw- und Ownership-Identität
  der unberührten Artefakte, Hash-Fortschreibung, Idempotenz/Reparatur/Dry-Run,
  Capability, nicht-writer-eigene/mehrdeutige/aliasierte/fehlende Artefakte,
  mehrdeutiges Frontmatter, Lease-/Journal-/Eingabefehler, unterbrochene
  Publikation mit Recovery, Alias-Bindung an die stabile ID, Folgepublikation.
  Issue-#52-P2/P3-Grenzen (`BuilderDelegationTests`, echter Guard): ISO-Kalendertag
  als quotiertes Kopf-`date` mit byte-identischem Rebuild/`--check`, ungültiger Tag
  ohne Änderung an Register/Ownership/Ausgabe, falscher Lock-Root (Flag und Env)
  mit erwarteten Guard-Pfaden ohne Ausführung verschachtelten Codes, Writer-CLI/-API,
  Lease-Fehler unverändert.
- `tests/test_build_clean_transcript.py`: Korrektur-Engine und
  Delegations-/Fehler-/Exit-Vertrag des Builders; `--date`-Formen (ISO-Tag, Epoch,
  `--date-string`, fehlend), ungültige Tage inkl. `--init-template`, Lock-Root-
  Diagnose gegenüber Lease-Fehler. Issue-#52-P7-Grenzen: `memory/operations/` ist
  Beleg-Leseort für `pairs`/`regex_pairs`/`rules` (mit/ohne `#Anker`, direkte
  `_validate_refs`-Fälle), während fehlende Dateien, Traversal, absolute Pfade,
  Symlink-/Junction-Ausbrüche und fremde Zonen in jedem Feld abgewiesen werden;
  der echte CLI-`--check`-Pfad akzeptiert einen operations-ref ohne Delegation,
  der Verzeichnis-Ausbruch läuft über einen echten NTFS-Junction, und der
  Datei-Symlink-Test skippt sichtbar ohne Symlink-Privileg; `_workspace_path`
  bleibt auf die vier Schreibzonen beschränkt. Issue-#52-P8: die Dokumentation
  trennt Builder-Lauf, `--check` (nur Reproduzierbarkeit) und Summary-Review.
- `tests/test_issue190_ingest_cli.py` (19 Testmethoden): Issue-#190-CLI-Subcommands
  `--publish-summary`/`--retitle` (Plan/Dry-run Default ohne Lease/Mutation, Apply
  mit eigener Lease und nur Summary-/Titel-Änderung, Sechs-Feld-Envelope/Exit
  0/2/3, ungültige oder fehlende Summary/Titel vor Mutation abgewiesen,
  Modus-Konflikte, modus-irrelevante Flags wie `--retitle --reviewed`,
  `--retitle --summary`, `--publish-summary --title`/`--transcript`/`--raw`
  abgewiesen, offenes Journal → `recovery_required`), `--reviewed` →
  `content_status: curated`, `review_recommended: false`,
  `content-changed`-Entfernung, identische Bytes → Register-only-Transition ohne
  Summary-/Ownership-Rewrite, `content-changed`-Token-Deduplizierung,
  `curated`-Erhalt bei unverändertem Reingest/Retitle und Rückfall bei
  geändertem Ingest, Capability-Actions unverändert/read-only.
- `tests/test_issue190_builder_check.py` (12 Testmethoden): `--check` ohne
  `--meeting-id` liest `meeting_id:` aus dem Frontmatter (nie Dateinamen-Stamm),
  fail-closed Exit 2 mit `--meeting-id`-Hinweis bei fehlendem/ungültigem
  Frontmatter oder Build ohne ID; der `--out`-Frontmatter-Read ist
  containment-geprüft und lehnt übergroße/nicht-reguläre Ziele vor jedem
  Voll-Lesen ab; reines `--check` ohne `--workspace` leitet die
  Wurzel aus dem kanonischen Zonensegment des `--raw`-Pfads ab (nicht-kanonisch →
  Exit 2), Build/`--init-template` verlangen weiterhin `--workspace`;
  Register-Auflösung nur bei fehlender Pfadoption (alle drei Pfade explizit =
  Legacy-Explizitmodus mit leeren ausgelassenen Metadaten; kanonische Metadaten
  bei Auflösung, Standard `<stem>.corrections.json`, explizite Overrides
  gewinnen, Drift Exit 1), Alias-Treffer via `source.external_id` nutzen die
  stabile `meeting_id` für Header/Delegation/`--check`, sowie fail-closed Exit 2
  für unbekannte/mehrdeutige IDs, kaputte/Legacy-Register, fehlende registrierte
  Pfade/Dateien und fehlende Korrekturdatei.
- `tests/test_issue190_preflight.py` (7 Testmethoden): `meeting_preflight.py`
  read-only/deterministisch ohne Dateiänderung, Sechs-Feld-Envelope,
  `meeting-preflight/1`, registrierte/neue/aliasisierte Registry, Arbeitspaket
  (Utterance-Rendering, `summary_md2`, Speaker-Labels/-Vorschlag),
  deduplizierte/begrenzte Entity-Kandidaten (max. 200 Begriffe),
  `evid_context` als strukturierte Tages-/Monatsobjekte (auch andere Tage/
  Journale, `title`/`meeting_id` aus dem Block, `next_evid_id`), `next_evid_id`
  `null` bei ausgeschöpfter 01..99-Sequenz, normalisierte offene Tasks,
  korruptes/Legacy-Register und alle Eingabefehler → Exit 2 ohne Writes.
- `tests/test_issue190_finalize.py` (19 Testmethoden): `finalize_meeting.py`
  Plan-Default ohne Lease/Mutation mit allen optionalen Stufen, Apply-Lease-Gate
  (fehlend/fremd → Exit 2 ohne Mutation), Builder-+Check-Kette mit echten
  `corrections_count`/`unklar_count` und byte-identischer Verifikation,
  verketteter Apply (Summary `curated`, EVID-Block inkl. Datum/Teilnehmern/
  kanonischem `summary_path`/Zählern/Tags), Default-EVID-Sequenz (vermeidet IDs
  in allen Tagesjournalen), Default-Rerun idempotent (gleiche ID/Journal,
  `changed: false`, geänderte Eingabe → Rejection), explizite ID-Kollision
  über Journale und identischer Cross-Journal-No-op, Teilnehmer-Fallback
  Register/`unbekannt`, Journal-Dateiname exakt Meeting-Monat und Abweisung
  registrierter Artefakt-/Ownership-Pfade, modus-irrelevante Flags
  (`--reviewed` ohne `--summary`, `--evid-id`/`--journal` ohne `--evid-input`)
  Exit 2, ungültige `--evid-id`, Projekt-Journal/Topic-Vorrang,
  ungemapptes Meeting mit Pflicht-`--journal` in `memory/evidence/`, ungültige
  Korrekturen/Refs/Schema/fehlendes Raw, ungültige `--evid-input`-Fälle/fehlende
  registrierte Summary, offenes Journal → Exit 3 (`RecoveryRequired`).
- `tests/fixtures/meeting-record-v1.json`: gemeinsames SSOT-Paket mit
  Digest-Manifest; `scripts/verify_meeting_fixtures.py` prüft es read-only.
- Crash-Tests starten einen echten Kindprozess (`tests/_crash_ingest.py`) und
  belegen Journal, Blockade, Inspect und explizite Resume-Semantik.
- Keine Live-APIs, keine echten Transkripte, keine Consumer-Workspaces. Die
  Testsuite belegt die implementierten Grenzen, nicht adressierbare
  Dateisystem-Races oder Power-Loss-Verhalten.

# meeting-desk scripts

Deterministische Helfer für den Meeting-Workflow (`../SKILL.md`), Python-first,
Stdlib-only, ohne fachliche Cross-Skill-Importe. Der kanonische `workspace-lock`-Guard
wird beim Schreiben in-place geladen. Alle Skripte arbeiten auf Dateien des
konsumierenden Workspace und schreiben nur dorthin; das Bundle selbst wird nie
mutiert.

## ingest_meeting.py — kanonischer Writer

Einzige Grenze für Meeting-Ingest-Dateimutationen: Record validieren,
vertrauenswürdiges Routing auflösen, Summary/Transkript/Raw und das
Objektregister schreiben. Adapter schreiben keine Meeting-Dateien und kein
Register selbst.

### Transport und Envelope

```bash
# Records kommen als genau ein UTF-8-JSON über stdin (oder als Datei)
python skills/meeting-desk/scripts/ingest_meeting.py \
  --record - --workspace <workspace> --lease-id <owned-lease> \
  --workspace-lock-root <trusted-workspace-lock-installation> \
  --topic <catalog-slug> [--event <catalog-slug>] --json

python skills/meeting-desk/scripts/ingest_meeting.py --record record.json --workspace ...
python skills/meeting-desk/scripts/ingest_meeting.py --local \
  --summary memory/evidence/inbox/<name>.summary.md [--transcript <p> [--raw <p>]] \
  [--date YYYY-MM-DD] [--start-utc RFC3339] [--duration MINUTES] \
  [--participants NAME[,NAME]] [--title TEXT] [--meeting-id ID] \
  [--rewrite-frontmatter] --workspace <workspace> --json
python skills/meeting-desk/scripts/ingest_meeting.py --capabilities --json
python skills/meeting-desk/scripts/ingest_meeting.py --inspect --workspace <workspace> --json
python skills/meeting-desk/scripts/ingest_meeting.py --recover --workspace <workspace> \
  --lease-id <owned-lease> --workspace-lock-root <trusted-root> --json

# Issue #190: CLI-Subcommands für Summary-Ersatz und Titelkorrektur
python skills/meeting-desk/scripts/ingest_meeting.py --publish-summary \
  --meeting-id <registered-id> --summary <complete-summary.md> \
  --workspace <workspace> [--reviewed] [--dry-run | --apply] [--lease-id <owned-lease>] --json
python skills/meeting-desk/scripts/ingest_meeting.py --retitle \
  --meeting-id <registered-id> --title "<new title>" \
  --workspace <workspace> [--dry-run | --apply] [--lease-id <owned-lease>] --json
```

* Die beiden Subcommands (`--publish-summary`, `--retitle`) sind dünne CLI-Hüllen
  über den bestehenden Seams `publish_registered_summary` bzw.
  `retitle_registered_meeting` (kein zweiter Writer). Beide verlangen `--workspace`
  und `--meeting-id`; `--publish-summary` zusätzlich `--summary`, `--retitle`
  zusätzlich `--title`. Weitere Optionen: `--workspace-lock-root`,
  `--lease-id`, `--conversation-id`, `--dry-run`, `--apply`, `--json` (sowie
  `--reviewed` nur bei `--publish-summary`). **Plan/Dry-run ist der Default**
  (auch ohne explizites `--dry-run`), braucht keine Lease und schreibt nichts;
  `--apply` führt die Mutation aus und verlangt eine eigene aktive
  Workspace-Lock-Lease. `--dry-run` + `--apply` sowie die Subcommands untereinander
  und mit `--record`/`--local`/`--inspect`/`--recover`/`--capabilities` sind
  unzulässig (Exit 2). Modus-irrelevante Optionen werden ebenfalls vor jeder
  Planung/Mutation mit Exit 2 abgewiesen: `--publish-summary` lehnt `--title`,
  `--transcript`, `--raw`, `--date`, `--start-utc`, `--duration`,
  `--participants`, `--rewrite-frontmatter`, `--topic`, `--project`, `--event`
  und `--apply-plan` ab; `--retitle` lehnt `--reviewed`, `--summary` und dieselbe
  Liste ab. `--apply` ohne Subcommand und `--reviewed` ohne `--publish-summary`
  werden abgewiesen.
* `--summary` ist die komplette Summary-Datei inkl. Frontmatter (UTF-8, reguläre
  Datei, ≤ 4 MiB, gleiche Steuergrenzen wie die API); fehlende, nicht-reguläre,
  unlesbare, nicht-UTF-8-, leere, zu große oder steuerzeichenhaltige Eingaben
  werden **vor** jeder Planung/Mutation mit Exit 2 abgewiesen.
* Die Subcommands liefern denselben Sechs-Feld-Envelope wie die API-Seams
  (`action/success/state/message/data/error`; Zustände `DryRun`/`Unchanged`/
  `Applied`/`Rejected`/`RecoveryRequired`, Exit 0/2/3). `data.plan.action` ist
  `publish_summary` bzw. `retitle_meeting`, `data.changed` meldet die geplante/
  ausgeführte Änderung; bei `--retitle` enthält `data.plan.title` `from`/`to` und
  `data.plan.paths` die registrierten Summary-/Transkript-Pfade. Ein offenes oder
  unterbrochenes Journal ergibt `recovery_required` (Exit 3) ohne Mutation.
* `--capabilities` ist read-only, braucht weder Workspace noch Lease und liefert
  `data.record_schema: "meeting-record/1"`, `data.writer_version:
  "meeting-desk/1"` plus Limits/Actions im Sechs-Feld-Envelope. `data.actions`
  nennt unverändert `ingest_record`, `ingest_local`, `publish_registered_transcript`,
  `publish_registered_summary` (Issue #52 P1, CLI seit Issue #190),
  `retitle_registered_meeting` (Issue #52 P5, CLI seit Issue #190), `inspect`,
  `recover`. Die neuen CLI-Subcommands ergänzen keine neuen Action-Namen.
* stdout enthält genau einen Envelope `action/success/state/message/data/error`;
  stderr bleibt begrenzte Diagnostik. Der Envelope wird als UTF-8-Bytes
  geschrieben (cp1252/CJK/Emoji-sicher, auch nach erfolgreichem Apply); ein
  Text-Stream in Bibliothekstests bleibt nutzbar, Tracebacks gibt es nicht.
  Exit `0` Erfolg, `2` Rejection, `3`
  `recovery_required`. Erfolg ist nur Exit 0 **plus** gültiger Erfolgs-Envelope.
* `data` bei Erfolg enthält u. a. `entry`, `meeting_id`, `paths`, `changed`,
  `plan_sha256` und `journal_id` (Kompatibilitäts-Shims dürfen diese Felder
  lesen).
* Kein Payload in Kommandoargumenten außer dem Record-Pfad; Interpreter-,
  Writer- und Guard-Pfade sind vertrauenswürdige Aufrufkonfiguration, nie
  Record-Felder.
* `--topic`, `--project`, `--event` sind **trusted Operator-Choices** und werden
  gegen `memory/references/topics/topics.json` bzw. `projects.json` validiert.
  Topic gewinnt bei Doppelzuordnung; ein Event muss zum gewählten Owner gehören.
  Record-Hints entscheiden nie. Ohne Auswahl bleibt eine bestehende menschliche
  Zuordnung erhalten; ein neues Meeting wird `unmapped` unter
  `memory/evidence/meetings/unrouted/` abgelegt.
* `--dry-run` schreibt nichts und braucht keine Lease. Der Plan enthält Pfade,
  Datei-Hashes, Registerzustand, `changed`, `delete_after_register` (alte Pfade
  eines Reroutings) und `plan_sha256`.
* **Manuell/lokal** (`source.system: "manual"`): Plan/Dry-run ist der Default.
  Apply verlangt `--apply-plan <sha256>` aus genau diesem Plan; ein abweichender
  Hash oder zwischenzeitlich veränderter Workspace stoppt ohne Mutation.
  Summary-/Transkript-Bodies bleiben bytegenau; Zeiten/Dauern bleiben unbekannt,
  wenn sie fehlen. `--upgrade` gibt es nicht (unbekannte Option = Fehler).

### Lokaler/manueller Datei-Eingang (`--local`)

Zweiter CLI-Eingang, derselbe Record und Writer. `--summary` und/oder
`--transcript` (workspace-relative oder absolute Pfade in kanonischen Zonen);
`--raw` ist optional, sonst dienen die unveränderten Transkript-Bytes als Raw.
`--date`, `--start-utc`, `--duration`, `--participants` (wiederholbar oder
kommagetrennt), `--title`, `--meeting-id`, `--topic`/`--project`/`--event`,
`--rewrite-frontmatter` sind verfügbar.

* Plan/Dry-run ist Default; Apply verlangt `--apply-plan <sha256>` **und** eine
  eigene Lease. Die Meeting-ID ist `manual-<datum|undated>-<slug>`; Kollision
  oder andere Quelle unter derselben ID stoppt ohne Suffix, eine explizite
  `--meeting-id` löst den Konflikt.
* Quellbytes bleiben exakt; ohne `--rewrite-frontmatter` bleibt vorhandene
  Quell-Frontmatter Teil des Bodys, mit Flag wird ein führender Frontmatter-Block
  vor dem Speichern entfernt. Raw wird nie umgeschrieben und darf mit Summary
  ohne Clean-Transcript importiert werden (kein-Utterance-Fall).
* **Größe:** jede Quelle (`--summary`, `--transcript`, `--raw`) ist auf
  `MAX_LOCAL_ARTIFACT_BYTES` = 4 MiB (4 194 304 UTF-8-Bytes der Datei, vor dem
  Dekodieren geprüft) begrenzt; genau 4 MiB passieren, +1 Byte wird ohne
  Mutation mit `local artifact '<art>' (<relativer Pfad>) exceeds 4194304 bytes
  (4 MiB)` abgewiesen. Das ist eine Byte-Grenze, keine Zeichenzahl. Der
  `--record`-Transport bleibt unverändert bei 512 KiB Zeichen pro Artefakt und
  1 MiB pro Record (`--capabilities`: `limits.local_artifact_bytes`,
  `artifact_chars`, `record_bytes`).
* **Steuerzeichen:** nur UTF-8; `\t`, `\n`, `\r` sind erlaubt, NUL und alle
  anderen C0-Zeichen sowie U+007F werden mit Artefaktart, Pfad und Codepoint
  (z. B. `U+000B`) abgewiesen. Keine stille Normalisierung; CRLF und BOM werden
  unverändert publiziert.
* **Adapter-Konvention:** große Raws (> 512 KiB Zeichen) werden in `data/inbox/`
  gestaged und über `--local` eingeliefert; `--record` bleibt für portable Records
  mit 512 KiB Zeichen / 1 MiB.
* **Eskalationsregel (> 4 MiB):** nicht in Schein-Meetings splitten, keinen Stub
  registrieren, nicht manuell in die Evidence-Zone schreiben. Quelle behalten,
  Größe und SHA-256 melden, den Owner entscheiden lassen und auf Issue #49
  verweisen.
* Quellen müssen reguläre, linkfreie Dateien in kanonischen Zonen sein; kindliche
  Symlinks/Junctions/Hardlinks sowie Writer-State- und Katalogpfade
  (`meetings.json`, `ownership.json`, Journal-Namespace, topics/projects/
  mail-desk-Kataloge) werden vor Planung/Staging abgewiesen. `data/inbox`
  bleibt ein normaler Eingang.
* Quellen werden verschoben, nicht gespiegelt: Löschsteps sind journal- und
  hashgebunden und laufen erst nach der Register-Publikation; Crash/Recovery
  setzt sie fort. Kein `--upgrade` (unbekannte Option = Fehler).

### Record- und Registervertrag

Details: [`../references/data-model.md`](../references/data-model.md). Kurz:

* Record-v1 hat exakt die dokumentierten Root-/Blockfelder; Erweiterungen nur
  inert in `source_metadata`. Unbekannte Versionen, doppelte Keys,
  nichtendliche/überlaufende Zahlen, Surrogate, falsche Typen und ungültiges
  UTF-8 werden abgewiesen. `meeting_id` und `source.external_id` sind opake,
  exakt erhaltene Unicode-Identitäten (≤512 Zeichen, keine Steuerzeichen/
  Surrogate, keine Normalisierung); `/`, `\`, `+`, `=`, Leerzeichen und `..`
  sind darin gültig und werden nie als Pfad interpretiert (Dateinamen nutzen
  einen Hash). Dateisystemregeln gelten nur an der echten Pfadgrenze.
* Register-Root ist ein Objekt mit `meetings`-Liste. Root-Extras und nicht
  betroffene Einträge bleiben erhalten; unbekannte/legacy Eintragsfelder
  ebenfalls. Nackte Legacy-Arrays, ungültiges JSON, doppelte Keys, ungültige
  Typen und mehrdeutige Identitäten stoppen **vor** Writes; kein
  `catch -> []`, keine Neuanlage, keine stille Migration. Bestehende IDs werden
  nicht umgeschlüsselt.
* `artifacts`-Felder mit `null` bedeuten **nicht geliefert**, nie Löschen.
  Bei Updates bleiben alle nicht gelieferten registrierten Pfade und Bytes
  erhalten (inkl. unveränderlichem Raw und menschlich abgeleiteter Clean-Fassung);
  es gibt kein Deletionsfeld und keine Record-Disposal. Ein explizites Rerouting
  mit unvollständigem Snapshot wird vor jeder Mutation abgewiesen; ein
  vollständiger Snapshot darf alle gelieferten Artefakte verschieben und den
  alten Ort erst nach neuer Location/Register-Publikation bereinigen.
* Ein unveränderter Reingest ist ein No-op und erhält akzeptierte Inhalte und
  menschliche Reviewentscheidungen. Neuer/geänderter generierter Inhalt wird
  `provisional` und reviewpflichtig; Raw wird nie ersetzt. Fehlende Artefakte
  sind keine Inhaltsänderung.

### Pfade, Lock und Sicherheit

* Workspace-Lock: kanonischer Shared-Guard in place mit `allow_legacy=False`.
  Auflösung des vertrauenswürdigen Root in dieser Reihenfolge:
  `--workspace-lock-root`, Operator-Environment
  `WORKSPACE_LOCK_ROOT`, kompatibler Alias `MEETING_DESK_WORKSPACE_LOCK_ROOT`, Geschwister-Skill `../workspace-lock`
  relativ zum Bundle. Kein CWD-/Payload-gesteuerter Import, keine Guard-Kopie,
  kein Ersatz-Lock. Die eigene Lease wird vor jedem mkdir/stage/write/rename/
  delete erneut geprüft; Verlust stoppt vor der nächsten Mutation.
* **Falscher Lock-Root (#52 P3):** Der Root ist immer das Skill-Verzeichnis selbst
  (Beispiel `.agents/skills/workspace-lock`), nicht dessen Elternverzeichnis
  `.agents/skills`. Es gibt weder Suche noch Ersatzauflösung. Fehlt unter dem
  gewählten Root eine der beiden Dateien `<root>/scripts/workspace_lock_guard.py`
  und `<root>/scripts/invoke_workspace_lock.py`, nennt die Ablehnung (Writer-CLI/-API
  und Builder, auch `--init-template`) den gewählten Root, beide erwarteten Pfade und
  dieses Beispiel; es wird nichts geladen oder geschrieben. Das ist ein
  Installationsfehler und wird nicht als Lease-Fehler gemeldet. Fehlende, fremde
  oder abgelaufene Lease bleibt unverändert fail-closed („an owned active
  workspace-lock lease is required“).
* Ziele liegen ausschließlich in den kanonischen Datenzonen:
  Meeting-Artefakte unter `memory/evidence/`, Journal/Staging/Ownership unter
  `data/meeting-desk/`. Traversal, Symlinks/Junctions/Reparse-Points,
  Hardlink-Aliase, Windows-Reserved-Namen, ADS/`:` und Trailing-Dot/Space
  scheitern fail-closed.
* Neue Dateien werden no-clobber erstellt; erlaubte Updates nur gegen den im
  Ownership-Record gebundenen Vorzustand. Nicht nachweislich Writer-eigene
  Dateien werden nicht überschrieben. Raw bleibt unveränderlich.

### Journal und Recovery

* Vor der ersten Mutation wird ein versioniertes Journal unter
  `data/meeting-desk/journal/` mit Integritätsdigest, Vor-/Nachzustand-Hashes,
  gestagten Bytes und Ownership-/Register-Prestate geschrieben. Das Register ist
  der letzte Erstell-/Update-Schritt; erst danach werden alte Pfade eines
  Reroutings gelöscht.
* Ein offenes Journal sperrt jede mutierende Operation (auch den Builder) und
  liefert Exit 3. Keine automatische Recovery durch normalen Ingest. Unbekannte
  Dateien oder Stage-Verzeichnisse im Journal-Verzeichnis sind fremder,
  unverifizierbarer Zustand: sie blockieren ebenfalls mit Exit 3 und bleiben
  bytegenau erhalten; es wird kein fremder Teilbaum durchsucht oder gelöscht.
  Nur journalgebundene, hash-/größen-/pfadgeprüfte eigene Stage-Dateien werden
  nach Erfolg entfernt (einfache Verzeichnisebene, keine Rekursion). Vor dem
  Entfernen der Stage-Bytes wird die Journaldatei erneut auf reguläre,
  verlinkungsfreie Identität und unveränderten Integritätsdigest geprüft.
* `--inspect` ist read-only und meldet Journal-/Step-Zustand, Register- und
  Ownership-Zustand ohne Rohinhalte.
* `--recover` ist explizit, lease-gebunden, forward-only und verlangt
  unveränderte Journal-/Stage-Hashes sowie pro Ziel zulässigen Vor-**oder**
  Nachzustand. Fremde Bytes, fehlende Ziele, korrupte Journale oder mehrere
  offene Journale stoppen ohne Mutation; Raw-Evidenz wird nie verändert. Das ist
  keine Bestandsmigration.
* Es gibt **keine** Multi-File-ACID- oder Power-Loss-Garantie und keine
  Race-Freiheit gegen einen bösartigen gleichzeitigen Dateisystemakteur.
  Nicht journalbewusste Leser sehen keine garantierte globale
  Snapshot-Isolation.

### Summary-Ersatz (`publish_registered_summary`, Issue #52 P1)

Verfügbar als Python-API **und** als CLI-Subcommand `ingest_meeting.py
--publish-summary` (siehe oben), in `--capabilities` unter `data.actions`
ausgewiesen:

```python
ingest_meeting.publish_registered_summary(
    content, workspace_root=..., lease_id=..., meeting_id=<registered-id>,
    conversation_id=None, trusted_workspace_lock_root=None, dry_run=False,
    reviewed=False)
```

```bash
python skills/meeting-desk/scripts/ingest_meeting.py --publish-summary \
  --meeting-id <registered-id> --summary <complete-summary.md> \
  --workspace <workspace> --reviewed --apply --lease-id <owned-lease> \
  --workspace-lock-root <trusted-workspace-lock-installation> --json
```

* Ersetzt **nur** den registrierten `summary_path` des eindeutig identifizierten
  Meetings. Transkript, Raw und deren Ownership-Einträge bleiben byte- bzw.
  eintragsgleich; im Register ändern sich nur `content_status`,
  `review_recommended`, `review_reason` und `last_synced_at`. Ohne `--reviewed`
  setzt geänderter Inhalt `provisional`/`review_recommended: true` und das Token
  `content-changed`.
* **Review-Abschluss (`--reviewed` / `reviewed=True`, opt-in):** Ein erfolgreicher
  Apply setzt `content_status: "curated"`, `review_recommended: false` und entfernt
  das `content-changed`-Token aus `review_reason` (semicolon-getrennte Tokens,
  übrige Reihenfolge bleibt erhalten). Bei byte-identischer Summary wird nur diese
  Register-Transition deterministisch angewandt (`Applied`; ist der Eintrag
  bereits vollständig `curated`/`review_recommended: false` ohne
  `content-changed`, bleibt es `Unchanged` ohne Write), ohne die Summary oder
  ihren Ownership-Eintrag neu zu schreiben. Ein unveränderter Reingest erhält
  `curated`; neuer/geänderter generierter Inhalt fällt auf `provisional` zurück.
* **Token-Deduplizierung:** `review_reason` wird als geordnete Token-Liste
  (Semikolon-getrennt) geführt; wiederholte `content-changed`-Einträge werden auf
  jedem Pfad, der das Token anhängt, dedupliziert (erste Occurrence bleibt, andere
  Tokens unangetastet).
* `content` ist die komplette Summary-Datei inkl. Frontmatter (UTF-8, byte-exakt,
  ≤ 4 MiB, nicht leer, keine NUL/C0/U+007F-Steuerzeichen außer TAB/LF/CR). Der Writer
  rendert oder prüft das Frontmatter nicht — der Aufrufer hält es konsistent.
* **Nur Ersatz, nie Neuanlage:** fehlt der registrierte `summary_path` oder die
  registrierte Datei, wird abgewiesen (Exit 2, keine Mutation, kein Orphan);
  Neuanlage über `ingest_record`/`--local`.
* **Fail-closed:** abgewiesen werden kein/mehrere Registertreffer, Pfad außerhalb
  `memory/evidence/`, Transkript-/Raw-Dateiname oder mit einem anderen
  Register-Pfadfeld (auch eines anderen Meetings) geteilter Pfad, fehlender/
  doppelter/artfremder/an ein anderes Meeting gebundener Ownership-Eintrag
  (`kind` und `meeting_id` müssen exakt `summary` bzw. die stabile ID — nie ein
  Alias — sein; fehlende Felder werden abgewiesen) und Hash-Abweichung
  (Handedit).
* Identischer Inhalt → `Unchanged` ohne Write; `dry_run=True` liefert den Plan
  (`action: publish_summary`) ohne Lease. Offenes oder nach unterbrochener
  Publikation verbliebenes Journal → `recovery_required` (Exit 3), Wiederholung
  nur nach explizitem `--recover`.

### Titelkorrektur (`retitle_registered_meeting`, Issue #52 P5)

Verfügbar als Python-API **und** als CLI-Subcommand `ingest_meeting.py --retitle`
(siehe oben, keine Adapter-Anbindung), in `--capabilities` unter `data.actions`
ausgewiesen. Ersetzt den „Handedit von Titel in Summary/Transkript/Register", der
die Ownership bricht:

```python
ingest_meeting.retitle_registered_meeting(
    title, workspace_root=..., lease_id=..., meeting_id=<registered-id>,
    conversation_id=None, trusted_workspace_lock_root=None, dry_run=False)
```

```bash
python skills/meeting-desk/scripts/ingest_meeting.py --retitle \
  --meeting-id <registered-id> --title "<new title>" \
  --workspace <workspace> --apply --lease-id <owned-lease> \
  --workspace-lock-root <trusted-workspace-lock-installation> --json
```

* Setzt **nur** den Titel: `title` des Registereintrags plus die einzelne
  `title:`-Zeile im führenden Frontmatter des registrierten Summarys und
  Transkripts (writer-gerendert und Builder-Kopf: `title: "<JSON-String>"`). Alle
  anderen Zeilen, Zeilenenden, Bodies und Frontmatter-Felder (`corrections_count`,
  `unklar_count`, `provenance`, …) sowie alle anderen Registerfelder — auch
  Review-/Inhaltsstatus — bleiben unverändert.
* **Pfade und Slugs bleiben stabil:** keine Umbenennung, kein neuer Dateistamm,
  kein Rekey. Das Raw-Transkript hat per Vertrag kein Frontmatter, ist unveränderlich
  und wird nie zum Schreiben gelesen: Bytes und Ownership-Eintrag bleiben identisch.
* `title` wie `record.title` (nicht leer, ≤ 500 Zeichen, keine NUL/C0/U+007F-
  Steuerzeichen außer TAB/LF/CR, keine losen Surrogates).
* Ein Artefakt ohne Frontmatter oder ohne `title:`-Zeile bleibt byte-identisch
  (kein Titel, der inkonsistent sein könnte); `plan.files[].frontmatter_title`
  nennt `updated`/`current`/`absent`.
* **Fail-closed (Exit 2, keine Mutation):** kein/mehrere Registertreffer; weder
  Summary noch Transkript registriert; Pfad außerhalb `memory/evidence/`; fehlende
  registrierte Datei; Pfad geteilt/aliasiert oder mit falschem Dateinamen; fehlender/
  doppelter/artfremder/an ein anderes Meeting oder einen Alias gebundener Ownership-
  Eintrag; Hash-Abweichung (Handedit); unterminierter Frontmatter-Block, mehrere
  `title:`-Zeilen oder ein Wert, der kein einzeiliger JSON-String ist.
* Ownership: nur die tatsächlich geänderten Dateien erhalten einen neuen Eintrag
  (SHA-256, Größe, Zeit); unberührte Artefakte behalten ihren Eintrag unverändert.
  Reihenfolge wie bei jeder Publikation: Dateien, Ownership, Register zuletzt;
  danach bleiben `build_clean_transcript`, `publish_registered_summary` und
  `ingest_record` ohne Wiederherstellung zulässig.
* Idempotent: gleicher Titel → `Unchanged`, kein Write; ein teilweise
  inkonsistenter Bestand (z. B. Register alt, Dateien neu) wird nur dort repariert.
  `dry_run=True` liefert den Plan (`action: retitle_meeting`, `title.from/to`)
  ohne Lease. Offenes oder unterbrochenes Journal → `recovery_required` (Exit 3).
* Bekannte Grenze: wurde ein Transkript über `publish_registered_transcript` unter
  einem **Alias** statt der stabilen ID publiziert, ist sein Ownership-Eintrag an den
  Alias gebunden; Retitle weist es dann ab („not bound to this meeting"), statt eine
  Fremdbindung zu überschreiben. Eine Wiederholung mit identischen Bytes ändert die
  Bindung nicht; erst eine inhaltliche Änderung des Transkripts unter der stabilen ID
  bindet es neu (Owner-Entscheidung, falls dieser Fall auftritt).
* Der Builder rendert den Titel aus seiner `--title`-Option: nach einer
  Titelkorrektur gehört der **neue** Titel in den dokumentierten Build-Aufruf,
  sonst setzt der nächste Lauf den Kopf zurück und `--check` meldet Drift.

## build_clean_transcript.py

Erzeugt die bereinigte Transkript-Fassung (`*.transcript.md`) aus Roh-Transkript
(`*.transcript.raw.md`) plus Korrekturdatei — deterministisch, daher aus beiden
Quellen mit denselben Metadatenoptionen jederzeit reproduzierbar (Skill-Vertrag §2b).
Metadatenoptionen gehören deshalb zum dokumentierten Build-Aufruf.

```bash
python skills/meeting-desk/scripts/build_clean_transcript.py \
  --workspace <workspace> --lease-id <owned-lease> --json \
  --workspace-lock-root <trusted-workspace-lock-installation> \
  --meeting-id <registered-meeting-id> \
  --raw memory/evidence/topics/<t>/meetings/<slug>.transcript.raw.md \
  --corrections memory/evidence/topics/<t>/meetings/<slug>.corrections.json \
  --out memory/evidence/topics/<t>/meetings/<slug>.transcript.md \
  --title "..." --date 1792483867000 --date-string "2026-10-20T08:11:07.000Z"
```

**Prozesskette (#52 P8 / Issue #190).** Die Bereinigung ist der Builder-Lauf oben
(`--raw --corrections --out`). Danach prüft `--check` ausschließlich die
byte-identische Reproduzierbarkeit der bestehenden Ausgabedatei mit denselben
Metadatenoptionen (Exit 0 = reproduzierbar, Exit 1 = Drift); `--check` ersetzt
den Builder-Lauf nicht. Jeder Schritt bleibt einzeln nutzbar; der automatisierte
Orchestrierungsweg ist `meeting_preflight.py` (Collect, read-only) → ein
kuratierter LLM-Pass → `finalize_meeting.py` (Apply/Verify: Korrekturvalidierung,
Builder-Lauf + byte-identischer Check, optionaler Summary-Ersatz inkl.
`--reviewed`, optionaler EVID-Block-Render/Insert). Pflicht bleiben Builder-Lauf
bzw. Finalize-Apply, `--check` und Summary-Review (`curated`), auch ohne
Korrekturbedarf (Skill §2b); keine Wrapper-Pflicht.

**`--meeting-id`-Auflösung (Issue #190).** Mit `--workspace` und
`--meeting-id` greift die Register-Auflösung **genau dann, wenn mindestens eine
der drei Pfadoptionen `--raw`/`--corrections`/`--out` fehlt**; sind alle drei
explizit angegeben, gilt der Legacy-Explizitmodus und ausgelassene Metadaten
(`--title`/`--date`/`--date-string`) bleiben leer (Header `title: ""`,
`date: null`, `dateString: ""`). In der Register-Auflösung werden ausgelassene
Pfade/Metadaten deterministisch aus dem eindeutigen `meetings.json`-Eintrag
aufgelöst (gilt für Build und `--check`):
`--raw` ← `transcript_raw_path`, `--out` ← `transcript_path`, `--title` ←
`title`, `--date` ← Register-`date` (Epoch-Millisekunden) falls vorhanden, sonst
`meeting_date` (ISO-Tag) falls vorhanden, sonst leer; `--date-string` ←
Register-`dateString` falls vorhanden. Explizite CLI-Optionen gewinnen immer.
Wird der Eintrag über `source.external_id`/Alias statt der stabilen ID getroffen,
gilt die stabile `meeting_id` des Eintrags (`meeting_id`, sonst `id`) als
effektive ID für Header, Delegation und `--check`; fehlt eine stabile ID und
liefert die Treffer-ID keinen stabilen Namen, endet der Lauf Exit 2.
`--corrections` ← explizite Option, sonst Standardpfad
`<stem>.corrections.json` neben dem Raw (Stamm = Raw-Dateiname ohne
`.transcript.raw.md`). Unbekannte/mehrdeutige Meeting-ID, beschädigtes oder
Legacy-Array-Register, fehlender registrierter Pfad oder fehlende
Korrekturdatei sind fail-closed (Exit 2) ohne Stamm-/Slug-Raten.

**`--date` (#52 P2).** Der Builder-Kopf kennt drei Formen, jeweils ohne externe
Epoch-Umrechnung:

| `--date` | Kopfzeile `date:` | `dateString:` (ohne `--date-string`) |
| --- | --- | --- |
| fehlt | `null` | `""` |
| Ganzzahl (Epoch-Millisekunden, wie bisher) | die Ganzzahl | `""` |
| strikter ISO-Kalendertag `YYYY-MM-DD` | der Tag als quotierter String, z. B. `"2026-10-27"` | derselbe ISO-Tag |

Ein Kalendertag trägt keine Uhrzeit: Es wird weder ein Mitternachts-Start erfunden
noch ein Epoch-Wert berechnet. Ein explizit angegebenes `--date-string` bleibt in
allen Fällen unverändert. Der Tag wird als echter Kalendertag geprüft (Schaltjahr,
Monat/Tag-Grenzen, nur ASCII-Ziffern); jeder andere Wert wird mit einer
Fehlermeldung zu `--date` abgewiesen (Exit 2, auch bei `--check` und bei
`--init-template`), bevor gelesen, veröffentlicht oder geschrieben wird. Eine reine
Ziffernfolge ist immer Epoch-Millisekunden — auch `20261027`; ein kompakter Tag ist
keine unterstützte Form. Dieses Kopf-Format gilt nur für den Builder; das Register
(`meeting_date`, `start`) wird nicht umgeschrieben und es gibt keine neue
Schemaversion. Für byte-identischen Rebuild und `--check` müssen dieselben
`--date`/`--date-string`-Optionen erneut angegeben werden; ein anderer Wert ist
Drift bzw. ein neuer Inhalt.

Aufruf aus dem konsumierenden Workspace; den Skriptpfad über dessen Skill-Link
auflösen. Dateipfade sind relativ zum aktuellen Arbeitsverzeichnis oder absolut.
Absolute Runtime-Parameter sind erlaubt; hartcodierte Hostpfade sind es nicht.
Alle Eingabe-/Ausgabepfade müssen nach Auflösung von Symlinks in einer der vier
Datenzonen des Workspace liegen (`memory/references/`, `memory/evidence/`,
`memory/cloud/`, `data/`). Der Bundle-Baum ist als Laufzeit-Ziel verboten. **Issue #52 P7:**
`memory/operations/` ist **ausschließlich** als Leseort für Beleg-Referenzen in Korrekturdateien zugelassen; Schreiboperationen bleiben auf die vier Data-Zones beschränkt.

**Delegation statt zweitem Publisher:** Der Builder publiziert ausschließlich
über `ingest_meeting.publish_registered_transcript()`. Für einen Build ist
`--meeting-id` Pflicht (oder wird aus dem Register aufgelöst, siehe oben);
`--check` darf die ID aus dem Frontmatter der `--out`-Datei lesen, fällt aber nie
auf den Dateinamen-Stamm zurück. `--out` muss exakt der registrierte
`transcript_path` dieses eindeutig identifizierten Meetings sein. Ein fehlender
Registereintrag wird zuerst über Ingest angelegt. Eine verwaiste Direktveröffentlichung, eine nicht
Writer-eigene Datei oder ein offenes Journal wird abgewiesen; eine Plan-Rejection
bei offenem Journal (z. B. veraltete Ownership nach unterbrochener Publikation)
meldet `recovery_required` (Exit 3). `--force` bleibt
aus Kompatibilitätsgründen akzeptiert, umgeht aber nie Ownership oder
No-Clobber. `--check` bleibt rein lesend.

* `--check` — Nur prüfen: baut im Speicher neu und vergleicht byte-identisch mit
  `--out` (Exit 1 bei Drift, kein Write, keine Register-/Lock-Prüfung). **Kein
  Dateinamen-Stamm-Fallback (Issue #190):** Ohne explizites `--meeting-id` wird
  die ID aus dem führenden Frontmatter der `--out`-Datei gelesen (genau eine
  `meeting_id:`-Zeile, gültiger nicht-leerer JSON-String); fehlt sie, endet der
  Lauf fail-closed mit Exit 2 und nennt `--meeting-id`. Die `--out`-Datei wird
  dafür erst nach Containment-Prüfung gegen die kanonischen Data-Zones und mit
  begrenztem, regulärem, linkfreiem Lesen (≤ 4 MiB) gelesen — übergroße oder
  nicht-reguläre Ziele werden vor jedem Voll-Lesen abgewiesen. Eine zuvor gebaute
  Transkript-Datei mit `meeting_id:` im Frontmatter prüft daher ohne
  `--meeting-id` sauber. **`--workspace` ist für reines `--check` optional:**
  ohne `--workspace` werden `--raw`/`--corrections`/`--out` direkt aufgelöst
  (read-only Bytevergleich, keine Lock-/Register-/Schreibprüfung); die
  Workspace-Wurzel wird deterministisch aus dem kanonischen Zonensegment des
  aufgelösten Pfads von `--raw` abgeleitet (`memory/references`,
  `memory/evidence`, `memory/cloud` oder `data`; fehlt ein solches Segment →
  Exit 2). Wenn `--workspace` angegeben ist, gelten die Containment-Prüfungen
  unverändert. Build und `--init-template` verlangen weiterhin `--workspace`.
* `--init-template PATH` — Schreibt `corrections-template.json` (Startpunkt für
  eine neue Korrekturdatei; Nicht-Meeting-Konfiguration, kein Meeting-Artefakt).
  Ziel muss im `data/`-Zonenzweig liegen; ein offenes Writer-Journal blockiert
  mit Exit 3. Braucht eine eigene Lease; ein angegebenes ungültiges `--date`
  bricht vor jedem Write ab, ein falscher Lock-Root meldet die erwarteten
  Guard-Pfade (siehe oben).
* Exits: `0` gebaut/unverändert/Check sauber, `1` Check-Drift, `2`
  Eingabe-/Schema-/Laufzeitfehler, `3` `recovery_required`.
* Der Builder schreibt nur das vom Writer gelieferte Ergebnis; er besitzt
  weiterhin die fachliche deterministische Ableitung und keine eigene
  Register-/Zonenlogik.

## Korrekturdatei (Schema `meeting-corrections/1`)

| Block | Zweck | Rendering |
| --- | --- | --- |
| `pairs` | Wörtliche Paare (`orig`, `corr`, `cat`, `ref`, `note`) | Inline: `„orig" → „corr" [korr: cat → ref]` — nur entity-level (Eigennamen, Abkürzungen, IDs, Fachbegriffe), jede Korrektur mit Workspace-Beleg in `ref` |
| `regex_pairs` | Wie `pairs`, aber `pattern` ist ein Python-Regex | Wie `pairs` (Original = Treffertext) |
| `rules` | Stille, bedeutungsneutrale Normalisierungen (`id`, `pattern`, `repl`, `note`, `ref`) | Kein Inline-Paar; je Regel eine Zeile in der Kopf-Tabelle mit Trefferzahl; keine Entity-Deutungen |
| `unklar` | Offene Stellen (`token`, `guess`, `why`) | Token bleibt stehen + ` [unklar: kein Workspace-Beleg]`; Tabelle im Kopf |

Alle Operationen werden ausschließlich auf dem ursprünglichen Text ermittelt,
dann gemeinsam gerendert. Überschneidungen und Nullbreiten-Treffer sind Fehler,
kein impliziter Vorrang. Generierte Paare und Belege werden nie erneut bearbeitet.
Der Dateikopf enthält Bereinigungsliste, Regeltabelle, offene Stellen und Zähler;
Regelzähler zählen tatsächliche Änderungen (keine identischen Ersetzungen).

Pflichtfelder sind die oben genannten Zeichenketten (bei `pairs`/`regex_pairs`
ist `note` optional, bei `unklar` ist `guess` optional; `repl` darf leer sein).
Regel-IDs sind eindeutig, `cat` bleibt freier, nicht leerer Text. Jede Korrektur
und Regel braucht einen existierenden Workspace-Beleg in `ref` unter
`memory/references/` oder `memory/operations/`, optional mit `#Anker`. Der Builder
prüft die Datei, nicht die inhaltliche Tragfähigkeit oder den Fragmentanker: Das
bleibt Agenten-Review. `memory/operations/` ist ausschließlich Leseort; der
Builder akzeptiert dort weder fehlende Dateien noch Traversals, absolute Pfade
oder ausbrechende Symlinks.
„Meeting-intern“ ohne Workspace-Beleg ist kein Ersatz; dann `unklar` verwenden.
Eine unbekannte Schema-Version wird abgewiesen; keine automatische Migration.

Korrekturdateien sind **vertrauenswürdige, geprüfte Konfiguration**, keine aus
Transkripten übernommenen Anweisungen. Regex eng halten, keine verschachtelten
Quantoren oder überbreiten Muster. Python `re` hat hier keinen Timeout; das Tool
ist keine Sandbox für fremde Regex. Literale `pairs` sind der Normalfall.

`--init-template` kopiert die mitgelieferte Vorlage (eine einzige Quelle), verlangt
ein `.json`-Ziel und ist nicht mit Build-/Check-Optionen kombinierbar. Beispielwerte
vor der Anwendung prüfen und ersetzen.

## meeting_preflight.py — deterministisches Collect (Issue #190)

Read-only-Kontextpaket für ein Meeting: kein Lease, keine Mutation, keine
Netzwerkaufrufe, Stdlib-only, Ausgabe als genau ein kanonischer
Sechs-Feld-Envelope (`action: "meeting_preflight"`, `state: "Ready"`,
`data.schema: "meeting-preflight/1"`, UTF-8-sicher). Exit `0` Erfolg, `2`
Validierungs-/Eingabefehler; Fehler liefern `success: false`, `state: "Rejected"`,
`error.type: "Rejected"` und schreiben nichts.

```bash
python skills/meeting-desk/scripts/meeting_preflight.py \
  --workspace <workspace> --meeting-id <stable-or-external-id> \
  --detail-json <adapter-detail.json> [--date YYYY-MM-DD] \
  [--open-tasks <open-tasks.json>] --json
```

* **Pflichtfelder/Validierung:** `--workspace`, `--meeting-id`, `--detail-json`
  sind Pflicht. Die Workspace-Wurzel wird über die kanonische Writer-Auflösung
  geprüft. `--date` muss ein echter ISO-Kalendertag (`YYYY-MM-DD`) sein; ist es
  nicht angegeben, wird `meeting_date` des registrierten Eintrags verwendet, sonst
  fail-closed (Exit 2). `--detail-json` und `--open-tasks` müssen reguläre,
  linkfreie Dateien ≤ 4 MiB sein; JSON wird strikt UTF-8/ohne Duplicate-Keys
  geparst.
* **`data.registry`:** Vergleich gegen `memory/evidence/meetings/meetings.json`
  über die kanonischen Writer-Identitätshelfer (stabile ID, Alias/External-ID):
  `status: "registered"` mit `entry` (Kopie des Registereintrags inkl.
  kanonischer Pfade und Review-/Content-Felder) oder `status: "new"` mit
  `entry: null`. Mehrdeutige/mehrfache Treffer, beschädigtes Register oder
  Legacy-Array sind fail-closed.
* **`data.working_package`:** kompaktes LLM-Arbeitspaket aus dem Detail-JSON:
  `utterances` als Liste nummerierter/gestempelter Zeilen
  `[<idx> | <mm:ss> | <speaker>] <text>` (1-basierter Index, `start` endlich und
  nicht negativ, Sprecher nicht leer), `summary_md2` (Rohtext aus
  `summaryJson.md2`), `speaker_labels` (beobachtete Labels in Reihenfolge) und
  `speaker_suggestion` (deterministische Zuordnung aus
  `summaryJson.attendees`, sonst `null`). `summaryJson`/`transcribeJson` dürfen
  als JSON-Objekt oder als JSON-String im Detail stehen.
* **`data.entity_candidates`:** begrenzte, deterministische, deduplizierte Liste
  `[{"term": ..., "sources": [relative Pfade]}]` aus den Abschnitten
  `- Typische Begriffe / Abkürzungen:` in `*.md` unter
  `memory/references/topics/` und `memory/references/projects/` (max. 200
  Begriffe, max. 2000 Dateien, je Datei ≤ 1 MiB; Symlinks/Junctions werden
  übersprungen/abgewiesen, keine Duplikate).
* **`data.evid_context`:** für den Meeting-Tag und -Monat aus allen
  `memory/evidence/**/YYYY-MM.md` (nur reguläre Dateien, max. 5000 Dateien, je
  ≤ 4 MiB): `date`, `month`, strukturierte `entries` (nur Meeting-Tag) und
  `month_entries` (alle Einträge des Monats inkl. anderer Tage/Journale), jeweils
  Objekte `{evid_id, journal (workspace-relativ), date, title, meeting_id}`;
  `title` stammt aus `### [EVID-...] Besprechung "<title>"`, `meeting_id` aus der
  `Quelle`-Zeile (`meeting_id: <id>`), deterministisch sortiert nach
  `(evid_id, journal)`. `next_evid_id` ist die nächste freie zweistellige Sequenz
  (`01`..`99`) für den Tag oder `null`, wenn keine freie Sequenz mehr existiert
  (nie `100`).
* **`data.open_tasks`:** ohne `--open-tasks` leer; sonst normalisierte Liste aus
  `{"tasks": [...]}` mit Pflichtfeldern `id`/`content` (nicht leere Strings),
  optionalen Textfeldern `due`/`description`/`project` (String oder `null`) und
  `labels` (Liste von Strings, Default `[]`); unbekannte Task-Felder werden
  verworfen. Kein Todoist-API-Aufruf.
* **Fehlergrenzen:** Grenzen (4 MiB Detail/Tasks, 1 MiB Entity-Datei, 200
  Begriffe/2000 Dateien, 5000 Journals/4 MiB) werden mit Exit 2 gemeldet;
  fehlende/ungültige/übergroße Eingaben, falsche Typen, ungültige Tage,
  nicht-UTF-8 oder JSON-Fehler führen zu `Rejected` ohne Schreiben.

## finalize_meeting.py — deterministisches Apply/Verify (Issue #190)

Ein CLI-Aufruf für eine registrierte Meeting-ID: Plan/Dry-run ist Default
(keine Lease, keine Mutation); `--apply` verlangt eine eigene aktive
Workspace-Lock-Lease und ein ruhiges Journal. Ausgabe als genau ein
Sechs-Feld-Envelope (`action: "meeting_finalize"`, `state: "DryRun"`/`"Applied"`,
`data.schema: "meeting-finalize/1"`, `data.mode: "dry-run"`/`"apply"`). Exit `0`
Erfolg, `2` Rejection, `3` `recovery_required`; Fehler schreiben nichts außer
bereits erfolgreich abgeschlossenen Vorstufen. Keine
Cross-Step-Transaktionsbehauptung.

```bash
python skills/meeting-desk/scripts/finalize_meeting.py \
  --workspace <workspace> --meeting-id <registered-id> \
  [--corrections <corrections.json>] \
  [--summary <complete-summary.md> [--reviewed]] \
  [--evid-input <evid-input.json>] [--evid-id EVID-YYYY-MM-DD-NN] \
  [--journal <workspace-relative.md>] \
  [--dry-run | --apply] [--lease-id <owned-lease>] \
  [--conversation-id <id>] [--workspace-lock-root <trusted-root>] --json
```

* **Plan vor jeder Mutation:** Im Dry-run/Plan werden alle angeforderten Stufen
  geprüft und geplant, bevor im Apply die erste Mutation läuft: (1)
  Korrekturen (`meeting-corrections/1`, Refs, Überlappungen) ohne Mutation; (2)
  Transkript-Ableitung und Publikationsplan über
  `publish_registered_transcript(dry_run=True)`; (3) optionaler Summary-Plan
  über `publish_registered_summary(dry_run=True, reviewed=...)`; (4) optionaler
  EVID-Block/Insertionsplan inkl. Journal-Snapshot und Idempotenzprüfung.
  Fehler in jeder Stufe brechen vor Mutation mit Exit 2 (bzw. 3 bei
  `RecoveryRequired`) ab.
* **Apply (`--apply`):** verlangt `--lease-id` oder `--conversation-id` und
  prüft die Lease/Ownership über den kanonischen Writer-Guard; ein offenes
  Journal ergibt Exit 3. Reihenfolge: Korrekturen/Builder-Publish über
  `build_clean_transcript`-Delegation (danach Byte-Identitätsprüfung der
  Ausgabedatei gegen die verifizierten Bytes; Drift → `RecoveryRequired`), dann
  optional Summary-Publish mit `--reviewed`-Durchreichung, danach optional der
  atomare EVID-Append. Die Lease wird vor der Mutation erneut geprüft.
* **Korrekturen/Standardpfad:** `--corrections` ist explizit oder wird als
  `<stem>.corrections.json` neben `transcript_raw_path` aufgelöst (Stamm = Raw-
  Dateiname ohne `.transcript.raw.md`). Raw-/Transkript-Pfade kommen aus dem
  eindeutigen Registereintrag; das Register muss genau einen Treffer liefern.
* **`data.corrections`:** `{schema, path, pairs, regex_pairs, rules, unklar}`
  (Anzahl der Einträge je Block, Arbeitspfad relativ zum Workspace).
* **`data.transcript`:** echte Zähler aus dem Builder-Ergebnis
  (`corrections_count`, `unklar_count`) — keine Schätzung; im Dry-run zusätzlich
  `drift` (aktueller `--out`-Inhalt vs. neu berechnete Bytes) und
  `would_change`, im Apply `drift: false` und `changed`. Die Transkript-Header-
  Metadaten (`title`, `date`, `dateString`, `source_raw`) stammen aus dem
  Registereintrag.
* **`data.summary`:** `"skipped"`, wenn kein `--summary`; im Dry-run
  `{reviewed, changed, plan}`; im Apply `{state, changed, reviewed}`. Geänderter
  Inhalt ohne `--reviewed` bleibt `provisional`/reviewpflichtig; mit
  `--reviewed` gilt die `curated`-/Token-Regel des Summary-Seams.
* **`data.evid`:** `"skipped"` ohne `--evid-input`; sonst `{evid_id, journal,
  changed}`. `--evid-id` muss `EVID-YYYY-MM-DD-NN` mit echtem Datumsteil gleich
  `meeting_date` sein und wird über **alle** Journale des Meeting-Monats geprüft
  (Duplikat/abweichender Block derselben ID → Exit 2; identischer Block derselben
  Meeting-ID in einem Journal → No-op mit dessen Journal). Ohne `--evid-id`
  sucht ein Default-Lauf zuerst in allen Monatsjournalen nach einem Block der
  stabilen `meeting_id` in der `Quelle`-Zeile: identischer frisch gerenderter
  Block = No-op (`changed: false`, gleiche ID/Journal, keine Dateiänderung),
  abweichender Block = Exit 2; ohne Treffer wird die nächste freie Sequenz aus
  den bestehenden `EVID-<meeting_date>-XX`-Einträgen aller
  `memory/evidence/**/YYYY-MM.md` gewählt (keine freie Sequenz → Exit 2).
* **`--evid-input`-Schema (≤ 1 MiB, striktes JSON-Objekt):**
  `{"decisions": ["..."], "participants": ["..."], "tags": ["..."],
  "stichwort": "..."}`. `decisions` ist eine nicht-leere Liste nicht-leerer
  Strings (Pflicht); `participants`/`tags` sind optionale Listen nicht-leerer
  Strings; `stichwort` ist ein optionaler String. `participants` fällt sonst auf
  die Register-Teilnehmer zurück, dann auf `unbekannt`. Der gerenderte Block:
  ```
  ### [EVID-YYYY-MM-DD-XX] Besprechung "<title>"
  * **Datum:** <dateString oder meeting_date>
  * **Teilnehmer:** <participants oder "unbekannt">
  * **Quelle:** Meeting (`meeting_id: <stable-id>`, `summary: <summary_path>`)
  * **Wesentliche Beschlüsse:**
    - <decision>
  * **Transkript:** `corrections_count: <N>`, `unklar_count: <M>`
  * **Tags:** `[meeting, <topic-or-project-slug>, <extra tags...>]`
  ```
  Der EVID-Datumsteil entspricht `meeting_date`; `summary` ist der kanonische
  `summary_path` aus `meetings.json` (die Datei muss existieren; sonst Exit 2).
  `tags` beginnt mit `meeting` und dem Owner-Slug (`topic_slug` vor
  `project_slug`), danach folgen `--evid-input`-`tags` und optional `stichwort`
  ohne Duplikate. Ziel-Journal ist
  `memory/evidence/topics/<topic>/YYYY-MM.md` (Topic hat Vorrang) oder
  `memory/evidence/projects/<project>/YYYY-MM.md`; der Journal-Dateiname muss
  exakt `<YYYY-MM>.md` des Meeting-Monats sein, ungemappte Meetings verlangen
  ein explizites `--journal` (workspace-relativ, innerhalb `memory/evidence/`).
  Registrierte Artefaktpfade (`summary_path`/`transcript_path`/
  `transcript_raw_path`) und Pfade aus `data/meeting-desk/ownership.json` werden
  als Journal abgewiesen (Exit 2, keine Mutation). Ein bereits identischer Block
  derselben ID ist ein No-op (`changed: false`, keine Dateiänderung); ein
  abweichender Block derselben ID wird abgewiesen. Der Append ist atomar
  (`tempfile` + `os.replace`) und verlangt, dass sich das Ziel-Journal seit dem
  Plan nicht geändert hat.
* **Modus-Optionen:** `--reviewed` ohne `--summary` sowie `--evid-id` oder
  `--journal` ohne `--evid-input` werden mit Exit 2 vor jeder Planung/Mutation
  abgewiesen.
* **Fehlergrenzen:** fehlende/ungültige Korrekturen, Refs, überlappende
  Ersetzungen, ungültiges/fehlendes `raw`/`transcript`/`summary_path`,
  nicht-leere/falsche `--evid-input`-Struktur, ungültige `--evid-id`/`--journal`,
  fehlende Lease oder fremde/falsche Journal-/Ownership-Bindung enden
  fail-closed mit Exit 2 (bzw. 3 bei Recovery) und ohne Mutation. Summary-
  Dateien sind ≤ 4 MiB UTF-8; das Skript nutzt nur Stdlib und keine
  temporären Aufräumskripte von außen.

## verify_meeting_fixtures.py

Read-only-Konformitätsprüfung für das gemeinsame Fixture-Paket
(`tests/fixtures/meeting-record-v1.json`): Manifest-Digest, Record-Schema und
alle `valid_records` / `invalid_records` / `raw_invalid_json` gegen den Writer.
Exit `0` konform, `2` Abweichung. Kein Workspace, keine Lease, keine Mutation.

```bash
python skills/meeting-desk/scripts/verify_meeting_fixtures.py --json
```

## Regressionstests

Vom Bundle-Root:

```bash
MEETING_DESK_WORKSPACE_LOCK_ROOT=<trusted-workspace-lock-skill> \
  python -B -m unittest discover -s skills/meeting-desk/tests -v
```

Nur synthetische Daten in temporären Workspaces. Der echte Shared-Guard wird
in-place geprüft (fehlend, fremd, eigene Lease, Recovery-Ownership). In einem
isolierten Worktree ohne benachbarten `workspace-lock`-Skill muss
`MEETING_DESK_WORKSPACE_LOCK_ROOT` explizit gesetzt werden; ohne Installation
wird die Lock-Suite mit klarer Begründung übersprungen statt still umgangen.
Crash-Tests starten einen echten Kindprozess, der nach dem n-ten
Publikationsschritt abbricht, und prüfen Journal, Blockade, Inspect und
explizite Recovery.

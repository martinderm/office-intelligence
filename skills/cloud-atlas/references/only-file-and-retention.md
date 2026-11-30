# Einzeldatei-Modus (`--only-file`) & Retention-Policy (`cloud-atlas`)

## Einzeldatei-Modus (`convert_cloud_docs.py --only-file`, Issue #22)

```bash
python .agents/skills/cloud-atlas/scripts/convert_cloud_docs.py --topic-id <topic_id> --only-file data/cloud/<ORDNER>/<Pfad>/datei.pdf --json
```

**Bewusste Scope-Reduktion.** Dieser Modus ist absichtlich klein: genau eine Quelle,
genau ein Filemap-Eintrag, ein Commit-Punkt. Er hat **keine** Vollscan-Integration, **keine**
Fremdreferenz-Ermittlung, **keine** physische Quarantäne, **keine** Journal-Archivierung und **kein**
Verschieben oder Löschen im Produktpfad. Die daraus folgenden Grenzen stehen unten
ausdrücklich; sie sind Vertragsbestandteil, nicht offene Fehler.

* **Umfang:** Der Modus konvertiert **genau eine** Quelle und erzeugt oder aktualisiert
  **genau einen** Eintrag einer **bestehenden** `filemap.json`. Er läuft in einem eigenen
  Pfad ohne Verzeichnis-Scan, ohne `retained_artifact_paths`-Walk, ohne Orphan-Cleanup und
  ohne `gen_filemap.py`. `sync_project_cloud.py` kennt den Modus nicht.
* **Pfadsemantik:** `--only-file` ist wie `--cloud-dir`, `--output-dir` und
  `--filemap-json` **relativ zum Workspace-Root** und identisch mit dem Schlüssel in
  `files`. Er muss unter dem Cloud-Verzeichnis liegen (`--cloud-dir` oder `scan_dir` des
  Storages; bei `--subtopic-id` ausschließlich der Katalogpfad) und darf nicht in einem
  `exclude_dirs`-Verzeichnis liegen. Absolute Pfade, Laufwerke, `..`, `:`-Segmente,
  Verzeichnisse, versteckte/`~$`-Namen und nicht unterstützte Endungen werden abgewiesen.
  Backslashes werden zu `/` normalisiert. Mehrere Storages erfordern `--storage-id`.
* **Byte-Identität:** Die Filemap wird als Rohtext gespleißt. Alle anderen `files`-Einträge,
  deren Reihenfolge, Formatierung (Einrückung, CRLF, Escapes, Zahlenschreibweise) und alle
  Container-Felder inkl. `updated_at` bleiben Zeichen für Zeichen identisch. Ein neuer
  Eintrag wird an der sortierten Position eingefügt (bei unsortierter Map am Ende) und im
  Stil der Datei formatiert; ein bestehender wird an Ort und Stelle ersetzt. Vor dem
  Schreiben beweist `verify_splice`, dass nur dieser Eintrag abweicht.
* **Versionierte Ziele (direkt geschrieben):** Eine Konvertierung legt ein **neues,
  eindeutiges Versionsverzeichnis** unter dem reservierten Root
  `<output_dir>/_versions/<quell-key>/<zeit-pid-id>/` an und schreibt Mirror und Derivat
  **direkt hinein** — kein Ziel-Staging, kein Verzeichnis-Rename; Dateien und
  Verzeichnis werden gefsynct (Verzeichnis-fsync nur POSIX). Auch der Mirror wird direkt
  geschrieben (kein Temp, kein Replace). Der Filemap-Eintrag (`markdown_mirror`,
  `derivative.path`) zeigt danach auf diese Version. **Der Mirror-Pfad ist nicht stabil**;
  die Filemap ist die Quelle der Wahrheit. Ein vorhandenes Artefakt wird nie in-place
  überschrieben, umbenannt oder zurückgerollt. Der reservierte Root hat **keine**
  Aufräumlogik: alte Versionen, Reste und Journale bleiben liegen (Retention ist bewusst
  nicht Teil dieses Modus; die rein lesende Klassifikation steht unten).
  Das separate DOC-Short-Path-Staging ist kein Ziel-Staging:
  Im `--only-file`-Modus liegt es unter `data/ca-doc/<run-id>` und wird initial ab
  `>= 240` Zeichen (Windows) oder nach einem erkannten Pfadlängenfehler betreten; der
  Vollscan nutzt ein temporäres Verzeichnis (siehe unten).
* **Commit-Punkt:** Der atomare Filemap-Replace ist der **einzige** Commit-Punkt. Jeder
  Fehler davor — Konvertierungsfehler, Timeout (`--file-timeout`), Validierungs-, Schreib-
  oder Konfliktfehler, Exception — lässt die alte Version aktiv; die neue Version bleibt
  unreferenziert liegen und wird als `retained_version` gemeldet. **Einzige zulässige
  Mutationen neben den direkten Schreibvorgängen sind** der atomare `os.replace` der
  Ziel-Filemap und des Journals (Temp-Datei im selben Verzeichnis, notwendige Ausnahme für
  den Commit bzw. den Journal-Record). Es gibt **kein** `os.rename` von Verzeichnissen und
  **kein** `unlink`/`rmtree` im Produktpfad — auch nicht im Worker: OCR schreibt direkt in
  das endgültige Derivat; im `--only-file`-Modus bleibt ein Short-Path-Staging im kurzen
  Data-Zone-Laufverzeichnis `data/ca-doc/<run-id>` liegen (Quellkopie `source.doc` nur
  dort), Derivate werden im Short-Path-Zweig per Kopie (nicht per Replace) übernommen; der
  direkte Pfad übergibt die Cloud-Quelle ohne Kopie.
* **Minimales Journal:** Ein atomar geschriebenes Journal
  `<output_dir>/.only-file-journal/<key>.json` hält `planned → staged → published →
  committed`, Quellpfad, Versionsverzeichnis, Zielpfade mit SHA-256 und die
  Eintrags-Digests. `planned` wird vor dem Anlegen des Versionsverzeichnisses geschrieben,
  `staged` **unmittelbar vor** dem Filemap-Replace, danach `published`/`committed`. Das
  Journal wird **nie** umbenannt, archiviert oder gelöscht; es bleibt nach jedem Lauf
  liegen. **Vor jeder Journalmutation** prüft der Lauf **alle** Einträge derselben
  Ziel-Filemap — auch den Eintrag der gewählten Quelle: beansprucht einer davon den
  Journalpfad (`markdown_mirror` oder `derivative.path`), endet der Lauf fail-closed
  (`phase: journal`), ohne das Journal zu schreiben oder die Filemap zu ändern (kein
  Scan, keine andere Filemap). Der Vergleich nutzt dieselbe Windows-Aliasing-Regel wie
  das Dateisystem: case-insensitiv und abschließende Punkte/Leerzeichen je
  Pfadkomponente ignoriert (`…/.only-file-journal./…` ist derselbe Pfad).
* **Recovery meldet nur:** Der nächste Lauf derselben Quelle liest **genau diesen Pfad**
  (kein Scan, keine Suche nach anderen Journalen, keine Fremd-Filemap). Er trifft **keine**
  Roll-forward-/Roll-back-Entscheidung und schreibt, verschiebt oder löscht nichts:
  - `published`/`committed` oder ein Live-Eintrag, der dem aufgezeichneten neuen Digest
    entspricht ⇒ der frühere Lauf hat committet; der neue Lauf fährt fort (und ersetzt dabei
    nur seinen eigenen Journalinhalt).
  - Jeder andere Zustand (`planned`, `staged` ohne passenden Live-Eintrag, unlesbares
    Journal, beschädigte aktive Version) ist **unklar** ⇒ der Lauf endet **fail-closed**
    (`phase: journal`) vor jeder Mutation; Journal, Versionen und Stages bleiben exakt
    liegen. Die manuelle Abhilfe ist die Inspektion und das Entfernen des Journals durch den
    Operator.
* **Fremdreferenzschutz (nur Ziel-Filemap):** Geschützt wird ausschließlich, was **dieselbe**
  `filemap.json` schon beansprucht: Ziele anderer Einträge (`claimed`), eigene Artefakte
  (`owned`) und die Storage-eigenen Dateien (Filemap, `filemap.md`, Kuratierung). Andere
  Topics/Projekte werden **nicht** gelesen und nicht berücksichtigt.
* **Keine Cloud-Hydratation (nur Quelle und Ziel-Filemap):** Beide werden vor jedem
  relevanten Öffnen lokal geprüft (`FILE_ATTRIBUTE_OFFLINE`, `RECALL_ON_OPEN`,
  `RECALL_ON_DATA_ACCESS`; ein `stat`-Fehler auf einem existierenden Pfad gilt fail-closed als
  Platzhalter). Eine nicht-lokale Quelle bzw. Platzhalter-Ziel-Filemap endet fail-closed,
  ohne zu hydratisieren.
* **Locking:** Der Lauf hält **OS-Locks pro Storage**: Output-Verzeichnis **exklusiv**,
  Elternordner **shared**, Filemap-Pfad **exklusiv**, sortiert akquiriert. Die Filemap wird
  darunter gelesen, gespleißt und per Base-Hash vor dem Temp-Write und unmittelbar vor dem
  Replace geprüft. Die Locks werden vom OS beim Prozesstod freigegeben und liegen persistent
  unter `<workspace>/data/.locks/cloud-atlas/` (nicht gelöscht; `.gitignore` empfohlen).
  **Kooperierende Läufe sind geschützt; Writer ohne Harness-Lease sind ausdrücklich außerhalb
  des Vertrags.** Das ist kein vollständiges CAS gegen beliebige Fremdschreiber.
* **Idempotent:** Ein zweiter Lauf ohne `--force` schreibt weder Eintrag noch Artefakte noch
  Filemap (keine geänderte mtime) — auch bei gültigen kurzen Office-Dokumenten (die
  Voll-Scan-Heuristik „Body < 10 Zeichen“ gilt hier nicht), bei einem benutzerdefinierten
  Derivatpfad des Eintrags und ohne installierten `.doc`-Konverter (er ist nur nötig, wenn
  tatsächlich konvertiert wird). `--force` und `--redo-ocr` wirken nur auf diese Datei.
* **Abweisungen vor jeder Mutation:** fehlende oder nicht lesbare Filemap (sie wird nie
  angelegt), ungültiges JSON, doppelte JSON-Schlüssel, `NaN`, BOM, Verstoß gegen den
  Container-/Eintrags-Vertrag (Runtime-Subset von `gen_filemap.validate_filemap`, ohne
  Datenträgerzugriff: `storage_id`-Muster, normalisierte `exclude_dirs`; `scope`,
  `storage_id`, `project`, `scan_dir`, `output_dir` müssen zum aufgelösten Ziel passen;
  ein Container ohne `$schema` ist nur die exakte Legacy-Form des Konverters mit
  `project`, `project_title`, `files`, `exclude_dirs`, `updated_at`), mehrere oder per
  Schreibweise (casefold/NFC/Separator) abweichende Einträge derselben Quelle
  (`duplicate_source`), Symlink-/Junction-/`realpath`-Ausbruch der Quelle, der Output-Zone
  oder der Filemap, Link-Komponenten zwischen `output_dir` und Mirror-/Derivat-Ziel (Alias
  auf fremde Dateien), abweichende Pfad-Groß-/Kleinschreibung, `:`-, Laufwerks- oder
  `..`-Segmente in `--cloud-dir`/`--output-dir`/`--filemap-json`, Output-Zone oder Filemap
  außerhalb der kanonischen Data Zones (`memory/references/`, `memory/evidence/`,
  `memory/cloud/`, `data/`), Mirror-/Derivat-Ziele,
  die ein fremder Eintrag **derselben** Filemap beansprucht, bereits vorhandene Ziele ohne
  Besitz durch diesen Eintrag, die eigene Filemap/`filemap.md`/Kuratierungsdatei als Ziel
  (andere Namen wie `index.md` oder `readme.md` sind erlaubt) und nicht auflösbare
  Mirror-Kollisionen.
* **Inkompatible Flags:** `--extensions` (Scan-Filter) und `--ocr-policy enrich_source`
  (Quellmutation) werden mit Exit 2 und `phase: arguments` abgewiesen. `--jobs` hat bei
  einer Datei keine Wirkung.
* **Envelope:** Der kanonische Envelope bleibt unverändert; `data.only_file` ergänzt
  `source`, `action` (`created`/`updated`/`unchanged`/`none`), `entry_changed`,
  `duplicate_source`, `artifacts_changed`, `recovered` (`committed`, wenn ein früherer Lauf
  nachweislich committet hat, sonst `null`), `retained_version` (reell existierendes
  Versionsverzeichnis, das liegen blieb, sonst `null`), `version` (neues
  Versionsverzeichnis), `journal` (offener bzw. liegengebliebener Journalpfad) und `mirror`.
  Bei Argumentfehlern (Exit 2) gibt es noch keinen Lauf und damit kein `only_file`.
  `data.storages[0]` trägt `counts` (`scanned: 1`) und `file_count`.
* **Eintragsfelder:** Wie beim Voll-Scan inkl. `form_fields`, `derivative`, OCR-Feldern und
  kuratierten Feldern/Overlay; zusätzlich `artifact_metadata` aus dem geschriebenen Mirror
  (so wie der Generator es nachträglich ergänzt). Unveränderte Quellen übernehmen ihre
  generierten Felder aus dem bestehenden Eintrag.
* **Nicht Teil des Modus (Sicherheitsgrenzen, bewusst):**
  - **Kein Vollscan:** `--only-file` scannt und bereinigt nichts. Ein späterer regulärer
    Vollscan kennt den Version-Root **nicht**: er kann versionierte Quellen erneut
    konvertieren und versionierte Mirror-Dateien als Waisen entfernen. Wer das vermeiden
    will, betreibt den Modus in einem Storage, der nicht zusätzlich vollgescannt wird.
  - **Keine Fremdreferenz-Discovery:** Verweise anderer Storages/Filemaps auf Pfade dieses
    Outputs werden nicht ermittelt und nicht geschützt.
  - **Keine physische Quarantäne, keine Journal-Archivierung, kein Aufräumen:** Journale,
    Versionen, Reste und Commit-Temps bleiben liegen und sammeln sich an. Nichts wird
    verschoben oder gelöscht. Die rein lesende logische Retention-Klassifikation unten ändert
    daran nichts und ist kein Bestandteil dieses Laufs.
  - **Kein Sibling-Schutz:** Ein paralleler Schreiber eines anderen Storages wird nicht
    koordiniert; nur derselbe Storage (Output/Filemap) ist gesperrt.
  - **Kein Roll-forward/Roll-back:** Recovery meldet und blockiert, sie repariert nicht.
  - **Grenze der Platzhalter-Prüfung:** Nur Quelle und Ziel-Filemap werden geprüft; bereits
    erzeugte Mirror-/Derivat-/Versionsdateien im Output werden nicht geprüft. Liegt der
    Output in einem cloud-synchronisierten Ordner, ist das eine dokumentierte Grenze.
  - **Kein Move/Delete im Worker:** Im `--only-file`-Modus löscht der Konvertierungs-Worker
    keine Artefakte: Dort liegt das LibreOffice-Profil in beiden DOC-Zweigen und das
    DOC-Short-Path-Staging (Quellkopie `source.doc`, gestagtes Derivat) nur im
    Short-Path-Zweig — jeweils im kurzen, eindeutigen Laufverzeichnis
    `<workspace>/data/ca-doc/<run-id>` (kanonische Data Zone) — und bleibt liegen; ein
    fehlgeschlagenes OCR-/Derivat-Artefakt bleibt an seinem Pfad.
    Unser Code legt im `--only-file`-Pfad kein temporäres Verzeichnis außerhalb der Data
    Zones an; die OCR-Fähigkeitsprobe läuft **nur im Vollscan**. Externe Programme
    (LibreOffice, OCRmyPDF, Tesseract) verwalten ihre eigenen internen Temp-Dateien selbst.
    Die Profil-URI wird als reiner `file://`-URI gebildet (ohne Windows-Extended-Prefix,
    Leerzeichen percent-kodiert, UNC als `file://server/share/…`), damit der Konverter nicht
    auf ein unauflösbares Profil wartet. Das kurze Laufverzeichnis hält die URI bei
    höchstens 120 Zeichen (`<= 120`); ist der Workspace-Pfad zu tief, endet die Konvertierung
    fail-closed als `conversion_required` (statt eines Konverter-Absturzes), und es wird
    nichts gelöscht. Die Windows-Vorabprüfung `>= 240` Zeichen (geplanter Quell- **oder**
    Derivatpfad) wählt den Short-Path-Zweig initial; auf POSIX ist sie immer `False`.
    Zusätzlich löst ein eindeutiger Pfadlängenfehler von LibreOffice im direkten Aufruf
    einmalig denselben Short-Staging-Retry aus — auch unterhalb von 240 und auf POSIX. In
    diesem Zweig kopiert der Konverter die Quelle als `source.doc` und konvertiert die
    Kopie; der direkte Pfad übergibt die Cloud-Quelle ohne Kopie an LibreOffice. Auf POSIX
    werden Separatoren nicht normalisiert; ein Backslash im Dateinamen bleibt Namenszeichen
    (percent-kodiert als `%5C`). OCR schreibt das Derivat direkt (kein `os.replace(x, x)`);
    die Pfadgleichheit wird nach Entfernen des Windows-Extended-Prefix geprüft. Der
    Vollscan ist davon getrennt: Er nutzt für Short-Staging und LibreOffice-Profil
    temporäre Verzeichnisse und räumt sie auf; der Word-COM-Pfad hat kein
    LibreOffice-Profil.
  - **Trust-Boundary:** Same-User-Manipulation (z. B. Hardlink-Restore) liegt außerhalb des
    kooperativen Vertrags; es gibt keine Identitätsgarantie.

<a id="retention-policy"></a>
## Retention- und Quarantäne-Policy für versionierte Ziele (Issue #97)

Diese Policy gilt für die von `--only-file` erzeugten Versionsverzeichnisse unter
`<output_dir>/_versions/`. Sie ist **rein lesend und nachgelagert**: `--only-file`
selbst behält den #22-Vertrag unverändert (kein Cleanup, keine physische Quarantäne,
kein Move/Delete). Der Audit ist die nicht-destruktive Bereinigungsstufe: er markiert
nur und führt nichts aus. Er ändert keine Datei, kein Verzeichnis, kein Journal und
keine Filemap und ist kein Bestandteil eines Konvertierungs- oder Sync-Laufs. Das
#22-Envelope-Feld `retained_version` bleibt unverändert und ist **keine** Audit-Klasse.

**Klassifikation (Policy `cloud-atlas-retention-v1`):**

| Klasse | Bedingung | Bedeutung |
| :--- | :--- | :--- |
| `active` | Versionsverzeichnis wird von `markdown_mirror` oder `derivative.path` **derselben Ziel-Filemap** referenziert | aktive, von dieser Filemap sichtbare Version; bleibt unangetastet und wird nie Kandidat |
| `retained` | nicht aktiv und (unter den neuesten **2** inaktiven Versionen je Quell-Key **oder** höchstens **90 Tage** alt) | innerhalb der dokumentierten Aufbewahrungsempfehlung |
| `quarantine_candidate` | nicht aktiv und (älter als **365 Tage** oder sowohl außerhalb der neuesten 2 inaktiven Versionen als auch älter als 90 Tage) | **logische** Quarantäne-Markierung für die Prüfung durch einen Operator; keine physische Quarantäne |

**Vorrang der 365-Tage-Regel:** Die absolute Altersgrenze hat Vorrang vor der
Count-/90-Tage-Aufbewahrung. Eine inaktive Version, die älter als 365 Tage ist, ist
`quarantine_candidate`, **auch wenn sie zu den neuesten zwei inaktiven Versionen gehört
oder jünger als 90 Tage wäre**; die neuesten zwei/90 Tage können eine >365-Tage-Version
nicht retten. Umgekehrt bleibt eine aktive Version immer `active`.

Das Alter wird **ungerundet** aus der **mtime des Versionsverzeichnisses** (UTC)
berechnet; nur das Anzeigefeld `age_days` ist auf drei Nachkommastellen gerundet. Die
Klassifikation ist ein Lesesnapshot und keine Garantie gegen nachträgliche
mtime-Manipulation. Filemap-Referenzen werden **nur auf Windows** mit
Windows-Pfadalias verglichen (case-insensitiv, abschließende Punkte/Leerzeichen je
Komponente ignoriert). Auf case-sensitiven Plattformen werden unterschiedliche
Schreibweisen **nicht** gleichgesetzt; eine nicht exakt auflösbare Referenz bleibt
unaufgelöst und wird nicht als `active` behauptet. Das Quell-Key-Format selbst wird
unabhängig von Groß-/Kleinschreibung validiert (ein großgeschriebener Key bleibt
zulässig), die Pfadidentität folgt aber den Plattformregeln. Zusätzlich werden unerwartete
Einträge unter `_versions/` (fremder Quell-Key, Dateien statt
Versionsverzeichnissen, nicht auflösbare Layouts) als `quarantine_candidate` mit
`unexpected_layout` gemeldet. Versionsverzeichnisse mit Symlink/Junction oder mit
Links im Inhalt werden nicht verfolgt und ebenfalls als Kandidat
(`unsafe_version_directory`) geführt. Ein **referenziertes** Link-/Junction-Run bleibt
jedoch `active` und wird nie traversiert; nur nicht referenzierte Links sind Kandidaten.
Cloud-Platzhalter in Quell-Key-, Run- oder Inhaltsverzeichnissen werden ebenfalls nie
traversiert: betroffene nicht-aktive Versionen werden `cloud_placeholder_*`-Kandidaten,
eine referenzierte aktive Version bleibt `active` (mit `unsafe: true`). Wird ein
Quell-Key-Verzeichnis selbst unlesbar (Link, Platzhalter, Datei/unerwartetes Layout),
aber eine aktive Referenz zeigt in diesen Key, wird der Key als `unresolved` mit
`potentially_active: true` geführt und **nicht** als Kandidat markiert; die aktiven
Referenzen erscheinen unter `references.unresolved` und in der menschlichen
Zusammenfassung. Ein Link oder Platzhalter auf dem Version-Root selbst bricht den
Audit fail-closed ab.

**Filemap-Zugehörigkeit:** Die Ziel-Filemap muss ein `output_dir` deklarieren, das zum
auditierten Output passt, und wird über den Workspace-Katalog (`projects.json` /
`topics.json`, inkl. Subtopics) an `output_json` + `output_dir` gebunden. Dabei gelten
die etablierten Aliasfelder `filemap_json`/`cloud_mirror_dir` und die synthetisierten
Default-Pfade für Projekte/Topics. Nur bei genau einem Katalogtreffer **und ohne
jeden Katalog-Lese-/Parsefehler** ist `identity.status: "verified"` und die
Klassifikation autoritativ. Ein Fehler in irgendeinem Katalog, eine nicht
kataloggebundene oder eine mehrdeutige Filemap ergibt
`identity.status: "unverified"`/`"ambiguous"`, setzt
`classification_authoritative: false` und führt Kandidaten nur als nicht-autoritative
Prüfhinweise; sie wird nicht als autoritative Zielidentität ausgegeben. Eine
Legacy-Filemap ohne `output_dir` wird **fail-closed** abgewiesen, weil ihre
Zugehörigkeit nicht bewiesen werden kann. Output, Filemap und jeder Katalogpfad
werden **komponentenweise vor `realpath`/`scandir`/`open`** geprüft. Ein Link,
Junction oder Cloud-Platzhalter in einem Output-/Filemap-Vorfahren **bricht den
Audit fail-closed ab**. Beim Katalogpfad verhindert derselbe Guard nur das Lesen:
der Audit läuft weiter, die Identität wird `unverified` und die Klassifikation
nicht autoritativ; ein externes Katalogziel wird dabei nie traversiert.

**Quarantäne-Bereich:** `<output_dir>/_quarantine/` ist als reservierter Namensraum
dokumentiert, wird von diesem Audit aber **weder angelegt noch beschrieben oder
gelesen**. Es gibt keine automatische Verschiebung dorthin. Ein manuelles Verschieben
oder Löschen ist **nicht Teil des Produktvertrags**: Es kann Filemap-Verweise,
Recovery-Zustände und fremde Konsumenten brechen; Rückholung/Rollback und
Fremdreferenz-Schutz werden nicht zugesichert.

**Journale:** `<output_dir>/.only-file-journal/` ist kein Retentionsobjekt. Journale
und Commit-Temps werden nie klassifiziert, archiviert, umbenannt oder gelöscht; der
Audit meldet sie nur als `journal_not_managed`. Ein unklares Journal blockiert den
nächsten `--only-file`-Lauf weiterhin fail-closed (Abschnitt 8).

**Fremdreferenzen und Grenzen:** Der Audit liest ausschließlich die angegebene
Ziel-Filemap, den Version-Root, die Journal-Zusammenfassung und die
Workspace-Kataloge `memory/references/projects/projects.json` sowie
`memory/references/topics/topics.json` (nur zur Identitätsbindung). Andere Filemaps,
Konsumenten und manuelle Verweise werden nicht ermittelt. Deshalb ist **kein**
Eintrag `safe_to_delete` oder `safe_to_move`; jeder Eintrag trägt
`foreign_reference_risk: "unknown"` und `action: "none"`. Die Schwellen sind
Empfehlungen, **keine harte Speicherobergrenze**: Der Version-Root kann weiter
wachsen; die Bytes werden nur berichtet.

**Vollscan-Grenze (unverändert):** Ein regulärer Vollscan kennt den Version-Root
nicht, reserviert ihn nicht und kann versionierte Quellen erneut konvertieren sowie
versionierte Mirror-Dateien als Waisen entfernen (Abschnitt 8, `effects.md` §5). Der
Retention-Audit repariert das nicht und schützt keine Version vor einem Vollscan.
Ein Storage, dessen Versionen erhalten bleiben sollen, darf nicht zusätzlich
vollgescannt werden.

**Aufruf (nur lesend, ohne Lock):**

```bash
python .agents/skills/cloud-atlas/scripts/retention_audit.py \
  --workspace-root <workspace> \
  --output-dir memory/cloud/topics/<topic> \
  --filemap memory/cloud/topics/<topic>/filemap.json \
  --json
```

`--now <RFC-3339>` erlaubt einen reproduzierbaren Stichtag. Der Audit ist ein
Snapshots lesender Vorgang; parallele Schreiber können das Ergebnis veralten lassen.
Er liefert einen kanonischen Envelope mit `data.retention` (Policy, Zähler, Bytes,
Journale, Einträge). Exit 0 bedeutet „Bericht erstellt“ (auch mit Kandidaten), Exit 2
einen Argumentfehler und Exit 1 ein nicht sicher lesbares Ziel (`phase: retention`).
Ein `quarantine_candidate` ist eine Prüfempfehlung, keine Löschfreigabe.

# Konfiguration, `cloud_sync`-Schema & Verzeichnisausschlüsse (`cloud-atlas`)

Die Synchronisationsparameter werden kanonisch im globalen Katalog des Workspaces gepflegt:
* Für Projekte in: `memory/references/projects/projects.json` (ID-basiert)
* Für Topics in: `memory/references/topics/topics.json` (ID-basiert)

Schema-Dateien und Curation-Overlay:
* Container-Schema für `filemap.json`: [`filemap.schema.json`](filemap.schema.json) und [`filemap-schema.md`](filemap-schema.md)
* Tracked Curation Overlay: [`filemap-curation.schema.json`](filemap-curation.schema.json) und [`filemap-curation.md`](filemap-curation.md)

## Workspace-Anbindung der Cloud-Speicher

Cloud-Speicher sollen im Agent-Workspace als Link oder Junction unter `data/cloud/` eingebunden werden. Verwende dafür einen stabilen, sprechenden Namen nach dem Muster `data/cloud/<speicher-name>/`; der Name soll Herkunft oder Zweck des Speichers klar erkennen lassen.

Die konkrete technische Einrichtung des Links bzw. der Junction erfolgt im Workspace-Bootstrap oder durch die zuständige lokale Administration. `cloud_sync.scan_dir` verweist anschließend ausschließlich mit einem relativen Workspace-Pfad auf den eingebundenen Speicher. Lokale Markdown-Spiegelungen und Zwischenderivate gehören nie in die verlinkte Cloud-Ablage, sondern in den konfigurierten lokalen `output_dir`.

> [!IMPORTANT]
> **.gitignore-Pflicht**: Das Verzeichnis `data/cloud/` (wo die Cloud-Junctions bzw. Symlinks liegen) muss zwingend sofort in die `.gitignore` des Ziel-Workspaces aufgenommen werden (`data/cloud/`), um zu verhindern, dass externe Cloud-Dateien oder Junction-Inhalte versehentlich in Git gestaged oder versioniert werden.
>
> **Schutz der Cloud-Originale**: Originale im Cloud-Verzeichnis (`data/cloud/...`) bleiben grundsätzlich unverändert. Die einzige Ausnahme ist die explizite Policy `enrich_source`: Sie darf ein beschreibbares, sicher als unsigniert geprüftes PDF atomar ersetzen, wenn eine Rückholung/Versionierung möglich ist; Vorher-/Nachher-Hash und Policy werden in der Provenienz festgehalten. Alle anderen Derivate bleiben strikt lokal unter `memory/cloud/.../_derivatives/`.

## Das `cloud_sync`-Schema

Jedes Projekt oder Thema kann beliebig viele Cloud-Speicher besitzen. Der Eintrag `cloud_sync` muss **immer** ein Dictionary von Speicher-Konfigurationen sein (auch bei nur einem Speicher, z. B. mit der ID `"default"` oder `"meshe-teams"`):

```json
"cloud_sync": {
  "<storage_id>": {
    "scan_dir": "Relative path to cloud directory junction (e.g. data/cloud/MESHE)",
    "output_json": "Relative path to output filemap.json (e.g. memory/cloud/projects/meshe/filemap.json)",
    "output_md": "Relative path to output filemap.md (e.g. memory/cloud/projects/meshe/filemap.md)",
    "output_dir": "Relative path to local markdown mirror directory (e.g. memory/cloud/projects/meshe/default oder memory/cloud/topics/<slug>/<storage_id>)",
    "curation_json": "Optional relative path to the tracked filemap curation overlay",
    "exclude_dirs": ["Specialized Area", "Archive/Private"],
    "last_synced_at": "Automated timestamp of last successful sync (e.g. 2026-08-05 21:09:12)"
  }
}
```

> [!IMPORTANT]
> **Disjunkte `output_dir`-Pfade im Full-Sync (Issue #122):** Mehrere Storages innerhalb desselben Projekt-, Topic- oder Subtopic-Scopes müssen im Full-Sync zwingend disjunkte `output_dir`-Verzeichnisse verwenden (keine identischen und keine verschachtelten Parent/Child-Pfade). `convert_cloud_docs.py` prüft dies über `validate_non_overlapping_output_dirs` vor jeder Verzeichniserstellung, Konvertierung oder Orphan-Bereinigung (inklusive `--storage-id`-Einzelaufrufen gegen Geschwister-Storages und CLI-`--output-dir`-Overrides) und bricht bei Überlappung mit einem `config`-Fehler ab. `--only-file` führt keine Orphan-Bereinigung aus und bleibt davon ausgenommen.

## Subtopic-Synchronisation (`--topic-id <id> --subtopic-id <subtopic_id>`)

`--subtopic-id` ist nur zusammen mit `--topic-id` zulässig. Der Lauf verwendet
ausschließlich den exakt einmal vorhandenen aktiven (oder Legacy-statuslosen)
`topics[].subtopics[]`-Eintrag und dessen `cloud_sync`; er fällt niemals auf
Parent-Topic-Speicher oder abgeleitete Standardpfade zurück. Inaktive, unbekannte
oder doppelte Subtopics sowie fehlendes `cloud_sync` brechen fail-closed ab.
`--storage-id` begrenzt dabei nur die deklarierte Subtopic-Storage-ID. Konverter,
Filemap und Orchestrator geben das Ziel als `kind: subtopic`, `topic_id` und
`subtopic_id` im JSON-Envelope aus; `last_synced_at` wird ausschließlich im
verwendeten verschachtelten Storage aktualisiert. Bei einem Subtopic-Lauf sind
direkte Pfad-Overrides des Konverters (`--cloud-dir`, `--output-dir`,
`--filemap-json`) und der Filemap (`--scan-dir`, `--output-json`,
`--output-md`) unzulässig: Die Pfade stammen ausschließlich aus dem
verschachtelten `cloud_sync`-Eintrag. `--project-title` ist weiterhin nur ein
Anzeige-Label.

<a id="exclude-dirs"></a>
## Verzeichnisausschlüsse pro Storage (`exclude_dirs`, Issue #2)

Das optionale Array gilt identisch für Projekte, Topics und explizite
Subtopic-Storages. Jeder Eintrag ist ein **literaler Verzeichnispfad relativ zu
`scan_dir`**. Beispiel: Ein breiter Storage mit `scan_dir: "data/cloud/shared"`
und `exclude_dirs: ["Specialized Area"]` lässt diesen Teilbaum aus. Ein zweiter
Storage darf `data/cloud/shared/Specialized Area` mit **eigenem, getrenntem
`output_dir` und eigenen Filemaps** registrieren. Keine automatische Neuzuordnung.

- Fehlendes Feld oder `[]`: bisheriger vollständiger Scan.
- `/` und `\` sind Separatoren; `.`-Segmente, doppelte Separatoren und abschließende
  Separatoren werden normalisiert. Leerzeichen in Namen bleiben erhalten.
- Komponentenvergleich ist auf allen Plattformen case-insensitive: `Area`
  schließt `area/Nested` aus, aber nicht `Area Extra`. Ein File namens `Area`
  bleibt erfasst. Glob-Zeichen werden nicht interpretiert.
- Leere Einträge, ein Root-Ausschluss (`.`), absolute Pfade, Laufwerkspfade,
  NUL und jedes `..`-Segment sind ungültig. Fehler stoppen vor dem ersten Write.
- Doppelte und durch Eltern bereits abgedeckte Ausschlüsse werden reduziert;
  beide Scanner beschneiden die Traversierung **vor** Hashing oder Konvertierung.
- `filemap.json.exclude_dirs`, die lesbare Filemap und die Storage-Ergebnisse
  enthalten die effektiven Ausschlüsse. Legacy-Filemaps ohne Feld bedeuten `[]`.

**Änderungen & Cleanup:** Neu ausgeschlossene Quellen verschwinden aus dem
Inventar, aber bestehende Mirrors und Derivate werden **nicht gelöscht** und
nicht über Hash-Matches für andere Quellen wiederverwendet. Solange Ausschlüsse
aktiv sind, bereinigt der Konverter nur zuvor inventarisierte Artefakte von
weiterhin im Scope liegenden Quellen; unbekannte Artefakte und leere Verzeichnisse
bleiben konservativ erhalten, auch bei wiederholten Läufen. Solche zurückbehaltenen
Dateien sind kein aktives Inventar. Ihre Entfernung braucht eine separate,
geprüfte Bereinigung. Ohne Ausschlüsse bleibt das bisherige Cleanup erhalten.
Zurückbehaltene und nicht zuordenbare Artefaktpfade sind auch für die Zielplanung
reserviert: Kollidiert ein neuer Mirror oder ein Derivat damit, stoppt der Lauf
vor dem Write bzw. der Inventarübernahme mit `mirror-plan`, statt Alt-Artefakte
zu überschreiben. Das gilt auch nach Entfernung ihres alten Filemap-Eintrags.
Die Ausschlussfunktion verändert oder löscht keine Cloud-Originale; die bestehende,
explizite OCR-Policy `enrich_source` bleibt auf **eingeschlossene** Quellen beschränkt.

## Manifest- und Metadaten-Verknüpfung in `filemap.json`

Jede Datei wird mit kryptografischem SHA-256 Hash und detailliertem Status erfasst. Bei `.doc`-Dateien sowie bildbasierten PDFs mit OCR-Derivaten werden Original, Derivat und Konvertierungsmethode eindeutig verknüpft:

```json
{
  "files": {
    "data/cloud/MESHE/Vertrag_v2.doc": {
      "version": "2",
      "mtime": "2026-08-28 10:15:00",
      "size": "45.2 KB",
      "sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
      "description": "Hauptvertrag",
      "markdown_mirror": "memory/cloud/projects/meshe/Vertrag_v2.md",
      "conversion_status": "converted",
      "derivative": {
        "path": "memory/cloud/projects/meshe/_derivatives/Vertrag_v2.docx",
        "sha256": "ca978112ca1bbdcafac231b39a23dc4da786081cd1e14eed6e27e6a405870dbd",
        "format": "docx",
        "conversion_method": "libreoffice-headless",
        "converted_at": "2026-08-28 11:00:00",
        "potential_quality_loss": "Konvertierung von binärem .doc (Word 97-2003) über libreoffice-headless nach .docx. Formatierungen, Makros oder eingebettete OLE-Objekte können vom Original abweichen."
      }
    },
    "data/cloud/MESHE/Scan_Rechnung.pdf": {
      "version": "N/A",
      "mtime": "2026-08-29 14:20:00",
      "size": "320.5 KB",
      "sha256": "a1b2c3d4e5f67890123456789abcdef0123456789abcdef0123456789abcdef0",
      "description": "Eingescannte Rechnung",
      "markdown_mirror": "memory/cloud/projects/meshe/Scan_Rechnung.md",
      "conversion_status": "converted",
      "ocr_applied": true,
      "ocr_policy": "local_derivative",
      "derivative": {
        "path": "memory/cloud/projects/meshe/_derivatives/Scan_Rechnung.pdf",
        "sha256": "b2c3d4e5f6a17890123456789abcdef0123456789abcdef0123456789abcdef1",
        "format": "pdf",
        "conversion_method": "ocrmypdf-derivative",
        "converted_at": "2026-08-29 14:22:00",
        "potential_quality_loss": "OCR-Textebene in durchsuchbarem PDF-Derivat erzeugt. Bei kritischen Auswertungen (Zahlen, Namen, Beträge) bitte im Original-PDF gegenchecken."
      }
    },
    "data/cloud/MESHE/Archiv_Unkonvertiert.doc": {
      "version": "N/A",
      "mtime": "2026-08-20 09:00:00",
      "size": "120.0 KB",
      "sha256": "f2ca1bb6c7e907d06dafe4687e579fce76b37e4e93b7605022da52e6ccc26fd2",
      "description": "-",
      "conversion_status": "conversion_required",
      "conversion_error": "No suitable converter found (LibreOffice or Microsoft Word required for .doc conversion)"
    }
  }
}
```

## Pflicht bei Integration in Agent-Workspaces (Vorlage für Ziel-`AGENTS.md`)

```markdown
### Hybrid-Modell für Cloud-Filemaps (`cloud-atlas`)

Um Dateiverteilungen in den Cloud-Speichern sauber zu dokumentieren, nutzt dieser Workspace das `cloud-atlas`-Modell:
* **Tracked Curation & abgeleitete View**: Ist `memory/cloud/` gitignoriert, ist die im Storage deklarierte, getrackte `curation_json` das SSOT für manuelle Beschreibungen und Zusatzfelder. `filemap.json` bleibt lokaler, abgeleiteter Zustand mit aktuellen Scanner-/Konvertierungsdaten. Ohne Overlay bleibt das bestehende kompatible Verhalten aktiv.
* **Lokale Spiegelung & Derivate**: Konvertierte Markdown-Kopien liegen lokal unter `memory/cloud/` (niemals direkt im Cloud-Speicher). `.doc`-Derivate werden isoliert unter `memory/cloud/.../_derivatives/` abgelegt.
* **.gitignore-Schutz**: Das Verzeichnis `data/cloud/` für Cloud-Junctions wird zwingend in `.gitignore` eingetragen (`data/cloud/`).
* **Automatisierung (24h-Regel, Cleanups & Fallbacks)**: Die Prüfung auf Dateiversionen, Neukonvertierungen bei Quelländerungen, die task-gebundene Zeitstempel-Kontrolle (`last_synced_at` >6h/12h bei Cloud-Zugriff) und die Bereinigung verwaister Dateien erfolgen über den Skill **`cloud-atlas`**.
* **Ausführliche Regeln**: Alle prozeduralen Abläufe und CLI-Aufrufe sind dokumentiert in [.agents/skills/office-intelligence/skills/cloud-atlas/SKILL.md](.agents/skills/office-intelligence/skills/cloud-atlas/SKILL.md).
```

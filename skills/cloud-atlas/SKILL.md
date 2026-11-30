---
name: cloud-atlas
description: "Synchronisiert und kartografiert Projekt-, Topic- und Subtopic-bezogene Cloud-Verzeichnisse in das lokale Workspace-Memory (Konvertierung inkl. kontrollierter .doc-/OCR-/AcroForm-Unterstützung, Filemaps, --only-file-Einzeldatei-Modus und Retention-Audit)"
---

# cloud-atlas — Synchronisation und Kartografie von Cloud-Speichern

## Quick-Start & CLI-Index

Skripte im Skill (`skills/cloud-atlas/scripts/`):
- **Orchestrator:** [`scripts/sync_project_cloud.py`](scripts/sync_project_cloud.py)
- **Konvertierung:** [`scripts/convert_cloud_docs.py`](scripts/convert_cloud_docs.py)
- **Filemap-Generator:** [`scripts/gen_filemap.py`](scripts/gen_filemap.py)
- **Retention-Audit (read-only, ohne Lock):** [`scripts/retention_audit.py`](scripts/retention_audit.py)

| Aufgabe | Standard-Aufruf (relativ zum Konsumenten-Workspace) |
| :--- | :--- |
| Projekt synchronisieren | `python .agents/skills/cloud-atlas/scripts/sync_project_cloud.py --project-id <id>` |
| Topic synchronisieren | `python .agents/skills/cloud-atlas/scripts/sync_project_cloud.py --topic-id <id>` |
| Subtopic synchronisieren | `python .agents/skills/cloud-atlas/scripts/sync_project_cloud.py --topic-id <id> --subtopic-id <sub_id>` |
| Einzelnen Storage / Force | `sync_project_cloud.py --project-id <id> --storage-id <sid> [--force] [--file-timeout 120 --jobs 4]` |
| OCR-Policy steuern | `convert_cloud_docs.py --project-id <id> --ocr-policy {local_derivative,enrich_source,disabled}` |
| Einzeldatei (`--only-file`) | `convert_cloud_docs.py --topic-id <id> --only-file data/cloud/<ORDNER>/<Pfad>/datei.pdf --json` |
| Retention-Audit (read-only) | `retention_audit.py --workspace-root <ws> --output-dir memory/cloud/topics/<topic> --filemap .../filemap.json --json` |

- **`--json`-Ausgabe:** `stdout` liefert ausschließlich den abschließenden kanonischen JSON-Envelope; laufender Fortschritt und Diagnostik laufen über `stderr`.

## Zweck, Sicherheitsgrenzen & Lock-Vorbedingung

`cloud-atlas` spiegelt Cloud-Junctions (`data/cloud/<speicher>/`, Pflicht in `.gitignore`) in lokale Markdown-Mirrors (`memory/cloud/`) samt `filemap.json`/`filemap.md` und optionalem Curation-Overlay.

- **Schutz der Cloud-Originale:** Originale unter `data/cloud/...` bleiben grundsätzlich unverändert; Derivate liegen lokal unter `_derivatives/`. Einzige Ausnahme ist explizites `--ocr-policy enrich_source` bei beschreibbarem, sicher unsigniertem PDF und verfügbarer Rückholung/Versionierung (atomares `os.replace()`).
- **Workspace-Lock-Vorbedingung:** `sync_project_cloud.py`, `convert_cloud_docs.py` und `gen_filemap.py` mutieren nur mit aktiver `workspace-lock`-Lease des ausführenden Harnesses über `workspace-lock/scripts/workspace_lock_guard.py` (`require_workspace_lock()`). Ein aktiver fremder Lock stoppt; einen lockfreien Legacy-Modus gibt es nicht (`retention_audit.py` arbeitet rein lesend ohne Lock).
- **Mail-Dossier-Preflight:** Ein `mail-desk`-`cloud_atlas_preflight` (`pending_review` / `not_configured`) autorisiert keinen Sync; `cloud-atlas` prüft `cloud_sync`, Lock und Human Gate selbst.

## Optionale Abhängigkeiten & Kernregeln (Kurzfassung)

Der Bundle-Kern benötigt **keine** Konvertierungspakete; optionale Konvertierungs-/OCR-Tools werden nur bei Bedarf im Konsumenten installiert:

```bash
python -m pip install -r .agents/skills/cloud-atlas/requirements-conversion.txt
```

- **Degraded State (`ConversionRequired`):** Fehlt eine optionale Fähigkeit (`markitdown`, `ocrmypdf`, Ghostscript, Tesseract `-l deu` / hOCR, LibreOffice/`soffice` oder Word COM für `.doc`), bleibt der Scan deterministisch: die Datei wird als `conversion_status: "conversion_required"` katalogisiert, der `--json`-Envelope meldet `state: "ConversionRequired"` mit `error.requirements`.
- **AcroForm-Extraktion (PyMuPDF):** Optional über `pymupdf` (Fallback `fitz`) rein lesend als Tabelle am Mirror + `form_fields` in `filemap.json`; fehlt PyMuPDF, bleibt der Lauf erfolgreich.
- **Digitale & signierte PDFs:** Kurze Digital-PDFs und getaggte PDFs werden vor OCR-Mutation geschützt; digital signierte PDFs werden **niemals in-place mutiert** (`conversion_required` bei `enrich_source`).
- **Mirror-Kollisionen & 24h-Regel:** Kollidierende Mirror-Ziele weichen deterministisch auf `relative/original.ext.md` aus; Spiegel älter als 24h prüfen `mtime` und `original_sha256` vor Neukonvertierung.
- **Einzeldatei-Modus (`--only-file`) & Retention:** Schreibt genau einen Eintrag per Rohtext-Spleiß in eine bestehende `filemap.json` unter `<output_dir>/_versions/` (kein Vollscan, kein Orphan-Cleanup, eigenes `.only-file-journal/`); `retention_audit.py` klassifiziert Versionen rein lesend (`active`, `retained`, `quarantine_candidate`).

## Detailreferenzen (Progressive Disclosure)

| Thema / Aufgabe | Referenzdatei |
| :--- | :--- |
| `cloud_sync`-Schema, `data/cloud/`-Anbindung, Subtopics, `exclude_dirs`, `filemap.json`-Beispiel & `AGENTS.md`-Vorlage | [`references/storage-schema-and-exclusions.md`](references/storage-schema-and-exclusions.md) |
| Konvertierung, `.doc`/OCR-Preflight, PyMuPDF-AcroForm, Mirror-Kollisionen, Frontmatter-Beispiele & 24h-Regel | [`references/conversion-and-ocr.md`](references/conversion-and-ocr.md) |
| Einzeldatei-Modus (`--only-file`), Journal/Recovery, OS-Locks & Retention-Policy (`retention_audit.py`) | [`references/only-file-and-retention.md`](references/only-file-and-retention.md) |
| Filemap-Schema & JSON-Schema | [`references/filemap-schema.md`](references/filemap-schema.md), [`references/filemap.schema.json`](references/filemap.schema.json) |
| Tracked Curation Overlay & Schema | [`references/filemap-curation.md`](references/filemap-curation.md), [`references/filemap-curation.schema.json`](references/filemap-curation.schema.json) |

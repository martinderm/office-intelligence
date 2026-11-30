# Konvertierung, OCR, AcroForm & Operative Arbeitsregeln (`cloud-atlas`)

## Dokumenten-Konvertierung, Mirror-Kollisionen & Cleanup

1. **Standard-Dateitypen & eingebettete Bildverweise**:
   - Scannt Standard-Dateitypen (`.pdf`, `.docx`, `.xlsx`, `.pptx`) und konvertiert sie mittels `markitdown` in lokale Markdown-Mirrors.
   - **Nicht materialisierte Bildverweise:** Gibt MarkItDown für ein eingebettetes Bild nur einen lokalen relativen Verweis aus, dessen Asset beim Mirror fehlt, wird genau dieser Verweis als nicht klickbarer Provenienzmarker mit Alttext und ursprünglichem Ziel gespeichert. Bestehende Bilddateien sowie normale Markdown-Links, URI-Links und Anker bleiben unverändert.
2. **Kontrollierte `.doc`-Unterstützung (Word 97–2003)**:
   - Binäre Legacy-`.doc`-Dateien werden in einem kontrollierten 2-Stufen-Verfahren über LibreOffice (`soffice`) oder Word COM in ein separates `.docx`-Derivat unter `_derivatives/` konvertiert und daraus der Markdown-Spiegel erzeugt. Bei überlangen Windows-Pfaden (oder einer eindeutigen LibreOffice-Pfadlängenmeldung) nutzt der Konverter automatisch eine isolierte Kurzpfad-Kopie und promotet nur das geprüfte Derivat atomar; die Cloud-Quelle bleibt unverändert.
3. **Orphaned Cleanups & `mirror_stale`**:
   - Bereinigt automatisch verwaiste Markdown-Spiegelungen und Derivate unter `_derivatives/` (wenn das Original in der Cloud gelöscht wurde) sowie leere Zwischenverzeichnisse. Schlägt die Konvertierung einer weiterhin inventarisierten Quelle fehl (`conversion_required` oder `failed`), bleiben ihr Mirror und ihr Derivat erhalten; ein nicht mehr zum aktuellen Quellhash passender Mirror wird im Filemap-Eintrag mit `mirror_stale: true` markiert statt als aktuell ausgegeben.
4. **Mirror-Zielkollisionen**:
   - Vor jedem Write planen Konverter und Filemap-Generator dieselben Mirror-Ziele und prüfen sie fail-closed auf Output-Zone und case-insensitive Eindeutigkeit. Quellen, deren bisheriger Pfad `relative/stem.md` innerhalb desselben Storage-Scans kollidieren wäre, erhalten ausnahmslos `relative/original.ext.md`; nicht kollidierende Quellen behalten ihren bisherigen Pfad. Ein vorhandener expliziter Custom-Mirror bleibt nur innerhalb der Output-Zone und ohne Zielkollision erhalten. Derivate und OCR-Ziele bleiben unverändert.

## Optionale Konvertierungs- und OCR-Voraussetzungen

Der Office-Intelligence-Router und alle Nicht-Cloud-Desks benötigen **keine**
Konvertierungspakete. Dokumentkonvertierung ist eine optionale Cloud-Atlas-Funktion;
sie wird bewusst nur bei Bedarf installiert:

```bash
python -m pip install -r .agents/skills/cloud-atlas/requirements-conversion.txt
```

`requirements-conversion.txt` enthält `markitdown` (Python-Bibliothek; alternativ
kann ein kompatibles `markitdown`-CLI im `PATH` bereitstehen), `ocrmypdf` (stellt
das `ocrmypdf`-CLI bereit) und `pymupdf` (rein lesende AcroForm-Extraktion, siehe
unten). Für OCR müssen zusätzlich hostseitig **Ghostscript** sowie
**Tesseract** mit den benötigten Sprachdaten verfügbar sein; der aktuelle Aufruf nutzt
`-l deu` und benötigt deshalb insbesondere das deutsche Tesseract-Sprachpaket. Diese
Systemvoraussetzungen werden weder vom Bundle noch von der Python-Requirements-Datei
installiert. Für Legacy-`.doc` ist außerdem LibreOffice (`soffice`, bevorzugt) oder
unter Windows Microsoft Word mit PowerShell-COM erforderlich.

Vor einem tatsächlich benötigten OCR-Batch prüft Cloud Atlas einmalig die reale
Runtime: OCRmyPDF, Tesseract, die Sprache `deu` und einen disposablen hOCR-Probeaufruf
gegen den konfigurierten tessdata-Baum. Digitale oder mit `--no-ocr` ausgeschlossene
PDFs lösen diesen Preflight nicht aus. Fehlt eine dieser optionalen Fähigkeiten,
bleibt der Scan deterministisch: Das Original wird katalogisiert mit
`conversion_status: "conversion_required"`, andere Dateien und weitere Storages laufen
weiter, und es wird kein freier Installationsbefehl ausgegeben. Im `--json`-Envelope ist
dies ein nicht-erfolgreicher Zustand `state: "ConversionRequired"` mit
`error.type: "ConversionRequired"` und maschinell lesbaren `error.requirements`
(jeweils `storage_id`, `source`, `capability`, `message`; bei OCR insbesondere
`tesseract_deu` oder `tesseract_hocr`). Der Aufrufer entscheidet anschließend
ausdrücklich, ob er die optionale Funktion bereitstellt oder die Datei unverändert
katalogisiert lässt.

## PDF-Formularfelder (AcroForm) — optionaler Capability-Vertrag

MarkItDown liest gefüllte AcroForm-Widget-Werte nicht mit. Cloud Atlas ergänzt sie
deshalb rein lesend über **PyMuPDF** (`import pymupdf`, mit Fallback auf den
Legacy-Alias `import fitz`) als Abschnitt „Formularfelder (ausgefüllt)“
(Tabelle Seite/Feld/Typ/Wert) am Mirror. PyMuPDF ist **optional**: fehlt es oder
lässt es sich nicht importieren, bleibt der Mirror unverändert und der Lauf gilt
weiterhin als erfolgreich (kein `conversion_required`). Jede Extraktion liefert einen
begrenzten Status:

* `complete` — alle Widgets ohne Lesefehler gelesen, mindestens ein gefülltes Feld;
* `no_fields` — Dokument geöffnet, aber kein gefülltes Feld;
* `partial` — einzelne Seiten/Widgets unlesbar, Feld-/Warnungs-/Text-/Name-/Typlimits erreicht;
* `dependency_missing` — `pymupdf`/`fitz` fehlt oder ist nicht importierbar (auch Nicht-`ImportError`);
* `error` — PDF nicht öffnbar oder Dokument-Iteration ohne gelesene Felder abgebrochen
  (wird **nicht** als leere Extraktion dargestellt); mit bereits gelesenen Feldern ⇒ `partial`.

Alle Widget-Metadaten (`field_value`/`field_name`/`field_type_string`), die lazy
Widget-Iteration (`page.widgets()`) und die lazy Dokument-Iteration sind einzeln
guardiert: ein defektes Widget wird zu einer begrenzten Warnung, gute Felder bleiben
erhalten, das Dokument-Handle wird immer geschlossen.

Der Status wird zusammen mit `count`, `tool`/`tool_version`, begrenzten `warnings`,
dem Quell-`source_sha256` und `extracted_before_ocr` als `form_fields`-Objekt durch
Worker und Scheduler transportiert und **im Filemap-Eintrag** (`files[<quelle>].form_fields`)
persistiert. Bewusste Grenzen:

* **Kein Frontmatter-Wachstum.** Das kanonische Frontmatter behält exakt seine
  Pflichtschlüssel. Für den zusammengesetzten Mirror (MarkItDown-Body + AcroForm-Tabelle)
  bleibt `converter` die **Basis-Konvertierungsmethode** (z. B. `markitdown-direct`);
  die PyMuPDF-Herkunft lebt ausschließlich im Filemap-`form_fields`-Objekt.
* **Reserviert & Retention.** `form_fields` ist ein generated Feld: ein Curation-Overlay
  darf es weder über `custom` setzen noch überschreiben. Bei **unverändertem** Quell-Hash
  wird der bestehende Vertrag im Skip-Pfad und in `gen_filemap.py` explizit
  weitergetragen; bei geändertem/neuem Quell-Hash wird er verworfen.
* **Literal & einzeilig.** Feldname, Typ und Wert werden einzeilig und literal
  dargestellt (Zeilenumbrüche/Steuerzeichen sowie U+2028/U+2029 zu Leerzeichen;
  Nicht-umbrechende Leerzeichen bleiben erhalten; `None` ⇒ leere Zelle; HTML
  entity-escaped; Markdown-Metazeichen escaped), damit weder Zeilenumbrüche noch
  Markdown-Bilder/HTML den Mirror umstrukturieren. `Off`/`/Off` wird **exakt** und nur
  für Button-Familien (Checkbox/Radio/Button) als ungeprüft verworfen; bei
  Text-/Choice-Feldern und benutzerdefinierten Checked-Werten wie `OFF`/`off` bleibt
  der Wert erhalten.
* **Reihenfolge vor destruktiver OCR.** Bei `enrich_source` werden die Felder **vor**
  der In-Place-OCR aus dem Original gelesen und mit dem Pre-OCR-Hash geführt
  (`extracted_before_ocr: true`), weil die OCR-Neuschreibung Widget-Werte verlieren
  kann. Bei `local_derivative` werden die Felder weiterhin aus dem unveränderten
  Original gelesen, nie aus dem Derivat.
* **Begrenzungen.** Feldanzahl, Wert-, Namens- und Typlänge sowie Warnungsanzahl sind
  begrenzt (`MAX_PDF_FORM_FIELDS`, `MAX_PDF_FORM_FIELD_TEXT`,
  `MAX_PDF_FORM_FIELD_NAME`, `MAX_PDF_FORM_FIELD_TYPE`, `MAX_PDF_FORM_FIELD_WARNINGS`);
  überschreitende Fälle werden als `partial` mit `*_truncated`-Warnung geführt, auch
  wenn das Warnungsbudget erschöpft ist.
* **Kein automatischer Rebuild.** Bereits gespiegelte unveränderte Quellen werden
  nicht automatisch nachgerüstet. Ein gezielter `--force`-Lauf (bzw. ein `redo_ocr`-Lauf)
  erzeugt die Mirrors neu; es gibt keinen impliziten Live-Rebuild.

## CLI-Parameter für Timeout, OCR & `.doc`-Konverter

### Timeout & Parallelisierung (Multi-Core & Hänge-Schutz)
```bash
python .agents/skills/cloud-atlas/scripts/sync_project_cloud.py --project-id meshe --file-timeout 120 --jobs 4
```
* **Hänge-Schutz (`--file-timeout`):** Jede Konvertierung wird prozessual isoliert. Bei Zeitüberschreitung wird der jeweilige Worker-Prozess hart beendet (`terminate()`/`kill()`), eine Warnung ausgegeben und die betroffene Datei mit `conversion_required` markiert.
* **Multi-Core Parallelisierung (`--jobs N` / `-j N`):** Verarbeitet bis zu `N` Dokumente zeitgleich auf `N` CPU-Kernen (Standard: 2, `--file-timeout 60`).

### OCR-Steuerung & Policy (`convert_cloud_docs.py`)
```bash
python .agents/skills/cloud-atlas/scripts/convert_cloud_docs.py --project-id meshe --ocr-policy {local_derivative,enrich_source,disabled}
```
* **`--ocr-policy local_derivative` (Standard):** Durchsuchbares PDF-Derivat wird isoliert unter `_derivatives/` abgelegt; Originaldatei in der Cloud bleibt unverändert. Bei `not is_inplace` (fail-closed geprüft über `os.path.normcase(os.path.realpath(...))`) übergibt `run_ocr_on_pdf()` `--invalidate-digital-signatures` an `ocrmypdf`, sodass auch digital signierte Quell-PDFs ein lokales OCR-Derivat erhalten können, ohne das signierte Original anzutasten.
* **`--ocr-policy enrich_source`:** In-place-Anreicherung des Originals im Cloud-Verzeichnis. Nur zulässig bei beschreibbarem Speicher, sicher als unsigniert geprüften PDFs und verfügbarer Rückholung/Versionierung; die Promotion erfolgt über eine temporäre Geschwisterdatei und `os.replace()`.
* **`--ocr-policy disabled` bzw. `--no-ocr`:** Deaktiviert OCR vollständig (Standard-Textparsing ohne OCRmyPDF-Aufruf).
* **`--redo-ocr`:** Erzwingt die Neuerstellung bestehender OCR-Textebenen (`ocrmypdf --redo-ocr --tagged-pdf-mode ignore`). `--tagged-pdf-mode ignore` wird **nur** in diesem expliziten Redo-Zweig verwendet und verwirft die Struktur bewusst; `--skip-text` wird dort nicht zusätzlich gesetzt, weil sich beide Optionen in OCRmyPDF ausschließen.
* **Sichere Parameter:** OCRmyPDF läuft standardmäßig mit `--output-type pdf --optimize 0 --skip-text`. Seiten mit vorhandener Textebene werden also nicht neu OCRt und ihre Tags bleiben erhalten; nur bild-only Seiten werden ergänzt.

### Konverter-Voraussetzungen für `.doc`
* **LibreOffice (empfohlen, cross-platform):** `soffice.com` / `soffice` (wird automatisch in PATH und Standard-Installationspfaden erkannt).
* **Microsoft Word (Windows-Fallback):** MS Word COM-Automation über PowerShell.

Diese hostseitigen Konverter gehören nicht zu den optionalen Python-Paketen. Fehlt
beides, liefert der Lauf `ConversionRequired`/`conversion_required`; er fordert keine
ungeprüfte Systeminstallation an.

Bei überlangen Windows-Quell- oder Derivatpfaden wird der externe Konverter automatisch
in einem isolierten Kurzpfad-Staging ausgeführt. Das Ergebnis wird erst nach Prüfung
und atomarer Promotion am vorgesehenen lokalen Derivatpfad sichtbar; temporäre Dateien
werden bereinigt.

## Operative Arbeitsregeln & Automatismen

### A. Frontmatter-Standard für gespiegelte Dokumente
Jede gespiegelte `.md`-Datei enthält vollständige Metadaten und Hashes zur lückenlosen Nachvollziehbarkeit (Dual Evidence):

**Beispiel 1: `.doc`-Derivat-Spiegelung**
```yaml
---
original_file: "data/cloud/MESHE/Vertrag_v2.doc"
original_sha256: "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
version: "2"
derivative_file: "memory/cloud/projects/meshe/_derivatives/Vertrag_v2.docx"
derivative_sha256: "ca978112ca1bbdcafac231b39a23dc4da786081cd1e14eed6e27e6a405870dbd"
conversion_method: "libreoffice-headless"
conversion_date: "2026-08-28 11:00:00"
file_date: "2026-08-28 10:15:00"
last_verified_date: "2026-08-28 11:00:00"
potential_quality_loss: "Konvertierung von binärem .doc (Word 97-2003) über libreoffice-headless nach .docx. Formatierungen, Makros oder eingebettete OLE-Objekte können vom Original abweichen."
---
```

**Beispiel 2: Bild-PDF mit OCR-Derivat (`local_derivative`)**
```yaml
---
original_file: "data/cloud/MESHE/Scan_Rechnung.pdf"
original_sha256: "a1b2c3d4e5f67890123456789abcdef0123456789abcdef0123456789abcdef0"
version: "N/A"
derivative_file: "memory/cloud/projects/meshe/_derivatives/Scan_Rechnung.pdf"
derivative_sha256: "b2c3d4e5f6a17890123456789abcdef0123456789abcdef0123456789abcdef1"
conversion_method: "ocrmypdf-derivative"
conversion_date: "2026-08-29 14:22:00"
file_date: "2026-08-29 14:20:00"
last_verified_date: "2026-08-29 14:22:00"
ocr_applied: "true"
ocr_policy: "local_derivative"
ocr_notice: "Hinweis: Text wurde mittels OCR aus einem Bild-PDF erfasst. Bei kritischen Auswertungen (Zahlen, Namen, Beträge) bitte im Original-PDF gegenchecken."
---
```

### B. Schutz digitaler und digital signierter PDFs
1. **Präzise Scan-Erkennung**: `convert_cloud_docs.py` analysiert die PDF-Struktur auf Vorhandensein digitaler Schriften (`/Type /Font`, `/FontDescriptor`, `/TrueType`) und Textoperatoren (`BT ... ET`). Kurze digitale Dokumente (z. B. 1-Zeiler wie Bescheide oder Buchungsbestätigungen mit < 30 Zeichen) werden als echte Digital-PDFs erkannt und niemals fälschlich OCR-mutiert. Zusätzlich erkennt `analyze_pdf_structure()` getaggte PDFs (`is_tagged`): PyMuPDF prüft `StructTreeRoot` und `MarkInfo/Marked` am Dokumentkatalog, Rohbytes (`/StructTreeRoot` bzw. `/MarkInfo` + `/Marked true`) sind nur der Fallback. Ein getaggtes PDF mit eigener Textebene bleibt damit digital, auch wenn die übergebene Extraktion leer oder kürzer als 30 Zeichen ist.
2. **Schutz digital signierter PDFs**: Vor jeder In-place-Mutation wird das PDF auf Signatur-Dictionaries und ByteRanges (`/Type /Sig`, `/DocTimeStamp`, `/ByteRange`) geprüft. Digital signierte PDFs dürfen **niemals in-place mutiert** werden, da dies die Signaturgültigkeit zerstören würde. Bei `enrich_source` wird eine Warnung ausgegeben und die Datei als `conversion_required` katalogisiert; `--invalidate-digital-signatures` wird im In-place-Pfad (`dest_abs is None` oder identischer aufgelöster Pfad über `os.path.normcase(os.path.realpath(...))`) **niemals** übergeben. Nur im isolierten `local_derivative`-Pfad (`not is_inplace`) wird `--invalidate-digital-signatures` für die lokale Derivatkopie gesetzt.
3. **Atomare In-place-Operationen**: Bei `enrich_source` wird das OCR-Ergebnis als temporäre Geschwisterdatei erzeugt, als PDF validiert und geflusht. Erst dann ersetzt `os.replace()` das Original auf demselben Dateisystem. Scheitert ein Schritt, wird die temporäre Datei entfernt und das Original bleibt unberührt.

### C. Gültigkeitsprüfung & 24h-Regel
* Ist eine gespiegelte Markdown-Datei älter als 24 Stunden (gemessen an `last_verified_date`), prüft `convert_cloud_docs.py` anhand von `mtime` und `original_sha256`, ob im Cloud-Speicher eine neuere Version vorliegt.
* Bei unveränderten Dateien wird lediglich das `last_verified_date` aktualisiert, ohne unnötige Neukonvertierung.

### D. Umgang mit Status `conversion_required`
* Dateien, die mangels Konverter, wegen Dateibeschädigung oder Signaturschutz nicht automatisch gespiegelt/angereichert werden konnten, verbleiben mit `conversion_status: "conversion_required"` in der Filemap.
* Sobald ein Konverter installiert ist oder die Policy angepasst wird, führt der nächste Lauf von `sync_project_cloud.py` (oder `--force`) die Konvertierung automatisch nach.

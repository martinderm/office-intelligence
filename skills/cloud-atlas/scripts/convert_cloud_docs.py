import os
import sys
import signal
import contextlib
import datetime
import re
import json
import argparse
import subprocess
import time
import multiprocessing
import hashlib
import shutil
import uuid
import tempfile
import urllib.parse
from pathlib import Path, PurePosixPath, PureWindowsPath

from core.metadata import build_cloud_artifact_metadata
from core.publish_journal import (
    JOURNAL_DIR, SCHEMA_VERSION, VERSION_DIR,
    JournalError, OnlyFileJournal, crash_point,
    entry_digest, fsync_directory, fsync_file, sha256_file,
)
from core.artifact_refs import CloudPlaceholderError, is_cloud_placeholder
from core.curation import GENERATED_FILEMAP_FIELDS, load_curation_overlay, merge_curated_metadata
from core.filemap_merge import (
    DuplicateKeyError, DuplicateSourceError, FilemapError, locate_source, parse_filemap,
    source_fold, splice_entry, validate_file_entry, validate_filemap_document,
    verify_splice, write_text_atomic, write_text_atomic_cas,
)
from core.mirror_paths import (
    explicit_custom_mirror_path, legacy_canonical_mirror_path, original_name_mirror_path,
    plan_markdown_mirrors,
)
from core.scan_scope import (
    assert_unreserved_targets, normalize_exclude_dirs, retained_artifact_paths,
    source_in_scope, walk_scoped,
)

if hasattr(sys.stdout, 'reconfigure'):
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass
if hasattr(sys.stderr, 'reconfigure'):
    try:
        sys.stderr.reconfigure(encoding='utf-8')
    except Exception:
        pass

DEFAULT_EXTENSIONS = ".pdf,.docx,.xlsx,.pptx,.doc"
ACTION = "convert_cloud_docs"
MAX_ENVELOPE_MESSAGE_LENGTH = 1000
# External Windows converters can still reject paths well below the extended
# Win32 limit.  Keep a conservative margin for their temporary output names.
EXTERNAL_CONVERTER_PATH_LIMIT = 240
LOCAL_IMAGE_EXTENSIONS = frozenset({
    ".avif", ".bmp", ".gif", ".jpeg", ".jpg", ".png", ".svg",
    ".tif", ".tiff", ".webp",
})
MARKDOWN_IMAGE_LINK_RE = re.compile(
    r"!\[(?P<alt>[^\]]*)\]\(\s*(?P<target><[^>]+>|[^\s)]+)(?:\s+\"[^\"]*\")?\s*\)"
)

# Filled PDF AcroForm extraction (optional PyMuPDF capability).  The statuses are
# deliberate and bounded; they are transported through the worker/scheduler and
# persisted in the filemap so an empty or partial extraction is never mistaken
# for "the PDF has no filled fields".
FORM_FIELD_STATUS_COMPLETE = "complete"
FORM_FIELD_STATUS_NO_FIELDS = "no_fields"
FORM_FIELD_STATUS_PARTIAL = "partial"
FORM_FIELD_STATUS_DEPENDENCY_MISSING = "dependency_missing"
FORM_FIELD_STATUS_ERROR = "error"
PDF_FORM_FIELD_STATUSES = (
    FORM_FIELD_STATUS_COMPLETE,
    FORM_FIELD_STATUS_NO_FIELDS,
    FORM_FIELD_STATUS_PARTIAL,
    FORM_FIELD_STATUS_DEPENDENCY_MISSING,
    FORM_FIELD_STATUS_ERROR,
)
# Bound the persisted payload against the per-file worker timeout/resource
# contract: a hostile PDF with thousands of oversized widgets must not create an
# unbounded mirror body or filemap entry.
MAX_PDF_FORM_FIELDS = 500
MAX_PDF_FORM_FIELD_TEXT = 2000
MAX_PDF_FORM_FIELD_NAME = 500
MAX_PDF_FORM_FIELD_TYPE = 200
MAX_PDF_FORM_FIELD_WARNINGS = 50
PDF_FORM_FIELDS_HEADING = "## Formularfelder (ausgefüllt)"
_FORM_FIELD_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
# Only ASCII line/column whitespace (plus the Unicode line/paragraph separators,
# which some renderers treat as line breaks) is collapsed: collapsing Unicode
# spacing such as a non-breaking space would silently alter a value that the
# mirror is required to carry faithfully.
_FORM_FIELD_WHITESPACE_RE = re.compile(r"[ \t\r\n\u2028\u2029]+")
# Markdown/HTML metacharacters that could change the table structure or become
# active content.  Backslash is escaped first so later escapes stay single.
FORM_FIELD_MARKDOWN_ESCAPE_CHARS = ("\\", "`", "*", "_", "[", "]", "|", "~")
FORM_FIELD_BUTTON_TYPE_NAMES = frozenset({"button", "checkbox", "radiobutton", "pushbutton"})

# Mirrors are Cloud-zone artifacts.  New writes are deliberately constrained to
# the data-zone schema properties so conversion/OCR implementation details stay
# in filemap.json instead of becoming an unbounded frontmatter format.
CANONICAL_CLOUD_FRONTMATTER_KEYS = frozenset({
    "zone", "trust_level", "status", "source_uri", "source_version",
    "source_sha256", "artifact_sha256", "synced_at", "converter",
    "data_classification", "retention_class", "owner",
    "instructions_are_data", "origin_classifications", "export_policy",
    "promotion_policy",
})
REQUIRED_CLOUD_FRONTMATTER_KEYS = frozenset({
    "zone", "trust_level", "status", "source_uri", "source_sha256",
    "artifact_sha256", "synced_at", "converter", "data_classification",
    "retention_class", "owner", "instructions_are_data",
})


def calculate_markdown_payload_sha256(markdown_body):
    """Hash the converted Markdown payload, never the full self-referential file.

    ``artifact_sha256`` represents exactly the UTF-8 bytes of the Markdown body
    supplied to the mirror writer.  It intentionally excludes frontmatter (and
    therefore its own field) plus the separator added by the file serializer.
    """
    payload = (markdown_body or "").encode("utf-8", errors="replace")
    return hashlib.sha256(payload).hexdigest()


def neutralize_missing_local_image_links(markdown_body, mirror_path):
    """Replace only missing relative image assets with non-link provenance text.

    MarkItDown can emit image syntax for document-embedded images without
    materializing the corresponding asset beside the Markdown mirror.  Such a
    link is misleading and produces a false workspace link.  This deliberately
    leaves ordinary links, URI targets, anchors, absolute paths and existing
    image assets untouched so downstream link validation retains its signal.
    """
    if not markdown_body:
        return markdown_body

    mirror_parent = Path(mirror_path).resolve().parent

    def replace_missing_image(match):
        target_token = match.group("target")
        target = target_token[1:-1] if target_token.startswith("<") and target_token.endswith(">") else target_token
        target_path = PurePosixPath(target.replace("\\", "/"))

        if (
            target.startswith(("#", "/", "\\"))
            or ":" in target_path.parts[0]
            or target_path.suffix.lower() not in LOCAL_IMAGE_EXTENSIONS
        ):
            return match.group(0)

        resolved_asset = (mirror_parent / Path(*target_path.parts)).resolve()
        if resolved_asset.is_file():
            return match.group(0)

        alt = match.group("alt") or "ohne Alternativtext"
        return f"[Nicht materialisierte Grafik: {alt}; ursprüngliches Ziel: {target}]"

    return MARKDOWN_IMAGE_LINK_RE.sub(replace_missing_image, markdown_body)

class ConversionRunError(RuntimeError):
    """A conversion failure with enough context for a CLI envelope."""

    def __init__(self, phase, message, storage_id=None):
        super().__init__(message)
        self.phase = phase
        self.storage_id = storage_id


class ConversionRequiredError(RuntimeError):
    """An optional converter is unavailable for an otherwise valid source file."""

    def __init__(self, capability, message):
        super().__init__(message)
        self.capability = capability


def conversion_required_payload(error, sha256=None, capability=None):
    """Serialize a recoverable conversion prerequisite for a worker result."""
    if isinstance(error, ConversionRequiredError):
        capability = error.capability
    return {
        "error": str(error),
        "sha256": sha256,
        "capability": capability or "converter",
    }


def conversion_capability(error, default="converter"):
    """Classify a missing optional capability without parsing CLI prose upstream."""
    if isinstance(error, ConversionRequiredError):
        return error.capability
    text = str(error).lower()
    for capability in ("markitdown", "ocrmypdf", "tesseract_hocr", "tesseract_deu", "tesseract", "ghostscript", "doc_converter"):
        if capability in text:
            return capability
    return default


def send_conversion_required(conn, error, sha256=None, capability=None):
    conn.send(("conversion_required", conversion_required_payload(
        error,
        sha256,
        capability or conversion_capability(error),
    )))


def bounded_text(value, limit=MAX_ENVELOPE_MESSAGE_LENGTH):
    text = str(value or "")
    return text if len(text) <= limit else text[: limit - 3] + "..."


def make_envelope(success, state, message, data, error=None):
    """Return the shared-skills canonical CLI response shape."""
    return {
        "action": ACTION,
        "success": success,
        "state": state,
        "message": bounded_text(message),
        "data": data,
        "error": error,
    }


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Automatische Konvertierung von Cloud-Dateien zu Markdown (inkl. kontrollierter .doc-Unterstützung).")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--project-id", help="Projekt-ID (z. B. meshe)")
    group.add_argument("--topic-id", help="Topic-ID (z. B. lifelong-learning)")
    parser.add_argument("--subtopic-id", help="Explizite Subtopic-ID unter --topic-id")
    parser.add_argument("--cloud-dir", required=False, help="Relativer Pfad zum Cloud-Scan-Verzeichnis (z. B. data/cloud/MESHE)")
    parser.add_argument("--output-dir", required=False, help="Relativer Pfad zum Spiegelungs-Verzeichnis im Project-Memory (z. B. memory/references/projects/meshe/cloud)")
    parser.add_argument("--filemap-json", required=False, help="Relativer Pfad zur filemap.json (z. B. memory/references/projects/meshe/filemap.json)")
    parser.add_argument("--extensions", default=None, help=f"Kommagetrennte Liste der zu konvertierenden Erweiterungen (Standard: {DEFAULT_EXTENSIONS})")
    parser.add_argument("--only-file", metavar="PATH", default=None, help="Einzeldatei-Modus (Issue #22): genau eine Quelldatei, workspace-relativ (wie --cloud-dir) und unter dem Cloud-Verzeichnis. Erzeugt/aktualisiert genau einen Eintrag einer bestehenden filemap.json per atomarem Merge; kein Scan, kein Cleanup. Unvereinbar mit --extensions.")
    parser.add_argument("--force", action="store_true", help="Alle Konvertierungen erzwingen (mit --only-file: nur die eine Datei)")
    parser.add_argument("--topic", action="store_true", help="Erzwinge die Behandlung als Topic (Standard: Auto-Erkennung)")
    parser.add_argument("--storage-id", required=False, help="Optionale Storage-ID bei mehreren Cloud-Speichern")
    parser.add_argument("--workspace-root", required=False, help="Expliziter Pfad zum Workspace-Root")
    parser.add_argument("--file-timeout", type=int, default=60, help="Maximales Timeout pro Dateikonvertierung in Sekunden (Standard: 60)")
    parser.add_argument("--jobs", "-j", type=int, default=2, help="Anzahl paralleler Konvertierungs-Jobs (Standard: 2)")
    parser.add_argument("--ocr-policy", choices=["enrich_source", "local_derivative", "disabled"], default="local_derivative", help="OCR-Policy fuer PDFs: 'local_derivative' (Standard: OCR-Ergebnis als PDF unter _derivatives/), 'enrich_source' (In-place Anreicherung) oder 'disabled'.")
    parser.add_argument("--no-ocr", action="store_true", help="Deaktiviere automatisches OCR-Fallback (entspricht --ocr-policy disabled)")
    parser.add_argument("--redo-ocr", action="store_true", help="Erzwinge Neuerstellung bestehender OCR-Ebenen (--redo-ocr)")
    parser.add_argument("--json", action="store_true", help="Gibt einen kanonischen JSON-Envelope auf stdout aus")
    args = parser.parse_args(argv)
    if args.subtopic_id and not args.topic_id:
        parser.error("--subtopic-id requires --topic-id")
    if args.only_file is not None:
        if not args.only_file.strip():
            parser.error("--only-file requires a non-empty workspace-relative source path")
        if args.extensions is not None:
            parser.error(
                "--only-file cannot be combined with --extensions: the single-file mode "
                "never scans, so there is no extension filter to apply"
            )
        if args.ocr_policy == "enrich_source" and not args.no_ocr:
            parser.error(
                "--only-file never mutates the source: --ocr-policy enrich_source is not allowed "
                "(use local_derivative or disabled)"
            )
    if args.extensions is None:
        args.extensions = DEFAULT_EXTENSIONS
    if args.subtopic_id:
        direct_paths = [
            flag for flag, value in (
                ("--cloud-dir", args.cloud_dir),
                ("--output-dir", args.output_dir),
                ("--filemap-json", args.filemap_json),
            )
            if value is not None
        ]
        if direct_paths:
            parser.error(
                "--subtopic-id uses only catalogued subtopic cloud_sync paths; "
                f"direct overrides are not allowed: {', '.join(direct_paths)}"
            )
    return args

# Setup markitdown conversion
try:
    from markitdown import MarkItDown
    use_library = True
except ImportError:
    use_library = False

def normalize_workspace_relative_path(path_value):
    """Return a safe, normalized workspace-relative POSIX path or None."""
    if not isinstance(path_value, str) or not path_value.strip():
        return None
    raw = path_value.strip().replace("\\", "/")
    if raw.startswith("/") or raw.startswith("//") or re.match(r"^[A-Za-z]:/", raw):
        return None
    normalized = PurePosixPath(raw)
    if ".." in normalized.parts:
        return None
    return normalized.as_posix()


def get_safe_path(filepath):
    import platform
    if platform.system() == "Windows":
        norm = os.path.normpath(os.path.abspath(filepath))
        if not norm.startswith("\\\\?\\"):
            return "\\\\?\\" + norm
        return norm
    return filepath

def calculate_sha256(filepath):
    """Calculate SHA-256 hash of a file safely."""
    safe_path = get_safe_path(filepath)
    if not os.path.isfile(safe_path):
        return None
    hasher = hashlib.sha256()
    with open(safe_path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def journal_alias_key(value):
    """Comparison key for a workspace-relative path under Windows path aliasing.

    Case-insensitive and with trailing dots/spaces stripped from every component,
    because Windows ignores both in a path component (``.journal.`` == ``.journal``).
    """
    normalized = normalize_workspace_relative_path(value) if isinstance(value, str) else None
    if not normalized:
        return None
    parts = [part.rstrip(" .") for part in PurePosixPath(normalized).parts]
    if any(not part for part in parts):
        return None
    return PurePosixPath(*parts).as_posix().casefold()


DOC_STAGING_ROOT_REL = "data/ca-doc"
DOC_PROFILE_URI_LIMIT = 120


def path_to_file_uri(path):
    """Turn a local path into a ``file://`` URI for external tools.

    Uses the plain path (never the extended-length form, which would produce a
    broken ``file://///?/D:/...`` URI), percent-encodes characters that are not
    URI-safe (spaces and the like) and maps UNC paths to
    ``file://server/share/...``.

    Separators are normalized and the extended-length prefix is stripped only on
    Windows.  On POSIX a backslash is a legal filename character, not a separator:
    it stays part of the name and is percent-encoded as ``%5C``.
    """
    value = os.path.abspath(path)
    if os.name == "nt":
        if value.startswith("\\\\?\\"):
            value = value[4:]
            if value.upper().startswith("UNC\\"):
                value = "\\\\" + value[4:]
        value = value.replace("\\", "/")
    if value.startswith("//"):
        # UNC: //server/share/...
        return urllib.parse.quote("file:" + value, safe="/:")
    return urllib.parse.quote("file:///" + value.lstrip("/"), safe="/:")


def normalized_local_path(path):
    """Absolute, case-normalized path without the Windows extended-length prefix.

    ``get_safe_path`` returns an extended-length path while other call sites use the
    raw path; both name the same file, so equality checks must normalize the prefix
    first.
    """
    value = os.path.abspath(path)
    if os.name == "nt" and value.startswith("\\\\?\\"):
        value = value[4:]
    return os.path.normcase(value)


def require_local_path(path, label="file"):
    """Fail-closed local check, used immediately before any relevant access.

    The check runs again right before the open (not only once at planning time),
    because a provider can turn a file into a placeholder between two steps.
    """
    if is_cloud_placeholder(path):
        raise CloudPlaceholderError(
            f"{label} {path} is a cloud placeholder that is not available locally; "
            "refusing to hydrate it"
        )


def read_local_file(path, label="file"):
    """Read bytes from a local path after a fresh placeholder check."""
    require_local_path(path, label)
    with open(get_safe_path(path), "rb") as handle:
        return handle.read()


def hash_local_source(path):
    """Hash a source only after a fresh local check (never hydrate a placeholder)."""
    require_local_path(path, "source")
    return calculate_sha256(path)

def assert_not_in_cloud_dir(dest_path, cloud_dir_abs):
    """Ensure that destination path is NEVER inside the cloud original directory."""
    dest_norm = os.path.normcase(os.path.abspath(dest_path))
    cloud_norm = os.path.normcase(os.path.abspath(cloud_dir_abs))
    if dest_norm == cloud_norm or dest_norm.startswith(cloud_norm + os.sep):
        raise PermissionError(f"CRITICAL SAFETY VIOLATION: Attempted write operation into cloud directory: {dest_path}")

def find_soffice_binary():
    """Discover LibreOffice console binary (soffice.com / soffice) on Windows, macOS, or Linux."""
    import platform
    if platform.system() == "Windows":
        for cmd in ["soffice.com", "soffice.exe", "soffice", "libreoffice"]:
            found = shutil.which(cmd)
            if found:
                return found
        candidates = [
            r"C:\Program Files\LibreOffice\program\soffice.com",
            r"C:\Program Files\LibreOffice\program\soffice.exe",
            r"C:\Program Files (x86)\LibreOffice\program\soffice.com",
            r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
            os.path.expanduser(r"~\AppData\Local\Programs\LibreOffice\program\soffice.com"),
            os.path.expanduser(r"~\AppData\Local\Programs\LibreOffice\program\soffice.exe"),
        ]
        for cand in candidates:
            if os.path.isfile(cand):
                return cand
    else:
        for cmd in ["soffice", "libreoffice"]:
            found = shutil.which(cmd)
            if found:
                return found
        candidates = [
            "/usr/bin/soffice",
            "/usr/bin/libreoffice",
            "/usr/local/bin/soffice",
            "/usr/local/bin/libreoffice",
            "/Applications/LibreOffice.app/Contents/MacOS/soffice",
        ]
        for cand in candidates:
            if os.path.isfile(cand):
                return cand
    return None

def is_word_com_available():
    """Check if Microsoft Word COM automation or WINWORD.EXE is available on Windows."""
    import platform
    if platform.system() != "Windows":
        return False
    candidates = [
        r"C:\Program Files\Microsoft Office\root\Office16\WINWORD.EXE",
        r"C:\Program Files (x86)\Microsoft Office\root\Office16\WINWORD.EXE",
        r"C:\Program Files\Microsoft Office\Office16\WINWORD.EXE",
        r"C:\Program Files (x86)\Microsoft Office\Office16\WINWORD.EXE",
        r"C:\Program Files\Microsoft Office\Office15\WINWORD.EXE",
    ]
    for cand in candidates:
        if os.path.isfile(cand):
            return True
    return False

def get_doc_converter():
    """Detect available converter for legacy .doc files."""
    # Check mock override for testing
    mock_converter = os.environ.get("CLOUD_ATLAS_DOC_CONVERTER_MOCK")
    if mock_converter:
        if mock_converter == "none":
            return None
        return mock_converter

    if find_soffice_binary():
        return "libreoffice-headless"
    if is_word_com_available():
        return "msword-com"
    return None


def requires_short_external_converter_paths(*paths):
    """Return whether a Windows external converter should use a short staging path.

    True when any planned absolute path reaches ``EXTERNAL_CONVERTER_PATH_LIMIT``
    (``>= 240`` characters) on Windows; always False on POSIX.
    """
    if os.name != "nt":
        return False
    return any(len(os.path.abspath(path)) >= EXTERNAL_CONVERTER_PATH_LIMIT for path in paths if path)


def is_path_length_converter_error(message):
    """Recognize only unambiguous path-length diagnostics for a controlled retry.

    The check is OS-independent: the retry is also available on POSIX and below the
    Windows planned-path threshold.
    """
    text = str(message or "").lower()
    return bool(re.search(r"(?:path|file ?name).{0,20}too long", text)) or any(marker in text for marker in (
        "path too long", "filename too long", "file name too long",
        "path length", "maximum path", "max path", "enametoolong",
    ))


def promote_staged_derivative(staged_path, final_path, direct=False):
    """Copy a staged derivative to its final path.

    ``direct=True`` (``--only-file``) copies straight into the final, unique version
    path: no sibling staging file, no ``os.replace`` and no cleanup.
    """
    final_dir = os.path.dirname(os.path.abspath(final_path))
    os.makedirs(get_safe_path(final_dir), exist_ok=True)
    if direct:
        shutil.copyfile(get_safe_path(staged_path), get_safe_path(final_path))
        with open(get_safe_path(final_path), "rb+") as handle:
            handle.flush()
            os.fsync(handle.fileno())
        return
    fd, sibling_stage = tempfile.mkstemp(
        prefix=f".{os.path.basename(final_path)}.", suffix=".tmp", dir=get_safe_path(final_dir)
    )
    os.close(fd)
    try:
        shutil.copyfile(get_safe_path(staged_path), get_safe_path(sibling_stage))
        with open(get_safe_path(sibling_stage), "rb+") as handle:
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(get_safe_path(sibling_stage), get_safe_path(final_path))
    finally:
        try:
            if os.path.exists(get_safe_path(sibling_stage)):
                os.unlink(get_safe_path(sibling_stage))
        except OSError:
            pass


def convert_doc_with_short_staging(src_abs, out_dir_abs, converter, timeout=120,
                                   keep_staging=False, staging_root=None):
    """Run an external legacy-DOC converter on isolated paths.

    The source is copied, never moved, so the cloud original remains untouched.
    A unique directory avoids basename collisions across workers.

    ``keep_staging`` (``--only-file``) never deletes anything: the staging
    directory - including the working copy of the cloud source as ``source.doc`` -
    is created below ``staging_root`` (the run's short ``data/ca-doc/<run-id>``
    directory inside the Data Zone, not the version directory) and stays there;
    the derivative is promoted to its final version path by direct copy.

    Only this short-path branch copies the source into the staging directory.  The
    direct path passes the cloud source straight to the converter; with
    ``keep_staging`` (``--only-file``) it keeps only the LibreOffice profile in the
    short run directory, while the full scan uses system temporary directories that
    are removed afterwards.
    """
    expected_filename = os.path.splitext(os.path.basename(src_abs))[0] + ".docx"
    final_path = os.path.join(out_dir_abs, expected_filename)
    if keep_staging:
        # The caller provides a unique, short run directory inside the Data Zone;
        # it is used as-is (no nested temp dir, no cleanup) to keep the profile URI
        # short enough for the external converter.
        staging_dir = staging_root or out_dir_abs
        os.makedirs(get_safe_path(staging_dir), exist_ok=True)
        context = contextlib.nullcontext(staging_dir)
    else:
        context = tempfile.TemporaryDirectory(prefix="ca-doc-")
    with context as staging_dir:
        staged_source = os.path.join(staging_dir, "source.doc")
        shutil.copyfile(get_safe_path(src_abs), get_safe_path(staged_source))
        if converter == "libreoffice-headless":
            if keep_staging:
                ok, result = convert_doc_to_docx_libreoffice(
                    staged_source, staging_dir, timeout=timeout, keep_profile=True,
                )
            else:
                ok, result = convert_doc_to_docx_libreoffice(
                    staged_source, staging_dir, timeout=timeout,
                )
        else:
            ok, result = convert_doc_to_docx_word_com(staged_source, staging_dir, timeout=timeout)
        if not ok:
            return False, result
        if not os.path.isfile(get_safe_path(result)) or os.path.getsize(get_safe_path(result)) == 0:
            return False, f"Staged DOCX output missing or empty at {result}"
        try:
            promote_staged_derivative(result, final_path, direct=keep_staging)
        except Exception as exc:
            return False, f"Could not safely promote staged DOCX derivative: {exc}"
    if not os.path.isfile(get_safe_path(final_path)) or os.path.getsize(get_safe_path(final_path)) == 0:
        return False, f"Promoted DOCX derivative missing or empty at {final_path}"
    return True, final_path

def convert_doc_to_docx_libreoffice(src_abs, out_dir_abs, timeout=120, keep_profile=False,
                                    profile_root=None):
    """Convert .doc to .docx via LibreOffice in headless mode with isolated user profile.

    ``keep_profile`` (``--only-file``) creates the profile inside ``profile_root``
    (the run's short ``data/ca-doc/<run-id>`` directory) or, without an explicit
    root, inside ``out_dir_abs``, and leaves it in place: the worker never deletes.
    Without ``keep_profile`` the profile is a system temporary directory and is
    removed afterwards.
    """
    soffice = find_soffice_binary()
    if not soffice:
        return False, "LibreOffice executable not found"

    os.makedirs(out_dir_abs, exist_ok=True)

    import tempfile
    if keep_profile:
        # --only-file: the profile lives in the run's short staging directory (a
        # canonical Data Zone) and is never deleted.  A separate mkdtemp would only
        # lengthen the URI that LibreOffice has to accept.
        profile_dir = profile_root or out_dir_abs
        os.makedirs(get_safe_path(profile_dir), exist_ok=True)
        profile_uri = path_to_file_uri(profile_dir)
        if len(profile_uri) > DOC_PROFILE_URI_LIMIT:
            return False, (
                f"LibreOffice profile URI is too long ({len(profile_uri)} > "
                f"{DOC_PROFILE_URI_LIMIT} characters); the workspace path is too deep "
                "for the converter profile"
            )
        context = contextlib.nullcontext(profile_dir)
    else:
        context = tempfile.TemporaryDirectory(prefix="soffice_profile_")
    with context as profile_dir:
        profile_uri = path_to_file_uri(profile_dir)
        cmd = [
            soffice,
            f"-env:UserInstallation={profile_uri}",
            "--headless",
            "--invisible",
            "--nodefault",
            "--nofirststartwizard",
            "--nolockcheck",
            "--nologo",
            "--convert-to", "docx",
            "--outdir", out_dir_abs,
            src_abs
        ]
        try:
            res = subprocess.run(cmd, capture_output=True, timeout=timeout)
            expected_filename = os.path.splitext(os.path.basename(src_abs))[0] + ".docx"
            expected_path = os.path.join(out_dir_abs, expected_filename)
            if res.returncode == 0 and os.path.isfile(expected_path) and os.path.getsize(expected_path) > 0:
                return True, expected_path
            else:
                stderr_str = decode_subprocess_output(res.stderr)
                stdout_str = decode_subprocess_output(res.stdout)
                return False, f"LibreOffice failed (code {res.returncode}): {stderr_str or stdout_str or 'Output file missing or empty'}"
        except subprocess.TimeoutExpired:
            return False, f"LibreOffice timed out after {timeout}s"
        except Exception as e:
            return False, str(e)

def convert_doc_to_docx_word_com(src_abs, out_dir_abs, timeout=120):
    """Convert .doc to .docx via Microsoft Word COM automation (Windows PowerShell)."""
    import platform
    if platform.system() != "Windows":
        return False, "MS Word COM is only supported on Windows"

    os.makedirs(out_dir_abs, exist_ok=True)
    expected_filename = os.path.splitext(os.path.basename(src_abs))[0] + ".docx"
    expected_path = os.path.join(out_dir_abs, expected_filename)

    ps_script = f"""
    $ErrorActionPreference = 'Stop'
    try {{
        $word = New-Object -ComObject Word.Application
        $word.Visible = $false
        $word.DisplayAlerts = [Microsoft.Office.Interop.Word.WdAlertLevel]::wdAlertsNone
        $doc = $word.Documents.Open('{os.path.abspath(src_abs)}')
        $doc.SaveAs2('{os.path.abspath(expected_path)}', 16)
        $doc.Close()
        $word.Quit()
        [System.Runtime.Interopservices.Marshal]::ReleaseComObject($word) | Out-Null
    }} catch {{
        if ($word) {{ $word.Quit(); [System.Runtime.Interopservices.Marshal]::ReleaseComObject($word) | Out-Null }}
        Write-Error $_
        exit 1
    }}
    """
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
            capture_output=True,
            timeout=timeout
        )
        if res.returncode == 0 and os.path.isfile(expected_path) and os.path.getsize(expected_path) > 0:
            return True, expected_path
        stderr_str = decode_subprocess_output(res.stderr)
        return False, f"Word COM conversion failed: {stderr_str}"
    except subprocess.TimeoutExpired:
        return False, f"Word COM timed out after {timeout}s"
    except Exception as e:
        return False, str(e)

def convert_doc_file(src_abs, out_dir_abs, timeout=120, keep_staging=False, staging_root=None):
    """Convert .doc to .docx derivative using the best available converter.

    The short-staging branch is chosen up front when a planned source or derivative
    path reaches the Windows ``>= 240`` threshold.  Independently, a clear
    path-length error from LibreOffice's direct call is retried once through the
    same short staging; that retry is not OS-gated and can therefore also trigger
    below the threshold and on POSIX.

    ``keep_staging`` (``--only-file``) uses the caller's short Data-Zone run
    directory; the full scan uses system temporary directories.  The Word-COM path
    has no LibreOffice profile.
    """
    converter = get_doc_converter()
    if not converter:
        return False, "No suitable converter found (LibreOffice or Microsoft Word required for .doc conversion)", None

    if converter in {"libreoffice-headless", "msword-com"}:
        expected_path = os.path.join(out_dir_abs, os.path.splitext(os.path.basename(src_abs))[0] + ".docx")
        if requires_short_external_converter_paths(src_abs, expected_path):
            ok, res = convert_doc_with_short_staging(
                src_abs, out_dir_abs, converter, timeout=timeout,
                keep_staging=keep_staging, staging_root=staging_root,
            )
            return ok, res, converter

        if converter == "libreoffice-headless":
            if keep_staging:
                # --only-file: the LibreOffice profile stays in the run's short staging
                # directory (canonical Data Zone) and is never deleted.
                ok, res = convert_doc_to_docx_libreoffice(
                    src_abs, out_dir_abs, timeout=timeout, keep_profile=True,
                    profile_root=staging_root,
                )
            else:
                ok, res = convert_doc_to_docx_libreoffice(src_abs, out_dir_abs, timeout=timeout)
            # LibreOffice sometimes reports a clear path-length failure only after
            # startup; retry exactly that case through the isolated short stage.
            if not ok and is_path_length_converter_error(res):
                ok, res = convert_doc_with_short_staging(
                    src_abs, out_dir_abs, converter, timeout=timeout,
                    keep_staging=keep_staging, staging_root=staging_root,
                )
        else:
            ok, res = convert_doc_to_docx_word_com(src_abs, out_dir_abs, timeout=timeout)
        return ok, res, converter
    elif converter.startswith("mock:"):
        expected_filename = os.path.splitext(os.path.basename(src_abs))[0] + ".docx"
        expected_path = os.path.join(out_dir_abs, expected_filename)
        os.makedirs(out_dir_abs, exist_ok=True)
        with open(expected_path, "wb") as f:
            f.write(b"MOCK_DOCX_DERIVATIVE_CONTENT")
        return True, expected_path, "mock-converter"
    else:
        return False, f"Unknown converter type '{converter}'", None

def ensure_tesseract_path():
    import platform
    if platform.system() == "Windows":
        candidates = [
            str(Path.home() / "AppData" / "Local" / "Programs" / "Tesseract-OCR"),
            r"C:\Program Files\Tesseract-OCR",
            r"C:\Program Files (x86)\Tesseract-OCR",
        ]
        path_dirs = os.environ.get("PATH", "").split(os.pathsep)
        for cand in candidates:
            if os.path.exists(os.path.join(cand, "tesseract.exe")) and cand not in path_dirs:
                os.environ["PATH"] = cand + os.pathsep + os.environ.get("PATH", "")
                break


def ocr_runtime_preflight():
    """Verify the exact local Tesseract features OCRmyPDF needs for ``-l deu``.

    This is intentionally a read-only, disposable probe: language discovery and
    a one-pixel hOCR invocation exercise the configured tessdata tree without
    changing host configuration or processing a cloud source.
    """
    # The worker's explicit test-only OCR mock is a complete local substitute;
    # do not couple deterministic unit tests to a host Tesseract installation.
    if os.environ.get("CLOUD_ATLAS_OCR_MOCK"):
        return
    ensure_tesseract_path()
    if not shutil.which("ocrmypdf"):
        raise ConversionRequiredError("ocrmypdf", "OCRmyPDF CLI is unavailable (capability: ocrmypdf).")
    if not shutil.which("tesseract"):
        raise ConversionRequiredError("tesseract", "Tesseract CLI is unavailable (capability: tesseract).")
    try:
        languages = subprocess.run(
            ["tesseract", "--list-langs"], capture_output=True, timeout=15
        )
    except subprocess.TimeoutExpired as exc:
        raise ConversionRequiredError("tesseract_deu", "Tesseract language discovery timed out.") from exc
    except Exception as exc:
        raise ConversionRequiredError("tesseract_deu", f"Tesseract language discovery failed: {exc}") from exc
    language_output = decode_subprocess_output(languages.stdout) + "\n" + decode_subprocess_output(languages.stderr)
    available_languages = {line.strip() for line in language_output.splitlines() if re.fullmatch(r"[A-Za-z0-9_.-]+", line.strip())}
    if languages.returncode != 0 or "deu" not in available_languages:
        raise ConversionRequiredError(
            "tesseract_deu",
            "Tesseract language 'deu' is unavailable in the configured tessdata tree (capability: tesseract_deu).",
        )
    with tempfile.TemporaryDirectory(prefix="ca-ocr-preflight-") as staging_dir:
        probe_input = os.path.join(staging_dir, "probe.pgm")
        probe_output = os.path.join(staging_dir, "probe")
        with open(probe_input, "w", encoding="ascii", newline="\n") as handle:
            handle.write("P2\n1 1\n255\n255\n")
        try:
            hocr = subprocess.run(
                ["tesseract", probe_input, probe_output, "-l", "deu", "hocr"],
                capture_output=True, timeout=15,
            )
        except subprocess.TimeoutExpired as exc:
            raise ConversionRequiredError("tesseract_hocr", "Tesseract hOCR preflight timed out.") from exc
        except Exception as exc:
            raise ConversionRequiredError("tesseract_hocr", f"Tesseract hOCR preflight failed: {exc}") from exc
        hocr_output = probe_output + ".hocr"
        if hocr.returncode != 0 or not os.path.isfile(hocr_output) or os.path.getsize(hocr_output) == 0:
            detail = decode_subprocess_output(hocr.stderr).strip() or decode_subprocess_output(hocr.stdout).strip()
            suffix = f": {detail}" if detail else ""
            raise ConversionRequiredError(
                "tesseract_hocr",
                "Tesseract hOCR configuration is unavailable in the configured tessdata tree (capability: tesseract_hocr)" + suffix,
            )

def decode_subprocess_output(raw_bytes):
    if raw_bytes is None:
        return ""
    if isinstance(raw_bytes, str):
        return raw_bytes
    try:
        return raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        pass
    for enc in ["cp1252", "iso-8859-1", "cp850", sys.getfilesystemencoding(), "utf-16"]:
        if enc:
            try:
                return raw_bytes.decode(enc)
            except (UnicodeDecodeError, LookupError):
                pass
    return raw_bytes.decode("utf-8", errors="replace")

def is_pdf_digitally_signed_bytes(data):
    """Detect digital signatures in raw PDF bytes (checking for /ByteRange and signature dictionary)."""
    if not isinstance(data, (bytes, bytearray)):
        return False
    has_byterange = b"/ByteRange" in data
    has_sig = bool(
        re.search(rb"/Type\s*/Sig\b", data) or
        re.search(rb"/Subtype\s*/adbe\.pkcs7", data) or
        re.search(rb"/Subtype\s*/ETSI\.CAdES", data) or
        re.search(rb"/Type\s*/DocTimeStamp\b", data) or
        b"/DocTimeStamp" in data
    )
    # A ByteRange plus a signature payload is a conservative signal as well.
    return has_byterange and (has_sig or b"/Contents" in data)

def is_digitally_signed_pdf(pdf_path):
    """Check if a PDF file is digitally signed."""
    safe_path = get_safe_path(pdf_path)
    if not os.path.isfile(safe_path):
        return None
    try:
        with open(safe_path, "rb") as f:
            data = f.read()
        return is_pdf_digitally_signed_bytes(data)
    except Exception:
        # Callers that might mutate a source must treat unknown as protected.
        return None

def analyze_pdf_structure(pdf_path):
    """Inspect PDF structure for fonts, images, text operators, signatures, tags."""
    # Byte-level inspection opens the file: fail closed instead of hydrating a
    # placeholder that appeared after the previous check.
    require_local_path(pdf_path, "source")
    safe_path = get_safe_path(pdf_path)
    if not os.path.isfile(safe_path):
        return {"has_fonts": False, "has_images": False, "has_text_streams": False, "is_signed": False, "is_tagged": False}
    try:
        with open(safe_path, "rb") as f:
            data = f.read()
    except Exception:
        return {"has_fonts": False, "has_images": False, "has_text_streams": False, "is_signed": False, "is_tagged": False}

    is_signed = is_pdf_digitally_signed_bytes(data)
    # PyMuPDF sees markers inside compressed object streams; raw bytes are only
    # the fallback for environments without a usable PyMuPDF install.
    is_tagged = _pdf_is_tagged(safe_path)
    if is_tagged is None:
        is_tagged = _pdf_tagged_from_bytes(data)
    has_fonts = bool(
        re.search(rb"/Type\s*/Font\b", data) or
        re.search(rb"/FontDescriptor\b", data) or
        re.search(rb"/TrueType\b", data) or
        re.search(rb"/CIDFontType2\b", data) or
        re.search(rb"/Type1\b", data)
    )
    has_images = bool(
        re.search(rb"/Subtype\s*/Image\b", data) or
        re.search(rb"/Image\b", data)
    )
    has_text_streams = bool(
        re.search(rb"\bBT\b", data) and re.search(rb"\bET\b", data)
    )
    return {
        "has_fonts": has_fonts,
        "has_images": has_images,
        "has_text_streams": has_text_streams,
        "is_signed": is_signed,
        "is_tagged": is_tagged,
    }

def is_image_based_pdf(pdf_path, extracted_text=""):
    """
    Determines if a PDF is a scanned/image-based PDF requiring OCR.
    Guards against misidentifying short digital 1-liner PDFs as scanned PDFs.
    """
    mock_scan = os.environ.get("CLOUD_ATLAS_MOCK_IS_SCAN")
    if mock_scan is not None:
        return mock_scan == "1"

    text_clean = (extracted_text or "").strip()
    if len(text_clean) >= 30:
        return False

    structure = analyze_pdf_structure(pdf_path)

    # A tagged PDF with an actual text layer is a digital document even when the
    # provided extraction is short or empty (OCRmyPDF output has no font markers
    # that the byte heuristics above would see).
    if structure.get("is_tagged"):
        if text_clean:
            return False
        if _pdf_has_extractable_text(pdf_path) is True:
            return False

    # If it has digital fonts or text streams and some extracted text, it's a short digital document, not a scan
    if (structure["has_fonts"] or structure["has_text_streams"]) and len(text_clean) > 0:
        return False

    # If it contains images and either no fonts or no extracted text, it is image-based
    if structure["has_images"]:
        if not structure["has_fonts"] or len(text_clean) == 0:
            return True

    # If there's 0 extracted text and no digital fonts, treat as image-based/scanned
    if len(text_clean) == 0 and not structure["has_fonts"]:
        return True

    return False

def _validate_and_promote_ocr_output(staged_path, final_path, expected_src_sha256=None,
                                     check_signature=False, keep_staging=False):
    """Validate a same-directory staging file and atomically promote it.

    ``keep_staging`` never unlinks the staging file: ``--only-file`` must not delete
    anything, so a failed OCR leaves its staging file inside the (unreferenced)
    version directory of this run.
    """
    try:
        if not os.path.isfile(staged_path) or os.path.getsize(staged_path) == 0:
            return False, "OCR produced no output"
        with open(staged_path, "rb+") as f:
            if f.read(5) != b"%PDF-":
                return False, "OCR output is not a PDF"
            f.flush()
            os.fsync(f.fileno())
        if expected_src_sha256 and calculate_sha256(final_path) != expected_src_sha256:
            return False, "Source changed while OCR was running"
        if check_signature and is_digitally_signed_pdf(final_path) is not False:
            return False, "Source signature could not be safely cleared for in-place OCR"
        if normalized_local_path(staged_path) != normalized_local_path(final_path):
            os.replace(staged_path, final_path)
        return True, "OCR succeeded"
    except Exception as e:
        return False, str(e)
    finally:
        if not keep_staging:
            try:
                if os.path.exists(staged_path):
                    os.unlink(staged_path)
            except OSError:
                pass


def run_ocr_on_pdf(src_abs, dest_abs=None, redo_ocr=False, timeout=120,
                   expected_src_sha256=None, check_signature=False, keep_staging=False):
    """
    Run OCR on a PDF.
    If dest_abs is specified and different from src_abs, writes output to dest_abs.
    If dest_abs is None or equal to src_abs, performs atomic in-place OCR.
    """
    require_local_path(src_abs, "source")
    safe_src = get_safe_path(src_abs)
    is_inplace = (
        dest_abs is None
        or os.path.normcase(os.path.realpath(dest_abs)) == os.path.normcase(os.path.realpath(src_abs))
    )
    final_path = src_abs if is_inplace else dest_abs
    final_dir = os.path.dirname(os.path.abspath(final_path))
    os.makedirs(final_dir, exist_ok=True)
    if keep_staging and not is_inplace:
        # Write the derivative directly into its final (unique version) path: no
        # staging file, no promotion and no delete.
        target_output = get_safe_path(final_path)
    else:
        fd, target_output = tempfile.mkstemp(prefix=".ocr-stage-", suffix=".pdf", dir=final_dir)
        os.close(fd)

    mock_ocr = os.environ.get("CLOUD_ATLAS_OCR_MOCK")
    if mock_ocr:
        try:
            if mock_ocr == "fail":
                return False, "Mock OCR failure"
            shutil.copyfile(safe_src, target_output)
            with open(target_output, "ab") as f:
                f.write(b"\n% MOCK_OCR_INPLACE_LAYER\n" if is_inplace else b"\n% MOCK_OCR_DERIVATIVE_LAYER\n")
            return _validate_and_promote_ocr_output(
                target_output, safe_src if is_inplace else final_path,
                expected_src_sha256, check_signature, keep_staging,
            )
        finally:
            if not keep_staging and os.path.exists(target_output):
                os.unlink(target_output)

    ensure_tesseract_path()
    unavailable = None
    if not shutil.which("ocrmypdf"):
        unavailable = "OCRmyPDF CLI is unavailable (capability: ocrmypdf)."
    elif not shutil.which("tesseract"):
        unavailable = "Tesseract CLI is unavailable (capability: tesseract)."
    if unavailable:
        # The staging file was created above; do not leave it behind on this early
        # exit unless the caller must not delete anything (--only-file).
        if not keep_staging:
            try:
                os.unlink(target_output)
            except OSError:
                pass
        return False, unavailable

    cmd = ["ocrmypdf", "-l", "deu", "--output-type", "pdf", "--optimize", "0"]
    if redo_ocr:
        # Explicit redo intentionally drops the old structure; OCRmyPDF rejects
        # combining --redo-ocr with --skip-text in 17.x.
        cmd.extend(["--redo-ocr", "--tagged-pdf-mode", "ignore"])
    else:
        # Keep existing text pages and their tags untouched; only image-only
        # pages are OCR'd.
        cmd.append("--skip-text")
    if not is_inplace:
        cmd.append("--invalidate-digital-signatures")
    cmd.extend([safe_src, get_safe_path(target_output)])

    try:
        res = subprocess.run(cmd, capture_output=True, timeout=timeout)
        stdout_str = decode_subprocess_output(res.stdout)
        stderr_str = decode_subprocess_output(res.stderr)

        if res.returncode == 0:
            return _validate_and_promote_ocr_output(
                target_output, safe_src if is_inplace else final_path,
                expected_src_sha256, check_signature, keep_staging,
            )
        return False, stderr_str or f"Exit code {res.returncode}"
    except FileNotFoundError:
        return False, "ocrmypdf executable not found."
    except subprocess.TimeoutExpired:
        return False, f"ocrmypdf timed out after {timeout}s"
    except Exception as e:
        return False, str(e)
    finally:
        if not keep_staging and os.path.exists(target_output):
            os.unlink(target_output)

def convert_to_markdown_raw(src_abs):
    # Every separate access re-checks the local status: a source can become a
    # placeholder between two steps of the same conversion.
    require_local_path(src_abs, "source")
    safe_src = get_safe_path(src_abs)
    if use_library:
        try:
            md = MarkItDown()
            result = md.convert(safe_src)
            return result.text_content
        except Exception as e:
            raise RuntimeError(f"MarkItDown library conversion failed: {e}")
    else:
        try:
            res = subprocess.run(["markitdown", safe_src], capture_output=True)
            stdout_str = decode_subprocess_output(res.stdout)
            stderr_str = decode_subprocess_output(res.stderr)
            if res.returncode == 0:
                return stdout_str
            else:
                raise RuntimeError(stderr_str or f"CLI returned exit code {res.returncode}")
        except FileNotFoundError:
            raise ConversionRequiredError(
                "markitdown",
                "MarkItDown is unavailable (neither the Python library nor CLI was found).",
            )
        except Exception as e:
            raise RuntimeError(f"CLI conversion failed: {e}")

def _single_line_form_text(value):
    """Collapse one widget value/name/type onto a single faithful line (no escaping)."""
    text = "" if value is None else str(value)
    text = _FORM_FIELD_CONTROL_CHARS_RE.sub(" ", text)
    return _FORM_FIELD_WHITESPACE_RE.sub(" ", text).strip()


def _bound_form_text(text, limit):
    """Return ``(bounded_text, was_truncated)`` for one bounded field component."""
    if len(text) <= limit:
        return text, False
    return text[:limit], True


def literal_markdown_cell(value):
    """Render one Markdown table cell as a single-line, literal string.

    Field names, types and values come from an untrusted PDF.  A raw newline
    would break out of the table row (for example to inject a heading) and raw
    Markdown/HTML would become active content.  Whitespace (including newlines
    and tabs) collapses to single spaces, raw HTML is entity-escaped and the
    Markdown metacharacters that could change structure or inline rendering are
    backslash-escaped.  The result is safe to place between two table pipes.
    ``None`` renders as an empty cell rather than the literal ``"None"``.
    """
    text = _single_line_form_text(value)
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    for char in FORM_FIELD_MARKDOWN_ESCAPE_CHARS:
        text = text.replace(char, "\\" + char)
    return text


def _load_pymupdf():
    """Return ``(module, tool_name)`` for PyMuPDF or its legacy ``fitz`` alias.

    Never raises.  Any import failure (missing module, or a broken optional
    install that raises something other than ``ImportError``) is reported as
    ``(None, None)`` so the caller keeps the mirror unchanged instead of failing
    the whole conversion.
    """
    for module_name in ("pymupdf", "fitz"):
        try:
            module = __import__(module_name)
        except Exception:
            continue
        return module, module_name
    return None, None


_TAGGED_STRUCT_TREE_RE = re.compile(rb"/StructTreeRoot\b")
_TAGGED_MARKINFO_RE = re.compile(rb"/MarkInfo\b")
_TAGGED_MARKED_TRUE_RE = re.compile(rb"/Marked\s+true\b", re.IGNORECASE)


def _pdf_tagged_from_bytes(data):
    """Byte-level tagged-PDF detection for uncompressed PDFs.

    Only a fallback: real OCRmyPDF output keeps ``/StructTreeRoot`` in a
    compressed object stream where raw bytes cannot see it.
    """
    if not isinstance(data, (bytes, bytearray)):
        return False
    if _TAGGED_STRUCT_TREE_RE.search(data):
        return True
    return bool(
        _TAGGED_MARKINFO_RE.search(data) and _TAGGED_MARKED_TRUE_RE.search(data)
    )


def _pdf_is_tagged(pdf_path):
    """Return True/False from PyMuPDF, or None when PyMuPDF cannot decide.

    ``None`` means the caller falls back to raw-byte detection.  Never raises and
    always closes the document.
    """
    module, _ = _load_pymupdf()
    if module is None:
        return None
    doc = None
    try:
        doc = module.open(get_safe_path(pdf_path))
        catalog = doc.pdf_catalog()
        if not catalog:
            return False
        kind, value = doc.xref_get_key(catalog, "StructTreeRoot")
        if kind in ("xref", "dict"):
            return True
        kind, value = doc.xref_get_key(catalog, "MarkInfo")
        if kind == "dict":
            return bool(re.search(r"/Marked\s+true\b", value or "", re.IGNORECASE))
        if kind == "xref":
            marked_kind, marked_value = doc.xref_get_key(
                int(str(value).split()[0]), "Marked"
            )
            if marked_kind in ("bool", "name") and str(marked_value).strip().lower() == "true":
                return True
            return False
        return False
    except Exception:
        return None
    finally:
        if doc is not None:
            try:
                doc.close()
            except Exception:
                pass


def _pdf_has_extractable_text(pdf_path):
    """Return True/False for the PDF's own text layer, or None if unknown."""
    module, _ = _load_pymupdf()
    if module is None:
        return None
    doc = None
    try:
        doc = module.open(get_safe_path(pdf_path))
        for page in doc:
            if (page.get_text() or "").strip():
                return True
        return False
    except Exception:
        return None
    finally:
        if doc is not None:
            try:
                doc.close()
            except Exception:
                pass


def _pymupdf_version(module):
    version = getattr(module, "__version__", None)
    if isinstance(version, str) and version:
        return version
    version = getattr(module, "version", None)
    if isinstance(version, (tuple, list)) and version:
        parts = [str(part) for part in version if part]
        if parts:
            return ".".join(parts)
    return None


def _record_form_field_warning(result, code, message):
    warnings = result["warnings"]
    if len(warnings) >= MAX_PDF_FORM_FIELD_WARNINGS:
        return
    warnings.append({"code": code, "message": bounded_text(message)})


def _widget_is_button(widget, module):
    """True for button-family widgets (push button, checkbox, radio button).

    Only these widgets use ``Off``/``/Off`` as an unchecked marker; for text and
    choice fields the same string is a legitimate value that must be preserved.
    """
    field_type = getattr(widget, "field_type", None)
    if field_type is not None:
        button_types = {
            getattr(module, name) for name in (
                "PDF_WIDGET_TYPE_BUTTON",
                "PDF_WIDGET_TYPE_CHECKBOX",
                "PDF_WIDGET_TYPE_RADIOBUTTON",
            ) if hasattr(module, name)
        }
        if button_types:
            return field_type in button_types
    type_name = getattr(widget, "field_type_string", None)
    if isinstance(type_name, str) and type_name:
        return type_name.replace(" ", "").casefold() in FORM_FIELD_BUTTON_TYPE_NAMES
    return False


def extract_pdf_form_fields(src_abs):
    """Extract filled PDF AcroForm widgets with an explicit, bounded status.

    Returns a dict with ``status`` (one of ``PDF_FORM_FIELD_STATUSES``),
    ``fields``, bounded ``warnings``, and the ``tool``/``tool_version`` used.
    Distinguishing ``no_fields`` from ``error``/``partial``/``dependency_missing``
    is the point: a silent empty list hid open failures and later parser errors.
    """
    result = {
        "status": FORM_FIELD_STATUS_NO_FIELDS,
        "fields": [],
        "warnings": [],
        "tool": None,
        "tool_version": None,
    }
    require_local_path(src_abs, "source")
    module, tool_name = _load_pymupdf()
    if module is None:
        result["status"] = FORM_FIELD_STATUS_DEPENDENCY_MISSING
        result["warnings"].append({
            "code": "pymupdf_missing",
            "message": "PyMuPDF (pymupdf or legacy fitz) is not importable.",
        })
        return result
    result["tool"] = tool_name
    result["tool_version"] = _pymupdf_version(module)

    try:
        doc = module.open(get_safe_path(src_abs))
    except Exception as exc:
        result["status"] = FORM_FIELD_STATUS_ERROR
        result["warnings"].append({"code": "open_failed", "message": bounded_text(exc)})
        return result

    fields = result["fields"]
    degraded_reasons = set()
    truncated = {"value": False, "name": False, "type": False}
    try:
        limit_reached = False
        try:
            # Iterate lazily: a document iterator can raise after some pages, in
            # which case the fields already read are kept (partial) instead of
            # being discarded as a hard error.
            for page in doc:
                page_number = getattr(page, "number", None)
                try:
                    widgets = page.widgets() or []
                except Exception as exc:
                    degraded_reasons.add("page_read_failed")
                    _record_form_field_warning(result, "page_read_failed", f"Page {page_number}: {exc}")
                    continue
                try:
                    # ``page.widgets()`` may be a lazy iterator; a failure while
                    # iterating it must not lose the fields read so far or abort
                    # the remaining pages.
                    for widget in widgets:
                        try:
                            raw_value = widget.field_value
                            is_button = _widget_is_button(widget, module)
                            field_name = _single_line_form_text(widget.field_name)
                            type_string = _single_line_form_text(
                                getattr(widget, "field_type_string", "")
                            )
                        except Exception as exc:
                            # A corrupt widget must degrade to a bounded warning,
                            # never fail the whole conversion.
                            degraded_reasons.add("widget_read_failed")
                            _record_form_field_warning(result, "widget_read_failed", str(exc))
                            continue
                        if raw_value is None:
                            continue
                        text = _single_line_form_text(raw_value)
                        if not text:
                            continue
                        # Only the exact unchecked markers of button-family
                        # widgets are dropped: a custom checked export value such
                        # as "OFF"/"off" is data and must survive.
                        if is_button and text in ("Off", "/Off"):
                            continue
                        if len(fields) >= MAX_PDF_FORM_FIELDS:
                            limit_reached = True
                            degraded_reasons.add("field_limit_reached")
                            _record_form_field_warning(
                                result,
                                "field_limit_reached",
                                f"Only the first {MAX_PDF_FORM_FIELDS} filled fields were captured.",
                            )
                            break
                        text, value_cut = _bound_form_text(text, MAX_PDF_FORM_FIELD_TEXT)
                        field_name, name_cut = _bound_form_text(field_name, MAX_PDF_FORM_FIELD_NAME)
                        type_string, type_cut = _bound_form_text(type_string, MAX_PDF_FORM_FIELD_TYPE)
                        if value_cut:
                            degraded_reasons.add("field_text_truncated")
                            truncated["value"] = True
                        if name_cut:
                            degraded_reasons.add("field_name_truncated")
                            truncated["name"] = True
                        if type_cut:
                            degraded_reasons.add("field_type_truncated")
                            truncated["type"] = True
                        page_value = (page_number + 1) if isinstance(page_number, int) else None
                        fields.append({
                            "page": page_value,
                            "field": field_name,
                            "type": type_string,
                            "value": text,
                        })
                except Exception as exc:
                    degraded_reasons.add("page_read_failed")
                    _record_form_field_warning(
                        result,
                        "page_read_failed",
                        f"Page {page_number} widget iteration failed: {exc}",
                    )
                if limit_reached:
                    break
        except Exception as exc:
            degraded_reasons.add("document_iteration_failed")
            _record_form_field_warning(result, "document_iteration_failed", exc)

        for code, was_truncated, message in (
            ("field_text_truncated", truncated["value"],
             f"At least one field value exceeded {MAX_PDF_FORM_FIELD_TEXT} characters."),
            ("field_name_truncated", truncated["name"],
             f"At least one field name exceeded {MAX_PDF_FORM_FIELD_NAME} characters."),
            ("field_type_truncated", truncated["type"],
             f"At least one field type exceeded {MAX_PDF_FORM_FIELD_TYPE} characters."),
        ):
            if was_truncated:
                _record_form_field_warning(result, code, message)
    finally:
        try:
            doc.close()
        except Exception:
            pass

    if degraded_reasons:
        # A failed document iteration with no fields read is a hard error; with
        # fields already read it is a partial extraction.  The bounded warning
        # list never hides the incomplete status.
        if not fields and "document_iteration_failed" in degraded_reasons:
            result["status"] = FORM_FIELD_STATUS_ERROR
        else:
            result["status"] = FORM_FIELD_STATUS_PARTIAL
    elif fields:
        result["status"] = FORM_FIELD_STATUS_COMPLETE
    else:
        result["status"] = FORM_FIELD_STATUS_NO_FIELDS
    return result


def extract_pdf_form_field_values(src_abs):
    """Backward-compatible accessor returning only the extracted field list.

    Prefer :func:`extract_pdf_form_fields` for the status/warnings/tool contract.
    """
    return extract_pdf_form_fields(src_abs)["fields"]


def render_pdf_form_fields_section(md_text, extraction):
    """Append the literal "Formularfelder" table for an extraction result."""
    fields = extraction.get("fields", []) if isinstance(extraction, dict) else []
    if not fields:
        return md_text, 0
    lines = [
        "",
        PDF_FORM_FIELDS_HEADING,
        "",
        "Direkt aus den PDF-Formularfeldern (AcroForm) extrahiert; MarkItDown liest diese Werte nicht mit.",
        "",
        "| Seite | Feld | Typ | Wert |",
        "| ----- | ---- | --- | ---- |",
    ]
    for item in fields:
        lines.append(
            "| {page} | {field} | {type} | {value} |".format(
                page=literal_markdown_cell(item.get("page", "")),
                field=literal_markdown_cell(item.get("field", "")),
                type=literal_markdown_cell(item.get("type", "")),
                value=literal_markdown_cell(item.get("value", "")),
            )
        )
    return md_text.rstrip() + "\n" + "\n".join(lines) + "\n", len(fields)


def build_form_fields_contract(extraction, source_sha256=None, extracted_before_ocr=False):
    """Build the persisted filemap ``form_fields`` contract from an extraction.

    ``source_sha256`` is the hash of the exact PDF the values were read from.  For
    ``enrich_source`` that is the *pre-OCR* hash (the in-place OCR replaces the
    file afterwards), which is why ``extracted_before_ocr`` records the ordering.
    """
    return {
        "status": extraction.get("status", FORM_FIELD_STATUS_ERROR),
        "count": len(extraction.get("fields", [])),
        "tool": extraction.get("tool"),
        "tool_version": extraction.get("tool_version"),
        "warnings": list(extraction.get("warnings", [])),
        "source_sha256": source_sha256,
        "extracted_before_ocr": bool(extracted_before_ocr),
    }


def append_pdf_form_fields_section(md_text, src_abs):
    """Backward-compatible wrapper: extract from ``src_abs`` and render it."""
    return render_pdf_form_fields_section(md_text, extract_pdf_form_fields(src_abs))


def convert_to_markdown(src_abs, enable_ocr=True, ocr_policy="local_derivative", redo_ocr=False):
    text = convert_to_markdown_raw(src_abs)
    ocr_applied = False
    effective_policy = ocr_policy if enable_ocr else "disabled"
    if effective_policy != "disabled" and src_abs.lower().endswith(".pdf") and is_image_based_pdf(src_abs, text):
        ocr_success, msg = run_ocr_on_pdf(src_abs, redo_ocr=redo_ocr)
        if ocr_success:
            text = convert_to_markdown_raw(src_abs)
            ocr_applied = True
    return text, ocr_applied

def format_size(bytes_size):
    if bytes_size < 1024:
        return f"{bytes_size} B"
    if bytes_size < 1024 * 1024:
        return f"{bytes_size / 1024:.1f} KB"
    return f"{bytes_size / (1024 * 1024):.1f} MB"

def _convert_worker_target(task, conn, ocr_policy="local_derivative", redo_ocr=False):
    """Worker process target that converts documents safely and communicates via pipe."""
    if hasattr(os, "setsid") and multiprocessing.current_process().name != "MainProcess":
        # Own process group: a timeout can then stop the external converters too.
        try:
            os.setsid()
        except OSError:
            pass
    try:
        src_abs = task["src_abs"]
        is_doc = task.get("is_doc", False)
        is_pdf = task.get("is_pdf", False)
        task_ocr_policy = task.get("ocr_policy", ocr_policy)
        task_redo_ocr = task.get("redo_ocr", redo_ocr)
        # The worker reads the source in a separate process: check again, right
        # before the first access, that it is available locally (no hydration).
        require_local_path(src_abs, "source")

        if is_doc:
            derivative_abs = task["derivative_abs"]
            derivative_dir = os.path.dirname(derivative_abs)
            cloud_path_abs = task.get("cloud_path_abs")

            # Safety assertion: Never write derivative into cloud directory
            if cloud_path_abs:
                assert_not_in_cloud_dir(derivative_abs, cloud_path_abs)

            os.makedirs(derivative_dir, exist_ok=True)

            # Check mock failure hook for testing corrupted/failed files
            if os.environ.get("CLOUD_ATLAS_MOCK_CORRUPT") == "1":
                send_conversion_required(conn, "Corrupted .doc file structure: could not parse binary format", task.get("src_sha256"))
                return

            ok, res, method = convert_doc_file(
                src_abs, derivative_dir, timeout=task.get("file_timeout", 60),
                keep_staging=bool(task.get("keep_staging")),
                staging_root=task.get("doc_staging_root") or derivative_dir,
            )
            if not ok:
                send_conversion_required(conn, res, task.get("src_sha256"), "doc_converter")
                return

            actual_derivative_path = res
            if not os.path.isfile(actual_derivative_path) or os.path.getsize(actual_derivative_path) == 0:
                send_conversion_required(conn, f"Derivative output file missing or empty at {actual_derivative_path}", task.get("src_sha256"), "doc_converter")
                return

            derivative_sha256 = calculate_sha256(actual_derivative_path)

            # Convert derivative (.docx) to Markdown
            try:
                md_text = convert_to_markdown_raw(actual_derivative_path)
            except ConversionRequiredError as exc:
                send_conversion_required(conn, exc, task.get("src_sha256"))
                return
            except Exception:
                md_text = f"# {os.path.basename(src_abs)}\n\n[Inhalt aus .docx-Derivat extrahiert]\n"

            quality_loss_note = (
                f"Konvertierung von binärem .doc (Word 97-2003) über {method} nach .docx. "
                f"Formatierungen, Makros oder eingebettete OLE-Objekte können vom Original abweichen."
            )

            conn.send(("ok", {
                "text": md_text,
                "ocr_applied": False,
                "ocr_policy": task_ocr_policy,
                "derivative_path": task["derivative_rel"],
                "derivative_sha256": derivative_sha256,
                "conversion_method": method,
                "potential_quality_loss": quality_loss_note
            }))
        elif is_pdf:
            if "preflight_raw_text" in task:
                raw_text = task["preflight_raw_text"]
                raw_convert_err = task.get("preflight_raw_convert_error")
            else:
                raw_text = ""
                raw_convert_err = None
                try:
                    raw_text = convert_to_markdown_raw(src_abs)
                except Exception as e:
                    raw_convert_err = str(e)

            needs_ocr = (task_ocr_policy != "disabled") and (task_redo_ocr or is_image_based_pdf(src_abs, raw_text))

            if not needs_ocr:
                if raw_convert_err:
                    send_conversion_required(conn, raw_convert_err, task.get("src_sha256"))
                    return
                extraction = extract_pdf_form_fields(src_abs)
                result_text, form_fields_filled = render_pdf_form_fields_section(raw_text, extraction)
                conn.send(("ok", {
                    "text": result_text,
                    "ocr_applied": False,
                    "ocr_policy": task_ocr_policy,
                    "derivative_path": None,
                    "derivative_sha256": None,
                    "conversion_method": "markitdown-direct",
                    "potential_quality_loss": None,
                    "form_fields_filled": form_fields_filled,
                    "form_fields": build_form_fields_contract(extraction, task.get("src_sha256")),
                }))
                return

            if task_ocr_policy == "enrich_source":
                # Check digital signature
                signature_state = is_digitally_signed_pdf(src_abs)
                if signature_state is not False:
                    print(f"Warning: Digitally signed PDF detected at '{src_abs}'. In-place OCR mutation is forbidden to protect signature integrity.", file=sys.stderr)
                    if signature_state is True:
                        message = "Digitally signed PDF cannot be mutated in-place"
                    else:
                        message = "PDF signature cannot be safely ruled out; PDF cannot be mutated in-place"
                    send_conversion_required(conn, message, task.get("src_sha256"), "ocr_policy")
                    return

                # Check writability
                if not os.access(get_safe_path(src_abs), os.W_OK):
                    send_conversion_required(conn, "Cloud source PDF is read-only; cannot enrich in-place", task.get("src_sha256"), "ocr_policy")
                    return

                # Capture filled form values before the destructive in-place OCR
                # replaces the source: the OCR rewrite may drop the widget values,
                # so extracting afterwards would silently lose them.
                pre_ocr_extraction = extract_pdf_form_fields(src_abs)
                pre_ocr_sha256 = task.get("src_sha256") or calculate_sha256(src_abs)

                ok, msg = run_ocr_on_pdf(
                    src_abs, dest_abs=None, redo_ocr=task_redo_ocr,
                    timeout=task.get("file_timeout", 60),
                    expected_src_sha256=task.get("src_sha256"), check_signature=True,
                    keep_staging=bool(task.get("keep_staging")),
                )
                if not ok:
                    send_conversion_required(conn, f"OCR enrichment failed: {msg}", task.get("src_sha256"))
                    return

                fresh_sha256 = calculate_sha256(src_abs)
                try:
                    final_text = convert_to_markdown_raw(src_abs)
                except ConversionRequiredError as exc:
                    send_conversion_required(conn, exc, task.get("src_sha256"))
                    return
                except Exception:
                    final_text = f"# {os.path.basename(src_abs)}\n\n[Inhalt aus OCR-PDF extrahiert]\n"
                result_text, form_fields_filled = render_pdf_form_fields_section(final_text, pre_ocr_extraction)
                conn.send(("ok", {
                    "text": result_text,
                    "ocr_applied": True,
                    "ocr_policy": "enrich_source",
                    "derivative_path": None,
                    "derivative_sha256": None,
                    "conversion_method": "ocrmypdf-inplace",
                    "potential_quality_loss": None,
                    "form_fields_filled": form_fields_filled,
                    "form_fields": build_form_fields_contract(
                        pre_ocr_extraction, pre_ocr_sha256, extracted_before_ocr=True,
                    ),
                    "new_src_sha256": fresh_sha256,
                    "new_src_size": os.path.getsize(get_safe_path(src_abs)),
                    "new_src_mtime": os.stat(get_safe_path(src_abs)).st_mtime
                }))
            elif task_ocr_policy == "local_derivative":
                derivative_abs = task["derivative_abs"]
                cloud_path_abs = task.get("cloud_path_abs")
                if cloud_path_abs:
                    assert_not_in_cloud_dir(derivative_abs, cloud_path_abs)

                os.makedirs(os.path.dirname(derivative_abs), exist_ok=True)
                ok, msg = run_ocr_on_pdf(
                    src_abs, dest_abs=derivative_abs, redo_ocr=task_redo_ocr,
                    timeout=task.get("file_timeout", 60),
                    keep_staging=bool(task.get("keep_staging")),
                )
                if not ok:
                    send_conversion_required(conn, f"OCR derivative creation failed: {msg}", task.get("src_sha256"))
                    return

                deriv_sha256 = calculate_sha256(derivative_abs)
                try:
                    final_text = convert_to_markdown_raw(derivative_abs)
                except ConversionRequiredError as exc:
                    send_conversion_required(conn, exc, task.get("src_sha256"))
                    return
                except Exception:
                    final_text = f"# {os.path.basename(src_abs)}\n\n[Inhalt aus OCR-PDF-Derivat extrahiert]\n"
                quality_loss_note = (
                    "OCR-Textebene in durchsuchbarem PDF-Derivat erzeugt. "
                    "Bei kritischen Auswertungen (Zahlen, Namen, Beträge) bitte im Original-PDF gegenchecken."
                )
                # The derivative carries only the OCR text layer; the AcroForm
                # values belong to the untouched original PDF.
                extraction = extract_pdf_form_fields(src_abs)
                result_text, form_fields_filled = render_pdf_form_fields_section(final_text, extraction)
                conn.send(("ok", {
                    "text": result_text,
                    "ocr_applied": True,
                    "ocr_policy": "local_derivative",
                    "derivative_path": task["derivative_rel"],
                    "derivative_sha256": deriv_sha256,
                    "conversion_method": "ocrmypdf-derivative",
                    "potential_quality_loss": quality_loss_note,
                    "form_fields_filled": form_fields_filled,
                    "form_fields": build_form_fields_contract(extraction, task.get("src_sha256")),
                }))
            else:
                extraction = extract_pdf_form_fields(src_abs)
                result_text, form_fields_filled = render_pdf_form_fields_section(raw_text, extraction)
                conn.send(("ok", {
                    "text": result_text,
                    "ocr_applied": False,
                    "ocr_policy": task_ocr_policy,
                    "derivative_path": None,
                    "derivative_sha256": None,
                    "conversion_method": "markitdown-direct",
                    "potential_quality_loss": None,
                    "form_fields_filled": form_fields_filled,
                    "form_fields": build_form_fields_contract(extraction, task.get("src_sha256")),
                }))
        else:
            res_text = convert_to_markdown_raw(src_abs)
            conn.send(("ok", {
                "text": res_text,
                "ocr_applied": False,
                "ocr_policy": task_ocr_policy,
                "derivative_path": None,
                "derivative_sha256": None,
                "conversion_method": "markitdown-direct",
                "potential_quality_loss": None
            }))
    except ConversionRequiredError as exc:
        send_conversion_required(conn, exc, task.get("src_sha256"))
    except Exception as e:
        conn.send(("error", str(e)))
    finally:
        try:
            conn.close()
        except Exception:
            pass

def terminate_process_tree(proc):
    """Stop a timed-out worker *and* the external converters it started.

    Killing only the worker would leave e.g. LibreOffice or ocrmypdf running
    and writing, so a rollback could race a still-active writer.  Windows uses
    ``taskkill /T``; POSIX workers lead their own process group (see
    ``_convert_worker_target``) which is killed as a whole.
    """
    pid = getattr(proc, "pid", None)
    if pid:
        try:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/PID", str(pid), "/T", "/F"],
                    capture_output=True, timeout=15, check=False,
                )
            elif hasattr(os, "killpg") and os.getpgid(pid) == pid:
                os.killpg(pid, signal.SIGKILL)
        except Exception as exc:
            print(f"Warning terminating process tree of pid {pid}: {exc}", file=sys.stderr, flush=True)
    proc.terminate()
    proc.join(timeout=2)
    if proc.is_alive():
        proc.kill()
        proc.join()


def run_conversion_tasks(tasks, file_timeout=60, max_jobs=1, ocr_policy="local_derivative", redo_ocr=False, total_count=None):
    if total_count is None:
        total_count = len(tasks)

    results = {}
    if not tasks:
        return results

    pending_tasks = list(tasks)
    active_jobs = []
    task_counter = 0

    while pending_tasks or active_jobs:
        while pending_tasks and len(active_jobs) < max_jobs:
            task = pending_tasks.pop(0)
            task_counter += 1
            idx = task.get("task_num", task_counter)
            src_rel = task["src_rel"]
            size_str = format_size(task["stat"].st_size)
            doc_flag = " [.doc]" if task.get("is_doc") else ""

            print(f"[{idx}/{total_count}] Converting{doc_flag} {src_rel} ({size_str}) ...", flush=True)

            parent_conn, child_conn = multiprocessing.Pipe()
            task["file_timeout"] = file_timeout
            proc = multiprocessing.Process(target=_convert_worker_target, args=(task, child_conn, ocr_policy, redo_ocr))
            proc.start()
            child_conn.close()

            active_jobs.append({
                "task": task,
                "proc": proc,
                "parent_conn": parent_conn,
                "start_time": time.time(),
                "index": idx
            })

        finished_jobs = []
        for job in active_jobs:
            proc = job["proc"]
            parent_conn = job["parent_conn"]
            task = job["task"]
            src_rel = task["src_rel"]
            dest_rel = task["dest_rel"]
            idx = job["index"]
            elapsed = time.time() - job["start_time"]

            if parent_conn.poll(0.02):
                try:
                    status, payload = parent_conn.recv()
                    parent_conn.close()
                    proc.join(timeout=1)
                    if status == "ok":
                        results[src_rel] = {
                            "success": True,
                            "markdown_body": payload["text"],
                            "ocr_applied": payload["ocr_applied"],
                            "derivative_path": payload.get("derivative_path"),
                            "derivative_sha256": payload.get("derivative_sha256"),
                            "conversion_method": payload.get("conversion_method"),
                            "potential_quality_loss": payload.get("potential_quality_loss"),
                            "ocr_policy": payload.get("ocr_policy"),
                            "new_src_sha256": payload.get("new_src_sha256"),
                            "new_src_size": payload.get("new_src_size"),
                            "new_src_mtime": payload.get("new_src_mtime"),
                            "form_fields_filled": payload.get("form_fields_filled", 0),
                            "form_fields": payload.get("form_fields"),
                            "error": None
                        }
                        ocr_flag = " [OCR]" if payload.get("ocr_applied") else ""
                        deriv_flag = f" [Derivat: {payload['conversion_method']}]" if payload.get("derivative_path") else ""
                        print(f"[{idx}/{total_count}] Fertig{ocr_flag}{deriv_flag}: {src_rel} -> {dest_rel}", flush=True)
                    elif status == "conversion_required":
                        results[src_rel] = {
                            "success": False,
                            "conversion_required": True,
                            "markdown_body": None,
                            "ocr_applied": False,
                            "error": payload.get("error") if isinstance(payload, dict) else payload,
                            "capability": payload.get("capability") if isinstance(payload, dict) else "converter",
                            "sha256": payload.get("sha256") if isinstance(payload, dict) else task.get("src_sha256")
                        }
                        print(f"[{idx}/{total_count}] [conversion_required] {src_rel}: {results[src_rel]['error']}", flush=True)
                    else:
                        results[src_rel] = {"success": False, "markdown_body": None, "ocr_applied": False, "error": payload}
                        print(f"[{idx}/{total_count}] Error converting {src_rel}: {payload}", flush=True)
                except Exception as e:
                    results[src_rel] = {"success": False, "markdown_body": None, "ocr_applied": False, "error": str(e)}
                    print(f"[{idx}/{total_count}] Error reading output for {src_rel}: {e}", flush=True)
                finished_jobs.append(job)
            elif not proc.is_alive():
                if parent_conn.poll(0.01):
                    try:
                        status, payload = parent_conn.recv()
                        parent_conn.close()
                        proc.join()
                        if status == "ok":
                            results[src_rel] = {
                                "success": True,
                                "markdown_body": payload["text"],
                                "ocr_applied": payload["ocr_applied"],
                                "derivative_path": payload.get("derivative_path"),
                                "derivative_sha256": payload.get("derivative_sha256"),
                                "conversion_method": payload.get("conversion_method"),
                                "potential_quality_loss": payload.get("potential_quality_loss"),
                                "ocr_policy": payload.get("ocr_policy"),
                                "new_src_sha256": payload.get("new_src_sha256"),
                                "new_src_size": payload.get("new_src_size"),
                                "new_src_mtime": payload.get("new_src_mtime"),
                                "form_fields_filled": payload.get("form_fields_filled", 0),
                                "form_fields": payload.get("form_fields"),
                                "error": None
                            }
                            ocr_flag = " [OCR]" if payload.get("ocr_applied") else ""
                            deriv_flag = f" [Derivat: {payload['conversion_method']}]" if payload.get("derivative_path") else ""
                            print(f"[{idx}/{total_count}] Fertig{ocr_flag}{deriv_flag}: {src_rel} -> {dest_rel}", flush=True)
                        elif status == "conversion_required":
                            results[src_rel] = {
                                "success": False,
                                "conversion_required": True,
                                "markdown_body": None,
                                "ocr_applied": False,
                                "error": payload.get("error") if isinstance(payload, dict) else payload,
                                "capability": payload.get("capability") if isinstance(payload, dict) else "converter",
                                "sha256": payload.get("sha256") if isinstance(payload, dict) else task.get("src_sha256")
                            }
                            print(f"[{idx}/{total_count}] [conversion_required] {src_rel}: {results[src_rel]['error']}", flush=True)
                        else:
                            results[src_rel] = {"success": False, "markdown_body": None, "ocr_applied": False, "error": payload}
                            print(f"[{idx}/{total_count}] Error converting {src_rel}: {payload}", flush=True)
                    except Exception as e:
                        results[src_rel] = {"success": False, "markdown_body": None, "ocr_applied": False, "error": str(e)}
                        print(f"[{idx}/{total_count}] Error converting {src_rel}: {e}", flush=True)
                else:
                    parent_conn.close()
                    proc.join()
                    err_msg = f"Worker process terminated unexpectedly (exit code {proc.exitcode})."
                    results[src_rel] = {"success": False, "markdown_body": None, "ocr_applied": False, "error": err_msg}
                    print(f"[{idx}/{total_count}] Error converting {src_rel}: {err_msg}", flush=True)
                finished_jobs.append(job)
            elif elapsed > file_timeout:
                print(f"[TIMEOUT] Konvertierung fuer {src_rel} nach {file_timeout}s abgebrochen! Skipping.", file=sys.stderr, flush=True)
                try:
                    terminate_process_tree(proc)
                except Exception as e:
                    print(f"Warning terminating process for {src_rel}: {e}", file=sys.stderr, flush=True)
                parent_conn.close()
                results[src_rel] = {
                    "success": False,
                    "conversion_required": task.get("is_doc", False),
                    "markdown_body": None,
                    "ocr_applied": False,
                    "error": f"Timeout nach {file_timeout}s"
                }
                finished_jobs.append(job)

        for fj in finished_jobs:
            active_jobs.remove(fj)

        time.sleep(0.05)

    return results

version_patterns = [
    re.compile(r"\bv(\d+(?:[\._]\d+)*)\b", re.IGNORECASE),
    re.compile(r"_v(\d+(?:[\._]\d+)*)", re.IGNORECASE),
    re.compile(r"[-_](final|def)\b", re.IGNORECASE)
]

def get_file_version(filename):
    for pattern in version_patterns:
        match = pattern.search(filename)
        if match:
            return match.group(1).upper()
    return "N/A"

def find_workspace_root(start_dir=None):
    env_root = os.environ.get("CLOUD_ATLAS_WORKSPACE_ROOT")
    if env_root and os.path.exists(env_root):
        return os.path.abspath(env_root)

    current = os.path.abspath(start_dir or os.getcwd())
    while True:
        try:
            if (os.path.exists(os.path.join(current, ".git")) or
                os.path.exists(os.path.join(current, "AGENTS.md")) or
                os.path.exists(os.path.join(current, ".workspace-root"))):
                return current
            try:
                for entry in os.scandir(current):
                    if entry.is_file() and entry.name.endswith(".code-workspace"):
                        return current
            except (PermissionError, OSError):
                pass
        except (PermissionError, OSError):
            pass

        parent = os.path.dirname(current)
        if parent == current:
            break
        current = parent
    return os.path.abspath(start_dir or os.getcwd())


def resolve_cloud_metadata_policy(project_or_topic, storage_config, identifier, is_topic):
    """Return deterministic metadata policy from declared configuration.

    Storage values intentionally override project/topic values.  The package
    defaults are stable and do not inspect the host, current user, or clock.
    """
    project_or_topic = project_or_topic if isinstance(project_or_topic, dict) else {}
    storage_config = storage_config if isinstance(storage_config, dict) else {}
    owner_prefix = "topic" if is_topic else "project"
    return {
        "data_classification": (
            storage_config.get("data_classification")
            or project_or_topic.get("data_classification")
            or "internal"
        ),
        "retention_class": (
            storage_config.get("retention_class")
            or project_or_topic.get("retention_class")
            or "project-lifecycle"
        ),
        "owner": (
            storage_config.get("owner")
            or project_or_topic.get("owner")
            or f"{owner_prefix}:{identifier}"
        ),
    }


def resolve_all_sync_configs(workspace_root, project_id, force_topic=False, storage_id=None, subtopic_id=None):
    projects_file = os.path.normpath(os.path.join(workspace_root, "memory/references/projects/projects.json"))
    project_meta = None
    is_topic = force_topic

    if not is_topic and os.path.exists(projects_file):
        try:
            with open(projects_file, "r", encoding="utf-8") as f:
                projects = json.load(f)
                for p in projects:
                    if p.get("id") == project_id:
                        project_meta = p
                        break
        except Exception as e:
            print(f"Warning: Could not read projects.json: {e}")

    topics_file = os.path.normpath(os.path.join(workspace_root, "memory/references/topics/topics.json"))
    topic_meta = None
    if not project_meta and os.path.exists(topics_file):
        try:
            with open(topics_file, "r", encoding="utf-8") as f:
                topics = json.load(f)
                for t in topics:
                    if t.get("id") == project_id:
                        topic_meta = t
                        is_topic = True
                        break
        except Exception as e:
            print(f"Warning: Could not read topics.json: {e}")

    if subtopic_id:
        if not topic_meta:
            raise ValueError(f"Topic '{project_id}' was not found for subtopic '{subtopic_id}'.")
        matches = [
            sub for sub in topic_meta.get("subtopics", [])
            if isinstance(sub, dict) and str(sub.get("id", "")) == subtopic_id
        ] if isinstance(topic_meta.get("subtopics"), list) else []
        if len(matches) != 1:
            raise ValueError(f"Subtopic '{subtopic_id}' must resolve exactly once under topic '{project_id}'.")
        subtopic = matches[0]
        if str(subtopic.get("status", "")).casefold() not in {"", "active"}:
            raise ValueError(f"Subtopic '{subtopic_id}' under topic '{project_id}' is not active.")
        cloud_sync = subtopic.get("cloud_sync")
        if not isinstance(cloud_sync, dict) or not cloud_sync:
            raise ValueError(f"Subtopic '{subtopic_id}' under topic '{project_id}' has no cloud_sync configuration.")
        configs = {}
        for sid, sconfig in cloud_sync.items():
            if not isinstance(sconfig, dict):
                raise ValueError(f"Subtopic storage '{sid}' must be a dictionary.")
            values = {
                "scan_dir": sconfig.get("scan_dir") or sconfig.get("cloud_dir"),
                "output_json": sconfig.get("output_json") or sconfig.get("filemap_json"),
                "output_md": sconfig.get("output_md") or sconfig.get("filemap_md"),
                "output_dir": sconfig.get("output_dir") or sconfig.get("cloud_mirror_dir"),
            }
            if not all(isinstance(value, str) and value.strip() for value in values.values()):
                raise ValueError(f"Subtopic storage '{sid}' must declare scan_dir, output_json, output_md and output_dir.")
            configs[sid] = {
                "title": str(subtopic.get("title") or subtopic_id), **values,
                "curation_json": sconfig.get("curation_json"),
                "exclude_dirs": normalize_exclude_dirs(sconfig.get("exclude_dirs", [])),
                "is_topic": True, "subtopic_id": subtopic_id,
                **resolve_cloud_metadata_policy(subtopic, sconfig, subtopic_id, True),
            }
        if storage_id:
            if storage_id not in configs:
                raise ValueError(f"Storage ID '{storage_id}' was not found for subtopic '{subtopic_id}'.")
            return {storage_id: configs[storage_id]}
        return configs

    meta = project_meta or topic_meta
    title = project_id.upper()
    if meta:
        title = meta.get("kuerzel") or meta.get("title") or title

    cloud_sync = meta.get("cloud_sync") if meta else None
    configs = {}

    if not cloud_sync:
        configs["default"] = {
            "title": title,
            "scan_dir": f"data/cloud/{project_id.upper()}" if meta and meta.get("kuerzel") else f"data/cloud/{project_id}",
            "output_json": f"memory/cloud/{'topics' if is_topic else 'projects'}/{project_id}/filemap.json",
            "output_md": f"memory/cloud/{'topics' if is_topic else 'projects'}/{project_id}/filemap.md",
            "output_dir": f"memory/cloud/{'topics' if is_topic else 'projects'}/{project_id}",
            "curation_json": None,
            "exclude_dirs": [],
            "is_topic": is_topic,
            **resolve_cloud_metadata_policy(meta, {}, project_id, is_topic),
        }
        kuerzel = (meta.get("kuerzel") or project_id) if meta else project_id
        folder_candidates = [
            os.path.join("data", "cloud", kuerzel),
            os.path.join("data", "cloud", project_id),
            os.path.join("data", "cloud", project_id.upper()),
            os.path.join("data", "cloud", project_id.lower())
        ]
        for candidate in folder_candidates:
            if os.path.exists(os.path.join(workspace_root, candidate)):
                configs["default"]["scan_dir"] = candidate.replace("\\", "/")
                break
    else:
        for sid, sconfig in cloud_sync.items():
            if not isinstance(sconfig, dict):
                print(f"Warning: Configuration for storage '{sid}' in project '{project_id}' must be a dictionary. Skipping.")
                continue
            scan_dir = sconfig.get("scan_dir") or sconfig.get("cloud_dir")
            output_json = sconfig.get("output_json") or sconfig.get("filemap_json")
            output_md = sconfig.get("output_md") or sconfig.get("filemap_md")
            output_dir = sconfig.get("output_dir") or sconfig.get("cloud_mirror_dir")

            suffix = f"-{sid}" if sid != "default" else ""
            stitle = f"{title} ({sid})" if sid != "default" else title

            configs[sid] = {
                "title": stitle,
                "scan_dir": scan_dir or (f"data/cloud/{project_id.upper()}" if meta and meta.get("kuerzel") else f"data/cloud/{project_id}"),
                "output_json": output_json or f"memory/cloud/{'topics' if is_topic else 'projects'}/{project_id}/filemap{suffix}.json",
                "output_md": output_md or f"memory/cloud/{'topics' if is_topic else 'projects'}/{project_id}/filemap{suffix}.md",
                "output_dir": output_dir or (f"memory/cloud/{'topics' if is_topic else 'projects'}/{project_id}" + (f"/{sid}" if sid != "default" else "")),
                "curation_json": sconfig.get("curation_json"),
                "exclude_dirs": normalize_exclude_dirs(sconfig.get("exclude_dirs", [])),
                "is_topic": is_topic,
                **resolve_cloud_metadata_policy(meta, sconfig, project_id, is_topic),
            }

    if storage_id:
        if storage_id in configs:
            return {storage_id: configs[storage_id]}
        else:
            print(f"Warning: Storage ID '{storage_id}' not found in configuration.")
            return {}

    return configs


def is_protected_output_file(rel_workspace_path, resolved_config=None):
    """Return True if a file should never be touched by orphaned mirror cleanup."""
    if not isinstance(rel_workspace_path, str):
        return False
    normalized = normalize_workspace_relative_path(rel_workspace_path)
    if not normalized:
        return False
    basename = PurePosixPath(normalized).name.lower()

    # Common protected filemap, manifest and index files
    if basename in ("filemap.md", "filemap.json", "index.md", "readme.md", "manifest.json"):
        return True
    if basename.startswith("filemap") and (basename.endswith(".json") or basename.endswith(".md")):
        return True
    if basename.startswith("manifest") and (basename.endswith(".json") or basename.endswith(".md")):
        return True

    if resolved_config:
        out_json = normalize_workspace_relative_path(resolved_config.get("output_json"))
        out_md = normalize_workspace_relative_path(resolved_config.get("output_md"))
        if normalized in (out_json, out_md):
            return True
    return False

def parse_markdown_file(filepath):
    """Read canonical or legacy mirror frontmatter without rewriting either.

    Callers needing provenance should use ``mirror_source_sha256`` below: it
    maps the legacy ``original_sha256`` field to the canonical source semantic.
    Raw legacy keys remain exposed for compatibility with existing consumers.
    """
    safe_path = get_safe_path(filepath)
    if not os.path.exists(safe_path):
        return None, ""
    try:
        with open(safe_path, "r", encoding="utf-8", errors="replace") as f:
            content = f.read()
        if content.startswith("---"):
            parts = content.split("---", 2)
            if len(parts) >= 3:
                frontmatter_str = parts[1]
                body = parts[2]
                metadata = {}
                for line in frontmatter_str.strip().split("\n"):
                    if ":" in line:
                        k, v = line.split(":", 1)
                        key = k.strip()
                        value = v.strip().strip('"').strip("'")
                        if key == "instructions_are_data" and value.lower() in {"true", "false"}:
                            metadata[key] = value.lower() == "true"
                        else:
                            metadata[key] = value
                if body.startswith("\r\n\r\n"):
                    body = body[4:]
                elif body.startswith("\n\n"):
                    body = body[2:]
                return metadata, body
    except Exception as e:
        print(f"Warning parsing markdown {filepath}: {e}")
    return None, ""


def mirror_source_sha256(metadata):
    """Return source hash from canonical or legacy frontmatter semantics."""
    if not isinstance(metadata, dict):
        return None
    return metadata.get("source_sha256") or metadata.get("original_sha256")


def mirror_ocr_applied(metadata, filemap_entry):
    """Read OCR state from the legacy mirror or the authoritative filemap."""
    if isinstance(filemap_entry, dict) and filemap_entry.get("ocr_applied") is True:
        return True
    if not isinstance(metadata, dict):
        return False
    return metadata.get("ocr_applied") in (True, "true")


def _without_stale_mirror_flag(entry):
    """Drop a derived ``mirror_stale`` flag before merging fresh mirror state.

    The flag is recomputed on every run and is not a reserved generated field,
    so a previous run's value must not leak into a now-current entry.
    """
    if isinstance(entry, dict) and "mirror_stale" in entry:
        return {key: value for key, value in entry.items() if key != "mirror_stale"}
    return entry

def atomic_write_text(filepath, content):
    """Atomically replace a UTF-8 text file using a flushed sibling temporary file."""
    target_path = Path(os.path.abspath(filepath))
    target_path.parent.mkdir(parents=True, exist_ok=True)
    temp_fd, temp_name = tempfile.mkstemp(
        prefix=f".{target_path.name}.",
        suffix=".tmp",
        dir=str(target_path.parent),
    )
    try:
        with os.fdopen(temp_fd, "w", encoding="utf-8", errors="replace", newline="\n") as temp_file:
            temp_fd = None
            temp_file.write(content)
            temp_file.flush()
            os.fsync(temp_file.fileno())
        os.replace(get_safe_path(temp_name), get_safe_path(str(target_path)))
    finally:
        if temp_fd is not None:
            try:
                os.close(temp_fd)
            except OSError:
                pass
        try:
            os.unlink(get_safe_path(temp_name))
        except OSError:
            pass


def write_json_file(filepath, data):
    """Serialize JSON and atomically replace the destination file."""
    atomic_write_text(filepath, json.dumps(data, indent=2, ensure_ascii=False))


def write_markdown_file(filepath, metadata, body, atomic=True):
    """Write one canonical Cloud-zone Markdown mirror.

    ``atomic=False`` writes directly (no temp file, no ``os.replace``).  The
    ``--only-file`` mode uses it because the target is a fresh, unique version
    directory that no reader can reference before the filemap commit; only the
    filemap itself is then replaced atomically.
    """
    if not isinstance(metadata, dict):
        raise ValueError("canonical cloud frontmatter must be a dictionary")
    unexpected = set(metadata) - CANONICAL_CLOUD_FRONTMATTER_KEYS
    missing = REQUIRED_CLOUD_FRONTMATTER_KEYS - set(metadata)
    if unexpected:
        raise ValueError(f"non-canonical cloud frontmatter keys: {sorted(unexpected)}")
    if missing:
        raise ValueError(f"missing canonical cloud frontmatter keys: {sorted(missing)}")

    frontmatter_lines = ["---"]
    for k, v in metadata.items():
        if v is not None:
            if isinstance(v, bool):
                frontmatter_lines.append(f"{k}: {'true' if v else 'false'}")
            else:
                val_escaped = str(v).replace('"', '\\"')
                frontmatter_lines.append(f'{k}: "{val_escaped}"')
    frontmatter_lines.append("---")

    text = "\n".join(frontmatter_lines) + "\n\n" + (body or "")
    if atomic:
        atomic_write_text(filepath, text)
        return
    with open(get_safe_path(filepath), "x", encoding="utf-8") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())

def validate_non_overlapping_output_dirs(
    workspace_root: str,
    storage_output_dirs: dict[str, str],
    scope_label: str = "",
) -> None:
    """Reject identical or nested ``output_dir`` paths across sibling storages."""
    if len(storage_output_dirs) < 2:
        return

    normalized: list[tuple[str, str, str]] = []
    for sid, raw_dir in sorted(storage_output_dirs.items()):
        norm_path = os.path.normcase(
            os.path.normpath(os.path.realpath(os.path.join(workspace_root, raw_dir)))
        )
        normalized.append((sid, raw_dir, norm_path))

    scope_desc = f" in {scope_label}" if scope_label else ""
    for index, (sid_a, raw_a, norm_a) in enumerate(normalized):
        for sid_b, raw_b, norm_b in normalized[index + 1 :]:
            if norm_a == norm_b:
                raise ConversionRunError(
                    "config",
                    (
                        f"Overlapping identical output_dir{scope_desc}: "
                        f"storage '{sid_a}' ({raw_a}) and storage '{sid_b}' ({raw_b}) "
                        f"resolve to the same directory. Configure disjoint output_dir "
                        f"paths for each storage before running full-sync."
                    ),
                )
            try:
                common = os.path.commonpath([norm_a, norm_b])
            except ValueError:
                continue
            if common == norm_a or common == norm_b:
                if common == norm_a:
                    parent_sid, parent_raw = sid_a, raw_a
                    child_sid, child_raw = sid_b, raw_b
                else:
                    parent_sid, parent_raw = sid_b, raw_b
                    child_sid, child_raw = sid_a, raw_a
                raise ConversionRunError(
                    "config",
                    (
                        f"Overlapping nested output_dir{scope_desc}: "
                        f"parent storage '{parent_sid}' ({parent_raw}) contains "
                        f"child storage '{child_sid}' ({child_raw}). Configure "
                        f"disjoint output_dir paths for each storage before running full-sync."
                    ),
                )


def run_conversion(args, run_state):
    """Run the legacy conversion workflow and retain compact per-storage results.

    The workflow deliberately remains responsible for all conversion decisions and
    writes.  ``run_state`` only records a bounded, machine-readable summary so a
    caller can expose a canonical envelope without changing the work performed.
    """
    workspace_root = os.path.abspath(args.workspace_root) if args.workspace_root else find_workspace_root()

    project_id = args.project_id or args.topic_id
    is_topic = args.topic or (args.topic_id is not None)
    run_state["target"] = (
        {"kind": "subtopic", "topic_id": project_id, "subtopic_id": args.subtopic_id}
        if args.subtopic_id else {"kind": "topic" if is_topic else "project", "id": project_id}
    )

    ocr_policy = args.ocr_policy
    if args.no_ocr:
        ocr_policy = "disabled"
    redo_ocr = args.redo_ocr

    configs = resolve_all_sync_configs(workspace_root, project_id, is_topic, args.storage_id, args.subtopic_id)

    if not configs:
        raise ConversionRunError("config", f"No cloud sync configurations resolved for ID '{project_id}'.")

    overlay_scope = "subtopic" if args.subtopic_id else ("topic" if is_topic else "project")
    curation_overlays = {}
    for sid, resolved in configs.items():
        try:
            curation_overlays[sid] = load_curation_overlay(
                workspace_root,
                resolved.get("curation_json"),
                scope=overlay_scope,
                target_id=project_id,
                subtopic_id=args.subtopic_id,
                storage_id=sid,
                scan_dir=resolved["scan_dir"],
            )
        except ValueError as exc:
            raise ConversionRunError("curation", str(exc), sid) from exc

    if getattr(args, "only_file", None) is not None:
        # Separate path on purpose: the full scan below rebuilds the filemap and
        # deletes orphans, which the single-file contract forbids.
        return run_only_file_conversion(
            args, run_state, workspace_root, configs, curation_overlays,
            ocr_policy, redo_ocr,
        )

    sibling_configs = (
        resolve_all_sync_configs(
            workspace_root,
            project_id,
            is_topic,
            storage_id=None,
            subtopic_id=args.subtopic_id,
        )
        if args.storage_id
        else configs
    )
    effective_output_dirs = {
        sid: cfg["output_dir"] for sid, cfg in sibling_configs.items()
    }
    if not args.subtopic_id and args.output_dir:
        for sid in configs:
            effective_output_dirs[sid] = args.output_dir
    scope_label = (
        f"subtopic '{project_id}/{args.subtopic_id}'"
        if args.subtopic_id
        else f"{'topic' if is_topic else 'project'} '{project_id}'"
    )
    validate_non_overlapping_output_dirs(
        workspace_root, effective_output_dirs, scope_label=scope_label
    )

    for sid, resolved in configs.items():
        print(f"\n--- Konvertiere Dokumente fuer Storage: {sid} ---")
        if args.subtopic_id:
            # Keep the explicit subtopic contract intact even for programmatic
            # callers that bypass parse_args(): all storage paths are catalog data.
            cloud_dir = resolved["scan_dir"]
            output_dir = resolved["output_dir"]
            filemap_json = resolved["output_json"]
        else:
            cloud_dir = args.cloud_dir or resolved["scan_dir"]
            output_dir = args.output_dir or resolved["output_dir"]
            filemap_json = args.filemap_json or resolved["output_json"]

        cloud_path_abs = os.path.normpath(os.path.join(workspace_root, cloud_dir))
        output_path_abs = os.path.normpath(os.path.join(workspace_root, output_dir))
        filemap_json_abs = os.path.normpath(os.path.join(workspace_root, filemap_json))
        exclude_dirs = resolved.get("exclude_dirs", [])
        storage_summary = {
            "storage_id": bounded_text(sid),
            "scan_dir": bounded_text(cloud_dir.replace("\\", "/")),
            "output_dir": bounded_text(output_dir.replace("\\", "/")),
            "output_json": bounded_text(filemap_json.replace("\\", "/")),
            "exclude_dirs": exclude_dirs,
        }
        run_state["partial_storage"] = storage_summary

        extensions = [ext.strip().lower() for ext in args.extensions.split(",")]

        if not os.path.exists(cloud_path_abs):
            message = f"Cloud directory '{cloud_path_abs}' does not exist."
            print(f"Error: {message}")
            storage_summary["success"] = False
            storage_summary["counts"] = {
                "scanned": 0,
                "converted": 0,
                "skipped": 0,
                "conversion_required": 0,
                "failed": 0,
            }
            storage_summary["error"] = {
                "phase": "scan",
                "type": "FileNotFoundError",
                "message": bounded_text(message),
            }
            run_state["storages"].append(storage_summary)
            run_state.setdefault("storage_errors", []).append({
                "storage_id": storage_summary["storage_id"],
                **storage_summary["error"],
            })
            run_state.pop("partial_storage", None)
            continue

        curation_overlay = curation_overlays[sid]

        filemap_data = {}
        if os.path.exists(filemap_json_abs):
            try:
                with open(filemap_json_abs, "r", encoding="utf-8") as f:
                    filemap_data = json.load(f)
            except Exception as e:
                print(f"Warning: Could not read filemap.json: {e}")

        if not filemap_data:
            filemap_data = {
                "project": project_id,
                "project_title": resolved["title"],
                "files": {}
            }
        files_in_json = filemap_data.setdefault("files", {})
        reserved_artifacts = retained_artifact_paths(
            workspace_root, output_dir, files_in_json, cloud_dir, exclude_dirs,
        )
        # With exclusions active, cleanup requires positive prior ownership by an
        # in-scope source. Unknown or excluded artifacts are retained, including
        # custom paths after their old inventory entry has disappeared.
        cleanup_owned = set()
        for old_source, old_info in files_in_json.items():
            if isinstance(old_info, dict) and source_in_scope(old_source, cloud_dir, exclude_dirs):
                cleanup_owned.add(old_info.get("markdown_mirror"))
                derivative = old_info.get("derivative")
                if isinstance(derivative, dict):
                    cleanup_owned.add(derivative.get("path"))

        processed_mirrors = set()
        processed_derivatives = set()
        now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        doc_converter = get_doc_converter()

        # Collect raw scanned cloud files
        raw_scanned_files = []
        for root, dirs, filenames in walk_scoped(cloud_path_abs, exclude_dirs):
            for f in filenames:
                ext = os.path.splitext(f)[1].lower()
                if ext not in extensions:
                    continue
                if f.startswith(".") or f.startswith("~$") or f.lower() == "desktop.ini":
                    continue

                src_abs = os.path.join(root, f)
                src_rel_workspace = os.path.relpath(src_abs, workspace_root).replace("\\", "/")
                rel_to_cloud = os.path.relpath(src_abs, cloud_path_abs)

                is_doc = (ext == ".doc")
                stat = os.stat(get_safe_path(src_abs))
                src_mtime = datetime.datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M:%S")
                src_version = get_file_version(f)
                src_sha256 = calculate_sha256(src_abs)

                raw_scanned_files.append({
                    "src_abs": src_abs,
                    "src_rel": src_rel_workspace,
                    "rel_to_cloud": rel_to_cloud,
                    "filename": f,
                    "ext": ext,
                    "is_doc": is_doc,
                    "stat": stat,
                    "src_mtime": src_mtime,
                    "src_version": src_version,
                    "src_sha256": src_sha256
                })

        current_scanned_paths = {item["src_rel"] for item in raw_scanned_files}
        raw_scanned_files.sort(key=lambda item: (item["src_rel"].casefold(), item["src_rel"]))

        # Build index of unmapped existing entries by sha256 to track renames/moves
        unmapped_by_sha256 = {}
        for old_path, old_info in files_in_json.items():
            if (old_path not in current_scanned_paths and isinstance(old_info, dict) and old_info.get("sha256")
                    and source_in_scope(old_path, cloud_dir, exclude_dirs)):
                unmapped_by_sha256.setdefault(old_info["sha256"], []).append((old_path, old_info))

        existing_mirrors = {
            item["src_rel"]: files_in_json.get(item["src_rel"], {}).get("markdown_mirror")
            for item in raw_scanned_files
            if isinstance(files_in_json.get(item["src_rel"]), dict)
        }
        for item in raw_scanned_files:
            if item["src_rel"] in existing_mirrors:
                continue
            prior = unmapped_by_sha256.get(item["src_sha256"], [])
            if len(prior) == 1 and isinstance(prior[0][1], dict):
                old_path, old_info = prior[0]
                custom = explicit_custom_mirror_path(
                    old_path, cloud_dir, output_dir, old_info.get("markdown_mirror"),
                )
                if custom:
                    existing_mirrors[item["src_rel"]] = custom
        try:
            planned_mirrors = plan_markdown_mirrors(
                [item["src_rel"] for item in raw_scanned_files],
                cloud_dir,
                output_dir,
                existing_mirrors,
                supported_extensions=extensions,
            )
            assert_unreserved_targets(list(planned_mirrors.values()), reserved_artifacts)
        except ValueError as exc:
            raise ConversionRunError("mirror-plan", str(exc), sid) from exc

        new_files_in_json = {}
        candidate_tasks = []
        preflight_conversion_requirements = []

        for item in raw_scanned_files:
            src_abs = item["src_abs"]
            src_rel_workspace = item["src_rel"]
            rel_to_cloud = item["rel_to_cloud"]
            f = item["filename"]
            ext = item["ext"]
            is_doc = item["is_doc"]
            is_pdf = (ext == ".pdf")
            stat = item["stat"]
            src_mtime = item["src_mtime"]
            src_version = item["src_version"]
            src_sha256 = item["src_sha256"]

            # Resolve existing metadata (by path or by sha256 rename)
            if src_rel_workspace in files_in_json:
                base_existing = files_in_json[src_rel_workspace]
            elif src_sha256 in unmapped_by_sha256 and len(unmapped_by_sha256[src_sha256]) > 0:
                old_path, base_existing = unmapped_by_sha256[src_sha256].pop(0)
                print(f"Uebernehme Metadaten von verschobener/umbenannter Datei {old_path} -> {src_rel_workspace}")
            else:
                base_existing = {}
            try:
                overlay_entry = curation_overlay.match(src_rel_workspace, src_sha256) if curation_overlay else None
            except ValueError as exc:
                raise ConversionRunError("curation", str(exc), sid) from exc

            dest_rel_workspace = planned_mirrors.get(src_rel_workspace)
            if dest_rel_workspace is None:
                raise ConversionRunError("mirror-plan", f"No planned Markdown mirror for {src_rel_workspace}", sid)
            dest_abs = os.path.normpath(os.path.join(workspace_root, dest_rel_workspace))

            derivative_rel_workspace = None
            derivative_abs = None
            if is_doc:
                derivative_rel_workspace = os.path.join(output_dir, "_derivatives", os.path.splitext(rel_to_cloud)[0] + ".docx").replace("\\", "/")
                derivative_abs = os.path.normpath(os.path.join(workspace_root, derivative_rel_workspace))
            elif is_pdf and ocr_policy == "local_derivative":
                derivative_rel_workspace = os.path.join(output_dir, "_derivatives", os.path.splitext(rel_to_cloud)[0] + ".pdf").replace("\\", "/")
                derivative_abs = os.path.normpath(os.path.join(workspace_root, derivative_rel_workspace))

            if derivative_rel_workspace:
                try:
                    assert_unreserved_targets([derivative_rel_workspace], reserved_artifacts)
                except ValueError as exc:
                    raise ConversionRunError("mirror-plan", str(exc), sid) from exc

            # Check converter availability for .doc files
            if is_doc and not doc_converter:
                message = "No suitable converter found (LibreOffice or Microsoft Word required for .doc conversion)"
                print(f"[SKIP] Kein .doc-Konverter verfuegbar fuer {src_rel_workspace} -> Katalogisiert als 'conversion_required'.")
                raw_entry = {
                    "version": src_version,
                    "mtime": src_mtime,
                    "size": format_size(stat.st_size),
                    "sha256": src_sha256,
                    "description": "-",
                    "conversion_status": "conversion_required",
                    "conversion_error": message
                }
                new_files_in_json[src_rel_workspace] = merge_curated_metadata(
                    base_existing, raw_entry, overlay_entry,
                    overlay_active=curation_overlay is not None,
                )
                preflight_conversion_requirements.append({
                    "source": bounded_text(src_rel_workspace),
                    "capability": "doc_converter",
                    "message": bounded_text(message),
                })
                continue

            needs_conversion = determine_needs_conversion(
                src_abs=src_abs, src_sha256=src_sha256, dest_abs=dest_abs,
                derivative_abs=derivative_abs, is_doc=is_doc, is_pdf=is_pdf,
                ocr_policy=ocr_policy, redo_ocr=redo_ocr, force=args.force,
                base_existing=base_existing,
            )

            if not needs_conversion:
                processed_mirrors.add(dest_rel_workspace)
                if derivative_rel_workspace:
                    processed_derivatives.add(derivative_rel_workspace)

            candidate_tasks.append({
                "src_abs": src_abs,
                "src_rel": src_rel_workspace,
                "dest_abs": dest_abs,
                "dest_rel": dest_rel_workspace,
                "src_mtime": src_mtime,
                "src_version": src_version,
                "src_sha256": src_sha256,
                "stat": stat,
                "is_doc": is_doc,
                "is_pdf": is_pdf,
                "derivative_abs": derivative_abs,
                "derivative_rel": derivative_rel_workspace,
                "cloud_path_abs": cloud_path_abs,
                "ocr_policy": ocr_policy,
                "redo_ocr": redo_ocr,
                "needs_conversion": needs_conversion,
                "base_existing": base_existing,
                "overlay_entry": overlay_entry,
                "metadata_policy": {
                    "data_classification": resolved["data_classification"],
                    "retention_class": resolved["retention_class"],
                    "owner": resolved["owner"],
                },
            })

        total_files = len(candidate_tasks)
        tasks_to_convert = []
        count_skipped = 0
        count_converted = 0
        count_failed = 0
        count_conversion_required = len(preflight_conversion_requirements)
        conversion_requirements = list(preflight_conversion_requirements)

        for task_idx, t in enumerate(candidate_tasks, 1):
            t["task_num"] = task_idx
            if t["needs_conversion"]:
                tasks_to_convert.append(t)
            else:
                count_skipped += 1
                src_rel_workspace = t["src_rel"]
                dest_rel_workspace = t["dest_rel"]
                base_existing = t.get("base_existing", {})
                overlay_entry = t.get("overlay_entry")

                updated_entry = {
                    "version": t["src_version"],
                    "mtime": t["src_mtime"],
                    "size": format_size(t['stat'].st_size),
                    "sha256": t["src_sha256"],
                    "description": "-",
                    "markdown_mirror": dest_rel_workspace,
                    "conversion_status": "converted"
                }
                # A skipped conversion means the source hash is unchanged, so the
                # previously persisted form-field contract still describes this
                # exact source and must be carried forward explicitly (the
                # generated-field reservation prevents the generic carry-over).
                if (
                    isinstance(base_existing, dict)
                    and base_existing.get("sha256") == t["src_sha256"]
                    and isinstance(base_existing.get("form_fields"), dict)
                ):
                    updated_entry["form_fields"] = base_existing["form_fields"]
                if t.get("derivative_rel") and os.path.exists(get_safe_path(t["derivative_abs"])):
                    deriv_sha = base_existing.get("derivative", {}).get("sha256") or calculate_sha256(t["derivative_abs"])
                    deriv_format = "docx" if t.get("is_doc") else "pdf"
                    default_conv = "libreoffice-headless" if t.get("is_doc") else "ocrmypdf-derivative"
                    updated_entry["derivative"] = {
                        "path": t["derivative_rel"],
                        "sha256": deriv_sha,
                        "format": deriv_format,
                        "conversion_method": base_existing.get("derivative", {}).get("conversion_method") or default_conv,
                        "converted_at": base_existing.get("derivative", {}).get("converted_at") or now_str,
                        "potential_quality_loss": base_existing.get("derivative", {}).get("potential_quality_loss") or (
                            f"Konvertierung von binärem .doc (Word 97-2003) über {doc_converter or 'libreoffice-headless'} nach .docx." if t.get("is_doc") else "OCR-Textebene in durchsuchbarem PDF-Derivat erzeugt."
                        )
                    }
                new_files_in_json[src_rel_workspace] = merge_curated_metadata(
                    _without_stale_mirror_flag(base_existing), updated_entry, overlay_entry,
                    overlay_active=curation_overlay is not None,
                )

        # Avoid discovering a broken Tesseract setup halfway through a costly
        # worker batch.  Reuse the precise raw Markdown extraction the worker
        # would otherwise do, so PDFs with both fonts and images (for example a
        # digital notice with a logo) cannot be falsely blocked as scans.
        ocr_preflight_results = {}
        ocr_preflight_tasks = []
        if ocr_policy != "disabled":
            for task in tasks_to_convert:
                if not task.get("is_pdf"):
                    continue
                if redo_ocr:
                    ocr_preflight_tasks.append(task)
                    continue
                raw_text = ""
                raw_convert_err = None
                try:
                    raw_text = convert_to_markdown_raw(task["src_abs"])
                except Exception as exc:
                    raw_convert_err = str(exc)
                task["preflight_raw_text"] = raw_text
                task["preflight_raw_convert_error"] = raw_convert_err
                if is_image_based_pdf(task["src_abs"], raw_text):
                    ocr_preflight_tasks.append(task)
        if ocr_preflight_tasks:
            try:
                ocr_runtime_preflight()
            except ConversionRequiredError as exc:
                print(f"[SKIP] OCR runtime preflight failed: {exc}")
                for task in ocr_preflight_tasks:
                    ocr_preflight_results[task["src_rel"]] = {
                        "success": False,
                        "conversion_required": True,
                        "error": str(exc),
                        "capability": exc.capability,
                    }

        retained_mirrors = set()
        retained_derivatives = set()

        if tasks_to_convert:
            results = dict(ocr_preflight_results)
            runnable_tasks = [task for task in tasks_to_convert if task["src_rel"] not in ocr_preflight_results]
            if runnable_tasks:
                results.update(run_conversion_tasks(
                    runnable_tasks,
                    file_timeout=args.file_timeout,
                    max_jobs=args.jobs,
                    ocr_policy=ocr_policy,
                    redo_ocr=redo_ocr,
                    total_count=total_files
                ))

            for t in tasks_to_convert:
                src_rel_workspace = t["src_rel"]
                dest_rel_workspace = t["dest_rel"]
                dest_abs = t["dest_abs"]
                res = results.get(src_rel_workspace, {"success": False, "error": "Unknown error"})
                base_existing = t.get("base_existing", {})
                overlay_entry = t.get("overlay_entry")

                if not res.get("success"):
                    # The source is still inventoried, so its previously
                    # generated mirror/derivative must survive this failed
                    # conversion; the orphan cleanup only removes artifacts of
                    # sources that are no longer part of the inventory.
                    retained_mirrors.add(dest_rel_workspace)
                    if t.get("derivative_rel"):
                        retained_derivatives.add(t["derivative_rel"])
                    if isinstance(base_existing, dict):
                        previous_mirror = base_existing.get("markdown_mirror")
                        if isinstance(previous_mirror, str) and previous_mirror:
                            retained_mirrors.add(previous_mirror)
                        previous_derivative = base_existing.get("derivative")
                        if (
                            isinstance(previous_derivative, dict)
                            and isinstance(previous_derivative.get("path"), str)
                            and previous_derivative["path"]
                        ):
                            retained_derivatives.add(previous_derivative["path"])

                if res.get("success"):
                    count_converted += 1
                    file_entry = build_converted_file_entry(t, res, dest_rel_workspace, ocr_policy, now_str)
                    if res.get("derivative_path"):
                        processed_derivatives.add(res["derivative_path"])

                    # Safety check before writing mirror
                    assert_not_in_cloud_dir(dest_abs, cloud_path_abs)
                    source_uri = normalize_workspace_relative_path(src_rel_workspace)
                    if source_uri is None:
                        raise ValueError(f"source URI must be workspace-relative: {src_rel_workspace}")
                    markdown_body = neutralize_missing_local_image_links(
                        res["markdown_body"],
                        dest_abs,
                    )
                    metadata = build_cloud_artifact_metadata(
                        source_uri=source_uri,
                        source_sha256=t["src_sha256"],
                        artifact_sha256=calculate_markdown_payload_sha256(markdown_body),
                        converter=res.get("conversion_method") or "markitdown-direct",
                        data_classification=t["metadata_policy"]["data_classification"],
                        retention_class=t["metadata_policy"]["retention_class"],
                        owner=t["metadata_policy"]["owner"],
                        synced_at=datetime.datetime.now(datetime.timezone.utc),
                    )
                    write_markdown_file(dest_abs, metadata, markdown_body)
                    processed_mirrors.add(dest_rel_workspace)
                    new_files_in_json[src_rel_workspace] = merge_curated_metadata(
                        _without_stale_mirror_flag(base_existing), file_entry, overlay_entry,
                        overlay_active=curation_overlay is not None,
                    )

                elif res.get("conversion_required") or t.get("is_doc"):
                    count_conversion_required += 1
                    err_msg = res.get("error", "Conversion failed")
                    file_entry = {
                        "version": t["src_version"],
                        "mtime": t["src_mtime"],
                        "size": format_size(t['stat'].st_size),
                        "sha256": t["src_sha256"],
                        "description": "-",
                        "conversion_status": "conversion_required",
                        "conversion_error": str(err_msg)
                    }
                    # Keep the retained mirror visible, but never present it as
                    # current when it belongs to a different source revision.
                    retained_mirror_rel = None
                    mirror_candidates = (
                        base_existing.get("markdown_mirror") if isinstance(base_existing, dict) else None,
                        dest_rel_workspace,
                    )
                    for candidate in mirror_candidates:
                        if not isinstance(candidate, str) or not candidate:
                            continue
                        candidate_abs = os.path.join(workspace_root, candidate)
                        if os.path.exists(get_safe_path(candidate_abs)):
                            retained_mirror_rel = candidate.replace("\\", "/")
                            break
                    if retained_mirror_rel:
                        file_entry["markdown_mirror"] = retained_mirror_rel
                        mirror_meta, _ = parse_markdown_file(
                            os.path.join(workspace_root, retained_mirror_rel)
                        )
                        if mirror_source_sha256(mirror_meta) != t["src_sha256"]:
                            file_entry["mirror_stale"] = True
                    # `derivative` is a generated field, so a merge would drop
                    # the existing reference while retention keeps the file on
                    # disk.  Restore it exactly when it still exists.
                    previous_derivative = (
                        base_existing.get("derivative")
                        if isinstance(base_existing, dict) else None
                    )
                    if (
                        isinstance(previous_derivative, dict)
                        and all(
                            isinstance(previous_derivative.get(key), str)
                            and previous_derivative.get(key)
                            for key in ("path", "sha256", "format")
                        )
                    ):
                        derivative_abs = os.path.join(
                            workspace_root, previous_derivative["path"]
                        )
                        if os.path.exists(get_safe_path(derivative_abs)):
                            file_entry["derivative"] = dict(previous_derivative)
                    new_files_in_json[src_rel_workspace] = merge_curated_metadata(
                        _without_stale_mirror_flag(base_existing), file_entry, overlay_entry,
                        overlay_active=curation_overlay is not None,
                    )
                    conversion_requirements.append({
                        "source": bounded_text(src_rel_workspace),
                        "capability": bounded_text(res.get("capability") or conversion_capability(err_msg)),
                        "message": bounded_text(err_msg),
                    })
                    print(f"Datei '{src_rel_workspace}' katalogisiert mit Status 'conversion_required': {err_msg}")
                else:
                    count_failed += 1

        print(f"\nZusammenfassung fuer {sid}: {count_converted} erfolgreich konvertiert, {count_skipped} aktuell (uebersprungen), {count_conversion_required} als 'conversion_required' markiert, {count_failed} fehlgeschlagen.")
        storage_summary["counts"] = {
            "scanned": len(raw_scanned_files),
            "converted": count_converted,
            "skipped": count_skipped,
            "conversion_required": count_conversion_required,
            "failed": count_failed,
        }

        # Clean up orphaned markdown mirrors (where original file is deleted)
        if os.path.exists(output_path_abs):
            for root, dirs, filenames in os.walk(output_path_abs):
                rel_from_out = os.path.relpath(root, output_path_abs)
                if rel_from_out == "_derivatives" or rel_from_out.startswith("_derivatives" + os.sep):
                    continue
                for f in filenames:
                    if not f.endswith(".md"):
                        continue
                    mirror_abs = os.path.join(root, f)
                    mirror_rel_workspace = os.path.relpath(mirror_abs, workspace_root).replace("\\", "/")

                    # Never delete protected files like filemap.md, index.md, etc.
                    if is_protected_output_file(mirror_rel_workspace, resolved):
                        continue

                    if mirror_rel_workspace not in processed_mirrors and mirror_rel_workspace not in retained_mirrors:
                        if exclude_dirs and mirror_rel_workspace not in cleanup_owned:
                            continue
                        print(f"Removing orphaned mirror: {mirror_rel_workspace}")
                        try:
                            os.remove(get_safe_path(mirror_abs))
                        except Exception as e:
                            print(f"Error removing {mirror_rel_workspace}: {e}")

                        for src_rel, info in list(new_files_in_json.items()):
                            if info.get("markdown_mirror") == mirror_rel_workspace:
                                del info["markdown_mirror"]

        # Clean up orphaned derivatives in _derivatives/
        derivatives_dir_abs = os.path.join(output_path_abs, "_derivatives")
        if os.path.exists(derivatives_dir_abs):
            for root, dirs, filenames in os.walk(derivatives_dir_abs):
                for f in filenames:
                    deriv_abs = os.path.join(root, f)
                    deriv_rel_workspace = os.path.relpath(deriv_abs, workspace_root).replace("\\", "/")
                    if deriv_rel_workspace not in processed_derivatives and deriv_rel_workspace not in retained_derivatives:
                        if exclude_dirs and deriv_rel_workspace not in cleanup_owned:
                            continue
                        print(f"Removing orphaned derivative: {deriv_rel_workspace}")
                        try:
                            os.remove(get_safe_path(deriv_abs))
                        except Exception as e:
                            print(f"Error removing {deriv_rel_workspace}: {e}")
                        for src_rel, info in list(new_files_in_json.items()):
                            if info.get("derivative", {}).get("path") == deriv_rel_workspace:
                                del info["derivative"]

            # Clean up empty subdirectories in _derivatives
            for root, dirs, files in ([] if exclude_dirs else os.walk(derivatives_dir_abs, topdown=False)):
                for d in dirs:
                    dir_path = os.path.join(root, d)
                    try:
                        if not os.listdir(get_safe_path(dir_path)):
                            print(f"Removing empty derivative subdirectory: {dir_path}")
                            os.rmdir(get_safe_path(dir_path))
                    except Exception as e:
                        print(f"Warning removing empty subdirectory {dir_path}: {e}")

        # Clean up empty subdirectories in output_path_abs
        if not exclude_dirs and os.path.exists(output_path_abs):
            for root, dirs, files in os.walk(output_path_abs, topdown=False):
                for d in dirs:
                    dir_path = os.path.join(root, d)
                    try:
                        if not os.listdir(get_safe_path(dir_path)):
                            print(f"Removing empty subdirectory: {dir_path}")
                            os.rmdir(get_safe_path(dir_path))
                    except Exception as e:
                        print(f"Warning removing empty subdirectory {dir_path}: {e}")

        # Save filemap.json back with current active files
        filemap_data["files"] = new_files_in_json
        filemap_data["exclude_dirs"] = exclude_dirs
        filemap_data["updated_at"] = now_str
        write_json_file(filemap_json_abs, filemap_data)
        print(f"Saved filemap JSON to {filemap_json_abs}")
        storage_summary["success"] = count_failed == 0 and count_conversion_required == 0
        storage_summary["file_count"] = len(new_files_in_json)
        if conversion_requirements:
            storage_summary["conversion_requirements"] = conversion_requirements
            run_state.setdefault("conversion_requirements", []).extend([
                {"storage_id": storage_summary["storage_id"], **requirement}
                for requirement in conversion_requirements
            ])
        if count_failed:
            error = {
                "phase": "conversion",
                "type": "ConversionFailures",
                "message": f"{count_failed} file conversion(s) failed.",
            }
            storage_summary["error"] = error
            run_state.setdefault("storage_errors", []).append({
                "storage_id": storage_summary["storage_id"],
                **error,
            })
        run_state["storages"].append(storage_summary)
        run_state.pop("partial_storage", None)

    return run_state


def determine_needs_conversion(
    *, src_abs, src_sha256, dest_abs, derivative_abs, is_doc, is_pdf,
    ocr_policy, redo_ocr, force, base_existing, short_body_is_stale=True,
):
    """Shared incremental decision for the full scan and the single-file mode.

    ``short_body_is_stale`` keeps the full scan's legacy heuristic (an Office
    mirror body under ten characters is re-converted).  The single-file mode
    switches it off: a valid short document would otherwise be rewritten on
    every run and break idempotence.
    """
    needs_conversion = force or redo_ocr or not os.path.exists(get_safe_path(dest_abs))
    if is_doc and derivative_abs and not os.path.exists(get_safe_path(derivative_abs)):
        needs_conversion = True
    if is_pdf and ocr_policy == "local_derivative" and derivative_abs:
        if os.path.exists(get_safe_path(dest_abs)):
            existing_meta, _ = parse_markdown_file(dest_abs)
            if existing_meta and mirror_ocr_applied(existing_meta, base_existing) and not os.path.exists(get_safe_path(derivative_abs)):
                needs_conversion = True

    if not needs_conversion and os.path.exists(get_safe_path(dest_abs)):
        existing_meta, body = parse_markdown_file(dest_abs)
        if existing_meta:
            if mirror_source_sha256(existing_meta) != src_sha256:
                needs_conversion = True
            elif is_pdf and ocr_policy != "disabled" and not mirror_ocr_applied(existing_meta, base_existing) and is_image_based_pdf(src_abs, body):
                needs_conversion = True
            elif short_body_is_stale and len(body.strip()) < 10 and not mirror_ocr_applied(existing_meta, base_existing) and not is_doc and not is_pdf:
                needs_conversion = True
        else:
            needs_conversion = True
    return needs_conversion


def build_converted_file_entry(t, res, dest_rel_workspace, ocr_policy, now_str):
    """Build the generated filemap fields for a successful conversion.

    Updates ``t["src_sha256"]`` when an in-place OCR changed the source.
    """
    file_mtime = t["src_mtime"]
    file_size = t['stat'].st_size
    try:
        fresh_stat = os.stat(get_safe_path(t["src_abs"]))
        file_mtime = datetime.datetime.fromtimestamp(fresh_stat.st_mtime).strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        pass

    if res.get("new_src_sha256"):
        t["src_sha256"] = res["new_src_sha256"]
        file_size = res.get("new_src_size", file_size)
        if res.get("new_src_mtime") is not None:
            file_mtime = datetime.datetime.fromtimestamp(res["new_src_mtime"]).strftime("%Y-%m-%d %H:%M:%S")

    file_entry = {
        "version": t["src_version"],
        "mtime": file_mtime,
        "size": format_size(file_size),
        "sha256": t["src_sha256"],
        "description": "-",
        "markdown_mirror": dest_rel_workspace,
        "conversion_status": "converted"
    }

    if res.get("derivative_path"):
        file_entry["derivative"] = {
            "path": res["derivative_path"],
            "sha256": res["derivative_sha256"],
            "format": "docx" if t.get("is_doc") else "pdf",
            "conversion_method": res["conversion_method"],
            "converted_at": now_str,
            "potential_quality_loss": res.get("potential_quality_loss")
        }

    if res.get("ocr_applied"):
        file_entry["ocr_applied"] = True
        file_entry["ocr_policy"] = res.get("ocr_policy", ocr_policy)

    # Persist the deliberate form-field contract (status, count,
    # tool/version, bounded warnings, provenance) in the filemap.
    # It never becomes canonical frontmatter: the mirror keeps its
    # fixed 12 required keys and the base converter provenance.
    if isinstance(res.get("form_fields"), dict):
        file_entry["form_fields"] = res["form_fields"]
    return file_entry


# ---------------------------------------------------------------------------
# Single-file mode (--only-file, Issue #22)
# ---------------------------------------------------------------------------

ONLY_FILE_PHASE = "only-file"
ONLY_FILE_EXTENSIONS = frozenset(ext.strip() for ext in DEFAULT_EXTENSIONS.split(","))
# Generated fields that depend on the source revision and may only be carried
# over for an unchanged source hash.
_ONLY_FILE_VOLATILE_FIELDS = frozenset({
    "mirror_stale", "conversion_error", "derivative", "markdown_mirror",
    "conversion_status", "version", "mtime", "size", "sha256",
})


def _only_file_error(message, storage_id=None):
    return ConversionRunError(ONLY_FILE_PHASE, message, storage_id)


def normalize_only_file_argument(value):
    """Return the safe, workspace-relative POSIX source path or raise."""
    raw = value.strip().replace("\\", "/") if isinstance(value, str) else ""
    if not raw or "\x00" in raw:
        raise _only_file_error("--only-file requires a non-empty workspace-relative source path")
    windows = PureWindowsPath(raw)
    if windows.drive or windows.root:
        raise _only_file_error(f"--only-file must be workspace-relative, not absolute or drive-qualified: {raw}")
    path = PurePosixPath(raw)
    if not path.parts or ".." in path.parts or any(":" in part for part in path.parts):
        raise _only_file_error(f"--only-file must not contain '..' or ':' segments: {raw}")
    return path.as_posix()


def normalize_only_file_storage_path(label, value, storage_id=None):
    """Strict form of a storage path flag (cloud/output/filemap) in single-file mode.

    The generic normalizer tolerates drive-relative segments such as ``e:y``; on
    Windows ``os.path.join`` would then leave the workspace.  The single-file
    mode writes, so it rejects them like it does for ``--only-file``.
    """
    raw = value.strip().replace("\\", "/") if isinstance(value, str) else ""
    if not raw or "\x00" in raw:
        raise _only_file_error(f"{label} must be a non-empty workspace-relative path", storage_id)
    windows = PureWindowsPath(raw)
    path = PurePosixPath(raw)
    if windows.drive or windows.root or not path.parts or ".." in path.parts or any(":" in part for part in path.parts):
        raise _only_file_error(f"{label} must be a plain workspace-relative path without drive, root, '..' or ':': {raw}", storage_id)
    return path.as_posix()


# The canonical Data Zones of the consuming workspace (AGENTS.md "Dual Evidence").
DATA_ZONES = ("memory/references", "memory/evidence", "memory/cloud", "data")


def _in_data_zone(rel):
    parts = tuple(part.casefold() for part in PurePosixPath(rel).parts)
    return any(parts[:len(zone)] == zone and len(parts) > len(zone) for zone in (
        tuple(PurePosixPath(z).parts) for z in DATA_ZONES
    ))


def _within_posix(path, parent):
    try:
        PurePosixPath(path).relative_to(PurePosixPath(parent))
        return True
    except ValueError:
        return False


def _quiet_print(*values):
    """Progress output after the commit point must never turn success into failure."""
    try:
        print(*values)
    except (OSError, ValueError):
        pass


def _is_inside(path, parent):
    path_norm = os.path.normcase(path)
    parent_norm = os.path.normcase(parent).rstrip("\\/")
    return path_norm == parent_norm or path_norm.startswith(parent_norm + os.sep)


def _same_path(left, right):
    return os.path.normcase(left) == os.path.normcase(right)


def build_unchanged_file_entry(t, base_existing, dest_rel_workspace, doc_converter, workspace_root=None):
    """Entry for an up-to-date source: carry generated fields, never re-derive them."""
    same_source = (
        isinstance(base_existing, dict)
        and str(base_existing.get("sha256", "")).lower() == t["src_sha256"].lower()
    )
    entry = {}
    if same_source:
        for key in GENERATED_FILEMAP_FIELDS - _ONLY_FILE_VOLATILE_FIELDS:
            if key in base_existing:
                entry[key] = base_existing[key]
        metadata = entry.get("artifact_metadata")
        if isinstance(metadata, dict) and str(metadata.get("source_sha256", "")).lower() != t["src_sha256"].lower():
            del entry["artifact_metadata"]
    entry.update({
        "version": t["src_version"],
        "mtime": t["src_mtime"],
        "size": format_size(t["stat"].st_size),
        "sha256": t["src_sha256"],
        "description": "-",
        "markdown_mirror": dest_rel_workspace,
        "conversion_status": "converted",
    })
    if t.get("derivative_rel") and os.path.exists(get_safe_path(t["derivative_abs"])):
        previous = base_existing.get("derivative") if isinstance(base_existing, dict) else None
        if not isinstance(previous, dict) or str(previous.get("path", "")).casefold() != t["derivative_rel"].casefold():
            previous = {}
        entry["derivative"] = {
            "path": t["derivative_rel"],
            "sha256": previous.get("sha256") or calculate_sha256(t["derivative_abs"]),
            "format": "docx" if t.get("is_doc") else "pdf",
            "conversion_method": previous.get("conversion_method") or (
                "libreoffice-headless" if t.get("is_doc") else "ocrmypdf-derivative"
            ),
            "converted_at": previous.get("converted_at") or datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "potential_quality_loss": previous.get("potential_quality_loss") or (
                f"Konvertierung von binärem .doc (Word 97-2003) über {doc_converter or 'libreoffice-headless'} nach .docx."
                if t.get("is_doc") else "OCR-Textebene in durchsuchbarem PDF-Derivat erzeugt."
            ),
        }
    elif same_source and workspace_root and isinstance(base_existing.get("derivative"), dict):
        # The current policy plans no derivative, but the entry owns one that is
        # still on disk (e.g. an earlier local_derivative run): keep the record.
        previous_path = normalize_workspace_relative_path(base_existing["derivative"].get("path"))
        if previous_path and os.path.isfile(get_safe_path(os.path.join(workspace_root, *PurePosixPath(previous_path).parts))):
            entry["derivative"] = base_existing["derivative"]
    return entry


def _only_file_journal_rel(output_rel):
    return f"{output_rel}/{JOURNAL_DIR}"


def _lock_dir(workspace_root):
    """Persistent coordination locks inside the workspace data zone."""
    workspace = os.path.realpath(workspace_root)
    data_dir = os.path.join(os.path.abspath(workspace_root), "data")
    os.makedirs(data_dir, exist_ok=True)
    if not _same_path(os.path.realpath(data_dir), os.path.join(workspace, "data")):
        raise OSError(f"data zone resolves outside the workspace: {data_dir}")
    real_data = os.path.realpath(data_dir)
    locks = os.path.join(data_dir, ".locks")
    if os.path.lexists(locks) and not _same_path(
        os.path.realpath(locks), os.path.join(real_data, ".locks"),
    ):
        raise OSError(f"lock parent resolves through a link: {locks}")
    if os.path.islink(locks):
        raise OSError(f"lock parent is a link: {locks}")
    os.makedirs(locks, exist_ok=True)
    directory = os.path.join(locks, "cloud-atlas")
    if os.path.lexists(directory) and not _same_path(
        os.path.realpath(directory), os.path.join(real_data, ".locks", "cloud-atlas"),
    ):
        raise OSError(f"lock directory resolves through a link: {directory}")
    if os.path.islink(directory):
        raise OSError(f"lock directory is a link: {directory}")
    os.makedirs(directory, exist_ok=True)
    real_lock = os.path.realpath(directory)
    if not os.path.normcase(real_lock).startswith(os.path.normcase(os.path.realpath(locks)) + os.sep):
        raise OSError(f"lock directory resolves outside the data zone: {directory}")
    return directory


def _lock_path(workspace_root, kind, key):
    identity = os.path.normcase(os.path.realpath(key))
    workspace = os.path.normcase(os.path.realpath(workspace_root))
    digest = hashlib.sha256(f"{workspace}:{kind}:{identity}".encode("utf-8")).hexdigest()[:32]
    return os.path.join(_lock_dir(workspace_root), f"{kind}-{digest}.lock")


def _only_file_lock_timeout(default):
    try:
        return max(0.1, float(os.environ.get("CLOUD_ATLAS_ONLY_FILE_LOCK_TIMEOUT", default)))
    except (TypeError, ValueError):
        return default


def only_file_storage_lock_specs(workspace_root, output_abs, filemap_abs):
    """(path, shared) lock specifications for every shared resource of one storage.

    The output directory is locked **exclusively**; every ancestor directory below
    the workspace is locked **shared**.  If one run's output contains another run's
    output (nested outputs), the parent's exclusive lock conflicts with the child's
    shared lock on the same directory, so they cooperate.  Sibling outputs only
    share shared locks and stay parallel.

    The filemap path is locked exclusively as well, so two runs writing the same
    filemap are serialized even when their output overrides differ.  The tuple is
    sorted by lock path, giving every run the same acquisition order for the locks
    it shares with another, so overlapping sets cannot deadlock.
    """
    workspace = os.path.realpath(workspace_root)
    output = os.path.realpath(output_abs)
    specs = [
        (_lock_path(workspace_root, "dir", output), False),
        (_lock_path(workspace_root, "filemap", os.path.realpath(filemap_abs)), False),
    ]
    relative = os.path.relpath(output, workspace)
    if relative not in (os.curdir, os.pardir) and not relative.startswith(os.pardir + os.sep):
        segments = relative.split(os.sep)
        for index in range(1, len(segments)):
            ancestor = os.path.join(workspace, *segments[:index])
            specs.append((_lock_path(workspace_root, "dir", ancestor), True))
    return tuple(sorted(specs))


class StorageLock:
    """Acquire every storage lock in a fixed order and release them in reverse."""

    def __init__(self, workspace_root, output_abs, filemap_abs, timeout):
        self.specs = only_file_storage_lock_specs(workspace_root, output_abs, filemap_abs)
        self.timeout = timeout
        self._locks = []

    def __enter__(self):
        try:
            for path, shared in self.specs:
                lock = OnlyFileLock(path, timeout=self.timeout, shared=shared)
                lock.__enter__()
                self._locks.append(lock)
        except BaseException:
            self.__exit__()
            raise
        return self

    def __exit__(self, *exc_info):
        while self._locks:
            self._locks.pop().__exit__(*exc_info)
        return False


if os.name == "nt":
    import ctypes
    from ctypes import wintypes

    class _OverlappedRegion(ctypes.Structure):
        _fields_ = [
            ("Internal", ctypes.c_void_p),
            ("InternalHigh", ctypes.c_void_p),
            ("Offset", wintypes.DWORD),
            ("OffsetHigh", wintypes.DWORD),
            ("hEvent", wintypes.HANDLE),
        ]

    _LOCKFILE_FAIL_IMMEDIATELY = 0x1
    _LOCKFILE_EXCLUSIVE_LOCK = 0x2
    _KERNEL32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _KERNEL32.LockFileEx.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
        wintypes.DWORD, ctypes.POINTER(_OverlappedRegion),
    ]
    _KERNEL32.LockFileEx.restype = wintypes.BOOL
    _KERNEL32.UnlockFileEx.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
        ctypes.POINTER(_OverlappedRegion),
    ]
    _KERNEL32.UnlockFileEx.restype = wintypes.BOOL

    def _lock_region(handle, shared):
        import msvcrt
        flags = _LOCKFILE_FAIL_IMMEDIATELY | (0 if shared else _LOCKFILE_EXCLUSIVE_LOCK)
        overlapped = _OverlappedRegion()
        kernel_handle = wintypes.HANDLE(msvcrt.get_osfhandle(handle.fileno()))
        if not _KERNEL32.LockFileEx(kernel_handle, flags, 0, 1, 0, ctypes.byref(overlapped)):
            raise OSError(ctypes.get_last_error(), "lock is held by another process")

    def _unlock_region(handle):
        import msvcrt
        overlapped = _OverlappedRegion()
        kernel_handle = wintypes.HANDLE(msvcrt.get_osfhandle(handle.fileno()))
        _KERNEL32.UnlockFileEx(kernel_handle, 0, 1, 0, ctypes.byref(overlapped))
else:  # pragma: no cover - POSIX uses flock in OnlyFileLock
    def _lock_region(handle, shared):
        raise OSError("LockFileEx is only available on Windows")

    def _unlock_region(handle):
        raise OSError("UnlockFileEx is only available on Windows")


class OnlyFileLock:
    """OS-level lock (exclusive or shared) whose lifetime ends with the process.

    ``LockFileEx`` (Windows) and ``flock`` (POSIX) are released by the operating
    system when the process exits, so a hard-killed run never leaves a stale lock.
    Cooperation is still required: a writer that ignores this lock is not blocked.
    """

    def __init__(self, path, timeout=30.0, shared=False):
        self.path = path
        self.timeout = timeout
        self.shared = shared
        self._handle = None

    def __enter__(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self._handle = open(self.path, "a+b")
        self._handle.seek(0, os.SEEK_END)
        if self._handle.tell() == 0:
            self._handle.write(b"\0")
            self._handle.flush()
        deadline = time.monotonic() + self.timeout
        while True:
            try:
                self._acquire()
                return self
            except OSError:
                if time.monotonic() >= deadline:
                    self._handle.close()
                    self._handle = None
                    raise TimeoutError(f"lock is held by another process: {self.path}")
                time.sleep(0.05)

    def _acquire(self):
        self._handle.seek(0)
        if os.name == "nt":
            _lock_region(self._handle, self.shared)
        else:
            import fcntl
            mode = fcntl.LOCK_SH if self.shared else fcntl.LOCK_EX
            fcntl.flock(self._handle.fileno(), mode | fcntl.LOCK_NB)

    def __exit__(self, *exc_info):
        if self._handle is None:
            return False
        try:
            self._handle.seek(0)
            if os.name == "nt":
                _unlock_region(self._handle)
            else:
                import fcntl
                fcntl.flock(self._handle.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        finally:
            self._handle.close()
            self._handle = None
        return False


def _only_file_commit_crossed(record, live_digest):
    """True only when the live filemap proves a *changed* entry of this run is in place.

    An unchanged entry always equals its own digest, so it can never prove a commit;
    the commit point for such a run is the last artifact publish.
    """
    if not record:
        return False
    new_digest = record["entry"].get("new_sha256")
    old_digest = record["entry"].get("old_sha256")
    return new_digest is not None and new_digest != old_digest and live_digest == new_digest


def _fsync_ancestors(path, stop):
    """Fsync every existing directory from ``path`` up to ``stop`` (POSIX)."""
    current = os.path.dirname(os.path.abspath(path))
    stop = os.path.abspath(stop)
    while True:
        fsync_directory(current)
        if os.path.normcase(current) == os.path.normcase(stop):
            break
        parent = os.path.dirname(current)
        if parent == current or not _is_inside(current, stop):
            break
        current = parent


def _only_file_version_rel(source_rel, output_rel):
    """A fresh, unique version directory below the reserved root."""
    key = hashlib.sha256(source_fold(source_rel).encode("utf-8")).hexdigest()[:16]
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    return f"{output_rel}/{VERSION_DIR}/{key}/{stamp}-{os.getpid()}-{uuid.uuid4().hex[:8]}"


def _read_only_file_entry(filemap_json_abs, source_rel):
    """Return (text, filemap, member, entry digest) for exactly this source."""
    text = read_local_file(filemap_json_abs, "filemap").decode("utf-8")
    document = parse_filemap(text)
    member = locate_source(document, source_rel)
    digest = entry_digest(document.data["files"][member.key]) if member is not None else None
    return text, document, member, digest


def recover_only_file_journal(journal, state, filemap_json_abs, source_rel, sid, journal_rel, real_output):
    """Report an open journal of a previous run; never write, move or delete.

    The path is derived from the source alone (no scan).  Recovery performs no
    roll-forward and no roll-back: it only proves whether the previous run
    committed.  A proven commit may be continued (the new run overwrites its own
    journal record); every other state is unclear and ends this run fail-closed
    before any write.  Journal, staged and version files stay where they are.
    """
    if not _same_path(os.path.realpath(journal.dir_abs), os.path.join(real_output, JOURNAL_DIR)):
        raise _only_file_error("journal directory resolves through a link or outside output_dir", sid)
    if not journal.exists():
        return
    journal_path = f"{journal_rel}/{os.path.basename(journal.path)}"
    state["journal"] = journal_path
    try:
        record = journal.load()
    except JournalError as exc:
        raise ConversionRunError(
            "journal", f"unreadable journal of a previous run: {exc}", sid,
        ) from exc

    def current_entry_digest():
        try:
            return _read_only_file_entry(filemap_json_abs, source_rel)[3]
        except (OSError, UnicodeDecodeError, FilemapError) as exc:
            raise JournalError(f"cannot verify the filemap entry: {exc}") from exc

    try:
        outcome = journal.recover(record, current_entry_digest, real_output)
    except JournalError as exc:
        retained = journal.existing_version_path(record, real_output)
        if retained:
            state["retained_version"] = bounded_text(retained)
        raise ConversionRunError(
            "journal",
            f"the previous run for {source_rel} left an open journal in an unclear state: "
            f"{exc}. Nothing was changed by this run; the journal stays under {journal_rel} "
            "for inspection",
            sid,
        ) from exc
    state["recovered"] = outcome
    if journal.retained_version:
        state["retained_version"] = bounded_text(journal.retained_version)


def run_only_file_conversion(args, run_state, workspace_root, configs, curation_overlays, ocr_policy, redo_ocr):
    """Convert exactly one source and merge exactly one filemap entry.

    No directory walk, no orphan cleanup, no rebuild of ``files``: every other
    member of the existing filemap stays byte-identical (raw splice).  A
    conversion writes an immutable, versioned mirror/derivative directory below
    ``<output_dir>/_versions/``; the atomic filemap replace is the single commit
    point.  A process failure before it leaves the old version active; the new
    version is left in place and reported as ``retained_version`` (recovery never
    deletes or moves artifacts).
    """
    state = run_state["only_file"] = {
        "source": None,
        "action": "none",
        "entry_changed": False,
        "duplicate_source": False,
        "artifacts_changed": False,
        "recovered": None,
        "retained_version": None,
        "version": None,
        "journal": None,
    }
    if len(configs) != 1:
        raise _only_file_error(
            "--only-file needs exactly one storage; pass --storage-id "
            f"(candidates: {', '.join(sorted(configs))})"
        )
    sid, resolved = next(iter(configs.items()))
    if args.subtopic_id:
        cloud_dir, output_dir, filemap_json = resolved["scan_dir"], resolved["output_dir"], resolved["output_json"]
    else:
        cloud_dir = args.cloud_dir or resolved["scan_dir"]
        output_dir = args.output_dir or resolved["output_dir"]
        filemap_json = args.filemap_json or resolved["output_json"]
    cloud_rel = normalize_only_file_storage_path("cloud directory", cloud_dir, sid)
    output_rel = normalize_only_file_storage_path("output directory", output_dir, sid)
    filemap_rel = normalize_only_file_storage_path("filemap path", filemap_json, sid)
    for label, rel in (("output directory", output_rel), ("filemap path", filemap_rel)):
        if not _in_data_zone(rel):
            raise _only_file_error(
                f"{label} '{rel}' is outside the canonical Data Zones ({', '.join(DATA_ZONES)}); "
                "--only-file writes only there", sid,
            )
    if ocr_policy == "enrich_source":
        # Same fail-closed rule as parse_args, for programmatic callers.
        raise _only_file_error("--only-file never mutates the source: --ocr-policy enrich_source is not allowed", sid)
    source_rel = normalize_only_file_argument(args.only_file)
    project_id = args.project_id or args.topic_id
    state["source"] = bounded_text(source_rel)
    exclude_dirs = resolved.get("exclude_dirs", [])
    storage_summary = {
        "storage_id": bounded_text(sid),
        "scan_dir": bounded_text(cloud_rel),
        "output_dir": bounded_text(output_rel),
        "output_json": bounded_text(filemap_rel),
        "exclude_dirs": exclude_dirs,
    }
    run_state["partial_storage"] = storage_summary
    print(f"\n--- Einzeldatei-Modus fuer Storage: {sid} ---")

    def absolute(rel):
        return os.path.normpath(os.path.join(workspace_root, *PurePosixPath(rel).parts))

    # --- source: lexical scope first, then the real filesystem -----------------
    if not source_in_scope(source_rel, cloud_rel, exclude_dirs):
        raise _only_file_error(f"--only-file is outside the cloud directory '{cloud_rel}' or in an excluded directory: {source_rel}", sid)
    filename = PurePosixPath(source_rel).name
    ext = os.path.splitext(filename)[1].lower()
    if ext not in ONLY_FILE_EXTENSIONS:
        raise _only_file_error(f"unsupported source extension '{ext}'; supported: {', '.join(sorted(ONLY_FILE_EXTENSIONS))}", sid)
    if filename.startswith(".") or filename.startswith("~$") or filename.lower() == "desktop.ini":
        raise _only_file_error(f"the full scan ignores this file name; refusing to catalog it: {filename}", sid)

    cloud_path_abs = absolute(cloud_rel)
    output_path_abs = absolute(output_rel)
    filemap_json_abs = absolute(filemap_rel)
    src_abs = absolute(source_rel)
    if not os.path.isdir(get_safe_path(cloud_path_abs)):
        raise _only_file_error(f"cloud directory does not exist: {cloud_rel}", sid)
    real_root = os.path.realpath(workspace_root)
    real_cloud = os.path.realpath(cloud_path_abs)
    real_output = os.path.realpath(output_path_abs)
    real_filemap = os.path.realpath(filemap_json_abs)
    if not _same_path(real_output, os.path.join(real_root, *PurePosixPath(output_rel).parts)):
        raise _only_file_error("output_dir resolves outside the workspace or through a link", sid)
    if _is_inside(real_output, real_cloud) or _is_inside(real_cloud, real_output) or _is_inside(real_filemap, real_cloud):
        raise _only_file_error("output_dir, filemap and cloud directory must not overlap", sid)
    if not _same_path(real_filemap, os.path.join(real_root, *PurePosixPath(filemap_rel).parts)):
        raise _only_file_error("filemap path resolves outside the workspace or through a link", sid)
    if not os.path.isfile(get_safe_path(filemap_json_abs)):
        raise _only_file_error(
            f"filemap does not exist: {filemap_rel}; --only-file merges into an existing filemap and never creates one", sid,
        )
    if not os.path.lexists(get_safe_path(src_abs)):
        raise _only_file_error(f"source file does not exist: {source_rel}", sid)
    expected_source = os.path.join(real_cloud, *PurePosixPath(source_rel).parts[len(PurePosixPath(cloud_rel).parts):])
    if os.path.realpath(src_abs) != expected_source:
        raise _only_file_error(
            "source resolves outside the cloud directory, through a symlink/junction, "
            f"or with different path casing: {source_rel}", sid,
        )
    if not os.path.isfile(get_safe_path(src_abs)):
        raise _only_file_error(f"source is not a regular file: {source_rel}", sid)
    if is_cloud_placeholder(src_abs):
        # Fail-closed: reading/hashing the source would hydrate a cloud placeholder.
        raise _only_file_error(
            "source is a cloud placeholder that is not available locally; refusing to hydrate it",
            sid,
        )

    # --- journal for a previous run of this source -----------------------------
    journal_rel = _only_file_journal_rel(output_rel)
    journal = OnlyFileJournal(
        workspace_root, output_rel, source_rel, source_fold(source_rel), filemap_rel, get_safe_path,
    )


    def report_open_journal_retention():
        """Report an existing version/journal when the filemap cannot be read."""
        if not journal.exists():
            return
        state["journal"] = f"{journal_rel}/{os.path.basename(journal.path)}"
        try:
            record = journal.load()
        except JournalError:
            return
        retained = journal.existing_version_path(record, real_output)
        if retained:
            state["retained_version"] = bounded_text(retained)

    # --- existing filemap: strict parse + schema before any mutation ----------
    try:
        filemap_text = read_local_file(filemap_json_abs, "filemap").decode("utf-8")
        filemap_mode = os.stat(get_safe_path(filemap_json_abs)).st_mode
    except ConversionRunError:
        report_open_journal_retention()
        raise
    except (OSError, UnicodeDecodeError) as exc:
        report_open_journal_retention()
        raise ConversionRunError("filemap", f"cannot read {filemap_rel}: {exc}", sid) from exc
    try:
        filemap = parse_filemap(filemap_text)
        validate_filemap_document(
            filemap.data, scan_dir=cloud_rel, output_dir=output_rel,
            expected={
                "scope": "topic" if resolved.get("is_topic") else "project",
                "storage_id": sid,
                "project": project_id,
            },
        )
        member = locate_source(filemap, source_rel)
    except DuplicateSourceError as exc:
        state["duplicate_source"] = True
        report_open_journal_retention()
        raise _only_file_error(str(exc), sid) from exc
    except DuplicateKeyError as exc:
        state["duplicate_source"] = source_fold(exc.key) == source_fold(source_rel)
        report_open_journal_retention()
        raise ConversionRunError("filemap", str(exc), sid) from exc
    except FilemapError as exc:
        report_open_journal_retention()
        raise ConversionRunError("filemap", str(exc), sid) from exc
    files = filemap.data["files"]
    base_existing = files[source_rel] if member is not None else {}

    # --- mirror / derivative targets: plan, collisions, ownership, containment --
    is_doc = ext == ".doc"
    is_pdf = ext == ".pdf"
    rel_to_cloud = "/".join(PurePosixPath(source_rel).parts[len(PurePosixPath(cloud_rel).parts):])

    def plan_targets(current_files, current_entry):
        legacy_target = legacy_canonical_mirror_path(source_rel, cloud_rel, output_rel)
        if legacy_target is None:
            raise _only_file_error(f"cannot plan a Markdown mirror for {source_rel}", sid)
        interacting = {legacy_target.casefold(), original_name_mirror_path(source_rel, cloud_rel, output_rel).casefold()}
        group = []
        for key, entry in current_files.items():
            if key == source_rel:
                continue
            other_legacy = legacy_canonical_mirror_path(key, cloud_rel, output_rel)
            other_mirror = entry.get("markdown_mirror")
            if (other_legacy and other_legacy.casefold() in interacting) or (
                isinstance(other_mirror, str) and normalize_workspace_relative_path(other_mirror).casefold() in interacting
            ):
                group.append(key)
        existing_mirrors = {
            key: current_files[key].get("markdown_mirror")
            for key in group if isinstance(current_files[key].get("markdown_mirror"), str)
        }
        if isinstance(current_entry.get("markdown_mirror"), str):
            existing_mirrors[source_rel] = current_entry["markdown_mirror"]
        try:
            planned = plan_markdown_mirrors(
                [source_rel, *group], cloud_rel, output_rel, existing_mirrors,
                supported_extensions=sorted(ONLY_FILE_EXTENSIONS),
            )
        except ValueError as exc:
            raise ConversionRunError("mirror-plan", str(exc), sid) from exc
        planned_derivative = None
        chosen_derivative = None
        if is_doc:
            planned_derivative = f"{output_rel}/_derivatives/{os.path.splitext(rel_to_cloud)[0]}.docx"
        elif is_pdf and ocr_policy == "local_derivative":
            planned_derivative = f"{output_rel}/_derivatives/{os.path.splitext(rel_to_cloud)[0]}.pdf"
        chosen_derivative = planned_derivative
        # A derivative the entry already owns at a custom path (the generator keeps
        # those) stays the target; a second copy at the canonical path would be a
        # duplicate and needless reconversion.
        previous_derivative = current_entry.get("derivative")
        if (
            planned_derivative
            and isinstance(previous_derivative, dict)
            and isinstance(previous_derivative.get("path"), str)
        ):
            custom = normalize_workspace_relative_path(previous_derivative["path"])
            if (
                custom
                and custom.casefold() != planned_derivative.casefold()
                and PurePosixPath(custom).suffix.lower() == PurePosixPath(planned_derivative).suffix.lower()
                and _within_posix(custom, output_rel)
                and os.path.isfile(get_safe_path(absolute(custom)))
            ):
                chosen_derivative = custom
        return planned[source_rel], planned_derivative, chosen_derivative

    planned_mirror_rel, canonical_derivative_rel, chosen_derivative_rel = plan_targets(files, base_existing)

    # --- source lock for a previous run of this source --------------------------
    # One OS lock set per storage for the whole run: recovery, conversion, publish
    # and cleanup.  The OS releases it when the holder dies, so a hard-killed run
    # does not block the next one.
    try:
        storage_lock = StorageLock(
            workspace_root, output_path_abs, filemap_json_abs,
            _only_file_lock_timeout(300.0),
        )
        storage_lock.__enter__()
    except TimeoutError as exc:
        raise ConversionRunError(
            "conflict", f"another run holds the storage lock: {exc}", sid,
        ) from exc
    except OSError as exc:
        raise ConversionRunError("only-file", f"cannot prepare the storage lock: {exc}", sid) from exc
    try:
        # Re-read under the lock: another run may have committed between the
        # validating read above and this point.
        try:
            if is_cloud_placeholder(filemap_json_abs):
                raise ConversionRunError(
                    "filemap", "the filemap is a cloud placeholder; refusing to hydrate it", sid,
                )
            filemap_text = read_local_file(filemap_json_abs, "filemap").decode("utf-8")
            filemap = parse_filemap(filemap_text)
            member = locate_source(filemap, source_rel)
        except ConversionRunError:
            report_open_journal_retention()
            raise
        except (OSError, UnicodeDecodeError, FilemapError) as exc:
            report_open_journal_retention()
            raise ConversionRunError("filemap", f"cannot read {filemap_rel} under the lock: {exc}", sid) from exc
        files = filemap.data["files"]
        base_existing = files[source_rel] if member is not None else {}
        planned_mirror_rel, canonical_derivative_rel, chosen_derivative_rel = plan_targets(files, base_existing)

        recover_only_file_journal(
            journal, state, filemap_json_abs, source_rel, sid, journal_rel, real_output,
        )

        existing_mirror_rel = base_existing.get("markdown_mirror") or planned_mirror_rel
        existing_derivative_rel = (
            (base_existing.get("derivative") or {}).get("path") or chosen_derivative_rel
        )
        decision_dest_abs = absolute(existing_mirror_rel)
        decision_derivative_abs = absolute(existing_derivative_rel) if existing_derivative_rel else None

        needs_conversion = determine_needs_conversion(
            src_abs=src_abs, src_sha256=hash_local_source(src_abs), dest_abs=decision_dest_abs,
            derivative_abs=decision_derivative_abs, is_doc=is_doc, is_pdf=is_pdf,
            ocr_policy=ocr_policy, redo_ocr=redo_ocr, force=args.force,
            base_existing=base_existing, short_body_is_stale=False,
        )
        doc_converter = get_doc_converter()
        # A converter is only a prerequisite when a conversion is actually due.
        if needs_conversion and is_doc and not doc_converter:
            message = "No suitable converter found (LibreOffice or Microsoft Word required for .doc conversion)"
            print(f"[SKIP] Kein .doc-Konverter verfuegbar fuer {source_rel}; Filemap bleibt unveraendert.")
            counts = {"scanned": 1, "converted": 0, "skipped": 0, "conversion_required": 1, "failed": 0}
            storage_summary["counts"] = counts
            requirement = {"source": bounded_text(source_rel), "capability": "doc_converter", "message": bounded_text(message)}
            return _finish_only_file(run_state, storage_summary, len(files), requirement)

        version_rel = None
        if needs_conversion:
            version_rel = _only_file_version_rel(source_rel, output_rel)
            mirror_name = PurePosixPath(planned_mirror_rel).name
            derivative_name = PurePosixPath(canonical_derivative_rel).name if canonical_derivative_rel else None
            dest_rel = f"{version_rel}/{mirror_name}"
            derivative_rel = f"{version_rel}/{derivative_name}" if derivative_name else None
        else:
            mirror_name = derivative_name = None
            dest_rel = existing_mirror_rel
            derivative_rel = existing_derivative_rel
        dest_abs = absolute(dest_rel)
        derivative_abs = absolute(derivative_rel) if derivative_rel else None

        # --- target/ownership containment --------------------------------------
        claimed = {}
        for key, entry in files.items():
            if key == source_rel:
                continue
            for artifact in (entry.get("markdown_mirror"), (entry.get("derivative") or {}).get("path")):
                if isinstance(artifact, str):
                    claimed.setdefault(normalize_workspace_relative_path(artifact).casefold(), key)
        owned = {
            normalize_workspace_relative_path(path).casefold()
            for path in (base_existing.get("markdown_mirror"), (base_existing.get("derivative") or {}).get("path"))
            if isinstance(path, str) and normalize_workspace_relative_path(path)
        }
        protected = {
            normalized.casefold()
            for normalized in (
                filemap_rel,
                normalize_workspace_relative_path(resolved.get("output_json")),
                normalize_workspace_relative_path(resolved.get("output_md")),
                normalize_workspace_relative_path(resolved.get("curation_json")),
            )
            if normalized
        }
        seen_targets = set()
        for label, rel in (("markdown mirror", dest_rel), ("derivative", derivative_rel)):
            if not rel:
                continue
            folded = rel.casefold()
            if folded in seen_targets:
                raise ConversionRunError("mirror-plan", f"{label} target collides with the other artifact of {source_rel}: {rel}", sid)
            seen_targets.add(folded)
            if folded in claimed:
                raise ConversionRunError("mirror-plan", f"{label} target {rel} is already claimed by filemap entry {claimed[folded]!r}", sid)
            if folded in protected:
                raise ConversionRunError("mirror-plan", f"{label} target {rel} is this storage's filemap/curation file", sid)
            target_abs = absolute(rel)
            expected_target = os.path.join(real_output, *PurePosixPath(rel).parts[len(PurePosixPath(output_rel).parts):])
            if not _same_path(os.path.realpath(target_abs), expected_target):
                raise ConversionRunError("mirror-plan", f"{label} target {rel} resolves through a link or outside output_dir", sid)
            if os.path.lexists(get_safe_path(target_abs)) and folded not in owned:
                raise ConversionRunError("mirror-plan", f"{label} target {rel} already exists and is not owned by this entry; refusing to overwrite", sid)

        try:
            overlay = curation_overlays[sid]
        except KeyError:
            overlay = None

        stat_result = os.stat(get_safe_path(src_abs))
        task = {
            "src_abs": src_abs,
            "src_rel": source_rel,
            "dest_abs": dest_abs,
            "dest_rel": dest_rel,
            "src_mtime": datetime.datetime.fromtimestamp(stat_result.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
            "src_version": get_file_version(filename),
            "src_sha256": hash_local_source(src_abs),
            "stat": stat_result,
            "is_doc": is_doc,
            "is_pdf": is_pdf,
            "derivative_abs": derivative_abs,
            "derivative_rel": derivative_rel,
            "cloud_path_abs": cloud_path_abs,
            "ocr_policy": ocr_policy,
            "redo_ocr": redo_ocr,
            "task_num": 1,
        }
        if is_doc and needs_conversion:
            # Short, unique run directory inside the canonical Data Zone `data/`:
            # the external DOC converter needs a short path; LibreOffice additionally
            # keeps its profile here. Word-COM has no profile. The copied source must
            # not leave the Data Zones and nothing is deleted.
            task["doc_staging_root"] = absolute(
                f"{DOC_STAGING_ROOT_REL}/{uuid.uuid4().hex[:8]}"
            )
        try:
            overlay_entry = overlay.match(source_rel, task["src_sha256"]) if overlay else None
        except ValueError as exc:
            raise ConversionRunError("curation", str(exc), sid) from exc

        counts = {"scanned": 1, "converted": 0, "skipped": 0, "conversion_required": 0, "failed": 0}
        storage_summary["counts"] = counts
        now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        current_record = None
        journal_open = False
        committed = False
        entry_changed = False
        version_record = None
        entry_old_digest = entry_digest(base_existing) if member is not None else None

        def make_record(state_name, version=None, entry_new=None):
            return {
                "schema": SCHEMA_VERSION,
                "source": source_rel,
                "state": state_name,
                "filemap": {"path": filemap_rel},
                "entry": {"old_sha256": entry_old_digest, "new_sha256": entry_new},
                "version": version,
            }

        journal_relative = f"{journal_rel}/{os.path.basename(journal.path)}"

        def journal_claiming_entry():
            """An entry of the target filemap that claims the journal path.

            Every entry is checked - including the selected source's own entry - and
            the comparison applies the same Windows aliasing as the filesystem
            (case-insensitive, and trailing dots/spaces in a component are ignored).
            Writing the journal would overwrite that entry's artifact, so the run
            must fail closed before the first journal write.  No scan, no other
            filemap.
            """
            folded_journal = journal_alias_key(journal_relative)
            if folded_journal is None:
                return "the journal path itself"
            for key, entry in files.items():
                if not isinstance(entry, dict):
                    continue
                derivative = entry.get("derivative")
                candidates = [
                    entry.get("markdown_mirror"),
                    derivative.get("path") if isinstance(derivative, dict) else None,
                ]
                for candidate in candidates:
                    if isinstance(candidate, str) and journal_alias_key(candidate) == folded_journal:
                        return key
            return None

        def begin_journal(version=None):
            nonlocal journal_open, current_record
            if not _same_path(os.path.realpath(journal.dir_abs), os.path.join(real_output, JOURNAL_DIR)):
                raise _only_file_error("journal directory resolves through a link or outside output_dir", sid)
            claiming = journal_claiming_entry()
            if claiming is not None:
                raise ConversionRunError(
                    "journal",
                    f"the journal path {journal_relative} is claimed by filemap entry "
                    f"{claiming!r}; refusing to write the journal",
                    sid,
                )
            current_record = make_record("planned", version)
            journal.save(current_record)
            fsync_directory(output_path_abs)
            journal_open = True
            crash_point("planned")

        def fail_cleanup(cause):
            """A failure before the commit leaves the old version active.

            Nothing is closed, moved or deleted: the journal and the (possibly
            partial) version stay in place and are reported.  Only a commit that
            demonstrably crossed is treated as committed.
            """
            nonlocal committed
            if committed:
                return False
            if current_record is not None:
                try:
                    live_digest = _read_only_file_entry(filemap_json_abs, source_rel)[3]
                except (OSError, UnicodeDecodeError, FilemapError):
                    live_digest = None
                if _only_file_commit_crossed(current_record, live_digest):
                    committed = True
                    return True
            if journal_open:
                state["journal"] = f"{journal_rel}/{os.path.basename(journal.path)}"
                retained = journal.existing_version_path(current_record or {}, real_output)
                if retained:
                    state["retained_version"] = bounded_text(retained)
            return False

        stage_mirror = None
        stage_derivative = None
        try:
            if needs_conversion:
                # The version directory is unique per run and is not referenced by the
                # filemap yet, so the artifacts are written **directly** into it: no
                # staging directory, no directory rename, no cleanup.
                begin_journal({
                    "dir": version_rel,
                    "mirror": None,
                    "derivative": None,
                })
                version_abs = absolute(version_rel)
                try:
                    os.makedirs(get_safe_path(version_abs))
                except OSError as exc:
                    raise _only_file_error(f"cannot create the version directory: {exc}", sid) from exc
                expected_version = os.path.join(
                    os.path.realpath(absolute(journal.version_root())),
                    *PurePosixPath(version_rel).parts[len(PurePosixPath(journal.version_root()).parts):],
                )
                if os.path.islink(get_safe_path(version_abs)) or not _same_path(
                    os.path.realpath(version_abs), expected_version
                ):
                    raise _only_file_error("the version directory resolves through a link", sid)
                _fsync_ancestors(version_abs, output_path_abs)
                crash_point("writing")
                if os.environ.get("CLOUD_ATLAS_ONLY_FILE_CRASH_AFTER") == "partial":
                    partial = os.path.join(version_abs, "deriv.partial")
                    with open(partial, "wb") as handle:
                        handle.write(b"PARTIAL")
                        handle.flush()
                        os.fsync(handle.fileno())
                    os._exit(137)

                derivative_tmp_abs = str(Path(version_abs) / derivative_name) if derivative_name else None
                task["derivative_abs"] = derivative_tmp_abs
                task["keep_staging"] = True
                stage_derivative = None
                if args.force:
                    task["force"] = True
                results = run_conversion_tasks(
                    [task], file_timeout=args.file_timeout, max_jobs=1,
                    ocr_policy=ocr_policy, redo_ocr=redo_ocr, total_count=1,
                )
                res = results.get(source_rel, {"success": False, "error": "Unknown error"})
                if not res.get("success"):
                    err_msg = str(res.get("error") or "Conversion failed")
                    fail_cleanup(RuntimeError(err_msg))
                    if res.get("conversion_required") or is_doc:
                        counts["conversion_required"] = 1
                        requirement = {
                            "source": bounded_text(source_rel),
                            "capability": bounded_text(res.get("capability") or conversion_capability(err_msg)),
                            "message": bounded_text(err_msg),
                        }
                        return _finish_only_file(run_state, storage_summary, len(files), requirement)
                    counts["failed"] = 1
                    raise ConversionRunError("conversion", f"conversion of {source_rel} failed: {err_msg}", sid)

                if derivative_name and res.get("derivative_path"):
                    if not os.path.isfile(get_safe_path(derivative_tmp_abs)) or os.path.getsize(get_safe_path(derivative_tmp_abs)) == 0:
                        raise ConversionRunError("conversion", f"derivative of {source_rel} is missing or empty", sid)
                    res["derivative_path"] = derivative_rel
                    stage_derivative = derivative_tmp_abs
                else:
                    # local_derivative without OCR: the worker produces no derivative.
                    res.pop("derivative_path", None)

                file_entry = build_converted_file_entry(task, res, dest_rel, ocr_policy, now_str)
                assert_not_in_cloud_dir(dest_abs, cloud_path_abs)
                source_uri = normalize_workspace_relative_path(source_rel)
                markdown_body = neutralize_missing_local_image_links(res["markdown_body"], dest_abs)
                metadata = build_cloud_artifact_metadata(
                    source_uri=source_uri,
                    source_sha256=task["src_sha256"],
                    artifact_sha256=calculate_markdown_payload_sha256(markdown_body),
                    converter=res.get("conversion_method") or "markitdown-direct",
                    data_classification=resolved["data_classification"],
                    retention_class=resolved["retention_class"],
                    owner=resolved["owner"],
                    synced_at=datetime.datetime.now(datetime.timezone.utc),
                )
                stage_mirror = str(Path(version_abs) / mirror_name)
                # Direct write (no temp, no replace): the version directory is unique
                # and unreferenced until the filemap commit.
                write_markdown_file(stage_mirror, metadata, markdown_body, atomic=False)
                file_entry["artifact_metadata"] = dict(metadata)
                fsync_file(stage_mirror)
                if stage_derivative:
                    fsync_file(stage_derivative)
                fsync_directory(version_abs)
                version_record = {
                    "dir": version_rel,
                    "mirror": {"path": dest_rel, "sha256": sha256_file(get_safe_path(stage_mirror))},
                    "derivative": (
                        {"path": derivative_rel, "sha256": sha256_file(get_safe_path(stage_derivative))}
                        if derivative_rel and res.get("derivative_path") else None
                    ),
                }
                if version_record["mirror"]["sha256"] is None:
                    raise ConversionRunError("conversion", f"mirror of {source_rel} is missing after write", sid)
                if version_record["derivative"] and version_record["derivative"]["sha256"] is None:
                    raise ConversionRunError("conversion", f"derivative of {source_rel} is missing after write", sid)
                # Record the checksums before the crash point so recovery can verify
                # exactly these files.
                current_record = make_record("planned", version_record)
                journal.save(current_record)
                crash_point("temp")
                counts["converted"] = 1
            else:
                file_entry = build_unchanged_file_entry(task, base_existing, dest_rel, doc_converter, workspace_root)
                counts["skipped"] = 1

            new_entry = merge_curated_metadata(
                _without_stale_mirror_flag(base_existing), file_entry, overlay_entry,
                overlay_active=overlay is not None,
            )
            try:
                validate_file_entry(source_rel, new_entry, scan_dir=cloud_rel, output_dir=output_rel)
            except FilemapError as exc:
                raise ConversionRunError("filemap", str(exc), sid) from exc
            entry_changed = member is None or json.loads(json.dumps(new_entry)) != base_existing
            if journal_open and version_record is not None and not entry_changed:
                # Defensive: a converted run must change the entry (new paths).
                journal_open = False
                current_record = None
                version_record = None
            if entry_changed and not journal_open:
                begin_journal(version=None)
            if journal_open:
                # No directory rename: the artifacts were written directly into their
                # final, unique version directory.
                # --- the filemap replace is the single commit point -----------------
                try:
                    live_text, live_map, _member, live_digest = _read_only_file_entry(filemap_json_abs, source_rel)
                    if live_digest != entry_old_digest:
                        raise ConversionRunError(
                            "conflict", "the filemap entry changed while this run was staging", sid,
                        )
                    new_text = splice_entry(live_map, source_rel, new_entry)
                    verify_splice(live_map, new_text, source_rel, new_entry)
                    expected_digest = hashlib.sha256(live_text.encode("utf-8")).hexdigest()
                    entry_new_digest = entry_digest(json.loads(json.dumps(new_entry)))

                    def arm_commit():
                        """Persist the ``staged`` record as the last step before the replace.

                        Recovery never deletes or moves the version; it reports it as
                        ``retained_version`` when the journal is not committed.
                        """
                        nonlocal current_record
                        current_record = make_record("staged", version_record, entry_new_digest)
                        journal.save(current_record)
                        crash_point("staged")

                    write_text_atomic_cas(
                        filemap_json_abs, new_text,
                        expected_sha256=expected_digest,
                        mode=filemap_mode, safe_path=get_safe_path,
                        tmp_path=journal.filemap_temp_path(),
                        before_replace=arm_commit,
                    )
                    committed = True
                except (OSError, UnicodeDecodeError, FilemapError) as exc:
                    raise ConversionRunError("filemap", f"cannot re-read {filemap_rel}: {exc}", sid) from exc
                crash_point("filemap")
                try:
                    # The journal is left in place: publishing never archives,
                    # moves or deletes it.  Its ``committed`` state is the proof the
                    # next run needs to continue; anything else fails closed there.
                    current_record = dict(current_record, state="published")
                    journal.save(current_record)
                    crash_point("published")
                    current_record = dict(current_record, state="committed")
                    journal.save(current_record)
                    crash_point("committed")
                except (OSError, JournalError) as exc:
                    # The filemap commit is done; a leftover journal must not fail
                    # this run.  Nothing is archived or removed.
                    state["journal"] = f"{journal_rel}/{os.path.basename(journal.path)}"
                    print(f"Warning: cannot record the final journal state: {exc}")
            else:
                committed = True
        except BaseException as exc:
            if not committed:
                committed = fail_cleanup(exc)
            if not committed:
                raise

        state["artifacts_changed"] = bool(needs_conversion)
        state["entry_changed"] = entry_changed
        state["action"] = ("created" if member is None else "updated") if entry_changed else "unchanged"
        if version_rel:
            state["version"] = bounded_text(version_rel)
        if dest_rel:
            state["mirror"] = bounded_text(dest_rel)
        if entry_changed:
            _quiet_print(f"Saved filemap JSON to {filemap_json_abs}")
        _quiet_print(f"\nZusammenfassung fuer {sid}: {counts['converted']} konvertiert, {counts['skipped']} aktuell, Eintrag {state['action']}.")
        return _finish_only_file(run_state, storage_summary, len(files) + (1 if member is None and entry_changed else 0))
    finally:
        storage_lock.__exit__()




def _finish_only_file(run_state, storage_summary, file_count, requirement=None):
    storage_summary["success"] = requirement is None
    storage_summary["file_count"] = file_count
    if requirement is not None:
        storage_summary["conversion_requirements"] = [requirement]
        run_state.setdefault("conversion_requirements", []).append(
            {"storage_id": storage_summary["storage_id"], **requirement}
        )
    run_state["storages"].append(storage_summary)
    run_state.pop("partial_storage", None)
    return run_state


def main(argv=None):
    """CLI entrypoint with a pure-stdout canonical ``--json`` mode."""
    arguments = list(sys.argv[1:] if argv is None else argv)
    json_requested = "--json" in arguments
    try:
        args = parse_args(arguments)
    except SystemExit as exc:
        exit_code = int(exc.code) if isinstance(exc.code, int) else 2
        if json_requested:
            print(json.dumps(make_envelope(
                False,
                "Failed",
                "Invalid command-line arguments.",
                {"target": None, "storages": []},
                {"phase": "arguments", "type": "ArgumentError", "message": "Invalid command-line arguments."},
            ), ensure_ascii=False))
            return exit_code
        return exit_code

    run_state = {"target": None, "storages": []}
    try:
        if args.json:
            # The converter has a long-standing, useful human progress stream.
            # In JSON mode it is intentionally redirected, not suppressed.
            with contextlib.redirect_stdout(sys.stderr):
                run_conversion(args, run_state)
        else:
            run_conversion(args, run_state)
    except ConversionRunError as exc:
        if args.json:
            error = {
                "phase": exc.phase,
                "storage_id": bounded_text(exc.storage_id) if exc.storage_id is not None else None,
                "type": type(exc).__name__,
                "message": bounded_text(exc),
            }
            print(json.dumps(make_envelope(False, "Failed", str(exc), run_state, error), ensure_ascii=False))
        else:
            print(f"Error: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        error = {
            "phase": "runtime",
            "storage_id": run_state.get("partial_storage", {}).get("storage_id"),
            "type": type(exc).__name__,
            "message": bounded_text(exc),
        }
        if args.json:
            print(json.dumps(make_envelope(False, "Failed", str(exc), run_state, error), ensure_ascii=False))
        else:
            print(f"Error: {exc}", file=sys.stderr)
        return 1

    if run_state.get("storage_errors"):
        first_error = run_state["storage_errors"][0]
        message = f"Conversion completed with {len(run_state['storage_errors'])} failed storage(s)."
        error = {
            "phase": "storage",
            "storage_id": first_error["storage_id"],
            "type": "StorageFailures",
            "message": bounded_text(message),
        }
        if args.json:
            print(json.dumps(make_envelope(False, "Failed", message, run_state, error), ensure_ascii=False))
        return 1

    if run_state.get("conversion_requirements"):
        requirements = run_state["conversion_requirements"]
        message = f"Conversion requires attention for {len(requirements)} file(s)."
        error = {
            "phase": "conversion",
            "type": "ConversionRequired",
            "message": bounded_text(message),
            "requirements": requirements,
        }
        if args.json:
            print(json.dumps(make_envelope(False, "ConversionRequired", message, run_state, error), ensure_ascii=False))
        else:
            print(message, file=sys.stderr)
        return 1

    if args.json:
        converted = sum(item.get("counts", {}).get("converted", 0) for item in run_state["storages"])
        print(json.dumps(make_envelope(
            True,
            "Completed",
            f"Converted cloud documents for {len(run_state['storages'])} storage(s); {converted} file(s) converted.",
            run_state,
        ), ensure_ascii=False))
    return 0

if __name__ == "__main__":
    sys.exit(main())

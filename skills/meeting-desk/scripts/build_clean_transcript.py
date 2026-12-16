#!/usr/bin/env python3
"""Deterministic Raw-to-Clean transcript builder with correction provenance.

Implements the ``meeting-desk`` §2b contract (two-artifact principle with
inline marking): the raw transcript (``*.transcript.raw.md``) stays untouched
as evidence; this tool derives the cleaned version
(``*.transcript.md``) from raw text plus a corrections file, so the cleaned
file is fully reproducible from its two sources and the same metadata options.

Corrections file schema (``meeting-corrections/1``, see
``corrections-template.json``)::

    {
      "schema": "meeting-corrections/1",
      "pairs": [{"orig", "corr", "cat", "ref", "note"}],
      "regex_pairs": [{"pattern", "corr", "cat", "ref", "note"}],
      "rules": [{"id", "pattern", "repl", "note", "ref"}],
      "unklar": [{"token", "guess", "why"}]
    }

* ``pairs``/``regex_pairs`` become inline prose pairs
  ``"orig" → "corr" [korr: cat → ref]`` (entity level only: names,
  abbreviations, IDs, domain terms).
* ``rules`` are silent normalizations applied without an inline pair
  (orthography with no factual content); each rule is listed once in the
  file header with its hit count.
* ``unklar`` tokens are kept verbatim with an ``[unklar: ...]`` marker and
  listed in the header table; nothing is guessed without a workspace anchor.

All operations match the original body; overlapping edits are rejected.
Generated markup is never matched again. The header (frontmatter, Bereinigungsliste, rule table,
open-questions table) is generated from the same data, so counts are
exact.

Publication is delegated to the canonical meeting writer
(``scripts/ingest_meeting.py``): only the registered ``transcript_path`` of the
uniquely identified meeting may be updated, and only while it is provably
writer-owned. ``--check`` remains purely read-only. There is no second
file/register publisher in this builder.

CLI emits one canonical JSON envelope on stdout and exits ``0`` (built,
unchanged or check clean), ``1`` (``--check`` drift), ``2``
(input/runtime/schema error), ``3`` (``recovery_required``).
"""

from __future__ import annotations

import argparse
import datetime
import importlib.util
import json
import os
import re
import stat
import sys
import tempfile
from pathlib import Path
from typing import Any

ACTION = "build_clean_transcript"
SCHEMA = "meeting-corrections/1"
MAX_FRONTMATTER_BYTES = 4 * 1024 * 1024

_PAIR_FMT = "\u201e{orig}\u201c \u2192 \u201e{corr}\u201c [korr: {cat} \u2192 {ref}]"
_UNKLAR_FMT = "{token} [unklar: kein Workspace-Beleg]"


def _envelope(payload: dict[str, Any]) -> str:
    """Serialize the canonical CLI envelope (sorted keys, LF)."""
    success = payload.pop("ok")
    message = str(payload.pop("error", "Completed" if success else "Output differs"))[:1000]
    return json.dumps({"action": ACTION, "success": success,
                       "state": "Completed" if success else ("Drift" if payload.get("drift") else "Failed"),
                       "message": message,
                       "data": {k: v for k, v in payload.items() if k != "action"},
                       "error": None if success else {"type": "Drift" if payload.get("drift") else "Error",
                                                       "message": message}},
                      ensure_ascii=False, sort_keys=True)


def _emit_text(text: str) -> None:
    """Write exactly one UTF-8 line independent of the console codepage."""
    payload = text if text.endswith("\n") else text + "\n"
    buffer = getattr(sys.stdout, "buffer", None)
    if buffer is not None:
        buffer.write(payload.encode("utf-8"))
        buffer.flush()
    else:
        sys.stdout.write(payload)
        sys.stdout.flush()


def _fail(reason: str, **extra: Any) -> int:
    _emit_text(_envelope({"ok": False, "action": ACTION, "error": reason, **extra}))
    return 2


def _fail_recovery(reason: str, **extra: Any) -> int:
    envelope = {"action": ACTION, "success": False, "state": "RecoveryRequired",
                "message": reason[:1000],
                "data": {k: v for k, v in extra.items() if k != "action"},
                "error": {"type": "RecoveryRequired", "message": reason[:1000]}}
    _emit_text(json.dumps(envelope, ensure_ascii=False, sort_keys=True))
    return 3


def _load_corrections(path: Path) -> tuple[dict[str, Any] | None, str | None]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None, f"corrections file not found: {path}"
    except json.JSONDecodeError as exc:
        return None, f"corrections file is not valid JSON: {exc}"
    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        return None, f"unsupported schema (need {SCHEMA!r})"
    for key in ("pairs", "regex_pairs", "rules", "unklar"):
        items = data.get(key, [])
        if not isinstance(items, list):
            return None, f"{key!r} must be a list"
        for i, item in enumerate(items):
            if not isinstance(item, dict):
                return None, f"{key}[{i}] must be an object"
            required = {"pairs": ("orig", "corr", "cat", "ref"),
                        "regex_pairs": ("pattern", "corr", "cat", "ref"),
                        "rules": ("id", "pattern", "repl", "note", "ref"),
                        "unklar": ("token", "why")}[key]
            for field in required:
                if not isinstance(item.get(field), str) or (field != "repl" and not item[field].strip()):
                    return None, f"{key}[{i}].{field} must be a non-empty string"
            if any(not isinstance(value, str) for value in item.values()):
                return None, f"{key}[{i}] fields must be strings"
    ids = [r["id"] for r in data.get("rules", [])]
    if len(ids) != len(set(ids)):
        return None, "rule IDs must be unique"
    for i, p in enumerate(data.get("pairs", [])):
        if not p.get("orig") or not p.get("corr"):
            return None, f"pairs[{i}] needs non-empty 'orig' and 'corr'"
    for i, p in enumerate(data.get("regex_pairs", [])):
        if not p.get("pattern") or not p.get("corr"):
            return None, f"regex_pairs[{i}] needs non-empty 'pattern' and 'corr'"
        try:
            re.compile(p["pattern"])
        except re.error as exc:
            return None, f"regex_pairs[{i}] invalid pattern: {exc}"
    for i, r in enumerate(data.get("rules", [])):
        if not r.get("id") or not r.get("pattern") or "repl" not in r:
            return None, f"rules[{i}] needs 'id', 'pattern' and 'repl'"
        try:
            re.compile(r["pattern"])
        except re.error as exc:
            return None, f"rules[{i}] invalid pattern: {exc}"
    for i, u in enumerate(data.get("unklar", [])):
        if not u.get("token"):
            return None, f"unklar[{i}] needs non-empty 'token'"
    return data, None


def _apply(data: dict[str, Any], body: str) -> tuple[str, dict[str, Any]]:
    pair_rows: list[list[Any]] = []
    unklar_rows: list[list[Any]] = []
    rule_hits: dict[str, int] = {}
    rule_meta: dict[str, dict[str, str]] = {}
    pair_count = 0
    unklar_count = 0

    # Match only the untouched source. Render once, after checking all spans.
    # No operation can inspect or rewrite generated prose pairs / evidence links.
    edits: list[tuple[int, int, str]] = []

    def matches(pattern: str) -> list[re.Match[str]]:
        found = list(re.finditer(pattern, body))
        if any(m.start() == m.end() for m in found):
            raise ValueError("zero-width corrections are not allowed")
        return found

    for p in data.get("pairs", []):
        found = matches(re.escape(p["orig"]))
        n = len(found)
        if n:
            edits.extend((m.start(), m.end(), _PAIR_FMT.format(
                orig=m.group(), corr=p["corr"], cat=p["cat"], ref=p["ref"])) for m in found)
            pair_count += n
            pair_rows.append([p["orig"], p["corr"], p.get("cat", ""),
                              p.get("ref", ""), n, p.get("note", "")])
    for p in data.get("regex_pairs", []):
        found = matches(p["pattern"])
        n = len(found)
        if n:
            edits.extend((m.start(), m.end(), _PAIR_FMT.format(
                orig=m.group(), corr=p["corr"], cat=p["cat"], ref=p["ref"])) for m in found)
            pair_count += n
            disp = re.sub(r"\\b|\(\?i\)", "", p["pattern"])
            pair_rows.append([disp, p["corr"], p.get("cat", ""),
                              p.get("ref", ""), n, p.get("note", "")])
    for r in data.get("rules", []):
        found = [(m, m.expand(r["repl"])) for m in matches(r["pattern"])]
        found = [(m, replacement) for m, replacement in found if m.group() != replacement]
        n = len(found)
        edits.extend((m.start(), m.end(), replacement) for m, replacement in found)
        rule_hits[r["id"]] = rule_hits.get(r["id"], 0) + n
        rule_meta[r["id"]] = {"note": r.get("note", ""), "ref": r.get("ref", "") or "-"}
    for u in data.get("unklar", []):
        found = matches(re.escape(u["token"]))
        n = len(found)
        if n:
            edits.extend((m.start(), m.end(), _UNKLAR_FMT.format(token=m.group())) for m in found)
            unklar_count += n
            unklar_rows.append([u["token"], u.get("guess", ""), n, u.get("why", "")])

    chunks, end = [], 0
    for start, stop, replacement in sorted(edits):
        if start < end:
            raise ValueError("overlapping corrections: keep exactly one operation per source span")
        chunks.extend((body[end:start], replacement))
        end = stop
    chunks.append(body[end:])
    body = "".join(chunks)

    stats = {"corrections_count": pair_count, "unklar_count": unklar_count,
             "rules": rule_hits, "pairs": len(pair_rows),
             "unklar_types": len(unklar_rows)}
    tables = {"pair_rows": pair_rows, "unklar_rows": unklar_rows,
              "rule_meta": rule_meta}
    return body, {"stats": stats, "tables": tables}


_CALENDAR_DAY = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})\Z")
_EPOCH_MILLIS = re.compile(r"[+-]?[0-9]+\Z")


def _normalize_date(value: str) -> tuple[str, str]:
    """Render ``--date`` as ``(frontmatter value, default dateString)``.

    Absent -> ``null``; epoch milliseconds -> the integer; a strict ISO calendar
    day ``YYYY-MM-DD`` -> the quoted day (also the default ``dateString``). A bare
    day carries no time, so no midnight start is ever invented or converted.
    """
    if not value:
        return "null", ""
    if _EPOCH_MILLIS.match(value):
        return str(int(value)), ""
    day = _CALENDAR_DAY.match(value)
    if day:
        try:
            datetime.date(*(int(part) for part in day.groups()))
        except ValueError:
            day = None
    if not day:
        shown = value if len(value) <= 40 else value[:40] + "..."
        raise ValueError(f"--date must be an ISO calendar day YYYY-MM-DD (for example "
                         f"2026-10-27) or an integer of epoch milliseconds; got {shown!r}")
    return json.dumps(value), value


def _header(meeting_id: str, title: str, date: str, datestring: str | None,
            raw_name: str, result: dict[str, Any]) -> str:
    # ``datestring=None`` means "not supplied" (defaults to an ISO day); any string,
    # including an explicit empty one, is kept exactly as given.
    stats = result["stats"]
    tables = result["tables"]
    date_value, default_label = _normalize_date(date)
    out = [
        "---",
        f'meeting_id: {json.dumps(meeting_id, ensure_ascii=False)}',
        f'title: {json.dumps(title, ensure_ascii=False)}',
        f'date: {date_value}',
        f'dateString: {json.dumps(default_label if datestring is None else datestring, ensure_ascii=False)}',
        f'source_raw: {json.dumps(raw_name, ensure_ascii=False)}',
        f'corrections_count: {stats["corrections_count"]}',
        f'unklar_count: {stats["unklar_count"]}',
        "provenance: meeting-desk §2b (Zwei-Artefakt-Prinzip + Inline-Markierung)",
        "---",
        "",
        "# Bereinigungsliste (Original → Korrektur, mit Beleg)",
        "",
        "| # | Original | Korrektur | Kategorie | Beleg | n | Notiz |",
        "|---|----------|-----------|-----------|-------|---|-------|",
    ]
    for i, (o, c, k, r, n, no) in enumerate(tables["pair_rows"], 1):
        out.append(_table_row([i, o, c, k, r, n, no]))
    out += ["", "# Normalisierungsregeln (stillschweigend, regelhaft, ohne Inline-Paar)",
            "", "| Regel | Beschreibung | Beleg | n |",
            "|-------|--------------|-------|---|"]
    for rid in sorted(tables["rule_meta"], key=lambda c: (c != "R1", c)):
        meta = tables["rule_meta"][rid]
        out.append(_table_row([rid, meta['note'], meta['ref'], result['stats']['rules'].get(rid, 0)]))
    out += ["", "# Offene Stellen (Original bleibt — kein Workspace-Beleg)", "",
            "| Token (Belegstelle sinngemäß) | Vermutung | n | Warum kein Beleg |",
            "|------------------------------|-----------|---|------------------|"]
    for tok, guess, n, why in tables["unklar_rows"]:
        out.append(_table_row([tok, guess, n, why]))
    out += ["", "---", ""]
    return "\n".join(out) + "\n"


def _table_row(values: list[Any]) -> str:
    def cell(value: Any) -> str:
        return (str(value).replace("&", "&amp;").replace("<", "&lt;")
                .replace(">", "&gt;").replace("\\", "&#92;").replace("|", "&#124;")
                .replace("\r", "&#13;").replace("\n", "&#10;"))
    return "| " + " | ".join(cell(v) for v in values) + " |"


def _workspace_path(workspace: Path, path: Path) -> Path:
    target = path.resolve()
    zones = ("memory/references", "memory/evidence", "memory/cloud", "data")
    if not any(target.is_relative_to((workspace / zone).resolve())
               and (workspace / zone).resolve().is_relative_to(workspace) for zone in zones):
        raise ValueError("path must be inside a canonical workspace data zone")
    bundle = Path(__file__).resolve().parents[3]
    if target.is_relative_to(bundle):
        raise ValueError("runtime writes into the skill bundle are forbidden")
    return target


_WRITER: Any = None


def _writer() -> Any:
    """Load the canonical writer module (single publication owner)."""
    global _WRITER
    if _WRITER is None:
        path = Path(__file__).with_name("ingest_meeting.py")
        spec = importlib.util.spec_from_file_location("_meeting_desk_writer", path)
        if spec is None or spec.loader is None:
            raise RuntimeError("canonical meeting writer is unavailable")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _WRITER = module
    return _WRITER


def _require_lock(workspace: Path, lease_id: str | None, conversation_id: str | None,
                  lock_root: str | None = None) -> None:
    # The guard is loaded in place from the trusted installation; no copy and no
    # legacy bypass. Resolution order: flag, operator environment, sibling skill.
    writer = _writer()
    try:
        module = writer._load_guard(writer._trusted_lock_root(lock_root))
    except writer._Reject as exc:
        # Installation/path mistakes stay actionable; they are not lease failures.
        raise RuntimeError(str(exc)) from None
    except Exception:
        raise RuntimeError("the trusted workspace-lock guard cannot be loaded") from None
    try:
        writer._require_lease(writer._Guard(module, workspace, lease_id, conversation_id))
    except Exception:
        raise RuntimeError("an owned active workspace-lock lease is required") from None


def _validate_refs(data: dict[str, Any], workspace: Path) -> None:
    for key in ("pairs", "regex_pairs", "rules"):
        for item in data.get(key, []):
            ref = item["ref"].split("#", 1)[0]
            path = (workspace / ref).resolve()
            if ref.startswith("memory/references/"):
                if not path.is_relative_to(workspace / "memory/references") or not path.is_file():
                    raise ValueError(f"{key}: ref needs an existing memory/references/ workspace document")
            elif ref.startswith("memory/operations/"):
                if not path.is_relative_to(workspace / "memory/operations") or not path.is_file():
                    raise ValueError(f"{key}: ref needs an existing memory/operations/ workspace document")
            else:
                raise ValueError(f"{key}: ref must be in memory/references/ or memory/operations/ workspace zone")


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".",
                               suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _template() -> dict[str, Any]:
    return json.loads(Path(__file__).with_name("corrections-template.json").read_text(encoding="utf-8"))


def _read_out_frontmatter_text(workspace: Path, value: str) -> str:
    """Contain and bound the --out read used for --check frontmatter resolution."""
    path = Path(value)
    try:
        target = _workspace_path(workspace, path)
    except ValueError as exc:
        raise ValueError(f"--meeting-id is required and --out is invalid: {exc}") from None
    try:
        lexical_info = path.lstat()
    except FileNotFoundError:
        raise ValueError(f"--meeting-id is required and --out cannot be read: {value}") from None
    except OSError as exc:
        raise ValueError(f"--meeting-id is required and --out cannot be read: {exc}") from None
    if stat.S_ISLNK(lexical_info.st_mode) or not stat.S_ISREG(lexical_info.st_mode):
        raise ValueError(f"--meeting-id is required and --out is not a regular file: {value}")
    if lexical_info.st_size > MAX_FRONTMATTER_BYTES:
        raise ValueError("--meeting-id is required and --out exceeds the supported size")
    try:
        info = target.lstat()
    except OSError as exc:
        raise ValueError(f"--meeting-id is required and --out cannot be read: {exc}") from None
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
        raise ValueError(f"--meeting-id is required and --out is not a regular file: {value}")
    if info.st_size > MAX_FRONTMATTER_BYTES:
        raise ValueError("--meeting-id is required and --out exceeds the supported size")
    try:
        with target.open("rb") as handle:
            raw = handle.read(MAX_FRONTMATTER_BYTES + 1)
    except OSError as exc:
        raise ValueError(f"--meeting-id is required and --out cannot be read: {exc}") from None
    if len(raw) > MAX_FRONTMATTER_BYTES:
        raise ValueError("--meeting-id is required and --out exceeds the supported size")
    try:
        return raw.decode("utf-8")
    except UnicodeError:
        raise ValueError("--meeting-id is required and --out is not valid UTF-8") from None


def _frontmatter_meeting_id(text: str) -> str | None:
    """Return the leading frontmatter ``meeting_id`` JSON string, if any."""
    match = re.match(r"\A\ufeff?---\r?\n(.*?)\r?\n---(?:\r?\n|\Z)", text, re.S)
    if not match:
        return None
    values: list[str] = []
    for line in match.group(1).splitlines():
        if line.startswith("meeting_id:"):
            raw = line[len("meeting_id:"):].strip()
            try:
                parsed = json.loads(raw)
            except ValueError:
                return None
            if not isinstance(parsed, str) or not parsed.strip():
                return None
            values.append(parsed)
    if len(values) != 1:
        return None
    return values[0]


def _derive_workspace_from_raw(raw_arg: str) -> Path:
    """Derive the workspace root from the canonical zone segment of ``--raw``."""
    resolved = Path(raw_arg).resolve()
    parts = resolved.parts
    candidates: list[Path] = []
    for index in range(1, len(parts)):
        if tuple(parts[index:index + 2]) in (
                ("memory", "references"), ("memory", "evidence"), ("memory", "cloud")):
            candidates.append(Path(*parts[:index]))
        elif parts[index] == "data":
            candidates.append(Path(*parts[:index]))
    for candidate in reversed(candidates):
        if candidate.is_dir() and resolved.is_relative_to(candidate):
            return candidate
    raise ValueError(
        "--raw path has no canonical workspace data zone segment (memory/references, "
        "memory/evidence, memory/cloud or data); cannot derive the workspace root for "
        "--check")


def _registered_entry(workspace: Path, meeting_id: str) -> dict[str, Any]:
    writer = _writer()
    try:
        root = writer._workspace_root(workspace)
        _register, entries, _raw = writer._read_register(root)
    except writer._Reject as exc:
        raise ValueError(str(exc)) from None
    matches: list[dict[str, Any]] = []
    for entry in entries:
        names, _pairs = writer._entry_identities(entry)
        source = entry.get("source")
        external = source.get("external_id") if isinstance(source, dict) else None
        if meeting_id in names or (isinstance(external, str) and external == meeting_id):
            matches.append(entry)
    if len(matches) != 1:
        raise ValueError("the meeting id does not identify exactly one registered meeting")
    return matches[0]


def _resolve_from_register(args: Any, workspace: Path,
                           meeting_id: str) -> tuple[str, str, str, str, str, str | None, str]:
    """Resolve omitted path/metadata options from the unique register entry."""
    entry = _registered_entry(workspace, meeting_id)
    stable_id = entry.get("meeting_id")
    if not isinstance(stable_id, str) or not stable_id:
        stable_id = entry.get("id")
    if not isinstance(stable_id, str) or not stable_id:
        names, _pairs = _writer()._entry_identities(entry)
        stable_id = meeting_id if meeting_id in names else None
    if not isinstance(stable_id, str) or not stable_id:
        raise ValueError("the registered meeting has no stable meeting_id")
    raw_arg = args.raw
    if raw_arg is None:
        relative = entry.get("transcript_raw_path")
        if not isinstance(relative, str) or not relative:
            raise ValueError("the registered meeting has no transcript_raw_path")
        raw_arg = str(workspace / relative)
    corr_arg = args.corrections
    if corr_arg is None:
        raw_resolved = Path(raw_arg).resolve()
        suffix = ".transcript.raw.md"
        stem = (raw_resolved.name[:-len(suffix)]
                if raw_resolved.name.endswith(suffix) else raw_resolved.name)
        corr_arg = str(raw_resolved.with_name(f"{stem}.corrections.json"))
    out_arg = args.out
    if out_arg is None:
        relative = entry.get("transcript_path")
        if not isinstance(relative, str) or not relative:
            raise ValueError("the registered meeting has no transcript_path")
        out_arg = str(workspace / relative)
    title = args.title if args.title is not None else (
        entry.get("title") if isinstance(entry.get("title"), str) else "")
    date_arg = args.date
    if date_arg is None:
        date_value = entry.get("date")
        if isinstance(date_value, bool):
            date_value = None
        if isinstance(date_value, int):
            date_arg = str(date_value)
        elif isinstance(entry.get("meeting_date"), str) and entry["meeting_date"]:
            date_arg = entry["meeting_date"]
        else:
            date_arg = ""
    date_string_arg = args.date_string
    if date_string_arg is None:
        value = entry.get("dateString")
        date_string_arg = value if isinstance(value, str) else None
    return raw_arg, corr_arg, out_arg, title, date_arg, date_string_arg, stable_id


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise ValueError(message)


def _run(argv: list[str] | None = None) -> int:
    ap = _Parser(description=__doc__.splitlines()[0])
    ap.add_argument("--raw", help="raw transcript (*.transcript.raw.md)")
    ap.add_argument("--corrections", help="corrections JSON (meeting-corrections/1)")
    ap.add_argument("--out", help="cleaned transcript output (*.transcript.md)")
    ap.add_argument("--meeting-id", default="")
    ap.add_argument("--title", default=None)
    ap.add_argument("--date", default=None)
    ap.add_argument("--date-string", default=None)
    ap.add_argument("--check", action="store_true",
                    help="verify-only: rebuild in memory and byte-compare with --out")
    ap.add_argument("--init-template", metavar="PATH",
                    help="write a template corrections file and exit")
    ap.add_argument("--force", action="store_true",
                     help="accepted for compatibility; never bypasses writer ownership")
    ap.add_argument("--workspace", help="consuming workspace root")
    ap.add_argument("--lease-id", help="owned workspace-lock lease ID (writes only)")
    ap.add_argument("--conversation-id", help="owned workspace-lock conversation ID (writes only)")
    ap.add_argument("--workspace-lock-root",
                    help="trusted workspace-lock skill installation (isolated installs)")
    ap.add_argument("--json", action="store_true", help="canonical JSON envelope (also the default)")
    args = ap.parse_args(argv)
    if args.date is not None:
        _normalize_date(args.date)  # reject a bad explicit day before any read or write

    if args.init_template:
        if not args.workspace:
            return _fail("--workspace is required for --init-template")
        workspace = Path(args.workspace).resolve()
        if args.raw or args.corrections or args.out or args.check:
            raise ValueError("--init-template cannot be combined with build/check arguments")
        target = _workspace_path(workspace, Path(args.init_template))
        if target.suffix != ".json":
            raise ValueError("template output must be a .json file")
        if not target.is_relative_to((workspace / "data").resolve()):
            raise ValueError("template output must be inside the workspace data/ zone")
        if target.exists() and not args.force:
            return _fail(f"refusing to overwrite existing file: {target}")
        writer = _writer()
        try:
            writer._require_quiet_journals(workspace)
        except writer._RecoveryRequired as exc:
            return _fail_recovery(str(exc))
        _require_lock(workspace, args.lease_id, args.conversation_id, args.workspace_lock_root)
        try:
            writer._require_quiet_journals(workspace)
        except writer._RecoveryRequired as exc:
            return _fail_recovery(str(exc))
        _atomic_write(target, json.dumps(_template(), ensure_ascii=False, indent=2) + "\n")
        _emit_text(_envelope({"ok": True, "action": ACTION, "mode": "init-template", "path": target.as_posix()}))
        return 0

    if not args.check and not args.workspace:
        return _fail("--workspace is required for a builder publication")
    if args.workspace:
        workspace = Path(args.workspace).resolve()
    else:
        if args.raw is None:
            return _fail("--raw is required for --check without a workspace zone path")
        workspace = _derive_workspace_from_raw(args.raw)

    meeting_id = args.meeting_id or ""
    if args.check and not meeting_id:
        if args.out is None:
            return _fail("--meeting-id is required: no --out file is available to resolve "
                         "it from frontmatter")
        try:
            preview = _read_out_frontmatter_text(workspace, args.out)
        except ValueError as exc:
            return _fail(str(exc))
        parsed = _frontmatter_meeting_id(preview)
        if not parsed:
            return _fail("--meeting-id is required: --out frontmatter has no meeting_id "
                         "JSON string")
        meeting_id = parsed

    title = args.title if args.title is not None else ""
    date_arg = args.date if args.date is not None else ""
    date_string = args.date_string
    if meeting_id and (args.raw is None or args.corrections is None or args.out is None):
        raw_arg, corr_arg, out_arg, title, date_arg, date_string, meeting_id = (
            _resolve_from_register(args, workspace, meeting_id))
    else:
        raw_arg, corr_arg, out_arg = args.raw, args.corrections, args.out
    if not raw_arg or not corr_arg or not out_arg:
        return _fail("--raw, --corrections and --out are required")
    if not args.check and not meeting_id:
        return _fail("--meeting-id is required: only a registered meeting transcript "
                     "may be published (register the meeting via ingest first)")
    _normalize_date(date_arg)  # reject a resolved/effective bad day before any read

    raw_path = _workspace_path(workspace, Path(raw_arg))
    corr_path = _workspace_path(workspace, Path(corr_arg))
    out_path = _workspace_path(workspace, Path(out_arg))
    for source in (raw_path, corr_path):
        if out_path == source or (out_path.exists() and source.exists() and out_path.samefile(source)):
            raise ValueError("output must not alias the raw transcript or corrections file")
    try:
        raw_text = raw_path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return _fail(f"raw transcript not found: {raw_path}")
    except OSError as exc:
        return _fail(f"cannot read raw transcript: {exc}")
    data, err = _load_corrections(corr_path)
    if err is not None:
        return _fail(err)
    _validate_refs(data, workspace)

    frontmatter = re.match(r"\A\ufeff?---\n.*?\n---(?:\n|\Z)", raw_text, re.S)
    body = raw_text[frontmatter.end():] if frontmatter else raw_text
    new_body, result = _apply(data, body)
    header = _header(meeting_id, title, date_arg, date_string,
                     raw_path.relative_to(workspace).as_posix(), result)
    cleaned = header + new_body
    stats = result["stats"]

    if args.check:
        try:
            current = out_path.read_bytes()
        except FileNotFoundError:
            return _fail(f"check target not found: {out_path}")
        except OSError as exc:
            return _fail(f"cannot read check target: {exc}")
        if current == cleaned.encode("utf-8"):
            _emit_text(_envelope({"ok": True, "action": ACTION, "mode": "check", "drift": False, **stats}))
            return 0
        _emit_text(_envelope({"ok": False, "action": ACTION, "mode": "check", "drift": True, **stats}))
        return 1

    if not args.lease_id and not args.conversation_id:
        return _fail("an owned workspace-lock lease is required for publication")
    result = _delegate(workspace, cleaned, out_path, meeting_id, args.lease_id,
                       args.conversation_id, args.workspace_lock_root)
    return _report(result, out_path, stats)


def _delegate(workspace: Path, cleaned: str, out_path: Path, meeting_id: str,
              lease_id: str | None, conversation_id: str | None,
              lock_root: str | None) -> dict[str, Any]:
    """Publish through the canonical writer; never write a second register."""
    writer = _writer()
    options = {"workspace_root": workspace, "meeting_id": meeting_id,
               "lease_id": lease_id, "conversation_id": conversation_id,
               "trusted_workspace_lock_root": lock_root}
    plan = writer.publish_registered_transcript(cleaned, dry_run=True, **options)
    if not plan.get("success"):
        return plan
    registered = (plan.get("data", {}).get("plan", {}).get("paths", {})
                  .get("transcript_path"))
    expected = out_path.relative_to(workspace).as_posix()
    if registered != expected:
        return {"action": ACTION, "success": False, "state": "Rejected",
                "message": ("--out is not the registered transcript_path of this meeting; "
                            "orphan publication is refused"),
                "data": {"registered": registered, "out": expected},
                "error": {"type": "Rejected",
                          "message": "output is not the registered transcript_path"}}
    return writer.publish_registered_transcript(cleaned, dry_run=False, **options)


def _report(result: dict[str, Any], out_path: Path, stats: dict[str, Any]) -> int:
    data = dict(result.get("data") or {})
    data.update({"out": out_path.as_posix(), **stats})
    if result.get("success"):
        envelope = {"action": ACTION, "success": True, "state": "Built",
                    "message": result.get("message", "Built"),
                    "data": data, "error": None}
        _emit_text(json.dumps(envelope, ensure_ascii=False, sort_keys=True))
        return 0
    state = result.get("state", "Rejected")
    envelope = {"action": ACTION, "success": False, "state": state,
                "message": result.get("message", "publication rejected")[:1000],
                "data": data, "error": result.get("error")}
    _emit_text(json.dumps(envelope, ensure_ascii=False, sort_keys=True))
    return 3 if state == "RecoveryRequired" else 2


def main(argv: list[str] | None = None) -> int:
    try:
        return _run(argv)
    except (OSError, UnicodeError, ValueError, RuntimeError, re.error, IndexError) as exc:
        return _fail(str(exc))
    except Exception:
        return _fail("builder failure")


if __name__ == "__main__":
    sys.exit(main())

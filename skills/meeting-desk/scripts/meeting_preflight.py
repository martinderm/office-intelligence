#!/usr/bin/env python3
"""Deterministic read-only meeting preflight/context package (OI #190).

Collects the LLM working context for one ``meeting-desk`` meeting without any
workspace mutation, lease or network access:

* registry comparison against ``memory/evidence/meetings/meetings.json`` using
  the canonical writer's identity helpers (loaded in place),
* compact working package rendered from an adapter detail JSON,
* bounded glossary/entity candidates from ``memory/references/{topics,projects}``,
* existing ``[EVID-YYYY-MM-DD-XX]`` entries and the next free EVID ID for the
  meeting day across the workspace monthly journals,
* normalized open tasks from an offline Todoist export.

CLI emits one canonical six-field JSON envelope on stdout and exits ``0`` on
success or ``2`` on validation/input errors. Stdlib only; read-only.
"""

from __future__ import annotations

import argparse
import datetime
import importlib.util
import json
import math
import re
import stat
import sys
from pathlib import Path
from typing import Any

ACTION = "meeting_preflight"
SCHEMA = "meeting-preflight/1"
MAX_DETAIL_BYTES = 4 * 1024 * 1024
MAX_TASKS_BYTES = 4 * 1024 * 1024
MAX_ENTITY_FILE_BYTES = 1024 * 1024
MAX_ENTITY_FILES = 2000
MAX_ENTITY_TERMS = 200
MAX_JOURNAL_FILE_BYTES = 4 * 1024 * 1024
MAX_JOURNAL_FILES = 5000

_ISO_DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}\Z")
_EVID_HEADER = re.compile(
    r"(?m)^### \[(EVID-([0-9]{4}-[0-9]{2}-[0-9]{2})-([0-9]{2}))\][^\n]*$")
_EVID_TITLE = re.compile(r'^### \[[^\]]+\] Besprechung "(.*)"\Z')
_QUELLE_MEETING_ID = re.compile(r"`meeting_id: ([^`]*)`")

_WRITER: Any = None


def _writer() -> Any:
    """Load the canonical writer module in place (shared identity helpers)."""
    global _WRITER
    if _WRITER is None:
        path = Path(__file__).with_name("ingest_meeting.py")
        spec = importlib.util.spec_from_file_location("_meeting_desk_writer_preflight", path)
        if spec is None or spec.loader is None:
            raise RuntimeError("canonical meeting writer is unavailable")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _WRITER = module
    return _WRITER


def _emit(envelope: dict[str, Any]) -> None:
    text = json.dumps(envelope, ensure_ascii=False, sort_keys=True) + "\n"
    buffer = getattr(sys.stdout, "buffer", None)
    if buffer is not None:
        buffer.write(text.encode("utf-8"))
        buffer.flush()
    else:
        sys.stdout.write(text)
        sys.stdout.flush()


def _success(data: dict[str, Any]) -> dict[str, Any]:
    return {"action": ACTION, "success": True, "state": "Ready",
            "message": "Read-only meeting preflight context package.",
            "data": data, "error": None}


def _failure(message: str, *, recovery: bool = False) -> dict[str, Any]:
    text = message[:1000] or "meeting preflight failed"
    state = "RecoveryRequired" if recovery else "Rejected"
    error_type = "RecoveryRequired" if recovery else "Rejected"
    return {"action": ACTION, "success": False, "state": state, "message": text,
            "data": {}, "error": {"type": error_type, "message": text}}


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise ValueError(message)


def _validate_day(value: object, label: str) -> str:
    if not isinstance(value, str) or not _ISO_DAY.match(value):
        raise ValueError(f"{label} must be an ISO calendar day YYYY-MM-DD")
    try:
        datetime.date.fromisoformat(value)
    except ValueError:
        raise ValueError(f"{label} must be an ISO calendar day YYYY-MM-DD") from None
    return value


def _read_bounded(path: Path, limit: int, label: str) -> bytes:
    try:
        info = path.lstat()
    except OSError:
        raise ValueError(f"{label} not found: {path.as_posix()}") from None
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
        raise ValueError(f"{label} is not a regular file: {path.as_posix()}")
    if info.st_size > limit:
        raise ValueError(f"{label} exceeds the supported size")
    try:
        with path.open("rb") as handle:
            return handle.read(limit + 1)
    except OSError:
        raise ValueError(f"{label} cannot be read: {path.as_posix()}") from None


def _parse_json_bytes(raw: bytes, label: str) -> object:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError(f"{label} is not valid UTF-8") from None
    writer = _writer()
    try:
        return writer.strict_json(text)
    except writer._Reject as exc:
        raise ValueError(f"{label} is not valid JSON: {exc}") from None


def _parse_detail_payload(value: object, label: str) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        writer = _writer()
        try:
            parsed = writer.strict_json(value)
        except writer._Reject as exc:
            raise ValueError(f"{label} is not valid JSON: {exc}") from None
        if isinstance(parsed, dict):
            return parsed
    raise ValueError(f"{label} must be a JSON object")


def _format_utterances(transcribe: object) -> tuple[list[str], list[str]]:
    if transcribe is None:
        return [], []
    payload = _parse_detail_payload(transcribe, "detail transcribeJson")
    utterances = payload.get("utterances", [])
    if not isinstance(utterances, list):
        raise ValueError("detail transcribeJson.utterances must be a list")
    lines: list[str] = []
    labels: list[str] = []
    for index, item in enumerate(utterances, 1):
        if not isinstance(item, dict):
            raise ValueError("detail utterances must be objects")
        start = item.get("start")
        if (isinstance(start, bool) or not isinstance(start, (int, float))
                or not math.isfinite(start) or start < 0):
            raise ValueError("detail utterance start must be a finite non-negative number")
        speaker = item.get("speaker")
        text = item.get("text")
        if not isinstance(speaker, str) or not speaker.strip():
            raise ValueError("detail utterance speaker must be a non-empty string")
        if not isinstance(text, str):
            raise ValueError("detail utterance text must be a string")
        total = int(start)
        stamp = f"{total // 60:02d}:{total % 60:02d}"
        if speaker not in labels:
            labels.append(speaker)
        lines.append(f"[{index} | {stamp} | {speaker}] {text}")
    return lines, labels


def _speaker_suggestion(summary: dict[str, Any], labels: list[str]) -> dict[str, str | None]:
    attendees_raw = summary.get("attendees")
    attendees: list[str] = []
    if isinstance(attendees_raw, str):
        attendees = [part.strip() for part in attendees_raw.split(",") if part.strip()]
    elif isinstance(attendees_raw, list):
        for item in attendees_raw:
            if isinstance(item, str) and item.strip():
                attendees.append(item.strip())
    suggestion: dict[str, str | None] = {}
    for index, label in enumerate(labels):
        suggestion[label] = attendees[index] if index < len(attendees) else None
    return suggestion


def _working_package(detail: dict[str, Any]) -> dict[str, Any]:
    summary_payload = _parse_detail_payload(detail.get("summaryJson", {}), "detail summaryJson")
    md2 = summary_payload.get("md2", "")
    if not isinstance(md2, str):
        raise ValueError("detail summaryJson.md2 must be a string")
    lines, labels = _format_utterances(detail.get("transcribeJson"))
    return {
        "utterances": lines,
        "summary_md2": md2,
        "speaker_labels": labels,
        "speaker_suggestion": _speaker_suggestion(summary_payload, labels),
    }


def _terms_from_signals(text: str) -> list[str]:
    terms: list[str] = []
    in_section = False
    base_indent = 0
    for line in text.splitlines():
        stripped = line.strip()
        if not in_section:
            if stripped in ("- Typische Begriffe / Abkürzungen:",
                            "* Typische Begriffe / Abkürzungen:"):
                in_section = True
                base_indent = len(line) - len(line.lstrip(" \t"))
            continue
        if not stripped:
            in_section = False
            continue
        indent = len(line) - len(line.lstrip(" \t"))
        if indent > base_indent and stripped[:2] in ("- ", "* "):
            term = stripped[2:].strip()
            if term:
                terms.append(term)
        else:
            in_section = False
    return terms


def _entity_candidates(root: Path) -> list[dict[str, Any]]:
    paths: list[Path] = []
    for relative in ("memory/references/topics", "memory/references/projects"):
        base = root / relative
        try:
            info = base.lstat()
        except OSError:
            continue
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
            continue
        for path in sorted(base.rglob("*.md"), key=lambda item: item.relative_to(root).as_posix()):
            if len(paths) >= MAX_ENTITY_FILES:
                break
            try:
                path_info = path.lstat()
            except OSError:
                continue
            if stat.S_ISREG(path_info.st_mode) and not stat.S_ISLNK(path_info.st_mode):
                paths.append(path)
    paths.sort(key=lambda item: item.relative_to(root).as_posix())
    candidates: dict[str, list[str]] = {}
    for path in paths:
        raw = _read_bounded(path, MAX_ENTITY_FILE_BYTES,
                            f"reference file {path.relative_to(root).as_posix()}")
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            raise ValueError(
                f"reference file {path.relative_to(root).as_posix()} is not valid UTF-8") from None
        relative = path.relative_to(root).as_posix()
        for term in _terms_from_signals(text):
            if term in candidates:
                if relative not in candidates[term]:
                    candidates[term].append(relative)
            elif len(candidates) < MAX_ENTITY_TERMS:
                candidates[term] = [relative]
    return [{"term": term, "sources": sources} for term, sources in candidates.items()]


def _evid_entry(evid_id: str, entry_date: str, header_line: str, block: str,
                journal: str) -> dict[str, Any]:
    title_match = _EVID_TITLE.match(header_line)
    meeting_id = None
    for line in block.splitlines():
        if line.startswith("* **Quelle:**"):
            quelle = _QUELLE_MEETING_ID.search(line)
            if quelle:
                meeting_id = quelle.group(1)
            break
    return {
        "evid_id": evid_id,
        "journal": journal,
        "date": entry_date,
        "title": title_match.group(1) if title_match else None,
        "meeting_id": meeting_id,
    }


def _evid_context(root: Path, day: str) -> dict[str, Any]:
    month = day[:7]
    evidence = root / "memory/evidence"
    files: list[Path] = []
    try:
        info = evidence.lstat()
    except OSError:
        info = None
    if info is not None and stat.S_ISDIR(info.st_mode) and not stat.S_ISLNK(info.st_mode):
        for path in sorted(evidence.rglob(f"{month}.md"),
                           key=lambda item: item.relative_to(root).as_posix()):
            if len(files) >= MAX_JOURNAL_FILES:
                break
            try:
                path_info = path.lstat()
            except OSError:
                continue
            if stat.S_ISREG(path_info.st_mode) and not stat.S_ISLNK(path_info.st_mode):
                files.append(path)
    day_entries: list[dict[str, Any]] = []
    month_entries: list[dict[str, Any]] = []
    for path in files:
        journal = path.relative_to(root).as_posix()
        raw = _read_bounded(path, MAX_JOURNAL_FILE_BYTES,
                            f"monthly journal {journal}")
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            raise ValueError(f"monthly journal {journal} is not valid UTF-8") from None
        matches = list(_EVID_HEADER.finditer(text))
        for index, match in enumerate(matches):
            evid_id = match.group(1)
            entry_date = match.group(2)
            if not evid_id.startswith(f"EVID-{month}-"):
                continue
            end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
            block = text[match.start():end]
            recorded = _evid_entry(evid_id, entry_date, match.group(0), block, journal)
            month_entries.append(recorded)
            if entry_date == day:
                day_entries.append(dict(recorded))
    day_entries.sort(key=lambda item: (item["evid_id"], item["journal"]))
    month_entries.sort(key=lambda item: (item["evid_id"], item["journal"]))
    used = {int(item["evid_id"].rsplit("-", 1)[1]) for item in day_entries}
    next_number = next((number for number in range(1, 100) if number not in used), None)
    next_id = f"EVID-{day}-{next_number:02d}" if next_number is not None else None
    return {
        "date": day,
        "month": month,
        "entries": day_entries,
        "month_entries": month_entries,
        "next_evid_id": next_id,
    }


def _open_tasks(path_value: str | None) -> list[dict[str, Any]]:
    if path_value is None:
        return []
    raw = _read_bounded(Path(path_value), MAX_TASKS_BYTES, "open tasks file")
    document = _parse_json_bytes(raw, "open tasks file")
    if not isinstance(document, dict) or not isinstance(document.get("tasks"), list):
        raise ValueError("open tasks file must be an object with a tasks list")
    normalized: list[dict[str, Any]] = []
    for item in document["tasks"]:
        if not isinstance(item, dict):
            raise ValueError("open tasks entries must be objects")
        task_id = item.get("id")
        content = item.get("content")
        if not isinstance(task_id, str) or not task_id:
            raise ValueError("open task id must be a non-empty string")
        if not isinstance(content, str) or not content:
            raise ValueError("open task content must be a non-empty string")

        def optional_text(key: str) -> str | None:
            value = item.get(key)
            if value is None:
                return None
            if not isinstance(value, str):
                raise ValueError(f"open task {key} must be a string or null")
            return value

        labels = item.get("labels", [])
        if labels is None:
            labels = []
        if not isinstance(labels, list) or any(not isinstance(label, str) for label in labels):
            raise ValueError("open task labels must be a list of strings")
        normalized.append({
            "id": task_id,
            "content": content,
            "due": optional_text("due"),
            "description": optional_text("description"),
            "project": optional_text("project"),
            "labels": list(labels),
        })
    return normalized


def _registry(root: Path, meeting_id: str) -> dict[str, Any]:
    writer = _writer()
    try:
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
    if len(matches) > 1:
        raise ValueError("the meeting id matches more than one register entry")
    if matches:
        return {"status": "registered", "entry": dict(matches[0])}
    return {"status": "new", "entry": None}


def _run(argv: list[str] | None = None) -> dict[str, Any]:
    parser = _Parser(description="Read-only meeting preflight context package.")
    parser.add_argument("--workspace")
    parser.add_argument("--meeting-id")
    parser.add_argument("--detail-json")
    parser.add_argument("--date")
    parser.add_argument("--open-tasks")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if not args.workspace:
        raise ValueError("--workspace is required")
    if not args.meeting_id:
        raise ValueError("--meeting-id is required")
    if not args.detail_json:
        raise ValueError("--detail-json is required")
    writer = _writer()
    try:
        root = writer._workspace_root(args.workspace)
    except writer._Reject as exc:
        raise ValueError(str(exc)) from None
    registry = _registry(root, args.meeting_id)
    entry = registry["entry"]
    if args.date is not None:
        day = _validate_day(args.date, "--date")
    elif isinstance(entry, dict) and entry.get("meeting_date"):
        day = _validate_day(entry.get("meeting_date"), "registered meeting_date")
    else:
        raise ValueError("--date is required when the meeting has no registered "
                         "meeting_date")
    raw_detail = _read_bounded(Path(args.detail_json), MAX_DETAIL_BYTES, "detail JSON")
    detail = _parse_json_bytes(raw_detail, "detail JSON")
    if not isinstance(detail, dict):
        raise ValueError("detail JSON must be an object")
    package = _working_package(detail)
    data = {
        "schema": SCHEMA,
        "registry": registry,
        "working_package": package,
        "entity_candidates": _entity_candidates(root),
        "evid_context": _evid_context(root, day),
        "open_tasks": _open_tasks(args.open_tasks),
    }
    return _success(data)


def main(argv: list[str] | None = None) -> int:
    try:
        envelope = _run(argv)
        code = 0
    except (ValueError, OSError, UnicodeError, RuntimeError) as exc:
        envelope = _failure(str(exc))
        code = 2
    except Exception:
        envelope = _failure("meeting preflight failed")
        code = 2
    _emit(envelope)
    return code


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Deterministic meeting finalize helper (OI #190).

Plan/apply chain for one registered meeting:

1. validate the corrections file (schema, refs, overlaps) without mutation,
2. derive and verify/publish the clean transcript through the canonical
   builder/writer seam (real ``corrections_count``/``unklar_count``),
3. optionally publish a reviewed summary through ``publish_registered_summary``,
4. optionally render and atomically append a ``[EVID-...]`` evidence block to the
   canonical monthly journal.

Plan mode is the default and requires no lease and performs no write. All
requested steps are validated and planned before the first mutation. Apply mode
requires an owned active workspace-lock lease and fails closed with exit ``2``
(rejected) or ``3`` (``recovery_required``). Stdlib only.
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
from pathlib import Path, PurePosixPath
from typing import Any

ACTION = "meeting_finalize"
SCHEMA = "meeting-finalize/1"
CORRECTIONS_SCHEMA = "meeting-corrections/1"
MAX_SUMMARY_BYTES = 4 * 1024 * 1024
MAX_EVID_INPUT_BYTES = 1024 * 1024

_ISO_DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}\Z")
_EVID_ID = re.compile(r"EVID-([0-9]{4}-[0-9]{2}-[0-9]{2})-([0-9]{2})\Z")
_EVID_HEADER = re.compile(
    r"(?m)^### \[(EVID-[0-9]{4}-[0-9]{2}-[0-9]{2}-[0-9]{2})\][^\n]*(?:\n|$)")
_QUELLE_MEETING_ID = re.compile(r"`meeting_id: ([^`]*)`")

_WRITER: Any = None
_BUILDER: Any = None


class _Reject(Exception):
    pass


class _Recovery(Exception):
    pass


def _writer() -> Any:
    global _WRITER
    if _WRITER is None:
        path = Path(__file__).with_name("ingest_meeting.py")
        spec = importlib.util.spec_from_file_location("_meeting_desk_writer_finalize", path)
        if spec is None or spec.loader is None:
            raise RuntimeError("canonical meeting writer is unavailable")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _WRITER = module
    return _WRITER


def _builder() -> Any:
    global _BUILDER
    if _BUILDER is None:
        path = Path(__file__).with_name("build_clean_transcript.py")
        spec = importlib.util.spec_from_file_location("_meeting_desk_builder_finalize", path)
        if spec is None or spec.loader is None:
            raise RuntimeError("canonical transcript builder is unavailable")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _BUILDER = module
    return _BUILDER


def _emit(envelope: dict[str, Any]) -> None:
    text = json.dumps(envelope, ensure_ascii=False, sort_keys=True) + "\n"
    buffer = getattr(sys.stdout, "buffer", None)
    if buffer is not None:
        buffer.write(text.encode("utf-8"))
        buffer.flush()
    else:
        sys.stdout.write(text)
        sys.stdout.flush()


def _success(data: dict[str, Any], mode: str) -> dict[str, Any]:
    return {"action": ACTION, "success": True,
            "state": "Applied" if mode == "apply" else "DryRun",
            "message": "Meeting finalize completed." if mode == "apply"
                       else "Meeting finalize plan produced; no workspace mutation.",
            "data": data, "error": None}


def _failure(message: str) -> dict[str, Any]:
    text = (message or "meeting finalize failed")[:1000]
    return {"action": ACTION, "success": False, "state": "Rejected",
            "message": text, "data": {},
            "error": {"type": "Rejected", "message": text}}


def _recovery(message: str) -> dict[str, Any]:
    text = (message or "recovery is required")[:1000]
    return {"action": ACTION, "success": False, "state": "RecoveryRequired",
            "message": text, "data": {},
            "error": {"type": "RecoveryRequired", "message": text}}


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise _Reject(message)


def _validate_day(value: object, label: str) -> str:
    if not isinstance(value, str) or not _ISO_DAY.match(value):
        raise _Reject(f"{label} must be an ISO calendar day YYYY-MM-DD")
    try:
        datetime.date.fromisoformat(value)
    except ValueError:
        raise _Reject(f"{label} must be an ISO calendar day YYYY-MM-DD") from None
    return value


def _read_bounded(path: Path, limit: int, label: str) -> bytes:
    try:
        info = path.lstat()
    except OSError:
        raise _Reject(f"{label} not found: {path.as_posix()}") from None
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
        raise _Reject(f"{label} is not a regular file: {path.as_posix()}")
    if info.st_size > limit:
        raise _Reject(f"{label} exceeds the supported size")
    try:
        with path.open("rb") as handle:
            return handle.read(limit + 1)
    except OSError:
        raise _Reject(f"{label} cannot be read: {path.as_posix()}") from None


def _registered_entry(workspace: Path, meeting_id: str) -> dict[str, Any]:
    writer = _writer()
    try:
        _register, entries, _raw = writer._read_register(workspace)
    except writer._Reject as exc:
        raise _Reject(str(exc)) from None
    matches: list[dict[str, Any]] = []
    for entry in entries:
        names, _pairs = writer._entry_identities(entry)
        source = entry.get("source")
        external = source.get("external_id") if isinstance(source, dict) else None
        if meeting_id in names or (isinstance(external, str) and external == meeting_id):
            matches.append(entry)
    if len(matches) != 1:
        raise _Reject("the meeting id does not identify exactly one registered meeting")
    return matches[0]


def _read_summary(path_value: str) -> str:
    path = Path(path_value)
    raw = _read_bounded(path, MAX_SUMMARY_BYTES, "summary file")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        raise _Reject("summary file is not valid UTF-8") from None


def _read_evid_input(path_value: str) -> dict[str, Any]:
    raw = _read_bounded(Path(path_value), MAX_EVID_INPUT_BYTES, "evid input")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise _Reject("evid input is not valid UTF-8") from None
    writer = _writer()
    try:
        document = writer.strict_json(text)
    except writer._Reject as exc:
        raise _Reject(f"evid input is not valid JSON: {exc}") from None
    if not isinstance(document, dict):
        raise _Reject("evid input must be a JSON object")
    decisions = document.get("decisions")
    if (not isinstance(decisions, list) or not decisions
            or any(not isinstance(item, str) or not item.strip() for item in decisions)):
        raise _Reject("evid input decisions must be a non-empty list of strings")
    participants = document.get("participants")
    if participants is not None:
        if (not isinstance(participants, list)
                or any(not isinstance(item, str) or not item.strip() for item in participants)):
            raise _Reject("evid input participants must be a list of strings")
    tags = document.get("tags")
    if tags is not None:
        if (not isinstance(tags, list)
                or any(not isinstance(item, str) or not item.strip() for item in tags)):
            raise _Reject("evid input tags must be a list of strings")
    stichwort = document.get("stichwort")
    if stichwort is not None and not isinstance(stichwort, str):
        raise _Reject("evid input stichwort must be a string")
    return {"decisions": decisions, "participants": participants,
            "tags": tags, "stichwort": stichwort}


def _safe_journal_relative(value: object, month: str) -> str:
    writer = _writer()
    try:
        parts = writer._safe_relative(value, "journal path")
    except writer._Reject as exc:
        raise _Reject(str(exc)) from None
    text = parts.as_posix()
    if not (text.startswith("memory/evidence/") and text.endswith(".md")):
        raise _Reject("journal path must be a workspace-relative path inside "
                      "memory/evidence/ ending in .md")
    if parts.name != f"{month}.md":
        raise _Reject(f"journal path basename must be {month}.md for the meeting month")
    return text


def _reject_protected_journal(workspace: Path, journal_rel: str) -> None:
    writer = _writer()
    try:
        _register, entries, _raw = writer._read_register(workspace)
    except writer._Reject as exc:
        raise _Reject(str(exc)) from None
    for entry in entries:
        for key in ("summary_path", "transcript_path", "transcript_raw_path"):
            if entry.get(key) == journal_rel:
                raise _Reject("journal path is a registered artifact path; refusing to "
                              "append EVID")
    try:
        ownership_raw = writer._read_json_file(
            workspace, writer._OWNERSHIP, writer.MAX_REGISTER_BYTES,
            "ownership record")[0]
        ownership = writer._ownership_document(ownership_raw)
    except writer._Reject as exc:
        raise _Reject(str(exc)) from None
    if any(item.get("path") == journal_rel for item in ownership["files"]):
        raise _Reject("journal path is present in the writer ownership record; "
                      "refusing to append EVID")


def _month_blocks(workspace: Path, month: str) -> list[tuple[str, str, str]]:
    writer = _writer()
    evidence = workspace / "memory/evidence"
    found: list[tuple[str, str, str]] = []
    try:
        info = evidence.lstat()
    except OSError:
        info = None
    if info is None or stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        return found
    files: list[Path] = []
    for path in sorted(evidence.rglob(f"{month}.md"),
                       key=lambda item: item.relative_to(workspace).as_posix()):
        if len(files) >= 5000:
            break
        try:
            path_info = path.lstat()
        except OSError:
            continue
        if stat.S_ISREG(path_info.st_mode) and not stat.S_ISLNK(path_info.st_mode):
            files.append(path)
    for path in files:
        relative = path.relative_to(workspace).as_posix()
        try:
            raw = writer._read_bytes(path, writer.MAX_REGISTER_BYTES, "monthly journal")
        except writer._Reject as exc:
            raise _Reject(str(exc)) from None
        if raw is None:
            continue
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            raise _Reject(f"monthly journal {relative} is not valid UTF-8") from None
        for evid_id, chunks in _evid_blocks(text).items():
            if evid_id.startswith(f"EVID-{month}-"):
                for chunk in chunks:
                    found.append((relative, evid_id, chunk))
    found.sort(key=lambda item: (item[1], item[0]))
    return found


def _block_meeting_id(block: str) -> str | None:
    for line in block.splitlines():
        if line.startswith("* **Quelle:**"):
            match = _QUELLE_MEETING_ID.search(line)
            return match.group(1) if match else None
    return None


def _evid_blocks(text: str) -> dict[str, list[str]]:
    matches = list(_EVID_HEADER.finditer(text))
    blocks: dict[str, list[str]] = {}
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        chunk = text[match.start():end].rstrip("\r\n")
        blocks.setdefault(match.group(1), []).append(chunk)
    return blocks


def _render_evid(entry: dict[str, Any], summary_rel: str, meeting_date: str,
                 evid_id: str, evid: dict[str, Any], corrections_count: int,
                 unklar_count: int) -> tuple[str, list[str], str]:
    stable_id = entry.get("meeting_id")
    if not isinstance(stable_id, str) or not stable_id:
        raise _Reject("the registered meeting has no stable meeting_id for EVID")
    title = entry.get("title")
    if not isinstance(title, str):
        raise _Reject("the registered meeting title is missing")
    datum_value = entry.get("dateString")
    datum = datum_value if isinstance(datum_value, str) and datum_value else meeting_date
    participants = evid.get("participants")
    if participants:
        participants_text = ", ".join(participants)
    else:
        registered = entry.get("participants")
        if isinstance(registered, list) and registered and all(
                isinstance(item, str) and item for item in registered):
            participants_text = ", ".join(registered)
        else:
            participants_text = "unbekannt"
    tags = ["meeting"]
    topic = entry.get("topic_slug")
    project = entry.get("project_slug")
    owner_tag = (topic if isinstance(topic, str) and topic
                 else project if isinstance(project, str) and project else None)
    if owner_tag:
        tags.append(owner_tag)
    for extra in (evid.get("tags") or []):
        if extra not in tags:
            tags.append(extra)
    stichwort = evid.get("stichwort")
    if isinstance(stichwort, str) and stichwort.strip() and stichwort not in tags:
        tags.append(stichwort)
    lines = [
        f'### [{evid_id}] Besprechung "{title}"',
        f"* **Datum:** {datum}",
        f"* **Teilnehmer:** {participants_text}",
        f"* **Quelle:** Meeting (`meeting_id: {stable_id}`, `summary: {summary_rel}`)",
        "* **Wesentliche Beschlüsse:**",
        *[f"  - {decision}" for decision in evid["decisions"]],
        f"* **Transkript:** `corrections_count: {corrections_count}`, "
        f"`unklar_count: {unklar_count}`",
        f"* **Tags:** `[{', '.join(tags)}]`",
    ]
    return "\n".join(lines), tags, stable_id


def _require_apply_lease(writer: Any, workspace: Path, args: Any) -> Any:
    if not args.lease_id and not args.conversation_id:
        raise _Reject("an owned active workspace-lock lease is required for --apply")
    try:
        guard_module = writer._load_guard(writer._trusted_lock_root(args.workspace_lock_root))
    except writer._Reject as exc:
        raise _Reject(str(exc)) from None
    guard = writer._Guard(guard_module, workspace, args.lease_id, args.conversation_id)
    try:
        writer._require_lease(guard)
    except writer._Reject as exc:
        raise _Reject(str(exc) or "an owned active workspace-lock lease is required") from None
    return guard


def _require_lease_again(writer: Any, guard: Any) -> None:
    try:
        writer._require_lease(guard)
    except writer._Reject as exc:
        raise _Reject(str(exc) or "an owned active workspace-lock lease is required") from None


def _write_journal_atomic(writer: Any, workspace: Path, journal_rel: str,
                          data: bytes, guard: Any) -> None:
    try:
        target = writer._safe_target(workspace, journal_rel, "journal path")
        writer._mkdir_chain(workspace, PurePosixPath(journal_rel).parent)
        target = writer._safe_target(workspace, journal_rel, "journal path")
    except writer._Reject as exc:
        raise _Reject(str(exc)) from None
    _require_lease_again(writer, guard)
    fd, temporary = tempfile.mkstemp(dir=str(target.parent), prefix=target.name + ".",
                                     suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
        _require_lease_again(writer, guard)
        os.replace(temporary, target)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def _execute(args: Any) -> tuple[dict[str, Any], int]:
    if args.dry_run and args.apply:
        raise _Reject("--dry-run and --apply are mutually exclusive")
    if args.reviewed and not args.summary:
        raise _Reject("--reviewed requires --summary")
    if not args.evid_input:
        if args.evid_id is not None:
            raise _Reject("--evid-id requires --evid-input")
        if args.journal is not None:
            raise _Reject("--journal requires --evid-input")
    mode = "apply" if args.apply else "dry-run"
    if not args.workspace:
        raise _Reject("--workspace is required")
    if not args.meeting_id:
        raise _Reject("--meeting-id is required")
    writer = _writer()
    builder = _builder()
    try:
        workspace = writer._workspace_root(args.workspace)
    except writer._Reject as exc:
        raise _Reject(str(exc)) from None

    guard = None
    if mode == "apply":
        guard = _require_apply_lease(writer, workspace, args)
        try:
            writer._require_quiet_journals(workspace)
        except writer._RecoveryRequired as exc:
            raise _Recovery(str(exc) or "recovery is required") from None
        except writer._Reject as exc:
            raise _Reject(str(exc)) from None

    entry = _registered_entry(workspace, args.meeting_id)
    stable_id = entry.get("meeting_id")
    if not isinstance(stable_id, str) or not stable_id:
        stable_id = args.meeting_id

    raw_rel = entry.get("transcript_raw_path")
    out_rel = entry.get("transcript_path")
    if not isinstance(raw_rel, str) or not raw_rel:
        raise _Reject("the registered meeting has no transcript_raw_path")
    if not isinstance(out_rel, str) or not out_rel:
        raise _Reject("the registered meeting has no transcript_path")
    try:
        raw_path = builder._workspace_path(workspace, workspace / raw_rel)
        out_path = builder._workspace_path(workspace, workspace / out_rel)
    except ValueError as exc:
        raise _Reject(str(exc)) from None
    if args.corrections:
        corrections_input = Path(args.corrections)
        if not corrections_input.is_absolute():
            corrections_input = workspace / corrections_input
        try:
            corr_path = builder._workspace_path(workspace, corrections_input)
        except ValueError as exc:
            raise _Reject(str(exc)) from None
    else:
        raw_pure = PurePosixPath(raw_rel)
        suffix = ".transcript.raw.md"
        stem = (raw_pure.name[:-len(suffix)]
                if raw_pure.name.endswith(suffix) else raw_pure.name)
        default_rel = (raw_pure.parent / f"{stem}.corrections.json").as_posix()
        try:
            corr_path = builder._workspace_path(workspace, workspace / default_rel)
        except ValueError as exc:
            raise _Reject(str(exc)) from None
    if not corr_path.is_file():
        raise _Reject(f"corrections file not found: {corr_path.as_posix()}")
    if out_path == raw_path or out_path == corr_path:
        raise _Reject("output must not alias the raw transcript or corrections file")

    corrections_data, corr_error = builder._load_corrections(corr_path)
    if corr_error is not None:
        raise _Reject(corr_error)
    try:
        builder._validate_refs(corrections_data, workspace)
    except ValueError as exc:
        raise _Reject(str(exc)) from None
    try:
        raw_text = raw_path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise _Reject(f"raw transcript not found: {raw_path.as_posix()}") from None
    except OSError as exc:
        raise _Reject(f"cannot read raw transcript: {exc}") from None
    except UnicodeError:
        raise _Reject("raw transcript is not valid UTF-8") from None
    try:
        frontmatter = re.match(r"\A\ufeff?---\n.*?\n---(?:\n|\Z)", raw_text, re.S)
        body = raw_text[frontmatter.end():] if frontmatter else raw_text
        new_body, build_result = builder._apply(corrections_data, body)
    except ValueError as exc:
        raise _Reject(str(exc)) from None
    stats = build_result["stats"]
    corrections_count = int(stats["corrections_count"])
    unklar_count = int(stats["unklar_count"])
    title = entry.get("title") if isinstance(entry.get("title"), str) else ""
    meeting_date_value = entry.get("date")
    if isinstance(meeting_date_value, int) and not isinstance(meeting_date_value, bool):
        date_arg = str(meeting_date_value)
    elif isinstance(entry.get("meeting_date"), str) and entry["meeting_date"]:
        date_arg = entry["meeting_date"]
    else:
        date_arg = ""
    date_string_arg = entry.get("dateString") if isinstance(entry.get("dateString"), str) else None
    try:
        header = builder._header(stable_id, title, date_arg, date_string_arg,
                                 raw_path.relative_to(workspace).as_posix(), build_result)
    except ValueError as exc:
        raise _Reject(str(exc)) from None
    cleaned = header + new_body
    cleaned_bytes = cleaned.encode("utf-8")

    try:
        corr_display = corr_path.relative_to(workspace).as_posix()
    except ValueError:
        corr_display = corr_path.name
    corrections_result = {
        "schema": corrections_data.get("schema", CORRECTIONS_SCHEMA),
        "path": corr_display,
        "pairs": len(corrections_data.get("pairs", [])),
        "regex_pairs": len(corrections_data.get("regex_pairs", [])),
        "rules": len(corrections_data.get("rules", [])),
        "unklar": len(corrections_data.get("unklar", [])),
    }

    # Plan transcript publication through the canonical writer (dry run).
    transcript_plan_envelope = writer.publish_registered_transcript(
        cleaned, workspace_root=workspace, lease_id=args.lease_id,
        meeting_id=stable_id, conversation_id=args.conversation_id,
        trusted_workspace_lock_root=args.workspace_lock_root, dry_run=True)
    if not transcript_plan_envelope.get("success"):
        message = str(transcript_plan_envelope.get("message") or "transcript plan rejected")
        if transcript_plan_envelope.get("state") == "RecoveryRequired":
            raise _Recovery(message)
        raise _Reject(message)
    try:
        current_out = out_path.read_bytes()
    except OSError:
        current_out = None
    drift_plan = current_out != cleaned_bytes

    # Plan optional summary publication.
    summary_content: str | None = None
    summary_plan: Any = "skipped"
    if args.summary:
        summary_content = _read_summary(args.summary)
        planned_summary = writer.publish_registered_summary(
            summary_content, workspace_root=workspace, lease_id=args.lease_id,
            meeting_id=stable_id, conversation_id=args.conversation_id,
            trusted_workspace_lock_root=args.workspace_lock_root,
            dry_run=True, reviewed=args.reviewed)
        if not planned_summary.get("success"):
            message = str(planned_summary.get("message") or "summary plan rejected")
            if planned_summary.get("state") == "RecoveryRequired":
                raise _Recovery(message)
            raise _Reject(message)
        summary_plan = {
            "reviewed": bool(args.reviewed),
            "changed": bool(planned_summary.get("data", {}).get("changed")),
            "plan": planned_summary.get("data", {}).get("plan"),
        }

    # Plan optional EVID block/insertion before any mutation.
    evid_input: dict[str, Any] | None = None
    evid_plan: Any = "skipped"
    evid_journal_rel: str | None = None
    evid_block: str | None = None
    evid_changed = False
    evid_id_value: str | None = None
    evid_planned_bytes: bytes | None = None
    if args.evid_input:
        evid_input = _read_evid_input(args.evid_input)
        summary_rel = entry.get("summary_path")
        if not isinstance(summary_rel, str) or not summary_rel:
            raise _Reject("the registered meeting has no summary_path for EVID")
        if not summary_rel.startswith("memory/evidence/"):
            raise _Reject("the registered summary_path is outside the evidence zone")
        try:
            summary_target = writer._safe_target(workspace, summary_rel, "registered summary_path")
            summary_bytes = writer._read_bytes(summary_target, writer.MAX_REGISTER_BYTES,
                                               "registered summary_path")
        except writer._Reject as exc:
            raise _Reject(str(exc)) from None
        if summary_bytes is None:
            raise _Reject("the registered summary_path file is missing; cannot render EVID")
        meeting_date = _validate_day(entry.get("meeting_date"), "registered meeting_date")
        month = meeting_date[:7]
        topic_slug = entry.get("topic_slug")
        project_slug = entry.get("project_slug")
        if isinstance(topic_slug, str) and topic_slug:
            journal_rel = _safe_journal_relative(
                f"memory/evidence/topics/{topic_slug}/{month}.md", month)
        elif isinstance(project_slug, str) and project_slug:
            journal_rel = _safe_journal_relative(
                f"memory/evidence/projects/{project_slug}/{month}.md", month)
        else:
            if not args.journal:
                raise _Reject("an unmapped meeting requires an explicit --journal path "
                              "inside memory/evidence/")
            journal_rel = _safe_journal_relative(args.journal, month)
        _reject_protected_journal(workspace, journal_rel)
        target_journal_rel = journal_rel
        try:
            journal_target = writer._safe_target(workspace, journal_rel, "journal path")
            existing_bytes = writer._read_bytes(journal_target, writer.MAX_REGISTER_BYTES,
                                                "journal file")
        except writer._Reject as exc:
            raise _Reject(str(exc)) from None
        if existing_bytes is None:
            existing_text = ""
        else:
            try:
                existing_text = existing_bytes.decode("utf-8")
            except UnicodeDecodeError:
                raise _Reject("the target journal is not valid UTF-8") from None
        evid_planned_bytes = existing_bytes
        month_blocks = _month_blocks(workspace, month)
        existing_match: tuple[str, str] | None = None
        if args.evid_id is not None:
            if not isinstance(args.evid_id, str) or not _EVID_ID.match(args.evid_id):
                raise _Reject("--evid-id must match EVID-YYYY-MM-DD-NN")
            id_day = _EVID_ID.match(args.evid_id).group(1)
            _validate_day(id_day, "--evid-id date")
            if id_day != meeting_date:
                raise _Reject("--evid-id date must match the meeting_date")
            evid_id_value = args.evid_id
            id_matches = [(rel, blk) for rel, eid, blk in month_blocks
                          if eid == evid_id_value]
            if len(id_matches) > 1:
                raise _Reject(f"EVID ID {evid_id_value} exists more than once; "
                              "refusing duplicate")
            if id_matches:
                existing_match = id_matches[0]
        else:
            meeting_blocks = [(rel, eid, blk) for rel, eid, blk in month_blocks
                              if _block_meeting_id(blk) == stable_id]
            if len(meeting_blocks) > 1:
                raise _Reject("the meeting already has more than one EVID block; "
                              "refusing ambiguous update")
            if meeting_blocks:
                existing_rel, existing_id, existing_block = meeting_blocks[0]
                id_match = _EVID_ID.match(existing_id)
                if not id_match or id_match.group(1) != meeting_date:
                    raise _Reject("existing EVID block for the meeting has a mismatching date")
                evid_id_value = existing_id
                existing_match = (existing_rel, existing_block)
            else:
                used_ids = {eid for _rel, eid, _blk in month_blocks
                            if eid.startswith(f"EVID-{meeting_date}-")}
                used_sequences = {int(item.rsplit("-", 1)[1]) for item in used_ids}
                number = next((n for n in range(1, 100) if n not in used_sequences), None)
                if number is None:
                    raise _Reject("no free EVID sequence remains for the meeting_date")
                evid_id_value = f"EVID-{meeting_date}-{number:02d}"
        block, _tags, _stable = _render_evid(
            entry, summary_rel, meeting_date, evid_id_value, evid_input,
            corrections_count, unklar_count)
        evid_block = block
        if existing_match is not None:
            existing_rel, existing_block = existing_match
            if _block_meeting_id(existing_block) != stable_id or existing_block != block:
                raise _Reject(f"existing EVID block for {evid_id_value} differs; "
                              "refusing to overwrite")
            evid_journal_rel = existing_rel
            evid_changed = False
        else:
            evid_journal_rel = target_journal_rel
            evid_changed = True
        evid_plan = {"evid_id": evid_id_value, "journal": evid_journal_rel,
                     "changed": evid_changed}

    transcript_plan = {
        "corrections_count": corrections_count,
        "unklar_count": unklar_count,
        "drift": drift_plan,
        "would_change": bool(
            transcript_plan_envelope.get("data", {}).get("changed", drift_plan)),
    }

    if mode == "dry-run":
        data = {
            "schema": SCHEMA,
            "mode": "dry-run",
            "corrections": corrections_result,
            "transcript": transcript_plan,
            "summary": summary_plan,
            "evid": evid_plan,
        }
        return data, 0

    # Apply mode: all requested steps were validated/planned above.
    if guard is None:
        raise _Reject("an owned active workspace-lock lease is required for --apply")
    _require_lease_again(writer, guard)

    transcript_result = {
        "corrections_count": corrections_count,
        "unklar_count": unklar_count,
        "drift": False,
        "changed": bool(transcript_plan["would_change"]),
    }
    applied_transcript = builder._delegate(
        workspace, cleaned, out_path, stable_id, args.lease_id,
        args.conversation_id, args.workspace_lock_root)
    if not applied_transcript.get("success"):
        message = str(applied_transcript.get("message") or "transcript publication failed")
        if applied_transcript.get("state") == "RecoveryRequired":
            raise _Recovery(message)
        raise _Reject(message)
    try:
        after_out = out_path.read_bytes()
    except OSError:
        after_out = None
    if after_out != cleaned_bytes:
        raise _Recovery("the published transcript does not match the verified bytes")

    summary_result: Any = "skipped"
    if args.summary and summary_content is not None:
        applied_summary = writer.publish_registered_summary(
            summary_content, workspace_root=workspace, lease_id=args.lease_id,
            meeting_id=stable_id, conversation_id=args.conversation_id,
            trusted_workspace_lock_root=args.workspace_lock_root,
            dry_run=False, reviewed=args.reviewed)
        if not applied_summary.get("success"):
            message = str(applied_summary.get("message") or "summary publication failed")
            if applied_summary.get("state") == "RecoveryRequired":
                raise _Recovery(message)
            raise _Reject(message)
        summary_result = {
            "state": applied_summary.get("state"),
            "changed": bool(applied_summary.get("data", {}).get("changed")),
            "reviewed": bool(args.reviewed),
        }

    evid_result: Any = "skipped"
    if args.evid_input and evid_input is not None:
        if evid_journal_rel is None or evid_id_value is None or evid_block is None:
            raise _Reject("EVID plan is incomplete")
        if not evid_changed:
            evid_result = {"evid_id": evid_id_value, "journal": evid_journal_rel,
                           "changed": False}
        else:
            _require_lease_again(writer, guard)
            try:
                journal_target = writer._safe_target(workspace, evid_journal_rel,
                                                     "journal path")
                current_journal = writer._read_bytes(journal_target,
                                                     writer.MAX_REGISTER_BYTES, "journal file")
            except writer._Reject as exc:
                raise _Reject(str(exc)) from None
            if current_journal != evid_planned_bytes:
                raise _Reject("the target journal changed during finalize; refusing to write")
            existing_text = (current_journal.decode("utf-8")
                             if current_journal is not None else "")
            if existing_text == "":
                new_text = evid_block + "\n"
            else:
                prefix = existing_text if existing_text.endswith("\n") else existing_text + "\n"
                new_text = prefix + "\n" + evid_block + "\n"
            _write_journal_atomic(writer, workspace, evid_journal_rel,
                                  new_text.encode("utf-8"), guard)
            evid_result = {"evid_id": evid_id_value, "journal": evid_journal_rel,
                           "changed": True}

    data = {
        "schema": SCHEMA,
        "mode": "apply",
        "corrections": corrections_result,
        "transcript": transcript_result,
        "summary": summary_result,
        "evid": evid_result,
    }
    return data, 0


def main(argv: list[str] | None = None) -> int:
    parser = _Parser(description="Deterministic meeting finalize helper.")
    parser.add_argument("--workspace")
    parser.add_argument("--meeting-id")
    parser.add_argument("--corrections")
    parser.add_argument("--summary")
    parser.add_argument("--reviewed", action="store_true")
    parser.add_argument("--evid-input")
    parser.add_argument("--evid-id")
    parser.add_argument("--journal")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--lease-id")
    parser.add_argument("--conversation-id")
    parser.add_argument("--workspace-lock-root")
    parser.add_argument("--json", action="store_true")
    try:
        args = parser.parse_args(argv)
        data, _code = _execute(args)
        mode = data.get("mode", "dry-run")
        envelope = _success(data, mode)
        exit_code = 0
    except _Recovery as exc:
        envelope = _recovery(str(exc))
        exit_code = 3
    except _Reject as exc:
        envelope = _failure(str(exc))
        exit_code = 2
    except (ValueError, OSError, UnicodeError, RuntimeError) as exc:
        envelope = _failure(str(exc))
        exit_code = 2
    except Exception as exc:
        envelope = _failure(str(exc) or "meeting finalize failed")
        exit_code = 2
    _emit(envelope)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())

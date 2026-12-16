"""Shared helpers for offline meeting-desk tests (synthetic workspaces only)."""
from __future__ import annotations

import copy
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys


BUNDLE = Path(__file__).resolve().parents[3]
WRITER_SCRIPT = BUNDLE / "skills" / "meeting-desk" / "scripts" / "ingest_meeting.py"
BUILDER_SCRIPT = WRITER_SCRIPT.with_name("build_clean_transcript.py")
PREFLIGHT_SCRIPT = WRITER_SCRIPT.with_name("meeting_preflight.py")
FINALIZE_SCRIPT = WRITER_SCRIPT.with_name("finalize_meeting.py")
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "meeting-record-v1.json"
ENV_LOCK_ROOT = "MEETING_DESK_WORKSPACE_LOCK_ROOT"


def load_writer():
    spec = importlib.util.spec_from_file_location("meeting_desk_writer_under_test", WRITER_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def find_lock_root() -> Path | None:
    """Locate the trusted shared workspace-lock installation without a copy.

    Order: explicit operator environment, then a sibling skill of the bundle or
    of any ancestor checkout (regular multi-skill checkout). An isolated
    worktree without either is reported as missing, never bypassed.
    """
    candidates: list[Path] = []
    env = os.environ.get(ENV_LOCK_ROOT, "").strip()
    if env:
        candidates.append(Path(env))
    for parent in (BUNDLE, *BUNDLE.parents):
        candidates.append(parent / "workspace-lock")
        candidates.append(parent / "skills" / "workspace-lock")
    seen: set[str] = set()
    for candidate in candidates:
        key = os.path.abspath(candidate)
        if key in seen:
            continue
        seen.add(key)
        guard = candidate / "scripts" / "workspace_lock_guard.py"
        cli = candidate / "scripts" / "invoke_workspace_lock.py"
        if guard.is_file() and cli.is_file():
            return candidate
    return None


def lock_cli(lock_root: Path, action: str, workspace: Path, *options: str) -> dict:
    command = [sys.executable, str(lock_root / "scripts" / "invoke_workspace_lock.py"),
               action, str(workspace), *options, "--json"]
    completed = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    try:
        result = json.loads(completed.stdout)
    except json.JSONDecodeError as exc:  # pragma: no cover - diagnostic
        raise AssertionError(f"workspace-lock returned malformed JSON: {completed.stderr}") from exc
    if completed.returncode != 0 or not result.get("success"):
        raise AssertionError(f"workspace-lock {action} failed: {result}")
    return result


def acquire(lock_root: Path, workspace: Path, lease_id: str, harness: str = "unittest") -> None:
    lock_cli(lock_root, "acquire", workspace, "--harness", harness,
             "--lease-id", lease_id, "--duration-minutes", "10")


def release(lock_root: Path, workspace: Path, lease_id: str) -> None:
    lock_cli(lock_root, "release", workspace, "--lease-id", lease_id)


def run_cli(lock_root: Path, args: list[str], *, stdin: bytes | None = None,
            cwd: Path | None = None, env: dict[str, str] | None = None) -> tuple[int, dict, str]:
    command = [sys.executable, str(WRITER_SCRIPT), *args, "--workspace-lock-root",
               str(lock_root), "--json"]
    environment = None
    if env:
        environment = os.environ.copy()
        environment.update(env)
    completed = subprocess.run(command, input=stdin, capture_output=True, cwd=cwd,
                               env=environment, check=False)
    stdout = completed.stdout.decode("utf-8")
    lines = [line for line in stdout.splitlines() if line.strip()]
    if len(lines) != 1:
        raise AssertionError(f"expected exactly one stdout line, got {len(lines)}: {stdout!r}")
    return completed.returncode, json.loads(lines[0]), completed.stderr.decode("utf-8")


def run_script(script: Path, args: list[str], *, stdin: bytes | None = None,
               cwd: Path | None = None, env: dict[str, str] | None = None) -> tuple[int, dict, str]:
    """Run one meeting-desk script and parse its single canonical JSON envelope."""
    command = [sys.executable, str(script), *args]
    environment = None
    if env:
        environment = os.environ.copy()
        environment.update(env)
    completed = subprocess.run(command, input=stdin, capture_output=True, cwd=cwd,
                               env=environment, check=False)
    stderr = completed.stderr.decode("utf-8", errors="replace")
    stdout = completed.stdout.decode("utf-8", errors="replace")
    lines = [line for line in stdout.splitlines() if line.strip()]
    if len(lines) != 1:
        raise AssertionError(
            f"expected exactly one stdout line from {script.name}, got "
            f"{len(lines)} (exit {completed.returncode}): stdout={stdout!r} stderr={stderr!r}")
    try:
        envelope = json.loads(lines[0])
    except json.JSONDecodeError as exc:
        raise AssertionError(f"malformed envelope JSON from {script.name}: {stdout!r}") from exc
    return completed.returncode, envelope, stderr


def snapshot_files(root: Path) -> dict[str, bytes]:
    """Capture every regular workspace file byte-exactly, ignoring lock state."""
    snapshot: dict[str, bytes] = {}
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(root).as_posix()
        if relative.startswith(".agents/session.lock"):
            continue
        snapshot[relative] = path.read_bytes()
    return snapshot


def copy_workspace_tree(template: Path, target: Path) -> None:
    """Copy a prepared synthetic template workspace without any lock state."""
    shutil.copytree(template, target, dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns(".agents"))


def write_json(path: Path, value: object) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8", newline="\n")
    return path


def corrections_path_for_raw(raw_relative: str) -> str:
    """Standard corrections path next to a raw transcript: <stem>.corrections.json."""
    from pathlib import PurePosixPath
    raw = PurePosixPath(raw_relative)
    suffix = ".transcript.raw.md"
    stem = raw.name[:-len(suffix)] if raw.name.endswith(suffix) else raw.name
    return (raw.parent / f"{stem}.corrections.json").as_posix()


def _epoch_ms(utc: str | None) -> int | None:
    if not utc:
        return None
    parsed = datetime.fromisoformat(utc.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return int(round(parsed.timestamp() * 1000))


def _title_slug(title: str) -> str:
    text = re.sub(r"[^a-z0-9]+", "-", title.casefold()).strip("-")
    return text[:60].strip("-") or "meeting"


def seed_writer_workspace(root: Path, record: dict, *, topic_slug: str | None = None,
                          project_slug: str | None = None) -> dict:
    """Create a minimal canonical writer-owned workspace without running the writer.

    Used only as fast, hermetic test setup: register entry, rendered summary/
    transcript/raw artifacts and ownership records match the writer contract
    byte-for-byte so the sanctioned writer/builder publication seams accept them.
    """
    meeting_id = record["meeting_id"]
    title = record["title"]
    meeting_date = record["start"]["calendar_date"]
    date_string = record["start"]["utc"]
    date_ms = _epoch_ms(date_string)
    if topic_slug:
        directory = f"memory/evidence/topics/{topic_slug}/meetings"
        classified, classification_basis = True, ["operator-choice"]
    elif project_slug:
        directory = f"memory/evidence/projects/{project_slug}/meetings"
        classified, classification_basis = True, ["operator-choice"]
    else:
        directory = "memory/evidence/meetings/unrouted"
        classified, classification_basis = False, []
    stem = (f"{meeting_date or 'undated'}-{_title_slug(title)}-"
            f"{hashlib.sha256(meeting_id.encode('utf-8')).hexdigest()[:8]}")
    summary_rel = f"{directory}/{stem}.summary.md"
    transcript_rel = f"{directory}/{stem}.transcript.md"
    raw_rel = f"{directory}/{stem}.transcript.raw.md"
    raw_bytes = record["artifacts"]["transcript_raw_md"].encode("utf-8")
    encoded_title = json.dumps(title, ensure_ascii=False)
    encoded_id = json.dumps(meeting_id, ensure_ascii=False)
    encoded_day = (json.dumps(meeting_date, ensure_ascii=False)
                   if meeting_date else "null")
    encoded_topic = json.dumps(topic_slug, ensure_ascii=False) if topic_slug else "null"
    encoded_project = json.dumps(project_slug, ensure_ascii=False) if project_slug else "null"
    participants = record.get("participants") or []
    participant_lines = [f'  - {json.dumps(item, ensure_ascii=False)}'
                         for item in participants] or ["  []"]
    summary_front = "\n".join([
        "---", "document_type: meeting-summary", "evidence_level: observed",
        "status: provisional", f"meeting_id: {encoded_id}",
        f"title: {encoded_title}", f"date: {encoded_day}",
        f"topic: {encoded_topic}", f"project: {encoded_project}",
        "event: null", "participants:", *participant_lines,
        f"summary_path: {json.dumps(summary_rel, ensure_ascii=False)}",
        "---", "",
    ])
    summary_bytes = (summary_front + "\n" + record["artifacts"]["summary_md"]).encode(
        "utf-8")
    transcript_front = "\n".join([
        "---", "document_type: meeting-transcript", "evidence_level: observed",
        "status: provisional", f"meeting_id: {encoded_id}",
        f"title: {encoded_title}", f"date: {encoded_day}",
        f"topic: {encoded_topic}", f"project: {encoded_project}",
        "event: null", "participants:", *participant_lines,
        f"transcript_path: {json.dumps(transcript_rel, ensure_ascii=False)}",
        f"source_raw: {json.dumps(raw_rel, ensure_ascii=False)}",
        "---", "",
    ])
    transcript_bytes = (transcript_front + "\n" +
                        record["artifacts"]["transcript_md"]).encode("utf-8")
    files = {summary_rel: summary_bytes, transcript_rel: transcript_bytes,
             raw_rel: raw_bytes}
    for relative, data in files.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    reasons = ([] if classified else ["unmapped-routing"])
    if record["start"]["estimated"]:
        reasons.append("estimated-start")
    if record["duration_minutes"] is None:
        reasons.append("unknown-duration")
    reasons.append("content-changed")
    if record["review"]["recommended"]:
        reasons.append("source-requested")
    entry = {
        "meeting_id": meeting_id,
        "source": copy.deepcopy(record["source"]),
        "title": title,
        "date": date_ms,
        "dateString": date_string,
        "meeting_date": meeting_date,
        "start_estimated": bool(record["start"]["estimated"]),
        "duration_minutes": record["duration_minutes"],
        "duration": record["duration_minutes"],
        "participants": list(participants),
        "summary_path": summary_rel,
        "transcript_path": transcript_rel,
        "transcript_raw_path": raw_rel,
        "topic_slug": topic_slug if classified and topic_slug else None,
        "project_slug": project_slug if classified and project_slug else None,
        "event_slug": None,
        "classification_status": "classified" if classified else "unmapped",
        "classification_basis": classification_basis,
        "review_recommended": bool(reasons),
        "review_reason": "; ".join(dict.fromkeys(reasons)) or None,
        "content_status": "provisional",
        "first_synced_at": "2026-10-21T00:00:00Z",
        "last_synced_at": "2026-10-21T00:00:00Z",
        "record_schema": "meeting-record/1",
        "source_metadata": copy.deepcopy(record.get("source_metadata", {})),
    }
    register_path = root / "memory/evidence/meetings/meetings.json"
    register_path.parent.mkdir(parents=True, exist_ok=True)
    register_path.write_text(json.dumps(
        {"schema": "legacy-root/1", "meetings": [entry]}, ensure_ascii=False,
        indent=2) + "\n", encoding="utf-8", newline="\n")
    ownership_files = []
    for relative in sorted(files):
        data = files[relative]
        kind = ("transcript_raw" if relative.endswith(".transcript.raw.md")
                else "transcript" if relative.endswith(".transcript.md")
                else "summary")
        ownership_files.append({
            "path": relative, "meeting_id": meeting_id,
            "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data),
            "kind": kind, "writer_version": "meeting-desk/1",
            "written_at": "2026-10-21T00:00:00Z",
        })
    ownership_path = root / "data/meeting-desk/ownership.json"
    ownership_path.parent.mkdir(parents=True, exist_ok=True)
    ownership_path.write_text(json.dumps(
        {"schema": "meeting-desk-ownership/1", "files": ownership_files},
        ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return entry


def fixture_pack() -> dict:
    return json.loads(FIXTURES.read_text(encoding="utf-8"))


def valid_record(index: int = 1) -> dict:
    return copy.deepcopy(fixture_pack()["valid_records"][index])


def write_record(path: Path, record: dict) -> Path:
    path.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8", newline="\n")
    return path


def register_document(root: Path) -> dict:
    return json.loads((root / "memory/evidence/meetings/meetings.json").read_text(encoding="utf-8"))


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))

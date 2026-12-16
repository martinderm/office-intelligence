"""Shared core for the task-desk Python automation (stdlib only).

The module implements the canonical JSON envelope, strict validation of decision
records and v2 registers, the v1 legacy read-only bridge, Factored Attribution,
workspace-lock guard integration (in place, never copied), Todoist adapter
boundary and atomic per-file writes.
"""
from __future__ import annotations

import argparse
import copy
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

SOURCE_TYPES = ("email", "meeting", "event", "chat")
PRIORITIES = ("p1", "p2", "p3", "p4")
PRIORITY_TO_TODOIST = {"p1": "4", "p2": "3", "p3": "2", "p4": "1"}
QUEUE_STATUSES = (
    "pending_triage",
    "awaiting_dispatch",
    "dispatch_unknown",
    "dispatched",
    "review_required",
    "resolved",
)
OUTCOMES = ("created", "dismissed", "no_action")
EVIDENCE_EXTENSIONS = (".md", ".json", ".jsonl")

QUEUE_REQUIRED_KEYS = {
    "action_id",
    "source",
    "action_ref",
    "admitted_at",
    "status",
    "title",
    "evidence_ref",
}
QUEUE_OPTIONAL_KEYS = {
    "routing",
    "context",
    "external_ref",
    "reason",
    "outcome",
    "updated_at",
}
QUEUE_ALLOWED_KEYS = QUEUE_REQUIRED_KEYS | QUEUE_OPTIONAL_KEYS

CREATED_REQUIRED_KEYS = {
    "action_id",
    "source",
    "action_ref",
    "created_at",
    "title",
    "evidence_ref",
    "external_ref",
}
CREATED_OPTIONAL_KEYS = {"context", "updated_at", "status", "closed_at"}
CREATED_ALLOWED_KEYS = CREATED_REQUIRED_KEYS | CREATED_OPTIONAL_KEYS

DECISION_ALLOWED_KEYS = {
    "title",
    "source",
    "evidence_ref",
    "context",
    "context_title",
    "project_id",
    "section_id",
    "priority",
    "due_date",
    "due_string",
    "due_lang",
    "deadline_date",
    "labels",
    "action_ref",
    "new_action",
    "reason",
}

UUID4_LOWER_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
)
RFC3339_Z_RE = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.\d+)?Z$"
)
DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
DRIVE_RE = re.compile(r"^[A-Za-z]:")

REGISTER_REL = {
    "created_tasks": "memory/evidence/todos/created-tasks.json",
    "review_queue": "memory/evidence/todos/review-queue.json",
}
ROUTING_RULES_REL = "memory/references/todos/routing-rules.md"
PROJECTS_REL = "memory/references/todos/projects.json"
DEFAULT_DOSSIER_REL = "data/mail-desk/batch-dossier-handoff.json"
DEFAULT_MAIL_BATCH_REL = "tmp/mail-batch"
DEFAULT_MEETINGS_REL = "memory/evidence/meetings/meetings.json"


class ArgumentParseError(Exception):
    """Raised when argparse rejects the command line."""


class ArgumentParser(argparse.ArgumentParser):
    """ArgumentParser that raises instead of exiting on argument errors."""

    def error(self, message: str) -> None:  # type: ignore[override]
        raise ArgumentParseError(message)


def positive_timeout_seconds(value: str) -> int:
    """Argparse type validator: --timeout-seconds must be a positive integer."""
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise argparse.ArgumentTypeError(f"invalid int value: {value!r}") from exc
    if parsed <= 0:
        raise argparse.ArgumentTypeError("--timeout-seconds must be positive")
    return parsed


class TaskDeskError(Exception):
    """Business/validation failure surfaced as a canonical failure envelope."""

    def __init__(
        self,
        message: str,
        *,
        error_type: str = "TaskDeskError",
        state: str = "review_required",
        data: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.error_type = error_type
        self.state = state
        self.data = dict(data or {})


# ---------------------------------------------------------------------------
# Envelope and entrypoint plumbing
# ---------------------------------------------------------------------------


def _emit(envelope: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(envelope, ensure_ascii=True, separators=(",", ":")))
    sys.stdout.write("\n")


def success_envelope(
    action: str, state: str, message: str, data: dict[str, Any] | None = None
) -> dict[str, Any]:
    return {
        "action": action,
        "success": True,
        "state": state or "ok",
        "message": message,
        "data": dict(data or {}),
        "error": None,
    }


def failure_envelope(
    action: str,
    state: str,
    message: str,
    error_type: str,
    data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    safe_message = message or error_type or "error"
    return {
        "action": action,
        "success": False,
        "state": state or "failed",
        "message": safe_message,
        "data": dict(data or {}),
        "error": {"type": error_type or "Error", "message": safe_message},
    }


def run_entrypoint(
    action: str,
    parser: ArgumentParser,
    handler: Callable[[argparse.Namespace], dict[str, Any]],
    argv: list[str] | None = None,
) -> int:
    if argv is None:
        argv = sys.argv[1:]
    try:
        args = parser.parse_args(argv)
    except ArgumentParseError as exc:
        _emit(failure_envelope(action, "argument_error", f"argument error: {exc}", "ArgumentError"))
        return 2
    try:
        envelope = handler(args)
    except TaskDeskError as exc:
        _emit(failure_envelope(action, exc.state, str(exc), exc.error_type, exc.data))
        return 1
    except Exception as exc:  # pragma: no cover - defensive envelope guard
        _emit(
            failure_envelope(
                action,
                "internal_error",
                f"{type(exc).__name__}: {exc}",
                type(exc).__name__,
            )
        )
        return 1
    _emit(envelope)
    return 0 if envelope.get("success") is True else 1


# ---------------------------------------------------------------------------
# Time, JSON and atomic file helpers
# ---------------------------------------------------------------------------


def now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def is_rfc3339_z(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    match = RFC3339_Z_RE.match(value)
    if not match:
        return False
    year, month, day, hour, minute, second = (int(part) for part in match.groups()[:6])
    try:
        datetime(year, month, day, hour, minute, second)
    except ValueError:
        return False
    return True


def is_iso_date(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    match = DATE_RE.match(value)
    if not match:
        return False
    year, month, day = (int(part) for part in match.groups())
    try:
        datetime(year, month, day)
    except ValueError:
        return False
    return True


def atomic_write_json(path: Path, document: Any) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(document, ensure_ascii=False, indent=2) + "\n"
    fd, temp_name = tempfile.mkstemp(
        prefix=path.name + ".", suffix=".tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
    except Exception:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def _read_json(path: Path, *, label: str) -> Any:
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise TaskDeskError(
            f"{label} could not be read: {exc}", error_type="FileReadError"
        ) from exc
    except UnicodeDecodeError as exc:
        raise TaskDeskError(
            f"{label} is not valid UTF-8", error_type="FileReadError"
        ) from exc
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise TaskDeskError(
            f"{label} is malformed JSON", error_type="JsonParseError"
        ) from exc


# ---------------------------------------------------------------------------
# Value validators
# ---------------------------------------------------------------------------


def normalize_email_id(raw: str) -> str:
    value = raw.strip()
    while value.startswith("<") and value.endswith(">") and len(value) >= 2:
        value = value[1:-1].strip()
    return value.lower()


def _has_control_chars(value: str) -> bool:
    for char in value:
        code = ord(char)
        if code < 0x20 or 0x7F <= code <= 0x9F or code in (0x2028, 0x2029):
            return True
    return False


def _reject_control_chars(
    value: str, field: str, *, error_type: str = "ValidationError"
) -> None:
    if _has_control_chars(value):
        raise TaskDeskError(
            f"{field} must not contain control characters, line separators, or newlines",
            error_type=error_type,
        )


def _require_nonempty_str(value: Any, field: str) -> str:
    if not isinstance(value, str):
        raise TaskDeskError(f"{field} must be a string", error_type="ValidationError")
    _reject_control_chars(value, field)
    trimmed = value.strip()
    if not trimmed:
        raise TaskDeskError(
            f"{field} must be a non-empty string", error_type="ValidationError"
        )
    return trimmed


def _validate_source(raw: Any, *, allow_normalize: bool) -> dict[str, str]:
    if not isinstance(raw, dict):
        raise TaskDeskError("source must be an object", error_type="ValidationError")
    if set(raw.keys()) != {"type", "id"}:
        raise TaskDeskError(
            "source must have exactly the keys type and id",
            error_type="ValidationError",
        )
    source_type = raw["type"]
    if not isinstance(source_type, str) or source_type not in SOURCE_TYPES:
        raise TaskDeskError(
            "source.type must be one of email, meeting, event, chat",
            error_type="ValidationError",
        )
    raw_id = raw["id"]
    if not isinstance(raw_id, str):
        raise TaskDeskError("source.id must be a string", error_type="ValidationError")
    _reject_control_chars(raw_id, "source.id")
    if source_type == "email":
        normalized = normalize_email_id(raw_id)
        if not normalized:
            raise TaskDeskError(
                "source.id must be non-empty", error_type="ValidationError"
            )
        _reject_control_chars(normalized, "source.id")
        if not allow_normalize and raw_id != normalized:
            raise TaskDeskError(
                "source.id must be a normalized email message id",
                error_type="ValidationError",
            )
        return {"type": source_type, "id": normalized}
    trimmed = raw_id.strip()
    if not trimmed:
        raise TaskDeskError("source.id must be non-empty", error_type="ValidationError")
    if not allow_normalize and raw_id != trimmed:
        raise TaskDeskError(
            "source.id must not contain surrounding whitespace",
            error_type="ValidationError",
        )
    return {"type": source_type, "id": trimmed}


def _validate_action_id(raw: Any) -> str:
    if not isinstance(raw, str) or not UUID4_LOWER_RE.match(raw):
        raise TaskDeskError(
            "action_id must be a canonical lowercase UUID4", error_type="ValidationError"
        )
    return raw


def _validate_action_ref(
    raw: Any, *, action_id: str | None, source: dict[str, str] | None
) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise TaskDeskError("action_ref must be an object", error_type="ValidationError")
    if set(raw.keys()) != {"action_id", "source"}:
        raise TaskDeskError(
            "action_ref must have exactly the keys action_id and source",
            error_type="ValidationError",
        )
    ref_action_id = raw["action_id"]
    if not isinstance(ref_action_id, str) or not ref_action_id.strip():
        raise TaskDeskError(
            "action_ref.action_id must be a non-empty string",
            error_type="ValidationError",
        )
    ref_source = _validate_source(raw["source"], allow_normalize=(source is None))
    if action_id is not None and ref_action_id != action_id:
        raise TaskDeskError(
            "action_ref.action_id must mirror action_id",
            error_type="ValidationError",
        )
    if source is not None and ref_source != source:
        raise TaskDeskError(
            "action_ref.source must mirror source", error_type="ValidationError"
        )
    return {"action_id": ref_action_id, "source": ref_source}


def _validate_evidence_ref(raw: Any, workspace: Path | None) -> dict[str, str]:
    if not isinstance(raw, dict):
        raise TaskDeskError(
            "evidence_ref must be an object", error_type="ValidationError"
        )
    if set(raw.keys()) != {"file", "anchor"}:
        raise TaskDeskError(
            "evidence_ref must have exactly the keys file and anchor",
            error_type="ValidationError",
        )
    file_value = raw["file"]
    anchor_value = raw["anchor"]
    if not isinstance(file_value, str) or not file_value:
        raise TaskDeskError(
            "evidence_ref.file must be a non-empty string",
            error_type="ValidationError",
        )
    if file_value != file_value.strip():
        raise TaskDeskError(
            "evidence_ref.file must not contain surrounding whitespace",
            error_type="ValidationError",
        )
    if "\\" in file_value or "\x00" in file_value:
        raise TaskDeskError(
            "evidence_ref.file must be a POSIX relative path",
            error_type="ValidationError",
        )
    if "://" in file_value or DRIVE_RE.match(file_value) or file_value.startswith("/"):
        raise TaskDeskError(
            "evidence_ref.file must not be absolute, a drive path, or a URL",
            error_type="ValidationError",
        )
    parts = file_value.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise TaskDeskError(
            "evidence_ref.file must not contain empty, dot, or dot-dot segments",
            error_type="ValidationError",
        )
    if Path(file_value).suffix.lower() not in EVIDENCE_EXTENSIONS:
        raise TaskDeskError(
            "evidence_ref.file must end with .md, .json, or .jsonl",
            error_type="ValidationError",
        )
    if not isinstance(anchor_value, str) or not anchor_value.strip():
        raise TaskDeskError(
            "evidence_ref.anchor must be a non-empty string",
            error_type="ValidationError",
        )
    _reject_control_chars(anchor_value, "evidence_ref.anchor")
    if workspace is not None:
        workspace_root = Path(workspace).resolve()
        candidate = workspace_root.joinpath(*parts)
        component = workspace_root
        for part in parts:
            component = component / part
            try:
                is_link = component.is_symlink() or (
                    hasattr(component, "is_junction") and component.is_junction()
                )
            except OSError:
                is_link = True
            if is_link:
                # A link may only point inside the workspace; containment below
                # rejects every escape deterministically.
                pass
        try:
            resolved = candidate.resolve(strict=True)
        except OSError as exc:
            raise TaskDeskError(
                "evidence_ref.file must reference an existing regular file",
                error_type="ValidationError",
            ) from exc
        if not resolved.is_file():
            raise TaskDeskError(
                "evidence_ref.file must reference an existing regular file",
                error_type="ValidationError",
            )
        try:
            resolved.relative_to(workspace_root)
        except ValueError as exc:
            raise TaskDeskError(
                "evidence_ref.file must stay inside the workspace without link escape",
                error_type="ValidationError",
            ) from exc
    return {"file": file_value, "anchor": anchor_value.strip()}


def _validate_context(raw: Any, *, strict: bool) -> dict[str, str]:
    if not isinstance(raw, dict):
        raise TaskDeskError("context must be an object", error_type="ValidationError")
    if set(raw.keys()) != {"kind", "id"}:
        raise TaskDeskError(
            "context must have exactly the keys kind and id",
            error_type="ValidationError",
        )
    kind = raw["kind"]
    if not isinstance(kind, str) or kind not in ("project", "topic"):
        raise TaskDeskError(
            "context.kind must be project or topic", error_type="ValidationError"
        )
    raw_id = raw["id"]
    if not isinstance(raw_id, str):
        raise TaskDeskError("context.id must be a string", error_type="ValidationError")
    _reject_control_chars(raw_id, "context.id")
    trimmed = raw_id.strip()
    if not trimmed:
        raise TaskDeskError(
            "context.id must be non-empty", error_type="ValidationError"
        )
    if strict and raw_id != trimmed:
        raise TaskDeskError(
            "context.id must not contain surrounding whitespace",
            error_type="ValidationError",
        )
    return {"kind": kind, "id": trimmed}


def _validate_routing(raw: Any, *, strict: bool) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise TaskDeskError("routing must be an object", error_type="ValidationError")
    allowed = {"project_id", "section_id", "priority", "due_date"}
    unknown = set(raw.keys()) - allowed
    if unknown:
        raise TaskDeskError(
            "routing contains unknown keys", error_type="ValidationError"
        )
    result: dict[str, Any] = {}
    for key in ("project_id", "section_id"):
        if key in raw:
            value = raw[key]
            if not isinstance(value, str):
                raise TaskDeskError(
                    f"routing.{key} must be a string", error_type="ValidationError"
                )
            trimmed = value.strip()
            if not trimmed:
                raise TaskDeskError(
                    f"routing.{key} must be non-empty", error_type="ValidationError"
                )
            if strict and value != trimmed:
                raise TaskDeskError(
                    f"routing.{key} must not contain surrounding whitespace",
                    error_type="ValidationError",
                )
            result[key] = trimmed
    if "priority" in raw:
        priority = raw["priority"]
        if not isinstance(priority, str) or priority not in PRIORITIES:
            raise TaskDeskError(
                "routing.priority must be one of p1, p2, p3, p4",
                error_type="ValidationError",
            )
        result["priority"] = priority
    if "due_date" in raw:
        due_date = raw["due_date"]
        if due_date is not None and not is_iso_date(due_date):
            raise TaskDeskError(
                "routing.due_date must be YYYY-MM-DD or null",
                error_type="ValidationError",
            )
        result["due_date"] = due_date
    return result


def _validate_external_ref(raw: Any) -> dict[str, str]:
    if not isinstance(raw, dict):
        raise TaskDeskError(
            "external_ref must be an object", error_type="ValidationError"
        )
    allowed = {"adapter", "task_id", "project_id", "section_id"}
    unknown = set(raw.keys()) - allowed
    if unknown:
        raise TaskDeskError(
            "external_ref contains unknown keys", error_type="ValidationError"
        )
    if "adapter" not in raw or "task_id" not in raw:
        raise TaskDeskError(
            "external_ref requires adapter and task_id", error_type="ValidationError"
        )
    result: dict[str, str] = {}
    for key in ("adapter", "task_id", "project_id", "section_id"):
        if key in raw:
            value = raw[key]
            if not isinstance(value, str):
                raise TaskDeskError(
                    f"external_ref.{key} must be a string", error_type="ValidationError"
                )
            trimmed = value.strip()
            if not trimmed:
                raise TaskDeskError(
                    f"external_ref.{key} must be non-empty",
                    error_type="ValidationError",
                )
            result[key] = trimmed
    return result


# ---------------------------------------------------------------------------
# Register loading and validation
# ---------------------------------------------------------------------------


def _validate_queue_entry(entry: Any, workspace: Path) -> None:
    if not isinstance(entry, dict):
        raise TaskDeskError(
            "review-queue entry must be an object", error_type="RegisterValidationError"
        )
    unknown = set(entry.keys()) - QUEUE_ALLOWED_KEYS
    missing = QUEUE_REQUIRED_KEYS - set(entry.keys())
    if unknown or missing:
        raise TaskDeskError(
            "review-queue entry has unknown or missing keys",
            error_type="RegisterValidationError",
        )
    action_id = _validate_action_id(entry["action_id"])
    source = _validate_source(entry["source"], allow_normalize=False)
    _validate_action_ref(entry["action_ref"], action_id=action_id, source=source)
    if not is_rfc3339_z(entry["admitted_at"]):
        raise TaskDeskError(
            "review-queue admitted_at must be UTC RFC3339 with Z",
            error_type="RegisterValidationError",
        )
    status = entry["status"]
    if not isinstance(status, str) or status not in QUEUE_STATUSES:
        raise TaskDeskError(
            "review-queue status is invalid", error_type="RegisterValidationError"
        )
    title = entry["title"]
    if not isinstance(title, str) or not title.strip() or title != title.strip():
        raise TaskDeskError(
            "review-queue title must be a non-empty trimmed string",
            error_type="RegisterValidationError",
        )
    _reject_control_chars(
        title, "review-queue title", error_type="RegisterValidationError"
    )
    _validate_evidence_ref(entry["evidence_ref"], workspace)
    if "context" in entry:
        _validate_context(entry["context"], strict=True)
    if "routing" in entry:
        _validate_routing(entry["routing"], strict=True)
    if "external_ref" in entry:
        _validate_external_ref(entry["external_ref"])
    if "reason" in entry:
        reason = entry["reason"]
        if not isinstance(reason, str) or not reason.strip() or reason != reason.strip():
            raise TaskDeskError(
                "review-queue reason must be a non-empty trimmed string",
                error_type="RegisterValidationError",
            )
        _reject_control_chars(
            reason, "review-queue reason", error_type="RegisterValidationError"
        )
    if "updated_at" in entry and not is_rfc3339_z(entry["updated_at"]):
        raise TaskDeskError(
            "review-queue updated_at must be UTC RFC3339 with Z",
            error_type="RegisterValidationError",
        )
    if "outcome" in entry:
        outcome = entry["outcome"]
        if not isinstance(outcome, str) or outcome not in OUTCOMES:
            raise TaskDeskError(
                "review-queue outcome is invalid", error_type="RegisterValidationError"
            )
        if status != "resolved":
            raise TaskDeskError(
                "review-queue outcome is only allowed for resolved entries",
                error_type="RegisterValidationError",
            )
    if status == "resolved":
        if "outcome" not in entry:
            raise TaskDeskError(
                "resolved review-queue entry requires outcome",
                error_type="RegisterValidationError",
            )
        if entry["outcome"] == "created":
            if "external_ref" not in entry:
                raise TaskDeskError(
                    "resolved created review-queue entry requires external_ref",
                    error_type="RegisterValidationError",
                )
        else:
            if "external_ref" in entry:
                raise TaskDeskError(
                    "resolved dismissed/no_action entry must not carry external_ref",
                    error_type="RegisterValidationError",
                )
            if "reason" not in entry:
                raise TaskDeskError(
                    "resolved dismissed/no_action entry requires reason",
                    error_type="RegisterValidationError",
                )
    if status == "dispatched" and "external_ref" not in entry:
        raise TaskDeskError(
            "dispatched review-queue entry requires external_ref",
            error_type="RegisterValidationError",
        )


def _validate_created_entry(entry: Any, workspace: Path) -> None:
    if not isinstance(entry, dict):
        raise TaskDeskError(
            "created-tasks entry must be an object", error_type="RegisterValidationError"
        )
    unknown = set(entry.keys()) - CREATED_ALLOWED_KEYS
    missing = CREATED_REQUIRED_KEYS - set(entry.keys())
    if unknown or missing:
        raise TaskDeskError(
            "created-tasks entry has unknown or missing keys",
            error_type="RegisterValidationError",
        )
    action_id = _validate_action_id(entry["action_id"])
    source = _validate_source(entry["source"], allow_normalize=False)
    _validate_action_ref(entry["action_ref"], action_id=action_id, source=source)
    if not is_rfc3339_z(entry["created_at"]):
        raise TaskDeskError(
            "created-tasks created_at must be UTC RFC3339 with Z",
            error_type="RegisterValidationError",
        )
    title = entry["title"]
    if not isinstance(title, str) or not title.strip() or title != title.strip():
        raise TaskDeskError(
            "created-tasks title must be a non-empty trimmed string",
            error_type="RegisterValidationError",
        )
    _reject_control_chars(
        title, "created-tasks title", error_type="RegisterValidationError"
    )
    _validate_evidence_ref(entry["evidence_ref"], workspace)
    _validate_external_ref(entry["external_ref"])
    if "context" in entry:
        _validate_context(entry["context"], strict=True)
    if "updated_at" in entry and not is_rfc3339_z(entry["updated_at"]):
        raise TaskDeskError(
            "created-tasks updated_at must be UTC RFC3339 with Z",
            error_type="RegisterValidationError",
        )
    status = entry.get("status")
    if "status" in entry:
        if not isinstance(status, str) or status not in ("open", "closed"):
            raise TaskDeskError(
                "created-tasks status must be open or closed",
                error_type="RegisterValidationError",
            )
    has_closed_at = "closed_at" in entry
    if status == "closed":
        if not has_closed_at or not is_rfc3339_z(entry.get("closed_at")):
            raise TaskDeskError(
                "closed created-tasks entry requires closed_at in UTC RFC3339 with Z",
                error_type="RegisterValidationError",
            )
    else:
        if has_closed_at:
            raise TaskDeskError(
                "closed_at is forbidden unless status is closed",
                error_type="RegisterValidationError",
            )


def load_register(path: Path, kind: str, workspace: Path) -> dict[str, Any]:
    path = Path(path)
    if not path.exists():
        return {
            "state": "missing",
            "version": None,
            "count": 0,
            "entries": [],
            "document": None,
        }
    if not path.is_file():
        raise TaskDeskError(
            f"{kind} register path is not a regular file",
            error_type="RegisterValidationError",
        )
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise TaskDeskError(
            f"{kind} register could not be read: {exc}",
            error_type="RegisterValidationError",
        ) from exc
    try:
        document = json.loads(text)
    except json.JSONDecodeError as exc:
        raise TaskDeskError(
            f"{kind} register is malformed JSON", error_type="RegisterValidationError"
        ) from exc
    if not isinstance(document, dict):
        raise TaskDeskError(
            f"{kind} register root must be an object",
            error_type="RegisterValidationError",
        )
    version = document.get("version")
    if type(version) is not int:
        raise TaskDeskError(
            f"{kind} register version is missing or unknown",
            error_type="RegisterValidationError",
        )
    if version == 1:
        entries = document.get("entries")
        entries = entries if isinstance(entries, list) else []
        return {
            "state": "legacy_read_only",
            "version": 1,
            "count": len(entries),
            "entries": entries,
            "document": document,
        }
    if version != 2:
        raise TaskDeskError(
            f"{kind} register version is unknown", error_type="RegisterValidationError"
        )
    if set(document.keys()) != {"version", "updated_at", "entries"}:
        raise TaskDeskError(
            f"{kind} register root must have exactly version, updated_at, entries",
            error_type="RegisterValidationError",
        )
    if not is_rfc3339_z(document.get("updated_at")):
        raise TaskDeskError(
            f"{kind} register updated_at must be UTC RFC3339 with Z",
            error_type="RegisterValidationError",
        )
    entries = document.get("entries")
    if not isinstance(entries, list):
        raise TaskDeskError(
            f"{kind} register entries must be an array",
            error_type="RegisterValidationError",
        )
    validator = (
        _validate_created_entry if kind == "created_tasks" else _validate_queue_entry
    )
    seen_ids: set[str] = set()
    for entry in entries:
        validator(entry, workspace)
        action_id = entry["action_id"]
        if action_id in seen_ids:
            raise TaskDeskError(
                f"{kind} register contains duplicate action_id",
                error_type="RegisterValidationError",
            )
        seen_ids.add(action_id)
    return {
        "state": "ok",
        "version": 2,
        "count": len(entries),
        "entries": entries,
        "document": document,
    }


def register_summary(state: dict[str, Any]) -> dict[str, Any]:
    return {
        "state": state["state"],
        "version": state["version"],
        "count": state["count"],
    }


# ---------------------------------------------------------------------------
# Workspace-lock guard (shared, in place, never copied)
# ---------------------------------------------------------------------------


def resolve_guard_root(workspace: Path, explicit_root: str | None) -> Path:
    if explicit_root is not None and str(explicit_root).strip():
        return Path(str(explicit_root))
    env_root = os.environ.get("WORKSPACE_LOCK_ROOT", "").strip()
    if env_root:
        return Path(env_root)
    local = Path(workspace) / ".agents" / "skills" / "workspace-lock"
    if local.exists():
        return local
    raise TaskDeskError(
        "workspace-lock guard installation not found; set --workspace-lock-root, "
        "WORKSPACE_LOCK_ROOT, or install the shared workspace-lock skill at "
        "<workspace>/.agents/skills/workspace-lock",
        error_type="LockUnavailableError",
        state="lock_unavailable",
    )


def verify_workspace_lock(
    workspace: Path,
    *,
    explicit_root: str | None,
    lease_id: str | None,
    conversation_id: str | None,
) -> None:
    root = resolve_guard_root(workspace, explicit_root)
    guard_path = root / "scripts" / "workspace_lock_guard.py"
    cli_path = root / "scripts" / "invoke_workspace_lock.py"
    if not guard_path.is_file() or not cli_path.is_file():
        raise TaskDeskError(
            "workspace-lock guard installation is incomplete; expected "
            "scripts/workspace_lock_guard.py and scripts/invoke_workspace_lock.py "
            "under the configured workspace-lock root",
            error_type="LockUnavailableError",
            state="lock_unavailable",
        )
    module_name = f"_task_desk_workspace_lock_guard_{os.getpid()}_{abs(hash(str(root)))}"
    spec = importlib.util.spec_from_file_location(module_name, guard_path)
    if spec is None or spec.loader is None:
        raise TaskDeskError(
            "workspace-lock guard could not be loaded",
            error_type="LockUnavailableError",
            state="lock_unavailable",
        )
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
    except Exception as exc:
        sys.modules.pop(module_name, None)
        raise TaskDeskError(
            f"workspace-lock guard could not be loaded: {exc}",
            error_type="LockUnavailableError",
            state="lock_unavailable",
        ) from exc
    require = getattr(module, "require_workspace_lock", None)
    if not callable(require):
        raise TaskDeskError(
            "workspace-lock guard does not expose require_workspace_lock",
            error_type="LockUnavailableError",
            state="lock_unavailable",
        )
    try:
        require(
            Path(workspace),
            lease_id=lease_id or None,
            conversation_id=conversation_id or None,
            allow_legacy=False,
        )
    except Exception as exc:
        raise TaskDeskError(
            f"workspace-lock ownership verification failed: {exc}",
            error_type="WorkspaceLockError",
            state="lock_denied",
        ) from exc


# ---------------------------------------------------------------------------
# Todoist adapter boundary
# ---------------------------------------------------------------------------


def resolve_adapter_scripts_dir(workspace: Path, explicit_dir: str | None) -> Path:
    if explicit_dir:
        base = Path(explicit_dir)
    else:
        env_dir = os.environ.get("TODOIST_API_SCRIPTS_DIR", "").strip()
        if env_dir:
            base = Path(env_dir)
        else:
            base = Path(workspace) / ".agents" / "skills" / "todoist-api" / "scripts"
    if not base.is_dir():
        raise TaskDeskError(
            "todoist-api scripts directory is unavailable; install or configure "
            "--todoist-scripts-dir / TODOIST_API_SCRIPTS_DIR",
            error_type="AdapterUnavailableError",
            state="adapter_unavailable",
        )
    return base


def require_adapter_script(scripts_dir: Path, name: str) -> Path:
    script = scripts_dir / f"{name}.py"
    if not script.is_file():
        raise TaskDeskError(
            f"todoist-api script {name}.py is unavailable in the configured scripts directory",
            error_type="AdapterUnavailableError",
            state="adapter_unavailable",
        )
    return script


AdapterRunner = Callable[[list[str], int], subprocess.CompletedProcess[str]]


def default_adapter_runner(
    command: list[str], timeout_seconds: int
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_seconds,
        check=False,
    )


def _invoke_adapter(
    script: Path,
    arguments: list[str],
    *,
    timeout_seconds: int,
    runner: AdapterRunner | None = None,
) -> subprocess.CompletedProcess[str]:
    command = [sys.executable, "-B", str(script), *arguments]
    active_runner = runner or default_adapter_runner
    return active_runner(command, timeout_seconds)


def _parse_adapter_envelope(
    completed: subprocess.CompletedProcess[str], *, label: str
) -> dict[str, Any]:
    if completed.returncode != 0:
        raise TaskDeskError(
            f"todoist {label} exited with status {completed.returncode}",
            error_type="AdapterError",
            state="adapter_error",
        )
    try:
        payload = json.loads(completed.stdout or "")
    except json.JSONDecodeError as exc:
        raise TaskDeskError(
            f"todoist {label} returned malformed JSON",
            error_type="AdapterProtocolError",
            state="adapter_error",
        ) from exc
    if not isinstance(payload, dict):
        raise TaskDeskError(
            f"todoist {label} returned a non-object envelope",
            error_type="AdapterProtocolError",
            state="adapter_error",
        )
    return payload


def _validate_todoist_tasks(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        raise TaskDeskError(
            "todoist tasks payload must be an array",
            error_type="AdapterProtocolError",
            state="adapter_error",
        )
    tasks: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not item["id"].strip():
            raise TaskDeskError(
                "todoist task entries must be objects with a non-empty string id",
                error_type="AdapterProtocolError",
                state="adapter_error",
            )
        tasks.append(item)
    return tasks


def run_list_tasks(
    scripts_dir: Path,
    *,
    timeout_seconds: int,
    runner: AdapterRunner | None = None,
) -> list[dict[str, Any]]:
    script = require_adapter_script(scripts_dir, "list_tasks")
    try:
        completed = _invoke_adapter(
            script,
            ["--all", "--compact", "--json"],
            timeout_seconds=timeout_seconds,
            runner=runner,
        )
    except subprocess.TimeoutExpired as exc:
        raise TaskDeskError(
            "todoist list_tasks timed out", error_type="AdapterTimeoutError", state="adapter_error"
        ) from exc
    except OSError as exc:
        raise TaskDeskError(
            f"todoist list_tasks could not start: {exc}",
            error_type="AdapterError",
            state="adapter_error",
        ) from exc
    payload = _parse_adapter_envelope(completed, label="list_tasks")
    if payload.get("success") is not True:
        raise TaskDeskError(
            "todoist list_tasks was not successful", error_type="AdapterError", state="adapter_error"
        )
    data = payload.get("data")
    if not isinstance(data, dict) or "tasks" not in data:
        raise TaskDeskError(
            "todoist list_tasks envelope is missing data.tasks",
            error_type="AdapterProtocolError",
            state="adapter_error",
        )
    return _validate_todoist_tasks(data["tasks"])


def load_cache_document(cache_path: str | os.PathLike[str]) -> dict[str, Any]:
    path = Path(cache_path)
    if not path.is_file():
        raise TaskDeskError(
            "todoist cache file is missing", error_type="TodoistCacheError", state="review_required"
        )
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise TaskDeskError(
            f"todoist cache could not be read: {exc}",
            error_type="TodoistCacheError",
            state="review_required",
        ) from exc
    try:
        document = json.loads(text)
    except json.JSONDecodeError as exc:
        raise TaskDeskError(
            "todoist cache is malformed JSON",
            error_type="TodoistCacheError",
            state="review_required",
        ) from exc
    if not isinstance(document, dict):
        raise TaskDeskError(
            "todoist cache root must be an object",
            error_type="TodoistCacheError",
            state="review_required",
        )
    if "tasks" not in document:
        raise TaskDeskError(
            "todoist cache must contain a tasks array",
            error_type="TodoistCacheError",
            state="review_required",
        )
    if not isinstance(document["tasks"], list):
        raise TaskDeskError(
            "todoist cache tasks must be an array",
            error_type="TodoistCacheError",
            state="review_required",
        )
    for key in ("projects", "sections"):
        if key in document and not isinstance(document[key], list):
            raise TaskDeskError(
                f"todoist cache {key} must be an array",
                error_type="TodoistCacheError",
                state="review_required",
            )
    _validate_todoist_tasks(document["tasks"])
    return document


def call_create_task(
    script: Path,
    arguments: list[str],
    *,
    timeout_seconds: int,
    runner: AdapterRunner | None = None,
) -> tuple[str | None, str | None]:
    try:
        completed = _invoke_adapter(
            script, arguments, timeout_seconds=timeout_seconds, runner=runner
        )
    except subprocess.TimeoutExpired:
        return None, "timeout"
    except OSError as exc:
        return None, f"launch_failed: {exc}"
    if completed.returncode != 0:
        return None, f"nonzero_exit_{completed.returncode}"
    try:
        payload = json.loads(completed.stdout or "")
    except json.JSONDecodeError:
        return None, "malformed_json"
    if not isinstance(payload, dict):
        return None, "malformed_envelope"
    if payload.get("success") is not True:
        return None, "adapter_reported_failure"
    if payload.get("state") != "created":
        return None, "unexpected_state"
    data = payload.get("data")
    if not isinstance(data, dict):
        return None, "missing_data"
    task = data.get("task")
    if not isinstance(task, dict):
        return None, "missing_task"
    task_id = task.get("id")
    if not isinstance(task_id, str) or not task_id.strip():
        return None, "missing_task_id"
    return task_id.strip(), None


# ---------------------------------------------------------------------------
# Decision validation and dispatch helpers
# ---------------------------------------------------------------------------


def validate_decision_record(raw: Any, workspace: Path) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise TaskDeskError(
            "decision record must be a JSON object", error_type="DecisionValidationError"
        )
    unknown = set(raw.keys()) - DECISION_ALLOWED_KEYS
    if unknown:
        raise TaskDeskError(
            "decision record contains unknown keys", error_type="DecisionValidationError"
        )
    for required in ("title", "source", "evidence_ref"):
        if required not in raw:
            raise TaskDeskError(
                f"decision record is missing {required}", error_type="DecisionValidationError"
            )
    decision: dict[str, Any] = {}
    decision["title"] = _require_nonempty_str(raw["title"], "title")
    decision["source"] = _validate_source(raw["source"], allow_normalize=True)
    decision["evidence_ref"] = _validate_evidence_ref(raw["evidence_ref"], workspace)
    if "context" in raw:
        decision["context"] = _validate_context(raw["context"], strict=False)
    if "context_title" in raw:
        decision["context_title"] = _require_nonempty_str(raw["context_title"], "context_title")
    if "project_id" in raw:
        decision["project_id"] = _require_nonempty_str(raw["project_id"], "project_id")
    if "section_id" in raw:
        decision["section_id"] = _require_nonempty_str(raw["section_id"], "section_id")
    if "priority" in raw:
        priority = raw["priority"]
        if not isinstance(priority, str) or priority not in PRIORITIES:
            raise TaskDeskError(
                "priority must be one of p1, p2, p3, p4", error_type="DecisionValidationError"
            )
        decision["priority"] = priority
    if "due_date" in raw and "due_string" in raw:
        raise TaskDeskError(
            "due_date and due_string are mutually exclusive",
            error_type="DecisionValidationError",
        )
    if "due_date" in raw:
        due_date = raw["due_date"]
        if due_date is not None and not is_iso_date(due_date):
            raise TaskDeskError(
                "due_date must be YYYY-MM-DD or null", error_type="DecisionValidationError"
            )
        decision["due_date"] = due_date
    if "due_string" in raw:
        decision["due_string"] = _require_nonempty_str(raw["due_string"], "due_string")
    if "due_lang" in raw:
        decision["due_lang"] = _require_nonempty_str(raw["due_lang"], "due_lang")
    if "deadline_date" in raw:
        deadline = raw["deadline_date"]
        if not is_iso_date(deadline):
            raise TaskDeskError(
                "deadline_date must be YYYY-MM-DD", error_type="DecisionValidationError"
            )
        decision["deadline_date"] = deadline
    if "labels" in raw:
        labels = raw["labels"]
        if not isinstance(labels, list):
            raise TaskDeskError(
                "labels must be an array of strings", error_type="DecisionValidationError"
            )
        clean_labels: list[str] = []
        for item in labels:
            if not isinstance(item, str):
                raise TaskDeskError(
                    "labels must be an array of strings", error_type="DecisionValidationError"
                )
            trimmed = item.strip()
            if not trimmed:
                raise TaskDeskError(
                    "labels must not contain empty items", error_type="DecisionValidationError"
                )
            clean_labels.append(trimmed)
        if len(set(clean_labels)) != len(clean_labels):
            raise TaskDeskError(
                "labels must be unique", error_type="DecisionValidationError"
            )
        decision["labels"] = clean_labels
    if "action_ref" in raw:
        decision["action_ref"] = _validate_action_ref(raw["action_ref"], action_id=None, source=None)
        if decision["action_ref"]["source"] != decision["source"]:
            raise TaskDeskError(
                "action_ref.source must match the decision source",
                error_type="DecisionValidationError",
            )
    if "new_action" in raw:
        if type(raw["new_action"]) is not bool:
            raise TaskDeskError(
                "new_action must be a boolean", error_type="DecisionValidationError"
            )
        decision["new_action"] = raw["new_action"]
    if "reason" in raw:
        decision["reason"] = _require_nonempty_str(raw["reason"], "reason")
    return decision


def _build_routing(decision: dict[str, Any]) -> dict[str, Any]:
    routing: dict[str, Any] = {}
    for key in ("project_id", "section_id", "priority"):
        if key in decision:
            routing[key] = decision[key]
    if "due_date" in decision:
        routing["due_date"] = decision["due_date"]
    return routing


def render_attribution(decision: dict[str, Any], action_id: str) -> str:
    quelle = decision["evidence_ref"]["anchor"]
    if "context_title" in decision:
        quelle = f"{quelle} {decision['context_title']}"
    lines = [
        f"Aktion: {decision['title']}",
        f"Quelle: {quelle}",
        f"Trace-ID: {decision['source']['id']}",
        f"action_id: {action_id}",
        f"source.type: {decision['source']['type']}",
    ]
    for line in lines:
        if _has_control_chars(line):
            raise TaskDeskError(
                "attribution fields must not contain control characters, line "
                "separators, or newlines",
                error_type="AttributionError",
                state="review_required",
            )
    attribution = "\n".join(lines)
    if len(attribution.split("\n")) != 5 or len(attribution.splitlines()) != 5:
        raise TaskDeskError(
            "attribution must render exactly five lines",
            error_type="AttributionError",
            state="review_required",
        )
    return attribution


def build_create_task_arguments(
    decision: dict[str, Any], action_id: str, description: str
) -> list[str]:
    arguments = [
        f"--content={decision['title']}",
        f"--description={description}",
    ]
    if "project_id" in decision:
        arguments.append(f"--project-id={decision['project_id']}")
    if "section_id" in decision:
        arguments.append(f"--section-id={decision['section_id']}")
    if "priority" in decision:
        arguments.append(f"--priority={PRIORITY_TO_TODOIST[decision['priority']]}")
    if "due_string" in decision:
        arguments.append(f"--due-string={decision['due_string']}")
    elif "due_date" in decision and decision["due_date"] is not None:
        arguments.append(f"--due-date={decision['due_date']}")
    if "due_lang" in decision:
        arguments.append(f"--due-lang={decision['due_lang']}")
    if "deadline_date" in decision:
        arguments.append(f"--deadline-date={decision['deadline_date']}")
    if decision.get("labels"):
        arguments.append(f"--labels={','.join(decision['labels'])}")
    arguments.append("--json")
    return arguments


# ---------------------------------------------------------------------------
# Dispatch operation
# ---------------------------------------------------------------------------


def dispatch_record(
    workspace: Path,
    record_file: str | os.PathLike[str],
    *,
    todoist_scripts_dir: str | None,
    timeout_seconds: int,
    workspace_lock_root: str | None,
    lease_id: str | None,
    conversation_id: str | None,
    resolve: bool,
    bootstrap_empty_registers: bool,
    runner: AdapterRunner | None = None,
) -> dict[str, Any]:
    workspace = Path(workspace)
    record_document = _read_json(Path(record_file), label="decision record")
    decision = validate_decision_record(record_document, workspace)

    scripts_dir = resolve_adapter_scripts_dir(workspace, todoist_scripts_dir)
    create_script = require_adapter_script(scripts_dir, "create_task")

    verify_workspace_lock(
        workspace,
        explicit_root=workspace_lock_root,
        lease_id=lease_id,
        conversation_id=conversation_id,
    )

    timestamp = now_utc()
    queue_path = workspace / REGISTER_REL["review_queue"]
    created_path = workspace / REGISTER_REL["created_tasks"]
    queue_exists = queue_path.exists()
    created_exists = created_path.exists()
    if not queue_exists and not created_exists:
        if not bootstrap_empty_registers:
            raise TaskDeskError(
                "task-desk registers are missing; unknown inventory requires review or "
                "explicit --bootstrap-empty-registers",
                error_type="RegisterMissingError",
                state="review_required",
            )
        queue_document = {"version": 2, "updated_at": timestamp, "entries": []}
        created_document = {"version": 2, "updated_at": timestamp, "entries": []}
        try:
            atomic_write_json(queue_path, queue_document)
            atomic_write_json(created_path, created_document)
        except OSError as exc:
            raise TaskDeskError(
                f"task-desk bootstrap registers could not be written: {exc}",
                error_type="RegisterWriteError",
                state="review_required",
            ) from exc
    else:
        queue_state = load_register(queue_path, "review_queue", workspace)
        created_state = load_register(created_path, "created_tasks", workspace)
        if queue_state["state"] == "missing" or created_state["state"] == "missing":
            raise TaskDeskError(
                "one task-desk register is missing; both must be absent for bootstrap "
                "or both present for dispatch",
                error_type="RegisterMissingError",
                state="review_required",
            )
        if queue_state["state"] == "legacy_read_only" or created_state["state"] == "legacy_read_only":
            raise TaskDeskError(
                "task-desk register is legacy_read_only; dispatch refuses to mutate v1 "
                "registers and requires separately authorized transfer",
                error_type="LegacyRegisterError",
                state="review_required",
            )
        queue_document = queue_state["document"]
        created_document = created_state["document"]

    queue_entries: list[dict[str, Any]] = queue_document["entries"]
    created_entries: list[dict[str, Any]] = created_document["entries"]
    source = decision["source"]
    all_entries = list(queue_entries) + list(created_entries)

    def _terminal_skip(action_id: str, state_label: str) -> dict[str, Any]:
        return success_envelope(
            "task_dispatch",
            "already_dispatched",
            f"action_ref {action_id} is already {state_label}; skipped",
            {
                "action_id": action_id,
                "skipped": True,
                "reason": "already_dispatched",
            },
        )

    provided_ref = decision.get("action_ref")
    if provided_ref is not None:
        ref_action_id = provided_ref["action_id"]
        same_id_entries = [e for e in all_entries if e["action_id"] == ref_action_id]
        if not same_id_entries:
            raise TaskDeskError(
                "action_ref references an unknown action_id; review_required",
                error_type="ActionRefError",
                state="review_required",
            )
        matching = [
            e
            for e in same_id_entries
            if e["action_ref"] == provided_ref and e["source"] == source
        ]
        if not matching:
            raise TaskDeskError(
                "action_ref conflicts with the persisted record; review_required",
                error_type="ActionRefError",
                state="review_required",
            )
        queue_matches = [e for e in queue_entries if e["action_id"] == ref_action_id]
        if queue_matches:
            record = queue_matches[0]
            status = record["status"]
            if status == "dispatched" or (
                status == "resolved" and record.get("outcome") == "created"
            ):
                return _terminal_skip(ref_action_id, status)
            if status == "awaiting_dispatch":
                record["status"] = "dispatch_unknown"
                record["updated_at"] = timestamp
                queue_document["updated_at"] = timestamp
                try:
                    atomic_write_json(queue_path, queue_document)
                except OSError:
                    pass
                raise TaskDeskError(
                    "awaiting_dispatch resume is never a blind retry; marked "
                    "dispatch_unknown and review_required",
                    error_type="DispatchResumeError",
                    state="review_required",
                    data={"action_id": ref_action_id, "status": "dispatch_unknown"},
                )
            raise TaskDeskError(
                f"action_ref record in status {status} is not dispatchable; review_required",
                error_type="ActionRefError",
                state="review_required",
            )
        if created_entries and any(e["action_id"] == ref_action_id for e in created_entries):
            return _terminal_skip(ref_action_id, "created")
        raise TaskDeskError(
            "action_ref does not resolve to a dispatchable persisted record; review_required",
            error_type="ActionRefError",
            state="review_required",
        )

    existing_source_entries = [e for e in all_entries if e["source"] == source]
    if existing_source_entries:
        new_action = decision.get("new_action")
        reason = decision.get("reason")
        allowed_new = new_action is True and isinstance(reason, str) and bool(reason)
        if not allowed_new:
            awaiting = [
                entry
                for entry in queue_entries
                if entry["source"] == source and entry["status"] == "awaiting_dispatch"
            ]
            if awaiting:
                for entry in awaiting:
                    entry["status"] = "dispatch_unknown"
                    entry["updated_at"] = timestamp
                queue_document["updated_at"] = timestamp
                try:
                    atomic_write_json(queue_path, queue_document)
                except OSError:
                    pass
                raise TaskDeskError(
                    "resumed awaiting_dispatch for existing source marked "
                    "dispatch_unknown; review_required",
                    error_type="DispatchResumeError",
                    state="review_required",
                )
            if new_action is False:
                raise TaskDeskError(
                    "existing source requires new_action true with a non-empty reason "
                    "for an additional action; review_required",
                    error_type="SourceConflictError",
                    state="review_required",
                )
            raise TaskDeskError(
                "source already exists in task-desk registers; review_required without "
                "creating a new action_id (or set new_action true with reason)",
                error_type="SourceConflictError",
                state="review_required",
            )

    existing_ids = {e["action_id"] for e in all_entries}
    while True:
        action_id = str(uuid.uuid4())
        if action_id not in existing_ids:
            break
    action_ref = {"action_id": action_id, "source": copy.deepcopy(source)}
    description = render_attribution(decision, action_id)
    arguments = build_create_task_arguments(decision, action_id, description)
    routing = _build_routing(decision)
    queue_entry: dict[str, Any] = {
        "action_id": action_id,
        "source": copy.deepcopy(source),
        "action_ref": copy.deepcopy(action_ref),
        "admitted_at": timestamp,
        "status": "awaiting_dispatch",
        "title": decision["title"],
        "evidence_ref": copy.deepcopy(decision["evidence_ref"]),
        "updated_at": timestamp,
    }
    if "context" in decision:
        queue_entry["context"] = copy.deepcopy(decision["context"])
    if routing:
        queue_entry["routing"] = routing
    if "reason" in decision:
        queue_entry["reason"] = decision["reason"]
    queue_entries.append(queue_entry)
    queue_document["updated_at"] = timestamp
    try:
        atomic_write_json(queue_path, queue_document)
    except OSError as exc:
        raise TaskDeskError(
            f"review-queue pending intent could not be written: {exc}",
            error_type="RegisterWriteError",
            state="review_required",
        ) from exc

    task_id, failure_reason = call_create_task(
        create_script,
        arguments,
        timeout_seconds=timeout_seconds,
        runner=runner,
    )
    if task_id is None:
        queue_entry["status"] = "dispatch_unknown"
        queue_entry["updated_at"] = timestamp
        queue_document["updated_at"] = timestamp
        try:
            atomic_write_json(queue_path, queue_document)
        except OSError:
            pass
        raise TaskDeskError(
            f"adapter dispatch outcome unknown ({failure_reason}); review_required without retry",
            error_type="DispatchUnknownError",
            state="dispatch_unknown",
            data={"action_id": action_id, "status": "dispatch_unknown"},
        )

    external_ref: dict[str, str] = {"adapter": "todoist", "task_id": task_id}
    if "project_id" in decision:
        external_ref["project_id"] = decision["project_id"]
    if "section_id" in decision:
        external_ref["section_id"] = decision["section_id"]
    created_entry: dict[str, Any] = {
        "action_id": action_id,
        "source": copy.deepcopy(source),
        "action_ref": copy.deepcopy(action_ref),
        "created_at": timestamp,
        "title": decision["title"],
        "evidence_ref": copy.deepcopy(decision["evidence_ref"]),
        "external_ref": copy.deepcopy(external_ref),
        "updated_at": timestamp,
        "status": "open",
    }
    if "context" in decision:
        created_entry["context"] = copy.deepcopy(decision["context"])
    created_entries.append(created_entry)
    created_document["updated_at"] = timestamp
    try:
        atomic_write_json(created_path, created_document)
    except OSError as exc:
        queue_entry["status"] = "dispatch_unknown"
        queue_entry["updated_at"] = timestamp
        queue_document["updated_at"] = timestamp
        try:
            atomic_write_json(queue_path, queue_document)
        except OSError:
            pass
        raise TaskDeskError(
            f"created-tasks index write failed after confirmed creation: {exc}; "
            "status dispatch_unknown, no retry, review_required",
            error_type="CreatedIndexWriteError",
            state="dispatch_unknown",
            data={"action_id": action_id, "status": "dispatch_unknown"},
        ) from exc

    queue_entry["status"] = "dispatched"
    queue_entry["external_ref"] = copy.deepcopy(external_ref)
    queue_entry["updated_at"] = timestamp
    queue_document["updated_at"] = timestamp
    try:
        atomic_write_json(queue_path, queue_document)
    except OSError as exc:
        raise TaskDeskError(
            f"review-queue dispatch status could not be written: {exc}; reconcile required",
            error_type="QueueWriteError",
            state="dispatch_unknown",
            data={"action_id": action_id, "status": "dispatch_unknown"},
        ) from exc

    final_state = "dispatched"
    if resolve:
        queue_entry["status"] = "resolved"
        queue_entry["outcome"] = "created"
        queue_entry["updated_at"] = timestamp
        queue_document["updated_at"] = timestamp
        try:
            atomic_write_json(queue_path, queue_document)
        except OSError as exc:
            raise TaskDeskError(
                f"review-queue resolve status could not be written: {exc}; reconcile required",
                error_type="QueueWriteError",
                state="dispatch_unknown",
                data={"action_id": action_id, "status": "dispatch_unknown"},
            ) from exc
        final_state = "resolved"

    return success_envelope(
        "task_dispatch",
        final_state,
        "task dispatched and persisted",
        {
            "action_id": action_id,
            "status": final_state,
            "external_ref": copy.deepcopy(external_ref),
        },
    )


# ---------------------------------------------------------------------------
# Preflight operation
# ---------------------------------------------------------------------------


def _group_open_tasks(tasks: list[dict[str, Any]]) -> dict[str, Any]:
    grouped: dict[str | None, dict[str | None, list[dict[str, Any]]]] = {}
    for task in tasks:
        project_id = task.get("project_id")
        section_id = task.get("section_id")
        if project_id is not None and not isinstance(project_id, str):
            project_id = None
        if section_id is not None and not isinstance(section_id, str):
            section_id = None
        grouped.setdefault(project_id, {}).setdefault(section_id, []).append(task)

    def sort_key(value: str | None) -> tuple[int, str]:
        return (1, "") if value is None else (0, value)

    projects: list[dict[str, Any]] = []
    for project_id in sorted(grouped.keys(), key=sort_key):
        sections_payload: list[dict[str, Any]] = []
        sections = grouped[project_id]
        for section_id in sorted(sections.keys(), key=sort_key):
            section_tasks = sorted(
                sections[section_id], key=lambda item: str(item.get("id", ""))
            )
            sections_payload.append({"section_id": section_id, "tasks": section_tasks})
        projects.append({"project_id": project_id, "sections": sections_payload})
    return {"projects": projects}


def _load_dossier_handoffs(
    workspace: Path, explicit_files: list[str], warnings: list[str]
) -> list[dict[str, Any]]:
    candidates: list[Path] = []
    default_path = workspace / DEFAULT_DOSSIER_REL
    if default_path.is_file():
        candidates.append(default_path)
    for item in explicit_files:
        candidates.append(Path(item))
    results: list[dict[str, Any]] = []
    for path in candidates:
        if not path.is_file():
            if path not in (default_path,):
                raise TaskDeskError(
                    "explicit dossier handoff file does not exist",
                    error_type="CandidateInputError",
                    state="review_required",
                )
            continue
        document = _read_json(path, label="dossier handoff")
        if not isinstance(document, dict):
            raise TaskDeskError(
                "dossier handoff root must be an object",
                error_type="CandidateInputError",
                state="review_required",
            )
        handoff = document.get("task_desk_handoff")
        if not isinstance(handoff, dict):
            raise TaskDeskError(
                "dossier handoff is missing task_desk_handoff",
                error_type="CandidateInputError",
                state="review_required",
            )
        action_candidates = handoff.get("action_candidates")
        if not isinstance(action_candidates, list):
            raise TaskDeskError(
                "dossier handoff task_desk_handoff.action_candidates must be an array",
                error_type="CandidateInputError",
                state="review_required",
            )
        results.append(
            {
                "source_file": path.name,
                "mode": document.get("mode"),
                "project": handoff.get("project_id", document.get("project")),
                "state": handoff.get("state"),
                "review": copy.deepcopy(document.get("review")),
                "action_candidates": copy.deepcopy(action_candidates),
            }
        )
    return results


def _validate_synthesis_handoff(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    if set(raw.keys()) != {"schema_version", "status", "items"}:
        return None
    if type(raw.get("schema_version")) is not int or raw.get("schema_version") != 1:
        return None
    status = raw.get("status")
    if status not in ("pending", "not_required"):
        return None
    items = raw.get("items")
    if not isinstance(items, list):
        return None
    if status == "pending" and not items:
        return None
    if status == "not_required" and items:
        return None
    clean_items: list[dict[str, Any]] = []
    item_keys = {
        "message_id",
        "subject",
        "kind",
        "id",
        "synthesis_targets",
        "target_selection_required",
    }
    for item in items:
        if not isinstance(item, dict) or set(item.keys()) != item_keys:
            return None
        if not isinstance(item["message_id"], str) or not item["message_id"].strip():
            return None
        if not isinstance(item["subject"], str):
            return None
        if item["kind"] not in ("project", "topic"):
            return None
        if not isinstance(item["id"], str) or not item["id"].strip():
            return None
        if not isinstance(item["synthesis_targets"], list):
            return None
        if type(item["target_selection_required"]) is not bool:
            return None
        clean_items.append(copy.deepcopy(item))
    return {"schema_version": 1, "status": status, "items": clean_items}


def _validate_completion_report(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    if raw.get("status") != "completed":
        return None
    if raw.get("handoff_released") is not True:
        return None
    verified = raw.get("verified_message_ids")
    if not isinstance(verified, list):
        return None
    normalized: set[str] = set()
    for item in verified:
        if not isinstance(item, str) or not item.strip():
            return None
        normalized.add(normalize_email_id(item))
    return {"verified_message_ids": normalized}


def _evaluate_mail_envelope(path: Path) -> dict[str, Any] | None:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(document, dict):
        return None
    data = document.get("data")
    if not isinstance(data, dict):
        return None
    report = _validate_completion_report(data.get("completion_report"))
    handoff = _validate_synthesis_handoff(data.get("synthesis_handoff"))
    if report is None or handoff is None:
        return None
    if handoff["status"] != "pending":
        return None
    handoff_ids: set[str] = set()
    for item in handoff["items"]:
        handoff_ids.add(normalize_email_id(item["message_id"]))
    if not handoff_ids or not handoff_ids.issubset(report["verified_message_ids"]):
        return None
    return {
        "source_file": path.name,
        "items": handoff["items"],
        "source_message_ids": sorted(handoff_ids),
    }


def _load_synthesis_handoffs(
    workspace: Path, explicit_files: list[str]
) -> list[dict[str, Any]]:
    paths: list[Path] = []
    default_dir = workspace / DEFAULT_MAIL_BATCH_REL
    if default_dir.is_dir():
        paths.extend(sorted(default_dir.glob("*-envelope.json")))
    for item in explicit_files:
        path = Path(item)
        if not path.is_file():
            raise TaskDeskError(
                "explicit mail envelope file does not exist",
                error_type="CandidateInputError",
                state="review_required",
            )
        paths.append(path)
    results: list[dict[str, Any]] = []
    for path in paths:
        evaluated = _evaluate_mail_envelope(path)
        if evaluated is not None:
            results.append(evaluated)
    return results


def _meeting_entry_from_register(
    workspace: Path, entry: Any, *, source: str
) -> dict[str, Any] | None:
    if not isinstance(entry, dict):
        return None
    summary_path = entry.get("summary_path")
    if not isinstance(summary_path, str) or not summary_path.strip():
        return None
    relative = summary_path.strip()
    if relative != summary_path or "\\" in relative or relative.startswith("/"):
        return None
    if DRIVE_RE.match(relative) or "://" in relative:
        return None
    parts = relative.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return None
    workspace_root = workspace.resolve()
    candidate = workspace_root.joinpath(*parts)
    try:
        resolved = candidate.resolve(strict=True)
    except OSError:
        return None
    if not resolved.is_file():
        return None
    try:
        resolved.relative_to(workspace_root)
    except ValueError:
        return None
    metadata = {
        "source": source,
        "summary_path": relative,
        "file_name": Path(relative).name,
    }
    for key in ("meeting_id", "title", "meeting_date", "topic_slug", "project_slug"):
        if key in entry:
            metadata[key] = entry[key]
    return metadata


def _load_meeting_summaries(
    workspace: Path,
    explicit_summaries: list[str],
    explicit_registers: list[str],
    warnings: list[str],
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    register_paths: list[Path] = []
    default_register = workspace / DEFAULT_MEETINGS_REL
    if default_register.is_file():
        register_paths.append(default_register)
    for item in explicit_registers:
        path = Path(item)
        if not path.is_file():
            raise TaskDeskError(
                "explicit meeting register file does not exist",
                error_type="CandidateInputError",
                state="review_required",
            )
        register_paths.append(path)
    for path in register_paths:
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            warnings.append(f"meeting register {path.name} is malformed; skipped")
            continue
        if not isinstance(document, dict) or not isinstance(document.get("meetings"), list):
            warnings.append(f"meeting register {path.name} has an invalid shape; skipped")
            continue
        for entry in document["meetings"]:
            metadata = _meeting_entry_from_register(
                workspace, entry, source="meeting_register"
            )
            if metadata is not None:
                results.append(metadata)
    for item in explicit_summaries:
        path = Path(item)
        if not path.is_file():
            raise TaskDeskError(
                "explicit meeting summary file does not exist",
                error_type="CandidateInputError",
                state="review_required",
            )
        results.append(
            {
                "source": "explicit_meeting_summary",
                "file_name": path.name,
            }
        )
    return results


def preflight_collect(
    workspace: Path,
    *,
    todoist_cache: str | None,
    todoist_scripts_dir: str | None,
    timeout_seconds: int,
    dossier_handoffs: list[str],
    mail_envelopes: list[str],
    meeting_summaries: list[str],
    meeting_registers: list[str],
    runner: AdapterRunner | None = None,
) -> dict[str, Any]:
    workspace = Path(workspace)
    warnings: list[str] = []

    if todoist_cache:
        cache_document = load_cache_document(todoist_cache)
        open_tasks_raw = _validate_todoist_tasks(cache_document["tasks"])
    else:
        scripts_dir = resolve_adapter_scripts_dir(workspace, todoist_scripts_dir)
        open_tasks_raw = run_list_tasks(
            scripts_dir, timeout_seconds=timeout_seconds, runner=runner
        )

    created_state = load_register(
        workspace / REGISTER_REL["created_tasks"], "created_tasks", workspace
    )
    queue_state = load_register(
        workspace / REGISTER_REL["review_queue"], "review_queue", workspace
    )

    predecessors: dict[str, list[Any]] = {
        "queue_entries": [],
        "created_entries": [],
        "legacy_read_only": [],
    }
    if queue_state["state"] == "ok":
        predecessors["queue_entries"] = copy.deepcopy(queue_state["entries"])
    elif queue_state["state"] == "legacy_read_only":
        warnings.append("review-queue register is legacy_read_only/review_required")
        for entry in queue_state["entries"]:
            predecessors["legacy_read_only"].append(
                {
                    "register": "review_queue",
                    "read_only": True,
                    "disposition": "legacy_read_only",
                    "reason": "review_required",
                    "entry": copy.deepcopy(entry),
                }
            )
    elif queue_state["state"] == "missing":
        warnings.append("review-queue register is missing (unknown inventory)")

    if created_state["state"] == "ok":
        predecessors["created_entries"] = copy.deepcopy(created_state["entries"])
    elif created_state["state"] == "legacy_read_only":
        warnings.append("created-tasks register is legacy_read_only/review_required")
        for entry in created_state["entries"]:
            predecessors["legacy_read_only"].append(
                {
                    "register": "created_tasks",
                    "read_only": True,
                    "disposition": "legacy_read_only",
                    "reason": "review_required",
                    "entry": copy.deepcopy(entry),
                }
            )
    elif created_state["state"] == "missing":
        warnings.append("created-tasks register is missing (unknown inventory)")

    routing_info: dict[str, Any] = {}
    for key, rel in (("routing_rules", ROUTING_RULES_REL), ("projects", PROJECTS_REL)):
        path = workspace / rel
        present = path.is_file()
        readable = False
        if present:
            try:
                with path.open("r", encoding="utf-8") as handle:
                    handle.read(1)
                readable = True
            except (OSError, UnicodeDecodeError):
                readable = False
        routing_info[key] = {"present": present, "readable": readable, "path": rel}

    candidates = {
        "dossier_handoffs": _load_dossier_handoffs(
            workspace, dossier_handoffs, warnings
        ),
        "synthesis_handoffs": _load_synthesis_handoffs(workspace, mail_envelopes),
        "meeting_summaries": _load_meeting_summaries(
            workspace, meeting_summaries, meeting_registers, warnings
        ),
    }

    data = {
        "open_tasks": _group_open_tasks(open_tasks_raw),
        "candidates": candidates,
        "predecessors": predecessors,
        "registers": {
            "created_tasks": register_summary(created_state),
            "review_queue": register_summary(queue_state),
        },
        "routing": routing_info,
        "warnings": warnings,
    }
    return success_envelope(
        "task_preflight",
        "collected",
        "task-desk preflight context collected (read-only)",
        data,
    )


# ---------------------------------------------------------------------------
# Reconcile operation
# ---------------------------------------------------------------------------


def _load_local_projects(workspace: Path) -> tuple[list[Any] | None, str]:
    path = workspace / PROJECTS_REL
    if not path.is_file():
        return None, "missing"
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None, "invalid"
    if not isinstance(document, dict) or not isinstance(document.get("projects"), list):
        return None, "invalid"
    return document["projects"], "ok"


def _build_drift(
    local_projects: list[Any] | None,
    *,
    remote_projects: list[Any] | None,
    projects_available: bool,
    remote_sections: list[Any] | None,
    sections_available: bool,
) -> dict[str, Any]:
    drift = {
        "projects": {
            "new": [],
            "renamed": [],
            "missing": [],
            "unavailable": not projects_available,
        },
        "sections": {
            "new": [],
            "renamed": [],
            "missing": [],
            "unavailable": not sections_available,
        },
    }
    local_list = local_projects if isinstance(local_projects, list) else []
    if not projects_available:
        return drift

    local_by_id: dict[str, dict[str, Any]] = {}
    for item in local_list:
        if not isinstance(item, dict):
            continue
        pid = item.get("id", item.get("project_id"))
        if not isinstance(pid, str):
            continue
        local_by_id[pid] = {"id": pid, "name": item.get("name")}
    remote_by_id: dict[str, dict[str, Any]] = {}
    for item in remote_projects or []:
        if not isinstance(item, dict):
            continue
        pid = item.get("id", item.get("project_id"))
        if not isinstance(pid, str):
            continue
        remote_by_id[pid] = {"id": pid, "name": item.get("name")}

    drift["projects"]["new"] = [
        remote_by_id[pid] for pid in sorted(remote_by_id) if pid not in local_by_id
    ]
    drift["projects"]["missing"] = [
        local_by_id[pid] for pid in sorted(local_by_id) if pid not in remote_by_id
    ]
    drift["projects"]["renamed"] = [
        {
            "id": pid,
            "old_name": local_by_id[pid]["name"],
            "new_name": remote_by_id[pid]["name"],
        }
        for pid in sorted(set(local_by_id) & set(remote_by_id))
        if local_by_id[pid]["name"] != remote_by_id[pid]["name"]
    ]
    if not sections_available:
        return drift

    local_sections: dict[str, dict[str, Any]] = {}
    for item in local_list:
        if not isinstance(item, dict):
            continue
        pid = item.get("id", item.get("project_id"))
        sections = item.get("sections")
        if not isinstance(sections, list):
            continue
        for section in sections:
            if not isinstance(section, dict):
                continue
            sid = section.get("id", section.get("section_id"))
            if not isinstance(sid, str):
                continue
            local_sections[sid] = {
                "id": sid,
                "name": section.get("name"),
                "project_id": pid,
            }
    remote_sections_map: dict[str, dict[str, Any]] = {}
    for section in remote_sections or []:
        if not isinstance(section, dict):
            continue
        sid = section.get("id", section.get("section_id"))
        if not isinstance(sid, str):
            continue
        remote_sections_map[sid] = {
            "id": sid,
            "name": section.get("name"),
            "project_id": section.get("project_id"),
        }
    drift["sections"]["new"] = [
        remote_sections_map[sid]
        for sid in sorted(remote_sections_map)
        if sid not in local_sections
    ]
    drift["sections"]["missing"] = [
        local_sections[sid]
        for sid in sorted(local_sections)
        if sid not in remote_sections_map
    ]
    drift["sections"]["renamed"] = [
        {
            "id": sid,
            "old_name": local_sections[sid]["name"],
            "new_name": remote_sections_map[sid]["name"],
            "project_id": remote_sections_map[sid].get("project_id")
            or local_sections[sid].get("project_id"),
        }
        for sid in sorted(set(local_sections) & set(remote_sections_map))
        if local_sections[sid]["name"] != remote_sections_map[sid]["name"]
    ]
    return drift


def _load_live_projects(
    scripts_dir: Path,
    *,
    timeout_seconds: int,
    runner: AdapterRunner | None,
) -> tuple[list[Any] | None, bool]:
    script = scripts_dir / "list_projects.py"
    if not script.is_file():
        return None, False
    try:
        completed = _invoke_adapter(
            script, ["--json"], timeout_seconds=timeout_seconds, runner=runner
        )
    except (subprocess.TimeoutExpired, OSError):
        return None, False
    try:
        if completed.returncode != 0:
            return None, False
        payload = json.loads(completed.stdout or "")
    except json.JSONDecodeError:
        return None, False
    if not isinstance(payload, dict) or payload.get("success") is not True:
        return None, False
    data = payload.get("data")
    if not isinstance(data, dict) or not isinstance(data.get("projects"), list):
        return None, False
    return data["projects"], True


def reconcile_registers(
    workspace: Path,
    *,
    todoist_cache: str | None,
    todoist_scripts_dir: str | None,
    timeout_seconds: int,
    dry_run: bool,
    workspace_lock_root: str | None,
    lease_id: str | None,
    conversation_id: str | None,
    runner: AdapterRunner | None = None,
) -> dict[str, Any]:
    workspace = Path(workspace)
    warnings: list[str] = []

    if todoist_cache:
        cache_document = load_cache_document(todoist_cache)
        tasks = _validate_todoist_tasks(cache_document["tasks"])
        projects_available = isinstance(cache_document.get("projects"), list)
        remote_projects = cache_document.get("projects") if projects_available else None
        sections_available = isinstance(cache_document.get("sections"), list)
        remote_sections = cache_document.get("sections") if sections_available else None
    else:
        scripts_dir = resolve_adapter_scripts_dir(workspace, todoist_scripts_dir)
        tasks = run_list_tasks(
            scripts_dir, timeout_seconds=timeout_seconds, runner=runner
        )
        remote_projects, projects_available = _load_live_projects(
            scripts_dir, timeout_seconds=timeout_seconds, runner=runner
        )
        # Live section listing is a documented todoist-api follow-up; never guessed.
        remote_sections = None
        sections_available = False

    created_state = load_register(
        workspace / REGISTER_REL["created_tasks"], "created_tasks", workspace
    )
    queue_state = load_register(
        workspace / REGISTER_REL["review_queue"], "review_queue", workspace
    )

    timestamp = now_utc()
    planned: list[dict[str, Any]] = []
    changed = False
    if created_state["state"] == "ok":
        active_ids = {task["id"] for task in tasks}
        for entry in created_state["entries"]:
            effective_status = entry.get("status")
            is_open = effective_status is None or effective_status == "open"
            if not is_open:
                continue
            task_id = entry["external_ref"]["task_id"]
            if task_id in active_ids:
                continue
            planned.append(
                {
                    "action_id": entry["action_id"],
                    "task_id": task_id,
                    "status": "closed",
                }
            )
            changed = True
            if not dry_run:
                entry["status"] = "closed"
                entry["closed_at"] = timestamp
                entry["updated_at"] = timestamp
    elif created_state["state"] == "legacy_read_only":
        warnings.append("created-tasks register is legacy_read_only/review_required")
    elif created_state["state"] == "missing":
        warnings.append("created-tasks register is missing")

    if queue_state["state"] == "legacy_read_only":
        warnings.append("review-queue register is legacy_read_only/review_required")
    elif queue_state["state"] == "missing":
        warnings.append("review-queue register is missing")

    if changed and not dry_run:
        if queue_state["state"] != "ok":
            raise TaskDeskError(
                "review-queue register is not a validated v2 register; reconcile "
                "refuses to write created-tasks",
                error_type="RegisterValidationError",
                state="review_required",
            )
        verify_workspace_lock(
            workspace,
            explicit_root=workspace_lock_root,
            lease_id=lease_id,
            conversation_id=conversation_id,
        )
        created_document = created_state["document"]
        created_document["updated_at"] = timestamp
        try:
            atomic_write_json(
                workspace / REGISTER_REL["created_tasks"], created_document
            )
        except OSError as exc:
            raise TaskDeskError(
                f"created-tasks register could not be written: {exc}",
                error_type="RegisterWriteError",
                state="review_required",
            ) from exc

    local_projects, local_state = _load_local_projects(workspace)
    if local_state != "ok":
        warnings.append("local projects.json is missing or invalid; drift not authoritative")

    drift = _build_drift(
        local_projects,
        remote_projects=remote_projects,
        projects_available=projects_available,
        remote_sections=remote_sections,
        sections_available=sections_available,
    )

    data: dict[str, Any] = {
        "registers": {
            "created_tasks": register_summary(created_state),
            "review_queue": register_summary(queue_state),
        },
        "closed": [] if dry_run else planned,
        "drift": drift,
        "dry_run": bool(dry_run),
        "warnings": warnings,
    }
    if dry_run:
        data["planned_closures"] = planned
    return success_envelope(
        "task_reconcile",
        "completed",
        "task-desk registers reconciled" if not dry_run else "task-desk reconcile dry-run report",
        data,
    )

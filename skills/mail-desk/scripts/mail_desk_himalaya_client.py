#!/usr/bin/env python3
"""Deterministic Himalaya client and JSON batch wrapper for mail-desk.

Executes direct Himalaya IMAP operations with automatic TLS retry,
transient error recovery, structured JSON envelopes, and JSON manifest approval.

Usage:
    # Via JSON input file (auto-deleted on success):
    python3 scripts/mail_desk_himalaya_client.py --input data/mail-desk/himalaya-op.json

    # Via direct CLI commands:
    python3 scripts/mail_desk_himalaya_client.py list-folders --json
    python3 scripts/mail_desk_himalaya_client.py list-envelopes -f INBOX -s 20 --json
    python3 scripts/mail_desk_himalaya_client.py read -f INBOX 7195 --json
    python3 scripts/mail_desk_himalaya_client.py copy -f INBOX -t "Projekte/USAGE-NG" 7195 --json
    python3 scripts/mail_desk_himalaya_client.py move -f INBOX -t "Projekte/USAGE-NG" 7195 --json
    python3 scripts/mail_desk_himalaya_client.py delete -f INBOX 7195 --json
    python3 scripts/mail_desk_himalaya_client.py search -q "USAGE-NG" --json

    # Ungesendete Entwürfe (standalone, kein Approval-Gate, kein SMTP):
    python3 scripts/mail_desk_himalaya_client.py save-draft -t a@example.org -s "Betreff" -b "Text" --json
    python3 scripts/mail_desk_himalaya_client.py delete-draft 41 -f "Drafts" --json
    python3 scripts/mail_desk_himalaya_client.py replace-draft 41 -t a@example.org -s "Betreff" -b "Text" --json

Note:
    MIME attachment inspection is strictly audited and executed exclusively via JSON
    manifest (--input), ensuring verified account binding, drift checks, and policy
    enforcement. The direct operative CLI subcommand for attachment inspection is
    deliberately disabled to prevent unverified or unbound attachment operations.
"""

from __future__ import annotations

import argparse
import email
import email.policy
import json
from pathlib import Path
import sys
from typing import Any

from core.envelope import build_error, build_success, emit_json
from core.common import (
    get_iso_week_folder,
    normalize_envelope_message_id,
    normalize_message_id,
    resolve_data_dir,
)
from core import diagnostics
from core import drafts
from core.attachments import (
    AccountDriftError,
    AttachmentDriftError,
    MessageIdDriftError,
    bind_attachment_candidate,
    inspect_mime_tree,
    verify_attachment_drift,
)
from core.himalaya import (
    DEFAULT_SEARCH_OVERALL_DEADLINE_SECONDS,
    PROFILE_V3,
    HimalayaInvocationError,
    collect_v3_envelope_pages,
    decode_v3_envelope_output,
    decode_v3_mailbox_output,
    fetch_raw_message_eml,
    get_single_email_details,
    profile_of,
    resolve_himalaya_backend_type,
    resolve_himalaya_profile_or_none,
    run_himalaya,
    search_mailbox,
    validate_v3_max_pages,
    verify_in_target_folder,
)
from core.himalaya_profile import MOVE_UNSUPPORTED_REASON


ACTION = "himalaya_client"

#: Bounded read caps for the diagnostic request/review files (ported from the
#: existing JSON-manifest discipline); a review receipt is tiny and security
#: critical, a request may carry a draft body.
MAX_DIAGNOSTIC_REQUEST_BYTES = 2 * 1024 * 1024
MAX_DIAGNOSTIC_RECEIPT_BYTES = 16 * 1024


def _reject_nonfinite_constant(name: str) -> Any:
    raise ValueError("non-finite JSON constant is not allowed")


def _reject_duplicate_keys(pairs: Any) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key is not allowed")
        result[key] = value
    return result


def _strict_json(text: str) -> Any:
    return json.loads(
        text,
        object_pairs_hook=_reject_duplicate_keys,
        parse_constant=_reject_nonfinite_constant,
    )


def _bounded_reason(exc: Exception) -> str:
    return str(exc)[:1000]


def _emit_error(
    operation: str,
    message: str,
    exc: Exception | None = None,
    *,
    state: str = "Failed",
    data: dict[str, Any] | None = None,
    error_type: str | None = None,
) -> None:
    emit_json(
        build_error(
            ACTION,
            message,
            {"operation": operation, **(data or {})},
            state=state,
            error_type=error_type or (type(exc).__name__ if exc else "HimalayaClientError"),
            error_details={"reason": _bounded_reason(exc)} if exc else None,
        )
    )


def _machine_arguments(argv: list[str]) -> bool:
    """Whether parser errors must use the JSON machine contract."""
    return any(
        argument == "--json"
        or argument == "--input"
        or argument.startswith("--input=")
        or argument == "-i"
        or (argument.startswith("-i") and len(argument) > 2)
        for argument in argv
    )


def _add_lease_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--lease-id", type=str, default=None, help="Workspace lock lease ID (attachment / Raw-EML mode).")
    parser.add_argument(
        "--conversation-id", type=str, default=None, help="Workspace lock conversation ID (attachment / Raw-EML mode)."
    )


def _add_attachment_arguments(parser: argparse.ArgumentParser, *, replace: bool) -> None:
    """Attachment flags of ``save-draft`` / ``replace-draft`` (plain text and local zone files only)."""
    parser.add_argument(
        "--attach",
        action="append",
        default=None,
        metavar="PATH",
        help="Attach one regular file named by a workspace-relative path inside memory/references, "
        "memory/evidence, memory/cloud or data (repeatable, at most 5, 3 MiB each, 10 MiB message).",
    )
    _add_lease_arguments(parser)
    if replace:
        parser.add_argument(
            "--drop-attachments",
            action="store_true",
            help="Replace with NO attachments, knowingly (excludes --attach). Without --attach / "
            "--drop-attachments an old draft that has attachments is never replaced.",
        )
        parser.add_argument(
            "--old-message-id",
            type=str,
            default=None,
            help="Message-ID of the draft being replaced (required with --attach / --drop-attachments).",
        )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    common_parent = argparse.ArgumentParser(add_help=False)
    common_parent.add_argument(
        "--account",
        "-a",
        type=str,
        default=argparse.SUPPRESS,
        help="Himalaya account name (optional).",
    )
    common_parent.add_argument(
        "--json",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Output in standard JSON envelope format.",
    )

    parser = argparse.ArgumentParser(
        description="Unified deterministic Himalaya IMAP client and JSON wrapper.",
        parents=[common_parent],
    )
    parser.add_argument(
        "--input",
        "-i",
        type=str,
        default=None,
        help="Path to JSON operation manifest (executes manifest and deletes file on success).",
    )

    subparsers = parser.add_subparsers(dest="subcommand", help="Direct operation subcommands")

    # list-folders
    subparsers.add_parser("list-folders", parents=[common_parent], help="List all available IMAP mailbox folders.")

    # create-mailbox / ensure-mailbox
    p_create_mb = subparsers.add_parser(
        "create-mailbox",
        aliases=["ensure-mailbox"],
        parents=[common_parent],
        help="Create an IMAP mailbox hierarchy idempotently.",
    )
    p_create_mb.add_argument("mailbox", type=str, help="Mailbox path to create (e.g. Projects/2026/Alpha).")
    p_create_mb.add_argument(
        "--delimiter",
        type=str,
        default=None,
        help="Optional hierarchy delimiter override (defaults to folder delimiter or '/').",
    )

    # list-envelopes
    p_env = subparsers.add_parser("list-envelopes", parents=[common_parent], help="List envelope summaries from a folder.")
    p_env.add_argument("-f", "--folder", type=str, default="INBOX", help="IMAP folder name.")
    p_env.add_argument("-s", "--page-size", type=int, default=50, help="Number of envelopes to fetch.")
    p_env.add_argument("-q", "--query", type=str, default=None, help="Optional search filter.")

    # read
    p_read = subparsers.add_parser("read", parents=[common_parent], help="Read message headers and body preview.")
    p_read.add_argument("envelope_id", type=str, help="Envelope ID to read.")
    p_read.add_argument("-f", "--folder", type=str, default="INBOX", help="IMAP folder name.")
    p_read.add_argument("--preview-lines", type=int, default=50, help="Body preview line limit.")

    # copy
    p_copy = subparsers.add_parser("copy", parents=[common_parent], help="Copy a message from source to target folder.")
    p_copy.add_argument("envelope_id", type=str, help="Envelope ID in source folder.")
    p_copy.add_argument("-f", "--source-folder", type=str, default="INBOX", help="Source folder.")
    p_copy.add_argument("-t", "--target-folder", type=str, required=True, help="Target folder.")

    # move
    p_move = subparsers.add_parser("move", parents=[common_parent], help="Copy and delete (move) a message with verification.")
    p_move.add_argument("envelope_id", type=str, help="Envelope ID in source folder.")
    p_move.add_argument("-f", "--source-folder", type=str, default="INBOX", help="Source folder.")
    p_move.add_argument("-t", "--target-folder", type=str, required=True, help="Target folder.")

    # delete
    p_del = subparsers.add_parser("delete", parents=[common_parent], help="Delete a message from a folder.")
    p_del.add_argument("envelope_id", type=str, help="Envelope ID to delete.")
    p_del.add_argument("-f", "--folder", type=str, default="INBOX", help="IMAP folder name.")

    # search
    p_search = subparsers.add_parser("search", parents=[common_parent], help="Search messages across folders.")
    p_search.add_argument("-q", "--query", type=str, default="", help="Text search query.")
    p_search.add_argument("-m", "--message-id", type=str, default=None, help="Specific Message-ID.")
    p_search.add_argument("-f", "--folders", nargs="*", default=None, help="Folders to search in.")

    # save-draft (IMAP draft creation, unsent; no approval gate, no SMTP)
    p_save_draft = subparsers.add_parser(
        "save-draft",
        parents=[common_parent],
        help="Append a new unsent draft into the Drafts folder.",
    )
    p_save_draft.add_argument("-t", "--to", type=str, required=True, help="Recipient address(es).")
    p_save_draft.add_argument("-s", "--subject", type=str, required=True, help="Draft subject.")
    p_save_draft.add_argument("-b", "--body", type=str, default="", help="Draft body text.")
    p_save_draft.add_argument("--cc", type=str, default=None, help="Optional Cc recipients.")
    p_save_draft.add_argument("--bcc", type=str, default=None, help="Optional Bcc recipients.")
    p_save_draft.add_argument(
        "--in-reply-to", dest="in_reply_to", type=str, default=None,
        help="Exact Message-ID of the message this draft replies to.",
    )
    p_save_draft.add_argument(
        "--references", type=str, default=None,
        help="Whitespace-separated Message-ID chain for the References header.",
    )
    p_save_draft.add_argument(
        "--allow-unthreaded", dest="allow_unthreaded", action="store_true",
        help="Explicit override for a Re:/AW: Subject draft without threading headers.",
    )
    p_save_draft.add_argument(
        "--idempotency-key", dest="idempotency_key", type=str, default=None,
        help="Optional idempotency key: a safe retry reuses the verified draft; conflicts fail closed.",
    )
    p_save_draft.add_argument(
        "-f",
        "--folder",
        type=str,
        default=None,
        help="Drafts folder (default: resolved dynamically from the mailbox).",
    )
    _add_attachment_arguments(p_save_draft, replace=False)

    # save-reply-draft (derive To/Cc/Subject/threading from a source envelope)
    p_save_reply = subparsers.add_parser(
        "save-reply-draft",
        parents=[common_parent],
        help="Compose and append a reply draft derived from a source envelope.",
    )
    p_save_reply.add_argument(
        "--source", type=str, required=True, metavar="FOLDER/ID",
        help="Source envelope as '<folder>/<envelope-id>' (hierarchical folder via rsplit).",
    )
    p_save_reply.add_argument("-b", "--body", type=str, default="", help="New reply text (on top).")
    p_save_reply.add_argument("--cc", type=str, default=None, help="Optional explicit Cc override.")
    p_save_reply.add_argument("--bcc", type=str, default=None, help="Optional Bcc recipients.")
    p_save_reply.add_argument(
        "--idempotency-key", dest="idempotency_key", type=str, default=None,
        help="Optional idempotency key: a safe retry reuses the verified draft; conflicts fail closed.",
    )
    p_save_reply.add_argument(
        "-f", "--folder", type=str, default=None,
        help="Target Drafts folder (default: resolved dynamically from the mailbox).",
    )
    _add_attachment_arguments(p_save_reply, replace=False)

    # save-forward-draft (Weitergeleitete Nachricht block, no In-Reply-To)
    p_save_forward = subparsers.add_parser(
        "save-forward-draft",
        parents=[common_parent],
        help="Compose and append a forward draft derived from a source envelope.",
    )
    p_save_forward.add_argument(
        "--source", type=str, required=True, metavar="FOLDER/ID",
        help="Source envelope as '<folder>/<envelope-id>' (hierarchical folder via rsplit).",
    )
    p_save_forward.add_argument("-t", "--to", type=str, required=True, help="Forward recipient address(es).")
    p_save_forward.add_argument("-b", "--body", type=str, default="", help="New forward text (on top).")
    p_save_forward.add_argument("--cc", type=str, default=None, help="Optional Cc recipients.")
    p_save_forward.add_argument("--bcc", type=str, default=None, help="Optional Bcc recipients.")
    p_save_forward.add_argument(
        "--idempotency-key", dest="idempotency_key", type=str, default=None,
        help="Optional idempotency key: a safe retry reuses the verified draft; conflicts fail closed.",
    )
    p_save_forward.add_argument(
        "-f", "--folder", type=str, default=None,
        help="Target Drafts folder (default: resolved dynamically from the mailbox).",
    )
    _add_attachment_arguments(p_save_forward, replace=False)

    # validate-raw-draft (pure dry-run using the existing raw-EML validator)
    p_validate_raw = subparsers.add_parser(
        "validate-raw-draft",
        parents=[common_parent],
        help="Dry-run validate one workspace zone .eml; zero mailbox or journal writes.",
    )
    p_validate_raw.add_argument(
        "--eml", type=str, required=True, metavar="PATH",
        help="Workspace-relative path of one regular *.eml inside the four data zones.",
    )

    # list-drafts (read-only verified draft list with attachment inventory)
    p_list_drafts = subparsers.add_parser(
        "list-drafts",
        parents=[common_parent],
        help="List drafts read-only with attachment inventory (filename, MIME, SHA-256).",
    )
    p_list_drafts.add_argument(
        "-f", "--folder", type=str, default=None,
        help="Drafts folder (default: resolved dynamically from the mailbox).",
    )

    # save-raw-draft (Raw-EML import, issue #18: one prepared .eml through the same verified stdin APPEND)
    p_save_raw = subparsers.add_parser(
        "save-raw-draft",
        parents=[common_parent],
        help="Append one prepared .eml (workspace zone file) as an unsent draft; no composition flags.",
    )
    p_save_raw.add_argument(
        "--eml",
        type=str,
        required=True,
        metavar="PATH",
        help="Workspace-relative path of one regular *.eml inside memory/references, memory/evidence, "
        "memory/cloud or data (max 10 MiB, text + up to 5 base64 attachments of 3 MiB each).",
    )
    p_save_raw.add_argument(
        "-f",
        "--folder",
        type=str,
        default=None,
        help="Drafts folder (default: resolved dynamically from the mailbox).",
    )
    _add_lease_arguments(p_save_raw)

    # delete-draft (\Deleted + EXPUNGE, never a UID MOVE)
    p_delete_draft = subparsers.add_parser(
        "delete-draft",
        parents=[common_parent],
        help="Delete a draft via \\Deleted + EXPUNGE (no UID MOVE).",
    )
    p_delete_draft.add_argument("envelope_id", type=str, help="Envelope ID of the draft.")
    p_delete_draft.add_argument(
        "-f",
        "--folder",
        type=str,
        default=None,
        help="Drafts folder (default: resolved dynamically from the mailbox).",
    )

    # replace-draft (append the new draft first, then delete the old one)
    p_replace_draft = subparsers.add_parser(
        "replace-draft",
        parents=[common_parent],
        help="Replace a draft: append the new draft, then delete the old one.",
    )
    p_replace_draft.add_argument("envelope_id", type=str, help="Envelope ID of the draft to replace.")
    p_replace_draft.add_argument("-t", "--to", type=str, required=True, help="Recipient address(es).")
    p_replace_draft.add_argument("-s", "--subject", type=str, required=True, help="Draft subject.")
    p_replace_draft.add_argument("-b", "--body", type=str, default="", help="Draft body text.")
    p_replace_draft.add_argument("--cc", type=str, default=None, help="Optional Cc recipients.")
    p_replace_draft.add_argument(
        "-f",
        "--folder",
        type=str,
        default=None,
        help="Drafts folder (default: resolved dynamically from the mailbox).",
    )
    _add_attachment_arguments(p_replace_draft, replace=True)

    # diagnose-draft (issue #19: bounded, opt-in, diagnosis-only save_draft)
    p_diagnose = subparsers.add_parser(
        "diagnose-draft",
        parents=[common_parent],
        help="Bounded, opt-in, diagnosis-only draft APPEND with reviewed trace capture.",
    )
    p_diagnose.add_argument(
        "--request",
        type=str,
        required=True,
        help="Path to the canonical diagnostic request JSON (closed schema).",
    )
    p_diagnose.add_argument(
        "--review",
        type=str,
        required=True,
        help="Path to the separate reviewed operator receipt JSON (hash-bound to the request).",
    )
    p_diagnose.add_argument(
        "--opt-in",
        action="store_true",
        help="Explicit opt-in for the bounded diagnostic run (default off).",
    )
    p_diagnose.add_argument(
        "--data-dir",
        type=str,
        default=None,
        help="Workspace-local data/mail-desk directory (optional; default is resolved).",
    )

    args = parser.parse_args(argv)
    if not hasattr(args, "account"):
        args.account = None
    if not hasattr(args, "json"):
        args.json = False
    if getattr(args, "drop_attachments", False) and getattr(args, "attach", None):
        parser.error("--drop-attachments and --attach exclude each other.")
    return args


# ==============================================================================
# Direct Operations
# ==============================================================================

def op_list_folders(account: str | None = None) -> list[dict[str, Any]]:
    out = run_himalaya(["folder", "list", "-o", "json"], account=account)
    if profile_of(out) == PROFILE_V3:
        # v3 answers the documented ``{mailboxes, errors}`` envelope; the
        # adapter returns the mailbox objects (name, role, totals).
        return decode_v3_mailbox_output(out)
    if "[" in out:
        out = out[out.find("["):]
    return json.loads(out)


def _resolve_mailbox_delimiter(folders: list[dict[str, Any]], explicit: str | None) -> str:
    if explicit is not None:
        return explicit
    for entry in folders:
        if not isinstance(entry, dict):
            continue
        for key in ("delim", "delimiter"):
            val = entry.get(key)
            if isinstance(val, str) and len(val) == 1 and not val.isspace() and ord(val) >= 32 and val != "\x7f":
                return val
    return "/"


def op_create_mailbox(
    mailbox_path: str,
    account: str | None = None,
    delimiter: str | None = None,
) -> dict[str, Any]:
    """Idempotently create an IMAP mailbox hierarchy for v3 (--parent) or v1."""
    if not isinstance(mailbox_path, str) or not mailbox_path.strip():
        raise ValueError("mailbox_path must be a non-empty string.")
    if any(ch in mailbox_path for ch in ("\r", "\n", "\x00")):
        raise ValueError("mailbox_path must not contain control characters.")
    if delimiter is not None:
        if (
            not isinstance(delimiter, str)
            or len(delimiter) != 1
            or delimiter.isspace()
            or ord(delimiter) < 32
            or delimiter == "\x7f"
        ):
            raise ValueError("delimiter must be a single non-whitespace, non-control character.")

    raw = run_himalaya(["folder", "list", "-o", "json"], account=account)
    detected_profile = profile_of(raw)
    if detected_profile == PROFILE_V3:
        is_v3 = True
    elif detected_profile is None and raw.lstrip().startswith("{"):
        parsed_probe = json.loads(raw)
        is_v3 = isinstance(parsed_probe, dict) and "mailboxes" in parsed_probe
    else:
        is_v3 = False

    if is_v3:
        folders = decode_v3_mailbox_output(raw)
    else:
        raw_slice = raw[raw.find("["):] if "[" in raw else raw
        folders = json.loads(raw_slice)

    delim = _resolve_mailbox_delimiter(folders, delimiter)
    segments = mailbox_path.split(delim)
    if any(not seg or not seg.strip() for seg in segments):
        raise ValueError(f"Invalid mailbox_path '{mailbox_path}': empty or whitespace-only segment.")
    if is_v3 and delim != "/" and any("/" in seg for seg in segments):
        raise ValueError(
            f"Invalid mailbox_path '{mailbox_path}': Himalaya v3 forbids '/' inside a segment when delim='{delim}'."
        )

    levels = [delim.join(segments[: idx + 1]) for idx in range(len(segments))]
    existing_names = {
        entry["name"]
        for entry in folders
        if isinstance(entry, dict) and isinstance(entry.get("name"), str)
    }

    created: list[str] = []
    already_existing: list[str] = []
    for idx, prefix in enumerate(levels):
        if prefix in existing_names:
            already_existing.append(prefix)
            continue
        if is_v3:
            if idx == 0:
                cmd = ["folder", "create", segments[0]]
            else:
                cmd = ["folder", "create", "--parent", levels[idx - 1], segments[idx]]
        else:
            cmd = ["folder", "create", prefix]
        run_himalaya(cmd, account=account, max_retries=1)
        created.append(prefix)
        existing_names.add(prefix)

    return {
        "mailbox": mailbox_path,
        "delimiter": delim,
        "profile": "v3" if is_v3 else "v1",
        "levels": levels,
        "created": created,
        "already_existing": already_existing,
        "created_count": len(created),
        "already_existing_count": len(already_existing),
        "account": account,
    }


def _envelope_list_identity(entry: dict[str, Any]) -> str | int | None:
    """Return the raw envelope id used only to group duplicate list entries.

    The JSON value is kept verbatim; a missing or non-scalar id leaves the
    entry ungrouped, so it never participates in duplicate resolution.
    """
    raw = entry.get("id")
    if isinstance(raw, bool) or not isinstance(raw, (str, int)):
        return None
    return raw


def _envelopes_with_normalized_message_ids(payload: Any) -> Any:
    """Add a normalized ``message_id`` to envelope-list entries that carry one.

    Additive and non-destructive (issue #103): only a list root is considered;
    every other root and every non-dict entry passes through unchanged, and an
    entry without a usable value keeps its identity.  A new or corrected
    ``message_id`` is written into a shallow copy, so the parsed source objects
    are never mutated and the 1.2.0 output (no such field) stays byte-identical,
    key order included.  Duplicate envelope ids keep the value only when every
    occurrence carries the identical usable value; any unusable occurrence or a
    conflict drops it from all occurrences.
    """
    if not isinstance(payload, list):
        return payload
    duplicate_values: dict[str | int, set[str]] = {}
    unusable_identities: set[str | int] = set()
    for entry in payload:
        if not isinstance(entry, dict):
            continue
        identity = _envelope_list_identity(entry)
        value = normalize_envelope_message_id(entry)
        if value is None:
            if identity is not None:
                unusable_identities.add(identity)
            continue
        if identity is not None:
            duplicate_values.setdefault(identity, set()).add(value)
    transformed: list[Any] = []
    changed = False
    for entry in payload:
        if not isinstance(entry, dict):
            transformed.append(entry)
            continue
        value = normalize_envelope_message_id(entry)
        identity = _envelope_list_identity(entry)
        if value is not None and identity is not None:
            if identity in unusable_identities or len(duplicate_values[identity]) > 1:
                value = None
        if value is None:
            transformed.append(entry)
            continue
        updated = dict(entry)
        updated["message_id"] = value
        if updated == entry:
            transformed.append(entry)
            continue
        transformed.append(updated)
        changed = True
    return transformed if changed else payload


def op_list_envelopes(
    folder: str = "INBOX",
    page_size: int = 50,
    query: str | None = None,
    account: str | None = None,
    max_pages: int = 1,
) -> list[dict[str, Any]]:
    validate_v3_max_pages(max_pages)
    cmd = ["-o", "json", "envelope", "list", "-f", folder, "-s", str(page_size)]
    if query:
        cmd.extend(["subject", query])
    out = run_himalaya(cmd, account=account)
    if profile_of(out) == PROFILE_V3:
        # Exactly one page by default: ``page_size`` is that page's size, and
        # ``nextPage`` is followed only through an explicit ``max_pages`` bound.
        entries, next_page = decode_v3_envelope_output(out)
        return collect_v3_envelope_pages(
            entries,
            next_page,
            lambda token: run_himalaya(cmd + ["--page-token", token], account=account),
            max_pages=max_pages,
        )
    if "[" in out:
        out = out[out.find("["):]
    return _envelopes_with_normalized_message_ids(json.loads(out))


def op_read_message(
    envelope_id: str,
    folder: str = "INBOX",
    preview_lines: int = 50,
    account: str | None = None,
) -> dict[str, Any]:
    result = get_single_email_details(
        env_id=envelope_id,
        folder=folder,
        account=account,
        preview_lines=preview_lines,
    )
    if result.get("error"):
        raise RuntimeError(str(result["error"]))
    return result


def op_copy_message(
    envelope_id: str,
    source_folder: str,
    target_folder: str,
    account: str | None = None,
) -> dict[str, Any]:
    # 1. Fetch message details before copy
    details = get_single_email_details(envelope_id, folder=source_folder, account=account)
    mid = details.get("message_id")
    subj = details.get("subject", "")

    # 2. Check if already in target folder
    new_id = None
    if mid:
        new_id = verify_in_target_folder(target_folder, mid, subject=subj, account=account)

    if not new_id:
        run_himalaya(["message", "copy", target_folder, str(envelope_id), "-f", source_folder], account=account)
        if mid:
            new_id = verify_in_target_folder(target_folder, mid, subject=subj, account=account)

    return {
        "source_folder": source_folder,
        "target_folder": target_folder,
        "source_envelope_id": str(envelope_id),
        "target_envelope_id": str(new_id) if new_id else None,
        "message_id": mid,
        "subject": subj,
        "verified": bool(new_id),
    }


def op_move_message(
    envelope_id: str,
    source_folder: str,
    target_folder: str,
    account: str | None = None,
) -> dict[str, Any]:
    """Move one message, natively under v3 and copy -> verify -> delete under v1.

    Under the resolved v3 profile the move is the native ``message move``
    (``-f <source> -t <target> <id>``); the target presence is proven through the
    existing Message-ID/Subject verification.  A v3 failure propagates: the
    adapter never falls back to copy+delete there, because v3 ``copy`` is only
    ``partial`` on Gmail/JMAP backends and a copy+delete could remove the target
    copy as well.  Without a native move the byte-identical v1 trip stays
    ``message copy`` -> verify -> ``message delete`` — except on a Gmail/JMAP
    account, where the emulation fails closed with ``himalaya_move_unsupported``
    before any mailbox command.  Any other or unprovable backend keeps the v1
    trip, because it is not a proven partial-copy backend.
    """
    profile = resolve_himalaya_profile_or_none()
    if profile is not None and getattr(profile, "name", None) == PROFILE_V3:
        return _op_move_message_native(
            envelope_id=envelope_id,
            source_folder=source_folder,
            target_folder=target_folder,
            account=account,
        )

    backend = resolve_himalaya_backend_type(account)
    if backend in ("gmail", "jmap"):
        raise HimalayaInvocationError(
            MOVE_UNSUPPORTED_REASON,
            "The v1 copy+delete move emulation is disabled for Gmail/JMAP because "
            "copy is only partial there; no mailbox command was sent.",
        )

    copy_res = op_copy_message(
        envelope_id=envelope_id,
        source_folder=source_folder,
        target_folder=target_folder,
        account=account,
    )

    if copy_res.get("verified") or copy_res.get("target_envelope_id"):
        # Resolve live source envelope id to prevent shift errors
        mid = copy_res.get("message_id")
        subj = copy_res.get("subject", "")
        live_src_id = None
        if mid:
            live_src_id = verify_in_target_folder(source_folder, mid, subject=subj, account=account)
        del_id = live_src_id or str(envelope_id)

        try:
            run_himalaya(["message", "delete", del_id, "-f", source_folder], account=account)
            copy_res["deleted_from_source"] = True
        except Exception as e:
            copy_res["deleted_from_source"] = False
            copy_res["delete_error"] = str(e)
    else:
        copy_res["deleted_from_source"] = False
        copy_res["delete_error"] = "Verification in target folder failed; aborting delete from source."

    copy_res["move_mode"] = "copy_delete"
    return copy_res


def _op_move_message_native(
    envelope_id: str,
    source_folder: str,
    target_folder: str,
    account: str | None = None,
) -> dict[str, Any]:
    """Move one envelope with the native v3 ``message move`` and verify the target.

    The v3 profile is resolved by the caller through the existing bounded
    ``--version`` lookup, so no extra mailbox probe runs here.  One
    ``message read --raw`` supplies the authoritative identity: the raw RFC-822
    message carries the exact Message-ID spelling and subject, which
    ``get_single_email_details`` maps onto the existing detail fields.  The
    verification reuses ``verify_in_target_folder``.  No ``message copy``/
    ``message delete`` is sent: a v3 move failure propagates unchanged and the
    verification never runs after a failed move.  Without an authoritative
    Message-ID the move is refused (``himalaya_move_unverified``) before any
    mailbox write, because the target could not be proven.
    """
    raw_eml = fetch_raw_message_eml(envelope_id, folder=source_folder, account=account)
    details = get_single_email_details(
        envelope_id,
        folder=source_folder,
        account=account,
        raw_eml=raw_eml,
    )
    reported_id = str(details.get("raw_message_id") or details.get("message_id") or "").strip()
    if reported_id.startswith("<") and reported_id.endswith(">"):
        reported_id = reported_id[1:-1].strip()
    mid = reported_id or None
    subj = details.get("subject", "")

    if mid is None:
        # No authoritative Message-ID means the target cannot be proven; the move
        # is therefore never sent (fail closed before any mailbox write).
        raise HimalayaInvocationError(
            "himalaya_move_unverified",
            "The message has no authoritative Message-ID; no move was sent.",
        )

    run_himalaya(
        ["message", "move", target_folder, str(envelope_id), "-f", source_folder],
        account=account,
    )
    new_id = verify_in_target_folder(target_folder, mid, subject=subj, account=account)

    return {
        "source_folder": source_folder,
        "target_folder": target_folder,
        "source_envelope_id": str(envelope_id),
        "target_envelope_id": str(new_id) if new_id else None,
        "message_id": mid,
        "subject": subj,
        "verified": bool(new_id),
        "move_mode": "native",
    }


def op_delete_message(
    envelope_id: str,
    folder: str = "INBOX",
    account: str | None = None,
) -> dict[str, Any]:
    """Delete one message; ``deleted: true`` means "left the source folder".

    ``message delete`` moves a message from a non-trash folder to the resolved
    trash folder, so for a **non-trash** source ``deleted: true`` means "moved to
    Trash".  Called with ``-f Trash`` (or the account's trash folder) the same
    command is **permanent**, because ``message delete`` inside the trash folder
    is final.  The result keeps its established shape; no disposition field is
    added.
    """
    run_himalaya(["message", "delete", str(envelope_id), "-f", folder], account=account)
    return {
        "folder": folder,
        "envelope_id": str(envelope_id),
        "deleted": True,
    }


def op_search(
    query: str = "",
    message_id: str | None = None,
    folders: list[str] | None = None,
    account: str | None = None,
    overall_deadline_seconds: float | None = DEFAULT_SEARCH_OVERALL_DEADLINE_SECONDS,
) -> list[dict[str, Any]]:
    """Search mailbox folders under a bounded overall client deadline.

    ``overall_deadline_seconds`` defaults to the bounded client sweep budget and
    is forwarded to ``search_mailbox``; ``None`` disables the overall budget.  An
    invalid forwarded value (non-finite, non-positive or non-numeric) fails
    closed inside ``search_mailbox`` with a bounded ``ValueError`` before any
    mailbox command, so a manifest cannot silently disable the sweep bound.
    """
    mids = [message_id] if message_id else None
    return search_mailbox(
        query=query,
        message_ids=mids,
        folders=folders,
        account=account,
        overall_deadline_seconds=overall_deadline_seconds,
    )


# ==============================================================================
# Draft Operations (standalone: save / delete / replace; unsent, no SMTP)
# ==============================================================================

def _active_draft_journal(
    journal: "drafts.DraftJournal | None",
    data_dir: Path | None,
) -> "drafts.DraftJournal":
    """Return the supplied journal or create a workspace-scoped default one."""
    if journal is not None:
        return journal
    base = Path(data_dir) if data_dir is not None else resolve_data_dir()
    return drafts.DraftJournal(base, "drafts-" + get_iso_week_folder())


def _draft_workspace_root(journal: "drafts.DraftJournal") -> Path:
    """The consumer workspace that owns the journal's ``<root>/data/mail-desk`` directory."""
    from core.readiness import workspace_root_from_data_dir

    return workspace_root_from_data_dir(Path(journal.data_dir))


def op_save_draft(
    to: str,
    subject: str,
    body: str = "",
    *,
    folder: str | None = None,
    account: str | None = None,
    cc: str | None = None,
    bcc: str | None = None,
    in_reply_to: str | None = None,
    references: str | None = None,
    allow_unthreaded: bool = False,
    idempotency_key: str | None = None,
    from_addr: str | None = None,
    journal: "drafts.DraftJournal | None" = None,
    data_dir: Path | None = None,
    attachments: Any = None,
    lease_id: str | None = None,
    conversation_id: str | None = None,
) -> dict[str, Any]:
    """Append a new unsent draft into the resolved Drafts folder.

    No approval gate: drafts are stored unsent and sending is out of scope. The
    envelope contract is ``{envelope_id, folder, subject, to, date, message_id}``.
    ``attachments`` (list of workspace-relative zone paths / objects) switches to the attachment
    mode of ``core.drafts.save_draft``; the workspace is the one owning ``data/mail-desk``.
    """
    active_journal = _active_draft_journal(journal, data_dir)
    return drafts.save_draft(
        subject,
        to,
        body,
        folder=folder,
        account=account,
        cc=cc,
        bcc=bcc,
        in_reply_to=in_reply_to,
        references=references,
        allow_unthreaded=allow_unthreaded,
        idempotency_key=idempotency_key,
        from_addr=from_addr,
        journal=active_journal,
        attachments=attachments,
        workspace_root=_draft_workspace_root(active_journal) if attachments else None,
        lease_id=lease_id,
        conversation_id=conversation_id,
    )


def op_save_reply_draft(
    source: str,
    body: str = "",
    *,
    folder: str | None = None,
    account: str | None = None,
    cc: str | None = None,
    bcc: str | None = None,
    from_addr: str | None = None,
    date: str | None = None,
    message_id: str | None = None,
    journal: "drafts.DraftJournal | None" = None,
    data_dir: Path | None = None,
    attachments: Any = None,
    lease_id: str | None = None,
    conversation_id: str | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """Compose and append a reply draft derived from ``<folder>/<envelope-id>``."""
    active_journal = _active_draft_journal(journal, data_dir)
    return drafts.save_reply_draft(
        source,
        body,
        folder=folder,
        account=account,
        cc=cc,
        bcc=bcc,
        from_addr=from_addr,
        date=date,
        message_id=message_id,
        journal=active_journal,
        attachments=attachments,
        workspace_root=_draft_workspace_root(active_journal) if attachments else None,
        lease_id=lease_id,
        conversation_id=conversation_id,
        idempotency_key=idempotency_key,
    )


def op_save_forward_draft(
    source: str,
    to: str,
    body: str = "",
    *,
    folder: str | None = None,
    account: str | None = None,
    cc: str | None = None,
    bcc: str | None = None,
    from_addr: str | None = None,
    date: str | None = None,
    message_id: str | None = None,
    journal: "drafts.DraftJournal | None" = None,
    data_dir: Path | None = None,
    attachments: Any = None,
    lease_id: str | None = None,
    conversation_id: str | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """Compose and append a forward draft derived from ``<folder>/<envelope-id>``."""
    active_journal = _active_draft_journal(journal, data_dir)
    return drafts.save_forward_draft(
        source,
        to,
        body,
        folder=folder,
        account=account,
        cc=cc,
        bcc=bcc,
        from_addr=from_addr,
        date=date,
        message_id=message_id,
        journal=active_journal,
        attachments=attachments,
        workspace_root=_draft_workspace_root(active_journal) if attachments else None,
        lease_id=lease_id,
        conversation_id=conversation_id,
        idempotency_key=idempotency_key,
    )


def op_validate_raw_draft(
    eml: str,
    *,
    data_dir: Path | None = None,
) -> dict[str, Any]:
    """Purely dry-run validate one workspace zone .eml (zero mailbox/journal writes)."""
    from core.readiness import workspace_root_from_data_dir

    base = Path(data_dir) if data_dir is not None else resolve_data_dir()
    root = workspace_root_from_data_dir(base)
    return drafts.validate_raw_draft(eml, workspace_root=root)


def op_list_drafts(
    *,
    folder: str | None = None,
    account: str | None = None,
) -> list[dict[str, Any]]:
    """Return the read-only verified draft list with attachment inventory."""
    return drafts.list_drafts(folder=folder, account=account)


def op_save_raw_draft(
    eml: str,
    *,
    folder: str | None = None,
    account: str | None = None,
    journal: "drafts.DraftJournal | None" = None,
    data_dir: Path | None = None,
    lease_id: str | None = None,
    conversation_id: str | None = None,
) -> dict[str, Any]:
    """Append one prepared ``.eml`` (workspace-relative zone path) as an unsent draft (issue #18).

    No composition: subject, recipients, body and attachments all come from the validated file. The
    workspace is the one owning ``data/mail-desk``; binding, lease, validation, the single verified
    stdin APPEND and the journal are owned by ``core.drafts.save_raw_draft``.
    """
    active_journal = _active_draft_journal(journal, data_dir)
    return drafts.save_raw_draft(
        eml,
        folder=folder,
        account=account,
        journal=active_journal,
        workspace_root=_draft_workspace_root(active_journal),
        lease_id=lease_id,
        conversation_id=conversation_id,
    )


def op_delete_draft(
    envelope_id: str,
    *,
    folder: str | None = None,
    account: str | None = None,
    journal: "drafts.DraftJournal | None" = None,
    data_dir: Path | None = None,
) -> dict[str, Any]:
    """Delete a draft via ``\\Deleted`` + EXPUNGE (never a UID MOVE)."""
    active_journal = _active_draft_journal(journal, data_dir)
    return drafts.delete_draft(
        envelope_id,
        folder=folder,
        account=account,
        journal=active_journal,
    )


def op_replace_draft(
    old_envelope_id: str,
    subject: str,
    to: str,
    body: str = "",
    *,
    folder: str | None = None,
    account: str | None = None,
    cc: str | None = None,
    from_addr: str | None = None,
    journal: "drafts.DraftJournal | None" = None,
    data_dir: Path | None = None,
    attachments: Any = drafts.ATTACHMENTS_UNSPECIFIED,
    old_message_id: str | None = None,
    lease_id: str | None = None,
    conversation_id: str | None = None,
) -> dict[str, Any]:
    """Replace a draft: append the new draft first, then delete the old one.

    The new-then-delete order and its documented crash window are owned by
    ``core.drafts.replace_draft``; the journal records both envelope ids.
    ``attachments`` omitted keeps an old draft with attachments untouched (refusal); a list
    (``[]`` = remove knowingly) is the complete desired set and needs ``old_message_id``.
    """
    active_journal = _active_draft_journal(journal, data_dir)
    explicit = attachments is not drafts.ATTACHMENTS_UNSPECIFIED and attachments is not None
    return drafts.replace_draft(
        old_envelope_id,
        subject,
        to,
        body,
        folder=folder,
        account=account,
        cc=cc,
        from_addr=from_addr,
        journal=active_journal,
        attachments=attachments,
        old_message_id=old_message_id,
        workspace_root=_draft_workspace_root(active_journal) if explicit else None,
        lease_id=lease_id,
        conversation_id=conversation_id,
    )


def _load_diagnostic_json(path_value: str, *, label: str, max_bytes: int) -> Any:
    """Load a diagnostic request/receipt JSON file with bounded, content-free errors.

    The read is size-capped, must be valid UTF-8, and is parsed strictly with
    duplicate-key and non-finite rejection.  Every failure is a fixed, input-free
    message (``from None``), so no raw key/value or dicey JSON can leak.
    """
    try:
        with Path(path_value).open("rb") as stream:
            raw = stream.read(max_bytes + 1)
    except OSError:
        raise diagnostics.DiagnosticRequestError(
            diagnostics.DIAGNOSTIC_REQUEST_INVALID_REASON,
            f"The diagnostic {label} file could not be read; no process was started.",
        ) from None
    if len(raw) > max_bytes:
        raise diagnostics.DiagnosticRequestError(
            diagnostics.DIAGNOSTIC_REQUEST_INVALID_REASON,
            f"The diagnostic {label} file exceeds its size bound; no process was started.",
        ) from None
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise diagnostics.DiagnosticRequestError(
            diagnostics.DIAGNOSTIC_REQUEST_INVALID_REASON,
            f"The diagnostic {label} file is not valid UTF-8; no process was started.",
        ) from None
    try:
        return _strict_json(text)
    except (ValueError, json.JSONDecodeError):
        raise diagnostics.DiagnosticRequestError(
            diagnostics.DIAGNOSTIC_REQUEST_INVALID_REASON,
            f"The diagnostic {label} file is not valid strict JSON; no process was started.",
        ) from None


def op_diagnose_draft(
    request: Any,
    receipt: Any,
    *,
    opt_in: bool = False,
    account_override: str | None = None,
    data_dir: Path | None = None,
) -> dict[str, Any]:
    """Bounded, opt-in, diagnosis-only ``save_draft`` (issue #19).

    This is a **diagnosis-only** path: it runs exactly one ``message save`` into
    the explicitly reviewed folder, captures a bounded slice of the Himalaya
    trace and writes additive structured evidence under
    ``data/mail-desk/diagnostics/evidence/``.  It is default off, requires the
    explicit opt-in and a separate hash-bound operator receipt, and never sends,
    discovers, verifies, retries or falls back.
    """
    if not opt_in:
        raise diagnostics.DiagnosticError(
            diagnostics.DIAGNOSTIC_DISABLED_REASON,
            "Bounded diagnostics are opt-in and default off.",
        )
    if account_override is not None:
        raise diagnostics.DiagnosticRequestError(
            diagnostics.DIAGNOSTIC_REQUEST_INVALID_REASON,
            "Diagnostic runs accept no account override; the request account is bound to the workspace configuration.",
        )
    base = Path(data_dir) if data_dir is not None else resolve_data_dir()
    return diagnostics.run_diagnostic_save_draft(
        request,
        receipt=receipt,
        data_dir=base,
        opt_in=True,
    )


def op_inspect_attachments(
    envelope_id: str | int,
    folder: str = "INBOX",
    account: str | None = None,
    expected_message_id: str | None = None,
    raw_eml: bytes | None = None,
) -> dict[str, Any]:
    """Inspect structured MIME attachments for a message.

    Aborts fail-closed if account is not explicitly bound, ensuring safe MIME operations
    and drift prevention prior to any mailbox export.
    """
    if not account or not str(account).strip():
        raise ValueError("Cannot inspect attachments: an explicitly bound account is required.")

    bound_account = str(account).strip()
    env_id_str = str(envelope_id)
    if not env_id_str.strip():
        raise ValueError("Cannot inspect attachments: envelope_id is required.")

    if raw_eml is None:
        raw_eml = fetch_raw_message_eml(env_id_str, folder=folder, account=bound_account)

    attachments = inspect_mime_tree(raw_eml)

    eml_bytes = raw_eml if isinstance(raw_eml, bytes) else raw_eml.encode("utf-8", errors="replace")
    msg = email.message_from_bytes(eml_bytes, policy=email.policy.default)
    raw_mid = msg.get("Message-ID", "")
    norm_mid = normalize_message_id(raw_mid) if raw_mid else ""
    subject = str(msg.get("Subject", "") or "")

    if expected_message_id:
        norm_exp_mid = normalize_message_id(expected_message_id)
        if norm_mid != norm_exp_mid:
            raise MessageIdDriftError(
                f"Message-ID drift detected: message has '{norm_mid}', expected '{norm_exp_mid}'"
            )

    if not norm_mid:
        raise ValueError("Missing Message-ID: cannot bind attachment inventory without verified Message-ID.")

    bound_candidates = []
    for att in attachments:
        bound_candidates.append(
            bind_attachment_candidate(
                attachment=att,
                account=bound_account,
                folder=folder,
                envelope_id=env_id_str,
                message_id=norm_mid,
            )
        )

    return {
        "envelope_id": env_id_str,
        "folder": folder,
        "account": bound_account,
        "message_id": norm_mid,
        "raw_message_id": str(raw_mid),
        "subject": subject,
        "attachment_count": len(attachments),
        "attachments": attachments,
        "bound_candidates": bound_candidates,
    }


# ==============================================================================
# Manifest Mode
# ==============================================================================

def execute_manifest(manifest_path: Path, account: str | None = None) -> dict[str, Any]:
    if not manifest_path.exists():
        raise FileNotFoundError(f"Manifest not found: {manifest_path}")

    with manifest_path.open("r", encoding="utf-8") as f:
        mdata = json.load(f)

    if isinstance(mdata, list):
        ops = mdata
        manifest_account = None
        delete_on_success = True
    elif isinstance(mdata, dict):
        has_operations = "operations" in mdata
        has_items = "items" in mdata
        if has_operations and has_items:
            raise ValueError("Manifest must not specify both 'operations' and 'items'.")
        if not has_operations and not has_items:
            if "operation" in mdata:
                raise ValueError(
                    "Manifest uses singular 'operation'; expected 'operations' list."
                )
            raise ValueError("Manifest must contain an 'operations' (or 'items') list.")
        ops = mdata["operations"] if has_operations else mdata["items"]
        manifest_account = mdata.get("account")
        delete_on_success = bool(mdata.get("delete_input_on_success", True))
    else:
        raise ValueError("Manifest must be a JSON object or a list of operations.")
    if not isinstance(ops, list):
        raise ValueError("Manifest operations must be a list.")
    if len(ops) == 0:
        raise ValueError("Manifest must contain at least one operation.")

    results = []
    all_succeeded = True
    acc = account or manifest_account

    for i, op in enumerate(ops):
        action = "unknown"
        try:
            if not isinstance(op, dict):
                raise ValueError("Manifest operation must be an object.")
            action = str(op.get("action", "")).lower().replace("-", "_")
            if not action:
                raise ValueError("Manifest operation requires an action.")
            if action in ["list_folders", "folders"]:
                res = op_list_folders(account=acc)
            elif action in ["create_mailbox", "ensure_mailbox", "createmailbox", "ensuremailbox"]:
                mailbox_val = op.get("mailbox")
                if mailbox_val is None:
                    mailbox_val = op.get("folder")
                if mailbox_val is None:
                    mailbox_val = op.get("path")
                if not isinstance(mailbox_val, str) or not mailbox_val.strip():
                    raise ValueError(f"{action} requires a non-empty 'mailbox' string.")
                res = op_create_mailbox(
                    mailbox_path=mailbox_val,
                    account=acc,
                    delimiter=op.get("delimiter"),
                )
            elif action in ["list_envelopes", "envelopes", "list"]:
                res = op_list_envelopes(
                    folder=op.get("folder", "INBOX"),
                    page_size=int(op.get("page_size", 50)),
                    query=op.get("query"),
                    account=acc,
                )
            elif action in ["read", "read_message"]:
                res = op_read_message(
                    envelope_id=str(op.get("envelope_id", op.get("id"))),
                    folder=op.get("folder", "INBOX"),
                    preview_lines=int(op.get("preview_lines", 50)),
                    account=acc,
                )
            elif action == "copy":
                res = op_copy_message(
                    envelope_id=str(op.get("envelope_id", op.get("id"))),
                    source_folder=op.get("source_folder", op.get("from", "INBOX")),
                    target_folder=op.get("target_folder", op.get("to")),
                    account=acc,
                )
            elif action in ["move", "copy_as_move"]:
                res = op_move_message(
                    envelope_id=str(op.get("envelope_id", op.get("id"))),
                    source_folder=op.get("source_folder", op.get("from", "INBOX")),
                    target_folder=op.get("target_folder", op.get("to")),
                    account=acc,
                )
            elif action == "delete":
                res = op_delete_message(
                    envelope_id=str(op.get("envelope_id", op.get("id"))),
                    folder=op.get("folder", "INBOX"),
                    account=acc,
                )
            elif action == "search":
                res = op_search(
                    query=op.get("query", ""),
                    message_id=op.get("message_id"),
                    folders=op.get("folders"),
                    account=acc,
                    overall_deadline_seconds=op.get(
                        "overall_deadline_seconds", DEFAULT_SEARCH_OVERALL_DEADLINE_SECONDS
                    ),
                )
            elif action in ["save_draft", "savedraft"]:
                if not str(op.get("to", "")).strip():
                    raise ValueError("save_draft requires a 'to' recipient.")
                res = op_save_draft(
                    to=op.get("to"),
                    subject=str(op.get("subject", "")),
                    body=str(op.get("body", "")),
                    folder=op.get("folder"),
                    cc=op.get("cc"),
                    bcc=op.get("bcc"),
                    in_reply_to=op.get("in_reply_to"),
                    references=op.get("references"),
                    allow_unthreaded=bool(op.get("allow_unthreaded", False)),
                    idempotency_key=op.get("idempotency_key"),
                    account=acc,
                    # Lease credentials come only from the environment / CLI flags, never from a manifest.
                    attachments=op.get("attachments"),
                )
            elif action in ["save_reply_draft", "savereplydraft"]:
                if not isinstance(op.get("source"), str) or not op["source"].strip():
                    raise ValueError("save_reply_draft requires a non-empty 'source' string.")
                if not set(op) <= {
                    "action", "source", "body", "folder", "account", "cc", "bcc",
                    "from_addr", "date", "message_id", "attachments", "idempotency_key",
                }:
                    raise ValueError(
                        "save_reply_draft accepts only 'source', 'body', 'folder', 'account', 'cc', "
                        "'bcc', 'from_addr', 'date', 'message_id', 'attachments' and 'idempotency_key'."
                    )
                op_account = op.get("account")
                if op_account is not None and str(op_account).strip() and (
                    not acc or str(op_account).strip() != str(acc).strip()
                ):
                    raise AccountDriftError(
                        f"Account drift detected in manifest operation: operation specifies '{op_account}', "
                        f"but manifest is bound to '{acc}'"
                    )
                res = op_save_reply_draft(
                    source=op["source"],
                    body=str(op.get("body", "")),
                    folder=op.get("folder"),
                    account=acc,
                    cc=op.get("cc"),
                    bcc=op.get("bcc"),
                    from_addr=op.get("from_addr"),
                    date=op.get("date"),
                    message_id=op.get("message_id"),
                    attachments=op.get("attachments"),
                    idempotency_key=op.get("idempotency_key"),
                )
            elif action in ["save_forward_draft", "saveforwarddraft"]:
                if not isinstance(op.get("source"), str) or not op["source"].strip():
                    raise ValueError("save_forward_draft requires a non-empty 'source' string.")
                if not str(op.get("to", "")).strip():
                    raise ValueError("save_forward_draft requires a 'to' recipient.")
                if not set(op) <= {
                    "action", "source", "to", "body", "folder", "account", "cc", "bcc",
                    "from_addr", "date", "message_id", "attachments", "idempotency_key",
                }:
                    raise ValueError(
                        "save_forward_draft accepts only 'source', 'to', 'body', 'folder', 'account', "
                        "'cc', 'bcc', 'from_addr', 'date', 'message_id', 'attachments' and 'idempotency_key'."
                    )
                op_account = op.get("account")
                if op_account is not None and str(op_account).strip() and (
                    not acc or str(op_account).strip() != str(acc).strip()
                ):
                    raise AccountDriftError(
                        f"Account drift detected in manifest operation: operation specifies '{op_account}', "
                        f"but manifest is bound to '{acc}'"
                    )
                res = op_save_forward_draft(
                    source=op["source"],
                    to=op.get("to"),
                    body=str(op.get("body", "")),
                    folder=op.get("folder"),
                    account=acc,
                    cc=op.get("cc"),
                    bcc=op.get("bcc"),
                    from_addr=op.get("from_addr"),
                    date=op.get("date"),
                    message_id=op.get("message_id"),
                    attachments=op.get("attachments"),
                    idempotency_key=op.get("idempotency_key"),
                )
            elif action in ["validate_raw_draft", "validaterawdraft"]:
                if not isinstance(op.get("eml"), str) or not op["eml"].strip():
                    raise ValueError("validate_raw_draft requires an 'eml' path string.")
                res = op_validate_raw_draft(eml=op["eml"])
            elif action in ["list_drafts", "listdrafts"]:
                res = op_list_drafts(folder=op.get("folder"), account=acc)
            elif action == "save_raw_draft":
                # Closed schema: the message is the file; a lease never comes from a manifest.
                if not set(op) <= {"action", "eml", "folder", "account"}:
                    raise ValueError(
                        "save_raw_draft accepts only 'eml', 'folder' and 'account' "
                        "('account' must equal the manifest account)."
                    )
                op_account = op.get("account")
                if op_account is not None and str(op_account).strip() and (
                    not acc or str(op_account).strip() != str(acc).strip()
                ):
                    raise AccountDriftError(
                        f"Account drift detected in manifest operation: operation specifies '{op_account}', "
                        f"but manifest is bound to '{acc}'"
                    )
                if not isinstance(op.get("eml"), str) or not op["eml"].strip():
                    raise ValueError("save_raw_draft requires 'eml' as a workspace-relative path string.")
                res = op_save_raw_draft(eml=op["eml"], folder=op.get("folder"), account=acc)
            elif action in ["delete_draft", "deletedraft"]:
                res = op_delete_draft(
                    envelope_id=str(op.get("envelope_id", op.get("id"))),
                    folder=op.get("folder"),
                    account=acc,
                )
            elif action in ["replace_draft", "replacedraft"]:
                if not str(op.get("to", "")).strip():
                    raise ValueError("replace_draft requires a 'to' recipient.")
                res = op_replace_draft(
                    old_envelope_id=str(op.get("envelope_id", op.get("id"))),
                    subject=str(op.get("subject", "")),
                    to=op.get("to"),
                    body=str(op.get("body", "")),
                    folder=op.get("folder"),
                    cc=op.get("cc"),
                    account=acc,
                    attachments=op["attachments"] if "attachments" in op else drafts.ATTACHMENTS_UNSPECIFIED,
                    old_message_id=op.get("old_message_id"),
                )
            elif action in ["inspect_attachments", "attachments"]:
                op_account = op.get("account")
                if op_account is not None and str(op_account).strip():
                    if not acc or str(op_account).strip() != str(acc).strip():
                        raise AccountDriftError(
                            f"Account drift detected in manifest operation: operation specifies '{op_account}', "
                            f"but manifest is bound to '{acc}'"
                        )
                if not acc or not str(acc).strip():
                    raise ValueError("Cannot inspect attachments: an explicitly bound account is required.")
                res = op_inspect_attachments(
                    envelope_id=str(op.get("envelope_id", op.get("id"))),
                    folder=op.get("folder", "INBOX"),
                    account=acc,
                    expected_message_id=op.get("expected_message_id", op.get("message_id")),
                )
            elif action in ["attachment_fetch", "fetch_attachment"]:
                from core.attachment_fetch import op_attachment_fetch
                op_account = op.get("account")
                if op_account is not None and str(op_account).strip():
                    if not acc or str(op_account).strip() != str(acc).strip():
                        raise AccountDriftError(
                            f"Account drift detected in manifest operation: operation specifies '{op_account}', "
                            f"but manifest is bound to '{acc}'"
                        )
                if not acc or not str(acc).strip():
                    raise ValueError("Cannot fetch attachment: an explicitly bound account is required.")
                # Human-Approval boundary: the direct/manifest-driven fetch path never accepts
                # the internal machine authorization class/type/issuer.
                from core.attachment_authorization import (
                    CONTEXT_DIRECT_FETCH,
                    guard_context_authorization,
                )
                guard_context_authorization(op.get("approval_receipt"), context=CONTEXT_DIRECT_FETCH)
                res = op_attachment_fetch(
                    candidate=op.get("candidate", {}),
                    account=acc,
                    folder=op.get("folder", "INBOX"),
                    envelope_id=str(op.get("envelope_id", op.get("id"))),
                    message_id=str(op.get("message_id", op.get("expected_message_id", ""))),
                    part_locator=str(op.get("part_locator", "")),
                    inventory_sha256=str(op.get("inventory_sha256", op.get("sha256", ""))),
                    approval_receipt=op.get("approval_receipt"),
                    review_hash=op.get("review_hash"),
                    run_id=op.get("run_id"),
                )
            else:
                raise ValueError(f"Unknown operation action: {action}")

            results.append({"op_index": i, "action": action, "success": True, "result": res})
        except Exception as e:  # noqa: BLE001
            all_succeeded = False
            results.append({"op_index": i, "action": action, "success": False, "error": _bounded_reason(e)})

    # Handle deletion on success
    input_deleted = False
    if all_succeeded and delete_on_success and ops:
        try:
            manifest_path.unlink()
            input_deleted = True
        except Exception:
            pass

    return {
        "all_succeeded": all_succeeded,
        "total_operations": len(ops),
        "results": results,
        "input_file_deleted": input_deleted,
    }


def _manifest_data(result: dict[str, Any]) -> dict[str, Any]:
    """Translate internal manifest results into one non-competing data model."""
    translated: list[dict[str, Any]] = []
    for raw in result.get("results", []):
        succeeded = bool(raw.get("success"))
        error = raw.get("error")
        translated.append(
            {
                "operation": raw.get("action", "unknown"),
                "success": succeeded,
                "data": raw.get("result") if succeeded else {},
                "error": None if succeeded else {
                    "type": "OperationError",
                    "message": str(error or "Operation failed.")[:1000],
                },
            }
        )
    return {
        "total_operations": result.get("total_operations", len(translated)),
        "results": translated,
        "input_file_deleted": bool(result.get("input_file_deleted")),
    }


# ==============================================================================
# Main CLI Entrypoint
# ==============================================================================

def main(argv: list[str] | None = None) -> int:
    raw_argv = sys.argv[1:] if argv is None else list(argv)
    machine_requested = _machine_arguments(raw_argv)
    try:
        args = parse_args(argv)
    except SystemExit as exc:
        if exc.code not in (None, 0) and machine_requested:
            _emit_error(
                "argument_parse",
                "Invalid command-line arguments.",
                ValueError("argparse rejected the arguments"),
                error_type="ArgumentError",
            )
            return int(exc.code)
        raise

    machine_mode = bool(args.input or args.json)

    try:
        if args.input:
            manifest_path = Path(args.input)
            data = execute_manifest(manifest_path, account=args.account)
            output_data = {"operation": "manifest", **_manifest_data(data)}
            if data.get("all_succeeded"):
                emit_json(build_success(ACTION, "Himalaya manifest operations completed.", output_data))
                return 0
            _emit_error(
                "manifest",
                "One or more Himalaya manifest operations failed.",
                state="PartialFailure",
                data=output_data,
                error_type="ManifestOperationError",
            )
            return 1

        if not args.subcommand:
            if machine_mode:
                _emit_error(
                    "argument_parse",
                    "A subcommand or input manifest is required.",
                    error_type="ArgumentError",
                )
            else:
                print("Error: No command or --input manifest specified. Run with --help.", file=sys.stderr)
            return 1

        sub = args.subcommand.replace("-", "_")
        result: Any = None

        if sub == "list_folders":
            result = op_list_folders(account=args.account)
        elif sub in ("create_mailbox", "ensure_mailbox"):
            result = op_create_mailbox(
                mailbox_path=args.mailbox,
                account=args.account,
                delimiter=args.delimiter,
            )
        elif sub == "list_envelopes":
            result = op_list_envelopes(
                folder=args.folder,
                page_size=args.page_size,
                query=args.query,
                account=args.account,
            )
        elif sub == "read":
            result = op_read_message(
                envelope_id=args.envelope_id,
                folder=args.folder,
                preview_lines=args.preview_lines,
                account=args.account,
            )
        elif sub == "copy":
            result = op_copy_message(
                envelope_id=args.envelope_id,
                source_folder=args.source_folder,
                target_folder=args.target_folder,
                account=args.account,
            )
        elif sub == "move":
            result = op_move_message(
                envelope_id=args.envelope_id,
                source_folder=args.source_folder,
                target_folder=args.target_folder,
                account=args.account,
            )
        elif sub == "delete":
            result = op_delete_message(
                envelope_id=args.envelope_id,
                folder=args.folder,
                account=args.account,
            )
        elif sub == "search":
            result = op_search(
                query=args.query,
                message_id=args.message_id,
                folders=args.folders,
                account=args.account,
            )
        elif sub == "save_draft":
            result = op_save_draft(
                to=args.to,
                subject=args.subject,
                body=args.body,
                folder=args.folder,
                account=args.account,
                cc=args.cc,
                bcc=args.bcc,
                in_reply_to=args.in_reply_to,
                references=args.references,
                allow_unthreaded=args.allow_unthreaded,
                idempotency_key=args.idempotency_key,
                attachments=args.attach,
                lease_id=args.lease_id,
                conversation_id=args.conversation_id,
            )
        elif sub == "save_reply_draft":
            result = op_save_reply_draft(
                source=args.source,
                body=args.body,
                folder=args.folder,
                account=args.account,
                cc=args.cc,
                bcc=args.bcc,
                idempotency_key=args.idempotency_key,
                attachments=args.attach,
                lease_id=args.lease_id,
                conversation_id=args.conversation_id,
            )
        elif sub == "save_forward_draft":
            result = op_save_forward_draft(
                source=args.source,
                to=args.to,
                body=args.body,
                folder=args.folder,
                account=args.account,
                cc=args.cc,
                bcc=args.bcc,
                idempotency_key=args.idempotency_key,
                attachments=args.attach,
                lease_id=args.lease_id,
                conversation_id=args.conversation_id,
            )
        elif sub == "validate_raw_draft":
            result = op_validate_raw_draft(eml=args.eml)
        elif sub == "list_drafts":
            result = op_list_drafts(folder=args.folder, account=args.account)
        elif sub == "save_raw_draft":
            result = op_save_raw_draft(
                eml=args.eml,
                folder=args.folder,
                account=args.account,
                lease_id=args.lease_id,
                conversation_id=args.conversation_id,
            )
        elif sub == "delete_draft":
            result = op_delete_draft(
                envelope_id=args.envelope_id,
                folder=args.folder,
                account=args.account,
            )
        elif sub == "replace_draft":
            result = op_replace_draft(
                old_envelope_id=args.envelope_id,
                subject=args.subject,
                to=args.to,
                body=args.body,
                folder=args.folder,
                account=args.account,
                cc=args.cc,
                attachments=(
                    [] if args.drop_attachments else (args.attach if args.attach else drafts.ATTACHMENTS_UNSPECIFIED)
                ),
                old_message_id=args.old_message_id,
                lease_id=args.lease_id,
                conversation_id=args.conversation_id,
            )
        elif sub == "diagnose_draft":
            result = op_diagnose_draft(
                _load_diagnostic_json(args.request, label="request", max_bytes=MAX_DIAGNOSTIC_REQUEST_BYTES),
                _load_diagnostic_json(args.review, label="review", max_bytes=MAX_DIAGNOSTIC_RECEIPT_BYTES),
                opt_in=bool(args.opt_in),
                account_override=args.account,
                data_dir=Path(args.data_dir) if args.data_dir else None,
            )

        if machine_mode:
            emit_json(build_success(ACTION, "Himalaya operation completed.", {"operation": sub, "result": result}))
        else:
            if isinstance(result, list):
                print(f"Total results: {len(result)}")
                for item in result[:20]:
                    print(item)
            else:
                print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    except Exception as exc:  # noqa: BLE001
        operation = "manifest" if args.input else (args.subcommand.replace("-", "_") if args.subcommand else "unknown")
        if machine_mode:
            msg = _bounded_reason(exc) if args.input and isinstance(exc, ValueError) else "Himalaya operation failed."
            _emit_error(operation, msg, exc)
        else:
            print(f"Error: {str(exc)[:1000]}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

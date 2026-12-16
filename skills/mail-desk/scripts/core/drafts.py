"""First-class IMAP draft operations (save / delete / replace) for mail-desk.

This is a standalone client feature.  There is deliberately **no approval gate**:
a draft is stored unsent, and sending (SMTP) is out of scope.  The batch-runner
contract is never touched -- the draft journal is a separate file with its own
schema.

Draft creation uses the Himalaya ``message save`` command (IMAP APPEND).  The
raw RFC-822 message is built with the ``SMTPUTF8`` email policy (CRLF line
endings) and passed through the binary stdin pipe -- never as an argv literal.
Himalaya 1.2.0 (rev ``1b70c4e0eaa72dee48353f0211e6cc0f0776fe98``,
``src/email/message/command/save.rs``) ignores the raw ``MESSAGE`` argument
whenever stdin is not a TTY and the output format is not JSON: it reads stdin
with Rust ``lines()``, joins the lines with CRLF and drops the final line
terminator.  ``run_himalaya`` starts the process with a non-TTY stdin, so every
draft size must use stdin (threshold 0); an argv payload would be ignored and
would additionally trip the Windows command-line limit (``WinError 206``) for
large drafts.  ``save_draft`` compensates the upstream normalization with one
extra transport CRLF, so the appended message equals the canonical builder raw
byte for byte.  Non-ASCII subject / recipient / body bytes are preserved without
a 7-bit downgrade.  The appended message is then located through the
canonical ``verify_in_target_folder`` seam, and the returned envelope carries
``{envelope_id, folder, subject, to, date}`` analogous to
``get_single_email_details``.

The target Drafts folder is resolved dynamically from the live
``folder list -o json`` catalog with a documented, deterministic fallback chain:

1. a folder whose catalog entry advertises the RFC 6154 ``\\Drafts``
   special-use attribute (any of ``attributes``/``flags``/``special_use``/
   ``description``/``desc``).  This tier is a forward-compatible, deterministic
   check rather than a live data source on Himalaya 1.2.0: ``folder list``
   exposes only ``-a``/``-w``/``-o`` (verified against ``folder list --help``)
   and its JSON payload carries folder names only;
2. a folder named ``Drafts`` (the conventional name);
3. the GroupWise convention ``Work In Progress``.

If none resolves, the operation fails loudly with
``DraftsFolderUnresolvedError`` (reason ``drafts_folder_unresolved``) -- there is
no silent fallback to a hard-coded folder name.

Deletion never performs a UID MOVE: it marks the message ``\\Deleted`` in place
(``flag add deleted`` -- Himalaya 1.2.0's ``message delete`` would *move* a
non-trash message to the trash folder) and then expunges the folder
(``folder expunge``).  Himalaya v3 has **no ID-selective expunge**:
``imap expunge <MAILBOX>`` is IMAP-only and acts mailbox-wide (every
``\\Deleted`` message of that mailbox, foreign ones included), and ``message
delete`` inside the trash folder is permanent.  So under the resolved v3
profile ``delete_draft`` and ``replace_draft`` refuse before any
write-shaped command with ``himalaya_expunge_unsupported`` (they never degrade to
``message delete``/move-to-Trash).  ``replace_draft`` appends the replacement draft first and
only then deletes the old one; the crash window between the two steps (both
drafts observable, since ``message save`` already committed the new draft before
the delete ran) is documented by ``REPLACE_CRASH_WINDOW``.  With a journal the
entry naming both envelope ids is written *before* the delete step starts, so a
crash from the delete step onward is reconcile-visible; the one residual window
is a crash after the APPEND commits but before that journal write (see
``REPLACE_CRASH_WINDOW``).
"""

from __future__ import annotations

import email
import email.policy
import email.utils
import hashlib
import json
import re
import unicodedata
from email.message import EmailMessage
from email.policy import SMTPUTF8
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

from . import himalaya
from .common import atomic_write_json, normalize_message_id, utc_now_iso
from .himalaya_profile import EXPUNGE_UNSUPPORTED_REASON, PROFILE_V3

#: Bounded reason code when the resolved IMAP server lacks the UIDPLUS capability.
EXPUNGE_UIDPLUS_UNSUPPORTED_REASON = "expunge_uidplus_unsupported"

#: Bounded reason code when a UIDPLUS preflight/postflight guard detects a deviation.
EXPUNGE_SELECTION_FAILED_REASON = "expunge_selection_failed"

#: RFC 6154 special-use attribute that marks the drafts mailbox.
DRAFTS_SPECIAL_USE_ATTRIBUTE = "\\Drafts"

#: Catalog entry keys that may carry a special-use attribute or description.
DRAFTS_SPECIAL_USE_KEYS = (
    "attributes",
    "flags",
    "special_use",
    "special-use",
    "special_use_attributes",
    "description",
    "desc",
)

#: Deterministic name fallback chain (conventional name first, GroupWise last).
DRAFTS_FOLDER_NAME_CANDIDATES = ("Drafts", "Work In Progress")

#: Bounded reason code for an unresolvable Drafts folder.
DRAFTS_FOLDER_UNRESOLVED_REASON = "drafts_folder_unresolved"

#: Bounded reason code for a draft that could not be located after APPEND.
DRAFT_VERIFICATION_FAILED_REASON = "draft_verification_failed"

#: Bounded reason code for an unreadable draft journal.
DRAFT_JOURNAL_CORRUPTED_REASON = "draft_journal_corrupted"

#: Bounded reason code for a failed draft APPEND (classified, fail-loud).
DRAFT_SAVE_FAILED_REASON = "draft_save_failed"

#: SMTPUTF8 policy with canonical CRLF line endings for the wire/APPEND bytes.
SMTPUTF8_CRLF = SMTPUTF8.clone(linesep="\r\n")

#: One transport CRLF compensates Himalaya 1.2.0's ``lines()``/CRLF-join path,
#: which drops the final line terminator of the canonical raw message.  It is
#: passed to ``run_himalaya`` as the declared v1 suffix and removed byte-exactly
#: under the v3 profile, whose ``message add`` stores the piped message as given.
_STDIN_TRANSPORT_TERMINATOR = b"\r\n"

#: Documented crash window of the new-then-delete replace order.
#:
#: Coverage: with a journal, ``replace_draft`` records the entry naming both
#: envelope ids *before* the delete step starts, so any crash from that point on
#: (including the delete-side ``\Deleted``/EXPUNGE window) leaves a
#: reconcile-visible journal entry.  Residual window: a crash after the APPEND has
#: committed but before the journal entry is written leaves the appended draft
#: without a journal entry.
REPLACE_CRASH_WINDOW = (
    "Replace appends the new draft before deleting the old one; a crash between the two steps "
    "leaves both drafts observable in the Drafts folder. With a journal the entry naming both "
    "envelope ids is recorded before the delete step starts, so a crash from the delete step onward "
    "is reconcile-visible; the residual window is a crash after the APPEND has committed but before "
    "that journal entry is written, leaving the appended draft without a journal entry."
)

#: Himalaya system flag that sets ``\Deleted`` in place (no UID MOVE).
DELETED_SYSTEM_FLAG = "deleted"

#: Draft journal file name (distinct from ``batch-recovery-journal.json``).
DRAFT_JOURNAL_FILENAME = "draft-journal.json"

#: Draft journal schema version.
DRAFT_JOURNAL_SCHEMA_VERSION = 1

#: Terminal draft-journal run statuses.
DRAFT_JOURNAL_TERMINAL_STATUSES = {"completed", "failed"}

#: Bounded number of folder names echoed in an unresolved-folder error.
_MAX_FOLDER_NAMES_IN_ERROR = 20


class DraftError(RuntimeError):
    """A fail-closed, classified draft-operation failure."""

    def __init__(self, reason_code: str, message: str) -> None:
        super().__init__(message)
        self.reason_code = reason_code


class DraftsFolderUnresolvedError(DraftError):
    """The Drafts folder could not be resolved from the live folder list."""


class DraftJournalCorruptedError(DraftError):
    """The draft journal is unreadable or structurally invalid."""


class DraftPartialError(DraftError):
    """A partial outcome that must be reported honestly.

    ``new_envelope`` carries the envelope contract of a draft that WAS appended (and, where stated,
    verified) when a later step failed; it is ``None`` when nothing usable exists.
    """

    def __init__(self, reason_code: str, message: str, new_envelope: dict[str, Any] | None = None) -> None:
        super().__init__(reason_code, message)
        self.new_envelope = new_envelope


#: Bounded reason codes of the attachment-mode save / replace paths.
DRAFT_APPEND_OUTCOME_UNKNOWN_REASON = "draft_append_outcome_unknown"
DRAFT_JOURNAL_WRITE_FAILED_REASON = "draft_journal_write_failed"
DRAFT_MESSAGE_ID_NOT_UNIQUE_REASON = "draft_message_id_not_unique"
DRAFT_REPLACE_WOULD_DROP_ATTACHMENTS_REASON = "draft_replace_would_drop_attachments"
DRAFT_OLD_UNREADABLE_REASON = "draft_old_unreadable"
DRAFT_OLD_IDENTITY_MISMATCH_REASON = "draft_old_identity_mismatch"
DRAFT_REPLACE_OLD_NOT_DELETED_REASON = "draft_replace_old_not_deleted"
DRAFT_UNTHREADED_REPLY_REFUSED_REASON = "draft_unthreaded_reply_refused"
DRAFT_IDEMPOTENCY_CONFLICT_REASON = "draft_idempotency_conflict"
DRAFT_IDEMPOTENCY_STATE_AMBIGUOUS_REASON = "draft_idempotency_state_ambiguous"
DRAFT_SOURCE_INVALID_REASON = "draft_source_invalid"

#: ``run_himalaya`` reason codes after which an APPEND may nevertheless have been committed.
_UNKNOWN_APPEND_REASONS = frozenset(
    {"himalaya_timeout", "himalaya_transient", "himalaya_launch_failed", "himalaya_stdin_failed"}
)

#: Sentinel: the ``attachments`` argument of ``replace_draft`` was omitted (not "no attachments").
ATTACHMENTS_UNSPECIFIED: Any = object()


def _resolved_profile_is_v3() -> bool:
    """Resolve the profile through the same bounded, cached ``--version`` probe.

    Unknown or unstartable versions still fail closed
    (``himalaya_version_unsupported``/``himalaya_unavailable``).  ``None`` means
    no CLI invocation is resolvable at all, where the later command resolution
    fails closed before a child starts.
    """
    resolved = himalaya.resolve_himalaya_profile_or_none()
    return resolved is not None and getattr(resolved, "name", None) == PROFILE_V3


def _require_uidplus_capability(account: str | None) -> None:
    """Fail closed before any write when the resolved v3 server lacks UIDPLUS."""
    if not himalaya.probe_uidplus_capability(account=account):
        raise DraftError(
            EXPUNGE_UIDPLUS_UNSUPPORTED_REASON,
            "The resolved Himalaya v3 server does not advertise the IMAP UIDPLUS capability "
            "(explicit CAPABILITY probe); refusing the ID-selective draft delete before any "
            "mailbox write. No move-to-Trash or mailbox-wide expunge is substituted.",
        )


def _selection_failed(stage: str, detail: str) -> DraftError:
    """Build the bounded guardrail failure (no further write may be issued)."""
    return DraftError(
        EXPUNGE_SELECTION_FAILED_REASON,
        f"UIDPLUS expunge selection guard failed during {stage}: {detail}. "
        "No further mailbox write was issued.",
    )


def _v3_list_folder_entries(folder: str, account: str | None) -> list[dict[str, Any]]:
    """Read the v3 envelope listing (normalized entries including raw flags)."""
    output = himalaya.run_himalaya(
        [
            "-o", "json", "envelope", "list", "-f", folder,
            "-s", str(himalaya.UNIQUE_LOOKUP_ENVELOPE_WINDOW),
        ],
        account=account,
        timeout=30,
        max_retries=2,
    )
    entries, _next_page = himalaya.decode_v3_envelope_output(output)
    return entries


def _entry_is_deleted(entry: dict[str, Any]) -> bool:
    """Whether one normalized v3 envelope carries the ``\\Deleted`` raw flag."""
    for raw in entry.get("flags") or []:
        if str(raw).strip().lower() == "\\deleted":
            return True
    return False


def _parse_folder_list(raw: str) -> list[Any]:
    """Parse a ``folder list``/``mailbox list`` payload for the producing profile.

    Under v3 the central map turns the logical ``folder list -o json`` into
    ``mailbox list --json``, whose ``{mailboxes,errors}`` object is decoded by the
    profile-aware decoder (missing keys and item errors fail closed).  The
    tolerant leading-log-line slice remains v1-only.
    """
    if himalaya.profile_of(raw) == PROFILE_V3:
        return himalaya.decode_v3_mailbox_output(raw)
    text = raw
    if "[" in text:
        text = text[text.find("["):]
    data = json.loads(text)
    if not isinstance(data, list):
        raise ValueError("Himalaya folder list did not return a JSON list.")
    return data


def list_folders(account: str | None = None) -> list[Any]:
    """Return the live mailbox folder catalog entries."""
    raw = himalaya.run_himalaya(["folder", "list", "-o", "json"], account=account)
    return _parse_folder_list(raw)


def _folder_name(entry: Any) -> str:
    if isinstance(entry, dict):
        return str(entry.get("name", "") or "")
    return str(entry or "")


def _special_use_tokens(entry: Any) -> list[str]:
    """Collect candidate special-use tokens from a catalog entry."""
    if not isinstance(entry, dict):
        return []
    tokens: list[str] = []
    for key in DRAFTS_SPECIAL_USE_KEYS:
        value = entry.get(key)
        if isinstance(value, str):
            tokens.extend(re.split(r"[\s,;]+", value))
        elif isinstance(value, (list, tuple, set)):
            tokens.extend(str(item) for item in value)
    return [token for token in tokens if token]


def _marks_drafts(entry: Any) -> bool:
    """Whether one catalog entry identifies the drafts mailbox.

    Two proven spellings count: the RFC 6154 ``\\Drafts`` special-use token of the
    v1 catalog, and the v3 ``mailbox list`` ``role`` value ``drafts``.  A role is
    exact: any other role name never resolves the folder.
    """
    if not isinstance(entry, dict):
        return False
    role = entry.get("role")
    if isinstance(role, str) and role.strip().lower() == "drafts":
        return True
    return any(
        token.strip().lower() == DRAFTS_SPECIAL_USE_ATTRIBUTE.lower()
        for token in _special_use_tokens(entry)
    )


def resolve_drafts_folder(
    account: str | None = None,
    *,
    folders: Iterable[Any] | None = None,
) -> str:
    """Resolve the Drafts folder from the live catalog, or fail loudly.

    ``folders`` may be passed to reuse an already-fetched catalog; otherwise the
    live catalog is queried through the profile-aware command map (v1
    ``folder list -o json`` or v3 ``mailbox list --json``).  The deterministic
    chain is the ``\\Drafts`` special-use attribute (or the v3 ``role: "drafts"``),
    then the conventional ``Drafts`` name, then the GroupWise
    ``Work In Progress`` name.  An unresolvable mailbox raises
    ``DraftsFolderUnresolvedError``; no folder name is ever hard-coded.
    """
    if folders is None:
        try:
            folders = list_folders(account=account)
        except Exception as exc:  # noqa: BLE001 - classified fail-loud boundary
            himalaya.raise_if_transport_blocked(exc)
            raise DraftsFolderUnresolvedError(
                DRAFTS_FOLDER_UNRESOLVED_REASON,
                "Could not list mailbox folders to resolve the Drafts folder: "
                f"{str(exc)[:300]}",
            ) from exc

    catalog = list(folders)

    # Tier 1: the RFC 6154 \Drafts special-use attribute.
    for entry in catalog:
        name = _folder_name(entry)
        if not name:
            continue
        if _marks_drafts(entry):
            return name

    # Tier 2/3: the documented, conventional name fallback chain.
    by_lower_name = {_folder_name(entry).strip().lower(): _folder_name(entry) for entry in catalog if _folder_name(entry)}
    for candidate in DRAFTS_FOLDER_NAME_CANDIDATES:
        found = by_lower_name.get(candidate.strip().lower())
        if found:
            return found

    available = sorted({_folder_name(entry) for entry in catalog if _folder_name(entry)})
    raise DraftsFolderUnresolvedError(
        DRAFTS_FOLDER_UNRESOLVED_REASON,
        "No Drafts folder could be resolved from the live folder list: no "
        f"{DRAFTS_SPECIAL_USE_ATTRIBUTE} attribute and none of "
        f"{list(DRAFTS_FOLDER_NAME_CANDIDATES)} present; refusing a hard-coded fallback. "
        f"Available folders: {available[:_MAX_FOLDER_NAMES_IN_ERROR]}",
    )


#: RFC 6154 special-use attribute that marks the trash mailbox (v1 catalogs).
TRASH_SPECIAL_USE_ATTRIBUTE = "\\Trash"

#: v3 ``mailbox list`` role value that marks the trash mailbox.
TRASH_ROLE = "trash"

#: Conventional trash names accepted as the name tier.
TRASH_FOLDER_NAME_CANDIDATES = ("Trash",)

#: Documented safe fallback when the catalog carries no trash role/attribute/name.
TRASH_FOLDER_FALLBACK = "Trash"

#: Bounded reason code for an unreadable folder catalog during trash resolution.
TRASH_FOLDER_UNRESOLVED_REASON = "trash_folder_unresolved"


def _marks_trash(entry: Any) -> bool:
    """Whether one catalog entry identifies the trash mailbox.

    Two proven spellings count: the v3 ``mailbox list`` ``role`` value
    ``trash`` and the RFC 6154 ``\\Trash`` special-use token of a v1 catalog.
    A role is exact: any other role name never resolves the folder.
    """
    if not isinstance(entry, dict):
        return False
    role = entry.get("role")
    if isinstance(role, str) and role.strip().lower() == TRASH_ROLE:
        return True
    return any(
        token.strip().lower() == TRASH_SPECIAL_USE_ATTRIBUTE.lower()
        for token in _special_use_tokens(entry)
    )


def resolve_trash_folder(
    account: str | None = None,
    *,
    folders: Iterable[Any] | None = None,
) -> str:
    """Resolve the trash folder from the live catalog before a delete.

    ``folders`` may be passed to reuse an already-fetched catalog; otherwise the
    live catalog is queried through the profile-aware command map (v1
    ``folder list -o json`` or v3 ``mailbox list --json``).  The deterministic
    chain is the v3 ``role: "trash"`` (or the RFC 6154 ``\\Trash`` special-use
    attribute), then the conventional ``Trash`` name, then the documented safe
    fallback :data:`TRASH_FOLDER_FALLBACK` -- no caller hard-codes the name.  A
    failing catalog listing raises a bounded reason error, so the caller can
    stop before any delete command.
    """
    if folders is None:
        try:
            folders = list_folders(account=account)
        except Exception as exc:  # noqa: BLE001 - classified fail-loud boundary
            himalaya.raise_if_transport_blocked(exc)
            raise DraftError(
                TRASH_FOLDER_UNRESOLVED_REASON,
                "Could not list mailbox folders to resolve the Trash folder: "
                f"{str(exc)[:300]}",
            ) from exc

    catalog = list(folders)

    # Tier 1: the v3 role or the RFC 6154 \Trash special-use attribute.
    for entry in catalog:
        name = _folder_name(entry)
        if not name:
            continue
        if _marks_trash(entry):
            return name

    # Tier 2: a conventional trash name present in the catalog.
    by_lower_name = {_folder_name(entry).strip().lower(): _folder_name(entry) for entry in catalog if _folder_name(entry)}
    for candidate in TRASH_FOLDER_NAME_CANDIDATES:
        found = by_lower_name.get(candidate.strip().lower())
        if found:
            return found

    # Tier 3: the documented safe fallback (never a silent, unproven role).
    return TRASH_FOLDER_FALLBACK


#: Bounded reason codes of the header / Message-ID validation (always content-free).
DRAFT_HEADER_INVALID_REASON = "draft_header_invalid"
DRAFT_MESSAGE_ID_INVALID_REASON = "draft_message_id_invalid"

#: Control characters, line/paragraph separators and surrogates never belong into a header value.
_HEADER_FORBIDDEN_CHARACTERS = frozenset("  ")

_MESSAGE_ID_ATOM = r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+"
_MESSAGE_ID_RE = re.compile(
    rf"(?:<(?P<l1>{_MESSAGE_ID_ATOM})@(?P<d1>[A-Za-z0-9.-]+)>|(?P<l2>{_MESSAGE_ID_ATOM})@(?P<d2>[A-Za-z0-9.-]+))"
)
_MAX_MESSAGE_ID_CHARS = 255


def _check_header_value(name: str, value: object) -> str:
    """Return ``str(value)`` or fail closed when it could break out of its header line."""
    text = str(value)
    for char in text:
        if (
            unicodedata.category(char) in ("Cc", "Cs")
            or char in _HEADER_FORBIDDEN_CHARACTERS
        ):
            raise DraftError(
                DRAFT_HEADER_INVALID_REASON,
                f"The '{name}' header contains a control, separator or invalid character; refusing.",
            )
    return text


def _check_supplied_message_id(value: str) -> str:
    text = str(value)
    if len(text) > _MAX_MESSAGE_ID_CHARS or _MESSAGE_ID_RE.fullmatch(text) is None:
        raise DraftError(
            DRAFT_MESSAGE_ID_INVALID_REASON,
            "The supplied Message-ID is not a plain <local@domain> identifier; refusing.",
        )
    return text


def _attach_parts(message: EmailMessage, attachments: Iterable[Any]) -> None:
    """Add validated attachment parts (Base64 via the standard library, always ``attachment``)."""
    from . import draft_attachments as da

    prepared = tuple(attachments)
    if len(prepared) > da.MAX_ATTACHMENTS:
        raise da.DraftAttachmentError(
            "attachment_count_exceeded", f"at most {da.MAX_ATTACHMENTS} attachments are allowed per draft."
        )
    encoded_lower_bound = 0
    for index, item in enumerate(prepared):
        if not isinstance(item, da.DraftAttachment) or not isinstance(item.data, bytes):
            raise da.DraftAttachmentError(
                "attachment_spec_invalid", f"attachment #{index + 1} is not a prepared attachment."
            )
        da.validate_filename(item.filename, index=index)
        da.validate_content_type(item.content_type, index=index)
        if item.size > da.MAX_ATTACHMENT_BYTES or len(item.data) > da.MAX_ATTACHMENT_BYTES:
            raise da.DraftAttachmentError(
                "attachment_too_large", f"attachment #{index + 1} exceeds the {da.MAX_ATTACHMENT_BYTES} byte file limit."
            )
        encoded_lower_bound += 4 * ((len(item.data) + 2) // 3)
    if encoded_lower_bound > da.MAX_MIME_MESSAGE_BYTES:
        raise da.DraftAttachmentError(
            "message_too_large",
            f"the Base64 attachments alone exceed the {da.MAX_MIME_MESSAGE_BYTES} byte message limit.",
        )
    for item in prepared:
        maintype, subtype = item.content_type.split("/", 1)
        message.add_attachment(item.data, maintype=maintype, subtype=subtype, filename=item.filename)


def build_draft_message(
    subject: str,
    to: str,
    body: str,
    *,
    from_addr: str | None = None,
    cc: str | None = None,
    bcc: str | None = None,
    date: str | None = None,
    message_id: str | None = None,
    in_reply_to: str | None = None,
    references: Any = None,
    attachments: Iterable[Any] = (),
) -> tuple[str, str, str]:
    """Build a UTF-8 (SMTPUTF8) raw RFC-822 draft message with CRLF lines.

    Delegates to the shared compiler ``core.mime.build_message`` in the legacy
    raw-UTF-8 compatibility mode, preserving byte-identical output for existing
    callers (including the golden no-attachment builder tests).  New reply /
    forward paths use the same compiler's encoded-header mode.
    """
    from . import mime as mime_compiler

    return mime_compiler.build_message(
        subject,
        to,
        body,
        from_addr=from_addr,
        cc=cc,
        bcc=bcc,
        date=date,
        message_id=message_id,
        in_reply_to=in_reply_to,
        references=references,
        attachments=attachments,
        raw_utf8_headers=True,
    )


def _resolve_saved_envelope(
    folder: str,
    message_id: str,
    subject: str,
    to: str,
    date_header: str,
    account: str | None,
) -> dict[str, Any]:
    """Locate the just-appended draft and build its envelope contract."""
    envelope_id = himalaya.verify_in_target_folder(
        folder, message_id, subject=str(subject), account=account
    )
    if not envelope_id:
        raise DraftError(
            DRAFT_VERIFICATION_FAILED_REASON,
            f"Appended draft could not be located in folder '{folder}' by Message-ID; "
            "refusing to report an unverified draft.",
        )
    return {
        "envelope_id": str(envelope_id),
        "folder": folder,
        "subject": str(subject),
        "to": str(to),
        "date": str(date_header),
        "message_id": message_id,
    }


def _verify_text_saved_draft(
    envelope: dict[str, Any],
    *,
    folder: str,
    account: str | None,
    normalized_id: str,
    subject: str,
    to: str,
    body: str,
    cc: str | None,
    bcc: str | None,
    from_addr: str | None,
    date_header: str,
    in_reply_to: str | None,
    references: str | None,
) -> None:
    """Semantic read-back of a text-only draft (headers, threading, body).

    ``in_reply_to``/``references`` are the exact canonical header values the
    compiler emitted.  A read-back error or any semantic mismatch fails closed
    with ``draft_verification_failed``; no success is reported.
    """
    from . import draft_attachments as da

    problems: list[str]
    try:
        stored = himalaya.fetch_raw_message_eml(
            envelope["envelope_id"], folder=folder, account=account, max_bytes=da.MAX_READBACK_BYTES
        )
        problems = da.compare_stored_message(
            stored,
            message_id=normalized_id,
            subject=subject,
            to=to,
            body=body,
            cc=cc,
            bcc=bcc,
            from_addr=from_addr,
            date=date_header,
            in_reply_to=in_reply_to,
            references=references,
            attachments=(),
        )
    except Exception as exc:  # noqa: BLE001 - classified fail-closed read-back
        himalaya.raise_if_transport_blocked(exc)
        problems = [f"readback:{type(exc).__name__}"]
    if problems:
        raise DraftError(
            DRAFT_VERIFICATION_FAILED_REASON,
            f"The appended draft in folder '{folder}' could not be semantically verified after read-back "
            f"({'; '.join(problems[:8])}); it may exist unverified. Success is not reported.",
        )


def _try_attempt(journal: "DraftJournal", message_id: str, **fields: Any) -> bool:
    """Best-effort attempt update after the APPEND; ``False`` when the journal write failed."""
    try:
        journal.record_attempt(message_id, **fields)
    except OSError:
        return False
    return True


def _append_and_verify(
    *,
    raw_message: str,
    normalized_id: str,
    date_header: str,
    subject: str,
    to: str,
    body: str,
    cc: str | None,
    from_addr: str | None,
    prepared: tuple[Any, ...],
    folder: str,
    account: str,
    journal: "DraftJournal",
    action: str,
    record_item: bool,
    bcc: str | None = None,
    in_reply_to: str | None = None,
    references: str | None = None,
    extra_attempt: dict[str, Any] | None = None,
    verify: Callable[[bytes], list[str]] | None = None,
    extra_result: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Verified-APPEND core: unique-ID check, journaled intent, ONE APPEND, semantic read-back.

    Callers: attachment-mode ``save_draft``, ``replace_draft`` (with an explicit attachment list
    or a provably text-only old draft; both through ``_finish_replace``) and ``save_raw_draft``
    (Raw-EML import).  It is deliberately *not* the path of the text-only ``save_draft`` (which
    keeps its former single APPEND with envelope lookup) nor of the opt-in ``diagnose-draft``
    (``core.diagnostics`` owns its own bounded APPEND); all of them share the one stdin transport
    ``himalaya.run_himalaya(..., stdin_bytes=...)``.

    Never retries, never reports success without a semantic match of the single stored message and
    never lets backend text (which could echo content) into an exception: causes are not chained and
    only fixed reason codes appear in messages.  ``verify`` replaces the builder-draft comparison by
    another semantic comparison returning content-free problem codes (Raw-EML import: the stored
    message is compared with the prepared one); ``extra_result`` is merged into the success envelope.
    """
    from . import draft_attachments as da

    meta = [da.attachment_meta(item) for item in prepared]
    size_bytes = len(raw_message.encode("utf-8"))
    try:
        existing, complete = himalaya.find_envelopes_by_message_id(
            folder, normalized_id, subject=subject, account=account, reserve=1
        )
    except Exception as exc:  # noqa: BLE001 - classified below without backend text
        himalaya.raise_if_transport_blocked(exc)
        existing, complete = [], False
    if existing or not complete:
        raise DraftError(
            DRAFT_MESSAGE_ID_NOT_UNIQUE_REASON,
            f"The Message-ID is already present in folder '{folder}' or its absence cannot be established; "
            "nothing was appended.",
        )
    attempt_fields: dict[str, Any] = {
        "action": action,
        "folder": folder,
        "subject": subject,
        "to": to,
        "date": date_header,
        "size_bytes": size_bytes,
        "attachment_count": len(meta),
        "attachments": meta,
        **(extra_attempt or {}),
    }
    try:
        journal.record_attempt(normalized_id, status="append_started", **attempt_fields)
    except OSError:
        raise DraftError(
            DRAFT_JOURNAL_WRITE_FAILED_REASON,
            "The draft journal could not be written before the APPEND; nothing was appended.",
        ) from None

    stdin_payload = raw_message.encode("utf-8") + _STDIN_TRANSPORT_TERMINATOR
    outcome: tuple[str, str] | None = None
    try:
        himalaya.run_himalaya(
            ["message", "save", "-o", "plain", "-f", folder],
            account=account,
            stdin_bytes=stdin_payload,
            stdin_v1_terminator=_STDIN_TRANSPORT_TERMINATOR,
            max_retries=1,
        )
    except himalaya.HimalayaInvocationError as exc:
        himalaya.raise_if_transport_blocked(exc)
        reason = str(getattr(exc, "reason_code", "unknown"))[:64]
        outcome = ("unknown" if reason in _UNKNOWN_APPEND_REASONS else "failed", reason)
    except ValueError:
        outcome = ("failed", "request_invalid")
    except Exception:  # noqa: BLE001 - any other backend exception leaves the outcome unknown
        outcome = ("unknown", "backend_exception")
    if outcome is not None:
        kind, reason = outcome
        journaled = _try_attempt(
            journal,
            normalized_id,
            status="append_failed" if kind == "failed" else "append_outcome_unknown",
            reason=reason,
        )
        suffix = "" if journaled else " The journal could not be updated; reconcile by Message-ID manually."
        if kind == "failed":
            raise DraftError(
                DRAFT_SAVE_FAILED_REASON,
                f"Draft APPEND to folder '{folder}' failed ({reason}); nothing was verified or deleted." + suffix,
            )
        raise DraftError(
            DRAFT_APPEND_OUTCOME_UNKNOWN_REASON,
            f"Draft APPEND to folder '{folder}' has an UNKNOWN outcome ({reason}); it was not retried and the "
            f"draft may exist. Message-ID {normalized_id} is journaled for reconciliation." + suffix,
        )

    envelope_id: str | None = None
    problems: list[str]
    try:
        found, complete = himalaya.find_envelopes_by_message_id(
            folder, normalized_id, subject=subject, account=account
        )
        if len(found) != 1 or not complete:
            problems = [f"lookup:found={len(found)}:complete={complete}"]
        else:
            stored = himalaya.fetch_raw_message_eml(
                found[0], folder=folder, account=account, max_bytes=da.MAX_READBACK_BYTES
            )
            if verify is not None:
                problems = verify(stored)
            else:
                problems = da.compare_stored_message(
                    stored,
                    message_id=normalized_id,
                    subject=subject,
                    to=to,
                    body=body,
                    cc=cc,
                    bcc=bcc,
                    from_addr=from_addr,
                    date=date_header,
                    in_reply_to=in_reply_to,
                    references=references,
                    attachments=prepared,
                )
            envelope_id = found[0]
    except Exception as exc:  # noqa: BLE001 - only the exception TYPE is reported, never its text
        if (
            isinstance(exc, himalaya.HimalayaInvocationError)
            and exc.reason_code == himalaya.TRANSPORT_BLOCKED_REASON
        ):
            # The APPEND already happened; keep the journal honest before the
            # structured F6 abort leaves this function.
            _try_attempt(
                journal,
                normalized_id,
                status="appended_unverified",
                problems=["readback:mailbox_transport_blocked"],
            )
            raise
        problems = [f"readback:{type(exc).__name__}"]
    if problems or envelope_id is None:
        journaled = _try_attempt(journal, normalized_id, status="appended_unverified", problems=problems[:8])
        suffix = "" if journaled else " The journal could not be updated; reconcile by Message-ID manually."
        raise DraftError(
            DRAFT_VERIFICATION_FAILED_REASON,
            f"The appended draft in folder '{folder}' could not be verified ({'; '.join(problems[:8])}); it may "
            "exist unverified and no old draft was touched. Success is not reported." + suffix,
        )

    envelope = {
        "envelope_id": envelope_id,
        "folder": folder,
        "subject": str(subject),
        "to": str(to),
        "date": str(date_header),
        "message_id": normalized_id,
        "attachment_count": len(meta),
        "attachments": meta,
        "size_bytes": size_bytes,
        "verified": "content",
    }
    if extra_result:
        envelope.update(extra_result)
    try:
        journal.record_attempt(normalized_id, status="saved_verified", envelope_id=envelope_id)
        if record_item:
            journal.record(
                action=action,
                envelope_id=envelope_id,
                folder=folder,
                subject=subject,
                to=to,
                date=date_header,
            )
    except OSError:
        raise DraftPartialError(
            DRAFT_JOURNAL_WRITE_FAILED_REASON,
            f"The draft was appended and verified (envelope {envelope_id}, Message-ID {normalized_id}) but the "
            "journal could not be updated; reconcile manually.",
            new_envelope=envelope,
        ) from None
    return envelope


def _check_attachments_argument(attachments: Any) -> None:
    """``attachments`` must be ``None`` or a list/tuple; anything else is a spec error."""
    if attachments is not None and not isinstance(attachments, (list, tuple)):
        from . import draft_attachments as da

        raise da.DraftAttachmentError(
            "attachment_spec_invalid", "attachments must be a list of path strings or objects."
        )


def _prepare_attachment_draft(
    *,
    attachments: Any,
    workspace_root: Any,
    journal: "DraftJournal | None",
    account: str | None,
    lease_id: str | None,
    conversation_id: str | None,
    lock_root: Any,
) -> tuple[Any, str, tuple[Any, ...]]:
    """Bind workspace / journal / lease / account, then read the files (in this order)."""
    from . import draft_attachments as da

    root, bound_account = da.bind_attachment_mode(
        workspace_root=workspace_root,
        journal=journal,
        account=account,
        lease_id=lease_id,
        conversation_id=conversation_id,
        lock_root=lock_root,
    )
    return root, bound_account, da.load_attachments(root, attachments)


_REPLY_SUBJECT_PREFIX_RE = re.compile(r"^\s*(?:re|aw)\s*:", re.IGNORECASE)
_FORWARD_SUBJECT_PREFIX_RE = re.compile(r"^\s*(?:re|aw|fwd?|wg)\s*:", re.IGNORECASE)


def _subject_has_reply_prefix(subject: str) -> bool:
    return bool(_REPLY_SUBJECT_PREFIX_RE.match(str(subject)))


def _reply_subject(subject: str) -> str:
    text = str(subject)
    return text if _REPLY_SUBJECT_PREFIX_RE.match(text) else f"Re: {text}"


def _forward_subject(subject: str) -> str:
    text = str(subject)
    return text if _FORWARD_SUBJECT_PREFIX_RE.match(text) else f"Fwd: {text}"


def _has_threading_references(references: Any) -> bool:
    if references is None:
        return False
    if isinstance(references, str):
        return bool(references.strip())
    if isinstance(references, (list, tuple)):
        return any(isinstance(item, str) and item.strip() for item in references)
    return bool(references)


def _apply_reply_guard(
    subject: str,
    in_reply_to: str | None,
    references: Any,
    allow_unthreaded: bool,
) -> bool:
    """Fail closed for a Re:/AW: subject without threading headers unless overridden."""
    if not _subject_has_reply_prefix(subject):
        return False
    if (in_reply_to is not None and str(in_reply_to).strip()) or _has_threading_references(references):
        return False
    if not allow_unthreaded:
        raise DraftError(
            DRAFT_UNTHREADED_REPLY_REFUSED_REASON,
            "A draft whose Subject starts with Re:/AW: must carry In-Reply-To/References threading "
            f"headers (use save-reply-draft or pass them explicitly); refusing ({DRAFT_UNTHREADED_REPLY_REFUSED_REASON}).",
        )
    return True


def _request_fingerprint(
    *,
    subject: str,
    to: str,
    body: str,
    cc: str | None,
    bcc: str | None,
    from_addr: str | None,
    in_reply_to: str | None,
    references: str | None,
    message_id: str | None,
    date: str | None,
    attachment_metas: list[dict[str, Any]],
) -> str:
    payload = {
        "subject": str(subject),
        "to": str(to),
        "body": str(body),
        "cc": str(cc) if cc else "",
        "bcc": str(bcc) if bcc else "",
        "from_addr": str(from_addr) if from_addr else "",
        "in_reply_to": str(in_reply_to) if in_reply_to else "",
        "references": str(references) if references else "",
        "message_id": normalize_message_id(message_id) if message_id else None,
        "date": str(date) if date else None,
        "attachments": attachment_metas,
    }
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _idempotency_lookup(
    journal: "DraftJournal | None", key: str | None, fingerprint: str
) -> dict[str, Any] | None:
    if not key:
        return None
    if journal is None:
        raise DraftError(
            DRAFT_JOURNAL_WRITE_FAILED_REASON,
            "An idempotency key requires a draft journal to persist retry state; refusing.",
        )
    entry = journal.idempotency_entry(key)
    if entry is None:
        return None
    if entry.get("fingerprint") != fingerprint:
        raise DraftError(
            DRAFT_IDEMPOTENCY_CONFLICT_REASON,
            "The idempotency key was already used for a different draft payload; refusing "
            f"({DRAFT_IDEMPOTENCY_CONFLICT_REASON}).",
        )
    if entry.get("status") != "verified" or not isinstance(entry.get("envelope"), dict):
        raise DraftError(
            DRAFT_IDEMPOTENCY_STATE_AMBIGUOUS_REASON,
            "The idempotency key names a draft whose state is not proven verified; refusing a "
            f"duplicate APPEND ({DRAFT_IDEMPOTENCY_STATE_AMBIGUOUS_REASON}).",
        )
    reused = dict(entry["envelope"])
    reused["idempotency_reused"] = True
    return reused


def _idempotency_record(
    journal: "DraftJournal | None",
    key: str | None,
    fingerprint: str,
    *,
    status: str,
    message_id: str | None = None,
    envelope: dict[str, Any] | None = None,
    reason: str | None = None,
) -> None:
    if not key or journal is None:
        return
    try:
        journal.record_idempotency(
            key,
            fingerprint=fingerprint,
            status=status,
            message_id=message_id,
            envelope=envelope,
            reason=reason,
        )
    except OSError:
        if status == "verified":
            raise DraftPartialError(
                DRAFT_JOURNAL_WRITE_FAILED_REASON,
                "The draft was appended and verified but the idempotency record could not be written; "
                "reconcile manually.",
                new_envelope=envelope,
            ) from None
        if status == "pending":
            raise DraftError(
                DRAFT_JOURNAL_WRITE_FAILED_REASON,
                "The draft journal could not persist the idempotency intent; nothing was appended.",
            ) from None


def _save_composed_draft(
    subject: str,
    to: str,
    body: str,
    *,
    from_addr: str | None,
    cc: str | None,
    bcc: str | None,
    date: str | None,
    message_id: str | None,
    in_reply_to: str | None,
    references: Any,
    folder: str | None,
    account: str | None,
    journal: "DraftJournal | None",
    folders: Iterable[Any] | None,
    attachments: Sequence[Any] | None,
    workspace_root: Any,
    lease_id: str | None,
    conversation_id: str | None,
    lock_root: Any,
    idempotency_key: str | None,
    unthreaded_override: bool,
    encoded_headers: bool,
    action: str,
) -> dict[str, Any]:
    from . import draft_attachments as da
    from . import mime as mime_compiler

    _check_attachments_argument(attachments)
    effective_references = mime_compiler.format_references(
        references, in_reply_to if encoded_headers else None
    )
    extra_result = {"unthreaded_override": True} if unthreaded_override else None

    if attachments:
        root, bound_account, prepared = _prepare_attachment_draft(
            attachments=attachments,
            workspace_root=workspace_root,
            journal=journal,
            account=account,
            lease_id=lease_id,
            conversation_id=conversation_id,
            lock_root=lock_root,
        )
        if from_addr is None:
            resolved_from = himalaya.resolve_himalaya_account_email(bound_account)
            if resolved_from:
                from_addr = resolved_from
        metas = [da.attachment_meta(item) for item in prepared]
        fingerprint = _request_fingerprint(
            subject=subject,
            to=to,
            body=body,
            cc=cc,
            bcc=bcc,
            from_addr=from_addr,
            in_reply_to=in_reply_to,
            references=effective_references,
            message_id=message_id,
            date=date,
            attachment_metas=metas,
        )
        reused = _idempotency_lookup(journal, idempotency_key, fingerprint)
        if reused is not None:
            return reused
        raw_message, normalized_id, date_header = mime_compiler.build_message(
            subject,
            to,
            body,
            from_addr=from_addr,
            cc=cc,
            bcc=bcc,
            date=date,
            message_id=message_id,
            in_reply_to=in_reply_to,
            references=references,
            attachments=prepared,
            raw_utf8_headers=not encoded_headers,
            append_reply_to_references=encoded_headers,
        )
        target_folder = folder or resolve_drafts_folder(account=bound_account, folders=folders)
        _idempotency_record(
            journal, idempotency_key, fingerprint, status="pending", message_id=normalized_id
        )
        try:
            result = _append_and_verify(
                raw_message=raw_message,
                normalized_id=normalized_id,
                date_header=date_header,
                subject=subject,
                to=to,
                body=body,
                cc=cc,
                bcc=bcc,
                from_addr=from_addr,
                in_reply_to=in_reply_to,
                references=effective_references,
                prepared=prepared,
                folder=target_folder,
                account=bound_account,
                journal=journal,
                action=action,
                record_item=True,
                extra_result=extra_result,
            )
        except BaseException as exc:
            reason = getattr(exc, "reason_code", type(exc).__name__)
            _idempotency_record(
                journal,
                idempotency_key,
                fingerprint,
                status="unverified",
                message_id=normalized_id,
                reason=str(reason),
            )
            raise
        _idempotency_record(
            journal,
            idempotency_key,
            fingerprint,
            status="verified",
            message_id=normalized_id,
            envelope=result,
        )
        return result

    if from_addr is None:
        resolved_from = himalaya.resolve_himalaya_account_email(account)
        if resolved_from:
            from_addr = resolved_from
    fingerprint = _request_fingerprint(
        subject=subject,
        to=to,
        body=body,
        cc=cc,
        bcc=bcc,
        from_addr=from_addr,
        in_reply_to=in_reply_to,
        references=effective_references,
        message_id=message_id,
        date=date,
        attachment_metas=[],
    )
    reused = _idempotency_lookup(journal, idempotency_key, fingerprint)
    if reused is not None:
        return reused
    raw_message, normalized_id, date_header = mime_compiler.build_message(
        subject,
        to,
        body,
        from_addr=from_addr,
        cc=cc,
        bcc=bcc,
        date=date,
        message_id=message_id,
        in_reply_to=in_reply_to,
        references=references,
        raw_utf8_headers=not encoded_headers,
        append_reply_to_references=encoded_headers,
    )
    target_folder = folder or resolve_drafts_folder(account=account, folders=folders)
    _idempotency_record(
        journal, idempotency_key, fingerprint, status="pending", message_id=normalized_id
    )
    stdin_payload = raw_message.encode("utf-8") + _STDIN_TRANSPORT_TERMINATOR
    try:
        himalaya.run_himalaya(
            ["message", "save", "-o", "plain", "-f", target_folder],
            account=account,
            stdin_bytes=stdin_payload,
            stdin_v1_terminator=_STDIN_TRANSPORT_TERMINATOR,
            max_retries=1,
        )
    except himalaya.HimalayaInvocationError as exc:
        _idempotency_record(
            journal,
            idempotency_key,
            fingerprint,
            status="unverified",
            message_id=normalized_id,
            reason=str(exc.reason_code),
        )
        # Only the classified fail-loud runtime error becomes a ``DraftError``;
        # programming errors (e.g. ``ValueError`` about a bad contract) keep
        # propagating unchanged so they are never masked as a save failure.
        raise DraftError(
            DRAFT_SAVE_FAILED_REASON,
            f"Draft APPEND to folder '{target_folder}' failed ({exc.reason_code}); "
            "no verification or journal write was attempted.",
        ) from exc
    needs_semantic_readback = bool(
        encoded_headers or in_reply_to is not None or effective_references is not None
    )
    expected_in_reply_to = (
        mime_compiler.format_references(None, in_reply_to) if in_reply_to is not None else None
    )
    try:
        envelope = _resolve_saved_envelope(
            target_folder, normalized_id, subject, to, date_header, account
        )
        if needs_semantic_readback:
            _verify_text_saved_draft(
                envelope,
                folder=target_folder,
                account=account,
                normalized_id=normalized_id,
                subject=subject,
                to=to,
                body=body,
                cc=cc,
                bcc=bcc,
                from_addr=from_addr,
                date_header=date_header,
                in_reply_to=expected_in_reply_to,
                references=effective_references,
            )
            envelope["verified"] = "content"
    except BaseException as exc:
        _idempotency_record(
            journal,
            idempotency_key,
            fingerprint,
            status="unverified",
            message_id=normalized_id,
            reason=getattr(exc, "reason_code", type(exc).__name__),
        )
        raise
    if unthreaded_override:
        envelope["unthreaded_override"] = True
    if journal is not None:
        journal.record(
            action=action,
            envelope_id=envelope["envelope_id"],
            folder=target_folder,
            subject=subject,
            to=to,
            date=date_header,
        )
    _idempotency_record(
        journal,
        idempotency_key,
        fingerprint,
        status="verified",
        message_id=normalized_id,
        envelope=envelope,
    )
    return envelope


def save_draft(
    subject: str,
    to: str,
    body: str,
    *,
    folder: str | None = None,
    account: str | None = None,
    cc: str | None = None,
    bcc: str | None = None,
    in_reply_to: str | None = None,
    references: Any = None,
    allow_unthreaded: bool = False,
    idempotency_key: str | None = None,
    from_addr: str | None = None,
    date: str | None = None,
    message_id: str | None = None,
    journal: "DraftJournal | None" = None,
    folders: Iterable[Any] | None = None,
    attachments: Sequence[Any] | None = None,
    workspace_root: Any = None,
    lease_id: str | None = None,
    conversation_id: str | None = None,
    lock_root: Any = None,
) -> dict[str, Any]:
    """Append a UTF-8 draft into the (resolved) Drafts folder through stdin.

    Returns the envelope ``{envelope_id, folder, subject, to, date, message_id}``.

    With a non-empty ``attachments`` list (see ``core.draft_attachments``) the draft is built as
    ``multipart/mixed`` and saved in *attachment mode*: workspace root, journal, a real workspace
    lease and the workspace-bound account are mandatory and checked before any file is read; the
    files are read bounded and zone-confined; the size limits are enforced before the single
    APPEND (still the same binary stdin path, never retried); success needs a semantic
    read-back of exactly one stored message (headers, text, attachment count / name / MIME /
    decoded SHA-256).  The result then also carries ``attachment_count``, ``attachments``,
    ``size_bytes`` and ``verified = "content"``.

    Optional ``cc`` / ``bcc`` and explicit threading headers (``in_reply_to``,
    ``references``) are supported.  A Re:/AW: Subject without threading headers fails
    closed (``draft_unthreaded_reply_refused``) unless ``allow_unthreaded`` overrides
    it explicitly.  A supplied ``idempotency_key`` (persisted in the draft journal)
    returns the verified draft of a safe retry and fails closed on conflict or an
    unverified prior state.  When ``from_addr`` is omitted the bound account's
    configured email is used.
    """
    unthreaded_override = _apply_reply_guard(subject, in_reply_to, references, allow_unthreaded)
    return _save_composed_draft(
        subject,
        to,
        body,
        from_addr=from_addr,
        cc=cc,
        bcc=bcc,
        date=date,
        message_id=message_id,
        in_reply_to=in_reply_to,
        references=references,
        folder=folder,
        account=account,
        journal=journal,
        folders=folders,
        attachments=attachments,
        workspace_root=workspace_root,
        lease_id=lease_id,
        conversation_id=conversation_id,
        lock_root=lock_root,
        idempotency_key=idempotency_key,
        unthreaded_override=unthreaded_override,
        encoded_headers=False,
        action="save_draft",
    )


def save_raw_draft(
    raw_eml: Any,
    *,
    folder: str | None = None,
    account: str | None = None,
    journal: "DraftJournal | None" = None,
    folders: Iterable[Any] | None = None,
    workspace_root: Any = None,
    lease_id: str | None = None,
    conversation_id: str | None = None,
    lock_root: Any = None,
) -> dict[str, Any]:
    """Append one prepared ``.eml`` (``raw_eml``: workspace-relative zone path) as an unsent draft.

    Raw-EML import (issue #18) on the existing verified stdin APPEND -- there is no second writer:
    the file is bound like an attachment-mode draft (workspace root, journal, a real workspace lease and
    the workspace-bound account are checked *before* the file is read), read bounded and link-free,
    validated against the strict profile of ``core.draft_raw_eml`` (RFC 5322 header block, unique
    ``Message-ID``, flat text + attachments structure, 10 MiB / 5 x 3 MiB limits) and normalized to
    canonical CRLF lines.  ``_append_and_verify`` then proves the Message-ID is absent from the target
    folder, journals the intent, performs exactly ONE ``message save`` (never retried; an uncertain
    outcome is journaled, not repeated) and succeeds only when the single stored message matches the
    prepared one semantically (header sequence, text, attachment name / type / size / SHA-256).  The
    result carries the usual envelope plus ``source`` (path, line-ending form, source / normalized
    SHA-256) and ``verified = "content"``.
    """
    from . import draft_attachments as da
    from . import draft_raw_eml as dre

    root, bound_account = da.bind_attachment_mode(
        workspace_root=workspace_root,
        journal=journal,
        account=account,
        lease_id=lease_id,
        conversation_id=conversation_id,
        lock_root=lock_root,
    )
    prepared = dre.load_raw_eml(root, raw_eml)
    target_folder = folder or resolve_drafts_folder(account=bound_account, folders=folders)
    source = {
        "path": prepared.source_path,
        "line_endings": prepared.line_endings,
        "normalized": prepared.normalized,
        "source_sha256": prepared.source_sha256,
        "normalized_sha256": prepared.normalized_sha256,
    }
    return _append_and_verify(
        raw_message=dre.encode_headers_for_append(prepared.text),
        normalized_id=prepared.message_id,
        date_header=prepared.date,
        subject=prepared.subject,
        to=prepared.to,
        body="",
        cc=None,
        from_addr=None,
        prepared=prepared.attachments,
        folder=target_folder,
        account=bound_account,
        journal=journal,
        action="save_raw_draft",
        record_item=True,
        extra_attempt={
            "source_path": prepared.source_path,
            "source_line_endings": prepared.line_endings,
            "source_sha256": prepared.source_sha256,
            "normalized_sha256": prepared.normalized_sha256,
        },
        verify=lambda stored: dre.compare_stored_raw(stored, prepared),
        extra_result={"source": source},
    )


def _parse_source_spec(source: Any) -> tuple[str, str]:
    if not isinstance(source, str) or not source.strip() or "/" not in source:
        raise DraftError(
            DRAFT_SOURCE_INVALID_REASON,
            "The source must be '<folder>/<envelope-id>'; refusing "
            f"({DRAFT_SOURCE_INVALID_REASON}).",
        )
    folder, envelope_id = source.rsplit("/", 1)
    if (
        not folder.strip()
        or not envelope_id.strip()
        or folder != folder.strip()
        or envelope_id != envelope_id.strip()
        or "/" in envelope_id
        or any(ord(character) < 32 for character in folder + envelope_id)
    ):
        raise DraftError(
            DRAFT_SOURCE_INVALID_REASON,
            "The source must be '<folder>/<envelope-id>' with non-empty parts; refusing "
            f"({DRAFT_SOURCE_INVALID_REASON}).",
        )
    return folder, envelope_id


def _read_source_message(source: Any, *, account: str | None) -> dict[str, Any]:
    from . import draft_attachments as da

    folder, envelope_id = _parse_source_spec(source)
    try:
        raw = himalaya.fetch_raw_message_eml(
            envelope_id, folder=folder, account=account, max_bytes=da.MAX_READBACK_BYTES
        )
    except Exception as exc:  # noqa: BLE001 - classified source failure, no backend text
        himalaya.raise_if_transport_blocked(exc)
        raise DraftError(
            DRAFT_SOURCE_INVALID_REASON,
            "The source message could not be read for the derived draft; refusing "
            f"({DRAFT_SOURCE_INVALID_REASON}).",
        ) from None
    try:
        message = email.message_from_bytes(raw, policy=email.policy.SMTPUTF8)
    except Exception:  # noqa: BLE001
        message = None
    if message is None:
        raise DraftError(
            DRAFT_SOURCE_INVALID_REASON,
            "The source message could not be parsed for the derived draft; refusing "
            f"({DRAFT_SOURCE_INVALID_REASON}).",
        )

    def header(name: str) -> str:
        try:
            return str(message.get(name) or "").strip()
        except Exception:  # noqa: BLE001
            return ""

    raw_mid = header("Message-ID")
    if not raw_mid:
        raise DraftError(
            DRAFT_SOURCE_INVALID_REASON,
            "The source message has no Message-ID; threading cannot be preserved "
            f"({DRAFT_SOURCE_INVALID_REASON}).",
        )
    body_text = ""
    try:
        body_part = message.get_body(preferencelist=("plain", "html"))
        if body_part is not None:
            content = body_part.get_content()
            body_text = content if isinstance(content, str) else str(content or "")
    except Exception:  # noqa: BLE001
        body_text = ""
    body_text = body_text.replace("\r\n", "\n").replace("\r", "\n")
    return {
        "folder": folder,
        "envelope_id": envelope_id,
        "raw_message_id": raw_mid,
        "message_id": normalize_message_id(raw_mid),
        "subject": header("Subject"),
        "from": header("From"),
        "reply_to": header("Reply-To"),
        "to": header("To"),
        "cc": header("Cc"),
        "date": header("Date"),
        "in_reply_to": header("In-Reply-To"),
        "references": header("References"),
        "body": body_text,
    }


def _address_pairs(value: Any) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    for name, address in email.utils.getaddresses([str(value or "")]):
        if address:
            pairs.append((name, address))
    return pairs


def _format_address_pairs(pairs: Iterable[tuple[str, str]]) -> str:
    rendered: list[str] = []
    for name, address in pairs:
        if name:
            rendered.append(email.utils.formataddr((name, address)))
        else:
            rendered.append(address)
    return ", ".join(rendered)


def _source_block(source: dict[str, Any], *, marker: str) -> str:
    body_text = str(source.get("body") or "").rstrip("\n")
    lines = [
        f"----- {marker} -----",
        f"From: {source['from']}",
        f"Date: {source['date']}",
        f"To: {source['to']}",
        f"Subject: {source['subject']}",
        "",
        body_text,
    ]
    return "\n".join(lines)


def _compose_body_with_source(body: str, source: dict[str, Any], *, marker: str) -> str:
    new_text = str(body or "").replace("\r\n", "\n").replace("\r", "\n").rstrip("\n")
    block = _source_block(source, marker=marker)
    if not new_text:
        return block
    return f"{new_text}\n\n{block}"


def save_reply_draft(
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
    journal: "DraftJournal | None" = None,
    folders: Iterable[Any] | None = None,
    attachments: Sequence[Any] | None = None,
    workspace_root: Any = None,
    lease_id: str | None = None,
    conversation_id: str | None = None,
    lock_root: Any = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """Compose and append a reply draft derived from ``<folder>/<envelope-id>``.

    ``To`` is the source Reply-To (else From), ``Cc`` the source Cc without the
    account's own address / duplicates, the Subject keeps an existing Re:/AW:
    prefix or gains ``Re:``.  ``In-Reply-To`` is the exact raw source
    Message-ID and ``References`` carries the source chain with the source id
    appended when absent.  A fresh Message-ID is generated unless supplied.  The
    new text stays on top of a deterministic original-message block.
    """
    from . import mime as mime_compiler

    source_message = _read_source_message(source, account=account)
    effective_from = from_addr or himalaya.resolve_himalaya_account_email(account)
    reply_pairs = _address_pairs(source_message["reply_to"]) or _address_pairs(source_message["from"])
    to_value = _format_address_pairs(reply_pairs) or source_message["from"]
    own_addresses = {
        address.lower()
        for _name, address in _address_pairs(effective_from or "")
    }
    seen_addresses = {address.lower() for _name, address in reply_pairs} | own_addresses
    cc_pairs: list[tuple[str, str]] = []
    for name, address in _address_pairs(source_message["cc"]):
        key = address.lower()
        if key in seen_addresses:
            continue
        seen_addresses.add(key)
        cc_pairs.append((name, address))
    cc_value = cc if cc is not None else (_format_address_pairs(cc_pairs) or None)
    subject_value = _reply_subject(source_message["subject"])
    references = mime_compiler.split_reference_ids(source_message["references"])
    return _save_composed_draft(
        subject_value,
        to_value,
        _compose_body_with_source(body, source_message, marker="Ursprüngliche Nachricht"),
        from_addr=effective_from,
        cc=cc_value,
        bcc=bcc,
        date=date,
        message_id=message_id,
        in_reply_to=source_message["raw_message_id"],
        references=references,
        folder=folder,
        account=account,
        journal=journal,
        folders=folders,
        attachments=attachments,
        workspace_root=workspace_root,
        lease_id=lease_id,
        conversation_id=conversation_id,
        lock_root=lock_root,
        idempotency_key=idempotency_key,
        unthreaded_override=False,
        encoded_headers=True,
        action="save_reply_draft",
    )


def save_forward_draft(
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
    journal: "DraftJournal | None" = None,
    folders: Iterable[Any] | None = None,
    attachments: Sequence[Any] | None = None,
    workspace_root: Any = None,
    lease_id: str | None = None,
    conversation_id: str | None = None,
    lock_root: Any = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """Compose and append a forward draft derived from ``<folder>/<envelope-id>``.

    No ``In-Reply-To``/``References`` headers are emitted.  The Subject keeps an
    existing Fwd:/Re:/AW: prefix or gains ``Fwd:``; the explicit ``to`` is the
    recipient and the body carries a ``Weitergeleitete Nachricht`` block with
    the original headers and text below the new text.
    """
    source_message = _read_source_message(source, account=account)
    effective_from = from_addr or himalaya.resolve_himalaya_account_email(account)
    subject_value = _forward_subject(source_message["subject"])
    return _save_composed_draft(
        subject_value,
        to,
        _compose_body_with_source(body, source_message, marker="Weitergeleitete Nachricht"),
        from_addr=effective_from,
        cc=cc,
        bcc=bcc,
        date=date,
        message_id=message_id,
        in_reply_to=None,
        references=None,
        folder=folder,
        account=account,
        journal=journal,
        folders=folders,
        attachments=attachments,
        workspace_root=workspace_root,
        lease_id=lease_id,
        conversation_id=conversation_id,
        lock_root=lock_root,
        idempotency_key=idempotency_key,
        unthreaded_override=False,
        encoded_headers=True,
        action="save_forward_draft",
    )


def list_drafts(
    *,
    folder: str | None = None,
    account: str | None = None,
    folders: Iterable[Any] | None = None,
) -> list[dict[str, Any]]:
    """Return a read-only verified list of drafts with attachment inventory.

    The target Drafts folder is resolved when ``folder`` is omitted; the
    envelope listing is read, and each draft's raw message is fetched bounded
    and parsed to expose subject / to / date, raw + normalized Message-ID and
    the attachment inventory (file name, content type, size, SHA-256).  This
    function performs no mailbox mutation and writes no journal.
    """
    from . import draft_attachments as da

    target_folder = folder or resolve_drafts_folder(account=account, folders=folders)
    output = himalaya.run_himalaya(
        [
            "-o", "json", "envelope", "list", "-f", target_folder,
            "-s", str(himalaya.UNIQUE_LOOKUP_ENVELOPE_WINDOW),
        ],
        account=account,
        timeout=30,
        max_retries=2,
    )
    if himalaya.profile_of(output) == himalaya.PROFILE_V3:
        entries, _next_page = himalaya.decode_v3_envelope_output(output)
    else:
        text = output
        if "[" in text:
            text = text[text.find("["):]
        parsed_entries = json.loads(text)
        entries = [entry for entry in parsed_entries if isinstance(entry, dict)]
    result: list[dict[str, Any]] = []
    for entry in entries:
        envelope_id = str(entry.get("id", ""))
        if not envelope_id:
            continue
        raw_eml = himalaya.fetch_raw_message_eml(
            envelope_id, folder=target_folder, account=account, max_bytes=da.MAX_READBACK_BYTES
        )
        message = email.message_from_bytes(raw_eml, policy=email.policy.SMTPUTF8)
        raw_mid = str(message.get("Message-ID") or "").strip()
        attachments: list[dict[str, Any]] = []
        for part in message.iter_attachments():
            payload = part.get_payload(decode=True)
            if not isinstance(payload, bytes):
                payload = b""
            attachments.append(
                {
                    "filename": part.get_filename() or "",
                    "content_type": part.get_content_type(),
                    "size": len(payload),
                    "sha256": hashlib.sha256(payload).hexdigest(),
                }
            )
        result.append(
            {
                "envelope_id": envelope_id,
                "folder": target_folder,
                "subject": str(message.get("Subject") or ""),
                "to": str(message.get("To") or ""),
                "date": str(message.get("Date") or ""),
                "message_id": normalize_message_id(raw_mid) if raw_mid else "",
                "raw_message_id": raw_mid,
                "attachments": attachments,
            }
        )
    return result


def validate_raw_draft(eml: Any, *, workspace_root: Any) -> dict[str, Any]:
    """Purely validate one workspace zone ``.eml`` without any mailbox mutation.

    Uses the existing Raw-EML profile / reader (bounded zone path, header and
    MIME limits) and returns the structured summary (valid, Message-ID,
    subject, to, date, attachment inventory with SHA-256).  No journal or
    other file is written and no mailbox command is started.
    """
    from . import draft_attachments as da
    from . import draft_raw_eml as dre

    prepared = dre.load_raw_eml(workspace_root, eml)
    attachments = [da.attachment_meta(item) for item in prepared.attachments]
    return {
        "valid": True,
        "message_id": prepared.message_id,
        "subject": prepared.subject,
        "to": prepared.to,
        "date": prepared.date,
        "attachment_count": len(attachments),
        "attachments": attachments,
        "line_endings": prepared.line_endings,
        "normalized": prepared.normalized,
        "size_bytes": prepared.size_bytes,
        "source_path": prepared.source_path,
    }


def _delete_draft_v3_uidplus(
    envelope_id: str,
    target_folder: str,
    account: str | None,
    journal: "DraftJournal | None",
) -> dict[str, Any]:
    """ID-selective v3 delete on a UIDPLUS-capable server with guardrails.

    Preflight lists the folder, requires the target present and aborts on any
    foreign ``\\Deleted`` flag.  Exactly one bounded ``imap store`` flags the
    target UID; a post-store listing proves only the target is flagged before the
    one bounded ``imap raw`` ``SELECT "<folder>"`` + ``UID EXPUNGE <uid-set>``
    script runs.  A post-expunge listing proves the target disappeared while all
    other envelopes stayed intact.  Every deviation raises
    ``expunge_selection_failed`` before any further write.
    """
    env_id = str(envelope_id)
    if not env_id.isascii() or not env_id.isdigit():
        raise _selection_failed("preflight", "the target UID is not numeric")
    if (
        not target_folder
        or '"' in target_folder
        or "\\" in target_folder
        or any(ord(char) < 32 for char in target_folder)
    ):
        raise _selection_failed("preflight", "the target folder cannot be expressed in a bounded SELECT script")

    try:
        preflight_entries = _v3_list_folder_entries(target_folder, account)
    except Exception as exc:  # noqa: BLE001 - classified guardrail failure
        himalaya.raise_if_transport_blocked(exc)
        raise _selection_failed("preflight", "the target folder could not be listed") from None
    preflight_ids = [str(entry.get("id", "")) for entry in preflight_entries]
    if preflight_ids.count(env_id) != 1:
        raise _selection_failed("preflight", "the target envelope is missing or ambiguous in the folder")
    foreign_deleted = [
        str(entry.get("id", ""))
        for entry in preflight_entries
        if str(entry.get("id", "")) != env_id and _entry_is_deleted(entry)
    ]
    if foreign_deleted:
        raise _selection_failed(
            "preflight", "foreign envelopes already carry the \\Deleted flag"
        )

    himalaya.run_himalaya(
        [
            "imap", "store", "-f", target_folder,
            "+FLAGS.SILENT", "(\\Deleted)", env_id,
        ],
        account=account,
    )

    try:
        post_store_entries = _v3_list_folder_entries(target_folder, account)
    except Exception as exc:  # noqa: BLE001 - classified guardrail failure
        himalaya.raise_if_transport_blocked(exc)
        raise _selection_failed("post-store", "the flagged state could not be verified") from None
    flagged_ids = sorted(
        str(entry.get("id", ""))
        for entry in post_store_entries
        if _entry_is_deleted(entry)
    )
    if flagged_ids != [env_id]:
        raise _selection_failed(
            "post-store", "the \\Deleted flag is not set on exactly the target UID"
        )

    expunge_script = f'SELECT "{target_folder}"\r\nUID EXPUNGE {env_id}'
    himalaya.run_himalaya(["imap", "raw", expunge_script], account=account)

    try:
        post_expunge_entries = _v3_list_folder_entries(target_folder, account)
    except Exception as exc:  # noqa: BLE001 - classified guardrail failure
        himalaya.raise_if_transport_blocked(exc)
        raise _selection_failed("post-expunge", "the post-expunge folder state could not be listed") from None
    post_expunge_ids = [str(entry.get("id", "")) for entry in post_expunge_entries]
    expected_remaining = [candidate for candidate in preflight_ids if candidate != env_id]
    if env_id in post_expunge_ids:
        raise _selection_failed("post-expunge", "the target UID survived the UID EXPUNGE")
    if any(candidate not in post_expunge_ids for candidate in expected_remaining):
        raise _selection_failed("post-expunge", "a non-target envelope disappeared")
    if any(candidate not in expected_remaining for candidate in post_expunge_ids):
        raise _selection_failed("post-expunge", "the folder contents changed unexpectedly")

    if journal is not None:
        journal.record(action="delete_draft", envelope_id=env_id, folder=target_folder)
    return {
        "envelope_id": env_id,
        "folder": target_folder,
        "deleted": True,
        "expunged": True,
        "expunge_mode": "uidplus",
        "uidplus": True,
        "flagged_uids": [env_id],
        "expunged_uids": [env_id],
    }


def delete_draft(
    envelope_id: str,
    *,
    folder: str | None = None,
    account: str | None = None,
    journal: "DraftJournal | None" = None,
    folders: Iterable[Any] | None = None,
) -> dict[str, Any]:
    """Delete a draft via ``\\Deleted`` + EXPUNGE (never a UID MOVE).

    Under the v1 profile the ``\\Deleted`` system flag is set in place
    (``flag add deleted``) and ``folder expunge`` removes the message;
    ``message delete`` is deliberately not used because it moves a non-trash
    message to the trash folder (UID MOVE).

    Under the resolved Himalaya v3 profile the server ``UIDPLUS`` capability is
    probed explicitly (cached) and an absent capability fails closed with
    ``expunge_uidplus_unsupported`` before any write.  With UIDPLUS, exactly one
    bounded ``imap store`` flags the target UID and one bounded ``imap raw``
    ``SELECT "<folder>"`` + ``UID EXPUNGE <uid-set>`` script removes it after
    preflight/postflight guardrails (``expunge_selection_failed`` on deviation).
    """
    if _resolved_profile_is_v3():
        _require_uidplus_capability(account)
        target_folder = folder or resolve_drafts_folder(account=account, folders=folders)
        return _delete_draft_v3_uidplus(
            str(envelope_id), target_folder, account, journal
        )
    target_folder = folder or resolve_drafts_folder(account=account, folders=folders)
    env_id = str(envelope_id)
    himalaya.run_himalaya(
        ["flag", "add", DELETED_SYSTEM_FLAG, env_id, "-f", target_folder], account=account
    )
    himalaya.run_himalaya(["folder", "expunge", target_folder], account=account)
    if journal is not None:
        journal.record(action="delete_draft", envelope_id=env_id, folder=target_folder)
    return {
        "envelope_id": env_id,
        "folder": target_folder,
        "deleted": True,
        "expunged": True,
    }


def _inspect_old_draft(
    old_id: str,
    folder: str,
    account: str | None,
    *,
    expected_message_id: str | None,
    require_clean: bool,
) -> tuple[str, str, int]:
    """Read the old draft bounded; return ``(normalized Message-ID, subject, non-body part count)``.

    A missing / ambiguous (duplicate) ``Message-ID`` header always makes the old draft unreadable.
    With ``require_clean`` any MIME parser defect does too: attachment freeness must never be
    derived from a defective structure (omitted attachment list).  An explicit list replaces the
    old attachments knowingly and therefore only needs a unique identity.
    """
    from . import draft_attachments as da

    expected = None
    if expected_message_id is not None:
        expected = normalize_message_id(_check_supplied_message_id(expected_message_id))
    try:
        raw = himalaya.fetch_raw_message_eml(
            old_id, folder=folder, account=account, max_bytes=da.MAX_READBACK_BYTES
        )
        message_id, subject, parts, defective = da.describe_stored_message(raw)
        if defective and require_clean:
            raise ValueError("defective MIME structure")
    except Exception as exc:  # noqa: BLE001 - no backend text may reach the error
        himalaya.raise_if_transport_blocked(exc)
        raise DraftError(
            DRAFT_OLD_UNREADABLE_REASON,
            "The old draft could not be read unambiguously (bounded, defect-free); nothing was appended or deleted.",
        ) from None
    if expected is not None and message_id != expected:
        raise DraftError(
            DRAFT_OLD_IDENTITY_MISMATCH_REASON,
            "The draft behind the given envelope id does not carry the expected Message-ID; "
            "nothing was appended or deleted.",
        )
    return message_id, subject, parts


def _replace_with_explicit_attachments(
    old_envelope_id: str,
    subject: str,
    to: str,
    body: str,
    *,
    folder: str | None,
    account: str | None,
    cc: str | None,
    from_addr: str | None,
    date: str | None,
    message_id: str | None,
    journal: "DraftJournal | None",
    folders: Iterable[Any] | None,
    attachments: Any,
    old_message_id: str | None,
    workspace_root: Any,
    lease_id: str | None,
    conversation_id: str | None,
    lock_root: Any,
) -> dict[str, Any]:
    """Replace with the complete desired attachment list (attachment mode, see ``replace_draft``)."""
    old_id = str(old_envelope_id)
    if old_message_id is None:
        raise DraftError(
            DRAFT_OLD_IDENTITY_MISMATCH_REASON,
            "Replacing with an explicit attachment list requires the old draft's Message-ID; refusing.",
        )
    expected_old = normalize_message_id(_check_supplied_message_id(old_message_id))
    _check_attachments_argument(attachments)
    root, bound_account, prepared = _prepare_attachment_draft(
        attachments=attachments,
        workspace_root=workspace_root,
        journal=journal,
        account=account,
        lease_id=lease_id,
        conversation_id=conversation_id,
        lock_root=lock_root,
    )
    raw_message, normalized_id, date_header = build_draft_message(
        subject, to, body, from_addr=from_addr, cc=cc, date=date, message_id=message_id, attachments=prepared
    )
    if normalized_id == expected_old:
        raise DraftError(
            DRAFT_MESSAGE_ID_NOT_UNIQUE_REASON,
            "The new draft must not reuse the old draft's Message-ID; nothing was appended.",
        )
    target_folder = folder or resolve_drafts_folder(account=bound_account, folders=folders)
    _, old_subject, old_parts = _inspect_old_draft(
        old_id, target_folder, bound_account, expected_message_id=expected_old, require_clean=False
    )
    return _finish_replace(
        old_id=old_id,
        expected_old=expected_old,
        old_subject=old_subject,
        old_parts=old_parts,
        raw_message=raw_message,
        normalized_id=normalized_id,
        date_header=date_header,
        subject=subject,
        to=to,
        body=body,
        cc=cc,
        from_addr=from_addr,
        prepared=prepared,
        target_folder=target_folder,
        bound_account=bound_account,
        journal=journal,
        folders=folders,
    )


def _finish_replace(
    *,
    old_id: str,
    expected_old: str,
    old_subject: str,
    old_parts: int,
    raw_message: str,
    normalized_id: str,
    date_header: str,
    subject: str,
    to: str,
    body: str,
    cc: str | None,
    from_addr: str | None,
    prepared: tuple[Any, ...],
    target_folder: str,
    bound_account: str | None,
    journal: "DraftJournal",
    folders: Iterable[Any] | None,
) -> dict[str, Any]:
    """Shared replace tail (explicit AND omitted attachment list): verified append, journal, delete.

    The new mail is appended once and read back semantically; only then the journal item naming both
    ids is written, the old draft is re-resolved by its Message-ID (never by the possibly stale
    transient id) and deleted.  Any unclear result keeps the old draft and is reported honestly.
    """
    new_envelope = _append_and_verify(
        raw_message=raw_message,
        normalized_id=normalized_id,
        date_header=date_header,
        subject=subject,
        to=to,
        body=body,
        cc=cc,
        from_addr=from_addr,
        prepared=prepared,
        folder=target_folder,
        account=bound_account,
        journal=journal,
        action="replace_draft",
        record_item=False,
        extra_attempt={
            "old_envelope_id": old_id,
            "old_message_id": expected_old,
            "old_attachment_count": old_parts,
        },
    )
    try:
        journal.record(
            action="replace_draft",
            envelope_id=new_envelope["envelope_id"],
            folder=target_folder,
            subject=subject,
            to=to,
            date=new_envelope["date"],
            old_envelope_id=old_id,
            crash_window=REPLACE_CRASH_WINDOW,
        )
        journal.record_attempt(normalized_id, status="replace_old_pending_delete")
    except OSError:
        raise DraftPartialError(
            DRAFT_JOURNAL_WRITE_FAILED_REASON,
            f"The new draft was appended and verified (envelope {new_envelope['envelope_id']}) but the journal "
            "could not be updated; the old draft was NOT deleted. Reconcile manually.",
            new_envelope=new_envelope,
        ) from None

    def partial(reason_text: str, status: str) -> DraftPartialError:
        _try_attempt(journal, normalized_id, status=status)
        return DraftPartialError(
            DRAFT_REPLACE_OLD_NOT_DELETED_REASON,
            f"The new draft (envelope {new_envelope['envelope_id']}) is appended and verified, but the old "
            f"draft was not deleted: {reason_text}. Both drafts may now exist; the journal names both.",
            new_envelope=new_envelope,
        )

    try:
        old_ids, complete = himalaya.find_envelopes_by_message_id(
            target_folder, expected_old, subject=old_subject, account=bound_account
        )
    except Exception as exc:  # noqa: BLE001
        himalaya.raise_if_transport_blocked(exc)
        old_ids, complete = [], False
    if not complete or len(old_ids) > 1:
        raise partial("the old draft could not be resolved unambiguously", "old_delete_failed")
    result = dict(new_envelope)
    result.update(
        {
            "old_envelope_id": old_id,
            "crash_window": REPLACE_CRASH_WINDOW,
            "replaced": True,
        }
    )
    if not old_ids:
        result.update({"old_deleted": False, "old_status": "old_draft_not_found"})
        _try_attempt(journal, normalized_id, status="replaced", old_status="old_draft_not_found")
        return result
    try:
        delete_result = delete_draft(
            old_ids[0], folder=target_folder, account=bound_account, folders=folders
        )
    except Exception as exc:  # noqa: BLE001 - no backend text in the error
        himalaya.raise_if_transport_blocked(exc)
        if (
            isinstance(exc, DraftError)
            and getattr(exc, "reason_code", None) == EXPUNGE_SELECTION_FAILED_REASON
        ):
            _try_attempt(journal, normalized_id, status="old_delete_failed")
            raise DraftPartialError(
                EXPUNGE_SELECTION_FAILED_REASON,
                f"The new draft (envelope {new_envelope['envelope_id']}) is appended and verified, but the old "
                f"draft was not deleted: {EXPUNGE_SELECTION_FAILED_REASON} during the UIDPLUS delete step "
                f"({str(exc)[:300]}). Both drafts may now exist; the journal names both.",
                new_envelope=new_envelope,
            ) from None
        raise partial("the delete step failed", "old_delete_failed") from None
    result.update({"old_deleted": True, "old_status": "deleted", "resolved_old_envelope_id": old_ids[0]})
    for evidence_key in ("expunge_mode", "uidplus", "flagged_uids", "expunged_uids"):
        if evidence_key in delete_result:
            result[evidence_key] = delete_result[evidence_key]
    if not _try_attempt(journal, normalized_id, status="replaced", old_status="deleted"):
        raise DraftPartialError(
            DRAFT_JOURNAL_WRITE_FAILED_REASON,
            "The replacement completed (new draft verified, old draft deleted) but the journal could not be "
            "updated; reconcile manually.",
            new_envelope=result,
        )
    return result


def replace_draft(
    old_envelope_id: str,
    subject: str,
    to: str,
    body: str,
    *,
    folder: str | None = None,
    account: str | None = None,
    cc: str | None = None,
    from_addr: str | None = None,
    date: str | None = None,
    message_id: str | None = None,
    journal: "DraftJournal | None" = None,
    folders: Iterable[Any] | None = None,
    attachments: Any = ATTACHMENTS_UNSPECIFIED,
    old_message_id: str | None = None,
    workspace_root: Any = None,
    lease_id: str | None = None,
    conversation_id: str | None = None,
    lock_root: Any = None,
) -> dict[str, Any]:
    """Replace a draft: append the new draft first, then delete the old one.

    The new-then-delete order (see ``REPLACE_CRASH_WINDOW``) is deliberate: the
    replacement content is durably appended before the original is removed, so a
    crash can never leave the mailbox without any draft.  When a ``journal`` is
    supplied the entry naming both envelope ids is written *before* the delete
    step starts, so the delete-side orphan window is reconcile-visible.

    ``attachments`` decides what happens to attachments of the old draft:

    * **omitted** (or ``None``): the old draft is read first (bounded); if it carries any
      attachment / non-body part the replace is refused (``draft_replace_would_drop_attachments``)
      and an unreadable old draft is refused too (``draft_old_unreadable``) -- nothing is appended
      or deleted.  Only a provably text-only old draft keeps the former behaviour.
    * **a list** (``[]`` removes all attachments knowingly): the complete desired list is
      authoritative.  Attachment mode applies (workspace binding, real lease, bounded reading,
      size limits, semantic read-back of exactly one stored message), ``old_message_id`` is
      required, and the old draft is deleted only after the new mail was verified and the old
      draft was re-resolved by its Message-ID.

    Under the resolved Himalaya v3 profile the server ``UIDPLUS`` capability is
    probed explicitly **before** any replacement APPEND; an absent capability
    fails closed with ``expunge_uidplus_unsupported`` and starts no write.  With
    UIDPLUS the new draft is appended and verified, then the old target is
    deleted through the same selective ``imap store`` + ``imap raw`` ``UID
    EXPUNGE`` path (preflight/postflight guardrails, ``expunge_selection_failed``
    on deviation).
    """
    if _resolved_profile_is_v3():
        _require_uidplus_capability(account)
    if attachments is not ATTACHMENTS_UNSPECIFIED and attachments is not None:
        return _replace_with_explicit_attachments(
            old_envelope_id,
            subject,
            to,
            body,
            folder=folder,
            account=account,
            cc=cc,
            from_addr=from_addr,
            date=date,
            message_id=message_id,
            journal=journal,
            folders=folders,
            attachments=attachments,
            old_message_id=old_message_id,
            workspace_root=workspace_root,
            lease_id=lease_id,
            conversation_id=conversation_id,
            lock_root=lock_root,
        )
    # Omitted list: the SAME verified replace as for an explicit list, restricted to a provably
    # text-only old draft.  No workspace / lease is involved (no file is read); the journal is
    # mandatory because the append-then-delete window needs a reconcile trail.
    if journal is None:
        raise DraftError(
            "draft_binding_failed",
            "Replacing a draft needs a draft journal (reconcile trail for the append-then-delete window); refusing.",
        )
    old_id = str(old_envelope_id)
    expected_old = (
        normalize_message_id(_check_supplied_message_id(old_message_id)) if old_message_id is not None else None
    )
    raw_message, normalized_id, date_header = build_draft_message(
        subject, to, body, from_addr=from_addr, cc=cc, date=date, message_id=message_id
    )
    target_folder = folder or resolve_drafts_folder(account=account, folders=folders)
    old_mid, old_subject, old_parts = _inspect_old_draft(
        old_id, target_folder, account, expected_message_id=expected_old, require_clean=True
    )
    if old_parts:
        raise DraftError(
            DRAFT_REPLACE_WOULD_DROP_ATTACHMENTS_REASON,
            f"The old draft carries {old_parts} attachment / non-body part(s); replacing it without an "
            "explicit attachment list would silently drop them. Pass the complete desired list "
            "(an empty list removes them knowingly). Nothing was appended or deleted.",
        )
    if normalized_id == old_mid:
        raise DraftError(
            DRAFT_MESSAGE_ID_NOT_UNIQUE_REASON,
            "The new draft must not reuse the old draft's Message-ID; nothing was appended.",
        )
    return _finish_replace(
        old_id=old_id,
        expected_old=old_mid,
        old_subject=old_subject,
        old_parts=old_parts,
        raw_message=raw_message,
        normalized_id=normalized_id,
        date_header=date_header,
        subject=subject,
        to=to,
        body=body,
        cc=cc,
        from_addr=from_addr,
        prepared=(),
        target_folder=target_folder,
        bound_account=account,
        journal=journal,
        folders=folders,
    )


class DraftJournal:
    """Atomically persist a draft-operation journal per run.

    The shape mirrors ``BatchRecoveryJournal`` (``schema_version`` /
    ``runs`` / ``items``) but lives in its own file
    (``data/mail-desk/draft-journal.json``); the batch recovery contract is never
    read or written here.
    """

    def __init__(self, data_dir: Path, run_id: str, *, mode: str = "draft", resume: bool = True) -> None:
        self.data_dir = Path(data_dir)
        self.path = self.data_dir / DRAFT_JOURNAL_FILENAME
        self.run_id = str(run_id)
        self.mode = str(mode)
        self._data = self._load()
        runs = self._data.setdefault("runs", {})
        run = runs.get(self.run_id)
        if not isinstance(run, dict):
            run = {
                "run_id": self.run_id,
                "mode": self.mode,
                "status": "running",
                "created_at": utc_now_iso(),
                "updated_at": utc_now_iso(),
                "items": {},
            }
            runs[self.run_id] = run
        run.setdefault("items", {})
        run.setdefault("mode", self.mode)
        if resume and run.get("status") in DRAFT_JOURNAL_TERMINAL_STATUSES:
            run["status"] = "running"
        self._save()

    def _load(self) -> dict[str, Any]:
        if not self.path.exists():
            return {"schema_version": DRAFT_JOURNAL_SCHEMA_VERSION, "runs": {}}
        try:
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise DraftJournalCorruptedError(
                DRAFT_JOURNAL_CORRUPTED_REASON,
                "Draft journal is unreadable; retain it and reconcile manually.",
            ) from exc
        if not isinstance(loaded, dict) or not isinstance(loaded.get("runs"), dict):
            raise DraftJournalCorruptedError(
                DRAFT_JOURNAL_CORRUPTED_REASON,
                "Draft journal has an invalid shape; retain it and reconcile manually.",
            )
        loaded.setdefault("schema_version", DRAFT_JOURNAL_SCHEMA_VERSION)
        return loaded

    @property
    def run(self) -> dict[str, Any]:
        return self._data["runs"][self.run_id]

    def _save(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.run["updated_at"] = utc_now_iso()
        atomic_write_json(self.path, self._data)

    def record(
        self,
        *,
        action: str,
        envelope_id: str,
        folder: str,
        subject: str = "",
        to: str = "",
        date: str = "",
        old_envelope_id: str | None = None,
        crash_window: str | None = None,
    ) -> dict[str, Any]:
        """Record one draft operation keyed by the resulting envelope id."""
        entry: dict[str, Any] = {
            "envelope_id": str(envelope_id),
            "folder": str(folder),
            "subject": str(subject),
            "to": str(to),
            "date": str(date),
            "action": str(action),
            "recorded_at": utc_now_iso(),
        }
        if old_envelope_id is not None:
            entry["old_envelope_id"] = str(old_envelope_id)
        if crash_window is not None:
            entry["crash_window"] = str(crash_window)
        self.run["items"][str(envelope_id)] = entry
        self._save()
        return entry

    def record_attempt(self, message_id: str, *, status: str, **fields: Any) -> dict[str, Any]:
        """Record or update the attempt of one attachment-mode APPEND, keyed by Message-ID.

        Attempts exist before the envelope id is known: ``append_started`` is written before the
        APPEND, so an unknown outcome (timeout, crash) stays reconcile-visible.  Later updates merge
        into the same entry (``append_failed``, ``append_outcome_unknown``, ``appended_unverified``,
        ``saved_verified``, ``replace_old_pending_delete``, ``old_delete_failed``, ``replaced``).
        Entries hold metadata only -- never attachment content.
        """
        key = normalize_message_id(message_id)
        attempts = self.run.setdefault("attempts", {})
        previous = attempts.get(key)
        entry: dict[str, Any] = dict(previous) if isinstance(previous, dict) else {"created_at": utc_now_iso()}
        entry.update(fields)
        entry["message_id"] = key
        entry["status"] = str(status)
        entry["updated_at"] = utc_now_iso()
        attempts[key] = entry
        self._save()
        return entry

    def idempotency_entry(self, key: str) -> dict[str, Any] | None:
        """Return the persisted idempotency record for ``key``, or ``None``."""
        entries = self.run.get("idempotency")
        if not isinstance(entries, dict):
            return None
        entry = entries.get(str(key))
        return dict(entry) if isinstance(entry, dict) else None

    def record_idempotency(
        self,
        key: str,
        *,
        fingerprint: str,
        status: str,
        message_id: str | None = None,
        envelope: dict[str, Any] | None = None,
        reason: str | None = None,
    ) -> dict[str, Any]:
        """Persist one idempotency-key state transition (metadata only, no content)."""
        entries = self.run.setdefault("idempotency", {})
        previous = entries.get(str(key))
        entry: dict[str, Any] = dict(previous) if isinstance(previous, dict) else {"created_at": utc_now_iso()}
        entry["key"] = str(key)
        entry["fingerprint"] = str(fingerprint)
        entry["status"] = str(status)
        if message_id is not None:
            entry["message_id"] = normalize_message_id(message_id)
        if envelope is not None:
            entry["envelope"] = dict(envelope)
        if reason is not None:
            entry["reason"] = str(reason)
        entry["updated_at"] = utc_now_iso()
        entries[str(key)] = entry
        self._save()
        return entry

    def set_run_status(self, status: str) -> None:
        """Set the run status and persist it."""
        self.run["status"] = str(status)
        self._save()

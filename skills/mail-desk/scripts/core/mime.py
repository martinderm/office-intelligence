"""Shared MIME message compiler for mail-desk drafts (Issue #100).

One compiler builds the raw RFC 822 message for ``save_draft``,
``save_reply_draft`` and ``save_forward_draft``.  Two header modes exist:

* the default (Issue #100) mode emits RFC 2047-encoded non-ASCII Subject and
  address display names, while the threading headers ``Message-ID``,
  ``In-Reply-To`` and ``References`` are emitted explicitly, exactly ASCII and
  never RFC 2047 encoded.  Exact case and ``<...>`` form of Message-IDs are
  preserved; ``References`` is de-duplicated case-insensitively in order and
  gets the ``In-Reply-To`` id appended when it is absent.
* the legacy compatibility mode (``raw_utf8_headers=True``) keeps the former
  byte-identical SMTPUTF8 draft builder output that existing callers and
  golden tests pin (raw UTF-8 headers, no RFC 2047).  ``drafts.build_draft_message``
  delegates here with this mode.

Attachments are validated and packed as Base64 ``attachment`` parts with the
same count / size / message limits as ``core.draft_attachments``;
``In-Reply-To``/``References`` never carry encoded words.
"""

from __future__ import annotations

import email.policy
import email.utils
import re
from email.message import EmailMessage
from email.policy import SMTPUTF8
from typing import Any, Iterable, Sequence

from .common import normalize_message_id

#: SMTPUTF8 policy with canonical CRLF line endings for legacy compatibility.
SMTPUTF8_CRLF = SMTPUTF8.clone(linesep="\r\n")

#: Standard 7-bit header policy with CRLF line endings (RFC 2047 headers).
RFC2047_CRLF = email.policy.default.clone(linesep="\r\n")

#: One Message-ID token inside a References/In-Reply-To value.
_ID_TOKEN_RE = re.compile(r"<[^<>]+>|[^\s<>]+")


def _check_header_value(name: str, value: object) -> str:
    from .drafts import _check_header_value as _draft_check

    return _draft_check(name, value)


def _check_supplied_message_id(value: str) -> str:
    from .drafts import _check_supplied_message_id as _draft_check

    return _draft_check(value)


def _threading_token(name: str, value: object) -> str:
    """Validate one threading Message-ID token and keep exact case/brackets."""
    if not isinstance(value, str) or not value.strip() or not value.strip().isascii():
        from .drafts import DraftError

        raise DraftError(
            "draft_header_invalid",
            f"The '{name}' header must carry ASCII Message-ID tokens; refusing.",
        )
    token = _check_header_value(name, value.strip()).strip()
    if any(character.isspace() for character in token):
        from .drafts import DraftError

        raise DraftError(
            "draft_header_invalid",
            f"The '{name}' header contains whitespace inside a Message-ID token; refusing.",
        )
    if not (token.startswith("<") and token.endswith(">")):
        if "<" in token or ">" in token:
            from .drafts import DraftError

            raise DraftError(
                "draft_header_invalid",
                f"The '{name}' header carries a malformed Message-ID token; refusing.",
            )
        token = f"<{token}>"
    return token


def _reference_tokens(value: object) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        raw_items: Iterable[object] = [value]
    elif isinstance(value, (list, tuple)):
        raw_items = value
    else:
        from .drafts import DraftError

        raise DraftError(
            "draft_header_invalid",
            "The 'References' header value must be a string or a list of strings; refusing.",
        )
    tokens: list[str] = []
    for item in raw_items:
        if not isinstance(item, str):
            from .drafts import DraftError

            raise DraftError(
                "draft_header_invalid",
                "The 'References' header value must contain strings; refusing.",
            )
        for match in _ID_TOKEN_RE.findall(item.strip()):
            tokens.append(_threading_token("References", match))
    return tokens


def _dedupe_references(tokens: Iterable[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for token in tokens:
        key = normalize_message_id(token)
        if not key or key in seen:
            continue
        seen.add(key)
        result.append(token)
    return result


def build_references(
    references: object = None,
    in_reply_to: str | None = None,
) -> list[str]:
    """Return the de-duplicated References id list with ``in_reply_to`` appended if absent."""
    tokens = _dedupe_references(_reference_tokens(references))
    if in_reply_to is not None:
        reply_token = _threading_token("In-Reply-To", in_reply_to)
        key = normalize_message_id(reply_token)
        if key and all(normalize_message_id(token) != key for token in tokens):
            tokens.append(reply_token)
    return tokens


def split_reference_ids(value: str) -> list[str]:
    """Split a raw ``References`` header value into exact Message-ID tokens."""
    if not isinstance(value, str) or not value.strip():
        return []
    return _reference_tokens(value)


def format_references(references: object = None, in_reply_to: str | None = None) -> str | None:
    """Return the canonical References header value, or ``None`` when empty."""
    tokens = build_references(references, in_reply_to)
    return " ".join(tokens) if tokens else None


def _attach_parts(message: EmailMessage, attachments: Iterable[Any]) -> None:
    from . import draft_attachments as da

    prepared = tuple(attachments)
    if len(prepared) > da.MAX_ATTACHMENTS:
        raise da.DraftAttachmentError(
            "attachment_count_exceeded",
            f"at most {da.MAX_ATTACHMENTS} attachments are allowed per draft.",
        )
    encoded_lower_bound = 0
    for index, item in enumerate(prepared):
        if not isinstance(item, da.DraftAttachment) or not isinstance(item.data, bytes):
            raise da.DraftAttachmentError(
                "attachment_spec_invalid",
                f"attachment #{index + 1} is not a prepared attachment.",
            )
        da.validate_filename(item.filename, index=index)
        da.validate_content_type(item.content_type, index=index)
        if item.size > da.MAX_ATTACHMENT_BYTES or len(item.data) > da.MAX_ATTACHMENT_BYTES:
            raise da.DraftAttachmentError(
                "attachment_too_large",
                f"attachment #{index + 1} exceeds the {da.MAX_ATTACHMENT_BYTES} byte file limit.",
            )
        encoded_lower_bound += 4 * ((len(item.data) + 2) // 3)
    if encoded_lower_bound > da.MAX_MIME_MESSAGE_BYTES:
        raise da.DraftAttachmentError(
            "message_too_large",
            "the Base64 attachments alone exceed the "
            f"{da.MAX_MIME_MESSAGE_BYTES} byte message limit.",
        )
    for item in prepared:
        maintype, subtype = item.content_type.split("/", 1)
        message.add_attachment(item.data, maintype=maintype, subtype=subtype, filename=item.filename)


def _bounded_serialized(raw_message: str) -> str:
    from . import draft_attachments as da

    if len(raw_message.encode("utf-8")) > da.MAX_MIME_MESSAGE_BYTES:
        raise da.DraftAttachmentError(
            "message_too_large",
            "the serialized MIME message exceeds the "
            f"{da.MAX_MIME_MESSAGE_BYTES} byte limit; nothing was truncated, split or uploaded.",
        )
    return raw_message


def _build_legacy(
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
    references: object,
    attachments: Iterable[Any],
    append_reply_to_references: bool,
) -> tuple[str, str, str]:
    subject_text = _check_header_value("Subject", subject)
    to_text = _check_header_value("To", to)
    cc_text = _check_header_value("Cc", cc) if cc else None
    bcc_text = _check_header_value("Bcc", bcc) if bcc else None
    from_text = _check_header_value("From", from_addr) if from_addr else None
    date_text = _check_header_value("Date", date) if date else None
    in_reply_text = _threading_token("In-Reply-To", in_reply_to) if in_reply_to is not None else None
    references_text = format_references(
        references, in_reply_to if append_reply_to_references else None
    )
    generated_id = _check_supplied_message_id(message_id) if message_id is not None else email.utils.make_msgid()
    normalized_id = normalize_message_id(generated_id)
    date_header = date_text or email.utils.formatdate(localtime=True)

    message = EmailMessage(policy=SMTPUTF8_CRLF)
    if from_text:
        message["From"] = from_text
    message["To"] = to_text
    if cc_text:
        message["Cc"] = cc_text
    if bcc_text:
        message["Bcc"] = bcc_text
    message["Subject"] = subject_text
    message["Date"] = date_header
    message["Message-ID"] = generated_id if str(generated_id).startswith("<") else f"<{generated_id}>"
    if in_reply_text is not None:
        message["In-Reply-To"] = in_reply_text
    if references_text is not None:
        message["References"] = references_text
    message.set_content(str(body), subtype="plain", charset="utf-8")
    prepared = tuple(attachments)
    if prepared:
        _attach_parts(message, prepared)

    raw_message = message.as_string()
    if not raw_message.endswith("\r\n"):
        raw_message += "\r\n"
    return _bounded_serialized(raw_message), normalized_id, date_header


def _build_encoded(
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
    references: object,
    attachments: Iterable[Any],
    append_reply_to_references: bool,
) -> tuple[str, str, str]:
    subject_text = _check_header_value("Subject", subject)
    to_text = _check_header_value("To", to)
    cc_text = _check_header_value("Cc", cc) if cc else None
    bcc_text = _check_header_value("Bcc", bcc) if bcc else None
    from_text = _check_header_value("From", from_addr) if from_addr else None
    date_text = _check_header_value("Date", date) if date else None
    in_reply_text = _threading_token("In-Reply-To", in_reply_to) if in_reply_to is not None else None
    references_text = format_references(
        references, in_reply_to if append_reply_to_references else None
    )
    generated_id = _check_supplied_message_id(message_id) if message_id is not None else email.utils.make_msgid()
    normalized_id = normalize_message_id(generated_id)
    date_header = date_text or email.utils.formatdate(localtime=True)
    message_id_header = generated_id if str(generated_id).startswith("<") else f"<{generated_id}>"

    message = EmailMessage(policy=RFC2047_CRLF)
    if from_text:
        message["From"] = from_text
    message["To"] = to_text
    if cc_text:
        message["Cc"] = cc_text
    if bcc_text:
        message["Bcc"] = bcc_text
    message["Subject"] = subject_text
    message["Date"] = date_header
    # Threading headers are assigned explicitly as ASCII literals after the
    # unstructured headers; the 7-bit policy has no reason to encode them and
    # the exact case / bracket form survives.
    message["Message-ID"] = message_id_header
    if in_reply_text is not None:
        message["In-Reply-To"] = in_reply_text
    if references_text is not None:
        message["References"] = references_text
    # Base64 keeps the decoded body independent from 7-bit line rules and
    # avoids accidentally duplicating header-like text (for example the quoted
    # original Subject line) in the raw message.
    message.set_content(str(body), subtype="plain", charset="utf-8", cte="base64")
    prepared = tuple(attachments)
    if prepared:
        _attach_parts(message, prepared)

    raw_message = message.as_string()
    if not raw_message.endswith("\r\n"):
        raw_message += "\r\n"
    return _bounded_serialized(raw_message), normalized_id, date_header


def build_message(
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
    references: object = None,
    attachments: Sequence[Any] = (),
    raw_utf8_headers: bool = False,
    append_reply_to_references: bool = True,
) -> tuple[str, str, str]:
    """Compile one raw RFC 822 draft message.

    Returns ``(raw_message, normalized_message_id, date_header)``.  The raw
    message uses canonical CRLF line endings and ends with one final CRLF.
    By default non-ASCII Subject / display names are RFC 2047 encoded while
    Message-ID / In-Reply-To / References stay exact ASCII literals.  The
    compatibility flag ``raw_utf8_headers`` selects the legacy SMTPUTF8 builder
    output (raw UTF-8 headers) used by existing callers.
    """
    values = {
        "from_addr": from_addr,
        "cc": cc,
        "bcc": bcc,
        "date": date,
        "message_id": message_id,
        "in_reply_to": in_reply_to,
        "references": references,
        "attachments": attachments,
        "append_reply_to_references": append_reply_to_references,
    }
    if raw_utf8_headers:
        return _build_legacy(subject, to, body, **values)
    return _build_encoded(subject, to, body, **values)


__all__ = [
    "RFC2047_CRLF",
    "SMTPUTF8_CRLF",
    "build_message",
    "build_references",
    "format_references",
    "split_reference_ids",
]

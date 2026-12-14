"""Raw-EML import for the standalone draft API: strict offline profile, CRLF normalization, read-back model.

This module adds **no transport**.  A prepared ``.eml`` is validated here and then appended through the one
existing binary-stdin ``message save`` path of ``core.drafts`` (``save_raw_draft`` reuses
``_append_and_verify``: unique-ID check, journaled intent, ONE APPEND, never retried, semantic read-back).

Supported profile (everything else fails closed with a bounded, content-free reason code):

* one regular ``*.eml`` file below one of the four consumer data zones (never a link or junction), at most
  ``MAX_RAW_EML_BYTES`` (10 MiB) on disk and after normalization;
* valid UTF-8 without NUL and without a bare CR; every line at most ``MAX_LINE_BYTES`` (998) octets.  The
  stdin transport of Himalaya 1.2.0 reads UTF-8 lines, joins them with CRLF and strips every ``\\r``, so
  the message is normalized to canonical CRLF lines *before* the APPEND (exactly one final CRLF is added
  when missing; trailing blank lines are kept) -- the stored message must equal the normalized one;
* a strict RFC 5322 header block: ``name: value`` fields (printable US-ASCII names, no space before the
  colon), folding only by leading space / tab, no control characters (tab excepted) in values, at most
  ``MAX_HEADER_FIELDS`` fields and ``MAX_HEADER_BLOCK_BYTES`` bytes, the header/body separator present;
* exactly one ``Message-ID`` of the plain form ``<dot-atom@hostname>``; ``To`` and ``Date`` present;
  RFC 5322 singleton headers (``From``, ``To``, ``Cc``, ``Bcc``, ``Subject``, ``Date``, ``Sender``,
  ``Reply-To``, ``In-Reply-To``, ``References``, ``Message-ID`` and the MIME headers) at most once;
* structure ``text/plain`` (UTF-8 or US-ASCII; 7bit / 8bit / quoted-printable / base64), or a flat
  ``multipart/mixed`` with that text part first followed by at most ``MAX_ATTACHMENTS`` (5) base64
  ``attachment`` parts of at most ``MAX_ATTACHMENT_BYTES`` (3 MiB decoded) each with a valid, unique
  file name; no preamble / epilogue text, no parser defect, no nested multipart, no ``message/*`` part,
  no HTML / alternative body.

Fidelity is semantic, not byte equality of arbitrary mail: header sequence (names and whitespace-squashed
values), decoded text body and per attachment file name, content type, size and SHA-256 are compared
between the prepared and the stored message.  Error texts carry no file content, caller path or OS text.
"""

from __future__ import annotations

import base64
import binascii
import dataclasses
import datetime
import hashlib
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from email.header import Header, decode_header, make_header
from email.policy import SMTPUTF8
from email.utils import formataddr
from typing import Any
from urllib.parse import unquote_to_bytes

from . import draft_attachments as da
from .common import normalize_message_id

#: Largest accepted ``.eml`` (file as read and message after normalization): 10 MiB, inclusive.
MAX_RAW_EML_BYTES = da.MAX_MIME_MESSAGE_BYTES

#: RFC 5322 hard line limit in octets (excluding the CRLF).
MAX_LINE_BYTES = 998

#: Header budget (fields and bytes of the whole header block).
MAX_HEADER_FIELDS = 100
MAX_HEADER_BLOCK_BYTES = 64 * 1024

#: Hard structural bound on MIME parts (body part + attachment parts), enforced while the boundary
#: delimiters are counted -- before any part header block is parsed or the stdlib parser runs.  The
#: attachment limit (``MAX_ATTACHMENTS``) stays the product limit; this only bounds the work.
MAX_MIME_PARTS = 64

RAW_EML_SUFFIX = ".eml"
_LABEL = "raw EML file"
_MAX_MESSAGE_ID_CHARS = 255

#: Headers that must occur at most once (RFC 5322 3.6 plus the MIME headers the profile reads).
_SINGLETON_HEADERS = frozenset(
    {
        "from", "sender", "reply-to", "to", "cc", "bcc", "message-id", "in-reply-to", "references", "subject",
        "date", "mime-version", "content-type", "content-transfer-encoding", "content-disposition",
    }
)
_ALLOWED_BODY_CHARSETS = frozenset({"utf-8", "us-ascii"})
_BODY_ENCODINGS = frozenset({"7bit", "8bit", "quoted-printable", "base64"})

_FIELD_RE = re.compile(r"([\x21-\x39\x3b-\x7e]+):(.*)", re.DOTALL)
_BARE_CR_RE = re.compile(r"\r(?!\n)")
_ATOM = r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+"
_HOST_LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?"
_MESSAGE_ID_RE = re.compile(rf"<{_ATOM}(?:\.{_ATOM})*@{_HOST_LABEL}(?:\.{_HOST_LABEL})*>")
_BASE64_RE = re.compile(r"[A-Za-z0-9+/]+={0,2}")


class RawEmlError(da.DraftAttachmentError):
    """A fail-closed, content-free Raw-EML validation / reading failure."""


def _fail(reason: str, message: str) -> RawEmlError:
    return RawEmlError(reason, message)


@dataclass(frozen=True)
class PreparedRawEml:
    """A fully validated, normalized message (content never appears in ``repr``)."""

    data: bytes = field(repr=False)
    text: str = field(repr=False)
    message_id: str
    subject: str = field(repr=False)
    to: str = field(repr=False)
    date: str
    attachments: tuple[da.DraftAttachment, ...]
    summary: dict[str, Any] = field(repr=False)
    line_endings: str
    source_sha256: str
    normalized_sha256: str
    size_bytes: int
    source_path: str = ""

    @property
    def normalized(self) -> bool:
        """Whether line-ending normalization changed any byte of the source."""
        return self.source_sha256 != self.normalized_sha256


# ---------------------------------------------------------------------------
# Bytes -> normalized text
# ---------------------------------------------------------------------------

_ASCII_WSP_RE = re.compile(r"[ \t]+")


def _squash(value: str) -> str:
    """Collapse runs of ASCII space / tab only: Unicode whitespace (NBSP, ...) stays significant."""
    return _ASCII_WSP_RE.sub(" ", value).strip(" \t")


def _decode_and_normalize(data: Any) -> tuple[str, str]:
    """Return ``(normalized CRLF text, original line-ending form)``; byte level checks only."""
    if not isinstance(data, bytes):
        raise _fail("raw_eml_invalid", "The raw EML input must be bytes.")
    if not data:
        raise _fail("raw_eml_empty", f"The {_LABEL} is empty.")
    if len(data) > MAX_RAW_EML_BYTES:
        raise _fail("raw_eml_too_large", f"The {_LABEL} exceeds the {MAX_RAW_EML_BYTES} byte limit.")
    if b"\x00" in data:
        raise _fail("raw_eml_nul_byte", f"The {_LABEL} contains a NUL byte; refusing.")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise _fail(
            "raw_eml_not_utf8",
            f"The {_LABEL} is not valid UTF-8; the stdin transport requires UTF-8 and nothing was converted.",
        ) from None
    if _BARE_CR_RE.search(text):
        raise _fail("raw_eml_bare_cr", f"The {_LABEL} contains a bare carriage return; refusing.")
    crlf = text.count("\r\n")
    lf_only = text.count("\n") - crlf
    form = "crlf" if lf_only == 0 else ("lf" if crlf == 0 else "mixed")
    normalized = text.replace("\r\n", "\n").replace("\n", "\r\n")
    if not normalized.endswith("\r\n"):
        normalized += "\r\n"
    if len(normalized.encode("utf-8")) > MAX_RAW_EML_BYTES:
        raise _fail(
            "raw_eml_message_too_large",
            f"The {_LABEL} exceeds the {MAX_RAW_EML_BYTES} byte limit after line-ending normalization.",
        )
    for line in normalized.split("\r\n")[:-1]:
        if len(line) > MAX_LINE_BYTES or (not line.isascii() and len(line.encode("utf-8")) > MAX_LINE_BYTES):
            raise _fail("raw_eml_line_too_long", f"A line of the {_LABEL} exceeds {MAX_LINE_BYTES} octets; refusing.")
    return normalized, form


# ---------------------------------------------------------------------------
# Header block
# ---------------------------------------------------------------------------

def _header_invalid(detail: str, *, part: bool = False) -> RawEmlError:
    if part:
        return _fail(
            "raw_eml_part_header_invalid",
            f"A MIME part header block of the {_LABEL} is invalid ({detail}).",
        )
    return _fail("raw_eml_header_invalid", f"The {_LABEL} has an invalid header block ({detail}).")


def _parse_header_block(lines: list[str], *, part: bool = False) -> tuple[list[tuple[str, str]], int]:
    """Return ``([(field name, unfolded value)], index of the blank separator line)`` or fail closed.

    The same strict rules apply to the message header block and to every MIME part header block; only
    the reason code differs (``raw_eml_header_invalid`` / ``raw_eml_part_header_invalid``).
    """
    fields: list[tuple[str, list[str]]] = []
    block_bytes = 0
    for index, line in enumerate(lines):
        if line == "":
            return [(name, "".join(parts)) for name, parts in fields], index
        block_bytes += len(line.encode("utf-8")) + 2
        if block_bytes > MAX_HEADER_BLOCK_BYTES:
            raise _header_invalid("header block too large", part=part)
        for char in line:
            if char != "\t" and unicodedata.category(char) in ("Cc", "Cs", "Zl", "Zp"):
                raise _header_invalid("control or separator character", part=part)
        if line[0] in " \t":
            if not fields or not line.strip(" \t"):
                raise _header_invalid("misplaced or blank continuation line", part=part)
            fields[-1][1].append(line)
            continue
        match = _FIELD_RE.fullmatch(line)
        if match is None:
            raise _header_invalid("malformed field line", part=part)
        if len(fields) >= MAX_HEADER_FIELDS:
            raise _header_invalid("too many header fields", part=part)
        fields.append((match.group(1), [match.group(2)]))
    raise _header_invalid("header/body separator missing", part=part)


def _split_parts(body_lines: list[str], boundary: str) -> list[list[str]]:
    """Split the lines after the message header block into the line lists of the MIME parts.

    A delimiter is a line that is exactly ``--boundary`` (``--boundary--`` closes), optionally followed by
    spaces / tabs; anything before the first delimiter or after the closing one is not part content.
    The number of parts is bounded by ``MAX_MIME_PARTS`` while delimiters are counted: the 65th
    delimiter stops the scan (``raw_eml_part_count_exceeded``) before another part is collected.
    """
    delimiter, closing = "--" + boundary, "--" + boundary + "--"
    parts: list[list[str]] = []
    current: list[str] | None = None
    for line in body_lines:
        stripped = line.rstrip(" \t")
        if stripped == closing:
            if current is not None:
                parts.append(current)
            return parts
        if stripped == delimiter:
            if current is not None:
                parts.append(current)
            if len(parts) >= MAX_MIME_PARTS:
                raise _fail(
                    "raw_eml_part_count_exceeded",
                    f"The {_LABEL} has more than {MAX_MIME_PARTS} MIME parts; refusing before any part is parsed.",
                )
            current = []
        elif current is not None:
            current.append(line)
    raise _mime_invalid("closing boundary missing")


def _scan_parts(body_lines: list[str], boundary: str) -> list["_Mime"]:
    """Bounded split, strict header block and strict MIME header values of every part."""
    mimes: list[_Mime] = []
    for block in _split_parts(body_lines, boundary):
        fields, _ = _parse_header_block(block, part=True)
        counts = Counter(name.casefold() for name, _ in fields)
        for name, count in counts.items():
            if count > 1 and (name.startswith("content-") or name == "mime-version"):
                raise _header_invalid("a Content-* header occurs more than once", part=True)
        mimes.append(_mime_of(fields))
    return mimes


def _validate_message_id(value: str) -> str:
    text = value.strip(" \t")
    if len(text) > _MAX_MESSAGE_ID_CHARS or _MESSAGE_ID_RE.fullmatch(text) is None:
        raise _fail(
            "raw_eml_message_id_invalid",
            "The Message-ID header is not a single plain <local@domain> identifier; refusing.",
        )
    return normalize_message_id(text)


def _check_list_syntax(text: str, invalid: RawEmlError) -> None:
    """Quote / comment aware scan of an address list: empty elements and stray whitespace.

    Commas, colons and semicolons inside a quoted string or a (nested) comment are ordinary text.
    Outside them an element must not be empty (leading, doubled or trailing comma, ``,;`` in a group)
    and only ASCII space / tab may separate tokens (NBSP and other Unicode whitespace are refused).
    Quotes and comments must be closed.
    """
    index, length, depth, in_quote = 0, len(text), 0, False
    last = "start"  # kind of the previous significant token: start | comma | colon | other
    while index < length:
        char = text[index]
        if in_quote or depth:
            if char == "\\":
                index += 2
                continue
            if in_quote and char == '"':
                in_quote = False
            elif depth and char == "(":
                depth += 1
            elif depth and char == ")":
                depth -= 1
            index += 1
            continue
        if char == '"':
            in_quote, last = True, "other"
        elif char == "(":
            depth = 1
        elif char in " \t":
            pass
        elif char.isspace() or unicodedata.category(char).startswith("Z"):
            raise invalid
        elif char == ",":
            if last != "other":
                raise invalid
            last = "comma"
        elif char == ":":
            last = "colon"
        elif char == ";":
            if last == "comma":
                raise invalid
            last = "other"
        else:
            last = "other"
        index += 1
    if in_quote or depth or last in ("start", "comma"):
        raise invalid


def _validate_address_list(value: str) -> None:
    """``To`` must be a well-formed RFC 5322 address list (mailboxes and groups), ASCII addr-specs."""
    invalid = _fail("raw_eml_address_invalid", "The 'to' header is not a valid RFC 5322 address list; refusing.")
    text = value.strip(" \t")
    _check_list_syntax(text, invalid)
    try:
        header = SMTPUTF8.header_factory("To", text)
        groups = list(header.groups)
        defects = list(header.defects)
        addresses = [address for group in groups for address in group.addresses]
    except Exception:  # noqa: BLE001 - any parser failure is a refusal
        raise invalid from None
    if defects or not groups:
        raise invalid
    for address in addresses:
        if not address.username or not address.domain or not address.addr_spec.isascii():
            raise invalid


_WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_DATE_RE = re.compile(
    r"(?:(?P<dow>[A-Za-z]{3}),[ ]?)?(?P<day>[0-9]{1,2}) (?P<mon>[A-Za-z]{3}) (?P<year>[0-9]{4}) "
    r"(?P<hour>[0-9]{2}):(?P<minute>[0-9]{2})(?::(?P<second>[0-9]{2}))? "
    r"(?P<sign>[+-])(?P<zh>[0-9]{2})(?P<zm>[0-9]{2})"
    r"(?: \((?:[^()\\]|\\.)*\))?"
)


def _validate_date(value: str) -> None:
    """``Date`` must be an RFC 5322 date-time: numeric zone, real calendar date, consistent weekday.

    Obsolete forms (two-digit years, ``GMT`` / ``EST`` zones) are refused; the optional trailing
    comment must be a single unnested parenthesis group.  Years 1900-9999.
    """
    invalid = _fail("raw_eml_date_invalid", "The 'date' header is not a valid RFC 5322 date-time; refusing.")
    match = _DATE_RE.fullmatch(value.strip(" \t"))
    if match is None:
        raise invalid
    month = _MONTHS.index(match["mon"].lower()) + 1 if match["mon"].lower() in _MONTHS else 0
    year = int(match["year"])
    if not month or year < 1900:
        raise invalid
    if int(match["hour"]) > 23 or int(match["minute"]) > 59 or int(match["second"] or 0) > 60:
        raise invalid
    if int(match["zh"]) > 23 or int(match["zm"]) > 59:
        raise invalid
    try:
        day = datetime.date(year, month, int(match["day"]))
    except ValueError:
        raise invalid from None
    if match["dow"] is not None and (
        match["dow"].lower() not in _WEEKDAYS or _WEEKDAYS.index(match["dow"].lower()) != day.weekday()
    ):
        raise invalid


def _check_required_headers(fields: list[tuple[str, str]]) -> dict[str, str]:
    """Singleton / required header rules; returns the squashed value of every singleton present."""
    counts = Counter(name.casefold() for name, _ in fields)
    for name in sorted(set(_SINGLETON_HEADERS) | {n for n in counts if n.startswith("content-")}):
        if counts[name] > 1:
            raise _fail("raw_eml_header_duplicate", f"The header '{name}' occurs more than once; refusing.")
    values = {name.casefold(): _squash(value) for name, value in fields if name.casefold() in _SINGLETON_HEADERS}
    if "message-id" not in values:
        raise _fail("raw_eml_header_missing", "The required header 'message-id' is missing; refusing.")
    for name in ("to", "date"):
        if not values.get(name):
            raise _fail("raw_eml_header_missing", f"The required header '{name}' is missing or empty; refusing.")
    return values


# ---------------------------------------------------------------------------
# Strict MIME header values (RFC 2045 / RFC 2231), independent of the tolerant stdlib getters
# ---------------------------------------------------------------------------

_TOKEN_SPECIALS = frozenset('()<>@,;:\\"/[]?=')
_BOUNDARY_RE = re.compile(r"[0-9A-Za-z'()+_,\-./:=? ]{0,69}[0-9A-Za-z'()+_,\-./:=?]")
_PARAM_NAME_RE = re.compile(r"([^*]+)(?:\*(0|[1-9][0-9]{0,2}))?(\*)?")
_PCT_RE = re.compile(r"(?:[^%]|%[0-9A-Fa-f]{2})*")
_EXTENDED_CHARSETS = frozenset({"utf-8", "us-ascii"})
_MIME_VALUE_HEADERS = ("content-type", "content-disposition", "content-transfer-encoding")


def _value_invalid() -> RawEmlError:
    return _mime_invalid("malformed MIME header value")


def _is_token_char(char: str) -> bool:
    return "!" <= char <= "~" and char not in _TOKEN_SPECIALS


def _parse_structured(value: str, *, with_subtype: bool) -> tuple[str, list[tuple[str, str]]]:
    """Parse ``primary *( ";" name "=" value )`` strictly; returns ``(lower-case primary, [(name, value)])``.

    ``primary`` is ``type/subtype`` (``with_subtype``) or one token.  Values are tokens or quoted strings
    (backslash escapes); whitespace is allowed around ``;`` only (never around ``=``); comments, a dangling
    ``;``, a missing value, a second type and any trailing text are refused.
    """
    length = len(value)

    def skip(index: int) -> int:
        while index < length and value[index] in " \t":
            index += 1
        return index

    def token(index: int) -> int:
        while index < length and _is_token_char(value[index]):
            index += 1
        return index

    start = skip(0)
    end = token(start)
    if end == start:
        raise _value_invalid()
    primary, index = value[start:end], end
    if with_subtype:
        if index >= length or value[index] != "/":
            raise _value_invalid()
        end = token(index + 1)
        if end == index + 1:
            raise _value_invalid()
        primary, index = primary + "/" + value[index + 1:end], end
    params: list[tuple[str, str]] = []
    while True:
        index = skip(index)
        if index >= length:
            break
        if value[index] != ";":
            raise _value_invalid()
        index = skip(index + 1)
        end = token(index)
        if end == index or end >= length or value[end] != "=":
            raise _value_invalid()
        name, index = value[index:end].lower(), end + 1
        if index < length and value[index] == '"':
            index += 1
            chars: list[str] = []
            while True:
                if index >= length:
                    raise _value_invalid()
                char = value[index]
                if char == "\\":
                    if index + 1 >= length:
                        raise _value_invalid()
                    chars.append(value[index + 1])
                    index += 2
                elif char == '"':
                    index += 1
                    break
                else:
                    chars.append(char)
                    index += 1
            params.append((name, "".join(chars)))
        else:
            end = token(index)
            if end == index:
                raise _value_invalid()
            params.append((name, value[index:end]))
            index = end
    return primary.lower(), params


def _decode_extended(value: str, with_charset: bool) -> tuple[str | None, bytes]:
    charset = None
    if with_charset:
        pieces = value.split("'", 2)
        if len(pieces) != 3:
            raise _value_invalid()
        charset, language, value = pieces[0].lower(), pieces[1], pieces[2]
        if charset not in _EXTENDED_CHARSETS or not all(_is_token_char(char) for char in language):
            raise _value_invalid()
    if _PCT_RE.fullmatch(value) is None:
        raise _value_invalid()
    return charset, unquote_to_bytes(value)


def _strict_decode(data: bytes, charset: str) -> str:
    try:
        return data.decode(charset)
    except (UnicodeDecodeError, LookupError):
        raise _value_invalid() from None


def _resolve_params(raw: list[tuple[str, str]]) -> dict[str, str]:
    """Parameter dictionary with RFC 2231 ``name*`` / ``name*N`` / ``name*N*`` resolved; duplicates refused."""
    entries: dict[str, dict[str, Any]] = {}
    for name, value in raw:
        match = _PARAM_NAME_RE.fullmatch(name)
        if match is None:
            raise _value_invalid()
        base, section, star = match.groups()
        entry = entries.setdefault(base, {"plain": None, "extended": None, "sections": {}})
        if section is None and star is None:
            if entry["plain"] is not None:
                raise _value_invalid()
            entry["plain"] = value
        elif section is None:
            if entry["extended"] is not None:
                raise _value_invalid()
            entry["extended"] = value
        else:
            if int(section) in entry["sections"]:
                raise _value_invalid()
            entry["sections"][int(section)] = (star is not None, value)
    result: dict[str, str] = {}
    for base, entry in entries.items():
        kinds = (entry["plain"] is not None) + (entry["extended"] is not None) + bool(entry["sections"])
        if kinds != 1:
            raise _value_invalid()  # the same parameter given twice, plainly and/or extended
        if entry["plain"] is not None:
            result[base] = entry["plain"]
        elif entry["extended"] is not None:
            charset, data = _decode_extended(entry["extended"], True)
            result[base] = _strict_decode(data, charset or "utf-8")
        else:
            sections = entry["sections"]
            if sorted(sections) != list(range(len(sections))):
                raise _value_invalid()
            charset, chunks = None, []
            for number in range(len(sections)):
                extended, value = sections[number]
                if extended:
                    found, data = _decode_extended(value, number == 0)
                    if number == 0:
                        charset = found
                    elif charset is None:
                        raise _value_invalid()
                    chunks.append(data)
                else:
                    chunks.append(value.encode("utf-8"))
            result[base] = _strict_decode(b"".join(chunks), charset or "utf-8")
    return result


@dataclass(frozen=True)
class _Mime:
    """Strictly parsed MIME header values of one entity (message or part) plus its raw header fields."""

    fields: tuple[tuple[str, str], ...]
    content_type: str = "text/plain"
    type_params: dict[str, str] = field(default_factory=dict)
    disposition: str | None = None
    disposition_params: dict[str, str] = field(default_factory=dict)
    encoding: str | None = None


def _mime_of(fields: list[tuple[str, str]]) -> _Mime:
    """Strict MIME view of a header block whose ``Content-*`` names are already known to be unique."""
    values = {name.casefold(): value for name, value in fields if name.casefold() in _MIME_VALUE_HEADERS}
    kwargs: dict[str, Any] = {}
    if "content-type" in values:
        primary, raw = _parse_structured(values["content-type"], with_subtype=True)
        kwargs.update(content_type=primary, type_params=_resolve_params(raw))
    if "content-disposition" in values:
        primary, raw = _parse_structured(values["content-disposition"], with_subtype=False)
        kwargs.update(disposition=primary, disposition_params=_resolve_params(raw))
    if "content-transfer-encoding" in values:
        primary, raw = _parse_structured(values["content-transfer-encoding"], with_subtype=False)
        if raw:
            raise _value_invalid()
        kwargs.update(encoding=primary)
    return _Mime(fields=tuple(fields), **kwargs)


# ---------------------------------------------------------------------------
# MIME structure
# ---------------------------------------------------------------------------

def _mime_invalid(detail: str) -> RawEmlError:
    return _fail("raw_eml_mime_invalid", f"The {_LABEL} has an invalid or unsupported MIME encoding ({detail}).")


def _unsupported(detail: str) -> RawEmlError:
    return _fail("raw_eml_structure_unsupported", f"The {_LABEL} structure is not supported ({detail}).")


def _invalid_attachment(index: int, detail: str) -> RawEmlError:
    return _fail("raw_eml_attachment_invalid", f"attachment #{index} is invalid ({detail}).")


def _top_mime(fields: list[tuple[str, str]], values: dict[str, str]) -> tuple[_Mime, str]:
    """Strict top-level MIME view and layout (``text`` | ``mixed``)."""
    version = values.get("mime-version")
    has_content_header = any(name.casefold().startswith("content-") for name, _ in fields)
    if version is not None and version != "1.0":
        raise _mime_invalid("MIME-Version")
    if version is None and has_content_header:
        raise _mime_invalid("Content-* header without MIME-Version")
    top = _mime_of(fields)
    if top.content_type == "text/plain":
        return top, "text"
    if top.content_type == "multipart/mixed":
        return top, "mixed"
    raise _unsupported("top-level content type")


def _boundary_of(top: _Mime) -> str:
    boundary = top.type_params.get("boundary")
    if boundary is None or _BOUNDARY_RE.fullmatch(boundary) is None:
        raise _mime_invalid("multipart boundary missing or invalid")
    return boundary


def _has_file_name_parameter(mime: _Mime) -> bool:
    """Whether ``name`` or ``filename`` occurs in *either* header (canonical position or not)."""
    return any(key in params for params in (mime.type_params, mime.disposition_params) for key in ("name", "filename"))


def _check_text_entity(mime: _Mime) -> None:
    """A plain-text body (message or first part) is inline text: no file name anywhere, never an attachment."""
    if _has_file_name_parameter(mime):
        raise _unsupported("the text body carries a file name parameter")
    if mime.disposition not in (None, "inline"):
        raise _unsupported("the text body is not inline")


def _check_container(mime: _Mime) -> None:
    """A multipart container names no file: ``name`` / ``filename`` are refused in either header."""
    if _has_file_name_parameter(mime):
        raise _unsupported("the multipart container carries a file name parameter")


def _decode_text(part: Any, mime: _Mime) -> str:
    charset = mime.type_params.get("charset", "us-ascii").lower()
    if charset not in _ALLOWED_BODY_CHARSETS:
        raise _mime_invalid("body charset")
    if (mime.encoding or "7bit") not in _BODY_ENCODINGS:
        raise _mime_invalid("body transfer encoding")
    try:
        payload = part.get_payload(decode=True)
        if not isinstance(payload, bytes):
            raise ValueError
        return payload.decode(charset)
    except (UnicodeDecodeError, ValueError, LookupError):
        raise _mime_invalid("body text") from None


def _decode_attachment(part: Any, mime: _Mime, index: int) -> da.DraftAttachment:
    if part.is_multipart() or mime.content_type.split("/", 1)[0] in ("multipart", "message"):
        raise _unsupported("nested or embedded message part")
    if mime.disposition != "attachment":
        raise _invalid_attachment(index, "not an attachment part")
    # Canonical positions only: ``name`` belongs to Content-Type, ``filename`` to Content-Disposition.
    if "filename" in mime.type_params or "name" in mime.disposition_params:
        raise _invalid_attachment(index, "file name parameter in the wrong header")
    filename = mime.disposition_params.get("filename")
    if filename is None:
        raise _invalid_attachment(index, "no file name")
    name = mime.type_params.get("name")
    try:
        da.validate_filename(filename, index=index - 1)
        if name is not None:
            da.validate_filename(name, index=index - 1)
        content_type = da.validate_content_type(mime.content_type, index=index - 1)
    except da.DraftAttachmentError:
        raise _invalid_attachment(index, "file name or content type") from None
    if name is not None and name != filename:
        raise _invalid_attachment(index, "name and filename differ")
    if mime.encoding != "base64":
        raise _invalid_attachment(index, "transfer encoding is not base64")
    if part.get_filename() != filename or part.get_content_type() != content_type:
        raise _mime_invalid("strict and tolerant MIME views differ")
    payload = part.get_payload()
    compact = payload.replace("\r\n", "") if isinstance(payload, str) else ""
    if _BASE64_RE.fullmatch(compact) is None:
        raise _invalid_attachment(index, "malformed base64")
    try:
        data = base64.b64decode(compact, validate=True)
    except (binascii.Error, ValueError):
        raise _invalid_attachment(index, "malformed base64") from None
    if not data:
        raise _invalid_attachment(index, "empty content")
    if len(data) > da.MAX_ATTACHMENT_BYTES:
        raise _fail(
            "raw_eml_attachment_too_large",
            f"attachment #{index} exceeds the {da.MAX_ATTACHMENT_BYTES} byte limit.",
        )
    return da.DraftAttachment(
        filename=filename,
        content_type=content_type,
        data=data,
        size=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
    )


def _exact_text(value: str) -> str:
    """Line-ending neutral but otherwise exact text: trailing newlines are part of the body."""
    return value.replace("\r\n", "\n").replace("\r", "\n")


def _analyse_structure(
    message: Any, layout: str, top: _Mime, part_mimes: list[_Mime]
) -> tuple[str, str, tuple[da.DraftAttachment, ...]]:
    """Return ``(layout, body text, attachments)`` of the profile or fail closed.

    ``top`` and ``part_mimes`` are the strict views (bounded part scan already done); the tolerant stdlib
    ``message`` only supplies payload decoding and must agree with them.
    """
    if da._all_defects(message):
        raise _mime_invalid("parser defect")
    if layout == "text":
        _check_text_entity(top)
        return layout, _exact_text(_decode_text(message, top)), ()
    _check_container(top)
    if message.get_content_type() != top.content_type or message.get_boundary() != top.type_params.get("boundary"):
        raise _mime_invalid("strict and tolerant MIME views differ")
    if (message.preamble or "").strip() or (message.epilogue or "").strip():
        raise _mime_invalid("text outside the MIME parts")
    parts = message.get_payload()
    if not isinstance(parts, list) or not parts or len(parts) != len(part_mimes):
        raise _mime_invalid("MIME part structure")
    body_part, attachment_parts = parts[0], parts[1:]
    if body_part.is_multipart() or part_mimes[0].content_type != "text/plain":
        raise _unsupported("the first part is not a plain-text body")
    _check_text_entity(part_mimes[0])
    if len(attachment_parts) > da.MAX_ATTACHMENTS:
        raise _fail(
            "raw_eml_attachment_count_exceeded",
            f"at most {da.MAX_ATTACHMENTS} attachments are allowed.",
        )
    body = _exact_text(_decode_text(body_part, part_mimes[0]))
    attachments = tuple(
        _decode_attachment(part, mime, index)
        for index, (part, mime) in enumerate(zip(attachment_parts, part_mimes[1:]), start=1)
    )
    seen: set[str] = set()
    for index, attachment in enumerate(attachments, start=1):
        key = attachment.filename.casefold()
        if key in seen:
            raise _invalid_attachment(index, "duplicate file name")
        seen.add(key)
    return layout, body, attachments


def _display(message: Any, name: str, fallback: str) -> str:
    try:
        return _squash(str(message.get(name) or "")) or fallback
    except Exception:  # noqa: BLE001 - header decoding is cosmetic; the raw value is the fallback
        return fallback


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def validate_raw_eml(data: Any) -> PreparedRawEml:
    """Validate and normalize ``data`` (the bytes of one ``.eml``); pure, no file system, no mailbox."""
    normalized, form = _decode_and_normalize(data)
    lines = normalized.split("\r\n")[:-1]
    fields, separator = _parse_header_block(lines)
    values = _check_required_headers(fields)
    message_id = _validate_message_id(next(value for name, value in fields if name.casefold() == "message-id"))
    _validate_address_list(values["to"])
    _validate_date(values["date"])
    top, layout = _top_mime(fields, values)
    # Strict, bounded view first: the part bound fires before any part header block is parsed and
    # before the tolerant stdlib parser materializes the message.
    part_mimes = _scan_parts(lines[separator + 1:], _boundary_of(top)) if layout == "mixed" else []
    message = da._parse(normalized.encode("utf-8"))
    layout, body, attachments = _analyse_structure(message, layout, top, part_mimes)
    if da._all_defects(message):  # defects found while decoding the parts
        raise _mime_invalid("parser defect")
    normalized_bytes = normalized.encode("utf-8")
    summary = {
        "structure": layout,
        "headers": [(name.lower(), _squash(value)) for name, value in fields],
        "parts": [[(name.lower(), _squash(value)) for name, value in mime.fields] for mime in part_mimes],
        "body": body,
        "attachments": [da.attachment_meta(item) for item in attachments],
    }
    return PreparedRawEml(
        data=normalized_bytes,
        text=normalized,
        message_id=message_id,
        subject=_display(message, "Subject", values.get("subject", "")),
        to=_display(message, "To", values["to"]),
        date=values["date"],
        attachments=attachments,
        summary=summary,
        line_endings=form,
        source_sha256=hashlib.sha256(data).hexdigest(),
        normalized_sha256=hashlib.sha256(normalized_bytes).hexdigest(),
        size_bytes=len(normalized_bytes),
    )


def load_raw_eml(workspace_root: Any, path: Any) -> PreparedRawEml:
    """Read one ``.eml`` below a data zone (bounded, link-free, single reader) and validate it."""
    segments, zone = da.validate_zone_path(path, label=_LABEL, prefix="raw_eml", error=RawEmlError)
    name = segments[-1]
    if len(name) <= len(RAW_EML_SUFFIX) or not name.lower().endswith(RAW_EML_SUFFIX):
        raise _fail("raw_eml_extension_invalid", f"The {_LABEL} must be a '*.eml' file; refusing.")
    root = da.resolve_workspace_root(workspace_root)
    data = da.read_zone_file(
        root, segments, zone, _LABEL, max_bytes=MAX_RAW_EML_BYTES, prefix="raw_eml", error=RawEmlError
    )
    return dataclasses.replace(validate_raw_eml(data), source_path="/".join(segments))


_ADDRESS_HEADERS = frozenset({"from", "sender", "reply-to", "to", "cc", "bcc"})
_ID_HEADERS = frozenset({"message-id", "in-reply-to", "references"})
_BENIGN_8BIT_REENCODINGS = frozenset({"8bit", "quoted-printable", "base64"})


def _encode_address_header(name: str, unfolded_value: str) -> str:
    """RFC 2047 encode non-ASCII display names in an address header while keeping addr-specs ASCII."""
    header = SMTPUTF8.header_factory(name, unfolded_value.lstrip(" \t"))
    if header.defects or not header.groups:
        raise ValueError("malformed address header")
    group_texts: list[str] = []
    for group in header.groups:
        addr_texts: list[str] = []
        for address in group.addresses:
            if not address.addr_spec or not address.addr_spec.isascii():
                raise ValueError("non-ASCII addr-spec")
            display = address.display_name or ""
            if display and not display.isascii():
                encoded_display = Header(display, "utf-8").encode(linesep="\r\n")
                last_line = encoded_display.rsplit("\r\n", 1)[-1]
                sep = "\r\n " if len(last_line) + len(address.addr_spec) + 3 > 76 else " "
                addr_texts.append(f"{encoded_display}{sep}<{address.addr_spec}>")
            else:
                addr_texts.append(formataddr((display, address.addr_spec)))
        joined = ", ".join(addr_texts)
        if group.display_name:
            gname = group.display_name
            if not gname.isascii():
                gname = Header(gname, "utf-8").encode(linesep="\r\n")
            group_texts.append(f"{gname}: {joined};")
        else:
            group_texts.append(joined)
    return f"{name}: {', '.join(group_texts)}"


def encode_headers_for_append(text: str) -> str:
    """RFC 2047 encode non-ASCII headers (e.g. Subject, display names) before IMAP APPEND.

    ``Message-ID``, ``In-Reply-To``, and ``References`` are never modified and remain pure ASCII.
    Pure-ASCII headers are preserved verbatim.
    """
    header_block, sep, body = text.partition("\r\n\r\n")
    if not sep:
        return text
    raw_lines = header_block.split("\r\n")
    grouped_lines: list[tuple[str, list[str]]] = []
    for line in raw_lines:
        if line[:1] in (" ", "\t") and grouped_lines:
            grouped_lines[-1][1].append(line)
            continue
        name, _, _ = line.partition(":")
        grouped_lines.append((name, [line]))

    out_lines: list[str] = []
    for name, lines in grouped_lines:
        lower = name.casefold()
        unfolded_value = "".join(
            [lines[0].partition(":")[2], *lines[1:]]
        )
        if lower in _ID_HEADERS or unfolded_value.isascii():
            out_lines.extend(lines)
            continue
        if lower in _ADDRESS_HEADERS:
            try:
                out_lines.append(_encode_address_header(name, unfolded_value))
                continue
            except Exception:  # noqa: BLE001 - fall back to unstructured RFC 2047 encoding
                pass
        encoded = Header(unfolded_value.lstrip(" \t"), "utf-8", header_name=name).encode(linesep="\r\n")
        out_lines.append(f"{name}: {encoded}")
    return "\r\n".join(out_lines) + sep + body


def _decode_rfc2047_for_compare(name: str, value: str) -> str:
    """Decode RFC 2047 encoded-words for semantic header comparison (never for ID headers)."""
    if name in _ID_HEADERS or "=?" not in value:
        return value
    try:
        return _squash(str(make_header(decode_header(value))))
    except Exception:  # noqa: BLE001 - fall back to raw squashed value
        return value


def _decode_rfc2047_preserving_address_quotes(value: str) -> str:
    """Decode RFC 2047 encoded-words, quoting decoded runs that contain address delimiters."""
    if "=?" not in value:
        return value
    try:
        parts = decode_header(value)
    except Exception:  # noqa: BLE001
        return value
    merged: list[tuple[str, bool]] = []
    for raw_bytes, charset in parts:
        text = raw_bytes.decode(charset or "utf-8", errors="replace") if isinstance(raw_bytes, bytes) else str(raw_bytes)
        is_encoded = charset is not None
        if merged and is_encoded and merged[-1][1]:
            merged[-1] = (merged[-1][0] + text, True)
        else:
            merged.append((text, is_encoded))
    out: list[str] = []
    for text, is_encoded in merged:
        if is_encoded and any(ch in text for ch in ',;"<>:'):
            escaped = text.replace("\\", "\\\\").replace('"', '\\"')
            out.append(f'"{escaped}"')
        else:
            out.append(text)
    return "".join(out)


def _comparable_header_value(name: str, value: str) -> Any:
    """Normalize a header value for semantic comparison (RFC 2047 + structured addresses)."""
    if name in _ID_HEADERS:
        return value
    if name in _ADDRESS_HEADERS and "(" not in value:
        try:
            decoded = _decode_rfc2047_preserving_address_quotes(value)
            header = SMTPUTF8.header_factory(name, decoded)
            if not header.defects and header.groups:
                return tuple(
                    (
                        _squash(group.display_name or ""),
                        tuple(
                            (_squash(addr.display_name or ""), addr.addr_spec)
                            for addr in group.addresses
                        ),
                    )
                    for group in header.groups
                )
        except Exception:  # noqa: BLE001 - fall back to RFC 2047 text decoding
            pass
    return _decode_rfc2047_for_compare(name, value)


def _is_utf8_8bit_text_headers(headers: list[tuple[str, str]]) -> bool:
    """Return True if headers describe a ``text/plain`` ``charset=utf-8`` ``8bit`` entity."""
    by_name = {name: value for name, value in headers}
    if by_name.get("content-transfer-encoding", "").strip().lower() != "8bit":
        return False
    ct = by_name.get("content-type", "")
    if not ct:
        return False
    try:
        primary, raw_params = _parse_structured(ct, with_subtype=True)
        params = _resolve_params(raw_params)
    except RawEmlError:
        return False
    return primary == "text/plain" and params.get("charset", "").lower() == "utf-8"


def _same_text_content_type(want_ct: str, got_ct: str) -> bool:
    """Compare two Content-Type values case-insensitively for ``text/plain`` charset."""
    try:
        p1, r1 = _parse_structured(want_ct, with_subtype=True)
        p2, r2 = _parse_structured(got_ct, with_subtype=True)
        d1, d2 = _resolve_params(r1), _resolve_params(r2)
    except RawEmlError:
        return want_ct == got_ct
    if p1 != p2 or p1 != "text/plain":
        return want_ct == got_ct
    n1 = {k: (v.lower() if k == "charset" else v) for k, v in d1.items()}
    n2 = {k: (v.lower() if k == "charset" else v) for k, v in d2.items()}
    return n1 == n2


def _same_body_text(expected_body: str, actual_body: str, *, is_8bit_utf8: bool) -> bool:
    """Compare decoded body text; tolerate at most one trailing newline difference on 8bit UTF-8."""
    if expected_body == actual_body:
        return True
    if not is_8bit_utf8:
        return False
    if expected_body.endswith("\n") and expected_body[:-1] == actual_body:
        return True
    if actual_body.endswith("\n") and actual_body[:-1] == expected_body:
        return True
    return False


def compare_stored_raw(stored: bytes, prepared: PreparedRawEml) -> list[str]:
    """Compare a stored message semantically with the prepared one; ``[]`` means every aspect matches.

    The stored bytes must themselves satisfy the whole profile (``stored:<reason>`` otherwise).  The
    codes are content-free: ``structure``, ``header:<name>``, ``header_order``, ``body:text``,
    ``attachment_count:<stored>!=<expected>`` and ``attachment[n]:<filename|content_type|size|sha256>``.
    """
    try:
        other = validate_raw_eml(stored)
    except RawEmlError as exc:
        return [f"stored:{exc.reason_code}"]
    except Exception:  # noqa: BLE001 - never raise from the verification path
        return ["stored:unparseable"]
    expected, actual = prepared.summary, other.summary
    if expected == actual:
        return []
    problems: list[str] = []
    if expected["structure"] != actual["structure"]:
        problems.append("structure")

    top_8bit_utf8 = expected["structure"] == "text" and _is_utf8_8bit_text_headers(expected["headers"])
    part1_8bit_utf8 = (
        expected["structure"] == "mixed"
        and bool(expected["parts"])
        and _is_utf8_8bit_text_headers(expected["parts"][0])
    )

    def grouped(headers: list[tuple[str, str]]) -> dict[str, list[Any]]:
        result: dict[str, list[Any]] = {}
        for name, value in headers:
            result.setdefault(name, []).append(_comparable_header_value(name, value))
        return result

    def header_seq(headers: list[tuple[str, str]]) -> list[tuple[str, Any]]:
        return [(name, _comparable_header_value(name, value)) for name, value in headers]

    want, got = grouped(expected["headers"]), grouped(actual["headers"])
    for name in sorted(set(want) | set(got)):
        w_vals, g_vals = want.get(name), got.get(name)
        if w_vals == g_vals:
            continue
        if (
            top_8bit_utf8
            and name == "content-transfer-encoding"
            and g_vals is not None
            and len(g_vals) == 1
            and g_vals[0].lower() in _BENIGN_8BIT_REENCODINGS
        ):
            continue
        if (
            top_8bit_utf8
            and name == "content-type"
            and w_vals is not None
            and g_vals is not None
            and len(w_vals) == 1
            and len(g_vals) == 1
            and _same_text_content_type(w_vals[0], g_vals[0])
        ):
            continue
        problems.append(f"header:{name}")
    if not problems and [n for n, _ in header_seq(expected["headers"])] != [n for n, _ in header_seq(actual["headers"])]:
        problems.append("header_order")
    if len(expected["parts"]) == len(actual["parts"]):
        for number, (want_part, got_part) in enumerate(zip(expected["parts"], actual["parts"]), start=1):
            want_names, got_names = grouped(want_part), grouped(got_part)
            differing: list[str] = []
            for name in sorted(set(want_names) | set(got_names)):
                w_vals, g_vals = want_names.get(name), got_names.get(name)
                if w_vals == g_vals:
                    continue
                if (
                    number == 1
                    and part1_8bit_utf8
                    and name == "content-transfer-encoding"
                    and g_vals is not None
                    and len(g_vals) == 1
                    and g_vals[0].lower() in _BENIGN_8BIT_REENCODINGS
                ):
                    continue
                if (
                    number == 1
                    and part1_8bit_utf8
                    and name == "content-type"
                    and w_vals is not None
                    and g_vals is not None
                    and len(w_vals) == 1
                    and len(g_vals) == 1
                    and _same_text_content_type(w_vals[0], g_vals[0])
                ):
                    continue
                differing.append(name)
            problems.extend(f"part[{number}]:header:{name}" for name in differing)
            if not differing and [n for n, _ in header_seq(want_part)] != [n for n, _ in header_seq(got_part)]:
                problems.append(f"part[{number}]:header_order")
    if not _same_body_text(expected["body"], actual["body"], is_8bit_utf8=(top_8bit_utf8 or part1_8bit_utf8)):
        problems.append("body:text")
    if len(expected["attachments"]) != len(actual["attachments"]):
        problems.append(f"attachment_count:{len(actual['attachments'])}!={len(expected['attachments'])}")
    else:
        for index, (want_meta, got_meta) in enumerate(zip(expected["attachments"], actual["attachments"]), start=1):
            for key in ("filename", "content_type", "size", "sha256"):
                if want_meta[key] != got_meta[key]:
                    problems.append(f"attachment[{index}]:{key}")
    return problems


__all__ = [
    "MAX_HEADER_BLOCK_BYTES",
    "MAX_HEADER_FIELDS",
    "MAX_LINE_BYTES",
    "MAX_MIME_PARTS",
    "MAX_RAW_EML_BYTES",
    "PreparedRawEml",
    "RAW_EML_SUFFIX",
    "RawEmlError",
    "compare_stored_raw",
    "encode_headers_for_append",
    "load_raw_eml",
    "validate_raw_eml",
]

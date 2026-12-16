"""Version-aware Himalaya CLI profiles and the central v1/v3 argument map.

This module is deliberately free of process, configuration and mailbox access:
it only parses a ``himalaya --version`` line, selects the supported profile and
translates the adapter's logical (v1-shaped) argv into the documented v3 argv.
The transport boundary (probing, caching, account placement) lives in
``core.himalaya``.

Supported profiles (fail-closed for everything else):

* ``1.2.x`` -> ``v1``: the pinned, byte-identical legacy argv.
* ``3.x``   -> ``v3``: ``--json``, ``-m/--mailbox``, ``mailbox list``,
  ``envelope search`` (paging ``-p/--page``), ``message read --json``/``--raw --json``,
  ``message add`` with stdin, ``message copy -f/-t``, ``message move -f/-t``,
  ``message delete -m`` and ``flag add --flag <FLAG> -m`` (the v1-only
  ``deleted`` value fails closed).  v3 has **no ID-selective expunge**:
  ``imap expunge <MAILBOX>`` is IMAP-only and mailbox-wide, so the ``folder
  expunge`` family stays refused.  Only two narrowly bounded ``imap`` raw/store
  forms have a v3 mapping: the read-only ``imap raw CAPABILITY`` probe and
  ``imap store`` (setting ``\\Deleted`` silently on explicit numeric UIDs), plus
  the exact ``SELECT "<folder>"\\r\\nUID EXPUNGE <uid-set>`` script for a
  UIDPLUS-capable server.  Everything else fails closed.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Sequence

PROFILE_V1 = "v1"
PROFILE_V3 = "v3"

#: Bounded wall-clock budget (seconds) of the single ``--version`` probe.
PROBE_TIMEOUT_SECONDS = 5

#: Bounded reason codes raised by this module and mapped to
#: ``HimalayaInvocationError`` by the transport boundary.
VERSION_UNSUPPORTED_REASON = "himalaya_version_unsupported"
UNAVAILABLE_REASON = "himalaya_unavailable"
EXPUNGE_UNSUPPORTED_REASON = "himalaya_expunge_unsupported"
MOVE_UNSUPPORTED_REASON = "himalaya_move_unsupported"
COMMAND_UNSUPPORTED_REASON = "himalaya_command_unsupported"
SEARCH_QUERY_UNSUPPORTED_REASON = "himalaya_search_query_unsupported"
FLAG_UNSUPPORTED_REASON = "himalaya_flag_unsupported"

#: ``himalaya v3.0.0 +gmail ... build: ...`` carries trailing build tokens that
#: must be ignored; an optional leading ``v`` is the only variant seen live.
_VERSION_LINE = re.compile(r"^\s*himalaya\s+v?(\d+)\.(\d+)\.(\d+)", re.IGNORECASE)


@dataclass(frozen=True)
class HimalayaProfile:
    """One selected, supported CLI profile."""

    name: str
    major: int
    minor: int
    patch: int

    @property
    def is_v3(self) -> bool:
        """Whether this is the v3 CLI profile."""
        return self.name == PROFILE_V3


#: The pinned legacy profile (used for injected/virtual command paths).
V1_PROFILE = HimalayaProfile(PROFILE_V1, 1, 2, 0)

#: The verified v3 profile.
V3_PROFILE = HimalayaProfile(PROFILE_V3, 3, 0, 0)


class ProfileError(Exception):
    """A bounded, fail-closed profile or command-mapping refusal."""

    def __init__(self, reason_code: str, message: str) -> None:
        super().__init__(message)
        self.reason_code = reason_code


def parse_version_output(text: object) -> HimalayaProfile | None:
    """Return the supported profile of one ``himalaya --version`` stdout, or ``None``.

    Only ``1.2.x`` and ``3.x`` are supported.  Any other major/minor, a missing
    line or unparseable text returns ``None`` so the caller can fail closed.
    """
    if not isinstance(text, str):
        return None
    match = _VERSION_LINE.match(text)
    if match is None:
        return None
    major, minor, patch = (int(group) for group in match.groups())
    if major == 1 and minor == 2:
        return HimalayaProfile(PROFILE_V1, major, minor, patch)
    if major == 3:
        return HimalayaProfile(PROFILE_V3, major, minor, patch)
    return None


# ---------------------------------------------------------------------------
# Argument map
# ---------------------------------------------------------------------------

_OUTPUT_FORMAT_FLAGS = frozenset({"-o", "--output"})
_HEADER_FLAGS = frozenset({"-H", "--header"})
_FOLDER_FLAGS = ("-f", "--folder")
_PAGE_SIZE_FLAGS = ("-s", "--page-size")
_PAGE_FLAGS = ("-p", "--page")
_PAGE_TOKEN_FLAGS = ("--page-token",)
_SORT_FLAGS = ("--sort", "-S")
_SEARCH_FIELDS = frozenset({"subject", "from", "to", "mid", "is", "date"})


def _strip_output_format(tokens: list[str]) -> list[str]:
    """Remove a v1 ``-o <format>`` / ``--output=<format>`` pair."""
    cleaned: list[str] = []
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token in _OUTPUT_FORMAT_FLAGS:
            index += 2
            continue
        if token.startswith("--output="):
            index += 1
            continue
        cleaned.append(token)
        index += 1
    return cleaned


def _pop_option(tokens: list[str], flags: Sequence[str]) -> tuple[str | None, list[str]]:
    """Return the first value of ``flags`` and the token list without that pair."""
    for index, token in enumerate(tokens):
        if token.startswith("--") and "=" in token:
            key, _, value = token.partition("=")
            if key in flags:
                return value, tokens[:index] + tokens[index + 1 :]
        if token in flags:
            if index + 1 < len(tokens):
                return tokens[index + 1], tokens[:index] + tokens[index + 2 :]
            return None, tokens[:index] + tokens[index + 1 :]
    return None, list(tokens)


def _single_option(tokens: list[str], flags: Sequence[str]) -> str | None:
    """Return the first value of ``flags`` in ``tokens`` without rewriting them."""
    for index, token in enumerate(tokens):
        if token.startswith("--") and "=" in token:
            key, _, value = token.partition("=")
            if key in flags:
                return value
        if token in flags and index + 1 < len(tokens):
            return tokens[index + 1]
    return None


def _positionals(tokens: list[str], *, value_flags: Sequence[str]) -> list[str]:
    """Collect positional tokens while skipping known flag/value pairs."""
    flags = frozenset(value_flags)
    positionals: list[str] = []
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token.startswith("--") and "=" in token and token.partition("=")[0] in flags:
            index += 1
            continue
        if token in flags:
            index += 2
            continue
        if token.startswith("-"):
            index += 1
            continue
        positionals.append(token)
        index += 1
    return positionals


def _split_composed_sort(token: str) -> tuple[str, str] | None:
    """Split a trailing ``order by date asc|desc`` phrase out of one query token.

    Callers such as the batch runner build one composed query token
    (``date 2026-01-01 order by date asc``).  The phrase is mapped to the v3
    ``--sort`` value and the remaining query stays translatable; an exact
    phrase-only token yields an empty remainder.
    """
    lowered = token.lower()
    for phrase, direction in (
        ("order by date asc", "oldest-first"),
        ("order by date desc", "newest-first"),
    ):
        position = lowered.find(phrase)
        if position >= 0:
            remainder = (token[:position] + " " + token[position + len(phrase) :]).strip()
            return remainder, direction
    return None


def _quote_query_value(field: str, value: str) -> str:
    """Render one pimdir query value, quoting only when the language requires it.

    ``subject``/``from``/``to``/``mid`` are words or phrases: a value with
    whitespace, a quote, a backslash or a reserved leading ``~``/``/``/``{`` is
    emitted as one double-quoted, backslash-escaped phrase
    (``subject:"Rechnung Q4"``).  The structured ``date``/``is`` values take a
    single token and are never phrase-quoted; whitespace there is invalid.
    """
    text = value.strip()
    if not text:
        raise ProfileError(
            SEARCH_QUERY_UNSUPPORTED_REASON,
            "The v3 adapter refuses an empty query value; the query was not sent.",
        )
    if field in ("date", "is"):
        if any(character.isspace() for character in text):
            raise ProfileError(
                SEARCH_QUERY_UNSUPPORTED_REASON,
                "The v3 adapter accepts only a single-token date/is value; the query was not sent.",
            )
        return text
    needs_quoting = (
        any(character.isspace() for character in text)
        or '"' in text
        or "\\" in text
        or text.startswith(("~", "/", "{"))
    )
    if not needs_quoting:
        return text
    escaped = text.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _format_date_bound_query(operator: str, raw_value: str) -> str:
    """Translate ``after``/``before`` date bounds into pimdir ``date:`` range tokens."""
    validated = _quote_query_value("date", raw_value)
    if ".." in validated:
        raise ProfileError(
            SEARCH_QUERY_UNSUPPORTED_REASON,
            "The v3 adapter refuses '..' inside after/before date bounds; the query was not sent.",
        )
    return f"date:{validated}.." if operator == "after" else f"date:..{validated}"


def _translate_query(positionals: Sequence[str]) -> tuple[list[str], str | None]:
    """Translate the documented v1 query forms into v3 ``envelope search`` tokens.

    Supported: ``subject <q>``/``subject:<q>``, ``date <D>``/``date:D``,
    ``after <D>``/``after:<D>``, ``before <D>``/``before:<D>``,
    ``mid|from|to|is <value>``/``<field>:<value>`` and
    ``order by date asc|desc`` (as separate tokens, as one composed token or as a
    trailing phrase of a single composed query token).  Anything else is
    fail-closed: the v3 adapter never silently drops a query.
    """
    search: list[str] = []
    sort: str | None = None
    index = 0
    tokens = [str(token) for token in positionals]
    while index < len(tokens):
        token = tokens[index]
        composed = _split_composed_sort(token)
        if composed is not None:
            token, sort = composed
            if not token:
                index += 1
                continue
        lowered = token.strip().lower()
        if lowered in ("order by date asc", "order by date desc"):
            sort = "oldest-first" if lowered.endswith("asc") else "newest-first"
            index += 1
            continue
        if lowered == "order" and index + 3 < len(tokens):
            by, field, direction = (tokens[index + offset].strip().lower() for offset in (1, 2, 3))
            if by == "by" and field == "date" and direction in ("asc", "desc"):
                sort = "oldest-first" if direction == "asc" else "newest-first"
                index += 4
                continue
        if lowered.startswith("order"):
            raise ProfileError(
                SEARCH_QUERY_UNSUPPORTED_REASON,
                "The v3 adapter translates only 'order by date asc|desc'; the v1 query was not sent.",
            )
        field, separator, value = token.partition(":")
        if separator:
            field_name = field.strip().lower()
            if field_name in ("after", "before"):
                search.append(_format_date_bound_query(field_name, value))
                index += 1
                continue
            if field_name in _SEARCH_FIELDS:
                search.append(f"{field_name}:{_quote_query_value(field_name, value)}")
                index += 1
                continue
        if " " in token:
            head, _, tail = token.partition(" ")
            head_name = head.strip().lower()
            if head_name in ("after", "before"):
                search.append(_format_date_bound_query(head_name, tail))
                index += 1
                continue
            if head_name in _SEARCH_FIELDS and tail.strip():
                search.append(f"{head_name}:{_quote_query_value(head_name, tail)}")
                index += 1
                continue
        token_name = token.strip().lower()
        if token_name in ("after", "before") and index + 1 < len(tokens):
            search.append(_format_date_bound_query(token_name, tokens[index + 1]))
            index += 2
            continue
        if token_name in _SEARCH_FIELDS and index + 1 < len(tokens):
            search.append(f"{token_name}:{_quote_query_value(token_name, tokens[index + 1])}")
            index += 2
            continue
        raise ProfileError(
            SEARCH_QUERY_UNSUPPORTED_REASON,
            "The v3 adapter has no documented translation for this query; it was not sent.",
        )
    return search, sort


def _translate_folder(tokens: list[str]) -> list[str]:
    subcommand = tokens[1] if len(tokens) > 1 else ""
    if subcommand == "list":
        return ["--json", "mailbox", "list"]
    if subcommand == "create":
        rest = tokens[2:]
        has_parent_flag = any(token == "--parent" or token.startswith("--parent=") for token in rest)
        parent, rest = _pop_option(rest, ("--parent",))
        if has_parent_flag and (parent is None or not parent.strip()):
            raise ProfileError(
                COMMAND_UNSUPPORTED_REASON,
                "A v3 'folder create --parent' requires a non-empty parent mailbox.",
            )
        if len(rest) != 1 or rest[0].startswith("-") or not rest[0].strip():
            raise ProfileError(
                COMMAND_UNSUPPORTED_REASON,
                "A v3 'folder create' requires exactly one non-empty mailbox name.",
            )
        name = rest[0]
        if parent is not None:
            return ["--json", "mailbox", "create", "--parent", parent, name]
        return ["--json", "mailbox", "create", name]
    if subcommand == "expunge":
        raise _mailbox_wide_expunge_error()
    raise ProfileError(COMMAND_UNSUPPORTED_REASON, "This 'folder' command has no v3 mapping.")


def _translate_envelope(tokens: list[str]) -> list[str]:
    subcommand = tokens[1] if len(tokens) > 1 else ""
    if subcommand == "thread":
        folder, _rest = _pop_option(tokens, _FOLDER_FLAGS)
        return ["--json", "envelope", "list", "-m", folder or "INBOX", "-s", "500"]
    if subcommand != "list":
        raise ProfileError(COMMAND_UNSUPPORTED_REASON, "This 'envelope' command has no v3 mapping.")

    rest = tokens[2:]
    folder, rest = _pop_option(rest, _FOLDER_FLAGS)
    page_size, rest = _pop_option(rest, _PAGE_SIZE_FLAGS)
    page, rest = _pop_option(rest, _PAGE_FLAGS)
    page_token, rest = _pop_option(rest, _PAGE_TOKEN_FLAGS)
    explicit_sort, rest = _pop_option(rest, _SORT_FLAGS)
    search, sort = _translate_query(_positionals(rest, value_flags=()))
    sort = sort or explicit_sort

    mapped = ["--json", "envelope", "search" if (search or sort is not None) else "list"]
    mapped.extend(search)
    mapped.extend(["-m", folder or "INBOX"])
    if page_size is not None:
        mapped.extend(["-s", page_size])
    if page is not None:
        mapped.extend(["-p", page])
    if page_token is not None:
        mapped.extend(["--page-token", page_token])
    if sort is not None:
        mapped.extend(["--sort", sort])
    return mapped


def _translate_message(tokens: list[str]) -> list[str]:
    subcommand = tokens[1] if len(tokens) > 1 else ""
    if subcommand == "read":
        rest = tokens[2:]
        while _single_option(rest, _HEADER_FLAGS) is not None:
            _value, rest = _pop_option(rest, _HEADER_FLAGS)
        rest = [
            token
            for token in rest
            if token not in _HEADER_FLAGS and not token.startswith("--header=")
        ]
        folder, rest = _pop_option(rest, _FOLDER_FLAGS)
        raw = "--raw" in rest
        rest = [token for token in rest if token not in ("--raw", "--preview")]
        envelope_ids = _positionals(rest, value_flags=())
        if not envelope_ids:
            raise ProfileError(COMMAND_UNSUPPORTED_REASON, "A v3 'message read' needs one envelope id.")
        mapped = ["--json", "message", "read", envelope_ids[-1], "-m", folder or "INBOX"]
        if raw:
            mapped.append("--raw")
        return mapped
    if subcommand == "export":
        rest = tokens[2:]
        folder, rest = _pop_option(rest, _FOLDER_FLAGS)
        envelope_ids = _positionals(rest, value_flags=("-d", "--destination"))
        if not envelope_ids:
            raise ProfileError(COMMAND_UNSUPPORTED_REASON, "A v3 raw read needs one envelope id.")
        return ["--json", "message", "read", envelope_ids[0], "-m", folder or "INBOX", "--raw"]
    if subcommand == "save":
        folder, _rest = _pop_option(tokens[2:], _FOLDER_FLAGS)
        # No ``--json`` here: ``message add`` reads the piped message on stdin and
        # the save only needs its exit status.  ``--json`` is unproven for the
        # stdin branch (the v1 ``message save`` JSON branch bypassed stdin), so the
        # adapter never adds it and keeps the raw payload on stdin.
        return ["message", "add", "--mailbox", folder or "INBOX", "--flag", "draft"]
    if subcommand in ("copy", "move"):
        rest = tokens[2:]
        source, rest = _pop_option(rest, _FOLDER_FLAGS)
        positionals = _positionals(rest, value_flags=_TRANSFER_VALUE_FLAGS)
        if len(positionals) < 2:
            raise ProfileError(
                COMMAND_UNSUPPORTED_REASON,
                f"A v3 'message {subcommand}' needs target and id.",
            )
        target, envelope_id = positionals[0], positionals[1]
        return [
            "--json", "message", subcommand,
            "-f", source or "INBOX",
            "-t", target,
            envelope_id,
        ]
    if subcommand == "delete":
        rest = tokens[2:]
        folder, rest = _pop_option(rest, _FOLDER_FLAGS)
        positionals = _positionals(rest, value_flags=())
        if not positionals:
            raise ProfileError(COMMAND_UNSUPPORTED_REASON, "A v3 'message delete' needs one envelope id.")
        return ["--json", "message", "delete", "-m", folder or "INBOX", positionals[0]]
    raise ProfileError(COMMAND_UNSUPPORTED_REASON, "This 'message' command has no v3 mapping.")


_V3_FLAG_VALUES = frozenset({"seen", "answered", "flagged", "draft", "important", "junk"})


def _translate_flag(tokens: list[str]) -> list[str]:
    if len(tokens) < 4 or tokens[1] != "add":
        raise ProfileError(COMMAND_UNSUPPORTED_REASON, "Only 'flag add' has a v3 mapping.")
    rest = tokens[2:]
    folder, rest = _pop_option(rest, _FOLDER_FLAGS)
    positionals = _positionals(rest, value_flags=())
    if len(positionals) < 2:
        raise ProfileError(COMMAND_UNSUPPORTED_REASON, "A v3 'flag add' needs a flag and an id.")
    flag = positionals[0].strip().lower()
    if flag not in _V3_FLAG_VALUES:
        raise ProfileError(
            FLAG_UNSUPPORTED_REASON,
            "Himalaya v3 'flag add' accepts only seen/answered/flagged/draft/important/junk; "
            f"'{flag}' has no v3 flag and no command was sent.",
        )
    return [
        "--json",
        "flag",
        "add",
        "--flag",
        flag,
        "-m",
        folder or "INBOX",
        *positionals[1:],
    ]


_TRANSFER_VALUE_FLAGS = ("-t", "--target", "-f", "--folder")

_UID_SET_PATTERN = re.compile(r"^\d+(?::\d+)?(?:,\d+(?::\d+)?)*$")
_UID_TOKEN_PATTERN = re.compile(r"^\d+(?:,\d+)*$")
_SELECT_SCRIPT_LINE = re.compile(r'^SELECT "([^"\\\r\n\x00-\x1f]+)"$')
_EXPUNGE_SCRIPT_LINE = re.compile(r"^UID EXPUNGE (\S+)$")


def _mailbox_wide_expunge_error() -> ProfileError:
    return ProfileError(
        EXPUNGE_UNSUPPORTED_REASON,
        "Himalaya v3 has no ID-selective expunge; `imap expunge` is IMAP-only and "
        "mailbox-wide. No mailbox command was sent.",
    )


def _translate_imap_store(rest: Sequence[str]) -> list[str]:
    """Map the bounded ``imap store`` request to the v3 mailbox form.

    Accepted shape: one explicit folder (``-f/--folder`` or ``-m/--mailbox``),
    then exactly ``+FLAGS.SILENT``, ``(\\Deleted)`` and one or more explicit
    numeric UID tokens (a comma list is preserved verbatim).  Any other flag,
    mode, flag value or non-numeric UID fails closed.
    """
    folder: str | None = None
    positionals: list[str] = []
    index = 0
    tokens = list(rest)
    while index < len(tokens):
        token = tokens[index]
        if token in ("-f", "--folder", "-m", "--mailbox"):
            if index + 1 >= len(tokens) or folder is not None:
                raise ProfileError(
                    COMMAND_UNSUPPORTED_REASON,
                    "A v3 'imap store' needs exactly one folder option with a value; it was not sent.",
                )
            folder = tokens[index + 1]
            index += 2
            continue
        if token.startswith("--folder=") or token.startswith("--mailbox="):
            if folder is not None:
                raise ProfileError(
                    COMMAND_UNSUPPORTED_REASON,
                    "A v3 'imap store' needs exactly one folder option; it was not sent.",
                )
            folder = token.partition("=")[2]
            index += 1
            continue
        if token.startswith("-"):
            raise ProfileError(
                COMMAND_UNSUPPORTED_REASON,
                "This v3 'imap store' option has no bounded mapping; it was not sent.",
            )
        positionals.append(token)
        index += 1
    if folder is None or not folder.strip() or any(ord(char) < 32 for char in folder):
        raise ProfileError(
            COMMAND_UNSUPPORTED_REASON,
            "A v3 'imap store' needs an explicit non-empty -f/--folder (or -m/--mailbox); it was not sent.",
        )
    if (
        len(positionals) < 3
        or positionals[0] != "+FLAGS.SILENT"
        or positionals[1] != "(\\Deleted)"
    ):
        raise ProfileError(
            COMMAND_UNSUPPORTED_REASON,
            "A v3 'imap store' is bounded to '+FLAGS.SILENT (\\Deleted)' with explicit numeric UIDs; "
            "it was not sent.",
        )
    uid_tokens = positionals[2:]
    if any(_UID_TOKEN_PATTERN.fullmatch(uid) is None for uid in uid_tokens):
        raise ProfileError(
            COMMAND_UNSUPPORTED_REASON,
            "A v3 'imap store' accepts only explicit numeric UID tokens; it was not sent.",
        )
    return ["imap", "store", "-m", folder, "+FLAGS.SILENT", "(\\Deleted)", *uid_tokens]


def _translate_imap_raw(tokens: Sequence[str]) -> list[str]:
    """Map the bounded read-only capability probe or the SELECT+UID EXPUNGE script."""
    if len(tokens) != 3:
        raise ProfileError(
            COMMAND_UNSUPPORTED_REASON,
            "A v3 'imap raw' needs exactly one bounded script token; it was not sent.",
        )
    script = tokens[2]
    if not isinstance(script, str) or not script or "\x00" in script:
        raise ProfileError(
            COMMAND_UNSUPPORTED_REASON,
            "A v3 'imap raw' needs one non-empty bounded script token; it was not sent.",
        )
    if script.strip().upper() == "CAPABILITY":
        return ["imap", "raw", "CAPABILITY"]
    if "\r" in script.replace("\r\n", ""):
        raise ProfileError(
            COMMAND_UNSUPPORTED_REASON,
            "A v3 'imap raw' script must use CRLF or LF line separators only; it was not sent.",
        )
    lines = script.replace("\r\n", "\n").split("\n")
    if len(lines) != 2:
        raise ProfileError(
            COMMAND_UNSUPPORTED_REASON,
            "This v3 'imap raw' script form has no bounded mapping; it was not sent.",
        )
    select_match = _SELECT_SCRIPT_LINE.fullmatch(lines[0])
    expunge_match = _EXPUNGE_SCRIPT_LINE.fullmatch(lines[1])
    if select_match is None or expunge_match is None:
        raise ProfileError(
            COMMAND_UNSUPPORTED_REASON,
            "A v3 'imap raw' script is bounded to 'SELECT \"<folder>\"' followed by "
            "'UID EXPUNGE <uid-set>'; it was not sent.",
        )
    if _UID_SET_PATTERN.fullmatch(expunge_match.group(1)) is None:
        raise ProfileError(
            COMMAND_UNSUPPORTED_REASON,
            "A v3 'imap raw' UID EXPUNGE set accepts only numeric UIDs/ranges; it was not sent.",
        )
    return ["imap", "raw", script]


def _translate_imap(tokens: Sequence[str]) -> list[str]:
    if len(tokens) < 2:
        raise ProfileError(COMMAND_UNSUPPORTED_REASON, "This 'imap' command has no v3 mapping.")
    subcommand = tokens[1]
    if subcommand == "expunge":
        raise _mailbox_wide_expunge_error()
    if subcommand == "raw":
        return _translate_imap_raw(tokens)
    if subcommand == "store":
        return _translate_imap_store(tokens[2:])
    raise ProfileError(COMMAND_UNSUPPORTED_REASON, "This 'imap' command has no v3 mapping.")


def translate_v3_arguments(args: Sequence[str]) -> list[str]:
    """Translate the adapter's logical argv into the documented v3 argv.

    An argv that already starts with the v3 global ``--json`` marker is passed
    through unchanged: the profile-aware builders may emit final v3 tokens
    directly (for example an injected thread-map runner).  Every other argv is
    the v1-shaped logical request; an unmapped family raises a bounded
    :class:`ProfileError` instead of sending a wrong command.
    """
    tokens = [str(token) for token in args]
    if not tokens:
        raise ProfileError(COMMAND_UNSUPPORTED_REASON, "An empty argv has no v3 mapping.")
    if tokens[0] == "--json":
        return tokens
    tokens = _strip_output_format(tokens)
    if not tokens:
        raise ProfileError(COMMAND_UNSUPPORTED_REASON, "An output-only argv has no v3 mapping.")
    head = tokens[0]
    if head == "folder":
        return _translate_folder(tokens)
    if head == "envelope":
        return _translate_envelope(tokens)
    if head == "message":
        return _translate_message(tokens)
    if head == "flag":
        return _translate_flag(tokens)
    if head == "imap":
        return _translate_imap(tokens)
    raise ProfileError(
        COMMAND_UNSUPPORTED_REASON,
        "This Himalaya command family has no documented v3 mapping; it was not sent.",
    )

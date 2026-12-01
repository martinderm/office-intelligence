"""TDD tests for Issue #162: ``--order newest`` direct top-down paging + v3 ``after``/``before`` queries.

Hermetic suite covering:
1. ``_scan_unprocessed_emails(..., order="newest")`` without query on >300 envelopes
   calling ``get_newest_envelopes`` (never ``get_oldest_envelopes``) and yielding
   the newest envelopes without truncation at 300 or reversing.
2. ``order="newest"`` + ``skip_known=True`` under v3 inline skip-known via
   ``_ListedEnvelopes(..., profile=PROFILE_V3)`` across expanding ``fetch_sizes``
   with zero ``message read`` calls for known items.
3. ``order="oldest"`` continuing to use ``get_oldest_envelopes``.
4. ``get_newest_envelopes`` v3 ``_ListedEnvelopes`` (``max_pages=1``), v1 JSON
   list handling without reversing, fail-closed propagation of Exit 3
   (``himalaya_partial_listing_error``) and ``TRANSPORT_BLOCKED_REASON``, and
   ``HimalayaInvocationError("himalaya_listing_failed", ...)`` on unrecovered
   errors.
5. ``translate_v3_arguments`` translation of ``after``/``before`` date queries
   and fail-closed rejection of empty, whitespace, or ``..`` range values.
"""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

MAIL_DESK_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MAIL_DESK_ROOT / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import mail_desk_batch_runner as batch_runner  # noqa: E402
from core import himalaya  # noqa: E402
from core import himalaya_profile  # noqa: E402
from himalaya_v3_fixtures import (  # noqa: E402
    V1MailboxTransport,
    V3MailboxTransport,
    minimal_eml,
    parse_command,
    patched_himalaya,
    v3_envelope,
    v3_schema_payload,
)


class _ScriptedExitV3Transport(V3MailboxTransport):
    """V3 transport whose mailbox commands return scripted ``(code, stdout, stderr)``."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.custom_responder = None

    def execute(self, argv, kwargs):
        tokens = [str(token) for token in argv]
        if self.custom_responder is not None and not any(t in ("--version", "-V") for t in tokens):
            self.calls.append((tokens, dict(kwargs)))
            text = bool(kwargs.get("text"))
            code, stdout, stderr = self.custom_responder(tokens)
            return (
                code,
                stdout if text else stdout.encode("utf-8"),
                stderr if text else stderr.encode("utf-8"),
            )
        return super().execute(argv, kwargs)


def _seed_newest_first_envelopes(count: int) -> list[dict]:
    """Build ``count`` v3 envelopes ordered newest-first (``count`` down to ``1``)."""
    entries: list[dict] = []
    for num in range(count, 0, -1):
        day = ((num - 1) % 28) + 1
        month = ((num - 1) // 28) % 12 + 1
        entries.append(
            v3_envelope(
                str(num),
                message_id=f"msg-{num}@example.org",
                subject=f"Mail {num}",
                date=f"2026-{month:02d}-{day:02d}T10:00:00Z",
            )
        )
    return entries


def _read_envelope_ids(transport: V3MailboxTransport) -> list[str]:
    ids: list[str] = []
    for argv in transport.mailbox_calls:
        cmd = parse_command(argv)
        if cmd.name == "message read" and cmd.positionals:
            ids.append(cmd.positionals[-1])
    return ids


class ScanOrderNewestPagingTests(unittest.TestCase):
    """Direct top-down paging in ``_scan_unprocessed_emails`` for ``order='newest'``."""

    def test_order_newest_over_300_envelopes_calls_get_newest_and_returns_newest(self) -> None:
        envs = _seed_newest_first_envelopes(350)
        transport = V3MailboxTransport(envelopes={"INBOX": envs})
        for num in range(346, 351):
            transport.register_eml(str(num), minimal_eml(f"msg-{num}@example.org", subject=f"Mail {num}"))

        with tempfile.TemporaryDirectory() as tmpdir, \
                patched_himalaya(transport), \
                patch.object(batch_runner, "load_final_index", return_value={"items": {}}), \
                patch.object(batch_runner, "build_signature_index", return_value={}), \
                patch.object(batch_runner.time, "sleep"), \
                patch.object(
                    batch_runner,
                    "get_newest_envelopes",
                    wraps=batch_runner.get_newest_envelopes,
                ) as newest_spy, \
                patch.object(
                    batch_runner,
                    "get_oldest_envelopes",
                    wraps=batch_runner.get_oldest_envelopes,
                ) as oldest_spy:
            collected, known_count, skipped_known = batch_runner._scan_unprocessed_emails(
                "INBOX",
                5,
                order="newest",
                skip_known=False,
                data_dir=Path(tmpdir),
            )

        self.assertGreaterEqual(newest_spy.call_count, 1)
        self.assertEqual(0, oldest_spy.call_count)
        self.assertEqual(0, known_count)
        self.assertEqual(0, skipped_known)
        self.assertEqual(
            ["350", "349", "348", "347", "346"],
            [str(item["envelope_id"]) for item in collected],
        )

    def test_order_newest_skip_known_v3_inline_expanding_fetch_sizes_zero_reads_for_known(self) -> None:
        envs = _seed_newest_first_envelopes(350)
        transport = V3MailboxTransport(envelopes={"INBOX": envs})
        # Newest 30 envelopes (350..321) are known; 320..316 are unknown.
        known_items = {
            f"msg-{num}@example.org": {"message_id": f"msg-{num}@example.org", "final_folder": "Archive"}
            for num in range(321, 351)
        }
        for num in range(316, 321):
            transport.register_eml(str(num), minimal_eml(f"msg-{num}@example.org", subject=f"Mail {num}"))

        with tempfile.TemporaryDirectory() as tmpdir, \
                patched_himalaya(transport), \
                patch.object(batch_runner, "load_final_index", return_value={"items": known_items}), \
                patch.object(batch_runner, "build_signature_index", return_value={}), \
                patch.object(batch_runner.time, "sleep"), \
                patch.object(
                    batch_runner,
                    "get_newest_envelopes",
                    wraps=batch_runner.get_newest_envelopes,
                ) as newest_spy, \
                patch.object(
                    batch_runner,
                    "get_oldest_envelopes",
                    wraps=batch_runner.get_oldest_envelopes,
                ) as oldest_spy:
            collected, known_count, skipped_known = batch_runner._scan_unprocessed_emails(
                "INBOX",
                5,
                order="newest",
                skip_known=True,
                data_dir=Path(tmpdir),
            )

        self.assertEqual([25, 50], [call.args[1] for call in newest_spy.call_args_list])
        self.assertEqual(0, oldest_spy.call_count)
        self.assertEqual(30, known_count)
        self.assertEqual(30, skipped_known)
        self.assertEqual(
            ["320", "319", "318", "317", "316"],
            [str(item["envelope_id"]) for item in collected],
        )
        self.assertEqual(["320", "319", "318", "317", "316"], _read_envelope_ids(transport))

    def test_order_oldest_still_calls_get_oldest_envelopes(self) -> None:
        envs = _seed_newest_first_envelopes(10)
        transport = V3MailboxTransport(envelopes={"INBOX": envs})
        for num in range(1, 4):
            transport.register_eml(str(num), minimal_eml(f"msg-{num}@example.org", subject=f"Mail {num}"))

        with tempfile.TemporaryDirectory() as tmpdir, \
                patched_himalaya(transport), \
                patch.object(batch_runner, "load_final_index", return_value={"items": {}}), \
                patch.object(batch_runner, "build_signature_index", return_value={}), \
                patch.object(batch_runner.time, "sleep"), \
                patch.object(
                    batch_runner,
                    "get_oldest_envelopes",
                    wraps=batch_runner.get_oldest_envelopes,
                ) as oldest_spy, \
                patch.object(
                    batch_runner,
                    "get_newest_envelopes",
                    wraps=batch_runner.get_newest_envelopes,
                ) as newest_spy:
            collected, _known_count, _skipped_known = batch_runner._scan_unprocessed_emails(
                "INBOX",
                3,
                order="oldest",
                skip_known=False,
                data_dir=Path(tmpdir),
            )

        self.assertGreaterEqual(oldest_spy.call_count, 1)
        self.assertEqual(0, newest_spy.call_count)
        self.assertEqual(["1", "2", "3"], [str(item["envelope_id"]) for item in collected])


class GetNewestEnvelopesTests(unittest.TestCase):
    """Contract tests for ``get_newest_envelopes`` under v3, v1, and error paths."""

    def test_v3_returns_listed_envelopes_with_profile_v3_and_max_pages_1(self) -> None:
        transport = V3MailboxTransport()
        transport.schema_pages = {
            None: v3_schema_payload(
                envelopes=[
                    v3_envelope("350", message_id="350@example.org", date="2026-12-01T10:00:00Z"),
                    v3_envelope("349", message_id="349@example.org", date="2026-11-30T10:00:00Z"),
                    v3_envelope("348", message_id="348@example.org", date="2026-11-29T10:00:00Z"),
                ],
                next_page="2",
                total=10,
            ),
            "2": v3_schema_payload(
                envelopes=[
                    v3_envelope("347", message_id="347@example.org", date="2026-11-28T10:00:00Z"),
                ],
                next_page=None,
                total=10,
            ),
        }

        with patched_himalaya(transport):
            result = batch_runner.get_newest_envelopes("INBOX", 2)

        self.assertIsInstance(result, batch_runner._ListedEnvelopes)
        self.assertEqual(himalaya.PROFILE_V3, batch_runner._listing_profile(result))
        self.assertEqual(["350", "349"], [entry["id"] for entry in result])
        self.assertEqual(1, len(transport.mailbox_calls))
        self.assertNotIn("--page-token", transport.mailbox_calls[0])

    def test_v1_returns_json_list_without_reversing(self) -> None:
        transport = V1MailboxTransport()
        v1_payload = [
            {"id": "350", "subject": "Newest", "date": "2026-12-01 10:00+00:00"},
            {"id": "349", "subject": "Second", "date": "2026-11-30 10:00+00:00"},
            {"id": "348", "subject": "Third", "date": "2026-11-29 10:00+00:00"},
        ]

        def fake_execute(argv, kwargs):
            tokens = [str(t) for t in argv]
            if any(t in ("--version", "-V") for t in tokens):
                return V1MailboxTransport.execute(transport, argv, kwargs)
            text = bool(kwargs.get("text"))
            out = json.dumps(v1_payload)
            return (0, out if text else out.encode("utf-8"), "" if text else b"")

        transport.execute = fake_execute  # type: ignore[method-assign]
        with patched_himalaya(transport):
            result = batch_runner.get_newest_envelopes("INBOX", 2)

        self.assertEqual(["350", "349"], [entry["id"] for entry in result])

    def test_propagates_partial_listing_error_exit_3_fail_closed(self) -> None:
        transport = _ScriptedExitV3Transport()
        partial_payload = v3_schema_payload(
            envelopes=[v3_envelope("350", message_id="350@example.org")],
            errors=[{"kind": "imap-error", "message": "partial listing failure"}],
        )
        transport.custom_responder = lambda _argv: (3, json.dumps(partial_payload), "")

        with patched_himalaya(transport):
            with self.assertRaises(himalaya.HimalayaInvocationError) as ctx:
                batch_runner.get_newest_envelopes("INBOX", 5)

        self.assertEqual("himalaya_partial_listing_error", ctx.exception.reason_code)
        self.assertEqual(1, len(transport.mailbox_calls))

    def test_propagates_transport_blocked_reason_fail_closed(self) -> None:
        blocked = himalaya.HimalayaInvocationError(
            himalaya.TRANSPORT_BLOCKED_REASON,
            "transport blocked",
            {},
        )
        with patch.object(batch_runner, "run_himalaya", side_effect=blocked):
            with self.assertRaises(himalaya.HimalayaInvocationError) as ctx:
                batch_runner.get_newest_envelopes("INBOX", 5)

        self.assertEqual(himalaya.TRANSPORT_BLOCKED_REASON, ctx.exception.reason_code)

    def test_raises_himalaya_json_incompatible_on_v3_malformed_json(self) -> None:
        transport = _ScriptedExitV3Transport()
        transport.custom_responder = lambda _argv: (0, "not-valid-json", "")

        with patched_himalaya(transport):
            with self.assertRaises(himalaya.HimalayaInvocationError) as ctx:
                batch_runner.get_newest_envelopes("INBOX", 5)

        self.assertEqual("himalaya_json_incompatible", ctx.exception.reason_code)

    def test_raises_himalaya_listing_failed_on_v1_non_json_error(self) -> None:
        transport = V1MailboxTransport()

        def fake_execute(argv, kwargs):
            tokens = [str(t) for t in argv]
            if any(t in ("--version", "-V") for t in tokens):
                return V1MailboxTransport.execute(transport, argv, kwargs)
            text = bool(kwargs.get("text"))
            out = "not-valid-json"
            return (0, out if text else out.encode("utf-8"), "" if text else b"")

        transport.execute = fake_execute  # type: ignore[method-assign]
        with patched_himalaya(transport):
            with self.assertRaises(himalaya.HimalayaInvocationError) as ctx:
                batch_runner.get_newest_envelopes("INBOX", 5)

        self.assertEqual("himalaya_listing_failed", ctx.exception.reason_code)


class TranslateV3AfterBeforeTests(unittest.TestCase):
    """V3 query translation for ``after``/``before`` date operators."""

    def test_translates_after_and_before_queries(self) -> None:
        cases = [
            (
                ["-o", "json", "envelope", "list", "-f", "INBOX", "-s", "50", "after 2026-11-26"],
                ["--json", "envelope", "search", "date:2026-11-26..", "-m", "INBOX", "-s", "50"],
            ),
            (
                ["-o", "json", "envelope", "list", "-f", "INBOX", "-s", "50", "after:2026-11-26"],
                ["--json", "envelope", "search", "date:2026-11-26..", "-m", "INBOX", "-s", "50"],
            ),
            (
                ["-o", "json", "envelope", "list", "-f", "INBOX", "-s", "50", "after", "2026-11-26"],
                ["--json", "envelope", "search", "date:2026-11-26..", "-m", "INBOX", "-s", "50"],
            ),
            (
                ["-o", "json", "envelope", "list", "-f", "INBOX", "-s", "50", "after 2026-11-26 order by date desc"],
                ["--json", "envelope", "search", "date:2026-11-26..", "-m", "INBOX", "-s", "50", "--sort", "newest-first"],
            ),
            (
                ["-o", "json", "envelope", "list", "-f", "INBOX", "-s", "50", "before 2026-12-01"],
                ["--json", "envelope", "search", "date:..2026-12-01", "-m", "INBOX", "-s", "50"],
            ),
            (
                ["-o", "json", "envelope", "list", "-f", "INBOX", "-s", "50", "before:2026-12-01"],
                ["--json", "envelope", "search", "date:..2026-12-01", "-m", "INBOX", "-s", "50"],
            ),
            (
                ["-o", "json", "envelope", "list", "-f", "INBOX", "-s", "50", "before", "2026-12-01"],
                ["--json", "envelope", "search", "date:..2026-12-01", "-m", "INBOX", "-s", "50"],
            ),
        ]
        for argv, expected in cases:
            with self.subTest(argv=argv):
                self.assertEqual(expected, himalaya_profile.translate_v3_arguments(argv))

    def test_rejects_empty_whitespace_and_range_values_fail_closed(self) -> None:
        invalid_queries = [
            ["after:"],
            ["before:"],
            ["after   "],
            ["before   "],
            ["after"],
            ["before"],
            ["after 2026-11-26 2026-11-27"],
            ["after:2026-11-26 2026-11-27"],
            ["before:2026-12-01 2026-12-02"],
            ["after:2026-11-26..2026-12-01"],
            ["before:..2026-12-01"],
            ["after .."],
            ["before:2026-11-26.."],
        ]
        for query_tokens in invalid_queries:
            argv = ["-o", "json", "envelope", "list", "-f", "INBOX", "-s", "50", *query_tokens]
            with self.subTest(query_tokens=query_tokens):
                with self.assertRaises(himalaya_profile.ProfileError) as ctx:
                    himalaya_profile.translate_v3_arguments(argv)
                self.assertEqual(himalaya_profile.SEARCH_QUERY_UNSUPPORTED_REASON, ctx.exception.reason_code)


if __name__ == "__main__":
    unittest.main()

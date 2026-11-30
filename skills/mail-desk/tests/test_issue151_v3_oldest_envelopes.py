"""Regression tests for Issue #151: Himalaya v3 oldest-envelopes paging, Exit 3, and fail-closed listing.

Hermetic TDD suite covering:
1. Bounded 1-page paging in ``get_oldest_envelopes()`` (``max_pages=1``; ``nextPage`` ignored).
2. Clean empty v3 primary response returns ``[]`` without running the 4-pass fallback loop.
3. Fail-closed ``get_oldest_envelopes()`` and runner ``draft`` mode on listing failures
   (no false ``is_empty: true`` / ``inbox_zero: true``).
4. Explicit Himalaya v3 Exit Code 3 handling:
   - Structured ``himalaya_partial_listing_error`` with ``exit_code=3``, ``errors_count``,
     ``envelopes_count``, bounded sanitized ``listing_errors`` (max 10 entries), and stats recording.
   - Immediate propagation through ``get_oldest_envelopes()`` without fallback retries.
   - Malformed / non-JSON Exit Code 3 remains ``himalaya_command_failed`` with ``details["exit_code"] == 3``.
"""

from __future__ import annotations

import contextlib
import io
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
from himalaya_v3_fixtures import (  # noqa: E402
    V1MailboxTransport,
    V3MailboxTransport,
    patched_himalaya,
    v3_envelope,
    v3_schema_payload,
)


class _ScriptedExitV3Transport(V3MailboxTransport):
    """V3 transport whose mailbox commands can return custom ``(returncode, stdout, stderr)``."""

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


class GetOldestEnvelopesV3PagingTests(unittest.TestCase):
    """Bounded 1-page paging and clean empty primary return for v3 ``get_oldest_envelopes``."""

    def test_v3_oldest_first_stops_after_one_page_and_ignores_next_page(self) -> None:
        transport = V3MailboxTransport()
        page_1 = v3_schema_payload(
            envelopes=[
                v3_envelope("41", message_id="a@example.org", date="2024-01-01T00:00:00Z"),
                v3_envelope("42", message_id="b@example.org", date="2024-01-02T00:00:00Z"),
                v3_envelope("43", message_id="c@example.org", date="2024-01-03T00:00:00Z"),
            ],
            next_page="2",
            total=10,
        )
        page_2 = v3_schema_payload(
            envelopes=[
                v3_envelope("44", message_id="d@example.org", date="2024-01-04T00:00:00Z"),
            ],
            next_page=None,
            total=10,
        )

        def answer_search(command) -> str:
            token = command.option("--page-token")
            if token is None:
                return json.dumps(page_1)
            return json.dumps(page_2)

        transport.on("envelope search", answer_search)

        with patched_himalaya(transport):
            result = batch_runner.get_oldest_envelopes("INBOX", 2)

        self.assertEqual(["41", "42"], [entry["id"] for entry in result])
        self.assertEqual(1, len(transport.mailbox_calls))
        argv = transport.mailbox_calls[0]
        self.assertIn("--sort", argv)
        self.assertIn("oldest-first", argv)
        self.assertNotIn("--page-token", argv)

    def test_v3_clean_empty_primary_response_skips_fallback_loop(self) -> None:
        transport = V3MailboxTransport()
        transport.on(
            "envelope search",
            lambda _cmd: json.dumps(
                v3_schema_payload(envelopes=[], errors=[], next_page=None, total=0)
            ),
        )

        with patched_himalaya(transport):
            result = batch_runner.get_oldest_envelopes("INBOX", 10)

        self.assertEqual([], result)
        self.assertEqual(1, len(transport.mailbox_calls))
        self.assertIn("--sort", transport.mailbox_calls[0])
        self.assertIn("oldest-first", transport.mailbox_calls[0])


class GetOldestEnvelopesFailClosedTests(unittest.TestCase):
    """Listing failures must fail closed and never emit false ``inbox_zero`` / ``is_empty``."""

    def test_get_oldest_envelopes_raises_when_all_listing_attempts_fail(self) -> None:
        transport = _ScriptedExitV3Transport()
        transport.custom_responder = lambda _argv: (1, "", "imap fatal listing error")

        with patched_himalaya(transport):
            with self.assertRaises(himalaya.HimalayaInvocationError):
                batch_runner.get_oldest_envelopes("INBOX", 5)

    def test_v1_fallback_clean_empty_returns_empty_even_after_primary_error(self) -> None:
        transport = V1MailboxTransport()
        calls: list[list[str]] = []

        def fake_execute(argv, kwargs):
            tokens = [str(t) for t in argv]
            if any(t in ("--version", "-V") for t in tokens):
                return V1MailboxTransport.execute(transport, argv, kwargs)
            calls.append(tokens)
            text = bool(kwargs.get("text"))
            if "order" in tokens:
                err = "unsupported sort"
                return (1, "" if text else b"", err if text else err.encode("utf-8"))
            out = "[]"
            return (0, out if text else out.encode("utf-8"), "" if text else b"")

        transport.execute = fake_execute  # type: ignore[method-assign]
        with patched_himalaya(transport):
            result = batch_runner.get_oldest_envelopes("INBOX", 5)

        self.assertEqual([], result)
        self.assertGreaterEqual(len(calls), 2)

    def test_runner_draft_mode_fails_closed_without_inbox_zero_on_listing_error(self) -> None:
        transport = _ScriptedExitV3Transport()
        transport.custom_responder = lambda _argv: (1, "", "imap fatal listing error")

        with tempfile.TemporaryDirectory() as temporary:
            data_dir = Path(temporary) / "data" / "mail-desk"
            data_dir.mkdir(parents=True)
            stdout = io.StringIO()
            with patched_himalaya(transport), \
                    patch.object(batch_runner, "resolve_data_dir", return_value=data_dir), \
                    patch.object(batch_runner, "_bind_mailbox_mode", return_value=(data_dir, {"account": "test-acc"}, None)), \
                    patch.object(sys, "argv", ["mail_desk_batch_runner.py", "--draft", "5", "--data-dir", str(data_dir)]), \
                    contextlib.redirect_stdout(stdout):
                exit_code = batch_runner.main()

        self.assertNotEqual(0, exit_code)
        envelope = json.loads(stdout.getvalue())
        self.assertFalse(envelope["success"])
        data = envelope.get("data") or {}
        self.assertIsNot(True, data.get("is_empty"))
        self.assertIsNot(True, data.get("inbox_zero"))
        error_details = (envelope.get("error") or {}).get("details") or {}
        self.assertTrue(error_details.get("reason_code"))


class HimalayaV3ExitCode3Tests(unittest.TestCase):
    """Explicit Himalaya v3 Exit Code 3 handling in ``run_himalaya`` and ``get_oldest_envelopes``."""

    def test_exit_3_with_partial_listing_json_raises_structured_error_and_records_stats(self) -> None:
        errors = [{"message": f"folder error #{i}\nline2"} for i in range(12)]
        payload = {
            "envelopes": [
                v3_envelope("41", message_id="a@example.org", subject="Confidential Subject"),
                v3_envelope("42", message_id="b@example.org", subject="Another Subject"),
            ],
            "errors": errors,
            "nextPage": None,
            "total": 2,
        }
        transport = _ScriptedExitV3Transport()
        transport.custom_responder = lambda _argv: (3, json.dumps(payload), "")

        with patched_himalaya(transport), himalaya.transport_stats_session(start_budget=100) as stats:
            with self.assertRaises(himalaya.HimalayaInvocationError) as ctx:
                himalaya.run_himalaya(
                    ["-o", "json", "envelope", "list", "-f", "INBOX", "-s", "10"],
                    purpose="list",
                )

        exc = ctx.exception
        self.assertEqual("himalaya_partial_listing_error", exc.reason_code)
        self.assertEqual(3, exc.details.get("exit_code"))
        self.assertEqual(12, exc.details.get("errors_count"))
        self.assertEqual(2, exc.details.get("envelopes_count"))
        listing_errors = exc.details.get("listing_errors")
        self.assertIsInstance(listing_errors, list)
        self.assertEqual(10, len(listing_errors))
        self.assertNotIn("Confidential Subject", json.dumps(exc.details))
        snapshot = stats.snapshot()
        self.assertGreaterEqual(snapshot["errors"], 1)

    def test_get_oldest_envelopes_propagates_partial_listing_error_without_fallback(self) -> None:
        payload = v3_schema_payload(
            envelopes=[v3_envelope("41", message_id="a@example.org")],
            errors=[{"message": "backend partial failure"}],
            next_page=None,
            total=1,
        )
        transport = _ScriptedExitV3Transport()
        transport.custom_responder = lambda _argv: (3, json.dumps(payload), "")

        with patched_himalaya(transport):
            with self.assertRaises(himalaya.HimalayaInvocationError) as ctx:
                batch_runner.get_oldest_envelopes("INBOX", 5)

        self.assertEqual("himalaya_partial_listing_error", ctx.exception.reason_code)
        self.assertEqual(1, len(transport.mailbox_calls))

    def test_exit_3_with_malformed_stdout_stays_command_failed_with_exit_code_3(self) -> None:
        transport = _ScriptedExitV3Transport()
        transport.custom_responder = lambda _argv: (3, "not-valid-json", "unexpected failure")

        with patched_himalaya(transport):
            with self.assertRaises(himalaya.HimalayaInvocationError) as ctx:
                himalaya.run_himalaya(
                    ["-o", "json", "envelope", "list", "-f", "INBOX", "-s", "10"],
                    purpose="list",
                )

        self.assertEqual("himalaya_command_failed", ctx.exception.reason_code)
        self.assertEqual(3, ctx.exception.details.get("exit_code"))


if __name__ == "__main__":
    unittest.main()

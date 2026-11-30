"""Issue #103: Himalaya v3 inline known-skip without ``envelope thread`` / ``-s 500``.

Tests for the 4 acceptance groups in ``spec.md``:
a) ``v3_envelope_skip_entry(envelope)`` fail-closed validation.
b) ``collect_candidate_emails(..., skip_known=True)`` default v3 scan skips known
   envelopes inline with zero ``envelope thread`` or ``-s 500`` calls and zero
   ``listing_envelope_thread_map`` tracker steps, while unknown or invalid-MID
   envelopes are read individually.
c) Query branch (``query="subject:foo"``, ``skip_known=True``) under v3 uses
   inline ``v3_envelope_skip_entry`` without ``envelope thread`` / ``-s 500``.
d) ``skip_known=False`` (``--no-skip-known``) under v3 never skips known mails
   even when ``env["message_id"]`` is in the final-location index.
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
sys.path.insert(0, str(MAIL_DESK_ROOT / "tests"))

from core import himalaya  # noqa: E402
from core.known_skip import EnvelopeThreadEntry  # noqa: E402
from himalaya_v3_fixtures import (  # noqa: E402
    V3MailboxTransport,
    minimal_eml,
    parse_command,
    patched_himalaya,
    v3_envelope,
    v3_schema_payload,
)
import mail_desk_batch_runner as runner  # noqa: E402


class _Tracker:
    def __init__(self) -> None:
        self.steps: list[str] = []

    def step(self, step_name: str, **_kwargs: object) -> None:
        self.steps.append(step_name)

    def advance_item(self, **_kwargs: object) -> None:
        self.steps.append("advance_item")


def _has_thread_or_500_list(transport: V3MailboxTransport) -> bool:
    for argv in transport.mailbox_calls:
        cmd = parse_command(argv)
        if cmd.name == "envelope thread":
            return True
        if cmd.name == "envelope list" and cmd.option("-s", "--page-size") == "500":
            return True
    return False


def _read_envelope_ids(transport: V3MailboxTransport) -> list[str]:
    ids: list[str] = []
    for argv in transport.mailbox_calls:
        cmd = parse_command(argv)
        if cmd.name == "message read" and cmd.positionals:
            ids.append(cmd.positionals[-1])
    return ids


class V3EnvelopeSkipEntryTests(unittest.TestCase):
    """Acceptance group (a): fail-closed ``v3_envelope_skip_entry``."""

    def test_valid_decimal_id_subject_and_message_id_return_entry(self) -> None:
        from core.known_skip import v3_envelope_skip_entry

        cases = [
            (
                {"id": "41", "subject": "Hello", "message_id": "Msg@Example.ORG"},
                EnvelopeThreadEntry("msg@example.org", "Hello"),
            ),
            (
                {"id": 41, "subject": "", "message_id": "<Nested@Sub.Example.org>"},
                EnvelopeThreadEntry("nested@sub.example.org", ""),
            ),
            (
                {"id": "0007", "subject": "Zero padded", "message_id": "  <Padded@Example.test>  "},
                EnvelopeThreadEntry("padded@example.test", "Zero padded"),
            ),
        ]
        for envelope, expected in cases:
            with self.subTest(envelope=envelope):
                self.assertEqual(expected, v3_envelope_skip_entry(envelope))

    def test_invalid_inputs_fail_closed_to_none(self) -> None:
        from core.known_skip import v3_envelope_skip_entry

        invalid_envelopes: list[object] = [
            None,
            [],
            "not-a-dict",
            {"id": "0", "subject": "Sub", "message_id": "a@example.org"},
            {"id": "00", "subject": "Sub", "message_id": "a@example.org"},
            {"id": 0, "subject": "Sub", "message_id": "a@example.org"},
            {"id": " 7", "subject": "Sub", "message_id": "a@example.org"},
            {"id": "7 ", "subject": "Sub", "message_id": "a@example.org"},
            {"id": True, "subject": "Sub", "message_id": "a@example.org"},
            {"id": None, "subject": "Sub", "message_id": "a@example.org"},
            {"id": "7", "subject": None, "message_id": "a@example.org"},
            {"id": "7", "subject": 123, "message_id": "a@example.org"},
            {"id": "7", "subject": "Sub"},
            {"id": "7", "subject": "Sub", "message_id": None},
            {"id": "7", "subject": "Sub", "message_id": ""},
            {"id": "7", "subject": "Sub", "message_id": "   "},
            {"id": "7", "subject": "Sub", "message_id": 42},
            {"id": "7", "subject": "Sub", "message_id": "a@@example.org"},
            {"id": "7", "subject": "Sub", "message_id": "a b@example.org"},
            {"id": "7", "subject": "Sub", "message_id": "a@generated"},
            {"id": "7", "subject": "Sub", "message_id": "<a@Generated>"},
        ]
        for envelope in invalid_envelopes:
            with self.subTest(envelope=envelope):
                self.assertIsNone(v3_envelope_skip_entry(envelope))  # type: ignore[arg-type]


class V3CollectCandidateEmailsInlineSkipTests(unittest.TestCase):
    """Acceptance groups (b), (c), (d): v3 inline skip in ``collect_candidate_emails``."""

    def test_default_scan_skips_known_inline_without_thread_or_500_list(self) -> None:
        known_env = v3_envelope("1", message_id="known@example.org", subject="Known Mail")
        unknown_env = v3_envelope("2", message_id="unknown@example.org", subject="Unknown Mail")
        invalid_mid_env = v3_envelope("3", message_id="bad@generated", subject="Invalid MID Mail")

        transport = V3MailboxTransport(envelopes={"INBOX": [known_env, unknown_env, invalid_mid_env]})
        transport.register_eml("2", minimal_eml("unknown@example.org", subject="Unknown Mail"))
        transport.register_eml("3", minimal_eml("real-after-read@example.org", subject="Invalid MID Mail"))

        known_items = {
            "known@example.org": {"message_id": "known@example.org", "final_folder": "Archive"},
        }
        tracker = _Tracker()

        with tempfile.TemporaryDirectory() as temporary, \
                patched_himalaya(transport), \
                himalaya.transport_stats_session(start_budget=100) as stats, \
                patch.object(runner, "load_final_index", return_value={"items": known_items}), \
                patch.object(runner, "build_signature_index", return_value={}), \
                patch.object(runner.time, "sleep"):
            collected, known_count, skipped_known = runner._scan_unprocessed_emails(
                "INBOX",
                5,
                data_dir=Path(temporary),
                skip_known=True,
                tracker=tracker,
            )

        snapshot = stats.snapshot()
        self.assertEqual(1, skipped_known)
        self.assertEqual(1, known_count)
        self.assertEqual(["2", "3"], [item["envelope_id"] for item in collected])
        self.assertNotIn("1", _read_envelope_ids(transport))
        self.assertNotIn("envelope thread", snapshot["commands"])
        self.assertEqual(0, snapshot["errors"])
        self.assertFalse(_has_thread_or_500_list(transport))
        self.assertNotIn("listing_envelope_thread_map", tracker.steps)

    def test_query_branch_skips_known_inline_without_thread_or_500_list(self) -> None:
        known_env = v3_envelope("11", message_id="known-q@example.org", subject="foo known")
        unknown_env = v3_envelope("12", message_id="unknown-q@example.org", subject="foo unknown")

        transport = V3MailboxTransport(envelopes={"INBOX": [known_env, unknown_env]})
        transport.register_eml("12", minimal_eml("unknown-q@example.org", subject="foo unknown"))
        transport.on(
            "envelope search",
            lambda _cmd: json.dumps(v3_schema_payload([known_env, unknown_env])),
        )

        known_items = {
            "known-q@example.org": {"message_id": "known-q@example.org", "final_folder": "Archive"},
        }
        tracker = _Tracker()

        with tempfile.TemporaryDirectory() as temporary, \
                patched_himalaya(transport), \
                himalaya.transport_stats_session(start_budget=100) as stats, \
                patch.object(runner, "load_final_index", return_value={"items": known_items}), \
                patch.object(runner, "build_signature_index", return_value={}), \
                patch.object(runner.time, "sleep"):
            collected, known_count, skipped_known = runner._scan_unprocessed_emails(
                "INBOX",
                5,
                query="subject:foo",
                data_dir=Path(temporary),
                skip_known=True,
                tracker=tracker,
            )

        snapshot = stats.snapshot()
        self.assertEqual(1, skipped_known)
        self.assertEqual(1, known_count)
        self.assertEqual(["12"], [item["envelope_id"] for item in collected])
        self.assertNotIn("11", _read_envelope_ids(transport))
        self.assertNotIn("envelope thread", snapshot["commands"])
        self.assertEqual(0, snapshot["errors"])
        self.assertFalse(_has_thread_or_500_list(transport))
        self.assertNotIn("listing_envelope_thread_map", tracker.steps)

    def test_skip_known_false_never_skips_known_v3_mail(self) -> None:
        known_env = v3_envelope("21", message_id="known-noskip@example.org", subject="Keep Me")

        transport = V3MailboxTransport(envelopes={"INBOX": [known_env]})
        transport.register_eml("21", minimal_eml("known-noskip@example.org", subject="Keep Me"))

        known_items = {
            "known-noskip@example.org": {"message_id": "known-noskip@example.org", "final_folder": "Archive"},
        }
        tracker = _Tracker()

        with tempfile.TemporaryDirectory() as temporary, \
                patched_himalaya(transport), \
                himalaya.transport_stats_session(start_budget=100) as stats, \
                patch.object(runner, "load_final_index", return_value={"items": known_items}), \
                patch.object(runner, "build_signature_index", return_value={}), \
                patch.object(runner.time, "sleep"):
            collected, known_count, skipped_known = runner._scan_unprocessed_emails(
                "INBOX",
                5,
                data_dir=Path(temporary),
                skip_known=False,
                tracker=tracker,
            )

        snapshot = stats.snapshot()
        self.assertEqual(0, skipped_known)
        self.assertEqual(1, known_count)
        self.assertEqual(["21"], [item["envelope_id"] for item in collected])
        self.assertTrue(collected[0]["is_known"])
        self.assertIn("21", _read_envelope_ids(transport))
        self.assertNotIn("envelope thread", snapshot["commands"])
        self.assertEqual(0, snapshot["errors"])
        self.assertFalse(_has_thread_or_500_list(transport))
        self.assertNotIn("listing_envelope_thread_map", tracker.steps)


if __name__ == "__main__":
    unittest.main()

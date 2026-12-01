"""TDD tests for Issue #160: v3 verify_in_target_folder messageId-first matching & diagnostics."""

from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest

MAIL_DESK_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MAIL_DESK_ROOT / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from core import himalaya  # noqa: E402
from core.modes import reconcile as reconcile_mode  # noqa: E402
from core.recovery import BatchRecoveryJournal  # noqa: E402
from himalaya_v3_fixtures import (  # noqa: E402
    V3MailboxTransport,
    patched_himalaya,
    v3_envelope,
    v3_schema_payload,
)

ISSUE_160_MSG_ID = "f3a16f42-2727-43e0-bf45-4e656537fd1c@read.ai"
ISSUE_160_PASSED_SUBJECT = "🗓 2nd Steering Committee Meeting on November 25, 2026 | Read Meeting Report"
ISSUE_160_LISTING_SUBJECT = "🗓 2nd Steering Committee Meeting on November 25,20"


class Issue160V3VerifyMsgIdTests(unittest.TestCase):
    def _v3_transport(self, folder: str, entries: list[dict]) -> V3MailboxTransport:
        transport = V3MailboxTransport(folders=("INBOX", folder))
        transport.schema_pages = {None: v3_schema_payload(entries)}
        return transport

    def test_repro_issue160_v3_message_id_matches_when_subject_differs_and_records_diagnostics(self) -> None:
        transport = self._v3_transport(
            "Read-Reports",
            [
                v3_envelope("225", message_id="other-msg@example.test", subject="Unrelated"),
                v3_envelope("226", message_id=ISSUE_160_MSG_ID, subject=ISSUE_160_LISTING_SUBJECT),
            ],
        )
        diagnostics: dict = {}
        with patched_himalaya(transport):
            result = himalaya.verify_in_target_folder(
                "Read-Reports",
                ISSUE_160_MSG_ID,
                subject=ISSUE_160_PASSED_SUBJECT,
                diagnostics=diagnostics,
            )

        self.assertEqual(result, "226")
        self.assertEqual(diagnostics.get("envelopes_seen"), 2)
        self.assertEqual(diagnostics.get("candidate_count"), 1)
        self.assertEqual(diagnostics.get("header_reads"), [])

    def test_duplicate_message_id_prefers_exact_case_insensitive_subject_match(self) -> None:
        transport = self._v3_transport(
            "Archive",
            [
                v3_envelope("301", message_id=ISSUE_160_MSG_ID, subject="Monthly Report (truncated)"),
                v3_envelope("302", message_id=ISSUE_160_MSG_ID, subject="  monthly report  "),
            ],
        )
        diagnostics: dict = {}
        with patched_himalaya(transport):
            result = himalaya.verify_in_target_folder(
                "Archive",
                ISSUE_160_MSG_ID,
                subject="Monthly Report",
                diagnostics=diagnostics,
            )

        self.assertEqual(result, "302")
        self.assertEqual(diagnostics.get("envelopes_seen"), 2)
        self.assertEqual(diagnostics.get("candidate_count"), 2)

    def test_duplicate_message_id_without_exact_subject_returns_first_newest_first(self) -> None:
        transport = self._v3_transport(
            "Archive",
            [
                v3_envelope("401", message_id=ISSUE_160_MSG_ID, subject="Variant A"),
                v3_envelope("402", message_id=ISSUE_160_MSG_ID, subject="Variant B"),
            ],
        )
        for subject in ("Completely Different Subject", ""):
            with self.subTest(subject=subject), patched_himalaya(transport):
                diagnostics: dict = {}
                result = himalaya.verify_in_target_folder(
                    "Archive",
                    ISSUE_160_MSG_ID,
                    subject=subject,
                    diagnostics=diagnostics,
                )
                self.assertEqual(result, "401")
                self.assertEqual(diagnostics.get("envelopes_seen"), 2)
                self.assertEqual(diagnostics.get("candidate_count"), 2)

    def test_angle_bracketed_target_message_id_matches_v3_listing(self) -> None:
        transport = self._v3_transport(
            "Read-Reports",
            [
                v3_envelope("226", message_id=f"<{ISSUE_160_MSG_ID}>", subject=ISSUE_160_LISTING_SUBJECT),
            ],
        )
        diagnostics: dict = {}
        with patched_himalaya(transport):
            result = himalaya.verify_in_target_folder(
                "Read-Reports",
                f"<{ISSUE_160_MSG_ID.upper()}>",
                subject=ISSUE_160_PASSED_SUBJECT,
                diagnostics=diagnostics,
            )

        self.assertEqual(result, "226")
        self.assertEqual(diagnostics.get("envelopes_seen"), 1)
        self.assertEqual(diagnostics.get("candidate_count"), 1)

    def test_empty_or_whitespace_target_message_id_fails_closed(self) -> None:
        transport = self._v3_transport(
            "Archive",
            [
                v3_envelope("501", message_id="", subject="Empty ID"),
                v3_envelope("502", message_id=None, subject="Null ID"),
            ],
        )
        for bad_id in ("", "   \t  "):
            with self.subTest(target_msg_id=bad_id), patched_himalaya(transport):
                diagnostics: dict = {}
                result = himalaya.verify_in_target_folder(
                    "Archive",
                    bad_id,
                    subject="Empty ID",
                    diagnostics=diagnostics,
                )
                self.assertIsNone(result)

    def test_missing_message_id_in_v3_listing_records_zero_candidates(self) -> None:
        transport = self._v3_transport(
            "Read-Reports",
            [
                v3_envelope("101", message_id="other-1@example.test", subject=ISSUE_160_PASSED_SUBJECT),
                v3_envelope("102", message_id="other-2@example.test", subject="Other"),
                v3_envelope("103", message_id=None, subject="No ID"),
            ],
        )
        diagnostics: dict = {}
        with patched_himalaya(transport):
            result = himalaya.verify_in_target_folder(
                "Read-Reports",
                ISSUE_160_MSG_ID,
                subject=ISSUE_160_PASSED_SUBJECT,
                diagnostics=diagnostics,
            )

        self.assertIsNone(result)
        self.assertEqual(diagnostics.get("envelopes_seen"), 3)
        self.assertEqual(diagnostics.get("candidate_count"), 0)

    def test_reconcile_v3_listing_with_no_candidate_env_id_verifies_via_message_id(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            data_dir = Path(temporary) / "data" / "mail-desk"
            data_dir.mkdir(parents=True)
            journal = BatchRecoveryJournal(data_dir, "issue160-reconcile")
            record = journal.ensure_item(
                {
                    "envelope_id": "99",
                    "message_id": ISSUE_160_MSG_ID,
                    "source_folder": "INBOX",
                    "subject": ISSUE_160_PASSED_SUBJECT,
                    "from": "reports@read.ai",
                    "date": "2026-11-25T10:00:00Z",
                    "action": {"type": "copy_as_move", "target_folder": "Read-Reports"},
                    "decision": {},
                    "synthesis_targets": [],
                }
            )
            journal.transition(record, "copied")

            transport = self._v3_transport(
                "Read-Reports",
                [
                    v3_envelope("225", message_id="other@example.test", subject="Unrelated"),
                    v3_envelope("226", message_id=ISSUE_160_MSG_ID, subject=ISSUE_160_LISTING_SUBJECT),
                ],
            )
            with patched_himalaya(transport):
                report = reconcile_mode.run_reconcile_mode(
                    {"run_id": "issue160-reconcile", "check_folders": True},
                    data_dir=data_dir,
                    dependencies={"verify_in_target_folder": himalaya.verify_in_target_folder},
                )

            row = report["results"][0]
            self.assertIsNone(row["candidate_env_id"])
            self.assertTrue(row["folder_verified"])
            self.assertEqual(row["current_envelope_id"], "226")
            self.assertEqual(row["verify_diagnostics"].get("envelopes_seen"), 2)
            self.assertEqual(row["verify_diagnostics"].get("candidate_count"), 1)


if __name__ == "__main__":
    unittest.main()

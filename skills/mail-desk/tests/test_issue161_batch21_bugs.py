"""Regression tests for Issue #161 Batch-21 bugs (v3 search fallback & manifest guard).

Hermetic unit tests using ``V3MailboxTransport``, ``patched_himalaya``, and
``tempfile.TemporaryDirectory`` — no real Himalaya process is ever started.
"""

from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

MAIL_DESK_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = MAIL_DESK_ROOT / "scripts"
TESTS = Path(__file__).resolve().parent

if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
if str(TESTS) not in sys.path:
    sys.path.insert(0, str(TESTS))

import mail_desk_himalaya_client as client  # noqa: E402
import mail_desk_move_and_patch as move_and_patch  # noqa: E402
from core import himalaya  # noqa: E402
from core.common import normalize_message_id  # noqa: E402
from himalaya_v3_fixtures import (  # noqa: E402
    V3MailboxTransport,
    parse_command,
    patched_himalaya,
    v3_envelope,
    v3_schema_payload,
)


def _mailbox_commands(transport: V3MailboxTransport) -> list[list[str]]:
    """Return every recorded non-version argv of ``transport``."""
    return list(transport.mailbox_calls)


def _invoke_main(module, argv: list[str]) -> tuple[int, dict, str]:
    """Invoke ``module.main`` with patched ``sys.argv`` and parse JSON stdout."""
    stdout, stderr = io.StringIO(), io.StringIO()
    with patch.object(sys, "argv", [module.__name__, *argv]), redirect_stdout(stdout), redirect_stderr(stderr):
        code = module.main()
    payload = json.loads(stdout.getvalue())
    return code, payload, stderr.getvalue()


class SearchMailboxV3ListingFallbackTests(unittest.TestCase):
    """``core.himalaya.search_mailbox`` listing fallback and fail-closed refusals under v3."""

    def test_v3_page1_listing_fallback_matches_normalized_mid_without_message_read(self) -> None:
        transport = V3MailboxTransport(
            envelopes={
                "INBOX": [
                    v3_envelope(
                        "10064",
                        message_id="CASE-161@Example.ORG",
                        subject="Evolve Update",
                        from_name="Alice",
                        from_email="alice@example.org",
                        date="2026-12-01T07:00:00Z",
                    )
                ]
            }
        )
        transport.on("envelope search", lambda _cmd: json.dumps(v3_schema_payload([])))

        with patched_himalaya(transport):
            matches = himalaya.search_mailbox(
                message_ids=["  <case-161@example.org>  "],
                folders=["INBOX"],
            )

        self.assertEqual(1, len(matches))
        self.assertEqual(
            {
                "folder": "INBOX",
                "envelope_id": "10064",
                "message_id": "case-161@example.org",
                "subject": "Evolve Update",
                "from": "Alice alice@example.org",
                "date": "2026-12-01T07:00:00Z",
            },
            matches[0],
        )

        cmds = [parse_command(argv) for argv in _mailbox_commands(transport)]
        names = [cmd.name for cmd in cmds]
        self.assertIn("envelope search", names)
        self.assertNotIn("message read", names)
        search_cmd = next(cmd for cmd in cmds if cmd.name == "envelope search")
        self.assertEqual(["mid:case-161@example.org"], search_cmd.positionals)

    def test_v3_single_folder_walks_bounded_next_page_and_stops_early_on_match(self) -> None:
        transport = V3MailboxTransport(folders=("INBOX",))
        transport.schema_pages = {
            None: v3_schema_payload(
                [v3_envelope("10001", message_id="other1@example.org", subject="Other 1")],
                next_page="page-2",
            ),
            "page-2": v3_schema_payload(
                [
                    v3_envelope(
                        "10064",
                        message_id="TARGET@EXAMPLE.ORG",
                        subject="Page 2 Match",
                        from_name="Bob",
                        from_email="bob@example.org",
                        date="2026-12-01T07:10:00Z",
                    )
                ],
                next_page="page-3",
            ),
            "page-3": v3_schema_payload(
                [v3_envelope("10099", message_id="other3@example.org", subject="Other 3")],
                next_page=None,
            ),
        }
        transport.on("envelope search", lambda _cmd: json.dumps(v3_schema_payload([])))

        with patched_himalaya(transport):
            matches = himalaya.search_mailbox(
                message_ids=["<target@example.org>"],
                folders=["INBOX"],
            )

        self.assertEqual(1, len(matches))
        self.assertEqual("10064", matches[0]["envelope_id"])
        self.assertEqual("INBOX", matches[0]["folder"])
        self.assertEqual("target@example.org", matches[0]["message_id"])

        cmds = [parse_command(argv) for argv in _mailbox_commands(transport)]
        list_cmds = [cmd for cmd in cmds if cmd.name == "envelope list"]
        page_tokens = [cmd.option("--page-token") for cmd in list_cmds]
        self.assertEqual([None, "page-2"], page_tokens)
        self.assertNotIn("page-3", page_tokens)

        search_index = next(i for i, cmd in enumerate(cmds) if cmd.name == "envelope search")
        page2_index = next(
            i for i, cmd in enumerate(cmds) if cmd.name == "envelope list" and cmd.option("--page-token") == "page-2"
        )
        self.assertLess(search_index, page2_index)
        self.assertNotIn("message read", [cmd.name for cmd in cmds])

    def test_v3_search_still_fails_closed_on_timeout_unsupported_query_and_bad_json(self) -> None:
        # 1. Timeout on envelope search mid:
        timeout_transport = V3MailboxTransport(
            envelopes={"INBOX": [v3_envelope("10064", message_id="x@example.org")]}
        )

        def raise_timeout(cmd):
            raise subprocess.TimeoutExpired(cmd.argv, 30)

        timeout_transport.on("envelope search", raise_timeout)
        with patched_himalaya(timeout_transport):
            with self.assertRaises(himalaya.HimalayaInvocationError) as raised_timeout:
                himalaya.search_mailbox(message_ids=["x@example.org"], folders=["INBOX"])
        self.assertEqual("himalaya_timeout", raised_timeout.exception.reason_code)

        # 2. Unsupported free-text query:
        unsupported_transport = V3MailboxTransport(
            envelopes={"INBOX": [v3_envelope("10064", message_id="x@example.org")]}
        )
        with patched_himalaya(unsupported_transport):
            with self.assertRaises(himalaya.HimalayaInvocationError) as raised_unsupported:
                himalaya.search_mailbox(query="invoice 2026", folders=["INBOX"])
        self.assertEqual("himalaya_search_query_unsupported", raised_unsupported.exception.reason_code)

        # 3. Malformed JSON on envelope search mid:
        bad_json_transport = V3MailboxTransport(
            envelopes={"INBOX": [v3_envelope("10064", message_id="x@example.org")]}
        )
        bad_json_transport.on("envelope search", lambda _cmd: "{not-valid-json")
        with patched_himalaya(bad_json_transport):
            with self.assertRaises(himalaya.HimalayaInvocationError) as raised_json:
                himalaya.search_mailbox(message_ids=["x@example.org"], folders=["INBOX"])
        self.assertEqual("himalaya_json_incompatible", raised_json.exception.reason_code)


class MoveAndPatchInboxFirstTests(unittest.TestCase):
    """``mail_desk_move_and_patch.py`` checks INBOX first under v3 and falls back to all folders."""

    def test_unindexed_inbox_message_missed_by_mid_search_moves_and_updates_index(self) -> None:
        mid = "unindexed-161@example.org"
        transport = V3MailboxTransport(
            folders=("INBOX", "Projekte/EVOLVE", "Archive"),
            envelopes={
                "INBOX": [
                    v3_envelope("10064", message_id=mid, subject="Unindexed INBOX Mail"),
                ]
            },
        )

        def search_responder(cmd):
            if cmd.option("-m", "--mailbox") == "INBOX":
                return json.dumps(v3_schema_payload([]))
            return V3MailboxTransport._h_envelope_search(transport, cmd)

        transport.on("envelope search", search_responder)

        with tempfile.TemporaryDirectory() as tmp:
            index_path = Path(tmp) / "final-location-index.json"
            index_path.write_text(json.dumps({"items": {}}), encoding="utf-8")

            with patched_himalaya(transport):
                code, payload, _stderr = _invoke_main(
                    move_and_patch,
                    [
                        "--message-id",
                        f"<{mid}>",
                        "--target-folder",
                        "Projekte/EVOLVE",
                        "--index",
                        str(index_path),
                    ],
                )

            self.assertEqual(0, code, payload)
            self.assertTrue(payload["success"])
            mailbox_data = payload["data"]["mailbox"]
            self.assertEqual("INBOX", mailbox_data["source_folder"])
            self.assertEqual("Projekte/EVOLVE", mailbox_data["target_folder"])
            self.assertTrue(mailbox_data["move_completed"])
            self.assertTrue(mailbox_data["target_verified"])
            self.assertTrue(payload["data"]["index"]["updated"])

            saved_index = json.loads(index_path.read_text(encoding="utf-8"))
            self.assertEqual("Projekte/EVOLVE", saved_index["items"][normalize_message_id(mid)]["final_folder"])

        cmds = [parse_command(argv) for argv in _mailbox_commands(transport)]
        move_cmds = [cmd for cmd in cmds if cmd.name == "message move"]
        self.assertEqual(1, len(move_cmds))
        self.assertEqual("INBOX", move_cmds[0].option("-f", "--folder"))
        self.assertEqual("Projekte/EVOLVE", move_cmds[0].option("-t", "--target"))
        self.assertEqual(["10064"], move_cmds[0].positionals)

        list_mailboxes = [cmd.option("-m", "--mailbox") for cmd in cmds if cmd.name == "envelope list"]
        self.assertIn("INBOX", list_mailboxes)
        self.assertNotIn("Archive", list_mailboxes)

    def test_message_absent_from_inbox_falls_back_to_all_folders(self) -> None:
        mid = "archived-161@example.org"
        transport = V3MailboxTransport(
            folders=("Archive", "INBOX", "Projekte/EVOLVE"),
            envelopes={
                "Archive": [
                    v3_envelope("10077", message_id=mid, subject="Archived Mail"),
                ]
            },
        )

        with tempfile.TemporaryDirectory() as tmp:
            index_path = Path(tmp) / "final-location-index.json"
            index_path.write_text(json.dumps({"items": {}}), encoding="utf-8")

            with patched_himalaya(transport):
                code, payload, _stderr = _invoke_main(
                    move_and_patch,
                    [
                        "--message-id",
                        mid,
                        "--target-folder",
                        "Projekte/EVOLVE",
                        "--index",
                        str(index_path),
                    ],
                )

            self.assertEqual(0, code, payload)
            self.assertTrue(payload["success"])
            mailbox_data = payload["data"]["mailbox"]
            self.assertEqual("Archive", mailbox_data["source_folder"])
            self.assertEqual("Projekte/EVOLVE", mailbox_data["target_folder"])
            self.assertTrue(mailbox_data["move_completed"])
            self.assertTrue(mailbox_data["target_verified"])

            saved_index = json.loads(index_path.read_text(encoding="utf-8"))
            self.assertEqual("Projekte/EVOLVE", saved_index["items"][mid]["final_folder"])

        cmds = [parse_command(argv) for argv in _mailbox_commands(transport)]
        list_mailboxes = [cmd.option("-m", "--mailbox") for cmd in cmds if cmd.name == "envelope list"]
        self.assertGreaterEqual(len(list_mailboxes), 2)
        self.assertEqual("INBOX", list_mailboxes[0])
        self.assertIn("Archive", list_mailboxes)


class HimalayaClientManifestGuardTests(unittest.TestCase):
    """``mail_desk_himalaya_client.py`` rejects malformed/empty manifests and preserves input files."""

    def test_rejects_singular_operation_key_and_preserves_input_file(self) -> None:
        manifest = {
            "operation": "move",
            "envelope_id": "10064",
            "target_folder": "Projekte/EVOLVE",
            "delete_input_on_success": True,
        }
        with tempfile.TemporaryDirectory() as tmp:
            manifest_path = Path(tmp) / "singular-op.json"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

            code, payload, _stderr = _invoke_main(client, ["--input", str(manifest_path)])

            self.assertEqual(1, code, payload)
            self.assertFalse(payload["success"])
            error_msg = str((payload.get("error") or {}).get("message") or "")
            self.assertIn("operations", error_msg)
            self.assertIn("operation", error_msg)
            self.assertTrue(manifest_path.exists(), "malformed input file must be preserved on disk")

    def test_rejects_empty_and_conflicting_manifests_and_preserves_input_files(self) -> None:
        invalid_manifests = [
            ("empty_dict.json", {}),
            ("empty_operations.json", {"operations": []}),
            ("empty_list.json", []),
            ("none_operations.json", {"operations": None}),
            ("both_operations_and_items.json", {"operations": [{"action": "list_folders"}], "items": []}),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            for filename, data in invalid_manifests:
                with self.subTest(manifest=filename):
                    manifest_path = Path(tmp) / filename
                    manifest_path.write_text(json.dumps(data), encoding="utf-8")

                    code, payload, _stderr = _invoke_main(client, ["--input", str(manifest_path)])

                    self.assertEqual(1, code, f"{filename}: {payload}")
                    self.assertFalse(payload["success"], f"{filename}: {payload}")
                    self.assertTrue(manifest_path.exists(), f"{filename} must remain on disk")

    def test_valid_manifest_succeeds_and_deletes_input_when_requested(self) -> None:
        manifest = {
            "operations": [{"action": "list_folders"}],
            "delete_input_on_success": True,
        }
        transport = V3MailboxTransport()
        with tempfile.TemporaryDirectory() as tmp:
            manifest_path = Path(tmp) / "valid.json"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

            with patched_himalaya(transport):
                code, payload, _stderr = _invoke_main(client, ["--input", str(manifest_path)])

            self.assertEqual(0, code, payload)
            self.assertTrue(payload["success"])
            self.assertEqual(1, payload["data"]["total_operations"])
            self.assertTrue(payload["data"]["input_file_deleted"])
            self.assertFalse(manifest_path.exists(), "valid manifest with delete_input_on_success=true should unlink")


if __name__ == "__main__":
    unittest.main()

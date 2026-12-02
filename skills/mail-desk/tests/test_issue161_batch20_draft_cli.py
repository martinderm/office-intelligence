"""Issue #161 Batch-20 Lane 1a: Draft 4x starts reduction, Message-ID dedupe, preview, batch_cli --order.

TDD Red-phase tests covering:
1. draft.py::run_draft_mode: bound scan_inventory source_context + verified
   attachment_status skips redundant full_inventory export during full_body=True
   escalation while preserving attachments / attachment_status.
2. mail_desk_batch_runner.py::_scan_unprocessed_emails & core/classifier.py::draft_manifest:
   deduplicate by normalized message_id (keeping first; empty message_id uncollapsed).
3. core/himalaya.py::_details_from_v3_view & core/classifier.py::classify_email:
   HTML-only fallback to readable text preview, and bounded item["preview"] (<= 600 chars)
   in manifest items without breaking add_draft_contract.
4. mail_desk_batch_cli.py: --order newest|oldest (default oldest) forwarded to runner.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

MAIL_DESK_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MAIL_DESK_ROOT / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from core import classifier  # noqa: E402
from core import himalaya  # noqa: E402
from core.batch_contract import add_draft_contract  # noqa: E402
from core.modes import draft as draft_mode  # noqa: E402
import mail_desk_batch_cli as batch_cli  # noqa: E402
import mail_desk_batch_runner as runner  # noqa: E402
from transport_hermetic_guard import HermeticProcessTestCase  # noqa: E402


class _FakeProcess:
    def __init__(self, cmd, *, stdout: str = "", stderr: str = "", returncode: int = 0) -> None:
        self.cmd = cmd
        self.stdout = stdout
        self.stderr = stderr
        self.returncode = returncode

    def communicate(self, input=None, timeout=None):  # noqa: A002 - Popen signature
        return self.stdout, self.stderr

    def kill(self) -> None:
        pass


class _NullTracker:
    def __init__(self, *args, **kwargs) -> None:
        pass

    def step(self, *args, **kwargs) -> None:
        pass

    def advance_item(self, *args, **kwargs) -> None:
        pass

    def complete(self, *args, **kwargs) -> None:
        pass


def _attachment_eml(message_id: str = "<att-161@example.test>") -> bytes:
    boundary = "BOUNDARY-161"
    return (
        f"Message-ID: {message_id}\r\n"
        "Subject: Projektunterlagen\r\n"
        "From: Sender <sender@example.test>\r\n"
        "To: desk@example.test\r\n"
        "Date: Thu, 01 Jan 2026 00:00:00 +0000\r\n"
        "MIME-Version: 1.0\r\n"
        f'Content-Type: multipart/mixed; boundary="{boundary}"\r\n'
        "\r\n"
        f"--{boundary}\r\n"
        "Content-Type: text/plain; charset=utf-8\r\n"
        "\r\n"
        "Bitte anbei die Unterlagen.\r\n"
        f"--{boundary}\r\n"
        'Content-Type: application/pdf; name="report.pdf"\r\n'
        'Content-Disposition: attachment; filename="report.pdf"\r\n'
        "Content-Transfer-Encoding: base64\r\n"
        "\r\n"
        "JVBERi0xLjQK\r\n"
        f"--{boundary}--\r\n"
    ).encode("utf-8")


def _plain_eml(message_id: str = "<plain-161@example.test>", body: str = "Kurze Nachricht.") -> bytes:
    return (
        f"Message-ID: {message_id}\r\n"
        "Subject: Kurze Frage\r\n"
        "From: Sender <sender@example.test>\r\n"
        "To: desk@example.test\r\n"
        "Date: Thu, 01 Jan 2026 00:00:00 +0000\r\n"
        "Content-Type: text/plain; charset=utf-8\r\n"
        "\r\n"
        f"{body}\r\n"
    ).encode("utf-8")


def _cli_read_text(eml: bytes) -> str:
    text = eml.decode("utf-8").replace("\r\n", "\n")
    header_block, separator, body = text.partition("\n\n")
    return header_block + (separator + body if separator else "")


class TestDraftRedundantFullInventoryEliminated(HermeticProcessTestCase):
    """Req 1: bound scan_inventory source + verified attachment_status skips full_inventory."""

    def _run_draft_with_escalation(
        self,
        tmp_dir: str,
        *,
        eml_bytes: bytes,
        has_attachment: bool | None,
        envelope_id: str = "101",
    ) -> tuple[dict, list[str], dict]:
        ws = Path(tmp_dir)
        data_dir = ws / "data" / "mail-desk"
        data_dir.mkdir(parents=True, exist_ok=True)
        (ws / "config").mkdir(parents=True, exist_ok=True)
        (ws / "config" / "mail-desk-policy.json").write_text("{}", encoding="utf-8")

        calls: list[str] = []
        envelope = {
            "id": envelope_id,
            "subject": "Projektunterlagen" if has_attachment else "Kurze Frage",
            "from": {"name": "Sender", "addr": "sender@example.test"},
            "date": "2026-01-01",
            "has_attachment": has_attachment,
        }

        def fake_popen(cmd, **_kwargs):
            verb = next((tok for tok in cmd if tok in {"thread", "list", "read", "export"}), "other")
            calls.append(verb)
            if verb == "thread":
                return _FakeProcess(cmd, stdout="[]")
            if verb == "list":
                return _FakeProcess(cmd, stdout=json.dumps([envelope]))
            if verb == "export":
                eml_text = eml_bytes.decode("utf-8")
                dest_flag = "-d" if "-d" in cmd else ("--destination" if "--destination" in cmd else None)
                if dest_flag is not None:
                    out_path = Path(cmd[cmd.index(dest_flag) + 1])
                    out_path.write_bytes(eml_bytes)
                    return _FakeProcess(cmd, stdout="")
                return _FakeProcess(cmd, stdout=eml_text)
            if verb == "read":
                return _FakeProcess(cmd, stdout=_cli_read_text(eml_bytes))
            raise AssertionError(f"unexpected himalaya command: {cmd}")

        def fake_draft(emails, **kwargs):
            full_reader = kwargs["full_reader"]
            items = []
            for email in emails:
                # Simulate classify_email_two_pass escalating to full_body=True
                full_details = full_reader(
                    email["envelope_id"],
                    email.get("folder", "INBOX"),
                    kwargs.get("account"),
                    fallback_envelope=email,
                    full_body=True,
                )
                items.append(
                    {
                        "envelope_id": email["envelope_id"],
                        "source_folder": email.get("folder", "INBOX"),
                        "message_id": full_details.get("message_id", email.get("message_id", "")),
                        "raw_message_id": full_details.get("raw_message_id", ""),
                        "subject": full_details.get("subject", email.get("subject", "")),
                        "from": full_details.get("from", ""),
                        "to": full_details.get("to", ""),
                        "date": full_details.get("date", ""),
                        "action": {"type": "keep_in_folder", "target_folder": "INBOX"},
                        "decision": {"kind": "unknown", "id": "unclassified", "confidence": "low", "needs_reply": False},
                        "notes": "test",
                        "preview": full_details.get("preview", ""),
                        "attachments": full_details.get("attachments", []),
                        "attachment_status": full_details.get("attachment_status", "none"),
                        "attachment_error": full_details.get("attachment_error"),
                    }
                )
            return {"mode": "execute", "delete_input_on_success": True, "items": items}

        with (
            patch.object(himalaya, "build_himalaya_command", side_effect=lambda cmd, account=None: ["himalaya", *cmd]),
            patch.object(himalaya, "_POPEN", side_effect=fake_popen),
            patch.object(himalaya.time, "sleep"),
            patch.object(runner, "build_signature_index", return_value={}),
            patch.object(runner, "load_final_index", return_value={"items": {}}),
            himalaya.transport_stats_session() as stats,
        ):
            result = draft_mode.run_draft_mode(
                {"count": 1, "skip_known": True, "allow_eml_details": False},
                account="primary",
                data_dir=data_dir,
                dependencies={
                    "BatchProgressTracker": _NullTracker,
                    "atomic_write_json": runner.atomic_write_json,
                    "draft_manifest": fake_draft,
                    "get_unprocessed_emails": lambda *a, **kw: runner._scan_unprocessed_emails(*a, **kw)[:2],
                    "load_sent_index": Mock(return_value={}),
                    "decision_triggers_evaluation": lambda *_a, **_k: False,
                },
            )
            snapshot = stats.snapshot()
        return result, calls, snapshot

    def test_bound_scan_source_with_available_attachments_skips_full_inventory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            result, _calls, snapshot = self._run_draft_with_escalation(
                tmp_dir,
                eml_bytes=_attachment_eml(),
                has_attachment=True,
            )
        self.assertEqual(1, snapshot["starts_by_purpose"]["scan_inventory"])
        self.assertEqual(1, snapshot["starts_by_purpose"]["full_read"])
        self.assertEqual(0, snapshot["starts_by_purpose"]["full_inventory"])
        item = result["draft"]["items"][0]
        self.assertEqual("available", item["attachment_status"])
        self.assertEqual(1, len(item["attachments"]))
        self.assertEqual("report.pdf", item["attachments"][0]["filename"])

    def test_bound_scan_source_with_none_attachments_skips_full_inventory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            result, _calls, snapshot = self._run_draft_with_escalation(
                tmp_dir,
                eml_bytes=_plain_eml(),
                has_attachment=None,
            )
        self.assertEqual(1, snapshot["starts_by_purpose"]["full_read"])
        self.assertEqual(0, snapshot["starts_by_purpose"]["full_inventory"])
        item = result["draft"]["items"][0]
        self.assertEqual("none", item["attachment_status"])
        self.assertEqual([], item["attachments"])


class TestMessageIdDeduplication(unittest.TestCase):
    """Req 2: deduplicate by normalized message_id in _scan_unprocessed_emails and draft_manifest."""

    def test_scan_unprocessed_emails_skips_duplicate_normalized_message_id(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            dd = Path(tmp_dir) / "data" / "mail-desk"
            dd.mkdir(parents=True, exist_ok=True)
            envelopes = [
                {"id": "10033", "subject": "Rechnung", "from": "a@example.test", "date": "2026-01-01"},
                {"id": "10032", "subject": "Rechnung", "from": "a@example.test", "date": "2026-01-01"},
                {"id": "10031", "subject": "Andere Mail", "from": "b@example.test", "date": "2026-01-01"},
            ]
            details_by_id = {
                "10033": {
                    "envelope_id": "10033",
                    "folder": "INBOX",
                    "message_id": "dup-161@example.test",
                    "raw_message_id": "<dup-161@example.test>",
                    "subject": "Rechnung",
                    "from": "a@example.test",
                    "to": "desk@example.test",
                    "date": "2026-01-01",
                    "preview": "Erste Kopie",
                    "attachments": [],
                    "attachment_status": "none",
                },
                "10032": {
                    "envelope_id": "10032",
                    "folder": "INBOX",
                    "message_id": "DUP-161@example.test",
                    "raw_message_id": "<DUP-161@example.test>",
                    "subject": "Rechnung",
                    "from": "a@example.test",
                    "to": "desk@example.test",
                    "date": "2026-01-01",
                    "preview": "Zweite Kopie",
                    "attachments": [],
                    "attachment_status": "none",
                },
                "10031": {
                    "envelope_id": "10031",
                    "folder": "INBOX",
                    "message_id": "unique-161@example.test",
                    "raw_message_id": "<unique-161@example.test>",
                    "subject": "Andere Mail",
                    "from": "b@example.test",
                    "to": "desk@example.test",
                    "date": "2026-01-01",
                    "preview": "Einzigartig",
                    "attachments": [],
                    "attachment_status": "none",
                },
            }

            with (
                patch.object(runner, "load_final_index", return_value={"items": {}}),
                patch.object(runner, "build_signature_index", return_value={}),
                patch.object(runner, "load_envelope_thread_map", return_value={}),
                patch.object(runner, "get_oldest_envelopes", return_value=envelopes),
                patch.object(runner, "get_single_email_details", side_effect=lambda eid, *a, **kw: dict(details_by_id[str(eid)])),
                patch.object(runner.time, "sleep"),
            ):
                collected, _known_count, _skipped = runner._scan_unprocessed_emails(
                    "INBOX",
                    target_count=10,
                    order="oldest",
                    account="primary",
                    data_dir=dd,
                    skip_known=True,
                )

        self.assertEqual(["10033", "10031"], [item["envelope_id"] for item in collected])

    def test_draft_manifest_deduplicates_normalized_message_id_and_keeps_empty_ids(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            ws = Path(tmp_dir)
            (ws / "data" / "mail-desk").mkdir(parents=True, exist_ok=True)
            emails = [
                {
                    "envelope_id": "10033",
                    "folder": "INBOX",
                    "message_id": "dup-161@example.test",
                    "raw_message_id": "<dup-161@example.test>",
                    "subject": "Status",
                    "from": "a@example.test",
                    "to": "desk@example.test",
                    "date": "2026-01-01",
                    "preview": "First",
                    "attachments": [],
                    "attachment_status": "none",
                },
                {
                    "envelope_id": "10032",
                    "folder": "INBOX",
                    "message_id": "<DUP-161@example.test>",
                    "raw_message_id": "<DUP-161@example.test>",
                    "subject": "Status",
                    "from": "a@example.test",
                    "to": "desk@example.test",
                    "date": "2026-01-01",
                    "preview": "Second",
                    "attachments": [],
                    "attachment_status": "none",
                },
                {
                    "envelope_id": "20001",
                    "folder": "INBOX",
                    "message_id": "",
                    "raw_message_id": "",
                    "subject": "Ohne ID 1",
                    "from": "c@example.test",
                    "to": "desk@example.test",
                    "date": "2026-01-01",
                    "preview": "No ID 1",
                    "attachments": [],
                    "attachment_status": "none",
                },
                {
                    "envelope_id": "20002",
                    "folder": "INBOX",
                    "message_id": "",
                    "raw_message_id": "",
                    "subject": "Ohne ID 2",
                    "from": "d@example.test",
                    "to": "desk@example.test",
                    "date": "2026-01-01",
                    "preview": "No ID 2",
                    "attachments": [],
                    "attachment_status": "none",
                },
            ]
            manifest = classifier.draft_manifest(
                emails,
                workspace_root=ws,
                sent_lookup={},
                sync_sent=False,
                final_index={"items": {}},
                account="primary",
            )
        self.assertEqual(["10033", "20001", "20002"], [item["envelope_id"] for item in manifest["items"]])


class TestV3HtmlFallbackAndManifestPreview(unittest.TestCase):
    """Req 3: _details_from_v3_view HTML fallback and bounded item['preview'] in manifest."""

    def test_details_from_v3_view_extracts_text_from_html_when_text_empty(self) -> None:
        payload = {
            "id": "55",
            "messageId": "<v3-html-161@example.test>",
            "subject": "HTML Only",
            "from": [{"name": "Sender", "addr": "sender@example.test"}],
            "to": [{"name": "Desk", "addr": "desk@example.test"}],
            "date": "2026-01-01T10:00:00Z",
            "text": "   \n\t  ",
            "html": (
                "<html><head><style>.hidden{display:none}</style>"
                "<script>console.log('x')</script></head>"
                "<body><p>Hallo&nbsp;Welt!</p><p>Zweite Zeile</p></body></html>"
            ),
        }
        details = himalaya._details_from_v3_view(
            "55",
            "INBOX",
            payload,
            preview_lines=30,
            full_body=False,
            fallback_envelope=None,
            attachments_list=[],
            attachment_status="none",
            attachment_error=None,
        )
        preview = details["preview"]
        self.assertIn("Hallo", preview)
        self.assertIn("Welt!", preview)
        self.assertIn("Zweite Zeile", preview)
        self.assertNotIn("<p>", preview)
        self.assertNotIn("display:none", preview)
        self.assertNotIn("console.log", preview)

    def test_classify_email_and_draft_contract_populate_bounded_preview(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            ws = Path(tmp_dir)
            (ws / "data" / "mail-desk").mkdir(parents=True, exist_ok=True)
            long_preview = "A" * 900
            email = {
                "envelope_id": "77",
                "folder": "INBOX",
                "message_id": "prev-161@example.test",
                "raw_message_id": "<prev-161@example.test>",
                "subject": "Langer Text",
                "from": "sender@example.test",
                "to": "desk@example.test",
                "date": "2026-01-01",
                "preview": long_preview,
                "attachments": [],
                "attachment_status": "none",
            }
            item = classifier.classify_email(
                email,
                workspace_root=ws,
                projects=[],
                topics=[],
                sent_lookup={},
                final_index={"items": {}},
                account="primary",
            )
            self.assertIn("preview", item)
            self.assertIsInstance(item["preview"], str)
            self.assertGreater(len(item["preview"]), 0)
            self.assertLessEqual(len(item["preview"]), 600)

            manifest = add_draft_contract(
                {"mode": "execute", "delete_input_on_success": True, "items": [item]},
                expected_count=1,
                allow_fewer=True,
                source_folder="INBOX",
                account="primary",
                skip_known=True,
            )
            self.assertIn("review", manifest)
            self.assertTrue(manifest["review"]["execute_request_sha256"])


class TestBatchCliOrderFlag(unittest.TestCase):
    """Req 4: mail_desk_batch_cli.py --order newest|oldest (default oldest)."""

    def test_build_args_forwards_order_newest_and_defaults_to_oldest(self) -> None:
        ws = Path("D:/tmp/ws")
        args_default = argparse.Namespace(
            mode="draft",
            count=10,
            order="oldest",
            data_dir="data/mail-desk",
            account=None,
            keep=10,
        )
        argv_default = batch_cli._build_args(args_default, ws)
        idx_default = argv_default.index("--order")
        self.assertEqual("oldest", argv_default[idx_default + 1])

        args_newest = argparse.Namespace(
            mode="draft",
            count=20,
            order="newest",
            data_dir="data/mail-desk",
            account=None,
            keep=10,
        )
        argv_newest = batch_cli._build_args(args_newest, ws)
        idx_newest = argv_newest.index("--order")
        self.assertEqual("newest", argv_newest[idx_newest + 1])

    def test_cli_main_parses_order_flag(self) -> None:
        with patch.object(sys, "argv", ["mail_desk_batch_cli.py", "draft", "--order", "newest", "--workspace", "nonexistent-dir-161"]):
            # Fails at workspace check (exit 2), NOT argparse (SystemExit 2 from invalid flag)
            rc = batch_cli.main()
        self.assertEqual(2, rc)

        with patch.object(sys, "argv", ["mail_desk_batch_cli.py", "draft", "--order", "random"]):
            with self.assertRaises(SystemExit) as ctx:
                batch_cli.main()
        self.assertNotEqual(0, ctx.exception.code)


if __name__ == "__main__":
    unittest.main()

"""Contract tests for the OI-11b mail-desk command-line tools."""

from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


MAIL_DESK_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = MAIL_DESK_ROOT / "scripts"
CANONICAL_KEYS = ("action", "success", "state", "message", "data", "error")

if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
if str(MAIL_DESK_ROOT / "tests") not in sys.path:
    sys.path.insert(0, str(MAIL_DESK_ROOT / "tests"))

from himalaya_v3_fixtures import (  # noqa: E402
    V1MailboxTransport,
    V3MailboxTransport,
    minimal_eml,
    parse_command,
    patched_himalaya,
    v3_envelope,
)


def load_module(filename: str, name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / filename)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


MOVE_AND_PATCH = load_module("mail_desk_move_and_patch.py", "move_and_patch_contract")
HIMALAYA_CLIENT = load_module("mail_desk_himalaya_client.py", "himalaya_client_contract")


class MailDeskCliGroupBEnvelopeTests(unittest.TestCase):
    def assert_envelope(self, stdout: str, action: str):
        self.assertEqual(1, len(stdout.splitlines()), stdout)
        envelope = json.loads(stdout)
        self.assertEqual(CANONICAL_KEYS, tuple(envelope))
        self.assertEqual(action, envelope["action"])
        self.assertNotIn("ok", envelope)
        self.assertNotIn("status", envelope)
        self.assertNotIn("resolved", envelope)
        return envelope

    def run_script(self, filename: str, arguments: list[str], cwd: Path):
        return subprocess.run(
            [sys.executable, str(SCRIPTS / filename), *arguments],
            cwd=cwd,
            text=True,
            capture_output=True,
            check=False,
        )

    def invoke_module(self, module, filename: str, arguments: list[str]):
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", [filename, *arguments]), redirect_stdout(stdout), redirect_stderr(stderr):
            code = module.main()
        return code, stdout.getvalue(), stderr.getvalue()

    def test_resolve_case_success_not_found_and_argument_error_preserve_archiving(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            data_dir = root / "data" / "mail-desk"
            data_dir.mkdir(parents=True)
            (data_dir / "replies-needed.jsonl").write_text(
                json.dumps({"message_id": "<case@example.test>", "needs_reply": True}) + "\n",
                encoding="utf-8",
            )

            success = self.run_script(
                "mail_desk_resolve_case.py",
                [
                    "--message-id", "<case@example.test>",
                    "--resolution", "Reply received.",
                    "--data-dir", str(data_dir),
                ],
                root,
            )
            self.assertEqual(0, success.returncode, success.stderr)
            envelope = self.assert_envelope(success.stdout, "resolve_case")
            self.assertTrue(envelope["success"])
            self.assertEqual("resolve", envelope["data"]["operation"])
            self.assertEqual("case@example.test", envelope["data"]["message_id"])
            self.assertEqual("replies-needed.jsonl", envelope["data"]["source_file"])
            self.assertEqual("resolved", envelope["data"]["archived_item"]["status"])
            self.assertEqual("", (data_dir / "replies-needed.jsonl").read_text(encoding="utf-8"))
            self.assertTrue(Path(envelope["data"]["archived_to"]).exists())

            missing = self.run_script(
                "mail_desk_resolve_case.py",
                ["--message-id", "missing@example.test", "--resolution", "No case.", "--data-dir", str(data_dir)],
                root,
            )
            self.assertEqual(2, missing.returncode)
            envelope = self.assert_envelope(missing.stdout, "resolve_case")
            self.assertFalse(envelope["success"])
            self.assertEqual("NotFound", envelope["state"])
            self.assertEqual("resolve", envelope["data"]["operation"])

            invalid = self.run_script("mail_desk_resolve_case.py", ["--message-id", "case@example.test"], root)
            self.assertEqual(2, invalid.returncode)
            envelope = self.assert_envelope(invalid.stdout, "resolve_case")
            self.assertEqual("ArgumentError", envelope["error"]["type"])
            self.assertEqual("argument_parse", envelope["data"]["operation"])
            self.assertIn("usage:", invalid.stderr)

    def test_move_and_patch_success_not_found_and_late_index_failure_expose_partial_mutation(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            index_path = root / "final-location-index.json"
            arguments = ["--message-id", "<move@example.test>", "--target-folder", "Projects/Test", "--index", str(index_path)]
            index_item = {"items": {"move@example.test": {"final_folder": "INBOX", "envelope_id": "11"}}}

            with patched_himalaya(V1MailboxTransport()), patch.object(MOVE_AND_PATCH, "load_final_index", return_value=index_item), patch.object(MOVE_AND_PATCH, "run_himalaya") as run_himalaya, patch.object(MOVE_AND_PATCH, "verify_in_target_folder", return_value="22"), patch.object(MOVE_AND_PATCH, "upsert_final_index_entry") as upsert:
                code, stdout, stderr = self.invoke_module(MOVE_AND_PATCH, "mail_desk_move_and_patch.py", arguments)
            self.assertEqual(0, code, stderr)
            envelope = self.assert_envelope(stdout, "move_and_patch")
            self.assertTrue(envelope["success"])
            self.assertTrue(envelope["data"]["mailbox"]["copy_completed"])
            self.assertFalse(envelope["data"]["mailbox"]["move_completed"])
            self.assertTrue(envelope["data"]["mailbox"]["target_verified"])
            self.assertTrue(envelope["data"]["index"]["updated"])
            self.assertEqual(2, run_himalaya.call_count)
            upsert.assert_called_once()

            with patched_himalaya(V1MailboxTransport()), patch.object(MOVE_AND_PATCH, "load_final_index", return_value={"items": {}}), patch.object(MOVE_AND_PATCH, "search_mailbox", return_value=[]):
                code, stdout, _ = self.invoke_module(MOVE_AND_PATCH, "mail_desk_move_and_patch.py", arguments)
            self.assertEqual(2, code)
            envelope = self.assert_envelope(stdout, "move_and_patch")
            self.assertEqual("NotFound", envelope["state"])

            with patched_himalaya(V1MailboxTransport()), patch.object(MOVE_AND_PATCH, "load_final_index", return_value=index_item), patch.object(MOVE_AND_PATCH, "run_himalaya"), patch.object(MOVE_AND_PATCH, "verify_in_target_folder", return_value="22"), patch.object(MOVE_AND_PATCH, "upsert_final_index_entry", side_effect=OSError("index unavailable")):
                code, stdout, _ = self.invoke_module(MOVE_AND_PATCH, "mail_desk_move_and_patch.py", arguments)
            self.assertEqual(1, code)
            envelope = self.assert_envelope(stdout, "move_and_patch")
            self.assertFalse(envelope["success"])
            self.assertEqual("PartialFailure", envelope["state"])
            self.assertTrue(envelope["data"]["mailbox"]["copy_completed"])
            self.assertFalse(envelope["data"]["mailbox"]["move_completed"])
            self.assertTrue(envelope["data"]["mailbox"]["target_verified"])
            self.assertFalse(envelope["data"]["index"]["updated"])
            self.assertEqual("index", envelope["data"]["failure_phase"])
            with patched_himalaya(V1MailboxTransport()), patch.object(MOVE_AND_PATCH, "load_final_index", return_value=index_item), patch.object(MOVE_AND_PATCH, "run_himalaya"), patch.object(MOVE_AND_PATCH, "verify_in_target_folder", side_effect=RuntimeError("verification unavailable")), patch.object(MOVE_AND_PATCH, "upsert_final_index_entry") as upsert:
                code, stdout, _ = self.invoke_module(MOVE_AND_PATCH, "mail_desk_move_and_patch.py", arguments)
            self.assertEqual(1, code)
            envelope = self.assert_envelope(stdout, "move_and_patch")
            self.assertEqual("PartialFailure", envelope["state"])
            self.assertEqual("Target verification failed after mailbox copy.", envelope["message"])
            self.assertEqual("verify", envelope["data"]["failure_phase"])
            self.assertEqual("verify", envelope["error"]["details"]["phase"])
            self.assertTrue(envelope["data"]["mailbox"]["copy_completed"])
            self.assertFalse(envelope["data"]["mailbox"]["move_completed"])
            self.assertFalse(envelope["data"]["mailbox"]["target_verified"])
            upsert.assert_not_called()

            code, stdout, stderr = self.invoke_module(MOVE_AND_PATCH, "mail_desk_move_and_patch.py", ["--message-id", "missing@example.test"])
            self.assertEqual(2, code)
            envelope = self.assert_envelope(stdout, "move_and_patch")
            self.assertEqual("ArgumentError", envelope["error"]["type"])
            self.assertIn("usage:", stderr)

    def test_move_and_patch_uses_native_v3_move_and_updates_the_index(self):
        transport = V3MailboxTransport(folders=("INBOX", "Projects/Test"))
        transport.add_envelope(
            "INBOX", v3_envelope("11", message_id="move@example.test", subject="Move")
        )
        transport.register_eml("11", minimal_eml("move@example.test"))
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            index_path = root / "final-location-index.json"
            arguments = ["--message-id", "<move@example.test>", "--target-folder", "Projects/Test", "--index", str(index_path)]
            index_item = {"items": {"move@example.test": {"final_folder": "INBOX", "envelope_id": "11"}}}
            with patched_himalaya(transport), patch.object(
                MOVE_AND_PATCH, "load_final_index", return_value=index_item
            ), patch.object(MOVE_AND_PATCH, "upsert_final_index_entry") as upsert:
                code, stdout, stderr = self.invoke_module(
                    MOVE_AND_PATCH, "mail_desk_move_and_patch.py", arguments
                )
            envelope = self.assert_envelope(stdout, "move_and_patch")
            names = [parse_command(argv).name for argv in transport.mailbox_calls]
            self.assertIn("message move", names, f"v3 move-and-patch must move natively: {names!r}")
            self.assertNotIn("message copy", names, "no copy+delete emulation under v3")
            self.assertNotIn("message delete", names, "no copy+delete emulation under v3")
            self.assertEqual(1, len(transport.state["Projects/Test"]))
            new_envelope_id = transport.state["Projects/Test"][0]["id"]

        self.assertEqual(0, code, stderr)
        self.assertTrue(envelope["success"])
        self.assertTrue(envelope["data"]["mailbox"]["move_completed"])
        self.assertFalse(envelope["data"]["mailbox"]["copy_completed"])
        self.assertTrue(envelope["data"]["mailbox"]["target_verified"])
        self.assertTrue(envelope["data"]["index"]["updated"])
        upsert.assert_called_once()
        payload = upsert.call_args[0][1]
        self.assertEqual("Projects/Test", payload["final_folder"])
        self.assertEqual(new_envelope_id, payload["envelope_id"])

    def test_move_and_patch_refuses_the_v1_emulation_on_gmail(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            index_path = root / "final-location-index.json"
            arguments = ["--message-id", "<move@example.test>", "--target-folder", "Projects/Test", "--index", str(index_path)]
            index_item = {"items": {"move@example.test": {"final_folder": "INBOX", "envelope_id": "11"}}}
            transport = V1MailboxTransport()
            with patched_himalaya(transport) as (_module, config, _executable):
                config.write_text(
                    "[accounts.demo]\ndefault = true\n"
                    '[accounts.demo.gmail]\nuser-id = "demo@example.org"\n',
                    encoding="utf-8",
                )
                with patch.object(
                    MOVE_AND_PATCH, "load_final_index", return_value=index_item
                ), patch.object(MOVE_AND_PATCH, "run_himalaya") as run_himalaya, patch.object(
                    MOVE_AND_PATCH, "upsert_final_index_entry"
                ) as upsert:
                    code, stdout, stderr = self.invoke_module(
                        MOVE_AND_PATCH, "mail_desk_move_and_patch.py", arguments
                    )
            self.assertEqual(1, code, stderr)
            envelope = self.assert_envelope(stdout, "move_and_patch")
            self.assertFalse(envelope["success"])
            self.assertEqual("move", envelope["data"]["failure_phase"])
            self.assertEqual("move", envelope["error"]["details"]["phase"])
            self.assertEqual(
                "himalaya_move_unsupported",
                envelope["error"]["details"]["reason_code"],
            )
            self.assertFalse(envelope["data"]["mailbox"]["copy_completed"])
            self.assertFalse(envelope["data"]["mailbox"]["move_completed"])
            run_himalaya.assert_not_called()
            upsert.assert_not_called()

    def test_himalaya_human_json_argument_and_manifest_contracts(self):
        with patch.object(HIMALAYA_CLIENT, "op_list_folders", return_value=[{"name": "INBOX"}]):
            code, human, stderr = self.invoke_module(HIMALAYA_CLIENT, "mail_desk_himalaya_client.py", ["list-folders"])
        self.assertEqual(0, code, stderr)
        self.assertIn("Total results: 1", human)
        self.assertNotIn('"action"', human)

        with patch.object(HIMALAYA_CLIENT, "op_list_folders", return_value=[{"name": "INBOX"}]):
            code, stdout, stderr = self.invoke_module(HIMALAYA_CLIENT, "mail_desk_himalaya_client.py", ["list-folders", "--json"])
        self.assertEqual(0, code, stderr)
        envelope = self.assert_envelope(stdout, "himalaya_client")
        self.assertTrue(envelope["success"])
        self.assertEqual("list_folders", envelope["data"]["operation"])

        code, stdout, stderr = self.invoke_module(HIMALAYA_CLIENT, "mail_desk_himalaya_client.py", ["--input=missing.json", "--unknown"])
        self.assertEqual(2, code)
        envelope = self.assert_envelope(stdout, "himalaya_client")
        self.assertEqual("ArgumentError", envelope["error"]["type"])
        self.assertIn("usage:", stderr)

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            partial = root / "partial.json"
            partial.write_text(
                json.dumps({"operations": [{"action": "list_folders"}, {"action": "delete", "folder": "INBOX", "envelope_id": "7"}], "delete_input_on_success": True}),
                encoding="utf-8",
            )
            with patch.object(HIMALAYA_CLIENT, "op_list_folders", return_value=[{"name": "INBOX"}]), patch.object(HIMALAYA_CLIENT, "op_delete_message", side_effect=RuntimeError("delete failed")):
                code, stdout, _ = self.invoke_module(HIMALAYA_CLIENT, "mail_desk_himalaya_client.py", ["--input", str(partial)])
            self.assertEqual(1, code)
            envelope = self.assert_envelope(stdout, "himalaya_client")
            self.assertEqual("PartialFailure", envelope["state"])
            results = envelope["data"]["results"]
            self.assertEqual([True, False], [result["success"] for result in results])
            self.assertIsNone(results[0]["error"])
            self.assertIsNotNone(results[1]["error"])
            self.assertFalse(envelope["data"]["input_file_deleted"])
            self.assertTrue(partial.exists())

            completed = root / "completed.json"
            completed.write_text(json.dumps({"operations": [{"action": "list_folders"}], "delete_input_on_success": True}), encoding="utf-8")
            with patch.object(HIMALAYA_CLIENT, "op_list_folders", return_value=[{"name": "INBOX"}]):
                code, stdout, _ = self.invoke_module(HIMALAYA_CLIENT, "mail_desk_himalaya_client.py", ["--input", str(completed)])
            self.assertEqual(0, code)
            envelope = self.assert_envelope(stdout, "himalaya_client")
            self.assertTrue(envelope["success"])
            self.assertTrue(envelope["data"]["input_file_deleted"])
            self.assertFalse(completed.exists())


if __name__ == "__main__":
    unittest.main()

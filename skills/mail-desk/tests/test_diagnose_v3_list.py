"""Offline tests for the one-attempt v3 list diagnostic."""

import contextlib
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import diagnose_v3_list as diagnostic
from himalaya_v3_fixtures import patched_himalaya
from test_himalaya_v3_live_fix import _ScriptedFailureTransport


class DiagnosticTests(unittest.TestCase):
    def test_scripted_stdout_failure_is_single_attempt_and_redacted(self):
        private = r"C:\Users\alice\secret user@example.org mail.example.org"
        transport = _ScriptedFailureTransport(
            stdout=json.dumps({"code": "account-missing", "error": private}), stderr=""
        )
        out = io.StringIO()
        with patched_himalaya(transport), contextlib.redirect_stdout(out), patch.object(
            diagnostic, "run_himalaya", wraps=diagnostic.run_himalaya
        ) as run:
            code = diagnostic.main(["--live"])
        run.assert_called_once_with(
            ["-o", "json", "envelope", "list", "-f", "INBOX", "-s", "5"],
            account="BOKU-MARTIN", max_retries=1, purpose="list",
        )
        result = json.loads(out.getvalue())
        self.assertEqual(1, code)
        self.assertFalse(result["success"])
        self.assertEqual("HimalayaInvocationError", result["error_type"])
        expected = "Himalaya failed: account-missing: " + private
        self.assertEqual(len(expected), result["error_message_length"])
        self.assertNotIn(private, out.getvalue())
        self.assertNotIn("alice", out.getvalue())
        self.assertEqual(1, len(transport.mailbox_calls))
        self.assertIsNone(result["stdout_length"])
        self.assertIsNone(result["stderr_length"])

    def test_timeout_preserves_lengths_but_not_partial_text(self):
        from core.himalaya import HimalayaInvocationError

        failure = HimalayaInvocationError(
            "himalaya_timeout", "private content", {"stdout_chars": 12, "stderr_chars": 3}
        )
        out = io.StringIO()
        with patch.object(diagnostic, "run_himalaya", side_effect=failure) as run:
            with contextlib.redirect_stdout(out):
                self.assertEqual(1, diagnostic.main(["--live"]))
        run.assert_called_once()
        result = json.loads(out.getvalue())
        self.assertEqual(12, result["stdout_length"])
        self.assertEqual(3, result["stderr_length"])
        self.assertNotIn("private content", out.getvalue())

    def test_non_live_arguments_do_not_start_a_mailbox_process(self):
        with patch.object(diagnostic, "run_himalaya") as run:
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(2, diagnostic.main([]))
                with self.assertRaises(SystemExit) as unknown:
                    diagnostic.main(["--liv"])
            self.assertEqual(2, unknown.exception.code)
            with contextlib.redirect_stdout(io.StringIO()):
                with self.assertRaises(SystemExit) as help_exit:
                    diagnostic.main(["--help"])
            self.assertEqual(0, help_exit.exception.code)
            run.assert_not_called()


if __name__ == "__main__":
    unittest.main()

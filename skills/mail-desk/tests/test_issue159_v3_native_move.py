"""Regression tests for Issue #159: Himalaya v3 native move and v3 stdout error propagation."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
from typing import Any, Sequence
import unittest
from unittest.mock import Mock

MAIL_DESK_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MAIL_DESK_ROOT / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from core import himalaya  # noqa: E402
from core.modes import execute as execute_mode  # noqa: E402
from himalaya_v3_fixtures import (  # noqa: E402
    HimalayaTransport,
    V3MailboxTransport,
    V3_VERSION_OUTPUT,
    is_version_command,
    patched_himalaya,
    strip_global_prefix,
    v3_envelope,
)
from review_fixtures import approved_execute  # noqa: E402


class _ScriptedFailureTransport(HimalayaTransport):
    """Answer the version probe normally and fail one mailbox command verbatim."""

    def __init__(
        self,
        *,
        stdout: str,
        stderr: str,
        exit_code: int = 1,
        version_output: str = V3_VERSION_OUTPUT,
    ) -> None:
        super().__init__(version_output)
        self.failure_stdout = stdout
        self.failure_stderr = stderr
        self.exit_code = exit_code

    def execute(self, argv: Sequence[str], kwargs: dict[str, Any]) -> tuple[int, Any, Any]:
        if is_version_command(argv):
            return super().execute(argv, kwargs)
        tokens = [str(token) for token in argv]
        self.calls.append((tokens, dict(kwargs)))
        if bool(kwargs.get("text")):
            return self.exit_code, self.failure_stdout, self.failure_stderr
        return (
            self.exit_code,
            self.failure_stdout.encode("utf-8"),
            self.failure_stderr.encode("utf-8"),
        )


def _sample_execute_config() -> dict[str, Any]:
    return approved_execute(
        {
            "items": [
                {
                    "envelope_id": "7",
                    "message_id": "<Case@Example.test>",
                    "subject": "Pilot",
                    "from": "Pilot <pilot@example.test>",
                    "date": "2026-09-07",
                    "action": {"type": "copy_as_move", "target_folder": "Projects/Pilot"},
                    "decision": {},
                }
            ]
        },
        account="primary",
    )


def _base_dependencies(
    *,
    run_mail: Any = None,
    verify: Any = None,
    use_v3_native_move: bool | None = None,
) -> dict[str, Any]:
    deps: dict[str, Any] = {
        "BatchProgressTracker": Mock(),
        "append_action_log_entry": Mock(),
        "auto_resolve_replies_from_sent": Mock(),
        "load_final_index": Mock(return_value={"items": {}}),
        "save_final_index_atomic": Mock(),
        "sleep": Mock(),
        "utc_now_iso": Mock(return_value="now"),
        "verify_in_target_folder": verify if verify is not None else Mock(return_value="moved-99"),
    }
    if run_mail is not None:
        deps["run_himalaya"] = run_mail
    if use_v3_native_move is not None:
        deps["use_v3_native_move"] = use_v3_native_move
    return deps


class ExecuteV3NativeMoveTests(unittest.TestCase):
    """``execute.py`` uses native ``message move`` under v3 and keeps v1 ``copy``+``delete``."""

    def test_v3_native_move_via_dependency_flag_sends_move_and_skips_copy_delete(self) -> None:
        commands: list[list[str]] = []

        def run_mail(command: list[str], **_kwargs: Any) -> str:
            commands.append(list(command))
            return "ok"

        verify = Mock(return_value="moved-99")
        with tempfile.TemporaryDirectory() as temporary:
            data_dir = Path(temporary) / "data" / "mail-desk"
            data_dir.mkdir(parents=True)
            result = execute_mode.run_execute_mode(
                _sample_execute_config(),
                account="primary",
                data_dir=data_dir,
                index_path=data_dir / "index.json",
                dependencies=_base_dependencies(
                    run_mail=Mock(side_effect=run_mail),
                    verify=verify,
                    use_v3_native_move=True,
                ),
            )
            journal = json.loads(
                (data_dir / "batch-recovery-journal.json").read_text(encoding="utf-8")
            )

        self.assertTrue(result["ok"])
        self.assertEqual("moved-99", result["results"][0]["new_envelope_id"])
        self.assertEqual(
            [
                ["message", "read", "--preview", "-H", "Message-Id", "-f", "INBOX", "7"],
                ["message", "move", "Projects/Pilot", "7", "-f", "INBOX"],
            ],
            commands,
        )
        verify.assert_called_once()
        record = next(iter(next(iter(journal["runs"].values()))["items"].values()))
        phases = [event["phase"] for event in record["phases"]]
        self.assertIn("verified", phases)
        self.assertIn("source_deleted", phases)
        self.assertIs(True, record.get("deleted_from_source"))
        self.assertEqual("", record.get("delete_error"))

    def test_v3_native_move_via_default_run_himalaya_uses_resolved_v3_profile(self) -> None:
        transport = V3MailboxTransport(
            folders=("INBOX", "Projects/Pilot"),
            envelopes={
                "INBOX": [
                    v3_envelope(
                        envelope_id="7",
                        message_id="Case@Example.test",
                        subject="Pilot",
                        from_name="Pilot",
                        from_email="pilot@example.test",
                        date="2026-09-07T00:00:00Z",
                    )
                ]
            },
        )
        verify = Mock(return_value="900")
        with tempfile.TemporaryDirectory() as temporary:
            data_dir = Path(temporary) / "data" / "mail-desk"
            data_dir.mkdir(parents=True)
            with patched_himalaya(transport):
                result = execute_mode.run_execute_mode(
                    _sample_execute_config(),
                    account="primary",
                    data_dir=data_dir,
                    index_path=data_dir / "index.json",
                    dependencies=_base_dependencies(verify=verify),
                )
            journal = json.loads(
                (data_dir / "batch-recovery-journal.json").read_text(encoding="utf-8")
            )

        self.assertTrue(result["ok"])
        mailbox_tails = [
            strip_global_prefix(argv, with_json=True) for argv in transport.mailbox_calls
        ]
        self.assertTrue(
            any(tail[:2] == ["message", "move"] for tail in mailbox_tails),
            f"expected native message move, got {mailbox_tails!r}",
        )
        self.assertFalse(
            any(tail[:2] in (["message", "copy"], ["message", "delete"]) for tail in mailbox_tails),
            f"v3 must not send message copy or message delete, got {mailbox_tails!r}",
        )
        verify.assert_called_once()
        record = next(iter(next(iter(journal["runs"].values()))["items"].values()))
        phases = [event["phase"] for event in record["phases"]]
        self.assertIn("verified", phases)
        self.assertIn("source_deleted", phases)
        self.assertIs(True, record.get("deleted_from_source"))
        self.assertEqual("", record.get("delete_error"))

    def test_v3_native_move_verification_failure_raises_move_error_without_source_deleted(self) -> None:
        commands: list[list[str]] = []

        def run_mail(command: list[str], **_kwargs: Any) -> str:
            commands.append(list(command))
            return "ok"

        with tempfile.TemporaryDirectory() as temporary:
            data_dir = Path(temporary) / "data" / "mail-desk"
            data_dir.mkdir(parents=True)
            result = execute_mode.run_execute_mode(
                _sample_execute_config(),
                account="primary",
                data_dir=data_dir,
                index_path=data_dir / "index.json",
                dependencies=_base_dependencies(
                    run_mail=Mock(side_effect=run_mail),
                    verify=Mock(return_value=None),
                    use_v3_native_move=True,
                ),
            )
            journal = json.loads(
                (data_dir / "batch-recovery-journal.json").read_text(encoding="utf-8")
            )

        self.assertFalse(result["ok"])
        row = result["results"][0]
        self.assertFalse(row["success"])
        self.assertIn("Target verification failed after move.", row["error"])
        self.assertIn("[verify attempts=", row["error"])
        self.assertEqual(
            [
                ["message", "read", "--preview", "-H", "Message-Id", "-f", "INBOX", "7"],
                ["message", "move", "Projects/Pilot", "7", "-f", "INBOX"],
            ],
            commands,
        )
        record = next(iter(next(iter(journal["runs"].values()))["items"].values()))
        phases = [event["phase"] for event in record["phases"]]
        self.assertNotIn("verified", phases)
        self.assertNotIn("source_deleted", phases)

    def test_v1_use_v3_native_move_false_preserves_copy_verify_delete(self) -> None:
        events: list[str] = []

        def run_mail(command: list[str], **_kwargs: Any) -> str:
            events.append(f"mail:{command[1]}")
            return "ok"

        def verify(*_args: Any, **_kwargs: Any) -> str:
            events.append("verify")
            return "copied-42"

        with tempfile.TemporaryDirectory() as temporary:
            data_dir = Path(temporary) / "data" / "mail-desk"
            data_dir.mkdir(parents=True)
            result = execute_mode.run_execute_mode(
                _sample_execute_config(),
                account="primary",
                data_dir=data_dir,
                index_path=data_dir / "index.json",
                dependencies=_base_dependencies(
                    run_mail=Mock(side_effect=run_mail),
                    verify=Mock(side_effect=verify),
                    use_v3_native_move=False,
                ),
            )

        self.assertTrue(result["ok"])
        self.assertEqual(["mail:read", "mail:copy", "verify", "mail:delete"], events)


class V3StdoutErrorPropagationTests(unittest.TestCase):
    """``_parse_v3_stdout_error`` and ``run_himalaya`` propagate v3 stdout errors."""

    def test_code_and_error_object_propagates_code_and_message(self) -> None:
        payload = json.dumps({"code": "imap::delete", "error": "msg not found"})
        self.assertEqual(("imap::delete", "msg not found"), himalaya._parse_v3_stdout_error(payload))

        transport = _ScriptedFailureTransport(stdout=payload, stderr="")
        with patched_himalaya(transport):
            with self.assertRaises(himalaya.HimalayaInvocationError) as raised:
                himalaya.run_himalaya(["folder", "list"])
        error = raised.exception
        self.assertEqual("himalaya_command_failed", error.reason_code)
        self.assertIn("imap::delete", str(error))
        self.assertIn("msg not found", str(error))

    def test_errors_list_of_dicts_propagates_code_and_message(self) -> None:
        payload = json.dumps({"errors": [{"code": "E_MOVE", "message": "failed"}]})
        parsed = himalaya._parse_v3_stdout_error(payload)
        self.assertIsNotNone(parsed)
        self.assertEqual(("E_MOVE", "failed"), parsed)

        transport = _ScriptedFailureTransport(stdout=payload, stderr="")
        with patched_himalaya(transport):
            with self.assertRaises(himalaya.HimalayaInvocationError) as raised:
                himalaya.run_himalaya(["folder", "list"])
        self.assertIn("E_MOVE: failed", str(raised.exception))

    def test_errors_list_of_strings_propagates_message(self) -> None:
        payload = json.dumps({"errors": ["plain error from v3"]})
        parsed = himalaya._parse_v3_stdout_error(payload)
        self.assertIsNotNone(parsed)
        self.assertIn("plain error from v3", parsed[1])

        transport = _ScriptedFailureTransport(stdout=payload, stderr="")
        with patched_himalaya(transport):
            with self.assertRaises(himalaya.HimalayaInvocationError) as raised:
                himalaya.run_himalaya(["folder", "list"])
        self.assertIn("plain error from v3", str(raised.exception))

    def test_plain_non_json_stdout_with_empty_stderr_propagates_collapsed_stdout(self) -> None:
        transport = _ScriptedFailureTransport(
            stdout="  plain   error\n  from   stdout  ",
            stderr="",
        )
        with patched_himalaya(transport):
            with self.assertRaises(himalaya.HimalayaInvocationError) as raised:
                himalaya.run_himalaya(["folder", "list"])
        self.assertEqual("Himalaya failed: plain error from stdout", str(raised.exception))

    def test_completely_empty_stdout_and_stderr_falls_back_to_exit_code(self) -> None:
        transport = _ScriptedFailureTransport(stdout="", stderr="", exit_code=42)
        with patched_himalaya(transport):
            with self.assertRaises(himalaya.HimalayaInvocationError) as raised:
                himalaya.run_himalaya(["folder", "list"])
        self.assertEqual("Himalaya failed: exit code 42", str(raised.exception))

    def test_unmatched_json_with_backtrace_and_body_does_not_leak_raw_stdout(self) -> None:
        payload = json.dumps({"backtrace": "secret", "body": "mail"})
        transport = _ScriptedFailureTransport(stdout=payload, stderr="", exit_code=7)
        with patched_himalaya(transport):
            with self.assertRaises(himalaya.HimalayaInvocationError) as raised:
                himalaya.run_himalaya(["folder", "list"])
        msg = str(raised.exception)
        self.assertEqual("Himalaya failed: exit code 7", msg)
        self.assertNotIn("secret", msg)
        self.assertNotIn("mail", msg)

    def test_oversized_json_stdout_does_not_leak_raw_stdout(self) -> None:
        oversized = json.dumps({"code": "E_BIG", "padding": "x" * 70_000})
        transport = _ScriptedFailureTransport(stdout=oversized, stderr="", exit_code=9)
        with patched_himalaya(transport):
            with self.assertRaises(himalaya.HimalayaInvocationError) as raised:
                himalaya.run_himalaya(["folder", "list"])
        msg = str(raised.exception)
        self.assertEqual("Himalaya failed: exit code 9", msg)
        self.assertNotIn("E_BIG", msg)
        self.assertNotIn("xxxxxxxxxx", msg)


if __name__ == "__main__":  # pragma: no cover - manual invocation only
    unittest.main()

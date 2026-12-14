"""TDD RED regression tests for OI #189 Items 1, 3, and 4.

Covers:
- Item 1: mail_desk_batch_cli.py forwarding --allow-fewer,
  --transport-pacing-ms, --transport-transient-backoff-s, and
  --transport-start-budget on draft and execute, plus reading optional
  transport defaults from .agents/mail-desk-backend.json when omitted.
- Item 3: draft.py not leaving an empty batch-manifest.json on zero-draft,
  execute.py syncing pending-review.jsonl for keep_in_folder / review_required
  items, mail_desk_batch_cli.py verify mode, and deterministic manifest
  archiving after clean execute.
- Item 4: evidence auto-stubs deriving Kontext: [...] from the final signed
  manifest decision (subtopic/project) rather than stale cached first-draft
  classifications.
"""

from __future__ import annotations

import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

MAIL_DESK_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MAIL_DESK_ROOT / "scripts"))
sys.path.insert(0, str(MAIL_DESK_ROOT / "tests"))

import mail_desk_batch_cli as batch_cli  # noqa: E402
import mail_desk_batch_runner as batch_runner  # noqa: E402
from core.modes.draft import run_draft_mode  # noqa: E402
from core.modes.execute import run_execute_mode  # noqa: E402
from core.modes.verify import run_verify_mode  # noqa: E402
from review_fixtures import approved_execute  # noqa: E402


class _FakeTracker:
    def __init__(self, *args, **kwargs):
        pass

    def step(self, *args, **kwargs):
        pass

    def advance_item(self, *args, **kwargs):
        pass

    def complete(self, *args, **kwargs):
        pass

    def fail(self, *args, **kwargs):
        pass

    def abort(self, *args, **kwargs):
        pass


class Item1WrapperPacingAndDefaultsTests(unittest.TestCase):
    """Item 1: wrapper pacing flags on draft/execute + backend JSON defaults."""

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.workspace = Path(self.temp.name).resolve()
        (self.workspace / ".agents").mkdir(parents=True, exist_ok=True)
        (self.workspace / "data" / "mail-desk").mkdir(parents=True, exist_ok=True)
        self.command: list[str] = []

    def _write_backend_config(self, payload: dict[str, object]) -> None:
        (self.workspace / ".agents" / "mail-desk-backend.json").write_text(
            json.dumps(payload),
            encoding="utf-8",
        )

    def _fake_runner(self):
        def run(command, **kwargs):
            self.command = list(command)
            kwargs["stdout"].write(
                json.dumps(
                    {
                        "success": True,
                        "state": "Completed",
                        "message": "synthetic",
                        "data": {"total_drafted": 0},
                    }
                ).encode("utf-8")
            )
            kwargs["stderr"].write(b"")
            return subprocess.CompletedProcess(command, 0)

        return run

    def _call_cli(self, mode: str, extra: tuple[str, ...] = ()) -> tuple[int, dict]:
        stream = io.StringIO()
        argv = ["batch-cli", mode, "--workspace", str(self.workspace), *extra]
        with patch.object(sys, "argv", argv), contextlib.redirect_stdout(stream):
            code = batch_cli.main()
        return code, json.loads(stream.getvalue())

    def test_draft_forwards_allow_fewer_and_transport_pacing_flags(self) -> None:
        self._write_backend_config(
            {"schema_version": 1, "backend": "himalaya", "account": None}
        )
        with patch.object(batch_cli, "verify_workspace_lock"), patch.object(
            batch_cli.subprocess, "run", side_effect=self._fake_runner()
        ):
            code, result = self._call_cli(
                "draft",
                (
                    "--allow-fewer",
                    "--transport-pacing-ms",
                    "250",
                    "--transport-transient-backoff-s",
                    "3.5",
                    "--transport-start-budget",
                    "120",
                ),
            )
        self.assertEqual(0, code, result)
        self.assertIn("--allow-fewer", self.command)
        self.assertEqual(
            "250",
            self.command[self.command.index("--transport-pacing-ms") + 1],
        )
        self.assertEqual(
            "3.5",
            self.command[self.command.index("--transport-transient-backoff-s") + 1],
        )
        self.assertEqual(
            "120",
            self.command[self.command.index("--transport-start-budget") + 1],
        )

    def test_execute_forwards_transport_pacing_flags(self) -> None:
        self._write_backend_config(
            {"schema_version": 1, "backend": "himalaya", "account": None}
        )
        config = approved_execute({"mode": "execute", "items": []})
        manifest = self.workspace / "data" / "mail-desk" / "batch-manifest.json"
        manifest.write_text(json.dumps(config), encoding="utf-8")

        with patch.object(batch_cli, "verify_workspace_lock"), patch.object(
            batch_cli.subprocess, "run", side_effect=self._fake_runner()
        ):
            code, result = self._call_cli(
                "execute",
                (
                    "--transport-pacing-ms",
                    "300",
                    "--transport-transient-backoff-s",
                    "4.0",
                    "--transport-start-budget",
                    "80",
                ),
            )
        self.assertEqual(0, code, result)
        self.assertEqual(
            "300",
            self.command[self.command.index("--transport-pacing-ms") + 1],
        )
        self.assertEqual(
            "4.0",
            self.command[self.command.index("--transport-transient-backoff-s") + 1],
        )
        self.assertEqual(
            "80",
            self.command[self.command.index("--transport-start-budget") + 1],
        )

    def test_backend_json_transport_defaults_apply_when_cli_omitted_and_cli_overrides(
        self,
    ) -> None:
        self._write_backend_config(
            {
                "schema_version": 1,
                "backend": "himalaya",
                "account": None,
                "transport_pacing_ms": 500,
                "transport_transient_backoff_s": 5.0,
                "transport_start_budget": 200,
            }
        )
        with patch.object(batch_cli, "verify_workspace_lock"), patch.object(
            batch_cli.subprocess, "run", side_effect=self._fake_runner()
        ):
            code, result = self._call_cli("draft")
        self.assertEqual(0, code, result)
        self.assertEqual(
            "500",
            self.command[self.command.index("--transport-pacing-ms") + 1],
        )
        self.assertEqual(
            "5.0",
            self.command[self.command.index("--transport-transient-backoff-s") + 1],
        )
        self.assertEqual(
            "200",
            self.command[self.command.index("--transport-start-budget") + 1],
        )

        with patch.object(batch_cli, "verify_workspace_lock"), patch.object(
            batch_cli.subprocess, "run", side_effect=self._fake_runner()
        ):
            code_override, result_override = self._call_cli(
                "draft", ("--transport-pacing-ms", "100")
            )
        self.assertEqual(0, code_override, result_override)
        self.assertEqual(
            "100",
            self.command[self.command.index("--transport-pacing-ms") + 1],
        )
        self.assertEqual(
            "5.0",
            self.command[self.command.index("--transport-transient-backoff-s") + 1],
        )


class Item3Phase6HygieneAndVerifyTests(unittest.TestCase):
    """Item 3: zero-draft hygiene, keep_in_folder pending-review sync, verify & archive."""

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.workspace = Path(self.temp.name).resolve()
        self.data_dir = self.workspace / "data" / "mail-desk"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        (self.workspace / ".agents").mkdir(parents=True, exist_ok=True)
        (self.workspace / ".agents" / "mail-desk-backend.json").write_text(
            json.dumps({"schema_version": 1, "backend": "himalaya", "account": None}),
            encoding="utf-8",
        )

    def test_zero_draft_does_not_leave_empty_batch_manifest(self) -> None:
        result = run_draft_mode(
            {"count": 5, "folder": "INBOX"},
            data_dir=self.data_dir,
            dependencies={
                "BatchProgressTracker": _FakeTracker,
                "get_unprocessed_emails": lambda **kwargs: ([], {}),
                "load_catalogs": lambda *args, **kwargs: ({}, {}),
                "load_sent_index": lambda *args, **kwargs: {"items": {}},
                "load_final_index": lambda *args, **kwargs: {"items": {}},
                "load_injection_policy": lambda *args, **kwargs: {},
            },
        )
        self.assertTrue(result["ok"], result)
        self.assertEqual(0, result["total_drafted"])
        self.assertTrue(result["is_empty"])
        self.assertFalse(
            (self.data_dir / "batch-manifest.json").exists(),
            "zero-draft must not leave an empty batch-manifest.json behind",
        )

    def test_execute_keep_in_folder_syncs_pending_review_jsonl(self) -> None:
        item = {
            "envelope_id": "env-keep-1",
            "message_id": "<keep-1@example.com>",
            "subject": "Needs manual triage",
            "from": "sender@example.com",
            "date": "2026-12-14",
            "source_folder": "INBOX",
            "action": {"type": "keep_in_folder", "target_folder": "INBOX"},
            "decision": {
                "kind": "unclassified",
                "id": "unclassified",
                "confidence": "low",
                "review_required": True,
                "needs_reply": False,
            },
            "notes": "Keep in INBOX for review",
        }
        config = approved_execute({"mode": "execute", "items": [item]})
        result = run_execute_mode(
            config,
            data_dir=self.data_dir,
            index_path=self.data_dir / "final-location-index.json",
            dependencies={
                "BatchProgressTracker": _FakeTracker,
                "verify_in_target_folder": lambda *args, **kwargs: "env-keep-1",
                "sleep": lambda *args, **kwargs: None,
                "auto_resolve_replies_from_sent": lambda **kwargs: None,
            },
        )
        self.assertTrue(result["ok"], result)
        pending_path = self.data_dir / "pending-review.jsonl"
        self.assertTrue(
            pending_path.is_file(),
            "execute with keep_in_folder/review_required must sync pending-review.jsonl",
        )
        rows = [
            json.loads(line)
            for line in pending_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        self.assertEqual(["keep-1@example.com"], [r.get("message_id") for r in rows])

    def test_cli_verify_mode_and_clean_execute_archives_manifest(self) -> None:
        def fake_verify_runner(command, **kwargs):
            self.verify_command = list(command)
            kwargs["stdout"].write(
                json.dumps(
                    {
                        "success": True,
                        "state": "Completed",
                        "message": "verified",
                        "data": {"ok": True},
                    }
                ).encode("utf-8")
            )
            kwargs["stderr"].write(b"")
            return subprocess.CompletedProcess(command, 0)

        stream = io.StringIO()
        argv = ["batch-cli", "verify", "--workspace", str(self.workspace)]
        with patch.object(batch_cli, "verify_workspace_lock"), patch.object(
            batch_cli.subprocess, "run", side_effect=fake_verify_runner
        ), patch.object(sys, "argv", argv), contextlib.redirect_stdout(stream):
            verify_code = batch_cli.main()
        verify_result = json.loads(stream.getvalue())
        self.assertEqual(0, verify_code, verify_result)
        self.assertTrue(verify_result["success"])
        self.assertEqual("verify", verify_result["data"]["mode"])

        config = approved_execute({"mode": "execute", "items": []})
        manifest = self.data_dir / "batch-manifest.json"
        manifest.write_text(json.dumps(config), encoding="utf-8")

        def fake_execute_runner(command, **kwargs):
            kwargs["stdout"].write(
                json.dumps(
                    {
                        "success": True,
                        "state": "Completed",
                        "message": "executed",
                        "data": {
                            "mode": "execute",
                            "status": "completed",
                            "all_succeeded": True,
                            "executed_count": 0,
                        },
                    }
                ).encode("utf-8")
            )
            kwargs["stderr"].write(b"")
            return subprocess.CompletedProcess(command, 0)

        exec_stream = io.StringIO()
        exec_argv = ["batch-cli", "execute", "--workspace", str(self.workspace)]
        with patch.object(batch_cli, "verify_workspace_lock"), patch.object(
            batch_cli.subprocess, "run", side_effect=fake_execute_runner
        ), patch.object(sys, "argv", exec_argv), contextlib.redirect_stdout(exec_stream):
            exec_code = batch_cli.main()
        exec_result = json.loads(exec_stream.getvalue())
        self.assertEqual(0, exec_code, exec_result)
        self.assertFalse(
            manifest.exists(),
            "clean execute must archive batch-manifest.json out of data/mail-desk/",
        )
        archived = list((self.data_dir / "archive").rglob("*batch-manifest*.json"))
        self.assertTrue(
            archived,
            "clean execute must archive batch-manifest.json under data/mail-desk/archive/",
        )

    def test_verify_auto_discovers_archived_manifest_and_fails_closed_when_missing(
        self,
    ) -> None:
        parser = batch_runner._build_parser()
        empty_args = parser.parse_args(["--verify", "--data-dir", str(self.data_dir)])
        empty_cfg, _ = batch_runner._load_configuration(empty_args, self.data_dir)
        empty_result = run_verify_mode(
            empty_cfg,
            data_dir=self.data_dir,
            index_path=self.data_dir / "final-location-index.json",
        )
        self.assertFalse(empty_result["ok"])
        self.assertEqual(0, empty_result["total_checked"])
        self.assertFalse(empty_result["all_consistent"])

        archive_dir = self.data_dir / "archive" / "2026-W50"
        archive_dir.mkdir(parents=True, exist_ok=True)
        archived_manifest = archive_dir / "batch-manifest-20261214-000000.json"
        archived_manifest.write_text(
            json.dumps(
                {
                    "mode": "execute",
                    "items": [
                        {
                            "message_id": "<verify-1@example.com>",
                            "subject": "Verified item",
                            "action": {"type": "keep_in_folder", "target_folder": "INBOX"},
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        (self.data_dir / "final-location-index.json").write_text(
            json.dumps(
                {
                    "items": {
                        "verify-1@example.com": {
                            "message_id": "verify-1@example.com",
                            "final_folder": "INBOX",
                            "envelope_id": "env-v1",
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        (self.data_dir / "action-log.jsonl").write_text(
            json.dumps({"message_id": "verify-1@example.com", "action": {"target_folder": "INBOX"}}) + "\n",
            encoding="utf-8",
        )
        verify_args = parser.parse_args(["--verify", "--data-dir", str(self.data_dir)])
        verify_cfg, _ = batch_runner._load_configuration(verify_args, self.data_dir)
        verify_cfg["check_folders"] = False
        verify_result = run_verify_mode(
            verify_cfg,
            data_dir=self.data_dir,
            index_path=self.data_dir / "final-location-index.json",
        )
        self.assertTrue(verify_result["ok"], verify_result)
        self.assertGreater(verify_result["total_checked"], 0)
        self.assertTrue(verify_result["all_consistent"])

    def test_execute_archive_oserror_emits_canonical_envelope(self) -> None:
        config = approved_execute({"mode": "execute", "items": []})
        manifest = self.data_dir / "batch-manifest.json"
        manifest.write_text(json.dumps(config), encoding="utf-8")

        def fake_execute_runner(command, **kwargs):
            kwargs["stdout"].write(
                json.dumps(
                    {
                        "success": True,
                        "state": "Completed",
                        "message": "executed",
                        "data": {
                            "mode": "execute",
                            "status": "completed",
                            "all_succeeded": True,
                            "executed_count": 0,
                        },
                    }
                ).encode("utf-8")
            )
            kwargs["stderr"].write(b"")
            return subprocess.CompletedProcess(command, 0)

        stream = io.StringIO()
        argv = ["batch-cli", "execute", "--workspace", str(self.workspace)]
        with patch.object(batch_cli, "verify_workspace_lock"), patch.object(
            batch_cli.subprocess, "run", side_effect=fake_execute_runner
        ), patch.object(
            batch_cli, "replace_with_retry", side_effect=OSError("disk full")
        ), patch.object(sys, "argv", argv), contextlib.redirect_stdout(stream):
            code = batch_cli.main()
        result = json.loads(stream.getvalue())
        self.assertEqual(0, code, result)
        self.assertTrue(result["success"])
        self.assertIn("disk full", result["data"].get("archive_error", ""))

    def test_transport_flags_rejected_on_unsupported_modes(self) -> None:
        for mode in ("reconcile", "verify", "sync-sent"):
            for flag_pair in (
                ("--transport-pacing-ms", "100"),
                ("--transport-transient-backoff-s", "2.0"),
                ("--transport-start-budget", "50"),
            ):
                with self.subTest(mode=mode, flag=flag_pair[0]), patch.object(
                    sys, "argv", ["batch-cli", mode, "--workspace", str(self.workspace), *flag_pair]
                ), contextlib.redirect_stderr(io.StringIO()) as stderr, self.assertRaises(SystemExit) as raised:
                    batch_cli.main()
                self.assertEqual(2, raised.exception.code)
                self.assertIn("require the draft or execute mode", stderr.getvalue())


class Item4EvidenceAutoStubFidelityTests(unittest.TestCase):
    """Item 4: evidence Kontext: [...] comes from final signed manifest, not stale draft."""

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.workspace = Path(self.temp.name).resolve()
        self.data_dir = self.workspace / "data" / "mail-desk"
        self.data_dir.mkdir(parents=True, exist_ok=True)

    def test_topic_evidence_stub_uses_final_signed_subtopic_not_stale_draft_kontext(
        self,
    ) -> None:
        item = {
            "envelope_id": "env-topic-1",
            "message_id": "<topic-1@example.com>",
            "subject": "Updated subtopic routing",
            "from": "alice@example.com",
            "date": "2026-12-14",
            "source_folder": "INBOX",
            "action": {"type": "keep_in_folder", "target_folder": "INBOX"},
            "decision": {
                "kind": "topic",
                "id": "teaching",
                "subtopic": "final-subtopic",
                "confidence": "high",
                "review_required": False,
                "needs_reply": False,
            },
            # Stale first-draft evidence stub still carries old-subtopic in Kontext.
            "evidence": {
                "type": "topic_evidence",
                "file": "memory/evidence/topics/teaching/2026-12.md",
                "entry": (
                    "- 2026-12-14 — Updated subtopic routing.\n"
                    "  - Message-ID: `<topic-1@example.com>`\n"
                    "  - Beteiligte: alice@example.com\n"
                    "  - Kontext: [teaching / stale-first-draft-subtopic]\n"
                    "  - Mailgegenstand: Updated subtopic routing"
                ),
            },
        }
        config = approved_execute({"mode": "execute", "items": [item]})
        result = run_execute_mode(
            config,
            data_dir=self.data_dir,
            index_path=self.data_dir / "final-location-index.json",
            dependencies={
                "BatchProgressTracker": _FakeTracker,
                "verify_in_target_folder": lambda *args, **kwargs: "env-topic-1",
                "sleep": lambda *args, **kwargs: None,
                "auto_resolve_replies_from_sent": lambda **kwargs: None,
            },
        )
        self.assertTrue(result["ok"], result)
        ev_file = self.workspace / "memory/evidence/topics/teaching/2026-12.md"
        self.assertTrue(ev_file.is_file())
        content = ev_file.read_text(encoding="utf-8")
        self.assertNotIn("stale-first-draft-subtopic", content)
        self.assertIn("final-subtopic", content)

    def test_project_evidence_stub_uses_final_signed_project_not_stale_draft_kontext(
        self,
    ) -> None:
        item = {
            "envelope_id": "env-proj-1",
            "message_id": "<proj-1@example.com>",
            "subject": "Reassigned project routing",
            "from": "bob@example.com",
            "date": "2026-12-14",
            "source_folder": "INBOX",
            "action": {"type": "keep_in_folder", "target_folder": "INBOX"},
            "decision": {
                "kind": "project",
                "id": "proj-final",
                "workpackage": "wp2",
                "confidence": "high",
                "review_required": False,
                "needs_reply": False,
            },
            # Stale first-draft evidence stub still carries old project in Kontext.
            "evidence": {
                "type": "project_evidence",
                "file": "memory/evidence/projects/proj-final/2026-12.md",
                "entry": (
                    "- 2026-12-14 — Reassigned project routing.\n"
                    "  - Message-ID: `<proj-1@example.com>`\n"
                    "  - Beteiligte: bob@example.com\n"
                    "  - Kontext: [STALE-PROJ | wp1]\n"
                    "  - Mailgegenstand: Reassigned project routing"
                ),
            },
        }
        config = approved_execute({"mode": "execute", "items": [item]})
        result = run_execute_mode(
            config,
            data_dir=self.data_dir,
            index_path=self.data_dir / "final-location-index.json",
            dependencies={
                "BatchProgressTracker": _FakeTracker,
                "verify_in_target_folder": lambda *args, **kwargs: "env-proj-1",
                "sleep": lambda *args, **kwargs: None,
                "auto_resolve_replies_from_sent": lambda **kwargs: None,
            },
        )
        self.assertTrue(result["ok"], result)
        ev_file = self.workspace / "memory/evidence/projects/proj-final/2026-12.md"
        self.assertTrue(ev_file.is_file())
        content = ev_file.read_text(encoding="utf-8")
        self.assertNotIn("STALE-PROJ", content)
        self.assertIn("PROJ-FINAL", content.upper())


if __name__ == "__main__":
    unittest.main()

"""TDD tests for Issue #111: source Message-ID guard, reconcile source_present,
stale runner-progress settlement, and recovery documentation contract.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

MAIL_DESK_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = MAIL_DESK_ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from core.modes import execute as execute_mode  # noqa: E402
from core.modes import reconcile as reconcile_mode  # noqa: E402
from core.progress import (  # noqa: E402
    BatchProgressTracker,
    _stale_running_state,
    read_runner_progress,
    settle_stale_runner_progress,
)
from core.recovery import BatchRecoveryJournal  # noqa: E402
from review_fixtures import approved_execute  # noqa: E402

MESSAGE_ID = "issue111.msg@example.test"
WRONG_MESSAGE_ID = "shifted.other@example.test"


def _make_item(
    *,
    envelope_id: str = "7",
    message_id: str = MESSAGE_ID,
    source_folder: str = "INBOX",
    target_folder: str = "Projekte/Test",
    action_type: str = "copy_as_move",
) -> dict:
    return {
        "envelope_id": envelope_id,
        "message_id": message_id,
        "source_folder": source_folder,
        "subject": "Issue 111 subject",
        "from": "sender@example.test",
        "date": "2026-12-01T09:00:00Z",
        "action": {"type": action_type, "target_folder": target_folder},
        "decision": {"kind": "project", "id": "test"},
    }


def _seed_reconcile_journal(
    data_dir: Path,
    *,
    run_id: str = "issue111-rec",
    action_type: str = "copy_as_move",
    source: str = "INBOX",
    target: str = "Projekte/Test",
    envelope_id: str = "7",
    final_envelope_id: str | None = "99",
) -> None:
    journal = BatchRecoveryJournal(data_dir, run_id)
    record = journal.ensure_item(
        {
            "envelope_id": envelope_id,
            "message_id": MESSAGE_ID,
            "source_folder": source,
            "subject": "Issue 111 subject",
            "from": "sender@example.test",
            "date": "2026-12-01T09:00:00Z",
            "action": {"type": action_type, "target_folder": target},
            "decision": {"kind": "project", "id": "test"},
            "synthesis_targets": [],
        }
    )
    if final_envelope_id:
        journal.transition(
            record,
            "verified",
            final_envelope_id=final_envelope_id,
            final_folder=target,
        )
    else:
        journal.transition(record, "copied")


def _seed_local_artifacts(data_dir: Path, *, folder: str, envelope_id: str) -> None:
    (data_dir / "final-location-index.json").write_text(
        json.dumps(
            {
                "items": {
                    MESSAGE_ID: {
                        "message_id": MESSAGE_ID,
                        "final_folder": folder,
                        "envelope_id": envelope_id,
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    (data_dir / "action-log.jsonl").write_text(
        json.dumps(
            {
                "message_id": MESSAGE_ID,
                "action": {
                    "type": "copy_as_move",
                    "target_folder": folder,
                    "new_envelope_id": envelope_id,
                },
            }
        )
        + "\n",
        encoding="utf-8",
    )


class ExecuteSourceMessageIdGuardTests(unittest.TestCase):
    def _deps(self, run_mail, verify, *, native_move: bool = False) -> dict:
        return {
            "BatchProgressTracker": Mock(),
            "run_himalaya": run_mail,
            "verify_in_target_folder": verify,
            "save_final_index_atomic": Mock(),
            "auto_resolve_replies_from_sent": Mock(),
            "sleep": Mock(),
            "use_v3_native_move": native_move,
        }

    def test_standard_copy_aborts_fail_closed_when_source_message_id_mismatches(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data" / "mail-desk"
            data_dir.mkdir(parents=True)

            def fake_mail(args, **_kwargs):
                if args[:2] == ["message", "read"]:
                    return f"Message-Id: <{WRONG_MESSAGE_ID}>\n"
                raise AssertionError(f"Unexpected mailbox mutation: {args}")

            mail = Mock(side_effect=fake_mail)
            result = execute_mode.run_execute_mode(
                approved_execute({"items": [_make_item()]}),
                data_dir=data_dir,
                dependencies=self._deps(mail, Mock(return_value="99"), native_move=False),
            )

            self.assertFalse(result["ok"])
            self.assertFalse(result["all_succeeded"])
            row = result["results"][0]
            self.assertFalse(row["success"])
            self.assertEqual("fail", row["routing"])
            self.assertIn("Message-Id", row["error"] or "")
            mutations = [
                call.args[0]
                for call in mail.call_args_list
                if call.args and call.args[0][:2] in (["message", "copy"], ["message", "move"], ["message", "delete"])
            ]
            self.assertEqual([], mutations)

    def test_native_move_aborts_fail_closed_when_source_message_id_mismatches(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data" / "mail-desk"
            data_dir.mkdir(parents=True)

            def fake_mail(args, **_kwargs):
                if args[:2] == ["message", "read"]:
                    return json.dumps({"messageId": f"<{WRONG_MESSAGE_ID}>"})
                raise AssertionError(f"Unexpected mailbox mutation: {args}")

            mail = Mock(side_effect=fake_mail)
            result = execute_mode.run_execute_mode(
                approved_execute({"items": [_make_item()]}),
                data_dir=data_dir,
                dependencies=self._deps(mail, Mock(return_value="99"), native_move=True),
            )

            self.assertFalse(result["ok"])
            self.assertFalse(result["all_succeeded"])
            row = result["results"][0]
            self.assertFalse(row["success"])
            self.assertEqual("fail", row["routing"])
            mutations = [
                call.args[0]
                for call in mail.call_args_list
                if call.args and call.args[0][:2] in (["message", "copy"], ["message", "move"], ["message", "delete"])
            ]
            self.assertEqual([], mutations)

    def test_matching_source_message_id_executes_standard_copy_and_native_move(self) -> None:
        for native_move in (False, True):
            with self.subTest(native_move=native_move), tempfile.TemporaryDirectory() as tmp:
                data_dir = Path(tmp) / "data" / "mail-desk"
                data_dir.mkdir(parents=True)

                def fake_mail(args, **_kwargs):
                    if args[:2] == ["message", "read"]:
                        if native_move:
                            return json.dumps({"messageId": MESSAGE_ID.upper()})
                        return f"Message-Id: <{MESSAGE_ID.upper()}>\n"
                    return ""

                mail = Mock(side_effect=fake_mail)
                result = execute_mode.run_execute_mode(
                    approved_execute({"items": [_make_item()]}),
                    data_dir=data_dir,
                    dependencies=self._deps(mail, Mock(return_value="99"), native_move=native_move),
                )

                self.assertTrue(result["ok"])
                self.assertTrue(result["all_succeeded"])
                self.assertTrue(result["results"][0]["success"])
                verbs = [call.args[0][1] for call in mail.call_args_list if call.args]
                if native_move:
                    self.assertIn("move", verbs)
                else:
                    self.assertIn("copy", verbs)
                    self.assertIn("delete", verbs)


class ReconcileSourcePresentTests(unittest.TestCase):
    def _data_dir(self, tmp: str) -> Path:
        data_dir = Path(tmp) / "data" / "mail-desk"
        data_dir.mkdir(parents=True)
        return data_dir

    def test_copy_as_move_verified_target_with_source_present_returns_needs_source_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = self._data_dir(tmp)
            _seed_reconcile_journal(data_dir, source="INBOX", target="Projekte/Test", final_envelope_id="99")
            _seed_local_artifacts(data_dir, folder="Projekte/Test", envelope_id="99")

            def verify(folder: str, _message_id: str, **kwargs):
                if folder == "Projekte/Test" and kwargs.get("candidate_env_id") == "99":
                    return "99"
                if folder == "INBOX" and kwargs.get("candidate_env_id") == "7":
                    return "7"
                return None

            report = reconcile_mode.run_reconcile_mode(
                {"run_id": "issue111-rec", "check_folders": True, "apply_local_repairs": True, "approval": {"state": "approved"}},
                data_dir=data_dir,
                index_path=data_dir / "final-location-index.json",
                dependencies={"verify_in_target_folder": verify},
            )

            self.assertFalse(report["ok"])
            self.assertEqual("recovery_required", report["status"])
            self.assertTrue(report["recovery_required"])
            row = report["results"][0]
            self.assertTrue(row["folder_verified"])
            self.assertIs(row["source_present"], True)
            self.assertEqual("needs_source_cleanup", row["recovery_state"])

            journal = BatchRecoveryJournal(data_dir, "issue111-rec")
            record = journal.run["items"][MESSAGE_ID]
            self.assertNotEqual("complete", record.get("phase"))

    def test_copy_as_move_verified_target_without_source_completes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = self._data_dir(tmp)
            _seed_reconcile_journal(data_dir, source="INBOX", target="Projekte/Test", final_envelope_id="99")
            _seed_local_artifacts(data_dir, folder="Projekte/Test", envelope_id="99")

            def verify(folder: str, _message_id: str, **kwargs):
                if folder == "Projekte/Test" and kwargs.get("candidate_env_id") == "99":
                    return "99"
                return None

            report = reconcile_mode.run_reconcile_mode(
                {"run_id": "issue111-rec", "check_folders": True},
                data_dir=data_dir,
                index_path=data_dir / "final-location-index.json",
                dependencies={"verify_in_target_folder": verify},
            )

            self.assertTrue(report["ok"])
            self.assertEqual("completed", report["status"])
            row = report["results"][0]
            self.assertTrue(row["folder_verified"])
            self.assertIs(row["source_present"], False)
            self.assertEqual("complete", row["recovery_state"])

    def test_non_cross_folder_and_no_check_folders_set_source_present_none(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = self._data_dir(tmp)
            _seed_reconcile_journal(data_dir, action_type="keep_in_folder", source="INBOX", target="INBOX", final_envelope_id="7")
            _seed_local_artifacts(data_dir, folder="INBOX", envelope_id="7")

            report = reconcile_mode.run_reconcile_mode(
                {"run_id": "issue111-rec", "check_folders": False},
                data_dir=data_dir,
                index_path=data_dir / "final-location-index.json",
                dependencies={"verify_in_target_folder": Mock(return_value="7")},
            )

            row = report["results"][0]
            self.assertIn("source_present", row)
            self.assertIsNone(row["source_present"])


class StaleRunnerProgressTests(unittest.TestCase):
    def test_dead_pid_is_stale_and_settled_to_aborted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            progress_path = Path(tmp) / "runner-progress.json"
            progress_path.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "run_id": "old-dead-run",
                        "mode": "execute",
                        "status": "running",
                        "pid": 99999999,
                        "updated_at": datetime.now(timezone.utc).isoformat(),
                    }
                ),
                encoding="utf-8",
            )
            with patch("core.progress._process_is_alive", return_value=False):
                view = read_runner_progress(progress_path)
                settled = settle_stale_runner_progress(progress_path)

            self.assertIsNotNone(view)
            self.assertEqual("aborted", view["status"])
            self.assertEqual("aborted", settled["status"])

    def test_legacy_record_without_pid_is_unchanged_until_superseded(self) -> None:
        old_ts = (datetime.now(timezone.utc) - timedelta(hours=3)).isoformat()
        state = {
            "schema_version": 1,
            "run_id": "legacy-no-pid",
            "mode": "execute",
            "status": "running",
            "heartbeat_at": old_ts,
            "updated_at": old_ts,
        }
        self.assertFalse(_stale_running_state(state))
        self.assertTrue(_stale_running_state(state, superseding_run_id="new-run-111"))

        with tempfile.TemporaryDirectory() as tmp:
            progress_path = Path(tmp) / "runner-progress.json"
            progress_path.write_text(json.dumps(state), encoding="utf-8")
            view = read_runner_progress(progress_path)
            settled = settle_stale_runner_progress(progress_path)
            self.assertEqual("running", view["status"])
            self.assertEqual("running", settled["status"])

    def test_new_tracker_supersedes_previous_running_without_pid(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            progress_path = data_dir / "runner-progress.json"
            recent_ts = datetime.now(timezone.utc).isoformat()
            progress_path.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "run_id": "legacy-recent-no-pid",
                        "mode": "execute",
                        "status": "running",
                        "heartbeat_at": recent_ts,
                        "updated_at": recent_ts,
                    }
                ),
                encoding="utf-8",
            )

            tracker = BatchProgressTracker(
                mode="execute",
                total_items=1,
                data_dir=data_dir,
                run_id="new-run-111",
                console_log=False,
            )
            self.assertIsNotNone(tracker.interrupted_previous_run)
            self.assertEqual("legacy-recent-no-pid", tracker.interrupted_previous_run["run_id"])
            tracker.complete()


class RecoveryDocsContractTests(unittest.TestCase):
    def test_cli_operations_documents_needs_source_cleanup_and_resume_vs_reconcile(self) -> None:
        cli_ops = (MAIL_DESK_ROOT / "references" / "cli-operations.md").read_text(encoding="utf-8")
        self.assertIn("needs_source_cleanup", cli_ops)
        self.assertIn("reconcile --apply", cli_ops)

    def test_batch_runner_stays_within_word_ceiling(self) -> None:
        batch_runner = (MAIL_DESK_ROOT / "references" / "batch-runner.md").read_text(encoding="utf-8")
        self.assertLessEqual(len(batch_runner.split()), 9025)


if __name__ == "__main__":
    unittest.main()

"""Issue #172 Phase A: hermetic red tests for the three agreed observations.

Observation 4 (classifier ``[mitarbeiter-rektorat]``) is explicitly out of scope.
No production file is touched here; all fixtures are temp directories, injected
readers and fake Himalaya list/read callables. No real mailbox is used.
"""

from __future__ import annotations

import contextlib
import io
import json
from datetime import datetime as real_datetime
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


MAIL_DESK_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MAIL_DESK_ROOT / "scripts"))

import mail_desk_batch_cli as batch_cli  # noqa: E402
from core import classifier  # noqa: E402
from core import sent_indexer  # noqa: E402
from core.modes import sync_sent as sync_sent_mode  # noqa: E402


# ---------------------------------------------------------------------------
# Observation 1: the wrapper can prune its own just-written execute envelope.
# ---------------------------------------------------------------------------


def _partial_execute_envelope() -> bytes:
    return json.dumps(
        {
            "action": "batch_runner",
            "success": False,
            "state": "PartialFailure",
            "message": "synthetic partial failure",
            "data": {
                "mode": "execute",
                "total_processed": 1,
                "all_succeeded": False,
                "results": [{"message_id": "partial@example.test", "success": False}],
            },
            "error": {"type": "PartialFailure", "message": "synthetic partial failure"},
        }
    ).encode("utf-8")


class ExecuteEnvelopeRetentionTests(unittest.TestCase):
    def test_partial_failure_envelope_is_not_pruned_as_stale(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            workspace = Path(temporary).resolve()
            data_dir = workspace / "data" / "mail-desk"
            data_dir.mkdir(parents=True)
            (data_dir / "batch-manifest.json").write_text(
                json.dumps({"mode": "execute"}), encoding="utf-8"
            )
            run_dir = workspace / "tmp" / "mail-batch"
            run_dir.mkdir(parents=True)
            # A clock rollback or a long-running execute with newer concurrent
            # runs can make the active envelope name older than the newest keep
            # entries.  The wrapper must still retain the file it just reported.
            (run_dir / "execute-99991231-235959-999999-envelope.json").write_text(
                "{}", encoding="utf-8"
            )
            (run_dir / "execute-99991231-235959-999999-progress.log").write_text(
                "old", encoding="utf-8"
            )

            def fake_runner(command, **kwargs):
                kwargs["stdout"].write(_partial_execute_envelope())
                kwargs["stderr"].write(b"synthetic progress\n")
                return subprocess.CompletedProcess(command, 1)

            stdout = io.StringIO()
            argv = [
                "batch-cli",
                "execute",
                "--workspace",
                str(workspace),
                "--keep",
                "1",
            ]
            with patch.object(sys, "argv", argv), contextlib.redirect_stdout(stdout), \
                    patch.object(batch_cli, "verify_workspace_lock"), \
                    patch.object(batch_cli, "validate_execute_contract", return_value={"ok": True}), \
                    patch.object(batch_cli, "bind_workspace_account", return_value={"ok": True, "account": None}), \
                    patch.object(batch_cli.subprocess, "run", side_effect=fake_runner):
                code = batch_cli.main()

            result = json.loads(stdout.getvalue())
            self.assertEqual(1, code)
            self.assertFalse(result["success"])
            self.assertEqual("PartialFailure", result["state"])
            envelope_file = Path(result["data"]["envelope_file"])
            self.assertTrue(
                envelope_file.is_file(),
                "the wrapper reported an envelope file that its own retention pass pruned",
            )

    def test_prune_keeps_protected_active_pair_and_caps_unprotected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            run_dir = Path(temporary)
            pairs = [
                (
                    run_dir / f"execute-2026010{i}-000000-000000-envelope.json",
                    run_dir / f"execute-2026010{i}-000000-000000-progress.log",
                )
                for i in range(4)
            ]
            for envelope, progress in pairs:
                envelope.write_text("{}", encoding="utf-8")
                progress.write_text("p", encoding="utf-8")

            batch_cli._prune_output_dir(
                run_dir,
                keep=2,
                protected_paths=pairs[0],
            )

            remaining = {path.name for path in run_dir.iterdir()}
            self.assertIn(pairs[0][0].name, remaining)
            self.assertIn(pairs[0][1].name, remaining)
            self.assertIn(pairs[3][0].name, remaining)
            self.assertIn(pairs[3][1].name, remaining)
            self.assertNotIn(pairs[1][0].name, remaining)
            self.assertNotIn(pairs[1][1].name, remaining)
            self.assertNotIn(pairs[2][0].name, remaining)
            self.assertNotIn(pairs[2][1].name, remaining)


# ---------------------------------------------------------------------------
# Observation 2: checkpoint replay reports zero examined envelopes.
# ---------------------------------------------------------------------------

DAY_1 = "2026-09-22"
DAY_2 = "2026-09-23"
DAY_3 = "2026-09-24"
CHECKPOINT_FILENAME = "sent-sync-checkpoint.json"


def _frozen_datetime(day=(2026, 9, 24)):
    class _Frozen(real_datetime):
        @classmethod
        def now(cls):
            return real_datetime(*day, 12, 0, 0)

    return _Frozen


def _details(n: int, *, day: str = DAY_1, **over) -> dict:
    base = {
        "message_id": f"m{n}@example.test",
        "raw_message_id": f"<m{n}@example.test>",
        "in_reply_to": "",
        "references": "",
        "subject": f"Subject {n}",
        "from": "Desk Owner <owner@example.test>",
        "to": "partner@example.test",
        "cc": "",
        "date": f"Tue, 22 Sep 2026 {10 + n:02d}:00:00 +0200",
        "_day": day,
    }
    base.update(over)
    return base


class _Mailbox:
    """Minimal copy of the existing #161 checkpoint fixture (hermetic)."""

    def __init__(self, *details: dict) -> None:
        self.details = {str(100 + i): d for i, d in enumerate(details, start=1)}
        self.fail_dates: set[str] = set()
        self.queried_dates: list[str] = []

    def run(self, args, account=None, timeout=30, max_retries=5):
        date = next(a[len("date "):] for a in args if a.startswith("date "))
        self.queried_dates.append(date)
        if date in self.fail_dates:
            raise RuntimeError("himalaya_timeout")
        page = int(args[args.index("--page") + 1]) if "--page" in args else 1
        size = int(args[args.index("-s") + 1])
        items = [
            {"id": eid, "subject": d["subject"]}
            for eid, d in self.details.items()
            if d.get("_day", DAY_1) == date
        ]
        start = (page - 1) * size
        return json.dumps(items[start : start + size])

    def read(self, eid, *args, **kwargs):
        detail = self.details[str(eid)]
        return {k: v for k, v in detail.items() if not k.startswith("_")}

    def patches(self):
        return (
            patch.object(sent_indexer, "run_himalaya", side_effect=self.run),
            patch.object(sent_indexer, "get_single_email_details", side_effect=self.read),
        )


class SyncSentCheckpointCounterTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dd = Path(tmp.name) / "data" / "mail-desk"
        self.dd.mkdir(parents=True)
        (self.dd / sent_indexer.SYNC_STATE_FILENAME).write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "initial_start": "2026-09-20",
                    "covered_through": "2026-09-21",
                }
            ),
            encoding="utf-8",
        )

    def _run_mode(self, mailbox: _Mailbox, **overrides) -> dict:
        config = {"mode": "sync_sent", "count": 150, "folder": "Sent Items"}
        config.update(overrides)
        run, read = mailbox.patches()
        with run, read, patch.object(sent_indexer, "datetime", _frozen_datetime()):
            return sync_sent_mode.run_sync_sent_mode(
                config, account="ACC", data_dir=self.dd
            )

    def test_checkpoint_retry_counts_replayed_candidates(self) -> None:
        mailbox = _Mailbox(
            _details(1, day=DAY_1),
            _details(2, day=DAY_2),
            _details(3, day=DAY_3),
        )
        mailbox.fail_dates = {DAY_3}
        first = self._run_mode(mailbox)
        self.assertFalse(first["ok"])
        self.assertIs(True, first.get("checkpoint_saved"))
        self.assertTrue((self.dd / CHECKPOINT_FILENAME).exists())
        self.assertEqual([DAY_1, DAY_2, DAY_3], mailbox.queried_dates)

        mailbox.fail_dates = set()
        mailbox.queried_dates.clear()
        retry = self._run_mode(mailbox)

        self.assertTrue(retry["ok"])
        self.assertEqual([DAY_3], mailbox.queried_dates)
        self.assertEqual(3, retry["new_count"])
        self.assertEqual(1, retry["envelopes_examined"])
        self.assertEqual(2, retry["envelopes_replayed"])
        self.assertEqual(
            3,
            retry["total_envelopes_examined"],
            "total_envelopes_examined must include replayed checkpoint candidates",
        )
        self.assertEqual(
            3,
            retry["envelopes_examined"] + retry["envelopes_replayed"],
            "examined plus an explicit replay counter must cover the replayed candidates",
        )
        self.assertEqual(3, retry["new_entries_indexed"])

    def test_pure_checkpoint_replay_reports_zero_live_reads_and_replay_count(self) -> None:
        mailbox = _Mailbox(
            _details(1, day=DAY_1),
            _details(2, day=DAY_2),
        )
        mailbox.fail_dates = {DAY_3}
        first = self._run_mode(mailbox)
        self.assertFalse(first["ok"])
        self.assertIs(True, first.get("checkpoint_saved"))

        mailbox.fail_dates = set()
        mailbox.queried_dates.clear()
        retry = self._run_mode(mailbox)

        self.assertTrue(retry["ok"])
        self.assertEqual([DAY_3], mailbox.queried_dates)
        self.assertEqual(0, retry["envelopes_examined"])
        self.assertEqual(2, retry["envelopes_replayed"])
        self.assertEqual(2, retry["total_envelopes_examined"])
        self.assertEqual(2, retry["new_count"])
        self.assertEqual(2, retry["new_entries_indexed"])


class SyncSentSummaryCounterTests(unittest.TestCase):
    def test_summary_forwards_replayed_counter(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            envelope = root / "sync-sent-envelope.json"
            progress = root / "sync-sent-progress.log"
            envelope.write_text(
                json.dumps(
                    {
                        "success": True,
                        "state": "Completed",
                        "message": "synthetic",
                        "data": {
                            "envelopes_examined": 1,
                            "envelopes_replayed": 2,
                            "total_envelopes_examined": 3,
                        },
                    }
                ),
                encoding="utf-8",
            )
            progress.write_text("synthetic progress\n", encoding="utf-8")

            summary = batch_cli._summary(
                SimpleNamespace(mode="sync-sent"),
                envelope,
                progress,
                subprocess.CompletedProcess([], 0),
            )

            self.assertEqual(1, summary["envelopes_examined"])
            self.assertEqual(2, summary["envelopes_replayed"])
            self.assertEqual(3, summary["total_envelopes_examined"])


# ---------------------------------------------------------------------------
# Observation 3: an HTML-only full read keeps an empty manifest preview.
# ---------------------------------------------------------------------------


class HtmlOnlyPreviewTests(unittest.TestCase):
    def test_full_read_text_fills_an_empty_preview_without_leaking_full_body(self) -> None:
        body_text = "HTML-only body " + ("A" * 700) + " TAIL_MARKER_BEYOND_600"
        email = {
            "envelope_id": "10078",
            "folder": "INBOX",
            "message_id": "html-only@example.test",
            "subject": "Re: MESHE - WP5 Period 2",
            "preview": "",
        }
        reader = Mock(
            return_value={
                **email,
                "preview": body_text,
                "attachments": [],
                "attachment_status": "none",
                "attachment_error": None,
                "error": None,
                "read_level": "full_body",
            }
        )

        item = classifier.classify_email_two_pass(
            email,
            projects=[],
            topics=[],
            sent_lookup={},
            final_index={"items": {}},
            full_reader=reader,
            account="test-account",
        )

        reader.assert_called_once()
        self.assertEqual("completed", item["decision"]["read_escalation"]["status"])
        self.assertTrue(
            item.get("preview", "").strip(),
            "a successful full read must not leave the manifest preview empty",
        )
        self.assertEqual(600, len(item["preview"]))
        self.assertNotIn("TAIL_MARKER_BEYOND_600", item["preview"])


if __name__ == "__main__":
    unittest.main()

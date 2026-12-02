"""#161 Resumable day-window checkpointing for sync_sent on partial failure (hermetic, offline)."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import datetime as real_datetime
from pathlib import Path
from unittest.mock import patch

MAIL_DESK_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MAIL_DESK_ROOT / "scripts"))

from core import sent_handoff, sent_indexer  # noqa: E402
from core.modes import sync_sent as sync_sent_mode  # noqa: E402
from core.sent_handoff import HANDOFF_FILENAME, SentSyncPartialFailure  # noqa: E402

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
    """Fake Sent folder tracking queried dates and simulating per-date failures."""

    def __init__(self, *details: dict) -> None:
        self.details = {str(100 + i): d for i, d in enumerate(details, start=1)}
        self.fail_dates: set[str] = set()
        self.queried_dates: list[str] = []
        self.calls = 0

    def run(self, args, account=None, timeout=30, max_retries=5):
        self.calls += 1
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


class SyncSentCheckpointTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dd = Path(tmp.name) / "data" / "mail-desk"
        self.dd.mkdir(parents=True)
        self._seed_state(initial="2026-09-20", barrier="2026-09-21")

    def _seed_state(self, initial: str, barrier: str | None) -> None:
        (self.dd / sent_indexer.SYNC_STATE_FILENAME).write_text(
            json.dumps({
                "schema_version": 1,
                "initial_start": initial,
                "covered_through": barrier,
            }),
            encoding="utf-8",
        )

    def _read_state(self) -> dict:
        return json.loads((self.dd / sent_indexer.SYNC_STATE_FILENAME).read_text("utf-8"))

    def _index_ids(self) -> list[str]:
        path = self.dd / "sent-index.jsonl"
        if not path.exists():
            return []
        return [
            sent_handoff.norm_id(json.loads(line)["message_id"])
            for line in path.read_text("utf-8").splitlines()
            if line.strip()
        ]

    def _handoff_ids(self) -> list[str]:
        return [item["norm_message_id"] for item in sent_handoff.read_handoff(self.dd)]

    def _sync_items(self, mailbox: _Mailbox, **kwargs):
        run, read = mailbox.patches()
        with run, read, patch.object(sent_indexer, "datetime", _frozen_datetime()):
            return sent_indexer.sync_sent_items(
                count=150,
                folder="Sent Items",
                account="ACC",
                data_dir=self.dd,
                **kwargs,
            )

    def _run_mode(self, mailbox: _Mailbox, **overrides) -> dict:
        config = {"mode": "sync_sent", "count": 150, "folder": "Sent Items"}
        config.update(overrides)
        run, read = mailbox.patches()
        with run, read, patch.object(sent_indexer, "datetime", _frozen_datetime()):
            return sync_sent_mode.run_sync_sent_mode(
                config, account="ACC", data_dir=self.dd
            )

    def test_partial_failure_after_completed_days_saves_checkpoint_and_stays_fail_closed(self) -> None:
        mailbox = _Mailbox(
            _details(1, day=DAY_1),
            _details(2, day=DAY_2),
            _details(3, day=DAY_3),
        )
        mailbox.fail_dates = {DAY_3}

        with self.assertRaises(SentSyncPartialFailure) as caught:
            self._sync_items(mailbox)

        err = caught.exception
        self.assertTrue(err.result.get("checkpoint_saved"))
        self.assertEqual(2, err.result.get("checkpoint_days"))
        self.assertEqual([DAY_3], err.failed_dates)

        # Fail-closed: no handoff, no index growth, covered_through unchanged
        self.assertFalse((self.dd / HANDOFF_FILENAME).exists())
        self.assertEqual([], self._index_ids())
        self.assertEqual("2026-09-21", self._read_state()["covered_through"])

        # Checkpoint file exists and records the 2 completed dates + candidates
        cp_path = self.dd / CHECKPOINT_FILENAME
        self.assertTrue(cp_path.exists())
        cp = json.loads(cp_path.read_text("utf-8"))
        self.assertEqual(1, cp["schema_version"])
        self.assertEqual("ACC", cp["account"])
        self.assertEqual("Sent Items", cp["folder"])
        self.assertEqual(DAY_1, cp["coverage_start"])
        self.assertEqual([DAY_1, DAY_2], cp["completed_dates"])
        self.assertEqual(2, len(cp["candidates"]))

    def test_run_sync_sent_mode_reports_checkpoint_metadata_on_window_failure(self) -> None:
        mailbox = _Mailbox(
            _details(1, day=DAY_1),
            _details(2, day=DAY_2),
            _details(3, day=DAY_3),
        )
        mailbox.fail_dates = {DAY_2}

        envelope = self._run_mode(mailbox)

        self.assertFalse(envelope["ok"])
        self.assertEqual("sync_window_failed", envelope["reason_code"])
        self.assertIs(True, envelope.get("checkpoint_saved"))
        self.assertGreaterEqual(envelope.get("checkpoint_days", 0), 1)
        self.assertEqual("2026-09-21", self._read_state()["covered_through"])
        self.assertFalse((self.dd / HANDOFF_FILENAME).exists())
        self.assertEqual([], self._index_ids())
        self.assertTrue((self.dd / CHECKPOINT_FILENAME).exists())

    def test_retry_skips_checkpointed_days_commits_combined_and_removes_checkpoint(self) -> None:
        mailbox = _Mailbox(
            _details(1, day=DAY_1),
            _details(2, day=DAY_2),
            _details(3, day=DAY_3),
        )
        mailbox.fail_dates = {DAY_3}

        first = self._run_mode(mailbox)
        self.assertFalse(first["ok"])
        self.assertIs(True, first.get("checkpoint_saved"))
        self.assertEqual(2, first.get("checkpoint_days"))
        self.assertEqual([DAY_1, DAY_2, DAY_3], mailbox.queried_dates)

        # Retry with DAY_3 fixed: must skip DAY_1 and DAY_2, query only DAY_3
        mailbox.fail_dates = set()
        mailbox.queried_dates.clear()

        retry = self._run_mode(mailbox)
        self.assertTrue(retry["ok"])
        self.assertEqual([DAY_3], mailbox.queried_dates)
        self.assertEqual(3, retry["new_count"])
        self.assertEqual(
            ["m1@example.test", "m2@example.test", "m3@example.test"],
            self._handoff_ids(),
        )
        self.assertEqual(
            ["m1@example.test", "m2@example.test", "m3@example.test"],
            self._index_ids(),
        )
        self.assertEqual(DAY_2, self._read_state()["covered_through"])
        self.assertFalse((self.dd / CHECKPOINT_FILENAME).exists())

    def test_corrupt_or_mismatched_checkpoint_is_ignored_without_crashing(self) -> None:
        cases = [
            ("corrupt_json", "{not valid json"),
            ("non_dict_json", "[]"),
            (
                "wrong_schema_version",
                json.dumps({
                    "schema_version": 99,
                    "account": "ACC",
                    "folder": "Sent Items",
                    "coverage_start": DAY_1,
                    "completed_dates": [DAY_1],
                    "candidates": [],
                }),
            ),
            (
                "mismatched_account",
                json.dumps({
                    "schema_version": 1,
                    "account": "OTHER_ACC",
                    "folder": "Sent Items",
                    "coverage_start": DAY_1,
                    "completed_dates": [DAY_1],
                    "candidates": [],
                }),
            ),
            (
                "mismatched_folder",
                json.dumps({
                    "schema_version": 1,
                    "account": "ACC",
                    "folder": "Archive",
                    "coverage_start": DAY_1,
                    "completed_dates": [DAY_1],
                    "candidates": [],
                }),
            ),
            (
                "mismatched_coverage_start",
                json.dumps({
                    "schema_version": 1,
                    "account": "ACC",
                    "folder": "Sent Items",
                    "coverage_start": "2026-09-01",
                    "completed_dates": [DAY_1],
                    "candidates": [],
                }),
            ),
        ]

        for label, payload in cases:
            with self.subTest(case=label):
                self._seed_state(initial="2026-09-20", barrier="2026-09-21")
                for fname in (HANDOFF_FILENAME, "sent-index.jsonl", CHECKPOINT_FILENAME):
                    p = self.dd / fname
                    if p.exists():
                        p.unlink()
                (self.dd / CHECKPOINT_FILENAME).write_text(payload, encoding="utf-8")

                mailbox = _Mailbox(
                    _details(1, day=DAY_1),
                    _details(2, day=DAY_2),
                    _details(3, day=DAY_3),
                )
                result = self._run_mode(mailbox)

                self.assertTrue(result["ok"], f"{label} failed: {result}")
                self.assertEqual([DAY_1, DAY_2, DAY_3], mailbox.queried_dates)
                self.assertEqual(3, result["new_count"])
                self.assertFalse((self.dd / CHECKPOINT_FILENAME).exists())

    def test_first_day_failure_writes_no_checkpoint(self) -> None:
        mailbox = _Mailbox(
            _details(1, day=DAY_1),
            _details(2, day=DAY_2),
            _details(3, day=DAY_3),
        )
        mailbox.fail_dates = {DAY_1, DAY_2, DAY_3}

        envelope = self._run_mode(mailbox)

        self.assertFalse(envelope["ok"])
        self.assertEqual("sync_window_failed", envelope["reason_code"])
        self.assertIs(False, envelope.get("checkpoint_saved"))
        self.assertEqual(0, envelope.get("checkpoint_days"))
        self.assertFalse((self.dd / CHECKPOINT_FILENAME).exists())
        self.assertEqual("2026-09-21", self._read_state()["covered_through"])


if __name__ == "__main__":
    unittest.main()

"""Issue #171: a stale ``batch-inspected.json`` must never bypass a clean scan.

These are hermetic regression tests: temp directories and injected readers only.
No Himalaya process, no mailbox access, no mail is moved, exported or deleted.

Phase A (diagnosis) RED evidence:
- the cache is reused although every cached Message-ID is already routed in the
  current ``final-location-index.json``;
- a failed full read of a cached envelope is reported as ``ok`` / ``completed``
  and keeps the stale envelope in the manifest;
- a failed full read is reported as success instead of a fail-closed result.

``test_successful_execute_preserves_a_foreign_inspected_cache`` is a preservation
guard for acceptance criterion 4: any later cleanup mechanism must not delete a
cache that is not bound to the consumed batch. It is green before the production
change by design; the consume-side test is deferred until the identity binding
is decided (see the Phase A report).
"""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch


MAIL_DESK_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MAIL_DESK_ROOT / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import mail_desk_batch_runner as runner  # noqa: E402
from core import himalaya  # noqa: E402
from core import inspected_cache  # noqa: E402
from core.modes import draft as draft_mode  # noqa: E402
from core.modes import execute as execute_mode  # noqa: E402
from core.modes import reconcile as reconcile_mode  # noqa: E402
from review_fixtures import approved_execute  # noqa: E402


STALE_ENVELOPE = "10071"
STALE_MESSAGE_ID = "stale@example.test"
FRESH_ENVELOPE = "10100"
FRESH_MESSAGE_ID = "fresh@example.test"


def _data_dir(temporary: str) -> Path:
    data_dir = Path(temporary) / "data" / "mail-desk"
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir


def _cached_email(
    envelope_id: str = STALE_ENVELOPE,
    message_id: str = STALE_MESSAGE_ID,
    *,
    preview: str = "Could you confirm this?",
    is_known: bool = False,
) -> dict[str, object]:
    return {
        "envelope_id": envelope_id,
        "folder": "INBOX",
        "message_id": message_id,
        "subject": "Weekly status",
        "from": "Alice <alice@example.test>",
        "to": "office@example.test",
        "date": "2026-12-01",
        "preview": preview,
        "attachments": [],
        "is_known": is_known,
    }


def _fresh_email() -> dict[str, object]:
    return {
        "envelope_id": FRESH_ENVELOPE,
        "folder": "INBOX",
        "message_id": FRESH_MESSAGE_ID,
        "subject": "Fresh update",
        "from": "Bob <bob@example.test>",
        "to": "office@example.test",
        "date": "2026-12-02",
        "preview": "Agenda attached.",
        "attachments": [],
    }


def _write_cache(data_dir: Path, emails: list[dict[str, object]]) -> Path:
    cache = data_dir / "batch-inspected.json"
    cache.write_text(json.dumps({"emails": emails}), encoding="utf-8")
    return cache


def _write_index(data_dir: Path, message_ids: list[str]) -> None:
    items = {
        message_id: {
            "message_id": message_id,
            "backend": "himalaya",
            "final_folder": "Projects/Pilot",
            "envelope_id": "90000",
        }
        for message_id in message_ids
    }
    (data_dir / "final-location-index.json").write_text(
        json.dumps({"schema_version": 1, "items": items}),
        encoding="utf-8",
    )


def _cached_message_ids(cache: Path) -> list[str]:
    if not cache.exists():
        return []
    data = json.loads(cache.read_text(encoding="utf-8"))
    return [str(email.get("message_id", "")) for email in data.get("emails", [])]


def _full_read_succeeds(
    envelope_id: object,
    *_args: object,
    **kwargs: object,
) -> dict[str, object]:
    fallback = kwargs.get("fallback_envelope")
    fallback = fallback if isinstance(fallback, dict) else {}
    return {
        "envelope_id": str(envelope_id),
        "message_id": fallback.get("message_id") or f"{envelope_id}@example.test",
        "subject": fallback.get("subject") or "Full read",
        "from": fallback.get("from") or "Alice <alice@example.test>",
        "to": fallback.get("to") or "office@example.test",
        "date": fallback.get("date") or "2026-12-02",
        "preview": "The complete message body.",
        "attachments": [],
        "attachment_status": "none",
        "error": None,
        "read_level": "full_body",
    }


def _full_read_fails(
    envelope_id: object,
    *_args: object,
    **_kwargs: object,
) -> dict[str, object]:
    raise himalaya.HimalayaInvocationError(
        "himalaya_command_failed",
        f"simulated Himalaya failure for envelope {envelope_id}",
    )


def _draft_dependencies(
    reader: object,
    fetch: Mock,
) -> dict[str, object]:
    return {
        "atomic_write_json": runner.atomic_write_json,
        "get_single_email_details": reader,
        "get_unprocessed_emails": fetch,
        "load_sent_index": Mock(return_value={}),
        # Keep this regression scoped to the draft/cache contract: no attachment
        # evaluation, no raw MIME export, no second reader.
        "decision_triggers_evaluation": Mock(return_value=False),
        "attachment_evaluate": Mock(),
        "fetch_raw_message_eml": Mock(),
    }


def _run_draft(
    data_dir: Path,
    *,
    reader: object,
    fetch: Mock,
    count: int,
    order: str = "oldest",
    skip_known: bool = True,
) -> dict[str, object]:
    return draft_mode.run_draft_mode(
        {
            "count": count,
            "order": order,
            "skip_known": skip_known,
            "output_file": str(data_dir / "batch-manifest.json"),
        },
        data_dir=data_dir,
        dependencies=_draft_dependencies(reader, fetch),
    )


def _manifest_envelope_ids(result: dict[str, object]) -> list[str]:
    manifest = result.get("draft")
    manifest = manifest if isinstance(manifest, dict) else {}
    return [str(item.get("envelope_id", "")) for item in manifest.get("items", [])]


def _execute_item(envelope_id: str = "7", message_id: str = "<Case@Example.test>") -> dict[str, object]:
    return {
        "envelope_id": envelope_id,
        "message_id": message_id,
        "subject": "Pilot",
        "from": "Pilot <pilot@example.test>",
        "date": "2026-09-07",
        "action": {"type": "copy_as_move", "target_folder": "Projects/Pilot"},
        "decision": {},
    }


def _execute_dependencies(**overrides: object) -> dict[str, object]:
    dependencies: dict[str, object] = {
        "append_action_log_entry": Mock(),
        "auto_resolve_replies_from_sent": Mock(),
        "BatchProgressTracker": Mock(),
        "load_final_index": Mock(return_value={"items": {}}),
        "run_himalaya": Mock(return_value="ok"),
        "save_final_index_atomic": Mock(),
        "sleep": Mock(),
        "utc_now_iso": Mock(return_value="2026-12-02T00:00:00Z"),
        "verify_in_target_folder": Mock(return_value="copied-42"),
    }
    dependencies.update(overrides)
    return dependencies


def _run_execute(
    data_dir: Path,
    *,
    items: list[dict[str, object]],
    dependencies: dict[str, object] | None = None,
) -> dict[str, object]:
    return execute_mode.run_execute_mode(
        approved_execute({"items": items}),
        data_dir=data_dir,
        index_path=data_dir / "final-location-index.json",
        dependencies=dependencies or _execute_dependencies(),
    )


def _reconcile_fixture(data_dir: Path, message_id: str = "consumed@example.test") -> None:
    (data_dir / "final-location-index.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "items": {
                    message_id: {
                        "message_id": message_id,
                        "backend": "himalaya",
                        "final_folder": "INBOX",
                        "envelope_id": "7",
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    (data_dir / "action-log.jsonl").write_text(
        json.dumps(
            {
                "timestamp": "2026-12-02T00:00:00Z",
                "message_id": message_id,
                "action": {"type": "keep_in_folder", "target_folder": "INBOX"},
            }
        )
        + "\n",
        encoding="utf-8",
    )
    (data_dir / "batch-recovery-journal.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "runs": {
                    "run-171": {
                        "run_id": "run-171",
                        "mode": "execute",
                        "status": "partial",
                        "updated_at": "2026-12-02T00:00:00Z",
                        "items": {
                            message_id: {
                                "message_id": message_id,
                                "envelope_id": "7",
                                "source_folder": "INBOX",
                                "final_folder": "INBOX",
                                "subject": "Pilot",
                                "from": "Pilot <pilot@example.test>",
                                "date": "2026-09-07",
                                "action": {
                                    "type": "keep_in_folder",
                                    "target_folder": "INBOX",
                                },
                                "decision": {},
                                "phase": "complete",
                            }
                        },
                    }
                },
            }
        ),
        encoding="utf-8",
    )


class StaleInspectedCacheFilterTests(unittest.TestCase):
    """Acceptance criterion 1: only still-valid cache candidates may be reused."""

    def test_cached_entries_present_in_final_index_are_filtered_before_reuse(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            data_dir = _data_dir(temporary)
            _write_cache(
                data_dir,
                [
                    _cached_email(STALE_ENVELOPE, "moved@example.test"),
                    _cached_email("10080", "live@example.test"),
                ],
            )
            _write_index(data_dir, ["moved@example.test"])
            fetch = Mock(return_value=([], 0))

            result = _run_draft(
                data_dir,
                reader=_full_read_succeeds,
                fetch=fetch,
                count=2,
            )

            fetch.assert_not_called()
            self.assertEqual(["10080"], _manifest_envelope_ids(result))

    def test_cache_with_only_indexed_entries_triggers_fresh_inbox_listing(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            data_dir = _data_dir(temporary)
            _write_cache(data_dir, [_cached_email(STALE_ENVELOPE, "moved@example.test")])
            _write_index(data_dir, ["moved@example.test"])
            fetch = Mock(return_value=([_fresh_email()], 0))

            result = _run_draft(
                data_dir,
                reader=_full_read_succeeds,
                fetch=fetch,
                count=1,
            )

            fetch.assert_called_once()
            self.assertEqual([FRESH_ENVELOPE], _manifest_envelope_ids(result))

    def test_cache_is_not_reused_for_non_default_order(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            data_dir = _data_dir(temporary)
            _write_cache(data_dir, [_cached_email("10080", "live@example.test")])
            _write_index(data_dir, [])
            fetch = Mock(return_value=([_fresh_email()], 0))

            result = _run_draft(
                data_dir,
                reader=_full_read_succeeds,
                fetch=fetch,
                count=1,
                order="newest",
            )

            fetch.assert_called_once()
            self.assertEqual([FRESH_ENVELOPE], _manifest_envelope_ids(result))

    def test_cache_entry_without_message_id_alone_does_not_enable_reuse(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            data_dir = _data_dir(temporary)
            _write_cache(data_dir, [{"envelope_id": "10071", "is_known": False}])
            _write_index(data_dir, [])
            fetch = Mock(return_value=([_fresh_email()], 0))

            result = _run_draft(
                data_dir,
                reader=_full_read_succeeds,
                fetch=fetch,
                count=1,
            )

            fetch.assert_called_once()
            self.assertEqual([FRESH_ENVELOPE], _manifest_envelope_ids(result))

    def test_cache_is_bypassed_when_skip_known_is_false(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            data_dir = _data_dir(temporary)
            _write_cache(
                data_dir,
                [
                    _cached_email("10070", "known@example.test", is_known=True),
                    _cached_email("10071", "unknown@example.test", is_known=False),
                ],
            )
            _write_index(data_dir, [])
            fetch = Mock(return_value=([_fresh_email()], 0))

            result = _run_draft(
                data_dir,
                reader=_full_read_succeeds,
                fetch=fetch,
                count=2,
                skip_known=False,
            )

            fetch.assert_called_once()
            self.assertIs(False, fetch.call_args.kwargs["skip_known"])
            self.assertEqual([FRESH_ENVELOPE], _manifest_envelope_ids(result))

    def test_skip_known_true_still_reuses_a_valid_unknown_cache_entry(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            data_dir = _data_dir(temporary)
            _write_cache(
                data_dir,
                [
                    _cached_email("10070", "known@example.test", is_known=True),
                    _cached_email("10071", "unknown@example.test", is_known=False),
                ],
            )
            _write_index(data_dir, [])
            fetch = Mock()

            result = _run_draft(
                data_dir,
                reader=_full_read_succeeds,
                fetch=fetch,
                count=2,
                skip_known=True,
            )

            fetch.assert_not_called()
            self.assertEqual(["10071"], _manifest_envelope_ids(result))

    def test_cache_count_slice_selects_exactly_one_valid_candidate(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            data_dir = _data_dir(temporary)
            _write_cache(
                data_dir,
                [
                    _cached_email("10071", "first@example.test"),
                    _cached_email("10080", "second@example.test"),
                ],
            )
            _write_index(data_dir, [])
            fetch = Mock()

            result = _run_draft(
                data_dir,
                reader=_full_read_succeeds,
                fetch=fetch,
                count=1,
            )

            fetch.assert_not_called()
            self.assertEqual(["10071"], _manifest_envelope_ids(result))
            self.assertEqual(1, result["total_drafted"])
            self.assertEqual(1, result["candidate_count"])
            self.assertEqual(1, result["expected_count"])
            self.assertIs(False, result["allow_fewer"])


class FailedReadFailClosedTests(unittest.TestCase):
    """Acceptance criteria 2 and 3: a failed read is never a completed draft."""

    def test_failed_read_of_cached_envelope_discards_cache_and_rescans(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            data_dir = _data_dir(temporary)
            cache = _write_cache(data_dir, [_cached_email()])
            _write_index(data_dir, [])
            fetch = Mock(return_value=([_fresh_email()], 0))

            def reader(envelope_id: object, *args: object, **kwargs: object) -> dict[str, object]:
                if str(envelope_id) == STALE_ENVELOPE:
                    return _full_read_fails(envelope_id)
                return _full_read_succeeds(envelope_id, *args, **kwargs)

            result = _run_draft(data_dir, reader=reader, fetch=fetch, count=1)

            fetch.assert_called_once()
            self.assertTrue(result["ok"])
            self.assertEqual([FRESH_ENVELOPE], _manifest_envelope_ids(result))
            self.assertNotIn(STALE_MESSAGE_ID, _cached_message_ids(cache))

    def test_mixed_failed_and_ok_cache_is_discarded_with_one_fresh_scan(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            data_dir = _data_dir(temporary)
            cache = _write_cache(
                data_dir,
                [
                    _cached_email("10071", "failed@example.test"),
                    _cached_email("10080", "ok@example.test"),
                ],
            )
            _write_index(data_dir, [])
            fetch = Mock(return_value=([_fresh_email()], 0))

            def reader(envelope_id: object, *args: object, **kwargs: object) -> dict[str, object]:
                if str(envelope_id) == "10071":
                    return _full_read_fails(envelope_id)
                return _full_read_succeeds(envelope_id, *args, **kwargs)

            result = _run_draft(
                data_dir,
                reader=reader,
                fetch=fetch,
                count=2,
            )

            fetch.assert_called_once()
            self.assertTrue(result["ok"])
            self.assertEqual([FRESH_ENVELOPE], _manifest_envelope_ids(result))
            self.assertEqual([], _cached_message_ids(cache))

    def test_unclean_rescan_after_failed_cached_read_is_not_completed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            data_dir = _data_dir(temporary)
            cache = _write_cache(data_dir, [_cached_email()])
            _write_index(data_dir, [])
            fetch = Mock(return_value=([_fresh_email()], 0))

            result = _run_draft(
                data_dir,
                reader=_full_read_fails,
                fetch=fetch,
                count=1,
            )

            self.assertFalse(result["ok"])
            self.assertNotEqual("completed", result["status"])
            envelope = runner._result_envelope(dict(result), "draft")
            self.assertFalse(envelope["success"])
            self.assertNotEqual("Completed", envelope["state"])
            fetch.assert_called_once()
            self.assertNotIn(STALE_MESSAGE_ID, _cached_message_ids(cache))
            manifest = json.loads(
                (data_dir / "batch-manifest.json").read_text(encoding="utf-8")
            )
            self.assertEqual([FRESH_ENVELOPE], [item["envelope_id"] for item in manifest["items"]])
            self.assertEqual(
                "failed",
                manifest["items"][0]["decision"]["read_escalation"]["status"],
            )

    def test_failed_read_on_fresh_scan_is_not_reported_completed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            data_dir = _data_dir(temporary)
            fetch = Mock(return_value=([_fresh_email()], 0))

            result = _run_draft(
                data_dir,
                reader=_full_read_fails,
                fetch=fetch,
                count=1,
            )

            fetch.assert_called_once()
            self.assertFalse(result["ok"])
            self.assertNotEqual("completed", result["status"])
            envelope = runner._result_envelope(dict(result), "draft")
            self.assertFalse(envelope["success"])
            self.assertNotEqual("Completed", envelope["state"])
            manifest_path = data_dir / "batch-manifest.json"
            self.assertTrue(manifest_path.is_file())
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            self.assertEqual([FRESH_ENVELOPE], [item["envelope_id"] for item in manifest["items"]])
            self.assertEqual(
                "failed",
                manifest["items"][0]["decision"]["read_escalation"]["status"],
            )


class ConsumedInspectedCacheTests(unittest.TestCase):
    """Acceptance criterion 4 (Option B item-set binding)."""

    def test_successful_execute_preserves_a_foreign_inspected_cache(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            data_dir = _data_dir(temporary)
            foreign_cache = {
                "emails": [
                    {
                        "envelope_id": "999",
                        "folder": "INBOX",
                        "message_id": "foreign@example.test",
                        "is_known": False,
                    }
                ]
            }
            cache = data_dir / "batch-inspected.json"
            cache.write_text(json.dumps(foreign_cache), encoding="utf-8")
            before = cache.read_bytes()

            result = _run_execute(data_dir, items=[_execute_item()])

            self.assertTrue(result["ok"])
            self.assertTrue(cache.exists())
            self.assertEqual(before, cache.read_bytes())

    def test_successful_execute_removes_consumed_entries_and_keeps_foreign_and_idless(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            data_dir = _data_dir(temporary)
            cache = _write_cache(
                data_dir,
                [
                    _cached_email("7", "Case@Example.test"),
                    _cached_email("999", "foreign@example.test"),
                    {"envelope_id": "998", "is_known": False},
                ],
            )

            result = _run_execute(data_dir, items=[_execute_item()])

            self.assertTrue(result["ok"])
            remaining = json.loads(cache.read_text(encoding="utf-8"))["emails"]
            self.assertEqual(2, len(remaining))
            self.assertEqual("foreign@example.test", remaining[0].get("message_id"))
            self.assertNotIn("message_id", remaining[1])
            self.assertFalse(
                any(
                    str(email.get("message_id", "")).lower() == "case@example.test"
                    for email in remaining
                )
            )

    def test_successful_execute_deletes_cache_when_only_consumed_entries_remain(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            data_dir = _data_dir(temporary)
            cache = _write_cache(data_dir, [_cached_email("7", "case@example.test")])

            result = _run_execute(data_dir, items=[_execute_item()])

            self.assertTrue(result["ok"])
            self.assertFalse(cache.exists())

    def test_partial_execute_does_not_touch_inspected_cache(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            data_dir = _data_dir(temporary)
            cache = _write_cache(
                data_dir,
                [
                    _cached_email("7", "case@example.test"),
                    _cached_email("999", "foreign@example.test"),
                ],
            )
            before = cache.read_bytes()

            def run_mail(command, **_kwargs):
                if command[1] == "delete":
                    raise RuntimeError("delete denied")
                return "ok"

            result = _run_execute(
                data_dir,
                items=[_execute_item()],
                dependencies=_execute_dependencies(run_himalaya=Mock(side_effect=run_mail)),
            )

            self.assertFalse(result["ok"])
            self.assertEqual("partial", result["status"])
            self.assertEqual(before, cache.read_bytes())

    def test_aborted_execute_does_not_touch_inspected_cache(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            data_dir = _data_dir(temporary)
            cache = _write_cache(data_dir, [_cached_email("7", "case@example.test")])
            before = cache.read_bytes()

            def abort_after_copy(phase, _item):
                if phase == "after_copy":
                    raise TimeoutError("interrupted")

            result = _run_execute(
                data_dir,
                items=[_execute_item()],
                dependencies=_execute_dependencies(fault_inject=abort_after_copy),
            )

            self.assertFalse(result["ok"])
            self.assertEqual("aborted", result["status"])
            self.assertEqual(before, cache.read_bytes())

    def test_cleanup_error_does_not_fail_execute(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            data_dir = _data_dir(temporary)
            cache = _write_cache(
                data_dir,
                [
                    _cached_email("7", "case@example.test"),
                    _cached_email("999", "foreign@example.test"),
                ],
            )
            before = cache.read_bytes()

            with patch.object(
                inspected_cache, "atomic_write_json", side_effect=OSError("disk full")
            ):
                result = _run_execute(data_dir, items=[_execute_item()])

            self.assertTrue(result["ok"])
            self.assertEqual(before, cache.read_bytes())

    def test_successful_reconcile_prunes_consumed_cache_entries(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            data_dir = _data_dir(temporary)
            _reconcile_fixture(data_dir)
            index_before = (data_dir / "final-location-index.json").read_bytes()
            log_before = (data_dir / "action-log.jsonl").read_bytes()
            cache = _write_cache(
                data_dir,
                [
                    _cached_email("7", "consumed@example.test"),
                    _cached_email("999", "foreign@example.test"),
                ],
            )

            with patch.object(
                reconcile_mode, "verify_in_target_folder", Mock()
            ) as verify_folder:
                result = reconcile_mode.run_reconcile_mode(
                    {"check_folders": False}, data_dir=data_dir
                )

            verify_folder.assert_not_called()
            self.assertTrue(result["ok"])
            self.assertEqual("completed", result["status"])
            self.assertIs(True, result["read_only"])
            self.assertEqual(
                "Recovery report is read-only for the mailbox; consumed "
                "inspection-cache entries were pruned.",
                result["message"],
            )
            self.assertEqual(
                index_before, (data_dir / "final-location-index.json").read_bytes()
            )
            self.assertEqual(log_before, (data_dir / "action-log.jsonl").read_bytes())
            remaining = json.loads(cache.read_text(encoding="utf-8"))["emails"]
            self.assertEqual(["foreign@example.test"], [email["message_id"] for email in remaining])

    def test_reconcile_with_review_required_does_not_touch_cache(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            data_dir = _data_dir(temporary)
            _reconcile_fixture(data_dir)
            (data_dir / "final-location-index.json").write_text(
                json.dumps({"schema_version": 1, "items": {}}), encoding="utf-8"
            )
            cache = _write_cache(data_dir, [_cached_email("7", "consumed@example.test")])
            before = cache.read_bytes()

            result = reconcile_mode.run_reconcile_mode(
                {"check_folders": False}, data_dir=data_dir
            )

            self.assertFalse(result["ok"])
            self.assertEqual("recovery_required", result["status"])
            self.assertEqual(before, cache.read_bytes())


if __name__ == "__main__":
    unittest.main()

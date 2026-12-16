"""Reconcile CLI contracts: lifecycle close, dry-run, lock guard, v1, drift."""
from __future__ import annotations

import copy
import json
import unittest

from task_desk_test_support import (
    ACTION_A,
    ACTION_B,
    ACTION_C,
    EVIDENCE_REF,
    NOW_DEFAULT,
    RFC3339_Z,
    SOURCE_EMAIL,
    TaskDeskTestCase,
    assert_rejected,
    cache_document,
    created_entry,
    legacy_created_register,
    legacy_queue_register,
    queue_entry,
    todoist_task,
    v2_created,
    v2_queue,
)

ACTION_D = "7b1e6f40-2c3d-4e5a-9f01-6a8b2c4d0e11"


class ReconcileCliTests(TaskDeskTestCase):
    def test_closes_absent_tasks_preserves_fields_and_effective_open_status(self):
        entries = [
            created_entry(
                action_id=ACTION_A,
                source=SOURCE_EMAIL,
                external_ref={"adapter": "todoist", "task_id": "task-gone-1"},
                context={"kind": "project", "id": "project-alpha"},
            ),
            created_entry(
                action_id=ACTION_B,
                source={"type": "meeting", "id": "meeting-1"},
                title="Synthetic live meeting task",
                external_ref={"adapter": "todoist", "task_id": "task-live"},
                status="open",
            ),
            created_entry(
                action_id=ACTION_C,
                source={"type": "event", "id": "event-1"},
                title="Synthetic already closed task",
                external_ref={"adapter": "todoist", "task_id": "task-gone-2"},
                status="closed",
                closed_at="2026-11-01T09:00:00Z",
            ),
            created_entry(
                action_id=ACTION_D,
                source={"type": "chat", "id": "chat-1"},
                title="Synthetic explicit open task",
                external_ref={"adapter": "todoist", "task_id": "task-gone-3"},
                status="open",
            ),
        ]
        ws, cache = self.prepare_reconcile_workspace(
            created_entries=entries,
            cache=cache_document(tasks=[todoist_task("task-live", content="Synthetic live task")]),
        )
        queue_before = ws.read_bytes("memory/evidence/todos/review-queue.json")
        original_by_id = {entry["action_id"]: copy.deepcopy(entry) for entry in entries}
        rc, envelope = self.reconcile_run(ws, cache=cache)
        self.assertEqual(0, rc, envelope)
        created_doc = ws.read_json("memory/evidence/todos/created-tasks.json")
        self.assertRegex(created_doc["updated_at"], RFC3339_Z)
        after_by_id = {entry["action_id"]: entry for entry in created_doc["entries"]}
        self.assertEqual(set(original_by_id), set(after_by_id))
        self.assertEqual(queue_before, ws.read_bytes("memory/evidence/todos/review-queue.json"))

        for action_id in (ACTION_A, ACTION_D):
            before = original_by_id[action_id]
            after = after_by_id[action_id]
            self.assertEqual("closed", after["status"])
            self.assertRegex(after["closed_at"], RFC3339_Z)
            self.assertRegex(after.get("updated_at", ""), RFC3339_Z)
            for field in (
                "action_id",
                "source",
                "action_ref",
                "created_at",
                "title",
                "evidence_ref",
                "external_ref",
            ):
                self.assertEqual(before.get(field), after.get(field), (action_id, field))
            self.assertEqual(before.get("context"), after.get("context"))
        self.assertEqual(original_by_id[ACTION_B], after_by_id[ACTION_B])
        self.assertEqual(original_by_id[ACTION_C], after_by_id[ACTION_C])

    def test_no_changes_needs_no_lock_and_writes_nothing(self):
        entries = [
            created_entry(
                action_id=ACTION_A,
                external_ref={"adapter": "todoist", "task_id": "task-live"},
                status="open",
            )
        ]
        ws, cache = self.prepare_reconcile_workspace(
            created_entries=entries,
            lock=False,
            cache=cache_document(tasks=[todoist_task("task-live")]),
        )
        snapshot = ws.snapshot()
        rc, envelope = self.reconcile_run(ws, cache=cache)
        self.assertEqual(0, rc, envelope)
        self.assertTrue(envelope["success"])
        self.assertEqual(snapshot, ws.snapshot())

    def test_write_requires_owned_lock_and_foreign_lease_is_denied(self):
        entries = [created_entry(action_id=ACTION_A, external_ref={"adapter": "todoist", "task_id": "task-gone"})]
        ws, cache = self.prepare_reconcile_workspace(created_entries=entries, lock=False)
        snapshot = ws.snapshot()
        rc, envelope = self.reconcile_run(ws, cache=cache)
        assert_rejected(self, rc, envelope)
        self.assertEqual(snapshot, ws.snapshot())

        foreign_ws, foreign_cache = self.prepare_reconcile_workspace(
            self.make_workspace("foreign"), created_entries=entries, lock=True, lease="lease-owner"
        )
        foreign_snapshot = foreign_ws.snapshot()
        rc, envelope = self.reconcile_run(foreign_ws, cache=foreign_cache, lease="intruder")
        assert_rejected(self, rc, envelope)
        self.assertEqual(foreign_snapshot, foreign_ws.snapshot())

    def test_dry_run_plans_closures_without_write_or_lock(self):
        entries = [
            created_entry(
                action_id=ACTION_A,
                external_ref={"adapter": "todoist", "task_id": "task-gone-dry"},
            )
        ]
        ws, cache = self.prepare_reconcile_workspace(created_entries=entries, lock=False)
        snapshot = ws.snapshot()
        rc, envelope = self.reconcile_run(ws, cache=cache, dry_run=True)
        self.assertEqual(0, rc, envelope)
        self.assertTrue(envelope["success"])
        self.assertEqual(snapshot, ws.snapshot())
        self.assertFalse(ws.exists(".agents/session.lock"))
        data_text = json.dumps(envelope["data"])
        self.assertTrue(
            ACTION_A in data_text or "task-gone-dry" in data_text,
            "dry-run must report planned closed ids",
        )
        self.assertIn("closed", data_text.lower())

    def test_v1_legacy_is_read_only_without_byte_rewrite(self):
        ws = self.make_workspace("reconcile-v1")
        ws.seed_reconcile_routing()
        ws.seed_evidence()
        ws.write_json("memory/evidence/todos/created-tasks.json", legacy_created_register())
        ws.write_json("memory/evidence/todos/review-queue.json", legacy_queue_register())
        cache = ws.write_fixture_json("cache.json", cache_document(tasks=[]))
        snapshot = ws.snapshot()
        rc, envelope = self.reconcile_run(ws, cache=cache)
        self.assertEqual(0, rc, envelope)
        self.assertTrue(envelope["success"])
        self.assertIn("legacy_read_only", json.dumps(envelope).lower())
        self.assertEqual(snapshot, ws.snapshot())

    def test_missing_register_is_reported_without_creation(self):
        ws = self.make_workspace("reconcile-missing")
        ws.seed_reconcile_routing()
        cache = ws.write_fixture_json("cache.json", cache_document(tasks=[]))
        snapshot = ws.snapshot()
        rc, envelope = self.reconcile_run(ws, cache=cache)
        self.assertEqual(0, rc, envelope)
        self.assertIn("missing", json.dumps(envelope).lower())
        self.assertFalse(ws.exists("memory/evidence/todos/created-tasks.json"))
        self.assertFalse(ws.exists("memory/evidence/todos/review-queue.json"))
        self.assertEqual(snapshot, ws.snapshot())

    def test_malformed_and_unknown_version_fail_closed_preserving_bytes(self):
        valid_queue = json.dumps(v2_queue()).encode("utf-8")
        valid_created = json.dumps(v2_created()).encode("utf-8")
        cases = [
            ("malformed-created", valid_queue, b"{broken"),
            (
                "unknown-created",
                valid_queue,
                json.dumps({"version": 3, "updated_at": NOW_DEFAULT, "entries": []}).encode("utf-8"),
            ),
            ("malformed-queue", b"{broken", valid_created),
            (
                "unknown-queue",
                json.dumps({"version": 3, "updated_at": NOW_DEFAULT, "entries": []}).encode("utf-8"),
                valid_created,
            ),
        ]
        for label, queue_bytes, created_bytes in cases:
            with self.subTest(case=label):
                ws = self.make_workspace(f"reconcile-{label}")
                ws.seed_reconcile_routing()
                ws.write_bytes("memory/evidence/todos/review-queue.json", queue_bytes)
                ws.write_bytes("memory/evidence/todos/created-tasks.json", created_bytes)
                cache = ws.write_fixture_json("cache.json", cache_document(tasks=[]))
                ws.acquire_lock("lease-1")
                rc, envelope = self.reconcile_run(ws, cache=cache)
                assert_rejected(self, rc, envelope)
                self.assertEqual(queue_bytes, ws.read_bytes("memory/evidence/todos/review-queue.json"))
                self.assertEqual(
                    created_bytes, ws.read_bytes("memory/evidence/todos/created-tasks.json")
                )

    def test_drift_reports_new_renamed_missing_and_never_rewrites_projects_json(self):
        local_projects = {
            "projects": [
                {
                    "id": "p-keep",
                    "name": "Alpha Old Name",
                    "sections": [
                        {"id": "s-rename", "name": "Section Old"},
                        {"id": "s-missing", "name": "Section Gone"},
                    ],
                },
                {"id": "p-missing", "name": "Project Gone", "sections": []},
            ]
        }
        cache_doc = cache_document(
            tasks=[],
            projects=[
                {"id": "p-keep", "name": "Alpha New Name"},
                {"id": "p-new", "name": "Beta"},
            ],
            sections=[
                {"id": "s-rename", "name": "Section New", "project_id": "p-keep"},
                {"id": "s-new", "name": "Section Fresh", "project_id": "p-keep"},
            ],
        )
        ws, cache = self.prepare_reconcile_workspace(
            self.make_workspace("drift"),
            local_projects=local_projects,
            cache=cache_doc,
            lock=False,
        )
        projects_before = ws.read_bytes("memory/references/todos/projects.json")
        rc, envelope = self.reconcile_run(ws, cache=cache, dry_run=True)
        self.assertEqual(0, rc, envelope)
        self.assertEqual(projects_before, ws.read_bytes("memory/references/todos/projects.json"))
        drift = envelope["data"]["drift"]
        projects = drift["projects"]
        sections = drift["sections"]
        new_projects = json.dumps(projects["new"])
        self.assertIn("p-new", new_projects)
        self.assertIn("Beta", new_projects)
        renamed_projects = json.dumps(projects["renamed"])
        self.assertIn("p-keep", renamed_projects)
        self.assertIn("Alpha Old Name", renamed_projects)
        self.assertIn("Alpha New Name", renamed_projects)
        missing_projects = json.dumps(projects["missing"])
        self.assertIn("p-missing", missing_projects)
        self.assertIn("Project Gone", missing_projects)
        new_sections = json.dumps(sections["new"])
        self.assertIn("s-new", new_sections)
        self.assertIn("Section Fresh", new_sections)
        renamed_sections = json.dumps(sections["renamed"])
        self.assertIn("s-rename", renamed_sections)
        self.assertIn("Section Old", renamed_sections)
        self.assertIn("Section New", renamed_sections)
        missing_sections = json.dumps(sections["missing"])
        self.assertIn("s-missing", missing_sections)
        self.assertIn("Section Gone", missing_sections)
        self.assertFalse(sections.get("unavailable", False))

    def test_drift_tolerates_project_id_and_section_id_aliases(self):
        local_projects = {
            "projects": [
                {
                    "project_id": "p-keep",
                    "name": "Alpha Old Name",
                    "sections": [{"section_id": "s-rename", "name": "Section Old"}],
                }
            ]
        }
        cache_doc = cache_document(
            tasks=[],
            projects=[{"id": "p-keep", "name": "Alpha New Name"}],
            sections=[{"id": "s-rename", "name": "Section New", "project_id": "p-keep"}],
        )
        ws, cache = self.prepare_reconcile_workspace(
            self.make_workspace("drift-alias"),
            local_projects=local_projects,
            cache=cache_doc,
            lock=False,
        )
        rc, envelope = self.reconcile_run(ws, cache=cache, dry_run=True)
        self.assertEqual(0, rc, envelope)
        drift = envelope["data"]["drift"]
        renamed_projects = json.dumps(drift["projects"]["renamed"])
        self.assertIn("p-keep", renamed_projects)
        self.assertIn("Alpha Old Name", renamed_projects)
        self.assertIn("Alpha New Name", renamed_projects)
        renamed_sections = json.dumps(drift["sections"]["renamed"])
        self.assertIn("s-rename", renamed_sections)
        self.assertIn("Section Old", renamed_sections)
        self.assertIn("Section New", renamed_sections)

    def test_missing_sections_or_projects_snapshot_reports_explicit_unavailable(self):
        local_projects = {
            "projects": [
                {
                    "id": "p-keep",
                    "name": "Alpha Old Name",
                    "sections": [{"id": "s-keep", "name": "Section Keep"}],
                }
            ]
        }
        ws = self.make_workspace("drift-no-sections")
        ws.seed_reconcile_routing(local_projects)
        ws.write_json("memory/evidence/todos/created-tasks.json", v2_created())
        ws.write_json("memory/evidence/todos/review-queue.json", v2_queue())
        cache = ws.write_fixture_json(
            "cache.json",
            cache_document(
                tasks=[],
                projects=[{"id": "p-keep", "name": "Alpha New Name"}],
            ),
        )
        rc, envelope = self.reconcile_run(ws, cache=cache, dry_run=True)
        self.assertEqual(0, rc, envelope)
        sections = envelope["data"]["drift"]["sections"]
        self.assertIn("unavailable", json.dumps(sections).lower())
        self.assertNotIn("s-keep", json.dumps(sections.get("missing", [])))

        no_projects_ws = self.make_workspace("drift-no-projects")
        no_projects_ws.seed_reconcile_routing(local_projects)
        no_projects_ws.write_json("memory/evidence/todos/created-tasks.json", v2_created())
        no_projects_ws.write_json("memory/evidence/todos/review-queue.json", v2_queue())
        no_projects_cache = no_projects_ws.write_fixture_json(
            "cache.json", cache_document(tasks=[])
        )
        rc, envelope = self.reconcile_run(
            no_projects_ws, cache=no_projects_cache, dry_run=True
        )
        self.assertEqual(0, rc, envelope)
        projects = envelope["data"]["drift"]["projects"]
        self.assertIn("unavailable", json.dumps(projects).lower())
        self.assertNotIn("p-keep", json.dumps(projects.get("missing", [])))

    def test_cache_without_tasks_array_fails_closed_preserving_bytes(self):
        entries = [
            created_entry(
                action_id=ACTION_A,
                external_ref={"adapter": "todoist", "task_id": "task-gone"},
            )
        ]
        ws, _ = self.prepare_reconcile_workspace(
            self.make_workspace("reconcile-cache-no-tasks"),
            created_entries=entries,
            lock=True,
        )
        created_before = ws.read_bytes("memory/evidence/todos/created-tasks.json")
        queue_before = ws.read_bytes("memory/evidence/todos/review-queue.json")
        for index, document in enumerate(
            ({}, {"projects": []}, {"sections": []}, {"tasks": "not-a-list"}, {"tasks": None})
        ):
            with self.subTest(cache=document):
                cache = ws.write_fixture_json(f"cache-no-tasks-{index}.json", document)
                snapshot = ws.snapshot()
                rc, envelope = self.reconcile_run(ws, cache=cache)
                assert_rejected(self, rc, envelope)
                self.assertEqual(
                    created_before,
                    ws.read_bytes("memory/evidence/todos/created-tasks.json"),
                )
                self.assertEqual(
                    queue_before,
                    ws.read_bytes("memory/evidence/todos/review-queue.json"),
                )
                self.assertEqual(snapshot, ws.snapshot())
                self.assertIn("tasks", json.dumps(envelope).lower())

    def test_live_adapter_failure_and_malformed_cache_fail_closed_without_writes(self):
        entries = [created_entry(action_id=ACTION_A, external_ref={"adapter": "todoist", "task_id": "task-gone"})]
        matching_queue = v2_queue(
            [
                queue_entry(
                    action_id=ACTION_A,
                    source=SOURCE_EMAIL,
                    status="dispatched",
                    external_ref={"adapter": "todoist", "task_id": "task-gone"},
                )
            ]
        )
        ws = self.make_workspace("reconcile-live")
        ws.seed_reconcile_routing()
        ws.seed_evidence()
        ws.write_json("memory/evidence/todos/created-tasks.json", v2_created(entries))
        ws.write_json("memory/evidence/todos/review-queue.json", matching_queue)
        ws.acquire_lock("lease-1")
        created_before = ws.read_bytes("memory/evidence/todos/created-tasks.json")
        fake = ws.make_todoist({"list_tasks": {"exit_code": 6}})
        rc, envelope = self.reconcile_run(ws, fake=fake)
        assert_rejected(self, rc, envelope)
        self.assertEqual(1, fake.call_count("list_tasks"))
        argv = fake.calls("list_tasks")[0]["argv"]
        self.assertIn("--all", argv)
        self.assertIn("--compact", argv)
        self.assertEqual(created_before, ws.read_bytes("memory/evidence/todos/created-tasks.json"))

        malformed_ws = self.make_workspace("reconcile-bad-cache")
        malformed_ws.seed_reconcile_routing()
        malformed_ws.seed_evidence()
        malformed_ws.write_json("memory/evidence/todos/created-tasks.json", v2_created(entries))
        malformed_ws.write_json(
            "memory/evidence/todos/review-queue.json", matching_queue
        )
        malformed_ws.acquire_lock("lease-1")
        malformed_cache = malformed_ws.write_fixture_text("bad-cache.json", "{not json")
        malformed_before = malformed_ws.read_bytes("memory/evidence/todos/created-tasks.json")
        rc, envelope = self.reconcile_run(malformed_ws, cache=malformed_cache)
        assert_rejected(self, rc, envelope)
        self.assertEqual(
            malformed_before, malformed_ws.read_bytes("memory/evidence/todos/created-tasks.json")
        )


if __name__ == "__main__":
    unittest.main()

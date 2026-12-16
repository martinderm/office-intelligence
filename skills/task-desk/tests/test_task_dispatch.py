"""Dispatch CLI contracts: lock guard, attribution, lifecycle, dedupe, failures."""
from __future__ import annotations

import json
import unittest

from task_desk_test_support import (
    ACTION_A,
    ACTION_C,
    EVIDENCE_REF,
    RFC3339_Z,
    SOURCE_EMAIL,
    TITLE,
    UUID4_LOWER,
    TaskDeskTestCase,
    action_ref,
    assert_rejected,
    created_entry,
    decision,
    option_value,
    has_option,
    queue_entry,
    v2_created,
    v2_queue,
)


QUEUE_KEYS = {
    "action_id",
    "source",
    "action_ref",
    "admitted_at",
    "status",
    "title",
    "evidence_ref",
    "routing",
    "context",
    "external_ref",
    "reason",
    "outcome",
    "updated_at",
}
CREATED_KEYS = {
    "action_id",
    "source",
    "action_ref",
    "created_at",
    "title",
    "evidence_ref",
    "external_ref",
    "context",
    "updated_at",
    "status",
    "closed_at",
}


class DispatchCliTests(TaskDeskTestCase):
    def test_requires_owned_lock_no_mutation_without_lock(self):
        fake = self.prepare_dispatch_workspace(lock=False)
        record = self.decision_file(self.ws, decision())
        snapshot = self.ws.snapshot()
        rc, envelope = self.dispatch_run(self.ws, record, fake)
        assert_rejected(self, rc, envelope)
        self.assertEqual(0, fake.call_count("create_task"))
        self.assertEqual(snapshot, self.ws.snapshot())

    def test_foreign_lease_lock_denied_no_mutation(self):
        fake = self.prepare_dispatch_workspace(lease="lease-owner")
        record = self.decision_file(self.ws, decision())
        snapshot = self.ws.snapshot()
        rc, envelope = self.dispatch_run(self.ws, record, fake, lease="other-lease")
        assert_rejected(self, rc, envelope)
        self.assertEqual(0, fake.call_count("create_task"))
        self.assertEqual(snapshot, self.ws.snapshot())

    def test_success_persists_awaiting_before_adapter_then_dispatched_and_created(self):
        queue_path = self.ws.path("memory/evidence/todos/review-queue.json")
        created_path = self.ws.path("memory/evidence/todos/created-tasks.json")
        behavior = {
            "observe": [str(queue_path), str(created_path)],
            "create_task": {"task_id": "task-obs-42"},
        }
        fake = self.prepare_dispatch_workspace(behavior=behavior)
        record = self.decision_file(self.ws, decision())
        rc, envelope = self.dispatch_run(self.ws, record, fake)
        self.assertEqual(0, rc, envelope)
        self.assertTrue(envelope["success"])
        self.assertEqual(1, fake.call_count("create_task"))
        observed = fake.calls("create_task")[0]["observed"]
        observed_queue = json.loads(observed[str(queue_path)])
        self.assertEqual(1, len(observed_queue["entries"]))
        self.assertEqual("awaiting_dispatch", observed_queue["entries"][0]["status"])
        observed_created = json.loads(observed[str(created_path)])
        self.assertEqual([], observed_created["entries"])

        queue_doc = self.ws.read_json("memory/evidence/todos/review-queue.json")
        created_doc = self.ws.read_json("memory/evidence/todos/created-tasks.json")
        self.assertEqual(1, len(queue_doc["entries"]))
        self.assertEqual(1, len(created_doc["entries"]))
        queue_item = queue_doc["entries"][0]
        created_item = created_doc["entries"][0]
        self.assertEqual("dispatched", queue_item["status"])
        self.assertTrue(set(queue_item) <= QUEUE_KEYS, set(queue_item))
        self.assertTrue(set(created_item) <= CREATED_KEYS, set(created_item))
        self.assertRegex(queue_item["action_id"], UUID4_LOWER)
        self.assertEqual(queue_item["action_id"], created_item["action_id"])
        self.assertEqual(queue_item["source"], SOURCE_EMAIL)
        self.assertEqual(created_item["source"], SOURCE_EMAIL)
        self.assertEqual(queue_item["action_ref"], created_item["action_ref"])
        self.assertEqual(queue_item["action_ref"]["action_id"], queue_item["action_id"])
        self.assertEqual(queue_item["external_ref"], created_item["external_ref"])
        self.assertEqual("todoist", queue_item["external_ref"]["adapter"])
        self.assertEqual("task-obs-42", queue_item["external_ref"]["task_id"])
        self.assertIn(created_item.get("status"), (None, "open"))
        self.assertRegex(queue_item["admitted_at"], RFC3339_Z)
        self.assertRegex(created_item["created_at"], RFC3339_Z)
        self.assertRegex(queue_doc["updated_at"], RFC3339_Z)

    def test_attribution_exact_five_lines_and_email_normalization(self):
        behavior = {"create_task": {"task_id": "task-attr-1"}}
        fake = self.prepare_dispatch_workspace(behavior=behavior)
        record = decision(
            source={"type": "email", "id": "  <A1B2C3D4E5@Example.ORG> "},
            context_title="E-Mail Projekt-Alpha",
        )
        record_file = self.decision_file(self.ws, record)
        rc, envelope = self.dispatch_run(self.ws, record_file, fake)
        self.assertEqual(0, rc, envelope)
        queue_item = self.ws.read_json("memory/evidence/todos/review-queue.json")["entries"][0]
        action_id = queue_item["action_id"]
        self.assertEqual("a1b2c3d4e5@example.org", queue_item["source"]["id"])
        self.assertEqual(queue_item["source"], queue_item["action_ref"]["source"])
        argv = fake.calls("create_task")[0]["argv"]
        self.assertEqual(TITLE, option_value(argv, "--content"))
        description = option_value(argv, "--description")
        self.assertIsNotNone(description)
        lines = description.rstrip("\n").splitlines()
        self.assertEqual(5, len(lines))
        expected = [
            f"Aktion: {TITLE}",
            f"Quelle: {EVIDENCE_REF['anchor']} E-Mail Projekt-Alpha",
            "Trace-ID: a1b2c3d4e5@example.org",
            f"action_id: {action_id}",
            "source.type: email",
        ]
        self.assertEqual(expected, lines)

        no_context_ws = self.make_workspace("no-context-title")
        fake_two = self.prepare_dispatch_workspace(no_context_ws, behavior=behavior)
        record_two = self.decision_file(
            no_context_ws, decision(source={"type": "email", "id": "a1b2c3d4e5@example.org"})
        )
        rc, envelope = self.dispatch_run(no_context_ws, record_two, fake_two)
        self.assertEqual(0, rc, envelope)
        argv_two = fake_two.calls("create_task")[0]["argv"]
        lines_two = option_value(argv_two, "--description").rstrip("\n").splitlines()
        self.assertEqual(5, len(lines_two))
        self.assertEqual(f"Quelle: {EVIDENCE_REF['anchor']}", lines_two[1])

    def test_non_email_source_ids_are_trimmed_but_not_mail_normalized(self):
        cases = [
            ("meeting", "  FireFlies_ABC-123  ", "FireFlies_ABC-123"),
            ("event", " EUCEN-2026 ", "EUCEN-2026"),
            ("chat", " Room-7/Chat ", "Room-7/Chat"),
        ]
        for source_type, raw_id, expected_id in cases:
            with self.subTest(source_type=source_type):
                ws = self.make_workspace(f"source-{source_type}")
                fake = self.prepare_dispatch_workspace(ws)
                record = decision(source={"type": source_type, "id": raw_id})
                record_file = self.decision_file(ws, record)
                rc, envelope = self.dispatch_run(ws, record_file, fake)
                self.assertEqual(0, rc, envelope)
                queue_item = ws.read_json("memory/evidence/todos/review-queue.json")["entries"][0]
                self.assertEqual(expected_id, queue_item["source"]["id"])
                self.assertEqual(source_type, queue_item["source"]["type"])
                argv = fake.calls("create_task")[0]["argv"]
                lines = option_value(argv, "--description").rstrip("\n").splitlines()
                self.assertEqual(f"Trace-ID: {expected_id}", lines[2])
                self.assertEqual(f"source.type: {source_type}", lines[4])

    def test_priority_mapping_p1_p4_to_todoist_4_1(self):
        for priority, expected in (("p1", "4"), ("p2", "3"), ("p3", "2"), ("p4", "1")):
            with self.subTest(priority=priority):
                ws = self.make_workspace(f"priority-{priority}")
                fake = self.prepare_dispatch_workspace(ws)
                record_file = self.decision_file(ws, decision(priority=priority))
                rc, envelope = self.dispatch_run(ws, record_file, fake)
                self.assertEqual(0, rc, envelope)
                argv = fake.calls("create_task")[0]["argv"]
                self.assertTrue(has_option(argv, "--priority"))
                self.assertEqual(expected, option_value(argv, "--priority"))
                queue_item = ws.read_json("memory/evidence/todos/review-queue.json")["entries"][0]
                self.assertEqual(priority, queue_item["routing"]["priority"])

    def test_title_and_values_starting_with_dash_dispatch_with_option_equals_form(self):
        fake = self.prepare_dispatch_workspace()
        record = decision(
            title="-foo",
            project_id="-project-alpha",
            section_id="-section-1",
            due_string="-tomorrow",
            labels=["-ops", "follow-up"],
            context_title="-Kontext",
        )
        record_file = self.decision_file(self.ws, record)
        rc, envelope = self.dispatch_run(self.ws, record_file, fake)
        self.assertEqual(0, rc, envelope)
        self.assertTrue(envelope["success"])
        self.assertEqual(1, fake.call_count("create_task"))
        argv = fake.calls("create_task")[0]["argv"]
        self.assertIn("--content=-foo", argv)
        self.assertNotIn("--content", argv)
        self.assertEqual("-foo", option_value(argv, "--content"))
        description = option_value(argv, "--description")
        self.assertIsNotNone(description)
        lines = description.split("\n")
        self.assertEqual(5, len(lines))
        self.assertEqual("Aktion: -foo", lines[0])
        self.assertEqual("Quelle: mail_message_id:a1b2c3d4e5@example.org -Kontext", lines[1])
        self.assertEqual("-project-alpha", option_value(argv, "--project-id"))
        self.assertEqual("-section-1", option_value(argv, "--section-id"))
        self.assertEqual("-tomorrow", option_value(argv, "--due-string"))
        self.assertEqual("-ops,follow-up", option_value(argv, "--labels"))
        self.assertIn("--json", argv)
        queue_item = self.ws.read_json("memory/evidence/todos/review-queue.json")["entries"][0]
        created_item = self.ws.read_json("memory/evidence/todos/created-tasks.json")["entries"][0]
        self.assertEqual("dispatched", queue_item["status"])
        self.assertEqual("-foo", queue_item["title"])
        self.assertEqual("-foo", created_item["title"])

    def test_adapter_forwards_due_deadline_labels_and_context_title(self):
        fake = self.prepare_dispatch_workspace()
        record = decision(
            project_id="project-alpha",
            section_id="section-1",
            priority="p2",
            due_date="2026-11-30",
            due_lang="de",
            deadline_date="2026-12-01",
            labels=["ops", "follow-up"],
            context={"kind": "project", "id": "project-alpha"},
            context_title="Projekt Alpha",
        )
        record_file = self.decision_file(self.ws, record)
        rc, envelope = self.dispatch_run(self.ws, record_file, fake)
        self.assertEqual(0, rc, envelope)
        argv = fake.calls("create_task")[0]["argv"]
        self.assertEqual("project-alpha", option_value(argv, "--project-id"))
        self.assertEqual("section-1", option_value(argv, "--section-id"))
        self.assertEqual("3", option_value(argv, "--priority"))
        self.assertEqual("2026-11-30", option_value(argv, "--due-date"))
        self.assertEqual("de", option_value(argv, "--due-lang"))
        self.assertEqual("2026-12-01", option_value(argv, "--deadline-date"))
        self.assertEqual("ops,follow-up", option_value(argv, "--labels"))
        self.assertFalse(has_option(argv, "--due-string"))
        queue_item = self.ws.read_json("memory/evidence/todos/review-queue.json")["entries"][0]
        created_item = self.ws.read_json("memory/evidence/todos/created-tasks.json")["entries"][0]
        self.assertEqual(
            {
                "project_id": "project-alpha",
                "section_id": "section-1",
                "priority": "p2",
                "due_date": "2026-11-30",
            },
            queue_item["routing"],
        )
        self.assertEqual({"kind": "project", "id": "project-alpha"}, queue_item["context"])
        for entry in (queue_item, created_item):
            for adapter_only in (
                "due_string",
                "due_lang",
                "deadline_date",
                "labels",
                "project_id",
                "section_id",
            ):
                self.assertNotIn(adapter_only, entry)
        lines = option_value(argv, "--description").rstrip("\n").splitlines()
        self.assertEqual(
            f"Quelle: {EVIDENCE_REF['anchor']} Projekt Alpha", lines[1]
        )

    def test_due_string_omits_routing_due_date_and_explicit_null_is_preserved(self):
        fake = self.prepare_dispatch_workspace()
        record_string = self.decision_file(
            self.ws, decision(due_string="tomorrow"), "due-string.json"
        )
        rc, envelope = self.dispatch_run(self.ws, record_string, fake)
        self.assertEqual(0, rc, envelope)
        argv = fake.calls("create_task")[0]["argv"]
        self.assertEqual("tomorrow", option_value(argv, "--due-string"))
        self.assertFalse(has_option(argv, "--due-date"))
        queue_item = self.ws.read_json("memory/evidence/todos/review-queue.json")["entries"][0]
        self.assertNotIn("due_date", queue_item.get("routing", {}))
        self.assertNotIn("due_string", queue_item)
        self.assertNotIn("due_string", self.ws.read_json("memory/evidence/todos/created-tasks.json")["entries"][0])

        null_ws = self.make_workspace("due-date-null")
        fake_two = self.prepare_dispatch_workspace(null_ws)
        record_null = self.decision_file(
            null_ws, decision(due_date=None), "due-null.json"
        )
        rc, envelope = self.dispatch_run(null_ws, record_null, fake_two)
        self.assertEqual(0, rc, envelope)
        argv_two = fake_two.calls("create_task")[0]["argv"]
        self.assertFalse(has_option(argv_two, "--due-date"))
        self.assertFalse(has_option(argv_two, "--due-string"))
        queue_two = null_ws.read_json("memory/evidence/todos/review-queue.json")["entries"][0]
        self.assertIn("due_date", queue_two["routing"])
        self.assertIsNone(queue_two["routing"]["due_date"])

    def test_idempotent_skip_for_terminal_dispatched_and_resolved_action_ref(self):
        cases = [
            ("dispatched", "task-term-1", {"status": "dispatched", "external_ref": {"adapter": "todoist", "task_id": "task-term-1"}}),
            (
                "resolved",
                "task-term-2",
                {
                    "status": "resolved",
                    "outcome": "created",
                    "external_ref": {"adapter": "todoist", "task_id": "task-term-2"},
                },
            ),
        ]
        for label, task_id, queue_overrides in cases:
            with self.subTest(status=label):
                ws = self.make_workspace(f"idempotent-{label}")
                fake = self.prepare_dispatch_workspace(ws)
                queue_item = queue_entry(
                    action_id=ACTION_A, source=SOURCE_EMAIL, **queue_overrides
                )
                created_item = created_entry(
                    action_id=ACTION_A,
                    source=SOURCE_EMAIL,
                    external_ref={"adapter": "todoist", "task_id": task_id},
                )
                ws.write_json(
                    "memory/evidence/todos/review-queue.json", v2_queue([queue_item])
                )
                ws.write_json(
                    "memory/evidence/todos/created-tasks.json", v2_created([created_item])
                )
                snapshot = ws.snapshot()
                record = decision(
                    action_ref=action_ref(ACTION_A, SOURCE_EMAIL)
                )
                record_file = self.decision_file(ws, record)
                rc, envelope = self.dispatch_run(ws, record_file, fake)
                self.assertEqual(0, rc, envelope)
                self.assertTrue(envelope["success"])
                self.assertIn("already_dispatched", json.dumps(envelope))
                self.assertEqual(0, fake.call_count("create_task"))
                self.assertEqual(snapshot, ws.snapshot())

    def test_action_ref_unknown_or_conflicting_fails_closed(self):
        fake = self.prepare_dispatch_workspace()
        snapshot = self.ws.snapshot()
        unknown_record = decision(
            action_ref=action_ref(ACTION_C, SOURCE_EMAIL)
        )
        unknown_file = self.decision_file(self.ws, unknown_record, "unknown-ref.json")
        rc, envelope = self.dispatch_run(self.ws, unknown_file, fake)
        assert_rejected(self, rc, envelope)
        self.assertEqual(0, fake.call_count("create_task"))
        self.assertEqual(snapshot, self.ws.snapshot())

        conflict_ws = self.make_workspace("ref-conflict")
        fake_two = self.prepare_dispatch_workspace(conflict_ws)
        conflict_ws.write_json(
            "memory/evidence/todos/review-queue.json",
            v2_queue([queue_entry(action_id=ACTION_A, source=SOURCE_EMAIL)]),
        )
        conflict_source = {"type": "email", "id": "different@example.org"}
        conflict_record = decision(
            source=conflict_source,
            action_ref=action_ref(ACTION_A, conflict_source),
        )
        conflict_file = self.decision_file(conflict_ws, conflict_record)
        conflict_snapshot = conflict_ws.snapshot()
        rc, envelope = self.dispatch_run(conflict_ws, conflict_file, fake_two)
        assert_rejected(self, rc, envelope)
        self.assertEqual(0, fake_two.call_count("create_task"))
        self.assertEqual(conflict_snapshot, conflict_ws.snapshot())

    def test_existing_source_without_action_ref_is_review_required_without_new_id(self):
        cases = [
            ("queue", "queue"),
            ("created", "created"),
        ]
        for label, register in cases:
            with self.subTest(register=register):
                ws = self.make_workspace(f"existing-{label}")
                fake = self.prepare_dispatch_workspace(ws)
                if register == "queue":
                    ws.write_json(
                        "memory/evidence/todos/review-queue.json",
                        v2_queue([queue_entry(action_id=ACTION_A, source=SOURCE_EMAIL)]),
                    )
                else:
                    ws.write_json(
                        "memory/evidence/todos/created-tasks.json",
                        v2_created([created_entry(action_id=ACTION_A, source=SOURCE_EMAIL)]),
                    )
                snapshot = ws.snapshot()
                record_file = self.decision_file(
                    ws, decision(source=SOURCE_EMAIL), "existing-source.json"
                )
                rc, envelope = self.dispatch_run(ws, record_file, fake)
                assert_rejected(self, rc, envelope)
                self.assertIn("review", json.dumps(envelope).lower())
                self.assertEqual(0, fake.call_count("create_task"))
                self.assertEqual(snapshot, ws.snapshot())
                queue_doc = ws.read_json("memory/evidence/todos/review-queue.json")
                self.assertLessEqual(len(queue_doc["entries"]), 1)

    def test_new_action_true_with_reason_creates_independent_action_id(self):
        ws = self.make_workspace("new-action")
        fake = self.prepare_dispatch_workspace(
            ws, behavior={"create_task": {"task_id": "task-second"}}
        )
        old_entry = queue_entry(action_id=ACTION_A, source=SOURCE_EMAIL)
        ws.write_json(
            "memory/evidence/todos/review-queue.json", v2_queue([old_entry])
        )
        reason = "Zweite unabhängige Aktion aus derselben Mail"
        record_file = self.decision_file(
            ws,
            decision(source=SOURCE_EMAIL, new_action=True, reason=reason),
        )
        rc, envelope = self.dispatch_run(ws, record_file, fake)
        self.assertEqual(0, rc, envelope)
        self.assertEqual(1, fake.call_count("create_task"))
        queue_entries = ws.read_json("memory/evidence/todos/review-queue.json")["entries"]
        self.assertEqual(2, len(queue_entries))
        self.assertEqual(old_entry["status"], queue_entries[0]["status"])
        self.assertEqual(ACTION_A, queue_entries[0]["action_id"])
        new_entries = [entry for entry in queue_entries if entry["action_id"] != ACTION_A]
        self.assertEqual(1, len(new_entries))
        new_entry = new_entries[0]
        self.assertRegex(new_entry["action_id"], UUID4_LOWER)
        self.assertEqual(reason, new_entry["reason"])
        self.assertEqual("dispatched", new_entry["status"])
        self.assertEqual(SOURCE_EMAIL, new_entry["source"])
        created_entries = ws.read_json("memory/evidence/todos/created-tasks.json")["entries"]
        self.assertEqual([new_entry["action_id"]], [e["action_id"] for e in created_entries])
        argv = fake.calls("create_task")[0]["argv"]
        lines = option_value(argv, "--description").rstrip("\n").splitlines()
        self.assertEqual(f"action_id: {new_entry['action_id']}", lines[3])

        failures = [
            ("missing_reason", {"new_action": True}),
            ("false_new_action", {"new_action": False}),
        ]
        for label, overrides in failures:
            with self.subTest(case=label):
                fail_ws = self.make_workspace(f"new-action-{label}")
                fail_fake = self.prepare_dispatch_workspace(fail_ws)
                fail_ws.write_json(
                    "memory/evidence/todos/review-queue.json",
                    v2_queue([queue_entry(action_id=ACTION_A, source=SOURCE_EMAIL)]),
                )
                snapshot = fail_ws.snapshot()
                fail_record = self.decision_file(
                    fail_ws, decision(source=SOURCE_EMAIL, **overrides)
                )
                rc, envelope = self.dispatch_run(fail_ws, fail_record, fail_fake)
                assert_rejected(self, rc, envelope)
                self.assertEqual(0, fail_fake.call_count("create_task"))
                self.assertEqual(snapshot, fail_ws.snapshot())

    def test_resume_awaiting_dispatch_marks_dispatch_unknown_without_retry(self):
        fake = self.prepare_dispatch_workspace()
        ws = self.ws
        ws.write_json(
            "memory/evidence/todos/review-queue.json",
            v2_queue([queue_entry(action_id=ACTION_A, source=SOURCE_EMAIL, status="awaiting_dispatch")]),
        )
        record = decision(
            source=SOURCE_EMAIL, action_ref=action_ref(ACTION_A, SOURCE_EMAIL)
        )
        record_file = self.decision_file(ws, record)
        rc, envelope = self.dispatch_run(ws, record_file, fake)
        assert_rejected(self, rc, envelope)
        self.assertEqual(0, fake.call_count("create_task"))
        queue_entry_after = ws.read_json("memory/evidence/todos/review-queue.json")["entries"][0]
        self.assertEqual("dispatch_unknown", queue_entry_after["status"])
        self.assertEqual(ACTION_A, queue_entry_after["action_id"])
        created_doc = ws.read_json("memory/evidence/todos/created-tasks.json")
        self.assertEqual([], created_doc["entries"])

        no_ref_ws = self.make_workspace("resume-no-ref")
        no_ref_fake = self.prepare_dispatch_workspace(no_ref_ws)
        no_ref_ws.write_json(
            "memory/evidence/todos/review-queue.json",
            v2_queue([queue_entry(action_id=ACTION_A, source=SOURCE_EMAIL, status="awaiting_dispatch")]),
        )
        no_ref_file = self.decision_file(no_ref_ws, decision(source=SOURCE_EMAIL))
        rc, envelope = self.dispatch_run(no_ref_ws, no_ref_file, no_ref_fake)
        assert_rejected(self, rc, envelope)
        self.assertEqual(0, no_ref_fake.call_count("create_task"))
        self.assertEqual(
            [], no_ref_ws.read_json("memory/evidence/todos/created-tasks.json")["entries"]
        )
        status = no_ref_ws.read_json("memory/evidence/todos/review-queue.json")["entries"][0]["status"]
        self.assertNotIn(status, {"dispatched", "resolved"})

    def test_dispatch_unknown_action_ref_fails_closed_review(self):
        fake = self.prepare_dispatch_workspace()
        self.ws.write_json(
            "memory/evidence/todos/review-queue.json",
            v2_queue(
                [queue_entry(action_id=ACTION_A, source=SOURCE_EMAIL, status="dispatch_unknown")]
            ),
        )
        snapshot = self.ws.snapshot()
        record_file = self.decision_file(
            self.ws,
            decision(source=SOURCE_EMAIL, action_ref=action_ref(ACTION_A, SOURCE_EMAIL)),
        )
        rc, envelope = self.dispatch_run(self.ws, record_file, fake)
        assert_rejected(self, rc, envelope)
        self.assertEqual(0, fake.call_count("create_task"))
        self.assertEqual(snapshot, self.ws.snapshot())

    def test_adapter_failure_modes_become_dispatch_unknown_without_retry(self):
        cases = [
            (
                "timeout",
                {"create_task": {"sleep": 5, "task_id": "task-late"}},
                ("--timeout-seconds", "1"),
            ),
            ("nonzero", {"create_task": {"exit_code": 7}}, ()),
            ("malformed", {"create_task": {"stdout": "{not-json"}}, ()),
            (
                "missing_task_id",
                {
                    "create_task": {
                        "response": {
                            "action": "create_task",
                            "success": True,
                            "state": "created",
                            "message": "no id",
                            "data": {"task": {}},
                            "error": None,
                        }
                    }
                },
                (),
            ),
        ]
        for label, behavior, extra_args in cases:
            with self.subTest(case=label):
                ws = self.make_workspace(f"adapter-{label}")
                fake = self.prepare_dispatch_workspace(ws, behavior=behavior)
                record_file = self.decision_file(ws, decision())
                rc, envelope = self.dispatch_run(
                    ws, record_file, fake, extra_args=extra_args
                )
                assert_rejected(self, rc, envelope)
                self.assertEqual(1, fake.call_count("create_task"))
                queue_item = ws.read_json("memory/evidence/todos/review-queue.json")["entries"][0]
                self.assertEqual("dispatch_unknown", queue_item["status"])
                self.assertRegex(queue_item["action_id"], UUID4_LOWER)
                created_doc = ws.read_json("memory/evidence/todos/created-tasks.json")
                self.assertEqual([], created_doc["entries"])
                self.assertNotIn("dispatched", json.dumps(envelope["data"]))

    def test_created_index_write_failure_sets_dispatch_unknown_never_dispatched(self):
        created_path = self.ws.path("memory/evidence/todos/created-tasks.json")
        behavior = {
            "observe": [str(created_path)],
            "create_task": {
                "task_id": "task-confirmed-1",
                "replace_with_dir": [str(created_path)],
            },
        }
        fake = self.prepare_dispatch_workspace(behavior=behavior)
        record_file = self.decision_file(self.ws, decision())
        rc, envelope = self.dispatch_run(self.ws, record_file, fake)
        assert_rejected(self, rc, envelope)
        self.assertEqual(1, fake.call_count("create_task"))
        self.assertTrue(created_path.is_dir())
        queue_item = self.ws.read_json("memory/evidence/todos/review-queue.json")["entries"][0]
        self.assertEqual("dispatch_unknown", queue_item["status"])
        self.assertNotIn("dispatched", queue_item["status"])
        self.assertEqual(SOURCE_EMAIL, queue_item["source"])
        self.assertNotEqual("dispatched", envelope["state"])

    def test_resolve_transitions_to_resolved_created(self):
        fake = self.prepare_dispatch_workspace(
            behavior={"create_task": {"task_id": "task-resolve-1"}}
        )
        record_file = self.decision_file(self.ws, decision())
        rc, envelope = self.dispatch_run(
            self.ws, record_file, fake, extra_args=("--resolve",)
        )
        self.assertEqual(0, rc, envelope)
        queue_item = self.ws.read_json("memory/evidence/todos/review-queue.json")["entries"][0]
        created_item = self.ws.read_json("memory/evidence/todos/created-tasks.json")["entries"][0]
        self.assertEqual("resolved", queue_item["status"])
        self.assertEqual("created", queue_item["outcome"])
        self.assertEqual("task-resolve-1", queue_item["external_ref"]["task_id"])
        self.assertEqual(created_item["action_ref"], queue_item["action_ref"])
        self.assertEqual(created_item["external_ref"], queue_item["external_ref"])
        self.assertTrue(set(queue_item) <= QUEUE_KEYS, set(queue_item))


if __name__ == "__main__":
    unittest.main()

"""Preflight CLI contracts: grouping, candidates/release gate, registers, read-only."""
from __future__ import annotations

import json
import unittest

from task_desk_test_support import (
    ACTION_A,
    TaskDeskTestCase,
    assert_rejected,
    cache_document,
    completion_report_document,
    created_entry,
    dossier_handoff_document,
    legacy_created_register,
    legacy_queue_register,
    mail_envelope_document,
    meeting_registry,
    queue_entry,
    register_state,
    routing_presence,
    synthesis_handoff_document,
    todoist_task,
    v2_created,
    v2_queue,
)


def _task_contexts(node, context_parts=()):
    """Map task ids to a textual context of ancestor keys and scalar fields."""
    if isinstance(node, dict):
        scalar_summary = json.dumps(
            {
                key: value
                for key, value in node.items()
                if not isinstance(value, (dict, list))
            },
            sort_keys=True,
            default=str,
        )
        parts = list(context_parts) + [scalar_summary]
        if isinstance(node.get("tasks"), list):
            group_summary = json.dumps(
                {key: value for key, value in node.items() if key != "tasks"},
                sort_keys=True,
                default=str,
            )
            group_context = " | ".join(list(context_parts) + [group_summary])
            for task in node["tasks"]:
                if isinstance(task, dict) and isinstance(task.get("id"), str):
                    yield task["id"], group_context
        for key, value in node.items():
            if key == "tasks":
                continue
            yield from _task_contexts(value, parts + [str(key)])
    elif isinstance(node, list):
        for item in node:
            yield from _task_contexts(item, context_parts)


class PreflightCliTests(TaskDeskTestCase):
    def test_read_only_zero_writes_and_no_lock_required(self):
        ws, cache = self.prepare_preflight_workspace()
        ws.seed_evidence()
        ws.write_json("data/mail-desk/batch-dossier-handoff.json", dossier_handoff_document())
        snapshot = ws.snapshot()
        rc, envelope = self.preflight_run(ws, cache=cache)
        self.assertEqual(0, rc, envelope)
        self.assertTrue(envelope["success"])
        self.assertEqual(snapshot, ws.snapshot())
        self.assertFalse(ws.exists(".agents/session.lock"))

    def test_groups_open_tasks_by_project_section_with_null_buckets(self):
        ws, cache = self.prepare_preflight_workspace(
            cache=cache_document(
                tasks=[
                    todoist_task(
                        "task-a",
                        content="Synthetic task A",
                        project_id="project-alpha",
                        section_id="section-1",
                        priority=4,
                        labels=["ops"],
                    ),
                    todoist_task(
                        "task-b",
                        content="Synthetic task B",
                        project_id="project-alpha",
                        section_id=None,
                    ),
                    todoist_task(
                        "task-c",
                        content="Synthetic task C",
                        project_id=None,
                        section_id=None,
                    ),
                    todoist_task(
                        "task-d",
                        content="Synthetic task D",
                        project_id="project-beta",
                        section_id="section-9",
                    ),
                ]
            )
        )
        rc, first = self.preflight_run(ws, cache=cache)
        self.assertEqual(0, rc, first)
        _, second = self.preflight_run(ws, cache=cache)
        self.assertEqual(first["data"]["open_tasks"], second["data"]["open_tasks"])
        contexts = dict(_task_contexts(first["data"]["open_tasks"]))
        self.assertEqual({"task-a", "task-b", "task-c", "task-d"}, set(contexts))
        self.assertIn("project-alpha", contexts["task-a"])
        self.assertIn("section-1", contexts["task-a"])
        self.assertIn("project-alpha", contexts["task-b"])
        self.assertIn("null", contexts["task-b"].lower())
        self.assertIn("null", contexts["task-c"].lower())
        self.assertIn("project-beta", contexts["task-d"])
        self.assertIn("section-9", contexts["task-d"])

    def test_cache_without_tasks_array_fails_closed_read_only(self):
        ws = self.make_workspace("preflight-cache-no-tasks")
        ws.seed_routing()
        ws.write_json("memory/evidence/todos/review-queue.json", v2_queue())
        ws.write_json("memory/evidence/todos/created-tasks.json", v2_created())
        for index, document in enumerate(
            ({}, {"projects": []}, {"sections": []}, {"tasks": "not-a-list"}, {"tasks": None})
        ):
            with self.subTest(cache=document):
                cache = ws.write_fixture_json(f"cache-no-tasks-{index}.json", document)
                snapshot = ws.snapshot()
                rc, envelope = self.preflight_run(ws, cache=cache)
                assert_rejected(self, rc, envelope)
                self.assertEqual(snapshot, ws.snapshot())
                self.assertIn("tasks", json.dumps(envelope).lower())

    def test_live_adapter_arguments_cache_shortcut_and_failures(self):
        ws, cache = self.prepare_preflight_workspace(
            cache=cache_document(tasks=[todoist_task("task-cache-1")])
        )
        fake = ws.make_todoist(
            {"list_tasks": {"tasks": [todoist_task("task-live-1", content="Synthetic live task")]}}
        )
        rc, envelope = self.preflight_run(ws, fake=fake)
        self.assertEqual(0, rc, envelope)
        self.assertEqual(1, fake.call_count("list_tasks"))
        argv = fake.calls("list_tasks")[0]["argv"]
        self.assertIn("--all", argv)
        self.assertIn("--compact", argv)
        self.assertIn("task-live-1", json.dumps(envelope["data"]))

        fake.set_behavior({"list_tasks": {"exit_code": 5}})
        rc, envelope = self.preflight_run(ws, cache=cache, fake=fake)
        self.assertEqual(0, rc, envelope)
        self.assertEqual(1, fake.call_count("list_tasks"))
        self.assertIn("task-cache-1", json.dumps(envelope["data"]))

        failure_ws = self.make_workspace("preflight-adapter-fail")
        failure_ws.seed_routing()
        failure_ws.write_json("memory/evidence/todos/review-queue.json", v2_queue())
        failure_ws.write_json("memory/evidence/todos/created-tasks.json", v2_created())
        before = failure_ws.snapshot()
        failing_fake = failure_ws.make_todoist({"list_tasks": {"exit_code": 5}})
        rc, envelope = self.preflight_run(failure_ws, fake=failing_fake)
        assert_rejected(self, rc, envelope)
        self.assertEqual(before, failure_ws.snapshot())
        self.assertEqual(1, failing_fake.call_count("list_tasks"))

        rc, envelope = self.preflight_run(
            failure_ws,
            extra_args=("--todoist-scripts-dir", failure_ws.fixtures / "no-such-scripts"),
        )
        assert_rejected(self, rc, envelope)

    def test_dossier_handoff_candidates_default_and_explicit(self):
        ws, cache = self.prepare_preflight_workspace()
        ws.write_json(
            "data/mail-desk/batch-dossier-handoff.json",
            dossier_handoff_document(
                message_id="default@example.org", candidate="Default candidate text"
            ),
        )
        rc, envelope = self.preflight_run(ws, cache=cache)
        self.assertEqual(0, rc, envelope)
        serialized = json.dumps(envelope["data"]["candidates"]["dossier_handoffs"])
        self.assertIn("default@example.org", serialized)
        self.assertIn("Default candidate text", serialized)

        explicit = ws.write_fixture_json(
            "explicit-dossier.json",
            dossier_handoff_document(
                message_id="explicit@example.org", candidate="Explicit candidate text"
            ),
        )
        rc, envelope = self.preflight_run(
            ws, cache=cache, extra_args=("--dossier-handoff", explicit)
        )
        self.assertEqual(0, rc, envelope)
        serialized = json.dumps(envelope["data"]["candidates"]["dossier_handoffs"])
        self.assertIn("explicit@example.org", serialized)
        self.assertIn("Explicit candidate text", serialized)

        ws.path("data/mail-desk/batch-dossier-handoff.json").unlink()
        rc, envelope = self.preflight_run(ws, cache=cache)
        self.assertEqual(0, rc, envelope)
        dossier = envelope["data"]["candidates"]["dossier_handoffs"]
        self.assertIsInstance(dossier, list)
        self.assertEqual([], dossier)

    def test_synthesis_release_gate_accepts_released_pending_handoff(self):
        ws, cache = self.prepare_preflight_workspace()
        item = {
            "message_id": "a1b2c3d4e5@example.org",
            "subject": "Synthetic mail subject",
            "kind": "project",
            "id": "project-alpha",
            "synthesis_targets": [],
            "target_selection_required": True,
        }
        ws.write_json(
            "tmp/mail-batch/verify-1-envelope.json",
            mail_envelope_document(
                synthesis_handoff=synthesis_handoff_document(status="pending", items=[item]),
                completion_report=completion_report_document(
                    verified_message_ids=[" <A1B2C3D4E5@Example.ORG> "]
                ),
            ),
        )
        rc, envelope = self.preflight_run(ws, cache=cache)
        self.assertEqual(0, rc, envelope)
        serialized = json.dumps(envelope["data"]["candidates"]["synthesis_handoffs"])
        self.assertIn("a1b2c3d4e5@example.org", serialized)
        self.assertIn("project-alpha", serialized)

        explicit_item = dict(item, message_id="explicit@example.org", kind="topic", id="topic-alpha")
        explicit = ws.write_fixture_json(
            "explicit-envelope.json",
            mail_envelope_document(
                synthesis_handoff=synthesis_handoff_document(
                    status="pending", items=[explicit_item]
                ),
                completion_report=completion_report_document(
                    verified_message_ids=["explicit@example.org"]
                ),
            ),
        )
        rc, envelope = self.preflight_run(
            ws, cache=cache, extra_args=("--mail-envelope", explicit)
        )
        self.assertEqual(0, rc, envelope)
        serialized = json.dumps(envelope["data"]["candidates"]["synthesis_handoffs"])
        self.assertIn("explicit@example.org", serialized)

    def test_synthesis_release_gate_blocks_unreleased_forged_and_partial(self):
        ws, cache = self.prepare_preflight_workspace()

        def item_for(message_id: str) -> list[dict]:
            return [
                {
                    "message_id": message_id,
                    "subject": "Synthetic subject",
                    "kind": "project",
                    "id": "project-alpha",
                    "synthesis_targets": [],
                    "target_selection_required": True,
                }
            ]

        ws.write_json(
            "tmp/mail-batch/execute-1-envelope.json",
            mail_envelope_document(
                synthesis_handoff=synthesis_handoff_document(
                    status="pending", items=item_for("unreleased1@example.org")
                ),
                completion_report=None,
            ),
        )
        ws.write_json(
            "tmp/mail-batch/verify-2-envelope.json",
            mail_envelope_document(
                synthesis_handoff=synthesis_handoff_document(
                    status="pending", items=item_for("unreleased2@example.org")
                ),
                completion_report=completion_report_document(
                    status="verification_required",
                    handoff_released=False,
                    verified_message_ids=["unreleased2@example.org"],
                ),
            ),
        )
        ws.write_json(
            "tmp/mail-batch/verify-3-envelope.json",
            mail_envelope_document(
                synthesis_handoff=synthesis_handoff_document(
                    status="pending", items=item_for("partial3@example.org")
                ),
                completion_report=completion_report_document(
                    verified_message_ids=["other@example.org"]
                ),
            ),
        )
        ws.write_json(
            "tmp/mail-batch/verify-4-envelope.json",
            mail_envelope_document(
                synthesis_handoff=synthesis_handoff_document(status="not_required"),
                completion_report=completion_report_document(
                    verified_message_ids=["mismatch4@example.org"]
                ),
            ),
        )
        ws.write_json(
            "tmp/mail-batch/verify-5-envelope.json",
            mail_envelope_document(
                synthesis_handoff=synthesis_handoff_document(
                    status="pending", items=item_for("forged5@example.org")
                ),
                completion_report=completion_report_document(
                    handoff_released=False,
                    verified_message_ids=["forged5@example.org"],
                ),
            ),
        )
        malformed_handoff = synthesis_handoff_document(
            status="pending", items=item_for("malformed6@example.org")
        )
        malformed_handoff["extra"] = True
        ws.write_json(
            "tmp/mail-batch/verify-6-envelope.json",
            mail_envelope_document(
                synthesis_handoff=malformed_handoff,
                completion_report=completion_report_document(
                    verified_message_ids=["malformed6@example.org"]
                ),
            ),
        )
        ws.write_json(
            "tmp/mail-batch/verify-7-envelope.json",
            mail_envelope_document(
                synthesis_handoff=synthesis_handoff_document(
                    status="pending", items=item_for("valid7@example.org")
                ),
                completion_report=completion_report_document(
                    verified_message_ids=["<VALID7@Example.ORG>"]
                ),
            ),
        )
        rc, envelope = self.preflight_run(ws, cache=cache)
        self.assertEqual(0, rc, envelope)
        serialized = json.dumps(envelope["data"]["candidates"]["synthesis_handoffs"])
        self.assertIn("valid7@example.org", serialized)
        for blocked in (
            "unreleased1@example.org",
            "unreleased2@example.org",
            "partial3@example.org",
            "other@example.org",
            "mismatch4@example.org",
            "forged5@example.org",
            "malformed6@example.org",
        ):
            self.assertNotIn(blocked, serialized)

    def test_meeting_summary_metadata_includes_default_and_explicit_inputs(self):
        ws, cache = self.prepare_preflight_workspace()
        ws.write_text(
            "memory/evidence/meetings/summary-1.md",
            "# Synthetic summary\n\nSYNTHETIC-SUMMARY-BODY-MARKER\n",
        )
        register = meeting_registry(
            entries=[
                {
                    "meeting_id": "meeting-synthetic-1",
                    "title": "Synthetic meeting one",
                    "meeting_date": "2026-10-21",
                    "summary_path": "memory/evidence/meetings/summary-1.md",
                    "topic_slug": "example-topic",
                    "project_slug": None,
                },
                {
                    "meeting_id": "meeting-synthetic-2",
                    "title": "Synthetic meeting missing summary",
                    "meeting_date": "2026-10-22",
                    "summary_path": "memory/evidence/meetings/missing-summary.md",
                    "topic_slug": None,
                    "project_slug": None,
                },
                {
                    "meeting_id": "meeting-synthetic-3",
                    "title": "Synthetic meeting without summary",
                    "meeting_date": "2026-10-23",
                    "summary_path": None,
                    "topic_slug": None,
                    "project_slug": None,
                },
            ]
        )
        ws.write_json("memory/evidence/meetings/meetings.json", register)
        rc, envelope = self.preflight_run(ws, cache=cache)
        self.assertEqual(0, rc, envelope)
        serialized = json.dumps(envelope["data"]["candidates"]["meeting_summaries"])
        self.assertIn("summary-1.md", serialized)
        self.assertIn("meeting-synthetic-1", serialized)
        self.assertNotIn("missing-summary.md", serialized)
        self.assertNotIn("SYNTHETIC-SUMMARY-BODY-MARKER", json.dumps(envelope))

        explicit_summary = ws.write_fixture_text(
            "extra-summary.md", "# Explicit\n\nEXPLICIT-SUMMARY-BODY-MARKER\n"
        )
        rc, envelope = self.preflight_run(
            ws,
            cache=cache,
            extra_args=("--meeting-summary", explicit_summary),
        )
        self.assertEqual(0, rc, envelope)
        serialized = json.dumps(envelope["data"]["candidates"]["meeting_summaries"])
        self.assertIn("extra-summary.md", serialized)
        self.assertNotIn("EXPLICIT-SUMMARY-BODY-MARKER", json.dumps(envelope))

        ws.write_text(
            "memory/evidence/meetings/explicit-reg.md",
            "# Explicit register summary\n\nREGISTER-BODY-MARKER\n",
        )
        register_file = ws.write_fixture_json(
            "explicit-meetings.json",
            meeting_registry(
                entries=[
                    {
                        "meeting_id": "meeting-explicit-reg",
                        "title": "Synthetic explicit register meeting",
                        "meeting_date": "2026-10-24",
                        "summary_path": "memory/evidence/meetings/explicit-reg.md",
                        "topic_slug": None,
                        "project_slug": None,
                    }
                ]
            ),
        )
        rc, envelope = self.preflight_run(
            ws,
            cache=cache,
            extra_args=("--meeting-register", register_file),
        )
        self.assertEqual(0, rc, envelope)
        serialized = json.dumps(envelope["data"]["candidates"]["meeting_summaries"])
        self.assertIn("explicit-reg.md", serialized)
        self.assertNotIn("REGISTER-BODY-MARKER", json.dumps(envelope))

    def test_predecessors_register_states_and_routing_presence(self):
        ws, cache = self.prepare_preflight_workspace(registers=False)
        ws.seed_evidence()
        ws.write_json(
            "memory/evidence/todos/review-queue.json",
            v2_queue(
                [
                    queue_entry(
                        status="dispatched",
                        external_ref={"adapter": "todoist", "task_id": "task-fake-001"},
                    )
                ]
            ),
        )
        ws.write_json(
            "memory/evidence/todos/created-tasks.json", v2_created([created_entry()])
        )
        rc, envelope = self.preflight_run(ws, cache=cache)
        self.assertEqual(0, rc, envelope)
        data = envelope["data"]
        predecessors = data["predecessors"]
        self.assertEqual(1, len(predecessors["queue_entries"]))
        self.assertEqual(ACTION_A, predecessors["queue_entries"][0]["action_id"])
        self.assertEqual(1, len(predecessors["created_entries"]))
        self.assertEqual(ACTION_A, predecessors["created_entries"][0]["action_id"])
        self.assertEqual([], predecessors["legacy_read_only"])
        queue_state = register_state(data, "queue")
        created_state = register_state(data, "created")
        self.assertEqual("ok", queue_state.get("state"))
        self.assertEqual(2, queue_state.get("version"))
        self.assertEqual(1, queue_state.get("count"))
        self.assertEqual("ok", created_state.get("state"))
        self.assertEqual(2, created_state.get("version"))
        self.assertEqual(1, created_state.get("count"))
        self.assertTrue(routing_presence(data["routing"], "routing"))
        self.assertTrue(routing_presence(data["routing"], "project"))
        self.assertIsInstance(data["warnings"], list)

        ws.path("memory/references/todos/routing-rules.md").unlink()
        ws.path("memory/references/todos/projects.json").unlink()
        rc, envelope = self.preflight_run(ws, cache=cache)
        self.assertEqual(0, rc, envelope)
        self.assertFalse(routing_presence(envelope["data"]["routing"], "routing"))
        self.assertFalse(routing_presence(envelope["data"]["routing"], "project"))

    def test_v1_and_missing_register_states_report_without_mutation(self):
        legacy_ws = self.make_workspace("preflight-legacy")
        legacy_ws.seed_routing()
        legacy_ws.write_json(
            "memory/evidence/todos/created-tasks.json", legacy_created_register()
        )
        legacy_ws.write_json(
            "memory/evidence/todos/review-queue.json", legacy_queue_register()
        )
        legacy_cache = legacy_ws.write_fixture_json(
            "cache.json", cache_document(tasks=[])
        )
        snapshot = legacy_ws.snapshot()
        rc, envelope = self.preflight_run(legacy_ws, cache=legacy_cache)
        self.assertEqual(0, rc, envelope)
        created_state = register_state(envelope["data"], "created")
        self.assertEqual("legacy_read_only", created_state.get("state"))
        self.assertEqual(1, created_state.get("version"))
        predecessor_text = json.dumps(envelope["data"]["predecessors"]).lower()
        self.assertIn("legacy-fp-1", predecessor_text)
        self.assertIn("read_only", predecessor_text)
        self.assertEqual(snapshot, legacy_ws.snapshot())

        missing_ws = self.make_workspace("preflight-missing")
        missing_ws.seed_routing()
        missing_cache = missing_ws.write_fixture_json(
            "cache.json", cache_document(tasks=[])
        )
        missing_snapshot = missing_ws.snapshot()
        rc, envelope = self.preflight_run(missing_ws, cache=missing_cache)
        self.assertEqual(0, rc, envelope)
        self.assertEqual("missing", register_state(envelope["data"], "created").get("state"))
        self.assertEqual("missing", register_state(envelope["data"], "queue").get("state"))
        self.assertFalse(missing_ws.exists("memory/evidence/todos/created-tasks.json"))
        self.assertFalse(missing_ws.exists("memory/evidence/todos/review-queue.json"))
        self.assertEqual(missing_snapshot, missing_ws.snapshot())


if __name__ == "__main__":
    unittest.main()

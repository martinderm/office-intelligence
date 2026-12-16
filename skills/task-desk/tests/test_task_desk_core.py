"""Core CLI contracts: envelopes, decision validation, v2/v1 registers, bootstrap."""
from __future__ import annotations

import copy
import json
import sys
import unittest
from pathlib import Path

from task_desk_test_support import (
    ACTION_A,
    ACTION_B,
    DISPATCH,
    EVIDENCE_REF,
    EVIDENCE_REL,
    NOW_DEFAULT,
    PREFLIGHT,
    RECONCILE,
    SCRIPTS,
    SOURCE_EMAIL,
    TITLE,
    TaskDeskTestCase,
    assert_rejected,
    cache_document,
    created_entry,
    decision,
    legacy_created_register,
    legacy_queue_register,
    link_directory,
    queue_entry,
    register_state,
    remove_link,
    v2_created,
    v2_queue,
    without,
)

sys.path.insert(0, str(SCRIPTS))
import task_desk_core  # noqa: E402


class CoreCliContractTests(TaskDeskTestCase):
    def test_argument_errors_exit_2_with_canonical_envelope(self):
        for script in (PREFLIGHT, DISPATCH, RECONCILE):
            with self.subTest(script=script.name, case="missing_required"):
                rc, envelope = self.run_cli(script)
                self.assertEqual(2, rc, envelope)
                self.assertFalse(envelope["success"])
            with self.subTest(script=script.name, case="unknown_flag"):
                rc, envelope = self.run_cli(script, "--definitely-unknown")
                self.assertEqual(2, rc, envelope)
                self.assertFalse(envelope["success"])

    def test_nonpositive_timeout_seconds_is_argument_error_exit_2(self):
        pre_ws, cache = self.prepare_preflight_workspace(self.make_workspace("timeout-pre"))
        dispatch_ws = self.make_workspace("timeout-dispatch")
        self.prepare_dispatch_workspace(dispatch_ws)
        record = self.decision_file(dispatch_ws, decision())
        reconcile_ws = self.make_workspace("timeout-reconcile")
        self.prepare_reconcile_workspace(reconcile_ws, lock=False)
        cases = [
            (
                "task_preflight",
                PREFLIGHT,
                ["--workspace", pre_ws.root, "--todoist-cache", cache],
            ),
            (
                "task_dispatch",
                DISPATCH,
                ["--workspace", dispatch_ws.root, "--record-file", record],
            ),
            (
                "task_reconcile",
                RECONCILE,
                ["--workspace", reconcile_ws.root],
            ),
        ]
        for value in ("0", "-1"):
            for label, script, base_args in cases:
                with self.subTest(script=label, value=value):
                    rc, envelope = self.run_cli(
                        script, *base_args, "--timeout-seconds", value
                    )
                    self.assertEqual(2, rc, envelope)
                    self.assertFalse(envelope["success"])
                    self.assertEqual("argument_error", envelope["state"])
                    self.assertEqual("ArgumentError", envelope["error"]["type"])
                    self.assertIn("timeout", envelope["message"].lower())

    def test_control_characters_rejected_in_decision_fields(self):
        cases = [
            ("title_newline", {"title": "Zeile eins\nZeile zwei"}),
            ("title_cr", {"title": "Zeile\rZeile"}),
            ("title_tab", {"title": "Zeile\tTab"}),
            ("title_nul", {"title": "Zeile\x00Null"}),
            ("title_del", {"title": "Zeile\x7fDel"}),
            ("title_nel", {"title": "Zeile\u0085Zeile"}),
            ("title_c1_csi", {"title": "Zeile\u009bZeile"}),
            ("title_line_separator", {"title": "Zeile\u2028Zeile"}),
            ("title_paragraph_separator", {"title": "Zeile\u2029Zeile"}),
            (
                "context_title_newline",
                {"context_title": "Kontext\nAktion: injected"},
            ),
            (
                "context_title_line_separator",
                {"context_title": "Kontext\u2028Aktion: injected"},
            ),
            (
                "anchor_newline",
                {
                    "evidence_ref": {
                        "file": EVIDENCE_REL,
                        "anchor": "mail_message_id:a1b2c3d4e5@example.org\nAktion: injected",
                    }
                },
            ),
            (
                "anchor_control",
                {
                    "evidence_ref": {
                        "file": EVIDENCE_REL,
                        "anchor": "anchor\x1f",
                    }
                },
            ),
            (
                "anchor_nel",
                {
                    "evidence_ref": {
                        "file": EVIDENCE_REL,
                        "anchor": "mail_message_id:a\u0085Aktion: injected",
                    }
                },
            ),
            (
                "anchor_line_separator",
                {
                    "evidence_ref": {
                        "file": EVIDENCE_REL,
                        "anchor": "mail_message_id:a\u2028Aktion: injected",
                    }
                },
            ),
            (
                "anchor_paragraph_separator",
                {
                    "evidence_ref": {
                        "file": EVIDENCE_REL,
                        "anchor": "mail_message_id:a\u2029Aktion: injected",
                    }
                },
            ),
            (
                "source_email_newline",
                {"source": {"type": "email", "id": "  <a1b2c3d4e5@example.org\n> "}},
            ),
            (
                "source_meeting_control",
                {"source": {"type": "meeting", "id": "meeting\x07"}},
            ),
            (
                "source_meeting_line_separator",
                {"source": {"type": "meeting", "id": "meeting\u2028x"}},
            ),
            (
                "source_chat_nel",
                {"source": {"type": "chat", "id": "chat\u0085x"}},
            ),
            (
                "context_id_line_separator",
                {"context": {"kind": "project", "id": "proj\u2028x"}},
            ),
            ("reason_newline", {"reason": "Begründung\nZeile zwei"}),
        ]
        for index, (label, overrides) in enumerate(cases):
            with self.subTest(case=label):
                ws = self.make_workspace(f"control-{index}")
                fake = self.prepare_dispatch_workspace(ws)
                snapshot = ws.snapshot()
                record = decision(**overrides)
                record_file = self.decision_file(ws, record, f"control-{index}.json")
                rc, envelope = self.dispatch_run(ws, record_file, fake)
                assert_rejected(self, rc, envelope)
                self.assertEqual(0, fake.call_count("create_task"))
                self.assertEqual(snapshot, ws.snapshot())

    def test_register_titles_reject_control_characters_preserving_bytes(self):
        ws = self.make_workspace("control-registers")
        ws.seed_routing()
        ws.seed_evidence()
        cache = ws.write_fixture_json("cache.json", cache_document(tasks=[]))
        valid_queue_bytes = json.dumps(v2_queue()).encode("utf-8")
        valid_created_bytes = json.dumps(v2_created()).encode("utf-8")
        bad_titles = (
            "Titel\nAktion: injected",
            "Titel\rZeile",
            "Titel\tTab",
            "Titel\x00Null",
            "Titel\x7fDel",
            "Titel\u0085Aktion: injected",
            "Titel\u2028Aktion: injected",
            "Titel\u2029Aktion: injected",
        )
        for register in ("review-queue", "created-tasks"):
            for bad_title in bad_titles:
                with self.subTest(register=register, title=bad_title):
                    if register == "review-queue":
                        queue_bytes = json.dumps(
                            v2_queue([queue_entry(title=bad_title)])
                        ).encode("utf-8")
                        created_bytes = valid_created_bytes
                    else:
                        queue_bytes = valid_queue_bytes
                        created_bytes = json.dumps(
                            v2_created([created_entry(title=bad_title)])
                        ).encode("utf-8")
                    ws.write_bytes("memory/evidence/todos/review-queue.json", queue_bytes)
                    ws.write_bytes(
                        "memory/evidence/todos/created-tasks.json", created_bytes
                    )
                    rc, envelope = self.preflight_run(ws, cache=cache)
                    assert_rejected(self, rc, envelope)
                    self.assertEqual(
                        queue_bytes,
                        ws.read_bytes("memory/evidence/todos/review-queue.json"),
                    )
                    self.assertEqual(
                        created_bytes,
                        ws.read_bytes("memory/evidence/todos/created-tasks.json"),
                    )

    def test_render_attribution_enforces_exactly_five_lines(self):
        valid = {
            "title": "Titel",
            "source": {"type": "email", "id": "a@example.org"},
            "evidence_ref": {"file": EVIDENCE_REL, "anchor": "mail_message_id:a"},
            "context_title": "Kontext",
        }
        rendered = task_desk_core.render_attribution(valid, ACTION_A)
        self.assertEqual(5, len(rendered.split("\n")))
        mutations = [
            ("title_newline", lambda d: d.update(title="Titel\nAktion: injected")),
            ("anchor_cr", lambda d: d["evidence_ref"].update(anchor="anchor\rx")),
            (
                "source_newline",
                lambda d: d["source"].update(id="a@example.org\nx"),
            ),
            ("context_title_control", lambda d: d.update(context_title="Kontext\x1f")),
            ("title_nel", lambda d: d.update(title="Titel\u0085Aktion: injected")),
            ("title_line_separator", lambda d: d.update(title="Titel\u2028Aktion: injected")),
            ("title_paragraph_separator", lambda d: d.update(title="Titel\u2029Aktion: injected")),
        ]
        for label, mutate in mutations:
            with self.subTest(case=label):
                decision_copy = copy.deepcopy(valid)
                mutate(decision_copy)
                with self.assertRaises(task_desk_core.TaskDeskError):
                    task_desk_core.render_attribution(decision_copy, ACTION_A)

    def test_success_and_blocker_envelopes_exact_keys_and_exit_codes(self):
        ws, cache = self.prepare_preflight_workspace(self.make_workspace("pre"))
        rc, envelope = self.preflight_run(ws, cache=cache)
        self.assertEqual(0, rc, envelope)
        self.assertTrue(envelope["success"])
        self.assertIsNone(envelope["error"])

        dispatch_ws = self.make_workspace("dispatch")
        fake = self.prepare_dispatch_workspace(dispatch_ws)
        record = self.decision_file(dispatch_ws, decision(title="   "))
        rc, envelope = self.dispatch_run(dispatch_ws, record, fake)
        assert_rejected(self, rc, envelope)

        reconcile_ws = self.make_workspace("reconcile")
        _, cache_path = self.prepare_reconcile_workspace(reconcile_ws, lock=False)
        rc, envelope = self.reconcile_run(reconcile_ws, cache=cache_path, dry_run=True)
        self.assertEqual(0, rc, envelope)
        self.assertTrue(envelope["success"])
        self.assertIsNone(envelope["error"])

    def test_decision_rejects_unknown_keys_and_empty_title(self):
        fake = self.prepare_dispatch_workspace()
        snapshot = self.ws.snapshot()
        base = decision()
        invalid = [
            ("unknown_key", dict(base, unexpected=True)),
            ("empty_title", dict(base, title="   ")),
            ("non_string_title", dict(base, title=5)),
            ("missing_title", without(base, "title")),
            ("missing_source", without(base, "source")),
            ("missing_evidence_ref", without(base, "evidence_ref")),
        ]
        for index, (label, record) in enumerate(invalid):
            with self.subTest(case=label):
                record_file = self.decision_file(self.ws, record, f"invalid-{index}.json")
                rc, envelope = self.dispatch_run(self.ws, record_file, fake)
                assert_rejected(self, rc, envelope)
        self.assertEqual(0, fake.call_count("create_task"))
        self.assertEqual(snapshot, self.ws.snapshot())

    def test_malformed_decision_json_is_business_error(self):
        fake = self.prepare_dispatch_workspace()
        snapshot = self.ws.snapshot()
        for index, payload in enumerate(("{not json", "[]", '"text"')):
            with self.subTest(payload=payload):
                record_file = self.ws.write_fixture_text(
                    f"malformed-decision-{index}.json", payload
                )
                rc, envelope = self.dispatch_run(self.ws, record_file, fake)
                assert_rejected(self, rc, envelope)
        self.assertEqual(0, fake.call_count("create_task"))
        self.assertEqual(snapshot, self.ws.snapshot())

    def test_source_validation_rejects_invalid_shapes(self):
        fake = self.prepare_dispatch_workspace()
        snapshot = self.ws.snapshot()
        base = decision()
        invalid_sources = [
            {"id": "a@example.org"},
            {"type": "slack", "id": "a@example.org"},
            {"type": "email", "id": ""},
            {"type": "email", "id": "   "},
            {"type": "email", "id": "a@example.org", "extra": 1},
            "email:a@example.org",
            {"type": "email", "id": 5},
            {"type": "email"},
        ]
        for index, source in enumerate(invalid_sources):
            with self.subTest(source=source):
                record = dict(base, source=source)
                record_file = self.decision_file(self.ws, record, f"source-{index}.json")
                rc, envelope = self.dispatch_run(self.ws, record_file, fake)
                assert_rejected(self, rc, envelope)
        self.assertEqual(0, fake.call_count("create_task"))
        self.assertEqual(snapshot, self.ws.snapshot())

    def test_evidence_ref_rejects_unsafe_paths_and_anchors(self):
        fake = self.prepare_dispatch_workspace()
        self.ws.seed_evidence()
        self.ws.write_text("memory/evidence/mail/2026-10-18-thread.txt", "synthetic\n")
        outside_dir = self.ws.base / "outside-evidence"
        outside_dir.mkdir(parents=True, exist_ok=True)
        (outside_dir / "outside.md").write_text("# Outside\n", encoding="utf-8")
        (self.ws.base / "outside.md").write_text("# Outside relative\n", encoding="utf-8")
        link = self.ws.root / "memory" / "evidence" / "linked"
        link_directory(link, outside_dir)
        self.addCleanup(remove_link, link)

        queue_before = self.ws.read_bytes("memory/evidence/todos/review-queue.json")
        created_before = self.ws.read_bytes("memory/evidence/todos/created-tasks.json")
        unsafe_refs = [
            {"file": str((self.ws.base / "outside.md").resolve()), "anchor": "x"},
            {"file": "C:/Windows/x.md", "anchor": "x"},
            {"file": "https://example.org/x.md", "anchor": "x"},
            {"file": "memory\\evidence\\mail\\2026-10-18-thread.md", "anchor": "x"},
            {"file": "./memory/evidence/mail/2026-10-18-thread.md", "anchor": "x"},
            {"file": "memory/evidence/../evidence/mail/2026-10-18-thread.md", "anchor": "x"},
            {"file": "../outside.md", "anchor": "x"},
            {"file": "memory/evidence/mail/2026-10-18-thread.txt", "anchor": "x"},
            {"file": "memory/evidence/mail/missing.md", "anchor": "x"},
            {"file": "memory/evidence/linked/outside.md", "anchor": "x"},
            {"file": EVIDENCE_REL, "anchor": ""},
            {"file": EVIDENCE_REL, "anchor": "   "},
            {"file": EVIDENCE_REL},
            {"file": EVIDENCE_REL, "anchor": "x", "extra": 1},
        ]
        for index, evidence_ref in enumerate(unsafe_refs):
            with self.subTest(evidence_ref=evidence_ref):
                record = decision(evidence_ref=evidence_ref)
                record_file = self.decision_file(self.ws, record, f"evidence-{index}.json")
                rc, envelope = self.dispatch_run(self.ws, record_file, fake)
                assert_rejected(self, rc, envelope)
        self.assertEqual(0, fake.call_count("create_task"))
        self.assertEqual(queue_before, self.ws.read_bytes("memory/evidence/todos/review-queue.json"))
        self.assertEqual(created_before, self.ws.read_bytes("memory/evidence/todos/created-tasks.json"))

    def test_decision_optional_field_validation(self):
        fake = self.prepare_dispatch_workspace()
        queue_before = self.ws.read_bytes("memory/evidence/todos/review-queue.json")
        created_before = self.ws.read_bytes("memory/evidence/todos/created-tasks.json")
        invalid_fields = [
            ("context_bad_kind", {"context": {"kind": "invalid", "id": "x"}}),
            ("context_extra_key", {"context": {"kind": "project", "id": "p", "extra": 1}}),
            ("context_title_blank", {"context_title": "   "}),
            ("project_id_blank", {"project_id": "   "}),
            ("section_id_empty", {"section_id": ""}),
            ("priority_unknown", {"priority": "p5"}),
            ("priority_not_string", {"priority": 1}),
            ("due_date_invalid", {"due_date": "2026-13-01"}),
            ("due_date_compact", {"due_date": "20260101"}),
            ("due_date_number", {"due_date": 20260101}),
            ("due_string_empty", {"due_string": ""}),
            ("due_lang_blank", {"due_lang": "   "}),
            ("deadline_date_invalid", {"deadline_date": "tomorrow"}),
            ("due_string_and_due_date", {"due_date": "2026-11-30", "due_string": "tomorrow"}),
            ("labels_not_list", {"labels": "a,b"}),
            ("labels_empty_item", {"labels": [""]}),
            ("labels_duplicate", {"labels": ["a", "a"]}),
            ("labels_non_string", {"labels": [1]}),
            ("action_ref_missing_source", {"action_ref": {"action_id": ACTION_A}}),
            (
                "action_ref_extra_key",
                {
                    "action_ref": {
                        "action_id": ACTION_A,
                        "source": copy.deepcopy(SOURCE_EMAIL),
                        "extra": 1,
                    }
                },
            ),
            (
                "action_ref_source_mismatch",
                {
                    "action_ref": {
                        "action_id": ACTION_A,
                        "source": {"type": "email", "id": "other@example.org"},
                    }
                },
            ),
            ("new_action_non_bool", {"new_action": "yes"}),
            ("reason_blank", {"reason": "   "}),
            ("reason_non_string", {"reason": 7}),
        ]
        for index, (label, overrides) in enumerate(invalid_fields):
            with self.subTest(case=label):
                record = decision(**overrides)
                record_file = self.decision_file(self.ws, record, f"optional-{index}.json")
                rc, envelope = self.dispatch_run(self.ws, record_file, fake)
                assert_rejected(self, rc, envelope)
        self.assertEqual(0, fake.call_count("create_task"))
        self.assertEqual(queue_before, self.ws.read_bytes("memory/evidence/todos/review-queue.json"))
        self.assertEqual(created_before, self.ws.read_bytes("memory/evidence/todos/created-tasks.json"))

    def test_v2_register_root_validation_strict(self):
        ws = self.make_workspace("roots")
        ws.seed_routing()
        cache = ws.write_fixture_json("cache.json", cache_document(tasks=[]))
        valid_queue_bytes = json.dumps(v2_queue(), indent=2).encode("utf-8") + b"\n"
        valid_created_bytes = json.dumps(v2_created(), indent=2).encode("utf-8") + b"\n"
        invalid_roots = [
            {"version": True, "updated_at": NOW_DEFAULT, "entries": []},
            {"version": 2.0, "updated_at": NOW_DEFAULT, "entries": []},
            {"version": "2", "updated_at": NOW_DEFAULT, "entries": []},
            {"updated_at": NOW_DEFAULT, "entries": []},
            {"version": 2, "updated_at": NOW_DEFAULT, "entries": [], "extra": 1},
            {"version": 2, "updated_at": NOW_DEFAULT, "entries": {}},
            {"version": 2, "updated_at": "not-a-time", "entries": []},
            {"version": 2, "entries": []},
        ]
        for document in invalid_roots:
            with self.subTest(register="review-queue", document=document):
                queue_bytes = json.dumps(document).encode("utf-8")
                ws.write_bytes("memory/evidence/todos/review-queue.json", queue_bytes)
                ws.write_bytes("memory/evidence/todos/created-tasks.json", valid_created_bytes)
                rc, envelope = self.preflight_run(ws, cache=cache)
                assert_rejected(self, rc, envelope)
                self.assertEqual(queue_bytes, ws.read_bytes("memory/evidence/todos/review-queue.json"))
                self.assertEqual(
                    valid_created_bytes, ws.read_bytes("memory/evidence/todos/created-tasks.json")
                )
        created_bytes = json.dumps(
            {"version": True, "updated_at": NOW_DEFAULT, "entries": []}
        ).encode("utf-8")
        ws.write_bytes("memory/evidence/todos/review-queue.json", valid_queue_bytes)
        ws.write_bytes("memory/evidence/todos/created-tasks.json", created_bytes)
        with self.subTest(register="created-tasks", document="bool-version"):
            rc, envelope = self.preflight_run(ws, cache=cache)
            assert_rejected(self, rc, envelope)
            self.assertEqual(created_bytes, ws.read_bytes("memory/evidence/todos/created-tasks.json"))

    def test_v2_register_entry_validation_strict(self):
        ws = self.make_workspace("entries")
        ws.seed_routing()
        ws.seed_evidence()
        cache = ws.write_fixture_json("cache.json", cache_document(tasks=[]))
        ws.write_bytes(
            "memory/evidence/todos/created-tasks.json",
            json.dumps(v2_created()).encode("utf-8"),
        )
        baseline = v2_queue([queue_entry()])
        ws.write_json("memory/evidence/todos/review-queue.json", baseline)
        rc, envelope = self.preflight_run(ws, cache=cache)
        self.assertEqual(0, rc, envelope)

        def mutated_entry(mutator) -> dict:
            entry = copy.deepcopy(queue_entry())
            mutator(entry)
            return entry

        invalid_entries = [
            queue_entry(extra=1),
            queue_entry(source={"type": "email", "id": "a1b2c3d4e5@example.org", "extra": 1}),
            mutated_entry(lambda e: e["action_ref"].update(action_id=ACTION_B)),
            mutated_entry(
                lambda e: e["action_ref"].update(
                    source={"type": "email", "id": "different@example.org"}
                )
            ),
            queue_entry(
                evidence_ref={
                    "file": EVIDENCE_REL,
                    "anchor": "mail_message_id:a1b2c3d4e5@example.org",
                    "extra": 1,
                }
            ),
            queue_entry(context={"kind": "project", "id": "project-alpha", "extra": 1}),
            queue_entry(routing={"project_id": "project-alpha", "extra": 1}),
            queue_entry(routing={"priority": "p5"}),
            queue_entry(routing={"due_date": "2026-13-01"}),
            queue_entry(external_ref={"adapter": "todoist", "task_id": "t", "extra": 1}),
            queue_entry(status="done"),
            queue_entry(action_id=ACTION_A.upper()),
            without(queue_entry(), "title"),
            queue_entry(title="   "),
            without(queue_entry(), "admitted_at"),
            queue_entry(updated_at="not-a-time"),
            without(queue_entry(), "evidence_ref"),
        ]
        for entry in invalid_entries:
            with self.subTest(entry=entry):
                queue_bytes = json.dumps(v2_queue([entry])).encode("utf-8")
                ws.write_bytes("memory/evidence/todos/review-queue.json", queue_bytes)
                rc, envelope = self.preflight_run(ws, cache=cache)
                assert_rejected(self, rc, envelope)
                self.assertEqual(queue_bytes, ws.read_bytes("memory/evidence/todos/review-queue.json"))

    def test_created_tasks_lifecycle_bridge_validation(self):
        ws = self.make_workspace("bridge")
        ws.seed_routing()
        ws.seed_evidence()
        cache = ws.write_fixture_json("cache.json", cache_document(tasks=[]))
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
        valid_closed = created_entry(
            status="closed", closed_at="2026-11-01T10:00:00Z"
        )
        ws.write_json("memory/evidence/todos/created-tasks.json", v2_created([valid_closed]))
        before = ws.read_bytes("memory/evidence/todos/created-tasks.json")
        rc, envelope = self.preflight_run(ws, cache=cache)
        self.assertEqual(0, rc, envelope)
        state = register_state(envelope["data"], "created")
        self.assertEqual("ok", state.get("state"))
        self.assertEqual(1, state.get("count"))
        self.assertEqual(before, ws.read_bytes("memory/evidence/todos/created-tasks.json"))

        invalid_entries = [
            created_entry(status="done"),
            created_entry(status="closed"),
            created_entry(status="closed", closed_at="2026-11-01 10:00:00"),
            created_entry(status="closed", closed_at=""),
            created_entry(status="open", closed_at="2026-11-01T10:00:00Z"),
            created_entry(closed_at="2026-11-01T10:00:00Z"),
            created_entry(status="closed", closed_at=123),
            created_entry(extra=1),
            without(created_entry(), "external_ref"),
        ]
        for entry in invalid_entries:
            with self.subTest(entry=entry):
                created_bytes = json.dumps(v2_created([entry])).encode("utf-8")
                ws.write_bytes("memory/evidence/todos/created-tasks.json", created_bytes)
                rc, envelope = self.preflight_run(ws, cache=cache)
                assert_rejected(self, rc, envelope)
                self.assertEqual(
                    created_bytes, ws.read_bytes("memory/evidence/todos/created-tasks.json")
                )

    def test_malformed_json_bytes_preserved_and_fail_closed(self):
        ws = self.make_workspace("malformed")
        ws.seed_routing()
        cache = ws.write_fixture_json("cache.json", cache_document(tasks=[]))
        valid_queue = json.dumps(v2_queue()).encode("utf-8")
        valid_created = json.dumps(v2_created()).encode("utf-8")
        cases = [
            (
                "review-queue",
                b"{not json\n",
                valid_created,
            ),
            (
                "created-tasks",
                valid_queue,
                b"[1, 2",
            ),
            (
                "review-queue-unknown-version",
                json.dumps({"version": 3, "updated_at": NOW_DEFAULT, "entries": []}).encode(
                    "utf-8"
                ),
                valid_created,
            ),
            (
                "created-tasks-unknown-version",
                valid_queue,
                json.dumps({"version": 3, "updated_at": NOW_DEFAULT, "entries": []}).encode(
                    "utf-8"
                ),
            ),
        ]
        for label, queue_bytes, created_bytes in cases:
            with self.subTest(case=label):
                ws.write_bytes("memory/evidence/todos/review-queue.json", queue_bytes)
                ws.write_bytes("memory/evidence/todos/created-tasks.json", created_bytes)
                rc, envelope = self.preflight_run(ws, cache=cache)
                assert_rejected(self, rc, envelope)
                self.assertEqual(queue_bytes, ws.read_bytes("memory/evidence/todos/review-queue.json"))
                self.assertEqual(
                    created_bytes, ws.read_bytes("memory/evidence/todos/created-tasks.json")
                )

    def test_v1_legacy_read_only_no_alias_and_dispatch_refuses(self):
        ws = self.make_workspace("legacy")
        ws.seed_routing()
        ws.seed_evidence()
        ws.write_json("memory/evidence/todos/created-tasks.json", legacy_created_register())
        ws.write_json("memory/evidence/todos/review-queue.json", legacy_queue_register())
        cache = ws.write_fixture_json("cache.json", cache_document(tasks=[]))
        before = ws.snapshot()

        rc, envelope = self.preflight_run(ws, cache=cache)
        self.assertEqual(0, rc, envelope)
        created_state = register_state(envelope["data"], "created")
        queue_state = register_state(envelope["data"], "queue")
        self.assertEqual("legacy_read_only", created_state.get("state"))
        self.assertEqual(1, created_state.get("version"))
        self.assertEqual(1, created_state.get("count"))
        self.assertEqual("legacy_read_only", queue_state.get("state"))
        self.assertEqual(0, queue_state.get("count"))
        predecessors = envelope["data"]["predecessors"]
        for key in ("queue_entries", "created_entries", "legacy_read_only"):
            self.assertIsInstance(predecessors.get(key), list)
        legacy_text = json.dumps(predecessors["legacy_read_only"]).lower()
        self.assertIn("legacy-fp-1", legacy_text)
        self.assertIn("read_only", legacy_text)
        self.assertEqual(before, ws.snapshot())

        fake = ws.make_todoist()
        ws.acquire_lock("lease-1")
        snapshot = ws.snapshot()
        legacy_source = {"type": "email", "id": "legacy@example.org"}
        records = [
            decision(
                source=copy.deepcopy(legacy_source),
                action_ref={"action_id": "legacy-fp-1", "source": copy.deepcopy(legacy_source)},
            ),
            decision(source=copy.deepcopy(legacy_source)),
        ]
        for index, record in enumerate(records):
            with self.subTest(dispatch=index):
                record_file = self.decision_file(ws, record, f"legacy-decision-{index}.json")
                rc, envelope = self.dispatch_run(ws, record_file, fake)
                assert_rejected(self, rc, envelope)
        self.assertEqual(0, fake.call_count("create_task"))
        self.assertEqual(snapshot, ws.snapshot())

    def test_missing_registers_require_bootstrap_flag(self):
        ws = self.make_workspace("missing")
        ws.seed_routing()
        ws.seed_evidence()
        fake = ws.make_todoist()
        ws.acquire_lock("lease-1")
        snapshot = ws.snapshot()
        record = self.decision_file(ws, decision())
        rc, envelope = self.dispatch_run(ws, record, fake)
        assert_rejected(self, rc, envelope)
        self.assertEqual(0, fake.call_count("create_task"))
        self.assertFalse(ws.exists("memory/evidence/todos/created-tasks.json"))
        self.assertFalse(ws.exists("memory/evidence/todos/review-queue.json"))
        self.assertEqual(snapshot, ws.snapshot())

    def test_bootstrap_empty_registers_creates_v2_registers(self):
        ws = self.make_workspace("bootstrap")
        ws.seed_routing()
        ws.seed_evidence()
        fake = ws.make_todoist({"create_task": {"task_id": "task-boot-1"}})
        ws.acquire_lock("lease-1")
        record = self.decision_file(ws, decision())
        rc, envelope = self.dispatch_run(
            ws, record, fake, extra_args=("--bootstrap-empty-registers",)
        )
        self.assertEqual(0, rc, envelope)
        self.assertTrue(envelope["success"])
        self.assertEqual(1, fake.call_count("create_task"))
        queue_doc = ws.read_json("memory/evidence/todos/review-queue.json")
        created_doc = ws.read_json("memory/evidence/todos/created-tasks.json")
        self.assertIs(type(queue_doc["version"]), int)
        self.assertEqual(2, queue_doc["version"])
        self.assertEqual(2, created_doc["version"])
        self.assertEqual(1, len(queue_doc["entries"]))
        self.assertEqual(1, len(created_doc["entries"]))
        self.assertEqual("dispatched", queue_doc["entries"][0]["status"])
        self.assertEqual("task-boot-1", created_doc["entries"][0]["external_ref"]["task_id"])

    def test_one_missing_one_present_never_bootstraps(self):
        cases = [
            ("created-present", "memory/evidence/todos/created-tasks.json", "memory/evidence/todos/review-queue.json"),
            ("queue-present", "memory/evidence/todos/review-queue.json", "memory/evidence/todos/created-tasks.json"),
        ]
        for label, present_rel, missing_rel in cases:
            with self.subTest(case=label):
                ws = self.make_workspace(label)
                ws.seed_routing()
                ws.seed_evidence()
                ws.write_json(present_rel, v2_created() if "created" in present_rel else v2_queue())
                fake = ws.make_todoist()
                ws.acquire_lock("lease-1")
                snapshot = ws.snapshot()
                record = self.decision_file(ws, decision())
                rc, envelope = self.dispatch_run(
                    ws, record, fake, extra_args=("--bootstrap-empty-registers",)
                )
                assert_rejected(self, rc, envelope)
                self.assertEqual(0, fake.call_count("create_task"))
                self.assertFalse(ws.exists(missing_rel))
                self.assertEqual(snapshot, ws.snapshot())


if __name__ == "__main__":
    unittest.main()

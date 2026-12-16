"""Hermetic TDD tests for OI #190 FR-3: deterministic meeting finalize helper.

Exercises the plan/apply chain corrections validation -> builder+check ->
optional summary publish -> optional EVID render/insert, including idempotence,
conflict rejection and fail-closed error propagation on synthetic workspaces.
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from meeting_test_support import (
    FINALIZE_SCRIPT,
    acquire,
    copy_workspace_tree,
    corrections_path_for_raw,
    find_lock_root,
    register_document,
    release,
    run_script,
    seed_writer_workspace,
    snapshot_files,
    valid_record,
)

ENVELOPE_FIELDS = {"action", "success", "state", "message", "data", "error"}


class FinalizeIssue190Case(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lock_root = find_lock_root()
        if cls.lock_root is None:
            raise unittest.SkipTest(
                "trusted workspace-lock installation not available; set "
                "MEETING_DESK_WORKSPACE_LOCK_ROOT to an explicit installation")
        temporary = tempfile.TemporaryDirectory(prefix="meeting-oi190-finalize-template-")
        cls.addClassCleanup(temporary.cleanup)
        base = Path(temporary.name).resolve()
        cls.templates = {}
        for name, topic, project in (
                ("topic", "catalogue-topic", None),
                ("project", None, "catalogue-project"),
                ("unmapped", None, None)):
            template = base / name
            (template / "memory/references/topics/example").mkdir(parents=True)
            (template / "memory/references/topics/example/index.md").write_text(
                "# Synthetic entity reference\n", encoding="utf-8")
            for key, entries in (
                    ("topics", [{"id": "catalogue-topic", "title": "Synthetic"}]),
                    ("projects", [{"id": "catalogue-project", "title": "Synthetic"}])):
                path = template / f"memory/references/{key}/{key}.json"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps({key: entries}), encoding="utf-8")
            (template / "data").mkdir(parents=True)
            seed_writer_workspace(template, valid_record(6), topic_slug=topic,
                                  project_slug=project)
            cls.templates[name] = template

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="meeting-oi190-finalize-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.ref_path = "memory/references/topics/example/index.md"
        self.register_path = self.root / "memory/evidence/meetings/meetings.json"
        self.ownership_path = self.root / "data/meeting-desk/ownership.json"
        self.lease = f"lease-{uuid4().hex[:12]}"
        self.acquired = False
        self.entry = None

    # -- setup helpers ---------------------------------------------------
    def acquire(self):
        if not self.acquired:
            acquire(self.lock_root, self.root, self.lease)
            self.acquired = True
            self.addCleanup(release, self.lock_root, self.root, self.lease)
        return self.lease

    def prepare(self, *, topic="catalogue-topic", project=None, corrections=True):
        template_name = "topic" if topic else ("project" if project else "unmapped")
        copy_workspace_tree(self.templates[template_name], self.root)
        self.entry = register_document(self.root)["meetings"][0]
        self.meeting_id = self.entry["meeting_id"]
        self.summary_rel = self.entry["summary_path"]
        self.transcript_rel = self.entry["transcript_path"]
        self.raw_rel = self.entry["transcript_raw_path"]
        self.summary_path = self.root / self.summary_rel
        self.transcript_path = self.root / self.transcript_rel
        self.raw_path = self.root / self.raw_rel
        self.corrections_rel = corrections_path_for_raw(self.raw_rel)
        self.corrections_path = self.root / self.corrections_rel
        if corrections:
            self.write_corrections()
        return self.entry

    def write_corrections(self, data=None):
        if data is None:
            data = {
                "schema": "meeting-corrections/1",
                "pairs": [{"orig": "Robin", "corr": "Robin Example",
                           "cat": "entity", "ref": self.ref_path}],
                "unklar": [{"token": "synthetic", "why": "kein Beleg"}],
            }
        self.corrections_path.parent.mkdir(parents=True, exist_ok=True)
        self.corrections_path.write_text(
            json.dumps(data, ensure_ascii=False), encoding="utf-8", newline="\n")
        return self.corrections_path

    def write_summary_file(self, content=None):
        path = self.root / "data/new.summary.md"
        if content is None:
            content = ("---\ndocument_type: meeting-summary\n"
                       "meeting_id: \"ticnote-tn-900007\"\n---\n\n"
                       "# Curated summary\n\nBeschluss: freigeben. Müller.\n")
        path.write_text(content, encoding="utf-8", newline="\n")
        return path

    def write_evid_input(self, *, decisions=("Angebot freigeben", "Termin bestätigen"),
                         participants=None, tags=None, name="evid-input.json"):
        payload = {"decisions": list(decisions)}
        if participants is not None:
            payload["participants"] = list(participants)
        if tags is not None:
            payload["tags"] = list(tags)
        path = self.root / "data" / name
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8",
                        newline="\n")
        return path

    def mutate_register(self, mutate):
        document = register_document(self.root)
        mutate(document)
        self.register_path.write_text(
            json.dumps(document, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8", newline="\n")

    def call(self, *extra):
        args = ["--workspace", str(self.root), "--meeting-id", self.meeting_id,
                "--workspace-lock-root", str(self.lock_root), "--json", *extra]
        return run_script(FINALIZE_SCRIPT, args)

    def assert_envelope(self, envelope):
        self.assertEqual(set(envelope), ENVELOPE_FIELDS)

    def assert_finalize_success(self, code, envelope):
        self.assertEqual(code, 0, envelope)
        self.assert_envelope(envelope)
        self.assertEqual(envelope["action"], "meeting_finalize")
        self.assertTrue(envelope["success"], envelope)
        self.assertIsNone(envelope["error"])
        self.assertEqual(envelope["data"]["schema"], "meeting-finalize/1")

    def write_journal(self, relative, content):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8", newline="\n")
        return path

    def journal_dir(self):
        return self.root / "data/meeting-desk/journal"


class FinalizeSuccessTests(FinalizeIssue190Case):
    def test_plan_default_needs_no_lease_and_mutates_nothing(self):
        self.prepare()
        summary = self.write_summary_file()
        evid_input = self.write_evid_input(participants=["Robin Example"],
                                           tags=["budget", "q4"])
        before = snapshot_files(self.root)
        code, envelope, stderr = self.call(
            "--summary", str(summary), "--reviewed", "--evid-input", str(evid_input))
        self.assertEqual(code, 0, stderr)
        self.assert_finalize_success(code, envelope)
        data = envelope["data"]
        self.assertEqual(data["mode"], "dry-run")
        self.assertIsInstance(data["corrections"], dict)
        self.assertIsInstance(data["transcript"], dict)
        self.assertNotEqual(data.get("summary"), "skipped")
        self.assertNotEqual(data.get("evid"), "skipped")
        self.assertEqual(snapshot_files(self.root), before)

    def test_apply_requires_an_owned_lease_without_mutation(self):
        self.prepare()
        before = snapshot_files(self.root)
        code, envelope, _ = self.call("--apply")
        self.assertEqual(code, 2, envelope)
        self.assert_envelope(envelope)
        self.assertFalse(envelope["success"])
        self.assertIn("lease", envelope["message"].lower())
        self.assertEqual(snapshot_files(self.root), before)

        self.acquire()
        code, envelope, _ = self.call("--apply", "--lease-id", "foreign-lease")
        self.assertEqual(code, 2, envelope)
        self.assert_envelope(envelope)
        self.assertFalse(envelope["success"])
        self.assertIn("lease", envelope["message"].lower())
        self.assertEqual(snapshot_files(self.root), before)

    def test_apply_builds_and_verifies_transcript_with_skipped_optionals(self):
        self.prepare()
        before = snapshot_files(self.root)
        lease = self.acquire()
        code, envelope, stderr = self.call("--apply", "--lease-id", lease)
        self.assertEqual(code, 0, stderr)
        self.assert_finalize_success(code, envelope)
        data = envelope["data"]
        self.assertEqual(data["mode"], "apply")
        self.assertEqual(data["summary"], "skipped")
        self.assertEqual(data["evid"], "skipped")
        transcript = data["transcript"]
        self.assertEqual(transcript["corrections_count"], 1)
        self.assertEqual(transcript["unklar_count"], 1)
        self.assertIs(transcript["drift"], False)
        text = self.transcript_path.read_text(encoding="utf-8")
        self.assertIn("Robin Example", text)
        self.assertIn("[unklar:", text)
        after = snapshot_files(self.root)
        self.assertEqual(after[self.raw_rel], before[self.raw_rel])
        self.assertEqual(after[self.corrections_rel], before[self.corrections_rel])
        self.assertEqual(after[self.summary_rel], before[self.summary_rel])
        self.assertEqual(self.entry["summary_path"],
                         register_document(self.root)["meetings"][0]["summary_path"])

    def test_apply_chains_summary_reviewed_and_evid_block(self):
        self.prepare()
        self.mutate_register(lambda document: document["meetings"][0].update(
            content_status="provisional", review_recommended=True,
            review_reason="estimated-start; content-changed; source-requested"))
        journal_rel = "memory/evidence/topics/catalogue-topic/2026-10.md"
        existing_journal = (
            "# Monatsjournal 2026-10\n\n"
            "### [EVID-2026-10-18-01] Besprechung \"Alt\"\n"
            "* **Datum:** 2026-10-18\n")
        journal = self.write_journal(journal_rel, existing_journal)
        summary = self.write_summary_file()
        evid_input = self.write_evid_input(
            participants=["Robin Example", "Alex Example"],
            tags=["budget", "q4"])
        before = snapshot_files(self.root)
        lease = self.acquire()
        code, envelope, stderr = self.call(
            "--apply", "--lease-id", lease,
            "--summary", str(summary), "--reviewed",
            "--evid-input", str(evid_input))
        self.assertEqual(code, 0, f"{stderr} {envelope}")
        self.assert_finalize_success(code, envelope)
        data = envelope["data"]
        self.assertEqual(data["mode"], "apply")
        self.assertNotEqual(data["summary"], "skipped")
        self.assertNotEqual(data["evid"], "skipped")
        transcript = data["transcript"]
        self.assertEqual(transcript["corrections_count"], 1)
        self.assertEqual(transcript["unklar_count"], 1)
        self.assertIs(transcript["drift"], False)

        self.assertEqual(self.summary_path.read_bytes(), summary.read_bytes())
        entry = register_document(self.root)["meetings"][0]
        self.assertEqual(entry["content_status"], "curated")
        self.assertIs(entry["review_recommended"], False)
        self.assertEqual(entry["review_reason"], "estimated-start; source-requested")
        self.assertEqual(entry["summary_path"], self.summary_rel)
        self.assertEqual(entry["title"], "Synthetic fractional duration")

        after = snapshot_files(self.root)
        self.assertEqual(after[self.raw_rel], before[self.raw_rel])
        journal_text = journal.read_text(encoding="utf-8")
        self.assertTrue(journal_text.startswith(existing_journal))
        block = (
            "### [EVID-2026-10-18-02] Besprechung \"Synthetic fractional duration\"\n"
            "* **Datum:** 2026-10-18T17:45:10.25Z\n"
            "* **Teilnehmer:** Robin Example, Alex Example\n"
            f"* **Quelle:** Meeting (`meeting_id: {self.meeting_id}`, "
            f"`summary: {self.summary_rel}`)\n"
            "* **Wesentliche Beschlüsse:**\n"
            "  - Angebot freigeben\n"
            "  - Termin bestätigen\n"
            "* **Transkript:** `corrections_count: 1`, `unklar_count: 1`\n"
            "* **Tags:** `[meeting, catalogue-topic, budget, q4]`")
        self.assertIn(block, journal_text)
        self.assertEqual(journal_text.count(block), 1)
        self.assertEqual(data["evid"]["evid_id"], "EVID-2026-10-18-02")
        self.assertEqual(data["evid"]["journal"], journal_rel)
        self.assertIs(data["evid"]["changed"], True)

    def test_default_evid_id_skips_existing_entries(self):
        self.prepare()
        journal_rel = "memory/evidence/topics/catalogue-topic/2026-10.md"
        journal = self.write_journal(
            journal_rel,
            "### [EVID-2026-10-18-01] Besprechung \"Alt\"\n"
            "* **Datum:** 2026-10-18\n")
        evid_input = self.write_evid_input(decisions=["Freigabe"])
        lease = self.acquire()
        code, envelope, _ = self.call(
            "--apply", "--lease-id", lease, "--evid-input", str(evid_input))
        self.assertEqual(code, 0, envelope)
        self.assert_finalize_success(code, envelope)
        self.assertEqual(envelope["data"]["evid"]["evid_id"],
                         "EVID-2026-10-18-02")
        self.assertIn("### [EVID-2026-10-18-02] Besprechung",
                      journal.read_text(encoding="utf-8"))

    def test_evid_participants_default_to_register(self):
        self.prepare()
        evid_input = self.write_evid_input(decisions=["Freigabe"])
        lease = self.acquire()
        code, envelope, _ = self.call(
            "--apply", "--lease-id", lease, "--evid-input", str(evid_input))
        self.assertEqual(code, 0, envelope)
        self.assert_finalize_success(code, envelope)
        journal_rel = "memory/evidence/topics/catalogue-topic/2026-10.md"
        text = (self.root / journal_rel).read_text(encoding="utf-8")
        self.assertIn("* **Teilnehmer:** robin@example.invalid", text)

    def test_evid_participants_fall_back_to_unbekannt(self):
        self.prepare()
        self.mutate_register(lambda document: document["meetings"][0].update(
            participants=[]))
        evid_input = self.write_evid_input(decisions=["Freigabe"])
        lease = self.acquire()
        code, envelope, _ = self.call(
            "--apply", "--lease-id", lease, "--evid-input", str(evid_input))
        self.assertEqual(code, 0, envelope)
        self.assert_finalize_success(code, envelope)
        journal_rel = "memory/evidence/topics/catalogue-topic/2026-10.md"
        text = (self.root / journal_rel).read_text(encoding="utf-8")
        self.assertIn("* **Teilnehmer:** unbekannt", text)


class FinalizeEvidTests(FinalizeIssue190Case):
    def test_evid_idempotence_and_conflict_rejection(self):
        self.prepare()
        journal_rel = "memory/evidence/topics/catalogue-topic/2026-10.md"
        evid_input = self.write_evid_input(decisions=["Beschluss A"])
        lease = self.acquire()
        args = ["--apply", "--lease-id", lease,
                "--evid-input", str(evid_input),
                "--evid-id", "EVID-2026-10-18-07"]
        code, envelope, stderr = self.call(*args)
        self.assertEqual(code, 0, f"{stderr} {envelope}")
        self.assert_finalize_success(code, envelope)
        journal = self.root / journal_rel
        self.assertTrue(journal.is_file())
        first_bytes = journal.read_bytes()
        self.assertIn(b"### [EVID-2026-10-18-07] Besprechung", first_bytes)
        self.assertEqual(envelope["data"]["evid"]["evid_id"],
                         "EVID-2026-10-18-07")
        self.assertEqual(envelope["data"]["evid"]["journal"], journal_rel)
        self.assertIs(envelope["data"]["evid"]["changed"], True)

        code, envelope, _ = self.call(*args)
        self.assertEqual(code, 0, envelope)
        self.assert_finalize_success(code, envelope)
        self.assertIs(envelope["data"]["evid"]["changed"], False)
        self.assertEqual(journal.read_bytes(), first_bytes)

        conflict_input = self.write_evid_input(
            decisions=["Ganz anderer Beschluss"], name="evid-conflict.json")
        code, envelope, _ = self.call(
            "--apply", "--lease-id", lease, "--evid-input", str(conflict_input),
            "--evid-id", "EVID-2026-10-18-07")
        self.assertEqual(code, 2, envelope)
        self.assert_envelope(envelope)
        self.assertFalse(envelope["success"])
        self.assertEqual(journal.read_bytes(), first_bytes)

        for invalid_id in ("EVID-2026-10-19-01", "not-an-evid"):
            with self.subTest(evid_id=invalid_id):
                code, envelope, _ = self.call(
                    "--apply", "--lease-id", lease,
                    "--evid-input", str(evid_input), "--evid-id", invalid_id)
                self.assertEqual(code, 2, envelope)
                self.assert_envelope(envelope)
                self.assertFalse(envelope["success"])
                self.assertEqual(journal.read_bytes(), first_bytes)

    def test_project_journal_target(self):
        entry = self.prepare(topic=None, project="catalogue-project")
        self.assertEqual(entry["topic_slug"], None)
        self.assertEqual(entry["project_slug"], "catalogue-project")
        evid_input = self.write_evid_input(decisions=["Projektbeschluss"],
                                           tags=["extra"])
        lease = self.acquire()
        code, envelope, _ = self.call(
            "--apply", "--lease-id", lease, "--evid-input", str(evid_input))
        self.assertEqual(code, 0, envelope)
        self.assert_finalize_success(code, envelope)
        journal_rel = "memory/evidence/projects/catalogue-project/2026-10.md"
        self.assertEqual(envelope["data"]["evid"]["journal"], journal_rel)
        text = (self.root / journal_rel).read_text(encoding="utf-8")
        self.assertIn("* **Tags:** `[meeting, catalogue-project, extra]`", text)

    def test_topic_precedence_over_project(self):
        self.prepare()
        self.mutate_register(lambda document: document["meetings"][0].update(
            project_slug="catalogue-project"))
        evid_input = self.write_evid_input(decisions=["Topic-Beschluss"],
                                           tags=["extra"])
        lease = self.acquire()
        code, envelope, _ = self.call(
            "--apply", "--lease-id", lease, "--evid-input", str(evid_input))
        self.assertEqual(code, 0, envelope)
        self.assert_finalize_success(code, envelope)
        journal_rel = "memory/evidence/topics/catalogue-topic/2026-10.md"
        self.assertEqual(envelope["data"]["evid"]["journal"], journal_rel)
        self.assertTrue((self.root / journal_rel).is_file())
        self.assertFalse((self.root / "memory/evidence/projects/catalogue-project/"
                          "2026-10.md").exists())
        text = (self.root / journal_rel).read_text(encoding="utf-8")
        self.assertIn("* **Tags:** `[meeting, catalogue-topic, extra]`", text)

    def test_unmapped_requires_explicit_journal_in_canonical_zone(self):
        entry = self.prepare(topic=None, project=None)
        self.assertEqual(entry["topic_slug"], None)
        self.assertEqual(entry["project_slug"], None)
        self.assertEqual(entry["classification_status"], "unmapped")
        evid_input = self.write_evid_input(decisions=["Unmapped-Beschluss"])
        lease = self.acquire()
        target_rel = "memory/evidence/meetings/unrouted/2026-10.md"
        target = self.root / target_rel

        code, envelope, _ = self.call(
            "--apply", "--lease-id", lease, "--evid-input", str(evid_input))
        self.assertEqual(code, 2, envelope)
        self.assert_envelope(envelope)
        self.assertFalse(envelope["success"])
        self.assertFalse(target.exists())

        code, envelope, _ = self.call(
            "--apply", "--lease-id", lease, "--evid-input", str(evid_input),
            "--journal", "outside.md")
        self.assertEqual(code, 2, envelope)
        self.assertFalse(envelope["success"])
        self.assertFalse((self.root / "outside.md").exists())

        code, envelope, _ = self.call(
            "--apply", "--lease-id", lease, "--evid-input", str(evid_input),
            "--journal", target_rel)
        self.assertEqual(code, 0, envelope)
        self.assert_finalize_success(code, envelope)
        self.assertEqual(envelope["data"]["evid"]["journal"], target_rel)
        text = target.read_text(encoding="utf-8")
        self.assertIn("### [EVID-2026-10-18-01] Besprechung", text)
        self.assertIn("- Unmapped-Beschluss", text)

    def test_default_evid_rerun_is_idempotent_and_changed_input_rejects(self):
        self.prepare()
        journal_rel = "memory/evidence/topics/catalogue-topic/2026-10.md"
        journal = self.root / journal_rel
        evid_input = self.write_evid_input(decisions=["Beschluss A"])
        lease = self.acquire()
        args = ["--apply", "--lease-id", lease, "--evid-input", str(evid_input)]
        code, envelope, stderr = self.call(*args)
        self.assertEqual(code, 0, f"{stderr} {envelope}")
        self.assert_finalize_success(code, envelope)
        self.assertEqual(envelope["data"]["evid"]["evid_id"], "EVID-2026-10-18-01")
        self.assertEqual(envelope["data"]["evid"]["journal"], journal_rel)
        self.assertIs(envelope["data"]["evid"]["changed"], True)
        first_bytes = journal.read_bytes()
        first_snapshot = snapshot_files(self.root)

        code, envelope, stderr = self.call(*args)
        self.assertEqual(code, 0, f"{stderr} {envelope}")
        self.assert_finalize_success(code, envelope)
        self.assertEqual(envelope["data"]["evid"]["evid_id"], "EVID-2026-10-18-01")
        self.assertEqual(envelope["data"]["evid"]["journal"], journal_rel)
        self.assertIs(envelope["data"]["evid"]["changed"], False)
        self.assertEqual(journal.read_bytes(), first_bytes)
        self.assertEqual(snapshot_files(self.root), first_snapshot)

        changed_input = self.write_evid_input(decisions=["Ganz anderer Beschluss"],
                                              name="evid-changed.json")
        conflict_before = snapshot_files(self.root)
        code, envelope, _ = self.call(
            "--apply", "--lease-id", lease, "--evid-input", str(changed_input))
        self.assertEqual(code, 2, envelope)
        self.assert_envelope(envelope)
        self.assertFalse(envelope["success"])
        self.assertEqual(journal.read_bytes(), first_bytes)
        self.assertEqual(snapshot_files(self.root), conflict_before)

    def test_default_evid_id_avoids_ids_in_other_day_journals(self):
        self.prepare()
        self.write_journal(
            "memory/evidence/projects/catalogue-project/2026-10.md",
            "### [EVID-2026-10-18-01] Besprechung \"Anderes Projekt\"\n"
            "* **Datum:** 2026-10-18\n")
        self.write_journal(
            "memory/evidence/meetings/unrouted/2026-10.md",
            "### [EVID-2026-10-18-02] Besprechung \"Unrouted\"\n"
            "* **Datum:** 2026-10-18\n")
        evid_input = self.write_evid_input(decisions=["Freigabe"])
        lease = self.acquire()
        code, envelope, _ = self.call(
            "--apply", "--lease-id", lease, "--evid-input", str(evid_input))
        self.assertEqual(code, 0, envelope)
        self.assert_finalize_success(code, envelope)
        self.assertEqual(envelope["data"]["evid"]["evid_id"], "EVID-2026-10-18-03")

    def test_explicit_evid_id_cross_journal_collision_and_identical_noop(self):
        self.prepare()
        evid_input = self.write_evid_input(decisions=["Beschluss"])
        lease = self.acquire()
        evid_id = "EVID-2026-10-18-05"
        other_rel = "memory/evidence/projects/catalogue-project/2026-10.md"
        other = self.write_journal(
            other_rel,
            f"### [{evid_id}] Besprechung \"Fremd\"\n"
            "* **Datum:** 2026-10-18\n"
            "* **Quelle:** Meeting (`meeting_id: other-meeting`, `summary: x`)\n")
        before = snapshot_files(self.root)
        code, envelope, _ = self.call(
            "--apply", "--lease-id", lease, "--evid-input", str(evid_input),
            "--evid-id", evid_id)
        self.assertEqual(code, 2, envelope)
        self.assert_envelope(envelope)
        self.assertFalse(envelope["success"])
        self.assertEqual(snapshot_files(self.root), before)
        self.assertEqual(other.read_text(encoding="utf-8").count(evid_id), 1)

        other.unlink()
        target_rel = "memory/evidence/topics/catalogue-topic/2026-10.md"
        target = self.root / target_rel
        code, envelope, _ = self.call(
            "--apply", "--lease-id", lease, "--evid-input", str(evid_input),
            "--evid-id", evid_id)
        self.assertEqual(code, 0, envelope)
        self.assert_finalize_success(code, envelope)
        self.assertEqual(envelope["data"]["evid"]["journal"], target_rel)
        first_bytes = target.read_bytes()
        moved = self.root / other_rel
        moved.parent.mkdir(parents=True, exist_ok=True)
        moved.write_bytes(first_bytes)
        target.unlink()

        code, envelope, _ = self.call(
            "--apply", "--lease-id", lease, "--evid-input", str(evid_input),
            "--evid-id", evid_id)
        self.assertEqual(code, 0, envelope)
        self.assert_finalize_success(code, envelope)
        self.assertEqual(envelope["data"]["evid"]["evid_id"], evid_id)
        self.assertEqual(envelope["data"]["evid"]["journal"], other_rel)
        self.assertIs(envelope["data"]["evid"]["changed"], False)
        self.assertEqual(moved.read_bytes(), first_bytes)
        self.assertFalse(target.exists())

    def test_journal_path_must_be_canonical_month_and_not_registered_artifact(self):
        self.prepare(topic=None, project=None)
        evid_input = self.write_evid_input(decisions=["Beschluss"])
        lease = self.acquire()
        base_args = ["--apply", "--lease-id", lease, "--evid-input", str(evid_input)]

        owned_journal_rel = "memory/evidence/meetings/unrouted/2026-10.md"
        ownership = json.loads(self.ownership_path.read_text(encoding="utf-8"))
        ownership["files"].append({
            "path": owned_journal_rel, "meeting_id": self.meeting_id,
            "sha256": "0" * 64, "bytes": 1, "kind": "summary",
            "writer_version": "meeting-desk/1",
            "written_at": "2026-10-21T00:00:00Z"})
        self.ownership_path.write_text(
            json.dumps(ownership, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8", newline="\n")
        cases = {
            "summary-path": self.summary_rel,
            "transcript-path": self.transcript_rel,
            "raw-path": self.raw_rel,
            "ownership-path": owned_journal_rel,
            "wrong-month": "memory/evidence/meetings/unrouted/2026-11.md",
            "non-monthly": "memory/evidence/meetings/unrouted/notes.md",
        }
        before = snapshot_files(self.root)
        for label, journal in cases.items():
            with self.subTest(label=label):
                code, envelope, _ = self.call(*base_args, "--journal", journal)
                self.assertEqual(code, 2, envelope)
                self.assert_envelope(envelope)
                self.assertFalse(envelope["success"])
                self.assertEqual(snapshot_files(self.root), before)

    def test_mode_irrelevant_flags_are_rejected_without_mutation(self):
        self.prepare()
        journal_rel = "memory/evidence/topics/catalogue-topic/2026-10.md"
        before = snapshot_files(self.root)
        cases = {
            "reviewed-without-summary": ("--reviewed",),
            "evid-id-without-input": ("--evid-id", "EVID-2026-10-18-01"),
            "journal-without-input": ("--journal", journal_rel),
        }
        for label, extra in cases.items():
            with self.subTest(label=label):
                code, envelope, _ = self.call(*extra)
                self.assertEqual(code, 2, envelope)
                self.assert_envelope(envelope)
                self.assertFalse(envelope["success"])
                self.assertEqual(snapshot_files(self.root), before)


class FinalizeFailClosedTests(FinalizeIssue190Case):
    def test_invalid_corrections_and_missing_raw_fail_before_mutation(self):
        self.prepare(corrections=False)
        summary = self.write_summary_file()
        evid_input = self.write_evid_input()
        lease = self.acquire()

        # Missing corrections file.
        self.corrections_path.unlink(missing_ok=True)
        before = snapshot_files(self.root)
        code, envelope, _ = self.call(
            "--apply", "--lease-id", lease, "--summary", str(summary),
            "--reviewed", "--evid-input", str(evid_input))
        self.assertEqual(code, 2, envelope)
        self.assert_envelope(envelope)
        self.assertFalse(envelope["success"])
        self.assertEqual(snapshot_files(self.root), before)

        # Corrections file referring to a missing workspace document.
        self.write_corrections({
            "schema": "meeting-corrections/1",
            "pairs": [{"orig": "Robin", "corr": "Robin Example",
                       "cat": "entity",
                       "ref": "memory/references/topics/missing.md"}],
        })
        before = snapshot_files(self.root)
        code, envelope, _ = self.call(
            "--apply", "--lease-id", lease, "--summary", str(summary),
            "--reviewed", "--evid-input", str(evid_input))
        self.assertEqual(code, 2, envelope)
        self.assertFalse(envelope["success"])
        self.assertEqual(snapshot_files(self.root), before)

        # Unsupported corrections schema / overlap.
        self.write_corrections({"schema": "meeting-corrections/2"})
        before = snapshot_files(self.root)
        code, envelope, _ = self.call("--apply", "--lease-id", lease)
        self.assertEqual(code, 2, envelope)
        self.assertFalse(envelope["success"])
        self.assertEqual(snapshot_files(self.root), before)

        self.write_corrections()
        self.raw_path.unlink()
        before = snapshot_files(self.root)
        code, envelope, _ = self.call(
            "--apply", "--lease-id", lease, "--summary", str(summary),
            "--reviewed", "--evid-input", str(evid_input))
        self.assertEqual(code, 2, envelope)
        self.assertFalse(envelope["success"])
        self.assertEqual(snapshot_files(self.root), before)

    def test_bad_evid_input_and_unverified_summary_fail_closed(self):
        self.prepare()
        lease = self.acquire()
        journal = self.root / "memory/evidence/topics/catalogue-topic/2026-10.md"
        bad_payloads = {
            "invalid-json": "{not json",
            "empty-decisions": json.dumps({"decisions": []}),
            "not-list": json.dumps({"decisions": "nope"}),
            "missing-decisions": json.dumps({"participants": ["A"]}),
        }
        for label, payload in bad_payloads.items():
            with self.subTest(label=label):
                path = self.root / "data" / f"{label}.json"
                path.write_text(payload, encoding="utf-8")
                code, envelope, _ = self.call(
                    "--apply", "--lease-id", lease, "--evid-input", str(path),
                    "--evid-id", "EVID-2026-10-18-08")
                self.assertEqual(code, 2, envelope)
                self.assert_envelope(envelope)
                self.assertFalse(envelope["success"])
                self.assertFalse(journal.exists())

        # EVID rendering requires an existing, canonical summary_path file.
        evid_input = self.write_evid_input(decisions=["Beschluss"])
        self.summary_path.unlink()
        code, envelope, _ = self.call(
            "--apply", "--lease-id", lease, "--evid-input", str(evid_input))
        self.assertEqual(code, 2, envelope)
        self.assert_envelope(envelope)
        self.assertFalse(envelope["success"])
        self.assertFalse(journal.exists())

    def test_open_journal_returns_recovery_required_exit_three(self):
        self.prepare()
        self.journal_dir().mkdir(parents=True, exist_ok=True)
        note = self.journal_dir() / "human-note.txt"
        note.write_bytes(b"foreign\n")
        before = snapshot_files(self.root)
        lease = self.acquire()
        code, envelope, _ = self.call("--apply", "--lease-id", lease)
        self.assertEqual(code, 3, envelope)
        self.assert_envelope(envelope)
        self.assertFalse(envelope["success"])
        self.assertEqual(envelope["state"], "RecoveryRequired")
        self.assertEqual(snapshot_files(self.root), before)


if __name__ == "__main__":
    unittest.main()

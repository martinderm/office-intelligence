"""Hermetic TDD tests for OI #190 FR-1: ingest_meeting.py CLI subcommands.

Covers ``--publish-summary`` / ``--retitle`` plan/apply/lease/envelope semantics
and the clean review-completion status (``curated`` plus deduplicated
``content-changed``). Every workspace is synthetic and temporary.
"""
from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from meeting_test_support import (
    acquire,
    copy_workspace_tree,
    find_lock_root,
    load_writer,
    read_json,
    register_document,
    release,
    run_cli,
    seed_writer_workspace,
    snapshot_files,
    valid_record,
)

ENVELOPE_FIELDS = {"action", "success", "state", "message", "data", "error"}


class IngestCliCase(unittest.TestCase):
    REPLACEMENT_SUMMARY = (
        "---\ndocument_type: meeting-summary\nstatus: provisional\n"
        "meeting_id: \"ticnote-tn-900007\"\n---\n\n"
        "# Reviewed summary\n\nBeschluss: freigeben. Umlaut: Müller, 日本語.\n")

    @classmethod
    def setUpClass(cls):
        cls.lock_root = find_lock_root()
        if cls.lock_root is None:
            raise unittest.SkipTest(
                "trusted workspace-lock installation not available; set "
                "MEETING_DESK_WORKSPACE_LOCK_ROOT to an explicit installation")
        cls.writer = load_writer()
        temporary = tempfile.TemporaryDirectory(prefix="meeting-oi190-cli-template-")
        cls.addClassCleanup(temporary.cleanup)
        template = Path(temporary.name).resolve()
        (template / "memory/evidence/meetings").mkdir(parents=True)
        (template / "memory/references/topics").mkdir(parents=True)
        (template / "memory/references/topics/topics.json").write_text(
            json.dumps({"topics": [{"id": "catalogue-topic", "title": "Synthetic"}]}),
            encoding="utf-8")
        (template / "data").mkdir(parents=True)
        seed_writer_workspace(template, valid_record(6), topic_slug="catalogue-topic")
        cls.template = template

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="meeting-oi190-cli-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        copy_workspace_tree(self.template, self.root)
        self.register_path = self.root / "memory/evidence/meetings/meetings.json"
        self.ownership_path = self.root / "data/meeting-desk/ownership.json"
        self.lease = f"lease-{uuid4().hex[:12]}"
        self.acquired = False
        self.record = valid_record(6)
        self.entry = register_document(self.root)["meetings"][0]
        self.meeting_id = self.entry["meeting_id"]
        self.summary_rel = self.entry["summary_path"]
        self.transcript_rel = self.entry["transcript_path"]
        self.raw_rel = self.entry["transcript_raw_path"]

    # -- helpers ---------------------------------------------------------
    def acquire(self):
        if not self.acquired:
            acquire(self.lock_root, self.root, self.lease)
            self.acquired = True
            self.addCleanup(release, self.lock_root, self.root, self.lease)
        return self.lease



    def call(self, args, *, stdin=None, env=None):
        return run_cli(self.lock_root, args, stdin=stdin, env=env)

    def assert_envelope(self, envelope):
        self.assertEqual(set(envelope), ENVELOPE_FIELDS)

    def assert_success(self, envelope, code, state=None):
        self.assertEqual(code, 0, envelope)
        self.assert_envelope(envelope)
        self.assertTrue(envelope["success"], envelope)
        self.assertIsNone(envelope["error"])
        if state is not None:
            self.assertEqual(envelope["state"], state)

    def assert_rejected(self, code, envelope, *, message_has=None):
        self.assertEqual(code, 2, envelope)
        self.assert_envelope(envelope)
        self.assertFalse(envelope["success"], envelope)
        self.assertEqual(envelope["state"], "Rejected")
        self.assertIsNotNone(envelope["error"])
        self.assertNotIn("unrecognized arguments", envelope["message"].lower())
        if message_has:
            self.assertIn(message_has.lower(), envelope["message"].lower())

    def write_summary_file(self, content=None, name="replacement.summary.md"):
        path = self.root / "data" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_bytes((self.REPLACEMENT_SUMMARY if content is None
                              else content).encode("utf-8"))
        return path

    def mutate_register(self, mutate):
        document = register_document(self.root)
        mutate(document)
        self.register_path.write_text(
            json.dumps(document, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8", newline="\n")

    def journal_dir(self):
        return self.root / "data/meeting-desk/journal"

    @staticmethod
    def title_line(data: bytes) -> str:
        return next(line for line in data.decode("utf-8").splitlines()
                    if line.startswith("title:"))

    def publish_args(self, summary, *extra):
        return ["--publish-summary", "--meeting-id", self.meeting_id,
                "--summary", str(summary), "--workspace", str(self.root), *extra]

    def retitle_args(self, title, *extra):
        return ["--retitle", "--meeting-id", self.meeting_id,
                "--title", title, "--workspace", str(self.root), *extra]


class PublishSummaryCliTests(IngestCliCase):
    def test_default_plan_and_dry_run_need_no_lease_and_write_nothing(self):
        summary = self.write_summary_file()
        before = snapshot_files(self.root)
        for extra in ((), ("--dry-run",)):
            with self.subTest(extra=extra):
                code, envelope, stderr = self.call(self.publish_args(summary, *extra))
                self.assertEqual(code, 0, stderr)
                self.assert_success(envelope, code, "DryRun")
                self.assertTrue(envelope["data"]["changed"])
                plan = envelope["data"]["plan"]
                self.assertEqual(plan["action"], "publish_summary")
                self.assertEqual(plan["meeting_id"], self.meeting_id)
                self.assertEqual(plan["paths"], {"summary_path": self.summary_rel})
                self.assertEqual(snapshot_files(self.root), before)

    def test_apply_requires_an_owned_lease_without_mutation(self):
        summary = self.write_summary_file()
        before = snapshot_files(self.root)
        code, envelope, _ = self.call(self.publish_args(summary, "--apply"))
        self.assert_rejected(code, envelope, message_has="lease")
        self.assertEqual(snapshot_files(self.root), before)

        self.acquire()
        code, envelope, _ = self.call(
            self.publish_args(summary, "--apply", "--lease-id", "foreign-lease"))
        self.assert_rejected(code, envelope, message_has="lease")
        self.assertEqual(snapshot_files(self.root), before)

    def test_apply_with_owned_lease_replaces_summary_only(self):
        summary = self.write_summary_file()
        before = snapshot_files(self.root)
        owners_before = {item["path"]: item
                         for item in read_json(self.ownership_path)["files"]}
        entry_before = copy.deepcopy(self.entry)
        lease = self.acquire()
        code, envelope, stderr = self.call(
            self.publish_args(summary, "--apply", "--lease-id", lease))
        self.assertEqual(code, 0, stderr)
        self.assert_success(envelope, code, "Applied")
        self.assertTrue(envelope["data"]["changed"])
        self.assertEqual(envelope["data"]["paths"], {"summary_path": self.summary_rel})

        after = snapshot_files(self.root)
        self.assertEqual(after[self.summary_rel], summary.read_bytes())
        self.assertEqual(after[self.transcript_rel], before[self.transcript_rel])
        self.assertEqual(after[self.raw_rel], before[self.raw_rel])
        owners_after = {item["path"]: item
                        for item in read_json(self.ownership_path)["files"]}
        for relative in (self.transcript_rel, self.raw_rel):
            self.assertEqual(owners_after[relative], owners_before[relative])
        self.assertNotEqual(owners_after[self.summary_rel]["sha256"],
                            owners_before[self.summary_rel]["sha256"])
        entry_after = register_document(self.root)["meetings"][0]
        stable = lambda item: {k: v for k, v in item.items()
                               if k not in {"content_status", "review_recommended",
                                            "review_reason", "last_synced_at"}}
        self.assertEqual(stable(entry_after), stable(entry_before))
        self.assertEqual(entry_after["content_status"], "provisional")
        self.assertTrue(entry_after["review_recommended"])
        self.assertIn("content-changed", entry_after["review_reason"].split("; "))

    def test_review_reason_content_changed_is_deduplicated_on_append(self):
        def seed(document):
            entry = document["meetings"][0]
            entry["review_reason"] = ("estimated-start; content-changed; "
                                      "source-requested; content-changed")
            entry["review_recommended"] = True
            entry["content_status"] = "provisional"
        self.mutate_register(seed)
        summary = self.write_summary_file()
        lease = self.acquire()
        code, envelope, _ = self.call(
            self.publish_args(summary, "--apply", "--lease-id", lease))
        self.assert_success(envelope, code, "Applied")
        entry = register_document(self.root)["meetings"][0]
        self.assertEqual(entry["review_reason"],
                         "estimated-start; content-changed; source-requested")
        self.assertTrue(entry["review_recommended"])
        self.assertEqual(entry["content_status"], "provisional")

    def test_reviewed_apply_transitions_to_curated_and_removes_content_changed(self):
        def seed(document):
            entry = document["meetings"][0]
            entry["review_reason"] = "estimated-start; content-changed; source-requested"
            entry["review_recommended"] = True
            entry["content_status"] = "provisional"
        self.mutate_register(seed)
        summary = self.write_summary_file()
        lease = self.acquire()
        code, envelope, _ = self.call(
            self.publish_args(summary, "--apply", "--reviewed", "--lease-id", lease))
        self.assert_success(envelope, code, "Applied")
        entry = register_document(self.root)["meetings"][0]
        self.assertEqual(entry["content_status"], "curated")
        self.assertIs(entry["review_recommended"], False)
        self.assertEqual(entry["review_reason"], "estimated-start; source-requested")
        self.assertEqual((self.root / self.summary_rel).read_bytes(),
                         summary.read_bytes())

    def test_reviewed_identical_bytes_applies_register_only_transition(self):
        current = (self.root / self.summary_rel).read_bytes()
        summary = self.write_summary_file(current, "current.summary.md")
        self.mutate_register(lambda document: document["meetings"][0].update(
            content_status="provisional", review_recommended=True,
            review_reason="estimated-start; content-changed; source-requested"))
        owners_before = {item["path"]: item
                         for item in read_json(self.ownership_path)["files"]}
        before = snapshot_files(self.root)
        lease = self.acquire()
        code, envelope, _ = self.call(
            self.publish_args(summary, "--apply", "--reviewed", "--lease-id", lease))
        self.assert_success(envelope, code, "Applied")
        entry = register_document(self.root)["meetings"][0]
        self.assertEqual(entry["content_status"], "curated")
        self.assertIs(entry["review_recommended"], False)
        self.assertEqual(entry["review_reason"], "estimated-start; source-requested")
        after = snapshot_files(self.root)
        self.assertEqual(after[self.summary_rel], before[self.summary_rel])
        owners_after = {item["path"]: item
                        for item in read_json(self.ownership_path)["files"]}
        self.assertEqual(owners_after[self.summary_rel],
                         owners_before[self.summary_rel])

    def test_curated_status_survives_unchanged_reingest_and_resets_on_change(self):
        current = (self.root / self.summary_rel).read_bytes()
        summary = self.write_summary_file(current, "current.summary.md")
        lease = self.acquire()
        code, envelope, _ = self.call(
            self.publish_args(summary, "--apply", "--reviewed", "--lease-id", lease))
        self.assert_success(envelope, code, "Applied")
        self.assertEqual(register_document(self.root)["meetings"][0]["content_status"],
                         "curated")

        envelope = self.writer.ingest_record(
            self.record, workspace_root=self.root, lease_id=lease,
            trusted_workspace_lock_root=self.lock_root,
            topic_slug="catalogue-topic")
        self.assertTrue(envelope["success"], envelope)
        self.assertEqual(envelope["state"], "Unchanged")
        entry = register_document(self.root)["meetings"][0]
        self.assertEqual(entry["content_status"], "curated")
        self.assertIs(entry["review_recommended"], False)

        changed_record = copy.deepcopy(self.record)
        changed_record["artifacts"]["summary_md"] = "Changed generated summary.\n"
        envelope = self.writer.ingest_record(
            changed_record, workspace_root=self.root, lease_id=lease,
            trusted_workspace_lock_root=self.lock_root,
            topic_slug="catalogue-topic")
        self.assertTrue(envelope["success"], envelope)
        self.assertEqual(envelope["state"], "Applied")
        entry = register_document(self.root)["meetings"][0]
        self.assertEqual(entry["content_status"], "provisional")
        self.assertTrue(entry["review_recommended"])
        self.assertIn("content-changed", entry["review_reason"].split("; "))

    def test_invalid_or_missing_summary_is_rejected_before_mutation(self):
        lease = self.acquire()
        directory = self.root / "data/a-directory"
        directory.mkdir()
        cases = {
            "missing": (self.root / "data/does-not-exist.md", "summary"),
            "directory": (directory, "summary"),
            "empty": (self.write_summary_file("", "empty.md"), "summary"),
            "control": (self.write_summary_file("ok\x00nul\n", "control.md"), "content"),
            "invalid_utf8": (self.write_summary_file(b"\xff\xfebroken", "bad.md"),
                             "utf"),
        }
        before = snapshot_files(self.root)
        for label, (path, needle) in cases.items():
            with self.subTest(label=label):
                code, envelope, _ = self.call(
                    self.publish_args(path, "--apply", "--lease-id", lease))
                self.assert_rejected(code, envelope)
                self.assertIn(needle, envelope["message"].lower(), envelope)
                self.assertEqual(snapshot_files(self.root), before)

    def test_unknown_meeting_and_human_edited_summary_are_rejected(self):
        summary = self.write_summary_file()
        before = snapshot_files(self.root)
        code, envelope, _ = self.call(
            ["--publish-summary", "--meeting-id", "ticnote-missing",
             "--summary", str(summary), "--workspace", str(self.root)])
        self.assert_rejected(code, envelope, message_has="meeting")
        self.assertEqual(snapshot_files(self.root), before)

        target = self.root / self.summary_rel
        target.write_bytes(b"human edited summary\n")
        before = snapshot_files(self.root)
        lease = self.acquire()
        code, envelope, _ = self.call(
            self.publish_args(summary, "--apply", "--lease-id", lease))
        self.assert_rejected(code, envelope, message_has="owned")
        self.assertEqual(snapshot_files(self.root), before)

    def test_dry_run_apply_conflict_and_incompatible_modes_are_rejected(self):
        summary = self.write_summary_file()
        record_path = self.root / "data/record.json"
        record_path.write_text(json.dumps(valid_record(1)), encoding="utf-8")
        before = snapshot_files(self.root)
        # Baseline: the new subcommand itself must be accepted.
        code, envelope, _ = self.call(self.publish_args(summary, "--dry-run"))
        self.assert_success(envelope, code, "DryRun")

        code, envelope, _ = self.call(
            self.publish_args(summary, "--dry-run", "--apply"))
        self.assert_rejected(code, envelope)

        for label, extra in (
                ("record", ("--record", str(record_path))),
                ("local", ("--local",)),
                ("inspect", ("--inspect",)),
                ("recover", ("--recover",)),
                ("capabilities", ("--capabilities",)),
                ("retitle", ("--retitle", "--title", "Other"))):
            with self.subTest(mode=label):
                code, envelope, _ = self.call(self.publish_args(summary, *extra))
                self.assert_rejected(code, envelope)
                self.assertEqual(snapshot_files(self.root), before)

        # The retitle subcommand rejects the same incompatible modes and
        # --dry-run/--apply in one call.
        code, envelope, _ = self.call(self.retitle_args("Neu", "--dry-run"))
        self.assert_success(envelope, code, "DryRun")
        code, envelope, _ = self.call(self.retitle_args("Neu", "--dry-run", "--apply"))
        self.assert_rejected(code, envelope)
        for label, extra in (
                ("record", ("--record", str(record_path))),
                ("local", ("--local",)),
                ("inspect", ("--inspect",)),
                ("recover", ("--recover",)),
                ("capabilities", ("--capabilities",)),
                ("publish", ("--publish-summary", "--summary", str(summary)))):
            with self.subTest(mode=f"retitle-{label}"):
                code, envelope, _ = self.call(self.retitle_args("Neu", *extra))
                self.assert_rejected(code, envelope)

    def test_missing_subcommand_arguments_are_rejected(self):
        summary = self.write_summary_file()
        before = snapshot_files(self.root)
        for label, args in (
                ("publish-no-summary",
                 ["--publish-summary", "--meeting-id", self.meeting_id,
                  "--workspace", str(self.root)]),
                ("publish-no-id",
                 ["--publish-summary", "--summary", str(summary),
                  "--workspace", str(self.root)]),
                ("retitle-no-title",
                 ["--retitle", "--meeting-id", self.meeting_id,
                  "--workspace", str(self.root)]),
                ("retitle-no-id",
                 ["--retitle", "--title", "Neu", "--workspace", str(self.root)])):
            with self.subTest(label=label):
                code, envelope, _ = self.call(args)
                self.assert_rejected(code, envelope)
                self.assertEqual(snapshot_files(self.root), before)

    def test_mode_irrelevant_flags_are_rejected_without_mutation(self):
        summary = self.write_summary_file()
        before = snapshot_files(self.root)
        cases = {
            "retitle-reviewed": self.retitle_args("Neu", "--reviewed"),
            "retitle-summary": self.retitle_args("Neu", "--summary", str(summary)),
            "publish-title": self.publish_args(summary, "--title", "Andere"),
            "publish-transcript": self.publish_args(
                summary, "--transcript", str(self.root / self.transcript_rel)),
            "retitle-topic": self.retitle_args("Neu", "--topic", "catalogue-topic"),
            "publish-raw": self.publish_args(
                summary, "--raw", str(self.root / self.raw_rel)),
        }
        for label, args in cases.items():
            with self.subTest(label=label):
                code, envelope, _ = self.call(args)
                self.assert_rejected(code, envelope)
                self.assertEqual(snapshot_files(self.root), before)

    def test_open_journal_returns_recovery_required_exit_three(self):
        summary = self.write_summary_file()
        self.journal_dir().mkdir(parents=True, exist_ok=True)
        (self.journal_dir() / "human-note.txt").write_bytes(b"foreign\n")
        before = snapshot_files(self.root)
        lease = self.acquire()
        code, envelope, _ = self.call(
            self.publish_args(summary, "--apply", "--lease-id", lease))
        self.assertEqual(code, 3, envelope)
        self.assert_envelope(envelope)
        self.assertFalse(envelope["success"])
        self.assertEqual(envelope["state"], "RecoveryRequired")
        self.assertEqual(envelope["error"]["type"], "RecoveryRequired")
        self.assertEqual(snapshot_files(self.root), before)

    def test_capabilities_stays_read_only_and_keeps_existing_actions(self):
        with tempfile.TemporaryDirectory(prefix="meeting-oi190-caps-") as cwd:
            code, envelope, stderr = run_cli(self.lock_root, ["--capabilities"],
                                             cwd=Path(cwd))
            self.assertEqual(code, 0, stderr)
            self.assert_envelope(envelope)
            self.assertTrue(envelope["success"])
            self.assertEqual(envelope["data"]["record_schema"], "meeting-record/1")
            for name in ("ingest_record", "ingest_local",
                         "publish_registered_transcript", "publish_registered_summary",
                         "retitle_registered_meeting", "inspect", "recover"):
                self.assertIn(name, envelope["data"]["actions"])
            self.assertEqual(list(Path(cwd).iterdir()), [])


class RetitleCliTests(IngestCliCase):
    NEW_TITLE = "Förderanträge – Abstimmung \"LLL\" 日本語"

    def test_retitle_plan_needs_no_lease_and_writes_nothing(self):
        before = snapshot_files(self.root)
        code, envelope, _ = self.call(self.retitle_args(self.NEW_TITLE))
        self.assert_success(envelope, code, "DryRun")
        plan = envelope["data"]["plan"]
        self.assertEqual(plan["action"], "retitle_meeting")
        self.assertEqual(plan["meeting_id"], self.meeting_id)
        self.assertEqual(plan["title"], {"from": self.entry["title"],
                                         "to": self.NEW_TITLE})
        self.assertEqual(plan["paths"], {"summary_path": self.summary_rel,
                                         "transcript_path": self.transcript_rel})
        self.assertTrue(envelope["data"]["changed"])
        self.assertEqual(snapshot_files(self.root), before)

    def test_retitle_apply_requires_lease_and_updates_only_title(self):
        before = snapshot_files(self.root)
        code, envelope, _ = self.call(self.retitle_args(self.NEW_TITLE, "--apply"))
        self.assert_rejected(code, envelope, message_has="lease")
        self.assertEqual(snapshot_files(self.root), before)

        lease = self.acquire()
        code, envelope, _ = self.call(
            self.retitle_args(self.NEW_TITLE, "--apply", "--lease-id", "foreign"))
        self.assert_rejected(code, envelope, message_has="lease")
        self.assertEqual(snapshot_files(self.root), before)

        entry_before = copy.deepcopy(self.entry)
        owners_before = {item["path"]: item
                         for item in read_json(self.ownership_path)["files"]}
        code, envelope, stderr = self.call(
            self.retitle_args(self.NEW_TITLE, "--apply", "--lease-id", lease),
            env={"PYTHONIOENCODING": "cp1252", "PYTHONUTF8": "0"})
        self.assertEqual(code, 0, stderr)
        self.assert_success(envelope, code, "Applied")
        self.assertNotIn("Traceback", stderr)
        entry_after = register_document(self.root)["meetings"][0]
        self.assertEqual(entry_after["title"], self.NEW_TITLE)
        self.assertEqual({k: v for k, v in entry_after.items() if k != "title"},
                         {k: v for k, v in entry_before.items() if k != "title"})
        encoded = json.dumps(self.NEW_TITLE, ensure_ascii=False)
        for relative in (self.summary_rel, self.transcript_rel):
            self.assertEqual(self.title_line((self.root / relative).read_bytes()),
                             f"title: {encoded}")
        after = snapshot_files(self.root)
        self.assertEqual(after[self.raw_rel], before[self.raw_rel])
        owners_after = {item["path"]: item
                        for item in read_json(self.ownership_path)["files"]}
        self.assertEqual(owners_after[self.raw_rel], owners_before[self.raw_rel])
        self.assertEqual(set(after) - {"data/meeting-desk/ownership.json"},
                         set(before) - {"data/meeting-desk/ownership.json"})

    def test_retitle_preserves_curated_review_status(self):
        current = self.write_summary_file(
            (self.root / self.summary_rel).read_bytes(), "current.summary.md")
        lease = self.acquire()
        code, envelope, _ = self.call(
            self.publish_args(current, "--apply", "--reviewed", "--lease-id", lease))
        self.assert_success(envelope, code, "Applied")
        entry_curated = copy.deepcopy(register_document(self.root)["meetings"][0])
        self.assertEqual(entry_curated["content_status"], "curated")

        code, envelope, _ = self.call(
            self.retitle_args("Neuer Titel", "--apply", "--lease-id", lease))
        self.assert_success(envelope, code, "Applied")
        entry = register_document(self.root)["meetings"][0]
        self.assertEqual(entry["title"], "Neuer Titel")
        self.assertEqual(entry["content_status"], "curated")
        self.assertIs(entry["review_recommended"], False)
        self.assertEqual(entry["review_reason"], entry_curated["review_reason"])
        self.assertEqual(entry["summary_path"], entry_curated["summary_path"])
        self.assertEqual(entry["transcript_path"], entry_curated["transcript_path"])

    def test_invalid_title_and_unknown_meeting_are_rejected(self):
        lease = self.acquire()
        before = snapshot_files(self.root)
        for label, title in (("empty", ""), ("blank", "   "),
                             ("too-long", "T" * 501)):
            with self.subTest(label=label):
                code, envelope, _ = self.call(
                    self.retitle_args(title, "--apply", "--lease-id", lease))
                self.assert_rejected(code, envelope)
                self.assertEqual(snapshot_files(self.root), before)
        code, envelope, _ = self.call(
            ["--retitle", "--meeting-id", "ticnote-missing", "--title", "Neu",
             "--workspace", str(self.root), "--apply", "--lease-id", lease])
        self.assert_rejected(code, envelope, message_has="meeting")
        self.assertEqual(snapshot_files(self.root), before)

    def test_open_journal_blocks_retitle_with_exit_three(self):
        self.journal_dir().mkdir(parents=True, exist_ok=True)
        (self.journal_dir() / "human-note.txt").write_bytes(b"foreign\n")
        before = snapshot_files(self.root)
        lease = self.acquire()
        code, envelope, _ = self.call(
            self.retitle_args("Neuer Titel", "--apply", "--lease-id", lease))
        self.assertEqual(code, 3, envelope)
        self.assert_envelope(envelope)
        self.assertFalse(envelope["success"])
        self.assertEqual(envelope["state"], "RecoveryRequired")
        self.assertEqual(snapshot_files(self.root), before)


if __name__ == "__main__":
    unittest.main()

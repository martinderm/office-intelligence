"""Hermetic TDD tests for OI #190 FR-2: builder --check and --meeting-id resolution.

Covers frontmatter-based meeting-id resolution without stem fallback, workspace-less
pure --check with canonical zone derivation, and register-resolution mode for build
and --check incl. default corrections path and explicit overrides.
"""
from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from meeting_test_support import (
    BUILDER_SCRIPT,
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


class BuilderIssue190Case(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lock_root = find_lock_root()
        if cls.lock_root is None:
            raise unittest.SkipTest(
                "trusted workspace-lock installation not available; set "
                "MEETING_DESK_WORKSPACE_LOCK_ROOT to an explicit installation")
        temporary = tempfile.TemporaryDirectory(prefix="meeting-oi190-builder-template-")
        cls.addClassCleanup(temporary.cleanup)
        template = Path(temporary.name).resolve()
        (template / "memory/references/topics/example").mkdir(parents=True)
        ref_path = "memory/references/topics/example/index.md"
        (template / ref_path).write_text("# Synthetic entity reference\n",
                                         encoding="utf-8")
        catalog = template / "memory/references/topics/topics.json"
        catalog.write_text(json.dumps(
            {"topics": [{"id": "catalogue-topic", "title": "Synthetic"}]}),
            encoding="utf-8")
        (template / "data").mkdir(parents=True)
        seed_writer_workspace(template, valid_record(6), topic_slug="catalogue-topic")
        cls.template = template

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="meeting-oi190-builder-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        copy_workspace_tree(self.template, self.root)
        self.ref_path = "memory/references/topics/example/index.md"
        self.register_path = self.root / "memory/evidence/meetings/meetings.json"
        self.lease = f"lease-{uuid4().hex[:12]}"
        self.acquired = False
        self.entry = register_document(self.root)["meetings"][0]
        self.meeting_id = self.entry["meeting_id"]
        self.raw_rel = self.entry["transcript_raw_path"]
        self.out_rel = self.entry["transcript_path"]
        self.raw = self.root / self.raw_rel
        self.out = self.root / self.out_rel
        self.corrections_rel = corrections_path_for_raw(self.raw_rel)
        self.corr = self.root / self.corrections_rel
        self.corr.parent.mkdir(parents=True, exist_ok=True)
        self.corr.write_text(json.dumps({
            "schema": "meeting-corrections/1",
            "pairs": [{"orig": "Robin", "corr": "Robin Example",
                       "cat": "entity", "ref": self.ref_path}],
        }), encoding="utf-8")

    # -- helpers ---------------------------------------------------------
    def acquire(self):
        if not self.acquired:
            acquire(self.lock_root, self.root, self.lease)
            self.acquired = True
            self.addCleanup(release, self.lock_root, self.root, self.lease)
        return self.lease

    def call(self, args, *, env=None):
        return run_script(BUILDER_SCRIPT, [*args, "--json"], env=env)

    def assert_envelope(self, envelope):
        self.assertEqual(set(envelope), ENVELOPE_FIELDS)

    def explicit_build_args(self, *extra):
        return ["--workspace", str(self.root), "--raw", str(self.raw),
                "--corrections", str(self.corr), "--out", str(self.out),
                "--meeting-id", self.meeting_id, "--lease-id", self.acquire(),
                "--workspace-lock-root", str(self.lock_root), *extra]

    def explicit_check_args(self, *extra):
        return ["--workspace", str(self.root), "--raw", str(self.raw),
                "--corrections", str(self.corr), "--out", str(self.out),
                "--meeting-id", self.meeting_id, "--check", *extra]

    def resolution_build_args(self, *extra):
        return ["--workspace", str(self.root), "--meeting-id", self.meeting_id,
                "--lease-id", self.acquire(), "--workspace-lock-root",
                str(self.lock_root), *extra]

    def resolution_check_args(self, *extra):
        return ["--workspace", str(self.root), "--meeting-id", self.meeting_id,
                "--check", *extra]

    def build_explicit(self, *extra):
        code, envelope, stderr = self.call(self.explicit_build_args(*extra))
        self.assertEqual(code, 0, f"{stderr} {envelope}")
        self.assert_envelope(envelope)
        self.assertTrue(envelope["success"], envelope)
        return envelope

    def header_line(self, prefix: str) -> str:
        return next(line for line in self.out.read_text(encoding="utf-8").splitlines()
                    if line.startswith(prefix))

    def write_register(self, value):
        self.register_path.write_text(
            json.dumps(value, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8", newline="\n")


class BuilderCheckTests(BuilderIssue190Case):
    def test_check_without_meeting_id_reads_out_frontmatter_and_passes(self):
        self.build_explicit()
        # The raw filename stem is deliberately not the registered meeting id.
        stem = self.raw.name.removesuffix(".transcript.raw.md")
        self.assertNotEqual(stem, self.meeting_id)
        before = snapshot_files(self.root)
        args = ["--workspace", str(self.root), "--raw", str(self.raw),
                "--corrections", str(self.corr), "--out", str(self.out), "--check"]
        code, envelope, stderr = self.call(args)
        self.assertEqual(code, 0, stderr)
        self.assert_envelope(envelope)
        self.assertTrue(envelope["success"], envelope)
        self.assertEqual(envelope["state"], "Completed")
        self.assertFalse(envelope["data"]["drift"])
        self.assertEqual(snapshot_files(self.root), before)

    def test_check_without_meeting_id_fails_closed_without_frontmatter_id(self):
        out = self.root / "data/no-id.transcript.md"
        cases = {
            "no-meeting-id": "---\ntitle: \"No id\"\n---\n\nBody\n",
            "no-frontmatter": "Plain body without frontmatter\n",
            "plain-scalar": "---\nmeeting_id: plain-scalar\n---\n\nBody\n",
        }
        for label, content in cases.items():
            with self.subTest(label=label):
                out.write_text(content, encoding="utf-8", newline="\n")
                before = snapshot_files(self.root)
                code, envelope, _ = self.call([
                    "--workspace", str(self.root), "--raw", str(self.raw),
                    "--corrections", str(self.corr), "--out", str(out), "--check"])
                self.assertEqual(code, 2, envelope)
                self.assert_envelope(envelope)
                self.assertFalse(envelope["success"])
                self.assertIn("--meeting-id", envelope["message"])
                self.assertEqual(snapshot_files(self.root), before)

    def test_build_without_meeting_id_fails_closed_naming_option(self):
        before = snapshot_files(self.root)
        args = ["--workspace", str(self.root), "--raw", str(self.raw),
                "--corrections", str(self.corr), "--out", str(self.out),
                "--lease-id", self.acquire(), "--workspace-lock-root",
                str(self.lock_root)]
        code, envelope, _ = self.call(args)
        self.assertEqual(code, 2, envelope)
        self.assert_envelope(envelope)
        self.assertFalse(envelope["success"])
        self.assertIn("--meeting-id", envelope["message"])
        self.assertEqual(snapshot_files(self.root), before)

    def test_check_without_workspace_derives_zone_paths_and_passes(self):
        metadata = ["--title", "Titel X", "--date", "1792483867000",
                    "--date-string", "2026-10-20T08:11:07.000Z"]
        self.build_explicit(*metadata)
        before = snapshot_files(self.root)
        base = ["--raw", str(self.raw), "--corrections", str(self.corr),
                "--out", str(self.out), *metadata, "--check"]
        code, envelope, stderr = self.call([*base, "--meeting-id", self.meeting_id])
        self.assertEqual(code, 0, stderr)
        self.assert_envelope(envelope)
        self.assertTrue(envelope["success"], envelope)
        self.assertEqual(envelope["state"], "Completed")
        self.assertFalse(envelope["data"]["drift"])
        # Workspace-less check also resolves the meeting id from out frontmatter.
        code, envelope, stderr = self.call(base)
        self.assertEqual(code, 0, stderr)
        self.assertTrue(envelope["success"], envelope)
        self.assertFalse(envelope["data"]["drift"])
        self.assertEqual(snapshot_files(self.root), before)

    def test_check_without_workspace_requires_canonical_zone_raw_path(self):
        notes = self.root / "notes"
        notes.mkdir()
        raw = notes / "outside.transcript.raw.md"
        raw.write_text("Robin: outside.\n", encoding="utf-8")
        out = notes / "outside.transcript.md"
        out.write_text("anything\n", encoding="utf-8")
        before = snapshot_files(self.root)
        code, envelope, _ = self.call([
            "--raw", str(raw), "--corrections", str(self.corr), "--out", str(out),
            "--meeting-id", self.meeting_id, "--check"])
        self.assertEqual(code, 2, envelope)
        self.assert_envelope(envelope)
        self.assertFalse(envelope["success"])
        self.assertNotIn("--workspace", envelope["message"])
        self.assertIn("zone", envelope["message"].lower())
        self.assertEqual(snapshot_files(self.root), before)

    def test_build_and_init_template_still_require_workspace(self):
        (self.root / "data/template.json").write_bytes(b"keep\n")
        before = snapshot_files(self.root)
        code, envelope, _ = self.call([
            "--raw", str(self.raw), "--corrections", str(self.corr),
            "--out", str(self.out), "--meeting-id", self.meeting_id,
            "--lease-id", self.acquire(), "--workspace-lock-root",
            str(self.lock_root)])
        self.assertEqual(code, 2, envelope)
        self.assertFalse(envelope["success"])
        self.assertIn("--workspace", envelope["message"])
        code, envelope, _ = self.call([
            "--init-template", str(self.root / "data/template.json")])
        self.assertEqual(code, 2, envelope)
        self.assertFalse(envelope["success"])
        self.assertIn("--workspace", envelope["message"])
        self.assertEqual(snapshot_files(self.root), before)

    def test_explicit_all_paths_keep_legacy_empty_metadata(self):
        self.build_explicit()
        self.assertEqual(self.header_line("title:"), 'title: ""')
        self.assertEqual(self.header_line("date:"), "date: null")
        self.assertEqual(self.header_line("dateString:"), 'dateString: ""')

        code, envelope, stderr = self.call(self.resolution_build_args())
        self.assertEqual(code, 0, f"{stderr} {envelope}")
        self.assertTrue(envelope["success"], envelope)
        self.assertEqual(
            self.header_line("title:"),
            f"title: {json.dumps(self.entry['title'], ensure_ascii=False)}")
        self.assertEqual(self.header_line("date:"), f"date: {self.entry['date']}")
        self.assertEqual(
            self.header_line("dateString:"),
            f"dateString: {json.dumps(self.entry['dateString'], ensure_ascii=False)}")

    def test_check_out_frontmatter_read_is_contained_and_bounded(self):
        prefix = f"---\nmeeting_id: {json.dumps(self.meeting_id)}\n---\n\n".encode()
        oversize = self.root / "data/oversize.transcript.md"
        oversize.write_bytes(prefix + b"x" * (4 * 1024 * 1024 + 1))
        before = snapshot_files(self.root)
        code, envelope, _ = self.call([
            "--workspace", str(self.root), "--raw", str(self.raw),
            "--corrections", str(self.corr), "--out", str(oversize), "--check"])
        self.assertEqual(code, 2, envelope)
        self.assert_envelope(envelope)
        self.assertFalse(envelope["success"])
        self.assertIn("--meeting-id", envelope["message"])
        self.assertEqual(snapshot_files(self.root), before)

        directory = self.root / "data/out-directory"
        directory.mkdir()
        code, envelope, _ = self.call([
            "--workspace", str(self.root), "--raw", str(self.raw),
            "--corrections", str(self.corr), "--out", str(directory), "--check"])
        self.assertEqual(code, 2, envelope)
        self.assert_envelope(envelope)
        self.assertFalse(envelope["success"])
        self.assertIn("--meeting-id", envelope["message"])


class BuilderMeetingIdResolutionTests(BuilderIssue190Case):
    def test_register_resolution_builds_and_checks_with_canonical_metadata(self):
        code, envelope, stderr = self.call(self.resolution_build_args())
        self.assertEqual(code, 0, f"{stderr} {envelope}")
        self.assert_envelope(envelope)
        self.assertTrue(envelope["success"], envelope)
        text = self.out.read_text(encoding="utf-8")
        self.assertIn("Robin Example", text)
        self.assertEqual(self.header_line("meeting_id:"),
                         f"meeting_id: {json.dumps(self.meeting_id, ensure_ascii=False)}")
        self.assertEqual(self.header_line("title:"),
                         f"title: {json.dumps(self.entry['title'], ensure_ascii=False)}")
        self.assertEqual(self.header_line("date:"), f"date: {self.entry['date']}")
        self.assertEqual(
            self.header_line("dateString:"),
            f"dateString: {json.dumps(self.entry['dateString'], ensure_ascii=False)}")
        self.assertEqual(self.header_line("source_raw:"),
                         f"source_raw: {json.dumps(self.raw_rel, ensure_ascii=False)}")

        before = snapshot_files(self.root)
        code, envelope, stderr = self.call(self.resolution_check_args())
        self.assertEqual(code, 0, stderr)
        self.assertTrue(envelope["success"], envelope)
        self.assertFalse(envelope["data"]["drift"])
        self.assertEqual(snapshot_files(self.root), before)

    def test_explicit_overrides_win_for_build_and_check(self):
        self.build_explicit()
        alt_raw = self.root / "memory/evidence/topics/catalogue-topic/meetings/alt.transcript.raw.md"
        alt_raw.parent.mkdir(parents=True, exist_ok=True)
        alt_raw.write_text("Robin: alternative.\n", encoding="utf-8")
        alt_raw_rel = alt_raw.relative_to(self.root).as_posix()
        custom_corr = self.root / "data/custom.corrections.json"
        custom_corr.write_text(json.dumps({
            "schema": "meeting-corrections/1",
            "pairs": [{"orig": "Robin", "corr": "Robin Override",
                       "cat": "entity", "ref": self.ref_path}],
        }), encoding="utf-8")
        overrides = ["--raw", str(alt_raw), "--corrections", str(custom_corr),
                     "--title", "Override Titel", "--date", "2026-10-27",
                     "--date-string", "Custom Date"]
        code, envelope, stderr = self.call(self.resolution_build_args(*overrides))
        self.assertEqual(code, 0, f"{stderr} {envelope}")
        self.assertTrue(envelope["success"], envelope)
        text = self.out.read_text(encoding="utf-8")
        self.assertIn("Robin Override", text)
        self.assertEqual(self.header_line("source_raw:"),
                         f"source_raw: {json.dumps(alt_raw_rel, ensure_ascii=False)}")
        self.assertEqual(self.header_line("title:"), 'title: "Override Titel"')
        self.assertEqual(self.header_line("date:"), 'date: "2026-10-27"')
        self.assertEqual(self.header_line("dateString:"), 'dateString: "Custom Date"')

        code, envelope, _ = self.call(self.resolution_check_args(*overrides))
        self.assertEqual(code, 0, envelope)
        self.assertFalse(envelope["data"]["drift"])
        code, envelope, _ = self.call(self.resolution_check_args())
        self.assertEqual(code, 1, envelope)
        self.assertTrue(envelope["data"]["drift"])

        copy = self.root / "data/copy.transcript.md"
        copy.write_bytes(self.out.read_bytes())
        code, envelope, _ = self.call(self.resolution_check_args(
            *overrides, "--out", str(copy)))
        self.assertEqual(code, 0, envelope)
        self.assertFalse(envelope["data"]["drift"])
        copy.write_bytes(copy.read_bytes() + b"drift\n")
        code, envelope, _ = self.call(self.resolution_check_args(
            *overrides, "--out", str(copy)))
        self.assertEqual(code, 1, envelope)
        self.assertTrue(envelope["data"]["drift"])

    def test_external_id_alias_resolves_to_stable_meeting_id(self):
        external = self.entry["source"]["external_id"]
        self.assertNotEqual(external, self.meeting_id)
        args = ["--workspace", str(self.root), "--meeting-id", external,
                "--lease-id", self.acquire(), "--workspace-lock-root",
                str(self.lock_root)]
        code, envelope, stderr = self.call(args)
        self.assertEqual(code, 0, f"{stderr} {envelope}")
        self.assert_envelope(envelope)
        self.assertTrue(envelope["success"], envelope)
        self.assertEqual(
            self.header_line("meeting_id:"),
            f"meeting_id: {json.dumps(self.meeting_id, ensure_ascii=False)}")
        self.assertEqual(
            self.header_line("title:"),
            f"title: {json.dumps(self.entry['title'], ensure_ascii=False)}")

        before = snapshot_files(self.root)
        code, envelope, stderr = self.call([
            "--workspace", str(self.root), "--meeting-id", external, "--check"])
        self.assertEqual(code, 0, stderr)
        self.assert_envelope(envelope)
        self.assertTrue(envelope["success"], envelope)
        self.assertFalse(envelope["data"]["drift"])
        self.assertEqual(snapshot_files(self.root), before)

    def test_resolution_failures_are_fail_closed_with_exit_two(self):
        original_register = self.register_path.read_bytes()

        def restore():
            self.register_path.write_bytes(original_register)

        self.addCleanup(restore)

        # Unknown meeting id: no stem/slug guessing and no required-arg fallback.
        before = snapshot_files(self.root)
        code, envelope, _ = self.call([
            "--workspace", str(self.root), "--meeting-id", "ticnote-unknown",
            "--check"])
        self.assertEqual(code, 2, envelope)
        self.assert_fail_closed(envelope)
        self.assertIn("meeting", envelope["message"].lower())
        self.assertNotIn("--raw, --corrections and --out", envelope["message"])
        self.assertEqual(snapshot_files(self.root), before)

        # Ambiguous meeting id.
        document = json.loads(original_register.decode("utf-8"))
        document["meetings"].append(copy.deepcopy(document["meetings"][0]))
        self.write_register(document)
        before = snapshot_files(self.root)
        code, envelope, _ = self.call(self.resolution_check_args())
        self.assertEqual(code, 2, envelope)
        self.assert_fail_closed(envelope)
        self.assertNotIn("--raw, --corrections and --out", envelope["message"])
        self.assertEqual(snapshot_files(self.root), before)
        restore()

        # Malformed and legacy-array registers.
        for label, raw in (("malformed", b'{"meetings": ['),
                           ("legacy-array", b'[{"meeting_id": "legacy"}]')):
            with self.subTest(register=label):
                self.register_path.write_bytes(raw)
                before = snapshot_files(self.root)
                code, envelope, _ = self.call(self.resolution_check_args())
                self.assertEqual(code, 2, envelope)
                self.assert_fail_closed(envelope)
                self.assertNotIn("--raw, --corrections and --out", envelope["message"])
                self.assertEqual(snapshot_files(self.root), before)
        restore()

        # Missing registered path field and missing registered file.
        document = json.loads(original_register.decode("utf-8"))
        document["meetings"][0]["transcript_raw_path"] = None
        self.write_register(document)
        before = snapshot_files(self.root)
        code, envelope, _ = self.call(self.resolution_check_args())
        self.assertEqual(code, 2, envelope)
        self.assert_fail_closed(envelope)
        self.assertNotIn("--raw, --corrections and --out", envelope["message"])
        self.assertEqual(snapshot_files(self.root), before)
        restore()

        raw_bytes = self.raw.read_bytes()
        self.raw.unlink()
        before = snapshot_files(self.root)
        code, envelope, _ = self.call(self.resolution_check_args())
        self.assertEqual(code, 2, envelope)
        self.assert_fail_closed(envelope)
        self.assertNotIn("--raw, --corrections and --out", envelope["message"])
        self.assertEqual(snapshot_files(self.root), before)
        self.raw.write_bytes(raw_bytes)

        # Missing default corrections file.
        corr_bytes = self.corr.read_bytes()
        self.corr.unlink()
        before = snapshot_files(self.root)
        code, envelope, _ = self.call(self.resolution_check_args())
        self.assertEqual(code, 2, envelope)
        self.assert_fail_closed(envelope)
        self.assertIn("corrections", envelope["message"].lower())
        self.assertEqual(snapshot_files(self.root), before)
        self.corr.write_bytes(corr_bytes)

    def assert_fail_closed(self, envelope):
        self.assertEqual(set(envelope), ENVELOPE_FIELDS)
        self.assertFalse(envelope["success"], envelope)
        self.assertIsNotNone(envelope["error"])


if __name__ == "__main__":
    unittest.main()

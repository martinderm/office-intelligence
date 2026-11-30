import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock


SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))
import convert_cloud_docs as MODULE


class ValidateNonOverlappingOutputDirsTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        (self.root / "memory" / "cloud" / "projects" / "p" / "a").mkdir(parents=True)
        (self.root / "memory" / "cloud" / "projects" / "p" / "b").mkdir(parents=True)
        (self.root / "memory" / "cloud" / "projects" / "p" / "sub").mkdir(parents=True)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_disjoint_and_single_storage_pass(self):
        MODULE.validate_non_overlapping_output_dirs(
            str(self.root),
            {"a": "memory/cloud/projects/p/a", "b": "memory/cloud/projects/p/b"},
            scope_label="project 'p'",
        )
        MODULE.validate_non_overlapping_output_dirs(
            str(self.root),
            {"a": "memory/cloud/projects/p/a"},
            scope_label="project 'p'",
        )
        MODULE.validate_non_overlapping_output_dirs(
            str(self.root),
            {},
            scope_label="project 'p'",
        )

    def test_identical_output_dir_raises_config_error(self):
        with self.assertRaises(MODULE.ConversionRunError) as ctx:
            MODULE.validate_non_overlapping_output_dirs(
                str(self.root),
                {"a": "memory/cloud/projects/p/a", "b": "memory/cloud/projects/p/a"},
                scope_label="project 'p'",
            )
        self.assertEqual("config", ctx.exception.phase)
        self.assertIn("a", str(ctx.exception))
        self.assertIn("b", str(ctx.exception))

    def test_nested_parent_then_child_raises_config_error(self):
        with self.assertRaises(MODULE.ConversionRunError) as ctx:
            MODULE.validate_non_overlapping_output_dirs(
                str(self.root),
                {"parent": "memory/cloud/projects/p", "child": "memory/cloud/projects/p/sub"},
                scope_label="project 'p'",
            )
        self.assertEqual("config", ctx.exception.phase)
        self.assertIn("parent", str(ctx.exception))
        self.assertIn("child", str(ctx.exception))

    def test_nested_child_then_parent_raises_config_error(self):
        with self.assertRaises(MODULE.ConversionRunError) as ctx:
            MODULE.validate_non_overlapping_output_dirs(
                str(self.root),
                {"child": "memory/cloud/projects/p/sub", "parent": "memory/cloud/projects/p"},
                scope_label="project 'p'",
            )
        self.assertEqual("config", ctx.exception.phase)
        self.assertIn("child", str(ctx.exception))
        self.assertIn("parent", str(ctx.exception))

    def test_normalizes_dotdot_segments_and_trailing_slashes(self):
        with self.assertRaises(MODULE.ConversionRunError) as ctx_dotdot:
            MODULE.validate_non_overlapping_output_dirs(
                str(self.root),
                {
                    "a": "memory/cloud/projects/p/sub/../a",
                    "b": "memory/cloud/projects/p/a/",
                },
                scope_label="project 'p'",
            )
        self.assertEqual("config", ctx_dotdot.exception.phase)

        with self.assertRaises(MODULE.ConversionRunError) as ctx_slash:
            MODULE.validate_non_overlapping_output_dirs(
                str(self.root),
                {
                    "a": "memory/cloud/projects/p/a/",
                    "b": "memory/cloud/projects/p/a",
                },
                scope_label="project 'p'",
            )
        self.assertEqual("config", ctx_slash.exception.phase)

    def test_windows_case_insensitivity_via_normcase(self):
        with mock.patch("os.path.normcase", side_effect=str.lower):
            with self.assertRaises(MODULE.ConversionRunError) as ctx:
                MODULE.validate_non_overlapping_output_dirs(
                    str(self.root),
                    {
                        "a": "Memory/Cloud/Projects/p/a",
                        "b": "memory/cloud/projects/p/a",
                    },
                    scope_label="project 'p'",
                )
        self.assertEqual("config", ctx.exception.phase)

        if os.name == "nt":
            with self.assertRaises(MODULE.ConversionRunError) as ctx_native:
                MODULE.validate_non_overlapping_output_dirs(
                    str(self.root),
                    {
                        "a": "Memory/Cloud/Projects/p/a",
                        "b": "memory/cloud/projects/p/a",
                    },
                    scope_label="project 'p'",
                )
            self.assertEqual("config", ctx_native.exception.phase)


class FullSyncOverlapGuardE2ETests(unittest.TestCase):
    envelope_keys = {"action", "success", "state", "message", "data", "error"}

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        (self.root / "AGENTS.md").write_text("# Test workspace\n", encoding="utf-8")
        (self.root / ".workspace-root").touch()
        self.projects_dir = self.root / "memory" / "references" / "projects"
        self.projects_dir.mkdir(parents=True)
        self.topics_dir = self.root / "memory" / "references" / "topics"
        self.topics_dir.mkdir(parents=True)

        self.old_mock_converter = os.environ.get("CLOUD_ATLAS_DOC_CONVERTER_MOCK")
        os.environ["CLOUD_ATLAS_DOC_CONVERTER_MOCK"] = "mock:test"

    def tearDown(self):
        if self.old_mock_converter is None:
            os.environ.pop("CLOUD_ATLAS_DOC_CONVERTER_MOCK", None)
        else:
            os.environ["CLOUD_ATLAS_DOC_CONVERTER_MOCK"] = self.old_mock_converter
        self.temp_dir.cleanup()

    def _create_cloud_doc(self, rel_scan_dir, filename):
        scan_dir = self.root / rel_scan_dir
        scan_dir.mkdir(parents=True, exist_ok=True)
        (scan_dir / filename).write_bytes(b"\xd0\xcf\x11\xe0" + filename.encode("ascii"))

    def _create_mirror_md(self, rel_output_dir, filename, content="# Existing Mirror\n"):
        out_dir = self.root / rel_output_dir
        out_dir.mkdir(parents=True, exist_ok=True)
        target = out_dir / filename
        target.write_text(content, encoding="utf-8")
        return target

    def _write_projects(self, project_id, storages):
        cloud_sync = {}
        for sid, cfg in storages.items():
            cloud_sync[sid] = {
                "scan_dir": cfg["scan_dir"],
                "output_dir": cfg["output_dir"],
                "output_json": cfg["output_json"],
            }
        (self.projects_dir / "projects.json").write_text(
            json.dumps([{"id": project_id, "title": project_id.upper(), "cloud_sync": cloud_sync}]),
            encoding="utf-8",
        )

    def _write_subtopic(self, topic_id, subtopic_id, storages):
        cloud_sync = {}
        for sid, cfg in storages.items():
            cloud_sync[sid] = {
                "scan_dir": cfg["scan_dir"],
                "output_dir": cfg["output_dir"],
                "output_json": cfg["output_json"],
                "output_md": cfg["output_md"],
            }
        (self.topics_dir / "topics.json").write_text(
            json.dumps(
                [
                    {
                        "id": topic_id,
                        "title": topic_id.upper(),
                        "subtopics": [
                            {
                                "id": subtopic_id,
                                "title": subtopic_id.upper(),
                                "status": "active",
                                "cloud_sync": cloud_sync,
                            }
                        ],
                    }
                ]
            ),
            encoding="utf-8",
        )

    def _run_main(self, *arguments):
        stdout = io.StringIO()
        stderr = io.StringIO()
        with mock.patch.object(MODULE.sys, "argv", ["convert_cloud_docs.py", *arguments]), contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            exit_code = MODULE.main()
        return exit_code, stdout.getvalue(), stderr.getvalue()

    def _parse_json_envelope(self, stdout):
        result = json.loads(stdout)
        self.assertEqual(self.envelope_keys, set(result))
        self.assertEqual("convert_cloud_docs", result["action"])
        return result

    def test_identical_output_dir_aborts_before_orphan_cleanup(self):
        self._create_cloud_doc("data/cloud/A", "doc_a.doc")
        self._create_cloud_doc("data/cloud/B", "doc_b.doc")
        existing = self._create_mirror_md("memory/cloud/projects/p/shared", "existing.md", "keep-me")
        self._write_projects(
            "p",
            {
                "a": {
                    "scan_dir": "data/cloud/A",
                    "output_dir": "memory/cloud/projects/p/shared",
                    "output_json": "memory/cloud/projects/p/filemap-a.json",
                },
                "b": {
                    "scan_dir": "data/cloud/B",
                    "output_dir": "memory/cloud/projects/p/shared",
                    "output_json": "memory/cloud/projects/p/filemap-b.json",
                },
            },
        )

        exit_code, stdout, _ = self._run_main(
            "--project-id", "p", "--workspace-root", str(self.root), "--json"
        )

        self.assertNotEqual(0, exit_code)
        envelope = self._parse_json_envelope(stdout)
        self.assertFalse(envelope["success"])
        self.assertEqual("Failed", envelope["state"])
        self.assertEqual("config", envelope["error"]["phase"])
        self.assertTrue(existing.is_file())
        self.assertEqual("keep-me", existing.read_text(encoding="utf-8"))
        self.assertFalse((self.root / "memory/cloud/projects/p/shared/doc_a.md").exists())
        self.assertFalse((self.root / "memory/cloud/projects/p/shared/doc_b.md").exists())

    def test_nested_output_dir_aborts_and_preserves_parent_and_child_mirrors(self):
        self._create_cloud_doc("data/cloud/A", "doc_a.doc")
        self._create_cloud_doc("data/cloud/B", "doc_b.doc")
        parent_mirror = self._create_mirror_md("memory/cloud/projects/proj", "parent_existing.md", "parent-keep")
        child_mirror = self._create_mirror_md("memory/cloud/projects/proj/sub", "child_existing.md", "child-keep")
        self._write_projects(
            "proj",
            {
                "a": {
                    "scan_dir": "data/cloud/A",
                    "output_dir": "memory/cloud/projects/proj",
                    "output_json": "memory/cloud/projects/proj/filemap-a.json",
                },
                "b": {
                    "scan_dir": "data/cloud/B",
                    "output_dir": "memory/cloud/projects/proj/sub",
                    "output_json": "memory/cloud/projects/proj/filemap-b.json",
                },
            },
        )

        exit_code, stdout, _ = self._run_main(
            "--project-id", "proj", "--workspace-root", str(self.root), "--json"
        )

        self.assertNotEqual(0, exit_code)
        envelope = self._parse_json_envelope(stdout)
        self.assertFalse(envelope["success"])
        self.assertEqual("config", envelope["error"]["phase"])
        self.assertTrue(parent_mirror.is_file())
        self.assertEqual("parent-keep", parent_mirror.read_text(encoding="utf-8"))
        self.assertTrue(child_mirror.is_file())
        self.assertEqual("child-keep", child_mirror.read_text(encoding="utf-8"))

    def test_single_storage_id_full_sync_detects_sibling_overlap_and_aborts(self):
        self._create_cloud_doc("data/cloud/A", "doc_a.doc")
        self._create_cloud_doc("data/cloud/B", "doc_b.doc")
        parent_mirror = self._create_mirror_md("memory/cloud/projects/proj", "parent_existing.md", "parent-keep")
        child_mirror = self._create_mirror_md("memory/cloud/projects/proj/sub", "child_existing.md", "child-keep")
        self._write_projects(
            "proj",
            {
                "a": {
                    "scan_dir": "data/cloud/A",
                    "output_dir": "memory/cloud/projects/proj",
                    "output_json": "memory/cloud/projects/proj/filemap-a.json",
                },
                "b": {
                    "scan_dir": "data/cloud/B",
                    "output_dir": "memory/cloud/projects/proj/sub",
                    "output_json": "memory/cloud/projects/proj/filemap-b.json",
                },
            },
        )

        exit_code, stdout, _ = self._run_main(
            "--project-id", "proj", "--storage-id", "b", "--workspace-root", str(self.root), "--json"
        )

        self.assertNotEqual(0, exit_code)
        envelope = self._parse_json_envelope(stdout)
        self.assertFalse(envelope["success"])
        self.assertEqual("config", envelope["error"]["phase"])
        self.assertTrue(parent_mirror.is_file())
        self.assertEqual("parent-keep", parent_mirror.read_text(encoding="utf-8"))
        self.assertTrue(child_mirror.is_file())
        self.assertEqual("child-keep", child_mirror.read_text(encoding="utf-8"))

    def test_cli_output_dir_override_colliding_with_sibling_aborts(self):
        self._create_cloud_doc("data/cloud/A", "doc_a.doc")
        self._create_cloud_doc("data/cloud/B", "doc_b.doc")
        sibling_mirror = self._create_mirror_md("memory/cloud/projects/proj/b", "sibling_b.md", "sibling-keep")
        self._write_projects(
            "proj",
            {
                "a": {
                    "scan_dir": "data/cloud/A",
                    "output_dir": "memory/cloud/projects/proj/a",
                    "output_json": "memory/cloud/projects/proj/filemap-a.json",
                },
                "b": {
                    "scan_dir": "data/cloud/B",
                    "output_dir": "memory/cloud/projects/proj/b",
                    "output_json": "memory/cloud/projects/proj/filemap-b.json",
                },
            },
        )

        exit_code, stdout, _ = self._run_main(
            "--project-id",
            "proj",
            "--storage-id",
            "a",
            "--output-dir",
            "memory/cloud/projects/proj/b",
            "--workspace-root",
            str(self.root),
            "--json",
        )

        self.assertNotEqual(0, exit_code)
        envelope = self._parse_json_envelope(stdout)
        self.assertFalse(envelope["success"])
        self.assertEqual("config", envelope["error"]["phase"])
        self.assertTrue(sibling_mirror.is_file())
        self.assertEqual("sibling-keep", sibling_mirror.read_text(encoding="utf-8"))

    def test_subtopic_overlapping_output_dirs_abort_before_orphan_cleanup(self):
        self._create_cloud_doc("data/cloud/T_A", "doc_a.doc")
        self._create_cloud_doc("data/cloud/T_B", "doc_b.doc")
        existing = self._create_mirror_md("memory/cloud/topics/t/s/shared", "existing.md", "subtopic-keep")
        self._write_subtopic(
            "t",
            "s",
            {
                "a": {
                    "scan_dir": "data/cloud/T_A",
                    "output_dir": "memory/cloud/topics/t/s/shared",
                    "output_json": "memory/cloud/topics/t/s/filemap-a.json",
                    "output_md": "memory/cloud/topics/t/s/filemap-a.md",
                },
                "b": {
                    "scan_dir": "data/cloud/T_B",
                    "output_dir": "memory/cloud/topics/t/s/shared/nested",
                    "output_json": "memory/cloud/topics/t/s/filemap-b.json",
                    "output_md": "memory/cloud/topics/t/s/filemap-b.md",
                },
            },
        )

        exit_code, stdout, _ = self._run_main(
            "--topic-id",
            "t",
            "--subtopic-id",
            "s",
            "--workspace-root",
            str(self.root),
            "--json",
        )

        self.assertNotEqual(0, exit_code)
        envelope = self._parse_json_envelope(stdout)
        self.assertFalse(envelope["success"])
        self.assertEqual("config", envelope["error"]["phase"])
        self.assertTrue(existing.is_file())
        self.assertEqual("subtopic-keep", existing.read_text(encoding="utf-8"))

    def test_disjoint_siblings_convert_and_clean_own_orphans_independently(self):
        self._create_cloud_doc("data/cloud/A", "doc_a.doc")
        self._create_cloud_doc("data/cloud/B", "doc_b.doc")
        orphan_a = self._create_mirror_md("memory/cloud/projects/proj/a", "orphan_a.md", "orphan-a")
        orphan_b = self._create_mirror_md("memory/cloud/projects/proj/b", "orphan_b.md", "orphan-b")
        self._write_projects(
            "proj",
            {
                "a": {
                    "scan_dir": "data/cloud/A",
                    "output_dir": "memory/cloud/projects/proj/a",
                    "output_json": "memory/cloud/projects/proj/filemap-a.json",
                },
                "b": {
                    "scan_dir": "data/cloud/B",
                    "output_dir": "memory/cloud/projects/proj/b",
                    "output_json": "memory/cloud/projects/proj/filemap-b.json",
                },
            },
        )

        exit_code, stdout, _ = self._run_main(
            "--project-id", "proj", "--workspace-root", str(self.root), "--json"
        )

        self.assertEqual(0, exit_code)
        envelope = self._parse_json_envelope(stdout)
        self.assertTrue(envelope["success"])
        self.assertEqual("Completed", envelope["state"])
        self.assertTrue((self.root / "memory/cloud/projects/proj/a/doc_a.md").is_file())
        self.assertTrue((self.root / "memory/cloud/projects/proj/b/doc_b.md").is_file())
        self.assertFalse(orphan_a.exists())
        self.assertFalse(orphan_b.exists())


if __name__ == "__main__":
    unittest.main()

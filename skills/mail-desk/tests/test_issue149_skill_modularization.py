"""Issue #149 progressive-disclosure guardrail tests for SKILL.md modularization."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

BUNDLE_ROOT = Path(__file__).resolve().parents[3]
MAIL_DESK_DIR = BUNDLE_ROOT / "skills" / "mail-desk"
CLOUD_ATLAS_DIR = BUNDLE_ROOT / "skills" / "cloud-atlas"

_LINK_RE = re.compile(r"\[[^\]]+\]\(([^)#]+)(?:#([^)]+))?\)")


class SkillModularizationGuardrailTests(unittest.TestCase):
    """Ensure mail-desk and cloud-atlas SKILL.md stay compact routers with valid links."""

    def test_skill_line_counts_stay_within_progressive_disclosure_budget(self) -> None:
        mail_lines = (MAIL_DESK_DIR / "SKILL.md").read_text(encoding="utf-8").splitlines()
        cloud_lines = (CLOUD_ATLAS_DIR / "SKILL.md").read_text(encoding="utf-8").splitlines()
        self.assertLessEqual(len(mail_lines), 220, f"mail-desk/SKILL.md has {len(mail_lines)} lines")
        self.assertLessEqual(len(cloud_lines), 220, f"cloud-atlas/SKILL.md has {len(cloud_lines)} lines")

    def test_mail_desk_frontmatter_and_top_quick_start(self) -> None:
        lines = (MAIL_DESK_DIR / "SKILL.md").read_text(encoding="utf-8").splitlines()
        frontmatter = "\n".join(lines[:10])
        self.assertIn("save-draft", frontmatter)
        top_block = "\n".join(lines[:80])
        self.assertIn("mail_desk_himalaya_client.py", top_block)
        self.assertIn("save-draft", top_block)

    def test_cloud_atlas_top_quick_start_names_all_primary_scripts(self) -> None:
        lines = (CLOUD_ATLAS_DIR / "SKILL.md").read_text(encoding="utf-8").splitlines()
        top_block = "\n".join(lines[:80])
        for script_name in (
            "sync_project_cloud.py",
            "convert_cloud_docs.py",
            "gen_filemap.py",
            "retention_audit.py",
        ):
            with self.subTest(script=script_name):
                self.assertIn(script_name, top_block)

    def test_all_relative_reference_links_in_both_skills_resolve(self) -> None:
        for skill_dir in (MAIL_DESK_DIR, CLOUD_ATLAS_DIR):
            text = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
            for rel_target, anchor in _LINK_RE.findall(text):
                if rel_target.startswith(("http://", "https://")):
                    continue
                target_path = (skill_dir / rel_target).resolve()
                with self.subTest(skill=skill_dir.name, target=rel_target, anchor=anchor):
                    self.assertTrue(
                        target_path.exists(),
                        f"{skill_dir.name}/SKILL.md link target missing: {rel_target}",
                    )
                    if anchor:
                        target_text = target_path.read_text(encoding="utf-8")
                        self.assertIn(f'id="{anchor}"', target_text)

    def test_cloud_atlas_filemap_schema_links_resolve_targets_and_anchors(self) -> None:
        schema_doc = CLOUD_ATLAS_DIR / "references" / "filemap-schema.md"
        text = schema_doc.read_text(encoding="utf-8")
        for expected_link in (
            "only-file-and-retention.md#retention-policy",
            "storage-schema-and-exclusions.md#exclude-dirs",
        ):
            self.assertIn(expected_link, text)
        for rel_target, anchor in _LINK_RE.findall(text):
            if rel_target.startswith(("http://", "https://")):
                continue
            target_path = (schema_doc.parent / rel_target).resolve()
            with self.subTest(target=rel_target, anchor=anchor):
                self.assertTrue(target_path.exists(), f"missing target: {rel_target}")
                if anchor:
                    self.assertIn(f'id="{anchor}"', target_path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()

"""Issue #141 Reply-Routing Invariant & Gmail Equivalence contract tests.

Hermetic documentation contract. Reads the real documentation files shipped
in ``skills/mail-desk/`` and asserts that the mandatory Reply-Routing INBOX
retention invariant and equal backend realizations (IMAP vs Gmail) are
documented across SKILL.md, folder-rules.md, log-schema.md, and
backends/gmail.md.
"""

from __future__ import annotations

from pathlib import Path
import re
import unittest


SKILL_DIR = Path(__file__).resolve().parents[1]
SKILL_DOC = SKILL_DIR / "SKILL.md"
FOLDER_RULES_DOC = SKILL_DIR / "references" / "folder-rules.md"
LOG_SCHEMA_DOC = SKILL_DIR / "references" / "log-schema.md"
GMAIL_BACKEND_DOC = SKILL_DIR / "references" / "backends" / "gmail.md"


class _DocContractTestCase(unittest.TestCase):
    """Shared read-only documentation helpers."""

    def read_doc(self, path: Path) -> str:
        self.assertTrue(path.is_file(), f"documentation file is missing: {path}")
        return path.read_text(encoding="utf-8")


class SkillMdReplyRoutingTests(_DocContractTestCase):
    """SKILL.md pins the mandatory Reply-Routing INBOX retention invariant."""

    def test_requires_inbox_retention_with_review_required_when_needs_reply(self) -> None:
        text = self.read_doc(SKILL_DOC)
        self.assertRegex(
            text,
            r"(?is)needs_reply\s*=\s*true.{0,220}INBOX.{0,220}review_required\s*:\s*true",
        )

    def test_defines_verifiable_reply_evidence_criteria(self) -> None:
        text = self.read_doc(SKILL_DOC)
        patterns = (
            r"(?i)\bSENT\b.{0,120}(?:same\s+thread|selben\s+Thread|Thread)",
            r"(?i)newer\s+than|j\u00fcnger\s+als|nach\s+der\s+Originalmail",
            r"(?i)Reply-To",
            r"(?i)pure\s+forward|reine[rs]?\s+Forward|Weiterleitung",
        )
        for pattern in patterns:
            with self.subTest(pattern=pattern):
                self.assertRegex(text, pattern)

    def test_distinguishes_target_attribution_from_archiving_or_inbox_removal(self) -> None:
        text = self.read_doc(SKILL_DOC)
        self.assertRegex(
            text,
            r"(?is)(?:target\s+label|Ziel-?Label|Kategorie|attribution|Zuordnung).{0,200}"
            r"(?:archiv|INBOX.{0,40}(?:remov|entfern|strip))",
        )


class FolderRulesReplyRoutingTests(_DocContractTestCase):
    """folder-rules.md defines Reply-Routing retention and Gmail backend rules."""

    def test_defines_reply_routing_inbox_retention_invariant(self) -> None:
        text = self.read_doc(FOLDER_RULES_DOC)
        self.assertRegex(
            text,
            r"(?is)needs_reply\s*=\s*true.{0,220}INBOX.{0,220}review_required\s*:\s*true",
        )

    def test_defines_gmail_inbox_removal_as_archive(self) -> None:
        text = self.read_doc(FOLDER_RULES_DOC)
        self.assertRegex(
            text,
            r"(?is)Gmail.{0,200}INBOX.{0,100}(?:remov|entfern|strip).{0,80}archiv",
        )

    def test_defines_gmail_bulk_exclusion_and_readback_guard(self) -> None:
        text = self.read_doc(FOLDER_RULES_DOC)
        self.assertIn("-label:Mail-Desk/review-required -label:inbox-review", text)
        self.assertRegex(
            text,
            r"(?is)(?:readback|Verify-by-Readback|never\s+strip\s+`?INBOX`?|INBOX.{0,80}review_required)",
        )


class LogSchemaReplyRoutingTests(_DocContractTestCase):
    """log-schema.md documents review_required, Gmail optionality, and routing-journal."""

    def test_final_location_index_includes_review_required_boolean(self) -> None:
        text = self.read_doc(LOG_SCHEMA_DOC)
        self.assertRegex(
            text,
            r"(?is)final-location-index\.json.{0,1800}review_required",
        )
        self.assertRegex(
            text,
            r"(?is)review_required.{0,120}(?:boolean|true|false)",
        )

    def test_prohibits_closing_as_archived_without_reply_evidence(self) -> None:
        text = self.read_doc(LOG_SCHEMA_DOC)
        self.assertRegex(
            text,
            r"(?is)(?:final_location\s*[:=]\s*\"?archived\"?|archived).{0,200}"
            r"(?:reply\s+evidence|Antwort-?Evidenz|Antwortbeleg|verifizier)",
        )

    def test_marks_final_location_index_optional_for_label_backends(self) -> None:
        text = self.read_doc(LOG_SCHEMA_DOC)
        self.assertRegex(
            text,
            r"(?is)final-location-index\.json.{0,600}(?:optional|fakultativ).{0,250}(?:label-based|Label-basierte|Gmail)",
        )
        self.assertRegex(
            text,
            r"(?is)Mail-Desk/review-required.{0,200}Verify-by-Readback",
        )

    def test_documents_optional_routing_journal_jsonl(self) -> None:
        text = self.read_doc(LOG_SCHEMA_DOC)
        self.assertIn("routing-journal.jsonl", text)


class GmailBackendReplyEquivalenceTests(_DocContractTestCase):
    """backends/gmail.md documents Gmail SSOT, reply protection, readback, and paging."""

    def test_documents_gmail_as_location_ssot_with_thread_and_message_ids(self) -> None:
        text = self.read_doc(GMAIL_BACKEND_DOC)
        self.assertRegex(
            text,
            r"(?is)(?:location\s+SSOT|Single\s+Source\s+of\s+Truth|SSOT).{0,220}"
            r"gmail_thread_id.{0,80}gmail_message_id|gmail_thread_id.{0,80}gmail_message_id.{0,220}SSOT",
        )

    def test_documents_review_required_label_guard_and_bulk_exclusion(self) -> None:
        text = self.read_doc(GMAIL_BACKEND_DOC)
        self.assertIn("Mail-Desk/review-required", text)
        self.assertIn("-label:Mail-Desk/review-required -label:inbox-review", text)

    def test_documents_in_sent_thread_reply_check(self) -> None:
        text = self.read_doc(GMAIL_BACKEND_DOC)
        self.assertRegex(
            text,
            r"(?is)in:sent.{0,160}gmail_thread_id|gmail_thread_id.{0,160}in:sent",
        )

    def test_documents_review_cleared_and_verify_by_readback_before_inbox_removal(self) -> None:
        text = self.read_doc(GMAIL_BACKEND_DOC)
        self.assertRegex(text, r'(?i)action["`\s:]*review-cleared')
        self.assertRegex(text, r"(?i)review_required\s*:\s*false")
        self.assertRegex(
            text,
            r"(?is)Verify-by-Readback.{0,160}INBOX|INBOX.{0,160}Verify-by-Readback",
        )

    def test_documents_result_count_estimate_non_completeness_and_paging(self) -> None:
        text = self.read_doc(GMAIL_BACKEND_DOC)
        self.assertIn("resultCountEstimate", text)
        self.assertRegex(
            text,
            r"(?is)resultCountEstimate.{0,220}(?:empty\s+page|leere\s+Seite|paging|paginier|Vollst\u00e4ndigkeit|completeness)",
        )

    def test_documents_optional_routing_journal_jsonl(self) -> None:
        text = self.read_doc(GMAIL_BACKEND_DOC)
        self.assertIn("routing-journal.jsonl", text)


if __name__ == "__main__":
    unittest.main()

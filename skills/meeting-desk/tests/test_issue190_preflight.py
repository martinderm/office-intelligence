"""Hermetic TDD tests for OI #190 FR-3: read-only meetings preflight context package.

All workspaces, detail JSON, references, journals, registers and task exports are
synthetic and live in temporary directories; the script never touches the network.
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from meeting_test_support import PREFLIGHT_SCRIPT, run_script, snapshot_files

ENVELOPE_FIELDS = {"action", "success", "state", "message", "data", "error"}


class PreflightIssue190Case(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="meeting-oi190-preflight-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        (self.root / "memory/evidence/meetings").mkdir(parents=True)
        (self.root / "data").mkdir(parents=True)
        self.detail_path = self.write_detail()

    def write_detail(self, **overrides):
        detail = {
            "recordId": "rec-190",
            "title": "Synthetic Planung",
            "fileName": "aufnahme.mp3",
            "duration": 900,
            "language": "de",
            "updateTime": "2026-10-21 09:00:00",
            "transcribeJson": json.dumps({"utterances": [
                {"start": 0, "end": 5, "speaker": "SPEAKER_00",
                 "text": "Guten Morgen."},
                {"start": 65, "end": 70, "speaker": "SPEAKER_01",
                 "text": "Zweiter Punkt."},
                {"start": 125, "end": 130, "speaker": "SPEAKER_00",
                 "text": "Abschluss."},
            ]}, ensure_ascii=False),
            "summaryJson": json.dumps({
                "md2": "## Kernaussagen\n- Erste Einsicht.\n- Zweite Einsicht.",
                "keywords": ["Planung"],
                "attendees": "Speaker 1, Speaker 2",
                "reason": "AI-generiert",
            }, ensure_ascii=False),
        }
        detail.update(overrides)
        path = self.root / "data/detail.json"
        path.write_text(json.dumps(detail, ensure_ascii=False), encoding="utf-8",
                        newline="\n")
        return path

    def call(self, args):
        code, envelope, stderr = run_script(PREFLIGHT_SCRIPT, [*args, "--json"])
        return code, envelope, stderr

    def assert_envelope(self, envelope):
        self.assertEqual(set(envelope), ENVELOPE_FIELDS)

    def write_register_entry(self, entry):
        path = self.root / "memory/evidence/meetings/meetings.json"
        path.write_text(json.dumps({"schema": "legacy-root/1", "meetings": [entry]},
                                   ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8", newline="\n")
        return path

    def registered_entry(self):
        paths = {
            "summary_path": "memory/evidence/topics/alpha-topic/meetings/p.summary.md",
            "transcript_path":
                "memory/evidence/topics/alpha-topic/meetings/p.transcript.md",
            "transcript_raw_path":
                "memory/evidence/topics/alpha-topic/meetings/p.transcript.raw.md",
        }
        for relative in paths.values():
            target = self.root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("synthetic\n", encoding="utf-8")
        return {
            "meeting_id": "ticnote-preflight-1",
            "source": {"system": "ticnote", "account_ref": None,
                       "external_id": "ext-1"},
            "title": "Synthetic Preflight",
            "date": 1792563600000,
            "dateString": "2026-10-21T09:00:00Z",
            "meeting_date": "2026-10-21",
            "duration_minutes": 15,
            "participants": ["robin@example.invalid"],
            **paths,
            "topic_slug": "alpha-topic",
            "project_slug": None,
            "event_slug": None,
            "classification_status": "classified",
            "review_recommended": False,
            "review_reason": "human-accepted",
            "content_status": "curated",
        }

    def write_references_and_journals(self):
        topic_signals = self.root / "memory/references/topics/alpha-topic/signals.md"
        topic_signals.parent.mkdir(parents=True, exist_ok=True)
        topic_signals.write_text(
            "# Signals — alpha-topic\n\n## Routing-Signale\n\n"
            "- Typische Begriffe / Abkürzungen:\n"
            "  - USAGE-NG\n  - AUCEN\n  - USAGE-NG\n\n"
            "## Do-not-route / Ausschlüsse\n- newsletter\n",
            encoding="utf-8", newline="\n")
        project_signals = (self.root /
                           "memory/references/projects/beta-project/signals.md")
        project_signals.parent.mkdir(parents=True, exist_ok=True)
        project_signals.write_text(
            "# Signals — beta-project\n\n## Routing-Signale\n\n"
            "- Typische Begriffe / Abkürzungen:\n  - AUCEN\n  - MESHE\n",
            encoding="utf-8", newline="\n")

        topic_journal = (self.root /
                         "memory/evidence/topics/alpha-topic/2026-10.md")
        topic_journal.parent.mkdir(parents=True, exist_ok=True)
        topic_journal.write_text(
            "# Monatsjournal 2026-10\n\n"
            "### [EVID-2026-10-21-01] Besprechung \"Erst\"\n"
            "* **Datum:** 2026-10-21\n"
            "* **Quelle:** Meeting (`meeting_id: pre-1`, "
            "`summary: memory/evidence/topics/alpha-topic/meetings/p.summary.md`)\n\n"
            "### [EVID-2026-10-21-02] Besprechung \"Zweit\"\n"
            "* **Datum:** 2026-10-21\n"
            "* **Quelle:** Meeting (`meeting_id: pre-2`, "
            "`summary: memory/evidence/topics/alpha-topic/meetings/p.summary.md`)\n\n"
            "### [EVID-2026-10-05-01] Besprechung \"Anderer Tag\"\n"
            "* **Datum:** 2026-10-05\n"
            "* **Quelle:** Meeting (`meeting_id: pre-3`, "
            "`summary: memory/evidence/topics/alpha-topic/meetings/p.summary.md`)\n",
            encoding="utf-8", newline="\n")
        project_journal = (self.root /
                           "memory/evidence/projects/beta-project/2026-10.md")
        project_journal.parent.mkdir(parents=True, exist_ok=True)
        project_journal.write_text(
            "### [EVID-2026-10-21-03] Besprechung \"Dritt\"\n"
            "* **Datum:** 2026-10-21\n"
            "* **Quelle:** Meeting (`meeting_id: pre-4`, "
            "`summary: memory/evidence/projects/beta-project/meetings/p.summary.md`)\n",
            encoding="utf-8", newline="\n")
        other_month = (self.root /
                       "memory/evidence/topics/alpha-topic/2026-11.md")
        other_month.write_text(
            "### [EVID-2026-11-21-01] Besprechung \"Anderer Monat\"\n",
            encoding="utf-8", newline="\n")


class PreflightSuccessTests(PreflightIssue190Case):
    def test_registered_preflight_is_read_only_complete_and_deterministic(self):
        entry = self.registered_entry()
        self.write_register_entry(entry)
        self.write_references_and_journals()
        before = snapshot_files(self.root)
        args = ["--workspace", str(self.root),
                "--meeting-id", entry["meeting_id"],
                "--detail-json", str(self.detail_path)]

        code, envelope, stderr = self.call(args)
        self.assertEqual(code, 0, stderr)
        self.assert_envelope(envelope)
        self.assertIsInstance(envelope["action"], str)
        self.assertEqual(envelope["action"], "meeting_preflight")
        self.assertTrue(envelope["success"], envelope)
        self.assertIsNone(envelope["error"])
        self.assertIsInstance(envelope["state"], str)
        self.assertTrue(envelope["state"])
        data = envelope["data"]
        self.assertEqual(data["schema"], "meeting-preflight/1")

        registry = data["registry"]
        self.assertEqual(registry["status"], "registered")
        matched = registry["entry"]
        self.assertEqual(matched["meeting_id"], entry["meeting_id"])
        for key in ("title", "summary_path", "transcript_path",
                    "transcript_raw_path", "topic_slug", "content_status",
                    "review_recommended", "review_reason"):
            self.assertEqual(matched[key], entry[key], key)

        package = data["working_package"]
        self.assertEqual(package["utterances"], [
            "[1 | 00:00 | SPEAKER_00] Guten Morgen.",
            "[2 | 01:05 | SPEAKER_01] Zweiter Punkt.",
            "[3 | 02:05 | SPEAKER_00] Abschluss.",
        ])
        self.assertEqual(package["summary_md2"],
                         "## Kernaussagen\n- Erste Einsicht.\n- Zweite Einsicht.")
        self.assertEqual(package["speaker_labels"], ["SPEAKER_00", "SPEAKER_01"])
        self.assertIn("speaker_suggestion", package)

        candidates = data["entity_candidates"]
        self.assertIsInstance(candidates, list)
        by_term = {}
        for item in candidates:
            self.assertEqual(set(item), {"term", "sources"})
            self.assertNotIn(item["term"], by_term)
            by_term[item["term"]] = item["sources"]
        self.assertIn("USAGE-NG", by_term)
        self.assertEqual(by_term["USAGE-NG"],
                         ["memory/references/topics/alpha-topic/signals.md"])
        self.assertIn("AUCEN", by_term)
        self.assertEqual(set(by_term["AUCEN"]),
                         {"memory/references/topics/alpha-topic/signals.md",
                          "memory/references/projects/beta-project/signals.md"})
        self.assertEqual(by_term["MESHE"],
                         ["memory/references/projects/beta-project/signals.md"])
        self.assertNotIn("newsletter", by_term)

        evid = data["evid_context"]
        self.assertEqual(evid["date"], "2026-10-21")
        self.assertEqual(evid["month"], "2026-10")
        self.assertEqual(
            [item["evid_id"] for item in evid["entries"]],
            ["EVID-2026-10-21-01", "EVID-2026-10-21-02", "EVID-2026-10-21-03"])
        self.assertEqual(evid["entries"][0], {
            "evid_id": "EVID-2026-10-21-01",
            "journal": "memory/evidence/topics/alpha-topic/2026-10.md",
            "date": "2026-10-21",
            "title": "Erst",
            "meeting_id": "pre-1",
        })
        self.assertEqual(evid["entries"][2], {
            "evid_id": "EVID-2026-10-21-03",
            "journal": "memory/evidence/projects/beta-project/2026-10.md",
            "date": "2026-10-21",
            "title": "Dritt",
            "meeting_id": "pre-4",
        })
        month_ids = [item["evid_id"] for item in evid["month_entries"]]
        self.assertEqual(month_ids, [
            "EVID-2026-10-05-01", "EVID-2026-10-21-01",
            "EVID-2026-10-21-02", "EVID-2026-10-21-03"])
        self.assertEqual(evid["month_entries"][0], {
            "evid_id": "EVID-2026-10-05-01",
            "journal": "memory/evidence/topics/alpha-topic/2026-10.md",
            "date": "2026-10-05",
            "title": "Anderer Tag",
            "meeting_id": "pre-3",
        })
        self.assertEqual(evid["next_evid_id"], "EVID-2026-10-21-04")
        self.assertEqual(data["open_tasks"], [])

        self.assertEqual(snapshot_files(self.root), before)
        code2, envelope2, stderr2 = self.call(args)
        self.assertEqual(code2, 0, stderr2)
        self.assertEqual(envelope2, envelope)
        self.assertEqual(snapshot_files(self.root), before)

    def test_new_meeting_and_open_tasks_normalization(self):
        open_tasks = self.root / "data/open-tasks.json"
        open_tasks.write_text(json.dumps({"tasks": [
            {"id": "t-1", "content": "Angebot prüfen", "due": "2026-10-25",
             "description": "Bitte prüfen", "project": "alpha",
             "labels": ["meeting"], "extra": "ignored"},
            {"id": "t-2", "content": "Termin bestätigen", "due": None,
             "description": "", "project": None, "labels": []},
        ]}, ensure_ascii=False), encoding="utf-8", newline="\n")
        before = snapshot_files(self.root)
        code, envelope, stderr = self.call([
            "--workspace", str(self.root), "--meeting-id", "ticnote-new-1",
            "--detail-json", str(self.detail_path), "--date", "2026-10-21",
            "--open-tasks", str(open_tasks)])
        self.assertEqual(code, 0, stderr)
        self.assert_envelope(envelope)
        self.assertTrue(envelope["success"], envelope)
        data = envelope["data"]
        self.assertEqual(data["registry"]["status"], "new")
        self.assertIsNone(data["registry"].get("entry"))
        self.assertEqual(data["evid_context"]["date"], "2026-10-21")
        self.assertEqual(data["evid_context"]["month"], "2026-10")
        self.assertEqual(data["evid_context"]["entries"], [])
        self.assertEqual(data["evid_context"]["month_entries"], [])
        self.assertEqual(data["evid_context"]["next_evid_id"],
                         "EVID-2026-10-21-01")
        self.assertEqual(data["open_tasks"], [
            {"id": "t-1", "content": "Angebot prüfen", "due": "2026-10-25",
             "description": "Bitte prüfen", "project": "alpha",
             "labels": ["meeting"]},
            {"id": "t-2", "content": "Termin bestätigen", "due": None,
             "description": "", "project": None, "labels": []},
        ])
        self.assertEqual(snapshot_files(self.root), before)

    def test_registered_match_by_external_id_alias(self):
        entry = self.registered_entry()
        self.write_register_entry(entry)
        before = snapshot_files(self.root)
        code, envelope, stderr = self.call([
            "--workspace", str(self.root), "--meeting-id", "ext-1",
            "--detail-json", str(self.detail_path)])
        self.assertEqual(code, 0, stderr)
        self.assertTrue(envelope["success"], envelope)
        self.assertEqual(envelope["data"]["registry"]["status"], "registered")
        self.assertEqual(envelope["data"]["registry"]["entry"]["meeting_id"],
                         entry["meeting_id"])
        self.assertEqual(snapshot_files(self.root), before)

    def test_evid_context_next_id_is_null_when_day_sequence_is_full(self):
        lines = ["# Monatsjournal 2026-10", ""]
        for number in range(1, 100):
            lines.extend([
                f'### [EVID-2026-10-21-{number:02d}] Besprechung "E{number}"',
                "* **Datum:** 2026-10-21", ""])
        journal = self.root / "memory/evidence/topics/alpha-topic/2026-10.md"
        journal.parent.mkdir(parents=True, exist_ok=True)
        journal.write_text("\n".join(lines), encoding="utf-8", newline="\n")
        before = snapshot_files(self.root)
        code, envelope, stderr = self.call([
            "--workspace", str(self.root), "--meeting-id", "ticnote-new-full",
            "--detail-json", str(self.detail_path), "--date", "2026-10-21"])
        self.assertEqual(code, 0, stderr)
        self.assertTrue(envelope["success"], envelope)
        evid = envelope["data"]["evid_context"]
        self.assertEqual(len(evid["entries"]), 99)
        self.assertIsNone(evid["next_evid_id"])
        self.assertEqual(snapshot_files(self.root), before)

    def test_entity_candidates_are_bounded_and_deduplicated(self):
        signals = self.root / "memory/references/topics/bulk-topic/signals.md"
        signals.parent.mkdir(parents=True, exist_ok=True)
        lines = ["# Signals — bulk-topic", "", "- Typische Begriffe / Abkürzungen:"]
        for index in range(300):
            lines.append(f"  - BEGRIFF-{index:03d}")
        lines.append("  - BEGRIFF-000")
        signals.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
        before = snapshot_files(self.root)
        code, envelope, stderr = self.call([
            "--workspace", str(self.root), "--meeting-id", "ticnote-new-2",
            "--detail-json", str(self.detail_path), "--date", "2026-10-21"])
        self.assertEqual(code, 0, stderr)
        self.assertTrue(envelope["success"], envelope)
        candidates = envelope["data"]["entity_candidates"]
        self.assertIsInstance(candidates, list)
        self.assertGreater(len(candidates), 0)
        self.assertLessEqual(len(candidates), 200)
        terms = [item["term"] for item in candidates]
        self.assertEqual(len(terms), len(set(terms)))
        self.assertEqual(snapshot_files(self.root), before)


class PreflightFailClosedTests(PreflightIssue190Case):
    def test_corrupt_or_legacy_register_fails_closed_without_writes(self):
        register = self.root / "memory/evidence/meetings/meetings.json"
        for label, raw in (("malformed", b'{"meetings": ['),
                           ("legacy-array", b'[{"meeting_id": "legacy"}]')):
            with self.subTest(register=label):
                register.write_bytes(raw)
                before = snapshot_files(self.root)
                code, envelope, _ = self.call([
                    "--workspace", str(self.root), "--meeting-id", "ticnote-x",
                    "--detail-json", str(self.detail_path),
                    "--date", "2026-10-21"])
                self.assertEqual(code, 2, envelope)
                self.assert_envelope(envelope)
                self.assertFalse(envelope["success"])
                self.assertIsNotNone(envelope["error"])
                self.assertEqual(snapshot_files(self.root), before)

    def test_input_validation_failures_exit_two_without_writes(self):
        bad_detail = self.root / "data/bad-detail.json"
        bad_detail.write_text("{not json", encoding="utf-8")
        bad_tasks = self.root / "data/bad-tasks.json"
        bad_tasks.write_text("{not json", encoding="utf-8")
        base = ["--workspace", str(self.root), "--meeting-id", "ticnote-val",
                "--detail-json", str(self.detail_path), "--date", "2026-10-21"]
        cases = {
            "bad-detail-json": [
                "--workspace", str(self.root), "--meeting-id", "ticnote-val",
                "--detail-json", str(bad_detail), "--date", "2026-10-21"],
            "missing-workspace": [
                "--workspace", str(self.root / "missing-workspace"),
                "--meeting-id", "ticnote-val",
                "--detail-json", str(self.detail_path), "--date", "2026-10-21"],
            "missing-meeting-id": [
                "--workspace", str(self.root),
                "--detail-json", str(self.detail_path), "--date", "2026-10-21"],
            "missing-detail-flag": [
                "--workspace", str(self.root), "--meeting-id", "ticnote-val",
                "--date", "2026-10-21"],
            "missing-detail-file": [
                "--workspace", str(self.root), "--meeting-id", "ticnote-val",
                "--detail-json", str(self.root / "data/no-detail.json"),
                "--date", "2026-10-21"],
            "bad-date-february": [*base[:-1], "2026-02-30"],
            "bad-date-format": [*base[:-1], "27.10.2026"],
            "new-meeting-without-date": [
                "--workspace", str(self.root), "--meeting-id", "ticnote-val",
                "--detail-json", str(self.detail_path)],
            "bad-open-tasks": [*base, "--open-tasks", str(bad_tasks)],
        }
        for label, args in cases.items():
            with self.subTest(label=label):
                before = snapshot_files(self.root)
                code, envelope, _ = self.call(args)
                self.assertEqual(code, 2, envelope)
                self.assert_envelope(envelope)
                self.assertFalse(envelope["success"])
                self.assertIsNotNone(envelope["error"])
                self.assertEqual(snapshot_files(self.root), before)


if __name__ == "__main__":
    unittest.main()

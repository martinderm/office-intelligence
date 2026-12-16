"""Issue #184 option (a): capability-driven, ID-selective UIDPLUS expunge (hermetic TDD).

Contract encoded here (all mailbox I/O is the scripted ``V3MailboxTransport``,
no real himalaya child, no network, no credentials and no real mailbox):

* the server ``UIDPLUS`` capability is probed explicitly through the bounded
  ``imap raw CAPABILITY`` path and cached per installation; an absent/unknown
  capability fails closed with ``expunge_uidplus_unsupported`` before any write;
* with UIDPLUS, ``delete_draft`` lists the folder (preflight), sets ``\\Deleted``
  on exactly the target UID set through the bounded v3 ``imap store`` path,
  verifies only the intended envelopes are flagged, runs ``SELECT "<folder>"`` +
  ``UID EXPUNGE <uid-set>`` through the bounded ``imap raw`` path, and verifies
  only the targets disappeared while others stayed intact;
* every guardrail deviation aborts without further writes with
  ``expunge_selection_failed``;
* ``replace_draft`` uses the same selective path after the replacement append
  was verified, and never appends a replacement when UIDPLUS is absent;
* no ``message delete``, ``folder expunge``, ``imap expunge``, ``message move``
  or move-to-Trash is ever issued.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
import sys
import tempfile
import unittest

MAIL_DESK_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = MAIL_DESK_ROOT.parents[1]
sys.path.insert(0, str(MAIL_DESK_ROOT / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import mail_desk_himalaya_client as client  # noqa: E402
from core import drafts  # noqa: E402
from core import himalaya  # noqa: E402
from core.himalaya_profile import ProfileError, translate_v3_arguments  # noqa: E402
from himalaya_v3_fixtures import (  # noqa: E402
    V3MailboxTransport,
    minimal_eml,
    parse_command,
    patched_himalaya,
    v3_envelope,
    v3_schema_payload,
    v3_message_view,
)

EXPUNGE_UNSUPPORTED = "expunge_uidplus_unsupported"
SELECTION_FAILED = "expunge_selection_failed"
FORBIDDEN_COMMANDS = frozenset(
    {"message delete", "folder expunge", "imap expunge", "message move", "message copy"}
)


def parsed_commands(transport: V3MailboxTransport) -> list[tuple[str, object, list[str]]]:
    result = []
    for argv in transport.mailbox_calls:
        command = parse_command(argv)
        result.append((command.name, command, list(argv)))
    return result


def capability_probes(transport: V3MailboxTransport):
    probes = []
    for name, command, argv in parsed_commands(transport):
        if name == "imap raw" and list(command.positionals) == ["CAPABILITY"]:
            probes.append((name, command, argv))
    return probes


def store_calls(transport: V3MailboxTransport):
    return [
        (name, command, argv)
        for name, command, argv in parsed_commands(transport)
        if name == "imap store"
    ]


def expunge_scripts(transport: V3MailboxTransport) -> list[str]:
    scripts = []
    for name, command, _argv in parsed_commands(transport):
        if name == "imap raw" and command.positionals:
            script = str(command.positionals[0])
            if script.strip().upper() != "CAPABILITY":
                scripts.append(script)
    return scripts


def write_shaped(transport: V3MailboxTransport):
    writes = []
    for name, command, argv in parsed_commands(transport):
        if name in {
            "message add",
            "message copy",
            "message move",
            "message delete",
            "flag add",
            "folder expunge",
            "imap store",
            "imap expunge",
        }:
            writes.append((name, argv))
        elif name == "imap raw" and list(command.positionals) != ["CAPABILITY"]:
            writes.append((name, argv))
    return writes


def listing_calls(transport: V3MailboxTransport) -> list[str]:
    return [
        name
        for name, _command, _argv in parsed_commands(transport)
        if name in {"envelope list", "envelope search"}
    ]


def draft_state(transport: V3MailboxTransport, folder: str = "Drafts") -> list[str]:
    return [str(entry.get("id")) for entry in transport.state.get(folder, [])]


def flag_raws(transport: V3MailboxTransport, folder: str, envelope_id: str) -> list[str]:
    for entry in transport.state.get(folder, []):
        if str(entry.get("id")) == envelope_id:
            return [str(flag.get("raw", "")) for flag in entry.get("flags") or []]
    raise AssertionError(f"no envelope {envelope_id!r} in {folder!r}")


class UidplusDeleteFlowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.transport = V3MailboxTransport(uidplus=True)
        self.transport.add_envelope("Drafts", v3_envelope("41", message_id="draft1@example.org", subject="Alt"))
        self.transport.add_envelope("Drafts", v3_envelope("43", message_id="draft2@example.org", subject="Andere"))

    def test_delete_with_uidplus_selects_only_the_target_uid_and_reports_evidence(self) -> None:
        with patched_himalaya(self.transport):
            result = drafts.delete_draft("41", folder="Drafts", account="demo")

        self.assertEqual(["43"], draft_state(self.transport), "only the target UID may disappear")
        self.assertTrue(result["deleted"])
        self.assertTrue(result["expunged"])
        self.assertEqual("uidplus", result.get("expunge_mode"))
        self.assertTrue(result.get("uidplus"))
        self.assertEqual(["41"], result.get("flagged_uids"))
        self.assertEqual(["41"], result.get("expunged_uids"))

        self.assertEqual(1, len(capability_probes(self.transport)), "capability must be probed explicitly once")
        stores = store_calls(self.transport)
        self.assertEqual(1, len(stores))
        store_name, store_command, store_argv = stores[0]
        self.assertEqual("imap store", store_name)
        self.assertEqual("Drafts", store_command.option("-m", "--mailbox"))
        self.assertIn("+FLAGS.SILENT", store_command.positionals)
        self.assertIn("(\\Deleted)", store_command.positionals)
        self.assertIn("41", store_command.positionals)
        self.assertNotIn("43", store_command.positionals)

        scripts = expunge_scripts(self.transport)
        self.assertEqual(1, len(scripts), scripts)
        lines = scripts[0].replace("\r\n", "\n").split("\n")
        self.assertEqual('SELECT "Drafts"', lines[0])
        self.assertRegex(lines[1], r"^UID EXPUNGE 41(?:[,:]\d+)*$")
        self.assertNotIn("43", scripts[0])

        records = parsed_commands(self.transport)
        names = [name for name, _command, _argv in records]
        for forbidden in FORBIDDEN_COMMANDS:
            self.assertNotIn(forbidden, names, records)
        for _name, command, argv in records:
            self.assertNotIn("Trash", argv)
        capability_index = next(
            index
            for index, (_n, command, _a) in enumerate(records)
            if command.name == "imap raw" and list(command.positionals) == ["CAPABILITY"]
        )
        store_index = next(index for index, (name, _c, _a) in enumerate(records) if name == "imap store")
        expunge_index = next(
            index
            for index, (name, command, _a) in enumerate(records)
            if name == "imap raw" and command.positionals and command.positionals[0] != "CAPABILITY"
        )
        self.assertLess(capability_index, store_index, "capability probe precedes every write")
        self.assertLess(store_index, expunge_index, "flagging precedes the UID EXPUNGE script")
        listings = [
            index
            for index, (name, _c, _a) in enumerate(records)
            if name in {"envelope list", "envelope search"}
        ]
        self.assertGreaterEqual(len(listings), 3, f"preflight/flag-postflight/gone-postflight: {records!r}")
        self.assertTrue(any(index < store_index for index in listings))
        self.assertTrue(any(store_index < index < expunge_index for index in listings))
        self.assertTrue(any(index > expunge_index for index in listings))

    def test_capability_probe_is_cached_across_delete_calls(self) -> None:
        with patched_himalaya(self.transport):
            first = drafts.delete_draft("41", folder="Drafts", account="demo")
            second = drafts.delete_draft("43", folder="Drafts", account="demo")
        self.assertTrue(first["deleted"])
        self.assertTrue(second["deleted"])
        self.assertEqual([], draft_state(self.transport))
        self.assertEqual(
            1,
            len(capability_probes(self.transport)),
            "UIDPLUS capability must be read once and cached for the resolved installation",
        )
        self.assertEqual(2, len(expunge_scripts(self.transport)))

    def test_op_delete_draft_returns_the_same_uidplus_evidence(self) -> None:
        with patched_himalaya(self.transport), tempfile.TemporaryDirectory() as temporary:
            result = client.op_delete_draft(
                "41", folder="Drafts", account="demo", data_dir=Path(temporary)
            )
        self.assertTrue(result["deleted"])
        self.assertEqual("uidplus", result.get("expunge_mode"))
        self.assertEqual(["41"], result.get("expunged_uids"))
        self.assertEqual(["43"], draft_state(self.transport))


class UidplusUnsupportedTests(unittest.TestCase):
    def test_delete_without_uidplus_fails_closed_before_any_write(self) -> None:
        transport = V3MailboxTransport(uidplus=False)
        transport.add_envelope("Drafts", v3_envelope("41", message_id="draft1@example.org", subject="Alt"))
        transport.add_envelope("Drafts", v3_envelope("43", message_id="draft2@example.org", subject="Andere"))
        with patched_himalaya(transport):
            with self.assertRaises(drafts.DraftError) as raised:
                drafts.delete_draft("41", folder="Drafts", account="demo")
        self.assertEqual(EXPUNGE_UNSUPPORTED, raised.exception.reason_code)
        self.assertIn("UIDPLUS", str(raised.exception))
        self.assertEqual([], write_shaped(transport), "no flag/store/expunge write may start")
        self.assertEqual(["41", "43"], draft_state(transport))
        self.assertEqual(1, len(capability_probes(transport)))
        self.assertEqual([], expunge_scripts(transport))

    def test_replace_without_uidplus_starts_no_replacement_append(self) -> None:
        transport = V3MailboxTransport(uidplus=False)
        transport.add_envelope("Drafts", v3_envelope("41", message_id="old@example.org", subject="Alt"))
        transport.add_envelope("Drafts", v3_envelope("43", message_id="other@example.org", subject="Andere"))
        transport.register_eml("41", minimal_eml("old@example.org"))
        with tempfile.TemporaryDirectory() as temporary:
            journal = drafts.DraftJournal(Path(temporary), "replace-no-uidplus")
            with patched_himalaya(transport):
                with self.assertRaises(drafts.DraftError) as raised:
                    drafts.replace_draft(
                        "41",
                        "Neu",
                        "grace@example.org",
                        "Textkörper",
                        folder="Drafts",
                        account="demo",
                        journal=journal,
                    )
        self.assertEqual(EXPUNGE_UNSUPPORTED, raised.exception.reason_code)
        self.assertIn("UIDPLUS", str(raised.exception))
        self.assertEqual([], write_shaped(transport), "no replacement APPEND and no flag/expunge")
        self.assertNotIn("message add", [name for name, _c, _a in parsed_commands(transport)])
        self.assertEqual(["41", "43"], draft_state(transport))
        self.assertEqual(1, len(capability_probes(transport)))


class UidplusGuardrailTests(unittest.TestCase):
    def _transport(self, **kwargs) -> V3MailboxTransport:
        transport = V3MailboxTransport(uidplus=True, **kwargs)
        transport.add_envelope("Drafts", v3_envelope("41", message_id="draft1@example.org", subject="Alt"))
        transport.add_envelope("Drafts", v3_envelope("43", message_id="draft2@example.org", subject="Andere"))
        return transport

    def test_preflight_foreign_deleted_flag_aborts_without_writes(self) -> None:
        transport = V3MailboxTransport(uidplus=True)
        transport.add_envelope("Drafts", v3_envelope("41", message_id="draft1@example.org", subject="Alt"))
        transport.add_envelope(
            "Drafts",
            v3_envelope("43", message_id="draft2@example.org", subject="Andere", flags=(("\\Deleted", None),)),
        )
        with patched_himalaya(transport):
            with self.assertRaises(drafts.DraftError) as raised:
                drafts.delete_draft("41", folder="Drafts", account="demo")
        self.assertEqual(SELECTION_FAILED, raised.exception.reason_code)
        self.assertEqual([], store_calls(transport), "abort before flagging")
        self.assertEqual([], expunge_scripts(transport), "abort before UID EXPUNGE")
        self.assertEqual(["41", "43"], draft_state(transport))

    def test_preflight_missing_target_aborts_without_writes(self) -> None:
        transport = V3MailboxTransport(uidplus=True)
        transport.add_envelope("Drafts", v3_envelope("43", message_id="draft2@example.org", subject="Andere"))
        with patched_himalaya(transport):
            with self.assertRaises(drafts.DraftError) as raised:
                drafts.delete_draft("99", folder="Drafts", account="demo")
        self.assertEqual(SELECTION_FAILED, raised.exception.reason_code)
        self.assertEqual([], store_calls(transport))
        self.assertEqual([], expunge_scripts(transport))
        self.assertEqual(["43"], draft_state(transport))

    def test_post_store_foreign_flag_aborts_before_expunge(self) -> None:
        transport = self._transport()
        transport.store_extra_flags = ("43",)
        with patched_himalaya(transport):
            with self.assertRaises(drafts.DraftError) as raised:
                drafts.delete_draft("41", folder="Drafts", account="demo")
        self.assertEqual(SELECTION_FAILED, raised.exception.reason_code)
        self.assertEqual(1, len(store_calls(transport)))
        self.assertEqual([], expunge_scripts(transport), "a foreign flagged UID blocks the expunge script")
        self.assertEqual("\\Deleted", flag_raws(transport, "Drafts", "43")[-1])
        self.assertEqual(["41", "43"], draft_state(transport))

    def test_post_expunge_foreign_removal_is_reported_as_selection_failure(self) -> None:
        transport = self._transport()
        transport.expunge_extra_uids = ("43",)
        with patched_himalaya(transport):
            with self.assertRaises(drafts.DraftError) as raised:
                drafts.delete_draft("41", folder="Drafts", account="demo")
        self.assertEqual(SELECTION_FAILED, raised.exception.reason_code)
        self.assertEqual(1, len(expunge_scripts(transport)))
        self.assertEqual([], draft_state(transport))

    def test_post_expunge_surviving_target_is_reported_as_selection_failure(self) -> None:
        transport = self._transport()
        transport.expunge_skip_uids = ("41",)
        with patched_himalaya(transport):
            with self.assertRaises(drafts.DraftError) as raised:
                drafts.delete_draft("41", folder="Drafts", account="demo")
        self.assertEqual(SELECTION_FAILED, raised.exception.reason_code)
        self.assertEqual(1, len(expunge_scripts(transport)))
        self.assertEqual(["41", "43"], draft_state(transport))


class UidplusReplaceFlowTests(unittest.TestCase):
    def test_replace_with_uidplus_verifies_new_draft_then_deletes_only_the_old_target(self) -> None:
        transport = V3MailboxTransport(uidplus=True)
        transport.add_envelope("Drafts", v3_envelope("41", message_id="old@example.org", subject="Alt"))
        transport.add_envelope("Drafts", v3_envelope("43", message_id="other@example.org", subject="Andere"))
        transport.register_eml("41", minimal_eml("old@example.org"))
        with tempfile.TemporaryDirectory() as temporary:
            journal = drafts.DraftJournal(Path(temporary), "replace-uidplus")
            with patched_himalaya(transport):
                result = drafts.replace_draft(
                    "41",
                    "Neu",
                    "grace@example.org",
                    "Neuer Text",
                    folder="Drafts",
                    account="demo",
                    journal=journal,
                    message_id="<new@example.org>",
                    date="Sat, 07 Nov 2026 12:00:00 +0100",
                    from_addr="me@example.org",
                )
        self.assertTrue(result["replaced"])
        self.assertTrue(result["old_deleted"])
        self.assertEqual("deleted", result["old_status"])
        self.assertEqual("uidplus", result.get("expunge_mode"))
        self.assertEqual(["41"], result.get("flagged_uids"))
        self.assertEqual(["41"], result.get("expunged_uids"))
        self.assertEqual({"43", str(result["envelope_id"])}, set(draft_state(transport)))
        self.assertNotEqual("41", str(result["envelope_id"]))
        records = parsed_commands(transport)
        names = [name for name, _c, _a in records]
        for forbidden in FORBIDDEN_COMMANDS:
            self.assertNotIn(forbidden, names, records)
        add_index = next(index for index, (name, _c, _a) in enumerate(records) if name == "message add")
        store_index = next(index for index, (name, _c, _a) in enumerate(records) if name == "imap store")
        expunge_index = next(
            index
            for index, (name, command, _a) in enumerate(records)
            if name == "imap raw" and command.positionals and command.positionals[0] != "CAPABILITY"
        )
        self.assertLess(add_index, store_index, "new draft appended before old is flagged")
        self.assertLess(store_index, expunge_index)
        stores = store_calls(transport)
        self.assertEqual(1, len(stores))
        store_command = stores[0][1]
        self.assertIn("41", store_command.positionals)
        self.assertNotIn("43", store_command.positionals)
        self.assertNotIn(str(result["envelope_id"]), store_command.positionals)
        scripts = expunge_scripts(transport)
        self.assertEqual(1, len(scripts))
        self.assertIn("UID EXPUNGE 41", scripts[0])
        self.assertNotIn("43", scripts[0])


class UidplusReplaceGuardrailTests(unittest.TestCase):
    def test_replace_guardrail_failure_after_verified_append_is_partial_with_new_envelope(self) -> None:
        transport = V3MailboxTransport(uidplus=True)
        transport.add_envelope("Drafts", v3_envelope("41", message_id="old@example.org", subject="Alt"))
        transport.add_envelope("Drafts", v3_envelope("43", message_id="other@example.org", subject="Andere"))
        transport.register_eml("41", minimal_eml("old@example.org"))
        transport.expunge_skip_uids = ("41",)
        with tempfile.TemporaryDirectory() as temporary:
            journal = drafts.DraftJournal(Path(temporary), "replace-guardrail")
            with patched_himalaya(transport):
                with self.assertRaises(drafts.DraftPartialError) as raised:
                    drafts.replace_draft(
                        "41",
                        "Neu",
                        "grace@example.org",
                        "Neuer Text",
                        folder="Drafts",
                        account="demo",
                        journal=journal,
                        message_id="<new-guard@example.org>",
                        date="Sat, 07 Nov 2026 12:00:00 +0100",
                        from_addr="me@example.org",
                    )
            payload = json.loads((Path(temporary) / drafts.DRAFT_JOURNAL_FILENAME).read_text(encoding="utf-8"))
        error = raised.exception
        self.assertEqual(SELECTION_FAILED, error.reason_code)
        self.assertIsInstance(error.new_envelope, dict)
        self.assertEqual("900", error.new_envelope.get("envelope_id"))
        self.assertEqual("new-guard@example.org", error.new_envelope.get("message_id"))
        self.assertEqual("Drafts", error.new_envelope.get("folder"))
        self.assertIn(SELECTION_FAILED, str(error))
        self.assertIn("both drafts may", str(error).lower())
        attempt = payload["runs"]["replace-guardrail"]["attempts"]["new-guard@example.org"]
        self.assertEqual("old_delete_failed", attempt["status"])
        self.assertEqual(["41", "43", "900"], draft_state(transport))
        self.assertEqual(1, len(expunge_scripts(transport)))


class UidplusCapabilityTranslationTests(unittest.TestCase):
    def test_bounded_imap_commands_translate_to_v3_tokens(self) -> None:
        self.assertEqual(
            ["imap", "raw", "CAPABILITY"],
            translate_v3_arguments(["imap", "raw", "CAPABILITY"]),
        )
        script = 'SELECT "Drafts"\r\nUID EXPUNGE 41,43'
        self.assertEqual(
            ["imap", "raw", script],
            translate_v3_arguments(["imap", "raw", script]),
        )
        self.assertEqual(
            ["imap", "store", "-m", "Drafts", "+FLAGS.SILENT", "(\\Deleted)", "41", "43"],
            translate_v3_arguments(
                ["imap", "store", "-f", "Drafts", "+FLAGS.SILENT", "(\\Deleted)", "41", "43"]
            ),
        )

    def test_mailbox_wide_expunge_forms_still_fail_closed(self) -> None:
        for argv in (["imap", "expunge", "Drafts"], ["folder", "expunge", "Drafts"]):
            with self.subTest(argv=argv):
                with self.assertRaises(ProfileError) as raised:
                    translate_v3_arguments(argv)
                self.assertEqual("himalaya_expunge_unsupported", raised.exception.reason_code)

    def test_unbounded_or_unknown_imap_forms_fail_closed(self) -> None:
        bad_argvs = [
            ["imap", "raw", "EXPUNGE"],
            ["imap", "raw", 'SELECT "Drafts"\r\nSTORE 41 +FLAGS (\\Deleted)'],
            ["imap", "store", "-f", "Drafts", "+FLAGS", "(\\Deleted)", "41"],
            ["imap", "store", "-f", "Drafts", "+FLAGS.SILENT", "(\\Seen)", "41"],
            ["imap", "store", "+FLAGS.SILENT", "(\\Deleted)", "41"],
            ["imap", "store", "-f", "Drafts", "+FLAGS.SILENT", "(\\Deleted)", "not-a-uid"],
            ["imap", "fetch", "Drafts", "41"],
            ["imap"],
        ]
        for argv in bad_argvs:
            with self.subTest(argv=argv):
                with self.assertRaises(ProfileError) as raised:
                    translate_v3_arguments(argv)
                self.assertEqual("himalaya_command_unsupported", raised.exception.reason_code)

    def test_imap_expunge_reason_keeps_the_precise_mailbox_wide_wording(self) -> None:
        with self.assertRaises(ProfileError) as raised:
            translate_v3_arguments(["imap", "expunge", "Drafts"])
        message = str(raised.exception)
        self.assertEqual("himalaya_expunge_unsupported", raised.exception.reason_code)
        for fragment in ("no ID-selective expunge", "IMAP-only", "mailbox-wide"):
            self.assertIn(fragment, message)


class UidplusDocsContractTests(unittest.TestCase):
    def _read(self, relative: str) -> str:
        path = MAIL_DESK_ROOT / relative
        self.assertTrue(path.is_file(), f"documentation file is missing: {path}")
        return path.read_text(encoding="utf-8")

    def test_operative_docs_and_maps_describe_uidplus_option_a(self) -> None:
        documents = {
            "references/drafts-and-attachments.md": self._read("references/drafts-and-attachments.md"),
            "references/backends/himalaya.md": self._read("references/backends/himalaya.md"),
            "docs/system-map/README.md": self._read("docs/system-map/README.md"),
            "docs/system-map/processes.md": self._read("docs/system-map/processes.md"),
            "docs/system-map/effects.md": self._read("docs/system-map/effects.md"),
        }
        tokens = (
            "UIDPLUS",
            "UID EXPUNGE",
            "imap store",
            "imap raw",
            "expunge_uidplus_unsupported",
            "expunge_selection_failed",
        )
        for label, text in documents.items():
            for token in tokens:
                with self.subTest(document=label, token=token):
                    self.assertIn(token, text)

    def test_l1_map_records_uidplus_and_selection_guard(self) -> None:
        l1 = REPO_ROOT / "docs" / "system-map" / "README.md"
        self.assertTrue(l1.is_file(), f"L1 system map is missing: {l1}")
        text = l1.read_text(encoding="utf-8")
        for token in ("UIDPLUS", "UID EXPUNGE", "expunge_uidplus_unsupported", "expunge_selection_failed"):
            with self.subTest(token=token):
                self.assertIn(token, text)


if __name__ == "__main__":
    unittest.main()

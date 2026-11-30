from __future__ import annotations

import sys
import unittest
from pathlib import Path

_SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

import mail_desk_attachment_quarantine_index as quarantine_index_cli
import mail_desk_himalaya_client as himalaya_cli


class HimalayaClientParseArgsTests(unittest.TestCase):
    """Regression tests for Issue #145: root parent flags must survive subparsers."""

    _DIRECT_SUBCOMMANDS: list[tuple[str, list[str]]] = [
        ("list-folders", ["list-folders"]),
        ("list-envelopes", ["list-envelopes"]),
        ("read", ["read", "1"]),
        ("copy", ["copy", "1", "-t", "Archive"]),
        ("move", ["move", "1", "-t", "Archive"]),
        ("delete", ["delete", "1"]),
        ("search", ["search", "-q", "x"]),
        ("save-draft", ["save-draft", "-t", "a@b", "-s", "sub"]),
        ("save-raw-draft", ["save-raw-draft", "--eml", "data/x.eml"]),
        ("delete-draft", ["delete-draft", "1"]),
        ("replace-draft", ["replace-draft", "1", "-t", "a@b", "-s", "sub"]),
        ("diagnose-draft", ["diagnose-draft", "--request", "r.json", "--review", "v.json"]),
    ]

    def test_flags_before_subcommand_preserved_across_all_subcommands(self) -> None:
        for subcmd, sub_argv in self._DIRECT_SUBCOMMANDS:
            with self.subTest(subcommand=subcmd, style="long"):
                args = himalaya_cli.parse_args(["--account", "TARGET", "--json", *sub_argv])
                self.assertEqual(args.subcommand, subcmd)
                self.assertEqual(args.account, "TARGET")
                self.assertTrue(args.json)

            with self.subTest(subcommand=subcmd, style="short"):
                args = himalaya_cli.parse_args(["-a", "TARGET", "--json", *sub_argv])
                self.assertEqual(args.subcommand, subcmd)
                self.assertEqual(args.account, "TARGET")
                self.assertTrue(args.json)

    def test_flags_after_subcommand_preserved(self) -> None:
        args_long = himalaya_cli.parse_args(["list-folders", "--account", "TARGET", "--json"])
        self.assertEqual(args_long.subcommand, "list-folders")
        self.assertEqual(args_long.account, "TARGET")
        self.assertTrue(args_long.json)

        args_short = himalaya_cli.parse_args(["list-folders", "-a", "TARGET"])
        self.assertEqual(args_short.subcommand, "list-folders")
        self.assertEqual(args_short.account, "TARGET")
        self.assertFalse(args_short.json)

    def test_no_flags_defaults_applied(self) -> None:
        args_sub = himalaya_cli.parse_args(["list-folders"])
        self.assertEqual(args_sub.subcommand, "list-folders")
        self.assertIsNone(args_sub.account)
        self.assertFalse(args_sub.json)

        args_input = himalaya_cli.parse_args(["--input", "op.json"])
        self.assertIsNone(args_input.subcommand)
        self.assertIsNone(args_input.account)
        self.assertFalse(args_input.json)
        self.assertEqual(args_input.input, "op.json")

    def test_flags_before_and_after_subcommand_later_wins(self) -> None:
        args = himalaya_cli.parse_args(["--account", "A", "list-folders", "--account", "B"])
        self.assertEqual(args.account, "B")
        self.assertFalse(args.json)


class QuarantineIndexParseArgsTests(unittest.TestCase):
    """Regression tests for common parent flags in mail_desk_attachment_quarantine_index.py."""

    def test_common_flags_before_subcommand_preserved(self) -> None:
        for sub_argv in (["stats"], ["lookup", "--attachment-id", "att-1"], ["record"], ["reconcile"]):
            with self.subTest(subcommand=sub_argv[0]):
                args = quarantine_index_cli.parse_args(
                    [
                        "--no-json",
                        "--data-dir",
                        "data/mail-desk",
                        "--workspace-root",
                        ".",
                        "--lease-id",
                        "lease-1",
                        "--conversation-id",
                        "conv-1",
                        *sub_argv,
                    ]
                )
                self.assertEqual(args.subcommand, sub_argv[0])
                self.assertFalse(args.json)
                self.assertEqual(args.data_dir, Path("data/mail-desk"))
                self.assertEqual(args.workspace_root, Path("."))
                self.assertEqual(args.lease_id, "lease-1")
                self.assertEqual(args.conversation_id, "conv-1")

    def test_root_input_before_record_preserved(self) -> None:
        args = quarantine_index_cli.parse_args(["--input", "entry.json", "record"])
        self.assertEqual(args.subcommand, "record")
        self.assertEqual(args.input, Path("entry.json"))

    def test_flags_after_subcommand_preserved(self) -> None:
        args_stats = quarantine_index_cli.parse_args(["stats", "--no-json", "--data-dir", "data/custom"])
        self.assertEqual(args_stats.subcommand, "stats")
        self.assertFalse(args_stats.json)
        self.assertEqual(args_stats.data_dir, Path("data/custom"))

        args_rec = quarantine_index_cli.parse_args(["record", "--input", "entry.json", "--lease-id", "L1"])
        self.assertEqual(args_rec.subcommand, "record")
        self.assertEqual(args_rec.input, Path("entry.json"))
        self.assertEqual(args_rec.lease_id, "L1")
        self.assertTrue(args_rec.json)

    def test_no_flags_defaults_applied(self) -> None:
        args = quarantine_index_cli.parse_args(["stats"])
        self.assertEqual(args.subcommand, "stats")
        self.assertTrue(args.json)
        self.assertIsNone(args.data_dir)
        self.assertIsNone(args.workspace_root)
        self.assertIsNone(args.lease_id)
        self.assertIsNone(args.conversation_id)
        self.assertIsNone(args.input)


if __name__ == "__main__":
    unittest.main()

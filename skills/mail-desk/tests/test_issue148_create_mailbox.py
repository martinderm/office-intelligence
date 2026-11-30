"""TDD tests for Issue #148: create-mailbox / ensure-mailbox and Himalaya v3 folder create."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

_MAIL_DESK_ROOT = Path(__file__).resolve().parents[1]
_SCRIPTS_DIR = _MAIL_DESK_ROOT / "scripts"
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from core import himalaya_profile  # noqa: E402
import mail_desk_himalaya_client as client  # noqa: E402


def _v3_folder_envelope(mailboxes: list[dict[str, object]]) -> str:
    return json.dumps({"mailboxes": mailboxes, "errors": []})


class TranslateFolderCreateTests(unittest.TestCase):
    """Tests for _translate_folder / translate_v3_arguments on `folder create`."""

    def test_translate_root_folder_create(self) -> None:
        self.assertEqual(
            himalaya_profile.translate_v3_arguments(["folder", "create", "Projects"]),
            ["--json", "mailbox", "create", "Projects"],
        )

    def test_translate_folder_create_with_parent(self) -> None:
        self.assertEqual(
            himalaya_profile.translate_v3_arguments(
                ["folder", "create", "--parent", "Projects/2026", "Alpha"]
            ),
            ["--json", "mailbox", "create", "--parent", "Projects/2026", "Alpha"],
        )

    def test_translate_folder_create_strips_output_format(self) -> None:
        self.assertEqual(
            himalaya_profile.translate_v3_arguments(
                ["folder", "create", "-o", "json", "--parent", "Parent", "Leaf"]
            ),
            ["--json", "mailbox", "create", "--parent", "Parent", "Leaf"],
        )

    def test_translate_folder_create_errors_raise_profile_error(self) -> None:
        invalid_cases = [
            ["folder", "create"],
            ["folder", "create", ""],
            ["folder", "create", "   "],
            ["folder", "create", "--parent"],
            ["folder", "create", "--parent", "", "Leaf"],
            ["folder", "create", "--parent", "   ", "Leaf"],
            ["folder", "create", "One", "Two"],
            ["folder", "create", "--parent", "Parent", "One", "Two"],
        ]
        for argv in invalid_cases:
            with self.subTest(argv=argv):
                with self.assertRaises(himalaya_profile.ProfileError) as ctx:
                    himalaya_profile.translate_v3_arguments(argv)
                self.assertEqual(ctx.exception.reason_code, himalaya_profile.COMMAND_UNSUPPORTED_REASON)


class OpCreateMailboxV3Tests(unittest.TestCase):
    """Tests for op_create_mailbox under Himalaya v3."""

    def test_v3_creates_hierarchy_step_by_step_with_parent(self) -> None:
        calls: list[tuple[list[str], str | None]] = []

        def fake_run(args: list[str], account: str | None = None, **kwargs: object) -> str:
            calls.append((list(args), account))
            if args[:2] == ["folder", "list"]:
                return _v3_folder_envelope([{"name": "INBOX", "delim": "/"}])
            return json.dumps({"ok": True})

        with patch.object(client, "run_himalaya", side_effect=fake_run):
            result = client.op_create_mailbox("Projects/2026/Alpha", account="work")

        self.assertEqual(
            calls,
            [
                (["folder", "list", "-o", "json"], "work"),
                (["folder", "create", "Projects"], "work"),
                (["folder", "create", "--parent", "Projects", "2026"], "work"),
                (["folder", "create", "--parent", "Projects/2026", "Alpha"], "work"),
            ],
        )
        self.assertEqual(
            result,
            {
                "mailbox": "Projects/2026/Alpha",
                "delimiter": "/",
                "profile": "v3",
                "levels": ["Projects", "Projects/2026", "Projects/2026/Alpha"],
                "created": ["Projects", "Projects/2026", "Projects/2026/Alpha"],
                "already_existing": [],
                "created_count": 3,
                "already_existing_count": 0,
                "account": "work",
            },
        )

    def test_v3_idempotent_skips_existing_levels(self) -> None:
        calls: list[list[str]] = []

        def fake_run(args: list[str], account: str | None = None, **kwargs: object) -> str:
            calls.append(list(args))
            if args[:2] == ["folder", "list"]:
                return _v3_folder_envelope(
                    [
                        {"name": "INBOX", "delim": "/"},
                        {"name": "Projects", "delim": "/"},
                        {"name": "Projects/2026", "delim": "/"},
                    ]
                )
            return json.dumps({"ok": True})

        with patch.object(client, "run_himalaya", side_effect=fake_run):
            result = client.op_create_mailbox("Projects/2026/Alpha")

        self.assertEqual(
            calls,
            [
                ["folder", "list", "-o", "json"],
                ["folder", "create", "--parent", "Projects/2026", "Alpha"],
            ],
        )
        self.assertEqual(result["created"], ["Projects/2026/Alpha"])
        self.assertEqual(result["already_existing"], ["Projects", "Projects/2026"])
        self.assertEqual(result["created_count"], 1)
        self.assertEqual(result["already_existing_count"], 2)

    def test_v3_idempotent_when_full_mailbox_already_exists(self) -> None:
        calls: list[list[str]] = []

        def fake_run(args: list[str], account: str | None = None, **kwargs: object) -> str:
            calls.append(list(args))
            if args[:2] == ["folder", "list"]:
                return _v3_folder_envelope(
                    [
                        {"name": "Projects", "delim": "/"},
                        {"name": "Projects/2026", "delim": "/"},
                        {"name": "Projects/2026/Alpha", "delim": "/"},
                    ]
                )
            return json.dumps({"ok": True})

        with patch.object(client, "run_himalaya", side_effect=fake_run):
            result = client.op_create_mailbox("Projects/2026/Alpha")

        self.assertEqual(calls, [["folder", "list", "-o", "json"]])
        self.assertEqual(result["created"], [])
        self.assertEqual(result["already_existing"], ["Projects", "Projects/2026", "Projects/2026/Alpha"])
        self.assertEqual(result["created_count"], 0)
        self.assertEqual(result["already_existing_count"], 3)

    def test_v3_custom_delimiter_from_folder_delim_and_delimiter_fields(self) -> None:
        for field_name in ("delim", "delimiter"):
            with self.subTest(field_name=field_name):
                calls: list[list[str]] = []

                def fake_run(args: list[str], account: str | None = None, **kwargs: object) -> str:
                    calls.append(list(args))
                    if args[:2] == ["folder", "list"]:
                        return _v3_folder_envelope([{"name": "INBOX", field_name: "."}])
                    return json.dumps({"ok": True})

                with patch.object(client, "run_himalaya", side_effect=fake_run):
                    result = client.op_create_mailbox("Projects.2026.Alpha")

                self.assertEqual(result["delimiter"], ".")
                self.assertEqual(result["levels"], ["Projects", "Projects.2026", "Projects.2026.Alpha"])
                self.assertEqual(
                    calls,
                    [
                        ["folder", "list", "-o", "json"],
                        ["folder", "create", "Projects"],
                        ["folder", "create", "--parent", "Projects", "2026"],
                        ["folder", "create", "--parent", "Projects.2026", "Alpha"],
                    ],
                )

    def test_v3_explicit_delimiter_overrides_folder_response(self) -> None:
        calls: list[list[str]] = []

        def fake_run(args: list[str], account: str | None = None, **kwargs: object) -> str:
            calls.append(list(args))
            if args[:2] == ["folder", "list"]:
                return _v3_folder_envelope([{"name": "INBOX", "delim": "/"}])
            return json.dumps({"ok": True})

        with patch.object(client, "run_himalaya", side_effect=fake_run):
            result = client.op_create_mailbox("Projects.2026", delimiter=".")

        self.assertEqual(result["delimiter"], ".")
        self.assertEqual(result["levels"], ["Projects", "Projects.2026"])
        self.assertEqual(
            calls,
            [
                ["folder", "list", "-o", "json"],
                ["folder", "create", "Projects"],
                ["folder", "create", "--parent", "Projects", "2026"],
            ],
        )

    def test_v3_rejects_slash_in_segment_when_delimiter_is_not_slash(self) -> None:
        calls: list[list[str]] = []

        def fake_run(args: list[str], account: str | None = None, **kwargs: object) -> str:
            calls.append(list(args))
            return _v3_folder_envelope([{"name": "INBOX", "delim": "."}])

        with patch.object(client, "run_himalaya", side_effect=fake_run):
            with self.assertRaises(ValueError):
                client.op_create_mailbox("Projects.2026/Alpha")

        self.assertEqual(calls, [["folder", "list", "-o", "json"]])

    def test_invalid_path_or_delimiter_raises_before_cli_call(self) -> None:
        pre_cli_invalid_paths = ["", "   ", "Projects\rFoo", "Projects\nFoo", "Projects\x00Foo"]
        for bad_path in pre_cli_invalid_paths:
            with self.subTest(bad_path=bad_path):
                with patch.object(client, "run_himalaya") as mock_run:
                    with self.assertRaises(ValueError):
                        client.op_create_mailbox(bad_path)
                    mock_run.assert_not_called()

        invalid_delimiters = ["", " ", "\n", "\x00", "::"]
        for bad_delim in invalid_delimiters:
            with self.subTest(bad_delim=bad_delim):
                with patch.object(client, "run_himalaya") as mock_run:
                    with self.assertRaises(ValueError):
                        client.op_create_mailbox("Projects", delimiter=bad_delim)
                    mock_run.assert_not_called()

    def test_invalid_segments_raise_value_error_without_create_calls(self) -> None:
        bad_segment_paths = ["/Projects", "Projects/", "Projects//Foo", "Projects/ /Foo"]
        for bad_path in bad_segment_paths:
            with self.subTest(bad_path=bad_path):
                calls: list[list[str]] = []

                def fake_run(args: list[str], account: str | None = None, **kwargs: object) -> str:
                    calls.append(list(args))
                    return _v3_folder_envelope([{"name": "INBOX", "delim": "/"}])

                with patch.object(client, "run_himalaya", side_effect=fake_run):
                    with self.assertRaises(ValueError):
                        client.op_create_mailbox(bad_path)

                self.assertTrue(all(c[:2] != ["folder", "create"] for c in calls))


class OpCreateMailboxV1Tests(unittest.TestCase):
    """Tests for op_create_mailbox under Himalaya v1."""

    def test_v1_creates_missing_levels_with_full_path(self) -> None:
        calls: list[tuple[list[str], str | None]] = []

        def fake_run(args: list[str], account: str | None = None, **kwargs: object) -> str:
            calls.append((list(args), account))
            if args[:2] == ["folder", "list"]:
                return json.dumps([{"name": "INBOX"}, {"name": "Projects"}])
            return json.dumps({"ok": True})

        with patch.object(client, "run_himalaya", side_effect=fake_run):
            result = client.op_create_mailbox("Projects/2026/Alpha", account="v1acc")

        self.assertEqual(
            calls,
            [
                (["folder", "list", "-o", "json"], "v1acc"),
                (["folder", "create", "Projects/2026"], "v1acc"),
                (["folder", "create", "Projects/2026/Alpha"], "v1acc"),
            ],
        )
        self.assertEqual(
            result,
            {
                "mailbox": "Projects/2026/Alpha",
                "delimiter": "/",
                "profile": "v1",
                "levels": ["Projects", "Projects/2026", "Projects/2026/Alpha"],
                "created": ["Projects/2026", "Projects/2026/Alpha"],
                "already_existing": ["Projects"],
                "created_count": 2,
                "already_existing_count": 1,
                "account": "v1acc",
            },
        )


class CreateMailboxCliAndManifestTests(unittest.TestCase):
    """Tests for create-mailbox / ensure-mailbox CLI parsing, main(), and execute_manifest()."""

    def test_parse_args_create_and_ensure_mailbox_flags_before_and_after(self) -> None:
        for subcmd in ("create-mailbox", "ensure-mailbox"):
            with self.subTest(subcmd=subcmd, order="before"):
                args = client.parse_args(
                    ["--account", "TARGET", "--json", subcmd, "Projects/2026", "--delimiter", "."]
                )
                self.assertEqual(args.subcommand, subcmd)
                self.assertEqual(args.account, "TARGET")
                self.assertTrue(args.json)
                self.assertEqual(args.mailbox, "Projects/2026")
                self.assertEqual(args.delimiter, ".")

            with self.subTest(subcmd=subcmd, order="after"):
                args = client.parse_args(
                    [subcmd, "Projects/2026", "-a", "TARGET", "--json", "--delimiter", "."]
                )
                self.assertEqual(args.subcommand, subcmd)
                self.assertEqual(args.account, "TARGET")
                self.assertTrue(args.json)
                self.assertEqual(args.mailbox, "Projects/2026")
                self.assertEqual(args.delimiter, ".")

    def test_main_create_and_ensure_mailbox_json_output(self) -> None:
        for subcmd in ("create-mailbox", "ensure-mailbox"):
            with self.subTest(subcmd=subcmd):
                fake_result = {
                    "mailbox": "Projects/2026",
                    "delimiter": "/",
                    "profile": "v3",
                    "levels": ["Projects", "Projects/2026"],
                    "created": ["Projects/2026"],
                    "already_existing": ["Projects"],
                    "created_count": 1,
                    "already_existing_count": 1,
                    "account": "work",
                }
                buf = io.StringIO()
                with (
                    patch.object(client, "op_create_mailbox", return_value=fake_result) as mock_op,
                    redirect_stdout(buf),
                ):
                    rc = client.main(
                        ["--account", "work", "--json", subcmd, "Projects/2026", "--delimiter", "/"]
                    )

                self.assertEqual(rc, 0)
                mock_op.assert_called_once_with(
                    mailbox_path="Projects/2026", account="work", delimiter="/"
                )
                payload = json.loads(buf.getvalue())
                self.assertTrue(payload["success"])
                self.assertEqual(payload["data"]["operation"], subcmd.replace("-", "_"))
                self.assertEqual(payload["data"]["result"], fake_result)

    def test_execute_manifest_create_and_ensure_mailbox(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            manifest_path = Path(tmpdir) / "manifest.json"
            manifest_path.write_text(
                json.dumps(
                    {
                        "account": "manifest-acc",
                        "delete_input_on_success": False,
                        "operations": [
                            {"action": "create_mailbox", "mailbox": "Projects/2026", "delimiter": "/"},
                            {"action": "ensure_mailbox", "mailbox": "Archive.2026", "delimiter": "."},
                        ],
                    }
                ),
                encoding="utf-8",
            )
            with patch.object(
                client,
                "op_create_mailbox",
                side_effect=[{"mailbox": "Projects/2026"}, {"mailbox": "Archive.2026"}],
            ) as mock_op:
                res = client.execute_manifest(manifest_path)

        self.assertTrue(res["all_succeeded"])
        self.assertEqual(len(res["results"]), 2)
        self.assertEqual(
            mock_op.call_args_list[0].kwargs,
            {"mailbox_path": "Projects/2026", "account": "manifest-acc", "delimiter": "/"},
        )
        self.assertEqual(
            mock_op.call_args_list[1].kwargs,
            {"mailbox_path": "Archive.2026", "account": "manifest-acc", "delimiter": "."},
        )


if __name__ == "__main__":
    unittest.main()

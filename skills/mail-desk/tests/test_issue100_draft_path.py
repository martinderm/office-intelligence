"""Issue #100 draft-path TDD contract tests (hermetic, no real mailbox/network).

Covers the MIME compiler, exact raw Message-ID preservation, reply/forward
drafts, save-draft threading guard/options/account From/idempotency, dry-run raw
validation, read-only draft listing, structured Message-ID lookup/verify and
manifest/CLI/docs wiring.  All mailbox I/O is the synthetic in-process
``MailboxBoundary``/``V3MailboxTransport``; workspaces and journals live in
temporary directories and the real workspace-lock guard is used read/write only
inside that temporary workspace.
"""

from __future__ import annotations

import base64
import contextlib
import email
import email.policy
import email.utils
import hashlib
import io
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

MAIL_DESK_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MAIL_DESK_ROOT / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import mail_desk_himalaya_client as client  # noqa: E402
from core import diagnostics as diag  # noqa: E402
from core import draft_attachments as da  # noqa: E402
from core import drafts  # noqa: E402
from core import himalaya  # noqa: E402
from core.common import normalize_message_id  # noqa: E402
from draft_attachment_fixtures import MailboxBoundary, make_workspace  # noqa: E402
from himalaya_fixtures import himalaya_stdin_normalize  # noqa: E402
from himalaya_v3_fixtures import (  # noqa: E402
    V3MailboxTransport,
    parse_command,
    patched_himalaya,
    v3_envelope,
    v3_message_view,
)
from raw_eml_fixtures import DEFAULT_DATE, make_eml  # noqa: E402
from test_draft_attachments_save import guard_root  # noqa: E402

BINARY = bytes(range(256)) * 20  # 5120 bytes, every byte value
UNICODE_FILE = "memory/cloud/Notiz Ärger.txt"
UNICODE_BYTES = "Grüße – äöü 🎯\r\nzweite Zeile\n".encode("utf-8")
SOURCE_DATE = "Sat, 07 Nov 2026 12:00:00 +0100"
SOURCE_FOLDER = "INBOX"
SOURCE_ID = "41"
SOURCE_MID = "<CAKg+AbC@Mail.GMail.COM>"
SOURCE_NORM = "cakg+abc@mail.gmail.com"
SOURCE_REPLY_TO = "reply@example.org"
SOURCE_CC = "cc@example.org"
ACCOUNT_EMAIL = "me@example.org"

#: Chosen explicit reason codes for the new draft-path guards.
UNTHREADED_REASON = "draft_unthreaded_reply_refused"
IDEMPOTENCY_CONFLICT_REASON = "draft_idempotency_conflict"
IDEMPOTENCY_AMBIGUOUS_REASON = "draft_idempotency_state_ambiguous"
SOURCE_INVALID_REASON = "draft_source_invalid"


def source_raw(
    subject: str = "Angebot Q4",
    *,
    message_id: str = SOURCE_MID,
    references: str | None = "<Root@Example.COM> <Parent@Example.COM>",
    in_reply_to: str | None = "<Parent@Example.COM>",
    reply_to: str | None = SOURCE_REPLY_TO,
    cc: str = f"{SOURCE_CC}, {ACCOUNT_EMAIL}, {SOURCE_CC}",
) -> str:
    lines = [
        "From: Sender Person <sender@example.org>",
        f"Reply-To: {reply_to}" if reply_to else None,
        f"To: {ACCOUNT_EMAIL}",
        f"Cc: {cc}" if cc else None,
        f"Subject: {subject}",
        f"Date: {SOURCE_DATE}",
        f"Message-ID: {message_id}",
        f"In-Reply-To: {in_reply_to}" if in_reply_to else None,
        f"References: {references}" if references else None,
        "MIME-Version: 1.0",
        "Content-Type: text/plain; charset=utf-8",
        "Content-Transfer-Encoding: 8bit",
        "",
        "Original Zeile eins.",
        "Original Zeile zwei.",
    ]
    return "\r\n".join(line for line in lines if line is not None) + "\r\n"


class SourceBoundary(MailboxBoundary):
    """MailboxBoundary plus full header/body read for source-derived drafts."""

    def _read_header(self, tokens: list[str], kwargs: dict) -> object:
        folder = self._token_after(tokens, "-f") or "INBOX"
        message = self._find(folder, tokens[-1])
        if message is None:
            return self._ok(kwargs, "", "no such envelope", 1)
        header_block, _sep, body = message["raw"].partition("\r\n\r\n")
        text = header_block.replace("\r\n", "\n") + "\n\n" + body.replace("\r\n", "\n")
        return self._ok(kwargs, text)

    @staticmethod
    def _token_after(tokens: list[str], flag: str) -> str | None:
        try:
            index = tokens.index(flag)
        except ValueError:
            return None
        return str(tokens[index + 1]) if index + 1 < len(tokens) else None


def parse_raw(raw: str):
    return email.message_from_string(raw, policy=email.policy.SMTPUTF8)


def header_lines(raw: str) -> list[str]:
    return raw.split("\r\n\r\n", 1)[0].replace("\r\n", "\n").splitlines()


def addresses(value: object) -> list[str]:
    return [addr for _name, addr in email.utils.getaddresses([str(value or "")])]


def plain_body(raw: str) -> str:
    message = parse_raw(raw)
    body = message.get_body(preferencelist=("plain",))
    return body.get_content() if body is not None else ""


class DraftPathHarness(unittest.TestCase):
    LEASE = "issue100-draft-lease"

    def setUp(self) -> None:
        self.guard = guard_root()
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = make_workspace(Path(self._tmp.name))
        guard = diag._load_workspace_lock_guard(self.guard)
        acquired = guard.acquire_workspace_lock(self.root, harness="test", lease_id=self.LEASE)
        self.assertEqual("Acquired", acquired.state)
        self.config_path = Path(self._tmp.name) / "config.toml"
        self.config_path.write_text(
            "[accounts.demo]\ndefault = true\nemail = \"me@example.org\"\n"
            "[accounts.demo.imap]\nserver = \"imap.example.org\"\n",
            encoding="utf-8",
        )
        self.box = SourceBoundary()
        self.files = {"data/report.pdf": BINARY, UNICODE_FILE: UNICODE_BYTES}
        for relative, data in self.files.items():
            target = self.root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        environment = {
            "MAIL_DESK_DATA_DIR": str(self.root / "data" / "mail-desk"),
            "WORKSPACE_LOCK_LEASE_ID": self.LEASE,
            "WORKSPACE_LOCK_ROOT": str(self.guard),
        }
        patcher = patch.dict(os.environ, environment)
        patcher.start()
        self.addCleanup(patcher.stop)
        resolve = patch.object(
            himalaya, "resolve_himalaya_invocation", return_value=("himalaya", self.config_path)
        )
        run = patch.object(himalaya.subprocess, "run", self.box)
        resolve.start()
        run.start()
        self.addCleanup(resolve.stop)
        self.addCleanup(run.stop)
        self.reset_source()

    def reset_source(
        self,
        *,
        subject: str = "Angebot Q4",
        folder: str = SOURCE_FOLDER,
        envelope_id: str = SOURCE_ID,
        raw: str | None = None,
    ) -> None:
        self.box.messages = {}
        self.box.calls.clear()
        self.box.saved_payloads.clear()
        self.box._next_id = 42
        self.box.seed(folder, raw if raw is not None else source_raw(subject), envelope_id=envelope_id)

    def make_journal(self, run_id: str = "issue100") -> drafts.DraftJournal:
        return drafts.DraftJournal(self.root / "data" / "mail-desk", run_id)

    def snapshot_data_dir(self) -> dict[str, bytes]:
        base = self.root / "data" / "mail-desk"
        return {
            path.relative_to(base).as_posix(): path.read_bytes()
            for path in base.rglob("*")
            if path.is_file()
        }

    def cli(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", ["client", *argv]), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = client.main()
            except SystemExit as exc:
                code = int(exc.code or 0)
        return code, out.getvalue(), err.getvalue()

    def draft_params(self, **overrides: object) -> dict:
        params: dict = {
            "subject": "Angebot Q4",
            "to": "empf@example.org",
            "body": "Antworttext",
            "account": "demo",
            "message_id": "<new@example.org>",
            "date": SOURCE_DATE,
            "from_addr": ACCOUNT_EMAIL,
            "workspace_root": self.root,
            "journal": self.make_journal(),
            "lease_id": self.LEASE,
            "lock_root": self.guard,
        }
        params.update(overrides)
        return params


def call_save_draft(params: dict):
    local = dict(params)
    subject = local.pop("subject")
    to = local.pop("to")
    body = local.pop("body")
    return drafts.save_draft(subject, to, body, **local)


class MimeCompilerTests(unittest.TestCase):
    """Shared ``core.mime.build_message`` contract and old builder compatibility."""

    def compiler(self):
        from core import mime as mime_compiler

        return mime_compiler

    def test_build_message_emits_explicit_exact_threading_headers_and_encodes_non_ascii(self) -> None:
        compiler = self.compiler()
        raw, normalized, date = compiler.build_message(
            subject="Prüfung – Kärnten 🎯",
            to="Empfänger Öztürk <a@example.org>",
            body="Grüße aus Wien",
            from_addr="Absender Müller <me@example.org>",
            date=SOURCE_DATE,
            message_id="<CAKg+New@Mail.GMail.COM>",
            in_reply_to=SOURCE_MID,
            references=["<Root@Example.COM>", SOURCE_MID, "<root@example.com>"],
        )
        self.assertEqual("cakg+new@mail.gmail.com", normalized)
        self.assertEqual(SOURCE_DATE, date)
        self.assertTrue(raw.endswith("\r\n"))
        lines = header_lines(raw)
        self.assertIn("Message-ID: <CAKg+New@Mail.GMail.COM>", lines)
        self.assertIn(f"In-Reply-To: {SOURCE_MID}", lines)
        self.assertIn("References: <Root@Example.COM> <CAKg+AbC@Mail.GMail.COM>", lines)
        for name in ("Message-ID", "In-Reply-To", "References"):
            line = next(line for line in lines if line.startswith(name + ":"))
            self.assertNotIn("=?", line, f"{name} must never be RFC 2047 encoded")
            self.assertTrue(line.isascii())
        header_block = raw.split("\r\n\r\n", 1)[0]
        self.assertTrue(header_block.isascii(), "Subject and display names must be encoded")
        self.assertIn("=?", header_block)
        parsed = parse_raw(raw)
        self.assertEqual("Prüfung – Kärnten 🎯", str(parsed["Subject"]))
        self.assertIn("Öztürk", str(parsed["To"]))
        self.assertIn("Müller", str(parsed["From"]))

    def test_build_message_deduplicates_references_and_appends_source_id_if_absent(self) -> None:
        compiler = self.compiler()
        raw, _norm, _date = compiler.build_message(
            subject="Re: Angebot",
            to="a@example.org",
            body="Text",
            message_id="<new1@example.org>",
            in_reply_to=SOURCE_MID,
            references=["<Root@Example.COM>", "<Parent@Example.COM>"],
        )
        self.assertIn(
            f"References: <Root@Example.COM> <Parent@Example.COM> {SOURCE_MID}",
            header_lines(raw),
        )
        raw2, _norm, _date = compiler.build_message(
            subject="Re: Angebot",
            to="a@example.org",
            body="Text",
            message_id="<new2@example.org>",
            in_reply_to=SOURCE_MID,
            references=["<Root@Example.COM>", SOURCE_MID, "<root@example.com>"],
        )
        self.assertIn("References: <Root@Example.COM> <CAKg+AbC@Mail.GMail.COM>", header_lines(raw2))
        references_header = next(line for line in header_lines(raw2) if line.startswith("References:"))
        self.assertEqual(1, references_header.count(SOURCE_MID))
        self.assertIn(f"In-Reply-To: {SOURCE_MID}", header_lines(raw2))
        self.assertNotIn("<root@example.com>", raw2)
        raw3, _norm, _date = compiler.build_message(
            subject="Re: Angebot",
            to="a@example.org",
            body="Text",
            message_id="<new3@example.org>",
            in_reply_to=SOURCE_MID,
            references=[],
        )
        self.assertIn(f"References: {SOURCE_MID}", header_lines(raw3))

    def test_build_message_attachments_are_base64_with_sha256_roundtrip(self) -> None:
        compiler = self.compiler()
        payload = bytes(range(256)) * 9 + b"\r\n\x00\xff"
        prepared = da.DraftAttachment(
            "report.bin",
            "application/octet-stream",
            payload,
            len(payload),
            hashlib.sha256(payload).hexdigest(),
        )
        raw, _norm, _date = compiler.build_message(
            subject="Anhang",
            to="a@example.org",
            body="Anbei",
            message_id="<att@example.org>",
            attachments=[prepared],
        )
        self.assertNotIn("\n", raw.replace("\r\n", ""), "CRLF only")
        self.assertNotIn("\r", raw.replace("\r\n", ""), "no lone CR")
        parsed = parse_raw(raw)
        self.assertEqual("multipart/mixed", parsed.get_content_type())
        attachments = list(parsed.iter_attachments())
        self.assertEqual(1, len(attachments))
        part = attachments[0]
        self.assertEqual("report.bin", part.get_filename())
        self.assertEqual("application/octet-stream", part.get_content_type())
        self.assertEqual("attachment", part.get_content_disposition())
        self.assertEqual("base64", part["Content-Transfer-Encoding"])
        decoded = part.get_payload(decode=True)
        self.assertEqual(payload, decoded)
        self.assertEqual(hashlib.sha256(payload).hexdigest(), hashlib.sha256(decoded).hexdigest())
        self.assertIn(base64.b64encode(payload[:6]).decode("ascii")[:8], raw)

    def test_old_build_draft_message_behavior_remains_available(self) -> None:
        raw, normalized, date = drafts.build_draft_message(
            "Prüfung – Kärnten",
            "Empfänger <a@example.org>",
            "Grüße\nZeile zwei",
            from_addr="me@example.org",
            cc="cc@example.org",
            date=SOURCE_DATE,
            message_id="<golden@example.org>",
        )
        self.assertEqual("golden@example.org", normalized)
        self.assertEqual(SOURCE_DATE, date)
        self.assertIn("Subject: Prüfung – Kärnten", raw)
        self.assertNotIn("=?", raw, "compatibility builder keeps raw UTF-8 headers")
        self.assertTrue(raw.endswith("\r\n"))
        parsed = parse_raw(raw)
        self.assertEqual("Prüfung – Kärnten", str(parsed["Subject"]))
        self.assertEqual("Grüße\nZeile zwei\n", plain_body(raw))


class RawMessageIdPreservationTests(unittest.TestCase):
    """Read path preserves the exact raw Message-ID beside normalized identity."""

    def test_details_from_v3_view_preserves_exact_case_from_payload_and_header(self) -> None:
        variants = []
        variants.append(v3_message_view("41", message_id=SOURCE_MID, subject="Alt"))
        bracketed = v3_message_view("41", message_id="CAKg+AbC@Mail.GMail.COM", subject="Alt")
        variants.append(bracketed)
        header_only = v3_message_view("41", message_id=SOURCE_MID, subject="Alt")
        header_only["messageId"] = None
        header_only["headers"]["messageId"] = "CAKg+AbC@Mail.GMail.COM"
        variants.append(header_only)
        for payload in variants:
            with self.subTest(payload_message_id=payload.get("messageId")):
                result = himalaya._details_from_v3_view(
                    "41",
                    "INBOX",
                    payload,
                    preview_lines=2,
                    full_body=False,
                    fallback_envelope=None,
                    attachments_list=[],
                    attachment_status="none",
                    attachment_error=None,
                )
                self.assertEqual(SOURCE_NORM, result["message_id"])
                self.assertEqual(SOURCE_MID, result["raw_message_id"])

    def test_get_single_email_details_keeps_raw_mixed_case_message_id(self) -> None:
        transport = V3MailboxTransport()
        transport.add_envelope("INBOX", v3_envelope("41", message_id=SOURCE_MID, subject="Alt"))
        view = v3_message_view("41", message_id=SOURCE_MID, subject="Alt")
        transport.on("message read", lambda command: json.dumps(view))
        with patched_himalaya(transport):
            result = himalaya.get_single_email_details(
                "41", folder="INBOX", preview_lines=2, inspect_attachments=False
            )
        self.assertEqual(SOURCE_NORM, result["message_id"])
        self.assertEqual(SOURCE_MID, result["raw_message_id"])

    def test_cli_read_json_exposes_exact_raw_message_id(self) -> None:
        transport = V3MailboxTransport()
        transport.add_envelope("INBOX", v3_envelope("41", message_id=SOURCE_MID, subject="Alt"))
        view = v3_message_view("41", message_id=SOURCE_MID, subject="Alt")
        transport.on("message read", lambda command: json.dumps(view))
        out = io.StringIO()
        with patched_himalaya(transport):
            with patch.object(sys, "argv", ["client", "read", "41", "-f", "INBOX", "--json"]), contextlib.redirect_stdout(out):
                code = client.main()
        self.assertEqual(0, code, out.getvalue())
        payload = json.loads(out.getvalue())
        result = payload["data"]["result"]
        self.assertEqual(SOURCE_NORM, result["message_id"])
        self.assertEqual(SOURCE_MID, result["raw_message_id"])


class ReplyForwardDraftTests(DraftPathHarness):
    def test_save_reply_draft_derives_recipients_subject_threading_and_original_block(self) -> None:
        result = drafts.save_reply_draft(
            source=f"{SOURCE_FOLDER}/{SOURCE_ID}",
            body="Neue Antwort",
            account="demo",
            workspace_root=self.root,
            journal=self.make_journal("reply"),
            lease_id=self.LEASE,
            lock_root=self.guard,
        )
        self.assertEqual(1, len(self.box.save_calls))
        raw = self.box.saved_payloads[0].decode("utf-8")
        parsed = parse_raw(raw)
        self.assertEqual("Re: Angebot Q4", str(parsed["Subject"]))
        self.assertEqual(["reply@example.org"], addresses(parsed["To"]))
        self.assertEqual(["cc@example.org"], addresses(parsed["Cc"]))
        self.assertNotIn(ACCOUNT_EMAIL, addresses(parsed["Cc"]))
        lines = header_lines(raw)
        self.assertIn(f"In-Reply-To: {SOURCE_MID}", lines)
        self.assertIn(
            "References: <Root@Example.COM> <Parent@Example.COM> <CAKg+AbC@Mail.GMail.COM>",
            lines,
        )
        for line in lines:
            if line.startswith(("In-Reply-To:", "References:")):
                self.assertNotIn("=?", line)
        message_id = str(parsed["Message-ID"])
        self.assertIn("<", message_id)
        self.assertNotEqual(normalize_message_id(SOURCE_MID), normalize_message_id(message_id))
        self.assertEqual(normalize_message_id(message_id), result["message_id"])
        self.assertIn(ACCOUNT_EMAIL, str(parsed["From"]))
        body = plain_body(raw)
        self.assertLess(body.index("Neue Antwort"), body.index("Original Zeile eins."))
        for token in ("From:", "Date:", "To:", "Subject:", "sender@example.org", SOURCE_DATE, "Angebot Q4", "Original Zeile eins."):
            self.assertIn(token, body)

    def test_save_reply_draft_preserves_existing_reply_prefix_and_appends_attachment_sha(self) -> None:
        self.reset_source(subject="Re: Angebot Q4")
        result = drafts.save_reply_draft(
            source=f"{SOURCE_FOLDER}/{SOURCE_ID}",
            body="Antwort mit Anhang",
            attachments=["data/report.pdf", UNICODE_FILE],
            message_id="<reply-att@example.org>",
            date=SOURCE_DATE,
            from_addr=ACCOUNT_EMAIL,
            account="demo",
            workspace_root=self.root,
            journal=self.make_journal("reply-att"),
            lease_id=self.LEASE,
            lock_root=self.guard,
        )
        self.assertEqual("content", result["verified"])
        self.assertEqual(2, result["attachment_count"])
        self.assertEqual(
            hashlib.sha256(BINARY).hexdigest(),
            result["attachments"][0]["sha256"],
        )
        self.assertEqual(hashlib.sha256(UNICODE_BYTES).hexdigest(), result["attachments"][1]["sha256"])
        raw = self.box.saved_payloads[0].decode("utf-8")
        parsed = parse_raw(raw)
        self.assertEqual("Re: Angebot Q4", str(parsed["Subject"]))
        self.assertEqual(1, raw.count("Subject: Re: Angebot Q4"))
        self.assertIn(f"In-Reply-To: {SOURCE_MID}", header_lines(raw))
        decoded = [part.get_payload(decode=True) for part in parsed.iter_attachments()]
        self.assertEqual([BINARY, UNICODE_BYTES], decoded)
        self.assertEqual(["report.pdf", "Notiz Ärger.txt"], [p.get_filename() for p in parsed.iter_attachments()])
        self.assertLess(plain_body(raw).index("Antwort mit Anhang"), plain_body(raw).index("Original Zeile eins."))

    def test_save_reply_draft_preserves_aw_prefix_preserving_existing_prefix(self) -> None:
        self.reset_source(subject="AW: Angebot Q4")
        drafts.save_reply_draft(
            source=f"{SOURCE_FOLDER}/{SOURCE_ID}",
            body="Antwort",
            message_id="<aw@example.org>",
            date=SOURCE_DATE,
            account="demo",
            workspace_root=self.root,
            journal=self.make_journal("reply-aw"),
            lease_id=self.LEASE,
            lock_root=self.guard,
        )
        raw = self.box.saved_payloads[0].decode("utf-8")
        self.assertEqual("AW: Angebot Q4", str(parse_raw(raw)["Subject"]))

    def test_save_reply_draft_parses_hierarchical_source_folder_and_id(self) -> None:
        folder = "Projekte/2026/Alpha"
        self.reset_source(folder=folder, envelope_id="42")
        drafts.save_reply_draft(
            source=f"{folder}/42",
            body="Antwort",
            message_id="<hier@example.org>",
            date=SOURCE_DATE,
            account="demo",
            workspace_root=self.root,
            journal=self.make_journal("reply-hier"),
            lease_id=self.LEASE,
            lock_root=self.guard,
        )
        raw = self.box.saved_payloads[0].decode("utf-8")
        self.assertIn(f"In-Reply-To: {SOURCE_MID}", header_lines(raw))
        self.assertEqual(1, len(self.box.save_calls))

    def test_invalid_source_specs_fail_closed_before_any_mailbox_write(self) -> None:
        for source in ("INBOX", "/41", "INBOX/"):
            with self.subTest(source=source):
                with self.assertRaises(drafts.DraftError) as raised:
                    drafts.save_reply_draft(
                        source=source,
                        body="Antwort",
                        account="demo",
                        workspace_root=self.root,
                        journal=self.make_journal("bad-source"),
                        lease_id=self.LEASE,
                        lock_root=self.guard,
                    )
                self.assertEqual(SOURCE_INVALID_REASON, raised.exception.reason_code)
                self.assertEqual([], self.box.save_calls)

    def test_save_forward_draft_has_no_threading_headers_and_weitergeleitete_block(self) -> None:
        result = drafts.save_forward_draft(
            source=f"{SOURCE_FOLDER}/{SOURCE_ID}",
            to="weiter@example.org",
            body="Zur Info",
            account="demo",
            workspace_root=self.root,
            journal=self.make_journal("forward"),
            lease_id=self.LEASE,
            lock_root=self.guard,
        )
        self.assertEqual(1, len(self.box.save_calls))
        raw = self.box.saved_payloads[0].decode("utf-8")
        parsed = parse_raw(raw)
        self.assertEqual("Fwd: Angebot Q4", str(parsed["Subject"]))
        self.assertEqual(["weiter@example.org"], addresses(parsed["To"]))
        self.assertIsNone(parsed.get("In-Reply-To"))
        self.assertIsNone(parsed.get("References"))
        lines = header_lines(raw)
        self.assertFalse(any(line.startswith(("In-Reply-To:", "References:")) for line in lines))
        self.assertNotEqual(
            normalize_message_id(SOURCE_MID),
            normalize_message_id(str(parsed["Message-ID"])),
        )
        self.assertEqual(normalize_message_id(str(parsed["Message-ID"])), result["message_id"])
        body = plain_body(raw)
        self.assertLess(body.index("Zur Info"), body.index("Weitergeleitete Nachricht"))
        self.assertLess(body.index("Weitergeleitete Nachricht"), body.index("Original Zeile eins."))
        for token in ("From:", "Date:", "To:", "Subject:", "sender@example.org", SOURCE_DATE, "Angebot Q4", "Original Zeile eins."):
            self.assertIn(token, body)

    def test_save_forward_draft_preserves_existing_fwd_prefix_and_verifies_attachment(self) -> None:
        self.reset_source(subject="Fwd: Angebot Q4")
        result = drafts.save_forward_draft(
            source=f"{SOURCE_FOLDER}/{SOURCE_ID}",
            to="weiter@example.org",
            body="FYI",
            attachments=["data/report.pdf"],
            message_id="<fwd-att@example.org>",
            date=SOURCE_DATE,
            from_addr=ACCOUNT_EMAIL,
            account="demo",
            workspace_root=self.root,
            journal=self.make_journal("forward-att"),
            lease_id=self.LEASE,
            lock_root=self.guard,
        )
        self.assertEqual("content", result["verified"])
        self.assertEqual(1, result["attachment_count"])
        self.assertEqual(hashlib.sha256(BINARY).hexdigest(), result["attachments"][0]["sha256"])
        raw = self.box.saved_payloads[0].decode("utf-8")
        parsed = parse_raw(raw)
        self.assertEqual("Fwd: Angebot Q4", str(parsed["Subject"]))
        self.assertEqual([BINARY], [p.get_payload(decode=True) for p in parsed.iter_attachments()])
        self.assertIsNone(parsed.get("In-Reply-To"))

    def test_text_only_reply_readback_fails_closed_when_in_reply_to_is_dropped_or_rewritten(self) -> None:
        cases = (
            (
                "dropped",
                lambda raw: re.sub(r"(?m)^In-Reply-To: [^\r\n]*\r\n", "", raw),
            ),
            (
                "rewritten",
                lambda raw: re.sub(
                    r"(?m)^In-Reply-To: [^\r\n]*\r\n",
                    "In-Reply-To: <rewritten@example.org>\r\n",
                    raw,
                ),
            ),
        )
        for index, (label, mutate) in enumerate(cases):
            with self.subTest(case=label):
                self.reset_source()
                mutated = {"changed": False}

                def mutate_once(raw: str, _mutate=mutate) -> str:
                    updated = _mutate(raw)
                    mutated["changed"] = updated != raw
                    return updated

                self.box.mutate_stored = mutate_once
                with self.assertRaises(drafts.DraftError) as raised:
                    drafts.save_reply_draft(
                        source=f"{SOURCE_FOLDER}/{SOURCE_ID}",
                        body="Antwort",
                        message_id=f"<reply-neg-{index}@example.org>",
                        date=SOURCE_DATE,
                        account="demo",
                        workspace_root=self.root,
                        journal=self.make_journal(f"reply-neg-{index}"),
                        lease_id=self.LEASE,
                        lock_root=self.guard,
                    )
                self.assertTrue(mutated["changed"], "fixture must mutate the stored In-Reply-To")
                self.assertEqual("draft_verification_failed", raised.exception.reason_code)
                self.assertEqual(1, len(self.box.save_calls))
        self.box.mutate_stored = None

    def test_threading_save_draft_readback_fails_closed_when_in_reply_to_is_dropped(self) -> None:
        self.box.mutate_stored = lambda raw: re.sub(r"(?m)^In-Reply-To: [^\r\n]*\r\n", "", raw)
        with self.assertRaises(drafts.DraftError) as raised:
            drafts.save_draft(
                "Re: Angebot Q4",
                "empf@example.org",
                "Antwort",
                account="demo",
                in_reply_to="<Parent@Example.COM>",
                references="<Root@Example.COM>",
                message_id="<thread-neg@example.org>",
                date=SOURCE_DATE,
            )
        self.assertEqual("draft_verification_failed", raised.exception.reason_code)
        self.assertEqual(1, len(self.box.save_calls))
        self.box.mutate_stored = None

    def test_text_only_reply_readback_error_fails_closed(self) -> None:
        self.box.on_save = lambda: setattr(self.box, "export_exit", 1)
        with self.assertRaises(drafts.DraftError) as raised:
            drafts.save_reply_draft(
                source=f"{SOURCE_FOLDER}/{SOURCE_ID}",
                body="Antwort",
                message_id="<reply-readerr@example.org>",
                date=SOURCE_DATE,
                account="demo",
                workspace_root=self.root,
                journal=self.make_journal("reply-readerr"),
                lease_id=self.LEASE,
                lock_root=self.guard,
            )
        self.assertEqual("draft_verification_failed", raised.exception.reason_code)
        self.assertEqual(1, len(self.box.save_calls))

    def test_cli_save_reply_draft_idempotency_key_reuses_and_conflicts(self) -> None:
        common = (
            "--source",
            f"{SOURCE_FOLDER}/{SOURCE_ID}",
            "--idempotency-key",
            "cli-reply-key",
            "-a",
            "demo",
            "--json",
        )
        code, out, err = self.cli("save-reply-draft", "-b", "Antwort", *common)
        self.assertEqual(0, code, out + err)
        first = json.loads(out)["data"]["result"]
        self.assertEqual(1, len(self.box.save_calls))
        code, out, err = self.cli("save-reply-draft", "-b", "Antwort", *common)
        self.assertEqual(0, code, out + err)
        second = json.loads(out)["data"]["result"]
        self.assertEqual(first["envelope_id"], second["envelope_id"])
        self.assertTrue(second.get("idempotency_reused"))
        self.assertEqual(1, len(self.box.save_calls))
        code, out, err = self.cli("save-reply-draft", "-b", "Anderer Text", *common)
        self.assertEqual(1, code, out + err)
        self.assertIn(IDEMPOTENCY_CONFLICT_REASON, out)
        self.assertEqual(1, len(self.box.save_calls))

    def test_cli_save_forward_draft_idempotency_key_reuses_and_conflicts(self) -> None:
        common = (
            "--source",
            f"{SOURCE_FOLDER}/{SOURCE_ID}",
            "-t",
            "weiter@example.org",
            "--idempotency-key",
            "cli-forward-key",
            "-a",
            "demo",
            "--json",
        )
        code, out, err = self.cli("save-forward-draft", "-b", "FYI", *common)
        self.assertEqual(0, code, out + err)
        first = json.loads(out)["data"]["result"]
        self.assertEqual(1, len(self.box.save_calls))
        code, out, err = self.cli("save-forward-draft", "-b", "FYI", *common)
        self.assertEqual(0, code, out + err)
        second = json.loads(out)["data"]["result"]
        self.assertEqual(first["envelope_id"], second["envelope_id"])
        self.assertTrue(second.get("idempotency_reused"))
        self.assertEqual(1, len(self.box.save_calls))
        code, out, err = self.cli("save-forward-draft", "-b", "Anderer Text", *common)
        self.assertEqual(1, code, out + err)
        self.assertIn(IDEMPOTENCY_CONFLICT_REASON, out)
        self.assertEqual(1, len(self.box.save_calls))

    def test_cli_save_reply_draft_and_save_forward_draft_wire_source_and_attach(self) -> None:
        code, out, err = self.cli(
            "save-reply-draft",
            "--source",
            f"{SOURCE_FOLDER}/{SOURCE_ID}",
            "-b",
            "Antwort",
            "--attach",
            "data/report.pdf",
            "-a",
            "demo",
            "--json",
        )
        self.assertEqual(0, code, out + err)
        payload = json.loads(out)
        self.assertEqual("save_reply_draft", payload["data"]["operation"])
        reply_result = payload["data"]["result"]
        self.assertEqual("content", reply_result["verified"])
        self.assertEqual(1, reply_result["attachment_count"])
        self.assertEqual(1, len(self.box.save_calls))

        code, out, err = self.cli(
            "save-forward-draft",
            "--source",
            f"{SOURCE_FOLDER}/{SOURCE_ID}",
            "-t",
            "weiter@example.org",
            "-b",
            "FYI",
            "--attach",
            "data/report.pdf",
            "-a",
            "demo",
            "--json",
        )
        self.assertEqual(0, code, out + err)
        payload = json.loads(out)
        self.assertEqual("save_forward_draft", payload["data"]["operation"])
        forward_result = payload["data"]["result"]
        self.assertEqual("content", forward_result["verified"])
        self.assertEqual(1, forward_result["attachment_count"])
        self.assertEqual(2, len(self.box.save_calls))
        forward_raw = self.box.saved_payloads[-1].decode("utf-8")
        self.assertIsNone(parse_raw(forward_raw).get("In-Reply-To"))
        self.assertIn("Weitergeleitete Nachricht", plain_body(forward_raw))


class SaveDraftNewContractTests(DraftPathHarness):
    def test_save_draft_supports_cc_bcc_threading_headers_with_attachment_verification(self) -> None:
        result = call_save_draft(
            self.draft_params(
                subject="Re: Angebot Q4",
                cc="cc@example.org",
                bcc="bcc@example.org",
                in_reply_to="<Parent@Example.COM>",
                references="<Root@Example.COM> <Parent@Example.COM>",
                message_id="<cc-bcc@example.org>",
                attachments=["data/report.pdf"],
            )
        )
        self.assertEqual("content", result["verified"])
        self.assertEqual(1, result["attachment_count"])
        raw = self.box.saved_payloads[0].decode("utf-8")
        parsed = parse_raw(raw)
        self.assertEqual(["cc@example.org"], addresses(parsed["Cc"]))
        self.assertEqual(["bcc@example.org"], addresses(parsed["Bcc"]))
        lines = header_lines(raw)
        self.assertIn("In-Reply-To: <Parent@Example.COM>", lines)
        self.assertIn("References: <Root@Example.COM> <Parent@Example.COM>", lines)
        for line in lines:
            if line.startswith(("In-Reply-To:", "References:")):
                self.assertNotIn("=?", line)

    def test_save_draft_derives_from_from_the_bound_account_config_email(self) -> None:
        result = drafts.save_draft(
            "Betreff",
            "empf@example.org",
            "Text",
            account="demo",
            message_id="<from-account@example.org>",
            date=SOURCE_DATE,
        )
        self.assertEqual("42", result["envelope_id"])
        raw = self.box.saved_payloads[0].decode("utf-8")
        parsed = parse_raw(raw)
        self.assertEqual([ACCOUNT_EMAIL], addresses(parsed["From"]))

    def test_reply_or_aw_subject_without_threading_headers_fails_closed_unless_overridden(self) -> None:
        for subject in ("Re: Angebot", "AW: Angebot"):
            with self.subTest(subject=subject):
                with self.assertRaises(drafts.DraftError) as raised:
                    drafts.save_draft(
                        subject,
                        "empf@example.org",
                        "Text",
                        account="demo",
                        message_id=f"<{subject[:2]}-blocked@example.org>",
                        date=SOURCE_DATE,
                    )
                self.assertEqual(UNTHREADED_REASON, raised.exception.reason_code)
                self.assertEqual([], self.box.save_calls)
        result = drafts.save_draft(
            "Re: Angebot",
            "empf@example.org",
            "Text",
            account="demo",
            message_id="<override@example.org>",
            date=SOURCE_DATE,
            allow_unthreaded=True,
        )
        self.assertEqual("42", result["envelope_id"])
        self.assertTrue(result.get("unthreaded_override"))
        raw = self.box.saved_payloads[-1].decode("utf-8")
        self.assertFalse(any(line.startswith("In-Reply-To:") for line in header_lines(raw)))
        result2 = drafts.save_draft(
            "Re: Angebot",
            "empf@example.org",
            "Text",
            account="demo",
            message_id="<threaded@example.org>",
            date=SOURCE_DATE,
            in_reply_to="<Parent@Example.COM>",
            references="<Root@Example.COM>",
        )
        self.assertFalse(result2.get("unthreaded_override"))
        raw2 = self.box.saved_payloads[-1].decode("utf-8")
        self.assertIn("In-Reply-To: <Parent@Example.COM>", header_lines(raw2))
        self.assertIn("References: <Root@Example.COM>", header_lines(raw2))

    def test_cli_save_draft_supports_cc_bcc_threading_guard_and_override(self) -> None:
        code, out, err = self.cli(
            "save-draft", "-t", "a@example.org", "-s", "Re: Betreff", "-b", "Text", "-a", "demo", "--json"
        )
        self.assertEqual(1, code, out + err)
        self.assertIn(UNTHREADED_REASON, out)
        self.assertEqual([], self.box.save_calls)
        code, out, err = self.cli(
            "save-draft",
            "-t",
            "a@example.org",
            "-s",
            "Re: Betreff",
            "-b",
            "Text",
            "--cc",
            "cc@example.org",
            "--bcc",
            "bcc@example.org",
            "--in-reply-to",
            "<Parent@Example.COM>",
            "--references",
            "<Root@Example.COM> <Parent@Example.COM>",
            "-a",
            "demo",
            "--json",
        )
        self.assertEqual(0, code, out + err)
        raw = self.box.saved_payloads[-1].decode("utf-8")
        parsed = parse_raw(raw)
        self.assertEqual(["cc@example.org"], addresses(parsed["Cc"]))
        self.assertEqual(["bcc@example.org"], addresses(parsed["Bcc"]))
        self.assertIn("In-Reply-To: <Parent@Example.COM>", header_lines(raw))
        self.assertIn("References: <Root@Example.COM> <Parent@Example.COM>", header_lines(raw))
        code, out, err = self.cli(
            "save-draft",
            "-t",
            "a@example.org",
            "-s",
            "AW: Betreff",
            "-b",
            "Text",
            "--allow-unthreaded",
            "-a",
            "demo",
            "--json",
        )
        self.assertEqual(0, code, out + err)
        payload = json.loads(out)
        self.assertTrue(payload["data"]["result"].get("unthreaded_override"))
        last_raw = self.box.saved_payloads[-1].decode("utf-8")
        self.assertFalse(any(line.startswith("In-Reply-To:") for line in header_lines(last_raw)))

    def test_idempotency_key_reuses_verified_draft_and_rejects_conflicting_payload(self) -> None:
        journal = self.make_journal("idem")
        params = self.draft_params(
            attachments=["data/report.pdf"],
            journal=journal,
            idempotency_key="key-123",
            message_id="<idem@example.org>",
        )
        first = call_save_draft(params)
        self.assertEqual(1, len(self.box.save_calls))
        second = call_save_draft(dict(params))
        self.assertEqual(1, len(self.box.save_calls), "same key/payload must not append twice")
        self.assertEqual(first["envelope_id"], second["envelope_id"])
        self.assertEqual(first["message_id"], second["message_id"])
        with self.assertRaises(drafts.DraftError) as raised:
            call_save_draft(dict(params, body="Anderer Text"))
        self.assertEqual(IDEMPOTENCY_CONFLICT_REASON, raised.exception.reason_code)
        self.assertEqual(1, len(self.box.save_calls))

    def test_idempotency_key_with_unverified_state_fails_closed_without_second_append(self) -> None:
        journal = self.make_journal("idem-ambiguous")
        params = self.draft_params(
            attachments=["data/report.pdf"],
            journal=journal,
            idempotency_key="key-ambiguous",
            message_id="<idem-amb@example.org>",
        )
        self.box.mutate_stored = lambda raw: raw.replace("<idem-amb@example.org>", "<other@example.org>")
        with self.assertRaises(drafts.DraftError) as first_error:
            call_save_draft(params)
        self.assertEqual("draft_verification_failed", first_error.exception.reason_code)
        self.assertEqual(1, len(self.box.save_calls))
        self.box.mutate_stored = None
        with self.assertRaises(drafts.DraftError) as raised:
            call_save_draft(dict(params))
        self.assertEqual(IDEMPOTENCY_AMBIGUOUS_REASON, raised.exception.reason_code)
        self.assertEqual(1, len(self.box.save_calls), "ambiguous key state must not append again")

    def test_cli_save_draft_idempotency_key_reuses_and_conflicts(self) -> None:
        code, out, err = self.cli(
            "save-draft", "-t", "a@example.org", "-s", "Betreff", "-b", "Text",
            "--idempotency-key", "cli-key", "-a", "demo", "--json",
        )
        self.assertEqual(0, code, out + err)
        first = json.loads(out)["data"]["result"]
        self.assertEqual(1, len(self.box.save_calls))
        code, out, err = self.cli(
            "save-draft", "-t", "a@example.org", "-s", "Betreff", "-b", "Text",
            "--idempotency-key", "cli-key", "-a", "demo", "--json",
        )
        self.assertEqual(0, code, out + err)
        second = json.loads(out)["data"]["result"]
        self.assertEqual(first["envelope_id"], second["envelope_id"])
        self.assertEqual(1, len(self.box.save_calls))
        code, out, err = self.cli(
            "save-draft", "-t", "a@example.org", "-s", "Betreff", "-b", "Anderer Text",
            "--idempotency-key", "cli-key", "-a", "demo", "--json",
        )
        self.assertEqual(1, code, out + err)
        self.assertIn(IDEMPOTENCY_CONFLICT_REASON, out)
        self.assertEqual(1, len(self.box.save_calls))


class ValidateRawDraftTests(DraftPathHarness):
    def setUp(self) -> None:
        super().setUp()
        self.valid_eml = make_eml(
            subject="Angebot – Prüfung",
            to="kunde@example.org",
            body="Anbei die Unterlagen.\n",
            message_id="<raw1@example.org>",
            date=DEFAULT_DATE,
            from_addr=ACCOUNT_EMAIL,
            attachments=[("report.pdf", "application/pdf", BINARY)],
        )
        target = self.root / "data" / "inbound" / "valid.eml"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(self.valid_eml)

    def test_cli_validate_raw_draft_dry_run_succeeds_with_zero_mailbox_or_journal_writes(self) -> None:
        before = self.snapshot_data_dir()
        code, out, err = self.cli(
            "validate-raw-draft", "--eml", "data/inbound/valid.eml", "-a", "demo", "--json"
        )
        self.assertEqual(0, code, out + err)
        payload = json.loads(out)
        self.assertEqual("validate_raw_draft", payload["data"]["operation"])
        result = payload["data"]["result"]
        self.assertTrue(result["valid"])
        self.assertEqual("raw1@example.org", result["message_id"])
        self.assertEqual(1, result["attachment_count"])
        self.assertEqual("report.pdf", result["attachments"][0]["filename"])
        self.assertEqual("application/pdf", result["attachments"][0]["content_type"])
        self.assertEqual(hashlib.sha256(BINARY).hexdigest(), result["attachments"][0]["sha256"])
        self.assertEqual([], self.box.calls, "validate-raw-draft must not touch the mailbox")
        self.assertEqual(before, self.snapshot_data_dir(), "no journal or other file may be written")

    def test_cli_validate_raw_draft_rejects_invalid_eml_fail_closed(self) -> None:
        bad = self.root / "data" / "inbound" / "bad.eml"
        bad.write_bytes(b"To: a@example.org\r\n\r\nText\r\n")
        before = self.snapshot_data_dir()
        code, out, err = self.cli("validate-raw-draft", "--eml", "data/inbound/bad.eml", "--json")
        self.assertEqual(1, code, out + err)
        payload = json.loads(out)
        self.assertEqual("RawEmlError", payload["error"]["type"])
        self.assertIn("'message-id' is missing", payload["error"]["details"]["reason"])
        self.assertEqual([], self.box.calls)
        self.assertEqual(before, self.snapshot_data_dir())

    def test_cli_validate_raw_draft_requires_eml_flag(self) -> None:
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                client.parse_args(["validate-raw-draft"])

    def test_op_validate_raw_draft_is_a_pure_dry_run(self) -> None:
        before = self.snapshot_data_dir()
        result = client.op_validate_raw_draft(
            eml="data/inbound/valid.eml",
            data_dir=self.root / "data" / "mail-desk",
        )
        self.assertTrue(result["valid"])
        self.assertEqual("raw1@example.org", result["message_id"])
        self.assertEqual(1, result["attachment_count"])
        self.assertEqual([], self.box.calls)
        self.assertEqual(before, self.snapshot_data_dir())


class ListDraftsTests(DraftPathHarness):
    def setUp(self) -> None:
        super().setUp()
        self.draft_raw = make_eml(
            subject="Angebot – Prüfung",
            to="kunde@example.org",
            body="Anbei die Unterlagen.\n",
            message_id="<draft-list@example.org>",
            date=DEFAULT_DATE,
            from_addr=ACCOUNT_EMAIL,
            attachments=[("report.pdf", "application/pdf", BINARY)],
        ).decode("utf-8")
        self.box.seed("Drafts", self.draft_raw, envelope_id="51")

    def assert_read_only(self) -> None:
        for command in self.box.commands():
            self.assertNotIn("save", command)
            self.assertNotIn("expunge", command)
            self.assertNotIn("delete", command)
            self.assertFalse(command[:2] == ["flag", "add"])

    def test_cli_list_drafts_json_returns_inventory_and_mutates_nothing(self) -> None:
        before = self.snapshot_data_dir()
        code, out, err = self.cli("list-drafts", "-a", "demo", "--json")
        self.assertEqual(0, code, out + err)
        payload = json.loads(out)
        self.assertEqual("list_drafts", payload["data"]["operation"])
        drafts_result = payload["data"]["result"]
        self.assertIsInstance(drafts_result, list)
        listed = next(item for item in drafts_result if str(item.get("envelope_id")) == "51")
        self.assertEqual("Angebot – Prüfung", listed["subject"])
        self.assertEqual("kunde@example.org", listed["to"])
        self.assertEqual(DEFAULT_DATE, listed["date"])
        self.assertEqual(1, len(listed["attachments"]))
        attachment = listed["attachments"][0]
        self.assertEqual("report.pdf", attachment["filename"])
        self.assertEqual("application/pdf", attachment["content_type"])
        self.assertEqual(hashlib.sha256(BINARY).hexdigest(), attachment["sha256"])
        self.assert_read_only()
        self.assertEqual(before, self.snapshot_data_dir(), "list-drafts must not write a journal or state")

    def test_op_list_drafts_returns_the_same_read_only_view(self) -> None:
        before = self.snapshot_data_dir()
        result = client.op_list_drafts(account="demo")
        self.assertIsInstance(result, list)
        self.assertEqual(["51"], [str(item["envelope_id"]) for item in result if str(item.get("envelope_id")) == "51"])
        self.assertEqual([], self.box.save_calls)
        self.assertEqual(before, self.snapshot_data_dir())


class LookupMessageIdTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.box = SourceBoundary()
        run = patch.object(himalaya.subprocess, "run", self.box)
        run.start()
        self.addCleanup(run.stop)

    def find_v1(self, *args, **kwargs):
        with patch.object(
            himalaya, "resolve_himalaya_invocation", return_value=("himalaya", Path("C:/fake/config.toml"))
        ):
            return himalaya.find_envelopes_by_message_id(*args, **kwargs)

    def _seed_many(self, count: int) -> None:
        for index in range(count):
            raw = (
                f"Message-ID: <fill{index}@example.org>\r\nSubject: Fill {index}\r\n"
                f"To: a@example.org\r\nDate: {DEFAULT_DATE}\r\n\r\nText\r\n"
            )
            self.box.seed("Drafts", raw, envelope_id=str(500 + index))

    def test_v1_incomplete_listing_exits_immediately_with_zero_message_reads(self) -> None:
        self._seed_many(50)
        ids, complete = self.find_v1(
            "Drafts", "<absent@example.org>", subject="Fill", account="demo", reserve=1
        )
        self.assertEqual([], ids)
        self.assertFalse(complete)
        self.assertEqual([], self.box.commands("message", "read"), "no sequential header reads when complete is already false")
        self.assertEqual(1, len(self.box.commands("envelope", "list")))

    def test_v1_reserve_overflow_also_exits_without_header_reads(self) -> None:
        self._seed_many(49)
        ids, complete = self.find_v1(
            "Drafts", "<absent@example.org>", subject="Fill", account="demo", reserve=2
        )
        self.assertEqual([], ids)
        self.assertFalse(complete)
        self.assertEqual([], self.box.commands("message", "read"))
        self.assertEqual(1, len(self.box.commands("envelope", "list")))

    def test_v3_uses_server_side_structured_mid_search_without_n_reads(self) -> None:
        transport = V3MailboxTransport(folders=("INBOX", "Drafts"))
        transport.add_envelope("Drafts", v3_envelope("43", message_id="other@example.org", subject="Andere"))
        transport.add_envelope("Drafts", v3_envelope("41", message_id="CAKg+AbC@Mail.GMail.COM", subject="Angebot"))
        with patched_himalaya(transport):
            ids, complete = himalaya.find_envelopes_by_message_id(
                "Drafts", SOURCE_MID, subject="Angebot", account="demo"
            )
        self.assertEqual(["41"], ids)
        self.assertTrue(complete)
        commands = [parse_command(argv) for argv in transport.mailbox_calls]
        names = [command.name for command in commands]
        self.assertIn("envelope search", names)
        self.assertNotIn("message read", names, "v3 lookup must not issue N sequential message reads")
        search = next(command for command in commands if command.name == "envelope search")
        self.assertEqual("Drafts", search.option("-m", "--mailbox"))
        self.assertIn(f"mid:{SOURCE_NORM}", search.positionals)

    def test_v3_unsupported_or_failed_structured_search_fails_closed_with_clear_diagnostic(self) -> None:
        transport = V3MailboxTransport()
        transport.on(
            "envelope search",
            lambda command: json.dumps({"error": {"type": "not_supported", "message": "search unsupported"}}),
        )
        with patched_himalaya(transport):
            with self.assertRaises(himalaya.HimalayaInvocationError) as raised:
                himalaya.find_envelopes_by_message_id(
                    "Drafts", SOURCE_MID, subject="Angebot", account="demo"
                )
        self.assertIn(
            raised.exception.reason_code,
            {
                "himalaya_json_incompatible",
                "himalaya_command_unsupported",
                "himalaya_search_unsupported",
                "himalaya_command_failed",
            },
            str(raised.exception),
        )
        names = [parse_command(argv).name for argv in transport.mailbox_calls]
        self.assertNotIn("message read", names)
        self.assertEqual(["envelope search"], names, "must not fall back to an unbounded listing")

    def test_v3_verify_in_target_folder_uses_structured_search_path(self) -> None:
        transport = V3MailboxTransport(folders=("INBOX", "Drafts"))
        transport.add_envelope("Drafts", v3_envelope("43", message_id="other@example.org", subject="Andere"))
        transport.add_envelope("Drafts", v3_envelope("41", message_id="CAKg+AbC@Mail.GMail.COM", subject="Angebot"))
        diagnostics: dict = {}
        with patched_himalaya(transport):
            result = himalaya.verify_in_target_folder(
                "Drafts", SOURCE_MID, subject="Angebot", account="demo", diagnostics=diagnostics
            )
        self.assertEqual("41", result)
        commands = [parse_command(argv) for argv in transport.mailbox_calls]
        names = [command.name for command in commands]
        self.assertIn("envelope search", names)
        self.assertNotIn("message read", names)
        search = next(command for command in commands if command.name == "envelope search")
        self.assertIn(f"mid:{SOURCE_NORM}", search.positionals)
        self.assertEqual("Drafts", search.option("-m", "--mailbox"))


class ManifestWiringTests(DraftPathHarness):
    def run_manifest(self, operations: list[dict]) -> dict:
        manifest = self.root / "data" / "mail-desk" / "manifest.json"
        manifest.write_text(
            json.dumps({"account": "demo", "delete_input_on_success": False, "operations": operations}),
            encoding="utf-8",
        )
        return client.execute_manifest(manifest)

    def test_manifest_executes_save_reply_and_forward_actions_with_new_keys(self) -> None:
        result = self.run_manifest(
            [
                {
                    "action": "save_draft",
                    "to": "a@example.org",
                    "subject": "Betreff",
                    "body": "Text",
                    "cc": "cc@example.org",
                    "bcc": "bcc@example.org",
                    "in_reply_to": "<Parent@Example.COM>",
                    "references": "<Root@Example.COM> <Parent@Example.COM>",
                },
                {"action": "save_reply_draft", "source": f"{SOURCE_FOLDER}/{SOURCE_ID}", "body": "Antwort"},
                {
                    "action": "save_forward_draft",
                    "source": f"{SOURCE_FOLDER}/{SOURCE_ID}",
                    "to": "weiter@example.org",
                    "body": "FYI",
                },
            ]
        )
        self.assertTrue(result["all_succeeded"], result)
        self.assertEqual(
            ["save_draft", "save_reply_draft", "save_forward_draft"],
            [item["action"] for item in result["results"]],
        )
        self.assertEqual(3, len(self.box.save_calls))
        saved = [parse_raw(raw) for raw in self.box.stored("Drafts")]
        first, second, third = saved
        self.assertIn("cc@example.org", str(first["Cc"]))
        self.assertIn("bcc@example.org", str(first["Bcc"]))
        self.assertEqual("<Parent@Example.COM>", str(first["In-Reply-To"]))
        self.assertEqual("<Root@Example.COM> <Parent@Example.COM>", str(first["References"]))
        self.assertEqual("Re: Angebot Q4", str(second["Subject"]))
        self.assertEqual(SOURCE_MID, str(second["In-Reply-To"]))
        self.assertIn("<CAKg+AbC@Mail.GMail.COM>", str(second["References"]))
        self.assertEqual("Fwd: Angebot Q4", str(third["Subject"]))
        self.assertIsNone(third.get("In-Reply-To"))

    def test_manifest_reply_and_forward_pass_cc_bcc_and_idempotency_key(self) -> None:
        reply_op = {
            "action": "save_reply_draft",
            "source": f"{SOURCE_FOLDER}/{SOURCE_ID}",
            "body": "Antwort",
            "cc": "replycc@example.org",
            "bcc": "replybcc@example.org",
            "idempotency_key": "manifest-reply-key",
        }
        forward_op = {
            "action": "save_forward_draft",
            "source": f"{SOURCE_FOLDER}/{SOURCE_ID}",
            "to": "weiter@example.org",
            "body": "FYI",
            "cc": "fwdcc@example.org",
            "bcc": "fwdbcc@example.org",
            "idempotency_key": "manifest-forward-key",
        }
        result = self.run_manifest([reply_op, forward_op])
        self.assertTrue(result["all_succeeded"], result)
        self.assertEqual(2, len(self.box.save_calls))
        reply_message, forward_message = [parse_raw(raw) for raw in self.box.stored("Drafts")]
        self.assertEqual(["replycc@example.org"], addresses(reply_message["Cc"]))
        self.assertEqual(["replybcc@example.org"], addresses(reply_message["Bcc"]))
        self.assertEqual(["fwdcc@example.org"], addresses(forward_message["Cc"]))
        self.assertEqual(["fwdbcc@example.org"], addresses(forward_message["Bcc"]))
        retry = self.run_manifest([reply_op, forward_op])
        self.assertTrue(retry["all_succeeded"], retry)
        self.assertEqual(2, len(self.box.save_calls), "idempotent manifest retry must not append again")
        for entry in retry["results"]:
            self.assertTrue(entry["result"].get("idempotency_reused"))
        conflict = self.run_manifest([dict(reply_op, body="Anderer Text")])
        self.assertFalse(conflict["all_succeeded"])
        self.assertIn(IDEMPOTENCY_CONFLICT_REASON, conflict["results"][0]["error"])
        self.assertEqual(2, len(self.box.save_calls))
        unknown = self.run_manifest(
            [{"action": "save_reply_draft", "source": f"{SOURCE_FOLDER}/{SOURCE_ID}", "unknown_key": "x"}]
        )
        self.assertFalse(unknown["all_succeeded"])
        self.assertEqual(2, len(self.box.save_calls))
        unknown_forward = self.run_manifest(
            [
                {
                    "action": "save_forward_draft",
                    "source": f"{SOURCE_FOLDER}/{SOURCE_ID}",
                    "to": "weiter@example.org",
                    "unknown_key": "x",
                }
            ]
        )
        self.assertFalse(unknown_forward["all_succeeded"])
        self.assertEqual(2, len(self.box.save_calls))

    def test_manifest_save_draft_enforces_reply_guard_and_exposes_explicit_override(self) -> None:
        refused = self.run_manifest(
            [{"action": "save_draft", "to": "a@example.org", "subject": "Re: Betreff", "body": "Text"}]
        )
        self.assertFalse(refused["all_succeeded"])
        self.assertIn(UNTHREADED_REASON, refused["results"][0]["error"])
        self.assertEqual([], self.box.save_calls)
        allowed = self.run_manifest(
            [
                {
                    "action": "save_draft",
                    "to": "a@example.org",
                    "subject": "AW: Betreff",
                    "body": "Text",
                    "allow_unthreaded": True,
                }
            ]
        )
        self.assertTrue(allowed["all_succeeded"], allowed)
        self.assertTrue(allowed["results"][0]["result"].get("unthreaded_override"))
        self.assertEqual(1, len(self.box.save_calls))
        raw = self.box.stored("Drafts")[-1]
        self.assertFalse(any(line.startswith("In-Reply-To:") for line in header_lines(raw)))

    def test_manifest_validate_raw_draft_and_list_drafts_are_read_only(self) -> None:
        valid_eml = make_eml(
            subject="Angebot – Prüfung",
            to="kunde@example.org",
            body="Anbei.\n",
            message_id="<raw-manifest@example.org>",
            date=DEFAULT_DATE,
            from_addr=ACCOUNT_EMAIL,
            attachments=[("report.pdf", "application/pdf", BINARY)],
        )
        target = self.root / "data" / "inbound" / "check.eml"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(valid_eml)
        draft_raw = make_eml(
            subject="Liste",
            to="kunde@example.org",
            body="Anbei.\n",
            message_id="<list-manifest@example.org>",
            date=DEFAULT_DATE,
            from_addr=ACCOUNT_EMAIL,
            attachments=[("report.pdf", "application/pdf", BINARY)],
        ).decode("utf-8")
        self.box.seed("Drafts", draft_raw, envelope_id="52")
        result = self.run_manifest(
            [
                {"action": "validate_raw_draft", "eml": "data/inbound/check.eml"},
                {"action": "list_drafts", "folder": "Drafts"},
            ]
        )
        self.assertTrue(result["all_succeeded"], result)
        validate_result = result["results"][0]["result"]
        self.assertTrue(validate_result["valid"])
        self.assertEqual("raw-manifest@example.org", validate_result["message_id"])
        self.assertEqual(1, validate_result["attachment_count"])
        self.assertEqual(hashlib.sha256(BINARY).hexdigest(), validate_result["attachments"][0]["sha256"])
        listed = result["results"][1]["result"]
        self.assertIsInstance(listed, list)
        entry = next(item for item in listed if str(item.get("envelope_id")) == "52")
        self.assertEqual("Liste", entry["subject"])
        self.assertEqual(hashlib.sha256(BINARY).hexdigest(), entry["attachments"][0]["sha256"])
        self.assertEqual([], self.box.save_calls)
        self.assertFalse((self.root / "data" / "mail-desk" / drafts.DRAFT_JOURNAL_FILENAME).exists())
        for command in self.box.commands():
            self.assertNotIn("save", command)
            self.assertNotIn("delete", command)
            self.assertNotIn("expunge", command)


class DraftPathDocsContractTests(unittest.TestCase):
    def _read(self, relative: str) -> str:
        path = MAIL_DESK_ROOT / relative
        self.assertTrue(path.is_file(), f"documentation file is missing: {path}")
        return path.read_text(encoding="utf-8")

    def test_skill_quick_start_documents_reply_threading_and_new_commands(self) -> None:
        text = self._read("SKILL.md")
        quick_start = text.split("## Zweck", 1)[0]
        for token in (
            "save-reply-draft",
            "save-forward-draft",
            "validate-raw-draft",
            "list-drafts",
            "In-Reply-To",
            "References",
        ):
            with self.subTest(token=token):
                self.assertIn(token, quick_start)

    def test_drafts_and_attachments_documents_guard_rules_and_new_apis(self) -> None:
        text = self._read("references/drafts-and-attachments.md")
        for token in (
            "save-reply-draft",
            "save-forward-draft",
            "Weitergeleitete Nachricht",
            "In-Reply-To",
            "References",
            "Re:",
            "AW:",
            "--allow-unthreaded",
            UNTHREADED_REASON,
            "--idempotency-key",
            "idempotency",
            "validate-raw-draft",
            "list-drafts",
            "--in-reply-to",
            "--references",
            "--bcc",
        ):
            with self.subTest(token=token):
                self.assertIn(token, text)

    def test_cli_operations_documents_new_commands_and_guard_flag(self) -> None:
        text = self._read("references/cli-operations.md")
        for token in (
            "save-reply-draft",
            "save-forward-draft",
            "validate-raw-draft",
            "list-drafts",
            "--allow-unthreaded",
            "--idempotency-key",
            "allow_unthreaded",
        ):
            with self.subTest(token=token):
                self.assertIn(token, text)


if __name__ == "__main__":
    unittest.main()

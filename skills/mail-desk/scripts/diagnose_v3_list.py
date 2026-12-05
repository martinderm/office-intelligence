#!/usr/bin/env python3
"""One explicitly enabled, read-only Himalaya envelope-list diagnostic."""

from __future__ import annotations

import argparse
import json
import sys
import time

from core.himalaya import HimalayaInvocationError, decode_v3_envelope_output, run_himalaya


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "One INBOX envelope-list attempt for BOKU-MARTIN, at most five envelopes. "
            "Only --live starts a mailbox process; no retry, fallback or second mailbox "
            "process. Output contains only success, duration, count and on failure "
            "error type, message length and available stdout/stderr lengths. Free-form "
            "error text is entirely redacted because usernames and server names cannot "
            "be reliably distinguished from ordinary words. No mail content, paths or "
            "raw output is printed. The client may separately probe the CLI version."
        ),
        allow_abbrev=False,
    )
    parser.add_argument("--live", action="store_true", help="Run the single live attempt.")
    args = parser.parse_args(argv)
    if not args.live:
        parser.print_usage(sys.stderr)
        print("Explicit --live is required; no mailbox process was started.", file=sys.stderr)
        return 2

    start = time.monotonic()
    try:
        output = run_himalaya(
            ["-o", "json", "envelope", "list", "-f", "INBOX", "-s", "5"],
            account="BOKU-MARTIN",
            max_retries=1,
            purpose="list",
        )
        entries, _ = decode_v3_envelope_output(output)
        result = {"success": True, "duration_ms": int((time.monotonic() - start) * 1000),
                  "envelope_count": len(entries)}
        code = 0
    except Exception as exc:
        details = exc.details if isinstance(exc, HimalayaInvocationError) else {}
        result = {
            "success": False,
            "duration_ms": int((time.monotonic() - start) * 1000),
            "envelope_count": None,
            "error_type": type(exc).__name__,
            "error_message_length": len(str(exc)),
            "stdout_length": details.get("stdout_chars"),
            "stderr_length": details.get("stderr_chars"),
        }
        code = 1
    print(json.dumps(result, ensure_ascii=True))
    return code


if __name__ == "__main__":
    raise SystemExit(main())

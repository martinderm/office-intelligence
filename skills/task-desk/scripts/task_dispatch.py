"""Lock-guarded task-desk dispatch CLI (canonical JSON envelope)."""
from __future__ import annotations

import argparse
import os
from pathlib import Path

import task_desk_core as core


def build_parser() -> core.ArgumentParser:
    parser = core.ArgumentParser(
        prog="task_dispatch.py",
        description="Validate a task decision, persist registers and dispatch to Todoist.",
    )
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--record-file", required=True)
    parser.add_argument("--todoist-scripts-dir")
    parser.add_argument("--timeout-seconds", type=int, default=60)
    parser.add_argument("--workspace-lock-root")
    parser.add_argument("--lease-id")
    parser.add_argument("--conversation-id")
    parser.add_argument("--resolve", action="store_true")
    parser.add_argument("--bootstrap-empty-registers", action="store_true")
    parser.add_argument("--json", action="store_true")
    return parser


def _run(args: argparse.Namespace) -> dict:
    if args.timeout_seconds <= 0:
        raise core.TaskDeskError(
            "--timeout-seconds must be positive", error_type="ArgumentError", state="argument_error"
        )
    lease_id = args.lease_id or os.environ.get("WORKSPACE_LOCK_LEASE_ID") or None
    conversation_id = (
        args.conversation_id or os.environ.get("WORKSPACE_LOCK_CONVERSATION_ID") or None
    )
    return core.dispatch_record(
        Path(args.workspace),
        args.record_file,
        todoist_scripts_dir=args.todoist_scripts_dir,
        timeout_seconds=args.timeout_seconds,
        workspace_lock_root=args.workspace_lock_root,
        lease_id=lease_id,
        conversation_id=conversation_id,
        resolve=bool(args.resolve),
        bootstrap_empty_registers=bool(args.bootstrap_empty_registers),
    )


def main(argv: list[str] | None = None) -> int:
    return core.run_entrypoint("task_dispatch", build_parser(), _run, argv)


if __name__ == "__main__":
    raise SystemExit(main())

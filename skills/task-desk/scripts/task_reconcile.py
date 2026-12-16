"""Lock-guarded task-desk reconcile CLI (canonical JSON envelope)."""
from __future__ import annotations

import argparse
import os
from pathlib import Path

import task_desk_core as core


def build_parser() -> core.ArgumentParser:
    parser = core.ArgumentParser(
        prog="task_reconcile.py",
        description="Reconcile task-desk registers against Todoist and report drift.",
    )
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--todoist-cache")
    parser.add_argument("--todoist-scripts-dir")
    parser.add_argument("--timeout-seconds", type=int, default=60)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--workspace-lock-root")
    parser.add_argument("--lease-id")
    parser.add_argument("--conversation-id")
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
    return core.reconcile_registers(
        Path(args.workspace),
        todoist_cache=args.todoist_cache,
        todoist_scripts_dir=args.todoist_scripts_dir,
        timeout_seconds=args.timeout_seconds,
        dry_run=bool(args.dry_run),
        workspace_lock_root=args.workspace_lock_root,
        lease_id=lease_id,
        conversation_id=conversation_id,
    )


def main(argv: list[str] | None = None) -> int:
    return core.run_entrypoint("task_reconcile", build_parser(), _run, argv)


if __name__ == "__main__":
    raise SystemExit(main())

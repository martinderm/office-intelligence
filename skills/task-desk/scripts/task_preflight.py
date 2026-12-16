"""Read-only task-desk preflight CLI (canonical JSON envelope)."""
from __future__ import annotations

import argparse
from pathlib import Path

import task_desk_core as core


def build_parser() -> core.ArgumentParser:
    parser = core.ArgumentParser(
        prog="task_preflight.py",
        description="Collect read-only task-desk preflight context.",
    )
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--todoist-cache")
    parser.add_argument("--todoist-scripts-dir")
    parser.add_argument("--timeout-seconds", type=int, default=60)
    parser.add_argument("--dossier-handoff")
    parser.add_argument("--mail-envelope", action="append", default=[])
    parser.add_argument("--meeting-summary", action="append", default=[])
    parser.add_argument("--meeting-register", action="append", default=[])
    parser.add_argument("--json", action="store_true")
    return parser


def _run(args: argparse.Namespace) -> dict:
    if args.timeout_seconds <= 0:
        raise core.TaskDeskError(
            "--timeout-seconds must be positive", error_type="ArgumentError", state="argument_error"
        )
    dossier_handoffs: list[str] = []
    if args.dossier_handoff:
        dossier_handoffs.append(args.dossier_handoff)
    return core.preflight_collect(
        Path(args.workspace),
        todoist_cache=args.todoist_cache,
        todoist_scripts_dir=args.todoist_scripts_dir,
        timeout_seconds=args.timeout_seconds,
        dossier_handoffs=dossier_handoffs,
        mail_envelopes=list(args.mail_envelope or []),
        meeting_summaries=list(args.meeting_summary or []),
        meeting_registers=list(args.meeting_register or []),
    )


def main(argv: list[str] | None = None) -> int:
    return core.run_entrypoint("task_preflight", build_parser(), _run, argv)


if __name__ == "__main__":
    raise SystemExit(main())

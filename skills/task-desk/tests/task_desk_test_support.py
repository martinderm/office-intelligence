"""Shared hermetic support for task-desk CLI tests (synthetic workspaces only).

The tests drive the three public CLI entrypoints black-box through
``sys.executable -B <script> ... --json`` inside temporary consumer workspaces.
No live Todoist, mail, or secret access is performed and no real task or mail
content is used.
"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest


BUNDLE = Path(__file__).resolve().parents[3]
TASK_DESK = BUNDLE / "skills" / "task-desk"
SCRIPTS = TASK_DESK / "scripts"
PREFLIGHT = SCRIPTS / "task_preflight.py"
DISPATCH = SCRIPTS / "task_dispatch.py"
RECONCILE = SCRIPTS / "task_reconcile.py"

ENVELOPE_KEYS = {"action", "success", "state", "message", "data", "error"}
RFC3339_Z = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z$")
UUID4_LOWER = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
)

ACTION_A = "0f5a2c1e-7b3d-4a9c-8e21-3b6f0d4c9a12"
ACTION_B = "5c9e7d21-0a4b-4f6e-9d33-77b1e2c8a004"
ACTION_C = "c4d8a1f0-3b6e-4c2a-8f17-2e9d5b0a71f3"
SOURCE_EMAIL = {"type": "email", "id": "a1b2c3d4e5@example.org"}
EVIDENCE_REL = "memory/evidence/mail/2026-10-18-thread.md"
EVIDENCE_REF = {
    "file": EVIDENCE_REL,
    "anchor": "mail_message_id:a1b2c3d4e5@example.org",
}
TITLE = "Antwortentwurf für Projekt-Alpha erstellen"
NOW_DEFAULT = "2026-10-18T15:20:00Z"


# ---------------------------------------------------------------------------
# Real shared workspace-lock integration (guard is used in place, never copied)
# ---------------------------------------------------------------------------


def find_lock_root() -> Path:
    """Locate the trusted shared workspace-lock installation (no copy)."""
    candidates: list[Path] = []
    for name in ("OI_TEST_WORKSPACE_LOCK_ROOT", "WORKSPACE_LOCK_ROOT"):
        value = os.environ.get(name, "").strip()
        if value:
            candidates.append(Path(value))
    candidates.append(BUNDLE / ".agents" / "skills" / "workspace-lock")
    for parent in (BUNDLE, *BUNDLE.parents):
        candidates.append(parent / "workspace-lock")
        candidates.append(parent / "skills" / "workspace-lock")
    seen: set[str] = set()
    for candidate in candidates:
        key = os.path.abspath(candidate)
        if key in seen:
            continue
        seen.add(key)
        guard = candidate / "scripts" / "workspace_lock_guard.py"
        cli = candidate / "scripts" / "invoke_workspace_lock.py"
        if guard.is_file() and cli.is_file():
            return candidate.resolve()
    raise AssertionError(
        "Real shared workspace-lock installation not found; set "
        "OI_TEST_WORKSPACE_LOCK_ROOT to the trusted installation (tests never skip)"
    )


def lock_cli(lock_root: Path, action: str, workspace: Path, *options: str) -> dict:
    command = [
        sys.executable,
        "-B",
        str(lock_root / "scripts" / "invoke_workspace_lock.py"),
        action,
        str(workspace),
        *options,
        "--json",
    ]
    completed = subprocess.run(
        command,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    try:
        result = json.loads(completed.stdout)
    except json.JSONDecodeError as exc:  # pragma: no cover - diagnostic
        raise AssertionError(
            f"workspace-lock returned malformed JSON: {completed.stderr}"
        ) from exc
    if completed.returncode != 0 or not result.get("success"):
        raise AssertionError(f"workspace-lock {action} failed: {result}")
    return result


def acquire_lock(
    lock_root: Path,
    workspace: Path,
    lease_id: str,
    harness: str = "unittest",
    conversation_id: str | None = None,
) -> None:
    options = [
        "--harness",
        harness,
        "--lease-id",
        lease_id,
        "--duration-minutes",
        "10",
    ]
    if conversation_id is not None:
        options.extend(["--conversation-id", conversation_id])
    lock_cli(lock_root, "acquire", workspace, *options)


def release_lock(lock_root: Path, workspace: Path, lease_id: str) -> None:
    lock_cli(lock_root, "release", workspace, "--lease-id", lease_id)


def link_directory(link: Path, target: Path) -> None:
    """Create a directory link/junction for workspace-local guard resolution tests."""
    link.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        completed = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(target)],
            capture_output=True,
            text=False,
        )
        if completed.returncode != 0:
            stderr = completed.stderr.decode("utf-8", errors="replace")
            raise AssertionError(f"mklink /J failed: {stderr}")
    else:
        link.symlink_to(target, target_is_directory=True)


def remove_link(link: Path) -> None:
    if not link.exists() and not link.is_symlink():
        return
    if os.name == "nt":
        os.rmdir(link)
    else:
        link.unlink()


# ---------------------------------------------------------------------------
# CLI execution and canonical envelope assertions
# ---------------------------------------------------------------------------


def base_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    environment = {
        key: value
        for key, value in os.environ.items()
        if not key.endswith("WORKSPACE_LOCK_ROOT")
        and key not in ("WORKSPACE_LOCK_LEASE_ID", "WORKSPACE_LOCK_CONVERSATION_ID")
    }
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    if extra:
        environment.update(extra)
    return environment


def assert_canonical_envelope(testcase: unittest.TestCase, envelope: object) -> dict:
    testcase.assertIsInstance(envelope, dict)
    testcase.assertEqual(ENVELOPE_KEYS, set(envelope.keys()))
    testcase.assertIsInstance(envelope["action"], str)
    testcase.assertTrue(envelope["action"].strip(), "action must be non-empty")
    testcase.assertIsInstance(envelope["success"], bool)
    testcase.assertIsInstance(envelope["state"], str)
    testcase.assertTrue(envelope["state"].strip(), "state must be non-empty")
    testcase.assertIsInstance(envelope["message"], str)
    testcase.assertIsInstance(envelope["data"], dict)
    if envelope["success"]:
        testcase.assertIsNone(envelope["error"])
    else:
        error = envelope["error"]
        testcase.assertIsInstance(error, dict)
        testcase.assertIsInstance(error.get("type"), str)
        testcase.assertTrue(error["type"].strip(), "error.type must be non-empty")
        testcase.assertIsInstance(error.get("message"), str)
    return envelope


def run_task_desk(
    script: Path,
    args: list[str],
    *,
    env: dict[str, str] | None = None,
    timeout: float = 60,
) -> tuple[int, dict, subprocess.CompletedProcess]:
    if not script.is_file():
        raise AssertionError(
            "missing production entrypoint: "
            f"{script.relative_to(BUNDLE).as_posix()}"
        )
    command = [sys.executable, "-B", str(script), *args, "--json"]
    completed = subprocess.run(
        command,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=base_env(env),
        timeout=timeout,
        check=False,
    )
    lines = [line for line in completed.stdout.splitlines() if line.strip()]
    if len(lines) != 1:
        raise AssertionError(
            f"{script.name} exited {completed.returncode} with {len(lines)} stdout "
            f"lines; stdout={completed.stdout!r} stderr={completed.stderr!r}"
        )
    try:
        envelope = json.loads(lines[0])
    except json.JSONDecodeError as exc:
        raise AssertionError(
            f"{script.name} emitted non-JSON stdout: {completed.stdout!r}"
        ) from exc
    return completed.returncode, envelope, completed


def option_value(argv: list[str], option: str) -> str | None:
    for index, token in enumerate(argv):
        if token == option:
            return argv[index + 1] if index + 1 < len(argv) else None
        if token.startswith(option + "="):
            return token.split("=", 1)[1]
    return None


def has_option(argv: list[str], option: str) -> bool:
    return any(token == option or token.startswith(option + "=") for token in argv)


def assert_rejected(testcase: unittest.TestCase, rc: int, envelope: dict) -> None:
    testcase.assertEqual(1, rc, envelope)
    testcase.assertFalse(envelope["success"], envelope)
    testcase.assertIsInstance(envelope["error"], dict)


# ---------------------------------------------------------------------------
# Fake Todoist adapter (hermetic scripts in a temp directory)
# ---------------------------------------------------------------------------

_FAKE_SCRIPT = r'''import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
behavior_path = ROOT / "behavior.json"
behavior = json.loads(behavior_path.read_text(encoding="utf-8"))
calls = ROOT / "calls"
calls.mkdir(exist_ok=True)
name = Path(__file__).stem
existing = sorted(calls.glob(name + "-*.json"))
index = len(existing) + 1
observed = {}
for observed_path in behavior.get("observe", []):
    target = Path(observed_path)
    observed[observed_path] = (
        target.read_text(encoding="utf-8") if target.is_file() else None
    )
record = {"argv": sys.argv[1:], "observed": observed}
(calls / f"{name}-{index}.json").write_text(
    json.dumps(record), encoding="utf-8"
)
config = behavior.get(name, {})
if config.get("sleep"):
    time.sleep(float(config["sleep"]))
for directory_path in config.get("replace_with_dir", []):
    target = Path(directory_path)
    if target.is_file():
        target.unlink()
    target.mkdir(parents=True, exist_ok=True)
    (target / "blocker.txt").write_text("synthetic-blocker", encoding="utf-8")

def _emit(payload):
    if isinstance(payload, str):
        sys.stdout.write(payload)
    else:
        sys.stdout.write(json.dumps(payload))

if config.get("exit_code", 0):
    payload = config.get(
        "stdout",
        {
            "action": name,
            "success": False,
            "state": "Failed",
            "message": "synthetic failure",
            "data": {},
            "error": {
                "type": "AdapterError",
                "code": "synthetic_error",
                "message": "synthetic failure",
            },
        },
    )
    _emit(payload)
    sys.exit(int(config["exit_code"]))

if "stdout" in config:
    _emit(config["stdout"])
    sys.exit(0)

if "response" in config:
    _emit(config["response"])
    sys.exit(0)

if name == "list_tasks":
    _emit(
        {
            "action": "list_tasks",
            "success": True,
            "state": "Completed",
            "message": "synthetic list",
            "data": {"tasks": config.get("tasks", [])},
            "error": None,
        }
    )
elif name == "list_projects":
    _emit(
        {
            "action": "list_projects",
            "success": True,
            "state": "Completed",
            "message": "synthetic list",
            "data": {"projects": config.get("projects", [])},
            "error": None,
        }
    )
elif name == "create_task":
    _emit(
        {
            "action": "create_task",
            "success": True,
            "state": "created",
            "message": "synthetic created",
            "data": {"task": {"id": config.get("task_id", "task-fake-001")}},
            "error": None,
        }
    )
else:
    sys.exit(2)
'''

_FAKE_SCRIPTS = {
    "list_tasks": _FAKE_SCRIPT,
    "create_task": _FAKE_SCRIPT,
    "list_projects": _FAKE_SCRIPT,
}


class FakeTodoist:
    def __init__(self, base: Path, behavior: dict | None = None):
        self.root = Path(base) / "todoist-api"
        self.scripts_dir = self.root / "scripts"
        self.calls_dir = self.root / "calls"
        self.scripts_dir.mkdir(parents=True, exist_ok=True)
        self.calls_dir.mkdir(parents=True, exist_ok=True)
        self.behavior_path = self.root / "behavior.json"
        for name, source in _FAKE_SCRIPTS.items():
            target = self.scripts_dir / f"{name}.py"
            with target.open("w", encoding="utf-8", newline="\n") as handle:
                handle.write(source)
        self.set_behavior(behavior or {})

    def set_behavior(self, behavior: dict) -> None:
        self.behavior_path.write_text(
            json.dumps(behavior, indent=2), encoding="utf-8"
        )

    def calls(self, name: str) -> list[dict]:
        records: list[dict] = []
        paths = list(self.calls_dir.glob(f"{name}-*.json"))

        def sort_key(path: Path) -> int:
            return int(path.stem.rsplit("-", 1)[1])

        for path in sorted(paths, key=sort_key):
            records.append(json.loads(path.read_text(encoding="utf-8")))
        return records

    def call_count(self, name: str) -> int:
        return len(self.calls(name))


# ---------------------------------------------------------------------------
# Temporary consumer workspace
# ---------------------------------------------------------------------------


class Workspace:
    def __init__(self, base: Path):
        self.base = Path(base)
        self.root = self.base / "consumer"
        self.fixtures = self.base / "fixtures"
        self.root.mkdir(parents=True, exist_ok=True)
        self.fixtures.mkdir(parents=True, exist_ok=True)
        self._lock_root: Path | None = None

    def lock_root(self) -> Path:
        if self._lock_root is None:
            self._lock_root = find_lock_root()
        return self._lock_root

    def path(self, rel: str) -> Path:
        return self.root / rel

    def write_text(self, rel: str, text: str) -> Path:
        target = self.root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        return target

    def write_bytes(self, rel: str, data: bytes) -> Path:
        target = self.root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return target

    def write_json(self, rel: str, document: object) -> Path:
        return self.write_text(rel, json.dumps(document, ensure_ascii=False, indent=2) + "\n")

    def write_fixture_json(self, name: str, document: object) -> Path:
        target = self.fixtures / name
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("w", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(document, ensure_ascii=False, indent=2) + "\n")
        return target

    def write_fixture_text(self, name: str, text: str) -> Path:
        target = self.fixtures / name
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        return target

    def read_text(self, rel: str) -> str:
        return (self.root / rel).read_text(encoding="utf-8")

    def read_bytes(self, rel: str) -> bytes:
        return (self.root / rel).read_bytes()

    def read_json(self, rel: str) -> dict:
        return json.loads(self.read_text(rel))

    def exists(self, rel: str) -> bool:
        return (self.root / rel).exists()

    def snapshot(self) -> dict[str, bytes]:
        files: dict[str, bytes] = {}
        for path in sorted(self.root.rglob("*")):
            if path.is_file():
                files[path.relative_to(self.root).as_posix()] = path.read_bytes()
        return files

    def seed_routing(self) -> None:
        self.write_text("memory/references/todos/routing-rules.md", "# Routing\n\nSynthetic rules.\n")
        self.write_json("memory/references/todos/projects.json", {"projects": []})

    def seed_reconcile_routing(self, projects: dict | None = None) -> None:
        self.write_text("memory/references/todos/routing-rules.md", "# Routing\n\nSynthetic rules.\n")
        self.write_json(
            "memory/references/todos/projects.json",
            projects if projects is not None else {"projects": []},
        )

    def seed_evidence(self, rel: str = EVIDENCE_REL, text: str | None = None) -> Path:
        return self.write_text(
            rel, text if text is not None else "# Synthetic evidence\n\nPlaceholder.\n"
        )

    def acquire_lock(self, lease_id: str = "lease-1", conversation_id: str | None = None) -> None:
        acquire_lock(self.lock_root(), self.root, lease_id, conversation_id=conversation_id)

    def release_lock(self, lease_id: str) -> None:
        release_lock(self.lock_root(), self.root, lease_id)

    def make_todoist(self, behavior: dict | None = None) -> FakeTodoist:
        return FakeTodoist(self.base, behavior)


# ---------------------------------------------------------------------------
# Register, decision, handoff and cache fixture builders
# ---------------------------------------------------------------------------


def action_ref(action_id: str, source: dict) -> dict:
    return {"action_id": action_id, "source": copy.deepcopy(source)}


def v2_queue(entries: list[dict] | None = None, updated_at: str = NOW_DEFAULT) -> dict:
    return {"version": 2, "updated_at": updated_at, "entries": list(entries or [])}


def v2_created(entries: list[dict] | None = None, updated_at: str = NOW_DEFAULT) -> dict:
    return {"version": 2, "updated_at": updated_at, "entries": list(entries or [])}


def queue_entry(
    *,
    action_id: str = ACTION_A,
    source: dict | None = None,
    status: str = "pending_triage",
    title: str = TITLE,
    evidence_ref: dict | None = None,
    admitted_at: str = "2026-10-18T15:09:31Z",
    **extra: object,
) -> dict:
    src = copy.deepcopy(source or SOURCE_EMAIL)
    entry = {
        "action_id": action_id,
        "source": src,
        "action_ref": action_ref(action_id, src),
        "admitted_at": admitted_at,
        "status": status,
        "title": title,
        "evidence_ref": copy.deepcopy(evidence_ref or EVIDENCE_REF),
    }
    entry.update(extra)
    return entry


def created_entry(
    *,
    action_id: str = ACTION_A,
    source: dict | None = None,
    title: str = TITLE,
    evidence_ref: dict | None = None,
    created_at: str = "2026-10-18T15:20:00Z",
    external_ref: dict | None = None,
    **extra: object,
) -> dict:
    src = copy.deepcopy(source or SOURCE_EMAIL)
    entry = {
        "action_id": action_id,
        "source": src,
        "action_ref": action_ref(action_id, src),
        "created_at": created_at,
        "title": title,
        "evidence_ref": copy.deepcopy(evidence_ref or EVIDENCE_REF),
        "external_ref": (
            copy.deepcopy(external_ref)
            if external_ref is not None
            else {"adapter": "todoist", "task_id": "task-fake-001"}
        ),
    }
    entry.update(extra)
    return entry


def legacy_created_register(entries: list[dict] | None = None) -> dict:
    default = [
        {
            "created_at": "2026-10-01T08:00:00Z",
            "source_type": "email",
            "message_id": "legacy@example.org",
            "subject": "Synthetic legacy mail",
            "project_slug": None,
            "topic_slug": "example-topic",
            "todoist_project_id": "legacy-project",
            "todoist_section_id": "legacy-section",
            "todoist_task_id": "legacy-task-1",
            "title": "Legacy task title",
            "fingerprint": "legacy-fp-1",
            "status": "open",
        }
    ]
    return {
        "version": 1,
        "updated_at": "2026-10-01T08:00:00Z",
        "entries": list(entries if entries is not None else default),
    }


def legacy_queue_register(entries: list[dict] | None = None) -> dict:
    return {
        "version": 1,
        "updated_at": "2026-10-01T08:00:00Z",
        "entries": list(entries or []),
    }


def decision(ws: Workspace | None = None, **overrides: object) -> dict:
    del ws
    record = {
        "title": TITLE,
        "source": copy.deepcopy(SOURCE_EMAIL),
        "evidence_ref": copy.deepcopy(EVIDENCE_REF),
    }
    record.update(overrides)
    return record


def without(mapping: dict, *keys: str) -> dict:
    result = copy.deepcopy(mapping)
    for key in keys:
        result.pop(key, None)
    return result


def dossier_handoff_document(
    *,
    message_id: str = "a1b2c3d4e5@example.org",
    candidate: str = "Antwortentwurf prüfen und freigeben",
) -> dict:
    return {
        "schema_version": 1,
        "mode": "dossier_handoff",
        "project": "project-alpha",
        "upstream": {
            "dossier_synthesis_work_order_sha256": "0" * 64,
            "source_snapshot_sha256": "1" * 64,
            "synthesis_review_sha256": "2" * 64,
        },
        "task_desk_handoff": {
            "schema_version": 1,
            "receiver": "task-desk",
            "operation": "review_and_dedupe",
            "project_id": "project-alpha",
            "source_snapshot_sha256": "1" * 64,
            "synthesis_review_sha256": "2" * 64,
            "state": "review_and_dedupe_required",
            "action_candidates": [
                {
                    "message_id": message_id,
                    "evidence_anchor": {
                        "kind": "mail_message_id",
                        "value": message_id,
                    },
                    "candidate": candidate,
                }
            ],
            "required_receiving_steps": ["review_action_candidates"],
            "prohibited_automatic_steps": ["task_create", "todoist_sync"],
        },
        "review": {
            "required": True,
            "state": "handoffs_prepared",
            "prohibited_automatic_steps": ["cloud_sync", "task_create"],
        },
    }


def synthesis_handoff_document(
    *,
    status: str = "pending",
    items: list[dict] | None = None,
) -> dict:
    if items is None:
        items = [
            {
                "message_id": "a1b2c3d4e5@example.org",
                "subject": "Synthetic mail subject",
                "kind": "project",
                "id": "project-alpha",
                "synthesis_targets": [],
                "target_selection_required": True,
            }
        ]
    if status == "not_required":
        items = []
    return {"schema_version": 1, "status": status, "items": items}


def completion_report_document(
    *,
    status: str = "completed",
    verified_message_ids: list[str] | None = None,
    handoff_released: bool = True,
) -> dict:
    if verified_message_ids is None:
        verified_message_ids = ["a1b2c3d4e5@example.org"]
    return {
        "schema_version": 1,
        "status": status,
        "source": "verify",
        "verified_message_ids": list(verified_message_ids),
        "handoff_released": handoff_released,
        "synthesis_required": status == "completed" and handoff_released,
        "message": "Synthetic completion report.",
    }


def mail_envelope_document(
    *,
    synthesis_handoff: dict | None = None,
    completion_report: dict | None = None,
) -> dict:
    data: dict[str, object] = {}
    if synthesis_handoff is not None:
        data["synthesis_handoff"] = synthesis_handoff
    if completion_report is not None:
        data["completion_report"] = completion_report
    return {
        "action": "verify",
        "success": True,
        "state": "Completed",
        "message": "Synthetic verify envelope.",
        "data": data,
        "error": None,
    }


def todoist_task(
    task_id: str,
    *,
    content: str = "Synthetic task",
    project_id: str | None = "project-alpha",
    section_id: str | None = "section-1",
    **extra: object,
) -> dict:
    task = {
        "id": task_id,
        "content": content,
        "project_id": project_id,
        "section_id": section_id,
        "parent_id": None,
        "due": None,
        "deadline": None,
        "priority": 1,
        "labels": [],
    }
    task.update(extra)
    return task


def cache_document(
    *,
    tasks: list[dict] | None = None,
    projects: list[dict] | None = None,
    sections: list[dict] | None = None,
) -> dict:
    document: dict[str, object] = {}
    if tasks is not None:
        document["tasks"] = list(tasks)
    if projects is not None:
        document["projects"] = list(projects)
    if sections is not None:
        document["sections"] = list(sections)
    return document


def meeting_registry(entries: list[dict] | None = None) -> dict:
    if entries is None:
        entries = [
            {
                "meeting_id": "meeting-synthetic-1",
                "title": "Synthetic meeting one",
                "meeting_date": "2026-10-21",
                "summary_path": "memory/evidence/meetings/summary-1.md",
                "topic_slug": "example-topic",
                "project_slug": None,
            }
        ]
    return {"schema": "legacy-root/1", "meetings": list(entries)}


# ---------------------------------------------------------------------------
# Flexible inspection helpers (avoid over-constraining implementation structure)
# ---------------------------------------------------------------------------


def register_state(data: dict, token: str) -> dict:
    registers = data.get("registers")
    if isinstance(registers, dict):
        for key, value in registers.items():
            if token in str(key).lower() and isinstance(value, dict):
                return value
    raise AssertionError(f"registers entry for {token!r} not found in {registers!r}")


def routing_presence(routing: object, token: str) -> bool:
    pattern = token.lower()

    def search(node: object) -> bool | None:
        if isinstance(node, dict):
            for key, value in node.items():
                if pattern in str(key).lower():
                    if isinstance(value, bool):
                        return value
                    if isinstance(value, dict):
                        for flag in ("present", "exists", "readable", "ok", "available"):
                            if isinstance(value.get(flag), bool):
                                return value[flag]
                        state = value.get("state")
                        if isinstance(state, str):
                            return state.lower() in ("present", "ok", "readable", "available")
                        return bool(value)
                    if value is None:
                        return False
                    return bool(value)
            for value in node.values():
                found = search(value)
                if found is not None:
                    return found
        elif isinstance(node, list):
            for item in node:
                if pattern in json.dumps(item).lower():
                    found = search(item)
                    if found is not None:
                        return found
                    return True
        return None

    result = search(routing)
    if result is None:
        raise AssertionError(f"routing presence for {token!r} not found in {routing!r}")
    return result


def task_group_nodes(node: object) -> list[dict]:
    found: list[dict] = []
    if isinstance(node, dict):
        if isinstance(node.get("tasks"), list):
            found.append(node)
        for value in node.values():
            found.extend(task_group_nodes(value))
    elif isinstance(node, list):
        for item in node:
            found.extend(task_group_nodes(item))
    return found


# ---------------------------------------------------------------------------
# Test base class
# ---------------------------------------------------------------------------


class TaskDeskTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="oi-task-desk-")
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)
        self.ws = Workspace(self.base / "main")

    def make_workspace(self, name: str) -> Workspace:
        return Workspace(self.base / name)

    def lock_root(self) -> Path:
        return find_lock_root()

    def run_cli(self, script: Path, *args: object, env: dict | None = None, timeout: float = 60):
        rc, envelope, completed = run_task_desk(
            script, [str(arg) for arg in args], env=env, timeout=timeout
        )
        assert_canonical_envelope(self, envelope)
        return rc, envelope

    # -- preflight ---------------------------------------------------------

    def prepare_preflight_workspace(
        self,
        ws: Workspace | None = None,
        *,
        registers: bool = True,
        routing: bool = True,
        cache: dict | None = None,
    ):
        ws = ws or self.ws
        if routing:
            ws.seed_routing()
        if registers:
            ws.write_json("memory/evidence/todos/review-queue.json", v2_queue())
            ws.write_json("memory/evidence/todos/created-tasks.json", v2_created())
        cache_path = ws.write_fixture_json(
            "todoist-cache.json", cache if cache is not None else cache_document(tasks=[])
        )
        return ws, cache_path

    def preflight_run(
        self,
        ws: Workspace,
        *,
        cache: Path | None = None,
        fake: FakeTodoist | None = None,
        extra_args: tuple = (),
        env: dict | None = None,
    ):
        args: list[object] = ["--workspace", ws.root]
        if cache is not None:
            args += ["--todoist-cache", cache]
        if fake is not None:
            args += ["--todoist-scripts-dir", fake.scripts_dir]
        args += list(extra_args)
        return self.run_cli(PREFLIGHT, *args, env=env)

    # -- dispatch ----------------------------------------------------------

    def prepare_dispatch_workspace(
        self,
        ws: Workspace | None = None,
        *,
        behavior: dict | None = None,
        registers: bool = True,
        lock: bool = True,
        lease: str = "lease-1",
    ) -> FakeTodoist:
        ws = ws or self.ws
        ws.seed_routing()
        ws.seed_evidence()
        if registers:
            ws.write_json("memory/evidence/todos/review-queue.json", v2_queue())
            ws.write_json("memory/evidence/todos/created-tasks.json", v2_created())
        fake = ws.make_todoist(behavior or {})
        if lock:
            ws.acquire_lock(lease)
        return fake

    def decision_file(self, ws: Workspace, record: dict, name: str = "decision.json") -> Path:
        return ws.write_fixture_json(name, record)

    def dispatch_run(
        self,
        ws: Workspace,
        record_file: Path,
        fake: FakeTodoist | None = None,
        *,
        extra_args: tuple = (),
        lease: str | None = "lease-1",
        lock_root: object = "__default__",
        env: dict | None = None,
        timeout: float = 60,
    ):
        args: list[object] = ["--workspace", ws.root, "--record-file", record_file]
        if fake is not None:
            args += ["--todoist-scripts-dir", fake.scripts_dir]
        if lock_root == "__default__":
            args += ["--workspace-lock-root", self.lock_root()]
        elif lock_root is not None:
            args += ["--workspace-lock-root", lock_root]
        if lease is not None:
            args += ["--lease-id", lease]
        args += list(extra_args)
        return self.run_cli(DISPATCH, *args, env=env, timeout=timeout)

    # -- reconcile ---------------------------------------------------------

    def prepare_reconcile_workspace(
        self,
        ws: Workspace | None = None,
        *,
        created_entries: list[dict] | None = None,
        queue_entries: list[dict] | None = None,
        lock: bool = True,
        lease: str = "lease-1",
        routing: bool = True,
        local_projects: dict | None = None,
        cache: dict | None = None,
        seed_created: bool = True,
        seed_queue: bool = True,
    ):
        ws = ws or self.ws
        ws.seed_evidence()
        if routing:
            ws.seed_reconcile_routing(local_projects)
        if seed_created:
            ws.write_json(
                "memory/evidence/todos/created-tasks.json",
                v2_created(created_entries or []),
            )
        if seed_queue:
            if queue_entries is None:
                derived_queue = [
                    queue_entry(
                        action_id=entry["action_id"],
                        source=copy.deepcopy(entry["source"]),
                        title=entry.get("title", TITLE),
                        evidence_ref=copy.deepcopy(entry.get("evidence_ref", EVIDENCE_REF)),
                        status="dispatched",
                        external_ref=copy.deepcopy(entry.get("external_ref")),
                    )
                    for entry in (created_entries or [])
                ]
            else:
                derived_queue = list(queue_entries)
            ws.write_json(
                "memory/evidence/todos/review-queue.json",
                v2_queue(derived_queue),
            )
        cache_path = ws.write_fixture_json(
            "todoist-cache.json", cache if cache is not None else cache_document(tasks=[])
        )
        if lock:
            ws.acquire_lock(lease)
        return ws, cache_path

    def reconcile_run(
        self,
        ws: Workspace,
        *,
        cache: Path | None = None,
        fake: FakeTodoist | None = None,
        dry_run: bool = False,
        extra_args: tuple = (),
        lease: str | None = "lease-1",
        lock_root: object = "__default__",
        env: dict | None = None,
    ):
        args: list[object] = ["--workspace", ws.root]
        if cache is not None:
            args += ["--todoist-cache", cache]
        if fake is not None:
            args += ["--todoist-scripts-dir", fake.scripts_dir]
        if lock_root == "__default__":
            args += ["--workspace-lock-root", self.lock_root()]
        elif lock_root is not None:
            args += ["--workspace-lock-root", lock_root]
        if lease is not None:
            args += ["--lease-id", lease]
        if dry_run:
            args.append("--dry-run")
        args += list(extra_args)
        return self.run_cli(RECONCILE, *args, env=env)

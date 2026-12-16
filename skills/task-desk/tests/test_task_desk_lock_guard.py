"""Real shared workspace-lock guard integration and guard-root resolution."""
from __future__ import annotations

import json
import unittest

from task_desk_test_support import (
    ACTION_A,
    TASK_DESK,
    TaskDeskTestCase,
    assert_rejected,
    created_entry,
    decision,
    link_directory,
    remove_link,
)


class LockGuardIntegrationTests(TaskDeskTestCase):
    def test_guard_is_never_copied_into_task_desk_bundle(self):
        copies = [
            path
            for pattern in ("workspace_lock_guard.py", "invoke_workspace_lock.py")
            for path in TASK_DESK.rglob(pattern)
        ]
        self.assertEqual([], copies, "shared guard must be used in place, never copied")
        self.assertTrue(
            (self.lock_root() / "scripts" / "workspace_lock_guard.py").is_file()
        )

    def test_explicit_lock_root_option_wins_and_invalid_explicit_fails_closed(self):
        ws = self.make_workspace("explicit-ok")
        fake = self.prepare_dispatch_workspace(ws)
        record = self.decision_file(ws, decision())
        env = {"WORKSPACE_LOCK_ROOT": str(self.base / "invalid-env-root")}
        rc, envelope = self.dispatch_run(
            ws,
            record,
            fake,
            lock_root=self.lock_root(),
            env=env,
        )
        self.assertEqual(0, rc, envelope)
        self.assertEqual(1, fake.call_count("create_task"))

        bad_ws = self.make_workspace("explicit-bad")
        bad_fake = self.prepare_dispatch_workspace(bad_ws)
        bad_record = self.decision_file(bad_ws, decision())
        bad_snapshot = bad_ws.snapshot()
        env_valid = {"WORKSPACE_LOCK_ROOT": str(self.lock_root())}
        rc, envelope = self.dispatch_run(
            bad_ws,
            bad_record,
            bad_fake,
            lock_root=self.base / "missing-explicit-root",
            env=env_valid,
        )
        assert_rejected(self, rc, envelope)
        self.assertEqual(0, bad_fake.call_count("create_task"))
        self.assertEqual(bad_snapshot, bad_ws.snapshot())
        self.assertIn("lock", json.dumps(envelope).lower())

    def test_workspace_lock_root_env_and_lease_conversation_env_resolution(self):
        ws = self.make_workspace("env-ok")
        fake = self.prepare_dispatch_workspace(ws)
        record = self.decision_file(ws, decision())
        rc, envelope = self.dispatch_run(
            ws,
            record,
            fake,
            lock_root=None,
            lease="lease-1",
            env={"WORKSPACE_LOCK_ROOT": str(self.lock_root())},
        )
        self.assertEqual(0, rc, envelope)
        self.assertEqual(1, fake.call_count("create_task"))

        bad_ws = self.make_workspace("env-bad")
        bad_fake = self.prepare_dispatch_workspace(bad_ws)
        bad_record = self.decision_file(bad_ws, decision())
        bad_snapshot = bad_ws.snapshot()
        rc, envelope = self.dispatch_run(
            bad_ws,
            bad_record,
            bad_fake,
            lock_root=None,
            lease="lease-1",
            env={"WORKSPACE_LOCK_ROOT": str(self.base / "missing-env-root")},
        )
        assert_rejected(self, rc, envelope)
        self.assertEqual(0, bad_fake.call_count("create_task"))
        self.assertEqual(bad_snapshot, bad_ws.snapshot())

        lease_ws = self.make_workspace("env-lease")
        lease_fake = self.prepare_dispatch_workspace(lease_ws, lease="lease-env")
        lease_record = self.decision_file(lease_ws, decision())
        rc, envelope = self.dispatch_run(
            lease_ws,
            lease_record,
            lease_fake,
            lease=None,
            env={"WORKSPACE_LOCK_LEASE_ID": "lease-env"},
        )
        self.assertEqual(0, rc, envelope)
        self.assertEqual(1, lease_fake.call_count("create_task"))

        conv_ws = self.make_workspace("env-conversation")
        conv_fake = self.prepare_dispatch_workspace(
            conv_ws, lease="lease-other", lock=False
        )
        conv_ws.acquire_lock("lease-other", conversation_id="conversation-1")
        conv_record = self.decision_file(conv_ws, decision())
        rc, envelope = self.dispatch_run(
            conv_ws,
            conv_record,
            conv_fake,
            lease=None,
            env={"WORKSPACE_LOCK_CONVERSATION_ID": "conversation-1"},
        )
        self.assertEqual(0, rc, envelope)
        self.assertEqual(1, conv_fake.call_count("create_task"))

    def test_workspace_local_dot_agents_installation_resolution(self):
        ws = self.make_workspace("local-install")
        fake = self.prepare_dispatch_workspace(ws)
        link = ws.root / ".agents" / "skills" / "workspace-lock"
        link.parent.mkdir(parents=True, exist_ok=True)
        link_directory(link, self.lock_root())
        self.addCleanup(remove_link, link)
        record = self.decision_file(ws, decision())
        rc, envelope = self.dispatch_run(
            ws, record, fake, lock_root=None, lease="lease-1"
        )
        self.assertEqual(0, rc, envelope)
        self.assertEqual(1, fake.call_count("create_task"))

    def test_missing_guard_installation_fails_closed_never_skipped(self):
        ws = self.make_workspace("guard-missing-dispatch")
        fake = self.prepare_dispatch_workspace(ws)
        record = self.decision_file(ws, decision())
        snapshot = ws.snapshot()
        rc, envelope = self.dispatch_run(
            ws, record, fake, lock_root=None, lease="lease-1"
        )
        assert_rejected(self, rc, envelope)
        self.assertEqual(0, fake.call_count("create_task"))
        self.assertEqual(snapshot, ws.snapshot())
        text = json.dumps(envelope).lower()
        self.assertTrue(
            "workspace-lock" in text or "workspace_lock" in text or "guard" in text,
            text,
        )

        reconcile_ws = self.make_workspace("guard-missing-reconcile")
        _, cache = self.prepare_reconcile_workspace(
            reconcile_ws,
            created_entries=[
                created_entry(
                    action_id=ACTION_A,
                    external_ref={"adapter": "todoist", "task_id": "task-gone"},
                )
            ],
        )
        created_before = reconcile_ws.read_bytes("memory/evidence/todos/created-tasks.json")
        rc, envelope = self.reconcile_run(
            reconcile_ws, cache=cache, lock_root=None, lease="lease-1"
        )
        assert_rejected(self, rc, envelope)
        self.assertEqual(
            created_before, reconcile_ws.read_bytes("memory/evidence/todos/created-tasks.json")
        )

    def test_acquire_release_cycle_and_denial_after_release(self):
        ws = self.make_workspace("acquire-cycle")
        fake = self.prepare_dispatch_workspace(ws, lock=False)
        ws.acquire_lock("lease-cycle")
        record = self.decision_file(ws, decision())
        rc, envelope = self.dispatch_run(ws, record, fake, lease="lease-cycle")
        self.assertEqual(0, rc, envelope)
        self.assertEqual(1, fake.call_count("create_task"))
        ws.release_lock("lease-cycle")

        after_ws = self.make_workspace("after-release")
        after_fake = self.prepare_dispatch_workspace(after_ws, lock=False)
        after_ws.acquire_lock("lease-cycle")
        after_ws.release_lock("lease-cycle")
        after_record = self.decision_file(after_ws, decision())
        snapshot = after_ws.snapshot()
        rc, envelope = self.dispatch_run(
            after_ws, after_record, after_fake, lease="lease-cycle"
        )
        assert_rejected(self, rc, envelope)
        self.assertEqual(0, after_fake.call_count("create_task"))
        self.assertEqual(snapshot, after_ws.snapshot())

    def test_preflight_requires_no_lock_and_no_guard_installation(self):
        ws, cache = self.prepare_preflight_workspace()
        snapshot = ws.snapshot()
        env = {"WORKSPACE_LOCK_ROOT": str(self.base / "missing-guard-root")}
        rc, envelope = self.preflight_run(ws, cache=cache, env=env)
        self.assertEqual(0, rc, envelope)
        self.assertTrue(envelope["success"])
        self.assertEqual(snapshot, ws.snapshot())
        self.assertFalse(ws.exists(".agents/session.lock"))


if __name__ == "__main__":
    unittest.main()

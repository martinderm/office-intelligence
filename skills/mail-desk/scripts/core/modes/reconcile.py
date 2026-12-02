"""Read-first recovery assessment for interrupted mail-desk execute runs."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable, Mapping

from ..action_log import append_action_log_entry
from ..common import atomic_write_json, normalize_message_id, resolve_data_dir, resolve_final_index_path, utc_now_iso
from ..evidence import flush_batch_evidence
from ..himalaya import verify_in_target_folder
from ..index import load_final_index, save_final_index_atomic
from ..inspected_cache import prune_consumed_inspected_cache
from ..recovery import BatchRecoveryJournal
from ..completion import completion_report
from ..synthesis_handoff import collect_synthesis_handoff, empty_synthesis_handoff


def _dep(dependencies: Mapping[str, Callable[..., Any]] | None, name: str, default: Callable[..., Any]) -> Callable[..., Any]:
    return dependencies[name] if dependencies and name in dependencies else default


def _logged(data_dir: Path, message_id: str) -> bool:
    path = data_dir / "action-log.jsonl"
    if not path.exists():
        return False
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                if normalize_message_id(str(json.loads(line).get("message_id", ""))) == message_id:
                    return True
            except Exception:
                continue
    except OSError:
        return False
    return False


def _latest_action_log_entry(data_dir: Path, message_id: str) -> dict[str, Any] | None:
    """Return the newest action-log entry for a normalized Message-ID."""
    path = data_dir / "action-log.jsonl"
    if not path.exists():
        return None
    latest: dict[str, Any] | None = None
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(entry, dict) and normalize_message_id(str(entry.get("message_id", ""))) == message_id:
                latest = entry
    except OSError:
        return None
    return latest


def _logged_target_differs(data_dir: Path, message_id: str, target_folder: str, target_env: str) -> bool:
    """Report whether the newest log entry disagrees with the verified target."""
    entry = _latest_action_log_entry(data_dir, message_id)
    if entry is None:
        return False
    action = entry.get("action") if isinstance(entry.get("action"), dict) else {}
    return (
        str(action.get("target_folder", "")) != target_folder
        or str(action.get("new_envelope_id", "")) != target_env
    )


def _follow_up_runner_progress(
    data_dir: Path,
    *,
    completed: bool,
    repaired: bool,
    now: Callable[[], str],
) -> None:
    """Move an existing tracker to its consistent end state after a repair run.

    Only the ``apply_local`` repair path calls this. A missing file is never
    invented and a read-only reconcile never reaches here.
    """
    path = data_dir / "runner-progress.json"
    if not path.exists():
        return
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return
    if not isinstance(state, dict):
        return
    if completed:
        new_status = "completed"
    elif repaired:
        new_status = "repaired"
    else:
        return
    state["status"] = new_status
    state["updated_at"] = now()
    state["error"] = None
    atomic_write_json(path, state)


def run_reconcile_mode(
    config: dict[str, Any],
    account: str | None = None,
    data_dir: Path | None = None,
    index_path: Path | None = None,
    *,
    dependencies: Mapping[str, Callable[..., Any]] | None = None,
) -> dict[str, Any]:
    """Assess one recovery journal; local repairs require explicit approval.

    The default is deliberately read-only **for the mailbox**.  `apply_local_repairs`
    can fill only missing local index/log/evidence records after a fresh target
    verification; it never copies, deletes, or otherwise mutates mailbox state.
    A completed run may still prune consumed entries from the local
    ``batch-inspected.json`` cache.
    """
    resolve_data = _dep(dependencies, "resolve_data_dir", resolve_data_dir)
    resolve_index = _dep(dependencies, "resolve_final_index_path", resolve_final_index_path)
    load_index = _dep(dependencies, "load_final_index", load_final_index)
    save_index = _dep(dependencies, "save_final_index_atomic", save_final_index_atomic)
    verify_folder = _dep(dependencies, "verify_in_target_folder", verify_in_target_folder)
    append_action = _dep(dependencies, "append_action_log_entry", append_action_log_entry)
    flush_evidence = _dep(dependencies, "flush_batch_evidence", flush_batch_evidence)
    now = _dep(dependencies, "utc_now_iso", utc_now_iso)

    dd = data_dir or resolve_data()
    idx_p = index_path or resolve_index(data_dir=dd)
    journal_path, run = BatchRecoveryJournal.load_run(dd, config.get("run_id"))
    if run is None:
        return {"ok": False, "mode": "reconcile", "status": "not_found", "read_only": not bool(config.get("apply_local_repairs")), "recovery_journal": str(journal_path), "results": [], "message": "No readable recovery journal run was found."}

    apply_local = bool(config.get("apply_local_repairs", False))
    approved = isinstance(config.get("approval"), dict) and config["approval"].get("state") == "approved"
    check_folders = bool(config.get("check_folders", True))
    if apply_local and not approved:
        return {"ok": False, "mode": "reconcile", "status": "approval_required", "read_only": True, "recovery_journal": str(journal_path), "run_id": run.get("run_id"), "results": [], "message": "Local repair requires an explicit approved recovery receipt."}
    if apply_local and not check_folders:
        return {"ok": False, "mode": "reconcile", "status": "verification_required", "read_only": True, "recovery_journal": str(journal_path), "run_id": run.get("run_id"), "results": [], "message": "Local repair requires fresh target-folder verification."}

    index_data = load_index(idx_p)
    index_items = index_data.setdefault("items", {})
    workspace_root = dd.parent.parent
    results: list[dict[str, Any]] = []
    needs_review = False
    repaired_count = 0
    run_id = str(run.get("run_id", ""))
    journal = BatchRecoveryJournal(dd, run_id, mode="reconcile", resume=False) if apply_local else None

    for message_id, record in run.get("items", {}).items():
        if not isinstance(record, dict):
            continue
        message_id = normalize_message_id(str(record.get("message_id") or message_id))
        mutable_record = (
            journal.run.get("items", {}).get(message_id, record)
            if journal is not None
            else record
        )
        action = record.get("action") if isinstance(record.get("action"), dict) else {}
        action_type = str(action.get("type", "copy_as_move"))
        source = str(record.get("source_folder", "INBOX"))
        decision = record.get("decision") if isinstance(record.get("decision"), dict) else {}
        approved_target = str(action.get("target_folder") or decision.get("target_folder") or "")
        # The journal-local final_folder may itself be stale; the approved
        # manifest/decision target wins, the journal locator is the fallback.
        final_folder = str("Trash" if action_type == "delete" else (approved_target or record.get("final_folder") or source))
        folder_verified: bool | None = None
        source_present: bool | None = None
        final_env: str | None = None
        candidate_env_id: str | None = None
        verify_diagnostics: dict[str, Any] = {}
        if check_folders and action_type != "delete" and message_id:
            # A source envelope id only locates the message in its own folder.
            # Keep the persisted target hint and legitimate in-place fallback;
            # do not spend a header read probing a source id in another folder.
            final_env_hint = str(record.get("final_envelope_id") or "")
            source_env_id = str(record.get("envelope_id") or "")
            if final_env_hint:
                candidate = final_env_hint
            elif action_type != "copy_as_move" or final_folder == source:
                candidate = source_env_id
            else:
                candidate = ""
            candidate_env_id = candidate or None
            verify_diagnostics["candidate_env_id"] = candidate_env_id
            if not candidate_env_id:
                verify_diagnostics["reason"] = "no_candidate_env_id"
            verified = verify_folder(final_folder, message_id, subject=str(record.get("subject", "")), from_addr=str(record.get("from", "")), date_str=str(record.get("date", "")), account=account, candidate_env_id=candidate_env_id, diagnostics=verify_diagnostics)
            folder_verified = verified is not None
            final_env = str(verified) if verified is not None else None
            if folder_verified and action_type == "copy_as_move" and final_folder != source:
                source_candidate = source_env_id or None
                source_verified = verify_folder(
                    source,
                    message_id,
                    subject=str(record.get("subject", "")),
                    from_addr=str(record.get("from", "")),
                    date_str=str(record.get("date", "")),
                    account=account,
                    candidate_env_id=source_candidate,
                )
                source_present = source_verified is not None
        elif check_folders and action_type == "delete":
            # A generic trash locator is backend-specific; never claim a delete
            # is verified merely because the source command returned.
            folder_verified = False

        in_index = message_id in index_items
        in_log = _logged(dd, message_id)
        evidence = record.get("evidence")
        evidence_ok: bool | None = None
        if isinstance(evidence, dict) and evidence.get("file"):
            path = (workspace_root / str(evidence["file"])).resolve()
            # ``message_id`` is already normalized (lowercase, no angle brackets;
            # Outlook/Exchange commonly emits uppercase hex).  Compare case-
            # insensitively against the evidence text; an empty ID never matches.
            try:
                evidence_ok = (
                    bool(message_id)
                    and path.exists()
                    and message_id in path.read_text(encoding="utf-8").lower()
                )
            except OSError:
                evidence_ok = False
        complete_local = in_index and in_log and (evidence_ok in {True, None})
        verifiable = folder_verified is True or (not check_folders and record.get("phase") in {"indexed", "logged", "evidenced", "complete"})
        needs_source_cleanup = (
            action_type == "copy_as_move"
            and final_folder != source
            and folder_verified is True
            and source_present is True
        )
        repaired: list[str] = []

        if apply_local and verifiable:
            verified_env = final_env or str(record.get("final_envelope_id") or record.get("envelope_id", ""))
            if not in_index:
                index_items[message_id] = {"message_id": message_id, "backend": "himalaya", "final_folder": final_folder, "envelope_id": final_env or str(record.get("final_envelope_id") or record.get("envelope_id", "")), "in_reply_to": "", "references": [], "subject": str(record.get("subject", "")), "from": str(record.get("from", "")), "date": str(record.get("date", "")) or now(), "updated_at": now()}
                index_data["updated_at"] = now()
                save_index(idx_p, index_data)
                in_index = True
                repaired.append("index")
                journal.transition(mutable_record, "indexed", final_envelope_id=final_env or record.get("final_envelope_id"), final_folder=final_folder)
            else:
                existing_index = index_items.get(message_id)
                if isinstance(existing_index, dict) and (
                    str(existing_index.get("final_folder", "")) != final_folder
                    or str(existing_index.get("envelope_id", "")) != verified_env
                ):
                    # A verified target that differs from the stored record is
                    # stale, not proof of consistency: correct it in place.
                    existing_index["final_folder"] = final_folder
                    existing_index["envelope_id"] = verified_env
                    existing_index["updated_at"] = now()
                    index_data["updated_at"] = now()
                    save_index(idx_p, index_data)
                    repaired.append("index")
                    journal.transition(mutable_record, "indexed", final_envelope_id=verified_env, final_folder=final_folder)
            if not in_log:
                append_action(dd, {"timestamp": now(), "envelope_id": str(record.get("envelope_id", "")), "message_id": message_id, "subject": str(record.get("subject", "")), "from": str(record.get("from", "")), "action": {"type": action_type, "source_folder": source, "target_folder": final_folder, "new_envelope_id": final_env or str(record.get("final_envelope_id") or "")}, "decision": record.get("decision", {}), "notes": str(record.get("notes", "")), "reconciled": True})
                in_log = True
                repaired.append("action_log")
                journal.transition(mutable_record, "logged", final_envelope_id=final_env or record.get("final_envelope_id"), final_folder=final_folder)
            elif _logged_target_differs(dd, message_id, final_folder, verified_env):
                # Append-only: the stale entry stays, one canonical reconciled
                # entry records the freshly verified target.
                append_action(dd, {"timestamp": now(), "envelope_id": str(record.get("envelope_id", "")), "message_id": message_id, "subject": str(record.get("subject", "")), "from": str(record.get("from", "")), "action": {"type": action_type, "source_folder": source, "target_folder": final_folder, "new_envelope_id": verified_env}, "decision": record.get("decision", {}), "notes": str(record.get("notes", "")), "reconciled": True})
                repaired.append("action_log")
                journal.transition(mutable_record, "logged", final_envelope_id=verified_env, final_folder=final_folder)
            if isinstance(evidence, dict) and evidence_ok is False:
                status = flush_evidence([{"message_id": message_id, "evidence": evidence}], workspace_root=workspace_root)
                evidence_ok = bool(status) and all(status.values())
                if evidence_ok:
                    repaired.append("evidence")
                    journal.transition(mutable_record, "evidenced", final_envelope_id=final_env or record.get("final_envelope_id"), final_folder=final_folder)
            complete_local = in_index and in_log and (evidence_ok in {True, None})
            if complete_local and not needs_source_cleanup:
                journal.transition(mutable_record, "complete", final_envelope_id=final_env or record.get("final_envelope_id"), final_folder=final_folder)
                repaired_count += 1 if repaired else 0

        if needs_source_cleanup:
            recovery_state = "needs_source_cleanup"
        elif verifiable and complete_local:
            recovery_state = "complete"
        elif verifiable:
            recovery_state = "needs_local_repair"
        else:
            recovery_state = "needs_mailbox_review"
        if recovery_state != "complete":
            needs_review = True
        results.append({"message_id": message_id, "journal_phase": record.get("phase"), "final_folder": final_folder, "folder_verified": folder_verified, "source_present": source_present, "current_envelope_id": final_env, "candidate_env_id": candidate_env_id, "verify_diagnostics": verify_diagnostics, "in_index": in_index, "in_action_log": in_log, "in_evidence": evidence_ok, "recovery_state": recovery_state, "repaired": repaired})

    if apply_local:
        _follow_up_runner_progress(dd, completed=not needs_review, repaired=any(row.get("repaired") for row in results), now=now)

    if not needs_review:
        # Issue #171 (Option B): a completed reconciliation has verified this
        # consumed set; prune only those cache entries.  Read-only reconcile
        # still consumes, so the cleanup is independent of ``apply_local``.
        prune_consumed_inspected_cache(
            dd,
            [
                row.get("message_id", "")
                for row in results
                if row.get("recovery_state") == "complete"
            ],
        )

    if journal and not needs_review:
        journal.set_run_status("completed")
    elif journal:
        journal.set_run_status("partial")
    recovered_items = [
        {"message_id": record.get("message_id", message_id), "subject": record.get("subject", ""), "decision": record.get("decision", {}), "synthesis_targets": record.get("synthesis_targets", [])}
        for message_id, record in run.get("items", {}).items()
        if isinstance(record, dict)
    ]
    recovered_results = [
        {"message_id": row.get("message_id", ""), "subject": "", "success": row.get("recovery_state") == "complete", "synthesis_targets": next((item.get("synthesis_targets", []) for item in recovered_items if normalize_message_id(str(item.get("message_id", ""))) == row.get("message_id")), [])}
        for row in results
    ]
    handoff = collect_synthesis_handoff(recovered_items, recovered_results) if not needs_review else empty_synthesis_handoff()
    status = "completed" if not needs_review else "recovery_required"
    if apply_local:
        message = "Approved local recovery repairs applied; mailbox was not mutated."
        if not needs_review:
            message += " Consumed inspection-cache entries were pruned."
    elif not needs_review:
        message = (
            "Recovery report is read-only for the mailbox; consumed "
            "inspection-cache entries were pruned."
        )
    else:
        message = "Recovery report is read-only for the mailbox."
    return {"ok": not needs_review, "mode": "reconcile", "status": status, "recovery_required": needs_review, "read_only": not apply_local, "recovery_journal": str(journal_path), "run_id": run_id, "total_checked": len(results), "repaired_count": repaired_count, "results": results, "synthesis_handoff": handoff, "completion_report": completion_report(source="reconcile", status=status, verified_message_ids=[row.get("message_id", "") for row in results if row.get("recovery_state") == "complete"], recovery_required=needs_review, handoff=handoff), "message": message}

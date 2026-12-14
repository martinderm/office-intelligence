"""Coupled routing, index, log, and evidence handler for mail-desk batches."""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any, Callable, Mapping

from ..action_log import (
    append_action_log_entry,
    append_pending_review_entry,
    append_replies_needed_entry,
)
from ..batch_contract import validate_execute_contract
from ..classifier import load_catalogs
from ..common import normalize_message_id, resolve_data_dir, resolve_final_index_path, utc_now_iso
from ..matching.project_matching import refresh_project_evidence_from_decision
from ..matching.topic_matching import refresh_topic_evidence_from_decision
from ..drafts import list_folders as list_mailbox_folders
from ..drafts import resolve_trash_folder
from ..evidence import flush_batch_evidence
from ..himalaya import (
    PROFILE_V3,
    profile_of,
    resolve_himalaya_profile_or_none,
    run_himalaya,
    verify_in_target_folder,
)
from ..index import load_final_index, save_final_index_atomic
from ..inspected_cache import prune_consumed_inspected_cache
from ..progress import BatchProgressTracker
from ..recovery import BatchRecoveryJournal, cleanup_recovery_temp_files, has_completed_step, stable_batch_id
from ..sent_indexer import auto_resolve_replies_from_sent
from ..synthesis_handoff import collect_synthesis_handoff, empty_synthesis_handoff
from ..synthesis_targets import validate_execute_synthesis_targets
from ..telemetry import collect_telemetry


#: Escalating backoff (seconds) before each copy-verify attempt. The length of
#: the sequence is the bounded attempt budget: after a successful copy the
#: target folder is re-listed freshly on every attempt, so a slow IMAP backend
#: gets more than the two looks that proved insufficient (issue #7). Worst case
#: per attempt stays small (list <= 30s + <= 5 candidate reads <= 10s each).
COPY_VERIFY_BACKOFFS: tuple[float, ...] = (0.3, 0.5, 1.0, 2.0)


def _dependency(
    dependencies: Mapping[str, Callable[..., Any]] | None,
    name: str,
    default: Callable[..., Any],
) -> Callable[..., Any]:
    if dependencies and name in dependencies:
        return dependencies[name]
    return default


def _use_v3_native_move(
    dependencies: Mapping[str, Any] | None,
    run_mail: Callable[..., Any],
) -> bool:
    """Return True when ``copy_as_move`` should dispatch native v3 ``message move``."""
    if dependencies and "use_v3_native_move" in dependencies:
        return bool(dependencies["use_v3_native_move"])
    if run_mail is run_himalaya:
        try:
            profile = resolve_himalaya_profile_or_none()
        except Exception:  # noqa: BLE001 - fail-closed to v1 copy+delete
            return False
        return profile is not None and getattr(profile, "name", None) == PROFILE_V3
    return False


def _resolved_trash_folder(
    list_folders: Callable[..., Any],
    resolve_trash: Callable[..., Any],
    account: str | None,
) -> str:
    """Resolve the trash folder before a delete, or fail before any command.

    The catalog is fetched through the injectable ``list_folders`` seam and
    resolved by the draft-API role/special-use chain (v3 ``role: "trash"``, v1
    ``\\Trash``, conventional ``Trash``, documented safe fallback).  A failing
    catalog listing is re-raised with its original cause in the message, so the
    item fails before any delete or verification command.
    """
    try:
        catalog = list_folders(account=account)
    except Exception as exc:  # noqa: BLE001 - classified fail-loud boundary
        raise RuntimeError(
            f"Could not list mailbox folders to resolve the Trash folder: {exc}"
        ) from exc
    return resolve_trash(account=account, folders=catalog)


def _v3_read_message_id(output: object) -> str | None:
    """Return the Message-ID of one v3 ``message read --json`` view.

    v3 answers the documented JSON view (``messageId`` plus the typed
    ``headers`` object whose ``messageId`` is ``string|null``), not the v1 header
    text block.  A payload that is not the documented view yields ``None`` so the
    caller keeps its bounded failure path; no partial text is parsed.
    """
    try:
        payload = json.loads(str(output))
    except (TypeError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    message_id = payload.get("messageId")
    if isinstance(message_id, str) and message_id.strip():
        return message_id
    headers = payload.get("headers")
    if isinstance(headers, dict):
        header_id = headers.get("messageId")
        if isinstance(header_id, str) and header_id.strip():
            return header_id
    return None


def _verify_source_message_id_before_mutation(
    run_mail: Callable[..., Any],
    *,
    normalize_id: Callable[[str], str],
    source: str,
    env_id: str,
    expected_message_id: str,
    account: str | None,
) -> None:
    """Fail closed before copy/move if source (folder, env_id) holds another Message-ID."""
    if not env_id or not expected_message_id:
        return
    try:
        h_out = run_mail(
            ["message", "read", "--preview", "-H", "Message-Id", "-f", source, str(env_id)],
            account=account,
            timeout=10,
            max_retries=1,
        )
    except Exception:
        return
    if not isinstance(h_out, str) or not h_out.strip():
        return
    raw_source_id: str | None = None
    if profile_of(h_out) == PROFILE_V3 or h_out.lstrip().startswith("{"):
        raw_source_id = _v3_read_message_id(h_out)
    else:
        for line in h_out.splitlines():
            if line.lower().startswith("message-id:"):
                raw_source_id = line.split(":", 1)[1].strip()
                break
    if not raw_source_id:
        return
    actual_id = normalize_id(raw_source_id)
    if actual_id and actual_id != expected_message_id:
        raise RuntimeError(
            f"Source Message-Id mismatch for {source}#{env_id}: "
            f"expected {expected_message_id}, got {actual_id} (needs_mailbox_review)."
        )


def run_execute_mode(
    config: dict[str, Any],
    account: str | None = None,
    data_dir: Path | None = None,
    index_path: Path | None = None,
    *,
    dependencies: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Route each item, then serially persist its verified operational record."""
    return _execute_with_journal(
        config,
        account=account,
        data_dir=data_dir,
        index_path=index_path,
        dependencies=dependencies,
    )


def _extract_message_ids(raw: Any) -> list[str]:
    """Extract ordered unique bracketed message IDs from a header string or list."""
    if not raw:
        return []
    values: list[str] = []
    if isinstance(raw, str):
        values.append(raw)
    elif isinstance(raw, (list, tuple, set)):
        for val in raw:
            if val:
                values.append(str(val))
    else:
        values.append(str(raw))
    combined = " ".join(values).strip()
    if not combined:
        return []
    mids: list[str] = []
    for match in re.finditer(r"<([^>]+)>|([^\s<>,;]+)", combined):
        candidate = match.group(1) if match.group(1) is not None else match.group(2)
        candidate = candidate.strip()
        if candidate:
            bracketed = f"<{candidate}>"
            if bracketed not in mids:
                mids.append(bracketed)
    return mids


def _action_log_contains(data_dir: Path, message_id: str) -> bool:
    """Avoid duplicate append-only action records during an idempotent resume."""
    path = data_dir / "action-log.jsonl"
    if not path.exists():
        return False
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
            except Exception:
                continue
            if normalize_message_id(str(row.get("message_id", ""))) == message_id:
                return True
    except OSError:
        return False
    return False


def _reply_log_contains(data_dir: Path, message_id: str) -> bool:
    """Keep replies-needed append-only state idempotent across interrupted runs."""
    path = data_dir / "replies-needed.jsonl"
    if not path.exists():
        return False
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
            except Exception:
                continue
            if normalize_message_id(str(row.get("message_id", ""))) == message_id:
                return True
    except OSError:
        return False
    return False


def _pending_review_contains(data_dir: Path, message_id: str) -> bool:
    """Keep pending-review append-only state idempotent across interrupted runs."""
    path = data_dir / "pending-review.jsonl"
    if not path.exists():
        return False
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
            except Exception:
                continue
            if normalize_message_id(str(row.get("message_id", ""))) == message_id:
                return True
    except OSError:
        return False
    return False


def _refresh_evidence_from_signed_item(
    evidence_spec: Mapping[str, Any],
    decision: Mapping[str, Any] | None,
    *,
    projects: list[dict[str, Any]] | None,
    topics: list[dict[str, Any]] | None,
) -> dict[str, Any]:
    """Ensure auto-stub ``Kontext: [...]`` reflects the final signed manifest decision."""
    if not isinstance(decision, Mapping):
        return dict(evidence_spec)
    kind = decision.get("kind")
    if kind == "topic":
        return refresh_topic_evidence_from_decision(evidence_spec, decision, topics=topics)
    if kind == "project":
        return refresh_project_evidence_from_decision(evidence_spec, decision, projects=projects)
    return dict(evidence_spec)


def _checkpoint(
    dependencies: Mapping[str, Callable[..., Any]] | None,
    phase: str,
    item: dict[str, Any],
) -> None:
    """Explicit fault-injection seam used only by deterministic regression tests."""
    callback = dependencies.get("fault_inject") if dependencies else None
    if callable(callback):
        callback(phase, item)


def _execute_with_journal(
    config: dict[str, Any],
    account: str | None,
    data_dir: Path | None,
    index_path: Path | None,
    dependencies: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Run the H4 durable per-item state machine.

    The journal is written *before* crossing every external/local boundary.
    Restarting a run first verifies an earlier copied target and consequently
    never issues a second copy for the same durable Message-ID.
    """
    contract = validate_execute_contract(config, effective_account=account)
    if not contract["ok"]:
        return {"ok": False, "mode": "execute", "message": contract["message"], "total_processed": 0, "all_succeeded": False, "results": [], "telemetry": collect_telemetry([], []), "synthesis_handoff": collect_synthesis_handoff([], []), "contract_gate": contract}
    items = config.get("items", [])
    if not isinstance(items, list):
        raise ValueError("Execute items must be a list")
    targets = validate_execute_synthesis_targets(items)
    resolve_data = _dependency(dependencies, "resolve_data_dir", resolve_data_dir)
    resolve_index = _dependency(dependencies, "resolve_final_index_path", resolve_final_index_path)
    tracker_class = _dependency(dependencies, "BatchProgressTracker", BatchProgressTracker)
    load_index = _dependency(dependencies, "load_final_index", load_final_index)
    save_index = _dependency(dependencies, "save_final_index_atomic", save_final_index_atomic)
    run_mail = _dependency(dependencies, "run_himalaya", run_himalaya)
    verify_folder = _dependency(dependencies, "verify_in_target_folder", verify_in_target_folder)
    list_folders_dep = _dependency(dependencies, "list_folders", list_mailbox_folders)
    resolve_trash_dep = _dependency(dependencies, "resolve_trash_folder", resolve_trash_folder)
    normalize_id = _dependency(dependencies, "normalize_message_id", normalize_message_id)
    append_action = _dependency(dependencies, "append_action_log_entry", append_action_log_entry)
    append_reply = _dependency(dependencies, "append_replies_needed_entry", append_replies_needed_entry)
    append_pending_review = _dependency(dependencies, "append_pending_review_entry", append_pending_review_entry)
    flush_evidence = _dependency(dependencies, "flush_batch_evidence", flush_batch_evidence)
    now = _dependency(dependencies, "utc_now_iso", utc_now_iso)
    auto_resolve = _dependency(dependencies, "auto_resolve_replies_from_sent", auto_resolve_replies_from_sent)
    sleep = _dependency(dependencies, "sleep", time.sleep)
    native_move = _use_v3_native_move(dependencies, run_mail)

    dd = data_dir or resolve_data()
    idx_p = index_path or resolve_index(data_dir=dd)
    workspace_root = dd.parent.parent
    try:
        catalog_projects, catalog_topics = load_catalogs(workspace_root=workspace_root)
    except Exception:
        catalog_projects, catalog_topics = None, None
    run_id = stable_batch_id(items, config.get("recovery_run_id"))
    journal = BatchRecoveryJournal(dd, run_id)
    removed_temp_files = cleanup_recovery_temp_files(dd)
    tracker = tracker_class(mode="execute", total_items=len(items), data_dir=dd, run_id=run_id)
    index_data = load_index(idx_p)
    index_items = index_data.setdefault("items", {})
    results: list[dict[str, Any]] = []
    aborted = False
    all_succeeded = True

    for item_position, item in enumerate(items):
        if not isinstance(item, dict):
            raise ValueError("Each execute item must be an object")
        record = journal.ensure_item(item)
        env_id = str(item.get("envelope_id", ""))
        message_id = normalize_id(str(item.get("message_id") or item.get("raw_message_id") or ""))
        source = str(item.get("source_folder", "INBOX"))
        action = item.get("action") if isinstance(item.get("action"), dict) else {}
        action_type = str(action.get("type", "copy_as_move"))
        target = str(action.get("target_folder") or source)
        final_folder = target
        final_env = record.get("final_envelope_id")
        routing_ok = False
        index_ok = message_id in index_items
        metadata_ok = _action_log_contains(dd, message_id) if message_id else False
        evidence_status = "not-applicable" if not record.get("evidence") else "pending"
        error: str | None = None
        # Copy-verify diagnostics are collected per item and only surface on the
        # exhausted attempt via the journal details and the item error suffix.
        verify_listing_facts: dict[str, Any] = {}
        verify_diagnostic_facts: dict[str, Any] = {}
        verify_diagnostic_suffix = ""

        try:
            if not message_id:
                raise RuntimeError("Missing durable Message-ID.")
            tracker.step(f"routing to {final_folder}", envelope_id=env_id, subject=str(item.get("subject", "")))
            copied_before = has_completed_step(record, "copied")

            # The stored target is an idempotency lead, not proof by itself: read
            # it again before deciding whether a new copy is allowed.
            if action_type == "copy_as_move" and target != source and copied_before:
                verified = verify_folder(target, message_id, subject=str(item.get("subject", "")), from_addr=str(item.get("from", "")), date_str=str(item.get("date", "")), account=account)
                if verified:
                    final_env = str(verified)
                    journal.transition(record, "verified", final_envelope_id=final_env, final_folder=target)

            if action_type == "copy_as_move" and target != source:
                if not final_env and copied_before:
                    raise RuntimeError("Previously copied target could not be verified; reconcile before retry.")
                if not final_env:
                    _verify_source_message_id_before_mutation(
                        run_mail,
                        normalize_id=normalize_id,
                        source=source,
                        env_id=env_id,
                        expected_message_id=message_id,
                        account=account,
                    )
                    journal.transition(record, "copy_started")
                    if native_move:
                        run_mail(["message", "move", target, env_id, "-f", source], account=account, timeout=45, max_retries=2)
                    else:
                        run_mail(["message", "copy", target, env_id, "-f", source], account=account, timeout=45, max_retries=2)
                    journal.transition(record, "copied")
                    _checkpoint(dependencies, "after_copy", item)
                    # Bounded escalating retry: every attempt sleeps its backoff
                    # and issues a fresh target-folder listing (himalaya spawns a
                    # new subprocess per call), so a slow IMAP backend that has
                    # not yet indexed the copy is given more than two looks.
                    verified: str | None = None
                    attempt_elapsed_ms: list[int] = []
                    for backoff in COPY_VERIFY_BACKOFFS:
                        attempt_started = time.monotonic()
                        sleep(backoff)
                        verified = verify_folder(target, message_id, subject=str(item.get("subject", "")), from_addr=str(item.get("from", "")), date_str=str(item.get("date", "")), account=account, diagnostics=verify_listing_facts)
                        attempt_elapsed_ms.append(int((time.monotonic() - attempt_started) * 1000))
                        if verified:
                            break
                    if not verified:
                        verify_diagnostic_facts.update(
                            {
                                "verify_attempts": len(attempt_elapsed_ms),
                                "verify_envelopes_seen": verify_listing_facts.get("envelopes_seen"),
                                "verify_candidates": verify_listing_facts.get("candidate_count"),
                                "verify_elapsed_ms": sum(attempt_elapsed_ms),
                                "verify_attempt_elapsed_ms": attempt_elapsed_ms,
                                "verify_last_header_reads": verify_listing_facts.get("header_reads", []),
                            }
                        )
                        verify_diagnostic_suffix = (
                            " [verify attempts={attempts} envelopes_seen={envelopes} "
                            "candidates={candidates} elapsed_ms={elapsed}]"
                        ).format(
                            attempts=verify_diagnostic_facts["verify_attempts"],
                            envelopes=verify_diagnostic_facts.get("verify_envelopes_seen"),
                            candidates=verify_diagnostic_facts.get("verify_candidates"),
                            elapsed=verify_diagnostic_facts["verify_elapsed_ms"],
                        )
                        verify_action = "move" if native_move else "copy"
                        raise RuntimeError(f"Target verification failed after {verify_action}.")
                    final_env = str(verified)
                    journal.transition(record, "verified", final_envelope_id=final_env, final_folder=target)
                    _checkpoint(dependencies, "after_verify", item)
                if not has_completed_step(record, "source_deleted"):
                    if native_move:
                        journal.transition(
                            record,
                            "source_deleted",
                            deleted_from_source=True,
                            delete_error="",
                            final_envelope_id=str(final_env),
                            final_folder=target,
                        )
                        _checkpoint(dependencies, "after_delete", item)
                    else:
                        journal.transition(record, "delete_started", final_envelope_id=str(final_env), final_folder=target)
                        try:
                            run_mail(["message", "delete", env_id, "-f", source], account=account, timeout=20, max_retries=2)
                        except Exception as delete_error:
                            # Never swallow this: the copy/verify milestones stay
                            # resumable, but a source_deleted that never happened must
                            # not be journaled (best-effort backends such as GroupWise
                            # are exactly where the delete can fail).
                            journal.transition(
                                record,
                                "delete_failed",
                                error=f"delete failed: {delete_error}",
                                delete_error=str(delete_error),
                                deleted_from_source=False,
                                final_envelope_id=str(final_env),
                                final_folder=target,
                            )
                            raise RuntimeError(
                                f"Source delete failed after the verified copy: delete error: {delete_error}"
                            ) from delete_error
                        journal.transition(
                            record,
                            "source_deleted",
                            deleted_from_source=True,
                            delete_error="",
                            final_envelope_id=str(final_env),
                            final_folder=target,
                        )
                        _checkpoint(dependencies, "after_delete", item)
                routing_ok = True
            elif action_type == "delete":
                if not has_completed_step(record, "source_deleted"):
                    # Resolve the trash role/special-use name before the delete and
                    # use it for the verification and the reported final folder.
                    trash_folder = _resolved_trash_folder(
                        list_folders_dep, resolve_trash_dep, account
                    )
                    final_folder = trash_folder
                    journal.transition(record, "delete_started", final_folder=trash_folder)
                    run_mail(["message", "delete", env_id, "-f", source], account=account, timeout=20, max_retries=2)
                    verified = verify_folder(trash_folder, message_id, subject=str(item.get("subject", "")), from_addr=str(item.get("from", "")), date_str=str(item.get("date", "")), account=account)
                    if not verified:
                        raise RuntimeError(f"{trash_folder} verification failed after delete.")
                    final_env = str(verified)
                    journal.transition(record, "source_deleted", final_envelope_id=final_env, final_folder=trash_folder)
                    _checkpoint(dependencies, "after_delete", item)
                elif record.get("final_folder"):
                    final_folder = str(record["final_folder"])
                routing_ok = True
            else:
                try:
                    verified = verify_folder(source, message_id, subject=str(item.get("subject", "")), from_addr=str(item.get("from", "")), date_str=str(item.get("date", "")), account=account, candidate_env_id=env_id)
                except TypeError:
                    verified = verify_folder(source, message_id, subject=str(item.get("subject", "")), from_addr=str(item.get("from", "")), date_str=str(item.get("date", "")), account=account)
                if not verified and env_id:
                    try:
                        h_out = run_mail(["message", "read", "--preview", "-H", "Message-Id", "-f", source, str(env_id)], account=account, timeout=10, max_retries=1)
                        if profile_of(h_out) == PROFILE_V3:
                            # v3 answers the JSON view, never the v1 header text.
                            m_id = _v3_read_message_id(h_out)
                            if m_id and normalize_id(m_id) == normalize_id(message_id):
                                verified = str(env_id)
                        else:
                            for line in h_out.splitlines():
                                if line.lower().startswith("message-id:"):
                                    m_id = normalize_id(line.split(":", 1)[1])
                                    if m_id == normalize_id(message_id):
                                        verified = str(env_id)
                                        break
                    except Exception:
                        pass
                if not verified:
                    raise RuntimeError("Final location verification failed for retained item.")
                final_env = str(verified)
                journal.transition(record, "verified", final_envelope_id=final_env, final_folder=source)
                routing_ok = True

            # Index, log and evidence are intentionally per-item; each journal
            # phase lets a later reconcile repair only what is missing.
            if not has_completed_step(record, "indexed"):
                index_items[message_id] = {"message_id": message_id, "backend": "himalaya", "final_folder": final_folder, "envelope_id": str(final_env or env_id), "in_reply_to": item.get("in_reply_to", ""), "references": item.get("references", []), "subject": str(item.get("subject", "")), "from": str(item.get("from", "")), "date": str(item.get("date", "")) or now(), "updated_at": now()}
                index_data["updated_at"] = now()
                save_index(idx_p, index_data)
                index_ok = True
                journal.transition(record, "indexed", final_envelope_id=str(final_env or env_id), final_folder=final_folder)
                _checkpoint(dependencies, "after_index", item)
            else:
                index_ok = message_id in index_items
            if not has_completed_step(record, "logged"):
                if not _action_log_contains(dd, message_id):
                    append_action(dd, {"timestamp": now(), "envelope_id": env_id, "message_id": message_id, "subject": str(item.get("subject", "")), "from": str(item.get("from", "")), "action": {"type": action_type, "source_folder": source, "target_folder": final_folder, "new_envelope_id": str(final_env or env_id)}, "decision": item.get("decision", {}), "notes": str(item.get("notes", ""))})
                metadata_ok = True
                if item.get("decision", {}).get("needs_reply") and not _reply_log_contains(dd, message_id):
                    item_date = str(item.get("date") or item.get("at") or "")
                    raw_irt = item.get("in_reply_to")
                    item_irt = str(raw_irt) if raw_irt else ""
                    raw_refs = item.get("references")
                    item_refs = _extract_message_ids(raw_refs)
                    append_reply(dd, {
                        "timestamp": now(),
                        "envelope_id": str(final_env or env_id),
                        "message_id": message_id,
                        "subject": str(item.get("subject", "")),
                        "from": str(item.get("from", "")),
                        "folder": final_folder,
                        "reply_status": "needed",
                        "reply_note": str(item.get("notes", "")),
                        "date": item_date,
                        "in_reply_to": item_irt,
                        "references": item_refs,
                    })
                if (action_type == "keep_in_folder" or item.get("decision", {}).get("review_required") is True) and not _pending_review_contains(dd, message_id):
                    append_pending_review(dd, {
                        "timestamp": now(),
                        "envelope_id": str(final_env or env_id),
                        "message_id": message_id,
                        "subject": str(item.get("subject", "")),
                        "from": str(item.get("from", "")),
                        "folder": final_folder,
                        "review_status": "pending",
                        "reason": str(item.get("notes", "")),
                        "decision": item.get("decision", {}),
                        "date": str(item.get("date") or item.get("at") or ""),
                    })
                _checkpoint(dependencies, "after_reply", item)
                journal.transition(record, "logged", final_envelope_id=str(final_env or env_id), final_folder=final_folder)
                _checkpoint(dependencies, "after_log", item)
            if record.get("evidence"):
                if not has_completed_step(record, "evidenced"):
                    refreshed_evidence = _refresh_evidence_from_signed_item(
                        record["evidence"],
                        item.get("decision"),
                        projects=catalog_projects,
                        topics=catalog_topics,
                    )
                    evidence_result = flush_evidence([{"message_id": message_id, "evidence": refreshed_evidence}], workspace_root=workspace_root)
                    if not evidence_result or not all(evidence_result.values()):
                        raise RuntimeError("Evidence write failed after verified routing.")
                    journal.transition(record, "evidenced", final_envelope_id=str(final_env or env_id), final_folder=final_folder)
                evidence_status = "ok"
            journal.transition(record, "complete", final_envelope_id=str(final_env or env_id), final_folder=final_folder)
        except (KeyboardInterrupt, TimeoutError) as exc:
            error = (f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__) + verify_diagnostic_suffix
            journal.transition(record, "aborted", error=error, final_envelope_id=str(final_env) if final_env else None, final_folder=final_folder)
            journal.set_run_status("aborted", error=error)
            if hasattr(tracker, "abort"):
                tracker.abort(error)
            else:
                tracker.fail(error)
            aborted = True
            all_succeeded = False
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}{verify_diagnostic_suffix}"
            journal.transition(record, "partial", error=error, **verify_diagnostic_facts, final_envelope_id=str(final_env) if final_env else None, final_folder=final_folder)
            all_succeeded = False

        success = routing_ok and index_ok and metadata_ok and evidence_status != "fail" and error is None
        if not success:
            all_succeeded = False
        phase = "aborted" if aborted else ("complete" if success else "partial")
        results.append({"envelope_id": env_id, "message_id": message_id, "subject": str(item.get("subject", "")), "final_folder": final_folder, "new_envelope_id": str(final_env) if final_env else None, "routing": "ok" if routing_ok else "fail", "metadata": "ok" if metadata_ok else "fail", "final-index-script": "ok" if index_ok else "fail", "reference-source-id": evidence_status, "recovery_phase": phase, "success": success, "error": error, "synthesis_targets": targets[item_position] if success else []})
        if not aborted:
            tracker.advance_item(envelope_id=env_id, subject=str(item.get("subject", "")), step_name="routed" if success else "partial recovery required")
            sleep(0.5)
        if aborted:
            break

    if aborted:
        journal.set_run_status("aborted")
    elif all_succeeded:
        journal.set_run_status("completed")
        # Issue #171 (Option B): only a fully successful batch consumes cache
        # entries.  The helper matches by normalized Message-ID, keeps foreign
        # and ID-less entries and never raises into the batch result.
        prune_consumed_inspected_cache(
            dd,
            [
                row.get("message_id", "")
                for row in results
                if isinstance(row, dict) and row.get("success") is True
            ],
        )
        tracker.complete(f"Executed batch of {len(results)} items successfully.")
        try:
            auto_resolve(data_dir=dd, workspace_root=workspace_root)
        except Exception:
            pass
    else:
        journal.set_run_status("partial")
        tracker.fail(f"Executed batch: {sum(1 for result in results if result['success'])}/{len(results)} succeeded.")
    # Execute is deliberately not a completion boundary.  Keep the source-bound
    # candidate for the following verify/reconcile step, but never release a
    # synthesis handoff from a merely routed batch.
    candidate = collect_synthesis_handoff(items, results)
    return {"ok": all_succeeded and not aborted, "mode": "execute", "status": "aborted" if aborted else ("completed" if all_succeeded else "partial"), "recovery_required": aborted or not all_succeeded, "recovery_journal": {"path": str(journal.path), "run_id": run_id, "status": journal.run.get("status"), "removed_temp_files": removed_temp_files}, "total_processed": len(results), "all_succeeded": all_succeeded and not aborted, "results": results, "telemetry": collect_telemetry(items, results), "synthesis_candidate": candidate, "synthesis_handoff": empty_synthesis_handoff(), "contract_gate": contract}

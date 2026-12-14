#!/usr/bin/env python3
"""Unified batch runner for mail-desk operations.

Supports 13 modes:
1. inspect: Parallel/sequential header & preview fetching with deduplication check
2. draft:    Inspect unprocessed emails and draft a ready-to-review batch-manifest.json
3. sync_sent: Index recent Sent Items for reply-status reconciliation
4. execute:  Coupled routing, target verification, index upsert, logging, evidence
5. verify:   Consistency check across final index, action log, evidence, and folders
6. pipeline: Read-only inspection/classification producing a pending review draft
7. search:   Global mailbox search by query or message_ids
8. resolve:  Batch resolution and archival of replies-needed and review cases
9. dossier:  Mailbox-read-only, non-executing project dossier inspection handoff
10. dossier_apply: Human-approved, project-bound execute -> verify delegation
11. dossier_synthesis: Source-bound, non-executing project synthesis work-order
12. dossier_handoff: Review-only Cloud-Atlas and Task-Desk project handoffs
13. reconcile: Read-first recovery assessment for interrupted execute runs
"""

from __future__ import annotations

import argparse
import contextlib
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import json
import math
from pathlib import Path
import sys
import time
from typing import Any, Callable

# Add parent directory to sys.path if invoked directly
_script_dir = Path(__file__).resolve().parent
if str(_script_dir) not in sys.path:
    sys.path.insert(0, str(_script_dir))

from core import (
    atomic_write_json,
    BatchProgressTracker,
    append_action_log_entry,
    append_replies_needed_entry,
    auto_resolve_replies_from_sent,
    backfill_index_signatures,
    build_signature_index,
    check_if_replied,
    classify_email,
    draft_manifest,
    extract_email_address,
    flush_batch_evidence,
    get_single_email_details,
    load_catalogs,
    load_final_index,
    load_sent_index,
    normalize_message_id,
    normalize_signature_text,
    resolve_data_dir,
    resolve_final_index_path,
    run_himalaya,
    save_final_index_atomic,
    sync_sent_items,
    update_evidence_file,
    utc_now_iso,
    verify_in_target_folder,
)
from core.envelope import build_error, build_success, emit_json
from core import himalaya as _himalaya_mod
from core.himalaya import (
    MAX_TRANSPORT_PACING_MS,
    PROFILE_V3,
    TRANSPORT_BLOCKED_REASON,
    HimalayaInvocationError,
    TransportStats,
    collect_v3_envelope_pages,
    complete_scan_inventory,
    decode_v3_envelope_output,
    last_transport_stats,
    profile_of,
    reset_transport_stats,
    resolve_himalaya_profile_or_none,
    transport_stats_session,
)
from core.himalaya_normalize import MAX_V3_PAGES
from core.known_skip import load_envelope_thread_map, thread_map_hit, v3_envelope_skip_entry
from core.progress import abort_active_trackers
from core.scan_source_reuse import ScanSourceContext
from core.sent_handoff import SentHandoffError
from core.batch_contract import validate_execute_contract
from core.telemetry import empty_telemetry
from core.synthesis_handoff import empty_synthesis_handoff
from core.readiness import (
    bind_workspace_account,
    binding_failure_envelope,
    mailbox_readiness_preflight,
)
from core.modes import (
    run_draft_mode as _run_draft_mode,
    run_dossier_apply_mode as _run_dossier_apply_mode,
    run_dossier_handoff_mode as _run_dossier_handoff_mode,
    run_dossier_synthesis_mode as _run_dossier_synthesis_mode,
    run_dossier_mode as _run_dossier_mode,
    run_execute_mode as _run_execute_mode,
    run_inspect_mode as _run_inspect_mode,
    run_pipeline_mode as _run_pipeline_mode,
    run_reconcile_mode as _run_reconcile_mode,
    run_resolve_mode,
    run_search_mode as _run_search_mode,
    run_sync_sent_mode as _run_sync_sent_mode,
    run_verify_mode as _run_verify_mode,
)
from core.modes.sync_sent import failure_envelope as _sync_sent_failure_envelope


# ==============================================================================
# Helper / Envelope Fetching Functions
# ==============================================================================

def _decode_envelope_pages(
    out: Any,
    args: list[str],
    account: str | None,
    timeout: int,
    *,
    max_pages: int = MAX_V3_PAGES,
) -> list[dict[str, Any]]:
    """Decode one v3 listing (live schema object or compatibility array) with bounded paging."""
    entries, next_page = decode_v3_envelope_output(out)
    return collect_v3_envelope_pages(
        entries,
        next_page,
        lambda token: run_himalaya(args + ["--page-token", token], account=account, timeout=timeout),
        max_pages=max_pages,
    )


def get_envelopes_list(folder: str, account: str | None = None, max_size: int = 1000) -> list[dict[str, Any]]:
    """Fetch envelope list from a folder with resilient page sizing."""
    for test_size in [str(max_size), "500", "200", "100", "50"]:
        try:
            args = ["-o", "json", "envelope", "list", "-f", folder, "-s", test_size]
            out = run_himalaya(args, account=account, timeout=30)
            if profile_of(out) == PROFILE_V3:
                envs = _decode_envelope_pages(out, args, account, 30)
                if envs:
                    return envs
                continue
            if "[" in out:
                out = out[out.find("["):]
            envs = json.loads(out)
            if isinstance(envs, list) and envs:
                return envs
        except HimalayaInvocationError as exc:
            if exc.reason_code == TRANSPORT_BLOCKED_REASON:
                raise
            continue
        except Exception:
            continue
    return []


_DEFAULT_RUN_HIMALAYA = run_himalaya
_DEFAULT_BUILD_HIMALAYA_COMMAND = _himalaya_mod.build_himalaya_command


def _is_active_v3_profile() -> bool:
    """Return True only when the real ``run_himalaya`` seam resolves Himalaya v3."""
    if (
        run_himalaya is not _DEFAULT_RUN_HIMALAYA
        or _himalaya_mod.run_himalaya is not _DEFAULT_RUN_HIMALAYA
        or _himalaya_mod.build_himalaya_command is not _DEFAULT_BUILD_HIMALAYA_COMMAND
    ):
        return False
    try:
        profile = resolve_himalaya_profile_or_none()
    except (HimalayaInvocationError, AssertionError):
        return False
    return profile is not None and profile.name == PROFILE_V3


class _ListedEnvelopes(list):
    """List of normalized envelopes carrying the producing CLI profile."""

    def __init__(self, items: list[dict[str, Any]], *, profile: str | None = None) -> None:
        super().__init__(items)
        self.profile = profile


def _listing_profile(envs: Any) -> str | None:
    """Return the producing CLI profile attached to ``envs``, if any."""
    return getattr(envs, "profile", None)


def get_oldest_envelopes(folder: str, count: int, account: str | None = None) -> list[dict[str, Any]]:
    """Fetch the absolute oldest envelopes from a folder reliably using order by date asc."""
    last_error: Exception | None = None
    clean_listing = False
    try:
        args = ["-o", "json", "envelope", "list", "-f", folder, "-s", str(count), "order", "by", "date", "asc"]
        out = run_himalaya(
            args,
            account=account,
            timeout=90,
            max_retries=2,
            purpose="list",
        )
        if profile_of(out) == PROFILE_V3:
            envs = _decode_envelope_pages(out, args, account, 90, max_pages=1)
            return _ListedEnvelopes(envs[:count], profile=PROFILE_V3)
        if "[" in out:
            out = out[out.find("["):]
        envs = json.loads(out)
        if isinstance(envs, list):
            clean_listing = True
            if envs:
                return envs[:count]
    except HimalayaInvocationError as exc:
        if exc.reason_code in (TRANSPORT_BLOCKED_REASON, "himalaya_partial_listing_error"):
            raise
        last_error = exc
    except Exception as exc:
        last_error = exc

    # Fallback to window-based slicing if server-side sort is unavailable
    for test_size in [str(count), str(max(count, 150)), "200", "100"]:
        try:
            args = ["-o", "json", "envelope", "list", "-f", folder, "-s", test_size]
            out = run_himalaya(args, account=account, timeout=180, max_retries=2, purpose="list")
            is_v3_fallback = profile_of(out) == PROFILE_V3
            if is_v3_fallback:
                envs = _decode_envelope_pages(out, args, account, 180, max_pages=1)
                if not envs:
                    return _ListedEnvelopes([], profile=PROFILE_V3)
            else:
                if "[" in out:
                    out = out[out.find("["):]
                envs = json.loads(out)
            if isinstance(envs, list):
                clean_listing = True
                if envs:
                    slice_count = min(count, len(envs))
                    oldest = envs[-slice_count:]
                    oldest.reverse()
                    if is_v3_fallback:
                        return _ListedEnvelopes(oldest, profile=PROFILE_V3)
                    return oldest
        except HimalayaInvocationError as exc:
            if exc.reason_code in (TRANSPORT_BLOCKED_REASON, "himalaya_partial_listing_error"):
                raise
            last_error = exc
            continue
        except Exception as exc:
            last_error = exc
            continue
    if not clean_listing and last_error is not None:
        if isinstance(last_error, HimalayaInvocationError):
            raise last_error
        raise HimalayaInvocationError(
            "himalaya_listing_failed",
            f"Failed to list envelopes in {folder}: {last_error}",
            {"folder": folder},
        )
    return []


def get_oldest_envelope_ids(folder: str, count: int, account: str | None = None) -> list[str]:
    envs = get_oldest_envelopes(folder, count, account=account)
    return [str(e["id"]) for e in envs]


def get_newest_envelopes(folder: str, count: int, account: str | None = None) -> list[dict[str, Any]]:
    """Fetch the newest envelopes from a folder directly (top-down, newest-first)."""
    last_error: Exception | None = None
    clean_listing = False
    try:
        args = ["-o", "json", "envelope", "list", "-f", folder, "-s", str(count)]
        out = run_himalaya(
            args,
            account=account,
            timeout=90,
            max_retries=2,
            purpose="list",
        )
        if profile_of(out) == PROFILE_V3:
            envs = _decode_envelope_pages(out, args, account, 90, max_pages=1)
            return _ListedEnvelopes(envs[:count], profile=PROFILE_V3)
        if "[" in out:
            out = out[out.find("["):]
        envs = json.loads(out)
        if isinstance(envs, list):
            clean_listing = True
            return envs[:count]
    except HimalayaInvocationError as exc:
        if exc.reason_code in (TRANSPORT_BLOCKED_REASON, "himalaya_partial_listing_error"):
            raise
        last_error = exc
    except Exception as exc:
        last_error = exc

    if count > 200:
        for test_size in [str(min(count, 200)), "100"]:
            try:
                args = ["-o", "json", "envelope", "list", "-f", folder, "-s", test_size]
                out = run_himalaya(args, account=account, timeout=180, max_retries=2, purpose="list")
                if profile_of(out) == PROFILE_V3:
                    envs = _decode_envelope_pages(out, args, account, 180, max_pages=1)
                    return _ListedEnvelopes(envs[:count], profile=PROFILE_V3)
                if "[" in out:
                    out = out[out.find("["):]
                envs = json.loads(out)
                if isinstance(envs, list):
                    clean_listing = True
                    return envs[:count]
            except HimalayaInvocationError as exc:
                if exc.reason_code in (TRANSPORT_BLOCKED_REASON, "himalaya_partial_listing_error"):
                    raise
                last_error = exc
                continue
            except Exception as exc:
                last_error = exc
                continue

    if not clean_listing and last_error is not None:
        if isinstance(last_error, HimalayaInvocationError):
            raise last_error
        raise HimalayaInvocationError(
            "himalaya_listing_failed",
            f"Failed to list envelopes in {folder}: {last_error}",
            {"folder": folder},
        )
    return []


def _envelope_date_key(envelope: dict[str, Any]) -> tuple[float, int]:
    """Return a timezone-normalized timestamp and deterministic ID tie-breaker.

    Himalaya emits RFC 5322 dates, which cannot be ordered lexicographically
    (weekday and timezone prefixes vary).  ISO-like dates are accepted as a
    defensive fallback for adapters that serialize dates differently.
    """
    raw_date = str(envelope.get("date") or "").strip()
    try:
        parsed = parsedate_to_datetime(raw_date)
    except (TypeError, ValueError, IndexError, OverflowError):
        try:
            parsed = datetime.fromisoformat(raw_date.replace("Z", "+00:00"))
        except ValueError:
            parsed = None

    if parsed is None:
        timestamp = float("inf")
    else:
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        timestamp = parsed.timestamp()

    try:
        envelope_id = int(str(envelope.get("id", "")))
    except (TypeError, ValueError):
        envelope_id = 0
    return timestamp, envelope_id


def _sort_envelopes_by_date(envelopes: list[dict[str, Any]], order: str) -> list[dict[str, Any]]:
    """Sort valid dates chronologically and keep undated messages last."""
    dated = [envelope for envelope in envelopes if _envelope_date_key(envelope)[0] != float("inf")]
    undated = [envelope for envelope in envelopes if _envelope_date_key(envelope)[0] == float("inf")]
    dated.sort(key=_envelope_date_key, reverse=order == "newest")
    undated.sort(key=_envelope_date_key)
    return dated + undated


def _retry_permission_error(operation: Callable[[], Any], *, attempts: int = 3, initial_delay: float = 0.1) -> Any:
    """Retry transient Windows file locks with bounded exponential backoff."""
    for attempt in range(attempts):
        try:
            return operation()
        except PermissionError:
            if attempt == attempts - 1:
                raise
            time.sleep(initial_delay * (2**attempt))


def _known_mail_fetch_sizes(target_count: int) -> list[int]:
    """Return unique, increasing envelope-list sizes for known-mail skipping.

    Normal batches expand through the documented 2,500-envelope ceiling.  A
    caller requesting more than 2,500 receives one final fetch sized to its
    requested target, rather than a silently truncated batch.
    """
    target = max(target_count, 1)
    ceiling = max(2_500, target)
    first_size = min(max(target * 2, 25), ceiling)
    tiers = (25, 50, 150, 300, 600, 1_200, 2_500)
    inner_tiers = [size for size in tiers if first_size < size < ceiling]
    return sorted({first_size, *inner_tiers, ceiling})


#: Closed scan profiles (Issue #103 P3).  ``balanced`` is the unchanged default.
_SCAN_PROFILES = ("balanced", "known_heavy")


def _validate_scan_profile(scan_profile: str) -> str:
    """Return a supported scan profile or fail before any mailbox access."""
    if scan_profile not in _SCAN_PROFILES:
        raise ValueError(
            "scan_profile must be one of the documented profiles: "
            + ", ".join(_SCAN_PROFILES)
        )
    return scan_profile


def _preview_first_email(
    envelope_id: str,
    folder: str,
    account: str | None,
    preview_lines: int,
    env: dict[str, Any],
    known_items: Any,
    source_context: ScanSourceContext | None,
    preview_read: Callable[..., dict[str, Any]],
    regular_read: Callable[..., dict[str, Any]],
) -> dict[str, Any]:
    """Read one preview first and pay for an inventory export only when needed.

    A known preview returns without any export.  A preview without a usable
    Message-ID returns directly when ``has_attachment is False`` (the regular
    read would repeat the same empty-ID read); otherwise it takes the regular
    export+read path without an export probe.  An unknown preview is completed
    by exactly one export; on identity drift between preview and export nothing
    is merged or bound and the untouched regular export+read path runs for this
    item.  The function never performs a second read on the happy path.
    """
    preview = preview_read(
        envelope_id,
        folder,
        account,
        preview_lines,
        fallback_envelope=env,
        purpose="scan_preview",
    )
    message_id = str(preview.get("message_id") or "")
    if not message_id:
        if env.get("has_attachment") is False:
            # No usable ID and no possible attachment: the regular read would
            # repeat the same empty-ID read, so the preview is the result.
            return preview
        # No usable preview identity (missing header or a failed read without a
        # fallback ID): skip the export probe entirely and take the regular path.
        return regular_read(
            envelope_id,
            folder,
            account,
            preview_lines,
            fallback_envelope=env,
            purpose="scan_preview",
        )
    if message_id in known_items:
        return preview
    eml, drift = complete_scan_inventory(
        preview,
        envelope_id,
        folder,
        account,
        fallback_envelope=env,
        purpose="scan_preview",
    )
    if drift:
        return regular_read(
            envelope_id,
            folder,
            account,
            preview_lines,
            fallback_envelope=env,
            purpose="scan_preview",
        )
    if eml is not None and source_context is not None:
        # P2: the same export feeds the private store, bound to the preview ID;
        # the bind re-checks the EML's own Message-ID and enforces the budget.
        source_context.bind(envelope_id, folder, account, message_id, eml)
    return preview


def get_unprocessed_emails(
    folder: str,
    target_count: int,
    order: str = "oldest",
    date: str | None = None,
    query: str | None = None,
    account: str | None = None,
    data_dir: Path | None = None,
    skip_known: bool = True,
    preview_lines: int = 30,
    tracker: BatchProgressTracker | None = None,
    allow_eml_details: bool = False,
    source_context: ScanSourceContext | None = None,
    scan_profile: str = "balanced",
) -> tuple[list[dict[str, Any]], int]:
    """Fetch target_count unprocessed (or all) emails in oldest/newest order or by date/query reliably.

    Known-envelope skipping is reported as exactly one aggregated progress step per
    scan phase (``skipped N known envelopes``) instead of one step per known
    envelope (OUT-P1, issue #5).  The returned ``known_count`` and every other
    progress-file write are unchanged.

    ``allow_eml_details`` (API default ``False``; the draft passes ``True``) is
    forwarded to the scan reader and applies to both scan loops.

    ``source_context`` (Issue #103 P2, default ``None``) is the private,
    scan-scoped source store.  It captures one export per collected item; the
    export stays unbounded and only the context drops an oversize source, so the
    attachment inventory is unchanged.  An injected ``get_unprocessed_emails``
    must accept this keyword.

    ``scan_profile`` (Issue #103 P3, default ``"balanced"``) selects the scan
    sequence.  Only ``"known_heavy"`` with ``skip_known`` reads a preview first;
    every other caller keeps the unchanged path.
    """
    _validate_scan_profile(scan_profile)
    collected, known_count, skipped_known = _scan_unprocessed_emails(
        folder,
        target_count,
        order=order,
        date=date,
        query=query,
        account=account,
        data_dir=data_dir,
        skip_known=skip_known,
        preview_lines=preview_lines,
        tracker=tracker,
        allow_eml_details=allow_eml_details,
        source_context=source_context,
        scan_profile=scan_profile,
    )
    if tracker and skipped_known:
        tracker.step(f"skipped {skipped_known} known envelopes")
    return collected, known_count


def _envelope_signature_hint(
    signature_index: dict[tuple[str, str], dict[str, Any]],
    env: dict[str, Any],
) -> dict[str, Any] | None:
    """Return the non-authoritative subject/from routing hint for one envelope.

    The hint is informational only: it is never authoritative, may appear in the
    inspect output, never sets ``is_known``/``known_location`` and never causes an
    envelope to be skipped.
    """
    env_subj = normalize_signature_text(env.get("subject"))
    from_info = env.get("from")
    from_addr_str = from_info.get("addr") if isinstance(from_info, dict) else str(from_info or "")
    env_from = extract_email_address(from_addr_str)
    entry = signature_index.get((env_subj, env_from)) or signature_index.get((env_subj, ""))
    if not entry:
        return None
    return {
        "final_folder": entry.get("final_folder") or entry.get("final_label"),
        "message_id": entry.get("message_id"),
    }


def _scan_unprocessed_emails(
    folder: str,
    target_count: int,
    *,
    order: str = "oldest",
    date: str | None = None,
    query: str | None = None,
    account: str | None = None,
    data_dir: Path | None = None,
    skip_known: bool = True,
    preview_lines: int = 30,
    tracker: BatchProgressTracker | None = None,
    allow_eml_details: bool = False,
    source_context: ScanSourceContext | None = None,
    scan_profile: str = "balanced",
) -> tuple[list[dict[str, Any]], int, int]:
    """Collect unprocessed envelopes and return ``(collected, known_count, skipped_known)``.

    Skip authority is the envelope's own normalized Message-ID: an envelope is
    known only when that ID is a key of ``final-location-index.json``
    ``items``.  The subject/from signature index is a non-authoritative routing
    hint that never increments ``known_count``, never sets ``known_location``
    and never triggers a ``continue``; new thread replies that reuse a subject
    therefore stay visible and are fully read.  For those items the result may
    carry a ``signature_hint`` (``final_folder``/``message_id``) that is not
    authoritative, may appear in the inspect output, and is never adopted as an
    index/journal/evidence decision.

    The skipped-known counter is returned instead of logged so the public wrapper
    can emit a single aggregated summary line per scan phase (OUT-P1, issue #5).

    Issue #103 adds one fail-closed accelerator: when ``skip_known`` is on, one
    bounded ``envelope thread -o json`` process per scan supplies a process-local
    ``id -> Message-ID`` map.  A listed envelope is skipped without a read only
    when the map binds the same ``id`` and the identical subject **and** that
    Message-ID is in ``final-location-index.json`` (F1-F5).  A map hit never
    produces ``collected`` data; every miss or mismatch is read individually.

    Issue #103 P3 adds the explicit ``known_heavy`` profile: with ``skip_known``
    on, a map miss reads one preview first.  An index hit skips without any
    export; an unknown item completes the preview with exactly one inventory
    export (no second read) or no export when ``has_attachment is False``.
    ``balanced`` (default) keeps the unchanged sequence.
    """
    dd = data_dir or resolve_data_dir()
    _validate_scan_profile(scan_profile)
    index_data = load_final_index(resolve_final_index_path(data_dir=dd))
    known_items = index_data.get("items", {})
    signature_index = build_signature_index(dd)

    thread_map: dict[str, Any] = {}
    if skip_known and not _is_active_v3_profile():
        if tracker:
            tracker.step("listing_envelope_thread_map")
        thread_map = load_envelope_thread_map(
            folder,
            account=account,
            run_himalaya_fn=run_himalaya,
        )

    collected: list[dict[str, Any]] = []
    known_count = 0
    skipped_known = 0
    inspected_eids: set[str] = set()
    seen_mids: set[str] = set()

    # Issue #103 P1: bind one reader for both scan loops.  The draft passes
    # ``True`` by default; every other caller keeps the unchanged export + read
    # sequence and this API default stays ``False``.
    if allow_eml_details:
        def base_read(*args: Any, **kwargs: Any) -> dict[str, Any]:
            kwargs.setdefault("allow_eml_details", True)
            return get_single_email_details(*args, **kwargs)
    else:
        base_read = get_single_email_details

    # Issue #103 P2: one capture wrapper for both scan loops.  The sink only
    # observes the already-required inventory export; it never adds a start and
    # never changes the read result.  Without a context the reader is unchanged.
    if source_context is None:
        read_details = base_read
    else:
        def read_details(*args: Any, **kwargs: Any) -> dict[str, Any]:
            captured: list[bytes] = []
            kwargs["raw_eml_sink"] = captured.append
            email_res = base_read(*args, **kwargs)
            if (
                captured
                and isinstance(email_res, dict)
                and str(email_res.get("message_id") or "")
            ):
                source_context.bind(
                    email_res.get("envelope_id"),
                    email_res.get("folder") or folder,
                    account,
                    email_res.get("message_id"),
                    captured[0],
                )
            return email_res

    # Issue #103 P3: the known-heavy profile reads one preview first (only with
    # active skip_known); every other combination keeps the unchanged sequence.
    preview_first = scan_profile == "known_heavy" and skip_known
    if preview_first:
        def preview_read(*args: Any, **kwargs: Any) -> dict[str, Any]:
            kwargs["preview_only"] = True
            return base_read(*args, **kwargs)

    # Fast direct path if date or query filter is provided
    if date or query:
        if date and query:
            raise ValueError("date and query filters are mutually exclusive")
        search_arg = f"date {date}" if date else str(query)
        if order == "oldest" and "order by" not in search_arg.lower():
            search_arg = f"{search_arg} order by date asc"
        elif order == "newest" and "order by" not in search_arg.lower():
            search_arg = f"{search_arg} order by date desc"
        if tracker:
            tracker.step(f"listing_envelopes ({search_arg})")
        out = run_himalaya(
            ["-o", "json", "envelope", "list", "-f", folder, "-s", str(max(target_count * 2, 50)), search_arg],
            account=account,
            timeout=45,
            max_retries=2,
            purpose="list",
        )
        is_v3_listing = profile_of(out) == PROFILE_V3
        if is_v3_listing:
            # v3 maps the same composed query to ``envelope search`` with
            # ``date:D``/``--sort``; the live shape is the schema object and the
            # top-level array is the compatibility shape.  Both are normalized
            # before the date/id logic.
            candidate_envs = _decode_envelope_pages(
                out,
                ["-o", "json", "envelope", "list", "-f", folder, "-s", str(max(target_count * 2, 50)), search_arg],
                account,
                45,
            )
        else:
            if "[" in out:
                out = out[out.find("["):]
            if not out.strip().startswith("["):
                raise RuntimeError(f"Himalaya did not return a valid envelope list for '{search_arg}': {out.strip()[:300]}")
            try:
                candidate_envs = json.loads(out)
            except json.JSONDecodeError as exc:
                raise RuntimeError(f"Himalaya returned invalid envelope JSON for '{search_arg}': {exc.msg}") from exc
            if not isinstance(candidate_envs, list):
                raise RuntimeError(f"Himalaya did not return an envelope list for '{search_arg}'")

        candidate_envs = _sort_envelopes_by_date(candidate_envs, order)

        for env in candidate_envs:
            eid = str(env.get("id"))
            if eid in inspected_eids:
                continue
            inspected_eids.add(eid)

            # Issue #103: a fail-closed skip hit (inline under v3, thread-map
            # under v1) may suppress the read, but only with a validated id,
            # subject and a Message-ID already in the final-location index.
            skip_entry = (
                v3_envelope_skip_entry(env)
                if is_v3_listing
                else thread_map_hit(thread_map, env)
            ) if skip_known else None
            if skip_entry is not None and (
                skip_entry.message_id in known_items or skip_entry.message_id in seen_mids
            ):
                if skip_entry.message_id in known_items:
                    known_count += 1
                    skipped_known += 1
                # OUT-P1: the public wrapper emits one aggregated summary per
                # scan; never write one progress step per skipped envelope.
                continue

            # Signature matches are routing hints only.  A physically present
            # envelope may be skipped exclusively by its own Message-ID below;
            # thread replies and same-subject mail stay visible.
            signature_hint = _envelope_signature_hint(signature_index, env)

            if tracker:
                tracker.step("inspecting_email", envelope_id=eid, subject=env.get("subject", ""))
            if preview_first:
                email_res = _preview_first_email(
                    eid,
                    folder,
                    account,
                    preview_lines,
                    env,
                    known_items,
                    source_context,
                    preview_read,
                    read_details,
                )
            else:
                email_res = read_details(eid, folder, account, preview_lines, fallback_envelope=env, purpose="scan_preview")
            mid = email_res.get("message_id")
            norm_mid = normalize_message_id(str(mid)) if mid else ""
            is_known = bool(mid and mid in known_items)

            if is_known:
                known_count += 1
                known_entry = known_items.get(mid) if mid else None
                email_res["is_known"] = True
                email_res["known_location"] = (
                    known_entry.get("final_folder") if isinstance(known_entry, dict) else None
                )
                # Issue #103 P2: a known item is never reused, not even when the
                # caller keeps it in the result for auditability.
                if source_context is not None:
                    source_context.discard(eid, folder, account)
                if skip_known:
                    skipped_known += 1
                    continue
            else:
                if norm_mid:
                    if norm_mid in seen_mids:
                        if source_context is not None:
                            source_context.discard(eid, folder, account)
                        continue
                    seen_mids.add(norm_mid)
                email_res["is_known"] = False
                email_res["known_location"] = None
                if signature_hint:
                    email_res["signature_hint"] = signature_hint

            collected.append(email_res)
            if tracker:
                tracker.advance_item(envelope_id=eid, subject=email_res.get("subject", ""), step_name="inspected")
            time.sleep(0.02)

            if len(collected) >= target_count:
                return collected, known_count, skipped_known

        return collected, known_count, skipped_known

    fetch_sizes = _known_mail_fetch_sizes(target_count) if skip_known else [target_count]

    for f_size in fetch_sizes:
        if tracker:
            tracker.step(f"listing_envelopes (fetch_count={f_size})")
        if order == "newest":
            candidate_envs = get_newest_envelopes(folder, f_size, account=account)
        else:
            candidate_envs = get_oldest_envelopes(folder, f_size, account=account)
        if not candidate_envs:
            return [], 0, 0

        is_v3_listing = _listing_profile(candidate_envs) == PROFILE_V3

        if order not in ("oldest", "newest"):
            candidate_envs.reverse()

        for env in candidate_envs:
            eid = str(env.get("id"))
            if eid in inspected_eids:
                continue
            inspected_eids.add(eid)

            # Issue #103: a fail-closed skip hit (inline under v3, thread-map
            # under v1) may suppress the read, but only with a validated id,
            # subject and a Message-ID already in the final-location index.
            skip_entry = (
                v3_envelope_skip_entry(env)
                if is_v3_listing
                else thread_map_hit(thread_map, env)
            ) if skip_known else None
            if skip_entry is not None and (
                skip_entry.message_id in known_items or skip_entry.message_id in seen_mids
            ):
                if skip_entry.message_id in known_items:
                    known_count += 1
                    skipped_known += 1
                # OUT-P1: the public wrapper emits one aggregated summary per
                # scan; never write one progress step per skipped envelope.
                continue

            # Signature matches are routing hints only.  A physically present
            # envelope may be skipped exclusively by its own Message-ID below;
            # thread replies and same-subject mail stay visible.
            signature_hint = _envelope_signature_hint(signature_index, env)

            if tracker:
                tracker.step("inspecting_email", envelope_id=eid, subject=env.get("subject", ""))
            if preview_first:
                email_res = _preview_first_email(
                    eid,
                    folder,
                    account,
                    preview_lines,
                    env,
                    known_items,
                    source_context,
                    preview_read,
                    read_details,
                )
            else:
                email_res = read_details(eid, folder, account, preview_lines, fallback_envelope=env, purpose="scan_preview")
            mid = email_res.get("message_id")
            norm_mid = normalize_message_id(str(mid)) if mid else ""
            is_known = bool(mid and mid in known_items)

            if is_known:
                known_count += 1
                known_entry = known_items.get(mid) if mid else None
                email_res["is_known"] = True
                email_res["known_location"] = (
                    known_entry.get("final_folder") if isinstance(known_entry, dict) else None
                )
                # Issue #103 P2: a known item is never reused, not even when the
                # caller keeps it in the result for auditability.
                if source_context is not None:
                    source_context.discard(eid, folder, account)
                if skip_known:
                    skipped_known += 1
                    continue
            else:
                if norm_mid:
                    if norm_mid in seen_mids:
                        if source_context is not None:
                            source_context.discard(eid, folder, account)
                        continue
                    seen_mids.add(norm_mid)
                email_res["is_known"] = False
                email_res["known_location"] = None
                if signature_hint:
                    email_res["signature_hint"] = signature_hint

            collected.append(email_res)
            if tracker:
                tracker.advance_item(envelope_id=eid, subject=email_res.get("subject", ""), step_name="inspected")
            time.sleep(0.02)

            if len(collected) >= target_count:
                return collected, known_count, skipped_known

        if len(collected) >= target_count or len(candidate_envs) < f_size:
            return collected, known_count, skipped_known

    return collected, known_count, skipped_known


# ==============================================================================
# Inspect Mode
# ==============================================================================

def _bind_mailbox_mode(
    mode: str,
    account: str | None,
    data_dir: Path | None,
) -> tuple[Path, dict[str, Any] | None, dict[str, Any] | None]:
    """Bind every mailbox-facing facade to the sole workspace account source."""
    dd = data_dir or resolve_data_dir()
    binding = bind_workspace_account(dd, requested_account=account)
    if binding["ok"]:
        return dd, binding, None
    return dd, None, {
        "ok": False,
        "mode": mode,
        "message": "Workspace backend binding failed before mailbox access.",
        "results": [],
        "backend_binding": binding_failure_envelope(binding),
    }


def _transport_start_budget(config: dict[str, Any]) -> int | None:
    """Return the explicit per-run process-start budget, if configured.

    ``None`` keeps the documented default of
    :data:`core.himalaya.DEFAULT_TRANSPORT_START_BUDGET`; an explicit manifest
    value must be a positive integer and is validated before any mailbox read.
    """
    raw = config.get("transport_start_budget")
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 1:
        raise ValueError("transport_start_budget must be a positive integer")
    return raw


def _transport_pacing_ms(config: dict[str, Any]) -> int:
    """Return the explicit pacing between real reading starts (default ``0``).

    Issue #103 P5: a non-negative integer; validated before any mailbox access.
    """
    raw = config.get("transport_pacing_ms")
    if raw is None:
        return 0
    if (
        isinstance(raw, bool)
        or not isinstance(raw, int)
        or raw < 0
        or raw > MAX_TRANSPORT_PACING_MS
    ):
        raise ValueError(
            "transport_pacing_ms must be an integer between 0 and "
            f"{MAX_TRANSPORT_PACING_MS}"
        )
    return raw


def _transport_transient_backoff_s(config: dict[str, Any]) -> float:
    """Return the first transient retry backoff (default ``2.0`` seconds).

    Issue #103 P5: a positive number; validated before any mailbox access.
    """
    raw = config.get("transport_transient_backoff_s")
    if raw is None:
        return 2.0
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise ValueError("transport_transient_backoff_s must be a positive finite number")
    try:
        numeric = float(raw)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(
            "transport_transient_backoff_s must be a positive finite number"
        ) from None
    if not math.isfinite(numeric) or numeric <= 0:
        raise ValueError("transport_transient_backoff_s must be a positive finite number")
    return numeric


def _transport_session(config: dict[str, Any]):
    """Open the one session with the configured budget, pacing and backoff."""
    return transport_stats_session(
        start_budget=_transport_start_budget(config),
        pacing_ms=_transport_pacing_ms(config),
        transient_backoff_s=_transport_transient_backoff_s(config),
    )


def _ensure_transport_not_blocked(stats: TransportStats) -> None:
    """Fail closed even when a swallowed error reached the F6 threshold.

    The transport session is scoped to the three mailbox-scanning modes.  This
    postcondition turns a silently ignored blocked flag into the same
    structured abort instead of returning a partial or empty success.
    """
    stats.raise_if_blocked("batch_mode")


def run_inspect_mode(
    config: dict[str, Any],
    account: str | None = None,
    data_dir: Path | None = None,
) -> dict[str, Any]:
    """Compatibility facade for the extracted inspect-mode handler.

    Dependencies are resolved at call time so existing runner-level patches stay
    effective during the incremental modularization.
    """
    dd = data_dir or resolve_data_dir()
    with _transport_session(config) as stats:
        dd, binding, failure = _bind_mailbox_mode("inspect", account, dd)
        if failure is not None:
            result = failure
        else:
            result = _run_inspect_mode(
                config,
                account=binding["account"],
                data_dir=dd,
                dependencies={
                    "atomic_write_json": atomic_write_json,
                    "draft_manifest": draft_manifest,
                    "get_oldest_envelopes": get_oldest_envelopes,
                    "get_single_email_details": get_single_email_details,
                    "get_unprocessed_emails": get_unprocessed_emails,
                    "load_final_index": load_final_index,
                    "resolve_data_dir": resolve_data_dir,
                    "resolve_final_index_path": resolve_final_index_path,
                    "run_himalaya": run_himalaya,
                    "sleep": time.sleep,
                },
            )
    _ensure_transport_not_blocked(stats)
    result.setdefault("transport_stats", stats.snapshot())
    return result


# ==============================================================================
# Draft Mode
# ==============================================================================

def run_draft_mode(
    config: dict[str, Any],
    account: str | None = None,
    data_dir: Path | None = None,
) -> dict[str, Any]:
    """Compatibility facade for the extracted draft-mode handler."""
    dd = data_dir or resolve_data_dir()
    with _transport_session(config) as stats:
        dd, binding, failure = _bind_mailbox_mode("draft", account, dd)
        if failure is not None:
            result = failure
        else:
            result = _run_draft_mode(
                config,
                account=binding["account"],
                data_dir=dd,
                dependencies={
                    "BatchProgressTracker": BatchProgressTracker,
                    "atomic_write_json": atomic_write_json,
                    "draft_manifest": draft_manifest,
                    "get_unprocessed_emails": get_unprocessed_emails,
                    "get_single_email_details": get_single_email_details,
                    "load_final_index": load_final_index,
                    "load_sent_index": load_sent_index,
                    "normalize_message_id": normalize_message_id,
                    "resolve_data_dir": resolve_data_dir,
                    "resolve_final_index_path": resolve_final_index_path,
                },
            )
    _ensure_transport_not_blocked(stats)
    result.setdefault("transport_stats", stats.snapshot())
    return result


def run_dossier_mode(
    config: dict[str, Any],
    account: str | None = None,
    data_dir: Path | None = None,
) -> dict[str, Any]:
    """Compatibility facade for the mailbox-read-only dossier-mode handler."""
    return _run_dossier_mode(
        config,
        account=account,
        data_dir=data_dir,
        dependencies={
            "atomic_write_json": atomic_write_json,
            "load_catalogs": load_catalogs,
        },
    )


def run_dossier_apply_mode(
    config: dict[str, Any],
    account: str | None = None,
    data_dir: Path | None = None,
    index_path: Path | None = None,
) -> dict[str, Any]:
    """Compatibility facade for the reviewed dossier execution handler."""
    return _run_dossier_apply_mode(
        config,
        account=account,
        data_dir=data_dir,
        index_path=index_path,
        dependencies={
            "load_catalogs": load_catalogs,
            "normalize_message_id": normalize_message_id,
            "resolve_data_dir": resolve_data_dir,
            "run_execute_mode": run_execute_mode,
            "run_verify_mode": run_verify_mode,
        },
    )


def run_dossier_synthesis_mode(
    config: dict[str, Any],
    account: str | None = None,
    data_dir: Path | None = None,
) -> dict[str, Any]:
    """Compatibility facade for the source-bound dossier synthesis work-order."""
    return _run_dossier_synthesis_mode(
        config,
        account=account,
        data_dir=data_dir,
        dependencies={
            "atomic_write_json": atomic_write_json,
            "load_catalogs": load_catalogs,
            "normalize_message_id": normalize_message_id,
            "resolve_data_dir": resolve_data_dir,
        },
    )


def run_dossier_handoff_mode(
    config: dict[str, Any],
    account: str | None = None,
    data_dir: Path | None = None,
) -> dict[str, Any]:
    """Compatibility facade for review-only downstream dossier handoffs."""
    return _run_dossier_handoff_mode(
        config,
        account=account,
        data_dir=data_dir,
        dependencies={
            "atomic_write_json": atomic_write_json,
            "load_catalogs": load_catalogs,
            "normalize_message_id": normalize_message_id,
            "resolve_data_dir": resolve_data_dir,
        },
    )


# ==============================================================================
# Sync Sent Mode
# ==============================================================================

def run_sync_sent_mode(
    config: dict[str, Any],
    account: str | None = None,
    data_dir: Path | None = None,
) -> dict[str, Any]:
    """Compatibility facade for the extracted sent-items synchronization handler."""
    dd, binding, failure = _bind_mailbox_mode("sync_sent", account, data_dir)
    if failure is not None:
        # Binding/readiness refusals keep the complete sync result shape: nothing
        # was read or synced, and the refusal carries reason_code + handoff state.
        raw_folder = config.get("folder", "Sent Items")
        binding_failure = failure["backend_binding"]
        result = _sync_sent_failure_envelope(
            dd,
            raw_folder if isinstance(raw_folder, str) else "Sent Items",
            str(
                binding_failure.get("message")
                or failure.get("message")
                or "Workspace backend binding failed before mailbox access."
            ),
            "backend_binding",
            details={"error_type": "WorkspaceConfiguration", "invalid_field": "account"},
        )
        result["backend_binding"] = binding_failure
        return result
    return _run_sync_sent_mode(
        config,
        account=binding["account"],
        data_dir=dd,
        dependencies={
            "resolve_data_dir": resolve_data_dir,
            "sync_sent_items": sync_sent_items,
        },
    )


# ==============================================================================
# Execute Mode
# ==============================================================================

def run_execute_mode(
    config: dict[str, Any],
    account: str | None = None,
    data_dir: Path | None = None,
    index_path: Path | None = None,
) -> dict[str, Any]:
    """Compatibility facade for the extracted coupled execute-mode handler."""
    contract = validate_execute_contract(config, effective_account=config.get("account"))
    if not contract["ok"]:
        return {
            "ok": False, "mode": "execute", "message": contract["message"],
            "total_processed": 0, "all_succeeded": False, "results": [],
            "telemetry": empty_telemetry(), "synthesis_handoff": empty_synthesis_handoff(),
            "contract_gate": contract,
        }
    dd, binding, failure = _bind_mailbox_mode("execute", account, data_dir)
    if failure is not None:
        return _readiness_stop("execute", failure["backend_binding"])
    # Reject absent/invalid approval before transport readiness or handler side effects.
    contract = validate_execute_contract(config, effective_account=binding["account"])
    if not contract["ok"]:
        return {
            "ok": False, "mode": "execute", "message": contract["message"],
            "total_processed": 0, "all_succeeded": False, "results": [],
            "telemetry": empty_telemetry(), "synthesis_handoff": empty_synthesis_handoff(),
            "contract_gate": contract,
        }
    source_folder = _execute_source_folder(config)
    if source_folder is None:
        return _readiness_stop(
            "execute",
            build_error(
                "mailbox_readiness",
                "Execute readiness requires one reviewed source folder.",
                {},
                error_type="InvalidFolder",
                error_details={"reason_code": "invalid_source_folder"},
            ),
        )
    readiness = mailbox_readiness_preflight(
        binding, folder=source_folder, run_himalaya_fn=run_himalaya,
    )
    if not readiness["success"]:
        return _readiness_stop("execute", readiness)
    result = _run_execute_mode(
        config,
        account=binding["account"],
        data_dir=dd,
        index_path=index_path,
        dependencies={
            "BatchProgressTracker": BatchProgressTracker,
            "append_action_log_entry": append_action_log_entry,
            "append_replies_needed_entry": append_replies_needed_entry,
            "auto_resolve_replies_from_sent": auto_resolve_replies_from_sent,
            "flush_batch_evidence": flush_batch_evidence,
            "load_final_index": load_final_index,
            "normalize_message_id": normalize_message_id,
            "resolve_data_dir": resolve_data_dir,
            "resolve_final_index_path": resolve_final_index_path,
            "run_himalaya": run_himalaya,
            "save_final_index_atomic": save_final_index_atomic,
            "sleep": time.sleep,
            "utc_now_iso": utc_now_iso,
            "verify_in_target_folder": verify_in_target_folder,
        },
    )
    result["readiness_preflight"] = readiness
    return result


# ==============================================================================
# Verify Mode
# ==============================================================================

def run_verify_mode(
    config: dict[str, Any],
    account: str | None = None,
    data_dir: Path | None = None,
    index_path: Path | None = None,
) -> dict[str, Any]:
    """Compatibility facade for the extracted consistency-verification handler."""
    dd, binding, failure = _bind_mailbox_mode("verify", account, data_dir)
    if failure is not None:
        return failure
    return _run_verify_mode(
        config,
        account=binding["account"],
        data_dir=dd,
        index_path=index_path,
        dependencies={
            "atomic_write_json": atomic_write_json,
            "load_final_index": load_final_index,
            "normalize_message_id": normalize_message_id,
            "resolve_data_dir": resolve_data_dir,
            "resolve_final_index_path": resolve_final_index_path,
            "verify_in_target_folder": verify_in_target_folder,
        },
    )


# ==============================================================================
# Pipeline Mode (Review-required preparation)
# ==============================================================================

def run_pipeline_mode(
    config: dict[str, Any],
    account: str | None = None,
    data_dir: Path | None = None,
    index_path: Path | None = None,
) -> dict[str, Any]:
    """Workspace-bound facade for read-only pipeline preparation."""
    dd = data_dir or resolve_data_dir()
    folder = config.get("folder", "INBOX")
    with _transport_session(config) as stats:
        dd, binding, failure = _bind_mailbox_mode("pipeline", account, dd)
        if failure is not None:
            result = _readiness_stop("pipeline", failure["backend_binding"])
        else:
            readiness = mailbox_readiness_preflight(binding, folder=folder, run_himalaya_fn=run_himalaya)
            if not readiness["success"]:
                result = _readiness_stop("pipeline", readiness)
            else:
                result = _run_pipeline_mode(
                    config,
                    account=binding["account"],
                    data_dir=dd,
                    index_path=index_path,
                    dependencies={
                        "draft_manifest": draft_manifest,
                        "get_unprocessed_emails": get_unprocessed_emails,
                        "get_single_email_details": get_single_email_details,
                        "load_sent_index": load_sent_index,
                        "resolve_data_dir": resolve_data_dir,
                    },
                )
                result["readiness_preflight"] = readiness
    _ensure_transport_not_blocked(stats)
    result.setdefault("transport_stats", stats.snapshot())
    return result


def run_search_mode(
    config: dict[str, Any],
    account: str | None = None,
    data_dir: Path | None = None,
) -> dict[str, Any]:
    """Workspace-bound facade for the otherwise read-only mailbox search."""
    dd, binding, failure = _bind_mailbox_mode("search", account, data_dir)
    if failure is not None:
        return failure
    return _run_search_mode(config, account=binding["account"], data_dir=dd)


def run_reconcile_mode(
    config: dict[str, Any],
    account: str | None = None,
    data_dir: Path | None = None,
    index_path: Path | None = None,
) -> dict[str, Any]:
    """First-class, default read-only interruption recovery report."""
    dd = data_dir or resolve_data_dir()
    # A purely local report is intentionally possible without a mailbox binding.
    if not bool(config.get("check_folders", True)):
        return _run_reconcile_mode(config, account=None, data_dir=dd, index_path=index_path)
    dd, binding, failure = _bind_mailbox_mode("reconcile", account, dd)
    if failure is not None:
        return _readiness_stop("reconcile", failure["backend_binding"])
    readiness = mailbox_readiness_preflight(binding, folder=str(config.get("folder", "INBOX")), run_himalaya_fn=run_himalaya)
    if not readiness["success"]:
        return _readiness_stop("reconcile", readiness)
    result = _run_reconcile_mode(config, account=binding["account"], data_dir=dd, index_path=index_path)
    result["readiness_preflight"] = readiness
    return result


def _execute_source_folder(config: dict[str, Any]) -> str | None:
    """Return the one source folder whose minimal read protects an execute run."""
    declared = config.get("source_folder")
    if isinstance(declared, str) and declared.strip():
        return declared
    items = config.get("items")
    if not isinstance(items, list):
        return None
    folders = {
        item.get("source_folder", "INBOX")
        for item in items
        if isinstance(item, dict) and isinstance(item.get("source_folder", "INBOX"), str)
        and item.get("source_folder", "INBOX").strip()
    }
    return next(iter(folders)) if len(folders) == 1 else None


# ==============================================================================
# Main Entry Point
# ==============================================================================

CANONICAL_ACTION = "batch_runner"
MODE_ALIASES = {
    "inspect": "inspect",
    "fetch": "inspect",
    "draft": "draft",
    "propose": "draft",
    "dossier": "dossier",
    "dossier_apply": "dossier_apply",
    "dossier_synthesis": "dossier_synthesis",
    "dossier_handoff": "dossier_handoff",
    "sync_sent": "sync_sent",
    "sync-sent": "sync_sent",
    "sent": "sync_sent",
    "pipeline": "pipeline",
    "auto": "pipeline",
    "execute": "execute",
    "process": "execute",
    "verify": "verify",
    "validate": "verify",
    "check": "verify",
    "search": "search",
    "locate": "search",
    "find": "search",
    "resolve": "resolve",
    "archive": "resolve",
    "reconcile": "reconcile",
    "recover": "reconcile",
}
class ArgumentParseError(ValueError):
    """An argparse failure that can be reported through the JSON contract."""


class EnvelopeArgumentParser(argparse.ArgumentParser):
    """Keep argparse diagnostics off stdout so it remains machine-readable."""

    def error(self, message: str) -> None:
        self.print_usage(sys.stderr)
        sys.stderr.write(f"{self.prog}: error: {message}\n")
        raise ArgumentParseError(message)


def _legacy_result_data(result: dict[str, Any], operation: str) -> dict[str, Any]:
    """Move legacy runner result fields below the canonical envelope boundary.

    ``mode`` and ``ok`` stay under ``data`` so a persisted success envelope
    remains usable as standalone execute provenance for the verify reader.
    """
    data = {key: value for key, value in result.items() if key != "message"}
    data["operation"] = operation
    return data


def _is_partial_failure(result: dict[str, Any]) -> bool:
    """Recognize mixed item outcomes, including verify and pipeline summaries."""
    execute_summary = result.get("execute_summary")
    verify_summary = result.get("verify_summary")
    # A fully completed execute stage may already have routed and persisted
    # mutations.  If its follow-up verification stage then fails wholesale,
    # the pipeline is still only partially complete even without mixed lists.
    if (
        isinstance(execute_summary, dict)
        and execute_summary.get("ok") is True
        and isinstance(verify_summary, dict)
        and verify_summary.get("ok") is False
    ):
        return True

    results = result.get("results")
    if isinstance(results, list):
        outcomes = [
            entry[key]
            for entry in results
            if isinstance(entry, dict)
            for key in ("success", "resolved", "consistent")
            if isinstance(entry.get(key), bool)
        ]
        if any(outcome is True for outcome in outcomes) and any(outcome is False for outcome in outcomes):
            return True

    return any(
        isinstance(summary, dict) and _is_partial_failure(summary)
        for summary in (execute_summary, verify_summary)
    )


def _readiness_stop(mode: str, readiness: dict[str, Any]) -> dict[str, Any]:
    """Return a no-side-effect mode result after a failed H3 readiness gate."""
    return {
        "ok": False,
        "mode": mode,
        "message": "Mailbox readiness failed before any batch mutation.",
        "all_succeeded": False,
        "total_processed": 0,
        "executed_count": 0,
        "verified_count": 0,
        "results": [],
        "readiness_preflight": readiness,
    }


def _item_succeeded(entry: dict[str, Any]) -> bool:
    """Report whether one result row carries at least one true outcome flag."""
    return any(entry.get(key) is True for key in ("success", "resolved", "consistent"))


def _item_identifier(entry: dict[str, Any]) -> str | None:
    """Return the canonical envelope/message id of a result row, if it carries one."""
    for key in ("envelope_id", "message_id", "id"):
        value = entry.get(key)
        if value not in (None, ""):
            return str(value)
    return None


def _compact_partial_results(data: dict[str, Any]) -> dict[str, Any]:
    """Keep only failed rows on a PartialFailure envelope and summarize the rest.

    A partial failure is echoed back into the caller's context by shells and
    harnesses, so the full result list must not travel with it (OUT-P1, issue #6).
    The recovery journal keeps the complete record; the envelope needs only the
    failed rows plus the count and ids of the succeeded ones.  Rows without a
    recognized outcome flag are treated as failed and kept, never silently dropped.
    """
    results = data.get("results")
    if not isinstance(results, list):
        return data
    successful = [
        entry for entry in results if isinstance(entry, dict) and _item_succeeded(entry)
    ]
    compacted = dict(data)
    compacted["results"] = [
        entry
        for entry in results
        if not (isinstance(entry, dict) and _item_succeeded(entry))
    ]
    compacted["succeeded_count"] = len(successful)
    compacted["succeeded_envelope_ids"] = [
        identifier
        for identifier in (_item_identifier(entry) for entry in successful)
        if identifier is not None
    ]
    return compacted


def _result_envelope(result: dict[str, Any], operation: str) -> dict[str, Any]:
    """Translate a legacy in-process result into the OI-10 CLI envelope."""
    data = _legacy_result_data(result, operation)
    if bool(result.get("ok")):
        return build_success(
            CANONICAL_ACTION,
            result.get("message") or f"Batch runner {operation} completed.",
            data,
        )

    # Issue #62: a quarantine stop is not a generic failure and must stay
    # visibly distinct in the envelope (CLI exit code follows success=false).
    if result.get("status") == "quarantined":
        return build_error(
            CANONICAL_ACTION,
            result.get("message")
            or "Injection-barrier quarantine requires human review before execution.",
            data,
            error_type="InjectionQuarantine",
            state="Quarantined",
        )

    partial = _is_partial_failure(result)
    state = "PartialFailure" if partial else "Failed"
    if partial:
        data = _compact_partial_results(data)
    message = result.get("message") or (
        f"Batch runner {operation} completed with partial failures."
        if partial
        else f"Batch runner {operation} failed."
    )
    return build_error(
        CANONICAL_ACTION,
        message,
        data,
        error_type="PartialFailure" if partial else "OperationFailed",
        state=state,
    )


def _emit(envelope: dict[str, Any]) -> bool:
    """Emit exactly one canonical envelope, including serialization failures."""
    try:
        emit_json(envelope)
        return True
    except Exception as exc:  # noqa: BLE001 - final CLI boundary must stay JSON-only
        try:
            emit_json(
                build_error(
                    CANONICAL_ACTION,
                    "Unable to serialize batch runner result.",
                    error_type="SerializationError",
                    error_details={"exception_type": type(exc).__name__},
                )
            )
        except Exception:  # noqa: BLE001 - stdout may be unavailable, but never emit a non-envelope
            pass
        return False


def _serialization_error_envelope(exc: Exception, operation: str) -> dict[str, Any]:
    """Build the recoverable error used before any success-only cleanup."""
    return build_error(
        CANONICAL_ACTION,
        "Unable to serialize batch runner result.",
        {"operation": operation},
        error_type="SerializationError",
        error_details={"exception_type": type(exc).__name__},
    )


def _is_json_serializable(envelope: dict[str, Any]) -> tuple[bool, Exception | None]:
    """Preflight stdout serialization before deleting a successful manifest."""
    try:
        json.dumps(envelope, ensure_ascii=False)
    except (TypeError, ValueError) as exc:
        return False, exc
    return True, None


def _failure_envelope(
    message: object,
    *,
    error_type: str,
    operation: str = "argument_parse",
    state: str = "Failed",
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return build_error(
        CANONICAL_ACTION,
        message,
        {"operation": operation},
        error_type=error_type,
        error_details=details,
        state=state,
    )


def _build_parser() -> EnvelopeArgumentParser:
    parser = EnvelopeArgumentParser(
        add_help=False,
        description="Unified batch runner for mail-desk (inspect, draft, dossier, dossier_apply, dossier_synthesis, execute, verify, pipeline, search, resolve).",
    )
    parser.add_argument("-h", "--help", action="store_true", help="Show JSON-compatible CLI help metadata")
    parser.add_argument("--input", "-i", help="Path to input JSON file in data/")
    parser.add_argument("--stdin", action="store_true", help="Read JSON configuration from stdin")
    parser.add_argument("--account", "-a", help="Himalaya account override")
    parser.add_argument("--data-dir", help="Override path to data/mail-desk/")
    parser.add_argument("--index", help="Override path to final-location-index.json")
    parser.add_argument("--keep-input", action="store_true", help="Do not delete input file on success")

    # CLI Direct Modes
    parser.add_argument("--pipeline", "-p", type=int, nargs="?", const=20, help="Prepare pending review draft for N items; never execute")
    parser.add_argument("--draft", "-d", type=int, nargs="?", const=20, help="Inspect N items and draft batch-manifest.json")
    parser.add_argument("--inspect", nargs="?", const=20, type=int, help="Inspect N emails")
    parser.add_argument("--dossier", metavar="PROJECT_ID", help="Prepare a mailbox-read-only project dossier inspection handoff")
    parser.add_argument("--max-count", type=int, help="Maximum dossier matches (1-50; default: 50)")
    parser.add_argument("--sync-sent", nargs="?", const=150, type=int, help="Fetch and index N recent Sent Items")
    parser.add_argument("--resolve", "-r", action="store_true", help="Auto-audit and resolve replies-needed cases against Sent Items")
    parser.add_argument("--verify", action="store_true", help="Consistency check across final index, action log, evidence, and folders")
    parser.add_argument("--batch-file", default=None, help="With --verify: explicit execute envelope or manifest file to verify")
    parser.add_argument("--reconcile", action="store_true", help="Read-only recovery report for the latest interrupted execute run")
    parser.add_argument(
        "--apply",
        dest="apply_repairs",
        action="store_true",
        help="With --reconcile: apply verified local repairs (explicit CLI approval; never mutates the mailbox)",
    )
    parser.add_argument(
        "--approved-by",
        dest="approved_by",
        default=None,
        help="Reviewer identity recorded in the --apply recovery approval receipt (default: cli-operator)",
    )
    parser.add_argument("--order", choices=["oldest", "newest"], default="oldest", help="Processing order (default: oldest)")
    parser.add_argument("--folder", "-f", default="INBOX", help="Target mailbox folder (default: INBOX)")
    parser.add_argument("--skip-known", action="store_true", default=True, help="Skip already processed emails")
    parser.add_argument("--no-skip-known", dest="skip_known", action="store_false", help="Do not skip known emails")
    parser.add_argument(
        "--transport-start-budget",
        type=int,
        default=None,
        help="Explicit Himalaya process-start budget per run (default: 10000)",
    )
    parser.add_argument(
        "--transport-pacing-ms",
        type=int,
        default=None,
        help="Minimum gap in milliseconds between real reading Himalaya starts (default: 0)",
    )
    parser.add_argument(
        "--transport-transient-backoff-s",
        type=float,
        default=None,
        help="First transient Himalaya retry backoff in seconds (default: 2.0)",
    )
    filters = parser.add_mutually_exclusive_group()
    filters.add_argument("--query", "-q", help="Search query filter for envelopes (e.g. 'after 2026-05-01')")
    filters.add_argument("--date", help="Exact date filter for envelopes (YYYY-MM-DD)")
    parser.add_argument("--min-confidence", choices=["high", "medium", "low"], default="high", help="Legacy pipeline option; all candidates require review")
    parser.add_argument("--expected-count", type=int, help="Required selected count for --draft review manifest (defaults to N)")
    parser.add_argument("--allow-fewer", action="store_true", help="Permit fewer reviewed candidates than --expected-count for --draft")
    evaluation = parser.add_mutually_exclusive_group()
    evaluation.add_argument(
        "--evaluate-attachments",
        dest="evaluate_attachments",
        action="store_true",
        default=None,
        help="Evaluate policy-allowed attachments for --draft/--inspect (draft default: on)",
    )
    evaluation.add_argument(
        "--no-evaluate-attachments",
        dest="evaluate_attachments",
        action="store_false",
        default=None,
        help="Disable attachment evaluation for --draft/--inspect",
    )
    parser.add_argument(
        "--workspace-lease-id",
        dest="workspace_lease_id",
        default=None,
        help="Optional agent-session lease delegation for attachment evaluation (FR-23/MD-L1)",
    )
    parser.add_argument(
        "--workspace-conversation-id",
        dest="workspace_conversation_id",
        default=None,
        help="Optional agent-session conversation id for the delegated workspace lease (FR-23/MD-L1)",
    )
    return parser


def _with_transport_pacing(
    cfg: dict[str, Any],
    pacing_ms: int | None,
    backoff_s: float | None,
) -> dict[str, Any]:
    """Copy the explicit CLI pacing/backoff values into a direct-mode config."""
    if pacing_ms is not None:
        cfg["transport_pacing_ms"] = pacing_ms
    if backoff_s is not None:
        cfg["transport_transient_backoff_s"] = backoff_s
    return cfg


def _direct_mode_config(args: argparse.Namespace, data_dir: Path) -> dict[str, Any] | None:
    lease_id = getattr(args, "workspace_lease_id", None)
    conversation_id = getattr(args, "workspace_conversation_id", None)
    transport_start_budget = getattr(args, "transport_start_budget", None)
    transport_pacing_ms = getattr(args, "transport_pacing_ms", None)
    transport_transient_backoff_s = getattr(args, "transport_transient_backoff_s", None)
    if (lease_id is not None or conversation_id is not None) and args.draft is None and args.inspect is None:
        raise ArgumentParseError(
            "--workspace-lease-id/--workspace-conversation-id are valid only with --draft or --inspect"
        )
    non_pacing_direct_mode = any(
        (
            args.reconcile,
            getattr(args, "verify", False),
            args.dossier is not None,
            args.sync_sent is not None,
            args.resolve,
        )
    )
    if transport_start_budget is not None and transport_start_budget < 1:
        raise ArgumentParseError("--transport-start-budget must be a positive integer")
    if transport_start_budget is not None and non_pacing_direct_mode:
        raise ArgumentParseError(
            "--transport-start-budget is valid only with --inspect, --draft, --pipeline, or manifest execute"
        )
    if transport_pacing_ms is not None and (
        transport_pacing_ms < 0 or transport_pacing_ms > MAX_TRANSPORT_PACING_MS
    ):
        raise ArgumentParseError(
            "--transport-pacing-ms must be an integer between 0 and "
            f"{MAX_TRANSPORT_PACING_MS}"
        )
    if transport_transient_backoff_s is not None:
        if isinstance(transport_transient_backoff_s, bool) or not isinstance(
            transport_transient_backoff_s, (int, float)
        ):
            raise ArgumentParseError(
                "--transport-transient-backoff-s must be a positive finite number"
            )
        try:
            numeric_backoff = float(transport_transient_backoff_s)
        except (TypeError, ValueError, OverflowError):
            raise ArgumentParseError(
                "--transport-transient-backoff-s must be a positive finite number"
            ) from None
        if not math.isfinite(numeric_backoff) or numeric_backoff <= 0:
            raise ArgumentParseError(
                "--transport-transient-backoff-s must be a positive finite number"
            )
        transport_transient_backoff_s = numeric_backoff
    if (transport_pacing_ms is not None or transport_transient_backoff_s is not None) and non_pacing_direct_mode:
        raise ArgumentParseError(
            "--transport-pacing-ms/--transport-transient-backoff-s are valid only with "
            "--inspect, --draft, --pipeline, or manifest execute"
        )
    if (args.expected_count is not None or args.allow_fewer) and args.draft is None:
        raise ArgumentParseError("--expected-count/--allow-fewer require --draft")
    if args.evaluate_attachments is not None and args.draft is None and args.inspect is None:
        raise ArgumentParseError(
            "--evaluate-attachments/--no-evaluate-attachments are valid only with --draft or --inspect"
        )
    apply_repairs = bool(getattr(args, "apply_repairs", False))
    approved_by = getattr(args, "approved_by", None)
    if apply_repairs and not args.reconcile:
        raise ArgumentParseError("--apply requires --reconcile")
    if approved_by is not None and not apply_repairs:
        raise ArgumentParseError("--approved-by requires --apply")
    if getattr(args, "batch_file", None) is not None and not getattr(args, "verify", False):
        raise ArgumentParseError("--batch-file requires --verify")
    if getattr(args, "verify", False):
        if any((args.pipeline is not None, args.draft is not None, args.inspect is not None, args.dossier is not None, args.sync_sent is not None, args.resolve, args.reconcile)):
            raise ArgumentParseError("--verify cannot be combined with another direct mode")
        verify_cfg: dict[str, Any] = {"mode": "verify", "check_folders": True, "require_targets": True}
        batch_file = getattr(args, "batch_file", None)
        if batch_file is not None:
            verify_cfg["batch_file"] = str(Path(batch_file).expanduser())
        else:
            workspace_root = data_dir.parent.parent
            run_dir = workspace_root / "tmp" / "mail-batch"
            discovered: Path | None = None
            if run_dir.is_dir():
                envelopes = sorted(run_dir.glob("execute-*-envelope.json"), key=lambda p: p.name, reverse=True)
                if envelopes:
                    discovered = envelopes[0]
            if discovered is None and (data_dir / "archive").is_dir():
                archived = sorted((data_dir / "archive").rglob("batch-manifest-*.json"), key=lambda p: p.name, reverse=True)
                if archived:
                    discovered = archived[0]
            if discovered is None and (data_dir / "batch-manifest.json").is_file():
                discovered = data_dir / "batch-manifest.json"
            if discovered is not None:
                verify_cfg["batch_file"] = str(discovered)
        return verify_cfg
    if args.reconcile and any((args.pipeline is not None, args.draft is not None, args.inspect is not None, args.dossier is not None, args.sync_sent is not None, args.resolve)):
        raise ArgumentParseError("--reconcile cannot be combined with another direct mode")
    if args.dossier is not None:
        if args.query or args.date:
            raise ArgumentParseError("--dossier derives its query from the project catalog; --query/--date are not allowed")
        if any((args.pipeline is not None, args.draft is not None, args.inspect is not None, args.sync_sent is not None, args.resolve, args.reconcile)):
            raise ArgumentParseError("--dossier cannot be combined with another direct mode")
        return {
            "mode": "dossier",
            "project": args.dossier,
            "source_folder": args.folder,
            "max_count": args.max_count,
            "auto_query_from_catalog": True,
            "delete_input_on_success": False,
        }
    if args.max_count is not None:
        raise ArgumentParseError("--max-count requires --dossier")
    if args.pipeline is not None:
        cfg = {
            "mode": "pipeline",
            "count": args.pipeline,
            "order": args.order,
            "folder": args.folder,
            "skip_known": args.skip_known,
            "min_confidence": args.min_confidence,
            "verify": True,
        }
        if args.query:
            cfg["query"] = args.query
        if args.date:
            cfg["date"] = args.date
        if transport_start_budget is not None:
            cfg["transport_start_budget"] = transport_start_budget
        return _with_transport_pacing(
            cfg, transport_pacing_ms, transport_transient_backoff_s
        )
    if args.sync_sent is not None:
        return {"mode": "sync_sent", "count": args.sync_sent, "folder": "Sent Items"}
    if args.resolve:
        return {"mode": "resolve", "auto_from_sent": True}
    if args.reconcile:
        config = {
            "mode": "reconcile",
            "check_folders": True,
            "apply_local_repairs": apply_repairs,
        }
        if apply_repairs:
            reviewer = (approved_by or "").strip() or "cli-operator"
            config["approval"] = {
                "state": "approved",
                "reviewed_at": utc_now_iso(),
                "reviewed_by": reviewer,
            }
        return config
    if args.draft is not None:
        expected_count = args.expected_count if args.expected_count is not None else args.draft
        if expected_count < 1:
            raise ArgumentParseError("--expected-count must be a positive integer")
        if expected_count != args.draft:
            raise ArgumentParseError("--expected-count must equal the requested --draft count")
        cfg = {
            "mode": "draft",
            "count": args.draft,
            "order": args.order,
            "folder": args.folder,
            "skip_known": args.skip_known,
            "expected_count": expected_count,
            "allow_fewer": args.allow_fewer,
            "evaluate_attachments": True if args.evaluate_attachments is None else args.evaluate_attachments,
            "output_file": str(data_dir / "batch-manifest.json"),
        }
        if args.query:
            cfg["query"] = args.query
        if args.date:
            cfg["date"] = args.date
        if lease_id is not None:
            cfg["lease_id"] = lease_id
        if conversation_id is not None:
            cfg["conversation_id"] = conversation_id
        if transport_start_budget is not None:
            cfg["transport_start_budget"] = transport_start_budget
        return _with_transport_pacing(
            cfg, transport_pacing_ms, transport_transient_backoff_s
        )
    if args.inspect is not None:
        cfg = {
            "mode": "inspect",
            "count": args.inspect,
            "order": args.order,
            "folder": args.folder,
            "skip_known": args.skip_known,
            "evaluate_attachments": False if args.evaluate_attachments is None else args.evaluate_attachments,
            "output_file": str(data_dir / "batch-inspected.json"),
        }
        if args.query:
            cfg["query"] = args.query
        if args.date:
            cfg["date"] = args.date
        if lease_id is not None:
            cfg["lease_id"] = lease_id
        if conversation_id is not None:
            cfg["conversation_id"] = conversation_id
        if transport_start_budget is not None:
            cfg["transport_start_budget"] = transport_start_budget
        return _with_transport_pacing(
            cfg, transport_pacing_ms, transport_transient_backoff_s
        )
    return None


def _load_configuration(args: argparse.Namespace, data_dir: Path) -> tuple[dict[str, Any], Path | None]:
    """Load direct, stdin, explicit, or auto-discovered input without printing."""
    direct = _direct_mode_config(args, data_dir)
    if direct is not None:
        return direct, None

    if args.query or args.date:
        raise ArgumentParseError("--query/--date require --inspect, --draft, or --pipeline; put filters in a manifest instead")

    if args.stdin:
        raw = sys.stdin.read().strip()
        if not raw:
            raise ArgumentParseError("stdin payload is empty")
        try:
            config = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ArgumentParseError(f"stdin payload is not valid JSON: {exc.msg}") from exc
        return config, None

    if args.input:
        input_path = Path(args.input).expanduser().resolve()
        if not input_path.exists():
            raise FileNotFoundError(f"Input file not found: {input_path}")
        try:
            return _retry_permission_error(
                lambda: json.loads(input_path.read_text(encoding="utf-8")),
            ), input_path
        except json.JSONDecodeError as exc:
            raise ArgumentParseError(f"Input file is not valid JSON: {exc.msg}") from exc

    candidates = [
        data_dir / "batch-manifest.json",
        data_dir / "batch-pipeline.json",
        data_dir / "batch-draft.json",
        data_dir / "batch-dossier-request.json",
        data_dir / "batch-dossier-apply.json",
        data_dir / "batch-dossier-synthesis-request.json",
        data_dir / "batch-dossier-handoff-request.json",
        data_dir / "batch-inspect.json",
        data_dir / "batch-verify.json",
        data_dir / "batch-search.json",
        data_dir / "batch-resolve.json",
        data_dir / "batch-reconcile.json",
        data_dir / "batch-sync-sent.json",
    ]
    for candidate in candidates:
        if candidate.exists():
            try:
                return _retry_permission_error(
                    lambda: json.loads(candidate.read_text(encoding="utf-8")),
                ), candidate
            except json.JSONDecodeError as exc:
                raise ArgumentParseError(f"Auto-discovered input is not valid JSON: {exc.msg}") from exc

    candidate_names = ", ".join(candidate.name for candidate in candidates)
    raise FileNotFoundError(
        "Neither --input nor --stdin was provided, and no default input file "
        f"({candidate_names}) was found in {data_dir}."
    )


def _dispatch(
    config: dict[str, Any],
    *,
    account: str | None,
    data_dir: Path,
    index_path: Path,
) -> tuple[dict[str, Any], str]:
    raw_mode = config.get("mode", "execute")
    if not isinstance(raw_mode, str):
        raise ArgumentParseError("mode must be a string")
    mode = raw_mode.lower()
    operation = MODE_ALIASES.get(mode)
    if operation is None:
        raise ArgumentParseError(f"Unsupported mode: {mode}")

    # The runner has always produced a JSON result.  Redirect legacy progress
    # messages while it runs so stdout contains exactly that one result envelope.
    with contextlib.redirect_stdout(sys.stderr):
        if operation == "inspect":
            return run_inspect_mode(config, account=account, data_dir=data_dir), operation
        if operation == "draft":
            return run_draft_mode(config, account=account, data_dir=data_dir), operation
        if operation == "dossier":
            return run_dossier_mode(config, account=account, data_dir=data_dir), operation
        if operation == "dossier_apply":
            return run_dossier_apply_mode(config, account=account, data_dir=data_dir, index_path=index_path), operation
        if operation == "dossier_synthesis":
            return run_dossier_synthesis_mode(config, account=account, data_dir=data_dir), operation
        if operation == "dossier_handoff":
            return run_dossier_handoff_mode(config, account=account, data_dir=data_dir), operation
        if operation == "sync_sent":
            return run_sync_sent_mode(config, account=account, data_dir=data_dir), operation
        if operation == "pipeline":
            return run_pipeline_mode(config, account=account, data_dir=data_dir, index_path=index_path), operation
        if operation == "execute":
            return run_execute_mode(config, account=account, data_dir=data_dir, index_path=index_path), operation
        if operation == "verify":
            return run_verify_mode(config, account=account, data_dir=data_dir, index_path=index_path), operation
        if operation == "search":
            return run_search_mode(config, account=account, data_dir=data_dir), operation
        if operation == "reconcile":
            return run_reconcile_mode(config, account=account, data_dir=data_dir, index_path=index_path), operation
        return run_resolve_mode(config, data_dir=data_dir), operation


def main() -> int:
    try:
        reset_transport_stats()
        parser = _build_parser()
        args = parser.parse_args()
        if args.help:
            sys.stderr.write(parser.format_help())
            _emit(build_success(CANONICAL_ACTION, "Batch runner CLI help.", {"operation": "help"}))
            return 0

        data_dir = resolve_data_dir(args.data_dir)
        config, input_path = _load_configuration(args, data_dir)
        if not isinstance(config, dict):
            raise ArgumentParseError("configuration must be a JSON object")
        if str(config.get("mode", "")).lower() in {"dossier", "dossier_apply", "dossier_synthesis", "dossier_handoff"}:
            # The result is a review artifact; retain its request unless a caller
            # attempts the explicitly rejected destructive lifecycle override.
            config.setdefault("delete_input_on_success", False)

        index_path = resolve_final_index_path(args.index, data_dir=data_dir)
        account = args.account or config.get("account")
        transport_overrides = {
            key: value
            for key, value in (
                ("transport_start_budget", getattr(args, "transport_start_budget", None)),
                ("transport_pacing_ms", getattr(args, "transport_pacing_ms", None)),
                ("transport_transient_backoff_s", getattr(args, "transport_transient_backoff_s", None)),
            )
            if value is not None
        }
        if transport_overrides and str(config.get("mode", "execute")).lower() == "execute":
            with _transport_session(transport_overrides) as transport_stats:
                result, operation = _dispatch(
                    config,
                    account=account,
                    data_dir=data_dir,
                    index_path=index_path,
                )
                if isinstance(result, dict):
                    result["transport_stats"] = transport_stats.snapshot()
        else:
            result, operation = _dispatch(
                config,
                account=account,
                data_dir=data_dir,
                index_path=index_path,
            )
        if not isinstance(result, dict):
            raise TypeError("mode handler returned a non-object result")

        # A handler result must be serializable before it can count as a
        # successful run.  In particular, do this before deleting its manifest:
        # a caller needs that input to recover from a serialization failure.
        envelope = _result_envelope(result, operation)
        serializable, serialization_error = _is_json_serializable(envelope)
        if not serializable:
            envelope = _serialization_error_envelope(serialization_error, operation)

        # Preserve manifests unless the complete mode result succeeded.  A
        # cleanup failure is a partial failure because the requested lifecycle
        # was not fully completed, but the input remains available for recovery.
        delete_input = config.get("delete_input_on_success", True) and not args.keep_input
        cleanup_failure: Exception | None = None
        input_deleted = False
        if input_path is not None and input_path.exists() and delete_input and envelope["success"]:
            try:
                _retry_permission_error(input_path.unlink)
                input_deleted = True
            except Exception as exc:  # noqa: BLE001 - report cleanup under the envelope
                cleanup_failure = exc

        if input_path is not None:
            result["input_file_deleted"] = input_deleted
            if envelope["success"]:
                envelope["data"]["input_file_deleted"] = input_deleted
        if cleanup_failure is not None:
            result["ok"] = False
            result["message"] = "Batch completed, but input manifest cleanup failed."
            result["cleanup_error"] = str(cleanup_failure)
            envelope = build_error(
                CANONICAL_ACTION,
                result["message"],
                _legacy_result_data(result, operation),
                error_type="CleanupFailure",
                error_details={"exception_type": type(cleanup_failure).__name__},
                state="PartialFailure",
            )
        emitted = _emit(envelope)
        return 0 if emitted and envelope["success"] else 1
    except ArgumentParseError as exc:
        _emit(_failure_envelope(str(exc), error_type="ArgumentError"))
        return 2
    except FileNotFoundError as exc:
        _emit(_failure_envelope(str(exc), error_type="InputNotFound", operation="input_load", state="NotFound"))
        return 1
    except HimalayaInvocationError as exc:
        abort_active_trackers("interrupted: batch run ended before completion")
        snapshot = last_transport_stats()
        blocked = (
            exc.reason_code == TRANSPORT_BLOCKED_REASON and snapshot is not None
        )
        if blocked:
            block_details: dict[str, Any] = {
                "reason_code": exc.reason_code,
                "transport_stats": snapshot,
            }
            if exc.details.get("trigger"):
                block_details["transport_trigger"] = dict(exc.details["trigger"])
            _emit(_failure_envelope(
                str(exc) or exc.reason_code,
                error_type="TransportBlocked",
                operation="runtime",
                state="Blocked",
                details=block_details,
            ))
            return 1
        details: dict[str, Any] = {
            "exception_type": type(exc).__name__,
            "reason_code": exc.reason_code,
        }
        for key in (
            "exit_code",
            "himalaya_error_code",
            "himalaya_error_message",
            "errors_count",
            "envelopes_count",
            "mailboxes_count",
            "listing_errors",
            "folder",
        ):
            if key in exc.details:
                details[key] = exc.details[key]
        if snapshot is not None:
            details["transport_stats"] = snapshot
        _emit(_failure_envelope(
            str(exc) or exc.reason_code,
            error_type=type(exc).__name__,
            operation="runtime",
            details=details,
        ))
        return 1
    except SentHandoffError as exc:
        abort_active_trackers("interrupted: batch run ended before completion")
        _emit(_failure_envelope(
            str(exc), error_type="SentHandoffError", operation="runtime", state="Failed",
            details={"reason_code": exc.reason_code, **exc.details},
        ))
        return 1
    except Exception as exc:  # noqa: BLE001 - every CLI failure must retain the envelope contract
        abort_active_trackers("interrupted: batch run ended before completion")
        details = {"exception_type": type(exc).__name__}
        snapshot = last_transport_stats()
        if snapshot is not None:
            # Only inspect/draft/pipeline open a transport session; other modes
            # keep their previous error envelope byte-for-byte.
            details["transport_stats"] = snapshot
        _emit(
            _failure_envelope(
                str(exc) or type(exc).__name__,
                error_type=type(exc).__name__,
                operation="runtime",
                details=details,
            )
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

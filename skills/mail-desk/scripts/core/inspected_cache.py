"""Consumed-envelope cleanup for the transient ``batch-inspected.json`` cache.

Issue #171: ``inspect`` writes ``data/mail-desk/batch-inspected.json`` and
``draft`` may reuse it.  A successful ``execute``/``reconcile`` must not leave
the consumed entries behind as a stale candidate source for the next draft.

The binding is deliberately conservative and item-set based: only entries whose
own normalized Message-ID is part of the successfully processed set are removed.
Entries of another batch, entries without a Message-ID and non-list cache shapes
stay untouched.  Nothing is rewritten when no entry matches, and every read,
write or delete error is swallowed so cache hygiene can never fail the batch.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable, Mapping

from .common import atomic_write_json, normalize_message_id

INSPECTED_CACHE_FILENAME = "batch-inspected.json"


def prune_consumed_inspected_cache(
    data_dir: Path,
    consumed_message_ids: Iterable[object],
) -> dict[str, Any]:
    """Best-effort removal of consumed entries from the inspection cache.

    Return value is bounded evidence only (``found``, ``removed``,
    ``file_deleted``, ``error``); the caller must never treat a cleanup error as
    a batch failure.
    """
    outcome: dict[str, Any] = {
        "found": False,
        "removed": 0,
        "file_deleted": False,
        "error": None,
    }
    try:
        consumed = {
            normalize_message_id(str(message_id))
            for message_id in consumed_message_ids
            if str(message_id or "").strip()
        }
        if not consumed:
            return outcome

        cache_path = Path(data_dir) / INSPECTED_CACHE_FILENAME
        if not cache_path.is_file():
            return outcome
        data = json.loads(cache_path.read_text(encoding="utf-8"))
        if not isinstance(data, Mapping):
            return outcome
        emails = data.get("emails")
        if not isinstance(emails, list):
            return outcome
        outcome["found"] = True
        kept: list[Any] = []
        removed = 0
        for email in emails:
            message_id = (
                normalize_message_id(str(email.get("message_id") or ""))
                if isinstance(email, Mapping)
                else ""
            )
            if message_id and message_id in consumed:
                removed += 1
            else:
                kept.append(email)
        if removed == 0:
            return outcome

        outcome["removed"] = removed
        if not kept:
            cache_path.unlink()
            outcome["file_deleted"] = True
        else:
            updated = dict(data)
            updated["emails"] = kept
            atomic_write_json(cache_path, updated)
        return outcome
    except Exception as exc:  # noqa: BLE001 - cache hygiene never fails the batch
        outcome["error"] = type(exc).__name__
        return outcome


__all__ = [
    "INSPECTED_CACHE_FILENAME",
    "prune_consumed_inspected_cache",
]

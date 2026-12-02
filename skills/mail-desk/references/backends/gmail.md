# Gmail Backend

Use this adapter only when the workspace uses the connected Gmail integration.

## Access and minimal reading

- Use the `gmail` skill for Gmail queries, message summaries, thread reads, drafts, and explicitly approved mailbox actions.
- Use `gmail-inbox-triage` for broad Inbox Zero-style triage; use `mail-desk` only after a mail or thread has been shortlisted for durable workspace processing.
- Begin with the minimal access required by the core flow: header, subject, sender, date, and a short preview. Search with Gmail query syntax; read the complete thread whenever surrounding conversation can change the classification.

## Routing and target verification

- Gmail is an equal first-class realization of the Reply-Routing invariant (`needs_reply=true` retains `INBOX` with `review_required: true`) and serves as the **location SSOT** via `gmail_thread_id` and `gmail_message_id`.
- Map catalog `mailbox_folder` values to Gmail labels according to the workspace's label convention.
- Map `<mailbox_folder>/_Needs-Reply` to a dedicated Gmail label only when that label convention exists; otherwise retain the project/topic label and apply `Mail-Desk/review-required` (`review_required: true`) while keeping `INBOX`.
- Bulk queries MUST exclude protected items using `-label:Mail-Desk/review-required -label:inbox-review`.
- Never treat `resultCountEstimate` as completeness proof; always paginate until an empty page is returned.
- Verify a routing action by reading the affected message or thread and confirming the intended label state (Verify-by-Readback).
- Do not assume that applying a label archives, moves, or removes `INBOX`; make each intended Gmail state explicit (`INBOX` label removal = archiving).

## Writes, final location, and identities

- Sending, archiving, deleting, moving, or applying labels requires explicit user intent, as required by the Gmail integration.
- `final-location-index.json` is optional for Gmail when `Mail-Desk/review-required` + Verify-by-Readback are active (when written, use `mail_desk_final_location_index.py` with `backend: "gmail"`, `final_label`, `review_required`, `gmail_message_id`, and `gmail_thread_id`; never edit manually). Optionally append transitions to `data/mail-desk/routing-journal.jsonl`.
- Gmail message IDs and thread IDs are backend locators. Keep the normalized RFC `Message-ID` as the durable cross-backend identity whenever present; a Gmail locator never replaces it.

## Sent Items

- Search `in:sent` scoped to `gmail_thread_id` before leaving an old `needs_reply` case open or clearing protection.
- Only when verifiable reply evidence exists (own `SENT` message in `gmail_thread_id`, newer than the original email, addressed to sender or `Reply-To`, not a pure forward), record `action: "review-cleared"` / `review_required: false`, remove `Mail-Desk/review-required`, and perform Verify-by-Readback before `INBOX` removal.
- For a matching sent reply, retain the Gmail-specific locator only as verification metadata; close or correlate the case through the normalized RFC `Message-ID`, `in_reply_to`, `references`, or the documented fallback key.

## Hard adapter boundary

- Do not invoke Himalaya CLI commands or folder-preflight scripts for Gmail.
- Do not apply Envelope-ID rules to Gmail; Gmail message and thread IDs remain Gmail-only backend locators.

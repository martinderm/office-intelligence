# Meeting Data Model & Schema

> **Skill:** `office-intelligence/meeting-desk`  
> **Standard:** Dual Evidence 2-Pillar Standard

---

## 1. Canonical register: `meetings.json`

`memory/evidence/meetings/meetings.json` is the SSOT for every known meeting and
all of its artifact paths. The canonical root is an **object**:

```json
{
  "schema": "legacy-root/1",
  "meetings": [
    {
      "meeting_id": "ticnote-synthetic-123",
      "source": {"system": "ticnote", "account_ref": null, "external_id": "synthetic-123"},
      "title": "Synthetic meeting",
      "date": 1792562400000,
      "dateString": "2026-10-21T06:00:00Z",
      "meeting_date": "2026-10-21",
      "start_estimated": false,
      "duration_minutes": 12.5,
      "duration": 12.5,
      "participants": [],
      "summary_path": "memory/evidence/topics/example-topic/events/example-event/meetings/2026-10-21-synthetic-meeting-76b67bbe.summary.md",
      "transcript_path": "memory/evidence/topics/example-topic/events/example-event/meetings/2026-10-21-synthetic-meeting-76b67bbe.transcript.md",
      "transcript_raw_path": "memory/evidence/topics/example-topic/events/example-event/meetings/2026-10-21-synthetic-meeting-76b67bbe.transcript.raw.md",
      "topic_slug": "example-topic",
      "project_slug": null,
      "event_slug": "example-event",
      "classification_status": "classified",
      "classification_basis": ["operator-choice"],
      "review_recommended": true,
      "review_reason": "content-changed; source-requested",
      "content_status": "provisional",
      "first_synced_at": "2026-10-21T06:26:58Z",
      "last_synced_at": "2026-10-21T06:27:31Z",
      "record_schema": "meeting-record/1",
      "source_metadata": {}
    }
  ]
}
```

Rules (normative for the canonical writer):

* **Object root.** Unknown root metadata and non-targeted entries are preserved.
  A naked legacy array is rejected with a diagnosis; it is **never** converted,
  reset or replaced by an empty register. Missing, malformed and legacy-array
  registers are three distinct states.
* **Identity.** Matching uses stable identity only: `meeting_id`, legacy `id`,
  and the source pair `source.system` + `source.external_id`. Documented legacy
  aliases: Fireflies raw external ID / `fireflies_<id>`, TicNote
  `ticnote-<recordId>`, Zoom `id: zoom-<uuid>`. A matched entry keeps its
  original stable ID (`meeting_id`, else legacy `id`) and its registered paths;
  the incoming ID never force-rekeys it, and frontmatter/receipts use that
  effective identity. Existing ID values are preserved. More than one match, a
  `meeting_id` bound to another source system, or a conflicting non-null
  `account_ref` stops before writes. An unsourced entry is only adopted through
  a documented, source-proven prefix/external-ID mapping; a bare unknown ID
  collision is rejected instead of reassigning a source. Title similarity is not
  identity.
* **Targeted updates.** Only the matched entry is rewritten. Unknown and legacy
  entry fields survive, and unknown fields inside `source` are preserved; only
  `system`, `external_id` and a non-null incoming `account_ref` are managed.
  `duration`/`duration_minutes` remain minutes aliases;
  `dateString`/`start_time` are legacy time fields; `first_synced_at` /
  `last_synced_at` / `synced_at` are import provenance. `duration` and
  `participants` are not overwritten with "unknown" when the record has no new
  value. When the register is rewritten it is serialized canonically (2-space
  indent, LF, UTF-8); untouched entries keep their values, not their original
  whitespace or key-spacing.
* **New entries** contain exactly the canonical field set shown above (25 keys,
  absent values `null`). They are not a frozen universal adapter contract with
  adapter-specific extras. `date` is Unix milliseconds only when a time is
  known; otherwise `null`. `dateString` is ISO UTC only with a known time.
  `meeting_date` carries the calendar day independently.
* **Content status.** New or changed generated content is `provisional`.
  `accepted` is only preserved from an unchanged human decision; it is never a
  writer outcome. **Issue #190 (additive):** a successful reviewed summary
  publication (`publish_registered_summary(..., reviewed=True)` /
  `--publish-summary --reviewed`) transitions the entry to
  `content_status: "curated"` with `review_recommended: false`. An unchanged
  reingest preserves that human decision; changed generated content returns to
  `provisional`/review-required. Legacy status values are preserved as existing
  values, not re-emitted as new enum values.
* **Review.** `review_recommended` is monotonic on the writer/adapter paths: an
  adapter or writer trigger may add review, never remove it; only the explicit
  reviewed summary transition flips it to `false` and removes the
  `content-changed` token. Unrouting, estimated time, unknown duration, changed
  content and the adapter's own request are recorded in `review_reason`.
  `review_reason` is an ordered, semicolon-separated token list: repeated tokens
  are deduplicated on every append path (first-occurrence order, other tokens
  untouched), and removing a token preserves the remaining order. Human
  dispositions are preserved for unchanged content. This package has no
  automatic transition to `accepted`.
* **Byte-verbatim artifacts.** Summary/transcript bodies are stored unchanged
  under a generated frontmatter; the raw transcript is stored with no frontmatter
  and is **immutable** after the first publication. LF or CRLF is preserved.
* **Orphans.** Every physical meeting file is registered. Only the writer may
  create or update them; a directly published `*.summary.md` / `*.transcript.md`
  pair outside the writer is refused as an orphan.

---

## 2. Record-v1 (adapter → writer transport)

Record-v1 is the only adapter output contract. It has exactly these root and
block fields; unknown extensions are allowed **only** inside the inert
`source_metadata` object. Example (same values as the conformance fixture):

```json
{
  "schema": "meeting-record/1",
  "source": {"system": "ticnote", "account_ref": null, "external_id": "synthetic-123"},
  "meeting_id": "ticnote-synthetic-123",
  "title": "Synthetic meeting",
  "start": {"utc": null, "calendar_date": "2026-10-21", "estimated": true, "basis": ["date-only"]},
  "duration_minutes": null,
  "participants": [],
  "artifacts": {"summary_md": "Synthetic summary\n", "transcript_md": null, "transcript_raw_md": null},
  "classification_hint": {"topic_slug": null, "project_slug": null, "event_slug": null, "basis": []},
  "review": {"recommended": true, "reason": "asr-name-and-number-check"},
  "source_metadata": {}
}
```

Field contract:

* `source.system` ∈ `fireflies`, `ticnote`, `zoom`, `manual`, `vimeo-webvtt`.
  `external_id` is a bounded (≤512 chars) non-empty opaque Unicode string,
  preserved exactly; control characters and unpaired surrogates are rejected.
  It is never a path component and is never normalized. `account_ref` is `null`
  or a bounded opaque reference, never a secret.
* `meeting_id` uses the same opaque identity contract (non-empty, ≤512 chars,
  no control characters/surrogates, exact bytes/characters, no normalization).
  Characters such as `/`, `\`, `+`, `=`, internal spaces or `..` are **valid
  opaque identity**, not filesystem paths: filenames are derived from a hash of
  the identity, and all path safety is enforced separately at the filesystem
  boundary. New IDs must be unique per source; contradictions stop. Manual IDs
  default to date + slug; a caller may resolve a collision with an explicit ID.
  There is no automatic suffix.
* `start` has exactly `utc`, `calendar_date`, `estimated`, `basis`. `utc` is
  `null` or RFC3339 **with explicit timezone**; it is projected to UTC.
  `calendar_date` is `null` or an ISO day. Without a time, `utc` is `null` and
  `estimated` must be `true`. A known timestamp may carry an observed
  provenance basis (for example `provider-datestring-zone`); only an estimated
  start requires a non-empty basis. Import time and invented noon/midnight are
  never substitutes.
* `duration_minutes` is `null` or a finite non-negative number (booleans are not
  numbers, `0` is a known zero, fractions are valid).
* `participants` is a string list. Speaker/provider details belong inertly in
  `source_metadata`.
* `artifacts` has exactly `summary_md`, `transcript_md`, `transcript_raw_md`
  (`null` = **not supplied**, never "delete"). A new record may omit an artifact
  (no path); an update preserves the existing registered path and bytes for every
  omitted artifact, including immutable raw and human-derived clean transcripts.
  There is no deletion field in Record-v1 and no record-driven disposal. A new
  clean transcript requires the unchanged raw source text. Raw files are
  immutable and carry no frontmatter. At least one of `summary_md` or
  `transcript_md` must be non-empty; raw alone is not a meeting body. An explicit reroute with an incomplete
  artifact snapshot is rejected before mutation; a full artifact snapshot may
  move all supplied artifacts and clean the old location only after the new
  location/register publication.
* `classification_hint` carries nullable slugs and a string basis. It is
  **untrusted input and never a routing decision**; `manual-user` is a claim,
  not human authority.
* `review.recommended` is strictly boolean, `review.reason` nullable text. It can
  request review but never downgrade a writer-required review.
* `source_metadata` is inert JSON, bounded by total size and depth. It is copied
  to the register entry and never parsed for routing, paths or lock decisions.

### Bounded JSON and validation limits

The writer rejects: invalid UTF-8, duplicate keys, non-finite or overflowing
numbers, lone surrogates, NUL, nesting deeper than 32, more than 200 000 JSON
nodes, records over 1 MiB, `source_metadata` over 64 KiB, artifact strings over
512 KiB characters (`artifact_chars`, `--record` only), more than 20 000 register
entries, and unknown root/block fields. Artifacts are UTF-8 text; no lossy
decoding is offered. These are input-safety limits, not a general-purpose parser
guarantee.

Two different artifact bounds exist by design (OI #49):

| Entry | Bound | Unit | Reported as |
| :--- | :--- | :--- | :--- |
| `--record` (untrusted adapter JSON) | 512 KiB per artifact, 1 MiB per record | characters / bytes | `limits.artifact_chars` = 524288, `limits.record_bytes` = 1048576 |
| `--local` (operator-chosen files) | 4 MiB per source file | UTF-8 bytes of the file, checked before decoding | `limits.local_artifact_bytes` = 4194304 |

`validate_record()` stays the strict adapter validator; the local entry uses a
private variant of the same validation that applies the same semantic rules
(non-empty, a transcript needs raw, control characters, UTF-8) but not the
character bound. `register_bytes` (16 MiB) bounds the register and artifact
reads, never artifact content. Artifact text may contain `\t`, `\n`, `\r` but
no other C0 control character: NUL and U+0001–U+0008, U+000B, U+000C,
U+000E–U+001F and U+007F are rejected, never stripped or replaced. For
`--local` the diagnostic names the artifact kind, the workspace-relative source
path and the codepoint (for example `U+000B`).

### Local-file entry

A second CLI entry (`--local`) builds the same Record-v1 and calls the same
writer; there is no second publisher.

```bash
python skills/meeting-desk/scripts/ingest_meeting.py --local \
  --summary memory/evidence/inbox/<name>.summary.md \
  [--transcript <path> [--raw <path>]] [--date YYYY-MM-DD] [--start-utc RFC3339] \
  [--duration MINUTES] [--participants NAME[,NAME]] [--title TEXT] \
  [--meeting-id ID] [--topic SLUG|--project SLUG] [--event SLUG] \
  [--rewrite-frontmatter] --workspace <workspace> [--lease-id <lease>] \
  [--apply-plan SHA256] --json
```

* `--summary` and/or `--transcript` are required; a transcript without `--raw`
  uses the unchanged transcript bytes as the raw artifact.
* Sources must resolve inside a canonical workspace zone and be regular,
  link-free files (the workspace root itself is the trusted anchor). Lexical
  child symlinks, junctions/reparse points and hardlinks are rejected before
  resolution, so no alias can be deleted instead of a real file. Writer state
  and catalog inputs (`meetings.json`, ownership, journal namespace,
  topics/projects/mail-desk catalogs) are rejected before planning/staging.
  Summary/transcript/raw bytes are preserved exactly; without
  `--rewrite-frontmatter` existing source frontmatter stays part of the body,
  with the flag a leading frontmatter block is stripped before storage. Raw is
  never text-rewritten and may be imported with a summary even when no clean
  transcript exists.
* Each source file (`--summary`, `--transcript`, `--raw`) is bounded to
  `MAX_LOCAL_ARTIFACT_BYTES` = 4 MiB (4 194 304 UTF-8 bytes of the file, checked
  before decoding; exactly 4 MiB passes, one byte more is rejected). A larger
  file is rejected before any mutation with `local artifact '<kind>'
  (<workspace-relative path>) exceeds 4194304 bytes (4 MiB)`. BOM and CRLF are
  published unchanged; raw gets no frontmatter and summary/transcript keep their
  body byte-exact behind the generated frontmatter.
* Adapter convention: a large raw (above the 512 KiB `--record` bound) is staged
  in `data/inbox/` and delivered with `--local`; `--record` stays the portable
  record path with 512 KiB characters / 1 MiB.
* Escalation: above 4 MiB do not split into pseudo-meetings, do not register a
  stub and do not write into the evidence zone by hand. Keep the source, report
  size and SHA-256, let the owner decide and refer to issue #49.
* Plan/dry-run is the default; apply needs the matching plan hash and an owned
  lease. The meeting ID defaults to `manual-<date|undated>-<slug>`; collisions
  or a different source under one ID reject without an automatic suffix; an
  explicit `--meeting-id` resolves a caller-side conflict.
* Sources are moved, not mirrored: hash-bound delete steps run only after the
  register points at the published artifacts, and are journalled/recoverable.
  There is no automatic `--upgrade` (unknown options are errors).



### Conformance fixture pack

`tests/fixtures/meeting-record-v1.json` (schema `meeting-record-fixtures/1`) is
the shared SSOT: 11 `valid_records` (including observed provider basis, opaque
Zoom base64 identities and internal-space/`../escape` opaque IDs),
19 `invalid_records`, 5 `raw_invalid_json`, plus a
Synthetic provenance block and a SHA-256 manifest over the canonical JSON of the
three arrays. Verify it with
`scripts/verify_meeting_fixtures.py --json`. Adapter copies must stay
byte-identical; expected values are fixed independently of production code.

---

## 3. Frontmatter of generated meeting files

The writer generates the frontmatter; bodies stay byte-exact.

```markdown
---
document_type: meeting-summary
evidence_level: observed
status: provisional
meeting_id: "ticnote-synthetic-123"
title: "Synthetic meeting"
date: "2026-10-21"
topic: "example-topic"
project: null
event: "example-event"
participants:
  - "alex@example.invalid"
summary_path: "memory/evidence/topics/example-topic/events/example-event/meetings/....summary.md"
---
```

Transcript files use `document_type: meeting-transcript`, `transcript_path` and
`source_raw`. The raw transcript is stored as evidence text only (no
frontmatter). Machine imports are `evidence_level: observed` and
`status: provisional`; this is not a content approval.

---

## 4. Reproducible transcript cleaning

`*.transcript.raw.md` remains unchanged. `*.corrections.json` contains the
reviewed configuration `meeting-corrections/1` with `pairs`, `regex_pairs`,
`rules` and `unklar`; required fields and error behaviour are in the
[builder contract](../scripts/README.md). The cleaned output contains
`source_raw` (workspace-relative path), `corrections_count`, `unklar_count` and
separate rule counters in the header. Silent normalizations do not count as
inline pairs.

Publication is delegated to the canonical writer: only the registered
`transcript_path` of exactly one meeting may be updated, and only while the file
is provably writer-owned (recorded hash). A byte-identical rebuild is a no-op.
`--check` stays read-only. For a byte-identical rebuild the same metadata options
belong to the documented call.

**Issue #190 — `--check` resolution and `--meeting-id` register mode:**

* `--check` without an explicit `--meeting-id` reads the meeting ID from the
  leading frontmatter of the `--out` file (exactly one `meeting_id:` line that is a
  non-empty JSON string) and otherwise fails closed with exit 2 naming
  `--meeting-id`; it **never** falls back to the raw filename stem. A previously
  built transcript therefore checks clean without `--meeting-id`.
* Pure `--check` works without `--workspace`: it performs a read-only byte
  comparison with directly resolvable `--raw`/`--corrections`/`--out` paths and
  derives the workspace root deterministically from the canonical zone segment of
  the resolved `--raw` path (`memory/references`, `memory/evidence`,
  `memory/cloud` or `data`); a raw path without such a zone segment fails closed
  with exit 2. Build and `--init-template` still require `--workspace`; when
  `--workspace` is given the existing containment checks apply.
* With `--workspace` and `--meeting-id`, omitted path/metadata options resolve for
  build and `--check` from the unique `meetings.json` entry **exactly when at
  least one of the three path options `--raw`/`--corrections`/`--out` is
  omitted**; with all three explicit, the legacy explicit mode keeps omitted
  metadata empty (`title: ""`, `date: null`, `dateString: ""`). Resolution maps:
  `--raw` ← `transcript_raw_path`, `--out` ← `transcript_path`, `--title` ←
  `title`, `--date` ← register `date` (epoch ms) when present else `meeting_date`
  (ISO day) when present else absent, `--date-string` ← register `dateString`
  when present; explicit CLI options always win. When the entry is matched via
  `source.external_id`/alias, the entry's stable `meeting_id` (else `id`) is the
  effective ID for header, delegation and `--check`; an entry without a usable
  stable ID is rejected (exit 2). `--corrections` is the explicit option or the
  standard path `<stem>.corrections.json` next to the raw transcript (stem = raw
  filename without `.transcript.raw.md`). Unknown or ambiguous meeting IDs,
  malformed/legacy registers, missing required registered paths and missing
  corrections files are fail-closed (exit 2) without stem/slug guessing. The
  `--out` read for frontmatter resolution is containment-checked against the
  canonical data zones and bounded to a regular, non-linked file ≤ 4 MiB before
  decoding; oversized or non-regular targets are rejected (exit 2) without an
  unbounded read.
* The preflight (`meeting_preflight.py`, schema `meeting-preflight/1`) is a
  read-only collector over the same register/evidence structures; its
  `evid_context` exposes structured `entries` (meeting day) and `month_entries`
  (all month journals) with `{evid_id, journal, date, title, meeting_id}` and a
  deterministic `next_evid_id` (`null` when `01`..`99` is exhausted). The finalize
  helper (`finalize_meeting.py`, schema `meeting-finalize/1`) validates
  corrections, runs builder build + byte-identical check with the real
  `corrections_count`/`unklar_count`, optionally publishes a summary
  (`reviewed` pass-through) and optionally inserts an idempotent EVID block into
  the canonical monthly journal whose basename must equal `<meeting_date[:7]>.md`
  and which must not be a registered artifact or ownership-record path; default
  EVID ID allocation scans all month journals for an existing `Quelle`
  `meeting_id` block (identical = no-op with existing ID/journal, differing =
  rejection) and explicit IDs are checked across all day journals. Neither adds a new register schema or a new
  `content_status` value beyond the additive `curated`. The builder header's `date` is a builder-specific
union (#52 P2): `null` when absent, the integer for epoch milliseconds, or a quoted
ISO calendar day (`date: "2026-10-27"`) for a strict `YYYY-MM-DD` input, in which
case `dateString` defaults to the same day. A bare day never becomes a midnight
start timestamp; an explicit `--date-string` is kept as given and an invalid day is
rejected before any write. The register entry is not rewritten and the schema
version does not change; readers of builder frontmatter must accept all three
forms. A planning rejection while a journal is open (for
example stale ownership after an interrupted publication) is reported as
`recovery_required` (exit 3), not as a plain rejection; this holds for both the
transcript and the summary seam.

### Summary replacement (`publish_registered_summary`, Issue #52 P1)

The summary has its own publication seam next to the transcript seam:
`ingest_meeting.publish_registered_summary(content, *, workspace_root, lease_id,
meeting_id, conversation_id=None, trusted_workspace_lock_root=None,
dry_run=False, reviewed=False)` (Python API like
`publish_registered_transcript`, plus the CLI subcommand `ingest_meeting.py
--publish-summary --meeting-id <id> --summary <file> --workspace <ws>
[--reviewed] [--dry-run|--apply] [--json]`; plan/dry-run is the CLI default,
`--apply` needs an owned lease). It replaces **only** the registered
`summary_path` of exactly one meeting. The transcript, the raw transcript and
their ownership records are not read for writing, so they stay byte- and
record-identical; without `reviewed` the register entry moves to
`content_status: provisional` with `review_recommended: true`, appended
`content-changed` token (deduplicated as above), and a fresh `last_synced_at`,
and the summary ownership record is rewritten with the new hash and size.
With `reviewed=True` a successful apply sets `content_status: curated`,
`review_recommended: false` and removes the `content-changed` token while
preserving the other tokens in order; identical summary bytes still apply that
register-only transition deterministically without rewriting the summary or its
ownership record.

* `content` is the complete summary file text including frontmatter. It is stored
  byte-exact (UTF-8, no newline translation); the writer does not render or
  validate the frontmatter, so the caller keeps `document_type`, `meeting_id`
  and the other header fields consistent. At most 4 MiB UTF-8 bytes, not empty,
  no NUL/C0/U+007F control characters other than TAB/LF/CR.
* **Replace only.** A meeting without a registered `summary_path`, or whose
  registered file is missing, is rejected (`Rejected`, exit 2); the path never
  creates a summary, so no orphan is produced. Create or re-create a summary
  with `ingest_record` / `--local`.
* **Fail-closed ownership.** Rejected without mutation: no or several matching
  register entries; `summary_path` outside `memory/evidence/`; a transcript/raw file name
  or a path shared with any other register path field (including another
  meeting's); a missing or duplicated ownership record, or one whose `kind` is not
  `summary` or whose `meeting_id` is not the entry's stable ID (never an alias);
  records lacking `kind` or `meeting_id` are rejected too, because every record
  the writer creates carries both; a
  file whose SHA-256 differs from the recorded hash (human edit).
* **Identity.** Ownership is bound to the entry's stable ID (`meeting_id`, else
  `id`). If the caller matched by an alias, `data.meeting_id` echoes the id that
  was passed, while the plan (`plan.meeting_id`), the journal and the ownership
  record carry the stable ID.
* **Idempotent.** Identical bytes return `Unchanged` and write nothing.
  `dry_run=True` returns the plan (`action: publish_summary`) without a lease.
* **Classification.** Rejection → exit 2. An open journal, or an interrupted
  publication (journal left behind, later retries included), → `recovery_required`
  (exit 3) with explicit `--recover`; the writer never retries silently.

### Title correction (`retitle_registered_meeting`, Issue #52 P5)

A third registered-artifact seam corrects the title of an existing meeting without
a hand edit (which would break ownership):
`ingest_meeting.retitle_registered_meeting(title, *, workspace_root, lease_id,
meeting_id, conversation_id=None, trusted_workspace_lock_root=None, dry_run=False)`
(Python API and CLI subcommand `ingest_meeting.py --retitle --meeting-id <id>
--title "<title>" --workspace <ws> [--dry-run|--apply] [--json]`; plan/dry-run
is the CLI default and `--apply` needs an owned lease). It shares the plan,
lease, journal and recovery path of the other seams and returns the same
envelopes (`DryRun`/`Unchanged`/`Applied`/`Rejected`/`RecoveryRequired`; plan
action `retitle_meeting`). Review/content status — including `curated` — is left
unchanged.

* **What changes.** The register entry's `title`, and the single `title:` line of
  the leading frontmatter of the registered summary and transcript (the writer
  renders it and the clean-transcript builder header carries it as
  `title: "<JSON string>"`). Nothing else: all other lines and line endings, the
  bodies, other frontmatter fields (`corrections_count`, `unklar_count`,
  `provenance`, …), every other register field including the review/content
  status, and the raw transcript (no frontmatter, immutable, never read for
  writing) stay byte- and record-identical.
* **Paths and slugs are stable.** The file stem is not recomputed, nothing is
  renamed or re-keyed; a title change that would need a different path is not
  supported by this seam.
* **Ownership.** Only files whose bytes actually change get a new ownership record
  (hash, size, time); untouched artifacts keep theirs. Same fail-closed rules as the
  summary seam for the registered path, per artifact kind: one matching entry, path
  under `memory/evidence/`, no shared/aliased path or foreign file name, exactly one
  ownership record of the right `kind` bound to the entry's stable ID, hash equal to
  the current bytes, file present. At least one of summary/transcript must be
  registered.
* **Frontmatter.** An artifact without frontmatter or without a `title:` line is left
  untouched (`frontmatter_title: absent` in the plan). An unterminated block, several
  `title:` lines or a value that is not a single-line JSON string is ambiguous and is
  rejected without mutation. `title` follows the `record.title` rules (non-empty,
  ≤ 500 characters, no control characters other than TAB/LF/CR).
* **Idempotent and repairing.** The same title is `Unchanged` (no write); a partially
  inconsistent state (for example register old, files new) is repaired only where it
  differs. The builder renders its header title from `--title`, so subsequent builder
  calls must pass the new title.

---

## 5. Writer journal, ownership and recovery

* **Ownership** is recorded in `data/meeting-desk/ownership.json` (schema
  `meeting-desk-ownership/1`): workspace-relative path, meeting ID, SHA-256,
  size, artifact kind, writer version and write time. A generated update is only
  allowed against exactly this recorded hash; a file without a record is
  treated as human/non-writer content and is not overwritten (identical bytes
  are still a no-op).
* **Journal** files live under `data/meeting-desk/journal/` with staged bytes in
  a per-operation subdirectory. Each journal carries an integrity digest over
  its body, pre/post hashes per step and the register/ownership prestate.
  Publication order: artifacts (no-clobber create / hash-bound replace), new
  ownership, register, then old-location and local-source cleanup. Only
  journal-bound, hash-verified, single-level own stage files are removed after
  success. Any other entry or stage directory in the journal directory is
  unverifiable foreign state and blocks mutation with `recovery_required` (exit
  3) while preserving every byte; nothing is recursively traversed or deleted.
* **No multi-file transaction.** There is no ACID or power-loss guarantee across
  several `os.replace` calls. An open journal blocks every mutating writer
  operation, including builder publication, rerouting and manual intake; the
  envelope reports `recovery_required` (exit 3), never success. Every mutating
  step re-checks the owned lease before the next mkdir/stage/write/rename/delete.
* **UTF-8 CLI.** stdout is written as UTF-8 bytes (one six-field envelope line),
  independent of the console codepage; a cp1252 console cannot turn a successful
  apply into a `UnicodeEncodeError`. Text-only library streams still work. Failures
  never print a traceback.
* **Recovery** is explicit only: `--inspect` is read-only;
  `--recover --lease-id` requires an owned lease and unchanged journal/stage
  hashes, and resumes forward only when each target is in its recorded pre- or
  post-state. Foreign bytes, missing targets, a corrupt journal or a second open
  journal stop without mutation. Recovery never changes raw evidence and is not
  a data migration.
* Readers that are not journal-aware see no guaranteed global snapshot
  isolation. No race-freedom is claimed against a malicious concurrent
  filesystem actor, and no Power-Loss/adversarial guarantee beyond the tested
  cooperative lock boundary.

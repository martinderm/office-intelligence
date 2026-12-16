# Himalaya / IMAP Backend

Use this adapter only for workspaces that access mail through a mailbox-specific Himalaya or IMAP skill.

## Preconditions and minimal reading

- Read the local `HIMALAYA.md`, if present, before concrete commands; it owns command syntax and installation-specific constraints. The machine-enforced account binding for batch operations is instead the credentials-free workspace file `.agents/mail-desk-backend.json`; it contains exactly `{"schema_version": 1, "backend": "himalaya", "account": "<configured-name-or-null>"}`. `null` explicitly selects the local Himalaya default account. It contains no credentials.
- The batch runner never derives its backend from available apps/connectors and does not accept `--account` as an override for mailbox modes. A manifest account may be review evidence, but must exactly equal the workspace-bound account.
- Before `execute` and explicit autonomous `pipeline`, the runner performs one bounded, read-only `envelope list -s 1` on the configured source folder (10 seconds). The central version map sends the byte-identical v1 argv or the documented v3 argv (`envelope list -m <folder> -s 1 --json`); the preflight decodes the v1 array or the v3 array/schema object with the profile-specific strict decoder, never with the other shape's parser. A timeout, unavailable adapter, account mismatch, malformed configuration, or non-list/incompatible JSON response is a canonical `mailbox_readiness` failure and occurs before any local or mailbox mutation.
- Use the mailbox-specific skill for listing, reading, copying, and verifying messages.
- Begin with the smallest suitable folder listing or preview, then read only the message material required by the core flow.
- Run `python3 scripts/mailbox_preflight.py` before routing when the catalog changed; use `--always` or `--force` when required. It validates catalog target folders.

## Writes, routing, and target verification

- Copy, move, and delete are mailbox writes and require the core flow's explicit approval before execution.
- For GroupWise-like backends, treat `message copy` as a de-facto move and use exactly one target per mail.
- Under the v3 profile a move is the **native** `message move -f <source> -t <target> <id>`; copy+delete is only the trip for a profile without a native move. A v3 move failure propagates and is never silently emulated: v3 `copy` is only `partial` on Gmail/JMAP backends, where copy+delete can delete the target copy too. Because of that, the v1 copy+delete emulation itself is refused on a **Gmail/JMAP** account: `resolve_himalaya_backend_type()` resolves the backend of the selected account from the Himalaya config — a string `backend`, the v1 `backend.type` table, or the account's single mailbox section `gmail`/`jmap`/`imap`/`msgraph`/`maildir`/`mbox`/`pimdir` (`smtp`/`sendmail` are transports and never name the mailbox backend) — and `op_move_message` raises `himalaya_move_unsupported` before any copy/delete/move command. Unknown or ambiguous forms (no provable value, or several different mailbox sections) keep the v1 trip. A native v3 move needs the authoritative Message-ID; without it the adapter raises `himalaya_move_unverified` before sending the move. The target presence is proven through the normal Message-ID/subject verification in the target folder on **all** backends.
- `message delete` semantics: for a **non-trash** source the `deleted: true` of the delete operation means "moved to Trash"; called on the trash folder (`-f Trash` or the resolved trash role) the same command is **final**. The result keeps its established shape (`folder`, `envelope_id`, `deleted`) and adds no disposition field.
- `scripts/mail_desk_move_and_patch.py` locates the source by normalized `Message-ID` when necessary (checking `INBOX` first before falling back to an all-folder sweep), moves it natively under v3 (or copies it and attempts source deletion under v1), verifies the message in that target, and writes the final-location index. Under v3, `search_mailbox` still tries `envelope search mid:<id>` first and falls back to normalized `Message-ID` matching on the fetched `envelope list` page (plus bounded `nextPage` pagination up to `MAX_V3_PAGES` on single-folder searches) when server-side `mid:` search misses an unindexed message; timeout, unsupported-query, and incompatible-JSON errors remain fail-closed. Its `mailbox` block reports `move_completed` for the native v3 move and `copy_completed` only for the v1 copy+delete trip; a v1 move on a Gmail/JMAP account fails closed with `himalaya_move_unsupported` (phase `move`) before any mailbox command, and a native move without an authoritative Message-ID fails closed with `himalaya_move_unverified`.
- `scripts/mail_desk_himalaya_client.py --input` (`execute_manifest`) fails closed (`ValueError`, exit 1, input file preserved on disk) on malformed or empty manifests: dict manifests must provide exactly one of `operations` or `items` (rejecting both present, missing both—explicitly naming singular `operation` when present—non-list values, or empty lists).
- `scripts/core/modes/execute.py` (`copy_as_move` with `target != source`) dispatches native `message move` under `PROFILE_V3` (via explicit `dependencies["use_v3_native_move"]` or `resolve_himalaya_profile_or_none()` when `run_mail is run_himalaya`, fail-closed to `False`), preserves the recovery-journal milestones (`copy_started` -> `copied` -> `verified` -> `source_deleted` with `deleted_from_source=True` and `delete_error=""`), skips `message delete`, and raises `"Target verification failed after move."` on verify failure; v1 (`use_v3_native_move=False`) preserves `message copy` -> `verify_folder` -> `message delete`.
- If routing is performed with the client, locate the message in the destination folder after copy or move before recording its final backend location. Do not index a source or intermediate location.

## Himalaya JSON client

### Non-interactive bootstrap

- The adapter resolves only the `himalaya` executable and the config file. Set
  `HIMALAYA_CONFIG` to an absolute, readable `config.toml` path to override the
  platform default (`%APPDATA%\\himalaya\\config.toml` on Windows,
  `~/.config/himalaya/config.toml` elsewhere). The adapter supplies it as
  `-c <path>`. The explicit override and the platform default both pass through the
  same `normalize_himalaya_config_path()` step before existence validation; that
  normalized form remains the bootstrap's only existence check.
  Himalaya 1.2.0 interpretiert Windows-Drive-Doppelpunkte in `-c` als Pfadlistentrenner;
  der Adapter konvertiert deshalb lokale Windows-Drive-Pfade deterministisch auf
  `\\localhost\<drive>$\...` — ausschließlich für das v1-Profil.
- **Profilabhängiger `-c`-Token:** Das v1-Profil erhält unverändert die
  normalisierte Admin-Share-Schreibweise (`C:\...` → `\\localhost\C$\...`). Das
  v3-Profil erhält dieselbe Datei in nativer Schreibweise: ein nativer
  Laufwerkspfad bleibt nativ, eine lokale Admin-Share-Angabe
  `\\localhost\<drive>$\<rest>` wird zu `<drive>:\<rest>` zurückgeführt
  (Host/Laufwerk case-insensitiv, Slash-tolerant); ein echter Remote-UNC-Pfad
  bleibt unverändert, weil es keine native Entsprechung gibt. Der Token wird aus
  dem aufgelösten Pfad abgeleitet; `HIMALAYA_CONFIG` wird im Kommando-Builder
  nicht erneut gelesen.
- Der Bootstrap-Existenzcheck (`is_file`) und der Diagnose-Precheck laufen
  weiterhin auf dem aufgelösten (normalisierten) Pfad und setzen damit eine
  erreichbare Konfiguration voraus — für ein Laufwerks-Override inklusive der
  lokalen administrativen Freigabe `\\localhost\<drive>$`. Ist sie deaktiviert
  oder nicht erreichbar, stoppt der Bootstrap vor jedem Prozessstart als
  `himalaya_config_missing` (ein relativer Override als
  `himalaya_config_invalid`); v3 ändert nur die Schreibweise des `-c`-Tokens,
  nicht diesen Check. Der Pre-Write-Expunge-Guard
  (`resolve_himalaya_profile_or_none()`) validiert bei fehlgeschlagenem
  normalisiertem Check den rohen, expandierten Pfad; damit hängt der Guard nicht
  an der Admin-Freigabe.
- `HIMALAYA_COMMAND` is deliberately unsupported. Command strings, shells and
  interactive setup are never configuration interfaces for this adapter.
- Before starting a mailbox process, the adapter verifies executable and config.
  Missing config is `himalaya_config_missing`, an invalid override is
  `himalaya_config_invalid`, and a missing executable is `himalaya_unavailable`.
  These stop immediately and cannot launch Himalaya's setup wizard.
- A timeout stops immediately. Only bounded transport/TLS failures are retried.
  Config, account, authentication, syntax and other command failures are returned
  immediately.
- **v3-Fehlerkanal (stdout):** Schreibt ein v3-Kind bei Non-Zero seinen
  strukturierten Fehler als JSON-Objekt `{code, error, sources, backtrace}` auf
  **stdout** (stderr bleibt leer), liest der Adapter höchstens 64 KiB davon und
  übernimmt ausschließlich die whitespace-kollabierten, auf 500 Zeichen
  begrenzten Werte `details["himalaya_error_code"]`/`details["himalaya_error_message"]`
  plus `details["exit_code"]` (unter v3 bei jedem Non-Zero-Exit gesetzt, auch bei
  ungültigem stdout). `_parse_v3_stdout_error` prüft neben `code`/`error` auch
  ein verschachteltes `error: {type, message}`, ein Top-Level-`message` sowie das erste nicht-leere `str`- oder
  `dict`-Element (`code`/`error`/`message`) in `errors`. Exception-Meldung und
  Transient-Klassifikation nutzen dann `code: error`; stderr bleibt der
  Fallback, und falls nach `stderr` + JSON-Parsing weiterhin kein Fehlertext
  vorliegt, greift unter v3 `exit code <N>`, sodass `"Himalaya failed: "` nie leer endet.
  Unstrukturiertes stdout wird nicht übernommen.
  Ungültiges, übergroßes oder nicht-objektförmiges/nicht-passendes JSON auf
  `stdout` wird ignoriert (fällt auf `exit code <N>` zurück); rohes
  stdout/stderr, `sources`/`backtrace`, Mail- und Konfigurationsinhalt werden
  nie gespeichert.
  Bei v3 Exit Code `3` mit Teil-Listing-JSON (nicht-leere `errors`-Liste plus
  `envelopes`-/`mailboxes`-Liste) wirft der Adapter fail-closed
  `himalaya_partial_listing_error` mit `exit_code: 3`, `errors_count`,
  `envelopes_count`/`mailboxes_count` und höchstens 10 kollabierten
  `listing_errors` (ohne Mail-Betreffe/-Bodies) und verbucht den Fehler in
  `TransportStats`; kaputtes Exit-3-stdout bleibt `himalaya_command_failed` mit
  `exit_code: 3`.
  Das v1-Profil parst stdout nicht und behält die unveränderte Meldung
  `Himalaya failed: <stderr>` mit leeren `details`.
- **Bounded Oldest-First & Direct Newest-First Listing (v3):** `get_oldest_envelopes()` decodiert den
  primären v3-`oldest-first`-Aufruf mit `max_pages=1` (ignoriert `nextPage`),
  gibt eine saubere leere v3-Antwort direkt als `[]` ohne Fallback-Schleife
  zurück und propagiert `himalaya_partial_listing_error` sowie anhaltende
  Listing-Fehler fail-closed als `HimalayaInvocationError` (kein stilles `[]`).
  `get_newest_envelopes()` ruft direkt top-down `envelope list -f <folder> -s <count>`
  ohne Umkehrung auf (v3 mit `max_pages=1` als `_ListedEnvelopes(..., profile=PROFILE_V3)`
  für aktiven Inline-`skip_known`, v1 als JSON-Liste `[:count]`, bei `count > 200`
  mit beschränktem Fallback `[min(count, 200), 100]` und fail-closed Propagation
  von `TRANSPORT_BLOCKED_REASON` / `himalaya_partial_listing_error`). `_scan_unprocessed_emails()`
  nutzt bei `order="newest"` direkt `get_newest_envelopes()` ohne `.reverse()`.
- **Transient-Text (v3):** Trifft der so gewonnene v3-Fehlertext eines der
  bestehenden Transient-Token (z. B. `connection reset`, `timed out`), greift für
  Nicht-Payload-Kommandos der unveränderte Transient-Retry mit unverändertem
  Backoff; Payload-Kommandos (APPEND) bleiben genau ein Versuch.
- **Timeout-Details:** `himalaya_timeout` trägt `timeout_seconds` (der
  konfigurierte Timeout des Aufrufs), `duration_ms` und die Längen
  `stdout_chars`/`stderr_chars` der Partial-Pipes (`None` zählt als 0). Kein
  Partial-Rohinhalt wird gespeichert. Ein vollständiges v3-Fehlerobjekt auf
  Partial-stdout liefert zusätzlich dieselben begrenzten Fehlerdetails und eine
  begrenzte Meldung; unvollständiges JSON bleibt allein über Längen sichtbar.
  Retry-Verhalten und der Vorrang von
  `stats.blocked_error` bleiben unverändert.

- `scripts/mail_desk_himalaya_client.py` performs Himalaya/IMAP listing, reading, read-only RFC-822 MIME attachment inspection, copying, moving, deleting, searching, and folder checks with structured JSON envelopes and automatic socket/TLS-10054 error handling.
- Use its search operation with a normalized `Message-ID` and the relevant folders when a backend lookup is needed; that search result remains locator evidence, not durable identity.
- **Operational rule: invoke the client only through a JSON input file using `--input`, including single-message and inspection operations.** Direct ad-hoc subcommands with changing arguments are not permitted in the operational agent workflow.

  ```bash
  python3 scripts/mail_desk_himalaya_client.py --input data/mail-desk/himalaya-op.json
  ```

### Version profile and command matrix (1.2.x / 3.x)

The adapter is version-aware and fail-closed. Exactly one `himalaya --version`
probe per executable and process (no `-c`/account/mailbox, short timeout,
excluded from `TransportStats` and `process_starts`) selects the profile:

| Installed version | Profile | Meaning |
| :--- | :--- | :--- |
| `1.2.x` | v1 | pinned, byte-identical legacy argv |
| `3.x` (`>=3.0.0`, `<4.0.0`) | v3 | documented v3 argv and v3 JSON |
| anything else | none | `himalaya_version_unsupported` |

A missing executable is `himalaya_unavailable`. Both refusals happen **before**
any mailbox command: there is no silent profile switch and no fallback to v3.
The version is cached per `(executable, mtime, size)`, so one process probes one
installation exactly once.

The central map lives in [`scripts/core/himalaya_profile.py`](../../scripts/core/himalaya_profile.py);
[`scripts/core/himalaya.py`](../../scripts/core/himalaya.py) owns the probe, the
cache and the global `-a` placement (`-c <path>`, then `-a <name>`, then the
subcommand).

| Purpose | 1.2.x (logical argv) | 3.x argv |
| :--- | :--- | :--- |
| Folder/mailbox list | `folder list -o json` | `--json mailbox list` |
| Folder/mailbox create | `folder create <path>` | `--json mailbox create [--parent <parent>] <name>` |
| Envelope list | `envelope list -f <f> -s <n> -o json` | `--json envelope list -m <f> -s <n>` |
| Paging | `-s <n>` only | `-p/--page <n>`, `--page-token <nextPage>` |
| Search | `envelope list ... <query>` | `--json envelope search <query> -m <f> [--sort oldest-first\|newest-first]` |
| Envelope thread | `envelope thread -f <f> -o json` | **no thread command**; derive from `envelope list/search` |
| Message read/preview | `message read --preview -H <h> -f <f> <id>` | `--json message read <id> -m <f>` |
| Raw EML | `message export <id> -f <f> -F -d <path>` | `--json message read <id> -m <f> --raw` (base64 `data`) |
| Draft save | `message save -o plain -f <f>` + stdin | `message add --mailbox <f> --flag draft` + stdin (no `--json`) |
| Copy | `message copy <target> <id> -f <source>` | `--json message copy -f <source> -t <target> <id>` |
| Move | `message copy <target> <id> -f <source>` + `message delete <id> -f <source>` (refused with `himalaya_move_unsupported` on Gmail/JMAP) | `--json message move -f <source> -t <target> <id>` (native; copy+delete only without a native move) |
| Delete | `message delete <id> -f <f>` | `--json message delete -m <f> <id>` (moves to Trash; in Trash it is final) |
| Flag add | `flag add <flag> <id> -f <f>` | `--json flag add --flag <flag> -m <f> <id>` (`--flag` is mandatory; only seen/answered/flagged/draft/important/junk) |
| Expunge | `folder expunge <f>` | **no mailbox-wide expunge**: `imap expunge <MAILBOX>` is IMAP-only and mailbox-wide; drafts use the bounded UIDPLUS `imap store` + `imap raw` `UID EXPUNGE` path only (see the draft limit below) |

The v1 profile keeps the byte-identical legacy argv for every caller, including
`-o json`/`-f`/`--preview`/`-H`/`-F`/`-d`, the `-a` placement and the normalized
admin-share `-c` token. The v3 profile translates the same logical request and
passes the same config file under its native spelling (see the profile-specific
`-c` token above); account placement, timeouts and the Scoop shim
(`shutil.which`) do not change per profile.
`HIMALAYA_CONFIG` stays the only config override.

The logical search forms are translated, not invented: `subject <q>` becomes
`subject:<q>`, `date <D>` becomes `date:D`, `after <D>`/`after:<D>` becomes
`date:<D>..`, `before <D>`/`before:<D>` becomes `date:..<D>`, `mid|from|to|is <value>` becomes
`<field>:<value>`, and `order by date asc|desc` (separate tokens, one token or a
trailing phrase of a composed query) becomes `--sort oldest-first|newest-first`.
Values follow the pimdir query language: a value with whitespace, a quote, a
backslash or a reserved leading `~`/`/`/`{` becomes one double-quoted,
backslash-escaped phrase (`subject:"Rechnung Q4"`, `from:"Ada Lovelace"`); the
structured `date`/`is` values stay single tokens, and empty, whitespace, or `..`
range values in `after`/`before` are refused fail-closed.
`--page <n>` becomes `-p <n>`. Any other query shape fails closed with
`himalaya_search_query_unsupported`; nothing is silently dropped. A free-text
query has no documented v3 translation: the folder listing runs first (a read,
not a write), its producing profile proves v3, and the refusal then escapes every
serial and threaded sweep path instead of ending as an empty result.

#### v3 JSON boundary (live schema object and accepted array)

On non-zero exit, v3 JSON stdout may also contain an error object such as
`{"error":{"type":"account","message":"not found"}}`. Only its bounded
`type` and `message` are extracted; raw stdout is not exposed. The same applies
to a complete error object in timeout partial stdout.

The installed v3.0.0 binary is authoritative for its **live** output: on
2026-11-27 a read-only `himalaya envelope list --json -m INBOX -s 5` returned
exit 0, no stderr, no write action, and the **schema object**
`{"envelopes": [...], "errors": [...], "nextPage": "string|null",
"total": "uint|null"}` — one page of 5 envelopes, `messageId` (camelCase)
present and non-null 5/5 times, in 1.0–1.4 s. A follow page through
`--page-token <nextPage>` returned another 5 envelopes, again 5/5 `messageId`,
in 0.95 s; the exact adapter argv took 1.38 s. That observation is external,
read-only host evidence; it is not produced by this adapter and no value, id,
subject line or body was persisted.

The **top-level array** remains accepted for compatibility with earlier v3
builds, but it is no longer the live shape. Both shapes are validated strictly
and normalized to the internal v1-compatible envelope (`id`, `subject`,
`from {name,addr}`, `to`, `date`, v1-style `flags`, `size`, `has_attachment`,
additive `message_id`/`in_reply_to`):

- `-s <n>` is the size of **one** page, never a sweep target. The array form is
  exactly that one page; it never invents `nextPage`/`total`, and no completeness
  claim is derived from a short page.
- `page_size` is passed straight through as `-s <n>`, and `list_envelopes`
  (`op_list_envelopes`) returns **exactly one page by default**: the schema
  object's `nextPage` is not followed and no `--page-token` child is issued.
  `nextPage`/`total` are validated but never returned in the list result.
- `max_pages` is the explicit Python follow seam (not a CLI flag): the total
  number of pages one call may read, including the first page, plain `int`
  only (`bool` excluded), default `1`, hard maximum `100`
  (`himalaya_normalize.MAX_V3_PAGES`). An invalid value raises `ValueError`
  before any Himalaya child starts. Explicit bounds below the maximum stop
  cleanly when a `nextPage` token is still present and return the pages read so
  far; the hard 100-page bound itself stays fail-closed.
- Batch and other full-listing paths keep their bounded sweep: they call the
  collector without an explicit bound and therefore retain the hard page bound.
- A repeated or empty token, a malformed page, a missing schema key, a non-uint
  `total` or a non-empty `errors` list is fail-closed
  (`himalaya_json_incompatible`, `himalaya_paging_not_progressing`,
  `himalaya_page_token_invalid`), never a silent partial success.
- a v1 array without `messageId`, a snake_case-only `message_id`, a missing or
  wrongly typed `messageId`, wrong types, and conflicting duplicate envelope ids
  are fail-closed under v3. The tolerant v1 `messageId`/`message_id` handling
  described below remains a v1-profile behaviour.
- schema-valid nulls are accepted: `Address.name: null` normalizes to the empty
  display name, `Flag.iana: null` (a custom keyword) keeps the raw flag.

`mailbox list --json` is read as `{"mailboxes": [...], "errors": [...]}`;
missing keys or item errors are fail-closed; a `role: "drafts"` entry resolves
the Drafts folder. `message read --json` supplies the view used for preview/body
and identity. Its `headers` member is the **typed** v3 `MessageHeaders` object,
not a header-name map: `from`/`to`/`cc`/`bcc`/`replyTo`/`sender` are
`{name:string|null,email:string}[]`, `references`/`inReplyTo` are bracket-less
id arrays and `subject`/`date`/`messageId` are `string|null`. The adapter renders
`from`/`to`/`cc` as the v1 header strings, `references`/`inReplyTo` as the v1
bracketed strings (single-ID `references` keeps its `<…>` form); `cc` and
`references` therefore reach the Sent indexer and the handoff unchanged.
`headers_complete` is true only for that complete, typed object; a string map or
a partial object yields `false` with empty `cc`/`references`. `message read
--raw --json` supplies `{data, mime, size}` and the base64 is decoded under the
existing size/regular-file bounds. `envelope search` returns the same envelope
shape as `envelope list` (`total` is `null`).
`verify_in_target_folder` fails closed (`None`) when `normalize_message_id(target_msg_id)`
is empty; under the v3 profile it decodes the listing with
`decode_v3_envelope_output`, matches entries by normalized `message_id`, records
`envelopes_seen` and `candidate_count` in `diagnostics`, prefers an exact
case-insensitive `subject` match among duplicate `message_id` hits, and falls
back to the first (newest-first) `message_id` match when the listed subject
differs (e.g. emoji/spacing/truncation).

**Test basis and limit:** the v1 and v3 mappings are exercised hermetically
(scripted version output and scripted JSON at both transport seams; no real
Himalaya process, no mailbox, no network, no credentials). This adapter has
**no live mailbox proof**: the v3.0.0 values above are external read-only field
evidence, not an adapter run, and no live send or mailbox mutation is claimed.

#### v3 expunge option (a): UIDPLUS-only ID-selective drafts

Himalaya v3 has **no ID-selective expunge** command of its own. `imap expunge
<MAILBOX>` exists only for IMAP and acts **mailbox-wide**: it expunges every
`\Deleted` message of that mailbox, foreign ones included. `message delete`
moves a message to the trash folder, and inside the trash folder it is
**permanent**. The v3 adapter therefore accepts only two narrowly bounded `imap`
forms: `imap raw CAPABILITY` (read-only probe) and `imap store` with
`+FLAGS.SILENT`/`(\Deleted)` on explicit numeric UIDs, plus the exact
`SELECT "<folder>"\r\nUID EXPUNGE <uid-set>` script through `imap raw`;
`imap expunge`, `folder expunge`, other `imap raw` scripts, non-`\Deleted`
flags, missing `-f`/`-m` and non-numeric UIDs fail closed.

`delete_draft` and the mandatory delete step of `replace_draft` resolve the
profile through the same bounded cached `--version` probe the command builder
uses (a version probe is not a mailbox command) and probe the server
`CAPABILITY` response exactly once per resolved installation/profile/account.
Only the distinct `UIDPLUS` token proves support; absent, malformed, unknown or
failed probes raise `expunge_uidplus_unsupported` **before** any write-shaped
command. With `UIDPLUS`, a preflight folder listing proves the target is present
and no foreign envelope carries `\Deleted`; exactly one `imap store` flags the
target UID; a post-store listing proves only the target is flagged; exactly one
`imap raw` `UID EXPUNGE` script runs; and a post-expunge listing proves the
target disappeared while every other envelope stayed intact. Every deviation
aborts without further writes with `expunge_selection_failed`. `replace_draft`
checks the capability before any replacement APPEND, so without `UIDPLUS` no
replacement draft is appended; with it the new draft is appended and verified
first and the old target is deleted through the same selective path.
An unknown or unstartable version fails closed before the write
(`himalaya_version_unsupported`/`himalaya_unavailable`). No path degrades to a
move-to-Trash or `message delete`; v1 keeps `flag add deleted` + `folder
expunge`. `save_draft`/`save_raw_draft` keep the v3
`message add --mailbox <folder> --flag draft` + stdin mapping (no `-o plain`, no
`--json` on the translated command); the v1 `message save -o plain` + stdin path
is unchanged.

### Envelope `messageId` (version-tolerant)

The bundled local Himalaya 1.2.0 emits no `messageId` in
`envelope list -o json` entries. Upstream master exposes
`Envelope.message_id: Option<String>`, serialized as the camelCase JSON field
`messageId`. The adapter therefore reads `messageId` and tolerates the
snake_case `message_id` variant of the same value:

- A usable value adds exactly one normalized `message_id` to the listed entry
  (lowercase, no angle brackets, produced through `normalize_message_id` and
  well formed: one `@`, no whitespace/control characters, non-empty local/domain
  parts, no `@generated` domain). An existing snake_case `message_id` is
  canonicalized in place; every other key and its order stays unchanged, and the
  raw field is preserved.
- Absent, `null`, empty/whitespace, non-string and invalid values add no field
  and raise nothing. Two present spellings must agree after normalization; a
  conflict adds no field. Duplicate envelope ids keep the value only when every
  occurrence agrees and drop it from all occurrences otherwise.
- Without a usable normalized value the adapter falls back fail-closed to the
  existing identity path (`envelope thread` map, else `message read`). The field
  is derived convenience only, never durable identity; envelope IDs remain CLI
  locators, skip behavior is unchanged, and the Windows/CLI quirks above are
  untouched.

### Batch known-envelope skip over `envelope thread`

The batch scan uses one additional CLI operation to reduce per-envelope logins.
Under the v1 profile `envelope thread` runs eagerly before candidate listing
(`skip_known and not _is_active_v3_profile()`), preserving the exact v1
`['thread', 'list', ...]` call order. Under v3, `_is_active_v3_profile()` skips
`load_envelope_thread_map()`, and `envelope list` / `envelope search` already
delivers `messageId` per normalized envelope, so `_scan_unprocessed_emails`
resolves `v3_envelope_skip_entry(env)` inline from the fetched listing with
zero `envelope thread` or `-s 500` subprocess starts and zero
`listing_envelope_thread_map` tracker steps (preserving `skip_known=False`
no-skip). Direct callers of `load_envelope_thread_map` under v3 continue to
translate the logical v1 `envelope thread -f <f> -o json` into `--json envelope
list -m <f> -s 500` via the central map (no extra pre-command probe). A
malformed array, a schema `errors` entry or a paging refusal disables only this
accelerator (`{}`); the scan then reads every envelope individually.
With `skip_known` enabled on v1, exactly one
`himalaya envelope thread -f <folder> -o json` runs per scan (60 s, no retry).
Its output is a JSON array of
`[source, target, weight]` triples (Himalaya's serialized `ThreadedEnvelopes`
graph edges); both envelope positions carry `id`, `message-id`, `from`,
`subject` and `date`, and the weight is an integer `0..255`. The runner only
builds a process-local `envelope id -> Message-ID` map from it. There is no
second IMAP transport, no credentials, no UIDVALIDITY access and no persistence
beyond the scan.

- The map is used only when the process exits 0, stays within the timeout and
  returns that valid structure. A malformed root (not a list of three-element
  lists, a non-object envelope position, or a non-integer/out-of-range weight)
  discards the whole map and the scan reads every envelope individually.
- Message-ID values from this command are angle-bracketed; `message read`
  returns them without brackets. Both are compared through
  `normalize_message_id`, and "well formed" is checked on the normalized form:
  exactly one `@`, no whitespace/control characters, no angle brackets,
  non-empty local/domain parts and no `@generated` domain.
- A repeated envelope id is kept only when every occurrence is valid and
  identical; a conflicting or invalid duplicate drops the id entirely.
- A skip requires the identical `id` **and** the identical `subject` in the
  scanned envelope listing, plus that normalized Message-ID in
  `final-location-index.json`. A map hit supplies no mail data and is never
  collected, indexed, journaled or attached.
- Envelope IDs are CLI locators. The CLI-Envelope-ID = IMAP UID equivalence is
  an implementation fact of the bundled `email-lib`/Himalaya generation, not a
  documented backend guarantee.
- The second consecutive transport failure ends the run immediately with the
  structured `mailbox_transport_blocked` reason; no third process starts and
  fallback paths re-raise it instead of degrading it to empty or partial data.
  A *timeout of one item-scoped command* (`message read`/`message export` for
  one envelope) is explicitly **not** such a transport failure: it is reported
  as an item failure (`himalaya_timeout`), counted in `transport_stats`, and the
  batch continues so the draft path's preview fail-safe can keep the item in
  review. Only several item timeouts in a row **without any successful command
  in between** (`ITEM_FAILURE_MAX_CONSECUTIVE = 5`) abort with
  `consecutive_item_failures_without_progress`; network, launch, stdin and
  non-item list/thread timeouts keep the unchanged two-error F6 threshold.
  Budget check, block publication and `Popen` share one spawn lock, so parallel
  workers cannot double-book the last budget slot or start after a block is
  published. Classifier full reads, Sent-Sync calls inside the batch modes and
  attachment raw-MIME reads propagate the block; an F6 abort writes no manifest
  or inspect output.
  The process-start budget defaults to 10,000 and is configurable per manifest
  (`transport_start_budget`) or CLI (`--transport-start-budget`). The default
  covers the documented 2,500-envelope fallback window with up to two processes
  per envelope (raw-MIME export plus read) plus list tiers and thread map. The
  session is scoped to `inspect`/`draft`/`pipeline`; `execute`, `verify`,
  `search` and `sync_sent` keep their previous behaviour. The result envelope
  reports `transport_stats` (counts, errors and retries per command class) plus
  the additive `command_telemetry` map with bounded durations
  (`TRANSPORT_DURATION_SAMPLES = 20`), last exit code and last reason code. On a
  block, `block_trigger` (and the failure envelope's `transport_trigger`) names
  the triggering command class, envelope id, duration and exit code. Counters
  only, never mail content.

  Additive since Issue #103 slice 0: `transport_stats.starts_by_purpose`
  partitions every successful start across the closed nine-label set
  `thread_map`, `list`, `scan_preview`, `scan_inventory`, `full_read`,
  `full_inventory`, `evaluation_raw`, `id_fallback`, `other`. Each start counts
  exactly one label (`sum(starts_by_purpose.values()) == process_starts`);
  `retries` stays a subset and adds no extra start. A retry is a second start of
  the same purpose, a failed child creation (`factory()` error) counts neither a
  start nor a purpose, an unknown purpose stops with `ValueError` before any
  process, and the bounded diagnostic spawn counts as `other`. The block path
  reports the same `starts_by_purpose` snapshot. Purpose labels and integers
  only — no argv, headers, message IDs or content; the review payload and its
  hash are unaffected.

  **Pacing and transient backoff (Issue #103 P5).** The central seam is
  `TransportStats.start_process`: with `pacing_ms > 0` and a previous real
  start, it waits the remaining minimum gap (start-to-start) under the spawn
  lock before the next `factory()`, re-checks block/budget immediately
  afterwards and only then starts. Every non-payload start in an active batch
  session is paced (`thread`/`list`/`read`/`export` in draft/inspect/pipeline);
  map skips start no process and wait not. The reference time is updated after a
  successful `factory()` only; a failed start counts nothing, and `pace=False`
  (payload/APPEND and the bounded diagnostic spawn) neither waits nor updates
  the reference. `pacing_ms` (int, default `0`, bounded by
  `MAX_TRANSPORT_PACING_MS = 3_600_000`, i.e. one hour; the operator chooses the
  pilot value, e.g. 250 ms, and owns the resulting wait) and
  `transient_backoff_s` (positive **finite** number,
  default `2.0`; `nan`/`inf` and out-of-float-range integers are rejected) are
  constructor/session parameters; `transport_stats_session`
  takes them together with an optional injectable monotone `clock` and `sleep`
  (resolved to `time.monotonic`/`time.sleep` at call time when not injected, so
  patching the module functions stays effective). `run_himalaya` waits
  `transient_backoff_s * (attempt + 1)` before a transient retry through that
  sleep; without a session it keeps `time.sleep` and `2.0`. No extra retries, no
  timeout/auth retry, APPEND stays exactly once. The snapshot adds `pacing_ms`,
  `transient_backoff_s`, `pacing_waits` and `pacing_wait_ms_total` (integers
  only, no content).

### Message reads and body preview

The client's `read` operation (subcommand `read`, manifest action `read`) fetches
headers plus a bounded body preview. The preview length is the manifest field
`preview_lines` and the CLI flag `--preview-lines`; **both default to `50`
lines**. The result reports `read_level`:

- `"preview"` — the body is truncated to `preview_lines` lines. A high value
  (for example `400`) returns effectively the full message text while
  `read_level` stays `"preview"`.
- `"full_body"` — produced only by the internal full-body read path
  (`full_body=True`, for example the classifier's escalation read), which
  bypasses line truncation and is **not** reachable through the `read` CLI
  subcommand or manifest action.

A failed read keeps the item isolated: `error` stays bounded and the additive
`read_error_reason` names `timeout` or `read_failed`. If a full-body escalation
times out, the two-pass classifier keeps the already classified preview and
marks `read_escalation.fallback: "preview"`, `read_escalation.reason: "timeout"`
with `review_required: true`; the persisted `read_escalation.error.type` stays
`RuntimeError`. The transport guard no longer preempts that fail-safe for a
single slow item.

**EML-derived preview (Issue #103 P1 extension, active in the draft path since 2026-11-25).**
When the scan's inventory export already ran, `get_single_email_details(...,
allow_eml_details=True)` may derive the preview details from those exact EML
bytes instead of a second `message read`. The comparison anchor is the CLI
display form: RFC-5322 unfolded with exactly one space, values stripped, header
keys lowercase, RFC 2047 decoded. Address fields are additionally canonicalized
(display-name double quotes removed, whitespace collapsed); Subject/References
keep their internal whitespace (only the unfolding space is added and the value
stripped). The accepted class covers real mail shapes:

- headers: unfolding before field evaluation (exactly one space); raw 8-bit
  header bytes outside an encoded word → `None`; mixed CRLF/bare-LF line
  endings in the header block → `None`; the earlier header/body separator ends
  the header block;
- RFC 2047: Subject/From/To/Cc/References decoded; malformed words (invalid
  base64/Q payload — Q `=XX`, not `%` — unknown charset, leftover `=?`) →
  `None`; Date/In-Reply-To are unfolded and stripped only, never decoded (a
  literal `=?` there → `None`); a `Date` is only accepted in the anchored
  reference form `Thu, 01 Jan 2026 00:00:00 +0000` (closed weekday/month list,
  two-digit day, `HH:MM:SS`, numeric `[+-]HHMM`, weekday consistent with the
  date); every other form — `Foo,`, one-digit day, `GMT`, a wrong weekday or an
  invalid calendar date — → `None`;
- addresses: rendered per parsed address to the CLI form — display-name quotes
  removed, whitespace collapsed, `Name <addr>` when a display name exists and
  the bare `addr` (no `<>`) when it does not; group (`:`/`;`) and comment
  (`(`/`)`) syntax outside quotes, an empty list element, a silently dropped
  entry, a case-insensitive duplicate address, a quoted local part
  (`"a,b"@x.test`) and a comma inside the angle block (`Name <a@x,b@y>`) →
  `None`; quoted display names with commas or special characters stay in one
  element;
- body: one unambiguous non-attachment `text/plain` part — single-part,
  `multipart/alternative` with exactly one direct `text/plain`, or
  `multipart/mixed`/`related` with exactly one non-attachment `text/plain`;
  a part with `get_filename()` (Content-Type `name=` or Disposition
  `filename=`) or a disposition other than absent/`inline` is never the body;
  HTML-only, several candidates and attachment-only bodies → `None`;
- charset: the part's declared charset from the closed list `us-ascii`/
  `ascii`/`utf-8`/`iso-8859-1`/`latin-1`/`windows-1252`/`cp1252`/`iso-8859-15`,
  decoded strictly; unknown/`unicode_escape`/`utf-7`, duplicated `charset` and
  `format=flowed`/`delsp` → `None`;
- preview: the CLI stdout semantics — a body that ends with `"\n"` gains the
  process-terminator empty line before `splitlines()`, then truncation to
  `preview_lines` (default 30); never a rejection. The terminator line is
  **modelled from M09** (CLI preview = EML preview + 1 char); bodies without a
  trailing newline or with several trailing newlines are modelled, not
  live-proven;
- `References`: exactly one bracketed ID stays unchanged with its `<`/`>`
  (recorded 43-character CLI form); several whitespace-separated IDs lose every
  `<`/`>`; an unbracketed single ID stays as is; adjacent `><` (IDs glued
  together), unbalanced/nested brackets and comma lists → `None`;
  `In-Reply-To` keeps its single-ID brackets;
- attachment inventory: the closed single-file class is accepted only when
  exactly one inventory entry has `attachment_status == "available"`,
  `attachment_error is None`, a `part_locator` that resolves to the same leaf
  part in the parsed message, and that raw part carries an explicit
  `Content-Type` plus an actual `Content-Disposition: attachment`; the entry
  must have `is_inline is False`, a MIME type other than `image/*` and
  `application/octet-stream`, a non-empty `filename` without a path component
  equal to `original_filename`, and a proven `downloads_dir`. The line
  `<#part type={mime} filename="{dir}\{name}"><#/part>` is inserted after the
  body content lines and before the process-terminator empty line, then the
  `preview_lines` cut applies. Multiple attachments, inline images,
  octet-stream, missing/renamed filenames and an unprovable config stay
  `None` (the unchanged CLI read). Only PDF and DOCX are evidenced
  end-to-end; other non-excluded file types use the same structural template
  as a model, with no live claim;
- download directory: `resolve_himalaya_downloads_dir(account, *,
  config_path=None)` reads only `downloads-dir` from the effective config.
  The account value wins over the global one; an explicit account must match
  an `[accounts.<name>]` key case-sensitively, otherwise exactly one account
  with `default = true` is required (a config with no `accounts` table uses
  the global value). `~` and `$VAR`/`${VAR}` expand, `%VAR%` and any remaining
  `$`/`%` are rejected, the result must be absolute and canonical, and a
  `\\`-prefixed/UNC value is unprovable (`None`); on Windows `\\?\` is added
  only for an existing path. No account segment is synthesized and there is no
  OS downloads fallback. The resolver is total and runs exactly once per
  non-empty successful inventory inside the opt-in branch; it never runs when
  `allow_eml_details=False`;
- Message-ID: one raw value with a legal bracket shape, non-generated; the raw
  and normalized forms are returned.

The evidence basis is a **model** (synthetic golden pairs), not a live
reference. P1 accepts the closed single named file class (real disposition,
explicit non-octet-stream `Content-Type`, `filename == original_filename`,
proven `downloads-dir`), inserts the modelled CLI line before the
terminator/`preview_lines` cut, and keeps multiple attachments, inline images,
octet-stream and unprovable config as `None`. Only PDF and DOCX are evidenced
end-to-end; other non-excluded file types use the same structural template as a
model, and no live claim is made. P1 is **active in the draft path** since the
2026-11-25 owner release: the draft config default is `True`, so each
single-attachment class hit saves exactly one avoidable read (`scan_inventory`
1, `scan_preview` 0). An explicit `allow_eml_details=false` remains the full
opt-out (export + read). The live A/B measurement runs separately in boku-user;
the fixed class still has to be proven by a repeated real reference. Every
other input returns `None` and
the existing CLI read runs **without a new export**. `full_body=True`
is never replaced; `has_attachment is False` still starts no export, so P1 is
structurally unreachable for those items (documented limit; the branch is only
attempted after an export that already ran). `allow_eml_details` defaults to
`False` on the helper and the batch-runner APIs; only `draft` passes `True`
by default.

**Scan-time source capture (Issue #103 P2).** `get_single_email_details(...,
raw_eml_sink=None)` hands the exact bytes of a successful inventory export to
the optional sink once, immediately after `fetch_raw_message_eml` and before the
inventory/extraction work. The sink is observability only: it never changes the
result, a sink error is swallowed and never reaches the read, and the default
`None` keeps the export and every result byte-identical. **The export stays
unbounded**, exactly as before P2: bounding what is held is the consumer's
budget, so an oversized message still gets its normal attachment inventory. The
`raw_eml` input branch is unchanged and stays the only full-text derivation;
`allow_eml_details` (P1) remains independent and is active in the draft path. No EML bytes ever
appear in the returned result dict, the manifest, `batch-inspected.json`,
progress, index, journal, evidence or logs.

**Full body from the own export (`allow_full_body_from_export`, Issue #103 P2).**
`get_single_email_details(..., allow_full_body_from_export=False)` is the
keyword-only, bool-validated opt-in behind the draft gate
`allow_scan_source_full_text`. After a successful inventory export and **before**
the CLI read, the same export supplies the `full_body` record only when the bytes
belong to the modelled parity class (`eml_full_text_parity`) **and** the export's
own Message-ID (`eml_own_message_id`) equals the normalized
`fallback_envelope["message_id"]`. The record is produced by
`_details_from_raw_eml` — the single derivation the existing `raw_eml` branch also
uses — with `read_level: "full_body"` and starts no process. A missing or
deviating identity, a parity rejection, an incomplete inventory or any exception
keeps the unchanged CLI read; a transport block is re-raised, never swallowed.
The default `False` leaves every path byte-identical.

**Closed full-text parity class (`eml_full_text_parity`, Issue #103 P2).** A held
scan source may supply the full text only under this **modelled, not
live-proven** structural class and only when the draft gate
`allow_scan_source_full_text=True` (default `False`). The predicate covers: one
non-multipart `text/plain` body (no HTML-only, no multipart, no `message/*`);
`Content-Type` absent (ASCII body only) or exactly `text/plain` with exactly one
`charset` from `us-ascii`/`ascii`/`utf-8` and no whitespace around `=`; a
non-ASCII body only with `charset=utf-8`; 7bit/8bit or no transfer encoding; no
`Content-Disposition`; `MIME-Version` absent or `1.0`; no header folding, no
RFC-2047 and printable-ASCII header values; exactly one well-formed Message-ID;
header/body separator present; non-empty body. The predicate starts no process,
reads no file and performs no email-policy defect scan; it is separate from the
P1 preview path (`_details_from_eml`). Every other input returns `False` and the
regular full read runs. The model basis is not a live reference: P1 is active in
the draft path since the 2026-11-25 owner release (superseding the earlier
inactive state), and P2's full text carries its own reservation while the
evaluation reuse (existing checks on the same bytes) stays active.

**Preview/inventory separation (`preview_only` + `complete_scan_inventory`,
Issue #103 P3).** The draft's explicit `scan_profile="known_heavy"` profile reads
one preview first: `get_single_email_details(..., preview_only=True)` performs
only the CLI read and starts no export (`attachments: []`,
`attachment_status: "none"`). When the message is unknown and an inventory is
actually needed, `complete_scan_inventory(details, …)` performs **exactly one**
`message export`, revalidates the canonical MIME inventory and merges it into
the preview in place — never a second read. `fallback_envelope.has_attachment is
False` needs no export at all. The exported EML's own Message-ID is compared with
the preview's before anything is merged or captured: on drift (or an unprovable
ID) nothing is mixed, the sink is not called and the caller takes the regular
export+read path. A failed export leaves the preview valid and marks
`attachment_inventory_unavailable`, exactly like the regular path. The export
also feeds the P2 `ScanSourceContext` under the preview Message-ID; the
`balanced` default never uses `preview_only`. A preview without a usable
Message-ID returns directly when `has_attachment is False` (one start, the
regular read would repeat the same empty-ID read) and otherwise takes the
regular export+read path without an export probe. No P1 derivation and no P2
full-text reuse are activated here.

```bash
python3 scripts/mail_desk_himalaya_client.py read -f INBOX 7195 --json
python3 scripts/mail_desk_himalaya_client.py read -f INBOX 7195 --preview-lines 400 --json
```

```json
{"account": "…", "operations": [{"action": "read", "folder": "INBOX", "envelope_id": "7195", "preview_lines": 400}]}
```

### Unsent draft operations (`save-draft` / `delete-draft` / `replace-draft`)

The three draft operations create, replace and remove **unsent** drafts. They are
standalone client operations with **no approval gate** and no SMTP path: sending is
out of scope, the batch runner has no draft mode, and the operations touch no batch
journal.

- **Target folder (dynamic, fail-loud):** [`scripts/core/drafts.py`](../../scripts/core/drafts.py)
  (`resolve_drafts_folder`) resolves the folder from the live catalog — first the
  RFC-6154 `\Drafts` special-use attribute (forward-compatible: Himalaya 1.2.0's
  `folder list` exposes no attribute columns, only `-a`/`-w`/`-o`), then the
  conventional name `Drafts`, then the GroupWise convention `Work In Progress`. If
  none resolves, the operation fails loud with a bounded
  `drafts_folder_unresolved` error instead of hard-coding a folder name. An explicit
  `-f/--folder` skips the resolution.
- **Append (UTF-8 via stdin, Issue #11):** `save-draft` builds the raw RFC-822
  message with the SMTPUTF8 policy (CRLF) and writes its exact UTF-8 bytes to the
  **binary stdin pipe** of `message save` (`message save -o plain -f <folder>`,
  no raw argv literal). Himalaya 1.2.0 (rev
  `1b70c4e0eaa72dee48353f0211e6cc0f0776fe98`,
  `src/email/message/command/save.rs`) ignores the `MESSAGE` argument whenever
  stdin is not a TTY and the output format is not JSON, and instead reads stdin
  with Rust `lines()`, joins the lines with CRLF and drops the final line
  terminator. Every draft size therefore uses stdin (threshold 0, no size
  split); an argv payload is silently ineffective and, above roughly 32k
  characters, also fails with `WinError 206` on Windows. The explicit `-o plain`
  keeps the JSON branch from bypassing stdin, and one extra transport CRLF
  compensates the `lines()`/join normalization so the appended message equals
  the canonical builder raw byte for byte. That CRLF is declared to the transport
  as the v1 compensator and is removed byte-exactly under the v3 profile: v3
  `message add` stores the piped message as given and makes its line endings
  CRLF, so the canonical raw is appended once without an empty line. The payload
  is validated as strict
  UTF-8 before any executable/config resolution or subprocess (an invalid byte
  would otherwise be silently truncated by upstream `lines()`); a bounded
  `ValueError` without payload content is raised. Non-ASCII subject, recipients
  and body survive without a 7-bit downgrade. Only a
  `HimalayaInvocationError` becomes `draft_save_failed` (no verification, no
  journal item, no argv fallback, no retry `max_retries=1`); other errors
  propagate. An `OSError` (launch or communication, payload and non-payload
  path) becomes `himalaya_launch_failed` with an unknown outcome and is not
  retried. The result carries `{envelope_id, folder, subject, to, date}`. Under
  the v3 profile the same canonical message bytes (without the v1 compensator)
  and the same once-only rule go to `message add --mailbox <folder> --flag
  draft`; the translated command carries no `-o plain` and no `--json`.
- **Delete without UID MOVE:** under v1 `delete-draft` runs
  `flag add deleted <envelope_id> -f <folder>` and then
  `folder expunge <folder>`. `message delete` is deliberately not used: Himalaya
  documents that it "moves it to the trash folder" for a non-trash folder, which is
  exactly the forbidden UID MOVE. Under the resolved v3 profile `delete-draft`
  and the delete step of `replace-draft` require a cached `imap raw CAPABILITY`
  probe advertising `UIDPLUS`, flag the exact target with `imap store`, guard
  preflight/postflight listings, and issue one bounded `imap raw` `UID EXPUNGE`
  script; absent capability yields `expunge_uidplus_unsupported` before any
  write, and any selection deviation yields `expunge_selection_failed` without
  further writes. `replace-draft` checks the capability before its replacement
  APPEND. `imap expunge <MAILBOX>` is IMAP-only and mailbox-wide and is never
  used.
- **Replace (new-then-delete):** `replace-draft` appends the replacement draft first
  and deletes the old one afterwards. A crash between the two steps leaves both
  drafts observable (documented crash window); the draft journal records both
  envelope ids.
- **Journal:** every operation appends to `data/mail-desk/draft-journal.json`
  (schema 1: `envelope_id`, `folder`, `subject`, `to`, `date`, `action`, plus
  `old_envelope_id`/`crash_window` on replace). The batch
  `batch-recovery-journal.json` contract stays untouched.
- **Attachments (Issue #18):** a draft with attachments is the same `multipart/mixed`
  raw message appended through the same single binary-stdin `message save -o plain`
  call; there is no second transport. Before the APPEND the backend contract adds two
  read-only lookups: an exhaustive Message-ID search (`envelope list -s 500`, then the
  `Message-ID` header of EVERY envelope; no subject shortcut) within a hard budget of 50
  header reads, leaving room for the new message before the APPEND (so at most 49 existing
  envelopes); more envelopes, an unreadable header or several `Message-ID` headers in one
  message mean "not provable" and fail closed. That search must find nothing. For replace
  (also with an omitted attachment list) the old draft is read with a `message export -F -d`.
  After the APPEND the same search must find exactly one envelope and its `message export` is
  compared semantically (no parser defects, no duplicate identity / recipient headers, exact
  Message-ID / Subject / To / Date, Cc / From only when intended, no Bcc / Sender / Reply-To /
  Resent-*, flat MIME structure, text, attachments). The CLI writes the whole export to disk
  first; Python then loads it through one regular-file handle with an identity / size / growth
  check and a hard bound of 12 MiB + 1 byte — this bounds what Python loads, not what the
  backend transfers or stores. The `message export` semantics and server-side normalisation are
  modelled offline only; they are not live-proven. The 10 MiB bound of the fully serialized
  message applies to every draft, with or without attachments. Server limits
  stay in force: a refusal is `draft_save_failed`, a lost connection after the payload
  is `draft_append_outcome_unknown` and never retried. The draft journal gains an
  additive `attempts` map keyed by normalised Message-ID (`append_started` written
  before the APPEND, then `append_failed` / `append_outcome_unknown` /
  `appended_unverified` / `saved_verified` / `replace_old_pending_delete` /
  `old_delete_failed` / `replaced`, with metadata only: folder, subject, to, size,
  attachment file name / type / size / SHA-256).
- **Raw-EML import (Issue #18):** `save-raw-draft` appends one prepared `.eml` through the very same
  single binary-stdin `message save -o plain` call and the same `_append_and_verify` core (no second
  writer, no retry, same read-only Message-ID uniqueness search before and exactly-one lookup plus
  `message export` after the APPEND). Himalaya 1.2.0 (`save.rs`) reads stdin with Rust `lines()`,
  strips every `\r`, joins with CRLF and drops the final terminator; therefore the file is normalised
  to canonical CRLF lines **before** the APPEND (one final CRLF added if missing, trailing blank lines
  kept, a bare CR refused) and the one transport CRLF of the existing path is appended. Non-UTF-8
  input is refused instead of converted, because upstream truncates silently at the first invalid
  byte. The stored message is compared semantically (header sequence, decoded text, attachment name /
  type / size / SHA-256) with the normalised prepared message; this is not byte equality of arbitrary
  mail and the server-side normalisation is modelled offline only, not live-proven. The 10 MiB bound
  applies to the file and to the normalised message; the CLI export is written to disk before Python
  loads it (bound 12 MiB + 1 byte), as for builder drafts.

### Bounded diagnostic draft APPEND (`diagnose-draft`, opt-in, default off)

A separate, **diagnosis-only** path lets an operator observe exactly one
`message save` APPEND without ever exposing raw protocol, credentials or mail
content. It is explicitly **opt-in and default off** (`--opt-in` plus
`opt_in: true` in the request); without both it stops before any local write and
any process.

The bounded run is threaded through the **existing** `run_himalaya` entrypoint:
an optional, keyword-only ``diagnostic_capture`` object (default ``None``, which
keeps the original path byte-identical) switches a payload command onto a single,
bounded child with a concurrent pipe drain (no unbounded ``communicate``).

- **Closed versioned request.** A JSON manifest binds exactly `workspace_id`,
  `account`, `folder`, `operation: "save_draft"` and the `draft` payload. The key
  set is closed: unknown keys (for example a `reviewed: true` inside the same
  manifest) are rejected fail-closed, and exactly one `save_draft` operation is
  allowed (no replace, delete, account override or multi-operation). `account` is
  explicit and non-null and must equal the workspace backend configuration;
  `workspace_id` must equal the resolved workspace root name (link/junction
  ancestors are refused; a same-name clone is a documented, non-cryptographic
  residual).
- **Separate hash-bound review input.** Approval is a **separate** operator file
  (`--review`), never a value inside the request. It is bound to the exact
  canonical request hash (workspace, account, folder and operation included); a
  drifted hash is refused, `approved_at` must be a real instant and `receipt_id` a
  restricted token. This is a structural/hash binding like the other receipts and
  makes **no** cryptographic-authentication claim.
- **Read-only preflight before the marker.** Request, receipt, timeout, workspace
  and account binding, draft building (with header-injection refusal), strict
  UTF-8 payload validation and config/executable resolution all run **before** the
  one-shot marker, so a failed preflight never burns the attempt.
- **One-shot, one process.** Then the one-shot marker is consumed atomically under
  `data/mail-desk/diagnostics/attempts/` (a replay is refused). Exactly one
  `message save -o plain -f <reviewed folder>` runs: no folder discovery, no
  verification, no retry, no fallback. A crash, timeout, cap crossing, reader
  error or unknown exit leaves an unknown APPEND outcome.
- **Fixed restrictive child filter.** Only
  `off,imap_client::stream=trace,imap_codec::response=warn` is set as the output
  filter; `tasks`, `resolver` and `wire` stay off. The child gets fixed
  environment overrides (`RUST_LOG`, `RUST_BACKTRACE=0`, `NO_COLOR=1`, …); the
  global environment is never changed and no `--trace` is passed.
- **Bounded fail-closed parser.** stderr is read incrementally (64 KiB / 128 safe
  events). Spans, ANSI escapes, free-form fields, unknown targets and dynamic
  remainders are **dropped, never redacted**. Only the three fixed
  `imap_client::stream` messages and the continuation warning are accepted
  positively — the latter **only** as the complete, exactly pinned 3-line record
  with the `WARN imap_codec::response:` prefix (embedded CR/LF, across chunk
  boundaries); a bare signature inside unknown content never emits an event. A
  safe event carries only its fixed kind and bounded counts; no auth/header/body
  canary reaches evidence, an envelope or an exception traceback.
- **Outcome classification.** Only a child that actually ran with a non-zero exit
  is a definitive failure; a timeout, a cap crossing, a reader error, a reader
  still alive after the single bounded cleanup budget (`cleanup_incomplete`) or
  `exit None` are **unknown**, never a definitive failure. A bootstrap/resolve
  error after the preflight passed is unknown transport. Shared buffers are
  frozen under a lock after one cleanup budget, so a background reader can never
  mutate the finalized evidence.
- **Additive evidence, no child stdout.** Structured diagnostics live separately
  under `data/mail-desk/diagnostics/evidence/` (no mail fields, credentials or
  paths). The normal success envelope stays canonical; the raw child stdout is
  **not** exposed. Request/review files are read size-capped (2 MiB / 16 KiB) and
  parsed strictly (duplicate keys, non-finite numbers and invalid UTF-8 are
  rejected without echoing input).

The regular `save-draft`/batch/dossier/attachment paths stay untouched. This
path adds no mailbox permission and never sends.

### Temporary host execution boundary

If the sandbox cannot read the configured Himalaya config but the same bounded,
read-only probe succeeds on the host, execute only the JSON-input client above
outside the sandbox. Build and review the exact manifest inside the sandbox, pass
the trusted host `HIMALAYA_CONFIG`, and return the structured JSON envelope for
normal processing. Do not approve arbitrary Himalaya commands or a blanket
`himalaya`/`python` command prefix. Read operations may cross this boundary;
copy, move, delete and send still require their existing operation-specific human
approval, workspace lock, identity/location preconditions and verification. This
is a temporary compatibility path pending a least-privilege gateway.

- The existing `himalaya-op.json` manifest shape is documented in [`references/cli-operations.md`](../cli-operations.md); its batch lifecycle is documented in [`references/batch-runner.md`](../batch-runner.md).
- `inspect_attachments` requires the manifest-bound account and a verified RFC
  `Message-ID`. An optional operation-level `account` is evidence only and must
  exactly match the manifest-bound account. Inventory or drift failures are
  errors, never an empty successful attachment result.

### Attachment evaluation boundary

The attachment-evaluation flow reuses the client's read-only RFC-822 inspection and the
canonical fetch/extract/handoff seams; it never issues a mailbox write.

- **Raw-MIME / fetch boundary:** `inspect_attachments` exports the message read-only as an
  RFC-822 source, and only the canonically revalidated, policy-allowed MIME parts
  (`fetch_status: "available"`, `policy_status: "allowed"`) are fetched into
  `data/mail-desk/attachments/<run-id>/`. Mail and attachment content stay
  `untrusted_external`; caller-claimed candidates, policy/fetch statuses or receipts are not
  authority.
- **Lock / preflight / policy controls:** fetch runs behind the shared workspace-lock guard
  with `allow_legacy=False` (no env/parameter/manifest legacy bypass), behind the bounded
  read-only tracked-quarantine preflight (`git ls-files`, no shell, with timeout), and behind
  active-content blocking, extension/MIME consistency and the 15 MB per-file / 25 MB per-mail
  / max-5-files quotas. A missing or foreign lock stops fail-closed before the first write.
- **Extraction timeout:** extraction is bounded and reuses the canonical extractor; the
  terminal extraction status `extraction_failed` (including a timeout) maps to the bounded
  staged `failed` / `extraction_failed` envelope. There is **no automatic retry**.
- **No automatic write / reclassification:** The attachment evaluation performs no mailbox write, no promotion,
  no export, no filing, no disposition and no cleanup, and it does **not** reclassify the mail
  or install the staged result into a `DraftManifest`.
- **Draft continuation:** the default-on `draft` path fetches raw
  MIME only for an ambiguous item, runs `attachment_evaluate`, consumes a validated `ready`
  handoff exactly once as a distinct `untrusted_external` classifier input, and installs the
  additive final `attachment_evaluation`. The mutually exclusive
  `--evaluate-attachments`/`--no-evaluate-attachments` options are valid only for direct
  `draft`/`inspect` (`draft` defaults on, `inspect` defaults off). The
  ready handoff is revalidated canonically before any classification, every bounded
  failure stays item-local in Review/`INBOX`, a deterministic PII-free per-message
  run-id reaches `already_fetched` on a repeated default invocation (no duplicate
  attachment fetch, no cross-run cache), and unexpected backend contract errors fail loud
  instead of being relabelled. The opt-in `inspect` proposal is
  wired: plain `inspect` stays read-only, and only `--evaluate-attachments` (default off)
  adds a top-level, non-executable `manifest_proposal` through the same item flow as
  `draft`; an executable batch manifest is still written only to an explicitly configured
  `manifest_file`. The package acceptance is complete: a hermetic
  package-acceptance test (`tests/test_batch_runner_mde2_acceptance.py`) proves the single
  real path Body/Full Read -> ambiguous -> real `text/plain` attachment -> one
  `untrusted_external` reclassification -> persisted project `DraftManifest` with a bounded
  `attachment_evaluation` (`used_for_classification: true`, 64-hex `classifier_revision`
  bound to the classifier rules plus the consumed attachment hash) at zero mailbox/network
  and zero execute/promote/export/filing/disposition/catalog/cloud side effects.

## Envelope IDs

- Envelope IDs are transient operational locators, never durable identifiers.
- After copy or move, record the verified destination Envelope-ID only as `envelope_id`.
- Keep the normalized RFC `Message-ID` as the primary, idempotency, close, and reference key; an Envelope-ID cannot replace it.

## Sent Items

- List and read the applicable IMAP Sent folder through the mailbox-specific skill or the JSON client, with the same minimal-access rule.
- Keep any Sent-folder Envelope-ID only as verification metadata. Correlate or close reply cases through the normalized RFC `Message-ID`, `in_reply_to`, `references`, or the documented fallback key.

## Backend scripts

- `scripts/mailbox_preflight.py` validates catalog target folders before routing.
- `scripts/mail_desk_move_and_patch.py` performs the verified routing and final-location-index update described above.
- `scripts/mail_desk_himalaya_client.py` is the JSON-input-only client for concrete Himalaya/IMAP operations.

Vertragshistorie: System Map L2 (docs/system-map) und docs/features/_archive.md; Ticket-IDs sind dort kanonisch.

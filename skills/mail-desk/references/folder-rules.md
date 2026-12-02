# mail-desk Routing Rules

## Source of truth

Folder names come from the workspace catalogs:

- `memory/references/projects/projects.json` → `project.mailbox_folder`
- `memory/references/topics/topics.json` → `topic.mailbox_folder`

Do not invent permanent folder names if a catalog entry exists. If a catalog entry is wrong or missing, use review instead of silent correction.

## Routing targets

| Situation | Target |
|---|---|
| Project + needs reply | `<project.mailbox_folder>/_Needs-Reply` |
| Topic + needs reply | `<topic.mailbox_folder>/_Needs-Reply` |
| Project, no reply | `<project.mailbox_folder>` |
| Topic, no reply | `<topic.mailbox_folder>` |
| Unclear + needs reply | `INBOX/_Needs-Reply` or review |
| Unclear, no reply | leave in INBOX + review |
| Spam quarantine notification, no legit signal visible in listed quarantined mail | `Junk` |
| Spam quarantine notification, plausible legit signal visible in listed quarantined mail | leave in `INBOX` + review |
| Newsletter-suppressed (topic/project `do_not_route_if` matches `newsletter` in subject/headers) | `Newsletter` (`copy_as_move`); review only if another strong candidate exists |
| Other `do_not_route_if` suppression (`no-reply`, `mailing list`, automatic replies) | leave in `INBOX` + review |
| Contact shared by several projects + generic subject + neutral/tied body | leave in `INBOX` + review (`ambiguous_contact_generic_subject`) |

## Suppression (do_not_route_if)

Catalog entries can declare `do_not_route_if` predicates (project and topic level). A
declared predicate that matches the mail's subject or header signals (subject, from, to,
cc — never body text) suppresses that candidate; suppressed candidates are surfaced as
`decision.suppressed_candidates[]` (catalog data: `kind`, `id`, `suppression_reason`) and
never silently dropped. The emitted list is bounded: it carries at most the first 3 rows
plus `decision.suppressed_count` with the total, so a large suppressed catalog set cannot
bloat a draft manifest or envelope; the do-not-route decision itself always evaluates the
complete list. A `mailing list` declaration intentionally still suppresses on a
subject that literally contains the phrase "mailing list"; the bare `list.` token matches
only from/to headers, never the subject. Newsletter-suppressed mails map deterministically
to the `Newsletter` folder (`copy_as_move`, `review_required: false`) unless a strong
non-suppressed candidate wins; all other suppressions keep the mail in `INBOX` with a
review reason. Thread (parent-folder) inheritance never consults `do_not_route_if`.

`keep_in_folder` (with `target_folder: INBOX`) is the retention action behind the
`leave in INBOX` rows above: the mail stays in its source folder and no mailbox write
occurs.

## Contact ambiguity under a generic subject

When an external sender/recipient contact belongs to more than one non-suppressed
project and the subject names none of them, a pure contact hit is not a routing
decision. The body/preview is the arbiter: project keywords, other catalog contacts
(coordinator/consortium, email or full name), project domains and project
kuerzel/id/aliases.
Exactly one project with such a signal wins; a neutral body or a tie leaves the mail in
`INBOX` with `review_required: true` and review reason
`ambiguous_contact_generic_subject`. The shared person's own email/name never counts
as a discriminator, and a project code/alias in the subject keeps its normal
precedence. This is also a mandatory manual review focus for generic subjects
(`QUESTIONNAIRE INFORMATION`, `DATES AND DEADLINES`, `Update`, `Meeting`, `Report`),
including accelerated/autonomous runs. If the same mail also carries a
newsletter-suppressed catalog candidate, the contact ambiguity review takes precedence:
the mail stays in `INBOX`, not in the `Newsletter` mapping.

## Backend mapping

The catalog names above describe the intended business target. Both supported backends are equal first-class realizations of the single Reply-Routing invariant: when `needs_reply=true`, the mail MUST remain in `INBOX` (`review_required: true`) until verifiable reply evidence exists (own `SENT` message in the same thread, newer than the original mail, addressed to sender or `Reply-To`, and not a pure forward). Topic/project attribution (assigning a target label or category) is distinct from archiving / removing `INBOX`, which is prohibited until reply evidence is verified.

- **Gmail:**
  - An agreed Gmail label plus an explicit Inbox state (`INBOX` label removal = archive).
  - Bulk queries MUST exclude `-label:Mail-Desk/review-required -label:inbox-review`.
  - Never strip `INBOX` when `review_required: true`; always enforce Verify-by-Readback before `INBOX` removal.
- **Himalaya / IMAP:**
  - A target folder plus mandatory `final-location-index.json` tracking.

Read the selected adapter under `references/backends/` for command syntax, safety constraints, and final-location verification.

## Missing folders

If a target folder is missing:

1. Do not silently route elsewhere unless the user gave a rule.
2. Add `pending-review.jsonl` entry with `reason="missing_folder"`.
3. If the missing folder is structurally expected, ask whether to create it or update the catalog.

## Needs-Reply child folders

`_Needs-Reply` is derived from the parent `mailbox_folder`. It is not stored as a separate catalog field.

Examples:

- `Projekte/MESHE` → `Projekte/MESHE/_Needs-Reply`
- `Themen/AIxLLL` → `Themen/AIxLLL/_Needs-Reply`

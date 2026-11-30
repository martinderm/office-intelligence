# Sent-Items-Handoff, Ledger-Outcome und Konsum-Adapter (`mail-desk`)

**Ausnahme Sent-Items (Issue #88):** Der No-op bei `inbox_zero` gilt für die
Synthese-Phase nur, wenn der vorangehende `sync-sent` ein bekannt leeres Handoff
meldet (`handoff.pending_count == 0` bei `handoff.state` `none`/`written`; Datei
`data/mail-desk/new-sent-items.json`). **Blockiert – weder Synthese starten noch
No-op** – bei `handoff.state` `unknown`/`invalid` oder `pending_count: null`;
Ursache manuell beheben. Neue ausgehende Mails sind Primärevidenz, auch bei leerer Inbox. Das Bundle liefert nur den
deterministischen Teil: `new_count`/`new_items[]` im Envelope, den atomaren,
begrenzten (200 Items) Handoff und das Konsum-/Dedupe-Ledger
`sent-synthesis-ledger.jsonl` mit Thread-Ankern ([`log-schema.md`](log-schema.md#new-sent-itemsjson-synthese-handoff-issue-88)).
Ein unkonsumiertes Handoff wird nie überschrieben: weitere neue Items scheitern mit
`handoff_pending` (Exit ≠ 0, nichts indexiert, Handoff byte-gleich), bis der Consumer sie ins Ledger
übernommen hat; ein inkonsistenter oder übergroßer Handoff oder ein schemaverletzendes Ledger ergibt
`handoff_invalid`/`ledger_invalid`, statische Aliase von Index/Ledger oder `<datei>.torn`-Sidecars
`sent_index_alias_invalid`/`ledger_alias_invalid`/`handoff_alias_invalid` (Preflight vor Index-/State-Nutzung,
Mailbox-Read und Handoff/Index, jeweils inkl. `.torn`-Sidecar; keine automatische Löschung, Rerun ohne Reparatur scheitert gleich;
`alias_kind: unverifiable` bei Permission/IO ebenfalls fail-closed; `handoff.file` bleibt der Handoff-Pfad,
`alias_file` separat; der Classifier propagiert Index-Alias statt `needs_reply: true`), ein Manifest mit
ungültigem `count` oder fehlender Bindung
`sync_invalid_count`/`backend_binding`. Mehr als 200 neue Items werden in 200er-Batches committet (älteste
zuerst, Rest nach Ledger-Konsum; `truncated`/Recovery, kein Skip/Verlust); Recovery eines Tages nur über
`sync_sent_items_by_dates_report(..., include_next_day=False)` (int-/Singular-API melden `handoff_deferred`; nicht
`sync_sent_items(dates=[D])`, das D+1 liest; kein `--sync-sent N`/`count`). Seiten werden bis zur
kurzen/leeren Seite paginiert; nur der klassifizierte `HimalayaInvocationError`/`himalaya_command_failed` mit
exakt „envelope page out of bound“ ab Seite 2 beendet (offline nicht verifizierte **Annahme**), sonst/ nach
`max_pages` volle Seiten verweigern
(`sent_window_truncated`, kein Watermark-Advance). Ein fehlender State bei bestehendem Index ist in allen
Einstiegen fail-closed; ein verifiziertes `since` ist der exakte Start (nie der Watermark). `count` ist ein
Item-Budget (schon der erste nichtleere Tag über Budget stoppt), `truncated`/`coverage_*` plus Recovery; der
Erstlauf persistiert `initial_start` in `sent-sync-state.json`, jede Rückspulung (explizite Daten/`since`/Legacy)
vor Handoff/Index; `covered_through` rückt nur über zusammenhängende angeforderte Tage und nie über heute/
Punktabfragen vor. Source-Fenster statt Header-Datum bestimmt Grenzen; das Legacy-Marker-File wird
non-destruktiv migriert. `since` springt nie über offene
Coverage; future `since`, `since` mit Zeitanteil, future `initial_start`/`covered_through`, malformed/null-both
State werden vor jedem Read/Write abgewiesen; jeder originale State/Marker wird vor Merge geprüft,
`covered_through` gleich heute vor dem Read auf gestern zurückgesetzt. Altbestand `initial_start:null` mit
`covered_through` ist nicht sicher migrierbar und fail-closed (`unsafe_null_initial_migration`; Wasserzeichen
beweist keine lückenlose Untergrenze); eine bloße Quarantäne reicht nicht. Fehlt bei bestehendem Index jede
State-Datei, fail-closed `sent_initial_state_required` in **allen** Einstiegen und unabhängig von einem
parsebaren `at`; nur ein verifiziertes `since` (exakter Start, nie `min(Watermark, since)`) oder ein
wiederhergestellter valider State erlaubt den Resync, datierte APIs reichen `since` durch. Recovery bevorzugt
über den Wrapper `sync-sent --since ... --account ...` (maschinelle Lease-Prüfung vor Read/Write,
stdin-Manifest); nur ohne Wrapper direkt mit `--input`/`--stdin`, explizitem Account, ohne `--sync-sent` und
unter derselben gehaltenen/verifizierten Lease. Ein jüngeres `since` wird nicht angewendet und meldet
`since_ignored`, `since_ignored_reason` und `effective_coverage_start`. Nur autorisierte
Reparatur/Quarantäne mit validem Schema-JSON, keine autonome Löschung. Ungültige Header werden beim optionalen Draft-Sent-Sync nur als echte ISO-/RFC-2822-Daten
akzeptiert (kein Fallback 2026-01-01); der Draft-Pfad schluckt nicht-Alias-Fehler wie bisher, propagiert aber
statische `sent_index_alias_invalid`/`ledger_alias_invalid`/`handoff_alias_invalid`. In
Fehler-Envelopes unterscheidet `write_state` `none`/`state`/`unknown` (`partial` reserviert); bei `unknown`
(Schreibfehler) ist `new_count: null`, weil der Plattenstand unverifiziert ist. Der Consumer liest ausschließlich über
`core.sent_handoff.load_pending_handoff` (validiert, frisch gegen das aktuelle Ledger verankert,
Vorfahren zuerst) und schreibt über `record_synthesized`. Die Synthese selbst und das
Ledger-Schreiben gehören der Consumer-Pipeline, nicht dem Bundle.

**Ledger-Outcome, Legacy-Import und Crash-Idempotenz (Issue #107):** Jede Ledger-Zeile trägt optional
`outcome` (`synthesized`/`no_evidence`), `source` (`synthesis`/`legacy_import`), `reason_code` und `evid_id`;
eine Altzeile ohne `outcome`/`source` gilt unverändert als `synthesized`/`synthesis` (Schema 1 bleibt, alte
Reader lehnen neue Felder fail-closed ab – Bundle-Pin vor dem ersten erweiterten Write prüfen).
`record_no_evidence(data_dir, items, reason_code=...)` konsumiert mit Begründungscode, aber **ohne**
Vorgang/EVID/Thread-Anker; `no_evidence` wird nie zum Anker für spätere Replies. Ein wiederholter
`record_synthesized`-Aufruf darf optionale `vorgang_ref`/`evid_id` weglassen (Wildcard gegen die dauerhafte
Zeile); abgeleitete Werte aus späteren Thread-Ankern brechen alte No-ops nicht, explizit widersprüchliche
Werte bleiben `ledger_conflict`. Neue Appends, Import und
Recovery prüfen alle Ledger-Zeilen einer Message-ID und stoppen bei Konflikt (`ledger_conflict`), statt
First-line-wins einen Konflikt verdecken zu lassen. Der Legacy-Import ist zweistufig:
`build_legacy_import_plan` (rein lesend, Konfliktbericht inkl. `evid_shared_conflict`, deterministischer
`plan_id` aus Target-Fingerprint + normalisiertem Inventar + aktuellen Ledger-/Handoff-Bytes; keine absoluten
Pfade im Report) und `apply_legacy_import(..., approval=plan_id)` unter verifizierter Lease und Bindung an
exakt `<workspace>/data/mail-desk`; ein Token von Workspace A ist für B stale. Konflikte, fehlende Triade,
fremder Workspace/Traversal/Symlink oder ein veralteter Token schreiben nichts, ein Teilimport wird über einen
frischen Dry-run idempotent fortgesetzt, keine Report-Sonderdatei. Nach einem Crash zwischen dauerhafter
Promotion und Ledger-Zeile prüft `core.sent_ledger.recover_promotion(...)` das exakte Tripel `message_id` +
`vorgang_ref` + `EVID-ID` inklusive Teil-/Mehrdeutigkeitskonflikten; konkurrierende Evidence mit derselben
EVID-ID aber fehlender `message_id` stoppt (`promotion_recovery_incomplete`), die globale EVID-Prüfung läuft
vor dem `already_consumed`-No-op. Genau ein Evidence-Treffer und keine widersprüchliche Ledger-Zeile ⇒
höchstens eine Zeile nachtragen, sonst stoppen. Ein aufgelöster Thread-Anker mit anderem nichtleerem Vorgang
stoppt mit `promotion_anchor_conflict` (kein `follow_up` auf einen fremden Vorgang). Details und CLI:
[`sent-ledger-migration.md`](sent-ledger-migration.md).

**Konsum-Adapter (Issue #88):** `scripts/mail_desk_sent_ledger.py` ist auch der offline getestete
Consumer-Einstieg (keine zweite Adapter-CLI). `pending` liest rein lesend die offene Sicht als stabile
JSON-Envelope mit Zählern und gekürzten SHA-256-Referenzen (`item_ref`, `thread_ref`, `waits_for`;
**keine** Anonymisierung, keine Unumkehrbarkeits-Zusage),
`handoff_state` (`none`/`pending`, nie `written`), `handoff_present`/`handoff_item_count` (fehlende vs.
leere Datei; `handoff_item_count > 0` bei `pending_count: 0` sind konsumierte Reste und blockieren den
Sync nicht), `consumed_ignored`, `consumed_outcomes`/`consumed_sources` (auch `no_evidence` und
`legacy_import`) und `ledger`; Betreff, Adressen, Datum, Envelope-ID und rohe Message-IDs fehlen. Der
Körperleseweg ist ein ausdrücklich **offener Gate** (kein freigegebener `read`-Aufruf), bis ein
geprüftes JSON-Manifest mit Account-/Ordner-/Envelope-/Message-ID-Bindung vorliegt. Mit
`--account` prüft `pending` jedes offene Item gegen die Workspace-Bindung (`mailbox_mismatch` stoppt die
ganze Runde). `record` appendet genau eine Zeile (Append = Konsum): Lease **und** Bindung an
`<workspace>/data/mail-desk` werden vor dem ersten Write verifiziert, `synthesized` braucht eine exakte
`vorgang_ref` (optional `evid_id`, keine fremde EVID-Bindung), `no_evidence` einen schema-gültigen
Begründungscode ohne Anker. Die frische Ankerreferenz wird unmittelbar vor dem Append gegen **alle**
Ledger-Zeilen geprüft (`anchor_conflict`, `anchor_ambiguous`, `reference_anchor_unresolved`,
`handoff_metadata_incomplete`); der Anker-Gate läuft nur für `synthesized`, `no_evidence` hat keinen.
`--account` ist bei `record` optional und das Gate dann Consumer-Pflicht
(die SOP setzt es immer). Eine passende bereits dauerhafte Identität ist ein No-op
(`already_consumed`), eine abweichende `ledger_conflict`. `consume` ist der dünne
Batch-Pfad: Der Consumer liefert seine bereits getroffene Auswertung als
Evaluationsdokument (`kind: mail-desk.sent-evaluation`, je Item `synthesized`/
`no_evidence`/`not_evaluated`); das Bundle appendet nur `synthesized`/`no_evidence`
über dieselben Gates wie `record` und lässt `not_evaluated` ausdrücklich offen.
Das Dokument wird vor dem ersten Write vollständig validiert (doppelte Ziele,
widersprüchliche dauerhafte Identität, mehrfach gebundene EVID-ID stoppen);
offene Vorfahren werden zurückgestellt, ein fachlicher Item-Konflikt endet als
`consume_blocked` (Exit 2, frühere Appends bleiben dauerhaft, Rerun idempotent).
`pending_before`/`pending_after` und `handoff_unchanged` stehen im Envelope;
`--dry-run` nimmt keine Lease und schreibt nichts. Der Consumer behält damit nur
die inhaltliche Auswertung, keine eigene Ledger-Schreiblogik.
`crash-check` klassifiziert rein lesend die
exakte Triade als `unique`/`absent` (Exit 0) oder `conflict` (Fehler-Envelope, Exit 2, nie
`success: true`) und prüft mit Handoff-/Evidence-Metadaten alle Anker
(`promotion_anchor_conflict`, `promotion_anchor_ambiguous`, `promotion_anchor_unresolved`,
`handoff_metadata_incomplete`, `promotion_metadata_conflict`, `promotion_metadata_invalid`); ein offener
Vorfahre ist `ancestor_pending`, und `safe_to_append` ist nur bei eindeutiger
Evidence, fehlender Ledger-Zeile und konsistentem Anker **ohne offenen Vorfahren** `true`; es ersetzt
`recover-promotion` nicht.
`inventory-legacy` und `inventory-promotion` sind die deklarierten, rein lesenden
Inventarwerkzeuge (F21): festes Schema, keine Lease und keine Writes, Zielbindung an
`<workspace>/data/mail-desk`, nur Zähler, Status-/Klassifikationsverteilung, Schemafelder und
gekürzte SHA-256-Referenzen (keine rohen Message-IDs/Vorgänge/EVID-IDs/Thread-Werte).
Gekürzte Hash-Referenzen sind **keine** Anonymisierung und keine Unumkehrbarkeits-Zusage;
sie sind personenbezogen zu behandeln. Der Promotion-Report meldet `conflict_free` und
`issue_counts` je Issue-Typ (`classification`: `duplicate_message_id` vor `shared_evid`) und
verlangt bei Konflikten zuerst deren Auflösung. Ein Schemaverstoß endet fail-closed als
`legacy_inventory_invalid` bzw. `promotion_inventory_invalid` (Exit 2); `inventory-promotion`
prüft bei Pflichtfeldern und Typen jeden Eintrag strenger als `crash-check`, die Thread-Metadaten-Typprüfung ist identisch.
Details:
[`sent-ledger-migration.md`](sent-ledger-migration.md#6-konsum-adapter-für-den-consumer-issue-88).

Vertragshistorie: System Map L2 (docs/system-map) und docs/features/_archive.md; historische Ticket-IDs sind kein aktueller Backlog.

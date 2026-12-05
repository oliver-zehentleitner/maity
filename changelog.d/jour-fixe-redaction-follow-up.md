### Changed

- hub: redacting a jour fixe proposal replaces every event of its decision request with the
  tombstone: beside `request_created` and `request_answered`, its `request_forwarded`,
  `request_claimed` and `request_withdrawn` events too, each announced by an
  `event_redacted` to the event's own audience. The ticker's `decision` item about the
  request is left as it is: its text names only the request id, and its detail reads the
  request's title as it is now (`docs/api.md` §20.8).
- hub: a redacted event of a request that a jour fixe round with `circle: owner` filed, and
  the `event_redacted` of its redaction, are never read through the see-all of owners and
  admins (`docs/api.md` §8.5).
- hub: upgrade note: the migration `20261205184453_request_tombstone` changes no schema. It
  runs one pass over the jour fixe proposals redacted before the upgrade and gives each
  event of such a proposal's decision request that was written before the redaction and is
  not a tombstone yet (its `request_forwarded`, `request_claimed` and `request_withdrawn`)
  the tombstone, with the proposal's own redaction (`at`, `by`, `reason`). Each rewritten
  event gets one `event_redacted` to the event's own audience, written at the upgrade and
  attributed to the member who redacted the proposal; its readers find it at their next
  read, and no held wait is woken for it. The ticker's `decision` items and events written
  after the redaction stay as they are. The pass reads every round's report once and finds
  the events through an index, one statement per 500 such requests; a second run changes
  nothing. The downgrade does nothing: a tombstone is not undone.

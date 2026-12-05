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

### Security

- hub: an `Idempotency-Key` sent by a bridge for a served member, or with
  `Maity-On-Request`, is kept apart per served member and per request, so the
  same key and body for another member or another go runs instead of answering
  as a replay of the first call.

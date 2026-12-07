### Changed

- hub: on PostgreSQL two kinds of traffic no longer wake a held `GET /me/notifications`:
  the card and note events, checkpoints, session events, and placement, probe and link
  observations, whoever wrote them, and a message that names no human as a chat's addressee or in a
  mention. Any other event in one of the human's projects still wakes the read, a message
  that names another human included: the filter is per event, not per reader. What a held
  read answers on is unchanged; a change that sends no notice of its own (a new membership)
  shows at the read's next look, at the latest its deadline's, as it did whenever no other
  event happened to wake the read first. Replicas of this release and of the one before run
  side by side during a rolling update.

### Fixed

- hub: a notice on one of the hub's PostgreSQL channels whose number is longer than its
  column can hold is dropped as any malformed notice is. Before, a digit string past
  Python's limit raised in the listener, which then reconnected and made every held wait of
  the process look once.

### Changed

- hub: on PostgreSQL a held `GET /me/notifications` is woken only by events that can change
  its answer. An agent's work on cards, notes, sessions and probes and a message that names
  no human no longer make every held bell of the project look at the database, in the
  writing process or on another replica. What a held read answers on is unchanged; a change
  that sends no notice of its own (a new membership) shows at the read's next look, at the
  latest its deadline's, as it did whenever no other event happened to wake the read first.
  Replicas of this release and of the one before run side by side during a rolling update.

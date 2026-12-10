### Changed

- hub: an instance without an open session shows the harness and model of its credential's
  latest session as the not-listening digest reads it, in one statement whose rows no longer
  grow with the ended sessions; of two sessions started in the same microsecond it now shows
  the one seen later (before: the higher id).

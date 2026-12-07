### Fixed

- web: in a jour fixe round's report, a decision (adopt or reject) is no
  longer sent when the human's preferences could not be read. It used to
  go out with preferences version 0, which records "no preferences
  written". The form now says that nothing was sent and keeps what was
  filled in, so it can be sent again.
- web: when one's own jour fixe answer or the round's answers could not be
  read, the round now says so. It no longer shows an empty answer form, and
  a moderator no longer gets the statement form with an empty list of who
  said what.

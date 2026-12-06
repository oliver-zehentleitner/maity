### Fixed

- web: the jour fixe report sends the draft as it was when Send was pressed,
  even if the form changes while the moderator's preferences are read. While
  one send is under way a second Send does nothing and the button is disabled;
  a failed read or send enables it again. A round left while the read is
  pending sends nothing. A round left and opened again while its report is
  still being sent shows Send disabled until the hub answers, then the
  round as reported, so no second report can be sent. The same holds when
  the report goes through while the round opened again is still being read
  or drawn: that form offers no Send, and the round is read again. A round
  drawn again in place (a redaction) while its report is being sent is
  drawn once when the report goes through, never twice. A decision without its reason is caught before the
  preferences are read.
- web: in a round of a series with circle `owner`, the answers are shown to
  its circle owner instead of the admin team (docs/api.md §20.3), as the hub
  already serves them.

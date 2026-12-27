### Added

- cli: `maity-runner check`'s warning about a token file that group or
  others can read or write is one line per file that says who can do what
  (`group can read`, `others can read and write`) with the mode; it tests
  the read and write bits of group and others, so an execute bit alone is no
  finding. Its remedy goes by the file's owner: `chmod 600 <path>` where
  the agents' user owns the file; where another user owns it, first a group
  for the file whose only member is the agents' user, then `chmod 640
  <path>` gives the read to that group alone (the line says that without
  that group the command takes the read of the agents' user away), or, when the group's read is all the mode
  gives, no command and the sentence that every member of that group reads
  the token; both ways, each with its condition, when `check` cannot tell
  who owns the file. The path in a printed command is quoted for a shell.
- cli: `maity-runner check` says of a token file on the harness whose deny
  settings take the file that the runner names it among the paths that
  harness is denied, and that whether this keeps a session's command from
  the file is not established, so the file counts as readable by every
  command there. The log state at a start is unchanged.

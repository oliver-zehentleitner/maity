### Fixed

- web: Messages names a message's addressee in words when it is a trust
  ("every owner"); it showed the token `trust:owner`. A role there reads
  in its own sentence in every language, as in **Message the project**
  ("every marketing member", not "every marketing").
- web: an inbox request asked of a trust or a role says "any owner" or
  "any reviewer" in its **To** row, since one of them answers it; it said
  "trust owner" and "role reviewer", with the hub's slug after a word. A
  project's own role reads "any legal member".
- web: the board no longer fails to draw when a code report names its why
  and the project's repository URL holds a character the dashboard takes
  for no link (a hidden character, a space). The why's path is then shown
  as text, as for a path it does not link.

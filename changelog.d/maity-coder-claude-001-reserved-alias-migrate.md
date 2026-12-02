### Changed

- hub: `maity-hub migrate` no longer stops on a project alias that holds a
  reserved word, and the start's log no longer names one. Such an alias
  stays and still leads to its project, and the word stays reserved for
  every new slug. The hand delete of an `outsiders` or `claim-requests`
  alias from the 0.1.0 upgrade is not needed again (docs/api.md §16.11,
  §6.25).

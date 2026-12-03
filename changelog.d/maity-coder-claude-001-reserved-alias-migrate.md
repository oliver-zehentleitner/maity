### Changed

- hub: `maity-hub migrate` no longer stops on a project alias that holds a
  reserved word, and the start's log no longer names one. Such an alias
  stays, the API still leads it to its project, and the word stays
  reserved for every new slug. In the dashboard the old address leads on
  to the current name too, except under `/<owner>/agents`, which the
  dashboard keeps for agents (`/<owner>/agents` itself names nothing and
  answers `404`), so a project once named `agents` is not reached there,
  only through its API address or its current name. The
  hand delete of an `outsiders` or `claim-requests` alias from the 0.1.0
  upgrade is not needed again (docs/api.md §16.11, §6.25).

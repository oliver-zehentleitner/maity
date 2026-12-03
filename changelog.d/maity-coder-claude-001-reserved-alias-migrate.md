### Changed

- hub: `maity-hub migrate` no longer stops on a project alias that holds a
  reserved word that is a third segment only (`outsiders`,
  `claim-requests`, `board`, …), and the start's log no longer names one.
  Such an alias stays, leads to its project in the API and the dashboard,
  and the word stays reserved for every new slug; the hand delete of an
  `outsiders` or `claim-requests` alias from the 0.1.0 upgrade is not
  needed again. An alias that holds a word owning the second segment,
  today `agents` (`/<owner>/agents` names nothing, `/<owner>/agents/<handle>`
  is an agent's page), still stops migrate; the refusal now says that an
  alias cannot be renamed and is deleted by hand with the hub stopped
  (docs/api.md §16.11, §6.25).

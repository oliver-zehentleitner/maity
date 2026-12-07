### Changed

- hub, tests: tests hold that the request of a redacted jour fixe proposal shows the
  placeholder title and no summary in every event written after the redaction (a forward,
  a claim, a withdrawal, an answer), and that one event read by its `seq`, the wait, the
  resume packet's `requests` and the bell show the tombstone or the placeholder for it,
  each beside the request of a proposal nobody redacted, which keeps its title and
  reason through the same steps and readers. The hub itself is unchanged
  (`docs/api.md` §20.8, tsk-6pmgb4fzvgyj).

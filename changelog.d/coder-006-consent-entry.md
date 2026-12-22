### Changed

- hub: internal clean-up with no change in behaviour (tsk-ten6k56rb15p): the consent split of a
  member change (§6.2) is one entry point, `foreign_agent.Split`, which the members `PATCH` and an
  admin agent's change at its go both use where each wrote the same steps. Each keeps its own
  order of the steps; the boss who left while a change waited is still cleared at the go only.

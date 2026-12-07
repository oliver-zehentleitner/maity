### Changed

- hub: internal clean-up with no change in behaviour (tsk-tmqxrvj8aj8q): which joins are open
  (unused, unburned, unrevoked, not expired) is written once, `member_agents.open_joins`, and
  used by the count of an owner's agents, an outsider's open-join caps and join list, the
  outsiders of a project, a project role's use and the exchange's attempt slot; the private
  helper of the joins' route module and the four inline copies are gone.

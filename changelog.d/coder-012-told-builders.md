### Changed

- hub: internal clean-up with no change in behaviour (tsk-xvj1ytw9tm08): the resume packet and
  the view of what an agent is told build the parts they share from one module (`told`): the
  start of `me`, the project's head, the isolated agent's small packet, `setup`, the guide and
  briefing, and `keep_the_why`; each keeps its own further keys and their order. The rules a
  member reads are rendered by one call (`rules.for_member`) in the rules route, the resume and
  the view, and the contract arbiter's name moved from the projects route to the rules. A resume
  reads the instance's credential and the project's full name once each instead of three times.

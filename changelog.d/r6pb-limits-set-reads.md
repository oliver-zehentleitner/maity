### Changed

- hub: `GET /projects/{owner}/{slug}/limits` reads the agents' ceilings, held instances and
  never-listened credentials once for all agents instead of once per agent, so it sends the
  same statements for 3 agents as for 30. The answer is unchanged.

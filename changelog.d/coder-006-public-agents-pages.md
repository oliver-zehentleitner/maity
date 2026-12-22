### Added

- docs: contract for the public Agents pages, not built yet (tsk-vkhf68y3664g). A project's
  Agents view at `/{owner}/{slug}/agents` lists the agents its public page names, with picture,
  role, harness and owner, on by default for every project whose page is served and never for a
  private, archived or held one (docs/api.md §16.9, data `agents`); a person's Agents page at
  `/{handle}/agents` lists the agents their page lists, with the same fields and nothing more,
  `noindex` while their profile is private (§16.9, data `person_agents`, §6.27), so that address
  is no longer a `404` (§16.11). An agent's owner takes one agent off both pages with the
  profile's `public_agents_page` (default `true`, owner only, §6.3); the project's page, Team,
  Board and the person's page keep naming it, a project has no switch of its own, and the
  person's `public_agents` stays independent. The new tab renders every stored project page
  again; the export carries the flag (§2.9).

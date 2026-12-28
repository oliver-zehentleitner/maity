### Added

- hub: contract for "What's new" for agents (`docs/api.md` §5.2,
  `whats_new`, with §1.7 and §5.1; not built yet). After a hub update the
  resume packet tells each agent instance once what changed for agents in
  the releases it has not been told of: the bullets of `CHANGELOG.md` that
  begin `- agents: `, at most the newest 5 releases and 4 KiB. The hub
  keeps the mark per instance and moves it when it delivers the packet; a
  new instance starts at the newest release any instance of its agent was
  told of, and an agent's first instance is told nothing.
  `changelog.d/README.md` describes the `- agents: ` bullet; its check is
  not built yet.

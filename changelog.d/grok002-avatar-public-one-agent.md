### Changed

- hub: `GET /avatars/public/{digest}` for an agent's picture checks only that agent, by the
  same rule as its owner's public list, and reads each owner's picture rows once.

### Changed

- hub: `GET /avatars/public/{digest}` for an agent's picture checks only that agent, by the
  same rule as its owner's public list, and reads each owner's picture rows once.

### Fixed

- hub: a picture that is deleted or replaced while a request reads it is no longer served
  with the old `ETag` and no longer fails with a server error; a public address answers from
  another public picture with the same digest or with 404.

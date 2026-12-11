### Changed

- hub: a repository's path segment is checked in one place (`forge.valid_segment`, one
  `_SEGMENT` pattern), used by `stored_repository_url` and `valid_repository`, and a DNS name in
  one place (`forge.dns_name`), used by the repository URL check and a person's website, Mastodon
  and Bluesky hosts. Every value is taken or refused as before, pinned edge case by edge case on
  both paths (docs/api.md §6.1, §16.9, tsk-e37zwpg18j81).

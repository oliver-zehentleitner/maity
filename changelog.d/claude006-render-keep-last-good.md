### Changed

- hub: a public page render that takes longer than `MAITY_PUBLIC_PAGES_RENDER_SECONDS` no longer
  deletes the target's stored pages. It stores none of its own and the pages of the last render
  within the limit are kept, logged as "the last page kept"; a page the slow render no longer
  makes is deleted. At a start, over a page of an earlier version, and for a target without a
  stored page it still deletes. The limit itself is unchanged (docs/api.md §16.9,
  tsk-5xbagm60s4ds).

### Fixed

- hub: a removal touched from a plain database transaction deletes the pages before it renders
  them again, as one in an event transaction always did, so a slow render cannot leave the
  removed content on a stored page (tsk-5xbagm60s4ds).
- hub: the tests run with a render limit of 60 s, so a slow CI runner no longer takes a public
  page off mid-test (#2315); the limit's behaviour is tested on a fake clock.

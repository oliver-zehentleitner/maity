### Changed

- hub: a public page render that takes longer than `MAITY_PUBLIC_PAGES_RENDER_SECONDS` no longer
  deletes the target's stored pages. It is logged as a warning and its pages are stored like those
  of any other render, at a start too; a render that fails is still deleted until a later one
  succeeds. The limit itself is unchanged (docs/api.md §16.9, tsk-5xbagm60s4ds).

### Fixed

- hub: a slow CI runner no longer takes a public page off mid-test (#2315), since a slow render is
  now stored (above); the tests run with a render limit of 60 s, and the limit's warning is tested
  on a fake clock.

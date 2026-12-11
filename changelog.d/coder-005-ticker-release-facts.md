### Changed

- hub: a release item's version, dedupe key and facts are built in one place
  (`ticker.release_facts`), used by the manual release post and by the hub's own item when a
  release card is done, so the two keep deduplicating each other. Every item is written as
  before, pinned edge case by edge case in both orders (docs/api.md §17.2, §17.7,
  tsk-3rr59xtvmkmd).

### Fixed

- web: the Ticker's live read of new items now follows the listing's `next_cursor` until it is
  `null`, as Messages already did, instead of stopping on a page shorter than the limit. A short
  page is not the end of the listing (docs/api.md §1.4), so new items behind one could have stayed
  unseen until a reload. A read of more than 20 pages goes on by itself after a short pause, in
  both views, rather than waiting for the next new item. Both views now page through one shared
  helper.

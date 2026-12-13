### Changed

- hub: the image decoder opens an avatar and an attachment's image through one guarded open
  (`avatar_decode._open_checked`): the header's size against the side and pixel limits, the
  walk over PNG text chunks, Pillow's text and pixel caps, the one decoder of the sniffed type
  and the size checks around `load()`. Every limit, accepted image and refusal is unchanged
  (tsk-29gg66b9ep80).
- hub: the attachment sweep finds a tombstone's leftover bytes and the stray blobs from the
  store's listing, reading the listed keys' rows 500 at a time without a lock. A pass no longer
  asks the store about every tombstoned row ever, nor takes a transaction and the project's
  lock for every old blob a row names; the store and the lock are asked only about a blob
  without a row. What a pass removes, and the 30-minute grace, are unchanged (tsk-29gg66b9ep80).

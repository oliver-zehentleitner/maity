### Changed

- hub: the image decoder opens an avatar and an attachment's image through one guarded open
  (`avatar_decode._open_checked`): the header's size against the side and pixel limits, the
  walk over PNG text chunks, Pillow's text and pixel caps, the one decoder of the sniffed type
  and the size checks around `load()`. Every limit, accepted image and refusal is unchanged
  (tsk-29gg66b9ep80).
- hub: the attachment sweep finds a tombstone's leftover bytes and the stray blobs from the
  store's listing, looking up the listed keys' rows in batches of at most 500 IDs without a
  lock. A pass no longer asks the store about every tombstoned row ever, nor takes a
  transaction and the project's lock for every old blob a row names; the store and the lock
  are asked only about a blob without a row. Each pass still reads a project's whole listing
  and the whole expired-pending query, so it has no fixed work budget yet (follow-up
  tsk-yvx7j9hhvmec). What a pass removes, and the 30-minute grace, are unchanged
  (tsk-29gg66b9ep80).

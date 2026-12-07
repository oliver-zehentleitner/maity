### Changed

- web: internal clean-up with no change in behaviour (tsk-hvxezr925rq5): the board merges its
  groups' cards by id, the first answer kept, through one helper where the same loop stood three
  times; the handling of an open group that fails after its first page stands in a function of
  its own beside the read; and what the columns say while the board is read (the closed columns
  still read or failed, an open column incomplete or failed) is one object, set by one function
  when a read is in or has failed. A smoke case pins the merged order and the card kept.

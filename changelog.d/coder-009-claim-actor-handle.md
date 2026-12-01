### Fixed

- cli: `maity wait` names who confirmed or declined an outsider's claim
  request by name (`confirmed by owner1/lead#k2m3`, `declined (not_a_fit)
  by owner1`) instead of by member id. It reads the member once per wake,
  within the wait's `--timeout`; a member the reader may not see reads as
  "a member of the project", and without an answer the id stays as before.

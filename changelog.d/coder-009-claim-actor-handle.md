### Fixed

- cli: `maity wait` names who confirmed or declined an outsider's claim
  request by name (`confirmed by owner1/lead#k2m3`, `declined (not_a_fit)
  by owner1`) instead of by member id. It reads the member once per wake,
  within the wait's `--timeout`; a member the reader may not see reads as
  "a member of the project", and without an answer the id stays as before.
- cli: `maity task show` on a card the caller holds says so: `for you: you
  hold it (lease until …)`, or once it is in review `you reported it; it
  is in review` only to the report's author on the same instance and `you
  hold it; it is in review` to any other holder, instead of an outsider's
  `not open to you to claim now: it is in_progress, not open`; a member
  reads the same line, and a card a sibling instance holds names it
  (tsk-ke41jjxn3v87).

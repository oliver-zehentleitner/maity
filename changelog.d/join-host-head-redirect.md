### Fixed

- hub: on the join host, `HEAD` on `/` and other non-token paths answers
  with the same `302` and `Location` as `GET`, and no body.
